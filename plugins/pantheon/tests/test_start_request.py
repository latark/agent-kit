#!/usr/bin/env python3
"""metis-0771: `pantheon start <направление>` без других слов в окне Пританея (PANTHEON_ROLE=hq) — заявка в
STATE/hq-rw/start-req, а не запуск; плановый проход (take_start_requests) превращает её в разовый запуск. Имя — только
из реестра (domains.json), не направление с coordinator = false; подложенный файл заявки — тревога без запуска.
Строки 15–18 модели угроз (README guard, «Модель угроз hq-projects»).
metis-1066: `pantheon resume <направление>` и `pantheon wake hestia --task <id>` в окне hq — строки resume/task в той же
заявке; проход исполняет их только при вашей записи в owner-log/zeus.md до заявки, иначе тревога без запуска.

Запуск: python3 -I plugins/pantheon/tests/test_start_request.py
"""
import contextlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _py311 import mkroot  # noqa: E402 — git init ниже (metis-1426)

_ROOT = os.path.realpath(mkroot("startreq-"))
tempfile.tempdir = _ROOT
LIB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lib")
os.environ.update({"HOME": os.path.join(_ROOT, "home"), "PANTHEON_HOME": os.path.join(_ROOT, "home", "ai", "pantheon"),
                   "PANTHEON_STATE": os.path.join(_ROOT, "state"), "PANTHEON_NO_NOTIFY": "1", "TMPDIR": _ROOT})
os.makedirs(os.environ["PANTHEON_HOME"])
os.makedirs(os.environ["PANTHEON_STATE"])
results = []


def check(name, ok, info=None):
    results.append(bool(ok))
    print(("ok  " if ok else "FAIL") + " " + name + ("" if ok or not info else "\n     " + str(info)[:600]))


