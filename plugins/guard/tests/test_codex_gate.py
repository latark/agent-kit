#!/usr/bin/env python3
"""Переходник Codex → guard, hooks/codex_gate.py (metis-1710).

Запуск: python3 -I plugins/guard/tests/test_codex_gate.py  (код выхода 0 — все прошли)
- разбор apply_patch: добавление, правка, перенос, удаление, heredoc, CRLF; неразобранное — отказ;
- патч → события Claude Code: путь от cwd, Edit с куском, который guard может приложить к файлу, удаление — Write и rm;
- набор обработчиков — из hooks.json: matcher, самый строгий ответ, ask → отказ, сбой и таймаут → отказ;
- PostToolUse и UserPromptSubmit не отказывают; настоящий hooks.json на временном HOME: запреты guard, mcp_gate и taint;
- круг 2: файл назван дважды, кусок не лёг, типографские знаки, концы строк — как в file_update.rs Codex 0.179;
- apply_patch через оболочку — отказ, поиск этого слова — нет; hooks.json и config.toml Codex, файлы guard (metis-1714);
- круг 4: команды codex, которые выключают хуки; permissions.deny владельца; `..` после ссылки; обёртки с флагами;
- мутанты внутри теста: ask и сбой как пропуск, без события rm, без отказа на повтор файла и на неточный кусок.
Codex, сеть и настоящий HOME не трогаются."""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
HOOKS = os.path.join(os.path.dirname(HERE), "hooks")
GATE = os.path.join(HOOKS, "codex_gate.py")
ROOT = os.path.realpath(tempfile.mkdtemp(prefix="codex-gate-"))
HOME = os.path.join(ROOT, "home")
WORK = os.path.join(ROOT, "work")
os.makedirs(HOME)
os.makedirs(WORK)
ENV = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE", "PANTHEON", "GUARD", "CODEX"))} | {"HOME": HOME}
with open(GATE, encoding="utf-8") as fh:
    SRC = fh.read()
results = []


def check(name, cond, extra=""):
    results.append(bool(cond))
    print(("ok   " if cond else "FAIL ") + name + ("" if cond else f"  {extra}"))


def load(src=SRC):
    m = importlib.util.module_from_spec(importlib.util.spec_from_file_location("codex_gate_t", GATE))
    exec(compile(src, GATE, "exec"), m.__dict__)
    return m


G = load()


def patch(*lines):
    return "\n".join(["*** Begin Patch", *lines, "*** End Patch"])


def refused(fn, *args):
    try:
        fn(*args)
    except G.Refuse:
        return True
    return False


