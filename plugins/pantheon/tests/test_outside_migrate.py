# ruff: noqa: F405
"""`pantheon supabase migrate` из окна роли (metis-1133, lib/outside_migrate.py): заявка, проход вне песочницы, отказы до
ключа и базы, ключ только своего проекта и нигде не виден, прерванный проход не повторяет запись, мутанты.
Ключ вымышлен; psql, pg_dump и сервер GitHub подменены, портов нет. Запуск: python3.14 -I tests/test_outside_migrate.py."""
import contextlib
import hashlib
import io
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _outside_common import *  # noqa: F403,E402
from _outside_common import _ROOT  # noqa: E402

M, S, R = O.sub_mod("migrate"), O.sub_mod("claude-sync").sm(), O.sub_mod("run")
M.WAIT = 0
W, ALIEN = "w-a", "w-b"
PW, PW_ALIEN = "k3Fz8Wq1Lm5Xp0Rt7Vb2", "Zz9Alien4Pass7Word1x"
DSN = f"postgresql://postgres.proj:{PW}@db.example.invalid:6543/postgres?sslmode=require"
MIG = "supabase/migrations/20261101000000_a.sql"
MIG2 = "supabase/migrations/20261102000000_b.sql"
LOCAL = "supabase/migrations/20261103000000_local.sql"
BADSQL = "supabase/migrations/20261104000000_bad.sql"
SQL = "create table t1 (id int);\n"

# --- «сервер GitHub», рабочие копии, окна ----------------------------------------------------------------------------
SERVER = os.path.join(_ROOT, "server")
os.makedirs(SERVER)
git(SERVER, "init", "-q", "-b", "main")
HEAD_MAIN = commit(SERVER, {MIG: SQL, MIG2: "create table t2 (id int);\n",
                            BADSQL: "create table t3 (id int);\ncommit;\n"}, "миграции")
URLS = []


def repo_url(repo):
    URLS.append(repo)
    return "file://" + SERVER


R.repo_url = repo_url
A, B = os.path.join(HOME, "projects", "mig-a"), os.path.join(HOME, "projects", "mig-b")
for d in (A, B):
    git(_ROOT, "clone", "-q", SERVER, d)
commit(A, {LOCAL: "create table local (id int);\n"}, "не слито")   # есть в копии роли, нет на сервере
for w in (W, ALIEN):
    os.makedirs(os.path.join(CACHE, w, "tmp"))
P.write_json(os.path.join(STATE, "domains.json"), {"domains": {W: ["~/projects/mig-a"], ALIEN: ["~/projects/mig-b"]}})


def pins(window, repos):
    os.makedirs(os.path.join(STATE, "repo-origins"), exist_ok=True)
    P.write_json(os.path.join(STATE, "repo-origins", window + ".json"), {"repos": repos})


PINS = {A: "https://github.com/o/a.git", B: "https://github.com/o/b.git"}   # B — чужой: его держит карта направлений
pins(W, PINS)
pins(ALIEN, {B: "https://github.com/o/b.git"})


def key(repo, text):
    os.makedirs(O.test_env_dir(), mode=0o700, exist_ok=True)
    with open(os.path.join(O.test_env_dir(), repo.replace("/", "__") + ".env"), "w", encoding="utf-8") as fh:
        fh.write(text)


