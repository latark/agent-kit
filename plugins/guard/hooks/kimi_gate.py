#!/usr/bin/env python3
"""kimi_gate.py — переходник: проверки guard в вольных сессиях Kimi Code (CLI `kimi`, MoonshotAI/kimi-code).

Своих правил здесь нет. Событие Kimi (stdin, JSON) переводится в событие Claude Code и идёт через те же обработчики,
что записаны в hooks.json этого плагина; выбор обработчиков, запуск и сведение ответов — из codex_gate.py. Подключается
записями [[hooks]] в config.toml Kimi (README, «Вольные сессии Kimi Code»).

Сверено по исходникам kimi-code, коммит af71c229be152c031ebbf62ff019968359821947 (CLI 2.11.1, agent-core-v2):
  - имена: snake_case, tool_name и tool_input; agent_id — «main» или id субагента (вызовы субагентов хук видит);
  - PreToolUse идёт до проверки разрешений, поэтому отказ действует и с --yolo, и с --auto;
  - отказ — код 2, причина в stderr; решения «спросить» нет; другой код, падение, таймаут — действие ПРОПУСКАЕТСЯ.

Перевод:
  Bash                    — как есть; tool_input.cwd (другая папка вызова) — строкой `cd` перед командой;
  Write, Edit             — поле path → file_path (от cwd, `~` раскрыт); Write с mode=append — текст файла после
                            дописывания; Edit файла с концами строк CRLF — куски тоже с CRLF, как их пишет Kimi;
  Read, ReadMediaFile     → Read;  Grep, Glob — как есть;  FetchURL → WebFetch;
  Agent, AgentSwarm       → Agent;  остальные имена — как есть.
PreToolUse: «ask» обработчика — отказ; непонятное событие, незнакомый инструмент со строкой команды, любой сбой и
таймаут — отказ (код 2). Переходник укладывается в свой срок ALARM, меньший таймаута записи, и сам отвечает кодом 2.
PostToolUse и UserPromptSubmit только ставят и снимают метку tg-taint и не отказывают.

Обработчикам добавлены CLAUDE_PLUGIN_ROOT, GUARD_BRANCH=1 и GUARD_KIMI=1 (protect-config: kimi_rules.py).
"""
import json
import os
import shlex
import signal
import sys
import time
from concurrent.futures import ThreadPoolExecutor

HOOKS = os.path.dirname(os.path.abspath(__file__))
ALARM = 13   # с: весь переходник; меньше timeout записи [[hooks]] (20) и больше TOTAL codex_gate.py (11)
EVENTS = ("PreToolUse", "PostToolUse", "UserPromptSubmit")
RENAMED = {"ReadMediaFile": "Read", "FetchURL": "WebFetch", "AgentSwarm": "Agent"}
# инструменты Kimi, где такое поле — не команда оболочки
KNOWN = {"Bash", "Write", "Edit", "Read", "ReadMediaFile", "Grep", "Glob", "FetchURL", "WebSearch", "Agent",
         "AgentSwarm", "Skill", "CronCreate", "TowerExec"}
SHELL_KEYS = ("command", "cmd", "patch", "script", "code")
PATHED = {"Write", "Edit", "Read", "ReadMediaFile"}   # без path вызов не проверить
state = {"event": None}   # имя события: от него зависит код при сбое


class Refuse(Exception):
    """Отказ; текст — причина."""


def full(path, cwd):
    """Путь так, как его поймёт Kimi: `~` — домашняя папка, относительный — от cwd."""
    if path == "~" or path.startswith("~/"):
        path = os.path.expanduser("~") + path[1:]
    return os.path.normpath(os.path.join(cwd, path))


def read_file(path):
    """Текст файла; нет файла — пустой; не файл или не читается — отказ."""
    if not os.path.exists(path):
        return ""
    try:
        if not os.path.isfile(path):
            raise OSError
        with open(path, encoding="utf-8", newline="") as fh:
            return fh.read()
    except (OSError, ValueError) as e:
        raise Refuse(f"проверка Пантеона не прочитала файл {path}: действие остановлено") from e


def strings(given, tool, *keys):
    for key in keys:
        if not isinstance(given.get(key), str):
            raise Refuse(f"событие Kimi не разобрано: у {tool} нет поля {key}")


