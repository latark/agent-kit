#!/usr/bin/env python3
"""brew install/upgrade по «да» владельца без команды в терминал (metis-1054, lib/brew_req.py).

Запуск: python3 -I plugins/pantheon/tests/test_brew_req.py  (код выхода 0 — все прошли)
Временный HOME и STATE; brew подменён скриптом, тревоги — списком. Проверяет:
  [имя]     флаги, пути, URL, чужой tap, --HEAD, --build-from-source, лишние слова — отказ, заявки нет;
  [без да]  заявка без ответа не исполняется; «нет» — снята; «да» на чужой текст — не исполняется;
  [да]      «да» в окне вопросов — brew вызван по абсолютному пути с нужными аргументами, итог в status и журнале;
  [повтор]  одно «да» — одно исполнение; сбой brew — failed с кодом; из окна Claude Code проход отказывает;
  [прерван] проход убит во время brew: status показывает заявку, следующий проход пишет failed, brew не повторяет.
"""
import atexit
import contextlib
import io
import json
import os
import shutil
import stat
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN = os.path.dirname(HERE)
sys.path.insert(0, HERE)
from _py311 import mkroot  # noqa: E402

_ROOT = os.path.realpath(mkroot("brew-req-"))
atexit.register(shutil.rmtree, _ROOT, True)
HOME = os.path.join(_ROOT, "home")
STATE = os.path.join(HOME, ".local", "state", "pantheon")
os.makedirs(STATE)
os.makedirs(os.path.join(HOME, "ai", "pantheon"))
for k in [k for k in os.environ if k.startswith(("PANTHEON_", "GIT_", "CLAUDE", "XDG_"))]:
    os.environ.pop(k)
BASE_ENV = {"PANTHEON_STATE": STATE, "PANTHEON_HOME": os.path.join(HOME, "ai", "pantheon"), "PANTHEON_NO_NOTIFY": "1",
            "PANTHEON_TEST": "1"}
os.environ.update(dict(BASE_ENV, HOME=HOME))
sys.path.insert(0, os.path.join(PLUGIN, "lib"))
import pantheon as P  # noqa: E402

B = P.brew_req_mod()
M = P.merge_mod()
M.TEST = {"env": BASE_ENV}
CACHES = os.path.join(HOME, "Library", "Caches", "pantheon-sandbox")
WIN = "metis-pantheon"
FAKE = os.path.join(_ROOT, "fakebrew")
CALLS = os.path.join(_ROOT, "calls.log")
ALERTS = []
P.alert_once = lambda key, value, text, *a, **kw: ALERTS.append((key, value, text))
FAILS = []


TOTAL = [0]


def check(name, cond, extra=""):
    TOTAL[0] += 1
    print(("ok   " if cond else "FAIL ") + name + ("" if cond else f"  [{str(extra)[-800:]}]"))
    if not cond:
        FAILS.append(name)


def quiet(fn, *a):
    out, errb = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(errb):
        rc = fn(*a)
    return rc, out.getvalue(), errb.getvalue()


def fake_brew(code=0):
    with open(FAKE, "w") as fh:
        fh.write(f'#!/bin/sh\necho "$0 $@" >> "{CALLS}"\necho brew-out\nexit {code}\n')
    os.chmod(FAKE, 0o755)
    B.BREW = FAKE


def calls():
    return open(CALLS).read().splitlines() if os.path.exists(CALLS) else []


def fresh():
    os.environ.clear()
    os.environ.update(dict(BASE_ENV, HOME=HOME))
    P.HOME, P.STATE = HOME, STATE
    for d in (os.path.join(STATE, "brew-req"), os.path.join(STATE, "owner-log"), os.path.join(STATE, "logs"), CACHES):
        shutil.rmtree(d, ignore_errors=True)
    with contextlib.suppress(OSError):
        os.unlink(CALLS)
    ALERTS.clear()
    fake_brew(0)


def request(*args, task="metis-1054", why="нужен для сборки"):
    os.makedirs(os.path.join(CACHES, WIN, "tmp"), exist_ok=True)
    os.environ["PANTHEON_TMP"] = os.path.join(CACHES, WIN, "tmp")
    os.environ["PANTHEON_ROLE"] = "dev-sonnet"
    try:
        return quiet(B.main, ["request", *args, "--task", task, "--why", why])
    finally:
        os.environ.pop("PANTHEON_TMP", None)
        os.environ.pop("PANTHEON_ROLE", None)


