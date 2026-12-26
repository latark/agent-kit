#!/usr/bin/env python3
"""owner-path (metis-1450, план трения п. 1.2): путь в слове владельца — согласие на чтение этого файла.

Часть 1 — функция owner_path.consent на подменённом HOME: путь из owner-log окна даёт доступ; соседний файл, подпапка,
путь в задаче, в unconfirmed/, в записи с пометкой, в журнале другого окна, запись старше 24 ч и «из будущего» — нет;
ссылка на запрещённый файл и .env по прямому пути — нет; глобальные запреты и личное [private] — нет при любом слове.
Часть 1б — запрет владельца («не открывай X», таблица фраз forbidden; свежий запрет сильнее прежнего согласия) и кэш
разбора журнала: срок считается заново, дописанная запись видна.
Часть 2 — мутанты: каждая ветка правила, откаченная в копии исходника, роняет хотя бы один случай части 1.
Часть 3 — вход хука настоящим процессом (_guard_shim.py): «allow» печатается, соседнему файлу — нет, отказ hq-projects
остаётся отказом, GUARD_OFF=owner-path выключает, сбой правила — не пропуск и не отказ.

Запуск: python3 -I plugins/guard/tests/test_owner_path.py   (код 0 — все прошли)
"""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
HOOKS = os.path.join(os.path.dirname(HERE), "hooks")
SRC_PATH = os.path.join(HOOKS, "owner_path.py")
GUARD = os.path.join(HOOKS, "guard.py")
SHIM = os.path.join(HERE, "_guard_shim.py")
results = []


def check(name, ok, info=None):
    results.append(bool(ok))
    print(("ok  " if ok else "FAIL") + " " + name + ("" if ok or not info else "\n     " + str(info)[:600]))


def load(src, tag):
    spec = importlib.util.spec_from_loader("owner_path_" + tag, loader=None)
    mod = importlib.util.module_from_spec(spec)
    exec(compile(src, SRC_PATH, "exec"), mod.__dict__)  # noqa: S102 — исходник модуля или его мутант
    return mod


def stamp(t):
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t))


