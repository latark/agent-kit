#!/usr/bin/env python3
"""Служба launchd после выпуска: код сменился — один перезапуск, не сменился — ни одного (metis-1725).

Запуск: python3 -I plugins/pantheon/tests/test_svc_code.py  (код выхода 0 — все прошли).
Настоящие launchctl, ~/.claude и ~/Library/LaunchAgents не трогаются: HOME временный, launchd — модель (Mac), current —
ссылка на временные «выпуски». Сверка идёт через настоящую _services_sync, запись кода — настоящая команда `qmd serve`
в подпроцессе, где подменены только сокет и прокси. Мутанты — внутри теста: svccode.py с подменённой строкой.
"""
import atexit
import contextlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _py311 import PY311

ROOT = os.path.realpath(tempfile.mkdtemp(prefix="svc-code-"))
atexit.register(shutil.rmtree, ROOT, True)
HOME = os.path.join(ROOT, "home")
PAN = os.path.join(HOME, "ai", "pantheon")
STATE = os.path.join(ROOT, "state")
AGENTS = os.path.join(HOME, "Library", "LaunchAgents")
for d in (PAN, STATE, AGENTS):
    os.makedirs(d)
os.environ.update(HOME=HOME, PANTHEON_HOME=PAN, PANTHEON_STATE=STATE, PANTHEON_HOST="mac-a", PANTHEON_NO_NOTIFY="1")
for k in ("PANTHEON_DRYRUN", "PANTHEON_NOW", "PANTHEON_SVC_CODE"):
    os.environ.pop(k, None)

LIB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lib")
SRC = open(os.path.join(LIB, "svccode.py"), encoding="utf-8").read()
spec = importlib.util.spec_from_file_location("pantheon_svc_code", os.path.join(LIB, "pantheon.py"))
M = importlib.util.module_from_spec(spec)
spec.loader.exec_module(M)
LIVE = M.svc_code_stale.__globals__  # имена загруженного svccode.py
M.svc_start.__globals__["port_free"] = lambda port: None  # порт здесь не проверяется — это test_svc_port.py
M.CURRENT = os.path.join(ROOT, "current")
QMD = {"name": "qmd", "command": "pantheon qmd serve", "socket": 8181}
LAZY = {**QMD, "idle_min": 20}
PLIST = os.path.join(AGENTS, "pantheon.svc.qmd.plist")
RECORD = os.path.join(STATE, "svc-code", "qmd.json")
WAIT = os.path.join(STATE, "svc-code", "qmd.busy")  # начало ожидания простоя: пишет сверка
CODE = ["lib/ondemand.py", "lib/qmd.py"]
T0 = 1_792_000_000
SWAP = ["bootout", "bootstrap"]
OK, FAIL = [], []


def check(name, cond, detail=""):
    (OK if cond else FAIL).append(name)
    if not cond:
        print(f"НЕ ПРОШЁЛ: {name} {detail}")


def release(core="1", qmd="1", ondemand="1"):
    """Новый выпуск: своя папка версии, current — ссылка на неё. None — файла в выпуске нет."""
    tree = tempfile.mkdtemp(prefix="v-", dir=ROOT)
    os.makedirs(os.path.join(tree, "lib"))
    for name, text in (("pantheon.py", core), ("qmd.py", qmd), ("ondemand.py", ondemand)):
        if text is not None:
            with open(os.path.join(tree, "lib", name), "w") as fh:
                fh.write(text)
    with contextlib.suppress(FileNotFoundError):
        os.remove(M.CURRENT)
    os.symlink(tree, M.CURRENT)


