#!/usr/bin/env python3
"""Сборка и запуск окон: долги ядра одной пачкой (metis-0193, 0661, 0943, 0954, 0997, 1084, 1126, 1131, 1224, 1340) и
пересборка окна мастерской при старте. Каждый случай краснеет на откате своей правки.

Запуск: python3 -I plugins/pantheon/tests/test_core_windows.py
"""
import ast
import contextlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import types

_ROOT = os.path.realpath(tempfile.mkdtemp(prefix="corewin-"))
tempfile.tempdir = _ROOT
PLUGIN = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LIB = os.path.join(PLUGIN, "lib")
HOME = os.path.join(_ROOT, "home")
os.environ.update({"HOME": HOME, "PANTHEON_HOME": os.path.join(HOME, "ai", "pantheon"),
                   "PANTHEON_STATE": os.path.join(_ROOT, "state"), "PANTHEON_NO_NOTIFY": "1", "TMPDIR": _ROOT})
os.environ.pop("PANTHEON_ROLE", None)
os.makedirs(os.environ["PANTHEON_HOME"])
os.makedirs(os.environ["PANTHEON_STATE"])
results = []


def check(name, ok, info=None):
    results.append(bool(ok))
    print(("ok  " if ok else "FAIL") + " " + name + ("" if ok or info is None else "\n     " + str(info)[:600]))


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    sys.modules[name] = m
    spec.loader.exec_module(m)
    return m


def put(p, text=""):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as fh:
        fh.write(text)


def quiet(fn, *a):
    with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
        return fn(*a)


def swap_cases():
    """metis-0997: папку подменили ссылкой после ранних проверок — окно не запускается ни одним из путей."""
    g = P.start.__globals__  # имена sessions.py
    ran, stopped = [], []

    def folder(name):
        d = os.path.join(P.HOME, "projects", "swap-" + name)
        os.makedirs(d)
        return d

    def swap(d):
        os.rename(d, d + "-real")
        os.symlink(d + "-real", d)

    def run(argv, **kw):
        ran.append(argv)
        return types.SimpleNamespace(returncode=0, stdout="", stderr="")

    saved_p, saved_g, saved_run = dict(vars(P)), dict(g), subprocess.run
    subprocess.run = run
    sid = "abcdef01-1111"
    try:
        P.window_launch = lambda *a, **k: ["launch"]
        P.claude_bin = lambda: "claude"
        P.run_settings = lambda *a, **k: "run.json"
        P.allow_gate = lambda *a: None
        P.rm_previous = lambda *a, **k: None
        P.stop_copies = lambda name, live, why="": stopped.append(why)
        P.live_copies = lambda *a: []
        P.alert_fold_clear = lambda *a: None
        g["agents_snapshot"] = P.agents_snapshot = lambda *a: ([], "")
        g["start_agents"] = lambda dry: ([], 0, "")
        g["start_gate"] = lambda *a: (0, "")
        g["wait_name_free"] = lambda *a: None

        # --resume и respawn
        for case, hit in (("до respawn", True), ("контроль", False)):
            d = folder("resume-" + str(int(hit)))
            P.start_target = lambda *a, d=d: ("dir-s", "domain-coordinator", d, "dir-s", "задача")
            P.cwd_allow_problems = lambda *a, d=d, hit=hit: swap(d) if hit else 0
            ran.clear()
            alerts.clear()
            code = quiet(P._resume_session, "dir-s", {"id": "abcdef01", "sessionId": sid, "cwd": d}, "метка-" + case, "t")[0]
            q = os.path.join(P.path("push"), sid + ".txt")
            queued = os.path.exists(q) and "метка-" + case in open(q, encoding="utf-8").read()
            if hit:
                check("resume: папка подменена после cwd_allow_problems — ни respawn, ни --resume, очередь снята, тревога",
                      code == P.SKIPPED and not ran and not queued and "cwd-moved-dir-s" in alerts, (code, ran, queued, alerts))
            else:
                check("resume: папка на месте — respawn", code == 0 and ran == [["claude", "respawn", "abcdef01"]] and queued,
                      (code, ran, queued))

        # свежий старт: отказ до остановки копий и повторный перед запуском
        live = [{"name": "dir-s", "id": "abcdef02", "state": "working"}]
        P.live_copies = lambda *a: live
        for case in ("до остановки", "после остановки"):
            d = folder("fresh-" + str(len(case)))
            g["fresh_target"] = lambda *a, d=d: ("domain-coordinator", d, "run.json", "dir-s")
            if case == "до остановки":
                swap(d)
                P.stop_copies = lambda name, live, why="": stopped.append(why)
            else:
                P.stop_copies = lambda name, live, why="", d=d: (stopped.append(why), swap(d))
            ran.clear()
            stopped.clear()
            code = quiet(g["_fresh_start"], "dir-s", {"id": "abcdef02"}, "t", "t")
            check(f"свежий старт: папка подменена {case} — запуска нет" + (", копии не гасим" if not stopped else ""),
                  code == P.SKIPPED and not ran and bool(stopped) == (case == "после остановки"), (code, ran, stopped))

        # pantheon start
        P.live_copies = lambda *a: []
        d = folder("start")
        g["launch_snapshot"] = lambda *a, d=d: (swap(d), ([], ""))[1]
        ran.clear()
        code = quiet(g["_start_session"], "dir-s", "domain-coordinator", d, "dir-s", "задача", [], "t", False, False,
                     "run.json")
        check("start: папка подменена перед запуском — код 1, запуска нет", code == 1 and not ran, (code, ran))
    finally:
        subprocess.run = saved_run
        g.update(saved_g)
        for k, v in saved_p.items():
            setattr(P, k, v)


