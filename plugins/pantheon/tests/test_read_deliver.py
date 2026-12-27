#!/usr/bin/env python3
"""Карточка разбора после доставки пунктов (metis-1629, п. 17): done, снятая Зевсом остаётся dropped, сбой закрытия
виден в выводе и тревогой, доставку не роняет, следующий проход закрывает.

Запуск: python3 -I plugins/pantheon/tests/test_read_deliver.py  (код выхода 0 — все прошли)
Подделки и временные папки — из test_read.py.
"""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import test_read as B

FAILS, T0, check = B.FAILS, B.T0, B.check


def approved():
    """Разбор готов, владелец одобрил пункт 1; прохода доставки ещё не было. → (Box, rid, файл карточки разбора)."""
    b, rid, st, okq = B._summarized_box()
    b.answer(T0 + 1200, okq, "пункты 1")
    found = [os.path.join(d, f) for d, _, files in os.walk(os.path.join(b.pantheon, "inbox")) for f in files
             if f == st["card"] + ".md"]
    check("карточка разбора ждёт ответа", len(found) == 1 and head(found[0], "status") == "waiting", found)
    return b, rid, found[0]


def head(p, key):
    m = re.search(rf"^{key}:\s*\"?(.*?)\"?$", read(p), re.M)
    return m.group(1) if m else None


def read(p):
    with open(p, encoding="utf-8") as fh:
        return fh.read()


def queue(b):
    d = os.path.join(b.state, "read-close")
    return os.listdir(d) if os.path.isdir(d) else []


def delivered(b, rid):
    return len(b.inbox_files()) == 1 and b.st(rid)["phase"] == "done" and b.st(rid)["delivered"] == [1]


def test_done():
    b, rid, card = approved()
    r = b.run(T0 + 1300)
    check("доставка: карточка done с итогом", delivered(b, rid) and head(card, "status") == "done"
          and head(card, "result") == "Передано пунктов: 1" and not queue(b), (r.stdout + r.stderr, read(card)))
    check("доставка: о сбое закрытия ни слова", "не закрыта" not in r.stdout, r.stdout)


def test_dropped_kept():
    b, rid, card = approved()
    text = read(card).replace("status: waiting", "status: dropped\nresult: \"снял Зевс\"", 1)
    with open(card, "w", encoding="utf-8") as fh:
        fh.write(text)
    r = b.run(T0 + 1300)
    check("снятая Зевсом: доставка прошла, карточка не тронута", delivered(b, rid) and read(card) == text
          and head(card, "status") == "dropped" and not queue(b), (r.stdout + r.stderr, read(card)))


def test_failure_seen_and_retried():
    b, rid, card = approved()
    tid = os.path.basename(card)[:-3]
    os.chmod(os.path.dirname(card), 0o500)   # task_set падает на записи
    try:
        r = b.run(T0 + 1300)
    finally:
        os.chmod(os.path.dirname(card), 0o700)
    check("сбой закрытия: доставка прошла, карточка в очереди", r.returncode == 0 and delivered(b, rid)
          and head(card, "status") == "waiting" and queue(b) == [tid], (r.stdout + r.stderr, queue(b)))
    check("сбой закрытия виден в итоге доставки", f"карточка {tid} не закрыта — следующий проход повторит" in r.stdout,
          r.stdout)
    check("сбой закрытия виден тревогой", f"карточка {tid} не закрыта (" in b.tree_text(b.home), r.stdout)
    b.run(T0 + 1400)
    check("следующий проход закрывает карточку", head(card, "status") == "done" and not queue(b)
          and len(b.inbox_files()) == 1, (read(card), queue(b)))


def test_queue_failure_seen():
    b, rid, card = approved()
    tid = os.path.basename(card)[:-3]
    place = os.path.join(b.state, "read-close")
    if os.path.isdir(place):   # пустая осталась от закрытия карточки вопроса
        os.rmdir(place)
    with open(place, "w", encoding="utf-8") as fh:
        fh.write("не папка")
    r = b.run(T0 + 1300)
    check("очередь не записалась: доставка прошла, сбой назван", r.returncode == 0 and delivered(b, rid)
          and f"карточка {tid} не закрыта — закройте её сами" in r.stdout
          and f"карточка {tid} не закрыта (" in b.tree_text(b.home), r.stdout + r.stderr)


if __name__ == "__main__":
    sys.path.append(os.path.join(os.path.dirname(os.path.dirname(HERE)), "guard", "tests"))
    from _par import run_cases  # случаи параллельно, каждый в своём fork (metis-0544)
    n = run_cases([(k, v) for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)
                   and (len(sys.argv) == 1 or k in sys.argv[1:])], FAILS, lambda name, err: FAILS.append(name))
    if FAILS:
        print("ПРОВАЛ: " + ", ".join(FAILS))
    print(f"тестов: {n}, не прошло: {len(FAILS)}")   # строка итога для verdict раннера
    sys.stdout.flush()
    os._exit(1 if FAILS or not n else 0)
