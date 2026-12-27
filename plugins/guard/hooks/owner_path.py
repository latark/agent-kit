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

Запрет владельца сильнее согласия. Форма узкая: повелительное «не открывай», «не читай», «не смотри» (и на «-те»)
вплотную перед путём (между ними — только «файл», «папку», «эти», «ни», «пожалуйста», двоеточие, маркер списка) или
сразу после него («~/x не открывай», «~/x — не открывай», «~/x — личное, не открывай»; причина — из короткого списка
WHY). Запрет идёт дальше по цепочке путей через «,», «;», «и», «или», «ни», новую строку, пока у следующего пути нет
своих слов. «Не открывай ~/» закрывает весь дом. «Не читай ~/x целиком» и «не открывай ~/x в браузере» — о способе, а
не о файле: не запрет (metis-1530). Прочие формулировки («не трогай», «не надо открывать», «все, кроме ~/x»), вопросы и
жалобы не распознаются. В одной записи решает последнее упоминание файла, и точный путь сильнее папки; запрет на
папку закрывает всё внутри. Запрет на файл снимает только более поздняя запись с этим же путём без запрета, а не
папка, где он лежит. Запреты берутся и из записей с пометкой, и из unconfirmed/ (согласия — нет). Журнал пишется в
фоне (owner-log ждёт транскрипт), поэтому запрет действует с задержкой до появления записи; срок у него тот же, 24 часа.

