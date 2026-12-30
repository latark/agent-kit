"""Замер моделей на настоящих задачах: `pantheon bench list | check | run | report`.

Набор — bench/tasks.toml плагина: задачи из уже слитых PR agent-kit с эталоном. Поля задачи: id, title, pr, base
(коммит, от которого делали PR), head (вершина ветки PR), prompt, test (файл теста: на base падает, на head проходит),
files (что взять из head перед прогоном теста), timeout (секунды на работу модели).

  pantheon bench list [--json]
  pantheon bench check [--task ID]                  без модели: на base тест падает, на head проходит
  pantheon bench run --model <id> [--task ID] [--runs N] [--max-usd X]
  pantheon bench report [--json]                    таблица по моделям из STATE/bench/results.jsonl
  --repo ПАПКА — клон agent-kit с историей (по умолчанию репозиторий этого кода, у установленного плагина — рабочая копия)

Прогон задачи: файлы base во временной папке со свежим `git init` (ни истории, ни remote) → `claude -p` с
инструментами Read, Edit, Write, Grep, Glob, без Bash, веба, MCP, плагинов и настроек пользователя → поверх кладутся
files из head → тест. Теста PR и его решения модель не видит. Папка убирается при любом исходе, и по Ctrl+C, SIGTERM,
SIGHUP (кроме SIGKILL).

Граница изоляции теста: это не песочница. Подменены только HOME и TMPDIR и убраны переменные входа; код, написанный
моделью, идёт в тесте с правами пользователя — читает и пишет всё то же, что и он (настоящий дом виден через
pwd.getpwuid), ходит в сеть, может оставить процесс в своей сессии и напечатать поддельные строки со счётом случаев.

Перед первым прогоном задачи её тест идёт на эталоне head без модели: passed — код 0 и столько же случаев (прошло и
всего), сколько там. В записи model — из ответа claude (model_from: answer), а когда ответ модели не назвал (таймаут,
сбой) — строка --model (model_from: --model, в report со звёздочкой); model_asked — всегда строка --model.

Исход (outcome): passed и failed — вердикт теста; остальное вердиктом не считается: timeout — модель не уложилась,
limit — лимит подписки, budget — кончился --max-usd, error — claude не запустился или вернул ошибку, test-timeout —
тест завис. --max-usd проверяется перед каждой задачей, а остаток отдаётся claude как --max-budget-usd. Расход прогона
неизвестен (claude оборвали) — следующая задача с --max-usd не начинается.
Код выхода: 0 — все прогоны дали вердикт, 1 — прогон неполный или эталон не сошёлся, 2 — ошибка в команде.

Сам ничего не запускается: ни планового прохода, ни расписания. Настройки Claude Code не читает и не меняет.
Модуль самостоятельный (без pantheon.py): STATE, папку рабочей копии и команду claude передаёт вызывающий.
"""
import contextlib
import io
import json
import math
import os
import re
import shutil
import signal
import statistics
import subprocess
import sys
import tarfile
import tempfile
import time
import tomllib

HERE = os.path.dirname(os.path.realpath(__file__))
TASKS = os.path.join(os.path.dirname(HERE), "bench", "tasks.toml")
FIELDS = {"id": str, "title": str, "pr": int, "base": str, "head": str, "prompt": str, "test": str, "files": list,
          "timeout": int}
TEST_TIMEOUT = 180
VERDICTS = ("passed", "failed")
# Тексты лимита подписки и API из claude. Голое «rate limit» или «limit reached» не в счёт: «no rate limit configured»,
# «Context limit reached» и лимит субагентов набор останавливать не должны, «reached your context limit» и «hit your
# output token limit» — тоже (metis-1558): это предел одного ответа или окна, а не подписки.
LIMIT_RE = re.compile(
    r"(?:hit|reached) your [^.\n·]{0,40}?(?<!context )(?<!context window )(?<!context length )(?<!output )"
    r"(?<!output token )(?<!output tokens )\blimit\b"
    r"|\b(?:usage|session|weekly|5-hour|spend|rate|opus|sonnet|fable|haiku)(?: usage| credit)? limit (?:reached|exceeded)"
    r"|\blimit\b ?[·∙|] ?resets|\brate_limit_error\b|used your included [^.\n]{0,20}usage|out of (?:extra )?usage", re.I)
