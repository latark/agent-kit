#!/usr/bin/env python3
"""План трения 1.5 и 1.6 (решение владельца 13.12): владельца зовут только по делу, важное не теряется.

Запуск: python3 -I plugins/pantheon/tests/test_alert_route.py  (код выхода 0 — все прошли)
- вид тревоги без действия владельца (notify.JOURNAL_KINDS) пишется в alerts.md с пометкой «журнал: » и без
  уведомления: alert_once не зовёт notify_soon, первый сбой задачи прохода (run-job) не шлёт macOS;
- тревоги защит не глушатся: слово защиты в тексте (сбой задачи прохода guard, release, plugins-update, merge) или
  источник who = guard-* — владельцу; critical — всегда; шаблон журнала в середине чужой тревоги вида не даёт
  (ревью безопасности 14.12); строка вне видов журнала — владельцу, как раньше;
- несрочный вопрос владельцу не пингует ни «здесь», ни «нет», лежит в очереди сводки и выходит утренним дайджестом
  «Новые вопросы: N — …» один раз; срочный (urgent: priority 0, слияние, Touch ID, оплата — tasks.question_urgent) — пинг
  сразу, один; batch_questions = false — прежний пинг при «нет»;
- просьба координатору (notify.ZEUS_KINDS) — без уведомления владельцу, но Зевсу текстом;
- Зевс видит строки журнала числом, а не текстом (hooks/ctx.py hq_news).
Мутанты внутри теста (подмена исходника): без пометки, защита только по тексту или только по источнику, шаблон в
любом месте строки, P.alert без источника, пинг несрочного, без срочного, без
счёта журнала в ctx.py, notify_soon на виде журнала — набор краснеет.
"""
import importlib
import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _py311 import PY311  # noqa: E402  — Python 3.11+ и PANTHEON_TEST=1

ROOT = os.path.realpath(tempfile.mkdtemp(prefix="alert-route-"))
tempfile.tempdir = ROOT
os.environ["TMPDIR"] = ROOT
os.environ["TZ"] = "Europe/Moscow"
time.tzset()
PLUGIN = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LIB = os.path.join(PLUGIN, "lib")
results = []


def at(day, hh, mm=0):
    """Метка времени: 2026-10-<day> ЧЧ:ММ по Москве."""
    return datetime(2026, 10, day, hh, mm).timestamp()


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"  [{str(detail)[:800]}]"))


def env(tag):
    d = os.path.join(ROOT, tag)
    for k, sub in (("HOME", "home"), ("PANTHEON_HOME", "pantheon"), ("PANTHEON_STATE", "state")):
        os.makedirs(os.path.join(d, sub), exist_ok=True)
        os.environ[k] = os.path.join(d, sub)
    for k in ("PANTHEON_DRYRUN", "PANTHEON_NOTIFY_LOG"):
        os.environ.pop(k, None)
    os.environ["PANTHEON_NO_NOTIFY"] = "1"
    return d


def alerts(home):
    try:
        return open(os.path.join(home, "alerts.md"), encoding="utf-8").read().splitlines()
    except OSError:
        return []


def load(lib, fname, name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(lib, fname))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


