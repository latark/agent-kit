#!/usr/bin/env python3
"""PostToolUse разработчика: быстрый линтер только на изменённый файл (план 23.12, В4).

Подключён в ролях dev-opus, dev-sonnet, dev-haiku (поле hooks: PostToolUse, matcher Write|Edit|MultiEdit). Нашёл
ошибки — код 2 и они в stderr: Claude Code показывает это агенту, файл уже записан. Чисто — ни слова. .py — ruff
(при конфиге ruff в проекте), .js/.ts — eslint проекта (при eslint.config.*), они же и .json/.css — biome проекта (при
biome.json); есть оба — идут оба, срок TIMEOUT у них общий. Только проверка, без исправлений.

Хуки идут вне песочницы, а `.venv/bin/ruff`, `node_modules/.bin/eslint` и eslint.config.js разработчик может поменять:
запуск их из хука как есть был бы выходом из песочницы (как у dev-stop-verify.py, находка 15.10). Поэтому любой
линтер идёт в своей песочнице macOS (sandbox-exec, PROFILE): без сети, без mach-служб, без записи, читает только
проект (кроме .env*, secrets/ и .git) и системные папки с рантаймами; окружение — без токенов. Нет sandbox-exec
(Linux) — линтер не запускается. Единственная запись — кэш uv, и только для uvx: ruff код проекта не исполняет.

Песочница сверяет настоящий путь: ссылка с любым именем на .env или secrets/ закрыта самим шаблоном. Обратный случай —
.env или secrets сами ссылки на файл с обычным именем — закрывает closed_links: цель такой ссылки тоже в запрете. Не
обошла проект за SCAN — линтер не запускается. Жёсткая ссылка на .env под другим именем не закрыта: у неё свой путь.

Ссылки: запускается realpath линтера (resolve). Линтер из проекта обязан и после realpath лежать в проекте и чтения
не расширяет; папку добавляет только найденный вне проекта (uvx, node) и никогда — HOME или выше.

ruff — только версии проекта: ближайшая к файлу `.venv` или закреплённая в `ci:` (через uvx); ruff из PATH другой версии находил бы
ошибки там, где у проекта чисто. Линтер не уложился в TIMEOUT — в этом проекте до конца сессии он больше не
запускается (отметка slow_mark): eslint с типами на большом проекте не успевает никогда и только задерживал бы правки.

Процессы: после линтера (срок вышел или он кончил сам) гасятся все его потомки, и ушедшие из группы через setsid.
Узнаются они не по дереву (двойной fork его рвёт), а по песочнице: её нельзя сбросить, а в профиле каждого запуска
своя метка — разрешённое имя mach-службы, которой нет (sweep). Чужих процессов это не касается.

Всё, что мешает проверить (нет линтера или конфига, таймаут TIMEOUT, код линтера не 1, пустой stdout, сбой хука), —
молча, код 0: правке это мешать не должно. Выключатель — PANTHEON_LINT_EDIT_OFF=1.

Python 3.11+: хуки запускает hooks/python.sh.
"""
import ctypes
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import uuid

ROLES = {"dev-haiku", "dev-sonnet", "dev-opus"}
JS_EXT = {".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs"}
BIOME_EXT = JS_EXT | {".mts", ".cts", ".json", ".jsonc", ".css"}
TIMEOUT = 10  # на все линтеры файла вместе
SCAN = 3
SWEEP = 1
SCAN_SKIP = {".git", "node_modules", ".venv"}  # чужие пакеты: своих .env там не держат, а файлов — десятки тысяч
MARK_DAYS = 7
MAX_LINES = 30
MAX_CHARS = 3000
SANDBOX = "/usr/bin/sandbox-exec"
ESLINT_CONFIGS = tuple(f"eslint.config.{e}" for e in ("js", "mjs", "cjs", "ts", "mts", "cts"))
BIOME_CONFIGS = ("biome.json", "biome.jsonc", ".biome.json", ".biome.jsonc")
# github — единственный вывод, где ошибки идут в stdout (проба на 2.4.14), а сбой и плохой конфиг оставляют его пустым
BIOME_ARGS = ("lint", "--colors=off", "--no-errors-on-unmatched", "--files-ignore-unknown=true", "--reporter=github")
# Два запрета в PROFILE (kern.proc* и process-info*) закрывают аргументы и переменные окружения чужих процессов
# (KERN_PROCARGS2: там бывают токены). Держит только пара — поодиночке ни один (проба 27.12). Сведения о самом себе
# открыты: без них uvx падает по сигналу.
SYSTEM_READ = ("/usr", "/bin", "/System", "/Library", "/opt/homebrew", "/dev/fd", "/private/etc", "/private/var/select",
               "/private/var/db/timezone", "/private/var/db/dyld")
