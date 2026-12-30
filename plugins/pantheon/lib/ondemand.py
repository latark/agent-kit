"""Служба по требованию (metis-0151): launchd держит сокет, процесс поднимается первым соединением и уходит в простое.

Зачем: сервер qmd держал около 350 МБ круглые сутки ради нескольких вызовов в день (служба с KeepAlive). Теперь
порт 127.0.0.1:<socket> слушает сам launchd (ключ Sockets в plist службы, без KeepAlive). Первое соединение
запускает службу, то есть этот прокси. Прокси забирает сокет у launchd (launch_activate_socket), поднимает настоящий
сервер на свободном внутреннем порту петли и пересылает байты в обе стороны. Если `idle` секунд не прошло ни одного
байта и не было новых соединений, прокси гасит сервер, закрывает соединения и выходит. Сокет остаётся у launchd:
следующее соединение (или пришедшее в момент выхода — оно ждёт в очереди сокета) запустит службу заново.

Простой считается по байтам, а не по открытым соединениям: клиенты MCP держат часами молчащие потоки
subscriptions/listen, и счёт по соединениям не отпустил бы сервер никогда. qmd 2.8 по HTTP работает без сессий
(протокол MCP 2026-07-28: нет Mcp-Session-Id), поэтому перезапуск сервера не даёт клиентам 404 «session not found».

Постоянный режим (idle <= 0, metis-1452): прокси по простою не выходит. Сервер поднимается сразу при запуске прокси
(холодный старт qmd под нагрузкой дольше таймаута MCP 30 с — его платит не запрос клиента), а вышел сам (сбой, qmd
#947: SIGSEGV после простоя) — поднимается снова, не чаще раза в `restart_gap` секунд от прошлого запуска. Медленный,
но живой сервер не трогаем: перезапуск только по выходу процесса.

Очередь поиска (metis-1646). qmd считает поиск по векторам синхронным запросом SQLite и на это время останавливает
весь цикл событий node: пачка запросов держала минутами и друг друга, и status. Поэтому прокси пускает к qmd один
поиск за раз, ещё QUEUE_WAITING ждут у прокси, остальным — отказ сразу (MCP: isError с текстом, REST: 503): роль
отличит его от пустого ответа. На status при занятой очереди прокси отвечает сам: последними сведениями qmd с их
временем, а без них — состоянием очереди. Остальное, и любой не-HTTP, идёт побайтно, как раньше. Клиент ушёл из
очереди — место свободно сразу; ушёл посреди поиска — когда qmd его досчитает (отменить поиск qmd не умеет);
на связи, но ответ не читает — через SEND_MAX соединение закрывается.

Подключение окна (metis-1648). qmd на каждый запрос MCP, даже initialize, заново считает сведения об индексе в том же
цикле событий: пока он занят или Mac перегружен, окно не дожидается ответа и остаётся без поиска. Поэтому последний
удачный ответ qmd на запросы подключения (HELLO) прокси помнит и отдаёт сам, если qmd занят поиском, молчит дольше
HELLO_WAIT или только запускается. Своего прокси не сочиняет: ответ — дословно от qmd той же версии на такой же запрос
(версия протокола, заголовки), меняется только id. Такого ответа ещё не было — запрос ждёт qmd, как раньше. Память
переживает перезапуск службы в файле. Сессий у qmd по HTTP нет, поэтому следующий запрос окна идёт к qmd как обычно;
ответ с Mcp-Session-Id прокси не запоминает.
Ответив из памяти молчащему qmd, прокси дочитывает его ответ ещё не дольше HELLO_LATE и обновляет память (metis-1722).
На один ключ такое обращение одно (metis-1726): такой же запрос ждёт его первые HELLO_WAIT, дальше, пока оно идёт,
получает ответ из памяти сразу. Кончились дескрипторы у accept — пауза ACCEPT_PAUSE и повтор, а не выход; в журнале —
одна строка на серию таких отказов до следующего принятого соединения (metis-1727).
Не считаются запросы с телом chunked или больше MAX_BODY: клиенты MCP так не шлют. Proxy(gate=None) — без очереди.

Неудачный запуск сервера (не стартовал, вышел, не принял соединение) прокси отдаёт в report(причина), удачный —
report(None): у qmd это одна строка в alerts.md на серию неудач (metis-1658).

Код выхода (metis-0260): 1 — сервер пробовали поднять, и он не поднялся ни разу; причина — последней строкой журнала.
0 — сервер хоть раз принял соединение или его и не поднимали. По ненулевому коду службу находит сборка служб.

Только стандартная библиотека.
Запасной путь для тестов: PANTHEON_LISTEN_FDS="3[,4…]" — готовые слушающие сокеты вместо launchd.
"""
import collections
import ctypes
import errno
import http.client
import io
import json
import os
import re
import selectors
import signal
import socket
import subprocess
import threading
import time

