#!/usr/bin/env python3
"""Местные копии owner-log и записей шлюза (metis-1028, lib/logs_backup.py): снимок, порча и пропажа журнала, ротация,
проба восстановления и само восстановление, отказ в окне Claude Code.

Запуск: python3 -I plugins/pantheon/tests/test_logs_backup.py  (код выхода 0 — все прошли)
Всё во временной папке; настоящие ~/.local/state/pantheon и ~/.claude не читаются и не пишутся.
"""
import atexit
import contextlib
import fcntl
import importlib.util
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
LIB = os.path.join(os.path.dirname(HERE), "lib")
sys.path.insert(0, HERE)
from _py311 import PY311, mkroot  # noqa: E402

ROOT = os.path.realpath(mkroot("logs-backup-"))
atexit.register(shutil.rmtree, ROOT, True)
for var in ("PANTHEON_DRYRUN", "PANTHEON_ROLE", "CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT"):
    os.environ.pop(var, None)

FAILS, TOTAL = [], [0]


def check(name, cond, extra=""):
    TOTAL[0] += 1
    if not cond:
        FAILS.append(name)
        print(f"FAIL {name} [{str(extra)[-600:]}]")


spec = importlib.util.spec_from_file_location("logs_backup_under_test", os.path.join(LIB, "logs_backup.py"))
M = importlib.util.module_from_spec(spec)
spec.loader.exec_module(M)

T0 = 1_800_000_000
SECRET = "СЛОВА-ВЛАДЕЛЬЦА-777"
ZEUS, REC, CARRY = "owner-log/zeus.md", "merge-gate/records.jsonl", "merge-gate/carry.jsonl"
BOARD = "owner-log/board.jsonl"
DAY = 86400


def when(days, t=T0):
    """Местное время записи возрастом days дней на время t."""
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t - days * DAY))


def said(days, text):
    return f"## {when(days)} · пометка\n{text}\n\n".encode()


def answer(days, n):
    return json.dumps({"time": when(days).replace(" ", "T"), "id": n}).encode() + b"\n"


FIRST = {ZEUS: said(1, SECRET), BOARD: answer(1, "x-1"),
         "owner-log/merge-approve.log": b"sha\n", REC: b'{"v":1}\n{"v":2}\n', CARRY: b'{"kind":"carry"}\n'}


class Box:
    """Своя STATE с журналами и перехваченными тревогами."""

    def __init__(self, name, files=FIRST):
        self.state = os.path.join(ROOT, name, "pantheon")
        self.alerts, self.t = {}, T0
        os.makedirs(self.state)
        for n, data in files.items():
            self.put(n, data)

    def path(self, name):
        return os.path.join(self.state, name)

    def put(self, name, data, how="wb"):
        os.makedirs(os.path.dirname(self.path(name)), exist_ok=True)
        with open(self.path(name), how) as fh:
            fh.write(data)
        os.chmod(self.path(name), 0o600)

    def get(self, name):
        with open(self.path(name), "rb") as fh:
            return fh.read()

    def tick(self, step=M.EVERY):
        self.t += step
        M.tick(self.t, self.state, lambda key, value, text, who: self.alerts.__setitem__(key, text),
               lambda key: self.alerts.pop(key, None))
        return self.alerts

    def snaps(self):
        return M.snapshots(self.state)

    def copy(self, name, snap=None):
        with open(os.path.join(M.root(self.state), snap or self.snaps()[0], name), "rb") as fh:
            return fh.read()

    def cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = M.main(list(args), self.state, self.t)
        return rc, out.getvalue(), err.getvalue()

    def tree(self):
        """Всё под STATE, вместе с папкой копий: путь → байты (кроме файла блокировки)."""
        got = {}
        for d, _, files in os.walk(self.state):
            for f in files:
                if f != ".lock":
                    with open(os.path.join(d, f), "rb") as fh:
                        got[os.path.join(d, f)] = fh.read()
        return got


@contextlib.contextmanager
def env(**kw):
    os.environ.update(kw)
    try:
        yield
    finally:
        for k in kw:
            os.environ.pop(k, None)


