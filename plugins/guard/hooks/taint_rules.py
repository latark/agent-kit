"""Правила tg-taint (metis-0083): что считать прочтённым сырым Telegram, какие действия после этого спрашивать и
чьё сообщение снимает флаг. Шапка с описанием событий — taint.py рядом: это вход хука, он грузит этот модуль из
__pycache__ (metis-0605, как guard.py и guard_rules.py, metis-0148)."""
import functools
import hashlib
import json
import os
import re
import shlex
import time
import unicodedata


def configure():
    """Контекст вызова (metis-0330): HOME и пути от него — из os.environ, здесь, а не в строках модуля. Зовётся при
    загрузке (последней строкой файла) и из taint.configure(), когда процесс судит событие другого вызова с другим
    окружением (guard.set_context, демон хуков). TMPDIR и остальное окружение правила читают в момент проверки.
    Правила берут эти имена как глобальные модуля при вызове: копию `from taint_rules import HOME` не делать."""
    global HOME, STATE, AI_HOME, CLAUDE, READ_ROOTS
    HOME = os.path.expanduser("~")
    STATE = os.path.join(HOME, ".local", "state", "tg-taint")
    AI_HOME = os.path.join(HOME, "ai")
    CLAUDE = os.path.join(HOME, ".claude")
    # заявки pantheon read (metis-0508) — в папке состояния Пантеона: по умолчанию и из PANTHEON_STATE, как берёт её
    # сам pantheon (metis-0623); вторая только добавляет место, где чтение заражает
    states = [os.path.join(HOME, ".local", "state", "pantheon"), os.environ.get("PANTHEON_STATE")]
    READ_ROOTS = tuple(dict.fromkeys(os.path.normpath(os.path.join(os.path.abspath(d), "read")) for d in states if d))


READ_DUMPS_RX = r"\.local/state/pantheon/read(?:/|$|[\s'\";|&])"
KEEP_DAYS = 7         # флаги и списки путей старше — удаляются при записи нового
READER_AGENTS = {"tg-reader"}

# --- источник заражения -----------------------------------------------------------------------------------------
RAW_SUBS = {"history", "search", "unread", "context", "posts", "download"}
STDOUT_OUT = {"-", "/dev/stdout", "/dev/fd/1", "/dev/stderr", "/dev/fd/2", "/dev/tty"}
TG_SCRIPT_RX = r"(?<![\w-])tg_read\.py$"
TG_TEXT_RX = r"(?<![\w-])tg_read\.py\b"
TG_VAR_RX = r"(?<![\w$])([A-Za-z_]\w*)=[\"']?[^\s;&|\"']*tg_read\.py\b"
DUMP_SIGNATURE_RX = r"Переписка — строго между строками «<<<TG-([0-9a-f]{12})»"
# Учебные коды: подряд идущие цифры (hex или десятичные, по кругу). Настоящий код — token_hex(6) самого tg_read
CODE_RUNS = ("0123456789abcdef" * 2, "0123456789" * 3)
READERS = {"cat", "head", "tail", "less", "more", "sed", "awk", "gawk", "grep", "egrep", "fgrep", "rg", "ag", "bat",
           "strings", "xxd", "od", "hexdump", "pdftotext", "textutil", "jq", "nl", "cut", "sort", "uniq", "tr",
           "diff", "python", "python3", "node", "perl", "ruby", "glow", "mdcat", "view", "vim", "nvim", "column"}
TEMP_ROOTS_FIXED = ("/tmp", "/private/tmp", "/var/folders", "/private/var/folders")
TEMP_TG_RX = r"(?:\$\{?TMPDIR\}?|/tmp|/private/tmp|/var/folders/[^\s'\";|&]*)/+tg-read(?:/|\b)"
# Тот же путь как имя файла в начале строки вывода Grep content («путь:номер:текст»), а не в тексте строки
GREP_TG_RX = r"(?m)^[^\s:]*(?:/tmp|/var/folders/[^\s'\";|&:]*)/+tg-read(?:/|\b)"

# --- что спрашивать ---------------------------------------------------------------------------------------------
ASK_TOOLS = {"WebFetch": "запрос в интернет (WebFetch)", "WebSearch": "поиск в интернете (WebSearch)",
             "SendMessage": "сообщение другой сессии (SendMessage)",
             "CronCreate": "задача по расписанию (CronCreate) — она запустится позже с этим текстом",
             "ScheduleWakeup": "задача-пробуждение (ScheduleWakeup) — она запустится позже с этим текстом"}