def call(argv, fn=None):
    """P.start(argv), а с fn — fn(argv[-1]) (cancel_request по id)."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            rc = fn(argv[-1]) if fn else P.start(argv)
        except SystemExit as e:
            rc = e.code
    return rc, out.getvalue(), err.getvalue()


try:
    _spec = importlib.util.spec_from_file_location("pantheon_startreq_test", os.path.join(LIB, "pantheon.py"))
    P = importlib.util.module_from_spec(_spec)
    sys.modules["pantheon_startreq_test"] = P
    _spec.loader.exec_module(P)
    doms = {"hermes-siteb": ["~/projects/site-b"], "solo-led": ["~/projects/solo"]}
    P.write_json(P.path("domains.json"), {"domains": doms})
    with open(os.path.join(P.PANTHEON, "directions.toml"), "w") as fh:
        fh.write('[[direction]]\nname = "hermes-siteb"\nfolders = ["~/projects/site-b"]\n'
                 '[[direction]]\nname = "solo-led"\nfolders = ["~/projects/solo"]\ncoordinator = false\n')
    qdir = P.path(P.HQ_RW, "start-req")
    req = os.path.join(qdir, "hermes-siteb.req")
    os.environ["PANTHEON_ROLE"] = "hq"

    rc, out, err = call(["hermes-siteb"])
    check("принята: имя из реестра → 0, «заявка принята, окно поднимется на следующем проходе»",
          rc == 0 and "заявка принята, окно hermes-siteb поднимется на следующем проходе" in out, (rc, out, err))
    data = [json.loads(x) for x in open(req).read().splitlines()] if os.path.exists(req) else []
    check("принята: файл заявки — строка JSON {target, time, by: zeus}",
          len(data) == 1 and set(data[0]) == {"target", "time", "by"} and data[0]["target"] == "hermes-siteb"
          and data[0]["by"] == "zeus", data)

    for argv, why in ((["evil-dir"], "15 чужое имя"), (["../x"], "15 имя с путём"), (["solo-led"], "18 coordinator = false")):
        rc, out, err = call(argv)
        check(f"{why} → отказ, код 2, файла нет", rc == 2 and "заявка не принята" in err
              and not os.path.exists(os.path.join(qdir, argv[0] + ".req")), (rc, out, err))

    os.unlink(req)
    inbox = os.path.join(P.PANTHEON, "directions", "hermes-siteb", "inbox")
    rc, out, err = call(["hermes-siteb", "сделай всё сам"])
    got = sorted(os.listdir(inbox)) if os.path.isdir(inbox) else []
    body = open(os.path.join(inbox, got[0]), encoding="utf-8").read() if got else ""
    data = [json.loads(x) for x in open(req).read().splitlines()] if os.path.exists(req) else []
    check("16 (metis-1009) с поручением → файл во входящих направления и заявка без текста поручения, код 0",
          rc == 0 and len(got) == 1 and "сделай всё сам" in body and len(data) == 1
          and set(data[0]) == {"target", "time", "by"} and "заявка принята" in out, (rc, out, err, got, data))
    for f in got:
        os.unlink(os.path.join(inbox, f))
    os.unlink(req)
    for argv in (["hermes-siteb", "--restart"], ["hermes-siteb", "--restart", "сделай"], ["hermes-siteb", "--over-cap"]):
        rc, out, err = call(argv + ["--dry-run"])
        check(f"16 {' '.join(argv[1:])} → не заявка и не поручение: прежний путь (start_gate)",
              "заявка принята" not in out and "была бы принята" not in out and "легло бы" not in out
              and not os.path.exists(req) and not os.listdir(inbox), (rc, out, err))
    # metis-1013 (Д3): слово вида флага, которого start не знает, — отказ одной строкой; текст с «-» — поручение
    for argv in (["hermes-siteb", "--force", "сделай"], ["hermes-siteb", "сделай", "-v"]):
        for dry in ([], ["--dry-run"]):
            rc, out, err = call(argv + dry)
            check(f"16 (Д3) {' '.join(argv[1:] + dry)} → отказ код 2 «не флаг start», ни поручения, ни заявки",
                  rc == 2 and "не флаг start" in err and "в кавычках" in err.strip().splitlines()[-1]
                  and not os.path.exists(req) and not os.listdir(inbox), (rc, out, err))
    for text in ("- проверь сборку", "-1 баг в сборке", "-проверь сборку"):
        rc, out, err = call(["hermes-siteb", text])
        got = sorted(os.listdir(inbox))
        body = open(os.path.join(inbox, got[0]), encoding="utf-8").read() if got else ""
        data = [json.loads(x) for x in open(req).read().splitlines()] if os.path.exists(req) else []
        check(f"16 (Д3) поручение «{text}» → тем же путём: файл во входящих и заявка, код 0",
              rc == 0 and len(got) == 1 and text in body and len(data) == 1 and "заявка принята" in out,
              (rc, out, err, got, data))
        for f in got:
            os.unlink(os.path.join(inbox, f))
        if os.path.exists(req):
            os.unlink(req)

    # metis-1013 (Д4, m6): файл поручения создаётся только новым (O_EXCL) и не по ссылке (O_NOFOLLOW): имя
    # предсказуемо при подменённых часах и os.urandom — на его месте уже лежит файл или ссылка
    real_urandom = os.urandom
    os.environ["PANTHEON_NOW"] = "1794000000"
    fixed = datetime.fromtimestamp(1794000000).strftime("%Y-%m-%d-%H%M%S") + "-start-000000.md"
    victim = os.path.join(_ROOT, "victim.txt")
    try:
        os.urandom = lambda n: b"\0" * n
        with open(os.path.join(inbox, fixed), "w") as fh:
            fh.write("старое поручение\n")
        rc, out, err = call(["hermes-siteb", "новое"])
        check("16 (m6) на месте имени уже есть файл → код 1, старый файл цел, заявки нет",
              rc == 1 and open(os.path.join(inbox, fixed)).read() == "старое поручение\n" and not os.path.exists(req),
              (rc, out, err))
        os.unlink(os.path.join(inbox, fixed))
        os.symlink(victim, os.path.join(inbox, fixed))
        rc, out, err = call(["hermes-siteb", "новое"])
        check("16 (m6) на месте имени ссылка → код 1, по ссылке ничего не создано, заявки нет",
              rc == 1 and not os.path.exists(victim) and not os.path.exists(req), (rc, out, err))
        os.unlink(os.path.join(inbox, fixed))
    finally:
        os.urandom = real_urandom
        os.environ.pop("PANTHEON_NOW", None)

    def start_files():
        """Файлы поручений (…-start-….md) где угодно во временном корне теста."""
        return sorted(os.path.join(d, f) for d, _, fs in os.walk(_ROOT) for f in fs if "-start-" in f and f.endswith(".md"))

    for name, why in (("../../../escape", "имя с ../"), ("evil-dir", "имя не из реестра"),
                      ("solo-led", "coordinator = false (hq_led)")):
        rc, out, err = call([name, "сделай"])
        check(f"16 поручение на {why} → отказ, код 2, файла поручения нигде нет",
              rc == 2 and "заявка не принята" in err and not start_files(), (rc, out, err, start_files()))
    shutil.rmtree(inbox)
    away = os.path.join(_ROOT, "away")
    os.makedirs(away)
    os.symlink(away, inbox)
    rc, out, err = call(["hermes-siteb", "сделай"])
    check("16 inbox — символьная ссылка → код 1, по ссылке ничего не записано, заявки нет",
          rc == 1 and not os.listdir(away) and not os.path.exists(req), (rc, out, err, os.listdir(away)))
    os.unlink(inbox)
    os.makedirs(inbox)
    rc, out, err = call(["hermes-siteb", "x" * (getattr(P, "START_ORDER_MAX", 100_000) + 1)])
    check("16 поручение длиннее START_ORDER_MAX → отказ, ни файла, ни заявки",
          rc != 0 and not os.listdir(inbox) and not os.path.exists(req), (rc, out, err))
    rc, out, err = call(["hermes-siteb", "--at", "23:59"])
    check("16 с флагом --at → не заявка (отказ без слова), файла нет", rc != 0 and not os.path.exists(req), (rc, out, err))
    os.environ.pop("PANTHEON_ROLE")
    rc, out, err = call(["evil-dir", "--dry-run"])
    check("вне окна hq заявки нет: прежний запуск", "заявка" not in out + err, (rc, out, err))
    os.environ["PANTHEON_ROLE"] = "hq"

    # проход: корректная заявка → разовый запуск; подложенные — тревога, без запуска; файлы сняты
    call(["hermes-siteb"])
    with open(os.path.join(qdir, "solo-led.req"), "w") as fh:  # имя, у которого нет координатора
        fh.write(json.dumps({"target": "solo-led", "time": "x", "by": "zeus"}) + "\n")
    with open(os.path.join(qdir, "ghost.req"), "w") as fh:  # имени нет в реестре
        fh.write(json.dumps({"target": "ghost", "time": "x", "by": "zeus"}) + "\n")
    os.makedirs(os.path.join(_ROOT, "elsewhere"))
    with open(os.path.join(_ROOT, "elsewhere", "x"), "w") as fh:
        fh.write(json.dumps({"target": "hermes-siteb", "time": "x", "by": "zeus"}) + "\n")
    t = P.now()
    got = dict(P.take_start_requests(doms, t))
    items = P.night_mod().oneshot_items()
    check("проход: заявка → разовый запуск by=zeus-request с поручением про STATUS.md и inbox",
          isinstance(got.get("hermes-siteb"), str) and got["hermes-siteb"].startswith("at-")
          and any(x["target"] == "hermes-siteb" and x["by"] == "zeus-request" and "inbox/" in x["text"] for x in items),
          (got, items))
    check("17/18 проход: заявки на solo-led и ghost отклонены, разовых запусков у них нет",
          "координатора" in got.get("solo-led", "") + P.hq_led_why("solo-led") and "реестре" in got.get("ghost", "")
          and not any(x["target"] in ("solo-led", "ghost") for x in items), got)
    check("проход: файлы заявок сняты", not [f for f in os.listdir(qdir) if f.endswith(".req")], os.listdir(qdir))

    with open(req, "w") as fh:  # лишний ключ — поручение в обход
        fh.write(json.dumps({"target": "hermes-siteb", "time": "x", "by": "zeus", "text": "сделай чужое"}) + "\n")
    with open(os.path.join(qdir, "x.req"), "w") as fh:  # имя в строке не как у файла
        fh.write(json.dumps({"target": "hermes-siteb", "time": "x", "by": "zeus"}) + "\n")
    n0 = len(P.night_mod().oneshot_items())
    got = dict(P.take_start_requests(doms, t + 120))
    check("17 подложенная заявка: лишний ключ — отказ", "не по образцу" in got.get("hermes-siteb", ""), got)
    check("17 подложенная заявка: имя не из реестра или не как у файла — отказ", "x" in got and not got["x"].startswith("at-"), got)
    with open(req, "w") as fh:  # metis-0795 Д5: имя файла годится, target — другой: ловит только сверка с именем файла
        fh.write(json.dumps({"target": "solo-led", "time": "x", "by": "zeus"}) + "\n")
    got = dict(P.take_start_requests(doms, t + 180))
    check("17 подложенная заявка: hermes-siteb.req с target solo-led — отказ",
          "не по образцу" in got.get("hermes-siteb", "") and "solo-led" not in got, got)
    os.symlink(os.path.join(_ROOT, "elsewhere", "x"), req)
    got = dict(P.take_start_requests(doms, t + 240))
    check("17 заявка-ссылка — отказ (O_NOFOLLOW), ссылка снята",
          "не открыть" in got.get("hermes-siteb", "") and not os.path.lexists(req), got)
    check("17 подложенные заявки разовых запусков не добавили", len(P.night_mod().oneshot_items()) == n0)

    # metis-1009: --at-cancel из окна hq — строка cancel в заявке; проход гасит разовый запуск и окно не поднимает
    oid = P.night_mod().oneshot_add("hermes-siteb", t + 5 * 3600, "позже", "zeus", t=t)
    rc, out, err = call(["--at-cancel", oid], P.cancel_request)  # её зовёт start_at, когда oneshot.json закрыт
    data = [json.loads(x) for x in open(req).read().splitlines()] if os.path.exists(req) else []
    check("cancel: в окне hq без записи oneshot.json → заявка {target, time, by, cancel}, код 0",
          rc == 0 and len(data) == 1 and data[0].get("cancel") == oid, (rc, out, err, data))
    n0 = len(P.night_mod().oneshot_items())
    got = P.take_start_requests(doms, t + 360)
    items = {x["id"]: x for x in P.night_mod().oneshot_items()}
    check("cancel: проход отменил разовый запуск и не добавил новых (одна отмена — без подъёма окна)",
          items[oid].get("done_at") and len(items) == n0 and got == [("hermes-siteb", f"cancel {oid}: отменён")],
          (got, items[oid]))
    rc, out, err = call(["--at-cancel", oid], P.cancel_request)
    check("cancel: отмена уже погашенного id → код 1, заявки нет", rc == 1 and "погашен" in err
          and not os.path.exists(req), (rc, out, err))
    oid2 = P.night_mod().oneshot_add("solo-led", t + 6 * 3600, "чужое", "zeus", t=t)
    with open(req, "w") as fh:  # отмена разового запуска другого направления под заявкой hermes-siteb
        fh.write(json.dumps({"target": "hermes-siteb", "time": "x", "by": "zeus", "cancel": oid2}) + "\n")
    got = dict(P.take_start_requests(doms, t + 480))
    items = {x["id"]: x for x in P.night_mod().oneshot_items()}
    check("cancel: id чужого направления — отказ «не по образцу», разовый запуск цел",
          "не по образцу" in got.get("hermes-siteb", "") and not items[oid2].get("done_at"), (got, items[oid2]))
    rc, out, err = call(["--at-cancel", "at-20991231-2359-hermes-siteb"], P.cancel_request)
    check("cancel: несуществующий id → код 1, заявки нет", rc == 1 and not os.path.exists(req), (rc, out, err))

    # metis-1013 (Д2): заявка на отмену подана, а запуск успел пройти до прохода — итог запуска не переписывается
    oid3 = P.night_mod().oneshot_add("hermes-siteb", t + 7 * 3600, "успеет", "zeus", t=t)
    rc, out, err = call(["--at-cancel", oid3], P.cancel_request)
    check("cancel (Д2): заявка на отмену непогашенного → код 0", rc == 0 and os.path.exists(req), (rc, out, err))
    P.night_mod().oneshot_update(oid3, t + 600, done_at=t + 600, result="запускается")  # так гасит watch.oneshots
    P.night_mod().oneshot_update(oid3, t + 600, result="запущен")
    got = P.take_start_requests(doms, t + 720)
    it3 = {x["id"]: x for x in P.night_mod().oneshot_items()}[oid3]
    check("cancel (Д2): запуск прошёл между заявкой и проходом → result «запущен» и done_at те же, отмены нет",
          it3.get("result") == "запущен" and it3.get("done_at") == t + 600
          and got == [("hermes-siteb", f"cancel {oid3}: нет")], (got, it3))

    # metis-1013 (Д4, m14): id с именем не по образцу SESSION_NAME, даже если такая запись есть в oneshot.json, —
    # код 2, заявка не пишется (имя файла заявки — из id)
    bad_id = "at-20991231-2359-Bad_Name"
    data = P.read_json(P.night_mod().oneshot_path(), {})
    data["items"].append({"id": bad_id, "target": "Bad_Name", "at": t + 8 * 3600, "expires": t + 9 * 3600, "text": "x",
                          "by": "zeus", "created": "x", "done_at": None, "result": None, "wait": None})
    P.write_json(P.night_mod().oneshot_path(), data)
    rc, out, err = call(["--at-cancel", bad_id], P.cancel_request)
    check("cancel (m14): имя в id не по образцу → код 2 «не ручной разовый запуск», файлов заявок нет",
          rc == 2 and "не ручной разовый запуск" in err and not os.listdir(qdir), (rc, out, err, os.listdir(qdir)))

    # metis-1066: `pantheon resume <направление>` и `pantheon wake hestia --task <id>` из окна Пританея — заявка;
    # плановый проход сверяет ваше слово в owner-log/zeus.md, снимает метку и поднимает окно
    import time as _time
    W = P.watch_mod()
    alerts = os.path.join(P.PANTHEON, "alerts.md")
    stopped = P.path("stopped", "hermes-siteb")

    def word(ago):
        """Ваша запись в owner-log/zeus.md ago секунд назад (её пишет хук; здесь — тест)."""
        os.makedirs(P.path("owner-log"), exist_ok=True)
        with open(P.path("owner-log", "zeus.md"), "w", encoding="utf-8") as fh:
            fh.write(f"## {_time.strftime('%Y-%m-%d %H:%M:%S', _time.localtime(P.now() - ago))}\n\nверни\n")

    def run(fn, *a):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = fn(*a)
        return rc, out.getvalue(), err.getvalue()

    def alerts_text():
        return open(alerts, encoding="utf-8").read() if os.path.exists(alerts) else ""

    def mark():
        os.makedirs(P.path("stopped"), exist_ok=True)
        with open(stopped, "w") as fh:
            fh.write("2026-11-12 16:00 владелец\n")

    def req_line(**kw):
        with open(req, "w") as fh:
            fh.write(json.dumps({"target": "hermes-siteb", "time": P.stamp(P.now()), "by": "zeus", **kw}) + "\n")

    def oneshots_of(name):
        return [x for x in P.night_mod().oneshot_items() if x["target"] == name and x["by"] == "zeus-request"
                and not x.get("done_at")]

    for x in P.night_mod().oneshot_items():
        P.night_mod().oneshot_cancel(x["id"], P.now(), "тест")
    mark()
    with contextlib.suppress(FileNotFoundError):
        os.unlink(P.path("owner-log", "zeus.md"))
    a0 = len(alerts_text())
    rc, out, err = run(W.resume, ["hermes-siteb"], "zeus")
    check("1066 окно hq без вашего слова: resume → код 1, тревога, заявки нет, метка на месте",
          rc == 1 and "отклонён" in alerts_text()[a0:] and not os.path.exists(req) and os.path.exists(stopped),
          (rc, out, err))

    word(60)
    os.chmod(P.path("stopped"), 0o555)  # песочница окна hq: STATE/stopped закрыт (без песочницы метку снимает сам resume)
    try:
        rc, out, err = run(W.resume, ["hermes-siteb"], "zeus")
    finally:
        os.chmod(P.path("stopped"), 0o755)
    data = [json.loads(x) for x in open(req).read().splitlines()] if os.path.exists(req) else []
    check("1066 окно hq со словом, STATE/stopped закрыт: resume → код 0, заявка {target, time, by, resume: true}",
          rc == 0 and "заявка принята" in out and len(data) == 1 and data[0].get("resume") is True
          and set(data[0]) == {"target", "time", "by", "resume"} and os.path.exists(stopped), (rc, out, err, data))
    a0 = len(alerts_text())
    got = dict(P.take_start_requests(doms, P.now()))
    check("1066 проход: заявка вернуть → метка снята, разовый запуск zeus-request, сброс самозапуска",
          not os.path.exists(stopped) and str(got.get("hermes-siteb", "")).startswith("at-")
          and len(oneshots_of("hermes-siteb")) == 1 and "метка «остановлено вами» снята" in alerts_text()[a0:]
          and os.path.exists(P.path(P.HQ_RW, "autostart-reset", "hermes-siteb")), (got, alerts_text()[a0:]))

    for x in P.night_mod().oneshot_items():
        P.night_mod().oneshot_cancel(x["id"], P.now(), "тест")
    for kw, ago, why in (({"resume": True}, 3 * 3600, "слово старше 15 мин до заявки"),
                         ({"resume": True, "time": P.stamp(P.now() - 3600)}, 3600 + 60, "заявка старше REQ_FRESH"),
                         ({"resume": True, "time": P.stamp(P.now() - 25 * 60)}, 26 * 60,
                          "старое время заявки и слово старше 15 мин от прохода"),
                         ({"resume": True, "time": P.stamp(P.now() - 10 * 60)}, 20 * 60,
                          "слово за 15 мин до времени заявки, но старше 15 мин от прохода (время пишет окно)"),
                         ({"resume": True, "time": P.stamp(P.now() - 20 * 60)}, 60, "свежее слово, заявка старше 15 мин"),
                         ({"resume": True, "time": "x"}, 60, "время не по образцу"),
                         ({"resume": 1}, 60, "resume не true"),
                         ({"resume": True, "cancel": "at-20991231-2359-hermes-siteb"}, 60, "resume вместе с cancel")):
        mark()
        word(ago)
        req_line(**kw)
        a0 = len(alerts_text())
        got = dict(P.take_start_requests(doms, P.now()))
        check(f"1066 проход: {why} → отклонена с тревогой, метка на месте, окно не поднято",
              "отклонена" in alerts_text()[a0:] and not str(got.get("hermes-siteb", "at-")).startswith("at-")
              and os.path.exists(stopped) and not oneshots_of("hermes-siteb"), (got, alerts_text()[a0:]))
    word(60)
    with open(req, "w") as fh:  # обычная заявка рядом с «вернуть» без слова — вся заявка отклонена
        fh.write(json.dumps({"target": "hermes-siteb", "time": "x", "by": "zeus"}) + "\n")
    got = dict(P.take_start_requests(doms, P.now()))
    check("1066 проход: обычная заявка без resume слова не требует (как раньше), метку не снимает",
          str(got.get("hermes-siteb", "")).startswith("at-") and os.path.exists(stopped), got)

    check("1066 resume_request: имя, которое ведёт Пританей, — прежний путь (None)", P.resume_request("solo-led") is None)
    if os.geteuid() != 0:
        os.makedirs(P.path("stopped"), exist_ok=True)
        with open(P.path("stopped", "solo-led"), "w") as fh:
            fh.write("x\n")
        os.chmod(P.path("stopped"), 0o555)
        try:
            rc, out, err = run(W.resume, ["solo-led"], "zeus")
        finally:
            os.chmod(P.path("stopped"), 0o755)
        check("1066 окно hq, имя не из реестра, STATE/stopped закрыт → код 1 и причина строкой, без трассировки",
              rc == 1 and "песочница окна закрывает STATE/stopped" in err, (rc, out, err))

    # Гестия: окно hq, которому STATE/settings/run закрыт, — заявка hestia.req
    tdir = os.path.join(P.PANTHEON, "directions", "metis-pantheon", "tasks")
    os.makedirs(tdir, exist_ok=True)
    with open(os.path.join(tdir, "metis-0001.md"), "w", encoding="utf-8") as fh:
        fh.write("---\ntype: task\nid: metis-0001\ntitle: \"Поставить выпуск\"\nstatus: todo\nproject: Пантеон\n"
                 "direction: metis-pantheon\nowner: hestia\ncreated: 2026-11-12\nupdated: 2026-11-12T16:00:00\n"
                 "schema_version: 1\n---\n\n# Поставить выпуск\n")
    os.makedirs(P.path("settings", "run"), exist_ok=True)
    with open(P.path("settings", "hestia.json"), "w") as fh:
        fh.write("{}")
    os.makedirs(os.path.join(P.HOME, "Library", "Caches", "pantheon-sandbox", "hestia"), exist_ok=True)
    os.makedirs(P.AGENTS, exist_ok=True)
    with open(os.path.join(P.AGENTS, "hestia.md"), "w") as fh:
        fh.write("---\nname: hestia\n---\n")
    hreq = os.path.join(qdir, "hestia.req")
    if os.geteuid() != 0:
        os.chmod(P.path("settings", "run"), 0o555)
        try:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(P.path("owner-log", "zeus.md"))
            a0 = len(alerts_text())
            rc, out, err = run(P.wake_hestia, ["hestia", "--task", "metis-0001"])
            check("1066 wake hestia в окне hq без вашего слова → код 2, тревога, заявки нет",
                  rc == 2 and "отклонён" in alerts_text()[a0:] and not os.path.exists(hreq), (rc, out, err))
            real_alert = P.alert

            def closed_alert(*_a, **_k):  # песочница окна hq: alerts.md не пишется
                raise PermissionError(1, "Operation not permitted", "alerts.md")
            P.alert = closed_alert
            try:
                rc, out, err = run(P.wake_hestia, ["hestia", "--task", "metis-0001"])
            finally:
                P.alert = real_alert
            check("1466 alerts.md закрыт песочницей → тот же отказ «без вашего слова», а не сбой записи",
                  rc == 2 and "без вашего слова" in err and not os.path.exists(hreq), (rc, out, err))
            word(60)
            rc, out, err = run(P.wake_hestia, ["hestia", "--task", "metis-0001"])
            data = [json.loads(x) for x in open(hreq).read().splitlines()] if os.path.exists(hreq) else []
            check("1066 wake hestia в окне hq со словом → код 0, заявка {target: hestia, time, by, task}",
                  rc == 0 and len(data) == 1 and data[0] == {"target": "hestia", "time": data[0]["time"], "by": "zeus",
                                                             "task": "metis-0001"}, (rc, out, err, data))
        finally:
            os.chmod(P.path("settings", "run"), 0o755)
        calls = []
        G = P.take_start_requests.__globals__
        real = G["_hestia_by_request"]
        G["_hestia_by_request"] = lambda tid: calls.append(tid) or "поднята"
        try:
            got = dict(P.take_start_requests(doms, P.now()))
            check("1066 проход: заявка Гестии → pantheon wake hestia --task metis-0001 (один вызов), файл снят",
                  calls == ["metis-0001"] and got.get("hestia") == "поднята" and not os.path.exists(hreq), (calls, got))
            for line, ago, why in (({"task": "metis-0001", "cancel": "x"}, 60, "лишний ключ"),
                                   ({"task": "../etc"}, 60, "id задачи не по образцу"),
                                   ({}, 60, "без task"),
                                   ({"task": "metis-0001"}, 3 * 3600, "без вашего слова")):
                word(ago)
                with open(hreq, "w") as fh:
                    fh.write(json.dumps({"target": "hestia", "time": P.stamp(P.now()), "by": "zeus", **line}) + "\n")
                del calls[:]
                a0 = len(alerts_text())
                got = dict(P.take_start_requests(doms, P.now()))
                check(f"1066 проход: заявка Гестии, {why} → отклонена с тревогой, Гестия не поднята",
                      not calls and "отклонена" in alerts_text()[a0:] and got.get("hestia") != "поднята", (calls, got))
        finally:
            G["_hestia_by_request"] = real

        class FakeSub:  # subprocess модуля sessions: argv и окружение дочернего pantheon без запуска
            TimeoutExpired = subprocess.TimeoutExpired
            seen = []
            rc = 0

            @classmethod
            def run(cls, argv, **kw):
                cls.seen.append((argv, kw.get("env") or {}))
                return subprocess.CompletedProcess(argv, cls.rc, "", "" if cls.rc == 0 else "строка\nотказ — причина\n")

        real_sub = G["subprocess"]
        G["subprocess"] = FakeSub
        try:
            res = G["_hestia_by_request"]("metis-0001")
            FakeSub.rc = 2
            res2 = G["_hestia_by_request"]("metis-0001")
            a0 = len(alerts_text())
            G["_hestia_by_request"]("metis-0001", "заявка окна metis-pantheon")
            wa = alerts_text()[a0:]
        finally:
            G["subprocess"] = real_sub
        check("1409 _hestia_by_request по заявке окна: тревога «заявка окна <имя>: Гестия …», не «заявка Зевса»",
              "заявка окна metis-pantheon: Гестия по задаче metis-0001" in wa and "заявка Зевса" not in wa, wa)
        argv, env = FakeSub.seen[0] if FakeSub.seen else ([], {})
        check("1066 _hestia_by_request: pantheon wake hestia --task <id> --from zeus, без роли окна; итог строкой",
              argv[1:] == ["wake", "hestia", "--task", "metis-0001", "--from", "zeus"] and argv[0].endswith("/bin/pantheon")
              and "PANTHEON_ROLE" not in env and res == "поднята" and res2 == "не вышло, код 2: отказ — причина",
              (FakeSub.seen, res, res2))
    os.environ["PANTHEON_ROLE"] = "domain-coordinator"
    rc, out, err = run(P.wake_hestia, ["hestia", "--task", "metis-0001", "--from", "zeus"])
    check("1066 wake hestia --from zeus в окне не hq → код 2", rc == 2 and "--from zeus" in err, (rc, out, err))

    # metis-1409: окно направления (metis-pantheon) не пишет STATE/hq-rw/locks — заявка в кэш окна, а не отказ замка
    if os.geteuid() != 0:
        wcache = os.path.join(P.HOME, "Library", "Caches", "pantheon-sandbox", "metis-pantheon")
        os.makedirs(os.path.join(wcache, "tmp"), exist_ok=True)
        wreq_h = os.path.join(wcache, "start-req", "hestia.req")
        locks = P.path(P.HQ_RW, "locks")
        os.makedirs(locks, exist_ok=True)
        with contextlib.suppress(FileNotFoundError):
            os.unlink(os.path.join(locks, "start-hestia.lock"))
        os.environ["PANTHEON_TMP"] = os.path.join(wcache, "tmp")
        os.chmod(locks, 0o555)
        try:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(P.path("owner-log", "zeus.md"))
            rc, out, err = run(P.wake_hestia, ["hestia", "--task", "metis-0001"])
            check("1409 wake hestia из окна направления без вашего слова → код 2, заявки нет",
                  rc == 2 and not os.path.exists(wreq_h), (rc, out, err))
            word(3 * 3600)  # слово старое, но журнал окну закрыт (denyRead песочницы) — проверку делает проход
            os.chmod(P.path("owner-log", "zeus.md"), 0o000)
            try:
                rc, out, err = run(P.wake_hestia, ["hestia", "--task", "metis-0001"])
            finally:
                os.chmod(P.path("owner-log", "zeus.md"), 0o644)
            data = [json.loads(x) for x in open(wreq_h).read().splitlines()] if os.path.exists(wreq_h) else []
            check("1409 (Б) owner-log/zeus.md окну не читается → заявка ложится без проверки слова, код 0",
                  rc == 0 and "заявка принята" in out and len(data) == 1 and data[0]["by"] == "metis-pantheon",
                  (rc, out, err, data))
            with contextlib.suppress(FileNotFoundError):
                os.unlink(wreq_h)
            word(60)
            rc, out, err = run(P.wake_hestia, ["hestia", "--task", "metis-0001"])
            data = [json.loads(x) for x in open(wreq_h).read().splitlines()] if os.path.exists(wreq_h) else []
            check("1409 wake hestia из окна направления, замок закрыт → код 0, заявка в кэше окна, by — имя окна",
                  rc == 0 and "заявка принята" in out and "PermissionError" not in err and len(data) == 1
                  and data[0] == {"target": "hestia", "time": data[0]["time"], "by": "metis-pantheon",
                                  "task": "metis-0001"}, (rc, out, err, data))
        finally:
            os.chmod(locks, 0o755)
            os.environ.pop("PANTHEON_TMP")
        calls = []
        G = P.take_start_requests.__globals__
        real = G["_hestia_by_request"]
        whos = []
        G["_hestia_by_request"] = lambda tid, who="заявка Зевса": calls.append(tid) or whos.append(who) or "поднята"
        try:
            got = dict(P.take_start_requests(doms, P.now()))
            check("1409 проход: заявка Гестии из кэша окна → один вызов, файл снят, тревога «заявка окна <имя>»",
                  calls == ["metis-0001"] and got.get("hestia") == "поднята" and not os.path.exists(wreq_h)
                  and whos == ["заявка окна metis-pantheon"], (calls, got, whos))
            for by, ago, why in (("zeus", 60, "by не имя окна"), ("metis-pantheon", 3 * 3600, "без вашего слова")):
                word(ago)
                with open(wreq_h, "w") as fh:
                    fh.write(json.dumps({"target": "hestia", "time": P.stamp(P.now()), "by": by,
                                         "task": "metis-0001"}) + "\n")
                del calls[:]
                a0 = len(alerts_text())
                got = dict(P.take_start_requests(doms, P.now()))
                check(f"1409 проход: заявка Гестии из кэша окна, {why} → отклонена с тревогой, файл снят",
                      not calls and "отклонена" in alerts_text()[a0:] and not os.path.exists(wreq_h), (calls, got))
            # metis-1422: окно направления даёт Гестии только задачи metis-pantheon — по полю и по папке
            adir = os.path.join(P.PANTHEON, "directions", "athena-x", "tasks")
            os.makedirs(adir, exist_ok=True)
            for tid, dname in (("athe-0001", "athena-x"), ("metis-0002", "metis-pantheon")):
                with open(os.path.join(adir, tid + ".md"), "w", encoding="utf-8") as fh:
                    fh.write(f"---\ntype: task\nid: {tid}\ntitle: \"Своя карточка окна\"\nstatus: todo\nproject: X\n"
                             f"direction: {dname}\nowner: hestia\ncreated: 2026-11-12\nupdated: 2026-11-12T16:00:00\n"
                             "schema_version: 1\n---\n\n# Своя карточка окна\n")
            for tid, why in (("athe-0001", "задача чужого направления"), ("metis-0002", "direction metis-pantheon, "
                                                                          "а карточка в чужой папке tasks/")):
                word(60)
                with open(wreq_h, "w") as fh:
                    fh.write(json.dumps({"target": "hestia", "time": P.stamp(P.now()), "by": "metis-pantheon",
                                         "task": tid}) + "\n")
                del calls[:]
                a0 = len(alerts_text())
                got = dict(P.take_start_requests(doms, P.now()))
                check(f"1422 проход: заявка Гестии из кэша окна, {why} → отклонена с тревогой, Гестия не зовётся",
                      not calls and "не из metis-pantheon (" in alerts_text()[a0:] and not os.path.exists(wreq_h),
                      (calls, got, alerts_text()[a0:]))
            word(60)
            with open(wreq_h, "w") as fh:
                fh.write(json.dumps({"target": "hestia", "time": P.stamp(P.now()), "by": "metis-pantheon",
                                     "task": "metis-0001"}) + "\n")
            del calls[:]
            got = dict(P.take_start_requests(doms, P.now()))
            check("1422 проход: заявка Гестии из кэша окна на задачу metis-pantheon — поднимается, как прежде",
                  calls == ["metis-0001"], (calls, got))
            # metis-1427: имя, с которым не бывает задач (окно Зевса hq), в списке мертво
            check("1427 HESTIA_WINDOW_DIRECTIONS: у каждого имени бывают задачи — ни одно не служебное (hq, workshop, hestia)",
                  G["HESTIA_WINDOW_DIRECTIONS"] and not set(G["HESTIA_WINDOW_DIRECTIONS"]) & set(P.RESERVED_DIRECTIONS),
                  G["HESTIA_WINDOW_DIRECTIONS"])
        finally:
            G["_hestia_by_request"] = real

    # metis-1409: заявка окна на плагины проекта → project-tools install --dir вне окна (без роли), файл снят
    M = P.mcp_report_mod()
    pdir = os.path.join(P.HOME, "Library", "Caches", "pantheon-sandbox", "metis-pantheon", "project-tools")
    os.makedirs(pdir, exist_ok=True)
    proj = os.path.realpath(os.path.join(_ROOT, "proj-ext"))
    os.makedirs(proj, exist_ok=True)
    fake = os.path.join(_ROOT, "fake-project-tools")
    with open(fake, "w") as fh:
        fh.write('#!/bin/sh\necho "$PANTHEON_ROLE|$*" >> "' + fake + '.log"\necho "  + плагин установлен"\n')
    os.chmod(fake, 0o755)
    real_ptc = P.project_tools_cmd
    P.project_tools_cmd = lambda: fake
    # metis-1421: dir — только папки направления окна (domains.json) и их .claude/worktrees/<имя>
    P.write_json(P.path("domains.json"), {"domains": {**doms, "metis-pantheon": [proj]}})
    try:
        with open(os.path.join(pdir, "install-aaaa.req"), "w") as fh:
            json.dump({"dir": proj, "plugins": ["x@y"], "time": 1}, fh)
        with open(os.path.join(pdir, "install-bbbb.req"), "w") as fh:
            json.dump({"dir": "relative/path"}, fh)
        a0 = len(alerts_text())
        got = M.take_install_requests(P.now())
        ran = open(fake + ".log").read().splitlines() if os.path.exists(fake + ".log") else []
        check("1409 проход: заявка окна на плагины → project-tools install --dir <папка> без роли, код 0; файлы сняты",
              got == [(proj, 0), (None, "dir — не существующая папка с полным путём")]
              and ran == [f"|install --dir {proj}"] and os.listdir(pdir) == []
              and "отклонена" in alerts_text()[a0:], (got, ran, os.listdir(pdir)))
        outer = os.path.join(_ROOT, "install-outer.json")  # жёсткая ссылка на файл вне кэша окна — не заявка окна
        with open(outer, "w") as fh:
            json.dump({"dir": proj}, fh)
        os.link(outer, os.path.join(pdir, "install-cccc.req"))
        got = M.take_install_requests(P.now())
        ran2 = open(fake + ".log").read().splitlines() if os.path.exists(fake + ".log") else []
        check("1409 проход: заявка на плагины — жёсткая ссылка (ссылок 2) → отклонена, project-tools не зван",
              len(got) == 1 and got[0][0] is None and "ссылок 2" in got[0][1] and ran2 == ran
              and os.listdir(pdir) == [], (got, ran2))
        wt = os.path.join(proj, ".claude", "worktrees", "wt-1")
        other = os.path.realpath(os.path.join(P.HOME, "projects", "site-b"))  # папка чужого направления hermes-siteb
        incache = os.path.realpath(os.path.join(P.HOME, "Library", "Caches", "pantheon-sandbox", "metis-pantheon", "cfg"))
        deep = os.path.join(proj, "sub")
        for d in (other, incache, deep):
            os.makedirs(d, exist_ok=True)

        def git(*a):
            subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=proj, check=True,
                           capture_output=True)
        git("init", "-q")
        git("commit", "-q", "--allow-empty", "-m", "a")
        git("worktree", "add", "-q", "--detach", wt)
        for name, d in (("install-d1.req", wt), ("install-d2.req", other)):
            with open(os.path.join(pdir, name), "w") as fh:
                json.dump({"dir": d}, fh)
        got = M.take_install_requests(P.now())
        for name, d in (("install-d3.req", incache), ("install-d4.req", deep)):
            with open(os.path.join(pdir, name), "w") as fh:
                json.dump({"dir": d}, fh)
        got += M.take_install_requests(P.now())
        ran3 = open(fake + ".log").read().splitlines() if os.path.exists(fake + ".log") else []
        check("1421 заявка на плагины: worktree папки направления — ставится; папка чужого направления, кэш окон, "
              "подпапка проекта — отклонены, project-tools не зван",
              [g[0] for g in got] == [wt, None, None, None] and got[0][1] == 0
              and "не папка направления metis-pantheon" in got[1][1] and "pantheon-sandbox" in got[2][1]
              and "не папка направления" in got[3][1] and ran3 == ran2 + [f"|install --dir {wt}"]
              and os.listdir(pdir) == [], (got, ran3))

        def asked(w, d, session=None):
            """Заявка окна w (сессия session) на папку d → (итог, звали ли project-tools)."""
            box = os.path.join(P.HOME, "Library", "Caches", "pantheon-sandbox", w, "project-tools")
            os.makedirs(box, exist_ok=True)
            with open(os.path.join(box, "install-e1.req"), "w") as fh:
                json.dump({"dir": d, "session": session}, fh)
            before = open(fake + ".log").read()
            res = M.take_install_requests(P.now())
            return res, open(fake + ".log").read() != before

        # metis-1426: .claude/worktrees/<имя> — только настоящая копия; простую папку с настройками окно создаёт само
        wts = os.path.join(proj, ".claude", "worktrees")
        plain, gone = os.path.join(wts, "plain"), os.path.join(wts, "gone")
        os.makedirs(os.path.join(plain, ".claude"))
        got, called = asked("metis-pantheon", plain)
        check("1426 заявка на простую папку .claude/worktrees/<имя>, которой нет в git worktree list → отклонена",
              len(got) == 1 and got[0][0] is None and "git worktree list" in got[0][1] and not called, got)
        git("worktree", "add", "-q", "--detach", gone)
        shutil.rmtree(gone)
        os.makedirs(gone)
        got, called = asked("metis-pantheon", gone)
        check("1426 копию убрали, на её месте простая папка (в списке ещё числится) → отклонена",
              len(got) == 1 and got[0][0] is None and "не настоящая копия" in got[0][1] and not called, got)
        check("1426 git worktree list не ответил → причина, а не приём",
              P.wt_copy_problem(other, os.path.join(other, "x")) is not None)
        # metis-1427: мастерская — папка <мастерская>/<задача> своей задачи (сессия окна — daedalus-<задача>),
        # и только её окну; вложенный проект без git — отказ
        shop = os.path.join(_ROOT, "shop")
        task, inner = os.path.join(shop, "task-a"), os.path.join(shop, "task-a", "deep")
        os.makedirs(inner)
        P.write_json(P.path("domains.json"), {"domains": {**doms, "metis-pantheon": [proj]}, "workshop": shop})
        got, called = asked("workshop", task, "daedalus-task-a")
        check("1427 окно мастерской: папка своей задачи <мастерская>/<задача> → ставится",
              got == [(task, 0)] and called, got)
        for label, sess, why in (("папка чужой задачи", "daedalus-task-b", "чужой задачи"),
                                 ("сессия без приставки daedalus-", "task-a", "чужой задачи"),
                                 ("заявка без имени сессии", None, "нет имени сессии")):
            got, called = asked("workshop", task, sess)
            check(f"1427 окно мастерской: {label} → отклонена",
                  len(got) == 1 and got[0][0] is None and why in got[0][1] and not called, got)
        for label, d in (("сама мастерская", shop), ("подпапка задачи", inner), ("папка направления", proj)):
            got, called = asked("workshop", d, "daedalus-" + os.path.basename(d))
            check(f"1427 окно мастерской: {label} → отклонена",
                  len(got) == 1 and got[0][0] is None and "не папка задачи мастерской" in got[0][1] and not called, got)
        got, called = asked("metis-pantheon", task)
        check("1427 окно направления: папка мастерской → отклонена",
              len(got) == 1 and got[0][0] is None and "не папка направления" in got[0][1] and not called, got)
        nested = os.path.join(proj, "app")
        os.makedirs(nested)
        with open(os.path.join(nested, ".mcp.json"), "w") as fh:
            fh.write("{}")
        got, called = asked("metis-pantheon", nested)
        check("1427 вложенный проект направления без своего git и без строки в directions.toml → отклонён",
              len(got) == 1 and got[0][0] is None and "не папка направления" in got[0][1] and not called, got)
        P.write_json(P.path("domains.json"), {"domains": {**doms, "metis-pantheon": [proj]}})
        got, called = asked("workshop", task, "daedalus-task-a")
        check("1427 мастерской в domains.json нет → отклонена", len(got) == 1 and got[0][0] is None and not called, got)
    finally:
        P.project_tools_cmd = real_ptc
        P.write_json(P.path("domains.json"), {"domains": doms})
    os.environ.pop("PANTHEON_ROLE")
    with contextlib.suppress(FileNotFoundError):
        os.unlink(P.path("owner-log", "zeus.md"))
    real_agents, real_path = P.agents_all, os.environ.get("PATH", "")
    P.agents_all = lambda *a, **k: []
    os.environ["PATH"] = "/usr/bin:/bin"  # настоящий claude тест не зовёт ни при какой ошибке шлюза
    try:
        rc, out, err = run(P.wake_hestia, ["hestia", "--task", "metis-0001", "--from", "zeus"])
    finally:
        P.agents_all = real_agents
        os.environ["PATH"] = real_path
    check("1066 wake hestia --from zeus вне окна без вашего слова → отказ start_gate, код 2",
          rc == 2 and "без вашего слова" in err, (rc, out, err))
    os.environ["PANTHEON_ROLE"] = "hq"

    # metis-1037: pantheon start workshop из окна hq — заявка daedalus-<задача>.req, без запуска сразу
    G = P.take_start_requests.__globals__
    real_ss = G["_start_session"]
    started = []
    G["_start_session"] = lambda *a, **k: started.append(a) or 0
    wreq = os.path.join(qdir, "daedalus-example-evisa.req")
    wdir = os.path.join(P.PANTHEON, "workshop")
    try:
        rc, out, err = call(["workshop", "example-evisa"])
        wdata = [json.loads(x) for x in open(wreq).read().splitlines()] if os.path.exists(wreq) else []
        check("1037 start workshop <задача> из hq → заявка без текста, код 0, _start_session не зван",
              rc == 0 and "заявка принята" in out and not started and len(wdata) == 1
              and set(wdata[0]) == {"target", "time", "by", "workshop"} and wdata[0]["workshop"] == "example-evisa"
              and wdata[0]["target"] == "daedalus-example-evisa" and wdata[0]["by"] == "zeus", (rc, out, err, wdata))
        os.unlink(wreq)
        rc, out, err = call(["workshop", "example-evisa", "подай анкету"])
        wdata = [json.loads(x) for x in open(wreq).read().splitlines()] if os.path.exists(wreq) else []
        ofiles = sorted(os.listdir(wdir)) if os.path.isdir(wdir) else []
        check("1037 с поручением → файл в workshop/ и ключ order в заявке, текста в заявке нет",
              rc == 0 and not started and len(wdata) == 1 and wdata[0].get("order") in ofiles and len(ofiles) == 1
              and "подай анкету" in open(os.path.join(wdir, ofiles[0]), encoding="utf-8").read()
              and "подай анкету" not in open(wreq).read(), (rc, out, err, wdata, ofiles))
        for argv, why in ((["workshop"], "без задачи"), (["workshop", "../x"], "имя с путём"),
                          (["workshop", "t1", "--force", "x"], "неизвестный флаг")):
            os.unlink(wreq) if os.path.exists(wreq) else None
            rc, out, err = call(argv)
            check(f"1037 {why} → отказ код 2, заявки нет", rc == 2 and not os.path.exists(wreq) and not started,
                  (rc, out, err))
        rc, out, err = call(["workshop", "example-evisa", "--dry-run"])
        check("1037 --dry-run → заявки нет", rc == 0 and "была бы принята" in out and not os.path.exists(wreq), (rc, out, err))
        rc, out, err = call(["workshop", "example-evisa", "--restart"])
        check("1037 --restart → не заявка (прежний путь)", not os.path.exists(wreq) and "заявка принята" not in out,
              (rc, out, err))

        # плановый проход: заявка → pantheon start workshop <задача> "Прочитай …/workshop/<order>…" --from tick
        call(["workshop", "example-evisa", "подай анкету"])
        order = [json.loads(x) for x in open(wreq).read().splitlines()][0]["order"]

        class WSub:
            TimeoutExpired = subprocess.TimeoutExpired
            seen = []

            @classmethod
            def run(cls, argv, **kw):
                cls.seen.append((argv, kw.get("env") or {}))
                return subprocess.CompletedProcess(argv, 0, "", "")

        real_sub = G["subprocess"]
        G["subprocess"] = WSub
        try:
            got = dict(P.take_start_requests(doms, P.now()))
        finally:
            G["subprocess"] = real_sub
        argv, env = WSub.seen[0] if WSub.seen else ([], {})
        check("1037 проход: заявка → pantheon start workshop <задача> с текстом поручения --from tick, без роли окна",
              argv[1:4] == ["start", "workshop", "example-evisa"] and order in argv[4] and argv[-2:] == ["--from", "tick"]
              and "PANTHEON_ROLE" not in env and got.get("daedalus-example-evisa") == "поднята" and not os.path.exists(wreq),
              (WSub.seen, got))
        # подложенная заявка: чужой target/ключ → отклонена, запуска нет
        for bad_line in ({"target": "daedalus-other", "time": P.stamp(P.now()), "by": "zeus", "workshop": "example-evisa"},
                         {"target": "daedalus-example-evisa", "time": P.stamp(P.now()), "by": "zeus", "workshop": "example-evisa",
                          "text": "rm -rf"},
                         {"target": "daedalus-example-evisa", "time": P.stamp(P.now()), "by": "zeus", "workshop": "example-evisa",
                          "order": "../../x.md"}):
            fname = bad_line["target"] + ".req"
            with open(os.path.join(qdir, fname), "w") as fh:
                fh.write(json.dumps(bad_line) + "\n")
            del WSub.seen[:]
            G["subprocess"] = WSub
            try:
                got = dict(P.take_start_requests(doms, P.now()))
            finally:
                G["subprocess"] = real_sub
            check(f"1037 подложенная заявка {sorted(bad_line)[:1]}… → отклонена без запуска",
                  not WSub.seen and got.get(bad_line["target"]) not in (None, "поднята"), (WSub.seen, got))
    finally:
        G["_start_session"] = real_ss
finally:
    os.environ.pop("PANTHEON_ROLE", None)
    shutil.rmtree(_ROOT, ignore_errors=True)

print(f"\n{sum(results)}/{len(results)}")
sys.exit(0 if all(results) else 1)
