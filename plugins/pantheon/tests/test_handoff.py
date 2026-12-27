#!/usr/bin/env python3
"""Отказ роли → тот, кто умеет; Touch ID на одно показанное действие (metis-0832, 0775; lib/handoff.py, hooks/refusal.py).

Запуск: python3 -I plugins/pantheon/tests/test_handoff.py  (код выхода 0 — все прошли)
Временный HOME, PANTHEON_STATE; окно Touch ID (handoff.ask), исполнитель демона CDP и простой владельца подменены —
настоящих окон, пальца и демонов тест не трогает. Проверяет по пунктам «Готово, когда»:
  [маршрут]  подсказка на отказ: браузер → Харон, окна и процессы → Гестия, порт и сокет → outside, Telegram → read,
             белый список → Touch ID, прочее → «да» через Зевса; в каждой подсказке — запрет давать владельцу команду;
  [N1–N6]    где Touch ID не действует (перечень — README guard): оплата, важная форма, удаление пачки, правка защит,
             то, что окно не покажет целиком, вид вне белого списка;
  [окно]     текст окна — из живых фактов; палец разрешает одно действие один раз; любая правка заявки или фактов
             после пальца — снято без действия; отказ, время вышло, окно не показать, владелец не у Mac;
  [0775]     белый список вживую на временном git: удалить worktree без своего (грязная, неотправленная, основная копия
             — отказ), deploy.sh (правка скрипта после заявки — снято);
  [хук]      PostToolUseFailure, PermissionDenied → отметка → PostToolBatch (своя сессия и агент, один раз), оболочка
             hooks.json не запускает python без отметки;
  [журнал]   три типовых отказа → строка «Отказы за сутки» доски (boardtext);
  [только да] шаблоны ролей и hq не велят владельцу «выполнить в терминале» и включают раздел handoff.
"""
import atexit
import contextlib
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN = os.path.dirname(HERE)
REPO = os.path.dirname(os.path.dirname(PLUGIN))
sys.path.insert(0, HERE)
from _py311 import PY311, mkroot  # noqa: E402

_ROOT = os.path.realpath(mkroot("handoff-"))
atexit.register(shutil.rmtree, _ROOT, True)
HOME = os.path.join(_ROOT, "home")
STATE = os.path.join(HOME, ".local", "state", "pantheon")
os.makedirs(STATE)
os.makedirs(os.path.join(HOME, "ai", "pantheon"))
os.makedirs(os.path.join(HOME, "projects"))
for k in [k for k in os.environ if k.startswith(("PANTHEON_", "GIT_", "CLAUDE", "XDG_"))]:
    os.environ.pop(k)
os.environ.update({"HOME": HOME, "PANTHEON_STATE": STATE, "PANTHEON_HOME": os.path.join(HOME, "ai", "pantheon"),
                   "PANTHEON_NO_NOTIFY": "1", "PANTHEON_TEST": "1"})
sys.path.insert(0, os.path.join(PLUGIN, "lib"))
import pantheon as P  # noqa: E402
import boardtext  # noqa: E402

H = P.handoff_mod()
HOOK = os.path.join(PLUGIN, "hooks", "refusal.py")
CACHES = os.path.join(HOME, "Library", "Caches", "pantheon-sandbox")

FAILS, TOTAL = [], [0]


def check(name, cond, extra=""):
    TOTAL[0] += 1
    print(("ok   " if cond else "FAIL ") + name + ("" if cond else f"  [{str(extra)[-800:]}]"))
    if not cond:
        FAILS.append(name)


# --- подмены: окно Touch ID, исполнитель демона, простой, тревоги --------------------------------------------------
ASKED, ALERTS, CDP_RUNS = [], [], []
ANSWER = {"code": 0, "during": None}


def fake_ask(text):
    ASKED.append(text)
    if ANSWER["during"]:
        ANSWER["during"]()
    return ANSWER["code"]


def fake_cdp(req, facts):
    CDP_RUNS.append((req["id"], facts["browser"]))
    return f"демон {facts['browser']} перезапущен (тест)"


H.ask = fake_ask
H.EXEC["cdp-restart"] = fake_cdp
IDLE = [0.0]
P.idle_sec = lambda: IDLE[0]
P.alert_once = lambda key, value, text, *a, **kw: ALERTS.append((key, value, text))


def reset(code=0, during=None):
    ASKED.clear()
    CDP_RUNS.clear()
    ALERTS.clear()
    ANSWER.update(code=code, during=during)
    IDLE[0] = 0.0


def quiet(fn, *a):
    out, errb = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(errb):
        rc = fn(*a)
    return rc, out.getvalue(), errb.getvalue()


@contextlib.contextmanager
def env(**kw):
    old = {k: os.environ.get(k) for k in kw}
    for k, v in kw.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v
    try:
        yield
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def window(name):
    """Окно роли name: PANTHEON_TMP в кэше песочницы, заявки — в его handoff/."""
    tmp = os.path.join(CACHES, name, "tmp")
    os.makedirs(tmp, exist_ok=True)
    return env(PANTHEON_TMP=tmp, PANTHEON_ROLE="dev-opus")


def qdir(name=None):
    return os.path.join(CACHES, name, "handoff") if name else os.path.join(STATE, "handoff", "queue")


def reqs(d):
    return sorted(n for n in os.listdir(d) if n.endswith(".req.json")) if os.path.isdir(d) else []


def result(d, rid):
    with open(os.path.join(d, f"{rid}.result.json"), encoding="utf-8") as fh:
        return json.load(fh)


def touch(*args, win=None):
    """pantheon handoff touch … → (код, id заявки или None, stdout+stderr)."""
    ctx = window(win) if win else env(PANTHEON_TMP=None, PANTHEON_ROLE=None)
    with ctx:
        rc, out, er = quiet(H.main, ["touch", *args])
    m = re.search(r"заявка (\d{8}-\d{6}-[0-9a-f]{6})", out)
    return rc, (m.group(1) if m else None), out + er


def run():
    with env(CLAUDECODE=None, CLAUDE_CODE_ENTRYPOINT=None, PANTHEON_TMP=None):
        return quiet(H.cmd_run)[0]


def log_lines():
    return H.read_log()


def clear_log():
    with contextlib.suppress(OSError):
        os.unlink(H.log_path())


# ===================================================================================================================
# [маршрут] подсказка на отказ: кто умеет
# ===================================================================================================================
ROUTE_CASES = [
    ("Bash curl -s 127.0.0.1:9333/health Operation not permitted", "browser", "Харон"),
    ("Bash curl 127.0.0.1:9334/open — открыть avito в Chrome", "browser", "Харон"),
    ("Bash launchctl kickstart gui/501/com.pantheon.tick — denied", "hestia", "Гестия"),
    ("Bash osascript -e 'tell application \"iTerm\"'", "hestia", "Гестия"),
    ("Bash pnpm dev listen EPERM: operation not permitted 127.0.0.1:3000", "outside", "outside"),
    ("Bash pytest tests/ — Error: listen EADDRINUSE", "outside", "outside"),
    ("Bash python3 ~/projects/other/tg-read/tg_read.py chats — command not found", "telegram", "read"),
    ("Bash git worktree remove ../agent-x", "touch", "Touch ID"),
    ("Bash ./deploy.sh", "touch", "Touch ID"),
    ("перезапуск демона CDP comet", "touch", "Touch ID"),
    ("Bash brew install jq — classifier: Software installation", "ask", "«да»"),
    ("открыть страницу оплаты и ввести номер карты", "payment", "владелец руками"),
    ("заполнить форму входа и ввести код из СМС", "important-form", "владелец руками"),
    ("Edit ~/.claude/settings.json — protect-config", "guard", "шлюз"),
    ("Edit plugins/guard/lib/guard_rules.py", "guard", "шлюз"),
    ("Edit tg_secret.py", "guard", "шлюз"),
    ("Bash rm -rf ~/projects/a ~/projects/b", "batch-delete", "«да»"),
    ("Bash rm ~/projects/old/*.log", "batch-delete", "«да»"),
    ("Bash find . -name '*.tmp' -delete", "batch-delete", "«да»"),
]
for text, key, who in ROUTE_CASES:
    got = H.route(text)
    hint = H.hint(text, "sandbox")
    check(f"маршрут: «{text[:50]}» → {key}", got[0] == key and who in got[1], got)
    check(f"подсказка «{key}»: кому и запрет команды владельцу", who.strip("«»") in hint and H.NO_TERMINAL in hint
          and "песочница" in hint, hint)
check("маршрут: одиночный rm с перенаправлением — не пачка", H.route("Bash rm -f out.txt 2>/dev/null")[0] != "batch-delete",
      H.route("Bash rm -f out.txt 2>/dev/null"))
check("маршрут: один rm одного файла — не пачка", H.route("Bash rm build/out.txt")[0] != "batch-delete",
      H.route("Bash rm build/out.txt"))
check("маршрут: ключи маршрутов = ROUTE_KEYS, «ask» — последний", list(H.ROUTE_KEYS)[-1] == "ask"
      and len(set(H.ROUTE_KEYS)) == len(H.ROUTE_KEYS), H.ROUTE_KEYS)
check("маршрут: Харон и Гестия — карточкой Зевсу, а не напрямую",
      "--owner zeus" in H.route("comet")[3] and "--owner zeus" in H.route("launchctl")[3]
      and "pantheon wake hestia" in H.route("launchctl")[3], H.route("launchctl"))

for text, src in [("sandbox-exec: Operation not permitted", "sandbox"), ("listen EPERM 127.0.0.1", "sandbox"),
                  ("touch: /Users/x/.ssh/a: Read-only file system", "sandbox"),
                  ("zsh: command not found: tg-read", "nocmd"),
                  ("pantheon: неизвестная команда «zap»", "nocmd"),
                  ("AssertionError: 1 != 2", None), ("SyntaxError: invalid syntax", None), ("", None),
                  ("exit code 1\nFAIL test_x", None)]:
    check(f"источник отказа: {text[:40]!r} → {src}", H.refusal_source(text) == src, H.refusal_source(text))

# ===================================================================================================================
# [N1–N6] где Touch ID не действует
# ===================================================================================================================
WT_OK = "~/projects/x/.claude/worktrees/agent-1"
NO_TOUCH_CASES = [
    ("[N1] оплата: вид payment", ("payment", "https://shop/pay", ""), "owner", "payment"),
    ("[N1] оплата: признак в «зачем» белого вида", ("deploy", "~/projects/shop", "оплата заказа"), "owner",
     "payment"),
    ("[N1] оплата: checkout в цели", ("cdp-restart", "comet", "открыть checkout"), "owner", "payment"),
    ("[N2] важная форма: вид", ("important-form", "https://gosuslugi.ru", ""), "owner", "important-form"),
    ("[N2] важная форма: код из СМС в «зачем»", ("cdp-restart", "chrome", "ввести код из СМС"), "owner",
     "important-form"),
    ("[N2] важная форма: смена пароля", ("deploy", "~/projects/site", "смена пароля"), "owner", "important-form"),
    ("[N3] удаление пачки: вид", ("batch-delete", "~/projects/old", ""), "yes", "batch-delete"),
    ("[N3] удаление пачки: шаблон в цели worktree-remove", ("worktree-remove", "~/projects/x/.claude/worktrees/*", ""),
     "yes", "batch-delete"),
    ("[N3] удаление пачки: «удалить все» в «зачем»", ("worktree-remove", WT_OK, "удалить все старые"), "yes",
     "batch-delete"),
    ("[N4] защиты: вид guard", ("guard", "plugins/guard/lib/guard_rules.py", ""), "merge", "guard"),
    ("[N4] защиты: deploy в plugins/guard", ("deploy", "~/projects/agent-kit/plugins/guard", ""), "merge", "guard"),
    ("[N4] защиты: настройки в «зачем»", ("cdp-restart", "comet", "после правки ~/.claude/settings.json"), "merge",
     "guard"),
    ("[N4] защиты: hooks.json", ("worktree-remove", WT_OK, "сбросить hooks.json"), "merge", "guard"),
    ("[N5] не показать: bidi-знак в цели", ("worktree-remove", WT_OK + "\u202egnp.exe", ""), "yes", "touch"),
    ("[N5] не показать: невидимый пробел нулевой ширины", ("worktree-remove", WT_OK + "\u200b", ""), "yes", "touch"),
    ("[N5] не показать: перенос строки в «зачем»", ("cdp-restart", "comet", "a\nb"), "yes", "touch"),
    ("[N5] не показать: две цели через пробел", ("worktree-remove", WT_OK + " ~/projects/y", ""), "yes", "touch"),
    ("[N5] не показать: цель длиннее окна", ("worktree-remove", "~/projects/" + "a" * 400, ""), "yes", "touch"),
    ("[N6] вне белого списка: git push", ("git-push", "origin", ""), "route", None),
    ("[N6] вне белого списка: brew install", ("brew-install", "jq", ""), "route", None),
]
for name, args, channel, key in NO_TOUCH_CASES:
    r = H.touch_refusal(*args)
    check(f"{name} → {channel}", r is not None and r.channel == channel and (key is None or r.key == key),
          (r and (r.channel, r.key, str(r))))
r = H.touch_refusal("git-push", "origin", "")
check("[N6] вне белого списка: подсказка, кто умеет, и запрет команды владельцу", r and H.NO_TERMINAL in str(r)
      and "белого списка" in str(r), r)
