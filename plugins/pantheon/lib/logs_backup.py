"""Местные копии журналов, на которых держатся согласие владельца и шлюз слияния (metis-1028).

Что копируется: STATE/owner-log/*.md, *.jsonl, *.log (слова владельца, ответы с доски, журналы Touch ID; подпапка
unconfirmed/ — не слова владельца, её нет) и STATE/merge-gate/records.jsonl, carry.jsonl. Куда —
STATE/outside/test-env/owner-log-backup, снимки <ГГГГММДД-ЧЧММСС>/ (UTC: перевод часов не меняет порядок) с manifest.json (sha256, размер). Место выбрано по
правам: test-env окнам ролей уже закрыта на чтение (WINDOW_SECRET_DIRS в pantheon.py: и Bash, и Read с Grep), прогонам
вне окна — их профилем, так же там лежат raw/ и run/. Остальная STATE окнам на чтение открыта, папка рядом со STATE
закрыта только Bash. Остаток: удаление всей STATE забирает и копии, потеря диска тоже — наружу и в git они не уходят.

Когда: плановый проход каждого Mac раз в час (EVERY); ничего не изменилось — нового снимка нет. Хранится KEEP снимков.

Журналы дописываются, а owner-log ещё и убирает дежурный: записи старше срока уходят, журнал без свежих записей
удаляется (правило и срок — owner_log_keep.py, одно с watch.py). Источник, который не продолжает последнюю целую копию
и не получается из неё такой уборкой (пропал, стал короче, начало другое, не читается, ссылка), — порча: в новый
снимок идёт прежняя целая копия, ротация её не вытесняет, и встаёт тревога. Дописанный в конец мусор так не виден.

Копию читает только этот модуль: согласие (consent, merge, хуки) и шлюз guard смотрят в STATE. Сама назад она не
возвращается. `pantheon logs-backup restore` — проба: печатает, что вернётся, и ничего не меняет. С --apply пишет, и
только из терминала владельца, не из Claude Code. Журнал, который продолжает копию, не трогается; испорченный
откладывается в <папка копий>/replaced/<время>/ целиком, поверх существующего файла запись не идёт (os.link).

Права: папки 0700, файлы 0600 и не шире исходных. Текст журналов не печатается: только имена, размеры, sha и причина.
PANTHEON_DRYRUN=1 — tick ничего не делает. Ядро модуль не импортирует, STATE и тревоги приходят аргументами.
"""
import contextlib
import fcntl
import hashlib
import importlib.util
import json
import os
import re
import shutil
import stat
import sys
from datetime import UTC, datetime

_spec = importlib.util.spec_from_file_location("pantheon_owner_log_keep", os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "owner_log_keep.py"))  # python идёт с -I: обычного import соседей нет
KEEP_RULE = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(KEEP_RULE)

EVERY = 3600          # секунд между проходами
KEEP = 12             # снимков
ALERT_KEY = "logs-backup"
CRASH_KEY = "logs-backup-crash"
WHO = "pantheon-tick"
OWNER = "owner-log"
NORMAL = {"same": "совпадает с копией, не трогаю", "ahead": "цел и новее копии, не трогаю",
          "expired": "удалён уборкой: все записи старше срока хранения, не возвращаю"}  # исходы verdict без порчи
GATE = ("merge-gate/records.jsonl", "merge-gate/carry.jsonl")
NAME_RE = re.compile(r"owner-log/[^/\0.][^/\0]*\.(?:md|jsonl|log)|merge-gate/(?:records|carry)\.jsonl")
SNAP_RE = re.compile(r"\d{8}-\d{6}")
USAGE = """pantheon logs-backup status                         снимки, их целость и журналы, которые разошлись с копией
pantheon logs-backup run [--fresh]                  снимок сейчас; --fresh — принять журналы как есть за новое начало
pantheon logs-backup restore [снимок] [журнал…] [--apply]   проба; --apply — вернуть (только в вашем терминале)"""


