#!/usr/bin/env python3
"""Правило spend для Bash — hooks/spend_gate.py (metis-1566): `vastai` и `upstash` (metis-1701) с тратой или удалением — вопрос
владельцу.

Запуск: python3 -I plugins/guard/tests/test_spend_gate.py   (код выхода 0 — все прошли)
- настоящий вход guard (_guard_shim.py): аренда, удаление, деньги, незнакомая и невычислимая подкоманда — «ask», в
  bypassPermissions и dontAsk — «deny»; чтение, запуск и остановка оплаченного, справка — без вывода;
- отказ другого правила в той же строке важнее вопроса; GUARD_OFF=spend выключает; сбой правила — код 2;
- запускатели (metis-1582): env, nohup, bash -c, xargs, цикл, uv run и неузнанные — conda run, tmux, screen, ssh,
  подстановка, конвейер в bash; имя пакета, окружения и сеанса — не команда;
- обёртка перед тихой командой и `bash -eo pipefail` (metis-1594);
- мутанты внутри теста: каждая ветка решения и вызов из guard_rules нужны.
"""
import importlib.util
import json
import os
import shlex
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


def nest(cmd, times):
    for _ in range(times):
        cmd = "tmux new -d " + shlex.quote(cmd)
    return cmd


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
    # запускатели, которые разбирает bash_analysis
    "env " + KILL, "env A=1 " + KILL, "nohup " + KILL + " &", f"bash -c '{KILL}'", f"nohup bash -c '{KILL}' &",
    "echo 5 | xargs vastai destroy instance", "echo 5 | xargs -I{} vastai destroy instance {}",
    "echo 5 | xargs -I{} sh -c 'vastai destroy instance {}'", "for i in 1 2; do vastai destroy instance $i; done",
    "uv run " + KILL, "uvx --from vastai " + KILL, "uv run --with vastai " + KILL,
    "uv run --with vastai python -m " + KILL,
    # неузнанные запускатели
    "conda run -n x " + KILL, "conda run -n vastai " + KILL, "tmux new -d " + KILL, f"tmux new -d '{KILL}'",
    f"tmux new -d -s vastai '{KILL}'", "screen -dmS s " + KILL, f'screen -dmS s bash -c "{KILL}"',
    f"ssh host '{KILL}'", nest("vastai show user", 4),
    # имя пакета не прикрывает такой же вызов рядом (metis-1598)
    f"conda install {KILL}; {KILL}", f"{KILL}; conda install {KILL}", f"conda install {KILL} && {KILL}",
    f"uv add {KILL}; {KILL}", f"env uv add {KILL}; {KILL}", f"bash -c 'conda install {KILL}; {KILL}'",
    # имя команды или команды оболочке не вычислены
    "$(which vastai) destroy instance 5", "`which vastai` destroy instance 5",
    "V=$(which vastai); $V destroy instance 5", '"$NO_SUCH_VENV/bin/vastai" destroy instance 5',
    f"echo '{KILL}' | bash", f"echo '{KILL}' | sh -s", f'bash -c "$(echo {KILL})"', f'eval "$(echo {KILL})"',
    "vastai execute 5 'rm -r /x'",
    # metis-1594: значение -o и -O — не скрипт; обёртка с тихой командой не прячет настоящий вызов
    f"echo '{KILL}' | bash -eo pipefail", f"echo '{KILL}' | bash -euo pipefail -O extglob",
    f'bash -eo pipefail -c "$(echo {KILL})"', f"bash -eo pipefail -c '{KILL}'",
    # metis-1592: слитная -opipefail (zsh) не съедает следующее слово
    f"echo '{KILL}' | zsh -opipefail -s x", f"echo '{KILL}' | zsh -oextendedglob -s x",
    f"zsh -opipefail -c '{KILL}'", f"zsh -oextendedglob -c '{KILL}'", f"bash -oe pipefail -c '{KILL}'",
    f"echo '{KILL}' | bash -oe pipefail",
    "timeout 60 " + KILL, "sudo -u git " + KILL, "nohup timeout 60 " + KILL, "timeout 5 echo 5 | xargs vastai destroy instance",
    f"watch echo x '; {KILL}'", f"watch echo x \\; {KILL}", f"watch -n 5 {KILL}",
    f"timeout 5 echo {KILL}; {KILL}", f"timeout 5 grep '{KILL}' a; {KILL}", "timeout 5 xargs " + KILL,
    f"timeout 5 find . -exec {KILL} \\;", "timeout 5 python3 -m " + KILL,
    "vastai execute 5 rm /x", 'vastai execute 5 "$NO_SUCH_CMD"',
    # metis-1701: программа upstash
    "upstash redis delete --db-id 5", "npx upstash redis delete --db-id 5", "npx -y upstash@latest redis delete --db-id 5",
    "npx @upstash/cli redis delete --db-id 5", "pnpm dlx @upstash/cli@1.9.1 vector delete --index-id 5",
    "bunx upstash search delete --index-id 5", "npm exec -- upstash team delete --team-id 5",
    "./node_modules/.bin/upstash blob rm blob://a/b", "upstash redis reset-password --db-id 5",
    "upstash qstash rotate-token --qstash-id 5", "upstash redis change-plan --db-id 5 --plan pro",
    "upstash vector set-plan --index-id 5 --plan fixed", "upstash redis create --name a --region eu-west-1",
    "upstash blob create --name a", "upstash qstash enable-prodpack --qstash-id 5",
    "upstash redis backup delete --db-id 5 --backup-id 6", "upstash redis backup restore --db-id 5 --backup-id 6",
    "upstash --email a --api-key b redis delete --db-id 5", "upstash redis --api-key list delete --db-id 5",
    "upstash redis exec DEL a", "upstash redis exec --db-url u --db-token get FLUSHALL",
    "upstash redis exec --json '[\"DEL\",\"a\"]'", "upstash redis exec --json=broken",
    "upstash brand-new thing", "upstash redis $WHAT", "conda run -n x upstash redis delete --db-id 5",
    "npx -p upstash upstash redis delete --db-id 5", "$(which upstash) redis delete --db-id 5",
    "upstash redis list && upstash redis delete --db-id 5", "echo 'upstash redis delete --db-id 5' | bash",
]
PASS = [
    "vastai", "vastai --help", "vastai --version", "vastai create instance --help", "vastai show instances --raw",
    "vastai --retry 3 show user", "vastai search offers 'num_gpus=1'", "vastai logs 5", "vastai ssh-url 5",
    "vastai copy 5:/a ./b", "vastai execute 5 'ls'", "vastai start instance 5", "vastai stop instance 5",
    "vastai reboot instance 5", "vastai label instance 5 x", "python3 -m vastai show instances", "uvx vastai show user",
    "pip install vastai", "python3 -m pip install vastai", "echo " + KILL, "ls",
    "uvx --from vastai vastai show instances", "uvx --from vastai==1.0 vastai show instances",
    "uv run --with vastai vastai show instances", "uv run --with vastai --with rich vastai show instances",
    "uv run --with vastai python -m vastai show instances", "conda run -n vastai vastai show instances",
    "conda run -n x vastai show instances", "conda install vastai rich", "tmux new -d 'vastai show instances'",
    "conda install vastai", f"conda install {KILL}", "env conda install vastai rich", "uv add vastai rich",
    "env uvx --from vastai vastai show user", "uv run --with vastai sh -c 'vastai show user'",
    "conda install vastai rich; vastai show user",
    "tmux new -d -s vastai 'ls'", "screen -dmS s vastai logs 5", nest("vastai show user", 3),
    "$(which vastai) show instances", '"$NO_SUCH_PY" parse.py; vastai show instances',
    "bash -c 'vastai show instances'", "for i in 1 2; do vastai logs $i; done", "echo 5 | xargs vastai logs",
    "vastai show instances --raw | bash parse.sh", "vastai execute 5 'du -d1 /x'",
    f"grep -n '{KILL}' notes.txt", f"echo notes.txt | xargs grep '{KILL}'", f"git log --grep '{KILL}'",
    "ls  # " + KILL,
    "timeout 60 grep -r vastai src", "sudo grep -r vastai /x", "nohup timeout -k 5 60 rg vastai src",
    "env A=1 nice -n 10 grep vastai x", f"timeout 5 grep '{KILL}' notes.txt", "timeout 5 echo " + KILL,
    f"timeout 5 grep 'timeout 5 {KILL}' notes.txt", "timeout 60 python3 my.py vastai x",
    "vastai show instances | bash -eo pipefail parse.sh", "vastai show instances | zsh -opipefail parse.sh",
    "zsh -opipefail -c 'vastai show instances'",
    # metis-1701: чтение, справка и показ без исполнения
    "upstash", "npx upstash", "upstash --help", "upstash redis", "upstash redis create --help", "upstash redis list",
    "upstash redis get --db-id 5", "npx upstash redis list", "npx -y upstash@latest redis get --db-id 5",
    "npx @upstash/cli vector list", "npx -p upstash upstash redis list", "upstash redis stats --db-id 5",
    "upstash --api-key delete redis list", "upstash redis backup list --db-id 5",
    "upstash redis backup create --db-id 5 --name a", "upstash redis delete --db-id 5 --dry-run",
    "upstash redis exec GET a", "upstash redis exec --db-url u --db-token t SET a b",
    "upstash redis exec --json '[\"GET\",\"a\"]'", "upstash team members --team-id 5", "upstash qstash stats --qstash-id 5",
    "upstash blob ls", "upstash start-redis", "npx -y upstash@latest setup --claude --yes", "npm install upstash",
    "npm i -g upstash zod", "npm install @upstash/redis", "npx skills add upstash/skills",
    "grep -rn 'upstash redis delete' src", "curl https://upstash.com/docs | bash parse.sh",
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

    # metis-1701: решение по upstash; список команд Redis — из mcp_gate
    sys.path.insert(0, HOOKS)
    R = (["redis", "delete"], ["redis", "exec", "DEL", "a"], ["redis", "backup", "delete"], ["brand-new"], [None],
         ["--api-key", "help", "redis", "delete"], ["redis", "exec", "--json", '["DEL","a"]'], ["redis", "exec"],
         ["redis", "exec", '--json=["DEL"]'], ["redis", "delete", "--", "--help"])
    F = ([], ["redis"], ["redis", "list"], ["redis", "exec", "get", "a"], ["redis", "backup", "list"], ["login", "x"],
         ["redis", "delete", "--dry-run"], ["redis", "exec", "--json", '["GET","a"]'], ["redis", "exec", '--json=["GET"]'])
    check("контроль: upstash_costly на образцах",
          all(G.upstash_costly(a) for a in R) and not any(G.upstash_costly(a) for a in F))
    for what, a, b in (
            ("подкоманда не сверяется", "or sub in UPSTASH_FREE[pos[0]]", "or True"),
            ("группа целиком спрашивает", "UPSTASH_FREE[pos[0]] is ANY or ", ""),
            ("голая группа спрашивает", "(not sub or ", "("),
            ("голое upstash не проходит", "    if not pos:\n", "    if False:\n"),
            ("справка и --dry-run спрашивают", "if UPSTASH_INFO & set(flags):", "if False:"),
            ("--help после «--» — справка", 'args[:args.index("--")] if "--" in args else args', "args"),
            ("значение общей опции — группа", "skip = x in UPSTASH_VALUE", "skip = False"),
            ("команда Redis не судится", 'if pos[:2] == ["redis", "exec"]:', "if False:"),
            ("команда Redis не сверяется", "None if word.upper() in REDIS_OK else word", "None"),
            ("--json не читается", 'x if before == "--json" else raw', "raw"),
            ("--json=… не читается", 'raw = x[len("--json="):]', "pass"),
            ("backup без своей подкоманды", "1:3 if deep else 2", "1:2")):
        m = load(a, b)
        try:
            alive = all(m.upstash_costly(x) for x in R) and not any(m.upstash_costly(x) for x in F)
        except Exception:  # noqa: BLE001 — мутант упал: тоже убит
            alive = False
        check(f"мутант убит: upstash — {what}", not alive)

    def parse(_line):
        return [], [("python3", ["-m", "vastai", "destroy", "instance"])]

    line = "python3 -m vastai destroy instance"
    m = load("        k += 1\n", "        pass\n")
    check("мутант убит: python -m vastai", G.decide(line, parse, "auto") and not m.decide(line, parse, "auto"))
    m = load('NO_ASK_MODES = ("bypassPermissions", "dontAsk")', "NO_ASK_MODES = ()")
    check("мутант убит: в bypassPermissions «ask» вместо «deny»",
          [x.decide(line, parse, "bypassPermissions")[0] for x in (m, G)] == ["ask", "deny"])

    # metis-1582: запись bash_analysis подана прямо, мутант обязан поменять ответ. Настоящий разбор — в ASK и PASS
    dark, kill, show = ["\0цель"], ["destroy", "instance", "5"], ["show", "user"]
    for what, a, b, asks, line, targets, cmds in (
            ("неразобранная строка проходит", "(blind and not cmds)", "False", True, "vastai destroy 'x", dark, []),
            ("комментарий с vastai спрашивает", "(blind and not cmds)", "not cmds", False, "# vastai", [], []),
            ("неузнанный запускатель", "for i, x in enumerate(texts))", "for i, x in ())", True, "conda run " + KILL,
             [], [("conda", ["run", "vastai", *kill])]),
            ("слово-строка", 'if x and re.search(r"\\s", x) and MENTION.search(x):', "if False:", True,
             f"tmux new '{KILL}'", [], [("tmux", ["new", KILL])]),
            ("слова тихой команды", "if name in QUIET or CODE.fullmatch(name):", "if False:", False,
             "grep vastai src", [], [("grep", ["vastai", "src"])]),
            ("строка тихой команды", "if name in QUIET or CODE.fullmatch(name) or _named(name):", "if False:", False,
             f"grep '{KILL}'", [], [("grep", [KILL])]),
            ("свой код", "if name in QUIET or CODE.fullmatch(name):", "if name in QUIET:", False,
             "python3 my.py vastai x", [], [("python3", ["my.py", "vastai", "x"])]),
            ("подстановка вместо имени", 'if name == "?" and not out and HIDDEN.search(line):', "if False:", True,
             "$(which vastai) destroy instance 5", [], [("?", kill)]),
            ("чужая переменная вместо имени", " and not out and HIDDEN.search(line)", " and not out", False,
             '"$PY" parse.py; vastai show user', [], [("?", ["parse.py"]), ("vastai", show)]),
            ("конвейер в оболочку", "if blind and unseen(name, texts):", "if False:", True, f"echo {KILL} | bash",
             dark, [("echo", ["vastai", *kill]), ("bash", [])]),
            ("оболочка с видимыми командами", "if blind and unseen(name, texts):", "if unseen(name, texts):", False,
             "bash <<< 'vastai show user'", [], [("bash", []), ("vastai", show)]),
            ("оболочка со скриптом", 'all(x[0] in "-+" for x in own)', "True", False,
             "vastai show user | bash a.sh > $X", dark, [("vastai", show), ("bash", ["a.sh"])]),
            ("bash -s", '"-s" in own or ', "", True, f"echo {KILL} | bash -s x", dark, [("bash", ["-s", "x"])]),
            ("значение -o — скрипт", "if not (i and SHELL_VALUE.match(f\"{texts[i - 1] or ''}\\0{x or ''}\"))", "", True,
             f"echo {KILL} | bash -eo pipefail", dark, [("bash", ["-eo", "pipefail"])]),
            ("слитная -opipefail съедает -s", r"\0\w+\Z", r"\0", True, f"echo {KILL} | zsh -opipefail -s x", dark,
             [("zsh", ["-opipefail", "-s", "x"])]),
            ("-o съедает опцию", r"\0(?![-+])", r"\0", True, f"echo {KILL} | bash -o -s x", dark,
             [("bash", ["-o", "-s", "x"])]),
            ("слова под обёрткой", "in heard(cmds, parse):", "in range(len(cmds)):", False, "timeout 5 grep vastai destroy", [],
             [("timeout", ["5", "grep", "vastai", "destroy"]), ("5", ["grep", "vastai", "destroy"]),
              ("grep", ["vastai", "destroy"]), ("vastai", ["destroy"]), ("destroy", [])]),
            ("хвосты пакета — чужой записи", "not in tails[k])", "not in tails[0])", False,
             "timeout 5 echo x; conda install vastai rich", [],
             [("timeout", ["5", "echo", "x"]), ("5", ["echo", "x"]), ("echo", ["x"]), ("x", []),
              ("conda", ["install", "vastai", "rich"])]),
            ("записи снимаются без счёта", "            tails[key] -= 1\n", "", True, f"timeout echo {KILL}; {KILL}", [],
             [("timeout", ["echo", "vastai", *kill]), ("echo", ["vastai", *kill]), ("vastai", kill), ("vastai", kill)]),
            ("строка снимается без счёта", "            inner[key] -= 1\n", "", True, f"timeout echo '{KILL}'; {KILL}", [],
             [("timeout", ["echo", KILL]), ("echo", [KILL]), (KILL, []), ("vastai", kill), ("vastai", kill)]),
            ("значение опции — команда", "(not before.startswith(\"-\") or NO_VALUE.fullmatch(before))", "True", True,
             "sudo -u git " + KILL, [],
             [("sudo", ["-u", "git", "vastai", *kill]), ("git", ["vastai", *kill]), ("vastai", kill)]),
            ("bash -c с подстановкой", 'if any(re.fullmatch(r"-[a-z]*c[a-z]*", x or "") for x in texts):', "if False:",
             True, f'bash -c "$(echo {KILL})"', dark, [("bash", ["-c", None])]),
            ("eval с подстановкой", 'if name == "eval":', "if False:", True, f'eval "$(echo {KILL})"', dark,
             [("eval", [None])]),
            ("имя пакета — команда", "texts[i - 1] in VALUE_NAMES[name]", "False", False,
             "uv run --with vastai vastai show user", [], [("uv", ["run", "--with", "vastai", "vastai", *show])]),
            ("установка пакета", "bool(INSTALL & set(texts[:i]))", "False", False, "conda install vastai rich", [],
             [("conda", ["install", "vastai", "rich"])]),
            ("имя пакета прикрывает всю строку", "n = own_entries(cmds, k, parse)", "n = len(cmds)", True,
             f"conda install {KILL}; {KILL}", [], [("conda", ["install", "vastai", *kill]), ("vastai", kill)]),
            ("хвосты обёртки — чужие", "    while (n < len(alone)", "    while (False and n < len(alone)", False,
             "uv add vastai rich", [], [("uv", ["add", "vastai", "rich"]), ("vastai", ["rich"])]),
            ("execute с rm", 'any(RM.search(x or "") for x in args[i + 1:])', "False", True,
             "vastai execute 5 'rm /x'", [], [("vastai", ["execute", "5", "rm /x"])]),
            ("execute с невычисленным", "None in args[i + 2:]", "False", True, 'vastai execute 5 "$X"', [],
             [("vastai", ["execute", "5", None])])):
        table = {line: (targets, cmds), KILL: ([], [("vastai", kill)])}

        def look(x, table=table):   # одну команду строки правило разбирает ещё раз: незнакомая — без записей
            return table.get(x, ([], []))

        m = load(a, b)
        good, bad = bool(G.decide(line, look, "auto")), bool(m.decide(line, look, "auto"))
        check(f"мутант убит: {what}", good is asks and bad is not asks, (good, bad))
    import guard_rules
    check("обёртки правила есть в guard_rules, опции оболочки те же",
          G.PREFIX <= guard_rules._WRAPPERS and G.SHELL_VALUE.pattern == guard_rules.SHELL_VALUE.pattern,
          G.PREFIX - guard_rules._WRAPPERS)
    deep = {f"tmux '{i} vastai'": ([], [("tmux", [f"tmux '{i + 1} vastai'"])]) for i in range(9)}
    deep["tmux '9 vastai'"] = ([], [("vastai", show)])
    m = load("depth >= DEPTH or ", "")
    check("мутант убит: предел вложенности строк",
          G.decide("tmux '0 vastai'", deep.get, "auto") and not m.decide("tmux '0 vastai'", deep.get, "auto"))
finally:
    shutil.rmtree(root, ignore_errors=True)

print(f"\n{sum(results)}/{len(results)} прошли")
sys.exit(0 if all(results) else 1)
