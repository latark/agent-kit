"""Что исполняет выкладка кроме кода сайта — поле exec ключа закрепления deploy (metis-0861). Только stdlib.

digest(tree, script, blob) → (sha256, None) или (None, причина). None — закрепление не даётся: каждая выкладка
этого коммита идёт с пальцем владельца, как раньше. tree — вывод `git ls-tree -r -z --full-tree <коммит>`, script —
байты deploy.sh, blob(sha) → байты объекта.

В хеш входят строки «путь, режим, тип, объект» (сменился любой файл — снова палец):
  - EXEC_NAMES и конфиги сборки (CONFIG_RE) в любой папке: манифесты и lockfile (lifecycle-скрипты workspace при
    установке зависимостей), Makefile, justfile, Taskfile, build.sh, Dockerfile, vite/next/astro… .config.*;
  - всё под .yarn/releases/ и .yarn/plugins/, цели yarnPath и plugins[].path из .yarnrc.yml (yarn-path из .yarnrc);
  - файлы, которые deploy.sh и скрипты установки package.json (INSTALL_HOOKS) называют путём, — по хвосту пути
    (после cd путь не от корня — берём с запасом), пути с «..» — от папки файла; названная папка — все её файлы;
  - транзитивно: каждый такой файл разбирается так же (_check и tokens), что он называет — тоже в ключ, до MAX_DEPTH
    звеньев; посещённые не разбираются второй раз;
  - ссылки (120000) разрешаются внутри дерева, в хеш идут и ссылка, и цель.
Закрепление не даётся (при сомнении — палец): в deploy.sh или в скрипте установки есть подстановка ($ в пути, $( ),
обратные кавычки, $ в начале команды), source, «.», eval, `sh -c`, `node -e` и подобное; ссылка наружу дерева,
абсолютная, битая или по кругу; названный файл не текст, подмодуль, сам непрозрачен или цепочка глубже
MAX_DEPTH; объект не прочитать; yarnPath или plugins[].path с $, абсолютный, вне дерева или не найден;
package.json не JSON или скрипт установки не строка.

Исходники сайта в хеш не входят — это осознанная граница: в main они попадают только через шлюз слияния (ревью и
тесты), а закрепление держит то, как выкладка исполняется. Иначе любой коммит требовал бы пальца.
Разбор — по путям, не по семантике языка: import/require без расширения, пакеты рабочей области, цели make и
скрипты `npm run` по ссылке не раскрываются. Это тот же класс, что исходники: код из main, прошедший шлюз; палец
на каждую выкладку его тоже не проверяет — он лишь подтверждает присутствие владельца (решение 29.11, sb-gates-2).
"""
import hashlib
import json
import posixpath
import re

EXEC_NAMES = frozenset((
    "package.json", "package-lock.json", "npm-shrinkwrap.json", "pnpm-lock.yaml", "pnpm-workspace.yaml",
    ".pnpmfile.cjs", "yarn.lock", ".yarnrc", ".yarnrc.yml", ".npmrc", "bun.lock", "bun.lockb", "bunfig.toml",
    ".gitmodules", ".nvmrc", ".node-version", ".tool-versions", "turbo.json", "nx.json",
    "Makefile", "makefile", "GNUmakefile", "justfile", "Justfile", ".justfile", "Taskfile.yml", "Taskfile.yaml",
    "taskfile.yml", "build.sh", "Dockerfile", "Containerfile", "docker-compose.yml", "compose.yml"))
CONFIG_RE = re.compile(r"(?:vite|vitest|next|astro|svelte|nuxt|remix|webpack|rollup|esbuild|postcss|tailwind|"
                       r"babel|eleventy|gatsby|docusaurus|tsup)\.config\.[A-Za-z0-9]+$")