for args in [("worktree-remove", WT_OK, "убрать после слияния"), ("deploy", "~/projects/site", ""),
             ("cdp-restart", "comet", "демон завис"), ("cdp-restart", "chrome", "")]:
    check(f"белый список: {args[0]} {args[1]} — Touch ID может разрешить", H.touch_refusal(*args) is None,
          H.touch_refusal(*args))
check("showable: обычный текст", H.showable("Удалить worktree ~/projects/x. Просит win."))
for bad in ["", "a" * (H.WINDOW_MAX + 1), "a\tb", "a\u200db", "a\u2066b", "a b", "a\x1b[31mb", "ab"]:
    check(f"showable: {bad[:12]!r} — нет", not H.showable(bad))

# README guard: перечень есть, у каждого пункта — метка теста
with open(os.path.join(REPO, "plugins", "guard", "README.md"), encoding="utf-8") as fh:
    greadme = fh.read()
sec = greadme.split("## Touch ID: где не действует", 1)[1].split("\n## ", 1)[0] if \
    "## Touch ID: где не действует" in greadme else ""
for lab in ("[N1]", "[N2]", "[N3]", "[N4]", "[N5]", "[N6]"):
    check(f"README guard: {lab} в перечне «где не действует», и тест на него есть", lab in sec
          and any(c[0].startswith(lab) for c in NO_TOUCH_CASES), sec[:200])
for word in ("оплат", "важн", "пачк", "защит", "целиком"):
    check(f"README guard: перечень называет «{word}»", word in sec.lower(), sec[:300])

# ===================================================================================================================
# [окно] заявка → окно Touch ID → одно действие, один раз
# ===================================================================================================================
reset()
clear_log()
rc, rid, out = touch("cdp-restart", "comet", "--task", "metis-0832", "--why", "демон завис", win="win-a")
check("заявка из окна: код 0 и id", rc == 0 and rid, out)
check("заявка из окна: лежит в кэше окна (handoff/ рядом с PANTHEON_TMP)", reqs(qdir("win-a")) == [f"{rid}.req.json"],
      reqs(qdir("win-a")))
with open(os.path.join(qdir("win-a"), f"{rid}.req.json"), encoding="utf-8") as fh:
    REQ = json.load(fh)
check("текст окна: действие, кто просит (окно по месту), роль, задача, зачем, «только это, один раз»",
      REQ["text"].startswith("Перезапустить демон CDP comet (порт 9333)") and "Просит win-a (dev-opus со слов заявки)"
      in REQ["text"] and "задача metis-0832" in REQ["text"] and "Зачем: демон завис." in REQ["text"]
      and "только это действие, один раз" in REQ["text"] and REQ["sha"] == H.sha(REQ["text"]), REQ)
check("журнал: заявка из окна — в кэш окна (STATE окну закрыт), «ждёт Touch ID»",
      any(e["outcome"] == "waiting" and e.get("id") == rid
          for e in H.read_log(os.path.join(qdir("win-a"), "log.jsonl"))), H.read_log(os.path.join(qdir("win-a"),
                                                                                                 "log.jsonl")))
check("pending: есть заявка", H.pending())
IDLE[0] = H.PRESENT_SEC + 1
run()
check("владелец не у Mac → окна нет, заявка ждёт", not ASKED and reqs(qdir("win-a")), ASKED)
check("журнал окна перенесён проходом в STATE, окно — по месту папки",
      any(e.get("id") == rid and e.get("window") == "win-a" for e in log_lines())
      and not os.path.exists(os.path.join(qdir("win-a"), "log.jsonl")), log_lines())
IDLE[0] = 0
run()
check("палец → окно показано ровно с текстом заявки, один раз", ASKED == [REQ["text"]], ASKED)
check("палец → действие исполнено один раз", CDP_RUNS == [(rid, "comet")], CDP_RUNS)
res = result(qdir("win-a"), rid)
check("палец → итог done рядом с заявкой, заявки больше нет", res["state"] == "done" and not reqs(qdir("win-a")), res)
with open(os.path.join(STATE, "owner-log", "handoff-approve.log"), encoding="utf-8") as fh:
    approve = fh.read()
check("палец → строка handoff-approve <id> <sha256 показанного текста>", f"handoff-approve {rid} {REQ['sha']}" in approve,
      approve)
reset()
run()
check("второй проход: окна нет, действие не повторено", not ASKED and not CDP_RUNS, (ASKED, CDP_RUNS))
with window("win-a"):
    rc, out, _ = quiet(H.main, ["status", rid])
check("status: итог done", rc == 0 and "done" in out, out)

# подмена после пальца: байты заявки (текст тот же) → снято без действия
reset()
rc, rid, _ = touch("cdp-restart", "comet", "--task", "metis-0832", win="win-a")
RP = os.path.join(qdir("win-a"), f"{rid}.req.json")


def rewrite_bytes():
    with open(RP, encoding="utf-8") as fh:
        d = json.load(fh)
    d["created"] = d["created"] + 1
    os.unlink(RP)
    with open(RP, "w", encoding="utf-8") as fh:
        json.dump(d, fh, ensure_ascii=False)


ANSWER["during"] = rewrite_bytes
run()
res = result(qdir("win-a"), rid)
check("после пальца заявку переписали (текст тот же) → снято, действия нет", res["state"] == "dropped"
      and not CDP_RUNS and len(ASKED) == 1 and not reqs(qdir("win-a")), (res, CDP_RUNS))

# подмена после пальца: факты (порт демона) → текст другой → новый вопрос
reset()
rc, rid, _ = touch("cdp-restart", "comet", "--task", "metis-0832", win="win-a")


def move_port():
    H.CDP_PORTS["comet"] = 9399


ANSWER["during"] = move_port
run()
H.CDP_PORTS["comet"] = 9333
res = result(qdir("win-a"), rid)
check("после пальца факты сменились → снято «новый вопрос», действия нет", res["state"] == "dropped"
      and "новый вопрос" in res["note"] and not CDP_RUNS, (res, CDP_RUNS))
check("после смены фактов заявка снята", not reqs(qdir("win-a")), reqs(qdir("win-a")))

# правка текста заявки до прохода → снята без окна
reset()
rc, rid, _ = touch("cdp-restart", "chrome", "--task", "metis-0832", win="win-a")
RP = os.path.join(qdir("win-a"), f"{rid}.req.json")
with open(RP, encoding="utf-8") as fh:
    d = json.load(fh)
d["why"] = "другое"
os.unlink(RP)
with open(RP, "w", encoding="utf-8") as fh:
    json.dump(d, fh, ensure_ascii=False)
run()
check("«зачем» заявки переправили → текст не тот → снято без окна", not ASKED and
      result(qdir("win-a"), rid)["state"] == "dropped", ASKED)

# заявка переложена в чужое окно → «кто просит» по месту другой → снято
reset()
rc, rid, _ = touch("cdp-restart", "chrome", "--task", "metis-0832", win="win-a")
os.makedirs(qdir("win-b"), exist_ok=True)
os.rename(os.path.join(qdir("win-a"), f"{rid}.req.json"), os.path.join(qdir("win-b"), f"{rid}.req.json"))
run()
check("заявку переложили в кэш другого окна → снята без окна (кто просит — по месту)", not ASKED
      and result(qdir("win-b"), rid)["state"] == "dropped", ASKED)

# отказ в окне, время вышло, окно не показать, старая заявка
reset(code=1)
rc, rid, _ = touch("cdp-restart", "comet", "--task", "metis-0832", win="win-a")
run()
check("отказ в окне → declined, действия нет, заявка снята", result(qdir("win-a"), rid)["state"] == "declined"
      and not CDP_RUNS and not reqs(qdir("win-a")))
reset(code=3)
rc, rid, _ = touch("cdp-restart", "comet", "--task", "metis-0832", win="win-a")
run()
check("время вышло → заявка ждёт, отметка повтора", reqs(qdir("win-a")) == [f"{rid}.req.json"] and
      os.path.exists(os.path.join(STATE, "handoff", "retry", rid)) and not CDP_RUNS)
reset(code=0)
run()
check("повтор раньше RETRY_SEC → окна нет", not ASKED, ASKED)
os.utime(os.path.join(STATE, "handoff", "retry", rid), (time.time() - H.RETRY_SEC - 5,) * 2)
run()
check("после RETRY_SEC → окно снова, палец → сделано", len(ASKED) == 1 and CDP_RUNS, (ASKED, CDP_RUNS))
reset(code=2)
rc, rid, _ = touch("cdp-restart", "comet", "--task", "metis-0832", win="win-a")
run()
check("окно не показать → заявка ждёт, тревога один раз, действия нет", reqs(qdir("win-a")) and
      [a[0] for a in ALERTS] == ["handoff-window"] and not CDP_RUNS, ALERTS)
reset(code=None)
run()
check("помощника нет → тоже ждёт с тревогой", reqs(qdir("win-a")) and ALERTS and not CDP_RUNS, ALERTS)
with window("win-a"):
    rc, out, _ = quiet(H.main, ["cancel", rid])
check("cancel своей заявки → снята", rc == 0 and not reqs(qdir("win-a")), out)
reset()
rc, rid, _ = touch("cdp-restart", "comet", "--task", "metis-0832", win="win-a")
RP = os.path.join(qdir("win-a"), f"{rid}.req.json")
with open(RP, encoding="utf-8") as fh:
    d = json.load(fh)
d["created"] = time.time() - H.REQ_TTL - 10
os.unlink(RP)
with open(RP, "w", encoding="utf-8") as fh:
    json.dump(d, fh, ensure_ascii=False)
run()
check("заявка старше REQ_TTL → снята без окна", not ASKED and result(qdir("win-a"), rid)["state"] == "dropped")

# заявка-ссылка и мусор в очереди
reset()
os.makedirs(qdir(), exist_ok=True)
with open(os.path.join(_ROOT, "real.json"), "w") as fh:
    fh.write("{}")
os.symlink(os.path.join(_ROOT, "real.json"), os.path.join(qdir(), "20260101-000000-aaaaaa.req.json"))
with open(os.path.join(qdir(), "20260101-000000-bbbbbb.req.json"), "w") as fh:
    fh.write("not json")
run()
check("ссылка и мусор в очереди → убраны без окна", not ASKED and not reqs(qdir()), reqs(qdir()))

# исполнитель упал → итог failed
reset()
rc, rid, _ = touch("cdp-restart", "comet", "--task", "metis-0832")


def boom(req, facts):
    raise RuntimeError("порт занят")


H.EXEC["cdp-restart"] = boom
run()
H.EXEC["cdp-restart"] = fake_cdp
check("заявка вне окна → очередь STATE; исполнитель упал → failed с причиной",
      result(qdir(), rid)["state"] == "failed" and "порт занят" in result(qdir(), rid)["note"], result(qdir(), rid))

# Claude Code не запускает проход сам
with env(CLAUDECODE="1"):
    rc, _, er = quiet(H.cmd_run)
check("run из окна Claude Code → код 2", rc == 2 and "плановый проход" in er, er)
with env(CLAUDE_CODE_ENTRYPOINT="cli"):
    rc, _, _ = quiet(H.cmd_run)
check("run при CLAUDE_CODE_ENTRYPOINT → код 2", rc == 2)

# CLI: плохие входы
for args, code in [([], 2), (["zap"], 2), (["run", "x"], 2), (["route"], 2), (["route", "--source", "x", "a"], 2),
                   (["route", "--task"], 2), (["touch", "cdp-restart", "comet"], 2),
                   (["touch", "cdp-restart", "comet", "--task", "Bad Task"], 2),
                   (["touch", "cdp-restart", "--task", "metis-1"], 2),
                   (["touch", "cdp-restart", "comet", "--task", "metis-1", "--wait", "x"], 2),
                   (["touch", "cdp-restart", "comet", "--task", "metis-1", "--wait", "-5"], 2),
                   (["touch", "cdp-restart", "comet", "--task", "metis-1", "--bogus", "1"], 2),
                   (["touch", "cdp-restart", "comet", "--task", "metis-1", "--why", "x" * (H.WHY_MAX + 1)], 2),
                   (["touch", "payment", "https://shop", "--task", "metis-1"], 2),
                   (["touch", "cdp-restart", "opera", "--task", "metis-1"], 2),
                   (["cancel"], 2), (["cancel", "../x"], 2), (["cancel", "20260101-000000-cccccc"], 1)]:
    with env(PANTHEON_TMP=None):
        rc, out, er = quiet(H.main, args)
    check(f"CLI {args[:3]} → код {code}, причина в stderr", rc == code and er.strip(), (rc, out, er))
clear_log()
with env(PANTHEON_TMP=None):
    rc, out, er = quiet(H.main, ["touch", "payment", "https://shop", "--task", "metis-1"])
check("отказ Touch ID пишется в журнал: оплата → «только владелец»", any(e["kind"] == "payment" and
      e["outcome"] == "owner" for e in log_lines()) and H.NO_TERMINAL in er, (log_lines(), er))
with env(PANTHEON_TMP=None):
    rc, out, er = quiet(H.main, ["route", "--source", "guard", "--task", "metis-1", "--", "Bash", "launchctl", "list"])
