"""Выжимка из личного для другого направления не расходится с источником (metis-0889, решение владельца: вариант А —
один файл-источник, плановый проход копирует его сам) и проверка покрытия личных папок (metis-0894).

Пары — только из ~/.claude/pantheon/policy.toml, в коде имён направлений нет:

  [private_extract]
  pairs = [["~/ai/…/источник.md", "~/ai/…/копия.md"]]

Раздела нет — ничего не делается. Копия — строка-шапка с sha256 источника и дальше байты источника без изменений, права
0600, запись атомарная (временный файл в папке копии и os.replace). Папка открывается дескриптором по звену от ~/ai, без
перехода по ссылкам, и чтение, временный файл и замена идут через него: подмена папки ссылкой запись не уводит. Прямо
перед заменой копия перечитывается: изменилась за проход — не переписывается. Плановый проход (tick) пишет копию, только если её
нет или она не тронута после прошлой записи (sha тела совпадает с шапкой) либо тело уже равно источнику. Копия без
шапки или с другим телом — правлена руками: не переписывается, предупреждение; убрать или переименовать её — следующий
проход соберёт заново. Источника нет — копия цела, предупреждение. Отказ: путь не под ~/ai, с «..», ссылка (сам файл
или папка на пути под ~/ai), знак NUL в пути, не обычный файл, копия равна источнику, одна копия у двух пар, папка копии
не закрыта от чужих ролей — не лежит внутри [private] paths или web_paths policy.toml. Папка из web_paths считается
закрытой, хотя от неё отрезаны только роли с вебом: окно без веба её видит. Папку копии проход не создаёт.

Текст файлов не попадает ни в вывод, ни в журнал, ни в тревогу — только пути, sha и причина. Тревоги ставит tick
(ключ ALERT_KEY, одна на состояние); `pantheon check` только печатает предупреждения, код выхода не меняет.
PANTHEON_DRYRUN=1 — tick ничего не делает. Окну роли личное закрыто песочницей (EPERM): check из него пишет «не
проверено», а не отказ, а tick такую пару проблемой не считает — тревогу не ставит и не снимает; EACCES и EPERM вне
окна — отказ, как прежде.

Модуль — лист: ядро не импортирует, пути и тревоги получает от configure().
"""
import errno
import hashlib
import os
import re
import stat
import tomllib

ALERT_KEY = "private-extract"
WHO = "pantheon-tick"
COVER_KEY = "check-private-cover"
HEADER = "<!-- копия pantheon private_extract, не править; sha256 источника: {} -->\n"
HEADER_RE = re.compile(re.escape(HEADER.split("{}")[0].encode()) + rb"([0-9a-f]{64}) -->\n")
WRITABLE = ("absent", "stale", "mode")
WHY = {"stale": "копия отстала от источника", "absent": "копии нет", "mode": "права копии не 0600",
       "unseen": "окну роли закрыто чтение личного, сверяет плановый проход",
       "no-source": "источника нет, копия не тронута", "edited": "копия правлена руками, не переписываю (уберите её — "
       "следующий проход соберёт заново)"}

HOME = AI_HOME = STATE = None  # ставит configure()
alert_once = clear_once = stamp = private_conf = None
DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


def configure(home, ai_home, state, alert, clear, stamp_fn, conf_fn):
    global HOME, AI_HOME, STATE, alert_once, clear_once, stamp, private_conf
    HOME, AI_HOME, STATE, alert_once, clear_once, stamp, private_conf = (home, ai_home, state, alert, clear, stamp_fn,
                                                                        conf_fn)


class Refused(Exception):
    """Путь или файл не годится; текст — причина без содержимого файла."""


class Unseen(Exception):
    """Чтение закрыла песочница окна роли: о паре ничего не известно."""


def load_policy():
    """policy.toml → (dict, None) или ({}, причина). Файла нет — ({}, None)."""
    try:
        with open(os.path.join(HOME, ".claude", "pantheon", "policy.toml"), "rb") as fh:
            return tomllib.load(fh), None
    except FileNotFoundError:
        return {}, None
    except (OSError, ValueError) as e:
        return {}, f"policy.toml не читается ({type(e).__name__})"


def pairs():
    """→ (список пар «источник, копия», None), раздела нет — ([], None), раздел или policy.toml не разобран —
    ([], причина)."""
    policy, err = load_policy()
    if err:
        return [], err
    if "private_extract" not in policy:
        return [], None
    section = policy["private_extract"]
    rows = section.get("pairs") if isinstance(section, dict) else None
    if not isinstance(rows, list) or not all(
            isinstance(r, list) and len(r) == 2 and all(isinstance(x, str) and x for x in r) for r in rows):
        return [], "policy.toml [private_extract]: нужен pairs = [[\"источник\", \"копия\"], …]"
    return [tuple(r) for r in rows], None


def short(p):
    """Путь для вывода: «~» и без управляющих знаков (NUL в тексте уронил бы и запуск уведомления)."""
    p = "~" + p[len(HOME):] if p.startswith(HOME + os.sep) else p
    return "".join(c if c.isprintable() else "?" for c in p)