OBS = "~/ai/pantheon/inbox-view: 3 файлов (было 1, предел 2) — копия для Obsidian переносит лишнее"
ROUTES = [  # (строка, critical, куда должна уйти[, источник who])
    ("задача view упала (код 1, подряд 1): x — журнал ~/l", False, "journal"),
    ("виновники памяти (своп 5 ГБ), процессы старше 6 ч — процесс → чей → память → возраст: node 1 → athena → 2 ГБ → 7 ч. Брошено: 1, своё живое: 0. Брошенное гасит плановый проход", False, "journal"),
    ("виновники памяти (своп 5 ГБ), процессы старше 6 ч — процесс → чей → память → возраст: node 1 → athena → 2 ГБ → 7 ч. Брошено: 0, своё живое: 1. Брошенное гасит плановый проход", False, "owner"),  # живое — решать Зевсу и вам
    ("задача view упала (код 1, подряд 1): — журнал ~/l", False, "journal"),  # пустой хвост вывода
    ("задача view упала (код 1, подряд 5): x — журнал ~/l", False, "owner"),
    ("задача release-tick упала (код 1, подряд 1): x", False, "owner"),
    ("задача guard-agents упала (код 2, подряд 1): x", False, "owner"),
    ("задача plugins-update упала (код 124, подряд 1): таймаут", False, "owner"),
    ("задача merge-window упала (код 1, подряд 1): x", False, "owner"),
    ("копия ~/p/.claude/worktrees/x (metis) не убрана: есть изменения — координатору: pantheon wt done ~/p/x", False, "zeus"),
    # пробел в пути папки (metis-1577)
    ("копия ~/p/My Project/.claude/worktrees/x y (demo-x) не убрана: есть изменения — координатору: pantheon wt "
     "done ~/p/x", False, "zeus"),
    ("копия /Volumes/Big Disk/wt (demo-x) не убрана: есть изменения — координатору: pantheon wt done ~/p/x",
     False, "zeus"),
    # путь с пробелом не захватывает соседний текст и не уводит чужие тревоги к Зевсу
    ("копия базы не сделана: диск ~/p/a b (demo-x) не убрана: x — координатору: pantheon wt done ~/p/x", False,
     "owner"),
    ("копия ~/p/a упала: ~/p/b c (demo-x) не убрана: x — координатору: pantheon wt done ~/p/x", False, "owner"),
    ("копия ~/p/a (demo-x) пропала, ~/p/b c (demo-y) не убрана: x — координатору: pantheon wt done ~/p/x", False,
     "owner"),
    ("tests красные: копия ~/p/My Project/x (demo-x) не убрана: x — координатору: pantheon wt done ~/p/x", False,
     "owner"),
    ("копия ~/p/My Project/x (demo-x) не убрана: x — координатору: pantheon wt done ~/p/x, и оплатить счёт",
     False, "owner"),
    ("копия ~/p/My Project/x (demo-x) не убрана: есть изменения", False, "owner"),
    ("копия ~/p/My Project/codex-guard (demo-x) не убрана: x — координатору: pantheon wt done ~/p/x", False,
     "owner"),
    # путь с пробелом в самой команде — в кавычках
    ("копия ~/p/My Project/x (demo-x) не убрана: есть изменения — координатору: pantheon wt done '/p/My Project/x'",
     False, "zeus"),
    ("STATUS.md demo-x не обновлялся 44 дн., а задача «В работе» есть — спросить координатора, где он", False,
     "zeus"),
    ("tests красные: STATUS.md x не обновлялся 44 дн., а задача «В работе» есть — спросить координатора, где он", False,
     "owner"),
    ("снова: пора пересмотреть R-x (срок 2026-10-01): …", False, "journal"),
    ("пора пересмотреть R-x (срок 2026-10-01): …", False, "owner"),
    ("кэши песочниц: убрано записей 3 (старше 7 дн., без процессов)", False, "journal"),
    ("задача застряла: x (metis-0001) — в работе без движения с 2026-10-01", False, "journal"),
    (OBS, False, "journal"),
    # решение владельца 14.12 (план трения 13.12, п. 1): жёлтая зона и стоянка очереди — журнал, красная — владельцу
    ("идём быстрее нормы: неделя 23 % при линии 14,1 % (запас +8,9 п.п., красная с 65 %) — жёлтая зона, фоновые "
     "запуски идут", False, "journal", "night"),
    ("очередь metis-pantheon стоит: красная зона недельного лимита — заметки о стоянке в карточки не пишутся", False,
     "journal", "night"),
    ("Недельный лимит: 66 % при пороге красной 65 % (линия 14 %) — зона красная: новых фоновых запусков нет, идущие "
     "работают", False, "owner", "night"),
    # ревью безопасности 14.12: шаблон журнала в середине чужой тревоги вида не даёт
    ("tests красные на main: " + OBS, False, "owner"),
    ("подделка журнала: строка «кэши песочниц: убрано записей 3 (старше 7 дн., без процессов)»", False, "owner"),
    # слово защиты в тексте строки вида журнала — владельцу
    ("копия ~/p/wt/codex-guard (m) не убрана: есть изменения — координатору: pantheon wt done ~/p/x", False,
     "owner"),
    # источник — защита: владельцу; тот же текст от дежурного — журнал
    ("кэши песочниц: убрано записей 3 (старше 7 дн., без процессов)", False, "owner", "guard-hookd"),
    ("кэши песочниц: убрано записей 3 (старше 7 дн., без процессов)", False, "journal", "watch"),
    ("окно athena ждёт вас: разрешение", False, "owner"),
    ("журнал ваших слов изменён не хуком", False, "owner"),
    ("копия x не убрана", True, "owner"),  # critical — всегда владельцу
    ("tests красные на main: test_x.py", False, "owner"),
    ("", False, "owner"),
]