INSTALL_HOOKS = ("preinstall", "install", "postinstall", "preprepare", "prepare", "postprepare", "prepublish")
MAX_DEPTH = 3   # звеньев «файл называет файл» от deploy.sh и скриптов установки
TOKEN_RE = re.compile(r"[A-Za-z0-9_.@/+-]+")
_CMD = r"(?:^|[;&|(\n{]|&&|\|\||\bthen|\bdo|\belse)\s*"
OPAQUE = (
    (re.compile(_CMD + r"(?:source|eval|\.)(?:\s|$)", re.M), "source, «.» или eval"),
    (re.compile(r"\b(?:ba|z|da|k)?sh[ \t]+(?:-[^\s;&|]+[ \t]+)*-[A-Za-z]*c\b"), "sh -c"),
    (re.compile(r"\b(?:node|nodejs|python[0-9.]*|perl|ruby|deno|bun|php)[ \t]+(?:[^\s;&|]+[ \t]+)*?"
                r"-(?:e|c|p|r|-eval|-print)\b"), "код строкой (-e, -c)"),
    (re.compile(r"\$\(|`"), "подстановка команды"),
    (re.compile(_CMD + r"[\"']?\$", re.M), "$ в начале команды"),
)


def opaque(text):
    """Причина, по которой команды не разобрать до файлов, или None."""
    for rx, why in OPAQUE:
        if rx.search(text):
            return why
    for w in text.split():
        if "$" in w and "/" in w:
            return f"$ в пути ({w[:40]})"
    return None


def tokens(text):
    out = set()
    for t in TOKEN_RE.findall(text):
        while t.startswith("./"):
            t = t[2:]
        t = t.rstrip("/")
        if t and t != "." and not t.startswith("/") and set(t.split("/")) != {".."}:   # «cd ../..» — не файл
            out.add(t)
    return out


class Opaque(Exception):
    pass


class Tree:
    def __init__(self, raw, blob):
        self.ents, self.blob, self.rows, self.scanned = {}, blob, {}, set()
        for ent in raw.split(b"\0"):
            if b"\t" not in ent:
                continue
            meta, path = ent.split(b"\t", 1)
            f = meta.decode("ascii", "replace").split()
            if len(f) == 3:
                self.ents[path.decode("utf-8", "surrogateescape")] = tuple(f)

    def add(self, path, chain=()):
        """Файл (или папку целиком) — в хеш; ссылку — вместе с целью внутри дерева. chain — ссылки, через которые
        сюда пришли: снова одна из них — петля. → файлы, до которых дошли (цели ссылок вместо ссылок)."""
        if path in chain:
            raise Opaque(f"ссылка {path}: петля")
        ent = self.ents.get(path)
        if ent is None:
            under = [p for p in self.ents if p.startswith(path + "/")]
            if not under:
                raise Opaque(f"{path}: нет в коммите")
            return [q for p in under for q in self.add(p, chain)]
        self.rows[path] = f"{path}\0{' '.join(ent)}\n"
        if ent[0] == "120000":
            target = self.blob(ent[2]).decode("utf-8", "surrogateescape")
            if target.startswith("/"):
                raise Opaque(f"ссылка {path} → абсолютный путь")
            real = posixpath.normpath(posixpath.join(posixpath.dirname(path), target))
            if real == ".." or real.startswith("../") or real == ".":
                raise Opaque(f"ссылка {path} → вне дерева")
            return self.add(real, (*chain, path))
        return [path]

    def named(self, toks, base="", depth=1):
        """Пути, которые называют токены: по хвосту (после cd путь не от корня); с «..» — от base (папка файла или
        корень), наружу дерева — не разобрать. Папка — все её файлы. Каждый дошедший файл разбирается так же
        (scan): что он называет, тоже в ключ, — до MAX_DEPTH звеньев от deploy.sh, глубже — не разобрать."""
        want = set()
        for t in toks:
            if ".." in t.split("/"):
                t = posixpath.normpath(posixpath.join(base, t))
                if t == ".." or t.startswith("../"):
                    raise Opaque(f"путь {t[:40]} вне дерева")
            want.add(t)
        leaves = []
        for p in list(self.ents):
            parts = p.split("/")
            if any(d == t or d.endswith("/" + t) for t in want for d in ("/".join(parts[:i]) for i in
                                                                          range(1, len(parts) + 1))):
                leaves += self.add(p)
        todo = [q for q in dict.fromkeys(leaves) if q not in self.scanned]
        if todo and depth > MAX_DEPTH:
            raise Opaque(f"{todo[0]}: глубже {MAX_DEPTH} звеньев от deploy.sh")
        for q in todo:
            self.scan(q, depth)

    def scan(self, path, depth):
        """Файл, который исполняет выкладка: текст тем же _check, его пути — в ключ (named на звено глубже)."""
        self.scanned.add(path)   # named() зовёт только ещё не разобранные
        mode, _, obj = self.ents[path]
        if mode not in ("100644", "100755"):
            raise Opaque(f"{path}: не обычный файл ({mode})")
        data = self.blob(obj)
        try:
            if b"\0" in data:
                raise UnicodeDecodeError("utf-8", data, 0, 1, "NUL")
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            raise Opaque(f"{path}: не текст — не разобрать") from None
        _check(text, path)
        self.named(tokens(text), posixpath.dirname(path), depth + 1)


