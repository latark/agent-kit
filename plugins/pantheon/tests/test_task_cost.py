#!/usr/bin/env python3
"""Стоимость задачи (lib/taskcost.py) и цель «было → стало» (goal_metric).

Запуск: python3 -I plugins/pantheon/tests/test_task_cost.py  (код выхода 0 — все прошли)
Всё — во временной папке: поддельные транскрипты в HOME/.claude/projects, задачи — в своём PANTHEON_HOME.
"""
import atexit
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta
from types import SimpleNamespace

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN = os.path.dirname(HERE)
sys.path.insert(0, HERE)
from _py311 import PY311  # noqa: E402

RUN_PY = os.path.join(PLUGIN, "lib", "run.py")
SECRET = "текст-переписки-не-выводить"
results = []


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


C = load("taskcost_under_test", os.path.join(PLUGIN, "lib", "taskcost.py"))
C.M = load("metrics_for_cost", os.path.join(PLUGIN, "lib", "metrics.py"))
U = C.M.usage_mod()


def check(name, ok, got=None):
    results.append(bool(ok))
    print(("ok  " if ok else "FAIL") + " " + name + ("" if ok or got is None else f" — получено {got!r}"))


ROOT = os.path.realpath(tempfile.mkdtemp(prefix="task-cost-"))
atexit.register(shutil.rmtree, ROOT, True)
HOME, PAN, STATE = (os.path.join(ROOT, x) for x in ("home", "pantheon", "state"))
PROJ = os.path.join(HOME, ".claude", "projects", "-w")
TASKS = os.path.join(PAN, "directions", "demo", "tasks")
for d in (PROJ, TASKS, STATE):
    os.makedirs(d)
with open(os.path.join(PAN, "directions.toml"), "w", encoding="utf-8") as fh:
    fh.write(f'[[direction]]\nname = "demo"\nproject = "Demo"\nfolders = ["{ROOT}/repo"]\n'
             f'[[direction]]\nname = "other"\nproject = "Other"\nfolders = ["{ROOT}/other"]\n')
NOW = datetime.now().replace(microsecond=0)
DAY0 = NOW - timedelta(hours=10)
SEQ = [0]


def ts(minute):
    return datetime.fromtimestamp((DAY0 + timedelta(minutes=minute)).timestamp()).astimezone().isoformat()


def msg(minute, out, model="claude-opus-5-6", branch="main", cwd="/w", mid=None, usage=None):
    """Запись assistant; opus-5-6 — 20 $ за 1M выхода: 100000 = 2 $."""
    SEQ[0] += 1
    return {"type": "assistant", "timestamp": ts(minute), "gitBranch": branch, "cwd": cwd, "requestId": f"r{SEQ[0]}",
            "message": {"id": mid or f"m{SEQ[0]}", "model": model, "content": [{"type": "text", "text": SECRET}],
                        "usage": usage or {"input_tokens": 0, "output_tokens": out}}}


def cmd(minute, command, failed=False):
    SEQ[0] += 1
    i = f"tool{SEQ[0]}"
    rows = [{"type": "assistant", "timestamp": ts(minute), "message": {"content": [
        {"type": "tool_use", "id": i, "name": "Bash", "input": {"command": command}}]}}]
    if failed:
        rows.append({"type": "user", "timestamp": ts(minute), "message": {"content": [
            {"type": "tool_result", "tool_use_id": i, "is_error": True, "content": "x"}]}})
    return rows


