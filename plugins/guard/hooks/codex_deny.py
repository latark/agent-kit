"""Запреты владельца из ~/.claude/settings.json (permissions.deny) — и для сессий Codex (metis-1710) и Kimi Code. Claude
Code держит их сам, те о них не знают. Список читается при каждом вызове, своей копии нет. Зовут codex_rules.problem и
kimi_rules.problem.

Шаблоны — как в Claude Code (code.claude.com/docs/en/permissions):
  Bash(…)  — `*` — любой текст; без `*` — точное совпадение; ` *` и `:*` в конце — и команда без аргументов. Судится
             каждая команда разбора guard: части &&, |, $(…), sh -c, без обёрток и присваиваний. Строже Claude: имя
             сверяется без папки (/bin/rm — это rm), у git общие флаги (-C, -c) не в счёт.
  Read(…), Edit(…) — как .gitignore: //путь — от корня, ~/ — от домашней, / — от ~/.claude, остальное — в рабочей папке на
             любой глубине. Read закрывает и правку. Путь судится и по тексту, и настоящий. Кроме патчей — цели записи,
             `< файл` и операнды READERS.
Нет файла — правил нет. Файл не читается или не того вида — отказ. Правило непонятного вида или другого инструмента —
пропуск и строка в guard-failures.log, одна на правило. Обход папки (`grep -r x .`, `cp -r`) не раскрывается, как и в Claude. Текст правил и настроек никуда не выводится.
"""
import fnmatch
import glob
import hashlib
import itertools
import json
import os
import re

import protect_config as C

REASON = ("запрет владельца: {} закрыто в его настройках Claude Code (permissions.deny), в {} он действует так же. Не ищите "
          "обход — попросите владельца.")
BROKEN = ("настройки Claude Code (~/.claude/settings.json) не читаются, запреты владельца не проверить — действие "
          "остановлено. Попросите владельца поправить файл.")
RULE = re.compile(r"(Bash|Read|Edit)(?:\((.+)\))?", re.S)
READERS = {"cat", "head", "tail", "less", "more", "bat", "nl", "tac", "sed", "gsed", "awk", "gawk", "grep", "egrep", "fgrep", "ggrep",
           "rg", "ag", "ack", "cut", "sort", "uniq", "wc", "diff", "cmp", "strings", "xxd", "od", "hexdump", "base64", "jq", "yq",
           "tee", "cp", "mv", "ln", "dd", "rsync", "scp", "source", ".", "open", "vim", "vi", "nano"}
SCRIPT_FIRST = {"sed", "gsed", "awk", "gawk", "jq", "yq"}   # первое слово — программа, а не файл
# флаг, при котором первое слово — уже файл: программа дана самим флагом, в том числе слитно (-es/a/b/, --file=x)
_SED, _AWK = re.compile(r"-[a-zA-Z]*[ef]|--(?:expression|file)"), re.compile(r"-[ef]|--(?:file|source|exec)")
_JQ = re.compile(r"-[a-zA-Z]*f|--from-file")   # -e у jq — код выхода, а не программа
SCRIPT_GIVEN = {"sed": _SED, "gsed": _SED, "awk": _AWK, "gawk": _AWK, "jq": _JQ, "yq": _JQ}
# sed, grep, rg: следующее слово — программа или образец. Перед e — только флаги без значения: в -ename образец уже дан
TEXT_NEXT = re.compile(r"-[nEsuzabcFGHhIiLloPqRrUVvwxZN]*e|--expression|--regexp")
EXCLUDES = {"--exclude", "--exclude-dir"}   # файл назван, чтобы его не читать; --include и -g, наоборот, его выбирают
MAX_GLOB = 500


class Broken(Exception):
    """Настройки не прочитать."""


def rules():
    """→ [(инструмент, шаблон)] из permissions.deny."""
    try:
        with open(os.path.join(C.G.HOME, ".claude", "settings.json"), encoding="utf-8") as fh:
            data = json.load(fh)
        deny = data.get("permissions", {}).get("deny", [])
    except FileNotFoundError:
        return []
    except (OSError, ValueError, AttributeError, RecursionError) as e:
        raise Broken from e
    if not isinstance(deny, list):
        raise Broken
    out = []
    for rule in deny:
        m = RULE.fullmatch(rule.strip()) if isinstance(rule, str) else None
        if m:
            out.append((m[1], m[2] or ("*" if m[1] == "Bash" else "//**")))
        else:
            _skipped(rule)
    return out


