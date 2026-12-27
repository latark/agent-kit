#!/usr/bin/env python3
"""Принятые PR без заявки на слияние: lib/merge_stuck.py и его запуск тиком (merge_kick).

Раз в STUCK_EVERY проход обходит открытые PR с «принять» argus: шлюз пройден — ставит обычную заявку и ничего не
сливает; не пройден, а «принять» старше суток — одна тревога в сутки на head. Отказ владельца и cancel на этот head —
ни заявки, ни тревоги, новый head — снова в счёт; погасшая заявка — только тревога; снятая шлюзом — не раньше 6 ч.
Черновик, PR без «принять» и сбой gh — тишина, проход жив. metis-1533: слово «не сливай», отказ без заявки, снятие
посреди обхода, заявка роли посреди обхода (metis-1595), замок merge-run, один «принять» вне ядра, предел попыток, координатор направления, одно окно.
Поддельные gh, окно и HOME — из _merge_common.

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
# rec/probe — путь замка merge-run: на каждый pr list и pr view в rec/probe-out пишется, свободен ли он
PROBE = r'''
import fcntl, os, sys
_p = os.path.join(os.environ["FAKE_REC"], "probe")
if sys.argv[1:3] in (["pr", "list"], ["pr", "view"]) and os.path.exists(_p):
    with open(open(_p).read(), "a") as _fh, open(_p + "-out", "a") as _out:
        try:
            fcntl.flock(_fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
            _out.write(sys.argv[2] + " free\n")
        except BlockingIOError:
            _out.write(sys.argv[2] + " held\n")
'''
FAKE_GH = PROBE + mc.FAKE_GH.rsplit("sys.exit(2)", 1)[0] + r'''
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


def accepted(b, sha=SHA, age=YOUNG, n=2, t=T0, pr=PR, **extra):
    """Запись тестов и n «принять» разных argus на sha, записанных age секунд назад."""
    b.add("tests", sha=sha, who="", **extra)
    when = datetime.fromtimestamp(t - age).astimezone().strftime("%Y-%m-%dT%H:%M:%S%z")   # как пишет шлюз guard
    for i in range(n):
        b.add("accept", sha=sha, pr=pr, sid=f"s{pr}-{i}", aid=f"a{pr}-{i}", time=when, **extra)


def box(age=YOUNG, n=2, last=T0 - HOUR):
    """Открытый PR с зелёным CI и n «принять»; прошлый обход — в last (по умолчанию пора снова)."""
    b = mc.Box()
    mc.script(os.path.join(b.bin, "gh"), FAKE_GH)
    b.records = []
    accepted(b, age=age, n=n)
    listed(b)
    mark(b, last)
    return b


def many(prs, files=None):
    """Открытые принятые PR prs, у каждого свой head и ответы gh; files — {номер: файлы} (по умолчанию задевают ядро)."""
    b = box()
    b.records = []
    rows = []
    for pr in prs:
        b.view(head(pr), pr=pr, files=(files or {}).get(pr))
        accepted(b, sha=head(pr), pr=pr)
        rows.append({"number": pr, "headRefOid": head(pr), "isDraft": False, "baseRefName": "main",
                     "updatedAt": f"2026-10-01T00:00:{pr:02d}Z"})
    b.set("gh-list.json", json.dumps(rows))
    return b


def head(pr):
    return f"{pr:040x}"


def words(b, *said):
    """Записи журнала слов владельца: (время, текст) → путь файла."""
    d = os.path.join(b.state, "owner-log")
    os.makedirs(d, mode=0o700, exist_ok=True)
    p = os.path.join(d, "metis-pantheon.md")
    with open(p, "a", encoding="utf-8") as fh:
        fh.write("".join(entry(at, text) for at, text in said))
    return p


def entry(at, text):
    return f"\n## {datetime.fromtimestamp(at).strftime('%Y-%m-%d %H:%M:%S')}\n{text}\n"


def approve_line(b, at, sha, pr=PR):
    """Строка согласия владельца, как её пишет merge.approve → путь файла."""
    d = os.path.join(b.state, "owner-log")
    os.makedirs(d, mode=0o700, exist_ok=True)
    p = os.path.join(d, "merge-approve.log")
    with open(p, "a", encoding="utf-8") as fh:
        fh.write(f"{datetime.fromtimestamp(at).astimezone().isoformat(timespec='seconds')} merge-approve "
                 f"{REPO}#{pr} {sha}\n")
    return p


def stuck_alerts(b):
    return [ln for ln in b.alerts().splitlines() if "после «принять» argus" in ln]


def quiet(b):
    return b.req() is None and not stuck_alerts(b) and not b.merges()


def journal(b, event, at, sha=SHA, pr=PR):
    """Строка merge.jsonl о прошлой заявке."""
    d = os.path.join(b.state, "logs")
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "merge.jsonl"), "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"time": datetime.fromtimestamp(at).strftime("%Y-%m-%d %H:%M"), "repo": REPO, "pr": pr,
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


def test_owner_said_no():
    for age, n in ((YOUNG, 2), (OLD, 1)):
        b = box(age=age, n=n)
        words(b, (T0 - 50 * HOUR, f"не сливай #{PR}"))
        r = b.run()
        check(f"1533 п.1: «не сливай» двое суток назад, «принять» {n}: ни заявки, ни тревоги",
              r.returncode == 0 and quiet(b) and "сверено 0" in r.stdout, (b.alerts(), b.outs[-1]))
    for name, said, want in (
            ("«слей» позже «не сливай» — заявка", [(5, f"не сливай #{PR}"), (3, f"слей #{PR} {SHA[:7]}")], True),
            ("«не сливай» позже «слей» — нет", [(5, f"слей #{PR} {SHA[:7]}"), (3, f"не сливай #{PR}")], False),
            ("в одну секунду — нет", [(3, f"не сливай #{PR}"), (3, f"слей #{PR} {SHA[:7]}")], False),
            ("«не сливай» о другом PR — заявка", [(3, f"не сливай #{PR + 1}")], True)):
        b = box()
        words(b, *((T0 - h * HOUR, text) for h, text in said))
        b.run()
        check(f"1533 п.1: {name}", (b.req() is not None) is want, (b.req(), b.outs[-1]))


def test_owner_log_unreadable():
    for name in ("папка", "файл"):
        b = box()
        p = words(b, (T0 - HOUR, "привет"))
        src = os.path.dirname(p) if name == "папка" else p
        os.rename(src, src + "-away")
        os.symlink(src + "-away", src)
        r = b.run()
        check(f"1533 п.1: журнал слов владельца не читается ({name} — ссылка): заявки нет, код 1, тревога",
              r.returncode == 1 and b.req() is None and "обход принятых PR" in b.alerts(), (r.returncode, b.outs[-1]))


def test_cancel_without_request():
    b = box(age=OLD, n=1)
    r = b.cli(["merge", "cancel", str(PR), "-R", REPO])
    rec = (mc.jsonl(b) or [{}])[-1]
    check("1533 п.2: cancel без заявки пишет отказ на head", r.returncode == 0 and rec.get("event") == "cancelled"
          and rec.get("sha") == SHA and rec.get("pr") == PR and "записан" in r.stdout, (rec, r.stdout, r.stderr))
    b.run()
    check("1533 п.2: после отказа тревога о непройденном шлюзе молчит", quiet(b), (b.alerts(), b.outs[-1]))
    b = box(age=OLD, n=1)
    os.remove(os.path.join(b.rec, "gh-view.json"))
    r = b.cli(["merge", "cancel", str(PR), "-R", REPO])
    check("1533 п.2: gh не ответил — код 1, «отказ не записан», журнал пуст",
          r.returncode == 1 and "отказ не записан" in r.stderr and "cancelled" not in b.log(), (r.stderr, b.log()))
    b = box()
    b.view(SHA, state="MERGED")
    r = b.cli(["merge", "cancel", str(PR), "-R", REPO])
    check("1533 п.2: PR уже не открыт — отказа в журнале нет", r.returncode == 0 and "cancelled" not in b.log()
          and "не открыт" in r.stdout, (r.stdout, b.log()))
    r = b.cli(["merge", "cancel", str(PR), "-R", "latark/other"])
    check("1533 п.2: репозиторий не под обходом — «заявки нет», журнал пуст", r.returncode == 0
          and "cancelled" not in b.log() and "нет" in r.stdout, (r.stdout, b.log()))


def test_removed_during_pass():
    line = json.dumps({"time": datetime.fromtimestamp(T0).strftime("%Y-%m-%d %H:%M"), "repo": REPO, "pr": PR,
                       "sha": SHA, "event": "cancelled"}) + "\n"
    b = box()
    os.makedirs(os.path.join(b.state, "logs"), exist_ok=True)
    b.set("gh-view-side", os.path.join(b.state, "logs", "merge.jsonl") + "\n" + line)
    b.run()
    check("1533 п.3: заявку сняли посреди обхода — не возвращается", quiet(b) and "поставлено 0" in b.outs[-1],
          (b.req(), b.outs[-1]))
    b = box()
    b.set("gh-view-side", words(b, (T0 - HOUR, "привет")) + "\n" + entry(T0, f"не сливай #{PR}"))
    b.run()
    check("1533 п.3: «не сливай» посреди обхода — заявки нет", quiet(b), (b.req(), b.outs[-1]))
    b = box()
    os.makedirs(os.path.dirname(b.req_path()), mode=0o700, exist_ok=True)
    b.set("gh-view-side", b.req_path() + "\n" + json.dumps({"repo": REPO, "pr": PR, "sha": SHA, "by": "роль",
                                                            "created": T0 - 5}))
    b.run()
    check("1533 п.3: заявку посреди обхода поставила роль — остаётся её",
          (b.req() or {}).get("by") == "роль" and "request" not in b.log(), (b.req(), b.log()))


def test_removal_logged_under_lock():
    code = f"""
