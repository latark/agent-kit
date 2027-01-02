#!/usr/bin/env python3
"""Вопрос владельцу из умершего окна (metis-1564, lib/ghost_ask.py): виден в карточке и в тексте Зевсу, ответ владельца
поднимает окно, тревога — не чаще раза в сутки.

Случай — функция case_*(run): прогоняет дежурного файлом run (lib/run.py) и возвращает список того, что не так. На коде
ветки список пуст, на каждом мутанте из MUTANTS (копия плагина с подменой одной строки) — нет. Копия без подмены
(«контроль») обязана быть чистой: иначе мутант краснел бы из-за самой копии.

Запуск: python3 -I plugins/pantheon/tests/test_ghost_ask.py  (код выхода 0 — все прошли)
"""
# ruff: noqa: F403, F405
import json
import os
import sys
import tempfile
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _py311 import copy_plugin  # noqa: E402 — общий помощник
from _watch_common import *  # noqa: F403

NAME, SID = "zz-ga", "cccccccc-1"
RAISE, DROP = "Поднять окно — пусть спросит снова", "Не поднимать окно — вопрос снят"
QUESTION, OPTIONS = "Какую базу брать?", ["Postgres", "SQLite"]
ZEUS = bg("zeus", "done", "2e057e05-1", pid=32)   # живой Зевс закончил ход: ему уходит «ждёт вас»


# --- помощники ---------------------------------------------------------------------------------------------------------
def _ghost(sid=SID, why="input needed"):
    return dict(bg(NAME, "blocked", sid), waitingFor=why)


def _env(*messages, why="input needed"):
    """Окно умерло с вопросом; messages — последние записи его журнала (нет — журнала нет)."""
    e = _ghost_env(NAME, updated=T0 - 1000)
    e.notify_mode(1200)
    e.agents([_ghost(why=why), ZEUS])
    if messages:
        d = os.path.join(e.home, ".claude", "projects", "-tmp")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, SID + ".jsonl"), "w", encoding="utf-8") as fh:
            fh.writelines(json.dumps(m, ensure_ascii=False) + "\n" for m in messages)
    return e


def _window_question():
    """Открытое окно вопросов (AskUserQuestion без ответа). Без usage: с большим контекстом поднялась бы новая сессия."""
    return _said({"type": "tool_use", "id": "tu1", "name": "AskUserQuestion", "input": {"questions": [{
        "question": QUESTION, "header": "База", "multiSelect": False,
        "options": [{"label": o, "description": "вариант " + o} for o in OPTIONS]}]}})


def _said(item):
    return {"type": "assistant", "timestamp": _iso(T0 - 500), "message": {"role": "assistant", "content": [item]}}


def _watch(e, run, t, extra=None):
    """Проход дежурного до конца, без сбоя двух наших проверок. Код выхода не годится: он не 0 и от сбоя посторонней."""
    r = e.run("watch", t=t, argv=[PY311, "-I", run], extra=extra)
    last = {}
    if os.path.exists(e.st("watch-last")):
        with open(e.st("watch-last"), encoding="utf-8") as fh:
            last = json.load(fh)
    ok = last.get("time") == t and not {"сессии", "ответы на вопросы умерших окон"} & set(last.get("failed") or [])
    return [] if ok else [f"watch: код {r.returncode}: {last} {r.stderr[-300:]}"]


def _cards(e):
    lib = os.path.dirname(LIB)
    if lib not in sys.path:
        sys.path.insert(0, lib)
    import tasks
    return [h for _, h, _ in tasks.load_tasks(e.pantheon).values() if NAME in str(h.get("title"))]


def _card_path(e):
    from tasks import load_tasks   # путь к lib уже добавил _cards
    return next(p for p, h, _ in load_tasks(e.pantheon).values() if NAME in str(h.get("title")))


def _store(e):
    """ghost-asks.json: открытые и решённые вопросы."""
    with open(e.st("ghost-asks.json"), encoding="utf-8") as fh:
        return json.load(fh)


def _ask(e):
    """Вопрос карточки — его владелец и видит; карточки нет — пусто."""
    return str((_cards(e) or [{}])[0].get("question") or "")


