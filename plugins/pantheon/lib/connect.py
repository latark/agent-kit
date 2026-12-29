"""pantheon connect codex [--off|--status] — проверки guard в вольных сессиях Codex (metis-1710).

Пишет три хука (PreToolUse, PostToolUse, UserPromptSubmit) в личный hooks.json Codex: $CODEX_HOME или ~/.codex. Чужие
записи и config.toml не трогает; перед записью кладёт рядом копию hooks.json.pantheon-<время>.bak. --off убирает только
свои записи — их узнают по пути переходника в команде. Хуки зовут plugins/guard/hooks/codex_gate.py из копии маркетплейса
(~/.claude/plugins/marketplaces/agent-kit): её путь обновление плагина не меняет, оттуда же guard берут управляемые
настройки. Файла нет — Codex получает ошибку, и onFailure=block останавливает действие.

Свои записи встают в конец списка и при повторе остаются на месте: доверие Codex привязано к номеру записи в файле.
Доверие подтверждает человек в Codex (/hooks): до этого Codex хуки молча не запускает. Команда доверия не ставит, а
--status сверяет его с config.toml — тем же хешем записи, что считает Codex 0.179 (hook_hash в discovery.rs).

Подключает и отключает только владелец в своём терминале: из окна Claude Code и из Codex — отказ, а --off нужен ещё и
терминал. --status можно всем. Модуль-лист: ядро pantheon не импортирует.
"""
import contextlib
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib

USAGE = "pantheon connect codex [--off|--status]"
GUARD_HOOKS = ".claude/plugins/marketplaces/agent-kit/plugins/guard/hooks"   # от HOME
MARK = "/plugins/guard/hooks/codex_gate.py"
HOOK_TIMEOUT = 15   # с; больше общего срока переходника (TOTAL в codex_gate.py) на запуск оболочки
LABELS = {"PreToolUse": "pre_tool_use", "PostToolUse": "post_tool_use", "UserPromptSubmit": "user_prompt_submit"}
TRUST = ("Осталось подтвердить: откройте Codex, наберите /hooks и разрешите три хука Пантеона "
         "(PreToolUse, PostToolUse, UserPromptSubmit). До этого Codex их не запускает.")
COVERED = """Проверяется до выполнения: команды, правки файлов (apply_patch) и MCP — по правилам guard, как в сессии Claude без роли, и при
полном доступе тоже. Ещё: патч внутри команды; запись в hooks.json и config.toml Codex (личные, профили, проекта) и в файлы
guard; команды codex, которые выключают хуки или правят config.toml; ваши запреты из ~/.claude/settings.json
(permissions.deny: Bash, Read, Edit) — для Read и Edit это патчи, перенаправления и явные команды вроде cat, head, sed, cp.
Где Claude спросил бы вас, Codex получает отказ; сбой проверки — отказ."""
GAPS = """Не проверяется: поиск Codex в интернете (WebSearch) и ввод в уже открытую команду — о них Codex хукам не сообщает; что
делает скрипт или программа внутри (python, make, find -exec, codex app-server); закрытый файл внутри папки при её
обходе (grep -r, cp -r); чтение файлов через MCP; ваш список
permissions.ask и запреты для других инструментов Claude. Хуки может выключить и сам config.toml доверенного проекта, если
[features] hooks = false в нём уже есть: этого --status не видит."""


class Refused(Exception):
    """Дальше нельзя; текст — причина."""


def home():
    return os.environ.get("HOME") or os.path.expanduser("~")


def codex_dir():
    return os.environ.get("CODEX_HOME") or os.path.join(home(), ".codex")


def hooks_file():
    return os.path.join(codex_dir(), "hooks.json")


def ours():
    """Свои записи: событие → группа."""
    command = f'/bin/sh "$HOME/{GUARD_HOOKS}/python.sh" "$HOME/{GUARD_HOOKS}/codex_gate.py"'
    hook = {"type": "command", "command": command, "timeout": HOOK_TIMEOUT}
    return {"PreToolUse": {"matcher": "*", "hooks": [{**hook, "onFailure": "block"}]},
            "PostToolUse": {"matcher": "*", "hooks": [hook]},
            "UserPromptSubmit": {"hooks": [hook]}}


