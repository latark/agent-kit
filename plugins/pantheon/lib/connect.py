"""pantheon connect [codex|kimi] [--status|--yes] и pantheon disconnect [codex|kimi] [--yes] — проверки guard в других нейросетях (metis-1710).

Без имени: список того, что найдено на PATH и что будет записано, один вопрос, подключение всего поддержанного. Имя —
уже согласие, вопроса нет. Подключаемые программы — PROGRAMS; новая добавляется своим набором функций и строкой там,
общий код ниже не меняется. Claude Code только показывается (его защищает плагин guard), прочие найденные CLI называются
одной строкой. connect codex --off — прежнее имя disconnect codex.

Codex: три хука (PreToolUse, PostToolUse, UserPromptSubmit) в личный hooks.json — $CODEX_HOME или ~/.codex; CODEX_HOME из
вкладки Orca с дополнительной учёткой указывает в её копию, которую она пересобирает из ~/.codex, — тогда пишем в
~/.codex. Чужие записи и config.toml не трогает; перед записью кладёт рядом копию hooks.json.pantheon-<время>.bak.
Отключение убирает только свои записи — их узнают по пути переходника в команде. Хуки зовут
plugins/guard/hooks/codex_gate.py из копии маркетплейса (~/.claude/plugins/marketplaces/agent-kit): её путь обновление
плагина не меняет, оттуда же guard берут управляемые настройки. Файла нет — Codex получает ошибку, и onFailure=block
останавливает действие.

Свои записи встают в конец списка и при повторе остаются на месте: доверие Codex привязано к номеру записи в файле.
Доверие даёт только человек, в самом Codex (вопрос «Hooks need review» при запуске): до этого Codex хуки молча не
запускает. Команда доверия не ставит, а сверяет его с config.toml — тем же хешем записи, что считает Codex 0.179
(hook_hash в discovery.rs). После подключения записанная команда хука запускается на двух событиях (probe): это
показывает, что проверка отвечает и запрещает, но не что Codex её зовёт.

Kimi Code: три записи [[hooks]] (переходник kimi_gate.py) в config.toml — $KIMI_CODE_HOME или ~/.kimi-code. Это файл
владельца с комментариями: он правится текстом, свой блок — в конце, между метками KIMI_BEGIN и KIMI_END; отключение
убирает только его, и нетронутый с тех пор файл возвращается побайтно. Меток нет (Kimi переписала файл) — свои записи
узнаются по пути переходника. tomllib до и после сверяет, что чужое не изменилось; иначе отказ без записи. Доверия у Kimi
нет, выбор человека не нужен; не запустившуюся проверку она пропускает (кроме записи PreToolUse с `|| exit 2`).

Меняет только владелец в своём терминале: из окна Claude Code и из Codex — отказ, а отключению нужен ещё и терминал.
--status можно всем. Модуль-лист: ядро pantheon не импортирует.
"""
import contextlib
import fnmatch
import hashlib
import importlib.util
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
from collections.abc import Callable
from typing import NamedTuple

USAGE = "pantheon connect [codex|kimi] [--status|--yes]; pantheon disconnect [codex|kimi] [--yes]"
GUARD_HOOKS = ".claude/plugins/marketplaces/agent-kit/plugins/guard/hooks"   # от HOME
MARK = "/plugins/guard/hooks/codex_gate.py"
HOOK_TIMEOUT = 15   # с; больше общего срока переходника (TOTAL в codex_gate.py) на запуск оболочки
LABELS = {"PreToolUse": "pre_tool_use", "PostToolUse": "post_tool_use", "UserPromptSubmit": "user_prompt_submit"}
TRUST = ("при следующем запуске Codex спросит про хуки («Hooks need review») — выберите «Trust all and continue», "
         "один раз. `codex exec` до этого выбора работает без защиты.")
TRUST_FOREIGN = (" В hooks.json есть и хуки не от Пантеона: этот выбор разрешит и их — посмотреть можно пунктом "
                 "«Review hooks».")
ORCA = ("CODEX_HOME указывает в папку Codex, которую ведёт Orca и пересобирает из ~/.codex, — поэтому здесь ~/.codex, "
        "а не она.")