def reqs():
    d = os.path.join(CACHES, WIN, "brew-req")
    names = sorted(n for n in os.listdir(d) if n.endswith(".req.json")) if os.path.isdir(d) else []
    return [json.load(open(os.path.join(d, n))) for n in names]


def answer(q, a, head="окно вопросов"):
    os.makedirs(os.path.join(STATE, "owner-log"), exist_ok=True)
    when = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime())
    with open(os.path.join(STATE, "owner-log", "zeus.md"), "a", encoding="utf-8") as fh:
        fh.write(f"\n## {when} · {head}\nвопрос: {q}\nответ: {a}\n")


def run():
    rc = quiet(B.main, ["run"])
    os.environ.clear()
    os.environ.update(dict(BASE_ENV, HOME=HOME))
    return rc


def status(rid):
    return quiet(B.main, ["status", rid])[1]


def result(req):
    p = os.path.join(CACHES, WIN, "brew-req", f"{req['id']}.result.json")
    return json.load(open(p)) if os.path.exists(p) else {}


def journal():
    p = os.path.join(STATE, "logs", "brew-req.jsonl")
    return [json.loads(ln) for ln in open(p).read().splitlines()] if os.path.exists(p) else []


# --- [имя] --------------------------------------------------------------------------------------------------------
fresh()
BAD = [("install", "evil.rb"), ("install", "x.JSON"), ("install", "--HEAD"), ("install", "-f"), ("install", "../x"), ("install", "/usr/bin/x"),
       ("install", "https://evil.example/x.rb"), ("install", "evil/tap/x"), ("install", "jq;ls"), ("install", "a b"),
       ("install", "$(id)"), ("install", "homebrew/core/../x"), ("install", ""), ("uninstall", "jq"),
       ("reinstall", "jq"), ("install", "jq", "extra"), ("install", "--build-from-source"), ("install",)]
for a in BAD:
    rc, out, errs = request(*a)
    check(f"отказ: {a}", rc != 0 and not os.path.isdir(os.path.join(CACHES, WIN, "brew-req")) and not reqs(), (rc, out, errs))
for flag in ("--HEAD", "--build-from-source", "--force"):
    rc, out, errs = request("install", "jq", flag)
    check(f"отказ: флаг {flag} после имени", rc != 0 and "не принимается" in errs and not reqs(), (rc, errs))
rc, out, errs = request("install", "jq", why="x" * 400)
check("отказ: длинный --why", rc != 0 and not reqs(), (rc, errs))
rc, out, errs = quiet(B.main, ["request", "install", "jq", "--why", "z"])
check("отказ: нет --task", rc != 0 and not reqs(), (rc, errs))
for ok in ("jq", "python@3.13", "gcc", "libstdc++", "homebrew/core/jq", "node@20", "c-ares", "g++"):
    fresh()
    rc, out, errs = request("install", ok)
    check(f"годится: {ok}", rc == 0 and len(reqs()) == 1, (rc, errs))
fresh()
rc, out, errs = request("upgrade", "iterm2", "--cask")
check("cask: годится", rc == 0 and reqs()[0]["cask"] is True and reqs()[0]["verb"] == "upgrade", (rc, errs))
check("brew не вызывался при заявке", calls() == [])

# --- строка вопроса ------------------------------------------------------------------------------------------------
fresh()
rc, out, _ = request("install", "jq")
req = reqs()[0]
check("metis-1704: вывод называет окно Зевса",
      "ответ засчитывается только в окне Зевса; в своём окне владельца не спрашивай — передай вопрос Зевсу (SendMessage)" in out, out)
check("вывод: id и строка вопроса дословно", f"[{req['id']}] Выполнить brew install jq (задача metis-1054)?" in out
      and "Пояснение роли: нужен для сборки" in out and "Итог — pantheon brew status" in out, out)