LOOPBACK = "127.0.0.1"
LAUNCHD_NAME = "Listeners"  # имя записи в словаре Sockets plist службы
READY_TIMEOUT = 60  # сколько ждать, пока сервер начнёт принимать соединения
STOP_TIMEOUT = 10  # сколько ждать выхода сервера после SIGTERM, потом SIGKILL
EXIT_WAIT = 2  # сколько при выходе ждать потоки соединений: их соединения уже оборваны, дольше живёт только зависший
RESTART_GAP = 30  # постоянный режим: не чаще одного запуска сервера за столько секунд (как ThrottleInterval launchd)
# Очередь поиска: обычный поиск — 3–5 с (замер metis-1643), значит последний из трёх ждущих получит ответ примерно за
# 20 с — внутри таймаута MCP 30 с. Больше мест — лишние ответы пришли бы клиентам, которые уже перестали ждать.
QUEUE_WAITING = 3
QUEUE_WAIT = 25  # ждущий дольше получает тот же отказ: поиски идут медленно, а таймаут MCP 30 с молчит о причине
SEARCH_MAX = 600  # qmd молчит на поиск дольше — место освобождается, иначе один зависший закрыл бы поиск навсегда
STATUS_WAIT = 3  # status без ответа qmd дольше — отвечает прокси (цель metis-1646 — быстрее 5 с)
HELLO_WAIT = 3  # то же для запросов подключения, на которые есть запомненный ответ (metis-1648)
HELLO_LATE = 60  # после ответа из памяти qmd дочитывают ещё столько (metis-1722), потом соединение с ним закрывают
ACCEPT_PAUSE = 0.5  # у accept кончились дескрипторы — столько ждать: соединение остаётся в очереди сокета
# Всё, чего клиент ждёт, пока подключается. tools/list у qmd один на всё время процесса (его cacheHints),
# resources/list — пустой, на notifications/initialized сервер без сессий отвечает 202 и ничего не делает.
HELLO = ("initialize", "server/discover", "notifications/initialized", "tools/list", "resources/list")
HELLO_HEADERS = (b"content-type", b"accept", b"mcp-method", b"mcp-name", b"mcp-protocol-version")
HELLO_KEEP = 64  # столько разных запросов помнить: ключ задаёт клиент
SEND_MAX = 10  # клиент не читает ответ дольше — закрыть; меньше QUEUE_WAIT, иначе ждущие получили бы отказ из-за него
GONE_POLL = 0.2  # как часто ждущий в очереди проверяет, что его клиент ещё на связи
MAX_HEAD = 64 * 1024
MAX_BODY = 1024 * 1024

METHOD_START = re.compile(rb"[A-Z]{1,10}( |$)")
REQUEST_LINE = re.compile(rb"([A-Z]+) (\S+) HTTP/1\.[01]\r\n")
LOCAL_HOST = re.compile(rb"(127\.0\.0\.1|localhost|\[::1\])(:\d+)?", re.I)
BUSY_TEXT = ("Очередь поиска qmd занята: этот поиск НЕ выполнялся, это не «ничего не найдено». "
             "Повтори позже, примерно через минуту, по одному запросу.")
HUNG_TEXT = "qmd не ответил на поиск за отведённое время: результата нет, это не «ничего не найдено». Повтори позже."


def log(msg):
    """Строка в stderr одним os.write, мимо sys.stderr: поток, застигнутый выходом Python с блокировкой его буфера,
    роняет весь процесс в SIGABRT (код −6 вместо 0 или 1, у владельца — окно «Python неожиданно завершил работу»)."""
    try:
        os.write(2, f"{time.strftime('%Y-%m-%d %H:%M')} по требованию: {msg}\n".encode())
    except OSError:
        pass  # журнала нет — соединения всё равно обслуживаем


