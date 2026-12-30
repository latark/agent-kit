"""Код живой службы launchd: на каком она идёт и не сменился ли он выпуском (metis-1725).

plist службы зовёт current/bin/pantheon — путь постоянный, поэтому после выпуска его текст прежний, а процесс KeepAlive
остаётся на старом коде. Служба сама записывает файлы своего кода с их sha256 (svc_code_mark), а сверка служб
сравнивает запись с тем же в current (svc_code_stale): сменилось — перезапуск прежним путём bootout и svc_start.

Файлы — по факту загрузки, без списка: всё, что команда службы загрузила сверх общего ядра. Ядро (run.py, pantheon.py и
то, что он загружает для любой команды) не считается: оно меняется почти каждым выпуском, а перезапуск выгружает
модель qmd. Правка ядра доходит до службы со следующим её перезапуском. Не видны и модули, загруженные после отметки.

Запись действует для одного pid: новый процесс пишет свою, поэтому на одну смену кода приходится один перезапуск. Записи нет
(служба без svc_code_mark) — не перезапускать. Идущий запрос держит flock на <имя>.lock: перезапуск ждёт простоя, но не
дольше BUSY_MAX. Начало ожидания сверка пишет в свой файл <имя>.busy: <имя>.json пишет только служба, иначе сверка
затёрла бы запись процесса, который запустился, пока она шла. Тесты: test_svc_code.py.
"""
import contextlib
import fcntl
import gc
import hashlib
import os
import sys
import types

# P — модуль pantheon: его ставит загрузчик pantheon._attach до выполнения файла, «P = None» здесь затёр бы его.

__all__ = ["svc_busy_gate", "svc_code_base", "svc_code_mark", "svc_code_stale"]
ENV = "PANTHEON_SVC_CODE"  # имя службы; ставит plist (SVC_TMPL), доходит через service-run
BUSY_MAX = 1800  # с: запросы идут без перерыва дольше — перезапуск всё равно, иначе правка не дошла бы никогда
BASE = set()


def loaded():
    """Файлы плагина, чей код загружен в процесс. По функциям и модулям в памяти, а не sys.modules: модули lib загружены
    по пути файла и там не числятся, а сам объект модуля бывает уже собран — остаются его функции."""
    root = os.path.realpath(P.PLUGIN) + os.sep
    files = set()
    for o in gc.get_objects():
        if type(o) is types.FunctionType:
            files.add(o.__code__.co_filename)
        elif type(o) is types.ModuleType:
            files.add(vars(o).get("__file__"))
    files = {os.path.realpath(f) for f in files if isinstance(f, str)}
    return {f[len(root):] for f in files if f.startswith(root)}


def digests(root, files):
    """{файл: sha256}, удалённый — None; прочесть не вышло — OSError."""
    out = {}
    for f in files:
        try:
            with open(os.path.join(root, f), "rb") as fh:
                out[f] = hashlib.sha256(fh.read()).hexdigest()
        except FileNotFoundError:
            out[f] = None
    return out


def _file(name, ext):
    return P.path("svc-code", name + ext)


def svc_code_base():
    """Начало main(): в процессе службы загруженное к этому моменту — ядро; у прочих команд — ничего."""
    if os.environ.get(ENV):
        BASE.update(loaded())


def svc_code_mark():
    """Служба готова работать: записать её код. Не под launchd — ничего; сбой записи службу не роняет."""
    name = os.environ.get(ENV)
    if not name:
        return
    try:
        P.write_json(_file(name, ".json"), {"pid": os.getpid(), "files": digests(P.PLUGIN, sorted(loaded() - BASE))})
    except OSError as e:
        print(f"служба {name}: код не записан ({e}) — после выпуска сама не перезапустится", file=sys.stderr, flush=True)


def svc_busy_gate(gate):
    """Очередь запросов службы (enter, leave — как у ondemand.Gate): пока запрос в ней, <имя>.lock занят. → gate."""
    name = os.environ.get(ENV)
    if not name:
        return gate
    enter, leave, held = gate.enter, gate.leave, {}

    def hold(ticket, *args):
        try:
            os.makedirs(P.path("svc-code"), exist_ok=True)
            held[ticket] = os.open(_file(name, ".lock"), os.O_RDWR | os.O_CREAT, 0o600)
            fcntl.flock(held[ticket], fcntl.LOCK_SH | fcntl.LOCK_NB)
        except OSError:
            pass  # без отметки занятости: поиск важнее, чем отсрочка перезапуска
        return enter(ticket, *args)

    def free(ticket):
        fd = held.pop(ticket, None)
        if fd is not None:
            os.close(fd)
        leave(ticket)

    gate.enter, gate.leave = hold, free
    return gate


def busy(name):
    """Служба выполняет запрос. Замок снимает само ядро ОС: упавший процесс занятым не остаётся."""
    try:
        fd = os.open(_file(name, ".lock"), os.O_RDWR)
    except OSError:
        return False
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return False
    except BlockingIOError:
        return True
    finally:
        os.close(fd)


def busy_since(name, pid):
    """С какого времени перезапуск этого процесса ждёт простоя; первый вызов записывает «сейчас». Сбой записи — OSError."""
    wait = P.read_json(_file(name, ".busy"))
    since = wait.get("since") if isinstance(wait, dict) and wait.get("pid") == pid else None
    if not isinstance(since, (int, float)):
        since = P.now()
        P.write_json(_file(name, ".busy"), {"pid": pid, "since": since})
    return since


def may_wait(name, pid):
    """Перезапуск ещё можно отложить. Ожидание не измерить (файл не записать, часы ушли назад) — нельзя: оно не кончилось бы."""
    try:
        since = busy_since(name, pid)  # раньше P.now(): при первом вызове записанное «сейчас» иначе позже часов
        return 0 <= P.now() - since < BUSY_MAX
    except OSError as e:
        print(f"pantheon: служба {name}: начало ожидания не записать ({e}) — конца поиска не ждём", file=sys.stderr)
        return False


def svc_code_stale(name, pid):
    """Живую службу (pid из svc_running) пора перезапустить: её код в current другой и она не занята запросом.
    Процесса нет, записи этого процесса нет или файлы не прочесть — False: служба не трогается."""
    rec = P.read_json(_file(name, ".json")) if pid and pid > 0 else None
    files = rec.get("files") if isinstance(rec, dict) and rec.get("pid") == pid else None
    if not isinstance(files, dict) or not os.path.isdir(P.CURRENT):
        return False
    try:
        if digests(os.path.realpath(P.CURRENT), files) == files:
            with contextlib.suppress(OSError):
                os.remove(_file(name, ".busy"))  # код прежний: ждать нечего, следующая смена считает время заново
            return False
    except OSError as e:
        print(f"pantheon: служба {name}: код в current не прочесть ({e}) — не перезапущена", file=sys.stderr)
        return False
    if busy(name) and may_wait(name, pid):
        return False
    print(f"pantheon: служба {name}: код сменился выпуском — перезапуск", file=sys.stderr)
    return True
