#!/usr/bin/env python3
"""Тест служб по требованию (metis-0151): сокет у launchd, прокси lib/ondemand.py, qmd поднимается запросом.

Запуск: python3 -I plugins/pantheon/tests/test_svc_ondemand.py  (код выхода 0 — все прошли).
Живой launchd не трогается: слушающий сокет создаёт сам тест и передаёт прокси через PANTHEON_LISTEN_FDS — так же,
как launchd держит сокет и отдаёт его службе. qmd подменён маленьким HTTP-сервером (fake_qmd), тик — PANTHEON_DRYRUN.
Где слушать порт нельзя (песочница окна: bind → EPERM), сквозная часть через настоящие сокеты пропускается, а те же
свойства проверяет прокси в процессе теста: соединения — socketpair, qmd — настоящий подпроцесс (test_proxy_inproc).
"""
import collections
import contextlib
import http.client
import json
import os
import signal
import socket
import stat
import subprocess
import sys
import threading
import time
import urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _py311 import PY311  # CLI pantheon — только на Python 3.11+
import tempfile
import atexit as _atexit
import shutil as _shutil
_ROOT = tempfile.mkdtemp(prefix="ondemand-root-")
tempfile.tempdir = _ROOT
os.environ["TMPDIR"] = _ROOT
_atexit.register(_shutil.rmtree, _ROOT, True)

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LIB = os.path.join(HERE, "lib")
PAN = os.path.join(LIB, "pantheon.py")
RUN_PY = os.path.join(os.path.dirname(PAN), "run.py")  # загрузчик, как bin/pantheon: .pyc (metis-0544)
T0 = 1_792_000_000
OK, FAIL = [], []
IDLE = 2  # секунды простоя в тесте (в жизни — idle_min, 30 мин)

# Поддельный qmd: `--index index mcp --http --port N --host H`, пишет «pid порт» в FAKE_PIDS и отвечает на POST /mcp
# JSON-ом с заголовком Host запроса — видно, что ответ пришёл от него и что Host клиента дошёл как есть.
FAKE = r'''
import json, os, socketserver, sys
from http.server import BaseHTTPRequestHandler, HTTPServer
argv = sys.argv[1:]
port = int(argv[argv.index("--port") + 1]); host = argv[argv.index("--host") + 1]
class H(BaseHTTPRequestHandler):
    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        body = json.dumps({"fake": "qmd", "pid": os.getpid(), "host": self.headers.get("Host"), "port": port}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def log_message(self, *a):
        pass
class S(HTTPServer):
    def server_bind(self):  # без socket.getfqdn: обратный DNS на раннере CI висит дольше таймаута теста (metis-0573)
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = host, self.server_address[1]
srv = S((host, port), H)
with open(os.environ["FAKE_PIDS"], "a") as fh:
    fh.write(f"{os.getpid()} {port}\n")
srv.serve_forever()
'''


def can_listen():
    try:
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
        return True
    except PermissionError:
        return False


def check(name, cond, detail=""):
    (OK if cond else FAIL).append(name)
    if not cond:
        print(f"НЕ ПРОШЁЛ: {name} {detail}")


def fake_qmd(tmp):
    p = os.path.join(tmp, "fakeqmd")
    with open(p, "w") as fh:
        fh.write(f"#!{sys.executable} -I\n{FAKE}")
    os.chmod(p, os.stat(p).st_mode | stat.S_IXUSR)
    return p


def listener():
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    s.listen(16)
    return s


def pids(path):
    if not os.path.exists(path):
        return []
    return [int(ln.split()[0]) for ln in open(path) if ln.strip()]


def alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def post(port, timeout=30):
    req = urllib.request.Request(f"http://127.0.0.1:{port}/mcp", data=b'{"jsonrpc":"2.0","id":1,"method":"x"}',
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, json.loads(r.read())


def wait_dead(pid, t=10):
    end = time.monotonic() + t
    while time.monotonic() < end:
        if not alive(pid):
            return True
        time.sleep(0.05)
    return False


# --- прокси напрямую (lib/ondemand.py на этом python) -------------------------------------------------------------------
PROXY = r'''
import os, subprocess, sys
sys.path.insert(0, sys.argv[1])
import ondemand
fake, idle = sys.argv[2], float(sys.argv[3])
start = lambda port: subprocess.Popen([fake, "--index", "index", "mcp", "--http", "--port", str(port),
                                       "--host", "127.0.0.1"], stdin=subprocess.DEVNULL)
sys.exit(ondemand.Proxy(ondemand.listen_sockets(), start, idle).run())
'''


def start_proxy(lst, fake, pidfile, log):
    env = {"PATH": os.environ["PATH"], "PANTHEON_LISTEN_FDS": str(lst.fileno()), "FAKE_PIDS": pidfile,
           "TMPDIR": _ROOT}
    return subprocess.Popen([sys.executable, "-I", "-c", PROXY, LIB, fake, str(IDLE)], env=env,
                            pass_fds=(lst.fileno(),), stdout=log, stderr=log)


def test_proxy():
    with tempfile.TemporaryDirectory() as tmp:
        fake, pidfile = fake_qmd(tmp), os.path.join(tmp, "pids")
        lst = listener()
        lport = lst.getsockname()[1]
        with open(os.path.join(tmp, "proxy.log"), "w") as log:
            proxy = start_proxy(lst, fake, pidfile, log)
            time.sleep(IDLE / 2)
            check("без запроса процесса qmd нет", proxy.poll() is None and pids(pidfile) == [], str(pids(pidfile)))
            try:
                code, body = post(lport)
            except OSError as e:
                code, body = None, str(e)
            ps = pids(pidfile)
            check("первый запрос поднимает qmd и получает его ответ",
                  code == 200 and isinstance(body, dict) and body.get("fake") == "qmd" and ps == [body.get("pid")]
                  and alive(ps[0]), f"{code} {body} {ps}")
            check("Host клиента доходит до qmd как есть (порт сокета, а не внутренний)",
                  isinstance(body, dict) and body.get("host") == f"127.0.0.1:{lport}" and body.get("port") != lport,
                  str(body))
            try:
                code2, body2 = post(lport)
            except OSError as e:
                code2, body2 = None, {"ошибка": str(e)}
            check("второй запрос — тот же qmd, без нового запуска", code2 == 200 and ps and body2.get("pid") == ps[0]
                  and pids(pidfile) == ps, f"{body2} {pids(pidfile)}")
            # молчащий поток (как subscriptions/listen у клиентов MCP) простою не мешает
            silent = socket.create_connection(("127.0.0.1", lport))
            silent.sendall(b"POST /mcp HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 100\r\n\r\n")
            try:
                rc = proxy.wait(IDLE * 5)
            except subprocess.TimeoutExpired:
                rc = None
            check("после простоя прокси выходит сам (код 0), хотя соединение открыто", rc == 0,
                  f"{rc} {open(log.name).read()}")
            check("после простоя qmd выходит", bool(ps) and wait_dead(ps[0]), str(ps))
            silent.settimeout(5)
            try:
                closed = silent.recv(10) == b""
            except OSError:
                closed = True
            silent.close()
            check("молчащее соединение закрыто при выходе", closed)
            # сокет остаётся у «launchd» (у теста): запрос ждёт в очереди, следующий запуск службы его обслужит
            res = {}

            def client():
                try:
                    res["r"] = post(lport)
                except OSError as e:
                    res["r"] = (None, str(e))
            t = threading.Thread(target=client)
            t.start()
            time.sleep(0.3)
            proxy = start_proxy(lst, fake, pidfile, log)
            t.join(30)
            r = res.get("r", (None, "нет ответа"))
            check("запрос, пришедший без прокси, обслужен следующим запуском", r[0] == 200 and len(pids(pidfile)) == 2,
                  f"{r} {pids(pidfile)}")
            proxy.send_signal(signal.SIGTERM)
            try:
                rc = proxy.wait(15)
            except subprocess.TimeoutExpired:
                proxy.kill()
                rc = None
            check("SIGTERM (bootout) гасит и прокси, и qmd", rc == 0 and wait_dead(pids(pidfile)[-1]),
                  f"{rc} {pids(pidfile)}")
        lst.close()


def test_backend_fails():
    """qmd не поднялся (сразу вышел) — соединение закрыто, прокси не висит и после простоя выходит."""
    with tempfile.TemporaryDirectory() as tmp:
        bad = os.path.join(tmp, "badqmd")
        with open(bad, "w") as fh:
            fh.write("#!/bin/sh\nexit 3\n")
        os.chmod(bad, 0o755)
        lst = listener()
        with open(os.path.join(tmp, "proxy.log"), "w") as log:
            proxy = start_proxy(lst, bad, os.path.join(tmp, "pids"), log)
            try:
                post(lst.getsockname()[1], timeout=10)
                got = "ответ"
            except OSError as e:
                got = type(e).__name__
            try:
                rc = proxy.wait(IDLE * 5)
            except subprocess.TimeoutExpired:
                proxy.kill()
                rc = None
        text = open(os.path.join(tmp, "proxy.log")).read()
        last = (text.strip().splitlines() or [""])[-1]
        check("qmd не поднялся — клиенту закрытое соединение, прокси вышел с кодом 1, причина — последней строкой",
              got != "ответ" and "ни разу не поднялся" in last and "кодом 3" in last and rc == 1, f"{got} {rc} {text}")
        lst.close()


# --- прокси в процессе теста, без слушающих сокетов (идёт и в песочнице) ---------------------------------------------
# qmd — настоящий подпроцесс: через 0,2 с («запуск») пишет «pid порт» и спит. Соединение с ним — socketpair, на другом
# конце которого отвечает HTTP-обработчик теста от имени этого pid; пока процесса нет или он умер — «отказано».
SLEEPER = r'''
import os, sys, time
argv = sys.argv[1:]
port = argv[argv.index("--port") + 1]
time.sleep(0.2)
with open(os.environ["FAKE_PIDS"], "a") as fh:
    fh.write(f"{os.getpid()} {port}\n")
while True:
    time.sleep(60)
'''


class FakeListener:
    """Слушающий сокет без bind: dial() кладёт соединение в очередь и будит select, accept() его отдаёт."""

    def __init__(self):
        self.r, self.w = socket.socketpair()
        self.pending = collections.deque()

    def fileno(self):
        return self.r.fileno()

    def setblocking(self, flag):
        self.r.setblocking(flag)

    def accept(self):
        self.r.recv(1)
        return self.pending.popleft(), None

    def dial(self):
        a, b = socket.socketpair()
        self.pending.append(b)
        self.w.send(b"x")
        return a

    def close(self):
        pass  # сокет «launchd» живёт дальше, как настоящий


def answer(sock, pid):
    """HTTP-ответ поддельного qmd на одном соединении: JSON с pid и заголовком Host."""
    buf = b""
    try:
        while b"\r\n\r\n" not in buf:
            d = sock.recv(65536)
            if not d:
                return
            buf += d
        head, _, rest = buf.partition(b"\r\n\r\n")
        hdr = dict(ln.split(": ", 1) for ln in head.decode().split("\r\n")[1:] if ": " in ln)
        while len(rest) < int(hdr.get("Content-Length") or 0):
            d = sock.recv(65536)
            if not d:
                return
            rest += d
        body = json.dumps({"fake": "qmd", "pid": pid, "host": hdr.get("Host")}).encode()
        sock.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nConnection: close\r\n"
                     b"Content-Length: %d\r\n\r\n" % len(body) + body)
    except OSError:
        pass
    finally:
        sock.close()