NOT_YET = ("gemini", "agy", "qwen", "opencode", "cursor-agent", "copilot")   # находим, но не подключаем
YES = ("да", "д", "y", "yes")
KIMI_MARK = "/plugins/guard/hooks/kimi_gate.py"
KIMI_TIMEOUT = 20   # с; больше срока переходника (ALARM в kimi_gate.py)
KIMI_BEGIN, KIMI_END = "# pantheon: начало", "# pantheon: конец"
KIMI_SKIPS = "Если сама проверка не запустится, Kimi действие пропустит."
KIMI_COVERED = """Проверяется до выполнения: команды, запись и правка файлов, чтение и поиск, MCP — по правилам guard, как в сессии
Claude без роли, и с --yolo и --auto тоже. Ещё: запись в config.toml Kimi, настройки Claude Code и Codex и в файлы guard;
ваши запреты из ~/.claude/settings.json (permissions.deny). Где Claude спросил бы вас, Kimi получает отказ.
Не проверяется: обход папки, запись из скрипта или через MCP, permissions.ask. Если сама проверка не запустится или не
уложится в срок, Kimi действие пропустит. Сверено по исходникам Kimi, живой программой не проверено."""
PROBE_OK = "echo pantheon"                          # тексты команд проверка только судит, их никто не исполняет
PROBE_DENY = "echo pantheon > ~/.codex/config.toml"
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


OUTDATED = "нужна новая версия плагинов (pantheon plugins update)"


class Refused(Exception):
    """Дальше нельзя; текст — причина."""


class Outdated(Refused):
    """Установленный guard старше программы: без имени это не сбой, остальные подключаются."""


def home():
    return os.environ.get("HOME") or os.path.expanduser("~")


def orca_home(path):
    """Папка Codex, которую ведёт Orca: …/codex-accounts/<id>/home или прежняя общая …/codex-runtime-home/home."""
    parts = os.path.normpath(path).split(os.sep)
    shape = parts[-1] == "home" and ("codex-accounts" in parts[-3:-2] or "codex-runtime-home" in parts[-2:-1])
    return shape and (path == os.environ.get("ORCA_CODEX_HOME") or not {"orca", "orca-dev"}.isdisjoint(parts))


def redirected():
    """CODEX_HOME из вкладки Orca — не наша папка."""
    return orca_home(os.environ.get("CODEX_HOME") or "")


def codex_dir():
    own = os.environ.get("CODEX_HOME")
    return own if own and not redirected() else os.path.join(home(), ".codex")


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


