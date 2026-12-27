#!/usr/bin/env python3
"""Правило spend для Bash — hooks/spend_gate.py (metis-1566): `vastai` с тратой или удалением — вопрос владельцу.

Запуск: python3 -I plugins/guard/tests/test_spend_gate.py   (код выхода 0 — все прошли)
- настоящий вход guard (_guard_shim.py): аренда, удаление, деньги, незнакомая и невычислимая подкоманда — «ask», в
  bypassPermissions и dontAsk — «deny»; чтение, запуск и остановка оплаченного, справка — без вывода;
- отказ другого правила в той же строке важнее вопроса; GUARD_OFF=spend выключает; сбой правила — код 2;
- мутанты внутри теста: каждая ветка решения и вызов из guard_rules нужны.
"""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
HOOKS = os.path.join(os.path.dirname(HERE), "hooks")
SHIM = os.path.join(HERE, "_guard_shim.py")
with open(os.path.join(HOOKS, "spend_gate.py"), encoding="utf-8") as src_fh:
    SRC = src_fh.read()
results = []


def check(name, ok, info=None):
    results.append(bool(ok))
    print(("ok  " if ok else "FAIL") + " " + name + ("" if ok or not info else "\n     " + str(info)[:600]))


KILL = "vastai destroy instance 5"
ASK = [
    "vastai create instance 123 --image x --disk 10", "vastai create instance 123 --image x --args python -h",
    KILL, "vastai destroy instances 5 6", "vastai launch instance --gpu-name x",
    "vastai prepay instance 5 10", "vastai change bid 5 --price 1", "vastai transfer credit a 5",
    "vastai recycle instance 5", "vastai update instance 5", "vastai create endpoint", "vastai delete volume 5",
    "vastai cancel maint 5", "vastai brand-new thing", "vastai --api-key K destroy instance 5",
    "vastai --raw destroy instance 5", "vastai --url=http://x destroy instance 5", "vastai $WHAT instance 5",
    "vastai start $WHAT", "python3 -m vastai destroy instance 5", "python3 -u ./vast.py destroy instance 5",
    "uvx vastai destroy instance 5", "/opt/bin/vastai destroy instance 5",
    "vastai show instances && " + KILL, "vastai destroy instance 'x",
]
PASS = [
    "vastai", "vastai --help", "vastai --version", "vastai create instance --help", "vastai show instances --raw",
    "vastai --retry 3 show user", "vastai search offers 'num_gpus=1'", "vastai logs 5", "vastai ssh-url 5",
    "vastai copy 5:/a ./b", "vastai execute 5 'ls'", "vastai start instance 5", "vastai stop instance 5",
    "vastai reboot instance 5", "vastai label instance 5 x", "python3 -m vastai show instances", "uvx vastai show user",
    "pip install vastai", "python3 -m pip install vastai", "echo " + KILL, "ls",
]
root = os.path.realpath(tempfile.mkdtemp(prefix="guard-spend-"))
home = os.path.join(root, "home")
os.makedirs(home)


def hook(cmd, mode="default", hooks=HOOKS, extra=None):
    """→ (код, решение или None, причина, stderr) настоящего guard."""
    ev = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": home,
          "session_id": "s-spend", "tool_use_id": "toolu_spend", "permission_mode": mode}
    env = {"HOME": home, "PATH": os.environ.get("PATH", "/usr/bin:/bin"), "TMPDIR": root,
           "GUARD_SHIM_MANAGED": os.path.join(root, "no-managed.json"), **(extra or {})}
    r = subprocess.run([sys.executable, "-I", SHIM, os.path.join(hooks, "guard.py")], input=json.dumps(ev),
                       capture_output=True, text=True, env=env, timeout=120)
    out = json.loads(r.stdout).get("hookSpecificOutput", {}) if r.stdout.strip() else {}
    return r.returncode, out.get("permissionDecision"), out.get("permissionDecisionReason", ""), r.stderr


def load(old="", new=""):
    """Модуль правила; old → new — мутант."""
    assert not old or SRC.count(old) == 1, old
    m = importlib.util.module_from_spec(importlib.util.spec_from_loader("spend_gate_t", loader=None))
    exec(compile(SRC.replace(old, new) if old else SRC, "spend_gate.py", "exec"), m.__dict__)  # noqa: S102
    return m


