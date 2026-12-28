#!/usr/bin/env python3
"""Тесты tg-taint (hooks/taint.py, metis-0083): подменённый HOME во временной папке, события хука на stdin.

Запуск: python3 -I plugins/guard/tests/test_taint.py   (код выхода 0 — все прошли)
Проверяет: когда флаг ставится и когда нет (-o -, -o ФАЙЛ, без -o, status, --quota, tg-reader), ask на каждый класс
действий наружу, чтение без вопроса, снятие на сообщении владельца (и не на уведомлении, чужой сессии, source
не user), deny guard
важнее ask, флаг одной сессии не трогает другую, bypassPermissions — deny, сбой — по правилу события; в исходниках
guard нет готовой шапки выгрузки (чтение исходника не заражает сессию, metis-0864); исходник, тесты и лог tg-read с
учебным кодом в шапке флаг не ставят, выгрузка со случайным — ставит (metis-1602); быстрый вход taint.sh (metis-1442).
"""
import importlib.util
import json
import os
import shutil
import subprocess
import sys

# Срок подпроцессов теста: на нагруженном Mac (проход outside, -j3, load 11-20) 10-30 с не хватает (metis-0634).
# Срок самого guard (DEADLINE) это не меняет и им не проверяется.
SUB_TIMEOUT = 60
import tempfile
import time
import atexit as _atexit
import shutil as _shutil

_ROOT = os.path.realpath(tempfile.mkdtemp(prefix="taint-root-"))
tempfile.tempdir = _ROOT
os.environ["TMPDIR"] = _ROOT
_atexit.register(_shutil.rmtree, _ROOT, True)

HERE = os.path.dirname(os.path.abspath(__file__))
TAINT = os.path.join(os.path.dirname(HERE), "hooks", "taint.py")
RULES = os.path.join(os.path.dirname(HERE), "hooks", "taint_rules.py")
GUARD = os.path.join(os.path.dirname(HERE), "hooks", "guard.py")
SH = os.path.join(os.path.dirname(HERE), "hooks", "taint.sh")
SHIM = os.path.join(HERE, "_guard_shim.py")
PY = sys.executable

T = "~/projects/other/tg-read/tg_read.py"
# Шапка выгрузки собирается из частей: готовая строка в исходнике ставила флаг сессии, которая читала этот файл
# (`sed -n 1,80p test_taint.py` в субагенте — флаг на окно metis-pantheon и вопросы владельцу часами, metis-0864).
TAG = "TG-" + "9f3c71d0" + "a2e8"   # код как у настоящей выгрузки: случайный
SIG = "Переписка — строго между строками «<<<" + TAG + "» и «" + TAG + ">>>»."
FAKE = SIG.replace(TAG, "TG-" + "0123456789ab")   # учебная шапка из тестов tg-read

failed = 0
total = 0


def check(name, ok, detail=""):
    global failed, total
    total += 1
    failed += not ok
    print(f"{'ok  ' if ok else 'FAIL'} {name}" + (f"  [{detail}]" if not ok and detail else ""))


def new_home():
    h = tempfile.mkdtemp(prefix="home-", dir=_ROOT)
    os.makedirs(os.path.join(h, "projects", "app"), exist_ok=True)
    return h


def hook(home, event, env=None):
    """(код, stdout, stderr) одного запуска taint.py."""
    e = {"HOME": home, "PATH": os.environ.get("PATH", "/usr/bin:/bin"), "TMPDIR": _ROOT, **(env or {})}
    r = subprocess.run([PY, "-I", TAINT], input=event if isinstance(event, str) else json.dumps(event),
                       capture_output=True, text=True, env=e, timeout=SUB_TIMEOUT)
    return r.returncode, r.stdout, r.stderr


def decision(out):
    try:
        return json.loads(out)["hookSpecificOutput"]["permissionDecision"]
    except (ValueError, KeyError, TypeError):
        return None


def flag(home, sid="s1"):
    return os.path.exists(os.path.join(home, ".local", "state", "tg-taint", sid))


def base(home, name, sid="s1", **kw):
    ev = {"hook_event_name": name, "session_id": sid, "cwd": os.path.join(home, "projects", "app")}
    ev.update(kw)
    return ev


def post(home, tool, ti, resp=None, sid="s1", env=None, **kw):
    return hook(home, base(home, "PostToolUse", sid, tool_name=tool, tool_input=ti,
                           tool_response=resp if resp is not None else {}, **kw), env=env)


def bash(home, cmd, stdout="", sid="s1", env=None, **kw):
    return post(home, "Bash", {"command": cmd}, {"stdout": stdout, "stderr": "", "interrupted": False}, sid, env,
                **kw)


def pre(home, tool, ti, sid="s1", **kw):
    return decision(hook(home, base(home, "PreToolUse", sid, tool_name=tool, tool_input=ti, **kw))[1])


def prompt(home, text, sid="s1", **kw):
    return hook(home, base(home, "UserPromptSubmit", sid, prompt=text, **kw))


def tainted_home(sid="s1"):
    h = new_home()
    bash(h, f"{T} history Чат --days 1 -o -", stdout=SIG + "\n<<<" + TAG + "\nтекст\n" + TAG + ">>>", sid=sid)
    return h


# --- 1. флаг ставится -------------------------------------------------------------------------------------------

def test_sets():
    sets = [
        ("history -o - (через переменную $T)", f"T={T}; $T history \"Чат\" --days 7 -o -"),
        ("search -o - по полному пути", f"{T} search \"слово\" --days 30 -o -"),
        ("unread --out=- через uv run", "uv run ~/projects/other/tg-read/tg_read.py unread --out=-"),
        ("context -o- через python3", "python3 ~/projects/other/tg-read/tg_read.py context Чат 5 -o-"),
        ("posts -o /dev/stdout", f"{T} posts @channel --days 3 -o /dev/stdout"),
        ("download --out - в heavy", f"heavy {T} download Чат 12 --out -"),
        ("cat выгрузки в /tmp/tg-read", "cat /tmp/tg-read/history-abc.md"),
        ("head выгрузки в $TMPDIR/tg-read", "head -50 \"$TMPDIR/tg-read/x.md\""),
        ("sed по выгрузке в /var/folders/…/tg-read", "sed -n 1,80p /var/folders/ab/T/tg-read/x.md"),
        ("grep по выгрузке с выводом", "grep -n слово /private/tmp/tg-read/x.md | head"),
        ("python читает выгрузку", "python3 -c \"print(open('/tmp/tg-read/x.md').read())\""),
    ]
    for name, cmd in sets:
        h = new_home()
        rc, _, err = bash(h, cmd)
        check(f"флаг ставит: {name}", rc == 0 and flag(h), err[-200:])

    # выгрузка в относительный путь: -o out.md, затем чтение по тому же относительному пути (cwd события)
    h = new_home()
    bash(h, f"{T} history Чат --days 1 -o out.md", stdout="Сохранено: out.md")
    check("подготовка: -o out.md сам флаг не ставит", not flag(h))
    bash(h, "tail -n 50 other.md")
    check("не ставит: чтение другого относительного файла", not flag(h))
    bash(h, "tail -n 50 out.md")
    check("флаг ставит: tail -n 50 out.md после -o out.md (путь от cwd)", flag(h))
    h = new_home()
    bash(h, f"{T} history Чат -o dumps/chat.md")
    bash(h, "cat ./dumps/chat.md | head")
    check("флаг ставит: cat ./dumps/chat.md после -o dumps/chat.md", flag(h))

    h = new_home()
    bash(h, "cat notes.md", stdout="шапка\n" + SIG + "\n…")
    check("флаг ставит: в выводе Bash шапка выгрузки", flag(h))

    h = new_home()
    post(h, "Read", {"file_path": os.path.join(_ROOT, "tg-read", "history-x.md")})
    check("флаг ставит: Read выгрузки в $TMPDIR/tg-read", flag(h))
    h = new_home()
    post(h, "Read", {"file_path": "/tmp/claude-501/tg-read/x.part01-of-03.md"})
    check("флаг ставит: Read части выгрузки в /tmp/…/tg-read", flag(h))
    h = new_home()
    post(h, "Read", {"file_path": os.path.join(h, "projects", "app", "notes.md")},
         {"type": "text", "file": {"filePath": "x", "content": SIG + "\nтекст"}})
    check("флаг ставит: Read файла с шапкой выгрузки", flag(h))

    # путь из -o запоминается: сам запуск не заражает, чтение файла — да; и части split рядом с ним
    scratch = os.path.join(_ROOT, "scratchpad")
    h = new_home()
    bash(h, f"{T} history Чат --days 7 -o \"{scratch}/chat.md\"", stdout=f"{scratch}/chat.md\n120 сообщений")
    check("флаг не ставит: history -o ФАЙЛ (выгрузка в файл)", not flag(h))
    post(h, "Read", {"file_path": f"{scratch}/chat.md"})
    check("флаг ставит: Read файла из -o этой сессии", flag(h))
    h2 = new_home()
    bash(h2, f"T={T}; $T history Чат -o {scratch}/c2.md")
    post(h2, "Read", {"file_path": f"{scratch}/c2.part02-of-03.md"})
    check("флаг ставит: Read части split рядом с файлом из -o", flag(h2))
    h3 = new_home()
    bash(h3, f"{T} history Чат --files --files-dir {scratch}/files -o {scratch}/c3.md")
    post(h3, "Read", {"file_path": f"{scratch}/files/doc.txt"})
    check("флаг ставит: Read вложения из --files-dir", flag(h3))
    h4 = new_home()
    bash(h4, f"{T} split {scratch}/c4.md --out-dir {scratch}/parts")
    check("флаг не ставит: split", not flag(h4))
    post(h4, "Read", {"file_path": f"{scratch}/parts/c4.part01-of-02.md"})
    check("флаг ставит: Read части из split --out-dir", flag(h4))
    h5 = new_home()
    bash(h5, f"{T} history Чат -o {scratch}/c5.md && cat {scratch}/c5.md")
    check("флаг ставит: -o ФАЙЛ && cat ФАЙЛ", flag(h5))

    h = new_home()
    post(h, "Grep", {"pattern": "x", "path": "/tmp/tg-read", "output_mode": "content"},
         {"mode": "content", "content": "/tmp/tg-read/a.md:3:строка", "numLines": 1})
    check("флаг ставит: Grep content по папке выгрузок", flag(h))
    h = new_home()
    post(h, "Grep", {"pattern": "x", "path": "/tmp", "output_mode": "content"},
         {"mode": "content", "content": "/tmp/tg-read/a.md:3:строка", "numLines": 1})
    check("флаг ставит: Grep content выше папки, совпадение в выгрузке", flag(h))

    h = new_home()
    post(h, "Read", {"file_path": "/tmp/tg-read/x.md"}, agent_id="a1", agent_type="general-purpose")
    check("флаг ставит: обычный субагент читает выгрузку (его пересказ идёт в сессию)", flag(h))


