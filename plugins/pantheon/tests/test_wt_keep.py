#!/usr/bin/env python3
"""metis-1583: совет тревоги «копия не убрана» (wt_keep.advice, проход `pantheon watch`) и путь со скобками или «:» в
тексте тревоги — Зевсу, а не владельцу (lib/notify.alert_route). Срок и предел архива — в test_wt_archive.py.

Запуск: python3.14 -I plugins/pantheon/tests/test_wt_keep.py  (код выхода 0 — все прошли)
"""
import os
import shlex
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_watch as W  # noqa: E402  — Env, T0, check
import test_wt_cleanup as C  # noqa: E402  — репозиторий с копиями

sys.path.insert(0, os.path.join(W.ROOT, "lib"))
import notify  # noqa: E402
import wt_keep  # noqa: E402

T0, check, DAY = W.T0, W.check, C.DAY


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


def test_advice_checks_patch():
    """Дежурный отказал по длине обхода, а патч копии не сохранит скрытую правку (skip-worktree): `wt done` тоже откажет —
    голую не советуем. Та же копия без пометки — голая команда."""
    e, folder, g = C.repo()
    for name, hide in (("w-hid", True), ("w-seen", False)):
        wt = C.copy(folder, g, name)
        os.makedirs(os.path.join(wt, "logs"))
        for i in range(5001):
            open(os.path.join(wt, "logs", f"{i}.log"), "w").close()
        if hide:
            g("update-index", "--skip-worktree", "base.txt", cwd=wt)
        C.age(wt, 4 * DAY)
    e.run("watch", t=T0)
    for name, bare in (("w-hid", False), ("w-seen", True)):
        text = todo(e, name)
        check(text.startswith("pantheon wt done ") == bare, f"патч: {name}: не тот совет: {text}")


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


def test_route_apostrophe_1591():
    """Апостроф в пути (shlex.quote) — Зевсу, и со скобками тоже; соседний текст не захватывается, слово защиты —
    владельцу."""
    def line(shown, arg):
        return f"копия {shown} (demo-x) не убрана: x — координатору: pantheon wt done {shlex.quote(arg)}"
    for tail in ("/p/it's/.claude/worktrees/w", "/p/My Bob's (old): a/.claude/worktrees/w'2"):
        for text in (line("~" + tail, "/h" + tail), line("/Volumes" + tail, "/Volumes" + tail)):
            check(notify.alert_route(text) == ("zeus", "копия не убрана"), f"апостроф — не Зевсу: {text}")
            for bad in (text + ", и оплатить счёт", text + " 'x'", text.replace("не убрана: x", "не убрана: guard")):
                check(notify.alert_route(bad)[0] == "owner", f"чужой текст ушёл Зевсу: {bad}")
    other = line("~/p/a (old): it's/.claude/worktrees/w", "/h/p/b's/.claude/worktrees/w")
    check(notify.alert_route(other)[0] == "owner", f"другой путь в команде ушёл Зевсу: {other}")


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
