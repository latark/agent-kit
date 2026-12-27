#!/usr/bin/env python3
"""Запуски по разрешению с runs (lib/limit_runs.py, metis-1552) и имя запуска в шлюзах (metis-1547).

runs = 1 при неделе выше потолка: субагенты запущенного направления работают, второй старт — нет; проверка и списание
идут под одним замком; неудачный старт запуск возвращает; каждый путь запуска называет шлюзу имя окна; общий
`pantheon wake` при потолке поднимает окна из разрешения (metis-1571).

Запуск: python3 -I plugins/pantheon/tests/test_limit_runs.py  (код выхода 0 — все прошли)
Помощники — из test_owner_cap.py и test_night.py.
"""
import ast
import contextlib
import io
import os
import subprocess
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _py311  # noqa: E402, F401 — перезапуск на Python 3.11+

import test_owner_cap as OC  # noqa: E402

TN, N, P, T, env, check = OC.TN, OC.N, OC.P, OC.T, OC.env, OC.check
R = N._limit_runs()
DEC = "limit-1552-test"
CAP90 = '[limits.owner_cap]\npct = 90\ndecision = "zeus-limit"\n'
CAP100 = '[limits.owner_cap]\npct = 100\ndecision = "zeus-limit"\n'


def allow(targets='["dir-alpha", "dir-beta"]', runs=1, pct=100, until="2030-01-01"):
    return (f'[limits.allow]\npct = {pct}\nuntil = "{until}"\ndecision = "{DEC}"\ntarget = {targets}\nruns = {runs}\n')


def fresh(used, sec):
    R._LEAN.clear()
    R._DEAD.clear()
    R._CAME.clear()
    del R._RIDE[:]
    os.environ.pop(R.LEAN_ENV, None)
    return env(used, 95.0, sec=sec)


def agents_ok(ses):
    """Субагент из окна ses: None — можно, иначе причина отказа."""
    return OC.with_session(ses, lambda: OC.with_role("domain-coordinator", lambda: N.agent_gate(T)))


def gate(name):
    return N.gate("autostart", T, heavy=0, target=name)[0]


def run(name, start=lambda: 0, lost=lambda why: "lost"):
    return N.one_run(name, start, lost, t=T)


def spent():
    return R._count(R._load(), DEC)


def test_agents_of_started_window():
    """П. 1 metis-1552: запуск взят, неделя выше потолка — субагенты взявшего окна идут, прочим и новым стартам отказ."""
    fresh(95.0, CAP90 + allow())
    check(gate("dir-alpha") and run("dir-alpha") == 0 and spent() == 1, "запуск dir-alpha не взят")
    check(agents_ok("dir-alpha") is None, f"субагенты запущенного dir-alpha отказаны: {agents_ok('dir-alpha')!r}")
    for ses in ("dir-beta", "dir-gamma", ""):  # назван, но не запускался; не назван; без имени
        check("потолок владельца 90 %" in (agents_ok(ses) or ""), f"субагенты окна {ses!r} открыты чужим запуском")
    for name in ("dir-alpha", "dir-beta"):
        check(not gate(name) and N.launch_cap("tick", t=T, target=name), f"второй запуск {name} при runs = 1 открыт")
    # pct и until разрешения держат и взявшего
    runs = P.path("limit-runs.json")
    st = P.read_json(runs, {})
    for sec in (CAP90 + allow(pct=94), CAP90 + allow(until="2020-01-01")):
        fresh(95.0, sec)
        P.write_json(P.path("limit-runs.json"), st)
        check(agents_ok("dir-alpha"), f"pct или until разрешения не держит взявшего: {sec!r}")
    # прежний вид файла (без holders): счёт действует, взявшие неизвестны
    fresh(95.0, CAP90 + allow())
    P.write_json(P.path("limit-runs.json"), {DEC: 1})
    check(not gate("dir-alpha") and agents_ok("dir-alpha"), "прежний вид limit-runs.json: счёт не действует")