def route_cases(lib, out):
    N = load(lib, "notify.py", "notify_route")
    for text, crit, want, *who in ROUTES:
        got = N.alert_route(text, crit, *who)[0]
        out(f"маршрут «{text[:60]}» critical={crit} who={who} → {want}", got == want, got)


URGENT = [  # (название, вопрос, срочный ли)
    ("Слить PR #78 (CI тестов) в develop", "Слить?", True),
    ("Счёт", "Оплатить сделанный заказ сегодня?", True),
    ("Ядро", "Брать задачу под ваш Touch ID?", True),
    ("Оплата", "Оплата не прошла — платить снова?", True),
    ("Выпуск", "Слияние прошло, слить и второй PR?", True),
    ("Нужно слияние", "Слияние PR #5 ещё не сделано. Делаем?", True),
    ("Слитый PR", "Какой цвет выбрать?", False),
    ("Отчёт", "Слияние уже сделано, какой отчёт нужен?", False),
    ("Кэш", "Touch ID не нужен. Какой срок хранения?", False),
    ("Кэш", "Делаем без Touch ID?", True),  # при сомнении — срочно
    ("Сайт", "Без оплаты сайт отключат завтра — продлить?", True),
    ("Выпуск", "Слияние #5 прошло с ошибкой — откатить сейчас?", True),
    ("Счёт", "Оплата прошла дважды — вернуть деньги?", True),
    ("Выпуск", "Без слияния PR #5 выпуск стоит. Делаем?", True),
    ("Выпуск", "Не слить ли PR #5 сейчас?", True),
    ("Выпуск", "Не нужно ли слияние PR #5?", True),
    ("Счёт", "Срок оплаты прошёл, куда положить чек?", False),
    ("Счёт", "Оплата уже прошла, куда положить чек?", False),
    ("Выбрать цвет", "Какой?", False),
]


def urgent_cases(lib, out):
    """tasks.question_urgent: слияние, Touch ID, оплата — если впереди и не отрицаются (долг ревью #624)."""
    T = load(lib, "tasks.py", "tasks_urgent")
    for title, q, want in URGENT:
        out(f"срочный «{title}» / «{q}» → {want}", T.question_urgent({"title": title, "question": q}) is want)
    out("priority 0 — срочный всегда", T.question_urgent({"title": "x", "priority": 0}))


