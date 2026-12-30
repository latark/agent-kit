"""Общая часть test_svc_ondemand.py и test_svc_hello.py (образец — _merge_common.py): поддельный медленный qmd, прокси
с очередью в процессе теста, запросы и ответы подключения. Самих случаев здесь нет. Тест из теста не импортируют:
шлюз считал бы правку такого теста лёгкой (guard/tests/test_light_pr.py, metis-1073)."""
import collections
import http.client
import json
import os
import socket
import sys
import threading
import time
import tempfile
import atexit as _atexit
import shutil as _shutil
_ROOT = tempfile.mkdtemp(prefix="ondemand-root-")
tempfile.tempdir = _ROOT
os.environ["TMPDIR"] = _ROOT
_atexit.register(_shutil.rmtree, _ROOT, True)

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LIB = os.path.join(HERE, "lib")
OK, FAIL = [], []


def check(name, cond, detail=""):
    (OK if cond else FAIL).append(name)
    if not cond:
        print(f"НЕ ПРОШЁЛ: {name} {detail}")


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
