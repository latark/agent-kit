"""Роль Пантеона в чате Orca (metis-1713): обёртка вместо `claude` (bin/pantheon-claude), которую вписывают в
Orca → Settings → Agents → Claude → Command.

Чат Orca запускает `claude` по потоковому протоколу stream-json (CLAUDE_CODE_ENTRYPOINT=orca) в папке рабочей копии.
Если это папка роли (~/ai/pantheon — Пританей, папка направления — его координатор, задача мастерской), обёртка
добавляет те же параметры, что `pantheon start` (P.window_launch и настройки окна), и заменяет себя системным claude.
Во всех остальных случаях — тот же claude с теми же аргументами и окружением.

stdout — поток протокола: обёртка пишет туда только отказ открыть роль (explain) и claude тогда не запускает; на время подготовки fd 1 смотрит в stderr, а fd 0 — в /dev/null,
чтобы ни одна вспомогательная команда не прочитала ввод чата."""
import contextlib
import json
import os
import signal
import sys
import tomllib
import uuid

SHIM = "pantheon-claude"
GUARD_ENV = "PANTHEON_CHAT_SHIM"  # pid обёртки: exec pid не меняет, и повторный вход с тем же pid — рекурсия
HERE = os.path.dirname(os.path.realpath(__file__))
OWN = os.path.realpath(os.path.join(HERE, "..", "bin", SHIM))


class Refuse(Exception):
    """Папка роли, а открыть чат с ролью нельзя: текст отказа в чат и stderr, код 1 — не сессия без роли."""


def say(text):
    print(f"pantheon chat: {text}", file=sys.stderr, flush=True)


def find_claude():
    """Системный claude: первый в PATH (затем ~/.local/bin), который не эта обёртка."""
    dirs = os.environ.get("PATH", "").split(os.pathsep) + [os.path.expanduser("~/.local/bin")]
    for d in dirs:
        p = os.path.join(d or ".", "claude")
        if os.path.isfile(p) and os.access(p, os.X_OK):
            real = os.path.realpath(p)
            if real != OWN and os.path.basename(real) != SHIM:
                return os.path.abspath(p)
    return None


def values(argv, *flags):
    """Значения флагов `--x v` и `--x=v` по порядку; флаг без значения — None."""
    out = []
    for i, a in enumerate(argv):
        if a == "--":
            break
        head, eq, tail = a.partition("=")
        if head in flags:
            nxt = argv[i + 1] if i + 1 < len(argv) else None
            out.append(tail if eq else None if nxt is None or nxt.startswith("-") else nxt)
    return out


def is_chat(argv, env):
    """Разговор чата Orca, а не служебный вызов (список команд и моделей Orca берёт через -p) и не чужой запуск."""
    head = argv[:argv.index("--")] if "--" in argv else argv
    return (env.get("CLAUDE_CODE_ENTRYPOINT") == "orca"
            and values(argv, "--input-format")[-1:] == ["stream-json"]
            and not any(a in ("-p", "--print", "--version", "-v", "--help", "-h", "--no-session-persistence") for a in head)
            and not values(argv, "--agent"))


def maybe_role(cwd):
    """Похожа ли папка на папку роли — без pantheon.py (он мог и не загрузиться). Один из реестра и domains.json не
    читается — по другому; не читаются оба → True: отказ лучше сессии без роли."""
    real = os.path.realpath(cwd)
    home = os.path.expanduser("~")
    pantheon = os.path.realpath(os.environ.get("PANTHEON_HOME") or os.path.join(home, "ai", "pantheon"))
    state = os.environ.get("PANTHEON_STATE") or os.path.join(home, ".local", "state", "pantheon")
    if real == pantheon or os.path.dirname(real) in (os.path.realpath(os.path.join(home, "ai", "workshop")),
                                                     os.path.realpath(os.path.join(home, "projects", "workshop"))):
        return True

    def built():
        with open(os.path.join(state, "domains.json"), encoding="utf-8") as fh:
            return [f for v in (json.load(fh).get("domains") or {}).values() for f in v]

    def registry():
        with open(os.path.join(pantheon, "directions.toml"), "rb") as fh:
            return [f for d in tomllib.load(fh).get("direction") or [] if d.get("coordinator") is not False
                    for f in d.get("folders") or []]

    folders, broken = [], 0
    for source in (built, registry):
        try:
            folders += source()
        except FileNotFoundError:
            pass
        except (OSError, ValueError, TypeError, AttributeError):
            broken += 1
    return broken == 2 or real in {os.path.realpath(os.path.expanduser(str(f))) for f in folders}