def _got(e):
    """Что получило поднятое окно: очередь push и аргументы запуска."""
    return push_read(e.st("push", SID + ".txt")) + " ".join(x for c in _woke(e) for x in c)


def _board_line(e, t, kind, card, answer, question):
    rec = {"time": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(t)), "kind": kind, "id": card, "answer": answer,
           "question": question}
    with open(e.st("owner-log", "board.jsonl"), "a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, ensure_ascii=False) + "\n")


def _bad(*pairs):
    """[(условие, что не так)] → тексты невыполненных."""
    return [what for ok, what in pairs if not ok]


# --- п. 1: вопрос с вариантами виден в карточке и у Зевса --------------------------------------------------------------
def _visible(e, ask, options):
    cards, zeus = _cards(e), _pushed(e)
    head = cards[0] if cards else {}
    return _bad((len(cards) == 1, f"карточек {len(cards)}, а не одна"),
                (ask in str(head.get("question")), f"в карточке не тот вопрос: {head.get('question')!r}"),
                (head.get("options") == options, f"в карточке не те варианты: {head.get('options')!r}"),
                (head.get("owner") == "zeus" and head.get("status") == "waiting" and head.get("waiting_on") == "human",
                 f"карточка не ждёт владельца: {head}"),
                (head.get("question") and str(head["question"]) in zeus and " | ".join(options) in zeus,
                 f"Зевсу ушёл не весь вопрос: {zeus!r}"),
                ("claude attach cccccccc" not in zeus, "Зевсу велено открыть пустое окно (claude attach)"))


def case_window_question(run):
    """Открытое окно вопросов: дословно вопрос и его варианты, плюс «не поднимать»."""
    e = _env(_window_question())
    return _watch(e, run, T0) + _visible(e, QUESTION, [*OPTIONS, DROP])


def case_id_question(run):
    """Вопрос с [id] и вариантами последним сообщением: свой номер, а не новый."""
    e = _env(_said({"type": "text", "text": "Готово.\n\n[zz-0009] Куда класть отчёт?\nА — в папку проекта\n"
                                            "Б — в базу знаний"}))
    bad = _watch(e, run, T0) + _visible(e, "[zz-0009] Куда класть отчёт?",
                                        ["А — в папку проекта", "Б — в базу знаний", DROP])
    return bad + _bad((_ask(e).startswith("[zz-0009]"), f"номер вопроса подменён: {_ask(e)!r}"))


def case_plain_question(run):
    """Журнала нет — виден текст claude agents, а варианты не выдуманы: только «поднять» и «не поднимать»."""
    e = _env(why="какую базу брать?")
    return _watch(e, run, T0) + _visible(e, "какую базу брать?", [RAISE, DROP])


def case_live_then_ghost(run):
    """Окно ждало живым, и Зевс об этом знает («claude attach»); процесс умер, id сессии тот же — вопрос с вариантами
    всё равно уходит Зевсу, сразу и один раз."""
    e = _env(_window_question())
    e.agents([dict(_ghost(), pid=os.getpid()), ZEUS])
    bad = _watch(e, run, T0) + _bad(("claude attach cccccccc" in _pushed(e), f"живое окно не передано: {_pushed(e)!r}"),
                                    (not _cards(e), "живое окно принято за умершее"))
    e.agents([_ghost(), ZEUS])
    bad += _watch(e, run, T0 + 60) + _watch(e, run, T0 + 120)
    zeus, ask = _pushed(e), _ask(e)
    return bad + _bad((ask and ask in zeus and " | ".join([*OPTIONS, DROP]) in zeus, f"Зевсу не ушёл вопрос: {zeus!r}"),
                      (ask and zeus.count(ask) == 1, "вопрос ушёл Зевсу не один раз"))


def case_card_fail(run):
    """Карточку не завести: тревога, вопрос всё равно у Зевса; причина ушла — карточка появляется следующим проходом."""
    e = _env(_window_question())
    os.makedirs(os.path.join(e.pantheon, "inbox"), exist_ok=True)
    block = os.path.join(e.pantheon, "inbox", "tasks")   # файл на месте папки задач
    if os.path.isdir(block):
        os.rmdir(block)
    with open(block, "w", encoding="utf-8") as fh:
        fh.write("")
    bad = _watch(e, run, T0) + _bad(("карточку с вопросом умершего окна" in e.alerts(), "о карточке нет тревоги"),
                                    (QUESTION in _pushed(e), "без карточки вопрос не дошёл и до Зевса"))
    os.remove(block)
    return bad + _watch(e, run, T0 + 60) + _bad((len(_cards(e)) == 1, f"карточек {len(_cards(e))}, а не одна"))


def case_store_fail(run):
    """Запись вопроса не сохранить — карточки тоже нет, иначе каждый проход заводил бы новую."""
    e = _env(_window_question())
    os.makedirs(e.st("ghost-asks.json", "x"))   # папка на месте файла
    for dt in (0, 60):
        e.run("watch", t=T0 + dt, argv=[PY311, "-I", run])
    bad = _bad((not _cards(e), f"карточек без записи: {len(_cards(e))}"))
    os.rmdir(e.st("ghost-asks.json", "x"))
    os.rmdir(e.st("ghost-asks.json"))
    return bad + _watch(e, run, T0 + 120) + _bad((len(_cards(e)) == 1, "после сбоя карточка не появилась"))


# --- п. 2: ответ владельца поднимает окно ------------------------------------------------------------------------------
def _lifted(e, words):
    got, cards = _got(e), _cards(e)
    return _bad((len(_woke(e)) == 1, f"подъёмов {len(_woke(e))}, а не один: {e.calls()}"),
                (all(w in got for w in words), f"окно не получило {words}: {got!r}"),
                ([c.get("status") for c in cards] == ["done"], f"карточка не закрыта или их две: {cards}"),
                (not os.path.exists(e.st("asks-answered", "cccccccc")), "метка пережила подъём"))


def case_answer_window(run):
    """Ответ в окне вопросов Зевса поднимает окно с этим ответом; следующий проход второй раз не поднимает."""
    e = _env(_window_question())
    bad = _watch(e, run, T0) + _bad((not _woke(e), "окно поднято без ответа"))
    _zeus_answer(e, T0 + 30, _ask(e), "SQLite")
    bad += _watch(e, run, T0 + 60) + _watch(e, run, T0 + 120)
    return bad + _lifted(e, [QUESTION, "дословно: «SQLite»", "Продолжай по нему"])


def case_answer_chat_raise(run):
    """Ответ в чате «поднять»: ответа на сам вопрос нет, и окно это знает."""
    e = _env(why="какую базу брать?")
    bad = _watch(e, run, T0)
    _zeus_answer(e, T0 + 30, _ask(e), RAISE, mark="· ответ в чате")
    return bad + _watch(e, run, T0 + 60) + _lifted(e, ["Задай вопрос снова"])


def case_answer_raise_note(run):
    """«Поднять» с заметкой: это всё ещё не ответ на вопрос, а заметка доходит дословно."""
    e = _env(why="какую базу брать?")
    bad = _watch(e, run, T0)
    _zeus_answer(e, T0 + 30, _ask(e), RAISE, note="после обеда")
    return bad + _watch(e, run, T0 + 60) + _lifted(e, ["Задай вопрос снова", "после обеда"])


def case_answer_not_drop(run):
    """«Не поднимать цену» — ответ на вопрос окна, а не отказ поднять окно."""
    e = _env(_window_question())
    bad = _watch(e, run, T0)
    _zeus_answer(e, T0 + 30, _ask(e), "Не поднимать цену")
    return bad + _watch(e, run, T0 + 60) + _lifted(e, ["Не поднимать цену", "а не выбор варианта"])


def case_drop_own_words(run):
    """«Не поднимай окно» своими словами — отказ."""
    e = _env(_window_question())
    bad = _watch(e, run, T0)
    _zeus_answer(e, T0 + 30, _ask(e), "Не поднимай окно.")
    return bad + _watch(e, run, T0 + 60) + _bad((not _woke(e), "окно поднято против ответа"),
                                               ([c.get("status") for c in _cards(e)] == ["done"], "карточка открыта"))


def case_lift_fail(run):
    """Подъём не вышел: тревога, ответ и карточка на месте, повтор не раньше 15 мин — и он поднимает."""
    e = _env(_window_question())
    bad = _watch(e, run, T0)
    _zeus_answer(e, T0 + 30, _ask(e), "SQLite")
    bad += _watch(e, run, T0 + 60, extra={"FAKE_RESPAWN_RC": "1", "FAKE_RESUME_RC": "1"})
    n = len(_woke(e))
    bad += _bad((n, "подъёма не было"), ("поднять не вышло" in e.alerts(), f"о сбое нет тревоги: {e.alerts()!r}"),
                ([c.get("status") for c in _cards(e)] == ["waiting"], "карточка закрыта, хотя окно не поднято"),
                (not os.path.exists(e.st("asks-answered", "cccccccc")), "метка пережила неудачу"))
    bad += _watch(e, run, T0 + 120) + _bad((len(_woke(e)) == n, "повтор раньше 15 мин"))
    bad += _watch(e, run, T0 + 1000)
    return bad + _bad((len(_woke(e)) > n, "повтора нет"), ("дословно: «SQLite»" in _got(e), f"ответ потерян: {_got(e)!r}"),
                      ([c.get("status") for c in _cards(e)] == ["done"], "после подъёма карточка открыта"))


def case_card_deleted(run):
    """Карточку удалили: закрывать нечего — запись решённого вопроса уходит, а не повторяет закрытие каждый проход."""
    e = _env(_window_question())
    bad = _watch(e, run, T0)
    ask = _ask(e)
    if not ask:
        return [*bad, "карточки нет"]
    os.remove(_card_path(e))
    _zeus_answer(e, T0 + 30, ask, "SQLite")
    bad += _watch(e, run, T0 + 60) + _bad((len(_woke(e)) == 1, "без карточки ответ не поднял окно"))
    e.agents([ZEUS])
    bad += _watch(e, run, T0 + 120) + _watch(e, run, T0 + 800)
    return bad + _bad((_store(e) == {}, f"запись не завершена: {_store(e)}"))


def case_card_broken(run):
    """Шапка карточки сломана на время ответа: закрытие повторяется, когда её починили."""
    e = _env(_window_question())
    bad = _watch(e, run, T0)
    ask = _ask(e)
    if not ask:
        return [*bad, "карточки нет"]
    path = _card_path(e)
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("---\nсломано\n")
    _zeus_answer(e, T0 + 30, ask, "SQLite")
    bad += _watch(e, run, T0 + 60)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)
    return bad + _watch(e, run, T0 + 120) + _lifted(e, ["дословно: «SQLite»"])