# Окружение модели и теста — белый список: переменные ролей, сессии Claude Code и git до них не доходят. Ключа API в
# списке нет: замер идёт по входу подписки.
ENV_KEEP = ("HOME", "PATH", "USER", "LOGNAME", "SHELL", "LANG", "LC_ALL", "LC_CTYPE", "TERM", "TMPDIR",
            "CLAUDE_CONFIG_DIR", "CLAUDE_CODE_OAUTH_TOKEN", "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "http_proxy",
            "https_proxy", "no_proxy", "SSL_CERT_FILE", "NODE_EXTRA_CA_CERTS")
USAGE = ("pantheon bench list [--json] | check [--task ID] | run --model <id> [--task ID] [--runs N] [--max-usd X] | "
         "report [--json]   (--repo ПАПКА — клон agent-kit с историей)")
FLAGS = {"list": {"--json"}, "check": {"--task", "--repo"},
         "run": {"--model", "--task", "--runs", "--max-usd", "--repo"}, "report": {"--json"}}


class BenchError(Exception):
    """Причина для человека; code — код выхода."""

    def __init__(self, text, code=1):
        super().__init__(text)
        self.code = code


# --- набор задач ---

def _inside(p):
    return isinstance(p, str) and p and not os.path.isabs(p) and ".." not in p.split("/")


def load_tasks():
    """Задачи набора TASKS; кривая запись — BenchError с id и полем."""
    path = TASKS
    try:
        with open(path, "rb") as fh:
            tasks = tomllib.load(fh).get("task") or []
    except (OSError, tomllib.TOMLDecodeError) as e:
        raise BenchError(f"набор задач {path} не прочитан: {e}") from None
    seen = set()
    for t in tasks:
        tid = t.get("id")
        for k, kind in FIELDS.items():
            if type(t.get(k)) is not kind or not t[k]:
                raise BenchError(f"{path}: задача {tid!r}: поле {k} — нужно непустое {kind.__name__}")
        if tid in seen:
            raise BenchError(f"{path}: id {tid!r} повторяется")
        seen.add(tid)
        for k in ("base", "head"):
            if not re.fullmatch(r"[0-9a-f]{40}", t[k]):
                raise BenchError(f"{path}: задача {tid!r}: {k} — нужен полный sha")
        if t["test"] not in t["files"] or not all(map(_inside, t["files"])):
            raise BenchError(f"{path}: задача {tid!r}: files — пути внутри репозитория, среди них сам test")
        if t["timeout"] < 0:
            raise BenchError(f"{path}: задача {tid!r}: timeout — секунды больше нуля")
    if not tasks:
        raise BenchError(f"{path}: задач нет")
    return tasks


def pick_tasks(tasks, tid):
    got = [t for t in tasks if tid in (None, t["id"])]
    if not got:
        raise BenchError(f"нет задачи «{tid}» (есть: {', '.join(t['id'] for t in tasks)})", 2)
    return got


# --- сигналы ---

@contextlib.contextmanager
def held_signals():
    """Пока идёт команда, SIGINT, SIGTERM и SIGHUP только запоминаются → список пришедших; прежний обработчик
    срабатывает на выходе, когда потомок уже погашен и собран.

    Исключение из обработчика внутри Popen.wait может прийти между взятием Popen._waitpid_lock и try: замок остаётся
    взятым, и следующий p.wait() ждёт вечно (metis-1717). Внутри Popen() оно теряет уже запущенный процесс.
    Выключенный (nohup) и системный обработчик не подменяются.

    Прежние обработчики возвращаются под маской: второй сигнал не оборвёт восстановление на середине, а достанется
    уже прежнему обработчику, когда маску снимут (metis-1724)."""
    got, old = [], {}

    def note(num, _frame):
        got.append(num)
    try:
        for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            handler = signal.getsignal(sig)
            if callable(handler):
                old[sig] = handler
                signal.signal(sig, note)
        yield got
    finally:
        mask = signal.pthread_sigmask(signal.SIG_BLOCK, old)
        try:
            for sig, handler in old.items():
                signal.signal(sig, handler)
        finally:
            try:
                signal.pthread_sigmask(signal.SIG_SETMASK, mask)   # здесь срабатывает пришедший под маской
            finally:
                if got:   # и тогда, когда его обработчик кинул исключение
                    old[got[0]](got[0], None)


# --- git и временная копия ---