Контекст (HOME, папка состояния, окружение, время) приходит аргументами из guard_rules. Состояние модуля одно —
разбор журнала в памяти процесса (_PARSED): ключ — путь, mtime_ns, размер и inode; срок записей считается заново.
"""
import bisect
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
# запрет чтения рядом с путём (bans): узкая форма, все повторы ограничены — журнал бывает в мегабайт
MAX_PATH = 1024              # знаков в пути: длиннее путей macOS не бывает, а строка без пробелов бывает
AFTER_WINDOW = 200           # знаков после пути, где ищутся его собственные слова
BEFORE_WINDOW = 300          # знаков до пути, где ищутся слова перед перечнем
GAP = 60                     # знаков между запретом и путём и между путями цепочки
NOUN = r"(?:(?:файл|папк)\w{0,3}[ \t]{1,4})?"
MARK = r"(?:(?:[-*•–—]|\d{1,3}[.)])[ \t]{1,4})?"
NI = r"(?:ни[ \t]{1,4})?"
# «пожалуйста» и «эти» между запретом и путём (metis-1530); голая запятая — уже другое: «не открывай, ~/x посчитай»
PLEASE = r"(?:,?[ \t]{0,4}пожалуйста,?[ \t]{0,4})?"
THESE = r"(?:(?:эт(?:и|от|у|их)|т[еу]|тот|вот)[ \t]{1,4}){0,2}"
# причина между путём и запретом: «~/x — личное, не открывай», «~/x: там ключи, не читай»
WHY = (r"(?:(?:(?:это|там)[ \t]{1,4})?(?:(?:личн|секретн|приватн|конфиденциальн)\w{0,4}(?:[ \t]{1,4}(?:данные|файл|папка))?"
       r"|ключи|пароли)[ \t]{0,4}[,:;.—–-]{0,2}[ \t]{0,4})?")
# способ, а не файл — и на этом оборот кончается: «не читай ~/x целиком, посчитай строки»
PARTLY = r"(?:целиком|в[ \t]{1,4}браузер\w{0,2})\b(?=[ \t]{0,4}(?:$|[\r\n.,!;:)—–-]|(?:а|но|и)\b))"
OPEN, CLOSE = "[\"'`«(<\\[{]{0,3}", "[\"'`»)>\\]}]{0,3}"
NOT_READ = re.compile(r"\bне[ \t\xa0]{1,4}(?:открывай|читай|смотри)(?:те)?\b", re.I)
# от запрета до пути: «не открывай ~/x», «не открывай файлы:\n- ~/x»
TO_PATH = re.compile(rf"[ \t]{{0,4}}{PLEASE}{THESE}{NI}{NOUN}(?:(?:файл|папк)\w{{0,3}})?:?[ \t]{{0,4}}"
                     rf"(?:(?:\r?\n[ \t]{{0,8}}){{1,2}}{MARK}{NI})?{OPEN}", re.I)
# между путями цепочки: в строке и с новой строки
NEXT_INLINE = re.compile(rf"{CLOSE}[ \t]{{0,4}}(?:[,;][ \t]{{0,4}}(?:(?:и|или|ни)[ \t]{{1,4}})?|(?:и|или|ни)[ \t]{{1,4}})"
                         rf"{NOUN}{OPEN}", re.I)
NEXT_LINE = re.compile(rf"{CLOSE}[ \t]{{0,4}}[,;]?[ \t]{{0,4}}\r?\n[ \t]{{0,8}}{MARK}{NI}{NOUN}{OPEN}", re.I)
# свои слова пути в строке: «~/b посчитай», «~/b — выписка»; запятая и союз начинают уже другое
OWN_WORDS = re.compile(rf"{CLOSE}[ \t]{{0,4}}(?:[—–:-]{{1,2}}[ \t]{{0,4}})?"
                       rf"(?!(?:и|или|ни|а|но|пожалуйста|пока|вообще)\b|{PARTLY})\w", re.I)
FILLER = re.compile(r"\b(?:и|или|ни|пожалуйста|(?:файл|папк)\w{0,3})\b", re.I)
# после пути — вопрос или только способ чтения (PARTLY): файл не закрыт
QUESTION = re.compile(rf"{CLOSE}[ \t]{{0,4}}(?:\?|{PARTLY})", re.I)
# запрет после пути: «~/x не открывай», «~/x, не открывай его», «~/x — не открывай, там ключи»
FROM_PATH = re.compile(rf"{CLOSE}[ \t]{{0,4}}[,:—–-]{{0,2}}[ \t]{{0,4}}{WHY}", re.I)
NO_OBJECT = re.compile(r"(?:[ \t]{1,4}(?:его|её|ее|их|пока|вообще|пожалуйста)\b){0,3}[ \t]{0,4}"
                       r"(?:$|[\r\n.,!;:)»\"—–-]|(?:а|но|и|там|это|потому)\b)", re.I)
# слова перед перечнем, которые ничего не просят: «файлы ~/a, ~/b не открывай»
LIST_HEAD = re.compile(rf"[ \t]{{0,8}}{MARK}(?:(?:вот|эти|а|и|но|ни)[ \t]{{1,4}}){{0,2}}{NOUN}{OPEN}", re.I)
SENTENCE = re.compile(r"\n|[.!?:;…][ \t]")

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
    """Записи журнала за последние FRESH секунд: [(время, текст, без пометки ли)]. Запись «из будущего» — не заголовок, а
    текст прежней; срок и будущее считаются от now при каждом вызове, из кэша — только разбор."""
    out, cur = [], None
    for t, note, head, lines in _parse_log(path):
        if t <= now + FUTURE:
            cur = [t, note, list(lines)]
            out.append(cur)
        elif cur is not None:
            cur[2] += [head, *lines]
    return [(t, "\n".join(body), not note) for t, note, body in out if now - t <= FRESH]


def _spots(text, home):
    """Пути текста по порядку: [(начало, конец, путь или None — такого нет, папка ли явно)]. У каждого начала («~/», «/») —
    концы до конца строки (пробел, кавычка, скобка), с хвостом без знаков препинания: так находится и путь с пробелами
    в имени. «\\ » — пробел (перетаскивание в терминал). Из концов одного начала (каждый — префикс следующего) берётся
    только самый длинный из существующих: «~/Downloads report.csv» — это файл, а не папка ~/Downloads и слово рядом.
    Папка — явно, только если упоминание оканчивается на «/»."""
    out = []
    for m in PATH_START.finditer(text):
        s, ends, best = m.start(), 0, None
        limit = min(len(text), s + MAX_PATH)
        e = text.find("\n", s, limit)
        e = limit if e < 0 else e
        for i in range(s + 1, e + 1):
            if i < e and not (text[i].isspace() or text[i] in PATH_STOP):
                continue
            raw = text[s:i].rstrip(TRAIL)
            c = raw.replace("\\ ", " ")
            best = best or (s, s + len(raw), None, False)
            if len(c) > 2 or c == "~/":  # дом целиком — только ради запрета: согласием не бывает (wide)
                explicit = c.endswith("/")
                c = os.path.join(home, c[2:]) if c.startswith("~/") else c
                if os.path.exists(c):
                    best = (s, s + len(raw), c, explicit)
            ends += 1
            if ends >= MAX_ENDS or (i < e and text[i] in PATH_STOP):
                break
        if best:
            out.append(best)
        if len(out) >= MAX_PATHS:
            break
    return out


def _line_has_words(text, spots, i):
    """Есть ли в строке пути spots[i] свои слова кроме самих путей и союзов (путь — с начала строки или пункта списка)."""
    pos = spots[i][1]
    end = text.find("\n", pos, pos + AFTER_WINDOW)
    end = min(len(text), pos + AFTER_WINDOW) if end < 0 else end
    rest = ""
    for s, e, _, _ in spots[i + 1:]:
        if s >= end:
            break
        if s >= pos:
            rest, pos = rest + text[pos:s] + " ", e
    return bool(re.search(r"\w", FILLER.sub(" ", rest + text[pos:end])))


def _chain(text, spots, i):
    """Номера путей, на которые идёт запрет перед путём spots[i]: он сам и следующие без своих слов."""
    out = [i]
    for k in range(i + 1, len(spots)):
        gap = (spots[k - 1][1], min(spots[k][0], spots[k - 1][1] + GAP))
        if gap[1] != spots[k][0]:
            break
        if NEXT_LINE.fullmatch(text, *gap):
            own = _line_has_words(text, spots, k)
        elif NEXT_INLINE.fullmatch(text, *gap):
            own = OWN_WORDS.match(text, spots[k][1])
        else:
            break
        if own:
            break
        out.append(k)
    return out


def _listed_before(text, spots, j):
    """Номера путей, на которые идёт запрет после пути spots[j]: он сам и перечень перед ним в той же строке — если перед
    перечнем нет слов («посмотри ~/a, ~/b не открывай» — только ~/b)."""
    k = j
    while k and spots[k][0] - spots[k - 1][1] <= GAP and NEXT_INLINE.fullmatch(text, spots[k - 1][1], spots[k][0]):
        k -= 1
    if k == j:
        return [j]
    frm = max(0, spots[k][0] - BEFORE_WINDOW)
    for m in SENTENCE.finditer(text, frm, spots[k][0]):
        frm = m.end()
    return list(range(k, j + 1)) if LIST_HEAD.fullmatch(text, frm, spots[k][0]) else [j]


def bans(text, spots):
    """Номера путей из spots, которые владелец просил не читать: повелительное «не открывай», «не читай», «не смотри»
    вплотную перед путём или сразу после него. Идём по запретам, а не по путям: текст просматривается один раз."""
    out, starts = set(), [s for s, *_ in spots]
    for m in NOT_READ.finditer(text) if spots else ():
        i = bisect.bisect_left(starts, m.end())  # первый путь после запрета
        got = []
        if i < len(spots) and spots[i][0] - m.end() <= GAP and TO_PATH.fullmatch(text, m.end(), spots[i][0]):
            gap = text[m.end():spots[i][0]]
            line = text[max(0, m.start() - BEFORE_WINDOW):m.start()].rpartition("\n")[2]
            if "\n" not in gap or ":" in gap or not line.strip():  # «~/a не открывай\n~/b …» — про ~/a
                got = _chain(text, spots, i)
        if not got and i and 0 <= m.start() - spots[i - 1][1] <= GAP and FROM_PATH.fullmatch(
                text, spots[i - 1][1], m.start()) and NO_OBJECT.match(text, m.end()):
            got = _listed_before(text, spots, i - 1)
        elif got and QUESTION.match(text, spots[got[-1]][1]):
            got = []  # вопрос или способ чтения, а не запрет файла
        out.update(got)
    return out


def mentioned(text, home):
    """Существующие пути из текста (_spots): [(путь, папка ли явно, просил ли владелец его не читать — bans)]. Повтор
    того же пути стоит на месте последнего упоминания: оно и решает (last_word)."""
    spots = _spots(text, home)
    no, out = bans(text, spots), {}
    for i, (_, _, c, explicit) in enumerate(spots):
        if c is not None:
            x = (c, explicit, i in no)
            out.pop(x, None)
            out[x] = None
    return list(out)


def last_word(said, real):
    """Что одна запись говорит о файле real: said — [(настоящий путь, папка ли, запрет ли)] по порядку. → (о самом
    файле, о папке над ним): True — открыт, False — запрещён, None — не назван. Папка — самая глубокая из названных;
    запрет на неё закрывает всё внутри, согласие — только её собственные файлы."""
    exact, folder, depth = None, None, -1
    for r, is_dir, no in said:
        if _key(r) == _key(real):
            exact = not no
        elif (no or is_dir) and _under(real, r) and len(r) >= depth:
            if no or _key(r) == _key(os.path.dirname(real)):
                folder, depth = not no, len(r)
    return exact, folder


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
    log = os.path.join(state_dir, "owner-log")
    entries = owner_entries(os.path.join(log, name + ".md"), now)
    # неподтверждённое — только ради запретов
    entries += [(t, text, False) for t, text, _ in owner_entries(os.path.join(log, "unconfirmed", name + ".md"), now)]
    via_folder = None  # согласие на папку из более поздней записи: запрет на сам файл оно не снимает
    for t, text, plain in sorted(reversed(entries), key=lambda x: x[0], reverse=True):  # время до секунды: при равном — позднейшая
        said = [(os.path.realpath(c), folder and os.path.isdir(c), no) for c, folder, no in mentioned(text, home)]
        said = [x for x in said if x[2] or _key(x[0]) not in wide]
        exact, folder = last_word(said, real)
        if is_dir and exact and not any(d and not no and _key(r) == _key(real) for r, d, no in said):
            exact = None  # Glob — только в папке, названной явно (оканчивается на «/»)
        if exact is False or exact is None and folder is False and via_folder is None:
            return None  # свежий запрет владельца: ни эта запись, ни прежние чтение не открывают
        if plain and exact:
            return time.strftime("%d.%m %H:%M", time.localtime(t))
        if plain and folder and not is_dir and via_folder is None:
            via_folder = t
    return via_folder and time.strftime("%d.%m %H:%M", time.localtime(via_folder))
