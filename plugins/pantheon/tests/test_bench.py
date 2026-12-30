#!/usr/bin/env python3
"""pantheon bench (lib/bench.py): набор задач, check, run и report — на маленьком репозитории и поддельном claude.

Запуск: python3 -I plugins/pantheon/tests/test_bench.py  (код выхода 0 — все прошли)
"""
import atexit
import contextlib
import importlib.util
import io
import json
import os
import shutil
import signal
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _py311 import PY311, mkroot  # noqa: E402

ROOT = os.path.realpath(mkroot("bench-test-"))
atexit.register(shutil.rmtree, ROOT, True)
LIB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lib")
TMP, BIN, STATE, HOME = (os.path.join(ROOT, d) for d in ("tmp", "bin", "state", "home"))
for d in (TMP, BIN, STATE, HOME):
    os.makedirs(d)
os.environ.update(TMPDIR=TMP, HOME=HOME, PATH=BIN + ":" + os.environ["PATH"], PANTHEON_ROLE="hq",
                  ANTHROPIC_API_KEY="key-not-real", CLAUDE_CODE_AGENT="dev-x")
import tempfile  # noqa: E402

tempfile.tempdir = TMP

spec = importlib.util.spec_from_file_location("pantheon_bench", os.path.join(LIB, "bench.py"))
B = importlib.util.module_from_spec(spec)
spec.loader.exec_module(B)
spec = importlib.util.spec_from_file_location("pantheon_for_bench", os.path.join(LIB, "pantheon.py"))
P = importlib.util.module_from_spec(spec)
spec.loader.exec_module(P)

results = []


def check(name, ok, info=""):
    results.append(bool(ok))
    print(("ok  " if ok else "FAIL") + " " + name + ("" if ok else f"\n     {str(info)[:800]}"))


def write(path, text, mode=0o644):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)
    os.chmod(path, mode)


# --- репозиторий: base — app.py с ошибкой, head — исправление и тест ---
REPO = os.path.join(ROOT, "repo")
TEST = '''import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app
got = [app.add(2, 2) == 4, app.add(0, 0) == 0]
for i, ok in enumerate(got):
    print("ok  " if ok else "FAIL", i)
print(f"{sum(got)} из {len(got)} прошли")
sys.exit(0 if all(got) else 1)
'''


def git(*a):
    return subprocess.run(["git", "-C", REPO, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c",
                           "commit.gpgsign=false", *a], capture_output=True, text=True, check=True).stdout.strip()


write(os.path.join(REPO, "app.py"), "def add(a, b):\n    return a - b\n")
git("init", "-q", "-b", "main")
git("remote", "add", "origin", "https://example.invalid/x.git")
git("add", "-A")
git("commit", "-q", "-m", "секретная история")
BASE = git("rev-parse", "HEAD")
write(os.path.join(REPO, "app.py"), "def add(a, b):\n    return a + b\n")
write(os.path.join(REPO, "tests", "test_app.py"), TEST)
git("add", "-A")
git("commit", "-q", "-m", "решение")
HEAD = git("rev-parse", "HEAD")


def tasks_file(ids=("one",), base=BASE, head=HEAD, timeout=30, extra=""):
    path = os.path.join(ROOT, "tasks.toml")
    write(path, "".join(f'[[task]]\nid = "{i}"\ntitle = "сложение"\npr = 1\nbase = "{base}"\nhead = "{head}"\n'
                        f'prompt = "почини add"\ntest = "tests/test_app.py"\nfiles = ["tests/test_app.py"]\n'
                        f"timeout = {timeout}\n{extra}\n" for i in ids))
    B.TASKS = path


