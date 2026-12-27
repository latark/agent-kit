#!/usr/bin/env python3
"""Тревога о «принять» argus без записи tests: текст по CI на head и частота опроса gh (metis-1121,
lib/outside_overdue.py). Общие случаи alert_overdue — в test_outside.py.

Запуск: python3 -I plugins/pantheon/tests/test_outside_overdue.py  (код выхода 0 — все прошли)
Проверяет: лимит минут Actions — тревога «подать outside test», а не «чинить код»; признак лимита не проверить — ждать;
в ожидании gh спрашивается раз в CI_POLL, после CI_WAIT_MAX — заново; зелёный CI — тревога с командой записи, у
репозитория кроме agent-kit без совета про ruff. Общая часть — _outside_common.py.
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

M = P.merge_mod()
V = O.sub_mod("overdue")
KIT = "latark/agent-kit"
VIEWS, CI = [], {}


def ci(sha, conclusion, status="COMPLETED", billing=False):
    rows = [{"workflowName": "tests", "name": "affected", "status": status, "conclusion": conclusion},
            {"workflowName": "check-traces", "name": "traces", "status": "COMPLETED", "conclusion": "SUCCESS"}]
    CI.update(sha=sha, rollup=rows, runs=[dict(r, event="pull_request") for r in rows], billing=billing)


def view(repo, pr):
    VIEWS.append((repo, pr))
    return {"headRefOid": CI["sha"], "baseRefName": "main", "statusCheckRollup": CI["rollup"],
            "isCrossRepository": False}


def line(sha):
    return next((x for x in alerts().splitlines() if f"{KIT}@{sha[:12]}" in x), "")


M.pr_view, M.ci_runs_fetch, M.ci_billing_fetch = view, lambda *a: CI["runs"], lambda *a: CI["billing"]
A, B, C, D = (x * 40 for x in "1234")

accept(A, repo=KIT, age=7200)
ci(A, "FAILURE", billing=True)
n = O.alert_overdue()
check("Actions не запустились из-за лимита минут — тревога «подать outside test», без «чинить код»",
      n == 1 and "лимит минут" in line(A) and "pantheon outside test" in line(A) and "чинить код" not in line(A), (n, line(A)))

accept(B, repo=KIT, age=7200)
ci(B, "FAILURE", billing=None)
n = O.alert_overdue()
check("красный, а признак лимита не проверить (gh не ответил) — ждать, без тревоги", n == 0 and not line(B), (n, line(B)))
ci(B, "FAILURE")
t0 = P.now() + V.CI_POLL + 5    # дальше время только вперёд: метку из будущего alert_overdue отбрасывает
O.alert_overdue(t0)
check("следующий опрос: лимита нет — «чинить код»", "чинить код" in line(B), line(B))

accept(C, repo=KIT, age=7200)
ci(C, "", "IN_PROGRESS")
nv, t0 = len(VIEWS), t0 + 5
for dt in (0, 60, V.CI_POLL - 5):
    O.alert_overdue(t0 + dt)
check("CI идёт: три прохода за CI_POLL — gh спрошен один раз", len(VIEWS) == nv + 1 and not line(C), len(VIEWS) - nv)
t1 = t0 + V.CI_POLL + 5
O.alert_overdue(t1)
check("CI_POLL прошёл — gh спрошен снова", len(VIEWS) == nv + 2, len(VIEWS) - nv)
a = P.read_json(O.root("auto.json"), {})
a["ci_wait"][f"{KIT}@{C}"], a["ci_polled"][f"{KIT}@{C}"] = t1 - O.CI_WAIT_MAX - 60, t1
P.write_json(O.root("auto.json"), a)
ci(C, "SUCCESS")
n = O.alert_overdue(t1 + 30)
a = P.read_json(O.root("auto.json"), {})
check("ожидание дольше CI_WAIT_MAX: gh спрошен заново, хотя опрос был только что, — тревога по нынешнему CI, не «не встал»",
      n == 1 and "CI зелёный" in line(C) and "не встал" not in line(C), (n, line(C)))
check("после тревоги меток ожидания и опроса нет", not a["ci_wait"] and not a["ci_polled"], a)
check("повтор — тревога одна", O.alert_overdue(t1 + 60) == 0 and alerts().count(f"{KIT}@{C[:12]}") == 1)
check("зелёный CI: agent-kit — команда с ruff, у другого репозитория её нет",
      "uvx ruff@" in V.text(KIT, D, 5, "ok", 0) and "uvx ruff@" not in V.text("latark/app", D, 5, "ok", 0)
      and "pantheon review test --" in V.text("latark/app", D, 5, "ok", 0))

print(f"\n{TOTAL[0] - len(FAILS)}/{TOTAL[0]}")
sys.exit(1 if FAILS else 0)
