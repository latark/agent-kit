"""Снимок состояния Пантеона для панелей (metis-1705): `pantheon snapshot --json` и файл STATE/snapshot.json.

Только чтение: файлы STATE и PANTHEON, которые уже обновляет плановый проход; сети, `claude` и `gh` нет. Пишет один
файл — сам снимок (write: временный файл и os.replace, права 0600). Его кладёт проход доски (pantheon.snapshot_sync).

  {"schema": 1, "at": <с>, "waiting": [...], "sections": {<имя>: {"as_of": <с|null>, "error": <строка|null>, "items": [...]}}}

Разделы: asks, merges, perms, windows, jobs, alerts, prs, tasks, limit. Сбой раздела — его error, остальные целы.
waiting — что ждёт владельца, готовыми строками в порядке KINDS: {"kind", "id", "text", "where"}.

Личное (Privacy): текст карточки, вопроса, окна и тревоги идёт в снимок, только если направление есть в domains.json и
его папки не в [private] policy.toml. Остальное — личные направления, входящие, мастерская, окна вне реестра — номером
или именем с пометкой private. Слов владельца (owner-log, поля answer и requested), тел карточек, команд из запросов
разрешения, сокетов и ключей в снимке нет.

Модуль-лист: ядро (модуль pantheon) приходит аргументом core, грузится через _plugin_map_mod.
"""
import contextlib
import json
import os
import re
import sys
import tempfile

SCHEMA = 1
NAME = "snapshot.json"
KINDS = ("touchid", "perm", "session", "ask", "do")
KIND_RU = {"touchid": "Touch ID", "perm": "разрешение", "session": "окно", "ask": "вопрос", "do": "руками"}
TEXT_MAX = 160
LONG_MAX = 600
DAY = 86400
TICK_STALE = 180  # с без планового прохода — стоит (как в pantheon status)
ALERT_RE = re.compile(r"(\d{4}-\d\d-\d\d \d\d:\d\d) · (.*?) · (.*)")
WHY_RE = re.compile(r'Зачем: "(.*?)"\. Совет')  # поле вопроса perm.question; команду из вопроса не берём
COPY_RE = re.compile(r" \(\d+\)$")
WAITS_RE = re.compile(r"(.*?ждёт вас(?: \d+ мин)?: )(.*)", re.S)
TOOL_RE = re.compile(r"(Bash|Read|Edit|MultiEdit|Write|NotebookEdit|Glob|Grep|Agent|Task|Skill|Monitor|Web(?:Fetch|Search)|mcp__[\w-]+)"
                     r"\s*(?:→|[:(]).*", re.S)
PERM_ASK_RE = re.compile(r"(просит разрешение)(?:( — «[\w-]+»))?.*", re.S)  # тревога хука wait-owner: дальше — команда
ALERT_WINDOW_RE = re.compile(r"\bокн\w* ([A-Za-z][\w-]*)|([A-Za-z][\w-]*)(?: \(\d+\))? \([0-9a-f]{8}\)")


# --- общее со `pantheon status` -----------------------------------------------------------------------------------

def job_problem(core, job, st):
    """Почему задание расписания нездорово, или None. Выключенное — None."""
    if job.get("enabled") is False or st.get("disabled"):
        return None
    if core.direction_job(job) is not None:
        why = core.direction_job_problem(job)
        if why:
            return f"окно направления не поднять: {why}"
    else:
        argv = core.parse_command(job.get("command"))
        why = "команда не разрешена" if argv is None else core.job_window_problem(argv)
        if why:
            return why
    if st.get("paused"):
        return "на паузе"
    if st.get("last_rc") not in (None, 0):
        return f"упала, код {st['last_rc']} ({core.ago(st.get('last_start'))})"
    return None


