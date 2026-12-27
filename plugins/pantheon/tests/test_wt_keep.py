#!/usr/bin/env python3
"""metis-1583: срок и предел архива уборки копий (lib/wt_keep.sweep), совет тревоги «копия не убрана» (wt_keep.advice,
проход `pantheon watch`) и путь со скобками или «:» в тексте тревоги — Зевсу, а не владельцу (lib/notify.alert_route).

Запуск: python3.14 -I plugins/pantheon/tests/test_wt_keep.py  (код выхода 0 — все прошли)
"""
import os
import shlex
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_watch as W  # noqa: E402  — Env, T0, check
import test_wt_cleanup as C  # noqa: E402  — репозиторий с копиями
from _py311 import mkroot  # noqa: E402

sys.path.insert(0, os.path.join(W.ROOT, "lib"))
import notify  # noqa: E402
import wt_keep  # noqa: E402

T0, check, DAY = W.T0, W.check, C.DAY


def put(root, sub, name, days, size=10):
    """Файл архива возрастом days дней; большой — разреженный, места на диске не берёт."""
    d = os.path.join(root, sub)
    os.makedirs(d, exist_ok=True)
    p = os.path.join(d, name)
    with open(p, "wb") as fh:
        fh.truncate(size)
    os.utime(p, (T0 - days * DAY, T0 - days * DAY))
    return p


def swept(root):
    said = []
    wt_keep.sweep(root, T0, os.path.dirname(root), lambda key, value, text, who: said.append((key, text)))
    return said


def archive(name):
    return os.path.join(os.path.realpath(mkroot(name)), "wt-archive")


def test_old_removed_by_age():
    """Старше KEEP_DAYS — удалено и названо строкой; свежее, журнал дня, чужие файлы и ссылки — целы."""
    root = archive("keep-age-")
    old = [put(root, "patches", "a.patch", 31), put(root, "untracked", "a.tar.gz", 40)]
    new = put(root, "patches", "b.patch", 29)
    log = put(root, "", "removed-2026-01-01.txt", 400)
    outside = put(os.path.dirname(root), "чужое", "x", 400)
    os.symlink(outside, os.path.join(root, "patches", "link.patch"))
    said = swept(root)
    check(not any(os.path.exists(p) for p in old), "срок: старый архив цел")
    check(all(os.path.exists(p) for p in (new, log, outside)), "срок: удалено лишнее")
    check(os.path.islink(os.path.join(root, "patches", "link.patch")), "срок: ссылка удалена")
    check(len(said) == 1 and "убрано старше 30 дн. — 2" in said[0][1], f"срок: нет строки: {said}")
    check(notify.alert_route(said[0][1])[0] == "journal", f"срок: строка уборки архива не в журнал: {said}")


def test_symlinked_dirs_untouched():
    """Папка архива или patches — ссылка на чужое: ничего не удаляется."""
    root = archive("keep-link-")
    other = os.path.join(os.path.dirname(root), "other")
    victim = put(other, "patches", "v.patch", 400)
    os.makedirs(root)
    os.symlink(os.path.join(other, "patches"), os.path.join(root, "patches"))
    swept(root)
    check(os.path.exists(victim), "ссылка patches: удалён чужой файл")
    os.symlink(other, root + "-l")
    swept(root + "-l")
    check(os.path.exists(victim), "ссылка на архив: удалён чужой файл")


def test_cap_removes_oldest():
    """Сверх MAX_MB — уходят самые старые до предела, моложе суток остаются; что убрано — строкой."""
    root = archive("keep-cap-")
    four = 4 * 1024 ** 3
    a = put(root, "untracked", "a.tar.gz", 5, four)
    b = put(root, "untracked", "b.tar.gz", 3, four)
    c = put(root, "untracked", "c.tar.gz", 2, four)
    said = swept(root)
    check(not os.path.exists(a) and os.path.exists(b) and os.path.exists(c), "предел: убран не только самый старый")
    check(len(said) == 1 and "сверх предела 10240 МБ — 1" in said[0][1], f"предел: нет строки: {said}")


def test_cap_keeps_fresh_and_says():
    """Всё моложе суток, а места сверх предела — ничего не удаляется, строка просит координатора."""
    root = archive("keep-fresh-")
    files = [put(root, "untracked", f"{n}.tar.gz", 0.5, 6 * 1024 ** 3) for n in "ab"]
    said = swept(root)
    check(all(os.path.exists(p) for p in files), "предел: удалён архив моложе суток")
    check(len(said) == 1 and said[0][0] == "watch-wt-archive-over", f"предел: нет строки о превышении: {said}")
    check(said and notify.alert_route(said[0][1])[0] == "zeus", f"предел: превышение не Зевсу: {said}")


