"""Правило spend для Bash (metis-1566, решение владельца 09.11 [metis-1049-upstash-vast]): команда `vastai` или
`upstash` (metis-1701), которая тратит деньги или удаляет, — вопрос владельцу («ask» хука, как tg-taint; в окне роли
его везёт Зевсу `pantheon perm ask`); чтение и работа с уже оплаченным — без вопроса.

Без вопроса — только подкоманды из FREE и UPSTASH_FREE, справка и `upstash … --dry-run`; остальное, и
незнакомое, спрашивает. Список сверен с vast.py (vast-ai/vast-cli, 27.12.2026) и пакетом npm upstash 1.9.1 (28.12.2026; он же @upstash/cli). Команду узнаём по имени:
vastai, vast.py, `python -m vastai`, uvx vastai, upstash, `npx upstash`, `npx @upstash/cli`. Сам разбор
Bash — guard_rules.bash_analysis; строка с этим именем, которую он не понял, спрашивает целиком. Та же ступень для MCP
Upstash и Vast — mcp_gate.py. Намеренный обход и свой код к API — не сюда: остатки в README.

Неузнанный запускатель (metis-1582): bash_analysis знает env, nohup, uv run, xargs…, а conda run, tmux, screen, ssh — нет.
Поэтому vastai ищем и среди слов любой другой команды, а слово с пробелами (`tmux new -d 'vastai …'`) разбираем как
строку. Не ищем у команд из QUIET: они слова не запускают, — и под обёрткой из PREFIX тоже (heard). Имя команды не вычислено (`$(which vastai) …`) или команды
оболочке не видны (`… | bash`, `bash -c "$(…)"`), а строка называет vastai, — вопрос. Правило зовёт
guard_rules.check_spend; выключить — GUARD_OFF=spend.
"""
import json
import os
import re
import shlex
from collections import Counter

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
# upstash: группа → подкоманды без вопроса; ANY — любая. `redis exec` судится по команде Redis
UPSTASH_FREE = {
    "help": ANY, "setup": ANY, "login": ANY, "logout": ANY, "telemetry": ANY, "start-redis": ANY,   # база на 72 ч, даром
    "redis": {"list", "get", "stats", "rename", "backup list", "backup create"}, "team": {"list", "members"},
    "vector": {"list", "get", "stats", "index-stats", "rename"}, "search": {"list", "get", "stats", "index-stats", "rename"},
    "qstash": {"list", "get", "stats", "ipv4"}, "blob": {"list", "ls", "get", "cp", "presign", "credentials"},
}
UPSTASH_VALUE = ("--email", "--api-key", "--env-path", "--db-url", "--db-token", "--json")
UPSTASH_INFO = {"-h", "--help", "-V", "--version", "--dry-run"}   # справка и показ без исполнения
NAMES = re.compile(r"(?:vastai|vastai\.py|vast\.py)(?:(?:@|==).*)?", re.I)
UPSTASH = re.compile(r"(?:.*/)?(?:upstash|@upstash/cli)(?:@[^/]*)?", re.I | re.S)
PYTHON = re.compile(r"python[0-9.]*t?|pypy[0-9.]*", re.I)
# upstash.com, upstash/skills и @upstash/redis — адрес, репозиторий и библиотека, а не программа
MENTION = re.compile(r"(?<![\w.-])(?:vastai|vast\.py)(?![\w-])|(?<![\w.@-])upstash(?![\w/-]|\.\w)|@upstash/cli(?![\w-])", re.I)
NO_ASK_MODES = ("bypassPermissions", "dontAsk")
RM = re.compile(r"(?:^|[\s;&|/])rm(?=\s|$)")
# имя команды стоит в подстановке или после переменной в пути: $(which vastai), `which vastai`, "$VENV/bin/vastai"
HIDDEN = re.compile(r"(?:(?:\$\(|`)[^`()]*\s|[$)`][^\s;|&]*/)(vastai|vast\.py|upstash|@upstash/cli)(?![\w-])", re.I)
SHELLS = {"bash", "sh", "zsh", "dash", "ksh", "mksh", "yash", "fish", "tcsh", "csh"}
# значение этих опций — пакет, окружение или имя сеанса, а не команда: uvx --from vastai vastai show
VALUE_NAMES = {
    "uv": {"--from", "--with"}, "uvx": {"--from", "--with"}, "pipx": {"--spec"},
    "conda": {"-n", "--name"}, "mamba": {"-n", "--name"}, "micromamba": {"-n", "--name"},
    "tmux": {"-s", "-n", "-t"}, "screen": {"-S", "-dmS", "-t"}, "poetry": set(),
    "npx": {"-p", "--package"}, "npm": {"--package"}, "pnpm": {"--package"}, "yarn": {"-p", "--package"}, "bun": set(),
    "bunx": {"-p", "--package"},
}
INSTALL = {"install", "i", "add", "remove", "uninstall"}   # после них у команд из VALUE_NAMES — имена пакетов
# команды, которые свои слова не запускают: поиск, показ, текст, файлы, установка, свой код (остаток README). xargs
# запускает, но его слова разбирает сам bash_analysis: иначе `xargs grep 'vastai destroy'` спрашивал бы зря
QUIET = frozenset("""
echo printf print grep egrep fgrep rg ag ack find gfind bfs fd mdfind git gh pantheon pantheon.py claude codex sessync qmd
sed awk gawk jq yq cat bat head tail less more wc sort uniq cut tr diff cmp file stat ls eza tree du test [ [[ which type
whence where whereis man tldr open code cd pushd mkdir rm rmdir trash touch cp mv ln tee chmod tar zip unzip rsync scp
curl wget pip pip3 brew for case select export declare typeset local readonly read set unset basename dirname realpath
xargs
""".split())
# обёртки перед командой (metis-1594). bash_analysis пробует начать команду с каждого слова после них: `timeout 60 grep
# -r vastai src` даёт и запись «vastai src». Все они есть в guard_rules._WRAPPERS (тест сверяет)
# watch здесь нет: свои слова он склеивает и отдаёт sh -c, поэтому `watch echo x '; vastai …'` — не тихая команда
PREFIX = frozenset("""
sudo doas env command builtin exec nohup time nice timeout gtimeout caffeinate stdbuf unbuffer ionice setsid noglob
nocorrect repeat chronic heavy
""".split())
STEP = re.compile(r"-.*|[\d.]+[smhd]?|\w+=.*", re.S)   # слова обёртки до команды: опция, число или срок, A=1
NO_VALUE = re.compile(r"-\d+|--[\w-]+=.*|-[ioe](?:L|\d+)")   # после другой опции слово может быть её значением: sudo -u git
# «опция, нулевой байт, следующее слово» — как в guard_rules: bash -eo pipefail, но не zsh -opipefail -s (metis-1592)
SHELL_VALUE = re.compile(r"(?:[-+][oO]|--rcfile|--init-file)\0(?![-+])|[-+][A-Za-z]*[oO][A-Za-z]*\0\w+\Z")
CODE = re.compile(r"(?:python|pypy)[0-9.]*t?|node|deno|ruby|perl|php|osascript", re.I)
DEPTH = 4   # строка внутри слова внутри слова…: глубже — «не разобрана»


