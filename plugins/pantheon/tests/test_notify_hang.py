#!/usr/bin/env python3
"""Зависший terminal-notifier или osascript не обрывает вызывающего (metis-0709): notify() ловит TimeoutExpired.

metis-0917: `pantheon notify` возвращает код сбоя доставки (lib/notify_now.py), доставленное учитывает в политике.

Запуск: python3 -I plugins/pantheon/tests/test_notify_hang.py  (код выхода 0 — все прошли)
"""
import atexit
import contextlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _py311 import PY311  # noqa: F401 — модуль pantheon — только на Python 3.11+

_ROOT = tempfile.mkdtemp(prefix="nhang-root-")
os.environ["TMPDIR"] = _ROOT
atexit.register(shutil.rmtree, _ROOT, True)
tmp = os.path.realpath(tempfile.mkdtemp(prefix="nhang-test-"))
os.environ.update(HOME=tmp, PANTHEON_HOME=os.path.join(tmp, "p"), PANTHEON_STATE=os.path.join(tmp, "s"),
                  PANTHEON_VIEW=os.path.join(tmp, "v"))
for k in ("PANTHEON_NOTIFY_LOG", "PANTHEON_NO_NOTIFY", "PANTHEON_DRYRUN", "PANTHEON_TEST"):
    os.environ.pop(k, None)

LIB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lib", "pantheon.py")
spec = importlib.util.spec_from_file_location("pantheon_nhang", LIB)
P = importlib.util.module_from_spec(spec)
sys.modules["pantheon_nhang"] = P
spec.loader.exec_module(P)

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("ok  " if ok else "FAIL") + " " + name + ("" if ok or not detail else f"  [{detail}]"))


calls = []


def hang(args, **kw):
    calls.append(args[0])
    raise subprocess.TimeoutExpired(args, kw.get("timeout", 0))


P.notify_offscreen = lambda: False  # дойти до настоящей отправки
P._notifier = lambda: "/fake/terminal-notifier"
P.subprocess.run = hang
try:
    P.notify("текст", title="т", group="g")
    check("notifier и osascript зависли: notify() вернулся без исключения", True)
    check("после зависшего notifier пробуется osascript", calls == ["/fake/terminal-notifier", "osascript"], calls)
except subprocess.TimeoutExpired as e:
    check("notifier и osascript зависли: notify() вернулся без исключения", False, repr(e))

calls.clear()
P._notifier = lambda: None
try:
    P.notify("текст")
    check("osascript завис без notifier: без исключения", calls == ["osascript"], calls)
except subprocess.TimeoutExpired as e:
    check("osascript завис без notifier: без исключения", False, repr(e))

# metis-0917: код доставки у команды pantheon notify
LOG, ST = os.path.join(tmp, "s", "notify-log.jsonl"), os.path.join(tmp, "s", "notify.json")


waits = []  # сроки, с которыми звали программы доставки


def cli(answers, notifier="/fake/terminal-notifier", *more):
    """pantheon notify с подменой программ: answers — программа → код, «hang» или «none». → (код, stderr, вызваны)."""
    seen = []

    def fake(args, **kw):
        if args[0] not in ("/fake/terminal-notifier", "osascript"):  # git, sysctl и прочее — не доставка
            return subprocess.CompletedProcess(args, 1, "" if kw.get("text") else b"", "" if kw.get("text") else b"")
        name = os.path.basename(args[0])
        seen.append(name)
        waits.append(kw.get("timeout") or 999)
        ans = answers[name]
        if ans == "hang":
            raise subprocess.TimeoutExpired(args, kw.get("timeout", 0))
        if ans == "none":
            raise FileNotFoundError(2, "No such file or directory", args[0])
        return subprocess.CompletedProcess(args, ans, b"", b"denied" if ans else b"")

    P._notifier = lambda: notifier
    P.subprocess.run = fake
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        code = P.main(["notify", *more, "--title", "т", "--group", "wait-owner-x", "окно ждёт"])
    return code, err.getvalue().strip(), seen


for name, answers, notifier, want, why in (
        ("обе программы зависли", {"terminal-notifier": "hang", "osascript": "hang"}, "/fake/terminal-notifier", 124, "завис"),
        ("osascript отказал", {"terminal-notifier": 3, "osascript": 5}, "/fake/terminal-notifier", 5, "osascript: код 5 denied"),
        ("программы нет", {"osascript": "none"}, None, 127, "FileNotFoundError")):
    code, err, _ = cli(answers, notifier)
    check(f"0917: {name} → код {want} и причина последней строкой", code == want
          and err.splitlines()[-1:] and "не доставлено" in err.splitlines()[-1] and why in err.splitlines()[-1], (code, err))
waits.clear()
code, err, seen = cli({"terminal-notifier": "hang", "osascript": "hang"}, "/fake/terminal-notifier", "--within", "6")
check("0917: --within 6, обе зависли → запасной путь и причина в общем сроке 6 с", code == 124 and len(waits) == 2
      and sum(waits) < 6 and "terminal-notifier: завис" in err and "osascript: завис" in err, (code, err, waits))
check("0917: --within не положительное число → код 2, ничего не отправлено",
      all(cli({}, "/fake/terminal-notifier", "--within", v)[::2] == (2, []) for v in ("0", "-1", "nan", "inf", "x")))
check("0917: недоставленное в журнал политики не пишется", not os.path.exists(LOG))

code, err, seen = cli({"terminal-notifier": 0})
rows = [json.loads(ln) for ln in open(LOG, encoding="utf-8")] if os.path.exists(LOG) else []
check("0917: доставлено → код 0, osascript не нужен", code == 0 and seen == ["terminal-notifier"], (code, err, seen))
check("0917: доставленное — строка журнала с id группы и единица бюджета", [x["id"] for x in rows] == ["wait-owner-x"]
      and json.load(open(ST, encoding="utf-8")).get("used") == 1, (rows, err))
code, err, seen = cli({"terminal-notifier": 3, "osascript": 0})
check("0917: notifier отказал, osascript показал → код 0", code == 0 and seen == ["terminal-notifier", "osascript"],
      (code, err, seen))
P.notify_policy = lambda *a: (_ for _ in ()).throw(ValueError("проба"))
code, err, _ = cli({"terminal-notifier": 0})
check("0917: сбой учёта — код 0 и строка о нём", code == 0 and "не учтено" in err and "проба" in err, (code, err))

print(f"{sum(results)}/{len(results)}")
sys.exit(0 if all(results) else 1)
