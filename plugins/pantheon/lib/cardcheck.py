"""Задача без карточки и карточка без задачи (metis-0579, metis-0402 п. 8): проход `pantheon check`.

Доска (tasks.board_sync) сама рисует карточку каждой живой задаче (tasks._live: открытая или изменённая за 7 суток) и
убирает её у ушедших — давно закрытая задача без карточки и есть норма. Здесь ловится то, что доска теряет молча:
- файл в tasks/ без шапки — задачей он не считается и на доску не попадает;
- второй файл с тем же id — карточка достаётся только одному;
- живая задача с исправной шапкой, а карточки нет (доска стоит или не смогла записать);
- карточка с id, у которой нет ни файла задачи, ни заявки (правленую владельцем доска не убирает).
Битую шапку называет «check-problems». Файл и карточка моложе CARD_GRACE не в счёт: доска ещё не прошла.
Тревога — один раз на находку: названные — в STATE/cardcheck.json, ушедшая находка из него выбывает. Карточка без
файла называется, только если видна два прохода подряд (ждущая — там же, с приставкой «wait:»): файл мигает на миг.
id берётся только строкой: список в шапке (`id: [x]`) проход не роняет.

P — модуль pantheon: его ставит pantheon._attach до выполнения файла, поэтому своего `P = …` здесь нет.
"""
import json
import os
import sys

__all__ = ["cards_check"]

CARD_GRACE = 3600
SHOWN = 12
NOT_CARDS = ("Сводка.md", "Проблемы.md", "Хвосты.md")  # как в tasks.board_sync


def _head(T, path):
    """Шапка; {} — файл без шапки; None — не читается."""
    try:
        return T.read(path)[0] or {}
    except (T.HeaderError, OSError, UnicodeDecodeError):
        return None


def _old(path, t):
    try:
        return t - os.path.getmtime(path) > CARD_GRACE
    except OSError:
        return False


def _cards(T):
    """{id: путь карточки доски}; без id — новая карточка владельца, не в счёт."""
    out = {}
    for n in sorted(os.listdir(P.BOARD)):
        p = os.path.join(P.BOARD, n)
        if n.endswith(".md") and not n.startswith((".", "_")) and n not in NOT_CARDS:
            cid = (_head(T, p) or {}).get("id")
            if isinstance(cid, str) and cid:
                out.setdefault(cid, p)
    return out


def _problem(T, p, head, cards, ids, t):
    """(ключ, текст) находки по файлу задачи или None. ids — id → файл, уже встреченные (дополняется)."""
    rel = os.path.relpath(p, P.PANTHEON)
    if not head:
        return "noheader:" + rel, f"{rel} — файл без шапки, карточки нет"
    if head.get("type") not in T.WORK_TYPES or T.check_head(head)[0]:
        return None
    tid = head["id"]
    if tid in ids:
        return "dup:" + rel, f"{rel} — тот же id {tid}, что у {ids[tid]}: карточка одна на двоих"
    ids[tid] = rel
    if tid not in cards and T._live(head, t):
        return "nocard:" + tid, f"{tid} — файл есть, карточки нет"
    return None


def _found(T, t):
    """{ключ: текст находки}."""
    cards = _cards(T)
    out, ids, known = {}, {}, set(T.inbox_items(P.PANTHEON))
    for p in sorted(T.task_files(P.PANTHEON)):
        head = _head(T, p)
        tid = (head or {}).get("id")
        known.add(tid if isinstance(tid, str) and tid else os.path.basename(p)[:-3])  # битый файл — тоже файл: id по имени
        hit = None if head is None else _problem(T, p, head, cards, ids, t)
        if hit and _old(p, t):
            out[hit[0]] = hit[1]
    for cid, p in cards.items():
        if cid not in known and _old(p, t):
            out[f"nofile:{cid}"] = f"карточка «{os.path.basename(p)[:-3]}» — файла задачи {cid} нет"
    return out


def cards_check(T, quiet):
    """quiet (тик) — тревога только о новых находках; руками — предупреждения. Доски нет или это копия (карточки рисует
    только главный Mac, а job check идёт на всех) — молча."""
    try:
        primary = P.load_schedule().get("primary_host")
    except (OSError, ValueError) as e:  # тревогу о расписании даёт тик; остальные проверки check идут дальше
        print(f"предупреждение · сверка карточек пропущена: schedule.toml не читается ({e})", file=sys.stderr)
        return
    if not os.path.isdir(P.BOARD) or (primary and primary != P.host()):
        return
    found = _found(T, P.now())
    if not quiet:
        for text in found.values():
            print(f"внимание · доска: {text}")
        return
    state = P.path("cardcheck.json")
    with P.lock("cardcheck"):
        seen = P.read_json(state, [])
        seen = set(seen) if isinstance(seen, list) else set()
        new = [k for k in found if k not in seen]
        fresh = [k for k in new if not k.startswith("nofile:") or "wait:" + k in seen]
        shown = fresh[:SHOWN]  # остальные — следующим проходом
        waiting = {"wait:" + k for k in new if k.startswith("nofile:") and k not in shown}
        keep = sorted((seen & set(found)) | set(shown) | waiting)
        dry = os.environ.get("PANTHEON_DRYRUN") == "1" and not os.environ.get("PANTHEON_ALERTS_IN_DRYRUN")
        if set(keep) != seen and not dry:  # запись раньше тревоги: сбой записи не даёт тревогу каждый проход
            try:
                os.makedirs(P.STATE, exist_ok=True)
                P.write_atomic(state, json.dumps(keep, ensure_ascii=False))
            except OSError as e:
                print(f"предупреждение · cardcheck.json не записан ({e.strerror or e}) — тревога «без карточки» "
                      "отложена", file=sys.stderr)
                return
        if shown:
            more = len(fresh) - len(shown)
            P.alert("доска и задачи расходятся: " + "; ".join(found[k] for k in shown)
                    + (f"; и ещё {more} (назову следующим проходом)" if more else ""), "check")
