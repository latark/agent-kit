#!/usr/bin/env python3
"""owner-path (metis-1450, план трения п. 1.2): путь в слове владельца — согласие на чтение этого файла.

Часть 1 — функция owner_path.consent на подменённом HOME: путь из owner-log окна даёт доступ; соседний файл, подпапка,
путь в задаче, в unconfirmed/, в записи с пометкой, в журнале другого окна, запись старше 24 ч и «из будущего» — нет;
ссылка на запрещённый файл и .env по прямому пути — нет; глобальные запреты и личное [private] — нет при любом слове.
Часть 1б — запрет владельца (таблица фраз bans; порядок записей, папка и файл, unconfirmed/ и записи с пометкой), кэш
разбора журнала (срок считается заново, дописанная запись видна) и время разбора записи в мегабайт.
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

        def says(*entries, unconfirmed=()):
            """Журнал из записей (минут назад, пометка, текст) — и unconfirmed/ — заново."""
            un = os.path.join(log2, "owner-log", "unconfirmed", "metis-pantheon.md")
            for p, rows in ((path, entries), (un, unconfirmed)):
                touch(p, "".join(f"## {stamp(NOW - m * 60)}{n and ' · ' + n}\n{x}\n\n" for m, n, x in rows))
        vyp = "Downloads/vypiska.csv"
        folder = "~/Downloads/"
        says((10, "", f"не открывай {A}"), (5, "", f"разбери {folder}"))
        ok("запрет на файл папка не снимает, соседний файл открыт", not opened(vyp) and opened("Downloads/other.csv"))
        says((10, "", f"не открывай {A}"), (5, "", f"разбери {folder}"), (3, "", A))
        ok("запрет на файл снимает само имя файла", opened(vyp))
        says((10, "", f"не открывай {folder}"), (5, "", f"разбери {folder}"))
        ok("запрет на папку снимает более поздняя папка", opened(vyp))
        says((10, "", f"посмотри {A}"), (5, "", f"не открывай {folder}"))
        ok("поздний запрет на папку сильнее прежнего файла", not opened(vyp))
        says((10, "", f"не открывай {A}. Хотя ладно, посмотри {A}"))
        ok("передумал в той же записи — открыт", opened(vyp))
        says((10, "", f"посмотри {A}. Нет, не открывай {A}"))
        ok("передумал в той же записи — закрыт", not opened(vyp))
        says((10, "", f"посмотри {A}. Нет, не открывай {A}. Хотя ладно, посмотри {A}"))
        ok("передумал дважды в той же записи — решает последнее", opened(vyp))
        says((10, "", f"не открывай {folder}. Посмотри {A}"))
        ok("точный путь сильнее папки: файл открыт, соседний закрыт", opened(vyp) and not opened("Downloads/other.csv"))
        says((10, "", f"не открывай {A}. Разбери {folder}"))
        ok("точный запрет сильнее папки в той же записи", not opened(vyp) and opened("Downloads/other.csv"))
        says((10, "", f"посмотри {A}"), unconfirmed=[(5, "", f"не открывай {A}")])
        ok("запрет из unconfirmed/ закрывает", not opened(vyp))
        says((10, "", f"посмотри {A}"), (5, "", "не открывай ~/"))
        ok("«не открывай ~/» закрывает весь дом", not opened(vyp))
        says((10, "", "посмотри ~/"))
        ok("«посмотри ~/» дом не открывает", not opened(vyp) and not mod.consent(
            {"cwd": home}, "Glob", {"path": home, "pattern": "*"}, home, log2, COORD, now=NOW))
        says((10, "", f"посмотри {A}"), (5, "ответ в чате", f"не открывай {A}"))
        ok("запрет из записи с пометкой закрывает", not opened(vyp))
        says((10, "", f"не открывай {A}"), (5, "ответ в чате", A), unconfirmed=[(4, "", A)])
        ok("запись с пометкой и unconfirmed/ запрет не снимают", not opened(vyp))
        return fails

    PHRASES = [  # (фраза, открыт ли каждый путь по порядку)
        # запреты: вплотную до пути или сразу после, цепочка
        ("не открывай {A}", [False]), ("Не читайте файл {A}.", [False]), ("не смотри «{A}»", [False]),
        ("не открывай:\n{A}\n{B}", [False, False]), ("не открывай файлы:\n- {A}\n- {B}\n", [False, False]),
        ("не открывай\n{A}", [False]), ("не открывай {A}; {B}", [False, False]), ("не открывай {A} и {B}", [False, False]),
        ("{A}, {B} не открывай", [False, False]), ("{A}, {B} — не открывай", [False, False]),
        ("файлы {A} и {B} не читай, там ключи", [False, False]), ("{A} не открывай", [False]),
        ("{A}, не открывай его", [False]), ("не открывай {A} — там ключи", [False]),
        # metis-1530: «эти», «пожалуйста», «ни … ни», причина перед запретом, весь дом
        ("не открывай эти файлы: {A}, {B}", [False, False]), ("не открывай этот файл {A}", [False]),
        ("не открывай, пожалуйста, {A}", [False]), ("не открывай пожалуйста {A}", [False]),
        ("не открывай ни {A}, ни {B}", [False, False]), ("не открывай ни {A} ни {B}", [False, False]),
        ("не открывай:\nни {A}\nни {B}", [False, False]), ("ни {A}, ни {B} не открывай", [False, False]),
        ("{A} — личное, не открывай", [False]), ("{A}, {B} — это личные данные. Не открывай", [False, False]),
        ("{A}: там пароли, не читай", [False]), ("не открывай ~/", [False]), ("не открывай ~/, посчитай {A}", [False, True]),
        # metis-1530: способ чтения, а не файл
        ("не читай {A} целиком, посчитай строки", [True]), ("не открывай {A} в браузере", [True]),
        ("не читай {A}, {B} целиком", [True, True]), ("не открывай {A}, {B} целиком посмотри", [False, True]),
        ("не открывай {A} целиком секретный", [False]), ("не открывай, {A} посчитай", [True]),
        ("{A} — личное, не открывай браузер", [True]), ("посмотри {A}, {B} — личное, не открывай", [True, False]),
        # цепочка кончается на своих словах пути
        ("не открывай {A}, посчитай {B}", [False, True]), ("не открывай {A}, {B} посчитай", [False, True]),
        ("не открывай {A}, а {B} посмотри", [False, True]), ("не открывай {A}. Посчитай {B}", [False, True]),
        ("не открывай {A}\n{B} — посчитай", [False, True]), ("не открывай {A}\n{B}, посчитай сумму", [False, True]),
        ("- {A} не открывай\n- {B}", [False, True]), ("не открывай:\n{A}\n\n{B}", [False, True]),
        ("посмотри {A}, {B} не открывай", [True, False]), ("возьми {A}, не открывай {B}", [True, False]),
        ("{A}\n{B} не открывай", [True, False]),
        # не запрет: по одной фразе на вид
        ("не трогай {A}", [True]), ("{A} не трогай", [True]), ("не трогай оригинал {A}, работай с копией", [True]),
        ("не надо открывать {A}", [True]), ("нельзя читать {A}", [True]), ("{A} не открывать", [True]),
        ("не открывай {A}?", [True]), ("{A} не открывай?", [True]), ("почему ты не читаешь {A}?", [True]),
        ("не открывается {A}, глянь", [True]), ("не могу открыть {A}", [True]),
        ("ничего не открывай, кроме {A}", [True]), ("не читай только {A}", [True]),
        ("не меняй {A}", [True]), ("не удаляй {A}", [True]), ("не копируй {A}", [True]),
        ("не забудь посмотреть {A}", [True]), ("посмотри {A}, но не трогай", [True]),
        ("не читай остальное\n{A}", [True]), ("не открывай браузер, посчитай {A}", [True]),
        ("посчитай {A}, не открывай браузер", [True]), ("не читай пока файл {A}", [True]),
        ("открой {A} и {B}", [True, True])]

    with open(SRC_PATH, encoding="utf-8") as fh:
        SRC = fh.read()
    run_cases(load(SRC, "real"))

    # время: запись около 1 МБ с 300 путями и запись без пробелов — разбор меньше 1 с
    pad = "не открывай потом слово " * 140
    for what, text in (("300 путей", (pad + "не открывай ~/Downloads/vypiska.csv ") * 300),
                       ("цепочка", "не открывай " + "~/Downloads/vypiska.csv, " * 300 + "не открывай " * 60000),
                       ("отступы", ("не открывай" + " " * 3000 + "~/Downloads/vypiska.csv") * 300),
                       ("«эти» и «ни»", "не открывай, пожалуйста, вот эти ни файлы " * 25000 + "~/Downloads/vypiska.csv"),
                       ("причины", ("~/Downloads/vypiska.csv — это личные данные" + " " * 40 + ", не открывай ") * 300),
                       ("без пробелов", "=/" * 500000)):
        t0 = time.monotonic()
        load(SRC, "time").mentioned(text, home)
        spent = time.monotonic() - t0
        check(f"время разбора, {what} ({len(text)} знаков) — меньше 1 с", spent < 1, f"{spent:.2f} с")

    # --- часть 2: мутанты — откат каждой ветки роняет случай -------------------------------------------------------
    MUTANTS = [
        ("срок 24 ч снят", " if now - t <= FRESH]", "]"),
        ("пометка записи не судится", "\"\\n\".join(body), not note)", "\"\\n\".join(body), True)"),
        ("unconfirmed/ — согласие", "entries += [(t, text, False)", "entries += [(t, text, True)"),
        ("«из будущего» — заголовок", "        if t <= now + FUTURE:\n", "        if True:\n"),
        ("кэш не смотрит на файл", "_PARSED[path][0] == key", "True"),
        ("кэша нет", "    _PARSED[path] = (key, out)\n", ""),
        ("запрет владельца не отзывает согласие", "            return None  # свежий запрет", "            continue  # свежий запрет"),
        ("запрет папки — только сама папка", "exact is None and folder is False", "False"),
        ("папка снимает запрет файла", "            via_folder = t\n", "            return time.strftime(\"%d\", time.localtime(t))\n"),
        ("поздняя папка не снимает запрет папки", "folder is False and via_folder is None", "folder is False"),
        ("unconfirmed/ не смотрится", "    entries += [", "    _ = ["),
        ("запись с пометкой открывает", "if plain and exact:", "if exact:"),
        ("первое упоминание, а не последнее", "            out.pop(x, None)\n", ""),
        ("папка сильнее точного пути", "        if _key(r) == _key(real):\n            exact = not no\n        elif", "        if"),
        ("запрет до пути не слышен", "                got = _chain(text, spots, i)", "                pass"),
        ("запрет после пути не слышен", "            got = _listed_before(text, spots, i - 1)", "            pass"),
        ("запрет через другие слова", "and TO_PATH.fullmatch(text, m.end(), spots[i][0])", "and True"),
        ("новая строка без двоеточия — всегда", 'if "\\n" not in gap or ":" in gap or not line.strip():', "if True:"),
        ("вопрос — запрет", "elif got and QUESTION.match(text, spots[got[-1]][1]):", "elif False:"),
        ("после пути — и со своим дополнением", " and NO_OBJECT.match(text, m.end())", ""),
        ("«эти» не слышно", "{PLEASE}{THESE}{NI}", "{PLEASE}{NI}"),
        ("«пожалуйста» не слышно", "{PLEASE}{THESE}{NI}", "{THESE}{NI}"),
        ("«ни» после запрета не слышно", "{PLEASE}{THESE}{NI}", "{PLEASE}{THESE}"),
        ("«, ни» в цепочке не слышно", "(?:(?:и|или|ни)[ \\t]{{1,4}})?|", "(?:(?:и|или)[ \\t]{{1,4}})?|"),
        ("«ни» без запятой не слышно", "|(?:и|или|ни)[ \\t]{{1,4}})\"", "|(?:и|или)[ \\t]{{1,4}})\""),
        ("«ни» после двоеточия и новой строки не слышно", "{MARK}{NI})?", "{MARK})?"),
        ("«ни» с новой строки не слышно", "{MARK}{NI}{NOUN}", "{MARK}{NOUN}"),
        ("«ни» перед перечнем — свои слова", "(?:вот|эти|а|и|но|ни)", "(?:вот|эти|а|и|но)"),
        ("причина перед запретом не слышна", "{WHY}\"", "\""),
        ("«~/» — не путь", ' or c == "~/":', ":"),
        ("«целиком», «в браузере» — запрет", "(?:\\?|{PARTLY})", "\\?"),
        ("«целиком» — свои слова пути", "|{PARTLY})\\w", ")\\w"),
        ("«целиком» — и с просьбой следом", "\\b(?=[ \\t]{0,4}(?:$|", "\\b(?=[ \\t]{0,4}(?:|"),
        ("цепочки нет", "        out.append(k)\n", "        break\n"),
        ("цепочка: свои слова в строке", "own = OWN_WORDS.match(text, spots[k][1])", "own = False"),
        ("цепочка: свои слова с новой строки", "own = _line_has_words(text, spots, k)", "own = False"),
        ("цепочка назад не идёт", "    if k == j:\n        return [j]\n", "    return [j]\n"),
        ("цепочка назад — и после просьбы", " if LIST_HEAD.fullmatch(text, frm, spots[k][0]) else [j]", ""),
        ("папка — с подпапками", "if no or _key(r) == _key(os.path.dirname(real)):", "if True:"),
        ("папка — и без «/» в слове", 'explicit = c.endswith("/")', "explicit = True"),
        ("Glob — папка и без «/» в слове", "if is_dir and exact and not any(", "if False and not any("),
        ("самый короткий конец, а не длинный", "if os.path.exists(c):", "if best[2] is None and os.path.exists(c):"),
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
        ("дом целиком — согласие", "if x[2] or _key(x[0]) not in wide]", "]"),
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