def raw_post(lst, timeout=30):
    """POST /mcp через FakeListener → (код, JSON) или (None, причина)."""
    c = lst.dial()
    c.settimeout(timeout)
    data = b""
    try:
        c.sendall(b"POST /mcp HTTP/1.1\r\nHost: 127.0.0.1:8181\r\nContent-Length: 2\r\n\r\n{}")
        while True:
            d = c.recv(65536)
            if not d:
                break
            data += d
    except OSError as e:
        return None, str(e)
    finally:
        c.close()
    head, _, body = data.partition(b"\r\n\r\n")
    if not head.startswith(b"HTTP/1.1 200"):
        return None, data[:200]
    return 200, json.loads(body)


def test_proxy_inproc():
    sys.path.insert(0, LIB)
    import ondemand
    with tempfile.TemporaryDirectory() as tmp:
        pidfile = os.path.join(tmp, "pids")
        sleeper = os.path.join(tmp, "sleeper")
        with open(sleeper, "w") as fh:
            fh.write(f"#!{sys.executable} -I\n{SLEEPER}")
        os.chmod(sleeper, 0o755)
        env = dict(os.environ, FAKE_PIDS=pidfile)
        ports = iter(range(40001, 40100))
        log = open(os.path.join(tmp, "qmd.log"), "w")

        def start(port):
            return subprocess.Popen([sleeper, "--index", "index", "mcp", "--http", "--port", str(port), "--host",
                                     "127.0.0.1"], env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=log)

        def connect(port):
            live = []
            if os.path.exists(pidfile):
                live = [int(p) for p, q in (ln.split() for ln in open(pidfile) if ln.strip())
                        if int(q) == port and alive(int(p))]
            if not live:
                raise ConnectionRefusedError("qmd не слушает")
            a, b = socket.socketpair()
            threading.Thread(target=answer, args=(b, live[-1]), daemon=True).start()
            return a

        lst = FakeListener()
        res = {}

        def go(key):
            p = ondemand.Proxy([lst], start, IDLE, connect=connect, new_port=lambda: next(ports))
            res[key + "-proxy"] = p
            res[key] = p.run()
        t = threading.Thread(target=go, args=("a",), daemon=True)
        t.start()
        time.sleep(IDLE / 2)
        check("в процессе: без запроса процесса qmd нет", t.is_alive() and pids(pidfile) == [], str(pids(pidfile)))
        code, body = raw_post(lst)
        ps = pids(pidfile)
        check("в процессе: первый запрос поднимает qmd и получает его ответ",
              code == 200 and isinstance(body, dict) and ps == [body.get("pid")] and alive(ps[0]), f"{code} {body} {ps}")
        check("в процессе: Host клиента доходит как есть",
              isinstance(body, dict) and body.get("host") == "127.0.0.1:8181", str(body))
        code2, body2 = raw_post(lst)
        check("в процессе: второй запрос — тот же qmd", code2 == 200 and isinstance(body2, dict)
              and body2.get("pid") == ps[0] and pids(pidfile) == ps, f"{body2} {pids(pidfile)}")
        silent = lst.dial()
        silent.sendall(b"POST /mcp HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 100\r\n\r\n")
        t.join(IDLE * 5)
        check("в процессе: после простоя прокси выходит (код 0), хотя соединение открыто",
              not t.is_alive() and res.get("a") == 0, str(res))
        check("в процессе: после простоя qmd выходит", bool(ps) and wait_dead(ps[0]), str(ps))
        silent.settimeout(5)
        try:
            closed = silent.recv(10) == b""
        except OSError:
            closed = True
        silent.close()
        check("в процессе: молчащее соединение закрыто при выходе", closed)
        # запрос пришёл, когда прокси нет: ждёт в очереди сокета, следующий запуск его обслужит
        out = {}
        c = threading.Thread(target=lambda: out.setdefault("r", raw_post(lst)))
        c.start()
        time.sleep(0.3)
        t = threading.Thread(target=go, args=("b",), daemon=True)
        t.start()
        c.join(30)
        r = out.get("r", (None, "нет ответа"))
        check("в процессе: запрос без прокси обслужен следующим запуском", r[0] == 200 and len(pids(pidfile)) == 2,
              f"{r} {pids(pidfile)}")
        if "b-proxy" in res:
            res["b-proxy"].stop.set()  # как SIGTERM от bootout
        t.join(15)
        check("в процессе: остановка гасит и прокси, и qmd", not t.is_alive() and res.get("b") == 0
              and bool(pids(pidfile)) and wait_dead(pids(pidfile)[-1]), f"{res} {pids(pidfile)}")
        # keep-alive (ревью #57, п. 1): одно соединение, байты идут чаще простоя — простой считается по байтам
        # пересылки (touch в _pipe), а не только по новым соединениям: прокси не рвёт клиента посреди работы

        def echo(s):
            try:
                while True:
                    d = s.recv(65536)
                    if not d:
                        break
                    s.sendall(d)
            except OSError:
                pass
            finally:
                s.close()

        def connect_echo(port):
            live = [int(p) for p, q in (ln.split() for ln in open(pidfile) if ln.strip())
                    if int(q) == port and alive(int(p))] if os.path.exists(pidfile) else []
            if not live:
                raise ConnectionRefusedError("qmd не слушает")
            a, b = socket.socketpair()
            threading.Thread(target=echo, args=(b,), daemon=True).start()
            return a

        def go_echo():
            p = ondemand.Proxy([lst], start, IDLE, connect=connect_echo, new_port=lambda: next(ports))
            res["k-proxy"] = p
            res["k"] = p.run()
        before = len(pids(pidfile))
        t = threading.Thread(target=go_echo, daemon=True)
        t.start()
        k = lst.dial()
        k.settimeout(10)
        # metis-0365: мерило — сколько секунд соединение прожило без обрыва, а не сколько ответов уложилось в 3 простоя.
        # Счёт ответов краснел без поломки (8–10 из ≥11 в 10 логах автоустановки и 10 из 10 под QoS background):
        # запуск qmd первым обменом и опоздание sleep при слиянии таймеров в фоне съедают интервалы. Первый обмен
        # поднимает qmd — отсчёт с его ответа; пауза IDLE/8 — запас 7/8 простоя на опоздание; худшая пауза — в детали.
        served, why, worst = 0, "", 0.0
        try:
            k.sendall(b"ping")
            why = "" if k.recv(10) == b"ping" else "первый обмен без ответа"
        except OSError as e:
            why = f"первый обмен: {e}"
        t0 = last = time.monotonic()
        while not why and time.monotonic() - t0 < IDLE * 3:
            time.sleep(IDLE / 8)
            worst = max(worst, time.monotonic() - last)
            try:
                k.sendall(b"ping")
                if k.recv(10) != b"ping":
                    why = "соединение закрыто"
                    break
            except OSError as e:
                why = str(e)
                break
            served, last = served + 1, time.monotonic()
        held = last - t0
        check("в процессе: keep-alive — байты одного соединения держат прокси дольше простоя",
              not why and held >= IDLE * 3 - IDLE / 8 and t.is_alive() and len(pids(pidfile)) == before + 1,
              f"оборвалось: {why or 'нет'}; соединение жило {held:.2f} с из {IDLE * 3} (простой {IDLE}), ответов "
              f"{served}, худшая пауза {worst:.2f} с, прокси жив: {t.is_alive()}, {pids(pidfile)}")
        t.join(IDLE * 5)
        try:
            closed = k.recv(10) == b""
        except OSError:
            closed = True
        k.close()
        check("в процессе: keep-alive замолчал — после простоя прокси выходит и закрывает соединение",
              not t.is_alive() and res.get("k") == 0 and closed and wait_dead(pids(pidfile)[-1]), f"{res} {closed}")
        log.close()