def is_ours(hook):
    return isinstance(hook, dict) and MARK in str(hook.get("command"))


def load(path):
    """Содержимое hooks.json; нет файла — пустое. Не тот вид — Refused: чужой файл не чиним."""
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:
        raise Refused(f"{path} не читается ({type(e).__name__}): поправьте файл, я его не менял") from e
    hooks = data.get("hooks", {}) if isinstance(data, dict) else None
    if not isinstance(hooks, dict) or not all(
            isinstance(groups, list) and all(isinstance(g, dict) and isinstance(g.get("hooks", []), list) for g in groups)
            for groups in hooks.values()):
        raise Refused(f"{path} непривычного вида: поправьте файл, я его не менял")
    return data


def places(hooks, event):
    """Свои записи события: [(номер группы, номер хука)]."""
    return [(i, j) for i, g in enumerate(hooks.get(event, [])) for j, h in enumerate(g.get("hooks", [])) if is_ours(h)]


def without(hooks, keep=()):
    """hooks без своих записей; группы keep — {(событие, номер)} — остаются. Опустевшие группы и события уходят."""
    out = {}
    for event, groups in hooks.items():
        left = []
        for i, g in enumerate(groups):
            rest = [h for h in g.get("hooks", []) if not is_ours(h)]
            if (event, i) in keep or len(rest) == len(g.get("hooks", [])):
                left.append(g)
            elif rest:
                left.append({**g, "hooks": rest})
        if left or not groups:
            out[event] = left
    return out


def with_ours(hooks):
    """hooks со своими записями: прежняя своя группа обновляется на своём месте, новая встаёт в конец."""
    hooks, keep = {e: list(g) for e, g in hooks.items()}, set()
    for event, group in ours().items():
        groups = hooks.setdefault(event, [])
        i = next((i for i, _ in places(hooks, event) if all(map(is_ours, groups[i]["hooks"]))), None)
        if i is None:
            i = len(groups)
            groups.append(group)
        else:
            groups[i] = group
        keep.add((event, i))
    return without(hooks, keep)


