"""Одобрение агента проекта владельцем — один раз на текст файла (решение владельца 27.12).

guard не пропускает файл `<проект>/.claude/agents/<имя>.md`, у которого во frontmatter есть `tools` не только для
чтения или его нет совсем (роль берёт все инструменты), permissionMode и прочие ключи вне списка (guard/hooks/protect_config.py). Одобренный текст —
пропускает: запись [[agent]] в ~/.claude/pantheon/agents.toml — направление, путь от HOME без .claude/worktrees/<имя> и
sha256 всего файла. Любая правка файла меняет sha256, и одобрение нужно снова.

  pantheon packs approve-agent <файл> [--from <черновик>] [--task ID] [--why "зачем"]
        файл — путь агента в проекте; --from — его будущий текст, если в проект он ещё не записан; черновик держать до применения
        заявки: проход сверяет с ним байты, нет файла — отказ. Команда кладёт заявку
        owner-edit (lib/owner_edit.py): вопрос Зевсу «[id] …» или Touch ID, пишет плановый проход. Роль agents.toml не
        пишет: ~/.claude/pantheon закрыт ей guard и песочницей.

Текст агента лежит в заявке целиком, и проход верит только ему: сам считает sha256, сам собирает новый agents.toml на
нынешнем его тексте (две заявки подряд применяются обе) и сам составляет вопрос: инструменты, права словами, прочие ключи
дословно, сколько строк текста не показано и где он лежит. По этому пути (source) лежит ровно текст заявки — проход
сверяет байты, сменились — отказ. Своё описание или хеш роль подставить не может.
Судит текст код guard (load_guard) — тот же, что в хуке: имя роли Пантеона, динамическая команда и форма YAML мимо
простой одобрению не подлежат. Сверх него отказ, если вопрос показал бы не то, что возьмёт Claude Code: якорь, алиас или
«<<» в любом ключе, другое написание или повтор name и ключей прав, tools не простым списком. hooks и mcpServers
одобрением не выдаются: их команды ссылаются на скрипты, которые sha256 файла не закрывает.
"""
import json
import os
import re
import sys
import tomllib

P = O = None  # модули pantheon и owner_edit — ставит set_core()


def set_core(core, owner):
    global P, O
    P, O = core, owner


TEXT_MAX = 64 * 1024     # текст агента в заявке
EXTRA_MAX = 1200         # ключи с правами в вопросе — целиком, длиннее не одобряется
TASK = "metis-0883"      # правило guard, к которому относится одобрение, — задача заявки по умолчанию
USAGE = ("pantheon packs approve-agent <проект>/.claude/agents/<имя>.md [--from <черновик>] [--task ID] "
         "[--why \"зачем\"]")
HEAD = ("# Агенты проектов, одобренные владельцем (pantheon packs approve-agent). Файл собирает плановый проход;\n"
        "# запись действует для этого пути и ровно этого sha256. Снять одобрение — удалить запись [[agent]].\n")
PATH_RE = re.compile(r"~/(?:[^/\n]+/)*\.claude/agents/(?:[^/\n]+/)*[^/\n]+\.md")
FIELDS = ("direction", "path", "sha256", "task")
# имя инструмента: «Read», «mcp__x__y», «Bash(git *)»; в скобках — без запятых, кавычек и скобок YAML
TOOL_RE = re.compile(r"""\*|([A-Za-z_][\w-]*)(?:\([^()\[\]{},"']*\))?""", re.ASCII)
COMMAND_TOOLS = {"Bash", "Monitor"}   # Monitor запускает команду, как Bash
WRITE_TOOLS = {"Write", "Edit", "MultiEdit", "NotebookEdit"}
NET_TOOLS = {"WebFetch", "WebSearch"}
AGENT_TOOLS = {"Agent", "Task"}
# ключи, которые инструментов роли не добавляют (code.claude.com/docs/en/sub-agents, 27.12), — точное написание. memory
# добавляет Read, Write и Edit; skills и остальные — «не знаю»
QUIET_KEYS = {"name", "description", "tools", "model", "color", "effort", "maxTurns"}   # их вопрос не показывает
KNOWN_KEYS = QUIET_KEYS | {"disallowedTools", "permissionMode", "background", "autoCompactWindow", "memory"}
READ_TOOLS = {"Read", "Grep", "Glob", "LS", "NotebookRead", "TodoWrite"}
_GUARD = []


