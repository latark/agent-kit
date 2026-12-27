"""Правило spend для Bash (metis-1566, решение владельца 09.11 [metis-1049-upstash-vast]): команда `vastai`, которая
тратит деньги или удаляет, — вопрос владельцу («ask» хука, как tg-taint; в окне роли его везёт Зевсу
`pantheon perm ask`); чтение и работа с уже оплаченным — без вопроса.

Без вопроса — только подкоманды из FREE и справка; остальное, и незнакомое, спрашивает. Список сверен с vast.py
(vast-ai/vast-cli, 27.12.2026). Команду узнаём по имени: vastai, vast.py, `python -m vastai`, uvx vastai. Сам разбор
Bash — guard_rules.bash_analysis; строка с vastai, которую он не понял, спрашивает целиком. Та же ступень для MCP
Upstash и Vast — mcp_gate.py. Намеренный обход, свой код к API и программа upstash — не сюда: остатки в README.

Неузнанный запускатель (metis-1582): bash_analysis знает env, nohup, uv run, xargs…, а conda run, tmux, screen, ssh — нет.
Поэтому vastai ищем и среди слов любой другой команды, а слово с пробелами (`tmux new -d 'vastai …'`) разбираем как
строку. Не ищем у команд из QUIET: они слова не запускают. Имя команды не вычислено (`$(which vastai) …`) или команды
оболочке не видны (`… | bash`, `bash -c "$(…)"`), а строка называет vastai, — вопрос. Правило зовёт
guard_rules.check_spend; выключить — GUARD_OFF=spend.
"""
import os
import re

ANY = None
# глагол → объекты, которые идут без вопроса; ANY — любой объект (или команда из одного слова)
FREE = {
    "show": ANY, "search": ANY, "get": ANY, "logs": ANY, "reports": ANY, "ssh-url": ANY, "scp-url": ANY, "help": ANY,
    "copy": ANY, "execute": ANY,   # execute с rm — вопрос: costly
    "vm": {"copy"}, "cloud": {"copy"}, "cancel": {"copy", "sync"}, "take": {"snapshot"},
    "start": {"instance", "instances"}, "stop": {"instance", "instances"}, "reboot": {"instance"},
    "label": {"instance"}, "attach": {"ssh"}, "detach": {"ssh"},
    "create": {"ssh-key", "env-var", "template"}, "update": {"ssh-key", "env-var", "template"},
}
VALUE_OPTS = ("--url", "--retry", "--api-key")   # общие опции vastai со значением отдельным словом
NAMES = re.compile(r"(?:vastai|vastai\.py|vast\.py)(?:(?:@|==).*)?", re.I)
PYTHON = re.compile(r"python[0-9.]*t?|pypy[0-9.]*", re.I)
MENTION = re.compile(r"(?<![\w.-])(?:vastai|vast\.py)(?![\w-])", re.I)
NO_ASK_MODES = ("bypassPermissions", "dontAsk")
RM = re.compile(r"(?:^|[\s;&|/])rm(?=\s|$)")
# имя команды стоит в подстановке или после переменной в пути: $(which vastai), `which vastai`, "$VENV/bin/vastai"
HIDDEN = re.compile(r"(?:(?:\$\(|`)[^`()]*\s|[$)`][^\s;|&]*/)(?:vastai|vast\.py)(?![\w-])", re.I)
SHELLS = {"bash", "sh", "zsh", "dash", "ksh", "mksh", "yash", "fish", "tcsh", "csh"}
# значение этих опций — пакет, окружение или имя сеанса, а не команда: uvx --from vastai vastai show
VALUE_NAMES = {
    "uv": {"--from", "--with"}, "uvx": {"--from", "--with"}, "pipx": {"--spec"},
    "conda": {"-n", "--name"}, "mamba": {"-n", "--name"}, "micromamba": {"-n", "--name"},
    "tmux": {"-s", "-n", "-t"}, "screen": {"-S", "-dmS", "-t"}, "poetry": set(),
}
INSTALL = {"install", "add", "remove", "uninstall"}   # после них у команд из VALUE_NAMES — имена пакетов
# команды, которые свои слова не запускают: поиск, показ, текст, файлы, установка, свой код (остаток README). xargs
# запускает, но его слова разбирает сам bash_analysis: иначе `xargs grep 'vastai destroy'` спрашивал бы зря
QUIET = frozenset("""
echo printf print grep egrep fgrep rg ag ack find gfind bfs fd mdfind git gh pantheon pantheon.py claude codex sessync qmd
sed awk gawk jq yq cat bat head tail less more wc sort uniq cut tr diff cmp file stat ls eza tree du test [ [[ which type
whence where whereis man tldr open code cd pushd mkdir rm rmdir trash touch cp mv ln tee chmod tar zip unzip rsync scp
curl wget pip pip3 brew for case select export declare typeset local readonly read set unset basename dirname realpath
xargs
""".split())
CODE = re.compile(r"(?:python|pypy)[0-9.]*t?|node|deno|ruby|perl|php|osascript", re.I)
DEPTH = 4   # строка внутри слова внутри слова…: глубже — «не разобрана»


