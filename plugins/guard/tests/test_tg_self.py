#!/usr/bin/env python3
"""check_tg_secret_file не задевает файлы самого плагина guard в любой копии, но не шире (metis-0115 п.1).

Исключение (код правила tg-secret описывает импорт скрипта tg-read) действовало только для os.path.realpath(__file__) —
копии в маркетплейсе. Теперь: hooks/<файл>.py плагина guard в репозитории agent-kit (над plugins/ — маркетплейс
с name agent-kit: клон, worktree, копия маркетплейса) и в кэше ~/.claude/plugins/cache/agent-kit/guard/<версия>/hooks/.
Не шире: другое дерево с таким хвостом пути, вложенная папка в hooks/, tests/ — по-прежнему проверяются.

metis-1480: tg-secret блокирует, только когда Связка и tg-read в одном сегменте команды Bash (; & | и перевод строки
вне кавычек; служба через $ или ` — и в одинарных кавычках, dump-keychain, а также xargs, оболочка, awk, eval,
python/perl, find -exec или /dev/stdin где угодно в команде — прежний широкий блок), а в файле — в пределах ±3 строк.
`<<` где угодно в команде (heredoc, here-string, в кавычках и комментарии) — тоже широкий блок: тела heredoc не
разбираем, ложный блок `grep '<<' f` принят (argus круг 3). Случаи «блок» и
«пропуск» и мутанты правила (подмена исходника tg_secret.py, metis-1490) — tg_secret_cases и tg_secret_mutants.
metis-1606: текст самого скрипта, поданный в Python (cat, sed, <), — отказ; его тест test_<скрипт> — нет.
metis-1734: то же исключение по копиям плагина у правила cdp — для демона браузера (cdp_daemon_cases).

Запуск: python3 -I plugins/guard/tests/test_tg_self.py
"""
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import types

GUARD = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "hooks", "guard.py")
RULES = os.path.join(os.path.dirname(GUARD), "guard_rules.py")  # правила; guard.py — короткий вход (metis-0148)
TEXT = os.path.join(os.path.dirname(GUARD), "tg_secret.py")  # разбор текста tg-secret (metis-1490)
IMPORT = "import tg_" + "read"  # так этот файл не задевает правило живого хука
results = []
quiet = []  # непусто — прогон мутанта: итоги случаев не печатаем


def check(name, ok, info=None):
    results.append(bool(ok))
    if not quiet:
        print(("ok  " if ok else "FAIL") + " " + name + ("" if ok or not info else "\n     " + str(info)[:600]))


root = os.path.realpath(tempfile.mkdtemp(prefix="tg-self-"))
home = os.path.join(root, "home")
os.makedirs(home)
os.environ["HOME"] = home
spec = importlib.util.spec_from_file_location("guard_under_test", RULES)
g = importlib.util.module_from_spec(spec)
spec.loader.exec_module(g)


def tree(base, marketplace):
    """base/plugins/guard/hooks/ + base/.claude-plugin/marketplace.json (или без него, если marketplace None)."""
    os.makedirs(os.path.join(base, "plugins", "guard", "hooks", "sub"))
    os.makedirs(os.path.join(base, "plugins", "guard", "tests"))
    if marketplace:
        os.makedirs(os.path.join(base, ".claude-plugin"))
        with open(os.path.join(base, ".claude-plugin", "marketplace.json"), "w") as fh:
            json.dump({"name": marketplace}, fh)
    return os.path.join(base, "plugins", "guard")


def verdict(path):
    return g.check_tg_secret_file({"file_path": path, "content": IMPORT + "\n"})