def load_guard():
    """guard_rules.py — рядом в репозитории или в клоне маркетплейса (как autoclose.load_gate). Нет — Refuse."""
    if _GUARD:
        return _GUARD[0]
    import importlib
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    for d in (os.path.join(root, "guard", "hooks"),
              os.path.join(P.HOME, ".claude", "plugins", "marketplaces", "agent-kit", "plugins", "guard", "hooks")):
        if not os.path.isfile(os.path.join(d, "guard_rules.py")):
            continue
        saved = list(sys.path)
        try:
            sys.path.insert(0, d)
            mod = importlib.import_module("guard_rules")
        except Exception as e:  # noqa: BLE001 — без кода guard текст не проверить: отказ с причиной
            raise O.Refuse(f"код guard не загрузился ({type(e).__name__}: {e}) — текст агента не проверить") from None
        finally:
            sys.path[:] = saved
        if not hasattr(mod.protect_config, "right_key"):
            break
        _GUARD.append(mod)
        return mod
    raise O.Refuse("нет кода guard с одобрением агентов (клон маркетплейса agent-kit старый?) — текст агента не проверить")


def valid(agent):
    return isinstance(agent, dict) and set(agent) == {"direction", "path", "source", "text"} \
        and all(isinstance(v, str) for v in agent.values()) and len(agent["text"].encode("utf-8", "replace")) <= TEXT_MAX


def _lines(n):
    """«1 строка / 2 строки / 5 строк»."""
    if n % 10 == 1 and n % 100 != 11:
        return f"{n} строка"
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return f"{n} строки"
    return f"{n} строк"


def has_ref(first, rest):
    """Есть ли в значении ключа (first — в строке ключа, rest — строки с отступом ниже) якорь &a, алиас *a, «<<» или тег:
    YAML подставил бы вместо них текст, которого вопрос не покажет. Смотрим только начало узла YAML, поэтому «*» и «&»
    внутри обычного текста, строки в кавычках и блока |, > — не в счёт. Кавычка или скобка не закрыта — считаем, что есть."""
    first = "" if first.startswith("#") else first
    if first and first[0] not in "[{":
        return first[0] in "&*!"   # простой текст, строка в кавычках или блок: узлов внутри нет
    pc = load_guard().protect_config
    s, i, depth, start, block = "\n".join([first, *rest]), 0, 0, True, not first
    while i < len(s):
        c, spaced = s[i], i == 0 or s[i - 1].isspace()
        nxt = s[i + 1:i + 2]
        if c == "\n":
            start = start or (block and not depth)
        elif c == "#" and spaced:
            i = s.find("\n", i)
            if i < 0:
                return depth > 0
            continue
        elif c in "[{" and (start or depth):
            depth, start = depth + 1, True
        elif c in "]}" and depth:
            depth -= 1
            i, start = pc.after_node(s, i + 1) if depth else (i + 1, False)
            continue
        elif c == "," and depth:
            start = True
        elif start and not c.isspace():
            if c in "&*!" or re.match(r"""(["']?)<<\1\s*:""", s[i:]):
                return True
            if c in "\"'":
                i = pc.quoted_end(s, i)
                if i is None:
                    return True
                i, start = pc.after_node(s, i)
                continue
            start = c in "-?" and (not nxt or nxt.isspace())
        elif c == ":" and (not nxt or nxt.isspace() or depth and nxt in ",[]{}"):
            start = True
        i += 1
    return depth > 0


