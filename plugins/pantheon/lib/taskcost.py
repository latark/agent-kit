"""Стоимость задачи в токенах: `pantheon task cost ID` и `pantheon task cost --week` (идея владельца, 12.2026).

Надстройка над учётом задач (lib/metrics.py, metis-0294): цены и разбор usage — scripts/usage.py, поручение субагента и
времена задачи — metrics.py. Здесь — то, чего в учёте нет: расход самого окна, которое вело задачу.

Источник — транскрипты ~/.claude/projects/**/*.jsonl, вместе с субагентами: поля usage, модель, время, ветка, папка, id
задач из поручения и команды `pantheon task set|claim` (id и статус). Текст переписки не выводится и не сохраняется.
Одно сообщение пишется в транскрипт несколькими строками, а при продолжении сессии копируется в новый файл — по
message.id оно считается один раз.

Связь задачи с расходом:
- точно — субагент, в поручении которого назван id (названо несколько — поровну), и записи с id в ветке или папке;
- оценка — окно, которое взяло задачу (`pantheon task set ID status=doing`, `task claim ID`): его сообщения от взятия до
  следующей смены статуса и его субагенты без id в поручении. Несколько задач в работе сразу — поровну между ними.
  Сообщения с id другой задачи в ветке или папке сюда не идут.
Ни той ни другой связи нет — числа нет: «связь не найдена».

Доллары — эквивалент цен API (usage.PRICE_DATE), а не списание: Claude Code идёт по подписке. Модель без цены — токены
без долларов. Файл или папка, которые не открылись (песочница окна роли), — число неполное, об этом строка; доступ
модуль не расширяет.

Файлы — только изменённые не раньше начала задачи (для недели — за 7 дней), построчно. deadline — предел времени при
закрытии задачи (CLOSE_LIMIT): не успел — TooLate, строки в журнале нет, задача закрыта.
M (metrics.py) ставит загрузчик taskcli.cost_mod.
"""
import json
import mmap
import os
import re
import time
from collections import Counter, defaultdict

M = None
DAY = 86400
CLOSE_LIMIT = 5.0  # секунд на подсчёт при `task set … status=done`
KINDS = (("input", "вход"), ("write", "запись кэша"), ("read", "чтение кэша"), ("output", "выход"))
OUTSIDE = "вне направлений"
WHERE_ID_RE = re.compile(r"(?<![a-z0-9])[a-z][a-z0-9]{1,11}-\d{3,}(?!\d)")  # id в ветке и папке: worktree-metis-0294-x
SET_RE = re.compile(r"\s*set\s+([a-z][a-z0-9]{1,11}-\d{3,})\s[^\n]*?\bstatus=[\"']?([a-z]+)")
CLAIM_RE = re.compile(r"\s*claim\s+([a-z][a-z0-9]{1,11}-\d{3,})\b")


class TooLate(Exception):
    """Подсчёт не уложился в предел времени."""


class Files:
    """Транскрипты, изменённые не раньше since: mains {id сессии: [файлы]}, subs {id сессии: [файлы]}, denied — сколько
    файлов и папок не открылось."""

    def __init__(self, projects, since, deadline=None):
        self.deadline, self.denied = deadline, 0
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
            self.denied += 1

    def tick(self):
        if self.deadline is not None and time.monotonic() > self.deadline:
            raise TooLate

    def has(self, path, word):
        """Есть ли word (bytes) в файле; файл не открылся — нет, и он в denied."""
        self.tick()
        try:
            with open(path, "rb") as fh, mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ) as mm:
                return mm.find(word) >= 0
        except ValueError:  # пустой файл
            return False
        except OSError as e:
            self._error(e)
            return False

    def lines(self, path, *words):
        """Записи JSON строк, где есть все words (bytes)."""
        try:
            with open(path, "rb") as fh:
                for n, raw in enumerate(fh):
                    if n % 200 == 0:
                        self.tick()
                    if all(w in raw for w in words):
                        try:
                            d = json.loads(raw)
                        except ValueError:
                            continue
                        if isinstance(d, dict):
                            yield d
        except OSError as e:
            self._error(e)

    def usage(self, path):
        """Сообщения модели файла: (запись, message, usage)."""
        for d in self.lines(path, b'"assistant"', b'"usage"'):
            m = d.get("message")
            u = m.get("usage") if isinstance(m, dict) else None
            if d.get("type") == "assistant" and isinstance(u, dict):
                yield d, m, u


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