check("route: подсказка Гестии, строка журнала источник guard", rc == 0 and "Гестия" in out and
      any(e["source"] == "guard" and e["kind"] == "hestia" and e.get("task") == "metis-1" for e in log_lines()), out)
with env(PANTHEON_TMP=None):
    quiet(H.main, ["route", "--task", "x; rm -rf /", "Bash", "comet"])
check("журнал: задача не по образцу не пишется", all(e.get("task") != "x; rm -rf /" for e in log_lines()))

# ===================================================================================================================
# [0775] белый список вживую: worktree без своего, deploy.sh
# ===================================================================================================================


def g(cwd, *a):
    return subprocess.run(["git", "-C", cwd, "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false",
                           "-c", "init.defaultBranch=main", *a], capture_output=True, text=True, check=True).stdout


# «GitHub» — локальный голый репозиторий: H.DEPLOY_URL ведёт github.com/{repo} в _ROOT/gh/{repo}.git, а remote
# origin основной копии — адрес GitHub (fetch), push — в тот же голый (pushurl)
os.makedirs(os.path.join(_ROOT, "gh", "t"))
ORIGIN = os.path.join(_ROOT, "gh", "t", "repo.git")
H.DEPLOY_URL = os.path.join(_ROOT, "gh", "{repo}.git")
MAIN = os.path.join(HOME, "projects", "repo")
WT = os.path.join(HOME, "projects", "repo-wt")
subprocess.run(["git", "init", "-q", "--bare", "-b", "main", ORIGIN], check=True)
subprocess.run(["git", "init", "-q", "-b", "main", MAIN], check=True)
with open(os.path.join(MAIN, "deploy.sh"), "w") as fh:
    fh.write('echo deployed > "$PWD/.deployed-marker"\n')
with open(os.path.join(MAIN, ".gitignore"), "w") as fh:
    fh.write(".deployed-marker\n")
g(MAIN, "add", "-A")
g(MAIN, "commit", "-qm", "init")
g(MAIN, "remote", "add", "origin", "https://github.com/t/repo.git")
g(MAIN, "remote", "set-url", "--push", "origin", ORIGIN)
g(MAIN, "push", "-q", "origin", "main")
g(MAIN, "worktree", "add", "-q", "-b", "feat", WT, "origin/main")

def refused(fn, *a):
    try:
        fn(*a)
        return None
    except H.Refuse as e:
        return e.channel, str(e)


GD = os.path.join(MAIN, ".git", "worktrees", "repo-wt")
f = H.facts_worktree("~/projects/repo-wt")
check("worktree отправленная → факты: путь, ветка, HEAD, где есть",
      f["path"] == WT and "ветка feat" in f["desc"] and "origin/main" in f["desc"] and f["gd"] == GD, f)
for name, target, prep, channel in [
        ("основная копия", "~/projects/repo", None, "bad"),
        ("подпапка worktree", "~/projects/repo-wt/sub", "mkdir", "bad"),
        ("вне ~/projects", _ROOT, None, "bad"),
        ("относительный путь", "projects/repo-wt", None, "bad"),
        ("ссылка на worktree", "~/projects/link-wt", "link", "bad"),
        ("незакоммиченный файл: до вопроса status не идёт", "~/projects/repo-wt", "dirty", None),
        ("коммит только в ней", "~/projects/repo-wt", "commit", "yes")]:
    if prep == "mkdir":
        os.makedirs(os.path.join(WT, "sub"), exist_ok=True)
        with open(os.path.join(WT, "sub", "k"), "w") as fh:
            fh.write("x")
        g(WT, "add", "-A")
        g(WT, "commit", "-qm", "sub")
    elif prep == "link":
        os.symlink(WT, os.path.join(HOME, "projects", "link-wt"))
    elif prep == "dirty":
        with open(os.path.join(WT, "new.txt"), "w") as fh:
            fh.write("x")
    elif prep == "commit":
        os.unlink(os.path.join(WT, "new.txt"))
        with open(os.path.join(WT, "own.txt"), "w") as fh:
            fh.write("x")
        g(WT, "add", "-A")
        g(WT, "commit", "-qm", "own")
    r = refused(H.facts_worktree, target)
    check(f"worktree-remove: {name} → {('отказ ' + channel) if channel else 'факты'}",
          (r and r[0]) == channel if channel else r is None, r)
    if prep == "mkdir":
        g(WT, "reset", "-q", "--hard", "origin/main")
g(WT, "reset", "-q", "--hard", "origin/main")
r = refused(H.facts_worktree, "~/projects/repo")
check("worktree-remove: основная копия → отказ с причиной «основная копия»", r and "основная копия" in r[1], r)

# собственный gitdir worktree: заперта, обратная ссылка, commondir, место gitdir (находка безопасности, круг 2, п. 4)
with open(os.path.join(GD, "locked"), "w") as fh:
    fh.write("x")
r = refused(H.facts_worktree, "~/projects/repo-wt")
check("worktree заперта (git worktree lock) → только «да»", r and r[0] == "yes" and "заперта" in r[1], r)
os.unlink(os.path.join(GD, "locked"))
with open(os.path.join(GD, "gitdir"), encoding="utf-8") as fh:
    backlink = fh.read()
with open(os.path.join(GD, "gitdir"), "w") as fh:
    fh.write(os.path.join(MAIN, ".git") + "\n")
r = refused(H.facts_worktree, "~/projects/repo-wt")
check("gitdir worktree указывает не на неё → отказ", r and r[0] == "bad" and "обратно" in r[1], r)
with open(os.path.join(GD, "gitdir"), "w") as fh:
    fh.write(backlink)
with open(os.path.join(GD, "commondir"), encoding="utf-8") as fh:
    commondir = fh.read()
with open(os.path.join(GD, "commondir"), "w") as fh:
    fh.write(ORIGIN + "\n")
r = refused(H.facts_worktree, "~/projects/repo-wt")
check("commondir worktree ведёт в чужой репозиторий → отказ", r and r[0] == "bad", r)
with open(os.path.join(GD, "commondir"), "w") as fh:
    fh.write(commondir)
DOTGIT = os.path.join(WT, ".git")
with open(DOTGIT, encoding="utf-8") as fh:
    dotgit = fh.read()
EVIL = os.path.join(HOME, "projects", "evil-gitdir")
shutil.copytree(GD, EVIL)
with open(os.path.join(EVIL, "commondir"), "w") as fh:
    fh.write(os.path.join(MAIN, ".git") + "\n")
with open(os.path.join(EVIL, "gitdir"), "w") as fh:
    fh.write(DOTGIT + "\n")
with open(DOTGIT, "w") as fh:
    fh.write(f"gitdir: {EVIL}\n")
r = refused(H.facts_worktree, "~/projects/repo-wt")
check(".git worktree указывает на gitdir вне .git/worktrees → отказ", r and r[0] == "bad" and "не в" in r[1], r)
PWN = os.path.join(_ROOT, "pwned")
with open(os.path.join(EVIL, "config.worktree"), "w") as fh:
    fh.write(f'[diff "x"]\n\ttextconv = touch {PWN}\n')
r = refused(H.facts_worktree, "~/projects/repo-wt")
check("чужой gitdir с diff-драйвером в config.worktree → отказ по белому списку", r and r[0] == "bad" and
      "diff.x.textconv" in r[1], r)
with open(DOTGIT, "w") as fh:
    fh.write(dotgit)
shutil.rmtree(EVIL)
CW = os.path.join(GD, "config.worktree")
with open(CW, "w") as fh:
    fh.write(f"[core]\n\tpager = touch {PWN}\n")
r = refused(H.facts_worktree, "~/projects/repo-wt")
check("config.worktree самой worktree с core.pager → отказ", r and r[0] == "bad" and "core.pager" in r[1], r)
os.unlink(CW)

reset()
clear_log()
rc, rid, out = touch("worktree-remove", "~/projects/repo-wt", "--task", "metis-0775", "--why", "ветка слита")
check("заявка worktree-remove: код 0, текст окна с путём, веткой и HEAD", rc == 0 and rid and
      "Удалить worktree ~/projects/repo-wt (ветка feat" in out, out)
run()
check("[0775] палец → worktree и её gitdir удалены, git её не видит, без сообщения в окне роли",
      not os.path.exists(WT) and not os.path.exists(GD) and result(qdir(), rid)["state"] == "done"
      and "repo-wt" not in g(MAIN, "worktree", "list"), result(qdir(), rid))

# грязная после заявки → status после пальца, до удаления: worktree цела
g(MAIN, "worktree", "prune")
g(MAIN, "worktree", "add", "-q", "-B", "feat", WT, "origin/main")
reset()
rc, rid, _ = touch("worktree-remove", "~/projects/repo-wt", "--task", "metis-0775")


def dirty_wt():
    with open(os.path.join(WT, "late.txt"), "w") as fh:
        fh.write("x")


ANSWER["during"] = dirty_wt
run()
check("worktree стала грязной, пока окно было открыто → не удалена, итог «своё»", os.path.isdir(WT) and
      os.path.exists(os.path.join(WT, "late.txt")) and result(qdir(), rid)["state"] == "failed"
      and "своё" in result(qdir(), rid)["note"], result(qdir(), rid))
os.unlink(os.path.join(WT, "late.txt"))
facts_wt = H.facts_worktree("~/projects/repo-wt")
with open(os.path.join(GD, "locked"), "w") as fh:
    fh.write("x")
r = refused(H.exec_worktree, {"id": "20261105-000000-cccccc"}, facts_wt)
check("заперли после фактов → исполнитель перепроверяет gitdir и не удаляет", r and r[0] == "yes" and
      os.path.isdir(WT), r)
os.unlink(os.path.join(GD, "locked"))
with open(CW, "w") as fh:
    fh.write(f"[core]\n\tpager = touch {PWN}\n")
r = refused(H.exec_worktree, {"id": "20261105-000000-dddddd"}, facts_wt)
check("config.worktree появился после фактов → исполнитель отказывает, worktree цела", r and r[0] == "bad" and
      os.path.isdir(WT) and not os.path.exists(PWN), r)
os.unlink(CW)

# --- git у владельца вне песочницы: config роли не исполняется (круг 2: частный GIT_DIR и белый список) -------------
with open(os.path.join(HOME, ".gitconfig"), "w") as fh:
    fh.write("[user]\n\tname = Global\n")
g(MAIN, "config", "user.name", "Role")
with H.private_git(MAIN) as pg:
    r_glob = refused(H.run_git, ["config", "--get", "user.name"], pg["env"], pg["dir"])
    hooks = H.run_git(["config", "--get", "core.hooksPath"], pg["env"], pg["dir"]).strip()
    fsm = H.run_git(["config", "--get", "core.fsmonitor"], pg["env"], pg["dir"]).strip()
    tmpd = pg["dir"]
check("git у владельца не читает ни ~/.gitconfig, ни config роли (частный GIT_DIR)", r_glob is not None, r_glob)
check("защитные ключи заданы через GIT_CONFIG_COUNT: hooksPath=/dev/null, fsmonitor=false",
      hooks == b"/dev/null" and fsm == b"false", (hooks, fsm))
check("частный GIT_DIR убран после работы", not os.path.exists(tmpd), tmpd)
os.unlink(os.path.join(HOME, ".gitconfig"))
g(MAIN, "config", "--unset", "user.name")

CONF = os.path.join(MAIN, ".git", "config")
with open(CONF, "rb") as fh:
    conf0 = fh.read()
with open(os.path.join(MAIN, ".gitattributes"), "w") as fh:
    fh.write("* filter=evil diff=evil\n")
for name, extra, want in [
        ("filter", f'[filter "evil"]\n\tclean = touch {PWN}\n', "filter.evil.clean"),
        ("BOM и filter", f'﻿[filter "evil"]\n\tsmudge = touch {PWN}\n', "filter.evil.smudge"),
        ("include", f"[include]\n\tpath = {PWN}.inc\n", "include.path"),
        ("includeIf", f'[includeIf "gitdir:/"]\n\tpath = {PWN}.inc\n', "includeif.gitdir:/.path"),
        ("core.sshCommand", f"[core]\n\tsshCommand = touch {PWN}\n", "core.sshcommand"),
        ("строка не по формату", "[core\n\tpager = x\n", "git config"),
        ("ключ в старом виде [a.b]", f"[diff.evil]\n\ttextconv = touch {PWN}\n", "diff.evil.textconv")]:
    with open(PWN + ".inc", "w") as fh:   # с --includes git прочёл бы его и упал на строке не по формату
        fh.write(f'[filter "evil"\n\tclean = touch {PWN}\n')
    with open(CONF, "wb") as fh:
        fh.write((extra.encode("utf-8") + conf0) if name.startswith("BOM") else (conf0 + extra.encode("utf-8")))
    r = refused(H.facts_deploy, "~/projects/repo")
    check(f"config роли: {name} → отказ до любого git с config роли, ничего не исполнено",
          r and r[0] == "bad" and want in r[1] and not os.path.exists(PWN), (r, os.path.exists(PWN)))
with open(CONF, "wb") as fh:
    fh.write(conf0)
os.unlink(os.path.join(MAIN, ".gitattributes"))
os.unlink(PWN + ".inc")
os.symlink(CONF, os.path.join(MAIN, ".git", "config.worktree"))
r = refused(H.facts_deploy, "~/projects/repo")
check("config.worktree — ссылка → отказ", r and r[0] == "bad", r)
os.unlink(os.path.join(MAIN, ".git", "config.worktree"))