def launchd_fds(name=LAUNCHD_NAME):
    """Дескрипторы сокета `name` из plist службы. Не под launchd или нет такого сокета — OSError."""
    try:
        libc = ctypes.CDLL(None)
        fn = libc.launch_activate_socket
    except (OSError, AttributeError) as e:
        raise OSError(f"launch_activate_socket недоступен: {e}") from None
    # int launch_activate_socket(const char *name, int **fds, size_t *cnt) — launch.h, macOS 10.10+
    fn.argtypes = [ctypes.c_char_p, ctypes.POINTER(ctypes.POINTER(ctypes.c_int)), ctypes.POINTER(ctypes.c_size_t)]
    fn.restype = ctypes.c_int
    fds = ctypes.POINTER(ctypes.c_int)()
    cnt = ctypes.c_size_t(0)
    err = fn(name.encode(), ctypes.byref(fds), ctypes.byref(cnt))
    if err:
        raise OSError(err, f"launch_activate_socket({name}): {os.strerror(err)}")
    try:
        return [fds[i] for i in range(cnt.value)]
    finally:
        libc.free.argtypes = [ctypes.c_void_p]
        libc.free.restype = None
        libc.free(ctypes.cast(fds, ctypes.c_void_p))


def listen_sockets():
    """Слушающие сокеты: из PANTHEON_LISTEN_FDS (тесты) или от launchd."""
    raw = os.environ.get("PANTHEON_LISTEN_FDS")
    fds = [int(x) for x in raw.split(",") if x.strip()] if raw else launchd_fds()
    if not fds:
        raise OSError("нет слушающих сокетов")
    return [socket.socket(fileno=fd) for fd in fds]


def free_port():
    with socket.socket() as s:
        s.bind((LOOPBACK, 0))
        return s.getsockname()[1]


def connect_loopback(port):
    return socket.create_connection((LOOPBACK, port), timeout=10)


class Request:
    """Запрос, который прокси ведёт сам. kind: query | status | hello (MCP), rest (POST /query, /search)."""

    def __init__(self, kind, body, raw, local, key=""):
        self.kind = kind
        self.body = body  # разобранный JSON; у rest — None
        self.raw = raw  # для qmd: тот же запрос с Connection: close — конец ответа виден по закрытию
        self.local = local  # Host — петля и нет Origin: можно ответить без проверки Host и Origin у qmd
        self.key = key  # hello: одинаков у запросов, на которые qmd отвечает одинаково


def _kind(method, target, data):
    """→ (kind или None, JSON тела)."""
    path = target.split(b"?")[0]
    if method != b"POST":
        return None, None
    if path in (b"/query", b"/search"):
        return "rest", None
    if path != b"/mcp":
        return None, None
    try:
        body = json.loads(data)
    except (ValueError, RecursionError):
        return None, None
    if isinstance(body, dict) and body.get("method") in HELLO:
        return "hello", body
    tools = set()
    for c in body if isinstance(body, list) else [body]:
        params = c.get("params") if isinstance(c, dict) and c.get("method") == "tools/call" else None
        if isinstance(params, dict):
            tools.add(str(params.get("name")))
    if "query" in tools:
        return "query", body
    return ("status", body) if "status" in tools and isinstance(body, dict) else (None, None)


def hello_key(body, headers):
    """Всё, от чего зависит ответ qmd, без того, что у каждого окна своё: id, сведений о клиенте, значений _meta."""
    params = body.get("params") if isinstance(body.get("params"), dict) else {}
    meta = params.get("_meta") if isinstance(params.get("_meta"), dict) else {}
    return json.dumps([body["method"], "id" in body,
                       {k: v for k, v in params.items() if k not in ("clientInfo", "capabilities", "_meta")},
                       {k: v if k.endswith("protocolVersion") else None for k, v in meta.items()},
                       [headers.get(h, b"").decode("latin-1") for h in HELLO_HEADERS]], sort_keys=True)


def cut_request(buf):
    """Первый HTTP-запрос в buf → (длина, Request или None — обычный, переслать). Длина 0 — запрос ещё не весь,
    −1 — не HTTP или не измерить: соединение дальше пересылать побайтно."""
    end = buf.find(b"\r\n\r\n")
    if end < 0:
        return (0 if METHOD_START.match(buf) and len(buf) <= MAX_HEAD else -1), None
    m = REQUEST_LINE.match(buf)
    if not m:
        return -1, None
    lines = [ln for ln in buf[m.end():end].split(b"\r\n") if ln]
    headers = {k.strip().lower(): v.strip() for k, _, v in (ln.partition(b":") for ln in lines)}
    size = headers.get(b"content-length", b"0")
    if b"transfer-encoding" in headers or not size.isdigit() or int(size) > MAX_BODY:
        return -1, None
    start, total = end + 4, end + 4 + int(size)
    if len(buf) < total:
        return 0, None
    data = buf[start:total]
    kind, body = _kind(m[1], m[2], data)
    if kind is None:
        return total, None
    keep = [ln for ln in lines if ln.partition(b":")[0].strip().lower() not in (b"connection", b"keep-alive")]
    raw = b"\r\n".join([buf[:m.end() - 2], *keep, b"Connection: close", b"", data])
    local = b"origin" not in headers and bool(LOCAL_HOST.fullmatch(headers.get(b"host", b"")))
    return total, Request(kind, body, raw, local, hello_key(body, headers) if kind == "hello" else "")


