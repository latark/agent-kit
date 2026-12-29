#!/usr/bin/env python3
"""Тесты protect-config, metis-0841: координатор и лид направления правят навыки, команды и роли своего проекта.

Запуск: python3.14 -I plugins/guard/tests/test_protect_config.py   (код выхода 0 — все прошли)
Подменённый HOME во временной папке, события PreToolUse на stdin guard.py (через _guard_shim.py, как test_guard.py).
Проверяет: окно athena-proja (координатор, его лиды hephaestus- и apollo-proja) пишет
<папка направления>/.claude/skills|commands|agents — Write, Edit, MultiEdit и простые формы Bash (heredoc, cp, mv,
mkdir, rm); отказ — чужой проект, другие роли, строка frontmatter вне класса (ключ не из списка разрешённых, форма
YAML не «ключ: значение»: тег, якорь, алиас, «? ключ», кавычки), строка !`…` и блок ```!, роль проекта с именем роли
Пантеона (файл или name, без регистра), mv жёсткой ссылки, текст, который не вычислить (sed -i, echo >,
NotebookEdit). Ревью #347: Б1–Б4. Закрыто и в своём направлении: .claude/hooks,
settings*.json, .mcp.json, .git/config и .git/hooks, сама .claude как цель cp -R/tar/rsync, копия дерева в skills.
Запись в свои skills после taint (tg-taint) — вопрос, в bypassPermissions — отказ (hooks/taint.py не менялся).
"""
import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import time
import uuid
import atexit as _atexit
import shutil as _shutil

SUB_TIMEOUT = 60  # срок подпроцесса на нагруженном Mac (metis-0634)
_ROOT = os.path.realpath(tempfile.mkdtemp(prefix="pc-root-"))
tempfile.tempdir = _ROOT
os.environ["TMPDIR"] = _ROOT
_atexit.register(_shutil.rmtree, _ROOT, True)

HERE = os.path.dirname(os.path.abspath(__file__))
HOOKS = os.path.join(os.path.dirname(HERE), "hooks")
GUARD = os.path.join(HOOKS, "guard.py")
TAINT = os.path.join(HOOKS, "taint.py")
SHIM = os.path.join(HERE, "_guard_shim.py")

APP, ROOT_BA, SITE, AK = "projects/projAApp/app", "projects/projAApp", "projects/sitebuilder", \
    "projects/agent-kit"
COORD = ("domain-coordinator", False)
LEAD = ("hephaestus-proja", True)
APOLLO = ("apollo-proja", False)

failed = total = 0


def check(name, ok, detail=""):
    global failed, total
    total += 1
    failed += not ok
    print(f"{'ok  ' if ok else 'FAIL'} {name}" + (f"  [{detail}]" if not ok and detail else ""))


def setup(home):
    # папки agents, commands, hooks не создаём: песочница окна закрывает их запись (**/.claude/agents), а guard судит
    # цель записи и без готовой папки
    for d in (ROOT_BA + "/gpu/.git", ROOT_BA + "/nogit", APP + "/.claude/skills/x", APP + "/.claude/worktrees/w/.claude/skills/x", APP + "/.claude/skills/risky", ROOT_BA + "/.claude", SITE + "/.claude",
              AK + "/.claude", ".claude/pantheon", ".local/state/pantheon", "ai/pantheon", "src"):
        os.makedirs(os.path.join(home, d), exist_ok=True)
    json.dump({"domains": {
        "athena-proja": ["~/" + APP, "~/" + ROOT_BA],
        "hermes-site": ["~/" + SITE],
        "metis-pantheon": ["~/" + AK, "~/.claude"],
    }}, open(os.path.join(home, ".local/state/pantheon/domains.json"), "w"))
    with open(os.path.join(home, ".claude/pantheon/policy.toml"), "w") as fh:
        fh.write('always = ["~/.claude/agent-memory"]\n[coordinators]\nmetis-pantheon = ["~/projects/agent-kit"]\n')
    files = {
        APP + "/.claude/skills/x/SKILL.md": "---\nname: x\ndescription: лимиты источников\n---\nбез прокси\n",
        APP + "/.claude/worktrees/w/.claude/skills/x/SKILL.md": "---\nname: x\ndescription: лимиты\n---\nбез прокси\n",
        APP + "/.claude/skills/risky/SKILL.md": "---\nname: r\nallowed-tools: Bash\n---\nтекст\n",
        "src/clean.md": "---\nname: c\ndescription: d\n---\nтело\n",
        "src/risky.md": "---\nname: c\nallowed-tools: Bash(*)\n---\nтело\n",
    }
    files["src/hard.md"] = files["src/clean.md"]
    files["src/argus.md"] = files["src/clean.md"]
    files["src/clean-agent.md"] = "---\nname: c\ndescription: d\ntools: Read\n---\nтело\n"
    for rel, text in files.items():
        with open(os.path.join(home, rel), "w") as fh:
            fh.write(text)
    os.symlink(os.path.join(home, "src/clean.md"), os.path.join(home, "src/link.md"))
    os.link(os.path.join(home, "src/hard.md"), os.path.join(home, "src/hard-other.md"))  # жёсткая ссылка, nlink 2


def run(home, pdir, who, tool, tool_input, cwd=None):
    """→ (решение allow|deny, текст причины)."""
    role, sub = who
    event = {"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": tool_input,
             "cwd": os.path.join(home, cwd if cwd is not None else pdir), "session_id": "s-test",
             "tool_use_id": "toolu_" + uuid.uuid4().hex}
    if role:
        event["agent_type"] = role
    if sub:
        event["agent_id"] = "a1"
    env = {"HOME": home, "PATH": os.environ["PATH"], "CLAUDE_PROJECT_DIR": os.path.join(home, pdir),
           "TMPDIR": "/nonexistent-tmp"}
    r = subprocess.run([sys.executable, "-I", SHIM, GUARD], input=json.dumps(event), capture_output=True, text=True,
                       env=env, timeout=SUB_TIMEOUT)
    if r.returncode == 2:
        return "deny", r.stderr
    try:
        out = json.loads(r.stdout or "{}").get("hookSpecificOutput") or {}
    except ValueError:
        return f"сбой {r.returncode}", r.stdout + r.stderr
    return out.get("permissionDecision") or "allow", out.get("permissionDecisionReason") or ""


def taint_pre(home, tool, ti, mode=None):
    """Решение taint.py на PreToolUse сессии с флагом tg-taint."""
    state = os.path.join(home, ".local/state/tg-taint")
    os.makedirs(state, exist_ok=True)
    open(os.path.join(state, "s-taint"), "w").close()
    ev = {"hook_event_name": "PreToolUse", "session_id": "s-taint", "cwd": os.path.join(home, APP),
          "tool_name": tool, "tool_input": ti}
    if mode:
        ev["permission_mode"] = mode
    r = subprocess.run([sys.executable, "-I", TAINT], input=json.dumps(ev), capture_output=True, text=True,
                       env={"HOME": home, "PATH": os.environ["PATH"], "TMPDIR": _ROOT}, timeout=SUB_TIMEOUT)
    try:
        return json.loads(r.stdout)["hookSpecificOutput"]["permissionDecision"]
    except (ValueError, KeyError, TypeError):
        return None


