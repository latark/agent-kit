#!/usr/bin/env python3
"""metis-1381, 1382, 1384, 1385, 1386: повторяющиеся тревоги — до одной в сутки или ни одной.

Запуск: python3 -I plugins/pantheon/tests/test_alert_repeat.py  (код выхода 0 — все прошли)
- 1381/1386: разовый сетевой сбой (EOF, TLS handshake, SSL_ERROR_SYSCALL) — тревога только на 3-м проходе подряд, дальше
  свёртка раз в сутки; удача сбрасывает счёт; лёгкий тик по кэшу (count=False) счёт не растит; не сетевая ошибка —
  тревога сразу, как прежде; gh_json повторяет сетевой сбой один раз, прочие — нет;
- 1382: файл inbox, что выпал из набора и вернулся, тревогу заново не даёт (свёртка по файлу, 14 суток);
- 1384: срок задачи check не ниже TIMEOUT_FLOOR, как бы ни стоял timeout в schedule.toml;
- 1025: одиночный таймаут частой задачи (LOAD_JOBS) — без тревоги; пятый подряд, другой код и другая задача — тревога;
- 1537: другой код сразу после одиночного таймаута — тревога; все имена LOAD_JOBS; сумма таймаутов за сутки в jobs;
- 1014: код 77 не сбой только у board; 20 проходов доски по бюджету подряд — одна тревога;
- 1385: тревога о длинных CLAUDE.md не повторяется при каждом изменении числа строк.
Мутанты внутри теста (подмена исходника в копии lib/): без счётчика серии, без свёртки inbox, без пола срока, без
свёртки инструкций, без повтора gh, сброс серии при count=False (metis-1402, 1406), 403 как сетевой сбой (metis-1407)
— набор краснеет.
"""
import contextlib
import importlib
import importlib.util
import io
import os
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _py311 import PY311  # noqa: E402,F401  — Python 3.11+ и PANTHEON_TEST=1

ROOT = os.path.realpath(tempfile.mkdtemp(prefix="alert-repeat-"))
tempfile.tempdir = ROOT
os.environ["TMPDIR"] = ROOT
LIB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lib")
T0 = 1_792_800_000
DAY = 86400
results = []
EOF_ERR = 'Post "https://api.github.com/graphql": unexpected EOF'
TLS_ERR = "fatal: unable to access 'https://github.com/x/y/': SSL_ERROR_SYSCALL, errno 54"


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"  [{str(detail)[:800]}]"))


def env(tag):
    d = os.path.join(ROOT, tag)
    for k, sub in (("HOME", "home"), ("PANTHEON_HOME", "pantheon"), ("PANTHEON_STATE", "state")):
        os.makedirs(os.path.join(d, sub), exist_ok=True)
        os.environ[k] = os.path.join(d, sub)
    os.environ.pop("PANTHEON_DRYRUN", None)
    return d


def lines(P, part):
    try:
        text = open(os.path.join(P.PANTHEON, "alerts.md"), encoding="utf-8").read()
    except OSError:
        return []
    return [ln for ln in text.splitlines() if part in ln]


def at(t):
    os.environ["PANTHEON_NOW"] = str(t)