# --- [без да] ------------------------------------------------------------------------------------------------------
run()
check("без ответа не исполняется, заявка ждёт", calls() == [] and len(reqs()) == 1 and not journal())
check("status: ждёт «да»", "ждёт «да»" in status(req["id"]), status(req["id"]))
answer(B.question(req), "Б — Нет")
run()
check("«нет» — не исполнено, declined", calls() == [] and result(req).get("state") == "declined" and not reqs(),
      result(req))
fresh()
request("install", "jq")
req = reqs()[0]
answer(f"[{req['id']}] Выполнить brew install wget (задача metis-1054)?", "А — Да, выполнить")
run()
check("п. 1.3: «да» по [id] на другой текст — исполнена команда заявки, а не вопроса",
      calls() == [f"{FAKE} install jq"], (calls(), result(req)))
fresh()
request("install", "jq")
req = reqs()[0]
answer(B.question(req), "А — Да, выполнить", head="доска")
run()
check("«да» не у Зевса — не исполнено", calls() == [] and len(reqs()) == 1)

# --- [да] ----------------------------------------------------------------------------------------------------------
fresh()
request("install", "jq")
req = reqs()[0]
answer(B.question(req, plain=True), "А — Да, выполнить")
rc, _, errs = run()
check("«да» — brew вызван по абсолютному пути с install jq", calls() == [f"{FAKE} install jq"], (calls(), errs))
res = result(req)
check("итог done в результате, журнале и status", res.get("state") == "done" and journal()[-1]["state"] == "done"
      and journal()[-1]["id"] == req["id"] and "done" in status(req["id"]), (res, journal()))
check("лог brew в STATE", os.path.exists(os.path.join(STATE, "logs", "brew-req", f"{req['id']}.log"))
      and "brew-out" in open(os.path.join(STATE, "logs", "brew-req", f"{req['id']}.log")).read())
check("заявка снята", not reqs())
check("стойкость: права лога 600", stat.S_IMODE(os.stat(os.path.join(STATE, "logs", "brew-req", f"{req['id']}.log")).st_mode) == 0o600)
# md-вариант вопроса (ответ в чате) тоже принимается; cask+upgrade
fresh()
request("upgrade", "iterm2", "--cask", why="обновить `iterm`")
req = reqs()[0]
answer(B.question(req), "А — Да, выполнить", head="ответ в чате")
run()
check("«да» в чате (md) — cask upgrade", calls() == [f"{FAKE} upgrade --cask iterm2"], (calls(), result(req)))

# п. 1.3 плана трения (решение владельца 13.12): «да» засчитывается по [id], текст вопроса не сверяется — команда
# берётся из заявки. Пересказ Зевса и plain-вариант с Markdown исполняются; «нет» на пересказ — нет
fresh()
request("install", "jq", why="см. [ссылку](http://x) **жирно**")
req = reqs()[0]
answer(B.question(req, plain=True), "А — Да, выполнить")
run()
check("п. 1.3: plain с Markdown — исполнено по [id]", calls() == [f"{FAKE} install jq"], (calls(), result(req)))
fresh()
request("install", "jq")
req = reqs()[0]
answer(f"[{req['id']}] Поставить jq через brew?", "А — Да, выполнить")
run()
check("п. 1.3: «да» на пересказ с [id] — исполнено", calls() == [f"{FAKE} install jq"], (calls(), result(req)))
# PR #622, проверка безопасности: файл заявки в кэше окна роли — подмена команды после «да» не исполняется
fresh()
request("install", "jq")
req = reqs()[0]
answer(f"[{req['id']}] Поставить jq через brew?", "А — Да, выполнить")
rp = os.path.join(CACHES, WIN, "brew-req", f"{req['id']}.req.json")
with open(rp, "w", encoding="utf-8") as fh:
    json.dump(dict(req, name="wget"), fh)
run()
check("622: заявка, переписанная после «да», — не исполнена", calls() == [], (calls(), result(req)))
fresh()
request("install", "jq")
req = reqs()[0]
answer(f"[{req['id']}] Поставить jq через brew?", "Б — Нет")
run()
check("п. 1.3: «нет» на пересказ — отклонено", calls() == [] and result(req).get("state") == "declined",
      (calls(), result(req)))

