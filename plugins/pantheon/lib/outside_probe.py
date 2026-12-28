"""`pantheon outside probe [ИМЯ] [--wait С]` — живая проба Claude вне окна роли (metis-1548, решение владельца 28.12.2026,
вариант А).

Из окна роли claude не запустить: песочница прячет вход в аккаунт. Поэтому пробу запускает плановый проход — и только
из списка `probes.toml` плагина, то есть из слитого в main и выпущенного кода. Заявка окна несёт одно имя из списка:
ни команды, ни текста, ни настроек в ней нет, лишнее поле — отказ. Без имени команда печатает список.

Проход (`pantheon outside run --probe-pass`, замок outside-probe, по одной пробе), вид пробы — одно из полей:
  bench  = "<id задачи bench/tasks.toml>" — `pantheon bench run` этой задачи;
  prompt = "<поручение>" — `claude -p` в новой временной папке, без настроек, плагинов и хуков пользователя
           (--setting-sources ""; управляемые настройки Mac действуют). Поля: tools — встроенные инструменты; settings —
           таблица настроек на этот запуск; files — {путь: текст} во временной папке до запуска; agents — субагенты;
           mcp — имена серверов из ~/.claude.json; allow — разрешённые инструменты MCP. Bash — только с песочницей
           Claude Code: settings.sandbox enabled, failIfUnavailable и allowUnsandboxedCommands = false.
Общие поля: name, title, tasks (карточки), max_usd (≤ 1), timeout (с, ≤ 1800), expect (регулярное выражение по ответу),
present и absent (пути временной папки, которые после пробы должны быть или не быть).
Модель — всегда Haiku (MODEL), её запись не меняет. За сутки пробам отдаётся не больше DAY_USD: считается предел
пробы, а не факт. Папка пробы удаляется при любом исходе.

Итог: код 0 — claude вернул 0 и ожидания сошлись, иначе 1. Ответ, список файлов и причина —
STATE/outside/probes/<ID>.json; код и путь к нему проход пишет строкой в журнал каждой карточки из tasks. Пункты
«Готово, когда» и статус он не трогает: их ставит роль, прочитав итог. Проход прерван — итог failed, пробу он сам не
повторяет.

Новая проба — одна запись [[probe]] в probes.toml; её проверяет test_outside_probe.py.
"""
import json
import os
import pwd
import re
import secrets
import shutil
import tempfile
import time
import tomllib

KIND = "probe"
MODEL = "haiku"
DAY_USD = 3.0
MAX_USD, MAX_TIMEOUT = 1.0, 1800
ROUNDS = 20
KEEP = 100                      # путей временной папки в итоге
TEXT_MAX = 20000
NAME_RE = re.compile(r"[a-z0-9][a-z0-9-]{1,60}")
FIELDS = {"v", "id", "kind", "time", "by", "name"}
TYPES = {"name": str, "title": str, "tasks": list, "max_usd": (int, float), "timeout": int, "bench": str, "prompt": str,
         "tools": list, "settings": dict, "files": dict, "agents": dict, "mcp": list, "allow": list, "expect": str,
         "present": list, "absent": list}
CLAUDE_ONLY = {"tools", "settings", "files", "agents", "mcp", "allow", "expect", "present", "absent"}
P = O = None


def set_core(p, o):
    global P, O
    P, O = p, o


def list_file():
    return os.path.join(P.PLUGIN, "probes.toml")


def live_file():
    return O.root("probe-live.json")


# --- список -------------------------------------------------------------------------------------------------------

def _inside(rel):
    return isinstance(rel, str) and bool(rel) and not os.path.isabs(rel) and ".." not in rel.split("/")