def _skipped(rule):
    """Строка в журнал сбоев — одна на правило: хук идёт на каждый вызов. Вместо текста правила — его хеш."""
    where = "codex_deny:rule-" + hashlib.sha256(repr(rule).encode("utf-8", "replace")).hexdigest()[:8]
    try:
        with open(C.G.FAIL_LOG, encoding="utf-8", errors="replace") as fh:
            if any(where in line for line in fh):
                return
    except OSError:
        pass
    C.G.log_failure(where, ValueError())


# --- Bash(…) --------------------------------------------------------------------------------------------------------------

def _bash_regex(spec):
    """Шаблон команды → выражение; первое слово — без папки и без учёта регистра, как имя в разборе guard."""
    spec = " ".join(spec.split())
    if spec.endswith(":*"):
        spec = spec[:-2] + " *"
    first, sep, rest = spec.partition(" ")
    spec = os.path.basename(first).lower() + sep + rest
    tail = ""
    if spec.endswith(" *") and spec.count("*") == 1:
        spec, tail = spec[:-2], r"(?: .*)?"
    return ".*".join(re.escape(x) for x in spec.split("*")) + tail


def _lines(cmds):
    """Команды разбора одной строкой каждая; невычисленное слово — «?»."""
    for name, args in cmds:
        words = [name or "?", *("?" if a is None else a for a in args)]
        yield " ".join(" ".join(words).split())
        if name == "git":
            i = 1
            while i < len(words) and words[i].startswith("-"):   # git -C папка push
                i += 2 if words[i] in ("-C", "-c", "--git-dir", "--work-tree", "--namespace") else 1
            yield " ".join(["git", *words[i:]])


def bash_denied(specs, cmd, cwd):
    targets, cmds = C.G.bash_analysis(cmd, cwd)
    if not cmds and C.G.UNRESOLVED in targets:   # не разобрать — шаблон ищется в тексте команды
        text = " ".join(cmd.split())
        return any(re.search(r"(?<![\w-])" + _bash_regex(s), text, re.S) for s in specs)
    lines = list(_lines(cmds))
    return any(re.fullmatch(_bash_regex(s), line, re.S) for s in specs for line in lines)


# --- Read(…), Edit(…) -----------------------------------------------------------------------------------------------------

def _glob_regex(pattern):
    out, i = "", 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out, i = out + "(?:.*/)?", i + 3
        elif pattern[i:] == "/**":
            break   # папка целиком: хвост «и всё под ней» добавит _path_hit
        elif pattern.startswith("**", i):
            out, i = out + ".*", i + 2
        else:
            m = re.compile(r"\[(!?)([^]/]+)\]").match(pattern, i)
            if m:
                out += "[" + ("^" if m[1] else "") + m[2].replace("\\", "\\\\").replace("[", "\\[") + "]"
                i = m.end()
                continue
            out += {"*": "[^/]*", "?": "[^/]"}.get(pattern[i]) or re.escape(pattern[i])
            i += 1
    return out


def _path_hit(spec, path, cwd):
    """Путь подходит под шаблон или лежит в подошедшей папке."""
    home, deep = os.path.realpath(C.G.HOME), ""
    if spec.startswith("//"):
        root, spec = "/", spec[2:]
    elif spec.startswith("~/"):
        root, spec = home, spec[2:]
    elif spec.startswith("/"):
        root, spec = os.path.join(home, ".claude"), spec[1:]
    else:   # вне рабочей папки — по всему пути: ../соседний/.env тоже закрыт
        root, spec, deep = (cwd if C.G._inside(path, [cwd]) else "/"), spec.removeprefix("./"), "(?:.*/)?"
    roots = {root, os.path.realpath(root)}
    # диск macOS не различает регистр: .ENV — тот же файл
    want = re.compile(deep + _glob_regex(C.G._key(spec.rstrip("/"))) + "(?:/.*)?", re.S)
    return any(want.fullmatch(C.G._rel(path, r)) for r in roots if C.G._inside(path, [r]))


def path_denied(specs, paths, cwd):
    """Хоть один путь закрыт. `!шаблон` вынимает из закрытого правилами выше него."""
    for path in paths:
        hit = False
        for spec in specs:
            if spec.startswith("!"):
                hit = hit and not _path_hit(spec[1:], path, cwd)
            else:
                hit = hit or _path_hit(spec, path, cwd)
        if hit:
            return True
    return False


