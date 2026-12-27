#!/usr/bin/env python3
"""pantheon review (запор слияния guard 0.5.4): test — только в чистом дереве git, без оболочки, после неё
HEAD и дерево те же, выход с её кодом и SHA; accept|reject|talos — проверка формата, код 0, у accept — перечень
проверенного Б6 (guard 0.5.6); status — журнал с перечнем.
Сама команда в журнал не пишет. Временный HOME, PANTHEON_HOME и PANTHEON_STATE; всё убирается в конце."""
import json
import os
import pwd
import shutil
import subprocess
import sys
import tempfile
# Все временные папки файла — внутри одной корневой, её убирает atexit при любом исходе (успех, провал, исключение,
# выход из подпроцесса); TMPDIR — для подпроцессов, которые тоже создают временные папки (как в 9587c02).
import atexit as _atexit
_ROOT = tempfile.mkdtemp(prefix="review-root-")
tempfile.tempdir = _ROOT
os.environ["TMPDIR"] = _ROOT
_atexit.register(shutil.rmtree, _ROOT, True)

LIB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lib", "pantheon.py")
RUN_PY = os.path.join(os.path.dirname(LIB), "run.py")  # загрузчик, как bin/pantheon: .pyc (metis-0544)
SHA = "a" * 40
# полный набор agent-kit (merge.FULL_TESTS) и запись одного ruff (metis-1115): тестами считается только первый (metis-1676)
FULL_CMD = ("heavy python3.14 -I plugins/pantheon/scripts/run-tests.py -j 3 plugins/guard plugins/pantheon "
            "plugins/project-tools")
RUFF_CMD = "pantheon review test -- uvx ruff@0.17.3 check ."
results = []


def check(name, cond, detail=""):
    results.append(bool(cond))
    print(("ok   " if cond else "FAIL ") + name + ("" if cond or not detail else f"  [{detail}]"))


