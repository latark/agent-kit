#!/usr/bin/env python3
"""metis-1130: стоп по [limits.allow] называет верный срок, просроченное разрешение видно тревогой watch.

Запуск: python3 -I plugins/pantheon/tests/test_allow_stop.py  (код выхода 0 — все прошли)
Помощники (Env, day, check) — из test_night.py.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _py311 import PY311  # noqa: E402, F401

import test_night as TN

check, day, Env, N, WEEK = TN.check, TN.day, TN.Env, TN.N, TN.WEEK
BASE = 'primary_host = "mac-a"\n[limits]\nred_pct = 20\n'
ALLOW = '[limits.allow]\npct = 30\nuntil = "2026-10-15 15:00"\ndecision = "owner-word-ref"\n'


def agent_why(role, t):
    old = os.environ.get("PANTHEON_ROLE")
    os.environ["PANTHEON_ROLE"] = role
    try:
        return N.agent_gate(t)
    finally:
        os.environ.pop("PANTHEON_ROLE", None)
        if old is not None:
            os.environ["PANTHEON_ROLE"] = old


def test_expired_allow_alert():
    t, late = day("14:00"), day("16:00")
    e = Env(BASE + ALLOW)
    e.at_line(late, 10, resets=t + 6 * 86400)
    e.watch(late)
    check("разрешение до даты не действует: истекло" in e.alerts(), f"1130: нет тревоги: {e.alerts()}")


def test_stop_names_until():
    """Стоп по pct разрешения называет его until; разрешение дольше недели кончает стоп сбросом."""
    t = day("14:00")
    for until, stop in (("2026-10-15 15:00", "до 2026-10-15 15:00"), ("2026-10-30 15:00", "до сброса недели")):
        e = Env(BASE + ALLOW.replace("2026-10-15 15:00", until))
        e.at_line(t, 20, resets=t + 6 * 86400)  # ≈ 34 % ≥ 30
        N.gate("autostart", t, heavy=0)
        m = N.measure(t)
        why = N.cap_why(m, N.owner_cap(t, m))
        check(f"разрешение до {until}" in why, f"1130: cap_why: {why}")
        for w in (agent_why("domain-coordinator", t), agent_why("hq", t), N.launch_cap("tick", t=t)):
            check(w and stop in w, f"1130: срок {stop!r}: {w!r}")
            check(("до сброса недели" in str(w)) == (stop == "до сброса недели"), f"1130: лишний срок: {w!r}")
        check(f"новые запуски стоят {stop}" in e.alerts(), f"1130: тревога о стопе: {e.alerts()}")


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
    sys.exit(1 if TN.FAILS else 0)
