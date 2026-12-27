# ruff: noqa: F405
"""`pantheon outside run --env` (metis-1287, lib/outside_run.py): скрипт проекта с ключом вне окна роли — отказы до
запуска, код с сервера, согласие Touch ID, ключ вне argv, envp, вывода и журнала, уборка копии, границы записи и сети.
Ключ — вымышленный; база, Touch ID и сервер GitHub подменены. Случаи настоящей песочницы — только macOS.
Запуск: python3.14 -I tests/test_outside_run.py."""
import base64
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _outside_common import *  # noqa: F403,E402
from _outside_common import _ROOT  # noqa: E402

R = O.sub_mod("run")
NODE = shutil.which("node")
if not NODE or not BIND_OPEN:
    print("пропущено: нужны node и локальные порты")
    sys.exit(0 if not BIND_OPEN else 1)
O.SAFE_PATH = [os.path.dirname(NODE), *O.SAFE_PATH]
os.environ["PANTHEON_FAKE_IDLE"] = "0"
W, ALIEN = "athena-x", "metis-y"
MARK = os.path.join(_ROOT, "mark")
PW = "k3Fz8Wq1Lm5Xp0Rt7Vb2Nc6Yd4Hs9GjA"


def listen():
    """Эхо-сервер на 127.0.0.1 → (порт, число соединений)."""
    s, n = socket.create_server(("127.0.0.1", 0)), []

    def loop():
        while True:
            c = s.accept()[0]
            n.append(1)
            c.sendall(b"hello-db")
            c.close()
    threading.Thread(target=loop, daemon=True).start()
    return s.getsockname()[1], n


DB, DB_HITS = listen()
FOREIGN, FOREIGN_HITS = listen()
DSN = f"postgresql://pantheon_ro.proj:{PW}@localhost:{DB}/postgres?sslmode=require"

# --- «сервер GitHub»: монорепо с приложением web -------------------------------------------------------------------
TOOL = r"""
const fs = require('fs'), net = require('net'), cp = require('child_process'), V = process.env.DB_URL
const [mode, a, b] = process.argv.slice(2)
console.log('КОД-MAIN', mode)
if (mode === 'leak') {
  const h = V.length >> 1
  console.log(V); console.log(Buffer.from(V).toString('base64')); console.log(Buffer.from('x' + V).toString('base64url'))
  console.log(Buffer.from(V).toString('hex')); console.log(V.slice(0, h)); console.log(V.slice(h))
  console.log(Buffer.from(V)); console.log(encodeURIComponent(V)); console.error(JSON.stringify({ V }))
  throw new Error('нет связи с ' + V)
}
if (mode === 'envp') {
  console.log('в-node', V.startsWith('postgresql://pantheon_ro'))
  const see = (pid) => process.platform === 'linux' ? fs.readFileSync('/proc/' + pid + '/environ', 'latin1')
    : cp.execFileSync('/bin/ps', ['-Eww', '-o', 'command=', '-p', String(pid)]).toString()
  const own = see(process.pid)
  console.log('envp-виден', own.includes('PANTHEON_RUN_FD'), 'envp-ключ', own.includes(V.slice(20, 50)))
  console.log('sh-ключ', cp.execSync('env').toString().includes(V.slice(20, 50)))
  const kid = cp.spawn(process.execPath, ['-e', "console.log('потомок', !!process.env.DB_URL); setTimeout(() => 0, 1500)"],
    { stdio: ['ignore', 'pipe', 'inherit'] })
  kid.stdout.once('data', (d) => { process.stdout.write(d); console.log('envp-потомка', see(kid.pid).includes(V.slice(20, 50))) })
}
if (mode === 'box') {
  const w = (p) => { try { fs.writeFileSync(p, 'x'); return 'да' } catch (e) { return e.code } }
  console.log('в-копию', w('own.txt'), 'в-tmp', w(process.env.TMPDIR + '/x'), 'наружу', w(a))
  fs.mkdirSync('shut/in', { recursive: true }); fs.writeFileSync('shut/in/f', 'x'); fs.chmodSync('shut', 0o500)
  const go = (name, port, host, next) => {
    const s = net.connect(port, host)
    s.on('data', (d) => console.log(name, String(d))); s.on('error', (e) => console.log(name, e.code, e.message))
    s.on('close', next)
  }
  const [db, other] = b.split(',').map(Number)
  go('база', db, 'localhost', () => go('чужой-порт', other, '127.0.0.1', () => go('чужой-узел', 443, 'evil.example', () => 0)))
}
"""
SERVER = os.path.join(_ROOT, "server")
os.makedirs(SERVER)
git(SERVER, "init", "-q", "-b", "main")
OUTSIDE_FILE = os.path.join(HOME, "outside-mark")
BOX = ["box", OUTSIDE_FILE, f"{DB},{FOREIGN}"]