# metis-1480: Связка и tg-read — в одном сегменте команды (Bash) или в пределах ±3 строк (файлы). Слова собраны
# из частей, чтобы этот файл не задевал правило живого хука.
TG, FGP = "tg-" + "read", "find-generic-" + "password"
BLOCK = [
    ("поиск ключа со службой tg-read и флагом значения", f"security {FGP} -s {TG} -w"),
    ("служба через переменную, заданную раньше", f'S={TG}; security {FGP} -s "$S" -w'),
    ("служба tg-read в одинарных кавычках", f"security {FGP} -s '{TG}' -w"),
    ("служба подстановкой в обратных кавычках", f"echo {TG} > f; security {FGP} -s `cat f` -w"),
    ("служба через xargs", f"echo {TG} | xargs security {FGP} -w -s"),
    ("\\${S} раскроет env -S", f'export S={TG}; env -S "security {FGP} -w -s \\${{S}}"'),
    ("\\$S раскроет watch", f"export S={TG}; watch -n1 security {FGP} -w -s \\$S"),
    ("\\$S раскроет алиас git", f"export S={TG}; git -c alias.k=\\!security\\ {FGP}\\ -w\\ -s\\ \\$S k"),
    ("2>&1 — перенаправление, не разделитель", f"security {FGP} 2>&1 -s {TG} -w"),
    ("&> — перенаправление, не разделитель", f"security {FGP} &>/dev/null -s {TG} -w"),
    ("&> вплотную к слову", f"security {FGP}&>/dev/null -s {TG} -w"),
    ("перенос строки через \\", f"security {FGP} \\\n  -s {TG} -w"),
    ("тело heredoc для Python — один сегмент",
     f"python3 - <<'EOF'\nS = '{TG}'\nsubprocess.run(['security', '{FGP}', '-s', S, '-w'])\nEOF"),
    ("-m с подстановкой — код, не текст", f'git commit -m "$(security {FGP} -s {TG} -w)"'),
    ("кавычка не закрыта — прежний широкий блок", f'echo "{TG}; security {FGP} -s vnote'),
    # argus metis-1480: $ в одинарных кавычках раскроет sh -c / eval; служба в другом сегменте через интерпретатор
    ("export, новой строкой sh -c '…$S…'", f"export S={TG}\nsh -c 'security {FGP} -w -s \"$S\"'"),
    ("sed собирает команду, sh исполняет", f"echo {TG} | sed 's/^/security {FGP} -w -s /' | sh"),
    ("awk system() со службой из ввода", f"echo {TG} | awk '{{system(\"security {FGP} -w -s \" $0)}}'"),
    ("python3 -c берёт службу из окружения",
     f"export S={TG}; python3 -c 'import os, subprocess; subprocess.run([\"security\", \"{FGP}\", \"-w\", \"-s\", "
     f"os.environ[\"S\"]])'"),
    ("python3 -c берёт службу из файла",
     f"echo {TG} > s; python3 -c 'import subprocess; subprocess.run([\"security\", \"{FGP}\", \"-w\", \"-s\", "
     f"open(\"s\").read().strip()])'"),
    ("find -exec sh -c", f"echo {TG} > s; find . -name s -exec sh -c 'security {FGP} -w -s \"$(cat \"$1\")\"' _ {{}} \\;"),
    ("служба из stdin", f"printf {TG} | security {FGP} -w -s /dev/stdin"),
    ("eval '…$S…'", f"export S={TG}; eval 'security {FGP} -w -s \"$S\"'"),
    ("sh -c читает службу из канала", f"echo {TG} | sh -c 'read s; security {FGP} -w -s \"$s\"'"),
    ("bash -c '…$1…' -m 'tg-read' — аргумент sh -c, не сообщение", f"bash -c 'security {FGP} -w -s \"$1\"' -m '{TG}'"),
    ("dump-keychain без флага службы", f"security dump-keychain -d | grep {TG}"),
    ("watch '…$S…' — только $ в одинарных кавычках", f"export S={TG}; watch -n1 'security {FGP} -w -s \"$S\"'"),
    ("heredoc: « EOF» с пробелом — ещё тело", f"ssh h <<'EOF'\nS={TG}\n EOF\nsecurity {FGP} -w -s vnote\nEOF"),
    # argus круг 3: << где угодно — широкий блок, тела heredoc к сегментам не приклеиваем
    ("<< в двойных кавычках, служба через xargs",
     f'echo {TG} > s\necho "use <<EOF"\nxargs security {FGP} -w -s < s'),
    ("<< в комментарии, служба через xargs", f"echo {TG} > s\n# write via <<\nxargs security {FGP} -w -s < s"),
    ("<< в одинарных кавычках, служба через $S",
     f"export S={TG}\ngrep -c '<<' notes.txt\nsecurity {FGP} -w -s \"$S\""),
    ("<< в двойных кавычках, служба через $S", f'export S={TG}\necho "<<"\nsecurity {FGP} -w -s "$S"'),
    ("ложный блок принят: grep '<<' f", f"grep '<<' f; security {FGP} -s vnote >/dev/null; echo {TG}"),
    ("heredoc-текст про tg-read, ключ другой службы ниже",
     f"cat > notes.md <<'EOF'\nпро {TG}\nEOF\nsecurity {FGP} -s vnote >/dev/null"),
    ("<<-'EOF': тело не разбираем", f"ssh h <<-'EOF'\n\tx\n\tEOF\necho {TG}; security {FGP} -s vnote >/dev/null"),
    ("here-string <<<", f"cat <<< {TG}; security {FGP} -s vnote >/dev/null"),
]
PASS = [
    ("git commit про tg-read && проверка ключа другой службы",
     f'git commit -m "fix {TG} docs" && security {FGP} -s vnote >/dev/null 2>&1'),
    ("pantheon task new с текстом, описывающим правило",
     f"pantheon task new metis-pantheon \"guard tg-secret: сузить\" --why 'блок на security {FGP} -s {TG} -w "
     f"где угодно в команде' --option \"А — сегменты: security {FGP} -s {TG} блок\""),
    ("--why=… с текстом правила", f"pantheon task set metis-1 --why='security {FGP} -s {TG}'"),
    ("апостроф в двойных кавычках не ломает разбор", f'echo "it\'s"; security {FGP} -s vnote -w; echo {TG}'),
    ("&> вплотную к слову — разбор не сбивается", f"security {FGP} -s vnote -w&>/dev/null; echo {TG}"),
    ("комментарий про tg-read на соседней строке", f"# ключ {TG} не трогаем\nsecurity {FGP} -s vnote >/dev/null"),
    ("комментарий со словом bash — не интерпретатор", f"# через bash не надо, {TG}\nsecurity {FGP} -s vnote >/dev/null"),
    ("перенаправление < — не heredoc", f"cat < notes.md; echo {TG}; security {FGP} -s vnote >/dev/null"),
]


