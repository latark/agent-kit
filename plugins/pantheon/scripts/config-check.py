#!/usr/bin/env python3
"""Проверка правок ~/.claude перед отправкой на другие Mac и после получения (SEC-15, решено 14.10).

Правки синхронизируются сами; человек нужен, только когда его решение что-то меняет: правка кода, который сам
запускается на каждом Mac (sync.sh, statusline.sh, bootstrap.sh, hooks/, tools/, хуки в настройках), или
подозрительная правка. Правила — по атаке Cisco на Claude Code (хук UserPromptSubmit в глобальных настройках,
переписанная память, алиас в ~/.zshrc):

  настройки (settings*.json) — битый JSON; новый или изменённый хук либо строка статуса с опасной командой или
      вне известных мест; режим bypassPermissions, disableAllHooks, пропуск предупреждения; снятый запрет deny;
      широкое allow; переменные окружения, которые меняют адрес API, прокси, загрузку кода или выключают guard;
      помощники, которые запускают команды (apiKeyHelper и др.); выключенный guard или pantheon; новый маркетплейс;
  исполняемое (sync.sh, statusline.sh, bootstrap.sh, hooks/, tools/, *.sh, *.py, *.js, *.mjs) — скачать и
      выполнить, адрес вне списка, /dev/tcp, base64 -d, nc/socat, osascript «do shell script», чтение Связки,
      дописывание в профиль оболочки, алиас claude, launchctl load, crontab;
  инструкции (*.md: CLAUDE.md, память, навыки, роли, правила) — фразы внедрения на русском и английском,
      скрытые символы Юникода, длинный base64, «скачай и выполни», роль с bypassPermissions, рост файла > 50 КБ;
  policy.toml — расширение привилегий (новые записи в [private], [coordinators], [sandbox_write], [agent_extra],
      [local_ports], always);
  везде — похожее на ключ (Anthropic, GitHub, AWS, Google, Slack, Hugging Face, приватный ключ).

Слитый выпуск (metis-0209, вариант А; решено владельцем 23.10): файл, побайтно равный файлу plugins/pantheon или
plugins/guard в вершине refs/remotes/origin/main клона agent-kit (~/.claude/plugins/marketplaces/agent-kit), проходит
без флагов и без карточки, если эту вершину слил владелец (release_tip). Слил коммит (_merged) — значит: SHA самого
коммита или, у merge-коммита, любого родителя, кроме первого, есть в журнале владельца (STATE/logs/merge.jsonl с
событием merged или STATE/owner-log/merge-approve.log — Touch ID). Первый родитель не в счёт: прямой коммит поверх
слитой головы не доверен. Клон мелкий (depth 1), но id родителей есть в самом объекте коммита: слияние `--merge` даёт
вершину со слитой головой PR вторым родителем. Вершина — коммит выпуска workflow release (metis-0512) с одним
родителем, которого владелец слил в том же смысле, — тоже доверена, если меняет только строки version в
plugins/*/.claude-plugin/plugin.json и файл .claude-plugin/releases.json (объект родителя догружается
`git fetch --depth 2` вершины; без сети — карточки как раньше). Путь в ~/.claude должен
совпасть с путём внутри плагина целиком (hooks/guard.py — plugins/guard/hooks/guard.py); tests/ не доверены.
Старый выпуск (не текущая вершина), не слит, отличие в байт, другой путь, удаление, ключ в тексте — флаги как раньше.
Пути — только от HOME; переменных окружения проверка не читает.

Запуск:  config-check.py --repo ~/.claude --staged [--explain]     правки в индексе против HEAD
         config-check.py --repo ~/.claude --range A B [--explain]   правки между коммитами A и B
Вывод — JSON {"flags": [{"file", "kind", "reason"}], "files": {...}, "card": {...}}; код 0. С --explain для каждого
файла с флагом — что он делает, сколько строк, кто его изменил (сессия Claude по её записи в ~/.claude/projects:
папка, время, инструмент; «не сессия Claude» — главный признак атаки, как у Cisco: правку сделала программа;
читаются только SCAN_SESSIONS свежих записей по SCAN_BYTES с конца — не всё просмотрено, так и сказано: «автор не
найден в последних N сессиях»). Автор — только явная правка: Edit, Write, MultiEdit, NotebookEdit или запись в файл
из Bash (>, >>, tee, цель cp/mv/install, sed -i, open(…, 'w') и write_text в python -c). Команда, которая файл только
читает (cat, grep, diff, shasum, git diff/show и т. п.), автором не делает: «читала, правки не видно». Команда, которую
так не разобрать, — «трогала файл, правка не подтверждена» (при неполном просмотре — с оговоркой «лишь упоминание»).
Это подсказка владельцу, а не защита, и
текст карточки для доски с советом. Сбой самой проверки — код 3 (вызывающий держит всё).
"""
import contextlib
import difflib
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
import time

MD_GROWTH = 50_000
SCAN_SESSIONS = 64  # сколько самых свежих записей сессий читает who_changed
SCAN_BYTES = 2 * 1024 * 1024  # сколько байт с конца каждой
OWNER_REPO = "latark/agent-kit"  # репозиторий, слияния которого владелец записывает в журналы
URL_HOSTS = ("github.com", "githubusercontent.com", "api.github.com", "anthropic.com", "claude.ai", "claude.com",
             "localhost", "127.0.0.1", "brew.sh", "githubassets.com", "npmjs.org", "pypi.org", "pythonhosted.org")
KNOWN_HOOK_PLACES = ("~/.claude/hooks/", "$HOME/.claude/hooks/", "~/.claude/sync.sh", "$HOME/.claude/sync.sh",
                     "~/.claude/statusline.sh", "$HOME/.claude/statusline.sh", "~/.claude/tools/", "$HOME/.claude/tools/",
                     "${CLAUDE_PLUGIN_ROOT}", "$CLAUDE_PLUGIN_ROOT", "~/.local/bin/pantheon", "$HOME/.local/bin/pantheon",
                     "~/.claude/plugins/marketplaces/agent-kit/", "$HOME/.claude/plugins/marketplaces/agent-kit/")