class Mac:
    """launchd с одной службой: bootstrap поднимает новый процесс, и он пишет свой код, как настоящая служба."""

    def __init__(self, svc=QMD, mark=True):
        self.svc, self.mark, self.pid, self.next, self.calls = svc, mark, None, 100, []
        shutil.rmtree(os.path.join(STATE, "svc-code"), ignore_errors=True)
        with contextlib.suppress(FileNotFoundError):
            os.remove(PLIST)
        release()
        self.sync()
        self.calls = []

    def launchctl(self, verb, target, name):
        self.calls.append(verb)
        if verb == "bootout":
            self.pid = None
        else:
            self.next += 1
            self.pid = self.next
            if self.mark:
                self.record()
        return True, ""

    def record(self):
        tree = os.path.realpath(M.CURRENT)
        M.write_json(RECORD, {"pid": self.pid, "files": LIVE["digests"](tree, CODE)})

    def sync(self, state=None):
        """Один проход сверки → вызовы launchctl за него. state — ответ svc_running вместо pid модели."""
        before = len(self.calls)
        M._launchctl = self.launchctl
        M.svc_running = lambda name: self.pid if state is None else state
        M.svc_last_exit = lambda name: 0
        with contextlib.redirect_stderr(io.StringIO()):
            M._services_sync({"service": [self.svc]}, "qmd")
        return self.calls[before:]


def s_once():
    """Код службы сменился выпуском: один перезапуск, дальше — ни одного; следующая смена — снова один."""
    mac, good = Mac(), True
    for text in ("2", "3"):
        release(qmd=text)
        good = good and [mac.sync() for _ in range(3)] == [SWAP, [], []]
    release(qmd="3", ondemand="2")
    return good and [mac.sync() for _ in range(2)] == [SWAP, []]


def s_same():
    """Выпуск без правки кода службы (новая папка, другое ядро): ни одного перезапуска."""
    mac = Mac()
    out = [mac.sync()]
    release(core="2")
    return [*out, mac.sync(), mac.sync()] == [[], [], []]


def s_removed():
    """Файл службы в выпуске удалён: один перезапуск."""
    mac = Mac()
    release(ondemand=None)
    return [mac.sync() for _ in range(2)] == [SWAP, []]


def s_lazy():
    """По требованию, процесса нет, код сменился: службу не трогают; идёт — один перезапуск."""
    mac = Mac(LAZY)
    M.write_json(RECORD, {"pid": 0, "files": LIVE["digests"](os.path.realpath(M.CURRENT), CODE)})
    release(qmd="2")
    good = mac.sync(state=0) == []
    release()
    mac.record()
    release(qmd="2")
    return good and [mac.sync() for _ in range(2)] == [SWAP, []]


def s_unknown():
    """launchctl не ответил: сверка пропущена, перезапуск — когда ответит."""
    mac = Mac()
    release(qmd="2")
    return mac.sync(state=M.SVC_UNKNOWN) == [] and mac.sync() == SWAP


def s_other():
    """Записи нет или она от прежнего процесса: не перезапускать, иначе — на каждом проходе."""
    mac = Mac(mark=False)
    release(qmd="2")
    good = mac.sync() == []
    mac.record()
    mac.pid += 1
    release(qmd="3")
    return good and mac.sync() == []


def s_no_current():
    """current пропала: службу не трогают — поднимать было бы нечего."""
    mac = Mac()
    os.remove(M.CURRENT)
    return mac.sync() == []


class Gate:
    def enter(self, ticket, gone):
        return "отказ" if gone else ""

    def leave(self, ticket):
        pass


@contextlib.contextmanager
def searching():
    """Служба с идущим поиском «а», код сменился выпуском, часы стоят на T0 → (модель launchd, очередь, часы)."""
    def clock(sec):
        os.environ["PANTHEON_NOW"] = str(T0 + sec)
    mac = Mac()
    os.environ["PANTHEON_SVC_CODE"] = "qmd"
    clock(0)
    gate = M.svc_busy_gate(Gate())
    try:
        assert gate.enter("а", None) == ""
        release(qmd="2")
        yield mac, gate, clock
    finally:
        gate.leave("а")
        for k in ("PANTHEON_SVC_CODE", "PANTHEON_NOW"):
            os.environ.pop(k, None)