def alert_cases(P, out):
    """P.alert и P.alert_once в процессе: пометка в alerts.md и вызов notify_soon."""
    calls = []
    P.notify_soon = lambda key, text, **k: calls.append(("soon", key))
    P.notify_critical = lambda text, **k: calls.append(("crit", text))
    r = P.alert("автозакрытие задач: a/b: не хватило времени прохода", "watch")
    ln = [x for x in alerts(P.PANTHEON) if "не хватило" in x]
    out("вид журнала: строка в alerts.md с «журнал: » после «кто · »", r == "journal" and len(ln) == 1
        and " · watch · журнал: автозакрытие задач" in ln[0], (r, ln))
    P.alert_once("k0", "v", "копия ~/p/wt (metis) не убрана: есть изменения — координатору: pantheon wt done ~/p/wt",
                 "watch", note="копия")
    ln = [x for x in alerts(P.PANTHEON) if "не убрана" in x]
    out("вид с действием координатора: без пометки (Зевс видит текст) и без уведомления", len(ln) == 1
        and " · watch · копия ~/p/wt" in ln[0] and not calls, (ln, calls))
    P.alert("журнал: автозакрытие задач: a/c: не хватило времени прохода", "watch")
    ln = [x for x in alerts(P.PANTHEON) if "a/c" in x]
    out("пометка не удваивается", len(ln) == 1 and "журнал: журнал:" not in ln[0], ln)
    r = P.alert("журнал: tests красные на main: test_x.py", "nightly")
    ln = [x for x in alerts(P.PANTHEON) if "test_x.py" in x]
    out("чужая пометка «журнал: » на строке владельца снимается", r == "owner" and len(ln) == 1
        and "журнал:" not in ln[0], (r, ln))
    r = P.alert("журнал: журнал: tests красные на main: test_y.py", "nightly")
    ln = [x for x in alerts(P.PANTHEON) if "test_y.py" in x]
    out("двойная чужая пометка снимается целиком", r == "owner" and len(ln) == 1 and "журнал:" not in ln[0], (r, ln))
    r = P.alert("tests красные на main: test_z.py", "nightly · журнал:")
    ln = [x for x in alerts(P.PANTHEON) if "test_z.py" in x]
    C0 = load(os.environ.get("ALERT_ROUTE_HOOKS") or os.path.join(PLUGIN, "hooks"), "ctx.py", "ctx_who")
    out("пометка через источник (who с «·») не подделывается", r == "owner" and len(ln) == 1
        and not C0.JOURNAL_LINE.search(ln[0]), (r, ln))
    r = P.alert("окно athena ждёт вас: разрешение", "watch")
    ln = [x for x in alerts(P.PANTHEON) if "athena" in x]
    out("вид владельца: строка без пометки", r == "owner" and len(ln) == 1 and "журнал:" not in ln[0], (r, ln))
    P.alert_once("k1", "v", "задача застряла: x (metis-0001) — в работе без движения с 2026-10-01", "board",
                 note="застряла x")
    r = P.alert("кэши песочниц: убрано записей 4 (старше 7 дн., без процессов)", "guard-hookd")
    ln = [x for x in alerts(P.PANTHEON) if "убрано записей 4" in x]
    out("P.alert: источник-защита (who = guard-hookd) — без пометки, владельцу", r == "owner" and len(ln) == 1
        and "журнал:" not in ln[0], (r, ln))
    out("alert_once вида журнала: строка есть, notify_soon не звали",
        not calls and any("журнал: задача застряла" in x for x in alerts(P.PANTHEON)), (calls, alerts(P.PANTHEON)))
    P.alert_once("k3", "v", "окно metis ждёт вас", "watch", note="metis ждёт")
    out("alert_once вида владельца: notify_soon зовут", ("soon", "k3") in calls, calls)
    P.alert_once("k4", "v", "копия x (y) не убрана", "watch", note="крит", critical=True)
    out("alert_once critical: notify_critical даже на виде журнала", ("crit", "крит") in calls
        and any(" · watch · копия x (y) не убрана" in x for x in alerts(P.PANTHEON)), (calls, alerts(P.PANTHEON)))


def job_cases(lib, out):
    """Настоящий run-job: первый сбой обычной задачи — журнал без macOS; задача защиты — macOS."""
    d = env("job")
    home, state = os.environ["PANTHEON_HOME"], os.environ["PANTHEON_STATE"]
    open(os.path.join(home, "schedule.toml"), "w").write(
        '[[job]]\nname = "bad"\ncommand = "pantheon domains build"\nevery = 5\n'
        '[[job]]\nname = "release-tick"\ncommand = "pantheon domains build"\nevery = 5\n')
    log = os.path.join(d, "notify.log")
    e = {"PATH": os.environ["PATH"], "HOME": os.environ["HOME"], "PANTHEON_HOME": home, "PANTHEON_STATE": state,
         "PANTHEON_NOTIFY_LOG": log, "PANTHEON_NO_NOTIFY": "1", "PANTHEON_NOW": str(at(14, 12)),
         "PANTHEON_FAKE_IDLE": "3600", "TZ": "Europe/Moscow"}
    for name in ("bad", "release-tick"):
        subprocess.run([PY311, "-I", os.path.join(lib, "run.py"), "run-job", name], env=e, capture_output=True,
                       timeout=60)
    sent = open(log, encoding="utf-8").read() if os.path.exists(log) else ""
    al = alerts(home)
    out("первый сбой задачи прохода: «журнал: задача bad упала» и без macOS",
        any(" · pantheon-tick · журнал: задача bad упала (код" in x for x in al) and "Задача bad" not in sent,
        (al, sent))
    out("первый сбой задачи защиты (release-tick): строка без пометки и macOS",
        any("· задача release-tick упала" in x for x in al) and "Задача release-tick упала" in sent, (al, sent))


