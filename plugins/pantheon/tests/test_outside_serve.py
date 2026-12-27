# ruff: noqa: F405
"""`pantheon outside serve`: стадия запуска и продление живого сервера (metis-1667, lib/outside_serve.py).

status и итог failed называют стадию (установка, сборка, ожидание порта), сколько она идёт, и последнюю строку журнала
без значений ключей; стоп в starting гасит сборку, ответ stop называет, что идёт; extend добавляет минуты живому
серверу своей заявки без новой сборки, не дальше SERVE_MAX с подъёма; чужую заявку — отказ. metis-1671: хвост
погашенного — без значений ключей; полный диск не оставляет живую сборку, копию и tmp; минуты с огромным числом — отказ.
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


def mark(qdir, rid, minutes, n="0a1b2c3d"):
    os.makedirs(qdir, exist_ok=True)
    with open(os.path.join(qdir, rid + ".extend"), "w") as fh:
        fh.write(json.dumps({"n": n, "minutes": minutes}))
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
# metis-1671: число, которого в срок не сложить (float переполняется), — отказ с причиной, проход идёт дальше
_u = until(rid)
for _big in (10 ** 400, O.SERVE_MAX + 1, 0, True):
    _f = mark(q, rid, _big)
    try:
        serve_pass()
        _err = None
    except Exception as e:  # noqa: BLE001 — сбой прохода и есть предмет проверки
        _err = repr(e)
    _ans = (O.load_result(q, rid) or {}).get("extend", {})
    check(f"минуты {str(_big)[:6]}: отказ с причиной, метка снята, срок прежний, проход цел",
          _err is None and not os.path.exists(_f) and until(rid) == _u and _ans.get("ok") is False
          and f"от 1 до {O.SERVE_MAX}" in _ans.get("text", ""), (_err, _ans))
for _n in ("m1", "0a1b2c3D", "0a1b2c3d\n", SECRET * 9, 12345678, None, ["0a1b2c3d"]):
    mark(q, rid, 1, n=_n)
    serve_pass()
    _ans = (O.load_result(q, rid) or {}).get("extend", {})
    check(f"n метки {str(_n)[:12]!r}: отказ с причиной, в итог не попал, срок прежний",
          until(rid) == _u and _ans.get("ok") is False and _ans.get("n") is None and "номер метки" in _ans.get("text", ""),
          _ans)


class DeepJson:
    """json, чей разбор метки упирается в глубину: своего предела у C-разбора нет, он зависит от стека потока."""
    dumps = staticmethod(json.dumps)

    @staticmethod
    def loads(text):
        raise RecursionError("maximum recursion depth exceeded")


for _text, _says in (("[[[", "вложенность"), ("[1]", "не объект"), ("{", "не объект")):
    with open(mark(q, rid, 1), "w") as fh:
        fh.write(_text)
    _js = [m.json for m in (SRV, O)]
    if _text == "[[[":
        SRV.json = DeepJson
    try:
        O.sweep()
        _err = None
        if SRV.json is DeepJson:
            O.json = DeepJson
            check("заявка со слишком глубоким JSON — как битая, а не сбой прохода", O._parse(_text) is None)
    except RecursionError as e:
        _err = repr(e)
    finally:
        SRV.json, O.json = _js
    _ans = (O.load_result(q, rid) or {}).get("extend", {})
    check(f"метка {_text[:3]!r}…: отказ с причиной «{_says}»", _err is None and until(rid) == _u
          and _ans.get("ok") is False and _says in _ans.get("text", ""), (_err, _ans))

# сбой на метке одного сервера: метка соседа исполнена, срок третьего проверен, причина — в журнале событий
_real = SRV._apply


def _apply_boom(s, req, t):
    if s.get("tag") == "boom":
        raise KeyError("boom")
    return _real(s, req, t)


_t0 = O.P.now()
_fake = {k: {"pid": 0, "tag": k, "qdir": q, "begun": _t0, "until": _t0 + 60} for k in ("boom", "next")}
for _k in _fake:
    mark(q, _k, 5)
SRV._apply = _apply_boom
try:
    _srv = O.servers()
    _got = SRV.extended({**_srv, **{k: dict(v) for k, v in _fake.items()}}, _t0)
    mark(q, rid, 1)
    _srv[rid]["tag"] = "boom"
    O.save_servers({**_srv, **_fake})
    O.sweep(t=_t0)
finally:
    SRV._apply = _real
check("сбой одной метки: следующая исполнена, sweep дошёл до проверки срока, причина в журнале",
      _got["boom"]["until"] == _t0 + 60 and _got["next"]["until"] == _t0 + 360
      and "boom" not in O.servers() and state(q, "next") == "stopped" and until(rid) == _u
      and any("сбой метки: KeyError" in x.get("why", "") for x in events("boom", "extend")), (_got, O.servers()))
_reg = O.save_servers
O.save_servers = lambda _s: (_ for _ in ()).throw(OSError(28, "No space left on device"))
try:
    _got = SRV.extended({"next": dict(_fake["next"])}, _t0) if mark(q, "next", 5) else {}
finally:
    O.save_servers = _reg
check("срок не записан: отказ, в памяти срок прежний", _got["next"]["until"] == _t0 + 60
      and "не записан" in (O.load_result(q, "next") or {}).get("extend", {}).get("text", ""), _got)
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
os.remove(os.path.join(APP, "install-fails"))
commit(APP, {}, "install ok")

# --- metis-1671 ---------------------------------------------------------------------------------------------------
# стадия — по исходному журналу: ключ со значением из метки сборки её не прячет, наружу значение не идёт
_envf = os.path.join(O.env_dir(), "latark__app.env")
_raw = os.path.join(_ROOT, "raw.log")
with open(_raw, "w") as fh:
    fh.write("Creating an optimized production build\n")
_st = SRV.Stage(q, "x-raw", _raw, lambda: {"MODE": "production"}, {"state": "starting"})
_st.show("ожидание порта", {"state": "starting"})
_st.tick()
_res = O.load_result(q, "x-raw") or {}
check("ключ «production»: стадия сборка, в последней строке значения нет",
      _res.get("stage") == "сборка" and _res.get("last") == "Creating an optimized <MODE> build", _res)


def served(*args):
    """Живой сервер, чей журнал назвал ключ → (папка, ID, запись)."""
    _rc, qd, r = role_request(W, APP, "serve", *args)
    serve_pass()
    with open(O.root("runs", r + ".log"), "a") as f:
        f.write(f"token={SECRET}\n")
    return qd, r, O.servers().get(r) or {}


def keys_file(text):
    with open(_envf, "w") as f:
        f.write(text)


def killed(s):
    """Процесса, копии и tmp сервера записи s нет."""
    return bool(s) and not pid_alive(s["pid"]) and not os.path.exists(s["work"]) and not os.path.exists(s["tmp"])


# хвост погашенного — без значений ключей: по сроку, у записи прежней версии (без отпечатка) и при сменённом файле
for _how in ("срок", "запись без отпечатка", "ключ сменён"):
    q, rid, s = served()
    check(f"{_how}: в servers.json отпечаток, а не значение", s.get("keys_sum") and SECRET not in json.dumps(s), s)
    if _how == "запись без отпечатка":
        _srv = O.servers()
        del _srv[rid]["keys_sum"]
        O.save_servers(_srv)
    if _how == "ключ сменён":
        keys_file("APP_TOKEN=tok-new-value\n")
    O.sweep(t=s.get("until", 0) + 1)
    keys_file(f"APP_TOKEN={SECRET}\n")
    res = O.load_result(q, rid) or {}
    _tail = res.get("tail", "")
    check(f"{_how}: погашен, в итоге нет значения ключа, хвост объяснён",
          res.get("state") == "stopped" and SECRET not in json.dumps(res) and killed(s)
          and ("хвост скрыт" in _tail if _how == "ключ сменён"
               else "token=<APP_TOKEN>" in _tail and "сервер погашен" in _tail), res)


def full_disk(*_a, **_kw):
    raise OSError(28, "No space left on device")


# полный диск: итог и реестр не записать — гашение и уборка идут
q, rid, s = served()
_save, _reg = O.save_result, O.save_servers
O.save_result = O.save_servers = full_disk
try:
    O.sweep(t=s.get("until", 0) + 1)
    _err = None
except OSError as e:
    _err = repr(e)
finally:
    O.save_result, O.save_servers = _save, _reg
check("полный диск при гашении: процесс, копия и tmp сняты, сбой — в журнале событий",
      _err is None and killed(s) and events(kind="serve-write-error"), (_err, s))
O.sweep()
check("диск освободился: следующий проход дописал итог и реестр",
      state(q, rid) == "stopped" and rid not in O.servers(), O.load_result(q, rid))


def broken_start(script, **patch):
    """Проход заявки script, где с запуска процесса O.<имя> бросает «диск полон» → (группа процесса, ID, запрос, итог)."""
    seen, real, popen = [], {k: getattr(O, k) for k in patch}, O.subprocess.Popen

    def spawn(argv, *a, **kw):
        p = popen(argv, *a, **kw)
        if kw.get("start_new_session") and "PORT" in (kw.get("env") or {}):   # сам сервер, а не git и установка
            seen.append((p.pid, kw["env"].get("TMPDIR", "")))
            for k, v in patch.items():
                setattr(O, k, v)
        return p

    _rc, qd, r = role_request(W, APP, "serve", "--script", script)
    O.subprocess.Popen = spawn
    try:
        serve_pass()
    except OSError:
        pass
    finally:
        O.subprocess.Popen = popen
        for k, v in real.items():
            setattr(O, k, v)
    return seen, r, qd


O.READY_SEC = 4
for _script, _what, _patch in (("build", "итог", {"save_result": full_disk}), ("dev", "реестр", {"save_servers": full_disk})):
    seen, rid, q = broken_start(_script, **_patch)
    check(f"полный диск при запуске ({_what}): группа погашена, копии и tmp нет, в реестре пусто",
          len(seen) == 1 and not pid_alive(seen[0][0]) and not os.path.exists(work_of(rid))
          and seen[0][1] and not os.path.exists(seen[0][1]) and rid not in O.servers(), (seen, O.load_result(q, rid)))
    if _what == "реестр":
        _res = O.load_result(q, rid) or {}
        check("реестр не записан: итог failed с причиной", _res.get("state") == "failed"
              and "No space left" in _res.get("why", ""), _res)
O.READY_SEC = 15

# стадия «снятие копии»: видна в итоге, пока копию убирают
_stages, _rm = [], O.remove_work
rc, q, rid = role_request(W, APP, "serve", "--script", "bad")
O.remove_work = lambda *a, **kw: (_stages.append(O.load_result(q, rid) or {}), _rm(*a, **kw))[1]
try:
    serve_pass()
finally:
    O.remove_work = _rm
check("уборка: в итоге stopping, стадия «снятие копии»",
      any(x.get("state") == "stopping" and x.get("stage") == "снятие копии" for x in _stages), _stages)
kill_all_servers()

print(f"{TOTAL[0] - len(FAILS)}/{TOTAL[0]}")
sys.exit(1 if FAILS else 0)
