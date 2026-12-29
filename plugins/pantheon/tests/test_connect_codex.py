#!/usr/bin/env python3
"""pantheon connect / disconnect — lib/connect.py (metis-1710).

Запуск: python3 -I plugins/pantheon/tests/test_connect_codex.py  (код выхода 0 — все прошли)
Временный HOME с чужими хуками: подключение дописывает свои записи в конец, отключение убирает только их, копия
прежнего файла — рядом, config.toml не меняется; испорченный файл не трогается; из-под агента — отказ; --status видит
подтверждение по хешу Codex (образцы сняты с codex app-server 0.179, hooks/list); connect без имени — список, один вопрос
и проба записанной команды настоящим переходником; папка Codex, которую ведёт Orca. Настоящие ~/.codex и ~/.claude не
читаются и не пишутся."""
import importlib.util
import json
import os
import pty
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
LIB = os.path.join(os.path.dirname(HERE), "lib")
ROOT = os.path.realpath(tempfile.mkdtemp(prefix="connect-codex-"))
HOME, BIN = os.path.join(ROOT, "home"), os.path.join(ROOT, "bin")
CODEX = os.path.join(HOME, ".codex")
FILE, CONFIG = os.path.join(CODEX, "hooks.json"), os.path.join(CODEX, "config.toml")
GUARD = os.path.join(HOME, ".claude/plugins/marketplaces/agent-kit/plugins/guard/hooks")
results = []


def check(name, cond, extra=""):
    results.append(bool(cond))
    print(("ok   " if cond else "FAIL ") + name + ("" if cond else f"  {extra}"))