def streak_cases(P, out):
    at(T0)
    for i in range(2):
        at(T0 + 60 * i)
        P.alert_streak("k", True, "fetch: " + TLS_ERR, "release-tick")
    out("серия: два сбоя подряд — тревоги нет", not lines(P, "fetch:"), lines(P, "fetch:"))
    at(T0 + 200)
    P.alert_streak("k", False, "", "release-tick")
    for i in range(2):
        P.alert_streak("k", True, "fetch: " + TLS_ERR, "release-tick")
    out("серия: удача между сбоями сбрасывает счёт", not lines(P, "fetch:"), lines(P, "fetch:"))
    P.alert_streak("k", True, "fetch: " + TLS_ERR, "release-tick", count=False)
    out("серия: count=False (тик по кэшу) счёт не растит", not lines(P, "fetch:"), lines(P, "fetch:"))
    P.alert_streak("k", False, "", "release-tick", count=False)  # metis-1402, 1406: тик по кэшу без своих ошибок
    P.alert_streak("k", True, "fetch: " + TLS_ERR, "release-tick")
    out("серия: третий сбой подряд — одна строка (удача count=False серию не сбросила, metis-1402)",
        len(lines(P, "fetch:")) == 1, lines(P, "fetch:"))
    for i in range(5):
        at(T0 + 300 + 60 * i)
        P.alert_streak("k", True, "fetch: " + TLS_ERR, "release-tick")
    out("серия: сбой держится — в течение суток без новых строк", len(lines(P, "fetch:")) == 1, lines(P, "fetch:"))
    at(T0 + DAY + 600)
    P.alert_streak("k", True, "fetch: " + TLS_ERR, "release-tick")
    got = lines(P, "fetch:")
    out("серия: через сутки — строка со счётчиком повторов", len(got) == 2 and "повторов ×" in got[1], got)
    out("net_error: EOF, TLS, SSL_ERROR — да; ошибка данных — нет",
        all(P.net_error(x) for x in (EOF_ERR, TLS_ERR, "net/http: TLS handshake timeout"))
        and not P.net_error("Could not resolve to a Repository with the name x")
        and not P.net_error("gh вернул не JSON"), None)
    auth = ("fatal: unable to access 'https://github.com/x/y/': The requested URL returned error: 403",
            "gh: HTTP 403: Resource not accessible by integration (https://api.github.com/graphql)",
            "fatal: Authentication failed for 'https://github.com/x/y/'")
    out("net_error: отказ авторизации 403/401 — не сетевой, даже с «unable to access» (metis-1407)",
        not any(P.net_error(x) for x in auth), [x for x in auth if P.net_error(x)])
    P.alert_net("auth", "fetch: " + auth[0], "проба авторизации: 403", "pantheon-tick")
    out("alert_net: 403 — тревога с первого прохода, а не с третьего (metis-1407)",
        len(lines(P, "проба авторизации: 403")) == 1, lines(P, "проба авторизации"))