def convert(event):
    """Событие Kimi с инструментом → событие Claude Code."""
    tool, given, cwd = event.get("tool_name"), event.get("tool_input"), event.get("cwd")
    if not isinstance(tool, str) or not tool or not isinstance(given, dict):
        raise Refuse("событие Kimi не разобрано: нет имени инструмента или его входа")
    if not isinstance(cwd, str) or not os.path.isabs(cwd):
        raise Refuse("событие Kimi не разобрано: нет рабочей папки")
    before = event["hook_event_name"] == "PreToolUse"
    if tool == "Bash":
        strings(given, tool, "command")
        if not given["command"].strip():
            raise Refuse("событие Kimi не разобрано: у Bash нет текста команды")
        folder = None
        if given.get("cwd"):
            strings(given, tool, "cwd")
            folder = full(given["cwd"], cwd)
    elif tool not in KNOWN and not tool.startswith("mcp__") and any(k in given for k in SHELL_KEYS):
        raise Refuse(f"незнакомый инструмент Kimi «{tool}» с командой: переходник его не знает")
    out = dict(given)
    if tool == "Bash" and folder and folder != cwd:
        # как `cd`: правила владельца по относительным путям считаются от папки сессии, а не от папки вызова
        out["command"] = f"cd {shlex.quote(folder)}\n{out['command']}"
        del out["cwd"]
    if tool in PATHED:
        strings(given, tool, "path")
    if tool in PATHED | {"Grep", "Glob"} and isinstance(given.get("path"), str):
        out["path"] = full(given["path"], cwd)
    if tool in PATHED:
        out["file_path"] = out.pop("path")
    if tool == "Write" and before:
        strings(given, tool, "content")
        if given.get("mode") == "append":
            out["content"] = read_file(out["file_path"]) + given["content"]
        elif given.get("mode") not in (None, "overwrite"):
            raise Refuse("событие Kimi не разобрано: незнакомый mode у Write")
    if tool == "Edit" and before:
        strings(given, tool, "old_string", "new_string")
        text = read_file(out["file_path"])
        if text.count("\r\n") and text.count("\r") == text.count("\r\n") == text.count("\n"):
            for key in ("old_string", "new_string"):
                out[key] = out[key].replace("\r\n", "\n").replace("\n", "\r\n")
    if tool == "AgentSwarm":
        items = given.get("items")
        parts = [given.get("prompt_template"), *(items if isinstance(items, list) else [])]
        out["prompt"] = "\n".join(str(x) for x in parts if x)
    return {**event, "cwd": cwd, "tool_name": RENAMED.get(tool, tool), "tool_input": out}


def translate(event):
    event = dict(event)
    if event.get("agent_id") == "main":   # для обработчиков agent_id — признак субагента
        del event["agent_id"]
    if event["hook_event_name"] == "UserPromptSubmit":
        prompt = event.get("prompt")
        if isinstance(prompt, list):
            prompt = "\n".join(p["text"] for p in prompt if isinstance(p, dict) and isinstance(p.get("text"), str))
        return {**event, "prompt": prompt}
    if event["hook_event_name"] == "PostToolUse":
        event["tool_response"] = event.get("tool_output")
    return convert(event)


def judge(event, common):
    """Все обработчики события → список (вид, причина)."""
    with open(os.path.join(HOOKS, "hooks.json"), encoding="utf-8") as fh:
        hooks = json.load(fh)["hooks"]
    todo = common.jobs([translate(event)], hooks)
    if not todo:
        return []
    deadline = time.monotonic() + common.TOTAL
    env = {k: v for k, v in os.environ.items() if k != "GUARD_CODEX"}
    env.update(CLAUDE_PLUGIN_ROOT=os.path.dirname(HOOKS), GUARD_BRANCH="1", GUARD_KIMI="1")
    with ThreadPoolExecutor(min(common.WORKERS, len(todo))) as pool:
        return list(pool.map(lambda j: common.run_job(j, deadline, env), todo))


def log_failure(what):
    try:
        folder = os.path.join(os.path.expanduser("~"), ".local", "state", "pantheon", "logs")
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, "guard-failures.log"), "a", encoding="utf-8") as fh:
            fh.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S')}\tkimi-gate\t{what}\n")
    except OSError:
        pass


def stop(why):
    """Ответ на отказ или сбой: код 2 — только до действия; после него и на сообщении владельца код 2 не нужен."""
    if state["event"] in ("PostToolUse", "UserPromptSubmit"):
        log_failure(f"{state['event']}\tgate")
        return 0
    print(why, file=sys.stderr, flush=True)
    return 2


def timed_out(*_):
    os._exit(stop("проверка Пантеона не уложилась в срок, действие остановлено"))


def main():
    try:
        signal.signal(signal.SIGALRM, timed_out)
        signal.alarm(ALARM)
        event = json.loads(sys.stdin.buffer.read())
        if not isinstance(event, dict) or event.get("hook_event_name") not in EVENTS:
            return stop("событие Kimi не разобрано")
        state["event"] = event["hook_event_name"]
        sys.path.insert(0, HOOKS)   # python -I не добавляет папку скрипта
        import codex_gate as common
        found = judge(event, common)
        if state["event"] != "PreToolUse":
            if any(kind == "fail" for kind, _ in found):
                log_failure(f"{state['event']}\thandler")
            return 0
        why = common.refusal(found)
        return stop(why) if why else 0
    except Refuse as e:
        return stop(str(e))
    except BaseException as e:   # любой сбой переходника — отказ: иначе Kimi действие пропустит
        log_failure(f"gate\t{type(e).__name__}")
        return stop(f"проверка Пантеона не сработала, действие остановлено ({type(e).__name__})")
    finally:
        signal.alarm(0)


if __name__ == "__main__":
    sys.stderr.reconfigure(errors="backslashreplace")
    sys.exit(main())