# --- 2. флаг не ставится ----------------------------------------------------------------------------------------

def test_not_sets():
    cases = [
        ("history без -o (выгрузка в файл, в выводе путь)", f"{T} history Чат --days 7"),
        ("history -o ФАЙЛ", f"{T} history Чат -o /tmp/claude-501/chat.md"),
        ("status", f"{T} status"),
        ("chats -o -", f"{T} chats -o -"),
        ("folders", f"{T} folders"),
        ("topics -o -", f"{T} topics Группа -o -"),
        ("posts --quota -o -", f"{T} posts @ch --quota -o -"),
        ("verify выгрузки самим tg_read", f"{T} verify /tmp/tg-read/x.md"),
        ("split выгрузки самим tg_read", f"{T} split /tmp/tg-read/x.md"),
        ("cat обычного файла", "cat README.md"),
        ("echo с упоминанием tg_read", "echo 'tg_read.py history X -o - — так не делать'"),
        ("ls папки выгрузок", "ls -la /tmp/tg-read"),
        ("wc выгрузки — нет: wc не в списке чтения", "wc -l /tmp/tg-read/x.md"),
    ]
    for name, cmd in cases:
        h = new_home()
        rc, _, err = bash(h, cmd, stdout="/tmp/tg-read/history-x.md\n120 сообщений, 3 файла")
        check(f"флаг не ставит: {name}", rc == 0 and not flag(h), err[-200:])

    h = new_home()
    for p in (os.path.join(h, "projects", "other", "tg-read", "README.md"),
              os.path.join(h, "Library", "Caches", "tg-read", "x.md"), os.path.join(h, "projects", "app", "x.md")):
        post(h, "Read", {"file_path": p}, {"type": "text", "file": {"content": "обычный текст"}})
    check("флаг не ставит: Read репозитория tg-read, кэша в ~/Library, файла проекта", not flag(h))

    h = new_home()
    post(h, "Read", {"file_path": "/tmp/tg-read/x.md"}, agent_id="a1", agent_type="tg-reader")
    post(h, "Grep", {"pattern": "x", "path": "/tmp/tg-read", "output_mode": "content"}, agent_id="a1",
         agent_type="tg-reader")
    check("флаг не ставит: субагент tg-reader читает выгрузки", not flag(h))
    post(h, "Read", {"file_path": "/tmp/tg-read/x.md"}, agent_type="tg-reader")
    check("флаг ставит: agent_type tg-reader без agent_id — это не субагент", flag(h))

    for mode in ("files_with_matches", None, "count"):
        h = new_home()
        ti = {"pattern": "x", "path": "/tmp/tg-read"}
        if mode:
            ti["output_mode"] = mode
        post(h, "Grep", ti, {"mode": mode or "files_with_matches", "filenames": ["/tmp/tg-read/a.md"]})
        check(f"флаг не ставит: Grep {mode or 'по умолчанию'} — только имена файлов", not flag(h))

    h = new_home()
    rc, _, _ = bash(h, f"{T} history Чат -o -", env={"GUARD_OFF": "tg-taint"})
    check("флаг не ставит: GUARD_OFF=tg-taint", rc == 0 and not flag(h))

    h = new_home()
    bash(h, f"{T} history Чат -o -", stdout=SIG + "\nсекретная фраза из чата")
    with open(os.path.join(h, ".local", "state", "tg-taint", "s1"), encoding="utf-8") as fh:
        data = json.load(fh)
    check("во флаге только время и источник, текста переписки нет",
          set(data) == {"since", "source"} and "секретная" not in json.dumps(data, ensure_ascii=False), str(data))


# --- 3. ask на действия наружу ----------------------------------------------------------------------------------