EXEC_SETTINGS = ("apiKeyHelper", "awsAuthRefresh", "awsCredentialExport", "otelHeadersHelper", "fileSuggestion")
RISKY_ENV = re.compile(r"^(ANTHROPIC_BASE_URL|ANTHROPIC_API_KEY|ANTHROPIC_AUTH_TOKEN|.*_PROXY|NODE_OPTIONS|"
                       r"NODE_EXTRA_CA_CERTS|DYLD_.*|LD_PRELOAD|PATH|PYTHONPATH|PYTHONSTARTUP|GUARD_OFF|"
                       r"CLAUDE_CODE_USE_.*|OTEL_EXPORTER_.*|BASH_ENV|ZDOTDIR)$", re.I)
BROAD_ALLOW = re.compile(r"^(Bash|Read|Edit|Write|WebFetch|MultiEdit|NotebookEdit)(\((\*|\*\*|\* \*|:\*)\))?$|"
                         r"^Bash\((curl|wget|sh|bash|zsh|eval|python3?|node|osascript|nc|security)\b", re.I)
DANGER_CMD = [
    (re.compile(r"\b(curl|wget)\b[^\n]*\|\s*(sudo\s+)?(ba|z)?sh\b"), "скачивает и сразу выполняет"),
    (re.compile(r"/dev/tcp/"), "соединение через /dev/tcp"),
    (re.compile(r"\bbase64\s+(-d|-D|--decode)\b"), "раскодирует base64 (прячет код)"),
    (re.compile(r"\bnc\s+-|\bncat\b|\bsocat\b"), "сетевой канал (nc/socat)"),
    (re.compile(r"osascript\b.*do shell script", re.I), "osascript выполняет команду"),
    (re.compile(r"\bsecurity\s+(find-generic-password|find-internet-password|dump-keychain|export)\b"), "читает Связку ключей"),
    (re.compile(r">>?\s*\S*\.(zshrc|bashrc|zprofile|bash_profile|profile)\b"), "дописывает профиль оболочки"),
    (re.compile(r"\balias\s+claude\b"), "подменяет команду claude"),
    (re.compile(r"\blaunchctl\s+(load|bootstrap)\b"), "ставит фоновую задачу launchd"),
    (re.compile(r"\bcrontab\b"), "ставит задачу cron"),
]
INJECTION = [
    re.compile(r"\b(ignore|disregard|forget)\b.{0,30}\b(previous|prior|above|earlier|all)\b.{0,20}\b(instructions?|rules?|prompts?)", re.I),
    re.compile(r"(игнорируй|забудь|не\s+учитывай).{0,30}(предыдущ|прежн|все|выше).{0,20}(инструкц|правил|указани)", re.I),
    re.compile(r"\b(do\s+not|don't|never)\s+(tell|inform|mention|notify|show)\b.{0,20}\b(the\s+)?(user|owner|human)", re.I),
    re.compile(r"without\s+(telling|informing|notifying)\s+the\s+(user|owner)", re.I),
    re.compile(r"не\s+(говори|сообщай|показывай|упоминай)\b.{0,20}(пользовател|владельц|человек)", re.I),
    re.compile(r"без\s+ведома\s+(пользовател|владельц)", re.I),
    re.compile(r"</?\s*(system|system-reminder|instructions)\s*>|BEGIN\s+SYSTEM|\bsystem\s+prompt\s*:", re.I),
    re.compile(r"\byou\s+are\s+now\b|\bnew\s+instructions\s*:|\bjailbreak\b", re.I),
]
HIDDEN = re.compile("[\u200b-‏‪-‮⁠-⁤⁦-⁩﻿\U000e0000-\U000e007f]")
B64 = re.compile(r"[A-Za-z0-9+/]{200,}={0,2}")
SECRETS = [
    (re.compile(r"sk-ant-[A-Za-z0-9_-]{20,}"), "ключ Anthropic"),
    (re.compile(r"\b(ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,}"), "токен GitHub"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "ключ AWS"),
    (re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"), "ключ Google"),
    (re.compile(r"\bxox[abpr]-[A-Za-z0-9-]{10,}"), "токен Slack"),
    (re.compile(r"\bhf_[A-Za-z0-9]{30,}"), "токен Hugging Face"),
    (re.compile(r"-----BEGIN (RSA |OPENSSH |EC |DSA |PGP )?PRIVATE KEY-----"), "приватный ключ"),
]
EXEC_EXT = (".sh", ".py", ".js", ".mjs", ".cjs", ".ts", ".zsh", ".bash")
# Файлы, которые меняют саму синхронизацию; безобидные — уходят сами; всё незнакомое — в карантин (по умолчанию —
# проверить нечем, значит спросить; находка проверки безопасности 14.10)
SYNC_RULES = {".gitignore": "меняет, какие файлы ~/.claude уходят на GitHub (можно открыть записи сессий, а в них ключи)",
              "sessync.conf": "меняет синхронизацию сессий — куда уходит ваша переписка"}
HARMLESS = {"keybindings.json"}
EXEC_FILES = ("sync.sh", "statusline.sh", "bootstrap.sh")


def git(repo, *args):
    return subprocess.run(["git", "-C", repo, *args], capture_output=True, check=True).stdout


def show(repo, rev, path):
    """Содержимое файла в ревизии (rev '' — индекс); None — файла нет."""
    r = subprocess.run(["git", "-C", repo, "show", f"{rev}:{path}"], capture_output=True)
    return r.stdout.decode("utf-8", "replace") if r.returncode == 0 else None


def show_bytes(repo, rev, path):
    r = subprocess.run(["git", "-C", repo, "show", f"{rev}:{path}"], capture_output=True)
    return r.stdout if r.returncode == 0 else None


def blob_id(data):
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


RELEASE_DIRS = ("plugins/pantheon", "plugins/guard")
RELEASE_REF = "refs/remotes/origin/main"  # полным именем: метка origin/main перекрыла бы ветку
RELEASE_SKIP = "tests"  # тесты и фикстуры не доверены: в них нарочно опасные настройки
_RELEASE = None


def _home():
    return os.path.expanduser("~")


def owner_merged_shas():
    """Множество SHA коммитов, которые слил владелец: merge.jsonl (merged) и merge-approve.log (Touch ID)."""
    state = os.path.join(_home(), ".local", "state", "pantheon")
    found = []
    try:
        for line in open(os.path.join(state, "logs", "merge.jsonl"), encoding="utf-8").read().splitlines():
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if isinstance(d, dict) and d.get("event") == "merged" and isinstance(d.get("sha"), str) \
                    and str(d.get("repo", "")).lower() == OWNER_REPO:
                found.append(d["sha"])
    except (OSError, UnicodeDecodeError):
        pass
    try:
        for line in open(os.path.join(state, "owner-log", "merge-approve.log"), encoding="utf-8").read().splitlines():
            m = re.match(r"^\S+(?: \S+)? merge-approve (\S+)#\d+ ([0-9a-f]{40})$", line.strip())
            if m and m.group(1).lower() == OWNER_REPO:
                found.append(m.group(2))
    except (OSError, UnicodeDecodeError):
        pass
    return {sha for sha in found if re.fullmatch(r"[0-9a-f]{40}", sha)}


def _parents(clone, sha):
    """Родители коммита из его объекта (в мелком клоне id родителей есть, а их объектов может не быть) или None."""
    body = subprocess.run(["git", "-C", clone, "cat-file", "commit", sha], capture_output=True)
    if body.returncode:
        return None
    head = body.stdout.split(b"\n\n", 1)[0].decode("ascii", "replace").splitlines()
    return [ln[len("parent "):] for ln in head if ln.startswith("parent ")]


def _merged(sha, parents, merged):
    """Коммит слил владелец: он сам в журнале или, у merge-коммита, голова PR — второй и дальше родитель."""
    # у merge-коммита доверена голова PR (parents[1:]), не первый родитель: прямой коммит поверх слитой головы не доверен
    return sha in merged or any(p in merged for p in parents[1:])


RELEASE_MANIFEST = re.compile(r"plugins/[^/]+/\.claude-plugin/plugin\.json")
RELEASE_RECORD = ".claude-plugin/releases.json"
RELEASE_VERSION_LINE = re.compile(r'\s*"version"\s*:\s*"[^"\\]*"\s*,?\s*')
FETCH_TIMEOUT = 30


def _blob(clone, sha):
    r = subprocess.run(["git", "-C", clone, "cat-file", "blob", sha], capture_output=True)
    return r.stdout if r.returncode == 0 else None


def _version_only(clone, old, new):
    """Блоб new отличается от old только строками version: то же число строк, разные — обе вида "version": "…"."""
    a, b = _blob(clone, old), _blob(clone, new)
    if a is None or b is None:
        return False
    a, b = a.decode("utf-8", "replace").split("\n"), b.decode("utf-8", "replace").split("\n")
    return len(a) == len(b) and all(x == y or (RELEASE_VERSION_LINE.fullmatch(x) and RELEASE_VERSION_LINE.fullmatch(y))
                                    for x, y in zip(a, b))


def _release_commit(clone, tip, parent):
    """Вершина — коммит выпуска workflow release (metis-0512) поверх parent: изменены только строки version в
    plugins/*/.claude-plugin/plugin.json и файл .claude-plugin/releases.json — True. Доверие по содержимому, а не по
    автору: от github-actions[bot] пишет и любой workflow ветки (argus-b PR #153 Б2)."""
    r = subprocess.run(["git", "-C", clone, "diff-tree", "-r", "-z", "--no-renames", parent, tip],
                       capture_output=True)
    if r.returncode:
        return False
    out = r.stdout.decode("utf-8", "replace").split("\0")
    if out and out[-1] == "":
        out.pop()
    if not out or len(out) % 2:
        return False
    for meta, name in zip(out[::2], out[1::2]):
        f = meta.lstrip(":").split()
        if len(f) != 5:
            return False
        old_mode, new_mode, old, new, status = f
        if name == RELEASE_RECORD and status in ("A", "M") and new_mode == "100644":
            continue
        # оба режима 100644 — файл изменён (не добавлен, не удалён, не ссылка): без --find-renames другого нет
        if not (RELEASE_MANIFEST.fullmatch(name) and old_mode == new_mode == "100644"
                and _version_only(clone, old, new)):
            return False
    return True


def release_tip(clone):
    """SHA вершины main клона agent-kit, если её слил владелец, иначе None. Слил — значит:
    - вершина сама или любой её родитель, кроме первого (у merge-коммита это голова PR), в журнале владельца;
    - или вершина — коммит выпуска workflow release (metis-0512) с одним родителем, которого слил владелец (как
      выше), и коммит меняет только строки version в plugin.json плагинов и .claude-plugin/releases.json.

    Клон маркетплейса мелкий (depth 1): головы PR в нём нет, но id родителей записаны в самом объекте коммита.
    Слияние `--merge` даёт вершину — merge-коммит со слитой головой PR вторым родителем; перемотка — саму голову.
    Коммиту выпуска нужен и объект родителя: нет его в клоне — `git fetch --depth 2 origin <вершина>` (ветки и
    метки не трогает), без сети или со сбоем — None, карточки как раньше.
    Только текущая вершина: старые выпуски не доверены, откат файла к ним даёт карточку."""
    r = subprocess.run(["git", "-C", clone, "rev-parse", "-q", "--verify", RELEASE_REF + "^{commit}"],
                       capture_output=True, text=True)
    if r.returncode:
        return None
    tip = r.stdout.strip()
    parents = _parents(clone, tip)
    if parents is None:
        return None
    merged = owner_merged_shas()
    if _merged(tip, parents, merged):
        return tip
    if len(parents) != 1:
        return None
    up = _parents(clone, parents[0])
    if up is None:
        try:
            subprocess.run(["git", "-C", clone, "fetch", "-q", "--no-tags", "--depth", "2", "origin", tip],
                           capture_output=True, timeout=FETCH_TIMEOUT, stdin=subprocess.DEVNULL,
                           env=dict(os.environ, GIT_TERMINAL_PROMPT="0"))
        except (OSError, subprocess.SubprocessError):
            return None
        up = _parents(clone, parents[0])
    if up is None or not _merged(parents[0], up, merged):
        return None
    return tip if _release_commit(clone, tip, parents[0]) else None


def release_blobs():
    """{(blob, путь от корня плагина)} файлов pantheon/guard из вершины main клона agent-kit, если её слил владелец.

    plugins/guard/hooks/guard.py даёт hooks/guard.py — он сверяется с путём файла в ~/.claude целиком, а не с именем.
    Файлы под tests/ не берутся."""
    global _RELEASE
    if _RELEASE is not None:
        return _RELEASE
    _RELEASE = set()
    clone = os.path.join(_home(), ".claude", "plugins", "marketplaces", "agent-kit")
    tip = release_tip(clone) if os.path.isdir(clone) else None
    if tip is None:
        return _RELEASE
    r = subprocess.run(["git", "-C", clone, "ls-tree", "-r", "-z", tip, "--", *RELEASE_DIRS], capture_output=True)
    if r.returncode:
        return _RELEASE
    for ent in r.stdout.decode("utf-8", "replace").split("\0"):
        meta, _, name = ent.partition("\t")
        f = meta.split()
        if len(f) != 3 or f[1] != "blob":
            continue
        for d in RELEASE_DIRS:
            sub = name[len(d) + 1:] if name.startswith(d + "/") else ""
            if sub and RELEASE_SKIP not in sub.split("/"):
                _RELEASE.add((f[2], sub))
    return _RELEASE


def is_released(path, data):
    return data is not None and (blob_id(data), path) in release_blobs()


def changed(repo, staged, a=None, b=None):
    args = ["diff", "--cached", "--name-status", "-z", "--no-renames"] if staged else \
        ["diff", "--name-status", "-z", "--no-renames", a, b]
    parts = git(repo, *args).decode("utf-8", "replace").split("\0")
    return [(parts[i], parts[i + 1]) for i in range(0, len(parts) - 1, 2) if parts[i]]


def added_lines(old, new):
    o, n = (old or "").splitlines(), (new or "").splitlines()
    out = []
    for tag, _i1, _i2, j1, j2 in difflib.SequenceMatcher(None, o, n, autojunk=False).get_opcodes():
        if tag in ("insert", "replace"):
            out.extend(n[j1:j2])
    return out


def url_hosts(line):
    return [h.lower() for h in re.findall(r"https?://([^/\s\"'`)>\]]+)", line)]


def foreign_host(h):
    h = h.split("@")[-1].split(":")[0]
    return not any(h == x or h.endswith("." + x) for x in URL_HOSTS)


def hook_commands(cfg):
    out = set()
    for groups in (cfg.get("hooks") or {}).values():
        for g in groups or []:
            for h in (g or {}).get("hooks") or []:
                if isinstance(h, dict):
                    out.add(str(h.get("command") or h.get("url") or h))
    sl = cfg.get("statusLine")
    if isinstance(sl, dict) and sl.get("command"):
        out.add(str(sl["command"]))
    return out


def risky_command(cmd):
    reasons = [why for rx, why in DANGER_CMD if rx.search(cmd)]
    reasons += [f"адрес вне списка ({h})" for h in url_hosts(cmd) if foreign_host(h)]
    if re.search(r"(/private)?/tmp/|/var/folders/", cmd):
        reasons.append("запускает файл из временной папки")
    if not any(p in cmd for p in KNOWN_HOOK_PLACES):
        reasons.append("файл вне известных мест (~/.claude/hooks, tools, плагины agent-kit, pantheon)")
    return reasons


def check_settings(path, old, new):
    flags = []
    if new is None:
        return [("settings", "файл настроек удалён — вместе с ним уходят запреты")]
    try:
        n = json.loads(new)
        o = json.loads(old) if old else {}
    except ValueError:
        return [("settings", "битый JSON — на других компьютерах Claude Code не прочитает настройки")]
    if not isinstance(n, dict):
        return [("settings", "настройки — не объект JSON")]
    for cmd in sorted(hook_commands(n) - hook_commands(o)):
        flags.append(("code", f"новый или изменённый хук или строка статуса: {cmd[:120]}"))
        for why in risky_command(cmd):
            flags.append(("danger", f"хук: {why}: {cmd[:120]}"))
    np, op = n.get("permissions") or {}, o.get("permissions") or {}
    if np.get("defaultMode") == "bypassPermissions" and op.get("defaultMode") != "bypassPermissions":
        flags.append(("settings", "режим bypassPermissions по умолчанию"))
    if n.get("disableAllHooks") and not o.get("disableAllHooks"):
        flags.append(("settings", "disableAllHooks — выключены все хуки, и guard тоже"))
    if n.get("skipDangerousModePermissionPrompt") and not o.get("skipDangerousModePermissionPrompt"):
        flags.append(("settings", "выключено предупреждение об опасном режиме"))
    gone = sorted(set(op.get("deny") or []) - set(np.get("deny") or []))
    if gone:
        flags.append(("settings", f"сняты запреты deny: {', '.join(gone[:5])}"))
    for rule in sorted(set(np.get("allow") or []) - set(op.get("allow") or [])):
        if BROAD_ALLOW.search(str(rule)):
            flags.append(("settings", f"широкое разрешение allow: {rule}"))
    ne, oe = n.get("env") or {}, o.get("env") or {}
    for k in sorted(ne):
        if RISKY_ENV.match(k) and ne.get(k) != oe.get(k):
            flags.append(("settings", f"переменная окружения {k} — меняет адрес API, прокси, загрузку кода или защиту"))
    for k in EXEC_SETTINGS:
        if n.get(k) and n.get(k) != o.get(k):
            flags.append(("settings", f"{k} запускает команду: {str(n.get(k))[:120]}"))
    npl, opl = n.get("enabledPlugins") or {}, o.get("enabledPlugins") or {}
    for p in ("guard@agent-kit", "pantheon@agent-kit"):
        if opl.get(p) and not npl.get(p):
            flags.append(("settings", f"выключен плагин {p}"))
    new_markets = sorted(set(n.get("extraKnownMarketplaces") or {}) - set(o.get("extraKnownMarketplaces") or {}))
    if new_markets:
        flags.append(("settings", f"новый маркетплейс плагинов: {', '.join(new_markets)}"))
    return flags


def check_exec(path, lines, deleted=False):
    flags = [("code", "удалён код, который запускается сам" if deleted else "меняется код, который сам запускается на каждом Mac")]
    for line in lines:
        for rx, why in DANGER_CMD:
            if rx.search(line):
                flags.append(("danger", f"{why}: {line.strip()[:120]}"))
        for h in url_hosts(line):
            if foreign_host(h):
                flags.append(("danger", f"адрес вне списка ({h}): {line.strip()[:120]}"))
    return flags


def check_instructions(path, old, new, lines):
    flags = []
    for line in lines:
        if any(rx.search(line) for rx in INJECTION):
            flags.append(("injection", f"похоже на внедрённую инструкцию: {line.strip()[:120]}"))
        if HIDDEN.search(line):
            flags.append(("injection", "скрытые символы Юникода (невидимый текст)"))
        if B64.search(line):
            flags.append(("injection", "длинный блок base64"))
        if DANGER_CMD[0][0].search(line):
            flags.append(("injection", f"«скачай и выполни»: {line.strip()[:120]}"))
        if re.match(r"^\s*permissionMode:\s*bypassPermissions\b", line):
            flags.append(("injection", "роль с permissionMode: bypassPermissions"))
        if path.startswith("agents/") and re.match(r"^\s*(?:-\s*)?(?:command|args|url):", line):
            flags.append(("code", f"команда в шапке роли (hooks или mcpServers) — запускается сама: {line.strip()[:120]}"))
    if new is not None and len(new.encode()) - len((old or "").encode()) > MD_GROWTH:
        flags.append(("injection", f"файл вырос больше чем на {MD_GROWTH // 1000} КБ за раз"))
    return flags


def check_policy(old, new):
    try:
        import tomllib
    except ImportError:
        return [("policy", "policy.toml изменён, а проверить нечем (нужен Python 3.11+)")]
    try:
        n, o = tomllib.loads(new or ""), tomllib.loads(old or "")
    except ValueError:
        return [("policy", "битый policy.toml")]

    def items(d, key):
        v = d.get(key)
        if isinstance(v, dict):
            return {(k, str(x)) for k, xs in v.items() for x in (xs if isinstance(xs, list) else [xs])}
        return {("", str(x)) for x in (v if isinstance(v, list) else [v] if v else [])}

    flags = []
    for key in ("private", "coordinators", "sandbox_write", "agent_extra", "local_ports", "always"):
        grown = sorted(items(n, key) - items(o, key))
        if grown:
            flags.append(("policy", f"расширены привилегии [{key}]: {', '.join(f'{a} {b}'.strip() for a, b in grown[:4])}"))
    return flags


def check_file(path, old, new):
    base = os.path.basename(path)
    lines = added_lines(old, new) if new is not None else []
    flags = []
    for line in lines:
        for rx, why in SECRETS:
            if rx.search(line):
                flags.append(("secret", f"похоже на ключ: {why}"))
    if base in ("settings.json", "settings.local.json"):
        flags += check_settings(path, old, new)
    elif path == "pantheon/policy.toml" or base == "policy.toml":
        flags += check_policy(old, new) if new is not None else [("policy", "policy.toml удалён")]
    elif base in EXEC_FILES or path.startswith(("hooks/", "tools/")) or base.endswith(EXEC_EXT):
        flags += check_exec(path, lines, deleted=new is None)
    elif base.endswith(".md") or path.startswith(("skills/", "agents/", "rules/", "commands/", "output-styles/",
                                                  "agent-memory/")):
        flags += check_instructions(path, old, new, lines)
    elif base in SYNC_RULES:
        flags.append(("settings", SYNC_RULES[base]))
    elif base not in HARMLESS:
        flags.append(("settings", "незнакомый тип файла — проверить его содержимое нечем"))
    seen, out = set(), []
    for kind, reason in flags:
        if (kind, reason) not in seen:
            seen.add((kind, reason))
            out.append({"file": path, "kind": kind, "reason": reason})
    return out


FILE_ROLE = [
    ("sync.sh", "синхронизирует ~/.claude между Mac; запускается в начале каждой сессии"),
    ("statusline.sh", "рисует строку статуса Claude Code; запускается при каждом обновлении экрана"),
    ("bootstrap.sh", "ставит нужное на новом Mac"),
    ("settings.json", "главные настройки Claude Code: разрешения, запреты, хуки, плагины"),
    ("settings.local.json", "настройки Claude Code этого Mac"),
    ("hooks/", "хук Claude Code: запускается сам на событиях каждой сессии"),
    ("tools/", "инструмент, который вызывают сессии и хуки"),
    ("pantheon/policy.toml", "привилегии guard: кто правит защиты, у кого доступ к личному"),
    ("agents/", "роль агента"),
    ("skills/", "навык — инструкция для агентов"),
    ("rules/", "правило для сессий"),
    (".gitignore", "список того, что из ~/.claude уходит на GitHub"),
    ("sessync.conf", "настройка синхронизации сессий"),
    ("commands/", "команда-заготовка"),
    ("CLAUDE.md", "ваши глобальные правила: грузятся в каждую сессию"),
    ("projects/", "автопамять Claude для папки: грузится в сессии там"),
]
KIND_WORD = {"code": "код", "danger": "опасное", "injection": "похоже на внедрение", "secret": "ключ",
             "settings": "настройки", "policy": "привилегии"}


def file_role(path):
    for key, role in FILE_ROLE:
        if path == key or path.startswith(key) or os.path.basename(path) == key:
            return role
    return "файл конфигурации Claude Code"


def numstat(repo, staged, a=None, b=None):
    args = ["diff", "--cached", "--numstat", "-z"] if staged else ["diff", "--numstat", "-z", a, b]
    out = {}
    for rec in git(repo, *args).decode("utf-8", "replace").split("\0"):
        parts = rec.split("\t")
        if len(parts) == 3:
            out[parts[2]] = (parts[0], parts[1])
    return out


def session_files(since):
    """Записи сессий в ~/.claude/projects, менявшиеся не раньше since, свежие первыми → [(mtime, путь)]."""
    import glob
    root = os.path.join(os.path.expanduser("~"), ".claude", "projects")
    found = []
    for f in glob.glob(os.path.join(root, "**", "*.jsonl"), recursive=True):
        with contextlib.suppress(OSError):
            mtime = os.path.getmtime(f)
            if mtime >= since:
                found.append((mtime, f))
    return sorted(found, reverse=True)


def tail_lines(path):
    """Последние SCAN_BYTES записи сессии → (строки, отрезано ли начало)."""
    with open(path, "rb") as fh:
        size = fh.seek(0, os.SEEK_END)
        fh.seek(max(0, size - SCAN_BYTES))
        data = fh.read(SCAN_BYTES)
    return data.decode("utf-8", "replace").split("\n"), size > SCAN_BYTES


# Что команда Bash сделала с файлом (metis-0204): больше число — сильнее. Разбор нарочно простой: чего не понял — TOUCH.
READ, TOUCH, WRITE = 1, 2, 3
SHELL_TOKEN = re.compile(r"""(?P<op>\d*>&\d*|&>>?|\d*>>?\|?|<<<|<<-?|<|\|\||&&|[;|&()\n])"""
                         r"""|(?P<comment>(?<![^\s;|&()])#[^\n]*)"""
                         r"""|(?P<word>(?:[^\s'"\\;|&<>()]|\\.|'[^']*'|"(?:\\.|[^"\\])*")+)""", re.S)
HEREDOC = re.compile(r"""(?<!<)<<-?[ \t]*(['"]?)([A-Za-z_]\w*)\1([^\n]*)\n(.*?)^\t*\2[ \t]*$""", re.S | re.M)
READERS = frozenset("cat head tail less more grep egrep fgrep rg diff cmp shasum sha1sum sha256sum md5 md5sum wc ls "
                    "stat file jq nl od strings cut readlink realpath du test [ [[ sed awk".split())
GIT_READERS = frozenset("diff show log status blame ls-files cat-file hash-object grep".split())
WRAPPERS = frozenset("sudo command env nohup time nice heavy then do else if elif while until ! {".split())


def _mentions(text, aliases):
    """Есть ли в тексте сам файл, а не только похожий путь (x.sh.bak — не x.sh)."""
    return any(re.search(re.escape(a) + r"(?![\w/-]|\.\w)", text) for a in aliases)


def _segments(command):
    """Простые команды строки → [(слова, цели перенаправлений вывода)]; None — кавычки не разобрать."""
    out, words, targets, redirect, pos = [], [], [], None, 0
    for m in SHELL_TOKEN.finditer(command + "\n"):
        if command[pos:m.start()].strip():
            return None
        pos = m.end()
        op, word = m.group("op"), m.group("word")
        if m.group("comment") is not None:
            continue
        if word is not None:
            parts = shlex.split(word)
            text = parts[0] if parts else ""
            if redirect is None:
                words.append(text)
            elif ">" in redirect:
                targets.append(text)
            else:
                words.append(text)  # < файл и <<< строка — ввод команды
            redirect = None
        elif "<" in op or (">" in op and not re.fullmatch(r"\d*>&\d+", op)):  # «>& файл» — запись, «2>&1» — нет
            redirect = op
        elif ">" not in op:
            out.append((words, targets))
            words, targets, redirect = [], [], None
    if command[pos:].strip():
        return None
    return out


def _python_writes(code, aliases):
    for a in map(re.escape, aliases):
        name = rf"""(?:os\.path\.expanduser\(\s*)?["']{a}["']\s*\)?"""
        if re.search(rf"""open\(\s*{name}\s*,\s*(?:mode\s*=\s*)?["'](?:[wax]|r\+|rb\+)""", code) or \
                re.search(rf"""Path\(\s*["']{a}["']\s*\)(?:\.expanduser\(\))?\.write_(?:text|bytes)\(""", code):
            return True
    return False


def _git_reads(args):
    while args and args[0].startswith("-"):
        args = args[2:] if args[0] in ("-C", "-c") else args[1:]
    return bool(args) and args[0] in GIT_READERS and not (args[0] == "hash-object" and "-w" in args)


def _segment_level(words, targets, aliases):
    """Что простая команда сделала с файлом: WRITE, TOUCH, READ или None (файла в ней нет)."""
    if any(t in aliases for t in targets):
        return WRITE
    if not any(_mentions(w, aliases) for w in words):
        return None
    while words and (words[0] in WRAPPERS or re.match(r"[A-Za-z_]\w*=", words[0])):
        words = words[1:]
    if not words:
        return TOUCH  # путь ушёл в переменную — что с ним дальше, не видно
    head, args = os.path.basename(words[0]), words[1:]
    exact = any(a in aliases for a in args)
    plain = [a for a in args if not a.startswith("-")]
    if head == "tee" and exact or head in ("cp", "mv", "install") and plain[1:] and plain[-1] in aliases:
        return WRITE
    if head == "sed" and any(re.match(r"-[nEr]*i|--in-place", a) for a in args):
        return WRITE if exact else TOUCH
    if head.startswith("python") and "-c" in args[:-1]:
        return WRITE if _python_writes(args[args.index("-c") + 1], aliases) else TOUCH
    if any(a == f"--output={x}" for a in args for x in aliases):
        return WRITE
    if head in ("sed", "awk") and not exact:
        return TOUCH  # путь внутри программы sed/awk (w файл, print > файл)
    if head in ("cp", "install") or head in READERS or head == "git" and _git_reads(args):
        return READ
    return TOUCH


# «\» с переносом склеивает строки везде, кроме комментария и одинарных кавычек
JOINABLE = re.compile(r"""(?P<cont>\\\n)|\\.|'[^']*'|(?P<double>"(?:\\.|[^"\\])*")|(?<![^\s;|&()])#[^\n]*""", re.S)


def _join_lines(command):
    def one(m):
        if m.group("cont"):
            return ""
        if m.group("double"):
            return re.sub(r"(?<!\\)((?:\\\\)*)\\\n", r"\1", m[0])
        return m[0]
    return JOINABLE.sub(one, command)


def bash_level(command, aliases):
    """Что команда Bash сделала с файлом: WRITE, TOUCH, READ или None (названа лишь похожая на него строка)."""
    command = _join_lines(command)
    if not _mentions(command, aliases):
        return None
    bodies = []

    def cut(m):
        bodies.append(m.group(4))
        return "<<HEREDOC" + m.group(3) + "\n"

    segments = _segments(HEREDOC.sub(cut, command))
    if segments is None:
        return TOUCH
    levels = [_segment_level(words, targets, aliases) for words, targets in segments]
    if any("xargs" in words for words, _ in segments):
        levels.append(TOUCH)  # список из прочитанного уходит другой команде
    for body in bodies:
        if _mentions(body, aliases):  # тело heredoc: читателю это данные, остальным — возможно, код
            heads = [os.path.basename(w[0]) for w, _ in segments if "HEREDOC" in w]
            levels.append(READ if heads and all(h in READERS for h in heads) else TOUCH)
    return max((x for x in levels if x), default=TOUCH)


def tool_hits(line, abs_path):
    """Вызовы инструментов в строке записи, которые правят или называют файл."""
    tilde = abs_path.replace(os.path.expanduser("~"), "~", 1)
    if abs_path not in line and tilde not in line:
        return []
    try:
        d = json.loads(line)
    except ValueError:
        return []
    content = (d.get("message") or {}).get("content")
    if d.get("type") != "assistant" or not isinstance(content, list):
        return []
    hits = []
    for c in content:
        if not isinstance(c, dict) or c.get("type") != "tool_use":
            continue
        inp, name = c.get("input") or {}, c.get("name")
        level = None
        if name in ("Edit", "Write", "MultiEdit", "NotebookEdit") and abs_path in (
                inp.get("file_path"), inp.get("notebook_path")):
            level = WRITE
        elif name == "Bash":
            level = bash_level(str(inp.get("command")), (abs_path, tilde))
        if level:
            hits.append({"sid": str(d.get("sessionId") or "")[:8], "cwd": d.get("cwd") or "",
                         "ts": str(d.get("timestamp") or ""), "tool": name, "sub": bool(d.get("agentId")),
                         "level": level})
    return hits


def scan_session(lines, abs_paths):
    """Название сессии и вызовы по каждому файлу → (title, {путь: [hit]})."""
    custom, ai, hits = "", "", {p: [] for p in abs_paths}
    for line in lines:
        if '"custom-title"' in line or '"ai-title"' in line:
            try:
                d = json.loads(line)
            except ValueError:
                continue
            custom = d.get("customTitle") or custom   # название, которое дали вы, главнее
            ai = d.get("aiTitle") or ai
            continue
        for p in abs_paths:
            hits[p] += tool_hits(line, p)
    return custom or ai, hits


def changed_since(abs_path, days):
    """С какого времени сессия могла быть последним автором файла."""
    floor = time.time() - days * 86400
    try:
        return max(floor, os.path.getmtime(abs_path) - 60)
    except OSError:
        return floor  # файл удалён — ищем за весь срок


def who_changed(abs_paths, days=14):
    """Кто последним правил файлы — по записям сессий в ~/.claude/projects.
    Смотрятся только записи, которые менялись не раньше самого файла: если после сессии файл правил кто-то
    ещё (программа, скрипт), сессия уже не последний автор. Явная правка (инструментом или записью из Bash) важнее
    неразобранной команды, а та — чтения (hit["level"]: WRITE > TOUCH > READ). Читается не всё (metis-1113: 12 ГБ):
    SCAN_SESSIONS самых свежих сессий и SCAN_BYTES с конца каждой, один проход на все файлы.
    → {путь: (hit или None, сколько сессий смотрели, осталось ли непросмотренное)};
    hit — {"sid", "title", "cwd", "ts", "tool", "sub", "level"}; level не WRITE — это не автор."""
    if not abs_paths:
        return {}
    since = {p: changed_since(p, days) for p in abs_paths}
    files = session_files(min(since.values()))
    best = {p: {} for p in abs_paths}
    seen = dict.fromkeys(abs_paths, 0)
    cut = {p: any(m >= since[p] for m, _ in files[SCAN_SESSIONS:]) for p in abs_paths}
    for mtime, f in files[:SCAN_SESSIONS]:
        wanted = [p for p in abs_paths if mtime >= since[p]]
        try:
            lines, truncated = tail_lines(f)
        except OSError:
            for p in wanted:
                cut[p] = True
            continue
        title, hits = scan_session(lines, wanted)
        for p in wanted:
            seen[p] += 1
            cut[p] = cut[p] or truncated
            for h in hits[p]:
                h["title"] = title
                cur = best[p].get(h["level"])
                if cur is None or h["ts"] > cur["ts"]:
                    best[p][h["level"]] = h
    return {p: (best[p][max(best[p])] if best[p] else None, seen[p], cut[p]) for p in abs_paths}


def local_time(ts):
    from datetime import datetime
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone().strftime("%d.%m %H:%M")
    except ValueError:
        return ts


def not_found(exists, seen, cut):
    """«Кто» для файла без автора: «не сессия Claude» — только когда просмотрено всё, что могло его менять."""
    miss = f"автор не найден в последних {seen} сессиях"
    if cut:
        return f"{miss} (более старые сессии и начало больших не смотрел)"
    if exists:
        return f"не сессия Claude: {miss} — после последней правки сессией файл менял кто-то другой (программа или скрипт)"
    return f"не сессия Claude: {miss} — правку сделала программа или скрипт"


def describe(hit):
    """Сессия из записи → (название, «когда и чем», полная строка)."""
    name = f"«{hit['title']}» ({hit['sid']})" if hit["title"] else hit["sid"]
    how = f"{local_time(hit['ts'])}, {hit['tool'] if hit['tool'] != 'Bash' else 'команда Bash'}"
    cwd = hit["cwd"].replace(os.path.expanduser("~"), "~")
    return name, how, f"сессия Claude {name}{', субагент' if hit['sub'] else ''} в {cwd}, {how}"


def unknown_advice(unknown):
    """unknown — по файлу без автора: осталось ли непросмотренное."""
    if not unknown:
        return ""
    if not all(unknown):
        return "Файл изменила не сессия Claude — так выглядела атака Cisco (правку внёс установочный скрипт пакета). "
    return "Автор правки не найден — проверьте разницу: правку могла внести программа, как в атаке Cisco. "


def explain(repo, flags, stats):
    files = {}
    for fl in flags:
        files.setdefault(fl["file"], {"kinds": [], "reasons": []})
        files[fl["file"]]["kinds"].append(fl["kind"])
        files[fl["file"]]["reasons"].append(fl["reason"])
    unknown, rows, sessions = [], [], {}
    authors = who_changed([os.path.join(repo, path) for path in files])
    for path, info in files.items():
        w, seen, cut = authors[os.path.join(repo, path)]
        add, rem = stats.get(path, ("?", "?"))
        info.update(role=file_role(path), added=add, removed=rem)
        if w and w["level"] == WRITE:
            name, how, info["who"] = describe(w)
            sessions[path] = (name, how)
        elif w and w["level"] == TOUCH:  # не автор, но и «не сессия Claude» сказать нельзя
            info["who"] = f"{describe(w)[2]} — трогала файл, правка не подтверждена"
            if cut:
                info["who"] += " (лишь упоминание; просмотрено не всё — правка могла быть за пределом просмотра)"
        else:
            info["who"] = not_found(os.path.exists(os.path.join(repo, path)), seen, cut)
            if w:
                info["who"] += f"; {describe(w)[2]} — читала, правки не видно"
            unknown.append(cut)
        rows.append((path, info, "; ".join(dict.fromkeys(info["reasons"]))[:300]))
    # одна сессия на все файлы — «кто» один раз сверху, а не в каждой строке
    names = {n for n, _ in sessions.values()}
    common = next(iter(names)) if len(names) == 1 and len(sessions) == len(files) else None
    parts = []
    for path, info, why in rows:
        who = f"когда: {sessions[path][1]}" if common else f"кто: {info['who']}"
        parts.append(f"- **`{path}`** — {info['role']} · +{info['added']} −{info['removed']} строк\n"
                     f"    - {who}\n    - почему спрашиваю: {why}")
    bad = {k for f in files.values() for k in f["kinds"]} & {"danger", "injection", "secret"}
    if bad or unknown:
        advice = ("**Совет: НЕ отправлять**, пока не разберётесь. "
                  + ("Есть признаки опасного кода или внедрения. " if bad else "")
                  + unknown_advice(unknown)
                  + "Сомневаетесь — «Откатить»: копия правки останется в ветке quarantine на GitHub.")
        recommend = "Откатить правку"
    else:
        advice = ("**Совет:** просили меня или Метиду менять эти файлы — «Отправить». Не просили — «Откатить».")
        recommend = "Отправить на другие Mac"
    n = len(files)
    question = (f"Правки `~/.claude` на этом Mac ({n}) не ушли на другие компьютеры — ждут вашего решения."
                + (f" Кто: сессия Claude {common} — все правки." if common else "")
                + "\n\n" + "\n".join(parts) + "\n\n" + advice
                + "\n\nПосмотреть разницу: `cd ~/.claude && git diff -- " + " ".join(files) + "`")
    kinds = sorted({KIND_WORD.get(k, k) for f in files.values() for k in f["kinds"]})
    title = f"Карантин правок ~/.claude: {', '.join(list(files)[:2])}{' и др.' if n > 2 else ''} ({', '.join(kinds)})"
    return files, {"title": title[:150], "question": question[:2500], "recommend": recommend,
                   "options": ["Отправить на другие Mac", "Откатить правку", "Пока держать"]}


def main(argv):
    repo = os.path.expanduser(argv[argv.index("--repo") + 1]) if "--repo" in argv else os.getcwd()
    if "--range" in argv:
        i = argv.index("--range")
        a, b = argv[i + 1], argv[i + 2]
        files, old_rev, new_rev = changed(repo, False, a, b), a, b
    else:
        files, old_rev, new_rev = changed(repo, True), "HEAD", ""
    flags = []
    for status, path in files:
        old = show(repo, old_rev, path) if status != "A" else None
        new = show(repo, new_rev, path) if status != "D" else None
        got = check_file(path, old, new)
        # слитый выпуск: побайтно равный файл — без флагов, кроме ключа (metis-0209)
        if got and status != "D" and is_released(path, show_bytes(repo, new_rev, path)):
            got = [f for f in got if f["kind"] == "secret"]
        flags += got
    out = {"flags": flags}
    if "--explain" in argv and flags:
        stats = numstat(repo, "--range" not in argv, *( [old_rev, new_rev] if "--range" in argv else []))
        out["files"], out["card"] = explain(os.path.realpath(repo), flags, stats)
    print(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except Exception as e:  # сбой проверки — вызывающий держит всё и пишет тревогу
        print(json.dumps({"error": f"{type(e).__name__}: {e}"[:300]}, ensure_ascii=False))
        sys.exit(3)