def batch_cases(lib, out):
    """Политика уведомлений в процессе: несрочный вопрос — сводкой, срочный — сразу."""
    d = env("batch")
    N = load(lib, "notify.py", "notify_batch")
    sent = []
    st, lg = os.path.join(d, "notify.json"), os.path.join(d, "notify-log.jsonl")

    def tick(t, idle, decs, cfg=None):
        pol = N.Policy(st, lg, cfg=cfg, t=t, idle=idle, send=lambda text, title, target, group: sent.append(
            (group, text)))
        pol.decisions(decs)
        pol.run(counts=(len(decs), 0, 0))
        pol.save()
        return pol
    q = {"id": "metis-0001", "sig": "s1", "since": at(19, 12), "title": "Выбрать цвет", "urgent": False}
    tick(at(19, 9), 0, [])  # утро 19-го: сводка дня уже была
    sent.clear()
    tick(at(19, 12, 1), 0, [q])
    pol = tick(at(19, 13), 3600, [q])  # «нет», повтор прошёл — прежде был бы пинг
    out("несрочный вопрос: пинга нет ни «здесь», ни «нет»", not sent, sent)
    out("несрочный вопрос — в очереди сводки (decision)", any(x[1] == "decision" and x[2] == "metis-0001"
                                                             for x in pol.queue_view()), pol.queue_view())
    tick(at(20, 9), 0, [q])
    dg = [x[1] for x in sent if x[0] == "digest"]
    out("утренний дайджест: «Новые вопросы: 1 — Выбрать цвет»", len(dg) == 1 and "Новые вопросы: 1 — Выбрать цвет" in dg[0],
        sent)
    out("вопрос не посчитан вдобавок в «Отложено»", dg and "Отложено" not in dg[0], dg)
    sent.clear()
    tick(at(21, 9), 0, [q])
    out("второй дайджест его не повторяет", not any("Новые вопросы" in x[1] for x in sent), sent)
    sent.clear()
    u = {"id": "metis-0002", "sig": "s2", "since": at(21, 12), "title": "Слить PR #1", "urgent": True}
    tick(at(21, 12, 1), 0, [q, u])
    out("срочный (urgent): пинг сразу при «здесь», «Срочно», группа — id", len(sent) == 1 and sent[0][0] == "metis-0002"
        and "Срочно" in sent[0][1] and "Слить PR #1" in sent[0][1], sent)
    sent.clear()
    tick(at(21, 14), 3600, [q, u])
    out("срочный: повтора нет, несрочный по-прежнему молчит", not sent, sent)
    sent.clear()
    u4 = {"id": "metis-0004", "sig": "s4", "since": at(22, 2), "title": "Слить PR #4", "urgent": True}
    tick(at(22, 2, 1), 3600, [q, u, u4])
    out("срочный в тихие часы: ночью пинга нет (как на main)", not any(x[0] == "metis-0004" for x in sent), sent)
    tick(at(22, 9), 0, [q, u, u4])
    out("срочный ночной: утром владелец о нём узнаёт", any("Слить PR #4" in x[1] for x in sent), sent)
    # долг ревью #624: владельца не было двое с половиной суток — вопросы этих дней выходят первым же дайджестом
    sent.clear()
    late = dict(q, id="metis-0005", sig="s5", since=at(22, 12), title="Выбрать шрифт")
    tick(at(22, 12, 1), 0, [q, u, u4, late])
    tick(at(23, 12), 3600, [q, u, u4, late])
    tick(at(24, 12), 3600, [q, u, u4, late])
    tick(at(25, 9), 0, [q, u, u4, late])
    dg = [x[1] for x in sent if x[0] == "digest"]
    out("дайджеста не было больше суток: вопрос старше суток не пропал", len(dg) == 1
        and "Новые вопросы: 1 — Выбрать шрифт." in dg[0], sent)
    sent.clear()
    tick(at(26, 9), 0, [q, u, u4, late])
    out("и на следующий день не повторён", not any("Новые вопросы" in x[1] for x in sent), sent)
    # batch_questions = false — прежнее поведение: пинг при «нет»
    os.remove(st)
    cfg = N.settings({"batch_questions": False})
    tick(at(22, 9), 0, [], cfg)
    sent.clear()
    q3 = dict(q, id="metis-0003", since=at(22, 12))
    tick(at(22, 12, 1), 3600, [q3], cfg)
    out("batch_questions = false: несрочный пингует при «нет», как раньше", any(x[0] == "metis-0003" for x in sent), sent)
    out("batch_questions не bool — по умолчанию (пачкой)", N.settings({"batch_questions": "нет"})["batch_questions"] is True)