# --- [повтор] и сбой -----------------------------------------------------------------------------------------------
fresh()
request("upgrade", "jq")
req = reqs()[0]
saved = json.dumps(req)
answer(B.question(req, plain=True), "А — Да, выполнить")
run()
d = os.path.join(CACHES, WIN, "brew-req")
open(os.path.join(d, f"{req['id']}.req.json"), "w").write(saved)   # та же заявка положена снова
run()
check("одно «да» — одно исполнение", len(calls()) == 1 and not reqs(), calls())
fresh()
fake_brew(3)
request("install", "jq")
req = reqs()[0]
answer(B.question(req, plain=True), "А — Да, выполнить")
run()
check("сбой brew — failed с кодом 3, итог виден", result(req).get("state") == "failed" and "код 3" in result(req)["note"]
      and journal()[-1]["code"] == 3, result(req))
fresh()
B.BREW = os.path.join(_ROOT, "нет-такого")
request("install", "jq")
req = reqs()[0]
answer(B.question(req, plain=True), "А — Да, выполнить")
run()
check("brew не найден — failed, не падение прохода", result(req).get("state") == "failed", (result(req), ALERTS))
fresh()
os.environ["CLAUDECODE"] = "1"
rc, _, errs = quiet(B.main, ["run"])
check("из окна Claude Code проход отказывает кодом 2", rc == 2 and "только плановый проход" in errs, (rc, errs))
os.environ.pop("CLAUDECODE", None)
# --- [прерван] проход убит во время brew: остался .req.json.taken (metis-1552) ---------------------------------------
fresh()
request("install", "jq")
req = reqs()[0]
answer(B.question(req, plain=True), "А — Да, выполнить")
rp = os.path.join(CACHES, WIN, "brew-req", f"{req['id']}.req.json")
os.rename(rp, rp + ".taken")
_, shown, _ = quiet(B.main, ["status", req["id"]])
check("1552: взятая заявка видна в status", req["id"] in shown and "выполняется" in shown and "install jq" in shown, shown)
check("1552: взятая заявка будит проход", B.pending() is True)
run()
check("1552: прерванный brew не повторён, итог failed", calls() == [] and result(req).get("state") == "failed"
      and "прерван" in result(req)["note"] and not os.path.exists(rp + ".taken"), (calls(), result(req)))
_, shown, _ = quiet(B.main, ["status", req["id"]])
check("1552: итог прерванной — в status одной строкой", shown.count(req["id"]) >= 1 and "failed" in shown
      and "выполняется" not in shown, shown)
n = len(journal())
with open(rp + ".taken", "w", encoding="utf-8") as fh:   # убит уже после записи итога
    json.dump(req, fh)
_, shown, _ = quiet(B.main, ["status", req["id"]])
check("1552: итог есть — взятая не дублирует строку", "выполняется" not in shown and "failed" in shown, shown)
run()
check("1552: итог уже есть — второй не пишется, файл убран", len(journal()) == n and not os.path.exists(rp + ".taken"),
      journal()[-2:])
with open(rp + ".taken", "w", encoding="utf-8") as fh:
    fh.write("{")
run()
check("1552: кривой взятый файл убран, brew нет", calls() == [] and not os.path.exists(rp + ".taken"), calls())
fresh()
check("pending: пусто → False, заявка → True", B.pending() is False and (request("install", "jq") and B.pending() is True))

# metis-1520: подмена любого поля заявки (всё, что входит в номер) делает её невалидной
fresh()
request("install", "jq")
req = reqs()[0]
other = {"verb": "upgrade", "name": "wget", "cask": True, "task": "metis-9999", "why": "другое", "role": "x",
         "nonce": "0" * 16}
name = f"{req['id']}.req.json"
check("1520: заявка сама по себе годится", B.valid(req, name), req)
for key in sorted(set(req) - {"id", "created"}):
    check(f"1520: подмена поля {key} — невалидна", key in other and not B.valid(dict(req, **{key: other[key]}), name), req)

print(f"\n{'FAIL: ' + ', '.join(FAILS) if FAILS else 'всё прошло'}")
print(f"{TOTAL[0] - len(FAILS)}/{TOTAL[0]} прошли")
sys.stdout.flush()
os._exit(1 if FAILS else 0)
