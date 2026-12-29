"""Проверки protect-config только для сессии Codex (metis-1710, 1714). Зовёт protect_config.check_protect_config,
когда codex_gate.py поставил обработчикам GUARD_CODEX=1; сессии Claude Code сюда не попадают.

1. Патч через оболочку (`apply_patch <<EOF`, `sh -c 'apply_patch …'`) — отказ. Тело не разбирается: Codex перехватывает
   только простую форму, а остальные запускают программу apply_patch, о правках которой хукам не сообщают.
2. Своя защита — hooks.json и config.toml Codex, ~/.claude/settings.json (в нём запреты владельца) и папка обработчиков
   guard в копии маркетплейса — агенту закрыта: без записи, её подтверждения или обработчика Codex молча перестаёт проверять. Роли у вольной сессии нет, поэтому общий
   список protect-config её не касается; разбор целей Bash — тот же, что у него. Закрыты и профили `*.config.toml` рядом с
   личным, и `.codex/config.toml` любого проекта: у доверенного проекта `[features] hooks = false` там действует.
3. Команды codex, которые выключают хуки или правят config.toml, — codex_cli.py.
4. Запреты владельца из настроек Claude Code — codex_deny.py.
Это защита от ошибки агента, а не от намеренного обхода: запись из скрипта (python, make) не видна, как и в Claude.
"""
import os
import re

import codex_cli
import codex_deny
import protect_config as C

APPLY = re.compile(r"(?<![\w.-])apply_?patch(?![\w.-])", re.I)
APPLY_NAMES = {"apply_patch", "applypatch"}
SELF_FLAG = "--codex-run-as-apply-patch"   # так сам Codex запускает себя вместо программы apply_patch
LOOKUP = {"which", "type", "command", "whence"}   # отдают путь программы: их операнд может стать именем команды
ASSIGN = re.compile(r"[A-Za-z_]\w*=")
SHELLS = {"bash", "sh", "zsh", "dash", "ksh"}
# после этих программ слово apply_patch — текст. Нужны только под обёрткой (`time grep apply_patch x`): её разбор
# считает командой каждый операнд. find и fd здесь нет: их -exec запускает программу
TEXT_TOOLS = {"grep", "egrep", "fgrep", "ggrep", "rg", "ag", "ack", "git", "gh", "echo", "printf", "which", "type", "man",
              "cat", "sed", "awk", "ls", "head", "tail", "wc", "pytest", "python", "python3", "node",
              "vitest", "jest"}
# флаги обёрток перед программой, которые не меняют, что запускается; прочие флаги — отказ. Значения — только такие,
# что сами не сойдут за программу
_NUM, _TIME = r"\d+", r"\d+(?:\.\d+)?[smhd]?"
_SIGNAL = r"(?:\d+|(?:SIG)?(?:TERM|KILL|INT|HUP|QUIT))"
WRAP_FLAGS = {   # обёртка: (флаги одним словом, флаги со значением → вид значения)
    "xargs": (rf"-[0rtx]+|-[0rtx]*[nPL]{_NUM}|-I(?:\{{\}}|%)|--null|--no-run-if-empty|--verbose|--max-(?:args|procs|lines)={_NUM}",
              {"-n": _NUM, "-P": _NUM, "-L": _NUM, "-0n": _NUM, "-0P": _NUM, "-I": r"\{\}|%"}),
    "timeout": (rf"--preserve-status|--foreground|-v|--verbose|--kill-after={_TIME}|--signal={_SIGNAL}",
                {"-k": _TIME, "--kill-after": _TIME, "-s": _SIGNAL, "--signal": _SIGNAL}),
    "time": (r"-[pl]", {})}
WRAP_FLAGS["gtimeout"] = WRAP_FLAGS["timeout"]
PATCH_REASON = ("правьте файлы инструментом apply_patch, не через оболочку: патч внутри команды проверка Пантеона "
                "не видит")
# чем в тексте команды названы защищённые файлы, если саму цель записи разбор не вычислил
WORDS = re.compile(r"\.codex(?![\w-])|marketplaces/agent-kit|\.claude/settings\.json", re.I)


def _program(name, args):
    """Программа под обёрткой: первое слово после известных флагов, срока timeout и присваиваний; None — не ясно."""
    single, valued = WRAP_FLAGS.get(name, ("(?!)", {}))
    i = 0
    while i < len(args) and (args[i] or "").startswith("-"):
        if args[i] in valued and i + 1 < len(args) and re.fullmatch(valued[args[i]], args[i + 1] or "", re.I):
            i += 2
        elif re.fullmatch(single, args[i], re.I if name.endswith("timeout") else 0):
            i += 1
        else:
            return None
    if name.endswith("timeout"):
        if i >= len(args) or not re.fullmatch(_TIME, args[i] or ""):
            return None
        i += 1
    return next((x for x in args[i:] if not (x and ASSIGN.match(x))), None)


def _wrapped_text(name, args):
    """Под обёрткой слово apply_patch — операнд текстовой программы (`time rg apply_patch`) или `command -v`.
    Незнакомый флаг перед программой — не текст: в `env -u cat apply_patch` cat — значение флага, а запускается
    apply_patch."""
    if name not in C.G._WRAPPERS and name != "xargs":
        return False
    if not any(x and os.path.basename(x).lower() in APPLY_NAMES for x in args):
        return False
    if name == "command" and args[0] in ("-v", "-V"):
        return True
    run = _program(name, args)
    return bool(run) and os.path.basename(run) in TEXT_TOOLS