def program(word):
    """Программа, которую называет слово: vastai, upstash или ""."""
    word = (word or "").rstrip("/")
    return "vastai" if NAMES.fullmatch(os.path.basename(word)) else "upstash" if UPSTASH.fullmatch(word) else ""


def _named(word):
    return bool(program(word))


def words(name, texts):
    """(программа, слова после неё) или None — это не vastai и не upstash. name и texts — запись bash_analysis (слово
    None не вычислено)."""
    if _named(name):
        return program(name), list(texts)
    if not PYTHON.fullmatch(os.path.basename((name or "").rstrip("/"))):
        return None
    k = next((i for i, x in enumerate(texts) if x == "-m" or not (x or "").startswith("-")), len(texts))
    if k < len(texts) and texts[k] == "-m":
        k += 1
    return ("vastai", list(texts[k + 1:])) if k < len(texts) and program(texts[k]) == "vastai" else None


def costly(args):
    """Подкоманда vastai словами, если она требует согласия; None — идёт без вопроса."""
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


def upstash_costly(args):
    """То же для upstash: опции стоят где угодно, судим по словам «группа подкоманда»."""
    flags = args[:args.index("--")] if "--" in args else args
    if UPSTASH_INFO & set(flags):
        return None
    pos, raw, skip = [], None, False
    for before, x in zip([None, *args], args, strict=False):
        if skip:
            skip, raw = False, x if before == "--json" else raw
        elif (x or "").startswith("--json="):
            raw = x[len("--json="):]
        elif (x or "").startswith("-"):
            skip = x in UPSTASH_VALUE
        else:
            pos.append(x)
    if not pos:
        return None   # голое upstash — справка или setup
    if pos[:2] == ["redis", "exec"]:
        word = redis_word(pos[2:], raw)
        return word and f"redis exec {word}"
    deep = pos[:2] == ["redis", "backup"]
    sub = " ".join(x or "(не вычислено)" for x in pos[1:3 if deep else 2])
    if pos[0] in UPSTASH_FREE and (not sub or UPSTASH_FREE[pos[0]] is ANY or sub in UPSTASH_FREE[pos[0]]):
        return None
    return f"{pos[0] or '(не вычислено)'} {sub}".strip()