def ctx_cases(out):
    """hq_news: строки журнала — числом; строки владельцу — текстом (ctx.py берётся из hooks/ рядом с lib)."""
    lib_dir = os.environ.get("ALERT_ROUTE_HOOKS") or os.path.join(PLUGIN, "hooks")
    d = env("ctx")
    home = os.environ["PANTHEON_HOME"]
    with open(os.path.join(home, "alerts.md"), "w", encoding="utf-8") as fh:
        fh.write("# Тревоги\n\n2026-10-14 12:00 · watch · журнал: автозакрытие задач: a/b: не хватило времени прохода\n"
                 "2026-10-14 12:01 · watch · журнал: кэши песочниц: убрано 3\n"
                 "2026-10-14 12:02 · watch · окно athena ждёт вас\n")
    C = load(lib_dir, "ctx.py", "ctx_route")
    C.PANTHEON = home
    text = C.hq_news(seen_path=os.path.join(d, "seen.json"), commit=False)
    text = text if isinstance(text, str) else "\n".join(text or [])
    out("hq_news: строка владельцу — текстом, счёт без журнала", "окно athena ждёт вас" in text
        and "Новые тревоги" in text and ": 1." in text, text)
    out("hq_news: журнал — числом, без текста строк", "не хватило" not in text and "журнал тревог без действия владельца: 2"
        in text, text)


def run(lib, tag):
    """Случаи на lib/ (настоящей или копии с мутантом) → [(имя, ок, подробность)]."""
    got = []

    def out(name, ok, detail=""):
        got.append((name, bool(ok), detail))
    route_cases(lib, out)
    urgent_cases(lib, out)
    sys.path.insert(0, lib)
    env("p-" + tag)
    P = importlib.import_module("pantheon")
    alert_cases(P, out)
    C = load(os.environ.get("ALERT_ROUTE_HOOKS") or os.path.join(PLUGIN, "hooks"), "ctx.py", "ctx_mark")
    marked = [x for x in alerts(P.PANTHEON) if "не хватило" in x]
    out("пометку P.alert узнаёт ctx.py (JOURNAL_LINE) — одна строка на обоих концах",
        marked and all(C.JOURNAL_LINE.search(x) for x in marked)
        and not any(C.JOURNAL_LINE.search(x) for x in alerts(P.PANTHEON) if "athena" in x), marked)
    job_cases(lib, out)
    batch_cases(lib, out)
    ctx_cases(out)
    return got


