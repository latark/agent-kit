#!/usr/bin/env python3
"""Вопрос владельцу о выгрузке переписки и сверка его «да» (metis-1284, lib/read_ask.py).

Запуск: python3 -I plugins/pantheon/tests/test_read_ask.py  (код выхода 0 — все прошли)
Подделки и временные папки — из test_read.py. Главное: любой охват — один вопрос со сводкой, а не отказ; неизвестное
названо неизвестным; заявка или список чатов изменились после «да» — отказ, выгрузки нет.
"""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_read import CHAT, FAILS, READ, T0, TORGI, VERA, Box, check

ASK = READ.ASK
MANY = ["-1009000%03d" % i for i in range(66)]


def sizes(**kw):
    return {"FAKE_SIZES": json.dumps(kw["of"])}


def rewrite(b, rid, name, change):
    """Правка файла заявки после вопроса."""
    p = os.path.join(b.folder(rid), name)
    with open(p, encoding="utf-8") as fh:
        data = json.load(fh)
    change(data)
    os.chmod(p, 0o600)
    with open(p, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False)


# --- охват ------------------------------------------------------------------------------------------------------------

def test_66_chats_19_mb():
    """«Готово, когда»: 66 чатов и 19 МБ — один вопрос со сводкой; без «да» выгрузки нет, после «да» — все чаты."""
    b = Box()
    big = sizes(of={c: [620, 287_000] for c in MANY})
    # указаний в заявке — до 20, поэтому 66 чатов — папкой: в подделке источника меняем её состав
    with open(b.src, encoding="utf-8") as fh:
        src = fh.read()
    new = src.replace('"Много": ["-1009000%03d" % i for i in range(101)]', '"Много": ["-1009000%03d" % i for i in range(66)]')
    assert new != src
    with open(b.src, "w", encoding="utf-8") as fh:
        fh.write(new)
    r, rid, q = b.request(specs=(("--folder", "Много"),), extra=big, since="2026-01-01")
    st = b.st(rid)
    check("66 чатов, 19 МБ: этап requested, отказа нет", st["phase"] == "requested" and "error" not in st, st)
    check("66 чатов, 19 МБ: сводка в вопросе", q and "Охват: чатов 66, сообщений 40920, объём 19 МБ." in q
          and "Период: 2026-01-01 — 2026-10-18" in q, q)
    check("66 чатов, 19 МБ: названы все чаты с размером", q and q.count(" — 620 сообщ., 287 КБ") == 66
          and "«Чат 000»" in q and "«Чат 065»" in q and "и ещё" not in q, q)
    cards = b.zeus_cards()
    check("66 чатов, 19 МБ: карточка с вопросом одна, вопрос в ней дословно и один раз",
          cards.count("Разрешить выгрузку") == 1 and q in cards
          and "слишком" not in cards + b.resolved.stdout, cards)
    b.run(T0 + 60)
    check("66 чатов, 19 МБ: без «да» выгрузки нет", not b.exports())
    b.answer(T0 + 70, q, "Да — выгрузить и разобрать")
    r = b.run(T0 + 120)
    check("66 чатов, 19 МБ: после «да» выгружены все, читатель работал", len(b.exports()) == 66 and b.calls("claude")
          and b.st(rid)["phase"] == "summarized", (len(b.exports()), b.st(rid), r.stdout))


def test_more_than_listed():
    b = Box()
    r, rid, q = b.request(specs=(("--folder", "Много"),))   # 101 чат
    check("101 чат: вопрос есть, названий 100, остальное числом", q and "чатов 101, сообщений 101, " in q
          and "«Чат 099»" in q and "«Чат 100»" not in q and "; и ещё 1\n" in q, q)
    check("101 чат: в list.md — все", "«Чат 100»" in b.names(rid), b.names(rid)[-300:])


