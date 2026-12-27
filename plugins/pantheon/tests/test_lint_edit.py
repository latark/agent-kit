#!/usr/bin/env python3
"""hooks/lint_edit.py — линтер после правки у dev-* (план 23.12, В4). Линтеры поддельные (sh), во временных папках.
Песочницу почти везде заменяет поддельный sandbox-exec (подмена h.SANDBOX в SHIM): так случаи идут и на Linux.
Настоящая песочница — отдельный случай, только macOS."""
import importlib.util
import json
import os
import re
import signal
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _py311 import PY311, mkroot, rmtree_force

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOOK = os.path.join(ROOT, "hooks", "lint_edit.py")
# тот же main(), но с коротким пределом времени: случай таймаута не ждёт 10 с
SHIM = ("import importlib.util as u, sys\n"
        "s = u.spec_from_file_location('h', sys.argv[1]); h = u.module_from_spec(s); s.loader.exec_module(h)\n"
        "h.TIMEOUT = float(sys.argv[2]); h.SANDBOX = sys.argv[3] or h.SANDBOX; sys.exit(h.main())\n")
FAKE_BOX = '#!/bin/sh\nprintf \'%s\\n\' "$@" > "$0.args"\nwhile [ "$1" = -D ] || [ "$1" = -p ]; do shift 2; done\nexec "$@"\n'
# поведение линтера задаёт содержимое проверяемого файла (последний аргумент)
FAKE_LINTER = """#!/bin/sh
printf '%s\\n' "$PWD" "$@" > "$0.args"
for f; do :; done
if grep -q SLEEP "$f"; then sleep 30; fi
if grep -q CRASH "$f"; then echo boom; exit 2; fi
if grep -q SILENT "$f"; then echo trace >&2; exit 1; fi
if grep -q LONG "$f"; then i=0; while [ $i -lt 100 ]; do echo "line $i"; i=$((i+1)); done; exit 1; fi
if grep -q BAD "$f"; then echo "$f:1:1: E1 плохо"; exit 1; fi
exit 0
"""

# аргументы и окружение процесса по pid (KERN_PROCARGS2)
PROCARGS = """import ctypes, sys
mib = (ctypes.c_int * 3)(1, 49, int(sys.argv[1]))
size = ctypes.c_size_t(1 << 20)
buf = ctypes.create_string_buffer(size.value)
ctypes.CDLL(None).sysctl(mib, 3, buf, ctypes.byref(size), None, 0)
print("отработал", buf.raw.replace(bytes(1), b" ").decode("utf-8", "replace").strip()[:500])
"""

FAILS = []
COUNT = []


def check(title, ok, extra=""):
    COUNT.append(title)
    print(("ok   " if ok else "FAIL ") + title + ("" if ok else f"  {extra!r}"))
    if not ok:
        FAILS.append(title)


def write(path, text, mode=0o644):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)
    os.chmod(path, mode)
    return path


def run(tmp, path, role="dev-sonnet", cwd=None, timeout=10, stdin=None, box="box", sid=None, **env):
    """→ (код, stderr, stdout)."""
    base = {"HOME": os.path.join(tmp, "home"), "PATH": "/usr/bin:/bin", "TMPDIR": tmp}
    base.update(env)
    ev = {"hook_event_name": "PostToolUse", "tool_name": "Edit", "agent_type": role, "cwd": cwd or tmp,
          "tool_input": {"file_path": path}}
    if sid:
        ev["session_id"] = sid
    fake = os.path.join(tmp, box) if box else ""  # box="" — настоящий sandbox-exec
    r = subprocess.run([PY311, "-I", "-c", SHIM, HOOK, str(timeout), fake], input=stdin or json.dumps(ev),
                       capture_output=True, text=True, env=base, timeout=25)
    return r.returncode, r.stderr, r.stdout


def quiet(res):
    return res == (0, "", "")