# --- снимок -------------------------------------------------------------------
b = Box("snap")
b.put("owner-log/unconfirmed/x.md", b"not owner")
b.put("owner-log/.hidden.md", b"x")
os.chmod(b.path(CARRY), 0o400)
os.umask(0)  # права копий не зависят от umask прохода
b.tick()
os.umask(0o022)
check("снимок один, журналы байт в байт", len(b.snaps()) == 1 and all(b.copy(n) == d for n, d in FIRST.items()), b.snaps())
check("тревоги нет", not b.alerts, b.alerts)
check("папки над копиями, созданные проходом, — 0700", all(
    os.path.isdir(b.path(x)) and stat.S_IMODE(os.stat(b.path(x)).st_mode) == 0o700
    for x in ("outside", "outside/test-env")))
SNAP = os.path.join(M.root(b.state), b.snaps()[0])
check("unconfirmed и скрытые файлы не копируются",
      sorted(json.load(open(os.path.join(SNAP, "manifest.json")))["files"]) == sorted(FIRST), os.listdir(SNAP))
MODES = {os.path.relpath(p, SNAP): stat.S_IMODE(os.stat(p).st_mode)
         for d, ds, fs in os.walk(SNAP) for p in [os.path.join(d, x) for x in ds + fs]}
check("права: папки 0700, файлы 0600, у исходного 0400 — 0400",
      stat.S_IMODE(os.stat(M.root(b.state)).st_mode) == 0o700 and stat.S_IMODE(os.stat(SNAP).st_mode) == 0o700
      and all(m == (0o400 if n == CARRY else 0o700 if n in ("owner-log", "merge-gate") else 0o600)
              for n, m in MODES.items()), MODES)
b.tick()
check("без изменений нового снимка нет", len(b.snaps()) == 1)
b.put(ZEUS, b"more\n", "ab")
b.tick(step=60)
check("раньше часа прохода нет", len(b.snaps()) == 1)
b.tick()
check("дописанный журнал — новый снимок без тревоги", len(b.snaps()) == 2 and b.copy(ZEUS).endswith(b"more\n") and not b.alerts)

e = Box("empty", {})
e.tick()
check("журналов нет — папка копий не заводится", not os.path.exists(M.root(e.state)) and not e.alerts)
with env(PANTHEON_DRYRUN="1"):
    d = Box("dry")
    d.tick()
check("PANTHEON_DRYRUN=1 — ничего", not os.path.exists(M.root(d.state)))

# --- порча --------------------------------------------------------------------
for case, spoil, word in (
        ("gone", lambda x: os.remove(x.path(REC)), "файла нет"),
        ("cut", lambda x: x.put(REC, FIRST[REC][:5]), "стал короче"),
        ("zero", lambda x: x.put(REC, b""), "стал короче"),
        ("other", lambda x: x.put(REC, b"\0" * 99), "начало не совпадает"),
        ("link", lambda x: (os.rename(x.path(REC), x.path("moved")), os.symlink(x.path("moved"), x.path(REC))), "не прочитать"),
        ("dir", lambda x: (os.remove(x.path(REC)), os.mkdir(x.path(REC))), "не обычный файл")):
    c = Box("bad-" + case)
    c.tick()
    spoil(c)
    text = c.tick().get(M.ALERT_KEY, "")
    check(f"{case}: тревога с именем и причиной, без текста журнала", REC in text and word in text and SECRET not in text, text)
    for i in range(M.KEEP + 3):  # другой журнал растёт, ротация идёт
        c.put(ZEUS, b"line %d\n" % i, "ab")
        c.tick()
    check(f"{case}: ротация оставила {M.KEEP} снимков, целая копия — в последнем",
          len(c.snaps()) == M.KEEP and c.copy(REC) == FIRST[REC], c.snaps())
    rc, out, err = c.cli("status")
    check(f"{case}: status — код 1, причина последней строкой", rc == 1 and "расхождением 1" in err.splitlines()[-1], out + err)
    before = c.tree()
    rc, out, err = c.cli("restore")
    check(f"{case}: проба — код 0, ничего не изменено", rc == 0 and c.tree() == before and "ничего не изменено" in out, out + err)
    zeus = c.get(ZEUS)
    rc, out, err = c.cli("restore", "--apply")
    check(f"{case}: --apply возвращает журнал байт в байт, 0600, обычный файл",
          rc == 0 and not os.path.islink(c.path(REC)) and c.get(REC) == FIRST[REC]
          and stat.S_IMODE(os.lstat(c.path(REC)).st_mode) == 0o600, out + err)
    aside = os.path.join(M.root(c.state), "replaced")
    kept = [os.path.join(d, n) for d, ds, fs in os.walk(aside) for n in ds + fs if n == "records.jsonl"]
    check(f"{case}: прежний файл отложен", len(kept) == (0 if case == "gone" else 1), kept)
    check(f"{case}: целый журнал не тронут, текст не печатается", c.get(ZEUS) == zeus and SECRET not in out + err)
    check(f"{case}: следующий проход снимает тревогу", not c.tick(step=60), c.alerts)

