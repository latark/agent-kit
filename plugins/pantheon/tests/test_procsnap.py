#!/usr/bin/env python3
"""pantheon ps (metis-1561): снимок процессов — колонки с владельцем и очередями, без аргументов и окружения, строка
журнала на каждый вызов; в окне роли — из снимка планового прохода. ps, top, lsof и claude — заглушки в PATH: процессы
Mac тест не читает.

Запуск: python3 -I plugins/pantheon/tests/test_procsnap.py  (код выхода 0 — все прошли)
"""
import atexit
import fcntl
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _py311 import PY311  # noqa: E402

ROOT = os.path.realpath(tempfile.mkdtemp(prefix="procsnap-"))
atexit.register(shutil.rmtree, ROOT, True)
PLUGIN = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RUN_PY = os.path.join(PLUGIN, "lib", "run.py")
FAILS = []
TOTAL = [0]


def check(cond, what):
    TOTAL[0] += 1
    print(("ok   " if cond else "FAIL ") + what)
    if not cond:
        FAILS.append(what)


def put(path, text, mode=0o600):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)
    os.chmod(path, mode)


home, pan, state, fbin = (os.path.join(ROOT, d) for d in ("home", "pantheon", "state", "bin"))
repo = os.path.join(ROOT, "repo")
for d in (home, pan, state, fbin, repo):
    os.makedirs(d)
put(os.path.join(state, "domains.json"), json.dumps({"domains": {"metis-pantheon": [repo]}}))

SECRET = "TOKEN-abc123-secret"
# заглушка ps: стоит попросить args, command или окружение (-E, e) — секрет окажется в строке процесса
put(os.path.join(fbin, "ps"), f"""#!/bin/sh
case "$*" in
  *args*|*command*|*-E*|*" e"*) echo "100 1 01:00 2048 node --token={SECRET}"; exit 0;;
esac
[ -n "$FAKE_PS_FAIL" ] && exit 1
echo "  100     1 02:00:00  2048 claude"
echo "  200   100    05:00  4096 /opt/x/bin/node"
echo "  300     1 1-00:00:00 1024 Python"
""", 0o755)
put(os.path.join(fbin, "top"), """#!/bin/sh
echo "PID    MEM    CMPRS"
echo "200    1500M  0B"
""", 0o755)
put(os.path.join(fbin, "lsof"), f"""#!/bin/sh
printf 'p300\\nn{repo}/.claude/worktrees/metis-9-x/{SECRET}\\n'
""", 0o755)
put(os.path.join(fbin, "claude"), """#!/bin/sh
echo '[{"name": "metis-pantheon", "pid": 100, "id": "a1", "kind": "interactive", "status": "busy"}]'
""", 0o755)

RID_RUN, RID_REQ = "20261227-100000-aaaaaa", "20261227-100100-bbbbbb"
window = os.path.join(home, "Library", "Caches", "pantheon-sandbox", "metis-pantheon")
os.makedirs(os.path.join(window, "tmp"))
put(os.path.join(state, "outside", "runs", RID_RUN + ".json"),
    json.dumps({"state": "running", "kind": "test", "cmd": SECRET, "qdir": os.path.join(window, "outside")}))
put(os.path.join(window, "outside", RID_REQ + ".req.json"), json.dumps({"kind": "serve", "script": SECRET}))
put(os.path.join(state, "locks", "heavy-cmd-1.lock"), "")
held = os.open(os.path.join(state, "locks", "heavy-cmd-1.lock"), os.O_RDONLY)
fcntl.flock(held, fcntl.LOCK_EX)

NOW = 1_800_000_000
SNAP = os.path.join(state, "ps", "snapshot.json")
OUT_LOG = os.path.join(state, "logs", "ps.jsonl")
WIN_LOG = os.path.join(window, "ps", "calls.jsonl")


def run(*args, in_window=False, now=NOW, **extra):
    env = {"PATH": fbin + os.pathsep + os.environ["PATH"], "HOME": home, "PANTHEON_HOME": pan,
           "PANTHEON_STATE": state, "PANTHEON_NOW": str(now), "PANTHEON_CLAUDE_BIN": os.path.join(fbin, "claude"),
           "SECRET_ENV": SECRET, "PANTHEON_NOTIFY_LOG": os.path.join(ROOT, "notify.log"), **extra}
    if in_window:
        env.update(PANTHEON_TMP=os.path.join(window, "tmp"), PANTHEON_ROLE="lead")
    r = subprocess.run([PY311, "-I", RUN_PY, "ps", *args], env=env, capture_output=True, text=True, timeout=60)
    return r.returncode, r.stdout + r.stderr