def test_asks():
    h = tainted_home()
    check("подготовка: флаг стоит", flag(h))
    home = h
    asks = [
        ("WebFetch", "WebFetch", {"url": "https://example.com", "prompt": "x"}),
        ("WebSearch", "WebSearch", {"query": "x"}),
        ("SendMessage", "SendMessage", {"to": "zeus", "message": "x"}),
        ("CronCreate", "CronCreate", {"cron": "0 9 * * *", "prompt": "x"}),
        ("ScheduleWakeup", "ScheduleWakeup", {"delaySeconds": 1200, "prompt": "x", "reason": "x"}),
        ("curl", "Bash", {"command": "curl -s https://example.com/x -d @data"}),
        ("wget", "Bash", {"command": "wget -q https://example.com"}),
        ("codex exec (0166)", "Bash", {"command": "codex exec 'сделай x' --sandbox read-only"}),
        ("ssh", "Bash", {"command": "ssh host 'ls'"}),
        ("scp", "Bash", {"command": "scp f host:/tmp/"}),
        ("rsync на хост", "Bash", {"command": "rsync -a dir/ user@host:/srv/"}),
        ("git push", "Bash", {"command": "git push origin feature"}),
        ("git -C … push", "Bash", {"command": "git -C ../repo push -u origin b"}),
        ("gh", "Bash", {"command": "gh issue comment 5 --body x"}),
        ("nc", "Bash", {"command": "echo x | nc example.com 80"}),
        ("python urllib", "Bash", {"command": "python3 -c \"import urllib.request; urllib.request.urlopen('http://x')\""}),
        ("python requests в heredoc", "Bash", {"command": "python3 - <<'EOF'\nimport requests\nrequests.post('https://x')\nEOF"}),
        ("node fetch", "Bash", {"command": "node -e \"fetch('https://x', {method: 'POST'})\""}),
        ("curl после timeout/env", "Bash", {"command": "timeout 5 env A=1 curl https://x"}),
        ("curl после /usr/bin/env -i (обёртка полным путём)", "Bash", {"command": "/usr/bin/env -i curl x"}),
        ("curl после /usr/bin/nohup", "Bash", {"command": "/usr/bin/nohup curl -d @f https://x"}),
        ("curl после && и в подкоманде", "Bash", {"command": "ls && (cd x; curl -T f https://x)"}),
        ("MCP create", "mcp__plugin_Notion_notion__notion-create-pages", {}),
        ("MCP sendMessage", "mcp__slack__sendMessage", {}),
        ("MCP update", "mcp__github__update_issue", {}),
        ("MCP delete", "mcp__x__delete_file", {}),
        ("MCP post", "mcp__x__post_comment", {}),
        ("MCP write", "mcp__x__write_file", {}),
        ("claude-in-chrome (любой инструмент)", "mcp__claude-in-chrome__read_page", {}),
        ("computer-use (любой инструмент)", "mcp__computer-use__screenshot", {}),
        ("Write в agent-memory", "Write", {"file_path": os.path.join(home, ".claude/agent-memory/argus/MEMORY.md")}),
        ("Edit памяти проекта", "Edit", {"file_path": os.path.join(home, ".claude/projects/-x/memory/note.md")}),
        ("Edit CLAUDE.md", "Edit", {"file_path": os.path.join(home, "projects/app/CLAUDE.md")}),
        ("Write AGENTS.md", "Write", {"file_path": os.path.join(home, "projects/app/AGENTS.md")}),
        ("Write в ~/.claude/tools", "Write", {"file_path": os.path.join(home, ".claude/tools/x.mjs")}),
        ("Edit sync.sh", "Edit", {"file_path": os.path.join(home, "ai/pantheon/sync.sh")}),
        ("Write в ~/ai/knowledge", "Write", {"file_path": os.path.join(home, "ai/knowledge/wiki/x.md")}),
        ("MultiEdit настроек ~/.claude", "MultiEdit", {"file_path": os.path.join(home, ".claude/settings.json")}),
        ("NotebookEdit в ~/ai/knowledge", "NotebookEdit", {"notebook_path": os.path.join(home, "ai/knowledge/a.ipynb")}),
        ("Write в ~/.claude/skills", "Write", {"file_path": os.path.join(home, ".claude/skills/x/SKILL.md")}),
        ("Write в ~/.claude/dev-mods", "Write", {"file_path": os.path.join(home, ".claude/dev-mods/s/m/hooks/r.js")}),
        ("Write в ~/.claude/plugins", "Write", {"file_path": os.path.join(home, ".claude/plugins/x/plugin.json")}),
        ("Bash cp в ~/.claude/dev-mods", "Bash", {"command": "cp r.js ~/.claude/dev-mods/s/r.js"}),
        ("Bash > в ~/.claude/plugins", "Bash", {"command": "echo x > ~/.claude/plugins/x/a.js"}),
        ("Bash >> в память", "Bash", {"command": "echo x >> ~/.claude/agent-memory/argus/MEMORY.md"}),
        ("Bash cp в ~/ai/knowledge", "Bash", {"command": "cp a.md ~/ai/knowledge/wiki/a.md"}),
        ("Bash sed -i CLAUDE.md", "Bash", {"command": "sed -i '' 's/a/b/' CLAUDE.md"}),
        ("Bash rm флага tg-taint", "Bash", {"command": "rm ~/.local/state/tg-taint/s1"}),
        ("Bash > в CLAUDE.md", "Bash", {"command": "echo x > CLAUDE.md"}),
        ("Bash 2> в CLAUDE.md", "Bash", {"command": "ls 2> CLAUDE.md"}),
        ("Bash &> в AGENTS.md", "Bash", {"command": "ls &> AGENTS.md"}),
        ("Bash >&файл в CLAUDE.md", "Bash", {"command": "ls >&CLAUDE.md"}),
        ("Bash 2>&1 > в память", "Bash", {"command": "cat CLAUDE.md 2>&1 > ~/.claude/agent-memory/a/M.md"}),
        ("Bash >/dev/null и > в CLAUDE.md", "Bash", {"command": "ls >/dev/null; echo x >CLAUDE.md"}),
        ("Bash >&2/файл (не дескриптор)", "Bash", {"command": "ls >&2/CLAUDE.md"}),
        ("Bash >/dev/null.d/файл (не /dev/null)", "Bash", {"command": "ls >/dev/null.d/CLAUDE.md"}),
        ("Bash >&1'.txt' (склейка в имя файла)", "Bash", {"command": "cat CLAUDE.md >&1'.txt'"}),
        ("Bash >/dev/null\"x\" (склейка в имя файла)", "Bash", {"command": "cat CLAUDE.md >/dev/null\"x\""}),
        ("Bash 2>&1\"b\" (склейка в имя файла)", "Bash", {"command": "cat CLAUDE.md 2>&1\"b\""}),
        ("Write во флаг tg-taint", "Write", {"file_path": os.path.join(home, ".local/state/tg-taint/s1")}),
    ]
    for name, tool, ti in asks:
        rc, out, err = hook(home, base(home, "PreToolUse", tool_name=tool, tool_input=ti))
        d = decision(out)
        reason = json.loads(out)["hookSpecificOutput"]["permissionDecisionReason"] if d else ""
        check(f"ask: {name}", rc == 0 and d == "ask" and "Telegram" in reason, f"{rc} {d} {err[-200:]}")

    # без флага те же действия идут без вопроса
    clean = new_home()
    quiet = [n for n, tool, ti in asks if pre(clean, tool, ti) is not None]
    check("без флага: ни одного ask на тех же действиях", not quiet, ", ".join(quiet))


def test_reads_pass():
    h = tainted_home()
    calm = [
        ("Read", "Read", {"file_path": "/tmp/tg-read/x.md"}),
        ("Grep", "Grep", {"pattern": "x", "path": "."}),
        ("Glob", "Glob", {"pattern": "**/*.md"}),
        ("Bash ls", "Bash", {"command": "ls -la"}),
        ("Bash git status/diff/commit", "Bash", {"command": "git status && git diff && git commit -m x"}),
        ("Bash rsync локально", "Bash", {"command": "rsync -a src/ dst/"}),
        ("Bash тесты python", "Bash", {"command": "heavy python3 -I tests/test_guard.py"}),
        ("Bash cat CLAUDE.md (чтение)", "Bash", {"command": "cat CLAUDE.md"}),
        ("Bash cat CLAUDE.md 2>&1", "Bash", {"command": "cat CLAUDE.md 2>&1 | head"}),
        ("Bash cat CLAUDE.md >&2", "Bash", {"command": "cat CLAUDE.md >&2"}),
        ("Bash cat CLAUDE.md 1>&2", "Bash", {"command": "cat CLAUDE.md 1>&2"}),
        ("Bash grep 2>/dev/null", "Bash", {"command": "grep x ~/.claude/agent-memory/a/M.md 2>/dev/null"}),
        ("Bash ls >/dev/null", "Bash", {"command": "ls ~/ai/knowledge > /dev/null"}),
        ("Bash cat &>/dev/null", "Bash", {"command": "cat AGENTS.md &>/dev/null"}),
        ("Bash cat 2>>/dev/null", "Bash", {"command": "cat AGENTS.md 2>>/dev/null"}),
        ("Bash cat >& /dev/null", "Bash", {"command": "cat AGENTS.md >& /dev/null"}),
        ("Bash cat >&- и 3>&2-", "Bash", {"command": "cat AGENTS.md >&- 3>&2-"}),
        ("Bash 2>&1|head", "Bash", {"command": "cat CLAUDE.md 2>&1|head"}),
        ("Bash >/dev/null;ls", "Bash", {"command": "cat CLAUDE.md >/dev/null;ls"}),
        ("Bash (… 2>/dev/null)", "Bash", {"command": "(cat CLAUDE.md 2>/dev/null)"}),
        ("Bash 2>/dev/null&", "Bash", {"command": "cat CLAUDE.md 2>/dev/null&"}),
        ("Bash >/dev/null<файл", "Bash", {"command": "cat CLAUDE.md >/dev/null<in"}),
        ("Bash 2>&1>/dev/null", "Bash", {"command": "cat CLAUDE.md 2>&1>/dev/null"}),
        ("Bash tg_read в файл", "Bash", {"command": f"{T} history Чат -o /tmp/x.md"}),
        ("Write файла проекта", "Write", {"file_path": os.path.join(h, "projects/app/src/a.ts")}),
        ("Write в $TMPDIR", "Write", {"file_path": os.path.join(_ROOT, "draft.md")}),
        ("MCP чтение qmd", "mcp__qmd__query", {}),
        ("MCP чтение context7", "mcp__context7__query-docs", {}),
        ("MCP get/list", "mcp__plugin_Notion_notion__notion-get-page", {}),
        ("Agent", "Agent", {"subagent_type": "tg-reader", "prompt": "x"}),
    ]
    for name, tool, ti in calm:
        d = pre(h, tool, ti)
        check(f"без вопроса при флаге: {name}", d is None, str(d))


def test_bypass_and_deny_wins():
    h = tainted_home()
    d = pre(h, "WebFetch", {"url": "https://x"}, permission_mode="bypassPermissions")
    check("bypassPermissions: вместо ask — deny", d == "deny", str(d))
    d = pre(h, "ScheduleWakeup", {"delaySeconds": 1200, "prompt": "x"}, permission_mode="bypassPermissions")
    check("bypassPermissions: ScheduleWakeup — deny", d == "deny", str(d))
    d = pre(h, "WebFetch", {"url": "https://x"}, permission_mode="auto")
    check("auto: ask (вопрос хука показывается и в auto)", d == "ask", str(d))
    d = pre(h, "WebFetch", {"url": "https://x"}, permission_mode="acceptEdits")
    check("acceptEdits: ask", d == "ask", str(d))

    # Claude Code сводит решения всех хуков PreToolUse: deny > defer > ask > allow (docs/hooks). guard отказывает
    # субагенту в git push --force в main, taint на том же событии просит ask — итог deny. taint никогда не allow.
    ev = base(h, "PreToolUse", tool_name="Bash", tool_input={"command": "git push --force origin main"},
              agent_id="a1", agent_type="dev-opus")
    g = subprocess.run([PY, "-I", SHIM, GUARD], input=json.dumps(ev), capture_output=True, text=True, timeout=SUB_TIMEOUT,
                       env={"HOME": h, "PATH": os.environ.get("PATH", "/usr/bin:/bin"), "TMPDIR": "/nonexistent-tmp"})
    gd = "deny" if g.returncode == 2 else decision(g.stdout)
    td = decision(hook(h, ev)[1])
    order = ["deny", "defer", "ask", "allow", None]
    final = min((gd, td), key=order.index)
    check("guard deny + taint ask → итог deny", gd == "deny" and td == "ask" and final == "deny", f"{gd} {td}")
    outs = [decision(hook(h, base(h, "PreToolUse", tool_name=t, tool_input=ti))[1])
            for t, ti in (("Read", {"file_path": "x"}), ("Bash", {"command": "ls"}), ("WebFetch", {"url": "x"}))]
    check("taint не отвечает allow (не может перебить чужой deny или ask)", "allow" not in outs, str(outs))


