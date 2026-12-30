#!/usr/bin/env python3
"""Уборка копий .claude/worktrees (metis-0835, metis-0616): дежурный (`pantheon watch`, lib/watch.py wt_one) и команда
`pantheon wt done|plan`.

Запуск: python3.14 -I plugins/pantheon/tests/test_wt_cleanup.py  (код выхода 0 — все прошли)
Обвязка (Env, поддельный claude, временные папки) — из test_watch.py: репозитории git только во временных папках,
настоящие .claude/worktrees не трогаются. Один тест — один пункт «Готово, когда» карточки metis-0835, плюс (а) команда
`pantheon wt done` и (б) пустая копия без суток.
"""
import contextlib
import json
import os
import shlex
import stat
import subprocess
import sys
import tarfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_watch as W  # noqa: E402  — Env, T0, check; своя корневая временная папка и её уборка — там же

T0, check = W.T0, W.check
DAY = 86400


def repo(origin=None):
    """Направление g-dir с репозиторием git (ветка main, один коммит) → (Env, папка, g)."""
    e, folder, g = W._wt_repo("g-dir")
    open(os.path.join(folder, "base.txt"), "w").write("base\n")
    g("add", "base.txt")
    g("commit", "-q", "-m", "base")
    if origin:
        g("remote", "add", "origin", origin)
    return e, folder, g


def copy(folder, g, name, *, detached=False):
    wt = os.path.join(folder, ".claude", "worktrees", name)
    if detached:
        g("worktree", "add", "-q", "--detach", wt)
    else:
        g("worktree", "add", "-q", "-b", name, wt)
    return os.path.realpath(wt)


def commit(g, wt, fname, text):
    open(os.path.join(wt, fname), "w").write(text)
    g("add", fname, cwd=wt)
    g("commit", "-q", "-m", fname, cwd=wt)


def age(wt, seconds):
    """Состарить копию целиком: уборка смотрит не только mtime папки, но и свежие правки внутри (metis-0835, D1)."""
    age_all(wt, seconds)


def age_all(wt, seconds, keep=()):
    """Состарить всё в копии (файлы и папки, без перехода по ссылкам), кроме имён keep, затем саму копию."""
    when = T0 - seconds
    for d, dirs, files in os.walk(wt, topdown=False):
        for n in files + dirs:
            if n not in keep:
                os.utime(os.path.join(d, n), (when, when), follow_symlinks=False)
    os.utime(wt, (when, when))


def branch_sha(g, name):
    r = g("rev-parse", "--verify", "-q", f"refs/heads/{name}")
    return r.stdout.strip() if r.returncode == 0 else None


def journal(e):
    d = e.st("wt-archive")
    out = ""
    for n in sorted(os.listdir(d)) if os.path.isdir(d) else []:
        if n.startswith("removed-"):
            out += open(os.path.join(d, n), encoding="utf-8").read()
    return out


def test_journal_home_prefix():
    """metis-1624: путь, где HOME — только начало имени (<HOME>2/…), не сокращается до «~2/…»."""
    e, folder, g = repo()
    home = os.path.join(folder, "h")
    code = ("import sys; sys.path.insert(0, sys.argv[1]); import pantheon as P; h = P.HOME; "
            "p = P.watch_mod().wt_journal(0, h + '2/repo', '/x/w', 'b', 'abc', 'k', [h + '/a', h + '2/a']); "
            "print(open(p, encoding='utf-8').read(), end='')")
    env = {**os.environ, "HOME": home, "PANTHEON_HOME": os.path.join(folder, "p"),
           "PANTHEON_STATE": os.path.join(folder, "st")}
    r = subprocess.run([sys.executable, "-c", code, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lib")], env=env, capture_output=True,
                       text=True)
    cells = r.stdout.rstrip("\n").split("\t")
    check(cells[1:2] == [home + "2/repo"] and cells[-1] == f"~/a {home}2/a", f"тильда в журнале: {r.stdout!r} {r.stderr}")


def test_wt_done_path_home_link():
    """metis-1624: HOME — ссылка, копия названа настоящим путём — «wt done» всё равно пишет её от «~»."""
    e, folder, g = repo()
    wt = copy(folder, g, "w-short")
    age(wt, 3600)
    link = os.path.join(e.tmp, "home-link")
    os.symlink(os.path.realpath(e.home), link)
    r = e.run("wt", "done", wt, "--dry-run", t=T0, extra={"HOME": link})
    check(r.stdout.startswith("~/projects/g-dir/.claude/worktrees/w-short: "), f"путь копии не от «~»: {r.stdout!r} {r.stderr!r}")


def test_agent_branch_removed():
    """metis-1196: ветка worktree-agent-* слитой cherry-pick копии уходит с ней, ветка с другим именем остаётся."""
    e, folder, g = repo()
    for name in ("worktree-agent-a1", "feat-picked"):
        wt = copy(folder, g, name)
        commit(g, wt, name + ".txt", "x\n")
        g("commit", "-q", "--allow-empty", "-m", "своё в main")
        check(g("cherry-pick", name).returncode == 0, f"cherry-pick {name}")
        age(wt, 2 * DAY)
        check(g("merge-base", "--is-ancestor", name, "main").returncode != 0, f"{name}: HEAD — предок main")
    wt = copy(folder, g, "worktree-agent-m1")  # своя правка есть только в merge-коммите: git cherry её не покажет
    commit(g, wt, "m1.txt", "x\n")
    g("commit", "-q", "--allow-empty", "-m", "ещё своё в main")
    check(g("cherry-pick", "worktree-agent-m1").returncode == 0, "cherry-pick m1")
    g("-C", wt, "merge", "-q", "--no-ff", "--no-commit", "main")
    commit(g, wt, "only-merge.txt", "x\n")
    age(wt, 2 * DAY)
    r = e.run("watch", t=T0)
    check(branch_sha(g, "worktree-agent-m1") is not None, "ветка агента: удалена правка из merge-коммита")
    check(r.returncode == 0, f"ветка агента: watch упал: {r.stderr[-300:]}")
    check(branch_sha(g, "worktree-agent-a1") is None, "ветка агента: слитая не удалена")
    check(branch_sha(g, "feat-picked") is not None, "ветка агента: удалена чужая по имени ветка")


def test_squash_merged_pr_cache():
    """Копия после squash-слияния: HEAD не предок main (в main — один общий коммит вместо двух), PR её ветки слит по
    кэшу gh → убрана через сутки, ветка осталась. Та же копия без строки в кэше — неслитая, ждёт WORKTREE_DAYS."""
    e, folder, g = repo(origin="https://github.com/o/r.git")
    sq = copy(folder, g, "feat-sq")
    other = copy(folder, g, "feat-other")
    for wt in (sq, other):
        commit(g, wt, "a.txt", "a\n")
        commit(g, wt, "b.txt", "b\n")
    open(os.path.join(folder, "a.txt"), "w").write("a\n")
    open(os.path.join(folder, "b.txt"), "w").write("b\n")
    g("add", "a.txt", "b.txt")
    g("commit", "-q", "-m", "squash: a и b")
    check(g("merge-base", "--is-ancestor", "feat-sq", "main").returncode != 0, "squash: HEAD копии — предок main")
    check(any(ln.startswith("+") for ln in g("cherry", "main", "feat-sq").stdout.splitlines()),
          "squash: git cherry сам признал слитой — тест не про кэш PR")
    json.dump({"fetched": T0, "merged": {"O/R": [{"number": 7, "headRefName": "feat-sq"}]}},
              open(e.st("autoclose-prs.json"), "w"))
    for wt in (sq, other):
        age(wt, 2 * DAY)
    r = e.run("watch", t=T0)
    check(r.returncode == 0, f"squash: watch упал: {r.stderr[-300:]}")
    check(not os.path.exists(sq), "squash: копия со слитым PR (кэш) не убрана через сутки")
    check(branch_sha(g, "feat-sq") is not None, "squash: ветка слитой копии удалена")
    check(os.path.exists(other), "squash: копия без слитого PR (2 дн.) убрана раньше WORKTREE_DAYS")
    check("feat-sq" in journal(e) and "PR слит" in journal(e), f"squash: нет строки в журнале: {journal(e)!r}")
    check("уборка копий: убрано 1" in e.alerts(), f"squash: нет сводки: {e.alerts()[-300:]}")


def sub_meta(e, agent, wt, mtime, finished=False):
    d = os.path.join(e.home, ".claude", "projects", "-proj", "11111111-2222-4333-8444-555555555555", "subagents")
    os.makedirs(d, exist_ok=True)
    meta = {"agentType": "dev", "worktreePath": wt}
    if finished:
        meta["finished"] = True
    p = os.path.join(d, agent + ".meta.json")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    json.dump(meta, open(p, "w"))
    open(p[:-len(".meta.json")] + ".jsonl", "w").write("{}\n")
    for f in (p, p[:-len(".meta.json")] + ".jsonl"):
        os.utime(f, (mtime, mtime))


def test_agent_lock():
    """Lock «claude agent agent-<id> (pid P)» без живой сессии в cwd и старше порога — снимается, копия убрана; lock с
    другой причиной — копия цела и тревога; lock субагента, который ещё пишет журнал, — копия цела."""
    e, folder, g = repo()
    dead = copy(folder, g, "agent-a0aa11bb22cc33dd")
    hold = copy(folder, g, "w-hold")
    live = copy(folder, g, "agent-a0bb22cc33dd44ee")
    young = copy(folder, g, "agent-a0cc33dd44ee55ff")
    g("worktree", "lock", "--reason", "claude agent agent-a0aa11bb22cc33dd (pid 99999 start Thu Nov  5 17:57:45 2026)", dead)
    g("worktree", "lock", "--reason", "держу руками", hold)
    g("worktree", "lock", "--reason", "claude agent agent-a0bb22cc33dd44ee (pid 99999 start x)", live)
    g("worktree", "lock", "--reason", "claude agent agent-a0cc33dd44ee55ff (pid 99999 start x)", young)
    sub_meta(e, "agent-a0aa11bb22cc33dd", dead, T0 - 5 * 3600, finished=True)
    sub_meta(e, "agent-a0bb22cc33dd44ee", live, T0 - 60)
    for wt in (dead, live):
        age(wt, 4 * 3600)
    age(hold, 10 * DAY)
    age(young, 60)
    e.run("watch", t=T0)
    check(not os.path.exists(dead), "lock субагента: копия без живого субагента старше порога не убрана")
    check(os.path.exists(hold), "lock: копия с lock «держу руками» убрана")
    check("w-hold" in e.alerts() and "lock не субагента" in e.alerts(), f"lock: нет тревоги о чужом lock: {e.alerts()[-300:]}")
    check(os.path.exists(live), "lock субагента: копия живого субагента (журнал свежий) убрана")
    check(os.path.exists(young), "lock субагента: копия моложе порога убрана")
    check("agent-a0bb22cc33dd44ee" not in e.alerts(), "живой субагент попал в тревоги")
    # meta субагента лежит глубже (subagents/<x>/) — тоже найден: живой субагент держит копию
    nested = copy(folder, g, "agent-a0ee55ff66007711")
    g("worktree", "lock", "--reason", "claude agent agent-a0ee55ff66007711 (pid 99999 x)", nested)
    sub_meta(e, "x/agent-a0ee55ff66007711", nested, T0 - 60)
    # lock называет субагента, а meta нет: копия держится, пока в ней есть правка моложе LIVE_SUBAGENT_MAX (3 ч)
    fresh = copy(folder, g, "agent-a0ff66007711aa22")
    quiet = copy(folder, g, "agent-a0aa77118822bb33")
    for wt in (fresh, quiet):
        g("worktree", "lock", "--reason", f"claude agent {os.path.basename(wt)} (pid 99999 x)", wt)
        open(os.path.join(wt, "notes.txt"), "w").write("x\n")
        os.utime(os.path.join(wt, "notes.txt"), (T0 - 4 * DAY, T0 - 4 * DAY))
    open(os.path.join(fresh, "draft.txt"), "w").write("свежее\n")
    os.utime(os.path.join(fresh, "draft.txt"), (T0 - 600, T0 - 600))
    os.remove(os.path.join(quiet, "notes.txt"))
    for wt in (nested, fresh, quiet):
        age_all(wt, 4 * DAY, keep=("draft.txt",))
    e.run("watch", t=T0)
    check(os.path.exists(nested), "lock субагента: meta во вложенной папке не найден — живая копия убрана")
    check(os.path.exists(fresh), "lock субагента без meta: копия со свежей правкой убрана")
    check(not os.path.exists(quiet), "lock субагента без meta: затихшая копия (всё старше 3 ч) не убрана")


def test_agent_lock_background_0904():
    """metis-0904: правило «живой» общее с хуком ctx — субагент с finished, чья фоновая команда ещё без итога, держит
    свою копию; итог пришёл (task-notification) — копия убрана."""
    e, folder, g = repo()
    bg = copy(folder, g, "agent-a0dd44ee55ff6600")
    end = copy(folder, g, "agent-a0dd44ee55ff6611")
    run = {"type": "user", "message": {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "t", "content": "Command running in background with ID: bw1. Output x"}]}}
    note = {"type": "user", "message": {"role": "user", "content": "<task-notification>\n<task-id>bw1</task-id>\n"}}
    for wt, recs in ((bg, (run,)), (end, (run, note))):
        name = os.path.basename(wt)
        g("worktree", "lock", "--reason", f"claude agent {name} (pid 99999 start x)", wt)
        sub_meta(e, name, wt, T0 - 60, finished=True)
        jl = os.path.join(e.home, ".claude", "projects", "-proj", "11111111-2222-4333-8444-555555555555", "subagents",
                          name + ".jsonl")
        with open(jl, "w") as fh:
            for r in recs:
                fh.write(json.dumps(r) + "\n")
        os.utime(jl, (T0 - 60, T0 - 60))
        age(wt, 4 * 3600)
    e.run("watch", t=T0)
    check(os.path.exists(bg), "0904: копия субагента с finished и фоновой командой без итога убрана")
    check(not os.path.exists(end), "0904: копия субагента, чья фоновая команда закончилась, не убрана")


