"""Петли и ошибки инструментов по ролям за неделю (metis-1612) — из событий OTel Claude Code claude_code.tool_result.

Журнал — STATE/otel/*.jsonl, строка — OTLP JSON логов ({"resourceLogs": [...]}, так пишет file exporter
OpenTelemetry Collector). Телеметрию окон ролей этот модуль не включает и журнал не пишет: нет событий — «нет данных».

Роль — атрибут pantheon.role (OTEL_RESOURCE_ATTRIBUTES окна), без него «без роли».
Ошибка — success=false; доля — от вызовов, у которых success записан.
Петля — серия из LOOP_MIN и более одинаковых вызовов подряд у одного агента одной сессии: то же имя инструмента и тот же
вход (tool_input или tool_parameters, их даёт только OTEL_LOG_TOOL_DETAILS=1; без входа петли — «нет данных»).
Вход вызова только сравнивается в памяти и в свод не попадает.
"""
import glob
import json
import os
from collections import defaultdict
from datetime import datetime

LOOP_MIN = 2
NO_ROLE = "без роли"


def _attrs(items):
    """Атрибуты OTLP [{key, value: {stringValue|boolValue|intValue|…}}] → {ключ: значение}."""
    out = {}
    for a in items or []:
        if isinstance(a, dict) and isinstance(a.get("value"), dict) and a["value"]:
            out[a.get("key")] = next(iter(a["value"].values()))
    return out


def _when(record, attrs):
    try:
        if record.get("timeUnixNano"):
            return int(record["timeUnixNano"]) / 1e9
        return datetime.fromisoformat(str(attrs.get("event.timestamp")).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return None


def _records(line):
    """(атрибуты ресурса и записи вместе, запись) из строки журнала; кривая строка — ничего."""
    try:
        for res in json.loads(line)["resourceLogs"]:
            common = _attrs((res.get("resource") or {}).get("attributes"))
            for scope in res.get("scopeLogs") or []:
                for rec in scope.get("logRecords") or []:
                    yield {**common, **_attrs(rec.get("attributes"))}, rec
    except (ValueError, KeyError, TypeError, AttributeError):
        return


def calls(state, w0, t):
    """Вызовы инструментов недели по порядку."""
    out = []
    for path in glob.glob(os.path.join(glob.escape(state), "otel", "*.jsonl")):
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    for a, rec in _records(line):
                        at = _when(rec, a)
                        if a.get("event.name") != "tool_result" or at is None or not w0 <= at <= t:
                            continue
                        arg = a.get("tool_input") or a.get("tool_parameters")
                        seq = str(a.get("event.sequence"))
                        out.append({"at": at, "seq": int(seq) if seq.isdigit() else 0,
                                    "agent": (str(a.get("session.id")), str(a.get("agent_id") or "")),
                                    "role": str(a.get("pantheon.role") or NO_ROLE),
                                    "ok": {"true": True, "false": False}.get(str(a.get("success")).lower()),
                                    "call": (str(a.get("tool_name")), str(arg)) if arg else None})
        except OSError:
            continue
    return sorted(out, key=lambda c: (c["at"], c["seq"]))


def by_role(found):
    """{роль: {calls, known, errors, inputs, loops}} по результату calls()."""
    out = defaultdict(lambda: {"calls": 0, "known": 0, "errors": 0, "inputs": 0, "loops": 0})
    run = {}  # агент → (роль, вызов, длина серии)
    for c in found:
        r = out[c["role"]]
        r["calls"] += 1
        r["known"] += c["ok"] is not None
        r["errors"] += c["ok"] is False
        r["inputs"] += c["call"] is not None
        key = (c["role"], c["call"])
        prev = run.get(c["agent"])
        n = prev[1] + 1 if c["call"] and prev and prev[0] == key else 1
        run[c["agent"]] = (key, n)
        r["loops"] += n == LOOP_MIN  # серия считается один раз, когда дошла до порога
    return dict(out)


def section(roles):
    """Строки раздела свода по результату by_role()."""
    head = ["## Петли и ошибки инструментов по ролям за неделю (metis-1612)", ""]
    if not roles:
        return [*head, "Нет данных OTel: в журнале нет событий вызовов инструментов за неделю.", ""]
    rows = []
    for name, r in sorted(roles.items()):
        errors = f"{round(100 * r['errors'] / r['known'])}% ({r['errors']} из {r['known']})" if r["known"] else "нет данных"
        loops = str(r["loops"]) if r["inputs"] else "нет данных"
        rows.append(f"| {name.replace('|', '/')} | {r['calls']} | {errors} | {loops} |")
    return [*head, f"Петля — {LOOP_MIN} и более одинаковых вызовов подряд у одного агента.", "",
            "| роль | вызовов | ошибок инструментов | петель |", "|---|---|---|---|", *rows, ""]
