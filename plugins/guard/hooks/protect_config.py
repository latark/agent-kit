"""protect-config (SEC-14) — часть ядра защит guard (Д3): этот файл, merge_gate.py и managed-settings.json агенты
не сливают — PR ждёт слияния владельцем.

Модуль без своего состояния: общие помощники (HOME, who, privileged, write_targets, _inside, _key…) берутся из
guard_rules.py через G — его присваивает guard_rules.py при загрузке (`protect_config.G = <модуль guard>`). Пути считаются при
вызове, а не при импорте: тесты подменяют HOME.

protect-config: защиты правит только metis-pantheon — главная сессия координатора, чья папка запуска в её записи
policy.toml, — задачей после вашего «да» в её сессии. Её субагенты, штаб, другие роли и любые субагенты сюда не
пишут (domain пустил бы субагентов Метиды: ~/.claude — её направление). Ваши сессии без роли не ограничены. Сюда
же — метка .sync-held, по которой sync.sh держит неодобренные правки ~/.claude (SEC-15), и .git репозитория
claude-config: коммит в обход sync.sh отправил бы правку на другие Mac без «да».
Список расширен по проверке безопасности 14.10: всё, откуда код или инструкции запускаются сами — инструменты и
глобальные правила ~/.claude, ссылка тика и команды в ~/.local, задачи launchd, профили оболочки, настройки git
(hooksPath, алиасы с «!»), ~/.ssh (authorized_keys, ProxyCommand), ~/.claude.json (MCP-серверы запускают команды);
в любом репозитории — .claude/settings*.json, .claude/agents/, hooks/, skills/, commands/, сама папка .claude как цель
записи (cp -R x <репо>/.claude/, mv, tar -C, rsync: в неё можно положить settings.json и agents), .mcp.json, .git/hooks
и .git/config. Цель выше .claude тоже (metis-0177): дерево, распакованное или скопированное в сам репозиторий или в
папку над репозиториями (tar -x, unzip, ditto, cp -R, rsync -r/-a или «папка/», scp -r), и git clone в <репо>/.claude.
Файлы с известными именами (curl -O, wget без -r и -m, patch, rsync одного файла) в корне репозитория — можно.
С metis-0194 закрыты дыры ревью #35: rsync с «.», «папка/.» и -R, wget -r/-m, git checkout/restore поверх .claude, 7z -o.
С metis-0823 неразобранная цель Bash ($(…), переменная) проходит, только если её буквальная часть лежит в $TMPDIR,
кэше окна или своей worktree (G.unresolved_dirs); эта папка судится как обычная цель. Папка-основа .git и папка
с настройками репозитория (корень, вложенный проект) — отказ: имя из подстановки может оказаться config, .mcp.json
(_unres_risky).
"""

import os
import re
import time

G = None  # модуль guard_rules.py: присваивает он сам при загрузке

CLAUDE_ITEMS = ("hooks", "agents", "plugins", "pantheon", "settings.json", "settings.local.json", "sync.sh",
                "statusline.sh", "bootstrap.sh", ".sync-held", ".sync-incoming", ".git", "tools", "CLAUDE.md", "rules",
                "commands", "output-styles",
                # mods, которые пишет Claude: в режиме auto грузятся в этой же сессии без вопроса, код — вне песочницы
                "dev-mods")
HOME_ITEMS = (".zshrc", ".zprofile", ".zshenv", ".zlogin", ".bashrc", ".bash_profile", ".profile", ".gitconfig",
              ".config/git", ".ssh", ".claude.json", ".local/share/pantheon", ".local/bin", "Library/LaunchAgents",
              # демон хуков guard (metis-0330): сокет и собранный клиент; plist pantheon.svc.hookd — в Library/LaunchAgents
              ".cache/pantheon/hookd",
              # хуки guard в Codex и их подтверждение (metis-1714); файлы из $CODEX_HOME добавляет codex_files
              ".codex/hooks.json", ".codex/config.toml",
              # записи [[hooks]] Kimi Code (metis-1713)
              ".kimi-code/config.toml")
SETTINGS_NAMES = {"settings.json", "settings.local.json"}
# <репо>/.claude/<x> в любом репозитории, кроме ~/.claude: как agents (metis-0177). У ~/.claude свой список
# CLAUDE_ITEMS: hooks и commands в нём есть, skills нет — в ~/.claude/skills закрыты только плагины (_skill_plugin)
PROJECT_ITEMS = {"hooks", "skills", "commands"}

# metis-0841 («да» владельца 05.11 16:04 и 16:09): координатор и лид направления правят навыки, команды и роли
# проекта в папках своего направления (domains.json, его собирают из directions.toml). Отказ, если новый текст даёт
# права или запускает код без вопроса: строка frontmatter вне класса ниже или динамическая команда навыка (её
# выполняют при загрузке). Текст записи не разобрать — тоже отказ. .claude/hooks, settings, .mcp.json, .git и сама
# .claude как цель — защита и в своём направлении
OWN_ITEMS = {"skills", "commands", "agents"}
# Ревью #347 (Б2): frontmatter судим классом, а не списком запретных ключей — у YAML много форм ключа («!!str k»,
# «&a k», «"k"», «? k», алиас «*k»). Строка frontmatter у левого края — только «ключ: значение», ключ из списка ниже
# (без регистра, «-» и «_»), значение не начинается с & * ! ? % @ ` (якорь, алиас, тег, зарезервированное); строка с
# отступом пробелами — значение ключа выше, а похожая на «ключ:» — только под пустым значением (вложенный словарь)
# или блоком | и >; пустая или «# комментарий» — можно; любая другая — отказ. Вложенное ({…}, […], словарь под
# ключом) — данные разрешённого ключа, а не ключ верхнего уровня
SAFE_KEYS = {"skills": {"name", "description", "argumenthint", "whentouse", "disablemodelinvocation", "userinvocable",
                        "version", "license", "compatibility", "metadata"},
             "agents": {"name", "description", "model", "color", "effort", "maxturns"}}
SAFE_KEYS["commands"] = SAFE_KEYS["skills"]
# metis-1484: `tools` роли — белый список её инструментов (без ключа роль берёт все). Список только из инструментов
# чтения сужает роль и прав не даёт (mail-reader mailkeeper: «tools: Read, Grep, Glob»): можно. Любой другой состав,
# форма (вызов «Read(…)», кавычки, блок «- x», продолжение строкой с отступом) — отказ, как раньше
READONLY_TOOLS = {"Read", "Grep", "Glob"}
TOOLS_VALUE = re.compile(r"(\[)?[ \t]*([A-Za-z]+(?:[ \t]*,[ \t]*[A-Za-z]+)*)[ \t]*(?(1)\])", re.ASCII)


def _readonly_tools(value):
    """Значение `tools` роли — простой список (через запятую или в […]) только из READONLY_TOOLS."""
    m = TOOLS_VALUE.fullmatch(value)
    return bool(m) and all(t.strip() in READONLY_TOOLS for t in m.group(2).split(","))


# Ключи прав роли — только это написание (metis-1531): «Tools» и «allowed-tools» Claude Code не поймёт, а одобрение
# (agent_ok.parse) не примет — значит, и guard его для такого текста не советует
RIGHTS = ("name", "tools", "disallowedTools", "permissionMode", "mcpServers", "hooks")
SPELLED = {**{k.lower(): k for k in RIGHTS}, "allowedtools": "tools"}   # без регистра, «-» и «_» → верное написание
SPELLED_TEXT = "ключ прав написан неверно, такой текст одобрение не примет: исправь написание ключа"
NO_TOOLS = "во frontmatter нет строки tools — роль берёт все инструменты сессии"


def _norm(key):
    return re.sub(r"[-_]", "", key.lower())


def right_key(key):
    """Верное написание ключа прав; ключ не из них — None."""
    return SPELLED.get(_norm(key))


# Одобренные агенты проектов (решение владельца 27.12): роль с другим `tools`, permissionMode… guard
# пропускает, если владелец одобрил ровно эти байты: запись [[agent]] с направлением, путём от HOME (часть
# .claude/worktrees/<имя> снята — файл один во всех worktree) и sha256 всего файла. Файл пишет только плановый проход
# по «да» владельца (pantheon packs approve-agent, lib/agent_ok.py); ролям ~/.claude/pantheon закрыт (CLAUDE_ITEMS).
# Одобрение снимает только отказ «ключ не из разрешённых»: форма YAML мимо простой, динамическая команда и имя роли
# Пантеона остаются отказом. Файл изменился — sha256 другой, одобрения нет. hooks и mcpServers одобрением не выдаются:
# их команды ссылаются на скрипты, которые sha256 файла не закрывает
NOT_GRANTED = {"hooks", "mcpservers"}
NOT_GRANTED_TEXT = ("hooks и mcpServers одобрением файла не выдаются: пусть агент обойдётся без них или файл правит сам "
                    "владелец")
AGENTS_OK = os.path.join(".claude", "pantheon", "agents.toml")  # от HOME
AGENTS_OK_LIMIT = 256 * 1024
WORKTREE_PART = re.compile(r"/\.claude/worktrees/[^/]+(?=/)")


def agent_key(p):
    """Путь файла роли проекта для записи одобрения: «~/…» без .claude/worktrees/<имя>; не в HOME — None."""
    home = os.path.realpath(G.HOME)
    return "~" + WORKTREE_PART.sub("", p[len(home):]) if p.startswith(home + "/") else None


def _tilde(p):
    """Путь для показа и команды: домашняя папка — «~»."""
    return next(("~" + p[len(h):] for h in (G.HOME, os.path.realpath(G.HOME)) if p.startswith(h + "/")), p)


def _keys(lines):
    """Ключи у левого края строк frontmatter."""
    return [m.group(1) for m in map(FM_LINE.fullmatch, lines) if m]


def _agent_state(text):
    """Можно ли одобрить текст роли, который guard не пропускает: refused — в нём hooks или mcpServers, spelled — ключ
    прав написан неверно, ask — можно."""
    keys = [k for lines in _frontmatters(text) for k in _keys(lines)]
    if any(_norm(k) in NOT_GRANTED for k in keys):
        return "refused"
    return "spelled" if any(right_key(k) not in (None, k) for k in keys) else "ask"