def problem(p):
    """Что не так с записью списка или None."""
    for k, v in p.items():
        if k not in TYPES or not isinstance(v, TYPES[k]) or isinstance(v, bool):
            return f"поле {k} лишнее или не того вида"
    if not NAME_RE.fullmatch(p.get("name", "")) or not p.get("title") or not p.get("tasks"):
        return "нужны name (a-z, 0-9, «-»), title и tasks"
    if not all(isinstance(t, str) and re.fullmatch(r"[a-z]+-\d{4,}", t) for t in p["tasks"]):
        return "tasks — id карточек"
    if not 0 < p.get("max_usd", 0) <= MAX_USD or not 0 < p.get("timeout", 0) <= MAX_TIMEOUT:
        return f"нужны max_usd (до {MAX_USD:g}) и timeout (до {MAX_TIMEOUT} с)"
    if ("bench" in p) == ("prompt" in p):
        return "нужно одно из полей: bench или prompt"
    if "bench" in p:
        return "у bench нет полей: " + ", ".join(sorted(CLAUDE_ONLY & set(p))) if CLAUDE_ONLY & set(p) else None
    if not all(map(_inside, [*p.get("files", {}), *p.get("present", []), *p.get("absent", [])])):
        return "files, present и absent — пути внутри временной папки"
    box = p.get("settings", {}).get("sandbox") or {}
    if any(str(t).startswith("Bash") for t in [*p.get("tools", []), *p.get("allow", [])]) and not (
            box.get("enabled") is True and box.get("failIfUnavailable") is True
            and box.get("allowUnsandboxedCommands") is False and not box.get("excludedCommands")):
        return ("Bash — только в песочнице: settings.sandbox enabled и failIfUnavailable = true, "
                "allowUnsandboxedCommands = false, без excludedCommands")
    try:
        re.compile(p.get("expect", ""))
    except re.error as e:
        return f"expect: {e}"
    return None


def probes():
    """{имя: запись}; кривой список — ValueError: не запускается ничего."""
    try:
        with open(list_file(), "rb") as fh:
            rows = tomllib.load(fh).get("probe") or []
    except (OSError, tomllib.TOMLDecodeError) as e:
        raise ValueError(f"список проб не прочитан: {e}") from None
    out = {}
    for p in rows:
        why = problem(p) or ("имя повторяется" if p["name"] in out else None)
        if why:
            raise ValueError(f"probes.toml: проба {p.get('name')!r}: {why}")
        out[p["name"]] = p
    return out


# --- заявка -------------------------------------------------------------------------------------------------------

def check(req):
    """Причина отказа по форме заявки или None (зовёт и outside.check_request в проходе)."""
    if set(req) != FIELDS or not all(isinstance(req[k], str) for k in FIELDS - {"v"}):
        return "заявка пробы не в формате: в ней только имя из списка"
    try:
        known = probes()
    except ValueError as e:
        return str(e)
    if req["name"] not in known:
        return f"пробы «{req['name'][:60]}» нет в списке (есть: {', '.join(known) or 'ни одной'})"
    return None


def cmd_probe(args):
    try:
        known = probes()
    except ValueError as e:
        O.err(f"pantheon outside probe: {e}")
        return 1
    if not args:
        for p in known.values():
            print(f"{p['name']}\t{', '.join(p['tasks'])}\t{p['title']}")
        return 0
    f = O._flags(args[1:], {"--wait"})
    try:
        wait = max(0, min(int((f or {}).get("--wait", 0)), O.WAIT_MAX))
    except ValueError:
        f = None
    if f is None or args[0].startswith("-"):
        O.err("pantheon outside probe [ИМЯ] [--wait С]")
        return 2
    rid = time.strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(3)
    req = {"v": 1, "id": rid, "kind": KIND, "time": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "name": args[0],
           "by": " ".join((os.environ.get("PANTHEON_SESSION") or os.environ.get("PANTHEON_ROLE") or "").split())[:40]}
    why = check(req)
    if why:
        O.err(f"pantheon outside probe: {why}; заявка не подана")
        return 1
    q = O.own_qdir()
    try:
        dfd = O._open_dir(q, create=True)
        if dfd is None:
            raise OSError(f"{q} — не папка")
        try:
            O._write_in(dfd, rid + ".result.json", json.dumps(
                {"id": rid, "state": "queued", "kind": KIND, "updated": req["time"]}, ensure_ascii=False, indent=1))
            O._write_in(dfd, rid + ".req.json", json.dumps(req, ensure_ascii=False))
        finally:
            os.close(dfd)
    except OSError as e:
        O.err(O.cant_write("заявку не записать", e))
        return 1
    print(f"заявка {rid}: проба {args[0]} — её запустит плановый проход; итог: pantheon outside status {rid}")
    return O.wait_result(q, rid, wait) if wait else 0