import sys; sys.path.insert(0, {mc.LIBDIR!r})
import pantheon as p
m = p.merge_mod()
m.log = lambda *a, **k: print("журнал", a[1], p.locked("merge-queue"))
req = dict(repo={REPO!r}, pr={PR}, sha={SHA!r}, by="x", created={T0})
m.write_req(req); m.cmd_cancel([{str(PR)!r}, "-R", {REPO!r}])
m.cmd_cancel([{str(PR)!r}, "-R", {REPO!r}])
m.write_req(req); m.drop(req, "gate", "x")
m.check_all = lambda *a, **k: ("fail", "x", None, None)
m.write_req(req); m.finger(req)
"""
    b = box()
    os.makedirs(os.path.dirname(b.req_path()), mode=0o700, exist_ok=True)
    r = subprocess.run([mc.PY311, "-I", "-c", code], env=b.env(T0), capture_output=True, text=True, timeout=60)
    got = [ln for ln in r.stdout.splitlines() if ln.startswith("журнал")]
    check("1533 п.3: снятие и запись о нём — под одним замком merge-queue (cancel с заявкой и без, снятие проходом "
          "и после пальца)", got == ["журнал cancelled True", "журнал cancelled True", "журнал gate True",
                                     "журнал gate-after True"], (r.stdout, r.stderr))


def test_merging_not_requested():
    """metis-1574: палец есть, gh pr merge идёт (заявки в очереди и итога в журнале нет) — обход её не ставит."""
    code = f"""