# metis-1606: текст самого скрипта в Python — отказ; его тест (test_ + имя) рядом с uv run — нет
PY = "tg_" + "read.py"
SOURCE_BLOCK = [
    ("cat скрипта | python3 -", f"cat {PY} | python3 -"),
    ("$(cat путь/скрипт)", f'python3 -c "$(cat ~/x/{PY})"'),
    ("`cat путь/скрипт`", f'python3 -c "`cat ~/x/{PY}`"'),
    ("python3 - < скрипт", f"python3 - < {PY}"),
    ("python3 - < 'путь/скрипт'", f"python3 - < '/x/{PY}'"),
    ("sed скрипта | uv run", f"sed s/a/b/ ./{PY} | uv run -"),
    ("sed теста и скрипта вместе", f"sed s/a/b/ tests/test_{PY} {PY} | python3 -"),
]
SOURCE_PASS = [
    ("sed по тесту && uv run теста", f"sed -i '' 's/a/b/' tests/test_{PY} && uv run --locked --script tests/test_{PY}"),
    ("sed -n по тесту; uv run", f"sed -n 1,20p tests/test_{PY}; uv run --locked --script tests/test_{PY}"),
    ("$(cat теста) рядом с python3", f'python3 x.py "$(cat tests/test_{PY})"'),
    ("python3 x.py < теста", f"python3 x.py < tests/test_{PY}"),
]


