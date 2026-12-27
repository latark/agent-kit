#!/usr/bin/env python3
"""Очередь outside не встаёт из-за одного зависшего или долгого захода (metis-0582, 0925, 1086, 1093, 1106).

Запуск: python3 -I plugins/pantheon/tests/test_outside_stuck.py  (код выхода 0 — все прошли)
Проверяет: HEAD, ушедший на одну сверку, прогон не снимает, срез процессов — только в папке заявки (0925); пометка
«заход прерван» — только если сырой журнал удалил этот вызов (1106). Общая часть — _outside_common.py, kit —
_outside_kit.py.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from _py311 import PY311  # pantheon.py — только на Python 3.11+

if sys.version_info < (3, 11):
    os.execv(PY311, [PY311, "-I", os.path.abspath(__file__)] + sys.argv[1:])

# ruff: noqa: F405
from _outside_common import *  # noqa: E402,F403  (__all__ модуля — все его имена, в том числе с «_»)
from _outside_kit import *  # noqa: E402,F403

O.load_state = lambda: (0.0, 10.0)   # нагрузка Mac тесту не нужна
qother = os.path.join(CACHE, "metis-y", "outside")
for _d in (qkit, qa, qother):
    os.makedirs(_d, exist_ok=True)
N = [0]


def new_id():
    N[0] += 1
    return f"20261227-{N[0]:06d}-1a2b3c"


def put_req(qd, d, **extra):
    """Заявка test в папке qd на папку d с id по счётчику (позже — больше)."""
    rid = new_id()
    req = {"v": 1, "id": rid, "kind": "test", "dir": d, "time": time.strftime("%Y-%m-%dT%H:%M:%S%z"), **extra}
    with open(os.path.join(qd, rid + ".req.json"), "w") as fh:
        json.dump(req, fh)
    return rid


def result(qd, rid):
    return O.load_result(qd, rid) or {}


def runs(rid):
    return P.read_json(O.root("runs", rid + ".json"), {})


# --- metis-0925: HEAD ушёл и вернулся; срез процессов -------------------------------------------------------------
DK = O.resolve_dir(KIT, "metis-k")[0]
K2 = commit(KIT, {"t.py": GREEN + "# stuck 2\n"}, "stuck 2")
w = O.TestWatch(new_id(), qkit, "metis-k", DK, sha=K1)
both = [w.superseded(), w.superseded()]
w2 = O.TestWatch(new_id(), qkit, "metis-k", DK, sha=K2)
git(KIT, "checkout", "-q", "--detach", K1)
seq = [w2.superseded()]
git(KIT, "checkout", "-q", "main")
seq.append(w2.superseded())
git(KIT, "checkout", "-q", "--detach", K1)
seq.append(w2.superseded())
check("0925: HEAD ушёл и к следующей сверке вернулся — прогон не снимается, счёт начинается заново", seq == [None] * 3, seq)
check("0925: HEAD чужой две сверки подряд — superseded",
      both[0] is None and str(both[1]).startswith("superseded: HEAD ушёл"), both)
git(KIT, "checkout", "-q", "main")
w3 = O.TestWatch(new_id(), qkit, "metis-k", DK, sha=K2)
w3.running, w3.pid, w3.next_procs = {"state": "running", "kind": "test", "sha": K2}, os.getpid(), 0
w3()
with open(os.path.join(qkit, w3.rid + ".result.json")) as fh:
    mine = json.load(fh)
check("0925: срез процессов — в итоге папки заявки, в runs/ (её читают все окна) его нет",
      "procs" in mine and runs(w3.rid).get("state") == "running" and "procs" not in runs(w3.rid), runs(w3.rid))

# --- metis-1106: сырой журнал исчез между listdir и unlink ---------------------------------------------------------
RAW = O.raw_dir()
r_gone, r_left = new_id(), new_id()
os.makedirs(RAW, mode=0o700, exist_ok=True)
for _r in (r_gone, r_left):
    _touch(RAW, _r + ".log")
_ld = os.listdir


def _listdir(p="."):
    """Прогон r_gone кончился сразу после того, как уборка прочитала папку: свой журнал он убрал сам."""
    names = _ld(p)
    if p == RAW and r_gone + ".log" in names:
        os.unlink(os.path.join(RAW, r_gone + ".log"))
    return names


os.listdir = _listdir
try:
    O.recover_results()
finally:
    os.listdir = _ld
check("1106: журнал убрал сам прогон — ни пометки «заход прерван», ни события recovered",
      not os.path.exists(O.root("runs", r_gone + ".log")) and not events(r_gone, "recovered"), events(r_gone))
with open(O.root("runs", r_left + ".log")) as fh:
    text = fh.read()
check("1106: журнал удалила уборка — пометка и событие есть",
      "заход прерван" in text and len(events(r_left, "recovered")) == 1 and not os.path.exists(RAW), events(r_left))

print(f"\n{TOTAL[0] - len(FAILS)}/{TOTAL[0]}")
sys.exit(1 if FAILS else 0)