def case_answer_own_words(run):
    """Свои слова владельца доходят как есть, а не как выбор варианта."""
    e = _env(_window_question())
    bad = _watch(e, run, T0)
    _zeus_answer(e, T0 + 30, _ask(e), "Сначала пришли список таблиц")
    return bad + _watch(e, run, T0 + 60) + _lifted(e, ["Сначала пришли список таблиц", "а не выбор варианта"])


def case_answer_card(run):
    """Ответ в карточке: только kind=answer журнала доски; отметка request окно не поднимает."""
    e = _env(_window_question())
    bad = _watch(e, run, T0)
    if not _cards(e):
        return [*bad, "карточки нет"]
    card = _cards(e)[0]["id"]
    _board_line(e, T0 + 20, "request", card, "Postgres", _ask(e))
    bad += _watch(e, run, T0 + 30) + _bad((not _woke(e), "поднято по request, а не по ответу"))
    _board_line(e, T0 + 40, "answer", card, "Postgres", _ask(e))
    return bad + _watch(e, run, T0 + 60) + _lifted(e, ["дословно: «Postgres»"])


def case_foreign_answer(run):
    """Ответ на чужой вопрос с тем же вариантом и ответ старше вопроса согласием не считаются."""
    e = _env(_window_question())
    bad = _watch(e, run, T0)
    _zeus_answer(e, T0 - 600, _ask(e), "Postgres")
    bad += _watch(e, run, T0 + 30) + _bad((not _woke(e), "засчитан ответ старше вопроса"))
    _zeus_answer(e, T0 + 40, "[ghost-00000000] Окно zz-gb спрашивает: " + QUESTION, "Postgres")
    bad += _watch(e, run, T0 + 60) + _bad((not _woke(e), "засчитан ответ на чужой вопрос"))
    return bad + _bad(([c.get("status") for c in _cards(e)] == ["waiting"], "карточка закрыта без ответа"))