def _check(text, where):
    why = opaque(text)
    if why:
        raise Opaque(f"{where}: {why}")


def _yarn_path(t, rc, value):
    value = value.strip().strip("'\"")
    if not value:
        return
    if "$" in value or value.startswith("/") or value.startswith("~"):
        raise Opaque(f"{rc}: путь {value[:40]} не внутри дерева")
    real = posixpath.normpath(posixpath.join(posixpath.dirname(rc), value))
    if real == ".." or real.startswith("../"):
        raise Opaque(f"{rc}: путь {value[:40]} вне дерева")
    t.add(real)


def _manifests(t):
    for p, ent in list(t.ents.items()):
        name = p.rsplit("/", 1)[-1]
        parts = p.split("/")
        yarn = any(parts[i] == ".yarn" and parts[i + 1] in ("releases", "plugins") for i in range(len(parts) - 1))
        if name in EXEC_NAMES or CONFIG_RE.search(name) or yarn:
            t.add(p)
        if ent[0] not in ("100644", "100755"):
            if name in ("package.json", ".yarnrc.yml", ".yarnrc"):
                raise Opaque(f"{p}: не обычный файл")
            continue
        if name == ".yarnrc.yml":
            for m in re.finditer(r"^\s*(?:-\s*)?(?:yarnPath|path)\s*:\s*(.+?)\s*$",
                                 t.blob(ent[2]).decode("utf-8", "replace"), re.M):
                _yarn_path(t, p, m.group(1))
        elif name == ".yarnrc":
            for m in re.finditer(r"^\s*yarn-path\s+(.+?)\s*$", t.blob(ent[2]).decode("utf-8", "replace"), re.M):
                _yarn_path(t, p, m.group(1))
        elif name == "package.json":
            try:
                pkg = json.loads(t.blob(ent[2]).decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                raise Opaque(f"{p}: не JSON") from None
            scripts = pkg.get("scripts") if isinstance(pkg, dict) else None
            for hook in INSTALL_HOOKS if isinstance(scripts, dict) else ():
                cmd = scripts.get(hook)
                if cmd is None:
                    continue
                if not isinstance(cmd, str):
                    raise Opaque(f"{p}: scripts.{hook} — не строка")
                _check(cmd, f"{p} scripts.{hook}")
                t.named(tokens(cmd), posixpath.dirname(p), 1)


def digest(tree, script, blob):
    """(sha256 файлов выкладки, None) или (None, причина: закрепление не даётся)."""
    text = script.decode("utf-8", "replace")
    try:
        _check(text, "deploy.sh")
        t = Tree(tree, blob)
        _manifests(t)
        t.named(tokens(text))
    except Opaque as e:
        return None, str(e)
    except Exception as e:   # объект не прочитать и прочее — закрепления нет, выкладка с пальцем, не отказ
        return None, f"разбор не удался: {str(e)[:80]}"
    return hashlib.sha256("".join(sorted(t.rows.values())).encode("utf-8", "surrogateescape")).hexdigest(), None