def _operands(name, args):
    """Слова команды чтения, которые могут быть файлами: без шаблона поиска и программы sed, awk, jq."""
    skip = {C.G._search_pattern_at(name, args)}
    script = name in SCRIPT_FIRST and not any(a and SCRIPT_GIVEN[name].match(a) for a in args)
    text_next = name in ("sed", "gsed") or name in C.G.SEARCHERS
    excludes = EXCLUDES if name in C.G.SEARCHERS or name == "rsync" else ()
    out = []
    for i, a in enumerate(args):
        if not a or i in skip or (i and text_next and TEXT_NEXT.fullmatch(args[i - 1] or "")):
            continue
        if a.partition("=")[0] in excludes or (i and args[i - 1] in excludes):
            continue
        if name in C.G.SEARCHERS and (a.startswith("!") or (a.startswith("-") and a.partition("=")[2].startswith("!"))):
            continue   # rg -g '!**/.env' — тоже исключение
        if a.startswith("-"):
            a = a.partition("=")[2]
        elif script:
            script = False
            continue
        elif name == "dd":
            a = a.partition("=")[2]
        if a:
            out.append(a)
    return out


def _both(word, base):
    """Путь по тексту и настоящий; шаблон оболочки раскрыт."""
    text = C._by_text(word, base)
    found = [text]
    if re.search(r"[*?\[]", word):
        found += itertools.islice(glob.iglob(text), MAX_GLOB)
    return [x for p in found for x in (p, os.path.realpath(p))]


def bash_reads(cmd, cwd):
    """Файлы, которые команда явно читает."""
    G = C.G
    targets, cmds = G.bash_analysis(cmd, cwd)
    if not cmds and G.UNRESOLVED in targets:
        words = [w for w in re.split(r"[\s'\"`;|&()<>]+", cmd) if w]
        words = words if READERS & {os.path.basename(w) for w in words} else []
    else:
        words = [w for name, args in cmds if name in READERS for w in _operands(name, args)]
        words += re.findall(r"<\s*([^\s<>|&;()'\"]+)", cmd)
    bases = dict.fromkeys([cwd, *(d for d in G.bash_cwds(cmd, cwd) if d)])
    out = [p for w in dict.fromkeys(words) if len(w) <= C.PATH_LEN and "\0" not in w for b in bases for p in _both(w, b)]
    return out + [p for p in G.bash_reads(cmd, cwd) if p != G.UNRESOLVED]


def _reason(what):
    return REASON.format(what, "Kimi" if os.environ.get("GUARD_KIMI") == "1" else "Codex")


def _named(pattern, base, specs):
    """Файлы, которые шаблон поиска называет сам (`.env`, `**/.env*`, `secrets/*`, `{.env,a}`); `!шаблон` — исключение.
    Широкий шаблон вроде `*` закрытым не считается: это обход папки (README, «Не проверяется»)."""
    if not pattern or pattern.startswith("!"):
        return []
    out = []
    for word, _ in C.G._braces(pattern, "u" * len(pattern)):
        text, (head, name) = C._by_text(word, base), os.path.split(word)
        out += [text, os.path.realpath(text)]
        if name.startswith("."):   # `**/.env*` — и .env любой глубины: имя из запрета, подошедшее под шаблон
            names = {os.path.basename(s) for s in specs if not s.startswith("!")}
            out += [C._by_text(os.path.join(head, n), base) for n in names if fnmatch.fnmatchcase(C.G._key(n), C.G._key(name))]
    return out


def read_problem(event, path, pattern=None):
    """Чтение или поиск отдельным инструментом (Kimi): только правила Read(…). pattern — какие файлы искать в path."""
    try:
        specs = [s for t, s in rules() if t == "Read"]
    except Broken:
        return BROKEN
    cwd = os.path.realpath(event.get("cwd") or os.getcwd())
    if specs and path_denied(specs, _both(path, cwd) + _named(pattern, C._by_text(path, cwd), specs), cwd):
        return _reason("чтение этого файла")
    return None


def problem(event, tool, tool_input):
    """Причина отказа или None."""
    try:
        found = rules()
    except Broken:
        return BROKEN
    if not found:
        return None
    specs = {k: [s for t, s in found if t == k] for k in ("Bash", "Read", "Edit")}
    cwd = os.path.realpath(event.get("cwd") or os.getcwd())
    cmd = tool_input.get("command") or "" if tool == "Bash" else ""
    if cmd and bash_denied(specs["Bash"], cmd, cwd):
        return _reason("эта команда")
    writes = [p for p in C.G.write_targets(event, tool, tool_input)[1] if p != C.G.UNRESOLVED]
    if tool != "Bash":
        writes.append(os.path.normpath(os.path.join(cwd, tool_input.get("file_path") or "")))   # путь по тексту
    if path_denied(specs["Read"], writes + (bash_reads(cmd, cwd) if cmd else []), cwd) or path_denied(specs["Edit"], writes, cwd):
        return _reason("чтение или правка этого файла")
    return None