def case_drop(run):
    """«Не поднимать»: окно лежит, карточка закрыта, тот же вопрос больше не задаётся."""
    e = _env(_window_question())
    bad = _watch(e, run, T0)
    _zeus_answer(e, T0 + 30, _ask(e), DROP)
    bad += _watch(e, run, T0 + 60) + _watch(e, run, T0 + 3600)
    return bad + _bad((not _woke(e), "окно поднято против ответа"),
                      ([c.get("status") for c in _cards(e)] == ["done"], f"карточка: {_cards(e)}"))


def case_hold(run):
    """«Остановлено вами» держит подъём, но ответ не сжигает: метка снята — следующий проход поднимает."""
    e = _env(_window_question())
    bad = _watch(e, run, T0)
    os.makedirs(e.st("stopped"), exist_ok=True)
    with open(e.st("stopped", NAME), "w", encoding="utf-8") as fh:
        fh.write("вы\n")
    _zeus_answer(e, T0 + 30, _ask(e), "Postgres")
    bad += _watch(e, run, T0 + 60) + _bad((not _woke(e), "поднято остановленное вами окно"),
                                          ("поднимать рано" in e.alerts(), f"причина не названа: {e.alerts()!r}"))
    os.remove(e.st("stopped", NAME))
    return bad + _watch(e, run, T0 + 120) + _lifted(e, ["дословно: «Postgres»"])