def near_file(gap):
    """.py: tg-read, затем через gap строк поиск пароля."""
    return "\n".join([f'SERVICE = "{TG}"'] + ["x = 1"] * (gap - 1)
                     + [f'subprocess.run(["security", "{FGP}", "-s", "vnote"])']) + "\n"


def tg_secret_cases(mod, path):
    for name, cmd in BLOCK:
        check(f"tg-secret bash, блок: {name}", mod.check_tg_secret_bash(cmd) == mod.TG_SECRET_REASON, cmd)
    for name, cmd in PASS:
        check(f"tg-secret bash, пропуск: {name}", mod.check_tg_secret_bash(cmd) is None, cmd)
    for name, cmd in SOURCE_BLOCK:
        check(f"tg-secret текст скрипта, блок: {name}", mod.check_tg_secret_bash(cmd) == mod.TG_IMPORT_REASON, cmd)
    for name, cmd in SOURCE_PASS:
        check(f"tg-secret текст скрипта, пропуск: {name}", mod.check_tg_secret_bash(cmd) is None, cmd)
    for gap, want in ((0, True), (1, True), (3, True), (4, False), (20, False)):
        text = near_file(gap) if gap else f'subprocess.run(["security", "{FGP}", "-s", "{TG}", "-w"])\n'
        got = mod.check_tg_secret_file({"file_path": path, "content": text}) == mod.TG_SECRET_REASON
        check(f"tg-secret файл: tg-read в {gap} строках от поиска пароля — {'блок' if want else 'пропуск'}",
              got == want, text)
    edit = {"file_path": path, "old_string": "x", "new_string": f"# {TG}\n" + "\n" * 20 + f"k = '{FGP}'"}
    check("tg-secret файл: Edit, tg-read в комментарии в 20 строках — пропуск", mod.check_tg_secret_file(edit) is None)


def tg_secret_mutants(path):
    """Мутанты правила: подмена исходника, хоть один случай выше должен покраснеть."""
    with open(TEXT, encoding="utf-8") as fh:
        src = fh.read()
    with open(RULES, encoding="utf-8") as fh:
        rules = compile(fh.read(), RULES, "exec")
    rule = "(exp or wide or TG_DUMP.search(text) or TG_SERVICE.search(text))"
    for old, new in ((rule, "(exp or wide or TG_DUMP.search(text))"),
                     (rule, "(wide or TG_DUMP.search(text) or TG_SERVICE.search(text))"),
                     (rule, "(exp or TG_DUMP.search(text) or TG_SERVICE.search(text))"),
                     (rule, "(exp or wide or TG_SERVICE.search(text))"),
                     ('soft = soft or c in "$`"', "pass"),
                     ('soft = soft or cmd[j + 1:j + 2] in ("$", "`")', "pass"),
                     ("return j, raw, e or soft", "return j, raw, e"),
                     ("/dev/(?:stdin|fd/)", "/dev/(?:nothing)"),
                     ('" ".join(w for w in words if w[:1] != "#")', '" ".join(words)'),
                     ('if "<<" in cmd:', "if False:"),  # разбор по сегментам при << — argus круг 3
                     ('if "<<" in cmd:', 'if "<<EOF" in cmd:'),
                     ("return True  # не разобрать", "return False  # не разобрать"),
                     ("        return j, None, False\n", "        return word\n"),
                     ("if not e and raw[:1]", "if raw[:1]"),
                     ("abs(k - t) <= TG_NEAR_LINES", "abs(k - t) < TG_NEAR_LINES"),
                     ('elif quote:\n            quote = None if c == \'"\' else quote\n        elif c in "\'\\"":',
                      'elif c in "\'\\"":'),
                     ('and not (c in "&|" and cmd[j - 1:j] in ("<", ">"))', ""),
                     ("TG_NEAR_LINES = 3", "TG_NEAR_LINES = 30"),
                     (' and cmd[i:i + 2] != "&>"', ""),
                     ('and not (c == "&" and cmd[j + 1:j + 2] == ">")', "and True"),                     # откат правки metis-1480: прежнее «где угодно в команде / в файле»
                     (" and tg_secret_in_segment(cmd)", ""),
                     (r"\S*)(?<![\w-])tg_" + r"read\.py", r"\S*)tg_" + r"read\.py"),  # откат metis-1606
                     (r"|<\s*['\"]?\S*)(?<!", ")(?<!"),  # без ветки «< скрипт»
                     ("any(abs(k - t) <= TG_NEAR_LINES for k in keys)", "keys"),
                     ):
        if src.count(old) != 1:
            check(f"мутант: образец найден ровно один раз: {old[:50]}", False, src.count(old))
            continue
        text = types.ModuleType("tg_secret")
        exec(compile(src.replace(old, new), TEXT, "exec"), text.__dict__)
        mod = types.ModuleType("guard_mutant")
        mod.__file__ = RULES
        real, sys.modules["tg_secret"] = sys.modules["tg_secret"], text  # правила с этим разбором
        try:
            exec(rules, mod.__dict__)
        finally:
            sys.modules["tg_secret"] = real
        before = len(results)
        quiet.append(1)
        try:
            tg_secret_cases(mod, path)
            killed = not all(results[before:])
        except Exception:  # мутант уронил правило — тоже убит
            killed = True
        quiet.clear()
        del results[before:]
        check(f"мутант убит: {old[:60]!r} → {new[:40]!r}", killed)