def test_detached_unmerged():
    """Неслитая detached копия старше WORKTREE_DAYS: сначала ветка archive/wt-<имя> на её HEAD, потом копия убрана."""
    e, folder, g = repo()
    wt = copy(folder, g, "w-det", detached=True)
    commit(g, wt, "work.txt", "работа\n")
    head = g("rev-parse", "HEAD", cwd=wt).stdout.strip()
    br = copy(folder, g, "w-unmerged")
    commit(g, br, "work.txt", "работа 2\n")
    for w in (wt, br):
        age(w, 4 * DAY)
    e.run("watch", t=T0)
    check(branch_sha(g, "archive/wt-w-det") == head, f"detached: нет ветки archive/wt-w-det на {head[:8]}")
    check(not os.path.exists(wt), "detached: неслитая копия старше срока не убрана")
    check(not os.path.exists(br) and branch_sha(g, "w-unmerged") is not None,
          "неслитая с веткой: копия не убрана или ветка удалена")
    # detached, чей HEAD уже на ветке origin, — слитая: через сутки и без archive/wt-<имя> (коммиты на origin)
    pushed = copy(folder, g, "w-pushed", detached=True)
    commit(g, pushed, "pushed.txt", "на origin\n")
    g("update-ref", "refs/remotes/origin/feat-p", g("rev-parse", "HEAD", cwd=pushed).stdout.strip())
    age(pushed, 2 * DAY)
    e.run("watch", t=T0)
    check(not os.path.exists(pushed), "detached на origin: копия не убрана через сутки")
    check(branch_sha(g, "archive/wt-w-pushed") is None, "detached на origin: лишняя ветка archive/wt-w-pushed")


def test_dirty_patch_and_empty_patch():
    """Грязная старше WORKTREE_DAYS: правка в wt-archive/patches/<имя>.patch, копия убрана. Грязная, у которой
    сохранить нечего (неотслеживаемое — только node_modules, патч пуст) — копия цела и тревога."""
    e, folder, g = repo()
    dirty = copy(folder, g, "w-dirty")
    open(os.path.join(dirty, "base.txt"), "w").write("base\nправка не закоммичена\n")
    empty = copy(folder, g, "w-nothing")
    os.makedirs(os.path.join(empty, "node_modules", "x"))
    open(os.path.join(empty, "node_modules", "x", "index.js"), "w").write("1\n")
    check(g("status", "--porcelain", cwd=empty).stdout.strip() != "", "пустой патч: копия чистая для git")
    links = copy(folder, g, "w-links")  # неотслеживаемое — только ссылка внутрь копии: архив был бы пуст
    os.symlink("base.txt", os.path.join(links, "alias.txt"))
    for w in (dirty, empty, links):
        age(w, 4 * DAY)
    e.run("watch", t=T0)
    check(os.path.islink(os.path.join(links, "alias.txt")), "только ссылки: копия убрана, а сохранено ничего")
    check("w-links" in e.alerts(), f"только ссылки: нет тревоги: {e.alerts()[-300:]}")
    check(not os.path.exists(e.st("wt-archive", "untracked", "w-links.tar.gz")), "только ссылки: пустой архив остался")
    patch = e.st("wt-archive", "patches", "w-dirty.patch")
    check(os.path.isfile(patch) and "правка не закоммичена" in open(patch, encoding="utf-8").read(),
          "грязная: нет патча с правкой в wt-archive/patches")
    check(not os.path.exists(dirty), "грязная: копия не убрана после патча")
    check(os.path.exists(os.path.join(empty, "node_modules", "x", "index.js")), "пустой патч: копия убрана")
    check("w-nothing" in e.alerts() and "сохранить нечего" in e.alerts(), f"пустой патч: нет тревоги: {e.alerts()[-300:]}")
    check(not os.path.exists(e.st("wt-archive", "patches", "w-nothing.patch")), "пустой патч: файл патча записан")


def test_untracked_tar_and_failure():
    """Неотслеживаемый файл грязной копии — в wt-archive/untracked/<имя>.tar.gz до удаления (node_modules — нет);
    архив не собрался (на месте папки untracked — файл) — копия цела, недописанный патч снят, тревога."""
    e, folder, g = repo()
    wt = copy(folder, g, "w-untr")
    os.makedirs(os.path.join(wt, "notes"))
    open(os.path.join(wt, "notes", "draft.txt"), "w").write("черновик\n")
    os.makedirs(os.path.join(wt, "node_modules"))
    open(os.path.join(wt, "node_modules", "big.js"), "w").write("x\n")
    # ссылки внутрь копии (наружу — копию держит outward_links) и канал: в архив идут только обычные файлы
    os.symlink("base.txt", os.path.join(wt, "link.txt"))
    os.symlink("../base.txt", os.path.join(wt, "notes", "inner-link.txt"))
    os.mkfifo(os.path.join(wt, "notes", "pipe"))
    age(wt, 4 * DAY)
    e.run("watch", t=T0)
    tar = e.st("wt-archive", "untracked", "w-untr.tar.gz")
    names = tarfile.open(tar).getnames() if os.path.isfile(tar) else []
    check("notes/draft.txt" in names, f"неотслеживаемое: нет notes/draft.txt в архиве: {names}")
    check(not any("node_modules" in n for n in names), f"неотслеживаемое: node_modules в архиве: {names}")
    check(not any(n.endswith(("link.txt", "pipe")) for n in names), f"неотслеживаемое: ссылка или канал в архиве: {names}")
    blob = b"".join(tarfile.open(tar).extractfile(m).read() for m in tarfile.open(tar).getmembers() if m.isfile()) \
        if os.path.isfile(tar) else b""
    members = tarfile.open(tar).getmembers() if os.path.isfile(tar) else []
    check(members and all(m.isfile() for m in members), f"неотслеживаемое: не только обычные файлы: {[(m.name, m.type) for m in members]}")
    check(blob == "черновик\n".encode(), f"неотслеживаемое: содержимое архива {blob!r}")
    check(not os.path.exists(wt), "неотслеживаемое: копия не убрана после архива")
    # сбой архива
    e2, folder2, g2 = repo()
    wt2 = copy(folder2, g2, "w-fail")
    open(os.path.join(wt2, "draft.txt"), "w").write("черновик\n")
    open(os.path.join(wt2, "base.txt"), "w").write("правка\n")
    os.makedirs(e2.st("wt-archive"), exist_ok=True)
    open(e2.st("wt-archive", "untracked"), "w").write("не папка")
    age(wt2, 4 * DAY)
    e2.run("watch", t=T0)
    check(os.path.isfile(os.path.join(wt2, "draft.txt")), "сбой архива: копия убрана")
    check("w-fail" in e2.alerts() and "архив не собрался" in e2.alerts(), f"сбой архива: нет тревоги: {e2.alerts()[-300:]}")
    check(not os.path.exists(e2.st("wt-archive", "patches", "w-fail.patch")), "сбой архива: недописанный патч остался")


def test_tar_regular_only():
    """_tar_regular (lib/watch.py) кладёт в архив только обычный файл, прочитанный без перехода по ссылке: ссылка и
    канал (git их в список неотслеживаемого не всегда даёт, но файл могут подменить между списком и чтением) — пропуск,
    размер — по прочитанному, больше остатка предела — _TooBig."""
    import io
    import tempfile
    sys.path.insert(0, os.path.join(W.ROOT, "lib"))
    import watch  # noqa: E402 — модуль без ядра: _tar_regular не трогает P
    d = tempfile.mkdtemp()
    reg, fifo, link = (os.path.join(d, n) for n in ("reg.txt", "pipe", "link.txt"))
    open(reg, "w").write("12345")
    os.mkfifo(fifo)
    os.symlink(reg, link)
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tf:
        got = [watch._tar_regular(tf, p, os.path.basename(p), 100) for p in (reg, fifo, link)]
        names = [m.name for m in tf.getmembers()]
    check(got == [5, 0, 0] and names == ["reg.txt"], f"_tar_regular: прочитано {got}, в архиве {names}")
    with tarfile.open(fileobj=io.BytesIO(), mode="w") as tf:
        try:
            watch._tar_regular(tf, reg, "reg.txt", 4)
            check(False, "_tar_regular: файл больше остатка предела принят")
        except watch._TooBig:
            pass