def http_json(status, obj, extra=""):
    # ensure_ascii: одиночный суррогат от qmd или клиента не кодируется в UTF-8, а экранированный проходит (metis-1722)
    return http_reply(status, json.dumps(obj).encode(),
                      f"Content-Type: application/json\r\n{extra}")


def http_reply(status, data, extra=""):
    return f"HTTP/1.1 {status}\r\n{extra}Connection: close\r\nContent-Length: {len(data)}\r\n\r\n".encode() + data


def refusal(req, text=BUSY_TEXT):
    """Отказ поиску: MCP — ответ инструмента с isError (его текст видит роль), REST — 503."""
    if req.kind == "rest":
        return http_json("503 Service Unavailable", {"error": text}, "Retry-After: 60\r\n")

    def one(call):
        # resultType обязателен клиентам MCP 2026-07-28, прежние его пропускают
        return {"jsonrpc": "2.0", "id": call.get("id"), "result": {
            "content": [{"type": "text", "text": text}], "isError": True, "resultType": "complete"}}
    calls = req.body
    return http_json("200 OK", [one(c) for c in calls if isinstance(c, dict) and "id" in c]
                     if isinstance(calls, list) else one(calls))


def parse_reply(raw):
    """HTTP-ответ целиком → (ответ, тело). Оборван или не HTTP — http.client.HTTPException."""
    class Sock:
        def makefile(self, *_):
            return io.BytesIO(raw)
    r = http.client.HTTPResponse(Sock())
    r.begin()
    return r, r.read()


def mcp_result(raw):
    """HTTP-ответ целиком → result удачного вызова инструмента или None."""
    try:
        r, data = parse_reply(raw)
        result = json.loads(data)["result"] if r.status == 200 else None
        return result if isinstance(result["content"], list) and not result.get("isError") else None
    except (http.client.HTTPException, OSError, ValueError, KeyError, TypeError):
        return None


def hello_record(raw):
    """Удачный ответ qmd на запрос подключения → {"type", "result"} для памяти или None. type "" — 202 без тела."""
    try:
        r, data = parse_reply(raw)
        if r.getheader("mcp-session-id"):  # сессия принадлежит одному клиенту
            return None
        if r.status == 202 and not data:
            return {"type": "", "result": None}
        kind = (r.getheader("content-type") or "").partition(";")[0].strip().lower()
        if r.status != 200 or kind not in ("application/json", "text/event-stream"):
            return None
        if kind == "text/event-stream":  # так qmd отвечает клиентам прежнего протокола
            events = [ln[5:] for ln in data.splitlines() if ln.startswith(b"data:") and ln[5:].strip()]
            if len(events) != 1:
                return None
            data = events[0]
        result = json.loads(data)["result"]
        return {"type": kind, "result": result} if isinstance(result, dict) else None
    except (http.client.HTTPException, OSError, ValueError, KeyError, TypeError):
        return None


class Hello:
    """Последние ответы qmd на запросы подключения. stamp() — версия сервера: сменилась — прежние ответы не годятся.
    path — файл, где они переживают перезапуск службы; None или пустая версия — только в памяти."""

    def __init__(self, path=None, stamp=None):
        self.path = path
        self.stamp = stamp or (lambda: "")
        self.lock = threading.Lock()
        self.version = None
        self.known = {}
        self.renew()

    def renew(self):
        """Перед запуском сервера: версия та же — помнить дальше, другая — взять из файла, если он от неё."""
        version = self.stamp()
        with self.lock:
            if version == self.version:
                return
            self.version, self.known = version, {}
            if not self.path or not version:
                return
            try:
                with open(self.path, encoding="utf-8") as fh:
                    saved = json.load(fh)
                if saved["version"] == version:
                    self.known = {str(k): {"type": str(v["type"]), "result": v["result"]}
                                  for k, v in saved["known"].items()}
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                pass  # файла нет или он испорчен — ответы запомнятся заново

    def learn(self, req, raw):
        rec = hello_record(raw)
        with self.lock:
            if rec is None or self.known.get(req.key) == rec:
                return
            self.known.pop(req.key, None)
            while len(self.known) >= HELLO_KEEP:
                self.known.pop(next(iter(self.known)))
            self.known[req.key] = rec
            if not self.path or not self.version:
                return
            tmp = f"{self.path}.{os.getpid()}.tmp"
            try:
                with open(tmp, "w", encoding="utf-8") as fh:
                    json.dump({"version": self.version, "known": self.known}, fh)
                os.replace(tmp, self.path)
            except OSError as e:
                log(f"ответы подключения не записаны, помню до перезапуска: {e}")

    def answer(self, req):
        """Запомненный ответ с id этого запроса или None."""
        with self.lock:
            rec = self.known.get(req.key)
        if rec is None:
            return None
        if not rec["type"]:
            return http_reply("202 Accepted", b"")
        data = json.dumps({"jsonrpc": "2.0", "id": req.body.get("id"), "result": rec["result"]}).encode()
        if rec["type"] == "text/event-stream":
            data = b"event: message\ndata: " + data + b"\n\n"
        return http_reply("200 OK", data, f"Content-Type: {rec['type']}\r\n")