def git(repo, *args, stdin=None):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    try:
        with held_signals():
            r = subprocess.run(["git", "-C", repo, *args], capture_output=True, env=env, input=stdin, timeout=300)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise BenchError(f"git {args[0]}: {e}") from None
    if r.returncode:
        raise BenchError(f"git {args[0]} в {repo}: код {r.returncode}: {r.stderr.decode(errors='replace').strip()[-300:]}")
    return r.stdout


def find_repo(given, fallback):
    """Клон с историей: --repo, иначе репозиторий этого кода, иначе рабочая копия fallback."""
    own = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
    for d in [given] if given else [own, os.path.expanduser(fallback or "")]:
        if d and os.path.exists(os.path.join(d, ".git")):
            return os.path.realpath(d)
    raise BenchError("нет клона agent-kit с историей: укажите --repo ПАПКА", 2)


def need_commits(repo, tasks):
    for t in tasks:
        for k in ("base", "head"):
            try:
                git(repo, "cat-file", "-e", t[k] + "^{commit}")
            except BenchError:
                raise BenchError(f"{t['id']}: коммита {k} {t[k][:9]} нет в {repo} — сделайте git fetch") from None


def snapshot(repo, sha, dst):
    """Файлы коммита sha в новой папке dst, репозиторий с одним коммитом: без истории и remote."""
    os.makedirs(dst)
    with tarfile.open(fileobj=io.BytesIO(git(repo, "archive", "--format=tar", sha))) as tar:
        tar.extractall(dst, filter="data")
    git(dst, "init", "-q", "--template=", "-b", "main")
    git(dst, "add", "-A", "-f")
    git(dst, "-c", "user.name=bench", "-c", "user.email=bench@example.invalid", "-c", "commit.gpgsign=false",
        "-c", "core.hooksPath=/dev/null", "commit", "-q", "-m", "исходное состояние")


def overlay(repo, sha, files, dst):
    """Файлы теста из эталона — поверх копии: и поверх того, что на их месте оставила модель."""
    for rel in files:
        data = git(repo, "show", f"{sha}:{rel}")
        p = os.path.join(dst, rel)
        if not os.path.realpath(os.path.dirname(p)).startswith(os.path.realpath(dst) + os.sep):
            raise BenchError(f"{rel}: папка в копии ведёт наружу")
        os.makedirs(os.path.dirname(p), exist_ok=True)
        if os.path.isdir(p) and not os.path.islink(p):
            shutil.rmtree(p)
        elif os.path.lexists(p):
            os.unlink(p)
        with open(p, "wb") as fh:
            fh.write(data)


@contextlib.contextmanager
def workdir():
    """Временная папка прогона; убирается при любом исходе, и по SIGTERM и SIGHUP (SIGINT — это KeyboardInterrupt)."""
    caught = (signal.SIGTERM, signal.SIGHUP)

    def stop(num, _frame):
        for sig in caught:   # повторный сигнал не должен оборвать уборку
            signal.signal(sig, signal.SIG_IGN)
        raise SystemExit(128 + num)
    old = {sig: signal.getsignal(sig) for sig in caught}
    for sig in caught:
        if old[sig] != signal.SIG_IGN:   # под nohup SIGHUP уже выключен — так и оставляем
            signal.signal(sig, stop)
    d = os.path.realpath(tempfile.mkdtemp(prefix="bench-"))
    try:
        yield d
    finally:
        shutil.rmtree(d, ignore_errors=True)
        for sig in caught:
            signal.signal(sig, old[sig])
        if os.path.exists(d):
            print(f"предупреждение · временная папка не убралась: {d}", file=sys.stderr)


# --- процессы ---

def clean_env(**extra):
    return {**{k: os.environ[k] for k in ENV_KEEP if k in os.environ}, **extra}


