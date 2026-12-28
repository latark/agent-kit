#!/usr/bin/env python3
"""Перекладка живых векторов qmd перед уборкой (metis-1675): lib/qmd_rebuild.mjs и её вызов из `pantheon qmd embed`.

Запуск: python3 -I plugins/pantheon/tests/test_qmd_rebuild.py  (код выхода 0 — все прошли)
Пакет qmd — поддельный, во временной папке: его better-sqlite3 — обёртка, которая умеет обрывать процесс на заданном
запросе. Под ней node:sqlite с заменой vec0 на обычную таблицу, а где стоит настоящий qmd — ещё раз его
better-sqlite3 и vec0. Настоящий индекс (~/.cache/qmd) тест не открывает.
"""
import atexit
import contextlib
import glob
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import types
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _py311 import PY311

_ROOT = os.path.realpath(tempfile.mkdtemp(prefix="qmd-rebuild-"))
tempfile.tempdir = _ROOT
os.environ["TMPDIR"] = _ROOT
atexit.register(shutil.rmtree, _ROOT, True)

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(HERE, "lib", "qmd_rebuild.mjs")
RUN_PY = os.path.join(HERE, "lib", "run.py")
T0 = 1_792_000_000
OK, FAIL = [], []

# Как в store.js qmd 2.8.3, с его переносами: по этому тексту скрипт узнаёт знакомую уборку.
STORE_JS = """
const ORPHANED_VECTOR_COUNT_SQL = `
  SELECT COUNT(*) as c FROM content_vectors cv
  WHERE NOT EXISTS (
    SELECT 1 FROM documents d WHERE d.hash = cv.hash AND d.active = 1
  )
`;
db.exec(`
        DELETE FROM vectors_vec WHERE hash_seq IN (
          SELECT cv.hash || '_' || cv.seq FROM content_vectors cv
          WHERE NOT EXISTS (
            SELECT 1 FROM documents d WHERE d.hash = cv.hash AND d.active = 1
          )
        )
      `);
db.exec(`
        DELETE FROM content_vectors WHERE hash NOT IN (
          SELECT hash FROM documents WHERE active = 1
        )
      `);
db.exec(`CREATE VIRTUAL TABLE vectors_vec USING vec0(hash_seq TEXT PRIMARY KEY, embedding float[${dimensions}] distance_metric=cosine)`);
"""

# Поддельный better-sqlite3. FAKE_AT=<регулярка>#<номер> — после этого по счёту запроса процесс убит (FAKE_DO=throw —
# запрос вместо этого падает). FAKE_REAL — папка настоящего пакета qmd: тогда под обёрткой его модули.
FAKE_SQLITE = r"""
const { existsSync } = require("node:fs");
const { createRequire } = require("node:module");
const real = process.env.FAKE_REAL ? createRequire(process.env.FAKE_REAL + "/package.json") : null;
const Base = real ? real("better-sqlite3") : require("node:sqlite").DatabaseSync;
const [at, nth] = (process.env.FAKE_AT || "").split("#");
let seen = 0;
function hit(sql) {
  if (!at || !new RegExp(at).test(sql) || ++seen !== Number(nth)) return;
  if (process.env.FAKE_DO === "throw") throw new Error("сбой по заказу");
  process.kill(process.pid, "SIGKILL");
}
const plain = (sql) => `CREATE TABLE vectors_vec (hash_seq TEXT PRIMARY KEY, embedding BLOB /*${sql}*/);
  CREATE VIEW vectors_vec_rowids AS SELECT rowid AS rowid, hash_seq AS id, rowid / 4 AS chunk_id FROM vectors_vec;
  CREATE VIEW vectors_vec_chunks AS SELECT DISTINCT rowid / 4 AS chunk_id FROM vectors_vec;`;
module.exports = class {
  constructor(path, opts = {}) {
    if (opts.fileMustExist && !existsSync(path)) throw new Error("unable to open database file");
    this.db = new Base(path);
    this.inTransaction = false;
  }
  loadExtension(p) { this.db.loadExtension(p); }
  exec(sql) {
    if (/^COMMIT/.test(sql)) hit("до COMMIT");
    if (real) this.db.exec(sql);
    else if (/USING vec0/.test(sql)) this.db.exec(plain(sql));
    else if (/^DROP TABLE vectors_vec/.test(sql))
      this.db.exec("DROP VIEW vectors_vec_rowids; DROP VIEW vectors_vec_chunks; DROP TABLE vectors_vec");
    else this.db.exec(sql);
    if (/^BEGIN/.test(sql)) this.inTransaction = true;
    if (/^(COMMIT|ROLLBACK)/.test(sql)) this.inTransaction = false;
    hit(sql);
  }
  prepare(sql) {
    const st = this.db.prepare(sql);
    const clean = (row) => {
      if (!real && row && typeof row.sql === "string") row.sql = row.sql.replace(/^[^]*\/\*([^]*)\*\/\)$/, "$1");
      return row;
    };
    return {
      get: (...a) => clean(st.get(...a)),
      all: (...a) => st.all(...a).map(clean),
      run: (...a) => { const r = st.run(...a); hit(sql); return r; },
    };
  }
  close() { this.db.close(); }
};
"""

