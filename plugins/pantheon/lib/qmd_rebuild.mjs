// Перекладка векторов qmd: живые — в новую таблицу, старые уходят вместе с прежней (metis-1675).
//
// Запуск: node qmd_rebuild.mjs <папка пакета @tobilu/qmd> <index.sqlite> — зовёт lib/qmd.py перед `qmd cleanup`.
// `qmd cleanup` удаляет векторы старых версий из vec0 по одному, в одной транзакции: миллион не укладывается в час,
// обрыв откатывает всё. Когда старых больше, чем живых, дешевле скопировать живые, сбросить таблицу целиком и вернуть
// их. Всё — одна транзакция: обрыв в любой точке оставляет прежний индекс.
//
// Пакет qmd не меняем: берём его better-sqlite3 и sqlite-vec. «Старый» — точно как в его cleanupOrphanedVectors:
// у hash куска нет активного документа. Условие сверяем с текстом его store.js, схему — с базой.
// Коды: 0 — переложено или незачем; 20 — версия или схема незнакомы, ничего не менялось, работает прежний путь
// (`qmd cleanup`; он же сам добавит столбцы старой content_vectors); 1 — сбой, прежний индекс цел.
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { join } from "node:path";

const UNFAMILIAR = 20;
const LIVE = "EXISTS (SELECT 1 FROM documents d WHERE d.hash = cv.hash AND d.active = 1)";
// Что должно быть в store.js установленного qmd (пробелы сжаты): условие «старый», ключ вектора, схема таблицы.
const CONTRACT = [
  "FROM content_vectors cv WHERE NOT EXISTS ( SELECT 1 FROM documents d WHERE d.hash = cv.hash AND d.active = 1 )",
  "DELETE FROM vectors_vec WHERE hash_seq IN ( SELECT cv.hash || '_' || cv.seq FROM content_vectors cv",
  "DELETE FROM content_vectors WHERE hash NOT IN ( SELECT hash FROM documents WHERE active = 1 )",
  "CREATE VIRTUAL TABLE vectors_vec USING vec0(hash_seq TEXT PRIMARY KEY, embedding float[${dimensions}] distance_metric=cosine)",
];
const TABLE_SQL =
  /^CREATE VIRTUAL TABLE vectors_vec USING vec0\(hash_seq TEXT PRIMARY KEY, embedding float\[\d+\] distance_metric=cosine\)$/;

class Unfamiliar extends Error {}

function openIndex(pkg, path) {
  const store = readFileSync(join(pkg, "dist", "store.js"), "utf8").replace(/\s+/g, " ");
  if (!CONTRACT.every((part) => store.includes(part))) throw new Unfamiliar("уборка в этой версии qmd устроена иначе");
  const require = createRequire(join(pkg, "package.json"));
  const db = new (require("better-sqlite3"))(path, { fileMustExist: true });
  db.exec("PRAGMA busy_timeout = 120000"); // как у qmd: соседняя запись — ждать, а не падать
  require("sqlite-vec").load(db);
  return db;
}

function tableSql(db) {
  const row = db.prepare("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'vectors_vec'").get();
  if (!row || !TABLE_SQL.test(row.sql)) throw new Unfamiliar("таблица vectors_vec другого вида или её нет");
  return row.sql;
}

function counts(db) {
  // seq и vectors_vec_rowids названы явно: нет столбца или таблицы — ошибка здесь, до любых изменений
  db.prepare("SELECT hash, seq FROM content_vectors LIMIT 1").get();
  db.prepare("SELECT id, chunk_id FROM vectors_vec_rowids LIMIT 1").get();
  const all = db.prepare("SELECT count(*) AS n FROM content_vectors").get().n;
  const live = db.prepare(`SELECT count(*) AS n FROM content_vectors cv WHERE ${LIVE}`).get().n;
  return { live, old: all - live };
}

function moveLive(db, sql) {
  db.exec("CREATE TEMP TABLE live_vectors (hash_seq TEXT PRIMARY KEY, embedding BLOB NOT NULL)");
  // Порядок блоков vec0: вразнобой каждый вектор заново читал бы свой блок в несколько мегабайт.
  const keys = db.prepare(`
    SELECT r.id AS k FROM content_vectors cv JOIN vectors_vec_rowids r ON r.id = cv.hash || '_' || cv.seq
    WHERE ${LIVE} ORDER BY r.chunk_id, r.rowid`).all();
  const read = db.prepare("SELECT embedding FROM vectors_vec WHERE hash_seq = ?");
  const keep = db.prepare("INSERT INTO live_vectors (hash_seq, embedding) VALUES (?, ?)");
  for (const { k } of keys) keep.run(k, read.get(k).embedding);
  db.exec("DROP TABLE vectors_vec");
  db.exec(sql);
  const put = db.prepare("INSERT INTO vectors_vec (hash_seq, embedding) VALUES (?, ?)");
  const saved = db.prepare("SELECT embedding FROM live_vectors WHERE hash_seq = ?");
  for (const { k } of keys) put.run(k, saved.get(k).embedding);
  db.exec("DELETE FROM content_vectors WHERE hash NOT IN (SELECT hash FROM documents WHERE active = 1)");
  const back = db.prepare("SELECT count(*) AS n FROM vectors_vec_rowids").get().n;
  if (back !== keys.length) throw new Error(`вернулось ${back} векторов из ${keys.length}`);
  return back;
}

function rebuild(db) {
  const started = Date.now();
  db.exec("BEGIN IMMEDIATE");
  try {
    let sql, n;
    try {
      sql = tableSql(db);
      n = counts(db);
    } catch (e) {
      throw e instanceof Unfamiliar ? e : new Unfamiliar(e.message);
    }
    if (n.old <= n.live) {
      db.exec("ROLLBACK");
      console.log(`векторы qmd: живых ${n.live}, старых ${n.old} — перекладка не нужна`);
      return;
    }
    const moved = moveLive(db, sql);
    db.exec("COMMIT");
    const lost = n.live > moved ? `, записей без вектора ${n.live - moved}` : "";
    const sec = Math.round((Date.now() - started) / 1000);
    console.log(`векторы qmd: переложено живых ${moved}, убрано старых ${n.old}${lost}, ${sec} с`);
  } catch (e) {
    if (db.inTransaction) db.exec("ROLLBACK");
    throw e;
  }
}

function main([pkg, path]) {
  let db;
  try {
    db = openIndex(pkg, path);
  } catch (e) {
    throw new Unfamiliar(e.message);
  }
  try {
    rebuild(db);
  } finally {
    db.close();
  }
}

try {
  main(process.argv.slice(2));
} catch (e) {
  if (e instanceof Unfamiliar) {
    console.log(`векторы qmd: перекладка пропущена, индекс не тронут, дальше обычная уборка: ${e.message.split("\n")[0]}`);
    process.exitCode = UNFAMILIAR;
  } else {
    console.error(`векторы qmd: перекладка не прошла, индекс прежний: ${e.message}`);
    process.exitCode = 1;
  }
}