def s_busy():
    """Идёт поиск: перезапуск ждёт его конца; поиски без перерыва — не дольше BUSY_MAX."""
    good = True
    for finish in (True, False):
        with searching() as (mac, gate, clock):
            good = good and gate.enter("б", True) == "отказ"
            gate.leave("б")
            good = good and mac.sync() == []
            clock(LIVE["BUSY_MAX"] - 1)
            good = good and mac.sync() == []
            if finish:
                gate.leave("а")
            else:
                clock(LIVE["BUSY_MAX"])
            good = good and [mac.sync(), mac.sync()] == [SWAP, []]
    return good


def s_real_clock():
    """Настоящие часы, идёт поиск: первый же проход перезапуск откладывает."""
    with searching() as (mac, _gate, _clock):
        del os.environ["PANTHEON_NOW"]
        return [mac.sync(), mac.sync()] == [[], []]


def s_back():
    """Пока ждали конца поиска, код вернулся к прежнему: следующая смена кода ждёт свои BUSY_MAX с начала."""
    with searching() as (mac, _gate, clock):
        good = mac.sync() == []
        release()
        good = good and mac.sync() == []
        clock(LIVE["BUSY_MAX"])
        release(qmd="2")
        good = good and mac.sync() == []
        clock(2 * LIVE["BUSY_MAX"])
        return good and mac.sync() == SWAP


def s_race():
    """Служба перезапустилась сама, пока сверка решала, ждать ли: запись нового процесса цела, следующий выпуск он получит."""
    with searching() as (mac, gate, _clock):
        names = M.svc_code_stale.__globals__
        real = names["busy"]

        def restarted(name):
            mac.next += 1
            mac.pid = mac.next
            mac.record()
            return True
        names["busy"] = restarted
        try:
            good = mac.sync() == []
        finally:
            names["busy"] = real
        good = good and M.read_json(RECORD).get("pid") == mac.pid and mac.sync() == []
        gate.leave("а")
        release(qmd="3")
        return good and [mac.sync(), mac.sync()] == [SWAP, []]


def s_wait_other():
    """Начало ожидания осталось от прежнего процесса или файл испорчен: новый ждёт свои BUSY_MAX, а не остаток."""
    good = True
    for text in (json.dumps({"pid": 7, "since": T0 - LIVE["BUSY_MAX"]}), "{", "[]", '{"pid": 101, "since": "x"}'):
        with searching() as (mac, _gate, clock):
            with open(WAIT, "w") as fh:
                fh.write(text)
            good = good and mac.pid == 101 and mac.sync() == []
            clock(LIVE["BUSY_MAX"])
            good = good and mac.sync() == SWAP
    return good


def s_wait_lost():
    """Ожидание не измерить — файл не записать или часы ушли назад: перезапуск сразу, а не бессрочная отсрочка."""
    with searching() as (mac, _gate, _clock):
        os.makedirs(WAIT)  # на месте файла папка: os.replace в неё — отказ
        good = [mac.sync(), mac.sync()] == [SWAP, []]
    with searching() as (mac, _gate, clock):
        good = good and mac.sync() == []
        clock(-LIVE["BUSY_MAX"])
        return good and [mac.sync(), mac.sync()] == [SWAP, []]


def s_broken():
    """Запись кода битая или не того вида: службу не трогают."""
    good = True
    for text in ("{", "[]", '{"pid": 101}', '{"pid": 101, "files": []}'):
        mac = Mac()
        with open(RECORD, "w") as fh:
            fh.write(text)
        release(qmd="2")
        good = good and mac.pid == 101 and mac.sync() == []
    return good