# --- п. 3: тревога по одному вопросу — не чаще раза в сутки ------------------------------------------------------------
def case_daily(run):
    """Запись мигает и приходит с другим id сессии: за сутки одна тревога, одно уведомление, одна передача Зевсу и одна
    карточка; через сутки — напоминание Зевсу без новой тревоги, через 7 дней — вторая тревога, карточка прежняя
    (metis-1025)."""
    e, why = _env(why="какую базу брать?"), "какую базу брать?"

    def count():
        return (sum("процесс умер, в claude agents" in ln and NAME in ln for ln in e.alerts().splitlines()),
                sum(r[1:3] == ["relay", "zeus"] for r in _start_rows(e)), len(_cards(e)))
    bad = []
    for dt, lst in ((0, [_ghost(why=why)]), (60, []), (700, []), (1500, [_ghost("dddddddd-1", why)]), (2400, []),
                    (3000, [_ghost(why=why)])):
        e.agents([*lst, ZEUS])
        bad += _watch(e, run, T0 + dt)
    bad += _bad((e.sent().count(NAME + " ждёт вас") == 1, f"уведомление не одно: {e.sent()!r}"))
    bad += _watch(e, run, T0 + 80_000)
    bad += _bad((count() == (1, 1, 1), f"за сутки (тревог, передач Зевсу, карточек): {count()}, а не по одной"))
    bad += _watch(e, run, T0 + 90_000)
    bad += _bad((count() == (1, 2, 1), f"через сутки: {count()}, а не (1, 2, 1)"))
    bad += _watch(e, run, T0 + 7 * 86400 + 100)
    got = count()
    return bad + _bad(((got[0], got[2]) == (2, 1), f"через 7 дней (тревог, передач, карточек): {got}"))


def _journal(e, *messages):
    """Переписать журнал окна: оно оживало и умерло заново."""
    with open(os.path.join(e.home, ".claude", "projects", "-tmp", SID + ".jsonl"), "w", encoding="utf-8") as fh:
        fh.writelines(json.dumps(m, ensure_ascii=False) + "\n" for m in messages)


