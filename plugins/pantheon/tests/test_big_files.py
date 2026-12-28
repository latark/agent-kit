#!/usr/bin/env python3
"""Большие файлы плана (metis-1544): плановый коммит берёт изменённый файл больше 300 КБ не чаще раза в сутки, больше
100 КБ и alerts.md — не чаще раза в 3 часа; последняя версия не теряется и не мешает слиянию; `pantheon check` называет такой файл.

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

# новый большой и средний файл — сразу; файл меньше 100 КБ — каждый проход
bare, pan = fresh()
put(pan, "handoff/new.md", body("n1"))
put(pan, "mid.md", body("m1", 200 * KB))
put(pan, "small.md", body("k1", 90 * KB))
commit(pan)
check("первый коммит нового большого файла не откладывается", head(bare, "handoff/new.md", "main") == "n1")
check("первый коммит нового среднего файла не откладывается", head(bare, "mid.md", "main") == "m1")
put(pan, "small.md", body("k2", 90 * KB))
commit(pan)
check("файл меньше 100 КБ коммитится каждый раз", head(bare, "small.md", "main") == "k2")

# 100–300 КБ: второй раз за 3 часа не коммитится, после 3 часов — коммитится
put(pan, "mid.md", body("m2", 200 * KB))
commit(pan, NOW + 3 * 3600 - 600)
check("средний файл в пределах 3 часов не коммитится, версия в копии",
      head(pan, "mid.md") == "m1" and open(os.path.join(pan, "mid.md")).read().startswith("m2\n"), head(pan, "mid.md"))
commit(pan, NOW + 3 * 3600 + 600)
check("средний файл через 3 часа коммитится и уходит в remote", head(bare, "mid.md", "main") == "m2",
      head(bare, "mid.md", "main"))

# alerts.md — только средняя ступень, и выше 300 КБ тоже
for label, size in (("200 КБ", 200 * KB), ("400 КБ", 400 * KB)):
    bare, pan = fresh()
    put(pan, "alerts.md", body("al1", size))
    commit(pan)
    put(pan, "alerts.md", body("al2", size))
    commit(pan, NOW + 3 * 3600 - 600)
    check(f"alerts.md {label}: в пределах 3 часов не коммитится", head(pan, "alerts.md") == "al1", head(pan, "alerts.md"))
    commit(pan, NOW + 3 * 3600 + 600)
    check(f"alerts.md {label}: через 3 часа коммитится и уходит", head(bare, "alerts.md", "main") == "al2",
          head(bare, "alerts.md", "main"))

# больше 300 КБ — прежние сутки, а не 3 часа
bare, pan = fresh()
put(pan, BIG, body("v2"))
commit(pan, NOW + 4 * 3600)
check("больше 300 КБ: через 4 часа всё ещё отложен", head(pan, BIG) == "v1", head(pan, BIG))

# другой Mac изменил отложенный средний файл — правки обеих сторон сливаются
bare, pan = fresh()
put(pan, "mid.md", body("m1", 200 * KB))
commit(pan)
other_mid = body("m1", 200 * KB) + "remote\n"
other = os.path.join(ROOT, f"othermid{n[0]}")
subprocess.run(["git", "clone", "-q", bare, other], env=GENV, capture_output=True, check=True)
put(other, "mid.md", other_mid)
git(other, "commit", "-q", "-am", "other")
git(other, "push", "-q")
put(pan, "mid.md", body("lc", 200 * KB))
commit(pan)
merged = git(bare, "show", "main:mid.md")
check("отложенный средний изменён на обоих Mac: обе правки в remote",
      merged.startswith("lc\n") and merged.endswith("remote\n"), (merged[:20], merged[-20:]))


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



# alerts.md check не называет и выше 300 КБ
bare, pan = fresh()
put(pan, "alerts.md", body("al1"))
git(pan, "add", "-A")
git(pan, "commit", "-q", "-m", "alerts")
r = run(pan, "p.check_big_files(False)", NOW)
check("check: alerts.md не называет", BIG in r.stdout and "alerts.md" not in r.stdout, (r.stdout, r.stderr))


def remote_files(bare):
    """Всё содержимое main в remote одной строкой: ищем маркеры конфликта."""
    return "".join(git(bare, "show", f"main:{rel}")
                   for rel in git(bare, "ls-tree", "-r", "-z", "--name-only", "main").split("\0") if rel)


def aborted(name, bare, pan, r, mark):
    """Конфликт: код ALERTED, слияние отменено, тревога, в remote нет маркеров, правка большого файла цела."""
    alerts = os.path.join(pan, "alerts.md")
    check(f"{name}: код 76, тревога, слияние отменено", r.returncode == 76 and os.path.exists(alerts)
          and "конфликт слияния" in open(alerts, encoding="utf-8").read()
          and not os.path.exists(os.path.join(pan, ".git", "MERGE_HEAD")), (r.returncode, r.stdout, r.stderr))
    check(f"{name}: в remote нет маркеров", "<<<<<<<" not in remote_files(bare))
    full = os.path.join(pan, BIG)
    check(f"{name}: последняя версия большого цела в копии и в HEAD", os.path.exists(full)
          and open(full, encoding="utf-8").read().startswith(mark + "\n") and head(pan, BIG) == mark, mark)


# другой Mac удалил большой файл и изменил a.md, здесь изменены оба: конфликт «изменён / удалён» не коммитим
bare, pan = fresh()
other = os.path.join(ROOT, f"other{n[0]}")
subprocess.run(["git", "clone", "-q", bare, other], env=GENV, capture_output=True, check=True)
git(other, "rm", "-q", BIG)
put(other, "a.md", "remote\n")
git(other, "add", "-A")
git(other, "commit", "-q", "-m", "other")
git(other, "push", "-q")
put(pan, BIG, body("v2"))
put(pan, "a.md", "local\n")
aborted("удалён на другом Mac, проход 1", bare, pan, run(pan, "sys.exit(p.commit())", NOW), "v2")
put(pan, BIG, body("v3"))
aborted("удалён на другом Mac, проход 2", bare, pan, run(pan, "sys.exit(p.commit())", NOW), "v3")

# большой отложен (другой Mac его не менял), и в тот же проход конфликт в другом файле: слияние отменено, отложенный
# так и не закоммичен, его последняя версия цела (metis-1554)
bare, pan = fresh()
other_side(bare, "a.md", "remote\n")
put(pan, BIG, body("v2"))
put(pan, "a.md", "local\n")
for i in (1, 2):
    r = run(pan, "sys.exit(p.commit())", NOW)
    alerts = os.path.join(pan, "alerts.md")
    said = open(alerts, encoding="utf-8").read() if os.path.exists(alerts) else ""
    check(f"отложен и конфликт в другом, проход {i}: код 76, тревога про a.md, слияние отменено",
          r.returncode == 76 and "конфликт слияния" in said and "(a.md)" in said
          and not os.path.exists(os.path.join(pan, ".git", "MERGE_HEAD")), (r.returncode, r.stderr, said))
    check(f"отложен и конфликт в другом, проход {i}: большой не в коммите, в копии v2, в remote v1 без маркеров",
          head(pan, BIG) == "v1" and open(os.path.join(pan, BIG)).read().startswith("v2\n")
          and head(bare, BIG, "main") == "v1" and "<<<<<<<" not in remote_files(bare), head(pan, BIG))

# git-crypt-merge.sh вышел с кодом 2 (git-crypt не сработал) — отмена и тревога
bare, pan = fresh()
script = os.path.join(os.path.dirname(LIB), "scripts", "git-crypt-merge.sh")
git(pan, "config", "merge.gc.driver", f"GIT_CRYPT=/usr/bin/false sh '{script}' %O %A %B")
put(pan, ".git/info/attributes", "handoff/*.md merge=gc\n")
other_side(bare, BIG, body("r1"))
put(pan, BIG, body("v2"))
aborted("драйвер слияния с кодом 2, проход 1", bare, pan, run(pan, "sys.exit(p.commit())", NOW), "v2")
# metis-1547: прежний порядок (pull, add, commit, pull) ломался на втором проходе с новой правкой — конфликт при
# грязном файле оставлял MERGE_HEAD, а commit закрывал слияние своей версией и молча выбрасывал чужую
put(pan, BIG, body("v3"))
aborted("драйвер слияния с кодом 2, проход 2", bare, pan, run(pan, "sys.exit(p.commit())", NOW), "v3")
OLD_PULL = """
g = p.commit.__globals__
def old(deferred):
    once = lambda: p.git("pull", "--no-rebase", "--no-edit", "-q", check=False)
    got = once()
    if got.returncode == 0 or not deferred:
        return got
    incoming = set(p.git("diff", "--name-only", "--no-renames", "-z", "HEAD...@{u}", check=False).stdout.split(chr(0)))
    if not incoming & set(deferred):
        return got
    g["_commit_local"]([rel for rel in deferred if rel not in incoming])
    return once()