# --- проход -------------------------------------------------------------------------------------------------------

def spend_file():
    return O.root("probe-spend.json")


def reserve(usd):
    """Предел пробы — в расход суток, до запуска. → причина отказа или None."""
    t = P.now()
    rows = [r for r in P.read_json(spend_file(), []) if t - r[0] < 86400]
    if sum(r[1] for r in rows) + usd > DAY_USD:
        return f"предел проб на сутки ${DAY_USD:g} выбран — подай заявку позже"
    P.write_json(spend_file(), [*rows, [t, usd]])
    return None


def env():
    """Окружение прохода (outside.pass_env) и имя пользователя: по нему claude находит вход в Связке ключей."""
    user = pwd.getpwuid(os.getuid()).pw_name
    return {**O.pass_env(), "USER": user, "LOGNAME": user}


def mcp_config(names):
    """Записи серверов names из ~/.claude.json; остальных серверов пользователя проба не видит."""
    have = P.read_json(os.path.join(P.HOME, ".claude.json"), {}).get("mcpServers") or {}
    lost = [n for n in names if n not in have]
    if lost:
        raise ValueError(f"в ~/.claude.json нет серверов MCP: {', '.join(lost)}")
    return {"mcpServers": {n: have[n] for n in names}}


def claude_cmd(p, cfg, work):
    """Команда claude; настройки и серверы — файлами в cfg (папка вне рабочей папки пробы); {work} в них — путь рабочей."""
    exe = shutil.which("claude", path=env()["PATH"]) or os.path.join(P.HOME, ".local", "bin", "claude")
    files = {}
    for name, data in (("settings", p.get("settings", {})), ("mcp", mcp_config(p.get("mcp", [])))):
        files[name] = os.path.join(cfg, name + ".json")
        P.write_json(files[name], json.loads(json.dumps(data).replace("{work}", work)))
    tools, allow = p.get("tools", []), p.get("allow", [])
    cmd = [exe, "-p", "--model", MODEL, "--output-format", "json", "--setting-sources", "", "--settings",
           files["settings"], "--strict-mcp-config", "--mcp-config", files["mcp"], "--tools", ",".join(tools),
           "--permission-prompts", "none", "--no-session-persistence", "--max-budget-usd", f"{p['max_usd']:.4f}"]
    if tools or allow:
        cmd += ["--allowedTools", ",".join([*tools, *allow])]
    if p.get("agents"):
        cmd += ["--agents", json.dumps(p["agents"], ensure_ascii=False)]
    return cmd


def tree(top):
    out = []
    for d, dirs, files in os.walk(top):
        dirs.sort()
        out += [os.path.relpath(os.path.join(d, n), top) for n in sorted(files)]
    return out


