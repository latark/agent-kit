#!/usr/bin/env python3
"""Размер песочницы окон (15.10, hq: 4359 путей, профиль Seatbelt > 64 КБ — Bash штаба не запускался).

Запуск: python3 -I plugins/pantheon/tests/test_sandbox_size.py  (код выхода 0 — все прошли)
Проверяет на временных папках (HOME, PANTHEON_*, PANTHEON_CLAUDE_TMP — подменены, настоящие не трогаются):
- список запретов штаба не растёт с числом папок в /tmp/claude-<uid>: 50 и 5000 папок дают одинаковый hq.json;
- чужие папки закрыты и песочницей, и правилом Read; свои (папка штаба и его worktree) и временные файлы\n  в корне $TMPDIR (heredoc, mktemp) — открыты;
- предохранитель: окно с песочницей больше предела не пересобирается, приходит одна тревога.
"""
import atexit
import json
import os
import re
import shutil
import subprocess
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _py311 import PY311, mkroot  # CLI pantheon — только на Python 3.11+; mkroot — корень временных папок (metis-0743)

LIB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lib", "pantheon.py")
RUN_PY = os.path.join(os.path.dirname(LIB), "run.py")  # загрузчик, как bin/pantheon: .pyc (metis-0544)
ROOT = os.path.realpath(mkroot("sandbox-size-test-"))
atexit.register(shutil.rmtree, ROOT, True)
dash = lambda p: re.sub(r"[^A-Za-z0-9]", "-", os.path.realpath(p))  # noqa: E731


def glob_re(g, sandbox=False):
    """Шаблон пути Claude Code → regex: «**» — любые папки, «*» — внутри одного имени. sandbox — как запрет-шаблон
    denyRead и denyWrite в Seatbelt (Claude Code 2.1.300): хвост «/**» срезан, к шаблону дописано «(/.*)?» —
    совпадает и всё поддерево. denyWrite сверен живой пробой на 2.1.319 (metis-0286, PR #287): «<p>*» закрывает
    mv и rm -rf папки и запись вглубь (s1/scratchpad/f.txt), «<p>*/*» — запись вглубь, но не mv папки."""
    if sandbox and g.endswith("/**"):
        g = g[:-3]
    out, i = "", 0
    while i < len(g):
        if g.startswith("/**", i):
            out, i = out + "(/.*)?", i + 3
        elif g[i] == "*":
            out, i = out + "[^/]*", i + 1
        else:
            out, i = out + re.escape(g[i]), i + 1
    return re.compile(out + "(/.*)?")


# что закрыто штабу — только [hq] policy.toml (metis-0182); здесь выдуманный проект выгрузок law-feed
HQ_SECTION = ('[hq]\nclosed_dirs = ["~/projects/law-feed/cache", "~/projects/law-feed/inbox"]\n'
              'closed_collections = ["notes"]\n')


def setup(tmp):
    home, state = os.path.join(tmp, "pantheon"), os.path.join(tmp, "state")
    os.makedirs(home)
    open(os.path.join(home, "directions.toml"), "w").write(
        '[[direction]]\nname = "athena-shop"\nfolders = ["~/projects/br"]\n')
    os.makedirs(os.path.join(tmp, "projects", "br"))
    os.makedirs(os.path.join(tmp, ".claude", "pantheon"))
    open(os.path.join(tmp, ".claude", "pantheon", "policy.toml"), "w").write(HQ_SECTION)
    tasks = os.path.join(tmp, "ctmp", f"claude-{os.getuid()}")
    os.makedirs(tasks)
    env = {"PATH": os.environ["PATH"], "HOME": tmp, "PANTHEON_HOME": home, "PANTHEON_STATE": state,
           "PANTHEON_CLAUDE_TMP": tasks, "PANTHEON_NO_NOTIFY": "1"}
    return home, state, tasks, env


def build(env):
    return subprocess.run([PY311, "-I", RUN_PY, "domains", "build"], env=env, capture_output=True, text=True,
                          timeout=120)


