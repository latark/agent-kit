"""Настройки, хуки и .mcp.json проекта — по подтверждению владельца, привязанному к sha256 (metis-0844).

Решение владельца 14.11 (вариант А): роль направления сама эти файлы не пишет — guard protect-config и песочница окна
их закрывают. Она кладёт заявку с новым текстом, владелец подтверждает «да» в окне вопросов Зевса или Touch ID
(одно на выбор), а файл пишет плановый проход — вне окна, в worktree роли, и только если файл с заявки не изменился.
Дальше роль коммитит его в свою ветку, и правка идёт обычным PR через шлюз. Образец — owner_edit.py (metis-0910):
его разбор диффа, вопрос с md и окно помощника слияния используются отсюда.

  pantheon config request <файл>=<новый текст> [<файл>=<новый текст> …] --task ID [--why "зачем"]
        заявка из окна направления: <файл> — путь в linked worktree проекта (.mcp.json, .claude/settings.json,
        .claude/settings.local.json, .claude/hooks/<путь>; FILES), <новый текст> — файл, откуда взять текст целиком.
        Файлов — до MAX_FILES, все из одной worktree. Файла может не быть — тогда он новый (права 644, хук — 755). Печатает вопрос
        для Зевса «[<id>] …» с первыми SHORT знаками sha заявки. Заявка — config-edit/ рядом с PANTHEON_TMP (кэш окна)
  pantheon config status [ID]       заявки и итоги (в окне — свои)
  pantheon config cancel ID         снять свою заявку
  pantheon config run               проход — только плановый проход (из окна Claude Code — отказ)

Что проверяется — и в заявке, и в проходе, и ещё раз под замком перед записью (facts):
  - окно — по папке кэша, где лежит заявка, а не из её текста; вне окна направления заявки нет;
  - worktree — linked (в корне .git — файл «gitdir: …»), основной репозиторий и сама worktree внутри папок окна по
    domains.json. Основная копия проекта — отказ: она папка запуска окна, правка там действует сразу, мимо PR.
    Worktree числится у основной копии: запись <репозиторий>/.git/worktrees/<имя>/gitdir (по ней строится `git worktree
    list`) ведёт обратно на неё; папка с поддельным .git — отказ (git_main, metis-1150);
    Невидимый или bidi-знак в пути worktree или проекта — отказ: путь стоит в вопросе и окне Touch ID;
  - пути — без ссылок: каждая папка от «/» до файла — настоящая (O_NOFOLLOW через dir_fd). Корень worktree открыт один раз
    (root_fd), сверка и запись идут через этот дескриптор; перед записью путь пройден ещё раз (same_root): ведёт в другую
    папку — отказ (metis-1150);
  - файл сейчас — тот же, что при заявке (sha256 или «нет файла»), дифф и sha заявки пересчитаны и сошлись;
  - новый текст — UTF-8 без NUL и невидимых знаков, не больше NEW_MAX; .json — объект JSON;
  - taint (guard tg-taint): у сессии заявки (CLAUDE_CODE_SESSION_ID) стоит флаг сырого текста Telegram — отказ, и
    с подтверждением. Сессия не опознана — тоже отказ: taint не проверить. Сессию в заявке пишет сама роль, поэтому её
    чистота ничего не снимает: отказ и тогда, когда флаг стоит у любой сессии этого окна, активной не раньше чем за
    TAINT_LAG до заявки (window_taint, metis-1150). Чья сессия и когда активна — по ~/.claude/projects (туда песочница
    окна писать не даёт). Флаг без транскрипта держит заявку, пока он не старше REQ_TTL. Окно папку флагов не читает —
    там решает проход; в проходе не прочитать — отказ.
«Sha заявки» — sha256 от [worktree, [файл, sha до, sha после, дифф] каждого]: «да» и палец относятся ровно к этим
байтам.

Подтверждение (process):
  1. «Да» в окне вопросов: последний ответ у Зевса на «[id] …» не раньше заявки; вопрос — дословно question(заявки)
     (после one_line). «Да» на другой текст — отказ; не «да» — отклонено.
  2. Иначе Touch ID, когда владелец у Mac: окно помощника слияния с проектом, worktree, коротким sha и правкой
     целиком — у .json все изменённые ключи с новыми значениями, у хука все его строки «-»/«+». Не влезает целиком
     (WINDOW_MAX) или в тексте невидимый знак — окна нет, только «да» в окне вопросов. Полный дифф — путь
     STATE/config-edit/diffs/<id>.diff (его проход пишет до окна). Палец —
     заявка перечитана, байты те же — строка `<время> config-edit-approve <id> <sha>` в
     owner-log/config-edit-approve.log, запись. Отказ — отклонено; ответа нет — повтор через RETRY_SEC.
  3. Запись: заявка забрана переименованием, под замком facts заново, журнал STATE/logs/config-edit.jsonl открывается
     до записи, каждый файл — атомарно (временный рядом, os.replace), права прежние, у нового — 644, у
     нового хука — 755. Итог роли —
     <id>.result.json рядом с заявкой. Итог у id уже есть в журнале — та же заявка второй раз не применяется.
  4. Репозиторий без remote (metis-1474, вариант А владельца 12.12): PR нет, поэтому после записи проход сам делает
     коммит ровно файлов заявки (временный индекс от main, без хуков) в ветку worktree и `merge --ff-only` его в ветку
     основной копии (ff_main). Только если: конфиг клона без команд (outside.unsafe_config), ветка worktree до коммита
     равна main, в main каждый файл тот, от которого одобрен дифф, коммит меняет только файлы заявки и их байты — «sha
     после», в основной копии нет незакоммиченных правок. Иначе не вливает: файлы остаются в worktree, тревога
     config-edit-ff и причина в итоге (merged: false). С remote — как раньше: коммит и PR — роль.
"""
import contextlib
import difflib
import json
import os
import re
import secrets
import stat
import subprocess
import sys
from datetime import datetime

P = None  # модуль pantheon (lib/pantheon.py) — ставит set_core()


def set_core(mod):
    global P
    P = mod


def O():  # noqa: E743, N802 — owner_edit.py: общие разбор диффа, md, окно Touch ID
    return P.owner_edit_mod()


_SEG = r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,80}"
FILES = re.compile(rf"\.mcp\.json|\.claude/settings(?:\.local)?\.json|\.claude/hooks/{_SEG}(?:/{_SEG}){{0,2}}")
ID_RE = re.compile(r"pc-\d{8}-\d{6}-[0-9a-f]{6}")
SID_RE = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9_.-]{0,127}")   # как session_key в guard taint.py
MAX_FILES = 4
ABSENT = "absent"         # «sha до» у файла, которого нет
NEW_MODE = 0o644          # права нового файла настроек
HOOK_MODE = 0o755         # права нового файла в .claude/hooks/: хук зовут по пути
TAINT_LAG = 3600          # сессия с флагом, молчащая дольше этого до заявки, подать её не могла (window_taint)
DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
JOURNAL = "config-edit.jsonl"
APPROVE_LOG = "config-edit-approve.log"
USAGE = ("pantheon config request <файл>=<новый текст> [<файл>=<новый текст> …] --task ID [--why \"зачем\"] | "
         "status [ID] | cancel ID | run")