def alerts_day(core, t):
    """Тревоги за сутки → (вам, в журнал, Зевсу): строки alerts.md. Файла нет — OSError."""
    day = core.stamp(t - DAY)[:16].replace("T", " ")
    with open(os.path.join(core.PANTHEON, "alerts.md"), encoding="utf-8") as fh:
        recent = [ln.strip() for ln in fh if re.match(r"\d{4}-\d\d-\d\d \d\d:\d\d · ", ln) and ln[:16] >= day]
    N = core.notify_mod()  # план трения 1.6: пометка журнала — в самой строке, просьбы координатору — по виду
    jr = [ln for ln in recent if N.journal_line(ln.split(" · ", 2)[-1])]
    zeus = [ln for ln in recent if N.alert_route(ln.split(" · ", 2)[-1])[0] == "zeus"]
    return [ln for ln in recent if ln not in jr and ln not in zeus], jr, zeus


# --- личное и чистка текста ---------------------------------------------------------------------------------------

class Privacy:
    """Чьи тексты можно показать: направление есть в domains.json и его папки не личные. policy.toml или domains.json не
    прочитать — исключение: раздел отдаёт ошибку, а не текст без проверки."""

    def __init__(self, core):
        policy, err = core.private_extract_mod().load_policy()
        doms = core.board_domains()
        if err or not doms:
            raise ValueError(err or "domains.json пуст или не читается")
        conf = core.private_conf(policy)
        self.closed = {self._real(core, x) for x in conf["paths"] + conf["web_paths"]}
        self.closed |= {os.path.realpath(os.path.join(core.AI_HOME, "knowledge", x)) for x in core.moved_mod().PERSONAL}
        coords = set(conf["coordinators"])
        self.public = {d for d, dirs in doms.items() if d not in coords and isinstance(dirs, list)
                       and not any(self._touches(x, self.closed) for x in dirs)}
        self.personal = set(doms) - self.public
        self.home = os.path.realpath(core.HOME)

    @staticmethod
    def _real(core, x):
        p = os.path.join(core.HOME, x[2:]) if x.startswith("~/") else x
        if not os.path.isabs(p) or "\0" in p:
            raise ValueError("[private] policy.toml: путь не «~/…» и не абсолютный")
        return os.path.realpath(p)

    @staticmethod
    def _touches(folder, closed):
        p = os.path.realpath(os.path.expanduser(str(folder))) + os.sep
        return any(p.startswith(c + os.sep) or (c + os.sep).startswith(p) for c in closed)

    def window(self, name):
        """Направление окна с открытым текстом или None: «metis-pantheon (2)» — metis-pantheon."""
        base = COPY_RE.sub("", str(name or ""))
        return base if base in self.public else None

    def hidden_rx(self, names):
        """Шаблон, по которому строка тревоги — о личном: направление, его карточки, входящие, закрытые папки, чужие
        окна (names). Имя внутри пути или ветки (feat/plutus-0012-x) — тоже оно."""
        words = {re.escape(x) for x in self.personal | {n for n in names if len(n) > 3}}
        for p in self.closed:
            words.add(re.escape(p))
            if p.startswith(self.home + os.sep):
                words.add(re.escape("~" + p[len(self.home):]))
        ids = {re.escape(d.split("-")[0]) + r"-\d{3,}" for d in self.personal} | {r"inbox-\d{3,}", r"daedalus-\w+"}
        return re.compile(r"(?<![A-Za-z0-9])(?:" + "|".join(sorted(words | ids)) + r")(?![A-Za-z0-9])")

    def alert_hidden(self, line, rx):
        """Строка о личном или об окне, которого нет среди открытых направлений (в agents.json его уже может не быть)."""
        names = (a or b for a, b in ALERT_WINDOW_RE.findall(line))
        return bool(rx.search(line)) or any(n != "zeus" and not self.window(n) for n in names)