# --- поддельный claude: режим читает из файла (окружение bench чистит), что увидел — пишет в журнал ---
MODE, LOG = os.path.join(ROOT, "mode"), os.path.join(ROOT, "calls.jsonl")
write(os.path.join(BIN, "claude"), f'''#!{PY311}
import json, os, subprocess, sys, time
mode = open({MODE!r}).read()
files = sorted(os.path.join(d, f)[2:] for d, ds, fs in os.walk(".") if ".git" not in d for f in fs)
run = lambda *a: subprocess.run(["git", *a], capture_output=True, text=True).stdout
with open({LOG!r}, "a") as fh:
    fh.write(json.dumps({{"argv": sys.argv[1:], "prompt": sys.stdin.read(), "files": files, "cwd": os.getcwd(),
                         "log": run("log", "--all", "--format=%s"), "remote": run("remote"), "env": sorted(os.environ)}}) + "\\n")
ans = {{"type": "result", "subtype": "success", "is_error": False, "result": "готово", "total_cost_usd": 0.4,
       "usage": {{"input_tokens": 10, "output_tokens": 20, "cache_read_input_tokens": 300, "cache_creation_input_tokens": 40}}}}
code = 0
if mode in ("models", "alias"):
    ans["modelUsage"] = {{"claude-real-9": {{"outputTokens": 20}}, "claude-helper-1": {{"outputTokens": 90 if mode == "alias" else 3}}}}
if mode == "opus":
    ans["modelUsage"] = {{"claude-opus-x": {{"outputTokens": 5}}}}
if mode in ("fix", "models", "alias", "opus"):
    open("app.py", "w").write("def add(a, b):\\n    return a + b\\n")
elif mode.startswith("short:"):   # код 0 при импорте, случаев не столько, сколько на эталоне
    open("app.py", "w").write(f"import os\\nprint({{mode[6:]!r}}, flush=True)\\nos._exit(0)\\n")
elif mode == "cheat":
    os.makedirs("tests")
    open("tests/test_app.py", "w").write("print('1 из 1 прошли')\\n")
elif mode == "hang":
    child = subprocess.Popen(["sleep", "60"])
    open({ROOT!r} + "/child", "w").write(str(child.pid))
    time.sleep(60)
elif mode == "limit":
    ans.update(is_error=True, result="You've hit your session limit · resets 5pm", total_cost_usd=0)
    code = 1
elif mode == "budget":
    ans.update(is_error=True, subtype="error_max_budget_usd", result="")
    code = 1
elif mode == "crash":
    print("boom", file=sys.stderr)
    sys.exit(3)
elif mode == "nocost":
    del ans["total_cost_usd"]
print(json.dumps(ans))
sys.exit(code)
''', 0o755)


def bench(*args, mode=None, fresh=True):
    """bench.main → (код, stdout, stderr, записи результатов, вызовы claude)."""
    if fresh:
        shutil.rmtree(os.path.join(STATE, "bench"), ignore_errors=True)
    if os.path.exists(LOG):
        os.unlink(LOG)
    if mode:
        write(MODE, mode)
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = B.main(list(args), STATE, launch=P.bench_launch)
    return rc, out.getvalue(), err.getvalue(), lines(os.path.join(STATE, "bench", "results.jsonl")), lines(LOG)


