#!/usr/bin/env python3
"""Копия личной выжимки по policy.toml [private_extract] (metis-0889, lib/private_extract.py): плановый проход пишет
копию с sha источника в шапке, `pantheon check` предупреждает о расхождении.

Запуск: python3 -I plugins/pantheon/tests/test_private_extract.py  (код выхода 0 — все прошли)
Всё на временных HOME и STATE; имена папок вымышленные; настоящие ~/ai и ~/.claude не читаются и не пишутся.
"""
import atexit
import importlib.util
import os
import shutil
import stat
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
LIB = os.path.join(os.path.dirname(HERE), "lib")
sys.path.insert(0, HERE)
from _py311 import mkroot  # noqa: E402

ROOT = os.path.realpath(mkroot("private-extract-"))
atexit.register(shutil.rmtree, ROOT, True)

CHECKS, FAILS = [], []


def check(name, cond, extra=""):
    CHECKS.append(name)
    if not cond:
        FAILS.append(name)
        print(f"FAIL {name} {extra}")


spec = importlib.util.spec_from_file_location("private_extract_under_test", os.path.join(LIB, "private_extract.py"))
M = importlib.util.module_from_spec(spec)
spec.loader.exec_module(M)

SECRET = "СЕКРЕТ-СУММА-12345"
SRC_TEXT = f"# выжимка\n{SECRET}\n".encode()
ALERTS, CLEARED = [], []
os.environ.pop("PANTHEON_DRYRUN", None)


def put(path, data, mode=0o600):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(data)
    os.chmod(path, mode)


def get(path):
    with open(path, "rb") as fh:
        return fh.read()


class World:
    """Свой HOME на случай: ~/ai/a/src.md → ~/ai/b/copy.md."""
    n = 0

    def __init__(self, pairs='[["~/ai/a/src.md", "~/ai/b/copy.md"]]', source=SRC_TEXT, section=True):
        World.n += 1
        self.home = os.path.join(ROOT, f"w{World.n}")
        self.ai = os.path.join(self.home, "ai")
        self.state = os.path.join(self.home, "state")
        self.src = os.path.join(self.ai, "a", "src.md")
        self.dst = os.path.join(self.ai, "b", "copy.md")
        os.makedirs(os.path.dirname(self.dst))
        os.makedirs(os.path.dirname(self.src))
        if source is not None:
            put(self.src, source, 0o644)
        self.policy(f"[private_extract]\npairs = {pairs}\n" if section else "[private]\n")
        ALERTS.clear()
        CLEARED.clear()
        M.configure(self.home, self.ai, self.state, lambda *a: ALERTS.append(a), CLEARED.append, lambda t: "T")

    def policy(self, text):
        put(os.path.join(self.home, ".claude", "pantheon", "policy.toml"), text.encode())

    def log(self):
        try:
            return get(os.path.join(self.state, "logs", "tick.log")).decode()
        except FileNotFoundError:
            return ""

    def said(self, out=None):
        return f"{out}{ALERTS}{self.log()}"


def header(data):
    return M.HEADER.format(M.sha(data)).encode()


def printed(fn):
    import contextlib
    import io
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        fn()
    return buf.getvalue()


# [копия] копии нет — пишется с шапкой и 0600, повторный проход не переписывает
w = World()
out = M.tick(0)
check("копия: шапка с sha и байты источника", get(w.dst) == header(SRC_TEXT) + SRC_TEXT)
check("копия: права 0600", stat.S_IMODE(os.stat(w.dst).st_mode) == 0o600)
check("копия: строка о записи и в журнале", out and "записана" in out and "private-extract: " in w.log(), out)
check("копия: тревоги нет, снята", not ALERTS and M.ALERT_KEY in CLEARED)
check("копия: текста файла нет в выводе и журнале", SECRET not in w.said(out))
os.utime(w.dst, ns=(1, 1))
log_before = w.log()
check("не изменился: проход молчит", M.tick(1) is None and w.log() == log_before)
check("не изменился: копия не переписана", os.stat(w.dst).st_mtime_ns == 1)
check("не изменился: check молчит", printed(M.check) == "")

# [отстала] источник изменился
new = SRC_TEXT + b"more\n"
put(w.src, new, 0o644)
warn = printed(M.check)
check("отстала: check предупреждает", "отстала" in warn and M.sha(new)[:12] in warn and SECRET not in warn, warn)
check("отстала: check ничего не пишет", get(w.dst) == header(SRC_TEXT) + SRC_TEXT)
M.tick(2)
check("отстала: проход переписал", get(w.dst) == header(new) + new)

