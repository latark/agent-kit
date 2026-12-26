"""owner-path (SEC-40 п. 6, план трения п. 1.2, metis-1450; «да» владельца 13.12): путь в слове владельца — согласие
на чтение этого файла. Без заявки, без grants.toml и без отдельного «да».

Владелец прислал в чат окна путь к файлу (абсолютный или от «~/») — Read, Grep и Glob ровно этого файла идут без
вопроса о разрешении 24 часа от сообщения. Путь к папке (явно: оканчивается на «/») — только файлы этой папки, без
подпапок: Read файла в ней,
Grep по файлу в ней, Glob в ней с шаблоном без «/» и «**». Grep по самой папке обходит подпапки — он не открыт.

Слово владельца — только журнал owner-log этого окна (~/.local/state/pantheon/owner-log/<имя>.md: zeus у штаба,
направление у координатора, daedalus-<задача> у мастерской). Его пишет хук ctx.py owner-log, ролям туда не записать.
Берутся записи без пометки: «ответ в чате», «окно вопросов», «принята подсказка Claude» несут текст ассистента, а
unconfirmed/ — не подлинник. Текст задач, файлов и сообщений сессий согласием не считается. Сессия без журнала (без
роли, лиды, служебные окна) правило не получает.

Сверка — после realpath: файл, который читает инструмент, и путь из слова владельца раскрываются до настоящих путей и
должны совпасть; у папки — настоящая папка файла. Ссылка, которая уводит к другому файлу, не совпадёт. Глобальные
запреты действуют при любом слове (banned): .env* (кроме .env.example), secrets/**, .git/config и учётные данные git,
переписка сессий (~/.claude/projects/**/*.jsonl, ~/.claude/history.jsonl), ключи и Связка (~/.ssh, ~/.gnupg,
~/Library/Keychains, ~/.aws, ~/.kube/config, ~/.docker/config.json, ~/.claude/.credentials.json, пароль демона CDP, ключи демона Claude Code и outside, ~/.config/*-dev, файлы ключей по
расширению), журналы ваших слов, личные папки [private] policy.toml (~/ai/knowledge/me и др.: окнам, которым они
открыты, они и так в своих папках, а главная сессия координатора без agent_type правилом private не судится).

Правило только пропускает: «allow» печатает guard_rules.main, когда ни одно правило guard не отказало (private,
hq-projects и остальные судят раньше и отказывают как прежде). Запреты
настроек окна (permissions.deny Read) Claude Code проверяет и после «allow» хука; песочница Bash не меняется — `cat`
и скрипты по этому пути по-прежнему через grant read.

Запрет владельца сильнее: «не открывай ~/x», «~/x не трогай» — не согласие, а отзыв. Решает самая свежая запись, где
путь назван: запрет в ней закрывает и прежнее согласие (папка из запрета — со всем внутри). Разбор — forbidden: рядом
с путём, в той же фразе, без разбора языка; «не меняй» и «не удаляй» чтению не мешают.

Контекст (HOME, папка состояния, окружение, время) приходит аргументами из guard_rules. Состояние модуля одно —
разбор журнала в памяти процесса (_PARSED): ключ — путь, mtime_ns, размер и inode; срок записей считается заново.
"""
import os
import re
import sys
import time
import unicodedata

FRESH = 24 * 3600            # с: срок согласия от времени записи в журнале
FUTURE = 120                 # с: запись «из будущего» дальше этого — не заголовок (как read_log в ctx.py)
TAIL = 1 << 20               # байт с конца журнала: записи за сутки — в конце, журнал штаба бывает в мегабайты
ENTRY_HEAD = re.compile(r"^## (\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})(.*)$")
LOG_ROLES = ("domain-coordinator", "workshop")  # журнал по имени сессии; штаб — zeus
SESSION = re.compile(r"[a-z0-9][a-z0-9-]*")
# начало пути: «~/» или «/» в начале строки, после пробела, кавычки, скобки или «=»; «:» нет — это адрес (https://)
PATH_START = re.compile(r"(?<![^\s\"'`(«<\[{=])(?:~/|/)")
PATH_STOP = set("\"'`)»>]},;")
TRAIL = ".,:;!?"
MAX_ENDS = 12                # концов у одного начала: имя до 11 пробелов
MAX_PATHS = 300              # путей с записи: realpath каждого — в сроке хука (DEADLINE 8 с)
IS_MAC = sys.platform == "darwin"

