#!/usr/bin/env python3
"""affected-map.py (metis-1673): упавший при сборке файл тестов идёт после всех ещё раз, по одному.

Временный репозиторий с плагином alpha: test_fail падает оба раза, test_flaky и test_late — только первый (отметка вне
копии), test_ok зелёный. Без повтора упало бы три из четырёх — «больше половины», код 1. Запуск: python3 -I <этот файл>
"""
import contextlib
import importlib.util
import io
import os
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _py311 import mkroot  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN = os.path.dirname(HERE)
MAPPER = os.path.join(PLUGIN, "scripts", "affected-map.py")
ROOT = mkroot("map-retry-")
fails = []
total = 0


def check(name, cond, extra=""):
    global total
    total += 1
    print(("ok   " if cond else "FAIL ") + name + ("" if cond else f"  {str(extra)[-1500:]}"))
    if not cond:
        fails.append(name)


def put(path, body):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(body)


GENV = {k: v for k, v in os.environ.items() if not k.startswith("RUN_TESTS_")}
GENV.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t",
            GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t", RUN_TESTS_CACHE=os.path.join(ROOT, "cache"))
repo = os.path.join(ROOT, "repo")
alpha = os.path.join(repo, "plugins", "alpha")
journal = os.path.join(ROOT, "journal")
HEAD = ("import os, sys, time\nP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))\n"
        f"J = {journal!r}\n\ndef note(s):\n    with open(J, 'a') as fh:\n        fh.write(s + '\\n')\n\n")
OK = "print('ok   один')\nprint('1 из 1 прошли')\n"


def flaky(name):
    """Первый прогон открывает lib/<name>_a.txt и падает, второй открывает lib/<name>_b.txt и проходит."""
    return (HEAD + f"again = os.path.exists(J + '.{name}')\nopen(J + '.{name}', 'a').close()\n"
            f"open(os.path.join(P, 'lib', '{name}_b.txt' if again else '{name}_a.txt')).read()\n"
            f"note('начало {name}')\ntime.sleep(1)\nnote('конец {name}')\n"
            f"if not again:\n    print('FAIL хвост {name}')\n    sys.exit(1)\n" + OK)


for n in ("flaky", "late"):
    put(os.path.join(alpha, "lib", f"{n}_a.txt"), "a\n")
    put(os.path.join(alpha, "lib", f"{n}_b.txt"), "b\n")
    put(os.path.join(alpha, "tests", f"test_{n}.py"), flaky(n))
put(os.path.join(alpha, "tests", "test_fail.py"), HEAD + "note('начало fail')\ntime.sleep(1)\nnote('конец fail')\n"
    "print('ok   a')\nprint('FAIL хвост fail')\nsys.exit(1)\n")
put(os.path.join(alpha, "tests", "test_ok.py"), OK)
for args in (("init", "-q", "-b", "main"), ("add", "-A"), ("commit", "-q", "-m", "база")):
    subprocess.run(["git", *args], cwd=repo, env=GENV, stdout=subprocess.DEVNULL, check=True)

spec = importlib.util.spec_from_file_location("affected_map_mod", MAPPER)
AMOD = importlib.util.module_from_spec(spec)
spec.loader.exec_module(AMOD)

mout = os.path.join(ROOT, "map.json")
r = subprocess.run([sys.executable, "-I", MAPPER, "-j", "3", "--out", mout, alpha], env=GENV, stdout=subprocess.PIPE,
                   stderr=subprocess.STDOUT, text=True, timeout=180)
check("код 0: «больше половины упало» — по итогу после повтора", r.returncode == 0, r.stdout)
mm, why = AMOD.RT.load_map(mout)
mm = mm or {"broken": set(), "files": {}}
check("broken — только упавший дважды", mm["broken"] == {"alpha/test_fail.py"}, (mm["broken"], why, r.stdout))
for n in ("flaky", "late"):
    for half in "ab":
        path = f"plugins/alpha/lib/{n}_{half}.txt"
        check(f"связи обоих прогонов: {path}", mm["files"].get(path) == {f"alpha/test_{n}.py"}, mm["files"].get(path))
lines = r.stdout.splitlines()
again = [i for i, ln in enumerate(lines) if ln.endswith(" · повтор")]
once = [i for i, ln in enumerate(lines) if ln.startswith("сбой ") or (ln.startswith("ok  ") and i not in again)]
check("повторы — после всех прогонов, ровно три; в итоге «повторено 3» и «упало в копии 1»",
      len(again) == 3 and len(once) == 4 and max(once) < min(again)
      and "повторено 3), упало в копии 1 (alpha/test_fail.py)" in r.stdout, r.stdout)
check("прошедший на повторе — без строки FAIL и без хвоста; упавший дважды — один FAIL и один хвост",
      "хвост flaky" not in r.stdout and "хвост late" not in r.stdout
      and [ln.split(" · ")[0] for ln in lines if ln.startswith("FAIL ")] == ["FAIL alpha/test_fail.py"]
      and r.stdout.count("     | FAIL хвост fail") == 1, r.stdout)
with open(journal, encoding="utf-8") as fh:
    last = fh.read().splitlines()[-6:]
check("повторы без соседей: начало и конец каждого подряд",
      sorted(last[::2]) == ["начало fail", "начало flaky", "начало late"]
      and [x.replace("начало", "конец") for x in last[::2]] == last[1::2], last)

# повтор не влезает в срок сборки — не начинается, файл остаётся в broken с хвостом; копии убраны
buf, was, tmp = io.StringIO(), AMOD.RETRY_UNTIL, tempfile.tempdir
AMOD.RETRY_UNTIL, tempfile.tempdir = 0, os.path.join(ROOT, "tmp")
os.mkdir(tempfile.tempdir)
try:
    with contextlib.redirect_stdout(buf):
        got = AMOD.run_all(repo, AMOD.tracked(repo), [(alpha, "alpha/test_fail.py")], {"alpha": "plugins/alpha"}, 1)
    left = os.listdir(tempfile.tempdir)
finally:
    AMOD.RETRY_UNTIL, tempfile.tempdir = was, tmp
out = buf.getvalue()
check("срок вышел: без повтора, в broken, FAIL с хвостом, копии убраны",
      got[1] == ["alpha/test_fail.py"] and got[3] == 0 and "FAIL alpha/test_fail.py · " in out
      and "без повтора: вышел срок сборки" in out and "     | FAIL хвост fail" in out and left == [], (got, out, left))

shutil.rmtree(ROOT, ignore_errors=True)
print(f"\n{total - len(fails)} из {total} прошли")
sys.exit(1 if fails else 0)