FAKE_VEC = """
const { createRequire } = require("node:module");
exports.load = (db) => {
  if (process.env.FAKE_REAL) createRequire(process.env.FAKE_REAL + "/package.json")("sqlite-vec").load(db);
};
"""

# seed: живые — l0…, у каждого активный документ; старые — o0…: у нечётных есть неактивный документ, у чётных — никакого.
# Документ l0 ещё и неактивен под другим путём: кусок всё равно живой. У каждого hash два куска.
# held: одно соединение открыто всё время (как у службы qmd), перекладка идёт в другом процессе.
TOOL = r"""
import { createRequire } from "node:module";
import { spawnSync } from "node:child_process";
const [pkg, path, what, a, b] = process.argv.slice(2);
const require = createRequire(pkg + "/package.json");
const db = new (require("better-sqlite3"))(path);
require("sqlite-vec").load(db);
const hex = (v) => Buffer.from(v).toString("hex");
if (what === "seed") {
  db.exec("PRAGMA journal_mode = WAL");
  db.exec("CREATE TABLE documents (path TEXT, hash TEXT NOT NULL, active INTEGER NOT NULL)");
  db.exec("CREATE TABLE content_vectors (hash TEXT NOT NULL, seq INTEGER NOT NULL, model TEXT, PRIMARY KEY (hash, seq))");
  db.exec("CREATE VIRTUAL TABLE vectors_vec USING vec0(hash_seq TEXT PRIMARY KEY, embedding float[8] distance_metric=cosine)");
  const doc = db.prepare("INSERT INTO documents VALUES (?, ?, ?)");
  const cv = db.prepare("INSERT INTO content_vectors VALUES (?, ?, 'm')");
  const vec = db.prepare("INSERT INTO vectors_vec (hash_seq, embedding) VALUES (?, ?)");
  let n = 0;
  const add = (hash) => {
    for (const seq of [0, 1]) {
      cv.run(hash, seq);
      vec.run(`${hash}_${seq}`, Buffer.from(new Float32Array([++n, 1, 2, 3, 4, 5, 6, 7]).buffer));
    }
  };
  db.exec("BEGIN");
  for (let i = 0; i < Math.max(a, b); i++) {
    if (i < b) { add("o" + i); if (i % 2) doc.run("o" + i, "o" + i, 0); }
    if (i < a) { add("l" + i); doc.run("l" + i, "l" + i, 1); }
  }
  doc.run("copy", "l0", 0);
  db.exec("COMMIT");
} else if (what === "exec") {
  db.exec(a);
} else if (what === "dump") {
  const row = db.prepare("SELECT sql FROM sqlite_master WHERE name = 'vectors_vec'").get();
  console.log(JSON.stringify({
    sql: row?.sql,
    cv: db.prepare("SELECT hash FROM content_vectors ORDER BY hash").all().map((r) => r.hash),
    vec: row ? Object.fromEntries(db.prepare("SELECT hash_seq, embedding FROM vectors_vec").all()
      .map((r) => [r.hash_seq, hex(r.embedding)])) : null,
  }));
} else if (what === "held") {
  const cached = db.prepare("SELECT embedding FROM vectors_vec WHERE hash_seq = ?");
  const knn = process.env.FAKE_REAL
    ? db.prepare("SELECT hash_seq FROM vectors_vec WHERE embedding MATCH ? AND k = 3 ORDER BY distance")
    : { all: () => db.prepare("SELECT hash_seq FROM vectors_vec WHERE hash_seq LIKE 'l%' LIMIT 3").all() };
  const look = () => [hex(cached.get("l1_0").embedding), cached.get("o1_0") !== undefined,
    knn.all(cached.get("l1_0").embedding).length];
  const before = look();
  const r = spawnSync(process.execPath, [a, pkg, path], { encoding: "utf8" });
  const after = look();
  db.prepare("INSERT INTO vectors_vec (hash_seq, embedding) VALUES ('new_0', ?)").run(cached.get("l1_0").embedding);
  console.log(JSON.stringify({ code: r.status, before, after, wrote: cached.get("new_0") !== undefined }));
}
db.close();
"""