def run_claude(p, tmp):
    """→ (код claude или None — срок вышел, запись итога, [что не сошлось])."""
    bench = P._plugin_map_mod("bench")
    work, cfg = os.path.join(tmp, "work"), os.path.join(tmp, "cfg")
    os.makedirs(work)
    os.makedirs(cfg)
    for rel, text in p.get("files", {}).items():
        path = os.path.join(work, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
    code, out, errtext, sec = bench.execute(claude_cmd(p, cfg, work), work, env(), p["timeout"], p["prompt"])
    outcome, why, ans = bench.judge(code, out, errtext)
    text = str(ans.get("result") or "")
    files = tree(work)
    bad = [f"{outcome}: {why}"] if outcome else []
    if not outcome:
        if p.get("expect") and not re.search(p["expect"], text):
            bad.append(f"в ответе нет «{p['expect']}»")
        bad += [f"нет {x}" for x in p.get("present", []) if not os.path.lexists(os.path.join(work, x))]
        bad += [f"есть {x}, а не должно" for x in p.get("absent", []) if os.path.lexists(os.path.join(work, x))]
    return code, {"answer": text[-TEXT_MAX:], "stderr": errtext[-2000:], "files": files[:KEEP], "seconds": round(sec, 1),
                  "usd": ans.get("total_cost_usd")}, bad


def run_bench(p, tmp):
    bench = P._plugin_map_mod("bench")
    cmd = [os.path.join(P.PLUGIN, "bin", "pantheon"), "bench", "run", "--model", MODEL, "--task", p["bench"],
           "--max-usd", f"{p['max_usd']:g}"]
    code, out, errtext, sec = bench.execute(cmd, tmp, env(), p["timeout"])
    bad = [] if code == 0 else ["срок вышел" if code is None else "прогон bench без вердикта"]
    return code, {"answer": out[-TEXT_MAX:], "stderr": errtext[-2000:], "seconds": round(sec, 1)}, bad


def journal(p, text):
    """Строка в журнал карточек пробы; закрытой или пропавшей карточки нет — тревога, итог уже записан."""
    T = P.tasks_mod()
    for tid in p["tasks"]:
        try:
            T.task_set(P.PANTHEON, P.now(), tid, {}, note=text, actor="плановый проход")
        except (OSError, ValueError) as e:
            P.alert_once("probe-card", tid, f"живая проба {p['name']}: в карточку {tid} не записано ({e}); {text}",
                         "pantheon-tick")


def finish(qdir, window, rid, p, res):
    path = O.root("probes", rid + ".json")
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    P.write_json(path, {"id": rid, "probe": p["name"], "tasks": p["tasks"], "time": P.stamp(), **res})
    ok = res["code"] == 0
    note = (f"живая проба {p['name']} ({rid}): код {res['code']} — "
            + ("ожидания сошлись" if ok else "; ".join(res["bad"])[:400]) + f"; итог: {P.tilde(path)}")
    journal(p, note)
    O.save_result(qdir, rid, {"kind": KIND, "state": "done", "code": res["code"], "note": note,
                              "tail": res.get("answer", "")[-1500:]})
    O.log_event(id=rid, kind=KIND, event="done", window=window, probe=p["name"], code=res["code"], usd=res.get("usd"))


def handle(qdir, window, rid, req):
    if os.path.lexists(O.root("runs", rid + ".json")):
        O.log_event(id=rid, kind=KIND, event="refused", window=window, why="повтор ID — итог прежней заявки не тронут")
        return
    p = probes()[req["name"]]
    why = reserve(p["max_usd"])
    if why:
        O.save_result(qdir, rid, {"kind": KIND, "state": "failed", "why": why})
        O.log_event(id=rid, kind=KIND, event="refused", window=window, why=why)
        return
    P.write_json(live_file(), {"id": rid, "qdir": qdir, "name": p["name"]})
    O.save_result(qdir, rid, {"kind": KIND, "state": "running"})
    tmp = os.path.realpath(tempfile.mkdtemp(prefix="pantheon-probe-"))
    try:
        code, res, bad = (run_bench if "bench" in p else run_claude)(p, tmp)
    except (OSError, ValueError) as e:
        code, res, bad = None, {}, [f"проба не запустилась: {e}"]
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    finish(qdir, window, rid, p, {**res, "exit": code, "bad": bad, "code": 1 if bad else 0})
    os.unlink(live_file())


def pending():
    """Тику: есть заявка или прерванная проба."""
    return O.pending_env(KIND) or os.path.lexists(live_file())


def recover():
    """Прежний проход убит: его пробе — итог, но не повтор."""
    if not os.path.lexists(live_file()):
        return
    live = P.read_json(live_file(), None)
    rid = str(live.get("id")) if isinstance(live, dict) else ""
    p = probes().get(live.get("name")) if rid else None
    if p and O.ID_RE.fullmatch(rid) and (P.read_json(O.root("runs", rid + ".json"), None) or {}).get("state") not in O.FINAL:
        finish(live.get("qdir"), None, rid, p, {"exit": None, "code": 1, "bad": ["проход прерван — подай заявку заново"]})
    os.unlink(live_file())


def main(_rest):
    if O._in_claude():
        return 2
    with P.lock("outside-probe", block=False) as got:
        if not got:
            return 0
        recover()
        for _ in range(ROUNDS):   # по одной: убитый заход не теряет остальные заявки
            todo = O.requests((KIND,), limit=1)
            if not todo:
                break
            handle(*todo[0][2:])
    return 0
