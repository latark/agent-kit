#!/usr/bin/env python3
"""Очередь outside не встаёт из-за одного зависшего или долгого захода (metis-0582, 0925, 1086, 1093, 1106).

Запуск: python3 -I plugins/pantheon/tests/test_outside_stuck.py  (код выхода 0 — все прошли)
Проверяет: HEAD, ушедший на одну сверку, прогон не снимает, срез процессов — только в папке заявки (0925); пометка
«заход прерван» — только если сырой журнал удалил этот вызов (1106); полный набор
под нагрузкой: прождавший срок идёт первым, --sha ждёт до копии, ожидание убитого прохода — не живая заявка (1086);
зависший заход снимает сторож при занятых блокировках обеих дорожек (1093);
срок установки гасит всю её группу, срок теста — 7200 с, вышедший срок пускает следующую заявку (0582).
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

# --- metis-1093: сторож — свой проход, блокировка зависшей дорожки ему не мешает ------------------------------------------
HOLD = ("import fcntl,os,sys,time;"
        "fd=os.open(sys.argv[1],os.O_WRONLY|os.O_CREAT|os.O_APPEND);fcntl.flock(fd,fcntl.LOCK_EX);"
        "print(os.getpid(),flush=True);time.sleep(300)")
os.makedirs(P.path("locks"), exist_ok=True)
held = {}
for _lock in O.LANES.values():
    held[_lock] = subprocess.Popen([sys.executable, "-I", "-c", HOLD, P.path("locks", _lock + ".lock")],
                                   stdout=subprocess.PIPE, text=True, start_new_session=True)
    TEST_PROCS.append(held[_lock])
    held[_lock].stdout.readline()
alien = subprocess.Popen(["/bin/sleep", "300"], start_new_session=True)
TEST_PROCS.append(alien)


def kicked():
    """Проходы, которые позвал бы тик."""
    open(P.path("dryrun.log"), "w").close()
    old = os.environ.get("PANTHEON_DRYRUN")
    os.environ["PANTHEON_DRYRUN"] = "1"
    try:
        P.outside_kick()
    finally:
        os.environ.pop("PANTHEON_DRYRUN") if old is None else os.environ.update(PANTHEON_DRYRUN=old)
    with open(P.path("dryrun.log")) as fh:
        return [ln.split()[-1] for ln in fh]


_h0, _b0 = O._run_holder, O._born
O._run_holder, O._born = lambda name="outside-run": held[name].pid, lambda pid: 0.0
try:
    for lane, lock in O.LANES.items():
        before, rid = kicked(), new_id()
        O._LANE.name = lane
        O.save_result(qkit, rid, {"state": "running", "kind": "test"})
        O._LANE.name = None
        t = time.time() - O.WATCH_RUNNING - 60
        os.utime(O.root("runs", rid + ".json"), (t, t))
        after = kicked()
        with P.lock("outside-watch", block=False):
            busy = kicked()
        check(f"1093: блокировка {lock} занята зависшим заходом — тик зовёт сторожа, и только ради старой записи",
              "outside-watch" in after and "outside-watch" not in before + busy and lock not in after, (before, after, busy))
        os.environ["CLAUDECODE"] = "1"
        try:
            rc = O.main(["run", "--watch"])
        finally:
            os.environ.pop("CLAUDECODE")
        check(f"1093: {lane} — из окна Claude Code сторож не идёт, код 2", rc == 2 and held[lock].poll() is None, rc)
        rest = [p for name, p in held.items() if name != lock and p.poll() is None]
        rc = O.main(["run", "--watch"])
        with contextlib.suppress(subprocess.TimeoutExpired):
            held[lock].wait(timeout=10)
        check(f"1093: {lane} — `outside run --watch` снял держателя {lock}, итог failed; чужие процессы целы",
              rc == 0 and held[lock].poll() is not None and state(qkit, rid) == "failed" and alien.poll() is None
              and all(p.poll() is None for p in rest), (rc, result(qkit, rid)))
finally:
    O._run_holder, O._born = _h0, _b0
_wd = O.watchdog


def _broken(*_a):
    raise ValueError("битая запись")


O.watchdog = _broken
try:
    rc = O.main(["run", "--watch"])
finally:
    O.watchdog = _wd
check("1093: сбой сторожа — событие watchdog-error, проход не падает",
      rc == 0 and any("битая запись" in e.get("why", "") for e in events(kind="watchdog-error")), rc)

# --- metis-0582: срок установки и срок теста ------------------------------------------------------------------------
check("0582: TEST_TIMEOUT — 7200 с (полный набор идёт дольше 25 мин)", O.TEST_TIMEOUT == 7200, O.TEST_TIMEOUT)
PM_BIN = os.path.join(HOME, ".local", "bin")   # sandbox_env ставит его в PATH раньше системных
_touch(PM_BIN, "fakepm", "#!/bin/sh\nsleep 300 &\necho \"kid $!\"\nwait\n")
os.chmod(os.path.join(PM_BIN, "fakepm"), 0o755)
_touch(PM_BIN, "plain-box", '#!/bin/sh\nshift 2\nexec "$@"\n')   # обёртка набора на «ci» отвечает ok сама, команду не зовёт
os.chmod(os.path.join(PM_BIN, "plain-box"), 0o755)
PD = tempfile.mkdtemp(dir=os.path.realpath(HOME))
_touch(PD, "package.json", '{"name": "p"}')
rid, _old, _box = new_id(), (O.package_manager, O.SWEEP_EVERY, O.TEST_TIMEOUT), O.SANDBOX_EXEC
O.package_manager, O.SWEEP_EVERY = lambda d, pkg: "fakepm", 0.3
O.SANDBOX_EXEC = os.path.join(PM_BIN, "plain-box")
try:
    code = O.prepare(PD, rid, heavy=False, timeout=3)
finally:
    O.SANDBOX_EXEC = _box
    O.package_manager, O.SWEEP_EVERY, O.TEST_TIMEOUT = _old
with open(O.root("runs", rid + ".log")) as fh:
    text = fh.read()
kid = next((int(ln.split()[1]) for ln in text.splitlines() if ln.startswith("kid ")), None)
check("0582: установка дольше срока — код -1, внук тоже погашен", code == -1 and kid and not pid_alive(kid, 5), (code, text))
commit(OTHER, {"package.json": json.dumps({"name": "other", "scripts": {"test": "sleep 300", "check": "echo ok"}})}, "hang")
r_hang, r_ok = put_req(qother, OTHER, script="test"), put_req(qother, OTHER, script="check")
O.SWEEP_EVERY, O.TEST_TIMEOUT = 0.3, 5
try:
    rc = O.cmd_run("quick")
finally:
    O.package_manager, O.SWEEP_EVERY, O.TEST_TIMEOUT = _old
check("0582: зависшая проверка остановлена по сроку, следующая заявка той же дорожки прошла в том же заходе",
      rc == 0 and "дольше 5 с" in result(qother, r_hang).get("why", "") and state(qother, r_ok) == "done",
      (rc, result(qother, r_hang), result(qother, r_ok)))

print(f"\n{TOTAL[0] - len(FAILS)}/{TOTAL[0]}")
sys.exit(1 if FAILS else 0)