def autoclose_cases(P, out):
    at(T0)
    for i in range(2):
        P.autoclose_alerts(["latark/x"], {"latark/x": "gh pr list: " + EOF_ERR})
    P.autoclose_alerts(["latark/x"], {})
    P.autoclose_alerts(["latark/x"], {"latark/x": "gh pr list: " + EOF_ERR})
    out("автозакрытие: разовые EOF, между ними успех — тревоги нет", not lines(P, "автозакрытие задач"),
        lines(P, "автозакрытие задач"))
    P.autoclose_alerts(["latark/x"], {})
    for i in range(3):
        P.autoclose_alerts(["latark/x"], {"latark/x": "gh pr list: " + EOF_ERR}, count=(i != 1))
    P.autoclose_alerts(["latark/x"], {}, count=False)  # metis-1402: лёгкий тик без ошибок серию fetch не сбрасывает
    out("автозакрытие: тик по кэшу (count=False) серию не растит — на 3 вызова 2 счёта, тревоги нет",
        not lines(P, "автозакрытие задач"), lines(P, "автозакрытие задач"))
    P.autoclose_alerts(["latark/x"], {"latark/x": "gh pr list: " + EOF_ERR})
    out("автозакрытие: сбой подряд на 3-м счёте — одна строка, лёгкий тик без ошибок между ними не сбросил",
        len(lines(P, "автозакрытие задач")) == 1,
        lines(P, "автозакрытие задач"))
    P.autoclose_alerts(["latark/y"], {"latark/y#5": "закрытие задачи: нет такого поля"})
    out("автозакрытие: ошибка не сетевая — тревога сразу", len(lines(P, "нет такого поля")) == 1,
        lines(P, "автозакрытие задач"))
    P.alert_net("rt", "fetch origin main: " + TLS_ERR, "выпуск без Actions: " + TLS_ERR, "pantheon-tick")
    P.alert_net("rt", "fetch origin main: " + TLS_ERR, "выпуск без Actions: " + TLS_ERR, "pantheon-tick")
    out("alert_net: два обрыва fetch — тревоги нет", not lines(P, "выпуск без Actions"), lines(P, "выпуск"))
    P.alert_net("rt", "fetch origin main: " + TLS_ERR, "выпуск без Actions: " + TLS_ERR, "pantheon-tick")
    out("alert_net: третий — одна строка", len(lines(P, "выпуск без Actions")) == 1, lines(P, "выпуск"))
    P.alert_net("rt2", "release.py код 1", "выпуск без Actions: код 1", "pantheon-tick")
    out("alert_net: не сетевой сбой — сразу", len(lines(P, "код 1")) == 1, lines(P, "код 1"))
    # автозакрытие выключено (кэш старше часа): повтор — одна строка в сутки
    A = P.autoclose_mod()
    P.autoclose_repo_dirs = lambda: {"latark/x": "/nonexistent"}
    A.run = lambda *a, **k: ([], {})
    reasons = ["автозакрытие выключено: кэш старше часа (задача не идёт)", None] * 3
    for i, r in enumerate(reasons):  # кэш то старше часа, то свежий: alert_once снимался на каждой удаче и писал заново
        P.autoclose_off_reason = lambda t, d=None, r=r: r
        P.autoclose_tick(T0 + 600 * i)
    out("autoclose-off: кэш старше часа три раза с удачами между — одна строка", len(lines(P, "кэш старше часа")) == 1,
        lines(P, "кэш старше часа"))


def tail_cases(P, out):
    at(T0)
    P.tail_alert(None, [])  # первый проход: запоминает набор
    at(T0 + 60)
    P.tail_alert(None, [("отчёт", "inbox/research-a.md", "inbox/research-a.md")])
    out("inbox: новый файл — одна тревога", len(lines(P, "research-a.md")) == 1, lines(P, "research-a.md"))
    at(T0 + 3 * DAY)
    P.tail_alert(None, [])  # файл выпал из набора (раздел разобран, потом вернулся)
    at(T0 + 4 * DAY)
    P.tail_alert(None, [("отчёт", "inbox/research-a.md", "inbox/research-a.md")])
    out("inbox: тот же файл вернулся через сутки — без новой строки", len(lines(P, "research-a.md")) == 1,
        lines(P, "research-a.md"))
    at(T0 + 5 * DAY)
    P.tail_alert(None, [("отчёт", "inbox/research-a.md", "inbox/research-a.md"),
                        ("отчёт", "inbox/research-b.md", "inbox/research-b.md")])
    out("inbox: другой файл — своя строка", len(lines(P, "research-b.md")) == 1, lines(P, "research-b.md"))


def instr_cases(P, out):
    at(T0)
    folder = os.path.join(ROOT, "proj")
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(P.PANTHEON, "directions.toml"), "w", encoding="utf-8") as fh:
        fh.write(f'[[direction]]\nname = "x"\nfolders = ["{folder}"]\n')
    for n in (260, 265, 270):
        with open(os.path.join(folder, "CLAUDE.md"), "w", encoding="utf-8") as fh:
            fh.write("строка\n" * n)
        at(T0 + 60 * n)
        P.instructions_check(quiet=True)
    out("инструкции: длина CLAUDE.md растёт 260 → 270 строк — одна тревога в сутки", len(lines(P, "инструкции длиннее")) == 1,
        lines(P, "инструкции длиннее"))