def closed_dirs(policy):
    """Папки, закрытые от чужих ролей: [private] paths и web_paths. Берётся только «~/…», как в сборке окон."""
    conf = private_conf(policy)
    return [os.path.realpath(os.path.join(HOME, x[2:])) for x in conf["paths"] + conf["web_paths"]
            if x.startswith("~/") and "\0" not in x]


def resolve(raw):
    """Путь пары → абсолютный путь под AI_HOME без ссылок ниже него, иначе Refused."""
    if "\0" in raw:  # realpath бросил бы ValueError мимо Refused
        raise Refused("в пути знак NUL")
    p = os.path.join(HOME, raw[2:]) if raw.startswith("~/") else raw
    if not os.path.isabs(p) or ".." in p.split("/"):
        raise Refused("путь не абсолютный или с «..»")
    p = os.path.normpath(p)
    if not p.startswith(os.path.normpath(AI_HOME) + os.sep):
        raise Refused("путь вне ~/ai")
    if os.path.realpath(p) != os.path.join(os.path.realpath(AI_HOME), os.path.relpath(p, AI_HOME)):
        raise Refused("ссылка на пути")
    return p


def open_folder(p):
    """Дескриптор папки файла p (под AI_HOME): по звену от настоящего ~/ai, ссылка на любом звене — OSError."""
    fd = os.open(os.path.realpath(AI_HOME), DIR_FLAGS)
    try:
        for part in os.path.relpath(os.path.dirname(p), AI_HOME).split(os.sep):
            deeper = os.open(part, DIR_FLAGS, dir_fd=fd)
            os.close(fd)
            fd = deeper
    except BaseException:
        os.close(fd)
        raise
    return fd


def read(p):
    """Файл p под AI_HOME → (байты, права); файла или его папки нет — (None, None); закрыт песочницей окна — Unseen;
    иначе Refused."""
    try:
        folder = open_folder(p)
        try:
            return read_at(folder, os.path.basename(p))
        finally:
            os.close(folder)
    except FileNotFoundError:
        return None, None
    except OSError as e:
        # песочница отвечает EPERM, права файла — EACCES: второе и в окне остаётся отказом
        if e.errno == errno.EPERM and (os.environ.get("PANTHEON_ROLE") or os.environ.get("SANDBOX_RUNTIME")):
            raise Unseen from e
        raise Refused(f"не прочитать: {e.strerror}") from e


def read_at(folder, name):
    """Обычный файл name в папке-дескрипторе, без перехода по ссылке → (байты, права); иначе Refused или OSError."""
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
    try:
        st = os.fstat(fd)  # до fdopen: на папке тот сам бросает IsADirectoryError
        if not stat.S_ISREG(st.st_mode):
            raise Refused("не обычный файл")
        with os.fdopen(fd, "rb", closefd=False) as fh:
            return fh.read(), stat.S_IMODE(st.st_mode)
    finally:
        os.close(fd)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def compare(data, copy, mode):
    """Байты источника и копии → ok | stale | mode | edited | absent."""
    if copy is None:
        return "absent"
    m = HEADER_RE.match(copy)
    if not m:
        return "edited"
    head, body = m.group(1).decode(), sha(copy[m.end():])
    if body == sha(data):
        if head != body:
            return "stale"
        return "ok" if mode == 0o600 else "mode"
    return "stale" if head == body else "edited"


def inspect(src_raw, dst_raw, taken, closed):
    """Пара → {src, dst, status, why, src_sha, copy_sha, data, copy}. taken — копии уже разобранных пар (дополняется),
    closed — закрытые от чужих ролей папки (closed_dirs)."""
    res = {"src": src_raw, "dst": dst_raw, "status": "refused", "why": None, "src_sha": None, "copy_sha": None,
           "data": None, "copy": None}
    try:
        src, dst = resolve(src_raw), resolve(dst_raw)
        res.update(src=src, dst=dst)
        if src.casefold() == dst.casefold():
            raise Refused("копия и источник — один файл")
        if dst.casefold() in taken:
            raise Refused("эта копия уже названа в другой паре")
        taken.add(dst.casefold())
        folder = os.path.realpath(os.path.dirname(dst))
        if not any(folder == c or folder.startswith(c + os.sep) for c in closed):
            raise Refused("папка копии не закрыта от чужих ролей: её нет в [private] paths и web_paths policy.toml "
                          "(папка из web_paths тоже считается закрытой, хотя от неё отрезаны только роли с вебом)")
        data = read(src)[0]
        copy, mode = read(dst)
    except Unseen:
        res.update(status="unseen", why=WHY["unseen"])
        return res
    except Refused as e:
        res["why"] = f"отказ: {e}"
        return res
    m = HEADER_RE.match(copy) if copy is not None else None
    res["copy_sha"] = sha(copy[m.end():] if m else copy) if copy is not None else None
    if data is None:
        res["status"] = "no-source"
    else:
        res.update(status=compare(data, copy, mode), src_sha=sha(data), data=data, copy=copy)
    res["why"] = WHY.get(res["status"])
    return res