def check(name, cond, detail=""):
    (OK if cond else FAIL).append(name)
    if not cond:
        print(f"НЕ ПРОШЁЛ: {name} {detail}")


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)
    return path


def load_qmd():
    spec = importlib.util.spec_from_file_location("qmd_under_test", os.path.join(HERE, "lib", "qmd.py"))
    qmd = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(qmd)
    return qmd


def real_package():
    """Папка настоящего пакета qmd и node его установки; нет qmd — None."""
    qmd = shutil.which("qmd")
    pkg = os.path.dirname(os.path.dirname(os.path.realpath(qmd))) if qmd else ""
    if not os.path.isdir(os.path.join(pkg, "node_modules", "better-sqlite3")):
        return None
    node = os.path.join(os.path.dirname(qmd), "node")
    return pkg, node if os.path.exists(node) else shutil.which("node")


def node_with_sqlite():
    """node со встроенным node:sqlite (22.13+): из PATH или из набора раннера GitHub."""
    found = [shutil.which("node")] + sorted(glob.glob("/opt/hostedtoolcache/node/*/*/bin/node")
                                            + glob.glob("/Users/runner/hostedtoolcache/node/*/*/bin/node"), reverse=True)
    for node in filter(None, found):
        if subprocess.run([node, "-e", "require('node:sqlite')"], capture_output=True, timeout=60).returncode == 0:
            return node
    return None


class Bench:
    """Поддельный пакет и своя база; real — под обёрткой настоящие better-sqlite3 и vec0."""

    def __init__(self, node, real=None):
        self.dir = tempfile.mkdtemp()
        self.node, self.n = node, 0
        self.env = {"PATH": os.environ["PATH"], "HOME": self.dir, "NODE_NO_WARNINGS": "1", "FAKE_REAL": real or ""}
        self.pkg = os.path.join(self.dir, "pkg")
        self.store = write(os.path.join(self.pkg, "dist", "store.js"), STORE_JS)
        write(os.path.join(self.pkg, "package.json"), "{}")
        for name, text in (("better-sqlite3", FAKE_SQLITE), ("sqlite-vec", FAKE_VEC)):
            write(os.path.join(self.pkg, "node_modules", name, "index.js"), text)
        self.tool_js = write(os.path.join(self.dir, "tool.mjs"), TOOL)

    def tool(self, db, *args):
        r = subprocess.run([self.node, self.tool_js, self.pkg, db, *map(str, args)], env=self.env, capture_output=True,
                           text=True, timeout=60)
        if r.returncode:
            raise RuntimeError(r.stderr)
        return json.loads(r.stdout) if r.stdout.strip() else None

    def seed(self, live, old, db=None):
        self.n += 1
        db = db or os.path.join(self.dir, f"{self.n}.sqlite")
        self.tool(db, "seed", live, old)
        return db

    def dump(self, db):
        return self.tool(db, "dump")

    def rebuild(self, db, script=SCRIPT, **env):
        return subprocess.run([self.node, script, self.pkg, db], env={**self.env, **env}, capture_output=True, text=True,
                              timeout=60)