def role_of(P, cwd):
    """(имя сессии, роль, файл окна) по рабочей папке или None — обычная папка."""
    real = os.path.realpath(cwd)
    if real == os.path.realpath(P.PANTHEON):
        return "zeus", "hq", "hq"
    base = os.path.basename(real)
    if os.path.dirname(real) == os.path.realpath(P.workshop_root()) and P.SESSION_NAME.fullmatch(base):
        why = P.workshop_rebuild()
        if why:
            raise Refuse(why)
        got = P.start_target("workshop", [base])
        if isinstance(got, str):
            raise Refuse(got)
        return got[0], got[1], got[3]
    domains = P.read_json(P.path("domains.json"), {}).get("domains") or {}
    off = P.hq_led()
    found = [d for d, folders in domains.items()
             if d not in off and real in {os.path.realpath(os.path.expanduser(f)) for f in folders}]
    if len(found) > 1:  # папка в нескольких направлениях — то, у которого она папка запуска
        found = [d for d in found if P.launch_folder(domains[d]) == real][:1]
    if not found:
        if maybe_role(cwd) and not any(real in {os.path.realpath(os.path.expanduser(f)) for f in domains.get(d) or []}
                                       for d in off):
            raise Refuse("папка есть в реестре направлений, а окна направления нет — pantheon domains build")
        return None
    got = P.start_target(found[0], [])
    if isinstance(got, str):
        raise Refuse(got)
    return got[0], got[1], got[3]


def conversation_role(P, sid, cwd):
    """Роль разговора по его транскрипту (запись agent-setting) или None."""
    path = P.transcript_path({"sessionId": sid, "cwd": os.path.realpath(cwd)})
    role = None
    if path:
        with open(path, "rb") as fh:  # не читается — ошибка наверх: отказ, а не чат без роли
            for line in fh:
                if b'"agent-setting"' in line:
                    with contextlib.suppress(ValueError, AttributeError):
                        d = json.loads(line)
                        if d.get("type") == "agent-setting":
                            role = str(d.get("agentSetting") or "").split(":")[-1] or None
    return role


def last_conversation(P, cwd):
    """Разговор, который продолжил бы --continue: самый свежий транскрипт папки."""
    d = os.path.join(P.HOME, ".claude", "projects", "".join(c if c.isascii() and c.isalnum() else "-"
                                                            for c in os.path.realpath(cwd)))
    with contextlib.suppress(OSError):
        files = [os.path.join(d, f) for f in os.listdir(d) if f.endswith(".jsonl")]
        if files:
            return os.path.basename(max(files, key=os.path.getmtime))[:-len(".jsonl")]
    return None


def refuse_if_busy(P, name, agents, same):
    """Одна роль — один хозяин. same — id этого же разговора: второй процесс того же чата Orca ролью не считается."""
    alias = P.name_alias(name)
    live = P.live_copies(name, agents)
    live += [a for a in agents if a.get("state") == "done" and a.get("pid") and a not in live
             and alias.fullmatch(str(a.get("name") or ""))]
    live = [a for a in live if not (a.get("entrypoint") == "orca" and same and a.get("sessionId") == same)]
    if not live:
        return
    bg = next((a for a in live if a.get("id")), None)
    if bg is None:
        raise Refuse(P.copies_message(name, live))
    i = bg["id"]
    raise Refuse(f"{name} уже жива в фоне ({i}, {bg.get('state')}) — откройте её терминалом Orca (claude attach {i}) "
                 f"или закройте (claude stop {i}, затем claude rm {i}) и начните чат заново")