def test_live_session_never_touched():
    """Живая сессия в копии (cwd сессии с процессом или процесс с текущей папкой в ней) — копия цела в любом случае:
    пустая, грязная старше срока, с lock субагента, по заявке `pantheon wt done`."""
    e, folder, g = repo()
    names = ("w-empty", "w-dirty", "agent-a0dd44ee55ff6600", "w-req", "w-proc")
    wts = {n: copy(folder, g, n) for n in names}
    open(os.path.join(wts["w-dirty"], "base.txt"), "w").write("правка\n")
    g("worktree", "lock", "--reason", "claude agent agent-a0dd44ee55ff6600 (pid 99999 x)", wts["agent-a0dd44ee55ff6600"])
    e.agents([{"id": f"live{i:04d}", "sessionId": f"live{i:04d}-x", "name": f"s{i}", "state": "working",
               "pid": os.getpid(), "kind": "background", "cwd": os.path.join(wts[n], "sub") if i == 1 else wts[n],
               "startedAt": (T0 - 100) * 1000} for i, n in enumerate(names[:4])])
    os.makedirs(e.st("wt-req"), exist_ok=True)
    json.dump({"path": wts["w-req"], "time": T0}, open(e.st("wt-req", "0123456789abcdef.json"), "w"))
    proc = subprocess.Popen(["sleep", "60"], cwd=wts["w-proc"])
    try:
        for w in wts.values():
            age(w, 10 * DAY)
        e.run("watch", t=T0)
        r = e.run("wt", "done", wts["w-empty"], t=T0)
    finally:
        proc.kill()
        proc.wait()
    for n, w in wts.items():
        check(os.path.isdir(w), f"живая сессия: копия {n} тронута")
    check(r.returncode == 0 and "занята" in r.stdout, f"wt done живой копии: {r.returncode} {r.stdout!r} {r.stderr!r}")
    check(os.path.exists(e.st("wt-req", "0123456789abcdef.json")), "живая сессия: заявка на занятую копию снята")
    check(not os.path.exists(e.st("wt-archive", "patches", "w-dirty.patch")), "живая сессия: патч записан")


def test_empty_copy_without_day():
    """(б) Пустая чистая копия (HEAD = main, своих коммитов нет) без сессии убирается через LIVE_SUBAGENT_MAX (3 ч без
    правок), а не через сутки; моложе — остаётся; копия, где Claude Code знает сессию без процесса (её поднимут), ждёт
    сутки."""
    e, folder, g = repo()
    old = copy(folder, g, "w-empty-old")
    young = copy(folder, g, "w-empty-young")
    known = copy(folder, g, "w-empty-known")
    e.agents([{"id": "stop0001", "sessionId": "stop0001-x", "name": "x", "state": "stopped", "kind": "background",
               "cwd": known, "startedAt": (T0 - 9000) * 1000}])
    age(old, 4 * 3600)
    age(known, 4 * 3600)
    age(young, 10 * 60)
    e.run("watch", t=T0)
    check(not os.path.exists(old), "пустая копия 4 ч без правок не убрана (ждёт сутки?)")
    check(branch_sha(g, "w-empty-old") is None, "пустая копия: слитая ветка не снята branch -d")
    check(os.path.exists(young), "пустая копия моложе LIVE_SUBAGENT_MAX убрана")
    check(os.path.exists(known), "пустая копия с остановленной сессией Claude Code убрана раньше суток")


def test_wt_done_command():
    """(а) `pantheon wt done <путь>`: свежая чистая копия — сразу (без сроков), строка в журнале; грязная свежая —
    сначала патч; не копия .claude/worktrees — код 2; plan — ничего не меняет. В окне роли (PANTHEON_TMP) — заявка в
    кэш окна, копия цела; проход исполняет заявку своего окна, а заявку чужого окна снимает, не трогая копию."""
    e, folder, g = repo()
    plain = copy(folder, g, "w-plain")
    commit(g, plain, "x.txt", "своя работа\n")
    dirty = copy(folder, g, "w-dirty")
    open(os.path.join(dirty, "base.txt"), "w").write("правка\n")
    other = os.path.join(e.tmp, "outside-copy")
    g("worktree", "add", "-q", "-b", "o-1", other)
    for w in (plain, dirty):
        age(w, 3600)
    r = e.run("wt", "plan", folder, t=T0)
    check(r.returncode == 0 and "w-plain" in r.stdout and os.path.isdir(plain), f"plan: {r.stdout!r} {r.stderr!r}")
    r = e.run("wt", "done", plain, "--dry-run", t=T0)
    check(r.returncode == 0 and "убрал бы" in r.stdout and os.path.isdir(plain), f"done --dry-run: {r.stdout!r}")
    r = e.run("wt", "done", plain, t=T0)
    check(r.returncode == 0 and not os.path.exists(plain), f"wt done: свежая копия не убрана: {r.stdout!r} {r.stderr!r}")
    check(branch_sha(g, "w-plain") is not None, "wt done: ветка неслитой копии удалена")
    check("w-plain" in journal(e), "wt done: нет строки в журнале")
    r = e.run("wt", "done", dirty, t=T0)
    check(r.returncode == 0 and not os.path.exists(dirty) and os.path.isfile(e.st("wt-archive", "patches", "w-dirty.patch")),
          f"wt done: грязная копия без патча или не убрана: {r.stdout!r} {r.stderr!r}")
    r = e.run("wt", "done", other, t=T0)
    check(r.returncode == 2 and os.path.isdir(other), f"wt done вне .claude/worktrees: код {r.returncode}")
    r = e.run("wt", "done", t=T0)
    check(r.returncode == 2, f"wt done без пути: код {r.returncode}")
    # окно роли: заявка в кэш окна
    win = copy(folder, g, "w-win")
    foreign = copy(folder, g, "w-foreign")
    for w in (win, foreign):
        age(w, 3600)
    cache = os.path.join(e.home, "Library", "Caches", "pantheon-sandbox")
    for n, w in (("g-dir", win), ("zz-other", foreign)):
        os.makedirs(os.path.join(cache, n, "tmp"), exist_ok=True)
        r = e.run("wt", "done", w, t=T0, extra={"PANTHEON_TMP": os.path.join(cache, n, "tmp")})
        check(r.returncode == 0 and "заявка принята" in r.stdout and os.path.isdir(w),
              f"окно {n}: заявка не принята или копия тронута: {r.stdout!r} {r.stderr!r}")
        check(len(os.listdir(os.path.join(cache, n, "wt-req"))) == 1, f"окно {n}: нет файла заявки")
    e.run("watch", t=T0)
    check(not os.path.exists(win), "заявка окна направления не исполнена проходом")
    check(os.path.isdir(foreign), "заявка чужого окна исполнена")
    check(os.listdir(os.path.join(cache, "zz-other", "wt-req")) == [], "заявка чужого окна не снята")
    check(os.listdir(os.path.join(cache, "g-dir", "wt-req")) == [], "исполненная заявка не снята")
    said = [ln for ln in e.alerts().splitlines() if "окна «zz-other» снята" in ln]
    check(len(said) == 1 and f"pantheon wt done {foreign}" in said[0], f"0912: заявка чужого окна снята молча: {said}")
    check("окна «g-dir»" not in e.alerts(), "0912: тревога о снятой заявке у своего окна")
    # папка заявок окна подменена ссылкой на чужую папку: её файлы проход не читает и не удаляет
    other_dir = os.path.join(e.tmp, "not-requests")
    os.makedirs(other_dir)
    junk = os.path.join(other_dir, "0123456789abcdef.json")
    open(junk, "w").write("{}")
    os.makedirs(os.path.join(cache, "g-link"))
    os.symlink(other_dir, os.path.join(cache, "g-link", "wt-req"))
    e.run("watch", t=T0)
    check(os.path.isfile(junk), "заявки: файл в папке за ссылкой wt-req удалён")


def fresh(wt, fname, seconds, text="правка\n"):
    """Файл копии с правкой seconds назад (по часам T0); папка, где он лежит, — тоже (новый файл меняет её mtime)."""
    p = os.path.join(wt, fname)
    open(p, "w").write(text)
    for q in (p, os.path.dirname(p)):
        os.utime(q, (T0 - seconds, T0 - seconds))


def test_fresh_change_keeps_copy():
    """D1 (metis-0835): живую работу, которую не видно по cwd, lsof и meta (сессия сделала cd в копию, субагент без
    worktreePath в meta), выдают свежие правки. Дежурный: копия, которой по сроку пора (4 дн.), но в ней правка
    моложе LIVE_SUBAGENT_MAX (3 ч), — цела, без патча и тревоги; та же правка старше 3 ч — копия убрана. `wt done`:
    правка 2 мин назад — копия цела, заявка оставлена; правка старше WT_DONE_QUIET (10 мин) — убрана сразу."""
    e, folder, g = repo()
    busy = copy(folder, g, "w-busy")
    calm = copy(folder, g, "w-calm")
    for w in (busy, calm):
        age(w, 4 * DAY)
    fresh(busy, "base.txt", 3600)          # грязная, правка час назад
    fresh(calm, "base.txt", 4 * 3600)      # грязная, правка 4 ч назад
    os.utime(busy, (T0 - 4 * DAY, T0 - 4 * DAY))
    os.utime(calm, (T0 - 4 * DAY, T0 - 4 * DAY))
    e.run("watch", t=T0)
    check(os.path.isfile(os.path.join(busy, "base.txt")), "D1 проход: копия со свежей правкой (1 ч) убрана")
    check(not os.path.exists(e.st("wt-archive", "patches", "w-busy.patch")), "D1 проход: патч занятой копии записан")
    check("w-busy" not in e.alerts(), "D1 проход: занятая копия попала в тревоги")
    check(not os.path.exists(calm), "D1 проход: копия с правкой старше 3 ч не убрана")
    # wt done: короткое окно
    now = copy(folder, g, "w-now")
    later = copy(folder, g, "w-later")
    for w in (now, later):
        age(w, 3600)
    fresh(now, "draft.txt", 120)
    fresh(later, "draft.txt", 20 * 60)
    r = e.run("wt", "done", now, t=T0)
    check(r.returncode == 0 and "занята" in r.stdout and "правки моложе 10 мин" in r.stdout and os.path.isdir(now),
          f"D1 wt done: копия с правкой 2 мин назад: {r.returncode} {r.stdout!r} {r.stderr!r}")
    check(len(os.listdir(e.st("wt-req"))) == 1, "D1 wt done: заявка на занятую копию не оставлена")
    r = e.run("wt", "done", later, t=T0)
    check(r.returncode == 0 and not os.path.exists(later), f"D1 wt done: правка 20 мин назад, копия не убрана: {r.stdout!r} {r.stderr!r}")


def ignore_repo():
    """Репозиторий, где .gitignore закоммичен: .env.local, сборка и зависимости игнорируются."""
    e, folder, g = repo()
    open(os.path.join(folder, ".gitignore"), "w").write(".env.local\nconfig/\ndist/\nnode_modules/\n*.bin\nlogs/\n")
    open(os.path.join(folder, "package.json"), "w").write("{}\n")  # без него dist/ — работа и идёт в архив (metis-1654)
    g("add", ".gitignore", "package.json")
    g("commit", "-q", "-m", "gitignore")
    return e, folder, g