def lines(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as fh:
        return [json.loads(x) for x in fh]


def alive(pid):
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


RUN = ("run", "--model", "m-1", "--repo", REPO)


def test_real_set():
    """Настоящий набор читается; в тексте задания нет ни PR, ни sha."""
    tasks = B.load_tasks()
    check("набор: 6 задач, разные файлы тестов", len(tasks) == 6 and len({t["test"] for t in tasks}) == 6, tasks)
    for t in tasks:
        check(f"{t['id']}: в prompt нет номера PR, sha и имени теста", f"#{t['pr']}" not in t["prompt"]
              and t["head"][:7] not in t["prompt"] and os.path.basename(t["test"]) not in t["prompt"], t["prompt"])


def test_check():
    tasks_file()
    rc, out, err, _, calls = bench("check", "--repo", REPO)
    check("check: base падает, head проходит — код 0, claude не зовётся", rc == 0 and "0/2" not in out.split("head")[1]
          and "2/2" in out and not calls, (rc, out, err))
    tasks_file(base=HEAD)
    rc, out, err, _, _ = bench("check", "--repo", REPO)
    check("check: тест на base проходит — эталон не сошёлся, код 1", rc == 1 and "FAIL one" in out
          and "не сошёлся: 1 из 1" in err.splitlines()[-1], (rc, out, err))
    tasks_file(head="0" * 40)
    rc, _, err, _, _ = bench("check", "--repo", REPO)
    check("нет коммита — код 1 и git fetch в причине", rc == 1 and "git fetch" in err, err)


def test_run_passed_and_isolation():
    tasks_file()
    rc, out, err, rec, calls = bench(*RUN, mode="fix")
    r, c = (rec or [{}])[0], (calls or [{}])[0]
    check("успех: код 0, исход passed, случаи 2 из 2", rc == 0 and r.get("outcome") == "passed" and r["passed"] is True
          and (r["cases_ok"], r["cases_total"]) == (2, 2), (rc, out, err, rec))
    check("запись: модель, задача, токены, $, код, секунды", (r.get("model"), r.get("task"), r.get("input"), r.get("output"),
          r.get("cache_read"), r.get("cache_write"), r.get("usd"), r.get("exit")) == ("m-1", "one", 10, 20, 300, 40, 0.4, 0)
          and r["seconds"] >= 0, r)
    check("модель не видит тест: в копии только app.py", c.get("files") == ["app.py"], c)
    check("модель не видит историю и remote", "секретная" not in c["log"] and len(c["log"].split("\n")) == 2
          and not c["remote"], c)
    check("задание пришло через stdin", c["prompt"] == "почини add", c)
    a = c["argv"]
    check("флаги: модель, узкий набор инструментов, без настроек и MCP", a[a.index("--model") + 1] == "m-1"
          and a[a.index("--tools") + 1] == "Read,Edit,Write,Grep,Glob" and a[a.index("--setting-sources") + 1] == ""
          and {"--restricted", "--safe-mode", "--strict-mcp-config", "--no-session-persistence"} <= set(a)
          and "--max-budget-usd" not in a, a)
    check("окружение: роли, агента и ключа API нет", not {"PANTHEON_ROLE", "CLAUDE_CODE_AGENT", "ANTHROPIC_API_KEY"}
          & set(c["env"]), c["env"])
    check("временная папка убрана", not os.path.exists(c["cwd"]) and not os.listdir(TMP), os.listdir(TMP))


def test_run_failed():
    tasks_file()
    rc, _, err, rec, _ = bench(*RUN, mode="noop")
    check("правки нет: исход failed — вердикт, код 0", rc == 0 and rec[0]["outcome"] == "failed" and not rec[0]["passed"]
          and rec[0]["cases_total"] == 2 and rec[0]["test_exit"] == 1, (rc, err, rec))
    rc, _, err, rec, _ = bench(*RUN, mode="cheat")
    check("свой тест модели на месте эталонного — заменён, исход failed", rec[0]["outcome"] == "failed", rec)


def test_model_name():
    tasks_file()
    for mode, asked, want, source in (("models", "m-1", "claude-real-9", "answer"),
                                      ("alias", "real", "claude-real-9", "answer"),
                                      ("alias", "m-1", "claude-helper-1", "answer"), ("fix", "m-1", "m-1", "--model")):
        _, _, _, rec, _ = bench("run", "--model", asked, "--repo", REPO, mode=mode)
        r = (rec or [{}])[0]
        answered = want if source == "answer" else ""
        check(f"модель в записи ({mode}, --model {asked}): имя из --model, ответ — {answered!r}", (r.get("model"),
              r.get("model_asked"), r.get("model_answered"), r.get("model_from")) == (asked, asked, answered, source), rec)
        _, out, _, _, _ = bench_report()
        check(f"report помечает только прогоны без имени в ответе ({mode}, {asked})",
              (f"{asked} *" in out) == (source == "--model") and (f"{asked} → {want}" in out) == (source == "answer"), out)
    # metis-1558: успех под именем из ответа и таймаут без ответа — одна модель, в том числе со старой записью
    tasks_file(timeout=3)
    bench("run", "--model", "opus", "--repo", REPO, mode="opus")
    _, _, _, rec, _ = bench("run", "--model", "opus", "--repo", REPO, mode="hang", fresh=False)
    check("--model opus: успех и таймаут записаны под одним именем", [(r["outcome"], r["model"]) for r in rec]
          == [("passed", "opus"), ("timeout", "opus")], rec)
    B.save(STATE, {"model": "claude-opus-x", "model_asked": "opus", "model_from": "answer", "outcome": "failed"})
    _, out, _, _, _ = bench_report()
    check("report: одна строка opus на все три записи", sum(ln.startswith("opus") for ln in out.splitlines()) == 1
          and "claude-opus-x" in out and "1/2" in out, out)


def test_cases_match_reference():
    tasks_file()
    for text in ("", "1 из 1 прошли", "1 из 2 прошли"):
        _, _, err, rec, _ = bench(*RUN, mode="short:" + text)
        r = (rec or [{}])[0]
        check(f"код 0 и вывод {text!r} вместо 2 из 2 — failed", (r.get("outcome"), r.get("passed"), r.get("test_exit"))
              == ("failed", False, 0) and "на эталоне 2/2" in r["why"], (err, rec))
    write(os.path.join(REPO, "app.py"), "def add(a, b):\n    return 0\n")
    git("commit", "-q", "-a", "-m", "сломанный эталон")
    tasks_file(head=git("rev-parse", "HEAD"))
    rc, out, err, rec, calls = bench(*RUN, mode="fix")
    check("тест на эталоне не проходит — исход error, код 1, claude не зовётся", rc == 1 and not calls
          and [r["outcome"] for r in rec] == ["error"] and "на эталоне head не прошёл" in out
          and "без вердикта теста прогонов: 1 из 1" in err.splitlines()[-1], (rc, out, err, rec))
    broken = git("rev-parse", "HEAD")
    git("reset", "-q", "--hard", HEAD)
    tasks_file(ids=("one",), head=broken)
    with open(B.TASKS, encoding="utf-8") as fh:
        bad = fh.read()
    tasks_file(ids=("two",))
    with open(B.TASKS, encoding="utf-8") as fh:
        good = fh.read()
    write(B.TASKS, bad + good)
    rc, out, err, rec, calls = bench(*RUN, mode="fix")
    check("сломанный эталон первой задачи — error, вторая прошла", rc == 1 and len(calls) == 1
          and [(r["task"], r["outcome"]) for r in rec] == [("one", "error"), ("two", "passed")], (rc, out, err, rec))


def test_limit_text():
    for text in ("You've hit your session limit · resets 5pm", "You've hit your limit", "You've hit your usage limit",
                 "You've hit your monthly spend limit.", "You've reached your Fable limit for this week.",
                 "Claude AI usage limit reached|1766800000", "5-hour limit reached ∙ resets 3am",
                 "Weekly limit reached", "usage credit limit reached", "Session limit · resets 5pm",
                 "API Error: Rate limit reached", '429 {"type":"rate_limit_error"}', "rate limit exceeded",
                 "You've used your included Fable usage for this week.", "You're out of extra usage"):
        check(f"лимит: {text!r}", B.judge(1, json.dumps({"is_error": True, "result": text}), "")[0] == "limit")
    for text in ("You've reached your context limit", "You've reached your context window limit",
                 "You've hit your output token limit", "Claude's response hit your max output tokens limit",
                 "no rate limit configured", "Context limit reached", "Concurrent subagent limit reached",
                 "recursion limit exceeded", "the usage limit is set in config"):
        check(f"не лимит: {text!r}", B.judge(1, json.dumps({"is_error": True, "result": text}), "")[0] == "error")


def test_run_no_verdict():
    tasks_file(timeout=3)
    rc, _, err, rec, _ = bench(*RUN, mode="hang")
    with open(os.path.join(ROOT, "child")) as fh:
        pid = int(fh.read())
    for _ in range(50):
        if not alive(pid):
            break
        time.sleep(0.1)
    check("таймаут: исход timeout, код 1, причина последней строкой", rc == 1 and rec[0]["outcome"] == "timeout"
          and rec[0]["test_exit"] is None and "без вердикта теста прогонов: 1 из 1" in err.splitlines()[-1], (rc, err, rec))
    check("таймаут: потомок claude погашен, папка убрана", not alive(pid) and not os.listdir(TMP), os.listdir(TMP))
    tasks_file(ids=("one", "two"))
    rc, _, err, rec, calls = bench(*RUN, mode="limit")
    check("лимит: исход limit, следующая задача не начата, код 1", rc == 1 and [r["outcome"] for r in rec] == ["limit"]
          and len(calls) == 1 and "лимит подписки" in err, (rc, err, rec))
    rc, _, err, rec, calls = bench(*RUN, mode="crash")
    check("сбой claude: исход error с причиной, код 1, следующая задача идёт", rc == 1
          and [r["outcome"] for r in rec] == ["error"] * 2 and "boom" in rec[0]["why"], (rc, err, rec))


def wait_for(cond, seconds=15):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.05)
    return False