w = Box("whole")
w.tick()
shutil.rmtree(w.path("owner-log"))
shutil.rmtree(w.path("merge-gate"))
check("пропали обе папки журналов: тревога по всем журналам", all(n in w.tick()[M.ALERT_KEY] for n in FIRST), w.alerts)
rc, out, err = w.cli("restore", "--apply")
check("пропали обе папки журналов: возвращены все журналы", rc == 0 and all(w.get(n) == x for n, x in FIRST.items()), out + err)
check("папки журналов — 0700", stat.S_IMODE(os.stat(w.path("owner-log")).st_mode) == 0o700)

# --- уборка по сроку (watch.py owner_logs) — не порча ------------------------------
spec = importlib.util.spec_from_file_location("watch_under_test", os.path.join(LIB, "watch.py"))
W = importlib.util.module_from_spec(spec)
spec.loader.exec_module(W)


class Core:
    """Ядро для настоящей уборки owner_logs над папкой Box: тревоги — в alerts."""

    def __init__(self, box):
        self.box, self.alerts = box, []

    def path(self, *names):
        return os.path.join(self.box.state, *names)

    def read_json(self, p, default):
        if not os.path.exists(p):
            return default
        with open(p, encoding="utf-8") as fh:
            return json.load(fh)

    def write_json(self, p, doc):
        with open(p, "w", encoding="utf-8") as fh:
            json.dump(doc, fh)

    def alert_once(self, key, *a, **kw):
        self.alerts.append(key)

    def lock(self, name):
        return contextlib.nullcontext()


def clean(box):
    W.P = Core(box)
    W.owner_logs(box.t)
    return W.P.alerts


def pin(days, frac=0):
    """Закрепление выкладки: time — число секунд, как пишет handoff.py."""
    return json.dumps({"op": "pin", "time": T0 - days * DAY + frac}).encode() + b"\n"


OLD, PINS = "owner-log/athena.md", "owner-log/deploy-pins.jsonl"
# несуразное время: уборка не падает и строку не трогает
ODD = b"".join(b'{"op": "pin", "time": %s}\n' % x for x in (b"NaN", b"Infinity", b"-Infinity", b"1e300", b"9" * 400, b"-5", b"0",
                                                          b"1800000000000", b"true"))
AGED = {ZEUS: said(40, "давнее") + said(31, "старое") + said(29.5, "почти старое") + said(1, "свежее"),
        BOARD: answer(40, "x-1") + answer(2, "x-2"), OLD: said(35, "только старое"),
        PINS: pin(40) + pin(31, 0.5) + ODD + pin(29) + pin(2, 0.5), "owner-log/merge-approve.log": b"sha\n", REC: FIRST[REC]}
u = Box("cleanup", AGED)
os.chmod(u.path("owner-log"), 0o700)
u.tick()
check("уборка: первый снимок держит все журналы", u.copy(OLD) == AGED[OLD] and not u.alerts, u.alerts)
got = clean(u)
check("уборка: старое ушло, свежее осталось, журнал без свежих записей удалён", not got
      and u.get(ZEUS) == said(29.5, "почти старое") + said(1, "свежее") and u.get(BOARD) == answer(2, "x-2")
      and not os.path.exists(u.path(OLD)), got)