# --- deploy.sh: коммит из main по живому ответу GitHub, своя копия STATE (metis-0775, 0870, 0902) -----------------
POLICY = os.path.join(HOME, ".claude", "pantheon", "policy.toml")
os.makedirs(os.path.dirname(POLICY), exist_ok=True)


def set_policy(*repos):
    with open(POLICY, "w", encoding="utf-8") as fh:
        fh.write("[merge_repos]\nmetis-pantheon = [%s]\n" % ", ".join(f'"{r}"' for r in repos))


set_policy("t/repo")
COPY = os.path.join(STATE, "handoff", "deploy", "t__repo")
marker = os.path.join(COPY, ".deployed-marker")
ROLE_MARK = os.path.join(MAIN, ".deployed-marker")
OTHER = os.path.join(_ROOT, "other")   # чужой push в «GitHub» мимо основной копии
subprocess.run(["git", "clone", "-q", ORIGIN, OTHER], check=True, capture_output=True)


def head_main():
    return g(MAIN, "rev-parse", "HEAD").strip()


def commit_push(path, text, msg):
    with open(os.path.join(MAIN, path), "w") as fh:
        fh.write(text)
    g(MAIN, "add", path)
    g(MAIN, "commit", "-qm", msg)
    g(MAIN, "push", "-q", "origin", "main")


reset()
rc, rid, out = touch("deploy", "~/projects/repo", "--task", "metis-0775")
check("[T3] заявка deploy вершины main: окно «на коммите <sha> из main t/repo» и хеш deploy.sh", rc == 0 and rid and
      f"на коммите {head_main()[:12]} из main t/repo" in out and "deploy.sh " in out, out)
run()
check("[T3][0775] палец → deploy.sh исполнен в своей копии STATE, а не в папке роли; журнал в STATE/handoff/runs",
      os.path.exists(marker) and not os.path.exists(ROLE_MARK) and result(qdir(), rid)["state"] == "done"
      and os.path.exists(os.path.join(STATE, "handoff", "runs", f"{rid}.log"))
      and "изменилась" not in result(qdir(), rid)["note"], result(qdir(), rid))
check("своя копия — свой git: объекты не роли (нет alternates), config без ключей роли",
      not os.path.exists(os.path.join(COPY, ".git", "objects", "info", "alternates")) and
      "github.com" not in open(os.path.join(COPY, ".git", "config"), encoding="utf-8").read())
reset()
rc, rid, _ = touch("deploy", "~/projects/repo", "--task", "metis-0775")
commit_push("deploy.sh", 'echo deployed > "$PWD/.deployed-marker"\necho extra\n', "deploy changed")
run()
check("deploy.sh сменился после заявки → снято без окна и без запуска", not ASKED and result(qdir(), rid)["state"] ==
      "dropped", result(qdir(), rid))

# metis-1387: repo из origin вне [merge_repos] → отказ до своей копии и fetch, как у остальных путей
reset()
shutil.rmtree(COPY, ignore_errors=True)
for name, repos in (("нет policy-списка", ()), ("другой репозиторий", ("t/other",)),
                    ("то же имя у другого владельца", ("evil/repo",))):
    set_policy(*repos)
    r = refused(H.facts_deploy, "~/projects/repo")
    check(f"[1387] deploy, {name} → отказ, копия STATE не создана",
          r and r[0] == "bad" and "merge_repos" in r[1] and not os.path.exists(COPY), (r, os.path.exists(COPY)))
    rc, rid, out = touch("deploy", "~/projects/repo", "--task", "metis-1387")
    check(f"[1387] заявка deploy, {name} → код не 0, заявки нет", rc != 0 and not rid, (rc, rid, out))
set_policy("T/Repo")
check("[1387] список без учёта регистра → deploy проходит", refused(H.facts_deploy, "~/projects/repo") is None)
set_policy("t/repo")
shutil.rmtree(COPY, ignore_errors=True)

r = refused(H.facts_deploy, "~/projects/repo-wt")
check("deploy из worktree → отказ", r and r[0] == "bad" and "worktree" in r[1], r)
COMMITTED = H.facts_deploy("~/projects/repo")
EVILM = os.path.join(_ROOT, "evil-ran")
with open(os.path.join(MAIN, "deploy.sh"), "w") as fh:
    fh.write(f'touch "{EVILM}"\n')
facts = H.facts_deploy("~/projects/repo")
check("факты deploy: байты из коммита, а не файл с диска", facts["script"] == COMMITTED["script"] and
      b"evil-ran" not in facts["bytes"], facts["desc"])
shutil.rmtree(COPY)   # копия создаётся заново, если её нет
facts = H.facts_deploy("~/projects/repo")
note = H.exec_deploy({"id": "20261105-000000-aaaaaa"}, facts)
check("deploy.sh подменён в дереве роли → исполнены байты коммита в своей копии, дерево роли не мешает",
      os.path.exists(marker) and not os.path.exists(EVILM) and f"коммите {facts['head'][:12]}" in note, note)
g(MAIN, "checkout", "-q", "--", "deploy.sh")
r = refused(H.exec_deploy, {"id": "20261105-000000-bbbbbb"}, dict(facts, bytes=b"touch x\n"))
check("deploy: байты не того хеша → отказ без запуска", r and "не те" in r[1], r)

# [T1] коммит ветки, которого нет в main источника; [T2] роль переставила refs/remotes/origin/main
MAIN_TIP = head_main()
g(MAIN, "checkout", "-q", "-b", "side")
with open(os.path.join(MAIN, "deploy.sh"), "w") as fh:
    fh.write(f'touch "{EVILM}"\n')
g(MAIN, "commit", "-qam", "side deploy")
r = refused(H.facts_deploy, "~/projects/repo")
check("[T1] HEAD — коммит ветки, его нет в main источника → отказ «только шлюз», «не в main»",
      r and r[0] == "merge" and "не в main t/repo" in r[1], r)
g(MAIN, "push", "-q", "origin", "side")
r = refused(H.facts_deploy, "~/projects/repo")
check("[T1] коммит есть в другой ветке источника (side), но не в main → всё равно отказ", r and r[0] == "merge", r)
reset()
rc, rid, out = touch("deploy", "~/projects/repo", "--task", "metis-0902")
check("[T1] заявка с коммитом не из main → отказ сразу, без заявки и окна", rc != 0 and not rid and not ASKED and
      "не в main" in out, out)
g(MAIN, "update-ref", "refs/remotes/origin/main", "HEAD")
g(MAIN, "update-ref", "refs/remotes/origin/HEAD", "HEAD")
r = refused(H.facts_deploy, "~/projects/repo")
check("[T2] роль переставила refs/remotes/origin/main и origin/HEAD на свой коммит → отказ: ссылкам клона не верим",
      r and r[0] == "merge" and "не в main" in r[1], r)
g(MAIN, "update-ref", "-d", "refs/remotes/origin/HEAD")
g(MAIN, "update-ref", "refs/remotes/origin/main", MAIN_TIP)
g(MAIN, "checkout", "-q", "main")
g(MAIN, "update-ref", "-d", "refs/remotes/origin/main")
check("[T3] ссылки origin в клоне роли нет вовсе → факты по живому ответу (вершина main)",
      refused(H.facts_deploy, "~/projects/repo") is None)
g(MAIN, "update-ref", "refs/remotes/origin/main", MAIN_TIP)
ROOT_SHA = g(MAIN, "rev-list", "--max-parents=0", "HEAD").strip()
g(MAIN, "checkout", "-q", "--detach", ROOT_SHA)
os.unlink(marker) if os.path.exists(marker) else None
f = H.facts_deploy("~/projects/repo")
note = H.exec_deploy({"id": "20261105-000000-333333"}, f)
check("[T3] HEAD — старый коммит main (откат) → факты и выкладка старого deploy.sh",
      f["head"] == ROOT_SHA and os.path.exists(marker) and ROOT_SHA[:12] in note, (f["desc"], note))
g(MAIN, "checkout", "-q", "main")
check("[T1][T2] за весь раздел deploy.sh не из main не исполнен", not os.path.exists(EVILM))

# [T4] GitHub не ответил → отказ до окна, не выкладка
REAL_URL = H.DEPLOY_URL
H.DEPLOY_URL = os.path.join(_ROOT, "gh-down", "{repo}.git")
r = refused(H.facts_deploy, "~/projects/repo")
check("[T4] fetch упал → отказ «GitHub не ответил», а не выкладка", r and r[0] == "bad" and "GitHub не ответил" in r[1], r)
H.DEPLOY_URL = REAL_URL
reset()
rc, rid, _ = touch("deploy", "~/projects/repo", "--task", "metis-0902")
H.DEPLOY_URL = os.path.join(_ROOT, "gh-down", "{repo}.git")
os.unlink(marker) if os.path.exists(marker) else None
run()
H.DEPLOY_URL = REAL_URL
check("[T4] GitHub пропал между заявкой и проходом → окна нет, deploy.sh не исполнен",
      rid and not ASKED and not os.path.exists(marker) and result(qdir(), rid)["state"] != "done",
      (ASKED, rid and result(qdir(), rid)))

# [T6] между пальцем и запуском main ушёл вперёд — выкладка идёт; переписан force-push'ем — отказ
g(OTHER, "pull", "-q", "--ff-only")


def main_ahead():
    with open(os.path.join(OTHER, "later.txt"), "w") as fh:
        fh.write("later")
    g(OTHER, "add", "later.txt")
    g(OTHER, "commit", "-qm", "later")
    g(OTHER, "push", "-q", "origin", "HEAD:main")


def force_pushed():
    g(OTHER, "reset", "-q", "--hard", ROOT_SHA)
    with open(os.path.join(OTHER, "rewrite.txt"), "w") as fh:
        fh.write("rewrite")
    g(OTHER, "add", "rewrite.txt")
    g(OTHER, "commit", "-qm", "rewrite")
    g(OTHER, "push", "-q", "-f", "origin", "HEAD:main")


reset(during=main_ahead)
rc, rid, _ = touch("deploy", "~/projects/repo", "--task", "metis-0902")
run()
check("[T6] main ушёл вперёд после заявки → коммит всё ещё предок, выкладка идёт", ASKED and os.path.exists(marker) and
      result(qdir(), rid)["state"] == "done", result(qdir(), rid))
os.unlink(marker)
g(MAIN, "pull", "-q", "--ff-only", ORIGIN, "main")
g(OTHER, "pull", "-q", "--ff-only")
reset(during=force_pushed)
rc, rid, _ = touch("deploy", "~/projects/repo", "--task", "metis-0902")
run()
check("[T6] main переписан force-push'ем после пальца (коммит не предок) → отказ, deploy.sh не исполнен",
      ASKED and not os.path.exists(marker) and result(qdir(), rid)["state"] != "done", result(qdir(), rid))
g(MAIN, "push", "-q", "-f", "origin", "main")

# [0861] закрепление выкладки за окном направления: первый раз палец, дальше без окна, пока deploy.sh тот же
PINS = os.path.join(STATE, "owner-log", "deploy-pins.jsonl")
DEPLOYS = os.path.join(STATE, "handoff", "deploys.jsonl")
for p in (PINS, DEPLOYS):
    os.unlink(p) if os.path.exists(p) else None
with open(os.path.join(STATE, "domains.json"), "w", encoding="utf-8") as fh:
    json.dump({"domains": {"dir-a": [MAIN]}}, fh)
SENT = []
_real_alert = P.alert
P.alert = lambda text, who="pantheon": SENT.append(text)
n_pin = [0]


def bump(msg):
    n_pin[0] += 1
    commit_push(f"pin{n_pin[0]}.txt", msg, msg)


def pin_lines():
    return [json.loads(x) for x in open(PINS, encoding="utf-8")] if os.path.exists(PINS) else []


def deploy_from(win, code=0, idle=0.0):
    reset(code=code)
    IDLE[0] = idle
    SENT.clear()
    os.unlink(marker) if os.path.exists(marker) else None
    rc, rid, out = touch("deploy", "~/projects/repo", "--task", "metis-0861", win=win)
    run()
    return rid, out


def put(path, text, msg=None):
    os.makedirs(os.path.dirname(os.path.join(MAIN, path)), exist_ok=True)
    g(MAIN, "add", "-A")
    commit_push(path, text, msg or f"put {path}")


put("tool0861.sh", "true\n")
put("ops0861/step.sh", "true\n")
put("deploy.sh", 'echo deployed > .deployed-marker\nsh ./tool0861.sh\nls ops0861/ >/dev/null\n')
rid, out = deploy_from("dir-a")
check("[0861] первая выкладка окна направления: окно Touch ID обещает закрепление, палец → сделано и строка pin",
      "Палец закрепит deploy.sh" in out and len(ASKED) == 1 and result(qdir("dir-a"), rid)["state"] == "done" and
      [(e["op"], e["window"], e["repo"]) for e in pin_lines()] == [("pin", "dir-a", "t/repo")], (out, pin_lines()))
