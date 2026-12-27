#!/usr/bin/env python3
"""Принятые PR без заявки на слияние: stuck_pass в lib/merge.py и его запуск тиком (merge_kick).

Раз в STUCK_EVERY проход обходит открытые PR с «принять» argus: шлюз пройден — ставит обычную заявку и ничего не
сливает; не пройден, а «принять» старше суток — одна тревога в сутки на head. Отказ владельца и cancel на этот head —
ни заявки, ни тревоги, новый head — снова в счёт; погасшая заявка — только тревога; снятая шлюзом — не раньше 6 ч.
Черновик, PR без «принять» и сбой gh — тишина, проход жив. Поддельные gh, окно и HOME — из _merge_common.

Запуск: python3 -I plugins/pantheon/tests/test_merge_stuck.py  (код выхода 0 — все прошли)
"""
import json
import os
import subprocess
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _merge_common as mc  # noqa: E402  (Box, поддельные gh и окно)

T0, SHA, SHA2, PR, REPO = mc.T0, mc.SHA, mc.SHA2, mc.PR, mc.REPO
HOUR = 3600
OLD, YOUNG = 30 * HOUR, 2 * HOUR   # возраст «принять»: старше суток и моложе
RESULTS = []   # [имя, прошла ли]

# gh pr list: ответ — rec/gh-list.json, файла нет — сбой с кодом 1; остальное — как в общем поддельном gh
FAKE_GH = mc.FAKE_GH.rsplit("sys.exit(2)", 1)[0] + r'''
if sys.argv[1:3] == ["pr", "list"]:
    p = os.path.join(rec, "gh-list.json")
    if not os.path.exists(p):
        sys.stderr.write("HTTP 502\n")
        sys.exit(1)
    print(open(p).read())
    sys.exit(0)
sys.exit(2)
'''


def check(name, cond, detail=""):
    print(("ok   " if cond else "FAIL ") + name + ("" if cond else f" — {detail}"))
    RESULTS.append([name, bool(cond)])


def listed(b, sha=SHA, draft=False):
    b.set("gh-list.json", json.dumps([{"number": PR, "headRefOid": sha, "isDraft": draft, "baseRefName": "main",
                                       "updatedAt": "2026-10-01T00:00:00Z"}]))


def mark(b, at):
    """Когда был прошлый обход."""
    with open(os.path.join(b.state, "merge-stuck.json"), "w") as fh:
        json.dump({"at": at}, fh)


def accepted(b, sha=SHA, age=YOUNG, n=2, t=T0):
    """Запись тестов и n «принять» разных argus на sha, записанных age секунд назад."""
    b.add("tests", sha=sha, who="")
    when = datetime.fromtimestamp(t - age).astimezone().strftime("%Y-%m-%dT%H:%M:%S%z")   # как пишет шлюз guard
    for i in range(n):
        b.add("accept", sha=sha, sid=f"s{i}", aid=f"a{i}", time=when)


def box(age=YOUNG, n=2, last=T0 - HOUR):
    """Открытый PR с зелёным CI и n «принять»; прошлый обход — в last (по умолчанию пора снова)."""
    b = mc.Box()
    mc.script(os.path.join(b.bin, "gh"), FAKE_GH)
    b.records = []
    accepted(b, age=age, n=n)
    listed(b)
    mark(b, last)
    return b


def stuck_alerts(b):
    return [ln for ln in b.alerts().splitlines() if "после «принять» argus" in ln]


def quiet(b):
    return b.req() is None and not stuck_alerts(b) and not b.merges()


def journal(b, event, at, sha=SHA):
    """Строка merge.jsonl о прошлой заявке."""
    d = os.path.join(b.state, "logs")
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "merge.jsonl"), "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"time": datetime.fromtimestamp(at).strftime("%Y-%m-%d %H:%M"), "repo": REPO, "pr": PR,
                             "sha": sha, "event": event}) + "\n")