def test_proxy_persistent():
    """metis-1452: idle 0 — qmd поднят сразу, по простою не гаснет, после сбоя поднимается сам, без запроса."""
    sys.path.insert(0, LIB)
    import ondemand
    with tempfile.TemporaryDirectory() as tmp:
        pidfile = os.path.join(tmp, "pids")
        sleeper = os.path.join(tmp, "sleeper")
        with open(sleeper, "w") as fh:
            fh.write(f"#!{sys.executable} -I\n{SLEEPER}")
        os.chmod(sleeper, 0o755)
        env = dict(os.environ, FAKE_PIDS=pidfile)
        ports = iter(range(41001, 41100))
        log = open(os.path.join(tmp, "qmd.log"), "w")

        def start(port):
            return subprocess.Popen([sleeper, "--port", str(port)], env=env, stdin=subprocess.DEVNULL, stdout=log,
                                    stderr=log)

        def connect(port):
            live = [int(p) for p, q in (ln.split() for ln in open(pidfile) if ln.strip())
                    if int(q) == port and alive(int(p))] if os.path.exists(pidfile) else []
            if not live:
                raise ConnectionRefusedError("qmd не слушает")
            a, b = socket.socketpair()
            threading.Thread(target=answer, args=(b, live[-1]), daemon=True).start()
            return a

        def live_pids():
            return [p for p in pids(pidfile) if alive(p)]

        def wait_for(cond, t=10):
            end = time.monotonic() + t
            while time.monotonic() < end:
                if cond():
                    return True
                time.sleep(0.05)
            return cond()

        lst = FakeListener()
        res = {}
        p = ondemand.Proxy([lst], start, 0, connect=connect, new_port=lambda: next(ports), restart_gap=0.5)

        def go():
            res["rc"] = p.run()
        t = threading.Thread(target=go, daemon=True)
        t.start()
        check("постоянный: qmd поднят сразу, без запроса", wait_for(lambda: len(live_pids()) == 1),
              str(pids(pidfile)))
        first = live_pids()
        time.sleep(IDLE * 2)
        check("постоянный: после простоя дольше IDLE прокси и тот же qmd живы",
              t.is_alive() and live_pids() == first and len(pids(pidfile)) == 1, f"{pids(pidfile)} {res}")
        code, body = raw_post(lst)
        check("постоянный: запрос обслуживает тёплый qmd", code == 200 and isinstance(body, dict)
              and [body.get("pid")] == first, f"{code} {body} {first}")
        os.kill(first[0], signal.SIGKILL)  # сбой qmd (#947: SIGSEGV после простоя)
        check("постоянный: qmd вышел сам — прокси поднимает новый без запроса",
              wait_for(lambda: len(pids(pidfile)) == 2 and len(live_pids()) == 1), str(pids(pidfile)))
        code, body = raw_post(lst)
        check("постоянный: после сбоя запрос обслуживает новый qmd", code == 200 and isinstance(body, dict)
              and body.get("pid") == pids(pidfile)[-1], f"{code} {body}")
        p.stop.set()
        t.join(15)
        check("постоянный: остановка гасит и прокси, и qmd", not t.is_alive() and res.get("rc") == 0
              and wait_dead(pids(pidfile)[-1]), f"{res} {pids(pidfile)}")
        log.close()


# --- очередь поиска (metis-1646) ---------------------------------------------------------------------------------------
HELLO_KINDS = ("initialize", "server/discover", "notifications/initialized", "tools/list", "resources/list")


class SlowQmd:
    """Поддельный медленный qmd: как node — один запрос за раз (loop); поиск держит всех, пока не дан hold."""

    def __init__(self):
        self.loop = threading.Lock()
        self.hold = threading.Event()
        self.searches = []  # тексты поисков, дошедших до qmd
        self.found = "нашёл"  # текст ответа на поиск
        self.ready = True  # False — порт ещё не слушает
        self.seen = []  # запросы подключения, дошедшие до qmd
        self.rev = 1  # что нового в ответах подключения: сменили — qmd отвечает иначе
        self.pid = 1
        self.returncode = None

    def poll(self):
        return None

    def terminate(self):
        pass

    def wait(self, timeout=None):
        return 0

    def connect(self, port):
        if not self.ready:
            raise ConnectionRefusedError("ещё не слушает")
        a, b = socket.socketpair()
        threading.Thread(target=self.serve, args=(b,), daemon=True).start()
        return a

    def serve(self, sock):
        try:
            with sock, sock.makefile("rb") as f:
                while True:
                    first = f.readline()
                    if not first:
                        return
                    hdr = {}
                    while (ln := f.readline()) not in (b"\r\n", b""):
                        k, _, v = ln.decode().partition(":")
                        hdr[k.lower()] = v.strip()
                    body = f.read(int(hdr.get("content-length") or 0))
                    with self.loop:
                        data = self.reply(first.split()[1], json.loads(body or b"null"))
                    if not isinstance(data, bytes):
                        data = json.dumps(data).encode()
                        data = b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n" % len(data) + data
                    sock.sendall(data)
                    if hdr.get("connection") == "close":
                        return
        except OSError:
            pass

    def reply(self, path, body):
        params = (body or {}).get("params") or {}
        if (body or {}).get("method") in HELLO_KINDS:
            return self.hello(body, params)
        if path == b"/query" or params.get("name") == "query":
            self.searches.append(body.get("id"))
            self.hold.wait(60)
            text = self.found
        else:
            text = "Total documents: 7" if params.get("name") == "status" else "прочее"
        return {"jsonrpc": "2.0", "id": (body or {}).get("id"), "result": {"content": [{"type": "text", "text": text}]}}

    def hello(self, body, params):
        """Как qmd 2.8.3: initialize — потоком SSE, уведомление — 202, остальное — JSON."""
        method, version = body["method"], params.get("protocolVersion")
        self.seen.append(method)
        if version == "ошибка":
            msg = {"jsonrpc": "2.0", "id": body["id"], "error": {"code": -32602, "message": "нет"}}
        else:
            msg = {"jsonrpc": "2.0", "id": body.get("id"),
                   "result": {"от": "qmd", "method": method, "protocolVersion": version, "rev": self.rev}}
            if version == "суррогат":
                msg["result"]["instructions"] = "\ud800"
        data, kind, extra = json.dumps(msg).encode(), b"application/json", b""
        if method == "notifications/initialized":
            return b"HTTP/1.1 202 Accepted\r\nContent-Length: 0\r\n\r\n"
        if method == "initialize":
            data, kind = b"event: message\ndata: " + data + b"\n\n", b"text/event-stream"
        if version == "сессия":
            extra = b"Mcp-Session-Id: s1\r\n"
        return (b"HTTP/1.1 200 OK\r\nContent-Type: %s\r\n%sContent-Length: %d\r\n\r\n" % (kind, extra, len(data))
                + data)


def http_req(tool, rid=1, path="/mcp", extra=""):
    body = json.dumps({"jsonrpc": "2.0", "id": rid, "method": "tools/call", "params": {"name": tool}}).encode()
    return (f"POST {path} HTTP/1.1\r\nHost: 127.0.0.1:8181\r\n{extra}Content-Length: {len(body)}\r\n\r\n"
            ).encode() + body


