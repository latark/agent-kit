"""Стоимость задачи в токенах: `pantheon task cost ID` и `pantheon task cost --week` (идея владельца, 12.2026).

Надстройка над учётом задач (lib/metrics.py, metis-0294): цены и разбор usage — scripts/usage.py, поручение субагента и
времена задачи — metrics.py. Здесь — то, чего в учёте нет: расход самого окна, которое вело задачу.

Источник — транскрипты ~/.claude/projects/**/*.jsonl, вместе с субагентами: поля usage, модель, время, ветка, папка, id
задач из поручения и команды `pantheon task set|claim` (id и статус). Текст переписки не выводится и не сохраняется.
Одно сообщение пишется в транскрипт несколькими строками, а при продолжении сессии копируется в новый файл — по
message.id оно считается один раз, расход — по последней записи (первая неполная).

«Сессия → задача» (metis-0325): `task set status=…` и `task claim` сами пишут «время, сессия, задача, статус» из
CLAUDE_CODE_SESSION_ID в STATE/task-sessions.jsonl (log_session). Окну роли STATE закрыт песочницей — оно пишет тот же
файл в свою папку кэша, читаются все. Задачи без записи — по командам из транскрипта; команда, у которой есть запись,
второй раз не считается. Без переменной записи нет.

Связь задачи с расходом:
- точно — субагент, в поручении которого назван id (названо несколько — поровну), и записи с id в ветке или папке,
  кроме времени, когда окно вело другую задачу, а эту — нет;
- оценка — окно, которое взяло задачу (`pantheon task set ID status=doing`, `task claim ID`): его сообщения от взятия до
  следующей смены статуса — командой любого окна или записью в журнале карточки (плановый проход: «→ review»,
  закрытие по слиянию; перенос владельца на доске) — и его субагенты без id в поручении. Несколько задач в работе сразу — поровну между ними.
  Сообщения с id другой задачи в ветке или папке сюда не идут.
Ни той ни другой связи нет — числа нет: «связь не найдена».

Доллары — эквивалент цен API (usage.PRICE_DATE), а не списание: Claude Code идёт по подписке. Модель без цены — токены
без долларов. Файл или папка, которые не открылись (песочница окна роли), — число неполное, об этом строка; доступ
модуль не расширяет.

Файлы — только изменённые не раньше начала задачи (для недели — за 7 дней), построчно; на пачку задач — одно чтение.
Строку в журнал закрытой задачи пишет плановый проход (taskcli.cost_pass); deadline — его предел времени: TooLate.
M (metrics.py) ставит загрузчик taskcli.cost_mod.
"""
import errno
import json
import mmap
import os
import re
import stat
import sys
import time
from collections import Counter, defaultdict

M = None
DAY = 86400
KINDS = (("input", "вход"), ("write", "запись кэша"), ("read", "чтение кэша"), ("output", "выход"))
OUTSIDE = "вне направлений"
WHERE_ID_RE = re.compile(r"(?<![a-z0-9])[a-z][a-z0-9]{1,11}-\d{3,}(?!\d)")  # id в ветке и папке: worktree-metis-0294-x
SET_RE = re.compile(r"\s*set\s+([a-z][a-z0-9]{1,11}-\d{3,})\s[^\n]*?\bstatus=[\"']?([a-z]+)")
CLAIM_RE = re.compile(r"\s*claim\s+([a-z][a-z0-9]{1,11}-\d{3,})\b")

STATUSES = ("inbox", "todo", "doing", "waiting", "review", "done", "dropped")
ARROW_RE = re.compile(rf"→\s*({'|'.join(STATUSES)})\b")
PASS = "плановый проход: "  # чья запись журнала — смена статуса: чужое «inbox 1248 → done» в заметке агента не в счёт
# ход владельца на доске (tasks.py): колонки — ключи tasks.OWNER_TARGETS
OWNER_MOVE_RE = re.compile(r"владелец: перенёс «[^»]*» → «([^»]*)»")
OWNER_COLUMNS = {"Входящие": "inbox", "Очередь": "todo", "В работе": "doing", "Нужен ответ": "waiting",
                 "Ждёт вас": "waiting", "Готово": "done", "Отменено": "dropped"}