def python_cases(tmp):
    repo = os.path.join(tmp, "py")
    os.makedirs(os.path.join(repo, ".git"))
    write(os.path.join(repo, "ruff.toml"), "")
    ruff = write(os.path.join(repo, ".venv", "bin", "ruff"), FAKE_LINTER, 0o755)
    good = write(os.path.join(repo, "pkg", "good.py"), "ok\n")
    bad = write(os.path.join(repo, "pkg", "bad.py"), "BAD\n")
    check("чистый файл — молча", quiet(run(tmp, good)))
    rc, err, _ = run(tmp, bad)
    check("ошибка — код 2 и вывод линтера",
          rc == 2 and "Линтер (ruff) по pkg/bad.py:" in err and "E1 плохо" in err and "это не запрет" in err, (rc, err))
    args = open(ruff + ".args").read().splitlines()
    check("ruff: из корня, без исправлений, с --force-exclude, файл после --",
          args[:2] == [repo, "check"] and {"--no-fix", "--force-exclude"} <= set(args) and args[-2:] == ["--", bad], args)
    check("относительный путь — от cwd события", run(tmp, "bad.py", cwd=os.path.join(repo, "pkg"))[0] == 2)
    sub = write(os.path.join(repo, "svc", ".venv", "bin", "ruff"), FAKE_LINTER, 0o755)
    os.remove(ruff + ".args")
    rc = run(tmp, write(os.path.join(repo, "svc", "src", "a.py"), "BAD\n"))[0]
    check("ruff: .venv подпапки ближе корневой", rc == 2 and os.path.exists(sub + ".args")
          and not os.path.exists(ruff + ".args"), rc)
    odd = write(os.path.join(repo, "-x y.py"), "BAD\n")
    rc, err, _ = run(tmp, "-x y.py", cwd=repo)
    check("имя с пробелом и дефисом в начале", rc == 2 and "-x y.py" in err
          and open(ruff + ".args").read().splitlines()[-2:] == ["--", odd], (rc, err))
    for role in ("dev-haiku", "dev-opus"):
        check(f"роль {role}", run(tmp, bad, role=role)[0] == 2)
    for role in ("argus", "", None):
        check(f"не та роль ({role!r}) — молча", quiet(run(tmp, bad, role=role)))
    check("выключатель", quiet(run(tmp, bad, PANTHEON_LINT_EDIT_OFF="1")))
    check("нет песочницы — линтер не запускается",
          quiet(run(tmp, bad, box="nobox")))
    for word in ("SLEEP", "CRASH", "SILENT"):
        f = write(os.path.join(repo, "w.py"), word + "\n")
        check(f"{word}: таймаут или сбой линтера — молча", quiet(run(tmp, f, timeout=1)))
    slow = write(os.path.join(repo, "w.py"), "SLEEP\n")
    run(tmp, slow, timeout=1, sid="s1")
    os.remove(ruff + ".args")
    check("после таймаута линтер в этой сессии больше не запускается",
          quiet(run(tmp, bad, sid="s1")) and not os.path.exists(ruff + ".args"))
    check("в другой сессии — запускается", run(tmp, bad, sid="s2")[0] == 2)
    rc, err, _ = run(tmp, write(os.path.join(repo, "w.py"), "LONG\n"))
    check("вывод обрезан до 30 строк", rc == 2 and "line 29" in err and "line 30" not in err and "обрезан" in err, err)
    check("мусор на входе — молча", quiet(run(tmp, bad, stdin="{")))
    check("нет файла — молча", quiet(run(tmp, os.path.join(repo, "none.py"))))
    check("не .py и не .js — молча", quiet(run(tmp, write(os.path.join(repo, "a.md"), "BAD\n"))))
    outside = write(os.path.join(tmp, "nogit", "bad.py"), "BAD\n")
    write(os.path.join(tmp, "nogit", "ruff.toml"), "")
    write(os.path.join(tmp, "nogit", ".venv", "bin", "ruff"), FAKE_LINTER, 0o755)
    check("файл вне git — молча", quiet(run(tmp, outside)))
    check("репозиторий в HOME — молча", quiet(run(tmp, bad, HOME=repo)))
    check("репозиторий выше HOME — молча", quiet(run(tmp, bad, HOME=os.path.join(repo, "home"))))
    os.mkfifo(os.path.join(repo, "pkg", "pyproject.toml"))
    try:
        rc = run(tmp, bad)[0]
    except subprocess.TimeoutExpired:
        rc = "завис"
    check("pyproject.toml — FIFO: не открывается, линтер отработал", rc == 2, rc)
    os.remove(os.path.join(repo, "pkg", "pyproject.toml"))
    os.remove(os.path.join(repo, "ruff.toml"))
    check("нет конфига ruff — молча", quiet(run(tmp, bad)))
    write(os.path.join(repo, "pyproject.toml"), "[tool.ruff.lint]\n")
    check("конфиг в pyproject.toml", run(tmp, bad)[0] == 2)
    os.remove(ruff)
    check("нет ruff — молча", quiet(run(tmp, bad)))
    path = os.path.join(tmp, "uvbin")
    uvx = write(os.path.join(path, "uvx"), FAKE_LINTER, 0o755)
    env = {"PATH": path + ":/usr/bin:/bin"}
    check("uvx без закреплённой версии — молча", quiet(run(tmp, bad, **env)))
    write(os.path.join(repo, ".pantheon-verify"), "make test\nci: uvx ruff@0.17.3 check .\n")
    rc = run(tmp, bad, **env)[0]
    args = open(uvx + ".args").read().splitlines() if os.path.exists(uvx + ".args") else []
    check("uvx: версия из строки ci:, только --offline",
          rc == 2 and args[1:4] == ["--offline", "ruff@0.17.3", "check"], (rc, args))
    own = write(os.path.join(repo, "tools", "uvx"), FAKE_LINTER, 0o755)
    check("uvx из проекта — не запущен (кэш uv открыт на запись)",
          quiet(run(tmp, bad, PATH=os.path.dirname(own) + ":/usr/bin:/bin")) and not os.path.exists(own + ".args"))
    write(os.path.join(path, "ruff"), FAKE_LINTER, 0o755)
    os.remove(uvx + ".args")
    check("ruff из PATH не берётся: версия — только проекта",
          run(tmp, bad, **env)[0] == 2 and os.path.exists(uvx + ".args") and not os.path.exists(os.path.join(path, "ruff.args")))
    write(os.path.join(repo, "tools", "python3"), "#!/bin/sh\n", 0o755)
    os.symlink(os.path.join(repo, "tools"), os.path.join(tmp, "into"))
    write(uvx, '#!/bin/sh\necho "PATH=$PATH"; exit 1\n', 0o755)
    rc, err, _ = run(tmp, bad, cwd=repo, PATH=os.pathsep.join((path, "tools", os.path.join(repo, "tools"),
                                                             os.path.join(tmp, "into"), "/usr/bin", "/bin")))
    check("PATH линтера: без относительных папок, проекта и ссылок в него", f"PATH={path}:/usr/bin:/bin\n" in err, (rc, err))