def test_ready_requested():
    b = box()
    r = b.run()
    q = b.req() or {}
    check("принят и зелёный без заявки: обход ставит одиночную заявку на head от планового прохода",
          r.returncode == 0 and q.get("sha") == SHA and q.get("by") == "плановый проход" and q.get("created") == T0
          and "summary" in q and "batch" not in q, (q, b.outs[-1]))
    check("обход сам не сливает: ни окна, ни согласия, ни gh pr merge",
          not b.merges() and not b.windows() and not b.approve_lines(), b.calls("gh"))
    rec = (mc.jsonl(b) or [{}])[-1]
    check("в журнале событие request с auto", rec.get("event") == "request" and rec.get("auto") is True, rec)
    check("заявка поставлена — тревоги нет", not stuck_alerts(b), b.alerts())
    b.run(t=T0 + 60)
    check("дальше обычный путь: окно Touch ID и одно слияние", len(b.windows()) == 1 and mc.merged_once(b), b.outs[-1])


def test_hourly():
    b = box(n=1)
    b.run()
    n = len(b.calls("gh"))
    b.run(t=T0 + HOUR - 1)
    check("повторный обход раньше часа: ни одного вызова gh", n > 0 and len(b.calls("gh")) == n, b.calls("gh"))
    b.run(t=T0 + HOUR)
    check("через час обход идёт снова", len(b.calls("gh")) > n, len(b.calls("gh")))


def test_waiting_not_doubled():
    b = box(last=T0)
    b.request()
    b.run(t=T0 + HOUR, extra=mc.AWAY)
    check("заявка на этот head уже стоит: второй нет, прежняя цела",
          b.log().count("request") == 1 and (b.req() or {}).get("created") == T0, (b.log(), b.req()))


def test_owner_refused():
    b = box(age=OLD, last=T0)
    b.request()
    b.set("touchid-rc", 1)
    b.run(t=T0 + 10)
    check("владелец отказал в окне: событие refused", b.log()[-1:] == ["refused"], b.log())
    b.run(t=T0 + HOUR)
    check("отказ владельца на этот head: ни заявки, ни тревоги", quiet(b), (b.req(), b.alerts(), b.outs[-1]))
    accepted(b, sha=SHA2)
    b.view(SHA2)
    listed(b, SHA2)
    b.run(t=T0 + 2 * HOUR)
    check("новый head после отказа: заявка стоит", (b.req() or {}).get("sha") == SHA2, b.outs[-1])


def test_cancelled():
    b = box(age=OLD, last=T0)
    b.request()
    b.cli(["merge", "cancel", str(PR), "-R", REPO])
    b.run(t=T0 + HOUR)
    check("заявку сняли cancel: ни заявки, ни тревоги", b.log()[-1:] == ["cancelled"] and quiet(b),
          (b.log(), b.alerts()))


def test_expired():
    b = box(age=OLD, last=T0)
    b.request()
    b.run(t=T0 + 24 * HOUR + 1, extra=mc.AWAY)
    got = stuck_alerts(b)
    check("заявка погасла: новой нет, одна тревога с командой",
          "expired" in b.log() and b.req() is None and len(got) == 1
          and f"pantheon merge request {PR} -R {REPO}" in got[0], (b.log(), b.alerts()))


def test_gate_dropped_retry():
    for ago, want in ((HOUR, False), (7 * HOUR, True)):
        b = box()
        journal(b, "gate", T0 - ago)
        b.run()
        check(f"шлюз снял заявку {ago // HOUR} ч назад, теперь пройден: заявка {'стоит' if want else 'ещё не ставится'}",
              (b.req() is not None) is want and not stuck_alerts(b), b.outs[-1])


def test_gate_failed_old():
    b = box(age=OLD, n=1)
    r = b.run()
    got = stuck_alerts(b)
    check("отказ шлюза и «принять» старше суток: одна тревога — номер, сколько стоит, причина, чья очередь",
          r.returncode == 0 and b.req() is None and len(got) == 1 and f"{REPO}#{PR}" in got[0] and "30 ч" in got[0]
          and "1 из 2" in got[0] and "metis-pantheon" in got[0], (b.alerts(), b.outs[-1]))
    b.run(t=T0 + HOUR)
    check("второй обход в те же сутки тревогу не повторяет", len(stuck_alerts(b)) == 1, b.alerts())
    b.run(t=T0 + 25 * HOUR)
    check("через сутки тревога снова", len(stuck_alerts(b)) == 2, b.alerts())


def test_gate_failed_young():
    b = box(age=YOUNG, n=1)
    r = b.run()
    check("отказ шлюза и «принять» моложе суток: тишина", r.returncode == 0 and quiet(b), (b.alerts(), b.outs[-1]))


