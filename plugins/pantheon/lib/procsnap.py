"""pantheon ps — снимок процессов Mac для окна роли (metis-1561): что ест память и чьё это. Только чтение.

  pantheon ps [--all]      таблица «pid, ppid, возраст, память, имя, сессия-владелец» по убыванию памяти (первые TOP,
                           --all — все) и очередь heavy и outside
  pantheon ps --snapshot   задача планового прохода раз в 5 мин (schedule-defaults.toml): пишет <state>/ps/snapshot.json

Окно роли (есть PANTHEON_TMP) — в песочнице и чужих процессов не видит, поэтому читает снимок прохода и называет его
возраст. Вне окна список берётся сразу, а не вышло (песочница без PANTHEON_TMP) — тоже из снимка.
Аргументов и окружения процессов здесь нет вовсе: у ps просим только имя исполняемого файла (ucomm, от него basename);
cwd (lsof) нужен, чтобы назвать направление и worktree, сам путь не выводится и не сохраняется.
Заявок outside с одной папки — не больше MAX_REQ самых новых, остальные только числом: иначе снимок вырос бы за 1 МБ чтения.
Каждый вызов, и упавший тоже, — строка JSON в журнале (время, режим, код; без аргументов процессов): в окне —
<кэш окна>/ps/calls.jsonl (кэш — по PANTHEON_TMP, а в окнах hq и hestia без него — по XDG_CACHE_HOME),
вне окна — <state>/logs/ps.jsonl; выше 400 тыс. байт остаётся хвост (trim_log).
Коды: 0 — показано или записано; 1 — список процессов, снимок или журнал не прочитан или не записан; 2 — ошибка вызова;
75 — в окне роли снимка нет или он старше STALE: плановый проход не идёт (pantheon jobs).
"""
import fcntl
import json
import os
import re
import stat
import subprocess
import time

TOP = 40
STALE = 15 * 60
MAX_REQ = 20  # заявок outside с одной папки в снимке
PS_ARGV = ["ps", "-axo", "pid=,ppid=,etime=,rss=,ucomm="]  # ucomm — имя файла; args и command сюда не добавлять
SLOTS = ("heavy-cmd-1", "heavy-cmd-2", "heavy-server", "heavy-full")  # как bin/heavy
ACTIVE = ("queued", "preparing", "running")
RID_RE = re.compile(r"\d{8}-\d{6}-[0-9a-f]{6}")


def _now():
    return float(os.environ.get("PANTHEON_NOW") or time.time())


def _clean(s):
    """Чужая строка (имя процесса, сессии, окна) — без управляющих символов и не длиннее 48."""
    return "".join(c for c in str(s) if c.isprintable()).strip()[:48]


