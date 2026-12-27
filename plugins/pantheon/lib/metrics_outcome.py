"""Исходы задач недели (metis-0112): сколько принято без владельца, чем его дёргали, сколько попыток и во что обошлось.

Источники — уже записанное, новых служб нет: принятые задачи недели из metrics/tasks.jsonl (отбор и поля — metrics.py),
темы ответов владельца — раздел «Действия владельца» (metrics_owner.py). Попытка — круг argus: один проверенный head.

Нет источника — «нет данных», а не 0. Журнал доски владельца (STATE/owner-log/board.jsonl) не открылся — вмешательства
неизвестны, хотя в строках учёта стоят нули.
"""
import os
from collections import Counter
from statistics import mean, median

NO_DATA = "нет данных"
# Строка учёта знает только доску: 100 % без этой оговорки читались бы как «владельца не дёргали вовсе»
BOARD_ONLY = ("Вмешательства — только с доски (ответ, заметка, перенос карточки); слова владельца в чате и Touch ID "
              f"по задачам — {NO_DATA}: с задачей не связаны.")
REASONS = (("owner_answers", "ответ на вопрос"), ("owner_notes", "заметка"), ("owner_moves", "перенос карточки"),
           ("owner_returns", "из них возврат назад"))


def owner_known(state):
    return os.access(os.path.join(state, "owner-log", "board.jsonl"), os.R_OK)


def alone(rows, known):
    """Доля принятых задач, где владелец не ответил, не оставил заметку и не двигал карточку."""
    if not rows or not known:
        return NO_DATA
    n = sum(1 for r in rows if not any(r.get(k) for k, _ in REASONS))
    return f"{round(100 * n / len(rows))}% ({n} из {len(rows)} принятых)"


def reasons(rows, known, owner):
    """Чем дёргали: число задач с каждым видом вмешательства и темы всех ответов недели (owner — metrics_owner)."""
    if not rows or not known:
        return NO_DATA
    count = {label: sum(1 for r in rows if r.get(k)) for k, label in REASONS}
    text = ", ".join(f"{label} — {n}" for label, n in count.items() if n) or "вмешательств не было"
    if owner is None:
        return f"{text}; темы ответов: {NO_DATA}"
    topics = Counter(cls for cls, acts in owner.items() for what, _ in acts if what == "ответ по задаче")
    return f"{text}; темы ответов недели: " + (", ".join(f"«{c}» — {n}" for c, n in topics.items()) or "ответов не было")


def attempts(rows):
    seen = [(r["argus_rounds"], r["id"]) for r in rows if r.get("argus_rounds")]
    if not seen:
        return NO_DATA
    top, tid = max(seen)
    return f"в среднем {mean(n for n, _ in seen):.1f}, больше всего {top} ({tid}); известно у {len(seen)} из {len(rows)}"


def price(rows):
    """Разработчик и argus всех кругов; задача без найденного расхода в среднее не идёт."""
    usd = [r["usd"] for r in rows if r.get("tokens_total") and r.get("usd")]
    if not usd:
        return NO_DATA
    return (f"в среднем ≈ ${mean(usd):.2f}, медиана ${median(usd):.2f}; расход найден у {len(usd)} из {len(rows)} "
            "(эквивалент цен API, а не списание)")


def section(rows, known, owner, few):
    """rows — принятые задачи недели, known — owner_known, few — порог «мало данных» учёта."""
    note = f" Принятых меньше {few} — мало данных, доли случайны." if len(rows) < few else ""
    return ["## Исходы задач за неделю (metis-0112)", "",
            "По принятым задачам. Попытка — круг argus: один проверенный head." + note, BOARD_ONLY, "",
            f"- Без вмешательства владельца: {alone(rows, known)}",
            f"- Причины эскалаций (задач): {reasons(rows, known, owner)}",
            f"- Попыток на задачу: {attempts(rows)}",
            f"- Цена принятой задачи: {price(rows)}", ""]