def save(path, text):
    """Копия прежнего файла рядом и запись целиком через соседний временный. → путь копии или None."""
    path = os.path.realpath(path)
    mode, backup = 0o600, None
    if os.path.exists(path):
        mode = os.stat(path).st_mode & 0o777
        base = f"{path}.pantheon-{time.strftime('%Y%m%d-%H%M%S')}"
        backup = next(p for p in (f"{base}{n or ''}.bak" for n in range(1000)) if not os.path.lexists(p))
        shutil.copy2(path, backup)
    fd, tmp = tempfile.mkstemp(prefix=".pantheon-", dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            fh.write(text)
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


def trust_records(path, hooks):
    """[(запись доверия из config.toml или {}, нужный хеш)] по своим записям; config.toml не читается — None."""
    try:
        with open(os.path.join(codex_dir(), "config.toml"), "rb") as fh:
            state = tomllib.load(fh).get("hooks", {}).get("state", {})
        return [(state.get(f"{path}:{LABELS[event]}:{i}:{j}", {}), entry_hash(event, group))
                for event, group in ours().items() for i, j in places(hooks, event)]
    except FileNotFoundError:
        return [({}, "")]
    except (OSError, ValueError, AttributeError):
        return None


def trust_text(hooks):
    foreign = any(not is_ours(h) for groups in hooks.values() for g in groups for h in g.get("hooks", []))
    return TRUST + (TRUST_FOREIGN if foreign else "")


def switched_off():
    """Хуки выключены в личном config.toml: [features] hooks = false; codex_hooks — прежнее имя, hooks важнее."""
    try:
        with open(os.path.join(codex_dir(), "config.toml"), "rb") as fh:
            features = tomllib.load(fh).get("features", {})
        return features.get("hooks", features.get("codex_hooks")) is False
    except (OSError, ValueError, AttributeError):
        return False   # нечитаемый файл назовёт trust_records()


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


def gate_missing(gate="codex_gate.py"):
    return next((p for p in (os.path.join(home(), GUARD_HOOKS, n) for n in ("python.sh", gate, "hooks.json"))
                 if not os.path.isfile(p)), None)


def trouble():
    """→ (подключён ли, что не так или None, что осталось сделать человеку или None)."""
    path = hooks_file()
    hooks = load(path).get("hooks", {})
    if not any(places(hooks, e) for e in LABELS):
        return False, None, None
    if with_ours(hooks) != hooks:
        return True, "подключён не полностью или старой записью. Обновить — pantheon connect", None
    if gate_missing():
        return True, (f"подключён, но файла проверки нет ({gate_missing()}) — Codex будет отказывать во всём. "
                      "Обновите плагины: pantheon plugins update"), None
    if switched_off():
        return True, ("записан, но не работает — хуки выключены в config.toml Codex ([features] hooks = false). Уберите "
                      "строку или выполните codex features enable hooks"), None
    records = trust_records(path, hooks)
    if records is None:
        return True, "записан, но config.toml Codex не читается — подтверждены ли хуки, неизвестно", None
    if any(rec.get("enabled") is False for rec, _ in records):
        return True, "записан, но не работает — хуки выключены в самом Codex: включите их там командой /hooks", None
    if any(rec.get("trusted_hash") != want for rec, want in records):
        todo = trust_text(hooks)
        return True, "записан, но не работает — хуки не подтверждены: " + todo, todo
    return True, None, None


def damaged():
    """hooks.json не разобран, но наша запись в нём есть."""
    with contextlib.suppress(OSError), open(hooks_file(), encoding="utf-8", errors="replace") as fh:
        return MARK in fh.read()
    return False


def found():
    return bool(shutil.which("codex")) or os.path.isdir(codex_dir())


def writable():
    """Можно ли писать: папка Codex и файлы проверки на месте, иначе Refused."""
    if not os.path.isdir(codex_dir()):
        raise Refused(f"папки {codex_dir()} нет: сначала установите и один раз запустите Codex")
    if gate_missing():
        raise Refused(f"нет файла проверки {gate_missing()}: обновите плагины (pantheon plugins update), ничего не записано")


def pending():
    """Подключение что-то запишет."""
    writable()
    hooks = load(hooks_file()).get("hooks", {})
    return with_ours(hooks) != hooks


def plan():
    return (f"три хука Пантеона в {hooks_file()}; чужие записи и config.toml сохраняются, рядом — копия прежнего файла"
            + (f". {ORCA}" if redirected() else ""))


def change(off):
    """Записать или убрать свои записи."""
    path = hooks_file()
    if not off:
        writable()
    elif not os.path.isdir(codex_dir()):
        raise Refused(f"папки {codex_dir()} нет: отключать нечего")
    if redirected():
        print(f"Codex: {ORCA}")
    data = load(path)
    hooks = data.get("hooks", {})
    new = without(hooks) if off else with_ours(hooks)
    if new == hooks:
        print("Codex: и так не подключён, ничего не менял" if off else "Codex: уже подключён, ничего не менял")
        return
    backup = save(path, json.dumps({**data, "hooks": new}, ensure_ascii=False, indent=2) + "\n")
    print(f"Codex: {'отключён, защит Пантеона в нём больше нет' if off else 'записан'}. Файл: {path}")
    if backup:
        print(f"Прежний файл: {backup}")
    if off:
        print("Открытые сессии Codex перезапустите.")
        if any(new.get(e) for e in LABELS):
            print("Ваши остальные хуки на месте; при запуске Codex может спросить о них заново.")


def run_probe(command, deny, target, event, timeout):
    """Записанная команда PreToolUse: безвредную пропускает, deny (запись в настройки target) — нет. → причина или None."""
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("CLAUDE", "CODEX", "GUARD", "PANTHEON_ROLE", "PANTHEON_SESSION"))} | {"HOME": home()}
    with tempfile.TemporaryDirectory(prefix="pantheon-probe-") as cwd:
        for text, want, what in ((PROBE_OK, 0, "не пропустила безвредную команду"),
                                 (deny, 2, f"не запретила запись в настройки {target}")):
            data = {"session_id": "pantheon-connect-probe", "cwd": cwd, "hook_event_name": "PreToolUse",
                    "tool_name": "Bash", "tool_input": {"command": text}, **event}
            try:
                r = subprocess.run(["/bin/sh", "-c", command], input=json.dumps(data), capture_output=True, text=True,
                                   errors="replace", timeout=timeout, env=env, cwd=cwd)
            except (OSError, subprocess.TimeoutExpired) as e:
                return f"проверка не ответила ({type(e).__name__})"
            if r.returncode != want:
                said = r.stderr.strip().splitlines()
                return f"проверка {what} (код {r.returncode}){': ' + said[-1] if said else ''}"
    return None