# --- заглушки psql и pg_dump: журнал argv и окружения PG*, схема — файл -----------------------------------------------
BIN, LOG, ENVLOG, SCHEMA = (os.path.join(_ROOT, n) for n in ("pgbin", "pg.log", "pgenv.log", "schema.sql"))
os.makedirs(BIN)
LINE = 'echo "$0 $*" >> "$FAKE_LOG"\necho "host=$PGHOST port=$PGPORT pw=$PGPASSWORD ssl=$PGSSLMODE" >> "$FAKE_ENVLOG"\n'
STUB = {"pg_dump": LINE + '[ -n "$FAKE_DUMP_FAIL" ] && [ -e "$FAKE_DUMP_FAIL" ] && { echo "нет связи: $PGPASSWORD" >&2; exit 1; }\n'
        'cat "$FAKE_SCHEMA"\n',
        "psql": LINE + r'''file=
sql=
while [ $# -gt 0 ]; do
    case $1 in
        -f) file=$2; shift ;;
        -c) sql=$2; shift ;;
    esac
    shift
done
if [ -n "$file" ]; then
    [ -n "${FAKE_APPLY_FAIL:-}" ] && { echo "ERROR: postgresql://postgres.proj:$PGPASSWORD@$PGHOST" >&2
        [ -n "$FAKE_DUMP_FAIL" ] && : > "$FAKE_DUMP_FAIL"; exit "$FAKE_APPLY_FAIL"; }
    cat "$file" >> "$FAKE_SCHEMA"
    [ -n "$FAKE_DUMP_FAIL" ] && : > "$FAKE_DUMP_FAIL"
    exit 0
fi
case $sql in
    *to_regclass*) echo t ;;
    *count*) echo "${FAKE_COUNT:-0}" ;;
esac
'''}
for name, body in STUB.items():
    with open(os.path.join(BIN, name), "w", encoding="utf-8") as fh:
        fh.write("#!/bin/sh\n" + body)
    os.chmod(os.path.join(BIN, name), 0o755)
O.LIBPQ_BINS = (BIN,)
os.environ.update(FAKE_LOG=LOG, FAKE_ENVLOG=ENVLOG, FAKE_SCHEMA=SCHEMA)
ALERTS = []
P.alert = lambda text, who="", **kw: ALERTS.append(text)


def fresh():
    """Чистая «база» и пустые журналы заглушек."""
    for p in (LOG, ENVLOG):
        open(p, "w").close()
    with open(SCHEMA, "w") as fh:
        fh.write("-- схема\n")


def read(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


@contextlib.contextmanager
def env(**kw):
    old = {k: os.environ.get(k) for k in kw}
    for k, v in kw.items():
        os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
    try:
        yield
    finally:
        for k, v in old.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)


def cli(cwd, *args, window=W):
    """`pantheon supabase …` из папки cwd окна window (None — вне окна) → (код, stdout, stderr)."""
    out, er, old = io.StringIO(), io.StringIO(), os.getcwd()
    os.chdir(cwd)
    try:
        with env(PANTHEON_WINDOW=window, PANTHEON_TMP=os.path.join(CACHE, window, "tmp") if window else None), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(er):
            rc = M.main(list(args))
    finally:
        os.chdir(old)
    return rc, out.getvalue(), er.getvalue()


def q(window):
    return os.path.join(CACHE, window, "outside") if window else O.root("queue")


def run_pass():
    with contextlib.redirect_stderr(io.StringIO()):
        return O.main(["run", "--migrate-pass"])


def ask(path, *flags, cwd=A, window=W):
    """Заявка окна и проход → (итог, ID)."""
    rc, out, er = cli(cwd, "migrate", path, *flags, window=window)
    rid = O.ID_RE.search(out)
    if rc != 75 or not rid:
        return {"rc": rc, "err": er}, None
    run_pass()
    return O.load_result(q(window), rid.group()) or {}, rid.group()


SEQ = [0]


def put(window, **over):
    """Заявка, положенная в очередь мимо команды (её пишет окно — поля любые) → ID."""
    SEQ[0] += 1
    rid = f"20261227-1200{SEQ[0]:02d}-abcdef"
    req = {"v": 1, "id": rid, "kind": M.KIND, "time": "2026-12-27T12:00:00+0000", "by": "", "dir": A, "path": MIG,
           "sha256": hashlib.sha256(SQL.encode()).hexdigest(), **over}
    os.makedirs(q(window), mode=0o700, exist_ok=True)
    with open(os.path.join(q(window), req["id"] + ".req.json"), "w", encoding="utf-8") as fh:
        json.dump({k: v for k, v in req.items() if v is not None}, fh)
    return req["id"]


def forged(window=W, **over):
    rid = put(window, **over)
    run_pass()
    return O.load_result(q(window), rid) or {}