def test_ignored_files_saved():
    """D2 (metis-0835): игнорируемое (.gitignore) вне зависимостей и сборки — .env.local, целиком игнорируемая папка
    config/ — идёт в архив копии и у чистой копии; dist/ и node_modules/ — нет. Игнорируемого больше предела (по
    байтам или числу файлов) — копия цела, тревога. В песочнице outside запись /.env* закрыта (PermissionError): тогда
    печатается «пропущено: песочница закрывает .env*», проверки .env.local пропускаются, остальные идут как прежде."""
    e, folder, g = ignore_repo()
    wt = copy(folder, g, "w-env")
    env_ok = True
    try:
        with open(os.path.join(wt, ".env.local"), "w") as fh:
            fh.write("SECRET=1\n")
    except PermissionError:  # песочница outside закрывает /.env* на запись (outside.py, профиль sandbox-exec)
        env_ok = False
        print("пропущено: песочница закрывает .env*")
    os.makedirs(os.path.join(wt, "config"))
    open(os.path.join(wt, "config", "local.json"), "w").write("{}\n")
    for d in ("dist", "node_modules"):
        os.makedirs(os.path.join(wt, d))
        open(os.path.join(wt, d, "x.js"), "w").write("1\n")
    check(g("status", "--porcelain", cwd=wt).stdout.strip() == "", "D2: копия с игнорируемым не чистая для git")
    big = copy(folder, g, "w-bigign")
    with open(os.path.join(big, "huge.bin"), "wb") as fh:
        fh.truncate(201 * 1024 * 1024)  # разреженный: места не занимает, размер больше UNTRACKED_MAX_MB
    many = copy(folder, g, "w-many")
    os.makedirs(os.path.join(many, "logs"))
    for i in range(2001):  # SAVE_MAX_FILES + 1, меньше WALK_LIMIT
        open(os.path.join(many, "logs", f"{i}.log"), "w").close()
    for w in (wt, big, many):
        age(w, 4 * 3600)
    e.run("watch", t=T0)
    tar = e.st("wt-archive", "untracked", "w-env.tar.gz")
    names = tarfile.open(tar).getnames() if os.path.isfile(tar) else []
    check((not env_ok or ".env.local" in names) and "config/local.json" in names, f"D2: .env.local или config/ не в архиве: {names}")
    if env_ok:  # права архива проверяем только с .env.local внутри: без него тест о секрете не имеет смысла
        mode = stat.S_IMODE(os.stat(tar).st_mode) if os.path.isfile(tar) else None
        check(mode == 0o600, f"D2: архив с .env.local читают другие: права {mode and oct(mode)}")
    check(not any(n.startswith(("dist", "node_modules")) for n in names), f"D2: сборка или зависимости в архиве: {names}")
    check(not os.path.exists(wt), "D2: чистая копия с .env.local не убрана после архива")
    check("w-env" in journal(e) and "w-env.tar.gz" in journal(e), f"D2: архив не в журнале: {journal(e)!r}")
    check(os.path.isfile(os.path.join(big, "huge.bin")), "D2: копия с игнорируемым больше 200 МБ убрана")
    check("w-bigign" in e.alerts() and "больше предела" in e.alerts(), f"D2: нет тревоги о пределе: {e.alerts()[-400:]}")
    check(not os.path.exists(e.st("wt-archive", "untracked", "w-bigign.tar.gz")), "D2: архив сверх предела записан")
    check(os.path.isdir(os.path.join(many, "logs")), "D2: копия с 2001 игнорируемым файлом убрана")
    check("w-many" in e.alerts() and "файлов больше" in e.alerts(), f"D2: нет тревоги о числе файлов: {e.alerts()[-400:]}")


def test_same_reason_other_numbers_one_line_1025():
    """metis-1025: копия цела по той же причине, а числа в ней плавают — новой строки нет; другая причина — есть."""
    e, folder, g = ignore_repo()
    big = copy(folder, g, "w-bigign")
    for i, mb in enumerate((201, 205)):
        with open(os.path.join(big, "huge.bin"), "wb") as fh:
            fh.truncate(mb * 1024 * 1024)
        age(big, 4 * 3600)
        e.run("watch", t=T0 + i * 3600)
    said = [ln for ln in e.alerts().splitlines() if "w-bigign" in ln and "не убрана" in ln]
    check(len(said) == 1, f"1025: та же причина с другим числом записана снова: {said}")
    os.remove(os.path.join(big, "huge.bin"))
    os.makedirs(os.path.join(big, "logs"))
    for i in range(2001):
        open(os.path.join(big, "logs", f"{i}.log"), "w").close()
    age(big, 4 * 3600)
    e.run("watch", t=T0 + 2 * 3600)
    said = [ln for ln in e.alerts().splitlines() if "w-bigign" in ln and "не убрана" in ln]
    check(len(said) == 2 and "файлов больше" in said[-1], f"1025: новая причина той же копии пропала: {said}")


def test_change_after_save_keeps_copy():
    """D4 (metis-0835): правка, легшая в копию после патча и архива (wt_save), — копия цела: перепроверка прямо перед
    `git worktree remove`; устаревший патч снят. Без правки та же копия убирается. В процессе: wt_save подменён."""
    import types
    sys.path.insert(0, os.path.join(W.ROOT, "lib"))
    import watch  # noqa: E402
    e, folder, g = repo()
    root = os.path.realpath(folder)

    def read_json(p, default=None):
        try:
            return json.load(open(p))
        except (OSError, ValueError):
            return {} if default is None else default

    saved_p, orig = watch.P, watch.wt_save
    watch.set_core(types.SimpleNamespace(HOME=e.home, path=lambda *a: e.st(*a), read_json=read_json, tilde=str))
    try:
        for name, late in (("w-race", True), ("w-norace", False)):
            wt = copy(folder, g, name)
            fresh(wt, "base.txt", 4 * DAY)
            age(wt, 4 * DAY)

            def racing(w, env, clean=False, full=False, late=late):
                res = orig(w, env, clean=clean, full=full)
                if late:
                    open(os.path.join(w, "late.txt"), "w").write("правка после патча\n")
                return res

            watch.wt_save = racing
            block = dict(watch._copies(root))[wt]
            verdict, text = watch.wt_one(root, wt, block, watch.WtCtx([], [], T0))
            if late:
                check(verdict == "live" and os.path.isfile(os.path.join(wt, "late.txt")),
                      f"D4: правка после патча, копия убрана: {verdict} {text}")
                check("правка во время уборки" in text, f"D4: причина не названа: {text}")
                check(not os.path.exists(e.st("wt-archive", "patches", name + ".patch")), "D4: устаревший патч не снят")
            else:
                check(verdict == "removed" and not os.path.exists(wt), f"D4: копия без поздней правки: {verdict} {text}")
    finally:
        watch.wt_save = orig
        watch.set_core(saved_p)


def test_lock_refused_does_nothing():
    """D5 (metis-0835): lock уборки (P.lock("worktrees")) не взят — проход не трогает ни одной копии. В процессе:
    P подменён, lock отдаёт False."""
    import contextlib
    import types
    sys.path.insert(0, os.path.join(W.ROOT, "lib"))
    import watch  # noqa: E402
    e, folder, g = repo()
    wt = copy(folder, g, "w-old-empty")
    age(wt, 4 * 3600)

    @contextlib.contextmanager
    def refused(name, block=True):
        yield False

    noop = lambda *a, **k: None  # noqa: E731
    saved_p = watch.P
    watch.set_core(types.SimpleNamespace(HOME=e.home, path=lambda *a: e.st(*a), read_json=lambda p, d=None: d or {},
                                         lock=refused, alert_once=noop, clear_once=noop, alert=noop,
                                         tilde=str, wt_roots=lambda fs: [os.path.realpath(f) for f in fs]))
    try:
        watch.worktrees([], [], {"g-dir": [folder]}, T0)
    finally:
        watch.set_core(saved_p)
    check(os.path.isdir(wt), "D5: lock уборки не взят, а копия убрана")


def deferred(e):
    p = e.st("wt-deferred.json")
    return json.load(open(p, encoding="utf-8")) if os.path.exists(p) else None


def test_budget_defers_rest_1236():
    """metis-1236: срок уборки копий за проход вышел (PANTHEON_WT_BUDGET=0) — первая копия доведена, остальные
    отложены в STATE/wt-deferred.json со строкой в выводе, а не держат проход до таймаута 600 с; следующий проход
    доводит отложенную и снимает файл. Проверка дольше порога (PANTHEON_CHECK_SLOW=0) — строкой с её временем."""
    e, folder, g = repo()
    a, b = copy(folder, g, "w-bud-a"), copy(folder, g, "w-bud-b")
    for wt in (a, b):
        age(wt, 4 * 3600)
    e.extra.update({"PANTHEON_WT_BUDGET": "0", "PANTHEON_CHECK_SLOW": "0"})
    r = e.run("watch", t=T0)
    check(r.returncode == 0, f"срок: watch упал: {r.stderr[-300:]}")
    left = [w for w in (a, b) if os.path.exists(w)]
    check(len(left) == 1, f"срок 0 с: убрано не ровно одна копия из двух (осталось {left})")
    check(deferred(e) == left, f"срок: отложенная копия не записана: {deferred(e)!r} при {left}")
    check("уборка копий: срок 0 с вышел" in r.stdout and "отложено 1 из 2" in r.stdout,
          f"срок: нет строки об отложенных: {r.stdout[-400:]!r}")
    check("проверка «worktree» шла" in r.stdout, f"нет строки о времени проверки: {r.stdout[-400:]!r}")
    r = e.run("watch", t=T0)
    check(not any(os.path.exists(w) for w in (a, b)), "срок: второй проход не довёл отложенную копию")
    check(deferred(e) is None, f"срок: файл отложенных не снят после пустой очереди: {deferred(e)!r}")


def test_budget_deferred_first_and_request_kept_1236():
    """metis-1236: отложенная прошлым проходом копия идёт первой; заявка `wt done` копии, до которой срок не дошёл,
    не снимается (её исполнит следующий проход)."""
    e, folder, g = repo()
    a, b = copy(folder, g, "w-ord-a"), copy(folder, g, "w-ord-b")
    for wt in (a, b):
        age(wt, 4 * 3600)
    json.dump([b], open(e.st("wt-deferred.json"), "w"))
    rq = e.st("wt-req")
    os.makedirs(rq, exist_ok=True)
    req = os.path.join(rq, "0123456789abcdef.json")
    json.dump({"path": a, "time": T0 - 60}, open(req, "w"))
    e.extra["PANTHEON_WT_BUDGET"] = "0"
    e.run("watch", t=T0)
    check(not os.path.exists(b) and os.path.exists(a), "срок: отложенная копия не пошла первой")
    check(deferred(e) == [a], f"срок: очередь после прохода не та: {deferred(e)!r}")
    check(os.path.exists(req), "срок: заявка wt done отложенной копии снята, а копия цела")
    e.run("watch", t=T0)
    check(not os.path.exists(a) and not os.path.exists(req), "срок: заявка отложенной копии не исполнена следующим")


