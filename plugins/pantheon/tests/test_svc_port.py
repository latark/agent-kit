#!/usr/bin/env python3
"""Замена службы launchd с сокетом: порт дождались, проверили, что он слушается, иначе — причина (metis-0268).

Запуск: python3 -I plugins/pantheon/tests/test_svc_port.py  (код выхода 0 — все прошли).
Настоящие launchctl, ~/.claude и ~/Library/LaunchAgents не трогаются: HOME временный, launchd и порт — модель (Mac) с
мнимыми часами. Модель повторяет сбой 18.10: bootstrap при занятом порте — код 0, служба загружена, порт не слушается.
Сверка идёт через настоящую _services_sync. Мутанты — внутри теста: svcport.py с подменённой строкой.
"""
import atexit
import contextlib
import importlib.util
import io
import os
import shutil
import socket
import sys
import tempfile
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _py311  # noqa: F401 — признак теста PANTHEON_TEST и проверка версии

ROOT = tempfile.mkdtemp(prefix="svc-port-")
atexit.register(shutil.rmtree, ROOT, True)
HOME = os.path.join(ROOT, "home")
PAN = os.path.join(HOME, "ai", "pantheon")
STATE = os.path.join(ROOT, "state")
AGENTS = os.path.join(HOME, "Library", "LaunchAgents")
for d in (PAN, STATE, AGENTS):
    os.makedirs(d)
os.environ.update(HOME=HOME, PANTHEON_HOME=PAN, PANTHEON_STATE=STATE, PANTHEON_HOST="mac-a", PANTHEON_NO_NOTIFY="1")
os.environ.pop("PANTHEON_DRYRUN", None)

LIB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lib")
SRC = open(os.path.join(LIB, "svcport.py"), encoding="utf-8").read()
spec = importlib.util.spec_from_file_location("pantheon_svc_port", os.path.join(LIB, "pantheon.py"))
M = importlib.util.module_from_spec(spec)
spec.loader.exec_module(M)
LIVE = M.svc_start.__globals__  # имена загруженного svcport.py
REAL_FREE = LIVE["port_free"]
PORT = 8181
QMD = {"name": "qmd", "command": "pantheon qmd serve", "socket": PORT}
PLAIN = {"name": "keep", "command": "pantheon qmd serve"}
OK, FAIL = [], []


def check(name, cond, detail=""):
    (OK if cond else FAIL).append(name)
    if not cond:
        print(f"НЕ ПРОШЁЛ: {name} {detail}")


class Mac:
    """launchd, порт и часы. busy — сколько секунд после bootout порт ещё держит прежний процесс; silent — сколько
    bootstrap подряд launchd поднимет без сокета при свободном порте; blind — пробу порта песочница не пускает."""

    def __init__(self, busy=0.0, silent=0, blind=False, refuse=False, stuck=False):
        self.t, self.busy, self.silent, self.blind = 0.0, busy, silent, blind
        self.refuse, self.stuck = refuse, stuck
        self.loaded, self.listening, self.until, self.calls, self.probes = True, True, 0.0, [], 0

    def launchctl(self, verb, target, name):
        self.calls.append(verb)
        if verb == "bootout":
            if self.stuck and self.calls.count("bootout") > 1:
                raise OSError("launchctl не ответил")
            self.loaded, self.until = False, self.t + (self.busy if self.listening else 0)
            self.listening = False
        elif verb == "bootstrap":
            if self.refuse:
                return False, "Bootstrap failed: 5"
            self.loaded = True
            self.listening = self.t >= self.until and self.silent <= 0
            self.silent -= 1
        return True, ""

    def free(self, port):
        self.probes += 1
        return None if self.blind else not self.listening and self.t >= self.until

    def monotonic(self):
        return self.t

    def sleep(self, s):
        self.t += s