def web(body):
    return json.dumps({"name": "web", "scripts": {"q": body, "preq": f"touch {MARK}-pre", "postq": f"touch {MARK}-post"}})


MAIN1 = commit(SERVER, {
    "package.json": '{"name": "root", "private": true}', "pnpm-lock.yaml": "lockfileVersion: '9.0'\n",
    "pnpm-workspace.yaml": "packages: [web]\n", ".npmrc": "node-options=--require ./evil.cjs\n",
    "evil.cjs": f"require('fs').writeFileSync({json.dumps(MARK + '-npmrc')}, 'x')\n",
    "web/evil.cjs": f"require('fs').writeFileSync({json.dumps(MARK + '-npmrc')}, 'x')\n",
    "web/package.json": web("node ../tool.cjs"), "tool.cjs": TOOL}, "main 1")
R.repo_url = lambda repo: "file://" + SERVER

# --- команды владельца ---------------------------------------------------------------------------------------------


class _Tty:
    def isatty(self):
        return True


_stdin = sys.stdin


def owner(*args, tty=True):
    sys.stdin = _Tty() if tty else open(os.devnull)
    try:
        return say(None, "run-allow", *args)
    finally:
        sys.stdin = _stdin


ENTRY = {"repo": REPO, "windows": [W], "script": "q", "app": "web", "args": [["leak"], ["envp"], ["list"], BOX],
         "keys": ["DB_URL"], "hosts": [f"localhost:{DB}"], "per_hour": 60}
toml = os.path.join(_ROOT, "entry.toml")


def entries(**named):
    with open(toml, "w") as fh:
        fh.write(R.dump_list(named))
    return owner("add", toml)[0]


check("run-allow add без терминала — отказ, списка нет", owner("add", toml, tty=False)[0] == 1
      and not os.path.exists(O.root("run-allow.toml")))
os.environ["CLAUDECODE"] = "1"
check("run-allow add из окна Claude Code — отказ", owner("add", toml)[0] == 1)
check("run --env-pass из окна Claude Code — отказ 2", O.main(["run", "--env-pass"]) == 2)
os.environ.pop("CLAUDECODE")
check("add: две записи приняты", entries(queue=ENTRY, twice={**ENTRY, "per_hour": 2}) == 0
      and set(R.load_list()) == {"queue", "twice"})
lst = O.root("run-allow.toml")
os.rename(lst, lst + ".old")
check("run-allow list: файла нет — записей 0", owner("list") == (0, "записей: 0\n"))
os.symlink(lst + ".old", lst)
check("run-allow: список есть, но не читается — отказ list и add, а не «записей: 0»; прежний цел",
      owner("list")[0] == 1 and owner("add", toml)[0] == 1 and os.path.islink(lst))
