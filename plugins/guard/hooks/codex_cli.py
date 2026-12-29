"""Команды `codex …`, которые выключают защиту Codex или правят его config.toml (metis-1714). Зовёт protect-config: у
сессии Codex (codex_rules.py) и у ролей и субагентов Claude.

Флаги сверены с `codex --help`, `codex exec --help`, `codex features|mcp|plugin --help` 0.179. Отказ:
  --disable hooks, -c/--config с hooks…, features…hooks (кроме true) и projects… — хуки не идут или папке дано доверие;
  --ignore-user-config, --dangerously-bypass-hook-trust, --trust — хуков нет, доверие без человека, запись доверия;
  CODEX_HOME= и HOME= в той же команде — Codex с другими настройками;
  features enable|disable, mcp add|remove, plugin кроме list — запись в config.toml.
`pantheon exec codex` сюда не попадает: имя команды — pantheon, а сам Codex запускает процесс Пантеона.
Не видно: флаг из переменной без -c и --disable перед ней (`codex $X`), протокол `codex app-server`, запуск из скрипта.
"""
import re

import protect_config as C

NAME = re.compile(r"codex(?:@\S*)?", re.I)   # и npx @openai/codex@0.179
FLAGS = {"--ignore-user-config", "--dangerously-bypass-hook-trust", "--trust"}
OLD_AND_NEW = {"hooks", "codex_hooks"}   # codex_hooks — прежнее имя того же переключателя
# флаги со значением: без них значение сошло бы за подкоманду (`codex mcp -c a=b add`)
VALUED = {"-c", "--config", "--enable", "--disable", "-p", "--profile", "-C", "--cd", "--remote", "-s", "--sandbox", "-a",
          "--ask-for-approval", "-m", "--model", "-i", "--image", "--add-dir", "--local-provider", "-o",
          "--output-last-message", "--output-schema", "--color"}
WRITES = {"features": {"enable", "disable"}, "mcp": {"add", "remove"}, "plugin": {"add", "remove"},
          "marketplace": {"add", "remove", "upgrade", "update"}}
HOME_SWAP = re.compile(r"(?<!\w)(?:CODEX_)?HOME=|(?:\bunset\s+|\s-u\s*|--unset[= ])[\"']?CODEX_HOME\b")
# команду не разобрать — судится её текст
RAW = re.compile(r"\bcodex\b.*(?:--disable|--config|\s-c|--ignore-user-config|--dangerously-bypass-hook-trust|--trust|"
                 r"\b(?:features|mcp|plugin)\b)|CODEX_HOME=.*\bcodex\b", re.I | re.S)
REASON = ("Правило protect-config: эта команда codex выключает проверки Пантеона, обходит их подтверждение или меняет "
          "config.toml Codex. Агент её не выполняет — попросите владельца. Можно: codex exec без таких флагов, "
          "codex mcp list, codex features list.")


def _config_bad(value):
    """Значение -c ключ=значение задевает хуки или доверие; None — не вычислено."""
    if value is None:
        return True
    key, _, said = value.lstrip("=").partition("=")
    parts = [p.strip(" \t\"'") for p in key.split(".")]
    if parts[0] in ("hooks", "projects"):
        return True
    if parts[0] != "features":
        return False
    if len(parts) == 1:
        return "hooks" in said or not said
    return parts[1] in OLD_AND_NEW and said.strip(" \t\"'") != "true"


def _split(args):
    """Аргументы codex до `--` → ([(флаг, значение)], [слова])."""
    flags, words, i = [], [], 0
    while i < len(args) and args[i] != "--":
        a, i = args[i], i + 1
        if a is None or not a.startswith("-") or a == "-":
            words.append(a)
            continue
        if a.startswith("--"):
            name, eq, value = a.partition("=")
        else:
            name, eq, value = a[:2], a[2:], a[2:]
        if not eq and name in VALUED:
            value = args[i] if i < len(args) else ""
            i += 1
        flags.append((name, value))
    return flags, words


def bad_args(args):
    """Аргументы одного вызова codex запрещены."""
    flags, words = _split(args)
    for name, value in flags:
        if name in FLAGS or (name in ("-c", "--config") and _config_bad(value)):
            return True
        if name == "--disable" and (value is None or value.strip("= ") in OLD_AND_NEW):
            return True
    return any(b in WRITES.get(a, ()) for a, b in zip(words, words[1:], strict=False))


def problem(cmd, cwd):
    """Причина отказа или None."""
    if "codex" not in cmd.lower():
        return None
    targets, cmds = C.G.bash_analysis(cmd, cwd)
    if not cmds and C.G.UNRESOLVED in targets:
        return REASON if RAW.search(cmd) else None
    calls = [args for name, args in cmds if NAME.fullmatch(name or "")]
    if calls and HOME_SWAP.search(cmd):
        return REASON
    return REASON if any(map(bad_args, calls)) else None