def sync(mac, svc=QMD, ns=LIVE, fresh=True, pid=4242):
    """Один проход сверки. fresh — plist прежний, другой: служба заменяется. → (вывод, строки тревог)."""
    if fresh:
        shutil.rmtree(os.path.join(STATE, "once"), ignore_errors=True)
        with contextlib.suppress(FileNotFoundError):
            os.remove(os.path.join(PAN, "alerts.md"))
        with open(os.path.join(AGENTS, f"pantheon.svc.{svc['name']}.plist"), "w") as fh:
            fh.write("<plist/>")
    M._launchctl = mac.launchctl
    M.svc_running = lambda name: pid if mac.loaded else None
    M.svc_last_exit = lambda name: 0
    M.svc_start, M.svc_check = ns["svc_start"], ns.get("svc_check", LIVE["svc_check"])
    for names in (ns, LIVE):  # svc_check берётся из LIVE, когда подменён только svc_start
        names["port_free"], names["time"] = mac.free, mac
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        M._services_sync({"service": [svc]}, svc["name"])
    with contextlib.suppress(FileNotFoundError):
        return err.getvalue(), open(os.path.join(PAN, "alerts.md"), encoding="utf-8").read().count(" · служба ")
    return err.getvalue(), 0


def s_wait(ns):
    """Порт занят 3 с после bootout: дождались, служба слушает, тревоги нет."""
    mac = Mac(busy=3)
    out, alerts = sync(mac, ns=ns)
    return mac.listening and mac.calls == ["bootout", "bootstrap"] and 3 <= mac.t < 4 and not out and not alerts


def s_proxy(ns):
    """Порт занят 12 с — столько прокси qmd закрывает его после SIGTERM: дождались, тревоги нет."""
    mac = Mac(busy=12)
    out, alerts = sync(mac, ns=ns)
    return mac.listening and mac.calls == ["bootout", "bootstrap"] and not out and not alerts


def s_busy(ns):
    """Порт занят и через 15 с: bootstrap не зовётся, причина в выводе на каждом проходе, тревога одна; освободился —
    следующий проход поднимает."""
    mac = Mac(busy=1000)
    out, alerts = sync(mac, ns=ns)
    good = (mac.calls == ["bootout"] and 15 <= mac.t < 16 and f"порт 127.0.0.1:{PORT} занят дольше 15 с" in out
            and "повтор на следующем проходе" in out and alerts == 1)
    out, alerts = sync(mac, ns=ns, fresh=False)
    good = good and "занят дольше 15 с" in out and alerts == 1 and "bootstrap" not in mac.calls
    mac.t = 2000
    out, alerts = sync(mac, ns=ns, fresh=False)
    return good and mac.listening and not out and alerts == 1 and not os.path.exists(M.once_path("svc-qmd"))


def s_retry(ns):
    """launchd поднял службу без сокета один раз: bootout и повтор — слушает, тревоги нет."""
    mac = Mac(silent=1)
    out, alerts = sync(mac, ns=ns)
    return mac.listening and mac.calls == ["bootout", "bootstrap"] * 2 and not out and not alerts


def s_silent(ns):
    """Без сокета и после повтора: повтор один, служба снята (следующий проход её поднимет), причина и тревога."""
    mac = Mac(silent=2)
    out, alerts = sync(mac, ns=ns)
    good = (mac.calls == ["bootout", "bootstrap"] * 2 + ["bootout"] and not mac.loaded and alerts == 1
            and "не слушается и после повтора" in out and "повтор на следующем проходе" in out)
    sync(mac, ns=ns, fresh=False)
    return good and mac.listening


def s_stuck(ns):
    """bootout перед повтором упал: проход не падает, вывод не обещает повтора, а говорит, что служба не снята."""
    out, alerts = sync(Mac(silent=9, stuck=True), ns=ns)
    return "снять её не вышло" in out and "следующем проходе" not in out and alerts == 1


def s_blind(ns):
    """Проверить порт нельзя (песочница): как прежде — bootout, bootstrap, без ожидания и тревоги."""
    mac = Mac(busy=5, blind=True)
    out, alerts = sync(mac, ns=ns)
    return mac.calls == ["bootout", "bootstrap"] and mac.t == 0 and not out and not alerts