def execute(cmd, cwd, env, timeout, stdin=""):
    """Команда своей группой процессов → (код или None при таймауте, stdout, stderr, секунды). Группа гасится всегда.

    Ввод и вывод — через временные файлы, а не каналы: ждём конца самой команды, и потомок, который держит stdout
    (и из чужой сессии, куда killpg не достаёт), не превращает готовый прогон в таймаут. Сигнал кончает ожидание
    сразу, но его обработчик срабатывает после гашения группы (held_signals), поэтому ждём опросом, а не p.wait()."""
    t0 = time.monotonic()
    with (tempfile.TemporaryFile() as fin, tempfile.TemporaryFile() as fout, tempfile.TemporaryFile() as ferr,
          held_signals() as got):
        fin.write(stdin.encode())
        fin.seek(0)
        p = subprocess.Popen(cmd, cwd=cwd, env=env, stdin=fin, stdout=fout, stderr=ferr, start_new_session=True)
        end = time.monotonic() + timeout
        try:
            while (code := p.poll()) is None and not got and time.monotonic() < end:
                time.sleep(0.02)
        finally:
            with contextlib.suppress(OSError):
                os.killpg(p.pid, signal.SIGKILL)
            p.wait()
        out, err = "", ""
        if code is not None:
            fout.seek(0)
            ferr.seek(0)
            out, err = (f.read().decode("utf-8", errors="replace") for f in (fout, ferr))
    return code, out, err, time.monotonic() - t0


def cases(out):
    """(прошло, всего) случаев по выводу теста; не понять — (None, None)."""
    for ln in reversed(out.splitlines()):
        m = re.search(r"тестов: (\d+), не прошло: (\d+)", ln)
        if m:
            return max(0, int(m[1]) - int(m[2])), int(m[1])
        m = re.fullmatch(r"\s*(\d+)(?: из |/)(\d+)(?:\s.*)?", ln)
        if m and int(m[1]) <= int(m[2]):
            return int(m[1]), int(m[2])
    ok = len(re.findall(r"^ok\b", out, re.M))
    bad = len(re.findall(r"^FAIL\b", out, re.M))
    return (ok, ok + bad) if ok + bad else (None, None)


def run_test(task, tree, tmp):
    """Тест задачи в копии tree со своими HOME и TMPDIR → {code (None — завис), ok, total, seconds, tail}."""
    home, td = os.path.join(tmp, "home"), os.path.join(tmp, "t")
    os.makedirs(home, exist_ok=True)
    os.makedirs(td, exist_ok=True)
    env = clean_env(HOME=home, TMPDIR=td)
    for k in ("CLAUDE_CONFIG_DIR", "CLAUDE_CODE_OAUTH_TOKEN"):
        env.pop(k, None)   # в окружении теста токена нет; это не песочница (граница — в шапке файла)
    code, out, err, sec = execute([sys.executable, "-I", os.path.join(tree, task["test"])], tree, env, TEST_TIMEOUT)
    ok, total = cases(out)
    return {"code": code, "ok": ok, "total": total, "seconds": sec, "tail": (out + err).strip()[-400:]}


# --- check ---

def check(tasks, repo):
    """Эталоны набора: на base тест падает, на head проходит → число несошедшихся."""
    bad = 0
    for t in tasks:
        got = {}
        for side in ("base", "head"):
            with workdir() as tmp:
                tree = os.path.join(tmp, "repo")
                snapshot(repo, t[side], tree)
                overlay(repo, t["head"], t["files"], tree)
                got[side] = run_test(t, tree, tmp)
        good = got["base"]["code"] not in (0, None) and got["head"]["code"] == 0
        bad += not good
        print(f"{'ok  ' if good else 'FAIL'} {t['id']}: " + "; ".join(
            f"{s} — {'завис' if r['code'] is None else 'код %d' % r['code']}, случаев {_frac(r['ok'], r['total'])}, "
            f"{r['seconds']:.1f} с" for s, r in got.items()), flush=True)
        if not good:
            side = "head" if got["head"]["code"] != 0 else "base"
            print("     " + got[side]["tail"].replace("\n", "\n     "))
    return bad


# --- run ---

def parse_answer(out):
    """JSON ответа claude (объект или список событий) → dict или {}."""
    try:
        d = json.loads(out)
    except ValueError:
        return {}
    if isinstance(d, list):
        d = next((x for x in reversed(d) if isinstance(x, dict) and x.get("type") == "result"), None)
    return d if isinstance(d, dict) else {}


def judge(code, out, err):
    """Чем кончилась работа модели → (исход или None — можно проверять тестом, причина, ответ)."""
    if code is None:
        return "timeout", "модель не уложилась в срок", {}
    ans = parse_answer(out)
    if code == 0 and ans and not ans.get("is_error"):
        return None, "", ans
    text = " ".join(str(ans.get("result") or "").split()) or " ".join((err or out).split())
    why = (text or str(ans.get("subtype") or "пустой ответ"))[-300:]
    if ans.get("subtype") == "error_max_budget_usd":
        return "budget", "расход дошёл до --max-usd", ans
    if ans.get("api_error_status") == 429 or LIMIT_RE.search(text):
        return "limit", why, ans
    return "error", f"claude: код {code}: {why}", ans


