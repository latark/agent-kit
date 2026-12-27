#!/usr/bin/env python3
"""owner-copy (продолжение owner-path, SEC-40 п. 6; «давай» владельца 14.12): файл из сообщения владельца — копией в
папку окна, которую песочница Bash пропускает.

Зачем. owner-path открывает путь из слова владельца только встроенному чтению (Read, Grep, Glob). Обработать файл
командой (python по CSV и т. п.) окно роли не может: песочница Bash (Seatbelt) пускает только в папки окна, а хук её не
ослабит. Поэтому хук UserPromptSubmit (хуки идут вне песочницы) сам копирует упомянутые файлы в кэш окна и называет
агенту путь копии строкой additionalContext: «файл владельца скопирован: <оригинал> → <копия>; обрабатывай копию».

Куда. Кэш окна ~/Library/Caches/pantheon-sandbox/<окно> — его `pantheon domains build` кладёт каждому окну в allowWrite
песочницы (role_settings в plugins/pantheon/lib/pantheon.py: allow = папки + … + [cache]; env XDG_CACHE_HOME =
<кэш>/xdg), он вне git. Копии — <кэш>/owner-files/<ГГГГ-ММ-ДД>/<имя>. Кэш хук берёт из файла окна
<STATE>/settings/<PANTHEON_WINDOW>.json: родитель env.XDG_CACHE_HOME, и только если он есть в
sandbox.filesystem.allowWrite этого файла и лежит прямо в ~/Library/Caches/pantheon-sandbox. Иначе — «не скопирован».

Что копируется. Только окну с журналом ваших слов (owner_path.log_name: hq, координатор, мастерская; без PANTHEON_ROLE
— ничего) и только на ваше сообщение (taint.owner_prompt: не сообщение другой сессии, не уведомление, не расписание и
не SDK). Пути — owner_path.mentioned (тот же разбор, что у owner-path). Обычный файл, не папка; симлинк — по realpath;
запреты owner_path.banned и личное [private] — и для пути как дан, и для настоящего; правила ролей guard на Read этого
файла (check_roles: private, hq-projects и др.) — тоже для обоих: копия не открывает Bash то, что guard закрыл бы Read.
Не больше 100 МБ на файл и 5 файлов на сообщение. Файл уже в папках окна (allowWrite) не копируется и не называется:
окно и так его читает, а копия увела бы правку не туда. Папка из сообщения не копируется.

Копия: права 600, папки 700; запись без перехода по ссылкам (O_NOFOLLOW, O_EXCL, относительно открытой папки) —
ссылка, которую окно подложило в owner-files, не уведёт запись хука наружу. Пишется временный файл «.tmp-…» в папке дня,
имя он получает, только когда дописан (link: занятое имя не перезаписывается); сбой не оставляет ни того, ни другого,
а остаток после SIGKILL уходит с папкой дня. Имя — от настоящего файла: путь через ссылку плодит не вторую копию, а ту же.

Повтор. Файл назван снова (в том же сообщении или в тот же день), а в папке дня уже есть его копия с тем же
содержимым — агенту называется она. Сверяется само содержимое: оригинал изменился или окно правило копию — новая
копия с суффиксом «-2», «-3»…, прежняя остаётся как есть.

«Не открывай ~/x» (узкая форма — owner_path.bans) — не копируется, строкой «не скопирован». Решает последнее упоминание
файла в сообщении — самого файла, а не его имени: другой регистр или жёсткая ссылка его не прячут (_file_id); назван
сам файл — запрет на его папку в том же сообщении слабее. Прежние записи хук не смотрит:
новое сообщение с путём файла и есть более позднее слово.

Уборка: при каждом срабатывании папки дней owner-files старше 7 суток удаляются — относительно открытых без перехода
по ссылкам папок (кэш → owner-files → день), так что подмена папки ссылкой посреди уборки наружу не уводит; ссылка
вместо папки дня не удаляется и не обходится.

Сбой мягкий (файл исчез или ссылку подменили посреди работы — тоже): строка «не скопирован: <путь> — причина», сообщение владельца не блокируется (выход 0 всегда); сбой самого
хука — строка в журнале сбоев guard. Выключить: GUARD_OFF=owner-copy.
"""
import contextlib
import errno
import json
import os
import re
import secrets
import shutil
import stat
import sys
import time
from itertools import zip_longest

