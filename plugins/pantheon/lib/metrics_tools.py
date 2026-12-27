"""Петли и ошибки инструментов по ролям за неделю (metis-1612) — из транскриптов ~/.claude/projects.

Считаются блоки tool_use (вызов) и tool_result (итог, is_error). Роль — как в pantheon usage: основная сессия — запись
agent-setting, субагент — agentType из meta.json.
Ошибка — is_error у итога; доля — от вызовов, у которых итог есть (отказ guard и прерывание — тоже ошибки).
Петля — серия из LOOP_MIN и более одинаковых вызовов подряд в одном транскрипте (то есть у одного агента): то же имя
инструмента и тот же вход. Вход сравнивается по хешу в памяти; в свод и файлы идут только счётчики.
Файлы с mtime раньше начала недели не читаются. Транскриптов — гигабайты, поэтому считает только команда
`pantheon metrics summary`; в файле недели, который пишет плановый проход, вместо таблицы — отсылка к команде.
"""
import glob
import hashlib
import json
import os
from collections import defaultdict
from datetime import datetime

LOOP_MIN = 2
NO_ROLE = "без роли"
NO_TYPE = "субагент без типа"
SKIPPED = "В файле недели не считается: транскрипты читает только команда `pantheon metrics summary`."


def _records(data):
    """Разобранные строки транскрипта, где есть вызов или итог инструмента; кривая строка — мимо."""
    for raw in data.split(b"\n"):
        if b'"tool_use"' not in raw and b'"tool_result"' not in raw:
            continue
        try:
            d = json.loads(raw)
            at = datetime.fromisoformat(d["timestamp"].replace("Z", "+00:00")).timestamp()
            blocks = d["message"]["content"]
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
        if isinstance(blocks, list):
            yield d.get("type"), at, [b for b in blocks if isinstance(b, dict)]


def week(projects, w0, t, usage):
    """{"roles": {роль: {calls, known, errors, loops}}, "files": прочитано, "skipped": недоступно}.
    usage — scripts/usage.py (main_role, sub_role)."""
    roles = defaultdict(lambda: {"calls": 0, "known": 0, "errors": 0, "loops": 0})
    seen, done = set(), set()  # id вызовов и итогов: продолженная сессия копирует историю в новый файл
    files = skipped = 0
    for path in sorted(glob.glob(os.path.join(glob.escape(projects), "**", "*.jsonl"), recursive=True)):
        try:
            if os.path.getmtime(path) < w0:
                continue
            with open(path, "rb") as fh:
                data = fh.read()
            files += 1
            if b'"tool_use"' not in data:
                continue
            if "/subagents/" in path:
                role = usage.sub_role(path) or NO_TYPE
            else:
                role = usage.main_role(path) or NO_ROLE
        except OSError:
            skipped += 1
            continue
        mine = set()  # вызовы этого файла, ещё без итога
        prev, n = None, 0
        for kind, at, blocks in _records(data):
            if not w0 <= at <= t:
                continue
            for b in blocks:
                if kind == "assistant" and b.get("type") == "tool_use" and b.get("id") not in seen:
                    seen.add(b.get("id"))
                    mine.add(b.get("id"))
                    text = json.dumps([b.get("name"), b.get("input")], sort_keys=True, ensure_ascii=False)
                    key = hashlib.sha256(text.encode("utf-8", "replace")).digest()
                    n = n + 1 if key == prev else 1
                    prev = key
                    roles[role]["calls"] += 1
                    roles[role]["loops"] += n == LOOP_MIN  # серия считается один раз, когда дошла до порога
                elif kind == "user" and b.get("type") == "tool_result":
                    use = b.get("tool_use_id")
                    if use in mine and use not in done:
                        done.add(use)
                        roles[role]["known"] += 1
                        roles[role]["errors"] += b.get("is_error") is True
    return {"roles": dict(roles), "files": files, "skipped": skipped}


def section(found):
    """Строки раздела свода по результату week(); None — свод собран без транскриптов."""
    head = ["## Петли и ошибки инструментов по ролям за неделю (metis-1612)", ""]
    if found is None:
        return [*head, SKIPPED, ""]
    lost = [f"Недоступных транскриптов: {found['skipped']} — они не посчитаны.", ""] if found["skipped"] else []
    if not found["roles"]:
        return [*head, "Нет данных: в транскриптах за неделю нет вызовов инструментов.", "", *lost]
    rows = []
    for name, r in sorted(found["roles"].items()):
        errors = f"{round(100 * r['errors'] / r['known'])}% ({r['errors']} из {r['known']})" if r["known"] else "нет данных"
        rows.append(f"| {name.replace('|', '/')} | {r['calls']} | {errors} | {r['loops']} |")
    return [*head, f"Петля — {LOOP_MIN} и более одинаковых вызовов подряд у одного агента.", "",
            "| роль | вызовов | ошибок инструментов | петель |", "|---|---|---|---|", *rows, "", *lost]
