#!/usr/bin/env python3
"""Очередь outside не встаёт из-за одного зависшего или долгого захода (metis-0582, 0925, 1086, 1093, 1106).

Запуск: python3 -I plugins/pantheon/tests/test_outside_stuck.py  (код выхода 0 — все прошли)
Проверяет: HEAD, ушедший на одну сверку, прогон не снимает, срез процессов — только в папке заявки (0925); пометка
«заход прерван» — только если сырой журнал удалил этот вызов (1106); полный набор
под нагрузкой: прождавший срок идёт первым, --sha ждёт до копии, ожидание убитого прохода — не живая заявка (1086).
Общая часть — _outside_common.py, kit — _outside_kit.py.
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

# --- metis-1086: полный набор под нагрузкой ------------------------------------------------------------------------
LOAD = [50.0]
O.load_state = lambda: (LOAD[0], 10.0)
O.LOAD_POLL = 0.2

# Д1: прождавший LOAD_WAIT_MAX идёт первым, хотя новые заявки приходят всё время
full = put_req(qkit, KIT)
put_req(qkit, KIT, script="lint")
order, _handle = [], O.handle


def _busy(qdir, _window, rid, _req, defer=None):
    """Набор уступает очередь один раз (ждёт уже дольше срока); после каждой чужой заявки приходит ещё одна, всего 5."""
    order.append(rid)
    if rid == full and order.count(full) == 1:
        defer.back({"kind": "test"}, time.time() - O.LOAD_WAIT_MAX - 1, O.LOAD_WHY)
    elif rid != full and len(order) < 6:
        put_req(qkit, KIT, script="lint")


O.handle = _busy
try:
    O.run_test_queue()
finally:
    O.handle = _handle
check("1086 Д1: набор, прождавший LOAD_WAIT_MAX, берётся следующим, а не после всех новых заявок",
      len(order) > 2 and order[0] == full and order[1] == full, order)

# Д2: заявку в очередь не вернуть — ждём дальше, а не «пропущены вперёд»
rid = new_id()
O.save_result(qkit, rid, {"state": "queued", "kind": "test", "why": "прежний итог"})
dfr, _write = O.Defer(qkit, rid, {"id": rid}, {}), O._write_in


def _no_write(*_a, **_k):
    raise PermissionError(1, "Operation not permitted")


O._write_in = _no_write
try:
    ok = dfr.back({"kind": "test"}, 5.0, O.LOAD_WHY)
finally:
    O._write_in = _write
check("1086 Д2: заявку не записать — back False, не уступила, срок не помечен, итог прежний",
      ok is False and not dfr.yielded and not dfr.deferred and result(qkit, rid).get("why") == "прежний итог",
      (ok, dfr.yielded, dfr.deferred, result(qkit, rid)))

# Д3: ждущий спада итог без .req.json — живая заявка, только пока он обновляется
K3 = commit(KIT, {"t.py": GREEN + "# stuck 3\n"}, "stuck 3")
rid = new_id()
WAITS = {"state": "queued", "kind": "test", "sha": K3, "dir": KIT, "why": O.LOAD_WHY + " (load 50, порог 10)"}
O.save_result(qkit, rid, WAITS)
fresh = O.live_test(KIT, K3)
O.save_result(qkit, rid, {**WAITS, "updated": P.stamp(time.time() - O.LOST_AFTER - 120)})
check("1086 Д3: ожидание спада обновлялось недавно — та же живая заявка; старше LOST_AFTER — нет",
      fresh == (qkit, rid) and O.live_test(KIT, K3) is None, (fresh, O.live_test(KIT, K3)))

# Д4: набор --sha ждёт спада до копии
D, ROOTS = O.resolve_dir(KIT, "metis-k")
copies, _checkout = [], O.checkout
O.checkout = lambda *a, **k: (copies.append(a), "копия тесту не нужна")[1]


def at(rid, deferred):
    """run_test_at заявки --sha на K3 из очереди → (итог, Defer)."""
    req = {"v": 1, "id": rid, "kind": "test", "dir": KIT, "sha": K3, "pin": True}
    d = O.Defer(qkit, rid, req, deferred)
    copies.clear()
    return O.run_test_at(rid, D, req, "metis-k", qkit, ROOTS, defer=d), d


def _drop(at_call):
    """load_state: высокий load, а с вызова at_call — 1.0."""
    n = [0]

    def read():
        n[0] += 1
        return (50.0 if n[0] < at_call else 1.0), 10.0
    return read


try:
    rid, other = new_id(), put_req(qother, OTHER, script="lint")
    res, dfr = at(rid, {})
    check("1086 Д4: набор --sha под нагрузкой уступил очередь — копии и установки зависимостей не было",
          not copies and dfr.yielded and res.get("state") == "queued" and "вперёд пропущены" in res.get("why", "")
          and os.path.isfile(os.path.join(qkit, rid + ".req.json")) and len(events(rid, "test-defer")) == 1, (copies, res))
    os.unlink(os.path.join(qother, other + ".req.json"))
    os.unlink(os.path.join(qkit, rid + ".req.json"))
    at(rid, {(qkit, rid): time.time() - O.LOAD_WAIT_MAX - 5})
    check("1086 Д4: общий срок ожидания вышел — копия делается сразу", len(copies) == 1, copies)
    O.load_state, t0 = _drop(3), time.time()
    _res, dfr = at(new_id(), {})
    since = dfr.since()
    check("1086 Д4: дождалась спада — копия делается, начало ожидания помнит проход",
          len(copies) == 1 and since is not None and t0 <= since <= time.time(), (copies, since))
    rid, n = new_id(), []

    def _stop_later():
        n.append(1)
        if len(n) == 3:
            _touch(qkit, rid + ".stop")
        return 50.0, 10.0
    O.load_state = _stop_later
    res, _d = at(rid, {})
    O.load_state = lambda: (LOAD[0], 10.0)
    check("1086 Д4: «стоп» во время ожидания — итог stopped, копии не было",
          not copies and res.get("state") == "stopped" and "стоп" in res.get("why", ""), (copies, res))
    _tree = O.tree_record
    O.tree_record = lambda *a, **k: {"state": "done", "record": True}
    try:
        res, _d = at(new_id(), {})
    finally:
        O.tree_record = _tree
    check("1086 Д4: запись по дереву есть — итог сразу, без ожидания и копии", not copies and res.get("record") is True, res)
finally:
    O.checkout, O.load_state = _checkout, (lambda: (0.0, 10.0))

# дорожка: ждущий спада queued убитого прохода и папка без ответа git
rid = new_id()
O._LANE.name = "full"
O.save_result(qkit, rid, WAITS)
O._LANE.name = None
fresh, t = O.run_lane(rid), time.time() - O.LOAD_WAIT_MAX - O.LOST_AFTER - 60
os.utime(O.root("runs", rid + ".json"), (t, t))
check("1086: queued с lane старше LOAD_WAIT_MAX + LOST_AFTER — проход убит, прогон не идёт",
      fresh == "full" and O.run_lane(rid) is None, (fresh, O.run_lane(rid)))
rid, _remotes = new_id(), O.remotes
req = {"v": 1, "id": rid, "kind": "test", "dir": KIT, "time": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
O.remotes = lambda d: []
try:
    first = O.lane_of(req, "metis-k", rid)
finally:
    O.remotes = _remotes
check("1086: git раз не назвал origin — дорожка quick не запоминается, потом full",
      first == "quick" and O.lane_of(req, "metis-k", rid) == "full", (first, O.lane_of(req, "metis-k", rid)))

print(f"\n{TOTAL[0] - len(FAILS)}/{TOTAL[0]}")
sys.exit(1 if FAILS else 0)