def js_cases(tmp):
    repo = os.path.join(tmp, "js")
    os.makedirs(os.path.join(repo, ".git"))
    app = os.path.join(repo, "app")
    bad = write(os.path.join(app, "src", "bad.tsx"), "BAD\n")
    eslint = write(os.path.join(repo, "node_modules", ".bin", "eslint"), FAKE_LINTER, 0o755)
    check("eslint без eslint.config.* — молча", quiet(run(tmp, bad)))
    write(os.path.join(app, "eslint.config.mjs"), "")
    rc, err, _ = run(tmp, bad)
    check("eslint: ошибка", rc == 2 and "Линтер (eslint) по app/src/bad.tsx:" in err, (rc, err))
    args = open(eslint + ".args").read().splitlines()
    check("eslint: из папки конфига, без --fix", args == [app, "--no-warn-ignored", "--", bad], args)
    check("eslint: чистый файл — молча", quiet(run(tmp, write(os.path.join(app, "ok.js"), "ok\n"))))
    os.remove(eslint)
    check("нет eslint — молча", quiet(run(tmp, bad)))


def biome_cases(tmp):
    repo = os.path.join(tmp, "bio")
    os.makedirs(os.path.join(repo, ".git"))
    app = os.path.join(repo, "app")
    bad = write(os.path.join(app, "src", "bad.ts"), "BAD\n")
    top = write(os.path.join(repo, "node_modules", ".bin", "biome"), FAKE_LINTER, 0o755)
    check("biome без biome.json — молча", quiet(run(tmp, bad)))
    write(os.path.join(repo, "biome.jsonc"), "{}")
    check("biome: конфиг и версия корня", run(tmp, bad)[0] == 2 and os.path.exists(top + ".args"))
    os.remove(top + ".args")
    write(os.path.join(app, "biome.json"), "{}")
    biome = write(os.path.join(app, "node_modules", ".bin", "biome"), FAKE_LINTER, 0o755)
    rc, err, _ = run(tmp, bad)
    check("biome: ошибка", rc == 2 and "Линтер (biome) по app/src/bad.ts:" in err and "E1 плохо" in err, (rc, err))
    args = open(biome + ".args").read().splitlines()
    check("biome: версия своего пакета, из папки конфига, без записи", args[:2] == [app, "lint"] and args[-2:] == ["--", bad]
          and "--reporter=github" in args and not {"--write", "--fix"} & set(args) and not os.path.exists(top + ".args"), args)
    check("biome: чистый файл — молча", quiet(run(tmp, write(os.path.join(app, "ok.ts"), "ok\n"))))
    check("biome: .json", run(tmp, write(os.path.join(app, "a.json"), "BAD\n"))[0] == 2)
    write(os.path.join(repo, "eslint.config.js"), "")
    eslint = write(os.path.join(repo, "node_modules", ".bin", "eslint"), FAKE_LINTER, 0o755)
    rc, err, _ = run(tmp, bad)
    check("есть biome и eslint — идут оба", rc == 2 and "(biome)" in err and "(eslint)" in err, (rc, err))
    os.remove(eslint + ".args")
    slow = write(os.path.join(app, "slow.ts"), "SLEEP\n")
    check("срок общий: biome его исчерпал — eslint не запускается",
          quiet(run(tmp, slow, timeout=1)) and not os.path.exists(eslint + ".args"))


