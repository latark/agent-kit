"""Правило spend для Bash (metis-1566, решение владельца 09.11 [metis-1049-upstash-vast]): команда `vastai`, которая
тратит деньги или удаляет, — вопрос владельцу («ask» хука, как tg-taint; в окне роли его везёт Зевсу
`pantheon perm ask`); чтение и работа с уже оплаченным — без вопроса.

Без вопроса — только подкоманды из FREE и справка; остальное, и незнакомое, спрашивает. Список сверен с vast.py
(vast-ai/vast-cli, 27.12.2026). Команду узнаём по имени: vastai, vast.py, `python -m vastai`, uvx vastai. Сам разбор
Bash — guard_rules.bash_analysis; строка с vastai, которую он не понял, спрашивает целиком. Та же ступень для MCP
Upstash и Vast — mcp_gate.py. Обход намеренно (переменная вместо имени, ssh, свой код к API) — не сюда: README, модель
угроз. Правило зовёт guard_rules.check_spend; выключить — GUARD_OFF=spend.
"""
import os
import re

ANY = None
# глагол → объекты, которые идут без вопроса; ANY — любой объект (или команда из одного слова)
FREE = {
    "show": ANY, "search": ANY, "get": ANY, "logs": ANY, "reports": ANY, "ssh-url": ANY, "scp-url": ANY, "help": ANY,
    "copy": ANY, "execute": ANY, "vm": {"copy"}, "cloud": {"copy"}, "cancel": {"copy", "sync"}, "take": {"snapshot"},
    "start": {"instance", "instances"}, "stop": {"instance", "instances"}, "reboot": {"instance"},
    "label": {"instance"}, "attach": {"ssh"}, "detach": {"ssh"},
    "create": {"ssh-key", "env-var", "template"}, "update": {"ssh-key", "env-var", "template"},
}
VALUE_OPTS = ("--url", "--retry", "--api-key")   # общие опции vastai со значением отдельным словом
NAMES = re.compile(r"(?:vastai|vastai\.py|vast\.py)(?:(?:@|==).*)?", re.I)
PYTHON = re.compile(r"python[0-9.]*t?|pypy[0-9.]*", re.I)
MENTION = re.compile(r"(?<![\w.-])(?:vastai|vast\.py)(?![\w-])", re.I)
NO_ASK_MODES = ("bypassPermissions", "dontAsk")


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
    if verb in FREE and (FREE[verb] is ANY or obj in FREE[verb]):
        return None
    return " ".join(x or "(не вычислено)" for x in pair)


def decide(cmd, cmds, mode):
    """(решение, причина) или None. cmds — команды bash_analysis; пусто — строку он не разобрал."""
    if not MENTION.search(cmd):
        return None
    found = [w for w in (costly(a) for a in (words(n, t) for n, t in cmds) if a is not None) if w]
    if not cmds:
        found = ["— строка не разобрана, напиши её проще"]
    if not found:
        return None
    closed = mode in NO_ASK_MODES
    tail = (f"В режиме {mode} вопрос не показать, поэтому отказ: нужен режим с вопросами или «да» владельца через Зевса."
            if closed else "Разрешите, если согласны на эту трату или удаление.")
    return ("deny" if closed else "ask",
            f"Правило spend: vastai {'; vastai '.join(found)} — команда тратит деньги, удаляет или guard её не знает "
            f"(metis-1566). {tail}")