def gh_cases(out, lib):
    spec = importlib.util.spec_from_file_location("autoclose_repeat", os.path.join(lib, "autoclose.py"))
    A = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(A)
    stub = os.path.join(ROOT, "gh-stub")
    count = os.path.join(ROOT, "gh-count")
    for body, name in ((f"{EOF_ERR}", "net"), ("HTTP 404: Not Found", "plain")):
        open(count, "w").close()
        with open(stub, "w") as fh:
            fh.write(f"#!/bin/sh\necho x >> {count}\necho '{body}' >&2\nexit 1\n")
        os.chmod(stub, 0o755)
        data, err = A.gh_json(["pr", "list"], env={"PANTHEON_GH": stub, "PATH": os.environ.get("PATH", "")})
        n = len(open(count).read().split())
        out(f"gh_json: {'сетевой сбой — один повтор' if name == 'net' else 'прочая ошибка — без повтора'}",
            data is None and err and n == (2 if name == "net" else 1), (n, err))


def jobs_cases(out, lib):
    src = open(os.path.join(lib, "jobs.py"), encoding="utf-8").read()
    ns = {}
    floor = src[src.index("TIMEOUT_FLOOR = "):].split("\n", 1)[0]
    exec(floor, ns)  # noqa: S102 — одна строка присваивания из своего исходника
    out("check: пол срока не меньше 120 с (60 с обрывало проход под нагрузкой)", ns["TIMEOUT_FLOOR"].get("check", 0) >= 120,
        floor)
    out("run_job берёт срок с полом", 'max(float(job.get("timeout", 600)), TIMEOUT_FLOOR.get(name, 0))' in src)


def job_runner(P):
    """go(задача, команда shell) → (код run_job, новых строк «упала», fails); срок задачи 1 с."""
    keep = P.load_schedule, P.parse_command

    def go(name, command, fails=0):
        if fails is not None:  # None — состояние от прошлого прогона остаётся
            P.save_job_state(name, {"fails": fails})
        n = len(lines(P, f"задача {name} упала"))
        job = {"name": name, "command": command, "every": 5, "class": "light", "timeout": 1, "notify": False}
        P.load_schedule = lambda *a, **k: {"job": [job]}
        P.parse_command = lambda c: ["/bin/sh", "-c", c]
        try:
            rc = P.run_job(name)
        finally:
            P.load_schedule, P.parse_command = keep
        return rc, len(lines(P, f"задача {name} упала")) - n, P.job_state(name).get("fails")

    return go


def timeout_cases(P, out):
    """metis-1025, metis-1537: run_job с задачей, которая не укладывается в срок или падает сама."""
    at(T0)
    go = job_runner(P)
    out("1025: domains, одиночный таймаут — строки нет, сбой посчитан", (r := go("domains", "sleep 20")) == (124, 0, 1), r)
    out("1025: domains, пятый таймаут подряд — тревога", (r := go("domains", "sleep 20", 4)) == (124, 1, 5), r)
    out("1025: domains, первый сбой с другим кодом — тревога", (r := go("domains", "exit 3")) == (3, 1, 1), r)
    out("1025: plugins-update, первый таймаут — тревога", (r := go("plugins-update", "sleep 20")) == (124, 1, 1), r)
    # metis-1537; «exit 124» — тот же код, что у таймаута (у check пол срока 180 с)
    for n in ("view", "commit", "domains", "check", "agents", "autoclose-fetch"):
        out(f"1537: {n}, одиночный таймаут — строки нет", (r := go(n, "exit 124")) == (124, 0, 1), r)
    go("commit", "exit 124")
    out("1537: другой код после одиночного таймаута — строка сразу", (r := go("commit", "exit 3", None)) == (3, 1, 2), r)
    out("1537: следующий сбой после этой строки — тихо", (r := go("commit", "exit 3", None)) == (3, 0, 3), r)
    go("commit", "exit 124")
    out("1537: второй таймаут подряд — тихо", (r := go("commit", "exit 124", None)) == (124, 0, 2), r)
    out("1537: другой код после двух таймаутов — строка", (r := go("commit", "exit 3", None)) == (3, 1, 3), r)
    for n in ("view", "commit", "domains", "check", "agents", "autoclose-fetch"):
        P.save_job_state(n, {})
    sum_case(P, out, go)


