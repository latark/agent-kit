#!/usr/bin/env python3
"""pantheon-setup ищет brew и terminal-notifier и вне PATH — в папках Homebrew (metis-1593); claude_env снимает
переменные роли окна (metis-1734). Идёт и на Linux: только lib/setup.py и заглушки во временной папке.

Запуск: python3 -I plugins/pantheon/tests/test_setup_brew.py  (код выхода 0 — все прошли)
"""
import ast
import contextlib
import importlib.util
import io
import os
import re
import sys
import tempfile

LIB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lib")
spec = importlib.util.spec_from_file_location("pantheon_setup", os.path.join(LIB, "setup.py"))
S = importlib.util.module_from_spec(spec)
spec.loader.exec_module(S)
results = []


def check(name, ok, detail=""):
    results.append(ok)
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f": {detail!r}"))


def stub(folder, name):
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, name)
    with open(path, "w") as f:
        f.write("#!/bin/sh\nexit 0\n")
    os.chmod(path, 0o755)
    return path


def notifier(path, brew_dirs):
    os.environ.update(PATH=path, PANTHEON_BREW_DIRS=brew_dirs)
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        S.step_notifier()
    return out.getvalue()


check("по умолчанию — папки Homebrew на Apple Silicon и Intel",
      S.BREW_DIRS.split(":") == ["/opt/homebrew/bin", "/usr/local/bin"], S.BREW_DIRS)
with tempfile.TemporaryDirectory(prefix="tmp-setup-brew-") as root:
    empty, arm, intel, inpath = (os.path.join(root, n) for n in ("empty", "arm", "intel", "inpath"))
    os.makedirs(empty)
    dirs = arm + ":" + intel

    out = notifier(empty, dirs)
    check("нет ни brew, ни программы — короткая команда и совет поставить Homebrew",
          "[пропуск]" in out and "`brew install terminal-notifier`" in out and "https://brew.sh" in out, out)

    brew = stub(intel, "brew")
    out = notifier(empty, dirs)
    check("brew вне PATH — команда полным путём, без совета ставить Homebrew",
          f"`{brew} install terminal-notifier`" in out and "https://brew.sh" not in out, out)

    stub(inpath, "brew")
    out = notifier(inpath, dirs)
    check("brew в PATH — короткая команда", "`brew install terminal-notifier`" in out and brew not in out, out)

    found = stub(intel, "terminal-notifier")
    out = notifier(empty, dirs)
    check("программа вне PATH, в папке Homebrew — «уже стоит» с путём",
          f"[ок] terminal-notifier: уже стоит: {found}" in out, out)

    stub(inpath, "terminal-notifier")
    out = notifier(inpath, dirs)
    check("программа в PATH — «уже стоит» без пути", "[ок] terminal-notifier: уже стоит\n" in out, out)

# metis-1603 п. 4: gh и git-crypt вне PATH, в папке Homebrew — зовутся полным путём
with tempfile.TemporaryDirectory(prefix="tmp-setup-brew-") as root:
    empty, brewdir, pantheon = (os.path.join(root, n) for n in ("empty", "brew", "pantheon"))
    os.makedirs(empty)
    os.makedirs(os.path.join(pantheon, ".git"))
    gh, crypt = stub(brewdir, "gh"), stub(brewdir, "git-crypt")
    with open(crypt, "w") as f:
        f.write("#!/bin/sh\nprintf key\n")
    os.environ.update(PATH=empty, PANTHEON_BREW_DIRS=brewdir)
    calls, asked = [], []
    real_run = S.run

    def spy(argv, **kw):
        calls.append(list(argv))
        return real_run(argv, **kw)

    S.run, S.PANTHEON = spy, pantheon
    S.pgit = lambda *a, **kw: S.subprocess.CompletedProcess(a, 1, "", "")
    with contextlib.redirect_stdout(io.StringIO()):
        S.ask = lambda q: True
        S.step_github()
    check("gh вне PATH — auth status и setup-git полным путём",
          calls == [[gh, "auth", "status"], [gh, "auth", "setup-git"]], calls)

    with contextlib.redirect_stdout(io.StringIO()) as out:
        S.ask = lambda q: asked.append(q) and False
        S.step_backup()
    check("копия: gh и git-crypt вне PATH найдены — дошло до вопроса", len(asked) == 1, out.getvalue())

    key = S.backup_key()
    check("копия: git-crypt export-key вне PATH отдаёт ключ", key == S.base64.b64encode(b"key").decode(), key)
    with open(os.path.join(LIB, "setup.py"), encoding="utf-8") as f:
        src = f.read()
    bare = re.compile(r'\["(?:gh|git-crypt)"|(?<!brew_)which\("(?:gh|git-crypt)"')
    check("gh и git-crypt нигде не зовутся по голому имени", not bare.search(src), bare.findall(src))

# metis-1734: ROLE_ENV — из pantheon.py, второй копии в setup.py нет
with open(os.path.join(LIB, "pantheon.py"), encoding="utf-8") as f:
    core = [ast.literal_eval(n.value) for n in ast.parse(f.read()).body
            if isinstance(n, ast.Assign) and ast.unparse(n.targets[0]) == "ROLE_ENV"]
check("ROLE_ENV установщика — та же, что в pantheon.py", [S.ROLE_ENV] == core, (S.ROLE_ENV, core))
check("ROLE_ENV: второй копии в setup.py нет", '"PANTHEON_ROLE"' not in src and '"CLAUDE_CODE_AGENT"' not in src)
os.environ.update(dict.fromkeys(core[0], "x"), CLAUDE_CODE_ENTRYPOINT="orca", KEEP_1734="1")
env = S.claude_env()
check("claude_env убирает CLAUDE_CODE_ENTRYPOINT и всю ROLE_ENV, остальное оставляет",
      "CLAUDE_CODE_ENTRYPOINT" not in env and not set(core[0]) & set(env) and env.get("KEEP_1734") == "1", sorted(env))

print(f"\n{sum(results)}/{len(results)} прошли")
sys.exit(0 if all(results) else 1)