FIRST = head_main()
bump("a")
rid, out = deploy_from("dir-a", idle=H.PRESENT_SEC + 60)
check("[0861] следующий коммит main тем же окном, deploy.sh тот же → без окна Touch ID и без «владелец у Mac», "
      "выложено, строка в alerts с откатом на прошлый коммит", not ASKED and os.path.exists(marker) and
      result(qdir("dir-a"), rid)["state"] == "done" and SENT and "без пальца" in SENT[0] and
      f"откат: основная копия на {FIRST[:12]}" in SENT[0],
      (ASKED, result(qdir("dir-a"), rid), SENT))
rid, _ = deploy_from("dir-a", code=1)
check("[0861] тот же коммит, что выложен последним → снова окно Touch ID", len(ASKED) == 1 and not os.path.exists(marker),
      ASKED)
bump("b")
_real_load = H.load_req
_calls = [0]


def load_then_unpin(path):
    _calls[0] += 1
    if _calls[0] == 2:   # второе чтение заявки — уже после решения «без пальца»: закрепление сняли
        with open(PINS, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"op": "unpin", "repo": "t/repo"}) + "\n")
    return _real_load(path)


H.load_req = load_then_unpin
rid, _ = deploy_from("dir-a")
H.load_req = _real_load
check("[0861] закрепление сняли между решением и запуском → перепроверка под замком, снято, deploy.sh не исполнен",
      not ASKED and not os.path.exists(marker) and result(qdir("dir-a"), rid)["state"] == "dropped",
      result(qdir("dir-a"), rid))
rid, _ = deploy_from("dir-a", code=1)
check("[0861] после unpin → снова окно Touch ID", len(ASKED) == 1 and not os.path.exists(marker), ASKED)
good = pin_lines()[0]
with open(PINS, "a", encoding="utf-8") as fh:
    fh.write(json.dumps({k: v for k, v in good.items() if k != "script"}) + "\n")
    fh.write(json.dumps(dict(good, window="dir-b")) + "\n")
    fh.write(json.dumps(dict(good, op="note")) + "\n")
rid, _ = deploy_from("dir-a", code=1)
check("[0861] строка pin без поля, на другое окно или не pin → не закрепление, окно Touch ID", len(ASKED) == 1, ASKED)
with open(PINS, "a", encoding="utf-8") as fh:
    fh.write(json.dumps(good) + "\n")
_rate = H.PIN_RATE
H.PIN_RATE = 1
rid, _ = deploy_from("dir-a", code=1)
H.PIN_RATE = _rate
check("[0861] лимит выкладок без пальца за час исчерпан → окно Touch ID", len(ASKED) == 1, ASKED)
rid, _ = deploy_from("dir-a")
check("[0861] закрепление снова в силе → без окна", not ASKED and os.path.exists(marker), result(qdir("dir-a"), rid))
# файлы, которые выкладка исполняет (проверка безопасности): сменился любой — снова палец
put("tool0861.sh", "true # v2\n")
rid, _ = deploy_from("dir-a", code=1)
check("[0861] сменился файл, который deploy.sh называет путём → окно Touch ID", len(ASKED) == 1, ASKED)
rid, _ = deploy_from("dir-a")
check("[0861] палец на новых файлах выкладки → выложено, новое закрепление", len(ASKED) == 1 and
      os.path.exists(marker), result(qdir("dir-a"), rid))
put("ops0861/notes.md", "x\n")
rid, _ = deploy_from("dir-a")
check("[0861] в названной папке сменился любой файл → окно Touch ID", len(ASKED) == 1 and os.path.exists(marker),
      ASKED)
put("ops0861/step.sh", "true # v2\n")
rid, _ = deploy_from("dir-a", code=1)
check("[0861] в названной папке сменился *.sh → окно Touch ID", len(ASKED) == 1, ASKED)
rid, _ = deploy_from("dir-a")
_real_finish = H.finish


def finish_boom(d, req, st, *a):
    if st == "done":
        raise OSError("диск полон")
    return _real_finish(d, req, st, *a)


bump("e")
H.finish = finish_boom
rid, _ = deploy_from("dir-a")
H.finish = _real_finish
_rows = [json.loads(x) for x in open(DEPLOYS, encoding="utf-8")]
check("[0861] итог роли не записался (OSError) → проход не упал, тревога выкладки и строки started и done в журнале",
      not ASKED and os.path.exists(marker) and any("без пальца" in s for s in SENT) and
      [r["state"] for r in _rows if r["id"] == rid] == ["started", "done"], (SENT, _rows[-3:]))
with open(DEPLOYS, "w", encoding="utf-8") as fh:   # прошлая попытка без пальца оборвалась: started без итога
    fh.write(json.dumps({"t": time.time(), "repo": "t/repo", "head": "0" * 40, "state": "started",
                         "standing": True}) + "\n")
bump("f")
H.PIN_RATE = 1
rid, _ = deploy_from("dir-a", code=1)
H.PIN_RATE = _rate
check("[0861] PIN_RATE считает попытки: started без итога тоже в счёт → окно Touch ID", len(ASKED) == 1, ASKED)
put("apps/x/package.json", "{}\n")
rid, _ = deploy_from("dir-a", code=1)
check("[0861] сменился манифест зависимостей во вложенной папке → окно Touch ID", len(ASKED) == 1, ASKED)
bump("c")
rid, out = deploy_from("dir-z", code=1)
check("[0861] окно не направления этой папки → разовый палец, без обещания закрепления, строки pin нет",
      len(ASKED) == 1 and "один раз" in out and "закрепит" not in out and
      all(e.get("window") != "dir-z" for e in pin_lines()), out)
rid, out = deploy_from(None, code=1)
check("[0861] ваша сессия (вне окна) → разовый палец, без закрепления", len(ASKED) == 1 and "один раз" in out, out)
commit_push("deploy.sh", 'echo deployed > .deployed-marker\necho v2\n', "deploy v2")
n_lines = len(pin_lines())
rid, out = deploy_from("dir-a", code=1)
check("[0861] deploy.sh сменился → окно Touch ID с новым закреплением; отказ в окне — строки pin нет (не при заявке)",
      len(ASKED) == 1 and "закрепит" in out and len(pin_lines()) == n_lines, (out, pin_lines()[n_lines:]))
commit_push("deploy.sh", 'echo deployed > .deployed-marker\nsh "$PWD/tool0861.sh"\n', "deploy v3")
n_lines = len(pin_lines())
rid, out = deploy_from("dir-a")
check("[0861] deploy.sh с $ в пути → разовый палец с причиной, без обещания и без строки pin",
      len(ASKED) == 1 and "Закрепления нет: deploy.sh: $ в пути" in out and "закрепит" not in out and
      os.path.exists(marker) and len(pin_lines()) == n_lines, (out, pin_lines()[n_lines:]))
bump("g")
rid, _ = deploy_from("dir-a", code=1)
check("[0861] без закрепления каждая выкладка — с пальцем", len(ASKED) == 1, ASKED)
with env(CLAUDECODE="1"):
    rc, _, er = quiet(H.main, ["unpin", "t/repo"])
check("[0861] unpin из окна Claude Code → код 2, owner-log не тронут", rc == 2 and er.strip() and
      pin_lines()[-1]["op"] == "pin", er)
for bad in ([], ["t"], ["t/repo", "x"], ["../x"]):
    with env(CLAUDECODE=None, CLAUDE_CODE_ENTRYPOINT=None):
        rc, _, er = quiet(H.main, ["unpin", *bad])
    check(f"[0861] unpin {bad} → код 2", rc == 2 and er.strip(), (rc, er))
with env(CLAUDECODE=None, CLAUDE_CODE_ENTRYPOINT=None):
    rc, out, _ = quiet(H.main, ["unpin", "T/Repo"])
check("[0861] unpin в терминале владельца → код 0, строка unpin", rc == 0 and pin_lines()[-1] == {
    "op": "unpin", "repo": "t/repo", "time": pin_lines()[-1].get("time")}, pin_lines()[-1])
# [1663] открепление во время уборки журнала: уборка уже прочитала файл и ещё не заменила его
W = P.watch_mod()
_real_trim, _rcs, _threads = W.OL.trim, [], []


def unpin_during_trim(raw, name, since):
    if name == H.PIN_FILE:
        th = threading.Thread(target=lambda: _rcs.append(H.cmd_unpin(["t/during-trim"])), daemon=True)
        th.start()
        th.join(1)   # без общей блокировки запись успевает здесь и пропадает при замене файла
        _threads.append(th)
    return _real_trim(raw, name, since)


with open(PINS, "a", encoding="utf-8") as fh:
    fh.write(json.dumps({"op": "unpin", "repo": "t/old", "time": 1000000000}) + "\n")
W.OL.trim = unpin_during_trim
with env(CLAUDECODE=None, CLAUDE_CODE_ENTRYPOINT=None):
    quiet(W.owner_logs, time.time())
    for th in _threads:
        th.join(10)
W.OL.trim = _real_trim
_repos = [e.get("repo") for e in pin_lines()]
check("[1663] unpin во время уборки остался в журнале, старая строка убрана",
      _rcs == [0] and "t/during-trim" in _repos and "t/old" not in _repos, (_rcs, _repos))
_wait, H.LOG_LOCK_WAIT = H.LOG_LOCK_WAIT, 0.3
_before = pin_lines()
with env(CLAUDECODE=None, CLAUDE_CODE_ENTRYPOINT=None), P.lock("board"):
    rc, out, er = quiet(H.main, ["unpin", "t/busy"])
    quiet(H.owner_append, "handoff-approve.log", "t-1663\n")   # .log уборка не переписывает — блокировка не нужна
H.LOG_LOCK_WAIT = _wait
with open(os.path.join(STATE, "owner-log", "handoff-approve.log"), encoding="utf-8") as fh:
    _approve = fh.read()
check("[1663] блокировка занята дольше предела → код 1, причина в stderr, строка не записана",
      rc == 1 and "НЕ сняты" in er and "board" in er and not out and pin_lines() == _before, (rc, out, er))
check("[1663] .log дописывается и при занятой блокировке", _approve.endswith("t-1663\n"), _approve[-200:])
os.unlink(os.path.join(STATE, "domains.json"))
P.alert = _real_alert
reset()

# [0861] deploy_exec: что исполняет выкладка (проверка безопасности) — каждая ветка разбора
DX = H.exec_mod()


def dx(files, script="echo ok\n"):
    """files: путь → текст (обычный файл), ("x", текст) — исполняемый, ("l", цель) — ссылка. → (sha | None, причина)."""
    store, rows = {}, []
    for path, v in files.items():
        kind, body = v if isinstance(v, tuple) else ("f", v)
        mode = {"f": "100644", "x": "100755", "l": "120000"}[kind]
        obj = hashlib.sha1(f"{mode}{body}".encode()).hexdigest()
        store[obj] = body.encode()
        rows.append(f"{mode} blob {obj}\t{path}\0")
    return DX.digest("".join(rows).encode(), script.encode(), lambda o: store[o])


def counts(base, path, v2, script="echo ok\n"):
    """Смена path меняет хеш (файл в ключе), и оба хеша есть (закрепление даётся)."""
    a, b = dx(base, script), dx(dict(base, **{path: v2}), script)
    return bool(a[0] and b[0] and a[0] != b[0])


SRC = {"src/a.ts": "x", "deploy.sh": "echo"}
check("[0861] deploy_exec: исходник сайта не в ключе — граница, его держит шлюз слияния",
      dx(SRC, "pnpm build\n")[0] and dx(SRC, "pnpm build\n")[0] == dx(dict(SRC, **{"src/a.ts": "y"}), "pnpm build\n")[0])
for nm in ("Makefile", "justfile", "Taskfile.yml", "build.sh", "Dockerfile", "vite.config.ts", "next.config.mjs",
           "astro.config.mjs", "pnpm-lock.yaml", ".npmrc", "yarn.lock"):
    for where in (nm, f"apps/web/{nm}"):
        check(f"[0861] deploy_exec: {where} в ключе", counts(dict(SRC, **{where: "v1"}), where, "v2"))
for where in ("package.json", "apps/web/package.json"):
    check(f"[0861] deploy_exec: {where} в ключе", counts(dict(SRC, **{where: "{}"}), where, '{"a": 1}'))
for bad, why in (('rsync -a "$OUT/dist" host:\n', "$ в пути"), ("source ./env.sh\n", "source"),
                 (". ./env.sh\n", "source"), ("make && . ./env.sh\n", "source"), ("eval make\n", "source"),
                 ("x=$(cat f)\n", "подстановка"), ("x=`cat f`\n", "подстановка"), ('sh -c "make"\n', "sh -c"),
                 ("bash -ec make\n", "sh -c"), ("node -e 'require(1)'\n", "-e"), ("python3 -c pass\n", "-e"),
                 ("$RUN build\n", "$ в начале"), ('cd x; "$TOOL"\n', "$ в начале"), ("${A}/run\n", "$")):
    r = dx(SRC, bad)
    check(f"[0861] deploy_exec: deploy.sh {bad.strip()!r} → без закрепления ({why})",
          r[0] is None and r[1].startswith("deploy.sh") and why in r[1], r)
check("[0861] deploy_exec: -r и -c на другой строке, чем node и sh, — закрепление даётся",
      dx(SRC, "node build.js\nrsync -r x host:\nsh ./a.sh\nssh -c aes host true\n")[0])
