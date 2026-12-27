"""Части свода недели (metrics.py): время до принятия (metis-0389) и действия владельца (metis-1055).

Время до принятия — p50 и p90 часов от взятия до закрытия принятых задач. «Ждёт владельца» — по журналу уведомлений
STATE/notify-log.jsonl: от первого показа вопроса задачи до ответа или закрытия цикла; «работа» — остальное. Задача,
взятая раньше первой строки журнала или с циклом без времени показа, в деление не идёт; журнала нет — «нет данных».

Действия владельца за неделю: «вход», «необратимое», «прочее» (цель «прочего» — 0). Считаются:
- строки owner-log/*-approve.log (Touch ID) — «вход»;
- его ответы по задачам (pantheon owner_acts: доска и окно вопросов Зевса) — класс по тексту вопроса или заголовку;
- команды ему в alerts.md («запустить `…`», «выполните `…`», «`! …`») в строках, что идут владельцу, одна команда — раз.
Журнал владельца не читается — «нет данных», а не нули. Из журнала в свод идут только числа и id задач.
"""
import glob
import json
import math
import os
import re
from datetime import datetime

CLASSES = ("вход", "необратимое", "прочее")
ENTRY_RE = re.compile(r"oauth|authori[sz]e|капч|captcha|оплат|touch ?id|залогин|\bвойти\b|\bвойдите\b|"
                      r"\bвход(?:а|е|у|ом)?\b|\blogin\b|\bsudo\b|парол", re.I)
IRREVERSIBLE_RE = re.compile(r"отправ|опубликов|выклад|выложить|деплой|deploy|удал|\bв прод\b|боев", re.I)
COMMAND_RE = re.compile(r"\b(?:запусти(?:ть|те)?|выполни(?:ть|те)?)\s*:?\s*`(?:!\s*)?([^`]+)`|`!\s+([^`]+)`", re.I)
ALERT_RE = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}) · ([^·]*) · (.*)$")
SAME_ACT = 60  # ответ и перенос карточки той же задачи в пределах минуты — одно действие


def _ts(value):
    try:
        return datetime.fromisoformat(str(value)).timestamp()
    except ValueError:
        return None


def _records(path):
    """Строки JSONL; битые пропускаются. Ошибку открытия видит вызывающий: «не прочитал» — не «пусто»."""
    out = []
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if isinstance(rec, dict):
                out.append(rec)
    return out


# --- время до принятия ---------------------------------------------------------------------------------------------

def waits(log_path):
    """→ (время первой строки журнала, {id: [(начало, конец), …]}, {id: [конец, …]}) — когда задача ждала владельца и
    циклы без начала; None — журнала нет. Закрытие без строки показа берёт начало из своего поля shown: это время
    последнего показа, то есть нижняя граница ожидания. Нет и его — начало неизвестно."""
    try:
        records = _records(log_path)
    except OSError:
        return None
    since, opened, out, unknown = None, {}, {}, {}
    for rec in records:
        t, tid = _ts(rec.get("time")), rec.get("id")
        if t is None or not isinstance(tid, str):
            continue
        since = t if since is None else min(since, t)
        if not rec.get("outcome"):
            opened.setdefault(tid, t)
            continue
        start = opened.pop(tid) if tid in opened else _ts(rec.get("shown"))
        end = (_ts(rec.get("answered")) if rec.get("answered") else None) or t
        if start is None:
            unknown.setdefault(tid, []).append(end)
        elif end > start:
            out.setdefault(tid, []).append((start, end))
    for tid, start in opened.items():  # вопрос ещё открыт: ждёт до конца задачи
        out.setdefault(tid, []).append((start, math.inf))
    return None if since is None else (since, out, unknown)


def split(row, log):
    """(часы работы, часы ожидания владельца) задачи или None — данных об ожидании нет."""
    a, b = _ts(row.get("start_at")), _ts(row.get("closed_at"))
    if log is None or a is None or b is None or a < log[0] or not isinstance(row.get("hours"), (int, float)):
        return None
    if any(end > a for end in log[2].get(row.get("id"), [])):  # цикл без начала закрыт после взятия: не ноль
        return None
    wait = sum(max(0, min(b, end) - max(a, start)) for start, end in log[1].get(row.get("id"), [])) / 3600
    wait = min(wait, row["hours"])
    return row["hours"] - wait, wait


def percentile(values, p):
    """Ближайший ранг; пусто — None."""
    v = sorted(values)
    return v[max(0, math.ceil(p * len(v) / 100) - 1)] if v else None