def parse(text):
    """Frontmatter → [(ключ, значение в строке ключа, [строки с отступом под ним])]. Отказ, если разборы guard дают разное,
    в значении есть ссылка YAML, ключ прав написан иначе или повторён."""
    pc = load_guard().protect_config
    parses = []
    for lines in pc._frontmatters(text):
        bad = pc.unclosed_why(lines)
        if bad:
            raise O.Refuse(f"ключ «{bad[0]}»: {bad[1]} — YAML прочёл бы следующие ключи иначе, чем их увидит владелец")
        rows = []
        for ln in lines:
            m = pc.FM_LINE.fullmatch(ln)
            if m:
                rows.append((m.group(1), (m.group(2) or "").strip(), []))
            elif rows and ln.startswith(" "):
                rows[-1][2].append(ln)
        parses.append(rows)
    # два разбора — как у Claude Code, третий — построчный (_frontmatters)
    if len(parses) != 3 or any(p != parses[0] for p in parses):
        raise O.Refuse("frontmatter не разобрать однозначно: первая строка файла — «---», закрывает его строка «---», "
                       "внутри него «---» нет")
    seen = set()
    for key, first, rest in parses[0]:
        want = pc.right_key(key)
        if want and key != want:
            raise O.Refuse(f"ключ «{key}»: верное написание — «{want}», другое Claude Code не поймёт")
        if want and key in seen:
            raise O.Refuse(f"ключ «{key}» повторён — какой возьмёт Claude Code, владелец не увидит")
        seen.add(key)
        if has_ref(first, rest):
            raise O.Refuse(f"ключ «{key}»: якорь, алиас, тег или «<<» YAML — владелец увидел бы не то, что возьмёт "
                           "Claude Code; напиши значение прямо")
    for key in ("hooks", "mcpServers"):
        if key in seen:
            raise O.Refuse(f"ключ «{key}»: такие права одобрением файла не выдаются — их команды ссылаются на скрипты, "
                           "которые sha256 файла не закрывает. Пусть агент обойдётся без них или файл правит сам владелец")
    return parses[0]


def tool_names(rows):
    """Инструменты из tools — [(как написан, имя)]; None — ключа нет. Форма — «A, B», «[A, B]» или строки «- A»; кавычки —
    у целого имени. Иначе Refuse."""
    row = next((r for r in rows if r[0] == "tools"), None)
    if row is None:
        return None
    first, rest = row[1], [ln.strip() for ln in row[2] if ln.strip()]
    whole = " ".join([first, *rest]).strip()
    if first.startswith("["):
        items = whole[1:-1].split(",") if whole.endswith("]") else [""]
    elif not first and rest and all(ln.startswith("- ") for ln in rest):
        items = [ln[2:] for ln in rest]
    else:
        items = whole.split(",")
        if len(items) > 1 and re.search("[\"']", whole):
            items = [""]   # «"A", "B"» без скобок — не YAML
    out = []
    for it in (re.sub(r"""^(["'])(.*)\1$""", r"\2", x.strip()) for x in items):
        m = TOOL_RE.fullmatch(it)
        if not m or it.casefold() == "null" or re.search(r"[#\\]|:(\s|$)", whole):
            raise O.Refuse("tools: нужен простой список имён — через запятую, в [..] или строками «- имя», без «#», «\\», "
                           "null и пустых мест")
        out.append((it, m.group(1) or "*"))
    return out


def extras(rows):
    """[(ключ, значение дословно)] ключей вне QUIET_KEYS: их вопрос показывает целиком."""
    return [(k, " ".join([first, *(ln.strip() for ln in rest)]).strip()) for k, first, rest in rows
            if k not in QUIET_KEYS]


def role_name(rows):
    """Имя роли из name — как его берёт guard (ROLE_NAME), без комментария и кавычек; нет или не разобрать — Refuse."""
    _, value, rest = next((r for r in rows if r[0] == "name"), ("name", "", []))
    m = load_guard().protect_config.ROLE_NAME.fullmatch(value)
    if not m or any(ln.strip() for ln in rest):   # строка с отступом продолжила бы имя
        raise O.Refuse("нет простого имени в name — такого агента Claude Code не возьмёт")
    return m.group(2)


def full_path(p):
    return os.path.join(os.path.realpath(P.HOME), p[2:]) if p.startswith("~/") else p