SESSIONS = "task-sessions.jsonl"
LINE_LIMIT = 4096  # запись — около 150 байт; длиннее — не запись
SID_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")
CACHES = ("Library", "Caches", "pantheon-sandbox")  # там же, где lib/tasknote.py
WINDOW_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,40}")


class TooLate(Exception):
    """Подсчёт не уложился в предел времени."""


class Files:
    """Транскрипты, изменённые не раньше since: mains {id сессии: [файлы]}, subs {id сессии: [файлы]}, denied — сколько
    файлов и папок не открылось."""

    def __init__(self, projects, since, deadline=None):
        self.deadline, self.bad = deadline, set()
        self.mains, self.subs = defaultdict(list), defaultdict(list)
        U, found = M.usage_mod(), []
        for cur, _, names in os.walk(projects, onerror=self._error):
            self.tick()
            for n in names:
                if n.endswith(".jsonl"):
                    p = os.path.join(cur, n)
                    try:
                        mt = os.path.getmtime(p)
                    except OSError as e:
                        self._error(e)
                        continue
                    if mt >= since:
                        found.append((mt, p))
        for _, p in sorted(found):  # старые раньше: у продолженной сессии последняя копия — самая полная
            (self.subs if "/subagents/" in p else self.mains)[U.session_of(p)].append(p)

    def _error(self, e):
        if not isinstance(e, FileNotFoundError):
            self.bad.add(e.filename or str(e))

    @property
    def denied(self):
        return len(self.bad)

    def tick(self):
        if self.deadline is not None and time.monotonic() > self.deadline:
            raise TooLate

    def has(self, path, words):
        """Есть ли в файле хоть одно из words (bytes); файл не открылся — нет, и он в denied."""
        self.tick()
        try:
            with open(path, "rb") as fh, mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ) as mm:
                return any(mm.find(w) >= 0 for w in words)
        except ValueError:  # пустой файл
            return False
        except OSError as e:
            self._error(e)
            return False

    def raw(self, path):
        """Строки файла (bytes) с проверкой предела времени; не открылся — он в denied."""
        try:
            with open(path, "rb") as fh:
                for n, raw in enumerate(fh):
                    if n % 200 == 0:
                        self.tick()
                    yield raw
        except OSError as e:
            self._error(e)

    @staticmethod
    def parse(raw):
        """Запись строки; не разобралась или не объект — {}."""
        try:
            d = json.loads(raw)
        except ValueError:
            return {}
        return d if isinstance(d, dict) else {}

    def lines(self, path, *words, some=(b"",)):
        """Записи JSON строк, где есть все words и хоть одно из some (bytes)."""
        for raw in self.raw(path):
            if all(w in raw for w in words) and any(w in raw for w in some):
                d = self.parse(raw)
                if d:
                    yield d

    def usage(self, path):
        """Сообщения модели файла: (запись, message, usage)."""
        for d in self.lines(path, b'"assistant"', b'"usage"'):
            m, u = _usage(d)
            if u is not None:
                yield d, m, u


def _usage(d):
    m = d.get("message")
    u = m.get("usage") if isinstance(m, dict) else None
    return (m, u) if d.get("type") == "assistant" and isinstance(u, dict) else (None, None)


class Sum:
    """Расход: токены по моделям и видам и $ по моделям (None — цены нет). Одно message.id — один раз."""

    def __init__(self):
        self.models, self.usd, self.links, self.seen = defaultdict(Counter), {}, Counter(), set()

    def add(self, m, u, d, share=1.0, link=""):
        key = m.get("id") or d.get("requestId")
        if key in self.seen:
            return
        self.seen.add(key)
        U = M.usage_mod()
        tk = U.tokens(u)
        if not any(tk[k] for k, _ in KINDS):  # служебная запись <synthetic>
            return
        name = str(m.get("model") or "модель не названа")[:60]
        fam = U.family(name)
        if u.get("speed") == "fast":  # быстрый режим дороже, его цен в таблице нет — токены без $
            name, fam = name + " (fast)", None
        for k, _ in KINDS:
            self.models[name][k] += tk[k] * share
        usd = sum(U.cost(fam, u)[0].values()) * share if fam else None
        if usd is not None:
            self.usd[name] = self.usd.get(name, 0.0) + usd
        self.links[link] += usd or 0.0

    def merge(self, other):
        """Прибавить чужой расход целиком; сообщения уже разведены по суммам (week_cost)."""
        for name, c in other.models.items():
            self.models[name].update(c)
        for name, usd in other.usd.items():
            self.usd[name] = self.usd.get(name, 0.0) + usd

    def tokens(self):
        out = Counter()
        for c in self.models.values():
            out.update(c)
        return out

    def total(self):
        return sum(self.tokens().values())

    def dollars(self):
        return sum(self.usd.values())

    def unpriced(self):
        return sorted(set(self.models) - set(self.usd))