def write(path, text):
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def read(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


for d in (CODEX, BIN):
    os.makedirs(d)
# настоящий плагин guard: проба после подключения запускает записанную команду хука
shutil.copytree(os.path.join(HERE, "..", "..", "guard"), os.path.dirname(GUARD),
                ignore=shutil.ignore_patterns("tests", "__pycache__"))
write(os.path.join(BIN, "codex"), "#!/bin/sh\necho codex-cli 0.179.0\n")
os.chmod(os.path.join(BIN, "codex"), 0o755)
ENV = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE", "PANTHEON", "CODEX", "ORCA", "GUARD"))} \
    | {"HOME": HOME, "PATH": BIN + ":/usr/bin:/bin"}
PANTHEON = [sys.executable, "-I", os.path.join(LIB, "pantheon.py")]


def cli(*args, tty=False, answer="", **env):
    """pantheon <args> → (код, вывод); tty — терминал на вводе, как у владельца, answer — что в нём набрано."""
    fds = pty.openpty() if tty else ()
    try:
        if answer:
            os.write(fds[0], (answer + "\n").encode())
        r = subprocess.run([*PANTHEON, *args], env={**ENV, **env}, stdin=fds[1] if tty else subprocess.DEVNULL,
                           capture_output=True, text=True, timeout=60)
    finally:
        for fd in fds:
            os.close(fd)
    return r.returncode, r.stdout + r.stderr


def run(*args, **kw):
    """pantheon connect codex <args>."""
    return cli("connect", "codex", *args, **kw)


def warn(**env):
    """Строка pantheon check о Codex ('' — молчит)."""
    code = "import sys, importlib.util as u; s = u.spec_from_file_location('c', sys.argv[1]); m = u.module_from_spec(s); " \
           "s.loader.exec_module(m); m.check()"
    r = subprocess.run([sys.executable, "-I", "-c", code, os.path.join(LIB, "connect.py")], env={**ENV, **env}, capture_output=True,
                       text=True, timeout=60)
    return r.stdout + r.stderr


def backups():
    return sorted(f for f in os.listdir(CODEX) if f.endswith(".bak"))


spec = importlib.util.spec_from_file_location("connect_t", os.path.join(LIB, "connect.py"))
C = importlib.util.module_from_spec(spec)
spec.loader.exec_module(C)

FOREIGN = {"description": "мои хуки", "hooks": {
    "PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "echo чужой"}]}],
    "Stop": [{"hooks": [{"type": "command", "command": "echo стоп"}]}]}}
write(FILE, json.dumps(FOREIGN, ensure_ascii=False))
os.chmod(FILE, 0o640)
write(CONFIG, 'model = "m"\n')
before = read(FILE)

code, out = run("--status")
check("--status до подключения: не подключён, версия Codex", code == 0 and "не подключён" in out and "0.179.0" in out, out)
check("check: не подключён — молчит", warn() == "" and warn(CODEX_HOME=os.path.join(ROOT, "nope")) == "", warn())
for mark in ("CLAUDECODE", "PANTHEON_ROLE", "CODEX_THREAD_ID", "CODEX_SESSION_ID"):
    for args in ((), ("--off",)):
        code, out = run(*args, tty=True, **{mark: "1"})
        check(f"из-под агента ({mark}) {' '.join(args) or 'подключение'} — отказ", code == 2 and "только владелец" in out, out)
check("--status из-под агента можно", run("--status", CLAUDECODE="1")[0] == 0)
check("отказы и --status файл не меняли", read(FILE) == before and not backups())

code, out = run()
data = json.loads(read(FILE))
check("подключение: код 0, проба прошла, говорит о выборе при запуске Codex и что не проверяется", code == 0
      and "проверка отвечает" in out and "после одного выбора" in out and "Trust all and continue" in out
      and "codex exec" in out and " /hooks" not in out and "--status" in out and "WebSearch" not in out, out)
check("чужие хуки есть — сказано, что выбор разрешит и их", "Review hooks" in out, out)
check("чужие записи целы и на прежних местах", data["description"] == "мои хуки" and data["hooks"]["Stop"] == FOREIGN["hooks"]["Stop"]
      and data["hooks"]["PreToolUse"][0] == FOREIGN["hooks"]["PreToolUse"][0], data)
pre = data["hooks"]["PreToolUse"][1]
check("своя запись: на всё, с onFailure=block и сроком", pre["matcher"] == "*" and pre["hooks"][0]["onFailure"] == "block"
      and pre["hooks"][0]["timeout"] == 15, pre)
check("PostToolUse и UserPromptSubmit — без onFailure",
      all("onFailure" not in data["hooks"][e][0]["hooks"][0] for e in ("PostToolUse", "UserPromptSubmit")))
command = pre["hooks"][0]["command"]
check("путь переходника — из копии маркетплейса от $HOME, без версии и без имени пользователя",
      command.count("$HOME/.claude/plugins/marketplaces/agent-kit/plugins/guard/hooks/") == 2 and HOME not in command, command)
check("прежний файл — рядом копией, права сохранены", len(backups()) == 1 and read(os.path.join(CODEX, backups()[0])) == before
      and os.stat(FILE).st_mode & 0o777 == 0o640, backups())
after = read(FILE)
code, out = run()
check("повтор ничего не меняет", code == 0 and read(FILE) == after and len(backups()) == 1, out)

# подтверждение: хеши записи — те, что посчитал сам Codex 0.179
HASHES = {"PreToolUse": "ef443eccf7f2592fb7c6ec55e31807e5d19613d6d773060fd88f4fa2a178b598",
          "PostToolUse": "9890d3096c6dc81cf6c4eccfa780a71c5b2a0cc5d432737712fb794955c28636",
          "UserPromptSubmit": "c0641bc342559220cc0ec954ad2d51098a5c90aeea9dfae24413b2359458fba7"}
check("хеш записи совпадает с хешем Codex", {e: C.entry_hash(e, g) for e, g in C.ours().items()}
      == {e: "sha256:" + h for e, h in HASHES.items()})
check("--status: не подтверждён — так и сказано", "не работает — хуки не подтверждены" in run("--status")[1])
check("check: не подтверждён — строка", warn().startswith("предупреждение · Codex:") and "не подтверждены" in warn(), warn())
trust = 'model = "m"\n' + "".join(f'[hooks.state."{FILE}:{label}:{i}:0"]\ntrusted_hash = "sha256:{HASHES[e]}"\n' for e, label, i in (
    ("PreToolUse", "pre_tool_use", 1), ("PostToolUse", "post_tool_use", 0), ("UserPromptSubmit", "user_prompt_submit", 0)))
write(CONFIG, trust)
check("--status: подтверждён", "хуки подтверждены" in run("--status")[1], run("--status")[1])
check("check: подключён и подтверждён — молчит", warn() == "", warn())
write(CONFIG, trust.replace(HASHES["PreToolUse"], "0" * 64))
check("--status: подтверждена другая запись — не работает", "не подтверждены" in run("--status")[1])
write(CONFIG, trust.replace("[hooks.state", "enabled = false\n[hooks.state", 2).replace("enabled = false\n", "", 1))
check("--status: хук выключен в Codex — не работает", "выключены в самом Codex" in run("--status")[1])
check("check: хук выключен — строка", "выключены" in warn(), warn())
write(CONFIG, trust)
os.rename(os.path.join(GUARD, "codex_gate.py"), os.path.join(GUARD, "x"))
check("--status: файла проверки нет — сказано", "файла проверки нет" in run("--status")[1])
check("check: файла проверки нет — строка", "файла проверки нет" in warn(), warn())
os.rename(os.path.join(GUARD, "x"), os.path.join(GUARD, "codex_gate.py"))

# старая своя запись обновляется на месте, чужая после неё не сдвигается
data["hooks"]["PreToolUse"][1]["hooks"][0]["timeout"] = 3
data["hooks"]["PreToolUse"].append({"hooks": [{"type": "command", "command": "echo поздний"}]})
write(FILE, json.dumps(data, ensure_ascii=False))
check("--status: старая запись — предлагает обновить", "старой записью" in run("--status")[1])
check("check: старая запись — строка", "старой записью" in warn(), warn())
run()
groups = json.loads(read(FILE))["hooks"]["PreToolUse"]
check("старая запись обновлена на своём месте", len(groups) == 3 and groups[1] == C.ours()["PreToolUse"]
      and groups[2]["hooks"][0]["command"] == "echo поздний", groups)

now = read(FILE)
code, out = run("--off")
check("--off без терминала — отказ", code == 2 and read(FILE) == now and "терминал" in out, out)
code, out = run("--off", tty=True)
left = json.loads(read(FILE))
check("--off убирает только свои записи", code == 0 and [g["hooks"][0]["command"] for g in left["hooks"]["PreToolUse"]]
      == ["echo чужой", "echo поздний"] and left["hooks"]["Stop"] == FOREIGN["hooks"]["Stop"]
      and set(left["hooks"]) == {"PreToolUse", "Stop"} and left["description"] == "мои хуки", left)
check("--off: копия прежнего файла есть", now in [read(os.path.join(CODEX, b)) for b in backups()])
check("--off повторно — нечего убирать", run("--off", tty=True)[0] == 0 and json.loads(read(FILE)) == left)
check("config.toml команда не меняла", read(CONFIG) == trust)

run()
trust_all = trust
for name, extra, off in (("hooks = false", "hooks = false", True), ("codex_hooks = false", "codex_hooks = false", True), ("hooks = true", "hooks = true", False),
                         ("hooks важнее codex_hooks", "codex_hooks = false\nhooks = true", False)):
    write(CONFIG, f"[features]\n{extra}\n")
    code, out = run("--status")
    check(f"[features] {name}: --status и check " + ("говорят, что хуки выключены" if off else "о выключении молчат"),
          ("хуки выключены в config.toml" in out) == off and ("хуки выключены в config.toml" in warn()) == off, out + warn())
check("--status: сказано, что проверяется и что нет", "permissions.deny" in out and "Не проверяется" in out and "app-server" in out, out)
write(CONFIG, trust_all)

# без имени: список, один вопрос; отключение — только свои записи
os.remove(FILE)
write(FILE, json.dumps(FOREIGN, ensure_ascii=False))
write(os.path.join(BIN, "gemini"), "#!/bin/sh\n")
os.chmod(os.path.join(BIN, "gemini"), 0o755)
start = read(FILE)
code, out = cli("connect")
check("без имени и без терминала — отказ с подсказкой, ничего не записано", code == 2 and "--yes" in out and read(FILE) == start, out)
code, out = cli("connect", "--yes", CLAUDECODE="1", PANTHEON_ROLE="x")
check("без имени из-под агента и с --yes — отказ", code == 2 and "только владелец" in out and read(FILE) == start, out)
code, out = cli("connect", tty=True, answer="нет")
check("без имени: список, вопрос, «нет» — ничего не записано", code == 0 and "Подключить?" in out and FILE in out
      and "Claude Code — подключать не нужно" in out and "пока не защищается: gemini" in out and read(FILE) == start, out)
code, out = cli("connect", tty=True, answer="да")
check("без имени, «да»: подключено, один вопрос", code == 0 and out.count("Подключить?") == 1 and C.MARK in read(FILE), out)
done = read(FILE)
code, out = cli("connect", tty=True)
check("всё уже подключено — вопроса нет, статус, файл тот же", code == 0 and "Подключить?" not in out
      and "уже подключён" in out and read(FILE) == done, out)
code, out = cli("connect", "--status", CLAUDECODE="1")
check("--status без имени", code == 0 and "Codex:" in out and "Claude Code" in out, out)
code, out = cli("disconnect", tty=True, answer="нет")
check("disconnect без имени, «нет» — записи на месте", code == 0 and "Отключить?" in out and read(FILE) == done, out)
code, out = cli("disconnect", "--yes")
check("disconnect без терминала — отказ и с --yes", code == 2 and read(FILE) == done, out)
code, out = cli("disconnect", tty=True, answer="да")
check("disconnect без имени убирает свои записи, чужие целы", code == 0 and json.loads(read(FILE)) == FOREIGN, out)
code, out = cli("disconnect", tty=True)
check("отключать нечего — без вопроса", code == 0 and "убирать нечего" in out and "Отключить?" not in out, out)
code, out = cli("connect", "--yes")
check("--yes без терминала подключает без вопроса", code == 0 and "Подключить?" not in out and C.MARK in read(FILE), out)
check("disconnect <имя> — без вопроса", cli("disconnect", "codex", tty=True)[0] == 0 and json.loads(read(FILE)) == FOREIGN)

# проба: переходник, который всё пропускает, — «не работает»
gate = read(os.path.join(GUARD, "codex_gate.py"))
write(os.path.join(GUARD, "codex_gate.py"), "raise SystemExit(0)\n")
code, out = run()
check("проба не прошла — «не работает» с причиной, код 1", code == 1 and "не работает — проверка не запретила" in out, out)
write(os.path.join(GUARD, "codex_gate.py"), gate)

# CODEX_HOME из вкладки Orca с дополнительной учёткой — пишем в ~/.codex; любой другой — уважаем
for name, orca, extra in (("учётка", "Library/Application Support/orca/codex-accounts/a1/home", {}),
                          ("общая копия", "data/codex-runtime-home/home", {"ORCA_CODEX_HOME": "same"})):
    folder = os.path.join(HOME, orca)
    os.makedirs(folder)
    os.remove(FILE)
    env = {"CODEX_HOME": folder} | {k: folder for k in extra}
    code, out = run(**env)
    check(f"Orca, {name}: запись в ~/.codex, сказано; статус смотрит туда же", code == 0 and "Orca" in out and os.path.exists(FILE)
          and not os.listdir(folder) and "не работает — хуки не подтверждены" in run("--status", **env)[1], out)
own = os.path.join(ROOT, "codex-accounts", "mine", "home")
os.makedirs(own)
check("свой CODEX_HOME уважается", run(CODEX_HOME=own)[0] == 0 and os.path.exists(os.path.join(own, "hooks.json")))
os.remove(os.path.join(BIN, "gemini"))

write(FILE, "{ " + C.MARK)
check("check: испорчен файл с нашей записью — строка, а не падение", warn().startswith("предупреждение · Codex:"), warn())
write(FILE, "{")
check("check: испорчен чужой файл — молчит", warn() == "", warn())
check("pantheon check зовёт эту проверку", '_plugin_map_mod("connect").check()' in read(os.path.join(LIB, "pantheon.py")))
for name, text in {"не JSON": "{", "список": "[]", "группы не списком": '{"hooks": {"Stop": {}}}'}.items():
    write(FILE, text)
    code, out = run()
    check(f"испорченный hooks.json ({name}) — отказ, файл цел", code == 1 and read(FILE) == text and "не менял" in out, out)
write(FILE, json.dumps({"hooks": {"PreToolUse": [{"matcher": "x"}]}}))
code, out = run()
check("чужая группа без hooks — подключено, итог без падения", code == 0 and C.MARK in read(FILE) and "Traceback" not in out, out)
os.remove(FILE)
check("файла нет — создаётся со своими записями", run()[0] == 0 and json.loads(read(FILE)) == {"hooks": {e: [g] for e, g in C.ours().items()}})
os.remove(FILE)
os.remove(os.path.join(GUARD, "codex_gate.py"))
check("переходника ещё нет в установленном плагине — отказ, ничего не записано", run()[0] == 1 and not os.path.exists(FILE))
check("нет папки Codex — отказ", run(CODEX_HOME=os.path.join(ROOT, "nope"))[0] == 1)
check("неизвестный ключ — код 2", run("--force")[0] == 2)

shutil.rmtree(ROOT, ignore_errors=True)
print(f"\n{sum(results)}/{len(results)}")
sys.exit(0 if all(results) else 1)