class Refused(Exception):
    """Дальше идти нельзя; текст — причина без содержимого журналов."""


def root(state):
    return os.path.join(state, "outside", "test-env", "owner-log-backup")


def show(name):
    """Имя для вывода без управляющих знаков."""
    return "".join(c if c.isprintable() else "?" for c in name)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def private_dir(p):
    """Своя папка 0700, не ссылка. Недостающие папки над ней — тоже 0700 (makedirs дал бы им права по umask)."""
    if not os.path.lexists(p):
        if not os.path.isdir(os.path.dirname(p)):
            private_dir(os.path.dirname(p))
        with contextlib.suppress(FileExistsError):
            os.mkdir(p, 0o700)
    st = os.lstat(p)
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid():
        raise Refused(f"{p}: ссылка, не папка или чужая")
    os.chmod(p, 0o700)


def read(base, name):
    """Файл base/name → (байты, права), нет — (None, None). Ссылка (файл или его папка), не обычный файл — Refused."""
    p = os.path.join(base, name)
    if os.path.islink(os.path.dirname(p)):
        raise Refused("папка — ссылка")
    try:
        fd = os.open(p, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except (FileNotFoundError, NotADirectoryError):
        return None, None
    except OSError as e:
        raise Refused(f"не прочитать: {e.strerror}") from e
    st = os.fstat(fd)
    if not stat.S_ISREG(st.st_mode):
        os.close(fd)
        raise Refused("не обычный файл")
    with os.fdopen(fd, "rb") as fh:
        try:
            return fh.read(), stat.S_IMODE(st.st_mode)
        except OSError as e:
            raise Refused(f"не прочитать: {e.strerror}") from e


def write_new(p, data, mode=0o600):
    """Новый файл с правами 0600 или уже; существующий — FileExistsError."""
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
        os.fchmod(fh.fileno(), mode & 0o600)


@contextlib.contextmanager
def locked(state):
    """Один проход за раз: плановый и ручной."""
    private_dir(root(state))
    fd = os.open(os.path.join(root(state), ".lock"), os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as e:
            raise Refused("идёт другой проход копий, повторите") from e
        yield
    finally:
        os.close(fd)


# --- снимки -------------------------------------------------------------------

def snapshots(state):
    """Имена снимков, новые первыми."""
    try:
        names = os.listdir(root(state))
    except (FileNotFoundError, NotADirectoryError):
        return []
    return sorted((n for n in names if SNAP_RE.fullmatch(n)), reverse=True)


def manifest(state, snap):
    """Файлы снимка: {имя: {"sha256", "size"}}; описи нет, не читается или имя не из списка журналов — Refused."""
    return manifest_doc(state, snap)["files"]


def manifest_doc(state, snap):
    try:
        data, _ = read(os.path.join(root(state), snap), "manifest.json")
        doc = json.loads(data) if data is not None else {}
        files = doc["files"]
        if isinstance(files, dict) and all(NAME_RE.fullmatch(n) and isinstance(v["sha256"], str)
                                           for n, v in files.items()):
            return doc
    except (ValueError, KeyError, TypeError):
        pass
    raise Refused(f"снимок {snap}: опись не читается")


def copy_of(state, snap, name, files):
    """Байты копии, сверенные с описью, иначе Refused."""
    data, _ = read(os.path.join(root(state), snap), name)
    if data is None or sha(data) != files[name]["sha256"]:
        raise Refused(f"снимок {snap}: копия {show(name)} испорчена (sha не сходится с описью)")
    return data


def good_copies(state):
    """Последняя целая копия каждого журнала → ({имя: байты}, {имя, у которого целых копий нет}). Снимок «fresh» —
    новое начало: копии старше него журналам больше не образец."""
    good, seen = {}, set()
    for snap in snapshots(state):
        try:
            doc = manifest_doc(state, snap)
        except Refused:
            continue
        files = doc["files"]
        for name in files:
            seen.add(name)
            if name not in good:
                with contextlib.suppress(Refused):
                    good[name] = copy_of(state, snap, name, files)
        if doc.get("fresh"):
            break
    return good, seen - set(good)


def live_names(state):
    try:
        own = [f"{OWNER}/{n}" for n in os.listdir(os.path.join(state, OWNER))]
    except (FileNotFoundError, NotADirectoryError):
        own = []
    return sorted(n for n in own if NAME_RE.fullmatch(n)) + [n for n in GATE if os.path.lexists(os.path.join(state, n))]


def stamp(t):
    """Имя снимка: UTC, чтобы порядок имён был порядком времени и при переводе часов."""
    return datetime.fromtimestamp(t, UTC).strftime("%Y%m%d-%H%M%S")


def verdict(name, live, copy, t):
    """Журнал против копии: ключ NORMAL ("ahead" — дописан или убран по сроку) | причина порчи словами."""
    if name.startswith(OWNER + "/") and KEEP_RULE.cleaned(live, copy, name, t):
        return "expired" if live is None else "ahead"
    if live is None:
        return "файла нет"
    if live == copy:
        return "same"
    if live.startswith(copy):
        return "ahead"
    return "стал короче копии" if len(live) < len(copy) else "начало не совпадает с копией"


def compare(state, good, t):
    """→ ({имя: (байты для снимка, права)}, {имя: причина порчи}). Испорченный журнал — прежняя целая копия."""
    take, bad = {}, {}
    for name in sorted(set(live_names(state)) | set(good)):
        try:
            data, mode = read(state, name)
            why = verdict(name, data, good[name], t) if name in good else "same"
        except Refused as e:
            data, mode, why = None, None, str(e)
        if why not in NORMAL:
            bad[name] = why
            data, mode = good.get(name), 0o600
        if data is not None:
            take[name] = (data, mode)
    return take, bad


def intact(state, take):
    """Последний снимок цел и держит ровно эти байты — новый не нужен."""
    snaps = snapshots(state)
    if not snaps:
        return not take
    try:
        files = manifest(state, snaps[0])
        return set(files) == set(take) and all(copy_of(state, snaps[0], n, files) == take[n][0] for n in take)
    except Refused:
        return False


def write_snapshot(state, take, t, fresh=False):
    """Снимок целиком во временной папке, затем переименование: недописанного снимка под своим именем не бывает."""
    base = root(state)
    snap = stamp(t)
    tmp = os.path.join(base, ".tmp")
    if os.path.lexists(tmp):  # остаток упавшего прохода
        shutil.rmtree(tmp)
    private_dir(tmp)
    for name, (data, mode) in take.items():
        private_dir(os.path.dirname(os.path.join(tmp, name)))
        write_new(os.path.join(tmp, name), data, mode)
    files = {n: {"sha256": sha(d), "size": len(d)} for n, (d, _) in take.items()}
    write_new(os.path.join(tmp, "manifest.json"), json.dumps({"v": 1, "time": t, "fresh": fresh, "files": files},
                                                             ensure_ascii=False, indent=1).encode())
    if os.path.lexists(os.path.join(base, snap)):
        raise Refused(f"снимок {snap} уже есть, повторите через секунду")
    os.rename(tmp, os.path.join(base, snap))
    for old in snapshots(state)[KEEP:]:
        shutil.rmtree(os.path.join(base, old))
    return snap


def run(state, t, fresh=False):
    """Проход копий → (имя нового снимка или None, {имя: причина порчи}). fresh — журналы как есть, без сверки."""
    if not live_names(state) and not snapshots(state):
        return None, {}  # журналов ещё не было — папку копий не заводим
    with locked(state):
        good, lost = ({}, set()) if fresh else good_copies(state)
        take, bad = compare(state, good, t)
        for name in lost - set(take):
            bad.setdefault(name, "журнала нет, и целых копий нет")
        if fresh and bad:
            raise Refused("; ".join(f"{show(n)}: {why}" for n, why in bad.items()))
        return (None if intact(state, take) and not fresh else write_snapshot(state, take, t, fresh)), bad


def mark_path(state):
    return os.path.join(state, "logs-backup.json")


def recent(state, t):
    try:
        with open(mark_path(state), encoding="utf-8") as fh:
            return 0 <= t - json.load(fh)["checked"] < EVERY
    except (OSError, ValueError, KeyError, TypeError):
        return False


def set_mark(state, t):
    tmp = mark_path(state) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump({"checked": t}, fh)
    os.replace(tmp, mark_path(state))


def tick(t, state, alert_once, clear_once):
    """Шаг планового прохода: свои сбои — тревогой, остальной проход идёт дальше."""
    if os.environ.get("PANTHEON_DRYRUN") == "1" or recent(state, t):
        return
    try:
        _, bad = run(state, t)
        set_mark(state, t)
    except Exception as e:  # сбой копий не должен останавливать плановый проход
        why = str(e) if isinstance(e, Refused) else f"{type(e).__name__}: {getattr(e, 'strerror', None) or ''}"
        alert_once(CRASH_KEY, why, f"копии журналов не сделаны: {why}", WHO)
        return
    clear_once(CRASH_KEY)
    if not bad:
        clear_once(ALERT_KEY)
        return
    text = "; ".join(f"{show(n)} — {why}" for n, why in sorted(bad.items()))
    alert_once(ALERT_KEY, text, f"журнал повреждён или пропал: {text}. Копии — в {root(state)}, целы ли — "
               "`pantheon logs-backup status`. Проба восстановления: `pantheon logs-backup restore`; вернуть — с --apply в терминале владельца. Журнал "
               "менялся намеренно — там же `pantheon logs-backup run --fresh`", WHO)


# --- восстановление -----------------------------------------------------------

def plan(state, snap, names, t):
    """→ [(имя, байты копии, что с журналом)] по снимку; любая испорченная копия — Refused до первой записи."""
    files = manifest(state, snap)
    for n in names:
        if n not in files:
            raise Refused(f"снимок {snap}: журнала {show(n)} в нём нет")
    out = []
    for name in sorted(names or files):
        copy = copy_of(state, snap, name, files)
        try:
            why = verdict(name, read(state, name)[0], copy, t)
        except Refused as e:
            why = str(e)
        out.append((name, copy, why))
    return out


def put_back(state, name, copy, aside):
    """Журнал ← копия. Прежний файл целиком уходит в aside; между делом появился новый — отказ, а не запись поверх."""
    dst = os.path.join(state, name)
    if os.path.islink(os.path.dirname(dst)):
        raise Refused(f"{show(name)}: папка журнала — ссылка, уберите её")
    private_dir(os.path.dirname(dst))
    tmp = os.path.join(root(state), ".restore")
    with contextlib.suppress(FileNotFoundError):
        os.remove(tmp)
    write_new(tmp, copy)
    moved = os.path.lexists(dst)
    if moved:
        private_dir(os.path.dirname(aside))
        private_dir(aside)
        private_dir(os.path.dirname(os.path.join(aside, name)))
        os.rename(dst, os.path.join(aside, name))
    try:
        os.link(tmp, dst)
    except FileExistsError as e:
        raise Refused(f"{show(name)}: журнал появился во время восстановления, поверх не пишу; прежний — в {aside}, "
                      "повторите") from e
    finally:
        os.remove(tmp)
    if not (read(state, name)[0] or b"").startswith(copy):
        raise Refused(f"{show(name)}: после записи не сходится с копией")
    return moved


def by_agent():
    """Подсказка owner_tty, если зовёт агент, иначе пустая строка."""
    spec = importlib.util.spec_from_file_location("pantheon_owner_tty", os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                                                                    "owner_tty.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m.HINT if m.by_agent() else ""


def restore(state, args, t):
    apply = "--apply" in args
    rest = [a for a in args if a != "--apply"]
    snaps = snapshots(state)
    snap = rest.pop(0) if rest and SNAP_RE.fullmatch(rest[0]) else (snaps[0] if snaps else None)
    if snap not in snaps:
        raise Refused(f"снимка {snap} нет" if snap else "снимков нет")
    rows = plan(state, snap, rest, t)
    todo = [r for r in rows if r[2] not in NORMAL]
    print(f"снимок {snap} ({root(state)})")
    for name, copy, why in rows:
        what = NORMAL.get(why, f"{why} — {'вернуть' if not apply else 'возвращаю'}")
        print(f"  {show(name)}: копия {len(copy)} байт, sha {sha(copy)[:12]}; {what}")
    if not todo:
        print("возвращать нечего")
        return 0
    if not apply:
        print(f"проба: ничего не изменено; вернуть {len(todo)} — та же команда с --apply в вашем терминале")
        return 0
    aside = os.path.join(root(state), "replaced", stamp(t))
    moved = [name for name, copy, _ in todo if put_back(state, name, copy, aside)]
    with contextlib.suppress(FileNotFoundError):
        os.remove(mark_path(state))  # ближайший проход сверит заново и снимет тревогу
    print(f"возвращено журналов: {len(todo)}, sha сверены")
    if moved:
        print(f"прежние файлы — в {aside}: записи новее копии остались только там")
    return 0


def status(state, t):
    snaps = snapshots(state)
    print(f"копии: {root(state)}, снимков {len(snaps)}")
    broken = []
    for snap in snaps:
        try:
            files = manifest(state, snap)
            size = sum(len(copy_of(state, snap, n, files)) for n in files)
            print(f"  {snap}: журналов {len(files)}, {size} байт, цел")
        except Refused as e:
            broken.append(snap)
            print(f"  {e}")
    good, lost = good_copies(state)
    _, bad = compare(state, good, t)
    for name in sorted(lost):
        bad.setdefault(name, "целых копий нет")
    for name, why in sorted(bad.items()):
        print(f"  {show(name)}: {why}")
    if not snaps:
        raise Refused("снимков нет")
    if bad or broken:
        raise Refused(f"журналов с расхождением {len(bad)}, испорченных снимков {len(broken)}")
    print("журналы продолжают копии")
    return 0


def main(args, state, t):
    cmd, rest = (args[0], args[1:]) if args else ("", [])
    flags = {"status": set(), "run": {"--fresh"}, "restore": {"--apply"}}.get(cmd)
    if flags is None or any(a.startswith("-") and a not in flags for a in rest) or (
            cmd != "restore" and set(rest) - flags):
        print(USAGE, file=sys.stderr)
        return 2
    if {"--apply", "--fresh"} & set(rest) and (hint := by_agent()):
        print(f"pantheon logs-backup {cmd} {'--apply' if cmd == 'restore' else '--fresh'}: только в вашем терминале, "
              f"не из Claude Code, Codex или Kimi. {hint}", file=sys.stderr)
        return 2
    try:
        if cmd == "status":
            return status(state, t)
        if cmd == "restore":
            with locked(state):
                return restore(state, rest, t)
        snap, bad = run(state, t, fresh="--fresh" in rest)
        print(f"снимок {snap}" if snap else "изменений нет, новый снимок не нужен")
        if bad:
            raise Refused("повреждены: " + "; ".join(f"{show(n)} — {why}" for n, why in sorted(bad.items())))
        return 0
    except Refused as e:
        print(f"pantheon logs-backup {cmd}: {e}", file=sys.stderr)
    except OSError as e:
        print(f"pantheon logs-backup {cmd}: {type(e).__name__}: {e.strerror}", file=sys.stderr)
    return 1