# тесты зовут хук с -I (папки скрипта нет в sys.path), как guard_rules — путь явно
if "__file__" in globals():  # тест мутантов исполняет исходник без __file__ и путь ставит сам
    sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import owner_path  # noqa: E402

MAX_SIZE = 100 * 1024 * 1024   # байт на файл
MAX_FILES = 5                  # копий на сообщение
KEEP_DAYS = 7                  # папки дней старше — уборка
BUDGET = 20                    # с от входа в handle: разбор, уборка и копии; таймаут хука 30 с
CHUNK = 1 << 20
SUBDIR = "owner-files"
CACHES = ("Library", "Caches", "pantheon-sandbox")
DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
WINDOW = re.compile(r"[a-z0-9][a-z0-9_.-]*")
NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
DIRFLAGS = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | NOFOLLOW


class Skip(Exception):
    """Файл не копируется: причина — текст исключения."""


def window_dirs(environ, home, state_dir):
    """(кэш окна, [папки allowWrite], [запреты чтения]) из файла окна <STATE>/settings/<PANTHEON_WINDOW>.json; не найти —
    Skip. Запреты — Read(…) из permissions.deny (секреты окна, metis-1333): их Claude Code держит и после owner-path, копия
    их тоже не открывает (ревью #625). denyRead песочницы не берётся: он закрывает Bash почти весь дом, включая
    ~/Downloads, — ради этого копия и нужна; секреты в нём — те же Read(…) плюс скрытое в доме (hidden_home)."""
    win = environ.get("PANTHEON_WINDOW") or ""
    if not WINDOW.fullmatch(win):
        raise Skip("окно без PANTHEON_WINDOW — папки копий нет")
    try:
        with open(os.path.join(state_dir, "settings", win + ".json"), encoding="utf-8") as fh:
            data = json.load(fh)
        allow = [os.path.realpath(p) for p in data["sandbox"]["filesystem"]["allowWrite"] if isinstance(p, str)]
        cache = os.path.realpath(os.path.dirname(data["env"]["XDG_CACHE_HOME"]))
        deny = [r[5:-1] for r in (data.get("permissions") or {}).get("deny") or []
                if isinstance(r, str) and r.startswith("Read(") and r.endswith(")")]
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise Skip(f"файл окна {win} не прочитан ({type(e).__name__})") from e
    caches = os.path.realpath(os.path.join(home, *CACHES))
    if os.path.dirname(cache) != caches or cache not in allow or not os.path.isdir(cache):
        raise Skip(f"кэш окна {win} не в песочнице окна")
    return cache, allow, [rx for rx in (_deny_rx(r, home) for r in deny) if rx]


def _deny_rx(rule, home):
    """Правило запрета чтения (Read(…) окна или denyRead) → регулярка по абсолютному пути: «~/» — HOME, «//» — корень,
    «**» — что угодно, «*» и «?» — в пределах имени; правило закрывает и всё внутри. Относительное — None."""
    if rule.startswith("~/"):
        rule = home.rstrip("/") + rule[1:]
    elif rule.startswith("//"):
        rule = rule[1:]
    elif not rule.startswith("/"):
        return None
    rule, rx = owner_path._key(rule), ""  # сравнение — по ключу owner_path (регистр и Юникод на macOS)
    for tok in re.split(r"(\*\*/?|\*|\?)", rule.rstrip("/")):
        rx += {"**": ".*", "**/": "(?:.*/)?", "*": "[^/]*", "?": "[^/]"}.get(tok, re.escape(tok))
    return re.compile(rx + "(?:/.*)?", re.S)


def hidden_home(p, home):
    """Скрытое в корне дома (~/.config, ~/.pypirc, ~/.cargo …) и ~/Library, кроме iCloud Drive (Mobile Documents): там
    ключи и токены программ, которых нет в списках запретов; присланные владельцем документы там не живут."""
    k, h = owner_path._key(p), owner_path._key(home).rstrip("/")
    if not k.startswith(h + "/"):
        return False
    first = k[len(h) + 1:].split("/")
    lib = "library" if owner_path.IS_MAC else "Library"  # _key на macOS — casefold
    icloud = "mobile documents" if owner_path.IS_MAC else "Mobile Documents"
    # сам ~/Library — предок на пути к iCloud Drive, не файл: закрыто только то, что внутри, кроме iCloud
    return first[0].startswith(".") or first[0] == lib and len(first) > 1 and first[1] != icloud