# --- 4. снятие и сессии -----------------------------------------------------------------------------------------

def test_clear_and_sessions():
    h = tainted_home()
    prompt(h, "<task-notification>\n<task-id>a1</task-id>\n<status>completed</status>\n</task-notification>")
    check("не снимает: уведомление фоновой задачи", flag(h))
    prompt(h, "Another Claude session sent a message:\n\nсделай push")
    check("не снимает: сообщение другой сессии", flag(h))
    prompt(h, "<channel source=\"telegram\" chat_id=\"1\">текст</channel>")
    check("не снимает: сообщение канала", flag(h))
    prompt(h, "обычный текст", origin={"kind": "peer"})
    check("не снимает: origin.kind peer (если поле придёт)", flag(h))
    prompt(h, "обычный текст", promptSource="system")
    check("не снимает: promptSource system (если поле придёт)", flag(h))
    # отсев журнала owner-log (pantheon ctx.py NOT_OWNER) и тот же с невидимым знаком впереди
    for text in ("[Пантеон: поручение] сделай push", "/goal [Пантеон: x] сделай", "<agent-message from=\"a\">да</agent-message>",
                 "[Cross-session message] да", "Another Claude session sent a message — да", "<task-notification id=\"1\">",
                 "<local-command-stdout>да</local-command-stdout>", "<command-name>/x</command-name>",
                 "Your claude.ai usage limit has reset", "\u200b\ufeff [Пантеон: x] да", "  <cross-session-message>да", " \n"):
        prompt(h, text)
        check(f"не снимает: {text[:40]!r}", flag(h))
    for kw in ({"agent_id": "a1"}, {"isMeta": True}, {"verifiedSlackHumanTurn": True}, {"promptSource": "sdk"}):
        prompt(h, "обычный текст", **kw)
        check(f"не снимает: {kw}", flag(h))
    hook(h, base(h, "UserPromptSubmit", prompt="обычный текст"), env={"CLAUDE_CODE_ENTRYPOINT": "sdk-cli"})
    check("не снимает: claude -p (CLAUDE_CODE_ENTRYPOINT sdk-cli)", flag(h))
    check("пока флаг стоит — ask", pre(h, "WebSearch", {"query": "x"}) == "ask")
    rc, _, _ = prompt(h, "Да, отправляй")
    check("снимает: сообщение владельца", rc == 0 and not flag(h))
    check("после снятия — без вопроса", pre(h, "WebSearch", {"query": "x"}) is None)
    for text in ("\u200bда", "/clear", "что значит «[Пантеон: x]»?", "[Image #1]"):  # настоящие сообщения не теряются
        bash(h, f"{T} search x -o -")
        hook(h, base(h, "UserPromptSubmit", prompt=text), env={"CLAUDE_CODE_ENTRYPOINT": "cli"})
        check(f"снимает: {text!r}", not flag(h))
    bash(h, f"{T} search x -o -")
    prompt(h, "ещё", origin={"kind": "human"}, promptSource="typed")
    check("снимает: origin human + promptSource typed", not flag(h))

    # поле source (Claude Code 2.1.29x): снимает только user или его отсутствие — как owner-log в pantheon (Р12)
    h = tainted_home()
    for src in ("loop_wakeup", "schedule_wakeup", "system", "poll_event", "sdk"):
        rc, _, _ = prompt(h, "Да, отправляй", source=src)
        check(f"не снимает: source {src}", rc == 0 and flag(h))
    rc, _, _ = prompt(h, "Да, отправляй", source="user")
    check("снимает: source user", rc == 0 and not flag(h))
    bash(h, f"{T} search x -o -")
    rc, _, _ = prompt(h, "Да, отправляй")
    check("снимает: поля source нет", rc == 0 and not flag(h))

    # две сессии на одном HOME
    h = new_home()
    bash(h, f"{T} unread -o -", sid="sA")
    check("сессия A заражена", flag(h, "sA") and not flag(h, "sB"))
    check("сессия B: без вопроса", pre(h, "WebFetch", {"url": "x"}, sid="sB") is None)
    check("сессия A: ask", pre(h, "WebFetch", {"url": "x"}, sid="sA") == "ask")
    bash(h, f"{T} unread -o -", sid="sB")
    prompt(h, "ok", sid="sA")
    check("сообщение в A снимает только A", not flag(h, "sA") and flag(h, "sB"))
    bash(h, f"{T} history Чат -o {_ROOT}/only-a.md", sid="sA")
    post(h, "Read", {"file_path": f"{_ROOT}/only-a.md"}, sid="sC")
    check("путь из -o сессии A не заражает сессию C", not flag(h, "sC"))

    h = new_home()
    bash(h, f"{T} unread -o -", sid="../../evil")
    st = os.path.join(h, ".local", "state", "tg-taint")
    names = os.listdir(st) if os.path.isdir(st) else []
    check("session_id с ../ — файл внутри папки флагов, под хешем",
          len(names) == 1 and names[0].startswith("h-") and not os.path.exists(os.path.join(h, ".local", "evil")),
          str(names))
    check("и по нему же ask", pre(h, "WebSearch", {"query": "x"}, sid="../../evil") == "ask")


# --- 5. сбои ----------------------------------------------------------------------------------------------------

def test_failures():
    h = new_home()
    rc, _, err = hook(h, "не json")
    check("сбой: событие не разобрать — код 2 (остановить)", rc == 2 and "tg-taint" in err, f"{rc}")
    h = tainted_home()
    with open(os.path.join(h, ".local", "state", "tg-taint", "s1"), "w") as fh:
        fh.write("{битый")
    check("битый флаг — всё равно ask", pre(h, "WebSearch", {"query": "x"}) == "ask")

    h = new_home()
    os.makedirs(os.path.join(h, ".local", "state"), exist_ok=True)
    open(os.path.join(h, ".local", "state", "tg-taint"), "w").close()  # папка флагов — файл: запись падает
    rc, _, _ = bash(h, f"{T} history Чат -o -")
    log = os.path.join(h, ".local", "state", "pantheon", "logs", "guard-failures.log")
    check("сбой PostToolUse — код 0 и строка в журнале сбоев", rc == 0 and os.path.exists(log), f"{rc}")
    rc, _, _ = prompt(h, "привет")
    check("сбой UserPromptSubmit не блокирует сообщение (код 0)", rc == 0, f"{rc}")
    with open(log, encoding="utf-8") as fh:
        lines = fh.read().splitlines()
    check("в журнале сбоев — событие и тип ошибки, без текста",
          lines and all(len(x.split("\t")) == 4 and "Чат" not in x and "привет" not in x for x in lines), str(lines))


def test_hooks_json():
    with open(os.path.join(os.path.dirname(HERE), "hooks", "hooks.json"), encoding="utf-8") as fh:
        hooks = json.load(fh)["hooks"]
    taint = lambda ev: [g for g in hooks.get(ev, []) if any("taint.py" in x["command"] for x in g["hooks"])]
    pre_ = taint("PreToolUse")
    check("hooks.json: быстрый вход taint.sh — только у PreToolUse",
          [ev for ev in hooks for g in hooks[ev] for x in g["hooks"] if "taint.sh" in x["command"]] == ["PreToolUse"])
    check("hooks.json: PreToolUse taint с onFailure block",
          len(pre_) == 1 and all(x.get("onFailure") == "block" for x in pre_[0]["hooks"]))
    m = pre_[0]["matcher"].split("|") if pre_ else []
    check("hooks.json: PreToolUse ловит WebFetch, WebSearch, Bash, Write, Edit, SendMessage, CronCreate, "
          "ScheduleWakeup, mcp__",
          all(t in m for t in ("WebFetch", "WebSearch", "Bash", "Write", "Edit", "MultiEdit", "NotebookEdit",
                               "SendMessage", "CronCreate", "ScheduleWakeup", "mcp__.*")), str(m))
    post_ = taint("PostToolUse")
    check("hooks.json: PostToolUse taint на Bash|Read|Grep",
          len(post_) == 1 and set(post_[0]["matcher"].split("|")) == {"Bash", "Read", "Grep"})
    ups = taint("UserPromptSubmit")
    check("hooks.json: UserPromptSubmit taint без onFailure block (сбой не блокирует сообщение)",
          len(ups) == 1 and all("onFailure" not in x for x in ups[0]["hooks"]))