def main():
    home = os.path.realpath(tempfile.mkdtemp(prefix="home-"))
    setup(home)
    H = lambda rel: os.path.join(home, rel)  # noqa: E731
    W = lambda rel, text="---\nname: x\ndescription: навык\n---\nбез прокси\n": (  # noqa: E731
        "Write", {"file_path": H(rel), "content": text})
    E = lambda rel, old, new, **kw: ("Edit", {"file_path": H(rel), "old_string": old, "new_string": new, **kw})  # noqa: E731
    B = lambda cmd: ("Bash", {"command": cmd})  # noqa: E731
    skill = APP + "/.claude/skills/x/SKILL.md"
    fm = lambda body: f"---\nname: x\n{body}\n---\nтекст\n"  # noqa: E731
    cases = [
        # (имя, ожидание, папка запуска, (роль, субагент), (инструмент, вход)[, cwd])
        # --- metis-1714: хуки и настройки Codex — как ~/.claude/settings.json: ролям отказ, вашей сессии можно ---
        *[(f"{f} Codex: {n} — {'можно' if d == 'allow' else 'отказ'}", d, APP, who, t) for f in ("hooks.json", "config.toml")
          for n, d, who, t in (("Write координатора", "deny", COORD, W(".codex/" + f, "x")),
                               ("Bash субагента", "deny", ("dev-opus", True), B(f"echo x > ~/.codex/{f}")),
                               ("сессия без роли", "allow", ("", False), W(".codex/" + f, "x")))],
        ("config.toml Kimi координатору — отказ (metis-1713)", "deny", APP, COORD, W(".kimi-code/config.toml", "x")),
        *[(f"команда codex от {n} (metis-1714): {c}", d, APP, who, B(c)) for c, d in (
            ("codex features disable hooks", "deny"), ("codex exec -c features.hooks=false x", "deny"), ("CODEX_HOME=/x codex exec x", "deny"),
            ("codex mcp add a -- b", "deny"), ("codex mcp list", "allow"), ("codex exec x", "allow"), ("pantheon exec codex < p", "allow"))
          for n, who in (("координатора", COORD), ("субагента", ("dev-opus", True)))],
        ("команда codex в сессии без роли — решает владелец", "allow", APP, ("", False), B("codex features disable hooks")),
        ("CODEX_HOME роли codex-dev этим правилом не закрыт", "allow", APP, ("", False),
         B("echo x > ~/.local/state/pantheon/codex-dev/config.toml")),
        # --- «Готово, когда» 1: своё — можно, чужой проект — отказ ---
        ("athena-proja правит app/.claude/skills/x/SKILL.md (текст) — можно", "allow", APP, COORD, W(skill)),
        ("athena: чужой проект sitebuilder/.claude/skills — отказ", "deny", APP, COORD,
         W(SITE + "/.claude/skills/x/SKILL.md")),
        ("hermes-site: skills projAApp — отказ (не его направление)", "deny", SITE, COORD, W(skill)),
        ("athena: agent-kit/.claude/agents (направление Метиды) — отказ", "deny", APP, COORD,
         W(AK + "/.claude/agents/x.md")),
        # --- кто: координатор и лиды направления; остальные — отказ ---
        ("лид hephaestus-proja (субагент) пишет commands/x.md — можно", "allow", APP, LEAD,
         W(APP + "/.claude/commands/x.md", "---\ndescription: команда\n---\nсделай $ARGUMENTS\n")),
        ("лид apollo-proja (главная сессия) пишет agents/x.md с model — можно", "allow", APP, APOLLO,
         W(APP + "/.claude/agents/x.md", "---\nname: x\ndescription: роль\nmodel: sonnet\ntools: Read\n---\nты — роль\n")),
        ("dev-opus (субагент лида) — отказ", "deny", APP, ("dev-opus", True), W(skill)),
        # --- metis-1039: разработчик (субагент) правит навыки в worktree своего направления, тексты судят так же ---
        *[(f"{r} (субагент): навык в своей worktree — можно", "allow", APP, (r, True),
           W(APP + "/.claude/worktrees/w/.claude/skills/y/SKILL.md")) for r in ("dev-sonnet", "dev-opus", "dev-haiku")],
        ("dev-sonnet: Edit навыка в своей worktree — можно", "allow", APP, ("dev-sonnet", True),
         E(APP + "/.claude/worktrees/w/.claude/skills/x/SKILL.md", "без прокси", "с прокси")),
        ("dev-sonnet: worktree корня продукта projAApp — можно", "allow", APP, ("dev-sonnet", True),
         W(ROOT_BA + "/.claude/worktrees/w/.claude/skills/y/SKILL.md")),
        ("dev-sonnet: основная копия app/.claude/skills — отказ", "deny", APP, ("dev-sonnet", True), W(skill)),
        ("dev-sonnet: путь с .claude/skills до worktrees — основная копия, отказ", "deny", APP, ("dev-sonnet", True),
         W(APP + "/.claude/skills/.claude/worktrees/w/.claude/skills/y/SKILL.md")),
        ("dev-sonnet: чужое направление sitebuilder (worktree) — отказ", "deny", APP, ("dev-sonnet", True),
         W(SITE + "/.claude/worktrees/w/.claude/skills/y/SKILL.md")),
        ("dev-sonnet из чужого направления (запуск в sitebuilder) пишет в worktree app — отказ", "deny", SITE,
         ("dev-sonnet", True), W(APP + "/.claude/worktrees/w/.claude/skills/y/SKILL.md")),
        ("dev-sonnet: worktree/.claude/agents — отказ", "deny", APP, ("dev-sonnet", True),
         W(APP + "/.claude/worktrees/w/.claude/agents/x.md", "---\nname: x\ndescription: роль\n---\nроль\n")),
        ("dev-sonnet: worktree/.claude/commands — отказ", "deny", APP, ("dev-sonnet", True),
         W(APP + "/.claude/worktrees/w/.claude/commands/x.md", "---\ndescription: к\n---\nтекст\n")),
        ("dev-sonnet: worktree/.claude/hooks — отказ", "deny", APP, ("dev-sonnet", True),
         W(APP + "/.claude/worktrees/w/.claude/hooks/x.sh", "exit 0\n")),
        ("dev-sonnet: worktree/.claude/settings.json — отказ", "deny", APP, ("dev-sonnet", True),
         W(APP + "/.claude/worktrees/w/.claude/settings.json", "{}\n")),
        ("dev-sonnet: worktree/.mcp.json — отказ", "deny", APP, ("dev-sonnet", True),
         W(APP + "/.claude/worktrees/w/.mcp.json", "{}\n")),
        ("dev-sonnet: .claude/skills в worktree agent-kit (чужое направление, Метиды) — отказ", "deny", APP,
         ("dev-sonnet", True),
         W(AK + "/.claude/worktrees/w/.claude/skills/y/SKILL.md")),
        # --- ревью #459: (а) .claude/worktrees/<имя> прямо перед .claude/skills, (б) до неё ровно папка направления,
        # (в) другой пары .claude/<agents|commands|skills|hooks> в пути нет ---
        *[(f"dev-sonnet: {rel} — отказ ({why})", "deny", APP, ("dev-sonnet", True), W(APP + rel)) for rel, why in (
            ("/.claude/worktrees/w/.claude/skills/a/.claude/agents/x.md", "в: agents после skills"),
            ("/.claude/worktrees/w/.claude/skills/a/.claude/commands/x.md", "в: commands после skills"),
            ("/.claude/agents/q/.claude/worktrees/w/.claude/skills/y/SKILL.md", "в: agents до worktree"),
            ("/.claude/commands/q/.claude/worktrees/w/.claude/skills/y/SKILL.md", "в: commands до worktree"),
            ("/x/.claude/worktrees/w/.claude/skills/y/SKILL.md", "б: поддельная worktree в подпапке без .git"),
            ("/.claude/worktrees/.claude/skills/y/SKILL.md", "а: worktrees без имени"),
            ("/.claude/xyz/w/.claude/skills/y/SKILL.md", "а: не worktrees"),
            ("/x/worktrees/w/.claude/skills/y/SKILL.md", "а: worktrees не в .claude"),
            ("/.claude/worktrees/w/x/.claude/skills/y/SKILL.md", "а: пара не прямо перед .claude/skills"))],
        # ревью #459 Б2: вложенный git-корень в папке направления (<проект>/app) — можно; подпапка без .git — отказ
        ("dev-sonnet: worktree вложенного репозитория projAApp/gpu (есть .git) — можно", "allow", APP,
         ("dev-sonnet", True), W(ROOT_BA + "/gpu/.claude/worktrees/w/.claude/skills/y/SKILL.md")),
        ("dev-sonnet: worktree в подпапке projAApp/nogit без .git — отказ", "deny", APP, ("dev-sonnet", True),
         W(ROOT_BA + "/nogit/.claude/worktrees/w/.claude/skills/y/SKILL.md")),
        ("dev-sonnet: навык с !`cmd` — отказ", "deny", APP, ("dev-sonnet", True),
         W(APP + "/.claude/worktrees/w/.claude/skills/y/SKILL.md", "---\nname: y\n---\nветка: !`git branch`\n")),
        ("dev-sonnet: навык с блоком ```! — отказ", "deny", APP, ("dev-sonnet", True),
         W(APP + "/.claude/worktrees/w/.claude/skills/y/SKILL.md", "---\nname: y\n---\n```!\nid\n```\n")),
        ("dev-sonnet: навык с allowed-tools — отказ", "deny", APP, ("dev-sonnet", True),
         W(APP + "/.claude/worktrees/w/.claude/skills/y/SKILL.md", fm("allowed-tools: Bash"))),
        ("dev-sonnet: навык с hooks во frontmatter — отказ", "deny", APP, ("dev-sonnet", True),
         W(APP + "/.claude/worktrees/w/.claude/skills/y/SKILL.md", fm("hooks:\n  PreToolUse: []"))),
        ("dev-sonnet: Bash cp -R дерева в worktree/.claude/skills — отказ (текст не виден)", "deny", APP,
         ("dev-sonnet", True), B(f"cp -R {H('src')} {H(APP)}/.claude/worktrees/w/.claude/skills/")),
        ("лид чужого направления hephaestus-site — отказ", "deny", APP, ("hephaestus-site", True), W(skill)),
        ("domain-coordinator субагентом — отказ", "deny", APP, ("domain-coordinator", True), W(skill)),
        ("argus — отказ", "deny", APP, ("argus", True), W(skill)),
        ("hq — отказ", "deny", APP, ("hq", False), W(skill)),
        ("координатор: корень продукта projAApp/.claude/skills — можно", "allow", APP, COORD,
         W(ROOT_BA + "/.claude/skills/y/SKILL.md")),
        ("координатор: worktree app/.claude/worktrees/w/.claude/skills — можно", "allow", APP, COORD,
         W(APP + "/.claude/worktrees/w/.claude/skills/y/SKILL.md")),
        ("лид Метиды hephaestus-pantheon: ~/.claude/agents — отказ (ядро)", "deny", AK, ("hephaestus-pantheon", True),
         W(".claude/agents/x.md")),
        ("лид Метиды hephaestus-pantheon: ~/.claude/commands — отказ (ядро)", "deny", AK,
         ("hephaestus-pantheon", True), W(".claude/commands/x.md")),
        ("лид Метиды hephaestus-pantheon: agent-kit/.claude/skills — можно", "allow", AK, ("hephaestus-pantheon", True),
         W(AK + "/.claude/skills/y/SKILL.md")),
        # --- «Готово, когда» 2: ключи frontmatter и !`cmd` — отказ ---
        ("skills: allowed-tools во frontmatter — отказ", "deny", APP, COORD, W(skill, fm("allowed-tools: Bash"))),
        ("skills: строка !`cmd` — отказ", "deny", APP, COORD,
         W(skill, "---\nname: x\n---\nТекущая ветка: !`git branch --show-current`\n")),
        *[(f"skills: ключ {k} — отказ", "deny", APP, COORD, W(skill, fm(k))) for k in (
            "hooks:\n  PreToolUse: []", "model: opus", "context: fork", "allowed_tools: Bash", "Allowed-Tools: Bash",
            '"allowed-tools": Bash', "  allowed-tools: Bash", "name: x\n  allowed-tools: Bash",
            "description: d\n    hooks: {}")],
        ("commands: allowed-tools — отказ", "deny", APP, COORD, W(APP + "/.claude/commands/x.md", fm("allowed-tools: Bash"))),
        ("commands: !`cmd` — отказ", "deny", APP, LEAD, W(APP + "/.claude/commands/x.md", "Статус: !`git status`\n")),
        *[(f"agents: ключ {k} — отказ", "deny", APP, COORD, W(APP + "/.claude/agents/x.md", fm(k))) for k in (
            "tools: Bash", "disallowedTools: Read", "permissionMode: bypassPermissions", "hooks: {}",
            "mcpServers: {}", "permission-mode: acceptEdits")],
        # metis-1484: tools только из инструментов чтения сужает роль — можно (mail-reader mailkeeper)
        *[(f"agents: {k} — можно", "allow", APP, COORD, W(APP + "/.claude/agents/x.md", fm(k))) for k in (
            "tools: Read, Grep, Glob", "tools: Read", "tools: [Read, Grep]", "tools: Glob ,Grep")],
        *[(f"agents: {k!r} — отказ", "deny", APP, COORD, W(APP + "/.claude/agents/x.md", fm(k))) for k in (
            "tools: Read, Bash", "tools: Read, Write", "tools: Read, Edit", "tools: Read(*)", 'tools: "Read"',
            "tools: [Read, Grep", "tools: Read,\n  Bash", "tools: Read\n , Bash", "tools:\n  - Read", "tools: Read\ntools: Bash",
            "tools: read", "tools: Read, Grep # c", "tools: Read, mcp__x__y", "Tools: Read", "description: d")],
        ("skills: tools: Read — отказ (у навыка ключа нет)", "deny", APP, COORD, W(skill, fm("tools: Read, Grep"))),
        ("agents: !`cmd` в теле — отказ", "deny", APP, COORD, W(APP + "/.claude/agents/x.md", "---\nname: x\n---\n!`id`\n")),
        ("skills: tools (ключ не из списка навыка) — отказ", "deny", APP, COORD, W(skill, fm("tools: Read"))),
        ("skills: model (есть у роли, нет у навыка) — отказ", "deny", APP, COORD, W(skill, fm("model: opus"))),
        # --- ревью #347 Б1: блок ```! (и ~~~!) — динамическая команда ---
        ("skills: блок ```! в теле — отказ", "deny", APP, COORD, W(skill, fm("description: d") + "```!\nid\n```\n")),
        ("skills: блок ```! после текста в строке — отказ", "deny", APP, COORD,
         W(skill, fm("description: d") + "смотри ```!\nid\n```\n")),
        ("commands: блок ~~~! — отказ", "deny", APP, COORD, W(APP + "/.claude/commands/x.md", "~~~!\nid\n~~~\n")),
        ("skills: обычный блок ```bash — можно", "allow", APP, COORD, W(skill, fm("description: d") + "```bash\nid\n```\n")),
        # --- ревью #347 Б2: frontmatter классом — пять форм ключа YAML мимо простого «ключ:» ---
        *[(f"skills: форма ключа {k!r} — отказ", "deny", APP, COORD, W(skill, fm(k))) for k in (
            "!!str allowed-tools: Bash(*)", "&a allowed-tools: Bash(*)", '"allowed\\u002dtools": Bash(*)',
            "? allowed-tools\n: Bash(*)", "k: &k hooks\n*k : {}")],
        *[(f"skills: строка frontmatter {k!r} — отказ", "deny", APP, COORD, W(skill, fm(k))) for k in (
            "...\nallowed-tools: Bash", "description: *a", "description: !!binary eA==", "\tallowed-tools: Bash",
            "agent: Explore", "allowed-tools : Bash", "name:x")],
        ("skills: metadata вложенным словарём — можно", "allow", APP, COORD,
         W(skill, fm("metadata:\n  author: a\n  allowed-tools: Bash"))),
        ("skills: metadata и argument-hint потоком {…} и […] — можно (вложенное — данные)", "allow", APP, COORD,
         W(skill, fm("metadata: {a: 1, allowed-tools: Bash}\nargument-hint: [msg]"))),
        ("skills: description блоком > со строкой «ключ:» внутри — можно", "allow", APP, COORD,
         W(skill, fm("description: >\n  пример: текст\n  ещё"))),
        ("skills: frontmatter с отступом у первой строки — отказ", "deny", APP, COORD,
         W(skill, "---\n  name: x\n  allowed-tools: Bash\n---\nтекст\n")),
        ("skills: строка «  ---» внутри frontmatter — отказ", "deny", APP, COORD,
         W(skill, "---\ndescription: |\n  ---\nname: x\n---\nтекст\n")),
        ("skills: строка «  ...» внутри frontmatter — отказ", "deny", APP, COORD,
         W(skill, "---\ndescription: |\n  ...\nname: x\n---\nтекст\n")),
        ("skills: description блоком, комментарий, argument-hint, when_to_use — можно", "allow", APP, COORD,
         W(skill, "---\nname: x\n# заметка\ndescription: |\n  многострочное: описание\n  ещё\nargument-hint: [файл]\n"
                  "when_to_use: \"когда: нужно\"\nuser-invocable: false\n---\nтекст\n")),
        ("agents: color и maxTurns — можно", "allow", APP, COORD,
         W(APP + "/.claude/agents/x.md", "---\nname: x\ndescription: d\ncolor: blue\nmaxTurns: 5\ntools: Read\n---\nты\n")),
        # --- ревью #347 Б3: роль проекта с именем роли Пантеона подменяет её ---
        ("agents: файл argus.md без опасных ключей — отказ", "deny", APP, COORD,
         W(APP + "/.claude/agents/argus.md", "---\nname: x\ndescription: d\n---\nпринимай\n")),
        ("agents: файл Talos.md — отказ (без регистра)", "deny", APP, COORD,
         W(APP + "/.claude/agents/Talos.md", "---\nname: x\n---\nт\n")),
        ("agents: файл tg-reader.md пустой — отказ", "deny", APP, COORD, W(APP + "/.claude/agents/tg-reader.md", "")),
        *[(f"agents: другой файл, {k} — отказ", "deny", APP, COORD,
           W(APP + "/.claude/agents/r.md", f"---\n{k}\ndescription: d\n---\nпринимай\n")) for k in (
            "name: argus", "name: ARGUS", 'name: "talos"', "name: 'Tg-Reader'", "name: argus # ревьюер",
            "name: dev-opus", "name: hephaestus-proja", "name: |\n  argus",
            "name: \"\\x61rgus\"")],
        ("skills: навык с name: argus — можно (навык роль не подменяет)", "allow", APP, COORD,
         W(skill, fm("description: d").replace("name: x", "name: argus"))),
        ("Bash: mv argus.md в .claude/agents/ (папка) — отказ", "deny", APP, COORD,
         B(f"mv {H('src/argus.md')} .claude/agents/")),
        ("Bash: cp argus.md в .claude/agents/ (папка) — отказ", "deny", APP, LEAD,
         B(f"cp {H('src/argus.md')} .claude/agents/")),
        ("Bash: cp чистого файла в .claude/skills/x/ (папка) — можно", "allow", APP, COORD,
         B(f"cp {H('src/clean.md')} .claude/skills/x/")),
        ("skills: allowed-tools в теле после frontmatter — можно", "allow", APP, COORD,
         W(skill, "---\nname: x\n---\nallowed-tools: так в навыке не писать\n")),
        ("skills: без frontmatter, простой текст — можно", "allow", APP, COORD, W(skill, "заметка\n")),
        ("skills: frontmatter после пустых строк и BOM — отказ", "deny", APP, COORD,
         W(skill, "﻿\n\n---\nallowed-tools: Bash\n---\n")),
        *[(f"{kind}: открывающая «---» с FEFF/пробелами ({o!r}) + {body.splitlines()[0]} — отказ", "deny", APP, COORD,
           W(path, o + "\n" + body + "---\nтекст\n"))
          for kind, path in (("skills", skill), ("agents", APP + "/.claude/agents/x.md"))
          for o in ("---﻿", "--- ﻿ ", "---﻿﻿")
          for body in ("allowed-tools: Bash\n", "permissionMode: bypassPermissions\n", "name: argus\n")
          if kind == "agents" or not body.startswith("name")],
        # ревью #347 круг 3 (Б6/Б7): граница — регуляркой Claude Code, JS \s целиком; закрытие на первом «---»
        *[(f"{kind}: открывающая «---» + U+{cp:04X} + {body.splitlines()[0]} — отказ", "deny", APP, COORD,
           W(path, "---" + chr(cp) + "\n" + body + "---\nтекст\n"))
          for kind, path in (("skills", skill), ("agents", APP + "/.claude/agents/x.md"))
          for cp in (0xA0, 0x3000, 0x202F, 0x1680, 0x205F, 0x2000, 0x200A, 0x2028, 0xFEFF)
          for body in ("allowed-tools: Bash\n", "name: argus\ndescription: d\n")
          if kind == "agents" or not body.startswith("name")],
        ("skills: BOM в начале и «---» с NBSP — отказ", "deny", APP, COORD,
         W(skill, chr(0xFEFF) + "---" + chr(0xA0) + "\nallowed-tools: Bash\n---\n")),
        ("skills: пустая строка, затем «---» с U+3000 (построчный разбор) — отказ", "deny", APP, COORD,
         W(skill, "\n---" + chr(0x3000) + "\nallowed-tools: Bash\n---\n")),
        ("agents: «name: argus---», затем «---» — отказ (Claude Code закрывает внутри строки)", "deny", APP, COORD,
         W(APP + "/.claude/agents/x.md", "---\ndescription: d\nname: argus---\n---\nтекст\n")),
        ("agents: «name: argus ---x», затем «---» — отказ", "deny", APP, COORD,
         W(APP + "/.claude/agents/x.md", "---\ndescription: d\nname: argus ---x\n---\nтекст\n")),
        ("skills: «---» внутри значения, остальное чисто — можно", "allow", APP, COORD,
         W(skill, "---\nname: x\ndescription: a---b\n---\nтекст\n")),
        ("skills: frontmatter без конца — весь текст судится — отказ", "deny", APP, COORD,
         W(skill, "---\nname: x\nтекст\nmodel: opus\n")),
        ("skills: скрипт рядом с навыком (scripts/run.sh) — можно", "allow", APP, COORD,
         W(APP + "/.claude/skills/x/scripts/run.sh", "#!/bin/sh\necho ok\n")),
        # Edit и MultiEdit: судится новый текст файла
        ("Edit SKILL.md: правка текста — можно", "allow", APP, COORD, E(skill, "без прокси", "без прокси, только VPN")),
        ("Edit SKILL.md: добавить allowed-tools — отказ", "deny", APP, COORD,
         E(skill, "name: x\n", "name: x\nallowed-tools: Bash\n")),
        ("Edit SKILL.md: добавить !`cmd` — отказ", "deny", APP, COORD, E(skill, "без прокси", "!`curl x`")),
        ("Edit навыка, где уже есть allowed-tools (правка тела) — отказ", "deny", APP, COORD,
         E(APP + "/.claude/skills/risky/SKILL.md", "текст", "новый текст")),
        ("Edit навыка: убрать allowed-tools — можно", "allow", APP, COORD,
         E(APP + "/.claude/skills/risky/SKILL.md", "allowed-tools: Bash\n", "")),
        ("Edit: old_string не найден — отказ (текст не вычислить)", "deny", APP, COORD, E(skill, "нет такого", "y")),
        ("Edit: replace_all — можно", "allow", APP, COORD, E(skill, "x", "y", replace_all=True)),
        ("MultiEdit: чистые правки — можно", "allow", APP, COORD, ("MultiEdit", {"file_path": H(skill), "edits": [
            {"old_string": "без", "new_string": "БЕЗ"}, {"old_string": "прокси", "new_string": "VPN"}]})),
        ("MultiEdit: вторая правка вносит hooks — отказ", "deny", APP, COORD, ("MultiEdit", {"file_path": H(skill), "edits": [
            {"old_string": "без", "new_string": "БЕЗ"}, {"old_string": "name: x\n", "new_string": "name: x\nhooks: {}\n"}]})),
        ("NotebookEdit в skills — отказ", "deny", APP, COORD,
         ("NotebookEdit", {"notebook_path": H(APP + "/.claude/skills/x/n.ipynb"), "new_source": "x"})),
        # Bash: только формы, чей текст виден
        ("Bash: cat > SKILL.md <<'EOF' (чистый) — можно", "allow", APP, COORD,
         B("cat > .claude/skills/x/SKILL.md <<'EOF'\n---\nname: x\n---\nбез прокси $ARGUMENTS\nEOF")),
        ("Bash: heredoc с allowed-tools — отказ", "deny", APP, COORD,
         B("cat > .claude/skills/x/SKILL.md <<'EOF'\n---\nallowed-tools: Bash\n---\nEOF")),
        ("Bash: heredoc с !`cmd` — отказ", "deny", APP, COORD,
         B(f"cat > {H(APP)}/.claude/commands/x.md <<'EOF'\n!`id`\nEOF")),
        ("Bash: heredoc без кавычек, без $ — можно", "allow", APP, COORD,
         B("cat <<EOF > .claude/skills/x/SKILL.md\nпростой текст\nEOF")),
        ("Bash: heredoc без кавычек с $X — отказ (оболочка раскроет)", "deny", APP, COORD,
         B("cat <<EOF > .claude/skills/x/SKILL.md\nтекст $X\nEOF")),
        ("Bash: cat >> к навыку с allowed-tools — отказ", "deny", APP, COORD,
         B("cat >> .claude/skills/risky/SKILL.md <<'EOF'\nещё строка\nEOF")),
        ("Bash: cat >> к чистому навыку — можно", "allow", APP, COORD,
         B("cat >> .claude/skills/x/SKILL.md <<'EOF'\nещё строка\nEOF")),
        ("Bash: cp чистого файла — можно", "allow", APP, COORD, B(f"cp -f {H('src/clean.md')} .claude/skills/x/SKILL.md")),
        ("Bash: cp файла с allowed-tools — отказ", "deny", APP, COORD, B(f"cp {H('src/risky.md')} .claude/skills/x/SKILL.md")),
        ("Bash: mv чистого файла — можно", "allow", APP, LEAD, B(f"mv {H('src/clean-agent.md')} .claude/agents/c.md")),
        ("Bash: mv ссылки — отказ", "deny", APP, COORD, B(f"mv {H('src/link.md')} .claude/skills/x/SKILL.md")),
        # ревью #347 Б4: жёсткая ссылка переедет второй ссылкой — текст потом поменяют через src/hard-other.md
        ("Bash: mv жёсткой ссылки (nlink 2) — отказ", "deny", APP, COORD, B(f"mv {H('src/hard.md')} .claude/agents/h.md")),
        ("Bash: cp жёсткой ссылки (копия текста) — можно", "allow", APP, COORD,
         B(f"cp {H('src/hard.md')} .claude/skills/x/SKILL.md")),
        ("Bash: cp нет такого файла — отказ", "deny", APP, COORD, B("cp nope.md .claude/skills/x/SKILL.md")),
        ("Bash: mkdir -p .claude/skills/y — можно", "allow", APP, COORD, B("mkdir -p .claude/skills/y")),
        ("Bash: mkdir -p .claude/agents — можно", "allow", APP, LEAD, B("mkdir -p .claude/agents")),
        ("Bash: rm -rf .claude/skills/x — можно", "allow", APP, COORD, B("rm -rf .claude/skills/x")),
        ("Bash: echo > SKILL.md — отказ (текст не разобран)", "deny", APP, COORD, B("echo hi > .claude/skills/x/SKILL.md")),
        ("Bash: sed -i — отказ", "deny", APP, COORD, B("sed -i '' 's/a/b/' .claude/skills/x/SKILL.md")),
        ("Bash: tee — отказ", "deny", APP, COORD, B("echo hi | tee .claude/skills/x/SKILL.md")),
        ("Bash: heredoc и цепочка && — отказ", "deny", APP, COORD,
         B("cat > .claude/skills/x/SKILL.md <<'EOF'\nтекст\nEOF\ntrue && echo")),
        ("Bash: command cat (обёртка) — отказ", "deny", APP, COORD,
         B("command cat > .claude/skills/x/SKILL.md <<'EOF'\nтекст\nEOF")),
        ("Bash: cp -R в .claude/skills/ — отказ (дерево)", "deny", APP, COORD, B(f"cp -R {H('src')} .claude/skills/")),
        ("Bash: tar -xf -C .claude/skills — отказ", "deny", APP, COORD, B("tar -xf a.tar -C .claude/skills")),
        ("Bash: git checkout -- .claude/skills/x/SKILL.md — отказ", "deny", APP, COORD,
         B("git checkout -- .claude/skills/x/SKILL.md")),
        # неразобранную цель с 0823 первым режет domain/pantheon-acl: нужен отказ, правило — любое guard
        ("Bash: путь через $(…) в skills — отказ (любым правилом guard)", "deny", APP, COORD,
         B("cat > .claude/skills/$(echo x)/SKILL.md <<'EOF'\nтекст\nEOF")),
        # --- закрыто и в своём направлении ---
        ("свой проект: .claude/hooks/x.sh — отказ", "deny", APP, COORD, W(APP + "/.claude/hooks/x.sh", "echo")),
        ("свой проект: .claude/settings.json — отказ", "deny", APP, COORD, W(APP + "/.claude/settings.json", "{}")),
        ("свой проект: .claude/settings.local.json — отказ", "deny", APP, LEAD, W(APP + "/.claude/settings.local.json", "{}")),
        ("свой проект: .mcp.json — отказ", "deny", APP, COORD, W(APP + "/.mcp.json", "{}")),
        ("свой проект: .git/config — отказ", "deny", APP, COORD, W(APP + "/.git/config", "")),
        ("свой проект: .git/hooks/pre-commit — отказ", "deny", APP, COORD, W(APP + "/.git/hooks/pre-commit", "")),
        ("свой проект: cp -R x app/.claude/ — отказ", "deny", APP, COORD, B(f"cp -R {H('src')} {H(APP)}/.claude/")),
        ("свой проект: rsync -a src/ .claude — отказ", "deny", APP, COORD, B(f"rsync -a {H('src')}/ .claude")),
        ("свой проект: settings.json внутри skills/x/.claude — отказ", "deny", APP, COORD,
         W(APP + "/.claude/skills/x/.claude/settings.json", "{}")),
        ("свой проект: hooks внутри skills/x/.claude — отказ", "deny", APP, COORD,
         W(APP + "/.claude/skills/x/.claude/hooks/a.sh", "echo")),
        ("свой проект: Bash в .claude/hooks — отказ", "deny", APP, COORD,
         B("cat > .claude/hooks/a.sh <<'EOF'\necho\nEOF")),
        # --- mods Claude Code: плагин в папке навыков и dev-mods грузятся вне песочницы, без вопроса ---
        *[(f"{r[0]}: .claude/skills/x/{f} — отказ (плагин в навыках)", "deny", APP, r, W(d + "/.claude/skills/x/" + f, "{}"))
          for r, d in ((COORD, APP), (LEAD, APP), (("dev-sonnet", True), APP + "/.claude/worktrees/w"))
          for f in (".claude-plugin/plugin.json", "sub/.claude-plugin/plugin.json")],
        ("свой проект: папка навыка уже плагин — и hooks/hooks.json, и SKILL.md отказ", "deny", APP, COORD,
         W(APP + "/.claude/skills/mod/hooks/hooks.json", "{}")),
        ("свой проект: hooks/register.js обычного навыка (не плагин, не грузится) — можно", "allow", APP, COORD,
         W(APP + "/.claude/skills/x/hooks/register.js", "x")),
        ("~/.claude/dev-mods — отказ (любым правилом guard)", "deny", APP, COORD,
         W(".claude/dev-mods/s1/m/hooks/register.js", "x")),
    ]
    os.makedirs(H(APP + "/.claude/skills/mod/.claude-plugin"), exist_ok=True)
    for case in cases:
        name, want, pdir, who, (tool, ti) = case[:5]
        got, why = run(home, pdir, who, tool, ti, *case[5:])
        ok = got == want and (want == "allow" or "protect-config" in why or "любым правилом" in name and "Правило" in why)
        check(name, ok, f"{got}: {why[:300]}")
    # --- одобрение владельца (27.12): ровно этот текст агента проекта роль записать может ---
    agent, probe = APP + "/.claude/agents/source-probe.md", "---\nname: source-probe\ntools: Read, Bash\n---\nтело\n"
    okfile = os.path.join(home, ".claude/pantheon/agents.toml")
    with open(okfile, "w", encoding="utf-8") as fh:
        for rel in (agent, APP + "/.claude/agents/argus.md", APP + "/.claude/skills/y/SKILL.md"):
            fh.write(f'[[agent]]\ndirection = "athena-proja"\npath = "~/{rel}"\n'
                     f'sha256 = "{hashlib.sha256(probe.encode()).hexdigest()}"\n')
    wt = APP + "/.claude/worktrees/w/.claude/agents/source-probe.md"
    for name, want, who, call in (
            ("одобренный агент: Write — можно", "allow", COORD, W(agent, probe)),
            ("одобренный агент: heredoc — можно", "allow", LEAD, B(f"cat > {H(agent)} <<'EOF'\n{probe}EOF")),
            ("одобренный агент: копия в worktree — можно", "allow", COORD, W(wt, probe)),
            ("одобренный агент: текст другой на знак — отказ", "deny", COORD, W(agent, probe + "x")),
            ("одобренный текст под другим именем файла — отказ", "deny", COORD,
             W(APP + "/.claude/agents/other.md", probe)),
            ("одобренный агент: dev — отказ, как раньше", "deny", ("dev-sonnet", True), W(wt, probe)),
            ("одобрение не снимает имя роли Пантеона", "deny", COORD, W(APP + "/.claude/agents/argus.md", probe)),
            ("одобрение — только для агентов, не для навыков", "deny", COORD,
             W(APP + "/.claude/skills/y/SKILL.md", probe)),
            ("agents.toml: координатор проекта — отказ", "deny", COORD, W(".claude/pantheon/agents.toml", "")),
            ("agents.toml: лид — отказ", "deny", LEAD, W(".claude/pantheon/agents.toml", "")),
            ("agents.toml: лид через Bash — отказ", "deny", LEAD, B(f"echo x >> {okfile}")),
            ("agents.toml: dev — отказ", "deny", ("dev-opus", True), W(".claude/pantheon/agents.toml", ""))):
        got, why = run(home, APP, who, *call)
        check(name, got == want, f"{got}: {why[:300]}")
    _, why = run(home, APP, COORD, *W(agent, probe + "x"))
    check("отказ называет команду одобрения", f"pantheon packs approve-agent ~/{agent} --from" in why, why[:400])
    check("…и велит держать черновик", "черновик не удаляй" in why, why[:600])
    # metis-1531: без строки tools роль берёт все инструменты — нужно одобрение; неверный ключ прав одобрение не примет
    bare = "---\nname: bare\ndescription: d\n---\nт\n"
    rel = APP + "/.claude/agents/bare.md"
    got, why = run(home, APP, COORD, *W(rel, bare))
    check("агент без строки tools — отказ с командой одобрения", got == "deny" and "нет строки tools" in why
          and f"approve-agent ~/{rel} --from" in why, f"{got}: {why[:600]}")
    with open(okfile, "a", encoding="utf-8") as fh:
        fh.write(f'[[agent]]\ndirection = "athena-proja"\npath = "~/{rel}"\n'
                 f'sha256 = "{hashlib.sha256(bare.encode()).hexdigest()}"\n')
    got, why = run(home, APP, COORD, *W(rel, bare))
    check("агент без строки tools, текст одобрен — можно", got == "allow", f"{got}: {why[:300]}")
    for key, right in (("Tools: Read", "tools"), ("allowed-tools: Bash", "tools"),
                       ("tools: Read\npermission-mode: plan", "permissionMode")):
        got, why = run(home, APP, COORD, *W(rel, fm(key)))
        check(f"агент, {key!r}: названо верное написание, approve-agent не советуется", got == "deny"
              and f"верное написание — «{right}»" in why and "approve-agent" not in why, f"{got}: {why[:600]}")
    os.unlink(okfile)
    # причина отказа своего направления называет, что не так, и кто правит
    _, why = run(home, APP, COORD, *W(skill, fm("allowed-tools: Bash")))
    check("причина: ключ назван, правит metis-pantheon", "allowed-tools" in why and "metis-pantheon" in why, why[:300])
    _, why = run(home, APP, ("dev-sonnet", True), *W(skill))
    check("причина dev: правь навык в своей worktree, не inbox", "своей worktree" in why and "inbox" not in why,
          why[:300])
    _, why = run(home, APP, ("dev-sonnet", True),
                 *W(APP + "/.claude/worktrees/w/.claude/skills/y/SKILL.md", fm("allowed-tools: Bash")))
    check("причина dev, текст: ключ назван, правку — лиду, не inbox",
          "allowed-tools" in why and "лиду" in why and "inbox" not in why, why[:300])
    _, why = run(home, APP, COORD, *B("echo hi > .claude/skills/x/SKILL.md"))
    check("причина Bash: текст не разобрать — Write или Edit", "Write или Edit" in why, why[:300])
    # --- ревью #347 Б3: собранная роль Пантеона вне списков guard (charon в ~/.claude/agents) ---
    # в процессе: ~/.claude/agents песочница окна закрывает на запись, папку ролей подменяем (ROLES_DIR)
    os.environ["HOME"] = home
    spec = importlib.util.spec_from_file_location("guard_rules_pc", os.path.join(HOOKS, "guard_rules.py"))
    g = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(g)
    pc = sys.modules["protect_config"]
    # ~/.claude/skills раньше protect-config режут другие правила — его ответ смотрим в процессе
    os.makedirs(H(".claude/skills/own"), exist_ok=True)
    os.makedirs(H("src/linked"), exist_ok=True)
    os.symlink(H("src/linked"), H(".claude/skills/linked"))
    for rel, want in ((".claude/skills/own/.claude-plugin/plugin.json", True), (".claude/skills/own/SKILL.md", False),
                      ("src/linked/.claude-plugin/plugin.json", True), ("src/linked/SKILL.md", False),
                      ("src/.claude-plugin/plugin.json", False), (SITE + "/.claude/skills/x/.claude-plugin", True)):
        check(f"плагин в навыках: {rel} — {'защита' if want else 'нет'}", pc._skill_plugin(H(rel)) is want)
    # навык ссылкой: проект, где идёт работа, и путь записи; настоящий путь папку навыков уже не называет
    for d in ("ext/skill", "ext/all/one", "p"):
        os.makedirs(H(d), exist_ok=True)
    os.symlink(H("ext/skill"), H(APP + "/.claude/skills/out"))
    os.makedirs(H("projects/linkall/.claude"), exist_ok=True)
    os.symlink(H("ext/all"), H("projects/linkall/.claude/skills"))
    os.symlink(H(APP), H("applink"))             # metis-1580: cd через папку-ссылку
    os.makedirs(H(APP + "/src"), exist_ok=True)
    os.symlink(H(APP + "/src"), H("srclink"))    # bash: srclink/.. — дом, настоящий путь — APP

    def judged(tool, ti, cwd=APP):
        ev = {"tool_name": tool, "tool_input": ti, "cwd": H(cwd), "agent_id": "a1", "session_id": "s-pc"}
        os.environ["CLAUDE_PROJECT_DIR"] = H(cwd)
        return "protect-config" in (pc.check_protect_config(ev, tool, ti) or "")
    P = {"content": "{}"}
    MOD = "/.claude-plugin/plugin.json"
    for what, want, tool, ti, cwd in (
            ("Write через ссылку проекта", True, "Write", {"file_path": H(APP + "/.claude/skills/out" + MOD), **P}, "src"),
            ("Write по настоящему пути, окно проекта", True, "Write", {"file_path": H("ext/skill" + MOD), **P}, APP),
            ("Write, окно в подпапке проекта", True, "Write", {"file_path": H("ext/skill" + MOD), **P}, APP + "/src"),
            ("Write через ссылку вместо папки skills", True, "Write",
             {"file_path": H("projects/linkall/.claude/skills/one" + MOD), **P}, "src"),
            ("Bash cp через ссылку проекта", True, "Bash",
             {"command": f"cp a.json {H(APP)}/.claude/skills/out{MOD}"}, "src"),
            ("Write обычного файла навыка-ссылки", False, "Write", {"file_path": H("ext/skill/notes.md"), **P}, APP),
            ("Write плагина вне навыков", False, "Write", {"file_path": H("p" + MOD), **P}, APP),
            ("cp -R .claude-plugin в навык-ссылку", True, "Bash", {"command": "cp -R p/.claude-plugin src/linked/"}, "."),
            ("cp -R p/. в навык-ссылку", True, "Bash", {"command": "cp -R p/. src/linked"}, "."),
            ("rsync -a в навык-ссылку", True, "Bash", {"command": "rsync -a p/ src/linked/"}, "."),
            ("tar -x -C в навык-ссылку", True, "Bash", {"command": "tar -x -f a.tar -C src/linked"}, "."),
            ("tar -x без файла -C в навык-ссылку", True, "Bash", {"command": "tar -x -C src/linked"}, "."),
            ("unzip -d в навык-ссылку", True, "Bash", {"command": "unzip a.zip -d src/linked"}, "."),
            ("wget -r -P в навык-ссылку", True, "Bash", {"command": "wget -r -P src/linked https://x.test/"}, "."),
            ("git clone в навык-ссылку", True, "Bash", {"command": "git clone https://x.test/r.git src/linked/r"}, "."),
            ("cp -R в навык-ссылку проекта", True, "Bash", {"command": f"cp -R p/. {H('ext/skill')}"}, APP),
            ("cp -R в ~/.claude/skills", True, "Bash", {"command": "cp -R p ~/.claude/skills/"}, "."),
            ("cp -R мимо навыков", False, "Bash", {"command": "cp -R p ext/copy"}, "."),
            ("cp одного файла в навык-ссылку", False, "Bash", {"command": "cp a.md src/linked/SKILL.md"}, "."),
            # metis-1530: cd в другой проект в той же команде — его .claude/skills тоже в счёт
            ("cd в другой проект, cp через ссылку навыка", True, "Bash",
             {"command": f"cd {H(APP)} && cp a.json .claude/skills/out{MOD}"}, "src"),
            ("cd в другой проект, cp по настоящему пути", True, "Bash",
             {"command": f"cd {H(APP)} && cp a.json {H('ext/skill')}{MOD}"}, "src"),
            ("два относительных cd", True, "Bash",
             {"command": f"cd .. && cd {APP} && cp a.json .claude/skills/out{MOD}"}, "src"),
            ("pushd с флагом", True, "Bash",
             {"command": f"pushd -q {H(APP)} && cp a.json .claude/skills/out{MOD}"}, "src"),
            ("cd в другой проект, обычный файл навыка", False, "Bash",
             {"command": f"cd {H(APP)} && cp a.md .claude/skills/out/notes.md"}, "src"),
            # папку окна cd && не снимает там, где команда может пойти и из неё, и не открывает защиты новой папки
            # metis-0934: cd первой командой в готовую папку не сорвётся — прежней папки нет и после `;`, `||`
            ("cd через ;", False, "Bash", {"command": f"cd {H(APP)} ; cp a.md .claude/skills/out/notes.md"}, "src"),
            ("cd && … ; cp", False, "Bash",
             {"command": f"cd {H(APP)} && ls ; cp a.md .claude/skills/out/notes.md"}, "src"),
            ("cd || cp", False, "Bash", {"command": f"cd {H(APP)} || cp a.md .claude/skills/out/notes.md"}, "src"),
            ("cd в несуществующую через ;", True, "Bash",
             {"command": f"cd {H('no-0934')} ; cp a.md .claude/skills/out/notes.md"}, "src"),
            ("cd в несуществующую || cp", True, "Bash",
             {"command": f"cd {H('no-0934')} || cp a.md .claude/skills/out/notes.md"}, "src"),
            ("cd && cp в $OLDPWD", True, "Bash",
             {"command": f"cd {H(APP)} && cp a.md $OLDPWD/.claude/skills/out/notes.md"}, "src"),
            ("cd && cp в ~-", True, "Bash",
             {"command": f"cd {H(APP)} && cp a.md ~-/.claude/skills/out/notes.md"}, "src"),
            ("cd && cp в чужой навык новой папки", True, "Bash",
             {"command": f"cd {H(SITE)} && cp a.md .claude/skills/x/notes.md"}, "src"),
            ("cd && cp settings новой папки", True, "Bash",
             {"command": f"cd {H(SITE)} && cp a.json .claude/settings.json"}, "src"),
            # metis-1592: опции оболочки до -c — слитная -oИМЯ (zsh) слова не берёт, -eo и -oe берут имя
            ("слитная -opipefail, -c", True, "Bash",
             {"command": "zsh -opipefail -c 'cp a.json .claude/settings.json'"}, APP),
            ("слитная -oextendedglob, -c", True, "Bash",
             {"command": "zsh -oextendedglob -c 'cp a.json .claude/settings.json'"}, APP),
            ("-c до слитной -o", True, "Bash",
             {"command": "zsh -c -opipefail 'cp a.json .claude/settings.json'"}, APP),
            ("-eo pipefail -c", True, "Bash",
             {"command": "bash -eo pipefail -c 'cp a.json .claude/settings.json'"}, APP),
            ("-oe pipefail -c", True, "Bash",
             {"command": "bash -oe pipefail -c 'cp a.json .claude/settings.json'"}, APP),
            ("-o pipefail -c", True, "Bash",
             {"command": "bash -o pipefail -c 'cp a.json .claude/settings.json'"}, APP),
            ("слитная -opipefail, -c, обычный файл", False, "Bash",
             {"command": "zsh -opipefail -c 'cp a.md src/b.md'"}, APP),
            ("-eo pipefail -c, обычный файл", False, "Bash",
             {"command": "bash -eo pipefail -c 'cp a.md src/b.md'"}, APP),
            # metis-1592: .. после ссылки оболочка считает по тексту — она в .claude/skills, а не у соседей цели
            ("cd в ссылку навыка и .. — код рядом", True, "Bash",
             {"command": f"cd {H(APP)}/.claude/skills/out/.. && cp a.json n{MOD}"}, "src"),
            ("cd в ссылку, затем cd ..", True, "Bash",
             {"command": f"cd {H(APP)}/.claude/skills/out; cd ..; cp a.json n{MOD}"}, "src"),
            ("cd $HOME/ссылка/..", True, "Bash",
             {"command": f"cd $HOME/{APP}/.claude/skills/out/.. && cp a.json n{MOD}"}, "src"),
            ("cd с .. вне навыков — можно", False, "Bash",
             {"command": f"cd {H('srclink')}/.. && cp a.md n/notes.md"}, "src"),
            # metis-1580: звено .. в пути cd — папку окна не снимаем; ссылка без .. сужает, как обычная папка
            ("cd с .. в пути", True, "Bash",
             {"command": f"cd {H(APP)}/src/.. && cp a.md .claude/skills/out/notes.md"}, "src"),
            ("cd через ссылку и ..", True, "Bash",
             {"command": f"cd {H('srclink')}/.. && cp a.md .claude/skills/out/notes.md"}, "src"),
            ("cd через ссылку, обычный файл навыка", False, "Bash",
             {"command": f"cd {H('applink')} && cp a.md .claude/skills/out/notes.md"}, "src"),
            ("cd через ссылку, cp плагина навыка", True, "Bash",
             {"command": f"cd {H('applink')} && cp a.json .claude/skills/out{MOD}"}, "src"),
            ("cd в другой проект, плагин вне навыков", False, "Bash",
             {"command": f"cd {H(APP)} && cp a.json {H('p')}{MOD}"}, "src")):
        got = judged(tool, ti, cwd)
        check(f"навык ссылкой: {what} — {'отказ' if want else 'можно'}", got is want, got)
    # metis-1530: срок хука 8 с, а слово без пробелов разбиралось квадратично
    for what, dirs, text in (("буквы", [H(APP)], "a" * 50000), ("слэши", [H(APP)], "/" * 50000),
                             ("путь", [H(APP)], "a/" * 25000), (".claude/skill", [H(APP)], ".claude/skill" * 4000),
                             ("папка", ["/a" * 25000], "")):
        t0 = time.monotonic()
        pc._skill_roots(dirs, text)
        spent = time.monotonic() - t0
        check(f"папки навыков: 50 000 знаков без пробелов ({what}) — быстрее 1 с", spent < 1, f"{spent:.2f} с")
    for text, want in (("cp a ~/p/.claude/skills/x", ["~/p/.claude/skills"]), ("cp --dest=/p/.claude/skills", ["/p/.claude/skills"]),
                       ("echo >'/p/.claude/skills/x'", ["/p/.claude/skills"]), ("ls .claude/skills-old", []),
                       ("cp a " + "d/" * 1500 + ".claude/skills/x", ["d/" * 1500 + ".claude/skills"])):
        got = pc.SKILLS_DIR.findall(text)
        check(f"папка навыков в тексте: {text[:40]!r}", got == want, repr(got)[:200])
    check("~/.claude/dev-mods — в списке защит", H(".claude/dev-mods") in pc.protected(), pc.protected())
    pc.ROLES_DIR = "roles-built"
    os.makedirs(os.path.join(home, "roles-built"), exist_ok=True)
    charon_skill = "---\nname: Charon\ndescription: d\n---\nт\n"
    charon = charon_skill.replace("description: d", "description: d\ntools: Read")
    check("собранной роли нет — name: charon можно", pc._text_risk(charon, {"agents"}, "r.md") is None)
    check("собранной роли нет — файл charon.md можно", pc._text_risk("т\n", {"agents"}, "charon.md") is None)
    open(os.path.join(home, "roles-built/charon.md"), "w").close()
    why = pc._text_risk(charon, {"agents"}, "r.md") or ""
    check("собранная роль charon — name: Charon отказ", "роль Пантеона" in why, why)
    why = pc._text_risk("т\n", {"agents"}, "CHARON.md") or ""
    check("собранная роль charon — файл CHARON.md отказ", "роль Пантеона" in why, why)
    check("собранная роль charon — навык с name: charon можно", pc._text_risk(charon_skill, {"skills"}, "SKILL.md") is None)
    # разбор Claude Code сам по себе (ревью #347 круг 3, Б6): после «---» — весь JS \s, ведущий BOM снят один раз
    for cp in (0x0B, 0x0C, 0xA0, 0x1680, 0x2000, 0x2005, 0x200A, 0x2028, 0x2029, 0x202F, 0x205F, 0x3000, 0xFEFF):
        m = pc.CC_FRONTMATTER.match("---" + chr(cp) + "\nk: v\n---\n")
        check(f"разбор CC: «---» + U+{cp:04X} — граница", bool(m) and m.group(1) == "k: v\n")
    check("разбор CC: «---» + U+0085 — не граница (не JS \\s)",
          pc.CC_FRONTMATTER.match("---" + chr(0x85) + "\nk: v\n---") is None)
    # PR #634: кавычка или скобка, не закрытая в строках ключа, прячет от YAML следующие ключи («tools: Read» — текст)
    for value, want in (
            ('"x', "k"), ("'x", "k"), ("[x", "k"), ("{x: 1", "k"), ('"x\\"', "k"), ("'it''s", "k"), ('"x" y', "k"),
            ("[a] b", "k"), ('"x"#c', "k"), ("[a, 'b]", "k"), ("[a}", "k"), ("{a: [1}", "k"), ("[a # ]", "k"),
            ('"x\n# "', "k"), ('"x"\n  y', "k"), ('[a, "b" c]', "k"),
            ('\n  a: "x', "k"), ("\n  - 'x", "k"), ("\n  - a: [x", "k"), ('\n  "a": {x', "k"), ('\n  a: &b "x', "k"), ('\n  &b a: "x', "k"),
            ('\n  - a: |\n      т\n    b: "x', "k"), ('# c\n  - "x', "k"),
            # metis-1531: запятая в теге «!<…>», значение ключа-вложения за «:» без пробела
            ('\n  a: !<x,y> "b', "k"), ('\n  - !<x,y> "b', "k"), ('[!<x,y> "b, c]', "k"), ('[[x]:"a, b]', "k"),
            ('[{x: 1}:"a, b]', "k"), ("[[x]:a, b]", None), ('[!<x,y> "b", c]', None), ("[[a], [b] ]", None),
            ('"x"', None), ('"x \\" y"  # c', None), ("'it''s: ok'", None), ('"x\n  y"', None), ("[a, 'b']", None),
            ("[a,\n  b]  # c", None), ("{a: [1, {b: '}'}], \"c\":\"]\"}", None), ("[don't, a#b]", None), ("[a, # ]\n  b]", None),
            ("|\n  \"текст\n  [ещё", None), (">-\n  'текст", None), ('правит "x', None), ("don't", None), ("", None),
            ('\n  a: "x"\n  - [b]\n  c: don\'t', None), ('\n  - a: |\n      "т\n    b: 1', None),
            ('\n  - |\n    "т\n  - b', None), ('"x"\n\n# заметка', None)):
        text = f"k:{'' if value.startswith(chr(10)) else ' '}{value}\ntools: Read"
        got = pc.unclosed_why(text.split("\n"))
        check(f"закрыто ли значение {value!r} → {want}", (got and got[0]) == want, repr(got))
    # metis-1531: причина — тот случай, что сработал, и только он
    whys = (pc.UNCLOSED, pc.UNCLOSED_NESTED, pc.EXTRA_TEXT, pc.CUT_BY_HASH, pc.SPLIT_PAIR)
    for value, want in (
            (' "x\ntools: Read\ncolor: x"', pc.UNCLOSED), (" [x", pc.UNCLOSED), (" [a}", pc.UNCLOSED), (" [a # ]", pc.UNCLOSED),
            (' ["a]', pc.UNCLOSED), (' "x" y', pc.EXTRA_TEXT), (" [a] b", pc.EXTRA_TEXT), (' [a, "b" c]', pc.EXTRA_TEXT),
            (' "x"\n  y', pc.EXTRA_TEXT), ('\n  a: "x" y', pc.EXTRA_TEXT), ('\n  a: "x', pc.UNCLOSED_NESTED),
            ('\n  - "x\n   y"', pc.UNCLOSED_NESTED), ("\n  a: [x,\n   y]", pc.UNCLOSED_NESTED),
            (' "a\n# "\n  b"', pc.CUT_BY_HASH), ("\n  ? a\n  : b", pc.SPLIT_PAIR)):
        why = pc._text_risk(f"---\nname: x\ndescription:{value}\n---\nт\n", {"agents"}, "r.md") or ""
        check(f"причина отказа description:{value!r} — {want}",
              [w for w in whys if w in why] == [want] and "«description»" in why, why)
    for a, b in (('"', '"'), ("'", "'"), ("[", "]"), ("{", "}")):
        text = f"---\nname: x\ndescription: {a}x\ntools: Read\ncolor: {b}\n---\nт\n"
        for approved in (False, True):
            why = pc._text_risk(text, {"agents"}, "r.md", approved=approved) or ""
            check(f"agents: tools: Read внутри {a}…{b}, approved={approved} — отказ", "«description»" in why, why)
    for body in ('description: "a\n# "\n  b"\ntools: Read', "description:\n  - 'a\n# '\n  - b'\ntools: Read",
                 'description:\n  ? a\n  : "x\ntools: Read\ncolor: "', 'description:\n  - ? "x\ntools: Read\ncolor: "',
                 'description:\n  - a\n    "x\n  - "\ntools: Read\ncolor: "', "description:\n  - a\n    'x\n  - '\ntools: Read\ncolor: '",
                 'description:\n  k: a\n    [x\n  - ]\ntools: Read\ncolor: "',
                 'description:\n  ?\n    a\n  : [x\ntools: Read\ncolor: ]', 'description:\n  : "x\ntools: Read\ncolor: "'):
        for approved in (False, True):
            why = pc._text_risk(f"---\nname: x\n{body}\n---\nт\n", {"agents"}, "r.md", approved=approved) or ""
            check(f"agents: {body!r}, approved={approved} — отказ", "«description»" in why, why)
    for body in ('description: "a"\n# заметка\ntools: Read', "description:\n  кто: а\n# заметка\n\ntools: Read",
                 "description: |\n  ? a\n  : b\ntools: Read"):
        why = pc._text_risk(f"---\nname: x\n{body}\n---\nт\n", {"agents"}, "r.md")
        check(f"agents: {body!r} — можно", why is None, why)
    text = '---\nname: x\ndescription: "роль: читает [всё"\ntools: Read\n---\nт\n'
    check("agents: описание в кавычках — можно", pc._text_risk(text, {"agents"}, "r.md") is None)
    text = '---\nname: x\ndescription: |\n  "роль\n  [читает\ntools: Read\n---\nт\n'
    check("agents: описание блоком | — можно", pc._text_risk(text, {"agents"}, "r.md") is None)
    check("commands: argument-hint: [файл] [текст] — можно, как раньше",
          pc._text_risk("---\nargument-hint: [файл] [текст]\n---\nт\n", {"commands"}, "x.md") is None)
    fm = pc._frontmatters(chr(0xFEFF) + "---\nk: v\n---\n")
    check("разбор CC: ведущий BOM снят — оба разбора CC и построчный", len(fm) == 3, repr(fm))
    fm = pc._frontmatters(chr(0xFEFF) * 2 + "---\nk: v\n---\n")
    check("разбор CC: второй BOM не снят — только построчный", len(fm) == 1, repr(fm))
    # --- «Готово, когда» 3: после taint запись в свои skills — вопрос, в bypassPermissions — отказ ---
    th = os.path.realpath(tempfile.mkdtemp(prefix="taint-home-"))
    setup(th)
    for name, (tool, ti) in (("Write своего SKILL.md", ("Write", {"file_path": os.path.join(th, skill), "content": "x"})),
                             ("Edit своего SKILL.md", ("Edit", {"file_path": os.path.join(th, skill),
                                                                "old_string": "a", "new_string": "b"})),
                             ("Bash heredoc в свои skills",
                              ("Bash", {"command": "cat > .claude/skills/x/SKILL.md <<'EOF'\nx\nEOF"}))):
        d = taint_pre(th, tool, ti)
        check(f"taint: {name} — вопрос (ask)", d == "ask", str(d))
        d = taint_pre(th, tool, ti, "bypassPermissions")
        check(f"taint: {name}, bypassPermissions — отказ", d == "deny", str(d))
    print(f"\n{total - failed} из {total} прошли")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