# [права] копия не 0600
os.chmod(w.dst, 0o644)
check("права: check предупреждает", "не 0600" in printed(M.check))
M.tick(3)
check("права: проход вернул 0600", stat.S_IMODE(os.stat(w.dst).st_mode) == 0o600)

# [шапка] тело равно источнику, а sha в шапке старый — переписать без потерь
put(w.dst, header(b"old") + new)
M.tick(4)
check("старая шапка при верном теле: переписана", get(w.dst) == header(new) + new and not ALERTS)

# [руками] правленая копия не затирается
edited = header(new) + new + b"manual\n"
put(w.dst, edited)
M.tick(5)
check("правка: не затёрта", get(w.dst) == edited)
check("правка: тревога", ALERTS and ALERTS[0][0] == M.ALERT_KEY and "правлена руками" in ALERTS[0][2], ALERTS)
check("правка: без текста файлов", SECRET not in w.said(printed(M.check)))
check("правка: check предупреждает", "правлена руками" in printed(M.check))
put(w.src, new + b"2\n", 0o644)
M.tick(6)
check("правка и новый источник: не затёрта", get(w.dst) == edited)

w = World()
put(w.dst, b"hand made\n")
M.tick(0)
check("без шапки: не затёрта, тревога", get(w.dst) == b"hand made\n" and "правлена руками" in str(ALERTS), ALERTS)
os.unlink(w.dst)
M.tick(1)
check("убрали копию: собрана заново", get(w.dst) == header(SRC_TEXT) + SRC_TEXT)

# [нет источника] копия цела, предупреждение
w = World()
M.tick(0)
os.unlink(w.src)
ALERTS.clear()
M.tick(1)
check("нет источника: копия цела", get(w.dst) == header(SRC_TEXT) + SRC_TEXT)
check("нет источника: тревога", "источника нет" in str(ALERTS), ALERTS)
check("нет источника: check предупреждает", "источника нет" in printed(M.check))


def refused(name, w, needle):
    out = M.tick(0)
    warn = printed(M.check)
    check(f"отказ {name}: тревога и check", needle in str(ALERTS) and needle in warn, f"{ALERTS} {warn}")
    check(f"отказ {name}: без текста файлов", SECRET not in w.said(out) + warn)


# [отказ] пути и ссылки
outside = os.path.join(ROOT, "outside.md")
put(outside, SRC_TEXT)
w = World(pairs=f'[["{outside}", "~/ai/b/copy.md"]]')
refused("источник вне ~/ai", w, "вне ~/ai")
check("источник вне ~/ai: копии нет", not os.path.lexists(w.dst))

w = World(pairs=f'[["~/ai/a/src.md", "{ROOT}/outside-copy.md"]]')
refused("копия вне ~/ai", w, "вне ~/ai")
check("копия вне ~/ai: не создана", not os.path.lexists(os.path.join(ROOT, "outside-copy.md")))

w = World(pairs='[["~/ai/a/../a/src.md", "~/ai/b/copy.md"]]')
refused("«..»", w, "с «..»")
w = World(pairs='[["a/src.md", "~/ai/b/copy.md"]]')
refused("относительный путь", w, "не абсолютный")

w = World(source=None)
os.symlink(outside, w.src)
refused("источник — ссылка", w, "ссылка на пути")
check("источник — ссылка: копии нет", not os.path.lexists(w.dst))

w = World()
target = os.path.join(w.ai, "b", "target.md")
put(target, b"keep\n")
os.symlink(target, w.dst)
refused("копия — ссылка", w, "ссылка на пути")
check("копия — ссылка: цель цела", get(target) == b"keep\n" and os.path.islink(w.dst))

w = World()
os.rmdir(os.path.dirname(w.dst))
os.symlink(os.path.dirname(w.src), os.path.dirname(w.dst))
refused("папка копии — ссылка", w, "ссылка на пути")

w = World(pairs='[["~/ai/a/src.md", "~/ai/a/src.md"]]')
refused("копия = источник", w, "один файл")
check("копия = источник: источник цел", get(w.src) == SRC_TEXT)

w = World(pairs='[["~/ai/a/src.md", "~/ai/b/copy.md"], ["~/ai/a/two.md", "~/ai/b/copy.md"]]')
put(os.path.join(w.ai, "a", "two.md"), b"two\n")
refused("две пары в одну копию", w, "уже названа")
check("две пары в одну копию: первая записана", get(w.dst) == header(SRC_TEXT) + SRC_TEXT)

w = World(source=None)
os.mkdir(w.src)
refused("источник — папка", w, "не обычный файл")

