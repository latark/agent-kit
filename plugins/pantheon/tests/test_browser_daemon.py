#!/usr/bin/env python3
"""Запуск демона Chrome и причина его сбоя (metis-1730, lib/browser_daemon.py).

Запуск: python3.14 -I plugins/pantheon/tests/test_browser_daemon.py  (код выхода 0 — все прошли)
Всё во временных папках. Демон — настоящий, но поддельный процесс: печатает строки cdp-daemon.mjs и выходит с их кодом;
/health — подделка на месте transport(), сам transport() — на сокете случайного порта. Настоящие демон, порты, браузер и
пароль не трогаются.
"""
import atexit
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import types

ROOT = os.path.realpath(tempfile.mkdtemp(prefix="browser-daemon-test-"))
atexit.register(shutil.rmtree, ROOT, True)
HOME, PAN, STATE = (os.path.join(ROOT, d) for d in ("home", "pantheon", "state"))
for d in (HOME, PAN, STATE):
    os.makedirs(d, exist_ok=True)
for k in list(os.environ):
    if k.startswith(("PANTHEON_", "CLAUDE_CODE_", "XDG_")) or k == "CLAUDECODE":
        del os.environ[k]
NOTIFY = os.path.join(ROOT, "notify.log")
os.environ.update({"HOME": HOME, "PANTHEON_HOME": PAN, "PANTHEON_STATE": STATE, "PANTHEON_NOTIFY_LOG": NOTIFY})
LIB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lib")
sys.path.insert(0, LIB)
import pantheon as P  # noqa: E402

B = P.browser_mod()
RAW = "СЫРОЕ-7731"                             # есть в выводе каждого демона; наружу попасть не должно
results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"  [{detail}]"))


# вывод и код — как у cdp-daemon.mjs (connect, ws.onclose, server.on('error')) и node; имя файла порта в OFF условное:
# называть настоящее в коде запрещает правило cdp guard, а распознавание на него не опирается
OFF = (f"нет /Users/{RAW}/Library/Application Support/Google/Chrome/файл-порта. Откройте в этом браузере "
       "chrome://inspect/#remote-debugging и включите отладку", 1)
DENIED, DENIED2 = ((f"нет доступа ({code}) к /Users/{RAW}/Library/Application Support/Google/Chrome/файл-порта: файл есть, "
                    "но macOS не даёт этому процессу его читать — запустите демон из iTerm", 1) for code in ("EPERM", "EACCES"))
STALE = (f"{RAW}\n127.0.0.1:9334 свободен, подключаюсь к chrome (порт браузера 5) — в браузере нажмите «Разрешить»\n"
         "ws closed — chrome закрыт, отказал в доступе или порт 5 устарел", 1)
BUSY = (f"{RAW}\nпорт 9334 занят (другой процесс) — проверьте lsof -nP -iTCP:9334 или задайте --port", 1)
NODE = (f"node:internal/modules\nError: Cannot find module '/Users/{RAW}/.local/share/pantheon/current/lib/cdp-daemon.mjs'", 1)
ODD = (f"{RAW} что-то новое", 7)
ALREADY = (f"{RAW}\nуже запущен: chrome на 127.0.0.1:9334 — работайте через него", 0)
CODE = ("import os, sys, time; os.write(1, os.fsencode(sys.argv[1]) + b'\\n'); n = int(sys.argv[2]); "
        "time.sleep(60) if n < 0 else sys.exit(n)")


class World:
    """script — (вывод, код; -1 — живёт), health — ответ /health: до запуска None, после — after."""

    def __init__(self):
        self.asked = 0
        self.script, self.after, self.health, self.procs, self.err, self.clock = OFF, None, None, [], None, 0.0

    def popen(self, argv, **kw):
        if self.err:
            raise self.err
        text, code = self.script
        p = subprocess.Popen([sys.executable, "-I", "-c", CODE, text, str(code)], **kw)
        self.procs.append(p)
        self.health = self.after
        return p

    def transport(self, port, method, path, body=None, token=None, timeout=60):
        self.asked += 1
        if callable(self.health):
            return self.health()
        if self.health is None:
            raise ConnectionError("Connection refused")
        return 200, json.dumps({"browser": "chrome", "port": port, "connected": self.health})

    def sleep(self, _s):
        time.sleep(0.02)
        self.clock += 0.02


W = World()


@atexit.register
def stop():
    for p in W.procs:
        if p.poll() is None:
            p.kill()
        p.wait()


TRANSPORT = B.transport
B.transport = W.transport
B.subprocess = types.SimpleNamespace(Popen=W.popen, DEVNULL=subprocess.DEVNULL)
B.time = types.SimpleNamespace(sleep=W.sleep, monotonic=lambda: W.clock, strftime=time.strftime)
START = {"now": time.time()}


