"""Запуск демона Chrome для Харона и причина сбоя запуска (metis-1730).

30.12 владелец дважды получил «не нажал «Разрешить»?» через 60 с, а демон к тому времени давно вышел сам: отладка в
браузере была выключена или порт устарел. Поэтому проход следит за процессом: вышел — сбой сразу, с причиной.
Демону из launchd macOS не даёт читать файл порта браузера: тогда демон сам берёт порт у слушающего сокета браузера
(socketPort, ответ владельца 02.01.2027). denied — и это не вышло: портов несколько или lsof не ответил.

Причина — только из списка CAUSES, по узнанным строкам вывода демона (PATTERNS — тексты connect() и server.on('error')
в lib/cdp-daemon.mjs) и коду выхода. Журнал демона дописывается и один на оба браузера, поэтому читается с
места, где он кончался перед запуском (offset). Наружу — в сбой, health, уведомление и STATE/browser — идут только тексты
отсюда: сырой вывод остаётся в журнале рядом с паролем, окнам он закрыт (O1). Незнакомый вывод — «причина не узнана».

Состояние — STATE/browser/daemon-<браузер>.json: offset, cause, code, t последнего сбоя, seen — причину нашёл в журнале
last(), и t — время, когда её заметили, а не время сбоя (metis-1733), и told — когда о какой причине
сказали владельцу (об одной — не чаще START_COOLDOWN). Отметка start-<браузер> держит повтор START_COOLDOWN, но после
узнанной причины она снимается: владелец исправил — следующая заявка запускает демон сразу.

Порт проверяет probe(): отказ в соединении — демона нет; таймаут, обрыв или не HTTP дважды подряд — порт держит процесс,
который не отвечает (hung); ответ не нашего вида или другого браузера — чужой процесс (busy). На занятом порту новый демон
не запускаем: он повис бы в своей проверке порта (fetch без срока). Чужой процесс не трогаем — решает владелец.
Модуль грузит lib/browser.py (bind — его глобальные имена), как captcha.py.
"""
import contextlib
import http.client
import json
import os
import re
import shutil

B = None                                      # globals() lib/browser.py — ставит bind
TAIL = 64 * 1024                              # сколько конца журнала смотреть
LOG_NAME = "~/.config/cdp-daemon/pantheon-daemon.log"
INSPECT = "chrome://inspect/#remote-debugging"
# причина → (что случилось, что сделать владельцу); {app}, {browser}, {port}, {code} — наши значения, не вывод демона
CAUSES = {
    # вместе со словами сбоя — до 200 знаков (итог handoff)
    "denied": ("macOS не даёт демону порт отладки {app}, сам он его не нашёл",
               "запустите в терминале: node ~/.local/share/pantheon/current/lib/cdp-daemon.mjs {browser}"),
    "off": ("{app} закрыт или отладка в нём выключена",
            "запустите {app} и включите отладку: " + INSPECT),
    "stale": ("{app} закрыт, отказал в доступе или порт отладки устарел",
              "запустите {app}, на " + INSPECT + " перевключите отладку, затем «Разрешить»"),
    "hung": ("порт {port} занят процессом, который не отвечает",
             "посмотрите, кто это: lsof -nP -iTCP:{port}; завершать ли его — решать вам"),
    "busy": ("порт {port} занят чужим демоном или процессом",
             "посмотрите, кто это: lsof -nP -iTCP:{port}; завершать ли его — решать вам"),
    "node": ("node не запустил демон",
             "проверьте в терминале node --version (нужен 22+); нет его — brew install node"),
    "silent": ("процесс демона жив, но порт {port} не открыл",
               "посмотрите журнал " + LOG_NAME),
    "unknown": ("демон вышел сам, причина не узнана, {code}",
                "посмотрите конец журнала " + LOG_NAME),
}
KNOWN = frozenset(("denied", "off", "stale", "hung", "busy", "node"))   # после них повтор не ждёт START_COOLDOWN
PATTERNS = (
    ("denied", r"^нет доступа \((?:EPERM|EACCES)\) к /"),
    ("off", r"^нет /.*\. Откройте в этом браузере .* включите отладку"),
    ("stale", r"^ws closed — {browser} закрыт, отказал в доступе или порт "),
    ("busy", r"^порт \d+ занят \("),
    ("node", r"^dyld\[\d+\]: |^Error: Cannot find module .*cdp-daemon\.mjs|^ReferenceError: WebSocket is not defined"),
)


class Stuck(ConnectionError):
    """Порт занят, но ответа HTTP нет: таймаут, обрыв или не HTTP."""


