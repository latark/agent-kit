#!/usr/bin/env python3
"""Сдача отчёта codex-dev (metis-1471): без настоящего запуска Codex отчёт не принимается.

Codex-dev — обёртка на Haiku: 30.11 она дважды сделала работу сама, `codex exec` не вызвала и сдала «готово».
Подключён в шапке роли codex-dev (hooks: Stop — у субагента это SubagentStop — и PreToolUse на SubagentHandback: так
отчёт сдаёт субагент новых версий Claude Code, и после сдачи возвращать поздно).

Что проверяет:
  1. в отчёте есть «сессия Codex: <id>» — id печатает обёртка `pantheon exec codex`;
  2. каждый названный id есть в журнале запусков STATE/codex-dev/runs.jsonl. Его пишет обёртка (executors.note_run):
     Codex идёт с --ephemeral и сам сессию не сохраняет;
  3. id встречался в выводе инструментов этого агента: чужой запуск из журнала не годится.
Не так — выход 2 и что сделать. Отчёт «готово» и «частично» без запуска не отпускается никогда. Без id принимается
только «Статус: заблокировано»: сразу, если `pantheon exec codex` вызывали (Codex недоступен, занят, отказ guard), иначе
после трёх возвратов. Статус — первая строка «Статус: …»: слова ниже по тексту и в цитате не в счёт.
Ход «жду итога …» без «Статус:» — не отчёт, его хук не держит.

Границы: защита от ошибки модели, а не от подделки журнала. Транскрипта нет — пункт 3 и вызов обёртки проверить нечем,
остаётся журнал. Нет и текста отчёта — хук отпускает. Python 3.11+: хуки запускает hooks/python.sh (metis-0571).
Счётчик возвратов — STATE/ctx/codex-stop/<agent_id>. PANTHEON_CODEX_STOP_OFF=1 — выключить; каждое такое
выключение — строка «off» в runs.jsonl (metis-1550).
"""
import json
import os
import re
import sys
import time

HOME = os.path.expanduser("~")
STATE = os.path.realpath(os.environ.get("PANTHEON_STATE") or os.path.join(HOME, ".local", "state", "pantheon"))
RUNS = os.path.join(STATE, "codex-dev", "runs.jsonl")
MAX_RETURNS = 3
HANDBACK = "SubagentHandback"
SESSION = re.compile(r"сессия\s+Codex\W{0,4}:\W{0,4}([A-Za-z0-9][A-Za-z0-9_-]{5,})", re.I)
# строка статуса; жирный шрифт, пункт списка «- » и тире вместо двоеточия допустимы (metis-1554), цитата
# «> Статус: …» и упоминание внутри строки — не статус
STATUS = re.compile(r"^[ \t*]*(?:[-•][ \t]+)?[ \t*]*Статус[ \t*]*[:—–][ \t*]*(\w*)", re.I | re.M)
WAITING = re.compile(r"\W*жду итога\b", re.I)
CALL = re.compile(r"\bpantheon\s+exec\s+codex\b")


def texts(content, kind="text"):
    """Тексты блоков content одного вида; строка — как один текст."""
    if isinstance(content, str):
        return [content]
    if not isinstance(content, list):
        return []
    return [str(x.get("text") or "") for x in content if isinstance(x, dict) and x.get("type") == kind]


class Transcript:
    """Что видно в транскрипте субагента: вызывал ли обёртку, вывод инструментов, последний текст и сданный отчёт."""

    def __init__(self):
        self.called, self.outputs, self.last, self.handed, self.handed_id = False, [], None, None, None

    def add(self, rec):
        content = (rec.get("message") or {}).get("content")
        if rec.get("type") == "assistant":
            said = "\n".join(texts(content))
            self.last = said if said.strip() else self.last
        elif rec.get("type") == "user" and any(t.strip() for t in texts(content)):
            self.handed = None  # новое поручение: прежний сданный отчёт уже не ответ на него
        for x in content if isinstance(content, list) else []:
            if isinstance(x, dict):
                self.block(x)

    def block(self, x):
        inp = x.get("input") if isinstance(x.get("input"), dict) else {}
        if x.get("type") == "tool_use" and x.get("name") == "Bash" and CALL.search(str(inp.get("command") or "")):
            self.called = True
        elif x.get("type") == "tool_use" and x.get("name") == HANDBACK:
            self.handed, self.handed_id = str(inp.get("message") or ""), x.get("id")
        elif x.get("type") == "tool_result":
            self.outputs += texts(x.get("content"))
            if x.get("is_error") and x.get("tool_use_id") == self.handed_id:
                self.handed = None  # сдачу вернул этот же хук