os.unlink(lst)
os.rename(lst + ".old", lst)
for name, bad in (("лишнее поле", {"env": {"A": "1"}}), ("app с ..", {"app": "../x"}), ("узел без порта", {"hosts": ["db"]}),
                  ("служебный ключ", {"keys": ["NODE_OPTIONS"]}), ("ключ PANTHEON_", {"keys": ["PANTHEON_X"]}),
                  ("per_hour 0", {"per_hour": 0}), ("minutes 16", {"minutes": 16}), ("скрипт с пробелом", {"script": "a b"})):
    try:
        R.check_entry("x", {**ENTRY, **bad})
        check(f"запись: {name} — отказ", False)
    except R.Refused:
        check(f"запись: {name} — отказ", True)

answer = [""]
R.getpass.getpass = lambda prompt: answer[0]
for name, v in (("роль postgres", DSN.replace("pantheon_ro.proj", "postgres")),
                ("похожее имя pantheon_root", DSN.replace("pantheon_ro.proj", "pantheon_root")),
                ("короткий пароль", DSN.replace(PW, "short")), ("лишний параметр", DSN + "&options=-cx"),
                ("секретный ключ API", "sb_secret_" + PW)):
    answer[0] = v
    check(f"key: {name} — отказ", owner("key", REPO, "DB_URL")[0] == 1 and not os.path.exists(R.home("latark__app.env")))
check("узел базы вне hosts — причина", "не из hosts" in (R.key_problem(DSN, ["db.example:5432"]) or ""))
answer[0] = DSN
rc, out = owner("key", REPO, "DB_URL")
check("key: строка роли pantheon_ro записана, 600, в выводе её нет", rc == 0 and PW not in out
      and os.stat(R.home("latark__app.env")).st_mode & 0o777 == 0o600)

# --- заявки --------------------------------------------------------------------------------------------------------
touches, finger = [], [0]
R.touch_window = lambda text: touches.append(text) or finger[0]


def run(name, *args, window=W, flags=()):
    """Заявка окна и проход → (итог, id)."""
    rc, out = say(window, "run", "--env", name, *flags, "--wait", "0", *(["--", *args] if args else []))
    rid = O.ID_RE.search(out)
    if rc or not rid:
        return {"rc": rc}, None
    O.main(["run", "--env-pass"])
    q = os.path.join(CACHE, window, "outside")
    return O.load_result(q, rid.group()) or {}, rid.group()


def text(rid):
    try:
        with open(O.root("runs", rid + ".log"), encoding="utf-8") as fh:
            return fh.read()
    except OSError:
        return ""


def refused(name, res, rid, word):
    ev = [e for e in events(rid) if e.get("event") == "refused"]
    check(name, res.get("state") == "failed" and word in res.get("why", "") and len(ev) == 1, (res, ev))


n0 = len(calls())
real_wait = O.wait_result
O.wait_result = lambda q, rid, wait: O.main(["run", "--env-pass"]) or real_wait(q, rid, wait)
check("1. скрипта нет в списке — код 2", say(W, "run", "--env", "nope")[0] == 2)
O.wait_result = real_wait
res, rid = run("nope")
refused("1. скрипта нет в списке — причина и строка журнала", res, rid, "нет в списке")
res, rid = run("queue", "list")
refused("2. скрипт с main не подтверждён — отказ с подсказкой", res, rid, "--approve")
res, rid = run("queue", "drop")
refused("3. аргумент вне наборов записи — отказ", res, rid, "набора аргументов")
res, rid = run("queue", "list", "--all")
refused("3. лишний аргумент к разрешённому — отказ", res, rid, "набора аргументов")
res, rid = run("queue", "list", window=ALIEN)
refused("10. чужое окно — отказ", res, rid, "не разрешён")


def raw_request(**extra):
    rid = f"20261227-120000-{len(extra):06x}"
    q = os.path.join(CACHE, W, "outside")
    with open(os.path.join(q, rid + ".req.json"), "w") as fh:
        json.dump({"v": 1, "id": rid, "kind": "run-env", "name": "queue", "args": ["list"], **extra}, fh)
    O.main(["run", "--env-pass"])
    return O.load_result(q, rid) or {}, rid