def _num(x, kind=(int, float)):
    return x if isinstance(x, kind) and not isinstance(x, bool) else None


def usage_of(ans):
    u = ans.get("usage") if isinstance(ans.get("usage"), dict) else {}
    return {"input": _num(u.get("input_tokens"), int), "output": _num(u.get("output_tokens"), int),
            "cache_read": _num(u.get("cache_read_input_tokens"), int),
            "cache_write": _num(u.get("cache_creation_input_tokens"), int), "usd": _num(ans.get("total_cost_usd"))}


def model_of(ans, asked):
    """Модель из ответа claude (ключи modelUsage) или "". Ключей несколько (служебные вызовы другой моделью) — из тех,
    чьё имя содержит asked, а если таких нет, из всех берётся давший больше всего токенов вывода."""
    used = ans.get("modelUsage") if isinstance(ans.get("modelUsage"), dict) else {}
    names = [k for k in used if asked in k] or list(used)

    def output(k):
        return (_num(used[k].get("outputTokens")) if isinstance(used[k], dict) else None) or 0
    return max(names, key=output, default="")


def reference(task, repo):
    """Тест задачи на эталоне head, без модели → результат run_test; не прошёл — BenchError."""
    with workdir() as tmp:
        tree = os.path.join(tmp, "repo")
        snapshot(repo, task["head"], tree)
        overlay(repo, task["head"], task["files"], tree)
        ref = run_test(task, tree, tmp)
    if ref["code"] != 0:
        raise BenchError(f"{task['id']}: тест на эталоне head не прошёл — проверьте pantheon bench check")
    return ref


def run_one(task, repo, exe, model, budget, launch, ref):
    """Один прогон задачи моделью → запись results.jsonl. ref — результат reference() для сверки числа случаев."""
    rec = {"time": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "task": task["id"]}
    test = {"code": None, "ok": None, "total": None}
    with workdir() as tmp:
        tree = os.path.join(tmp, "repo")
        snapshot(repo, task["base"], tree)
        try:
            code, out, err, sec = execute(launch(exe, model, budget), tree, clean_env(), task["timeout"], task["prompt"])
        except OSError as e:
            raise BenchError(f"claude не запустился: {e}") from None
        outcome, why, ans = judge(code, out, err)
        if outcome is None:
            overlay(repo, task["head"], task["files"], tree)
            test = run_test(task, tree, tmp)
            outcome = {None: "test-timeout", 0: "passed"}.get(test["code"], "failed")
            why = "" if outcome == "passed" else test["tail"]
            if outcome == "passed" and (test["ok"], test["total"]) != (ref["ok"], ref["total"]):
                outcome = "failed"
                why = f"код теста 0, но случаев {_frac(test['ok'], test['total'])}, а на эталоне {_frac(ref['ok'], ref['total'])}"
    rec |= model_fields(model, model_of(ans, model))
    return rec | {"outcome": outcome, "passed": outcome == "passed", "cases_ok": test["ok"], "cases_total": test["total"],
                  "seconds": round(sec, 1), **usage_of(ans), "exit": code, "test_exit": test["code"], "why": why}


def model_fields(asked, answered=""):
    """Имя модели в записи — всегда из --model: таймаут ответа не даёт, и при --model opus он шёл бы отдельной строкой
    от успехов под полным именем (metis-1558). Имя из ответа claude — в model_answered."""
    return {"model": asked, "model_asked": asked, "model_answered": answered,
            "model_from": "answer" if answered else "--model"}


def no_reference(task, model, error):
    """Запись прогона, до модели не дошедшего: эталон задачи не прошёл."""
    return {"time": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "task": task["id"], **model_fields(model), "outcome": "error",
            "passed": False, "why": str(error)}


def reference_or_error(task, repo):
    try:
        return reference(task, repo)
    except BenchError as e:   # один сломанный эталон набор не обрывает (metis-1558)
        return e


def results_path(state):
    return os.path.join(state, "bench", "results.jsonl")