def read_reply(sock, timeout=20):
    """Один HTTP-ответ → (код, JSON, секунды); нет ответа — (None, причина, секунды)."""
    t0 = time.monotonic()
    sock.settimeout(timeout)
    try:
        r = http.client.HTTPResponse(sock)
        r.begin()
        return r.status, json.loads(r.read()), time.monotonic() - t0
    except (OSError, http.client.HTTPException) as e:
        return None, repr(e), time.monotonic() - t0


def text_of(body):
    return "\n".join(c["text"] for c in body["result"]["content"]) if isinstance(body, dict) else str(body)


class queue_proxy:
    """Прокси с медленным qmd на время теста; ask(запрос) → соединение с отправленным запросом."""

    def __init__(self, **kw):
        sys.path.insert(0, LIB)
        import ondemand
        self.od, self.qmd, self.lst = ondemand, SlowQmd(), FakeListener()
        if "gate" not in kw:
            kw["gate"] = ondemand.Gate(wait=60)
        self.proxy = ondemand.Proxy([self.lst], lambda port: self.qmd, 0, connect=self.qmd.connect,
                                    new_port=lambda: 1, **kw)
        self.thread = threading.Thread(target=self.proxy.run, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *_):
        self.qmd.hold.set()
        self.proxy.stop.set()
        self.thread.join(15)

    def ask(self, raw):
        c = self.lst.dial()
        c.sendall(raw)
        return c

    def until(self, cond, t=10):
        end = time.monotonic() + t
        while not cond() and time.monotonic() < end:
            time.sleep(0.02)
        return cond()


def test_queue_burst():
    """24 поиска при стоящем qmd: 20 отказов и status сразу; отпустили — четыре места получают ответ."""
    with queue_proxy() as q:
        code, body, _ = read_reply(q.ask(http_req("status")))
        check("очередь: status при свободном qmd — его собственный ответ", text_of(body) == "Total documents: 7",
              f"{code} {body}")
        out = {}

        def one(i):
            out[i] = read_reply(q.ask(http_req("query", i)), 60)
        ts = [threading.Thread(target=one, args=(i,), daemon=True) for i in range(24)]
        for t in ts:
            t.start()
        check("очередь: 20 из 24 получили ответ, пока qmd стоит", q.until(lambda: len(out) == 20), str(len(out)))
        early = dict(out)
        check("очередь: отказ быстрый, isError, со своим id и словами «очередь занята» и «не выполнялся»",
              early and all(c == 200 and b["id"] == i and b["result"]["isError"] is True and s < 5
                            and b["result"]["resultType"] == "complete" and "занята" in text_of(b)
                            and "НЕ выполнялся" in text_of(b) for i, (c, b, s) in early.items()), str(early)[:500])
        code, body, sec = read_reply(q.ask(http_req("status", "st")))
        check("очередь: status при занятой очереди — быстрее 5 с, прежние сведения и пометка прокси",
              code == 200 and sec < 5 and body["id"] == "st" and "Total documents: 7" in text_of(body)
              and "занят" in text_of(body) and not q.qmd.hold.is_set(), f"{code} {body} {sec}")
        code, body, _ = read_reply(q.ask(http_req("query", path="/query")))
        check("очередь: REST /query сверх предела — 503 с причиной", code == 503 and "занята" in body["error"],
              f"{code} {body}")
        check("очередь: к qmd ушёл один поиск, остальные ждут у прокси", len(q.qmd.searches) == 1, str(q.qmd.searches))
        q.qmd.hold.set()
        for t in ts:
            t.join(20)
        good = [i for i, (c, b, _) in out.items() if c == 200 and text_of(b) == "нашёл"]
        check("очередь: четыре места (1 + QUEUE_WAITING) получили ответ qmd",
              len(good) == q.od.QUEUE_WAITING + 1 == 4 and len(out) == 24, f"{good} {len(out)}")
        code, body, _ = read_reply(q.ask(http_req("query", 99)))
        check("очередь: после пачки одиночный поиск проходит", text_of(body) == "нашёл", f"{code} {body}")


def test_queue_off():
    """Контроль: без очереди (gate=None) отказов нет, а status ждёт стоящий qmd, — на откате test_queue_burst красный."""
    with queue_proxy(gate=None) as q:
        cs = [q.ask(http_req("query", i)) for i in range(6)]
        q.until(lambda: q.qmd.searches)
        code, body, _ = read_reply(q.ask(http_req("status")), 1)
        check("контроль: без очереди status ждёт поиск внутри qmd", code is None, f"{code} {body}")
        check("контроль: без очереди отказа нет", read_reply(cs[5], 0.5)[0] is None)


def test_queue_gone():
    """Клиент ушёл: из очереди — место свободно сразу, посреди поиска — когда qmd досчитал; долгое ожидание — отказ."""
    with queue_proxy() as q:
        cs = []
        for i in range(4):
            cs.append(q.ask(http_req("query", i)))
            q.until(lambda n=i + 1: q.proxy.gate.size() == n)
        check("очередь: все четыре места заняты", q.proxy.gate.size() == 4, str(q.proxy.gate.size()))
        cs[2].close()
        check("очередь: ждавший клиент ушёл — место свободно, хотя qmd стоит",
              q.until(lambda: q.proxy.gate.size() == 3) and not q.qmd.hold.is_set(), str(q.proxy.gate.size()))
        cs.append(q.ask(http_req("query", 4)))
        check("очередь: на свободное место встал новый", q.until(lambda: q.proxy.gate.size() == 4))
        cs[0].close()  # этот поиск уже считает qmd
        q.qmd.hold.set()
        check("очередь: остальные получили ответ, ушедший из очереди до qmd не дошёл",
              [text_of(read_reply(cs[i])[1]) for i in (1, 3, 4)] == ["нашёл"] * 3 and q.qmd.searches == [0, 1, 3, 4],
              str(q.qmd.searches))
        check("очередь: пуста", q.until(lambda: q.proxy.gate.size() == 0), str(q.proxy.gate.size()))
    import ondemand
    with queue_proxy(gate=ondemand.Gate(wait=0.5)) as q:
        q.ask(http_req("query", 0))
        q.until(lambda: q.qmd.searches)
        code, body, _ = read_reply(q.ask(http_req("query", 1)), 10)
        check("очередь: ждал дольше предела — тот же отказ", code == 200 and "занята" in text_of(body), f"{code} {body}")


def test_queue_hung():
    """qmd молчит: на status прокси отвечает сам, поиск через SEARCH_MAX освобождает место."""
    with queue_proxy() as q:
        old = q.od.STATUS_WAIT
        q.od.STATUS_WAIT = 0.5
        try:
            with q.qmd.loop:  # qmd занят не поиском, очередь пуста
                code, body, sec = read_reply(q.ask(http_req("status")))
            check("status: qmd молчит без очереди — прокси отвечает сам, сведений ещё нет",
                  code == 200 and sec < 5 and "Сведений об индексе пока нет" in text_of(body), f"{code} {body} {sec}")
        finally:
            q.od.STATUS_WAIT = old
        ask = q.proxy._ask
        q.proxy._ask = lambda conn, req: ask(conn, req, 0.5)
        code, body, _ = read_reply(q.ask(http_req("query")))
        check("поиск: qmd молчит дольше предела — ответ «не ответил», место свободно",
              code == 200 and "не ответил" in text_of(body) and q.until(lambda: q.proxy.gate.size() == 0),
              f"{code} {body}")


def test_queue_not_reading():
    """Клиент на связи, но ответ не читает: место свободно через SEND_MAX; медленный, но читающий получает всё."""
    with queue_proxy() as q:
        old = q.od.SEND_MAX
        q.qmd.hold.set()
        q.qmd.found = "x" * 8_000_000  # заведомо больше буферов сокета
        try:
            q.od.SEND_MAX = 10
            slow = q.ask(http_req("query", 0))
            q.until(lambda: q.qmd.searches)
            time.sleep(0.5)
            code, body, _ = read_reply(slow)
            check("отправка: клиент читает с задержкой — ответ целиком", code == 200 and text_of(body) == q.qmd.found,
                  f"{code} {str(body)[:200]}")
            q.until(lambda: q.proxy.gate.size() == 0)
            q.od.SEND_MAX = 0.5
            deaf = q.ask(http_req("query", 1))  # соединение открыто до конца теста, не читаем
            q.until(lambda: 1 in q.qmd.searches)
            check("отправка: клиент не читает ответ — место в очереди свободно",
                  q.until(lambda: q.proxy.gate.size() == 0, 5), str(q.proxy.gate.size()))
            q.qmd.found = "нашёл"
            code, body, _ = read_reply(q.ask(http_req("query", 2)), 5)
            check("отправка: следующий поиск проходит", text_of(body) == "нашёл", f"{code} {str(body)[:200]}")
            deaf.close()
        finally:
            q.od.SEND_MAX = old