def probe():
    hooks = load(hooks_file()).get("hooks", {})
    command = next(h["command"] for g in hooks["PreToolUse"] for h in g.get("hooks", []) if is_ours(h))
    event = {"turn_id": "probe", "transcript_path": None, "model": "probe", "permission_mode": "default",
             "tool_use_id": "probe"}
    return run_probe(command, PROBE_DENY, "Codex", event, HOOK_TIMEOUT)


def details():
    """Хвост статуса: версия и что проверяется."""
    return "\n".join(([ORCA] if redirected() else [])
                     + [f"Версия Codex: {codex_version() or 'не установлен'} (проверено на 0.179)", COVERED, GAPS])


def kimi_dir():
    return os.environ.get("KIMI_CODE_HOME") or os.path.join(home(), ".kimi-code")


def kimi_file():
    return os.path.join(kimi_dir(), "config.toml")


def kimi_entries():
    """Свои записи [[hooks]]: в PreToolUse `|| exit 2` — незапустившуюся проверку Kimi иначе пропускает."""
    command = f'/bin/sh "$HOME/{GUARD_HOOKS}/python.sh" "$HOME/{GUARD_HOOKS}/kimi_gate.py"'
    return [{"event": "PreToolUse", "command": command + " || exit 2", "timeout": KIMI_TIMEOUT},
            {"event": "PostToolUse", "matcher": "^(Bash|Read|ReadMediaFile|Grep)$", "command": command,
             "timeout": KIMI_TIMEOUT},
            {"event": "UserPromptSubmit", "command": command, "timeout": KIMI_TIMEOUT}]


def kimi_block():
    tables = []
    for entry in kimi_entries():
        # строки TOML в одинарных кавычках — как есть, без экранирования
        lines = [f"{k} = {v}" if k == "timeout" else f"{k} = '{v}'" for k, v in entry.items()]
        tables.append("\n".join(["[[hooks]]", *lines]))
    return "\n".join([KIMI_BEGIN, "# внутри не править: блок целиком переписывает pantheon connect kimi",
                      "\n\n".join(tables), KIMI_END])


def kimi_read():
    """Текст config.toml как есть; нет файла — пустой."""
    path = kimi_file()
    try:
        with open(path, encoding="utf-8", newline="") as fh:
            return fh.read()
    except FileNotFoundError:
        return ""
    except (OSError, ValueError) as e:
        raise Refused(f"{path} не читается ({type(e).__name__}): поправьте файл, я его не менял") from e


def kimi_parse(text):
    """→ (чужие настройки без hooks, все записи hooks)."""
    try:
        data = tomllib.loads(text)
    except ValueError as e:
        raise Refused(f"{kimi_file()} не читается как TOML: поправьте файл, я его не менял") from e
    hooks = data.pop("hooks", [])
    if not isinstance(hooks, list) or not all(isinstance(h, dict) for h in hooks):
        raise Refused(f"hooks в {kimi_file()} непривычного вида: поправьте файл, я его не менял")
    return data, hooks


def kimi_mine(hooks):
    return [h for h in hooks if KIMI_MARK in str(h.get("command"))]


def kimi_current(mine):
    return sorted(mine, key=str) == sorted(kimi_entries(), key=str)


def kimi_strip(text):
    """Текст без своего блока и без своих таблиц [[hooks]], оставшихся вне меток."""
    begin, end = re.escape(KIMI_BEGIN), re.escape(KIMI_END)
    # второй метки «начало» внутри блока нет: иначе от обрезанного блока до нового «конца» пропал бы чужой текст
    text = re.sub(rf"(?ms)^{begin}\r?\n(?:(?!^{begin}).)*?^{end}\r?\n", "", text)
    # блок в конце файла без перевода строки: вместе с тем переводом, что был добавлен перед ним
    text = re.sub(rf"(?s)(?:\A|\r?\n){begin}\r?\n(?:(?!{begin}).)*?\n{end}\Z", "", text)
    out = []
    for part in re.split(r"(?m)^(?=[ \t]*\[)", text):
        if part.lstrip().startswith("[[hooks]]") and KIMI_MARK in part:
            # комментарии и пустые строки в хвосте относятся к следующей таблице
            part = re.search(r"(?:^[ \t]*(?:#[^\n]*)?\n)*\Z", part, re.M).group()
        out.append(part)
    return "".join(out)