def test_move(b, tag):
    db = b.seed(4, 20)
    b.tool(db, "exec", "INSERT INTO content_vectors VALUES ('l0', 2, 'm')")  # запись есть, вектора нет
    was = b.dump(db)
    r = b.rebuild(db)
    now = b.dump(db)
    check(f"{tag}: код 0 и числа в журнале", r.returncode == 0 and "переложено живых 8, убрано старых 40" in r.stdout
          and "записей без вектора 1" in r.stdout, f"{r.returncode} {r.stdout} {r.stderr}")
    check(f"{tag}: остались ровно живые векторы, байт в байт",
          now["vec"] == {k: v for k, v in was["vec"].items() if k.startswith("l")} and len(now["vec"]) == 8, str(now))
    check(f"{tag}: записи content_vectors — только живые", now["cv"] == [h for h in was["cv"] if h.startswith("l")]
          and len(now["cv"]) == 9, str(now["cv"]))
    check(f"{tag}: схема vectors_vec прежняя", now["sql"] == was["sql"] and "vec0(" in now["sql"], str(now["sql"]))


def test_not_needed(b, tag):
    for live, old in ((5, 5), (5, 2)):
        db = b.seed(live, old)
        was = b.dump(db)
        r = b.rebuild(db)
        check(f"{tag}: живых {live}, старых {old} — база прежняя", r.returncode == 0 and "не нужна" in r.stdout
              and b.dump(db) == was, f"{r.returncode} {r.stdout} {r.stderr}")
    r = b.rebuild(b.seed(5, 6))
    check(f"{tag}: старых на документ больше — перекладка идёт", "переложено живых 10" in r.stdout, r.stdout + r.stderr)


BREAKS = ("INSERT INTO live_vectors#3", "DROP TABLE vectors_vec#1", "CREATE VIRTUAL TABLE vectors_vec#1",
          "INSERT INTO vectors_vec#3", "DELETE FROM content_vectors#1", "до COMMIT#1")


def test_break(b, tag):
    """Обрыв в любой точке: прежние векторы и записи на месте."""
    db = b.seed(4, 20)
    was = b.dump(db)
    for at in BREAKS:
        r = b.rebuild(db, FAKE_AT=at)
        check(f"{tag}: SIGKILL после «{at}» — индекс прежний", r.returncode == -9 and b.dump(db) == was,
              f"{r.returncode} {r.stdout} {r.stderr}")
    r = b.rebuild(db, FAKE_AT="INSERT INTO vectors_vec#3", FAKE_DO="throw")
    check(f"{tag}: сбой запроса — код 1, причина в stderr, индекс прежний", r.returncode == 1
          and "индекс прежний: сбой по заказу" in r.stderr and b.dump(db) == was, f"{r.returncode} {r.stderr}")
    r = b.rebuild(db)
    check(f"{tag}: после обрывов перекладка проходит", r.returncode == 0 and len(b.dump(db)["vec"]) == 8, r.stderr)
    # мутант: без общей транзакции тот же обрыв теряет живые векторы — проверка выше это видит
    begin = 'db.exec("BEGIN IMMEDIATE");'
    with open(SCRIPT, encoding="utf-8") as fh:
        src = fh.read()
    mutant = write(os.path.join(b.dir, "mutant.mjs"), src.replace(begin, ""))
    db = b.seed(4, 20)
    b.rebuild(db, script=mutant, FAKE_AT="CREATE VIRTUAL TABLE vectors_vec#1")
    check(f"{tag}: мутант без транзакции ловится", begin in src and b.dump(db)["vec"] == {}, "обрыв ничего не потерял")


