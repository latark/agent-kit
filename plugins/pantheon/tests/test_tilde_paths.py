#!/usr/bin/env python3
"""metis-1683: «~» вместо HOME — только у пути внутри HOME; середина пути и соседняя папка с тем же началом не задеты
(culprits, instructions, jobs). Временный HOME, настоящие ~/.claude и службы не трогаются."""
import contextlib
import importlib.util
import io
import os
import shutil
import sys
import tempfile

TESTS = os.path.dirname(os.path.abspath(__file__))
LIB = os.path.join(os.path.dirname(TESTS), "lib")
results = []


def check(name, cond, detail=""):
    results.append(bool(cond))
    print(("ok   " if cond else "FAIL ") + name + ("" if cond or not detail else f"\n     {detail}"))


def write(p, text):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as fh:
        fh.write(text)


def main():
    root = os.path.realpath(tempfile.mkdtemp(prefix="tilde-paths-"))
    home = os.path.join(root, "home")
    near = home + "-x"  # соседняя папка с тем же началом
    mid = os.path.join(near, "copy") + home  # HOME в середине пути
    os.environ.update(HOME=home, PANTHEON_HOME=os.path.join(home, "ai", "pantheon"),
                      PANTHEON_STATE=os.path.join(home, "state"), CODEX_HOME=os.path.join(home, ".codex"),
                      PANTHEON_NO_NOTIFY="1")
    spec = importlib.util.spec_from_file_location("pantheon", os.path.join(LIB, "pantheon.py"))
    P = sys.modules["pantheon"] = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(P)

    C = P.culprits_mod()
    ctx = {"sessions": {}, "roots": {}, "tasks": {}}
    for cwd, want in ((os.path.join(home, "p"), "~/p"), (near, near), (mid, mid)):
        got = C.place_owner({"pid": 1, "cwd": cwd, "args": "node", "kind": "node"}, ctx)[0]
        check(f"culprits: {cwd[len(root):]}", got == want, got)

    write(os.path.join(P.PANTHEON, "directions.toml"),
          f'[[direction]]\nname = "iris-demo"\nfolders = ["{near}/demo"]\n')
    write(os.path.join(near, "demo", ".git", "HEAD"), "")
    write(os.path.join(near, "demo", "CLAUDE.md"), "x\n" * 300)
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        P.instructions_check()
    text = out.getvalue()
    check("instructions: соседняя папка названа полным путём", f"{near}/demo — 300 строк" in text, text)

    P.HOOKD_DIR = os.path.join(near, "hookd")
    P.load_schedule = lambda: {"job": [], "service": [{"name": P.HOOKD_SVC}]}
    P.service_wanted = lambda svc, sched: (True, "")
    P.svc_running = lambda name: 0
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        P.jobs_show()
    text = out.getvalue()
    check("jobs: сокет в соседней папке назван полным путём", f"на {near}/hookd/hookd.sock" in text, text)

    for name in ("culprits", "instructions", "jobs"):  # остальные места (журнал задачи, служебные папки)
        with open(os.path.join(LIB, name + ".py"), encoding="utf-8") as fh:
            check(f"{name}.py: HOME не заменяется подстрокой", ".replace(P.HOME" not in fh.read())
    shutil.rmtree(root, True)
    print(f"тестов: {len(results)}, не прошло: {results.count(False)}")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