def sum_case(P, out, go):
    """metis-1537: сумма одиночных таймаутов за сутки в pantheon jobs."""
    keep = P.load_schedule, P.parse_command
    P.save_job_state("agents", {"lone_at": [P.now() - 90000]})
    go("view", "exit 124")
    go("view", "true", None)
    go("view", "exit 124", None)
    go("commit", "exit 124")
    P.load_schedule = lambda *a, **k: {"job": [{"name": n, "command": "true", "every": 5, "class": "light"}
                                               for n in ("view", "commit", "agents")]}
    P.parse_command = lambda c: ["/bin/sh", "-c", c]
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            P.jobs_show()
    finally:
        P.load_schedule, P.parse_command = keep
    out("1537: pantheon jobs — одиночные таймауты за сутки суммой, старые не в счёт",
        "одиночные таймауты за сутки: 3 (view 2, commit 1)\n" in buf.getvalue(), buf.getvalue()[:400])


def cuts_cases(P, out):
    """metis-1014: 77 — исключение только для board; 20 раз подряд — одна тревога."""
    go = job_runner(P)
    out("1014: другая задача с кодом 77 — сбой", (r := go("view", "exit 77")) == (77, 1, 1), r)
    out("1629: у другой задачи счёта cuts в состоянии нет", "cuts" not in P.job_state("view"), P.job_state("view"))
    P.save_job_state("view", {"cuts": 0})  # осталось от прежнего кода
    go("view", "true", None)
    out("1629: прежний cuts у другой задачи снят", "cuts" not in P.job_state("view"), P.job_state("view"))
    cut_lines = lambda: len(lines(P, "бюджет времени кончился"))  # noqa: E731 — две строки случая
    before = cut_lines()
    P.save_job_state("board", {})
    got = [go("board", "exit 77", None) for _ in range(19)]
    out("1014: board, 19 раз по бюджету подряд — тихо, не сбой",
        got == [(77, 0, 0)] * 19 and cut_lines() == before, (got[-1], cut_lines() - before))
    go("board", "exit 77", None)
    out("1014: board, 20-й раз подряд — тревога", cut_lines() - before == 1, cut_lines() - before)
    go("board", "exit 77", None)
    out("1014: board, 21-й раз — без повтора", cut_lines() - before == 1, cut_lines() - before)
    go("board", "true", None)
    out("1014: board, удачный проход сбрасывает счёт", P.job_state("board").get("cuts") == 0, P.job_state("board"))


def run(lib, tag):
    """Случаи на lib/ (настоящей или копии с мутантом) → [(имя, ок, подробность)]."""
    env(tag)
    sys.path.insert(0, lib)
    P = importlib.import_module("pantheon")
    got = []

    def out(name, ok, detail=""):
        got.append((name, ok, detail))
    streak_cases(P, out)
    autoclose_cases(P, out)
    tail_cases(P, out)
    instr_cases(P, out)
    gh_cases(out, lib)
    jobs_cases(out, lib)
    timeout_cases(P, out)
    cuts_cases(P, out)
    return got