def test_agents_by_request():
    """То же для заявки `pantheon limit request --runs 1`."""
    e = fresh(95.0, CAP90)
    rc, q, out = OC._request("--pct", "99", "--until", "2030-01-01 23:00", "--target", "dir-alpha", "--runs", "1",
                             "--why", "запуск")
    check(rc == 0 and q, f"заявка: {rc} {out!r}")
    OC._say(e, q, "А — Да, разрешить")
    check(gate("dir-alpha") and run("dir-alpha") == 0, "запуск по заявке не прошёл")
    check(agents_ok("dir-alpha") is None and agents_ok("dir-beta"), "заявка: субагенты взявшего окна")
    check(not gate("dir-alpha"), "заявка: второй запуск открыт")


def test_two_names_one_run():
    """П. 2 metis-1552: оба старта прошли шлюз при runs = 1 — запускается ровно один, и в красной зоне, и на потолке."""
    for sec in (CAP100, CAP90):
        fresh(95.0, sec + allow())
        started, whys = [], []

        def lost(why):
            whys.append(why)  # noqa: B023
            return "lost"

        def beta():
            started.append("dir-beta")  # noqa: B023
            return 0

        def alpha():  # пока dir-alpha стартует, приходит dir-beta: списание после старта пустило бы оба
            started.append("dir-alpha")  # noqa: B023
            check(run("dir-beta", beta, lost) == "lost", "второй старт при runs = 1 прошёл")  # noqa: B023
            return 0
        check(gate("dir-alpha") and gate("dir-beta"), "шлюз до старта закрыт")
        check(run("dir-alpha", alpha) == 0, "первый старт не прошёл")
        check(started == ["dir-alpha"] and spent() == 1, f"запущено {started}, списано {spent()}")
        check(whys and DEC in whys[0], f"причина пропуска: {whys}")


def test_two_processes_one_run():
    """П. 2: два процесса сразу — замок общий, списан один запуск; дочернему pantheon start пропуск шлюза передан."""
    e = fresh(95.0, CAP100 + allow())
    check(gate("dir-alpha") and gate("dir-beta"), "шлюз до старта закрыт")
    code = (f"import sys; sys.path.insert(0, {TN.LIB!r}); import pantheon as P\n"
            "print(P.night_mod().one_run(sys.argv[1], lambda: 0, lambda why: 'lost'))")
    procs = []
    for name in ("dir-alpha", "dir-beta"):
        pe = {**OC._cli_env(e, T, role=None), **{k: v for k, v in N.child_env(name).items() if k == R.LEAN_ENV}}
        check(pe.get(R.LEAN_ENV) == f"{name} {DEC}", f"дочернему старту пропуск не передан: {pe.get(R.LEAN_ENV)!r}")
        procs.append(subprocess.Popen([OC.PY311, "-I", "-c", code, name], env=pe, stdout=subprocess.PIPE,
                                      stderr=subprocess.PIPE, text=True))
    got = [p.communicate(timeout=60) for p in procs]
    outs = sorted(o.strip() for o, _ in got)
    check(outs == ["0", "lost"] and spent() == 1, f"процессы: {got}, списано {spent()}")
    # исчерпанное: дочерний старт с переданным пропуском, но без свободного запуска не идёт
    P.write_json(P.path("limit-runs.json"), {DEC: 1, "holders": {DEC: ["dir-alpha"]}})
    pe = {**OC._cli_env(e, T, role=None), R.LEAN_ENV: f"dir-beta {DEC}"}
    r = subprocess.run([OC.PY311, "-I", "-c", code, "dir-beta"], env=pe, capture_output=True, text=True, timeout=60)
    check(r.stdout.strip() == "lost" and "пропуск" in r.stderr, f"дочерний старт без запуска: {r.stdout!r} {r.stderr!r}")


def test_failed_start_returns_run():
    """Старт не вышел (код, пропуск, исключение) — запуск вернулся; срок вышел — окно могло подняться, остаётся взятым."""
    for got, left in ((1, 0), (P.SKIPPED, 0), ((1, None), 0), (0, 1), ((0, "id"), 1), (124, 1)):
        fresh(95.0, CAP90 + allow())
        check(gate("dir-alpha") and run("dir-alpha", lambda: got) == got and spent() == left,  # noqa: B023
              f"старт → {got!r}: списано {spent()}, ждали {left}")
    for exc, left in ((OSError("x"), 0), (subprocess.TimeoutExpired("start", 1), 1)):
        fresh(95.0, CAP90 + allow())

        def boom():
            raise exc  # noqa: B023
        try:
            run("dir-alpha", boom)
            check(False, "исключение старта проглочено")
        except (OSError, subprocess.TimeoutExpired):
            pass
        check(spent() == left and not R._RIDE, f"{type(exc).__name__}: списано {spent()}, ждали {left}")


