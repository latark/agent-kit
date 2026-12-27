"""Пантеон: хвосты-файлы (отчёты knowledge/inbox и Д-долги ревью без задачи) для тревог планового прохода.

Вынесено из tasks.py (metis-0541): tasks.py берёт отсюда inbox_orphans, review_debts, D_FINDING_RE, file_tails.
Сбой чтения — не «пусто»: inbox_orphans и review_debts возвращают None, file_tails называет такие виды, и
tail_alert держит их прежние ключи в STATE/tail-seen.json — после сбоя тревога не приходит заново.
"""
import os
import re
import stat

TAIL_FILE_HOURS = 24
FINDINGS_ZERO_RE = re.compile(r"^findings:\s*0\s*$", re.M)
# перед «Д» — маркер списка или «|» строки таблицы
D_FINDING_RE = re.compile(r"^\s*(?:\|\s*|[-*]\s+|\d+[.)]\s+)?\**Д\d*(?![\w])\**\s*[·.:—–)|-]?\s*\S")
READ_CHARS = 256 * 1024  # больше из файла не читается: файл в одну строку не берётся в память целиком
GENERIC_STEMS = {"report", "audit", "plan", ""}  # такие имена (и одна дата) встречаются в любом тексте
DATE_RE = re.compile(r"\d{4}-\d\d-\d\d")
WAITS_RE = re.compile(r"(жд[её]т)\s+(вас)", re.I)


def _names(d):
    """Имена в папке; [] — папки нет; другой сбой — OSError (не прочитали, а не «пусто»)."""
    try:
        return sorted(n for n in os.listdir(d) if not n.startswith("."))
    except (FileNotFoundError, NotADirectoryError):
        return []


def _mode_mtime(p, follow=True):
    """(режим, mtime); None — файла уже нет; другой сбой — OSError."""
    try:
        st = os.stat(p, follow_symlinks=follow)
    except (FileNotFoundError, NotADirectoryError):
        return None
    return st.st_mode, st.st_mtime


def _old_files(d, t, hours, pattern=None):
    """Пути обычных файлов папки старше hours часов."""
    out = []
    for n in _names(d):
        if pattern is None or pattern.match(n):
            p = os.path.join(d, n)
            st = _mode_mtime(p)
            if st and stat.S_ISREG(st[0]) and t - st[1] > hours * 3600:
                out.append(p)
    return out


def tasks_read(pantheon):
    """False — папка задач или файл задачи не прочитались: набор задач неполный, хвосты по нему не считаются."""
    try:
        base = os.path.join(pantheon, "directions")
        dirs = [os.path.join(pantheon, "inbox", "tasks")] + [os.path.join(base, x, "tasks") for x in _names(base)]
        for d in dirs:
            for n in _names(d):
                st = _mode_mtime(os.path.join(d, n), follow=False) if n.endswith(".md") else None
                if st and stat.S_ISREG(st[0]):
                    with open(os.path.join(d, n), "rb") as fh:
                        fh.read(1)
    except OSError:
        return False
    return True


def _task_refs(tasks):
    """Слова, на которые ссылаются задачи: поля source и from, заголовок и тело (до и после «## Журнал») целиком."""
    parts = []
    for _, head, body in tasks.values():
        parts += [str(head.get(k) or "") for k in ("source", "from", "title")]
        parts.append(body or "")
    text = "\n".join(parts)
    return text, {w.rstrip(".") for w in re.findall(r"[\w.-]+", text)}  # точка в конце фразы — не часть имени


def _file_linked(p, text, words):
    """Ссылается ли текст задач на файл. Общее имя (report, audit, plan, дата) — только вместе с папкой."""
    name = os.path.basename(p)
    stem = os.path.splitext(name)[0]
    if set(re.split(r"[-_. ]+", DATE_RE.sub("", stem).lower())) <= GENERIC_STEMS:
        return f"{os.path.basename(os.path.dirname(p))}/{name}" in text
    if name in words or (" " in name and name in text):
        return True
    if not any(c in stem for c in "-_. "):  # одно слово без расширения — не ссылка
        return False
    return stem in words or (("." in stem or " " in stem) and stem in text)


def plain_tails(items):
    """«ждёт вас» из строки журнала не должно попасть в alerts.md и на доску просьбой к владельцу; ключи не меняются."""
    return [(kind, key, WAITS_RE.sub(r"\1-\2", where)) for kind, key, where in items]


def inbox_orphans(tasks, inbox_dir, t, hours=TAIL_FILE_HOURS):
    """[(путь, 1)] файлы inbox старше hours часов, на имя которых не ссылается ни одна задача; findings: 0 — исключение.
    None — папку или файл не прочитали."""
    text, words = _task_refs(tasks)
    out = []
    try:
        for p in _old_files(inbox_dir, t, hours):
            if _file_linked(p, text, words):
                continue
            try:
                with open(p, encoding="utf-8") as fh:
                    if FINDINGS_ZERO_RE.search("\n".join(fh.read(READ_CHARS).split("\n")[:40])):
                        continue
            except UnicodeDecodeError:
                pass  # не текст — ссылки на него всё равно нет
            out.append((p, 1))
    except OSError:
        return None
    return out


def review_debts(tasks, pantheon, t, hours=TAIL_FILE_HOURS):
    """[(путь, строка первой Д-находки)] из <pantheon>/directions/*/review-*.md, старше hours часов, без ссылки из задач.
    None — папку или файл не прочитали."""
    text, words = _task_refs(tasks)
    rx = re.compile(r"review-.*\.md$")
    out = []
    base = os.path.join(pantheon, "directions")
    try:
        for dn in _names(base):
            for p in _old_files(os.path.join(base, dn), t, hours, rx):
                if _file_linked(p, text, words):
                    continue
                try:
                    with open(p, encoding="utf-8") as fh:
                        for i, ln in enumerate(fh.read(READ_CHARS).split("\n"), 1):
                            if D_FINDING_RE.match(ln):
                                out.append((p, i))
                                break
                except UnicodeDecodeError:
                    continue
    except OSError:
        return None
    return out


def file_tails(tasks, inbox_dir, pantheon, t, kinds, stuck):
    """(хвосты-файлы [(вид, путь, место)], виды с непрочитанным источником — tail_alert hold; без задач — все kinds)."""
    got = {"отчёт": inbox_orphans(tasks, inbox_dir, t), "ревью": review_debts(tasks, pantheon, t), "сверка": stuck}
    items = [(k, p, f"{p}:{n}") for k in ("отчёт", "ревью") for p, n in got[k] or []]
    if not tasks_read(pantheon):
        return items, tuple(kinds)
    return items, tuple(k for k, v in got.items() if v is None)