def bind(browser_globals):
    global B
    B = browser_globals


def no_answer(reason):
    """Ошибка запроса к демону → ConnectionError; порт занят, а ответа нет — Stuck."""
    if isinstance(reason, (TimeoutError, ConnectionResetError, ConnectionAbortedError, BrokenPipeError)):
        return Stuck(str(reason))
    if isinstance(reason, http.client.HTTPException):
        return Stuck(f"ответ не HTTP ({type(reason).__name__})")      # текст ответа чужого процесса не повторяем
    return ConnectionError(str(reason))


def probe(browser):
    """Кто на порту демона → (причина, ответ /health): (None, dict) — наш демон, (None, None) — порт свободен,
    ("hung" | "busy", None) — занят. Один таймаут под нагрузкой Mac — не приговор, поэтому вторая попытка."""
    for final in (False, True):
        try:
            code, text = B["transport"](B["BROWSERS"][browser], "GET", "/health", timeout=5)
            break
        except Stuck:
            if final:
                return "hung", None
        except ConnectionError:
            return None, None
    try:
        st = json.loads(text) if code == 200 else None
    except ValueError:
        st = None
    return (None, st) if isinstance(st, dict) and st.get("browser") == browser else ("busy", None)


def state_path(browser):
    return B["root"](f"daemon-{browser}.json")


def load(browser):
    """Состояние запуска; нет файла или он не того вида — пустое."""
    try:
        with open(state_path(browser), encoding="utf-8") as fh:
            st = json.load(fh)
    except (OSError, ValueError):
        return {}
    return st if isinstance(st, dict) else {}


def save(browser, st):
    B["P"].write_json(state_path(browser), st)


def describe(browser, cause, code=None):
    """(причина, действие владельца) — только тексты CAUSES."""
    how = "код неизвестен" if not isinstance(code, int) else f"сигнал {-code}" if code < 0 else f"код {code}"
    vals = {"app": B["CAP"].APPS[browser], "browser": browser, "port": B["BROWSERS"][browser], "code": how}
    return tuple(s.format(**vals) for s in CAUSES[cause])


def from_log(browser, offset):
    """Узнанная причина в журнале после offset или None. Сам текст журнала отсюда не выходит."""
    if not isinstance(offset, int) or offset < 0:
        return None
    try:
        with open(B["daemon_log"](), "rb") as fh:
            size = fh.seek(0, os.SEEK_END)
            fh.seek(max(offset, size - TAIL))
            text = fh.read(TAIL).decode("utf-8", "replace")
    except OSError:
        return None
    for line in reversed(text.splitlines()):
        for cause, pat in PATTERNS:
            if re.search(pat.replace("{browser}", re.escape(browser)), line):
                return cause
    return None


def last(browser):
    """Состояние с причиной последнего сбоя: записанной или найденной в журнале после последнего запуска — демон мог
    выйти, когда проход за ним уже не следил (владелец отказал позже 60 с, Chrome закрыт)."""
    st = load(browser)
    if st.get("cause") in CAUSES:
        return st
    cause = from_log(browser, st.get("offset"))
    if cause:
        st.update(cause=cause, code=None, t=B["P"].now(), seen=True)
        save(browser, st)
    return st


def down_text(browser, cause=None):
    """Ответ health, когда демон не отвечает; cause — порт сейчас занят (probe)."""
    if cause:
        why, do = describe(browser, cause)
        return f"{browser}: {why}. Владельцу: {do}"
    st = last(browser)
    if st.get("cause") not in CAUSES:
        return f"{browser}: демон не запущен (запустится при первой заявке open/read; владельцу — «Разрешить»)"
    why, do = describe(browser, st["cause"], st.get("code"))
    t = st.get("t")
    when = B["P"].stamp(t) if isinstance(t, (int, float)) else "время неизвестно"
    if st.get("seen"):                            # журнал без времени: t — когда заметили, а не когда случилось
        when = f"замечено {when}"
    return f"{browser}: демон не запущен; последняя причина ({when}): {why}. Владельцу: {do}"


def tell(browser, key, text):
    """Уведомление владельцу; с тем же key — не чаще START_COOLDOWN. True — отправлено."""
    st, now = load(browser), B["P"].now()
    told = st.get("told") if isinstance(st.get("told"), dict) else {}
    t = told.get(key)
    if isinstance(t, (int, float)) and 0 <= now - t < B["START_COOLDOWN"]:
        return False
    st["told"] = {**told, key: now}
    save(browser, st)
    B["notify_owner"](text)
    return True