def main():
    tmp = os.path.realpath(tempfile.mkdtemp(prefix="review-test-"))
    try:
        run_all(tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print(f"{sum(results)} из {len(results)} прошли")
    return 0 if all(results) else 1


def budget_checks(pantheon, git, repo):
    # metis-0513: бюджет под предел вызова Bash (600 с): ожидание места heavy и сами тесты не дольше бюджета
    show = ["review", "test", "--", "sh", "-c", "echo HWM=${HEAVY_WAIT_MAX-unset}"]
    r = pantheon(*show, cwd=repo)
    check("test — heavy ждёт места не дольше бюджета (по умолчанию 570 с)", "HWM=570" in r.stdout, r.stdout)
    r = pantheon(*show, cwd=repo, extra={"PANTHEON_REVIEW_TEST_BUDGET": "100", "HEAVY_WAIT_MAX": "900"})
    check("test — свой HEAVY_WAIT_MAX больше бюджета урезается до бюджета", "HWM=100" in r.stdout, r.stdout)
    r = pantheon(*show, cwd=repo, extra={"PANTHEON_REVIEW_TEST_BUDGET": "100", "HEAVY_WAIT_MAX": "50"})
    check("test — свой HEAVY_WAIT_MAX меньше бюджета остаётся", "HWM=50" in r.stdout, r.stdout)
    r = pantheon(*show, cwd=repo, extra={"PANTHEON_REVIEW_TEST_BUDGET": "0"})
    check("test — бюджет 0: без ограничения, HEAVY_WAIT_MAX не ставится", "HWM=unset" in r.stdout, r.stdout)
    # metis-1174: запасной путь «только CI» — HEAVY_LOCAL_TESTS=1 только команде набора шлюза (FULL_TESTS или узкий
    # вариант --affected --base); подставной heavy печатает, что получил
    fbin = os.path.join(os.path.dirname(repo), "fakeheavy")
    os.makedirs(fbin, exist_ok=True)
    with open(os.path.join(fbin, "heavy"), "w") as fh:
        fh.write("#!/bin/sh\necho HLT=${HEAVY_LOCAL_TESTS-unset}\n")
    os.chmod(os.path.join(fbin, "heavy"), 0o755)
    fx = {"PATH": fbin + os.pathsep + os.environ.get("PATH", "/usr/bin:/bin"), "HEAVY_LOCAL_TESTS": "1"}
    full = ["heavy", "python3.14", "-I", "plugins/pantheon/scripts/run-tests.py", "-j", "3", "plugins/guard",
            "plugins/pantheon", "plugins/project-tools"]
    r = pantheon("review", "test", "--", *full, cwd=repo, extra=fx)
    check("test — полный набор шлюза: HEAVY_LOCAL_TESTS=1", "HLT=1" in r.stdout, r.stdout + r.stderr)
    r = pantheon("review", "test", "--", *full[:6], "--affected", "--base", "origin/main", *full[6:], cwd=repo, extra=fx)
    check("test — узкий вариант (--affected --base): HEAVY_LOCAL_TESTS=1", "HLT=1" in r.stdout, r.stdout + r.stderr)
    for name, cmd in (("другая команда тестов", ["heavy", "python3.14", "-I", "plugins/x/tests/test_a.py"]),
                      ("набор с лишним ключом", [*full, "--only", "a"]),
                      ("не heavy", ["sh", "-c", "echo HLT=${HEAVY_LOCAL_TESTS-unset}"])):
        r = pantheon("review", "test", "--", *cmd, cwd=repo, extra=fx)
        check(f"test — {name}: HEAVY_LOCAL_TESTS не ставится и чужая снимается", "HLT=unset" in r.stdout,
              r.stdout + r.stderr)
    # metis-1279: git review delta идёт мимо песочницы — _review_git зовёт git с защитой, как outside.GIT_SAFE
    gdir = os.path.join(os.path.dirname(repo), "fakegit")
    os.makedirs(gdir, exist_ok=True)
    glog = os.path.join(gdir, "argv.log")
    with open(os.path.join(gdir, "git"), "w") as fh:
        fh.write(f'#!/bin/sh\necho "$@" >> "{glog}"\nexit 1\n')
    os.chmod(os.path.join(gdir, "git"), 0o755)
    pantheon("review", "test", "--", "true", cwd=repo,
             extra={"PATH": gdir + os.pathsep + os.environ.get("PATH", "/usr/bin:/bin")})
    seen = open(glog).read().splitlines() if os.path.exists(glog) else []
    need = ("--no-replace-objects", "core.fsmonitor=false", "core.hooksPath=/dev/null", "protocol.allow=never")
    check("_review_git: каждый вызов git с защитой GIT_SAFE (--no-replace-objects, fsmonitor, hooksPath, protocol)",
          bool(seen) and all(all(n in ln for n in need) for ln in seen), "\n".join(seen))
    head = git("rev-parse", "HEAD", cwd=repo).stdout.strip()
    r = pantheon("review", "test", "--", "sleep", "60", cwd=repo, extra={"PANTHEON_REVIEW_TEST_BUDGET": "1"})
    check("test — команда дольше бюджета: остановлена, код 75, причина и совет в stderr, SHA не печатается",
          r.returncode == 75 and "не уложилась в 1 с" in r.stderr and "outside test" in r.stderr
          and head not in r.stdout, (r.returncode, r.stderr, r.stdout))
    r = pantheon("review", "test", "--", "true", cwd=repo, extra={"PANTHEON_REVIEW_TEST_BUDGET": "1"})
    head = git("rev-parse", "HEAD", cwd=repo).stdout.strip()  # прежние проверки сдвигали HEAD
    check("test — команда в бюджете: код 0 и SHA, как раньше", r.returncode == 0 and head in r.stdout, r.stderr)
    # metis-0644: форму вызова команда не видит — одной строкой на каждом прогоне, и зелёном, и красном
    for cmd, rc in (("true", 0), ("false", 1)):
        r = pantheon("review", "test", "--", cmd, cwd=repo)
        line = [ln for ln in r.stdout.splitlines() if "форму вызова команда не видит" in ln]
        check(f"test ({cmd}): строка о верной форме вызова — простой командой не в фоне, без cd, && и |",
              r.returncode == rc and len(line) == 1 and all(x in line[0] for x in (
                  "`pantheon review test -- <команда>`", "не в фоне", "`cd … &&`", "`|`")), r.stdout + r.stderr)
    r = pantheon("review", cwd=repo)
    check("review без аргументов: справка называет форму записи тестов", "не в фоне" in r.stderr, r.stderr)


FAKE_GH = """#!/bin/sh
d="$FAKE_GH_DIR"
if [ "$1" = "pr" ] && [ "$2" = "view" ]; then
  [ -f "$d/view.json" ] && exec cat "$d/view.json"
  exit 1
fi
if [ "$1" = "api" ]; then
  case "$2" in
    *"/actions/runs?"*) [ -f "$d/runs.json" ] && exec cat "$d/runs.json"; exit 1;;
    *"/check-runs?"*) [ -f "$d/checks.json" ] && exec cat "$d/checks.json"; exit 1;;
  esac
  [ -f "$d/behind" ] && exec cat "$d/behind"
  exit 1
fi
exit 1
"""
# обязательные проверки agent-kit (metis-0633): tests/affected и check-traces/traces
GREEN = [{"name": n, "workflowName": w, "status": "COMPLETED", "conclusion": "SUCCESS"}
         for w, n in (("tests", "affected"), ("check-traces", "traces"))]
RED = [dict(GREEN[0], conclusion="FAILURE"), GREEN[1]]


def _opt(name, conclusion="FAILURE", status="COMPLETED"):
    return {"name": name, "workflowName": "tests", "status": status, "conclusion": conclusion}


def _gh_runs(fake, head, rollup):
    """Ответы CI_RUNS_API по тому же rollup: запуск Actions от pull_request на head этого PR (metis-1194)."""
    runs = [{"name": c["workflowName"], "event": "pull_request", "head_sha": head, "check_suite_id": i,
             "pull_requests": [{"number": 17}]} for i, c in enumerate(rollup)]
    checks = [{"name": c["name"], "status": c["status"].lower(), "conclusion": c["conclusion"].lower() or None,
               "head_sha": head, "check_suite": {"id": i}, "id": 100 + i, "output": {"annotations_count": 0}}
              for i, c in enumerate(rollup)]
    for name, key, got in (("runs.json", "workflow_runs", runs), ("checks.json", "check_runs", checks)):
        with open(os.path.join(fake, name), "w") as fh:
            json.dump({"total_count": len(got), key: got}, fh)


def _rec(kind, sha, repo="latark/agent-kit", pr=17, aid="ag000001", sid="se000001", who="argus"):
    by = {"agent_type": who, "agent_id": aid, "session_id": sid} if kind != "tests" else {"agent_type": "pantheon-outside"}
    return {"v": 1, "kind": kind, "repo": [repo], "pr": pr, "sha": sha, "by": by, "time": "2026-11-12T10:00:00",
            **({"cmd": FULL_CMD} if kind == "tests" else {})}


def _gh_state(fake, journal, head, recs, rollup=GREEN, behind=None):
    with open(os.path.join(fake, "view.json"), "w") as fh:
        json.dump({"headRefOid": head, "baseRefName": "main", "statusCheckRollup": rollup}, fh)
    _gh_runs(fake, head, rollup)
    with open(journal, "w") as fh:
        fh.writelines(json.dumps(r) + "\n" for r in recs)
    path = os.path.join(fake, "behind")
    if behind is None:
        if os.path.exists(path):
            os.remove(path)
    else:
        with open(path, "w") as fh:
            fh.write(behind + "\n")


def _fake_gh(tmp, env):
    """Поддельный gh первым в PATH (настоящий не зовётся): pr view — view.json, api — behind (metis-0669, 0784)."""
    fake = os.path.join(tmp, "fakegh")
    os.makedirs(fake)
    with open(os.path.join(fake, "gh"), "w") as fh:
        fh.write(FAKE_GH)
    os.chmod(os.path.join(fake, "gh"), 0o755)
    env.update(PATH=fake + ":" + env["PATH"], FAKE_GH_DIR=fake)
    return fake


def _seed_tests(state):
    """metis-0669: «принять» — только на head с записью тестов шлюза или зелёным CI; журнал с записью tests на SHA."""
    journal = os.path.join(state, "merge-gate", "records.jsonl")
    os.makedirs(os.path.dirname(journal))
    seeded = json.dumps(_rec("tests", SHA)) + "\n"
    with open(journal, "w") as fh:
        fh.write(seeded)
    return journal, seeded


def ready_checks(pantheon, journal, raw, fake, cl):
    """metis-0669: accept — только на head с записью tests шлюза (этого репозитория) или зелёным CI на head PR."""
    S2 = "b" * 40
    with open(journal) as fh:
        check("сама команда журнал не пишет", fh.read() == raw)
    seeded = [json.loads(raw)]

    def acc(name="latark/agent-kit"):
        return pantheon("review", "accept", name, "17", S2, *cl)

    r = acc()
    check("accept: записи тестов нет, gh не ответил — код 1, «не записано», CI не проверить",
          r.returncode == 1 and "не записано" in r.stderr and "gh pr view не ответил (код " in r.stderr, r.stderr)
    _gh_state(fake, journal, S2, seeded)
    r = acc()
    check("accept: записи нет, CI на head зелёный — код 0", r.returncode == 0 and "хуком guard" in r.stdout, r.stderr)
    # metis-1194: необязательные (tests/full, её части matrix, revert-check) не мешают — судим как шлюз слияния
    for extra, warn, why in (
            (_opt("full"), True, "tests/full красная"), (_opt("revert-check"), True, "revert-check красная"),
            (_opt("full-shard (1/3)"), True, "часть matrix красная"),
            (_opt("full", "", "IN_PROGRESS"), False, "tests/full идёт")):
        _gh_state(fake, journal, S2, seeded, rollup=GREEN + [extra])
        r = acc()
        check(f"accept: записи нет, обязательные зелёные, {why} — код 0" + (", предупреждение" if warn else ""),
              r.returncode == 0 and "хуком guard" in r.stdout
              and (f"необязательная проверка GitHub tests/{extra['name']} красная" in r.stdout) is warn,
              r.stdout + r.stderr)
    _gh_state(fake, journal, S2, seeded)
    os.remove(os.path.join(fake, "runs.json"))
    r = acc()
    check("accept: rollup зелёный, а запуски Actions не получены — код 1", r.returncode == 1
          and "запуски Actions на head PR не получены" in r.stderr, r.stderr)
    for rollup, why in ((RED, "красный"), ([dict(GREEN[0], status="IN_PROGRESS", conclusion=""), GREEN[1]], "идёт"),
                        (GREEN[:1], "без одной обязательной"), ([*GREEN, _opt("lint")], "с красной вне списков"),
                        ([], "проверок нет")):
        _gh_state(fake, journal, S2, seeded, rollup=rollup)
        r = acc()
        check(f"accept: записи нет, CI {why} — код 1, «CI не зелёный», совет outside test (не git — полный набор)",
              r.returncode == 1 and "CI не зелёный" in r.stderr and "`pantheon outside test --wait 590`" in r.stderr
              and "--affected" not in r.stderr, r.stderr)
        last = (r.stderr.strip().splitlines() or [""])[-1]
        check(f"accept: CI {why} — последняя строка называет причину, а не команду (metis-1629)",
              "CI не зелёный" in last and "outside test" not in last, r.stderr)
    _gh_state(fake, journal, "c" * 40, seeded)
    r = acc()
    check("accept: у PR другой head — код 1, «на старом коммите»", r.returncode == 1 and "старом коммите" in r.stderr,
          r.stderr)
    _gh_state(fake, journal, S2, seeded + [_rec("tests", S2, repo="latark/other")], rollup=RED)
    r = acc()
    check("accept: запись tests на том же SHA другого репозитория не в счёт — код 1", r.returncode == 1, r.stderr)
    r = pantheon("review", "reject", "latark/agent-kit", "17", S2)
    check("reject — без условия тестов: код 0 и при красном CI", r.returncode == 0, r.stderr)
    _gh_state(fake, journal, S2, seeded + [_rec("tests", S2)], rollup=RED)
    r = acc()
    check("accept: запись tests на head есть — код 0 и при красном CI (запасной путь)", r.returncode == 0, r.stderr)
    ruff_checks(acc, journal, seeded, fake, S2)
    _gh_state(fake, journal, S2, seeded)
    os.remove(os.path.join(fake, "view.json"))


def ruff_checks(acc, journal, seeded, fake, head):
    """metis-1676: у agent-kit (есть в FULL_TESTS) запись одного ruff не заменяет CI; узкая и полная — заменяют."""
    ruff = dict(_rec("tests", head), cmd=RUFF_CMD)
    narrow = dict(_rec("tests", head), cmd=f"{FULL_CMD} --affected --base {'d' * 40}", files=["pantheon/test_a.py"],
                  map="e" * 64)
    running = [dict(GREEN[0], status="IN_PROGRESS", conclusion=""), GREEN[1]]
    for rollup, why in ((RED, "красный"), (running, "идёт")):
        _gh_state(fake, journal, head, seeded + [ruff], rollup=rollup)
        r = acc()
        last = (r.stderr.strip().splitlines() or [""])[-1]
        check(f"accept: только ruff, CI {why} — код 1, в последней строке «запись … не тестовая» и CI (metis-1676)",
              r.returncode == 1 and "не тестовая" in last and "CI не зелёный" in last, r.stdout + r.stderr)
        for name, rec in (("полная", _rec("tests", head)), ("узкая", narrow)):
            _gh_state(fake, journal, head, seeded + [ruff, rec], rollup=rollup)
            r = acc()
            check(f"accept: {name} запись тестов рядом с ruff, CI {why} — код 0", r.returncode == 0, r.stderr)
    _gh_state(fake, journal, head, seeded + [ruff])
    r = acc()
    check("accept: только ruff, обязательная CI зелёная — код 0", r.returncode == 0, r.stderr)
    _gh_state(fake, journal, head, seeded + [ruff])
    os.remove(os.path.join(fake, "view.json"))
    r = acc()
    check("accept: только ruff, gh не ответил — код 1, «не тестовая»", r.returncode == 1
          and "не тестовая" in r.stderr and "gh pr view не ответил" in r.stderr, r.stderr)
    with open(journal, "w") as fh:
        fh.write(json.dumps(dict(_rec("tests", head, repo="latark/sessync"), cmd=RUFF_CMD)) + "\n")
    r = acc("latark/sessync")
    check("accept: репозиторий без строки в FULL_TESTS — любая запись годится, как раньше", r.returncode == 0, r.stderr)


def delta_checks(pantheon, git, repo, journal, fake):
    """metis-0784, 0669: `pantheon review delta` — дельта-круг от прошлого head с вердиктом argus или полный."""
    def commit(name, body):
        p = os.path.join(repo, name)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as fh:
            fh.write(body)
        git("add", name, cwd=repo)
        git("commit", "-q", "-m", name, cwd=repo)
        return git("rev-parse", "HEAD", cwd=repo).stdout.strip()

    with open(os.path.join(repo, ".pantheon-verify"), "w") as fh:
        fh.write("heavy python3.14 -I plugins/pantheon/scripts/run-tests.py plugins/guard\n")
    prev = commit("x.py", "a\n")
    small = commit("x.py", "a\nb\n")
    core = commit("plugins/guard/x.py", "x\n")
    build = commit("plugins/pantheon/lib/pantheon.py", "x\n")
    big = commit("y.py", "".join(f"{i}\n" for i in range(201)))
    git("mv", "y.py", "z.py", cwd=repo)
    git("commit", "-q", "-m", "mv", cwd=repo)
    moved = git("rev-parse", "HEAD", cwd=repo).stdout.strip()

    def delta(*recs, head=small, **kw):
        _gh_state(fake, journal, head, list(recs), **kw)
        return pantheon("review", "delta", "latark/agent-kit", "17", cwd=repo)

    r = delta(_rec("accept", prev), _rec("tests", prev))
    check("delta: мелкая правка поверх проверенного head — дельта-круг, тесты --base прошлого head, код 0",
          r.returncode == 0 and f"круг: дельта {prev[:12]}..{small[:12]} (1 строк" in r.stdout
          and f"--affected --base {prev} --wait" in r.stdout and "готов к argus" in r.stdout, r.stdout + r.stderr)
    # metis-1094: подсказка называет условия delta_carry — и случай вернувшего, которого не продолжили
    check("delta: в тексте все условия переноса (delta_carry)", all(x in r.stdout for x in (
        f"не меньше 2 argus, смотревших сам {prev[:12]}, последним вердиктом дали «принять»",
        f"хотя бы одно последнее «принять» — на {small[:12]}",
        f"каждый argus, вернувший {prev[:12]}, сам позже дал «принять» на {small[:12]}",
        f"вернувшего не продолжили — переноса нет, нужны 2 новых «принять» на {small[:12]}")), r.stdout)
    r = delta(_rec("accept", prev))
    check("delta: записи тестов на прошлом head нет — --affected без --base", r.returncode == 0
          and "круг: дельта" in r.stdout and "--base" not in r.stdout, r.stdout + r.stderr)
    ruff = dict(_rec("tests", prev), cmd=RUFF_CMD)
    r = delta(_rec("accept", prev), ruff)
    check("delta: на прошлом head только ruff — --affected без --base (metis-1676)", r.returncode == 0
          and "круг: дельта" in r.stdout and "--base" not in r.stdout, r.stdout + r.stderr)
    narrow = dict(ruff, cmd=f"{FULL_CMD} --affected --base {'d' * 40}", files=["pantheon/test_a.py"], map="e" * 64)
    r = delta(_rec("accept", prev), ruff, narrow)
    check("delta: узкая запись на прошлом head рядом с ruff — --base прошлого head (metis-1676)",
          f"--affected --base {prev} --wait" in r.stdout, r.stdout + r.stderr)
    r = delta(_rec("accept", prev), _rec("tests", prev, repo="latark/other"))
    check("delta: запись тестов прошлого head другого репозитория — без --base", "--base" not in r.stdout, r.stdout)
    r = delta(_rec("accept", prev), _rec("tests", prev), rollup=RED)
    check("delta: CI красный и записи на head нет — код 1, «не готов к argus»", r.returncode == 1
          and "круг: дельта" in r.stdout and "не готов к argus" in r.stderr and "CI не зелёный" in r.stderr,
          r.stdout + r.stderr)
    r = delta(_rec("accept", prev), _rec("tests", prev), _rec("tests", small), rollup=RED)
    check("delta: CI красный, запись tests на head есть — код 0", r.returncode == 0, r.stdout + r.stderr)
    aid, sid = "ab12cd34" + "0" * 24, "se12ab34" + "0" * 28
    r = delta(_rec("reject", prev, aid=aid, sid=sid), _rec("accept", prev))
    check("delta: вернувший argus — строка с `pantheon review report` его пары", r.returncode == 0
          and f"вернул: ab12cd34/se12ab34 на {prev[:12]}" in r.stdout
          and "pantheon review report latark/agent-kit 17 ab12cd34/se12ab34" in r.stdout, r.stdout + r.stderr)
    r = delta(_rec("accept", small), _rec("tests", small), head=core, behind="0")
    check("delta: правка ядра — полный круг; base свежий — код 0; тестам дельта годна (--base)", r.returncode == 0
          and f"круг: полный на {core[:12]}" in r.stdout and "ядро" in r.stdout and f"--base {small}" in r.stdout,
          r.stdout + r.stderr)
    r = delta(_rec("accept", core), head=build, behind="0")
    check("delta: правка сборки окон (pantheon.py) — полный круг", "круг: полный" in r.stdout, r.stdout)
    r = delta(_rec("accept", small), head=core, behind="3")
    check("delta: полный круг, head отстаёт от base — код 1, «rebase на свежий main»", r.returncode == 1
          and "отстаёт на 3" in r.stdout and "rebase на свежий main" in r.stderr, r.stdout + r.stderr)
    r = delta(_rec("accept", small), head=core)
    check("delta: полный круг, свежесть base не проверить (gh) — код 1", r.returncode == 1
          and "свежесть main не проверить" in r.stdout, r.stdout + r.stderr)
    r = delta(_rec("accept", build), _rec("tests", build), head=big, behind="0")
    check("delta: правка длиннее 200 строк — полный круг, тестам тоже не дельта (без --base)",
          "дельта 201 строк" in r.stdout and "круг: полный" in r.stdout and "--base" not in r.stdout, r.stdout)
    r = delta(_rec("accept", big), _rec("tests", big), head=moved, behind="0")
    check("delta: переименование (Д1 argus #420) — полный круг, тестам тоже не дельта (без --base)",
          "переименование" in r.stdout and "круг: полный" in r.stdout and "--base" not in r.stdout, r.stdout)
    os.rename(os.path.join(repo, ".pantheon-verify"), os.path.join(repo, ".pantheon-verify.off"))
    r = delta(_rec("accept", prev), _rec("tests", prev))
    check("delta: в .pantheon-verify нет run-tests.py — совет полного набора, без --affected (Д2 argus #420)",
          "`pantheon outside test --wait 590`" in r.stdout and "--affected" not in r.stdout, r.stdout + r.stderr)
    os.rename(os.path.join(repo, ".pantheon-verify.off"), os.path.join(repo, ".pantheon-verify"))
    r = delta(_rec("accept", "f" * 40), behind="0")
    check("delta: прошлый head не предок (rebase) — полный круг", r.returncode == 0 and "не предок" in r.stdout,
          r.stdout + r.stderr)
    for recs, why in (([], "вердиктов нет"), ([_rec("accept", prev, who="dev-opus")], "вердикт не argus"),
                      ([_rec("accept", prev, pr=18)], "вердикт другого PR"),
                      ([_rec("accept", prev, repo="latark/other")], "вердикт другого репозитория"),
                      ([_rec("accept", small)], "вердикт только на нынешнем head")):
        r = delta(*recs, behind="0")
        check(f"delta: {why} — первый круг, полный", "круг: полный" in r.stdout and "первый круг" in r.stdout,
              r.stdout + r.stderr)
    check("delta: формат — код 2", pantheon("review", "delta", "latark/agent-kit", cwd=repo).returncode == 2)
    os.remove(os.path.join(fake, "view.json"))
    r = pantheon("review", "delta", "latark/agent-kit", "17", cwd=repo)
    check("delta: gh pr view не ответил — код 1", r.returncode == 1 and "не дал head" in r.stderr, r.stderr)


def run_all(tmp):
    home, state = os.path.join(tmp, "ai", "pantheon"), os.path.join(tmp, "state")
    os.makedirs(home)
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": tmp, "PANTHEON_HOME": home,
           "PANTHEON_STATE": state, "TMPDIR": tmp, "PANTHEON_NO_NOTIFY": "1", "GIT_CONFIG_NOSYSTEM": "1",
           "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}

    fake = _fake_gh(tmp, env)

    def pantheon(*args, cwd=tmp, extra=None):
        return subprocess.run([sys.executable, "-I", RUN_PY, *args], capture_output=True, text=True,
                              env=dict(env, **(extra or {})), cwd=cwd)

    def git(*args, cwd):
        return subprocess.run(["git", *args], capture_output=True, text=True, env=env, cwd=cwd)

    repo = os.path.join(tmp, "repo")
    os.makedirs(repo)
    git("init", "-q", cwd=repo)
    with open(os.path.join(repo, "a.txt"), "w") as fh:
        fh.write("a\n")
    git("add", "a.txt", cwd=repo)
    git("commit", "-q", "-m", "init", cwd=repo)
    head = git("rev-parse", "HEAD", cwd=repo).stdout.strip()

    r = pantheon("review", "test", "--", "true", cwd=repo)
    check("test в чистом дереве — код команды 0 и SHA HEAD", r.returncode == 0 and head in r.stdout)
    r = pantheon("review", "test", "--", "false", cwd=repo)
    check("test — код упавшей команды", r.returncode == 1)
    # команда без оболочки: «;» — это слово, а не разделитель
    r = pantheon("review", "test", "--", "echo", "x;", "touch", "y", cwd=repo)
    check("test — команда без оболочки", r.returncode == 0 and not os.path.exists(os.path.join(repo, "y")))
    r = pantheon("review", "test", "--", "touch", "new.txt", cwd=repo)
    check("test — команда испачкала дерево: код 3", r.returncode == 3)
    os.remove(os.path.join(repo, "new.txt"))
    r = pantheon("review", "test", "--", "git", "commit", "-q", "--allow-empty", "-m", "x", cwd=repo)
    check("test — команда сменила HEAD: код 3", r.returncode == 3)
    with open(os.path.join(repo, "a.txt"), "w") as fh:
        fh.write("b\n")
    r = pantheon("review", "test", "--", "true", cwd=repo)
    check("test — грязное дерево: код 2, команда не запускалась", r.returncode == 2 and "не чистое" in r.stderr)
    git("checkout", "-q", "a.txt", cwd=repo)
    # ссылка node_modules (metis-0721): в корне не мешает, папка с файлом — мешает
    os.symlink("/nonexistent-target", os.path.join(repo, "node_modules"))
    r = pantheon("review", "test", "--", "true", cwd=repo)
    check("test — симлинк node_modules в корне: чисто, код 0", r.returncode == 0, r.stderr)
    os.remove(os.path.join(repo, "node_modules"))
    os.makedirs(os.path.join(repo, "node_modules"))
    with open(os.path.join(repo, "node_modules", "f"), "w") as fh:
        fh.write("x")
    r = pantheon("review", "test", "--", "true", cwd=repo)
    check("test — папка node_modules с файлом: код 2", r.returncode == 2 and "не чистое" in r.stderr)
    shutil.rmtree(os.path.join(repo, "node_modules"))
    r = pantheon("review", "test", "--", "true", cwd=tmp)
    check("test — не git: код 2", r.returncode == 2)
    r = pantheon("review", "test", "true", cwd=repo)
    check("test без -- : код 2", r.returncode == 2)
    budget_checks(pantheon, git, repo)
    # metis-1116 (Д1 argus #479): запись FULL_TESTS по хешу owner/name — набор шлюза для репозитория с таким remote
    # (`_gate_tests_cmd` берёт remote cwd), для чужого remote с тем же коротким именем — нет
    code = (
        "import hashlib, importlib.util, os, sys\n"
        "s = importlib.util.spec_from_file_location('pantheon', %r); P = importlib.util.module_from_spec(s); "
        "sys.modules['pantheon'] = P; s.loader.exec_module(P)\n"
        "M = P.merge_mod(); M.FULL_TESTS['sha256:' + hashlib.sha256(b'owner-x/proj').hexdigest()] = 'pnpm run check'\n"
        "R = P._attach('review')\n"
        "out = []\n"
        "for url in ('https://github.com/Owner-X/Proj.git', 'git@github.com:someone/proj.git'):\n"
        "    os.system('git remote remove origin 2>/dev/null; git remote add origin ' + url)\n"
        "    out.append(R._gate_tests_cmd(['pnpm', 'run', 'check'], M))\n"
        "os.system('git remote remove origin')\n"
        "print(*out)\n" % LIB)
    r = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, env=env, cwd=repo)
    check("test — набор шлюза по хешу owner/name: remote приватного проекта — да, someone/proj — нет",
          r.stdout.split() == ["True", "False"], r.stdout + r.stderr)

    cl = ["--opened", "merge_gate.py, README", "--ran", 'heavy python3 -I tests/x.py "84 из 84"', "--unchecked", "gh"]
    journal, seeded = _seed_tests(state)
    for kind, extra in (("accept", cl), ("reject", []), ("talos", [])):
        r = pantheon("review", kind, "latark/agent-kit", "17", SHA, *extra)
        check(f"{kind} — код 0 и «записано хуком guard»", r.returncode == 0 and "хуком guard" in r.stdout)
    r = pantheon("review", "accept", "latark/agent-kit", "17", SHA, *cl)
    check("accept — перечень напечатан, кавычки и пробелы в поле целы",
          "открыл: merge_gate.py, README" in r.stdout and 'запустил: heavy python3 -I tests/x.py "84 из 84"' in r.stdout
          and "не проверял: gh" in r.stdout)
    r = pantheon("review", "accept", "--opened=a", "latark/agent-kit", "--ran=b c", "17", SHA, "--unchecked=d")
    check("accept — форма --x=V и флаги в любом месте: код 0", r.returncode == 0 and "запустил: b c" in r.stdout)
    for extra, why in (([], "без перечня"), (cl[:4], "пусто --unchecked"), (["--opened", "", *cl[2:]], "пусто --opened"),
                       (["--opened", "  ", *cl[2:]], "пусто --opened"), ([*cl, "--foo", "x"], "неизвестный флаг"),
                       ([*cl, "--opened", "b"], "дважды"), ([*cl[:5]], "нет значения"),
                       (["--opened", "--ran", "--ran", "--unchecked", "--unchecked", "--opened"], "начинается с «--»"),
                       (["--opened=--ran", *cl[2:]], "начинается с «--»")):
        r = pantheon("review", "accept", "latark/agent-kit", "17", SHA, *extra)
        check(f"accept {' '.join(extra)[:40] or '(без полей)'} — код 2, «{why}»",
              r.returncode == 2 and why in r.stderr and "Б6" in r.stderr if why == "без перечня"
              else r.returncode == 2 and why in r.stderr)
    r = pantheon("review", "reject", "latark/agent-kit", "17", SHA, "--opened", "a.py")
    check("reject — поля по желанию: код 0, поле напечатано", r.returncode == 0 and "открыл: a.py" in r.stdout)
    r = pantheon("review", "talos", "latark/agent-kit", "17", SHA, "--opened", "a.py")
    check("talos — флагов нет: код 2", r.returncode == 2)
    for bad in (["latark/agent-kit", "17", SHA[:39]], ["latark", "17", SHA], ["latark/agent-kit", "0", SHA],
                ["latark/agent-kit", "x", SHA], ["latark/agent-kit", "17"], ["latark/agent-kit", "17", SHA, "x"]):
        r = pantheon("review", "accept", *bad, *cl)
        check(f"accept {' '.join(bad)[:40]} — плохой формат, код 2", r.returncode == 2 and "формате" in r.stderr)
    check("неизвестный вид — код 2", pantheon("review", "approve", "x").returncode == 2)
    check("без вида — код 2", pantheon("review").returncode == 2)
    ready_checks(pantheon, journal, seeded, fake, cl)
    delta_checks(pantheon, git, repo, journal, fake)

    rec ={"v": 1, "kind": "accept", "repo": ["latark/agent-kit"], "pr": 17, "sha": SHA,
           "by": {"agent_type": "argus", "agent_id": "x", "session_id": "s"}, "time": "2026-10-15T20:00:00"}
    full = dict(rec, pr=18, checklist={"opened": "a.py, README", "ran": "heavy pytest", "unchecked": "живой gh"})
    with open(os.path.join(state, "merge-gate", "records.jsonl"), "w") as fh:
        fh.write("битая строка\n" + json.dumps(rec) + "\n" + json.dumps(full) + "\n")
    r = pantheon("review", "status", "latark/agent-kit", "17")
    check("status — запись видна, битая строка пропущена", r.returncode == 0 and "accept" in r.stdout)
    check("status — accept старого формата помечен «без перечня»", "без перечня проверенного (Б6)" in r.stdout)
    r = pantheon("review", "status", "latark/agent-kit", "18")
    check("status — перечень accept показан", r.returncode == 0 and "открыл: a.py, README" in r.stdout
          and "запустил: heavy pytest" in r.stdout and "не проверял: живой gh" in r.stdout
          and "без перечня" not in r.stdout)
    r = pantheon("review", "status", "latark/other", "17")
    check("status — фильтр по репозиторию", r.returncode == 0 and "записей нет" in r.stdout)

    # metis-0735: запись tests зелёного дозапуска — в status видно, что это дозапуск
    trec = {"v": 1, "kind": "tests", "repo": ["latark/agent-kit"], "pr": 19, "sha": SHA, "cmd": "x",
            "by": {"agent_type": "pantheon-outside"}, "time": "2026-10-15T20:00:00", "rerun_of": "20261103-000001-abcdef",
            "files": ["kit/test_a.py", "kit/test_b.py"], "map": "m"}
    with open(os.path.join(state, "merge-gate", "records.jsonl"), "a") as fh:
        fh.write(json.dumps(trec) + "\n" + json.dumps(dict(trec, pr=20, rerun_of=None)) + "\n")
    r = pantheon("review", "status", "latark/agent-kit", "19")
    check("status: запись tests с rerun_of — «дозапуск от <id>, файлов 2»",
          r.returncode == 0 and "дозапуск от 20261103-000001-abcdef, файлов 2" in r.stdout, r.stdout)
    r = pantheon("review", "status", "latark/agent-kit", "20")
    check("status: запись tests без rerun_of — строки дозапуска нет", r.returncode == 0 and "дозапуск" not in r.stdout
          and "tests" in r.stdout, r.stdout)

    # metis-0393: итог по head — последний вердикт каждого argus (рецензент — сессия и agent_id, как у шлюза)
    opus = dict(full["checklist"], ran="модель: claude-opus-5-5, heavy pytest")

    def v(kind, sha, aid, sid="s", pr=40, who="argus", cl=opus):
        return dict(rec, kind=kind, sha=sha, pr=pr, by={"agent_type": who, "agent_id": aid, "session_id": sid},
                    checklist=cl, base="main")  # base PR на записи (metis-0965): шлюз сверяет с baseRefName
    S2, S3, S4, S5 = "b" * 40, "c" * 40, "d" * 40, "e" * 40
    sonnet = dict(opus, ran="модель: claude-sonnet-4-6, heavy pytest")
    tally = [v("reject", SHA, "aaaaaaaa11"), v("accept", SHA, "aaaaaaaa11"),  # вернул и сам же снял
             v("reject", SHA, "bbbbbbbb22"),                                   # вернул, не снял
             v("accept", SHA, "bbbbbbbb22", sid="s2"),                         # тот же agent_id, другая сессия
             v("accept", SHA, "cccccccc33", pr=41), v("talos", SHA, "dddddddd44", who="talos"),
             v("accept", SHA, "eeeeeeee55", pr=None),            # без PR: review_records его пропускает, шлюз — нет
             v("accept", SHA, "ffffffff66", who="dev-opus"),     # «принять» не от argus шлюз не считает
             v("accept", S2, "aaaaaaaa11"), v("accept", S2, "bbbbbbbb22"),
             # «принять» не на Opus не в счёт, как у шлюза (metis-0176): и «вернуть» того же рецензента не снимает
             v("accept", S3, "aaaaaaaa11"), v("accept", S3, "gggggggg77", cl=sonnet),
             v("accept", S3, "gggggggg78", cl=dict(opus, ran="heavy pytest, модель: claude-opus-5-5")),
             v("reject", S3, "iiiiiiii99"), v("accept", S3, "iiiiiiii99", cl=sonnet),
             # «принять» без полного перечня (Б6) не в счёт
             v("accept", S4, "aaaaaaaa11"), v("accept", S4, "hhhhhhhh88", cl=None),
             v("accept", S4, "hhhhhhhh89", cl=dict(opus, unchecked=" ")),
             # metis-0393: модели транскрипта argus (поле models от хука guard) — как у шлюза merge.gate: «модель:
             # claude-opus» в --ran, а по транскрипту Sonnet — не в счёт; models_note (транскрипта не было) — по --ran
             dict(v("accept", S5, "jjjjjjjj01"), models=["claude-sonnet-4-6"]),
             dict(v("accept", S5, "jjjjjjjj02"), models=["claude-opus-5-5-20261001"]),
             # главная сессия argus (agent_id пуст) без транскрипта — по --ran
             dict(v("accept", S5, "", sid="s-main03"), models_note="транскрипт argus не найден"),
             dict(v("accept", S5, "jjjjjjjj04", cl=sonnet), models_note="транскрипт argus не найден"),
             # metis-0489: субагент (agent_id есть), свой транскрипт не найден — для ядра не в счёт, как в шлюзе guard
             dict(v("accept", S5, "jjjjjjjj06"), models_note="транскрипт субагента argus не найден — модель не "
                  "подтвердить"),
             # metis-0413: транскрипт найден, моделей нет (models: []) — не в счёт, как в шлюзе guard
             dict(v("accept", S5, "jjjjjjjj05"), models=[],
                  models_note="транскрипт argus найден, но моделей в нём нет — модель не подтвердить")]
    with open(os.path.join(state, "merge-gate", "records.jsonl"), "w") as fh:
        fh.write("".join(json.dumps(x) + "\n" for x in tally))
    r = pantheon("review", "status", "latark/agent-kit", "40")
    out = r.stdout.splitlines()
    check("status: итог на head — «вернуть» снимает только тот же рецензент; другой PR, без PR и не argus не в счёт",
          f"итог на {SHA[:12]}: принять 2, вернуть 1 — последний вердикт каждого argus" in out, r.stdout)
    check("status: итог на другом head — свой", f"итог на {S2[:12]}: принять 2, вернуть 0 — последний вердикт "
          "каждого argus" in out, r.stdout)
    check("status: «принять» на Sonnet и с «модель: claude-opus» не в начале --ran в счёт (вне ядра хватает любой "
          "модели) и снимает «вернуть» того же рецензента; строка «для PR ядра» считает только Opus и «вернуть» держит",
          f"итог на {S3[:12]}: принять 4, вернуть 0 — последний вердикт каждого argus" in out
          and f"итог на {S3[:12]}: принять 4, вернуть 0 — последний вердикт каждого argus" in out
          and out[out.index(f"итог на {S3[:12]}: принять 4, вернуть 0 — последний вердикт каждого argus") + 1]
          == "  для PR ядра (в счёт только «принять» на Opus): принять 1, вернуть 1", r.stdout)
    check("status: «принять» без перечня или с пустым полем не в счёт",
          f"итог на {S4[:12]}: принять 1, вернуть 0 — последний вердикт каждого argus" in out, r.stdout)
    check("status: «принять» не на Opus помечено в журнале",
          sum("не на Opus (--ran без «модель: claude-opus» в начале) — для PR ядра не в счёт" in ln for ln in out) == 4, r.stdout)
    check("status: Sonnet по транскрипту argus в счёт вне ядра, для ядра — нет; models_note главной сессии — по "
          "--ran, субагента — для ядра не в счёт (metis-0489)",
          f"итог на {S5[:12]}: принять 6, вернуть 0 — последний вердикт каждого argus" in out
          and "  для PR ядра (в счёт только «принять» на Opus): принять 2, вернуть 0" in out, r.stdout)
    check("status: транскрипт субагента не найден — помечен своей строкой (metis-0489)",
          sum("транскрипт субагента argus не найден — модель не подтвердить: для PR ядра не в счёт" in ln
              for ln in out) == 1, r.stdout)
    check("status: расхождение --ran с транскриптом помечено своей строкой",
          sum("не на Opus по транскрипту argus" in ln for ln in out) == 1, r.stdout)
    check("status: транскрипт без моделей (models: []) помечен своей строкой, а не «по --ran»",
          sum("транскрипт argus найден, но моделей в нём нет" in ln for ln in out) == 1, r.stdout)
    # Д6 долга #388: итог — как в шлюзах: «принять» на другой base PR и с полем «вернули», которое врёт, не в счёт
    nobase = {k: x for k, x in v("accept", S2, "nnnnnnnn01", pr=43).items() if k != "base"}
    d6 = [v("accept", S2, "aaaaaaaa11", pr=42), dict(v("accept", S2, "bbbbbbbb22", pr=42), base="dev"),
          dict(v("accept", S2, "cccccccc33", pr=42), returned=["zzzzzzzz/s9"]), v("reject", S2, "dddddddd44", pr=42),
          nobase,
          dict(v("accept", S2, "aaaaaaaa11", pr=44), base="dev"), dict(v("accept", S2, "bbbbbbbb22", pr=44), base="dev"),
          v("reject", S2, "cccccccc33", pr=44)]
    with open(os.path.join(state, "merge-gate", "records.jsonl"), "a") as fh:
        fh.write("".join(json.dumps(x) + "\n" for x in d6))
    r = pantheon("review", "status", "latark/agent-kit", "42")
    check("Д6: итог — «принять» на base dev и с «вернули» без «вернуть» на PR не в счёт: принять 1, вернуть 1",
          f"итог на {S2[:12]}: принять 1, вернуть 1 — последний вердикт каждого argus" in r.stdout
          and "base PR для итога — main" in r.stdout, r.stdout)
    r = pantheon("review", "status", "latark/agent-kit", "43")
    check("Д6: ни у одной записи нет base — base неизвестна, «принять» не в счёт",
          f"итог на {S2[:12]}: принять 0, вернуть 0" in r.stdout and "неизвестна" in r.stdout, r.stdout)
    r = pantheon("review", "status", "latark/agent-kit", "44")
    check("Д6: base для итога — по последней записи с base (main), «принять» на dev не в счёт",
          f"итог на {S2[:12]}: принять 0, вернуть 1" in r.stdout, r.stdout)
    # metis-0443: решения шлюза guard о коде head и переносы «принять» — в status
    with open(os.path.join(state, "merge-gate", "carry.jsonl"), "w") as fh:
        fh.write(json.dumps({"v": 1, "kind": "decision", "repo": ["latark/agent-kit"], "pr": 42, "sha": S2,
                             "base": "main", "same": [S3], "differs": [S4], "why": ["head x старше 8 последних"],
                             "time": "2026-11-08T01:00:00+03:00"}) + "\n"
                 + json.dumps({"v": 1, "kind": "carry", "repo": ["latark/agent-kit"], "pr": 42, "sha": S2,
                               "from": [{"sha": S3}], "time": "2026-11-08T01:05:00+03:00"}) + "\n"
                 + json.dumps({"v": 1, "kind": "decision", "repo": ["latark/agent-kit"], "pr": 41, "sha": S2,
                               "base": "main", "same": [S5], "differs": [], "time": "x"}) + "\n"
                 + json.dumps({"v": 1, "kind": "decision", "repo": ["latark/agent-kit"], "pr": 42, "sha": S2,
                               "base": "main", "same": "битое", "differs": [], "time": "y"}) + "\n" + "не json\n")
    r = pantheon("review", "status", "latark/agent-kit", "42")
    out43 = r.stdout.splitlines()
    check("0443: status показывает решение шлюза (тот же код, другой, что не сверено) и перенос «принять»",
          f"2026-11-08T01:00:00+03:00  decision  код {S2[:12]} (base main): тот же — {S3[:12]}; другой — {S4[:12]}; "
          "не сверено: head x старше 8 последних" in out43
          and f"2026-11-08T01:05:00+03:00  carry   шлюз guard перенёс «принять» с {S3[:12]} на {S2[:12]} (тот же код)"
          in out43, r.stdout)
    check("0443: решение другого PR, битое решение и битая строка — не показаны",
          S5[:12] not in r.stdout and "битое" not in r.stdout and sum("decision" in ln for ln in out43) == 1, r.stdout)
    with open(os.path.join(state, "merge-gate", "carry.jsonl"), "a") as fh:
        fh.write(json.dumps({"v": 1, "kind": "decision-miss", "repo": ["latark/agent-kit"], "pr": 42, "sha": "",
                             "why": ["срок хука: на gh pr view не осталось времени"],
                             "time": "2026-11-08T01:10:00+03:00"}) + "\n")
    r = pantheon("review", "status", "latark/agent-kit", "42")
    check("1181: status показывает след несделанной сверки и велит повторить заявку",
          "2026-11-08T01:10:00+03:00  decision  код ? не сверен: срок хука: на gh pr view не осталось времени — "
          "повтори `pantheon merge request`" in r.stdout.splitlines(), r.stdout)
    # репозиторий продукта в [merge_repos] (не metis-pantheon): ядра там нет — без строк про Opus (app#20, 28.10)
    os.makedirs(os.path.join(tmp, ".claude", "pantheon"), exist_ok=True)
    with open(os.path.join(tmp, ".claude", "pantheon", "policy.toml"), "w") as fh:
        fh.write('[merge_repos]\nathena-x = ["acme/app"]\nmetis-pantheon = ["latark/agent-kit"]\n')
    with open(os.path.join(state, "merge-gate", "records.jsonl"), "a") as fh:
        fh.write(json.dumps(dict(v("accept", S5, "kkkkkkkk01", pr=20, cl=sonnet), repo=["acme/app"],
                                 models=["claude-sonnet-5-5"])) + "\n")
    r = pantheon("review", "status", "acme/app", "20")
    check("status: продукт — Sonnet в счёт, без «не на Opus» и без строки «для PR ядра»",
          f"итог на {S5[:12]}: принять 1, вернуть 0 — последний вердикт каждого argus" in r.stdout
          and "Opus" not in r.stdout, r.stdout)
    r = pantheon("review", "status", "latark/agent-kit", "40")
    check("status: репозиторий metis-pantheon в [merge_repos] — строка «для PR ядра» на месте",
          "  для PR ядра (в счёт только «принять» на Opus): принять 2, вернуть 0" in r.stdout, r.stdout)
    # metis-1065: одно «принять» на Opus в репозитории ядра — строка о лёгком PR и число «принять» Opus с effort high
    with open(os.path.join(state, "merge-gate", "records.jsonl"), "a") as fh:
        fh.write(json.dumps(dict(v("accept", S5, "llllllll01", pr=44), models=["claude-opus-5-5"], efforts=["high"]))
                 + "\n" + json.dumps(dict(v("accept", S5, "mmmmmmmm01", pr=45), models=["claude-opus-5-5"],
                                          efforts=["medium"])) + "\n")
    for pr, n in (("44", 1), ("45", 0)):
        r = pantheon("review", "status", "latark/agent-kit", pr)
        check(f"1065: status #{pr} — одно «принять» на Opus: лёгкому PR ядра хватит 1 Opus high, таких {n}",
              "нужно 2 «принять» на Opus, лёгкому" in r.stdout and f"с effort high, таких {n}" in r.stdout, r.stdout)
    os.remove(os.path.join(tmp, ".claude", "pantheon", "policy.toml"))
    # тот же журнал — шлюз владельца merge.gate (общее правило review_accept_counts): Sonnet по транскрипту не в счёт
    import importlib.util as _ilu
    import types as _types

    def _load(name, path):
        spec = _ilu.spec_from_file_location(name, path)
        mod = _ilu.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    _M = _load("merge_for_test", os.path.join(os.path.dirname(LIB), "merge.py"))
    _P = _types.SimpleNamespace(review_records=lambda repo: [x for x in tally if x["sha"] == S5],
                                review_accept_counts=_load("pantheon_for_test", LIB).review_accept_counts,
                                review_decisions=lambda repo, pr: [], now=lambda: 0,   # решений шлюза нет (metis-0966)
                                HOME=tmp)   # policy.toml без [merge_core_review] (metis-1445)
    _M.P = _P
    # запуски Actions (metis-0633) — подмена вместо настоящего gh: тест в сеть не ходит; обязательные agent-kit зелёные;
    # fork — голова PR из форка (metis-0649), у этого PR её нет
    _M.ci_runs_fetch = lambda repo, pr, sha, fork=None: [
        {"workflowName": w, "name": j, "status": "COMPLETED", "conclusion": "SUCCESS", "event": "pull_request"}
        for w, j in (("tests", "affected"), ("check-traces", "traces"))] if (repo, pr, sha) == (
            "latark/agent-kit", 40, S5) and fork is None else None
    view = {"state": "OPEN", "isDraft": False, "headRefOid": S5, "baseRefName": "main",
            "statusCheckRollup": [{"name": "tests", "status": "COMPLETED", "conclusion": "SUCCESS"}]}
    st, why = _M.gate("latark/agent-kit", 40, S5, view)
    check("merge.gate на том же журнале: Sonnet по транскрипту не в счёт, models_note — по --ran", st == "fail"
          and "нет записи тестов" in why, (st, why))
    tests_rec = dict(rec, kind="tests", pr=None, sha=S5)
    _P.review_records = lambda repo: [tests_rec] + [x for x in tally if x["sha"] == S5]
    st, why = _M.gate("latark/agent-kit", 40, S5, view)
    check("merge.gate: «принять» ×2 (Opus по транскрипту и models_note), Sonnet по транскрипту отсеян",
          st == "ok" and "argus ×2" in why, (st, why))
    _P.review_records = lambda repo: [tests_rec] + [x for x in tally if x["sha"] == S5
                                                     and x["by"]["agent_id"] in ("jjjjjjjj01", "jjjjjjjj02")]
    st, why = _M.gate("latark/agent-kit", 40, S5, view)
    check("merge.gate: Opus в --ran и Sonnet по транскрипту — «1 из 2»", st == "fail" and "1 из 2" in why, (st, why))
    check("status: у вердикта виден рецензент (agent_id/сессия по 8 знаков)",
          any(ln.endswith("argus bbbbbbbb/s2") for ln in out) and any(ln.endswith("argus aaaaaaaa/s") for ln in out),
          r.stdout)
    r = pantheon("review", "status")
    check("status без PR — итога нет (он по одному PR)", r.returncode == 0 and "итог на" not in r.stdout, r.stdout)

    # metis-0158: метка «ревью идёт»
    import time as _time

    def at(t, *args):
        return subprocess.run([sys.executable, "-I", RUN_PY, *args], capture_output=True, text=True,
                              env=dict(env, PANTHEON_NOW=str(t), PANTHEON_SESSION="hephaestus-x"), cwd=tmp)

    T = 1_800_000_000
    S2 = "b" * 40
    gate = os.path.join(state, "merge-gate", "records.jsonl")
    gate_before = open(gate, "rb").read()
    r = at(T, "review", "begin", "latark/Agent-Kit", "30", SHA)
    pf = os.path.join(state, "review-pending", "latark__agent-kit__30.json")
    d = json.load(open(pf)) if os.path.exists(pf) else {}
    check("begin: метка в review-pending (sha, время, кто), журнал guard не тронут",
          r.returncode == 0 and d.get("sha") == SHA and d.get("by") == "hephaestus-x" and d.get("t") == T
          and open(gate, "rb").read() == gate_before, (r.stdout, r.stderr, d))
    check("begin: в справке — не вердикт и не согласие", "НЕ вердикт и НЕ согласие" in at(T, "help").stdout)
    r = at(T + 600, "review", "status", "latark/agent-kit", "30")
    hhmm = _time.strftime("%H:%M", _time.localtime(T))
    check("status: «ревью идёт с HH:MM (head sha8)»", f"ревью идёт с {hhmm}" in r.stdout and SHA[:8] in r.stdout
          and "второго argus не звать" in r.stdout, r.stdout)
    r = at(T + 600, "review", "status")
    check("status без аргументов тоже показывает метку", "ревью идёт" in r.stdout, r.stdout)
    r = at(T + 7201, "review", "status", "latark/agent-kit", "30")
    check("status: через 2 часа метка не показывается", "ревью идёт" not in r.stdout, r.stdout)
    r = at(T + 600, "review", "status", "latark/agent-kit", "31")
    check("status: на другой PR метки нет", "ревью идёт" not in r.stdout)
    # вердикт на этот PR после метки гасит; до метки — нет
    old = dict(rec, pr=30, time=_time.strftime("%Y-%m-%dT%H:%M:%S", _time.localtime(T - 100)))
    with open(gate, "a") as fh:
        fh.write(json.dumps(old) + "\n")
    check("старый вердикт (до метки) её не гасит",
          "ревью идёт" in at(T + 600, "review", "status", "latark/agent-kit", "30").stdout)
    new = dict(rec, pr=30, time=_time.strftime("%Y-%m-%dT%H:%M:%S", _time.localtime(T + 300)))
    with open(gate, "a") as fh:
        fh.write(json.dumps(new) + "\n")
    check("вердикт на тот же sha после метки гасит её",
          "ревью идёт" not in at(T + 600, "review", "status", "latark/agent-kit", "30").stdout)
    at(T + 700, "review", "begin", "latark/agent-kit", "30", S2)
    r = at(T + 800, "review", "status", "latark/agent-kit", "30")
    check("новая метка на новый sha перезаписывает и показывается",
          "head " + S2[:8] in r.stdout and SHA[:8] not in r.stdout.split("\n")[0], r.stdout)
    for bad in (["latark/agent-kit", "30"], ["latark/agent-kit", "30", "abc"], ["x", "30", SHA]):
        check(f"begin {' '.join(bad)[:30]}: плохой формат — код 2", at(T, "review", "begin", *bad).returncode == 2)
    report_tests(tmp, pantheon)