# глобальные запреты (от HOME): папки целиком и файлы
BAN_DIRS = (".ssh", ".gnupg", ".config/gh", ".codex", ".config/configstore", ".config/rclone", ".zsh_sessions",
            ".config/cdp-daemon", ".claude/daemon", "Library/Keychains", ".local/state/pantheon/owner-log",
            ".local/state/pantheon/outside", ".aws")
BAN_FILES = (".netrc", ".git-credentials", ".config/git/credentials", ".npmrc", ".zsh_history", ".bash_history",
             ".zshrc", ".claude.json", ".claude/history.jsonl", ".claude/.credentials.json", ".kube/config",
             ".docker/config.json")
# запрет чтения рядом с путём (forbidden). VERB — глагол чтения в повелительной или неопределённой форме, NEG — отрицание
VERB = (r"(?:открыва(?:й|йте|ть)|откро(?:й|йте)|открыть|(?:про|за)?чита(?:й|йте|ть)|проч(?:ти|тите|есть)|"
        r"(?:по)?смотр(?:и|ите|еть)|(?:с)?копиру(?:й|йте)|(?:с)?копировать|(?:по)?трога(?:й|йте|ть)|тронь(?:те)?|"
        r"трожь(?:те)?)\b")
NEG = r"\b(?:не(?:\s+(?:надо|нужно|стоит|следует))?|нельзя)\s+(?:(?:пока|вообще|больше)\s+)?"
READ_WORD = re.compile(rf"(?P<neg>{NEG})?\b{VERB}", re.I)
PHRASE_END = re.compile(r"\n|[.!?;…]\s")
PATH_WORD = re.compile(r"(?<!\w)(?:~/|/)[^\s,;]*")
# между запретом и путём началось другое: «не открывай браузер, посчитай ~/x», «не трогай ~/a, а ~/b посчитай»
OTHER = re.compile(r"\b(?:а|но|зато)\b(?!\s+также)|"
                   r"(?:,|\b(?:и|или)\s)\s*(?!(?:и|или|ни|а|но|зато|пожалуйста|файл\w*|папк\w*)\b)\w", re.I)
# запрет после пути: вплотную («~/x не открывай», «~/a и ~/b не трогай») или через запятую, тире, «но», если до пути
# просьбы прочесть нет, а после запрета фраза кончается («~/x, не открывай его»)
AFTER = re.compile(rf"(?:[ \t]+(?:и|или)[ \t]+[\"'`«(]?(?:~/|/)[^\s,;]*)*[ \t]+(?:(?:пока|лучше|вообще)[ \t]+)?{NEG}{VERB}"
                   r"(?!\s+[\"'`«(]?(?:~/|/))", re.I)
AFTER_LOOSE = re.compile(rf"[ \t]*[,:—–-]?[ \t]*(?:(?:но|а|только|пока|лучше|вообще|его|её|ее|их)[ \t]+){{0,3}}{NEG}{VERB}"
                         r"(?:[ \t]+(?:его|её|ее|их|пока|вообще|пожалуйста))*[ \t]*(?=[.,!?;:)\n—–]|$)", re.I)

BAN_SUFFIX = (".pem", ".key", ".p12", ".pfx", ".keychain", ".keychain-db", ".age")


def _key(p):
    """Ключ сравнения: на macOS файловая система не различает регистр и формы Юникода (как _key в guard_rules)."""
    return unicodedata.normalize("NFC", p).casefold() if IS_MAC else p


def _under(p, root):
    k, r = _key(p), _key(root).rstrip("/")
    return k == r or k.startswith(r + "/")


def log_name(environ):
    """Имя журнала ваших слов окна (как log_name в ctx.py pantheon): zeus, <направление>, daedalus-<задача>; иначе None."""
    role = environ.get("PANTHEON_ROLE") or ""
    if role == "hq":
        return "zeus"
    name = environ.get("PANTHEON_SESSION") or ""
    return name if role in LOG_ROLES and SESSION.fullmatch(name) else None