class Refuse(Exception):
    """Заявка не годится: текст — роли и в журнал."""


def err(text, code=2):
    print(text, file=sys.stderr)
    return code


# --- worktree, окно, taint -----------------------------------------------------------------------------------------

def _inside(p, folders):
    return any(p == f or p.startswith(f.rstrip("/") + "/") for f in folders)


def window_folders(win):
    """Папки окна направления настоящими путями (domains.json); окна нет в реестре — []."""
    doms = (P.read_json(P.path("domains.json"), {}) or {}).get("domains") or {}
    got = doms.get(win) if isinstance(doms, dict) else None
    return [os.path.realpath(os.path.expanduser(f)) for f in got or [] if isinstance(f, str) and f]


@contextlib.contextmanager
def root_fd(root):
    """fd папки root, открытой по звеньям от «/» без единой ссылки; ссылка, не папка, нет её — Refuse. Дальше всё — через
    этот fd: подмена любого предка на то, куда идёт запись, уже не влияет (metis-1150)."""
    if os.path.realpath(root) != root:
        raise Refuse(f"{P.tilde(root)}: в пути ссылка")
    fd = os.open("/", DIR_FLAGS)
    try:
        for part in root.split("/")[1:]:
            try:
                nfd = os.open(part, DIR_FLAGS, dir_fd=fd)
            except OSError as e:
                raise Refuse(f"{P.tilde(root)}: «{part}» в пути — ссылка, не папка или её нет "
                             f"({e.strerror or type(e).__name__})")
            os.close(fd)
            fd = nfd
        yield fd
    finally:
        os.close(fd)


def same_root(root, rfd):
    """Путь root и сейчас ведёт в папку rfd; подменили предка или саму папку — Refuse."""
    with root_fd(root) as now:
        if not os.path.samestat(os.fstat(now), os.fstat(rfd)):
            raise Refuse(f"{P.tilde(root)}: папку подменили после проверки")


def _line(path, dir_fd=None):
    """Текст служебного файла git (.git, gitdir, commondir): обычный файл, не ссылка; иначе OSError."""
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dir_fd)
    with os.fdopen(fd, encoding="utf-8") as fh:
        if not stat.S_ISREG(os.fstat(fh.fileno()).st_mode):
            raise OSError("не обычный файл")
        return fh.read(4096).strip()


def git_main(root, rfd):
    """Основной репозиторий linked worktree root (настоящий путь, открыт как rfd) или Refuse: в корне .git — обычный файл
    «gitdir: …», в папке gitdir — commondir, сам gitdir лежит в <common>/worktrees/, а его запись gitdir ведёт обратно на
    <root>/.git — то есть worktree есть в списке основной копии. git не запускается: конфиг клона команд не исполнит."""
    try:
        st = os.stat(".git", dir_fd=rfd, follow_symlinks=False)
    except OSError:
        raise Refuse(f"{P.tilde(root)}: не корень git worktree (нет .git)")
    if not stat.S_ISREG(st.st_mode):
        raise Refuse(f"{P.tilde(root)}: основная копия проекта, а не worktree роли — правка в ней действует сразу, мимо "
                     "PR; заявку — из своей worktree (pantheon worktree add)")
    try:
        line = _line(".git", rfd)
        gd = os.path.realpath(os.path.join(root, line.removeprefix("gitdir:").strip()))
        common = os.path.realpath(os.path.join(gd, _line(os.path.join(gd, "commondir"))))
    except (OSError, ValueError):   # ValueError — не UTF-8 или NUL в пути
        raise Refuse(f"{P.tilde(root)}: .git не читается как ссылка linked worktree")
    if not line.startswith("gitdir:") or os.path.dirname(gd) != os.path.join(common, "worktrees") \
            or os.path.basename(common) != ".git":
        raise Refuse(f"{P.tilde(root)}: .git не ведёт в <репозиторий>/.git/worktrees — не linked worktree")
    try:
        back = os.path.join(gd, _line(os.path.join(gd, "gitdir")))   # относительный — от gd (worktree.useRelativePaths)
        listed = os.path.basename(back) == ".git" and os.path.samestat(
            os.stat(os.path.dirname(back)), os.fstat(rfd))   # по самой папке: регистр и форма Unicode в пути не мешают
    except (OSError, ValueError):
        listed = False
    if not listed:
        raise Refuse(f"{P.tilde(root)}: этой папки нет в списке worktree основной копии (git worktree list) — .git "
                     "поддельный или worktree перенесли; перенесённую чинит git worktree repair")
    return os.path.dirname(common)


def worktree_of(path):
    """Корень worktree, где лежит path (абсолютный путь): ближайшая папка выше с .git. Нет — Refuse."""
    d = os.path.realpath(os.path.dirname(os.path.abspath(path)))
    while True:
        if os.path.lexists(os.path.join(d, ".git")):
            return d
        up = os.path.dirname(d)
        if up == d:
            raise Refuse(f"{path}: не в git-репозитории")
        d = up


def taint_flag(sid):
    """Флаг guard tg-taint у сессии sid: True — стоит, None — сессию не опознать (taint не проверить)."""
    if not isinstance(sid, str) or not SID_RE.fullmatch(sid) or ".." in sid:
        return None
    return os.path.lexists(os.path.join(P.HOME, ".local", "state", "tg-taint", sid))


def _listdir(d):
    try:
        return os.listdir(d)
    except FileNotFoundError:
        return []


def _last_active(base, sid):
    """Последняя запись сессии (время): транскрипт base/<sid>.jsonl и всё под base/<sid>/ (субагенты). Нет — None."""
    paths = [os.path.join(base, sid + ".jsonl")]
    for d, _, names in os.walk(os.path.join(base, sid)):
        paths += [os.path.join(d, n) for n in names]
    out = []
    for p in paths:
        with contextlib.suppress(FileNotFoundError, NotADirectoryError):
            out.append(os.lstat(p).st_mtime)
    return max(out, default=None)


def window_taint(folders, created):
    """Сессия с флагом tg-taint, которая могла подать заявку окна с папками folders, → её id или None. Своя у окна —
    папка истории ~/.claude/projects/<путь, где не буквы и цифры — «-»> от папки окна или глубже (worktree); похожее имя
    соседней папки засчитается тоже — в сторону отказа. Папку не прочитать — OSError."""
    flags, base = (os.path.join(P.HOME, *x) for x in ((".local", "state", "tg-taint"), (".claude", "projects")))
    sids = [n for n in sorted(_listdir(flags)) if SID_RE.fullmatch(n) and ".tmp" not in n and not n.endswith(".dumps")]
    projects = _listdir(base) if sids else []
    own = [re.sub(r"[^A-Za-z0-9]", "-", f).lower() for f in folders]
    for sid in sids:
        try:
            flagged = os.lstat(os.path.join(flags, sid)).st_mtime
        except FileNotFoundError:   # флаг сняло сообщение владельца
            continue
        seen = {n: t for n in projects if (t := _last_active(os.path.join(base, n), sid)) is not None}
        mine = [t for n, t in seen.items() if any(n.lower() == o or n.lower().startswith(o + "-") for o in own)]
        if mine and max(mine + [flagged]) >= created - TAINT_LAG:
            return sid
        if not seen and flagged >= created - O().REQ_TTL:   # чья — не узнать: в сторону отказа, но не навсегда
            return sid
    return None


