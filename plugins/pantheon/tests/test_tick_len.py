#!/usr/bin/env python3
"""Длительность планового прохода целиком (metis-1629, пункт 15): lib/ticklog.py и её место в tick().

Запуск: python3 -I plugins/pantheon/tests/test_tick_len.py  (код выхода 0 — все прошли).
1. Проход пишет строку «начало конец секунды» в STATE/tick-runs.log и при раннем выходе (пауза), и при ошибке.
2. Проход без блокировки tick строки не пишет; недоступный журнал проход не роняет; журнал усекается целыми строками.
"""
import atexit
import os
import re
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _py311 import PY311, mkroot

ROOT = mkroot("tick-len-")
atexit.register(shutil.rmtree, ROOT, True)
LIBDIR = os.environ.get("TEST_PANTHEON_LIB") or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lib")
T0 = 1_792_000_000
LINE = re.compile(rf"{T0} {T0} \d+\.\d")
FAILS = []
CHECKS = 0


def check(name, cond, detail=""):
    global CHECKS
    CHECKS += 1
    print(("ok   " if cond else "FAIL ") + name + ("" if cond or not detail else f"\n     {detail}"))
    if not cond:
        FAILS.append(name)


def run(name, code, paused=False):
    """code в процессе с модулем pantheon (P) и своим STATE → (процесс, строки журнала, путь журнала)."""
    h = os.path.join(ROOT, name)
    state = os.path.join(h, "state")
    os.makedirs(state)
    os.makedirs(os.path.join(h, "pantheon"))
    if paused:
        open(os.path.join(state, "paused"), "w").close()
    env = {"PATH": os.environ["PATH"], "HOME": h, "PANTHEON_HOME": os.path.join(h, "pantheon"), "PANTHEON_STATE": state,
           "PANTHEON_NOW": str(T0), "PANTHEON_HOST": "mac-a", "PANTHEON_DRYRUN": "1", "PANTHEON_NO_NOTIFY": "1"}
    head = ("import os, sys, time; sys.path.insert(0, sys.argv[1]); import pantheon as P\n"
            "P.browser_kick_safe = P.roster_snapshot = lambda: None\n")
    r = subprocess.run([PY311, "-I", "-c", head + code, LIBDIR], env=env, capture_output=True, text=True, timeout=120)
    log = os.path.join(state, "tick-runs.log")
    rows = open(log, encoding="utf-8").read().splitlines() if os.path.isfile(log) else []
    return r, rows, log


r, rows, _ = run("paused", "P.roster_snapshot = lambda: time.sleep(0.3)\nP.tick()\nP.tick()", paused=True)
check("проход на паузе: по строке «начало конец секунды» на каждый", r.returncode == 0 and len(rows) == 2
      and all(LINE.fullmatch(x) for x in rows), (r.stderr[-400:], rows))
check("секунды — настоящая длительность прохода", bool(rows) and 0.3 <= float(rows[0].split()[2]) < 60, rows)

r, rows, _ = run("error", "def bad():\n    raise RuntimeError('x')\nP.roster_snapshot = bad\nP.tick()")
check("ошибка прохода: строка есть, ошибка не проглочена", r.returncode == 1 and "RuntimeError: x" in r.stderr
      and len(rows) == 1, (r.returncode, rows))

r, rows, _ = run("busy", "with P.lock('tick'):\n    P.tick()", paused=True)
check("блокировка tick занята: строки нет", r.returncode == 0 and rows == [], (r.stderr[-400:], rows))

r, _, log = run("denied", "os.mkdir(P.path('tick-runs.log'))\nP.tick()", paused=True)
check("журнал не записать: проход не падает", r.returncode == 0 and os.path.isdir(log), r.stderr[-400:])

r, rows, log = run("trim", f"open(P.path('tick-runs.log'), 'w').write('{T0} {T0} 1.0\\n' * 30000)\nP.tick()", paused=True)
check("журнал усечён целыми строками, неделя проходов (10 080) помещается", r.returncode == 0
      and 10_080 < len(rows) < 30_000 and all(LINE.fullmatch(x) for x in rows), (r.stderr[-400:], len(rows), rows[:1]))

print(f"тестов: {CHECKS}, не прошло: {len(FAILS)}")
sys.exit(1 if FAILS else 0)