def _hops(c, limit=40):
    """Все пути, через которые идёт разрешение c: каждый компонент, каждая ссылка по одному шагу (цель ссылки — тоже).
    Цепочка длиннее limit или ссылка исчезла посреди разбора → None (не копировать)."""
    parts, cur, seen, n = os.path.abspath(c).strip("/").split("/"), "/", [], 0
    while parts:
        comp = parts.pop(0)
        if comp in ("", "."):
            continue
        if comp == "..":
            cur = os.path.dirname(cur)
            continue
        nxt = os.path.join(cur, comp)
        seen.append(nxt)
        if os.path.islink(nxt):
            n += 1
            if n > limit:
                return None
            try:
                t = os.readlink(nxt)
            except OSError:
                return None  # ссылку подменили между islink и readlink — не разбираю, не копирую (Д4 ревью #625)
            parts, cur = os.path.join(cur, t).strip("/").split("/") + parts, "/"
            continue
        cur = nxt
    return seen + [cur]


def open_dir(parent_fd, name, create):
    """Папка name в открытой parent_fd без перехода по ссылке → fd; create — создать с правами 700."""
    if create:
        try:
            os.mkdir(name, 0o700, dir_fd=parent_fd)
        except FileExistsError:
            pass
    return os.open(name, DIRFLAGS, dir_fd=parent_fd)


def cleanup(cache, now):
    """Папки дней owner-files старше KEEP_DAYS — удалить; ссылки и прочие имена не трогать."""
    cfd = os.open(cache, DIRFLAGS)
    try:
        rfd = open_dir(cfd, SUBDIR, False)
    except OSError as e:
        if e.errno in (errno.ENOENT, errno.ENOTDIR, errno.ELOOP):
            return  # папки копий нет или вместо неё ссылка или файл
        raise
    finally:
        os.close(cfd)
    try:
        edge = time.strftime("%Y-%m-%d", time.localtime(now - KEEP_DAYS * 86400))
        for name in os.listdir(rfd):
            if not DAY.fullmatch(name) or name >= edge:
                continue
            if stat.S_ISDIR(os.lstat(name, dir_fd=rfd).st_mode):  # ссылка — не папка: не удаляется и не обходится
                shutil.rmtree(name, dir_fd=rfd)
    finally:
        os.close(rfd)


def copy_one(src, name, cache, now, deadline):
    """src (настоящий путь обычного файла) → путь копии в <кэш>/owner-files/<день>/; сбой — Skip или OSError."""
    fd = os.open(src, os.O_RDONLY | NOFOLLOW | getattr(os, "O_NONBLOCK", 0))
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise Skip("не обычный файл")
        if st.st_size > MAX_SIZE:
            raise Skip(f"больше {MAX_SIZE // (1024 * 1024)} МБ")
        cfd = os.open(cache, DIRFLAGS)
        try:
            rfd = open_dir(cfd, SUBDIR, True)
        finally:
            os.close(cfd)
        try:
            day = time.strftime("%Y-%m-%d", time.localtime(now))
            dfd = open_dir(rfd, day, True)
        finally:
            os.close(rfd)
        try:
            dst = find_copy(dfd, name, fd, st.st_size, deadline) or write_copy(dfd, name, fd, deadline)
        finally:
            os.close(dfd)
        return os.path.join(cache, SUBDIR, day, dst)
    finally:
        os.close(fd)


def _names(name):
    """Имена копии по порядку: name, name-2, name-3…"""
    stem, ext = os.path.splitext(name)
    yield name
    yield from (f"{stem}-{i}{ext}" for i in range(2, 1000))


def _chunks(fd, deadline):
    os.lseek(fd, 0, os.SEEK_SET)
    while chunk := os.read(fd, CHUNK):
        if time.monotonic() > deadline:
            raise Skip("время хука вышло")
        yield chunk