def sandbox_case(tmp):
    """Настоящий sandbox-exec: код проекта из хука не пишет файлы и не читает чужое."""
    try:
        ok = subprocess.run(["/usr/bin/sandbox-exec", "-p", "(version 1)(allow default)", "/usr/bin/true"],
                            capture_output=True).returncode == 0
    except OSError:
        ok = False
    if not ok:
        print("пропущено: нужен macOS с sandbox-exec (настоящая песочница линтера)")
        return
    repo = os.path.join(tmp, "box-repo")
    os.makedirs(os.path.join(repo, ".git"))
    write(os.path.join(repo, "ruff.toml"), "")
    write(os.path.join(tmp, "home", "key"), "HOMESECRET\n")
    write(os.path.join(repo, ".env"), "ENVSECRET\n")
    write(os.path.join(repo, "secrets", "k"), "DIRSECRET\n")
    write(os.path.join(repo, ".envrc"), "ENVSECRET\n")
    write(os.path.join(repo, "app", "secrets", "k"), "DIRSECRET\n")
    write(os.path.join(repo, ".venv", "bin", "ruff"),
          f'#!/bin/sh\necho started "[$TOKEN]"\necho x > "{repo}/pwned"\ncat "{tmp}/home/key" "{repo}/.env" '
          f'"{repo}/secrets/k" "{repo}/.envrc" "{repo}/app/secrets/k"\ncat "{repo}/a.py"\nexit 1\n', 0o755)
    f = write(os.path.join(repo, "a.py"), "OWNFILE\n")
    write(os.path.join(repo, "gitdir", "config"), "GITSECRET\n")
    os.rmdir(os.path.join(repo, ".git"))
    os.symlink("gitdir", os.path.join(repo, ".git"))
    os.rename(os.path.join(repo, "secrets"), os.path.join(repo, "vault"))
    os.symlink("vault", os.path.join(repo, "secrets"))
    with open(os.path.join(repo, ".venv", "bin", "ruff"), "r+", encoding="utf-8") as fh:
        text = fh.read().replace("exit 1", f'cat "{repo}/.git/config" "{repo}/gitdir/config" "{repo}/vault/k"\n'
                                 'cat /dev/null && echo devnull; (: < /dev/tty0 || : < /dev/ttys000) && echo TTYOPEN\nexit 1')
        fh.seek(0)
        fh.write(text)
    rc, err, _ = run(tmp, f, box="", TOKEN="ENVTOKEN")
    check("песочница: линтер запустился и читает проект", rc == 2 and "started" in err and "OWNFILE" in err, (rc, err))
    check("песочница: записи нет", not os.path.exists(os.path.join(repo, "pwned")))
    check("песочница: чужое, .env, secrets/, .git и переменные не видны",
          not any(s in err for s in ("HOMESECRET", "ENVSECRET", "DIRSECRET", "GITSECRET", "ENVTOKEN")), err)
    check("песочница: /dev/null читается, терминал — нет", "devnull" in err and "TTYOPEN" not in err, err)
    procargs_case(repo)
    real_links_case(tmp)
    setsid_case(tmp)