def test_unfamiliar(b, tag):
    def same(name, db, why):
        was = b.dump(db)
        r = b.rebuild(db)
        check(f"{tag}: {name} — код 20, строка в журнале, база прежняя", r.returncode == 20
              and "перекладка пропущена" in r.stdout and why in r.stdout and b.dump(db) == was,
              f"{r.returncode} {r.stdout} {r.stderr}")

    db = b.seed(2, 9)
    for part, other in (("AND d.active = 1", "AND d.active > 0"), ("cv.hash || '_' || cv.seq", "cv.id"),
                        ("hash NOT IN", "hash IN"), ("distance_metric=cosine", "distance_metric=l2")):
        write(b.store, STORE_JS.replace(part, other))
        same(f"другой store.js ({other})", db, "устроена иначе")
    write(b.store, STORE_JS)
    db = b.seed(2, 9)
    b.tool(db, "exec", "ALTER TABLE content_vectors RENAME COLUMN seq TO part")
    same("в content_vectors нет seq", db, "seq")
    db = b.seed(2, 9)
    b.tool(db, "exec", "DROP TABLE vectors_vec")
    same("vectors_vec нет", db, "другого вида")
    b.tool(db, "exec", "CREATE TABLE vectors_vec (hash_seq TEXT, embedding BLOB)")
    same("vectors_vec — другая таблица", db, "другого вида")
    gone = os.path.join(b.dir, "нет.sqlite")
    r = b.rebuild(gone)
    check(f"{tag}: базы нет — код 20, файл не создан", r.returncode == 20 and not os.path.exists(gone), r.stdout)


def test_held(b, tag):
    """Служба qmd держит базу открытой: её соединение и готовые запросы работают и после пересоздания таблицы."""
    r = b.tool(b.seed(4, 20), "held", SCRIPT)
    check(f"{tag}: открытое соединение видит новую таблицу", r["code"] == 0 and r["before"][1] and not r["after"][1]
          and r["before"][0] == r["after"][0] and r["after"][2] == 3 and r["wrote"], str(r))


def test_embed_whole(b):
    """`pantheon qmd embed` целиком: embed, перекладка, cleanup; число блоков до и после."""
    home, pan, state = (os.path.join(b.dir, x) for x in ("home", "pantheon", "state"))
    os.makedirs(state)
    write(os.path.join(pan, "schedule.toml"), "")
    write(os.path.join(pan, "qmd.toml"), "port = 8181\n")
    log = os.path.join(b.dir, "calls.log")
    binary = write(os.path.join(b.pkg, "bin", "qmd"), f'#!/bin/sh\necho "$3" >> "{log}"\n')
    os.chmod(binary, 0o755)
    os.symlink(b.node, os.path.join(b.pkg, "bin", "node"))
    db = os.path.join(home, ".cache", "qmd", "index.sqlite")
    os.makedirs(os.path.dirname(db))
    b.seed(2, 20, db)
    env = {**b.env, "HOME": home, "PANTHEON_HOME": pan, "PANTHEON_STATE": state, "PANTHEON_NOW": str(T0),
           "PANTHEON_QMD_BIN": binary, "PANTHEON_NO_NOTIFY": "1"}
    r = subprocess.run([PY311, "-I", RUN_PY, "qmd", "embed"], env=env, capture_output=True, text=True, timeout=60)
    with open(log, encoding="utf-8") as fh:
        calls = fh.read().split()
    check("embed: перекладка перед cleanup", r.returncode == 0 and calls == ["embed", "cleanup"]
          and "переложено живых 4, убрано старых 40" in r.stdout, f"{r.returncode} {calls} {r.stdout} {r.stderr}")
    check("embed: блоков стало меньше — строка в журнале", "блоков векторов до уборки: 12, после: 2" in r.stdout, r.stdout)


