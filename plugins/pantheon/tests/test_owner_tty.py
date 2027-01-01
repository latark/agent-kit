#!/usr/bin/env python3
"""lib/owner_tty.py — владелец в своей вкладке или агент (metis-1718).

Запуск: python3 -I plugins/pantheon/tests/test_owner_tty.py  (код выхода 0 — все прошли)
Цепочки процессов поддельные; настоящие терминалы и ~/.claude не трогает."""
import importlib.util
import os
import sys

LIB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lib")
spec = importlib.util.spec_from_file_location("owner_tty_t", os.path.join(LIB, "owner_tty.py"))
W = importlib.util.module_from_spec(spec)
spec.loader.exec_module(W)
results = []


def check(name, cond):
    results.append(bool(cond))
    print(("ok   " if cond else "FAIL ") + name)


def by(names, *marks, top=1):
    """Ответ by_agent: names — процессы от самой команды вверх; marks — метки в окружении."""
    for k in W.SOFT + W.HARD:
        os.environ.pop(k, None)
    os.environ.update(dict.fromkeys(marks, "1"))
    me, last = os.getpid(), len(names) - 1
    ids = [me] + [10_000_000 + i for i in range(last)]
    procs = {ids[i]: (ids[i + 1] if i < last else top, n) for i, n in enumerate(names)}
    W.table = lambda: procs
    return W.by_agent()


PY = "/Library/Frameworks/Python.framework/Versions/3.14/Resources/Python.app/Contents/MacOS/Python"
TAB = ("-zsh", "/usr/bin/login", "/Users/x/Library/Application Support/iTerm2/iTermServer-3.7.10")
check("меток нет — владелец", not by((PY, "node")))
check("вкладка iTerm с унаследованной меткой — владелец", not by((PY, "/bin/sh", *TAB), *W.SOFT))
check("вкладка Terminal — владелец", not by((PY, "-bash", "login", "/System/Applications/Terminal.app/Contents/MacOS/Terminal"),
                                            "CLAUDECODE"))
for name in ("claude", "/Users/x/.local/share/claude/versions/2.1.358", "codex", "node", "script", "tmux"):
    check(f"в цепочке {os.path.basename(name)} — агент, хотя выше есть login", by((PY, "/bin/zsh", name, *TAB), "CLAUDECODE"))
check("до login не дошли (сирота под launchd) — агент", by((PY, "/bin/zsh"), "CLAUDE_CODE_ENTRYPOINT"))
check("ps не ответил — агент", by((), "CLAUDECODE"))
check("петля в таблице — агент, без зависания", by((PY, "/bin/zsh"), "CLAUDECODE", top=os.getpid()))
for mark in W.HARD:
    check(f"{mark} — агент и во вкладке владельца", by((PY, *TAB), mark))

by((PY, *TAB))
os.environ.update(CLAUDECODE="1", PANTHEON_ROLE="hq", KEEP_ME="1")
env = W.clean_env()
check("clean_env: меток агента нет, остальное на месте", "KEEP_ME" in env and not set(W.SOFT + W.HARD) & set(env))
check("подсказка называет Claude, Codex и Kimi", all(n in W.HINT for n in ("Claude", "Codex", "Kimi")))

sys.path.insert(0, LIB)
import types  # noqa: E402

src = open(os.path.join(LIB, "watch.py"), encoding="utf-8").read()
fn = src[src.index("def owner_word_ok():"):src.index("\ndef resume(")]
ns = {"P": types.SimpleNamespace(_plugin_map_mod=lambda _: W, owner_spoke_recently=lambda *_: False, OWNER_WORD_WINDOW=900)}
exec(fn, ns)
by((PY, *TAB), "CLAUDECODE")
check("owner_word_ok: вкладка владельца с унаследованной меткой — его слово", ns["owner_word_ok"]())
by((PY, "claude", *TAB), "CLAUDECODE")
check("owner_word_ok: из сессии Claude — нужна строка журнала", not ns["owner_word_ok"]())
by((PY, *TAB), "KIMI_CODE_SESSION_ID")
check("owner_word_ok: из сессии Kimi — нужна строка журнала", not ns["owner_word_ok"]())

print(f"\n{sum(results)}/{len(results)} прошли")
sys.exit(0 if all(results) else 1)