def check(agent):
    """Текст, путь и место полного текста годятся для одобрения; иначе Refuse."""
    G = load_guard()
    pc, text, path = G.protect_config, agent["text"], agent["path"]
    full = os.path.join(os.path.realpath(P.HOME), path[2:])
    if not PATH_RE.fullmatch(path) or os.path.normpath(full) != full or pc.agent_key(full) != path \
            or O.hidden_at(path, ""):
        raise O.Refuse(f"{path!r}: нужен путь <проект>/.claude/agents/<имя>.md в домашней папке")
    if path.startswith("~/.claude/"):
        raise O.Refuse(f"{path}: роли Пантеона собирает pantheon roles build — одобрение для агентов проектов")
    if not agent["direction"] or G.direction_of(G.load_domains(), full)[0] != agent["direction"]:
        raise O.Refuse(f"{path}: не в папках направления {agent['direction'] or '—'} (domains.json)")
    bad = O.hidden_at(text)
    if bad or "\ufffd" in text:
        raise O.Refuse(f"{path}: невидимый или управляющий знак" + (f", строка {bad[0]}" if bad else "")
                       + " — владелец его не увидит")
    why = pc._text_risk(text, {"agents"}, full, approved=True)
    if why:
        raise O.Refuse(f"{path}: одобрить нельзя — {why}")
    try:
        rows = parse(text)
        role_name(rows)
        tools = tool_names(rows) or []
    except O.Refuse as e:
        raise O.Refuse(f"{path}: {e}") from None
    if sum(map(len, [x for x, _ in tools] + [x for kv in extras(rows) for x in kv])) > EXTRA_MAX:
        raise O.Refuse(f"{path}: ключи с правами длиннее {EXTRA_MAX} знаков — в вопросе их целиком не показать")
    # вопрос отсылает владельца к этому файлу: там ровно текст заявки
    src = agent["source"]
    if os.path.isabs(full_path(src)) and not os.path.lexists(full_path(src)):
        raise O.Refuse(f"{src}: черновика уже нет — проход сверяет с ним текст заявки. Нужна новая заявка, а файл держи до "
                       "её применения")
    if not os.path.isabs(full_path(src)) or O.hidden_at(src, "") \
            or O.read_file(full_path(src), TEXT_MAX) != text.encode("utf-8"):
        raise O.Refuse(f"{src}: там уже не тот текст, что в заявке, — нужна новая заявка")


def rows_of(old):
    """Записи [[agent]] прежнего файла; файл не разобрать — Refuse: чужой текст не затираем."""
    try:
        got = tomllib.loads(old).get("agent", [])
    except tomllib.TOMLDecodeError as e:
        raise O.Refuse(f"~/{O.AGENTS_REL} не разобрать ({e}) — поправьте файл") from None
    if not isinstance(got, list) or any(not isinstance(r, dict) or not all(isinstance(r.get(k), str) for k in FIELDS)
                                        for r in got):
        raise O.Refuse(f"~/{O.AGENTS_REL}: запись [[agent]] без {', '.join(FIELDS)} — поправьте файл")
    return got


def new_text(old, agent, task):
    """agents.toml с одобрением agent: на путь — одна запись, прежняя для него заменена."""
    check(agent)
    rows = [r for r in rows_of(old) if r["path"] != agent["path"]]
    rows.append({"direction": agent["direction"], "path": agent["path"], "sha256": O.sha(agent["text"]), "task": task})
    return HEAD + "".join("\n[[agent]]\n" + "".join(f"{k} = {json.dumps(r[k], ensure_ascii=False)}\n" for k in FIELDS)
                          for r in rows)


def rights(rows):
    """Права словами по строкам parse. «нет» — только если каждый инструмент и каждый ключ известен и такого права не
    даёт: MCP, незнакомый инструмент и незнакомый ключ могут всё, Agent и Task запускают агентов со своими правами, а
    memory даёт роли запись и без Write в tools."""
    tools, keys = tool_names(rows), {k for k, *_ in rows}
    names = {n for _, n in tools or ()}
    every = tools is None or "*" in names   # без tools роль берёт все инструменты сессии
    commands, agents = every or names & COMMAND_TOOLS, every or names & AGENT_TOOLS
    known = COMMAND_TOOLS | WRITE_TOOLS | NET_TOOLS | AGENT_TOOLS | READ_TOOLS
    mcp = {n for n in names if n.startswith("mcp__")}
    strange = [] if every else sorted(names - known - mcp)
    odd = [] if every else sorted(keys - KNOWN_KEYS)

    def word(own, shell=True):
        return ("да" if own else "командами" if commands and shell else "через агентов" if agents
                else "не знаю" if mcp or strange or odd else "нет")
    return (f"Команды — {word(commands)}, запись — {word(every or names & WRITE_TOOLS or "memory" in keys)}, сеть — "
            f"{word(every or names & NET_TOOLS)}, MCP — {word(every or mcp, False)}, "
            f"запуск других агентов — {word(agents, False)}"
            + (f". Незнакомые инструменты ({', '.join(strange)}): не знаю, могут дать команды, запись, сеть"
               if strange else "")
            + (f". Незнакомые ключи ({', '.join(odd)}): не знаю, что дают" if odd else ""))