def leaked(*words):
    """Файлы STATE (кроме папки ключей), кэшей окон и журнала argv, где есть хоть одно из words."""
    hits = []
    for top in (STATE, CACHE):
        for d, dirs, files in os.walk(top):
            if d == O.test_env_dir():
                dirs[:] = []
                continue
            for n in files:
                with open(os.path.join(d, n), "rb") as fh:
                    body = fh.read()
                hits += [os.path.join(d, n) for x in words if x.encode() in body]
    return hits + [LOG for x in words if x in read(LOG)]


# --- 1: --dry-run — сверка без ключа и без базы ------------------------------------------------------------------------
fresh()
rc, out, er = cli(A, "migrate", MIG, "--dry-run")
rid = O.ID_RE.search(out).group()
req = json.loads(read(os.path.join(q(W), rid + ".req.json")))
check("окно подаёт заявку в свою очередь: код 75, пока прохода не было", rc == 75 and "плановый проход" in out, (rc, out, er))
check("в заявке — папка, путь и sha256 файла, без адреса и ключа", set(req) == M.FIELDS | {"dry"} and req["dir"] == A
      and req["path"] == MIG and req["sha256"] == hashlib.sha256(SQL.encode()).hexdigest() and req["dry"] is True, req)
check("тик: заявка миграции — дело своему проходу, не тестам, серверам и run --env",
      O.pending_migrate() and not O.pending_env() and not O._queued_ids(("test", "serve")))
O.main(["run", "--env-pass"])
check("чужой проход заявку не съел", os.path.isfile(os.path.join(q(W), rid + ".req.json")))
with env(PANTHEON_DRYRUN="1"):
    P.outside_kick()
    dry = read(P.path("dryrun.log"))
    open(P.path("dryrun.log"), "w").close()
    with P.lock("outside-migrate", block=False):
        P.outside_kick()
        busy = read(P.path("dryrun.log"))
check("тик зовёт outside-migrate, а при занятом замке — нет", "outside-migrate" in dry and "outside-migrate" not in busy,
      (dry, busy))
with P.lock("outside-migrate", block=False):
    rc = run_pass()
check("замок занят — второй проход выходит с 0, заявка цела", rc == 0 and os.path.isfile(os.path.join(q(W), rid + ".req.json")))
check("проход: код 0", run_pass() == 0)
res = O.load_result(q(W), rid) or {}
check("--dry-run: done, коммит main в итоге, «база не тронута»", res.get("state") == "done" and res.get("code") == 0
      and res.get("sha") == HEAD_MAIN and "база не тронута" in res.get("note", ""), res)
check("--dry-run: ключа нет, базу не звали", read(LOG) == "" and O.test_keys("o/a") == ({}, None, []))
check("адрес ветки — по закреплённому репозиторию окна", URLS == ["o/a"], URLS)
check("очередь пуста, файла живой заявки нет — тику дела нет", not O.pending_migrate())
with env(PANTHEON_TMP=os.path.join(CACHE, W, "tmp")), contextlib.redirect_stdout(io.StringIO()) as buf:
    code = O.wait_result(q(W), rid, 3)
check("роль видит итог и причину командой ожидания", code == 0 and "проверено" in buf.getvalue(), buf.getvalue())

# --- 2: отказы до ключа и до базы (ключ уже лежит) ---------------------------------------------------------------------
key("o/a", f"SUPABASE_DB_URL={DSN}\n")
key("o/b", f"SUPABASE_DB_URL={DSN.replace(PW, PW_ALIEN)}\n")
real_keys, KEY_READS = O.test_keys, []


def spy(repo):
    KEY_READS.append(repo)
    return real_keys(repo)


O.test_keys = spy


def refused(name, res, words):
    check(name + " — отказ без ключа и базы", res.get("state") == "failed" and words in res.get("why", "")
          and read(LOG) == "" and KEY_READS == [], (res, KEY_READS, read(LOG)))


refused("файла нет в main", ask(LOCAL)[0], "файла нет в origin/main")
with open(os.path.join(A, MIG), "a") as fh:
    fh.write("drop table t1;\n")