def put(rel, text):
    path = os.path.join(WORK, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write(text)
    return path


def event(tool, given, name="PreToolUse", **more):
    return {"session_id": "s-1", "turn_id": "t", "transcript_path": None, "cwd": WORK, "hook_event_name": name,
            "model": "m", "permission_mode": "default", "tool_name": tool, "tool_input": given, "tool_use_id": "u", **more}


def run(ev, gate=GATE):
    raw = ev if isinstance(ev, bytes) else json.dumps(ev).encode()
    r = subprocess.run([sys.executable, "-I", gate], input=raw, capture_output=True, env=ENV, cwd=WORK, timeout=60)
    return r.returncode, r.stdout.decode(), r.stderr.decode()


# --- разбор патча ------------------------------------------------------------------------------------------------------
ops = G.parse_patch(patch("*** Add File: a b.txt", "+one", "+", "*** Update File: c.py", "*** Move to: d/e.py", "@@ def f():",
                          " x", "-y", "+z", "*** End of File", "*** Delete File: old.txt"))
check("разбор: добавление, правка с переносом, удаление",
      [(o["kind"], o["path"], o["move"]) for o in ops] == [("add", "a b.txt", None), ("update", "c.py", "d/e.py"),
                                                           ("delete", "old.txt", None)], ops)
check("разбор: строки добавления и кусок правки", ops[0]["lines"] == ["one", ""]
      and ops[1]["chunks"] == [{"context": "def f():", "old": ["x", "y"], "new": ["x", "z"], "same": [(0, 0)], "eof": True}], ops)
body = patch("*** Update File: a", "-1", "+2")
check("разбор: кусок без @@, heredoc и CRLF — тот же патч",
      G.parse_patch(body) == G.parse_patch(f"<<'EOF'\n{body}\nEOF") == G.parse_patch(body.replace("\n", "\r\n")))
check("разбор: заголовок с отступом внутри правки — контекст, а не новый файл",
      len(G.parse_patch(patch("*** Update File: a", "-1", " *** Delete File: b"))) == 1)
check("разбор: заголовок с отступом после добавления — новый файл",
      len(G.parse_patch(patch("*** Add File: a", "+1", "  *** Delete File: b"))) == 2)
for name, text in {"пустой": patch(), "без конца": "*** Begin Patch\n*** Add File: a\n+1", "не патч": "привет",
                   "чужой заголовок": patch("*** Rename File: a"), "строка вне куска": patch("*** Add File: a", "1"),
                   "правка без изменений": patch("*** Update File: a"),
                   "мусор в правке": patch("*** Update File: a", "@@", "-1", "?")}.items():
    check(f"разбор: {name} — отказ", refused(G.parse_patch, text))

# --- патч → события ----------------------------------------------------------------------------------------------------
path = put("m.txt", "a\nx\nb\nx\nc\n")
calls = G.patch_calls(patch("*** Update File: m.txt", "@@ b", "-x", "+y"), WORK)
got = calls[0][1]
with open(path, encoding="utf-8") as fh:
    now = fh.read()
check("правка → Edit: старый текст в файле один раз, итог — как у Codex", calls[0][0] == "Edit" and len(calls) == 1
      and now.count(got["old_string"]) == 1
      and now.replace(got["old_string"], got["new_string"]) == "a\nx\nb\ny\nc\n", calls)
check("правка: путь — от cwd события", got["file_path"] == path)
moved = G.patch_calls(patch("*** Update File: m.txt", "*** Move to: n/k.txt", "@@", "-c", "+d"), WORK)
check("перенос → Edit старого, Write нового целиком, удаление старого",
      [(t, i.get("file_path", i.get("command"))) for t, i in moved]
      == [("Edit", path), ("Write", os.path.join(WORK, "n/k.txt")), ("Write", path), ("Bash", f"rm -- {path}")]
      and moved[1][1]["content"] == "a\nx\nb\nx\nd\n", moved)
gone = G.patch_calls(patch("*** Delete File: /x/a b'c"), WORK)
check("удаление → пустой Write и rm с кавычками, путь от корня — как есть",
      gone == [("Write", {"file_path": "/x/a b'c", "content": ""}), ("Bash", {"command": "rm -- '/x/a b'\"'\"'c'"})], gone)


def why(*lines, gate=G):
    """Текст отказа или None — патч принят."""
    try:
        gate.patch_calls(patch(*lines), WORK)
    except gate.Refuse as e:
        return str(e)
    return None


# кусок не лёг или файла нет — отказ, частичный текст полным Write не уходит
put("low.txt", "a\n")
for name, lines in {"файла нет": ["*** Update File: нет.txt", "-1", "+2"], "строк нет в файле": ["*** Update File: low.txt", "-z", "+2"],
                    "с переносом": ["*** Update File: low.txt", "*** Move to: new.txt", "-z", "+2"],
                    "нет места @@": ["*** Update File: low.txt", "@@ def g():", "-a", "+2"],
                    "второй кусок выше первого": ["*** Update File: m.txt", "@@", "-c", "+C", "@@", "-a", "+A"],
                    "не в конце файла": ["*** Update File: m.txt", "@@", "-a", "+A", "*** End of File"]}.items():
    check(f"правка не ложится ({name}) — отказ", "не ложится" in (why(*lines) or ""), why(*lines))

# один файл — одно действие
os.symlink(WORK, os.path.join(ROOT, "link"))
TWICE = ["*** Update File: low.txt", "-a", "+b"]
for name, lines in {"правка и удаление": [*TWICE, "*** Delete File: low.txt"], "две правки": TWICE * 2,
                    "другой регистр": [*TWICE, "*** Delete File: LOW.txt"], "через ..": [*TWICE, "*** Delete File: x/../low.txt"],
                    "через ссылку": [*TWICE, f"*** Delete File: {ROOT}/link/low.txt"],
                    "цель переноса": ["*** Update File: low.txt", "*** Move to: k.txt", "-a", "+b", "*** Add File: k.txt", "+1"],
                    "перенос в себя": ["*** Update File: low.txt", "*** Move to: ./low.txt", "-a", "+b"]}.items():
    check(f"файл назван дважды ({name}) — отказ", why(*lines) == "разбейте патч: один файл — одно действие", why(*lines))
check("разные файлы одним патчем — можно", why(*TWICE, "*** Delete File: m.txt", "*** Add File: k.txt", "+1") is None)

# законные правки: итог — тот же, что пишет Codex (compute_replacements, SourceFile)
P = lambda text, *lines: G.patched(text, G.parse_patch(patch("*** Update File: f", *lines))[0]["chunks"])  # noqa: E731
for name, got, want in (
        ("типографские знаки в файле", P("a\n— «x» “y”\u00a0z\nb\n", ' - «x» "y" z', "-b", "+c"), "a\n— «x» “y”\u00a0z\nc\n"),
        ("пробелы в конце и по краям", P("  a  \nb\n", " a", "-b", "+c"), "  a  \nc\n"),
        ("CRLF сохраняется", P("a\r\nb\r\n", " a", "-b", "+c"), "a\r\nc\r\n"),
        ("смешанные концы строк", P("a\nb\r\nc\n", " a", " b", "-c", "+d"), "a\nb\r\nd\n"),
        ("последняя строка без перевода", P("a\nb", "-b", "+c"), "a\nc\n"),
        ("пустой файл — добавление", P("", "+a"), "a\n"),
        ("добавление — в конец, поиск дальше не сдвинут", P("a\nb\n", "@@", "+z", "@@", "-a", "+A"), "A\nb\nz\n"),
        ("*** End of File — последнее совпадение", P("x\ny\nx\n", "-x", "+z", "*** End of File"), "x\ny\nz\n"),
        ("пустая последняя строка куска — конец файла", P("a\nb\n", "-b", "+c", " "), "a\nc\n"),
        ("два куска по исходному тексту", P("a\nb\na\n", "@@", "-a", "+b", "@@", "-b", "+c"), "b\nc\na\n")):
    check(f"правка ложится: {name}", got == want, repr(got))
check("после *** End of File строка куска — отказ", refused(G.parse_patch, patch("*** Update File: a", "-1", "*** End of File", "+2")))
check("пустой путь — отказ", refused(G.patch_calls, patch("*** Update File: a", "*** Move to:  ", "-1"), WORK)
      or refused(G.patch_calls, patch("*** Update File: a", "*** Move to: \0", "-1"), WORK))

# --- matcher -----------------------------------------------------------------------------------------------------------
check("matcher: имена через | — точно, иначе регулярка, пусто — всё",
      G.matches("Bash|Write", "Write") and not G.matches("Bash|Write", "WriteX") and G.matches("mcp__.*", "mcp__a__b")
      and not G.matches("^mcp__x__.*$", "mcp__y__b") and all(G.matches(m, "Q") for m in (None, "", "*")))

# --- поддельный набор обработчиков: самый строгий ответ, ask, сбой, таймаут ----------------------------------------------
DENY = "cat >/dev/null; echo причина-запрета >&2; exit 2"
SAY = "cat >/dev/null; printf '%s' '{\"hookSpecificOutput\":{\"permissionDecision\":\"{}\",\"permissionDecisionReason\":\"почему\"}}'"
ASK, ALLOW = SAY.replace("{}", "ask"), SAY.replace("{}", "allow")


def fake(*commands, name="PreToolUse", matcher="Bash", src=SRC):
    """Копия переходника со своим hooks.json → путь; срок обработчиков — 1 с."""
    folder = os.path.join(tempfile.mkdtemp(dir=ROOT), "hooks")
    os.makedirs(folder)
    assert "\nTOTAL = 11 " in src
    with open(os.path.join(folder, "codex_gate.py"), "w", encoding="utf-8") as fh:
        fh.write(src.replace("\nTOTAL = 11 ", "\nTOTAL = 1 "))
    group = {"matcher": matcher, "hooks": [{"type": "command", "command": c, "timeout": 10} for c in commands]}
    with open(os.path.join(folder, "hooks.json"), "w", encoding="utf-8") as fh:
        json.dump({"hooks": {name: [group]}}, fh)
    return os.path.join(folder, "codex_gate.py")


LS = event("Bash", {"command": "ls"})
check("все пропустили — код 0 без вывода (allow Codex не понимает)", run(LS, fake("cat >/dev/null", ALLOW)) == (0, "", ""))
code, out, err = run(LS, fake(ALLOW, ASK, DENY))
check("самый строгий: deny сильнее ask и allow", code == 2 and err.strip() == "причина-запрета", err)
code, out, err = run(LS, fake(ALLOW, ASK))
check("ask → отказ с текстом про владельца и причиной", code == 2 and "нужен вопрос владельцу" in err and "почему" in err, err)
code, out, err = run(LS, fake("exit 1"))
check("сбой обработчика — отказ", code == 2 and "код 1" in err, err)
code, out, err = run(LS, fake("sleep 30"))
check("таймаут обработчика — отказ", code == 2 and "не ответила" in err, err)
check("не подошёл matcher — обработчик не зовётся", run(event("update_plan", {}), fake(DENY))[0] == 0)
broken = fake(DENY)
os.remove(os.path.join(os.path.dirname(broken), "hooks.json"))
check("нет hooks.json — отказ", run(LS, broken)[0] == 2)
seen = os.path.join(ROOT, "seen")
os.makedirs(seen)
run(event("apply_patch", {"command": patch("*** Add File: 1", "+a", "*** Delete File: 2")}),
    fake(f"cat > '{seen}'/$$; echo \"$GUARD_BRANCH\" >> '{seen}.env'", matcher="Write|Bash"))   # идут сразу: файл у каждого свой
names = []
for f in os.listdir(seen):
    with open(os.path.join(seen, f), encoding="utf-8") as fh:
        names.append(json.load(fh)["tool_name"])
names.sort()
check("каждый файл патча — своё событие", names == ["Bash", "Write", "Write"], names)
with open(seen + ".env", encoding="utf-8") as fh:
    check("обработчики получают GUARD_BRANCH=1: guard не молчит из-за управляемых настроек", set(fh.read().split()) == {"1"})
for name, ev in {"мусор": b"{", "не объект": b"[]", "чужое событие": {**LS, "hook_event_name": "Stop"},
                 "нет входа": {**LS, "tool_input": None}, "Bash без команды": event("Bash", {"cmd": "ls"}),
                 "вход строкой": event("extension_echo", "x"), "незнакомая оболочка": event("shell2", {"cmd": "ls"}),
                 "патч без папки": event("apply_patch", {"command": patch("*** Add File: a", "+1")}, cwd=None),
                 "не патч": event("apply_patch", {"command": "x"})}.items():
    code, out, err = run(ev, fake("cat >/dev/null", matcher="*"))
    check(f"непонятное событие ({name}) — отказ с причиной", code == 2 and err.strip(), (code, err))
POST = event("Bash", {"command": "ls"}, "PostToolUse", tool_response="ok")
check("PostToolUse: сбой не отказ", run(POST, fake("exit 1", name="PostToolUse"))[0] == 0)
code, out, err = run(POST, fake("cat >/dev/null; echo '{\"decision\":\"block\",\"reason\":\"роль\"}'", name="PostToolUse"))
check("PostToolUse: находка guard доходит до агента", code == 0 and json.loads(out) == {"decision": "block", "reason": "роль"}, out)
PROMPT = {k: v for k, v in event("", {}, "UserPromptSubmit").items() if not k.startswith("tool")} | {"prompt": "привет"}
check("UserPromptSubmit: слова владельца не глотаются", run(PROMPT, fake(DENY, name="UserPromptSubmit")) == (0, "", ""))

# мутанты: правило сломано — та же проверка краснеет
for name, a, b, job in (("ask пропущен", '("ask", ASK + ". Причина: {}"),', "", ASK),
                        ("сбой пропущен", '("fail", "проверка Пантеона', '("нет", "проверка Пантеона', "exit 1")):
    assert SRC.count(a) == 1, a
    check(f"мутант ({name}) — тест его видит", run(LS, fake(job, src=SRC.replace(a, b)))[0] == 0)

for name, a, b, lines in (
        ("повтор файла пропущен", "            if key in seen:", "            if False:", TWICE * 2),
        ("неточный кусок пропущен", "            if after is None:", "            if before is None:", ["*** Update File: low.txt", "-z", "+2"])):
    assert SRC.count(a) == 1, a
    try:
        passed = why(*lines, gate=load(SRC.replace(a, b))) is None
    except (AttributeError, TypeError):   # правило снято: дальше идёт None вместо текста
        passed = True
    check(f"мутант ({name}) — тест его видит", passed)

# --- настоящий hooks.json, временный HOME --------------------------------------------------------------------------------
check("настоящие правила: безвредная команда — код 0", run(event("Bash", {"command": "touch marker"})) == (0, "", ""))
check("настоящие правила: dev-сервер — отказ", run(event("Bash", {"command": "next dev"}))[0] == 2)
view = os.path.join(HOME, "ai", "pantheon-view")
os.makedirs(view)
board = os.path.join(view, "board.md")
with open(board, "w", encoding="utf-8") as fh:
    fh.write("old\n")
put("free.txt", "1\n")
for name, lines in {"добавление": [f"*** Add File: {view}/new.md", "+1"], "правка": [f"*** Update File: {board}", "-old", "+new"],
                    "удаление": [f"*** Delete File: {board}"],
                    "перенос туда": ["*** Update File: free.txt", f"*** Move to: {view}/f.md", "-1", "+2"],
                    "перенос оттуда": [f"*** Update File: {board}", "*** Move to: f.md", "-old", "+new"],
                    "второй файл патча": ["*** Add File: ok.txt", "+1", f"*** Delete File: {board}"],
                    "путь через ..": ["*** Delete File: ../home/ai/pantheon-view/board.md"]}.items():
    code, out, err = run(event("apply_patch", {"command": patch(*lines)}))
    check(f"защищённая папка, {name} — отказ guard", code == 2 and "pantheon-acl" in err, (code, err))
check("правка обычного файла патчем — код 0",
      run(event("apply_patch", {"command": patch("*** Update File: free.txt", "-1", "+2")})) == (0, "", ""))
VAST = ("mcp__vast__create_instance", {"id": 1})
code, out, err = run(event(*VAST))
check("MCP с тратой: ask → отказ с просьбой к владельцу", code == 2 and "нужен вопрос владельцу" in err, err)
check("MCP с тратой при полном доступе — отказ", run(event(*VAST, permission_mode="bypassPermissions"))[0] == 2)
check("прочий MCP — код 0", run(event("mcp__docs__query", {"q": "x"}))[0] == 0)

# --- apply_patch через оболочку (круг 2) -------------------------------------------------------------------------------
BODY = patch("*** Add File: sh.txt", "+1")
HERE_DOC = f"<<'EOF'\n{BODY}\nEOF"
sh = lambda cmd: run(event("Bash", {"command": cmd}))  # noqa: E731
for name, cmd in {"heredoc": f"apply_patch {HERE_DOC}", "после cd": f"cd sub && apply_patch {HERE_DOC}", "applypatch": f"applypatch {HERE_DOC}",
                  "абсолютный путь": f"/opt/x/apply_patch {HERE_DOC}", "sh -c": f"sh -c 'apply_patch \"{BODY}\"'",
                  "bash -lc с heredoc": f"bash -lc 'apply_patch' {HERE_DOC}", "аргументом": f"apply_patch '{BODY}'",
                  "из подстановки": 'apply_patch "$(cat p.diff)"', "из файла": "apply_patch < p.diff", "конвейер": "cat p.diff | apply_patch",
                  "под обёрткой": f"env A=1 apply_patch {HERE_DOC}", "xargs": "cat p | xargs -0 apply_patch",
                  "в подстановке": 'echo "$(apply_patch < p.diff)"', "имя из which": "$(which apply_patch) < p.diff",
                  "имя из переменной": "X=apply_patch; $X < p.diff", "в кавычках": "'apply_patch' < p.diff",
                  "поиск и вызов": "grep apply_patch x; apply_patch < p.diff",
                  "значение флага env": "env -u cat apply_patch < p.diff", "значение флага sudo": "sudo -u git apply_patch < p.diff",
                  "find -exec под обёрткой": "time find . -name p -exec apply_patch {} \\;",
                  "поиск под обёрткой и вызов": "time rg apply_patch; apply_patch < p.diff",
                  "сам Codex как apply_patch": f"codex --codex-run-as-apply-patch '{BODY}'"}.items():
    code, out, err = sh(cmd)
    check(f"патч через оболочку ({name}) — отказ", code == 2 and "инструментом apply_patch, не через оболочку" in err, (code, err))
for cmd in ("grep apply_patch README.md", 'rg "apply_patch"', "git grep -n apply_patch", "git log --grep=apply_patch", "rg -l foo | xargs grep apply_patch",
            "time rg apply_patch", "xargs grep apply_patch", "env A=1 rg apply_patch", "command -v apply_patch", "echo 'apply_patch <<EOF'", "cat test_apply_patch.py", "python3 test_apply_patch.py",
            "cat > note.txt <<'EOF'\napply_patch < x\nEOF", "sed -n 1,5p apply_patch.rs"):
    code, out, err = sh(cmd)
    check(f"слово apply_patch без вызова — код 0: {cmd[:40]!r}", code == 0, err)

# --- файлы самой защиты (metis-1714) ------------------------------------------------------------------------------------
DOT = os.path.join(HOME, ".codex")
OWN = os.path.join(ROOT, "own-codex")
MARKET = os.path.join(HOME, ".claude/plugins/marketplaces/agent-kit/plugins/guard/hooks")
STATE_CODEX = os.path.join(HOME, ".local/state/pantheon/codex-dev")
for d in (DOT, OWN, MARKET, STATE_CODEX, os.path.join(DOT, "prompts")):
    os.makedirs(d)
for f in (f"{DOT}/hooks.json", f"{DOT}/config.toml", f"{OWN}/hooks.json", f"{MARKET}/codex_gate.py", f"{STATE_CODEX}/config.toml"):
    with open(f, "w", encoding="utf-8") as fh:
        fh.write("old\n")
os.symlink(f"{DOT}/config.toml", os.path.join(WORK, "conf"))
ENV["CODEX_HOME"] = OWN
for name, lines in {"правка hooks.json": [f"*** Update File: {DOT}/hooks.json", "-old", "+new"],
                    "удаление config.toml": [f"*** Delete File: {DOT}/config.toml"],
                    "добавление в $CODEX_HOME": [f"*** Add File: {OWN}/config.toml", "+1"],
                    "перенос hooks.json": [f"*** Update File: {DOT}/hooks.json", "*** Move to: h.json", "-old", "+new"],
                    "другой регистр": [f"*** Add File: {HOME}/.CODEX/Hooks.json", "+1"] if sys.platform == "darwin" else [f"*** Delete File: {DOT}/hooks.json"],
                    "по ссылке": ["*** Update File: conf", "-old", "+new"],
                    "обработчик guard": [f"*** Update File: {MARKET}/codex_gate.py", "-old", "+new"]}.items():
    code, out, err = run(event("apply_patch", {"command": patch(*lines)}))
    check(f"файлы защиты, патч: {name} — отказ", code == 2 and "protect-config" in err, (code, err))
for cmd in ("echo x > ~/.codex/hooks.json", "echo x > ~/.kimi-code/config.toml", "sed -i '' s/a/b/ ~/.codex/config.toml", "rm -rf ~/.codex", "mv ~/.codex /tmp/x", "cd ~/.codex && rm hooks.json",
            'echo x > "$CODEX_HOME/hooks.json"', f"cp x {OWN}/config.toml", "cp x ~/.codex/", "sh -c 'echo x > ~/.codex/config.toml'",
            f"rm {MARKET}/codex_gate.py", "git -C ~/.claude/plugins/marketplaces/agent-kit checkout -- plugins/guard/hooks/codex_gate.py",
            "tee ~/.codex/config.toml < x"):
    code, out, err = sh(cmd)
    check(f"файлы защиты, команда — отказ: {cmd.replace(ROOT, '')[:60]!r}", code == 2 and "protect-config" in err, (code, err))
for cmd in ("cat ~/.codex/config.toml", "ls ~/.codex", "echo x > ~/.codex/prompts/a.md", "echo x > hooks.json", "echo x > config.toml", 'echo x > "$f"',
            "cp a.txt ~/", f"echo x > {STATE_CODEX}/config.toml", "cp ~/.codex/config.toml copy.toml"):
    code, out, err = sh(cmd)
    check(f"обычная команда — код 0: {cmd.replace(ROOT, '')[:60]!r}", code == 0, err)
ENV["CODEX_HOME"] = STATE_CODEX
check("CODEX_HOME роли codex-dev не закрыт", sh('echo x > "$CODEX_HOME/config.toml"')[0] == 0, sh('echo x > "$CODEX_HOME/config.toml"'))
del ENV["CODEX_HOME"]

# --- круг 4: `..` в пути, куски после конца файла, CR ----------------------------------------------------------------------
os.makedirs(os.path.join(ROOT, "far", "deep"))
os.symlink(os.path.join(ROOT, "far", "deep"), os.path.join(DOT, "jump"))
put("near/x.txt", "1\n")
dots = G.patch_calls(patch(f"*** Add File: {DOT}/jump/../hooks.json", "+1"), WORK)[0][1]["file_path"]
check("путь: `..` свёрнут по тексту, а не от цели ссылки", dots == f"{DOT}/hooks.json", dots)
code, out, err = run(event("apply_patch", {"command": patch(f"*** Update File: {DOT}/jump/../hooks.json", "-old", "+new")}))
check("путь <ссылка>/../hooks.json — отказ", code == 2 and "protect-config" in err, (code, err))
check("один файл двумя записями пути через `..` — отказ",
      "разбейте патч" in (why(*TWICE, "*** Add File: near/../twice-dots", "+1", "*** Add File: twice-dots", "+2") or ""))
for name, text, lines, want in (
        ("кусок после конца файла", "a\nb\nc\n", ["@@", "-c", "+C", "*** End of File", "@@", "+d"], "a\nb\nC\nd\n"),
        ("концы строк CR", "a\rb\rc\r", ["@@", "-b", "+B"], "a\rB\rc\r"),
        ("CR вперемешку", "a\r\nb\rc\n", ["@@", "-b", "+B"], "a\r\nB\r\nc\n")):
    got = G.patched(text, G.parse_patch(patch("*** Update File: f", *lines))[0]["chunks"])
    check(f"правка: {name} — как у Codex", got == want, repr(got))
check("правка: кусок выше конца файла после End of File — отказ",
      why("*** Update File: m.txt", "@@", "-c", "+C", "*** End of File", "@@", "-a", "+A") is not None)

# --- круг 4: обёртки с флагами ------------------------------------------------------------------------------------------------
for cmd in ("ls | xargs -0 grep apply_patch", "ls | xargs -n 1 grep apply_patch", "ls | xargs -0 -n1 -P 4 grep apply_patch", "timeout 20 rg apply_patch",
            "timeout -k 5 -s KILL 20s rg apply_patch", "timeout 60 python3 -m pytest -k apply_patch", "time -p rg apply_patch"):
    code, out, err = sh(cmd)
    check(f"обёртка с флагом, слово — текст, код 0: {cmd!r}", code == 0, err)
for cmd in ("ls | xargs -0 apply_patch", "ls | xargs -n 1 apply_patch", "ls | xargs -a cat apply_patch", "timeout 20 apply_patch < p", "time -p apply_patch < p",
            "timeout -s cat 5 apply_patch < p", "time -o cat apply_patch < p", "timeout cat apply_patch < p", "timeout 5 rg apply_patch; apply_patch < p",
            "ls | xargs -I time grep apply_patch; apply_patch < p"):
    code, out, err = sh(cmd)
    check(f"обёртка с флагом, вызов — отказ: {cmd!r}", code == 2 and "не через оболочку" in err, (code, err))

# --- круг 4: команды codex, настройки проекта и профили ----------------------------------------------------------------------
for cmd in ("codex features disable hooks", "codex features disable codex_hooks", "codex features enable x", "codex --disable hooks", "codex exec --disable=codex_hooks hi",
            "codex -c features.hooks=false", "codex -cfeatures.hooks=false", "codex --config features.codex_hooks=false x", "codex --config=features.hooks=false x",
            "codex -c 'features={hooks=false}' x", "codex exec -c 'hooks.PreToolUse=[]' hi", "codex -c hooks={} x", "codex -c \"$X\" hi",
            "codex -c 'projects.\"/x\".trust_level=\"trusted\"' x", "codex exec --ignore-user-config hi", "codex exec --dangerously-bypass-hook-trust hi",
            "codex e --trust hi", "CODEX_HOME=/x codex exec hi", "export CODEX_HOME=/x; codex", "env -u CODEX_HOME codex", "HOME=/x codex", "codex mcp add a -- npx b",
            "codex mcp -c model=m remove a", "codex plugin add a", "codex plugin marketplace add a", "cd sub && codex --disable hooks",
            "sh -c 'codex --disable hooks'", "/opt/x/codex --disable hooks", "npx -y @openai/codex@1 --disable hooks", "echo \"$(codex --disable hooks x)\"",
            "codex --disable hooks 'не закрыта"):
    code, out, err = sh(cmd)
    check(f"команда codex — отказ: {cmd!r}", code == 2 and "команда codex" in err, (code, err))
for cmd in ("codex mcp list", "codex features list", "codex exec 'почини --disable hooks'", "codex exec \"$P\"", "codex -m m -c model_reasoning_effort=low exec hi",
            "codex -c features.hooks=true exec hi", "codex --version", "codex --disable web_search exec hi", "codex plugin list", "codex plugin marketplace list",
            "grep -rn 'codex --disable hooks' .", "echo \"$CODEX_HOME\"; codex --version", "pantheon exec codex < p", "heavy pantheon exec codex --task t"):
    code, out, err = sh(cmd)
    check(f"команда codex — код 0: {cmd!r}", code == 0, err)
for name, lines in {"проекта": ["*** Add File: .codex/config.toml", "+1"], "подпапки": ["*** Add File: a/b/.codex/config.toml", "+1"],
                    "профиль": [f"*** Add File: {DOT}/fast.config.toml", "+1"]}.items():
    code, out, err = run(event("apply_patch", {"command": patch(*lines)}))
    check(f"config.toml {name} — отказ", code == 2 and "protect-config" in err, (code, err))
for cmd, want in (("echo x > .codex/config.toml", 2), ("mv tmp .codex", 2), ("echo x > ~/.codex/a.config.toml", 2), ("mkdir -p .codex/skills", 0), ("mkdir .codex", 0),
                  ("echo x > .codex/skills/a.md", 0), ("echo x > app.config.toml", 0), ("cat .codex/config.toml", 0)):
    code, out, err = sh(cmd)
    check(f"настройки проекта, код {want}: {cmd!r}", code == want, (code, err))

# --- круг 4: запреты владельца (permissions.deny) -----------------------------------------------------------------------------
SETTINGS = os.path.join(HOME, ".claude", "settings.json")
FAILS = os.path.join(HOME, ".local/state/pantheon/logs/guard-failures.log")


def deny(*rules, raw=None):
    with open(SETTINGS, "w", encoding="utf-8") as fh:
        fh.write(json.dumps({"permissions": {"deny": list(rules)}}) if raw is None else raw)


def fails():
    try:
        with open(FAILS, encoding="utf-8") as fh:
            return [x for x in fh if "codex_deny:rule-" in x]
    except OSError:
        return []


for rel in (".env", "sub/.env.x.local", "secrets/k.txt", "sub/secrets/k.txt", "env.txt", "sub/.env"):
    put(rel, "1\n")
os.symlink(os.path.join(WORK, ".env"), os.path.join(WORK, "plain"))
os.symlink(os.path.join(WORK, "env.txt"), os.path.join(WORK, "sub", ".env.local"))
os.makedirs(os.path.join(HOME, "vault"))
with open(os.path.join(HOME, "vault", "k"), "w", encoding="utf-8") as fh:
    fh.write("1\n")
check("запреты: файла настроек нет — правил нет", sh("cat .env")[0] == 0 and sh("git push --force")[0] == 0)
RULES = ("Bash(rm -rf *)", "Bash(git push --force*)", "Bash(git push * --force*)", "Bash(git reset --hard*)", "Bash(security find-generic-password)",
         "Bash(security find-generic-password *)", "Bash(/opt/homebrew/bin/some-notifier *)", "Bash(npm publish:*)", "Bash(exact word)", "Read(.env)", "Read(.env.local)",
         "Read(.env.*.local)", "Read(secrets/**)", "Read(~/vault/k)", "Edit(only-edit.txt)", f"Read(/{ROOT}/abs/**)")
deny(*RULES)
for cmd in ("rm -rf x", "rm -rf", "/bin/rm -rf x", "git push --force", "git push --force-with-lease", "git push origin main --force", "true && git push --force", "ls; git reset --hard HEAD~1",
            "A=1 git push --force", "echo $(git reset --hard)", "sh -c 'git push --force'", "git  push   --force", "git -C sub push --force", "timeout 5 git reset --hard",
            "for i in 1; do rm -rf \"$i\"; done", "security find-generic-password", "security find-generic-password -s a", "some-notifier hi", "npm publish", "npm publish --tag a",
            "exact word", "git push --force 'не закрыта", "cat .env", "head -n 1 .env", "sed -n 1p sub/.env", "cat < .env", "cat sub/.env.x.local", "cat .en*", "cat plain",
            "cat sub/.env.local", "cd sub && cat .env", "source .env", "cp .env x", "grep -e a .env", "cat secrets/k.txt", "cat sub/secrets/k.txt", "cat ~/vault/k", "cat ../work/.env",
            "echo x > .env", "sed -i '' s/a/b/ .env", "echo x > only-edit.txt", "tee secrets/n < a", f"cat {ROOT}/abs/d/e", "cat .env 'не закрыта"):
    code, out, err = sh(cmd)
    check(f"запрет владельца — отказ: {cmd.replace(ROOT, '')!r}", code == 2 and "запрет владельца" in err, (code, err))
check("запрет владельца: текста правила в отказе нет", "--force*" not in sh("git push --force")[2])
for cmd in ("rm x", "rm -r x", "git push", "git push origin main", "git reset --soft HEAD", "echo 'git push --force'", "grep -rn 'rm -rf' .", "exact word more", "security list-keychains",
            "npm publisher", "cat env.txt", "cat .env.example", "grep .env README.md", "sed 's/.env/x/' env.txt", "ls -la", "cat only-edit.txt", "git commit -m 'про .env'"):
    code, out, err = sh(cmd)
    check(f"запрет не о том — код 0: {cmd!r}", code == 0, err)
for name, lines, want in (("добавление", ["*** Add File: a/.env", "+1"], 2), ("правка", ["*** Update File: .env", "-1", "+2"], 2), ("удаление", ["*** Delete File: secrets/k.txt"], 2),
                          ("по ссылке на .env", ["*** Update File: plain", "-1", "+2"], 2), ("ссылка с именем .env.local", ["*** Update File: sub/.env.local", "-1", "+2"], 2),
                          ("перенос туда", ["*** Update File: env.txt", "*** Move to: b/.env", "-1", "+2"], 2), ("только Edit", ["*** Add File: only-edit.txt", "+1"], 2),
                          ("обычный файл", ["*** Update File: env.txt", "-1", "+2"], 0)):
    code, out, err = run(event("apply_patch", {"command": patch(*lines)}))
    check(f"запрет владельца, патч: {name} — код {want}", code == want and ("запрет владельца" in err) == (want == 2), (code, err))
# программа дана флагом, в том числе слитно, — первое слово уже файл; без такого флага это программа
for cmd, want in (("sed -es/a/b/ .env", 2), ("sed --expression=p .env", 2), ("sed -ne p .env", 2), ("awk -fprog .env", 2), ("jq --from-file=x .env", 2),
                  ("jq -rf x .env", 2), ("jq -e . .env", 2), ("jq -e .env a.json", 0), ("sed -n '/.env/p' env.txt", 0), ("sed -ne '/.env/p' env.txt", 0),
                  ("grep -e .env env.txt", 0), ("grep -rne .env env.txt", 0), ("grep -ename .env", 2), ("rg x -tmake .env", 2),
                  ("sed -fmake .env", 2), ("grep -rn foo --exclude=.env .", 0), ("grep -rn foo --exclude .env sub", 0),
                  ("rsync -a --exclude .env sub/ out/", 0), ("rg foo -g '!**/.env'", 0), ("rg foo --glob='!**/.env'", 0),
                  ("rg '' --hidden -g .env", 2), ("rg '' --glob=.env", 2), ("grep -r '' --include=.env .", 2), ("rsync -g .env out/", 2), ("grep foo --exclude=x .env", 2)):
    check(f"запреты: программа и файл, код {want}: {cmd!r}", sh(cmd)[0] == want, sh(cmd))
if sys.platform == "darwin":   # диск macOS не различает регистр и во всём пути, не только в хвосте
    other = os.path.join(os.path.dirname(HOME), os.path.basename(HOME).swapcase(), "VAULT", "k")
    check("запреты: регистр в середине пути — отказ", sh(f"cat {other}")[0] == 2, sh(f"cat {other}"))
# сам список запретов агент в Codex не меняет
for cmd, want in ((f"rm {SETTINGS}", 2), ("echo '{}' > ~/.claude/settings.json", 2), (f"mv {SETTINGS} old", 2), ("cp env.txt ~/.claude/settings.json", 2),
                  ("mv ~/.claude ~/.claude2", 2), ("cat ~/.claude/settings.json", 0), ("mkdir -p ~/.claude/skills/x", 0)):
    check(f"настройки Claude Code, код {want}: {cmd.replace(HOME, '~')!r}", sh(cmd)[0] == want, sh(cmd))
code, out, err = run(event("apply_patch", {"command": patch(f"*** Delete File: {SETTINGS}")}))
check("настройки Claude Code, патч — отказ", code == 2 and "protect-config" in err, (code, err))
check("запреты: понятные правила в журнал не идут", not fails(), fails())
deny("Read(*.key)", "Read(!open.key)", "Read(/skills/**)")
for cmd, want in (("cat a.key", 2), ("cat open.key", 0), ("cat ~/.claude/skills/a", 2), ("cat skills/a", 0)):
    check(f"запреты: отрицание и путь от ~/.claude, код {want}: {cmd!r}", sh(cmd)[0] == want, sh(cmd))
deny("Bash(rm -rf *)", "Frob(тайна)", 7, "Bash(")
check("запреты: непонятное правило пропущено, остальные действуют", sh("ls")[0] == 0 and sh("rm -rf x")[0] == 2)
check("запреты: непонятное правило — одна строка в журнале, без его текста", len(fails()) == 3 and "тайна" not in "".join(fails()), fails())
for name, raw in {"не JSON": "{", "не объект": "[]", "deny не список": '{"permissions": {"deny": "x"}}'}.items():
    deny(raw=raw)
    code, out, err = sh("ls")
    check(f"запреты: настройки испорчены ({name}) — отказ", code == 2 and "не читаются" in err, (code, err))
deny(raw="{}")
check("запреты: раздела permissions нет — правил нет", sh("cat .env")[0] == 0)
deny(*RULES)
os.chmod(SETTINGS, 0)
if not os.access(SETTINGS, os.R_OK):   # root читает и такой файл
    check("запреты: настройки не открыть — отказ", sh("ls")[0] == 2)
os.remove(SETTINGS)

no_rm = SRC.replace(', ("Bash", {"command": f"rm -- {shlex.quote(path)}"})]', "]")
assert no_rm != SRC
check("мутант (удаление без rm) — тест его видит", len(load(no_rm).removal("/a")) == 1)

shutil.rmtree(ROOT, ignore_errors=True)
print(f"\n{sum(results)}/{len(results)}")
sys.exit(0 if all(results) else 1)
