#!/usr/bin/env python3
"""Окно роли встало на запросе разрешения → строка в alerts.md, её видит Зевс (metis-0900, 0874).

PermissionRequest (metis-0874): тревога — вопросом «окно X просит разрешение — <инструмент>: <команда>. Зачем:
<description вызова>. Совет: …»; совет — по маршрутам handoff.route (у действия свой исполнитель — отклонить и передать ему).
Notification permission_prompt того же запроса ждёт DELAY секунд (хук асинхронный) и молчит по общей отметке «раз в
2 минуты»; без PermissionRequest (старый Claude Code) — прежняя строка «ждёт вас: <message>».

Хук Notification с matcher permission_prompt (hooks.json). Claude Code шлёт его, когда окну нужно разрешение
владельца: правка защищённого файла, команда вне правил, окно доверия. Поля события (документация Claude Code,
Notification input): session_id, cwd, hook_event_name = "Notification", message — текст уведомления, title — по
желанию, notification_type — permission_prompt | idle_prompt | auth_success | elicitation_dialog.

Что делает: `pantheon alert --from <окно> "окно <окно> ждёт вас: <message> (с ЧЧ:ММ)"` — без --critical. Строку
alerts.md Зевс получает в сводке новых тревог (ctx.py, hq_news), а карточку владельцу при ожидании дольше 5 мин заводит дежурный (watch.py wait_cards, metis-1122). Время в тексте
нужно потому, что alert() сливает одинаковые строки «ждёт вас» за сутки: второе ожидание того же окна за день иначе
пропало бы. Имя окна — PANTHEON_SESSION, без неё — PANTHEON_ROLE.

Молчит:
  - вне окон ролей (нет PANTHEON_ROLE) и в окне Зевса (PANTHEON_ROLE=hq): туда владелец смотрит сам. Проверку делает
    и оболочка в hooks.json (Python там не запускается), и сам скрипт;
  - на других notification_type (простой окна, вход, диалог MCP);
  - чаще раза в 2 минуты на окно: отметка STATE/ctx/wait-owner/<окно> — время последней тревоги. Отметка из будущего
    (часы ушли назад) окно не продлевает.
После успешного alert хук шлёт `pantheon notify` — уведомление macOS владельцу сразу, щелчок открывает доску; оно идёт
в журнал и бюджет политики уведомлений, но ими не задерживается (lib/notify_now.py, metis-0917). Не доставлено — код
не 0, строка «pantheon notify: код N: причина» в STATE/logs/ctx-hooks.log, хук цел, тревога не повторяется. Срок
отправки (--within NOTIFY_WITHIN) короче срока вызова NOTIFY_LIMIT: зависшая программа не съедает запасной путь и причину; предел «раз в 2 мин на окно» общий с alert (metis-0907).
Запрос субагента окна (в событии agent_id) — «окно X (субагент «тип») …»: окно в claude agents работает, а стоит
его субагент (metis-1183). PermissionRequest на AskUserQuestion / ExitPlanMode — не просьба разрешить команду: тревога «окно ждёт вас: окно ждёт
ответа на вопрос / решения по плану» без полей вызова (metis-0874 С1).
Отметка ставится ДО `pantheon alert`, под блокировкой окна (<окно>.lock) и с O_EXCL — из двух одновременных запросов
тревогу шлёт один; не записать отметку — alert всё равно уходит. Пока alert идёт, в отметке «<время> run <pid>», после
удачи — только время. Второй запрос, заставший «run», ждёт итога (metis-1627): удача — молчит; сбой первого (код не 0,
нет файла, срок ALERT_LIMIT — строка в STATE/logs/ctx-hooks.log, отметка снята) или зависание (хук убит, отметка
осталась) — шлёт тревогу сам. Всё вместе укладывается в срок хука из hooks.json (45 с). Хук всегда выходит с кодом 0
и ничего не печатает в окно.
PANTHEON_NOW — подмена часов для тестов (секунды с эпохи), PANTHEON_WAIT_OWNER_LIMIT — срок alert короче обычного (для
тестов), PANTHEON_STATE — папка состояния.
Python 3.11+: хуки запускает hooks/python.sh (metis-0571).
"""
import contextlib
import fcntl
import importlib.util
import json
import os
import re
import subprocess
import sys
import time

HOME = os.path.expanduser("~")
STATE = os.path.realpath(os.environ.get("PANTHEON_STATE") or os.path.join(HOME, ".local", "state", "pantheon"))
PLUGIN = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
EVERY = 120  # секунд между тревогами одного окна
MSG_MAX = 200
CMD_MAX = 300   # команда в вопросе Зевсу (PermissionRequest)
WHY_MAX = 160
DELAY = 3.0     # Notification ждёт, чтобы богатая тревога PermissionRequest легла первой
ALERT_LIMIT = 15.0   # срок pantheon alert: второй запрос должен успеть дождаться сбоя первого и послать тревогу сам
NOTIFY_LIMIT = 8
NOTIFY_WITHIN = 6    # общий срок отправки и учёта внутри notify: меньше NOTIFY_LIMIT, иначе причина сбоя не дойдёт (0917)
OURS, WAIT, DONE = "ours", "wait", "done"   # итог claim: тревога наша; идёт чужой alert; тревога уже ушла
QUIET_ROLES = {"hq"}
# инструменты-вопросы: PermissionRequest приходит и на них, но это не просьба разрешить команду
ASK_TOOLS = {"AskUserQuestion": "окно ждёт ответа на вопрос", "ExitPlanMode": "окно ждёт решения по плану"}