def rows(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return [json.loads(ln) for ln in fh]
    except OSError:
        return []


def line(out, pid):
    return next((ln.split() for ln in out.splitlines() if ln.split()[:1] == [str(pid)]), [])


code, out = run(in_window=True)
check(code == 75 and "снимка нет" in out.splitlines()[-1], f"окно без снимка: код 75 и причина: {code} {out}")
check([r["code"] for r in rows(WIN_LOG)] == [75], f"неудачный вызов тоже в журнале окна: {rows(WIN_LOG)}")

code, out = run("--snapshot")
check(code == 0 and os.path.isfile(SNAP), f"--snapshot пишет снимок: {code} {out}")
snap_text = open(SNAP, encoding="utf-8").read() if os.path.isfile(SNAP) else ""
check(SECRET not in snap_text and "--token" not in snap_text, "в файле снимка нет аргументов, окружения и путей cwd")
check(len(rows(OUT_LOG)) == 1 and rows(OUT_LOG)[0]["mode"] == "write", f"проход — строка журнала: {rows(OUT_LOG)}")

code, out = run(in_window=True, now=NOW + 120, FAKE_PS_FAIL="1")
check(code == 0 and "2м назад" in out, f"в окне — из снимка с возрастом: {code} {out}")
check(line(out, 200) == ["200", "100", "5м", "1500МБ", "node", "metis-pantheon"],
      f"pid, ppid, возраст, память из top, basename, сессия по цепочке ppid: {line(out, 200)}")
check(line(out, 300) == ["300", "1", "1д0ч", "1МБ", "Python", "metis-pantheon,", "worktree", "metis-9-x"],
      f"сирота — по cwd: направление и worktree, память из RSS: {line(out, 300)}")
check(out.index("\n    200 ") < out.index("\n    100 "), "порядок — по памяти")
check("занято heavy-cmd-1;" in out, f"очередь heavy: {out}")
check(f"{RID_RUN} test running metis-pantheon" in out and f"{RID_REQ} serve заявка metis-pantheon" in out,
      f"очередь outside: идущий прогон и заявка: {out}")
check(SECRET not in out, "в выводе окна нет аргументов, окружения и cwd")
last = rows(WIN_LOG)[-1]
check(len(rows(WIN_LOG)) == 2 and last["mode"] == "snapshot" and last["snapshot_age"] == 120
      and last["window"] == "metis-pantheon" and last["role"] == "lead", f"строка журнала окна: {rows(WIN_LOG)}")

code, out = run()
check(code == 0 and out.startswith("сейчас;") and SECRET not in out and line(out, 200)[-1:] == ["metis-pantheon"],
      f"вне окна — список сразу: {code} {out}")
code, out = run(FAKE_PS_FAIL="1", now=NOW + 60)
check(code == 0 and "не прочитан" in out and "1м назад" in out, f"ps не вышел — снимок: {code} {out}")

code, out = run(in_window=True, now=NOW + 3600)
check(code == 75 and "устарел" in out.splitlines()[-1] and line(out, 200), f"старый снимок: таблица и 75: {code} {out}")

code, out = run("--snapshot", FAKE_PS_FAIL="1")
check(code == 1 and "не обновлён" in out.splitlines()[-1] and open(SNAP, encoding="utf-8").read() == snap_text,
      f"сбой ps не затирает снимок: {code} {out}")
code, out = run("--snapshot", in_window=True)
check(code == 2, f"--snapshot из окна роли — отказ: {code} {out}")
code, out = run("--kill")
check(code == 2 and rows(OUT_LOG)[-1]["code"] == 2, f"чужой флаг — код 2 и строка журнала: {code} {out}")

for log, in_window in ((OUT_LOG, False), (WIN_LOG, True)):
    put(log, (json.dumps({"old": "x" * 90}) + "\n") * 5000)
    run(in_window=in_window)
    with open(log, encoding="utf-8") as fh:
        tail = fh.read().splitlines()
    check(os.path.getsize(log) < 300_000 and json.loads(tail[-1]).get("mode") in ("live", "snapshot"),
          f"журнал обрезается, свежая строка на месте: {log} {os.path.getsize(log)}")

os.remove(WIN_LOG)
os.mkdir(WIN_LOG)
code, out = run(in_window=True)
check(code == 1 and "не записан в журнал" in out.splitlines()[-1], f"журнал не пишется — код 1: {code} {out}")

# глубоко вложенный JSON (metis-1586): заявка и снимок не роняют вызов
os.rmdir(WIN_LOG)
DEEP = "[" * 900_000
bad_req = os.path.join(window, "outside", "20261227-100200-cccccc.req.json")
put(bad_req, DEEP)
code, out = run("--snapshot")
check(code == 0 and "Traceback" not in out, f"вложенная заявка не роняет снимок: {code} {out[-300:]}")
good = open(SNAP, encoding="utf-8").read()
put(SNAP, DEEP)
code, out = run(in_window=True)
check(code == 75 and "Traceback" not in out, f"вложенный снимок — код 75: {code} {out[-300:]}")
broken = json.loads(good)
broken["queues"]["more"] = [1]
put(SNAP, json.dumps(broken))
code, out = run(in_window=True)
check(code == 75 and "Traceback" not in out, f"чужой тип поля снимка — код 75: {code} {out[-300:]}")
put(SNAP, good)
os.remove(bad_req)

# предел заявок на окно: 1 прежняя + 25 новых → 20 в снимке, 6 числом
many = [os.path.join(window, "outside", f"20261227-11{i:02d}00-dddddd.req.json") for i in range(25)]
for path in many:
    put(path, json.dumps({"kind": "test"}))
code, out = run("--snapshot")
q = json.loads(open(SNAP, encoding="utf-8").read())["queues"]
ids = {r["id"] for r in q["outside"]}
newest = {os.path.basename(path)[:-len(".req.json")] for path in many[-20:]}
check(newest <= ids and RID_REQ not in ids, f"в снимке новые заявки, а не старые: {sorted(ids)}")
listed = [r for r in q["outside"] if r["state"] == "заявка"]
check(code == 0 and len(listed) == 20 and q["more"] == {"metis-pantheon": 6}, f"предел заявок: {len(listed)} {q['more']}")
code, out = run(in_window=True)
check("очередь outside: 27" in out and "ещё 6 заявок metis-pantheon" in out, f"остаток назван числом: {out}")
for path in many:
    os.remove(path)

# kind и qdir не строкой (metis-1620): список — «?», вложенность 90 000 снимок не роняет
odd_req = os.path.join(window, "outside", "20261227-120000-eeeeee.req.json")
odd_run = os.path.join(state, "outside", "runs", "20261227-120100-ffffff.json")
nest = "[" * 90_000 + "]" * 90_000
for kind, qdir in (('["x"]', '["/a/b/c"]'), (nest, nest)):
    put(odd_req, '{"kind": %s}' % kind)
    put(odd_run, '{"state": "running", "kind": %s, "qdir": %s}' % (kind, qdir))
    code, out = run("--snapshot")
    check(code == 0 and "Traceback" not in out, f"вложенный kind не роняет снимок: {code} {out[-300:]}")
    got = {r["id"]: (r["kind"], r["window"]) for r in
           json.loads(open(SNAP, encoding="utf-8").read())["queues"]["outside"]}
    check(got.get("20261227-120000-eeeeee", ("?",))[0] == "?"
          and got.get("20261227-120100-ffffff", ("?", "")) == ("?", ""), f"kind только строкой: {got}")
os.remove(odd_req)
os.remove(odd_run)

# окна hq и hestia без PANTHEON_TMP: state/logs закрыт (здесь — папка на месте журнала), журнал — в кэше окна
os.remove(OUT_LOG)
os.mkdir(OUT_LOG)
for role in ("hq", "hestia"):
    cache = os.path.join(home, "Library", "Caches", "pantheon-sandbox", role)
    code, out = run(PANTHEON_ROLE=role, XDG_CACHE_HOME=os.path.join(cache, "xdg"))
    got = rows(os.path.join(cache, "ps", "calls.jsonl"))
    check(code == 0 and [(r["window"], r["role"]) for r in got] == [(role, role)],
          f"окно {role}: журнал в кэше окна: {code} {got} {out[-200:]}")
os.rmdir(OUT_LOG)
own = os.path.join(ROOT, "owncache")
code, out = run(XDG_CACHE_HOME=os.path.join(own, "xdg"))
check(code == 0 and len(rows(OUT_LOG)) == 1 and not os.path.exists(os.path.join(own, "ps")),
      f"свой XDG_CACHE_HOME вне окна — журнал в state/logs: {code} {out[-200:]}")

# вызов упал посреди работы — строка журнала всё равно есть
spec = importlib.util.spec_from_file_location("procsnap_t", os.path.join(PLUGIN, "lib", "procsnap.py"))
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
for key in ("PANTHEON_TMP", "XDG_CACHE_HOME"):
    os.environ.pop(key, None)


def boom(*_):
    raise RuntimeError("boom")


class Core:
    class P:
        trim_log = staticmethod(lambda path: None)


mod.collect = boom
before = len(rows(OUT_LOG))
try:
    mod.main([], Core, state, home)
    raised = False
except RuntimeError:
    raised = True
added = rows(OUT_LOG)[before:]
check(raised and [(r["mode"], r["code"]) for r in added] == [("error", 1)], f"упавший вызов в журнале: {added}")

code = subprocess.run([PY311, "-I", "-c",
                       "import sys; sys.path.insert(0, %r); import pantheon as p; j = {x['name']: x for x in "
                       "p.default_jobs()}['ps']; sys.exit(0 if p.parse_command(j['command']) and j['every'] == 5 "
                       "and not any(p.parse_command(c) for c in ('pantheon ps', 'pantheon ps --all', "
                       "'pantheon ps --snapshot --all', 'pantheon reap --apply', 'pantheon read', "
                       "'pantheon batch-suggest run --force')) else 1)"
                       % os.path.join(PLUGIN, "lib")],
                      env={"PATH": os.environ["PATH"], "HOME": home, "PANTHEON_HOME": pan, "PANTHEON_STATE": state},
                      timeout=60).returncode
check(code == 0, "задача ps каждые 5 мин проходит parse_command; иные аргументы ps, reap, read, batch-suggest — нет")

os.close(held)
if FAILS:
    print("\nупали: " + "; ".join(FAILS))
print(f"\n{TOTAL[0] - len(FAILS)}/{TOTAL[0]} прошли")
sys.exit(1 if FAILS else 0)