def kimi_new(text, off):
    """Новый текст config.toml или None — менять нечего."""
    rest, hooks = kimi_parse(text)
    mine = kimi_mine(hooks)
    if (not mine) if off else kimi_current(mine):
        return None
    new = kimi_strip(text)
    if not off:
        nl = "\r\n" if "\r\n" in new else "\n"
        block = kimi_block().replace("\n", nl)
        # файл кончается так же, как до блока: с переводом строки или без
        new = new + block + nl if not new or new.endswith("\n") else new + nl + block
    foreign = [h for h in hooks if h not in mine]
    try:
        after, left = kimi_parse(new)
    except Refused as e:
        if re.search(r"(?m)^[ \t]*hooks[ \t]*=", text):
            raise Refused(f"в {kimi_file()} hooks задан строкой `hooks = [...]`, рядом с ней [[hooks]] не разрешены: "
                          "перепишите её таблицами [[hooks]]. Файл я не менял") from e
        raise Refused(f"не получается изменить {kimi_file()} так, чтобы он остался верным: файл я не менял") from e
    added = kimi_mine(left)
    if after != rest or [h for h in left if h not in added] != foreign or not (not added if off else kimi_current(added)):
        raise Refused(f"правка {kimi_file()} задела бы ваши настройки: файл я не менял")
    return new


def kimi_policy():
    """policy.toml организации, которая выключает хуки пользователя, или None."""
    root = os.environ.get("KIMI_CODE_MANAGED_DIR") or "/Library/Application Support/Kimi/Code"
    path = os.path.join(root, "policy.toml")
    try:
        with open(path, "rb") as fh:
            rules = tomllib.load(fh).get("hooks", {})
        off = any(fnmatch.fnmatchcase(e["event"], str(p)) for e in kimi_entries() for p in rules.get("disabled", []))
        return path if off or rules.get("allow_managed_only") is True else None
    except (OSError, ValueError, AttributeError, TypeError):
        return None


def kimi_trouble():
    mine = kimi_mine(kimi_parse(kimi_read())[1])
    if not mine:
        return False, None, None
    if not kimi_current(mine):
        return True, "подключён не полностью или старой записью. Обновить — pantheon connect", None
    if missing := gate_missing("kimi_gate.py"):
        return True, (f"подключён, но файла проверки нет ({missing}) — Kimi будет отказывать во всех действиях. "
                      "Обновите плагины: pantheon plugins update"), None
    if path := kimi_policy():
        return True, f"записан, но не работает — хуки выключает управляемая политика ({path})", None
    return True, None, None


def kimi_damaged():
    with contextlib.suppress(OSError), open(kimi_file(), encoding="utf-8", errors="replace") as fh:
        return KIMI_MARK in fh.read()
    return False


def kimi_found():
    return bool(shutil.which("kimi")) or os.path.isdir(kimi_dir())


def kimi_writable():
    if not os.path.isdir(kimi_dir()):
        raise Refused(f"папки {kimi_dir()} нет: сначала установите и один раз запустите Kimi")
    if missing := gate_missing("kimi_gate.py"):
        older = missing.endswith("kimi_gate.py") and os.path.isfile(os.path.join(os.path.dirname(missing), "hooks.json"))
        if older:
            raise Outdated(f"{OUTDATED}, ничего не записано")
        raise Refused(f"нет файла проверки {missing}: обновите плагины (pantheon plugins update), ничего не записано")


def kimi_pending():
    kimi_writable()
    return kimi_new(kimi_read(), False) is not None


def kimi_plan():
    return (f"три записи [[hooks]] Пантеона в конце {kimi_file()}; остальное в файле не меняется, рядом — копия "
            "прежнего файла")