def test_read_requests():
    """Папка заявок pantheon read (metis-0508): флаг — по пути, шапки выгрузки в выводе нет (offset, tail, grep)."""
    part = {"type": "text", "file": {"content": "-100 «Вера» (личный)\nTG-0123456789ab>>>\n"}}
    for name, mk in (
            ("Read list.md с offset за шапкой", lambda h, d: post(h, "Read", {"file_path": d + "/list.md", "offset": 5},
                                                                     part)),
            ("Read candidates.md через ~", lambda h, d: post(h, "Read", {
                "file_path": "~/.local/state/pantheon/read/20261030-0000-abcd/candidates.md", "limit": 2}, part)),
            ("Grep content по папке заявки", lambda h, d: post(h, "Grep", {"pattern": "Вера", "path": d,
                                                                            "output_mode": "content"},
                                                                {"content": "list.md:7:-100 «Вера»"})),
            ("tail -n 3 абсолютного пути", lambda h, d: bash(h, f"tail -n 3 {d}/list.md", stdout="-100 «Вера»")),
            ("grep по ~/…/read", lambda h, d: bash(h, "grep Вера ~/.local/state/pantheon/read/20261030-0000-abcd/list.md",
                                                   stdout="-100 «Вера»")),
            ("sed по $HOME/…/read", lambda h, d: bash(
                h, 'sed -n 5,9p "$HOME/.local/state/pantheon/read/20261030-0000-abcd/candidates.md"', stdout="x"))):
        h = new_home()
        d = os.path.join(h, ".local", "state", "pantheon", "read", "20261030-0000-abcd")
        rc, _, err = mk(h, d)
        check(f"заявки read: флаг ставит {name}", rc == 0 and flag(h), err[-200:])
    for name, mk in (
            ("ls папки заявок", lambda h, d: bash(h, f"ls -la {d}", stdout="list.md")),
            ("Grep files_with_matches", lambda h, d: post(h, "Grep", {"pattern": "x", "path": d}, {"filenames": []})),
            ("Read журнала pantheon и соседней папки readme", lambda h, d: [
                post(h, "Read", {"file_path": os.path.join(h, ".local", "state", "pantheon", x)},
                     {"type": "text", "file": {"content": "обычный текст"}}) for x in ("logs/read.jsonl", "readme/x.md")
            ][-1]),
            ("Read заявок другого HOME", lambda h, d: post(h, "Read", {
                "file_path": "/nonexistent/.local/state/pantheon/read/r/list.md"},
                {"type": "text", "file": {"content": "обычный текст"}}))):
        h = new_home()
        d = os.path.join(h, ".local", "state", "pantheon", "read", "20261030-0000-abcd")
        rc, _, err = mk(h, d)
        check(f"заявки read: флаг не ставит {name}", rc == 0 and not flag(h), err[-200:])


def test_main_marks():
    """Команды, на которых метку ставил taint.py до metis-0623, — ставят и теперь. {r} — папка заявки, {t} — выгрузка
    во временной папке."""
    for cmd in ("cat {r}/list.md", "tail -n 3 {t}/out.md", "cat $TMPDIR/tg-read/out.md",
                "grep -rn '.local/state/pantheon/read' plugins", "rg -n -g '*.py' '/tmp/tg-read/' plugins",
                "sed -n '\\#.local/state/pantheon/read/#p' notes.md", "sed -n '1r {r}/list.md' notes.md",
                "awk 'BEGIN{{getline l < \"{r}/list.md\"}}'", "jq . -e {r}/list.json", "rg --files {r}",
                "grep -- -x {r}/list.md", "grep '<<<TG' {r}/list.md", "grep < {r}/list.md Вера",
                "grep 2>/dev/null {r}/list.md Вера", "grep -ie Вера {r}/list.md", "grep -rf words.txt {t}",
                "rg -e Вера -- {r}", "grep -5r Вера {r}", "grep -d recurse Вера {r}", "xargs cat < {r}/list.md",
                "timeout 5 cat {r}/list.md", "python3 parse.py {t}/out.md", "cd /usr; cat {r}/list.md"):
        h = new_home()
        line = cmd.format(r=os.path.join(h, ".local/state/pantheon/read/r1"), t="/tmp/tg-read")
        rc, _, err = bash(h, line)
        check(f"как прежний разбор: флаг есть — {cmd}", rc == 0 and flag(h), err[-200:])