refused("файл роли отличается от main", ask(MIG)[0], "отличается от origin/main")
git(A, "checkout", "-q", "--", MIG)
refused("SQL не проходит проверку (COMMIT)", ask(BADSQL)[0], "свой COMMIT верхнего уровня")
refused("репозиторий чужого направления", forged(dir=B), f"репозиторий направления {ALIEN}")
refused("папка внутри репозитория", forged(dir=os.path.join(A, "supabase")), "вложенный репозиторий")
pins(W, {B: PINS[B]})
refused("репозиторий не закреплён", forged(), "нет в списке закреплённых")
pins(W, {A: "file://" + SERVER})
refused("закреплён не адрес GitHub", forged(), "не адрес github.com")
os.unlink(os.path.join(STATE, "repo-origins", W + ".json"))
refused("списка репозиториев окна нет", forged(), "не прочитан")
pins(W, PINS)
refused("общая очередь без окна", forged(window=None), "только окно роли")
refused("лишнее поле (адрес)", forged(url="https://github.com/x/y.git"), "не в формате")
refused("нет поля", forged(sha256=None), "не в формате")
refused("dry не true", forged(dry=False), "не в формате")
refused("поле не строка", forged(by=5), "не строка")
refused("sha256 не по образцу", forged(sha256="F" * 64), "нет sha256")
refused("папка с «..»", forged(dir=A + "/../mig-b"), "нет папки репозитория")
refused("папка относительная", forged(dir="mig-a"), "нет папки репозитория")
refused("не миграция", forged(path="supabase/seed.sql"), "не миграция Supabase")

# --- 3: отказ команды в окне — заявки нет ------------------------------------------------------------------------------
os.symlink(os.path.join(A, MIG), os.path.join(A, "supabase", "migrations", "20261105000000_link.sql"))
with open(os.path.join(A, "seed.sql"), "w") as fh:
    fh.write(SQL)
before = sorted(os.listdir(q(W)))
for name, args, code, words in (("не миграция", ("migrate", "seed.sql"), 1, "не миграция Supabase"),
                                ("файла нет", ("migrate", "supabase/migrations/1_no.sql"), 1, "нет такого файла"),
                                ("файл — ссылка", ("migrate", "supabase/migrations/20261105000000_link.sql"), 1, "ссылка"),
                                ("не та подкоманда", ("push", MIG), 2, "supabase"),
                                ("два файла", ("migrate", MIG, MIG2), 2, "supabase"),
                                ("чужой флаг", ("migrate", "--db-url"), 2, "supabase"),
                                ("без аргументов", (), 2, "supabase")):
    rc, out, er = cli(A, *args)
    check(f"команда окна: {name} — код {code}, причина последней строкой, заявки нет",
          rc == code and words in er.strip().splitlines()[-1] and sorted(os.listdir(q(W))) == before, (rc, er))
max_, M.FILE_MAX = M.FILE_MAX, 5
rc, out, er = cli(A, "migrate", MIG)
M.FILE_MAX = max_
check("команда окна: файл больше предела — код 1, заявки нет", rc == 1 and "больше" in er
      and sorted(os.listdir(q(W))) == before, er)
real_open, O._open_dir = O._open_dir, lambda *a, **k: None
rc, out, er = cli(A, "migrate", MIG)
O._open_dir = real_open
check("команда окна: очередь не записать — код 1 и причина", rc == 1 and "заявку не записать" in er, (rc, er))

# --- 4: применение -----------------------------------------------------------------------------------------------------
KEY_READS.clear()
res, rid = ask(MIG)
note = res.get("note", "")
check("миграция применена: done, код 0, коммит и репозиторий в итоге", res.get("state") == "done" and res.get("code") == 0
      and res.get("repo") == "o/a" and res.get("sha") == HEAD_MAIN and "применено: " + MIG in note, res)
check("в базу ушёл текст из main", SQL in read(SCHEMA))
RUN = re.search(r"журнал: (\S+)", note)
check("журнал прохода: источник, снимки и дифф схемы", RUN and HEAD_MAIN in read(os.path.join(RUN.group(1), "source.txt"))
      and "+create table t1" in read(os.path.join(RUN.group(1), "schema.diff")), note)
check("ключ базы взят только у этого репозитория", KEY_READS == ["o/a"], KEY_READS)
check("ключ дошёл до psql и pg_dump окружением PG*, папка libpq — первой в PATH", read(ENVLOG).count(f"pw={PW} ssl=require") >= 4
      and "db.example.invalid" in read(ENVLOG) and all(x.startswith(BIN) for x in read(LOG).splitlines() if "bin/" in x),
      read(LOG))