def test_walk_deadline_1236():
    """metis-1236: обходы копии (свежие правки, ссылки наружу) смотрят срок — вышел, _OutOfTime; без срока — как
    прежде. Срок вышел посреди wt_one не первой копии — копия и остальные в очередь, проход не падает."""
    import contextlib
    import time
    import types
    sys.path.insert(0, os.path.join(W.ROOT, "lib"))
    import watch  # noqa: E402
    e, folder, g = repo()
    a, b, c = copy(folder, g, "w-dl-a"), copy(folder, g, "w-dl-b"), copy(folder, g, "w-dl-c")
    os.makedirs(os.path.join(a, "sub", "deep"))
    past = time.monotonic() - 1
    for fn, args in ((watch._quiet_since, (a, 0)), (watch.outward_links, (a,))):
        try:
            fn(*args, deadline=past)
            check(False, f"{fn.__name__}: срок вышел, а обход дошёл до конца")
        except watch._OutOfTime:
            pass
    check(watch._quiet_since(a, 0) is False and watch.outward_links(a) == (0, None), "без срока обходы сломались")

    @contextlib.contextmanager
    def taken(name, block=True):
        yield True

    noop = lambda *a, **k: None  # noqa: E731
    store = {}
    calls = []

    def one(root, wt, block, ctx, requested=False, dry=False, deadline=None):
        calls.append((wt, deadline))
        if len(calls) == 2:
            raise watch._OutOfTime()
        return "wait", "рано"

    saved_p, saved_one = watch.P, watch.wt_one
    watch.set_core(types.SimpleNamespace(HOME=e.home, path=lambda *a: e.st(*a), lock=taken, alert_once=noop,
                                         tilde=str, wt_roots=lambda fs: [os.path.realpath(f) for f in fs],
                                         clear_once=noop, alert=noop, read_json=lambda p, d=None: store.get(p, d),
                                         write_json=lambda p, v: store.__setitem__(p, v)))
    watch.wt_one = one
    try:
        watch.worktrees([], [], {"g-dir": [folder]}, T0)
    finally:
        watch.set_core(saved_p)
        watch.wt_one = saved_one
    check(calls[0][1] is None and calls[1][1] is not None, f"срок: первая копия не без срока или вторая без: {calls}")
    check(len(calls) == 2, f"срок: после _OutOfTime уборка пошла дальше: {calls}")
    listed = [w for w, _ in watch._copies(os.path.realpath(folder))]  # порядок git (на Linux — не по имени)
    check(sorted(listed) == sorted([a, b, c]) and [w for w, _ in calls] == listed[:2],
          f"срок: копии не в порядке git: {calls} при {listed}")
    check(store.get(e.st("wt-deferred.json")) == listed[1:],
          f"срок: копия, на которой вышел срок, и остальные не в очереди: {store} при {listed}")


def test_hookspath_inside_repo_1473():
    """metis-1473, 1478: core.hooksPath — папка внутри рабочего дерева (.githooks demo-app) — `wt done` копию
    убирает (unsafe_config не отказывает); путь наружу (абсолютный, ../x), ссылка внутри дерева на папку снаружи, «.»,
    .git/hooks в любом регистре, «~/x» — «конфигурация git: core.hookspath», копия цела. Откат правки (hookspath снова
    в unsafe_config) краснит первую проверку, P.hooks_inside → True — остальные."""
    e, folder, g = repo()
    os.makedirs(os.path.join(folder, ".githooks"))
    open(os.path.join(folder, ".githooks", "pre-commit"), "w").write("#!/bin/sh\nexit 0\n")
    g("add", ".githooks/pre-commit")
    g("commit", "-q", "-m", "hooks")
    wt = copy(folder, g, "w-hooks")
    age(wt, 3600)
    g("config", "core.hooksPath", ".githooks")
    r = e.run("wt", "done", wt, "--dry-run", t=T0)
    check(r.returncode == 0 and "убрал бы" in r.stdout and "конфигурация git" not in r.stdout + r.stderr,
          f"hooksPath=.githooks: копия не убралась бы: {r.returncode} {r.stdout!r} {r.stderr!r}")
    outside = os.path.join(e.tmp, "hooks-outside")
    os.makedirs(outside)
    os.symlink(outside, os.path.join(wt, "lnk"))
    age(wt, 3600)
    for v in (outside, "../x", "lnk", ".", ".git/hooks", ".GIT/hooks", "~/x"):
        g("config", "core.hooksPath", v)
        r = e.run("wt", "done", wt, "--dry-run", t=T0)
        check(r.returncode == 1 and "конфигурация git: core.hookspath" in r.stderr and os.path.isdir(wt),
              f"hooksPath={v}: нет отказа: {r.returncode} {r.stdout!r} {r.stderr!r}")
    g("config", "core.hooksPath", ".githooks")
    os.remove(os.path.join(wt, "lnk"))
    age(wt, 3600)
    r = e.run("wt", "done", wt, t=T0)
    check(r.returncode == 0 and not os.path.exists(wt), f"hooksPath=.githooks: wt done не убрал: {r.stdout!r} {r.stderr!r}")


def _domains(e, folders):
    """Папки направления g-dir в domains.json — как в directions.toml (metis-1468)."""
    e.doms["g-dir"] = folders
    json.dump({"domains": e.doms}, open(e.st("domains.json"), "w"))


def test_roots_linked_and_nested_1468():
    """metis-1468: уборка идёт по основным копиям всех папок направления. Папка — worktree другого репозитория
    (<проект>-dev → <проект>): копии основной копии убираются; папка без .git с подпапками-репозиториями — копии её
    подпапок-репозиториев (app) убираются. Подложный .git-файл папки (gitdir на чужую запись, обратная ссылка не
    сходится) — репозиторий не берётся, копия цела. Откат wt_roots к прежней проверке «root/.git — папка» краснит
    обе проверки уборки."""
    e, folder, g = repo()
    projects = os.path.dirname(folder)
    dev = os.path.join(projects, "g-dev")
    g("worktree", "add", "-q", "-b", "dev", dev)
    via_dev = copy(folder, g, "w-via-dev")
    fake = os.path.join(projects, "g-fake")
    os.makedirs(fake)
    gd = os.path.realpath(os.path.join(folder, ".git", "worktrees", "g-dev"))
    check(os.path.isdir(gd), f"нет gitdir linked worktree: {os.listdir(os.path.join(folder, '.git', 'worktrees'))}")
    open(os.path.join(fake, ".git"), "w").write(f"gitdir: {gd}\n")
    parent = os.path.join(projects, "g-parent")
    app = os.path.join(parent, "app")
    os.makedirs(app)
    ga = lambda *a, cwd=app: subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=cwd,  # noqa: E731
                                            capture_output=True, text=True, env=dict(os.environ, HOME=e.home))
    ga("init", "-q", "-b", "main")
    ga("commit", "-q", "--allow-empty", "-m", "x")
    in_app = copy(app, ga, "w-in-app")
    for wt in (via_dev, in_app):
        age(wt, 2 * DAY)
    _domains(e, [fake])
    e.run("watch", t=T0)
    check(os.path.isdir(via_dev), "подложный .git папки: уборка взяла чужой репозиторий и убрала копию")
    _domains(e, [dev, parent])
    for wt in (via_dev, in_app):
        age(wt, 2 * DAY)
    r = e.run("watch", t=T0)
    check(r.returncode == 0, f"watch упал: {r.stderr[-300:]}")
    check(not os.path.exists(via_dev), "папка — worktree: копия основной копии не убрана (её репозиторий не обойдён)")
    check(not os.path.exists(in_app), "папка без .git: копия подпапки-репозитория не убрана")
    check(os.path.isdir(dev), "уборка тронула саму папку направления — linked worktree вне .claude/worktrees")


def test_registry_worktree_not_stray_1468():
    """metis-1468, возврат argus: папка реестра — git worktree основной копии (<проект>-dev → <проект>). wt_roots берёт
    основную копию, и _copies(основная) перечисляет эту папку; старая (дольше WORKTREE_DAYS без сессии) — ни тревоги
    «копия вне штатной папки … слить или убрать», ни уборки. Контроль: такая же копия вне .claude/worktrees, но не из
    реестра, тревогу получает. Откат (worktrees() без _reg_dirs в _copies, или _reg_dirs без realpath) краснит первую
    проверку."""
    e, folder, g = repo()
    projects = os.path.dirname(folder)
    dev = os.path.join(projects, "g-dev")
    stray = os.path.join(projects, "g-stray")
    g("worktree", "add", "-q", "-b", "dev", dev)
    g("worktree", "add", "-q", "-b", "stray", stray)
    _domains(e, [folder, dev])
    for wt in (dev, stray):
        age(wt, 5 * DAY)
    r = e.run("watch", t=T0)
    check(r.returncode == 0, f"watch упал: {r.stderr[-300:]}")
    lines = [ln for ln in e.alerts().splitlines() if "вне штатной папки" in ln]
    check(not any("g-dev" in ln for ln in lines), f"папка реестра — тревога «вне штатной папки»: {lines}")
    check(any("g-stray" in ln for ln in lines), f"копия вне реестра и .claude/worktrees — нет тревоги: {lines}")
    check(os.path.isdir(dev) and os.path.isfile(os.path.join(dev, "base.txt")), "уборка тронула папку реестра")
    check("dev" == g("rev-parse", "--abbrev-ref", "HEAD", cwd=dev).stdout.strip(), "ветка папки реестра сменилась")


def test_hookspath_abs_main_1468():
    """metis-1468: core.hooksPath — абсолютный путь в основную копию (<основная>/.githooks, как у части проектов
    владельца: конфиг общий, у копии он ведёт не внутрь неё) — копию убирают; абсолютный путь в .git основной копии и
    наружу — по-прежнему «конфигурация git: core.hookspath». Откат (root не передан в _hooks_inside) краснит первую."""
    e, folder, g = repo()
    os.makedirs(os.path.join(folder, ".githooks"))
    wt = copy(folder, g, "w-abs-hooks")
    age(wt, 3600)
    g("config", "core.hooksPath", os.path.join(os.path.realpath(folder), ".githooks"))
    r = e.run("wt", "done", wt, "--dry-run", t=T0)
    check(r.returncode == 0 and "убрал бы" in r.stdout,
          f"hooksPath=<основная>/.githooks: копия не убралась бы: {r.returncode} {r.stdout!r} {r.stderr!r}")
    for v in (os.path.join(folder, ".git", "hooks"), os.path.join(e.tmp, "hooks-out"), os.path.dirname(folder)):
        g("config", "core.hooksPath", v)
        r = e.run("wt", "done", wt, "--dry-run", t=T0)
        check(r.returncode == 1 and "конфигурация git: core.hookspath" in r.stderr and os.path.isdir(wt),
              f"hooksPath={v}: нет отказа: {r.returncode} {r.stdout!r} {r.stderr!r}")