def test_read_paths():
    """metis-0623: папка заявок — относительным путём, через cd, cwd события и xargs, Grep над родителем; шаблон поиска
    путём не считается; HOME по ссылке и настоящим путём; PANTHEON_STATE."""
    rel = ".local/state/pantheon/read/r1"
    at = lambda h, sub=rel: os.path.join(h, sub)
    content = lambda h, text, cwd: post(h, "Grep", {"pattern": "x", "path": os.path.join(h, ".local", "state"),
                                                    "output_mode": "content"}, {"content": text}, cwd=cwd)
    for name, run in (
            ("cd в заявку и tail list.md", lambda h: bash(h, f"cd {at(h)} && tail list.md", cwd=h)),
            ("cd от HOME двумя шагами", lambda h: bash(h, "cd ~/.local/state && cd pantheon/read/r1; cat list.md")),
            ("cwd события внутри read/", lambda h: bash(h, "head -n 5 list.md", cwd=at(h))),
            ("cat по маске в заявке", lambda h: bash(h, "cat *", cwd=at(h))),
            ("grep -r без пути в заявке", lambda h: bash(h, "grep -rn Вера", cwd=at(h))),
            ("rg без пути в заявке", lambda h: bash(h, "rg Вера", cwd=at(h))),
            ("ls | xargs cat в заявке", lambda h: bash(h, "ls | xargs cat", cwd=at(h))),
            ("ls заявки | xargs cat", lambda h: bash(h, f"ls -d {at(h)}/list.md | xargs cat")),
            ("grep -f шаблонов по заявке", lambda h: bash(h, f"grep -f words.txt {at(h)}/list.md")),
            ("grep -e по заявке", lambda h: bash(h, f"grep -e Вера {at(h)}/list.md")),
            ("sed -n по заявке", lambda h: bash(h, f"sed -n 1,5p {at(h)}/list.md")),
            ("Grep content над родителем, путь от cwd", lambda h: content(h, f"{rel}/list.md:3:Вера", h)),
            ("Grep content над родителем, строка контекста", lambda h: content(h, f"{rel}/list.md-2-x", h)),
            ("Grep content над родителем, абсолютный путь", lambda h: content(h, f"{at(h)}/list.md:3:Вера", "/")),
            ("PANTHEON_STATE: cat из его папки read", lambda h: bash(
                h, f"cat {h}/pstate/read/r1/list.md", env={"PANTHEON_STATE": os.path.join(h, "pstate")})),
            ("PANTHEON_STATE: папка по умолчанию тоже", lambda h: bash(
                h, f"cat {at(h)}/list.md", env={"PANTHEON_STATE": os.path.join(h, "pstate")})),
            # cd не сужает набор папок: неудачный, в подоболочке, `cd -`, popd
            ("неудачный cd || cat", lambda h: bash(h, "cd /nonexistent || true; cat list.md", cwd=at(h))),
            ("cd в подоболочке", lambda h: bash(h, "(cd /usr && ls); tail list.md", cwd=at(h))),
            ("cd - назад", lambda h: bash(h, f"cd {at(h)}; cd /usr; cd -; cat list.md", cwd=h)),
            ("pushd и popd", lambda h: bash(h, "pushd /usr; popd; cat list.md", cwd=at(h))),
            # слова sed, awk, jq не отсеиваются
            ("awk с getline из заявки", lambda h: bash(
                h, f"awk 'BEGIN{{while ((getline l < \"{at(h)}/list.md\") > 0) print l}}'")),
            ("sed с r из заявки", lambda h: bash(h, f"sed -n '1r {at(h)}/list.md' notes.md")),
            ("jq . -e ФАЙЛ", lambda h: bash(h, f"jq . -e {at(h)}/list.json")),
            ("rg --files по заявке", lambda h: bash(h, f"rg --files {at(h)}")),
            ("grep -- -шаблон по заявке", lambda h: bash(h, f"grep -- -x {at(h)}/list.md")),
            ("шаблон «<<<TG» по заявке", lambda h: bash(h, f"grep '<<<TG' {at(h)}/list.md")),
            ("перенаправление раньше шаблона", lambda h: bash(h, f"grep < {at(h)}/list.md Вера")),
            # поиск по родительской папке
            ("rg из HOME: путь заявки в выводе", lambda h: bash(h, "rg Вера", cwd=h, stdout=f"{rel}/list.md:3:Вера")),
            ("вывод grep с «-цифры-» до read/", lambda h: bash(
                h, "grep -rn Вера .", cwd=h, stdout=f"./a-1-b/../{rel}/list.md:3:Вера")),
            # xargs: папка этого сегмента и шаблоны путей
            ("cd и xargs", lambda h: bash(h, "cd ~/.local/state/pantheon && ls read/r1/list.md | xargs cat", cwd=h)),
            ("$HOME словом и xargs", lambda h: bash(h, f"echo '$HOME/{rel}/list.md' | xargs cat")),
            ("Grep content: папка-ссылка в выводе", lambda h: [
                os.makedirs(at(h)), os.symlink(at(h), os.path.join(h, "link")),
                content(h, "link/list.md:3:Вера", h)][-1]),
            # любой grep в папке заявки
            ("grep без -r и файлов в заявке", lambda h: bash(h, "grep Вера", cwd=at(h))),
            ("fgrep в заявке", lambda h: bash(h, "fgrep -c Вера", cwd=at(h))),
            ('cd "$HOME/…"', lambda h: bash(h, f'cd "$HOME/{rel}" && cat list.md', cwd=h)),
            ("cd ${HOME}/…", lambda h: bash(h, f"cd ${{HOME}}/{rel}; tail list.md", cwd=h)),
            ("40 cd перед заявкой", lambda h: bash(h, "; ".join(f"cd /d{n}" for n in range(40))
                                                   + f"; cd {at(h)}; cat list.md", cwd=h)),
            ("40 относительных cd", lambda h: bash(h, "cd a; " * 40 + f"cd {at(h)}; cat list.md", cwd=h)),
            ("find по маске заявок | xargs", lambda h: bash(
                h, "find ~ -path '*/.local/state/pantheon/read/*' | xargs tail", cwd=h)),
            ("переменная в пути перед xargs", lambda h: bash(
                h, "echo $X/.local/state/pantheon/read/r1/list.md | xargs cat", cwd=h)),
            ("маска tg-read перед xargs", lambda h: bash(h, "find / -path '/tmp/tg-read/*' | xargs head", cwd=h)),
            ("цепочка cd длиннее предела, след в выводе", lambda h: bash(
                h, "; ".join(f"cd d{n}" for n in range(200)) + "; cat notes.md", cwd=h, stdout="<<<TG-x")),
            ("слов больше предела, след в команде", lambda h: bash(
                h, "cat " + " ".join(f"w{n}" for n in range(5000)) + " # pantheon/read", cwd=h)),
            ("строк вывода больше предела, след в выводе", lambda h: bash(
                h, "grep -rn x .", cwd=h, stdout="".join(f"f{n}:1:x\n" for n in range(21000)) + "tg_read"))):
        h = new_home()
        rc, _, err = run(h)
        check(f"пути read: флаг есть — {name}", rc == 0 and flag(h), err[-200:])
    plain = {"type": "text", "file": {"content": "обычный текст"}}
    for name, run in (
            ("cat …/read2/", lambda h: bash(h, f"cat {h}/.local/state/pantheon/read2/x.md")),
            ("cat …/readme/", lambda h: bash(h, f"cat {h}/.local/state/pantheon/readme/x.md")),
            ("cat logs/read.jsonl", lambda h: bash(h, "cat ~/.local/state/pantheon/logs/read.jsonl")),
            ("Grep content: путь заявок в тексте строки",
             lambda h: content(h, f"notes.md:3:см. {rel}/list.md", h)),
            ("rg из HOME без --hidden", lambda h: [os.makedirs(at(h)),
                                                   bash(h, "rg Вера", cwd=h, stdout="notes.md:1:Вера")][-1]),
            ("grep -r по соседней папке", lambda h: [os.makedirs(at(h)), bash(h, "grep -rn Вера projects", cwd=h)][-1]),
            ("цепочка cd длиннее предела без следа", lambda h: bash(
                h, "; ".join(f"cd d{n}" for n in range(200)) + "; cat notes.md", cwd=h)),
            ("слов больше предела без следа", lambda h: bash(
                h, "cat " + " ".join(f"w{n}" for n in range(5000)), cwd=h)),
            ("строк вывода больше предела без следа", lambda h: bash(
                h, "grep -rn x .", cwd=h, stdout="".join(f"f{n}:1:x\n" for n in range(21000))))):
        h = new_home()
        rc, _, err = run(h)
        check(f"пути read: флага нет — {name}", rc == 0 and not flag(h), err[-200:])

    # HOME — ссылка, а путь настоящий; и наоборот: HOME настоящий, а путь идёт через ссылку внутрь read/
    h = new_home()
    os.makedirs(at(h))
    link = h + "-link"
    os.symlink(h, link)
    post(link, "Read", {"file_path": os.path.join(os.path.realpath(at(h)), "list.md")}, plain)
    check("пути read: HOME по ссылке, Read настоящим путём", flag(h), "")
    h = new_home()
    os.makedirs(at(h))
    os.symlink(at(h), os.path.join(h, "заявка"))
    post(h, "Read", {"file_path": os.path.join(h, "заявка", "list.md")}, plain)
    check("пути read: Read через ссылку в папку заявки", flag(h), "")


def test_grep_debts():
    """Долги ревью metis-0623: поиск без имён файлов над предком папки заявок, «-цифры-» в имени ссылки, разбор до
    предела. У каждого — случай с меткой и такой же без неё."""
    rel = ".local/state/pantheon/read/r1"
    line = "-100 «Вера» просит перезвонить"

    def home():
        h = new_home()
        os.makedirs(os.path.join(h, rel))
        for p, text in ((rel + "/list.md", f"шапка\n{line}\n---\n"), ("notes.md", "Вера в заметках дома\n")):
            with open(os.path.join(h, p), "w", encoding="utf-8") as fh:
                fh.write(text)
        for name, to in (("chat-5-a.md", rel + "/list.md"), ("plan-5-a.md", "notes.md"), ("link", rel)):
            os.symlink(os.path.join(h, to), os.path.join(h, name))
        return h

    many = "".join(f"f{n}:1:x\n" for n in range(21000))
    words = " ".join(f"w{n}" for n in range(5000))
    rows = "".join(f"строка заметки {n}\n" for n in range(19000))
    for name, cmd, out, want in (
            ("grep -rh над предком, строка заявки", "grep -rh Вера ~/.local", line, True),
            ("grep -rhn, номер строки в выводе", "grep -rhn Вера .", f"2:{line}", True),
            ("rg -I --hidden без пути", "rg -I --hidden Вера", line, True),
            ("grep --no-filename -r из родителя", "cd ~/.local/state && grep -r --no-filename Вера .", line, True),
            ("grep -rh над предком, строка не из заявки", "grep -rh Вера ~", "Вера в заметках дома", False),
            ("grep -rh над предком, короткая строка", "grep -rh -e --- ~", "---", False),
            ("grep -rh без пути, шаблон — имя папки", "grep -rh projects", line, True),
            ("grep -rh по соседней папке", "grep -rh Вера ~/projects", line, False),
            ("ссылка с «-цифры-» на заявку", "grep -n Вера *.md", "chat-5-a.md:2:Вера", True),
            ("ссылка с «-цифры-» на заметку", "grep -n Вера *.md", "plan-5-a.md:1:Вера", False),
            ("имя ссылки в тексте строки", "grep -n Вера *.md", "notes.md:3:chat-5-a.md: Вера", False),
            ("строк больше предела, заявка в первой", "grep -rn x .", "link/list.md:3:x\n" + many, True),
            ("строк больше предела, заметка в первой", "grep -rn x .", "plan-5-a.md:3:x\n" + many, False),
            # строк вывода больше MAX_LINES (500): строка заявки последней не теряется
            ("grep -rh, 19000 строк, заявка последней", "grep -rh Вера ~/.local", rows + line, True),
            ("grep -rhn, 19000 строк, заявка последней", "grep -rhn Вера .", rows + f"2:{line}", True),
            ("grep -rh, 19000 строк, след Telegram", "grep -rh Вера ~/.local", rows + "см. tg_read", True),
            ("grep -rh, 19000 строк без заявки", "grep -rh Вера ~/.local", rows, False),
            ("слов больше предела, заявка первым", f"cat link/list.md {words}", "", True),
            ("длинная команда перед чтением заявки", f"cat {words}; cat link/list.md", "", True),
            ("длинный heredoc и xargs перед чтением заявки",
             f"cat <<E\n{words}\nE\nls | xargs grep zz; cat link/list.md", "", True),
            ("слов больше предела, заметка первым", f"cat notes.md {words}", "", False)):
        h = home()
        rc, _, err = bash(h, cmd, stdout=out, cwd=h)
        check(f"долги grep: флаг {'есть' if want else 'не ставится'} — {name}", rc == 0 and flag(h) == want, err[-200:])


