#!/usr/bin/env python3
"""codex_gate.py — переходник: проверки guard в вольных сессиях Codex (metis-1710).

Своих правил здесь нет. Событие Codex (stdin, JSON) переводится в события Claude Code и идёт через те же обработчики,
что записаны в hooks.json этого плагина для такого инструмента (guard, taint, mcp_gate): набор и matcher читаются
оттуда при каждом вызове. Подключает `pantheon connect codex` — записью в личный hooks.json Codex.

Перевод (по исходникам Codex 0.179):
  Bash                 — как есть: tool_input.command, cwd — папка вызова;
  apply_patch          — на каждый файл патча своё событие, путь — от cwd: Add → Write; Update → Edit с изменённым
                         куском (Move to — ещё Write нового пути и удаление старого); Delete → удаление;
                         удаление → Write с пустым текстом и Bash «rm -- путь»: его судят и как правку, и как rm;
  mcp__…, прочие имена — как есть; spawn_agent → Agent (так же его зовёт matcher Codex).
Ответ — самый строгий из всех: отказ — код 2 и причина в stderr; «ask» — тоже отказ (Codex на «ask» пропускает
действие); иначе код 0 без вывода. Непонятное событие, неразобранный патч, сбой или таймаут обработчика — отказ.
PostToolUse (Bash) и UserPromptSubmit идут так же, но не отказывают: они ставят и снимают метку tg-taint, а код 2 на них
глотал бы сообщение владельца. Их сбой — строка в guard-failures.log.

Окружение не меняется (PANTHEON_ROLE не ставится и не убирается), кроме двух имён для обработчиков:
CLAUDE_PLUGIN_ROOT и GUARD_BRANCH=1 — без него хук плагина молчал бы, полагаясь на управляемые настройки Claude Code,
которых у Codex нет.

Не видит: hosted WebSearch и ввод в уже открытую команду (write_stdin) — Codex не шлёт о них событий.
"""
import json
import os
import re
import shlex
import signal
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

HOOKS = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HOOKS)
TOTAL = 11         # с: общий срок всех обработчиков; таймаут хука в записи connect — 15 (HOOK_TIMEOUT в connect.py)
WORKERS = 8        # обработчиков сразу
MAX_EVENTS = 200   # событий из одного патча
ASK = "здесь нужен вопрос владельцу: сделайте это в окне Claude или попросите владельца"
EVENTS = ("PreToolUse", "PostToolUse", "UserPromptSubmit")
ALIASES = {"spawn_agent": "Agent"}
SHELL_KEYS = ("command", "cmd", "patch")   # незнакомый инструмент с таким полем — похоже, оболочка под новым именем


class Refuse(Exception):
    """Отказ; текст — причина."""


# --- разбор apply_patch: как codex-rs/apply-patch, parser.rs и streaming_parser.rs -------------------------------------

BEGIN, END = "*** Begin Patch", "*** End Patch"
ADD, DELETE, UPDATE = "*** Add File: ", "*** Delete File: ", "*** Update File: "
MOVE, EOF_MARK, ENV_ID = "*** Move to: ", "*** End of File", "*** Environment ID:"
HEREDOC = ("<<EOF", "<<'EOF'", '<<"EOF"')


def patch_lines(text):
    lines = [x.removesuffix("\r") for x in text.strip().split("\n")]
    if len(lines) >= 4 and lines[0] in HEREDOC and lines[-1].endswith("EOF"):
        lines = lines[1:-1]
    if len(lines) < 2 or lines[0].strip() != BEGIN or lines[-1].strip() != END:
        raise Refuse("патч не разобран: нет строк «*** Begin Patch» и «*** End Patch»")
    return lines[1:-1]


def header(line):
    """(вид, путь) строки-заголовка файла или None."""
    for kind, mark in (("add", ADD), ("delete", DELETE), ("update", UPDATE)):
        if line.startswith(mark):
            return kind, line[len(mark):]
    return None


