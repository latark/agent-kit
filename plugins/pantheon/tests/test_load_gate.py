#!/usr/bin/env python3
"""Перегруженный Mac (metis-0700): самозапуск ждёт (lib/load_gate.py), qmd и метрики идут в фоне (lib/bgrun.py).

Запуск: python3 -I plugins/pantheon/tests/test_load_gate.py  (код выхода 0 — все прошли)
1. Нагрузка выше порога и оба места heavy заняты — отказ самозапуску; одного признака мало; wake и слово владельца идут.
2. Причина с числом — в capacity.jsonl, раз в 10 мин на направление; сухой прогон не пишет.
3. background: префикс taskpolicy -b; taskpolicy нет или отказал (песочница окна) — команда идёт как была.
4. qmd и учёт метрик и правда зовут background.
Помощники — из test_owner_cap.py и test_night.py; места heavy держит сам тест, нагрузка подставная.
"""
import contextlib
import fcntl
import json
import os
import subprocess
import sys
import types
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_owner_cap as TO

TN, N, P, T, check, env = TO.TN, TO.N, TO.P, TO.T, TO.check, TO.env
LG = N.load_wait.__globals__
BG = P.background.__globals__
CORES = os.cpu_count() or 1


@contextlib.contextmanager
def slots(*names):
    fds = []
    os.makedirs(P.path("locks"), exist_ok=True)
    try:
        for n in names:
            fd = os.open(P.path("locks", n + ".lock"), os.O_RDWR | os.O_CREAT, 0o600)
            fds.append(fd)
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        for fd in fds:
            os.close(fd)


@contextlib.contextmanager
def patched(d, **kw):
    old = {k: d[k] for k in kw}
    d.update(kw)
    try:
        yield
    finally:
        d.update(old)


def rows():
    try:
        with open(P.path("capacity.jsonl"), encoding="utf-8") as fh:
            return [json.loads(x) for x in fh]
    except FileNotFoundError:
        return []


def gate(load, kind="autostart", t=T, target="metis-x", **kw):
    with patched(LG, load1=lambda: load):
        return N.gate(kind, t, heavy=0, target=target, **kw)


def test_both_signs():
    env(10.0, 50.0, sec="")
    top = 2.0 * CORES
    with slots("heavy-cmd-1", "heavy-cmd-2"):
        ok, why = gate(top + 1)
        check(not ok and "Mac перегружен" in why and "heavy" in why, f"оба признака, а самозапуск идёт: {ok} {why!r}")
        check(gate(top + 5)[1] == why, "причина меняется с нагрузкой — тревога шла бы каждый проход")
        check(gate(top) == (True, ""), "нагрузка на пороге держит")
        check(gate(None) == (True, ""), "неизвестная нагрузка держит")
        check(gate(top + 1, kind="wake") == (True, ""), "wake придержан")
        check(gate(top + 1, owner=True) == (True, ""), "запуск по слову владельца придержан")
    with slots("heavy-cmd-1"):
        check(gate(top + 1) == (True, ""), "одно место heavy свободно, а самозапуск стоит")
    check(gate(top + 1) == (True, ""), "очередь свободна, а самозапуск стоит")


def test_threshold_from_schedule():
    env(10.0, 50.0, sec="[limits]\nload_per_core = 4\n")
    with slots("heavy-cmd-1", "heavy-cmd-2"):
        check(gate(3.0 * CORES) == (True, ""), "порог из schedule.toml не действует")
        check(not gate(4.0 * CORES + 1)[0], "порог 4 на ядро не держит")


def test_capacity_row():
    env(10.0, 50.0, sec="")
    load = 2.0 * CORES + 3
    with slots("heavy-cmd-1", "heavy-cmd-2"):
        os.environ["PANTHEON_DRYRUN"] = "1"
        try:
            gate(load)
        finally:
            os.environ.pop("PANTHEON_DRYRUN", None)
        check(rows() == [], f"сухой прогон записал замер: {rows()}")
        why = gate(load)[1]
        gate(load, t=T + 60)
        got = rows()
        check(len(got) == 1 and got[0]["result"] == "deferred" and got[0]["why"] == why and got[0]["load1"] == round(load, 1)
              and got[0]["target"] == "metis-x" and got[0]["origin"] == "autostart", f"строка замера: {got}")
        gate(load, t=T + 60, target="metis-y")
        gate(load, t=T + 601)
        check([r["target"] for r in rows()] == ["metis-x", "metis-y", "metis-x"], f"раз в 10 мин на направление: {rows()}")


def test_background():
    argv = ["/bin/echo", "a b"]

    def fake(code):
        def run(cmd, **_kw):
            if code is None:
                raise FileNotFoundError(cmd[0])
            return types.SimpleNamespace(returncode=code)
        return types.SimpleNamespace(run=run, DEVNULL=subprocess.DEVNULL, SubprocessError=subprocess.SubprocessError)
    for code, want in ((0, ["/usr/sbin/taskpolicy", "-b", *argv]), (70, argv), (None, argv)):
        with patched(BG, subprocess=fake(code)):
            got = P.background(argv)
        check(got == want, f"taskpolicy {code}: {got}")
    r = subprocess.run(P.background(argv), capture_output=True, text=True)
    check(r.returncode == 0 and r.stdout == "a b\n", f"настоящий запуск: {r}")


def test_callers():
    env(10.0, 50.0, sec="")
    spec = TN.importlib.util.spec_from_file_location("qmd_bg_test", os.path.join(TN.LIB, "qmd.py"))
    Q = TN.importlib.util.module_from_spec(spec)
    spec.loader.exec_module(Q)
    Q.set_core(types.SimpleNamespace(background=lambda a: ["bg", *a]))
    seen = []
    Q._prepare, Q.qmd_env, Q.workdir = lambda: ("/x/qmd", None), lambda b: {}, lambda: "/"
    Q.run_group = lambda argv, *a: seen.append(argv) or 0
    Q.run(["update"])
    check(seen and seen[0][:2] == ["bg", "/x/qmd"] and seen[0][-1] == "update", f"qmd не в фоне: {seen}")
    seen.clear()
    with patched(P.__dict__, background=lambda a: seen.append(a) or ["/usr/bin/true"]):
        P.board_metrics(None)
    check(len(seen) == 1 and seen[0][-2:] == ["metrics", "run"], f"учёт метрик не в фоне: {seen}")


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in tests:
        try:
            fn()
        except Exception as ex:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            TN.FAILS.append(f"{fn.__name__}: {type(ex).__name__}: {ex}")
    print(f"тестов: {len(tests)}, не прошло: {len(TN.FAILS)}", *TN.FAILS, sep="\n")
    sys.exit(1 if TN.FAILS else 0)