def test_unreadable_and_undeletable():
    """Папка архива не читается — строка Зевсу, не исключение; файл не удаляется — остаётся в счёте предела."""
    root = archive("keep-ro-")
    d = os.path.dirname(put(root, "untracked", "a.tar.gz", 40, 11 * 1024 ** 3))
    for mode, key in ((0o000, "watch-wt-archive-read"), (0o500, "watch-wt-archive-over")):
        os.chmod(d, mode)
        try:
            said = swept(root)
        finally:
            os.chmod(d, 0o700)
        check([k for k, _ in said] == [key], f"права {mode:o}: не та строка: {said}")
        check(said and notify.alert_route(said[0][1])[0] == "zeus", f"права {mode:o}: не Зевсу: {said}")
        check(os.path.exists(os.path.join(d, "a.tar.gz")), f"права {mode:o}: файл пропал")


def test_pass_sweeps_archive():
    """Проход дежурного убирает старый архив."""
    e, _, _ = C.repo()
    p = put(e.st("wt-archive"), "patches", "old.patch", 31)
    e.run("watch", t=T0)
    check(not os.path.exists(p), "проход: старый архив цел")


def todo(e, name):
    lines = [ln for ln in e.alerts().splitlines() if f"{name} (g-dir) не убрана" in ln]
    check(len(lines) == 1, f"нет одной тревоги о {name}: {e.alerts()[-400:]}")
    return lines[0].split("координатору: ", 1)[1] if lines else ""


def test_advice_when_done_refuses():
    """Отказ не от пределов дежурного (чужой lock, конфигурация git): тревога не советует голую `wt done` — сначала что
    устранить; с lock — командой unlock, и после неё `wt done` из той же строки убирает копию."""
    e, folder, g = C.repo()
    wt = C.copy(folder, g, "w-lock")
    g("worktree", "lock", "--reason", "hold", wt)
    C.age(wt, 4 * DAY)
    e.run("watch", t=T0)
    text = todo(e, "w-lock")
    check(text.startswith("wt done сейчас откажет — сначала ") and "worktree unlock" in text, f"lock: совет: {text}")
    cmd = shlex.split(text.split("не нужен — ", 1)[-1].split(", затем ", 1)[0])
    check(cmd[:1] == ["git"] and g(*cmd[1:]).returncode == 0, f"lock: команда unlock не прошла: {cmd}")
    r = e.run("wt", "done", shlex.split(text.split("затем pantheon wt done ", 1)[-1])[0], t=T0)
    check(r.returncode == 0 and not os.path.exists(wt), f"lock: после unlock не убрана: {r.stderr!r}")


def test_advice_passes_only_for_daemon_limits():
    """wt_keep.advice: голая команда — только отказ дежурного по пределу, при котором `wt done` проходит; отказ самой
    `wt done` и отказ по другой причине — нет."""
    bare = "pantheon wt done X"
    limit = "неотслеживаемых и игнорируемых файлов больше 2000 — архив не собираю"
    for reason in (limit, "неотслеживаемого и игнорируемого 300 МБ — больше предела 200 МБ",
                   "в ней обход длиннее лимита (5 / 9 записей)"):
        check(wt_keep.advice(reason, False, lambda: True, "/r", "/w", "X") == bare, f"предел: {reason}")
    for reason, req, ok in ((limit, False, False), (limit, True, True), ("git status не прошёл", False, True)):
        got = wt_keep.advice(reason, req, lambda ok=ok: ok, "/r", "/w", "X")
        check(got.startswith("wt done сейчас откажет") and got.endswith("затем " + bare), f"{reason} {req}: {got}")


def test_route_brackets_and_colon():
    """Путь со скобками или «:» — Зевсу; соседний текст в такой путь не захватывается."""
    def line(shown, arg, name="demo-x"):
        return f"копия {shown} ({name}) не убрана: x — координатору: pantheon wt done {shlex.quote(arg)}"
    tail = "/My Project (old): a/.claude/worktrees/w"
    for text in (line("~/p" + tail, "/h/p" + tail), line("/Volumes" + tail, "/Volumes" + tail),
                 line("~/p" + tail, "/h/p" + tail).replace("координатору: ", "координатору: wt done сейчас откажет — "
                                                           "сначала устранить причину, затем ")):
        check(notify.alert_route(text) == ("zeus", "копия не убрана"), f"скобки и «:» — не Зевсу: {text}")
    for text in (line("~/p/a упала: ~/p" + tail, "/h/p" + tail),
                 line("~/p/a (demo-y) пропала, ~/p" + tail, "/h/p" + tail),
                 line("~/p" + tail, "/h/p" + tail) + ", и оплатить счёт"):
        check(notify.alert_route(text)[0] == "owner", f"чужой текст ушёл Зевсу: {text}")


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    passed = 0
    for fn in tests:
        before = len(W.FAILS)
        try:
            fn()
        except Exception as ex:  # noqa: BLE001
            W.FAILS.append(f"{fn.__name__}: {type(ex).__name__}: {ex}")
            print("ОШИБКА:", fn.__name__, type(ex).__name__, ex)
        passed += len(W.FAILS) == before
    print(f"{passed}/{len(tests)} прошли")
    sys.exit(1 if W.FAILS else 0)