# из /dev — только безобидное: терминал владельца (/dev/ttys*) дал бы коду проекта читать его ввод
DEV_READ = " ".join(f'(literal "/dev/{n}")' for n in ("null", "zero", "random", "urandom", "dtracehelper"))
PROFILE = """(version 1)
(deny default)
(allow process-fork)
(allow process-exec*)
(allow signal (target same-sandbox))
(allow sysctl-read)
(deny sysctl-read (sysctl-name-regex #"^kern\\.proc"))
(deny process-info*)
(allow process-info-pidinfo (target self))
(allow mach-lookup (global-name "{marker}"))
(allow file-read-metadata)
(allow file-read* (literal "/") {dev} {read})
(allow file-write* (literal "/dev/null") {write})
(deny file-read* (regex #"/\\.env[^/]*$") (regex #"/secrets(/|$)") {deny})
"""


def upwards(start, root):
    """Папки от start вверх до root включительно."""
    d = start
    while True:
        yield d
        if d == root or os.path.dirname(d) == d:
            return
        d = os.path.dirname(d)


def holds_home(d):
    """d — это HOME или папка над ним: открыть такую на чтение нельзя."""
    home = os.path.realpath(os.path.expanduser("~"))
    return (home + os.sep).startswith(d.rstrip(os.sep) + os.sep)


def git_root(path):
    """Корень git-репозитория файла (папка с .git) или None. Репозиторий в HOME или выше не берётся: песочница
    открыла бы линтеру на чтение весь HOME. path — уже realpath, значит и корень тоже."""
    d = os.path.dirname(path)
    while os.path.dirname(d) != d:
        if os.path.exists(os.path.join(d, ".git")):
            return None if holds_home(d) else d
        d = os.path.dirname(d)
    return None


def under(path, root):
    """path лежит в root по любой записи пути: ссылки и регистр букв разрешает samefile."""
    d = os.path.dirname(path)
    while os.path.dirname(d) != d:
        try:
            if os.path.samefile(d, root):
                return True
        except OSError:
            pass
        d = os.path.dirname(d)
    return False


def resolve(found, root):
    """Найденный исполняемый файл → (realpath, какие папки добавить в чтение) или None — не запускать.
    Из проекта (найден в root, в том числе через PATH, или ведёт в root) — только если и realpath в root; чтения не
    добавляет. Иначе ссылка .venv/bin/ruff или node_modules/.bin/eslint наружу открыла бы песочнице чужую папку."""
    found = os.path.abspath(found)
    exe = os.path.realpath(found)
    if not (os.path.isfile(exe) and os.access(exe, os.X_OK)):
        return None
    if under(found, root) or under(exe, root):
        return (exe, []) if exe.startswith(root + os.sep) else None
    folder = os.path.dirname(exe)
    return None if holds_home(folder) else (exe, [folder])


def read_text(path):
    if not os.path.isfile(path):  # открытие FIFO ждало бы пишущего до срока хука
        return ""
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            return fh.read(200_000)
    except OSError:
        return ""


def has_ruff_config(path, root):
    for d in upwards(os.path.dirname(path), root):
        if any(os.path.isfile(os.path.join(d, n)) for n in ("ruff.toml", ".ruff.toml")):
            return True
        if re.search(r"^\[tool\.ruff\b", read_text(os.path.join(d, "pyproject.toml")), re.M):
            return True
    return False


def nearest(path, root, *name):
    """Ближайший к файлу name (части пути) в папках от него до root или None; битая ссылка тоже находка."""
    found = (os.path.join(d, *name) for d in upwards(os.path.dirname(path), root))
    return next((f for f in found if os.path.lexists(f)), None)