def test_embed_codes():
    """Код перекладки решает, идёт ли cleanup; срок у них общий; таймаут — код 1 и причина."""
    qmd, clock, calls = load_qmd(), [0.0], []
    with tempfile.TemporaryDirectory() as tmp:
        qmd.set_core(types.SimpleNamespace(STATE=tmp, HOME=tmp, now=lambda: T0, write_atomic=lambda p, text: None))
        qmd.time = types.SimpleNamespace(monotonic=lambda: clock[0])
        qmd.run = lambda args, timeout=None: calls.append((args[0], timeout)) or 0

        def embed(result, cleanup=0):
            def step(args, timeout=None):
                calls.append((args[0], timeout))
                if args[0] == "cleanup" and isinstance(cleanup, BaseException):
                    raise cleanup
                return 0

            def rebuild(timeout):
                calls.append(("rebuild", timeout))
                clock[0] += 40
                if isinstance(result, BaseException):
                    raise result
                return result
            clock[0], calls[:], qmd.rebuild_vectors, qmd.run = 0.0, [], rebuild, step
            with contextlib.redirect_stderr(io.StringIO()) as err, contextlib.redirect_stdout(io.StringIO()):
                code = qmd.embed()
            return code, [c[0] for c in calls], (err.getvalue().strip().splitlines() or [""])[-1]

        limit = qmd.EMBED_LIMIT
        for ok in (0, 20):
            code, names, _ = embed(ok)
            check(f"код перекладки {ok} — дальше cleanup в остаток срока", code == 0 and names == ["embed", "rebuild", "cleanup"]
                  and [c[1] for c in calls] == [limit, limit, limit - 40], f"{code} {calls}")
        code, names, last = embed(1)
        check("перекладка не прошла — cleanup нет, код и причина последней строкой", code == 1
              and names == ["embed", "rebuild"] and "перекладка векторов qmd: код 1" in last, f"{code} {names} {last}")
        code, names, last = embed(subprocess.TimeoutExpired("node", 1))
        check("перекладка не уложилась — код 1 и причина", code == 1 and names == ["embed", "rebuild"]
              and f"перекладка векторов qmd) не уложилась в {limit} с" in last, f"{code} {names} {last}")
        code, names, last = embed(0, subprocess.TimeoutExpired("qmd", 1))
        check("cleanup не уложился — назван его срок, а не срок обоих шагов", code == 1
              and f"(qmd cleanup) не уложилась в {limit - 40} с" in last, f"{code} {names} {last}")


def test_rebuild_call():
    """node не найден — прежний путь, а не падение; есть — срок уходит в run_group, гасящий всю группу."""
    qmd = load_qmd()
    with tempfile.TemporaryDirectory() as tmp:
        binary = write(os.path.join(tmp, "pkg", "bin", "qmd"), "")
        qmd.set_core(types.SimpleNamespace(HOME=tmp, path=lambda *a: os.path.join(tmp, *a), run_env=lambda: {"PATH": tmp}))
        qmd.qmd_bin = lambda: binary
        got = []
        qmd.run_group = lambda argv, env, cwd, timeout: got.append((argv, timeout)) or 0
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = qmd.rebuild_vectors(7)
        check("node не найден — код 20 и строка", code == 20 and "node не найден" in out.getvalue() and not got, str(got))
        node = write(os.path.join(tmp, "node"), "#!/bin/sh\n")
        os.chmod(node, 0o755)
        code = qmd.rebuild_vectors(7)
        check("перекладка идёт через run_group со сроком", code == 0 and got == [
            ([node, SCRIPT, os.path.realpath(os.path.join(tmp, "pkg")),
              os.path.join(tmp, ".cache", "qmd", "index.sqlite")], 7)], str(got))


if __name__ == "__main__":
    test_embed_codes()
    test_rebuild_call()
    benches = []
    fake_node = node_with_sqlite()
    if fake_node:
        benches.append((Bench(fake_node), "замена vec0"))
    elif os.environ.get("GITHUB_ACTIONS"):
        check("в CI есть node с node:sqlite", False, "нужен node 22.13+")
    else:
        print("пропущено: нужен node 22.13+ (node:sqlite)")
    real = real_package()
    if real:
        bench = Bench(real[1], real[0])
        shutil.copy(os.path.join(real[0], "dist", "store.js"), bench.store)
        test_move(bench, "store.js установленного qmd")
        write(bench.store, STORE_JS)
        benches.append((bench, "настоящий vec0"))
    else:
        print("пропущено: qmd не установлен, настоящий vec0 не проверен")
    for bench, name in benches:
        for test in (test_move, test_not_needed, test_break, test_unfamiliar, test_held):
            test(bench, name)
    if fake_node:
        test_embed_whole(Bench(fake_node))
    print(f"{len(OK)} из {len(OK) + len(FAIL)} прошли")
    sys.exit(1 if FAIL else 0)
