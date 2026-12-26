#!/usr/bin/env python3
"""metis-1113, п. 3: ~/ai/knowledge сохраняет плановый проход (lib/knowledge_save.py), а не только открытый Obsidian.

Запуск: python3 -I plugins/pantheon/tests/test_knowledge_save.py  (код выхода 0 — все прошли)
Настоящий git во временных папках; origin — папка: её адрес добавлен к разрешённым (URLS gitout.py), остальное — как есть.
"""
import atexit
import os
import re
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _py311 import PY311, mkroot  # noqa: E402,F401

ROOT = mkroot("knowledge-save-")
atexit.register(shutil.rmtree, ROOT, True)
HOME = os.path.join(ROOT, "home")
KN = os.path.join(HOME, "ai", "knowledge")
for d in (KN, os.path.join(ROOT, "pantheon"), os.path.join(ROOT, "state")):
    os.makedirs(d)
os.environ.update(HOME=HOME, PANTHEON_HOME=os.path.join(ROOT, "pantheon"), PANTHEON_STATE=os.path.join(ROOT, "state"),
                  PANTHEON_NO_NOTIFY="1", GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t",
                  GIT_COMMITTER_EMAIL="t@t", GIT_CONFIG_NOSYSTEM="1")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lib"))
import pantheon as P  # noqa: E402

results = []
T = 1_798_000_000
BARE = os.path.join(ROOT, "origin.git")
EVIL = os.path.join(ROOT, "evil.git")
G = P.git_hard.__globals__
G["URLS"] = (*G["URLS"], re.compile(re.escape(ROOT) + r"/(?:origin|evil)\.git"))


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"  [{str(detail)[:600]}]"))


def git(d, *args):
    r = subprocess.run(["git", "-C", d, *args], capture_output=True, text=True)
    assert r.returncode == 0, (args, r.stderr)
    return r.stdout.strip()


def put(name, text, d=KN):
    with open(os.path.join(d, name), "w", encoding="utf-8") as fh:
        fh.write(text)


def save(t):
    os.environ["PANTHEON_NOW"] = str(t)
    return P.knowledge_save()


def alerts():
    try:
        return open(os.path.join(ROOT, "pantheon", "alerts.md"), encoding="utf-8").read()
    except OSError:
        return ""


def remote_files():
    return git(BARE, "ls-tree", "-r", "--name-only", "master").split()


check("папки .git нет — молчит", save(T) is None and not alerts())
subprocess.run(["git", "init", "-q", "--bare", "-b", "master", BARE], check=True)
subprocess.run(["git", "init", "-q", "-b", "master", KN], check=True)
put("a.md", "1\n")
git(KN, "add", "-A")
git(KN, "commit", "-qm", "init")
git(KN, "remote", "add", "origin", BARE)
git(KN, "push", "-qu", "origin", "master")

put("b.md", "новое\n")
got = save(T)
check("новый файл закоммичен и ушёл в origin", got is None and "b.md" in remote_files() and not git(KN, "status", "--porcelain"),
      (got, alerts()))
put("c.md", "x\n")
check("раньше 30 мин — не трогает", save(T + 600) is None and "c.md" not in remote_files())
save(T + 1900)
check("через 30 мин — сохраняет", "c.md" in remote_files())

subprocess.run(["git", "clone", "-q", "--bare", BARE, EVIL], check=True)
git(KN, "remote", "set-url", "origin", EVIL)
put("d.md", "личное\n")
got = save(T + 4000)
check("origin сменился — ни коммита, ни push, тревога", str(got).startswith("origin") and "d.md" not in remote_files()
      and "?? d.md" in git(KN, "status", "--porcelain") and "origin сменился" in alerts(), (got, alerts()))
git(KN, "remote", "set-url", "origin", BARE)

lock = os.path.join(KN, ".git", "index.lock")
put(".git/index.lock", "")
os.utime(lock, (T + 7900, T + 7900))
check("свежий index.lock — ждёт молча", save(T + 8000) == "busy" and "index.lock" not in alerts())
check("index.lock старше часа — тревога, файл цел", save(T + 12000) == "lock" and "index.lock" in alerts() and os.path.exists(lock))
os.unlink(lock)

git(KN, "config", "filter.x.clean", "touch /tmp/never")
check("чужая команда в конфиге — отказ", save(T + 14000) == "config" and "d.md" not in remote_files())
git(KN, "config", "--remove-section", "filter.x")
for i, (k, v) in enumerate({"remote.origin.pushurl": EVIL, f"url.{EVIL}.insteadOf": BARE}.items()):
    git(KN, "config", k, v)
    check(f"{k.split('.')[-1]} уводит push — отказ", save(T + 16000 + i * 2000) == "config"
          and "d.md" not in remote_files(), alerts()[-300:])
    git(KN, "config", "--unset", k)