_PARSED = {}  # путь журнала → (ключ файла, разбор): хвост в 1 МБ не разбирается заново, пока файл тот же
PARSED_MAX = 16


def _file_key(st):
    return st.st_mtime_ns, st.st_size, st.st_ino


def _parse_log(path):
    """Хвост журнала → [(время, пометка, строка заголовка, [строки])]; от текущего времени не зависит — это держит кэш."""
    try:
        key = _file_key(os.stat(path))
        if path in _PARSED and _PARSED[path][0] == key:
            return _PARSED[path][1]
        with open(path, "rb") as fh:
            key = _file_key(os.fstat(fh.fileno()))  # до чтения: дописали посреди — ключ старый, разбор повторится
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            fh.seek(max(0, size - TAIL))
            data = fh.read().decode("utf-8", "replace")
    except OSError:
        return []
    out = []
    for ln in data.split("\n"):
        m = ENTRY_HEAD.match(ln)
        t = None
        if m:
            try:
                t = time.mktime(time.strptime(m.group(1), "%Y-%m-%d %H:%M:%S"))
            except ValueError:
                t = None
        if t is not None:
            out.append((t, m.group(2).strip(" ·"), ln, []))
        elif out:
            out[-1][3].append(ln)
    if len(_PARSED) >= PARSED_MAX:
        _PARSED.clear()
    _PARSED[path] = (key, out)
    return out


def owner_entries(path, now):
    """Записи журнала без пометки за последние FRESH секунд: [(время, текст)]. Запись «из будущего» — не заголовок, а
    текст прежней; срок и будущее считаются от now при каждом вызове, из кэша — только разбор."""
    out, cur = [], None
    for t, note, head, lines in _parse_log(path):
        if t <= now + FUTURE:
            cur = [t, note, list(lines)]
            out.append(cur)
        elif cur is not None:
            cur[2] += [head, *lines]
    return [(t, "\n".join(body)) for t, note, body in out if not note and now - t <= FRESH]


def forbidden(text, start, end):
    """Просил ли владелец не читать путь text[start:end]: отрицание с глаголом чтения (не открывай, не читай, не смотри,
    не трогай, не копируй) в той же фразе — до пути (последний глагол чтения перед ним) или сразу после него."""
    cut = [m.end() for m in PHRASE_END.finditer(text, 0, start)]
    before = PATH_WORD.sub(" ", text[cut[-1] if cut else 0:start])
    verbs = list(READ_WORD.finditer(before))
    asked = bool(verbs) and not verbs[-1]["neg"]
    if verbs and not asked and not OTHER.search(before, verbs[-1].end()):
        return True
    while end < len(text) and text[end] in "\"'`»)]>}":
        end += 1
    return bool(AFTER.match(text, end) or not asked and AFTER_LOOSE.match(text, end))


def mentioned(text, home):
    """Пути из текста: [(путь, папка ли явно, просил ли владелец его не читать — forbidden)]. У каждого начала («~/», «/») — концы до конца строки (пробел,
    кавычка, скобка), с хвостом без знаков препинания: так находится и путь с пробелами в имени. «\\ » — пробел
    (перетаскивание в терминал). Из концов одного начала (каждый — префикс следующего) берётся только самый длинный
    из существующих: «~/Downloads report.csv» — это файл, а не папка ~/Downloads и слово рядом. Папка — явно, только
    если упоминание оканчивается на «/»."""
    out, starts = [], 0
    for m in PATH_START.finditer(text):
        s, ends, found = m.start(), 0, []
        e = text.find("\n", s)
        e = len(text) if e < 0 else e
        for i in range(s + 1, e + 1):
            if i < e and not (text[i].isspace() or text[i] in PATH_STOP):
                continue
            raw = text[s:i].rstrip(TRAIL)
            c = raw.replace("\\ ", " ")
            if len(c) > 2:
                explicit = c.endswith("/")
                c = os.path.join(home, c[2:]) if c.startswith("~/") else c
                if os.path.exists(c):
                    found.append((c, explicit, forbidden(text, s, s + len(raw))))
            ends += 1
            if ends >= MAX_ENDS or (i < e and text[i] in PATH_STOP):
                break
        pick = found[-1:]
        for x in pick:
            if x not in out:
                out.append(x)
        starts += 1
        if len(out) >= MAX_PATHS or starts >= MAX_PATHS:
            break
    return out[:MAX_PATHS]


