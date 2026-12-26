#!/usr/bin/env python3
"""PostToolUse разработчика: быстрый линтер только на изменённый файл (план 23.12, В4).

Подключён в ролях dev-opus, dev-sonnet, dev-haiku (поле hooks: PostToolUse, matcher Write|Edit|MultiEdit). Нашёл
ошибки — код 2 и они в stderr: Claude Code показывает это агенту, файл уже записан. Чисто — ни слова. .py — ruff
(при конфиге ruff в проекте), .js/.ts — eslint проекта (при eslint.config.*). Только проверка, без исправлений.

Хуки идут вне песочницы, а `.venv/bin/ruff`, `node_modules/.bin/eslint` и eslint.config.js разработчик может поменять:
запуск их из хука как есть был бы выходом из песочницы (как у dev-stop-verify.py, находка 15.10). Поэтому любой
линтер идёт в своей песочнице macOS (sandbox-exec, PROFILE): без сети, без mach-служб, без записи, читает только
проект (кроме .env*, secrets/ и .git) и системные папки с рантаймами; окружение — без токенов. Нет sandbox-exec
(Linux) — линтер не запускается. Единственная запись — кэш uv, и только для uvx: ruff код проекта не исполняет.

Ссылки: запускается realpath линтера (resolve). Линтер из проекта обязан и после realpath лежать в проекте и чтения
не расширяет; папку добавляет только найденный вне проекта (PATH, uvx, node) и никогда — HOME или выше.

Всё, что мешает проверить (нет линтера или конфига, таймаут TIMEOUT, код линтера не 1, пустой stdout, сбой хука), —
молча, код 0: правке это мешать не должно. Выключатель — PANTHEON_LINT_EDIT_OFF=1.

Python 3.11+: хуки запускает hooks/python.sh.
"""
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile

ROLES = {"dev-haiku", "dev-sonnet", "dev-opus"}
JS_EXT = {".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs"}
TIMEOUT = 10
MAX_LINES = 30
MAX_CHARS = 3000
SANDBOX = "/usr/bin/sandbox-exec"
ESLINT_CONFIGS = tuple(f"eslint.config.{e}" for e in ("js", "mjs", "cjs", "ts", "mts", "cts"))
# Два запрета в PROFILE (kern.proc* и process-info*) закрывают аргументы и переменные окружения чужих процессов
# (KERN_PROCARGS2: там бывают токены). Держит только пара — поодиночке ни один (проба 27.12). Сведения о самом себе
# открыты: без них uvx падает по сигналу.
SYSTEM_READ = ("/usr", "/bin", "/System", "/Library", "/opt/homebrew", "/dev", "/private/etc", "/private/var/select",
               "/private/var/db/timezone", "/private/var/db/dyld")
PROFILE = """(version 1)
(deny default)
(allow process-fork)
(allow process-exec*)
(allow signal (target same-sandbox))
(allow sysctl-read)
(deny sysctl-read (sysctl-name-regex #"^kern\\.proc"))
(deny process-info*)
(allow process-info-pidinfo (target self))
(allow file-read-metadata)
(allow file-read* (literal "/") {read})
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


def ruff_command(root):
    """→ (начало команды, папки на чтение, это uvx) или None. Сети нет: uvx только --offline с версией из строки `ci:`."""
    local = os.path.join(root, ".venv", "bin", "ruff")
    found = local if os.path.lexists(local) else shutil.which("ruff")
    if found:
        got = resolve(found, root)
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
    got = ruff_command(root)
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


def plan_js(path, root):
    dirs = list(upwards(os.path.dirname(path), root))
    conf = next((d for d in dirs if any(os.path.isfile(os.path.join(d, n)) for n in ESLINT_CONFIGS)), None)
    bins = (os.path.join(d, "node_modules", ".bin", "eslint") for d in dirs)
    found = next((b for b in bins if os.path.lexists(b)), None)
    got = resolve(found, root) if conf and found else None
    if not got:
        return None
    return "eslint", [got[0], "--no-warn-ignored", "--", path], conf, got[1], False


def child_env(node):
    env = {k: os.environ[k] for k in ("HOME", "LANG", "LC_ALL", "TMPDIR") if k in os.environ}
    env["PATH"] = os.pathsep.join(p for p in (node, os.environ.get("PATH")) if p) or os.defpath
    return env


def confine(cmd, root, extra, uvx):
    """Команда в песочнице или None, если песочницы нет: без неё линтер не запускается."""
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

    closed = [os.path.join(root, ".git")]
    profile = PROFILE.format(read=subpaths(read, "R"), write=subpaths(write, "W"), deny=subpaths(closed, "D"))
    defines = [x for k, v in params.items() for x in ("-D", f"{k}={v}")]
    return [SANDBOX, *defines, "-p", profile, *cmd]


def run(cmd, cwd, env):
    """→ (код, начало stdout). Вывод — в файл: потомок линтера с открытой трубой не задержит хук дольше TIMEOUT."""
    with tempfile.TemporaryFile() as out:
        proc = subprocess.Popen(cmd, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=out,
                                stderr=subprocess.DEVNULL, start_new_session=True)
        try:
            code = proc.wait(timeout=TIMEOUT)
        finally:
            try:
                os.killpg(proc.pid, signal.SIGKILL)  # и по таймауту, и оставшиеся потомки
            except OSError:
                pass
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


def check(ev):
    """→ текст для агента или None."""
    if str(ev.get("agent_type") or "") not in ROLES:
        return None
    path = target(ev)
    root = git_root(path) if path else None
    if not root:
        return None
    ext = os.path.splitext(path)[1].lower()
    if ext == ".py":
        plan = plan_python(path, root)
    else:
        plan = plan_js(path, root) if ext in JS_EXT else None
    if not plan:
        return None
    name, cmd, cwd, read, uvx = plan
    node = find_node(root) if name == "eslint" else ("", [])
    if not node:
        return None
    boxed = confine(cmd, root, read + node[1], uvx)
    if not boxed:
        return None
    code, out = run(boxed, cwd, child_env(node[0]))
    if code != 1 or not out:  # 1 — найдены ошибки; сбой самого линтера — не 1 или пустой stdout
        return None
    return (f"Линтер ({name}) по {os.path.relpath(path, root)}:\n{clip(out)}\n"
            "Если правка ещё не закончена — продолжай, это не запрет.")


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