def case_new_question_same_why(run):
    """Окно ожило и умерло с новым вопросом при том же waitingFor: виден новый вопрос, прежняя карточка закрыта."""
    e = _env(_window_question())
    bad = _watch(e, run, T0)
    _journal(e, _said({"type": "text", "text": "[zz-0010] Куда класть отчёт?\nА — в проект\nБ — в базу"}))
    bad += _watch(e, run, T0 + 60) + _watch(e, run, T0 + 120)
    cards = sorted((str(c.get("status")), str(c.get("question"))) for c in _cards(e))
    return bad + _bad(([s for s, _ in cards] == ["done", "waiting"] and cards[1][1].startswith("[zz-0010]"),
                       f"карточки не те: {cards}"),
                      ("[zz-0010] Куда класть отчёт?" in _pushed(e), f"Зевсу не ушёл новый вопрос: {_pushed(e)!r}"),
                      (len(_store(e)) == 1, f"прежняя запись осталась: {_store(e)}"))


def case_journal_gone(run):
    """Журнал пропал после первого прохода: вопрос не подменяется текстом claude agents."""
    e = _env(_window_question())
    bad = _watch(e, run, T0)
    _journal(e)
    bad += _watch(e, run, T0 + 60)
    return bad + _bad(([(c.get("status"), str(c.get("question"))[-len(QUESTION):]) for c in _cards(e)]
                       == [("waiting", QUESTION)], f"вопрос подменён: {_cards(e)}"))


def case_answer_note_lines(run):
    """Заметка владельца в несколько строк: ответ засчитан, окно получает заметку одной строкой."""
    e = _env(_window_question())
    bad = _watch(e, run, T0)
    _zeus_answer(e, T0 + 30, _ask(e), "SQLite\nзаметка: сначала копия\n\nпотом миграция")
    return bad + _watch(e, run, T0 + 60) + _lifted(e, ["«SQLite (заметка: сначала копия потом миграция)»"])


# --- мутанты -----------------------------------------------------------------------------------------------------------
G, W = "ghost_ask.py", "watch.py"
MUTANTS = {   # что откатили: (файл, было, стало, случай, который краснеет)
    "многострочная заметка не засчитана": (G, "if len(body) < 2 or", "if len(body) not in (2, 3) or",
                                           case_answer_note_lines),
    "журнал не сверяется": (G, 'if k == key or not q["found"]:', "if True:", case_new_question_same_why),
    "пропавший журнал меняет вопрос": (G, 'if k == key or not q["found"]:', "if k == key:", case_journal_gone),
    "карточки нет": (G, 'rec["card"] = _card(rec, t)', 'rec["card"] = None', case_window_question),
    "Зевсу — claude attach": (W, 'GA.how(name, sid) if sid in ghosts else f"claude attach {sid}"',
                              'f"claude attach {sid}"', case_window_question),
    "варианты потеряны": (G, '"options": options if real else []', '"options": []', case_window_question),
    "вопрос с [id] не прочитан": (G, 'if scan and scan[0] == "ok":', "if False:", case_id_question),
    "варианты выдуманы": (G, "else [RAISE, DROP]", 'else ["Да", DROP]', case_plain_question),
    "ответы не читаются": (W, "lambda: GA.answers(agents, reg, doms, t)", "lambda: None", case_answer_window),
    "повтор после подъёма": (G, "if rec and _settled(rec, sid, name, agents, t):", "if False:", case_answer_window),
    "«поднять» как ответ": (G, "if opt == RAISE:", "if False:", case_answer_chat_raise),
    "«поднять» с заметкой как ответ": (G, "if opt == RAISE:", "if ans == RAISE:", case_answer_raise_note),
    "заметка потеряна": (G, "note = ans[len(RAISE):].strip()", 'note = ""', case_answer_raise_note),
    "передача живого окна засчитана": (G, '    _forget_relay(sid, rec["since"])\n', "", case_live_then_ghost),
    "карточка раньше записи": (G, "    P.write_json(_path(), st)   # до карточки", "    # до карточки", case_store_fail),
    "сбой карточки молчит": (G, 'P.alert_daily(f"ghost-card-{name}"', '(lambda *_: None)(f"ghost-card-{name}"',
                             case_card_fail),
    "сбой подъёма закрывает вопрос": (G, 'elif res.startswith("уже "):', "elif True:", case_lift_fail),
    "повтор подъёма без паузы": (G, 'elif t >= (rec.get("next") or 0):', "elif True:", case_lift_fail),
    "удалённая карточка закрывается вечно": (G, 'if any(os.path.basename(f) == rec["card"] + ".md" for f in '
                                             "T.task_files(P.PANTHEON)):", "if True:", case_card_deleted),
    "сломанная карточка забыта": (G, 'if any(os.path.basename(f) == rec["card"] + ".md" for f in '
                                  "T.task_files(P.PANTHEON)):", "if False:", case_card_broken),
    "«не поднимать цену» снимает вопрос": (G, "DROP_OWN.fullmatch(ans)", 're.match(r"не\\s+поднима", ans, re.I)',
                                           case_answer_not_drop),
    "отказ своими словами не понят": (G, "bool(DROP_OWN.fullmatch(ans))", "False", case_drop_own_words),
    "свои слова как выбор": (G, '"Продолжай по нему." if opt else', '"Продолжай по нему." if True else',
                             case_answer_own_words),
    "ответ карточки не читается": (G, "opt = _on_board(rec, tasks, log)", "opt = None", case_answer_card),
    "request как ответ": (G, 'T.logged_for(head, log[card]).get("answer")',
                          "next(iter(T.logged_for(head, log[card]).values()), None)", case_answer_card),
    "чужой вопрос": (G, 's[2] == rec["ask"]', "True", case_foreign_answer),
    "старый ответ": (G, 's[0] >= int(rec["since"])', "True", case_foreign_answer),
    "«не поднимать» поднимает": (G, "drop = opt == DROP or (opt is None and bool(DROP_OWN.fullmatch(ans)))", "drop = False",
                                 case_drop),
    "«остановлено вами» обойдено": (G, "why = HOLD(name) or (", "why = None or (", case_hold),
    "тревога каждый проход": (G, 'P.alert_daily(f"ghost-{key}", text', 'P.alert_daily(f"ghost-{key}-{int(t)}", text',
                              case_daily),
    "вопрос — на сессию": (G, "    key = _key(name, q)\n", "    key = _key(name + sid, q)\n", case_daily),
    "Зевсу каждый раз": (G, 'if t - (rec.get("relayed") or 0) < DAY:', "if False:", case_daily),
}