def resumed(P, argv, cwd, name, role):
    """Id продолжаемого разговора роли; None — разговор новый; False — продолжают разговор без этой роли."""
    ids = values(argv, "--resume", "-r")
    cont = any(a in ("--continue", "-c") for a in argv)
    if not (ids or cont or "--fork-session" in argv):
        return None
    sid = (ids or [None])[-1] or (last_conversation(P, cwd) if cont else None)
    known = P.read_json(P.path("chat", name + ".json"), {}).get("sessions") or []
    return sid if sid and (conversation_role(P, sid, cwd) == role or sid in known) else False


def prepare(P, argv, cwd, found):
    """argv роли для claude (без имени программы) или None — разговор не роли, запускать как есть."""
    name, role, window = found
    head = argv[:argv.index("--")] if "--" in argv else argv
    off = [a for a in head if a in ("--safe-mode", "--bare")]
    if off:
        raise Refuse(f"{off[0]} отключает хуки роли — уберите его из аргументов Claude в настройках Orca")
    conf = os.environ.get("CLAUDE_CONFIG_DIR")
    if conf and os.path.realpath(os.path.expanduser(conf)) != os.path.realpath(os.path.join(P.HOME, ".claude")):
        raise Refuse("в Orca выбран другой аккаунт Claude (CLAUDE_CONFIG_DIR), а роли живут в ~/.claude — выберите "
                     "для роли основной аккаунт")
    resume = resumed(P, argv, cwd, name, role)
    if resume is False:
        return None
    fork = "--fork-session" in argv
    sid = (values(argv, "--session-id") or [None])[-1]
    sid = sid or (None if fork else resume)
    with P.lock("start-" + name, block=False) as got:
        if not got:
            raise Refuse(f"{name} в эту минуту запускает или останавливает другая команда — повторите через минуту")
        if os.path.exists(P.path("stopped", name)):
            raise Refuse(f"{name} остановлена вами — pantheon resume {name}")
        problems = P.allow_gate(name)
        if problems:
            raise Refuse(f"окно не собрано — {P.project_allow_text(name, problems)}")
        if not os.path.isfile(P.path("settings", window + ".json")):
            raise Refuse(f"нет окна {window} — pantheon domains build")
        moved = P.launch_swapped(role, os.path.realpath(cwd))
        if moved:
            raise Refuse(moved)
        agents = P.agents_all()
        if agents is None:
            raise Refuse("claude agents --json не ответил — не проверить, жива ли роль; повторите")
        refuse_if_busy(P, name, agents, None if fork else sid)
        if not resume:  # новый разговор — как новый pantheon start: потолок недели и замер
            _, why = P.start_gate(name, "owner", agents)
            if why:
                raise Refuse(why)
        if role == "hq":  # как pantheon start zeus: окно hq без env запуска
            base = P.read_json(P.path("settings", "hq.json"), {})
        else:
            base = P.read_json(P.run_settings(name, role, window, "owner"), {})
        if not base:
            raise Refuse(f"окно {window} не читается — pantheon domains build")
        made = P.chat_launch(role, name, window, argv, cwd, base)  # argv окна собирает только ядро (класс 5)
        P.chat_mark(name, sid, cwd)
    P.start_log(f"{name}\tchat-orca\t{cwd}\t{'resume' if resume else 'new'}")
    return made


def session_of(argv):
    """Номер разговора, который ждёт Orca: ответы с другим session_id она отбрасывает. --session-id сильнее; номер из
    --resume не подходит, когда разговор отщепляется (--fork-session)."""
    got, fork = {}, False
    for i, a in enumerate(argv):
        if a == "--":
            break
        key, eq, value = a.partition("=")
        if key in ("--session-id", "--resume", "-r"):
            value = value if eq else (argv[i + 1] if i + 1 < len(argv) else "")
            if value and not value.startswith("-"):
                got["own" if key == "--session-id" else "resume"] = value
        fork = fork or a == "--fork-session"
    return got.get("own") or (None if fork else got.get("resume")) or str(uuid.uuid4())