import sys; sys.path.insert(0, {mc.LIBDIR!r})
import pantheon as p
m = p.merge_mod()
m.check_all = lambda *a, **k: ("ok", "", None, [])
def gh_merge(req):
    print("поставлено", m.stuck_mod().stuck_request([({REPO!r}, {PR}, {SHA!r}, {{}}, {{}})]))
    return 1, "сбой"
m.gh_merge = gh_merge
req = dict(repo={REPO!r}, pr={PR}, sha={SHA!r}, by="x", created={T0})
m.write_req(req); print(m.finger(req))
"""
    b = box()
    os.makedirs(os.path.dirname(b.req_path()), mode=0o700, exist_ok=True)
    r = subprocess.run([mc.PY311, "-I", "-c", code], env=b.env(T0), capture_output=True, text=True, timeout=60)
    check("1574: обход посреди слияния после пальца заявку не возвращает",
          "поставлено 0" in r.stdout and b.req() is None and b.log() == ["merge-failed"], (r.stdout, r.stderr, b.log()))
    for name, ago, sha, want in (("моложе 6 ч", 6 * HOUR - 1, SHA, False), ("из будущего", -60, SHA, False),
                                 ("6 ч назад", 6 * HOUR, SHA, True), ("на другой head", 60, SHA2, True)):
        b = box()
        approve_line(b, T0 - ago, sha)
        b.run()
        check(f"1574: строка согласия {name} — заявка {'стоит' if want else 'не ставится'}",
              (b.req() is not None) is want, (b.req(), b.outs[-1]))
    b = box()
    p = approve_line(b, T0 - 10 * HOUR, SHA)
    with open(p, "a", encoding="utf-8") as fh:
        fh.write(f"вчера merge-approve {REPO}#{PR} {SHA}\nмусор\n")
    b.run()
    check("1574: битая строка согласия обход не роняет", b.req() is not None, b.outs[-1])
    b = box()
    p = approve_line(b, T0 - 10 * HOUR, SHA)
    os.rename(p, p + "-away")
    os.symlink(p + "-away", p)
    r = b.run()
    check("1574: журнал согласий — ссылка: заявки нет, код 1, тревога",
          r.returncode == 1 and b.req() is None and "обход принятых PR" in b.alerts(), (r.returncode, b.outs[-1]))


def test_network_without_lock():
    b = box()
    os.makedirs(os.path.join(b.state, "locks"), exist_ok=True)
    b.set("probe", os.path.join(b.state, "locks", "merge-run.lock"))
    b.run()
    p = os.path.join(b.rec, "probe-out")
    got = open(p).read().splitlines() if os.path.exists(p) else []
    check("1533 п.4: на запросах обхода к GitHub замок merge-run свободен",
          "list free" in got and "view free" in got and not [x for x in got if "held" in x], got)


def test_one_accept_outside_core():
    b = box(age=OLD, n=1)
    b.view(SHA, files=["README.md"])
    b.run()
    got = stuck_alerts(b)
    check("1533 п.5: вне ядра с одним «принять» — не «1 из 2», а «шлюзу хватает одного»",
          len(got) == 1 and "из 2" not in got[0] and "вне ядра" in got[0] and b.req() is None, b.alerts())
    b = box(age=OLD, n=0)
    b.add("accept", sid="s", aid="a", ran="модель: claude-sonnet-5, тесты", models=["claude-sonnet-5"],
          time=datetime.fromtimestamp(T0 - OLD).astimezone().strftime("%Y-%m-%dT%H:%M:%S%z"))
    b.view(SHA, files=["README.md"])
    b.run()
    got = stuck_alerts(b)
    check("1533 п.5: вне ядра «принять» не на Opus — тоже без «из 2»", len(got) == 1 and "из 2" not in got[0], b.alerts())


def test_tries_limit():
    b = box()
    for i, ev in enumerate(("merge-failed", "no-window")):
        journal(b, ev, T0 - (20 - i) * HOUR)
    b.run()
    check("1533 п.6: две неудачи — заявка ещё ставится", b.req() is not None, b.outs[-1])
    b = box()
    for i, ev in enumerate(("merge-failed", "no-window", "gate")):
        journal(b, ev, T0 - (20 - i) * HOUR)
    r = b.run()

    def limit():
        return [ln for ln in b.alerts().splitlines() if "больше не ставлю" in ln]
    check("1533 п.6: три неудачи на head — заявки нет, одна тревога с последней причиной",
          b.req() is None and len(limit()) == 1 and "последнее: gate" in limit()[0]
          and "попытки кончились: 1" in r.stdout, (b.alerts(), b.outs[-1]))
    b.run(t=T0 + 30 * HOUR)
    check("1533 п.6: через сутки — ни заявки, ни второй тревоги", b.req() is None and len(limit()) == 1, b.alerts())
    b = box()
    for i in range(3):
        journal(b, "gate", T0 - (20 - i) * HOUR, sha=SHA2)
    b.run()
    check("1533 п.6: неудачи прошлого head новому не в счёт", b.req() is not None, b.outs[-1])


def test_direction_coordinator():
    shop = "latark/shop"
    b = mc.Box(repos=[REPO, shop])
    mc.script(os.path.join(b.bin, "gh"), FAKE_GH)
    b.records = []
    accepted(b, age=OLD, n=1, repo=[shop])
    listed(b)
    mark(b, T0 - HOUR)
    b.run()
    got = stuck_alerts(b)
    check("1533 п.7: в тревоге — координатор направления репозитория, а не metis-pantheon",
          len(got) == 1 and shop in got[0] and "athena-shop" in got[0] and "metis-pantheon" not in got[0],
          (b.alerts(), b.outs[-1]))


def test_one_window():
    b = many((7, 8))
    b.run()
    q7, q8 = b.req(7) or {}, b.req(8) or {}
    check("1533 п.8: два готовых PR — одна пачка", q7.get("batch") == q8.get("batch") == [7, 8]
          and q7.get("created") == q8.get("created") and q8.get("sha") == head(8), (q7, q8, b.outs[-1]))
    b.run(t=T0 + 60)
    check("1533 п.8: пачка — одно окно на оба", len(b.windows()) == 1 and len(b.merges()) == 2, b.outs[-1])
    b = many(range(1, 8))
    b.run()
    check("1533 п.8: семь готовых — пачка из пяти, двое ждут",
          [pr for pr in range(1, 8) if b.req(pr)] == [1, 2, 3, 4, 5] and "ждут окна: 2" in b.outs[-1], b.outs[-1])
    b.run(t=T0 + HOUR, extra=mc.AWAY)
    check("1533 п.8: окно пачки ещё ждёт — новых заявок с окном нет", not b.req(6) and not b.req(7), b.outs[-1])


def test_one_window_mixed():
    b = many((7, 8, 9), {8: ["README.md"]})
    journal(b, "merge-failed", T0 - 7 * HOUR, sha=head(7), pr=7)
    b.run()
    check("1533 п.8: PR с неудачей на head — одиночно, вне ядра — своя заявка без окна, третий ждёт",
          "batch" not in (b.req(7) or {"batch": 0}) and "batch" not in (b.req(8) or {"batch": 0}) and b.req(9) is None
          and "ждут окна: 1" in b.outs[-1], (b.req(7), b.req(8), b.req(9), b.outs[-1]))


def test_one_window_old_heads():
    """Окно ждёт щелчка, а его PR уже готовы на новых head: другому готовому PR второго окна нет."""
    for name, old, other in (("пачка", (7, 8), 9), ("одиночная", (7,), 5)):
        b = many(sorted((*old, other)))
        if len(old) == 1:
            journal(b, "merge-failed", T0 - 7 * HOUR, sha=head(other), pr=other)   # other — первым и одиночно
        mc.request_batch(b, old)
        b.set("touchid-rc", 2)   # окно не показать: уведомление, заявка ждёт щелчка, и проход её head не сверяет
        b.run()
        for pr in old:
            b.view(head(pr + 10), pr=pr)
            accepted(b, sha=head(pr + 10), pr=pr)
        b.set("gh-list.json", json.dumps([
            {"number": pr, "headRefOid": head(pr + 10 if pr in old else pr), "isDraft": False, "baseRefName": "main",
             "updatedAt": f"2026-10-01T00:00:{pr:02d}Z"} for pr in (*old, other)]))
        b.run(t=T0 + HOUR, extra=mc.AWAY)
        check(f"1533 п.8: стоит {name} на прошлых head, её PR готовы на новых — второго окна нет",
              b.req(other) is None and all((b.req(pr) or {}).get("sha") == head(pr) for pr in old)
              and f"ждут окна: {len(old) + 1}" in b.outs[-1], (b.req(7), b.req(other), b.outs[-1]))


def test_one_window_role_during_pass():
    """metis-1595 п.1: роль подала заявку на нынешний head PR из группы посреди обхода — остальным второго окна нет."""
    for name, prs in (("пачка", (7, 8, 9)), ("пара", (7, 8))):
        b = many(prs)
        os.makedirs(os.path.dirname(b.req_path()), mode=0o700, exist_ok=True)
        b.set("gh-view-side", b.req_path(7) + "\n" + json.dumps({"repo": REPO, "pr": 7, "sha": head(7), "by": "роль",
                                                                 "created": T0 - 5}))
        b.run()
        check(f"1595 п.1: {name}, заявку на первый PR посреди обхода подала роль — второго окна нет",
              (b.req(7) or {}).get("by") == "роль" and not any(b.req(pr) for pr in prs[1:])
              and "поставлено 0" in b.outs[-1] and f"ждут окна: {len(prs)}" in b.outs[-1], (b.log(), b.outs[-1]))
    # заявка появилась уже после выбора группы: видит её только сверка внутри stuck_request
    code = f"""