check("запись миграции в schema_migrations — тем же вызовом psql",
      any("--single-transaction" in x and "insert into supabase_migrations" in x for x in read(LOG).splitlines()), read(LOG))
check("ключа нет в итоге, журналах, очереди и argv", leaked(PW, PW_ALIEN) == [], leaked(PW, PW_ALIEN))
ev = events(rid, M.KIND)
check("событие в outside.jsonl: done, окно, репозиторий, файл", ev and ev[-1]["event"] == "done" and ev[-1]["window"] == W
      and ev[-1]["repo"] == "o/a" and ev[-1]["path"] == MIG, ev)
check("после прохода живой заявки нет", not os.path.lexists(M.live_file()))

fresh()
put(W, id=rid)
run_pass()
check("повтор ID: итог прежней заявки цел, базу не звали", read(LOG) == "" and O.load_result(q(W), rid) == res
      and events(rid, M.KIND)[-1]["event"] == "refused", events(rid))
with env(FAKE_COUNT="1"):
    res, _ = ask(MIG)
check("версия уже в schema_migrations — отказ, запись не шла", "уже применена" in res.get("why", "")
      and "--single-transaction" not in read(LOG), res)
fresh()
with env(FAKE_APPLY_FAIL="3"):
    res, rid = ask(MIG2)
check("psql упал с ключом в stderr: failed, код в причине, ключ вырезан отовсюду", res.get("state") == "failed"
      and "psql упал (код 3)" in res.get("why", "") and leaked(PW) == [], (res, leaked(PW)))
LOGS = os.path.join(STATE, "logs", "supabase-migrate")
check("psql.log есть и вместо пароля — маска", any("***" in read(os.path.join(LOGS, d, "psql.log"))
      for d in os.listdir(LOGS) if os.path.isfile(os.path.join(LOGS, d, "psql.log"))))
fresh()
with env(FAKE_DUMP_FAIL=os.path.join(_ROOT, "dump-fail")):
    res, rid = ask(MIG2)
check("миграция прошла, а снимок после — нет: «ПРИМЕНЕНА, повторять нельзя», ключа нет", res.get("state") == "failed"
      and "ПРИМЕНЕНА, повторять нельзя" in res.get("why", "") and leaked(PW) == [], (res, leaked(PW)))

# --- 5: ключ — только своего проекта -----------------------------------------------------------------------------------
fresh()
os.unlink(os.path.join(O.test_env_dir(), "o__a.env"))
res, _ = ask(MIG)
check("ключа проекта нет — отказ с командой владельца, ключ соседнего проекта не взят",
      "pantheon outside key o/a SUPABASE_DB_URL" in res.get("why", "") and read(LOG) == "", res)
key("o/a", f"SUPABASE_SECRET_KEY=sb_secret_{PW}\n")
check("другое имя ключа строкой базы не служит", "нет ключа" in ask(MIG)[0].get("why", "") and read(LOG) == "")
key("o/a", f"SUPABASE_DB_URL=postgresql://u:x@h/db?{PW}=1\n")
res, _ = ask(MIG)
check("строка ключа не разобрана — отказ без её кусков", "не разобрана" in res.get("why", "") and PW not in json.dumps(res)
      and read(LOG) == "" and leaked(PW) == [], res)
key("o/a", f"SUPABASE_DB_URL={DSN}\n")

# --- 6: сбой и прерванный проход ---------------------------------------------------------------------------------------
real_run = S.run_sql


def broken(phase):
    def f(state, url, source, out, hide, bins, applying):
        if phase == "apply":
            applying()
        raise ValueError(url)
    return f


for phase, words, alarms in (("check", "база не изменена", 0), ("apply", "неизвестно", 1)):
    S.run_sql = broken(phase)
    ALERTS.clear()
    res, rid = ask(MIG)
    check(f"сбой прохода (фаза {phase}): тревог {alarms} — только когда запись началась (metis-1596)",
          len(ALERTS) == alarms and all(rid in x and PW not in x for x in ALERTS), ALERTS)
    check(f"сбой с ключом в исключении (фаза {phase}): наружу только класс и что с базой", "ValueError" in res.get("why", "")
          and words in res["why"] and leaked(PW) == [], res)