def kimi_change(off):
    path = kimi_file()
    if not off:
        kimi_writable()
    elif not os.path.isdir(kimi_dir()):
        raise Refused(f"папки {kimi_dir()} нет: отключать нечего")
    new = kimi_new(kimi_read(), off)
    if new is None:
        print("Kimi: и так не подключён, ничего не менял" if off else "Kimi: уже подключён, ничего не менял")
        return
    backup = save(path, new)
    print(f"Kimi: {'отключён, защит Пантеона в нём больше нет' if off else 'записан'}. Файл: {path}")
    if backup:
        print(f"Прежний файл: {backup}")
    if off:
        print("Открытые сессии Kimi перезапустите.")


def kimi_probe():
    command = next(h["command"] for h in kimi_mine(kimi_parse(kimi_read())[1]) if h.get("event") == "PreToolUse")
    deny = f"echo pantheon > {shlex.quote(kimi_file())}"
    return run_probe(command, deny, "Kimi", {"agent_id": "main", "tool_call_id": "probe"}, KIMI_TIMEOUT)


def kimi_details():
    return KIMI_COVERED


class Program(NamedTuple):
    """Подключаемая программа: всё, что общий код о ней знает."""

    name: str                      # имя в команде
    title: str
    found: Callable                # () -> установлена
    plan: Callable                 # () -> что и куда будет записано
    pending: Callable              # () -> подключение что-то изменит; Refused — подключить нельзя
    change: Callable               # (off) записать или убрать своё
    probe: Callable                # () -> почему записанная проверка не работает, или None
    state: Callable                # () -> (подключена, что не так, что осталось человеку)
    damaged: Callable              # () -> файл испорчен вместе с нашей записью
    details: Callable              # () -> пробелы защиты для статуса
    done: str                      # итог удачного подключения
    working: str                   # статус: подключена и всё в порядке


PROGRAMS = (
    Program("codex", "Codex", found, plan, pending, change, probe, trouble, damaged, details,
            "хуки подтверждены, проверка отвечает — защита действует.", "подключён, хуки подтверждены."),
    Program("kimi", "Kimi", kimi_found, kimi_plan, kimi_pending, kimi_change, kimi_probe, kimi_trouble, kimi_damaged,
            kimi_details, "проверка отвечает — защита действует. " + KIMI_SKIPS, "подключён. " + KIMI_SKIPS),
)


def check():
    """Строка для pantheon check: программа подключена, а проверка в ней не работает. Не подключена — молчит."""
    for p in PROGRAMS:
        try:
            why = p.state()[1]
        except Refused as e:
            if p.damaged():
                print(f"предупреждение · {p.title}: {e}")
            continue
        if why:
            print(f"предупреждение · {p.title}: {why}")


def claude_line():
    """Claude Code защищает плагин guard. Видим только его файлы в копии маркетплейса, а не включён ли он."""
    if not gate_missing():
        return "Claude Code — подключать не нужно: его защищает плагин guard."
    return "Claude Code — плагина guard в копии маркетплейса нет." if shutil.which("claude") else None


def others_line():
    names = [n for n in NOT_YET if shutil.which(n) and n not in {p.name for p in PROGRAMS}]
    return "Найдено, пока не защищается: " + ", ".join(names) + "." if names else None


def guarded(p, fn, *args):
    """Действие над программой; сбой — строка с причиной и None."""
    try:
        return fn(*args)
    except Refused as e:
        print(f"{p.title}: не вышло — {e}", file=sys.stderr)
    except OSError as e:
        print(f"{p.title}: не вышло — {type(e).__name__}: {e.strerror}; файл не изменён", file=sys.stderr)
    return None


def connect_one(p):
    """Записать, проверить пробой, сказать честный итог. → получилось."""
    def steps():
        p.change(False)
        why = p.probe()
        if why:
            print(f"{p.title}: не работает — {why}")
            return False
        _, why, todo = p.state()
        if todo:
            print(f"{p.title}: проверка отвечает, но защита начнёт действовать после одного выбора — {todo}")
        elif why:
            print(f"{p.title}: {why}")
        else:
            print(f"{p.title}: {p.done}")
        print(f"Что проверяется и что нет — pantheon connect {p.name} --status")
        return bool(todo) or not why
    return bool(guarded(p, steps))


def show_status(programs):
    ok = True
    for p in programs:
        def lines(p=p):
            connected, why, _ = p.state()
            print(f"{p.title}: " + (why or (p.working if connected else
                                             f"не подключён. Подключить — pantheon connect {p.name}")))
            print(p.details())
            return True
        ok = bool(guarded(p, lines)) and ok
    return 0 if ok else 1