assert "_pull" in g
g["_pull"] = old
sys.exit(p.commit())
"""
bare, pan = fresh()
git(pan, "config", "merge.gc.driver", f"GIT_CRYPT=/usr/bin/false sh '{script}' %O %A %B")
put(pan, ".git/info/attributes", "handoff/*.md merge=gc\n")
other_side(bare, BIG, body("r1"))
for ver in ("v2", "v3"):
    put(pan, BIG, body(ver))
    r = run(pan, OLD_PULL, NOW)
check("мутант: прежний порядок слияния на втором проходе не даёт код 76 — случай «проход 2» его ловит",
      r.returncode != 76, (r.returncode, r.stdout, r.stderr))

# имя с пробелом и кириллицей
ODD = "handoff/большой файл.md"
bare, pan = fresh()
put(pan, ODD, body("o1"))
commit(pan)
put(pan, ODD, body("o2"))
put(pan, "a.md", "a2\n")
commit(pan)
check("пробел и кириллица в имени: отложен", head(pan, ODD) == "o1" and head(bare, "a.md", "main") == "a2", head(pan, ODD))
r = run(pan, "p.check_big_files(False)", NOW)
check("пробел и кириллица в имени: check называет как есть", f"большой файл · {ODD}: " in r.stdout, (r.stdout, r.stderr))

# вплотную к порогам: ровно 100 КБ — каждый проход, на байт больше и ровно 300 КБ — 3 часа, 300 КБ и байт — сутки
EDGES = (("low.md", 100 * KB), ("low1.md", 100 * KB + 1), ("edge.md", 300 * KB), ("over.md", 300 * KB + 1))
bare, pan = fresh()
for rel, size in EDGES:
    put(pan, rel, "e1\n" + "y" * (size - 3))
commit(pan)
for rel, size in EDGES:
    put(pan, rel, "e2\n" + "y" * (size - 3))
commit(pan)
got = [head(pan, rel) for rel, _ in EDGES]
check("ровно 100 КБ — коммитится, остальные отложены", got == ["e2", "e1", "e1", "e1"], got)
commit(pan, NOW + 3 * 3600 + 600)
got = [head(pan, rel) for rel, _ in EDGES]
check("через 3 часа: до 300 КБ включительно коммитятся, 300 КБ и байт ждёт", got == ["e2", "e2", "e2", "e1"], got)


def broken(cond):
    """pantheon commit, у которого вызов git по условию cond (args — его аргументы) падает."""
    return ("import subprocess\nreal = p.git\n"
            "def g(*args, check=True):\n"
            f"    if {cond}:\n"
            "        return subprocess.CompletedProcess(args, 128, '', 'fatal: boom')\n"
            "    return real(*args, check=check)\n"
            "p.git = g\n")


# сбой git diff и log: не откладываем, версия не теряется
for name, cond in (("diff", "'--diff-filter=M' in args"), ("log", "args[0] == 'log'")):
    bare, pan = fresh()
    put(pan, BIG, body("v2"))
    r = run(pan, broken(cond) + "sys.exit(p.commit())", NOW)
    check(f"сбой git {name}: большой файл коммитится и уходит", r.returncode == 0 and head(bare, BIG, "main") == "v2",
          (r.returncode, r.stderr))
bare, pan = fresh()
other_side(bare, BIG, body("v1") + "remote\n")
put(pan, BIG, body("lc"))
r = run(pan, broken("'HEAD...@{u}' in args") + "sys.exit(p.commit())", NOW)
check("сбой списка чужих правок: отложенный коммитится и сливается",
      r.returncode == 0 and head(bare, BIG, "main") == "lc", (r.returncode, r.stderr))
r = run(pan, broken("args[0] == 'ls-files'") + "p.check_big_files(False)", NOW)
check("сбой ls-files: check говорит, что проверка не прошла",
      "проверка больших файлов не прошла: fatal: boom" in r.stdout, (r.stdout, r.stderr))

print("\n%d/%d" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