S.run_sql = real_run


def fail(code, dump=False):
    """Миграция, на которой psql упал с кодом code (dump — и снимок схемы после не снят) → (итог, тревоги)."""
    fresh()
    ALERTS.clear()
    mark = os.path.join(_ROOT, f"dump-{code}-{len(os.listdir(_ROOT))}")
    with env(FAKE_APPLY_FAIL=str(code), FAKE_DUMP_FAIL=mark if dump else None):
        res = ask(MIG)[0]
    if dump:
        os.unlink(mark)
    return res, list(ALERTS)


for code, dump, words, alarms in ((3, False, "транзакция откатилась", 0), (2, False, "исход неизвестен", 1),
                                  (3, True, "до повтора проверь", 0), (2, True, "до повтора проверь", 1)):
    res, got = fail(code, dump)
    check(f"psql упал с кодом {code}{', снимка после нет' if dump else ''}: «{words}», тревог {alarms}",
          res.get("state") == "failed" and words in res.get("why", "") and len(got) == alarms
          and all("неизвест" in x or "проверь" in x for x in got), (res, got))


def timed_out(cmd, db, run, rel, hide):
    raise S.Unknown(f"{rel}: psql прерван (TimeoutExpired) — исход неизвестен")


real_write, S._write = S._write, timed_out
ALERTS.clear()
res, _ = ask(MIG)
S._write = real_write
check("таймаут psql: роль видит «неизвестен», дежурный — тревогу", "исход неизвестен" in res.get("why", "")
      and len(ALERTS) == 1, (res, ALERTS))

fresh()
for n, (phase, words, alarms) in enumerate((("check", "подай заново", 0), ("apply", "неизвестно", 1))):
    lost = f"20261227-13000{n}-abcdef"
    ALERTS.clear()
    P.write_json(M.live_file(), {"id": lost, "qdir": q(W), "phase": phase})
    check(f"проход убит (фаза {phase}): тик зовёт проход и без заявок", O.pending_migrate())
    run_pass()
    res = O.load_result(q(W), lost) or {}
    check(f"проход убит (фаза {phase}): итог без повтора, тревог {alarms}", res.get("state") == "failed"
          and words in res.get("why", "") and "прерван" in res["why"] and len(ALERTS) == alarms and read(LOG) == ""
          and not os.path.lexists(M.live_file()), (res, ALERTS))
done = "20261227-130005-abcdef"
O.save_result(q(W), done, {"kind": M.KIND, "state": "done", "code": 0})
ALERTS.clear()
P.write_json(M.live_file(), {"id": done, "qdir": q(W), "phase": "apply"})
run_pass()
check("убит после итога — готовый итог цел, тревоги нет", (O.load_result(q(W), done) or {}).get("state") == "done" and not ALERTS)
with open(M.live_file(), "w") as fh:
    fh.write("{битый")
run_pass()
check("битый файл живой заявки снят — проход не зовётся каждый тик", not O.pending_migrate())

# проход убит между снятием заявки и phase("check"): заявки нет, migrate-live.json нет, итог — вечный queued (metis-1596)
def orphan(age):
    """Заявка окна, снятая проходом, который тут же убит; её итогу age секунд → ID."""
    rid = O.ID_RE.search(cli(A, "migrate", MIG)[1]).group()
    taken = O.requests((M.KIND,), limit=1)
    assert [x[4] for x in taken] == [rid], taken
    t = P.now() - age
    os.utime(os.path.join(q(W), rid + ".result.json"), (t, t))
    return rid


def drop(rid):
    os.unlink(os.path.join(q(W), rid + ".result.json"))


fresh()
rid = orphan(0)
idle = not O.pending_migrate()
run_pass()
check("снятая только что заявка потерянной не считается: её проход ещё может идти", idle
      and O.load_result(q(W), rid)["state"] == "queued", O.load_result(q(W), rid))
