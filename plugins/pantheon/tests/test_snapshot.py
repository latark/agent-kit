#!/usr/bin/env python3
"""Снимок для панелей (metis-1705, lib/snapshot.py): форма, порядок и повторы «ждут вас», сбой одного раздела, права 0600
и атомарная запись, личное и слова владельца не попадают, проход доски пишет файл, команда pantheon snapshot.

Запуск: python3 -I plugins/pantheon/tests/test_snapshot.py  (код выхода 0 — все прошли)
"""
import atexit
import importlib.util
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _py311 import PY311  # noqa: E402 — CLI pantheon только на Python 3.11+

ROOT = os.path.realpath(tempfile.mkdtemp(prefix="snapshot-"))
tempfile.tempdir = ROOT
atexit.register(shutil.rmtree, ROOT, True)
LIB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lib")
HOME = os.path.join(ROOT, "home")
PAN, STATE = os.path.join(HOME, "ai", "pantheon"), os.path.join(ROOT, "state")
os.environ.update({"HOME": HOME, "PANTHEON_HOME": PAN, "PANTHEON_STATE": STATE, "TMPDIR": ROOT, "PANTHEON_HOST": "mac-a",
                   "PANTHEON_VIEW": os.path.join(ROOT, "view"), "PANTHEON_NO_NOTIFY": "1", "PANTHEON_FAKE_IDLE": "0",
                   "PANTHEON_METRICS": "0"})
for d in (STATE, os.path.join(HOME, ".claude", "pantheon"), PAN):
    os.makedirs(d)
spec = importlib.util.spec_from_file_location("pantheon_snapshot_test", os.path.join(LIB, "pantheon.py"))
P = importlib.util.module_from_spec(spec)
sys.modules["pantheon_snapshot_test"] = P
spec.loader.exec_module(P)
S, T = P._plugin_map_mod("snapshot"), P.tasks_mod()
NOW = time.time()
results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"  [{str(detail)[:900]}]"))


def put(p, data):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as fh:
        fh.write(data if isinstance(data, str) else json.dumps(data, ensure_ascii=False))


def st(*parts):
    return os.path.join(STATE, *parts)


def card(tid, direction, **kw):
    h = {"type": "task", "id": tid, "title": f"Заголовок {tid}", "status": "waiting", "waiting_on": "human", "priority": 2,
         "direction": direction, "owner": "zeus", "project": "Пантеон", "schema_version": 1, "created": "2026-11-01",
         "updated": "2026-11-02T10:00:00", **kw}
    where = ("inbox", "tasks") if direction == "inbox" else ("directions", direction, "tasks")
    put(os.path.join(PAN, *where, tid + ".md"), T.join(h, "# Карточка\n\nТЕЛО-КАРТОЧКИ\n"))


# --- состояние: два открытых направления, личное, входящие ------------------------------------------------------------
SHA = "a" * 40
put(os.path.join(HOME, ".claude", "pantheon", "policy.toml"),
    '[private]\ncoordinators = ["mnemo-brain"]\npaths = ["~/ai/knowledge/personal"]\nweb_paths = ["~/ai/life"]\n')
put(st("domains.json"), {"domains": {"metis-pantheon": ["~/ai/agent-kit"], "athena-proja": ["~/projects/proja"],
                                     "plutus-money": ["~/ai/life/money"], "mnemo-brain": ["~/ai/notes"]}})
card("metis-0001", "metis-pantheon", question="Вопрос\u202e ОДИН?", options=["А — да", "Б — нет"], priority=1)
card("metis-0002", "metis-pantheon", question="Окно спрашивает то же")
card("metis-0003", "metis-pantheon", status="todo", waiting_on=None, owner="owner", title="Сделать руками дело")
card("plutus-0001", "plutus-money", question="ЛИЧНОЕ про счёт", title="ЛИЧНОЕ имя")
card("mnemo-0001", "mnemo-brain", question="ЛИЧНОЕ про заметку", title="ЛИЧНОЕ имя")
card("inbox-0001", "inbox", question="ЛИЧНОЕ входящее", title="ЛИЧНОЕ имя")
cards = T.load_tasks(PAN, T.WORK_TYPES)
check("0. карточки теста исправны", len(cards) == 6, sorted(cards))