def save(state, rec):
    p = results_path(state)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, ensure_ascii=False) + "\n")


def run(tasks, repo, state, model, launch, runs=1, max_usd=None):
    """Прогоны набора → причина, почему прогон неполный, или ""."""
    exe = shutil.which("claude") or os.path.expanduser("~/.local/bin/claude")
    if not os.access(exe, os.X_OK):
        raise BenchError("claude не найден на PATH")
    plan = [t for _ in range(runs) for t in tasks]
    left, lost, refs = max_usd, 0, {}
    for i, t in enumerate(plan):
        if left is not None and left < 0.0001:   # меньше — --max-budget-usd округлился бы до нуля
            return f"остановлено перед {t['id']}: расход дошёл до --max-usd {max_usd:g}; сделано {i} из {len(plan)}"
        if t["id"] not in refs:   # до вызова модели: сломанный эталон не тратит лимит
            refs[t["id"]] = reference_or_error(t, repo)
        if isinstance(refs[t["id"]], BenchError):
            save(state, no_reference(t, model, refs[t["id"]]))
            lost += 1
            print(f"{'error':<8} {t['id']}: {refs[t['id']]}", flush=True)
            continue
        rec = run_one(t, repo, exe, model, left, launch, refs[t["id"]])
        save(state, rec)
        print(f"{rec['outcome']:<8} {t['id']}: случаев {_frac(rec['cases_ok'], rec['cases_total'])}, {rec['seconds']} с, "
              f"токены вход {_n(rec['input'])} выход {_n(rec['output'])} кэш {_n(rec['cache_read'])}, {_usd(rec['usd'])}",
              flush=True)
        if rec["outcome"] not in VERDICTS:
            lost += 1
            print("     " + rec["why"].replace("\n", "\n     "))
        if rec["outcome"] == "limit":   # следующие задачи упрутся в тот же лимит
            return f"лимит подписки: сделано {i} из {len(plan)}"
        if left is not None:
            if rec["usd"] is None and i + 1 < len(plan):
                return f"остановлено: расход {t['id']} неизвестен, --max-usd не проверить; сделано {i + 1} из {len(plan)}"
            left -= rec["usd"] or 0
    return f"без вердикта теста прогонов: {lost} из {len(plan)}" if lost else ""


# --- report ---

def read_results(state):
    out, bad = [], 0
    try:
        with open(results_path(state), encoding="utf-8", errors="replace") as fh:
            for ln in filter(str.strip, fh):
                try:
                    r = json.loads(ln)
                    # записи до metis-1558 держали в model имя из ответа: сводим по model_asked и их
                    answered = r.get("model_answered") or (r["model"] if r.get("model_from") == "answer" else "")
                    out.append({"model": str(r.get("model_asked") or r["model"]), "outcome": str(r["outcome"]),
                                "answered": str(answered),
                                "unconfirmed": r.get("model_from") != "answer", **{
                        k: _num(r.get(k)) for k in ("seconds", "input", "output", "cache_read", "cache_write", "usd")}})
                except (ValueError, KeyError, TypeError, AttributeError):
                    bad += 1
    except FileNotFoundError:
        pass
    if bad:
        print(f"предупреждение · {results_path(state)}: битых строк {bad} — пропущены", file=sys.stderr)
    return out


def _median(rows, key):
    vals = [r[key] for r in rows if r[key] is not None]
    return statistics.median(vals) if vals else None


def summary(rows):
    """По моделям: прошло и всего — только вердикты теста; медианы на прогон — по ним же; usd_total — весь расход."""
    out = []
    for model in sorted({r["model"] for r in rows}):
        mine = [r for r in rows if r["model"] == model]
        v = [r for r in mine if r["outcome"] in VERDICTS]
        costs = [r["usd"] for r in mine if r["usd"] is not None]
        other = {}
        for r in mine:
            if r["outcome"] not in VERDICTS:
                other[r["outcome"]] = other.get(r["outcome"], 0) + 1
        names = sorted({r.get("answered") for r in mine} - {None, "", model})
        out.append({"model": model, "answered": names, "passed": sum(r["outcome"] == "passed" for r in v), "total": len(v), "other": other,
                    "unconfirmed": sum(r["unconfirmed"] for r in mine),
                    **{k: _median(v, k) for k in ("seconds", "input", "output", "cache_read", "cache_write", "usd")},
                    "usd_total": round(sum(costs), 4) if costs else None})
    return out