drop(rid)
rid = orphan(O.LOST_AFTER + 60)
wake = O.pending_migrate()
ALERTS.clear()
run_pass()
res = O.load_result(q(W), rid) or {}
check("потерянная заявка: тик зовёт проход, итог failed «подай заново», базу не звали, тревоги нет, второй раз не зовёт",
      wake and res.get("state") == "failed" and "заявка потеряна" in res.get("why", "") and "подай заново" in res["why"]
      and read(LOG) == "" and not ALERTS and not O.pending_migrate()
      and events(rid, M.KIND)[-1]["event"] == "recovered", (wake, res, ALERTS))


# `outside stop` (metis-1596): заявка в очереди снимается, взятую проходом миграцию стоп не прерывает
def stop(rid, window=W):
    out, er = io.StringIO(), io.StringIO()
    with env(PANTHEON_WINDOW=window, PANTHEON_TMP=os.path.join(CACHE, window, "tmp") if window else None), \
            contextlib.redirect_stdout(out), contextlib.redirect_stderr(er):
        rc = O.main(["stop", rid, "--wait", "0"])
    return rc, out.getvalue(), er.getvalue()


def lies(rid, ext):
    return any(os.path.lexists(os.path.join(d, rid + ext)) for d, _ in O.queue_dirs())


for window, who in ((W, "окно"), (None, "терминал владельца")):
    fresh()
    rid = O.ID_RE.search(cli(A, "migrate", MIG)[1]).group()
    rc, out, er = stop(rid, window)
    run_pass()
    check(f"stop миграции в очереди ({who}): снята, итог stopped, проход базу не звал", rc == 0 and "в очереди, снято" in out
          and (O.load_result(q(W), rid) or {}).get("state") == "stopped" and not lies(rid, ".stop") and read(LOG) == "",
          (rc, out, er, O.load_result(q(W), rid)))
rid = O.ID_RE.search(cli(A, "migrate", MIG)[1]).group()
rc, out, er = stop(rid, ALIEN)
check("stop чужого окна — код 1, заявка цела", rc == 1 and lies(rid, ".req.json"), (rc, out, er))
stop(rid)
rid = put(W, kind="test")
got = M.stop(O.root("queue"), rid, None, True)
check("stop владельца по пути миграции не снимает тест из папки окна — его гасит метка «стоп»", got is False
      and lies(rid, ".req.json"), got)
os.unlink(os.path.join(q(W), rid + ".req.json"))
rid = orphan(0)
for state in ("queued", "running"):
    if state == "running":
        O.save_result(q(W), rid, {"kind": M.KIND, "state": state})
    rc, out, er = stop(rid)
    check(f"stop миграции, уже взятой проходом ({state}): код 1 и причина, метки «стоп» нет", rc == 1
          and "проход уже взял миграцию" in er and not lies(rid, ".stop"), (rc, out, er))
O.save_result(q(W), rid, {"kind": M.KIND, "state": "done", "code": 0})
rc, out, er = stop(rid)
check("stop готовой миграции — «уже done», код 0", rc == 0 and "уже done" in out, (rc, out, er))

# --- 7: кто что может запустить ----------------------------------------------------------------------------------------
rid = put(W)
for var in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT"):
    with env(**{var: "1"}):
        check(f"проход из Claude Code ({var}) — код 2, заявка цела", run_pass() == 2
              and os.path.isfile(os.path.join(q(W), rid + ".req.json")) and read(LOG) == "")
        rc, out, er = cli(A, "migrate", MIG, window=None)
        check(f"migrate из Claude Code без окна ({var}) — код 1, базу не звали", rc == 1 and "только окно роли" in er
              and read(LOG) == "", (rc, er))
os.unlink(os.path.join(q(W), rid + ".req.json"))
DIRECT, real_main = [], S.main
S.main = lambda argv, state: DIRECT.append((argv, state)) or 0
rc = cli(A, "migrate", MIG, window=None)[0]
rc2 = cli(A, "migrate", MIG)[0]
S.main = real_main
check("терминал владельца — прямой путь, окно — только заявка", (rc, rc2) == (0, 75)
      and DIRECT == [(["migrate", MIG], P.STATE)], (rc, rc2, DIRECT))