MARK = os.path.join(ROOT, "ran")
sub = os.path.join(KN, "raw", "repo")
subprocess.run(["git", "init", "-q", "-b", "master", sub], check=True)
put("x.md", "x\n", sub)
git(sub, "add", "-A")
git(sub, "commit", "-qm", "x")
git(sub, "config", "core.fsmonitor", f"touch {MARK}; false")
put(".gitignore", "ign/\n")
ign = os.path.join(KN, "ign", "r")
subprocess.run(["git", "init", "-q", ign], check=True)
victim = os.path.join(ROOT, "victim")
put(victim, "целый\n")
for i, rel in enumerate(("COMMIT_EDITMSG", "logs/HEAD", "info/exclude")):
    link = os.path.join(KN, ".git", rel)
    os.path.lexists(link) and os.rename(link, link + ".old")
    os.makedirs(os.path.dirname(link), exist_ok=True)
    os.symlink(victim, link)
    got = save(T + 19990 + i)
    check(f"ссылка .git/{rel} — отказ, чужой файл цел", got == "link" and "d.md" not in remote_files()
          and open(victim, encoding="utf-8").read() == "целый\n", got)
    os.unlink(link)
    os.path.lexists(link + ".old") and os.rename(link + ".old", link)
    os.unlink(os.path.join(ROOT, "state", "knowledge-save.json"))

logs = os.path.join(KN, ".git", "logs")
os.chmod(logs, 0o300)
got = save(T + 19995)
os.chmod(logs, 0o755)
check("папку в .git не прочитать — отказ", got == "error" and "d.md" not in remote_files(), got)
os.unlink(os.path.join(ROOT, "state", "knowledge-save.json"))

M = P.knowledge_save.__globals__
M["MAX_BYTES"] = 100
put("big.bin", "z" * 500)
got = save(T + 20000)
check("большой файл — мимо git с тревогой, остальное сохранено", got is None and "d.md" in remote_files()
      and "big.bin" not in remote_files() and "big.bin" in alerts(), (got, remote_files()))
check("вложенный репозиторий не взят, его конфиг не исполнен, тревога есть", not os.path.exists(MARK)
      and not any(x.startswith("raw") for x in remote_files()) and "raw/repo" in alerts(), remote_files())

check("репозиторий под .gitignore: сохранению не мешает, тревоги нет", ".gitignore" in remote_files()
      and "ign/r" not in alerts(), alerts()[-300:])

real = P.git_hard
P.git_hard = lambda repo, args, check=True, timeout=None: (_ for _ in ()).throw(
    subprocess.TimeoutExpired(args, timeout)) if timeout else real(repo, args, check=check)
put("slow.md", "x\n")
got = save(T + 21900)
check("сеть зависла: срок, коммит есть, тревоги нет", got == "offline" and "slow.md" in git(KN, "ls-files"), got)
P.git_hard = real

head = git(sub, "rev-parse", "HEAD")
git(KN, "update-index", "--add", "--cacheinfo", f"160000,{head},raw/repo")
check("подмодуль в индексе — отказ, конфиг не исполнен", save(T + 23800) == "submodule" and not os.path.exists(MARK))
git(KN, "update-index", "--force-remove", "raw/repo")

other = os.path.join(ROOT, "other")
subprocess.run(["git", "clone", "-q", BARE, other], check=True)
put("a.md", "там\n", other)
git(other, "commit", "-qam", "там")
git(other, "push", "-q")
put("a.md", "здесь\n")
got = save(T + 25700)
check("конфликт — слияние отменено, свой коммит цел, тревога", str(got).startswith("conflict") and "конфликт" in alerts()
      and open(os.path.join(KN, "a.md"), encoding="utf-8").read() == "здесь\n"
      and not os.path.exists(os.path.join(KN, ".git", "MERGE_HEAD")), (got, alerts()))
git(KN, "pull", "-q", "--no-rebase", "--no-edit", "-X", "ours")

os.rename(BARE, BARE + ".away")
put("e.md", "x\n")
n = alerts().count("больше суток")
check("нет связи — коммит есть, тревоги нет", save(T + 27600) == "offline" and "e.md" in git(KN, "ls-files")
      and alerts().count("больше суток") == n)
check("нет связи дольше суток — тревога", save(T + 27600 + 2 * 86400) == "push" and "больше суток" in alerts(), alerts()[-400:])

print(f"\n{sum(results)}/{len(results)}")
sys.exit(0 if all(results) else 1)
