#!/usr/bin/env python3
"""pantheon connect kimi — lib/connect.py (metis-1713).

Запуск: python3 -I plugins/pantheon/tests/test_connect_kimi.py  (код выхода 0 — все прошли)
Временный HOME: свой блок в конце config.toml, чужой текст цел и после отключения файл тот же побайтно; `hooks = [...]` и
испорченный файл не трогаются; управляемая политика; старый guard без переходника Kimi. Переходник — подставной (запись
в config.toml запрещает, остальное пропускает). Настоящий ~/.kimi-code не читается и не пишется."""
import os
import pty
import subprocess
import sys
import tempfile
import tomllib

LIB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lib")
ROOT = os.path.realpath(tempfile.mkdtemp(prefix="connect-kimi-"))
HOME, BIN, MANAGED = os.path.join(ROOT, "home"), os.path.join(ROOT, "bin"), os.path.join(ROOT, "managed")
KIMI = os.path.join(HOME, ".kimi-code")
CONFIG = os.path.join(KIMI, "config.toml")
GUARD = os.path.join(HOME, ".claude/plugins/marketplaces/agent-kit/plugins/guard/hooks")
results = []


def check(name, cond, extra=""):
    results.append(bool(cond))
    print(("ok   " if cond else "FAIL ") + name + ("" if cond else f"  {extra}"))


def write(path, text):
    with open(path, "wb") as fh:
        fh.write(text.encode())


def read(path=CONFIG):
    with open(path, "rb") as fh:
        return fh.read().decode()


for d in (KIMI, BIN, GUARD, MANAGED):
    os.makedirs(d)
write(os.path.join(BIN, "kimi"), "#!/bin/sh\n")
os.chmod(os.path.join(BIN, "kimi"), 0o755)
write(os.path.join(GUARD, "python.sh"), 'exec /usr/bin/env python3 "$@"\n')
write(os.path.join(GUARD, "hooks.json"), "{}")
GATE = os.path.join(GUARD, "kimi_gate.py")
write(GATE, "import sys\nsys.exit(2 if 'config.toml' in sys.stdin.read() else 0)\n")
ENV = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE", "PANTHEON", "CODEX", "ORCA", "GUARD", "KIMI"))} \
    | {"HOME": HOME, "PATH": BIN + ":" + os.path.dirname(sys.executable) + ":/usr/bin:/bin", "KIMI_CODE_MANAGED_DIR": MANAGED}


