#!/usr/bin/env python3
"""tg-taint: сессия, в контекст которой попал сырой текст Telegram, дальше действует наружу только с вашего «да»
(metis-0083, guard 0.5.6). Защита от внедрённых указаний из чатов: переписку пишут чужие люди.

Один скрипт на три события (hooks/hooks.json):
  PostToolUse (Bash, Read, Grep; событие приходит только при успехе) — ставит флаг
      <HOME>/.local/state/tg-taint/<session_id>, если сырой текст действительно попал в контекст:
      * Bash: tg_read.py history|search|unread|context|posts|download с выгрузкой в stdout (`-o -`). Без -o и с
        `-o ФАЙЛ` скрипт пишет выгрузку в файл, а в stdout — только путь и сводку: это не флаг. `posts --quota`,
        status, chats, folders, topics, find, split, verify, forms — тоже не флаг;
      * Bash: в выводе — шапка выгрузки tg_read («Переписка — строго между строками «<<<TG-…») со случайным кодом;
        учебный код тестов tg-read (0123456789ab, aaaaaaaaaaaa) — не выгрузка (synthetic_code, metis-1602);
      * Bash: команда чтения (cat, head, sed, grep, less, strings, python…) с путём выгрузки в словах;
      * Read: файл выгрузки (папка tg-read во временной папке; путь из -o, --files-dir, split --out-dir этой сессии
        и части split рядом с выгрузкой; папка заявок pantheon read — READ_DUMPS, и при частичном чтении) или файл,
        в тексте которого шапка выгрузки;
      * Grep: только режим content (files_with_matches и count показывают имена и числа, а не текст) по выгрузкам.
      Субагент tg-reader (agent_type tg-reader) флаг не ставит: он и есть способ читать без заражения — у него только
      Read, Grep и Glob. Пути из -o, --files-dir и --out-dir запоминаются в <session_id>.dumps рядом с флагом.
  PreToolUse — пока флаг стоит, ask с причиной на действия наружу и записи в долговременные места (ask_reason);
      чтение и пересказ — без вопросов. В режиме bypassPermissions вместо ask — deny: по документации Claude Code
      этот режим отключает запросы разрешения, а вопрос хука в списке исключений не назван. Отказ guard.py (deny)
      важнее: Claude Code сводит решения всех хуков PreToolUse как deny > defer > ask > allow.
  UserPromptSubmit — снимает флаг на вашем сообщении. Уведомление фоновой задачи («<task-notification>»), сообщение
      другой сессии («Another Claude session sent a message»), поручение Пантеона («[Пантеон: …]»), сообщение канала
      («<channel»), субагент, claude -p и SDK (CLAUDE_CODE_ENTRYPOINT sdk…), пустой промпт флаг не снимают.
      Поле source события (Claude Code 2.1.29x): снимает только "user" или его отсутствие; system, sdk, loop_wakeup,
      schedule_wakeup, poll_event (пробуждение, /loop, задача по времени, SDK) не снимают — как журнал owner-log
      pantheon. Поля origin.kind и promptSource, если Claude Code начнёт передавать их хуку, учитываются тоже.

Сбой: PreToolUse — выход 2 (действие остановлено, как у guard), в hooks.json — onFailure: block. PostToolUse — если
в событии упоминается tg-read, флаг ставится (лучше лишний вопрос, чем пропуск), выход 0. UserPromptSubmit — выход 0
и флаг остаётся: код 2 заблокировал бы ваше сообщение. Каждый сбой — строка в
~/.local/state/pantheon/logs/guard-failures.log. Выключить: GUARD_OFF=tg-taint.

Модель угроз — как у guard (README, SEC-27): ловит обычный путь агента, а не намеренный обход. Не видит, что делает
программа изнутри (python script.py), запись Bash'ем мимо простых шаблонов, сеть мимо списка команд.
Шаблоны — строки для re.search (модуль re кэширует их сам).

Этот файл — короткий вход (metis-0605): скрипт компилируется на каждый вызов, поэтому правила — модуль taint_rules.py
рядом, он грузится из __pycache__. Правила не загрузились или сломаны — тот же сбой, что выше: PreToolUse — код 2;
PostToolUse — флаг, если на вызове виден след Telegram (tg_read, шапка выгрузки, папка заявок pantheon read или у
сессии есть пути выгрузок); UserPromptSubmit — код 0, флаг остаётся.
"""
import hashlib
import json
import os
import re
import signal
import sys
import time

DEADLINE = 8          # с, раньше таймаута хука 10 с; сюда входит и загрузка правил
# след Telegram на вызове, который правила не смогли проверить (не загрузились или упали): ставим флаг с запасом
FAILED_TRACE_RX = r"tg[-_]read|<<<TG-|pantheon/read"