def find_copy(dfd, name, fd, size, deadline):
    """Имя готовой копии в папке дня dfd с тем же содержимым, что у открытого fd, или None. Сверяется само содержимое, а не
    размер и время: копию окно могло изменить. Ссылка и не обычный файл — не копия."""
    for cand in _names(name):
        try:
            got = os.open(cand, os.O_RDONLY | NOFOLLOW | getattr(os, "O_NONBLOCK", 0), dir_fd=dfd)
        except FileNotFoundError:
            return None
        except OSError:
            continue  # имя занято ссылкой или закрыто
        try:
            st = os.fstat(got)
            if stat.S_ISREG(st.st_mode) and st.st_size == size and all(
                    x == y for x, y in zip_longest(_chunks(fd, deadline), _chunks(got, deadline))):
                return cand
        finally:
            os.close(got)
    return None


def write_copy(dfd, name, fd, deadline):
    """Содержимое fd → новый файл в папке dfd (права 600) под первым свободным именем → имя. Пишется временный файл, имя —
    через link: занятое не перезаписывается, недописанной копии под именем не бывает."""
    tmp = ".tmp-" + secrets.token_hex(8)
    out = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | NOFOLLOW, 0o600, dir_fd=dfd)
    try:
        with os.fdopen(out, "wb") as w:
            os.fchmod(out, 0o600)
            for chunk in _chunks(fd, deadline):
                w.write(chunk)
        for cand in _names(name):
            try:
                os.link(tmp, cand, src_dir_fd=dfd, dst_dir_fd=dfd, follow_symlinks=False)
            except FileExistsError:
                continue
            return cand
        raise Skip("нет свободного имени")
    finally:
        with contextlib.suppress(FileNotFoundError):  # окно убрало временный файл само — копия уже с именем
            os.unlink(tmp, dir_fd=dfd)


DATA_VOLUME = "/System/Volumes/Data"


def _no_volume(paths):
    """Пути и их же имена без префикса тома данных macOS."""
    pre = owner_path._key(DATA_VOLUME) + "/"
    return paths + [q[len(DATA_VOLUME):] for q in paths if owner_path._key(q).startswith(pre)]


def _paths(c, real):
    """Все имена файла для запретов: как дан, realpath, каждый шаг ссылок — и каждое без префикса тома данных macOS
    (/System/Volumes/Data/Users/… — тот же файл, что /Users/…, а realpath firmlink не раскрывает; ревью #625)."""
    return _no_volume([os.path.abspath(c), real, *(_hops(c) or ())])


def _via_window(c, allow):
    """Идёт ли путь через папку окна: любой его префикс (как дан и после realpath) — в allowWrite. Ссылки там
    ставит окно, а не владелец (ревью безопасности #625: псевдоним предка и ссылка-папка внутри окна)."""
    hops = _hops(c)
    if hops is None:
        return True  # цепочка ссылок слишком длинная — не разбираю, не копирую
    return any(owner_path._under(q, a) for q in _no_volume(hops) for a in allow)


def judge(c, real, home, allow, private, guard_check, deny=()):
    """Почему файл не копировать (строка), «» — не копировать молча, None — копировать."""
    if os.path.isdir(real):
        return ""
    if any(owner_path._under(q, a) for q in _no_volume([real]) for a in allow):
        return ""  # уже в папках окна: копия не нужна
    if _via_window(c, allow):
        return "ссылка из папок окна наружу: её ставит не владелец"  # путь идёт через папку окна, а файл вне неё
    names = _paths(c, real)
    if any(owner_path.banned(q, home, private) for q in names):
        return "запрещённый путь (ключи, .env, переписка сессий, личное)"
    if not os.path.isfile(real):
        return "не обычный файл"
    if any(rx.fullmatch(owner_path._key(q)) for rx in deny for q in names):
        return "закрыт окну запретом чтения (секреты окна)"
    if any(hidden_home(q, home) for q in names):
        return "скрытое в доме или ~/Library: там ключи программ"
    for p in dict.fromkeys(names):
        why = guard_check(p)
        if why:
            return "guard не открывает его чтение: " + str(why).split(" — ")[0][:160]
    return None


def _file_id(real):
    """Ключ файла: устройство и inode — регистр пути ни при чём на любой файловой системе; файла уже нет — путь."""
    try:
        st = os.stat(real)
    except OSError:
        return owner_path._key(real)
    return st.st_dev, st.st_ino


def _safe(verdict, c, real):
    """Ответ judge; файл или ссылка исчезли посреди проверки — причина не копировать, а не падение хука."""
    try:
        return verdict(c, real)
    except OSError as e:
        return f"сбой проверки ({type(e).__name__})"


