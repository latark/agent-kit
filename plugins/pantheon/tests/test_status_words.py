#!/usr/bin/env python3
"""Слова `pantheon status` (lib/status_words.py). metis-1247: метка .sync-held называется теми же словами, что в
строке статуса: ждёт на доске, держится здесь (ключ, прежний sync.sh другого Mac, без причины), проверка не сработала.
metis-1030: первая строка называет Mac или причину, почему имени нет, а не «Unknown»; пауза видна в итоге.

Запуск: python3 -I plugins/pantheon/tests/test_status_words.py  (код выхода 0 — все прошли)
"""
import atexit
import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _py311 import PY311  # noqa: E402 — CLI pantheon только на Python 3.11+

ROOT = os.path.realpath(tempfile.mkdtemp(prefix="status-words-"))
atexit.register(shutil.rmtree, ROOT, True)
LIB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lib")
spec = importlib.util.spec_from_file_location("status_words", os.path.join(LIB, "status_words.py"))
W = importlib.util.module_from_spec(spec)
spec.loader.exec_module(W)
results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"  [{str(detail)[:900]}]"))


home, pan, state = (os.path.join(ROOT, x) for x in ("home", "pantheon", "state"))
cfg = os.path.join(home, ".claude")
for d in (cfg, pan, state, os.path.join(ROOT, "bin")):
    os.makedirs(d)
HELD = os.path.join(cfg, ".sync-held")


def held(text):
    with open(HELD, "w", encoding="utf-8") as fh:
        fh.write(text)


def status(**extra):
    """Экран целиком: CLI во временных папках, без claude и launchctl владельца."""
    env = {"PATH": os.path.join(ROOT, "bin") + ":/usr/bin:/bin", "HOME": home, "PANTHEON_HOME": pan,
           "PANTHEON_STATE": state, "PANTHEON_VIEW": os.path.join(ROOT, "view"), "PANTHEON_HOST": "mac-a",
           "PANTHEON_NO_NOTIFY": "1", "PANTHEON_FAKE_IDLE": "0", "PANTHEON_METRICS": "0", "TMPDIR": ROOT, **extra}
    return subprocess.run([PY311, "-I", os.path.join(LIB, "run.py"), "status"], env=env, capture_output=True, text=True,
                          timeout=120)


def section(out, title):
    """Строки раздела экрана: после заголовка, с отступом."""
    ls = out.splitlines()
    i = ls.index(title) + 1 if title in ls else len(ls)
    got = []
    while i < len(ls) and ls[i].startswith("  "):
        got.append(ls[i].strip())
        i += 1
    return got


# --- 1247: метка карантина ------------------------------------------------------------------------------------------
SYNC = "Синхронизация ~/.claude"
CASES = (
    ("вопрос на доске", "files=3\nhash=abc\ntask=metis-0001\n", "карантин (файлов: 3) — на доске"),
    ("solo=0 — тоже на доске", "files=3\nhash=abc\nsolo=0\nreason=key\n", "карантин (файлов: 3) — на доске"),
    ("solo, похоже на ключ", "files=2\nhash=abc\nsolo=1\nreason=key\n",
     "карантин (файлов: 2) — похоже на ключ, держится здесь"),
    ("solo, другой Mac на прежнем sync.sh", "files=1\nhash=abc\nsolo=1\nreason=old\n",
     "карантин (файлов: 1) — держится: другой Mac на прежнем sync.sh"),
    ("solo без причины", "files=1\nhash=abc\nsolo=1\n", "карантин (файлов: 1) — держится здесь, без вопроса"),
    ("проверка не сработала", "files=4\nhash=error\nsolo=1\nreason=key\n",
     "проверка правок не сработала — ничего не отправлено (sync.log)"),
    ("метка без files", "hash=abc\n", "карантин (файлов: ?) — на доске"),
)
for what, text, want in CASES:
    held(text)
    r = status()
    check(f"1247: {what} — экран status говорит это словами строки статуса", section(r.stdout, SYNC) == [want]
          and "sync" in r.stdout.splitlines()[0], (section(r.stdout, SYNC), r.stdout[:200], r.stderr[-300:]))
os.remove(HELD)
os.makedirs(HELD)  # читать нечем: не файл
check("1247: метка не читается — названо, экран цел", W.sync_lines(cfg)
      == ["карантин правок — метка .sync-held не читается: IsADirectoryError"], W.sync_lines(cfg))
os.rmdir(HELD)
check("1247: меток нет — «в порядке»", section(status().stdout, SYNC) == ["в порядке"])
for name, want in ((".sync-incoming", "правка с другого компьютера — на доске"),
                   (".sync-conflict", "конфликт с другим компьютером"), (".sync-error", "ошибка синхронизации")):
    p = os.path.join(cfg, name)
    open(p, "w").close()
    check(f"1247: {name} — прежние слова", W.sync_lines(cfg) == [want], W.sync_lines(cfg))
    os.remove(p)