def main():
    results = []

    def check(name, cond):
        cond = bool(cond)
        results.append(cond)
        print(("ok  " if cond else "FAIL") + " " + name)

    tmp = os.path.join(ROOT, "a")
    os.makedirs(tmp)
    home, state, tasks, env = setup(tmp)
    own = dash(home)
    projects = os.path.join(tmp, ".claude", "projects")
    mine = [own, own + "--claude-worktrees-x"]
    foreign = [dash(tmp) + "-projects-br", dash(tmp), own + "-view", "-private-tmp-x", "tick-test-ab12", "zz"]
    for n in mine + foreign:
        os.makedirs(os.path.join(tasks, n))
        os.makedirs(os.path.join(projects, n, "s1", "tool-results"))
    for i in range(50):
        os.makedirs(os.path.join(tasks, f"guard-test-{i:05d}"))
    for n in ("cfgcheck-00000", "watch-test-00000"):
        os.makedirs(os.path.join(tasks, n))
    # metis-0286: запись в папки чужих сессий CLAUDE_TMP. Окно направления athena-shop — папка ~/projects/br; свои —
    # она, её worktree и подпапки; чужие — общий префикс имени (brx), префикс своего имени (b), символ шаблона
    br = dash(os.path.join(tmp, "projects", "br"))
    os.makedirs(os.path.join(tmp, "projects", "workshop"))
    wk = dash(os.path.join(tmp, "projects", "workshop"))
    w_mine = [br, br + "--claude-worktrees-dev-1", br + "-app"]
    w_foreign = [br + "x", br[:-1], dash(tmp) + "-projects-q[x", wk + "-t1", own]
    w_temp = ["merge-root-ab12", "pytest-of-u", "tsx-501", "tmp.Xy12ab", "a[b"]  # не сессии: временные папки окон
    w_odd = br[:-1] + "[r"  # расходится со своим ровно на «[» — шаблоном не выразить
    # окно Гестии (Д1 argus): папка запуска — её кэш (sessions.py), не папка направления
    hs = dash(os.path.join(tmp, "Library", "Caches", "pantheon-sandbox", "hestia"))
    for n in w_mine + w_foreign + w_temp + [w_odd, dash(tmp) + "-projects-zz00000", hs]:
        os.makedirs(os.path.join(tasks, n), exist_ok=True)
    r = build(env)
    hq1 = json.load(open(os.path.join(state, "settings", "hq.json")))
    fs = hq1["sandbox"]["filesystem"]
    check("сборка прошла, hq.json собран", r.returncode == 0 and fs["denyRead"])
    sa1 = json.load(open(os.path.join(state, "settings", "athena-shop.json")))
    # metis-1253: у окна вопросов срока нет (решение владельца 15.11); письмо сессии другого класса режима Зевс держит
    # без срока; bypass закрыт каждому окну — класс режима у всех один
    wins = {f: json.load(open(os.path.join(state, "settings", f))) for f in os.listdir(os.path.join(state, "settings"))
            if f.endswith(".json")}
    open_bypass = sorted(f for f, w in wins.items()
                         if (w.get("permissions") or {}).get("disableBypassPermissionsMode") != "disable")
    check(f"metis-1253: окно вопросов без срока, письма Зевсу без срока, bypass закрыт всем окнам (открыт: {open_bypass})",
          "askUserQuestionTimeout" not in hq1 and hq1.get("dialogExpiry") == "never" and "dialogExpiry" not in sa1
          and len(wins) >= 2 and not open_bypass)
    check("имя с символом шаблона не закрыто, а названо в выводе сборки; битого шаблона в denyWrite нет",
          "[r" in r.stderr and not any("[" in x for x in sa1["sandbox"]["filesystem"]["denyWrite"]))

    for i in range(2000):  # чужие сессии на те же префиксы, что при первой сборке: «-…-projects-z*», «-private-tmp-x*»
        os.makedirs(os.path.join(tasks, f"{dash(tmp)}-projects-zz{i:05d}"), exist_ok=True)
        os.makedirs(os.path.join(tasks, f"-private-tmp-x{i:05d}"))
    for i in range(50, 5000):
        os.makedirs(os.path.join(tasks, f"guard-test-{i:05d}"))
    for i in range(1, 300):
        os.makedirs(os.path.join(tasks, f"cfgcheck-{i:05d}"))
        os.makedirs(os.path.join(tasks, f"watch-test-{i:05d}"))
    r = build(env)
    hq2 = json.load(open(os.path.join(state, "settings", "hq.json")))
    fs2 = hq2["sandbox"]["filesystem"]
    size = len(json.dumps(fs2["denyRead"]) + json.dumps(hq2["permissions"]["deny"]))
    print(f"     denyRead {len(fs2['denyRead'])} путей, deny {len(hq2['permissions']['deny'])}, {size} байт")
    check("5600 папок в /tmp/claude-<uid>: denyRead и правила Read штаба те же, что при 50 (не O(n))",
          r.returncode == 0 and fs2["denyRead"] == fs["denyRead"]
          and hq2["permissions"]["deny"] == hq1["permissions"]["deny"]
          and len(fs2["denyRead"]) < 98)  # metis-1333: +13 секретов окна (было < 80); metis-1340: +5

    sa2 = json.load(open(os.path.join(state, "settings", "athena-shop.json")))
    dw = sa2["sandbox"]["filesystem"]["denyWrite"]
    tmp_dw = [x for x in dw if x.startswith(tasks + "/")]
    print(f"     athena-shop: denyWrite {len(dw)} путей, из них CLAUDE_TMP {len(tmp_dw)}, {len(json.dumps(dw))} байт")
    # сравнение — только записей CLAUDE_TMP: память ролей (agent-memory) появляется после первой сборки
    tmp_dw1 = [x for x in sa1["sandbox"]["filesystem"]["denyWrite"] if x.startswith(tasks + "/")]
    check("окно направления: 4000 новых чужих сессий в CLAUDE_TMP — denyWrite тот же, что до них (не O(n))",
          r.returncode == 0 and tmp_dw == tmp_dw1 and 0 < len(tmp_dw) < 40)
    def wr_closed(w, p):
        return any(glob_re(x, sandbox=True).fullmatch(p) for x in w["sandbox"]["filesystem"]["denyWrite"])

    def inside(n):
        return [os.path.join(tasks, n, "x.sock"), os.path.join(tasks, n, "s1", "scratchpad", "f.txt")]

    def named(n):  # mv и rm -rf папки — запись её имени в корне CLAUDE_TMP (Б1 argus: `mv <чужая> tmp.moved`)
        return [os.path.join(tasks, n)]
    check("окно направления: запись в папки чужих сессий закрыта — общий префикс имени, префикс своего, «q[x», "
          "мастерская, штаб, новые после сборки",
          all(wr_closed(sa2, p) for n in w_foreign + [f"{dash(tmp)}-projects-zz01999", "-private-tmp-x01999"]
              for p in inside(n)))
    check("окно направления: имя чужой папки сессии закрыто — mv и rm -rf её нет, новую на чужой префикс не создать",
          all(wr_closed(sa2, p) for n in w_foreign + [f"{dash(tmp)}-projects-zz01999", f"{dash(tmp)}-projects-zz-new"]
              for p in named(n)))
    check("окно направления: свои папки (папка направления, её worktree и подпапка) открыты на запись, их имена "
          "тоже — mv, rm и новая worktree или подпапка",
          not any(wr_closed(sa2, p) for n in w_mine + [br + "--claude-worktrees-new", br + "-new"]
                  for p in inside(n) + named(n)))
    check("окно направления: корень CLAUDE_TMP, файлы в нём и временные папки окон (tmp.*, mkdtemp, pytest, tsx) "
          "открыты вместе с именами; имя на символе шаблона не закрыто",
          not any(wr_closed(sa2, p) for p in [os.path.join(tasks, "zshAbC123"), os.path.join(tasks, "tmp.new1")]
                  + [q for n in w_temp + [w_odd] for q in inside(n) + named(n)]))
    hsw = json.load(open(os.path.join(state, "settings", "hestia.json")))
    check("Гестия: своя папка сессии (кэш окна — папка запуска) открыта, сессия направления закрыта",
          not any(wr_closed(hsw, p) for p in inside(hs) + named(hs))
          and all(wr_closed(hsw, p) for p in inside(br) + named(br)))
    # Д3 argus: имя папки сессии Claude Code даёт по настоящему пути — своя папка, переданная ссылкой, открыта
    link_br, link_home = os.path.join(tmp, "br-link"), os.path.join(tmp, "home-link")
    os.symlink(os.path.join(tmp, "projects", "br"), link_br)
    os.symlink(tmp, link_home)
    code = ("import importlib.util, json, sys\n"
            "s = importlib.util.spec_from_file_location('p', sys.argv[1]); m = importlib.util.module_from_spec(s)\n"
            "s.loader.exec_module(m); print(json.dumps(m.tmp_deny_write([sys.argv[2]], [sys.argv[3]])))\n")
    r = subprocess.run([PY311, "-I", "-c", code, LIB, link_br, link_home], env=env, capture_output=True, text=True,
                       timeout=60)
    lw = {"sandbox": {"filesystem": {"denyWrite": json.loads(r.stdout or "[]")}}}
    check("папка окна и папка запуска ссылкой: свои сессии (по настоящему пути) открыты, чужая закрыта",
          r.returncode == 0 and lw["sandbox"]["filesystem"]["denyWrite"]
          and not any(wr_closed(lw, p) for n in w_mine + [dash(tmp)] for p in inside(n) + named(n))
          and all(wr_closed(lw, p) for p in inside(br + "x") + named(br + "x")))
    wsh = json.load(open(os.path.join(state, "settings", "workshop.json")))
    check("мастерская: папка задачи ~/projects/workshop/<задача> открыта, сессия направления закрыта",
          not any(wr_closed(wsh, p) for p in inside(wk + "-t1")) and all(wr_closed(wsh, p) for p in inside(br)))
    hqw = json.load(open(os.path.join(state, "settings", "hq.json")))
    check("штаб: своя папка и worktree открыты на запись, сессия направления закрыта",
          not any(wr_closed(hqw, p) for n in mine for p in inside(n)) and all(wr_closed(hqw, p) for p in inside(br)))
    jobs = [f for f in sorted(os.listdir(os.path.join(state, "settings"))) if f.startswith("job-")]
    job = json.load(open(os.path.join(state, "settings", jobs[0]))) if jobs else {"sandbox": {"filesystem": {}}}
    check("задача расписания: папка запуска ~ открыта (без поддерева), сессия направления закрыта",
          jobs and not any(wr_closed(job, p) for p in inside(dash(tmp)))
          and all(wr_closed(job, p) for p in inside(br)))

    deny_sb = [glob_re(x, sandbox=True) for x in fs2["denyRead"] if x.startswith("/")]
    deny_sb += [glob_re("/" + x[len("Read(//"):-1], sandbox=True) for x in hq2["permissions"]["deny"]
                if x.startswith("Read(//")]  # правила Read Claude Code вливает в песочницу
    deny_rd = [glob_re("/" + x[len("Read(//"):-1]) for x in hq2["permissions"]["deny"] if x.startswith("Read(//")]
    deny_rd += [glob_re(os.path.join(tmp, x[len("Read(~/"):-1])) for x in hq2["permissions"]["deny"]
                if x.startswith("Read(~/")]

    sb_closed = lambda p: any(m.fullmatch(p) for m in deny_sb)  # noqa: E731

    rd_closed = lambda p: any(m.fullmatch(p) for m in deny_rd)  # noqa: E731
    junk = [f"guard-test-{i:05d}" for i in (0, 4999)] + ["cfgcheck-00001", "watch-test-00299"]
    others = [os.path.join(tasks, n, "s", "tasks", "b1.output") for n in foreign + junk]
    check("чужие выводы в /tmp/claude-<uid> (сессии, мусор тестов) закрыты песочницей и правилом Read",
          all(sb_closed(p) and rd_closed(p) for p in others))
    ours = [os.path.join(tasks, n, "s", "tasks", "b1.output") for n in mine]
    br = os.path.realpath(os.path.join(tmp, "projects", "br"))
    check("свои выводы штаба и его worktree открыты и песочницей, и правилом Read; в allowRead — только .git, "
          "README.md и AGENTS.md проекта направления (metis-0771)",
          all(not sb_closed(p) and not rd_closed(p) for p in ours)
          and fs2.get("allowRead") == [br + "/.git", br + "/README.md", br + "/AGENTS.md"])
    # корень CLAUDE_TMP — $TMPDIR песочницы: heredoc zsh ($TMPPREFIX=$TMPDIR/zsh), mktemp, tempfile (argus 15.10)
    roots = [os.path.join(tasks, n) for n in ("zshAbC123", "tmp.Xy12ab", "tmpk3j_x9", "guard-test-x.log", "a.txt")]
    roots += [os.path.join(tasks, n, "f.txt") for n in ("tmp.Zeus1", "tmpk3j_x9", "tmp")]  # mktemp -d, mkdtemp
    check("временные файлы и папки штаба в корне $TMPDIR (heredoc, mktemp, mktemp -d, mkdtemp) читаются",
          all(not sb_closed(p) and not rd_closed(p) for p in roots))
    check("чужие папки на «t» (tick-test-*) закрыты, шаблон не задевает tmp*",
          sb_closed(os.path.join(tasks, "tick-test-ab12", "x")) and rd_closed(os.path.join(tasks, "tick-test-ab12", "x")))
    check("tool-results: чужие закрыты правилом Read, свои — нет",
          all(rd_closed(os.path.join(projects, n, "s1", "tool-results", "x.txt")) for n in foreign)
          and not any(rd_closed(os.path.join(projects, n, "s1", "tool-results", "x.txt")) for n in mine))
    # P0-1 (metis-0060): сырые выгрузки (cache, inbox) из [hq].closed_dirs штабу закрыты — песочница и правило Read
    raw = "projects/law-feed"
    tg = (f"~/{raw}/cache", f"~/{raw}/inbox")
    check("окно штаба: сырые выгрузки cache и inbox — в denyRead песочницы и в правилах Read",
          all(x in fs2["denyRead"] and f"Read({x}/**)" in hq2["permissions"]["deny"] for x in tg)
          and all(os.path.join(tmp, x[2:]) in fs2["denyRead"] for x in tg))
    deny_tg = [glob_re(os.path.join(tmp, x[len("Read(~/"):-1])) for x in hq2["permissions"]["deny"]
               if x.startswith(f"Read(~/{raw}")]
    check("окно штаба: файл выгрузки cache/telegram/… закрыт правилом Read, папка src/ — нет",
          any(m.fullmatch(os.path.join(tmp, raw, "cache/telegram/ch.json")) for m in deny_tg)
          and not any(m.fullmatch(os.path.join(tmp, raw, "src/a.py")) for m in deny_tg))
    sa = json.load(open(os.path.join(state, "settings", "athena-shop.json")))
    check("окно направления: сырые выгрузки штабу закрыты, координатору — нет",
          not any(raw in x for x in sa["sandbox"]["filesystem"]["denyRead"]))
    gm = [g["matcher"] for w in (hq2, sa) for g in w["hooks"]["PreToolUse"]
          if any("guard.py" in h.get("command", "") for h in g.get("hooks") or [])
          and "chrome-devtools" not in g["matcher"]]  # без хука agents.py (P0-6)
    check("строгий guard окон штаба и направления: matcher с Agent|Task|Skill (hq-telegram, chiron)",
          len(gm) == 2 and all({"Agent", "Task", "Skill", "Bash", "Read"} <= set(m.split("|")) for m in gm))
    # metis-0894: личные папки — me, Self, Areas, People (PERSONAL), два ключа git-crypt и owner-log: 7 путей, каждый
    # в двух видах («~/…» и настоящий путь, _deny_forms) = 14; плюс 4 шаблона notifier и 4 служебные папки окон.
    # Было 16, стало 22: рост — по два запрета на каждый новый личный путь, размножения нет (дублей нет).
    # metis-1333 (К1): +14 секретов каждому окну — Связка, 7 папок (SECRET_HOME_DIRS, с ревью — и ~/.zsh_sessions) и
    # 6 файлов (WINDOW_SECRET_FILES); корень теста — настоящий путь, поэтому у каждого одна форма: 22 → 36.
    # metis-1287: +1 — STATE/outside/run-allow.toml, 7-й файл WINDOW_SECRET_FILES: 37.
    # ~/.config/*-dev и [window_secrets] в HOME теста нет — они не считаются. Порог 43 прежний: запас 6 путей на
    # ключи проектов установки; десятки и сотни записей — это уже раздувание
    dr = sa["sandbox"]["filesystem"]["denyRead"]
    # metis-1346: к ним добавился белый список HOME — шаблоны «~/<префикс>*» на каждое не открытое имя (в настоящем HOME
    # ~150 шаблонов × 2 вида); без него в HOME теста запретов < 43, как раньше. Дальше растёт не число папок, а число
    # разных первых букв: проверяет home_whitelist
    dr_other = [x for x in dr if not x.endswith("*") or "/ai/knowledge" in x]
    check("окно направления: allowRead нет, запретов чтения вне белого списка HOME — единицы (координаторы не раздуваются)",
          "allowRead" not in sa["sandbox"]["filesystem"] and len(dr_other) < 43 and len(dr) < 120)
    check("окно направления: в denyRead нет дублей, личные me/Self/Areas/People закрыты («~/…» и настоящий путь)",
          len(dr) == len(set(dr)) and all(f"~/ai/knowledge/{x}" in dr and os.path.realpath(os.path.join(tmp, "ai/knowledge", x)) in dr
                                          for x in ("me", "Self", "Areas", "People")))

    # [hq] (metis-0182): без раздела — штабу из policy ничего не закрыто; битый раздел — окно штаба не пересобрано,
    # прежний файл на месте, одна тревога; остальные окна собираются; исправили — пересобрано, тревога снята
    pol = os.path.join(tmp, ".claude", "pantheon", "policy.toml")
    hq_path = os.path.join(state, "settings", "hq.json")
    open(pol, "w").write("")
    r = build(env)
    hq3 = json.load(open(hq_path))
    check("[hq] нет — окно штаба собрано, папок из policy в запретах нет (в коде своих нет)",
          r.returncode == 0 and not any("law-feed" in x for x in hq3["sandbox"]["filesystem"]["denyRead"])
          and not any("law-feed" in x for x in hq3["permissions"]["deny"]))
    open(pol, "w").write(HQ_SECTION)
    build(env)
    before = open(hq_path).read()
    al = lambda: open(os.path.join(home, "alerts.md")).read() if os.path.exists(os.path.join(home, "alerts.md")) else ""  # noqa: E731
    n0 = al().count("окно Пританея не пересобрано")
    for text in ('[hq]\nclosed_dirs = "~/projects/law-feed/cache"\n', '[hq]\nclosed_collections = ["a", 1]\n',
                 '[hq]\nclosed_dirs = ["projects/law-feed"]\n', 'hq = 1\n', '[hq\n'):
        open(pol, "w").write(text)
        os.remove(os.path.join(state, "settings", "athena-shop.json"))
        r = build(env)
        check(f"[hq] битый ({text.splitlines()[-1][:30]}) — окно штаба прежнее, окно направления собрано",
              r.returncode == 0 and open(hq_path).read() == before
              and os.path.exists(os.path.join(state, "settings", "athena-shop.json")))
    build(env)  # тот же битый — повтор молчит
    check("[hq] битый: тревога на каждое новое состояние, повтор того же — без тревоги",
          al().count("окно Пританея не пересобрано") - n0 == 5)
    open(pol, "w").write(HQ_SECTION.replace("inbox", "outbox"))
    build(env)
    hq4 = json.load(open(hq_path))
    check("[hq] исправлен — окно штаба пересобрано по новому разделу",
          "~/projects/law-feed/outbox" in hq4["sandbox"]["filesystem"]["denyRead"]
          and "~/projects/law-feed/inbox" not in hq4["sandbox"]["filesystem"]["denyRead"])
    # metis-0771: allowRead сильнее denyRead — исключения проекта не открывают то, что закрыто целиком
    for closed in ('"~/projects/br"', '"~/projects/b*"', '"~/projects"'):
        open(pol, "w").write(HQ_SECTION.replace('"~/projects/law-feed/cache"', closed))
        r = build(env)
        hq5 = json.load(open(hq_path))["sandbox"]["filesystem"]
        check(f"0771: closed_dirs {closed} закрывает проект — его .git, README.md, AGENTS.md в allowRead нет",
              r.returncode == 0 and "allowRead" not in hq5 and closed.strip('"') in hq5["denyRead"])

    # предохранитель: песочница направления больше предела — файл не переписан, одна тревога; вернулась в предел —
    # пересобран и тревога снова возможна
    pol = os.path.join(tmp, ".claude", "pantheon", "policy.toml")
    big = ", ".join(f'"~/private/{"x" * 40}-{i}"' for i in range(1500))
    open(pol, "w").write(f"[private]\npaths = [{big}]\n")
    before = open(os.path.join(state, "settings", "athena-shop.json")).read()
    r1, _ = build(env), build(env)
    alerts = open(os.path.join(home, "alerts.md")).read() if os.path.exists(os.path.join(home, "alerts.md")) else ""
    after = open(os.path.join(state, "settings", "athena-shop.json")).read()
    check("предохранитель: окно больше предела не пересобрано, прежний файл на месте, одна тревога",
          after == before and alerts.count("песочница окна athena-shop") == 1 and "не пересобрано" in r1.stderr)
    open(pol, "w").write('[private]\npaths = ["~/private/one"]\n')
    build(env)
    sa = json.load(open(os.path.join(state, "settings", "athena-shop.json")))
    open(pol, "w").write(f"[private]\npaths = [{big}]\n")
    build(env)
    alerts = open(os.path.join(home, "alerts.md")).read()
    check("предохранитель: в пределе окно пересобрано; новый выход за предел — новая тревога",
          "~/private/one" in sa["sandbox"]["filesystem"]["denyRead"] and alerts.count("песочница окна athena-shop") == 2)

    home_whitelist(check)
    print(f"{sum(results)} из {len(results)} прошли")
    return 0 if all(results) else 1