def _copy_run(fname=None, old=None, new=None):
    """Копия плагина с подменой → путь её run.py; строки нет или она не одна — None: мутант устарел."""
    root = os.path.join(tempfile.mkdtemp(prefix="ghost-ask-"), "pantheon")
    copy_plugin(ROOT, root)
    if fname:
        path = os.path.join(root, "lib", fname)
        with open(path, encoding="utf-8") as fh:
            src = fh.read()
        if src.count(old) != 1:
            return None
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(src.replace(old, new))
    return os.path.join(root, "lib", "run.py")


def _real(label, case):
    def test():
        bad = case(RUN_PY)
        check(not bad, f"{label}: {bad}")
    return test


def _control():
    bad = case_answer_window(_copy_run())
    check(not bad, f"контроль: копия без подмены краснеет: {bad}")


def _mutant(label, spec):
    def test():
        run = _copy_run(*spec[:3])
        bad = run and spec[3](run)
        crash = [b for b in bad or [] if b.startswith("watch: код")]   # упавший дежурный — не убитый мутант
        check(bad and not crash, f"мутант «{label}» " + ("не подставился" if not run else f"не убит: {bad}"))
    return test


if __name__ == "__main__":
    sys.path.append(os.path.join(os.path.dirname(ROOT), "guard", "tests"))
    from _par import run_cases  # случаи параллельно, каждый в своём fork (metis-0544)
    cases = [(k, _real(k, v)) for k, v in sorted(globals().items()) if k.startswith("case_")]
    cases += [("контроль", _control)] + [(f"мутант: {k}", _mutant(k, v)) for k, v in MUTANTS.items()]
    n = run_cases(cases, FAILS, lambda name, err: FAILS.append(f"{name}: {err}"))
    print(f"{n - len(FAILS)}/{n} прошли")
    sys.exit(1 if FAILS else 0)