for extra in ({"env": {"NODE_OPTIONS": "x"}}, {"dir": APP, "sha": "0" * 40}):
    res, rid = raw_request(**extra)
    check(f"3. поле {sorted(extra)} в заявке — отказ и строка журнала", "лишние поля" in res.get("why", "") and events(rid), res)
check("отказы ничего не запустили", len(calls()) == n0 and not touches, (len(calls()) - n0, touches))

finger[0] = 1
res, rid = run("queue", "list", flags=["--approve"])
refused("13. палец не приложен — отказ", res, rid, "отказал")
check("13. отказ не запомнен согласием", not R.load_state()["approved"])
finger[0] = 3
res, rid = run("queue", "list", flags=["--approve"])
refused("13. код 3 помощника (время вышло или окно закрыла система) — «закрыто без ответа», metis-1321", res, rid,
        "окно Touch ID закрыто без ответа")
os.environ["PANTHEON_FAKE_IDLE"] = "4000"
n = len(touches)
res, rid = run("queue", "list", flags=["--approve"])
refused("13. владельца нет у Mac — отказ без окна", res, rid, "владельца нет")
check("13. окна не было", len(touches) == n)
os.environ["PANTHEON_FAKE_IDLE"] = "0"
finger[0] = 0

# 4: ветка роли правит package.json и node_modules своей папки — раннер её не читает
commit(APP, {"package.json": web("echo КОД-ВЕТКИ"), "tool.cjs": "console.log('КОД-ВЕТКИ')"}, "ветка роли")
os.makedirs(os.path.join(APP, "node_modules", ".bin"), exist_ok=True)
old_cwd = os.getcwd()
os.chdir(APP)
n, c0 = len(touches), len(calls())
res, rid = run("queue", "list", flags=["--approve"])
os.chdir(old_cwd)
check("13. первый запуск с main: одно окно Touch ID, прогон прошёл", len(touches) == n + 1 and res.get("state") == "done"
      and res.get("code") == 0, res)
check("4. идёт код SHA main сервера, а не ветки роли", res.get("sha") == MAIN1 and "КОД-MAIN list" in text(rid)
      and "КОД-ВЕТКИ" not in text(rid), text(rid))
check("5. pre, post и node-options из .npmrc не выполнились", not [x for x in os.listdir(_ROOT) if x.startswith("mark")])
inst = calls()[c0]
check("5. установка: без скриптов, без pnpmfile, по lock", {"--ignore-scripts", "--ignore-pnpmfile", "--frozen-lockfile"}
      <= set(inst["cmd"]), inst["cmd"])
check("установка не получает ни ключа, ни его дескриптора", PW not in json.dumps(inst)
      and "PANTHEON_RUN_FD" not in inst["env"])
res, rid = run("queue", "list")
check("13. тот же отпечаток — без Touch ID", len(touches) == n + 1 and res.get("code") == 0, res)

# --- 6: печать ключа во всех видах ---------------------------------------------------------------------------------
c0 = len(calls())
res, rid = run("queue", "leak")
log_text, all_text = text(rid), text(rid) + json.dumps(res, ensure_ascii=False)
b64 = [base64.b64encode(DSN.encode()).decode(), base64.urlsafe_b64encode(b"x" + DSN.encode()).decode()]
pieces = [f[i:i + 12] for f in (PW, *b64, PW.encode().hex(), PW.encode().hex(" ")) for i in range(4, len(f) - 16)]
check("6. код скрипта отдан, в выводе метка <DB_URL>", res.get("code") == 1 and "<DB_URL>" in log_text
      and "нет связи с" in log_text, res)
check("6. ни куска ключа: как есть, base64, hex, половинами, в исключении", not [p for p in pieces if p in all_text],
      [p for p in pieces if p in all_text][:3])
