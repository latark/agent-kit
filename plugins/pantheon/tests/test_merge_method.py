#!/usr/bin/env python3
"""metis-0988: способ подтверждения окна Touch ID (палец, часы, пароль) снимается из системного журнала по времени
окна (window_method), а журнал слияний merge.jsonl не растёт без предела (ротация в merge.jsonl.1).

Запуск: python3 -I plugins/pantheon/tests/test_merge_method.py  (код выхода 0 — все прошли)
"""
import atexit
import json
import os
import shutil
import sys
import tempfile

ROOT = os.path.realpath(tempfile.mkdtemp(prefix="tmp-merge-method-"))
atexit.register(shutil.rmtree, ROOT, True)
os.environ["HOME"] = ROOT
LIB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lib")
sys.path.insert(0, LIB)
import pantheon as p  # noqa: E402

m = p.merge_mod()
FAILS = []
N = [0]


def check(name, cond, detail=""):
    N[0] += 1
    print(("ok   " if cond else "FAIL ") + name + ("" if cond else f" — {detail}"))
    if not cond:
        FAILS.append(name)


REAL_LOG_SHOW = m.log_show


def with_log(text):
    m.log_show = lambda t0, t1: text


with_log("12:00:01 pantheon-touchid: evaluating policy biometry, Touch ID matched")
check("палец: признак Touch ID в журнале", m.window_method(1, 2) == "finger", m.window_method(1, 2))
with_log("12:00:01 LocalAuthentication: Apple Watch unlock succeeded; Touch ID unavailable")
check("часы: watch раньше пальца", m.window_method(1, 2) == "watch")
with_log("12:00:01 LocalAuthentication: password authentication succeeded, biometry lockout")
check("пароль: password раньше пальца", m.window_method(1, 2) == "password")
with_log("12:00:01 nothing known")
check("нет признаков — unknown", m.window_method(1, 2) == "unknown")
with_log("")
check("журнал пуст или не прочитан — unknown", m.window_method(1, 2) == "unknown")

# log_show: нет /usr/bin/log или код не 0 — пусто, не исключение
import subprocess  # noqa: E402


def boom(*a, **k):
    raise OSError("нет log")


real_run = subprocess.run
subprocess.run = boom
try:
    got = REAL_LOG_SHOW(1, 2)
finally:
    subprocess.run = real_run
check("log_show: OSError — пустая строка", got == "", got)

# ротация журнала
os.makedirs(os.path.join(ROOT, "logs"), exist_ok=True)
logdir = p.path("logs")
os.makedirs(logdir, exist_ok=True)
f = os.path.join(logdir, "merge.jsonl")
with open(f, "w", encoding="utf-8") as fh:
    fh.write("x" * (m.LOG_ROTATE_BYTES + 10))
m.log({"repo": "o/r", "pr": 1, "sha": "a" * 40}, "request")
check("ротация: большой журнал ушёл в .1, новый начат одной записью",
      os.path.getsize(f + ".1") > m.LOG_ROTATE_BYTES and len(open(f, encoding="utf-8").read().splitlines()) == 1
      and json.loads(open(f, encoding="utf-8").read())["event"] == "request")
m.log({"repo": "o/r", "pr": 1, "sha": "a" * 40}, "request")
check("ротация: малый журнал не трогают", len(open(f, encoding="utf-8").read().splitlines()) == 2)

print(f"\nтестов: {N[0] - len(FAILS)} прошло, {len(FAILS)} не прошло")
sys.exit(1 if FAILS else 0)