w = World(source=None)
os.mkfifo(w.src)
refused("источник — fifo", w, "не обычный файл")

if os.geteuid() != 0:
    w = World()
    os.chmod(w.src, 0)
    refused("источник не читается (не «нет источника»)", w, "не прочитать")
    os.chmod(w.src, 0o600)

link = os.path.join(ROOT, "read-link")
os.symlink(outside, link)
try:
    M.read(link)
    followed = True
except M.Refused:
    followed = False
check("read не идёт по ссылке (подмена после resolve)", not followed)

# [сбой записи]
w = World(pairs='[["~/ai/a/src.md", "~/ai/none/copy.md"]]')
M.tick(0)
check("нет папки копии: тревога, папка не создана",
      "не записана" in str(ALERTS) and not os.path.exists(os.path.join(w.ai, "none")), ALERTS)

w = World()
put(w.dst, header(b"old") + b"old")
real_replace = os.replace


def broken(*_a):
    raise OSError(28, "No space left on device")


os.replace = broken
try:
    M.tick(0)
finally:
    os.replace = real_replace
check("сбой записи: тревога с причиной", "не записана: No space left" in str(ALERTS), ALERTS)
check("сбой записи: старая копия цела, временного файла нет",
      get(w.dst) == header(b"old") + b"old" and os.listdir(os.path.dirname(w.dst)) == ["copy.md"])

# [раздел] нет раздела, пустой список, неверный вид, битый policy.toml, нет файла
for name, kw in (("раздела нет", {"section": False}), ("пустой список", {"pairs": "[]"})):
    w = World(**kw)
    out = M.tick(0)
    check(f"{name}: ничего не делается", out is None and not ALERTS and not os.path.exists(w.state)
          and not os.path.exists(w.dst) and printed(M.check) == "")

for bad in ('"x"', '[["~/ai/a/src.md"]]', '[["~/ai/a/src.md", ""]]', '[["~/ai/a/src.md", 1]]', '["ab"]'):
    w = World(pairs=bad)
    M.tick(0)
    check(f"неверный pairs {bad}: тревога и check",
          "нужен pairs" in str(ALERTS) and "нужен pairs" in printed(M.check) and not os.path.exists(w.dst), ALERTS)

w = World()
w.policy("private_extract = 1\n")
M.tick(0)
check("раздел не таблица: тревога", "нужен pairs" in str(ALERTS), ALERTS)

w = World()
w.policy("[private_extract\n")
M.tick(0)
check("битый policy.toml: тревога", "не читается (TOMLDecodeError)" in str(ALERTS), ALERTS)

w = World()
os.unlink(os.path.join(w.home, ".claude", "pantheon", "policy.toml"))
check("нет policy.toml: тихо", M.tick(0) is None and not ALERTS)

# [dryrun]
w = World()
os.environ["PANTHEON_DRYRUN"] = "1"
try:
    out = M.tick(0)
finally:
    os.environ.pop("PANTHEON_DRYRUN")
check("dryrun: ничего не пишет", out is None and not os.path.exists(w.dst) and not ALERTS and not CLEARED)

# [check через CLI] загрузчик и проводка в `pantheon check`
w = World()
put(w.dst, b"hand made\n")
env = {"PATH": os.environ.get("PATH", ""), "HOME": w.home, "PANTHEON_HOME": os.path.join(w.home, "prytaneum"),
       "PANTHEON_STATE": w.state, "PANTHEON_NO_NOTIFY": "1"}
os.makedirs(env["PANTHEON_HOME"])
r = subprocess.run([sys.executable, "-I", os.path.join(LIB, "run.py"), "check"], env=env, capture_output=True,
                   text=True, timeout=120)
check("CLI check: предупреждение о копии",
      "предупреждение · выжимка ~/ai/a/src.md → ~/ai/b/copy.md: копия правлена руками" in r.stdout,
      r.stdout[-800:] + r.stderr[-800:])
check("CLI check: без текста файлов", SECRET not in r.stdout + r.stderr)

# [проводка] плановый проход
with open(os.path.join(LIB, "pantheon.py"), encoding="utf-8") as fh:
    core = fh.read()
ticks = core[core.index("def release_ticks("):]
ticks = ticks[:ticks.index("\ndef ")]
check("release_ticks зовёт private_extract_mod", '"копия личной выжимки", private_extract_mod)' in ticks)
check("загрузчик передаёт ядро", "mod.configure(HOME, AI_HOME, STATE, alert_once, clear_once, stamp)" in core)

print(f"\n{len(CHECKS) - len(FAILS)}/{len(CHECKS)} прошли")
sys.exit(1 if FAILS else 0)