def update_line(op, line):
    """Строка внутри Update File: перенос, начало куска или строка куска."""
    bare, chunks = line.rstrip(), op["chunks"]
    if not chunks and op["move"] is None and bare.startswith(MOVE):
        op["move"] = bare[len(MOVE):]
    elif bare == "@@" or bare.startswith("@@ "):
        chunks.append({"context": bare[3:] or None, "old": [], "new": []})
    elif bare == EOF_MARK and chunks:
        pass
    elif line[:1] in ("", " ", "+", "-"):
        if not chunks:
            chunks.append({"context": None, "old": [], "new": []})
        if line[:1] != "+":
            chunks[-1]["old"].append(line[1:])
        if line[:1] != "-":
            chunks[-1]["new"].append(line[1:])
    else:
        raise Refuse(f"патч не разобран: строка «{line[:80]}»")


def parse_patch(text):
    """Файлы патча: [{kind: add|delete|update, path, move, lines, chunks}]. Не разобрать или пусто — Refuse."""
    ops = []
    for i, line in enumerate(patch_lines(text)):
        op = ops[-1] if ops else None
        # внутри Update File пробел в начале строки — контекст, а не отступ заголовка
        head = header(line.rstrip() if op and op["kind"] == "update" else line.strip())
        if head:
            ops.append({"kind": head[0], "path": head[1], "move": None, "lines": [], "chunks": []})
        elif op is None and i == 0 and line.strip().startswith(ENV_ID):
            continue
        elif op and op["kind"] == "add" and line.startswith("+"):
            op["lines"].append(line[1:])
        elif op and op["kind"] == "update":
            update_line(op, line)
        else:
            raise Refuse(f"патч не разобран: строка «{line[:80]}»")
    if not ops:
        raise Refuse("патч не разобран: в нём нет ни одного файла")
    if any(o["kind"] == "update" and not o["chunks"] for o in ops):
        raise Refuse("патч не разобран: правка файла без изменений")
    return ops


def find(lines, want, start):
    """Место want в lines не раньше start: точно, затем без пробелов в конце, затем без пробелов по краям; иначе None."""
    for norm in (str, str.rstrip, str.strip):
        w = [norm(x) for x in want]
        for i in range(start, len(lines) - len(w) + 1):
            if [norm(x) for x in lines[i:i + len(w)]] == w:
                return i
    return None


def patched(text, chunks):
    """Текст файла после кусков патча или None — кусок на файл не лёг."""
    lines, pos = text.split("\n"), 0
    if lines[-1] == "":
        lines.pop()
    for c in chunks:
        if c["context"] is not None:
            at = find(lines, [c["context"]], pos)
            if at is None:
                return None
            pos = at + 1
        old, new = c["old"], c["new"]
        at = find(lines, old, pos) if old else len(lines)
        if at is None and old[-1] == "":   # пустая последняя строка куска — конец файла
            old, new = old[:-1], new[:-1] if new[-1:] == [""] else new
            at = find(lines, old, pos)
        if at is None:
            return None
        lines[at:at + len(old)] = new
        pos = at + len(new)
    return "\n".join(lines) + "\n"


def read_file(path):
    try:
        with open(path, encoding="utf-8", newline="") as fh:
            return fh.read()
    except (OSError, ValueError):
        return None


def edit_input(path, before, after):
    """Вход Edit: один изменённый кусок целыми строками, старый текст встречается в файле один раз."""
    a, b = before.splitlines(True), after.splitlines(True)
    i = 0
    while i < min(len(a), len(b)) and a[i] == b[i]:
        i += 1
    j = 0
    while j < min(len(a), len(b)) - i and a[-1 - j] == b[-1 - j]:
        j += 1
    old = "".join(a[i:len(a) - j])
    if not old or before.count(old) != 1:
        i, old = 0, "".join(a[:len(a) - j])
        if not old or before.count(old) != 1:
            return {"file_path": path, "old_string": before, "new_string": after}
    return {"file_path": path, "old_string": old, "new_string": "".join(b[i:len(b) - j])}