class Ctx:
    """Входы одного снимка: время, модули и карточки читаются один раз."""

    def __init__(self, core, t, tasks=None):
        self.core, self.t = core, t
        self.B, self.T = core.boardtext_mod(), core.tasks_mod()
        self._scrub = core.denials_mod().scrub
        self._tasks, self._privacy, self._agents = tasks, None, None

    def text(self, s, limit=LONG_MAX):
        """Одна строка без управляющих знаков и секретов."""
        s = self._scrub(self.B.clean(s), 100_000)
        return s if len(s) <= limit else s[:limit - 1].rstrip() + "…"

    @property
    def tasks(self):
        if self._tasks is None:
            self._tasks = self.T.load_tasks(self.core.PANTHEON, self.T.WORK_TYPES)
        return self._tasks

    @property
    def privacy(self):
        if self._privacy is None:
            self._privacy = Privacy(self.core)
        return self._privacy

    @property
    def agents(self):
        """(записи agents.json, время файла); файла нет или он битый — исключение."""
        if self._agents is None:
            p = self.core.path("agents.json")
            with open(p, encoding="utf-8") as fh:
                rows = json.load(fh)["agents"]
            self._agents = [a for a in rows if isinstance(a, dict)], os.path.getmtime(p)
        return self._agents

    def state(self, name):
        d = self.core.read_json(self.core.path(name), {})
        return d if isinstance(d, dict) else {}


# --- разделы: функция(ctx) → (as_of, items) -----------------------------------------------------------------------

def s_asks(c):
    cards = c.B.owner_cards(c.tasks, lambda h: c.T.Roles(()).name(c.T.assignee(h)) == c.T.OWNER_NODE)
    out = []
    for kind in ("ask", "do"):
        for tid in cards[kind]:
            h = c.tasks[tid][1]
            it = {"id": tid, "kind": kind, "direction": h.get("direction"), "priority": h.get("priority", 2)}
            if h.get("direction") in c.privacy.public:
                it.update(title=c.text(h.get("title"), TEXT_MAX), question=c.text(h.get("question") or "") or None)
                if isinstance(h.get("options"), list) and h["options"]:
                    it["options"] = [c.text(x, 300) for x in h["options"]]
            else:
                it["private"] = True
            out.append(it)
    return c.t, out


def s_merges(c):
    prs = {(p["repo"].lower(), p["number"]): p for p in c.B.open_prs(c.core.path("autoclose-prs.json")) or []}
    out = []
    for q in c.core.merge_mod().queue():
        it = {"repo": q["repo"], "pr": q["pr"], "head": q["sha"][:7], "since": int(q["created"])}
        for tid in prs.get((q["repo"].lower(), q["pr"]), {}).get("ids") or []:
            h = (c.tasks.get(tid) or (None, {}))[1]
            if h.get("title") and h.get("direction") in c.privacy.public:
                it["title"] = c.text(h["title"], TEXT_MAX)
                break
        if q.get("batch"):
            it["batch"] = q["batch"]
        out.append(it)
    return c.t, out


def s_perms(c):
    """Живые заявки perm: ждут, срок не вышел, процесс хука жив (как perm.perm_live)."""
    out, d = [], c.core.path("perm")
    for f in sorted(os.listdir(d)) if os.path.isdir(d) else []:
        r = c.core.read_json(os.path.join(d, f), {}) if re.fullmatch(r"perm-[0-9a-f]{8}\.json", f) else None
        if not isinstance(r, dict) or r.get("status") != "waiting" or float(r.get("deadline") or 0) <= c.t \
                or (r.get("pid") and not c.core.pid_alive(r["pid"])):
            continue
        it = {"id": f[:-5], "window": c.text(r.get("window"), 60), "tool": c.text(r.get("tool"), 128),
              "since": int(r.get("created") or 0), "session": c.text(r.get("attach"), 40)}
        why = WHY_RE.search(str(r.get("question") or ""))
        if c.privacy.window(r.get("window")):
            it["question"] = c.text(why.group(1), 300) if why else None
        else:
            it["private"] = True
        out.append(it)
    return c.t, out


def asked_for(why):
    """Чего ждёт окно, без цели: «Bash → команда», «Bash: команда» — «Bash» (команд и путей из запросов в снимке нет)."""
    return TOOL_RE.sub(r"\1", str(why or "").split(" → ", 1)[0].strip())