def touch(path, text="x"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


root = os.path.realpath(tempfile.mkdtemp(prefix="guard-ownerpath-"))
home = os.path.join(root, "home")
state = os.path.join(home, ".local", "state", "pantheon")
NOW = time.time()
COORD = {"PANTHEON_ROLE": "domain-coordinator", "PANTHEON_SESSION": "metis-pantheon"}
H = lambda rel: os.path.join(home, rel)  # noqa: E731
try:
    for rel in ("Downloads/vypiska.csv", "Downloads/other.csv", "Docs Box/a.csv", "Docs Box/sub/b.csv",
                "Выписка ЕНС.csv", ".ssh/id_rsa", "proj/.env", "proj/plain.txt", "proj/secrets/k.txt",
                "proj/.git/config", "ai/knowledge/me/x.md", "notes.txt", ".claude/projects/p/s.jsonl",
                "Downloads/old.csv", "Downloads/chat.csv", "Downloads/future.csv", "Downloads/unconf.csv",
                "Downloads/zeus.csv", "Downloads/task.csv", "projects/site-b/docs/x.md", "Downloads/stray.csv",
                "Downloads/report", "Downloads/report final.csv", ".aws/credentials", ".kube/config",
                ".docker/config.json", ".claude/.credentials.json"):
        touch(H(rel))
    os.symlink(H(".ssh/id_rsa"), H("Downloads/link.csv"))           # ссылка на запрещённый файл
    os.symlink(H("proj/plain.txt"), H("proj/.env.local"))          # имя .env*, настоящий файл — обычный
    os.symlink(H("Downloads/other.csv"), H("Docs Box/out.csv"))     # ссылка из папки к соседнему файлу
    os.makedirs(H("links"))
    os.symlink(H("Downloads/vypiska.csv"), H("links/v.csv"))        # ссылка на сам названный файл — тот же файл
    log = os.path.join(state, "owner-log")
    os.makedirs(os.path.join(log, "unconfirmed"))
    said = (f"посмотри ~/Downloads/vypiska.csv и папку \"~/Docs Box/\", ещё {H('Downloads/link.csv')} ~/proj/.env "
            "~/proj/.env.local ~/proj/secrets/k.txt ~/proj/.git/config ~/ai/knowledge/me/x.md "
            f"~/.claude/projects/p/s.jsonl ~/Выписка ЕНС.csv, и дом: {home}/\n"
            # файла «~/Downloads report.csv» нет: ~/Downloads — конец до пробела, папкой не назван (нет «/»)
            "отчёт ~/Downloads report.csv\n"
            # есть и ~/Downloads/report, и ~/Downloads/report final.csv — взят самый длинный
            "и ~/Downloads/report final.csv\n"
            "ключи ~/.aws/credentials ~/.kube/config ~/.docker/config.json ~/.claude/.credentials.json")
    touch(os.path.join(log, "metis-pantheon.md"),
          f"## {stamp(NOW + 86400)}\n~/Downloads/future.csv\n\n"            # «из будущего» — не заголовок
          f"## {stamp(NOW - 25 * 3600)}\n~/Downloads/old.csv\n\n"           # старше суток
          f"## {stamp(NOW - 3600)}\n{said}\n\n"
          f"## {stamp(NOW - 600)} · ответ в чате\nвопрос: ~/Downloads/chat.csv\n\n")
    touch(os.path.join(log, "unconfirmed", "metis-pantheon.md"), f"## {stamp(NOW - 60)}\n~/Downloads/unconf.csv\n\n")
    touch(os.path.join(log, "zeus.md"), f"## {stamp(NOW - 60)}\n~/Downloads/zeus.csv ~/projects/site-b/docs/x.md\n\n")
    touch(H("ai/pantheon/directions/metis-pantheon/tasks/metis-9999.md"), "прочитай ~/Downloads/task.csv")
    PRIVATE = [H("ai/knowledge/me")]

    R = lambda rel: ("Read", {"file_path": H(rel)})  # noqa: E731
    CASES = [  # (имя, ожидание: согласие есть, (инструмент, вход), env окна)
        ("путь из owner-log — Read открыт", True, R("Downloads/vypiska.csv"), COORD),
        ("путь из owner-log — Grep по файлу открыт", True, ("Grep", {"pattern": "x", "path": H("Downloads/vypiska.csv")}), COORD),
        ("ссылка на названный файл — тот же файл, открыт", True, R("links/v.csv"), COORD),
        ("имя с пробелами — открыт", True, R("Выписка ЕНС.csv"), COORD),
        ("соседний файл — нет", False, R("Downloads/other.csv"), COORD),
        ("папка из слова — файл в ней открыт", True, R("Docs Box/a.csv"), COORD),
        ("папка из слова — подпапка нет", False, R("Docs Box/sub/b.csv"), COORD),
        ("папка из слова — ссылка из неё к соседнему файлу нет", False, R("Docs Box/out.csv"), COORD),
        ("папка из слова — Grep по папке нет (обходит подпапки)", False, ("Grep", {"pattern": "x", "path": H("Docs Box")}), COORD),
        ("папка из слова — Glob *.csv открыт", True, ("Glob", {"pattern": "*.csv", "path": H("Docs Box")}), COORD),
        ("папка из слова — Glob sub/*.csv нет", False, ("Glob", {"pattern": "sub/*.csv", "path": H("Docs Box")}), COORD),
        ("папка из слова — Glob **/*.csv нет", False, ("Glob", {"pattern": "**/*.csv", "path": H("Docs Box")}), COORD),
        ("дом целиком в слове — не согласие", False, R("notes.txt"), COORD),
        ("ссылка на запрещённый файл (~/.ssh) — нет", False, R("Downloads/link.csv"), COORD),
        (".env по прямому пути — нет", False, R("proj/.env"), COORD),
        (".env.local — ссылка на обычный файл, всё равно нет", False, R("proj/.env.local"), COORD),
        ("secrets/** — нет", False, R("proj/secrets/k.txt"), COORD),
        (".git/config — нет", False, R("proj/.git/config"), COORD),
        ("переписка сессий *.jsonl — нет", False, R(".claude/projects/p/s.jsonl"), COORD),
        ("личное [private] (~/ai/knowledge/me) — нет", False, R("ai/knowledge/me/x.md"), COORD),
        ("запись старше 24 ч — нет", False, R("Downloads/old.csv"), COORD),
        ("запись «из будущего» — нет", False, R("Downloads/future.csv"), COORD),
        ("запись с пометкой «ответ в чате» — нет", False, R("Downloads/chat.csv"), COORD),
        ("unconfirmed/ — нет", False, R("Downloads/unconf.csv"), COORD),
        ("путь в тексте задачи — нет", False, R("Downloads/task.csv"), COORD),
        ("путь в журнале другого окна (zeus) — нет", False, R("Downloads/zeus.csv"), COORD),
        ("окно штаба — свой журнал zeus.md", True, R("Downloads/zeus.csv"), {"PANTHEON_ROLE": "hq"}),
        ("окно штаба — журнал направления не его", False, R("Downloads/vypiska.csv"), {"PANTHEON_ROLE": "hq"}),
        ("лид с именем сессии направления — журнала нет", False, R("Downloads/vypiska.csv"),
         {"PANTHEON_ROLE": "athena-lead", "PANTHEON_SESSION": "metis-pantheon"}),
        ("сессия без роли — нет", False, R("Downloads/vypiska.csv"), {}),
        ("Bash правилом не судится", False, ("Bash", {"command": "cat ~/Downloads/vypiska.csv"}), COORD),
        ("путь, разрезанный пробелом, — папка до пробела не открыта", False, R("Downloads/stray.csv"), COORD),
        ("папка без «/» в слове — Glob в ней нет", False, ("Glob", {"pattern": "*.csv", "path": H("Downloads")}), COORD),
        ("имя с пробелом — длинный путь открыт", True, R("Downloads/report final.csv"), COORD),
        ("имя с пробелом — короткий префикс (другой файл) нет", False, R("Downloads/report"), COORD),
        ("~/.aws — нет", False, R(".aws/credentials"), COORD),
        ("~/.kube/config — нет", False, R(".kube/config"), COORD),
        ("~/.docker/config.json — нет", False, R(".docker/config.json"), COORD),
        ("~/.claude/.credentials.json — нет", False, R(".claude/.credentials.json"), COORD),
    ]

    def run_cases(mod, quiet=False):
        fails = []
        for name, want, (tool, ti), env in CASES:
            got = bool(mod.consent({"cwd": home}, tool, ti, home, state, env, now=NOW, private=PRIVATE))
            if got != want:
                fails.append(name)
            if not quiet:
                check(name, got == want, got)
        def ok(name, cond, info=None):
            if not cond:
                fails.append(name)
            if not quiet:
                check(name, cond, info)
        A, B = "~/Downloads/vypiska.csv", "~/Downloads/other.csv"
        for text, want in PHRASES:
            got = [not no for _, _, no in mod.mentioned(text.format(A=A, B=B), home)]
            ok(f"фраза «{text!r}» → {want}", got == want, got)
        # журнал: согласие, позже запрет; кэш разбора
        log2 = os.path.join(root, "log2")
        path = os.path.join(log2, "owner-log", "metis-pantheon.md")
        opened = lambda rel, now=NOW: bool(mod.consent({"cwd": home}, *R(rel), home, log2, COORD, now=now))  # noqa: E731
        touch(path, f"## {stamp(NOW - 3600)}\nпосмотри {A} и ~/Docs Box/a.csv\n\n")
        ok("согласие до запрета", opened("Downloads/vypiska.csv") and opened("Docs Box/a.csv"))
        parsed, real_open = [], open
        mod.open = lambda *a, **kw: parsed.append(a) or real_open(*a, **kw)
        ok("кэш: журнал тот же — второй раз не читается", opened("Downloads/vypiska.csv") and not parsed, parsed)
        ok("кэш: срок 24 ч считается заново", not opened("Downloads/vypiska.csv", NOW + 24 * 3600))
        ok("кэш: «из будущего» считается заново", not opened("Downloads/vypiska.csv", NOW - 7200)
           and opened("Downloads/vypiska.csv"))
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(f"## {stamp(NOW - 60)}\nне открывай {A} и папку ~/Docs Box/\n\n")
        ok("кэш: дописанная запись видна, свежий запрет сильнее согласия", not opened("Downloads/vypiska.csv"))
        ok("запрет на папку закрывает файл в ней", not opened("Docs Box/a.csv"))
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(f"## {stamp(NOW - 30)}\nладно, посмотри {A}\n\n")
        ok("новое согласие после запрета открывает", opened("Downloads/vypiska.csv") and not opened("Docs Box/a.csv"))
        return fails

    PHRASES = [  # (фраза, открыт ли каждый путь по порядку)
        ("не открывай {A}", [False]), ("Не читай пока файл {A}.", [False]), ("нельзя открывать {A}", [False]),
        ("не надо смотреть {A}", [False]), ("не копируй «{A}»", [False]), ("{A} не трогай", [False]),
        ("{A}, не открывай его", [False]), ("вот {A} — не читай, там ключи", [False]),
        ("не трогай {A} и {B}", [False, False]), ("{A} и {B} не открывай", [False, False]),
        ("не открывай {A}, посчитай {B}", [False, True]), ("не открывай {A}, а {B} посмотри", [False, True]),
        ("посмотри {A}, {B} не трогай", [True, False]), ("возьми {A}, не открывай {B}", [True, False]),
        ("не открывай {A}. Посчитай {B}", [False, True]), ("не читай остальное\n{A}", [True]),
        ("не меняй {A}", [True]), ("не удаляй {A}", [True]), ("не забудь посмотреть {A}", [True]),
        ("посмотри {A}, но не трогай", [True]), ("посчитай {A}, остальное не трогай", [True]),
        ("не открывай браузер, посчитай {A}", [True]), ("не открывается {A}, глянь", [True]),
        ("не могу открыть {A}", [True]), ("открой {A} и {B}", [True, True])]

    with open(SRC_PATH, encoding="utf-8") as fh:
        SRC = fh.read()
    run_cases(load(SRC, "real"))

    # --- часть 2: мутанты — откат каждой ветки роняет случай -------------------------------------------------------
    MUTANTS = [
        ("срок 24 ч снят", "and now - t <= FRESH]", "]"),
        ("пометка записи не судится", "if not note and now", "if now"),
        ("«из будущего» — заголовок", "        if t <= now + FUTURE:\n", "        if True:\n"),
        ("кэш не смотрит на файл", "_PARSED[path][0] == key", "True"),
        ("кэша нет", "    _PARSED[path] = (key, out)\n", ""),
        ("запрет владельца не отзывает согласие", "if any(no and _under(real, r) for r, _, no in said):", "if False:"),
        ("запрет папки — только сама папка", "no and _under(real, r)", "no and _key(real) == _key(r)"),
        ("запрет до пути не слышен", "if verbs and not asked and not OTHER.search(before, verbs[-1].end()):", "if False:"),
        ("запрет про другое — тоже запрет", " and not OTHER.search(before, verbs[-1].end())", ""),
        ("запрет через фразу", "text[cut[-1] if cut else 0:start]", "text[0:start]"),
        ("запрет вплотную после пути не слышен", "bool(AFTER.match(text, end) or ", "bool("),
        ("запрет через запятую не слышен", " or not asked and AFTER_LOOSE.match(text, end)", ""),
        ("просьба прочесть не перевешивает", "not asked and AFTER_LOOSE", "AFTER_LOOSE"),
        ("папка — с подпапками", "(folder and _key(r) == _key(os.path.dirname(real)))", "(folder and _under(real, r))"),
        ("папка — и без «/» в слове", 'explicit = c.endswith("/")', "explicit = True"),
        ("Glob — папка и без «/» в слове", "ok = folder and _key(r) == _key(real)", "ok = _key(r) == _key(real)"),
        ("все концы, а не самый длинный", "pick = found[-1:]", "pick = found"),
        ("~/.aws не запрещён", 'outside", ".aws")', 'outside")'),
        ("самый длинный и несуществующий", "if os.path.exists(c):", "if True:"),
        ("~/.kube/config не запрещён", ', ".kube/config"', ""),
        ("~/.docker/config.json не запрещён", '".docker/config.json")', '"x-none")'),
        ("~/.claude/.credentials.json не запрещён", ', ".claude/.credentials.json"', ""),
        (".env* не запрещён", 'x.startswith(".env") and x != ".env.example"', "False"),
        ("secrets/ не запрещён", '"secrets" in parts', "False"),
        (".git/config не запрещён", 'b in ("config", "credentials")', "False"),
        ("~/.ssh не запрещён", 'BAN_DIRS = (".ssh", ', "BAN_DIRS = ("),
        ("*.jsonl сессий не запрещён", 'and _key(path).endswith(".jsonl")', "and False"),
        ("личное [private] не запрещено", "if any(_under(path, p) for p in private):", "if False:"),
        ("запрет без realpath", "if banned(path, home, private) or banned(real, home, private):",
         "if banned(path, home, private):"),
        ("запрет только по realpath", "if banned(path, home, private) or banned(real, home, private):",
         "if banned(real, home, private):"),
        ("дом целиком — согласие", "if _key(r) in wide:", "if False:"),
        ("Grep по папке открыт", "p and not os.path.isdir(expand(p))", "p"),
        ("Glob с «/» и «**» открыт", '"/" in pat or "**" in pat or ', ""),
        ("журнал без роли окна", "return name if role in LOG_ROLES and SESSION.fullmatch(name) else None",
         "return name or None"),
        ("realpath не сверяется (имя вместо файла)", "real = os.path.realpath(path)", "real = path"),
    ]
    for i, (what, old, new) in enumerate(MUTANTS):
        if SRC.count(old) != 1:
            check(f"мутант «{what}»: место в исходнике одно", False, f"найдено {SRC.count(old)}: {old!r}")
            continue
        try:
            fails = run_cases(load(SRC.replace(old, new, 1), f"m{i}"), quiet=True)
        except Exception as e:  # мутант не грузится — он не проверяет правило
            fails, what = [], f"{what} (сбой {type(e).__name__})"
        check(f"мутант «{what}» убит: {fails[:2]}", bool(fails))

    # --- часть 3: вход хука настоящим процессом ------------------------------------------------------------------
    with open(os.path.join(state, "domains.json"), "w") as fh:
        json.dump({"domains": {"hermes-siteb": ["~/projects/site-b"], "metis-pantheon": ["~/projects/agent-kit"]}}, fh)

    def hook(tool, ti, env, extra=None):
        ev = {"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": ti, "cwd": home,
              "session_id": "s-ownerpath", "tool_use_id": "toolu_ownerpath"}
        penv = {"HOME": home, "PATH": os.environ.get("PATH", "/usr/bin:/bin"), "TMPDIR": root,
                "GUARD_SHIM_MANAGED": os.path.join(root, "no-managed.json"), **env, **(extra or {})}
        r = subprocess.run([sys.executable, "-I", SHIM, GUARD], input=json.dumps(ev), capture_output=True, text=True,
                           env=penv, timeout=120)
        return r.returncode, r.stdout, r.stderr

    code, out, err = hook(*R("Downloads/vypiska.csv"), COORD)
    check("хук: путь из owner-log — «allow» с причиной owner-path", code == 0 and '"permissionDecision": "allow"' in out
          and "owner-path" in out, (code, out, err))
    code, out, err = hook(*R("Downloads/other.csv"), COORD)
    check("хук: соседний файл — без «allow»", code == 0 and '"allow"' not in out, (code, out, err))
    code, out, err = hook(*R("proj/.env"), COORD)
    check("хук: .env по прямому пути — без «allow»", code == 0 and '"allow"' not in out, (code, out, err))
    code, out, err = hook(*R("projects/site-b/docs/x.md"), {"PANTHEON_ROLE": "hq"})
    check("хук: hq-projects отказывает и при пути в слове владельца", '"deny"' in out and "hq-projects" in out
          and '"allow"' not in out, (code, out, err))
    code, out, err = hook(*R("Downloads/vypiska.csv"), COORD, {"GUARD_OFF": "owner-path"})
    check("хук: GUARD_OFF=owner-path — без «allow»", code == 0 and '"allow"' not in out, (code, out, err))
    code, out, err = hook(*R("Downloads/vypiska.csv"), COORD, {"GUARD_SHIM_BOOM": "owner_consent"})
    check("хук: сбой правила — ни «allow», ни отказа (подсказка, soft)", code == 0 and '"allow"' not in out
          and '"deny"' not in out, (code, out, err))
finally:
    shutil.rmtree(root, ignore_errors=True)

print(f"\n{sum(results)}/{len(results)}")
sys.exit(0 if all(results) else 1)
