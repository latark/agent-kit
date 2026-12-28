"""Пантеон: копия для Obsidian (pantheon view), коммит ~/ai/pantheon (pantheon commit) и архив доски и тревог
(pantheon archive).

Вынесено из pantheon.py (metis-0586) без изменения поведения. P — модуль pantheon: его ставит загрузчик
pantheon._attach до выполнения этого файла, имена из __all__ становятся именами pantheon.
"""
import contextlib
import os
import re
import stat
import subprocess
import sys
import time
from datetime import datetime, timedelta

__all__ = [
    "VIEW_INBOX", "VIEW_INBOX_LIMIT", "VIEW_INBOX_GROWTH", "view_inbox_count", "view_inbox_check", "view", "PUSH_POST_BUFFER", "PUSH_FAIL_LIMIT", "PUSH_SERVER_ERR", "push_failed", "commit", "data_guard", "_append_ignore", "DATA_MAX_BYTES", "DATA_EXT", "BIG_BYTES", "check_big_files",
    "DONE_HEAD", "DATE_ISO", "DATE_RU", "line_date", "archive", "archive_status",
    "ALERTS_KEEP_DAYS", "ALERTS_MAX_BYTES", "ALERTS_MIN_KEEP", "ALERT_HEAD", "alerts_split",
]


VIEW_INBOX = os.environ.get("PANTHEON_VIEW_INBOX") or os.path.join(P.PANTHEON, "inbox-view")


# Входящие копии (inbox-view): обычно пусты или единицы. Больше предела или рост за проход — тревога (metis-0920:
# 7779 файлов накопилось за дни, никто не заметил).
VIEW_INBOX_LIMIT = 200
VIEW_INBOX_GROWTH = 20


def view_inbox_count(inbox=None):
    n = 0
    for _d, _dirs, files in os.walk(inbox or VIEW_INBOX):
        n += len(files)
    return n


def view_inbox_check():
    """Тревога, если во входящих больше VIEW_INBOX_LIMIT файлов или их стало на VIEW_INBOX_GROWTH+ больше, чем в
    прошлом проходе. Число хранится в STATE/view-inbox.json. → число файлов."""
    n = view_inbox_count()
    f = P.path("view-inbox.json")
    rec = P.read_json(f)
    prev = rec.get("n") if isinstance(rec, dict) else None
    prev = prev if isinstance(prev, int) else n
    P.write_json(f, {"n": n, "t": P.now()})
    if n > VIEW_INBOX_LIMIT or n - prev >= VIEW_INBOX_GROWTH:
        P.alert_once("view-inbox", n, f"{VIEW_INBOX}: {n} файлов (было {prev}, предел {VIEW_INBOX_LIMIT}) — копия для "
                   "Obsidian переносит что-то лишнее; разбор — view-sync.sh, уборка — scripts/inbox-view-cleanup.py",
                   "pantheon-view", note="Входящие копии Obsidian разрослись")
    else:
        P.clear_once("view-inbox")
    return n


def view(quiet=False):
    if not os.path.isdir(P.PANTHEON):
        return 0
    asked, mark = time.time(), P.path("view-done.json")
    with P.lock("view"):
        # metis-1442: проход, начатый после этой просьбы, пока она ждала lock, уже всё скопировал — серия правок подряд
        # даёт два прохода (по 1,7 с процессора), а не по одному на правку
        done = P.read_json(mark, {}).get("started")
        if isinstance(done, (int, float)) and asked <= done <= time.time():
            return 0
        started = time.time()
        rc = subprocess.run(["/bin/zsh", os.path.join(P.LIB, "view-sync.sh"), P.PANTHEON, P.VIEW, VIEW_INBOX],
                            capture_output=quiet).returncode
        with contextlib.suppress(OSError):
            view_inbox_check()
        if rc == 0:
            with contextlib.suppress(OSError):
                P.write_json(mark, {"started": started})
    return rc