def removal(path):
    return [("Write", {"file_path": path, "content": ""}), ("Bash", {"command": f"rm -- {shlex.quote(path)}"})]


def patch_calls(text, cwd):
    """Патч → [(инструмент Claude Code, вход)]."""
    calls = []
    for op in parse_patch(text):
        paths = [op["path"]] + ([op["move"]] if op["move"] is not None else [])
        if any(not p.strip() or "\0" in p for p in paths):
            raise Refuse("патч не разобран: пустой путь")
        path = os.path.join(cwd, op["path"])
        if op["kind"] == "add":
            calls.append(("Write", {"file_path": path, "content": "".join(x + "\n" for x in op["lines"])}))
        elif op["kind"] == "delete":
            calls += removal(path)
        else:
            before = read_file(path)
            after = patched(before, op["chunks"]) if before else None
            if after is None:   # файла нет или кусок не лёг: судим строки патча как есть
                old, new = ("\n".join(x for c in op["chunks"] for x in c[k]) for k in ("old", "new"))
                calls.append(("Edit", {"file_path": path, "old_string": old, "new_string": new}))
                after = new
            else:
                calls.append(("Edit", edit_input(path, before, after)))
            if op["move"] is not None:
                calls.append(("Write", {"file_path": os.path.join(cwd, op["move"]), "content": after}))
                calls += removal(path)
    return calls


# --- событие Codex → события Claude Code ------------------------------------------------------------------------------

def tool_calls(event):
    """[(инструмент, вход)] события с инструментом."""
    tool, given = event.get("tool_name"), event.get("tool_input")
    if not isinstance(tool, str) or not tool or not isinstance(given, dict):
        raise Refuse("событие Codex не разобрано: нет имени инструмента или его входа")
    if tool in ("Bash", "apply_patch"):
        command = given.get("command")
        if not isinstance(command, str) or not command.strip():
            raise Refuse(f"событие Codex не разобрано: у {tool} нет текста команды")
        if tool == "Bash":
            return [(tool, given)]
        if event["hook_event_name"] != "PreToolUse":
            return []   # патч уже применён; правку файлов hooks.json после выполнения не проверяет
        cwd = event.get("cwd")
        if not isinstance(cwd, str) or not os.path.isabs(cwd):
            raise Refuse("событие Codex не разобрано: у патча нет рабочей папки")
        return patch_calls(command, cwd)
    if not tool.startswith("mcp__") and any(k in given for k in SHELL_KEYS):
        raise Refuse(f"незнакомый инструмент Codex «{tool}» с командой: переходник его не знает")
    return [(ALIASES.get(tool, tool), given)]


def translate(event):
    if event["hook_event_name"] == "UserPromptSubmit":
        return [event]
    calls = tool_calls(event)
    if len(calls) > MAX_EVENTS:
        raise Refuse("патч слишком велик для проверки: разбейте его на части")
    return [{**event, "tool_name": tool, "tool_input": given} for tool, given in calls]


def matches(matcher, tool):
    """Правило matcher Claude Code: пусто и «*» — всё, слова через «|» — точное имя, иначе регулярное выражение."""
    if matcher in (None, "", "*"):
        return True
    if re.fullmatch(r"[\w|]+", matcher):
        return tool in matcher.split("|")
    return re.search(matcher, tool) is not None


def jobs(events, hooks):
    """[(команда, таймаут, событие)] — без повторов команды на одном событии."""
    out = []
    for event in events:
        seen = set()
        for group in hooks.get(event["hook_event_name"], []):
            if event["hook_event_name"] != "UserPromptSubmit" and not matches(group.get("matcher"), event["tool_name"]):
                continue
            for h in group["hooks"]:
                if h["command"] not in seen:
                    seen.add(h["command"])
                    out.append((h["command"], h.get("timeout", TOTAL), event))
    return out


# --- запуск обработчиков -----------------------------------------------------------------------------------------------