def test_nonzero_exit_but_window_up_1603():
    """claude вышел не 0: новая живая сессия имени — запуск остаётся взятым; прежняя, чужая и пропуск — вернулся."""
    old = {"id": "a1", "sessionId": "s1", "name": "dir-alpha", "state": "working"}
    new = {"id": "a2", "sessionId": "s2", "name": "dir-alpha", "state": "working"}
    other = {**new, "name": "dir-beta"}
    real = P.agents_all
    cases = ((1, [new], 1), ((1, None), [old, new], 1), (1, [old], 0), (1, [other], 0),
             (1, [{**new, "state": "failed"}], 0), (P.SKIPPED, [new], 0), ((P.SKIPPED, None), [new], 0),
             (OSError("x"), [new], 1))
    try:
        for got, after, left in cases:
            fresh(95.0, CAP90 + allow())
            now = [old]
            P.agents_all = lambda: list(now)  # noqa: B023

            def start():
                now[:] = after  # noqa: B023
                if isinstance(got, OSError):  # noqa: B023
                    raise got  # noqa: B023
                return got  # noqa: B023
            check(gate("dir-alpha"), "шлюз закрыт")
            with contextlib.suppress(OSError):
                run("dir-alpha", start)
            check(spent() == left, f"старт → {got!r}, потом {after}: списано {spent()}, ждали {left}")

        def boom():
            raise OSError("claude agents")
        fresh(95.0, CAP90 + allow())
        P.agents_all = lambda: []
        check(gate("dir-alpha"), "шлюз закрыт")
        P.agents_all = boom
        check(run("dir-alpha", lambda: 1) == 1 and spent() == 0, f"claude agents не ответил: списано {spent()}, ждали 0")
        # metis-1624: не ответил до старта, ответил после — прежняя копия не новая
        for silent in (boom, lambda: None):
            fresh(95.0, CAP90 + allow())
            P.agents_all = lambda: []
            check(gate("dir-alpha"), "шлюз закрыт")
            P.agents_all = silent

            def late():
                P.agents_all = lambda: [old]
                return 1
            check(run("dir-alpha", late) == 1 and spent() == 0, f"до старта ответа нет: списано {spent()}, ждали 0")
    finally:
        P.agents_all = real


def test_unwritable_and_not_needed():
    """Списать нельзя — старт, которому нужно разрешение, не идёт; неделя ниже потолка — старт идёт и без запуска."""
    fresh(95.0, CAP90 + allow())
    check(gate("dir-alpha"), "шлюз закрыт")
    real, err = P.write_json, io.StringIO()

    def deny(p, data):
        if p.endswith("limit-runs.json"):
            raise PermissionError(1, "нет права")
        return real(p, data)
    P.write_json = deny
    try:
        with contextlib.redirect_stderr(err):
            got = run("dir-alpha")
    finally:
        P.write_json = real
    check(got == "lost" and "не списан" in err.getvalue(), f"без записи счёта старт прошёл: {got!r} {err.getvalue()!r}")
    fresh(20.0, CAP90 + allow())
    P.write_json(P.path("limit-runs.json"), {DEC: 1})
    check(gate("dir-beta") and run("dir-beta") == 0 and spent() == 1, "исчерпанное разрешение держит обычный старт")


def raw_state(text):
    os.makedirs(P.STATE, exist_ok=True)
    with open(P.path("limit-runs.json"), "w", encoding="utf-8") as fh:
        fh.write(text)


def read_state():
    with open(P.path("limit-runs.json"), encoding="utf-8") as fh:
        return fh.read()


def quiet(fn, *a):
    """(результат, stderr) вызова fn."""
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        got = fn(*a)
    return got, err.getvalue()


def status():
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        N._limit_req().cmd_status(N._NightRules)
    return out.getvalue()