HOME_FILES = (".gitconfig", ".zshrc", ".zprofile", ".zshenv", ".netrc", ".npmrc", ".git-credentials", ".zsh_history",
              ".bash_history", ".claude.json", ".claude.json.backup", ".zcompdump-host", ".config/git/credentials")


def home_whitelist(check):
    """metis-1346: окно читает домашнюю папку по белому списку (HOME_READ_OPEN). В HOME теста есть и то, что окну
    открыто (папки окна, инструменты), и то, что закрыто (Documents, Desktop, Downloads, Library/Mail, чужие точки),
    и секреты. Каждый путь проверяется шаблонами denyRead окна так же, как их применяет песочница (glob_re)."""
    tmp = os.path.join(ROOT, "w")
    os.makedirs(tmp)
    home, state, tasks, env = setup(tmp)
    closed = ["Documents", "Desktop", "Downloads", "Library/Mail", "Library/Messages", "Library/Application Support",
              "Library/Caches/com.apple.Safari", "Movies", "Pictures", "Public", "other-folder", ".bankcode", ".3T",
              ".anydesk", ".docker", ".supabase", ".mcp-auth", ".config/qmd", ".config/sessync", ".local/state/sessync",
              ".local/share/mailkeeper", ".cache/huggingface", ".claude-sync-backup", ".Trash",
              ".claude.json.backup"]  # копия с ключом context7 (metis-1340)
    opened = ["ai/pantheon", "ai/knowledge", "projects/br", ".claude/settings.json", ".claude/plugins",
              ".nvm/versions/node", ".gitconfig", ".zprofile", ".zshenv",
              ".zcompdump-host", ".config/git/config", ".config/uv", ".local/bin", ".local/share/uv/python",
              ".local/share/pantheon/current", ".local/share/claude", ".local/state/pantheon", ".cache/uv",
              ".cache/node/corepack", ".cache/pantheon/hookd", "Library/pnpm/store", "Library/Preferences",
              "Library/Caches/pantheon-sandbox/athena-shop", "Library/LaunchAgents"]
    secrets = [".ssh", ".config/gh", ".config/cdp-daemon", ".claude/daemon", "Library/Keychains", ".netrc", ".npmrc",
               ".git-credentials", ".config/git/credentials", ".config/someproj-dev", ".zsh_sessions", ".zsh_history",
               ".bash_history", ".zshrc", ".claude.json"]
    for rel in closed + opened + secrets:
        d = os.path.join(tmp, rel)
        os.makedirs(os.path.dirname(d), exist_ok=True)
        if rel in HOME_FILES:
            open(d, "w").close()
        else:
            os.makedirs(d, exist_ok=True)
    r = build(env)
    check("1346: сборка с настоящим набором папок HOME прошла", r.returncode == 0)
    win = json.load(open(os.path.join(state, "settings", "athena-shop.json")))
    fs = win["sandbox"]["filesystem"]
    dr = fs["denyRead"]
    pats = [re.compile(glob_re(g, sandbox=True).pattern, re.I) for g in dr]  # Seatbelt не различает регистр
    base = os.path.realpath(tmp)
    shut = lambda rel: any(pt.fullmatch(os.path.join(base, rel)) for pt in pats)  # noqa: E731
    bad_closed = [x for x in closed + secrets if not shut(x)]
    check(f"1346: закрыты Documents, Desktop, Downloads, Library/Mail, чужие точки и папки HOME, секреты (не закрыто: {bad_closed})",
          not bad_closed)
    bad_open = [x for x in opened if shut(x)]
    check(f"1346: белый список открыт — папки окна, git, uv, node, pnpm, оболочка, ~/.claude (закрыто зря: {bad_open})",
          not bad_open)
    check("1346: секреты — прямыми путями в denyRead и правилом Read, allowRead окну не добавлен (не открыл секреты)",
          all(os.path.join(base, x) in dr for x in secrets) and "allowRead" not in fs
          and "Read(~/.ssh/**)" in win["permissions"]["deny"] and "Read(~/.npmrc)" in win["permissions"]["deny"])
    size = len(json.dumps(dr))
    check(f"1346: размер разумный — denyRead {len(dr)} путей, {size} байт (профиль Seatbelt < 64 КБ)",
          len(dr) < 120 and size < 12000)
    # шаблоны не растут с числом папок: ещё 300 чужих папок на тех же буквах — тот же список
    for i in range(300):
        os.makedirs(os.path.join(tmp, f"Docs-{i:03d}"))
        os.makedirs(os.path.join(tmp, "Library", f"Cache-{i:03d}"))
    build(env)
    dr2 = json.load(open(os.path.join(state, "settings", "athena-shop.json")))["sandbox"]["filesystem"]["denyRead"]
    print("     новые:", sorted(set(dr2) - set(dr)))
    # read из grants.toml (заявка pantheon grant request --read, «да» или Touch ID владельца): Desktop окну открыт,
    # Documents и Downloads рядом — нет, секреты закрыты как были
    gfile = os.path.join(tmp, ".claude", "pantheon", "grants.toml")
    os.makedirs(os.path.dirname(gfile), exist_ok=True)
    os.makedirs(os.path.join(tmp, "Desktop", ".ssh"), exist_ok=True)
    with open(gfile, "w") as fh:
        fh.write('[[grant]]\nwindow = "athena-shop"\nuntil = "2099-01-01"\nwhy = "файл на столе"\nread = ["~/Desktop", "~/.ssh"]\n')
    build(env)
    w6 = json.load(open(os.path.join(state, "settings", "athena-shop.json")))["sandbox"]["filesystem"]["denyRead"]
    p6 = [re.compile(glob_re(g, sandbox=True).pattern, re.I) for g in w6]
    shut6 = lambda rel: any(pt.fullmatch(os.path.join(base, rel)) for pt in p6)  # noqa: E731
    check("1346: grant read ~/Desktop — Desktop открыт, Documents и Downloads закрыты, .ssh (секрет) закрыт и через grant",
          not shut6("Desktop") and not shut6("Desktop/a.txt") and shut6("Documents") and shut6("Downloads")
          and shut6(".ssh") and not any(shut6(x) for x in opened))
    with open(gfile, "w") as fh:
        fh.write('[[grant]]\nwindow = "athena-shop"\nuntil = "2099-01-01"\nwhy = "x"\nread = ["~/D*"]\n')
    build(env)
    w7 = json.load(open(os.path.join(state, "settings", "athena-shop.json")))["sandbox"]["filesystem"]["denyRead"]
    check("1346: grant read шаблоном (~/D*) — не применён, Desktop снова закрыт",
          any(re.compile(glob_re(g, sandbox=True).pattern, re.I).fullmatch(os.path.join(base, "Desktop")) for g in w7))
    os.remove(gfile)
    # имена, которые префиксом-шаблоном не закрыть (пробел, «${…}», не-ASCII рядом с открытым), — точным путём или
    # префиксом до знака шаблона (проверка безопасности PR #576); не закрыть ничем — сборка падает
    odd = ["ai b", ".cache/${projectName}", "aï", ".cache/u v"]
    for rel in odd:
        os.makedirs(os.path.join(tmp, rel))
    r4 = build(env)
    dr4 = json.load(open(os.path.join(state, "settings", "athena-shop.json")))["sandbox"]["filesystem"]["denyRead"]
    pats4 = [re.compile(glob_re(g, sandbox=True).pattern, re.I) for g in dr4]
    shut4 = lambda rel: any(pt.fullmatch(os.path.join(base, rel)) for pt in pats4)  # noqa: E731
    check(f"1346: имена с пробелом, «${{…}}», не-ASCII — закрыты, белый список открыт ({[x for x in odd if not shut4(x)]})",
          r4.returncode == 0 and all(shut4(x) for x in odd) and not any(shut4(x) for x in opened))
    os.makedirs(os.path.join(tmp, "*ai"))
    r5 = build(env)
    os.rmdir(os.path.join(tmp, "*ai"))
    check("1346: имя «*ai» (знак шаблона в начале) не закрыть — сборка падает, а не оставляет открытым", r5.returncode != 0)
    for rel in odd:
        os.rmdir(os.path.join(tmp, rel))
    # fail closed: папку из белого списка не прочитать (права 000) — сборка не идёт молча без запретов на её детей
    os.makedirs(os.path.join(tmp, "Library", "Mail2"))
    os.chmod(os.path.join(tmp, "Library"), 0)
    try:
        probe = ("import sys; sys.path.insert(0, sys.argv[1]); import pantheon as p\n"
                 "try:\n    p.home_read_deny([])\nexcept RuntimeError as e:\n    print('RAISED', e)\n")
        got = subprocess.run([PY311, "-I", "-c", probe, os.path.dirname(LIB)], env=env, capture_output=True, text=True)
        r3 = build(env)
    finally:
        os.chmod(os.path.join(tmp, "Library"), 0o755)
    check("1346: HOME/Library не читается (OSError) — home_read_deny прерывается, сборка окон падает, а не открывает детей",
          "RAISED" in got.stdout and r3.returncode != 0)
    check(f"1346: 300 новых папок в HOME и Library на тех же буквах — не больше четырёх новых шаблонов, не O(n) ({len(dr)} → {len(dr2)})", len(dr2) <= len(dr) + 4)


if __name__ == "__main__":
    sys.exit(main())