def test_links_into_main_1468():
    """metis-1468: ссылки копии в основную копию (node_modules копий BA → app/node_modules) и на интерпретатор uv
    (.venv/bin/python3 → ~/.local/share/uv/python/…) — не «ссылки наружу»: `wt done` копию убирает, цели ссылок целы.
    Ссылка в .git или .claude основной копии и наружу — по-прежнему отказ. Откат _own_target (всегда False) краснит
    первую проверку."""
    e, folder, g = repo()
    open(os.path.join(folder, ".gitignore"), "w").write("node_modules\n.venv\n")
    g("add", ".gitignore")
    g("commit", "-q", "-m", "ignore")
    nm = os.path.join(folder, "node_modules")
    os.makedirs(os.path.join(nm, "pkg"))
    open(os.path.join(nm, "pkg", "index.js"), "w").write("x\n")
    uv = os.path.join(e.home, ".local", "share", "uv", "python", "cpython-3.14", "bin")
    os.makedirs(uv)
    open(os.path.join(uv, "python3.14"), "w").write("#!/bin/sh\n")
    wt = copy(folder, g, "w-links")
    os.symlink(nm, os.path.join(wt, "node_modules"))
    os.makedirs(os.path.join(wt, ".venv", "bin"))
    os.symlink(os.path.join(uv, "python3.14"), os.path.join(wt, ".venv", "bin", "python3"))
    for bad in (os.path.join(folder, ".git"), os.path.join(folder, ".claude"), os.path.join(e.tmp, "links-out")):
        os.makedirs(bad, exist_ok=True)
        lnk = os.path.join(wt, "bad-link")
        os.symlink(bad, lnk)
        age(wt, 3600)
        r = e.run("wt", "done", wt, "--dry-run", t=T0)
        check(r.returncode == 1 and "ссылки наружу" in r.stderr and os.path.isdir(wt),
              f"ссылка на {bad}: нет отказа: {r.returncode} {r.stdout!r} {r.stderr!r}")
        os.remove(lnk)
    age(wt, 3600)
    r = e.run("wt", "done", wt, t=T0)
    check(r.returncode == 0 and not os.path.exists(wt),
          f"ссылки в основную копию и на uv: копия не убрана: {r.returncode} {r.stdout!r} {r.stderr!r}")
    check(os.path.isfile(os.path.join(nm, "pkg", "index.js")) and os.path.isfile(os.path.join(uv, "python3.14")),
          "уборка копии задела цели ссылок")


def test_alert_command_removes_big_and_many_1562():
    """metis-1562: тревога называет `pantheon wt done <путь>`, и эта команда убирает копию больше UNTRACKED_MAX_MB,
    с числом файлов больше SAVE_MAX_FILES и с обходом длиннее WALK_LIMIT, сохранив всё в архив; сверх пределов команды
    (CMD_MAX_MB) — отказ с причиной, копия цела."""
    e, folder, g = repo()
    big, many, walk, huge = (copy(folder, g, n) for n in ("w-big", "w-many", "w-walk", "w-huge"))
    for w, mb in ((big, 201), (huge, 5121)):
        with open(os.path.join(w, "data.bin"), "wb") as fh:
            fh.truncate(mb * 1024 * 1024)  # разреженный: места на диске не занимает
    for w, n in ((many, 2001), (walk, 5001)):
        os.makedirs(os.path.join(w, "logs"))
        for i in range(n):
            open(os.path.join(w, "logs", f"{i}.log"), "w").close()
    for w in (big, many, walk, huge):
        age(w, 4 * DAY)
    e.run("watch", t=T0)
    for w in (big, many, walk, huge):
        check(os.path.isdir(w), f"1562: проход без команды убрал {os.path.basename(w)}")
        line = [ln for ln in e.alerts().splitlines() if f"{os.path.basename(w)} (g-dir) не убрана" in ln]
        check(len(line) == 1 and "pantheon wt done " in line[0] and "вручную" not in line[0],
              f"1562: тревога без команды: {line}")
        # metis-1583: голая команда — только там, где она сработает; сверх пределов самой команды — сначала что устранить
        bare = bool(line) and "координатору: pantheon wt done " in line[0]
        check(bare == (w != huge), f"1583: {os.path.basename(w)}: не тот совет: {line}")
    for w in (big, many, walk):
        name = os.path.basename(w)
        line = next(ln for ln in e.alerts().splitlines() if f"{name} (g-dir) не убрана" in ln)
        arg = shlex.split(line.split("координатору: pantheon wt done ", 1)[1])[0]
        r = e.run("wt", "done", arg, t=T0)
        check(r.returncode == 0 and not os.path.exists(w), f"1562: {name} не убрана: {r.stdout!r} {r.stderr[-300:]!r}")
        check(os.path.isfile(e.st("wt-archive", "untracked", name + ".tar.gz")), f"1562: {name}: нет архива")
    with tarfile.open(e.st("wt-archive", "untracked", "w-many.tar.gz")) as tf:
        check(sum(m.isfile() for m in tf) == 2001, f"1562: в архиве не все файлы: {len(tf.getnames())}")
    with tarfile.open(e.st("wt-archive", "untracked", "w-big.tar.gz")) as tf:
        check(tf.getmember("data.bin").size == 201 * 1024 * 1024, "1562: большой файл в архиве не целиком")
    r = e.run("wt", "done", huge, t=T0)
    check(r.returncode == 1 and "больше предела 5120 МБ" in r.stderr and os.path.isfile(os.path.join(huge, "data.bin")),
          f"1562: сверх предела команды нет отказа: {r.returncode} {r.stderr!r}")
    # заявка из окна: отказ виден в alerts.md, даже если та же причина там уже была
    cache = os.path.join(e.home, "Library", "Caches", "pantheon-sandbox", "g-dir", "tmp")
    os.makedirs(cache)
    for _ in range(2):
        e.run("wt", "done", huge, t=T0, extra={"PANTHEON_TMP": cache})
        e.run("watch", t=T0)
    said = [ln for ln in e.alerts().splitlines() if "w-huge (g-dir) не убрана" in ln and "5120 МБ" in ln]
    check(len(said) == 1 and os.path.isdir(huge), f"1562: отказ по заявке не записан ровно раз: {said}")


def test_gcrypt_and_lfs_config_1562():
    """metis-1562: lfs.repositoryformatversion и ключи gcrypt-получателей уборке не мешают (незакоммиченное — в патч);
    ключ с аргументами или программой (gcrypt.gpg-args, filter.*, lfs.url) — по-прежнему отказ, копия цела."""
    e, folder, g = repo()
    wt = copy(folder, g, "w-crypt")
    open(os.path.join(wt, "base.txt"), "w").write("правка\n")
    age(wt, 3600)
    g("config", "lfs.repositoryformatversion", "0")
    for k in ("id", "participants", "publish-participants", "signingkey"):
        g("config", f"remote.backup.gcrypt-{k}", "ABC123")
    for k in ("gcrypt.gpg-args", "remote.backup.gcrypt-rsync-put-flags", "filter.x.clean", "lfs.url"):
        g("config", k, "x")
        r = e.run("wt", "done", wt, t=T0)
        check(r.returncode == 1 and f"конфигурация git: {k}" in r.stderr and os.path.isdir(wt),
              f"1562: {k}: нет отказа: {r.returncode} {r.stderr!r}")
        g("config", "--unset", k)
    r = e.run("wt", "done", wt, t=T0)
    check(r.returncode == 0 and not os.path.exists(wt), f"1562: gcrypt и lfs: не убрана: {r.stdout!r} {r.stderr!r}")
    check(os.path.isfile(e.st("wt-archive", "patches", "w-crypt.patch")), "1562: правка не сохранена в патч")


def test_window_request_nested_repo_1562():
    """metis-1562: папка направления без .git с репозиторием внутри — заявка `wt done` из окна исполняется."""
    e, folder, _g = repo()
    parent = os.path.join(os.path.dirname(folder), "g-area")
    app = os.path.join(parent, "app")
    os.makedirs(app)
    ga = lambda *a, cwd=app: subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=cwd,  # noqa: E731
                                            capture_output=True, text=True, env=dict(os.environ, HOME=e.home))
    ga("init", "-q", "-b", "main")
    ga("commit", "-q", "--allow-empty", "-m", "x")
    wt = copy(app, ga, "w-in")
    age(wt, 3600)
    _domains(e, [parent])
    cache = os.path.join(e.home, "Library", "Caches", "pantheon-sandbox", "g-dir", "tmp")
    os.makedirs(cache)
    e.run("wt", "done", wt, t=T0, extra={"PANTHEON_TMP": cache})
    e.run("watch", t=T0)
    check(not os.path.exists(wt), f"1562: заявка на копию вложенного репозитория снята без уборки: {e.alerts()[-300:]}")


def test_req_alert_cleared_1562():
    """metis-1562: копия убрана после отказа по заявке — метка тревоги заявки (watch-wt-req-) снята и проходом
    (заявка из окна), и прямым `wt done`; иначе тот же отказ на новой копии по этому пути промолчал бы."""
    e, folder, g = repo()
    by_pass, direct = (copy(folder, g, n) for n in ("w-pass", "w-direct"))
    for w in (by_pass, direct):
        age(w, 3600)
    cache = os.path.join(e.home, "Library", "Caches", "pantheon-sandbox", "g-dir", "tmp")
    os.makedirs(cache)

    def marks():
        d = e.st("once")
        return [n for n in os.listdir(d) if n.startswith("watch-wt-req-")] if os.path.isdir(d) else []

    for wt, extra in ((by_pass, {"PANTHEON_TMP": cache}), (direct, {})):
        g("config", "lfs.url", "x")
        e.run("wt", "done", wt, t=T0, extra={"PANTHEON_TMP": cache})
        e.run("watch", t=T0)
        check(len(marks()) == 1 and os.path.isdir(wt), f"1562: нет метки отказа по заявке: {marks()}")
        g("config", "--unset", "lfs.url")
        e.run("wt", "done", wt, t=T0, extra=extra)
        if extra:
            e.run("watch", t=T0)
        check(not os.path.exists(wt) and not marks(), f"1562: {os.path.basename(wt)}: метка не снята: {marks()}")