# --- запись «сессия → задача» -------------------------------------------------------------------------------------

def _window_log(home, tmp):
    """Файл записи в кэше своего окна роли (PANTHEON_TMP=<кэш>/tmp) или None."""
    cache = os.path.dirname(os.path.realpath(tmp)) if tmp else ""
    ours = os.path.dirname(cache) == os.path.realpath(os.path.join(home, *CACHES))
    return os.path.join(cache, SESSIONS) if ours and WINDOW_RE.fullmatch(os.path.basename(cache)) else None


def log_session(state, home, tid, status, env=None):
    """Строка «время, сессия, задача, статус» после смены статуса командой. Без CLAUDE_CODE_SESSION_ID — ничего;
    не записалось — предупреждение в stderr, команда не падает."""
    env = os.environ if env is None else env
    sid = env.get("CLAUDE_CODE_SESSION_ID") or ""
    if not SID_RE.fullmatch(sid) or status not in STATUSES:
        return
    line = json.dumps({"t": round(time.time(), 3), "session": sid, "task": tid, "status": status}) + "\n"
    why = None
    for p in filter(None, (os.path.join(state, SESSIONS), _window_log(home, env.get("PANTHEON_TMP")))):
        try:
            fd = os.open(p, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
            try:
                os.write(fd, line.encode())
            finally:
                os.close(fd)
            return
        except OSError as e:
            why = e
    print(f"предупреждение · запись «сессия → задача» не сделана: {why}", file=sys.stderr)


def _log_lines(path, error):
    """Все строки файла записи, построчно: предела на размер нет — иначе новые записи за ним пропали бы."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as e:
        if e.errno not in (errno.ELOOP, errno.ENOTDIR):  # ссылка и не-папка окна — не запись
            error(e)
        return
    try:
        with os.fdopen(fd, "rb") as fh:
            if stat.S_ISREG(os.fstat(fh.fileno()).st_mode):
                yield from iter(lambda: fh.readline(LINE_LIMIT), b"")
    except OSError as e:
        error(e)


def _log_row(raw):
    """Строка записи → (время, сессия, id, статус) или None: файл окна — данные, чужая форма не берётся."""
    try:
        d = json.loads(raw)
        t, sid, tid, st = float(d["t"]), str(d["session"]), str(d["task"]), d["status"]
    except (ValueError, TypeError, KeyError):
        return None
    return (t, sid, tid, st) if SID_RE.fullmatch(sid) and WHERE_ID_RE.fullmatch(tid) and st in STATUSES else None


def session_log(state, home, error):
    """Записи из STATE и кэшей окон → [(время, сессия, id, статус)]; не открылось — error(исключение)."""
    caches = os.path.join(home, *CACHES)
    try:
        wins = sorted(os.listdir(caches))
    except OSError as e:
        error(e)
        wins = []
    paths = [os.path.join(state, SESSIONS)] + [os.path.join(caches, w, SESSIONS) for w in wins if WINDOW_RE.fullmatch(w)]
    return [row for p in paths for row in map(_log_row, _log_lines(p, error)) if row]


# --- окно, которое вело задачу -------------------------------------------------------------------------------------

def read(files, path, last):
    """Один проход по транскрипту → (смены статуса командами Bash [(время, id, статус)], сообщения модели
    [(время, id задач в ветке и папке, ключ)]); last[ключ] = (message, usage, запись) последней записи сообщения —
    только числа и имена, без текста. Команда с ошибкой не считается."""
    found, failed, used, seen = [], set(), [], set()
    for d in files.lines(path, some=(b'"usage"', b"pantheon task ", b'"is_error":true')):
        t, (m, u) = M.epoch(d.get("timestamp")), _usage(d)
        if m:
            key = m.get("id") or d.get("requestId")
            last[key] = ({"id": m.get("id"), "model": m.get("model")}, u, {"requestId": d.get("requestId")})
            if key not in seen:
                seen.add(key)
                used.append((t, _where(d), key))
        content = d["message"].get("content") if isinstance(d.get("message"), dict) else None
        for x in content if isinstance(content, list) else []:
            if not isinstance(x, dict):
                continue
            if x.get("is_error") is True:
                failed.add(x.get("tool_use_id"))
            cmd = (x.get("input") or {}).get("command") if t and x.get("name") == "Bash" else None
            for part in cmd.split("pantheon task ")[1:] if isinstance(cmd, str) else []:
                s, c = SET_RE.match(part), CLAIM_RE.match(part)
                if s or c:
                    found.append((x.get("id"), t, (s or c).group(1), s.group(2) if s else "doing"))
    return [(t, tid, st) for i, t, tid, st in found if i not in failed], used


def journal_events(tasks, tid):
    """Смены статуса из журнала карточки — записи планового прохода и переносы владельца на доске, кроме «doing» (окна в
    записи нет): [(время, None, статус)]. Время в журнале — с точностью до минуты, берём её конец: взятие в ту же минуту
    не должно остаться открытым."""
    out = []
    for t, text in M.journal(tasks[tid][2]) if tid in tasks else []:
        move = OWNER_MOVE_RE.fullmatch(text.strip())
        if move:
            st = OWNER_COLUMNS.get(move.group(1), "doing")
        elif text.startswith(PASS):
            st = "done" if "закрыта по слиянию" in text else (ARROW_RE.findall(text) or ["doing"])[-1]
        else:
            continue
        if st != "doing":
            out.append((t + 59, None, st))
    return out


def intervals(events, end):
    """[(время, сессия, статус)] одной задачи → [(сессия, начало, конец)]: от «doing» до следующей смены статуса любым
    окном, последняя — до end (закрытие задачи)."""
    out, cur = [], None
    for t, sid, st in sorted(events, key=lambda e: e[0]):
        if t > end:
            break
        if cur and st == "doing" and cur[0] == sid:
            continue
        if cur and t > cur[1]:
            out.append((*cur, t))
        cur = (sid, t) if st == "doing" else None
    if cur and end > cur[1]:
        out.append((*cur, end))
    return out


def _end(tasks, tid, now):
    v = tasks.get(tid)
    if not v or v[1].get("status") not in M.CLOSED:
        return now
    return M.task_times(v[1], v[2])[2] or now


def _where(d):
    return set(WHERE_ID_RE.findall(f"{d.get('gitBranch') or ''} {d.get('cwd') or ''}"))


def _events(ctx, files, tids, words, last):
    """→ ({id: [(время, сессия, статус)]}, {сессия: сообщения окна}): записи «сессия → задача» и команды транскриптов."""
    events, used, logged, asked = defaultdict(list), defaultdict(list), defaultdict(list), set()
    for t, sid, i, st in session_log(ctx.state, ctx.home, files._error):
        events[i].append((t, sid, st))
        logged[sid, i, st].append(t)
        if i in tids:  # команда в цикле или с переносом строки: id в транскрипте может не быть
            asked.add(sid)
    for sid, paths in files.mains.items():
        if sid in asked or any([files.has(p, words) for p in paths]):
            for p in paths:
                ev, rows = read(files, p, last)
                used[sid] += rows
                for t, i, st in ev:  # запись той же команды ставится чуть позже вызова — одно событие один раз
                    if not any(t - 60 <= x <= t + 600 for x in logged.get((sid, i, st), ())):
                        events[i].append((t, sid, st))
    return events, used


def _at(here, t):
    """Задачи, которые окно вело в минуту t; here — его [(начало, конец, id)]."""
    return [i for a, b, i in here if t and a <= t < b]


def _by_where(sums, rows, last, here):
    """Точная связь по ветке и папке. Окно вело в эту минуту другую задачу, а эту нет — связь не точная."""
    for t, ids, key in rows:
        hit = ids & sums.keys()
        now = _at(here, t) if hit else []
        for i in hit:
            if not now or i in now:
                sums[i].add(*last[key], 1.0, "ветка/папка")


def _subs(files, tasks, sums, words, last, led, here, used):
    """Субагенты: id в поручении — «поручение»; без id — сообщения своего окна (в used)."""
    for sid, paths in files.subs.items():
        for p in paths:
            if not files.has(p, words) and sid not in led:
                continue
            ids, rows = M._prompt_ids(p, tasks), read(files, p, last)[1]
            for i in [i for i in ids if i in sums]:
                for _, _, key in rows:
                    sums[i].add(*last[key], 1 / len(ids), "поручение")
            _by_where(sums, rows, last, here.get(sid, ()))
            if not ids:
                used[sid] += rows


def task_costs(ctx, tasks, tids, limit=None):
    """→ {id: {"sum": Sum, "denied": N, "windows": сколько окон в оценке, "shared": окно вело несколько задач сразу}}.
    Транскрипты читаются один раз на все tids. Сначала точные связи, потом окна: message.id уходит первой."""
    starts = [M.task_times(tasks[i][1], tasks[i][2])[0] or ctx.t - 30 * DAY for i in tids]
    files = Files(ctx.projects, min(starts, default=ctx.t) - DAY, None if limit is None else time.monotonic() + limit)
    words, sums, last = [i.encode() for i in tids], {i: Sum() for i in tids}, {}
    events, used = _events(ctx, files, sums.keys(), words, last)
    spans = {i: intervals(ev + journal_events(tasks, i), _end(tasks, i, ctx.t)) for i, ev in events.items()}
    here, windows = defaultdict(list), defaultdict(set)
    for i, sp in spans.items():
        for s, a, b in sp:
            here[s].append((a, b, i))
            windows[i].add(s)
    led = {s for i in tids for s in windows.get(i, ())}
    for sid, rows in used.items():
        _by_where(sums, rows, last, here.get(sid, ()))
    _subs(files, tasks, sums, words, last, led, here, used)
    shared, known = set(), set(tasks)
    for sid in led:
        for t, ids, key in used.get(sid, ()):
            now = [] if ids & known else _at(here[sid], t)
            now = list(dict.fromkeys(now))
            for i in [i for i in now if i in sums]:
                sums[i].add(*last[key], 1 / len(now), "окно")
                if len(now) > 1:
                    shared.add(i)
    return {i: {"sum": sums[i], "denied": files.denied, "windows": len(windows.get(i, ())), "shared": i in shared}
            for i in tids}


def task_cost(ctx, tasks, tid, limit=None):
    return task_costs(ctx, tasks, [tid], limit)[tid]


# --- вывод -----------------------------------------------------------------------------------------------------------

def num(n):
    if n >= 999_500:
        return f"{n / 1e6:.1f} млн".replace(".", ",")
    return f"{n / 1e3:.0f} тыс." if n >= 1000 else f"{n:.0f}"


def usd(s):
    """$ расхода; у части моделей нет цены — «не меньше», ни у одной — «без цены»."""
    if not s.usd:
        return "без цены"
    return ("не меньше " if s.unpriced() else "≈ ") + f"${s.dollars():.2f}"


def basis(r):
    """На чём основано число — одной фразой; окна нет — «точная связь»."""
    links = r["sum"].links
    exact = [k for k in ("поручение", "ветка/папка") if k in links]
    if "окно" not in links:
        return "связь точная: " + ", ".join(exact)
    est = (f"окон {r['windows']}: сообщения от взятия задачи до следующей смены статуса"
           + (", несколько задач сразу — поровну" if r["shared"] else ""))
    return f"оценка, {est}" + (f"; точно (${sum(links[k] for k in exact):.2f}) — {', '.join(exact)}" if exact else "")


def note():
    return f"эквивалент цен API на {M.usage_mod().PRICE_DATE}, а не списание: работа идёт по подписке"


def denied_line(n):
    return (f"не открылось транскриптов или папок: {n} — число неполное. Окно роли в песочнице чужие транскрипты не "
            "читает; полный подсчёт — из вашего терминала") if n else None


def _table(rows):
    """rows — [(имя, токены, $ строкой)] → строки таблицы."""
    out = [["", *(v for _, v in KINDS), "$"]] + [[n, *(num(tk[k]) for k, _ in KINDS), d] for n, tk, d in rows]
    w = [max(len(r[i]) for r in out) for i in range(len(out[0]))]
    return ["  " + "  ".join(c.ljust(w[i]) if i == 0 else c.rjust(w[i]) for i, c in enumerate(r)).rstrip() for r in out]


def task_text(tid, r):
    s, lines = r["sum"], []
    if not s.models:
        lines = [f"{tid}: связь с транскриптами не найдена — стоимость неизвестна",
                 "нет ни субагента с этим id в поручении, ни ветки или папки с id, ни окна, которое взяло задачу "
                 f"командой pantheon task set {tid} status=doing"]
    else:
        lines = [f"{tid}: {num(s.total())} токенов, {usd(s)}"]
        lines += _table([(n, s.models[n], f"{s.usd[n]:.2f}" if n in s.usd else "без цены")
                         for n in sorted(s.models, key=lambda n: -s.usd.get(n, 0))])
        lines += [basis(r), "$ — " + note()]
    return "\n".join(lines + [x for x in [denied_line(r["denied"])] if x])


def journal_line(r):
    """Строка журнала карточки при закрытии; связи нет или часть транскриптов закрыта — None: неполное число не пишем."""
    s = r["sum"]
    if not s.models or r["denied"]:
        return None
    tk = s.tokens()
    return (f"стоимость: {num(s.total())} токенов (" + ", ".join(f"{v} {num(tk[k])}" for k, v in KINDS)
            + f"), {usd(s)} — эквивалент цен API, не списание; {basis(r)}")


# --- неделя по направлениям --------------------------------------------------------------------------------------

def _folders(dirs):
    out = [(os.path.realpath(os.path.expanduser(f)), d["name"]) for d in dirs if isinstance(d.get("name"), str)
           for k in ("folders", "old_folders") for f in d.get(k) or [] if isinstance(f, str)]
    return sorted(out, key=lambda x: -len(x[0]))


def week_cost(ctx, tasks, dirs, days=7, limit=None):
    """→ ({направление: Sum}, сколько не открылось): весь расход за days дней. Направление сообщения — по id задачи в
    ветке или папке, затем по папке реестра, затем по имени окна (координатор носит имя направления). limit — предел в
    секундах, дольше — TooLate."""
    since = ctx.t - days * DAY
    files = Files(ctx.projects, since, None if limit is None else time.monotonic() + limit)
    out, seen = defaultdict(Sum), {}  # ключ → [направление, message, usage, запись]
    folders, names, cache = _folders(dirs or []), {d.get("name") for d in dirs or []}, {}

    def by_cwd(cwd):
        if cwd not in cache:
            p = os.path.realpath(cwd or "/")
            cache[cwd] = next((n for f, n in folders if p == f or p.startswith(f + os.sep)), None)
        return cache[cwd]

    for sid in {**files.mains, **files.subs}:
        window = next((d["agentName"] for p in files.mains[sid] for d in files.lines(p, b'"agent-name"')
                       if d.get("type") == "agent-name" and d.get("agentName") in names), None)
        for p in files.mains[sid] + files.subs[sid]:
            for d, m, u in files.usage(p):
                t, key = M.epoch(d.get("timestamp")), m.get("id") or d.get("requestId")
                if t is None or not since <= t <= ctx.t:
                    continue
                if key not in seen:
                    task = next((tasks[i][1].get("direction") for i in sorted(_where(d)) if i in tasks), None)
                    seen[key] = [task or by_cwd(d.get("cwd")) or window or OUTSIDE]
                seen[key][1:] = ({"id": m.get("id"), "model": m.get("model")}, u, {"requestId": d.get("requestId")})
    for name, m, u, d in seen.values():
        out[name].add(m, u, d)
    return {k: s for k, s in out.items() if s.models}, files.denied


def week_text(res, days=7):
    by, denied = res
    if not by:
        lines = [f"Расход за {days} дн.: сообщений в транскриптах не найдено"]
    else:
        lines = [f"Расход за {days} дн. по направлениям: {num(sum(s.total() for s in by.values()))} токенов, "
                 f"≈ ${sum(s.dollars() for s in by.values()):.2f}"]
        lines += _table([(n, s.tokens(), usd(s).removeprefix("≈ $"))
                         for n, s in sorted(by.items(), key=lambda x: -x[1].dollars())])
        lines += ["направление — по id задачи в ветке или папке, папке проекта, имени окна; окна вне папок направлений — "
                  f"«{OUTSIDE}»", "$ — " + note()]
        bad = sorted({n for s in by.values() for n in s.unpriced()})
        if bad:
            lines.append(f"без цены (в $ не вошли): {', '.join(bad)}")
    return "\n".join(lines + [x for x in [denied_line(denied)] if x])
