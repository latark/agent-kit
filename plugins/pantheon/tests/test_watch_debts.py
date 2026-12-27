#!/usr/bin/env python3
"""Дежурный, долги ревью: живое не гасится, напоминание одно, записи не теряются (metis-0491, 0301, 0304, 0689, 1143,
1195, 1243, 1244, 1376, 0231). Общая часть — _watch_common.py."""
# ruff: noqa: F403, F405
import importlib.util
import json
import os
import sys
import time
from datetime import datetime
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _watch_common import *  # noqa: F403

SID_A = "a1a1a1a1-1111-4111-8111-111111111111"
SID_B = "b2b2b2b2-2222-4222-8222-222222222222"


def test_restart_go_owner_only_unused_1143():
    """metis-1143 Д1: «да» на [id] уже перезапустило mm-dir — `--go --owner` с тем же id берёт только nn-dir. Прежняя
    запись (журнал restart-owner/<id> без метки <id>@<окно>) — тоже «использовано»: owner_use её не видит, держит
    вычитание forced -= reused."""
    go = {"PANTHEON_DRYRUN": "1", "PANTHEON_ALERTS_IN_DRYRUN": "1"}
    for legacy in (False, True):
        e = Env()
        e.direction("mm-dir")
        e.direction("nn-dir")
        e.agents([bg("mm-dir", "blocked", SID_A, pid=21), bg("nn-dir", "working", SID_B, pid=22)])
        at = datetime.fromtimestamp(T0 - 60).strftime("%Y-%m-%d %H:%M:%S")
        with open(e.st("owner-log", "zeus.md"), "a", encoding="utf-8") as fh:
            fh.write(f"\n## {at} · окно вопросов\nвопрос: [two-1143] Перезапустить окна: mm-dir, nn-dir?\nответ: Да\n")
        if legacy:
            os.makedirs(e.st("restart-owner"), exist_ok=True)
            with open(e.st("restart-owner", "two-1143"), "w", encoding="utf-8") as fh:
                fh.write("14.11 12:00 mm-dir\n")
        else:
            r = e.run("restart", "--only", "mm-dir", "--owner", "two-1143", t=T0, extra=go)
            check(r.returncode == 0 and "[resume] mm-dir" in r.stdout, f"--only: {r.returncode} {r.stderr!r}")
        e.run("restart", "--prepare", "обновление", t=T0 + 10)
        r = e.run("restart", "--go", "--owner", "two-1143", t=T0 + 40, extra=go)
        check("[resume] nn-dir" in r.stdout, f"legacy={legacy}: nn-dir не перезапущено: {r.stdout!r} {r.stderr!r}")
        check("[resume] mm-dir" not in r.stdout, f"legacy={legacy}: mm-dir перезапущено второй раз: {r.stdout!r}")
        check("mm-dir («да» на [two-1143] уже использовано)" in r.stdout, f"legacy={legacy}: причина: {r.stdout!r}")


if __name__ == "__main__":
    sys.path.append(os.path.join(os.path.dirname(ROOT), "guard", "tests"))
    from _par import run_cases  # случаи параллельно, каждый в своём fork (metis-0544)
    n = run_cases([(k, v) for k, v in sorted(globals().items()) if k.startswith("test_")], FAILS,
                  lambda name, err: FAILS.append(f"{name}: {err}"))
    print(f"тестов: {n}, не прошло: {len(FAILS)}")
    sys.exit(1 if FAILS else 0)