def time_table(accepted_by_week, log, few):
    head = ["неделя", "принято", "всего p50, ч", "всего p90, ч", "работа p50, ч", "работа p90, ч",
            "ждёт владельца p50, ч", "ждёт владельца p90, ч", "примечание"]
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for week, rows in sorted(accepted_by_week.items()):
        total = [r["hours"] for r in rows if isinstance(r.get("hours"), (int, float))]
        parts = [s for s in (split(r, log) for r in rows) if s]
        cells = []
        for values in (total, [p[0] for p in parts], [p[1] for p in parts]):
            for p in (50, 90):
                v = percentile(values, p)
                cells.append("нет данных" if v is None else f"{v:.1f}")
        note = ["мало данных"] if len(rows) < few else []
        if len(parts) < len(rows):
            note.append(f"ожидание известно у {len(parts)} из {len(rows)}")
        lines.append("| " + " | ".join([week, str(len(rows)), *cells, ", ".join(note) or "—"]) + " |")
    return "\n".join(lines)


# --- действия владельца --------------------------------------------------------------------------------------------

def classify(text):
    if ENTRY_RE.search(text):
        return "вход"
    return "необратимое" if IRREVERSIBLE_RE.search(text) else "прочее"


def _approvals(log_dir, week):
    """Подтверждения Touch ID: (класс, что, источник)."""
    for path in sorted(glob.glob(os.path.join(glob.escape(log_dir), "*-approve.log"))):
        with open(path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if week(_ts((line.split() or [""])[0])):
                    yield "вход", "Touch ID", os.path.basename(path)


def _questions(log_dir):
    try:
        records = _records(os.path.join(log_dir, "board.jsonl"))
    except FileNotFoundError:
        return {}
    return {r["id"]: r["question"] for r in records if isinstance(r.get("id"), str) and isinstance(r.get("question"), str)}


def _answers(log_dir, acts, titles, week):
    questions = _questions(log_dir)
    for tid, times in sorted(acts.items()):
        last = None
        for t in sorted(times):
            if week(t) and (last is None or t - last > SAME_ACT):
                yield classify(questions.get(tid) or titles.get(tid) or ""), "ответ по задаче", tid
                last = t


def _commands(alerts_path, to_owner, week):
    seen = set()
    try:
        with open(alerts_path, encoding="utf-8", errors="replace") as fh:
            lines = fh.read().split("\n")
    except FileNotFoundError:
        return
    for n, line in enumerate(lines, 1):
        m = ALERT_RE.match(line)
        if not m or not week(_ts(m.group(1))) or not to_owner(m.group(3), m.group(2)):
            continue
        for found in COMMAND_RE.finditer(m.group(3)):
            command = " ".join((found.group(1) or found.group(2)).split())
            if command not in seen:
                seen.add(command)
                yield classify(m.group(3)), f"команда `{command[:80]}`", f"alerts.md:{n}"


def _readable(path):
    """Файла нет — в порядке; есть, но не открывается — OSError."""
    try:
        with open(path, "rb"):
            pass
    except FileNotFoundError:
        pass


def owner_actions(log_dir, alerts_path, acts, titles, to_owner, since, until):
    """→ {класс: [(что, источник), …]} со всеми тремя классами; None — журнал владельца не прочитан.
    acts — {id: [время ответа]}, to_owner(текст, кто) — идёт ли строка alerts.md владельцу."""
    week = lambda t: t is not None and since <= t <= until
    out = {c: [] for c in CLASSES}
    try:
        os.listdir(log_dir)  # нет папки или нет прав — не «ноль действий»
        _readable(os.path.join(log_dir, "zeus.md"))  # его читает owner_acts и ошибку открытия глотает
        found = [*_approvals(log_dir, week), *_answers(log_dir, acts, titles, week),
                 *_commands(alerts_path, to_owner, week)]
    except OSError:
        return None
    for cls, what, source in found:
        out[cls].append((what, source))
    return out


def owner_section(actions):
    lines = ["## Действия владельца за неделю (metis-1055)", "",
             "Touch ID, ответы по задачам и команды ему из alerts.md. «Вход» и «необратимое» — по делу владельца; "
             "цель «прочего» — 0.", ""]
    if actions is None:
        return lines + ["нет данных: журнал владельца не прочитан", ""]
    lines += [f"- «{c}»: {len(actions[c])}" for c in CLASSES]
    if actions["прочее"]:
        lines += ["", "Прочее поимённо:", ""] + [f"- {what} — {source}" for what, source in actions["прочее"]]
    return lines + [""]