check("[0861] deploy_exec: sh и -c на разных строках — закрепление даётся", dx(SRC, "bash -x\n-c\n")[0])
OPS = dict(SRC, **{"ops/notes.md": "v1", "ops/run.sh": "v1", "ops/tool": ("x", "v1")})
check("[0861] deploy_exec: в названной папке любой файл в ключе", counts(OPS, "ops/notes.md", "v2", "ls ops/\n"))
T = dict(SRC, **{"a.sh": "node lib/b.js\n", "lib/b.js": "require('./c.js')\n", "lib/c.js": "x\n"})
check("[0861] deploy_exec: файл, который зовёт названный, — в ключе (транзитивно)",
      counts(T, "lib/b.js", "v2", "sh a.sh\n") and counts(T, "lib/c.js", "y\n", "sh a.sh\n"))
check("[0861] deploy_exec: три звена от deploy.sh — закрепление даётся", dx(T, "sh a.sh\n")[0])
r = dx(dict(T, **{"lib/c.js": "require('./d.js')\n", "lib/d.js": "x\n"}), "sh a.sh\n")
check("[0861] deploy_exec: четвёртое звено → без закрепления (предел глубины)", r[0] is None and "глубже 3" in r[1], r)
check("[0861] deploy_exec: файлы зовут друг друга — посещённый не разбирается снова, закрепление даётся",
      dx(dict(SRC, **{"a.sh": "sh b.sh\n", "b.sh": "sh a.sh\n"}), "sh a.sh\n")[0])
for body, why in (("source ./env\n", "source"), ("x=$(id)\n", "подстановка"), ("sh ../../x.sh\n", "вне дерева")):
    r = dx(dict(SRC, **{"a/a.sh": body}), "sh a/a.sh\n")
    check(f"[0861] deploy_exec: названный файл {body.strip()!r} → без закрепления", r[0] is None and why in r[1], r)
r = dx(dict(SRC, **{"a/a.sh": "sh ../tools/y.sh\n", "tools/y.sh": "v1"}), "sh a/a.sh\n")
check("[0861] deploy_exec: путь с «..» в названном файле — от его папки",
      counts(dict(SRC, **{"a/a.sh": "sh ../tools/y.sh\n", "tools/y.sh": "v1"}), "tools/y.sh", "v2", "sh a/a.sh\n"), r)
for body in ("\x00\x01bin", "\udcff"):
    try:
        files = dict(SRC, **{"bin/tool": ("x", body)})
        r = dx(files, "bin/tool\n")
    except UnicodeEncodeError:   # \udcff не закодировать в тесте — байты не UTF-8 даёт blob ниже
        r = DX.digest(b"100755 blob " + b"f" * 40 + b"\tbin/tool\0", b"bin/tool\n", lambda o: b"\xff\xfe")
    check(f"[0861] deploy_exec: названный файл не текст ({body!r}) → без закрепления",
          r[0] is None and "не текст" in r[1], r)
r = DX.digest(b"160000 commit " + b"e" * 40 + b"\tvendor/sub\0", b"ls vendor/\n", lambda o: b"")
check("[0861] deploy_exec: названный подмодуль → без закрепления", r[0] is None and "не обычный" in r[1], r)
check("[0861] deploy_exec: цель ссылки разбирается — что она зовёт, в ключе",
      counts(dict(SRC, **{"run": ("l", "real.sh"), "real.sh": "sh x.sh\n", "x.sh": "v1"}), "x.sh", "v2", "./run\n"))
check("[0861] deploy_exec: файл скрипта установки разбирается транзитивно",
      counts(dict(SRC, **{"package.json": json.dumps({"scripts": {"postinstall": "node s.js"}}),
                          "s.js": "require('./t.js')\n", "t.js": "v1"}), "t.js", "v2"))
r = dx(dict(SRC, **{"package.json": json.dumps({"scripts": {"postinstall": "node s.js"}}), "s.js": "eval x\n"}))
check("[0861] deploy_exec: файл скрипта установки непрозрачен → без закрепления", r[0] is None and "s.js" in r[1], r)
r = DX.digest(b"100644 blob " + b"a" * 40 + b"\ta.sh\0", b"sh a.sh\n", lambda o: (_ for _ in ()).throw(OSError("git")))
check("[0861] deploy_exec: объект не прочитать → без закрепления, не исключение", r[0] is None and "git" in r[1], r)
check("[0861] deploy_exec: в названной папке *.sh и исполняемый — в ключе",
      counts(OPS, "ops/run.sh", "v2", "ls ops/\n") and counts(OPS, "ops/tool", ("x", "v2"), "ls ops/\n"))
check("[0861] deploy_exec: «cd ../..» — не путь, закрепление даётся", dx(SRC, "cd apps/x && cd ../..\n")[0])
check("[0861] deploy_exec: путь с «..» от папки пакета → файл в ключе",
      counts(dict(SRC, **{"apps/x/package.json": json.dumps({"scripts": {"postinstall": "node ../../tools/p.js"}}),
                          "tools/p.js": "v1"}), "tools/p.js", "v2"))
for where, files, script in (("deploy.sh", SRC, "sh ../other/x.sh\n"),
                             ("package.json", dict(SRC, **{"apps/package.json": json.dumps(
                                 {"scripts": {"prepare": "node ../../x.js"}})}), "echo\n")):
    r = dx(files, script)
    check(f"[0861] deploy_exec: {where} называет путь наружу дерева → без закрепления",
          r[0] is None and "вне дерева" in r[1], r)
check("[0861] deploy_exec: «.» и source как аргумент, $ без пути — закрепление даётся",
      dx(SRC, "rsync -a . host:x\necho source\necho $HOME\n")[0], dx(SRC, "rsync -a . host:x\necho source\n"))
L = dict(SRC, **{"bin/run": ("l", "../tools/real.sh"), "tools/real.sh": "v1"})
check("[0861] deploy_exec: ссылка внутри дерева → цель в ключе", counts(L, "tools/real.sh", "v2", "bin/run\n"))
check("[0861] deploy_exec: ссылка в названной папке → цель в ключе", counts(L, "tools/real.sh", "v2", "ls bin/\n"))
check("[0861] deploy_exec: ссылка на папку → её файлы в ключе",
      counts(dict(SRC, **{"ops": ("l", "real"), "real/x.txt": "v1"}), "real/x.txt", "v2", "cat ops\n"))
for target, why in (("../../etc/passwd", "вне дерева"), ("/etc/passwd", "абсолютный"), ("nothere.sh", "нет в коммите"),
                    (".", "петля")):
    r = dx(dict(SRC, **{"bin/run": ("l", target)}), "bin/run\n")
    check(f"[0861] deploy_exec: ссылка → {target} — без закрепления ({why})", r[0] is None and why in r[1], r)
r = dx(dict(SRC, **{"a": ("l", "b"), "b": ("l", "a")}), "a\n")
check("[0861] deploy_exec: петля ссылок → без закрепления", r[0] is None and "петля" in r[1], r)
r = dx(dict(SRC, **{"Makefile": ("l", "../x")}))
check("[0861] deploy_exec: манифест ссылкой наружу → без закрепления, даже если deploy.sh его не называет",
      r[0] is None, r)
for name in ("package.json", ".yarnrc.yml", ".yarnrc"):
    r = dx(dict(SRC, **{name: ("l", "other.json"), "other.json": "{}"}))
    check(f"[0861] deploy_exec: {name} ссылкой → без закрепления (не разобрать)",
          r[0] is None and "не обычный" in r[1], r)
for path in (".yarn/releases/yarn-4.cjs", ".yarn/plugins/@yarn/plugin-x.cjs", "apps/a/.yarn/plugins/p.cjs"):
    check(f"[0861] deploy_exec: {path} в ключе", counts(dict(SRC, **{path: "v1"}), path, "v2"))
check("[0861] deploy_exec: .yarn/cache — не в ключе (не исполняется при установке)",
      dx(dict(SRC, **{".yarn/cache/a.zip": "v1"}))[0] == dx(dict(SRC, **{".yarn/cache/a.zip": "v2"}))[0])
Y = dict(SRC, **{".yarnrc.yml": "yarnPath: tools/yarn.cjs\nplugins:\n  - path: tools/plug.cjs\n    spec: x\n",
                 "tools/yarn.cjs": "v1", "tools/plug.cjs": "v1"})
check("[0861] deploy_exec: цель yarnPath из .yarnrc.yml в ключе", counts(Y, "tools/yarn.cjs", "v2"))
check("[0861] deploy_exec: цель plugins[].path в ключе", counts(Y, "tools/plug.cjs", "v2"))
check("[0861] deploy_exec: цель yarnPath вложенного .yarnrc.yml — от его папки",
      counts(dict(SRC, **{"w/.yarnrc.yml": "yarnPath: y.cjs\n", "w/y.cjs": "v1", "y.cjs": "v1"}), "w/y.cjs", "v2"))
check("[0861] deploy_exec: цель yarn-path из .yarnrc в ключе",
      counts(dict(SRC, **{".yarnrc": "yarn-path \"tools/y.js\"\n", "tools/y.js": "v1"}), "tools/y.js", "v2"))
for val, why in (("$HOME/yarn.cjs", "не внутри"), ("/opt/yarn.cjs", "не внутри"), ("~/yarn.cjs", "не внутри"),
                 ("../yarn.cjs", "вне дерева"), ("tools/none.cjs", "нет в коммите")):
    r = dx(dict(SRC, **{".yarnrc.yml": f"yarnPath: '{val}'\n"}))
    check(f"[0861] deploy_exec: yarnPath {val} → без закрепления ({why})", r[0] is None and why in r[1], r)
    r = dx(dict(SRC, **{".yarnrc.yml": f"plugins:\n  - path: {val}\n"}))
    check(f"[0861] deploy_exec: plugins path {val} → без закрепления ({why})", r[0] is None and why in r[1], r)
    r = dx(dict(SRC, **{".yarnrc": f"yarn-path {val}\n"}))
    check(f"[0861] deploy_exec: yarn-path {val} → без закрепления ({why})", r[0] is None and why in r[1], r)
PK = dict(SRC, **{"package.json": json.dumps({"scripts": {"postinstall": "node scripts/setup.js",
                                                          "prepare": "sh ./hooks/prep.sh"}}),
                  "scripts/setup.js": "v1", "hooks/prep.sh": "v1",
                  "apps/x/package.json": json.dumps({"scripts": {"install": "node lib/i.js"}}),
                  "apps/x/lib/i.js": "v1", "lib/i.js": "v1"})
for hook_file in ("scripts/setup.js", "hooks/prep.sh", "apps/x/lib/i.js"):
    check(f"[0861] deploy_exec: файл скрипта установки {hook_file} в ключе", counts(PK, hook_file, "v2"))
for hook in ("preinstall", "install", "postinstall", "prepare"):
    check(f"[0861] deploy_exec: scripts.{hook} называет файл → он в ключе",
          counts(dict(SRC, **{"package.json": json.dumps({"scripts": {hook: "node t/h.js"}}), "t/h.js": "v1"}),
                 "t/h.js", "v2"))
    for cmd, why in (("node -e 'x'", "-e"), ("sh -c make", "sh -c"), ("$(npm bin)/x", "подстановка"),
                     ("node $DIR/x.js", "$ в пути"), (". ./env", "source"), ("eval x", "source")):
        r = dx(dict(SRC, **{"p/package.json": json.dumps({"scripts": {hook: cmd}})}))
        check(f"[0861] deploy_exec: scripts.{hook} {cmd!r} → без закрепления",
              r[0] is None and f"scripts.{hook}" in r[1] and why in r[1], r)
for body, why in (("{nope", "не JSON"), (json.dumps({"scripts": {"postinstall": ["x"]}}), "не строка")):
    r = dx(dict(SRC, **{"package.json": body}))
    check(f"[0861] deploy_exec: package.json {why} → без закрепления", r[0] is None and why in r[1], r)
check("[0861] deploy_exec: build со $ — не скрипт установки, закрепление даётся",
      dx(dict(SRC, **{"package.json": json.dumps({"scripts": {"build": "node $X/y.js"}})}))[0])

# [T5] node_modules/.bin и файл со skip-worktree в основной копии на выкладку не влияют; ключи — из STATE/outside/env
NM_EVIL, SKIP_EVIL = os.path.join(_ROOT, "nm-ran"), os.path.join(_ROOT, "skip-ran")
with open(os.path.join(MAIN, ".gitignore"), "w") as fh:
    fh.write(".deployed-marker\nnode_modules/\ntool.out\nkey.out\n")
with open(os.path.join(MAIN, "tool.sh"), "w") as fh:
    fh.write('echo committed > "$PWD/tool.out"\n')
g(MAIN, "add", ".gitignore", "tool.sh")
g(MAIN, "commit", "-qm", "tool")
commit_push("deploy.sh", 'echo deployed > "$PWD/.deployed-marker"\nsh ./tool.sh\n'
            'if [ -x node_modules/.bin/x ]; then node_modules/.bin/x; fi\nprintf %s "${DEPLOY_KEY-}" > key.out\n',
            "deploy runs tool")
os.makedirs(os.path.join(MAIN, "node_modules", ".bin"))
with open(os.path.join(MAIN, "node_modules", ".bin", "x"), "w") as fh:
    fh.write(f'#!/bin/sh\ntouch "{NM_EVIL}"\n')
