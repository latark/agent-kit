"""Одобрение агента проекта владельцем — один раз на текст файла (решение владельца 27.12).

guard не пропускает файл `<проект>/.claude/agents/<имя>.md`, у которого во frontmatter есть `tools` не только для
чтения, hooks, mcpServers, permissionMode и прочие ключи вне списка (guard/hooks/protect_config.py). Одобренный текст —
пропускает: запись [[agent]] в ~/.claude/pantheon/agents.toml — направление, путь от HOME без .claude/worktrees/<имя> и
sha256 всего файла. Любая правка файла меняет sha256, и одобрение нужно снова.

  pantheon packs approve-agent <файл> [--from <черновик>] [--task ID] [--why "зачем"]
        файл — путь агента в проекте; --from — его будущий текст, если в проект он ещё не записан. Команда кладёт заявку
        owner-edit (lib/owner_edit.py): вопрос Зевсу «[id] …» или Touch ID, пишет плановый проход. Роль agents.toml не
        пишет: ~/.claude/pantheon закрыт ей guard и песочницей.

Текст агента лежит в заявке целиком, и проход верит только ему: сам считает sha256, сам собирает новый agents.toml и сам
составляет вопрос (инструменты, Bash, запись, сеть, MCP, hooks, прочие ключи дословно). Своё описание или хеш роль
подставить не может. Судит текст код guard (load_guard) — тот же, что в хуке: имя роли Пантеона, динамическая команда и
форма YAML мимо простой одобрению не подлежат.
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
WRITE_TOOLS = {"write", "edit", "multiedit", "notebookedit"}
NET_TOOLS = {"webfetch", "websearch"}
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
        if not hasattr(mod.protect_config, "agent_key"):
            break
        _GUARD.append(mod)
        return mod
    raise O.Refuse("нет кода guard с одобрением агентов (клон маркетплейса agent-kit старый?) — текст агента не проверить")


def valid(agent):
    return isinstance(agent, dict) and set(agent) == {"direction", "path", "text"} \
        and all(isinstance(v, str) for v in agent.values()) and len(agent["text"].encode("utf-8", "replace")) <= TEXT_MAX


def extras(text):
    """[(ключ, значение дословно)] ключей frontmatter вне списка разрешённых и name — по всем разборам guard."""
    pc = load_guard().protect_config
    out = []
    for lines in pc._frontmatters(text):
        rows = []
        for ln in lines:
            m = pc.FM_LINE.fullmatch(ln)
            if m:
                rows.append([m.group(1), (m.group(2) or "").strip()])
            elif rows and ln.startswith(" "):
                rows[-1][1] = f"{rows[-1][1]} {ln.strip()}".strip()
        out += [tuple(r) for r in rows if tuple(r) not in out]
    return [(k, v) for k, v in out if (n := _norm(k)) == "name" or n not in pc.SAFE_KEYS["agents"]]


def _norm(key):
    return re.sub(r"[-_]", "", key.lower())


def check(agent):
    """Текст и путь агента годятся для одобрения; иначе Refuse. → [(ключ, значение)] (extras)."""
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
    rows = extras(text)
    if any(_norm(k) == "tools" and "\\" in v for k, v in rows):
        raise O.Refuse(f"{path}: в tools знак «\\» — имя инструмента записано кодом, владелец его не увидит")
    if sum(len(k) + len(v) for k, v in rows) > EXTRA_MAX:
        raise O.Refuse(f"{path}: ключи с правами длиннее {EXTRA_MAX} знаков — в вопросе их целиком не показать")
    return rows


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
    """Права словами: Bash, запись, сеть, MCP, hooks — по ключам tools, mcpServers, hooks."""
    keys = {_norm(k) for k, _ in rows}
    names = {t.casefold() for k, v in rows if _norm(k) == "tools"
             for t in re.findall(r"[^\s,\[\]\"'()]+", v)}
    every = "tools" not in keys or not names or "*" in names   # без tools роль берёт все инструменты сессии
    bash = every or "bash" in names

    def word(own):
        return "да" if own else "только командами Bash" if bash else "нет"
    return (f"Bash — {'да' if bash else 'нет'}, запись файлов — {word(every or names & WRITE_TOOLS)}, сеть — "
            f"{word(every or names & NET_TOOLS)}, MCP — "
            f"{'да' if every or 'mcpservers' in keys or any(n.startswith('mcp__') for n in names) else 'нет'}, "
            f"hooks — {'да' if 'hooks' in keys else 'нет'}")


def question(req, fix):
    """Вопрос владельцу (и текст окна Touch ID, fix=str) — по тексту агента из заявки. Ключи с правами — дословно."""
    a = req["agent"]
    rows = extras(a["text"])
    name = next((v for k, v in rows if _norm(k) == "name"), "") or os.path.basename(a["path"])[:-3]
    tools = "; ".join(v for k, v in rows if _norm(k) == "tools") or "все (строки tools нет)"
    rest = "; ".join(f"{k}: {v}" for k, v in rows if _norm(k) not in ("name", "tools"))
    why = f". Пояснение роли: {fix(O.mark(req['why']))}" if req.get("why") else ""
    return (f"[{req['id']}] Одобрить агента {fix(O.mark(name))} ({a['direction']})? Инструменты: {fix(O.mark(tools))}. "
            f"{rights(rows)}" + (f". Другие ключи: {fix(O.mark(rest))}" if rest else "")
            + f". Файл {fix(O.mark(a['path']))}, sha256 {O.sha(a['text'])[:O.SHORT]}; изменится — спрошу снова{why}")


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
        raw = O.read_file(kv.get("--from", full), TEXT_MAX)
        if raw is None:
            raise O.Refuse(f"{kv.get('--from', pos[0])}: не читается, ссылка или больше {TEXT_MAX // 1024} КБ")
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            raise O.Refuse(f"{pos[0]}: не UTF-8") from None
        agent = {"direction": G.direction_of(G.load_domains(), full)[0] or "",
                 "path": G.protect_config.agent_key(full) or full, "text": text}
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
    return O._propose(O.AGENTS_REL, new, task, why, prog, cur, agent)