def _named(word):
    return bool(word) and bool(NAMES.fullmatch(os.path.basename(word.rstrip("/"))))


def words(name, texts):
    """Слова после vastai или None — это не vastai. name и texts — запись bash_analysis (слово None не вычислено)."""
    if _named(name):
        return list(texts)
    if not PYTHON.fullmatch(os.path.basename((name or "").rstrip("/"))):
        return None
    k = next((i for i, x in enumerate(texts) if x == "-m" or not (x or "").startswith("-")), len(texts))
    if k < len(texts) and texts[k] == "-m":
        k += 1
    return list(texts[k + 1:]) if k < len(texts) and _named(texts[k]) else None


def costly(args):
    """Подкоманда словами, если она требует согласия; None — идёт без вопроса."""
    if "--args" in args:   # всё после --args — команда контейнера: её -h не справка vastai
        args = args[:args.index("--args")]
    if "-h" in args or "--help" in args:
        return None
    i = 0
    while i < len(args) and (args[i] or "").startswith("-"):
        if args[i] == "--version":
            return None
        i += 2 if args[i] in VALUE_OPTS else 1
    if i >= len(args):
        return None   # голое vastai печатает справку
    pair = args[i:i + 2]
    verb, obj = pair[0], pair[1] if len(pair) > 1 else ""
    if verb == "execute" and (None in args[i + 2:] or any(RM.search(x or "") for x in args[i + 1:])):
        return "execute (rm или не вычислено)"
    if verb in FREE and (FREE[verb] is ANY or obj in FREE[verb]):
        return None
    return " ".join(x or "(не вычислено)" for x in pair)


def calls(name, texts, line):
    """Вызовы vastai в одной команде — списки слов после имени: она сама или слова под неузнанным запускателем."""
    own = words(name, texts)
    if own is not None:
        return [own]
    if name in QUIET or CODE.fullmatch(name):
        return []
    out = [a for a in (words(x, texts[i + 1:]) for i, x in enumerate(texts)) if a is not None]
    if name == "?" and not out and HIDDEN.search(line):
        out = [list(texts)]   # имя команды не вычислено, а строка прячет vastai в подстановке
    return out


def unseen(name, texts):
    """Оболочка или eval, чьих команд не видно: они идут из конвейера или из подстановки."""
    if name == "eval":
        return None in texts
    if name not in SHELLS:
        return False
    if any(re.fullmatch(r"-[a-z]*c[a-z]*", x or "") for x in texts):
        return None in texts
    return "-s" in texts or all((x or "?").startswith("-") for x in texts)


def search(line, parse, depth=0):
    """Что назвать владельцу в строке line; [] — спрашивать не о чем. parse — (цели записи, команды) bash_analysis;
    цель с нулевым байтом — UNRESOLVED: часть строки не разобрана."""
    targets, cmds = parse(line)
    blind = any(x.startswith("\0") for x in targets)
    if depth >= DEPTH or (blind and not cmds):
        return ["— строка не разобрана, напиши её проще"]
    values = {tuple(t[i + 1:]) for n, t in cmds for i in range(1, len(t))
              if _named(t[i]) and n in VALUE_NAMES and (t[i - 1] in VALUE_NAMES[n] or INSTALL & set(t[:i]))}
    out = []
    for name, texts in cmds:
        if blind and unseen(name, texts):
            out.append("— команды оболочке не видны (конвейер или подстановка)")
        out += [w for w in (costly(a) for a in calls(name, texts, line) if tuple(a) not in values) if w]
        if name in QUIET or CODE.fullmatch(name) or _named(name):
            continue
        for x in texts:
            if x and re.search(r"\s", x) and MENTION.search(x):
                out += search(x, parse, depth + 1)
    return list(dict.fromkeys(out))


def decide(cmd, parse, mode):
    """(решение, причина) или None. parse(строка) → (цели записи, команды) bash_analysis."""
    found = search(cmd, parse) if MENTION.search(cmd) else []
    if not found:
        return None
    closed = mode in NO_ASK_MODES
    tail = (f"В режиме {mode} вопрос не показать, поэтому отказ: нужен режим с вопросами или «да» владельца через Зевса."
            if closed else "Разрешите, если согласны на эту трату или удаление.")
    return ("deny" if closed else "ask",
            f"Правило spend: vastai {'; vastai '.join(found)} — команда тратит деньги, удаляет или guard её не знает "
            f"(metis-1566). {tail}")
