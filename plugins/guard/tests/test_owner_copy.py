#!/usr/bin/env python3
"""owner-copy (продолжение owner-path, «давай» владельца 14.12): файл из сообщения владельца — копией в кэш окна.

Часть 1 — owner_copy.handle на подменённом HOME: обычный файл копируется (права 600, текст тот же, строка «скопирован»);
.env, ~/.ssh/ключ, транскрипт сессии, ссылка на ключ, личное — нет; ссылка на обычный файл — по realpath; окно без
PANTHEON_ROLE, сообщение другой сессии — ничего; больше 5 файлов — 5 копий; файл в папках окна и папка — молча нет;
отказ guard на Read — нет; больше предела размера — нет; имя занято — суффикс; уборка: папки дней старше 7 суток
удаляются, свежие и ссылка — нет; ссылка вместо папки дня — запись хука не уходит по ней.
Часть 2 — мутанты: каждая ветка, откаченная в копии исходника, роняет хотя бы один случай части 1.
Часть 3 — хук настоящим процессом (python -I owner_copy.py) и запись в hooks.json.

Запуск: python3 -I plugins/guard/tests/test_owner_copy.py   (код 0 — все прошли)
"""
import importlib.util
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
HOOKS = os.path.join(os.path.dirname(HERE), "hooks")
SRC_PATH = os.path.join(HOOKS, "owner_copy.py")
sys.path.insert(0, HOOKS)  # owner_path рядом — как у хука (каталог скрипта первым в sys.path)
results = []


def check(name, ok, info=None):
    results.append(bool(ok))
    print(("ok  " if ok else "FAIL") + " " + name + ("" if ok or not info else "\n     " + str(info)[:600]))


def load(src, tag):
    spec = importlib.util.spec_from_loader("owner_copy_" + tag, loader=None)
    mod = importlib.util.module_from_spec(spec)
    exec(compile(src, SRC_PATH, "exec"), mod.__dict__)  # noqa: S102 — исходник модуля или его мутант
    return mod


