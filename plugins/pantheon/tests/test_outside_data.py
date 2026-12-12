# ruff: noqa: F405
"""`pantheon outside serve` с копией данных проекта (metis-1443, вариант Б владельца 29.11): файл
STATE/outside/env/<owner>__<repo>.data.toml ([[copy]] env, sqlite) — проход снимает согласованную копию базы
(VACUUM INTO из соединения только на чтение) в TMPDIR сервера и ставит переменную на папку копии. Оригинал не
меняется, копия гаснет с сервером; без файла — как раньше; кривой файл — отказ до запуска, а не сервер на пустой базе.
Запуск: python3.14 -I tests/test_outside_data.py."""
import hashlib
import os
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _outside_common import *  # noqa: F403,E402

ENVD = O.env_dir()
os.makedirs(ENVD, mode=0o700, exist_ok=True)
CONF = os.path.join(ENVD, "latark__app.data.toml")
LIFE = os.path.join(HOME, "ai", "life", "english")
os.makedirs(LIFE)
DB = os.path.join(LIFE, "english.db")
con = sqlite3.connect(DB)
con.execute("PRAGMA journal_mode=WAL")
con.execute("CREATE TABLE w (word TEXT)")
con.execute("INSERT INTO w VALUES ('serendipity')")
con.commit()   # соединение открыто: строка пока в WAL, копия обязана её увидеть


def snap():
    """Данные оригинала: база и WAL (хеш и mtime). -shm — общая память читателей SQLite, её трогает любое чтение."""
    return {n: (hashlib.sha256(open(os.path.join(LIFE, n), "rb").read()).hexdigest(),
                os.stat(os.path.join(LIFE, n)).st_mtime_ns) for n in sorted(os.listdir(LIFE)) if not n.endswith("-shm")}


def conf(text):
    with open(CONF, "w") as fh:
        fh.write(text)


def serve():
    before = len(calls())
    rc, q, rid = role_request("athena-x", APP, "serve")
    serve_pass()
    c = calls()[before:]
    return O.load_result(q, rid) or {}, (c[-1]["env"] if c else {})


# без файла — поведение прежнее
res, env = serve()
check("без .data.toml: сервер как раньше, без копий и без EN_DATA_DIR",
      res.get("state") == "serving" and "data" not in res and "EN_DATA_DIR" not in env, (res, env))
kill_all_servers()

conf('[[copy]]\nenv = "EN_DATA_DIR"\nsqlite = "~/ai/life/english/english.db"\n')
orig = snap()
res, env = serve()
d = env.get("EN_DATA_DIR", "")
tmp = env.get("TMPDIR", "")
check("копия: сервер идёт, EN_DATA_DIR — папка внутри TMPDIR сервера, в итоге — имя переменной",
      res.get("state") == "serving" and res.get("data") == ["EN_DATA_DIR"] and tmp and d.startswith(tmp + os.sep),
      (res, d, tmp))
_rows = []
if d and os.path.isfile(os.path.join(d, "english.db")):
    _c = sqlite3.connect(os.path.join(d, "english.db"))
    _rows = _c.execute("SELECT word FROM w").fetchall()
    _c.execute("INSERT INTO w VALUES ('copy-only')")
    _c.commit()
    _c.close()
check("копия: english.db с данными из WAL (VACUUM INTO, согласованно)", _rows == [("serendipity",)], _rows)
check("оригинал не тронут: те же файлы, хеш и mtime, запись в копию до него не дошла",
      snap() == orig and con.execute("SELECT count(*) FROM w").fetchone()[0] == 1, (orig, snap()))
check("путь оригинала не уходит ни в окружение, ни в итог", DB not in str(env) and DB not in json.dumps(res))
O.sweep(t=P.now() + 10 ** 7)   # срок сервера вышел — сторож гасит его, как в жизни
check("копия гаснет с сервером: TMPDIR убран", tmp and not os.path.exists(tmp), tmp)