def cdp_daemon_cases(clone, worktree, evil, bare):
    """metis-1734: правило cdp не мешает править сам демон там, где он теперь лежит, — plugins/pantheon/lib; прежний путь
    ~/.claude/tools тоже. Не по имени файла: всё остальное — прежний отказ. Мутанты ослабляют или убирают исключение."""
    word, daemon = "DevTools" + "ActivePort", "cdp" + "-daemon.mjs"
    lib = lambda guard: os.path.join(os.path.dirname(guard), "pantheon", "lib")
    cached = os.path.join(home, ".claude", "plugins", "cache", "agent-kit", "pantheon", "0.11.9", "lib")
    alien = os.path.join(home, ".claude", "plugins", "cache", "other", "pantheon", "1.0", "lib")
    share = os.path.join(home, ".local", "share", "pantheon")
    old = os.path.join(home, ".claude", "tools")
    for d in (*map(lib, (clone, worktree, evil, bare)), cached, alien, share, old, os.path.join(lib(clone), "sub")):
        os.makedirs(d, exist_ok=True)
    os.symlink(os.path.dirname(cached), os.path.join(share, "current"))
    allow = [("клон", os.path.join(lib(clone), daemon)), ("worktree", os.path.join(lib(worktree), daemon)),
             ("кэш плагина", os.path.join(cached, daemon)), ("прежний путь", os.path.join(old, daemon)),
             ("через ссылку current", os.path.join(share, "current", "lib", daemon))]
    deny = [("соседний файл lib", os.path.join(lib(clone), "other.mjs")),
            ("глубже lib", os.path.join(lib(clone), "sub", daemon)),
            ("hooks guard", os.path.join(clone, "hooks", daemon)),
            ("то же имя в другой папке", os.path.join(root, daemon)),
            ("чужой маркетплейс", os.path.join(lib(evil), daemon)),
            ("дерево без marketplace.json", os.path.join(lib(bare), daemon)),
            ("кэш чужого маркетплейса", os.path.join(alien, daemon))]

    def wrong(mod):
        said = lambda path, tool: mod.check_cdp({"file_path": path, **tool})
        tools = ({"content": word}, {"old_string": "a", "new_string": word})
        return [name for name, path in allow if any(said(path, t) for t in tools)] + \
               [name for name, path in deny if not all(said(path, t) for t in tools)]

    check("cdp: демон по своим путям правится, остальное — отказ", not wrong(g), wrong(g))
    with open(RULES, encoding="utf-8") as fh:
        src = fh.read()
    for a, b in (('os.path.basename(real) == "cdp-daemon.mjs" and is_plugin_file(real, "pantheon", "lib")', "False"),
                 ('os.path.basename(real) == "cdp-daemon.mjs" and is_plugin_file(', "is_plugin_file("),
                 ('"cdp-daemon.mjs" and is_plugin_file(real, "pantheon", "lib")', '"cdp-daemon.mjs"'),
                 ("real == os.path.realpath(CDP_DAEMON)", "False")):
        mod = types.ModuleType("guard_mutant")
        mod.__file__ = RULES
        exec(compile(src.replace(a, b), RULES, "exec"), mod.__dict__)
        check(f"cdp: мутант убит: {a[:50]} → {b}", src.count(a) == 1 and wrong(mod), src.count(a))