def cli(*args, tty=True, **env):
    """pantheon <args> → (код, вывод); tty — терминал на вводе, как у владельца."""
    fds = pty.openpty() if tty else ()
    try:
        r = subprocess.run([sys.executable, "-I", os.path.join(LIB, "pantheon.py"), *args], env={**ENV, **env},
                           stdin=fds[1] if tty else subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
    finally:
        for fd in fds:
            os.close(fd)
    return r.returncode, r.stdout + r.stderr


def hooks():
    return tomllib.loads(read()).get("hooks", [])


FOREIGN = ('# мои настройки\ndefault_model = "m"  # важно\n\n[[hooks]]\nevent = "Stop"\ncommand = "echo stop"\n\n'
           '[services.search]\nbase_url = "https://example.invalid"\n')

for label, start in (("обычный файл", FOREIGN), ("без перевода строки в конце", FOREIGN[:-1]),
                     ("CRLF", FOREIGN.replace("\n", "\r\n")), ("пустой", "")):
    write(CONFIG, start)
    code, out = cli("connect", "kimi")
    linked = read()
    check(f"{label}: подключение, проба прошла, чужой текст на месте", code == 0 and "защита действует" in out
          and "Kimi действие пропустит" in out and linked.startswith(start) and len(hooks()) == 3 + start.count("[[hooks]]"), out)
    code, out = cli("disconnect", "kimi")
    check(f"{label}: отключение возвращает файл побайтно", code == 0 and read() == start, repr(read()))

write(CONFIG, FOREIGN)
cli("connect", "kimi")
linked = read()
pre = [h for h in hooks() if "kimi_gate.py" in h["command"]]
check("три записи; || exit 2 только в PreToolUse", [h["event"] for h in pre] == ["PreToolUse", "PostToolUse", "UserPromptSubmit"]
      and [h["command"].endswith("|| exit 2") for h in pre] == [True, False, False] and {h["timeout"] for h in pre} == {20}, pre)
check("повтор ничего не меняет", cli("connect", "kimi")[0] == 0 and read() == linked)
check("--status: подключён, честная строка", "подключён. Если сама проверка" in cli("connect", "kimi", "--status")[1])
check("из-под агента — отказ", cli("connect", "kimi", CLAUDECODE="1", PANTHEON_ROLE="x")[0] == 2 and read() == linked)

write(CONFIG, linked.replace("timeout = 20", "timeout = 3"))
check("--status: старая запись", "старой записью" in cli("connect", "kimi", "--status")[1])
cli("connect", "kimi")
check("старая запись обновлена, чужое цело", read() == linked, read())

# Kimi переписала файл: меток и комментариев нет
write(CONFIG, "".join(x for x in linked.splitlines(True) if not x.startswith("#")))
code, out = cli("disconnect", "kimi")
check("без меток отключение убирает только свои таблицы", code == 0 and hooks() == [{"event": "Stop", "command": "echo stop"}]
      and tomllib.loads(read())["services"]["search"], read())

# от прежнего блока осталась метка «начало» без «конца», ниже — текст владельца
for label, own in (("комментарии", "# моя заметка\n"), ("комментарий и таблица", "# моя заметка\n[mine]\na = 1\n")):
    write(CONFIG, FOREIGN + "# pantheon: начало\n" + own)
    on, off = cli("connect", "kimi")[0], cli("disconnect", "kimi")[0]
    check(f"обрезанный блок, ниже {label}: отключается, чужое на месте", (on, off) == (0, 0) and own in read()
          and len(hooks()) == 1, read())

for name, text, want in (("hooks = [...]", 'hooks = [{ event = "Stop", command = "x" }]\n', "hooks = [...]"),
                         ("не TOML", "model = \n", "не читается как TOML")):
    write(CONFIG, text)
    code, out = cli("connect", "kimi")
    check(f"{name}: понятный отказ, файл не тронут", code == 1 and want in out and read() == text, out)

os.remove(CONFIG)
check("нет config.toml — создаётся", cli("connect", "kimi")[0] == 0 and len(hooks()) == 3)

write(os.path.join(MANAGED, "policy.toml"), '[hooks]\ndisabled = ["PreTool*"]\n')
check("политика hooks.disabled: записан, но не работает", "не работает" in cli("connect", "kimi", "--status")[1])
write(os.path.join(MANAGED, "policy.toml"), "[hooks]\nallow_managed_only = true\n")
code, out = cli("connect", "kimi")
check("политика allow_managed_only: подключение не обещает защиту", code == 1 and "не работает" in out
      and "защита действует" not in out, out)
os.remove(os.path.join(MANAGED, "policy.toml"))

cli("disconnect", "kimi")
os.rename(GATE, GATE + ".x")
start = read()
code, out = cli("connect", "--yes")
check("без имени и старый guard: строка про новую версию, код 0", code == 0 and "Kimi — нужна новая версия плагинов" in out
      and read() == start, f"{code} {out}")
code, out = cli("connect", "kimi")
check("по имени при старом guard — отказ без записи", code == 1 and "нужна новая версия" in out and read() == start, out)
write(CONFIG, linked)
check("подключён, а переходника нет — сказано", "файла проверки нет" in cli("connect", "kimi", "--status")[1])

print(f"\n{sum(results)}/{len(results)}")
sys.exit(0 if all(results) else 1)
