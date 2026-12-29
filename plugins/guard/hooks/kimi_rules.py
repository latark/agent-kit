"""Проверки protect-config только для сессии Kimi Code. Зовёт protect_config.check_protect_config, когда kimi_gate.py
поставил обработчикам GUARD_KIMI=1; сессии Claude Code и Codex сюда не попадают.

1. Своя защита — config.toml Kimi (~/.kimi-code и $KIMI_CODE_HOME: в нём записи [[hooks]]), ~/.claude/settings.json,
   hooks.json и config.toml Codex и папка обработчиков guard в копии маркетплейса — агенту закрыта. Разбор целей Bash —
   общий с codex_rules.py.
2. Команда kimi с другой папкой настроек (KIMI_CODE_HOME=, HOME=, unset) запускает Kimi без хуков — отказ. Флага,
   выключающего хуки, у kimi нет. Команды codex — codex_cli.py.
3. Запреты владельца из настроек Claude Code — codex_deny.py, и для Read, Grep, Glob: в Kimi это отдельные инструменты.
Это защита от ошибки агента, а не от намеренного обхода.
"""
import os
import re

import codex_cli
import codex_deny
import codex_rules
import protect_config as C

READS = ("Read", "Grep", "Glob")
WORDS = re.compile(r"\.kimi-code(?![\w-])|\.codex(?![\w-])|marketplaces/agent-kit|\.claude/settings\.json", re.I)
NAME = re.compile(r"kimi(?:-code)?(?:@\S*)?", re.I)
HOME_SWAP = re.compile(r"(?<!\w)(?:KIMI_CODE_)?HOME=|(?:\bunset\s+|\s-u\s*|--unset[= ])[\"']?KIMI_CODE_HOME\b")
# команду не разобрать — судится её текст
RAW = re.compile(r"(?<!\w)(?:KIMI_CODE_)?HOME=.*\bkimi\b", re.S)
CLI_REASON = ("Правило protect-config: команда kimi с другой папкой настроек запускает Kimi без проверок Пантеона. "
              "Агент её не выполняет — попросите владельца.")


def kimi_files():
    """config.toml Kimi: ~/.kimi-code и $KIMI_CODE_HOME."""
    folders = [os.path.join(C.G.HOME, ".kimi-code")]
    if os.environ.get("KIMI_CODE_HOME"):
        folders.append(os.environ["KIMI_CODE_HOME"])
    return [os.path.realpath(os.path.join(d, "config.toml")) for d in folders]


def cli_problem(cmd, cwd):
    if "kimi" not in cmd.lower():
        return None
    targets, cmds = C.G.bash_analysis(cmd, cwd)
    if not cmds and C.G.UNRESOLVED in targets:
        return CLI_REASON if RAW.search(cmd) else None
    calls = any(NAME.fullmatch(name or "") for name, _ in cmds)
    return CLI_REASON if calls and HOME_SWAP.search(cmd) else None


def problem(event, tool, tool_input):
    """Причина отказа или None."""
    if tool in READS:
        path = tool_input.get("file_path") or tool_input.get("path") or "."
        names = {"Grep": "glob", "Glob": "pattern"}.get(tool)   # у Grep pattern — искомый текст
        return codex_deny.read_problem(event, path, tool_input.get(names) if names else None)
    cmd = tool_input.get("command") or "" if tool == "Bash" else ""
    if cmd:
        cwd = os.path.realpath(event.get("cwd") or os.getcwd())
        why = cli_problem(cmd, cwd) or codex_cli.problem(cmd, cwd)
        if why:
            return why
    named = WORDS.search(cmd) or ("KIMI_CODE_HOME" in cmd and os.environ.get("KIMI_CODE_HOME"))
    bad = codex_rules.hits(event, tool, tool_input, kimi_files() + codex_rules.guarded(), named)
    if bad is None:
        return "Правило protect-config: цель записи не разобрать, а в команде названы настройки Kimi или файлы guard."
    if bad:
        return (f"Правило protect-config: config.toml Kimi, настройки Claude Code и Codex и файлы guard "
                f"({C._tilde(bad[0])}) агент не меняет — на них держится проверка этой сессии. Нужна правка — "
                "попросите владельца.")
    return codex_deny.problem(event, tool, tool_input)
