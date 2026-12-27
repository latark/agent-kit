#!/usr/bin/env python3
"""Рост недели до значения около pre после отметки досрочного сброса (metis-1079; night_snap.near_repeated).

Запуск: python3 -I plugins/pantheon/tests/test_limit_repeat.py  (код выхода 0 — все прошли)
- повторённый через NEAR_REPEAT_SEC замер около pre — настоящий рост: неделя и max отметки растут;
- одиночный (и тот же снимок, прочитанный дважды) — старый pct простаивающего окна: неделя прежняя;
- неделя далеко от pre (больше NEAR_RISE_PP) — повтору не верим, сколько бы он ни держался: старое окно пишет часами;
- замер ниже между двумя около pre начинает счёт заново; новая отметка — тоже; первым после отметки 99 не берётся.
"""
import importlib.util
import json
import os
import shutil
import sys
import tempfile
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _py311 import PY311  # noqa: E402,F401  — Python 3.11+ и PANTHEON_TEST=1

ROOT = os.path.realpath(tempfile.mkdtemp(prefix="limit-repeat-"))
LIB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lib")
T = datetime(2026, 11, 12, 14, 0).timestamp()
RESETS = T + 22 * 3600
os.environ.update({"PANTHEON_HOST": "mac-a", "HOME": ROOT, "PANTHEON_HOME": os.path.join(ROOT, "ai", "pantheon"),
                   "PANTHEON_STATE": os.path.join(ROOT, "state"), "PANTHEON_SCHEDULE_DEFAULTS": os.devnull})
_spec = importlib.util.spec_from_file_location("pantheon_limit_repeat", os.path.join(LIB, "pantheon.py"))
P = importlib.util.module_from_spec(_spec)
sys.modules["pantheon_limit_repeat"] = P
_spec.loader.exec_module(P)
N = P.night_mod()
results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"  [{str(detail)[:500]}]"))


def setup(tag, pre=99):
    """Свои папки, pre % до сброса и ручная отметка в T."""
    d = os.path.join(ROOT, tag)
    sl = os.path.join(d, "claude-statusline")
    os.makedirs(sl)
    P.HOME, P.STATE, P.LIMIT_SNAPSHOT = d, os.path.join(d, "state"), os.path.join(sl, "five-hour")
    snap(-600, pre)
    N.mark_write(T, *N.week_rows())


def snap(sec, pct):
    """seven-day перезаписан замером pct в T + sec."""
    with open(os.path.join(os.path.dirname(P.LIMIT_SNAPSHOT), "seven-day"), "w", encoding="utf-8") as fh:
        fh.write(f"{pct} {RESETS:.0f} {T + sec:.0f}\n")


def week(sec, pct):
    """Неделя после замера pct в T + sec."""
    snap(sec, pct)
    w = N.snapshot(T + sec)["week"]
    return w and w[0]


def mark():
    with open(N.reset_mark_path(), encoding="utf-8") as fh:
        return json.load(fh)


GAP = N.NEAR_REPEAT_SEC


def test_repeated():
    setup("repeated")
    check("рост до 97 учтён", week(3600, 97) == 97)
    check("первый 99 ещё не берётся", week(3700, 99) == 97)
    check("повтор раньше срока не берётся", week(3700 + GAP - 1, 99) == 97)
    check("повторённый 99 — настоящий рост", week(3700 + GAP, 99) == 99, mark())
    check("max отметки поднят", mark()["max"] == 99, mark())
    check("после подтверждения неделя не убывает", week(3800 + GAP, 97) == 99)


def test_single():
    setup("single")
    check("96 после отметки", week(60, 96) == 96)
    check("одиночный 99 не берётся", week(120, 99) == 96)
    check("тот же снимок через час — тот же один замер", N.snapshot(T + 120 + 2 * GAP)["week"][0] == 96, mark())
    check("max отметки прежний", mark()["max"] == 96, mark())


def test_idle_window():
    """Регрессия metis-1075: 72 до сброса, работающее окно видит 29, простаивающее два часа с лишним пишет 72."""
    setup("idle", 72)
    check("29 после отметки", week(60, 29) == 29)
    got = {week(sec, 72) for sec in range(300, 4 * GAP + 600, 300)}
    check("старое число неделю не поднимает", got == {29}, got)
    check("max отметки 29, счёт не начат", mark()["max"] == 29 and "near" not in mark(), mark())
    check("работающее окно видит 31", week(5 * GAP, 31) == 31)


def test_rise_edge():
    for name, low, want in (("ровно NEAR_RISE_PP", 99 - N.NEAR_RISE_PP, 99), ("дальше", 98 - N.NEAR_RISE_PP, None)):
        setup(f"edge-{want}")
        week(60, low)
        week(120, 99)
        got = week(120 + GAP, 99)
        check(f"{name}: неделя {want or 'прежняя'}", got == (want or low), (got, mark()))


def test_lower_between():
    setup("lower")
    week(60, 95)
    week(120, 99)
    check("работающее окно видит 96", week(GAP, 96) == 96)
    check("99 после 96 — счёт заново", week(200 + GAP, 99) == 96, mark())
    check("и до срока не берётся", week(199 + 2 * GAP, 99) == 96, mark())


def test_first_and_new_mark():
    setup("first")
    check("99 первым после отметки — неделя неизвестна", week(60, 99) is None)
    check("и повторённый без известной недели — тоже", week(60 + GAP, 99) is None, mark())
    week(100 + GAP, 95)
    week(200 + GAP, 99)
    check("счёт начат", "near" in mark(), mark())
    N.mark_write(T + 300 + GAP, *N.week_rows())
    check("новая отметка — счёт заново", "near" not in mark(), mark())
    week(400 + GAP, 95)
    check("старый счёт новой отметке не засчитан", week(300 + 2 * GAP, 99) == 95, mark())
    d = mark()
    P.write_json(N.reset_mark_path(), {**d, "near": "x"})
    check("кривое поле near — как нет", week(500 + 2 * GAP, 99) == 95, mark())


if __name__ == "__main__":
    for fn in [v for k, v in sorted(globals().items()) if k.startswith("test_")]:
        try:
            fn()
        except Exception as ex:  # noqa: BLE001 — упавший тест не прячет остальные
            check(f"{fn.__name__}: {type(ex).__name__}: {ex}", False)
    shutil.rmtree(ROOT, True)
    print(f"{results.count(True)}/{len(results)}")  # итог в виде, который знает run-tests.py (TEST_SUMMARY)
    sys.exit(0 if results and all(results) else 1)