def put(rel, rows):
    p = os.path.join(PROJ, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n")
    return p


def prompt(text):
    return {"type": "user", "message": {"content": text}}


def task(tid, status="done", extra="", at=600):
    end = DAY0 + timedelta(minutes=at)
    closed = f"closed: {end:%Y-%m-%d}\n" if status == "done" else ""
    p = os.path.join(TASKS, tid + ".md")
    with open(p, "w", encoding="utf-8") as fh:
        fh.write(f"---\ntype: task\nid: {tid}\ntitle: Задача {tid}\nstatus: {status}\nproject: Demo\ndirection: demo\n"
                 f"owner: demo\ncreated: {DAY0:%Y-%m-%d}\nupdated: {end:%Y-%m-%dT%H:%M:%S}\nschema_version: 1\n"
                 f"next: дальше\n{closed}{extra}---\n\n# Задача\n\nТекст.\n\n## Журнал\n\n"
                 f"- {DAY0:%Y-%m-%d %H:%M} — агент: создана\n")
    return p


def pan(*a, **env):
    e = {"PATH": os.environ["PATH"], "HOME": HOME, "PANTHEON_HOME": PAN, "PANTHEON_STATE": STATE, "PANTHEON_TEST": "1",
         "PANTHEON_NO_NOTIFY": "1", "PANTHEON_BOARD": "0", "TMPDIR": ROOT, "LANG": "en_US.UTF-8", **env}
    return subprocess.run([PY311, "-I", RUN_PY, *a], env=e, capture_output=True, text=True, timeout=120)


# --- цены ---------------------------------------------------------------------------------------------------------
check("модель — точным именем: opus-5-6 не opus-5", U.family("claude-opus-5-6") == "opus-5-6" and U.PRICE["opus-5-6"][4] == 20)
check("дата выпуска и [1m] в имени", U.family("claude-haiku-4-5-20251001") == "haiku-4-5"
      and U.family("claude-opus-5-6[1m]") == "opus-5-6")
check("новая модель не берёт цену соседней", U.family("claude-opus-5-7") is None and U.family("claude-opus-5-55") is None
      and U.family(None) is None)
check("неделимое: служебная строка цены haiku-long — не модель", U.family("haiku-5-5-long") is None)
check("числа: млн с запятой, тысячи, единицы", [C.num(x) for x in (28_845_721, 999_700, 12_300, 7)]
      == ["28,8 млн", "1,0 млн", "12 тыс.", "7"], [C.num(x) for x in (28_845_721, 999_700, 12_300, 7)])

# --- интервалы ----------------------------------------------------------------------------------------------------
check("интервал: doing → следующая смена статуса, любым окном",
      C.intervals([(10, "a", "doing"), (20, "a", "doing"), (30, "b", "review")], 100) == [("a", 10, 30)])
check("открытый интервал — до закрытия, после закрытия — ничего",
      C.intervals([(10, "a", "doing")], 50) == [("a", 10, 50)] and C.intervals([(60, "a", "doing")], 50) == [])
check("задачу взяло другое окно — первое кончилось",
      C.intervals([(10, "a", "doing"), (20, "b", "doing")], 40) == [("a", 10, 20), ("b", 20, 40)])

# --- транскрипты --------------------------------------------------------------------------------------------------
for t in ("demo-0001", "demo-0002", "demo-0003", "demo-0004", "demo-0005"):
    task(t)
once = msg(20, 100000)                                    # 2 $, одна задача в работе
put("s1.jsonl", [
    {"type": "agent-name", "agentName": "demo", "sessionId": "s1"},
    msg(5, 5000000),                                      # до взятия — не в счёт
    *cmd(6, "pantheon task set demo-0001 status=doing", failed=True), msg(7, 5000000),  # команда не прошла
    *cmd(10, 'cd /w && pantheon task set demo-0001 status=doing next="x" && echo ok'),
    once, dict(once), dict(once),                         # одно сообщение тремя строками
    *cmd(30, "pantheon task claim demo-0002 --by demo"),
    msg(40, 100000),                                      # две задачи сразу: по 1 $
    msg(41, 5000000, branch="worktree-demo-0003-x"),      # ветка другой задачи
    *cmd(50, "pantheon task set demo-0001 status=review --note 'готово'"),
    msg(60, 100000),                                      # только demo-0002
    *cmd(70, "pantheon task set demo-0002 status=done"),
    msg(80, 5000000)])
put("s1b.jsonl", [dict(once)])                            # копия сообщения в продолженной сессии
put("s1/subagents/agent-1.jsonl", [prompt(f"Сделай demo-0001. {SECRET}"), msg(300, 50000)])           # точно: 1 $
put("s1/subagents/agent-2.jsonl", [prompt("Разведка без номера"), msg(25, 50000)])                     # окно: 1 $
put("s1/subagents/agent-3.jsonl", [prompt("Сделай demo-0003"), msg(25, 5000000)])                      # чужая
put("s1/subagents/agent-4.jsonl", [prompt("Проверь demo-0001 и demo-0002"), msg(300, 100000)])         # поровну: 1 $
put("s2.jsonl", [msg(100, 0, model="claude-nova-9", branch="demo-0004-fix",
                     usage={"input_tokens": 1000, "output_tokens": 2000, "cache_read_input_tokens": 3000,
                            "cache_creation_input_tokens": 4000})])
T = load("tasks_for_cost", os.path.join(PLUGIN, "lib", "tasks.py"))
tasks = T.load_tasks(PAN, T.WORK_TYPES)
ctx = C.M.Ctx(PAN, STATE, HOME, NOW.timestamp())
r = C.task_cost(ctx, tasks, "demo-0001")
check("demo-0001: 2 (окно) + 1 (пополам) + 1 (субагент окна) + 1 (поручение) + 1 (поручение на двоих) = 6 $",
      abs(r["sum"].dollars() - 6) < 1e-6, (r["sum"].usd, r["sum"].links))
check("одно message.id — один раз", r["sum"].total() == 300000, r["sum"].total())
check("из них точно — 2 $, окно — 4 $", abs(r["sum"].links["поручение"] - 2) < 1e-6
      and abs(r["sum"].links["окно"] - 4) < 1e-6, r["sum"].links)
txt = C.task_text("demo-0001", r)
check("вывод: «оценка», основание, эквивалент, а не списание", "оценка, окон 1" in txt and "поровну" in txt
      and "а не списание" in txt and "≈ $6.00" in txt, txt)
r4 = C.task_cost(ctx, tasks, "demo-0004")
check("неизвестная модель — токены без цены", r4["sum"].total() == 10000 and not r4["sum"].usd
      and "без цены" in C.task_text("demo-0004", r4) and "связь точная: ветка/папка" in C.task_text("demo-0004", r4),
      C.task_text("demo-0004", r4))
r5 = C.task_cost(ctx, tasks, "demo-0005")
check("связи нет — числа нет", "стоимость неизвестна" in C.task_text("demo-0005", r5)
      and "$" not in C.task_text("demo-0005", r5) and C.journal_line(r5) is None, C.task_text("demo-0005", r5))
try:
    C.task_cost(ctx, tasks, "demo-0001", limit=-1)
    late = False
except C.TooLate:
    late = True
check("предел времени: TooLate, а не неполное число", late)

# --- статус сменил плановый проход: команды в транскрипте нет, есть запись журнала карточки -------------------------
def jr(minute, text):
    return f"- {DAY0 + timedelta(minutes=minute):%Y-%m-%d %H:%M} — {text}\n"


def note(p, *lines):
    with open(p, "a", encoding="utf-8") as fh:
        fh.writelines(lines)


note(task("demo-0011"), jr(20, "плановый проход: PR #1 (o/r) открыт → review"),
     jr(500, "плановый проход: закрыта по слиянию PR #1 (o/r) → abc, closed"))
note(task("demo-0012"), jr(40, "плановый проход: статус: doing → waiting"))
note(task("demo-0013"), jr(12, "плановый проход: worktree на ветке → doing"))
put("s11.jsonl", [*cmd(10, "pantheon task set demo-0011 status=doing"), msg(15, 100000),       # 2 $
                  msg(25, 5000000),                                                              # после review — не в счёт
                  *cmd(30, "pantheon task set demo-0012 status=doing"), msg(35, 100000),       # только 0012: 2 $
                  *cmd(45, "pantheon task set demo-0013 status=doing"), msg(50, 100000)])      # 0012 уже ждёт: 0013 — 2 $
tasks = T.load_tasks(PAN, T.WORK_TYPES)
seen = []
real, C.read = C.read, lambda f, p, last: seen.append(p) or real(f, p, last)
res = C.task_costs(ctx, tasks, ["demo-0011", "demo-0012", "demo-0013"])
C.read = real
check("«→ review» планового прохода закрывает интервал", abs(res["demo-0011"]["sum"].dollars() - 2) < 1e-6,
      res["demo-0011"]["sum"].usd)
check("то же у соседней задачи: сообщения не делятся с ушедшей в review и в ожидание",
      abs(res["demo-0012"]["sum"].dollars() - 2) < 1e-6 and abs(res["demo-0013"]["sum"].dollars() - 2) < 1e-6
      and not res["demo-0013"]["shared"], [res[i]["sum"].usd for i in ("demo-0012", "demo-0013")])
check("пачка задач: каждый транскрипт читается один раз", seen and len(seen) == len(set(seen)), seen)
check("«→ doing» в журнале интервал не закрывает", C.journal_events(tasks, "demo-0013") == [])

# --- расход сообщения — по последней записи message.id (metis-0325) ---------------------------------------------------
task("demo-0014")
put("s14.jsonl", [msg(20, 1000, branch="demo-0014", mid="grow"), msg(20, 100000, branch="demo-0014", mid="grow")])
put("s14b.jsonl", [msg(20, 200000, branch="demo-0014", mid="grow")])  # копия в продолженной сессии — самая полная
os.utime(os.path.join(PROJ, "s14.jsonl"), (time.time() - 60,) * 2)
tasks = T.load_tasks(PAN, T.WORK_TYPES)
r = C.task_cost(ctx, tasks, "demo-0014")
check("message.id: расход по последней записи, один раз", r["sum"].total() == 200000, r["sum"].total())
WEEK = os.path.join(ROOT, "week-home")
grow = os.path.join(WEEK, ".claude", "projects", "-w", "s.jsonl")
os.makedirs(os.path.dirname(grow))
note(grow, *(json.dumps(msg(20, n, mid="grow"), separators=(",", ":")) + "\n" for n in (1000, 100000)))
week_sum = sum(x.total() for x in C.week_cost(C.M.Ctx(PAN, STATE, WEEK, NOW.timestamp()), tasks, [])[0].values())
check("неделя: тоже по последней записи", week_sum == 100000, week_sum)

# --- чужой статус в тексте журнала интервал не закрывает (metis-1529) -------------------------------------------------
note(task("demo-0015"), jr(12, "агент: inbox 1248 → done"), jr(13, "владелец: статус: done"),
     jr(40, "плановый проход: PR #2 (o/r) открыт → review"))
tasks = T.load_tasks(PAN, T.WORK_TYPES)
check("журнал: берутся только смены статуса планового прохода",
      [s for _, _, s in C.journal_events(tasks, "demo-0015")] == ["review"], C.journal_events(tasks, "demo-0015"))

# --- запись «сессия → задача» (metis-0325, metis-1529) ----------------------------------------------------------------
LOG = os.path.join(STATE, C.SESSIONS)


def logged(minute, sid, tid, status, path=LOG):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    note(path, json.dumps({"t": (DAY0 + timedelta(minutes=minute)).timestamp(), "session": sid, "task": tid,
                           "status": status}) + "\n")


for i in ("demo-0021", "demo-0022", "demo-0023", "demo-0024"):
    task(i)
put("s20.jsonl", [*cmd(10, 'for i in $LIST; do pantheon task set "$i" \\\n status=doing; done'),  # id в тексте нет
                  msg(15, 100000), msg(35, 5000000)])
logged(10, "s20", "demo-0021", "doing")
logged(30, "s20", "demo-0021", "review")  # как из субагента: в транскрипте окна команды нет
put("s22.jsonl", [*cmd(10, "pantheon task set demo-0022 status=doing"), msg(11, 100000), msg(15, 100000)])
logged(12, "s22", "demo-0022", "doing")   # запись той же команды: событие одно, интервал — с записи, а не с вызова
logged(20, "s22", "demo-0022", "review")
note(LOG, "не json\n", '{"t": 1, "session": "../x", "task": "demo-0021", "status": "doing"}\n')
WINLOG = os.path.join(HOME, *C.CACHES, "demo", C.SESSIONS)  # окно роли: STATE ему закрыт
logged(10, "s23", "demo-0023", "doing", WINLOG)
logged(20, "s23", "demo-0023", "done", WINLOG)
put("s23.jsonl", [msg(15, 100000), msg(25, 5000000)])
tasks = T.load_tasks(PAN, T.WORK_TYPES)
res = C.task_costs(ctx, tasks, ["demo-0021", "demo-0022", "demo-0023"])
check("запись сессии: цикл, перенос строки, смена из субагента — интервал из записи",
      abs(res["demo-0021"]["sum"].dollars() - 2) < 1e-6, res["demo-0021"]["sum"].usd)
check("команда с записью второй раз не считается", abs(res["demo-0022"]["sum"].dollars() - 2) < 1e-6,
      res["demo-0022"]["sum"].usd)
check("запись из кэша окна роли читается", abs(res["demo-0023"]["sum"].dollars() - 2) < 1e-6,
      res["demo-0023"]["sum"].usd)

# --- ссылка вместо записи и чужой id сессии (metis-1545) -------------------------------------------------------------
def alone(name):
    """Свои STATE и HOME без записей → (state, home, путь записи)."""
    state, home = os.path.join(ROOT, name, "state"), os.path.join(ROOT, name, "home")
    os.makedirs(state)
    os.makedirs(os.path.join(home, *C.CACHES))
    return state, home, os.path.join(state, C.SESSIONS)


state, home, path = alone("bad-sid")
for sid in ("", "../x", "a b", "s\n", "x" * 65):
    C.log_session(state, home, "demo-0001", "doing", env={"CLAUDE_CODE_SESSION_ID": sid})
check("неверный CLAUDE_CODE_SESSION_ID — записи нет", not os.path.exists(path))
state, home, path = alone("link-write")
victim = os.path.join(ROOT, "victim")
open(victim, "w").close()
os.symlink(victim, path)
C.log_session(state, home, "demo-0001", "doing", env={"CLAUDE_CODE_SESSION_ID": "s1"})
check("запись по символической ссылке не идёт", os.path.getsize(victim) == 0, os.path.getsize(victim))
state, home, path = alone("link-read")
logged(10, "s1", "demo-0001", "doing", victim)
os.symlink(victim, path)
open(os.path.join(home, *C.CACHES, "notdir"), "w").close()  # вместо папки окна — файл
errors = []
got = C.session_log(state, home, errors.append)
check("чтение по символической ссылке не идёт; ссылка и не-папка — не сбой", got == [] and errors == [], (got, errors))

# --- большая запись (metis-1545) --------------------------------------------------------------------------------------
state, home, path = alone("big")
with open(path, "w", encoding="utf-8") as fh:
    fh.write(("x" * 1023 + "\n") * 9000)  # 9 МБ
logged(10, "s-new", "demo-0001", "doing", path)
got = C.session_log(state, home, errors.append)
check("запись за 8 МБ не теряется", [(s, i) for _, s, i, _ in got] == [("s-new", "demo-0001")], got)

# --- перенос владельца на доске (metis-1545) --------------------------------------------------------------------------
note(task("demo-0016"), jr(30, "владелец: перенёс «В работе» → «Готово»"))
note(task("demo-0017"), jr(30, "владелец: перенёс «Очередь» → «В работе»"),
     jr(31, "агент: владелец: перенёс «В работе» → «Готово»"))
tasks = T.load_tasks(PAN, T.WORK_TYPES)
check("перенос владельца — смена статуса", [s for _, _, s in C.journal_events(tasks, "demo-0016")] == ["done"],
      C.journal_events(tasks, "demo-0016"))
check("«→ В работе» и пересказ в заметке агента — не смена", C.journal_events(tasks, "demo-0017") == [])
check("колонки доски — те же, что в tasks.py", all(C.OWNER_COLUMNS.get(k) == v[0] for k, v in T.OWNER_TARGETS.items())
      and C.OWNER_COLUMNS.get(T.OLD_HUMAN_WAIT) == "waiting")
put("s16.jsonl", [*cmd(10, "pantheon task set demo-0016 status=doing"), msg(15, 100000), msg(45, 5000000)])
tasks = T.load_tasks(PAN, T.WORK_TYPES)
r = C.task_cost(ctx, tasks, "demo-0016")
check("смена статуса владельцем закрывает интервал", abs(r["sum"].dollars() - 2) < 1e-6, r["sum"].usd)

# --- worktree чужой задачи (metis-1529) -------------------------------------------------------------------------------
task("demo-0025")
task("demo-0026")
put("s25.jsonl", [*cmd(10, "pantheon task set demo-0025 status=doing"),
                  msg(15, 100000, branch="worktree-demo-0026-x"),       # окно вело 0025 — не точная связь 0026
                  *cmd(20, "pantheon task set demo-0025 status=review"),
                  msg(25, 100000, branch="worktree-demo-0026-x")])      # окно уже ничего не вело — точная
tasks = T.load_tasks(PAN, T.WORK_TYPES)
r = C.task_cost(ctx, tasks, "demo-0026")
check("worktree чужой задачи: пока окно вело другую — связь не точная", abs(r["sum"].dollars() - 2) < 1e-6,
      r["sum"].usd)

# --- cost_pass: вторая попытка, не бесконечные (metis-1529) -----------------------------------------------------------
K = load("taskcli_under_test", os.path.join(PLUGIN, "lib", "taskcli.py"))
TRIED = os.path.join(ROOT, "cost-tried.json")


def read_json(p, d):
    try:
        with open(p, encoding="utf-8") as fh:
            return json.load(fh)
    except OSError:
        return d


def write_json(p, v):
    with open(p, "w", encoding="utf-8") as fh:
        json.dump(v, fh)


K.P = SimpleNamespace(PANTHEON=PAN, metrics_ctx=lambda: ctx, path=lambda n: os.path.join(ROOT, n), read_json=read_json,
                      write_json=write_json)
calls = []


def broken(error):
    def f(*a):
        calls.append(sorted(a[2]))
        raise error
    return f


for name, error in (("TooLate", C.TooLate()), ("сбой расчёта", RuntimeError("x"))):
    calls.clear()
    if os.path.exists(TRIED):
        os.remove(TRIED)
    K._COST = SimpleNamespace(TooLate=C.TooLate, task_costs=broken(error), journal_line=C.journal_line)
    for _ in range(4):
        try:
            K.cost_pass(T)
        except RuntimeError:
            pass
    check(f"cost_pass, {name}: ровно две попытки на закрытие", len(calls) == 2 and "demo-0001" in calls[1], len(calls))
os.remove(TRIED)
calls.clear()
K._COST = SimpleNamespace(TooLate=C.TooLate, task_costs=lambda *a: calls.append(1) or {}, journal_line=C.journal_line)
K.cost_pass(T)
K.cost_pass(T)
check("cost_pass: после удачного расчёта повтора нет", len(calls) == 1, len(calls))

# --- закрытый транскрипт (песочница роли) ----------------------------------------------------------------------------
shut = put("shut.jsonl", [msg(20, 1)])
os.chmod(shut, 0)
r = C.task_cost(ctx, tasks, "demo-0001")
check("транскрипт не открылся — «число неполное», в журнал не пишется", r["denied"] == 1
      and "число неполное" in C.task_text("demo-0001", r) and C.journal_line(r) is None, r["denied"])
os.chmod(shut, 0o600)
os.remove(shut)

# --- неделя -------------------------------------------------------------------------------------------------------
put("s3.jsonl", [msg(10, 100000, cwd=ROOT + "/other/x"), msg(11, 100000, cwd="/nowhere")])
put("s4.jsonl", [dict(msg(10, 5000000), timestamp=(NOW - timedelta(days=9)).astimezone().isoformat())])
by, denied = C.week_cost(ctx, tasks, T.load_directions(PAN))
check("неделя: папка → направление, вне папок — отдельно, старое не в счёт", abs(by["other"].dollars() - 2) < 1e-6
      and by[C.OUTSIDE].total() >= 100_000 and denied == 0, {k: v.dollars() for k, v in by.items()})
check("неделя: окно координатора — по его имени, ветка с id — по задаче", by["demo"].total() > 25_000_000
      and "claude-nova-9" in by["demo"].models, by["demo"].models)

# --- команды ------------------------------------------------------------------------------------------------------
p = pan("task", "cost", "demo-0001")
check("task cost ID: код 0, числа, без текста переписки", p.returncode == 0 and "≈ $6.00" in p.stdout
      and SECRET not in p.stdout + p.stderr, p.stdout + p.stderr)
p = pan("task", "cost", "--week")
check("task cost --week: код 0, направления", p.returncode == 0 and "по направлениям" in p.stdout and "other" in p.stdout
      and SECRET not in p.stdout, p.stdout + p.stderr)
check("task cost без id, с двумя, с чужим флагом — код 2", all(pan("task", "cost", *a).returncode == 2 for a in (
    (), ("demo-0001", "demo-0002"), ("--month",))))
p = pan("task", "cost", "demo-0999")
check("task cost: нет такой задачи — код 1 и причина", p.returncode == 1 and "нет задачи" in p.stderr, p.stderr)
f6 = task("demo-0006", status="doing")
put("s6.jsonl", [msg(100, 100000, branch="demo-0006")])
f7 = task("demo-0007", status="doing")
put("s7.jsonl", [msg(100, 200000, branch="demo-0007")])
f8 = task("demo-0008", status="doing")  # связи нет
closed = [pan("task", "set", i, "status=done") for i in ("demo-0006", "demo-0007", "demo-0008")]
bodies = [open(f, encoding="utf-8").read() for f in (f6, f7, f8)]
check("закрытие: статус записан, стоимость при нём не считается", all(p.returncode == 0 for p in closed)
      and all("status: done" in b and "стоимость" not in b for b in bodies), [p.stderr for p in closed])
p = pan("metrics", "run")
bodies = [open(f, encoding="utf-8").read() for f in (f6, f7, f8)]
check("проход дописал по строке каждой со связью", bodies[0].count("— учёт: стоимость: 100 тыс. токенов") == 1
      and "≈ $2.00" in bodies[0] and bodies[1].count("— учёт: стоимость: 200 тыс. токенов") == 1
      and SECRET not in "".join(bodies), bodies[:2] + [p.stderr])
check("без связи — строки нет", "стоимость" not in bodies[2], bodies[2])
put("s8.jsonl", [msg(100, 100000, branch="demo-0008")])
pan("metrics", "run")
check("второй проход: ни повтора, ни новой попытки", [open(f, encoding="utf-8").read() for f in (f6, f7, f8)] == bodies)
week = next(x for x in os.listdir(os.path.join(PAN, "metrics")) if x.startswith("week-"))
week = open(os.path.join(PAN, "metrics", week), encoding="utf-8").read()
check("недельная сводка: строка расхода по направлениям", "Расход закрытых задач недели по направлениям: demo — " in week,
      week[:1500])

# --- запись пишут сами команды (metis-0325) ---------------------------------------------------------------------------
def rows(path=LOG):
    return [(d["session"], d["task"], d["status"]) for d in map(json.loads, open(path, encoding="utf-8"))]


os.remove(LOG)
os.remove(WINLOG)
task("demo-0031", status="todo")
task("demo-0032", status="todo")
p = pan("task", "set", "demo-0031", "status=doing")
check("без CLAUDE_CODE_SESSION_ID записи нет", p.returncode == 0 and not os.path.exists(LOG), p.stderr)
p = pan("task", "set", "demo-0031", "status=review", CLAUDE_CODE_SESSION_ID="sess-1")
q = pan("task", "claim", "demo-0032", "--by", "demo", CLAUDE_CODE_SESSION_ID="sess-1")
pan("task", "set", "demo-0031", "next=ещё", CLAUDE_CODE_SESSION_ID="sess-1")
check("set status и claim пишут запись, правка без статуса — нет", p.returncode == 0 and q.returncode == 0
      and rows() == [("sess-1", "demo-0031", "review"), ("sess-1", "demo-0032", "doing")], p.stderr + q.stderr)
os.remove(LOG)
os.mkdir(LOG)  # записать некуда
p = pan("task", "set", "demo-0031", "status=doing", CLAUDE_CODE_SESSION_ID="sess-2")
check("сбой записи команду не роняет и виден в stderr", p.returncode == 0 and "не сделана" in p.stderr
      and "demo-0031: doing" in p.stdout, (p.returncode, p.stderr))
cache = os.path.dirname(WINLOG)
os.makedirs(os.path.join(cache, "tmp"), exist_ok=True)
p = pan("task", "set", "demo-0031", "status=todo", CLAUDE_CODE_SESSION_ID="sess-3",
        PANTHEON_TMP=os.path.join(cache, "tmp"))
check("окно роли без STATE пишет в свой кэш", p.returncode == 0 and os.path.exists(WINLOG)
      and rows(WINLOG) == [("sess-3", "demo-0031", "todo")], p.stderr)
os.rmdir(LOG)

# --- цель «было → стало» ----------------------------------------------------------------------------------------------
GOAL = "время разбора: 40 мин → 10 мин"
p = pan("task", "new", "--direction", "demo", "--title", "С целью", "--text", "Текст", "--goal-metric", GOAL)
tid = p.stdout.split()[0] if p.stdout else "?"
show = pan("task", "show", tid).stdout
check("task new --goal-metric → шапка и task show", p.returncode == 0 and "goal_metric:" in show
      and f"Цель (было → стало): {GOAL}" in show, p.stderr + show)
check("task show без цели — строки нет", "Цель (было" not in pan("task", "show", "demo-0001").stdout)
p = pan("task", "set", tid, "goal_metric=ошибок: 5 → 0")
check("task set goal_metric=…", p.returncode == 0 and "ошибок: 5 → 0" in pan("task", "show", tid).stdout, p.stderr)
for bad in ("x" * (T.GOAL_METRIC_MAX + 1), "a\nb"):
    p = pan("task", "set", tid, "goal_metric=" + bad)
    check(f"goal_metric {'длиннее предела' if len(bad) > 9 else 'в две строки'} — отказ, прежнее цело", p.returncode == 1
          and "goal_metric" in p.stderr and "ошибок: 5 → 0" in pan("task", "show", tid).stdout, p.stderr)
p = pan("task", "set", tid, "goal_metric=")
check("goal_metric= — убрать", p.returncode == 0 and "Цель (было" not in pan("task", "show", tid).stdout, p.stderr)
_, h, b = tasks["demo-0001"]
now = time.time()
plain, text = T.render_card(h, b, "x.md", now)
card2, text2 = T.render_card(dict(h, goal_metric=GOAL), b, "x.md", now)
check("доска: строка цели — только если заполнена, свойства карточки те же", "Цель (было" not in text
      and f"> **Цель (было → стало):** {GOAL}" in text2 and plain == card2, text2[:300])

print(f"\n{sum(results)}/{len(results)} ok")
sys.exit(0 if all(results) else 1)