def test_queue_keepalive():
    """Обычные запросы и поиск на одном соединении; чужой Origin сведений прокси не получает."""
    with queue_proxy() as q:
        c = q.ask(http_req("get", 1))
        first = read_reply(c)
        c.sendall(http_req("get", 2)[:30])  # запрос двумя кусками
        time.sleep(0.1)
        c.sendall(http_req("get", 2)[30:])
        second = read_reply(c)
        q.qmd.hold.set()
        c.sendall(http_req("query", 3))
        third = read_reply(c)
        check("keep-alive: два обычных запроса и поиск на одном соединении",
              [text_of(r[1]) for r in (first, second, third)] == ["прочее", "прочее", "нашёл"]
              and [r[1]["id"] for r in (first, second, third)] == [1, 2, 3], f"{first} {second} {third}")
        q.qmd.hold.clear()
        q.ask(http_req("query", 4))
        q.until(lambda: 4 in q.qmd.searches)
        evil = q.ask(http_req("status", 5, extra="Origin: http://evil.example\r\n"))
        check("status с Origin: прокси сам не отвечает, решает qmd", read_reply(evil, 1)[0] is None)


def hello_req(method, rid=1, version="2025-11-25", client="окно", extra=""):
    msg = {"jsonrpc": "2.0", "id": rid, "method": method,
           "params": {"protocolVersion": version, "clientInfo": {"name": client}}}
    if method.startswith("notifications/"):
        del msg["id"]
    body = json.dumps(msg).encode()
    return (f"POST /mcp HTTP/1.1\r\nHost: 127.0.0.1:8181\r\nAccept: application/json, text/event-stream\r\n{extra}"
            f"Content-Length: {len(body)}\r\n\r\n").encode() + body


def hello_reply(sock, timeout=20):
    """Ответ на запрос подключения → (код, тип, сообщение JSON-RPC или None, секунды)."""
    t0 = time.monotonic()
    sock.settimeout(timeout)
    try:
        r = http.client.HTTPResponse(sock)
        r.begin()
        kind, text = r.getheader("Content-Type"), r.read().decode()
    except (OSError, http.client.HTTPException) as e:
        return None, repr(e), None, time.monotonic() - t0
    if kind == "text/event-stream":
        text = text.partition("data: ")[2]
    return r.status, kind, json.loads(text) if text.strip() else None, time.monotonic() - t0


def hello_same(q, real, client):
    """Все запросы подключения получают за 5 с то же, что ответил сам qmd, но со своим id."""
    bad = []
    for i, m in enumerate(HELLO_KINDS):
        code, kind, msg, sec = hello_reply(q.ask(hello_req(m, f"{client}-{i}", client=client)), 8)
        want = real[m][2] and {**real[m][2], "id": f"{client}-{i}"}
        if (code, kind, msg) != (*real[m][:2], want) or sec >= 5:
            bad.append((m, code, kind, msg, round(sec, 1)))
    return bad


def test_hello():
    """metis-1648: qmd занят или молчит — окно подключается по его же прежнему ответу, следующий запрос идёт к qmd."""
    with queue_proxy() as q:
        real = {m: hello_reply(q.ask(hello_req(m))) for m in HELLO_KINDS}
        check("подключение: свободный qmd отвечает сам: SSE, JSON и 202",
              [real[m][:2] for m in HELLO_KINDS] == [(200, "text/event-stream"), (200, "application/json"), (202, None),
                                                    (200, "application/json"), (200, "application/json")]
              and q.qmd.seen == list(HELLO_KINDS), str(real))
        hello_reply(q.ask(hello_req("initialize")))
        check("подключение: свободного qmd спрашивают каждый раз", len(q.qmd.seen) == len(HELLO_KINDS) + 1)
        for version in ("ошибка", "сессия"):
            hello_reply(q.ask(hello_req("initialize", version=version)))
        search = q.ask(http_req("query", 5))
        q.until(lambda: q.qmd.searches)
        bad = hello_same(q, real, "занят")
        check("подключение: qmd занят поиском — те же ответы быстрее 5 с", not bad and not q.qmd.hold.is_set(), str(bad))
        waits = {"другая версия протокола": hello_req("initialize", version="2099-01-01"),
                 "чужой Origin": hello_req("initialize", extra="Origin: https://example.com\r\n"),
                 "прежний ответ — ошибка": hello_req("initialize", version="ошибка"),
                 "прежний ответ с сессией": hello_req("initialize", version="сессия")}
        socks = {name: q.ask(raw) for name, raw in waits.items()}
        time.sleep(q.od.HELLO_WAIT + 0.5)
        for name, c in socks.items():
            check(f"подключение: {name} — из памяти не отвечаем, ждём qmd", hello_reply(c, 0.2)[0] is None)
        q.qmd.hold.set()
        check("подключение: поиск, начатый до него, получил ответ", text_of(read_reply(search)[1]) == "нашёл")
        q.until(lambda: q.proxy.gate.size() == 0)
        with q.qmd.loop:
            bad = hello_same(q, real, "молчит")
        check("подключение: qmd молчит — те же ответы быстрее 5 с", not bad, str(bad))
        check("подключение: после ответа из памяти поиск доходит до qmd",
              text_of(read_reply(q.ask(http_req("query", 6)))[1]) == "нашёл" and 6 in q.qmd.searches, str(q.qmd.searches))
    with queue_proxy() as q:
        with q.qmd.loop:
            got = hello_reply(q.ask(hello_req("initialize")), 4)
        check("подключение: прежнего ответа нет — прокси его не сочиняет", got[0] is None, str(got))


def test_hello_saved():
    """metis-1648: ответы переживают перезапуск службы, пока версия qmd та же; годятся и до готовности сервера."""
    sys.path.insert(0, LIB)
    import ondemand as od
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "hello.json")
        with queue_proxy(hello=od.Hello(path, lambda: "v1")) as q:
            real = {m: hello_reply(q.ask(hello_req(m))) for m in HELLO_KINDS}
        q = queue_proxy(hello=od.Hello(path, lambda: "v1"))
        q.qmd.ready = False
        with q:
            bad = hello_same(q, real, "запуск")
            check("подключение: сервер ещё запускается — прежние ответы быстрее 5 с", not bad and not q.qmd.seen, str(bad))
            search = q.ask(http_req("query", 7))
            q.qmd.hold.set()
            q.qmd.ready = True
            check("подключение: поиск во время запуска дождался сервера", text_of(read_reply(search)[1]) == "нашёл")
        check("подключение: у другой версии qmd прежних ответов нет, у той же есть",
              not od.Hello(path, lambda: "v2").known and len(od.Hello(path, lambda: "v1").known) == len(HELLO_KINDS))
        for text in ("{", "[]", '{"version": "v1", "known": {"k": 1}}'):
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(text)
            check(f"подключение: испорченный файл {text} — пустая память", not od.Hello(path, lambda: "v1").known)
        with queue_proxy(hello=od.Hello(os.path.join(tmp, "нет", "hello.json"), lambda: "v1")) as q:
            hello_reply(q.ask(hello_req("initialize")))
            with q.qmd.loop:
                got = hello_reply(q.ask(hello_req("initialize")), 8)
            check("подключение: файл не записать — память работает до перезапуска", got[0] == 200, str(got))
        q = queue_proxy(hello=od.Hello(path, lambda: ""))
        q.proxy.hello.known = {"k": {"type": "", "result": None}}
        q.proxy.failed("не поднялся")
        check("подключение: сервер не поднимается — за него не отвечаем", q.proxy._early(None) == (b"", False))


def test_cut_request():
    sys.path.insert(0, LIB)
    import ondemand as od

    def kind(raw):
        n, r = od.cut_request(raw)
        return n if r is None else r.kind
    q = http_req("query")
    batch = json.dumps([json.loads(q.partition(b"\r\n\r\n")[2])]).encode()
    head = b"POST /mcp HTTP/1.1\r\n"
    for name, raw, want in (
            ("поиск", q, "query"), ("status", http_req("status"), "status"), ("REST", http_req("x", path="/search?a=1"), "rest"),
            ("поиск в пачке JSON-RPC", head + b"Content-Length: %d\r\n\r\n" % len(batch) + batch, "query"),
            ("обычный — длина", http_req("get"), len(http_req("get"))), ("неполный", q[:-1], 0), ("начало", b"PO", 0),
            ("GET без тела", b"GET / HTTP/1.1\r\n\r\n", 18), ("не HTTP", b"ping", -1),
            ("битый JSON", head + b"Content-Length: 1\r\n\r\n{", len(head) + 22),
            ("chunked", head + b"Transfer-Encoding: chunked\r\n\r\n", -1),
            ("битая длина", head + b"Content-Length: x\r\n\r\n", -1),
            ("огромное тело", head + b"Content-Length: 9999999\r\n\r\n", -1)):
        check(f"разбор запроса: {name}", kind(raw) == want, f"{kind(raw)} вместо {want}")
    raw = od.cut_request(http_req("query", extra="Connection: keep-alive\r\n"))[1].raw
    check("поиск к qmd — с Connection: close, без keep-alive, тело то же",
          raw.count(b"Connection:") == 1 and b"Connection: close\r\n" in raw
          and raw.partition(b"\r\n\r\n")[2] == q.partition(b"\r\n\r\n")[2], str(raw))