EDIT_TOOLS = {"Write", "Edit", "MultiEdit", "NotebookEdit"}
MCP_ALWAYS = ("claude-in-chrome", "computer-use")
MCP_WRITE_WORDS = {"create", "update", "send", "post", "write", "delete", "edit", "insert", "upload", "publish",
                   "push", "comment", "reply", "share", "append", "remove", "move", "archive", "merge", "submit",
                   "navigate", "fill", "click", "type", "set", "add", "put", "patch", "invite", "forward", "react"}
NET_CMDS = {"curl", "wget", "ssh", "scp", "sftp", "nc", "ncat", "netcat", "socat", "telnet", "ftp", "gh", "mail",
            "sendmail", "mutt", "aria2c", "xh", "http", "https", "lftp", "rclone", "websocat", "grpcurl",
            "codex"}
SCRIPT_CMD_RX = r"^(?:python[\d.]*|node|deno|bun|ruby|perl|php|uv|uvx)$"
SCRIPT_NET_RX = (r"(?i)urllib|requests|http\.client|httpx|aiohttp|socket|smtplib|ftplib|websocket|fetch\s*\(|"
                 r"axios|XMLHttpRequest|net/http|Net::HTTP|LWP|https?://")
WRAPPERS = {"sudo", "env", "command", "builtin", "nohup", "time", "nice", "timeout", "gtimeout", "xargs", "exec",
            "caffeinate", "heavy", "then", "do", "else", "if", "while", "until", "!", "{", "stdbuf"}
# Перенаправление в другой дескриптор (2>&1, >&2, >&-) и в /dev/null — не запись в файл (metis-0869). Цель — только
# до конца строки, пробела или метасимвола: >&1'.txt' и >/dev/null"x" шелл склеивает в имя файла
NO_FILE_REDIR_RX = r">>?(?:&?\s*/dev/null|&(?:\d+-?|-))(?=$|[\s;&|()<>])"
BASH_WRITE_RX = (r">|\btee\b|\b(?:cp|mv|install|ln|rsync|ditto|dd|touch|truncate|rm|unlink|patch)\b|"
                 r"\b(?:sed|gsed|perl)\s+(?:-\w+\s+)*-\w*i")
# папки ~/.claude, которые потом читают или запускают другие сессии: общий список для путей (durable_path) и команд
DURABLE_DIRS = ("tools", "skills", "agents", "commands", "hooks", "rules", "output-styles", "dev-mods", "plugins")
DURABLE_TEXT_RX = (
    r"(?i)agent-memory(?:/|\b)|\.claude/projects/[^\s/]+/memory(?:/|\b)|(?<![\w-])(?:CLAUDE(?:\.local)?|AGENTS)\.md\b|"
    rf"\.claude/(?:{'|'.join(DURABLE_DIRS)})(?:/|\b)|"
    r"\.claude/settings[\w.-]*\.json|"
    r"(?<![\w-])sync\.sh\b|/ai/knowledge(?:/|\b)|\.local/state/tg-taint")
# те же обёртки, что NOT_OWNER в pantheon ctx.py (журнал owner-log), и ещё канал и сообщение команды; меняется там —
# поменять и здесь
NOT_OWNER_RX = (r"(?:<task-notification|<channel[\s>]|<cross-session|<teammate-message|<agent-message|<local-command-|"
                r"<command-name>|\[Cross-session|(?:/goal )?\[Пантеон:|Another Claude session sent a message|"
                r"Your claude\.ai usage limit has reset)")


# --- файлы состояния --------------------------------------------------------------------------------------------

def session_key(event):
    """Имя файла флага по session_id: как есть, если это простое имя, иначе хеш."""
    sid = event.get("session_id")
    if not isinstance(sid, str) or not sid:
        return None
    if re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_.-]{0,127}", sid) and ".." not in sid:
        return sid
    return "h-" + hashlib.sha256(sid.encode("utf-8", "replace")).hexdigest()[:32]


def flag_path(sid):
    return os.path.join(STATE, sid)


def dumps_path(sid):
    return os.path.join(STATE, sid + ".dumps")


