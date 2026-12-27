"""from=«слово владельца» сверяется с журналом владельца (metis-0515): без записи в задачу идёт пометка, не отказ.

Подтверждение — id задачи, id из source или [id] из названия и текста задачи: записи owner-log/board.jsonl по этому id или
«[id]» в owner-log/*.md. Эти файлы пишут только доска и хуки из ввода владельца; decisions.md не в счёт — его пишут
агенты. id — только с дефисом и номером (metis-0453): «[x]» отмеченного пункта не id. Запись не нашлась, а какой-то
журнал не прочитан (окну он закрыт) — пометка «не проверено», а не «нет записи»; нет файла — не ошибка чтения.
"""

import glob
import json
import os
import re
import sys

FROM_OWNER = "слово владельца"
NOTE = ("from «слово владельца» не подтверждён: в журнале владельца нет записи по id задачи, source или [id] из текста")
UNCHECKED = "from «слово владельца» не проверено: журнал владельца не прочитан"
ID_RE = re.compile(r"[a-z][a-z0-9-]{0,40}-\d+")
BRACKET_RE = re.compile(r"\[([^\[\]\s]+)\]")


def _confirmed(log_dir, ids):
    """(есть запись по одному из id, [что не прочиталось])."""
    unread = []
    for path in [os.path.join(log_dir, "board.jsonl"), *sorted(glob.glob(os.path.join(glob.escape(log_dir), "*.md")))]:
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                text = fh.read()
        except FileNotFoundError:
            continue
        except OSError as e:
            unread.append(f"{os.path.basename(path)}: {e.strerror}")
            continue
        if path.endswith(".md"):
            if any(f"[{i}]" in text for i in ids):
                return True, unread
            continue
        for line in text.splitlines():
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if isinstance(rec, dict) and rec.get("id") in ids:
                return True, unread
    return False, unread


def mark(P, T, tid):
    """Пометка в журнал задачи и предупреждение в stderr, если её from — слово владельца без записи в журнале. Команду не
    роняет: задача уже записана."""
    try:
        _, head, body = T.load_tasks(P.PANTHEON, T.WORK_TYPES)[tid]
        if head.get("from") != FROM_OWNER:
            return
        text = f"{head.get('title')}\n{body.split(chr(10) + '## Журнал')[0]}"
        found = (tid, str(head.get("source") or tid), *BRACKET_RE.findall(text))
        ids = {i for i in found if ID_RE.fullmatch(i)}
        ok, unread = _confirmed(P.path("owner-log"), ids)
        if ok:
            return
        note = f"{UNCHECKED} ({', '.join(unread)})" if unread else NOTE
        print(f"предупреждение · {tid}: {note}", file=sys.stderr)
        T.task_set(P.PANTHEON, P.card_now(), tid, {}, note=note, keep_updated=True)
    except (KeyError, OSError, ValueError) as e:
        print(f"предупреждение · {tid}: пометка о «слове владельца» не записана: {type(e).__name__}: {e}", file=sys.stderr)
