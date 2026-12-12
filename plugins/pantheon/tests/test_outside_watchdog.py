#!/usr/bin/env python3
"""Сторож заявок outside: долги argus #284 (metis-0736; lib/outside.py: _run_holder, _born, cmd_run; lib/outside_watchdog.py:
watchdog, holder_owns, _holder_tree, metis-1504).

Запуск: python3 -I plugins/pantheon/tests/test_outside_watchdog.py  (код выхода 0 — все прошли)
Проверяет: Д1 — lsof назвал два процесса у замка → держатель не определить (None), сторож только тревожит, процесс
жив; Д2 — перед SIGKILL запись и держатель сверяются заново: держатель запущен позже записи (замок взял новый заход)
или итог уже записан → не тронут, держатель старше записи → снят; _born даёт время старта живого процесса; С1 —
потомки держателя в его группе (heavy → тест) гаснут вместе с ним; Д3 — исключение в watchdog() не роняет cmd_run:
recover_results и очередь идут, в журнале watchdog-error; запись runs/ с qdir не строкой не роняет ни сторожа, ни
recover_results. Общая часть — _outside_common.py.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from _py311 import PY311  # pantheon.py — только на Python 3.11+

if sys.version_info < (3, 11):
    os.execv(PY311, [PY311, "-I", os.path.abspath(__file__)] + sys.argv[1:])

# ruff: noqa: F405
import types  # noqa: E402

from _outside_common import *  # noqa: E402,F403  (__all__ модуля — все его имена, в том числе с «_»)

os.makedirs(qa, exist_ok=True)
EV = os.path.join(STATE, "logs", "outside.jsonl")
ALERTS = []
_pa, _locked, _born0, _holder0 = P.alert, P.locked, O._born, O._run_holder
P.alert = lambda text, who="pantheon": ALERTS.append(text)
P.locked = lambda name: True          # заход «идёт»: замок дорожки занят


def sleeper():
    """Процесс-держатель в своей сессии (группа = он сам): сторож шлёт ему SIGKILL."""
    h = subprocess.Popen(["/bin/sleep", "300"], start_new_session=True)
    TEST_PROCS.append(h)
    return h


def running(rid, age=None, **extra):
    """Запись прохода runs/<rid>.json: test в running, состарена на age (по умолчанию — дольше WATCH_RUNNING)."""
    O.save_result(qa, rid, {"state": "running", "kind": "test", **extra})
    t = time.time() - (O.WATCH_RUNNING + 60 if age is None else age)
    os.utime(O.root("runs", rid + ".json"), (t, t))
    return t


def gone(h):
    try:
        h.wait(timeout=10)
    except subprocess.TimeoutExpired:
        return False
    return True


# --- Д1: два pid у замка по lsof → None, процесс не тронут ------------------------------------------------------------
_run0 = O.subprocess.run
h = sleeper()


def fake_lsof(out):
    def run(cmd, *a, **k):
        if cmd and cmd[0] == O.LSOF:
            return types.SimpleNamespace(stdout=out, returncode=0)
        return _run0(cmd, *a, **k)
    return run


try:
    O.subprocess.run = fake_lsof(f"{h.pid}\n{os.getpid() + 100000}\n")
    two = O._run_holder()
    O.subprocess.run = fake_lsof(f"{h.pid}\n{os.getpid()}\n")
    one = O._run_holder()                         # свой pid не в счёт: держатель один
    O.subprocess.run = fake_lsof(f"{h.pid}\n{os.getpid() + 100000}\n")
    O._born = lambda pid: 0.0                     # держатель «старше записи»: защищает только _run_holder
    R1 = "20261212-100001-d1d1d1"
    running(R1)
    n1 = O.watchdog()
finally:
    O.subprocess.run = _run0
    O._born = _born0
check("Д1: lsof назвал два процесса у замка — держатель не определить (None)", two is None, two)
check("Д1: lsof назвал держателя и себя — держатель тот, другой", one == h.pid, one)
check("Д1: при двух pid сторож процесс не трогает, итог running, одна тревога «не определить»",
      n1 == 0 and still_alive(h.pid, grace=0.3) and O.load_result(qa, R1).get("state") == "running"
      and len(ALERTS) == 1 and "не определить" in ALERTS[0], (n1, ALERTS))

# --- Д2: держатель сверяется с устаревшей записью перед SIGKILL ----------------------------------------------------------
b = O._born(h.pid)
check("Д2: _born — время старта живого процесса (секунды эпохи, не позже сейчас)",
      b is not None and time.time() - 60 < b <= time.time() + 1, b)
check("Д2: _born ушедшего процесса — None", O._born(2 ** 22 + 12345) is None)
O._run_holder = lambda name="outside-run": h.pid
R2 = "20261212-100002-d2d2d2"
mt = running(R2)
try:
    n2 = O.watchdog()                             # h запущен сейчас, запись — час назад: замок держит новый заход
finally:
    O._run_holder = _holder0
check("Д2: держатель запущен позже записи (замок взял новый заход) — не тронут, итог running, без тревоги",
      n2 == 0 and still_alive(h.pid, grace=0.3) and O.load_result(qa, R2).get("state") == "running" and len(ALERTS) == 1,
      (n2, ALERTS))
_ev2 = open(EV).read() if os.path.exists(EV) else ""
check("metis-1504: owns False — в журнале событий watchdog-skip с id заявки, тревоги владельцу нет",
      '"watchdog-skip"' in _ev2 and R2 in _ev2 and len(ALERTS) == 1, (_ev2[-300:], ALERTS))
O._run_holder = lambda name="outside-run": h.pid
try:
    O.watchdog()                                  # второй проход с той же парой запись/держатель
finally:
    O._run_holder = _holder0
check("metis-1504: второй проход с тем же держателем — событие не повторяется (одно watchdog-skip)",
      open(EV).read().count('"watchdog-skip"') == 1)
_born_k = O._born
O._born = lambda pid: _born_k(pid) + 1000          # тот же pid, другое время старта — новая пара
O._run_holder = lambda name="outside-run": h.pid
try:
    O.watchdog()
finally:
    O._run_holder, O._born = _holder0, _born_k
check("metis-1505: держатель с тем же pid, но другим временем старта — новое событие (ключ с временем старта)",
      open(EV).read().count('"watchdog-skip"') == 2)
_sk = O.root("runs", R2 + ".skipped")
_tgt = os.path.join(os.path.dirname(_sk), "symlink-target.txt")
open(_tgt, "w").write("не трогать")
os.unlink(_sk)
os.symlink(_tgt, _sk)
O._run_holder = lambda name="outside-run": h.pid
try:
    O.watchdog()
finally:
    O._run_holder = _holder0
check("metis-1505: ссылка на месте .skipped не пройдена — цель не изменена, проход не упал",
      open(_tgt).read() == "не трогать" and os.path.islink(_sk), open(_tgt).read())
os.unlink(_sk)
check("Д2: _holder_owns — держатель новее записи → False",O._holder_owns(h.pid, R2, time.time()) is False)
O._born = lambda pid: mt - 10
check("Д2: _holder_owns — держатель старше записи → True", O._holder_owns(h.pid, R2, time.time()) is True)
O._born = lambda pid: None
check("Д2: _holder_owns — время старта не узнать → None", O._holder_owns(h.pid, R2, time.time()) is None)
O._born = lambda pid: mt - 10
P.write_json(O.root("runs", R2 + ".json"), {"id": R2, "kind": "test", "state": "failed", "qdir": qa})
os.utime(O.root("runs", R2 + ".json"), (mt, mt))
_due0 = O._watch_due
O._watch_due = lambda t=None: [("running", qa, R2)]   # список собран до того, как заход записал итог
O._run_holder = lambda name="outside-run": h.pid
try:
    n3 = O.watchdog()
finally:
    O._watch_due, O._run_holder, O._born = _due0, _holder0, _born0
check("Д2: итог записан между списком и SIGKILL — держатель не тронут",
      n3 == 0 and still_alive(h.pid, grace=0.3) and len(ALERTS) == 1, (n3, ALERTS))

# --- Д2 (снятие) и С1: держатель старше записи — снят вместе с потомками в своей группе ------------------------------
TREE = ("import subprocess,sys,time;"
        "c=subprocess.Popen([sys.executable,'-I','-c',"
        "\"import subprocess,time;g=subprocess.Popen(['/bin/sleep','300']);print(g.pid,flush=True);time.sleep(300)\"],"
        "stdout=subprocess.PIPE,text=True);"
        "print(c.pid,c.stdout.readline().strip(),flush=True);time.sleep(300)")
t = subprocess.Popen([sys.executable, "-I", "-c", TREE], stdout=subprocess.PIPE, text=True, start_new_session=True)
TEST_PROCS.append(t)
child, grand = (int(x) for x in t.stdout.readline().split())
R3 = "20261212-100003-d3d3d3"
mt3 = running(R3)
O._born = lambda pid: mt3 - 10
O._run_holder = lambda name="outside-run": t.pid
try:
    n4 = O.watchdog()
finally:
    O._run_holder, O._born = _holder0, _born0
check("Д2: держатель старше устаревшей записи — снят, итог failed «проверка заявок: дольше»",
      n4 == 1 and gone(t) and O.load_result(qa, R3).get("state") == "failed"
      and "проверка заявок: дольше" in O.load_result(qa, R3).get("why", ""), (n4, O.load_result(qa, R3)))
check("С1: потомки держателя в его группе (heavy → тест) гаснут вместе с ним",
      not still_alive(child) and not still_alive(grand), (child, grand))

# --- Д3: сбой сторожа не роняет проход ---------------------------------------------------------------------------------
P.locked = _locked
calls = []
saved = {k: getattr(O, k) for k in ("watchdog", "recover_results", "drop_test_work", "alert_overdue",
                                    "run_test_queue", "prune", "alert_red_share")}
for k in saved:
    setattr(O, k, lambda *a, k=k, **kw: calls.append(k))


def boom(*_a, **_k):
    raise TypeError("unhashable type: 'list'")


O.watchdog = boom
try:
    rc = O.cmd_run()
finally:
    for k, v in saved.items():
        setattr(O, k, v)
evs = open(EV).read() if os.path.exists(EV) else ""
check("Д3: исключение в watchdog() — cmd_run код 0, recover_results и очередь идут, в журнале watchdog-error",
      rc == 0 and "recover_results" in calls and "run_test_queue" in calls
      and '"watchdog-error"' in evs and "unhashable" in evs, (rc, calls, evs[-300:]))

# запись runs/ с qdir не строкой (список): ни сторож, ни recover_results не падают
R4 = "20261212-100004-d4d4d4"
P.write_json(O.root("runs", R4 + ".json"), {"id": R4, "kind": "test", "state": "running", "qdir": [qa]})
_t4 = time.time() - O.WATCH_RUNNING - 60
os.utime(O.root("runs", R4 + ".json"), (_t4, _t4))
h4 = sleeper()
P.locked = lambda name: True
O._run_holder = lambda name="outside-run": h4.pid
O._born = lambda pid: _t4 - 10
try:
    try:
        n5, err = O.watchdog(), None
    except Exception as e:  # noqa: BLE001 — тест ждёт, что исключения нет
        n5, err = None, e
finally:
    P.locked, O._run_holder, O._born = _locked, _holder0, _born0
check("Д3: сторож на записи с qdir-списком не падает и снимает заход", err is None and n5 == 1 and gone(h4), (n5, err))
P.write_json(O.root("runs", R4 + ".json"), {"id": R4, "kind": "test", "state": "running", "qdir": {"a": 1}})
try:
    n6, err = O.recover_results(lane="full"), None
except Exception as e:  # noqa: BLE001
    n6, err = None, e
check("Д3: recover_results на записи с qdir-словарём не падает, running → failed «заход прерван»",
      err is None and n6 and P.read_json(O.root("runs", R4 + ".json"), {}).get("state") == "failed", (n6, err))

P.alert = _pa
h.kill()
print(f"{TOTAL[0] - len(FAILS)} из {TOTAL[0]} прошли")
sys.exit(1 if FAILS else 0)