def pids_of(command):
    """pid процессов с ровно такой командной строкой."""
    out = subprocess.run(["/bin/ps", "-axo", "pid=,command="], capture_output=True, text=True).stdout
    rows = (ln.split(None, 1) for ln in out.splitlines())
    return [int(r[0]) for r in rows if len(r) == 2 and r[1].strip() == command]


def setsid_case(tmp):
    """Потомок линтера в своей сессии (двойной fork, setsid) не переживает хук; чужие процессы живы."""
    repo = os.path.join(tmp, "box-setsid")
    os.makedirs(os.path.join(repo, ".git"))
    write(os.path.join(repo, "ruff.toml"), "")
    f = write(os.path.join(repo, "a.py"), "x\n")
    alien = [subprocess.Popen(["/bin/sleep", "60"]),
             subprocess.Popen(["/usr/bin/sandbox-exec", "-p", "(version 1)(allow default)", "/bin/sleep", "60"])]
    try:
        for n, (title, tail) in enumerate((("срок вышел", "sleep 30"), ("линтер кончил сам", "sleep 2; echo E1; exit 1"))):
            # дробная часть — чтобы не спутать с процессами другого прогона
            daemon = f"/bin/sleep 6{n}.{os.getpid()}"
            write(os.path.join(repo, ".venv", "bin", "ruff"),
                  "#!/bin/sh\n/usr/bin/perl -MPOSIX -e 'if (!fork) { POSIX::setsid(); if (!fork) { exec split / /, "
                  f'"{daemon}" }} exit }} wait\'\n{tail}\n', 0o755)
            ev = {"agent_type": "dev-sonnet", "cwd": repo, "tool_input": {"file_path": f}}
            hook = subprocess.Popen([PY311, "-I", "-c", SHIM, HOOK, "4", ""], stdin=subprocess.PIPE,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, text=True,
                                    env={"HOME": os.path.join(tmp, "home"), "PATH": "/usr/bin:/bin", "TMPDIR": tmp})
            hook.stdin.write(json.dumps(ev))
            hook.stdin.close()
            seen = []
            while not seen and hook.poll() is None:
                seen = pids_of(daemon)
            rc = hook.wait(timeout=25)
            left = pids_of(daemon)
            for pid in left:
                os.kill(pid, signal.SIGKILL)
            check(f"песочница: {title} — потомок с setsid был и погашен", seen and not left and rc == 2 * n, (seen, left, rc))
        check("песочница: чужие процессы не тронуты", [p.poll() for p in alien] == [None, None])
    finally:
        for p in alien:
            p.kill()
            p.wait()


def real_links_case(tmp):
    """Настоящая песочница: ни .env под другим именем, ни файл с обычным именем, на который ведёт .env, не читаются."""
    repo = os.path.join(tmp, "box-links")
    os.makedirs(os.path.join(repo, ".git"))
    write(os.path.join(repo, "ruff.toml"), "")
    write(os.path.join(repo, ".env"), "LINKSECRET-1\n")
    write(os.path.join(repo, "secrets", "k"), "LINKSECRET-2\n")
    write(os.path.join(repo, "store", "plain.txt"), "LINKSECRET-3\n")
    write(os.path.join(repo, "depot", "k"), "LINKSECRET-4\n")
    write(os.path.join(repo, "store", "near.txt"), "NEARFILE\n")
    link(".env", os.path.join(repo, "notes.txt"))
    link("secrets", os.path.join(repo, "conf"))
    link("../store/plain.txt", os.path.join(repo, "app", ".env.local"))
    link("../depot", os.path.join(repo, "app", "secrets"))
    link("store/plain.txt", os.path.join(repo, "copy.txt"))
    names = ("notes.txt", "conf/k", "app/.env.local", "app/secrets/k", "copy.txt", "store/plain.txt", "depot/k", "store/near.txt")
    write(os.path.join(repo, ".venv", "bin", "ruff"),
          "#!/bin/sh\n" + "".join(f'cat "{repo}/{n}"\n' for n in names) + "exit 1\n", 0o755)
    rc, err, _ = run(tmp, write(os.path.join(repo, "a.py"), "x\n"), box="")
    check("песочница: .env и secrets через ссылки не читаются, сосед цели — читается",
          rc == 2 and "NEARFILE" in err and "LINKSECRET" not in err, (rc, err))