MUTANTS = {
    "77 — не сбой у любой задачи": ("jobs.py", 'name == "board" and rc == P.BUDGET_CUT', "rc == P.BUDGET_CUT"),
    "доска: тревога на каждом разе после 20": ("jobs.py", 'st["cuts"] == BOARD_CUTS:', 'st["cuts"] >= BOARD_CUTS:'),
    "cuts у каждой задачи": ("jobs.py", 'if name == "board":\n        board_cuts', "if True:\n        board_cuts"),
    "прежний cuts остаётся": ("jobs.py", 'st.pop("cuts", None)', "pass"),
    "доска: счёт не сбрасывается": ("jobs.py", "if cut else 0", 'if cut else int(st.get("cuts") or 0)'),
    "после таймаута другой код молчит": ("jobs.py", ' or (rc != 124 and bool(st.get("quiet_timeout")))', ""),
    "пометка таймаута не снимается": ("jobs.py", 'st.pop("quiet_timeout", None)', "pass"),
    "agents не в LOAD_JOBS": ("jobs.py", '"check", "agents", "autoclose-fetch"', '"check", "autoclose-fetch"'),
    "счётчик без срока суток": ("jobs.py", "if P.now() - t < 86400", "if True"),
    "счётчик без накопления": ("jobs.py", 'st["lone_at"] = lone_recent(st) + [P.now()]', 'st["lone_at"] = [P.now()]'),
    "без счётчика серии": ("pantheon.py", "return c >= n and alert_fold(", "return alert_fold("),
    "без свёртки inbox": ("pantheon.py", 'alert_fold("tail-" + k, f"{TAIL_TEXT[kind]}: {w}{tail}", "check", window=TAIL_FOLD_WINDOW)',
                          'alert(f"{TAIL_TEXT[kind]}: {w}{tail}", "check")'),
    "без свёртки autoclose-off": ("pantheon.py", 'alert_fold("autoclose-off", off, "pantheon-tick")',
                                  # прежний код целиком: alert_once снимался на каждой удаче (clear_once в else)
                                  'alert_once("autoclose-off", off, off, "pantheon-tick")\n    else:\n'
                                  '        clear_once("autoclose-off")'),
    "без свёртки инструкций": ("instructions.py", 'P.alert_fold("instr-long", ', 'P.alert_once("instr-long", ",".join(sorted(long_)), '),
    "без пола срока": ("jobs.py", 'TIMEOUT_FLOOR = {"check": 180}', "TIMEOUT_FLOOR = {}"),
    "без повтора gh": ("autoclose.py", "for attempt in (0, 1):", "for attempt in (1,):"),
    "net_error всегда нет": ("pantheon.py", "return bool(NET_ERR_RE.search(str(text)))", "return False"),
    "count=False сбрасывает серию": ("pantheon.py", "if c and count:", "if c:"),  # metis-1402, 1406
    "403 — сетевой сбой": ("pantheon.py", " and not AUTH_ERR_RE.search(str(text))", ""),  # metis-1407
}


def mutant(name):
    """Копия lib/ с подменой исходника; прогон случаев в отдельном процессе → код выхода (не 0 — мутант убит)."""
    fname, old, new = MUTANTS[name]
    lib = os.path.join(ROOT, "lib-" + str(sorted(MUTANTS).index(name)))
    shutil.copytree(LIB, lib, ignore=shutil.ignore_patterns("__pycache__"))
    src = open(os.path.join(lib, fname), encoding="utf-8").read()
    if old not in src:
        return None
    open(os.path.join(lib, fname), "w", encoding="utf-8").write(src.replace(old, new))
    r = subprocess.run([sys.executable, "-I", os.path.abspath(__file__), "--lib", lib], capture_output=True,
                       text=True, timeout=300)
    return r.returncode


def main():
    if sys.argv[1:2] == ["--lib"]:
        got = run(sys.argv[2], "mut")
        for name, ok, _ in got:
            print(("ok   " if ok else "FAIL ") + name)
        return 0 if all(ok for _, ok, _ in got) else 1
    try:
        for name, ok, detail in run(LIB, "real"):
            check(name, ok, detail)
        for name in MUTANTS:
            rc = mutant(name)
            check(f"мутант «{name}» убит (случаи краснеют)", rc not in (None, 0), f"код {rc}; None — подмена не нашлась")
    finally:
        shutil.rmtree(ROOT, ignore_errors=True)
    print(f"\n{sum(results)}/{len(results)} ok")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