def transcript(ev):
    """Транскрипт субагента или None. transcript_path — главной сессии: из него берём только папку subagents."""
    path = ev.get("agent_transcript_path")
    main, agent = ev.get("transcript_path"), str(ev.get("agent_id") or "")
    if not path and isinstance(main, str) and re.fullmatch(r"[\w-]+", agent):
        path = os.path.join(os.path.splitext(main)[0], "subagents", f"agent-{agent}.jsonl")
    if not isinstance(path, str) or not path:
        return None
    t = Transcript()
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if isinstance(rec, dict):
                    t.add(rec)
    except OSError:
        return None
    return t


def runs():
    """id сессий из журнала запусков; журнала нет — пусто."""
    out = set()
    try:
        with open(RUNS, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if isinstance(rec, dict) and rec.get("session"):
                    out.add(str(rec["session"]))
    except OSError:
        pass
    return out


def problem(report, tr):
    """Почему отчёт не принят, или None."""
    ids = SESSION.findall(report)
    if not ids:
        return "в отчёте нет строки «сессия Codex: <id>»"
    known = runs()
    lost = [i for i in ids if i not in known]
    if lost:
        return f"сессии Codex {', '.join(lost)} нет среди запусков Codex ({RUNS})"
    alien = [i for i in ids if tr is not None and not any(i in o for o in tr.outputs)]
    if alien:
        return f"сессию Codex {', '.join(alien)} запускал не ты: в выводе твоих команд её нет"
    return None


def is_blocked(report):
    """Статус отчёта — первая строка «Статус: …»; «заблокировано» ниже по тексту его не меняет."""
    m = STATUS.search(report)
    return m is not None and m.group(1).casefold() == "заблокировано"


def counter(agent_id, value=None):
    d = os.path.join(STATE, "ctx", "codex-stop")
    p = os.path.join(d, re.sub(r"[^\w-]", "_", agent_id or "none"))
    if value is None:
        try:
            with open(p) as fh:
                return int(fh.read().strip() or 0)
        except (OSError, ValueError):
            return 0
    os.makedirs(d, exist_ok=True)
    with open(p, "w") as fh:
        fh.write(str(value))
    return value


def note_off(ev):
    """Выключатель оставляет след в журнале запусков (metis-1550). Поля session нет: запуском это не считается.
    Не записалось — предупреждение: выключенный хук никого не держит."""
    rec = {"off": "PANTHEON_CODEX_STOP_OFF", "at": time.strftime("%Y-%m-%d %H:%M:%S"),
           "agent": str(ev.get("agent_id") or ev.get("session_id") or "")}
    try:
        os.makedirs(os.path.dirname(RUNS), exist_ok=True)
        fd = os.open(RUNS, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except OSError as e:
        print(f"предупреждение: выключение хука не записано в {RUNS}: {e}", file=sys.stderr)


def main():
    try:
        ev = json.load(sys.stdin)
    except ValueError:
        return 0
    if not isinstance(ev, dict):
        return 0
    if os.environ.get("PANTHEON_CODEX_STOP_OFF") == "1":
        note_off(ev)
        return 0
    tr = transcript(ev)
    if ev.get("tool_name") == HANDBACK:
        report = str((ev.get("tool_input") or {}).get("message") or "")
    else:
        report = (tr.handed if tr else None) or ev.get("last_assistant_message") or (tr.last if tr else None)
        if not isinstance(report, str) or not report.strip():
            return 0  # ни поля, ни транскрипта — проверить нечем, не держим
        if WAITING.match(report) and "Статус:" not in report and not STATUS.search(report):
            return 0
    agent = str(ev.get("agent_id") or ev.get("session_id") or "")
    blocked = is_blocked(report)
    why = problem(report, tr)
    if why is None or (blocked and not SESSION.search(report) and (tr is None or tr.called)):
        counter(agent, 0)
        return 0
    n = counter(agent) + 1
    if blocked and n > MAX_RETURNS:
        counter(agent, 0)
        print(f"Отпускаю «заблокировано» после {MAX_RETURNS} возвратов: {why}. Codex эту задачу не делал.",
              file=sys.stderr)
        return 0
    counter(agent, n)
    print(f"СТОП ({n}): отчёт не принят — {why}. Код пишет Codex, а не ты: запусти `pantheon exec codex --kind <вид> "
          "<worktree> <поручение>` и перенеси в отчёт строку «сессия Codex: <id>» из вывода дословно. Codex недоступен "
          "или запуск невозможен — «Статус: заблокировано» с причиной; «готово» и «частично» без запуска не "
          "принимаются.", file=sys.stderr)
    return 2


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:  # сбой хука не держит исполнителя, но остаётся в журнале
        try:
            os.makedirs(os.path.join(STATE, "logs"), exist_ok=True)
            with open(os.path.join(STATE, "logs", "ctx-hooks.log"), "a") as fh:
                fh.write(f"codex-stop-verify\t{type(e).__name__}: {e}\n")
        except OSError:
            pass
        sys.exit(0)