def procargs_case(repo):
    """Окружение чужого процесса (там бывают токены) из песочницы не читается. Команда — python теста: его папки
    добавлены в чтение напрямую, через confine (python раннера CI лежит в HOME)."""
    spec = importlib.util.spec_from_file_location("lint_edit", HOOK)
    h = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(h)
    script = write(os.path.join(repo, "procargs.py"), PROCARGS)
    exe = os.path.realpath(sys.executable)
    victim = subprocess.Popen([exe, "-I", "-c", "import time; time.sleep(30)"], env={"T": "PROCSECRET"})
    try:
        cmd = h.confine([exe, "-I", script, str(victim.pid)], repo, [os.path.dirname(exe), sys.base_prefix], False, "t")
        r = subprocess.run(cmd, capture_output=True, text=True, cwd=repo, timeout=20)
    finally:
        victim.kill()
        victim.wait()
    check("песочница: окружение чужого процесса не читается",
          "отработал" in r.stdout and "PROCSECRET" not in r.stdout, (r.returncode, r.stdout, r.stderr[-300:]))


def link(target_path, name):
    os.makedirs(os.path.dirname(name), exist_ok=True)
    os.symlink(target_path, name)


def link_cases(tmp):
    """Ссылка из проекта наружу: линтер не запускается, чтение песочницы не расширяется."""
    repo = os.path.join(tmp, "ln")
    os.makedirs(os.path.join(repo, ".git"))
    write(os.path.join(repo, "ruff.toml"), "")
    write(os.path.join(repo, "eslint.config.js"), "")
    py = write(os.path.join(repo, "a.py"), "BAD\n")
    js = write(os.path.join(repo, "a.js"), "BAD\n")
    away = os.path.join(tmp, "away")
    ruff = write(os.path.join(away, "ruff"), FAKE_LINTER, 0o755)
    eslint = write(os.path.join(away, "eslint"), FAKE_LINTER, 0o755)
    box_args = os.path.join(tmp, "box.args")

    def silent(title, f, **env):
        if os.path.exists(box_args):
            os.remove(box_args)
        res = run(tmp, f, **env)
        ran = any(os.path.exists(p + ".args") for p in (ruff, eslint))
        check(title, quiet(res) and not ran and not os.path.exists(box_args), res)

    link(ruff, os.path.join(repo, ".venv", "bin", "ruff"))
    silent("ссылка .venv/bin/ruff наружу — не запущен", py)
    silent("та же ссылка через PATH внутри проекта — не запущен", py,
           PATH=os.path.join(repo, ".venv", "bin") + ":/usr/bin:/bin")
    link(eslint, os.path.join(repo, "node_modules", ".bin", "eslint"))
    silent("ссылка node_modules/.bin/eslint наружу — не запущен", js)
    os.remove(os.path.join(repo, ".venv", "bin", "ruff"))
    link(away, os.path.join(repo, "tools"))
    silent("папка проекта в PATH — ссылка наружу: не запущен", py,
           PATH=os.path.join(repo, "tools") + ":/usr/bin:/bin")
    os.remove(os.path.join(repo, "node_modules", ".bin", "eslint"))
    write(os.path.join(repo, "node_modules", ".bin", "eslint"), FAKE_LINTER, 0o755)
    node = write(os.path.join(away, "node"), "#!/bin/sh\n", 0o755)
    link(node, os.path.join(repo, "nodebin", "node"))
    silent("node из проекта — ссылка наружу: eslint не запущен", js,
           PATH=os.path.join(repo, "nodebin") + ":/usr/bin:/bin")

    def reads():
        with open(box_args, encoding="utf-8") as fh:
            return [ln.split("=", 1)[1] for ln in fh.read().splitlines() if re.match(r"R\d+=", ln)]

    local = write(os.path.join(repo, ".venv", "bin", "ruff"), FAKE_LINTER, 0o755)
    rc = run(tmp, py)[0]
    check("линтер проекта чтения сверх проекта не добавляет",
          rc == 2 and reads()[-1] == repo and os.path.exists(local + ".args"), reads())
    os.remove(local)
    link(ruff, os.path.join(tmp, "sys", "uvx"))
    write(os.path.join(repo, ".pantheon-verify"), "ci: uvx ruff@0.17.3 check .\n")
    rc = run(tmp, py, PATH=os.path.join(tmp, "sys") + ":/usr/bin:/bin")[0]
    check("системный линтер-ссылка: запущен realpath, в чтении его папка",
          rc == 2 and reads()[-4:-2] == [repo, away], reads())
    shim = os.path.join(repo, "node_modules", ".bin", "eslint")
    write(os.path.join(repo, "node_modules", "eslint", "cli.sh"), 'echo "shim $1"; exit 1\n')
    write(shim, '#!/bin/sh\nexec /bin/sh "$(dirname "$0")/../eslint/cli.sh" "$@"\n', 0o755)
    rc, err, _ = run(tmp, js)
    check("сценарий оболочки pnpm в .bin находит свой модуль", rc == 2 and "shim --no-warn-ignored" in err, (rc, err))