try:
    for cmd in ASK:
        got = hook(cmd)
        check(f"вопрос: {cmd}", got[:2] == (0, "ask") and "Правило spend" in got[2], got)
    for cmd in PASS:
        got = hook(cmd)
        check(f"без вопроса: {cmd}", got[:2] == (0, None), got)
    for mode in ("bypassPermissions", "dontAsk"):
        got = hook(KILL, mode)
        check(f"режим {mode}: вопрос не показать — deny с причиной", got[:2] == (0, "deny") and mode in got[2], got)
        check(f"режим {mode}: чтение идёт", hook("vastai show instances", mode)[:2] == (0, None))
    check("режим auto — ask", hook(KILL, "auto")[1] == "ask")
    got = hook(KILL + " && pnpm dev")
    check("отказ другого правила важнее вопроса", got[1] == "deny" and "Правило spend" not in got[2], got)
    check("GUARD_OFF=spend — без вопроса", hook(KILL, extra={"GUARD_OFF": "spend"})[:2] == (0, None))
    got = hook(KILL, extra={"GUARD_SHIM_BOOM": "check_spend"})
    check("сбой правила — код 2 с причиной", got[0] == 2 and "guard: сбой проверки" in got[3], got)

    # вызов из guard_rules нужен: без него аренда идёт молча
    copy = os.path.join(root, "hooks")
    shutil.copytree(HOOKS, copy, ignore=shutil.ignore_patterns("__pycache__"))
    rules = os.path.join(copy, "guard_rules.py")
    with open(rules, encoding="utf-8") as fh:
        text = fh.read()
    call = 'tool == "Bash" and "spend" not in OFF'
    check("контроль копии: без правки спрашивает", hook(KILL, hooks=copy)[1] == "ask")
    assert text.count(call) == 1
    with open(rules, "w", encoding="utf-8") as fh:
        fh.write(text.replace(call, "False"))
    check("мутант убит: guard_rules не зовёт правило", hook(KILL, hooks=copy)[:2] == (0, None))

    G = load()
    R = (["create", "instance", "1"], ["destroy", "instance", "1"], ["brand-new"], [None, "instance"], ["start", None],
         ["--api-key", "show", "destroy", "instance"], ["create", "instance", "1", "--args", "-h"], ["cancel", "maint"])
    F = ([], ["--help"], ["create", "instance", "-h"], ["--version"], ["--version", "x"], ["show", "user"],
         ["--retry", "3", "show", "user"], ["start", "instance", "1"], ["logs", "1"])
    check("контроль: costly на образцах", all(G.costly(a) for a in R) and not any(G.costly(a) for a in F))
    for what, a, b in (
            ("объект не сверяется", "FREE[verb] is ANY or obj in FREE[verb]", "True"),
            ("глагол не сверяется", "verb in FREE and (FREE[verb] is ANY or obj in FREE[verb])", "True"),
            ("значение общей опции — глагол", "2 if args[i] in VALUE_OPTS else 1", "1"),
            ("-h после --args — справка", 'args = args[:args.index("--args")]', "pass"),
            ("справка спрашивает", 'if "-h" in args or "--help" in args:', "if False:"),
            ("--version спрашивает", 'if args[i] == "--version":', "if False:"),
            ("голое vastai не проходит", "if i >= len(args):", "if False:")):
        m = load(a, b)
        try:
            alive = all(m.costly(x) for x in R) and not any(m.costly(x) for x in F)
        except Exception:  # noqa: BLE001 — мутант упал: тоже убит
            alive = False
        check(f"мутант убит: {what}", not alive)
    cmds, line = [("python3", ["-m", "vastai", "destroy", "instance"])], "python3 -m vastai destroy instance"
    m = load("        k += 1\n", "        pass\n")
    check("мутант убит: python -m vastai", G.decide(line, cmds, "auto") and not m.decide(line, cmds, "auto"))
    m = load('NO_ASK_MODES = ("bypassPermissions", "dontAsk")', "NO_ASK_MODES = ()")
    check("мутант убит: в bypassPermissions «ask» вместо «deny»",
          [x.decide(line, cmds, "bypassPermissions")[0] for x in (m, G)] == ["ask", "deny"])
    m = load("    if not cmds:\n", "    if False:\n")
    check("мутант убит: неразобранная строка с vastai проходит",
          G.decide("vastai destroy 'x", [], "auto") and not m.decide("vastai destroy 'x", [], "auto"))
finally:
    shutil.rmtree(root, ignore_errors=True)

print(f"\n{sum(results)}/{len(results)}")
sys.exit(0 if all(results) else 1)