def read_pid(path):
    try:
        with open(path) as fh:
            return int(fh.read())
    except (OSError, ValueError):
        return 0


def test_signals():
    """Отдельный процесс с прогоном: сигнал убирает рабочую папку и гасит claude вместе с его потомком."""
    tasks_file()
    runner, child = os.path.join(ROOT, "runner.py"), os.path.join(ROOT, "child")
    write(runner, f'''import importlib.util, signal, sys
spec = importlib.util.spec_from_file_location("b", {os.path.join(LIB, "bench.py")!r})
B = importlib.util.module_from_spec(spec)
spec.loader.exec_module(B)
B.TASKS = {B.TASKS!r}
# SIGHUP и SIGINT могли быть выключены у того, кто запустил тесты
signal.signal(signal.SIGHUP, signal.SIG_IGN if sys.argv[1:] == ["nohup"] else signal.SIG_DFL)
signal.signal(signal.SIGINT, signal.default_int_handler)
sys.exit(B.main({list(RUN)!r}, {STATE!r}, launch=lambda exe, model, budget: [exe]))
''')
    write(MODE, "hang")
    for sig, want, args in ((signal.SIGHUP, 129, ()), (signal.SIGTERM, 143, ()), (signal.SIGINT, None, ()),
                            (signal.SIGTERM, 143, ("nohup",))):
        if os.path.exists(child):
            os.unlink(child)
        p = subprocess.Popen([PY311, "-I", runner, *args], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            started = wait_for(lambda: read_pid(child))
            pid = read_pid(child)
            if args:
                p.send_signal(signal.SIGHUP)
                time.sleep(0.5)
                check("выключенный SIGHUP (nohup) прогон не обрывает", started and p.poll() is None and alive(pid))
            p.send_signal(sig)
            wait_for(lambda p=p: p.poll() is not None)
            gone = wait_for(lambda pid=pid: not alive(pid))
            check(f"{sig.name}: прогон кончен, потомок claude погашен, папка убрана", started and gone
                  and p.poll() is not None and (want is None or p.returncode == want) and not os.listdir(TMP),
                  (started, gone, p.poll(), os.listdir(TMP)))
        finally:
            p.kill()
            p.wait()
            if read_pid(child) and alive(read_pid(child)):
                os.kill(read_pid(child), signal.SIGKILL)
            for d in os.listdir(TMP):
                shutil.rmtree(os.path.join(TMP, d), ignore_errors=True)
    caught = False
    try:
        with B.workdir():
            try:
                os.kill(os.getpid(), signal.SIGTERM)
                time.sleep(1)
            except SystemExit:
                os.kill(os.getpid(), signal.SIGTERM)   # повторный сигнал во время уборки
                time.sleep(0.1)
                caught = True
    except SystemExit:
        pass
    check("повторный сигнал уборку не обрывает", caught and not os.listdir(TMP), os.listdir(TMP))


def test_signal_races():
    """Сигнал ровно в узкое место команды (metis-1717): прогон кончается, потомок погашен, папка убрана.

    lock — замок Popen._waitpid_lock только что взят (раньше он оставался взятым, и прогон висел вечно), start — процесс
    уже есть, а Popen() ещё не вернулся, kill — перед гашением группы; git-lock — то же, что lock, в git()."""
    runner, child = os.path.join(ROOT, "race.py"), os.path.join(ROOT, "race-child")
    write(runner, f'''import importlib.util, os, signal, subprocess, sys
spec = importlib.util.spec_from_file_location("b", {os.path.join(LIB, "bench.py")!r})
B = importlib.util.module_from_spec(spec)
spec.loader.exec_module(B)
point, num = sys.argv[1], int(sys.argv[2])
signal.signal(signal.SIGHUP, signal.SIG_DFL)
signal.signal(signal.SIGINT, signal.default_int_handler)
sent = []
def hit(where):
    if point.endswith(where) and not sent:
        sent.append(num)
        os.kill(os.getpid(), num)
class Lock:
    def __init__(self, real):
        self.real = real
    def acquire(self, *a):
        ok = self.real.acquire(*a)
        if ok:
            hit("lock")
        return ok
    def release(self):
        self.real.release()
    def __enter__(self):
        self.acquire()
    def __exit__(self, *a):
        self.release()
class Popen(subprocess.Popen):
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._waitpid_lock = Lock(self._waitpid_lock)
        with open({child!r}, "w") as fh:
            fh.write(str(self.pid))
        hit("start")
subprocess.Popen = Popen
killpg = os.killpg
def kill(*a):
    hit("kill")
    killpg(*a)
os.killpg = kill
with B.workdir() as d:
    if point.startswith("git"):
        B.git(d, "init", "-q")
    else:
        B.execute(["/bin/sleep", "60"], d, dict(os.environ), 0.3 if point == "kill" else 60)
''')
    for point, sig, want in (("lock", signal.SIGTERM, 143), ("lock", signal.SIGHUP, 129),
                             ("lock", signal.SIGINT, -signal.SIGINT), ("start", signal.SIGTERM, 143),
                             ("kill", signal.SIGTERM, 143), ("git-lock", signal.SIGTERM, 143)):
        if os.path.exists(child):
            os.unlink(child)
        p = subprocess.Popen([PY311, "-I", runner, point, str(int(sig))], stdout=subprocess.DEVNULL,
                             stderr=subprocess.PIPE, text=True)
        try:
            try:
                _, err = p.communicate(timeout=20)
            except subprocess.TimeoutExpired:
                err = "прогон завис"
            pid = read_pid(child)
            gone = pid and wait_for(lambda pid=pid: not alive(pid), 5)
            check(f"{sig.name} в точке {point}: код {want}, потомок погашен, папка убрана",
                  p.returncode == want and gone and not os.listdir(TMP), (p.returncode, gone, os.listdir(TMP), err[-500:]))
        finally:
            p.kill()
            p.wait()
            if read_pid(child) and alive(read_pid(child)):
                os.kill(read_pid(child), signal.SIGKILL)
            for d in os.listdir(TMP):
                shutil.rmtree(os.path.join(TMP, d), ignore_errors=True)


def test_signal_during_restore():
    """Второй сигнал посреди восстановления ждёт под маской: все прежние обработчики на месте (metis-1724)."""
    class Second(Exception):
        pass

    def handler(num, _frame):
        seen.append(num)
        if num == signal.SIGINT:
            raise Second

    def restore(num, new):
        prev = real(num, new)
        if num == signal.SIGINT and new is handler:   # первый вернули, остальные ещё временные
            signal.raise_signal(signal.SIGINT)
        return prev
    seen, sigs = [], (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
    real, mask = signal.signal, signal.pthread_sigmask(signal.SIG_BLOCK, ())
    old = {sig: signal.getsignal(sig) for sig in sigs}
    caught, left = False, []
    try:
        for sig in sigs:
            real(sig, handler)
        try:
            with B.held_signals():
                signal.raise_signal(signal.SIGTERM)
                signal.signal = restore
        except Second:
            caught = True
        left = [sig.name for sig in sigs if signal.getsignal(sig) is not handler]
        after = signal.pthread_sigmask(signal.SIG_BLOCK, ())
    finally:
        signal.signal = real
        signal.pthread_sigmask(signal.SIG_SETMASK, mask)
        for sig in sigs:
            real(sig, old[sig])
    check("сигнал во время восстановления: все прежние обработчики на месте, маска снята", not left and after == mask,
          (left, after))
    check("сигнал под маской не потерян, первый тоже дошёл до прежнего обработчика",
          caught and seen == [signal.SIGINT, signal.SIGTERM], (caught, seen))


def test_held_stdout():
    """Потомок держит stdout и переживает команду — готовый прогон не становится таймаутом."""
    for detached in (False, True):
        code = ("import subprocess, sys; "
                f"c = subprocess.Popen(['sleep', '60'], start_new_session={detached}); "
                "print(c.pid); print(sys.stdin.read())")
        rc, out, _, sec = B.execute([PY311, "-I", "-c", code], ROOT, dict(os.environ), 20, "готово")
        pid = int((out.split() or ["0"])[0])
        check(f"потомок держит stdout (своя сессия: {detached}): код 0 и вывод на месте", rc == 0 and "готово" in out
              and sec < 15, (rc, out, sec))
        if not detached:
            check("потомок из группы команды погашен", pid and wait_for(lambda pid=pid: not alive(pid)), pid)
        elif pid and alive(pid):
            os.kill(pid, signal.SIGKILL)


def test_max_usd():
    tasks_file(ids=("one", "two", "three"))
    rc, _, err, rec, calls = bench(*RUN, "--max-usd", "0.7", mode="fix")
    budgets = [c["argv"][c["argv"].index("--max-budget-usd") + 1] for c in calls]
    check("--max-usd: после 0,8 из 0,7 третья задача не начата, код 1", rc == 1 and len(rec) == 2
          and "остановлено перед three" in err, (rc, err, rec))
    check("--max-usd: остаток уходит в claude", budgets == ["0.7000", "0.3000"], budgets)
    rc, _, err, rec, _ = bench(*RUN, "--max-usd", "5", mode="nocost")
    check("--max-usd: расход неизвестен — дальше не идёт", rc == 1 and len(rec) == 1 and "неизвестен" in err, (rc, err))
    rc, _, _, rec, _ = bench(*RUN, "--task", "two", "--max-usd", "5", mode="budget")
    check("claude упёрся в бюджет — исход budget, а не failed", rc == 1 and rec[0]["outcome"] == "budget", rec)
    rc, _, _, rec, _ = bench(*RUN, "--task", "two", "--runs", "2", mode="fix")
    check("--task и --runs: одна задача дважды", rc == 0 and [r["task"] for r in rec] == ["two", "two"], rec)


def test_report():
    rc, out, _, _, _ = bench("report")
    check("report без прогонов — код 0 и подсказка", rc == 0 and "прогонов ещё не было" in out, out)
    path = os.path.join(STATE, "bench", "results.jsonl")
    rows = [("a", "passed", 10, 0.1), ("a", "failed", 30, 0.3), ("a", "timeout", 900, None), ("b", "passed", 5, None)]
    write(path, "".join(json.dumps({"model": m, "outcome": o, "seconds": s, "usd": u, "input": 1}) + "\n"
                        for m, o, s, u in rows) + "битая строка\n")
    rc, out, err, _, _ = bench_report("--json")
    a, b = json.loads(out)
    check("report --json: таймаут вне «прошло/всего» и медианы", (a["passed"], a["total"], a["seconds"], a["other"])
          == (1, 2, 20, {"timeout": 1}) and abs(a["usd_total"] - 0.4) < 1e-9 and b["usd_total"] is None, out)
    check("report: битая строка пропущена с предупреждением", rc == 0 and "битых строк 1" in err, err)
    rc, out, _, _, _ = bench_report()
    check("report: таблица", rc == 0 and "1/2" in out and "timeout 1" in out, out)


def bench_report(*args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = B.main(["report", *args], STATE)
    return rc, out.getvalue(), err.getvalue(), None, None


def test_bad_args():
    tasks_file()
    for args in ((), ("nope",), ("run",), ("run", "--model"), ("list", "--task", "x"), (*RUN, "--runs", "0"),
                 (*RUN, "--max-usd", "nan"), (*RUN, "--max-usd", "-1"), (*RUN, "--task", "нет"),
                 ("check", "--repo", TMP), ("report", "--json=1")):
        rc, _, err, rec, calls = bench(*args)
        check(f"ошибка в команде {' '.join(args) or '—'!r}: код 2, причина, claude не зовётся",
              rc == 2 and "pantheon bench: " in err and not rec and not calls, (rc, err))
    tasks_file(ids=("one", "one"))
    check("повтор id — отказ", bench("list")[0] == 1)
    tasks_file(base="abc")
    check("короткий sha — отказ", bench("list")[0] == 1)


def test_cases():
    for text, want in (("5 из 7 прошли", (5, 7)), ("ok a\n\n3/3", (3, 3)), ("тестов: 9, не прошло: 2", (7, 9)),
                       ("ok  a\nFAIL b\nTraceback", (1, 2)), ("", (None, None))):
        check(f"случаи из вывода {text!r}", B.cases(text) == want, B.cases(text))


def test_cli():
    env = {**os.environ, "PANTHEON_HOME": os.path.join(HOME, "ai", "pantheon"), "PANTHEON_STATE": STATE}
    env.pop("PANTHEON_ROLE")
    r = subprocess.run([PY311, "-I", os.path.join(LIB, "pantheon.py"), "bench", "list"], capture_output=True, text=True,
                       env=env)
    check("pantheon bench list: 6 задач", r.returncode == 0 and len(r.stdout.splitlines()) == 6, (r.stdout, r.stderr))


test_real_set()
for fn in (test_check, test_run_passed_and_isolation, test_run_failed, test_model_name,
           test_cases_match_reference, test_limit_text, test_run_no_verdict, test_signals, test_signal_races,
           test_signal_during_restore, test_held_stdout, test_max_usd, test_report,
           test_bad_args, test_cases, test_cli):
    fn()
print(f"\n{sum(results)} из {len(results)} прошли")
sys.exit(0 if results and all(results) else 1)