def fail(browser, cause, code=None):
    """Записать причину, сказать владельцу и поднять Fail."""
    st = load(browser)
    st.update(cause=cause, code=code, t=B["P"].now(), seen=False)
    save(browser, st)
    if cause in KNOWN:
        with contextlib.suppress(OSError):
            os.unlink(B["root"](f"start-{browser}"))
    why, do = describe(browser, cause, code)
    tell(browser, cause, f"Демон {browser} не запустился: {why}. {do[:1].upper()}{do[1:]}.")
    again = "" if cause in KNOWN else f". Повтор после {B['START_COOLDOWN'] // 60} мин"
    raise B["Fail"](f"демон {browser}: {why}. Владельцу: {do}{again}")


def cooldown(browser, mark):
    """Запуск был меньше START_COOLDOWN назад, а причина его сбоя не узнана — сбой без нового запуска."""
    try:
        t = os.stat(mark).st_mtime
    except OSError:
        return
    if B["P"].now() - t >= B["START_COOLDOWN"]:
        return
    st = last(browser)
    if st.get("cause") in KNOWN:
        return
    why = f": {describe(browser, st['cause'], st.get('code'))[0]}" if st.get("cause") in CAUSES else " не отвечает"
    raise B["Fail"](f"демон {browser}{why}; запуск был {B['P'].stamp(t)}, повтор после "
                    f"{B['START_COOLDOWN'] // 60} мин. Владельцу: журнал {LOG_NAME}")


def spawn(browser):
    """Запустить демон, вывод — в его журнал. Место журнала до запуска — в состояние."""
    env = B["O"]().pass_env()
    node = shutil.which("node", path=env.get("PATH")) or "node"
    with contextlib.suppress(FileNotFoundError):
        os.unlink(B["root"]("daemon.log"))        # прежнее место (до круга 2 metis-0760) — окна его читают
    os.makedirs(os.path.dirname(B["daemon_log"]()), mode=0o700, exist_ok=True)
    sub = B["subprocess"]
    with open(B["daemon_log"](), "a", encoding="utf-8") as log:
        st = load(browser)
        st.update(offset=os.fstat(log.fileno()).st_size, cause=None, code=None, t=None, seen=False)
        save(browser, st)
        try:
            return sub.Popen([node, B["daemon_path"](), browser], stdin=sub.DEVNULL, stdout=log, stderr=log, env=env,
                             start_new_session=True)
        except OSError:
            pass
    return fail(browser, "node")


def settled(browser):
    """Демон отвечает: прошлая причина больше не верна, журнал до этого места — тоже."""
    st = load(browser)
    if st.get("cause"):
        try:
            size = os.stat(B["daemon_log"]()).st_size
        except OSError:
            size = 0
        st.update(offset=size, cause=None, code=None, t=None, seen=False)
        save(browser, st)


def ensure(browser, why):
    """Демон отвечает и браузер подключён; нет — уведомить владельца, запустить демон и следить за его процессом."""
    cause, st = probe(browser)
    if cause:
        fail(browser, cause)
    if st and st.get("connected"):
        settled(browser)
        return
    if st is not None:
        raise B["Fail"](f"демон {browser} запущен, но к браузеру не подключён — владелец: «Разрешить» в {browser} или "
                        "перезапуск демона")
    mark = B["root"](f"start-{browser}")
    cooldown(browser, mark)
    os.makedirs(B["root"](), exist_ok=True)
    with open(mark, "w", encoding="utf-8") as fh:
        fh.write(B["P"].stamp() + "\n")
    allow = f"нажмите «Разрешить удалённую отладку» в {browser}."
    asked = tell(browser, "start", f"{why}. Запускаю демон {browser} — {allow}")
    proc = spawn(browser)
    deadline = B["time"].monotonic() + B["START_WAIT"]
    while B["time"].monotonic() < deadline:
        code = proc.poll()                        # до health: выход с кодом 0 — «уже запущен», его демон ответит
        cause, st = probe(browser)
        if st and st.get("connected"):
            return
        if code is not None and (code != 0 or (st is None and cause is None)):
            fail(browser, from_log(browser, load(browser).get("offset")) or cause or "unknown", code)
        if st is not None and not asked:          # о запуске промолчали (был недавно), а теперь ждут владельца
            asked = tell(browser, "wait", f"{why}. Демон {browser} ждёт — {allow}") or True
        B["time"].sleep(1)
    if st is None:
        fail(browser, cause or "silent")
    raise B["Fail"](f"демон {browser} за {B['START_WAIT']} с не подключился — владелец не нажал «Разрешить»? Демон ждёт: "
                    f"нажмите «Разрешить» в {browser} и повторите заявку")