def s_rollout():
    """Первый проход с этой правкой: служба прежнего выпуска записи не писала — один перезапуск (plist другой)."""
    mac = Mac()
    os.remove(RECORD)
    with open(PLIST) as fh:
        text = fh.read()
    new = "<key>PANTHEON_SVC_CODE</key><string>qmd</string>"
    with open(PLIST, "w") as fh:
        fh.write(text.replace(new, ""))
    return new in text and [mac.sync() for _ in range(3)] == [SWAP, [], []]


SCENES = [s_once, s_same, s_removed, s_lazy, s_unknown, s_other, s_no_current, s_busy, s_real_clock, s_back, s_race,
          s_wait_other, s_wait_lost, s_broken, s_rollout]
MUTANTS = [
    ("if pid and pid > 0 else None", "", s_lazy),
    ('and rec.get("pid") == pid else', "else", s_other),
    ("or not os.path.isdir(P.CURRENT)", "", s_no_current),
    ("== files:", "!= files:", s_same),
    ("            out[f] = None\n", "            pass\n            raise\n", s_removed),
    ("    if busy(name) and", "    if False and", s_busy),
    ("    if busy(name) and may_wait(name, pid):", "    if busy(name):", s_busy),
    ("    return since\n", "    return P.now()\n", s_busy),
    ('os.remove(_file(name, ".busy"))', "pass", s_back),
    ('P.write_json(_file(name, ".busy"), {"pid": pid, "since": since})',
     'P.write_json(_file(name, ".json"), {**P.read_json(_file(name, ".json")), "pid": pid, "since": since})', s_race),
    ('and wait.get("pid") == pid else', "else", s_wait_other),
    ("if not isinstance(since, (int, float)):", "if since is None:", s_wait_other),
    ("return 0 <= P.now() - since", "return P.now() - since", s_wait_lost),
    (SRC[SRC.index("        since = busy_since("):SRC.index("    except OSError as e:\n        print(f\"pantheon: служба {name}: начало")],
     "        return 0 <= P.now() - busy_since(name, pid) < BUSY_MAX\n", s_real_clock),
    ("    except OSError as e:\n        print(f\"pantheon: служба {name}: начало",
     "    except ZeroDivisionError as e:\n        print(f\"pantheon: служба {name}: начало", s_wait_lost),
    ("if not isinstance(files, dict) or", "if", s_broken),
    ("    return True\n", "    return False\n", s_once),
]


def alive(ns, scene):
    old = M.svc_code_stale
    M.svc_code_stale = ns["svc_code_stale"]
    try:
        return scene()
    except Exception:
        return False
    finally:
        M.svc_code_stale = old


def test_mutants():
    stay = {"svc_code_stale": lambda name, pid: False}
    check("откат metis-1725 (код не сверяется) роняет s_once", not alive(stay, s_once))
    check("перезапуск на каждом проходе роняет s_same", not alive({"svc_code_stale": lambda name, pid: True}, s_same))
    for old, new, scene in MUTANTS:
        ns = {"P": LIVE["P"], "__name__": "svccode_mutant"}
        n = SRC.count(old)
        # «return True» есть и в busy() — с другим отступом; берётся последнее вхождение, оно в svc_code_stale
        head, _, tail = SRC.rpartition(old)
        exec(compile(head + new + tail, "svccode.py", "exec"), ns)
        check(f"мутант «{old.strip()[:50]}» → «{new.strip()[:30]}» убит сценарием {scene.__name__}",
              n and not alive(ns, scene), n)