run_pass()
put(W)
put(W)
ROUNDS, M.ROUNDS = M.ROUNDS, 1
run_pass()
left = O.pending_migrate()
M.ROUNDS = ROUNDS
run_pass()
check("заявок за заход — не больше ROUNDS, остальные — следующим", left and not O.pending_migrate())

# --- 8: мутанты — защита снята, опасная заявка проходит ----------------------------------------------------------------
SRC = read(os.path.join(LIBDIR, "outside_migrate.py"))


def mutant(old, new):
    """Модуль с заменённой строкой: проход зовёт уже его."""
    if SRC.count(old) != 1:
        return None
    mod = type(sys)("outside_migrate_mutant")
    exec(compile(SRC.replace(old, new), "outside_migrate_mutant", "exec"), mod.__dict__)
    mod.set_core(P, O)
    return mod


def under(mod, fn):
    """fn() с модулем mod на месте outside_migrate → итог; None — мутант не построен."""
    if mod is None:
        return None
    O._SUBS["migrate"] = mod
    try:
        return fn()
    finally:
        O._SUBS["migrate"] = M


fresh()
other = hashlib.sha256(b"x").hexdigest()
res = under(mutant('.hexdigest() != req["sha256"]:', '.hexdigest() == "":'), lambda: forged(sha256=other))
check("мутант без сверки sha256 применил бы чужой текст — случай «отличается» его ловит", res and res["state"] == "done", res)
res = under(mutant("    sm.own_repo(P.STATE, req[\"dir\"], window)\n", ""), lambda: forged(dir=B))
check("мутант без own_repo пустил бы репозиторий соседа — случай «чужого направления» его ловит",
      res and res["state"] == "done", res)
with env(FAKE_APPLY_FAIL="3"):
    # без маски в журнале: пароль лежит в psql.log
    res = under(mutant("lambda t: O.redact(t, keys)", "str"), lambda: forged(path=MIG2, sha256=hashlib.sha256(
        b"create table t2 (id int);\n").hexdigest()))
check("мутант без маски журнала оставил бы пароль — случай «psql упал» его ловит", res and leaked(PW) != [], res)


def alerts_of(code):
    return len(fail(code)[1])


check("мутант без тревоги на неизвестный исход — случай «код 2» его ловит", under(mutant(
    "isinstance(e, S().Unknown)", "False"), lambda: alerts_of(2)) == 0)
check("мутант с тревогой на любой отказ — случай «код 3» его ловит", under(mutant(
    "isinstance(e, S().Unknown)", "True"), lambda: alerts_of(3)) == 1)


def crashed():
    S.run_sql = broken("apply")
    ALERTS.clear()
    try:
        ask(MIG)
    finally:
        S.run_sql = real_run
    return len(ALERTS)


check("мутант без тревоги на сбой после начала записи — случай «фаза apply» его ловит", under(mutant(
    '        unknown = live["phase"] == "apply"\n', ""), crashed) == 0)


def orphan_state(age):
    rid = orphan(age)
    run_pass()
    state = O.load_result(q(W), rid)["state"]
    drop(rid)
    return state


check("мутант без recover_lost оставил бы вечный queued — случай «потерянная заявка» его ловит", under(mutant(
    "        recover_lost()\n", ""), lambda: orphan_state(O.LOST_AFTER + 60)) == "queued")
check("мутант без срока счёл бы потерянной свежую заявку — случай «снятая только что» его ловит", under(mutant(
    "st_mtime > O.LOST_AFTER", "st_mtime > -10**9"), lambda: orphan_state(0)) == "failed")


def stop_queued():
    rid = O.ID_RE.search(cli(A, "migrate", MIG)[1]).group()
    out = stop(rid)
    state = (O.load_result(q(W), rid) or {}).get("state")
    run_pass()
    return out[0], state


check("мутант без снятия миграции из очереди — случай «stop в очереди» его ловит", under(mutant(
    "O._cancel_queued_test(d, rid, (KIND,))", "False"), stop_queued) == (1, "queued"))

print(f"{TOTAL[0] - len(FAILS)}/{TOTAL[0]} прошли")
sys.exit(1 if FAILS else 0)