def answer(out):
    """Ответ обработчика на stdout → (deny|ask|"", причина)."""
    try:
        data = json.loads(out)
    except ValueError:
        return "", ""
    if not isinstance(data, dict):
        return "", ""
    spec = data.get("hookSpecificOutput")
    spec = spec if isinstance(spec, dict) else {}
    if data.get("decision") == "block":
        return "deny", str(data.get("reason") or "")
    said = spec.get("permissionDecision")
    return (said if said in ("deny", "ask") else ""), str(spec.get("permissionDecisionReason") or "")


def run_job(job, deadline, env):
    """Один обработчик → (deny|ask|fail|"", причина)."""
    command, limit, event = job
    left = min(limit, deadline - time.monotonic())
    if left <= 0:
        return "fail", "проверка не успела начаться"
    p = subprocess.Popen(["/bin/sh", "-c", command], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, env=env, start_new_session=True)
    try:
        # ensure_ascii=False: на «\uXXXX» быстрый вход taint.sh уходит на медленный путь
        out, err = p.communicate(json.dumps(event, ensure_ascii=False, separators=(",", ":"))
                                 .encode("utf-8", "backslashreplace"), timeout=left)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except OSError:
            p.kill()
        p.wait()
        return "fail", f"проверка не ответила за {left:.0f} с"
    if p.returncode == 2:
        return "deny", err.decode("utf-8", "replace").strip()
    if p.returncode:
        return "fail", f"проверка упала (код {p.returncode})"
    return answer(out.decode("utf-8", "replace"))


def judge(event):
    """Все обработчики события → список (вид, причина)."""
    with open(os.path.join(HOOKS, "hooks.json"), encoding="utf-8") as fh:
        hooks = json.load(fh)["hooks"]
    todo = jobs(translate(event), hooks)
    if not todo:
        return []
    deadline = time.monotonic() + TOTAL
    env = {**os.environ, "CLAUDE_PLUGIN_ROOT": ROOT, "GUARD_BRANCH": "1"}
    with ThreadPoolExecutor(min(WORKERS, len(todo))) as pool:
        return list(pool.map(lambda j: run_job(j, deadline, env), todo))


def log_failure(what):
    try:
        folder = os.path.join(os.path.expanduser("~"), ".local", "state", "pantheon", "logs")
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, "guard-failures.log"), "a", encoding="utf-8") as fh:
            fh.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S')}\tcodex-gate\t{what}\n")
    except OSError:
        pass


def refusal(found):
    """Самый строгий ответ → текст отказа или None."""
    for kind, text in (("deny", "{}"), ("ask", ASK + ". Причина: {}"),
                       ("fail", "проверка Пантеона не сработала, действие остановлено: {}")):
        reasons = list(dict.fromkeys(why or "без объяснения" for k, why in found if k == kind))
        if reasons:
            return text.format("\n".join(reasons))
    return None


def after(event, found):
    """PostToolUse и UserPromptSubmit: не отказываем; находка guard после команды — агенту, сбой — в журнал."""
    if any(k == "fail" for k, _ in found):
        log_failure(f"{event['hook_event_name']}\thandler")
    reasons = [why for k, why in found if k == "deny" and why]
    if reasons and event["hook_event_name"] == "PostToolUse":
        print(json.dumps({"decision": "block", "reason": "\n".join(reasons)}, ensure_ascii=False))
    return 0


def main():
    event = None
    try:
        event = json.loads(sys.stdin.buffer.read())
        if not isinstance(event, dict) or event.get("hook_event_name") not in EVENTS:
            event = None
            raise Refuse("событие Codex не разобрано")
        found = judge(event)
        if event["hook_event_name"] != "PreToolUse":
            return after(event, found)
        why = refusal(found)
    except Refuse as e:
        why = str(e)
    except Exception as e:   # любой сбой переходника — отказ, а не пропуск
        log_failure(f"gate\t{type(e).__name__}")
        why = f"проверка Пантеона не сработала, действие остановлено ({type(e).__name__})"
    if why is None or (event and event["hook_event_name"] != "PreToolUse"):
        return 0
    print(why, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.stderr.reconfigure(errors="backslashreplace")
    sys.exit(main())
