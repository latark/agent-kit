"""Цена обвязки в своде недели (metis-0112): сколько стоит сама система против продуктов.

Источник — транскрипты ~/.claude/projects, разбор и цены — taskcost.py (`pantheon task cost --week`): только числа, id и
имена, без текста. Их гигабайты, поэтому считает только команда `pantheon metrics summary`, а не плановый проход:
в файле недели вместо чисел — отсылка к команде. Обвязка — направление M.CORE_DIRECTION; окна и папки без направления
идут отдельной частью: чьи они, по транскрипту не видно.

Не прочитано, не уложилось в LIMIT, нет реестра направлений — «нет данных», а не 0.
"""
import os
import tomllib

NO_DATA = "нет данных"
LIMIT = 600  # с на все чтения; тот же предел у планового подсчёта стоимости (taskcli.cost_pass)
SKIPPED = "в файле недели не считается: транскрипты читает только команда `pantheon metrics summary`"


def directions(pantheon):
    """Записи [[direction]] реестра; None — реестр не прочитан: без него расход по направлениям не разложить."""
    try:
        with open(os.path.join(pantheon, "directions.toml"), "rb") as fh:
            dirs = tomllib.load(fh).get("direction")
    except (OSError, ValueError):
        return None
    return [d for d in dirs if isinstance(d, dict)] if isinstance(dirs, list) and dirs else None


def wrap(C, ctx, tasks, w0, core):
    """→ {"core": Sum, "products": Sum, "outside": Sum, "denied": N} за неделю или строка — почему данных нет."""
    dirs = directions(ctx.pantheon)
    if dirs is None:
        return "реестр направлений не прочитан"
    try:
        by, denied = C.week_cost(ctx, tasks, dirs, (ctx.t - w0) / C.DAY, LIMIT)
    except C.TooLate:
        return f"транскрипты не прочитаны за {LIMIT} с"
    if not by:
        return "сообщений в транскриптах за неделю не нашлось"
    out = {"core": C.Sum(), "products": C.Sum(), "outside": C.Sum(), "denied": denied}
    for name, s in by.items():
        out["core" if name == core else "outside" if name == C.OUTSIDE else "products"].merge(s)
    return out


def collect(C, ctx, tasks, w0, core):
    return {"wrap": wrap(C, ctx, tasks, w0, core)}


def _share(C, part, whole):
    text = f"{C.num(part.total())} токенов, {C.usd(part)}" if part.models else "расхода не было"
    return text + (f" ({round(100 * part.dollars() / whole)}%)" if part.models and whole else "")


def wrap_lines(C, w, core):
    if isinstance(w, str):
        return [f"- Цена обвязки: {NO_DATA} — {w}"]
    parts = [w[k] for k in ("core", "products", "outside")]
    whole = sum(p.dollars() for p in parts)
    out = [f"- Цена обвязки ({core}): {_share(C, parts[0], whole)}",
           f"- Продуктовые направления вместе: {_share(C, parts[1], whole)}",
           f"- Вне направлений (окна и папки без направления): {_share(C, parts[2], whole)}"]
    return out + [f"- Число неполное: {x}" for x in [C.denied_line(w["denied"])] if x]


def section(C, res, core):
    """res — {"wrap": …} или None: свод собран без транскриптов."""
    lines = ["## Цена обвязки за неделю (metis-0112)", ""]
    if res is None:
        return lines + [f"- {SKIPPED}", ""]
    return lines + ["$ — " + C.note() + ".", "", *wrap_lines(C, res["wrap"], core), ""]