def line(res):
    """Строка о паре: только пути, причина и начала sha."""
    shas = "; ".join(f"{name} {res[k][:12]}" for name, k in (("источник", "src_sha"), ("копия", "copy_sha")) if res[k])
    return f"{short(res['src'])} → {short(res['dst'])}: {res['why']}" + (f" ({shas})" if shas else "")


def inspect_all():
    """→ ([итоги пар], причина разбора раздела или None)."""
    rows, err = pairs()
    taken, closed = set(), closed_dirs(load_policy()[0])
    return [inspect(s, d, taken, closed) for s, d in rows], err


def write(dst, data, seen):
    """Атомарно: временный файл 0600 рядом с копией и os.replace, всё — через дескриптор папки. seen — байты копии при
    разборе (None — её не было): к замене они другие — Refused, правка цела. Сбой — OSError, временный файл убран."""
    folder = open_folder(dst)
    try:
        name, tmp = os.path.basename(dst), ".private-extract-" + os.urandom(8).hex()
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=folder)
        try:
            with os.fdopen(fd, "wb") as fh:
                os.fchmod(fh.fileno(), 0o600)
                fh.write(HEADER.format(sha(data)).encode() + data)
            try:
                current = read_at(folder, name)[0]
            except FileNotFoundError:
                current = None
            if current != seen:
                raise Refused("копия изменилась во время прохода, не переписываю")
            os.replace(tmp, name, src_dir_fd=folder, dst_dir_fd=folder)
        except BaseException:
            os.unlink(tmp, dir_fd=folder)
            raise
    finally:
        os.close(folder)


def log(t, text):
    os.makedirs(os.path.join(STATE, "logs"), exist_ok=True)
    with open(os.path.join(STATE, "logs", "tick.log"), "a", encoding="utf-8") as fh:
        fh.write(f"{stamp(t)} private-extract: {' '.join(text.split())}\n")


def sync():
    """Разобрать пары и записать отставшие копии → ([строки о записи], [строки о проблемах], есть ли пара, которую окну
    роли не видно: о ней ничего не известно, это не проблема)."""
    results, err = inspect_all()
    wrote, bad, unseen = [], [err] if err else [], False
    for res in results:
        if res["status"] in WRITABLE:
            try:
                write(res["dst"], res["data"], res["copy"])
                wrote.append(f"{short(res['src'])} → {short(res['dst'])}: записана, sha {res['src_sha'][:12]}")
            except OSError as e:
                res["why"] = f"копия не записана: {e.strerror}"
                bad.append(line(res))
            except Refused as e:
                res["why"] = f"отказ: {e}"
                bad.append(line(res))
        elif res["status"] == "unseen":
            unseen = True
        elif res["status"] != "ok":
            bad.append(line(res))
    return wrote, bad, unseen


def tick(t):
    """Проход тика → строка журнала или None (ничего нового)."""
    if os.environ.get("PANTHEON_DRYRUN") == "1":
        return None
    wrote, bad, unseen = sync()
    if bad:
        text = "; ".join(bad)
        alert_once(ALERT_KEY, text, "копия личной выжимки: " + text[:400], WHO)
    elif not unseen:  # невидимая пара: прежнюю тревогу планового прохода не снимать
        clear_once(ALERT_KEY)
    if not wrote:  # проблемы уже названы тревогой — журнал ими каждый тик не растёт
        return None
    text = "; ".join(wrote + bad)
    log(t, text)
    return text


def check():
    """pantheon check: предупреждение на каждую разошедшуюся пару, закрытая окну роли — «не проверено». Ничего не
    пишет."""
    results, err = inspect_all()
    if err:
        print(f"предупреждение · выжимка {err}")
    for r in results:
        if r["status"] != "ok":
            print(f"{'не проверено' if r['status'] == 'unseen' else 'предупреждение'} · выжимка {line(r)}")


def cover(paths, personal, quiet):
    """metis-0894: личная папка ~/ai/knowledge/<x> из PERSONAL (lib/moved.py) есть на диске, а [private] paths
    policy.toml (paths) её не покрывает — сведения владельца открыты окнам ролей. Предупреждение (тик — тревога один раз
    на набор), код выхода check не меняет. Имя папки берём из списка ~/ai/knowledge: в окне роли сама папка под
    denyRead. → список непокрытых папок."""
    covered = [os.path.realpath(os.path.join(HOME, p[2:]) if p.startswith("~/") else p) for p in paths
               if "\0" not in p]
    kn = os.path.join(AI_HOME, "knowledge")
    try:
        names = set(os.listdir(kn))
    except OSError:
        return []
    bare = []
    for x in personal:
        if x not in names:
            continue
        d = os.path.realpath(os.path.join(kn, x))
        if not any(d == c or d.startswith(c + os.sep) for c in covered):
            bare.append(x)
    text = (f"личное ~/ai/knowledge/{{{','.join(bare)}}} не покрыто [private] paths policy.toml — окна ролей его "
            "читают; добавить пути в [private] paths (или убрать строку paths: умолчание закрывает все)")
    if not quiet:
        if bare:
            print(f"предупреждение · {text}")
    elif bare:
        alert_once(COVER_KEY, ",".join(bare), text, "check")
    else:
        clear_once(COVER_KEY)
    return bare