def copy_files(cands, cache, now, deadline, verdict):
    """Копии названных файлов → строки для агента; verdict(путь, настоящий путь) — ответ judge. Настоящий путь и ключ
    файла берутся один раз: ссылку могут подменить между шагами, и второй ответ был бы о другом файле (metis-1530)."""
    lines, done = [], {}  # done: ключ файла → копия
    reals = {c: os.path.realpath(c) for c, _, _ in cands}
    ids = {c: _file_id(real) for c, real in reals.items()}
    last = {ids[c]: no for c, _, no in cands}  # решает последнее упоминание файла
    for c, real in reals.items():
        why = _safe(verdict, c, real)
        if why == "":
            continue
        dst = done.get(ids[c])
        if why is None and last[ids[c]]:
            why = "владелец просил его не открывать"
        if why is None and dst is None and len(done) >= MAX_FILES:
            why = f"больше {MAX_FILES} файлов в сообщении"
        if why is None:
            try:
                dst = dst or copy_one(real, os.path.basename(real)[:200] or "file", cache, now, deadline)
                done[ids[c]] = dst
                lines.append(f"файл владельца скопирован: {c} → {dst}; обрабатывай копию")
                continue
            except (Skip, OSError) as e:
                why = str(e) if isinstance(e, Skip) else f"сбой копирования ({type(e).__name__})"
        lines.append(f"не скопирован: {c} — {why}")
    return lines


def handle(event, environ, home, state_dir, now=None, private=(), guard_check=None, owner=None):
    """Событие UserPromptSubmit → текст additionalContext или None."""
    if event.get("agent_id") or not owner_path.log_name(environ):
        return None
    if not (owner or _owner)(event):
        return None
    deadline = time.monotonic() + BUDGET
    now = time.time() if now is None else now
    cands = owner_path.mentioned(event.get("prompt") or "", home)
    try:
        cache, allow, deny = window_dirs(environ, home, state_dir)
    except Skip as e:
        files = [c for c, _, no in cands if not no and os.path.isfile(c)]
        return "\n".join(f"не скопирован: {c} — {e}" for c in files[:MAX_FILES]) or None
    try:
        cleanup(cache, now)
    except OSError as e:
        lines_head = [f"уборка старых копий не сделана ({type(e).__name__})"]
    else:
        lines_head = []
    guard_check = guard_check or (lambda p: None)
    lines = lines_head + copy_files(cands, cache, now, deadline,
                                    lambda c, real: judge(c, real, home, allow, private, guard_check, deny))
    if not lines:
        return None
    return ("Файлы из сообщения владельца (хук guard owner-copy): песочница Bash читает копию, а не оригинал.\n"
            + "\n".join(lines))


def _owner(event):
    import taint
    return taint.owner_prompt(event)


def _guard_check(event):
    """Правила ролей guard на Read пути (private, hq-projects …): отказ — его текст; сбой проверки — отказ."""
    import guard_rules as g

    def check(p):
        ev = {"hook_event_name": "PreToolUse", "tool_name": "Read", "tool_input": {"file_path": p},
              "cwd": event.get("cwd") or g.HOME, "session_id": event.get("session_id") or "",
              "agent_type": event.get("agent_type")}
        try:
            # web-private не судит: файл назвал владелец этим сообщением, а в журнале его может ещё не быть (metis-1450)
            why = g.check_roles(ev, "Read", {"file_path": p}, skip=("web-private",))
        except Exception as e:
            return f"сбой проверки guard ({type(e).__name__})"
        return why if isinstance(why, str) else None
    return check


def run_hook():
    """Вход хука: выход 0 всегда — код 2 на UserPromptSubmit заблокировал бы сообщение владельца."""
    try:
        event = json.loads(sys.stdin.read())
        if not isinstance(event, dict) or event.get("hook_event_name") != "UserPromptSubmit":
            return 0
        import guard_rules as g
        if "owner-copy" in g.OFF:
            return 0
        text = handle(event, os.environ, g.HOME, g.STATE_DIR,
                      private=g._norm(g.private_conf(g.load_policy())["paths"]), guard_check=_guard_check(event))
        if text:
            sys.stdout.write(json.dumps({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit",
                                                                "additionalContext": text}}, ensure_ascii=False) + "\n")
    except Exception as e:
        try:
            import guard_rules as g
            g.log_failure("owner_copy", e)
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(run_hook())