MUTANTS = {
    "без пометки журнала": ("lib/pantheon.py", "text = N.JOURNAL_MARK + text", "pass"),
    "чужая пометка не снимается": ("lib/pantheon.py", "text = text[len(N.JOURNAL_MARK):].lstrip()", "break"),
    # меняется только условие: хвост строки — комментарий, вместе с ним подмена ломала синтаксис (долг ревью #624)
    "срочный будит ночью": ("lib/notify.py", "if self.quiet:  # тихие часы, как на main", "if False:  # тихие часы, как на main"),
    "виновники с живым — в журнал": ("lib/notify.py", "(?=.*своё живое: 0\\. )", ""),
    "источник с «·» не чистится": ("lib/pantheon.py", 'who = who.replace("·", "-")', "pass"),
    "пометка снимается один раз": ("lib/pantheon.py", "while N.journal_line(text):", "if N.journal_line(text):"),
    "защита только по источнику, не по тексту": ("lib/notify.py", "if GUARD_RE.search(flat) or GUARD_RE.search(",
                                                 "if GUARD_RE.search("),
    "защита только по тексту, не по источнику": ("lib/notify.py", 'or GUARD_RE.search(" ".join(str(who or "").split()))',
                                                 ""),
    "шаблон журнала в любом месте строки": ("lib/notify.py", "if rx.match(flat):", "if rx.search(flat):"),
    "P.alert не передаёт источник": ("lib/pantheon.py", "N.alert_route(text, critical, who)", "N.alert_route(text, critical)"),
    "critical глушится": ("lib/notify.py", "    if critical:\n        return \"owner\", None\n", ""),
    "notify_soon на виде журнала": ("lib/pantheon.py", 'elif note and route == "owner":', "elif note:"),
    "run-job шлёт macOS на виде журнала": ("lib/jobs.py", 'and route != "journal":', ":"),
    "несрочный пингует": ("lib/notify.py", 'if cfg.get("batch_questions", True):  # несрочный',
                          'if False:  # несрочный'),
    "без срочного по признаку": ("lib/notify.py", 'if d.get("urgent"):  # признак', 'if False:  # признак'),
    "дайджест без новых вопросов": ("lib/notify.py", "fresh.append(d.get(\"title\") or tid)", "pass"),
    "дайджест повторяет вопрос": ("lib/notify.py", 'c.get("since", 0) > fresh_since', "True"),
    "новые вопросы — только за сутки": ("lib/notify.py", 'self.st.get("fresh_t", self.st.get("digest_t")) or 0', "since"),
    "просьба координатору — в журнал": ("lib/notify.py", 'return "zeus", name', 'return "journal", name'),
    "путь с пробелом не узнаётся": ("lib/notify.py", '"|" + _P_SPACED + r")', '")'),
    "путь с пробелом захватывает соседний текст": ("lib/notify.py", '(?:~/|/)[^():]+"', '.+"'),
    "сделанное слияние — срочное": ("lib/tasks.py", "or (not verb and not trouble and URGENT_DONE_RE.match(rest))", ""),
    "отрицание — срочное": ("lib/tasks.py", "URGENT_BEFORE_RE.search(text[:m.start()]) or URGENT_AFTER_RE.match(rest)", "False"),
    "ctx.py показывает журнал текстом": ("hooks/ctx.py", "own = [ln for ln in new if not JOURNAL_LINE.search(ln)]",
                                         "own = new"),
}


def mutant(name):
    """Копия плагина (lib/ и hooks/) с подменой исходника; прогон случаев в отдельном процессе → код выхода."""
    fname, old, new = MUTANTS[name]
    root = os.path.join(ROOT, "mut-" + str(sorted(MUTANTS).index(name)))
    for sub in ("lib", "hooks"):
        shutil.copytree(os.path.join(PLUGIN, sub), os.path.join(root, sub), ignore=shutil.ignore_patterns("__pycache__"))
    p = os.path.join(root, fname)
    src = open(p, encoding="utf-8").read()
    if old not in src:
        return None
    open(p, "w", encoding="utf-8").write(src.replace(old, new, 1))
    r = subprocess.run([sys.executable, "-I", os.path.abspath(__file__), "--lib", os.path.join(root, "lib")],
                       capture_output=True, text=True, timeout=300,
                       env=dict(os.environ, ALERT_ROUTE_HOOKS=os.path.join(root, "hooks")))
    return r.returncode


def main():
    if sys.argv[1:2] == ["--lib"]:
        got = run(sys.argv[2], "mut")
        for name, ok, _ in got:
            print(("ok   " if ok else "FAIL ") + name)
        return 0 if all(ok for _, ok, _ in got) else 1
    try:
        for name, ok, detail in run(LIB, "real"):
            check(name, ok, detail)
        for name in MUTANTS:
            rc = mutant(name)
            check(f"мутант «{name}» убит (случаи краснеют)", rc not in (None, 0), f"код {rc}; None — подмена не нашлась")
    finally:
        shutil.rmtree(ROOT, ignore_errors=True)
    print(f"\n{sum(results)}/{len(results)} ok")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