import sys; sys.path.insert(0, {mc.LIBDIR!r})
import pantheon as p
m = p.merge_mod()
s = m.stuck_mod()
queue = m.queue
def seen():
    print("замок", p.locked("merge-queue"))
    return queue()
m.queue = seen
m.write_req(dict(repo={REPO!r}, pr=7, sha={head(7)!r}, by="роль", created={T0}))
rows = [({REPO!r}, n, "%040x" % n, {{}}, {{}}) for n in (7, 8)]
print("окно", s.stuck_request(rows, set()))
print("окно", s.stuck_request(rows, {{({REPO!r}, 7, {head(7)!r})}}))
"""
    b = box()
    os.makedirs(os.path.dirname(b.req_path()), mode=0o700, exist_ok=True)
    r = subprocess.run([mc.PY311, "-I", "-c", code], env=b.env(T0), capture_output=True, text=True, timeout=60)
    check("1595 п.1: окно сверяется под замком merge-queue; своя заявка вне ядра окном не считается",
          r.stdout.split() == ["замок", "True", "окно", "None", "замок", "True", "окно", "1"], (r.stdout, r.stderr))


def test_approved_does_not_hold():
    """metis-1595 п.2: проход упал между согласием и записью итога — PR с давней неудачей других не держит."""
    b = many((7, 8))
    journal(b, "merge-failed", T0 - 7 * HOUR, sha=head(7), pr=7)
    approve_line(b, T0 - HOUR, head(7), pr=7)
    b.run()
    check("1595 п.2: первый PR со свежим согласием без итога — заявка второму, первому нет",
          b.req(7) is None and (b.req(8) or {}).get("sha") == head(8) and "ждут окна" not in b.outs[-1],
          (b.req(7), b.req(8), b.outs[-1]))


def test_batch_one_created():
    code = f"""
import itertools, sys; sys.path.insert(0, {mc.LIBDIR!r})
import pantheon as p
m = p.merge_mod()
tick = itertools.count({T0})
p.now = lambda: float(next(tick))
print("поставлено", m.stuck_mod().stuck_request([({REPO!r}, n, "%040x" % n, {{}}, {{}}) for n in (7, 8)]))
"""
    b = box()
    os.makedirs(os.path.dirname(b.req_path()), mode=0o700, exist_ok=True)
    r = subprocess.run([mc.PY311, "-I", "-c", code], env=b.env(T0), capture_output=True, text=True, timeout=60)
    q7, q8 = b.req(7) or {}, b.req(8) or {}
    check("1533 п.8: секунда сменилась посреди постановки — created у заявок пачки общий",
          "поставлено 2" in r.stdout and q7.get("batch") == q8.get("batch") == [7, 8]
          and q7.get("created") == q8.get("created"), (q7, q8, r.stdout, r.stderr))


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
    print(f"{len(RESULTS) - len(bad)}/{len(RESULTS)} прошли")
    sys.stdout.flush()
    os._exit(1 if bad or not RESULTS else 0)