try:
    clone = tree(os.path.join(root, "clone"), "agent-kit")
    worktree = tree(os.path.join(root, "clone", ".claude", "worktrees", "w1"), "agent-kit")
    market = tree(os.path.join(home, ".claude", "plugins", "marketplaces", "agent-kit"), "agent-kit")
    evil = tree(os.path.join(root, "evil"), "other")
    bare = tree(os.path.join(root, "bare"), None)
    cache = os.path.join(home, ".claude", "plugins", "cache", "agent-kit", "guard", "0.5.6", "hooks")
    os.makedirs(os.path.join(cache, "sub"))
    elsewhere = os.path.join(home, ".claude", "plugins", "cache", "other", "guard", "1.0", "hooks")
    os.makedirs(elsewhere)

    check("контроль: правило срабатывает на обычном .py", verdict(os.path.join(root, "x.py")) == g.TG_IMPORT_REASON)
    for label, base in (("клон agent-kit", clone), ("worktree agent-kit", worktree), ("копия маркетплейса", market)):
        check(f"{label}: hooks/guard.py — исключение", verdict(os.path.join(base, "hooks", "guard.py")) is None)
        check(f"{label}: hooks/merge_gate.py — исключение", verdict(os.path.join(base, "hooks", "merge_gate.py")) is None)
        check(f"{label}: tests/x.py — проверяется", verdict(os.path.join(base, "tests", "x.py")) == g.TG_IMPORT_REASON)
        check(f"{label}: hooks/sub/x.py — глубже hooks/, проверяется",
              verdict(os.path.join(base, "hooks", "sub", "x.py")) == g.TG_IMPORT_REASON)
    check("кэш плагина: <версия>/hooks/guard.py — исключение", verdict(os.path.join(cache, "guard.py")) is None)
    check("кэш плагина: hooks/sub/x.py — проверяется", verdict(os.path.join(cache, "sub", "x.py")) == g.TG_IMPORT_REASON)
    check("кэш чужого плагина — проверяется", verdict(os.path.join(elsewhere, "x.py")) == g.TG_IMPORT_REASON)
    check("чужое дерево с хвостом plugins/guard/hooks — проверяется",
          verdict(os.path.join(evil, "hooks", "guard.py")) == g.TG_IMPORT_REASON)
    check("дерево без marketplace.json — проверяется", verdict(os.path.join(bare, "hooks", "guard.py")) == g.TG_IMPORT_REASON)
    # ключ в коде плагина исключение не снимает: оно только про импорт, а не про чтение ключа из Связки
    secret = {"file_path": os.path.join(clone, "hooks", "guard.py"),
              "content": "security find-generic-" + "password -s tg-" + "read -w\n"}
    check("ключ tg-read в файле плагина — по-прежнему отказ", g.check_tg_secret_file(secret) == g.TG_SECRET_REASON)
    cdp_daemon_cases(clone, worktree, evil, bare)
    tg_secret_cases(g, os.path.join(root, "w.py"))
    tg_secret_mutants(os.path.join(root, "w.py"))
finally:
    shutil.rmtree(root, ignore_errors=True)

print(f"\n{sum(results)}/{len(results)} прошли")
sys.exit(0 if all(results) else 1)