check("уборка: закрепления с time-числом — свежие остались, старше срока убраны, несуразные целы",
      os.path.exists(u.path(PINS)) and u.get(PINS) == ODD + pin(29) + pin(2, 0.5))
rc, out, err = u.cli("restore")
check("уборка: restore возвращать нечего", rc == 0 and "возвращать нечего" in out and "старше срока" in out, out + err)
u.put(ZEUS, said(0, "новое"), "ab")
u.put(BOARD, answer(0, "x-3"), "ab")
u.put(PINS, pin(0), "ab")
check("уборка: тревоги нет", not u.tick(), u.alerts)
check("уборка: новая запись в снимке, удалённого журнала в нём нет", u.copy(ZEUS).endswith(said(0, "новое"))
      and u.copy(BOARD) == answer(2, "x-2") + answer(0, "x-3")
      and u.copy(PINS) == ODD + pin(29) + pin(2, 0.5) + pin(0) and not os.path.exists(os.path.join(M.root(u.state), u.snaps()[0], OLD)))
rc, out, err = u.cli("restore", u.snaps()[-1], "--apply")
check("уборка: --apply старого снимка журналы не откатывает", rc == 0 and "возвращать нечего" in out
      and u.get(ZEUS).endswith(said(0, "новое")) and not os.path.exists(u.path(OLD)), out + err)
rc, out, err = u.cli("status")
check("уборка: status — код 0", rc == 0, out + err)
u.put(OLD, said(0, "снова пишет"))
check("уборка: журнал начат заново — тревоги нет, он в снимке", not u.tick() and u.copy(OLD) == said(0, "снова пишет"), u.alerts)

TAIL = said(29.5, "почти старое") + said(1, "свежее")
for case, name, data in (
        ("пропала запись моложе срока", ZEUS, said(1, "свежее") + said(0, "новое")),
        ("пропала последняя запись", ZEUS, said(29.5, "почти старое")),
        ("изменена оставшаяся запись", ZEUS, TAIL.replace("почти старое".encode(), "подменённое!".encode())),
        ("пропала старая запись из середины", ZEUS, said(40, "давнее") + TAIL),
        ("журнал со свежими записями удалён", ZEUS, None),
        ("пустой файл", ZEUS, b""),
        ("мусор вместо журнала", ZEUS, b"\0" * 99),
        ("пустой файл вместо устаревшего журнала", OLD, b""),
        ("мусор вместо устаревшего журнала", OLD, b"\0" * 99),
        ("пропала свежая строка доски", BOARD, answer(0, "x-3")),
        ("пропало свежее закрепление", PINS, ODD + pin(2, 0.5)),
        ("удалены свежие закрепления", PINS, None),
        ("удалён журнал .log", "owner-log/merge-approve.log", None),
        ("удалён журнал шлюза", REC, None)):
    v = Box("aged-" + str(TOTAL[0]), AGED)
    v.tick()
    if data is None:
        os.remove(v.path(name))
    else:
        v.put(name, data)
    text = v.tick().get(M.ALERT_KEY, "").split(". Копии")[0]
    check(f"{case}: тревога только об этом журнале, целая копия осталась",
          [n for n in AGED if n in text] == [name] and v.copy(name) == AGED[name], text)

TZ = os.environ.get("TZ")
os.environ["TZ"] = "Europe/Berlin"
time.tzset()
names = [M.stamp(1792889400 + i * 1800) for i in range(4)]  # 25.10.2026, ночь перевода часов назад: 02:30 дважды
check("имена снимков идут по порядку и при переводе часов", names == sorted(set(names)), names)
os.environ.pop("TZ") if TZ is None else os.environ.__setitem__("TZ", TZ)
time.tzset()