def save(path, data):
    """Копия прежнего файла рядом и запись целиком через соседний временный. → путь копии или None."""
    path = os.path.realpath(path)
    mode, backup = 0o600, None
    if os.path.exists(path):
        mode = os.stat(path).st_mode & 0o777
        base = f"{path}.pantheon-{time.strftime('%Y%m%d-%H%M%S')}"
        backup = next(p for p in (f"{base}{n or ''}.bak" for n in range(1000)) if not os.path.lexists(p))
        shutil.copy2(path, backup)
    fd, tmp = tempfile.mkstemp(prefix=".hooks-", dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except OSError:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise
    return backup


def entry_hash(event, group):
    """Хеш записи, который Codex хранит как подтверждённый: событие, matcher и хук с заполненным async."""
    hook = {"async": False, **group["hooks"][0]}
    identity = {"event_name": LABELS[event], "hooks": [hook]}
    if "matcher" in group:
        identity["matcher"] = group["matcher"]
    text = json.dumps(identity, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(text.encode()).hexdigest()


def trusted(path, hooks):
    """Все свои записи подтверждены и не выключены в config.toml Codex."""
    try:
        with open(os.path.join(codex_dir(), "config.toml"), "rb") as fh:
            state = tomllib.load(fh).get("hooks", {}).get("state", {})
    except (OSError, ValueError, AttributeError):
        return False
    for event, group in ours().items():
        for i, j in places(hooks, event):
            rec = state.get(f"{path}:{LABELS[event]}:{i}:{j}", {})
            if rec.get("trusted_hash") != entry_hash(event, group) or rec.get("enabled") is False:
                return False
    return True


def switched_off():
    """Хуки выключены в личном config.toml: [features] hooks = false; codex_hooks — прежнее имя, hooks важнее."""
    try:
        with open(os.path.join(codex_dir(), "config.toml"), "rb") as fh:
            features = tomllib.load(fh).get("features", {})
        return features.get("hooks", features.get("codex_hooks")) is False
    except (OSError, ValueError, AttributeError):
        return False   # нечитаемый файл назовёт trusted()


def codex_version():
    exe = shutil.which("codex")
    if not exe:
        return None
    try:
        r = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=20, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return "не ответил"
    m = re.search(r"\d+\.\d+\S*", r.stdout)
    return m.group() if m else "не разобрана"


def gate_missing():
    return next((p for p in (os.path.join(home(), GUARD_HOOKS, n) for n in ("python.sh", "codex_gate.py", "hooks.json"))
                 if not os.path.isfile(p)), None)


def trouble():
    """→ (подключён ли, что не так или None)."""
    path = hooks_file()
    hooks = load(path).get("hooks", {})
    if not any(places(hooks, e) for e in LABELS):
        return False, None
    if with_ours(hooks) != hooks:
        return True, "подключён не полностью или старой записью. Обновить — pantheon connect codex"
    if gate_missing():
        return True, (f"подключён, но файла проверки нет ({gate_missing()}) — Codex будет отказывать во всём. "
                      "Обновите плагины: pantheon plugins update")
    if switched_off():
        return True, ("записан, но не работает — хуки выключены в config.toml Codex ([features] hooks = false). Уберите "
                      "строку или выполните codex features enable hooks")
    if not trusted(path, hooks):
        return True, "записан, но не работает — хуки не подтверждены или выключены. " + TRUST
    return True, None


def check():
    """Строка для pantheon check: Codex подключён, а проверка в нём не работает. Не подключён — молчит."""
    try:
        _, why = trouble()
    except Refused as e:
        with contextlib.suppress(OSError), open(hooks_file(), encoding="utf-8", errors="replace") as fh:
            if MARK in fh.read():   # файл испорчен вместе с нашей записью
                print(f"предупреждение · Codex: {e}")
        return
    if why:
        print(f"предупреждение · Codex: {why}")


def status():
    connected, why = trouble()
    print("Codex: " + (why or ("подключён, хуки подтверждены." if connected else
                               "не подключён. Подключить — pantheon connect codex")))
    print(f"Версия Codex: {codex_version() or 'не установлен'} (проверено на 0.179)")
    print(COVERED)
    print(GAPS)
    return 0


def change(off):
    path = hooks_file()
    if not os.path.isdir(codex_dir()):
        raise Refused(f"папки {codex_dir()} нет: сначала установите и один раз запустите Codex")
    if not off and gate_missing():
        raise Refused(f"нет файла проверки {gate_missing()}: обновите плагины (pantheon plugins update), ничего не записано")
    data = load(path)
    hooks = data.get("hooks", {})
    new = without(hooks) if off else with_ours(hooks)
    if new == hooks:
        print("Codex: и так не подключён, ничего не менял" if off else "Codex: уже подключён, ничего не менял")
        return 0 if off else status()
    backup = save(path, {**data, "hooks": new})
    print(f"Codex: {'отключён, защит Пантеона в нём больше нет' if off else 'записан'}. Файл: {path}")
    if backup:
        print(f"Прежний файл: {backup}")
    print("Открытые сессии Codex перезапустите." if off else TRUST)
    if not off:
        print(GAPS)
    elif any(new.get(e) for e in LABELS):
        print("Ваши остальные хуки на месте; Codex может попросить подтвердить их заново — /hooks.")
    return 0


def owner_tty():
    """lib/owner_tty.py — кто зовёт команду: владелец или агент (metis-1718)."""
    spec = importlib.util.spec_from_file_location("pantheon_owner_tty", os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                                                                    "owner_tty.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def main(args):
    if args[:1] != ["codex"] or args[1:] not in ([], ["--off"], ["--status"]):
        print(f"Нужно: {USAGE}", file=sys.stderr)
        return 2
    off = "--off" in args
    if "--status" not in args:
        who = owner_tty()
        if who.by_agent():
            print("pantheon connect codex: подключает и отключает только владелец в своём терминале, не из Claude Code "
                  f"и не из Codex; ничего не изменено. {who.HINT}", file=sys.stderr)
            return 2
        if off and not sys.stdin.isatty():
            print("pantheon connect codex --off: нужен терминал владельца; ничего не изменено", file=sys.stderr)
            return 2
    try:
        return status() if "--status" in args else change(off)
    except Refused as e:
        print(f"pantheon connect codex: {e}", file=sys.stderr)
    except OSError as e:
        print(f"pantheon connect codex: {type(e).__name__}: {e.strerror}; файл не изменён", file=sys.stderr)
    return 1