def banned(path, home, private=()):
    """Глобальный запрет — при любом слове владельца (путь — и как дан, и настоящий). private — личные папки
    [private] policy.toml (~/ai/knowledge/me и др.): слово владельца их не открывает ни одному окну."""
    if any(_under(path, p) for p in private):
        return True
    parts = [_key(x) for x in path.split("/") if x]
    if any(x.startswith(".env") and x != ".env.example" for x in parts) or "secrets" in parts:
        return True
    if any(a == ".git" and b in ("config", "credentials") for a, b in zip(parts, parts[1:], strict=False)):
        return True
    if parts and parts[-1].endswith(BAN_SUFFIX):
        return True
    homes = {home, os.path.realpath(home)}
    for h in homes:
        if not _under(path, h):
            continue
        if any(_under(path, os.path.join(h, d)) for d in BAN_DIRS):
            return True
        if any(_key(path) == _key(os.path.join(h, f)) for f in BAN_FILES):
            return True
        if _under(path, os.path.join(h, ".claude", "projects")) and _key(path).endswith(".jsonl"):
            return True
        rel = _key(path)[len(_key(h).rstrip("/")) + 1:].split("/")
        if len(rel) >= 2 and rel[0] == ".config" and rel[1].endswith("-dev"):
            return True
    return False


def targets(tool, tool_input, cwd):
    """(путь, папка ли допустима) — что читает инструмент; None — правило к вызову не относится.
    Read — файл; Grep — файл (папку Grep обходит с подпапками — не открывается); Glob — папка с шаблоном без «/»."""
    def expand(p):
        p = os.path.expanduser(p) if p.startswith("~/") else p
        return os.path.normpath(os.path.join(cwd, p))
    if tool == "Read":
        p = tool_input.get("file_path") or ""
        return (expand(p), False) if p else None
    if tool == "Grep":
        p = tool_input.get("path") or ""
        return (expand(p), False) if p and not os.path.isdir(expand(p)) else None
    if tool == "Glob":
        p, pat = tool_input.get("path") or "", tool_input.get("pattern") or ""
        if not p or not pat or "/" in pat or "**" in pat or pat.startswith("~"):
            return None
        return (expand(p), True) if os.path.isdir(expand(p)) else None
    return None


def consent(event, tool, tool_input, home, state_dir, environ, now=None, private=()):
    """→ время записи владельца (строка для причины) или None. Чтение tool этого вызова открыто путём из журнала
    ваших слов окна (owner-log), свежим (FRESH), после realpath; глобальные запреты (banned) — None всегда."""
    name = log_name(environ)
    if not name:
        return None
    cwd = event.get("cwd") or home
    got = targets(tool, tool_input, cwd)
    if not got:
        return None
    path, is_dir = got
    real = os.path.realpath(path)
    if banned(path, home, private) or banned(real, home, private):
        return None
    now = time.time() if now is None else now
    wide = {_key(x) for x in ("/", home, os.path.realpath(home))}  # «~/» или «/» в тексте — не согласие на весь дом
    for t, text in reversed(owner_entries(os.path.join(state_dir, "owner-log", name + ".md"), now)):
        said = [(os.path.realpath(c), folder, no) for c, folder, no in mentioned(text, home)]
        if any(no and _under(real, r) for r, _, no in said):
            return None  # свежий запрет владельца: ни эта запись, ни прежние чтение не открывают
        for r, folder, _ in said:
            if _key(r) in wide:
                continue
            folder = folder and os.path.isdir(r)  # папка — только явно: упоминание оканчивается на «/»
            if is_dir:
                ok = folder and _key(r) == _key(real)  # Glob — в самой папке из слова
            else:
                ok = _key(r) == _key(real) or (folder and _key(r) == _key(os.path.dirname(real)))
            if ok:
                return time.strftime("%d.%m %H:%M", time.localtime(t))
    return None