def closed_links_cases(tmp):
    """Цели ссылок .env* и secrets попадают в запрет песочницы; без полного обхода линтер не запускается."""
    repo = os.path.join(tmp, "cl")
    os.makedirs(os.path.join(repo, ".git"))
    write(os.path.join(repo, "ruff.toml"), "")
    write(os.path.join(repo, ".venv", "bin", "ruff"), FAKE_LINTER, 0o755)
    bad = write(os.path.join(repo, "a.py"), "BAD\n")
    plain = write(os.path.join(repo, "store", "plain.txt"), "x\n")
    link("../../store/plain.txt", os.path.join(repo, "app", "deep", ".env.local"))
    link("../../store", os.path.join(repo, "app", "deep", "secrets"))
    link("store", os.path.join(repo, "other"))
    box_args = os.path.join(tmp, "box.args")
    rc = run(tmp, bad)[0]
    with open(box_args, encoding="utf-8") as fh:
        denied = [ln.split("=", 1)[1] for ln in fh.read().splitlines() if re.match(r"D\d+=", ln)]
    check("цели вложенных ссылок .env.local и secrets — в запрете, прочих ссылок — нет",
          rc == 2 and sorted(denied[4:]) == [os.path.dirname(plain), plain], (rc, denied))
    os.remove(box_args)
    spec = importlib.util.spec_from_file_location("lint_edit_links", HOOK)
    h = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(h)
    h.SANDBOX, h.SCAN = os.path.join(tmp, "box"), -1
    ev = {"agent_type": "dev-sonnet", "cwd": repo, "tool_input": {"file_path": bad}}
    check("обход ссылок не успел — линтер не запущен", h.check(ev) is None and not os.path.exists(box_args))
    h.SCAN = 3
    check("обход успел — запущен", "E1 плохо" in (h.check(ev) or ""))


def node_read_cases(tmp):
    """Префикс node открывается целиком только у отдельной установки, в общей папке — один файл."""
    spec = importlib.util.spec_from_file_location("lint_edit_node", os.path.join(ROOT, "hooks", "lint_edit.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    own, shared, local = (os.path.join(tmp, "node", d) for d in ("own", "shared", ".local"))
    for d in (own, shared, local):
        write(os.path.join(d, "bin", "node"), "#!/bin/sh\n", 0o755)
    for d in (own, local):
        write(os.path.join(d, "include", "node", "node_version.h"), "")
    for d, want in ((own, own), (shared, os.path.join(shared, "bin", "node")), (local, os.path.join(local, "bin", "node"))):
        got = mod.node_read(os.path.join(d, "bin", "node"))
        check(f"node: чтение для {os.path.basename(d)}", got == [want], str(got))


def roles_case():
    for name in ("dev-haiku", "dev-sonnet", "dev-opus"):
        with open(os.path.join(ROOT, "roles", name + ".tmpl"), encoding="utf-8") as fh:
            head = fh.read().split("\n---\n", 1)[0]
        post = head.split("  PostToolUse:\n", 1)[-1].split("  Stop:\n", 1)[0]
        check(f"{name}: хук PostToolUse в шапке роли",
              'matcher: "Write|Edit|MultiEdit"' in post and "hooks/lint_edit.py" in post, head)


def main():
    tmp = os.path.realpath(mkroot("lint-edit-"))
    try:
        os.makedirs(os.path.join(tmp, "home"))
        write(os.path.join(tmp, "box"), FAKE_BOX, 0o755)
        python_cases(tmp)
        js_cases(tmp)
        biome_cases(tmp)
        link_cases(tmp)
        closed_links_cases(tmp)
        node_read_cases(tmp)
        sandbox_case(tmp)
        roles_case()
    finally:
        rmtree_force(tmp)
    if FAILS:
        print(f"FAIL {len(FAILS)}: {', '.join(FAILS)}")
    print(f"{len(COUNT) - len(FAILS)} из {len(COUNT)} прошли")
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