def alert_text(s):
    """Текст тревоги без команды из запроса разрешения: остаются окно и инструмент."""
    s = PERM_ASK_RE.sub(lambda m: m.group(1) + (m.group(2) or ""), s)
    m = WAITS_RE.fullmatch(s)
    return m.group(1) + asked_for(m.group(2)) if m else s


def s_windows(c):
    rows, at = c.agents
    out = []
    for a in rows:
        d = c.privacy.window(a.get("name"))
        base = COPY_RE.sub("", str(a.get("name") or ""))
        it = {"name": c.text(a.get("name") or "", 60), "id": a.get("id") or str(a.get("sessionId") or "")[:8],
              "state": a.get("state") or a.get("status"), "waiting_for": None,
              "direction": d or (base if base in c.privacy.personal else None)}
        if a.get("waitingFor"):
            if d:
                it["waiting_for"] = c.text(asked_for(a["waitingFor"]), 200)
            else:
                it["private"] = True
        out.append(it)
    return at, out


def s_jobs(c):
    """Первым — плановый проход с возрастом, дальше только нездоровые задания."""
    last = None
    with contextlib.suppress(OSError, ValueError), open(c.core.path("last-tick")) as fh:
        last = float(fh.read())
    age = int(c.t - last) if last else None
    why = "весь планировщик на паузе" if os.path.exists(c.core.path("paused")) \
        else "стоит" if age is None or age > TICK_STALE else None
    out = [{"name": "плановый проход", "age_sec": age, "problem": why}]
    for job in c.core.load_schedule().get("job") or []:
        st = c.core.job_state(job["name"])
        bad = job_problem(c.core, job, st)
        if bad:
            out.append({"name": job["name"], "age_sec": int(c.t - st["last_start"]) if st.get("last_start") else None,
                        "problem": c.text(bad, 200)})
    return last, out


def s_alerts(c):
    try:
        names = {COPY_RE.sub("", str(a.get("name") or "")) for a in c.agents[0]}
    except (OSError, ValueError, KeyError, TypeError):
        names = None  # чьи окна — неизвестно: текст тревог не показываем
    rx = c.privacy.hidden_rx({n for n in names or () if n not in c.privacy.public and n != "zeus"})
    out = []
    for ln in alerts_day(c.core, c.t)[0]:
        m = ALERT_RE.fullmatch(ln)
        if not m:
            continue
        it = {"at": m.group(1), "from": c.text(m.group(2), 60)}
        if names is None or c.privacy.alert_hidden(ln, rx):
            it.update(text="о личном или о входящих — полностью в alerts.md", private=True)
        else:
            it["text"] = c.text(alert_text(m.group(3)), 300)
        out.append(it)
    return os.path.getmtime(os.path.join(c.core.PANTHEON, "alerts.md")), out


def s_prs(c):
    p = c.core.path("autoclose-prs.json")
    prs = c.B.open_prs(p)
    if prs is None:
        raise ValueError("кэша открытых PR нет или он не читается")
    revs, nums = c.B.reviews(c.core.PANTHEON), [x["number"] for x in prs]
    shared = {n for n in nums if nums.count(n) > 1}
    out = []
    for x in prs:
        said = []
        for lane, r in sorted(c.B.pr_lanes(x, revs, shared)[0].items()):
            old = x["head"] and r["head"] and not x["head"].startswith(r["head"])
            said.append((lane + " " if lane else "") + (r["verdict"] or "без вердикта") + (" (старый head)" if old else ""))
        out.append({"repo": x["repo"], "number": x["number"], "head": x["head"][:7], "ids": x["ids"], "core": x["core"],
                    "verdict": ", ".join(said) or None})
    fetched = c.state("autoclose-prs.json").get("fetched")
    return fetched if isinstance(fetched, (int, float)) else os.path.getmtime(p), out