def now():
    try:
        return float(os.environ.get("PANTHEON_NOW") or time.time())
    except ValueError:
        return time.time()


def log(text):
    try:
        os.makedirs(os.path.join(STATE, "logs"), exist_ok=True)
        with open(os.path.join(STATE, "logs", "ctx-hooks.log"), "a", encoding="utf-8") as fh:
            fh.write(f"wait-owner\t{text}\n")
    except OSError:
        pass


def mark_path(name):
    return os.path.join(STATE, "ctx", "wait-owner", re.sub(r"[^\w.-]", "_", name)[:80] or "none")


def recent(name, t):
    try:
        last = float(open(mark_path(name)).read().split()[0])
    except (OSError, ValueError, IndexError):
        return False
    return last <= t < last + EVERY


def limit():
    try:
        return max(0.1, min(ALERT_LIMIT, float(os.environ.get("PANTHEON_WAIT_OWNER_LIMIT") or ALERT_LIMIT)))
    except ValueError:
        return ALERT_LIMIT


def running(name):
    """Отметка — «alert идёт», и он не завис. Возраст — по mtime: хук первого запроса могли убить посреди alert."""
    p = mark_path(name)
    try:
        return " run " in open(p).read() and abs(time.time() - os.stat(p).st_mtime) < limit() + 1
    except OSError:
        return False


@contextlib.contextmanager
def locked(name):
    with open(mark_path(name) + ".lock", "a") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        yield


