"""Выжимка из личного для другого направления не расходится с источником (metis-0889, решение владельца: вариант А —
один файл-источник, плановый проход копирует его сам) и проверка покрытия личных папок (metis-0894).

Пары — только из ~/.claude/pantheon/policy.toml, в коде имён направлений нет:

  [private_extract]
  pairs = [["~/ai/…/источник.md", "~/ai/…/копия.md"]]

Раздела нет — ничего не делается. Копия — строка-шапка с sha256 источника и дальше байты источника без изменений, права
0600, запись атомарная (временный файл в папке копии и os.replace). Плановый проход (tick) пишет копию, только если её
нет или она не тронута после прошлой записи (sha тела совпадает с шапкой) либо тело уже равно источнику. Копия без
шапки или с другим телом — правлена руками: не переписывается, предупреждение; убрать или переименовать её — следующий
проход соберёт заново. Источника нет — копия цела, предупреждение. Отказ: путь не под ~/ai, с «..», ссылка (сам файл
или папка на пути под ~/ai), не обычный файл, копия равна источнику, одна копия у двух пар. Папку копии проход не
создаёт.

Текст файлов не попадает ни в вывод, ни в журнал, ни в тревогу — только пути, sha и причина. Тревоги ставит tick
(ключ ALERT_KEY, одна на состояние); `pantheon check` только печатает предупреждения, код выхода не меняет.
PANTHEON_DRYRUN=1 — tick ничего не делает.

Модуль — лист: ядро не импортирует, пути и тревоги получает от configure().
"""
import hashlib
import os
import re
import stat
import tempfile
import tomllib

ALERT_KEY = "private-extract"
WHO = "pantheon-tick"
COVER_KEY = "check-private-cover"
HEADER = "<!-- копия pantheon private_extract, не править; sha256 источника: {} -->\n"
HEADER_RE = re.compile(re.escape(HEADER.split("{}")[0].encode()) + rb"([0-9a-f]{64}) -->\n")
WRITABLE = ("absent", "stale", "mode")
WHY = {"stale": "копия отстала от источника", "absent": "копии нет", "mode": "права копии не 0600",
       "no-source": "источника нет, копия не тронута", "edited": "копия правлена руками, не переписываю (уберите её — "
       "следующий проход соберёт заново)"}

HOME = AI_HOME = STATE = None  # ставит configure()
alert_once = clear_once = stamp = None


def configure(home, ai_home, state, alert, clear, stamp_fn):
    global HOME, AI_HOME, STATE, alert_once, clear_once, stamp
    HOME, AI_HOME, STATE, alert_once, clear_once, stamp = home, ai_home, state, alert, clear, stamp_fn


class Refused(Exception):
    """Путь или файл не годится; текст — причина без содержимого файла."""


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
    return "~" + p[len(HOME):] if p.startswith(HOME + os.sep) else p


def resolve(raw):
    """Путь пары → абсолютный путь под AI_HOME без ссылок ниже него, иначе Refused."""
    p = os.path.join(HOME, raw[2:]) if raw.startswith("~/") else raw
    if not os.path.isabs(p) or ".." in p.split("/"):
        raise Refused("путь не абсолютный или с «..»")
    p = os.path.normpath(p)
    if not p.startswith(os.path.normpath(AI_HOME) + os.sep):
        raise Refused("путь вне ~/ai")
    if os.path.realpath(p) != os.path.join(os.path.realpath(AI_HOME), os.path.relpath(p, AI_HOME)):
        raise Refused("ссылка на пути")
    return p