def redis_word(tokens, raw):
    """Команда Redis из `redis exec`, если она требует согласия (список — REDIS_OK, как у MCP); None — чтение и запись."""
    from mcp_gate import REDIS_OK
    if not tokens and raw:
        try:
            tokens = json.loads(raw)
        except ValueError:
            tokens = []
    word = tokens[0] if isinstance(tokens, list) and tokens else None
    word = word if isinstance(word, str) else "(не разобрано)"
    return None if word.upper() in REDIS_OK else word


def charge(call):
    """«Программа подкоманда» для вопроса или None. call — (программа, слова после неё)."""
    what = (upstash_costly if call[0] == "upstash" else costly)(call[1])
    return what and f"{call[0]} {what}"


def calls(name, texts, line):
    """Вызовы vastai и upstash в одной команде — (программа, слова после имени): она сама или слова под неузнанным запускателем."""
    own = words(name, texts)
    if own is not None:
        return [own]
    if name in QUIET or CODE.fullmatch(name):
        return []
    out = [a for a in (words(x, texts[i + 1:]) for i, x in enumerate(texts)) if a is not None]
    if name == "?" and not out and HIDDEN.search(line):
        # имя команды не вычислено, а строка прячет vastai или upstash в подстановке
        out = [(who, list(texts)) for who in sorted({program(x) for x in HIDDEN.findall(line)}) or ["vastai"]]
    return out


def _base(word):
    return os.path.basename((word or "?").rstrip("/"))


def muted(name, texts):
    """Номер слова, с которого под обёрткой name начинается тихая команда или свой код; None — не обёртка, другая
    команда или неясно, где она начинается."""
    if name not in PREFIX:
        return None
    for i, x in enumerate(texts):
        if x is None or not (STEP.fullmatch(x) or _base(x) in PREFIX):
            quiet = x is not None and _base(x) != "xargs" and (_base(x) in QUIET or CODE.fullmatch(_base(x)))
            before = texts[i - 1] if i else ""
            return i if quiet and (not before.startswith("-") or NO_VALUE.fullmatch(before)) else None
    return None


