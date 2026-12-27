"""Цена обвязки и расход простоя в своде недели (metis-0112): сколько стоит сама система против продуктов.

Источник — транскрипты ~/.claude/projects, разбор и цены — taskcost.py (`pantheon task cost --week`): только числа, id и
имена, без текста. Их гигабайты, поэтому считает только команда `pantheon metrics summary`, а не плановый проход:
в файле недели вместо чисел — отсылка к команде. Обвязка — направление M.CORE_DIRECTION; окна и папки без направления
идут отдельной частью: чьи они, по транскрипту не видно.

Расход простоя — четыре вида работы, которую владелец не просил, по основным транскриптам (не субагентов):
- сжатие в простое — запись compact_boundary с trigger auto через IDLE_GAP и больше после последнего сообщения. Самого
  вызова сжатия в транскрипте нет: известны число и размер сжатого контекста, $ — «нет данных»;
- сообщения сессий и расписание — ходы, начатые сообщением другого окна или задачей по расписанию (turnOrigin peer и
  scheduled), расход — все сообщения модели до следующего хода. Отчёт субагента (handback) — не сообщение сессии;
  сообщение, пришедшее посреди хода, своего хода не начинает и не считается;
- проверки /goal — вложения goal_status без sentinel (sentinel — постановка цели). Расход проверяющей модели не пишется.

Не прочитано, не уложилось в LIMIT, нет реестра направлений — «нет данных», а не 0.
"""
import os
import re
import time
import tomllib
from collections import Counter

NO_DATA = "нет данных"
LIMIT = 600  # с на все чтения; тот же предел у планового подсчёта стоимости (taskcli.cost_pass)
# Сжатие посреди работы идёт в пределах 5 мин после сообщения, в простое — через 30–60 мин; между ними пусто
# (транскрипты за 14 дней до 27.12.2026)
IDLE_GAP = 5 * 60
SPOKEN_RE = re.compile(rb'"type":\s*"(?:user|assistant)"')
KINDS = {"peer": "сообщения сессий", "scheduled": "расписание"}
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


def turn_kind(d):
    """Чем начат ход: "peer", "scheduled", "" (другое); None — запись user хода не начинает."""
    origin = d["origin"] if isinstance(d.get("origin"), dict) else {}
    kind = d.get("turnOrigin") or origin.get("kind")
    if d.get("isCompactSummary") or d.get("toolUseResult"):  # сводка сжатия и вывод инструмента — посреди хода
        return None
    if not (origin or d.get("promptSource")):  # спутник хода: напоминание, вложение; старый формат — просто текст
        return None if kind or d.get("isMeta") else ""
    return kind if kind in KINDS and not origin.get("handback") else ""


class Idle:
    """Счётчики простоя; одна запись, скопированная в продолженную сессию, — один раз (uuid, message.id)."""

    def __init__(self, C, epoch, w0, t):
        self.C, self.epoch, self.week = C, epoch, lambda at: at is not None and w0 <= at <= t
        self.count, self.context, self.seen, self.spent, self.messages = Counter(), 0, set(), {}, 0

    def once(self, d, what):
        if self.week(self.epoch(d.get("timestamp"))) and d.get("uuid") not in self.seen:
            self.seen.add(d.get("uuid"))
            self.count[what] += 1
            return True
        return False

    def compact(self, d, before):
        meta, a, b = d.get("compactMetadata"), self.epoch(d.get("timestamp")), self.epoch(before.get("timestamp"))
        if isinstance(meta, dict) and meta.get("trigger") == "auto" and a and b and a - b >= IDLE_GAP \
                and self.once(d, "compact"):
            self.context += meta.get("preTokens") or 0

    def answer(self, d, kind):
        m = d.get("message")
        u = m.get("usage") if isinstance(m, dict) else None
        if isinstance(u, dict) and self.week(self.epoch(d.get("timestamp"))):
            key = m.get("id") or d.get("requestId")
            self.messages += 1
            first = self.spent.get(key)
            self.spent[key] = (first[0] if first else kind, m, u, d)

    def read(self, files, path):
        kind, before = "", b""
        for raw in files.raw(path):
            spoken = SPOKEN_RE.search(raw)
            if not spoken and not any(w in raw for w in (b'"compact_boundary"', b'"goal_status"')):
                continue
            if spoken and b'"assistant"' not in raw and b'"tool_result"' in raw:  # вывод инструмента: только время
                before = raw
                continue
            d = files.parse(raw)
            if d.get("type") == "user":
                new = turn_kind(d)
                kind = kind if new is None else new
                if new:
                    self.once(d, new)
            elif d.get("type") == "assistant":
                self.answer(d, kind)
            elif d.get("subtype") == "compact_boundary":
                self.compact(d, files.parse(before))
            elif isinstance(d.get("attachment"), dict) and d["attachment"].get("type") == "goal_status" \
                    and not d["attachment"].get("sentinel"):
                self.once(d, "goal")
            before = raw if spoken else before

    def result(self, denied):
        sums = {k: self.C.Sum() for k in KINDS}
        for kind, m, u, d in self.spent.values():
            if kind in sums:
                sums[kind].add(m, u, d)
        return {"count": self.count, "context": self.context, "sums": sums, "denied": denied}


def idle(C, ctx, w0, epoch):
    """→ счётчики Idle.result или строка — почему данных нет."""
    try:
        files = C.Files(ctx.projects, w0, time.monotonic() + LIMIT)
        got = Idle(C, epoch, w0, ctx.t)
        for paths in files.mains.values():
            for p in paths:
                got.read(files, p)
    except C.TooLate:
        return f"транскрипты не прочитаны за {LIMIT} с"
    return got.result(files.denied) if got.messages else "сообщений в транскриптах за неделю не нашлось"


def idle_lines(C, res):
    names = ("Сжатие в простое", "Сообщения сессий", "Проверки /goal", "Расписание")
    if isinstance(res, str):
        return [f"- {n}: {NO_DATA} — {res}" for n in names]
    n, turns = res["count"], lambda k: f"ходов {res['count'][k]}, {_share(C, res['sums'][k], 0)}"
    out = [f"- {names[0]}: {n['compact']} раз, сжато контекста {C.num(res['context'])} токенов; $ — {NO_DATA}: расход "
           "сжатия в транскрипт не пишется",
           f"- {names[1]}: {turns('peer')}",
           f"- {names[2]}: {n['goal']}; $ — {NO_DATA}: расход проверяющей модели в транскрипт не пишется",
           f"- {names[3]}: {turns('scheduled')}; запуски `claude -p` планового прохода — {NO_DATA}: от ручных не отличить"]
    return out + [f"- Простой, число неполное: {x}" for x in [C.denied_line(res["denied"])] if x]


def collect(C, ctx, tasks, w0, core):
    return {"wrap": wrap(C, ctx, tasks, w0, core), "idle": idle(C, ctx, w0, C.M.epoch)}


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
    """res — {"wrap": …, "idle": …} или None: свод собран без транскриптов."""
    lines = ["## Цена обвязки за неделю (metis-0112)", ""]
    if res is None:
        return lines + [f"- {SKIPPED}; расход простоя — там же", ""]
    return lines + ["$ — " + C.note() + ".", "", *wrap_lines(C, res["wrap"], core), "",
                    "## Расход простоя за неделю (metis-0112)", "",
                    "Работа, которую владелец не просил: по основным окнам, без субагентов.", "",
                    *idle_lines(C, res["idle"]), ""]