def claim(name, t):
    """Занять отметку окна: OURS — тревогу слать нам, WAIT — её сейчас шлёт другой запрос, DONE — уже ушла. Проверка и
    запись идут под блокировкой окна, отметка создаётся O_EXCL (протухшая и зависшая удаляются): из двух одновременных
    запросов тревогу шлёт один. Отметку не записать (STATE недоступен) — OURS: лучше повтор, чем молчание (metis-1259)."""
    p = mark_path(name)
    try:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with locked(name):
            if recent(name, t):
                if running(name):
                    return WAIT
                if " run " not in open(p).read():
                    return DONE
            with contextlib.suppress(FileNotFoundError):
                os.unlink(p)
            with os.fdopen(os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as fh:
                fh.write(f"{t} run {os.getpid()}")
    except OSError as e:
        log(f"{name}\tотметка не пишется: {type(e).__name__}: {e}")
        return DONE if recent(name, t) and not running(name) else OURS
    return OURS


def settle(name, ok):
    """Итог своего alert: удача — в отметке только время, сбой — отметки нет. Чужую отметку не трогает."""
    p = mark_path(name)
    with contextlib.suppress(OSError), locked(name):
        text = open(p).read()
        if not text.endswith(f" run {os.getpid()}"):
            return
        if not ok:
            os.unlink(p)
            return
        with open(p, "w") as fh:
            fh.write(text.split()[0])


def our_turn(name):
    """True — слать тревогу нам. Идёт чужой alert — ждём его итога: он может упасть или зависнуть (metis-1627)."""
    while (got := claim(name, now())) == WAIT:
        time.sleep(0.2)
    return got == OURS


def pantheon(name, limit_s, cmd, *args):
    """`pantheon <cmd> …` → True при коде 0; сбой запуска, срок и другой код — строка в журнал и False."""
    try:
        r = subprocess.run([os.path.join(PLUGIN, "bin", "pantheon"), cmd, *args],
                           capture_output=True, text=True, timeout=limit_s)
    except (OSError, subprocess.SubprocessError) as e:
        log(f"{name}\tpantheon {cmd}: {type(e).__name__}: {e}")
        return False
    if r.returncode != 0:
        tail = (r.stderr or r.stdout or "").strip().splitlines()[-1:] or [""]
        log(f"{name}\tpantheon {cmd}: код {r.returncode}: {tail[0][:200]}")
    return r.returncode == 0


def flat(v, n):
    return " ".join(str(v or "").split())[:n]


def lib(name):
    spec = importlib.util.spec_from_file_location(f"pantheon_{name}_wait", os.path.join(PLUGIN, "lib", f"{name}.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def quoted(v, n):
    """Текст роли в вопрос Зевсу: секреты скрыты (denials.scrub), кавычки «» роли убраны — поле «Совет:» внутри
    кавычек не подделать (находка проверки безопасности 15.11). Сбой scrub — заглушка, а не сырой текст."""
    try:
        t = lib("denials").scrub(v, n)
    except Exception:  # noqa: BLE001 — без scrub сырой текст в тревогу не идёт
        t = "‹не показано›" if str(v or "").strip() else ""
    t = re.sub(r"(?i)(совет|зачем)\s*:", r"\1 —", t.replace("«", '"').replace("»", '"'))   # поля вопроса — только наши
    return f"«{t}»" if t else ""


def advice(cmd):
    """Совет Зевсу по маршрутам отказа (lib/handoff.py): у действия есть свой исполнитель — отклонить и передать ему;
    иначе — смотреть команду. Сбой загрузки — общий совет: подсказка не должна ломать тревогу."""
    try:
        key, who, _, _ = lib("handoff").route(cmd)
    except Exception:  # noqa: BLE001 — любой сбой разбора даёт общий совет
        key, who = "ask", ""
    if key != "ask":
        return f"отклонить — это делает {who}, роли передать туда"
    return "разрешить, если команда читает или пишет только в worktree роли; иначе отклонить"


def question(ev):
    """PermissionRequest (metis-0874): что просит окно — инструмент и команда, зачем — описание вызова, и совет."""
    tool = flat(ev.get("tool_name"), 60) or "инструмент"
    ti = ev.get("tool_input") if isinstance(ev.get("tool_input"), dict) else {}
    raw = ti.get("command") or ti.get("file_path") or ti.get("path") or ti.get("url")
    keys = sorted(k for k in map(str, ti) if re.fullmatch(r"[A-Za-z0-9_.-]{1,40}", k))   # имена полей — не текст роли
    cmd = quoted(raw, CMD_MAX) if raw else "поля: " + (", ".join(keys)[:CMD_MAX] or "нет")
    why = quoted(ti.get("description") or ti.get("prompt"), WHY_MAX) or "окно не сказало"
    return f"{quoted(tool, 60)}: {cmd}. Зачем: {why}. Совет: {advice(tool + ' ' + str(raw or ''))}"


def main():
    try:
        ev = json.load(sys.stdin)
    except ValueError:
        return 0
    if not isinstance(ev, dict):
        return 0
    kind = ev.get("hook_event_name")
    if kind != "PermissionRequest" and ev.get("notification_type") != "permission_prompt":
        return 0
    role = (os.environ.get("PANTHEON_ROLE") or "").strip()
    if not role or role in QUIET_ROLES:
        return 0
    name = " ".join((os.environ.get("PANTHEON_SESSION") or role).split())[:60]
    if kind != "PermissionRequest":   # хук асинхронный: даём PermissionRequest того же запроса лечь первым
        with contextlib.suppress(ValueError):
            time.sleep(min(10.0, float(os.environ.get("PANTHEON_WAIT_OWNER_DELAY") or DELAY)))
    t = now()
    # отметка — сразу и ДО alert (metis-0874 Д2, metis-1259): повтор, пока alert идёт, видит её и ждёт итога
    if not our_turn(name):
        return 0
    # metis-1183: запрос субагента окна (в событии agent_id и agent_type) — так и сказать: окно в claude agents
    # числится работающим, и без этой пометки владелец ищет запрос не там
    sub = flat(ev.get("agent_type"), 40) if ev.get("agent_id") else ""
    who = f"{name} (субагент {quoted(sub, 40) or 'без имени'})" if ev.get("agent_id") else name
    if kind == "PermissionRequest" and ev.get("tool_name") in ASK_TOOLS:   # вопрос владельцу, а не команда (metis-0874 С1)
        msg = ASK_TOOLS[ev["tool_name"]]
        text = f"окно {who} ждёт вас: {msg} (с {time.strftime('%H:%M', time.localtime(t))})"
    elif kind == "PermissionRequest":
        msg = question(ev)
        text = f"окно {who} просит разрешение — {msg} (с {time.strftime('%H:%M', time.localtime(t))}; ответить — в окне)"
    else:
        msg = flat(ev.get("message") or ev.get("title") or "запрос разрешения", MSG_MAX)
        text = f"окно {who} ждёт вас: {msg} (с {time.strftime('%H:%M', time.localtime(t))})"
    ok = False
    try:
        ok = pantheon(name, limit(), "alert", "--from", name, text)
    finally:   # сбой alert снимает отметку: ждущий или следующий запрос попробует снова
        settle(name, ok)
    # уведомление macOS тем же путём, что у Пантеона (щелчок открывает доску); сбой его — в журнал, хук цел (metis-0907)
    if ok:
        pantheon(name, NOTIFY_LIMIT, "notify", "--within", str(NOTIFY_WITHIN), "--title", "Окно ждёт вас",
                 "--group", f"wait-owner-{name}", f"{who}: {msg}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:  # сбой хука не мешает окну, но остаётся в журнале
        log(f"{type(e).__name__}: {e}")
        sys.exit(0)