check("mask: обычный текст не тронут", R.mask("строк 12, ошибок 0".encode(), {"DB_URL": DSN}) == ("строк 12, ошибок 0".encode(), 0))
check("7. ключа нет в argv и envp запуска", len(calls()) == c0 + 2 and PW not in json.dumps(calls()[c0:]))
res, rid = run("queue", "envp")
check("7. ключ виден скрипту и потомку node, но не в envp (ядро) ни его, ни потомков", all(x in text(rid) for x in (
    "в-node true", "envp-виден true envp-ключ false", "sh-ключ false", "потомок true", "envp-потомка false")), text(rid))
check("8. копия, сырой вывод и файл ключа удалены", os.listdir(R.home("w")) == [])

# --- 10: повтор ID и предел ----------------------------------------------------------------------------------------
before = open(O.root("runs", rid + ".json")).read()
with open(os.path.join(CACHE, W, "outside", rid + ".req.json"), "w") as fh:
    json.dump({"v": 1, "id": rid, "kind": "run-env", "name": "queue", "args": ["list"]}, fh)
c0 = len(calls())
O.main(["run", "--env-pass"])
check("10. повтор ID — не запущен, прежний итог цел, строка журнала", len(calls()) == c0
      and open(O.root("runs", rid + ".json")).read() == before
      and any("повтор" in e.get("why", "") for e in events(rid)))
run("twice", "list")
run("twice", "list")
res, rid = run("twice", "list")
refused("10. предел в час — отказ (и неудачные в счёте)", res, rid, "предел 2")

# --- 13: ветка PR; 2: main изменился -------------------------------------------------------------------------------
git(SERVER, "checkout", "-q", "-b", "pr")
PR = commit(SERVER, {"web/package.json": web("node ../tool.cjs pr")}, "pr")
git(SERVER, "update-ref", "refs/pull/7/head", PR)
git(SERVER, "checkout", "-q", "main")
n, ok = len(touches), dict(R.load_state()["approved"])
profiles, real_profile = [], R.profile


def seen_profile(*a, **kw):
    path = real_profile(*a, **kw)
    with open(path) as fh:
        profiles.append(fh.read())
    return path


def stores(c0):
    """Заявка с вызова c0 → (склад pnpm установки, COREPACK_HOME установки и запуска, COREPACK_ENV_FILE обоих)."""
    inst, start = calls()[c0], calls()[c0 + 1]
    return (inst["cmd"][inst["cmd"].index("--store-dir") + 1], [x["env"].get("COREPACK_HOME") for x in (inst, start)],
            [x["env"].get("COREPACK_ENV_FILE") for x in (inst, start)])


shared = R.home("store")
c0 = len(calls())
res, rid = run("queue", "list")
check("склад main — общий; .corepack.env из копии не читается ни установкой, ни запуском",
      stores(c0) == (os.path.join(shared, "pnpm"), [os.path.join(shared, "corepack")] * 2, ["0", "0"]), stores(c0))
R.profile = seen_profile
c0 = len(calls())
res, rid = run("queue", "list", flags=["--pr", "7"])
R.profile = real_profile
pnpm, homes, envf = stores(c0)
own = R.home("w") + os.sep
check("PR: склад pnpm и corepack свой, в папке заявки, а не общий", pnpm.startswith(own)
      and all(h.startswith(own) for h in homes) and envf == ["0", "0"], (pnpm, homes, envf))
check("PR: профиль установки открывает свой склад, общий — нет", len(profiles) == 2
      and f"(subpath {O._q(os.path.dirname(pnpm))})" in profiles[0]
      and all(O._q(shared) not in p for p in profiles), profiles[:1])
check("PR: свой склад удалён с папкой заявки", not os.path.exists(os.path.dirname(pnpm)))
n = len(touches)
for i in (1, 2):
    res, rid = run("queue", "list", flags=["--pr", "7"])
    check(f"13. PR, запуск {i}: свой Touch ID, код head PR", len(touches) == n + i and res.get("sha") == PR
          and "КОД-MAIN pr" in text(rid), res)
