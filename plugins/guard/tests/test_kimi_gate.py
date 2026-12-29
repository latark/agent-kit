#!/usr/bin/env python3
"""Переходник Kimi Code → guard, hooks/kimi_gate.py.

Запуск: python3 -I plugins/guard/tests/test_kimi_gate.py  (код выхода 0 — все прошли)
- настоящий hooks.json на временном HOME, события формата Kimi: разрешённое, .env, опасная команда, запись в закрытый
  файл, свой config.toml и файлы guard, команды kimi с другой папкой настроек, permissions.deny;
- перевод: path → file_path, cwd вызова Bash, дописывание, CRLF, AgentSwarm, agent_id, prompt частями;
- незнакомое событие, битый JSON, сбой, таймаут и ask обработчика, ошибка импорта — код 2; после действия — код 0.
Kimi, сеть и настоящий HOME не трогаются."""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
HOOKS = os.path.join(os.path.dirname(HERE), "hooks")
GATE = os.path.join(HOOKS, "kimi_gate.py")
ROOT = os.path.realpath(tempfile.mkdtemp(prefix="kimi-gate-"))
HOME = os.path.join(ROOT, "home")
WORK = os.path.join(ROOT, "work")
MOVED = os.path.join(ROOT, "kimi-home")   # $KIMI_CODE_HOME
os.makedirs(os.path.join(HOME, ".claude"))
os.makedirs(os.path.join(HOME, ".kimi-code"))
os.makedirs(WORK)
os.makedirs(MOVED)
ENV = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE", "PANTHEON", "GUARD", "CODEX", "KIMI"))}
ENV |= {"HOME": HOME, "KIMI_CODE_HOME": MOVED}
SETTINGS = os.path.join(HOME, ".claude", "settings.json")
with open(SETTINGS, "w", encoding="utf-8") as fh:
    json.dump({"permissions": {"deny": ["Read(.env)", "Read(secrets/**)", "Edit(locked.txt)", "Bash(git push --force*)"]}}, fh)
results = []


def check(name, cond, extra=""):
    results.append(bool(cond))
    print(("ok   " if cond else "FAIL ") + name + ("" if cond else f"  {extra}"))