def test_status_exhausted_1560():
    """metis-1560: `limit status` при исчерпанных запусках — «взято N из M», а не «действует»."""
    e = fresh(95.0, CAP90)
    rc, q, out = OC._request("--pct", "99", "--until", "2030-01-01 23:00", "--target", "dir-alpha,dir-beta",
                             "--runs", "2", "--why", "запуск")
    check(rc == 0 and q, f"заявка: {rc} {out!r}")
    OC._say(e, q, "А — Да, разрешить")
    check(gate("dir-alpha") and run("dir-alpha") == 0 and "действует" in status(), f"1 из 2: {status()!r}")
    check(gate("dir-beta") and run("dir-beta") == 0, "второй запуск не прошёл")
    got = status()
    check("взято 2 из 2" in got and "действует" not in got, f"2 из 2: {got!r}")
    raw_state("{oops")
    got = status()
    check("не читается" in got and "действует" not in got, f"битый счёт: {got!r}")


def test_came_up_keeps_run_1560():
    """Окно поднялось под чужим именем, старт вернул 1 — запуск остаётся взятым; метка прежнего старта не действует."""
    fresh(95.0, CAP90 + allow())
    real = P.agents_all
    P.agents_all = lambda: [{"id": "abcd1234", "name": "dir-alpha (2)", "state": "working"}]
    try:
        check(gate("dir-alpha"), "шлюз закрыт")
        got = run("dir-alpha", lambda: 1 if P.check_new_name("dir-alpha", set()) else 0)
    finally:
        P.agents_all = real
    check(got == 1 and spent() == 1, f"окно под чужим именем: {got!r}, списано {spent()}")
    fresh(95.0, CAP90 + allow())
    R.came_up("dir-alpha")
    check(gate("dir-alpha") and run("dir-alpha", lambda: 1) == 1 and spent() == 0, f"старая метка: списано {spent()}")


def test_broken_state_is_exhausted_1560():
    """Битый limit-runs.json — разрешение исчерпано: счёт не обнуляется и не перезаписывается."""
    al = {"runs": 1, "decision": DEC}
    for text in ("{oops", "[1]", f'{{"{DEC}": "0"}}', f'{{"{DEC}": -1}}', f'{{"{DEC}": true}}'):
        fresh(95.0, CAP90 + allow())
        raw_state(text)
        check(not gate("dir-alpha") and read_state() == text, f"{text!r}: шлюз открыт")
        check(R.take("dir-alpha", lambda t, n: al, T) is None and read_state() == text, f"{text!r}: запуск списан")
        _, err = quiet(R.give_back, "dir-alpha", DEC)
        check("не читается" in err and read_state() == text, f"{text!r}: возврат: {err!r}")
    # файл испортился между шлюзом и стартом — старт не идёт
    fresh(95.0, CAP90 + allow())
    check(gate("dir-alpha"), "без файла счёта шлюз закрыт")
    raw_state("{oops")
    got, _ = quiet(run, "dir-alpha")
    check(got == "lost" and read_state() == "{oops", f"старт при битом счёте: {got!r}")


def test_broken_holders_1560():
    """Кривые holders никому не дают исчерпанное разрешение и не роняют счёт."""
    for holders in ('"dir-alpha"', '["dir-alpha"]', f'{{"{DEC}": "dir-alpha"}}', f'{{"{DEC}": [1, null]}}'):
        fresh(95.0, CAP90 + allow())
        raw_state(f'{{"{DEC}": 1, "holders": {holders}}}')
        check(agents_ok("dir-alpha") and not gate("dir-alpha"), f"holders {holders}: разрешение открыто")
    check(R._names({"holders": {DEC: [1, "a", None]}}, DEC) == ["a"], "_names: не строки не отброшены")
    fresh(95.0, CAP90 + allow(runs=2))
    raw_state(f'{{"{DEC}": 1, "holders": 5}}')
    check(gate("dir-alpha") and run("dir-alpha") == 0 and spent() == 2 and R._names(R._load(), DEC) == ["dir-alpha"],
          f"holders 5: {read_state()}")


def test_holder_stays_until_1560():
    """Взявшее запуск имя остаётся в holders: неудачный повторный старт того же имени его не убирает."""
    fresh(95.0, CAP90 + allow(runs=2))
    check(gate("dir-alpha") and run("dir-alpha") == 0, "первый запуск не прошёл")
    check(gate("dir-alpha") and run("dir-alpha", lambda: 1) == 1 and spent() == 1, "неудачный повтор не возвращён")
    check(gate("dir-beta") and run("dir-beta") == 0 and spent() == 2, "второй запуск не прошёл")
    check(agents_ok("dir-alpha") is None, f"первый взявший потерял разрешение: {agents_ok('dir-alpha')!r}")