def s_tasks(c):
    """Только счётчики: по статусам и по направлениям (открытые — не done и не dropped)."""
    by_st, by_dir = {}, {}
    for _, h, *_ in c.tasks.values():
        if h.get("type") != "task":
            continue
        st, d = h.get("status"), str(h.get("direction"))
        by_st[st] = by_st.get(st, 0) + 1
        by_dir.setdefault(d, {})[st] = by_dir.setdefault(d, {}).get(st, 0) + 1
    return c.t, [{"by": "status", "name": k, "count": v} for k, v in sorted(by_st.items())] + [
        {"by": "direction", "name": d, "open": sum(n for s, n in v.items() if s not in ("done", "dropped")),
         "statuses": v} for d, v in sorted(by_dir.items())]


def s_limit(c):
    """Пять часов и неделя — читатель night.py. Свой экземпляр модуля: запись отметки сброса в нём выключена."""
    N = c.core._plugin_map_mod("night")
    N.set_core(c.core)
    for part in N._PARTS:
        for save in ("mark_max_save", "mark_jump_save", "_mark_field_save"):
            if hasattr(part, save):
                setattr(part, save, lambda *_: None)
    snap, m = N.snapshot(c.t), N.measure(c.t)
    if snap["at"] is None:
        raise ValueError(m["why"])
    out = []
    if snap["five"]:
        out.append({"name": "five_hour", "used_pct": snap["five"][0], "resets_at": int(snap["five"][1])})
    out.append({"name": "week", "used_pct": m["used"], "resets_at": int(m["resets"]) if m["resets"] else None,
                "line_pct": round(m["line"], 1) if m["line"] is not None else None, "zone": m["zone"],
                "note": m["why"] or None})
    return snap["at"], out


SECTIONS = {"asks": s_asks, "merges": s_merges, "perms": s_perms, "windows": s_windows, "jobs": s_jobs,
            "alerts": s_alerts, "prs": s_prs, "tasks": s_tasks, "limit": s_limit}


# --- «ждут вас» ---------------------------------------------------------------------------------------------------

def touchid_covered(c, why, queued):
    """Вопрос окна «подтвердить #N по Touch ID» отдельной строкой не нужен: #N уже есть заявкой или PR закрыт.
    merge.touchid_stale сюда не годится — спрашивает gh; открытые PR берутся из кэша."""
    M = c.core.merge_mod()
    nums = {int(n) for n in M.PR_NUM.findall(why)}
    if not nums or not M.TOUCHID_WORD.search(why):
        return False
    prs = c.B.open_prs(c.core.path("autoclose-prs.json"))
    return nums <= queued or (prs is not None and not nums & {p["number"] for p in prs})


def waiting_windows(c, merges, perms):
    """(строки окон, id карточек о тех же окнах). Окно ждёт, если у него blocked с вопросом или дежурный держит его в
    wait-cards.json (умершее окно с вопросом); запрос уже есть строкой perm или touchid — не повторяем."""
    if not -60 <= c.t - c.agents[1] < c.core.AGENTS_FRESH:
        return [], set()  # снимок окон старый — о них ничего не утверждаем
    held = {str(v.get("sid")): v for v in c.state("wait-cards.json").values() if isinstance(v, dict) and v.get("sid")}
    ghosts = [v for v in c.state("ghost-asks.json").values() if isinstance(v, dict) and v.get("card")]
    queued = {n for q in merges for n in [q["pr"], *q.get("batch", [])]}
    asked, out, cards = {p["session"] for p in perms}, [], set()
    for a in c.agents[0]:
        sid, name = str(a.get("id") or ""), str(a.get("name") or "")
        rec = held.get(sid) or {}
        why = str(a.get("waitingFor") or rec.get("known") or "")
        if not sid or not (a.get("state") == "blocked" and why or rec and a.get("state") == "failed"):
            continue
        cards |= {rec["card"]} if rec.get("card") else set()
        cards |= {g["card"] for g in ghosts if sid in (g.get("sids") or [])}
        if sid in asked or touchid_covered(c, why, queued):
            continue
        text = f"Окно {name} ждёт ответа" + (f": {asked_for(why)}" if why and c.privacy.window(name) else "")
        out.append({"kind": "session", "id": sid, "text": text, "where": f"claude attach {sid}"})
    return out, cards