def shell_patch(cmd, cwd):
    """Команда запускает apply_patch — или может запустить, а разбор этого не вычислил."""
    if SELF_FLAG in cmd:
        return True
    targets, cmds = C.G.bash_analysis(cmd, cwd)
    calls = sum(name in APPLY_NAMES for name, _ in cmds)
    if calls > sum(_wrapped_text(name, args) for name, args in cmds):
        return True
    if not APPLY.search(cmd):
        return False
    if not cmds and C.G.UNRESOLVED in targets:   # команда не разобрана
        return True
    fed = {name for name, _ in C.G._STDINS.get((cmd, cwd), ())}
    for name, args in cmds:
        if name in SHELLS and (None in args or (name not in fed and all(x.startswith("-") for x in args))):
            return True   # код оболочке — из переменной или конвейера
        if name == "?" and not any(x and APPLY.search(x) for n, rest in cmds if n not in LOOKUP for x in rest):
            return True   # apply_patch — в самом имени команды: $(which apply_patch)
    return False


def guarded():
    """Файлы, без которых Codex перестаёт проверять: его хуки и настройки, обработчики guard."""
    settings = os.path.join(C.G.HOME, ".claude", "settings.json")   # отсюда codex_deny.py берёт запреты владельца
    kimi = os.path.realpath(os.path.join(C.G.HOME, ".kimi-code", "config.toml"))   # и чужие проверки агент не снимает
    return C.codex_files() + [os.path.realpath(os.path.dirname(C.G.MARKET_GUARD)), settings, os.path.realpath(settings), kimi]


def _codex_config(path, folders):
    """Настройки Codex вне списка guarded(): .codex/config.toml проекта, сама папка .codex, профиль *.config.toml."""
    head, base = os.path.split(C.G._key(path))
    if os.path.basename(head) == ".codex" and base == "config.toml" or base == ".codex":
        return True
    return base.endswith(".config.toml") and head in folders


def hits(event, tool, tool_input, prot, named):
    """Цели записи среди prot и настроек Codex (_codex_config): сам файл или папка над ним (не выше домашней: `cp a ~/` —
    обычное дело). None — цель не разобрать, а named: защищённое названо в тексте команды. Общее с kimi_rules.py."""
    G = C.G
    cwd, targets = G.write_targets(event, tool, tool_input)
    cmd = tool_input.get("command") or ""
    if G.UNRESOLVED in targets and named:
        return None
    for d in C._logical_dirs(tool, tool_input, cwd):
        targets += G.write_targets({**event, "cwd": d}, tool, tool_input)[1]
    targets = C._cd_then(event, tool, tool_input, [p for p in targets if p != G.UNRESOLVED])
    if tool == "Bash":
        cmds = G.bash_analysis(cmd, cwd)[1]
        targets += (C._tree_dests(cmds, cwd, targets) + C._unpack_dests(cmds, cwd, targets)
                    + C._mirror_dests(cmds, cwd, targets) + C._git_targets(cmds, cwd) + C._clone_dests(cmds, cwd))
        if C.MKDIR_ONLY.match(cmd):   # mkdir .codex/skills ничего не настраивает
            targets = [p for p in targets if os.path.basename(p).lower() != ".codex"]
    else:   # путь по тексту: .codex проекта может быть ссылкой
        targets.append(os.path.normpath(os.path.join(cwd, tool_input.get("file_path") or "")))
    home, folders = os.path.realpath(G.HOME), {G._key(os.path.dirname(p)) for p in C.codex_files()}
    return [p for p in dict.fromkeys(targets) if G._inside(p, prot) or _codex_config(p, folders)
            or (any(G._inside(x, [p]) for x in prot) and not G._inside(home, [p]))]


def own_guard(event, tool, tool_input):
    """Цели записи среди guarded() и настроек Codex."""
    cmd = tool_input.get("command") or ""
    # ~/.codex, папка guard и вторая папка Codex; $CODEX_HOME роли codex-dev сюда не входит (codex_files)
    named = WORDS.search(cmd) or (len(C.codex_files()) > 2 and "CODEX_HOME" in cmd)
    bad = hits(event, tool, tool_input, guarded(), named)
    if bad is None:
        return ["цель записи не разобрать, а в команде названы настройки Codex или файлы guard"]
    return bad


def problem(event, tool, tool_input):
    """Причина отказа или None."""
    if tool == "Bash":
        cmd, cwd = tool_input.get("command") or "", os.path.realpath(event.get("cwd") or os.getcwd())
        if shell_patch(cmd, cwd):
            return PATCH_REASON
        why = codex_cli.problem(cmd, cwd)
        if why:
            return why
    bad = own_guard(event, tool, tool_input)
    if bad:
        return (f"Правило protect-config: hooks.json и config.toml Codex, настройки Claude Code и файлы guard "
                f"({C._tilde(bad[0])}) агент не меняет — на них держится проверка этой сессии. Нужна правка — попросите владельца; хуки он ставит и "
                "снимает сам: pantheon connect codex.")
    return codex_deny.problem(event, tool, tool_input)