def ruff_command(path, root):
    """→ (начало команды, папки на чтение, это uvx) или None. Сети нет: uvx только --offline с версией из строки `ci:`.
    .venv — ближайшая к файлу: у подпроекта своя версия ruff."""
    local = nearest(path, root, ".venv", "bin", "ruff")
    if local:
        got = resolve(local, root)
        return ([got[0]], got[1], False) if got else None
    pin = re.search(r"^ci:.*?\b(ruff@\d[\w.]*)", read_text(os.path.join(root, ".pantheon-verify")), re.M)
    uvx = shutil.which("uvx")
    # uvx из проекта не берётся: ему открыт на запись кэш uv, а через кэш код проекта попал бы в чужие запуски
    got = resolve(uvx, root) if pin and uvx and not under(os.path.abspath(uvx), root) else None
    if got and under(got[0], root):
        got = None
    return ([got[0], "--offline", pin.group(1)], got[1], True) if got else None


def plan_python(path, root):
    """→ (имя линтера, команда, cwd, папки на чтение, это uvx) или None."""
    if not has_ruff_config(path, root):
        return None
    got = ruff_command(path, root)
    if not got:
        return None
    cmd, read, uvx = got
    # --no-fix: в конфиге проекта может стоять fix = true
    cmd += ["check", "--force-exclude", "--no-fix", "--no-cache", "--output-format=concise", "--", path]
    return "ruff", cmd, root, read, uvx


def find_node(root):
    """node: из PATH, иначе свежий из nvm (у хука PATH бывает без неё) → (папка для PATH, папки на чтение) или None."""
    found = shutil.which("node")
    if not found:
        base = os.path.join(os.environ.get("NVM_DIR") or os.path.expanduser("~/.nvm"), "versions", "node")
        try:
            names = sorted(os.listdir(base), key=lambda n: [int(x) for x in re.findall(r"\d+", n)])
        except OSError:
            return "", []
        if not names:
            return "", []
        found = os.path.join(base, names[-1], "bin", "node")
    got = resolve(found, root)
    if not got:
        return None
    exe, read = got
    folder = os.path.dirname(exe)
    if read:
        read = node_read(exe)
    return folder, read


def node_read(exe):
    """Что открыть на чтение для node вне проекта: весь префикс (bin, lib) — только у отдельной установки node (nvm,
    Homebrew: рядом include/node/node_version.h). В общей папке (~/.local/bin/node) — один файл node, не ~/.local."""
    prefix = os.path.dirname(os.path.dirname(exe))
    own = (os.path.basename(exe) == "node" and os.path.isfile(os.path.join(prefix, "include", "node", "node_version.h"))
           and os.path.basename(prefix) != ".local" and not holds_home(prefix))
    return [prefix] if own else [exe]


def plan_js(path, root, name, configs, args):
    """name — eslint или biome из ближайшей node_modules, cwd — ближайшая папка с его конфигом."""
    conf = next((d for d in upwards(os.path.dirname(path), root)
                 if any(os.path.isfile(os.path.join(d, n)) for n in configs)), None)
    found = nearest(path, root, "node_modules", ".bin", name)
    got = resolve(found, root) if conf and found else None
    if not got:
        return None
    return name, [got[0], *args, "--", path], conf, got[1], False


def plans_for(path, root):
    """Линтеры файла по порядку; biome первым: он быстрый и почти не тратит общий срок."""
    ext = os.path.splitext(path)[1].lower()
    plans = []
    if ext == ".py":
        plans.append(plan_python(path, root))
    if ext in BIOME_EXT:
        plans.append(plan_js(path, root, "biome", BIOME_CONFIGS, BIOME_ARGS))
    if ext in JS_EXT:
        plans.append(plan_js(path, root, "eslint", ESLINT_CONFIGS, ("--no-warn-ignored",)))
    return [p for p in plans if p]


def clean_path(root):
    """PATH без относительных записей, корня проекта и всего, что ведёт внутрь него: uvx сам ищет python по PATH, а
    ему открыт на запись кэш uv — код проекта через кэш попал бы в чужие запуски."""
    dirs = (os.environ.get("PATH") or "").split(os.pathsep)
    return [d for d in dirs if os.path.isabs(d) and not under(os.path.join(d, "x"), root)
            and not under(os.path.join(os.path.realpath(d), "x"), root)]


def child_env(node, root):
    env = {k: os.environ[k] for k in ("HOME", "LANG", "LC_ALL", "TMPDIR") if k in os.environ}
    env["PATH"] = os.pathsep.join([node] * bool(node) + clean_path(root)) or os.defpath
    return env