# push большого коммита по HTTPS упирается в буфер git (по умолчанию 1 МБ → «RPC failed; HTTP 400/413»): буфер 150 МБ
# задаётся ключом -c на каждый push, ~/.gitconfig не правится (metis-0133)
PUSH_POST_BUFFER = 157286400
PUSH_FAIL_LIMIT = 3
# отказ сервера, а не отсутствие сети: HTTP 4xx/5xx, RPC failed, обрыв при передаче пакета
PUSH_SERVER_ERR = re.compile(r"returned error: [45]\d\d|\bHTTP/?[\d.]*\s*[45]\d\d|RPC failed|"
                             r"remote end hung up|pack-objects died|send-pack: unexpected disconnect", re.I)


def push_failed(stderr):
    """Неудача push, не похожая на «нет сети», считается подряд: на 3-й — тревога (ошибка не исчезнет сама,
    как исчезает отсутствие сети); без сети счётчик не растёт и не сбрасывается."""
    if not PUSH_SERVER_ERR.search(stderr or ""):
        return
    f = P.path("push-fail.json")
    n = int(P.read_json(f).get("n") or 0) + 1
    P.write_json(f, {"n": n, "t": P.now()})
    if n >= PUSH_FAIL_LIMIT:
        P.alert_once("push-fail", PUSH_FAIL_LIMIT, f"~/ai/pantheon: push не проходит {n} раза подряд "
                   f"({(stderr.strip().splitlines() or [''])[-1][:200]}) — это не обрыв сети, нужен разбор",
                   "pantheon-commit", note="~/ai/pantheon: push не проходит несколько раз подряд")


# Данные не в git (metis-0846): большой файл или архив/таблица во входящих навсегда остаётся в истории, а GitHub не
# принимает файл больше 100 МБ — и push плана встаёт целиком.
DATA_MAX_BYTES = 5 * 1024 * 1024
DATA_EXT = (".zip", ".7z", ".rar", ".csv", ".xlsx", ".parquet")


def _in_inbox(rel):
    parts = rel.split("/")
    return parts[0] == "inbox" or (len(parts) > 2 and parts[0] == "directions" and parts[2] == "inbox")


def _ignore_line(name):
    """Имя файла как строка .gitignore: от корня папки, спецзнаки экранированы. Перевод строки в имени в .gitignore не
    записать (строка кончилась бы) — на его месте `?`: он совпадает с любым знаком, кроме «/», и с переводом строки."""
    return "/" + re.sub(r"([\\*?\[\]!# ])", r"\\\1", name).replace("\n", "?")