def at(sec):
    """«Сейчас» — sec секунд от начала случая. Отметка start-chrome — по настоящим часам, поэтому «позже 10 мин» — 700."""
    os.environ["PANTHEON_NOW"] = str(START["now"] + sec)


def notes():
    try:
        with open(NOTIFY, encoding="utf-8") as fh:
            return fh.read().splitlines()
    except FileNotFoundError:
        return []


def reset(wait=60):
    """Чистое состояние запуска; журнал демона остаётся — он дописывается."""
    shutil.rmtree(B.root(), True)
    if os.path.exists(NOTIFY):
        os.unlink(NOTIFY)
    W.health = W.after = W.err = None
    W.clock = 0.0
    B.START_WAIT = wait
    START["now"] = time.time()
    at(0)


def ensure():
    """Текст сбоя ensure_daemon или None — подключился."""
    try:
        B.ensure_daemon("chrome", "Харон: проверка")
        return None
    except B.Fail as e:
        return str(e)


def health():
    return B.execute({"v": 1, "op": "health", "browser": "chrome"}, None, ())[1]


def outside():
    """Всё, что видят окна и владелец: файлы STATE и уведомления."""
    out = "\n".join(notes())
    for d, _, names in os.walk(STATE):
        for n in names:
            with open(os.path.join(d, n), encoding="utf-8", errors="replace") as fh:
                out += fh.read()
    return out


# --- причина сбоя: сразу, по выводу этого запуска ------------------------------------------------------------------
INSPECT = "chrome://inspect/#remote-debugging"
NO_ACCESS = ("macOS не даёт демону порт отладки Google Chrome",
             "в терминале: node ~/.local/share/pantheon/current/lib/cdp-daemon.mjs chrome")
leaks = []
for name, script, words in (
        ("macOS не даёт читать (EPERM)", DENIED, NO_ACCESS),
        ("macOS не даёт читать (EACCES)", DENIED2, NO_ACCESS),
        ("отладка выключена", OFF, ("Google Chrome закрыт или отладка в нём выключена", INSPECT)),
        ("порт устарел или отказ", STALE, ("отказал в доступе", "устарел", INSPECT)),
        ("порт демона занят", BUSY, ("порт 9334 занят", "lsof -nP -iTCP:9334")),
        ("node не нашёл демон", NODE, ("node не запустил демон", "node --version"))):
    reset()
    W.script = script
    why = ensure() or ""
    check(f"{name}: сбой сразу, причина и действие владельца", all(w in why for w in words) and "не нажал" not in why
          and W.clock < 60, (why, W.clock))
    check(f"{name}: сбой целиком помещается в итог handoff (200 знаков)", 0 < len(why) <= 200, len(why))
    check(f"{name}: уведомление с причиной", len(notes()) == 2 and words[0] in notes()[-1], notes())
    at(5)
    text = health()
    check(f"{name}: health называет причину, время и действие", all(w in text for w in words)
          and "не запущен" in text and f"последняя причина ({P.stamp(START['now'])})" in text, text)
    n = len(W.procs)
    why2 = ensure() or ""
    check(f"{name}: повтор не ждёт 10 мин", len(W.procs) == n + 1 and words[0] in why2, why2)
    check(f"{name}: об одной причине второй раз за 10 мин не уведомляет", len(notes()) == 2, notes())
    at(700)
    ensure()
    check(f"{name}: через 10 мин уведомляет снова", len(notes()) == 4, notes())
    leaks.append(why + why2 + text + outside())

reset()
W.err = FileNotFoundError(2, RAW)
why = ensure() or ""
check("node нет в системе: сбой сразу с причиной", "node не запустил демон" in why and W.clock == 0, why)
leaks.append(why + health() + outside())

reset()
W.script = ODD
why = ensure() or ""
check("незнакомый вывод: «причина не узнана, код 7», где журнал; прошлые причины журнала не в счёт",
      "причина не узнана, код 7" in why and "pantheon-daemon.log" in why and "не нажал" not in why, why)
n = len(W.procs)
again = ensure() or ""
check("причина не узнана: повтор ждёт 10 мин и называет её", len(W.procs) == n and "запуск был" in again
      and "код 7" in again and "Разрешить" not in again, again)
text = health()
check("health: причина не узнана, код", "причина не узнана, код 7" in text, text)
at(700)
ensure()
check("причина не узнана: через 10 мин запуск снова", len(W.procs) == n + 1, len(W.procs))
leaks.append(why + again + text + outside())

with open(B.daemon_log(), encoding="utf-8") as fh:
    log = fh.read()
check("сырой вывод остался в журнале рядом с паролем", RAW in log and "что-то новое" in log, log[-200:])
check("сырого вывода нет в сбое, health, уведомлениях и STATE", not any(RAW in s or "/Users/" in s for s in leaks), leaks)