# --- 1247: claude нет или он молчит — экран цел, причина в разделе «Сессии» -------------------------------------------
CLAUDE = os.path.join(ROOT, "bin", "claude")
AGENTS = '#!/bin/sh\n[ "$1" = agents ] || exit 0\n'
for what, body, mode, want in (
        ("claude нет", None, 0, "claude agents не запустился: FileNotFoundError"),
        ("claude не запускается", "#!/нет/такого\n", 0o755, "claude agents не запустился: FileNotFoundError"),
        ("claude молчит дольше срока", AGENTS + "exec sleep 5\n", 0o755, "claude agents не ответил за 0.3 с"),
        ("ответ не JSON", AGENTS + "echo junk\n", 0o755, "claude agents не ответил"),
        ("сессий нет", AGENTS + "echo '[]'\n", 0o755, "фоновых сессий нет")):
    if body is not None:
        with open(CLAUDE, "w", encoding="utf-8") as fh:
            fh.write(body)
        os.chmod(CLAUDE, mode)
    # короткий срок — только молчащему: на загруженной машине 0.3 с мало и исправному
    r = status(**({"PANTHEON_AGENTS_TIMEOUT": "0.3"} if "sleep" in (body or "") else {}))
    first = (r.stdout.splitlines() or [""])[0]
    check(f"1247: {what} — строка раздела «Сессии», остальной экран на месте",
          section(r.stdout, "Сессии") == [want] and section(r.stdout, SYNC) == ["в порядке"]
          and ("claude agents" in first) == want.startswith("claude agents") and "Traceback" not in r.stderr,
          (section(r.stdout, "Сессии"), first, r.stderr[-300:]))
os.remove(CLAUDE)

# --- 1030: первая строка экрана -------------------------------------------------------------------------------------
SCUTIL = os.path.join(ROOT, "bin", "scutil")


def scutil(body):
    """Подмена scutil в PATH; None — программы нет."""
    if os.path.exists(SCUTIL):
        os.remove(SCUTIL)
    if body is not None:
        with open(SCUTIL, "w") as fh:
            fh.write("#!/bin/sh\n" + body + "\n")
        os.chmod(SCUTIL, 0o755)


def name(env, body, kernel):
    """host_name() при заданных трёх источниках: переменная, ответ scutil, имя ядра."""
    keep = {k: os.environ.get(k) for k in ("PANTHEON_HOST", "PATH")}
    old = W.socket.gethostname
    scutil(body)
    os.environ["PATH"] = os.path.join(ROOT, "bin")
    os.environ.pop("PANTHEON_HOST", None)
    if env is not None:
        os.environ["PANTHEON_HOST"] = env

    def fake():
        if isinstance(kernel, OSError):
            raise kernel
        return kernel
    W.socket.gethostname = fake
    try:
        return W.host_name()
    finally:
        W.socket.gethostname = old
        for k, v in keep.items():
            os.environ.pop(k, None)
            if v is not None:
                os.environ[k] = v


for what, args, want in (
        ("PANTHEON_HOST", ("mac-env", "echo mac-sc", "mac-k.local"), "mac-env"),
        ("PANTHEON_HOST=Unknown → scutil", ("Unknown", "echo mac-sc", "mac-k.local"), "mac-sc"),
        ("scutil", (None, "echo mac-sc", "mac-k.local"), "mac-sc"),
        ("scutil отдал Unknown → имя ядра", (None, "echo Unknown", "mac-k.local"), "mac-k"),
        ("scutil упал с текстом → имя ядра", (None, "echo junk; exit 1", "mac-k.local"), "mac-k"),
        ("scutil нет → имя ядра", (None, None, "mac-k.local"), "mac-k"),
        ("все три без имени → причина по каждому", (None, "exit 3", "Unknown"),
         "имя Mac не определить (PANTHEON_HOST — пусто, scutil — код 3, hostname — «Unknown»)"),
        ("имя ядра не отдано → причина", ("unknown", None, OSError("нет")),
         "имя Mac не определить (PANTHEON_HOST — «unknown», scutil — FileNotFoundError, hostname — OSError)")):
    got = name(*args)
    check(f"1030: источник имени — {what}", got == want, got)
scutil("echo mac-sc")
first = status(PANTHEON_HOST="Unknown").stdout.splitlines()[:1] or [""]
check("1030: первая строка status не «Пантеон · Unknown», а имя следующего источника",
      first[0].startswith("Пантеон · mac-sc · "), first)
check("1030: паузы нет — в итоге её нет", "пауза" not in first[0], first)
open(os.path.join(state, "paused"), "w").close()
r = status()
check("1030: планировщик на паузе — это в итоге первой строки, код 1",
      "пауза" in r.stdout.splitlines()[0] and r.returncode == 1, (r.returncode, r.stdout[:200]))
os.remove(os.path.join(state, "paused"))

print(f"\n{sum(results)}/{len(results)}")
sys.exit(0 if all(results) else 1)
