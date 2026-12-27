"""Давление памяти macOS за неделю (metis-1611) — из STATE/swap.jsonl: дежурный планового прохода пишет туда замер
каждый проход и держит 15 дней (lib/watch.py swap). Поле pressure: 1 норма, 2 предупреждение, 4 критично, null — не
прочиталось. Второго журнала нет.

Доля времени — доля замеров: проходы идут через равные промежутки; пока Mac спит, замеров нет.
Нет замеров с уровнем — «нет данных», а не 0.
"""
import json
import os

NO_DATA = "нет данных"


def levels(state, w0, t):
    """Уровни давления замеров недели; строка без уровня (старая или «не прочиталось») и кривая — не в счёт."""
    out = []
    try:
        with open(os.path.join(state, "swap.jsonl"), encoding="utf-8", errors="replace") as fh:
            lines = fh.read().splitlines()
    except OSError:
        return out
    for line in lines:
        try:
            r = json.loads(line)
            if w0 <= r["t"] <= t and r["pressure"] in (1, 2, 4):
                out.append(r["pressure"])
        except (ValueError, KeyError, TypeError):
            continue
    return out


def section(found):
    """Строки раздела свода по результату levels()."""
    if found:
        pct = lambda n: f"{round(100 * n / len(found))}%"
        warn, crit = found.count(2), found.count(4)
        share = (f"{pct(warn + crit)} (предупреждение {pct(warn)}, критично {pct(crit)}; замеров {len(found)}, "
                 "время сна Mac не в счёт)")
    else:
        share = NO_DATA
    return ["## Нагрузка Mac за неделю (metis-1611)", "", f"- Доля времени под давлением памяти: {share}", ""]
