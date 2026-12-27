#!/usr/bin/env python3
"""Большие файлы плана (metis-1544): плановый коммит берёт изменённый файл больше 300 КБ не чаще раза в сутки,
последняя версия не теряется и не мешает слиянию; `pantheon check` называет такой файл.

Запуск: python3 -I plugins/pantheon/tests/test_big_files.py  (код выхода 0 — все прошли)
Настоящий git во временной папке (remote — голый репозиторий там же); настоящий ~/ai/pantheon не трогается.
"""
import atexit
import os
import shutil
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _py311 import PY311, mkroot  # noqa: E402

ROOT = os.path.realpath(mkroot("big-files-"))
atexit.register(shutil.rmtree, ROOT, True)
LIB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lib")
results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"  [{detail}]"))


home, state = os.path.join(ROOT, "home"), os.path.join(ROOT, "state")
os.makedirs(home)
os.makedirs(state)
GENV = {"PATH": os.environ["PATH"], "HOME": home, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
        "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
KB = 1024
BIG = "handoff/big.md"
NOW = int(time.time())
n = [0]


def git(repo, *args):
    return subprocess.run(["git", "-C", repo, *args], env=GENV, capture_output=True, text=True, check=True).stdout


def put(repo, rel, text):
    p = os.path.join(repo, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as fh:
        fh.write(text)


def body(mark, size=400 * KB):
    """Текст нужного размера; первая строка отличает версии и не мешает слиянию с дописанным в конец."""
    return mark + "\n" + "x\n" * ((size - len(mark) - 1) // 2)


def fresh():
    """Копия плана с remote; в обоих — маленький a.md и большой BIG, закоммиченные только что."""
    n[0] += 1
    bare, pan = os.path.join(ROOT, f"bare{n[0]}"), os.path.join(ROOT, f"pan{n[0]}")
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", bare], env=GENV, check=True)
    subprocess.run(["git", "clone", "-q", bare, pan], env=GENV, capture_output=True, check=True)
    git(pan, "symbolic-ref", "HEAD", "refs/heads/main")
    put(pan, "a.md", "a\n")
    put(pan, BIG, body("v1"))
    git(pan, "add", "-A")
    git(pan, "commit", "-q", "-m", "init")
    git(pan, "push", "-q", "-u", "origin", "main")
    return bare, pan


def run(pan, code, t):
    env = {**GENV, "PANTHEON_HOME": pan, "PANTHEON_STATE": state, "PANTHEON_NOW": str(t),
           "PANTHEON_NOTIFY_LOG": os.path.join(ROOT, "notify.log")}
    probe = f"import sys; sys.path.insert(0, {LIB!r}); import pantheon as p\n{code}"
    return subprocess.run([PY311, "-I", "-c", probe], env=env, capture_output=True, text=True, timeout=60)


def commit(pan, t=NOW):
    r = run(pan, "sys.exit(p.commit())", t)
    check(f"pantheon commit прошёл ({os.path.basename(pan)})", r.returncode == 0, (r.returncode, r.stderr))


def head(repo, rel, rev="HEAD"):
    """Первая строка файла в коммите rev."""
    return git(repo, "show", f"{rev}:{rel}").split("\n", 1)[0]


def commits(repo):
    return int(git(repo, "rev-list", "--count", "HEAD"))


# отложен внутри суток, мелкое уходит как раньше
bare, pan = fresh()
put(pan, BIG, body("v2"))
put(pan, "a.md", "a2\n")
commit(pan)
check("большой файл в пределах суток не коммитится", head(pan, BIG) == "v1", head(pan, BIG))
check("мелкий файл коммитится и уходит в remote", head(bare, "a.md", "main") == "a2")
check("последняя версия большого цела в копии", open(os.path.join(pan, BIG)).read().startswith("v2\n"))
loose = git(pan, "hash-object", BIG).strip()
r = subprocess.run(["git", "-C", pan, "cat-file", "-e", loose], env=GENV, capture_output=True)
check("отложенная версия не легла в .git", r.returncode != 0, loose)

# изменён только он — пустого коммита и ошибки нет
before = commits(pan)
commit(pan)
check("изменён только отложенный: коммита нет", commits(pan) == before, commits(pan))

# через сутки — коммит последней версии
put(pan, BIG, body("v3"))
commit(pan, NOW + 86400 + 3600)
check("через сутки коммитится последняя версия и уходит в remote", head(bare, BIG, "main") == "v3", head(bare, BIG, "main"))

# новый большой файл — сразу; файл меньше порога — как раньше
bare, pan = fresh()
put(pan, "handoff/new.md", body("n1"))
put(pan, "mid.md", body("m1", 200 * KB))
commit(pan)
check("первый коммит нового большого файла не откладывается", head(bare, "handoff/new.md", "main") == "n1")
put(pan, "mid.md", body("m2", 200 * KB))
commit(pan)
check("файл меньше порога коммитится каждый раз", head(bare, "mid.md", "main") == "m2")

# alerts.md — своя ротация, не откладывается
put(pan, "alerts.md", body("al1"))
commit(pan)
put(pan, "alerts.md", body("al2"))
commit(pan)
check("alerts.md не откладывается", head(bare, "alerts.md", "main") == "al2")


def other_side(bare, rel, text):
    """Коммит «с другого Mac»."""
    other = os.path.join(ROOT, f"other{n[0]}")
    subprocess.run(["git", "clone", "-q", bare, other], env=GENV, capture_output=True, check=True)
    put(other, rel, text)
    git(other, "add", "-A")
    git(other, "commit", "-q", "-m", "other")
    git(other, "push", "-q")


# другой Mac изменил отложенный файл — коммитим сейчас и сливаем
bare, pan = fresh()
put(pan, "handoff/big2.md", body("s1"))
commit(pan)
other_side(bare, BIG, body("v1") + "remote\n")
put(pan, BIG, body("lc"))            # та же длина метки: правка — только первая строка, конец не тронут
put(pan, "handoff/big2.md", body("s2"))
commit(pan)
merged = git(bare, "show", f"main:{BIG}")
check("изменён на обоих Mac: обе правки в remote", merged.startswith("lc\n") and merged.endswith("remote\n"),
      (merged[:20], merged[-20:]))
check("второй отложенный, не тронутый чужой стороной, так и ждёт",
      head(bare, "handoff/big2.md", "main") == "s1", head(bare, "handoff/big2.md", "main"))

# незаконченное слияние — ничего не откладываем: его коммит целый
bare, pan = fresh()
git(pan, "checkout", "-q", "-b", "side")
put(pan, "side.md", "s\n")
git(pan, "add", "-A")
git(pan, "commit", "-q", "-m", "side")
git(pan, "checkout", "-q", "main")
git(pan, "merge", "-q", "--no-ff", "--no-commit", "side")
put(pan, BIG, body("v2"))
commit(pan)
check("идёт слияние: большой файл коммитится вместе с ним", head(pan, BIG) == "v2", head(pan, BIG))

# другой Mac менял другое — отложенный так и ждёт, слияние проходит
bare, pan = fresh()
other_side(bare, "other.md", "o\n")
put(pan, BIG, body("v2"))
commit(pan)
check("чужая правка другого файла слита, большой всё ещё отложен",
      os.path.exists(os.path.join(pan, "other.md")) and head(pan, BIG) == "v1"
      and open(os.path.join(pan, BIG)).read().startswith("v2\n"), head(pan, BIG))

# pantheon check называет файл; тик молчит и тревог не заводит
bare, pan = fresh()
r = run(pan, "p.check_big_files(False)", NOW)
check("check: предупреждение с именем файла",
      "предупреждение · большой файл · " + BIG + ": " in r.stdout and "a.md" not in r.stdout, (r.stdout, r.stderr))
r = run(pan, "p.check(quiet=False)", NOW)
check("pantheon check печатает предупреждение", "большой файл · " + BIG in r.stdout, (r.stdout, r.stderr))
r = run(pan, "p.check_big_files(True)", NOW)
check("тик: ни строки, ни тревоги", r.returncode == 0 and r.stdout == ""
      and not os.path.exists(os.path.join(pan, "alerts.md")), (r.stdout, r.stderr))

print("\n%d/%d" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