def ask(question):
    print(f"{question} [да/нет] ", end="", flush=True)
    try:
        answer = input().strip().lower()
    except (EOFError, OSError):
        answer = ""
    return answer in YES


def can_connect(p):
    """pending(); старый guard — строка в списке, а не сбой."""
    try:
        return p.pending()
    except Outdated:
        print(f"  {p.title} — {OUTDATED}.")
        return OUTDATED


def connect_all(yes):
    """Список найденного, один вопрос, подключение всего поддержанного."""
    print("Что найдено:")
    if line := claude_line():
        print(f"  {line}")
    targets, new, ok = [], False, True
    for p in PROGRAMS:
        if not p.found():
            continue
        fresh = guarded(p, can_connect, p)
        if fresh is None:
            ok = False
        if fresh is None or fresh == OUTDATED:
            continue
        targets.append(p)
        new = new or fresh
        print(f"  {p.title} — подключу: {p.plan()}." if fresh else f"  {p.title} — уже подключён.")
    if line := others_line():
        print(f"  {line}")
    if not targets:
        print("Подключать нечего." if ok else "Ничего не подключено.")
        return 0 if ok else 1
    if new and not yes and not ask("Подключить?"):
        print("Ничего не менял.")
        return 0
    return 0 if all([connect_one(p) for p in targets]) and ok else 1


def disconnect(programs, ask_first):
    """Убрать свои записи; ask_first — имя не названо: берём только подключённые и спрашиваем один раз."""
    ok = True
    if ask_first:
        states = [(p, guarded(p, p.state)) for p in programs]
        ok = all(s is not None for _, s in states)
        programs = [p for p, s in states if s and s[0]]
        if not programs:
            print("Подключённых программ нет — убирать нечего." if ok else "Ничего не отключено.")
            return 0 if ok else 1
        print("Уберу только записи Пантеона: " + ", ".join(p.title for p in programs) + ".")
        if ask_first == "ask" and not ask("Отключить?"):
            print("Ничего не менял.")
            return 0
    for p in programs:
        ok = bool(guarded(p, lambda p=p: p.change(True) or True)) and ok
    return 0 if ok else 1


def owner_tty():
    """lib/owner_tty.py — кто зовёт команду: владелец или агент (metis-1718)."""
    spec = importlib.util.spec_from_file_location("pantheon_owner_tty", os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                                                                    "owner_tty.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def parse(args):
    """→ (названные программы, ключи) или None — непонятная команда."""
    flags = {a for a in args if a.startswith("-")}
    names = [a for a in args if a not in flags]
    known = {p.name for p in PROGRAMS}
    if flags - {"--off", "--status", "--yes"} or len(names) > 1 or set(names) - known:
        return None
    return None if "--status" in flags and len(flags) > 1 else (names, flags)


def refusal(command, names, flags):
    """Почему менять нельзя, или None."""
    who = owner_tty()
    if who.by_agent():
        return ("подключает и отключает только владелец в своём терминале, не из Claude Code, Codex или Kimi; ничего не "
                f"изменено. {who.HINT}")
    if sys.stdin.isatty():
        return None
    if "--off" in flags:
        return "нужен терминал владельца; ничего не изменено"
    if not names and "--yes" not in flags:
        return f"нет терминала, спросить некого; ничего не изменено. Назовите программу ({command} codex) или добавьте --yes"
    return None


def main(args):
    parsed = parse(args)
    if parsed is None:
        print(f"Нужно: {USAGE}", file=sys.stderr)
        return 2
    names, flags = parsed
    programs = [p for p in PROGRAMS if not names or p.name in names]
    if "--status" in flags:
        code = show_status(programs)
        if not names:
            print("\n".join(x for x in (claude_line(), others_line()) if x))
        return code
    command = "pantheon disconnect" if "--off" in flags else "pantheon connect"
    if why := refusal(command, names, flags):
        print(f"{command}: {why}", file=sys.stderr)
        return 2
    if "--off" in flags:
        return disconnect(programs, None if names else "yes" if "--yes" in flags else "ask")
    if names:
        return 0 if all([connect_one(p) for p in programs]) else 1
    return connect_all("--yes" in flags)
