"""Срок хранения журналов слов владельца (COMM-10) — одно правило на уборку и на копии (metis-1028).

Уборка дежурного (watch.py owner_logs) раз в сутки убирает из owner-log/*.md и *.jsonl записи старше DAYS дней, а
журнал, где свежих записей не осталось, удаляет. Копии (logs_backup.py) по тому же правилу отличают уборку от порчи.
Модуль — лист: файлов не трогает, ядро не импортирует.
"""
import json
import re
from datetime import datetime

DAYS = 30
EPOCH = (946684800, 4102444800)  # 2000–2100 годы: число вне их — не время в секундах
ENTRY_HEAD = re.compile(r"^## (\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})(.*)$")


def edge(t):
    """Граница хранения на время t: записи раньше неё уборка убирает. Местное время, как в самих записях."""
    return datetime.fromtimestamp(t - DAYS * 86400).strftime("%Y-%m-%d %H:%M:%S")


def entries(text):
    """Записи .md: [[время, пометка, [строки]]]."""
    out, cur = [], None
    for ln in text.split("\n"):
        m = ENTRY_HEAD.match(ln)
        if m:
            cur = [m.group(1), m.group(2), []]
            out.append(cur)
        elif cur is not None:
            cur[2].append(ln)
    return out


def json_lines(text):
    """Строки .jsonl. Только по \\n: splitlines() режет и по U+2028, U+0085, которые json.dumps не экранирует."""
    return [ln for ln in text.split("\n") if ln]


def json_time(line):
    """Время строки .jsonl видом «ГГГГ-ММ-ДД ЧЧ:ММ:СС»; поля нет — "", строка или число не разбирается — None.

    Число — секунды эпохи (deploy-pins.jsonl): переводится в местное время. None уборка не трогает."""
    try:
        ts = json.loads(line).get("time", "")
    except (ValueError, AttributeError):
        return None
    if isinstance(ts, (int, float)):
        if isinstance(ts, bool) or not EPOCH[0] <= ts < EPOCH[1]:  # NaN и бесконечность — тоже мимо
            return None
        return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")
    return str(ts)[:19].replace("T", " ")


def stamps(raw, name):
    """Времена записей журнала; строка .jsonl без поля time — "" (уборка считает её старой), неразборная — не в счёт."""
    text = raw.decode("utf-8", "replace")
    if name.endswith(".jsonl"):
        return [ts for ts in map(json_time, json_lines(text)) if ts is not None]
    return [ts for ts, _, _ in entries(text)] if name.endswith(".md") else []


def trim(raw, name, since):
    """Байты журнала после уборки записей раньше since: убирать нечего — те же raw, свежих нет — b""."""
    text = raw.decode("utf-8", "replace")
    if name.endswith(".jsonl"):
        items = json_lines(text)
        keep = [ln for ln in items if (ts := json_time(ln)) is None or ts >= since]
        new = "".join(ln + "\n" for ln in keep)
    elif name.endswith(".md"):
        items = entries(text)
        keep = [x for x in items if x[0] >= since]
        new = "".join(f"## {ts}{note}\n" + "\n".join(body).strip("\n") + "\n\n" for ts, note, body in keep)
    else:
        return raw
    return raw if len(keep) == len(items) else new.encode("utf-8")


def cleaned(live, copy, name, t):
    """Журнал live (None — файла нет) — это копия copy после уборки не позже t, и, может быть, дописанная.

    Граница той уборки неизвестна, но не позже edge(t) и не позже самой старой записи live: пропажа записи моложе
    срока или правка оставшейся даёт другие байты."""
    if live is None:
        return copy != b"" and trim(copy, name, edge(t)) == b""
    left = trim(copy, name, min([edge(t), *filter(None, stamps(live, name))]))
    if left == copy:
        return False
    # от копии ничего не осталось: журнал начат заново, и первой в нём должна стоять запись, а не мусор
    return live.startswith(left) if left else bool(stamps(live.split(b"\n", 1)[0], name))
