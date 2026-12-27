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


def _watch_mod():
    """lib/watch.py в этом процессе; ядро — заглушка, нужная часть подменяется в самом тесте."""
    spec = importlib.util.spec_from_file_location("pantheon_watch_t", os.path.join(ROOT, "lib", "watch.py"))
    w = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(w)
    return w


def test_saved_without_session_has_no_id_0491():
    """metis-0491: `pantheon saved` вне окна роли (PANTHEON_SESSION нет) не пишет sessionId чужого терминала — ни в метку
    техперезапуска, ни в «можно» после плагинов; из своего окна — пишет."""
    for plugins in (False, True):
        for own in (False, True):
            e = Env()
            e.direction("sv-dir")
            e.agents([bg("sv-dir", "working", SID_B, pid=22)])
            if plugins:
                os.makedirs(e.st("plugins"), exist_ok=True)
                with open(e.st("plugins", "respawn.json"), "w", encoding="utf-8") as fh:
                    json.dump({"since": T0 - 60, "plugins": ["pantheon"], "done": []}, fh)
                mark = e.st("plugins", "respawn-ok", "sv-dir.json")
            else:
                e.run("restart", "--prepare", "обновление", t=T0)
                mark = e.st("maintenance", "sv-dir.json")
            r = e.run("saved", "--by", "sv-dir", "--state", "STATUS.md", t=T0 + 10,
                      extra={"CLAUDE_CODE_SESSION_ID": SID_A} | ({"PANTHEON_SESSION": "sv-dir"} if own else {}))
            rec = json.load(open(mark, encoding="utf-8")) if os.path.exists(mark) else None
            check(rec is not None and rec.get("sessionId") == (SID_A if own else None),
                  f"plugins={plugins} own={own}: метка {rec} {r.stderr[-200:]!r}")


def test_saved_agent_takes_newest_0491():
    """metis-0491: две записи claude agents с одним sessionId — берётся самая свежая, порядок списка не важен; запись с
    другим sessionId, хоть и новее, не берётся."""
    w = _watch_mod()
    old, new = {"id": "o", "sessionId": SID_A, "startedAt": 1}, {"id": "n", "sessionId": SID_A, "startedAt": 5}
    other = {"id": "x", "sessionId": SID_B, "startedAt": 9}
    for mine in ([old, new, other], [other, new, old]):
        got = w.saved_agent("sv-dir", mine, SID_A)
        check(got["id"] == "n", f"взята запись {got['id']} из {[a['id'] for a in mine]}")


def test_zeus_renewed_mark_without_pid_1376():
    """metis-1376: метка saved без pid (прежняя версия) — запасная проверка по sessionId: другая сессия Зевса — метка
    перезапуска снята; та же сессия, метка без sessionId или Зевса нет — стоит."""
    for what, rec, live, gone in (("другая сессия", {"sessionId": SID_A}, SID_B, True),
                                  ("та же сессия", {"sessionId": SID_A}, SID_A, False),
                                  ("метка без id", {}, SID_B, False),
                                  ("Зевса нет", {"sessionId": SID_A}, None, False)):
        e = Env()
        e.agents([bg("zeus", "working", SID_A, pid=23)])
        e.run("restart", "--prepare", "обновление", t=T0)
        os.makedirs(e.st("maintenance"), exist_ok=True)
        with open(e.st("maintenance", "zeus.json"), "w", encoding="utf-8") as fh:
            json.dump({"time": "2026-10-15 00:46", "state": "STATUS.md", "by": "zeus"} | rec, fh)
        e.agents([bg("zeus", "working", live, pid=24)] if live else [bg("coord-q", "working", SID_B, pid=25)])
        r = e.run("restart", "--status", t=T0 + 40)
        check(os.path.exists(e.st("maintenance.json")) != gone, f"{what}: снята={not gone} {r.stdout!r} {r.stderr[-200:]!r}")


if __name__ == "__main__":
    sys.path.append(os.path.join(os.path.dirname(ROOT), "guard", "tests"))
    from _par import run_cases  # случаи параллельно, каждый в своём fork (metis-0544)
    n = run_cases([(k, v) for k, v in sorted(globals().items()) if k.startswith("test_")], FAILS,
                  lambda name, err: FAILS.append(f"{name}: {err}"))
    print(f"тестов: {n}, не прошло: {len(FAILS)}")
    sys.exit(1 if FAILS else 0)