# кривой файл — отказ до запуска
for why, text, word in [
        ("служебное имя", '[[copy]]\nenv = "PATH"\nsqlite = "~/ai/life/english/english.db"\n', "env PATH"),
        ("путь со ссылкой", '[[copy]]\nenv = "EN_DATA_DIR"\nsqlite = "~/link/english.db"\n', "без ссылок"),
        ("путь с ..", '[[copy]]\nenv = "EN_DATA_DIR"\nsqlite = "~/ai/life/x/../english/english.db"\n', "без ссылок"),
        ("относительный путь", '[[copy]]\nenv = "EN_DATA_DIR"\nsqlite = "english.db"\n', "абсолютный"),
        ("базы нет", '[[copy]]\nenv = "EN_DATA_DIR"\nsqlite = "~/ai/life/english/none.db"\n', "базы"),
        ("не TOML", "[[copy\n", "не TOML"),
        ("не база sqlite", '[[copy]]\nenv = "EN_DATA_DIR"\nsqlite = "~/ai/life/english/notes.txt"\n', "не снялась")]:
    if why == "путь со ссылкой" and not os.path.lexists(os.path.join(HOME, "link")):
        os.symlink(LIFE, os.path.join(HOME, "link"))
    if why == "не база sqlite":
        with open(os.path.join(LIFE, "notes.txt"), "w") as fh:
            fh.write("не база" * 100)
        orig = snap()
    conf(text)
    before = len(calls())
    res, _ = serve()
    started = [x for x in calls()[before:] if x["cmd"][-3:] in (["pnpm", "run", "dev"], ["npm", "run", "dev"])]
    check(f"отказ до запуска — {why}: failed с причиной, сервер не пущен",
          res.get("state") == "failed" and word in res.get("why", "") and not started, (res.get("why"), started))
    kill_all_servers()
check("после отказов оригинал по-прежнему не тронут", snap() == orig)

# источник — только из файла владельца: ссылка на месте .data.toml не читается
os.remove(CONF)
_alt = os.path.join(_ROOT, "alt.toml")
with open(_alt, "w") as fh:
    fh.write('[[copy]]\nenv = "EN_DATA_DIR"\nsqlite = "~/ai/life/english/english.db"\n')
os.symlink(_alt, CONF)
check("data_conf: .data.toml — ссылка, не читается", O.sub_mod("data").conf("latark/app") == ([], None), O.sub_mod("data").conf("latark/app"))
os.remove(CONF)
# metis-1482: --env EN_DATA_DIR — только путь в worktree и только объявленный проектом; путь к данным вне её — отказ
check("data_conf: заявка роли живых данных не задаёт (--env EN_DATA_DIR без .pantheon-serve-env или наружу — отказ)",
      ".pantheon-serve-env" in (O.path_env({"EN_DATA_DIR": LIFE}, None, APP)[1] or "")
      and "вне worktree" in (O.path_env({"EN_DATA_DIR": LIFE}, "EN_DATA_DIR\n", APP)[1] or ""))

# metis-1492: .data.toml и --env задают одно имя — путь роли важнее копии: копии нет, переменная ведёт в worktree, в заметке — «не снималась»
os.makedirs(os.path.join(APP, "testdata"))
commit(APP, {".pantheon-serve-env": "EN_DATA_DIR\n", "testdata/words.json": "[]"}, "serve-env")
conf('[[copy]]\nenv = "EN_DATA_DIR"\nsqlite = "~/ai/life/english/english.db"\n')
orig = snap()
before = len(calls())
rc, q, rid = role_request("athena-x", APP, "serve", "--env", "EN_DATA_DIR=testdata")
serve_pass()
res = O.load_result(q, rid) or {}
c = calls()[before:]
env = c[-1]["env"] if c else {}
want = os.path.realpath(os.path.join(APP, "testdata"))
check("тот же EN_DATA_DIR в .data.toml и в --env: переменная — папка worktree, копии данных нет (нет data в итоге и копии в TMPDIR)",
      rc == 0 and res.get("state") == "serving" and env.get("EN_DATA_DIR") == want and "data" not in res
      and not os.path.exists(os.path.join(env.get("TMPDIR", ""), "EN_DATA_DIR")), (rc, res, env.get("EN_DATA_DIR"), want))
check("в заметке итога: копия данных владельца для EN_DATA_DIR «не снималась: путь задан --env»",
      "копия данных владельца для EN_DATA_DIR не снималась" in res.get("note", ""), res.get("note"))
check("оригинал владельца не тронут", snap() == orig)
kill_all_servers()
os.remove(CONF)

con.close()
print(f"{TOTAL[0] - len(FAILS)} из {TOTAL[0]} прошли")
sys.exit(1 if FAILS else 0)