def _n(x):
    return "—" if x is None else f"{x:.0f}"


def _usd(x):
    return "$ —" if x is None else f"${x:.3f}"


def _frac(a, b):
    return "—" if b is None else f"{a}/{b}"


def report(rows):
    head = ["модель", "прошло", "время, с", "вход", "выход", "кэш чт.", "кэш зап.", "$ за прогон", "$ всего", "без вердикта"]
    rows_by_model = summary(rows)
    table = [head] + [[s["model"] + (f" → {', '.join(s['answered'])}" if s["answered"] else "")
                       + (" *" if s["unconfirmed"] else ""), f"{s['passed']}/{s['total']}", _n(s["seconds"]), _n(s["input"]), _n(s["output"]),
                       _n(s["cache_read"]), _n(s["cache_write"]), _usd(s["usd"]), _usd(s["usd_total"]),
                       ", ".join(f"{k} {n}" for k, n in sorted(s["other"].items())) or "—"] for s in rows_by_model]
    wide = [max(len(r[i]) for r in table) for i in range(len(head))]
    for r in table:
        print("  ".join(c.ljust(w) for c, w in zip(r, wide)).rstrip())
    print("время, токены и $ за прогон — медианы по прогонам с вердиктом теста")
    if any(s["unconfirmed"] for s in rows_by_model):
        print("* — у части прогонов ответ claude модели не назвал: имя только из --model")


# --- команда ---

def parse(rest):
    """Аргументы → (подкоманда, {флаг: значение}); ошибка — BenchError с кодом 2."""
    if not rest or rest[0] not in FLAGS:
        raise BenchError(USAGE, 2)
    sub, opts, i = rest[0], {}, 1
    while i < len(rest):
        flag, eq, val = rest[i].partition("=")
        if flag not in FLAGS[sub] or flag in opts:
            raise BenchError(f"bench {sub}: лишнее «{rest[i]}»\n{USAGE}", 2)
        if flag == "--json" and not eq:
            opts[flag] = True
        else:
            if not eq:
                i += 1
                val = rest[i] if i < len(rest) else ""
            if not val or val.startswith("--") or flag == "--json":
                raise BenchError(f"bench {sub}: {flag} — неверное значение", 2)
            opts[flag] = val
        i += 1
    return sub, opts


def positive(opts, flag, kind, default):
    if flag not in opts:
        return default
    try:
        x = kind(opts[flag])
    except ValueError:
        x = 0
    if not (x > 0 and math.isfinite(x)):
        raise BenchError(f"{flag}: нужно число больше нуля, а не «{opts[flag]}»", 2)
    return x


def command(rest, state, fallback, launch):
    sub, opts = parse(rest)
    if sub == "report":
        rows = read_results(state)
        if "--json" in opts:
            print(json.dumps(summary(rows), ensure_ascii=False, indent=1))
        elif rows:
            report(rows)
        else:
            print("прогонов ещё не было: pantheon bench run --model <id>")
        return 0
    tasks = load_tasks()
    if sub == "list":
        if "--json" in opts:
            print(json.dumps(tasks, ensure_ascii=False, indent=1))
        else:
            for t in tasks:
                print(f"{t['id']}\tPR #{t['pr']}\t{t['title']}")
        return 0
    if sub == "run" and "--model" not in opts:
        raise BenchError("bench run: нужен --model <id>", 2)
    runs, cap = positive(opts, "--runs", int, 1), positive(opts, "--max-usd", float, None)
    tasks = pick_tasks(tasks, opts.get("--task"))
    repo = find_repo(opts.get("--repo"), fallback)
    need_commits(repo, tasks)
    if sub == "check":
        bad = check(tasks, repo)
        why = f"эталон не сошёлся: {bad} из {len(tasks)}" if bad else ""
    else:
        why = run(tasks, repo, state, opts["--model"], launch, runs, cap)
    if why:
        raise BenchError(why)
    return 0


def main(rest, state, fallback="", launch=None):
    """launch(exe, model, budget) → команда claude: флаги запуска собирает только pantheon.py (bench_launch)."""
    try:
        return command(rest, state, fallback, launch)
    except BenchError as e:
        sys.stdout.flush()
        print(f"pantheon bench: {e}", file=sys.stderr)
        return e.code