def test_too_many_entries_refused_1562():
    """metis-1562: в копии записей больше QUIET_LIMIT (предел подменён) — это не «занята»: `wt done` отказывает с
    причиной и кодом 1, заявку не оставляет; проход пишет тревогу и снимает заявку. Копия цела. В процессе."""
    import contextlib
    import io
    import types
    sys.path.insert(0, os.path.join(W.ROOT, "lib"))
    import watch  # noqa: E402
    e, folder, g = repo()
    wt = copy(folder, g, "w-huge-walk")
    age(wt, 4 * 3600)

    @contextlib.contextmanager
    def taken(name, block=True):
        yield True

    said = []
    noop = lambda *a, **k: None  # noqa: E731

    def read_json(p, default=None):
        if p == e.st("domains.json"):
            return {"domains": {"g-dir": [folder]}}
        return {} if default is None else default

    saved_p, saved_limit, saved_tmp = watch.P, watch.QUIET_LIMIT, os.environ.pop("PANTHEON_TMP", None)
    watch.set_core(types.SimpleNamespace(HOME=e.home, path=lambda *a: e.st(*a), read_json=read_json, lock=taken,
                                         now=lambda: T0, agents_all=lambda: [], sessions_registry=lambda: {},
                                         tilde=str, wt_roots=lambda fs: [os.path.realpath(f) for f in fs], clear_once=noop,
                                         alert=noop, write_json=noop,
                                         alert_once=lambda key, val, text, src: said.append(text)))
    watch.QUIET_LIMIT = 1
    try:
        err, out = io.StringIO(), io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(out):
            code = watch.wt_cmd(["done", wt])
        check(code == 1 and "больше 1 записей" in err.getvalue() and "повторить" in err.getvalue(),
              f"1562: предел обхода: код {code}, {out.getvalue()!r} {err.getvalue()!r}")
        rq = e.st("wt-req")
        check(not os.path.isdir(rq) or not os.listdir(rq), "1562: предел обхода: оставлена заявка, будто копия занята")
        os.makedirs(rq, exist_ok=True)
        req = os.path.join(rq, "0123456789abcdef.json")
        json.dump({"path": wt, "time": T0 - 60}, open(req, "w"))
        watch.worktrees([], [], {"g-dir": [folder]}, T0)
        check(len(said) == 1 and "больше 1 записей" in said[0] and not os.path.exists(req),
              f"1562: предел обхода в проходе: тревога {said}, заявка цела: {os.path.exists(req)}")
        check(os.path.isdir(wt), "1562: копия сверх предела обхода убрана")
    finally:
        watch.set_core(saved_p)
        watch.QUIET_LIMIT = saved_limit
        if saved_tmp is not None:
            os.environ["PANTHEON_TMP"] = saved_tmp


def test_done_git_timeout_1649():
    """`pantheon wt done` и `wt plan`: git не ответил на список копий — не трассировка, а причина последней строкой и
    код 1; копия цела."""
    import io
    e, folder, g = repo()
    wt = copy(folder, g, "w-mute")
    age(wt, 4 * 3600)
    tmp = os.environ.pop("PANTHEON_TMP", None)
    try:
        with in_process(e) as watch:
            P, real = watch.P, watch._git
            P.wt_roots, P.now = lambda fs: [os.path.realpath(folder)], lambda: T0
            P.agents_all, P.sessions_registry = lambda: [], lambda: {}
            json.dump({"domains": {"g-dir": [folder]}}, open(e.st("domains.json"), "w"))

            def mute(*args, **kw):
                if "list" in args:
                    raise subprocess.TimeoutExpired(["git", *args], 30)
                return real(*args, **kw)

            watch._git = mute
            try:
                for args in (["done", wt], ["plan"]):
                    err = io.StringIO()
                    try:
                        with contextlib.redirect_stderr(err):
                            code = watch.wt_cmd(args)
                    except subprocess.TimeoutExpired:
                        code = "трассировка"
                    last = (err.getvalue().strip().splitlines() or [""])[-1]
                    check(code == 1 and "git не ответил за 30 с" in last, f"1649: wt {args[0]}: код {code}, {last!r}")
            finally:
                watch._git = real
    finally:
        if tmp is not None:
            os.environ["PANTHEON_TMP"] = tmp
    check(os.path.isdir(wt), "1649: git молчит, а копия убрана")


def test_alert_command_quotes_space_1562():
    """metis-1562: путь копии с пробелом в команде тревоги — в кавычках, одним аргументом."""
    e, folder, g = repo()
    wt = os.path.join(os.path.realpath(folder), ".claude", "worktrees", "w sp")
    g("worktree", "add", "-q", "-b", "w-sp", wt)
    age(wt, 4 * DAY)
    g("config", "lfs.url", "x")
    e.run("watch", t=T0)
    line = [ln for ln in e.alerts().splitlines() if "w sp (g-dir) не убрана" in ln]
    check(len(line) == 1, f"1562: нет тревоги о копии с пробелом: {e.alerts()[-300:]}")
    args = shlex.split(line[0].split("pantheon wt done ", 1)[1]) if line else []
    check(args[:1] == [wt], f"1562: путь с пробелом не одним аргументом: {args}")
    g("config", "--unset", "lfs.url")
    r = e.run("wt", "done", *args[:1], t=T0)
    check(r.returncode == 0 and not os.path.exists(wt), f"1562: копия с пробелом не убрана: {r.stdout!r} {r.stderr!r}")


@contextlib.contextmanager
def in_process(e):
    """lib/watch.py в этом процессе с путями e: для подмены git и прямых вызовов wt_one и wt_save."""
    import types
    sys.path.insert(0, os.path.join(W.ROOT, "lib"))
    import watch  # noqa: E402

    def read_json(p, default=None):
        try:
            return json.load(open(p))
        except (OSError, ValueError):
            return {} if default is None else default

    saved_p, git = watch.P, watch._git_bytes
    watch.set_core(types.SimpleNamespace(HOME=e.home, path=lambda *a: e.st(*a), read_json=read_json, tilde=str))
    try:
        yield watch
    finally:
        watch._git_bytes = git
        watch.set_core(saved_p)


def with_submodule(folder, g, name):
    """Копия с подмодулем sub (без .gitmodules), записанным в коммите."""
    wt = copy(folder, g, name)
    sub = os.path.join(wt, "sub")
    os.makedirs(sub)
    g("init", "-q", cwd=sub)
    g("commit", "-q", "--allow-empty", "-m", "s1", cwd=sub)
    g("add", "sub", cwd=wt)
    g("commit", "-q", "-m", "sub", cwd=wt)
    return wt, sub


def test_submodule_edit_kept_1629():
    """metis-1629, п. 20: «чистая ли копия» и патч смотрят на подмодуль одинаково: сдвиг его коммита — не чистая, патч
    отказывает; снятый подмодуль — копия цела и по заявке. Без правки подмодуля копия сохраняется как обычно."""
    e, folder, g = repo()
    root = os.path.realpath(folder)
    wt, sub = with_submodule(folder, g, "w-sub")
    gone, gone_sub = with_submodule(folder, g, "w-subgone")
    with in_process(e) as watch:
        env = watch.wt_env(root, wt)
        ok, saved = watch.wt_save(wt, env, clean=True)
        check(ok and saved == [], f"1629: подмодуль без правок мешает сохранить: {saved}")
        g("commit", "-q", "--allow-empty", "-m", "s2", cwd=sub)
        check(not watch._same_as_head(wt, env, " M sub\n"), "1629: копия со сдвинутым подмодулем сочтена чистой")
        ok, why = watch.wt_save(wt, env)
        check(not ok and "подмодул" in str(why), f"1629: правка подмодуля «сохранена»: {ok} {why}")
        os.rename(gone_sub, os.path.join(e.tmp, "sub-away"))
        g("rm", "-q", "--cached", "sub", cwd=gone)
        age(gone, 4 * DAY)
        block = dict(watch._copies(root))[gone]
        verdict, text = watch.wt_one(root, gone, block, watch.WtCtx([], [], T0), requested=True)
        check(verdict == "keep" and "подмодул" in text and os.path.isdir(gone),
              f"1629: копия со снятым подмодулем: {verdict} {text}")


def test_git_diff_failure_keeps_copy_1629():
    """metis-1629, п. 21 (metis-1244): git diff не прошёл — сам, с --cached или по сроку — копия на месте, архива нет."""
    import types
    e, folder, g = repo()
    root = os.path.realpath(folder)
    with in_process(e) as watch:
        orig, real_run = watch._git_bytes, watch.subprocess.run

        def failing(cached):
            def git(*a, **k):
                if "diff" in a and ("--cached" in a) == cached:
                    return subprocess.CompletedProcess(a, 128, b"", b"fatal")
                return orig(*a, **k)
            return git

        def slow(argv, *a, **k):
            if "diff" in argv:
                raise subprocess.TimeoutExpired(argv, 1)
            return real_run(argv, *a, **k)

        for name in ("w-diff", "w-cached", "w-slow"):
            wt = copy(folder, g, name)
            open(os.path.join(wt, "base.txt"), "w").write("правка\n")
            if name == "w-cached":  # MM: правка в индексе, файл как в HEAD — `git diff HEAD` пуст, нужен --cached
                g("add", "base.txt", cwd=wt)
                open(os.path.join(wt, "base.txt"), "w").write("base\n")
            age(wt, 4 * DAY)
            block = dict(watch._copies(root))[wt]
            if name == "w-slow":
                watch.subprocess = types.SimpleNamespace(**{**vars(subprocess), "run": slow})
            else:
                watch._git_bytes = failing(name == "w-cached")
            try:
                verdict, text = watch.wt_one(root, wt, block, watch.WtCtx([], [], T0), requested=True)
            finally:
                watch._git_bytes, watch.subprocess = orig, subprocess
            check(verdict == "keep" and "git diff" in text and os.path.isfile(os.path.join(wt, "base.txt")),
                  f"1629: {name}: сбой git diff, а копия: {verdict} {text}")
            check(not os.path.exists(e.st("wt-archive", "patches", name + ".patch")), f"1629: {name}: пустой архив записан")


def test_long_walk_says_where_0912():
    """metis-0912: сборка (dist, test-results …) в обходе ссылок идёт под DEPS_LIMIT, а не под WALK_LIMIT, ссылка наружу в
    ней по-прежнему держит копию; «обход длиннее лимита» называет, какой предел и в какой папке. Пределы подменены."""
    e, folder, g = repo()
    root = os.path.realpath(folder)

    def fill(wt, sub, n):
        os.makedirs(os.path.join(wt, sub), exist_ok=True)
        for i in range(n):
            open(os.path.join(wt, sub, f"{i}.txt"), "w").close()

    built, logs, link, flat = (copy(folder, g, n) for n in ("w-built", "w-logs", "w-link", "w-flat"))
    fill(built, os.path.join("app", "dist"), 30)
    fill(logs, "logs", 30)
    fill(flat, "", 30)
    os.makedirs(os.path.join(link, "dist"))
    os.symlink(e.tmp, os.path.join(link, "dist", "out"))
    with in_process(e) as watch:
        limits = watch.WALK_LIMIT, watch.QUIET_LIMIT, watch.DEPS_LIMIT
        watch.WALK_LIMIT, watch.DEPS_LIMIT = 10, 100
        try:
            check(watch.outward_links(built) == (0, None), "0912: 30 файлов сборки не прошли под пределом зависимостей")
            check(watch.outward_links(link)[0] == 1, "0912: ссылка наружу в сборке не замечена")
            check(watch.outward_links(logs) is None, "0912: 30 файлов вне сборки прошли предел 10")
            text = watch._outward_text(logs, None, 10, None)
            check("обход длиннее лимита" in text and "вне зависимостей и сборки больше 10" in text and "«logs»" in text,
                  f"0912: причина не называет папку: {text}")
            text = watch._outward_text(flat, None, 10, None)
            check("в корне копии" in text, f"0912: причина не называет корень: {text}")
            watch.DEPS_LIMIT = 20
            check(watch.outward_links(built) is None, "0912: сборка сверх DEPS_LIMIT прошла")
            text = watch._outward_text(built, None, 10, None)
            check("в зависимостях и сборке больше 20" in text and "«dist»" in text, f"0912: причина о сборке: {text}")
            age(logs, 4 * DAY)
            verdict, text = watch.wt_one(root, logs, dict(watch._copies(root))[logs], watch.WtCtx([], [], T0))
            check(verdict == "keep" and "«logs»" in text and os.path.isdir(logs), f"0912: тревога без места: {verdict} {text}")
            check(watch.WS.why_long(link, 10, 20, watch.IGNORED_SKIP, lambda: None) == "", "0912: место при целых пределах")
            # metis-1665: путь до самой крупной папки, целиком (metis-1666); поровну в подпапках — сама папка
            long = "/".join(c * 60 for c in "abc") + "/d"
            over = "/".join(c * 60 for c in "abcdef")   # 365 знаков — длиннее предела: обрезан с «…» (metis-1672)
            for name, parts, want in (
                    ("w-deep", {"ui/app/shots": 30, "ui/other": 3, "ec": 5}, "в «ui/app/shots»"),
                    ("w-four", {"a/b/c/d": 30}, "в «a/b/c/d»"),
                    ("w-long", {long: 30}, f"в «{long}»"),
                    ("w-over", {over: 30}, f"в «{over[:299]}…»"),
                    ("w-even", {"ui/a": 15, "ui/b": 15}, "в «ui»"),
                    ("w-root", {"": 30, "s": 2}, "в корне копии")):
                wt = copy(folder, g, name)
                for sub, n in parts.items():
                    fill(wt, sub, n)
                why = watch.WS.why_long(wt, 30, 100, watch.IGNORED_SKIP, lambda: None)
                check(why.endswith(want), f"1665: {name}: {why}")
        finally:
            watch.WALK_LIMIT, watch.QUIET_LIMIT, watch.DEPS_LIMIT = limits