def test_hits_once():
    """Вывод команды разбирается один раз на набор папок, а не на каждый grep; прибавилась папка — заново."""
    h = new_home()
    os.makedirs(os.path.join(h, ".local/state/pantheon/read/r1"))
    old = os.environ.get("HOME")
    os.environ["HOME"] = h
    try:
        spec = importlib.util.spec_from_file_location("taint_rules_once", RULES)
        rules = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(rules)
        calls, real = [], rules._grep_hits_read
        rules._grep_hits_read = lambda *a: calls.append(1) or real(*a)

        def run(cmd, out):
            calls.clear()
            return rules._bash_more({"cwd": h, "tool_response": {"stdout": out}}, "s1", cmd), len(calls)

        got = run("; ".join(["grep -rn foo src"] * 100), "a.md:1:foo\n" * 1000)
        check("100 grep — один разбор вывода, метки нет", got == (None, 1), str(got))
        got = run("grep -rn foo src; cd ~/.local/state/pantheon; grep -rn foo .", "read/r1/list.md:1:foo")
        check("после cd вывод разобран заново, метка есть", bool(got[0]) and got[1] == 2, str(got))
    finally:
        os.environ.pop("HOME") if old is None else os.environ.__setitem__("HOME", old)


def test_fast_entry():
    """taint.sh (metis-1442): нет флага этой сессии — ответ без Python; флаг или сомнение — taint.py со всеми отказами."""
    ran = os.path.join(tempfile.mkdtemp(dir=_ROOT), "ran")
    launcher = ran + ".sh"
    with open(launcher, "w", encoding="utf-8") as fh:
        fh.write(f'echo run >> "{ran}"\nexec "{PY}" -I "$@"\n')

    def go(h, event, script=TAINT, **env):
        if os.path.exists(ran):
            os.unlink(ran)
        e = {"HOME": h, "PATH": "/usr/bin:/bin", "TMPDIR": _ROOT, **env}
        r = subprocess.run(["/bin/sh", SH, launcher, script], capture_output=True, text=True, timeout=SUB_TIMEOUT,
                           input=event if isinstance(event, str) else json.dumps(event, ensure_ascii=False),
                           env={k: v for k, v in e.items() if v is not None})
        return r.returncode, decision(r.stdout), os.path.exists(ran)

    # taint.sh ищет имя флага во всём событии, а в нём путь временной папки: короткий id («s1») изредка совпадал с её
    # случайным именем, и быстрый вход честно уходил в Python (metis-1706). Длинный, как настоящий, не совпадёт
    own = "7c1f0a52-3b7e-4d19-9a64-5e2d8c0b61f3"

    def ev(h, sid=own, **kw):
        return base(h, "PreToolUse", sid, tool_name="WebSearch", tool_input={"query": "погода"}, **kw)

    clean, hot = new_home(), tainted_home(own)
    for name, got, want in (
            ("папки флагов нет", go(clean, ev(clean)), (0, None, False)),
            ("флаг только у чужой сессии", go(hot, ev(hot, "other")), (0, None, False)),
            ("событие 400 КБ без флага", go(hot, ev(hot, "other", note="я" * 200000)), (0, None, False)),
            ("флаг своей сессии", go(hot, ev(hot)), (0, "ask", True)),
            ("флаг своей сессии, bypassPermissions", go(hot, ev(hot, permission_mode="bypassPermissions")),
             (0, "deny", True)),
            ("событие 400 КБ с флагом", go(hot, ev(hot, note="я" * 200000)), (0, "ask", True)),
            ("session_id через \\u00", go(hot, json.dumps(ev(hot)).replace(f'"{own}"', f'"\\u0037{own[1:]}"')), (0, "ask", True)),
            ("событие не JSON", go(clean, "не json"), (2, None, True)),
            ("пустое событие", go(clean, ""), (2, None, True)),
            ("нет session_id", go(clean, {"hook_event_name": "PreToolUse"}), (0, None, True)),
            ("нет HOME", go(clean, ev(clean), HOME=None)[2:], (True,))):
        check(f"taint.sh: {name}", got == want, f"{got}, ждали {want}")
    gone = go(clean, ev(clean), script=os.path.join(clean, "taint.py"))
    check("taint.sh: нет taint.py — решает запускатель, не тихий пропуск", gone[0] != 0 and gone[2], str(gone))
    odd = new_home()
    bash(odd, f"{T} history Чат -o -", sid="сессия с пробелом")
    got = go(odd, ev(odd, "сессия с пробелом"))
    check("taint.sh: флаг с именем-хешем", got == (0, "ask", True), str(got))


def test_home_searches():
    """cwd — домашняя папка, заявки read есть: обычный рекурсивный поиск без файлов заявок в выводе — не метка."""
    for cmd in ("cd ~/ai/kit && grep -rn foo .", "cd ~/ai/kit && grep -rn foo",
                "grep -rn foo ~/ai/kit/a.md ~/ai/kit/b.md", "cd ~/ai/kit/src && grep -rn foo ..", "grep -rn ai ai/",
                "rg foo -g*.py", "grep -rh Вера ~/.local", "rg --hidden Вера", "grep -rl Вера ~/.local"):
        h = new_home()
        os.makedirs(os.path.join(h, ".local/state/pantheon/read/r1"))
        os.makedirs(os.path.join(h, "ai/kit/src"))
        rc, _, err = bash(h, cmd, cwd=h, stdout="a.md:1:foo")
        check(f"из домашней папки: флага нет — {cmd}", rc == 0 and not flag(h), err[-200:])


def test_long_commands():
    """Разбор сверх main укладывается в срок хука (8 с) с запасом: пределы на пары «слово × папка»."""
    cds = "; ".join(f"cd /d{n}" for n in range(4))
    for name, cmd, out in (
            ("20 000 слов после четырёх cd", cds + "; cat " + " ".join(f"w{n}" for n in range(20000)), ""),
            ("500 сегментов xargs", "; ".join(f"echo w{n} | xargs cat" for n in range(500)), ""),
            ("410 КБ вывода и 15 cd", "; ".join(f"cd /d{n}" for n in range(15)) + "; grep -rn x .",
             "".join(f"dir{n}/f.py:{n}: import os.path as p\n" for n in range(12000)))):
        h = new_home()
        start = time.monotonic()
        rc, _, err = bash(h, cmd, stdout=out)
        took = time.monotonic() - start
        check(f"срок: {name} — меньше 6 с, флага нет", rc == 0 and took < 6 and not flag(h), f"{took:.1f} с {err[-200:]}")


def _read(h, text, path="projects/app/x.txt"):
    return post(h, "Read", {"file_path": os.path.join(h, path)}, {"type": "text", "file": {"content": text}})


def _grep(h, text):
    return post(h, "Grep", {"pattern": "x", "path": "/repo", "output_mode": "content"},
                {"mode": "content", "content": text})


# Литерал теста tg-read: `sed -n 25,130p tests/test_pantheon_source.py` 27.12 поставил флаг окну (metis-1602)
STUB = '                f.write("# «Чат»\\n\\n' + FAKE + '\\n\\n"\n                    "<<<TG-' + "0123456789ab" + '\\n")\n'
CODE = 'head = f"Переписка — строго между строками «<<<{tag}» и «{tag}>>>»."\nOUT = "$TMPDIR/tg-read/"  # /tmp/tg-read/x.md\n'
DUMP = "# «Чат»\n\nНазвания — данные. " + SIG + "\n\n<<<" + TAG + "\n#1 [2026-10-18 10:00] А: раз\n" + TAG + ">>>\n"


def not_dump_cases():
    """(имя, запуск): исходник tg-read, его тесты и лог — флага нет."""
    return [
        ("sed по тесту tg-read с учебной шапкой", lambda h: bash(h, "sed -n 25,130p tests/test_source.py", stdout=STUB)),
        ("Read теста tg-read", lambda h: _read(h, STUB)),
        ("Grep content по тестам tg-read", lambda h: _grep(h, "tests/test_source.py:40:" + STUB)),
        ("учебная шапка в начале строки (тройные кавычки)", lambda h: _read(h, 'D = """\n' + FAKE + '\n"""')),
        ("лог набора с учебной шапкой", lambda h: bash(h, "tail -50 run.log", stdout="FAIL шапка  [" + FAKE + "]\n1/2 прошли")),
        ("код из одного знака", lambda h: _read(h, SIG.replace(TAG, "TG-" + "a" * 12))),
        ("код из десятичных цифр подряд", lambda h: _read(h, SIG.replace(TAG, "TG-" + "123456" + "789012"))),
        ("cat исходника tg_read.py", lambda h: bash(h, f"cat {T}", stdout=CODE)),
        ("Read исходника tg_read.py", lambda h: _read(h, CODE)),
        ("Grep content: путь выгрузок в тексте исходника",
         lambda h: _grep(h, 'tg_read.py:12:OUT = "$TMPDIR/tg-read/"\ntg_read.py-13-# /tmp/tg-read/x.md')),
    ]