def slow_mark(ev, root, name):
    """Файл-отметка «линтер name в проекте root не успевает в этой сессии» или None (сессия неизвестна). Вне проекта."""
    sid = ev.get("session_id")
    if not isinstance(sid, str) or not sid:
        return None
    state = os.environ.get("PANTHEON_STATE") or os.path.join(os.path.expanduser("~"), ".local", "state", "pantheon")
    key = hashlib.sha256("\0".join((sid, root, name)).encode()).hexdigest()[:32]
    return os.path.join(state, "lint-slow", key)


def slow_save(mark):
    """Поставить отметку и убрать отметки старше MARK_DAYS."""
    folder = os.path.dirname(mark)
    os.makedirs(folder, exist_ok=True)
    with open(mark, "w", encoding="utf-8"):
        pass
    for e in os.scandir(folder):
        if time.time() - e.stat(follow_symlinks=False).st_mtime > MARK_DAYS * 86400:
            os.unlink(e.path)


def closed_links(root, end):
    """Куда ведут ссылки .env* и secrets в проекте: их цель шаблон PROFILE по имени не узнаёт. Не успели к end —
    TimeoutExpired: запускать линтер с неполным запретом нельзя."""
    found = []
    stack = [root]
    while stack:
        if time.monotonic() > end:
            raise subprocess.TimeoutExpired("closed_links", SCAN)
        try:
            entries = list(os.scandir(stack.pop()))
        except OSError:  # не читается нам — не прочтёт и линтер
            continue
        for e in entries:
            if e.is_symlink():
                if e.name == "secrets" or e.name.startswith(".env"):
                    found.append(os.path.realpath(e.path))
            elif e.name not in SCAN_SKIP and e.is_dir(follow_symlinks=False):
                stack.append(e.path)
    return found


def confine(cmd, root, extra, uvx, marker, links=()):
    """Команда в песочнице или None, если песочницы нет: без неё линтер не запускается.
    marker — метка запуска для sweep, links — closed_links."""
    if not os.access(SANDBOX, os.X_OK):
        return None
    home = os.path.expanduser("~")
    # root и extra — уже realpath (target, resolve): второй раз не разрешаются, иначе подмена папки ссылкой между
    # проверкой и запуском открыла бы чужое; профиль сверяет настоящий путь, и подменённая папка просто не читается
    read = [*map(os.path.realpath, SYSTEM_READ), root, *extra]
    write = []
    if uvx:  # только обычные места кэша: UV_CACHE_DIR из окружения открыл бы на запись что угодно
        write = [os.path.realpath(os.path.join(home, *x)) for x in ((".cache", "uv"), (".local", "share", "uv"))]
        read += write
    params = {}

    def subpaths(paths, tag):
        out = []
        for i, p in enumerate(paths):
            params[f"{tag}{i}"] = p
            out.append(f'(subpath (param "{tag}{i}"))')
        return " ".join(out)

    # и буквальный путь, и куда он ведёт: .git и secrets бывают ссылкой на соседнюю папку проекта
    closed = [p for n in ("secrets", ".git") for p in (os.path.join(root, n), os.path.realpath(os.path.join(root, n)))]
    closed += links
    profile = PROFILE.format(marker=marker, dev=DEV_READ, read=subpaths(read, "R"), write=subpaths(write, "W"),
                             deny=subpaths(closed, "D"))
    defines = [x for k, v in params.items() for x in ("-D", f"{k}={v}")]
    return [SANDBOX, *defines, "-p", profile, *cmd]