def _run(argv):
    try:
        r = subprocess.run(argv, capture_output=True, text=True, errors="replace", timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return None, ""
    return r.returncode, r.stdout


def _read_json(path):
    """Обычный файл до 1 МБ, не ссылка и не FIFO → объект; иначе None."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        data = json.loads(os.read(fd, 1 << 20).decode("utf-8", "replace"))
    except (OSError, ValueError, RecursionError):  # RecursionError: глубоко вложенный JSON в пределах 1 МБ
        return None
    finally:
        os.close(fd)
    return data if isinstance(data, dict) else None


def _text(v, default=""):
    """Поле заявки — только строка: str() от глубоко вложенного списка падает RecursionError."""
    return v if isinstance(v, str) and v else default


def _names(d):
    try:
        return sorted(os.listdir(d))
    except OSError:
        return []


# --- сбор (только вне песочницы) --------------------------------------------------------

def processes(cu):
    """[dict(pid, ppid, age, mem МБ, name)]; None — список не прочитан."""
    if cu._faked():  # тест с подменой свопа или давления не читает процессы владельца (как culprits.ps_all)
        return []
    code, out = _run(PS_ARGV)
    if code != 0:
        return None
    procs = []
    for ln in out.splitlines():
        f = ln.split(None, 4)
        if len(f) == 5 and f[0].isdigit() and f[1].isdigit() and f[3].isdigit() and cu._etime(f[2]) is not None:
            procs.append({"pid": int(f[0]), "ppid": int(f[1]), "age": cu._etime(f[2]), "mem": int(f[3]) / 1024,
                          "name": _clean(os.path.basename(f[4].strip()))})
    return procs


def _top_memory(cu, procs):
    """Память из top (с сжатой) вместо RSS; top не ответил — остаётся RSS."""
    _, out = _run(["top", "-l", "1", "-stats", "pid,mem,cmprs"])
    mem = {}
    for ln in out.splitlines():
        m = re.match(r"\s*(\d+)\s+(\S+)\s+(\S+)\s*$", ln)
        if m and cu._mb(m.group(2)) is not None:
            mem[int(m.group(1))] = cu._mb(m.group(2))
    for p in procs:
        p["mem"] = round(mem.get(p["pid"], p["mem"]))


def _cwds():
    _, out = _run(["lsof", "-a", "-d", "cwd", "-Fn"])
    pid, cwds = None, {}
    for ln in out.splitlines():
        if ln.startswith("p") and ln[1:].isdigit():
            pid = int(ln[1:])
        elif ln.startswith("n") and pid is not None:
            cwds[pid] = ln[1:]
    return cwds


def _place(cu, cwd, roots):
    """cwd → «направление» или «направление, worktree X»; вне папок направлений — пусто."""
    m = cu.WT_RE.search(cwd)
    if m:
        d = roots.get(os.path.realpath(m.group(1)))
        if d:
            return f"{d}, worktree {m.group(2)}"
    for root, d in sorted(roots.items(), key=lambda x: -len(x[0])):
        if cwd == root or cwd.startswith(root.rstrip("/") + "/"):
            return d
    return ""


def owners(cu, procs):
    """Ставит p["owner"]: сессия claude выше по цепочке ppid, иначе место по cwd. → False — сессии не прочитаны."""
    agents = cu.agents_strict()
    ctx = cu.context(agents or [])
    parents = {p["pid"]: p["ppid"] for p in procs}
    cwds = _cwds()
    for p in procs:
        pid, seen = p["pid"], set()
        while pid > 1 and pid not in seen and pid not in ctx["sessions"]:
            seen.add(pid)
            pid = parents.get(pid, 0)
        if pid in ctx["sessions"]:
            p["owner"] = _clean(ctx["sessions"][pid])
        else:
            p["owner"] = _clean(_place(cu, cwds.get(p["pid"], ""), ctx["roots"]))
    return agents is not None


def _locked(path):
    """True — файл под чужим flock (занято), False — свободен, None — нет файла."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        return False
    except OSError:
        return True
    finally:
        os.close(fd)


def queues(state, home):
    locks = os.path.join(state, "locks")
    busy = [n for n in SLOTS if _locked(os.path.join(locks, n + ".lock"))]
    tickets = os.path.join(locks, "heavy-queue")
    waiting = sum(1 for n in _names(tickets) if _locked(os.path.join(tickets, n)))
    runs, seen = [], set()
    rdir = os.path.join(state, "outside", "runs")
    for n in _names(rdir):
        rid = n[:-len(".json")]
        r = _read_json(os.path.join(rdir, n)) if n.endswith(".json") and RID_RE.fullmatch(rid) else None
        if r and r.get("state") in ACTIVE:
            window = os.path.basename(os.path.dirname(_text(r.get("qdir"))))
            seen.add(rid)
            runs.append({"id": rid, "state": r["state"], "kind": _clean(_text(r.get("kind"), "?")),
                         "window": _clean(window) if window != "outside" else ""})
    more = _requests(state, home, runs, seen)
    return {"busy": busy, "waiting": waiting, "outside": runs, "more": more}


def _sandbox_caches(home):
    return os.path.join(home, "Library", "Caches", "pantheon-sandbox")


def _requests(state, home, runs, seen):
    """Дописывает в runs заявки из очередей, не больше MAX_REQ самых новых с папки (id начинается со времени).
    → {окно: сколько не вошло}."""
    cache, more = _sandbox_caches(home), {}
    qdirs = [(os.path.join(state, "outside", "queue"), "")]
    qdirs += [(os.path.join(cache, w, "outside"), w) for w in _names(cache)]
    for d, window in qdirs:
        rids = [n[:-len(".req.json")] for n in _names(d) if n.endswith(".req.json")]
        rids = [rid for rid in rids if RID_RE.fullmatch(rid) and rid not in seen]
        if len(rids) > MAX_REQ:
            more[_clean(window)] = more.get(_clean(window), 0) + len(rids) - MAX_REQ
        for rid in rids[-MAX_REQ:]:
            r = _read_json(os.path.join(d, rid + ".req.json")) or {}
            seen.add(rid)
            runs.append({"id": rid, "state": "заявка", "kind": _clean(_text(r.get("kind"), "?")), "window": _clean(window)})
    return more


def collect(cu, state, home):
    """Снимок или None — список процессов не прочитан."""
    procs = processes(cu)
    if procs is None:
        return None
    sessions = True
    if procs:
        _top_memory(cu, procs)
        sessions = owners(cu, procs)
    procs.sort(key=lambda p: (-p["mem"], p["pid"]))
    return {"time": _now(), "sessions": sessions, "procs": procs, "queues": queues(state, home)}


def write_snapshot(path, snap):
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(snap, fh, ensure_ascii=False)
    os.replace(tmp, path)


# --- вывод и журнал ---------------------------------------------------------------------

def _age(sec):
    m = int(sec // 60)
    if m < 60:
        return f"{m}м"
    return f"{m // 60}ч{m % 60:02d}м" if m < 1440 else f"{m // 1440}д{m % 1440 // 60}ч"


def render(snap, note, every):
    """Таблица из снимка. Поля берём поимённо: лишнее, что оказалось в файле, не печатается."""
    procs, q = snap["procs"], snap["queues"]
    shown = procs if every else procs[:TOP]
    lines = [f"{note}; процессов {len(procs)}, показано {len(shown)} (по памяти)"]
    if not snap["sessions"]:
        lines.append("сессии claude не прочитаны — владелец только по папке")
    lines.append(f"{'PID':>7} {'PPID':>7} {'ВОЗРАСТ':>8} {'ПАМЯТЬ':>8}  {'ИМЯ':<24} СЕССИЯ-ВЛАДЕЛЕЦ")
    for p in shown:
        mem = f"{p['mem']}МБ"
        lines.append(f"{p['pid']:>7} {p['ppid']:>7} {_age(p['age']):>8} {mem:>8}  {p['name']:<24} {p['owner'] or '—'}")
    if len(shown) < len(procs):
        rest = sum(p["mem"] for p in procs[len(shown):])
        lines.append(f"ещё {len(procs) - len(shown)} процессов, {rest} МБ всего (--all)")
    lines.append(f"очередь heavy: занято {', '.join(q['busy']) or 'ничего'}; ждут места: {q['waiting']}")
    more = q.get("more") or {}
    lines.append(f"очередь outside: {len(q['outside']) + sum(more.values()) or 'пусто'}")
    lines += [f"  {r['id']} {r['kind']} {r['state']} {r['window'] or '—'}" for r in q["outside"]]
    lines += [f"  ещё {n} заявок {w or '—'} не показаны (в снимке до {MAX_REQ} с папки)" for w, n in more.items()]
    return "\n".join(lines)


def _show_snapshot(path, every, why=""):
    """→ (код, возраст в секундах или None)."""
    snap = _read_json(path)
    try:
        age = max(0, _now() - snap["time"])
        stamp = time.strftime("%Y-%m-%d %H:%M", time.localtime(snap["time"]))
        text = render(snap, f"{why}снимок планового прохода: {_age(age)} назад ({stamp})", every)
    except (AttributeError, KeyError, TypeError, ValueError):
        print(f"pantheon ps: {why}снимка нет или он не читается — плановый проход пишет его раз в 5 мин (pantheon jobs)")
        return 75, None
    print(text)
    if age > STALE:
        print(f"pantheon ps: снимок устарел ({_age(age)}) — плановый проход не идёт? (pantheon jobs)")
        return 75, age
    return 0, age


def _window_dir():
    """Кэш окна роли (родитель PANTHEON_TMP) или None — мы вне окна."""
    tmp = os.environ.get("PANTHEON_TMP")
    return os.path.dirname(os.path.realpath(tmp)) if tmp else None


def _journal_window(home):
    """Кэш окна для журнала: по PANTHEON_TMP, а нет его (hq, hestia) — родитель XDG_CACHE_HOME, если это окно
    pantheon-sandbox (state/logs таким окнам закрыт). None — мы вне окна."""
    win = _window_dir()
    xdg = os.environ.get("XDG_CACHE_HOME")
    if win or not xdg:
        return win
    win = os.path.dirname(os.path.realpath(xdg))
    return win if os.path.dirname(win) == os.path.realpath(_sandbox_caches(home)) else None


def journal(state, row, trim, win):
    """Строка в журнал вызовов; trim (pantheon.trim_log) держит его в пределе. → None или причина отказа."""
    path = os.path.join(win, "ps", "calls.jsonl") if win else os.path.join(state, "logs", "ps.jsonl")
    try:
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        with os.fdopen(fd, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError as e:
        return f"{type(e).__name__}: {path}"
    trim(path)
    return None


def _call(argv, cu, state, home):
    """→ (режим для журнала, код, возраст снимка или None)."""
    path = os.path.join(state, "ps", "snapshot.json")
    window = _window_dir()
    if argv in (["-h"], ["--help"]):
        print(__doc__)
        return "help", 0, None
    if argv not in ([], ["--all"], ["--snapshot"]) or (argv == ["--snapshot"] and window):
        print("pantheon ps: вызов — pantheon ps [--all]; --snapshot пишет только плановый проход (не окно роли)")
        return "usage", 2, None
    every = argv == ["--all"]
    if window:
        return ("snapshot", *_show_snapshot(path, every))
    snap = collect(cu, state, home)
    if argv == ["--snapshot"]:
        if snap is None:
            print("pantheon ps: список процессов не прочитан (ps) — снимок не обновлён")
            return "write", 1, None
        try:
            write_snapshot(path, snap)
        except OSError as e:
            print(f"pantheon ps: снимок не записан ({type(e).__name__}: {path})")
            return "write", 1, None
        print(f"pantheon ps: снимок записан, процессов {len(snap['procs'])}")
        return "write", 0, None
    if snap is None:
        return ("snapshot", *_show_snapshot(path, every, "список процессов сейчас не прочитан; "))
    print(render(snap, "сейчас", every))
    return "live", 0, None


def main(argv, cu, state, home):
    """cu — lib/culprits.py с подключённым ядром: разбор etime и top, корни направлений, список сессий."""
    mode, code, age = "error", 1, None
    try:
        mode, code, age = _call(argv, cu, state, home)
    finally:  # упавший вызов тоже в журнале
        win = _journal_window(home)
        row = {"time": round(_now()), "mode": mode, "code": code, "ppid": os.getppid(),
               "window": _clean(os.path.basename(win or "")), "role": _clean(os.environ.get("PANTHEON_ROLE") or "")}
        if age is not None:
            row["snapshot_age"] = round(age)
        bad = journal(state, row, cu.P.trim_log, win)
        if bad:
            print(f"pantheon ps: вызов не записан в журнал ({bad})")
    return code or 1 if bad else code