# --- демон жив ----------------------------------------------------------------------------------------------------
reset(wait=1)
W.script, W.after = ("свободен, подключаюсь", -1), False
why = ensure() or ""
check("жив и ждёт подключения: только здесь догадка про «Разрешить»", "не нажал «Разрешить»" in why, why)
check("жив и ждёт: процесс не тронут", W.procs[-1].poll() is None)

reset(wait=1)
W.script = ("тишина", -1)
why = ensure() or ""
check("жив, но не отвечает: без догадки про «Разрешить»", "порт 9334 не открыл" in why and "Разрешить" not in why, why)

reset()
W.script, W.after = ALREADY, True
why = ensure()
check("код 0 «уже запущен», health отвечает — не сбой", why is None, why)
reset(wait=3)                                  # процесс успевает выйти раньше срока
W.script, W.after = ALREADY, False
why = ensure() or ""
check("код 0, чужой запуск ещё ждёт владельца — ждём, а не сбой «вышел»", "не нажал «Разрешить»" in why
      and W.procs[-1].poll() == 0, why)
reset()
W.script = ALREADY
why = ensure() or ""
check("код 0, но health молчит — сбой с кодом", "код 0" in why, why)

# --- выход после того, как проход перестал следить -----------------------------------------------------------------
reset()
W.script, W.after = ("connected chrome", -1), True
why = ensure()
check("подключился — без сбоя", why is None and "подключён" in health(), why)
W.health = None
text = health()
check("вышел без узнанной строки: health без выдуманной причины", "не запущен" in text and "последняя" not in text, text)
why = ensure() or ""
check("запуск был недавно, причины нет: повтор ждёт, без догадки про «Разрешить»", "запуск был" in why
      and "Разрешить" not in why, why)
with open(B.daemon_log(), "a", encoding="utf-8") as fh:
    fh.write("ws closed — comet закрыт, отказал в доступе или порт 5 устарел\n")
check("строка демона другого браузера в общем журнале — не наша причина", "последняя" not in health(), health())
with open(B.daemon_log(), "a", encoding="utf-8") as fh:
    fh.write(STALE[0] + "\n")
at(300)
text = health()
check("отказ позже 60 с: health берёт причину из журнала", "отказал в доступе" in text, text)
seen = f"последняя причина (замечено {P.stamp(START['now'] + 300)})"
check("причина из журнала: время проверки названо «замечено», а не временем сбоя", seen in text, text)
at(900)
check("повторный health: время то же, когда заметили", seen in health(), health())
n = len(W.procs)
why = ensure()
check("и следующая заявка запускает демон сразу", why is None and len(W.procs) == n + 1, (why, len(W.procs)))
W.health = None
check("удачный запуск причину снимает", "последняя" not in health(), health())


# --- признак «замечено» снимают новый сбой, запуск и ожившие демон (metis-1733) -------------------------------------
def noticed():
    """Причину нашёл last() в журнале: сбой был после того, как проход перестал следить."""
    reset()
    W.script, W.after = ("connected chrome", -1), True
    ensure()
    W.health = None
    with open(B.daemon_log(), "a", encoding="utf-8") as fh:
        fh.write(STALE[0] + "\n")
    health()
    check("причина из журнала: признак стоит", B.DMN.load("chrome").get("seen") is True, B.DMN.load("chrome"))


noticed()
at(120)
W.health = lambda: (200, "{}")                  # порт занят чужим: fail() без запуска
ensure()
W.health = None
text = health()
check("новый сбой снимает «замечено»: время — самого сбоя",
      f"последняя причина ({P.stamp(START['now'] + 120)})" in text, text)

noticed()
W.script, W.after = ("connected chrome", -1), True
ensure()
check("запуск демона снимает признак", not B.DMN.load("chrome").get("seen"), B.DMN.load("chrome"))

noticed()
W.health = True
ensure()
check("демон ожил: признак снят", not B.DMN.load("chrome").get("seen"), B.DMN.load("chrome"))

# --- уведомление о «Разрешить» после исправления -------------------------------------------------------------------
reset()
W.script = OFF
ensure()
B.START_WAIT, W.clock = 1, 0.0
W.script, W.after = ("свободен, подключаюсь", -1), False
ensure()
check("причина исправлена, демон ждёт: владельцу сказано нажать «Разрешить», хотя о запуске промолчали",
      len(notes()) == 3 and "ждёт" in notes()[-1] and "Разрешить" in notes()[-1], notes())