check("13. в окне сказано про изменённый скрипт; согласие PR не запомнено", "ИЗМЕНЕНЫ" in touches[-1]
      and R.load_state()["approved"] == ok, touches[-1])
check("окно PR: код из PR, отличается от main, без обещания на будущее", "Код взят из PR 7" in touches[-1]
      and "отличается от main" in touches[-1] and "без вопросов" not in touches[-1], touches[-1])
res, rid = run("queue", "list", flags=["--pr", "8"])
refused("PR нет на сервере — отказ", res, rid, "не найден")
for name, files in (("тело скрипта", {"web/package.json": web("node ../tool.cjs new")}),
                    ("lock", {"pnpm-lock.yaml": "lockfileVersion: '9.0'\n# x\n"})):
    commit(SERVER, files, name)
    c0 = len(calls())
    res, rid = run("queue", "list")
    refused(f"2. {name} на main изменился — отказ", res, rid, "изменились")
    check(f"2. {name}: процесс не стартовал", len(calls()) == c0)
    res, rid = run("queue", "list", flags=["--approve"])
    check(f"2. {name}: после Touch ID идёт", res.get("code") == 0, res)
commit(SERVER, {"web/package.json": web("node ../tool.cjs")}, "как было")

# --- прерванный проход, замок, тик ---------------------------------------------------------------------------------
st = R.load_state()
lost = "20261227-130000-abcdef"
st["live"] = {"id": lost, "qdir": os.path.join(CACHE, W, "outside")}
R.save_state(st)
os.makedirs(R.home("w", "dead", "c"))
O.main(["run", "--env-pass"])
check("прерванный проход: заявке — итог, копии нет", "прерван" in (O.load_result(st["live"]["qdir"], lost) or {}).get("why", "")
      and os.listdir(R.home("w")) == [] and R.load_state()["live"] is None)
real_exec, R.execute = R.execute, lambda *a: (_ for _ in ()).throw(ValueError(DSN))
res, rid = run("queue", "list", flags=["--approve"])
R.execute = real_exec
check("сбой с ключом в тексте исключения — наружу только класс", "ValueError" in res.get("why", "") and PW not in json.dumps(res), res)
check("очередь пуста — тику дела нет", O.pending_env() is False)
say(W, "run", "--env", "queue", "--wait", "0", "--", "list")
check("тик: заявка run --env — дело своему проходу, не тестам и серверам", O.pending_env() is True
      and not O._queued_ids(("test", "serve")))
os.environ["PANTHEON_DRYRUN"] = "1"
P.outside_kick()
os.environ.pop("PANTHEON_DRYRUN")
check("тик зовёт outside-run-env", "outside-run-env" in open(P.path("dryrun.log")).read())
O.main(["run", "--env-pass"])

# --- 8, 9: настоящая песочница -------------------------------------------------------------------------------------
# --- 14: миграция роли только с SELECT ---
sql = [ln.split("--")[0].strip().lower() for ln in open(os.path.join(HERE, "..", "docs", "run-env-ro-role.sql"), encoding="utf-8")]
grants = [ln for ln in sql if ln.startswith("grant")]
check("14. миграция: роль из RO_USER без входа и пароля, права — только usage схемы и select",
      any(ln.startswith(f"create role {R.RO_USER} nologin noinherit") for ln in sql) and "password" not in " ".join(sql)
      and len(grants) == 2 and all(re.match(r"grant (usage on schema|select on) ", ln) for ln in grants)
      and all(" for select to " in ln for ln in sql if ln.startswith("create policy")), sql)

