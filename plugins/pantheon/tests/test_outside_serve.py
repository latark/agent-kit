# ruff: noqa: F405
"""`pantheon outside serve`: стадия запуска и продление живого сервера (metis-1667, lib/outside_serve.py).

status и итог failed называют стадию (установка, сборка, ожидание порта), сколько она идёт, и последнюю строку журнала
без значений ключей; стоп в starting гасит сборку, ответ stop называет, что идёт; extend добавляет минуты живому
серверу своей заявки без новой сборки, не дальше SERVE_MAX с подъёма; чужую заявку — отказ.
Запуск: python3.14 -I tests/test_outside_serve.py."""
import contextlib
import io
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _outside_common import *  # noqa: F403,E402

W = "athena-x"
SRV = O.sub_mod("serve")
SECRET = "tok-9f8e7d6c5b4a"
os.makedirs(O.env_dir(), mode=0o700, exist_ok=True)
with open(os.path.join(O.env_dir(), "latark__app.env"), "w") as fh:
    fh.write(f"APP_TOKEN={SECRET}\n")

# стадии по журналу
check("phase: пустой журнал и эхо команды — ожидание порта",
      SRV.phase("") == SRV.phase("$ PORT=1 next build\n> next build && next start") == "ожидание порта")
check("phase: строка сборки Next — сборка",
      SRV.phase("> app build\n   Creating an optimized production build ...") == "сборка")
check("phase: после сборки сервер заговорил — ожидание порта",
      SRV.phase("Creating an optimized production build ...\n ✓ Ready in 2s") == "ожидание порта")
check("нет файла журнала — пусто", SRV._clean(os.path.join(APP, "no-log"), {}) == "")
check("doing/stage_text: без стадии — пусто", SRV.doing({}) == SRV.doing(None) == SRV.stage_text({"state": "x"}) == "")
_over = {"state": "failed", "stage": "сборка", "stage_sec": 65, "last": "стоп тут"}
check("stage_text: у failed стадия уже в причине — только последняя строка",
      SRV.stage_text(_over) == "последняя строка журнала: стоп тут\n", SRV.stage_text(_over))
check("stage_text: у stopped — стадия и сколько шла",
      SRV.stage_text({**_over, "state": "stopped"}).startswith("стадия: сборка, шла 1 мин 5 с\n"))
_up = SRV.still_up("x1", {"state": "starting", "stage": "сборка", "stage_since": O.P.now() - 3}, 20)
check("still_up: есть стадия — называет, что идёт, а не «не погас»",
      "стадия: сборка, идёт" in _up and "не погас" not in _up, _up)
check("still_up: стадии нет — прежний ответ", "не погас (состояние: queued)" in SRV.still_up("x1", {"state": "queued"}, 1))

# порт не открылся: итог называет стадию и последнюю строку; значения ключей в нём нет
O.READY_SEC = 4
rc, q, rid = role_request(W, APP, "serve", "--script", "build")
serve_pass()
res = O.load_result(q, rid) or {}
check("failed: стадия сборка, сколько шла, последняя строка без значения ключа",
      res.get("state") == "failed" and "не открылся за 4 с" in res.get("why", "")
      and "стадия: сборка, шла" in res.get("why", "") and res.get("stage") == "сборка"
      and res.get("last", "").startswith("Creating an optimized production build")
      and SECRET not in json.dumps(res), res)
rc, out = say(W, "status", rid)
check("status после failed: стадия и последняя строка",
      "стадия: сборка" in out and "последняя строка журнала: Creating" in out and SECRET not in out, out)

# стоп в starting: status называет идущую сборку, stop гасит её
O.READY_SEC = 40
rc, q, rid = role_request(W, APP, "serve", "--script", "build")
th = threading.Thread(target=serve_pass, daemon=True)
th.start()
seen = wait_for(lambda: (O.load_result(q, rid) or {}).get("stage") == "сборка", 25)
rc, out = say(W, "status", rid)
check("status в starting: «стадия: сборка, идёт», последняя строка без ключа",
      seen and "стадия: сборка, идёт" in out and "последняя строка журнала: Creating" in out and SECRET not in out, out)
rc, out = say(W, "status")
check("список status: у идущей заявки — стадия", any(x.startswith(rid) and x.endswith("сборка") for x in out.splitlines()),
      out)
_t = time.monotonic()
rc, out = say(W, "stop", rid, "--wait", "20")
th.join(30)
res = O.load_result(q, rid) or {}
check("stop в starting: сборка погашена раньше срока порта, итог stopped со стадией",
      rc == 0 and res.get("state") == "stopped" and res.get("stage") == "сборка" and "stage_sec" in res
      and time.monotonic() - _t < 35 and not th.is_alive() and not O.servers(), (rc, out, res))
O.READY_SEC = 15


def until(rid):
    return (O.servers().get(rid) or {}).get("until", 0)


def extend(window, *args):
    """extend из окна → (код, stdout, stderr)."""
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        rc, out = say(window, "extend", *args)
    return rc, out, err.getvalue()


