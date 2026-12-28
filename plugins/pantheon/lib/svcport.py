"""Подъём службы launchd с проверкой порта (metis-0268). Когда поднимать — _services_sync в lib/pantheon.py.

Порт сокета (ключ `socket`) при замене plist ещё держит прежняя служба: bootstrap проходит с кодом 0, а launchd порт не
слушает и молчит. Поэтому до bootstrap ждём, пока порт освободится, после — что он занят, то есть слушается.
Проба — bind, а не подключение: подключение к сокету launchd само запустило бы службу. bind не дал ответа (песочница
окна — EPERM) — «проверить нельзя», а не «занят»: служба поднимается, как без проверки. Тесты: test_svc_port.py.
Загруженную службу смотрит svc_check (metis-1695): сокет из plist держит сам launchd, пока служба загружена, — и у
прокси по требованию, погашенного простоем. Поэтому свободный порт — сбой у любой службы с сокетом.
"""
import errno
import os
import socket
import subprocess
import sys
import time

# P — модуль pantheon: его ставит загрузчик pantheon._attach до выполнения файла, «P = None» здесь затёр бы его.

__all__ = ["svc_check", "svc_start"]
FREE_WAIT = 15    # с: столько прежняя служба отдаёт порт после bootout; прокси (ondemand.py) — до 12 с после SIGTERM
LISTEN_WAIT = 2   # с: столько launchd ставит сокет после bootstrap
STEP = 0.2


def port_free(port):
    """True — порт 127.0.0.1:port свободен, False — занят, None — проверить нельзя (песочница, сухой прогон).
    SO_REUSEADDR: остывающие соединения (TIME_WAIT) прежней службы порт не занимают, слушающий сокет — занимает."""
    if os.environ.get("PANTHEON_DRYRUN") == "1":
        return None
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind(("127.0.0.1", port))
        return True
    except OSError as e:
        return False if e.errno == errno.EADDRINUSE else None


def _wait(port, free, limit):
    """Ждать до limit секунд, пока порт станет свободен (free) или занят. → True, False — не дождались, None — не узнать."""
    end = time.monotonic() + limit
    while True:
        state = port_free(port)
        if state is None or state == free:
            return None if state is None else True
        if time.monotonic() >= end:
            return False
        time.sleep(STEP)


def _fail(name, mark, why):
    """Причина — в вывод на каждом проходе, тревога — одна на причину. → False."""
    print(f"pantheon: служба {name}: {why}", file=sys.stderr)
    P.alert_once("svc-" + name, mark, f"служба {name}: {why}", "pantheon-tick", note=f"Служба {name} не запустилась")
    return False


def _port_fail(name, port, why):
    left = P.svc_running(name) is not None
    tail = (f"снять её не вышло — pantheon jobs pause {name}, затем resume" if left
            else "служба не поднята, повтор на следующем проходе")
    return _fail(name, f"port-{port}", f"порт 127.0.0.1:{port} {why}; {tail}; кто держит порт: "
                 f"lsof -nP -iTCP:{port} -sTCP:LISTEN")


def svc_check(name, port, state):
    """Загруженная служба (state — ответ svc_running; None — не загружена, её поднимет svc_start): порт сокета
    слушается или сокета нет — отметка тревоги снята, иначе — тревога. Проверить порт нельзя — отметка как была."""
    if state is None:
        return
    heard = port is None or _wait(port, False, LISTEN_WAIT)
    if heard:
        P.clear_once("svc-" + name)
    elif heard is False:
        _fail(name, f"port-{port}", f"загружена, но порт 127.0.0.1:{port} не слушается; поднять заново — "
              f"pantheon jobs pause {name}, затем resume")


def svc_start(name, plist, port):
    """bootstrap службы; port — порт её сокета или None (служба без Sockets: порт не проверяется). → True — поднята.
    Порт не слушается — bootout и один повтор; не вышло и тогда — служба остаётся снятой, поэтому следующий проход
    поднимает её заново, а не считает загруженную без порта исправной."""
    gui = f"gui/{os.getuid()}"
    for _ in range(2):
        if port is not None and _wait(port, True, FREE_WAIT) is False:
            return _port_fail(name, port, f"занят дольше {FREE_WAIT} с")
        ok, err = P._launchctl("bootstrap", [gui, plist], name)
        if not ok and P.svc_running(name) is None:
            return _fail(name, err[:80], f"launchd не принял ({err[:160]})")
        if port is None or _wait(port, False, LISTEN_WAIT) is not False:
            P.clear_once("svc-" + name)
            return True
        try:
            P._launchctl("bootout", [f"{gui}/{P.SVC_PREFIX}{name}"], name)
        except (OSError, subprocess.SubprocessError) as e:  # причину про порт это не отменяет
            print(f"pantheon: служба {name}: bootout — {type(e).__name__}", file=sys.stderr)
    return _port_fail(name, port, "не слушается и после повтора: launchd поднял службу без сокета")