def marked_pids(marker):
    """Процессы пользователя в песочнице с меткой marker. Имя marker.no запрещено и ей: процесс вне песочницы или в
    чужой, где разрешены все имена, метке не отвечает."""
    allowed = ctypes.CDLL("/usr/lib/libsandbox.1.dylib").sandbox_check
    allowed.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int]  # дальше — переменные аргументы
    quiet_name = 0x40000000 | 2  # SANDBOX_CHECK_NO_REPORT | SANDBOX_FILTER_GLOBAL_NAME; ответ 0 — разрешено

    def lookup(pid, name):
        return allowed(pid, b"mach-lookup", quiet_name, ctypes.c_char_p(name.encode())) == 0

    pids = (ctypes.c_int * 65536)()
    size = ctypes.CDLL("/usr/lib/libproc.dylib").proc_listpids(4, os.getuid(), pids, ctypes.sizeof(pids))  # 4 — по uid
    return [p for p in pids[:max(0, size) // ctypes.sizeof(ctypes.c_int)]
            if p > 0 and lookup(p, marker) and not lookup(p, marker + ".no")]


def sweep(marker):
    """Погасить всех, кто остался в песочнице запуска. Две пустые сверки подряд: между списком и проверкой процесс мог
    породить нового и выйти. Не дольше SWEEP; нет этих вызовов в системе — остаётся killpg."""
    if sys.platform != "darwin":
        return
    end = time.monotonic() + SWEEP
    empty = 0
    while empty < 2 and time.monotonic() < end:
        try:
            pids = marked_pids(marker)
        except (OSError, AttributeError):
            return
        empty = 0 if pids else empty + 1
        for pid in pids:
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
        if pids:
            time.sleep(0.01)


def run(cmd, cwd, env, limit, marker):
    """→ (код, начало stdout). Вывод — в файл: потомок линтера с открытой трубой не задержит хук дольше limit."""
    with tempfile.TemporaryFile() as out:
        proc = subprocess.Popen(cmd, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=out,
                                stderr=subprocess.DEVNULL, start_new_session=True)
        try:
            code = proc.wait(timeout=limit)
        finally:
            try:
                os.killpg(proc.pid, signal.SIGKILL)  # по таймауту и оставшиеся потомки группы
                proc.wait(timeout=1)  # зомби не должен попасть в сверку sweep
            except (OSError, subprocess.TimeoutExpired):
                pass
            sweep(marker)
        out.seek(0)
        return code, out.read(MAX_CHARS * 4).decode("utf-8", "replace").strip()


def clip(text):
    lines = text.splitlines()
    cut = "\n".join(lines[:MAX_LINES])[:MAX_CHARS]
    return cut if cut == "\n".join(lines) else cut + "\n… (вывод обрезан)"


def target(ev):
    """Изменённый обычный файл из события или None."""
    name = (ev.get("tool_input") or {}).get("file_path")
    if not isinstance(name, str) or not name:
        return None
    path = os.path.realpath(os.path.join(ev.get("cwd") or os.getcwd(), name))
    return path if os.path.isfile(path) else None


def run_plan(ev, root, plan, end):
    """Один линтер до срока end (time.monotonic) → его ошибки или None."""
    name, cmd, cwd, read, uvx = plan
    node = ("", []) if name == "ruff" else find_node(root)
    mark = slow_mark(ev, root, name)
    if not node or end <= time.monotonic() or (mark and os.path.exists(mark)):
        return None
    try:
        links = closed_links(root, min(end, time.monotonic() + SCAN))
        marker = "pantheon.lint." + uuid.uuid4().hex
        boxed = confine(cmd, root, read + node[1], uvx, marker, links)
        if not boxed:
            return None
        code, out = run(boxed, cwd, child_env(node[0], root), max(0, end - time.monotonic()), marker)
    except subprocess.TimeoutExpired:
        if mark:
            slow_save(mark)
        return None
    # 1 — найдены ошибки; сбой самого линтера — не 1 или пустой stdout
    return out if code == 1 and out else None


def check(ev):
    """→ текст для агента или None."""
    end = time.monotonic() + TIMEOUT
    if str(ev.get("agent_type") or "") not in ROLES:
        return None
    path = target(ev)
    root = git_root(path) if path else None
    if not root:
        return None
    found = [(plan[0], run_plan(ev, root, plan, end)) for plan in plans_for(path, root)]
    parts = [f"Линтер ({name}) по {os.path.relpath(path, root)}:\n{clip(out)}\n" for name, out in found if out]
    if not parts:
        return None
    return ("".join(parts) + "Проверен весь файл: часть ошибок могла быть и до правки, чужие не чини. "
            "Правка не закончена — продолжай, это не запрет.")


def main():
    if os.environ.get("PANTHEON_LINT_EDIT_OFF") == "1":
        return 0
    try:
        text = check(json.load(sys.stdin))
        if not text:
            return 0
        print(text, file=sys.stderr)
    except Exception:  # любой сбой хука — молча: правке он мешать не должен
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