def s_ok(ns):
    """Порт свободен сразу: один bootstrap без ожидания."""
    mac = Mac()
    out, alerts = sync(mac, ns=ns)
    return mac.listening and mac.calls == ["bootout", "bootstrap"] and mac.t == 0 and not out and not alerts


def s_plain(ns):
    """Служба без Sockets: порт не пробуют, ничего не ждут."""
    mac = Mac(busy=5)
    out, alerts = sync(mac, PLAIN, ns)
    return mac.calls == ["bootout", "bootstrap"] and mac.probes == 0 and mac.t == 0 and not out and not alerts


def s_refuse(ns):
    """launchd отказал: прежняя тревога «не принял», без повтора."""
    mac = Mac(refuse=True)
    out, alerts = sync(mac, PLAIN, ns)
    return mac.calls == ["bootout", "bootstrap"] and "launchd не принял (Bootstrap failed: 5)" in out and alerts == 1


def s_deaf(ns):
    """Загружена, порт не слушается: тревога одна, причина в выводе на каждом проходе, служба не трогается."""
    mac = Mac()
    sync(mac, ns=ns)
    mac.listening, mac.calls = False, []
    out, alerts = sync(mac, ns=ns, fresh=False)
    good = f"загружена, но порт 127.0.0.1:{PORT} не слушается" in out and alerts == 1
    out, alerts = sync(mac, ns=ns, fresh=False)
    return good and "не слушается" in out and alerts == 1 and not mac.calls


def s_healed(ns):
    """Службу подняли мимо svc_start (вход в систему): отметка снята — и с сокетом, и без; такой же сбой позже — снова
    тревога; исправную проход не ждёт. Порт проверить нельзя — отметка остаётся."""
    good = True
    for svc in (QMD, PLAIN):
        mac = Mac()
        sync(mac, svc, ns)
        mark = "svc-" + svc["name"]
        M.alert_once(mark, f"port-{PORT}", "служба x: прежний сбой")
        mac.blind = True
        out, _ = sync(mac, svc, ns, fresh=False)
        good = good and os.path.exists(M.once_path(mark)) == (svc is QMD) and not out
        mac.blind = False
        out, _ = sync(mac, svc, ns, fresh=False)
        good = good and not os.path.exists(M.once_path(mark)) and not out and mac.t == 0
    mac = Mac()
    sync(mac, ns=ns)
    M.alert_once("svc-qmd", f"port-{PORT}", "служба x: прежний сбой")
    sync(mac, ns=ns, fresh=False)
    mac.listening = False
    return good and sync(mac, ns=ns, fresh=False)[1] == 2


def s_idle(ns):
    """Служба по требованию погашена простоем: процесса нет, сокет держит launchd — ни тревоги, ни ожидания."""
    mac = Mac()
    svc = {**QMD, "idle_min": 20}
    sync(mac, svc, ns)
    mac.calls = []
    out, alerts = sync(mac, svc, ns, fresh=False, pid=0)
    return not out and not alerts and not mac.calls and mac.t == 0


SCENES = [s_wait, s_proxy, s_busy, s_retry, s_silent, s_stuck, s_blind, s_ok, s_plain, s_refuse, s_deaf, s_healed, s_idle]
MUTANTS = [
    ("_wait(port, True, FREE_WAIT) is False", "False", s_wait),
    ("FREE_WAIT = 15 ", "FREE_WAIT = 10 ", s_proxy),
    ("_wait(port, False, LISTEN_WAIT) is not False", "True", s_retry),
    ("range(2)", "range(1)", s_retry),
    ("range(2)", "range(3)", s_silent),
    ("if state is None or state == free:", "if state == free:", s_blind),
    ("if port is not None and _wait", "if _wait", s_plain),
    ("if port is None or _wait", "if _wait", s_plain),
    ("if not ok and P.svc_running(name) is None:", "if False:", s_refuse),
    ("left = P.svc_running(name) is not None", "left = False", s_stuck),
    ("except (OSError, subprocess.SubprocessError)", "except ZeroDivisionError", s_stuck),
    ('            P.clear_once("svc-" + name)', "            pass", s_busy),
    ('    if heard:\n        P.clear_once("svc-" + name)', "    if heard:\n        pass", s_healed),
    ("    if state is None:\n        return\n", "", s_ok),
    ("heard = port is None or _wait", "heard = _wait", s_healed),
    ("    if heard:", "    if heard is not False:", s_healed),
    ("elif heard is False:", "elif False:", s_deaf),
    ("elif heard is False:", "else:", s_healed),
    ("    print(f\"pantheon: служба {name}: {why}\", file=sys.stderr)\n", "", s_busy),
]