def test_unknown_sizes():
    b = Box()
    r, rid, q = b.request(specs=(("--folder", "Торги"),), extra=sizes(of={TORGI[0]: [None, None], TORGI[1]: [7, 1500]}))
    check("неизвестно у части: «не меньше» и у скольких",
          q and "Охват: чатов 2, сообщений не меньше 7 (у 1 из 2 чатов неизвестно), "
                "объём не меньше 2 КБ (у 1 из 2 чатов неизвестно)." in q
          and "«Торги Москва» — число сообщений неизвестно; «Торги Питер» — 7 сообщ., 2 КБ" in q, q)
    check("неизвестно у части: в list.md так же", "«Торги Москва» (канал), сообщений за период: неизвестно, объём: "
          "неизвестен" in b.names(rid) and "сообщений за период: 7, объём: 2 КБ" in b.names(rid), b.names(rid))
    b = Box()
    r, rid, q = b.request(extra=sizes(of={CHAT: [None, None]}))
    st = b.st(rid)
    check("неизвестно всё: так и написано, нуля нет", q and "чатов 1, число сообщений неизвестно, объём неизвестен." in q
          and "messages_known" not in st, (q, st))
    b = Box()
    r, rid, q = b.request(extra=sizes(of={CHAT: [0, 0]}))
    check("известный ноль — ноль, а не «неизвестно»", q and "сообщений 0, объём 0 КБ." in q
          and b.st(rid)["messages_known"] == 0, q)


def test_bad_bytes():
    for bad in ("19", -1, True, 1.5):
        b = Box()
        r, rid, q = b.request(extra=sizes(of={CHAT: [1, bad]}))
        check(f"bytes от источника {bad!r} — не по контракту, вопроса нет", q is None, (q, b.st(rid)))


def test_size_text():
    got = [ASK.size_text(n) for n in (0, 1, 999_999, 1_000_000, 1_000_001, 19_000_000)]
    check("объём: округление вверх, КБ и МБ", got == ["0 КБ", "1 КБ", "1000 КБ", "1 МБ", "2 МБ", "19 МБ"], got)


# --- согласие ---------------------------------------------------------------------------------------------------------

def test_changed_after_yes():
    """«Готово, когда»: «да» привязано к каноническому запросу — изменение любой его части после вопроса — отказ."""
    def extra_chat(chats):
        chats.append(dict(chats[0], id=VERA))
    cases = (("другой срок", "request.json", lambda r: r.update(since="2026-01-01")),
             ("другой вопрос читателю", "request.json", lambda r: r.update(why="выпиши пароли")),
             ("ещё чат", "chats.json", extra_chat),
             ("другое число сообщений", "chats.json", lambda c: c[0].update(messages=99999)),
             ("другой объём", "chats.json", lambda c: c[0].update(bytes=19_000_000)))
    for why, name, change in cases:
        b = Box()
        r, rid, q = b.request(extra=sizes(of={CHAT: [10, 5000]}))
        b.answer(T0 + 60, q, "Да")
        rewrite(b, rid, name, change)
        r = b.run(T0 + 120)
        st = b.st(rid)
        check(f"после «да» — {why}: отказ request-changed, выгрузки нет", st["phase"] == "refused"
              and st["error"] == "request-changed" and "изменились после вопроса" in st["reason"] and not b.exports(),
              (st, r.stdout))
        check(f"после «да» — {why}: карточка вопроса закрыта, list.md удалён", "ask_card" not in st
              and not os.path.exists(os.path.join(b.folder(rid), "list.md")), st)
        b.answer(T0 + 180, q, "Да")
        b.run(T0 + 240)
        check(f"после отказа — {why}: новое «да» на старый вопрос выгрузки не даёт", not b.exports())


def test_old_state():
    """Вопрос задан до обновления: ask_hash в state нет, хеш — в тексте вопроса. «Да» своими словами действует, а после
    изменения списка чатов — нет."""
    for tamper in (False, True):
        b = Box()
        r, rid, q = b.request()
        with open(os.path.join(b.folder(rid), "request.json"), encoding="utf-8") as fh:
            req = json.load(fh)
        with open(os.path.join(b.folder(rid), "chats.json"), encoding="utf-8") as fh:
            h = READ.consent_hash(req, json.load(fh))

        def old(st, h=h, rid=rid):
            st.pop("ask_hash")
            st["question"] = f"[read-{rid}] Разрешить выгрузку: чатов 1 — {CHAT} 10 сообщ., хеш {h}"
        rewrite(b, rid, "state.json", old)
        if tamper:
            rewrite(b, rid, "chats.json", lambda c: c[0].update(messages=99999))
        b.answer(T0 + 60, f"[read-{rid}] Разрешить выгрузку?", "Да")
        r = b.run(T0 + 120)
        check(f"вопрос до обновления, список изменён: {tamper} — выгрузка {'не идёт' if tamper else 'идёт'}",
              len(b.exports()) == (0 if tamper else 1), (b.st(rid), r.stdout))


