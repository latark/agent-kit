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
  следующей смены статуса — командой любого окна или записью журнала карточки (review и закрытие чаще ставит плановый
  проход) — и его субагенты без id в поручении. Несколько задач в работе сразу — поровну между ними.
  Сообщения с id другой задачи в ветке или папке сюда не идут.
Ни той ни другой связи нет — числа нет: «связь не найдена».

Доллары — эквивалент цен API (usage.PRICE_DATE), а не списание: Claude Code идёт по подписке. Модель без цены — токены
без долларов. Файл или папка, которые не открылись (песочница окна роли), — число неполное, об этом строка; доступ
модуль не расширяет.

Файлы — только изменённые не раньше начала задачи (для недели — за 7 дней), построчно; на пачку задач — одно чтение.
Строку в журнал закрытой задачи пишет плановый проход (taskcli.cost_pass); deadline — его предел времени: TooLate.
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
KINDS = (("input", "вход"), ("write", "запись кэша"), ("read", "чтение кэша"), ("output", "выход"))
OUTSIDE = "вне направлений"
WHERE_ID_RE = re.compile(r"(?<![a-z0-9])[a-z][a-z0-9]{1,11}-\d{3,}(?!\d)")  # id в ветке и папке: worktree-metis-0294-x
SET_RE = re.compile(r"\s*set\s+([a-z][a-z0-9]{1,11}-\d{3,})\s[^\n]*?\bstatus=[\"']?([a-z]+)")
CLAIM_RE = re.compile(r"\s*claim\s+([a-z][a-z0-9]{1,11}-\d{3,})\b")

STATUS_RE = re.compile(r"(?:→|\bстатус\w*[\s:=—]+|\bstatus[\s:=]+)\s*(inbox|todo|doing|waiting|review|done|dropped)\b")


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

    def lines(self, path, *words, some=(b"",)):
        """Записи JSON строк, где есть все words и хоть одно из some (bytes)."""
        try:
            with open(path, "rb") as fh:
                for n, raw in enumerate(fh):
                    if n % 200 == 0:
                        self.tick()
                    if all(w in raw for w in words) and any(w in raw for w in some):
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

def read(files, path):
    """Один проход по транскрипту → (смены статуса командами Bash [(время, id, статус)], сообщения модели
    [(время, id задач в ветке и папке, message, usage, запись)] — только числа и имена, без текста).
    Команда с ошибкой не считается."""
    found, failed, used, seen = [], set(), [], set()
    for d in files.lines(path, some=(b'"usage"', b"pantheon task ", b'"is_error":true')):
        t, (m, u) = M.epoch(d.get("timestamp")), _usage(d)
        key = (m.get("id") or d.get("requestId")) if m else None
        if m and key not in seen:
            seen.add(key)
            used.append((t, _where(d), {"id": m.get("id"), "model": m.get("model")}, u, {"requestId": d.get("requestId")}))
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
    """Смены статуса из журнала карточки, кроме «doing» (окна в записи нет): [(время, None, статус)]. Время в журнале —
    с точностью до минуты, берём её конец: взятие в ту же минуту не должно остаться открытым."""
    out = []
    for t, text in M.journal(tasks[tid][2]) if tid in tasks else []:
        st = "done" if "закрыта по слиянию" in text else (STATUS_RE.findall(text) or ["doing"])[-1]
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


def task_costs(ctx, tasks, tids, limit=None):
    """→ {id: {"sum": Sum, "denied": N, "windows": сколько окон в оценке, "shared": окно вело несколько задач сразу}}.
    Транскрипты читаются один раз на все tids. Сначала точные связи, потом окна: message.id уходит первой."""
    starts = [M.task_times(tasks[i][1], tasks[i][2])[0] or ctx.t - 30 * DAY for i in tids]
    files = Files(ctx.projects, min(starts, default=ctx.t) - DAY, None if limit is None else time.monotonic() + limit)
    words, sums = [i.encode() for i in tids], {i: Sum() for i in tids}
    events, used = defaultdict(list), defaultdict(list)  # id → [(время, сессия, статус)]; сессия → сообщения окна

    def by_where(rows):
        for _, ids, m, u, d in rows:
            for i in ids & sums.keys():
                sums[i].add(m, u, d, 1.0, "ветка/папка")

    for sid, paths in files.mains.items():
        if any([files.has(p, words) for p in paths]):
            for p in paths:
                ev, rows = read(files, p)
                used[sid] += rows
                for t, i, st in ev:
                    events[i].append((t, sid, st))
            by_where(used[sid])
    spans = {i: intervals(ev + journal_events(tasks, i), _end(tasks, i, ctx.t)) for i, ev in list(events.items())}
    led = {s for i in tids for s, _, _ in spans.get(i, ())}
    for sid, paths in files.subs.items():
        for p in paths:
            if not files.has(p, words) and sid not in led:
                continue
            ids, rows = M._prompt_ids(p, tasks), read(files, p)[1]
            for i in [i for i in ids if i in sums]:
                for _, _, m, u, d in rows:
                    sums[i].add(m, u, d, 1 / len(ids), "поручение")
            by_where(rows)
            if not ids:
                used[sid] += rows
    shared, known = set(), set(tasks)
    for sid in led:
        here = {i: [(a, b) for s, a, b in sp if s == sid] for i, sp in spans.items()}
        for t, ids, m, u, d in used[sid]:
            now = [i for i, sp in here.items() if any(a <= t < b for a, b in sp)] if t and not ids & known else []
            for i in [i for i in now if i in sums]:
                sums[i].add(m, u, d, 1 / len(now), "окно")
                if len(now) > 1:
                    shared.add(i)
    return {i: {"sum": sums[i], "denied": files.denied, "windows": len({s for s, _, _ in spans.get(i, ())}),
                "shared": i in shared} for i in tids}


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
