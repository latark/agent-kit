#!/usr/bin/env python3
"""Карточка вопроса [read-<rid>] закрывается, когда вопрос решён (metis-1588): ответ, срок, cancel; сбой закрытия
повторяется следующим проходом.

Запуск: python3 -I plugins/pantheon/tests/test_read_cards.py  (код выхода 0 — все прошли)
Подделки и временные папки — из test_read_pick.py.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_read_pick import READ, RESULTS, SPRUCE, T0, Box, check

ASK = "выгрузить и разобрать"   # только в карточке вопроса о согласии


def asked():
    b = Box()
    rid, out = b.go("--chat", "ель")
    check("вопрос о согласии: карточка ждёт ответа", b.cards(ASK) == ["waiting"] and b.chats(rid) == [SPRUCE],
          (b.cards(ASK), out))
    return b, rid


def queue(b):
    d = os.path.join(b.state, "read-close")
    return os.listdir(d) if os.path.isdir(d) else []


def lock_cards(b, mode):
    """Права папок с карточками: 0o500 — task_set падает на записи."""
    for d, _, files in os.walk(os.path.join(b.pantheon, "inbox")):
        if files:
            os.chmod(d, mode)


def test_answer_yes():
    b, rid = asked()
    b.answer(T0 + 20, b.st(rid)["question"], "Да")
    b.run(T0 + 30)
    check("ответ «Да»: карточка закрыта", b.cards(ASK) == ["done"] and "ask_card" not in b.st(rid) and not queue(b),
          (b.cards(ASK), b.st(rid)))


def test_answer_yes_export_waits():
    b, rid = asked()
    os.remove(os.path.join(b.state, "config.toml"))   # источника нет — выгрузка ждёт
    b.answer(T0 + 20, b.st(rid)["question"], "Да")
    b.run(T0 + 30)
    st = b.st(rid)
    check("«Да», выгрузка ждёт: карточка закрыта и из состояния убрана",
          b.cards(ASK) == ["done"] and st["phase"] == "requested" and "ask_card" not in st, (b.cards(ASK), st))


def test_answer_no():
    b, rid = asked()
    b.answer(T0 + 20, b.st(rid)["question"], "Нет")
    b.run(T0 + 30)
    check("ответ «Нет»: карточка закрыта", b.cards(ASK) == ["done"] and not os.path.exists(b.folder(rid)), b.cards(ASK))


def test_expired():
    b, rid = asked()
    b.run(T0 + READ.REQUEST_TTL + 100)
    check("срок вышел: карточка закрыта", b.cards(ASK) == ["done"] and not os.path.exists(b.folder(rid)), b.cards(ASK))


def test_cancel():
    b, rid = asked()
    b.cli(["read", "cancel", rid], t=T0 + 20)
    check("cancel: карточка закрыта", b.cards(ASK) == ["done"] and not os.path.exists(b.folder(rid)), b.cards(ASK))


def test_close_retry():
    b, rid = asked()
    lock_cards(b, 0o500)
    r = b.cli(["read", "cancel", rid], t=T0 + 20)
    check("сбой закрытия: cancel прошёл, карточка осталась в очереди", r.returncode == 0
          and not os.path.exists(b.folder(rid)) and b.cards(ASK) == ["waiting"] and len(queue(b)) == 1,
          (r.stdout + r.stderr, b.cards(ASK), queue(b)))
    r = b.run(T0 + 30)
    check("сбой повторился: проход не падает", r.returncode == 0 and len(queue(b)) == 1, r.stdout + r.stderr)
    lock_cards(b, 0o700)
    b.run(T0 + 40)
    check("следующий проход закрывает карточку", b.cards(ASK) == ["done"] and not queue(b), (b.cards(ASK), queue(b)))


def test_close_failure_keeps_request():
    b, rid = asked()
    b.answer(T0 + 20, b.st(rid)["question"], "Да")
    lock_cards(b, 0o500)
    r = b.run(T0 + 30)
    lock_cards(b, 0o700)
    exports = [c[0] for c in b.calls("src")].count("export")
    check("сбой закрытия не роняет обработку заявки: выгрузка идёт",
          r.returncode == 0 and exports == 1 and len(queue(b)) == 1, (r.stdout + r.stderr, b.st(rid), queue(b)))


def card_file(b):
    for d, _, files in os.walk(os.path.join(b.pantheon, "inbox")):
        for x in files:
            p = os.path.join(d, x)
            with open(p, encoding="utf-8") as fh:
                if ASK in fh.read():
                    return p


def edit(p, old, new):
    with open(p, encoding="utf-8") as fh:
        text = fh.read()
    with open(p, "w", encoding="utf-8") as fh:
        fh.write(text.replace(old, new, 1))


def test_card_gone():
    b, rid = asked()
    os.remove(card_file(b))
    b.cli(["read", "cancel", rid], t=T0 + 20)
    check("карточки уже нет: очередь пуста", not queue(b), queue(b))


def test_card_broken_stays_queued():
    b, rid = asked()
    edit(card_file(b), "type: task", "type: ?")
    b.cli(["read", "cancel", rid], t=T0 + 20)
    check("шапка карточки не читается: закрытие ждёт в очереди", len(queue(b)) == 1, queue(b))


def test_card_closed_by_zeus():
    b, rid = asked()
    p = card_file(b)
    edit(p, "status: waiting", "status: dropped\nresult: \"снял Зевс\"")
    b.cli(["read", "cancel", rid], t=T0 + 20)
    with open(p, encoding="utf-8") as fh:
        text = fh.read()
    check("закрытая Зевсом: dropped и result сохранены, очередь пуста",
          "status: dropped" in text and "снял Зевс" in text and "status: done" not in text and not queue(b),
          (text, queue(b)))


def test_chats_bad():
    b, rid = asked()
    with open(os.path.join(b.folder(rid), "chats.json"), "w", encoding="utf-8") as fh:
        fh.write("[]")
    b.run(T0 + 30)
    check("chats-bad: карточка согласия закрыта сразу", b.st(rid).get("error") == "chats-bad"
          and b.cards(ASK) == ["done"] and "ask_card" not in b.st(rid), (b.cards(ASK), b.st(rid)))


def test_pick_state_before_removal():
    b = Box()
    rid, _ = b.go("--chat", "двор")
    p = os.path.join(b.folder(rid), "candidates.md")
    os.remove(p)
    os.mkdir(p)   # удаление списка падает — выбор к этому времени уже записан
    b.answer(T0 + 20, b.st(rid)["pick_question"], "2")
    b.run(T0 + 30)
    st = b.st(rid)
    check("выбор чата записан раньше удаления файлов", st["phase"] == "resolving" and st.get("picked"), st)


if __name__ == "__main__":
    sys.path.append(os.path.join(os.path.dirname(os.path.dirname(HERE)), "guard", "tests"))
    from _par import run_cases  # случаи параллельно, каждый в своём fork (metis-0544)
    run_cases([(k, v) for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)
               and (len(sys.argv) == 1 or k in sys.argv[1:])], RESULTS, lambda name, err: RESULTS.append([name, False]))
    good = sum(ok for _, ok in RESULTS)
    for name, ok in RESULTS:
        if not ok:
            print("ПРОВАЛ:", name)
    print(f"{good}/{len(RESULTS)} прошли")
    sys.stdout.flush()
    os._exit(0 if RESULTS and good == len(RESULTS) else 1)