def test_ci_running():
    for age, n in ((YOUNG, 0), (OLD, 1)):
        b = box(age=age)
        b.view(SHA, checks=mc.ci("PENDING", "SUCCESS"))
        b.run()
        check(f"CI идёт, «принять» {age // HOUR} ч: заявки нет, тревог {n}",
              b.req() is None and len(stuck_alerts(b)) == n, (b.req(), b.alerts()))


def test_conflict():
    b = box(age=OLD)
    b.view(SHA, mergeable="CONFLICTING", merge_state="DIRTY")
    b.run()
    got = stuck_alerts(b)
    check("конфликт с base: заявки нет, тревога с причиной", b.req() is None and len(got) == 1 and "конфликт" in got[0],
          (b.req(), b.alerts()))


def test_hint():
    b = box(age=OLD)
    b.add("tests", sha=SHA2, who="")
    b.view(SHA2)
    listed(b, SHA2)   # «принять» — на прошлом head, код не сверен
    b.run()
    got = stuck_alerts(b)
    check("код прошлого head не сверен: в тревоге готовая команда",
          len(got) == 1 and f"pantheon merge request {PR} -R {REPO}" in got[0], b.alerts())
    b = box(age=OLD)
    b.view(SHA, checks=mc.ci("FAILURE", "SUCCESS"))
    b.run()
    got = stuck_alerts(b)
    check("CI красный: тревога без команды — повтор заявки не поможет",
          len(got) == 1 and "pantheon merge request" not in got[0], b.alerts())


def test_skipped():
    b = box(age=OLD)
    listed(b, draft=True)
    b.run()
    check("черновик: ни сверки, ни заявки, ни тревоги",
          quiet(b) and [c["argv"][:2] for c in b.calls("gh")] == [["pr", "list"]], b.calls("gh"))
    b = box(n=0)
    b.run()
    check("«принять» нет ни на одном PR: gh не зовётся", quiet(b) and not b.calls("gh"), b.calls("gh"))


def test_gh_failed():
    for name in ("gh-list.json", "gh-view.json"):
        b = box(age=OLD)
        os.remove(os.path.join(b.rec, name))
        r = b.run()
        check(f"сбой gh ({name}): проход жив, код 0, тишина, сбой назван в выводе",
              r.returncode == 0 and quiet(b) and "gh не ответил: 1" in r.stdout, (r.returncode, b.outs[-1]))


def test_journal_unreadable():
    b = box()
    os.makedirs(os.path.join(b.state, "logs", "merge.jsonl"))   # папка вместо файла: отказа владельца не видно
    r = b.run()
    check("журнал не читается: заявки нет, код 1, тревога о сбое",
          r.returncode == 1 and b.req() is None and "обход принятых PR" in b.alerts(), (r.returncode, b.outs[-1]))


def test_tick():
    def kick(b):
        code = "import sys; sys.path.insert(0, %r); import pantheon as p; p.merge_kick()" % mc.LIBDIR
        subprocess.run([mc.PY311, "-I", "-c", code], env=b.env(T0, {"PANTHEON_DRYRUN": "1"}), capture_output=True,
                       text=True, timeout=60)
        p = os.path.join(b.state, "dryrun.log")
        return open(p).read() if os.path.exists(p) else ""
    check("тик: заявок нет, но прошёл час — проход запускается", "merge-run" in kick(box()))
    check("тик: часа не прошло — не запускается", "merge-run" not in kick(box(last=T0 - HOUR + 1)))
    b = box()
    p = os.path.join(b.state, "merge-stuck.json")
    os.remove(p)
    log = kick(b)
    check("тик: метки нет — отсчёт с этой минуты", "merge-run" not in log and json.load(open(p)) == {"at": T0}, log)


if __name__ == "__main__":
    sys.path.append(os.path.join(os.path.dirname(os.path.dirname(mc.HERE)), "guard", "tests"))
    from _par import run_cases  # случаи параллельно, каждый в своём fork (metis-0544)
    run_cases([(k, v) for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)], RESULTS,
              lambda name, err: RESULTS.append([f"{name}: {err}", False]))
    bad = [n for n, ok in RESULTS if not ok]
    if bad:
        print("не прошли: " + "; ".join(bad))
    print(f"{len(RESULTS) - len(bad)} из {len(RESULTS)} прошли")
    sys.stdout.flush()
    os._exit(1 if bad or not RESULTS else 0)