def check_owner(req, rfd, early=False):
    """Окно заявки владеет её worktree (открыта как rfd), worktree — linked, сессии окна без taint. Иначе Refuse. early —
    при подаче: флаги, закрытые окну чтением, не мешают, их проверит проход."""
    win, root = req.get("window"), req["root"]
    folders = window_folders(win) if win else []
    if not folders:
        raise Refuse(f"окно {win or '(не окно роли)'}: нет папок направления в domains.json — заявка только из окна "
                     "своего направления")
    main = git_main(root, rfd)
    for p in (root, main):   # путь — в вопросе и окне Touch ID: bidi и невидимые знаки переставили бы подпись (Д4)
        bad = O().hidden_at(p, "")
        if bad:
            raise Refuse(f"{O().esc(P.tilde(p))}: в пути worktree невидимый или управляющий знак U+{ord(bad[1]):04X} — "
                         "вопрос и окно Touch ID не покажут его честно; переименуйте папку")
    if not (_inside(root, folders) and _inside(main, folders)):
        raise Refuse(f"{P.tilde(root)}: проект не в папках окна {win} — чужой проект")
    flag = taint_flag(req.get("sid"))
    if flag is None:
        raise Refuse("сессию заявки не опознать (нет CLAUDE_CODE_SESSION_ID) — taint не проверить")
    if flag:
        raise Refuse("в сессии заявки сырой текст Telegram (guard tg-taint) — правку настроек не применяю и с "
                     "подтверждением; новая заявка — из чистой сессии")
    try:
        hot = window_taint(folders, req["created"])
    except OSError as e:
        if not early:
            raise Refuse(f"флаги сырого текста Telegram (guard tg-taint) не прочитать ({e.strerror or type(e).__name__}) "
                         "— сессии окна не проверить")
        hot = None
    if hot:
        raise Refuse(f"сырой текст Telegram (guard tg-taint) у сессии {hot[:8]}, и она могла подать эту заявку: сессию в "
                     "заявке пишет роль, ей не верю. Новая заявка — когда владелец напишет в ту сессию или через "
                     f"{TAINT_LAG // 60} мин после её последней записи (нет её транскрипта — через сутки после флага)")
    return main


# --- файлы через dir_fd без ссылок ---------------------------------------------------------------------------------

def _parent_fd(rfd, rel, create=False):
    """fd папки файла rel в worktree (rfd — root_fd): каждая часть — настоящая папка (O_NOFOLLOW); create — недостающие создать.
    Нет папки и не create — None. Ссылка или не папка — Refuse."""
    fd = os.dup(rfd)
    try:
        for part in rel.split("/")[:-1]:
            try:
                nfd = os.open(part, DIR_FLAGS, dir_fd=fd)
            except FileNotFoundError:
                if not create:
                    os.close(fd)
                    return None
                os.mkdir(part, 0o755, dir_fd=fd)
                nfd = os.open(part, DIR_FLAGS, dir_fd=fd)
            except OSError as e:
                raise Refuse(f"{rel}: папка «{part}» — ссылка или не папка ({e.strerror or type(e).__name__})")
            os.close(fd)
            fd = nfd
    except BaseException:
        os.close(fd)
        raise
    return fd


def read_cur(rfd, rel):
    """Байты файла rel или None — файла нет. Ссылка, не свой, не обычный, больше NEW_MAX — Refuse."""
    pfd = _parent_fd(rfd, rel)
    if pfd is None:
        return None
    try:
        fd = os.open(os.path.basename(rel), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=pfd)
    except FileNotFoundError:
        return None
    except OSError as e:
        raise Refuse(f"{rel}: не читается ({e.strerror or type(e).__name__})")
    finally:
        os.close(pfd)
    with os.fdopen(fd, "rb") as fh:
        st = os.fstat(fh.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_nlink != 1:
            raise Refuse(f"{rel}: не обычный свой файл")
        data = fh.read(O().NEW_MAX + 1)
    if len(data) > O().NEW_MAX:
        raise Refuse(f"{rel}: больше {O().NEW_MAX // 1024} КБ")
    return data


def write_file(rfd, rel, data):
    """Файл rel атомарно: временный рядом (O_EXCL, без ссылок), права прежние (существующий файл —
    права не меняются), у нового — HOOK_MODE в .claude/hooks/, иначе NEW_MODE; os.replace."""
    pfd = _parent_fd(rfd, rel, create=True)
    base = os.path.basename(rel)
    try:
        try:
            mode = stat.S_IMODE(os.stat(base, dir_fd=pfd, follow_symlinks=False).st_mode)
        except FileNotFoundError:
            mode = HOOK_MODE if rel.startswith(".claude/hooks/") else NEW_MODE   # хук зовут по пути — исполняемый
        tmp = f".{base}.config-edit.{os.getpid()}.{secrets.token_hex(3)}"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=pfd)
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
            os.chmod(tmp, mode, dir_fd=pfd)
            os.replace(tmp, base, src_dir_fd=pfd, dst_dir_fd=pfd)
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(tmp, dir_fd=pfd)
            raise
    finally:
        os.close(pfd)


# --- вливание в main без GitHub (metis-1474, вариант А владельца 12.12) ----------------------------------------------
# У репозитория без remote PR нет, а основную копию окно не правит: записанное по «да» в main не попало бы. Проход сам
# коммитит ровно файлы заявки в ветку worktree и вливает её `merge --ff-only` в ветку основной копии — только когда
# ветка до этого равна main. Любое сомнение — не вливать: файлы остаются в worktree, тревога с причиной. С remote — как
# раньше (коммит и PR — роль). git — без GIT_* и глобального конфига, без хуков и fsmonitor, конфиг клона с командами —
# отказ (outside.unsafe_config).

FF_CFG = ("-c", "user.name=pantheon-config-edit", "-c", "user.email=config-edit@localhost", "-c", "commit.gpgSign=false")


MAIN_REFS = ("refs/heads/main", "refs/heads/master")   # основная копия не на main — не вливаю (не та ветка)


class NoMerge(Exception):
    """Вливание в main не сделано: причина — в итог и тревогу."""


def ff_git(d, *args, data=None, index=None):
    """git в папке d → stdout (bytes); код не 0 или не запустился — NoMerge с причиной."""
    Out = P.outside_mod()
    env = Out.git_env()
    env["PATH"] = P.merge_mod().SAFE_PATH
    if index:
        env["GIT_INDEX_FILE"] = index
    try:
        r = subprocess.run(["git", "-C", d, *Out.GIT_SAFE, *FF_CFG, *args], input=data, capture_output=True,
                           env=env, timeout=60, **({} if data is not None else {"stdin": subprocess.DEVNULL}))
    except (OSError, subprocess.SubprocessError) as e:
        raise NoMerge(f"git {args[0]} не запустился: {type(e).__name__}")
    if r.returncode != 0:
        tail = (r.stderr or r.stdout).decode("utf-8", "replace").strip().splitlines()
        raise NoMerge(f"git {args[0]}: {tail[-1][:200] if tail else f'код {r.returncode}'}")
    return r.stdout