put(st("merge-queue", "latark__agent-kit__7.json"), {"repo": "latark/agent-kit", "pr": 7, "sha": SHA, "created": NOW - 60})
put(st("autoclose-prs.json"), {"fetched": NOW - 30, "open_prs": {"latark/agent-kit": [
    {"number": 7, "head": SHA, "ids": ["metis-0001"], "core": True}]}})
perm = {"id": "perm-0000000a", "window": "metis-pantheon", "attach": "11111111", "tool": "Bash", "status": "waiting",
        "created": NOW - 20, "deadline": NOW + 600, "pid": os.getpid(), "answer": "СЛОВА-ВЛАДЕЛЬЦА",
        "question": '[perm-0000000a] Окно metis-pantheon просит разрешение: Bash — "СЕКРЕТНАЯ-КОМАНДА". Зачем: "собрать '
                    'отчёт". Совет: да'}
put(st("perm", "perm-0000000a.json"), perm)
put(st("perm", "perm-0000000b.json"), {**perm, "id": "perm-0000000b", "deadline": NOW - 1})
put(st("perm", "perm-0000000c.json"), {**perm, "id": "perm-0000000c", "window": "plutus-money", "attach": "55555555",
                                       "question": 'x. Зачем: "ЛИЧНОЕ дело". Совет: да'})


def agent(sid, name, why, state="blocked"):
    return {"id": sid, "sessionId": sid + "-x", "name": name, "state": state, "waitingFor": why, "cwd": "/СОКЕТ"}


put(st("agents.json"), {"time": NOW, "agents": [
    agent("11111111", "metis-pantheon", "разрешение Bash"),        # уже строкой perm
    agent("22222222", "metis-pantheon (2)", "какой вариант"),
    agent("33333333", "plutus-money", "ЛИЧНОЕ окно"),
    agent("44444444", "athena-proja", "подтвердить #7 по Touch ID"),  # уже строкой touchid
    agent("66666666", "athena-proja (2)", None, "working"),
    agent("77777777", "athena-proja (3)", None, "failed")]})
os.utime(st("agents.json"), (NOW, NOW))
put(st("wait-cards.json"), {"metis-pantheon (2)": {"since": NOW, "sid": "22222222", "known": "", "card": "metis-0002"},
                           "athena-proja (3)": {"since": NOW, "sid": "77777777", "known": "Bash → СЕКРЕТНАЯ-КОМАНДА"}})
put(st("last-tick"), str(NOW - 10))
put(os.path.join(PAN, "schedule.toml"), '[[job]]\nname = "board"\ncommand = "pantheon board"\nevery = "tick"\n\n'
                                        '[[job]]\nname = "scout"\ncommand = "pantheon scout"\nevery = "tick"\n')
P.save_job_state("scout", {"last_rc": 3, "last_start": NOW - 100})
P.save_job_state("board", {"last_rc": 0, "last_start": NOW - 100})
line = P.stamp(NOW - 60)[:16].replace("T", " ")
put(os.path.join(PAN, "alerts.md"), "".join(f"{x}\n" for x in (
    "2020-01-01 10:00 · watch · старая тревога", f"{line} · watch · обычная тревога для вас",
    f"{line} · watch · plutus-money (33333333): ЛИЧНОЕ — ждёт вашего ответа",
    f"{line} · watch · ветка feat/plutus-0012-x: ЛИЧНОЕ", f"{line} · watch · копия ~/ai/life/money/x: ЛИЧНОЕ",
    f"{line} · watch · ushedshee-okno (99999999) ждёт вас: ЛИЧНОЕ", f"{line} · board · metis-0001: открытая тревога")))
put(st("owner-log", "zeus.md"), "СЛОВА-ВЛАДЕЛЬЦА [metis-0001]\n")


def files(skip=()):
    out = {}
    for base in (PAN, STATE):
        for d, _, fs in os.walk(base):
            for f in fs:
                p = os.path.join(d, f)
                if f not in skip:
                    out[p] = open(p, "rb").read()
    return out


# --- 1. форма и содержимое --------------------------------------------------------------------------------------------
before = files()
D = S.collect(P, NOW)
sec = D["sections"]
check("1. схема, время и девять разделов", D["schema"] == 1 and D["at"] == int(NOW) and list(sec) == [
    "asks", "merges", "perms", "windows", "jobs", "alerts", "prs", "tasks", "limit"]
      and all(set(v) == {"as_of", "error", "items"} for v in sec.values()), D)