def report_tests(tmp, pantheon):
    """review report (metis-0602): отчёт прежнего argus из транскрипта субагента; HOME — временный. Пара и последний
    head берутся из журнала шлюза, «Head:» отчёта должен равняться head последнего вердикта пары."""
    ref = "o/r-report"
    sess, agent = "5e55" * 16, "ab12cd34" + "0" * 24
    H1, H2 = "1" * 40, "2" * 40
    gate = os.path.join(tmp, "state", "merge-gate")
    os.makedirs(gate, exist_ok=True)

    def verdict(kind, sha, a=agent, ss=sess, pr=204, typ="argus"):
        with open(os.path.join(gate, "records.jsonl"), "a") as fh:
            fh.write(json.dumps({"v": 1, "kind": kind, "repo": [ref], "pr": pr, "sha": sha, "time": "2026-10-30T10:00:00",
                                 "by": {"agent_type": typ, "agent_id": a, "session_id": ss}}) + "\n")
    verdict("reject", H1)
    verdict("accept", H2)  # последний вердикт пары — на H2
    sdir = os.path.join(tmp, ".claude", "projects", "-x-proj", sess, "subagents")
    os.makedirs(sdir)

    def line(blocks):
        return json.dumps({"type": "assistant", "message": {"role": "assistant", "content": blocks}}) + "\n"

    def hb(text):
        return {"type": "tool_use", "name": "SubagentHandback", "input": {"message": text}}
    fp = os.path.join(sdir, f"agent-{agent}.jsonl")
    with open(fp, "w") as fh:
        fh.write(json.dumps({"type": "user", "message": {"content": "x"}}) + "\n")
        fh.write("битая строка\n")
        fh.write(line([hb(f"Head: {H1}\nПЕРВЫЙ {ref}#204")]))
        fh.write(line([hb(f"Head: {H2}\nВТОРОЙ-СТАРЫЙ {ref} 204")]))
        fh.write(line([{"type": "text", "text": "длинный текст после отчёта " + "т" * 500}]))
        fh.write(line([hb(f"Head: {H2}\nИТОГОВЫЙ {ref} 204 {H2}")]))  # PR без «#», два Handback на одном Head
    r = pantheon("review", "report", ref, "204", "ab12cd34/5e555e55")
    check("report: последний Handback (PR без «#»), не длинный text и не ранний", r.returncode == 0
          and "ИТОГОВЫЙ" in r.stdout and "ПЕРВЫЙ" not in r.stdout and "СТАРЫЙ" not in r.stdout
          and "длинный текст" not in r.stdout, r.stdout + r.stderr)
    check("report: сессия необязательна", pantheon("review", "report", ref, "204", "ab12cd34").returncode == 0)
    r = pantheon("review", "report", ref, "205", "ab12cd34")
    check("report: на этом PR вердикта пары нет — код 1 и «полным кругом»", r.returncode == 1
          and "полным кругом" in r.stderr and not r.stdout, r.stdout + r.stderr)
    r = pantheon("review", "report", ref, "204", "ffffffff")
    check("report: пары нет в журнале — код 1", r.returncode == 1 and "нет вердикта" in r.stderr, r.stderr)
    r = pantheon("review", "report", ref, "204", "ab12cd34/dead")
    check("report: сессия не та — код 1", r.returncode == 1, r.stderr)
    out = os.path.join(tmp, "rep.md")
    r = pantheon("review", "report", ref, "204", "ab12cd34", "--out", out)
    body = open(out).read() if os.path.exists(out) else ""
    check("report --out: файл записан, 0600", r.returncode == 0 and "ИТОГОВЫЙ" in body
          and oct(os.stat(out).st_mode & 0o777) == "0o600", r.stdout + r.stderr)
    r = pantheon("review", "report", ref, "204", "ab12cd34", "--out", out)
    check("report --out: файл уже есть — код 1, не затёрт", r.returncode == 1 and open(out).read() == body, r.stderr)
    victim = os.path.join(tmp, "victim.txt")
    open(victim, "w").write("жертва")
    link = os.path.join(tmp, "link.md")
    os.symlink(victim, link)
    r = pantheon("review", "report", ref, "204", "ab12cd34", "--out", link)
    check("report --out в симлинк — код 1, цель не тронута", r.returncode == 1 and open(victim).read() == "жертва",
          r.stderr)
    r = pantheon("review", "report", ref, "204", "ab12cd34", "--out", os.path.join(tmp, "a.md"), "--out",
                 os.path.join(tmp, "b.md"))
    check("report: --out дважды — код 2, файлов нет", r.returncode == 2 and not os.path.exists(os.path.join(tmp, "a.md")),
          r.stderr)
    # metis-0634: домашняя папка — из базы пользователей, а не ~: run-tests даёт файлу HOME под своим TMPDIR, а под
    # проходом outside тот лежит в /private/tmp — и «~/x-report.md» законно проходит как «под /private/tmp».
    r = pantheon("review", "report", ref, "204", "ab12cd34", "--out",
                 os.path.join(pwd.getpwuid(os.getuid()).pw_dir, "x-report.md"))
    r2 = pantheon("review", "report", ref, "204", "ab12cd34", "--out", "/etc/x-report.md")
    check("report --out вне $TMPDIR и /private/tmp — код 2", r.returncode == 2 and r2.returncode == 2
          and not os.path.exists("/etc/x-report.md"), r.stderr + r2.stderr)
    # «Head:» отчёта не равен head последнего вердикта — отчёт не тот
    verdict("reject", H1)
    r = pantheon("review", "report", ref, "204", "ab12cd34")
    check("report: Head отчёта ≠ head последнего вердикта пары — код 1", r.returncode == 1 and "не равен" in r.stderr,
          r.stdout + r.stderr)
    verdict("accept", H2)
    # вердикт не argus и чужого PR пару не создаёт
    verdict("accept", H2, a="ab12cd99" + "0" * 24, typ="talos")
    verdict("accept", H2, a="ab12cd88" + "0" * 24, pr=999)
    r = pantheon("review", "report", ref, "204", "ab12cd")
    check("report: talos и чужой PR не считаются парой — совпадение одно", r.returncode == 0, r.stderr)
    # транскрипт — симлинк: не читается
    a2 = "c0de0000" + "0" * 24
    verdict("accept", H2, a=a2)
    real = os.path.join(tmp, "real.jsonl")
    with open(real, "w") as fh:
        fh.write(line([hb(f"Head: {H2}\nОТЧЁТ {ref}#204")]))
    os.symlink(real, os.path.join(sdir, f"agent-{a2}.jsonl"))
    r = pantheon("review", "report", ref, "204", "c0de0000")
    check("report: транскрипт — симлинк, код 1", r.returncode == 1 and not r.stdout and "не найден" in r.stderr, r.stderr)
    # две пары под один префикс — отказ
    verdict("accept", H2, a="ab12cd35" + "0" * 24)
    r = pantheon("review", "report", ref, "204", "ab12cd")
    check("report: две пары под префикс — код 1", r.returncode == 1 and "несколько" in r.stderr, r.stderr)
    # транскрипт в подпапке workflows
    sess3, a3 = "7" * 64, "beef0000" + "0" * 24
    verdict("accept", H2, a=a3, ss=sess3)
    d3 = os.path.join(tmp, ".claude", "projects", "-y", sess3, "subagents", "workflows", "run1")
    os.makedirs(d3)
    with open(os.path.join(d3, f"agent-{a3}.jsonl"), "w") as fh:
        fh.write(line([hb(f"Head: {H2}\nWF {ref}#204")]))
    r = pantheon("review", "report", ref, "204", "beef0000")
    check("report: подпапка workflows", r.returncode == 0 and "WF" in r.stdout, r.stderr)
    # без Handback — последний длинный text; без отчёта — код 1
    a4, a5 = "cafe0000" + "0" * 24, "dead0000" + "0" * 24
    verdict("accept", H2, a=a4)
    verdict("accept", H2, a=a5)
    with open(os.path.join(sdir, f"agent-{a4}.jsonl"), "w") as fh:
        fh.write(line([{"type": "text", "text": f"Head: {H2} Статус: готово. " + "т" * 500}]))
        fh.write(line([{"type": "text", "text": "коротко"}]))
    r = pantheon("review", "report", ref, "204", "cafe0000")
    check("report: нет Handback — длинный text", r.returncode == 0 and "Статус: готово" in r.stdout, r.stderr)
    with open(os.path.join(sdir, f"agent-{a5}.jsonl"), "w") as fh:
        fh.write(line([{"type": "text", "text": "нет отчёта"}]))
    r = pantheon("review", "report", ref, "204", "dead0000")
    check("report: в транскрипте отчёта нет — код 1", r.returncode == 1 and "нет итогового отчёта" in r.stderr, r.stderr)
    # только user-запись с длинным текстом и «#N» — не отчёт (фильтр type=assistant)
    a6 = "f00d0000" + "0" * 24
    verdict("accept", H2, a=a6)
    with open(os.path.join(sdir, f"agent-{a6}.jsonl"), "w") as fh:
        fh.write(json.dumps({"type": "user", "message": {"role": "user", "content": [
            {"type": "text", "text": f"Head: {H2} {ref}#204 " + "т" * 500}]}}) + "\n")
    r = pantheon("review", "report", ref, "204", "f00d0000")
    check("report: длинный text из user-записи — не отчёт, код 1", r.returncode == 1 and not r.stdout, r.stdout + r.stderr)
    # один транскрипт в двух папках проектов — несколько файлов, код 1
    sdir_b = os.path.join(tmp, ".claude", "projects", "-w-proj", sess, "subagents")
    os.makedirs(sdir_b)
    shutil.copy(fp, sdir_b)
    r = pantheon("review", "report", ref, "204", "ab12cd34/5e55")
    check("report: один agent_id+сессия в двух папках — код 1 со списком", r.returncode == 1 and "несколько раз" in r.stderr
          and not r.stdout, r.stderr)
    shutil.rmtree(sdir_b)
    # вердикт без номера PR (pr: null) пару не создаёт
    verdict("accept", H2, a="ab12cd77" + "0" * 24, pr=None)
    r = pantheon("review", "report", ref, "204", "ab12cd7")
    check("report: вердикт с pr null не создаёт пару — код 1", r.returncode == 1 and "нет вердикта" in r.stderr, r.stderr)
    # соседняя папка с тем же началом имени, что $TMPDIR, — не «под $TMPDIR». metis-0634: $TMPDIR здесь — вне
    # /private/tmp (у run-tests под проходом outside временные папки лежат там, и любая соседняя прошла бы как «под
    # /private/tmp»). Папок не создаём: отказ — до записи и до чтения журнала, realpath несуществующего пути — по тексту.
    fake_tmp = os.path.join("/var/empty", "review-tmp")
    sib = fake_tmp + "-sib"
    r = pantheon("review", "report", ref, "204", "ab12cd34", "--out", os.path.join(sib, "x.md"),
                 extra={"TMPDIR": fake_tmp})
    check("report --out в соседней папке с общим префиксом $TMPDIR — код 2", r.returncode == 2
          and "только под $TMPDIR" in r.stderr and not os.path.exists(os.path.join(sib, "x.md")), r.stderr)
    for bad in (["x", "204", "ab12cd34"], [ref, "0", "ab12cd34"], [ref, "204", "zz"], [ref, "204"],
                [ref, "204", "ab12cd34", "--out"], [ref, "204", "ab12cd34", "--x"]):
        check(f"report {' '.join(bad)[:30]}: плохой формат — код 2", pantheon("review", "report", *bad).returncode == 2)


if __name__ == "__main__":
    sys.exit(main())