reset()
os.makedirs(B.root())
for bad in ("[]", "{", '{"cause": "x", "t": "y", "told": 1, "offset": "z"}'):
    with open(B.DMN.state_path("chrome"), "w", encoding="utf-8") as fh:
        fh.write(bad)
    text = health()
    check(f"испорченное состояние {bad[:12]!r}: health отвечает", "не запущен" in text, text)
W.script = OFF
why = ensure() or ""
check("испорченное состояние: запуск идёт и причина названа", "выключена" in why, why)

# --- порт занят: зависший процесс, чужой демон ----------------------------------------------------------------------


def hang():
    raise B.DMN.Stuck("timed out")


def answer(code, text):
    return lambda: (code, text)


LSOF = "lsof -nP -iTCP:9334"
HUNG = "порт 9334 занят процессом, который не отвечает"
ALIEN = "порт 9334 занят чужим демоном или процессом"
for name, reply, want in (
        ("процесс молчит", hang, HUNG),
        ("демон другого браузера", answer(200, '{"browser": "comet", "connected": true}'), ALIEN),
        ("ответ без browser", answer(200, '{"connected": true}'), ALIEN),
        ("ответ не JSON", answer(200, RAW), ALIEN),
        ("JSON не объект", answer(200, "[1]"), ALIEN),
        ("код 404", answer(404, RAW), ALIEN)):
    reset()
    W.health, n = reply, len(W.procs)
    why = ensure() or ""
    text = health()
    check(f"{name}: сбой сразу, демон не запускаем", want in why and LSOF in why and len(W.procs) == n
          and W.clock == 0 and len(why) <= 200, why)
    check(f"{name}: health говорит то же, а не «не запущен»", want in text and LSOF in text
          and "не запущен" not in text and "отвечает, браузер" not in text, text)
    check(f"{name}: сырого ответа нет наружу", RAW not in why + text + outside())
    W.health, W.script, W.after = None, ("connected chrome", -1), True
    why = ensure()
    check(f"{name}: порт освободили — следующая заявка запускает сразу", why is None and len(W.procs) == n + 1, why)

reset()
W.health, W.asked = hang, 0
health()
check("молчит: ровно две попытки", W.asked == 2, W.asked)


def once():
    W.health = True
    raise B.DMN.Stuck("timed out")


W.health, n = once, len(W.procs)
why = ensure()
check("один таймаут — не приговор: вторая попытка ответила", why is None and len(W.procs) == n, why)

reset(wait=1)
W.script, W.after = ("свободен, подключаюсь", -1), hang
why = ensure() or ""
check("свой демон жив, порт открыл и молчит: «не отвечает», а не «не открыл» и не «Разрешить»", HUNG in why
      and "Разрешить" not in why, why)
W.health = True
check("ожил — без сбоя", ensure() is None)
W.health = None
check("ожил: прошлая причина снята", "последняя" not in health(), health())


# --- настоящий transport() на сокете случайного порта: что считать «порт занят», а что — «демона нет» --------------
def served(reply):
    """Порт, который на запрос отвечает reply и закрывает связь; None — молчит до конца прогона."""
    srv = socket.create_server(("127.0.0.1", 0))
    held.append(srv)

    def run():
        c, _ = srv.accept()
        held.append(c)
        c.recv(4096)
        if reply is not None:
            c.sendall(reply)
            c.close()
    threading.Thread(target=run, daemon=True).start()
    return srv.getsockname()[1]


def kind(port):
    try:
        return TRANSPORT(port, "GET", "/health", timeout=1)
    except ConnectionError as e:
        return type(e).__name__, str(e)


held = []
got = kind(served(None))
check("transport: принял соединение и молчит — Stuck «timed out»", got[0] == "Stuck" and "timed out" in got[1], got)
got = kind(served(b""))
check("transport: обрыв без ответа — Stuck", got[0] == "Stuck", got)
got = kind(served(RAW.encode() + b"\r\n\r\n"))
check("transport: не HTTP — Stuck, без текста ответа", got[0] == "Stuck" and "7731" not in got[1], got)
got = kind(served(b"HTTP/1.1 200 OK\r\nContent-Length: 9\r\n\r\nok"))
check("transport: оборванное тело — Stuck, а не чужое исключение", got[0] in (200, "Stuck"), got)
got = kind(served(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok"))
check("transport: обычный ответ — как раньше", got == (200, "ok"), got)
# Порт берём через bind и сразу закрываем: на закрытом порту соединение отвергается сразу.
# bind без listen не годится: на macOS такой сокет молчит, и соединение висит до таймаута.
with socket.socket() as probe:
    probe.bind(("127.0.0.1", 0))
    closed_port = probe.getsockname()[1]
got = kind(closed_port)
check("transport: отказ в соединении — прежний ConnectionError", got[0] == "ConnectionError", got)

print(f"\n{sum(results)}/{len(results)} прошли")
sys.exit(0 if all(results) else 1)