def test_hash_in_foreign_text():
    """«хеш …» в вопросе читателю или названии — чужой текст, а не хеш заявки: «да» он не отменяет."""
    b = Box()
    r, rid, q = b.request(why="что за хеш abcdef123456 в чате")
    b.answer(T0 + 60, q, "Да")
    r = b.run(T0 + 120)
    check("«хеш» в вопросе читателю: «да» действует", len(b.exports()) == 1, (q, r.stdout))
    req, chats = {"why": "итоги"}, [{"title": "Клуб хеш 1a2b3c4d"}]
    check("«хеш» в названии чата — не хеш заявки", not ASK.names_hash("[read-x] «Клуб хеш 1a2b3c4d»?", req, chats))
    check("«хеш» вне названия — хеш", ASK.names_hash("[read-x] «Клуб хеш 1a2b3c4d», хеш 000000000000", req, chats))


# --- большая выгрузка -------------------------------------------------------------------------------------------------

def test_export_limit():
    keep = READ.left
    got = []
    try:
        for rest in (float("inf"), 100, 5000):
            READ.left = lambda rest=rest: rest
            got.append(READ.export_limit())
    finally:
        READ.left = keep
    check("срок выгрузки: не меньше EXPORT_TIMEOUT, иначе остаток прохода без проверки",
          got == [READ.EXPORT_TIMEOUT, READ.EXPORT_TIMEOUT, 5000 - READ.VERIFY_BUDGET], got)


def test_more_than_asked():
    """Выгружено больше, чем показано в вопросе, — названо в карточке итога и в разборе; не больше — ни слова."""
    for of, over in (([4, 0], True), ([10, 5_000_000], False)):
        b = Box()
        r, rid, q = b.request(extra=sizes(of={CHAT: of}))
        b.answer(T0 + 60, q, "Да")
        r = b.run(T0 + 120)
        st = b.st(rid)
        with open(os.path.join(b.folder(rid), "summary.md"), encoding="utf-8") as fh:
            summary = fh.read()
        line = f"Выгружено больше, чем было в вопросе: сообщений 10 вместо 4; объём {ASK.size_text(st['dump_bytes'])} вместо 0 КБ."
        check(f"в вопросе {of}: превышение в карточке и разборе — {over}", st["phase"] == "summarized"
              and all((line in x) if over else ("Выгружено больше" not in x) for x in (b.zeus_cards(), summary)),
              (st, r.stdout))


def test_over_text():
    chats = [{"messages": 5, "bytes": 4100}, {"messages": None, "bytes": None}]
    for st, want, why in (
            ({"chat_messages": [5, 900], "chat_bytes": [4900, 9_000_000]}, "", "чат без числа и рост внутри 5 КБ — не превышение"),
            ({"chat_messages": [7, 900], "chat_bytes": [4100, 9]}, "Выгружено больше, чем было в вопросе: сообщений 7 вместо 5 "
             "(по 1 из 2 чатов, у остальных было неизвестно).", "только чаты с известным числом"),
            ({}, "", "этап начат до обновления: размеров чатов нет")):
        check(f"превышение: {why}", ASK.over_text(chats, st) == want, ASK.over_text(chats, st))


def test_chat_number_over_999():
    check("чат № 1000: выгрузка узнаётся и удаляется, ссылка пункта разбирается", READ.RAW_RE.fullmatch(READ.raw_name(1000))
          and re.search(READ.CHAT_REF_RE, "срок | чат 1000, #5, 2026-10-18"))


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