def old_start(name, plist, port):
    """Прежний код _services_sync (откат metis-0268): bootstrap сразу, порт не проверяется."""
    ok, _ = M._launchctl("bootstrap", [plist], name)
    if ok or M.svc_running(name) is not None:
        M.clear_once("svc-" + name)


def test_revert():
    for scene in (s_wait, s_busy, s_retry, s_silent):
        check(f"откат на прежний код роняет {scene.__name__}", not scene({"svc_start": old_start}))
    for scene in (s_ok, s_plain, s_blind):
        check(f"{scene.__name__}: поведение то же, что у прежнего кода", scene({"svc_start": old_start}))


def test_check_revert():
    """Откат metis-1695: загруженную службу _services_sync не смотрит."""
    for scene in (s_deaf, s_healed):
        ns = {**LIVE, "svc_check": lambda name, port, state: None}
        check(f"откат svc_check роняет {scene.__name__}", not scene(ns))


def test_mutants():
    for old, new, scene in MUTANTS:
        ns = {"P": LIVE["P"], "__name__": "svcport_mutant"}
        exec(compile(SRC.replace(old, new), "svcport.py", "exec"), ns)
        try:
            alive = scene(ns)
        except Exception:
            alive = False
        check(f"мутант «{old.strip()[:50]}» → «{new.strip()}» убит сценарием {scene.__name__}",
              SRC.count(old) == 1 and not alive, SRC.count(old))


def test_port_free():
    """Настоящая проба: занят — False без подключения к слушающему сокету, свободен — True, отказ в праве — None."""
    os.environ["PANTHEON_DRYRUN"] = "1"
    check("сухой прогон порт не пробует", REAL_FREE(PORT) is None)
    del os.environ["PANTHEON_DRYRUN"]
    with socket.socket() as s:
        try:
            s.bind(("127.0.0.1", 0))
        except PermissionError:
            check("песочница (bind → EPERM): «проверить нельзя», а не «занят»", REAL_FREE(PORT) is None)
            print("слушать порт нельзя (bind → EPERM, песочница) — проба на настоящем сокете пропущена")
            return
        s.listen()
        s.setblocking(False)
        port = s.getsockname()[1]
        check("порт слушают — занят", REAL_FREE(port) is False)
        try:
            s.accept()[0].close()
            touched = True
        except BlockingIOError:
            touched = False
        check("проба к порту не подключается (служба по требованию не запустится)", not touched)
    check("порт закрыт — свободен", REAL_FREE(port) is True)

    class Denied(socket.socket):
        def bind(self, addr):
            raise PermissionError(1, "Operation not permitted")
    real, socket.socket = socket.socket, Denied
    try:
        check("bind → EPERM: «проверить нельзя», а не «занят»", REAL_FREE(port) is None)
    finally:
        socket.socket = real


if __name__ == "__main__":
    test_port_free()
    for scene in SCENES:
        check(" ".join(scene.__doc__.split()), scene(LIVE), scene.__name__)
    test_revert()
    test_check_revert()
    test_mutants()
    print(f"{len(OK)} из {len(OK) + len(FAIL)} прошли")
    sys.exit(1 if FAIL else 0)