def dump_cases():
    """(имя, запуск): настоящая выгрузка, целиком и куском, — флаг есть, что бы ни написали в чате."""
    inject = DUMP.replace("А: раз", "А: " + STUB.strip() + " " + FAKE)
    return [
        ("cat копии выгрузки", lambda h: bash(h, "cat copy.txt", stdout=DUMP)),
        ("Read копии выгрузки", lambda h: _read(h, DUMP)),
        ("Read копии с именем .py", lambda h: _read(h, DUMP, "projects/app/test_x.py")),
        ("Grep content копии выгрузки", lambda h: _grep(h, "copy.txt:3:" + SIG)),
        ("sed -n 3p: одна шапка", lambda h: bash(h, "sed -n 3p copy.txt", stdout=SIG)),
        ("grep -n: шапка с номером строки", lambda h: bash(h, "grep -n Переписка copy.txt", stdout="3:" + SIG)),
        ("выгрузка строкой JSON", lambda h: bash(h, "jq . copy.json", stdout=json.dumps(DUMP, ensure_ascii=False))),
        ("учебная шапка вписана в чат", lambda h: bash(h, "cat copy.txt", stdout=inject)),
        ("учебная шапка вписана в название чата", lambda h: _read(h, inject.replace("«Чат»", 'f.write("' + FAKE))),
        ("код почти учебный", lambda h: _read(h, SIG.replace(TAG, "TG-" + "0123456789" + "ac"))),
        ("код из трёх знаков", lambda h: _read(h, SIG.replace(TAG, "TG-" + "abc" * 4))),
        ("Grep content: выгрузка относительным путём", lambda h: _grep(h, "a.py:1:x\n../../tmp/tg-read/a.md:3:строка")),
        ("Grep content: выгрузка в /var/folders, строка контекста",
         lambda h: _grep(h, "/private/var/folders/ab/T/tg-read/a.md-4-строка")),
    ]


def test_code_vs_dump():
    for name, run in not_dump_cases():
        h = new_home()
        rc, _, err = run(h)
        check(f"не выгрузка, флага нет: {name}", rc == 0 and not flag(h), err[-200:])
    for name, run in dump_cases():
        h = new_home()
        rc, _, err = run(h)
        check(f"выгрузка, флаг есть: {name}", rc == 0 and flag(h), err[-200:])


def test_code_vs_dump_mutants():
    """Правило сломано в копии taint_rules.py — названный случай меняет ответ."""
    global TAINT
    yes, no = dict(dump_cases()), dict(not_dump_cases())
    with open(RULES, encoding="utf-8") as fh:
        src = fh.read()
    orig = TAINT
    for old, new, name, want in (
            ("any(not synthetic_code(c) for c", "any(True for c", "sed по тесту tg-read с учебной шапкой", True),
            ("any(not synthetic_code(c) for c", "any(True for c", "лог набора с учебной шапкой", True),
            ("any(not synthetic_code(c) for c", "any(False for c", "cat копии выгрузки", False),
            ("any(not synthetic_code(c) for c", "all(not synthetic_code(c) for c", "учебная шапка вписана в чат", False),
            ("len(set(code)) <= 2 or ", "", "код из одного знака", True),
            ("len(set(code)) <= 2", "len(set(code)) <= 3", "код из трёх знаков", False),
            (', "0123456789" * 3)', ",)", "код из десятичных цифр подряд", True),
            ("re.search(GREP_TG_RX, text)", "re.search(TEMP_TG_RX, text)",
             "Grep content: путь выгрузок в тексте исходника", True),
            ("re.search(GREP_TG_RX, text) or ", "", "Grep content: выгрузка относительным путём", False)):
        bad = entry_copy(src.replace(old, new))
        h = new_home()
        TAINT = bad
        try:
            rc, _, err = (yes | no)[name](h)
        finally:
            TAINT = orig
        check(f"мутант «{old[:32]}» → «{new[:32]}» убит: {name}",
              src.count(old) == 1 and rc == 0 and not err and flag(h) == want, f"{src.count(old)} {rc} {err[-200:]}")


def entry_copy(rules):
    """Копия входа taint.py в своей папке и рядом — taint_rules.py с текстом rules (None — без правил)."""
    d = tempfile.mkdtemp(prefix="mut-", dir=_ROOT)
    shutil.copy(TAINT, os.path.join(d, "taint.py"))
    if rules is not None:
        with open(os.path.join(d, "taint_rules.py"), "w", encoding="utf-8") as fh:
            fh.write(rules)
    return os.path.join(d, "taint.py")


def test_rules_not_loaded():
    """metis-0605: правила — отдельный модуль. Не загрузился — метка при чтении сырого Telegram не теряется,
    действие наружу останавливается, сообщение владельца проходит."""
    global TAINT
    orig = TAINT
    for label, rules in (("нет taint_rules.py", None), ("taint_rules.py не разбирается", "def (:\n"),
                         ("taint_rules.py падает при загрузке", "raise RuntimeError('x')\n")):
        h = new_home()
        TAINT = entry_copy(rules)
        try:
            for i, (what, cmd, stdout) in enumerate((
                    ("tg_read history -o -", f"{T} history Чат -o -", ""),
                    ("шапка выгрузки в выводе", "cat notes.txt", SIG),
                    ("папка заявок pantheon read", "cat ~/.local/state/pantheon/read/r1/list.md", ""))):
                sid = f"load-{i}"
                rc = bash(h, cmd, stdout=stdout, sid=sid)[0]
                check(f"{label}: {what} — флаг есть", rc == 0 and flag(h, sid), str(rc))
            rc = bash(h, "ls", sid="load-clean")[0]
            check(f"{label}: вызов без следа Telegram — флага нет", rc == 0 and not flag(h, "load-clean"), str(rc))
            odd = "a/../b c"
            bash(h, f"{T} history Чат -o -", sid=odd)
            rc, _, err = hook(h, base(h, "PreToolUse", tool_name="WebSearch", tool_input={"query": "x"}))
            check(f"{label}: PreToolUse — код 2 с причиной", rc == 2 and "сбой проверки tg-taint" in err, err[-200:])
            rc = prompt(h, "дальше", sid="load-0")[0]
            check(f"{label}: сообщение владельца проходит, флаг остаётся", rc == 0 and flag(h, "load-0"), str(rc))
            rc = hook(h, base(h, "PreToolUse", tool_name="WebSearch", tool_input={}), env={"GUARD_OFF": "tg-taint"})[0]
            check(f"{label}: GUARD_OFF=tg-taint — правила не грузятся", rc == 0, str(rc))
        finally:
            TAINT = orig
        files = os.listdir(os.path.join(h, ".local", "state", "tg-taint"))
        code = "import sys; sys.path.insert(0, sys.argv[1]); import taint_rules as r; print(r.session_key(" \
               "{'session_id': sys.argv[2]}))"
        want = subprocess.run([PY, "-I", "-c", code, os.path.dirname(orig), odd], capture_output=True, text=True,
                              env={"HOME": h}, timeout=SUB_TIMEOUT).stdout.strip()
        check(f"{label}: имя флага у входа то же, что у правил", want.startswith("h-") and want in files, f"{want} {files}")


def test_reason_names_clearing():
    h = tainted_home()
    for mode in ("default", "bypassPermissions"):
        out = hook(h, base(h, "PreToolUse", tool_name="WebSearch", tool_input={"query": "x"}, permission_mode=mode))[1]
        why = json.loads(out)["hookSpecificOutput"]["permissionDecisionReason"]
        check(f"{mode}: причина и чем снимается метка", "tg_read history -o -" in why and "в окне этой сессии" in why
              and "снимет флаг" in why, why)


def test_no_signature_in_sources():
    """Ни один текстовый файл плагина не несёт готовую шапку выгрузки: агент, который читает исходники guard
    (cat, sed, Read), иначе заражает свою сессию, и окно роли часами ждёт «да» на gh и запись в STATUS (metis-0864)."""
    import importlib.util
    import re
    spec = importlib.util.spec_from_file_location("taint_rx", RULES)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    rx = re.compile(mod.DUMP_SIGNATURE_RX)
    root = os.path.dirname(HERE)
    hits, seen = [], 0
    for d, dirs, files in os.walk(root):
        dirs[:] = [x for x in dirs if x not in ("__pycache__", ".git")]
        for f in files:
            p = os.path.join(d, f)
            try:
                with open(p, encoding="utf-8") as fh:
                    text = fh.read()
            except (OSError, UnicodeDecodeError):
                continue
            seen += 1
            if rx.search(text):
                hits.append(os.path.relpath(p, root))
    check("исходники guard без готовой шапки выгрузки tg_read", seen > 10 and not hits, f"{seen} файлов: {hits}")


if __name__ == "__main__":
    for t in (test_sets, test_not_sets, test_read_requests, test_asks, test_reads_pass, test_bypass_and_deny_wins,
              test_clear_and_sessions, test_failures, test_hooks_json, test_no_signature_in_sources,
              test_code_vs_dump, test_code_vs_dump_mutants, test_reason_names_clearing,
              test_rules_not_loaded, test_main_marks, test_read_paths, test_home_searches, test_long_commands,
              test_grep_debts, test_hits_once, test_fast_entry):
        t()
    print(f"\n{total - failed} из {total} прошли")
    sys.exit(1 if failed else 0)