def client_gone(conn):
    try:
        return conn.recv(1, socket.MSG_PEEK | socket.MSG_DONTWAIT) == b""
    except BlockingIOError:
        return False
    except OSError:
        return True


def send(conn, data):
    """Ответ клиенту не дольше SEND_MAX: без предела клиент, который на связи, но не читает, держал бы место в очереди."""
    conn.settimeout(SEND_MAX)
    try:
        conn.sendall(data)
    except TimeoutError:
        raise TimeoutError(f"клиент не читает ответ {SEND_MAX} с — закрываю") from None
    finally:
        conn.settimeout(None)  # client_gone с таймаутом ждал бы данных, а не отвечал сразу


class Gate:
    """Очередь поиска: первый в places считает, остальные ждут; мест 1 + waiting. Место освобождает leave()."""

    def __init__(self, waiting=QUEUE_WAITING, wait=QUEUE_WAIT):
        self.waiting = waiting
        self.wait = wait
        self.places = collections.deque()
        self.cond = threading.Condition()
        self.status = None  # (время, result) последнего ответа qmd на status

    def size(self):
        with self.cond:
            return len(self.places)

    def enter(self, ticket, gone):
        """Дождаться своей очереди: "" — можно, "ушёл" — клиента нет, иначе причина отказа."""
        end = time.monotonic() + self.wait
        with self.cond:
            if len(self.places) > self.waiting:
                return f"мест нет ({len(self.places)} в очереди)"
            self.places.append(ticket)
        while True:
            with self.cond:
                if self.cond.wait_for(lambda: self.places[0] is ticket, GONE_POLL):
                    return ""
            if gone():
                return "ушёл"
            if time.monotonic() >= end:
                return f"ждал {self.wait} с"

    def leave(self, ticket):
        with self.cond:
            if ticket in self.places:
                self.places.remove(ticket)
                self.cond.notify_all()

    def own_status(self, req):
        """Ответ прокси на status вместо занятого qmd."""
        n = self.size()
        note = f"Сервер qmd работает, но занят: поисков в очереди {n} из {self.waiting + 1}. Ответил прокси. "
        at, result = self.status or (0, {"content": [], "resultType": "complete"})
        note += (f"Сведения об индексе ниже — на {time.strftime('%Y-%m-%d %H:%M', time.localtime(at))}." if at else
                 "Сведений об индексе пока нет, повтори позже.")
        result = dict(result, content=[{"type": "text", "text": note}, *result["content"]])
        return http_json("200 OK", {"jsonrpc": "2.0", "id": req.body.get("id"), "result": result})


