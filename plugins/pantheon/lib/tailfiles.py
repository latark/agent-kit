"""Пантеон: хвосты-файлы (отчёты knowledge/inbox и Д-долги ревью без задачи) для тревог планового прохода.

Вынесено из tasks.py (metis-0541): tasks.py берёт отсюда inbox_orphans, review_debts, D_FINDING_RE, file_tails.
Сбой чтения — не «пусто»: путь непрочитанного файла или папки уходит в список bad, и file_tails отдаёт Hold —
ключи, которые tail_alert придерживает (прежние в STATE/tail-seen.json остаются, новых тревог по ним нет). Один файл
держит только свой ключ, остальное идёт своим чередом; придержанное долго называет tail_hold (jobs.py).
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
TASK_KINDS = ("хвост", "часть", "часть-пусто", "время", "сверка")  # ключ начинается с id задачи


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


def _old_files(d, t, hours, bad, pattern=None):
    """Пути обычных файлов папки старше hours часов; что не прочиталось (файл или папка «…/») — в bad."""
    out = []
    try:
        names = _names(d)
    except OSError:
        bad.append(os.path.join(d, ""))
        return out
    for n in names:
        if pattern is None or pattern.match(n):
            p = os.path.join(d, n)
            try:
                st = _mode_mtime(p)
            except OSError:
                bad.append(p)
                continue
            if st and stat.S_ISREG(st[0]) and t - st[1] > hours * 3600:
                out.append(p)
    return out


def tasks_unread(pantheon):
    """Папки («…/») и файлы задач, которые не прочитались: набор задач без них неполный."""
    bad = []

    def names(d):
        try:
            return _names(d)
        except OSError:
            bad.append(os.path.join(d, ""))
            return []

    base = os.path.join(pantheon, "directions")
    for d in [os.path.join(pantheon, "inbox", "tasks")] + [os.path.join(base, x, "tasks") for x in names(base)]:
        for n in names(d):
            p = os.path.join(d, n)
            try:
                st = _mode_mtime(p, follow=False) if n.endswith(".md") else None
                if st and stat.S_ISREG(st[0]):
                    with open(p, "rb") as fh:
                        fh.read(1)
            except OSError:
                bad.append(p)
    return bad


class Hold:
    """hold(ключ «вид|…») — придержан ли он; failed — что не прочиталось; whole — не прочитан источник целиком
    (первый проход тогда не запоминается)."""

    def __init__(self):
        self.prefixes, self.keys, self.known, self.failed, self.whole = [], set(), None, [], False

    def __call__(self, key):
        if key in self.keys or key.startswith(tuple(self.prefixes)):
            return True
        kind, rest = key.split("|", 1)
        return self.known is not None and kind in TASK_KINDS and rest.split(":")[0] not in self.known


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


def inbox_orphans(tasks, inbox_dir, t, hours=TAIL_FILE_HOURS, bad=None):
    """[(путь, 1)] файлы inbox старше hours часов, на имя которых не ссылается ни одна задача; findings: 0 — исключение.
    Что не прочиталось — в bad."""
    text, words = _task_refs(tasks)
    bad = [] if bad is None else bad
    out = []
    for p in _old_files(inbox_dir, t, hours, bad):
        if _file_linked(p, text, words):
            continue
        try:
            with open(p, encoding="utf-8", errors="replace") as fh:
                if FINDINGS_ZERO_RE.search("\n".join(fh.read(READ_CHARS).split("\n")[:40])):
                    continue
        except OSError:
            bad.append(p)
            continue
        out.append((p, 1))
    return out


def review_debts(tasks, pantheon, t, hours=TAIL_FILE_HOURS, bad=None):
    """[(путь, строка первой Д-находки)] из <pantheon>/directions/*/review-*.md, старше hours часов, без ссылки из задач.
    Строка None — в первых READ_CHARS знаках Д нет, а файл длиннее. Что не прочиталось — в bad."""
    text, words = _task_refs(tasks)
    bad = [] if bad is None else bad
    rx = re.compile(r"review-.*\.md$")
    out = []
    base = os.path.join(pantheon, "directions")
    try:
        dirs = _names(base)
    except OSError:
        bad.append(os.path.join(base, ""))
        return out
    for dn in dirs:
        for p in _old_files(os.path.join(base, dn), t, hours, bad, rx):
            if _file_linked(p, text, words):
                continue
            try:
                with open(p, encoding="utf-8", errors="replace") as fh:  # битый байт не прячет находку
                    for i, ln in enumerate(fh.read(READ_CHARS).split("\n"), 1):
                        if D_FINDING_RE.match(ln):
                            out.append((p, i))
                            break
                    else:
                        if fh.read(1):
                            out.append((p, None))
            except OSError:
                bad.append(p)
    return out


def file_tails(tasks, inbox_dir, pantheon, t, stuck):
    """(хвосты-файлы [(вид, путь, место)], Hold — что придержать в tail_alert)."""
    hold = Hold()
    items = []
    base = os.path.join(pantheon, "directions")
    for kind, root, read in (("отчёт", inbox_dir, inbox_orphans), ("ревью", base, review_debts)):
        bad = []
        where = inbox_dir if kind == "отчёт" else pantheon
        for p, n in read(tasks, where, t, bad=bad):
            unseen = f"{p} (прочитан не весь: дальше {READ_CHARS // 1024}К знаков Д не искали)"
            items.append((kind, p, unseen if n is None else f"{p}:{n}"))
        for p in bad:
            if p.endswith(os.sep):
                hold.prefixes.append(f"{kind}|{p}")
                hold.whole = hold.whole or p == os.path.join(root, "")
            else:
                hold.keys.add(f"{kind}|{p}")
        hold.failed += bad
    if stuck is None:
        hold.prefixes.append("сверка|")
        hold.whole = True
        hold.failed.append("сверка (слитые PR)")
    unread = tasks_unread(pantheon)
    if unread:  # задачи неполны: придержать их ключи и ревью того же направления
        hold.known = set(tasks)
        for p in unread:
            top = os.path.relpath(p, base).split(os.sep)[0]
            if top != os.pardir:
                hold.prefixes.append(f"ревью|{os.path.join(base, '' if top == os.curdir else top, '')}")
        hold.failed += unread
    hold.failed = sorted(set(hold.failed))
    return items, hold