def read(p):
    """Обычный файл без перехода по ссылке → (байты, права); файла нет — (None, None); иначе Refused."""
    try:
        fd = os.open(p, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None, None
    except OSError as e:
        raise Refused(f"не прочитать: {e.strerror}") from e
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


def inspect(src_raw, dst_raw, taken):
    """Пара → {src, dst, status, why, src_sha, copy_sha, data}. taken — копии уже разобранных пар (дополняется)."""
    res = {"src": src_raw, "dst": dst_raw, "status": "refused", "why": None, "src_sha": None, "copy_sha": None,
           "data": None}
    try:
        src, dst = resolve(src_raw), resolve(dst_raw)
        res.update(src=src, dst=dst)
        if src.casefold() == dst.casefold():
            raise Refused("копия и источник — один файл")
        if dst.casefold() in taken:
            raise Refused("эта копия уже названа в другой паре")
        taken.add(dst.casefold())
        data = read(src)[0]
        copy, mode = read(dst)
    except Refused as e:
        res["why"] = f"отказ: {e}"
        return res
    m = HEADER_RE.match(copy) if copy is not None else None
    res["copy_sha"] = sha(copy[m.end():] if m else copy) if copy is not None else None
    if data is None:
        res["status"] = "no-source"
    else:
        res.update(status=compare(data, copy, mode), src_sha=sha(data), data=data)
    res["why"] = WHY.get(res["status"])
    return res


def line(res):
    """Строка о паре: только пути, причина и начала sha."""
    shas = "; ".join(f"{name} {res[k][:12]}" for name, k in (("источник", "src_sha"), ("копия", "copy_sha")) if res[k])
    return f"{short(res['src'])} → {short(res['dst'])}: {res['why']}" + (f" ({shas})" if shas else "")


def inspect_all():
    """→ ([итоги пар], причина разбора раздела или None)."""
    rows, err = pairs()
    taken = set()
    return [inspect(s, d, taken) for s, d in rows], err


def write(dst, data):
    """Атомарно: временный файл 0600 рядом с копией и os.replace. Сбой — OSError, временный файл убран."""
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(dst), prefix=".private-extract-")
    try:
        with os.fdopen(fd, "wb") as fh:
            os.fchmod(fh.fileno(), 0o600)
            fh.write(HEADER.format(sha(data)).encode() + data)
        os.replace(tmp, dst)
    except BaseException:
        os.unlink(tmp)
        raise


def log(t, text):
    os.makedirs(os.path.join(STATE, "logs"), exist_ok=True)
    with open(os.path.join(STATE, "logs", "tick.log"), "a", encoding="utf-8") as fh:
        fh.write(f"{stamp(t)} private-extract: {' '.join(text.split())}\n")


def sync():
    """Разобрать пары и записать отставшие копии → ([строки о записи], [строки о проблемах])."""
    results, err = inspect_all()
    wrote, bad = [], [err] if err else []
    for res in results:
        if res["status"] in WRITABLE:
            try:
                write(res["dst"], res["data"])
                wrote.append(f"{short(res['src'])} → {short(res['dst'])}: записана, sha {res['src_sha'][:12]}")
            except OSError as e:
                res["why"] = f"копия не записана: {e.strerror}"
                bad.append(line(res))
        elif res["status"] != "ok":
            bad.append(line(res))
    return wrote, bad


def tick(t):
    """Проход тика → строка журнала или None (ничего нового)."""
    if os.environ.get("PANTHEON_DRYRUN") == "1":
        return None
    wrote, bad = sync()
    if bad:
        text = "; ".join(bad)
        alert_once(ALERT_KEY, text, "копия личной выжимки: " + text[:400], WHO)
    else:
        clear_once(ALERT_KEY)
    if not wrote:  # проблемы уже названы тревогой — журнал ими каждый тик не растёт
        return None
    text = "; ".join(wrote + bad)
    log(t, text)
    return text


def check():
    """pantheon check: предупреждение на каждую разошедшуюся пару. Ничего не пишет."""
    results, err = inspect_all()
    for text in ([err] if err else []) + [line(r) for r in results if r["status"] != "ok"]:
        print(f"предупреждение · выжимка {text}")


def cover(paths, personal, quiet):
    """metis-0894: личная папка ~/ai/knowledge/<x> из PERSONAL (lib/moved.py) есть на диске, а [private] paths
    policy.toml (paths) её не покрывает — сведения владельца открыты окнам ролей. Предупреждение (тик — тревога один раз
    на набор), код выхода check не меняет. Имя папки берём из списка ~/ai/knowledge: в окне роли сама папка под
    denyRead. → список непокрытых папок."""
    covered = [os.path.realpath(os.path.join(HOME, p[2:]) if p.startswith("~/") else p) for p in paths]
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
