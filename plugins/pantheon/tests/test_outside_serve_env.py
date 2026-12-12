# ruff: noqa: F405
"""`pantheon outside serve`: тестовая папка данных через --env и причина гашения по памяти (metis-1482 п. 2 и п. 5).

П. 5: имя сверх NEXT_PUBLIC_* проект объявляет файлом .pantheon-serve-env в своём коммите (имя на строку), значение —
путь, realpath которого внутри worktree заявки (english-coach: EN_DATA_DIR=testdata вместо живой базы владельца).
Необъявленное имя, путь вне worktree, ссылка наружу, секретоподобное и служебное имя — отказ: в окне кодом 2 без
заявки, а подмена после заявки — failed на проходе, сервер не пущен. NEXT_PUBLIC_* — как было (metis-1277).
П. 2: сторож гасит сервер по памяти — причина «память: N МБ — больше лимита …» в status, числа в итоге, строка в
журнале сервера; заметка итога serving называет лимит заранее.
Запуск: python3.14 -I tests/test_outside_serve_env.py."""
import contextlib
import io
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _outside_common import *  # noqa: F403,E402

W = "athena-x"
QD = os.path.join(CACHE, W, "outside")
OUTSIDE = os.path.join(_ROOT, "owner-data")   # «живые» данные вне worktree
os.makedirs(OUTSIDE)


def nreq():
    return len([n for n in os.listdir(QD) if n.endswith(".req.json")]) if os.path.isdir(QD) else 0


def refuse(name, *env, word=""):
    """serve с --env → отказ в окне: код 2, новой заявки нет, причина (stderr) содержит word."""
    before, buf = nreq(), io.StringIO()
    args = [a for e in env for a in ("--env", e)]
    with contextlib.redirect_stderr(buf):
        rc, _q, _rid = role_request(W, APP, "serve", *args)
    out = buf.getvalue()
    check(f"отказ в окне — {name}: код 2, заявки нет, причина «{word}»",
          rc == 2 and nreq() == before and word in out, (rc, nreq(), before, out))


def dev_starts(c):
    return [x for x in c if x["cmd"][-2:] == ["run", "dev"]]


# NEXT_PUBLIC_* — как было: файла объявления не нужно
check("path_env: только NEXT_PUBLIC_* — без файла и без путей", O.path_env({"NEXT_PUBLIC_X": "1"}, None, APP) == ({}, None))
before = len(calls())
rc, q, rid = role_request(W, APP, "serve", "--env", "NEXT_PUBLIC_FLAG=on")
serve_pass()
res = O.load_result(q, rid) or {}
_env = (dev_starts(calls()[before:]) or [{"env": {}}])[-1]["env"]
check("NEXT_PUBLIC_* без .pantheon-serve-env: сервер идёт, флаг в окружении",
      rc == 0 and res.get("state") == "serving" and _env.get("NEXT_PUBLIC_FLAG") == "on", (rc, res.get("why"), _env))
kill_all_servers()

# нет файла объявления — отказ
refuse("нет .pantheon-serve-env в коммите", "EN_DATA_DIR=testdata", word=".pantheon-serve-env")

# проект объявляет имя-путь; тестовая папка — в worktree
os.makedirs(os.path.join(APP, "testdata"))
commit(APP, {".pantheon-serve-env": "# пути для dev-сервера\nEN_DATA_DIR\nEN_CACHE_DIR  # кэш\n",
             "testdata/words.json": "[]"}, "serve-env")
os.symlink(OUTSIDE, os.path.join(APP, "outlink"))   # ссылка внутри worktree наружу

refuse("необъявленное имя", "EN_OTHER_DIR=testdata", word="имени нет")
refuse("абсолютный путь вне worktree", f"EN_DATA_DIR={OUTSIDE}", word="вне worktree")
refuse("«..» за корень worktree", "EN_DATA_DIR=../owner-data", word="вне worktree")
refuse("сам корень worktree", "EN_DATA_DIR=.", word="вне worktree")
refuse("ссылка внутри worktree наружу", "EN_DATA_DIR=outlink", word="ссылка наружу")
refuse("путь через ссылку наружу", "EN_DATA_DIR=outlink/sub", word="вне worktree")
refuse("пути нет", "EN_DATA_DIR=nope", word="нет")
refuse("секретоподобное имя", "EN_SECRET_DIR=testdata", word="похоже на секрет")
refuse("секретоподобное имя (KEY)", "API_KEY_DIR=testdata", word="похоже на секрет")
refuse("служебное имя", "NODE_OPTIONS=testdata", word="служебное")
refuse("служебное имя PATH", "PATH=testdata", word="служебное")
refuse("имя не по формату", "en_data=testdata", word="NEXT_PUBLIC_")
check("declared_env: секретоподобное имя в самом файле — отказ с номером строки",
      ".pantheon-serve-env:2" in (O.declared_env("EN_DATA_DIR\nMY_TOKEN_DIR\n")[1] or ""), O.declared_env("EN_DATA_DIR\nMY_TOKEN_DIR\n"))