def _sha(data):
    import hashlib
    return hashlib.sha256(data).hexdigest()


def agent_approved(p, data, direction):
    """Владелец одобрил байты data файла p направления direction. Файл одобрений — обычный, не ссылка; не прочесть
    или не разобрать — одобрений нет."""
    import stat
    import tomllib
    try:
        fd = os.open(os.path.join(G.HOME, AGENTS_OK), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as fh:
            if not stat.S_ISREG(os.fstat(fh.fileno()).st_mode):
                return False
            raw = fh.read(AGENTS_OK_LIMIT + 1)
        rows = tomllib.loads(raw.decode("utf-8")).get("agent") if len(raw) <= AGENTS_OK_LIMIT else None
    except (OSError, ValueError):
        return False
    want = {"direction": direction, "path": agent_key(p), "sha256": _sha(data)}
    return bool(direction and want["path"]) and isinstance(rows, list) and any(
        isinstance(r, dict) and all(r.get(k) == v for k, v in want.items()) for r in rows)


FM_LINE = re.compile(r"([A-Za-z][A-Za-z0-9_-]*):(?:[ \t]+(.*))?", re.ASCII)
VALUE_BAD_START = set("&*!?%@`")
# строка с отступом, похожая на ключ: под простым значением («name: x\n  allowed-tools: Bash») YAML её не примет,
# а запасной разбор Claude Code может взять — отказ
INDENT_KEY = re.compile(r"\s+[^\s#][^:]*:(?:\s|\Z)")
# имя роли проекта: простое слово (кавычки можно); иначе — не разобрать, отказ
ROLE_NAME = re.compile(r"""(["']?)([A-Za-z0-9_.-]+)\1(?:\s+#.*)?""", re.ASCII)
# Ревью #347 (Б3): роль проекта берётся раньше ~/.claude/agents — с именем роли Пантеона она подменяет её (шлюз
# узнаёт argus по agent_type, taint — tg-reader). Роли Пантеона: G.is_pantheon_role, роли ниже вне его списка и
# собранные ~/.claude/agents/<имя>.md
PANTHEON_AGENTS = {"tg-reader"}
ROLES_DIR = os.path.join(".claude", "agents")  # от HOME: собранные роли (тест подменяет — песочница окна её закрывает)
# динамическая команда навыка: строка !`…` и блок ```! (Claude Code ищет «```!» в любом месте текста); ~~~! — тоже
DYN_COMMAND = re.compile(r"!\s*`|```!|~~~!")
TEXT_LIMIT = 1 << 20  # больше — текст не разбираем, отказ


# metis-1039 («да» владельца 14.11, вариант Б): субагенты-разработчики правят навыки проекта (.claude/skills) в своей
# worktree своего направления (<папка>/.claude/worktrees/<имя>/.claude/skills) — с теми же проверками текста, что у
# координатора (own_text_problem). Commands, agents, hooks, settings и основная копия проекта — отказ
DEV_ROLES = {"dev-haiku", "dev-sonnet", "dev-opus"}


DEV_PAIRS = {"agents", "commands", "skills", "hooks"}


def _dev_skill_only(p, own):
    """Путь — внутри <папка направления>/.claude/worktrees/<имя>/.claude/skills/… (ревью #459): (а) пара
    .claude/worktrees/<имя> стоит прямо перед .claude/skills; (б) до неё — папка направления из own или
    вложенный в неё git-корень с .git; обычная подпапка без .git (app/x/.claude/worktrees) — поддельная worktree; (в) другой пары .claude/<agents|commands|skills|hooks> в
    пути нет ни до, ни после (…/skills/a/.claude/agents/x.md, app/.claude/agents/q/.claude/worktrees/… — отказ)."""
    parts = [G._key(x) for x in p.split("/")]
    pairs = [i for i, x in enumerate(parts[:-1]) if x == ".claude" and parts[i + 1] in DEV_PAIRS]
    if len(pairs) != 1:  # (в)
        return False
    i = pairs[0]
    if parts[i + 1] != "skills" or i < 4:
        return False
    if not (parts[i - 3] == ".claude" and parts[i - 2] == "worktrees" and parts[i - 1]):  # (а)
        return False
    prefix = "/".join(parts[:i - 3])
    if any(prefix == G._key(f).rstrip("/") for f in own):  # (б): сама папка направления
        return True
    # (б): вложенный git-корень внутри папки направления (<проект>/app, ревью #459 Б2) — есть <prefix>/.git
    # (папка или файл worktree); обычная подпапка без .git — поддельная worktree, отказ
    real = "/".join(p.split("/")[:i - 3])
    return G._inside(real, own) and os.path.lexists(os.path.join(real, ".git"))


def own_folders(role, sub, pdir):
    """Папки направления, где роль правит skills, commands и agents проекта: координатор (главная сессия
    domain-coordinator) и лид направления (hephaestus-<коротко>, apollo-<коротко> — главная сессия или субагент окна).
    Направление — по папке запуска (domains.json). Разработчик-субагент (dev-haiku, dev-sonnet, dev-opus, metis-1039)
    тоже получает папки направления, но check_protect_config пускает его только в .claude/skills своей worktree
    (_dev_skill_only): ровно папка направления или вложенный git-корень в ней. Иначе []: остальные роли, остальные субагенты и чужое направление."""
    name, folders = G.direction_of(G.load_domains(), pdir)
    if not name or not folders:
        return []
    if role == "domain-coordinator" and not sub:
        return folders
    if sub and role in DEV_ROLES:
        return folders  # metis-1039: только skills своей worktree — _dev_skill_only в check_protect_config
    short = name.split("-", 1)[1] if "-" in name else ""
    return folders if short and role in {p + short for p in G.PANTHEON_ROLE_PREFIXES} else []


def _own_kinds(p, own):
    """Какие из OWN_ITEMS своего направления содержат путь (их ключи frontmatter судим)."""
    parts = [G._key(x) for x in p.split("/")]
    return {parts[i + 1] for i, x in enumerate(parts[:-1])
            if x == ".claude" and parts[i + 1] in OWN_ITEMS and G._inside("/".join(parts[:i + 1]), own)}


def _read_text(p):
    """Текст обычного файла (не больше TEXT_LIMIT); нет файла — ""; иначе None (не разобрать)."""
    data = _read_bytes(p)
    return None if data is None else data.decode("utf-8", "replace")


def _read_bytes(p):
    """Байты того же файла, что судит _read_text: одобрение (agent_approved) сверяется с ними, а не с повторным чтением."""
    if not os.path.lexists(p):
        return b""
    try:
        if not os.path.isfile(p) or os.path.getsize(p) > TEXT_LIMIT:
            return None
        with open(p, "rb") as fh:
            return fh.read()
    except OSError:
        return None


def _edit_text(tool, tool_input, p):
    """Новый текст файла после Write, Edit, MultiEdit; None — не вычислить (NotebookEdit, нет old_string)."""
    if tool == "Write":
        c = tool_input.get("content")
        return c if isinstance(c, str) else None
    if tool == "Edit":
        edits = [tool_input]
    elif tool == "MultiEdit":
        edits = tool_input.get("edits")
        if not isinstance(edits, list) or not edits:
            return None
    else:
        return None
    text = _read_text(p)
    if text is None:
        return None
    for e in edits:
        old, new = (e.get("old_string"), e.get("new_string")) if isinstance(e, dict) else (None, None)
        if not isinstance(old, str) or not isinstance(new, str):
            return None
        if old == "":
            if text:
                return None
            text = new  # Edit с пустым old_string создаёт файл
        elif old not in text:
            return None
        else:
            text = text.replace(old, new) if e.get("replace_all") else text.replace(old, new, 1)
    return text


def _bash_texts(cmd, cwd, paths):
    """Новый текст каждого пути из paths после команды Bash: {путь: текст или None — файла не будет (rm, mkdir)};
    у cp и mv в папку — путь файла в ней.
    Разбираются только простые формы одной командой: `cat > файл <<'EOF'` (и >>), `cp|mv [-fnvpi] файл цель`,
    `rm`, `rmdir`, `mkdir`; остальное (sed -i, tee, цепочки, подстановки) — None: текст не разобрать, отказ."""
    if MKDIR_ONLY.match(cmd):
        return {p: None for p in paths}
    try:
        lex = G._Lexer(cmd)
        lex.run()
    except (G._ParseError, RecursionError, ValueError):
        return None
    toks = list(lex.toks)
    while toks and toks[-1] == "\n":
        toks.pop()
    if lex.danger or any(isinstance(t, str) for t in toks):
        return None
    cmds = G.bash_analysis(cmd, cwd)[1]
    if len(cmds) != 1 or any(x is None for x in cmds[0][1]):
        return None
    name, args = cmds[0]
    words, redirs, k = [], [], 0
    while k < len(toks):
        t = toks[k]
        if isinstance(t, G._Redir):
            w = toks[k + 1] if k + 1 < len(toks) and isinstance(toks[k + 1], G._Word) else None
            redirs.append((t, w))
            k += 2 if w else 1
        else:
            words.append(t)
            k += 1
    if not words or words[0].bare() != name or len(words) != len(args) + 1:
        return None  # обёртка (command cat, env) или слово, которого разбор не отдал
    if name in ("rm", "rmdir") and not redirs:
        return {p: None for p in paths}
    if name in ("cp", "mv") and not redirs:
        flags = [x for x in args if x.startswith("-")]
        ops = [x for x in args if not x.startswith("-")]
        if len(ops) != 2 or not all(re.fullmatch(r"-[fnvpi]+", x) for x in flags):
            return None
        src = G._expand(ops[0], cwd)
        # _expand даёт realpath — ссылку смотрим по пути до раскрытия последнего звена
        raw = os.path.join(cwd, os.path.expanduser(ops[0].replace("${HOME}", G.HOME).replace("$HOME", G.HOME)))
        if name == "mv" and (os.path.islink(raw.rstrip("/")) or _nlink(raw.rstrip("/")) > 1):
            return None  # ссылка (и жёсткая, ревью #347 Б4) переедет ссылкой: текст потом поменяют мимо проверки
        text = _read_text(src) if os.path.isfile(src) else None
        if text is None:
            return None
        # цель — папка (`mv a/argus.md .claude/agents/`): файл ляжет в неё под именем источника — его и судим
        into = ops[1].endswith("/") or os.path.isdir(G._expand(ops[1], cwd))
        base = os.path.basename(ops[0].rstrip("/"))
        return {(os.path.join(p, base) if into else p): text for p in paths}
    if name == "cat" and args in ([], ["-"]):
        docs = [(r, w) for r, w in redirs if r.op in ("<<", "<<-")]
        outs = [(r, w) for r, w in redirs if r.op in (">", ">|", ">!", ">>")]
        if len(docs) != 1 or len(outs) != 1 or len(redirs) != 2 or len(paths) != 1 or docs[0][1] is None:
            return None
        body = docs[0][0].body or ""
        if docs[0][1].bare() is not None and re.search(r"[$`\\]", body):
            return None  # ограничитель без кавычек: оболочка раскроет $…, `…` и \ — текст другой
        text = body + "\n"
        if outs[0][0].op == ">>":
            old = _read_text(paths[0])
            if old is None:
                return None
            text = old + text
        return {paths[0]: text}
    return None


def _nlink(p):
    """Число жёстких ссылок файла (без перехода по ссылке); нет файла — 0."""
    try:
        return os.lstat(p).st_nlink
    except OSError:
        return 0


def _pantheon_role(name):
    """Имя (без регистра) — роль Пантеона: роль проекта с ним подменит её (ревью #347, Б3)."""
    n = name.casefold()
    return bool(n) and (G.is_pantheon_role(n) or n in PANTHEON_AGENTS
                        or os.path.isfile(os.path.join(G.HOME, ROLES_DIR, n + ".md")))


# Граница frontmatter — как у Claude Code (бинарь 2.1.318, ревью #347 круг 3, Б6/Б7): ведущий U+FEFF снимается
# один раз в начале текста, затем `/^---\s*\n([\s\S]*?)---/` — закрытие на первом «---» в любом месте, и внутри
# строки («name: argus---»). JS_WS — набор JS `\s` целиком, а не символ за символом.
JS_WS = "\t\n\v\f\r \u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff"
CC_FRONTMATTER = re.compile("---[" + JS_WS + "]*\n(.*?)---", re.DOTALL)


def _fence(line, lead=True):
    """Строка «---» (граница frontmatter в построчном разборе). Пробелы Unicode (str.strip) и U+FEFF после «---»
    границу не отменяют. Отступ слева у закрывающей строки её границей не делает («  ---» — строка под ключом),
    у открывающей снимается."""
    s = line.replace("\ufeff", " ")
    return (s.strip() if lead else s.rstrip()) == "---"


def _frontmatters(text):
    """Строки frontmatter, которые судим, — списком по разборам: разбор Claude Code (CC_FRONTMATTER) и построчный —
    от первой непустой строки «---» до строки «---», без конца — весь текст. Отказ, если откажет любой: построчный
    строже на отступах («  ---»), разбор CC — на границе внутри строки и пробелах Unicode. Текст CC режем на строки
    дважды: splitlines и только LF/CR (как YAML)."""
    out = []
    m = CC_FRONTMATTER.match(text[1:] if text.startswith("\ufeff") else text)
    if m:
        out += [m.group(1).splitlines(), re.split(r"\r\n|\r|\n", m.group(1))]
    lines = text.lstrip("\ufeff").splitlines()
    i = next((n for n, x in enumerate(lines) if x.replace("\ufeff", " ").strip()), len(lines))
    if i < len(lines) and _fence(lines[i]):
        body = lines[i + 1:]
        end = next((n for n, x in enumerate(body) if _fence(x, lead=False)), len(body))
        out.append(body[:end])
    return out


QUOTED = {'"': re.compile(r'"(?:[^"\\]|\\.)*"', re.DOTALL), "'": re.compile(r"'(?:[^']|'')*'")}
FLOW_PAIR = {"[": "]", "{": "}"}
# якорь или тег перед значением; в «!<…>» запятая и скобки — часть тега
NODE_TAG = re.compile(r"(?:!<[^>\s]*>|[&!][^\s,\[\]{}]*)[ \t]+")
VALUE_TAIL = re.compile(r"[ \t]*(?:\n|\Z)|[ \t]+#[^\n]*(?:\n|\Z)")   # после значения — пробелы и комментарий
NESTED_PREFIX = re.compile(r"[ \t]*(?:[-?][ \t]+)*")
PLAIN_KEY = re.compile(r"""[^\s"'\[{#|>&!][^\n]*?:(?:[ \t]+|(?=\n|\Z))""")
# чем плохо значение ключа (metis-1531): отказ называет тот случай, что сработал
UNCLOSED = "кавычка или скобка не закрыта в его строках"
UNCLOSED_NESTED = "кавычка или скобка не закрыта в своей строке"
EXTRA_TEXT = "после закрытой кавычки или скобки — лишний текст"
CUT_BY_HASH = "посреди значения строка «#» у левого края"
SPLIT_PAIR = "«? » или «: » отдельной строкой"


def quoted_end(s, i):
    """Позиция за закрывающей кавычкой строки YAML, открытой в s[i]; не закрыта — None."""
    m = QUOTED[s[i]].match(s, i)
    return m and m.end()


def after_node(s, i):
    """i — сразу за «]», «}» или кавычкой внутри вложения → (откуда читать дальше, начинается ли там узел): такой узел
    бывает ключом, и его значение начинается за «:» и без пробела («[[x]:&a y]», «{"k":"v"}»)."""
    m = re.compile(r"\s*:").match(s, i)
    return (m.end(), True) if m else (i, False)


def _flow_end(s, i):
    """(позиция за скобкой, закрывающей вложение YAML из s[i] («[» или «{»), None) или (None, причина): не закрыто, скобки
    не парные или после строки в кавычках лишнее."""
    stack, start = [], True   # start — здесь начинается узел: кавычка в середине слова («don't») строку не открывает
    while i < len(s):
        c, nxt = s[i], s[i + 1:i + 2]
        if c == "#" and s[i - 1:i].isspace():
            i = s.find("\n", i)
            if i < 0:
                return None, UNCLOSED
        elif c in FLOW_PAIR and start:
            stack.append(FLOW_PAIR[c])
        elif c in "[{" or c in "]}" and c != stack.pop():
            return None, UNCLOSED
        elif c in "]}":
            if not stack:
                return i + 1, None
            i, start = after_node(s, i + 1)
            continue
        elif c == ",":
            start = True
        elif c == ":" and (not nxt or nxt.isspace() or nxt in ",[]{}"):
            start = True
        elif start and c in QUOTED:
            i = quoted_end(s, i)
            if not i:
                return None, UNCLOSED
            if not re.compile(r"\s*([,\]}:]|#|\Z)").match(s, i):
                return None, EXTRA_TEXT
            i, start = after_node(s, i)
            continue
        elif start and (m := NODE_TAG.match(s, i)):
            i = m.end()
            continue
        elif not c.isspace():
            start = start and c in "-?" and (not nxt or nxt.isspace())
        i += 1
    return None, UNCLOSED


def _value_end(s, i):
    """Значение с кавычки или скобки в s[i] → (начало строки за ним, None); не закрыто или после него не комментарий —
    (None, причина)."""
    end, why = (quoted_end(s, i), UNCLOSED) if s[i] in QUOTED else _flow_end(s, i)
    if not end:
        return None, why
    m = VALUE_TAIL.match(s, end)
    return (m.end(), None) if m else (None, EXTRA_TEXT)


def _next_line(s, i):
    return (s.find("\n", i) + 1) or len(s)


def _nested_why(s):
    """Чем плохи вложенные значения строк под ключом с пустым значением; все закрыты, и каждое — в своей строке — None:
    продолжение простого текста, похожее на кавычку, иначе скрыло бы настоящую кавычку ниже."""
    i = 0
    while i < len(s):
        at = NESTED_PREFIX.match(s, i).end()   # отступ, «- » и «? »
        parent = at - i
        dash = s[i:at].rstrip()
        while m := NODE_TAG.match(s, at):
            at = m.end()
        if "?" in dash or re.compile(r"[?:](?:\s|\Z)").match(s, at):
            return SPLIT_PAIR   # ключ и значение отдельными «? » и «: » — не простая форма, узел за ними не разбираем
        if s[at:at + 1] in QUOTED:
            end = quoted_end(s, at)
            if not end or end > _next_line(s, i):
                return UNCLOSED_NESTED
            key = re.compile(r"[ \t]*:(?:[ \t]+|(?=\n|\Z))").match(s, end)
        else:
            key = PLAIN_KEY.match(s, at)
        if key:
            at = key.end()
        elif dash:
            parent = len(dash) - 1   # «- |»: текст блока глубже дефиса
        while m := NODE_TAG.match(s, at):
            at = m.end()
        c = s[at:at + 1]
        if c and (c in QUOTED or c in FLOW_PAIR):
            end, why = _value_end(s, at)
            if why == EXTRA_TEXT:
                return why
            if end is None or end > _next_line(s, i):
                return UNCLOSED_NESTED
            i = end
            continue
        i = _next_line(s, i)
        while c and c in "|>" and i < len(s):   # блок: его строки — текст
            line = s[i:_next_line(s, i)]
            if line.strip() and len(line) - len(line.lstrip(" ")) <= parent:
                break
            i += len(line)
    return None


def unclosed_why(lines):
    """(ключ, причина) первого ключа frontmatter, у которого значение (или вложенное в него) начинается с кавычки или скобки
    и не закрыто в строках этого ключа, либо после него не только комментарий; иначе None. Сюда же — «#» у левого края посреди значения:
    внутри кавычек это текст, а не комментарий, — и «? », «: » отдельной строкой. Незакрытая кавычка прячет от YAML следующие
    строки: «tools: Read» внутри неё — текст, и роль берёт все инструменты."""
    rows, cut = [], False   # cut — под этим ключом уже была строка «#» у левого края
    for line in lines:
        m = FM_LINE.fullmatch(line)
        if m:
            rows.append((m.group(1), [(m.group(2) or "").strip()]))
            cut = False
        elif rows and line.startswith(" "):
            if cut and line.strip():
                return rows[-1][0], CUT_BY_HASH
            rows[-1][1].append(line)
        elif rows:
            # строка у левого края — комментарий (остальное отказало выше): закрыть значение она не может
            rows[-1][1].append("")
            cut = cut or bool(line.strip())
    for key, value in rows:
        first, why = value[0], None
        if first[:1] in ('"', "'", "[", "{"):
            s = "\n".join(value)
            end, why = _value_end(s, 0)
            if not why and any(x.strip() and not x.lstrip().startswith("#") for x in s[end:].split("\n")):
                why = EXTRA_TEXT
        elif not first or first.startswith("#"):
            why = _nested_why("\n".join(value[1:]))
        if why:
            return key, why
    return None


def _text_risk(text, kinds, path="", approved=False):
    """Что в тексте даёт права, запускает код или подменяет роль Пантеона; иначе None.
    Динамическая команда (DYN_COMMAND) — в любом месте текста. Frontmatter — см. _frontmatters; каждая его строка —
    по классу SAFE_KEYS (см. выше). У роли (agents) имя файла и name — не роль Пантеона. approved — что останется
    отказом и после одобрения владельцем (agent_approved): всё, кроме ключей вне списка и роли без tools."""
    if DYN_COMMAND.search(text):
        return "динамическая команда !`…` или блок ```! (их выполняют при загрузке навыка)"
    agent = "agents" in kinds
    stem = os.path.basename(path)
    stem = stem[:-3] if stem.casefold().endswith(".md") else stem
    if agent and _pantheon_role(stem):
        return f"имя файла роли «{stem}» — роль Пантеона: роль проекта подменила бы её"
    safe = set.intersection(*(SAFE_KEYS[k] for k in kinds))
    for lines in _frontmatters(text):
        why = _lines_risk(lines, safe, agent, approved)
        if why:
            return why
        # metis-1531: без tools роль берёт все инструменты — это шире любого списка, который guard отдаёт на одобрение
        keys = _keys(lines)
        if kinds == {"agents"} and not approved and keys and "tools" not in keys:
            return NO_TOOLS
    return None


def _lines_risk(lines, safe, agent, approved=False):
    """Строки одного frontmatter: что в них опасно или не из простых форм YAML; иначе None. approved — ключи вне
    списка одобрил владелец, форму YAML и имя роли судим как всегда."""
    top = None  # значение последнего ключа у левого края; None — ключа ещё не было
    tools = False  # последний ключ у левого края — tools роли (READONLY_TOOLS)
    for line in lines:
        if not line.strip() or line.startswith("#"):
            continue
        shown = line.strip()[:60]
        if line.startswith(" "):
            if top is None or line.strip() in ("---", "..."):
                return f"строка frontmatter «{shown}» с отступом не под ключом (форма YAML не из простых)"
            if tools and not approved:
                return f"строка frontmatter «{shown}» с отступом продолжает tools (список инструментов не из простых)"
            if INDENT_KEY.match(line) and top != "" and top[:1] not in "|>":
                return f"строка frontmatter «{shown}» с отступом похожа на ключ под простым значением"
            continue
        m = FM_LINE.fullmatch(line)
        if not m:
            return f"строка frontmatter «{shown}» — не «ключ: значение» (форма YAML не из простых)"
        key, value = m.group(1), (m.group(2) or "").strip()
        norm = _norm(key)
        tools = agent and key == "tools" and _readonly_tools(value)
        if norm not in safe and not tools and not approved:
            if agent and right_key(key) not in (None, key):
                return f"во frontmatter ключ «{key}» написан неверно, верное написание — «{right_key(key)}»"
            return f"во frontmatter ключ «{key}» не из разрешённых (права или запуск кода без вопроса)"
        if value[:1] in VALUE_BAD_START:
            return f"во frontmatter значение «{shown}» начинается с {value[:1]} (тег, якорь, алиас или вложение YAML)"
        if agent and norm == "name":
            m = ROLE_NAME.fullmatch(value)
            if not m:
                return f"во frontmatter name роли «{shown}» не разобрать — нужно простое имя"
            if _pantheon_role(m.group(2)):
                return f"name роли «{m.group(2)}» — роль Пантеона: роль проекта подменила бы её"
        top = value
    bad = unclosed_why(lines) if agent else None   # у навыков и команд «[файл] [текст]» — обычная подсказка
    return bad and f"во frontmatter у ключа «{bad[0]}» {bad[1]}: YAML прочтёт ключи иначе"


def _agent_advice(p, state):
    """Что делать с ролью проекта, которую guard не пропустил: state — _agent_state её текста."""
    if state != "ask":
        return NOT_GRANTED_TEXT if state == "refused" else SPELLED_TEXT
    return ("Такого агента одобряет владелец, один раз на текст: положи текст черновиком и запусти "
            f"`pantheon packs approve-agent {_tilde(p)} --from <черновик>`, черновик не удаляй до ответа владельца; "
            "после «да» запись того же текста пройдёт")


def own_text_problem(event, tool, tool_input, paths, own):
    """Почему запись в навыки, команды и роли своего проекта нельзя: (путь, причина) или None."""
    cwd = os.path.realpath(event.get("cwd") or os.getcwd())
    if tool == "Bash":
        texts = _bash_texts(tool_input.get("command") or "", cwd, paths)
        if texts is None:
            return paths[0], ("текст записи через Bash не разобрать — запиши файл через Write или Edit "
                              "(или `cat > файл <<'EOF'`)")
    else:
        texts = {p: _edit_text(tool, tool_input, p) for p in paths}
        bad = next((p for p in paths if texts[p] is None), None)
        if bad:
            return bad, "новый текст файла не вычислить (NotebookEdit или old_string не найден)"
    direction = G.direction_of(G.load_domains(), G.who(event)[2])[0]
    for p, text in texts.items():
        kinds = _own_kinds(p, own) or OWN_ITEMS
        why = text is not None and _text_risk(text, kinds, p)
        if why and kinds == {"agents"} and not _text_risk(text, kinds, p, approved=True):
            state = _agent_state(text)
            if state == "ask" and agent_approved(p, text.encode("utf-8", "replace"), direction):
                continue
            why += ". " + _agent_advice(p, state)
        if why:
            return p, why
    return None


def codex_files():
    """hooks.json и config.toml Codex: ~/.codex и $CODEX_HOME. CODEX_HOME роли codex-dev (STATE/codex-dev) — нет: его
    ведёт pantheon exec codex, хуков guard в нём нет."""
    folders, own = [os.path.join(G.HOME, ".codex")], os.environ.get("CODEX_HOME")
    if own and G._key(os.path.realpath(own)) != G._key(os.path.join(G.STATE_DIR, "codex-dev")):
        folders.append(own)
    return [os.path.realpath(os.path.join(d, x)) for d in folders for x in ("hooks.json", "config.toml")]


def protected():
    """Защищённые пути (realpath) для текущего HOME."""
    home = G.HOME
    return ([os.path.realpath(os.path.join(home, ".claude", x)) for x in CLAUDE_ITEMS] +
            [os.path.realpath(os.path.join(home, x)) for x in HOME_ITEMS] + codex_files())


PATH_LEN = 4096  # знаков в пути: длиннее ядро не откроет (PATH_MAX: 1024 на macOS, 4096 на Linux)
# только с начала слова и не длиннее PATH_LEN: иначе слово в 50 000 знаков разбирается квадратично (metis-1530)
SKILLS_DIR = re.compile(r"(?<![^\s'\"`;|&<>()=])[^\s'\"`;|&<>()=]{0,%d}\.claude/skills(?![\w.-])" % PATH_LEN, re.I)


def _moved_dirs(tool, tool_input, cwd, expand=None):
    """Папки, в которые переходит команда Bash (cd, chdir, pushd): относительный .claude/skills после них — уже оттуда.
    Относительный cd считаем и от cwd, и от прошлого cd; неразобранное (cd "$D") пропускаем. expand — как из слова и
    папки получить путь: по умолчанию настоящий (G._expand)."""
    out = []
    cmds = G.bash_analysis(tool_input.get("command") or "", cwd)[1] if tool == "Bash" else ()
    for t in [t for n, t in cmds if n in ("cd", "chdir", "pushd")][:20]:
        x = next((w for w in t if isinstance(w, str) and w and not w.startswith("-")), "")
        if x and len(x) <= PATH_LEN:
            out += [(expand or G._expand)(x, base) for base in dict.fromkeys([cwd, *out[-1:]])]
    return out


def _by_text(word, base):
    """Папка cd, как её считает оболочка: `..` снимает звено текста, а не папку, куда ведёт ссылка."""
    word = word.replace("${HOME}", G.HOME).replace("$HOME", G.HOME)
    return os.path.normpath(os.path.join(base, os.path.expanduser(word)))


def _logical_dirs(tool, tool_input, cwd):
    """Папки cd, которые настоящий путь не называет (metis-1592): после `cd .claude/skills/<ссылка>/..` оболочка стоит в
    .claude/skills, а realpath уводит к соседям цели ссылки. Пусто, если оба счёта сошлись, — то есть почти всегда."""
    real = {cwd, *_moved_dirs(tool, tool_input, cwd)}
    return [d for d in dict.fromkeys(_moved_dirs(tool, tool_input, cwd, _by_text)) if os.path.realpath(d) not in real]


# `cd /папка && одна команда` из простых слов: не выполнился cd — не выполнится и команда, значит писать она может только
# из новой папки. Кавычек, `$` (в том числе $OLDPWD), `~-`, `;`, `|`, `&`, `>`, шаблонов и второго && здесь нет
# Звено `..` в пути cd не сужает (metis-1580): bash считает его по тексту (логически), realpath — от цели ссылки
CD_THEN = re.compile(r"[ \t]*cd[ \t]+(/[\w./@%+-]*)[ \t]*&&((?:[\w./@%+,:= \t-]|~/)+)\Z")


def _cd_then(event, tool, tool_input, targets):
    """Цели команды без тех, что возможны только из старой папки. Разбор Bash держит надмножество: cd добавляет папку, а
    не заменяет, и `cd /p && cp a .claude/skills/x/y.md` судился ещё и как запись в навыки папки окна (metis-1530).
    Только убирает: остаётся то, что есть и у той же команды, запущенной прямо из новой папки. Другая форма — как было."""
    m = CD_THEN.match(tool_input.get("command") or "") if tool == "Bash" else None
    if not m or ".." in m[1].split("/"):
        return targets
    there = G.write_targets({**event, "cwd": m[1]}, tool, {**tool_input, "command": m[2]})[1]
    return targets if G.UNRESOLVED in there else [p for p in targets if p in there]


def _skill_roots(dirs=(), text=""):
    """Настоящие папки навыков, до которых путь после realpath уже не назовёт .claude/skills: сами папки skills и
    цели ссылок в них. Смотрим ~/.claude/skills, <папка>/.claude/skills для dirs (окно, проект, цель, папки cd —
    _moved_dirs) и всех папок над ними и папки skills, названные в text (команда Bash). → [(папка, сам ли навык)]."""
    tops = {os.path.join(G.HOME, ".claude", "skills")}
    dirs = [d for d in dirs if d and len(d) <= PATH_LEN]
    for d in dirs:
        while d and os.path.join(d, ".claude", "skills") not in tops:
            tops.add(os.path.join(d, ".claude", "skills"))
            d = os.path.dirname(d)
    for w in SKILLS_DIR.findall(text)[:50]:
        tops |= {G._expand(w, d) for d in dirs}
    out = []
    for top in tops:
        try:
            out += [(os.path.realpath(e.path), True) for e in os.scandir(top) if e.is_symlink()]
        except OSError:
            continue  # такой папки нет
        out.append((os.path.realpath(top), False))
    return out


def _skill_starts(p, roots):
    """Сколько первых частей пути p занимает папка навыков или навык по ссылке; [] — путь не в навыках."""
    key, parts = G._key, p.split("/")
    return [i + 2 for i, x in enumerate(parts[:-1]) if key(x) == ".claude" and key(parts[i + 1]) == "skills"] + [
        len(r.split("/")) for r, _ in roots if G._inside(p, [r])]


def _skill_plugin(p, roots=None):
    """Плагин в папке навыков: <…>/.claude/skills/<имя> с .claude-plugin/ Claude Code грузит как плагин — его хуки и
    mods (JS) идут вне песочницы и мимо PreToolUse. Закрыты сама .claude-plugin и любой файл папки, где она уже есть.
    Навык ссылкой — тоже: p уже настоящий путь, поэтому roots (_skill_roots) — цели ссылок; None — только ~/.claude."""
    starts = _skill_starts(p, _skill_roots() if roots is None else roots)
    if not starts:
        return False
    parts, first = p.split("/"), min(starts)
    return any(G._key(x) == ".claude-plugin" for x in parts[first:]) or any(
        os.path.lexists(os.path.join("/".join(parts[:n]), ".claude-plugin")) for n in range(first, len(parts) + 1))


def _skill_trees(cmds, cwd, targets, roots):
    """Дерево в папку навыков (cp -R, ditto, rsync, tar, unzip, wget -r, git clone): внутри может лежать .claude-plugin,
    а имён в дереве не видно — закрыто, есть ли там плагин сейчас или нет."""
    dests = _tree_dests(cmds, cwd, targets) + _unpack_dests(cmds, cwd, targets) + \
        _mirror_dests(cmds, cwd, targets) + _clone_dests(cmds, cwd)
    return [p for p in dict.fromkeys(dests) if _skill_starts(p, roots)]


def _settings_file(p, mkdir_only=False, own=(), roots=None):
    """Настройки, которые меняют разрешения, хуки или запускают код в любом репозитории: .claude/settings*.json,
    .claude/agents/ (роли проекта), сама папка .claude (цель записи, чьё последнее звено — .claude), .mcp.json,
    .git/hooks/… и .git/config. Внутри .claude остальное (worktrees/…) не защищено этим правилом.
    own — папки своего направления (metis-0841, own_folders): в них .claude/skills, commands и agents проекта не
    считаются защитой — их текст судит own_text_problem; .claude/hooks, settings и всё прочее — как без own.
    Плагин в папке навыков (_skill_plugin) закрыт везде, и в своём направлении; roots — _skill_roots."""
    if _skill_plugin(p, roots):
        return True
    key = G._key
    parent, base = os.path.split(p)
    # tar -x -C, unzip -d, wget -P дают цель «новый файл в папке» (ANY_FILE): смотрим саму папку
    last = os.path.basename(parent) if base == G.ANY_FILE else base
    if key(last) == ".claude" and not mkdir_only:  # пустую папку mkdir ничего не запускает
        return True  # сама папка <репо>/.claude как цель (cp -R x <репо>/.claude/, mv, tar -C, rsync): внутри settings и agents
    if key(base) in SETTINGS_NAMES and key(os.path.basename(parent)) == ".claude":
        return True
    if key(base) == ".mcp.json":
        return True
    parts = [key(x) for x in p.split("/")]
    # роли проекта: `<репо>/.claude/agents/<имя>.md` перекрывает пользовательскую роль (metis-0057), в том числе
    # в worktree `.claude/worktrees/<x>/.claude/agents/`; сама папка тоже (mkdir). Хуки, навыки и команды проекта
    # запускаются или читаются как инструкции так же (metis-0177); ~/.claude здесь пропускаем — его судит
    # CLAUDE_ITEMS (hooks, commands; skills там нет)
    home_claude = key(os.path.realpath(os.path.join(G.HOME, ".claude")))
    for i, x in enumerate(parts[:-1]):
        if x == ".claude" and (parts[i + 1] == "agents" or parts[i + 1] in PROJECT_ITEMS
                               and "/".join(parts[:i + 1]) != home_claude):
            here = "/".join(parts[:i + 1])
            if own and parts[i + 1] in OWN_ITEMS and here != home_claude and G._inside(here, own):
                continue  # своё направление: навык, команда или роль проекта — дальше судит текст
            return True
    for i, x in enumerate(parts[:-1]):
        if x == ".git" and (parts[i + 1] == "hooks" or (parts[i + 1] == "config" and i + 2 == len(parts))):
            return True
    return False


# команда — одна простая mkdir (или install -d) без составных частей: создать пустую папку .claude можно (settings и
# agents в неё кладут cp, mv, tar, rsync — они по-прежнему отказ)
MKDIR_ONLY = re.compile(r"\s*(?:g?mkdir|g?install\s+-d)\b[^;&|<>\n$`()]*\Z")

# Копии дерева: в папку-цель ложится поддерево с любыми именами, в том числе .claude/settings.json (metis-0177)
TREE_COPY = {"ditto", "rsync"}
TREE_COPY_FLAG = {"cp": "rRa", "gcp": "rRa", "scp": "r"}
# git clone: опции со значением отдельным словом
CLONE_OPT_ARG = {"-o", "--origin", "-b", "--branch", "-u", "--upload-pack", "--reference", "--reference-if-able",
                 "--separate-git-dir", "--depth", "--shallow-since", "--shallow-exclude", "-c", "--config",
                 "--server-option", "-j", "--jobs", "--template", "--filter", "--bundle-uri", "--ref-format"}


# metis-0823: слова настроек репозитория в слове неразобранной цели (без подстановок) — отказ: <репо>/.claude как
# цель и его settings, agents, hooks, skills, commands; .mcp.json; .git/hooks и .git/config. «.claude/worktrees/…» — нет
PROTECTED_WORDS = re.compile(r"\.claude(?:/(?:settings|agents|hooks|skills|commands)|/?(?![\w./-]))|\.mcp\.json|"
                             r"\.git/(?:hooks|config)", re.I)


def _unres_risky(d):
    """metis-0823 (Б2 ревью #330): неразобранное имя в папке d может стать защищённым файлом прямо в ней —
    `.git/$(echo config)`, `./$(echo .mcp.json)`. Такая папка: .git или папка, где прямо лежат настройки репозитория
    (.git, .claude, .mcp.json: корень репозитория, вложенный проект). Подпапки worktree (out/, src/), $TMPDIR и кэш
    окна — нет. Папку, где прямо лежит путь из protected() (~/.claude, ~), unresolved_dirs уже не пускает: корни,
    над зонами, он отбрасывает."""
    if G._key(os.path.basename(d)) == ".git":
        return True
    return any(os.path.lexists(os.path.join(d, x)) for x in (".git", ".claude", ".mcp.json"))


def _repo_or_above(t):
    """Папка — репозиторий (в ней .git или .claude) или папка над репозиториями (такой у неё ребёнок; во временных
    папках детей не смотрим). Дерево, положенное сюда, может принести <репо>/.claude/settings.json или agents."""
    if not os.path.isdir(t):
        return False
    if any(os.path.lexists(os.path.join(t, x)) for x in (".git", ".claude")):
        return True
    if G._inside(t, G.TEMP_ROOTS):
        return False
    try:
        names = sorted(os.listdir(t))[:2000]
    except OSError:
        return False
    return any(os.path.lexists(os.path.join(t, n, x)) for n in names for x in (".git", ".claude"))


def _recursive(texts, flags):
    """Есть флаг рекурсии: --recursive, --archive или короткий набор с одной из букв flags (-R, -a, -av)."""
    return any(x and (x in ("--recursive", "--archive") or x[:1] == "-" and x[1:2] != "-" and set(x[1:]) & set(flags))
               for x in texts)


def _moved(cmds):
    return any(n in ("cd", "chdir", "pushd", "popd") for n, _ in cmds)


def _cd_dirs(cmds, cwd):
    """Папки, где может идти команда: папка события и цель каждого cd/chdir/pushd (относительная — от всех уже
    известных: `cd app && cd ..`; без аргумента — HOME). Объединение, как у разбора Bash, а не порядок: для команд,
    чьих целей разбор Bash не знает (7z), metis-0194. Неразобранная цель (`cd "$X"`) пропущена."""
    out = [cwd]
    for n, t in cmds:
        if n not in ("cd", "chdir", "pushd"):
            continue
        arg = next((x for x in t if x is None or not x.startswith("-") or x == "-"), "$HOME")
        if arg is None or arg == "-":
            continue  # `cd -` — прошлая папка, она уже в списке
        out += [p for p in (G._expand(arg, d) for d in list(out)) if p not in out]
    return out


def _tree_dests(cmds, cwd, targets):
    """Папки, в которые команда копирует дерево (cp -R, ditto, rsync -r/-a или источник «папка/», scp -r): последний
    операнд или -t. rsync без рекурсии и без «/» в конце источника кладёт отдельные файлы — это не дерево. После cd
    относительный путь не вычислить — тогда все цели-папки."""
    moved = _moved(cmds)
    out = []
    for name, texts in cmds:
        base = os.path.basename((name or "").rstrip("/"))
        flags = TREE_COPY_FLAG.get(base)
        if base not in TREE_COPY and not (flags and _recursive(texts, flags)):
            continue
        if any(x is None for x in texts):
            continue  # не разобрать — уже UNRESOLVED среди целей
        dest = None
        for i, x in enumerate(texts):
            if x in ("-t", "--target-directory") and i + 1 < len(texts):
                dest = texts[i + 1]
            elif x.startswith("--target-directory="):
                dest = x.split("=", 1)[1]
        ops = _rsync_operands(texts) if base == "rsync" else [x for x in texts if not x.startswith("-")]
        if base == "rsync" and not _rsync_tree(texts) and not any(
                _dir_src(x) for x in (ops if dest else ops[:-1])):
            continue  # rsync a.txt . — отдельный файл, а не дерево
        dest = dest or (ops[-1] if len(ops) > 1 else None)
        if not dest or re.match(r"[^/]*:", dest):
            continue  # нет цели или удалённая (host:path)
        w = dest.replace("${HOME}", G.HOME).replace("$HOME", G.HOME)
        if moved and not os.path.isabs(os.path.expanduser(w)):
            out += [p for p in targets if os.path.isdir(p)]
        else:
            out.append(G._expand(w, cwd))
    return out


# rsync: опции со значением отдельным словом — их значение не операнд (`rsync -a src/ . --exclude x`: папка — «.», metis-0194)
RSYNC_VALUE_OPTS = {"--exclude", "--include", "--filter", "-f", "--exclude-from", "--include-from", "--files-from",
                    "--log-file", "-e", "--rsh", "--rsync-path", "--port", "--timeout", "--contimeout", "--partial-dir",
                    "--temp-dir", "-T", "--compare-dest", "--copy-dest", "--link-dest", "--backup-dir", "--suffix",
                    "--chmod", "--chown", "--info", "--debug", "--max-size", "--min-size", "--bwlimit", "--out-format",
                    "--password-file", "--address", "--sockopts", "--modify-window", "-B", "--block-size", "--iconv",
                    "--usermap", "--groupmap", "--checksum-choice", "--cc", "--skip-compress", "--outbuf"}


def _rsync_operands(texts):
    out, skip = [], False
    for x in texts:
        if skip:
            skip = False
        elif x in RSYNC_VALUE_OPTS:
            skip = True
        elif not x.startswith("-"):
            out.append(x)
    return out


def _rsync_tree(texts):
    """rsync копирует дерево: рекурсия (-r, -a), относительные пути (-R, --relative, --files-from — они подразумевают -R:
    `rsync -R .claude/settings.json .` кладёт .claude/ в корень, metis-0194)."""
    return _recursive(texts, "raR") or any(x == "--relative" or x.startswith("--files-from") for x in texts)


def _dir_src(x):
    """Источник — папка: «.», «..», «папка/», «папка/.» или «папка/..» (без рекурсии rsync -d/--dirs кладёт её
    содержимое — судим как дерево)."""
    return x in (".", "..") or x.endswith(("/", "/.", "/.."))


def _opt_dests(texts, short, long=()):
    """Значения опции: «-C X», «-CX», «--directory X», «--directory=X»."""
    out = []
    for i, x in enumerate(texts):
        if x in (short,) + tuple(long) and i + 1 < len(texts):
            out.append(texts[i + 1])
        elif x.startswith(short) and len(x) > len(short) and not x.startswith("--"):
            out.append(x[len(short):])
        else:
            out += [x.split("=", 1)[1] for n in long if x.startswith(n + "=")]
    return out


def _unpack_dests(cmds, cwd, targets):
    """Папки, в которые распаковщик кладёт дерево с любыми именами: tar -x (-C, --directory), unzip (-d), ditto -x
    (последний операнд); без папки — cwd. Только они закрывают репозиторий и папку над ним целиком: curl -O, wget,
    patch, rsync одного файла кладут файлы с известными именами, их судят обычные правила (metis-0177)."""
    moved = _moved(cmds)
    out = []
    for name, texts in cmds:
        base = os.path.basename((name or "").rstrip("/"))
        if any(x is None for x in texts):
            continue  # не разобрать — уже UNRESOLVED среди целей
        if base in ("tar", "gtar", "bsdtar"):
            first = texts[0] if texts else ""
            modes = set(first) if first and not first.startswith("-") else set()
            for x in texts:
                if x.startswith("-") and not x.startswith("--"):
                    modes |= set(x[1:])
            if "x" not in modes and not {"--extract", "--get"} & set(texts):
                continue
            dests = _opt_dests(texts, "-C", ("--directory",)) or ["."]
        elif base == "unzip":
            if _unzip_lists(texts):
                continue  # unzip -l/-t/-Z/-v/-p — только список, проверка или вывод в stdout: файлов нет
            dests = _opt_dests(texts, "-d") or ["."]
        elif base in SEVEN_ZIP and next((x for x in texts if not x.startswith("-")), None) in ("x", "e"):
            dests = _opt_dests(texts, "-o") or ["."]  # 7z x a.7z -o<папка>; без -o — cwd (metis-0194)
            if moved:  # разбор Bash 7z не знает — целей «…» нет: относительную папку судим от каждой папки cd
                for d in dests:
                    w = d.replace("${HOME}", G.HOME).replace("$HOME", G.HOME)
                    out += [G._expand(w, c) for c in _cd_dirs(cmds, cwd)]
                continue
        elif base == "ditto" and any(x[:1] == "-" and x[1:2] != "-" and "x" in x for x in texts):
            ops = [x for x in texts if not x.startswith("-")]
            dests = ops[-1:] if len(ops) > 1 else []
        else:
            continue
        for d in dests:
            w = d.replace("${HOME}", G.HOME).replace("$HOME", G.HOME)
            if moved and not os.path.isabs(os.path.expanduser(w)):
                out += [os.path.dirname(p) for p in targets if os.path.basename(p) == G.ANY_FILE]
            else:
                out.append(G._expand(w, cwd))
    return out


SEVEN_ZIP = ("7z", "7za", "7zz", "7zr")


def _unzip_lists(texts):
    """unzip с буквой -l, -t, -Z, -v или -p: список, проверка или вывод в stdout — файлы не пишутся. Значение -d
    (слитно «-dПАПКА» или отдельным словом) не считается буквами."""
    letters = set()
    for x in texts:
        if x.startswith("-") and not x.startswith("--") and not x.startswith("-d"):
            letters |= set(x[1:])
    return bool(letters & set("ltZvp"))


def _mirror_dests(cmds, cwd, targets):
    """wget -r / -m (--mirror): сайт кладёт дерево с путями из адреса (…/.claude/settings.json → ./.claude/…; с -nH
    без папки хоста). Папка — -P или cwd (metis-0194). Одиночная загрузка (curl -O, wget без -r) — файл с известным
    именем, её судят обычные правила."""
    moved = _moved(cmds)
    out = []
    for name, texts in cmds:
        if os.path.basename((name or "").rstrip("/")) != "wget" or any(x is None for x in texts):
            continue
        if not (_recursive(texts, "rm") or "--mirror" in texts):
            continue
        for d in _opt_dests(texts, "-P", ("--directory-prefix",)) or ["."]:
            w = d.replace("${HOME}", G.HOME).replace("$HOME", G.HOME)
            if moved and not os.path.isabs(os.path.expanduser(w)):
                # цель wget у разбора Bash — «<папка>/…» от каждой папки cd (metis-0194)
                out += [os.path.dirname(p) for p in targets if os.path.basename(p) == G.ANY_FILE]
            else:
                out.append(G._expand(w, cwd))
    return out


def _git_targets(cmds, cwd):
    """git checkout и git restore переписывают пути в рабочей копии из индекса или коммита: `git checkout -- .claude/…`
    поверх защищённого файла (metis-0194). Операнды — пути (и имена веток: лишняя проверка безвредна). Только
    --staged меняет индекс, а не рабочую копию, — его не судим. `.` и папка репозитория — можно (решение лида по
    ревью #204): возвращают только то, что уже в git, как reset --hard и checkout ветки."""
    out = []
    for name, texts in cmds:
        if os.path.basename((name or "").rstrip("/")) != "git" or any(x is None for x in texts):
            continue
        parsed = G._git_sub(texts)
        if not parsed or parsed[1] not in ("checkout", "restore"):
            continue
        gdir, sub, args = parsed
        if sub == "restore" and ("--staged" in args or "-S" in args) and not ("--worktree" in args or "-W" in args):
            continue
        base = G._expand(gdir, cwd) if gdir else cwd
        out += [G._expand(x, base) for x in args if x != "--" and not x.startswith("-")]
    return out


def _clone_dests(cmds, cwd):
    """Куда git clone кладёт репозиторий: второй операнд или имя из адреса."""
    out = []
    for name, texts in cmds:
        if os.path.basename((name or "").rstrip("/")) != "git":
            continue
        parsed = G._git_sub(texts)
        if not parsed or parsed[1] != "clone":
            continue
        gdir, _, args = parsed
        ops, skip = [], False
        for x in args:
            if skip:
                skip = False
            elif x is None or not x.startswith("-") or x == "-":
                ops.append(x)
            elif x in CLONE_OPT_ARG:
                skip = True
        if len(ops) < 2 and (not ops or ops[0] is None):
            continue
        dest = ops[1] if len(ops) > 1 else re.sub(r"\.git\Z", "", re.split(r"[/:]", ops[0].rstrip("/"))[-1])
        if dest is None:
            continue
        out.append(G._expand(dest, G._expand(gdir, cwd) if gdir else cwd))
    return out


def _codex_command(event, tool, tool_input):
    """Команда codex, которая выключает его хуки или правит config.toml, — причина отказа или None (metis-1714)."""
    cmd = tool_input.get("command") or ""
    if tool != "Bash" or "codex" not in cmd.lower():
        return None
    import codex_cli
    return codex_cli.problem(cmd, os.path.realpath(event.get("cwd") or os.getcwd()))


def check_protect_config(event, tool, tool_input):
    if os.environ.get("GUARD_CODEX") == "1":   # событие Codex от codex_gate.py: ещё проверки, для любой роли
        import codex_rules
        why = codex_rules.problem(event, tool, tool_input)
        if why:
            return why
    if os.environ.get("GUARD_KIMI") == "1":   # то же для kimi_gate.py
        import kimi_rules
        why = kimi_rules.problem(event, tool, tool_input)
        if why or tool in kimi_rules.READS:
            return why
    role, sub, pdir = G.who(event)
    if not (G.is_pantheon_role(role) or sub):
        return None  # ваша сессия без роли или ваша собственная роль главной сессии
    if not sub and G.privileged(G.load_policy(), "metis-pantheon", role, pdir):
        return None
    why = _codex_command(event, tool, tool_input)
    if why:
        return why
    cwd, targets = G.write_targets(event, tool, tool_input)
    # metis-0823: неразобранная цель проходит, только если её папка в $TMPDIR, кэше окна или своей worktree —
    # и эту папку судят как обычную цель
    dirs = G.unresolved_dirs(event, tool, tool_input, protected(), PROTECTED_WORDS) if G.UNRESOLVED in targets else []
    if dirs is None:
        return G.UNRESOLVED_REASON + G.UNRESOLVED_SAFE
    if any(_unres_risky(d) for d in dirs):
        return (G.UNRESOLVED_REASON + G.UNRESOLVED_SAFE + " Корень репозитория, .git и папка с защитами — тоже отказ: "
                "имя из подстановки может оказаться .mcp.json или config. Пиши в подпапку (`out/$f`) или в $TMPDIR.")
    logical = _logical_dirs(tool, tool_input, cwd)
    targets += [p for d in logical for p in G.write_targets({**event, "cwd": d}, tool, tool_input)[1]]
    targets = [p for p in dict.fromkeys(targets) if p != G.UNRESOLVED] + dirs
    prot = protected()
    named = os.path.join(cwd, tool_input.get("file_path") or tool_input.get("notebook_path") or "")
    roots = _skill_roots([cwd, pdir, os.path.normpath(named), *_moved_dirs(tool, tool_input, cwd), *logical],
                         tool_input.get("command") or "")
    mk = tool == "Bash" and bool(MKDIR_ONLY.match(tool_input.get("command") or ""))
    bad = [p for p in _cd_then(event, tool, tool_input, targets)
           if G._inside(p, prot) or _settings_file(p, mk, roots=roots) or any(G._inside(x, [p]) for x in prot)]
    # metis-0841: навыки, команды и роли проекта в папках своего направления — координатору и лиду, если текст
    # не даёт прав и не запускает код (own_text_problem). Копии дерева, распаковка, git checkout и clone ниже судят
    # без этого исключения: их текста не видно
    own = own_folders(role, sub, pdir) if bad else []
    dev = sub and role in DEV_ROLES
    opened = [p for p in bad if own and (not dev or _dev_skill_only(p, own)) and not G._inside(p, prot) and not any(G._inside(x, [p]) for x in prot)
              and not _settings_file(p, mk, own, roots)]
    bad = [p for p in bad if p not in opened]
    if tool == "Bash":
        cmds = G.bash_analysis(tool_input.get("command") or "", cwd)[1]
        bad += [p for p in _tree_dests(cmds, cwd, targets) if _repo_or_above(p) and p not in bad]
        # распаковка и зеркало кладут дерево и в саму папку .claude (7z x -o<репо>/.claude, metis-0194)
        bad += [p for p in _unpack_dests(cmds, cwd, targets) + _mirror_dests(cmds, cwd, targets) if p not in bad and (
            _repo_or_above(p) or _settings_file(p) or G._inside(p, prot))]
        bad += [p for p in _skill_trees(cmds, cwd, targets, roots) if p not in bad]
        bad += [p for p in _git_targets(cmds, cwd) if p not in bad and (
            G._inside(p, prot) or _settings_file(p) or any(G._inside(x, [p]) for x in prot))]
        bad += [p for p in _clone_dests(cmds, cwd) if p not in bad and (
            G._inside(p, prot) or _settings_file(p) or any(G._inside(x, [p]) for x in prot))]
    if not bad and opened:
        problem = own_text_problem(event, tool, tool_input, opened, own)
        if problem:
            what = ("навыки (.claude/skills) своей worktree" if dev else "навыки, команды и роли своего проекта")
            return (f"Правило protect-config: роль «{role}» правит {what}, но не то, что "
                    f"даёт права, запускает код без вопроса или подменяет роль Пантеона: "
                    f"{problem[0].replace(G.HOME, '~')} — {problem[1]}. Во frontmatter навыка и команды можно только "
                    "name, description, argument-hint, when_to_use, disable-model-invocation, user-invocable, version, "
                    "license, compatibility, metadata, у роли — name, description, model, color, effort, maxTurns, простыми строками «ключ: "
                    "значение», и у роли — строка tools из Read, Grep, Glob (без неё роль берёт все инструменты). Остальное "
                    "(allowed-tools, hooks, другой tools, permissionMode…), строки !`…` и ```!, роль с "
                    "именем роли Пантеона правит только metis-pantheon после «да» владельца — "
                    + ("убери это из навыка, а нужную правку опиши лиду в отчёте." if dev else
                       "опиши правку файлом в ~/ai/pantheon/directions/metis-pantheon/inbox/."))
        return None
    if not bad:
        return None
    if dev and own:
        return (f"Правило protect-config: разработчик «{role}» (субагент) правит только навыки своей worktree "
                f"своего направления ({', '.join(p.replace(G.HOME, '~') for p in bad[:3])} — нельзя): "
                "<папка направления>/.claude/worktrees/<имя>/.claude/skills/…, текстом через Write или Edit. "
                "Основная копия проекта, .claude/commands, .claude/agents, .claude/hooks и настройки для него закрыты — "
                "правь навык в своей worktree, а остальное передай лиду в отчёте.")
    return (f"Правило protect-config: роль «{role or 'субагент'}»{' (субагент)' if sub else ''} не правит защиты "
            f"({', '.join(p.replace(G.HOME, '~') for p in bad[:3])}): хуки, роли (в том числе проекта: <репо>/.claude и .claude/agents), плагины, policy.toml, настройки, "
            "sync.sh и ~/.zshrc меняет только metis-pantheon в своей сессии после «да» владельца. "
            "Дерево в сам репозиторий или выше (tar -C, unzip -d, cp -R, rsync) и в папку навыков — тоже защита: распакуй в "
            "другую подпапку или назови точный файл (cp a.txt <репо>/a.txt). "
            "Нужна правка — опиши её координатору metis-pantheon файлом в ~/ai/pantheon/directions/metis-pantheon/inbox/.")


# metis-0883 (Д1 ревью #347): песочница окна направления не закрывает .claude/agents в его папках, а запись туда
# скриптом или git (python, git checkout <ветка>, stash, merge) проверка выше не видит — у неё нет текста. После
# каждой команды Bash (PostToolUse) роли со своими папками (own_folders) судят тем же _text_risk файлы *.md в
# <папка>/.claude/agents, <папка>/<подпапка>/.claude/agents и <папка>/.claude/worktrees/<имя>/.claude/agents, которые
# изменились с прошлой проверки этой сессии. «Изменился» — st_ctime файла (или цели ссылки) новее метки
# STATE/guard-agents/<session_id>: ctime ставит ядро, ни touch, ни cp -p, ни git его назад не вернут. Метки нет —
# первая проверка сессии, окно AFTER_FIRST с. Пути защит (protected: ~/.claude/agents — собранные роли) не судятся:
# их держит проверка до хода. Находка — решение block с причиной агенту (команда уже выполнена) и строка в
# logs/guard-agents.log. Одобренный владельцем файл (agent_approved) — не находка. Повторы (27.12: 1 651 отказ на два
# файла — отметка стояла, и каждая команда Bash каждого субагента сессии получала тот же отказ): неодобренный, но
# годный к одобрению текст называется агенту один раз за сессию (все новые находки команды — сразу), в журнал и
# alerts.md — один раз на (путь, sha256), STATE/guard-agents/seen. Что одобрить нельзя (имя роли Пантеона, форма YAML), — отказ после каждой команды, пока
# не исправлено, но запись и тревога — тоже одна. Файл, байт в байт равный тому же пути в слитой ветке origin (_as_merged, metis-1444), —
# не правка: так приходят роли из git в новую worktree. Но гаснет так только то, что можно одобрить или исправить
# написанием: ссылку refs/remotes/origin/* команда может подменить, поэтому hard и hooks с mcpServers (refused)
# называются и при равенстве (metis-1555). Это защита от ошибки, а не от намеренного обхода (README guard).
AFTER_FIRST = 600  # с: окно первой проверки сессии, когда метки ещё нет
AFTER_LIMIT = 2000  # файлов за одну проверку; дальше не судятся
AFTER_SID = re.compile(r"[0-9A-Za-z][0-9A-Za-z_-]{7,127}")


def _agents_dirs(folders):
    """Папки .claude/agents папок направления: в самой папке, в подпапке первого уровня (вложенный проект) и в
    worktree (.claude/worktrees/<имя>). Пути защит — нет."""
    prot, seen = protected(), set()
    for f in folders:
        roots = [f]
        for sub in (f, os.path.join(f, ".claude", "worktrees")):
            try:
                roots += [e.path for e in os.scandir(sub) if e.is_dir(follow_symlinks=False)]
            except OSError:
                pass
        for r in roots:
            d = os.path.realpath(os.path.join(r, ".claude", "agents"))
            if d not in seen and os.path.isdir(d) and not G._inside(d, prot):
                seen.add(d)
                yield d


def _changed_agents(folders, since):
    """Файлы *.md в .claude/agents папок направления, у которых ctime (свой или цели ссылки) новее since."""
    n = 0
    for d in _agents_dirs(folders):
        for top, _dirs, files in os.walk(d):
            for name in files:
                if not name.casefold().endswith(".md"):
                    continue
                n += 1
                if n > AFTER_LIMIT:
                    return
                p = os.path.join(top, name)
                try:
                    ct = os.lstat(p).st_ctime
                    if os.path.exists(p):
                        ct = max(ct, os.stat(p).st_ctime)
                except OSError:
                    continue
                if ct > since:
                    yield p


MERGED_REFS = ("refs/remotes/origin/HEAD", "refs/remotes/origin/main", "refs/remotes/origin/master")


def _as_merged(p):
    """metis-1444: файл роли — обычный файл в git, и его байты равны тому же пути в слитой ветке origin (первая
    из MERGED_REFS, что есть). Так файл, который git checkout только что выписал в новую worktree, — не правка.
    Сверка — не с HEAD: коммит в той же команде и checkout ветки с непроверенной ролью дают совпадение с HEAD.
    Байты сравниваются здесь (git cat-file blob), а не hash-object: тот запускает фильтры .gitattributes. Любой
    сбой git, ссылка, нет origin — False (файл судится как прежде)."""
    import subprocess
    if os.path.islink(p) or not os.path.isfile(p):
        return False
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    d = os.path.dirname(os.path.realpath(p))

    def git(*args):
        return subprocess.run(["git", "-C", d, "-c", "core.fsmonitor=false", *args], capture_output=True,
                              env=env, timeout=5, stdin=subprocess.DEVNULL)
    try:
        top = git("rev-parse", "--show-toplevel")
        if top.returncode:
            return False
        rel = os.path.relpath(os.path.realpath(p), os.path.realpath(top.stdout.decode().strip()))
        if rel.startswith(".."):
            return False
        for ref in MERGED_REFS:
            if git("rev-parse", "--verify", "-q", ref).returncode == 0:
                blob = git("cat-file", "blob", f"{ref}:{rel}")
                if blob.returncode:
                    return False
                with open(p, "rb") as fh:
                    return fh.read() == blob.stdout
    except (OSError, subprocess.SubprocessError, UnicodeDecodeError):
        return False
    return False


def _seen_path(key, digest):
    return os.path.join(G.STATE_DIR, "guard-agents", "seen", _sha(f"{key}\0{digest}".encode("utf-8", "replace")))


def _agent_seen(key, digest):
    """Что уже сделано по находке (путь, sha256): «log» — строка журнала, «alert» — тревога, session_id — названа ей."""
    try:
        with open(_seen_path(key, digest), encoding="utf-8") as fh:
            return set(fh.read().split())
    except (OSError, ValueError):
        return set()


def _agent_mark(key, digest, marks):
    """Дописать отметки — после самих записей: сбой записи не должен заглушить находку."""
    p = _seen_path(key, digest)
    try:
        os.makedirs(os.path.dirname(p), mode=0o700, exist_ok=True)
        fd = os.open(p, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "ab") as fh:
            fh.write("".join(f"{m}\n" for m in sorted(marks)).encode())
    except OSError as e:
        G.log_failure("agent_mark", e)


def _agent_log(sid, role, p, why):
    """Строка в logs/guard-agents.log → записана ли."""
    log = os.path.join(G.STATE_DIR, "logs", "guard-agents.log")
    try:
        os.makedirs(os.path.dirname(log), exist_ok=True)
        with open(log, "a", encoding="utf-8") as fh:
            fh.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S')}\t{sid}\t{role or '-'}\t{p}\t{why}\n")
        return True
    except OSError as e:
        G.log_failure("agent_log", e)
        return False


def _agent_alert(p, direction, state):
    """Одна строка в alerts.md о неодобренном агенте проекта → записана ли. Подпись — путь без worktree, в команде —
    настоящий путь файла: в main его может не быть или текст там другой. Текста файла в строке нет (данные проекта,
    Markdown), знаки пути вне простых — «?», и тогда команды нет. Сбой — в журнал сбоев: команда уже выполнена."""
    path, key = _tilde(p), re.sub(r"[^\w.~/ -]", "?", agent_key(p) or p)
    text = ("одобрить такой нельзя, причина — в logs/guard-agents.log" if state == "hard" else
            NOT_GRANTED_TEXT if state == "refused" else
            SPELLED_TEXT if state == "spelled" else
            f"владелец одобряет один раз: pantheon packs approve-agent {path}" if re.fullmatch(r"[\w.~/-]+", path) else
            "владелец одобряет один раз: pantheon packs approve-agent <файл>, путь — в logs/guard-agents.log")
    try:
        fd = os.open(os.path.join(G.PANTHEON, "alerts.md"), os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW,
                     0o644)
        with os.fdopen(fd, "ab") as fh:
            fh.write(f"{time.strftime('%Y-%m-%d %H:%M')} · guard · {direction}: агент проекта {key} не одобрен — "
                     f"{text}\n".encode("utf-8"))
        return True
    except OSError as e:
        G.log_failure("agent_alert", e)
        return False


def _agent_problems(own, since, direction):
    """[(путь, причина, вид, sha256)] изменённых файлов ролей проекта, которые _text_risk не пропускает, а владелец не
    одобрял. Вид: hard — одобрить нельзя, исправить сейчас; refused, spelled, ask — см. _agent_state. Равенство слитой
    ветке (_as_merged) гасит только spelled и ask: ссылку origin можно подменить (metis-1555)."""
    bad = []
    for p in _changed_agents(own, since):
        data = _read_bytes(p)
        text = None if data is None else data.decode("utf-8", "replace")
        why = "текст не прочесть" if text is None else _text_risk(text, {"agents"}, p)
        if not why:
            continue
        # ссылку вместо файла не одобряют: её цель сменится мимо проверки
        if text is None or os.path.islink(p) or _text_risk(text, {"agents"}, p, approved=True):
            state = "hard"
        else:
            state = _agent_state(text)
        if (state == "ask" and agent_approved(p, data, direction)) or (state in ("ask", "spelled") and _as_merged(p)):
            continue
        bad.append((p, why, state, _sha(data) if data is not None else "-"))
    return bad


def _agent_named(bad, direction, sid, role):
    """Записать находки в журнал и тревоги и отобрать те, что называем агенту: [(путь, причина, вид, есть ли тревога)].
    Копии одного текста в разных worktree — одна находка; hard называется каждый раз и каждым файлом."""
    named, done = [], set()
    for p, why, state, digest in bad:
        key = agent_key(p) or p
        copy = (key, digest) in done
        if copy and state != "hard":
            continue
        done.add((key, digest))
        seen = _agent_seen(key, digest)
        have = set(seen)
        if "log" in seen or _agent_log(sid, role, p, why):
            have.add("log")
        if "alert" in seen or (not copy and _agent_alert(p, direction, state)):
            have.add("alert")
        if state == "hard" or sid not in seen:
            named.append((p, why, state, "alert" in have))
            have.add(sid)
        if have - seen:
            _agent_mark(key, digest, have - seen)
    return named


def agents_after(event):
    """PostToolUse Bash: находки [(путь, причина, вид, есть ли тревога)] среди изменённых файлов ролей проекта — все новые
    сразу — или None. Метка сессии сдвигается на начало этой проверки, если не осталось того, что одобрить нельзя."""
    role, sub, pdir = G.who(event)
    sid = event.get("session_id")
    if not (G.is_pantheon_role(role) or sub) or not (isinstance(sid, str) and AFTER_SID.fullmatch(sid)):
        return None
    if not sub and G.privileged(G.load_policy(), "metis-pantheon", role, pdir):
        return None
    own = own_folders(role, sub, pdir)
    if not own:
        return None
    mark = os.path.join(G.STATE_DIR, "guard-agents", sid)
    now = time.time()
    try:
        since = os.lstat(mark).st_mtime
    except OSError:
        since = now - AFTER_FIRST
    direction = G.direction_of(G.load_domains(), pdir)[0]
    bad = _agent_problems(own, since, direction)
    named = _agent_named(bad, direction, sid, role)
    # то, что одобрить нельзя, метку не двигает: пока файл не исправлен, каждая следующая команда Bash получает отказ
    t = since if any(b[2] == "hard" for b in bad) else now
    try:
        os.makedirs(os.path.dirname(mark), mode=0o700, exist_ok=True)
        os.close(os.open(mark, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600))
        os.utime(mark, (t, t), follow_symlinks=False)
    except OSError as e:   # находки всё равно называем
        G.log_failure("agents_after_mark", e)
    return named or None


def agents_after_reason(found):
    """Причина для агента по находкам agents_after."""
    out = ["Правило protect-config (после хода, metis-0883)."]
    hard = [f for f in found if f[2] == "hard"]
    soft = [f for f in found if f[2] != "hard"]
    if hard:
        out.append("Команда изменила роль проекта: " + "; ".join(f"{_tilde(p)} — {why}" for p, why, *_ in hard)
                   + ". Такую роль правит только metis-pantheon после «да» владельца. Убери файл или верни прежний текст "
                   "через Write/Edit (их проверяют до записи) и не пиши в .claude/agents скриптом или git; нужна правка — "
                   "опиши её файлом в ~/ai/pantheon/directions/metis-pantheon/inbox/.")
    if soft:
        out.append("Агент проекта не одобрен владельцем: " + "; ".join(
            f"{_tilde(p)} — {why}, " + (NOT_GRANTED_TEXT if state == "refused" else
                                        SPELLED_TEXT if state == "spelled" else
                                        f"команда одобрения — `pantheon packs approve-agent {_tilde(p)}`")
            for p, why, state, _ in soft) + ".")
        out.append("Команда выполнена, результат верный; об этом тексте в этой сессии больше не напомню. Файл пришёл из "
                   "git (новая worktree, checkout) — ничего с ним не делай, работай дальше. Его изменила твоя команда — "
                   "верни прежний текст или, если правка нужна, передай это координатору или Зевсу.")
        if all(alerted for *_, alerted in soft):
            out.append("Строка для Зевса в alerts.md записана.")
        else:
            out.append("Строку в alerts.md записать не удалось — скажи об агенте координатору или Зевсу в отчёте.")
    return " ".join(out)
