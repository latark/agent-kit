"""Скорость конвейера за неделю (metis-1610): четыре числа только из уже записанного. Новых запросов и служб нет.

Плановый проход целиком — STATE/tick-runs.log (lib/ticklog.py, metis-1629); рядом — прогоны его задач по строкам
`--- время rc=N X с` в STATE/logs/<задача>.log (lib/jobs.py; журналы усечены, старое теряется).
Тесты — строка «итого: … N с» в STATE/outside/runs/<ID>.log (run-tests.py под `pantheon outside test`); прогоны CI и
других проектов длительности на Mac не оставляют.
Флаки — STATE/outside/full.jsonl: файл упал и прошёл на том же дереве; доля — от всех упавших за неделю.
PR — createdAt и mergedAt слитых в кэше STATE/autoclose-prs.json (lib/autoclose.py fetch).

Нет источника или записей — «нет данных», а не 0.
"""
import glob
import json
import os
import re
from datetime import datetime
from statistics import median

NO_DATA = "нет данных"
JOB_RE = re.compile(r"^--- (\d{4}-\d{2}-\d{2} \d{2}:\d{2}) rc=-?\d+ (\d+(?:\.\d+)?) с$", re.M)
TICK_RE = re.compile(r"^\d+ (\d+) (\d+\.\d)$", re.M)
TOTAL_RE = re.compile(r"^итого: .*?; (\d+) с\b", re.M)
TAIL = 200_000  # читаем только хвост журнала


def _epoch(value, fmt=None):
    try:
        return (datetime.strptime(value, fmt) if fmt else datetime.fromisoformat(value)).timestamp()
    except (TypeError, ValueError):
        return None


def _tail(path):
    try:
        with open(path, "rb") as fh:
            fh.seek(max(0, os.fstat(fh.fileno()).st_size - TAIL))
            return fh.read().decode("utf-8", "replace")
    except OSError:
        return ""


def tick_seconds(state, w0, t):
    """Длительности проходов, кончившихся за неделю; кривая строка не в счёт. Журнал — весь: хвоста TAIL мало."""
    try:
        with open(os.path.join(state, "tick-runs.log"), encoding="utf-8", errors="replace") as fh:
            found = TICK_RE.findall(fh.read())
    except OSError:
        return []
    return [float(sec) for end, sec in found if w0 <= int(end) <= t]


def job_seconds(state, w0, t):
    out = []
    for path in glob.glob(os.path.join(glob.escape(state), "logs", "*.log")):
        for when, sec in JOB_RE.findall(_tail(path)):
            at = _epoch(when, "%Y-%m-%d %H:%M")
            if at is not None and w0 <= at <= t:
                out.append(float(sec))
    return out


def test_seconds(state, w0, t):
    """Время прогона — из имени заявки ГГГГММДД-ччммсс-xxxxxx; -retry и прочие хвосты имени не в счёт."""
    out = []
    for path in glob.glob(os.path.join(glob.escape(state), "outside", "runs", "*.log")):
        at = _epoch(os.path.basename(path)[:15], "%Y%m%d-%H%M%S")
        if at is None or not w0 <= at <= t:
            continue
        found = TOTAL_RE.findall(_tail(path))
        if found:
            out.append(float(found[-1]))
    return out


def _full_runs(state):
    """Разобранные прогоны full.jsonl (failed — список)."""
    for line in _tail(os.path.join(state, "outside", "full.jsonl")).splitlines():
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if isinstance(e, dict) and isinstance(e.get("failed"), list) and e.get("tree"):
            yield e


def flaky(state, w0, t):
    """(флаки, упавших) файлов недели. Прошёл — другой прогон того же репозитория, дерева и окружения, где файл гонялся
    (весь набор или он в files) и его нет в упавших и в карантине."""
    runs = [e for e in _full_runs(state) if w0 <= (_epoch(e.get("time")) or 0) <= t]
    same = lambda a, b: all(str(a.get(k)) == str(b.get(k)) for k in ("repo", "tree", "env"))
    failed, bad = set(), set()
    for a in runs:
        for f in a["failed"]:
            label = (str(a.get("repo")), str(f))
            failed.add(label)
            if any(same(a, b) and f not in b["failed"] and f not in (b.get("quarantine") or [])
                   and ("files" not in b or f in (b.get("files") or [])) for b in runs):
                bad.add(label)
    return len(bad), len(failed)


def pr_hours(state, w0, t):
    try:
        with open(os.path.join(state, "autoclose-prs.json"), encoding="utf-8") as fh:
            merged = json.load(fh)["merged"]
        rows = [r for v in merged.values() for r in v]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return []
    out = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        a, b = _epoch(r.get("createdAt")), _epoch(r.get("mergedAt"))
        if a is not None and b is not None and w0 <= b <= t and b >= a:
            out.append((b - a) / 3600)
    return out


def speed(state, w0, t):
    return {"tick": tick_seconds(state, w0, t), "jobs": job_seconds(state, w0, t), "tests": test_seconds(state, w0, t),
            "flaky": flaky(state, w0, t), "pr": pr_hours(state, w0, t)}


def section(s):
    """Строки раздела свода по результату speed()."""
    med = lambda xs, unit: f"медиана {median(xs):.1f} {unit} (замеров {len(xs)})" if xs else NO_DATA
    bad, failed = s["flaky"]
    share = f"{round(100 * bad / failed)}% ({bad} из {failed} упавших)" if failed else NO_DATA
    return ["## Скорость конвейера за неделю (metis-1610)", "",
            f"- Длительность планового прохода целиком: {med(s['tick'], 'с')}"
            + (f", самый долгий {max(s['tick']):.1f} с" if s["tick"] else ""),
            f"- Длительность задач планового прохода: {med(s['jobs'], 'с')}",
            f"- Длительность прогонов тестов (run-tests на Mac): {med(s['tests'], 'с')}",
            f"- Доля флаки-файлов: {share}",
            f"- PR от открытия до слияния: {med(s['pr'], 'ч')}", ""]