check("1. собирает только чтением", files() == before, set(files()) ^ set(before))
check("1. все разделы, кроме limit (данных лимита нет), без ошибок", [k for k, v in sec.items() if v["error"]] == ["limit"]
      and sec["limit"]["items"] == [], {k: v["error"] for k, v in sec.items()})
ask = {x["id"]: x for x in sec["asks"]["items"]}
check("1. вопрос: чистый текст, варианты, важность, вид", ask["metis-0001"]["question"] == "Вопрос ОДИН?"
      and ask["metis-0001"]["options"] == ["А — да", "Б — нет"] and ask["metis-0001"]["priority"] == 1
      and ask["metis-0001"]["kind"] == "ask" and ask["metis-0003"]["kind"] == "do", ask)
check("1. windows: as_of — время файла agents.json", sec["windows"]["as_of"] == int(os.path.getmtime(st("agents.json")))
      and sec["windows"]["items"][1]["direction"] == "metis-pantheon", sec["windows"])
check("1. jobs: проход и только нездоровое", [(x["name"], (x["problem"] or "")[:12]) for x in sec["jobs"]["items"]]
      == [("плановый проход", ""), ("scout", "упала, код 3")], sec["jobs"])
check("1. alerts: за сутки", [x["text"] for x in sec["alerts"]["items"]]
      == ["обычная тревога для вас", *["о личном или о входящих — полностью в alerts.md"] * 4,
          "metis-0001: открытая тревога"], sec["alerts"])
check("1. merges и prs: короткий head, заголовок карточки", sec["merges"]["items"][0]["head"] == "aaaaaaa"
      and sec["merges"]["items"][0]["title"] == "Заголовок metis-0001" and sec["prs"]["items"][0]["core"] is True, sec["prs"])
check("1. tasks: счётчики", {"by": "status", "name": "waiting", "count": 5} in sec["tasks"]["items"], sec["tasks"])

# --- 2. «ждут вас»: порядок и без повторов ------------------------------------------------------------------------------
W = [(x["kind"], x["id"]) for x in D["waiting"]]
check("2. порядок touchid, perm, session, ask, do; вопрос окна не повторён заявкой и карточкой", W == [
    ("touchid", "latark/agent-kit#7"), ("perm", "perm-0000000a"), ("perm", "perm-0000000c"), ("session", "22222222"),
    ("session", "33333333"), ("session", "77777777"), ("ask", "metis-0001"), ("ask", "inbox-0001"), ("ask", "mnemo-0001"),
    ("ask", "plutus-0001"), ("do", "metis-0003")], W)
check("2. поля и длина строки", all(set(x) == {"kind", "id", "text", "where"} and 0 < len(x["text"]) <= 160
                                    for x in D["waiting"]), D["waiting"])
os.utime(st("agents.json"), (NOW - 7200, NOW - 7200))
check("2. снимок окон старый — об окнах не утверждаем", "session" not in {x["kind"] for x in S.collect(P, NOW)["waiting"]})
os.utime(st("agents.json"), (NOW, NOW))

# --- 3. чего в снимке нет -----------------------------------------------------------------------------------------------
dump = json.dumps(D, ensure_ascii=False)
for word in ("ЛИЧНОЕ", "СЛОВА-ВЛАДЕЛЬЦА", "СЕКРЕТНАЯ-КОМАНДА", "ТЕЛО-КАРТОЧКИ", "СОКЕТ", "\u202e"):
    check(f"3. нет в снимке: {word!r}", word not in dump, dump[max(0, dump.find(word) - 200):][:400])
check("3. личное — номером с пометкой", ask["plutus-0001"] == {"id": "plutus-0001", "kind": "ask", "private": True,
                                                              "direction": "plutus-money", "priority": 2}, ask["plutus-0001"])

for sep in (" → К", ": К", "(К)", " (К)"):
    check(f"3. вопрос окна без команды: {sep!r}", S.asked_for("Bash" + sep) == "Bash", S.asked_for("Bash" + sep))
check("3. обычный вопрос окна цел", S.asked_for("1116: разрешить? А — да") == "1116: разрешить? А — да")
for src, want in (("окно metis-pantheon просит разрешение — «Bash»: «К». Зачем: «К»", "окно metis-pantheon просит разрешение — «Bash»"),
                  ("окно metis-pantheon просит разрешение: К", "окно metis-pantheon просит разрешение"),
                  ("окно metis-pantheon ждёт вас 7 мин: Bash → К, карточка", "окно metis-pantheon ждёт вас 7 мин: Bash"),
                  ("metis-pantheon (30b1182d) ждёт вас: Bash → К", "metis-pantheon (30b1182d) ждёт вас: Bash")):
    check(f"3. тревога без команды: {src[:45]}", S.alert_text(src) == want, S.alert_text(src))