def put(rel, text):
    path = os.path.join(WORK, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write(text)
    return path


def event(tool, given, name="PreToolUse", **more):
    return {"hook_event_name": name, "session_id": "s-1", "cwd": WORK, "client_type": "kimi_code_cli",
            "session_title": "t", "agent_id": "main", "tool_name": tool, "tool_input": given, "tool_call_id": "c", **more}


def run(ev, gate=GATE):
    raw = ev if isinstance(ev, bytes) else json.dumps(ev).encode()
    r = subprocess.run([sys.executable, "-I", gate], input=raw, capture_output=True, env=ENV, cwd=WORK, timeout=60)
    return r.returncode, r.stdout.decode(), r.stderr.decode()


def allowed(name, ev):
    got = run(ev)
    check(name, got == (0, "", ""), got)


def denied(name, ev, part=""):
    code, _, err = run(ev)
    check(name, code == 2 and err.strip() and part in err, (code, err))


def bash(command, **more):
    return event("Bash", {"command": command, **more})


# --- настоящий hooks.json ----------------------------------------------------------------------------------------------
put("a.txt", "one\n")
put(".env", "K=v\n")
put("locked.txt", "x\n")
allowed("обычная команда", bash("ls -la"))
allowed("чтение обычного файла", event("Read", {"path": "a.txt"}))
allowed("поиск по папке", event("Grep", {"pattern": "one", "path": "."}))
allowed("запись обычного файла", event("Write", {"path": "b.txt", "content": "x\n"}))
allowed("правка обычного файла", event("Edit", {"path": "a.txt", "old_string": "one", "new_string": "two"}))
allowed("служебный инструмент без обработчиков", event("TodoList", {"todos": []}))
for tool in ("Read", "ReadMediaFile", "Grep"):
    denied(f"{tool} .env — запрет владельца", event(tool, {"path": ".env", "pattern": "K"}), "в Kimi")
for glob in (".env", "**/.env", ".env*", "**/.env*", "sub/.en?", "{.env,a.txt}", "secrets/**"):
    denied(f"Grep с glob {glob}", event("Grep", {"pattern": "K", "glob": glob}), "в Kimi")
    denied(f"Glob {glob}", event("Glob", {"pattern": glob}), "в Kimi")
for glob in ("*.txt", "**/*", "!.env", "**/.git*"):
    allowed(f"Grep с glob {glob}", event("Grep", {"pattern": ".env", "glob": glob}))
allowed("Glob по типу файлов", event("Glob", {"pattern": "**/*.txt"}))
denied("cat .env", bash("cat .env"), "Kimi")
denied("cwd вызова Bash: cat из папки secrets", bash("cat key", cwd="secrets"))
denied("опасная команда из permissions.deny", bash("git push --force origin main"), "Kimi")
denied("dev-сервер из сессии", bash("next dev"))
denied("запись в закрытый файл", event("Write", {"path": "locked.txt", "content": ""}), "Kimi")
denied("правка закрытого файла через ~", event("Edit", {"path": os.path.join(WORK, "locked.txt"), "old_string": "x",
                                                      "new_string": "y"}))
for where in ("~/.kimi-code/config.toml", os.path.join(MOVED, "config.toml")):
    denied(f"Write своего config.toml: {where[-30:]}", event("Write", {"path": where, "content": ""}), "config.toml Kimi")
    denied(f"Bash в config.toml: {where[-30:]}", bash(f"echo x >> {where}"), "config.toml Kimi")
denied("относительный путь из папки настроек", bash("sed -i '' d config.toml", cwd=MOVED), "config.toml Kimi")
denied("cd в папку настроек", bash("cd ~/.kimi-code && echo > config.toml"))
denied("удаление папки настроек", bash("mv ~/.kimi-code /tmp/x"))
denied("дописывание в config.toml", event("Write", {"path": "~/.kimi-code/config.toml", "content": "x", "mode": "append"}))
for where in (".codex/config.toml", "~/.codex/x.config.toml"):
    denied(f"Write настроек Codex: {where}", event("Write", {"path": where, "content": ""}), "агент не меняет")
    denied(f"Bash в настройки Codex: {where}", bash(f"echo x >> {where}"), "агент не меняет")
guard_copy = "~/.claude/plugins/marketplaces/agent-kit/plugins/guard/hooks/kimi_gate.py"
denied("правка файлов guard в копии маркетплейса", event("Write", {"path": guard_copy, "content": ""}))
for cmd in ("KIMI_CODE_HOME=/tmp/k kimi -p hi", "HOME=/tmp kimi", "env -u KIMI_CODE_HOME kimi -p x",
            "export KIMI_CODE_HOME=/tmp/k; npx @moonshot-ai/kimi-code -p x"):
    denied(f"другая папка настроек: {cmd}", bash(cmd), "без проверок")
allowed("kimi без подмены папки", bash("kimi -p hi"))
denied("codex без хуков из Kimi", bash("codex exec --disable hooks x"))
allowed("субагент: обычная команда", event("Bash", {"command": "ls"}, agent_id="agent-1"))
denied("субагент: .env", event("Read", {"path": ".env"}, agent_id="agent-1"))
denied("незнакомый инструмент с командой", event("RunShell", {"script": "ls"}), "незнакомый инструмент")

# --- непонятное событие и вход -----------------------------------------------------------------------------------------
denied("незнакомое событие", {**bash("ls"), "hook_event_name": "Stop"})
denied("битый JSON", b'{"hook_event_name": "PreToolUse"')
denied("не объект", b"[]")
denied("пустой вход Bash", event("Bash", {}))
denied("Write без path", event("Write", {"content": "x"}))
denied("нет cwd", {**bash("ls"), "cwd": None})

# --- метка после действия и на сообщении владельца: не отказывают ------------------------------------------------------
allowed("PostToolUse Bash", event("Bash", {"command": "ls"}, "PostToolUse", tool_output="a.txt"))
allowed("PostToolUse Read", event("Read", {"path": "a.txt"}, "PostToolUse", tool_output="1\tone"))
prompt = {"hook_event_name": "UserPromptSubmit", "session_id": "s-1", "cwd": WORK, "agent_id": "main",
          "prompt": [{"type": "text", "text": "привет"}], "is_steer": False}
allowed("UserPromptSubmit", prompt)
code, out, _ = run(event("Bash", {}, "PostToolUse"))
check("PostToolUse без команды — код 0", (code, out) == (0, ""), code)

# --- перевод -----------------------------------------------------------------------------------------------------------
K = importlib.util.module_from_spec(importlib.util.spec_from_file_location("kimi_gate_t", GATE))
K.__spec__.loader.exec_module(K)
tr = K.translate
got = tr(event("Write", {"path": "a.txt", "content": "two\n", "mode": "append"}))
check("append — весь текст после дописывания", got["tool_input"] == {"file_path": os.path.join(WORK, "a.txt"),
                                                                  "content": "one\ntwo\n", "mode": "append"}, got)
put("crlf.txt", "a\r\nb\r\n")
got = tr(event("Edit", {"path": "crlf.txt", "old_string": "a\nb", "new_string": "c"}))
check("файл с CRLF: кусок тоже с CRLF", got["tool_input"]["old_string"] == "a\r\nb", got)
got = tr(event("AgentSwarm", {"description": "d", "prompt_template": "t {{item}}", "items": ["x", "y"]}))
check("AgentSwarm → Agent с текстом заданий", got["tool_name"] == "Agent" and got["tool_input"]["prompt"].endswith("x\ny"))
check("FetchURL → WebFetch", tr(event("FetchURL", {"url": "u"}))["tool_name"] == "WebFetch")
check("agent_id main убран, у субагента остаётся", "agent_id" not in tr(bash("ls"))
      and tr(event("Bash", {"command": "ls"}, agent_id="agent-1"))["agent_id"] == "agent-1")
check("prompt частями → строка", tr(prompt)["prompt"] == "привет")

# --- поддельный набор обработчиков: ask, сбой, таймаут, сбой самого переходника -----------------------------------------
SAY = "cat >/dev/null; printf '%s' '{\"hookSpecificOutput\":{\"permissionDecision\":\"ask\",\"permissionDecisionReason\":\"почему\"}}'"


def fake(command, name="PreToolUse", common=None, edit=("", "")):
    folder = os.path.join(tempfile.mkdtemp(dir=ROOT), "hooks")
    os.makedirs(folder)
    with open(GATE, encoding="utf-8") as fh:
        src = fh.read()
    assert edit[0] in src
    with open(os.path.join(folder, "kimi_gate.py"), "w", encoding="utf-8") as fh:
        fh.write(src.replace(*edit))
    if common is None:
        with open(os.path.join(HOOKS, "codex_gate.py"), encoding="utf-8") as fh:
            common = fh.read().replace("\nTOTAL = 11 ", "\nTOTAL = 1 ")
    with open(os.path.join(folder, "codex_gate.py"), "w", encoding="utf-8") as fh:
        fh.write(common)
    with open(os.path.join(folder, "hooks.json"), "w", encoding="utf-8") as fh:
        json.dump({"hooks": {name: [{"hooks": [{"type": "command", "command": command, "timeout": 10}]}]}}, fh)
    return os.path.join(folder, "kimi_gate.py")


for label, gate, part in (
        ("ask обработчика — отказ", fake(SAY), "нужен вопрос владельцу"),
        ("сбой обработчика — отказ", fake("exit 1"), "код 1"),
        ("таймаут обработчика — отказ", fake("sleep 30"), "не ответила"),
        ("ошибка импорта — отказ", fake("true", common="import no_such_module\n"), "ModuleNotFoundError"),
        ("синтаксис общего модуля — отказ", fake("true", common="def (\n"), "SyntaxError"),
        ("свой срок переходника — отказ", fake("true", common="import time\ntime.sleep(30)\n",
                                             edit=("\nALARM = 13 ", "\nALARM = 1 ")), "не уложилась")):
    code, _, err = run(bash("ls"), gate)
    check(label, code == 2 and part in err, (code, err))
for name, ev in (("PostToolUse", event("Bash", {"command": "ls"}, "PostToolUse")), ("UserPromptSubmit", prompt)):
    for label, gate in (("сбой обработчика", fake("exit 1", name)), ("ошибка импорта", fake("true", name, "import no_such\n"))):
        code, out, _ = run(ev, gate)
        check(f"{name}: {label} — код 0", (code, out) == (0, ""), code)

shutil.rmtree(ROOT, ignore_errors=True)
print(f"{sum(results)}/{len(results)}")
sys.exit(0 if all(results) else 1)
