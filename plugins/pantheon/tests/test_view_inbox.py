#!/usr/bin/env python3
"""Входящие копии Obsidian (metis-0920): view-sync.sh не переносит .claude и не копирует inbox-view в копию, тревога
при разрастании входящих, разовая уборка scripts/inbox-view-cleanup.py. Только временные папки.

Запуск: python3 -I plugins/pantheon/tests/test_view_inbox.py  (код выхода 0 — все прошли)
"""
import atexit
import os
import shutil
import subprocess
import sys
import tempfile
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _py311 import PY311

_ROOT = tempfile.mkdtemp(prefix="view-inbox-")
tempfile.tempdir = _ROOT
os.environ["TMPDIR"] = _ROOT
atexit.register(shutil.rmtree, _ROOT, True)

PLUGIN = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LIB = os.path.join(PLUGIN, "lib")
RUN_PY = os.path.join(LIB, "run.py")
CLEAN = os.path.join(PLUGIN, "scripts", "inbox-view-cleanup.py")
results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("ok  " if ok else "FAIL") + " " + name + ("" if ok or not detail else f"  [{detail}]"))


def put(path, text="x\n"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def sync(src, dst, inbox):
    return subprocess.run(["/bin/zsh", os.path.join(LIB, "view-sync.sh"), src, dst, inbox], capture_output=True,
                          text=True, timeout=300)


def sync_tests():
    t = tempfile.mkdtemp(prefix="sync-")
    src, dst = os.path.join(t, "src"), os.path.join(t, "dst")
    inbox = os.path.join(src, "inbox-view")
    put(os.path.join(src, "board.md"), "доска\n")
    put(os.path.join(inbox, "20261103-120000-старое.md"), "во входящих\n")
    # копия: следы старого круга + служебная .claude + настоящая лишняя заметка
    put(os.path.join(dst, "inbox-view", "20261103-120000-старое.md"), "во входящих\n")
    put(os.path.join(dst, "inbox-view", "вложенное", "a.md"), "a\n")
    put(os.path.join(dst, ".claude", "scheduled_tasks.json"), "{}\n")
    put(os.path.join(dst, ".claude", "worktrees", "w", "f.txt"), "w\n")
    put(os.path.join(dst, "Новая заметка.md"), "моя заметка\n")
    r = sync(src, dst, inbox)
    check("sync: rc 0", r.returncode == 0, r.stderr)
    check("sync: .claude в копии остаётся (не удаляется rsync)", os.path.isfile(os.path.join(dst, ".claude", "scheduled_tasks.json"))
          and os.path.isfile(os.path.join(dst, ".claude", "worktrees", "w", "f.txt")))
    check("sync: .claude не уходит во входящие",
          not any(".claude" in f for f in os.listdir(inbox)), str(os.listdir(inbox)))
    check("sync: .claude в копии остаётся записываемым (права не сняты)",
          os.access(os.path.join(dst, ".claude", "scheduled_tasks.json"), os.W_OK))
    check("sync: папка .claude/worktrees в копии записываемая (права на папки не сняты)",
          os.access(os.path.join(dst, ".claude", "worktrees"), os.W_OK) and os.access(os.path.join(dst, ".claude"), os.W_OK))
    check("sync: inbox-view из копии убран", not os.path.exists(os.path.join(dst, "inbox-view")))
    check("sync: обычная лишняя заметка по-прежнему уходит во входящие",
          any(f.endswith("-Новая заметка.md") for f in os.listdir(inbox)) and not os.path.exists(os.path.join(dst, "Новая заметка.md")))
    check("sync: оригинал копируется", os.path.isfile(os.path.join(dst, "board.md")))
    n0 = len(os.listdir(inbox))
    sync(src, dst, inbox)
    sync(src, dst, inbox)
    check("sync: повторные проходы входящие не растят и в копию не кладут",
          len(os.listdir(inbox)) == n0 and not os.path.exists(os.path.join(dst, "inbox-view")))
    # входящие в нестандартном месте внутри оригинала
    inbox2 = os.path.join(src, "обмен", "in")
    put(os.path.join(inbox2, "z.md"), "z\n")
    put(os.path.join(src, "обмен", "keep.md"), "k\n")
    sync(src, dst, inbox2)
    check("sync: входящие по другому пути внутри оригинала тоже не копируются",
          not os.path.exists(os.path.join(dst, "обмен", "in")) and os.path.isfile(os.path.join(dst, "обмен", "keep.md")))
    # входящие снаружи оригинала: обычный оригинал с папкой inbox-view всё равно не копируется
    put(os.path.join(src, "inbox-view", "k.md"), "k\n")
    sync(src, dst, os.path.join(t, "вне"))
    check("sync: inbox-view оригинала не копируется и при входящих снаружи", not os.path.exists(os.path.join(dst, "inbox-view")))


def sync_guard_tests():
    t = tempfile.mkdtemp(prefix="guard-")
    src = os.path.join(t, "src")
    put(os.path.join(src, "board.md"), "доска\n")
    put(os.path.join(src, "inbox-view", "k.md"), "настоящее входящее\n")
    put(os.path.join(src, "archive", "inbox-view-20261106-100000", "a.md"), "архив уборки\n")
    put(os.path.join(src, "archive", "board-2026-10.md"), "обычный архив\n")
    dst = os.path.join(t, "dst")
    put(os.path.join(dst, "archive", "inbox-view-20261105-100000", "old.md"), "след старого круга\n")
    put(os.path.join(dst, "Лишнее.md"), "архив уборки\n")  # содержимое как в архиве уборки: он не «оригинал»
    r = sync(src, dst, os.path.join(src, "inbox-view"))
    check("sync: архив уборки archive/inbox-view-* не копируется, обычный архив — копируется",
          r.returncode == 0 and not any(x.startswith("inbox-view-") for x in os.listdir(os.path.join(dst, "archive")))
          and os.path.isfile(os.path.join(dst, "archive", "board-2026-10.md")), str(os.listdir(os.path.join(dst, "archive"))))
    got = sorted(os.listdir(os.path.join(src, "inbox-view")))
    check("sync: архив уборки не копируется во входящие, а лишний файл с его содержимым не считается копией оригинала",
          len(got) == 2 and "k.md" in got and any(g.endswith("-Лишнее.md") for g in got), str(got))
    link = os.path.join(t, "link")
    os.symlink(src, link)
    for name, d in (("та же папка", src), ("та же папка через ссылку", link)):
        r = sync(src, d, os.path.join(src, "inbox-view"))
        check(f"sync: оригинал и копия — {name}: отказ, код 2, входящие целы",
              r.returncode == 2 and "одна папка" in r.stderr
              and open(os.path.join(src, "inbox-view", "k.md"), encoding="utf-8").read() == "настоящее входящее\n", r.stderr)


def view_tests():
    t = tempfile.mkdtemp(prefix="view-")
    home, state, view = (os.path.join(t, x) for x in ("pantheon", "state", "view"))
    os.makedirs(os.path.join(home, "inbox-view"))
    os.makedirs(view)
    env = {"PATH": os.environ["PATH"], "HOME": t, "PANTHEON_HOME": home, "PANTHEON_STATE": state, "PANTHEON_VIEW": view,
           "PANTHEON_HOST": "mac-a", "PANTHEON_DRYRUN": "1", "PANTHEON_NO_NOTIFY": "1", "TZ": "Europe/Moscow"}

    def go():
        r = subprocess.run([PY311, "-I", RUN_PY, "view", "--quiet"], env=env, capture_output=True, text=True, timeout=300)
        return r.returncode, r.stdout + r.stderr

    def fill(n, start=0):
        for i in range(start, start + n):
            put(os.path.join(home, "inbox-view", f"f{i}.md"))
    rc, out = go()
    check("тревога: пустые входящие — тихо", rc == 0 and "view-inbox" not in out and "входящ" not in out.lower(), out)
    fill(5)
    rc, out = go()
    check("тревога: рост на 5 (меньше порога роста) — тихо", "файлов" not in out, out)
    fill(25, 5)
    rc, out = go()
    check("тревога: рост за проход на 25 — тревога", "30 файлов" in out and "было 5" in out, out)
    fill(300, 100)
    rc, out = go()
    check("тревога: больше 200 файлов — тревога", "330 файлов" in out, out)
    # нет роста, ниже предела: тихо
    for f in os.listdir(os.path.join(home, "inbox-view")):
        os.remove(os.path.join(home, "inbox-view", f))
    fill(150)
    go()
    rc, out = go()
    check("тревога: 150 без роста — тихо", "файлов" not in out, out)
    for k in range(3):  # медленный рост по 15 за проход: порог роста не берёт, предел — берёт на 210
        fill(15, 150 + 15 * k)
        rc, out = go()
        check(f"тревога: {165 + 15 * k} файлов медленным ростом — тихо", "файлов" not in out, out)
    fill(15, 195)
    rc, out = go()
    check("тревога: 210 файлов медленным ростом — тревога по пределу", "210 файлов" in out, out)


def cleanup_tests():
    t = tempfile.mkdtemp(prefix="clean-")
    src = os.path.join(t, "pantheon")
    inbox = os.path.join(src, "inbox-view")
    arch = os.path.join(t, "arch")
    put(os.path.join(src, "a", "orig.md"), "оригинал\n")
    put(os.path.join(inbox, "20261103-120000-a__orig.md"), "оригинал\n")                       # совпадает
    put(os.path.join(inbox, "20261103-120001-inbox-view__20261103-120000-a__orig.md"), "оригинал\n")  # вложенное, совпадает
    put(os.path.join(inbox, "20261103-120002-.claude__worktrees__w.txt"), "служебное, другое\n")   # .claude
    put(os.path.join(inbox, "20261103-120003-inbox-view__20261103-120002-.claude__s.json"), "{}\n")  # вложенное .claude
    put(os.path.join(inbox, "20261103-120004-пусто.md"), "")                                      # пустое
    put(os.path.join(inbox, "20261103-120005-Моя заметка.md"), "ценное\n")                        # в архив
    put(os.path.join(inbox, "sub", "20261103-120006-глубоко.md"), "ценное 2\n")                   # в архив
    # inbox внутри src не должен считаться «оригиналом»: файл с уникальным содержимым только во входящих
    r = subprocess.run([sys.executable, "-I", CLEAN, "--src", src, "--archive", arch], capture_output=True, text=True)
    check("уборка: без --apply rc 0, считает 2 служебных, 3 дубля/пустых, 2 в архив",
          r.returncode == 0 and "служебное .claude — 2" in r.stdout and "пусто — 3" in r.stdout and "в архив — 2" in r.stdout, r.stdout)
    check("уборка: без --apply ничего не меняет", len(os.listdir(inbox)) == 7 and not os.path.exists(arch))
    r = subprocess.run([sys.executable, "-I", CLEAN, "--src", src, "--archive", arch, "--apply"], capture_output=True, text=True)
    left = [f for _d, _s, fs in os.walk(inbox) for f in fs]
    check("уборка: --apply убрал всё из входящих", r.returncode == 0 and left == [], f"{r.stdout} {left}")
    saved = sorted(os.listdir(arch)) if os.path.isdir(arch) else []
    check("уборка: ценное — в архиве с содержимым", len(saved) == 2 and any(
        open(os.path.join(arch, f), encoding="utf-8").read() == "ценное\n" for f in saved), str(saved))
    check("уборка: оригинал цел", open(os.path.join(src, "a", "orig.md"), encoding="utf-8").read() == "оригинал\n")
    r = subprocess.run([sys.executable, "-I", CLEAN, "--src", src, "--archive", os.path.join(inbox, "в"), "--apply"],
                       capture_output=True, text=True)
    check("уборка: архив внутри входящих — отказ, код 2", r.returncode == 2 and "архив" in r.stderr, r.stderr)


def cleanup_guard_tests():
    def mk():
        t = tempfile.mkdtemp(prefix="cg-")
        src = os.path.join(t, "real", "pantheon")
        put(os.path.join(src, "a.md"), "оригинал\n")
        put(os.path.join(src, "inbox-view", "20261103-120000-уник.md"), "уникальное\n")
        put(os.path.join(src, "inbox-view", "20261103-120001-копия.md"), "оригинал\n")
        return t, src

    t, src = mk()
    link = os.path.join(t, "link")
    os.symlink(os.path.join(src, "inbox-view"), link)
    arch = os.path.join(t, "arch")
    r = subprocess.run([sys.executable, "-I", CLEAN, "--src", src, "--inbox", link, "--archive", arch, "--apply"],
                       capture_output=True, text=True)
    saved = os.listdir(arch) if os.path.isdir(arch) else []
    check("уборка: входящие через ссылку — уникальный файл в архиве, не удалён",
          r.returncode == 0 and any("уник" in f for f in saved), f"{r.stdout} {saved}")
    t, src = mk()
    arch = os.path.join(t, "arch")
    alt = os.path.join(src, "Inbox-View")
    if os.path.isdir(alt):  # файловая система без учёта регистра (APFS по умолчанию)
        r = subprocess.run([sys.executable, "-I", CLEAN, "--src", src, "--inbox", alt, "--archive", arch, "--apply"],
                           capture_output=True, text=True)
        saved = os.listdir(arch) if os.path.isdir(arch) else []
        check("уборка: входящие в другом регистре — уникальный файл в архиве, не удалён",
              r.returncode == 0 and any("уник" in f for f in saved), f"{r.stdout} {saved}")
    else:
        print("пропущено: файловая система различает регистр")
    t, src = mk()
    arch = os.path.join(t, "arch")
    for name, inbox in (("входящие == оригинал", src), ("входящие выше оригинала", os.path.dirname(src))):
        r = subprocess.run([sys.executable, "-I", CLEAN, "--src", src, "--inbox", inbox, "--archive", arch, "--apply"],
                           capture_output=True, text=True)
        check(f"уборка: {name} — отказ, код 2, ничего не тронуто",
              r.returncode == 2 and os.path.isfile(os.path.join(src, "a.md")) and not os.path.exists(arch)
              and len(os.listdir(os.path.join(src, "inbox-view"))) == 2, r.stderr)
    # архив по умолчанию (archive/inbox-view-*) не считается оригиналом при следующей уборке
    t, src = mk()
    put(os.path.join(src, "archive", "inbox-view-20261105-100000", "x.md"), "уникальное\n")
    r = subprocess.run([sys.executable, "-I", CLEAN, "--src", src, "--apply"], capture_output=True, text=True)
    left = os.listdir(os.path.join(src, "archive"))
    check("уборка: прежний архив уборки не считается оригиналом — уникальный файл сохранён",
          r.returncode == 0 and len([x for x in left if x.startswith("inbox-view-")]) == 2, f"{r.stdout} {left}")


def coalesce_tests():
    """metis-1442: просьба, которую уже покрыл проход, начатый позже неё, второй раз копию не собирает."""
    t = tempfile.mkdtemp(prefix="coalesce-")
    home, state = os.path.join(t, "home"), os.path.join(t, "state")
    put(os.path.join(home, "ai", "pantheon", "board.md"))
    code = """
import contextlib, subprocess, sys, time
sys.path.insert(0, sys.argv[1])
import pantheon as P
A, n = P.view.__globals__, []
A["subprocess"] = type("S", (), {"run": staticmethod(lambda *a, **k: (n.append(1), subprocess.CompletedProcess(a, 0))[1])})
A["view_inbox_check"] = lambda: None
real, other = P.lock, [False]
@contextlib.contextmanager
def lock(*a, **k):
    if other[0]:
        P.write_json(P.path("view-done.json"), {"started": time.time()})
    with real(*a, **k) as got:
        yield got
P.lock = lock
P.view(True); P.view(True); other[0] = True; P.view(True)
print(len(n))
"""
    env = {"PATH": os.environ["PATH"], "HOME": home, "PANTHEON_STATE": state, "PANTHEON_TEST": "1", "TMPDIR": t,
           "PANTHEON_HOME": os.path.join(home, "ai", "pantheon"), "PANTHEON_NO_NOTIFY": "1"}
    os.makedirs(state)
    r = subprocess.run([PY311, "-I", "-c", code, LIB], capture_output=True, text=True, timeout=60, env=env)
    check("view: подряд — два прохода, просьба, ждавшая за чужим проходом, — ни одного", r.stdout.strip() == "2",
          r.stdout + r.stderr[-500:])


def main():
    if os.path.exists("/bin/zsh"):
        sync_tests()
        sync_guard_tests()
        coalesce_tests()
    else:
        print("пропущено: нужен macOS — view-sync.sh запускается как /bin/zsh")
    view_tests() if os.path.exists("/bin/zsh") else None
    cleanup_tests()
    cleanup_guard_tests()
    bad = results.count(False)
    print(f"\n{sum(results)}/{len(results)}")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