# --- 4. сбой раздела ----------------------------------------------------------------------------------------------------
os.rename(st("agents.json"), st("agents.bak"))
E = S.collect(P, NOW)
os.rename(st("agents.bak"), st("agents.json"))
check("4. нет agents.json — ошибка только в windows, остальное цело", E["sections"]["windows"]["items"] == []
      and E["sections"]["windows"]["error"].startswith("FileNotFoundError") and E["sections"]["asks"] == sec["asks"]
      and ("ask", "metis-0001") in [(x["kind"], x["id"]) for x in E["waiting"]], E["sections"]["windows"])

check("4. окна неизвестны — текста тревог нет", all(x.get("private") for x in E["sections"]["alerts"]["items"]),
      E["sections"]["alerts"])
policy = os.path.join(HOME, ".claude", "pantheon", "policy.toml")
good = open(policy, encoding="utf-8").read()
for name, bad in (("битый policy.toml", "[private\n"), ("непонятный путь", '[private]\npaths = ["ai/life"]\n')):
    put(policy, bad)
    X = S.collect(P, NOW)["sections"]
    check(f"4. {name} — ошибка, а не текст", all(X[k]["error"] and not X[k]["items"]
                                                 for k in ("asks", "perms", "windows", "alerts")), X)
put(policy, good)

# --- 5. запись ----------------------------------------------------------------------------------------------------------
out = os.path.join(ROOT, "out")
os.makedirs(out)
p = S.write(out, D)
ino = os.stat(p).st_ino
check("5. права 0600, содержимое то же", stat.S_IMODE(os.stat(p).st_mode) == 0o600 and json.load(open(p)) == D)
S.write(out, {**D, "at": 1})
check("5. замена новым файлом, временных нет", os.stat(p).st_ino != ino and os.listdir(out) == ["snapshot.json"], os.listdir(out))
try:
    S.write(out, {"at": object()})
    failed = False
except TypeError:
    failed = True
check("5. сбой записи: прежний файл цел, временный убран", failed and json.load(open(p))["at"] == 1
      and os.listdir(out) == ["snapshot.json"], os.listdir(out))

# --- 6. проход доски ----------------------------------------------------------------------------------------------------
P.snapshot_sync(P.BoardClock(60))
check("6. проход пишет STATE/snapshot.json", json.load(open(st("snapshot.json")))["waiting"][0]["kind"] == "touchid")
os.remove(st("snapshot.json"))
clock = P.BoardClock(1)
P.snapshot_sync(clock)
check("6. бюджет прохода вышел — снимок пропущен и назван", clock.skipped == ["снимок (бюджет)"]
      and not os.path.exists(st("snapshot.json")), clock.skipped)
os.makedirs(st("snapshot.json", "x"))  # на месте файла папка: os.replace падает
P.snapshot_sync(P.BoardClock(60))
alerts = open(os.path.join(PAN, "alerts.md"), encoding="utf-8").read()
check("6. запись не удалась — тревога, проход живёт", "snapshot.json: снимок не записан" in alerts, alerts)
shutil.rmtree(st("snapshot.json"))

# --- 7. команда ---------------------------------------------------------------------------------------------------------


def cli(*args):
    return subprocess.run([PY311, "-I", os.path.join(LIB, "run.py"), "snapshot", *args], env=dict(os.environ),
                          capture_output=True, text=True, timeout=120)


r = cli("--json")
check("7. --json: код 0 и при ошибке раздела", r.returncode == 0 and json.loads(r.stdout)["sections"]["limit"]["error"], r)
r = cli()
check("7. без флага — строки «ждут вас» и причина сбоя", r.returncode == 0 and r.stdout.startswith("Touch ID · ")
      and "разрешение · perm-0000000a" in r.stdout and "раздел limit не собран" in r.stdout, r)
r = cli("--нет")
check("7. чужой аргумент — код 2", r.returncode == 2 and "pantheon snapshot [--json]" in r.stderr, r)

print(f"{sum(results)} из {len(results)} прошли")
sys.exit(0 if all(results) else 1)