def question(req, fix):
    """Вопрос владельцу (и текст окна Touch ID, fix=str) — по тексту агента из заявки. Ключи с правами — дословно; текста
    агента в вопросе нет, и это сказано: сколько строк и где лежит (source, байты сверяет check)."""
    a = req["agent"]
    rows = parse(a["text"])
    tools = tool_names(rows)

    def show(x):
        return fix(O.mark(x))
    rest = "; ".join(f"{k}: {v}" for k, v in extras(rows))
    n, src = _lines(len(a["text"].splitlines())), a["source"]
    own = load_guard().protect_config.agent_key(full_path(src)) == a["path"]   # сам файл агента, в main или в worktree
    where = (f"Текст агента ({n}) здесь не показан, он в {show(src)}" if own else
             f"Новый текст агента ({n}) здесь не показан, он в {show(src)}; ляжет в {show(a['path'])}")
    why = f". Пояснение роли: {show(req['why'])}" if req.get("why") else ""
    return (f"[{req['id']}] Одобрить агента {show(role_name(rows))} ({a['direction']})? Инструменты: "
            f"{'все (строки tools нет)' if tools is None else show(', '.join(x for x, _ in tools))}. "
            f"{show(rights(rows))}" + (f". Другие ключи: {show(rest)}" if rest else "")
            + f". {where}, sha256 {O.sha(a['text'])[:O.SHORT]}{why}")


def cmd_approve(args):
    prog = "pantheon packs approve-agent"
    try:
        pos, kv = O.parse_opts(args, ("--from", "--task", "--why"))
    except ValueError as e:
        return O.err(f"{prog}: {e}")
    task, why = kv.get("--task", TASK), " ".join(kv.get("--why", "").split())
    if len(pos) != 1 or not O.TASK_RE.fullmatch(task):
        return O.err("вызов: " + USAGE)
    try:
        if not O.why_ok(why):
            raise O.Refuse(f"--why длиннее {O.WHY_MAX} знаков или с невидимым знаком")
        G = load_guard()
        home = os.path.realpath(P.HOME)
        full = os.path.abspath(os.path.join(P.HOME, pos[0][2:]) if pos[0].startswith("~/") else pos[0])
        if full.startswith(P.HOME + "/"):
            full = home + full[len(P.HOME):]
        if os.path.realpath(full) != full:
            raise O.Refuse(f"{pos[0]}: в пути ссылка — одобряется только сам файл")
        src = os.path.abspath(kv["--from"]) if "--from" in kv else full
        raw = O.read_file(src, TEXT_MAX)
        if raw is None:
            raise O.Refuse(f"{kv.get('--from', pos[0])}: не читается, ссылка или больше {TEXT_MAX // 1024} КБ")
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            raise O.Refuse(f"{pos[0]}: не UTF-8") from None
        agent = {"direction": G.direction_of(G.load_domains(), full)[0] or "",
                 "path": G.protect_config.agent_key(full) or full, "text": text,
                 "source": "~" + src[len(home):] if src.startswith(home + "/") else src}
        check(agent)
        if not G.protect_config._text_risk(text, {"agents"}, full):
            raise O.Refuse(f"{agent['path']}: одобрение не нужно — guard такой текст и так пропускает")
        cur = O.read_target(O.AGENTS_REL)
        old = cur.decode("utf-8", "replace")
        if any(r["path"] == agent["path"] and r["sha256"] == O.sha(raw) for r in rows_of(old)):
            print(f"{agent['path']}: этот текст уже одобрен")
            return 0
        new = new_text(old, agent, task)
    except O.Refuse as e:
        return O.err(f"{prog}: отказ — {e}")
    code = O._propose(O.AGENTS_REL, new, task, why, prog, cur, agent)
    if code == 0 and "--from" in kv:
        print(f"Черновик {agent['source']} не удаляй и не меняй, пока заявка не применена: без него проход откажет.")
    return code