def _s(raw):
    return raw.decode("utf-8", "replace").strip()


def has_remote(main):
    """Есть ли у репозитория main хоть один remote — по файлу конфига (без include). Не прочитать — None."""
    common = os.path.join(main, ".git")
    try:
        r = subprocess.run(["git", "config", "--file", os.path.join(common, "config"), "--name-only", "--get-regexp",
                            r"^remote\."], capture_output=True, env=P.outside_mod().git_env(), timeout=30,
                           stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return None
    if r.returncode not in (0, 1):   # 1 — ключей нет
        return None
    return bool(r.stdout.strip())


def ff_main(req, main):
    """После записи файлов: репозиторий без remote → коммит файлов заявки в ветку worktree и `merge --ff-only` в ветку
    основной копии. → None (есть remote — прежний путь), иначе строка итога «влито …»; не влито — NoMerge."""
    remote = has_remote(main)
    if remote is None:
        raise NoMerge("конфиг репозитория не прочитать — есть ли remote, не знаю")
    if remote:
        return None
    root = req["root"]
    bad = P.outside_mod().unsafe_config(os.path.join(main, ".git"))
    if bad:
        raise NoMerge(bad)
    head_ref = _s(ff_git(main, "symbolic-ref", "-q", "HEAD"))
    br_ref = _s(ff_git(root, "symbolic-ref", "-q", "HEAD"))
    if head_ref not in MAIN_REFS or not br_ref.startswith("refs/heads/") or head_ref == br_ref:
        raise NoMerge(f"ветки не те: основная копия {head_ref or '?'}, worktree {br_ref or '?'}")
    base = _s(ff_git(main, "rev-parse", "--verify", "-q", head_ref + "^{commit}"))
    tip = _s(ff_git(root, "rev-parse", "--verify", "-q", br_ref + "^{commit}"))
    if tip != base:
        try:
            ff_git(main, "merge-base", "--is-ancestor", base, tip)
            ahead = True
        except NoMerge:
            ahead = False
        raise NoMerge(f"ветка {br_ref[11:]} не равна {head_ref[11:]}: " + ("в ней лишние коммиты" if ahead
                                                                         else f"{head_ref[11:]} ушёл вперёд"))
    dirty = _s(ff_git(main, "status", "--porcelain", "--untracked-files=no", "--ignore-submodules=all"))
    if dirty:
        raise NoMerge(f"в основной копии незакоммиченные правки ({dirty.splitlines()[0][:80]}…)")
    # коммит — во временном индексе от base: в него идут только файлы заявки, а не то, что роль держит в своём индексе
    idx = P.path("config-edit", f"index.{os.getpid()}.{secrets.token_hex(3)}")
    os.makedirs(os.path.dirname(idx), mode=0o700, exist_ok=True)
    try:
        ff_git(root, "read-tree", base, index=idx)
        for f in req["files"]:
            data = f["new"].encode("utf-8")
            blob = _s(ff_git(root, "hash-object", "-w", "--no-filters", "--stdin", data=data))
            # права существующего файла — из base (main), а не с диска worktree: chmod +x роли не должен попасть в main
            # без одобрения (metis-1483). Новый файл — по пути, как при записи (HOOK_MODE): 100755 только в
            # .claude/hooks/, иначе 100644; диск не смотрим (metis-1486). Гонка: main могла уйти вперёд между чтением
            # base и слиянием — окно остаётся; почти целиком его закрывают проверка HEAD ниже и merge --ff-only.
            ent = ff_git(root, "ls-tree", "-z", base, "--", f["rel"]).split(b"\t", 1)[0].split()
            if ent:
                mode = ent[0].decode()
                if mode not in ("100644", "100755"):
                    raise NoMerge(f"{f['rel']} в {base[:12]}: режим {mode}, не обычный файл")
            else:
                mode = "100755" if f["rel"].startswith(".claude/hooks/") else "100644"
            ff_git(root, "update-index", "--add", "--cacheinfo", f"{mode},{blob},{f['rel']}", index=idx)
        tree = _s(ff_git(root, "write-tree", index=idx))
    finally:
        with contextlib.suppress(OSError):
            os.unlink(idx)
    msg = f"настройки проекта по «да» владельца: {req['id']} (sha {req['sha'][:O().SHORT]}, {req['task']})\n"
    new = _s(ff_git(root, "commit-tree", tree, "-p", base, "-F", "-", data=msg.encode("utf-8")))
    check_commit(root, base, new, req)
    ff_git(root, "update-ref", br_ref, new, base)
    with contextlib.suppress(NoMerge):   # индекс роли по файлам заявки — к новому HEAD, рабочее дерево не трогается
        ff_git(root, "reset", "-q", new, "--", *[f["rel"] for f in req["files"]])
    if _s(ff_git(main, "status", "--porcelain", "--untracked-files=no", "--ignore-submodules=all")) or \
            _s(ff_git(main, "rev-parse", "--verify", "-q", head_ref + "^{commit}")) != base:
        raise NoMerge(f"основная копия изменилась, пока шёл коммит — коммит {new[:12]} остался в ветке {br_ref[11:]}")
    ff_git(main, "merge", "--ff-only", "--no-edit", "-q", new)
    if _s(ff_git(main, "rev-parse", "HEAD")) != new:
        raise NoMerge(f"после merge --ff-only HEAD основной копии не {new[:12]}")
    return f"влито в {head_ref[11:]} без GitHub: коммит {new[:12]} (ветка {br_ref[11:]})"


def check_commit(root, base, new, req):
    """Коммит new — ровно base + одобренные байты: один родитель base, меняются только файлы заявки, в base каждый файл
    тот, что в заявке «до» (sha256 или нет файла — иначе владелец видел дифф не от main), в new — «после». Иначе NoMerge."""
    for f in req["files"]:
        listed = ff_git(root, "ls-tree", "-z", "--name-only", base, "--", f["rel"]).rstrip(b"\0")
        if f["before"] == ABSENT:
            ok = not listed
        else:
            ok = listed == f["rel"].encode() and O().sha(ff_git(root, "cat-file", "blob", f"{base}:{f['rel']}")) == \
                f["before"]
        if not ok:
            raise NoMerge(f"{f['rel']} в {base[:12]} не тот, от которого одобрен дифф — в worktree были незакоммиченные "
                          "правки этого файла")
    parents = _s(ff_git(root, "rev-list", "--parents", "-n", "1", new)).split()
    if parents[1:] != [base]:
        raise NoMerge(f"коммит {new[:12]}: родитель не {base[:12]}")
    raw = ff_git(root, "diff-tree", "-r", "--no-renames", "--name-only", "-z", base, new)
    changed = sorted(os.fsdecode(x) for x in raw.split(b"\0") if x)
    if changed != sorted(f["rel"] for f in req["files"]):
        raise NoMerge(f"коммит {new[:12]} меняет не только файлы заявки: {', '.join(changed)[:200]}")
    for f in req["files"]:
        if O().sha(ff_git(root, "cat-file", "blob", f"{new}:{f['rel']}")) != f["after"]:
            raise NoMerge(f"коммит {new[:12]}: байты {f['rel']} не те, что одобрены")


# --- текст, дифф, вопрос -------------------------------------------------------------------------------------------

def check_text(rel, new):
    oe = O()
    if not isinstance(new, str) or "\x00" in new or len(new.encode("utf-8")) > oe.NEW_MAX:
        raise Refuse(f"новый текст {rel}: не текст, с NUL или больше {oe.NEW_MAX // 1024} КБ")
    bad = oe.hidden_at(new)
    if bad:
        raise Refuse(f"новый текст {rel}, строка {bad[0]}: невидимый или управляющий знак U+{ord(bad[1]):04X} — "
                     "вопрос и окно Touch ID его не покажут")
    if rel.endswith(".json"):
        try:
            if not isinstance(json.loads(new), dict):
                raise ValueError("не объект")
        except ValueError as e:
            raise Refuse(f"новый текст {rel} — не объект JSON: {e}")


def make_diff(rel, old, new):
    def lines(text):
        out = text.splitlines(True)
        if out and not out[-1].endswith("\n"):
            out[-1] += "\n\\ нет перевода строки в конце\n"
        return out
    return "".join(difflib.unified_diff(lines(old), lines(new), "a/" + rel, "b/" + rel, n=2))


def req_sha(root, files):
    return O().sha(json.dumps([root, [[f["rel"], f["before"], f["after"], f["diff"]] for f in files]],
                              ensure_ascii=False))


def json_keys(f):
    """Изменённые ключи .json: «путь: старое → новое» (owner_edit.key_row, массив — одно значение); иначе None."""
    if not f["rel"].endswith(".json"):
        return None
    oe = O()
    try:
        lo = dict(oe._leaves(json.loads(f["old"]))) if f["before"] != ABSENT else {}
        ln = dict(oe._leaves(json.loads(f["new"])))
    except ValueError:
        return ["?"]
    return [oe.key_row(p, lo.get(p, oe.MISSING), ln.get(p, oe.MISSING)) for p in list(lo) + [p for p in ln if p not in lo]
            if p not in lo or p not in ln or oe._canon(lo[p]) != oe._canon(ln[p])]


def labels(req):
    """(проект, worktree) для вопроса и окна: проект — ~/путь основного репозитория, worktree — путь от него. Через
    owner_edit.mark: знак вне ASCII и русского алфавита — \\uXXXX, слово из двух алфавитов помечено (Д4); невидимые и
    bidi-знаки в пути check_owner не пропускает."""
    oe = O()
    main = req.get("main") or ""
    root = req["root"]
    wt = root[len(main) + 1:] if main and root.startswith(main + "/") else P.tilde(root)
    return oe.mark(P.tilde(main)), oe.mark(wt)


def file_rows(f, fix=str):
    oe = O()
    rows = [(oe.esc(ln) if f["rel"].endswith(".json") else oe.mark(ln)).replace(oe.SEP, "\\u23ce")
            for ln, _ in oe.walk(f["diff"])]
    keys = json_keys(f)
    head = f"{fix(f['rel'])} ({'новый файл' if f['before'] == ABSENT else 'правка'}), строк {len(rows)}: "
    tail = (f". Ключи, изменено {len(keys)}: " + f" {oe.SEP} ".join(fix(k) for k in keys)) if keys is not None else ""
    return head + f" {oe.SEP} ".join(fix(r) for r in rows) + tail


def question(req):
    """Вопрос для Зевса одной строкой: [id], проект, worktree, задача, sha заявки, каждый файл с правкой строками и
    ключами JSON, пояснение роли последним. Всё от роли и из файлов — через md (виден буквально)."""
    oe = O()
    proj, wt = labels(req)
    why = f". Пояснение роли: {oe.md(oe.mark(req['why']))}" if req.get("why") else ""
    return (f"[{req['id']}] Записать настройки проекта {oe.md(proj)} в worktree {oe.md(wt)} (задача {req['task']}, sha "
            f"{req['sha'][:oe.SHORT]})? Файлов {len(req['files'])}. "
            + f" {oe.SEP} ".join(file_rows(f, oe.md) for f in req["files"]) + why)


def diff_path(req):
    return P.path("config-edit", "diffs", f"{req['id']}.diff")


def window_text(req):
    """Текст окна Touch ID — правка целиком, или None (тогда только «да» в окне вопросов), как owner_edit.window_text.
    Целиком — это у каждого файла: у .json — все изменённые ключи «путь: старое → новое» (json_keys), у хука — все
    строки «-»/«+» диффа (mark). Обрезки «и ещё N» нет: палец относится к тому, что владелец видел (ревью PR #447, Б1).
    Не влезает в WINDOW_MAX, ключи не разобрать («?») или в тексте невидимый знак — None. Файлы разделены « ⏎⏎ », строки
    хука — « ⏎ »; внутри строки «⏎» экранирован, поэтому строка хука не подделает начало другого файла."""
    oe = O()
    proj, wt = labels(req)
    parts = []
    for f in req["files"]:
        kind = "новый" if f["before"] == ABSENT else "правка"
        keys = json_keys(f)
        if keys is not None:
            if "?" in keys:
                return None
            parts.append(f"{f['rel']} ({kind}), ключей {len(keys)}: " + "; ".join(keys))
        else:
            rows = [oe.mark(ln).replace(oe.SEP, "\\u23ce") for ln, _ in oe.walk(f["diff"])]
            parts.append(f"{f['rel']} ({kind}), строк {len(rows)}: " + f" {oe.SEP} ".join(rows))
    text = (f"Записать настройки {proj} в worktree {wt} ({req.get('window')}, {req['task']}, sha "
            f"{req['sha'][:oe.SHORT]}). " + f" {oe.SEP}{oe.SEP} ".join(parts)
            + f". Дифф: {P.tilde(diff_path(req))}")
    # showable: не длиннее WINDOW_MAX и без знаков handoff.BAD_CHARS — тех же, что owner_edit.HIDDEN
    return text if P.handoff_mod().showable(text) else None


def facts(req, rfd, early=False):
    """Сверка заявки с диском сейчас (worktree открыта как rfd): окно и worktree (check_owner), каждый файл тот же, что при заявке, новый текст
    годен, дифф и sha заявки сходятся. → основной репозиторий; иначе Refuse."""
    main = check_owner(req, rfd, early)
    oe = O()
    files = []
    for f in req["files"]:
        cur = read_cur(rfd, f["rel"])
        before = ABSENT if cur is None else oe.sha(cur)
        if before != f["before"]:
            raise Refuse(f"{f['rel']} изменился после заявки ({before[:12]}, в заявке {f['before'][:12]}) — новая заявка")
        old = "" if cur is None else cur.decode("utf-8", "replace")
        if cur is not None and oe.sha(old) != before:
            raise Refuse(f"{f['rel']}: не UTF-8")
        check_text(f["rel"], f["new"])
        diff = make_diff(f["rel"], old, f["new"])
        if f["old"] != old or f["diff"] != diff or f["after"] != oe.sha(f["new"]):
            raise Refuse(f"заявка не сходится с {f['rel']} и новым текстом — не применяю")
        files.append(f)
    if req_sha(req["root"], files) != req["sha"] or (req.get("main") and req["main"] != main):
        raise Refuse("sha заявки не сходится с файлами — не применяю")
    return main


# --- очередь, журнал -----------------------------------------------------------------------------------------------

def own_dir():
    tmp = os.environ.get("PANTHEON_TMP")
    return os.path.join(os.path.dirname(os.path.realpath(tmp)), "config-edit") if tmp else None


def caches():
    return os.path.join(P.HOME, "Library", "Caches", "pantheon-sandbox")


def queue_dirs():
    """[(папка заявок, окно)] — только кэши окон: окно — по имени папки, не из текста заявки."""
    out = []
    with contextlib.suppress(OSError):
        for name in sorted(os.listdir(caches())):
            d = os.path.join(caches(), name, "config-edit")
            if O().WINDOW_RE.fullmatch(name) and not os.path.islink(os.path.join(caches(), name)) and \
                    os.path.isdir(d) and not os.path.islink(d):
                out.append((d, name))
    return out


def open_queue(win):
    try:
        fd = os.open(caches(), os.O_RDONLY | os.O_DIRECTORY)
    except OSError:
        return None
    try:
        for part in (win, "config-edit"):
            nfd = os.open(part, DIR_FLAGS, dir_fd=fd)
            os.close(fd)
            fd = nfd
    except OSError:
        os.close(fd)
        return None
    return fd


def valid(req, name):
    oe = O()
    if not (isinstance(req, dict) and ID_RE.fullmatch(str(req.get("id"))) and name == f"{req['id']}.req.json"
            and isinstance(req.get("root"), str) and os.path.isabs(req["root"]) and isinstance(req.get("main"), str)
            and oe.HEX64.fullmatch(str(req.get("sha"))) and isinstance(req.get("created"), (int, float))
            and all(isinstance(req.get(k), str) for k in ("task", "why", "sid"))
            and oe.TASK_RE.fullmatch(req["task"]) and oe.why_ok(req["why"])
            and isinstance(req.get("files"), list) and 0 < len(req["files"]) <= MAX_FILES):
        return False
    rels = [f.get("rel") if isinstance(f, dict) else None for f in req["files"]]
    return len(set(rels)) == len(rels) and all(
        FILES.fullmatch(str(f.get("rel"))) and all(isinstance(f.get(k), str) for k in ("old", "new", "diff"))
        and (f.get("before") == ABSENT or oe.HEX64.fullmatch(str(f.get("before"))))
        and oe.HEX64.fullmatch(str(f.get("after"))) for f in req["files"])


def load_req(name, dir_fd=None):
    raw = O().read_file(name, 3 * MAX_FILES * O().NEW_MAX + 64 * 1024, dir_fd=dir_fd)
    if raw is None:
        return None, None
    with contextlib.suppress(ValueError):
        req = json.loads(raw)
        if valid(req, os.path.basename(name)):
            return req, raw
    return None, raw


def journal_open():
    os.makedirs(P.path("logs"), exist_ok=True)
    fd = os.open(P.path("logs", JOURNAL), os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    return os.fdopen(fd, "a", encoding="utf-8")


def finished(rid):
    try:
        fh = open(P.path("logs", JOURNAL), encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return False
    with fh:
        for ln in fh:
            if rid in ln:
                with contextlib.suppress(ValueError):
                    rec = json.loads(ln)
                    if isinstance(rec, dict) and rec.get("id") == rid and rec.get("state") in O().FINAL:
                        return True
    return False


def finish(dfd, req, state, note, **extra):
    """Итог: журнал первым (он — правда о записи), затем <id>.result.json роли; его не записать — тревога."""
    rec = dict({"id": req["id"], "window": req.get("window"), "root": req.get("root"), "task": req.get("task"),
                "files": [f.get("rel") for f in req.get("files") or [] if isinstance(f, dict)], "sha": req.get("sha"),
                "state": state, "note": str(note)[:400]}, **extra)
    rec["time"] = datetime.fromtimestamp(P.now()).astimezone().isoformat(timespec="seconds")
    with journal_open() as fh:
        fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    try:
        O().write_atomic(f"{req['id']}.result.json", {"id": req["id"], "state": state, "note": str(note)[:400],
                                                      "t": P.now()}, dir_fd=dfd)
    except OSError as e:
        P.alert_once("config-edit-result", type(e).__name__, f"настройки проекта: итог {req['id']} ({state}) роли не "
                     f"записан — {type(e).__name__}: {e}; в журнале logs/{JOURNAL} он есть", "config-edit")


# --- команды роли --------------------------------------------------------------------------------------------------

def parse_pairs(pos):
    """«<файл>=<новый текст>» → (корень worktree, [(путь от корня, новый текст)]); одна worktree, без повторов."""
    oe = O()
    roots, files = set(), []
    for a in pos:
        dst, src = a.split("=", 1)
        root = worktree_of(dst)
        rel = os.path.relpath(os.path.join(os.path.realpath(os.path.dirname(os.path.abspath(dst))),
                                           os.path.basename(dst)), root)
        if not FILES.fullmatch(rel):
            raise Refuse(f"{dst}: не из списка (.mcp.json, .claude/settings.json, .claude/settings.local.json, "
                         ".claude/hooks/<путь>) от корня worktree")
        raw = oe.read_file(src, oe.NEW_MAX)
        if raw is None:
            raise Refuse(f"{src}: не читается, ссылка или больше {oe.NEW_MAX // 1024} КБ")
        try:
            new = raw.decode("utf-8")
        except UnicodeDecodeError:
            raise Refuse(f"{src}: не UTF-8")
        check_text(rel, new)
        roots.add(root)
        files.append((rel, new))
    if len(roots) != 1 or len({r for r, _ in files}) != len(files):
        raise Refuse("все файлы — из одной worktree и без повторов")
    return roots.pop(), files


def cmd_request(args):
    oe, prog = O(), "pantheon config request"
    try:
        pos, kv = oe.parse_opts(args, ("--task", "--why"))
    except ValueError as e:
        return err(f"{prog}: {e}")
    if not pos or not oe.TASK_RE.fullmatch(kv.get("--task", "")) or any("=" not in a for a in pos):
        return err("вызов: " + USAGE.split(" | ")[0])
    qdir = own_dir()
    win, role = oe.who()
    why = " ".join(kv.get("--why", "").split())
    try:
        if not qdir or not win:
            raise Refuse("только из окна направления (нет PANTHEON_TMP) — вне окна правьте файлы сами")
        if len(pos) > MAX_FILES:
            raise Refuse(f"файлов больше {MAX_FILES} — разбейте на заявки")
        if not oe.why_ok(why):
            raise Refuse(f"--why длиннее {oe.WHY_MAX} знаков или с невидимым знаком")
        root, files = parse_pairs(pos)
        req = {"id": "pc-" + datetime.fromtimestamp(P.now()).strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(3),
               "root": root, "main": "", "window": win, "task": kv["--task"], "why": why, "role": role,
               "sid": os.environ.get("CLAUDE_CODE_SESSION_ID") or "", "created": P.now(), "files": []}
        with root_fd(root) as rfd:
            req["main"] = check_owner(req, rfd, early=True)
            for rel, new in files:
                cur = read_cur(rfd, rel)
                old = "" if cur is None else cur.decode("utf-8", "replace")
                if old == new and cur is not None:
                    raise Refuse(f"{rel}: новый текст совпадает с файлом — править нечего")
                req["files"].append({"rel": rel, "before": ABSENT if cur is None else oe.sha(cur), "after": oe.sha(new),
                                     "old": old, "new": new, "diff": make_diff(rel, old, new)})
            req["sha"] = req_sha(root, req["files"])
            facts(req, rfd, early=True)
    except Refuse as e:
        return err(f"{prog}: отказ — {e}")
    req.pop("window")
    try:
        os.makedirs(qdir, mode=0o700, exist_ok=True)
        oe.write_atomic(os.path.join(qdir, f"{req['id']}.req.json"), req)
    except OSError as e:
        return err(f"{prog}: заявку не записать ({e})", 3)
    req["window"] = win
    touch = window_text(req)
    print(f"заявка {req['id']}: {P.tilde(root)}, файлов {len(req['files'])}, sha {req['sha']}\n\n"
          + "".join(f["diff"] for f in req["files"])
          + f"\n{O().ZEUS_ONLY}"
          + "\nВопрос Зевсу (окно вопросов, варианты «А — Да, записать» и «Б — Нет»), строка целиком:\n  "
          + question(req) + "\n"
          + ("Или Touch ID: плановый проход покажет окно с этой заявкой, когда владелец у Mac.\n" if touch else
             "Окно Touch ID заявку не покажет — только «да» в окне вопросов.\n")
          + "Запишет плановый проход в эту worktree, если файлы до того не изменятся; "
          + ("репозиторий без remote — проход сам закоммитит их и вольёт в main, если ветка равна main (иначе тревога). "
             if has_remote(req["main"]) is False else "закоммить их сам. ")
          + f"Итог — pantheon config status {req['id']}")
    return 0


def cmd_status(args):
    rows = []
    dirs = [(own_dir(), O().who()[0])] if os.environ.get("PANTHEON_TMP") else queue_dirs()
    for d, win in dirs:
        with contextlib.suppress(OSError):
            for n in sorted(os.listdir(d)):
                m = re.fullmatch(r"(pc-\d{8}-\d{6}-[0-9a-f]{6})\.(req|result)\.json", n)
                if not m or (args and m.group(1) != args[0]):
                    continue
                if m.group(2) == "req":
                    req, _ = load_req(os.path.join(d, n))
                    if req:
                        rows.append(f"{m.group(1)}  ждёт «да» или Touch ID  {win}  {P.tilde(req['root'])}  "
                                    f"{', '.join(f['rel'] for f in req['files'])}  sha {req['sha'][:O().SHORT]}")
                else:
                    res = O().read_result(d, m.group(1)) or {}
                    rows.append(f"{m.group(1)}  {res.get('state')}  {win}  {str(res.get('note'))[:200]}")
    print("\n".join(rows) if rows else "заявок нет")
    return 0


def cmd_cancel(args):
    d = own_dir()
    if len(args) != 1 or not ID_RE.fullmatch(args[0]) or not d:
        return err("вызов: pantheon config cancel ID (из окна направления)")
    try:
        os.unlink(os.path.join(d, f"{args[0]}.req.json"))
    except OSError:
        return err(f"заявки {args[0]} в своей очереди нет", 1)
    print(f"заявка {args[0]} снята")
    return 0


# --- проход --------------------------------------------------------------------------------------------------------

def ask(text):
    """Окно Touch ID помощника слияния: 0 палец, 1 отказ, 2 не показать, 3 ответа нет (время вышло или окно закрыла
    система), None — помощника нет."""
    M = P.merge_mod()
    h = M.helper()
    if not h:
        return None
    try:
        return subprocess.run([h, text, str(M.WINDOW_WAIT), O().CANCEL_LABEL], stdin=subprocess.DEVNULL,
                              capture_output=True, timeout=M.WINDOW_WAIT + 60).returncode
    except (OSError, subprocess.SubprocessError):
        return 2


def consent_decision(req):
    """Последний ответ владельца у Зевса на «[id] …» не раньше заявки → (yes|no|wrong, заголовок) или None."""
    oe = O()
    days = min(30.0, max(0.1, (P.now() - req["created"]) / 86400 + 0.01))
    found, _, _ = P.consent_found(req["id"], days)
    own = [(t, head, body) for t, head, body in found if head.endswith(" у Зевса") and t >= int(req["created"])]
    if not own:
        return None
    _, head, body = own[-1]
    if not P.consent_is_yes(body):
        return "no", head
    q = oe.one_line(body.split("\nответ:")[0].removeprefix("вопрос:"))
    return ("yes" if q == oe.one_line(question(req)) else "wrong"), head


def approve_line(req):
    d = P.path("owner-log")
    if os.path.islink(d):
        raise OSError("owner-log — ссылка")
    os.makedirs(d, mode=0o700, exist_ok=True)
    fd = os.open(os.path.join(d, APPROVE_LOG), os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "a", encoding="utf-8") as fh:
        fh.write(f"{datetime.fromtimestamp(P.now()).astimezone().isoformat(timespec='seconds')} config-edit-approve "
                 f"{req['id']} {req['sha']}\n")


def apply(dfd, name, req, how, evidence):
    """Одна запись: заявка забрана переименованием, под замком facts заново и журнал открыт — файлы атомарно."""
    taken = f"{name}.taken"
    try:
        os.rename(name, taken, src_dir_fd=dfd, dst_dir_fd=dfd)
    except OSError:
        return None
    done = []
    try:
        with P.lock("config-edit-apply"), root_fd(req["root"]) as rfd:
            main = facts(req, rfd)
            journal_open().close()   # журнал не дописать — файлы не трогаю
            same_root(req["root"], rfd)   # подменили предка за время сверки — ни пальца в журнал, ни записи
            if how == "touchid":
                approve_line(req)
            for f in req["files"]:
                write_file(rfd, f["rel"], f["new"].encode("utf-8"))
                done.append(f["rel"])
            got = {f["rel"]: O().sha(read_cur(rfd, f["rel"]) or b"")[:12] for f in req["files"]}
            merged, tail = merge_after(req, main, rfd)
        extra = {} if merged is None else {"merged": merged}
        return finish(dfd, req, "done", f"записано ({'«да» в окне вопросов' if how == 'consent' else 'Touch ID'}) в "
                      f"{P.tilde(req['root'])}: {', '.join(done)} — {tail}", how=how, after=got,
                      evidence=evidence, **extra)
    except Refuse as e:
        return finish(dfd, req, "refused", str(e), how=how)
    except OSError as e:
        return finish(dfd, req, "failed", f"{type(e).__name__}: {e}; записано до сбоя: {', '.join(done) or 'ничего'}",
                      how=how)
    finally:
        with contextlib.suppress(OSError):
            os.unlink(taken, dir_fd=dfd)


def merge_after(req, main, rfd):
    """Вливание после записи (ff_main) → (merged, хвост итога): None — есть remote, коммит и PR роли; True — влито;
    False — не влито, тревога с причиной, файлы остались в worktree."""
    try:
        same_root(req["root"], rfd)   # git ниже пойдёт по пути
    except Refuse as e:
        P.alert_once("config-edit-ff", req["id"], f"настройки проекта: заявка {req['id']} — {e}; файлы записаны в "
                     "проверенную папку, а не в ту, что теперь по этому пути", "config-edit")
        return False, f"{e}: файлы — в проверенной папке, по этому пути теперь другая; в main не влито"
    try:
        line = ff_main(req, main)
    except (NoMerge, OSError) as e:
        why = str(e) if isinstance(e, NoMerge) else f"{type(e).__name__}: {e}"
        P.alert_once("config-edit-ff", req["id"], f"настройки проекта: заявка {req['id']} записана в "
                     f"{P.tilde(req['root'])}, но в main не влита — {why}", "config-edit")
        return False, f"в main НЕ влито (репозиторий без remote): {why}; файлы — в worktree, закоммить в свою ветку"
    if line is None:
        return None, "закоммить в свою ветку"
    return True, line


def drop(dfd, name, req, state, note):
    with contextlib.suppress(OSError):
        os.unlink(name, dir_fd=dfd)
    return finish(dfd, req, state, note)


def write_diff(req):
    p = diff_path(req)
    os.makedirs(os.path.dirname(p), mode=0o700, exist_ok=True)
    tmp = f"{p}.{os.getpid()}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write("".join(f["diff"] for f in req["files"]))
    os.replace(tmp, p)


def process(dfd, win, name):
    oe = O()
    req, raw = load_req(name, dir_fd=dfd)
    if req is None:
        with contextlib.suppress(OSError):
            os.unlink(name, dir_fd=dfd)
        return None
    req["window"] = win   # окно — по месту папки заявки, не из её текста
    if finished(req["id"]):
        return drop(dfd, name, req, "refused", "итог этой заявки уже в журнале — второй раз не применяется")
    try:
        # ctime первым: NaN из текста заявки min() иначе вернул бы, и сравнения времени ниже ничего бы не держали
        req["created"] = min(os.stat(name, dir_fd=dfd, follow_symlinks=False).st_ctime, req["created"])
    except OSError:
        return None
    if P.now() - req["created"] > oe.REQ_TTL:
        return drop(dfd, name, req, "dropped", f"заявка старше {oe.REQ_TTL // 3600} ч без ответа — снята")
    try:
        with root_fd(req["root"]) as rfd:
            facts(req, rfd)
    except Refuse as e:
        return drop(dfd, name, req, "refused", str(e))
    try:
        said = consent_decision(req)
    except P.ConsentLogError as e:
        P.alert_once("config-edit-consent", type(e).__name__, f"настройки проекта: {e}", "config-edit")
        said = None
    if said and said[0] == "yes":
        return apply(dfd, name, req, "consent", said[1])
    if said and said[0] == "no":
        return drop(dfd, name, req, "declined", f"владелец ответил не «да» ({said[1]})")
    if said:
        return drop(dfd, name, req, "refused", f"«да» на вопрос не дословно из заявки (sha {req['sha'][:oe.SHORT]}) — "
                    "новая заявка и вопрос строкой целиком")
    return touch(dfd, win, name, req, raw)


def touch(dfd, win, name, req, raw):
    """Touch ID, когда «да» нет: окно, когда владелец у Mac; палец — заявка перечитана, байты те же — запись."""
    oe = O()
    text = window_text(req)
    if text is None or P.idle_sec() > oe.PRESENT_SEC:
        return None
    mark = P.path("config-edit", "retry", req["id"])
    with contextlib.suppress(OSError):
        if P.now() - os.stat(mark).st_mtime < oe.RETRY_SEC:
            return None
    write_diff(req)
    code = ask(text)
    if code is None or code == 2:
        P.alert_once("config-edit-window", str(code), "настройки проекта: окно Touch ID не показать — заявки ждут «да» "
                     "в окне вопросов", "config-edit")
        return None
    if code == 3:
        os.makedirs(os.path.dirname(mark), mode=0o700, exist_ok=True)
        with open(mark, "w"):
            pass
        return None
    if code != 0:
        return drop(dfd, name, req, "declined", "владелец отказал в окне Touch ID")
    req2, raw2 = load_req(name, dir_fd=dfd)
    if req2 is None or raw2 != raw:
        return drop(dfd, name, req, "dropped", "заявку сменили или сняли, пока окно было открыто — палец не засчитан")
    req2["window"], req2["created"] = win, req["created"]   # время — уже ограниченное ctime, а не из текста заявки
    return apply(dfd, name, req2, "touchid", "Touch ID")


def pending():
    for d, _ in queue_dirs():
        with contextlib.suppress(OSError):
            if any(n.endswith(".req.json") for n in os.listdir(d)):
                return True
    return False


def cmd_run():
    if "CLAUDECODE" in os.environ or "CLAUDE_CODE_ENTRYPOINT" in os.environ:
        return err("pantheon config run: только плановый проход, не из окна Claude Code")
    why = P.merge_mod().clean_env()
    if why:
        return err(f"pantheon config run: {why} — окружение прохода подменено, прохода нет")
    rc = 0
    with P.lock("config-edit-run", block=False) as got:
        if not got:
            return 0
        for _, win in queue_dirs():
            dfd = open_queue(win)
            if dfd is None:
                continue
            try:
                for n in sorted(n for n in os.listdir(dfd) if n.endswith(".req.json")):
                    try:
                        process(dfd, win, n)
                    except Exception as e:  # noqa: BLE001 — одна заявка не останавливает остальные
                        rc = 1
                        P.alert_once("config-edit-run", type(e).__name__, f"настройки проекта: заявка {n} — "
                                     f"{type(e).__name__}: {e}", "config-edit")
                O().sweep(dfd)
            except OSError:
                continue
            finally:
                os.close(dfd)
    return rc


def main(rest):
    if not rest:
        return err(USAGE)
    cmd, args = rest[0], rest[1:]
    if cmd == "request":
        return cmd_request(args)
    if cmd == "status":
        return cmd_status(args)
    if cmd == "cancel":
        return cmd_cancel(args)
    if cmd == "run" and not args:
        return cmd_run()
    return err(USAGE)