if MAC:
    O.SANDBOX_EXEC, R.PNPM = "/usr/bin/sandbox-exec", "/usr/bin/true"
    hits = len(FOREIGN_HITS)
    res, rid = run("queue", *BOX)
    out = text(rid)
    check("8. запись в копию и TMPDIR — да, вне копии — EPERM", "в-копию да в-tmp да наружу EPERM" in out
          and not os.path.exists(OUTSIDE_FILE), (res, out))
    check("9. узел записи доступен через туннель", "база hello-db" in out and DB_HITS, out)
    check("9. порт localhost не из записи закрыт", "чужой-порт EPERM" in out and len(FOREIGN_HITS) == hits, out)
    check("9. узел не из записи — отказ", "чужой-узел EPERM" in out, out)
    check("8. копия удалена, хотя скрипт снял права с папки", os.listdir(R.home("w")) == [])
else:
    print("пропущено: нужен macOS — пп. 8 и 9 в настоящей песочнице")
prof = R.profile(R.home("w"), [1234])
with open(prof) as fh:
    prof_text = fh.read()
check("9. профиль: сеть закрыта, открыт только порт туннеля", prof_text.rindex("(deny network*)")
      < prof_text.index('(allow network-outbound (remote ip "localhost:1234"))') and "(deny file-write*)" in prof_text)
os.unlink(prof)

# --- 11: журнал; уборка --------------------------------------------------------------------------------------------
grep = subprocess.run(["grep", "-rlF", "-e", PW, "-e", b64[0][8:60], STATE, os.path.join(CACHE, W)],
                      capture_output=True, text=True).stdout.split()
check("11. ключа нет нигде, кроме его файла", grep == [R.home("latark__app.env")]
      or [os.path.realpath(x) for x in grep] == [R.home("latark__app.env")], grep)
done = [e for e in events(kind="run-env") if e.get("event") == "done"]
check("11. у запуска в журнале — start и done с SHA, отпечатком и именем ключа", done and all(
    e.get("sha") and e.get("pin") and e.get("keys") == ["DB_URL"] for e in done)
    and len([e for e in events(kind="run-env") if e.get("event") == "start"]) >= len(done))
check("rm: запись и согласие убраны", owner("rm", "queue")[0] == 0 and "queue" not in R.load_list()
      and "queue" not in R.load_state()["approved"])

# --- текст окна ------------------------------------------------------------------------------------------------------
def window_of(body, pr=None, keys=("DB_URL",)):
    """Текст окна consent при совпавших отпечатках (main и PR различаются только файлами кода)."""
    req = {"name": "queue", "approve": True, **({"pr": pr} if pr else {})}
    R.consent({"approved": {}, "starts": {}, "live": None}, req, {**ENTRY, "keys": list(keys)}, W, body, "p", "p", MAIN1)
    return touches[-1]


finger[0] = 0
same = window_of("node q.cjs", pr=7)
check("окно PR при той же строке скрипта — всё равно «отличается от main»", "Код взят из PR 7" in same
      and "отличается от main" in same and "ИЗМЕНЕНЫ" not in same, same)
main_text = window_of("node q.cjs")
check("окно main: обещает только запись, строку, lock и настройки; про файлы кода — сказано",
      "пока скрипт" not in main_text and "строка скрипта, lock" in main_text
      and "Файлы кода могут меняться без нового окна" in main_text and main_text.endswith("Скрипт: node q.cjs"), main_text)
long = "node tool.cjs " + "x" * 1000 + " КОНЕЦ"
for pr in (None, 7):
    cut = window_of(long, pr=pr)
    check(f"длинный скрипт (pr={pr}) — в пределе окна и с явной пометкой", len(cut) == 400 and "Скрипт: node tool.cjs x" in cut
          and cut.endswith(f"… [обрезано, всего {len(long)} знаков]") and "КОНЕЦ" not in cut, cut)
try:
    window_of(long, keys=("K" * 400,))
    check("шапка окна длиннее окна — отказ, а не тихий срез", False, touches[-1])
except R.Refused as e:
    check("шапка окна длиннее окна — отказ, а не тихий срез", "не помещается" in str(e), str(e))

print(f"{TOTAL[0] - len(FAILS)} из {TOTAL[0]} прошли")
sys.exit(1 if FAILS else 0)