def configure():
    """Контекст вызова (metis-0330): HOME и пути от него, выключатель OFF (GUARD_OFF) — из os.environ, здесь, а не в
    строках модуля. Зовётся при загрузке (последней строкой файла) и заново, когда процесс судит событие другого
    вызова с другим окружением (guard.set_context, демон хуков); загруженные правила настраиваются тем же вызовом."""
    global HOME, OFF, STATE, FAIL_LOG
    HOME = os.path.expanduser("~")
    OFF = {r.strip() for r in os.environ.get("GUARD_OFF", "").split(",") if r.strip()}
    STATE = os.path.join(HOME, ".local", "state", "tg-taint")
    FAIL_LOG = os.path.join(HOME, ".local", "state", "pantheon", "logs", "guard-failures.log")
    loaded = sys.modules.get("taint_rules")
    if loaded is not None:
        loaded.configure()


def _rules():
    """Модуль правил из папки этого файла (python -I её в sys.path не кладёт)."""
    here = os.path.dirname(os.path.realpath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)
    import taint_rules
    return taint_rules


def owner_prompt(event):
    """Для owner_copy.py: сообщение ли это владельца (правила — taint_rules.owner_prompt)."""
    return _rules().owner_prompt(event)


class TaintFailure(Exception):
    pass


def log_failure(where, e):
    """Строка в журнал сбоев guard: время, «taint», событие, тип ошибки. Текста событий нет."""
    try:
        os.makedirs(os.path.dirname(FAIL_LOG), exist_ok=True)
        with open(FAIL_LOG, "a", encoding="utf-8") as fh:
            fh.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S')}\ttaint\t{where}\t{type(e).__name__}\n")
    except Exception:
        pass


def _flag_on_failure(raw):
    """Флаг после сбоя проверки PostToolUse. Без правил: имя файла и запись — те же, что taint_rules.session_key и
    set_flag (тест test_taint сверяет)."""
    sid = json.loads(raw).get("session_id")
    if not isinstance(sid, str) or not sid:
        return
    if not re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_.-]{0,127}", sid) or ".." in sid:
        sid = "h-" + hashlib.sha256(sid.encode("utf-8", "replace")).hexdigest()[:32]
    if not (re.search(FAILED_TRACE_RX, raw) or os.path.exists(os.path.join(STATE, sid + ".dumps"))):
        return
    os.makedirs(STATE, mode=0o700, exist_ok=True)
    path = os.path.join(STATE, sid)
    tmp = f"{path}.tmp{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump({"since": time.strftime("%Y-%m-%d %H:%M"),
                   "source": "сбой проверки tg-taint на вызове со следом Telegram"}, fh, ensure_ascii=False)
    os.replace(tmp, path)


def _out_of_time(signum, frame):
    raise TaintFailure(f"tg-taint: проверка не уложилась в {DEADLINE} с")


def _stop_timer():
    if hasattr(signal, "setitimer"):
        signal.setitimer(signal.ITIMER_REAL, 0)


def run_hook():
    """Вход хука. Не возвращается: os._exit с кодом по событию (шапка модуля, «Сбой»)."""
    code, raw, name = 0, "", None
    try:
        if hasattr(signal, "setitimer"):
            signal.signal(signal.SIGALRM, _out_of_time)
            signal.setitimer(signal.ITIMER_REAL, DEADLINE)
        raw = sys.stdin.read()
        try:
            event = json.loads(raw)
        except ValueError:
            event = None
        name = event.get("hook_event_name") if isinstance(event, dict) else None
        if not isinstance(name, str):
            raise TaintFailure("tg-taint: событие хука не разобрать")
        if "tg-taint" not in OFF:
            out = _rules().handle(event)
            if out:
                sys.stdout.write(json.dumps(out, ensure_ascii=False) + "\n")
        _stop_timer()
        sys.stdout.flush()
    except BaseException as e:  # любой сбой — по правилу события, а не молча
        try:
            _stop_timer()
            log_failure(name or "event", e)
            if name in ("UserPromptSubmit", "PostToolUse"):
                code = 0  # код 2 на UserPromptSubmit заблокировал бы сообщение владельца
                if name == "PostToolUse":
                    try:
                        _flag_on_failure(raw)
                    except Exception:
                        pass
            else:
                code = 2
                sys.stderr.write(f"guard: сбой проверки tg-taint ({type(e).__name__}) — действие остановлено. "
                                 "Повтори проще или сообщи координатору.\n")
                sys.stderr.flush()
        finally:
            os._exit(code)
    os._exit(code)


configure()  # контекст вызова — при загрузке; заново — guard.set_context

if __name__ == "__main__":
    run_hook()