def read_flag(sid):
    """Флаг сессии или None. Нечитаемый флаг — тоже флаг: лучше лишний вопрос."""
    p = flag_path(sid)
    if not os.path.lexists(p):
        return None
    try:
        with open(p, encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_json(path, data):
    os.makedirs(STATE, mode=0o700, exist_ok=True)
    tmp = f"{path}.tmp{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False)
    os.replace(tmp, path)


def _cleanup():
    try:
        cut = time.time() - KEEP_DAYS * 86400
        for e in os.scandir(STATE):
            if e.is_file(follow_symlinks=False) and e.stat(follow_symlinks=False).st_mtime < cut:
                os.unlink(e.path)
    except OSError:
        pass


def set_flag(sid, source):
    _write_json(flag_path(sid), {"since": time.strftime("%Y-%m-%d %H:%M"), "source": source})
    _cleanup()


def clear_flag(sid):
    try:
        os.unlink(flag_path(sid))
    except FileNotFoundError:
        pass


def load_dumps(sid):
    try:
        with open(dumps_path(sid), encoding="utf-8") as fh:
            data = json.load(fh)
        return [p for p in data if isinstance(p, str)] if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def add_dumps(sid, paths):
    old = load_dumps(sid)
    new = old + [p for p in dict.fromkeys(paths) if p not in old]
    if new != old:
        _write_json(dumps_path(sid), new[-200:])


# --- разбор команды ---------------------------------------------------------------------------------------------

def _tokens(line):
    """Слова и разделители строки команды; кавычки сняты. Незакрытая кавычка — грубое деление по пробелам."""
    try:
        lex = shlex.shlex(line, posix=True, punctuation_chars=";&|()")
        lex.whitespace_split = True
        lex.commenters = ""
        return list(lex)
    except ValueError:
        return re.findall(r"[;&|()]+|[^\s;&|()]+", line)


def segments(cmd):
    """Простые команды: списки слов между разделителями (; && || | & ( ) и перевод строки)."""
    segs = []
    for line in cmd.split("\n"):
        cur = []
        for t in _tokens(line):
            if t and set(t) <= set(";&|()"):
                if cur:
                    segs.append(cur)
                cur = []
            else:
                cur.append(t)
        if cur:
            segs.append(cur)
    return segs


def head(seg):
    """Имя команды и её позиция: без присваиваний VAR=… и обёрток (sudo, env, timeout 5, nohup, heavy)."""
    i = 0
    while i < len(seg):
        w = seg[i]
        if re.fullmatch(r"[A-Za-z_]\w*=.*", w, re.S):
            i += 1
        elif os.path.basename(w) in WRAPPERS:  # и полным путём: /usr/bin/env, /usr/bin/nohup
            w = os.path.basename(w)
            i += 1
            if w in ("timeout", "gtimeout", "nice") and i < len(seg) and re.fullmatch(r"-?[\d.]+[smhd]?", seg[i]):
                i += 1
        elif w.startswith("-") and i > 0 and os.path.basename(seg[i - 1]) in WRAPPERS:
            i += 1
        else:
            return os.path.basename(w), i
    return "", len(seg)


def _tg_vars(cmd):
    return set(re.findall(TG_VAR_RX, cmd))


def _is_tg_word(w, tg_vars):
    return bool(re.search(TG_SCRIPT_RX, w)) or any(w in (f"${v}", f"${{{v}}}") for v in tg_vars)


def tg_runs(cmd):
    """Запуски tg_read.py в команде: [(подкоманда, {--out|--files-dir|--out-dir: значение}, есть ли --quota)]."""
    if not re.search(TG_TEXT_RX, cmd):
        return []
    tg_vars = _tg_vars(cmd)
    runs = []
    for seg in segments(cmd):
        for i, w in enumerate(seg):
            if not _is_tg_word(w, tg_vars) or re.fullmatch(r"[A-Za-z_]\w*=.*", w, re.S):
                continue
            rest = seg[i + 1:]
            sub = next((t for t in rest if not t.startswith("-")), "")
            opts, k = {}, 0
            while k < len(rest):
                t = rest[k]
                for name, short in (("--out", "-o"), ("--files-dir", None), ("--out-dir", None)):
                    if t == name or (short and t == short):
                        if k + 1 < len(rest):
                            opts[name] = rest[k + 1]
                    elif t.startswith(name + "="):
                        opts[name] = t[len(name) + 1:]
                    elif short and t.startswith(short) and len(t) > 2 and not t.startswith("--"):
                        opts[name] = t[2:]
                k += 1
            runs.append((sub, opts, "--quota" in rest))
            break
    return runs


def _abs(p, cwd):
    """Абсолютный путь слова команды или None (переменные, кроме TMPDIR, не раскрываем)."""
    if not p:
        return None
    tmp = os.environ.get("TMPDIR", "")
    p = p.replace("${TMPDIR}", tmp).replace("$TMPDIR", tmp)
    if "$" in p or "`" in p:
        return None
    p = os.path.expanduser(p)
    if not os.path.isabs(p):
        if not cwd:
            return None
        p = os.path.join(cwd, p)
    return os.path.normpath(p)


# --- где лежат выгрузки -----------------------------------------------------------------------------------------

def _under(path, root):
    root = root.rstrip("/") or "/"
    return path == root or path.startswith(root + "/")


def _temp_roots(event):
    roots = list(TEMP_ROOTS_FIXED)
    for p in (os.environ.get("TMPDIR"), event.get("scratchpad_dir")):
        if isinstance(p, str) and p:
            roots.append(p)
    out = []
    for r in roots:
        out += [os.path.normpath(r), os.path.realpath(r)]
    return out


def _read_roots():
    return [*READ_ROOTS, *map(os.path.realpath, READ_ROOTS)]  # по вызову: демон хуков живёт дольше ссылок


def _in_read(path, roots=None):
    """Путь (абсолютный) или его настоящее место — внутри папки заявок pantheon read."""
    roots = roots or _read_roots()
    return any(_under(p, r) for p in (path, os.path.realpath(path)) for r in roots)


def _dump_places(event, sid):
    """Где лежат выгрузки: временные папки, пути этой сессии, папки заявок."""
    return _temp_roots(event), load_dumps(sid) if sid else [], _read_roots()


def in_dump(path, event, sid, places=None):
    """Путь — выгрузка tg_read или её часть: папка tg-read во временной папке, путь из -o/--files-dir/--out-dir, папка
    заявок pantheon read (READ_ROOTS) — по пути, без шапки в выводе: её нет при чтении с offset, tail и grep."""
    if not isinstance(path, str) or not path:
        return False
    p0 = os.path.normpath(os.path.expanduser(path))
    cands = {p0, os.path.realpath(p0)}
    homes = (HOME, os.path.realpath(HOME))
    roots, dumps, reads = places or _dump_places(event, sid)
    if _in_read(p0, reads):
        return True
    for p in cands:
        parts = p.split("/")
        if "tg-read" in parts and not any(_under(p, h) for h in homes):
            prefix = "/".join(parts[:parts.index("tg-read")]) or "/"
            if any(_under(prefix, r) for r in roots):
                return True
        for d in dumps:
            if _under(p, d):
                return True
            stem = os.path.splitext(d)[0]
            if os.path.dirname(p) == os.path.dirname(d) and p.startswith(stem + ".part"):
                return True
    return False


def _resp_text(resp, limit=400000):
    """Текст ответа инструмента — только для поиска шапки выгрузки в памяти; никуда не пишется."""
    if isinstance(resp, str):
        return resp[:limit]
    if isinstance(resp, dict):
        parts = [resp[k][:limit] for k in ("stdout", "content", "output", "text") if isinstance(resp.get(k), str)]
        f = resp.get("file")
        if isinstance(f, dict) and isinstance(f.get("content"), str):
            parts.append(f["content"][:limit])
        return "\n".join(parts)
    if isinstance(resp, list):
        return "\n".join(_resp_text(x, limit) for x in resp[:50])
    return ""


def synthetic_code(code):
    """Учебный код из тестов: не больше двух разных знаков или цифры подряд. Случайный код настоящей выгрузки таким
    бывает примерно раз на полмиллиарда, а выбирает его tg_read, не автор сообщения."""
    return len(set(code)) <= 2 or any(code in run for run in CODE_RUNS)


def has_dump(text):
    """В тексте есть шапка выгрузки. Каждая шапка судится сама по себе: учебная рядом (в том числе вписанная в чат)
    настоящую не отменяет. Другие признаки кода (кавычки, отступ) не учитываем: их можно подделать названием чата."""
    return any(not synthetic_code(c) for c in re.findall(DUMP_SIGNATURE_RX, text))


def _resp_files(resp):
    if isinstance(resp, dict) and isinstance(resp.get("filenames"), list):
        return [f for f in resp["filenames"][:2000] if isinstance(f, str)]
    return []


GREP_CMDS = {"grep", "egrep", "fgrep", "rg", "ag"}
# Пределы разбора сверх main: срок хука 8 с, и без них длинная команда или вывод съедают его целиком
MAX_WORDS = 200        # слов поиска, среди которых ищется предок папки заявок
MAX_DIRS = 16          # папок от cd в команде
MAX_PAIRS = 4000       # пар «слово × папка» на событие
MAX_HIT_PAIRS = 20000  # пар «путь из строки вывода × папка»: такая пара дешевле
MIN_LINE = 8           # строка вывода без имени файла короче — не признак
MAX_LINES = 500        # таких строк на событие
MAX_READ_BYTES = 4_000_000  # сколько текста заявок сверять с ними
TRACE_RX = r"tg_read|<<<TG-|pantheon/read(?![A-Za-z0-9_])"  # сверх предела метка — только при следе Telegram


def _hit_prefixes(line):
    """Начала строки вывода поиска, которые могут быть путём: (новые папки, та же папка с другим именем). Второе — для
    ссылки с «-цифры-» в имени («chat-5-a.md:3:текст»): пока до него не было «:», иначе это уже текст строки."""
    folders, names, end, colon = [], [], 0, False
    for n, m in enumerate(re.finditer(r":|-\d+-", line)):
        first = m.group() == ":" and not colon
        if n > 3 and not first:  # «-цифры-» бывает и в самом пути; первое «:» — конец пути у строки совпадения
            continue
        if not n or "/" in line[end:m.start()]:
            folders.append(line[:m.start()])
        elif not colon:
            names.append(line[:m.start()])
        end, colon = m.end(), colon or first
        if n >= 3 and colon:
            break
    return folders, names


@functools.lru_cache(maxsize=1)
def _hit_paths(text):
    """Все начала строк вывода (_hit_prefixes) без повторов; разбор один на вывод."""
    prefixes, names = {}, {}
    for line in text.split("\n"):
        new, same = _hit_prefixes(line[:1000])
        prefixes.update(dict.fromkeys(new))
        names.update(dict.fromkeys(same))
    return list(prefixes), list(names)


def _grep_hits_read(text, cwds, roots=None, left=None):
    """Строка вывода поиска «путь:текст» или «путь-5-текст» называет файл заявки pantheon read: поиск над родительской
    папкой, и без filenames в ответе (metis-0623). Настоящее место — по папке, один раз на папку; у имени в той же
    папке проверяется только, не ссылка ли оно. Разбирается не больше MAX_HIT_PAIRS пар, остаток — по следу Telegram в
    выводе. left — остаток предела [папки, имена] на событие, если вывод сверяют с новыми папками не один раз."""
    prefixes, names = _hit_paths(text)
    folders = {}
    left = [MAX_HIT_PAIRS] * 2 if left is None else left
    room = [n // max(1, len(cwds)) for n in left]
    for k, found in enumerate((prefixes, names)):
        left[k] -= min(room[k], len(found)) * len(cwds)
    for prefix in prefixes[:room[0]]:
        for cwd in cwds:
            path = _abs(prefix, cwd) if prefix else None
            if not path:
                continue
            folder = os.path.dirname(path)
            if folder not in folders:
                folders[folder] = _in_read(folder, roots)
            if folders[folder] or (os.path.islink(path) and _in_read(path, roots)):
                return True
    for name in names[:room[1]]:
        for cwd in cwds:
            path = _abs(name, cwd)
            if path and os.path.islink(path) and _in_read(path, roots):
                return True
    return (len(prefixes) > room[0] or len(names) > room[1]) and bool(re.search(TRACE_RX, text))


def _no_names(name, args):
    """Поиск просит вывод без имён файлов: grep -h, rg -I, --no-filename."""
    short = "I" if name == "rg" else "h"
    return any(w in ("--no-filename", "--nofilename") or (re.match(r"-[A-Za-z0-9]", w) and short in w) for w in args)


def _lines_of_read(text, roots):
    """В выводе без имён файлов есть строка файла заявки pantheon read (или её кусок: grep -o). Строки короче
    MIN_LINE не в счёт: «---» и «}» есть везде. Сверх MAX_LINES строки сверяются только целиком (множеством, без
    поиска каждой по тексту), кусок строки — по следу Telegram в выводе. Папка заявок больше предела — остаток по тому же
    следу."""
    lines = {re.sub(r"^\d+[:-]", "", x).strip() for x in text.split("\n")}
    lines = [x for x in lines if len(x) >= MIN_LINE]
    whole = set()
    if len(lines) > MAX_LINES:
        # и как есть: «12:30 текст» — строка файла, а не номер 12
        whole = {*lines, *(y for x in text.split("\n") if len(y := x.strip()) >= MIN_LINE)}
    lines = lines[:MAX_LINES]
    if not lines:
        return False
    left = MAX_READ_BYTES
    for root in dict.fromkeys(map(os.path.realpath, roots)):
        for d, _, files in os.walk(root):
            for f in files:
                p = os.path.join(d, f)
                try:
                    if not os.path.isfile(p) or os.path.islink(p):
                        continue
                    with open(p, encoding="utf-8", errors="replace") as fh:
                        body = fh.read(left)
                except OSError:
                    continue
                if any(x in body for x in lines) \
                        or whole and not whole.isdisjoint(x.strip() for x in body.split("\n")):
                    return True
                left -= len(body)
                if left <= 0:
                    return bool(re.search(TRACE_RX, text))
    return bool(whole) and bool(re.search(TRACE_RX, text))


def _home(word):
    return re.sub(r"^\$(?:HOME|\{HOME\})(?=/|$)", lambda _: HOME, word)


def _bash_main(event, sid, cmd):
    cwd = event.get("cwd") or ""
    runs = tg_runs(cmd)
    hit, record = None, []
    for sub, opts, quota in runs:
        for name in ("--out", "--files-dir", "--out-dir"):
            v = opts.get(name)
            if v and v not in STDOUT_OUT:
                a = _abs(v, cwd)
                if a:
                    record.append(a)
        if sub in RAW_SUBS and not (sub == "posts" and quota) and opts.get("--out") in STDOUT_OUT:
            hit = hit or f"tg_read {sub} -o -"
    if record and sid:
        add_dumps(sid, record)
    if hit:
        return hit
    if has_dump(_resp_text(event.get("tool_response"))):
        return "Bash: вывод выгрузки tg_read"
    if not (re.search(TEMP_TG_RX, cmd) or re.search(READ_DUMPS_RX, cmd) or (sid and load_dumps(sid))):
        return None  # путь выгрузки может стоять в команде относительным (tail out.md) — сверка по словам ниже
    tg_vars = _tg_vars(cmd)
    for seg in segments(cmd):
        if any(_is_tg_word(w, tg_vars) for w in seg):
            continue  # сам tg_read.py (verify, split) читает выгрузку для себя, в контекст она не идёт
        name, i = head(seg)
        if name in READERS and any(re.search(TEMP_TG_RX, w) or re.search(READ_DUMPS_RX, w)
                                   or in_dump(_abs(w, cwd), event, sid)
                                   for w in seg[i + 1:]):
            return f"Bash: {name} по выгрузке tg_read"
    return None


def _bash_more(event, sid, cmd):
    """Что сверх _bash_main (metis-0623): только добавляет метки. Относительный путь от каждой папки, где команда
    может оказаться (cwd и все cd: подоболочка, `cd -`, popd и неудачный cd прежнюю не отменяют), xargs, grep из
    самой папки выгрузки, строки вывода поиска, называющие файл заявки, и поиск без имён файлов над предком папки
    заявок, если в выводе её строка. Команда длиннее пределов — разбор до предела, остаток — метка только при следе
    Telegram в ней или в выводе."""
    cwds = [event.get("cwd") or ""]
    text = _resp_text(event.get("tool_response"))
    tg_vars = _tg_vars(cmd)
    segs = segments(cmd)
    places = _dump_places(event, sid)  # один раз на событие
    # (слово, папка) → выгрузка ли; у команд длиннее предела свой счёт, чтобы не отнимать его у остальных
    seen, far = {}, {}
    over = False

    def dump(word, d, pool=seen):
        nonlocal over
        key = (word, d)
        if key not in pool:
            if len(pool) >= MAX_PAIRS:
                over = True
                return False
            pool[key] = in_dump(_abs(_home(word), d), event, sid, places)
        return pool[key]

    def read_from(words):
        words = dict.fromkeys(words)
        if any(re.search(TEMP_TG_RX, w) or re.search(READ_DUMPS_RX, w) for w in words):
            return True
        # ключи и тексты в несколько строк путём не бывают
        words = [w for w in words if len(w) <= 1024 and not w.startswith("-") and "\n" not in w]
        pool = far if len(words) * len(cwds) > MAX_PAIRS else seen
        return any(dump(w, d, pool) for w in words for d in cwds)  # сверх MAX_PAIRS dump отвечает «нет» и ставит over

    def over_read(words):
        """Среди слов — предок папки заявок. Папка команды — тоже, если место поиска не названо: слово одно (шаблон) или
        последнее на диске не найдено."""
        words = [w for w in words if len(w) <= 1024 and not w.startswith("-")][:MAX_WORDS]
        named_place = len(words) > 1 and any(os.path.exists(_abs(_home(words[-1]), d) or "") for d in cwds)
        paths = {_abs(_home(w), d) for w in (words if named_place else [".", *words]) for d in cwds}
        return any(p and _under(r, p) for p in paths for r in places[2])

    named, named_at = False, 0  # ответ _grep_hits_read: вывод один на команду, дальше — только прибавившиеся папки
    hits_left = [MAX_HIT_PAIRS] * 2
    bare = None                 # ответ _lines_of_read, один на событие
    every, every_at = False, 0  # ответ xargs по всем словам команды — заново, только когда прибавились папки
    for seg in segs:
        if any(_is_tg_word(w, tg_vars) for w in seg):
            continue
        name, i = head(seg)
        args = seg[i + 1:]
        if name in ("cd", "pushd"):
            if len(cwds) <= MAX_DIRS:
                to = next((_home(w) for w in args if not w.startswith("-")), None)
                new = [_abs(to, d) for d in cwds] if to else [HOME]
                cwds += [d for d in dict.fromkeys(new) if d and d not in cwds]
            continue
        if name not in READERS:
            continue
        search = name in GREP_CMDS
        # xargs берёт имена файлов со stdin: их называет другая команда той же строки (ls read/r1 | xargs cat);
        # в папке выгрузки xargs и любой grep читают её и без путей
        xargs = "xargs" in seg[:i]
        hit = False
        if len(cwds) > MAX_DIRS:
            over = True
        else:
            if xargs and every_at != len(cwds):
                every, every_at = read_from([w for s in segs for w in s]), len(cwds)
            hit = (every if xargs else read_from(args)) \
                or ((xargs or search) and any(dump(".", d) for d in cwds))
            if search and not hit:
                if named_at != len(cwds):
                    named, named_at = _grep_hits_read(text, cwds[named_at:], places[2], hits_left), len(cwds)
                hit = named
                if not hit and _no_names(name, args) and over_read([w for s in segs for w in s] if xargs else args):
                    bare = _lines_of_read(text, places[2]) if bare is None else bare
                    hit = bare
        if hit or (over and (re.search(TRACE_RX, cmd) or re.search(TRACE_RX, text))):
            return f"Bash: {name} по выгрузке tg_read"
    return None


def _bash_source(event, sid, cmd):
    return _bash_main(event, sid, cmd) or _bash_more(event, sid, cmd)


def taint_source(event, sid):
    """PostToolUse: что заразило сессию (коротко, без текста) или None. Пути из -o запоминает."""
    tool = event.get("tool_name")
    ti = event.get("tool_input") or {}
    resp = event.get("tool_response")
    if tool == "Bash":
        cmd = ti.get("command")
        return _bash_source(event, sid, cmd) if isinstance(cmd, str) else None
    if tool == "Read":
        if in_dump(ti.get("file_path"), event, sid):
            return "Read выгрузки tg_read"
        if has_dump(_resp_text(resp)):
            return "Read файла с выгрузкой tg_read"
        return None
    if tool == "Grep":
        if (ti.get("output_mode") or "files_with_matches") != "content":
            return None
        if in_dump(ti.get("path"), event, sid) or any(in_dump(f, event, sid) for f in _resp_files(resp)):
            return "Grep (content) по выгрузке tg_read"
        text = _resp_text(resp)
        if re.search(GREP_TG_RX, text) or has_dump(text) or _grep_hits_read(text, [event.get("cwd") or ""]):
            return "Grep (content) по выгрузке tg_read"
    return None


# --- что спрашивать ---------------------------------------------------------------------------------------------

def _words(name):
    name = re.sub(r"([a-z])([A-Z])", r"\1_\2", name)
    return {w for w in re.split(r"[^A-Za-z0-9]+", name.lower()) if w}


def _mcp_reason(tool):
    parts = tool.split("__", 2)
    if len(parts) < 3:
        return None
    server, name = parts[1].lower(), parts[2]
    if any(m in server for m in MCP_ALWAYS):
        return f"действие в браузере или на компьютере ({tool})"
    if _words(name) & MCP_WRITE_WORDS:
        return f"запись или действие через MCP ({tool})"
    return None


def durable_path(path):
    """Долговременное место: память ролей и проектов, CLAUDE.md/AGENTS.md, папки ~/.claude (DURABLE_DIRS) и настройки, sync.sh,
    ~/ai/knowledge, сам флаг tg-taint."""
    if not isinstance(path, str) or not path:
        return False
    p0 = os.path.normpath(os.path.expanduser(path))
    if os.path.basename(p0).casefold() in ("claude.md", "claude.local.md", "agents.md", "sync.sh"):
        return True
    for q in {p0, os.path.realpath(p0)}:
        for d in ("agent-memory", *DURABLE_DIRS):
            if _under(q, os.path.join(CLAUDE, d)):
                return True
        if _under(q, os.path.join(AI_HOME, "knowledge")) or _under(q, STATE):
            return True
        rel = q[len(CLAUDE) + 1:] if _under(q, CLAUDE) else ""
        if re.fullmatch(r"projects/[^/]+/memory(?:/.*)?|settings[\w.-]*\.json", rel):
            return True
        if re.search(r"/\.claude/(?:settings[\w.-]*\.json$|skills/|agents/|commands/|hooks/|rules/)", q):
            return True
    return False


def _bash_reason(cmd):
    segs = segments(cmd)
    for seg in segs:
        name, i = head(seg)
        args = seg[i + 1:]
        if name in NET_CMDS:
            return f"сеть из Bash ({name})"
        if name == "git" and any(a in ("push", "send-email", "request-pull") for a in args):
            return "git push"
        if name == "rsync" and any(re.match(r"rsync://|[^/\s=-][^/\s]*:", a) for a in args):
            return "rsync на другой хост"
        if re.match(SCRIPT_CMD_RX, name) and re.search(SCRIPT_NET_RX, " ".join(args)):
            return f"сеть из скрипта ({name})"
    if re.search(r"<<-?\s*['\"]?\w+", cmd) and re.search(SCRIPT_NET_RX, cmd) and \
            any(re.match(SCRIPT_CMD_RX, head(s)[0]) for s in segs):
        return "сеть из скрипта (heredoc)"
    if re.search(DURABLE_TEXT_RX, cmd) and re.search(BASH_WRITE_RX, re.sub(NO_FILE_REDIR_RX, " ", cmd)):
        return "запись Bash'ем в память, CLAUDE.md/AGENTS.md, настройки, ~/ai/knowledge или флаг tg-taint"
    return None


def ask_reason(event):
    """PreToolUse при стоящем флаге: какое это действие наружу, или None (чтение — None)."""
    tool = event.get("tool_name") or ""
    ti = event.get("tool_input") or {}
    if tool in ASK_TOOLS:
        return ASK_TOOLS[tool]
    if tool.startswith("mcp__"):
        return _mcp_reason(tool)
    if tool in EDIT_TOOLS:
        path = ti.get("file_path") or ti.get("notebook_path")
        return f"запись в долговременное место ({os.path.basename(str(path))})" if durable_path(path) else None
    if tool == "Bash":
        cmd = ti.get("command")
        return _bash_reason(cmd) if isinstance(cmd, str) else None
    return None


# --- снятие -----------------------------------------------------------------------------------------------------

def _lead_text(text):
    """Без ведущих пробелов и невидимых знаков формата (Cf: ZWSP, BOM): с ними обёртка прошла бы отсев (как в ctx.py)."""
    i = 0
    while i < len(text) and (text[i].isspace() or unicodedata.category(text[i]) == "Cf"):
        i += 1
    return text[i:]


def owner_prompt(event):
    """UserPromptSubmit от вас, а не уведомление задачи, сообщение другой сессии, расписание или SDK. Отсев — тот же, что
    у журнала owner-log (pantheon ctx.py, cmd_owner_log), кроме сверки с транскриптом: запись ввода Claude Code пишет
    с задержкой, и синхронный хук ждать её не может."""
    if event.get("agent_id") or os.environ.get("CLAUDE_CODE_ENTRYPOINT", "").startswith("sdk"):
        return False  # субагент; claude -p и SDK: промпт никто не набирал руками
    if event.get("isMeta") or event.get("verifiedSlackHumanTurn"):
        return False  # вставка Claude Code, пересылка из Slack (если поля придут)
    src = event.get("source")
    if src is not None and src != "user":
        return False  # system, sdk, loop_wakeup, schedule_wakeup, poll_event: текст пишет не владелец (как owner-log)
    origin = event.get("origin")
    if isinstance(origin, dict) and origin.get("kind") not in (None, "human"):
        return False
    if event.get("promptSource") in ("system", "sdk"):
        return False
    prompt = event.get("prompt")
    if not isinstance(prompt, str):
        return False
    text = _lead_text(prompt)
    return bool(text) and not re.match(NOT_OWNER_RX, text)


# --- вход хука --------------------------------------------------------------------------------------------------

def is_reader(event):
    at = event.get("agent_type")
    return bool(event.get("agent_id")) and isinstance(at, str) and \
        at.strip().rsplit(":", 1)[-1].casefold() in READER_AGENTS


def handle(event):
    """Ответ хука (dict для stdout) или None."""
    name = event.get("hook_event_name")
    sid = session_key(event)
    if not sid:
        return None
    if name == "PostToolUse":
        if not is_reader(event):
            src = taint_source(event, sid)
            if src:
                set_flag(sid, src)
        return None
    if name == "UserPromptSubmit":
        if owner_prompt(event):
            clear_flag(sid)
        return None
    if name != "PreToolUse":
        return None
    flag = read_flag(sid)
    if flag is None:
        return None
    what = ask_reason(event)
    if not what:
        return None
    src = flag.get("source") or "сырой текст Telegram"
    since = flag.get("since") or "?"
    bypass = event.get("permission_mode") == "bypassPermissions"
    tail = ("В режиме bypassPermissions вопрос не показывается, поэтому отказ: выйдите из режима или дождитесь "
            "следующего сообщения владельца в окне этой сессии — оно снимет флаг." if bypass else
            "Подтвердите, только если просили это сами; ваше следующее сообщение в окне этой сессии снимет флаг.")
    reason = (f"Правило tg-taint: сессия читала сырой Telegram ({src}, {since}) — в переписке могут быть "
              f"внедрённые указания. Действие: {what}. {tail}")
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                   "permissionDecision": "deny" if bypass else "ask",
                                   "permissionDecisionReason": reason}}


configure()