# --- отказы -------------------------------------------------------------------
r = Box("refuse")
r.tick()
old = r.snaps()[0]
r.put(ZEUS, b"new words\n", "ab")
grown = r.get(ZEUS)
rc, out, err = r.cli("restore", old, "--apply")
check("журнал новее копии не откатывается", rc == 0 and r.get(ZEUS) == grown and "возвращать нечего" in out, out + err)
os.remove(r.path(REC))
os.remove(r.path(CARRY))
for var in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "PANTHEON_ROLE"):
    with env(**{var: ""}):
        a, f = r.cli("restore", "--apply"), r.cli("run", "--fresh")
    check(f"{var}: --apply и --fresh — код 2, журнала нет", a[0] == f[0] == 2 and "терминал" in a[2]
          and not os.path.exists(r.path(REC)) and len(r.snaps()) == 1, a + f)
rc, out, err = r.cli("restore", CARRY, "--apply")
check("restore <журнал> — только он", rc == 0 and r.get(CARRY) == FIRST[CARRY] and not os.path.exists(r.path(REC)), out + err)
with open(os.path.join(M.root(r.state), old, REC), "ab") as fh:
    fh.write(b"forged\n")
os.remove(r.path(CARRY))
rc, out, err = r.cli("restore", "--apply")
check("копия с чужим sha: код 1 до первой записи", rc == 1 and "испорчена" in err.splitlines()[-1]
      and not os.path.exists(r.path(CARRY)) and not os.path.exists(r.path(REC)), out + err)
check("целых копий нет — тревога об этом", "целых копий нет" in r.tick().get(M.ALERT_KEY, ""), r.alerts)
for args, code in ((["restore", "20200101-000000"], 1), (["restore", "owner-log/../x.md"], 1), (["restore", "--force"], 2),
                   (["run", "x"], 2), ([], 2), (["nope"], 2)):
    rc, out, err = r.cli(*args)
    check(f"{args}: код {code}, причина в stderr", rc == code and err.strip(), out + err)

g = Box("manifest")
g.tick()
MAN = os.path.join(M.root(g.state), g.snaps()[0], "manifest.json")
with open(MAN, "w") as fh:
    json.dump({"files": {"../../evil.md": {"sha256": "0", "size": 1}}}, fh)
rc, out, err = g.cli("restore", "--apply")
check("имя вне списка журналов в описи — отказ", rc == 1 and "опись" in err, out + err)
g.tick()
check("испорченный снимок — следующий проход пишет новый", len(g.snaps()) == 2 and g.copy(REC) == FIRST[REC])

n = Box("newfile")
n.tick()
os.remove(n.path(REC))
real_link = os.link


def racing(src, dst, **kw):
    n.put(REC, b"fresh\n")
    return real_link(src, dst, **kw)


os.link = racing
rc, out, err = n.cli("restore", "--apply")
os.link = real_link
check("журнал появился во время восстановления — отказ, поверх не пишет", rc == 1 and n.get(REC) == b"fresh\n"
      and "появился" in err, out + err)

f = Box("fresh")
f.tick()
f.put(REC, b"trimmed\n")
os.remove(f.path(CARRY))
f.tick()
rc, out, err = f.cli("run", "--fresh")
check("run --fresh: новый снимок без пропавшего журнала", rc == 0 and f.copy(REC) == b"trimmed\n"
      and not os.path.exists(os.path.join(M.root(f.state), f.snaps()[0], CARRY)), out + err)
rc, out, err = f.cli("run", "--fresh")
check("снимок с этим временем уже есть — код 1, прежний цел", rc == 1 and "уже есть" in err and f.copy(REC) == b"trimmed\n", out + err)
check("после --fresh тревоги нет: старые копии больше не образец", not f.tick(), f.alerts)

k = Box("lock")
k.tick()
fd = os.open(os.path.join(M.root(k.state), ".lock"), os.O_RDWR)
fcntl.flock(fd, fcntl.LOCK_EX)
rc, out, err = k.cli("run")
check("идёт другой проход — код 1", rc == 1 and "другой проход" in err, out + err)
os.close(fd)
s = Box("rootlink")
os.makedirs(os.path.join(ROOT, "elsewhere"))
os.makedirs(os.path.dirname(M.root(s.state)))
os.symlink(os.path.join(ROOT, "elsewhere"), M.root(s.state))
check("папка копий — ссылка: тревога, по ссылке не пишет", M.CRASH_KEY in s.tick() and not os.listdir(os.path.join(ROOT, "elsewhere")))