def mark(qdir, rid, minutes):
    os.makedirs(qdir, exist_ok=True)
    with open(os.path.join(qdir, rid + ".extend"), "w") as fh:
        fh.write(json.dumps({"n": "m1", "minutes": minutes}))
    return os.path.join(qdir, rid + ".extend")


# продление живого сервера своей заявки
rc, q, rid = role_request(W, APP, "serve", "--minutes", "5")
serve_pass()
s0 = O.servers().get(rid) or {}
n0 = len(calls())
check("сервер поднят, начало записано", state(q, rid) == "serving" and s0.get("until", 0) - s0.get("begun", 0) == 300, s0)
rc, out, err = extend(W, rid, "--minutes", "10", "--wait", "0")
check("extend: проход ещё не исполнил — код 75, срок прежний", rc == 75 and until(rid) == s0["until"], (rc, out, err))
serve_pass()
s1 = O.servers().get(rid) or {}
res = O.load_result(q, rid) or {}
check("extend: +10 мин тому же процессу, без новой сборки и запуска",
      s1.get("until") == s0["until"] + 600 and s1.get("pid") == s0.get("pid") and len(calls()) == n0
      and res.get("state") == "serving" and res.get("until") == O.P.stamp(s1["until"])
      and "продлён" in res.get("extend", {}).get("text", ""), (s0, s1, res))

# чужое окно: отказ в команде, а подложенная в свою папку метка не читается
rc, out, err = extend("metis-y", rid, "--minutes", "10")
check("extend чужой заявки: код 1, причина", rc == 1 and "не из этого окна" in err, (rc, out, err))
alien = mark(os.path.join(CACHE, "metis-y", "outside"), rid, 10)
serve_pass()
check("метка в чужой папке не исполняется", until(rid) == s1["until"] and os.path.exists(alien))
os.remove(alien)
own = mark(O.root("queue"), rid, 1)
serve_pass()
check("метка из очереди терминала владельца исполняется", until(rid) == s1["until"] + 60 and not os.path.exists(own))
_u = until(rid)
mark(q, rid, "5")
serve_pass()
check("минуты не числом — отказ, срок прежний", until(rid) == _u
      and not (O.load_result(q, rid) or {}).get("extend", {}).get("ok", True))


def answered(*args):
    """extend с ожиданием ответа: проход — в потоке, как только метка легла."""
    f = os.path.join(q, rid + ".extend")
    th = threading.Thread(target=lambda: wait_for(lambda: os.path.exists(f), 10) and serve_pass(), daemon=True)
    th.start()
    got = extend(W, rid, *args, "--wait", "20")
    th.join(20)
    return got


rc, out, err = answered("--minutes", "120")
check("extend сверх предела: до SERVE_MAX с подъёма, код 0",
      rc == 0 and until(rid) == s0["begun"] + O.SERVE_MAX * 60 and "предел" in out, (rc, out, err, until(rid)))
rc, out, err = answered("--minutes", "1")
check("предел выбран — отказ, код 1", rc == 1 and "уже выбран" in out and until(rid) == s0["begun"] + 7200, (rc, out, err))
srv = O.servers()
del srv[rid]["begun"]
O.save_servers(srv)
rc, out, err = answered()
check("сервер без начала (прежняя версия прохода) — отказ", rc == 1 and "прежней версией" in out, (rc, out, err))

for bad in ([], ["zzz"], [rid, "--minutes", "0"], [rid, "--minutes", "121"], [rid, "--minutes", "x"], [rid, "--sha", "1"]):
    rc, out, err = extend(W, *bad)
    check(f"extend {bad[1:] or bad}: разбор — код 2", rc == 2 and SRV.USAGE in err, (rc, out, err))
os.makedirs(os.path.join(q, rid + ".extend"))
rc, out, err = extend(W, rid)
check("extend: метку не записать — код 1, причина последней строкой", rc == 1 and "«продлить» не записать" in err,
      (rc, out, err))
os.rmdir(os.path.join(q, rid + ".extend"))
kill_all_servers()
rc, out, err = extend(W, rid)
check("extend без живого сервера: код 1", rc == 1 and "живого сервера нет" in err, (rc, out, err))

# брошенная метка убирается с прочими файлами заявки
old = mark(q, rid, 1)
os.utime(old, (1, 1))
O.prune()
check("prune: старая <ID>.extend удалена", not os.path.exists(old))

# упала установка — стадия «установка»
commit(APP, {"install-fails": "1"}, "install fails")
rc, q, rid = role_request(W, APP, "serve")
serve_pass()
res = O.load_result(q, rid) or {}
check("failed на установке: стадия «установка» и строка журнала",
      res.get("state") == "failed" and res.get("stage") == "установка" and "стадия: установка" in res.get("why", "")
      and res.get("last") == "npm ERR install", res)
kill_all_servers()

print(f"{TOTAL[0] - len(FAILS)}/{TOTAL[0]}")
sys.exit(1 if FAILS else 0)