# объявленное имя и путь внутри — пропуск, сервер видит realpath тестовой папки
before = len(calls())
rc, q, rid = role_request(W, APP, "serve", "--env", "EN_DATA_DIR=testdata", "--env", "NEXT_PUBLIC_FLAG=on")
serve_pass()
res = O.load_result(q, rid) or {}
_env = (dev_starts(calls()[before:]) or [{"env": {}}])[-1]["env"]
want = os.path.realpath(os.path.join(APP, "testdata"))
check("объявленный EN_DATA_DIR=testdata: сервер идёт, переменная — realpath папки в worktree, NEXT_PUBLIC_ рядом",
      rc == 0 and res.get("state") == "serving" and _env.get("EN_DATA_DIR") == want
      and _env.get("NEXT_PUBLIC_FLAG") == "on", (rc, res.get("why"), _env.get("EN_DATA_DIR"), want))
check("заметка serving называет лимит памяти и где смотреть причину",
      f"лимит памяти сервера {O.SERVER_MEM_MB} МБ" in res.get("note", "") and f"status {rid}" in res.get("note", ""),
      res.get("note"))

# сторож гасит по памяти — причина с числами в итоге, в status и в журнале сервера
port = res.get("port") or 0
_real_mem = O.SERVER_MEM_MB
O.SERVER_MEM_MB = 0
try:
    O.sweep()
finally:
    O.SERVER_MEM_MB = _real_mem
res = O.load_result(q, rid) or {}
check("память: итог stopped с причиной «память: N МБ — больше лимита 0 МБ» и полями mem_mb/limit_mb",
      res.get("state") == "stopped" and "больше лимита 0 МБ" in res.get("why", "")
      and isinstance(res.get("mem_mb"), int) and res.get("mem_mb") > 0 and res.get("limit_mb") == 0
      and f"память: {res.get('mem_mb')} МБ" in res.get("why", ""), res)
_log = res.get("log") or O.root("runs", rid + ".log")
_text = open(_log).read() if os.path.isfile(_log) else ""
check("память: строка сторожа с причиной — в журнале сервера и в хвосте итога",
      "проход серверов: сервер погашен — память:" in _text and "проход серверов: сервер погашен" in res.get("tail", ""),
      (_text[-300:], res.get("tail")))
rc, out = say(W, "status", rid)
check("status ID печатает причину гашения по памяти и хвост со строкой сторожа",
      rc == 0 and "причина: память:" in out and "больше лимита" in out and "проход серверов: сервер погашен" in out, out)
check("память: сервер снят, порт свободен", rid not in O.servers() and not port_open(port))
kill_all_servers()

# гашение по сроку: числа памяти в итог не идут
rc, q, rid = role_request(W, APP, "serve")
serve_pass()
O.sweep(t=P.now() + 10 ** 7)
res = O.load_result(q, rid) or {}
check("срок вышел: stopped без mem_mb, причина в журнале сервера тоже есть",
      res.get("state") == "stopped" and "mem_mb" not in res and "проход серверов: сервер погашен" in res.get("tail", ""), res)
kill_all_servers()

# подмена после заявки: папку заменили ссылкой наружу — проход отказывает, сервер не пущен
before = len(calls())
rc, q, rid = role_request(W, APP, "serve", "--env", "EN_DATA_DIR=testdata")
_td = os.path.join(APP, "testdata")
os.rename(_td, _td + ".bak")
os.symlink(OUTSIDE, _td)
try:
    serve_pass()
finally:
    os.remove(_td)
    os.rename(_td + ".bak", _td)
res = O.load_result(q, rid) or {}
check("подмена после заявки (testdata → ссылка наружу): проход — failed «вне worktree», сервер не пущен",
      rc == 0 and res.get("state") == "failed" and "вне worktree" in res.get("why", "")
      and not dev_starts(calls()[before:]), (rc, res, dev_starts(calls()[before:])))
kill_all_servers()

print(f"{TOTAL[0] - len(FAILS)} из {TOTAL[0]} прошли")
sys.exit(1 if FAILS else 0)