try:
    P = load("pantheon_corewin_test", os.path.join(LIB, "pantheon.py"))
    alerts = []
    P.alert_once = lambda key, *a, **k: alerts.append(key)

    # metis-0661: запись без startedAt не свежая
    check("just_listed: без startedAt — не свежая", not P.just_listed({}) and not P.just_listed({"startedAt": "?"}))
    check("just_listed: без startedAt, но реестр снят только что — свежая", P.just_listed({}, since=time.time()))

    # живое окно без startedAt не призрак: pid записи, pid в реестре демона, процесс в реестре имён; контроль — без них
    def ghost(rec, workers, reg=()):
        keep = P.sessions_registry, P.reg_same_process, P.roster_changed_at
        P.sessions_registry, P.reg_same_process, P.roster_changed_at = lambda: list(reg), lambda r: True, lambda: None
        a = dict({"id": "cccccccc", "sessionId": "cccccccc-1", "state": "working", "kind": "background"}, **rec)
        try:
            P.reconcile_agents([a], workers=workers)
        finally:
            P.sessions_registry, P.reg_same_process, P.roster_changed_at = keep
        return bool(a.get("ghost"))
    me = os.getpid()
    check("без startedAt: живой pid записи, воркер демона, процесс в реестре имён — не призрак; ничего из этого — призрак",
          not ghost({"pid": me}, {}) and not ghost({}, {"cccccccc": me}) and not ghost({}, {}, [{"jobId": "cccccccc"}])
          and ghost({}, {}))

    # metis-0193 п.2 и metis-0997: папка прежней сессии
    task = os.path.join(HOME, "ai", "workshop", "task")
    put(os.path.join(task, ".claude", "settings.json"), json.dumps({"permissions": {"allow": ["Bash(gh pr merge:*)"]}}))
    bad = quiet(P.cwd_allow_problems, "daedalus-x", {"cwd": task}, "workshop", os.path.join(HOME, "ai"), "t")
    check("cwd_allow_problems: мастерская — прежняя папка с allow gh pr merge не поднимается", bad == P.NO_WINDOW, bad)
    real = os.path.join(HOME, "projects", "real")
    os.makedirs(real)
    os.symlink(real, os.path.join(HOME, "projects", "linked"))
    alerts.clear()
    bad = quiet(P.cwd_allow_problems, "d", {"cwd": os.path.join(HOME, "projects", "linked")}, "domain-coordinator",
                real, "t")
    check("resume: папка сессии через ссылку — отказ и тревога", bad == P.NO_WINDOW and "cwd-link-d" in alerts,
          (bad, alerts))

    # metis-0997: «..», путь подменён, исключение корня, перепроверка перед запуском
    dots = os.path.join(HOME, "projects", "linked", "..", "real")
    folder = os.path.realpath(dots)
    check("launch_symlink: «..» в записи — отказ", P.launch_symlink([dots], folder) == dots)
    check("launch_symlink: ни одна запись не ведёт в папку — отказ", P.launch_symlink([real], real + "-x") == real + "-x")
    islink = os.path.islink
    top = os.sep + real.split(os.sep)[1]
    os.path.islink = lambda p: p == top or islink(p)
    try:
        check("launch_symlink: ссылка прямо под корнем (/var, /tmp) не в счёт", P.launch_symlink([real], real) == "")
    finally:
        os.path.islink = islink
    moved = os.path.join(HOME, "projects", "linked")
    check("launch_swapped: настоящая папка — пусто, ссылка или нет папки — причина; мастерская не судится",
          P.launch_swapped("domain-coordinator", real) == "" and P.launch_swapped("domain-coordinator", moved)
          and P.launch_swapped("domain-coordinator", real + "-x") and P.launch_swapped("workshop", moved) == "")
    swap_cases()

    # пересборка окна мастерской при старте
    built = []
    P.domains_build = lambda *a, **k: built.append(1)
    P.write_json(P.path("domains.json"), {"domains": {}, "workshop": os.path.join(HOME, "old-workshop")})
    start_target = P.start_target
    P.start_target = lambda *a: "стоп теста"
    quiet(P.start, ["workshop", "task", "--from", "zeus"])
    P.start_target = start_target
    check("start workshop: папка мастерской сменилась — окна пересобраны до запуска", built == [1], built)
    P.write_json(P.path("domains.json"), {"domains": {}, "workshop": P.workshop_dir()})
    quiet(P.start.__globals__["workshop_rebuild"])
    check("start workshop: папка та же — без пересборки", built == [1], built)

    # metis-1340: Bash окна не читает файлы с ключом context7
    rs = P.role_settings([real], None, [], os.path.join(_ROOT, "cache"), False, [])
    deny = rs["sandbox"]["filesystem"]["denyRead"]
    want = [os.path.join(P.HOME, x) for x in (".zshrc", ".claude.json", ".zshrc*", ".claude.json*",
                                               ".claude/backups/.claude.json*")]
    check("denyRead: ~/.zshrc, ~/.claude.json и их копии", all(x in deny for x in want), [x for x in want if x not in deny])
    check("правило Read — и копиям", "Read(~/.claude.json*)" in rs["permissions"]["deny"], rs["permissions"]["deny"][-12:])

    cj = os.path.join(P.HOME, ".claude.json")
    put(cj, "{}")
    os.chmod(cj, 0)
    closed = P.folder_trusted(real)
    os.chmod(cj, 0o600)
    check("folder_trusted: файл закрыт окну — папка не объявляется недоверенной; открыт и пуст — недоверенная",
          closed and not P.folder_trusted(real))

    # пересборка при переполнении: файл окна с прежними закреплениями остаётся, новые подпапки нужную не вытесняют
    root = os.path.join(_ROOT, "over")
    os.makedirs(os.path.join(root, "zz-keep", ".claude"))
    out = os.path.join(_ROOT, "out")
    os.makedirs(out)
    build = lambda: quiet(P.write_window, out, "dir-o", P.role_settings(  # noqa: E731
        [root], None, [], os.path.join(_ROOT, "cache"), False, []), [root])
    target = os.path.join(out, "dir-o.json")
    alerts.clear()
    first = build()
    old = open(target, encoding="utf-8").read()
    check("в пределе — окно собрано, нужная подпапка закреплена", first and "/zz-keep/.claude/settings.json" in old)
    for i in range(P.NESTED_PINS_MAX):
        os.makedirs(os.path.join(root, f"a{i:04}", ".claude"))
    check("сверх предела — отказ с тревогой, прежний файл цел (нужная подпапка не вытеснена)",
          build() is False and open(target, encoding="utf-8").read() == old and "nested-pins-dir-o" in alerts, alerts)
    check("nested_pins список не режет", sum("/.claude/settings.json" in x for x in P.nested_pins(root))
          == P.NESTED_PINS_MAX + 1)
    load_grants = P.grants_load
    P.grants_load = lambda *a, **k: ([{"window": "dir-g", "write": [root]}], [], [], [])
    refused = quiet(P.write_window, out, "dir-g", {}, [])
    P.grants_load = load_grants
    check("сверх предела в выданной записи (grants) — тоже отказ", refused is False and "nested-pins-dir-g" in alerts)

    # metis-1084: [excluded] policy.toml
    ok = "~/.local/bin/mailkeeper"
    exe = os.path.join(P.HOME, ".local", "bin", "mailkeeper")
    check("window_excluded: программа из ~/.local/bin — сама и с аргументами; без раздела — пусто",
          P.window_excluded("m", {"excluded": {"m": [ok]}}) == [exe, exe + " *"] and P.window_excluded("m", {}) == [])
    worse = ["*", "~/.local/bin/*", "~/.local/bin/mailkeeper *", "~/.local/bin/sub/x", "~/.local/bin/python3.14",
             "~/.local/bin/claude", "~/.local/bin/uvx", "~/bin/x", "mailkeeper", "~/.local/bin/..", 7,
             *("~/.local/bin/" + t for t in ("heavy", "fish", "ksh", "tcsh", "ssh", "make", "Python3.14", "SSH", "zsh"))]
    got = quiet(P.window_excluded, "m", {"excluded": {"m": worse}})
    check("window_excluded: шаблон, аргументы, интерпретатор, чужая папка — не берутся", got == [], got)

    # выпуск встал без [excluded] — строка в pantheon check
    put(exe, "x")
    P.write_json(P.path("domains.json"), {"domains": {"metis-pantheon": [real]}})

    def checked(policy):
        put(os.path.join(P.HOME, ".claude", "pantheon", "policy.toml"), policy)
        with contextlib.redirect_stdout(io.StringIO()) as buf, contextlib.redirect_stderr(io.StringIO()):
            P.check_excluded()
        return buf.getvalue()
    check("check: программа есть, а в [excluded] её нет — строка с командой; есть — тихо",
          "policy set excluded metis-pantheon" in checked("") and "policy set" in checked(
              f'[excluded]\nmetis-pantheon = "{ok}"\n') and checked(f'[excluded]\nmetis-pantheon = ["{ok}"]\n') == "")

    # metis-1126: перенос пакетов без права записи — не тревога
    res = {"from": "/x", "copied": [], "kept": [], "map": [], "failed": ["dir-x"]}
    migrate = P.packs_migrate
    P.packs_migrate = lambda *a, **k: dict(res)
    parent = os.path.dirname(P.PACKS)
    os.makedirs(parent, exist_ok=True)
    os.chmod(parent, 0o500)
    alerts.clear()
    code = quiet(P.packs_migrate_cmd, ["migrate"], True)
    os.chmod(parent, 0o700)
    check("нет права записи — без packs-migrate-failed", code == 1 and not alerts, (code, alerts))
    quiet(P.packs_migrate_cmd, ["migrate"], True)
    check("право есть, пакет не перенесён — тревога", alerts == ["packs-migrate-failed"], alerts)
    P.packs_migrate = migrate

    # metis-1131: оборванный перенос — тревога
    put(os.path.join(P.PACKS, P.PACKS_LOCAL.MARK), "{}")
    put(os.path.join(P.PACKS, ".dir-x.linking"))
    P.write_json(P.path("domains.json"), {"domains": {"dir-x": [real]}})
    alerts.clear()
    quiet(P.window_flags, "dir-x")
    check("отметка .linking при запуске окна — тревога", "pack-linking-dir-x" in alerts, alerts)

    # metis-0943: __all__ модулей _attach не перекрывает имена сборки и запуска окна
    G = load("merge_gate_corewin", os.path.join(os.path.dirname(PLUGIN), "guard", "hooks", "merge_gate.py"))
    src = open(os.path.join(LIB, "pantheon.py"), encoding="utf-8").read()
    closure = G._defs_closure(src)[1]
    exported = {}
    for st in ast.parse(src).body:
        if isinstance(st, ast.Expr) and isinstance(st.value, ast.Call) and getattr(st.value.func, "id", "") == "_attach":
            mod = st.value.args[0].value
            for n in ast.parse(open(os.path.join(LIB, mod + ".py"), encoding="utf-8").read()).body:
                if isinstance(n, ast.Assign) and any(getattr(t, "id", "") == "__all__" for t in n.targets):
                    exported.update(dict.fromkeys(ast.literal_eval(n.value), mod))
    check("замыкание сборки посчитано и модули _attach найдены",
          {"sandbox_build", "window_launch"} <= set(closure) and len(exported) > 20, (len(closure), len(exported)))
    check("имена сборки окна не приходят из __all__ модулей _attach (модуль вне ядра подменил бы функцию ядра)",
          not set(exported) & set(closure), {k: v for k, v in exported.items() if k in closure})

    # metis-0954: запуск читателя из read.py прав не даёт
    put(os.path.join(P.HOME, ".claude", "agents", "r.md"), "---\nmodel: haiku\ntools: Bash, Write\n---\nчитай\n")
    R = P.read_mod()
    R.reader_prompt = lambda req: "вопрос"
    argv = R.reader_argv({}, "r")
    flags = [a for a in argv[1:-1] if a.startswith("-")]
    agent = json.loads(argv[argv.index("--agents") + 1])["r"]
    check("читатель: только -p, сужающие флаги и свой агент; инструменты — Read, Grep, Glob (не из файла агента)",
          flags == ["-p", "--restricted", "--agents", "--agent", "--tools", "--no-session-persistence",
                    "--strict-mcp-config"] and argv[argv.index("--tools") + 1] == "Read,Grep,Glob"
          and agent["tools"] == ["Read", "Grep", "Glob"] and set(agent) == {"description", "prompt", "tools", "model"},
          (flags, agent))
finally:
    shutil.rmtree(_ROOT, ignore_errors=True)

print(f"\n{sum(results)} из {len(results)} прошли")
sys.exit(0 if results and all(results) else 1)