def test_session_paths_use_one_run():
    """Продолжение, свежий старт и pantheon start берут запуск через one_run до самого старта."""
    fresh(20.0, "")
    real, seen = N.one_run, []

    def spy(name, start, lost, t=None):
        seen.append(name)
        return "spy"
    N.one_run = spy
    try:
        a = {"id": "aaaaaaaa", "sessionId": "aaaaaaaa-1"}
        got = (P.resume_session("dir-alpha", a, "текст", "tick"), P.fresh_start("dir-beta", a, "текст", "tick"))
    finally:
        N.one_run = real
    check(got == ("spy", "spy") and seen == ["dir-alpha", "dir-beta"], f"старт мимо one_run: {got} {seen}")
    fn = next(f for f in tree("sessions.py").body if isinstance(f, ast.FunctionDef) and f.name == "start")
    check(any(isinstance(c, ast.Call) and getattr(c.func, "attr", "") == "one_run" for c in ast.walk(fn)),
          "pantheon start не берёт запуск через one_run")


def wake_all(names, start=lambda name: 0, dry=False, state="stopped"):
    """Общий `pantheon wake` из терминала владельца: спят names, у каждого открытая задача → (код, кого поднимали, stdout,
    stderr). Шлюз, one_run, resume_session и повторная проверка — настоящие, подменён только запуск claude."""
    glob, started = P._wake.__globals__, []
    P.write_json(P.path("domains.json"), {"domains": {n: ["x"] for n in names}})
    agents = [{"id": f"aaaaaaa{i}", "sessionId": f"aaaaaaa{i}-1", "name": n, "state": state, "startedAt": 1}
              for i, n in enumerate(names)]

    def launch(name, a, text, origin):
        started.append(name)
        return start(name), None
    saved = P.agents_all, P._resume_session, glob["open_tasks"], glob["capacity_note"], os.environ.get("PANTHEON_NOW")
    P.agents_all, P._resume_session = (lambda: agents), launch
    glob["open_tasks"], glob["capacity_note"] = (lambda name: ["metis-0001"]), (lambda *a, **k: None)
    os.environ["PANTHEON_NOW"] = str(T)
    out, err = io.StringIO(), io.StringIO()
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = OC.with_role(None, lambda: P._wake(dry))
    finally:
        P.agents_all, P._resume_session, glob["open_tasks"], glob["capacity_note"] = saved[:4]
        os.environ.pop("PANTHEON_NOW") if saved[4] is None else os.environ.update(PANTHEON_NOW=saved[4])
    return rc, started, out.getvalue(), err.getvalue()


def test_wake_all_raises_allowed_1571():
    """П. 1 metis-1571: потолок достигнут, разрешение с target — общий wake поднимает названное окно, остальные ждут."""
    fresh(95.0, CAP90 + allow('"dir-beta"'))
    rc, started, out, err = wake_all(["dir-alpha", "dir-beta", "dir-gamma"])
    check(rc == 0 and started == ["dir-beta"] and spent() == 1, f"поднято {started}, код {rc}, списано {spent()}: {err}")
    check("поднимаю: dir-beta" in out and all(f"ждёт: {n} — недельный потолок" in out for n in ("dir-alpha", "dir-gamma")),
          f"вывод: {out!r}")
    # запуск взят — повторный проход никого не поднимает
    rc, started, _, err = wake_all(["dir-alpha", "dir-beta"])
    check(rc == 2 and not started and spent() == 1 and "никого не поднимаю" in err, f"повтор: {rc} {started} {err!r}")
    # разрешение без runs открывает все названные окна и ничего не списывает
    fresh(95.0, CAP90 + allow().replace("runs = 1\n", ""))
    rc, started, _, _ = wake_all(["dir-alpha", "dir-beta", "dir-gamma"])
    check(rc == 0 and started == ["dir-alpha", "dir-beta"] and spent() == 0, f"без runs: {rc} {started} {spent()}")