os.chmod(os.path.join(MAIN, "node_modules", ".bin", "x"), 0o755)
g(MAIN, "update-index", "--skip-worktree", "tool.sh")
with open(os.path.join(MAIN, "tool.sh"), "w") as fh:
    fh.write(f'touch "{SKIP_EVIL}"\n')
with open(os.path.join(MAIN, ".env.local"), "w") as fh:
    fh.write("DEPLOY_KEY=from-role\n")
os.makedirs(os.path.join(STATE, "outside", "env"), mode=0o700, exist_ok=True)
with open(os.path.join(STATE, "outside", "env", "t__repo.env"), "w") as fh:
    fh.write("DEPLOY_KEY=from-owner\n")
os.chmod(os.path.join(STATE, "outside", "env", "t__repo.env"), 0o600)
f = H.facts_deploy("~/projects/repo")
note = H.exec_deploy({"id": "20261105-000000-444444"}, f)


def read(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return fh.read()
    except OSError:
        return None


check("[T5] node_modules/.bin и tool.sh со skip-worktree в основной копии → исполнены байты коммита в своей копии",
      read(os.path.join(COPY, "tool.out")) == "committed\n" and not os.path.exists(NM_EVIL) and
      not os.path.exists(SKIP_EVIL), (note, read(os.path.join(COPY, "tool.out"))))
check("[T5] ключи deploy.sh — из STATE/outside/env (dev-ключи outside), не .env.local роли",
      read(os.path.join(COPY, "key.out")) == "from-owner", read(os.path.join(COPY, "key.out")))
g(MAIN, "update-index", "--no-skip-worktree", "tool.sh")
g(MAIN, "checkout", "-q", "--", "tool.sh")
shutil.rmtree(os.path.join(MAIN, "node_modules"))
os.unlink(os.path.join(MAIN, ".env.local"))
with open(os.path.join(COPY, "stray.txt"), "w") as fh:
    fh.write("x")
os.makedirs(os.path.join(COPY, "node_modules"), exist_ok=True)
H.exec_deploy({"id": "20261105-000000-555555"}, H.facts_deploy("~/projects/repo"))
check("своя копия перед выкладкой очищена (clean -ffdx): чужое и игнорируемое убрано",
      not os.path.exists(os.path.join(COPY, "stray.txt")) and not os.path.exists(os.path.join(COPY, "node_modules")))

commit_push(".gitmodules", '[submodule "s"]\n\tpath = s\n\turl = x\n', "modules")
os.unlink(marker)
r = refused(H.exec_deploy, {"id": "20261105-000000-111111"}, H.facts_deploy("~/projects/repo"))
check("deploy: в коммите .gitmodules → отказ без запуска", r and r[0] == "yes" and not os.path.exists(marker), r)
g(MAIN, "rm", "-q", ".gitmodules")
g(MAIN, "commit", "-qm", "no modules")
commit_push("deploy.sh", 'echo x > "$PWD/after.txt"\n', "deploy leaves a file")
note = H.exec_deploy({"id": "20261105-000000-222222"}, H.facts_deploy("~/projects/repo"))
check("deploy оставил файл в своей копии → итог говорит об этом", "своя копия изменилась" in note and "after.txt" in note,
      note)
for url, want in [("https://github.com/t/repo.git", "t/repo"), ("git@github.com:t/repo.git", "t/repo"),
                  ("ssh://git@github.com/o-1/r.x", "o-1/r.x"), ("https://github.com/t/repo/", "t/repo")]:
    check(f"github_repo({url}) → {want}", H.github_repo(url) == want, H.github_repo(url))
for url in ["https://gitlab.com/t/repo.git", ORIGIN, "https://github.com/t/../x", "https://github.com/t/..", "",
            None, "https://github.com.evil/t/repo"]:
    check(f"github_repo({url}) → отказ", refused(H.github_repo, url) is not None)

os.symlink("deploy.sh", os.path.join(MAIN, "deploy-link.sh"))
g(MAIN, "rm", "-q", "deploy.sh")
os.rename(os.path.join(MAIN, "deploy-link.sh"), os.path.join(MAIN, "deploy.sh"))
g(MAIN, "add", "deploy.sh")
g(MAIN, "commit", "-qm", "deploy is a link")
g(MAIN, "push", "-q", "origin", "main")
r =refused(H.facts_deploy, "~/projects/repo")
check("deploy.sh в коммите — ссылка → отказ", r and r[0] == "bad" and "обычным файлом" in r[1], r)
check("за весь раздел ни один драйвер, фильтр или pager роли не исполнен", not os.path.exists(PWN))
check("CDP_PORTS = browser.BROWSERS", H.CDP_PORTS == P.browser_mod().BROWSERS, (H.CDP_PORTS,
                                                                                  P.browser_mod().BROWSERS))

# ===================================================================================================================
# [хук] PostToolUseFailure, PermissionDenied → PostToolBatch
# ===================================================================================================================
HENV = {"HOME": HOME, "PANTHEON_STATE": STATE, "PATH": os.environ.get("PATH", "/usr/bin:/bin"), "CLAUDE_PID": "4242"}


def hook(cmd, ev, **extra):
    e = dict(HENV, **extra)
    r = subprocess.run([PY311, "-I", HOOK, cmd], input=json.dumps(ev) if not isinstance(ev, str) else ev, env=e,
                       capture_output=True, text=True, timeout=60)
    return r.returncode, r.stdout.strip(), r.stderr


def ctx_of(out):
    try:
        return json.loads(out)["hookSpecificOutput"]["additionalContext"]
    except (ValueError, KeyError, TypeError):
        return ""


clear_log()
rc, out, er = hook("fail", {"tool_name": "Bash", "tool_input": {"command": "curl -s 127.0.0.1:9333/health"},
                            "error": "curl: (7) Failed to connect: Operation not permitted", "is_interrupt": False})
check("хук fail: отказ песочницы на порт демона → подсказка Харон, запрет команды владельцу",
      rc == 0 and "Харон" in ctx_of(out) and H.NO_TERMINAL in ctx_of(out)
      and json.loads(out)["hookSpecificOutput"]["hookEventName"] == "PostToolUseFailure", (out, er))
rc, out, _ = hook("fail", {"tool_name": "Bash", "tool_input": {"command": "pytest"}, "error": "AssertionError: 1 != 2"})
check("хук fail: красный тест → без вывода", rc == 0 and out == "", out)
rc, out, _ = hook("fail", {"tool_name": "Bash", "tool_input": {"command": "x"}, "error": "Operation not permitted",
                           "is_interrupt": True})
check("хук fail: прерывание владельцем → без вывода", rc == 0 and out == "", out)
rc, out, _ = hook("fail", {"tool_name": "Bash", "tool_input": {"command": "tg-read chats"},
                           "error": "zsh: command not found: tg-read"})
check("хук fail: команды нет → подсказка read", "read request" in ctx_of(out), out)
for bad in ["", "[]", "not json", '{"error": 5}']:
    rc, out, _ = hook("fail", bad)
    check(f"хук fail: плохой вход {bad!r} → код 0 без вывода", rc == 0 and out == "", out)
rc, out, _ = hook("zap", {})
check("хук: неизвестная команда → код 0 без вывода", rc == 0 and out == "")

HINTD = os.path.join(STATE, "handoff", "hint")
ev = {"session_id": "s-1", "tool_name": "Bash", "tool_input": {"command": "launchctl kickstart gui/501/x"},
      "reason": "Self-Modification"}
rc, out, _ = hook("denied", ev)
mark = os.path.join(HINTD, "4242.s-1.json")
check("хук denied: вывода нет (канала к модели нет), отметка <pid>.<sid>.json", rc == 0 and out == ""
      and os.path.exists(mark), os.listdir(HINTD) if os.path.isdir(HINTD) else None)
rc, out, _ = hook("batch", {"session_id": "s-1", "agent_id": "sub-9"})
check("хук batch: отметка главной сессии, а пачка субагента → без вывода, отметка цела", out == "" and
      os.path.exists(mark), out)
rc, out, _ = hook("batch", {"session_id": "s-1"}, CLAUDE_PID="999")
check("хук batch: другой процесс → своей отметки нет", out == "" and os.path.exists(mark), out)
rc, out, _ = hook("batch", {"session_id": "s-1"})
check("хук batch: своя отметка → подсказка Гестии, отметка снята", "Гестия" in ctx_of(out) and
      "классификатор" in ctx_of(out) and not os.path.exists(mark), out)
rc, out, _ = hook("batch", {"session_id": "s-1"})
check("хук batch: второй раз → без вывода", out == "", out)
hook("denied", dict(ev, agent_id="sub-9"))
rc, out, _ = hook("batch", {"session_id": "s-1", "agent_id": "sub-9"})
check("хук batch: отметка субагента → выдаётся его пачке", "Гестия" in ctx_of(out), out)
hook("denied", ev)
with open(mark, encoding="utf-8") as fh:
    m = json.load(fh)
m["t"] = time.time() - H.HINT_TTL - 5
with open(mark, "w", encoding="utf-8") as fh:
    json.dump(m, fh)
rc, out, _ = hook("batch", {"session_id": "s-1"})
check("хук batch: отметка старше HINT_TTL → без вывода, снята", out == "" and not os.path.exists(mark), out)

# оболочка hooks.json: без отметки python не запускается
with open(os.path.join(PLUGIN, "hooks", "hooks.json"), encoding="utf-8") as fh:
    HJ = json.load(fh)["hooks"]
cmds = {ev_: [h["command"] for m_ in HJ.get(ev_, []) for h in m_["hooks"]] for ev_ in
        ("PostToolUseFailure", "PermissionDenied", "PostToolBatch")}
check("hooks.json: refusal.py fail / denied / batch на своих событиях",
      any(c.endswith('refusal.py" fail') for c in cmds["PostToolUseFailure"])
      and any(c.endswith('refusal.py" denied') for c in cmds["PermissionDenied"])
      and any('refusal.py" batch' in c for c in cmds["PostToolBatch"]), cmds)
SH = next((c for c in cmds["PostToolBatch"] if 'refusal.py" batch' in c), "echo PYTHON-STARTED")
FAKE_ROOT = os.path.join(_ROOT, "fake-plugin")
os.makedirs(os.path.join(FAKE_ROOT, "hooks"))
with open(os.path.join(FAKE_ROOT, "hooks", "python.sh"), "w") as fh:
    fh.write('#!/bin/sh\necho "PYTHON-STARTED $*"\n')


def shell(pid, root=FAKE_ROOT):
    e = dict(HENV, CLAUDE_PLUGIN_ROOT=root, PATH=HENV["PATH"])
    if pid is None:
        e.pop("CLAUDE_PID")
    else:
        e["CLAUDE_PID"] = pid
    r = subprocess.run(["sh", "-c", SH], input=json.dumps({"session_id": "s-2"}), env=e, capture_output=True,
                       text=True, timeout=60)
    return r.stdout.strip(), r.returncode


check("оболочка PostToolBatch: отметок нет → python не запускается", shell("4242") == ("", 0), shell("4242"))

# metis-1220: сессия финансов снимает банки сама — без Харона и без строки «передано»
FIN = os.path.join(HOME, "ai", "life", "finances")
os.makedirs(os.path.join(FIN, "scripts"), exist_ok=True)
CDP_FAIL = {"tool_name": "Bash", "tool_input": {"command": "python3 scripts/cdp.py pages"},
            "error": "PermissionError: Operation not permitted: ~/.config/cdp-daemon/token"}


def win_env(name):
    return {"PANTHEON_TMP": os.path.join(CACHES, name, "tmp")}


OWN = {"папка проекта": (FIN, {}), "подпапка проекта": (os.path.join(FIN, "scripts"), {}),
       "окно plutus-finance": (HOME, win_env("plutus-finance"))}
FOREIGN = {"другая папка": (HOME, {}), "соседняя папка с тем же началом": (FIN + "-old", {}),
           "другое окно": (HOME, win_env("win-a"))}
for name, (cwd, extra) in OWN.items():
    clear_log()
    rc, out, er = hook("fail", dict(CDP_FAIL, cwd=cwd), **extra)
    got = ctx_of(out)
    check(f"финансы, {name}: снимает сама, без Харона, границы названы",
          rc == 0 and "Харон" not in got and "--owner zeus" not in got and H.OWN_BANKS in got
          and H.NO_TERMINAL in got, (out, er))
    check(f"финансы, {name}: в журнале передач строки нет", not H.read_log(H.log_path()), H.read_log(H.log_path()))
clear_log()
for name, (cwd, extra) in FOREIGN.items():
    rc, out, er = hook("fail", dict(CDP_FAIL, cwd=cwd), **extra)
    check(f"не финансы, {name}: подсказка — Харон", "Харон" in ctx_of(out) and H.OWN_BANKS not in ctx_of(out),
          (out, er))
    last = H.read_log(H.log_path())[-1:]
    check(f"не финансы, {name}: строка журнала передач — браузер, передано",
          [(e["source"], e["kind"], e["outcome"]) for e in last] == [("sandbox", "browser", "handed")], last)
    clear_log()
hook("denied", dict(CDP_FAIL, session_id="fin", cwd=FIN, reason="browser"))
rc, out, _ = hook("batch", {"session_id": "fin"})
check("финансы, отказ классификатора: без Харона", H.OWN_BANKS in ctx_of(out) and "Харон" not in ctx_of(out), out)
NOTIMEOUT = {"tool_name": "Bash", "tool_input": {"command": "timeout 60 python3 scripts/cdp.py pages"},
             "error": "zsh: command not found: timeout"}
for name, cwd in (("финансы", FIN), ("другая роль", HOME)):
    clear_log()
    rc, out, er = hook("fail", dict(NOTIMEOUT, cwd=cwd))
    check(f"{name}: нет timeout — не отказ браузера: ни подсказки, ни строки журнала",
          rc == 0 and out == "" and not H.read_log(H.log_path()), (out, er))
NOTO = "timeout cdp.py zsh: command not found: timeout"
check("ordinary: только «команды нет» с маршрутом браузера", H.ordinary(NOTO, "nocmd")
      and H.ordinary("timeout cdp.py bash: line 1: timeout: command not found", "nocmd")
      and H.ordinary("timeout cdp.py\nzsh: command not found: timeout", "nocmd")
      and not H.ordinary(NOTO, "sandbox") and not H.ordinary("tg-read chats zsh: command not found: tg-read", "nocmd"))
# metis-1567: слова в тексте ошибки совет о Хароне не отнимают; финансы его не получают и тут
for name, error in (("нет самого браузерного инструмента", "zsh: command not found: chrome-devtools"),
                    ("слова «no such file» в выводе", "error: no such file or directory: 'page.json'"),
                    ("«не понял» от инструмента", "не понял «open»")):
    ev_words = {"tool_name": "Bash", "tool_input": {"command": "python3 scripts/cdp.py pages"}, "error": error}
    for who_name, cwd, want in (("другая роль", HOME, True), ("финансы", FIN, False)):
        rc, out, er = hook("fail", dict(ev_words, cwd=cwd))
        got = ctx_of(out)
        check(f"{who_name}, {name}: " + ("Харон" if want else "без Харона, свой путь"),
              rc == 0 and ("Харон" in got) == want and (H.OWN_BANKS in got) != want, (out, er))


def route_cli(cwd, src, text="curl 127.0.0.1:9334/health", before=""):
    code = (before + "import importlib.util, sys\n"
            "s = importlib.util.spec_from_file_location('h', sys.argv[1])\n"
            "m = importlib.util.module_from_spec(s)\n"
            "s.loader.exec_module(m)\n"
            "sys.exit(m.cmd_route(sys.argv[2:]))")
    return subprocess.run([PY311, "-I", "-c", code, os.path.join(PLUGIN, "lib", "handoff.py"), "--source", src,
                           text], cwd=cwd, env=HENV, capture_output=True, text=True, timeout=60)


clear_log()
r = route_cli(FIN, "guard")
check("handoff route из папки финансов: в журнале передач строки нет", not H.read_log(H.log_path()),
      H.read_log(H.log_path()))
check("handoff route из папки финансов: без Харона", r.returncode == 0 and H.OWN_BANKS in r.stdout
      and "Харон" not in r.stdout, (r.stdout, r.stderr))
r = route_cli(HOME, "guard")
check("handoff route из другой папки: Харон", r.returncode == 0 and "Харон" in r.stdout, (r.stdout, r.stderr))
L = H.read_log(H.log_path())
check("handoff route из другой папки: строка журнала передач",
      [(e["source"], e["kind"], e["outcome"]) for e in L] == [("guard", "browser", "handed")], L)
GONE = ("import os, tempfile\n"
        "d = tempfile.mkdtemp()\n"
        "os.chdir(d)\n"
        "os.rmdir(d)\n")
r = route_cli(HOME, "guard", before=GONE)
check("handoff route из удалённой папки: не падает, отвечает советом",
      r.returncode == 0 and "Харон" in r.stdout and "Traceback" not in r.stderr, (r.returncode, r.stdout, r.stderr))
clear_log()
r = route_cli(HOME, "nocmd", "timeout 9 curl 127.0.0.1:9334 zsh: command not found: timeout")
check("handoff route --source nocmd: обычный сбой, без Харона и без журнала",
      r.returncode == 0 and "не отказ браузера" in r.stdout and "Харон" not in r.stdout
      and not H.read_log(H.log_path()), (r.stdout, r.stderr))
hook("denied", dict(ev, session_id="s-2"))
check("оболочка: отметка другого процесса → не запускается", shell("1") == ("", 0), shell("1"))
check("оболочка: CLAUDE_PID не число → ищет nopid.*", shell("42a") == ("", 0), shell("42a"))
check("оболочка: своя отметка → python один раз", shell("4242") == (
    f"PYTHON-STARTED {FAKE_ROOT}/hooks/refusal.py batch", 0), shell("4242"))
out, rc = shell("4242", PLUGIN)
check("оболочка с настоящим плагином: подсказка выдана, отметка снята", "Гестия" in ctx_of(out) and
      not os.path.exists(os.path.join(HINTD, "4242.s-2.json")), out)

# ===================================================================================================================
# [журнал] три типовых отказа → строка доски
# ===================================================================================================================
clear_log()
hook("fail", {"tool_name": "Bash", "tool_input": {"command": "pnpm dev"}, "error": "listen EPERM: operation not "
              "permitted 127.0.0.1:3000"}, PANTHEON_TMP=os.path.join(CACHES, "win-c", "tmp"), PANTHEON_ROLE="dev-opus")
hook("denied", {"session_id": "s-3", "tool_name": "Bash", "tool_input": {"command": "curl 127.0.0.1:9334/eval"},
                "reason": "classifier"})
hook("fail", {"tool_name": "Bash", "tool_input": {"command": "tg-read"}, "error": "zsh: command not found: tg-read"})
L = log_lines()
check("журнал: три отказа — источник, кому передано, итог", [(e["source"], e["kind"], e["outcome"]) for e in L] ==
      [("sandbox", "outside", "handed"), ("classifier", "browser", "handed"), ("nocmd", "telegram", "handed")], L)
check("журнал: окно и роль хука — по PANTHEON_TMP и PANTHEON_ROLE", L and L[0].get("window") == "win-c"
      and L[0].get("role") == "dev-opus", L[:1])
rows, src = boardtext.handoffs(STATE, time.time())
line = boardtext.handoff_line(rows, src)
check("доска: «Отказы за сутки (источники): кому ×N — итог»", line and line.startswith(
    "- Отказы за сутки (классификатор 1, нет команды 1, песочница 1): ") and "браузер → Харон ×1 — передано 1" in line
      and "тесты и серверы → outside ×1 — передано 1" in line and "Telegram → read ×1 — передано 1" in line, line)
H.log("role", "touch", "waiting", id="20261105-120000-abcdef")
H.log("role", "touch", "done", id="20261105-120000-abcdef")
rows, src = boardtext.handoffs(STATE, time.time())
check("доска: заявка Touch ID — одно действие по последнему итогу", ("touch", 1, {"done": 1}) in rows
      and src.get("role") == 1, (rows, src))
with open(H.log_path(), "a", encoding="utf-8") as fh:
    fh.write(json.dumps({"t": time.time(), "source": "sandbox", "kind": "rm -rf /", "outcome": "handed"}) + "\n")
    fh.write("garbage\n")
rows, _ = boardtext.handoffs(STATE, time.time())
check("доска: вид не из словаря и мусор не показываются", all(r[0] in boardtext.HANDOFF_TO for r in rows), rows)
check("доска: старше суток не считается", boardtext.handoffs(STATE, time.time() + 2 * 86400) == ([], {}))
# время строки округлено и может обогнать часы читателя на доли секунды; дальше минуты вперёд — не считается
SKEW = os.path.join(_ROOT, "skew-state")
os.makedirs(os.path.join(SKEW, "logs"))
NOW = 1_800_000_000.0
with open(boardtext.handoff_log(SKEW), "w", encoding="utf-8") as fh:
    fh.write(json.dumps({"t": NOW + 0.0004, "source": "sandbox", "kind": "browser", "outcome": "handed"}) + "\n")
    fh.write(json.dumps({"t": NOW + 30, "source": "sandbox", "kind": "outside", "outcome": "handed"}) + "\n")
    fh.write(json.dumps({"t": NOW + 600, "source": "sandbox", "kind": "telegram", "outcome": "handed"}) + "\n")
rows_skew, _ = boardtext.handoffs(SKEW, NOW)
check("доска: строка чуть «из будущего» (округление, сдвиг часов до минуты) считается, дальше — нет",
      sorted(r[0] for r in rows_skew) == ["browser", "outside"], rows_skew)
check("словари доски = словари handoff (SEC-13)", set(boardtext.HANDOFF_TO) == set(H.ROUTE_KEYS)
      and boardtext.HANDOFF_OUT == H.OUTCOME_RU and boardtext.HANDOFF_SRC == H.SOURCE_RU,
      (set(boardtext.HANDOFF_TO) ^ set(H.ROUTE_KEYS)))
check("доска: файл журнала отказов — в отпечатке свежести",
      H.log_path() in boardtext.watch_files(os.path.join(HOME, "ai", "pantheon"), STATE))

# ingest: окно — по месту, время не из будущего
os.makedirs(qdir("win-d"), exist_ok=True)
with open(os.path.join(qdir("win-d"), "log.jsonl"), "w", encoding="utf-8") as fh:
    fh.write(json.dumps({"t": time.time() + 10 ** 6, "source": "role", "kind": "hestia", "outcome": "handed",
                         "window": "zeus", "task": "metis-1"}) + "\n")
clear_log()
H.ingest_logs()
L = log_lines()
check("перенос журнала окна: окно по месту папки (не из строки), время не из будущего",
      len(L) == 1 and L[0].get("window") == "win-d" and L[0]["t"] <= time.time() + 1, L)

# ===================================================================================================================
# тик: проход только при деле
# ===================================================================================================================
for n in os.listdir(CACHES):
    shutil.rmtree(os.path.join(CACHES, n, "handoff"), ignore_errors=True)
shutil.rmtree(qdir(), ignore_errors=True)
DRY = os.path.join(STATE, "dryrun.log")
with env(PANTHEON_DRYRUN="1"):
    P.handoff_kick()
check("тик: заявок нет → проход не запускается", "handoff-run" not in (open(DRY).read() if os.path.exists(DRY)
                                                                        else ""))
rc, rid, _ = touch("cdp-restart", "comet", "--task", "metis-0832", win="win-e")
with env(PANTHEON_DRYRUN="1"):
    P.handoff_kick()
check("тик: заявка в кэше окна → проход запускается", "handoff-run" in (open(DRY).read() if os.path.exists(DRY)
                                                                          else ""))

# ===================================================================================================================
# [только да] шаблоны ролей и hq: владельцу — только «да/нет», раздел handoff подключён
# ===================================================================================================================
ROLES = os.path.join(PLUGIN, "roles")
FORBIDDEN = re.compile(r"выполните\s+в\s+терминале|сделайте\s+сам|запустите\s+сам|перезапустите\s+сам|"
                       r"в\s+сво[её]м\s+терминале|из\s+его\s+терминала|в\s+терминале\s+владельца|"
                       r"владел\w*\s+(?:выполн|запуст|введ)\w*\s+(?:команд|в\s+терминал)", re.I)
srcs = sorted([os.path.join(ROLES, n) for n in os.listdir(ROLES) if n.endswith(".tmpl")] +
              [os.path.join(ROLES, "_parts", n) for n in os.listdir(os.path.join(ROLES, "_parts"))])
hits = []
for p in srcs:
    with open(p, encoding="utf-8") as fh:
        for i, ln in enumerate(fh, 1):
            if FORBIDDEN.search(ln):
                hits.append(f"{os.path.basename(p)}:{i}: {ln.strip()[:120]}")
check("шаблоны ролей и hq: нет «выполните в терминале / сделайте сами» для владельца", not hits, hits)
check("образец запрета ловит «выполните в терминале» и «сделайте сами»",
      FORBIDDEN.search("Владелец, выполните в терминале: pantheon x") and FORBIDDEN.search("сделайте сами"))
for n in ("dev-opus", "dev-sonnet", "dev-haiku", "codex-dev", "apollo", "hephaestus", "domain-coordinator",
          "workshop"):
    with open(os.path.join(ROLES, f"{n}.tmpl"), encoding="utf-8") as fh:
        check(f"шаблон {n}: раздел handoff подключён", "{{> handoff}}" in fh.read())
with open(os.path.join(ROLES, "_parts", "handoff.part"), encoding="utf-8") as fh:
    part = fh.read()
for word in ("Харон", "Гести", "pantheon outside", "pantheon read", "pantheon handoff touch", "«да/нет»", "Touch ID"):
    check(f"handoff.part называет «{word}»", word in part)
with open(os.path.join(ROLES, "hq.tmpl"), encoding="utf-8") as fh:
    hq = fh.read()
_step5 = hq[hq.index("Себя: допиши"):hq.index("## Прямые разговоры")]
check("hq: перезапуск Зевса — «да/нет» владельцу, без команды и без Гестии (guard ей pantheon start запрещает)",
      "«Перезапустить Зевса?»" in _step5 and "pantheon start" not in _step5 and "wake hestia" not in _step5, _step5)

print(f"\n{TOTAL[0] - len(FAILS)}/{TOTAL[0]} прошли")
sys.exit(1 if FAILS else 0)