@contextlib.contextmanager
def log_to(od, lines):
    """Журнал прокси — в список lines."""
    old, od.log = od.log, lines.append
    try:
        yield
    finally:
        od.log = old


def test_log_unbuffered():
    """Журнал идёт мимо буфера sys.stderr: поток, державший его при выходе Python, ронял прокси в SIGABRT (код −6)."""
    code = ("import os, sys\nsys.path.insert(0, sys.argv[1])\nimport ondemand\n"
            "class Trap:\n    def write(self, s):\n        os._exit(7)\n    flush = write\n"
            "sys.stderr = Trap()\nondemand.log('строка журнала')\nos.close(2)\nondemand.log('журнала нет')\n"
            "os._exit(0)\n")
    r = subprocess.run([sys.executable, "-I", "-c", code, LIB], capture_output=True, timeout=30)
    check("журнал: одна целая строка в fd 2, sys.stderr не тронут, закрытый fd 2 не роняет", r.returncode == 0
          and r.stderr.count(b"\n") == 1 and r.stderr.decode().endswith("по требованию: строка журнала\n"),
          f"{r.returncode} {r.stderr}")


def test_exit_waits():
    """Выход прокси ждёт потоки соединений (они ещё пишут журнал), но не зависший; новый сервер при выходе не поднимается."""
    lines, late, stuck = [], [], threading.Event()
    with queue_proxy() as q, log_to(q.od, lines):
        handle, starts = q.proxy.handle, []
        q.proxy.start = lambda port: starts.append(port) or q.qmd

        def slow(conn):
            handle(conn)
            q.proxy.stop.wait(10)
            time.sleep(0.5)
            late.append(q.proxy.backend())
            q.od.log("поздняя строка потока")
        q.proxy.handle = slow
        silent = q.ask(http_req("get")[:-1])  # запрос не дописан: поток ждёт клиента
        q.until(lambda: len(q.proxy.conns) == 2)  # клиент и сервер
        up = len(starts)
        q.proxy.stop.set()
        q.thread.join(10)
        check("выход: поток соединения закончил раньше run(), «выход» — последняя строка журнала",
              not q.thread.is_alive() and len(late) == 1 and lines[-1] == "выход: SIGTERM", f"{late} {lines}")
        check("выход: оборванное самим прокси соединение сбоем не пишется",
              not any("соединение:" in ln for ln in lines), str(lines))
        check("выход: новый сервер не поднимается", late == [None] and len(starts) == up, f"{late} {starts} {up}")
        silent.close()
    with queue_proxy() as q:
        old, q.od.EXIT_WAIT = q.od.EXIT_WAIT, 0.3
        q.proxy.handle = lambda conn: stuck.wait(60)
        try:
            q.ask(b"x")
            q.until(lambda: q.proxy.conns)
            q.proxy.stop.set()
            q.thread.join(10)
            check("выход: зависший поток прокси не держит", not q.thread.is_alive() and not stuck.is_set())
        finally:
            q.od.EXIT_WAIT = old
            stuck.set()


def test_never_up():
    """metis-0260: сервер ни разу не поднялся — код 1 и причина последней строкой; в остальных случаях код 0."""
    sys.path.insert(0, LIB)
    import ondemand

    def child(code):
        return subprocess.Popen([sys.executable, "-I", "-c", code], stdin=subprocess.DEVNULL)

    def missing():
        raise FileNotFoundError(2, "нет такой программы", "qmd")

    def refuse(port):
        raise ConnectionRefusedError("не слушает")

    def first_only(port):
        if port != 1:
            raise ConnectionRefusedError("не слушает")
        a, b = socket.socketpair()
        b.close()
        return a

    sleep, exit3 = "import time; time.sleep(60)", "import os; os._exit(3)"

    def case(starts, connect, during=None, dials=1, ready=30):
        """(код, последняя строка журнала) прокси: i-й запуск сервера — starts[i], during(p) — после соединений."""
        todo, ports, lst, out, res = iter(starts), iter(range(1, 100)), FakeListener(), [], {}
        p = ondemand.Proxy([lst], lambda port: next(todo)(), 1, ready_timeout=ready, connect=connect,
                           new_port=lambda: next(ports))
        with log_to(ondemand, out):
            t = threading.Thread(target=lambda: res.setdefault("rc", p.run()), daemon=True)
            t.start()
            for i in range(dials):
                c = lst.dial()
                c.settimeout(20)
                if during is None or i:
                    with contextlib.suppress(OSError):
                        c.recv(1)  # прокси закрыл соединение: запуск кончился
                if i == 0 and during is not None:
                    during(p)
                c.close()
            t.join(30)
        return res.get("rc"), (out or [""])[-1]

    rc, last = case([lambda: child(exit3)], refuse)
    check("ни разу не поднялся (вышел с кодом 3) — код 1, причина последней строкой",
          rc == 1 and "ни разу не поднялся" in last and "кодом 3" in last, f"{rc} {last}")
    rc, last = case([missing], refuse)
    check("программы сервера нет — код 1, причина последней строкой",
          rc == 1 and "ни разу не поднялся" in last and "нет такой программы" in last, f"{rc} {last}")
    rc, last = case([lambda: child(sleep)], refuse, ready=0.3)
    check("сервер не начал принимать соединения — код 1, причина последней строкой",
          rc == 1 and "ни разу не поднялся" in last and "не принял соединение" in last, f"{rc} {last}")
    rc, last = case([], refuse, dials=0)
    check("запросов не было — код 0: сервер и не поднимали", rc == 0 and "простой" in last, f"{rc} {last}")

    def stop_midway(p):
        end = time.monotonic() + 10
        while p.proc is None and time.monotonic() < end:
            time.sleep(0.02)
        p.stop.set()
    rc, last = case([lambda: child(sleep)], refuse, during=stop_midway)
    check("остановлен посреди запуска — код 0: это не сбой сервера", rc == 0 and "SIGTERM" in last, f"{rc} {last}")

    def crash(p):
        end = time.monotonic() + 10
        while not p.was_up and time.monotonic() < end:
            time.sleep(0.02)
        p.proc.kill()
        p.proc.wait()
    rc, last = case([lambda: child(sleep), lambda: child(exit3)], first_only, during=crash, dials=2)
    check("раз поднялся, потом не смог — код 0 («ни разу» — не этот случай)", rc == 0 and "простой" in last,
          f"{rc} {last}")


def test_warm_report():
    """metis-1658: исход прогрева уходит в report; у qmd — одна строка alerts.md на серию неудач."""
    sys.path.insert(0, LIB)
    import ondemand
    seen = []

    def connect(port):
        a, b = socket.socketpair()
        b.close()
        return a

    def missing(port):
        raise FileNotFoundError(2, "нет такой программы", "qmd")

    def up(port):
        return subprocess.Popen([sys.executable, "-I", "-c", "import time; time.sleep(60)"], stdin=subprocess.DEVNULL)

    out = []
    with log_to(ondemand, out):
        p = ondemand.Proxy([FakeListener()], missing, 0, connect=connect, new_port=lambda: 1, report=seen.append)
        p.backend()
        check("прогрев не удался — причина в report", len(seen) == 1 and "нет такой программы" in seen[0], seen)
        p.start = up
        p.backend()
        p.stop_backend()
        check("прогрев удался — report(None)", seen[1:] == [None], seen)

        def broken(why):
            raise OSError("диск")
        p.report = broken
        port = p.backend()
        p.stop_backend()
        check("сбой report прокси не роняет", port == 1 and any("не записана" in ln for ln in out), out)

    with tempfile.TemporaryDirectory() as tmp:
        _home, pan, _state, env = env_for(tmp, {"PANTHEON_LISTEN_FDS": "3"})
        code = """import os, sys, types
sys.path.insert(0, sys.argv[1])
import pantheon, qmd
qmd.set_core(pantheon)
for why in ("раз", "два", None, "три"):
    qmd.warm_report(why)
kw = {}
class Sock:
    def getsockname(self):
        return ("127.0.0.1", 1)
class Proxy:
    def __init__(self, *a, **k):
        kw.update(k)
    def run(self):
        return 0
qmd._prepare = lambda: (sys.argv[2], {"port": 1})
qmd.workdir = lambda: os.environ["HOME"] if os.path.isdir(os.environ["HOME"]) else "."
qmd.qmd_env = lambda binary: {}
qmd.ondemand_mod = lambda: types.SimpleNamespace(listen_sockets=lambda: [Sock()], Proxy=Proxy,
                                                 Hello=lambda path, stamp: (os.path.basename(path), stamp()))
assert qmd.serve() == 0
print("report", kw.get("report") is qmd.warm_report)
print("hello", kw.get("hello")[0], kw.get("hello")[1].split()[0], repr(qmd.package_stamp("/нет/bin/qmd")))
"""
        pkg, binary = os.path.join(tmp, "pkg"), os.path.join(tmp, "qmd")
        os.makedirs(os.path.join(pkg, "bin"))
        with open(os.path.join(pkg, "package.json"), "w") as fh:
            fh.write('{"version": "9.8.7"}')
        os.symlink(os.path.join(pkg, "bin", "qmd"), binary)  # как ставит npm: команда — ссылка в пакет
        r = subprocess.run([sys.executable, "-I", "-c", code, LIB, binary], env=env, capture_output=True, text=True,
                           timeout=60)
        path = os.path.join(pan, "alerts.md")
        lines = [ln for ln in open(path, encoding="utf-8") if "прогрев qmd" in ln] if os.path.exists(path) else []
        check("qmd: серия неудач — одна строка; после удачного прогрева новая серия пишет снова",
              len(lines) == 2 and "раз" in lines[0] and "три" in lines[1], f"{lines} {r.stderr}")
        check("qmd serve отдаёт прокси warm_report", "report True" in r.stdout, r.stdout + r.stderr)
        check("qmd serve отдаёт прокси память подключения с версией пакета qmd", "hello hello.json 9.8.7 ''" in r.stdout,
              r.stdout + r.stderr)