class Proxy:
    """start(port) → Popen сервера, слушающего LOOPBACK:port; idle — секунды тишины до выхода, 0 — постоянный режим.
    gate — очередь поиска qmd, None — пересылать всё побайтно (другой сервер). hello — память ответов подключения.
    connect и new_port — замены для теста в песочнице, где слушать порт нельзя (соединения через socketpair)."""

    def __init__(self, listeners, start, idle, ready_timeout=READY_TIMEOUT, connect=connect_loopback,
                 new_port=free_port, restart_gap=RESTART_GAP, gate=True, report=None, hello=None):
        self.listeners = listeners
        self.start = start
        self.connect = connect
        self.new_port = new_port
        self.gate = Gate() if gate is True else gate
        self.hello = hello or Hello()
        self.idle = float(idle)
        self.persistent = self.idle <= 0
        self.restart_gap = float(restart_gap)
        self.next_warm = 0.0  # постоянный режим: раньше этого времени (monotonic) сервер не поднимать
        self.ready_timeout = ready_timeout
        self.proc = None
        self.port = None
        self.lock = threading.Lock()  # last, conns, asking
        self.asking = {}  # ключ подключения → Event идущего обращения: set — ждать его больше незачем (metis-1726)
        self.start_lock = threading.Lock()  # один запуск сервера на всех ждущих
        self.last = time.monotonic()
        self.conns = set()
        self.stop = threading.Event()
        self.was_up = False  # сервер хоть раз принял соединение
        self.fail = ""  # причина последнего неудачного запуска; остановка прокси посреди запуска — не сбой
        self.down = False  # последний запуск сервера не удался: подключение за него не обещаем
        self.no_fds = False  # идёт серия отказов accept по дескрипторам: строка в журнале уже есть
        self.report = report or (lambda why: None)

    def touch(self):
        with self.lock:
            self.last = time.monotonic()

    def failed(self, why):
        self.fail = why
        log(why)
        self.tell(why)

    def tell(self, why):
        """Исход запуска сервера — наружу (metis-1658): why — причина, None — поднялся. Сбой здесь прокси не роняет."""
        self.down = why is not None
        try:
            self.report(why)
        except Exception as e:
            log(f"тревога о запуске сервера не записана: {e}")

    def backend(self):
        """Порт идущего сервера; не шёл — поднять и дождаться приёма соединений. None — не поднялся."""
        with self.start_lock:
            if self.stop.is_set():
                return None  # прокси выходит: новый сервер пережил бы его
            if self.proc is not None and self.proc.poll() is None:
                return self.port
            if self.proc is not None:
                log(f"сервер вышел сам (код {self.proc.returncode}) — поднимаю заново")
            self.hello.renew()  # npm мог поставить другую версию qmd
            self.port = self.new_port()
            t0 = time.monotonic()
            self.next_warm = t0 + self.restart_gap
            try:
                self.proc = self.start(self.port)
            except OSError as e:
                self.proc = None
                self.failed(f"сервер не запустился: {e}")
                return None
            while time.monotonic() - t0 < self.ready_timeout and not self.stop.is_set():
                if self.proc.poll() is not None:
                    self.failed(f"сервер не поднялся: вышел с кодом {self.proc.returncode}")
                    return None
                try:
                    self.connect(self.port).close()
                    self.was_up = True
                    self.tell(None)
                    log(f"сервер поднят за {time.monotonic() - t0:.1f} с, pid {self.proc.pid}")
                    self.touch()  # время запуска не съедает простой
                    return self.port
                except OSError:
                    time.sleep(0.05)
            if self.stop.is_set():
                log("остановка во время запуска сервера — гашу")
            else:
                self.failed(f"сервер не принял соединение за {self.ready_timeout} с — гашу")
            self.stop_backend()
            return None

    def warm(self):
        """Постоянный режим: сервера нет или он вышел — поднять в фоне (не держа приём соединений), не чаще
        restart_gap от прошлого запуска. Запуск уже идёт (start_lock) — ничего: его ждут и клиенты."""
        if self.start_lock.locked() or time.monotonic() < self.next_warm:
            return
        p = self.proc
        if p is not None and p.poll() is None:
            return
        self.next_warm = time.monotonic() + self.restart_gap  # до старта потока: следующий тик второй не запустит
        threading.Thread(target=self.backend, daemon=True).start()

    def stop_backend(self):
        p, self.proc = self.proc, None
        if p is None or p.poll() is not None:
            return
        p.terminate()
        try:
            p.wait(STOP_TIMEOUT)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()

    def _pipe(self, src, dst, cut=None):
        try:
            while True:
                data = src.recv(65536)
                if not data:
                    break
                self.touch()
                dst.sendall(data)
        except OSError:
            pass
        finally:
            if cut is None or not cut.is_set():  # cut — ответ клиенту продолжит прокси, закрывать запись рано
                try:
                    dst.shutdown(socket.SHUT_WR)
                except OSError:
                    pass

    def _requests(self, conn, up, buf=b""):
        """conn → up по одному запросу. Поиск, status или подключение — вернуть его, не пересылая; None — клиент
        закончил. buf — уже прочитанное из conn."""
        while True:
            size, req = cut_request(buf) if buf else (0, None)
            if req is not None:
                return req
            if size < 0:
                up.sendall(buf)
                self._pipe(conn, up)
                return None
            if size:
                up.sendall(buf[:size])
                buf = buf[size:]
                continue
            data = conn.recv(65536)
            if not data:
                up.sendall(buf)  # клиент закрыл посреди запроса — пусть решает сервер, как раньше
                return None
            self.touch()
            buf += data

    def _ask(self, conn, req, first=SEARCH_MAX, slow=None):
        """Запрос — серверу новым соединением, ответ — клиенту (conn None — только вернуть).
        → байты ответа; None — за first секунд не начался. С slow через first секунд молчания зовётся slow(), а ответ
        дочитывается ещё не дольше HELLO_LATE; не дочитан — None."""
        port = self.backend()
        if port is None:
            return b""
        up, got, end = self.connect(port), [], None
        try:
            with self.lock:
                self.conns.add(up)
            up.settimeout(first)
            up.sendall(req.raw)
            while True:
                if end is not None:
                    left = end - time.monotonic()
                    if left <= 0:
                        return None
                    up.settimeout(left)
                try:
                    data = up.recv(65536)
                except TimeoutError:
                    if slow is None:
                        return None if end is not None else b"".join(got) or None
                    slow()
                    slow, end = None, time.monotonic() + HELLO_LATE
                    continue
                if not data:
                    return b"".join(got)
                self.touch()
                got.append(data)
                if conn is not None:
                    send(conn, data)
        finally:
            with self.lock:
                self.conns.discard(up)
            up.close()

    def _search(self, conn, req):
        ticket = object()
        try:
            why = self.gate.enter(ticket, lambda: client_gone(conn))
            if why == "ушёл":
                return
            if why:
                log(f"отказ поиску: {why}")
                send(conn, refusal(req))
            elif self._ask(conn, req) is None:
                log(f"поиск без ответа {SEARCH_MAX} с — место освобождено")
                send(conn, refusal(req, HUNG_TEXT))
        finally:
            self.gate.leave(ticket)

    def _status(self, conn, req):
        if not req.local:  # чужие Host и Origin проверяет qmd: сведения об индексе им не отдаём
            self._ask(conn, req)
            return
        raw = None if self.gate.size() else self._ask(conn, req, STATUS_WAIT)
        if raw is None:
            send(conn, self.gate.own_status(req))
            return
        result = mcp_result(raw)
        if result is not None:
            self.gate.status = (time.time(), result)

    def _hello(self, conn, req):
        """Запрос подключения: ответ qmd, а занят или молчит — последний его ответ на такой же запрос."""
        known = self.hello.answer(req) if req.local else None  # чужие Host и Origin проверяет qmd
        raw, sent, mine = None, [], None
        if known and not self.gate.size():
            with self.lock:
                other = self.asking.get(req.key)
                if other is None:
                    mine = self.asking[req.key] = threading.Event()
            if other is not None:  # такой же запрос уже у qmd: второго дочитывания не заводим
                other.wait(HELLO_WAIT)
                if not self.down:
                    send(conn, self.hello.answer(req) or known)  # успел ответить — отдаём уже новое
                    return

        def slow():
            """qmd не успел: окну — прежний ответ сразу, а qmd дочитываем в этом же потоке ради памяти (metis-1722)."""
            if mine:
                mine.set()
            if self.down:
                return
            log(f"{req.body['method']}: qmd занят или молчит — ответил прокси")
            sent.append(True)
            try:
                send(conn, known)
                conn.shutdown(socket.SHUT_WR)
            except OSError as e:  # окно ушло — память всё равно обновить
                log(f"соединение: {e}")

        try:
            if not known or not self.gate.size():
                # клиенту — после learn: получив ответ, следующее окно уже найдёт его в памяти
                raw = self._ask(None, req, HELLO_WAIT, slow) if known else self._ask(None, req)
            if raw and req.local:
                self.hello.learn(req, raw)
        finally:
            if mine:  # любой исход: иначе ключ остался бы без обновления
                with self.lock:
                    del self.asking[req.key]
                mine.set()
        if sent:
            return
        if raw:
            send(conn, raw)
        elif known and not self.down:
            log(f"{req.body['method']}: qmd занят или молчит — ответил прокси")
            send(conn, known)

    def _early(self, conn):
        """Сервер ещё поднимается, а ответы подключения известны: не держать окно до конца запуска.
        → (прочитанное из conn, ответили ли)."""
        p, starting = self.proc, self.start_lock.locked()
        if self.gate is None or self.down or not self.hello.known or (
                not starting and p is not None and p.poll() is None):
            return b"", False
        if not starting:  # сервер поднимает любое соединение, как и раньше, даже молчащее
            threading.Thread(target=self.backend, daemon=True).start()
        buf = b""
        while True:
            size, req = cut_request(buf) if buf else (0, None)
            data = b"" if size else conn.recv(65536)
            if not data:
                break
            self.touch()
            buf += data
        known = self.hello.answer(req) if req is not None and req.kind == "hello" and req.local else None
        if known:
            log(f"{req.body['method']}: qmd запускается — ответил прокси")
            send(conn, known)
        return buf, bool(known)

    def _serve(self, conn, up, buf=b""):
        """Соединение клиента с очередью: обычные запросы — через up, поиск, status и подключение — последними на соединении
        (ответ с Connection: close, следующий запрос клиент шлёт новым)."""
        cut = threading.Event()
        t = threading.Thread(target=self._pipe, args=(up, conn, cut), daemon=True)
        t.start()
        req = None
        try:
            req = self._requests(conn, up, buf)
            if not t.is_alive():  # сервер закрыл соединение раньше: клиенту уже не ответить, поиск не тратим
                req = None
        finally:
            if req is not None:
                cut.set()
            try:
                up.shutdown(socket.SHUT_WR if req is None else socket.SHUT_RDWR)
            except OSError:
                pass
            t.join()
        if req is not None:
            {"status": self._status, "hello": self._hello}.get(req.kind, self._search)(conn, req)

    def handle(self, conn):
        up = None
        try:
            buf, done = self._early(conn)
            if done:
                return
            port = self.backend()
            if port is None:
                return
            up = self.connect(port)
            up.settimeout(None)
            with self.lock:
                self.conns.add(up)
            if self.gate is not None:
                self._serve(conn, up, buf)
                return
            t = threading.Thread(target=self._pipe, args=(conn, up), daemon=True)
            t.start()
            self._pipe(up, conn)
            t.join()
        except OSError as e:
            if not self.stop.is_set():  # при выходе соединения рвём мы сами — это не сбой
                log(f"соединение: {e}")
        finally:
            with self.lock:
                self.conns.discard(conn)
                self.conns.discard(up)
            for s in (conn, up):
                if s is not None:
                    s.close()
            self.touch()

    def _hang_up(self, workers):
        """Оборвать соединения и дождаться их потоков, не дольше EXIT_WAIT. Поток видит конец соединения и закрывает
        сокеты сам; строка «выход» в журнале — после них."""
        with self.lock:
            conns, self.conns = list(self.conns), set()
        for c in conns:
            try:
                c.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        end = time.monotonic() + EXIT_WAIT
        for t in workers:
            t.join(max(0, end - time.monotonic()))
        for c in conns:
            c.close()

    def _accept(self, listener):
        """Новое соединение или None. Кончились дескрипторы — подождать и повторить, а не ронять прокси (metis-1726)."""
        try:
            conn = listener.accept()[0]
        except (BlockingIOError, InterruptedError):
            return None
        except OSError as e:
            if e.errno not in (errno.EMFILE, errno.ENFILE):
                raise
            if not self.no_fds:
                log(f"соединение не принято: {e} — повторяю каждые {ACCEPT_PAUSE} с")
            self.no_fds = True
            time.sleep(ACCEPT_PAUSE)
            return None
        self.no_fds = False
        return conn

    def run(self):
        if threading.current_thread() is threading.main_thread():
            signal.signal(signal.SIGTERM, lambda *_: self.stop.set())
            signal.signal(signal.SIGINT, lambda *_: self.stop.set())
        sel = selectors.DefaultSelector()
        for s in self.listeners:
            s.setblocking(False)
            sel.register(s, selectors.EVENT_READ)
        tick = max(0.05, min(1.0, self.idle / 4)) if not self.persistent else min(1.0, max(0.05, self.restart_gap / 4))
        why, workers = "SIGTERM", []
        while not self.stop.is_set():
            if self.persistent:
                self.warm()
            for key, _ in sel.select(timeout=tick):
                conn = self._accept(key.fileobj)
                if conn is None:
                    continue
                conn.setblocking(True)
                with self.lock:
                    self.conns.add(conn)
                self.touch()
                workers = [t for t in workers if t.is_alive()]
                workers.append(threading.Thread(target=self.handle, args=(conn,), daemon=True))
                workers[-1].start()
            with self.lock:
                quiet = time.monotonic() - self.last
            if not self.persistent and quiet >= self.idle and not self.start_lock.locked():
                why = f"простой {int(quiet)} с"
                break
        self.stop.set()  # и при простое: с этого места backend() сервер не поднимает
        # сервер гасим до закрытия соединений: иначе молчащий поток клиента успел бы отправить запрос в полумёртвый.
        # Идущий запуск (warm в фоне) сперва дождаться: stop он видит за 0,05 с, а без этого его сервер пережил бы нас
        with self.start_lock:
            self.stop_backend()
        self._hang_up(workers)
        for s in self.listeners:
            sel.unregister(s)
            s.close()  # закрываем свою копию; сокет launchd остаётся слушать
        if self.fail and not self.was_up:
            log(f"выход: {why}, код 1 — сервер ни разу не поднялся: {self.fail}")
            return 1
        log(f"выход: {why}")
        return 0