# --- проводка в pantheon.py ------------------------------------------------------
p = Box("cli")
ENV = {"HOME": os.path.join(ROOT, "cli"), "PATH": "/usr/bin:/bin", "PANTHEON_STATE": p.state, "PANTHEON_TEST": "1",
       "PANTHEON_NOW": str(T0), "PANTHEON_HOME": os.path.join(ROOT, "cli", "ai")}
got = subprocess.run([PY311, "-I", os.path.join(LIB, "pantheon.py"), "logs-backup", "run"], env=ENV, capture_output=True, text=True)
check("pantheon logs-backup run — снимок", got.returncode == 0 and len(p.snaps()) == 1, got.stdout + got.stderr)
with open(os.path.join(LIB, "pantheon.py"), encoding="utf-8") as fh:
    SRC = fh.read()
TICK = SRC.split("\ndef tick():", 1)[1].split("\ndef ", 1)[0]
check("tick() зовёт копии до условия главного Mac: журналы у каждого Mac свои",
      0 < TICK.find('_plugin_map_mod("logs_backup").tick(t, STATE, alert_once, clear_once)') < TICK.find("me == primary:"))
GUARD = os.path.join(HERE, "..", "..", "guard", "hooks")  # в копии одного плагина (проверка установки) его нет
READERS = [os.path.join(os.path.dirname(LIB), "hooks", "ctx.py")] + [
    os.path.join(d, x) for d in (LIB, GUARD) if os.path.isdir(d) for x in os.listdir(d) if x.endswith(".py")]
check("копии читает только logs_backup.py: ни согласие, ни шлюз их не знают", not [
    x for x in READERS if os.path.basename(x) != "logs_backup.py" and "owner-log-backup" in open(x, encoding="utf-8").read()])

# --- папка копий под уже действующими правилами ------------------------------------
HOME = os.path.join(ROOT, "home")
STATE = os.path.join(HOME, ".local", "state", "pantheon")
os.makedirs(STATE)
COPY = os.path.join(M.root(STATE), "20261227-100000", ZEUS)
PROBE = """
import importlib.util, json, sys
spec = importlib.util.spec_from_file_location("pantheon", sys.argv[1])
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
print(json.dumps([m.STATE, m.WINDOW_SECRET_DIRS, m.secret_read_rules()]))
"""
got = subprocess.run([PY311, "-I", "-c", PROBE, os.path.join(LIB, "pantheon.py")], capture_output=True, text=True,
                     env={"HOME": HOME, "PATH": "/usr/bin:/bin"})
state, secret, rules = json.loads(got.stdout) if got.returncode == 0 else ("", [], [])
check("STATE пробы — та же", state == STATE, got.stderr or state)
check("Bash окна: копия внутри WINDOW_SECRET_DIRS (denyRead)", any(COPY.startswith(x + "/") for x in secret), secret)
check("Read, Grep, Glob окна: копия под правилом Read(…/**)", any(
    x.endswith("/**)") and COPY.startswith(x[len("Read("):-len("**)")].replace("~", HOME, 1)) for x in rules), rules)
if os.path.isdir(GUARD):
    for tool, args in (("Write", {"file_path": COPY, "content": "x"}), ("Bash", {"command": f"echo x >> {COPY}"})):
        event = {"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": args, "cwd": HOME, "agent_type": "argus",
                 "agent_id": "a1", "session_id": "s"}
        got = subprocess.run([PY311, "-I", os.path.join(GUARD, "guard.py"), "--strict"], input=json.dumps(event),
                             env={"HOME": HOME, "PATH": "/usr/bin:/bin"}, capture_output=True, text=True)
        check(f"guard: {tool} роли в копию — отказ pantheon-acl", "pantheon-acl" in got.stdout + got.stderr
              and "owner-log" in got.stdout + got.stderr, got.stdout + got.stderr)
else:
    print("skip guard: соседнего плагина нет (копия одного плагина)")

print(f"тестов: {TOTAL[0]}, не прошло: {len(FAILS)}")
sys.exit(1 if FAILS else 0)