# --- весь путь службы: pantheon qmd serve (Python 3.11+) ------------------------------------------------------------
def env_for(tmp, extra=None):
    home = os.path.join(tmp, "home")
    pan, state = os.path.join(home, "ai", "pantheon"), os.path.join(tmp, "state")
    os.makedirs(pan, exist_ok=True)
    env = {"PATH": os.environ["PATH"], "HOME": home, "PANTHEON_HOME": pan, "PANTHEON_STATE": state,
           "PANTHEON_NOW": str(T0), "PANTHEON_HOST": "mac-a", "PANTHEON_DRYRUN": "1", "PANTHEON_NO_NOTIFY": "1",
           "PANTHEON_ALERTS_IN_DRYRUN": "1", "TMPDIR": _ROOT}
    env.update(extra or {})
    return home, pan, state, env


def test_qmd_serve():
    with tempfile.TemporaryDirectory() as tmp:
        lst = listener()
        lport = lst.getsockname()[1]
        pidfile = os.path.join(tmp, "pids")
        home, pan, state, env = env_for(tmp, {"PANTHEON_QMD_BIN": fake_qmd(tmp), "FAKE_PIDS": pidfile,
                                              "PANTHEON_LISTEN_FDS": str(lst.fileno()), "PANTHEON_SVC_IDLE": str(IDLE)})
        open(os.path.join(pan, "qmd.toml"), "w").write(f"port = {lport}\n")
        logp = os.path.join(tmp, "serve.log")
        with open(logp, "w") as log:
            proxy = subprocess.Popen([PY311, "-I", RUN_PY, "qmd", "serve"], env=env, pass_fds=(lst.fileno(),),
                                     stdout=log, stderr=log)
            time.sleep(IDLE / 2)
            check("qmd serve по сокету: без запроса процесса qmd нет", proxy.poll() is None and pids(pidfile) == [],
                  open(logp).read())
            try:
                code, body = post(lport)
            except OSError as e:
                code, body = None, str(e)
            ps = pids(pidfile)
            check("qmd serve по сокету: первый запрос поднимает qmd и получает ответ",
                  code == 200 and isinstance(body, dict) and ps == [body.get("pid")], f"{code} {body} {ps}")
            try:
                rc = proxy.wait(IDLE * 5)
            except subprocess.TimeoutExpired:
                proxy.kill()
                rc = None
            check("qmd serve по сокету: после простоя выходят и прокси, и qmd",
                  rc == 0 and ps and wait_dead(ps[0]), f"{rc} {ps} {open(logp).read()}")
        text = open(logp).read()
        check("qmd serve: порт сокета совпал с qmd.toml — без предупреждения", "qmd.toml port" not in text, text)
        lst.close()


def test_qmd_serve_no_launchd():
    """Служба по требованию запущена не launchd и без готового сокета — внятная ошибка, а не трасса."""
    with tempfile.TemporaryDirectory() as tmp:
        home, pan, state, env = env_for(tmp, {"PANTHEON_QMD_BIN": fake_qmd(tmp), "PANTHEON_SVC_SOCKET": "Listeners"})
        open(os.path.join(pan, "qmd.toml"), "w").write("port = 8199\n")
        r = subprocess.run([PY311, "-I", RUN_PY, "qmd", "serve"], env=env, capture_output=True, text=True, timeout=60)
        check("qmd serve по требованию не под launchd — код 1 и причина", r.returncode == 1
              and "нет сокета службы по требованию" in r.stderr and "Traceback" not in r.stderr, r.stderr)


# --- тик и пульт: служба по требованию -------------------------------------------------------------------------------
SCHED = """primary_host = "mac-b"
[[service]]
name = "qmd"
command = "pantheon qmd serve"
socket = 8181
idle_min = 20
[[service]]
name = "keep"
command = "pantheon qmd serve"
[[service]]
name = "badsock"
command = "pantheon qmd serve"
socket = 80
[[service]]
name = "warm"
command = "pantheon qmd serve"
socket = 8183
"""


def run(env, *args):
    return subprocess.run([PY311, "-I", RUN_PY, *args], env=env, capture_output=True, text=True, timeout=60)


def fake_claude(tmp):
    """`claude agents --json --all` → пустой список: pantheon status зовёт его после раздела «Плановый проход», и без
    claude в PATH (CI, окно роли) status падал FileNotFoundError с пустым stdout (metis-1452)."""
    d = os.path.join(tmp, "claude-bin")
    os.makedirs(d, exist_ok=True)
    p = os.path.join(d, "claude")
    with open(p, "w") as fh:
        fh.write("#!/bin/sh\necho '[]'\n")
    os.chmod(p, 0o755)
    return d


def status(env):
    """pantheon status: stdout (код 0 — чисто, 1 — есть предупреждения); упал с Traceback — причина в выводе check,
    а не тихо пройденная проверка «нет НЕ ИДЁТ» на пустом stdout."""
    r = run(env, "status")
    ok = r.returncode in (0, 1) and "Traceback" not in r.stderr
    return r.stdout if ok else f"КОД {r.returncode}: {r.stderr[-400:]}"


def dry(state):
    p = os.path.join(state, "dryrun.log")
    lines = [ln.split(None, 1)[1].strip() for ln in open(p)] if os.path.exists(p) else []
    return [ln for ln in lines if ln.startswith("svc-")]


