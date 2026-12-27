#!/usr/bin/env python3
"""Доли недели Пантеон/проекты и потолок по доле (lib/night_share.py, metis-0484).

Запуск: python3 -I plugins/pantheon/tests/test_night_share.py  (код выхода 0 — все прошли)
- status печатает две доли по поддельному журналу учёта: только закрытые в эту неделю (после отметки сброса — после неё),
  последняя строка на задачу; данных нет — «доли неизвестны»;
- [week_share] policy.toml: ключа нет — ночь как раньше; доля на потолке — новое ночью не берётся с причиной, другая
  доля, respawn, день и слово владельца — идут; доля неизвестна на потолке или значение кривое — ночью отказ.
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

ROOT = os.path.realpath(tempfile.mkdtemp(prefix="night-share-"))
LIB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lib")
T = datetime(2026, 10, 15, 23, 30).timestamp()  # ночь на 16.10
RESETS = T + 3 * 86400
CORE, PROJ = "metis-pantheon", "demo-one"  # второе имя вымышленное
os.environ.update({"PANTHEON_HOST": "mac-a", "HOME": ROOT, "PANTHEON_HOME": os.path.join(ROOT, "ai", "pantheon"),
                   "PANTHEON_STATE": os.path.join(ROOT, "state"), "PANTHEON_SCHEDULE_DEFAULTS": os.devnull,
                   "PANTHEON_NOTIFY_LOG": os.path.join(ROOT, "notify.log")})
_spec = importlib.util.spec_from_file_location("pantheon_night_share_test", os.path.join(LIB, "pantheon.py"))
P = importlib.util.module_from_spec(_spec)
sys.modules["pantheon_night_share_test"] = P
_spec.loader.exec_module(P)
N = P.night_mod()
results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"  [{str(detail)[:500]}]"))


def row(tid, direction, usd, ago_h=10.0, **kw):
    at = datetime.fromtimestamp(T - ago_h * 3600).isoformat(timespec="seconds")
    return {"id": tid, "direction": direction, "usd": usd, "closed": at[:10], "closed_at": at, "recorded_at": at, **kw}


# Пантеон 90 $, проекты 10 $: при неделе 60 % — 54 и 6 %
ROWS = [row("m-1", CORE, 60.0), row("m-2", CORE, 30.0), row("t-1", PROJ, 8.0), row("a-1", "demo-two", 2.0)]
SPLIT = "Пантеон 54 % · проекты 6 % (demo-one 4,8 %, demo-two 1,2 %)"


def setup(rows, policy=None, used=60.0):
    """Свои папки: неделя used, ночь открыта в 23:00, журнал учёта rows (None — файла нет), policy.toml."""
    d = tempfile.mkdtemp(dir=ROOT)
    P.HOME, P.PANTHEON, P.STATE = d, os.path.join(d, "ai", "pantheon"), os.path.join(d, "state")
    P.LIMIT_SNAPSHOT = os.path.join(d, "statusline", "five-hour")
    P._TASKS = None
    write(os.path.join(P.PANTHEON, "schedule.toml"), 'primary_host = "mac-a"\n')
    if used is not None:
        write(P.LIMIT_SNAPSHOT, f"10 {T + 3600:.0f} {T:.0f}\n")
        write(os.path.join(d, "statusline", "seven-day"), f"{used} {RESETS:.0f} {T:.0f}\n")
    if rows is not None:
        write(os.path.join(P.PANTHEON, "metrics", "tasks.jsonl"), "".join(json.dumps(r) + "\n" for r in rows))
    if policy is not None:
        write(os.path.join(d, ".claude", "pantheon", "policy.toml"), policy)
    P.write_json(N.state_path(datetime.fromtimestamp(T).date()), {
        "answer": "да", "opened_at": T - 1800, "start_pct": used, "last_used": used, "resets_at": RESETS, "budget_pct": 3})


def write(p, text):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as fh:
        fh.write(text)


def gate(target, kind="autostart", t=T, **kw):
    return N.gate(kind, t, heavy=0, target=target, **kw)


def shares_line():
    return next(x for x in N.status_lines(T) if x.startswith("Доли недели"))


def test_status():
    setup(ROWS)
    check("status: две доли и направления", SPLIT in shares_line(), shares_line())
    check("status: потолка нет — строки о нём нет", not [x for x in N.status_lines(T) if "Потолок по доле" in x])
    old, late = row("m-0", CORE, 500.0, ago_h=4.5 * 24), row("m-9", CORE, 500.0, ago_h=-1)
    first = row("t-1", PROJ, 700.0, ago_h=20)
    setup([old, late, first, *ROWS])
    check("прошлая неделя, будущее и старая строка задачи не в счёт", SPLIT in shares_line(), shares_line())
    setup([row("m-3", CORE, 500.0, ago_h=30), *ROWS])
    P.write_json(N.reset_mark_path(), {"at": T - 24 * 3600, "resets_at": RESETS, "max": 60})
    check("после досрочного сброса — только закрытое после отметки", SPLIT in shares_line(), shares_line())
    setup([*ROWS, row("t-2", PROJ, 0.0)])
    check("задача без расхода названа", "без записи расхода задач: 1" in shares_line(), shares_line())
    setup([row("i-1", "inbox", 90.0), row("t-1", PROJ, 10.0)])
    check("задачи Пританея — Пантеон", "Пантеон 54 % · проекты 6 %" in shares_line(), shares_line())


def test_unknown():
    for name, rows in (("журнала нет", None), ("журнал пуст", []), ("расход не записан", [row("m-1", CORE, 0.0)]),
                       ("расход кривой", [row("m-1", CORE, "9"), row("m-2", CORE, float("nan"))])):
        setup(rows)
        check(f"{name} — доли неизвестны", "доли неизвестны" in shares_line() and "0 %" not in shares_line(), shares_line())
    setup(ROWS, used=None)
    check("недели нет — доли неизвестны", "доли неизвестны" in shares_line(), shares_line())
    setup([row("m-1", CORE, 5.0), row("t-1", PROJ, 0.0)])
    check("у проектов расход не записан — не ноль", "проекты неизвестно" in shares_line(), shares_line())


def test_no_key():
    for name, policy in (("файла нет", None), ("раздела нет", "[merge_repos]\n"), ("битый без раздела", "x = [\n")):
        for rows in (ROWS, None):
            setup(rows, policy)
            check(f"{name}, журнал {bool(rows)}: ночь как раньше", gate(CORE) == (True, "") == gate(PROJ, "wake"),
                  (gate(CORE), gate(PROJ, "wake")))


def test_cap():
    setup(ROWS, "[week_share]\npantheon = 50\n")
    for kind in ("autostart", "wake"):
        ok, why = gate(CORE, kind)
        check(f"{kind}: доля выше потолка — отказ с причиной", not ok and "54 % недели при потолке 50 %" in why, why)
    check("без имени — держит", not gate(None)[0])
    check("другая доля идёт", gate(PROJ) == (True, ""), gate(PROJ))
    check("respawn идёт", gate(CORE, "respawn") == (True, ""), gate(CORE, "respawn"))
    check("слово владельца идёт", gate(CORE, owner=True) == (True, ""))
    day = T - 9.5 * 3600
    write(os.path.join(os.path.dirname(P.LIMIT_SNAPSHOT), "seven-day"), f"45 {day + 3 * 86400:.0f} {day:.0f}\n")
    write(P.LIMIT_SNAPSHOT, f"10 {day + 3600:.0f} {day:.0f}\n")
    check("днём потолок доли не держит", gate(CORE, t=day) == (True, ""), gate(CORE, t=day))
    setup(ROWS, "[week_share]\npantheon = 50\nprojects = 10\n")
    text = "\n".join(N.status_lines(T))
    check("status печатает причину", "Потолок по доле: доля «Пантеон» 54 % недели при потолке 50 %" in text, text)
    check("status: недостигнутый потолок", "Потолок по доле: проекты — 10 % недели, не достигнут" in text, text)
    setup(ROWS, "[week_share]\npantheon = 54\nprojects = 5\n")
    check("ровно на потолке — отказ", not gate(CORE)[0])
    check("потолок проектов держит проекты", not gate(PROJ)[0] and "«проекты» 6 %" in gate(PROJ)[1], gate(PROJ))
    setup(ROWS, "[week_share]\npantheon = 55\n")
    check("ниже потолка — идёт", gate(CORE) == (True, ""), gate(CORE))


def test_cap_no_data():
    setup(None, "[week_share]\npantheon = 50\n")
    ok, why = gate(CORE)
    check("доля неизвестна, неделя на потолке — отказ", not ok and "доли неизвестны" in why, why)
    setup(None, "[week_share]\npantheon = 61\n")
    check("неделя ниже потолка доли — идёт и без журнала", gate(CORE) == (True, ""), gate(CORE))
    for bad in ('"50"', "true", "nan", "-1", "101"):
        setup(ROWS, f"[week_share]\npantheon = {bad}\n")
        ok, why = gate(CORE)
        check(f"кривое значение {bad} — отказ", not ok and "не разобран" in why and gate(PROJ)[0], why)
    setup(ROWS, "week_share = 5\n")
    check("раздел не раздел — отказ", not gate(CORE)[0])
    setup(ROWS, "[week_share]\npantheon = 90\nx = [\n")
    check("битый файл с разделом — отказ", not gate(CORE)[0] and "не разобран" in "\n".join(N.status_lines(T)))
    setup(ROWS, "[week_share]\npanteon = 50\n")
    check("опечатка в ключе видна в status", "неизвестный ключ" in "\n".join(N.status_lines(T)))
    check("и в сводке", "неизвестный ключ" in "\n".join(N.report_lines(T)))


def test_unreadable():
    """policy.toml есть, но не читается (здесь на его месте папка): ночь как раньше, но не молча."""
    setup(ROWS)
    check("порядок — в сводке ни строки", not [x for x in N.report_lines(T) if "Потолок по доле" in x])
    os.makedirs(os.path.join(P.HOME, ".claude", "pantheon", "policy.toml"))
    check("ночь идёт", gate(CORE) == (True, ""), gate(CORE))
    for name, fn in (("status", N.status_lines), ("сводка", N.report_lines)):
        text = "\n".join(fn(T))
        check(f"{name}: файл не читается", "Потолок по доле: policy.toml не читается" in text, text)


if __name__ == "__main__":
    for fn in [v for k, v in sorted(globals().items()) if k.startswith("test_")]:
        try:
            fn()
        except Exception as ex:  # noqa: BLE001 — упавший тест не прячет остальные
            check(f"{fn.__name__}: {type(ex).__name__}: {ex}", False)
    shutil.rmtree(ROOT, True)
    print(f"{results.count(True)}/{len(results)}")  # итог в виде, который знает run-tests.py (TEST_SUMMARY)
    sys.exit(0 if results and all(results) else 1)