def test_wake_all_counts_runs_1571():
    """Окон в проходе больше, чем запусков, — поднято ровно runs; не поднялось — запуск вернулся и достаётся следующему."""
    names = ["dir-alpha", "dir-beta", "dir-gamma"]
    named = '["dir-alpha", "dir-beta", "dir-gamma"]'
    for runs in (1, 2):
        fresh(95.0, CAP90 + allow(named, runs=runs))
        rc, started, out, _ = wake_all(names)
        check(rc == 0 and started == names[:runs] and spent() == runs, f"runs = {runs}: {started}, списано {spent()}")
        check(all(f"ждёт: {n}" in out for n in names[runs:]), f"runs = {runs}: о ждущих не сказано: {out!r}")
    fresh(95.0, CAP90 + allow(named))
    rc, started, _, _ = wake_all(names, lambda name: 1 if name == "dir-alpha" else 0)
    check(rc == 1 and started == names[:2] and spent() == 1 and R._names(R._load(), DEC) == ["dir-beta"],
          f"сбой первого: код {rc}, {started}, списано {spent()}")
    fresh(95.0, CAP90 + allow(named))
    rc, started, _, _ = wake_all(names, lambda name: 124)  # срок старта вышел — окно могло подняться, запуск взят
    check(rc == 1 and started == names[:1] and spent() == 1, f"срок вышел: {rc} {started} {spent()}")


def test_wake_all_without_allow_1571():
    """П. 2 metis-1571: разрешения нет, оно истекло, исчерпано по pct или названное окно не спит — при потолке никого не
    поднимает, код 2; ниже потолка — поднимает всех; --dry-run потолок не проверяет."""
    names = ["dir-alpha", "dir-beta"]
    for sec in ("", allow(until="2020-01-01"), allow(pct=94)):
        fresh(95.0, CAP90 + sec)
        rc, started, out, err = wake_all(names)
        check(rc == 2 and not started and not out and "потолок владельца 90 %" in err and "никого не поднимаю" in err,
              f"{sec!r}: код {rc}, {started}, {out!r} {err!r}")
    fresh(95.0, CAP90 + allow('"dir-gamma"'))
    rc, started, out, err = wake_all(names)
    check(rc == 2 and not started and spent() == 0 and "никого не поднимаю" in err and "ждёт: dir-alpha" in out,
          f"названное не спит: {rc} {started} {out!r} {err!r}")
    fresh(95.0, CAP90 + allow())
    rc, started, out, _ = wake_all([])
    check(rc == 0 and not started and "будить некого" in out, f"спящих нет: {rc} {out!r}")
    fresh(80.0, CAP90)
    rc, started, _, _ = wake_all(names)
    check(rc == 0 and started == names, f"ниже потолка: {rc} {started}")
    fresh(95.0, CAP90)
    rc, started, out, _ = wake_all(names, dry=True)
    check(rc == 0 and not started and out.count("будет поднята") == 2, f"--dry-run: {rc} {out!r}")


def cap_state(e):
    return P.read_json(os.path.join(e.state, "owner-cap.json"), {})["cards"]


def test_one_card_per_boundary_1579():
    """metis-1579: неделя выше потолка и разрешения сразу — по карточке на границу, повторный общий wake новых не
    заводит; сброс закрывает обе."""
    e = fresh(95.0, CAP90 + allow('"dir-beta"', pct=94))
    for _ in range(3):
        rc, started, _, _ = wake_all(["dir-alpha", "dir-beta"])
        check(rc == 2 and not started, f"выше обоих потолков поднято: {rc} {started}")
    check(len(e.cards()) == 2 and OC.cap_alerts(e) == 2 and len(cap_state(e)) == 2,
          f"карточек {len(e.cards())}, тревог {OC.cap_alerts(e)}: {cap_state(e)}")
    N.cap_close("сброс", 92.0, T)  # расход между границами: закрыта только карточка 94
    check([c["pct"] for c in cap_state(e).values()] == [90.0], f"после сброса до 92: {cap_state(e)}")
    N.cap_close("сброс", 1.0, T)
    check(not cap_state(e) and all(c.get("status") == "dropped" for c in e.cards().values()), f"не закрыты: {e.cards()}")
    wake_all(["dir-alpha", "dir-beta"])
    check(len(e.cards()) == 4 and OC.cap_alerts(e) == 4, f"новое превышение без вопроса: {len(e.cards())}")