def explain(text, lines, out, sid):
    """Отказ видно в самом чате: Orca показывает только ответы потока, а stderr вышедшей программы — нет (metis-1721).
    Отвечаем за claude: на запуск и настройки — «готово», на каждое сообщение — текст отказа, пока чат не закроют."""
    def send(kind, **data):
        row = {"type": kind, "session_id": sid, "uuid": str(uuid.uuid4()), **data}
        out.write(json.dumps(row, ensure_ascii=False) + "\n")
        out.flush()

    for line in lines:
        try:
            msg = json.loads(line)
            kind = msg.get("type")
        except (ValueError, AttributeError):
            continue
        if kind == "control_request":
            empty = {"commands": [], "agents": [], "models": [], "account": {}, "output_style": "default",
                     "available_output_styles": ["default"]}
            asked = (msg.get("request") or {}).get("subtype")
            out.write(json.dumps({"type": "control_response", "response": {
                "subtype": "success", "request_id": msg.get("request_id"),
                "response": empty if asked == "initialize" else {}}}) + "\n")
            out.flush()
        elif kind == "user":
            mine = msg["uuid"] if isinstance(msg.get("uuid"), str) else None
            send("system", subtype="init", cwd=os.getcwd(), tools=[], mcp_servers=[], model="pantheon",
                 permissionMode="default", slash_commands=[], apiKeySource="none", output_style="default", agents=[],
                 skills=[], plugins=[])
            if mine:  # --replay-user-messages: по этому номеру Orca связывает ответ с отправленным сообщением
                send("user", uuid=mine, message=msg.get("message"), parent_tool_use_id=None, isReplay=True)
            send("assistant", parent_tool_use_id=None, message={
                "id": "msg_" + uuid.uuid4().hex, "type": "message", "role": "assistant", "model": "<synthetic>",
                "content": [{"type": "text", "text": text}], "stop_reason": "end_turn", "stop_sequence": None,
                "usage": {"input_tokens": 0, "output_tokens": 0}})
            send("result", subtype="success", is_error=False, duration_ms=0, duration_api_ms=0, num_turns=1,
                 result=text, stop_reason="end_turn", total_cost_usd=0, usage={"input_tokens": 0, "output_tokens": 0},
                 modelUsage={}, permission_denials=[], **({"user_message_uuid": mine} if mine else {}))
    return 1


def refuse(text, argv):
    say(text)
    return explain(f"Пантеон не открыл роль в этом чате: {text}", sys.stdin, sys.stdout, session_of(argv))


def load():
    sys.path.insert(0, HERE)
    import pantheon
    return pantheon


@contextlib.contextmanager
def quiet_streams():
    """fd 0 — /dev/null, fd 1 — stderr на время подготовки; поток чата достаётся только claude."""
    sys.stdout.flush()
    saved = os.dup(0), os.dup(1)
    null = os.open(os.devnull, os.O_RDONLY)
    os.dup2(null, 0)
    os.dup2(2, 1)
    try:
        yield
    finally:
        sys.stdout.flush()
        os.dup2(saved[0], 0)
        os.dup2(saved[1], 1)
        for fd in (*saved, null):
            os.close(fd)


def main(argv):
    if os.environ.get(GUARD_ENV) == str(os.getpid()):
        say("обёртка запустила сама себя вместо claude — проверьте, что `claude` в PATH не она")
        return 1
    claude = find_claude()
    if not claude:
        say("в PATH нет claude")
        return 127
    os.environ[GUARD_ENV] = str(os.getpid())
    args, env = argv, dict(os.environ)
    if is_chat(argv, os.environ):
        try:
            cwd = os.getcwd()
            with quiet_streams():
                P = load()
                found = role_of(P, cwd)
                if found:
                    made = prepare(P, argv, cwd, found)
                    if made is not None:
                        args = made
                        env = {**P.claude_env(), "CLAUDE_CODE_ENTRYPOINT": "orca"}
        except Refuse as e:
            return refuse(str(e), argv)
        except (Exception, SystemExit) as e:
            risky = True
            with contextlib.suppress(Exception):
                risky = maybe_role(os.getcwd())
            if risky:
                return refuse(f"сбой обёртки в папке роли, чат без роли не открываю: {type(e).__name__}: {e}", argv)
            say(f"сбой обёртки, обычная папка — запускаю claude как есть: {type(e).__name__}: {e}")
    sys.stderr.flush()
    signal.signal(signal.SIGPIPE, signal.SIG_DFL)  # Python его игнорирует, а через exec это досталось бы claude
    try:
        os.execve(claude, [claude, *args], env)
    except OSError as e:
        say(f"claude не запустился: {e}")
        return 126


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