def collect_waiting(c, sec):
    merges, perms, asks = (sec[k]["items"] for k in ("merges", "perms", "asks"))
    out, seen = [], set()
    for q in merges:
        nums = q.get("batch") or [q["pr"]]
        if (q["repo"], tuple(nums)) in seen:
            continue  # пачка — одно окно Touch ID на все её PR
        seen.add((q["repo"], tuple(nums)))
        out.append({"kind": "touchid", "id": f"{q['repo']}#{q['pr']}", "where": "окно Touch ID на этом Mac",
                    "text": f"Слить {q['repo'].rsplit('/', 1)[-1]} " + ", ".join(f"#{n}" for n in nums)
                            + (f": {q['title']}" if q.get("title") else "")})
    out += [{"kind": "perm", "id": p["id"], "where": "окно Зевса",
             "text": f"Окно {p['window']} просит разрешение: {p['tool']}" + (f" — {p['question']}" if p.get("question") else "")}
            for p in perms]
    windows, cards = [], set()
    if sec["windows"]["error"] is None:
        windows, cards = waiting_windows(c, merges, perms)
    out += windows
    for it in asks:
        if it["id"] in cards:
            continue  # карточка о том же окне
        word = "ждёт ответа" if it["kind"] == "ask" else "сделать руками"
        out.append({"kind": it["kind"], "id": it["id"], "where": "окно Зевса или доска" if it["kind"] == "ask" else "доска",
                    "text": f"Карточка {it['id']}: {word}" if it.get("private") else it.get("question") or it["title"]})
    for x in out:
        x["text"] = c.text(x["text"], TEXT_MAX)
    return sorted(out, key=lambda x: KINDS.index(x["kind"]))  # внутри вида порядок прежний: у карточек — приоритет


def _error(c, e):
    return c.text(f"{type(e).__name__}: {e}", TEXT_MAX)


def collect(core, t=None, tasks=None):
    """Снимок словарём. tasks — уже загруженные карточки (load_tasks по WORK_TYPES), если есть."""
    c = Ctx(core, core.now() if t is None else t, tasks)
    sec = {}
    for name, fn in SECTIONS.items():
        try:
            at, items = fn(c)
            sec[name] = {"as_of": int(at) if at else None, "error": None, "items": items}
        except Exception as e:  # noqa: BLE001 — сбой раздела остаётся в нём
            sec[name] = {"as_of": None, "error": _error(c, e), "items": []}
    data = {"schema": SCHEMA, "at": int(c.t), "waiting": [], "sections": sec}
    try:
        data["waiting"] = collect_waiting(c, sec)
    except Exception as e:  # noqa: BLE001 — список не собрать: разделы целы, причина видна в windows
        sec["windows"]["error"] = sec["windows"]["error"] or "waiting: " + _error(c, e)
    return data


def write(state, data):
    """state/snapshot.json атомарно, права 0600 (их ставит mkstemp). → путь."""
    p = os.path.join(state, NAME)
    fd, tmp = tempfile.mkstemp(prefix=NAME + ".", dir=state)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False)
        os.replace(tmp, p)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise
    return p


def main(rest, core):
    """pantheon snapshot [--json]"""
    if rest not in ([], ["--json"]):
        print("pantheon snapshot [--json]", file=sys.stderr)
        return 2
    data = collect(core)
    if rest:
        print(json.dumps(data, ensure_ascii=False))
        return 0
    for x in data["waiting"]:
        print(f"{KIND_RU[x['kind']]} · {x['id']} · {x['text']} → {x['where']}")
    if not data["waiting"]:
        print("вас ничего не ждёт")
    for name, s in data["sections"].items():
        if s["error"]:
            print(f"раздел {name} не собран: {s['error']}")
    return 0