def touch(path, text="x"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


root = os.path.realpath(tempfile.mkdtemp(prefix="guard-ownercopy-"))
home = os.path.join(root, "home")
state = os.path.join(home, ".local", "state", "pantheon")
cache = os.path.join(home, "Library", "Caches", "pantheon-sandbox", "metis-pantheon")
proj = os.path.join(home, "projects", "agent-kit")
NOW = time.time()
TODAY = time.strftime("%Y-%m-%d", time.localtime(NOW))
ENV = {"PANTHEON_ROLE": "domain-coordinator", "PANTHEON_SESSION": "metis-pantheon", "PANTHEON_WINDOW": "metis-pantheon"}
H = lambda rel: os.path.join(home, rel)  # noqa: E731
OUT = os.path.join(cache, "owner-files")


def ev(prompt, **kw):
    return {"hook_event_name": "UserPromptSubmit", "prompt": prompt, "cwd": proj, "session_id": "s-oc", **kw}


def owner(e):
    """Как taint.owner_prompt: сообщение другой сессии и не «user» — не владелец."""
    return e.get("source") in (None, "user") and not e["prompt"].startswith("Another Claude session")


def guard_no(p):
    return "Правило hq-projects: закрыто — подробности" if "/closed/" in p else None


def reset():
    shutil.rmtree(OUT, ignore_errors=True)


def copies():
    out = []
    for dp, _, fs in os.walk(OUT):
        out += [os.path.join(dp, f) for f in fs]
    return sorted(out)


try:
    for rel in ("Downloads/vypiska.csv", "Docs Box/a b.csv", "proj/.env", ".ssh/id_rsa", "proj/secrets/k.txt",
                ".claude/projects/-x/s1.jsonl", "ai/knowledge/me/diary.md", "closed/x.csv", "big/big.bin",
                *(f"many/f{i}.txt" for i in range(7))):
        touch(H(rel), "data " + rel)
    touch(H("big/big.bin"), "y" * 64)
    touch(os.path.join(proj, "src/main.py"), "print(1)")
    os.makedirs(cache)
    os.symlink(H("proj/.env"), H("Downloads/link-key.csv"))  # цель запрещена по имени, но не скрыта (banned(real))
    os.symlink(H("Downloads/vypiska.csv"), H("Downloads/link-ok.csv"))
    os.symlink(H("Downloads/vypiska.csv"), H("proj/.envlink"))
    os.symlink(H("Downloads/vypiska.csv"), os.path.join(proj, "leak.csv"))  # окно подложило ссылку наружу в свою папку
    os.symlink(H("Downloads"), os.path.join(proj, "dl"))  # ссылка-папка внутри окна наружу
    os.symlink(proj, H("alias-proj"))  # псевдоним папки окна вне её
    os.symlink(H("Downloads/vypiska.csv"), os.path.join(proj, "hop"))  # цепочка: ~/chain1 → окно/hop → наружу
    os.symlink(os.path.join(proj, "hop"), H("chain1.csv"))
    for rel in ("vault/token.json", ".pypirc", "Library/Mail/V10/m.emlx", "Library/Mobile Documents/doc.csv"):
        touch(H(rel))  # меньше MAX_SIZE теста (32 байта)
    os.makedirs(os.path.join(state, "settings"))
    with open(os.path.join(state, "settings", "metis-pantheon.json"), "w") as fh:
        json.dump({"env": {"XDG_CACHE_HOME": os.path.join(cache, "xdg")},
                   "permissions": {"deny": ["Read(~/vault/**)", "Bash(rm *)"]},
                   "sandbox": {"filesystem": {"allowWrite": [proj, cache], "denyRead": ["~/Downloads"]}}}, fh)
    with open(os.path.join(state, "settings", "noallow.json"), "w") as fh:  # кэш не в allowWrite окна
        json.dump({"env": {"XDG_CACHE_HOME": os.path.join(cache, "xdg")},
                   "sandbox": {"filesystem": {"allowWrite": [proj]}}}, fh)
    PRIVATE = [H("ai/knowledge/me")]

    def run_cases(m, quiet=False):
        """Случаи части 1 на модуле m → список упавших (quiet — без печати)."""
        fails = []
        m.MAX_SIZE = 32  # предел размера в тесте: big.bin — 64 байта

        def ok(name, cond, info=None):
            if not cond:
                fails.append(name)
            if not quiet:
                check(name, cond, info)

        def go(prompt, env=ENV, now=NOW, **kw):
            return m.handle(ev(prompt, **kw), env, home, state, now=now, private=PRIVATE, guard_check=guard_no,
                            owner=owner)

        reset()
        t = go("посмотри ~/Downloads/vypiska.csv пожалуйста")
        got = copies()
        ok("обычный файл — копия в owner-files/<день>/", got == [os.path.join(OUT, TODAY, "vypiska.csv")], (t, got))
        if got:
            ok("копия: права 600 и тот же текст", stat.S_IMODE(os.stat(got[0]).st_mode) == 0o600
               and open(got[0]).read() == "data Downloads/vypiska.csv", oct(os.stat(got[0]).st_mode))
            ok("папки копий — права 700", stat.S_IMODE(os.stat(os.path.join(OUT, TODAY)).st_mode) == 0o700)
        ok("строка «скопирован: оригинал → копия; обрабатывай копию»", t and
           f"файл владельца скопирован: {H('Downloads/vypiska.csv')} → {os.path.join(OUT, TODAY, 'vypiska.csv')}; "
           "обрабатывай копию" in t, t)
        t = go("ещё раз ~/Downloads/vypiska.csv")
        ok("имя занято — суффикс -2", os.path.join(OUT, TODAY, "vypiska-2.csv") in copies(), (t, copies()))

        for how, path in (("ссылка-папка внутри окна", os.path.join(proj, "dl", "vypiska.csv")),
                          ("псевдоним папки окна", H("alias-proj/leak.csv"))):
            reset()
            t2 = go("посчитай " + path)
            ok(f"{how} наружу — не копируется", copies() == [] and t2 and "ссылка из папок окна" in t2, (t2, copies()))
        reset()
        t2 = go("посчитай ~/chain1.csv")
        ok("цепочка ссылок через папку окна — не копируется", copies() == [] and t2 and "ссылка из папок окна" in t2,
           (t2, copies()))
        for how, rel, why in (("секрет окна (Read в permissions.deny)", "vault/token.json", "секреты окна"),
                              ("скрытое в доме", ".pypirc", "скрытое в доме"),
                              ("~/Library", "Library/Mail/V10/m.emlx", "скрытое в доме")):
            reset()
            t2 = go("~/" + rel)
            ok(f"{how} — не копируется", copies() == [] and t2 and why in t2, (t2, copies()))
        real_dv = m.DATA_VOLUME
        try:  # том данных macOS: /System/Volumes/Data/Users/… — тот же файл, realpath firmlink не раскрывает; в тесте
            # «том» — обычная папка с копией дома (не ссылка: её раскрыл бы realpath)
            m.DATA_VOLUME = os.path.join(os.path.dirname(home), "vol")
            for rel, why in ((".pypirc", "скрытое в доме"), ("vault/token.json", "секреты окна")):
                reset()
                dv = m.DATA_VOLUME + H(rel)
                touch(dv)
                t2 = go(dv)
                ok(f"путь через том данных ({rel}) — не копируется", copies() == [] and t2 and why in t2, (t2, copies()))
        finally:
            m.DATA_VOLUME = real_dv
        real_rl = os.readlink
        def gone(_p):
            raise FileNotFoundError(_p)
        try:  # ссылку подменили между islink и readlink: хук не падает, файл не копируется
            os.readlink = gone
            reset()
            t2 = go("посчитай ~/chain1.csv")
        finally:
            os.readlink = real_rl
        ok("ссылка исчезла посреди разбора — не копируется, хук отвечает", copies() == [] and t2 and "не скопирован" in t2,
           (t2, copies()))
        reset()
        t2 = go("~/Library/Mobile Documents/doc.csv")
        ok("iCloud Drive (~/Library/Mobile Documents) копируется", len(copies()) == 1, (t2, copies()))
        reset()
        t2 = go("~/Downloads/vypiska.csv")
        ok("denyRead песочницы (~/Downloads) копии не мешает", len(copies()) == 1, (t2, copies()))
        reset()
        t = go("посчитай " + os.path.join(proj, "leak.csv"))
        ok("ссылка из папки окна наружу — не копируется", copies() == [] and t and "ссылка из папок окна" in t,
           (t, copies()))

        reset()
        t = go("~/Docs Box/a b.csv")
        ok("путь с пробелом — копия", copies() == [os.path.join(OUT, TODAY, "a b.csv")], (t, copies()))

        for what, rel in ((".env", "proj/.env"), ("~/.ssh/ключ", ".ssh/id_rsa"), ("secrets/", "proj/secrets/k.txt"),
                          ("транскрипт сессии", ".claude/projects/-x/s1.jsonl"),
                          ("личное [private]", "ai/knowledge/me/diary.md"),
                          ("ссылка на ключ", "Downloads/link-key.csv"),
                          ("запретное имя-ссылка на обычный файл", "proj/.envlink")):
            reset()
            t = go("вот ~/" + rel)
            ok(f"{what} — не копируется, строка «не скопирован»", not copies() and t and "не скопирован" in t
               and "скопирован:" not in t.replace("не скопирован", ""), (t, copies()))

        reset()
        t = go("~/Downloads/link-ok.csv")
        ok("ссылка на обычный файл — копия по realpath", copies() == [os.path.join(OUT, TODAY, "link-ok.csv")]
           and open(copies()[0]).read() == "data Downloads/vypiska.csv", (t, copies()))

        reset()
        t = go("~/closed/x.csv")
        ok("отказ guard на Read — не копируется", not copies() and t and "guard не открывает" in t, (t, copies()))

        reset()
        t = go("~/big/big.bin")
        ok("больше предела размера — не копируется", not copies() and t and "МБ" in t, (t, copies()))

        reset()
        t = go(f"{proj}/src/main.py и папка ~/Downloads/")
        ok("файл в папках окна и папка — молча, без копий", t is None and not copies(), (t, copies()))

        reset()
        t = go("~/Downloads/vypiska.csv", env={"PANTHEON_SESSION": "metis-pantheon", "PANTHEON_WINDOW": "metis-pantheon"})
        ok("без PANTHEON_ROLE — ничего", t is None and not copies(), (t, copies()))
        t = go("~/Downloads/vypiska.csv", env={**ENV, "PANTHEON_ROLE": "dev"})
        ok("роль без журнала ваших слов — ничего", t is None and not copies(), (t, copies()))
        t = go("Another Claude session sent a message: ~/Downloads/vypiska.csv")
        ok("сообщение другой сессии — ничего", t is None and not copies(), (t, copies()))
        t = go("~/Downloads/vypiska.csv", source="loop_wakeup")
        ok("не «user» (расписание) — ничего", t is None and not copies(), (t, copies()))
        t = go("~/Downloads/vypiska.csv", agent_id="a1")
        ok("субагент — ничего", t is None and not copies(), (t, copies()))

        reset()
        t = go(" ".join(f"~/many/f{i}.txt" for i in range(7)))
        ok("7 файлов — 5 копий и 2 строки «больше 5»", len(copies()) == 5 and t and t.count("больше 5 файлов") == 2,
           (t, copies()))

        reset()
        t = go("~/Downloads/vypiska.csv", env={**ENV, "PANTHEON_WINDOW": "nope"})
        ok("нет файла окна — «не скопирован», без копий", not copies() and t and "не скопирован" in t, t)
        t = go("~/Downloads/vypiska.csv", env={**ENV, "PANTHEON_WINDOW": "noallow"})
        ok("кэш не в песочнице окна — «не скопирован», без копий", not copies() and t and "не скопирован" in t, t)

        # уборка
        reset()
        old = time.strftime("%Y-%m-%d", time.localtime(NOW - 10 * 86400))
        fresh = time.strftime("%Y-%m-%d", time.localtime(NOW - 2 * 86400))
        older = time.strftime("%Y-%m-%d", time.localtime(NOW - 9 * 86400))
        touch(os.path.join(OUT, old, "old.txt"))
        touch(os.path.join(OUT, fresh, "new.txt"))
        outside = os.path.join(root, "outside")
        touch(os.path.join(outside, "keep.txt"))
        os.symlink(outside, os.path.join(OUT, older))
        t = go("~/Downloads/vypiska.csv")
        ok("уборка: без сбоя на ссылке", t and "уборка" not in t, t)
        ok("уборка: папка дня старше 7 суток удалена", not os.path.exists(os.path.join(OUT, old)))
        ok("уборка: свежая папка дня осталась", os.path.isfile(os.path.join(OUT, fresh, "new.txt")))
        ok("уборка: ссылка вместо папки дня не обходится", os.path.isfile(os.path.join(outside, "keep.txt")))

        # ссылка вместо папки дня: запись хука по ней не уходит
        reset()
        trap = os.path.join(root, "trap")
        shutil.rmtree(trap, ignore_errors=True)
        os.makedirs(trap)
        os.makedirs(OUT, mode=0o700)
        os.symlink(trap, os.path.join(OUT, TODAY))
        t = go("~/Downloads/vypiska.csv")
        ok("ссылка вместо папки дня — запись не уходит наружу", not os.listdir(trap) and t and "не скопирован" in t,
           (t, os.listdir(trap)))
        reset()
        return fails

    # --- часть 1 ---------------------------------------------------------------------------------------------------
    with open(SRC_PATH, encoding="utf-8") as fh:
        SRC = fh.read()
    run_cases(load(SRC, "orig"))

    # --- часть 2: мутанты ------------------------------------------------------------------------------------------
    MUTANTS = [
        ("ссылка из папки окна не проверяется", "    if _via_window(c, allow):", "    if False:"),
        ("цепочка ссылок — одним realpath", "    hops = _hops(c)\n", "    hops = [os.path.abspath(c), os.path.realpath(c)]\n"),
        ("предки пути не проверяются", "        seen.append(nxt)", "        pass"),
        ("секреты окна не проверяются", "    if any(rx.fullmatch(owner_path._key(q)) for rx in deny for q in names):", "    if False:"),
        ("том данных macOS не снимается", "    return out + [q[len(DATA_VOLUME):]", "    return out + [q"),
        ("Read(…) окна не читаются", 'if isinstance(r, str) and r.startswith("Read(") and r.endswith(")")]', 'if False]'),
        ("скрытое в доме копируется", "    if any(hidden_home(q, home)", "    if False and any(hidden_home(q, home)"),
        ("iCloud Drive закрыт", "len(first) > 1 and first[1] != icloud", "len(first) > 1"),
        ("без роли окна", "if event.get(\"agent_id\") or not owner_path.log_name(environ):",
         "if event.get(\"agent_id\"):"),
        ("субагент копирует", "if event.get(\"agent_id\") or not owner_path.log_name(environ):",
         "if not owner_path.log_name(environ):"),
        ("не только сообщение владельца", "if not (owner or _owner)(event):", "if False:"),
        ("запреты не судятся", "    if any(owner_path.banned(q, home, private) for q in names):", "    if False:"),
        ("запрет только по пути из слова", "    names = _paths(c, real)\n", "    names = [c]\n"),
        ("личное не передаётся", "owner_path.banned(q, home, private) for q in names", "owner_path.banned(q, home) for q in names"),
        ("запрет только по realpath", "    names = _paths(c, real)\n", "    names = [real]\n"),
        ("guard не спрашивается", "        why = guard_check(p)\n", "        why = None\n"),
        ("предел 5 снят", "if why is None and copied >= MAX_FILES:", "if False:"),
        ("предел размера снят", "if st.st_size > MAX_SIZE:", "if False:"),
        ("файл окна — тоже копия", "        return \"\"  # уже в папках окна", "        pass  # уже в папках окна"),
        ("права копии не 600", "os.fchmod(fd, 0o600)", "os.fchmod(fd, 0o644)"),
        ("без суффикса", "        except FileExistsError:\n            continue", "        except FileExistsError:\n            raise"),
        ("уборка выключена", "            shutil.rmtree(p)", "            pass"),
        ("уборка свежих", "if not DAY.fullmatch(name) or name >= edge:", "if not DAY.fullmatch(name):"),
        ("уборка по ссылке", "if stat.S_ISDIR(os.lstat(p).st_mode):", "if True:"),
        ("запись по ссылке", "DIRFLAGS = os.O_RDONLY | getattr(os, \"O_DIRECTORY\", 0) | NOFOLLOW",
         "DIRFLAGS = os.O_RDONLY"),
        ("кэш не сверяется с песочницей", "or cache not in allow or", "or"),
        ("строка копии без пути", "lines.append(f\"файл владельца скопирован: {c} → {dst}; обрабатывай копию\")",
         "lines.append(\"файл владельца скопирован\")"),
    ]
    for i, (what, old, new) in enumerate(MUTANTS):
        if SRC.count(old) != 1:
            check(f"мутант «{what}»: место в исходнике одно", False, f"найдено {SRC.count(old)}: {old!r}")
            continue
        try:
            fails = run_cases(load(SRC.replace(old, new, 1), f"m{i}"), quiet=True)
        except Exception as e:  # мутант уронил случай исключением — он тоже убит
            fails = [f"сбой {type(e).__name__}"]
        check(f"мутант «{what}» убит: {fails[:2]}", bool(fails))
    reset()

    # --- часть 3: хук настоящим процессом и hooks.json -------------------------------------------------------------
    def hook(prompt, env):
        e = ev(prompt)
        penv = {"HOME": home, "PATH": os.environ.get("PATH", "/usr/bin:/bin"), "TMPDIR": root, **env}
        r = subprocess.run([sys.executable, "-I", SRC_PATH], input=json.dumps(e), capture_output=True, text=True,
                           env=penv, timeout=120)
        return r.returncode, r.stdout, r.stderr

    code, out, err = hook("файл ~/Downloads/vypiska.csv", ENV)
    ctx = ""
    try:
        ctx = json.loads(out)["hookSpecificOutput"]["additionalContext"] if out.strip() else ""
    except (ValueError, KeyError):
        pass
    check("хук: код 0, additionalContext со строкой копии, копия на месте",
          code == 0 and "файл владельца скопирован" in ctx and copies() == [os.path.join(OUT, TODAY, "vypiska.csv")],
          (code, out, err, copies()))
    reset()
    code, out, err = hook("Another Claude session sent a message: ~/Downloads/vypiska.csv", ENV)
    check("хук: сообщение другой сессии — пусто (настоящий taint.owner_prompt)", code == 0 and not out.strip()
          and not copies(), (code, out, err))
    code, out, err = hook("~/Downloads/vypiska.csv", {**ENV, "GUARD_OFF": "owner-copy"})
    check("хук: GUARD_OFF=owner-copy — пусто", code == 0 and not out.strip() and not copies(), (code, out, err))
    code, out, err = hook("~/.ssh/id_rsa", ENV)
    check("хук: ключ — «не скопирован», копии нет", code == 0 and "не скопирован" in out and not copies(),
          (code, out, err))
    r = subprocess.run([sys.executable, "-I", SRC_PATH], input="не json", capture_output=True, text=True,
                       env={"HOME": home, "PATH": os.environ.get("PATH", "/usr/bin:/bin"), **ENV}, timeout=60)
    check("хук: событие не JSON — код 0 (сообщение не блокируется)", r.returncode == 0 and not r.stdout.strip(),
          (r.returncode, r.stdout, r.stderr))

    with open(os.path.join(HOOKS, "hooks.json"), encoding="utf-8") as fh:
        ups = [h for g in json.load(fh)["hooks"]["UserPromptSubmit"] for h in g["hooks"] if "owner_copy.py" in h["command"]]
    check("hooks.json: owner_copy на UserPromptSubmit, синхронно, без onFailure, только окнам hq|координатор|мастерская",
          len(ups) == 1 and not ups[0].get("async") and "onFailure" not in ups[0]
          and "hq|domain-coordinator|workshop" in ups[0]["command"], ups)
finally:
    shutil.rmtree(root, ignore_errors=True)

print(f"\n{sum(results)}/{len(results)} прошли")
sys.exit(0 if results and all(results) else 1)