# --- окно, которое вело задачу -------------------------------------------------------------------------------------

def status_events(files, path):
    """Смены статуса, которые окно сделало командами Bash: [(время, id, статус)]. Команда с ошибкой не считается."""
    found, failed = [], set()
    for d in files.lines(path, b"pantheon task ", b'"tool_use"'):
        t = M.epoch(d.get("timestamp"))
        content = (d.get("message") or {}).get("content")
        for x in content if t and isinstance(content, list) else []:
            cmd = (x.get("input") or {}).get("command") if isinstance(x, dict) and x.get("name") == "Bash" else None
            for part in cmd.split("pantheon task ")[1:] if isinstance(cmd, str) else []:
                s, c = SET_RE.match(part), CLAIM_RE.match(part)
                if s or c:
                    found.append((x.get("id"), t, (s or c).group(1), s.group(2) if s else "doing"))
    if found:
        for d in files.lines(path, b'"is_error":true'):
            content = (d.get("message") or {}).get("content")
            failed |= {x.get("tool_use_id") for x in content if isinstance(x, dict) and x.get("is_error") is True} \
                if isinstance(content, list) else set()
    return [(t, tid, st) for i, t, tid, st in found if i not in failed]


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


def task_cost(ctx, tasks, tid, limit=None):
    """→ {"sum": Sum, "denied": N, "windows": сколько окон в оценке, "shared": окно вело несколько задач сразу}."""
    head, body = tasks[tid][1], tasks[tid][2]
    start = M.task_times(head, body)[0]
    files = Files(ctx.projects, (start or ctx.t - 30 * DAY) - DAY,
                  None if limit is None else time.monotonic() + limit)
    word, total, rest = tid.encode(), Sum(), defaultdict(list)
    for sid, paths in files.subs.items():
        for p in paths:
            ids = M._prompt_ids(p, tasks) if files.has(p, word) else []
            if tid in ids:
                for d, m, u in files.usage(p):
                    total.add(m, u, d, 1 / len(ids), "поручение")
            else:
                rest[sid].append(p)
    mains = [(sid, p) for sid, paths in files.mains.items() for p in paths if files.has(p, word)]
    events = {}
    for sid, p in mains:
        events.setdefault(sid, []).extend(status_events(files, p))
    spans = intervals([(t, sid, st) for sid, ev in events.items() for t, i, st in ev if i == tid],
                      _end(tasks, tid, ctx.t))
    for p in [p for _, p in mains] + [p for ps in rest.values() for p in ps if files.has(p, word)]:
        for d, m, u in files.usage(p):
            if tid in _where(d):
                total.add(m, u, d, 1.0, "ветка/папка")
    shared = False
    for sid in dict.fromkeys(s for s, _, _ in spans):
        mine = [(a, b) for s, a, b in spans if s == sid]
        others = [(a, b) for i in {i for _, i, _ in events[sid]} - {tid}
                  for _, a, b in intervals([(t, sid, st) for t, j, st in events[sid] if j == i], _end(tasks, i, ctx.t))]
        paths = files.mains[sid] + [p for p in rest[sid] if not M._prompt_ids(p, tasks)]
        for p in paths:
            for d, m, u in files.usage(p):
                t = M.epoch(d.get("timestamp"))
                if t is None or not any(a <= t < b for a, b in mine) or _where(d) & set(tasks):
                    continue
                n = 1 + sum(a <= t < b for a, b in others)
                shared = shared or n > 1
                total.add(m, u, d, 1 / n, "окно")
    return {"sum": total, "denied": files.denied, "windows": len({s for s, _, _ in spans}), "shared": shared}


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


def week_cost(ctx, tasks, dirs, days=7):
    """→ ({направление: Sum}, сколько не открылось): весь расход за days дней. Направление сообщения — по id задачи в
    ветке или папке, затем по папке реестра, затем по имени окна (координатор носит имя направления)."""
    since = ctx.t - days * DAY
    files, out, seen = Files(ctx.projects, since), defaultdict(Sum), set()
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
                if t is None or not since <= t <= ctx.t or key in seen:
                    continue
                seen.add(key)
                task = next((tasks[i][1].get("direction") for i in sorted(_where(d)) if i in tasks), None)
                out[task or by_cwd(d.get("cwd")) or window or OUTSIDE].add(m, u, d)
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
