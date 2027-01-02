"""Сводные строки дежурного в alerts.md (metis-1025): несколько событий одного прохода — одна строка. Только разбор и
тексты; тревоги и отметки ставит watch.py. Просрочки задач — packdue.tell_overdue."""
import json

DAY = 86400
SWAP_EVERY = 7 * DAY  # событие swap_over срабатывает каждый день — о нём напоминаем не чаще (ключ "swap-<день>")


def _swap(keys):
    return any(str(k).startswith("swap-") for k in keys)


def revisit_quiet(last, cur, t):
    """Уже напоминали: сроки и события строки те же, а среди сработавшего (cur[3]) нет нового (metis-0231). Новый день
    swap_over — новое только через SWAP_EVERY после прошлого напоминания о swap."""
    try:
        old = json.loads(last["cfg"])
        if old[:3] != cur[:3]:
            return False
        new = set(cur[3]) - set(old[3])
        told = last.get("swap") or (last["t"] if _swap(old[3]) else 0)
        return not new or (all(str(k).startswith("swap-") for k in new) and 0 <= t - told < SWAP_EVERY)
    except (KeyError, IndexError, TypeError, ValueError):
        return False


def revisit_mark(last, cfg, t):
    """Запись revisits-sent.json после напоминания; "swap" — когда в последний раз напоминали о swap."""
    swap = t if _swap(json.loads(cfg)[3]) else last.get("swap") if isinstance(last, dict) else None
    return {"cfg": cfg, "t": t, **({"swap": swap} if swap else {})}


def revisit_line(told):
    """told — [(id, причины, что, мерить, кто готовит)]; одна строка на проход, id — в начале (срез 300 знаков у Зевса)."""
    if len(told) == 1:
        rid, why, what, measure, owner = told[0]
        return (f"пора пересмотреть {rid} ({why}): {what} — мерить: {measure}; итог готовит: {owner}; "
                "закрыть строку или перенести срок в revisits.toml")
    return (f"пересмотры ({len(told)}): {', '.join(r[0] for r in told)} — "
            + "; ".join(f"пора пересмотреть {rid} ({why}): {str(what)[:120]}" for rid, why, what, _, _ in told)
            + " — что мерить и кто готовит итог: revisits.toml; там же закрыть строку или перенести срок")


def stale_line(rows):
    """rows — [(имя, было, стало, окно)] окон со старой сборкой."""
    why = "исключения песочницы, запреты или правила окна {} сменились, на ходу сессия их не берёт"
    if len(rows) == 1:
        name, was, cur, win = rows[0]
        return (f"Зевсу: перезапустить {name} — окно поднято со сборкой {was}, текущая {cur} ({why.format(win)}). "
                f"Сохраниться и подняться заново: попроси окно `pantheon saved`, затем pantheon stop {name} и "
                f"pantheon resume {name}")
    return (f"Зевсу: перезапустить {', '.join(r[0] for r in rows)} — окна подняты со старой сборкой "
            f"({why.format('этих имён')}): "
            + "; ".join(f"{name} — со сборкой {was}, текущая {cur}" for name, was, cur, _ in rows)
            + ". Сохраниться и подняться заново, по каждому: попроси окно `pantheon saved`, затем pantheon stop <имя> "
            "и pantheon resume <имя>")