def test_reports_not_archived_0912():
    """metis-0912, Д7: игнорируемые playwright-report и test-results не идут в архив и не держат копию числом
    файлов; прочее игнорируемое (.env.local) — идёт."""
    e, folder, g = repo()
    wt = copy(folder, g, "w-reports")
    names = ("playwright-report", "test-results")
    open(os.path.join(wt, ".gitignore"), "w").write("".join(n + "/\n" for n in names) + ".env.local\n")
    for n in names:
        os.makedirs(os.path.join(wt, n))
        open(os.path.join(wt, n, "x.txt"), "w").close()
    open(os.path.join(wt, ".env.local"), "w").close()
    with in_process(e) as watch:
        got = sorted(os.path.basename(p) for p, _ in watch._untracked(wt, watch.wt_env(os.path.realpath(folder), wt)))
    check(got == [".env.local", ".gitignore"], f"0912: в архив идёт: {got}")


def test_idea_shelf_archived_0912():
    """metis-0912: игнорируемая .idea/shelf (отложенные правки JetBrains) — единственная копия работы: до удаления копии
    патч лежит в архиве с тем же содержимым."""
    e, folder, g = repo()
    wt = copy(folder, g, "w-shelf")
    commit(g, wt, ".gitignore", ".idea/\n")
    os.makedirs(os.path.join(wt, ".idea", "shelf"))
    open(os.path.join(wt, ".idea", "shelf", "x.patch"), "w").write("отложенная правка\n")
    check(g("status", "--porcelain", cwd=wt).stdout.strip() == "", "0912: .idea не игнорируется — проба не о том")
    age(wt, 3600)
    r = e.run("wt", "done", wt, t=T0)
    check(r.returncode == 0 and not os.path.exists(wt), f"0912: копия с .idea не убрана: {r.stdout!r} {r.stderr[-300:]!r}")
    tar, got = e.st("wt-archive", "untracked", "w-shelf.tar.gz"), None
    if os.path.isfile(tar):
        with tarfile.open(tar) as tf:
            if ".idea/shelf/x.patch" in tf.getnames():
                got = tf.extractfile(".idea/shelf/x.patch").read().decode()
    check(got == "отложенная правка\n", f"0912: отложенная правка .idea/shelf не в архиве: {got!r}")


def test_hidden_edits_keep_copy_0912():
    """metis-0912, Д6: правка под assume-unchanged или skip-worktree в status не видна — копия остаётся, причина названа.
    skip-worktree без файла (sparse checkout) не мешает; сбой git ls-files — копия на месте."""
    e, folder, g = repo()
    root = os.path.realpath(folder)
    for flag in ("--assume-unchanged", "--skip-worktree"):
        wt = copy(folder, g, "w" + flag[1:])
        g("update-index", flag, "base.txt", cwd=wt)
        open(os.path.join(wt, "base.txt"), "w").write("скрытая правка\n")
        age(wt, 3600)
        r = e.run("wt", "done", wt, t=T0)
        check(r.returncode == 1 and "base.txt" in r.stderr and os.path.isfile(os.path.join(wt, "base.txt")),
              f"0912: {flag}: копия со скрытой правкой: {r.returncode} {r.stdout!r} {r.stderr[-300:]!r}")
    sparse = copy(folder, g, "w-sparse")
    g("update-index", "--skip-worktree", "base.txt", cwd=sparse)
    os.remove(os.path.join(sparse, "base.txt"))
    age(sparse, 3600)
    r = e.run("wt", "done", sparse, t=T0)
    check(r.returncode == 0 and not os.path.exists(sparse), f"0912: sparse: {r.stdout!r} {r.stderr[-300:]!r}")
    broken = copy(folder, g, "w-noindex")
    with in_process(e) as watch:
        orig = watch._git_bytes
        watch._git_bytes = lambda *a, **k: (subprocess.CompletedProcess(a, 128, b"", b"") if "ls-files" in a and "-v" in a
                                            else orig(*a, **k))
        ok, why = watch.wt_save(broken, watch.wt_env(root, broken), clean=True)
        check(not ok and "ls-files" in str(why), f"0912: сбой ls-files, а копия «сохранена»: {ok} {why}")


@contextlib.contextmanager
def storm(n):
    """lib/wt_storm.py в процессе над репозиторием с n папками копий: run(t, раз) — проход; marks — стоящие тревоги, said —
    строки, calls — вызовы du, size["mb"] — его ответ."""
    import types
    e, folder, _g = repo()
    root = os.path.realpath(folder)
    base = os.path.join(root, ".claude", "worktrees")
    for i in range(n):
        os.makedirs(os.path.join(base, f"c{i:02d}"))
    os.makedirs(e.st(), exist_ok=True)
    x = types.SimpleNamespace(e=e, root=root, base=base, marks={}, said=[], calls=[], size={"mb": 1})

    def alert_once(key, value, text, who):
        if x.marks.get(key) != value:
            x.marks[key] = value
            x.said.append(text)

    def du(p):
        x.calls.append(p)
        return x.size["mb"]

    with in_process(e) as watch:
        x.ST = watch.ST
        core = types.SimpleNamespace(path=lambda *a: e.st(*a), read_json=watch.P.read_json, tilde=str,
                                     write_json=lambda p, d: json.dump(d, open(p, "w")), alert_once=alert_once,
                                     clear_once=lambda k: x.marks.pop(k, None))

        def run(t, times=1):
            for _ in range(times):
                x.ST.check(core, [root, root], du, t)

        x.run = run
        yield x


def test_storm_count_0619():
    """metis-0619: 20 копий и ссылка — тихо, 21 — одна строка на состояние, снова 20 — снята; за проход не больше одного
    du, каждая копия — раз в срок. Нет папки копий — ноль, нечитаемая — «не знаю»."""
    with storm(20) as x:
        os.symlink(x.e.tmp, os.path.join(x.base, "link"))
        x.run(T0)
        check(x.said == [] and len(x.calls) == 1, f"0619: 20 копий и ссылка: {x.said}, du {len(x.calls)}")
        os.makedirs(os.path.join(x.base, "c20"))
        x.run(T0, 2)
        check(len(x.said) == 1 and "21 копий" in x.said[0] and f"pantheon wt plan {x.root}" in x.said[0],
              f"0619: 21 копия: {x.said}")
        x.run(T0, 30)
        check(len(x.calls) == 21, f"0619: каждая копия меряется раз в срок: {len(x.calls)}")
        os.rmdir(os.path.join(x.base, "c20"))
        x.run(T0)
        check(x.marks == {}, f"0619: 20 копий — тревога не снята: {x.marks}")
        check(x.ST.copies(x.e.tmp) == [], "0619: без .claude/worktrees копий не ноль")
        os.chmod(x.base, 0)
        try:
            check(os.geteuid() == 0 or x.ST.copies(x.root) is None, "0619: нечитаемая папка копий сочтена пустой")
        finally:
            os.chmod(x.base, 0o755)


def test_storm_size_0619():
    """metis-0619: копии больше 10 ГБ — одна строка; сбой du и нечитаемая папка копий её не снимают и замеров не стирают;
    все копии измерены и сумма в норме — снята."""
    with storm(20) as x:
        x.size["mb"] = 1
        x.run(T0, 20)
        check(x.said == [], f"0619: 20 МБ — тревога: {x.said}")
        x.size["mb"] = 600
        late = T0 + x.ST.REMEASURE
        x.run(late, 30)
        check(len(x.said) == 1 and "10.5 ГБ" in x.said[0], f"0619: объём (18 копий по 600 МБ и две по 1): {x.said}")
        x.size["mb"] = None
        late += x.ST.REMEASURE
        x.run(late, 25)
        check(len(x.marks) == 1, f"0619: сбой du снял тревогу об объёме: {x.marks}")
        real, x.ST.copies = x.ST.copies, lambda r: None
        try:
            x.run(late)
        finally:
            x.ST.copies = real
        check(len(x.marks) == 1 and len(json.load(open(x.e.st("wt-storm.json")))) == 20,
              "0619: нечитаемая папка копий сняла тревогу или стёрла замеры")
        x.size["mb"] = 1
        x.run(late + x.ST.REMEASURE, 25)
        check(x.marks == {}, f"0619: объём в норме, а тревога висит: {x.marks}")


def test_storm_in_watch_0619():
    """metis-0619: проход pantheon watch сам пишет тревогу о 21 копии, повтор — без новой строки, копии целы."""
    e, folder, _g = repo()
    base = os.path.join(os.path.realpath(folder), ".claude", "worktrees")
    for i in range(21):
        os.makedirs(os.path.join(base, f"c{i:02d}"))
    for _ in range(2):
        e.run("watch", t=T0)
    said = [ln for ln in e.alerts().splitlines() if "разрастаются: 21 копий" in ln]
    check(len(said) == 1 and len(os.listdir(base)) == 21, f"0619: тревога прохода: {said}")
    check(os.path.isfile(e.st("wt-storm.json")), "0619: проход не записал замер объёма")


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in tests:
        try:
            fn()
        except Exception as ex:  # noqa: BLE001
            W.FAILS.append(f"{fn.__name__}: {type(ex).__name__}: {ex}")
            print("ОШИБКА:", fn.__name__, type(ex).__name__, ex)
    print(f"тестов: {len(tests)}, не прошло: {len(W.FAILS)}")
    sys.exit(1 if W.FAILS else 0)