# Настоящая `pantheon qmd serve`: подменены только сокет launchd и прокси — порт здесь слушать не нужно.
SERVE = r'''
import json, os, sys
sys.path.insert(0, sys.argv[1])
import pantheon as P
real_qmd = P.qmd_mod


class Sock:
    def getsockname(self):
        return ("127.0.0.1", 8181)


def qmd_mod():
    m = real_qmd()
    real_od = m.ondemand_mod

    def ondemand_mod():
        od = real_od()
        busy = P.svc_busy_gate.__globals__["busy"]

        class Proxy:
            def __init__(self, listeners, start, idle, gate=None, **kw):
                self.gate = gate

            def run(self):
                seen = [busy("qmd")]
                why = self.gate.enter("поиск", lambda: False)
                seen.append(busy("qmd"))
                self.gate.leave("поиск")
                seen.append(busy("qmd"))
                print(json.dumps({"pid": os.getpid(), "busy": seen, "why": why}))
                return 0
        od.listen_sockets, od.Proxy = lambda: [Sock()], Proxy
        return od
    m.ondemand_mod = ondemand_mod
    return m


P.qmd_mod = qmd_mod
sys.exit(P.main(["qmd", "serve"]))
'''


def serve(extra, state):
    fake = os.path.join(ROOT, "fakeqmd")
    with open(fake, "w") as fh:
        fh.write("#!/bin/sh\nexit 0\n")
    os.chmod(fake, 0o755)
    with open(os.path.join(PAN, "qmd.toml"), "w") as fh:
        fh.write("port = 8181\n")
    env = {**os.environ, "PANTHEON_STATE": state, "PANTHEON_QMD_BIN": fake, "PANTHEON_SVC_SOCKET": "Listeners",
           "PANTHEON_QMD_CONFIG_DIR": os.path.join(ROOT, "qmd-config"), **extra}
    r = subprocess.run([PY311, "-I", "-c", SERVE, LIB], env=env, cwd=ROOT, capture_output=True, text=True, timeout=120)
    try:
        return r, json.loads(r.stdout.splitlines()[-1])
    except (IndexError, ValueError):
        return r, {}


def test_mark():
    state = os.path.join(ROOT, "state-serve")
    os.makedirs(state)
    r, out = serve({"PANTHEON_SVC_CODE": "qmd"}, state)
    rec = M.read_json(os.path.join(state, "svc-code", "qmd.json"))
    files = rec.get("files") or {}
    check("qmd serve: записан свой pid", r.returncode == 0 and out and rec.get("pid") == out["pid"],
          f"{r.returncode} {rec} {r.stderr[-600:]}")
    check("qmd serve: код службы — то, что она загрузила сверх ядра: qmd.py и ondemand.py, а не pantheon.py и jobs.py",
          set(CODE) <= set(files) and not {"lib/pantheon.py", "lib/jobs.py", "lib/svccode.py"} & set(files),
          str(sorted(files)))
    check("qmd serve: sha256 записан у каждого файла и совпадает с деревом",
          files and all(files.values()) and files == LIVE["digests"](os.path.dirname(LIB), files), str(files))
    check("qmd serve: замок занят только на время поиска", out.get("busy") == [False, True, False]
          and out.get("why") == "", str(out))
    plain = os.path.join(ROOT, "state-plain")
    os.makedirs(plain)
    r, out = serve({}, plain)
    check("qmd serve не из plist: записи и замка нет", r.returncode == 0 and out.get("busy") == [False] * 3
          and not os.path.exists(os.path.join(plain, "svc-code")), f"{r.returncode} {out} {r.stderr[-600:]}")
    shut = os.path.join(ROOT, "state-shut")
    os.makedirs(shut)
    open(os.path.join(shut, "svc-code"), "w").close()  # на месте папки файл: записать код нельзя
    r, out = serve({"PANTHEON_SVC_CODE": "qmd"}, shut)
    check("запись кода не удалась: служба идёт, причина в журнале", r.returncode == 0 and out.get("why") == ""
          and "код не записан" in r.stderr and "сама не перезапустится" in r.stderr, f"{out} {r.stderr[-600:]}")


if __name__ == "__main__":
    for scene in SCENES:
        check(" ".join(scene.__doc__.split()), scene(), scene.__name__)
    test_mutants()
    test_mark()
    print(f"{len(OK)} из {len(OK) + len(FAIL)} прошли")
    sys.exit(1 if FAIL else 0)