def test_tick():
    with tempfile.TemporaryDirectory() as tmp:
        home, pan, state, env = env_for(tmp)
        env["PATH"] = fake_claude(tmp) + os.pathsep + env["PATH"]
        open(os.path.join(pan, "schedule.toml"), "w").write(SCHED)
        r = run(env, "tick")
        agents = os.path.join(home, "Library", "LaunchAgents")
        text = open(os.path.join(agents, "pantheon.svc.qmd.plist")).read()
        check("служба по требованию: plist с сокетом 127.0.0.1:8181, без KeepAlive и RunAtLoad",
              "<key>Sockets</key>" in text and "<string>127.0.0.1</string>" in text
              and "<key>SockServiceName</key><string>8181</string>" in text and "KeepAlive" not in text
              and "RunAtLoad" not in text and "<string>service-run</string><string>qmd</string>" in text, text)
        keep = open(os.path.join(agents, "pantheon.svc.keep.plist")).read()
        check("обычная служба — по-прежнему KeepAlive, без сокета",
              "<key>KeepAlive</key><true/>" in keep and "Sockets" not in keep, keep)
        warm = open(os.path.join(agents, "pantheon.svc.warm.plist")).read()
        check("metis-1452: сокет без idle_min — постоянная: Sockets, KeepAlive и RunAtLoad",
              "<key>SockServiceName</key><string>8183</string>" in warm and "<key>KeepAlive</key><true/>" in warm
              and "<key>RunAtLoad</key><true/>" in warm, warm)
        check("socket = 80 — служба не ставится", "svc-bootstrap badsock" not in dry(state)
              and not os.path.exists(os.path.join(agents, "pantheon.svc.badsock.plist")), str(dry(state)))
        # launchd: обе загружены, процессов нет (у службы по требованию — ждёт запроса)
        with open(os.path.join(state, "svc-dry.json"), "w") as fh:
            json.dump({"qmd": 0, "keep": 0, "warm": 0}, fh)
        run(env, "tick")
        log = dry(state)
        alerts_p = os.path.join(pan, "alerts.md")
        alerts = open(alerts_p).read() if os.path.exists(alerts_p) else ""
        check("загружена без процесса: служба по требованию — без kickstart и без тревоги",
              "svc-kickstart qmd" not in log and "служба qmd не работает" not in alerts, f"{log} {alerts}")
        check("загружена без процесса: обычная служба — kickstart и тревога, как раньше",
              "svc-kickstart keep" in log and "служба keep не работает" in alerts, f"{log} {alerts}")
        check("metis-1452: постоянная с сокетом без процесса — kickstart и тревога, а не «ждёт запроса»",
              "svc-kickstart warm" in log and "служба warm не работает" in alerts, f"{log} {alerts}")
        # ревью #57, п. 2: по требованию, процесса нет, последний запуск упал (нет qmd → код 3) — тревога

        def tick_exit(code):
            with open(os.path.join(state, "svc-dry.json"), "w") as fh:
                json.dump({"qmd": 0, "keep": 4242, "exit": {"qmd": code}}, fh)
            run(env, "tick")
            return open(alerts_p).read().count("служба по требованию qmd падает при запуске")
        n3 = tick_exit(3)
        check("по требованию, последний код выхода 3 — тревога с кодом, без kickstart",
              n3 == 1 and "последний код выхода 3" in open(alerts_p).read()
              and "svc-kickstart qmd" not in dry(state), f"{n3} {dry(state)}")
        check("тот же код на следующем проходе — тревога не повторяется", tick_exit(3) == 1)
        n0 = tick_exit(0)
        check("код 0 (выход по простою) — новой тревоги нет, а следующий сбой снова виден",
              n0 == 1 and tick_exit(3) == 2, str(n0))
        tick_exit(0)
        with open(os.path.join(state, "svc-dry.json"), "w") as fh:
            json.dump({"qmd": 0, "keep": 4242}, fh)
        out = run(env, "jobs").stdout
        check("pantheon jobs: «по требованию: ждёт запроса на 127.0.0.1:8181»",
              "по требованию: ждёт запроса на 127.0.0.1:8181" in out, out)
        check("pantheon jobs: плохой socket — причина видна", "socket: нужен порт" in out, out)
        st = status(env)
        check("pantheon status: служба по требованию без процесса — не «НЕ ИДЁТ»",
              "Плановый проход" in st and "служба qmd: НЕ ИДЁТ" not in st and "служба qmd: НЕ ЗАГРУЖЕНА" not in st, st)
        with open(os.path.join(state, "svc-dry.json"), "w") as fh:
            json.dump({"qmd": 777, "keep": 4242}, fh)
        out = run(env, "jobs").stdout
        check("pantheon jobs: идёт по запросу — pid и простой", "идёт по запросу, pid 777" in out and "20 мин" in out,
              out)
        with open(os.path.join(state, "svc-dry.json"), "w") as fh:
            json.dump({"qmd": -1, "keep": 4242, "warm": 555}, fh)
        out = run(env, "jobs").stdout
        check("metis-1452: pantheon jobs — постоянная служба «идёт постоянно», без «выйдет после простоя»",
              "идёт постоянно, pid 555" in out and out.count("выйдет после простоя") == 0, out)
        check("metis-1452: launchctl не ответил — «состояние не узнать», а не «не загружена»",
              "состояние не узнать" in out and "не загружена" not in out, out)
        st = status(env)
        check("metis-1452: pantheon status — launchctl не ответил, не «НЕ ЗАГРУЖЕНА»",
              "служба qmd: НЕ ЗАГРУЖЕНА" not in st and "служба qmd: состояние не узнать" in st, st)
        before = list(dry(state))
        run(env, "tick")
        check("metis-1452: тик при неизвестном состоянии службу не трогает",
              not [x for x in dry(state)[len(before):] if x.endswith(" qmd")], str(dry(state)[len(before):]))
        r = run(env, "jobs", "pause", "qmd")
        check("пауза снимает службу по требованию сразу", r.returncode == 0 and dry(state)[-1] == "svc-bootout qmd"
              and not os.path.exists(os.path.join(agents, "pantheon.svc.qmd.plist")), f"{dry(state)} {r.stderr}")


FAKE_LAUNCHCTL = """#!/bin/sh
echo "$LAUNCHCTL_OUT" >&2
exit "$LAUNCHCTL_RC"
"""


def test_launchctl_unknown():
    """metis-1452: svc_running по настоящему пути — «не найдена» (113) → не загружена, иной отказ → не знаем."""
    with tempfile.TemporaryDirectory() as tmp:
        fake = os.path.join(tmp, "bin")
        os.makedirs(fake)
        lc = os.path.join(fake, "launchctl")
        with open(lc, "w") as fh:
            fh.write(FAKE_LAUNCHCTL)
        os.chmod(lc, 0o755)
        home, pan, state, env = env_for(tmp)
        env.pop("PANTHEON_DRYRUN")
        env["PATH"] = fake + os.pathsep + env["PATH"]
        open(os.path.join(pan, "schedule.toml"), "w").write('[[service]]\nname = "qmd"\ncommand = "pantheon qmd '
                                                              'serve"\nsocket = 8181\nidle_min = 20\n')
        out = run(dict(env, LAUNCHCTL_RC="113", LAUNCHCTL_OUT="Could not find service"), "jobs").stdout
        check("launchctl 113 «Could not find service» — не загружена", "не загружена" in out
              and "состояние не узнать" not in out, out)
        out = run(dict(env, LAUNCHCTL_RC="5", LAUNCHCTL_OUT="Operation not permitted"), "jobs").stdout
        check("launchctl отказал иначе (песочница) — «состояние не узнать», не «не загружена»",
              "состояние не узнать" in out and "не загружена" not in out, out)


def test_warm_restart_gap():
    """metis-1463: warm не поднимает сервер чаще restart_gap."""
    sys.path.insert(0, LIB)
    import ondemand
    starts = []

    def start(port):
        starts.append(port)
        raise OSError("нет бинарника")

    p = ondemand.Proxy([], start, 0, new_port=lambda: 1, restart_gap=1000)

    def settle():
        time.sleep(0.3)
        with p.start_lock:
            return len(starts)

    p.warm()
    first = settle()
    for _ in range(3):
        p.warm()
    check("metis-1463: warm — один запуск за restart_gap", first == 1 and settle() == 1, str(starts))


def test_idle_and_unknown_alert():
    """metis-1463: idle_min меньше минуты — минута; SVC_UNKNOWN 3 прохода подряд — одна тревога."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("pantheon_svc_idle", PAN)
    P = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = P
    spec.loader.exec_module(P)
    check("metis-1463: idle_min меньше минуты округляется до минуты, 0 — постоянная",
          P.svc_idle({"idle_min": 0.001}) == 60 and P.svc_idle({"idle_min": 0}) == 0
          and P.svc_idle({"idle_min": 20}) == 1200)
    with tempfile.TemporaryDirectory() as tmp:
        home, pan, state, env = env_for(tmp)
        env["PATH"] = fake_claude(tmp) + os.pathsep + env["PATH"]
        open(os.path.join(pan, "schedule.toml"), "w").write(SCHED)
        alerts_p = os.path.join(pan, "alerts.md")

        def passes(value, n):
            os.makedirs(state, exist_ok=True)
            with open(os.path.join(state, "svc-dry.json"), "w") as fh:
                json.dump({"qmd": value, "keep": 0, "warm": 0}, fh)
            for _ in range(n):
                run(env, "tick")
            text = open(alerts_p).read() if os.path.exists(alerts_p) else ""
            return text.count("служба qmd: состояние не узнать")

        check("metis-1463: два прохода без ответа — тревоги нет", passes(-1, 2) == 0)
        check("metis-1463: ответ между ними обнуляет счёт", passes(0, 1) == 0 and passes(-1, 2) == 0)
        check("metis-1463: три подряд — одна тревога, дальше молчит", passes(-1, 1) == 1 and passes(-1, 3) == 1)


if __name__ == "__main__":
    test_proxy_inproc()
    test_proxy_persistent()
    test_cut_request()
    test_queue_burst()
    test_queue_off()
    test_queue_gone()
    test_queue_hung()
    test_queue_not_reading()
    test_queue_keepalive()
    test_hello()
    test_hello_saved()
    test_log_unbuffered()
    test_exit_waits()
    test_never_up()
    test_warm_restart_gap()
    test_idle_and_unknown_alert()
    test_warm_report()
    test_launchctl_unknown()
    listen = can_listen()
    if listen:
        test_proxy()
        test_backend_fails()
    else:
        print("слушать порт нельзя (bind → EPERM, песочница) — сквозная часть через сокеты и qmd serve пропущены")
    if listen:
        test_qmd_serve()
    test_qmd_serve_no_launchd()
    test_tick()
    print(f"{len(OK)} из {len(OK) + len(FAIL)} прошли")
    sys.exit(1 if FAIL else 0)