def test_card_near_reset_1579():
    """Сброс в чч:10, идут последние минуты недели: карточки обеих границ не вытесняют друг друга."""
    sec = CAP90 + allow('"dir-beta"', pct=94)
    fresh(95.0, sec)
    e = OC.env(95.0, 100.0 * (1 - 600 / TN.WEEK), sec=sec)  # сброс через 10 минут, по округлению — уже прошёл
    for _ in range(3):
        check(not gate("dir-alpha") and not gate("dir-beta"), "выше обоих потолков открыто")
    check(len(e.cards()) == 2 and len(cap_state(e)) == 2, f"карточек {len(e.cards())}: {cap_state(e)}")


def test_old_cap_record_1579():
    """Запись прежнего вида (одна, с key) — та же карточка, не новая."""
    e = fresh(95.0, CAP90)
    gate("dir-alpha")
    (key, rec), = cap_state(e).items()
    P.write_json(P.path("owner-cap.json"), {**rec, "key": key})
    gate("dir-alpha")
    check(len(e.cards()) == 1 and OC.cap_alerts(e) == 1, f"прежняя запись: {len(e.cards())} карточек")


def broken_alerts(e):
    return [ln for ln in e.alerts().splitlines() if "счёт запусков по разрешению не читается" in ln]


def test_broken_state_one_alert_1579():
    """metis-1579: битый limit-runs.json — одна тревога с путём и действием; починка отметку снимает."""
    for text in ("{oops", "[1]", f'{{"{DEC}": "0"}}'):
        e = fresh(95.0, CAP90 + allow())
        raw_state(text)
        for _ in range(3):
            check(not gate("dir-alpha"), f"{text!r}: шлюз открыт")
        got = broken_alerts(e)
        check(len(got) == 1 and P.path("limit-runs.json") in got[0] and "исправить файл" in got[0], f"{text!r}: {got}")
    # починен — отметка снята
    raw_state("{}")
    gate("dir-alpha")
    check(not os.path.exists(P.once_path("limit-runs-broken")), "отметка тревоги не снята после починки")
    e = fresh(95.0, CAP90 + allow())
    gate("dir-alpha")
    check(not broken_alerts(e), f"без файла — тревога: {broken_alerts(e)}")
    os.environ["PANTHEON_DRYRUN"] = "1"
    try:
        raw_state("{oops")
        gate("dir-alpha")
    finally:
        del os.environ["PANTHEON_DRYRUN"]
    check(not os.path.exists(P.once_path("limit-runs-broken")), "пробный запуск поставил отметку тревоги")


def test_reasons_differ_1579():
    """metis-1579: «кончились» и «счёт не читается» — разные сообщения, и в пометке разрешения, и в отказе старта."""
    fresh(95.0, CAP90 + allow())
    raw_state(f'{{"{DEC}": 1}}')
    note = N.allow_read(T)[1]
    check("кончились (1 из 1)" in note and "не читается" not in note, f"кончились: {note!r}")
    raw_state("{oops")
    note = N.allow_read(T)[1]
    check("не читается" in note and P.path("limit-runs.json") in note and "кончились" not in note, f"битый: {note!r}")
    R._DEAD.add(DEC)
    raw_state("{}")
    check("не записать" in N.allow_read(T)[1], f"не списан: {N.allow_read(T)[1]!r}")
    for text, want, other in (("{oops", "не читается", "забрал"), (f'{{"{DEC}": 1}}', "забрал", "не читается")):
        fresh(95.0, CAP90 + allow())
        check(gate("dir-alpha"), "шлюз закрыт")
        raw_state(text)
        whys = []
        quiet(run, "dir-alpha", lambda: 0, whys.append)
        check(whys and want in whys[0] and other not in whys[0], f"{text!r}: {whys}")


def test_red_zone_names_run_count_1579():
    """metis-1579: отказ красной зоны называет причину и про счёт запусков: битый, исчерпанный, не записанный."""
    for text, dead, want in (("{oops", False, "счёт запусков по"), (f'{{"{DEC}": 1}}', False, "кончились (1 из 1)"),
                             ("{}", True, "не записать")):
        fresh(95.0, CAP100 + allow())
        raw_state(text)
        if dead:
            R._DEAD.add(DEC)
        ok, why = N.gate("autostart", T, heavy=0, target="dir-alpha")
        check(not ok and "красная зона" in why and "[limits.allow] не действует" in why and want in why,
              f"{text!r}: причина не названа: {why!r}")