def heard(cmds, parse):
    """Номера записей cmds без тех, которые bash_analysis сделал из слов тихой команды под обёрткой.
    Записи снимаем по счёту: та же команда, написанная в строке отдельно (`timeout 5 echo vastai …; vastai …`),
    остаётся."""
    tails, inner, out = Counter(), Counter(), []
    for n, (name, texts) in enumerate(cmds):
        key = (_base(name), tuple(texts))
        if inner[key]:   # из слова-строки: её разбор уже посчитан целиком
            inner[key] -= 1
            continue
        i = muted(name, texts)
        if tails[key]:
            tails[key] -= 1
            i = -1 if name in PREFIX else None
        elif i is None:
            out.append(n)
        if i is None:
            continue
        for k in [k for k, x in enumerate(texts) if not (x or "").startswith("-")][:24]:   # 24 — как в guard_rules
            if k > i or (k < i and _base(texts[k]) not in PREFIX):
                tails[(_base(texts[k]), tuple(texts[k + 1:]))] += 1
            if k > i and re.search(r"\s", texts[k] or ""):
                inner.update((_base(m), tuple(t)) for m, t in parse(texts[k])[1])
    return out


def unseen(name, texts):
    """Оболочка или eval, чьих команд не видно: они идут из конвейера или из подстановки."""
    if name == "eval":
        return None in texts
    if name not in SHELLS:
        return False
    if any(re.fullmatch(r"-[a-z]*c[a-z]*", x or "") for x in texts):
        return None in texts
    own = [x or "?" for i, x in enumerate(texts) if not (i and SHELL_VALUE.match(f"{texts[i - 1] or ''}\0{x or ''}"))]
    return "-s" in own or all(x[0] in "-+" for x in own)


def package_at(name, texts, i):
    """Слово i команды name — имя пакета, окружения или сеанса (VALUE_NAMES, INSTALL), а не команда vastai."""
    return name in VALUE_NAMES and _named(texts[i]) and (
        texts[i - 1] in VALUE_NAMES[name] or bool(INSTALL & set(texts[:i])))


def own_entries(cmds, k, parse):
    """Сколько записей с k-й дала одна команда: у известных обёрток (uv, env) bash_analysis отдаёт и каждый хвост её
    слов отдельной командой. Команду разбираем ещё раз одну и берём записи, пока они совпадают и остаются её хвостом."""
    name, texts = cmds[k]
    whole = [name, *texts]
    alone = parse(" ".join('"$NO_SUCH_WORD"' if x is None else shlex.quote(x) for x in whole))[1]
    n = 1
    while (n < len(alone) and k + n < len(cmds) and alone[n] == cmds[k + n]
           and [alone[n][0], *alone[n][1]] == whole[len(whole) - len(alone[n][1]) - 1:]):
        n += 1
    return n


def package_tails(cmds, parse):
    """По записи — сколько слов стоит после имени пакета: «vastai» с таким хвостом — пакет, а не вызов. Только внутри
    своей команды запускателя: такой же вызов рядом в строке — настоящий (metis-1598)."""
    out = [set() for _ in cmds]
    if not any(package_at(n, t, i) for n, t in cmds for i in range(1, len(t))):
        return out
    k = 0
    while k < len(cmds):
        n = own_entries(cmds, k, parse)
        tails = {len(t) - i - 1 for name, t in cmds[k:k + n] for i in range(1, len(t)) if package_at(name, t, i)}
        out[k:k + n] = [tails] * n
        k += n
    return out


def search(line, parse, depth=0):
    """Что назвать владельцу в строке line; [] — спрашивать не о чем. parse — (цели записи, команды) bash_analysis;
    цель с нулевым байтом — UNRESOLVED: часть строки не разобрана."""
    targets, cmds = parse(line)
    who = (MENTION.search(line) or ["vastai"])[0]
    blind = any(x.startswith("\0") for x in targets)
    if depth >= DEPTH or (blind and not cmds):
        return [f"{who} — строка не разобрана, напиши её проще"]
    out = []
    tails = package_tails(cmds, parse)   # по полному списку: heard часть записей снимает
    for k in heard(cmds, parse):
        name, texts = cmds[k]
        if blind and unseen(name, texts):
            out.append(f"{who} — команды оболочке не видны (конвейер или подстановка)")
        out += [w for w in (charge(c) for c in calls(name, texts, line) if len(c[1]) not in tails[k]) if w]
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
            f"Правило spend: {'; '.join(found)} — команда тратит деньги, удаляет или guard её не знает "
            f"(metis-1566). {tail}")