def _append_ignore(folder, name):
    """Дописать строку для name в .gitignore папки folder (путь от корня плана). Ссылка в любой части пути, на папке или
    на самом .gitignore — не пишем (запись ушла бы в чужой файл). Путь проходит по частям через dir_fd и O_NOFOLLOW:
    папку между проверкой и записью не подменить ссылкой. → записано ли (False — папку пропустили)."""
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | os.O_NOFOLLOW
    try:
        dfd = os.open(P.PANTHEON, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    except OSError:
        return False
    try:
        for part in filter(None, folder.split("/")):
            try:
                nfd = os.open(part, flags, dir_fd=dfd)
            except OSError:
                return False
            os.close(dfd)
            dfd = nfd
        try:
            fd = os.open(".gitignore", os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o644, dir_fd=dfd)
        except OSError:
            return False
    finally:
        os.close(dfd)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return False
        glue = b"\n" if st.st_size and os.pread(fd, 1, st.st_size - 1) != b"\n" else b""
        os.write(fd, glue + _ignore_line(name).encode() + b"\n")
    finally:
        os.close(fd)
    return True


def data_guard():
    """Перед `git add`: неотслеживаемый файл больше DATA_MAX_BYTES (где угодно) или с расширением DATA_EXT во входящих
    (inbox/, directions/*/inbox/) → строка в .gitignore его папки и одна тревога на файл. Закоммиченное не трогает
    (ls-files --others его не видит). → число скрытых файлов."""
    out = P.git("ls-files", "--others", "--exclude-standard", "-z", check=False).stdout
    n = 0
    for rel in filter(None, out.split("\0")):
        full = os.path.join(P.PANTHEON, rel)
        try:
            st = os.lstat(full)  # ссылку не читаем: размер цели не наш
        except OSError:
            continue
        if not stat.S_ISREG(st.st_mode):
            continue
        size = st.st_size
        if not (size > DATA_MAX_BYTES or (_in_inbox(rel) and rel.lower().endswith(DATA_EXT))):
            continue
        folder, name = os.path.split(rel)
        if not _append_ignore(folder, name):
            # папка или .gitignore — ссылка: туда не пишем, файл прячем локально (.git/info/exclude), чтобы не ушёл в git
            ex = os.path.join(P.PANTHEON, ".git", "info", "exclude")
            with contextlib.suppress(OSError):
                os.makedirs(os.path.dirname(ex), exist_ok=True)
                with open(ex, "a", encoding="utf-8") as fh:
                    fh.write("\n" + _ignore_line(rel) + "\n")
        mb = f"{size / 1048576:.1f} МБ" if size >= 1048576 else f"{size} Б"
        P.alert_once("data-not-in-git:" + rel, 1, f"данные не в git: {rel}, {mb}", "pantheon-commit")
        n += 1
    return n


# metis-1544: git-crypt не даёт сжать версии, и большой файл передачи дел, коммиченный каждые 5 минут, растил .git на
# десятки МБ в сутки. Изменённый файл больше BIG_BYTES уходит в коммит не чаще раза в BIG_EVERY, больше MID_BYTES и до
# BIG_BYTES включительно — не чаще раза в MID_EVERY; последняя версия ждёт в рабочей копии. alerts.md — только средняя
# ступень при любом размере: у него своя ротация (ALERTS_MAX_BYTES).
BIG_BYTES = 300 * 1024
BIG_EVERY = 86400
MID_BYTES = 100 * 1024
MID_EVERY = 10800


def _file_size(rel):
    """Размер обычного файла плана, иначе 0."""
    try:
        st = os.lstat(os.path.join(P.PANTHEON, rel))
    except OSError:
        return 0
    return st.st_size if stat.S_ISREG(st.st_mode) else 0


def _every(rel):
    """Не чаще раза во сколько секунд коммитить изменённый файл; 0 — каждый проход."""
    size = _file_size(rel)
    if size > BIG_BYTES and rel != "alerts.md":
        return BIG_EVERY
    return MID_EVERY if size > MID_BYTES else 0


def _committed_within(rel, every):
    since = f"--since=@{int(P.now() - every)}"
    return bool(P.git("log", "-1", "--format=%H", since, "--", f":(top,literal){rel}", check=False).stdout.strip())


def _big_deferred():
    """Изменённые большие файлы, которые этот проход не коммитит: их уже коммитили меньше срока своей ступени (_every)
    назад. Новый файл (его нет в HEAD) не откладывается. Идёт слияние — не откладываем ничего: его коммит должен быть
    целым."""
    if os.path.exists(os.path.join(P.PANTHEON, ".git", "MERGE_HEAD")):
        return []
    out = P.git("diff", "--name-only", "--no-renames", "--diff-filter=M", "-z", "HEAD", check=False).stdout
    return [rel for rel in filter(None, out.split("\0")) if (every := _every(rel)) and _committed_within(rel, every)]


def _commit_local(skip):
    """add и commit всего изменённого, кроме skip. Отложенное не попадает и в add: иначе его версия всё равно легла бы
    в .git."""
    if not P.git("status", "--porcelain").stdout.strip():
        return
    P.git("add", "-A", "--", ".", *(f":(exclude,top,literal){rel}" for rel in skip))
    if skip and P.git("diff", "--cached", "--quiet", check=False).returncode == 0:
        return      # изменено только отложенное
    P.git("commit", "-q", "-m", f"pantheon: {P.host()} {P.stamp()}")


def _pull(deferred):
    """fetch и одно слияние без rebase. Другой Mac менял отложенный файл — незакоммиченная правка не даёт слить:
    коммитим его до слияния. После начатого слияния ничего не добавляем и не коммитим: `add -A` снял бы отметки
    конфликта «изменён / удалён», молча отменил бы чужое удаление и отправил маркеры (argus, PR #647). Список чужих
    правок не получен — коммитим все отложенные."""
    fetch = P.git("fetch", "-q", check=False)
    if fetch.returncode != 0:
        return fetch
    if deferred:
        diff = P.git("diff", "--name-only", "--no-renames", "-z", "HEAD...@{u}", check=False)
        incoming = set(diff.stdout.split("\0"))
        keep = [rel for rel in deferred if rel not in incoming] if diff.returncode == 0 else []
        if len(keep) < len(deferred):
            _commit_local(keep)
    return P.git("merge", "--no-edit", "-q", "@{u}", check=False)


def check_big_files(quiet):
    """pantheon check: строка на каждый отслеживаемый файл больше BIG_BYTES. Тик (--quiet) молчит: тревог не заводим.
    → список имён."""
    if quiet or not os.path.isdir(os.path.join(P.PANTHEON, ".git")):
        return []
    found = []
    ls = P.git("ls-files", "-z", check=False)
    if ls.returncode != 0:
        why = (ls.stderr.strip().splitlines() or [f"git: код {ls.returncode}"])[-1][:200]
        print(f"предупреждение · большой файл · проверка больших файлов не прошла: {why}")
        return found
    for rel in filter(None, ls.stdout.split("\0")):
        size = _file_size(rel)
        if size > BIG_BYTES and rel != "alerts.md":
            found.append(rel)
            print(f"предупреждение · большой файл · {rel}: {size // 1024} КБ при пороге {BIG_BYTES // 1024} КБ — "
                  "плановый проход коммитит его не чаще раза в сутки; сократить, старое — в archive/")
    return found


BOARD_STUCK = "board-locked.json"  # t первого отказа взять BOARD_LOCK; убирается, когда замок взят


def _board_stuck(why):
    """BOARD_LOCK не взят. TEMPFAIL тих, поэтому дольше 6 часов — одна тревога. Отсчёт — от последней синхронизации
    (commit-ok.json); её нет (файла нет, t = 0, нет remote) — от первого отказа (metis-1002)."""
    mark = P.path(BOARD_STUCK)
    first = P.read_json(mark).get("t")
    if not first:
        first = P.now()
        P.write_json(mark, {"t": first})
    since = P.read_json(P.path("commit-ok.json")).get("t") or first
    if P.now() - since > 6 * 3600:
        P.alert_once("commit-board-lock", int(since), f"~/ai/pantheon не коммитится больше 6 часов: {why}",
                     "pantheon-commit", note="~/ai/pantheon давно не коммитится: занята блокировка доски")


def _board_unstuck():
    with contextlib.suppress(FileNotFoundError):
        os.remove(P.path(BOARD_STUCK))


def commit():
    """commit → fetch и слияние без rebase → push, как Obsidian Git. Слияние шифрованных файлов — git-crypt-merge.sh
    (дописываемые файлы — объединением). Без сети — код TEMPFAIL и тишина; тревога, только если синхронизации
    нет дольше 6 часов. Конфликт — слияние отменяется, тревога одна на каждый новый коммит другого Mac.
    Изменённый файл больше MID_BYTES — не чаще раза в MID_EVERY, больше BIG_BYTES — в BIG_EVERY (_big_deferred).
    Под pantheon-git берётся и P.BOARD_LOCK (блокировка в hq-rw, его держит `pantheon board archive`): не взят за
    HQ_LOCK_WAIT — TEMPFAIL без коммита (metis-0882)."""
    if not os.path.isdir(os.path.join(P.PANTHEON, ".git")):
        return 0
    with P.lock("pantheon-git"), P.lock(P.BOARD_LOCK) as board_free:
        if not board_free:  # board.md переписывает `pantheon board archive` (окно Зевса, metis-0882): вполовину не коммитим
            why = f"блокировка {P.BOARD_LOCK} не взята — board.md переписывают или в hq-rw/locks подложен файл"
            _board_stuck(why)
            print(f"pantheon commit: {why}, коммит в следующий проход", file=sys.stderr)
            return P.TEMPFAIL
        _board_unstuck()
        P.clear_once("commit-board-lock")
        data_guard()
        deferred = _big_deferred()
        _commit_local(deferred)
        if not P.git("remote", check=False).stdout.strip():
            return 0

        def offline(stderr):
            ok = P.read_json(P.path("commit-ok.json")).get("t") or 0
            if P.now() - ok > 6 * 3600:
                P.alert_once("commit-offline", int(ok), "~/ai/pantheon не синхронизируется с GitHub больше 6 часов: "
                           f"{(stderr.strip().splitlines() or [''])[-1][:200]}", "pantheon-commit",
                           note="~/ai/pantheon давно не синхронизируется с GitHub")
            print(stderr.strip(), file=sys.stderr)
            return P.TEMPFAIL

        pull = _pull(deferred)
        if pull.returncode != 0:
            if os.path.exists(os.path.join(P.PANTHEON, ".git", "MERGE_HEAD")):
                files = P.git("diff", "--name-only", "--diff-filter=U", check=False).stdout.split()
                theirs = P.git("rev-parse", "MERGE_HEAD", check=False).stdout.strip()
                P.git("merge", "--abort", check=False)
                P.alert_once("merge-conflict", theirs, f"~/ai/pantheon: конфликт слияния с другим компьютером "
                           f"({', '.join(files) or 'файлы не названы'}); локальный коммит цел, слияние отменено — "
                           "разобрать вручную", "pantheon-commit", note="~/ai/pantheon: конфликт слияния, нужен разбор")
                return P.ALERTED
            return offline(pull.stderr)
        P.clear_once("merge-conflict")
        ahead = P.git("rev-list", "--count", "@{u}..HEAD", check=False).stdout.strip()
        if ahead and ahead != "0":
            push = P.git("-c", f"http.postBuffer={PUSH_POST_BUFFER}", "push", "-q", check=False)
            if push.returncode != 0:
                push_failed(push.stderr)
                return offline(push.stderr)
            P.clear_push_failures()
        P.write_json(P.path("commit-ok.json"), {"t": P.now()})
        P.clear_once("commit-offline")
    return 0


DONE_HEAD = re.compile(r"^##\s+Сделано\s*$")
DATE_ISO = re.compile(r"(\d{4})-(\d{2})-(\d{2})")
DATE_RU = re.compile(r"(?<![\d.])(\d{1,2})\.(\d{2})(?:\.(\d{4}))?(?![\d.])")


def line_date(line, t):
    """Первая корректная дата строки: сначала ГГГГ-ММ-ДД, потом ДД.ММ[.ГГГГ] (версии вроде 2.1.12 — не даты)."""
    for m in DATE_ISO.finditer(line):
        with contextlib.suppress(ValueError):
            return datetime(int(m[1]), int(m[2]), int(m[3]))
    for m in DATE_RU.finditer(line):
        year = int(m[3]) if m[3] else datetime.fromtimestamp(t).year
        with contextlib.suppress(ValueError):
            d = datetime(year, int(m[2]), int(m[1]))
            return d if d <= datetime.fromtimestamp(t) + timedelta(days=1) else d.replace(year=year - 1)
    return None


# metis-1467: alerts.md шифрует git-crypt, дельты версий не сжимаются — каждый коммит (pantheon commit раз в 5 мин,
# ~56 в сутки) кладёт в .git файл целиком. При 30 днях файл был 2,2 МБ (~120 МБ в сутки); 7 дней и 150 КБ — ~10 МБ.
# Строки моложе суток предел не уносит: по ним сверяют повтор (_alert_dup), сводку «за сутки» и новое для Зевса.
ALERTS_KEEP_DAYS = 7
ALERTS_MAX_BYTES = 150_000
ALERTS_MIN_KEEP = 86400
ALERT_HEAD = re.compile(r"^(\d{4})-(\d{2})-(\d{2}) (\d{2}):(\d{2}) · ")
# Строки, которые читают за неделю (metis-1467, вариант Б argus): предел их не уносит, только срок ALERTS_KEEP_DAYS.
# «без вашего слова» — обзор недели Зевса (roles/hq.tmpl, «запуски не по слову владельца»); строка «что ушло» товарного
# PR — ссылка owner/repo#N и слово «откат», её ищет шлюз слияния (guard/hooks/merge_gate.py, _alert_ok).
ALERT_NO_WORD = "без вашего слова"
ALERT_PR_REF = re.compile(r"(?<![\w.-])[\w.-]+/[\w.-]+#\d")


def alert_weekly(ln):
    """Строку alerts.md читают за неделю (обзор Зевса или шлюз слияния) — предел ALERTS_MAX_BYTES её не уносит."""
    low = ln.lower()
    return ALERT_NO_WORD in low or ("откат" in low and bool(ALERT_PR_REF.search(ln)))


def alerts_split(lines, t):
    """Строки alerts.md → (остаются, {ГГГГ-ММ: уходят в архив}, сколько ушло). Уходят строки с датой старше
    ALERTS_KEEP_DAYS дней; остаток больше ALERTS_MAX_BYTES — ещё самые старые, но не моложе ALERTS_MIN_KEEP секунд и
    не недельные (alert_weekly: «без вашего слова», «что ушло … откат» с owner/repo#N) — те держит только срок.
    Строки без метки времени (шапка) остаются всегда; порядок строк не меняется."""
    today = datetime.fromtimestamp(t)
    stamps = {}
    for i, ln in enumerate(lines):
        m = ALERT_HEAD.match(ln)
        with contextlib.suppress(ValueError):
            if m:
                stamps[i] = datetime(*(int(x) for x in m.groups()))
    gone = {i for i, d in stamps.items() if (today - d.replace(hour=0, minute=0)).days > ALERTS_KEEP_DAYS}
    size = sum(len(ln.encode("utf-8")) for i, ln in enumerate(lines) if i not in gone)
    for i in sorted((i for i in stamps if i not in gone and not alert_weekly(lines[i])), key=lambda i: (stamps[i], i)):
        if size <= ALERTS_MAX_BYTES or t - stamps[i].timestamp() < ALERTS_MIN_KEEP:
            break
        gone.add(i)
        size -= len(lines[i].encode("utf-8"))
    out, old = [], {}
    for i, ln in enumerate(lines):
        if i in gone:
            old.setdefault(stamps[i].strftime("%Y-%m"), []).append(ln)
        else:
            out.append(ln)
    return out, old, len(gone)


def archive():
    """Раздел «Сделано» доски старше 7 дней и строки alerts.md старше ALERTS_KEEP_DAYS дней (и сверх ALERTS_MAX_BYTES
    — самые старые, кроме последних суток, alerts_split) — в ~/ai/pantheon/archive/; STATUS.md
    длиннее предела 9 000 знаков — разделы с датой старше суток в archive/ направления (archive_status). Файл
    состояния и после этого длиннее предела — тревога: строки без даты архив не режет (metis-0397). Запуск — задача
    `pantheon archive` в schedule.toml раз в сутки или руками. BOARD_LOCK не взят — пропускается только доска: тревоги
    и STATUS.md архивируются, код TEMPFAIL (metis-1002). Так же, если board.md правили руками между чтением и записью:
    доска не переписывается и в её архив ничего не дописывается (metis-0407)."""
    t = P.now()
    today = datetime.fromtimestamp(t)
    moved = {"board": 0, "alerts": 0}
    lk = P.lock("pantheon-git")  # коммит тика не захватит доску посреди переписывания
    lk.__enter__()
    blk = P.lock(P.BOARD_LOCK)  # и `pantheon board archive` из окна Зевса не перепишет её одновременно (metis-0882)
    board_free = blk.__enter__()
    why = f"блокировка {P.BOARD_LOCK} не взята — board.md переписывают или в hq-rw/locks подложен файл"
    if board_free:
        _board_unstuck()
    else:
        _board_stuck(why)
    os.makedirs(os.path.join(P.PANTHEON, "archive"), exist_ok=True)

    def append(name, lines):
        with open(os.path.join(P.PANTHEON, "archive", name), "a", encoding="utf-8") as fh:
            fh.writelines(lines)

    board = os.path.join(P.PANTHEON, "board.md")
    if board_free and os.path.exists(board):
        text = open(board, encoding="utf-8").read()
        lines = text.splitlines(keepends=True)
        out, old, in_done, item_old = [], {}, False, False
        for ln in lines:
            if ln.startswith("## "):
                in_done = bool(DONE_HEAD.match(ln.strip()))
                out.append(ln)
                continue
            if in_done and re.match(r"^\s*[-*] ", ln) and not ln.startswith((" ", "\t")):
                d = line_date(ln, t)
                item_old = bool(d and (today - d).days > 7)
            if in_done and item_old and ln.strip():
                key = (line_date(ln, t) or today).strftime("%Y-%m")
                old.setdefault(key, []).append(ln)
                moved["board"] += 1
            else:
                out.append(ln)
        if moved["board"] and open(board, encoding="utf-8").read() != text:  # правили руками — замка они не берут
            board_free, moved["board"], why = False, 0, "board.md изменился во время прохода"
        elif moved["board"]:
            for key, items in sorted(old.items()):
                append(f"board-{key}.md", items)
            P.write_atomic(board, "".join(out))
    alerts = os.path.join(P.PANTHEON, "alerts.md")
    if os.path.exists(alerts):
        with P.lock("alerts"):
            lines = open(alerts, encoding="utf-8").read().splitlines(keepends=True)
            out, old, moved["alerts"] = alerts_split(lines, t)
            for key, items in sorted(old.items()):
                append(f"alerts-{key}.md", items)
            if moved["alerts"]:
                P.write_atomic(alerts, "".join(out))
    sl = P.statelen_mod()
    moved["status"] = 0
    for f in sl.state_files(P.PANTHEON):
        if not os.path.isfile(f):
            continue
        if os.path.basename(f) == "STATUS.md":
            moved["status"] += archive_status(f, t, today, sl.STATE_FILE_LIMIT)
        n, rel = sl.length(f) or 0, os.path.relpath(f, P.PANTHEON)
        key = "trim-" + re.sub(r"[^\w-]", "_", rel)[:60]
        if n > sl.STATE_FILE_LIMIT:
            P.alert_once(key, "1", f"{rel}: {n} знаков при пределе {sl.STATE_FILE_LIMIT} — архив переносит только "
                       "строки и разделы с датой старше срока, строки без даты не режет: подрезать вручную",
                       "pantheon-archive")
        else:
            P.clear_once(key)
    blk.__exit__(None, None, None)
    lk.__exit__(None, None, None)
    print(f"в архив: доска — {moved['board']} строк, тревоги — {moved['alerts']} строк, "
          f"STATUS.md — {moved['status']} разделов", flush=True)  # flush: причина ниже — последней строкой вывода
    if not board_free:
        print(f"pantheon archive: {why}, доска — в следующий проход", file=sys.stderr)
        return P.TEMPFAIL
    return 0


def archive_status(f, t, today, limit):
    """STATUS.md длиннее limit: разделы «## …» с датой в заголовке старше суток, кроме первого (текущего), — в
    directions/<d>/archive/STATUS-ГГГГ-ММ.md, старые первыми, пока файл не уложится в предел. Разделы без даты, первый
    раздел и строки до первого заголовка не трогает. Файл правили во время прохода — ничего не переносит (следующий
    проход). → сколько разделов перенесено."""
    text = open(f, encoding="utf-8").read()
    if len(text) <= limit:
        return 0
    lines = text.splitlines(keepends=True)
    starts = [i for i, ln in enumerate(lines) if ln.startswith("## ")]
    secs = []
    for k in range(1, len(starts)):
        i, end = starts[k], starts[k + 1] if k + 1 < len(starts) else len(lines)
        d = line_date(lines[i], t)
        if d and (today - d).days >= 1:
            secs.append((d, i, end))
    drop, size, moved = set(), len(text), {}
    for d, i, end in sorted(secs):
        if size <= limit:
            break
        chunk = "".join(lines[i:end])
        size -= len(chunk)
        drop.update(range(i, end))
        moved.setdefault(d.strftime("%Y-%m"), []).append(chunk)
    if not drop or open(f, encoding="utf-8").read() != text:
        return 0
    adir = os.path.join(os.path.dirname(f), "archive")
    os.makedirs(adir, exist_ok=True)
    for key, chunks in sorted(moved.items()):
        with open(os.path.join(adir, f"STATUS-{key}.md"), "a", encoding="utf-8") as fh:
            fh.writelines(chunks)
    P.write_atomic(f, "".join(ln for j, ln in enumerate(lines) if j not in drop))
    return sum(len(c) for c in moved.values())