def test_claude_error_returns_run_1579():
    """metis-1579: claude вышел с ошибкой при запуске (настоящий путь свежего старта) — запуск возвращён."""
    fresh(95.0, CAP90 + allow())
    glob = P._fresh_start.__globals__
    saved = P.agents_all, P.window_launch, glob["fresh_target"]
    seen = []

    def launch(*a, **k):
        seen.append(spent())
        return [sys.executable, "-c", "raise SystemExit(2)"]
    P.agents_all, P.window_launch = (lambda: []), launch
    glob["fresh_target"] = lambda name, origin: ("workshop", P.PANTHEON, "win.json", name)
    try:
        check(gate("dir-alpha"), "шлюз закрыт")
        got, err = quiet(P.fresh_start, "dir-alpha", {"id": "aaaaaaaa"}, "текст", "tick")
    finally:
        P.agents_all, P.window_launch, glob["fresh_target"] = saved
    check(got == 2 and seen == [1] and spent() == 0, f"код {got}, при запуске взято {seen}, осталось {spent()}: {err}")


def tree(name, text=None):
    if text is None:
        with open(os.path.join(TN.LIB, name), encoding="utf-8") as fh:
            text = fh.read()
    return ast.parse(text)


def untargeted(name, text=None):
    """{файл:функция} вызовов night.gate, awake.gate и launch_cap без имени окна (target=<выражение>)."""
    out = set()
    for fn in (f for f in tree(name, text).body if isinstance(f, ast.FunctionDef)):
        for c in ast.walk(fn):
            if not isinstance(c, ast.Call):
                continue
            called = getattr(c.func, "attr", None) or getattr(c.func, "id", None)
            if called not in ("gate", "launch_cap"):
                continue
            tg = [k.value for k in c.keywords if k.arg == "target"]
            if not tg or isinstance(tg[0], ast.Constant):
                out.add(f"{name}:{fn.name}")
    return out


def test_target_reaches_gate_1547():
    """metis-1547 п. 3: каждый путь запуска окна называет шлюзу имя — иначе разрешение с target его не открывает. Без
    имени — только задачи тика (окна нет) и общий вопрос `pantheon wake` о потолке (_wake_cap): достигнут — дальше он
    спрашивает по имени каждого окна из разрешения (metis-1571), поимённый wake имя передаёт всегда."""
    lone = {"pantheon.py:job_cap_hold", "sessions.py:_wake_cap"}
    got = set()
    for name in ("awake.py", "watch.py", "sessions.py", "pantheon.py"):
        got |= untargeted(name)
    check(got == lone, f"шлюз зовут без target: {sorted(got ^ lone)}")
    with open(os.path.join(TN.LIB, "watch.py"), encoding="utf-8") as fh:
        text = fh.read()
    for cut in (", target=name", ", target=d"):
        check(cut in text and untargeted("watch.py", text.replace(cut, "")), f"мутант без {cut!r} не пойман")
    # запуск по ответу владельца: названному открыт выше потолка, чужому — нет
    W = P.watch_mod()
    fresh(95.0, CAP90 + allow('"dir-alpha"', runs=3))
    want = {"dir-alpha": "уже поднято этим проходом", "dir-gamma": "не исполняю: недельный потолок"}
    now = os.environ.get("PANTHEON_NOW")
    os.environ["PANTHEON_NOW"] = str(T)  # _word_do зовёт шлюз без времени: по часам машины снимок недели давно сброшен
    try:
        for name, res in want.items():
            W.ONESHOT_STARTED.append(name)
            try:
                got = W._word_do("запустить", name, "metis-0001", "2026-10-14 12:00:00", f"Да — запустить {name}", [], [])
            finally:
                W.ONESHOT_STARTED.remove(name)
            check(got.startswith(res), f"запуск по ответу, {name}: {got!r}")
    finally:
        if now is None:
            del os.environ["PANTHEON_NOW"]
        else:
            os.environ["PANTHEON_NOW"] = now


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    for fn in tests:
        try:
            fn()
        except Exception as ex:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            TN.FAILS.append(f"{fn.__name__}: {type(ex).__name__}: {ex}")
    print(f"тестов: {len(tests)}, не прошло: {len(TN.FAILS)}")
    print(f"{len(tests) - len(TN.FAILS)}/{len(tests)} прошли")
    sys.exit(1 if TN.FAILS else 0)
