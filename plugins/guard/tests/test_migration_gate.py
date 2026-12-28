#!/usr/bin/env python3
"""Миграция, которая удаляет данные, — вопрос владельцу до слияния (metis-1438, hooks/migration_gate.py).

- признак migration_loss: что удаляет данные, а что нет; комментарии, строки, тела функций; правка и скрытый дифф;
- согласие owner_said_yes: только «да» на вопрос с [id], этим PR, SHA и словом «миграция», свежее и последнее;
- настоящий guard: `gh pr merge` продукта — отказ без «да», с «да» или строкой Touch ID проходит;
- копии в pantheon (review_rules.py, consent.py) дословно те же (AST).

Общее (поддельный HOME, gh, записи журнала) — _merge_gate_common.py.
Запуск: python3 -I plugins/guard/tests/test_migration_gate.py   (код 0 — все прошли)
"""
# ruff: noqa: F403, F405
import ast
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _merge_gate_common import *  # noqa: E402, F403

HOOKS = os.path.dirname(GUARD)
LIB = os.path.join(os.path.dirname(os.path.dirname(HOOKS)), "pantheon", "lib")
sys.path.insert(0, HOOKS)
import migration_gate as M  # noqa: E402

FILE = "supabase/migrations/20261228010101_x.sql"
LOSS = (("drop table public.a;", "DROP TABLE"), ("DROP TABLE IF EXISTS\n  a", "DROP TABLE"),
        ("drop schema old cascade;", "DROP SCHEMA"), ("drop type mood cascade;", "DROP … CASCADE"),
        ('alter table "My T" drop column b;', "DROP COLUMN"), ("alter table a drop b;", "DROP COLUMN"),
        ("alter table a drop constraint c, drop column d;", "DROP COLUMN"), ("truncate table a;", "TRUNCATE"),
        ("truncate a, b;", "TRUNCATE"), ("delete from a where id = 1;", "DELETE"),
        ("with x as (delete from a returning *) insert into b select * from x;", "DELETE"),
        ("update a set b = 1;", "UPDATE без WHERE"), ('update "public"."a" as t set b = 1;', "UPDATE без WHERE"),
        ("update a set b = (select c from d where d.id = 1);", "UPDATE без WHERE"),
        ("with x as (update a set b = 1 returning id) select * from x where id = 2;", "UPDATE без WHERE"),
        ("do $$ begin delete from a; end $$;", "DELETE"),
        ("do $x$ begin execute 'drop table a'; end $x$;", "DROP TABLE"),
        ("select 'it''s'; drop table a;", "DROP TABLE"),
        # вложенный комментарий: апостроф внутри внешнего не открывает строку
        ("/* /* x */ it's */ drop table a;", "DROP TABLE"), ("/* a /* b */ /* c */ it's */ truncate a;", "TRUNCATE"),
        ("do U&'begin !0064elete from a; end' UESCAPE '!';", "DELETE"),
        ("do u&'begin !0064elete from a; end'\n  uescape '!';", "DELETE"),
        ("alter publication p drop table a; drop table b;", "DROP TABLE"),
        ("alter table a drop column publication;", "DROP COLUMN"),
        ("update a set b = 1 where id = 2; update c set d = 1;", "UPDATE без WHERE"),
        ("with x as (update a set b = 1), y as (update c set d = 1 where e = 1) select 1;", "UPDATE без WHERE"),
        ("update a set b = 1 from (select 1 where true) s;", "UPDATE без WHERE"))
KEEP = ("create table a (id int);", "alter table a add column b int;", "drop policy p on a;", "drop function f();",
        "drop trigger t on a;", "drop index i;", "drop view v cascade;", "drop type mood;",
        "alter table a drop constraint c;", "alter table a alter column b drop not null;",
        "alter table a alter column b drop default;", "-- drop table a\nselect 1;", "/* truncate a; */ select 1;",
        "comment on table a is 'drop table b; delete from c';", 'create table "drop table" (id int);',
        "create function f() returns void language plpgsql as $$ begin delete from a; end $$;",
        "grant select, truncate on a to b;", "create trigger t before truncate on a execute function f();",
        "update a set b = 1 where id = 2;", "insert into a values (1) on conflict (id) do update set b = 1;",
        "create table a (b int references c on update set null on delete cascade);",
        "select * from a for update;", "/* /* x */ drop table a; */ select 1;", "/* /* drop table a; */",
        "alter publication p drop table a;", 'alter publication "p q" drop table only public.a, b, table c;',
        "select U&'!0064elete from a' uescape '!';",
        "with x as (update a set b = (select 1) where id = 1) update c set d = 1 where e = 1;")


def _file(sql, status="added", name=FILE, **kw):
    rows = sql.split("\n")
    return {"filename": name, "status": status, "additions": len(rows), "deletions": 0,
            "patch": f"@@ -0,0 +1,{len(rows)} @@\n" + "\n".join("+" + r for r in rows), **kw}


def t_loss(h):
    for sql, label in LOSS:
        got = M.migration_loss([_file(sql)])
        check(f"удаляет: {sql!r}", got == [f"{FILE}: {label}"], got)
    for sql in KEEP:
        check(f"не удаляет: {sql!r}", M.migration_loss([_file(sql)]) == [], M.migration_loss([_file(sql)]))
    drop = "drop table a;"
    for name, f, want in (
            ("не папка миграций", _file(drop, name="docs/x.sql"), False),
            ("не .sql", _file(drop, name="supabase/migrations/README.md"), False),
            ("пакет монорепозитория", _file(drop, name="apps/web/supabase/migrations/1_x.sql"), True),
            ("другой регистр", _file(drop, name="Supabase/Migrations/1_x.SQL"), True),
            ("удалённый файл", _file(drop, status="removed"), False),
            ("правка", _file(drop, status="modified"), True),
            ("правка: в строке контекста — тоже", {**_file("x", "modified"), "patch": "@@ -1 +1 @@\n drop table a\n+;"},
             True),
            ("правка: убранная строка не в счёт",
             {**_file("x", "modified"), "patch": "@@ -1 +1 @@\n-drop table a;\n+select 1;"}, False),
            ("переименована с правкой: DROP ниже видимого куска",
             {"filename": FILE, "previous_filename": "supabase/migrations/0_x.sql", "status": "renamed", "additions": 1,
              "deletions": 1, "patch": "@@ -1,3 +1,3 @@\n--- старая шапка\n+-- новая шапка\n create table b (id int);"}, True),
            ("DO с комментарием перед телом", _file("do -- чистка\n$$ begin delete from a; end $$;"), True),
            ("DO в обычных кавычках", _file("do 'begin delete from a; end';"), True),
            ("DO после строки с «--»", _file("select '--'; do $$ begin delete from a; end $$;"), True),
            ("DO после длинного комментария", _file("do /*" + "x" * 900 + "*/ $$ begin delete from a; end $$;"), True),
            ("DO language 'plpgsql'", _file("do language 'plpgsql' $$ begin delete from a; end $$;"), True),
            ("DO из двух строк", _file("do 'begin del'\n  -- шов\n  'ete from a; end';"), True),
            ("DO U&'…'", _file("do U&'begin \\0064elete from a; end';"), True),
            ("точка с пробелами в имени", _file("update public . a set b = 1;"), True),
            ("DO E'…'", _file("do E'begin delete from a; end';"), True),
            ("DO E'…' с экранированием", _file("do E'begin \\x64elete from a; end';"), True),
            ("строка со словом delete — не в счёт", _file("select 'delete from a', E'drop table \\n a';"), False),
            ("имя в кавычках вплотную к словам", _file('drop type"a"cascade;'), True),
            ("правка: имя вплотную", _file('drop table"a";', status="modified"), True),
            ("правка: схема и имя", _file('update "public"."a" set b = 1;', status="modified"), True),
            ("имя в кавычках без пробела", _file('drop table"a";'), True),
            ("схема и имя в кавычках", _file('update "public"."a" set b = 1;'), True),
            ("MERGE … THEN DELETE", _file("merge into a using b on a.i = b.i when matched then delete;"), True),
            ("правка: «--» в строке не прячет DROP", _file("select '--'; drop table a;", status="modified"), True),
            ("правка: комментарий внутри DROP TABLE", _file("drop /* x */ table a;", status="modified"), True),
            ("правка: WHERE в комментарии после строки", _file("update a set b = 'x' -- where id = 1", status="modified"), True),
            ("правка: WHERE в комментарии на несколько строк",
             _file("update a set b = 1 /* x\n+where id = 1 */;", status="modified"), True),
            ("правка: WHERE в строке", _file("update a set b = ' where ';", status="modified"), True),
            ("правка: второй комментарий в DROP", _file("drop /* a */ /* b */ table a;", status="modified"), True),
            ("правка: публикация в комментарии после строки",
             _file("select 'x' -- alter publication p\n+drop table a;", status="modified"), True),
            ("правка: DROP в комментарии", _file("select 1; -- drop table a", status="modified"), False),
            ("правка: DROP в комментарии после строки", _file("insert into a values ('x'); -- drop table b",
                                                              status="modified"), False),
            ("правка: «--» внутри строки, DROP после неё", _file("select 'a', '--'; drop table a;", status="modified"), True),
            ("правка: «--» в имени в двойных кавычках", {
                "filename": FILE, "status": "modified", "additions": 1, "deletions": 0,
                "patch": "@@ -1,1 +1,2 @@\n it's an old note */\n+select 'x' as \"--\"; drop table a;"}, True),
            ("правка: «--» — имя в двойных кавычках без строк рядом (metis-1696)", {
                "filename": FILE, "status": "modified", "additions": 1, "deletions": 0,
                "patch": "@@ -1,1 +1,2 @@\n it's an old note */\n+select 1 as \"--\"; drop table a;"}, True),
            ("правка: DROP в комментарии после имени в кавычках (metis-1696)",
             _file('select 1 as "a"; -- drop table b', status="modified"), False),
            ("правка: кавычка открыта строкой выше, «--» — имя (metis-1700)", {
                "filename": FILE, "status": "modified", "additions": 1, "deletions": 0,
                "patch": "@@ -1,1 +1,2 @@\n it's an old note\n+\" */ select 1 as \"--\"; drop table a;"}, True),
            ("правка: комментарий с «\"» внутри DROP (metis-1700)", {
                "filename": FILE, "status": "modified", "additions": 1, "deletions": 0,
                "patch": "@@ -1,1 +1,2 @@\n it's an old note\n+drop /* \" */ table a;"}, True),
            ("правка: DROP после /* -- */", _file("values ('x') /* -- */; drop table a;", status="modified"), True),
            ("правка: публикация", _file("alter publication p drop table a;", status="modified"), False),
            ("правка: публикация в комментарии, а таблица настоящая",
             _file("/* alter publication p */ drop table a;", status="modified"), True),
            ("пустой новый файл", {"filename": FILE, "status": "added", "additions": 0}, False),
            ("дифф не показан", {"filename": FILE, "status": "added", "additions": 9000}, True),
            ("дифф показан не весь", {**_file("select 1;"), "additions": 5}, True)):
        got = M.migration_loss([f])
        check(f"{name}: {'в счёт' if want else 'не в счёт'}", bool(got) is want, got)
    # разбор линейный: раньше 2000 таких повторов шли секунды, а срок хука — 8 с
    for name, sql, want in (("UPDATE без WHERE, скобки не закрыты", "update a set b=(" * 6000, ["UPDATE без WHERE"]),
                            ("комментарии не закрыты", "/* " * 20000 + "drop table a;", [])):
        at = time.monotonic()
        got = M.sql_loss(M.sql_plain(sql))
        took = time.monotonic() - at
        check(f"линейно — {name}", got == want and took < 5, (got[:3], round(took, 1)))
    # правка: у прежнего выражения 40 КБ таких строк шли 6–45 с (metis-1700)
    for row in ("'a'" + "-- " * 13000 + "'", "'a'-- " * 6500 + "'", "'a' " * 10000 + "'", '"a" ' * 10000 + '"',
                "/* " * 13000):
        at = time.monotonic()
        M.sql_edit_plain(row)
        M.sql_edit_plain(row, True)
        took = time.monotonic() - at
        check(f"правка: комментарий в строке 40 КБ ищется линейно — {row[:9]}…", took < 0.5, round(took, 2))


def _answer(h, text, note="окно вопросов", shift=0, name="zeus"):
    d = h.j(".local/state/pantheon/owner-log")
    os.makedirs(d, mode=0o700, exist_ok=True)
    at = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() + shift))
    with open(os.path.join(d, name + ".md"), "a", encoding="utf-8") as fh:
        fh.write(f"## {at}{' · ' + note if note else ''}\n{text}\n\n")


def t_answer(h):
    sha, repo = "ab12cd34ef" * 4, "latark/broker"
    state = h.j(".local/state/pantheon")
    q = f"вопрос: [athena-0464] Слить {repo}#5 ({sha[:12]}) — миграция удалит данные: таблица a?"

    def said(*answers):
        h.reset()
        for a in answers:
            _answer(h, a[0], **a[1])
        return M.owner_said_yes(state, repo, 5, sha)
    yes = q + "\nответ: Да, слить"
    check("«да» на вопрос с [id], PR, SHA и миграцией — согласие", said((yes, {})))
    check("ответ в чате — тоже", said((yes + "\nвариант: А\nдословно: а", {"note": "ответ в чате"})))
    check("журнал другого окна — тоже", said((yes, {"name": "athena-demo"})))
    for name, text, kw in (
            ("ответа нет", q, {}), ("«нет»", q + "\nответ: Нет", {}),
            ("«да» с оговоркой", q + "\nответ: Да, но не сегодня", {}),
            ("«да» с условием в заметке", yes + "\nзаметка: только после копии таблицы, пока не сливай", {}),
            ("вопрос не о слиянии", yes.replace("Слить", "Отложить"), {}),
            ("ввод без пометки", yes, {"note": ""}), ("свой текст", yes, {"note": "окно вопросов, свой текст"}),
            ("другой PR", yes.replace("#5", "#55"), {}), ("другой репозиторий", yes.replace(repo, "x-" + repo), {}),
            ("другой SHA", yes.replace(sha[:12], "f" * 12), {}), ("без SHA", yes.replace(f" ({sha[:12]})", ""), {}),
            ("без [id]", yes.replace("[athena-0464] ", ""), {}), ("не о миграции", yes.replace("миграция", "PR"), {}),
            ("старше суток", yes, {"shift": -25 * 3600}), ("из будущего", yes, {"shift": 3600})):
        check(f"{name} — не согласие", said((text, kw)) is False)
    check("после «да» — «нет»: решает последний", not said((yes, {"shift": -60}), (q + "\nответ: Нет", {"name": "a"})))
    check("после «нет» — «да»: согласие", said((q + "\nответ: Нет", {"shift": -60, "name": "z"}), (yes, {"name": "a"})))
    for name, text, kw in (
            ("«да» на «Отложить»", yes.replace("Слить", "Отложить"), {}),
            ("«нет» на вопрос другими словами", f"вопрос: [a-1] Точно сливаем {repo}#5?\nответ: Нет", {}),
            ("не распознан в чате", q + "\nпричина: нет варианта\nдословно: подожди",
             {"note": "ответ в чате не распознан"})):
        check(f"после «да» — {name}: согласие снято", not said((yes, {"shift": -60}), (text, {**kw, "name": "a"})))
    free = {"note": "окно вопросов, свой текст"}
    check("после «да» — свой текст в том же окне: согласие снято", not said((yes, {"shift": -60}), ("подожди", free)))
    check("свой текст в чужом окне — согласие в силе", said((yes, {"shift": -60}), ("подожди", {**free, "name": "a"})))
    check("свой текст до «да» — согласие в силе", said(("подожди", {**free, "shift": -60}), (yes, {})))
    check("после «да» — ответ о другом PR: согласие в силе",
          said((yes, {"shift": -60}), (q.replace("#5", "#6") + "\nответ: Нет", {"name": "a"})))
    # та же секунда: порядок внутри неё не говорит, что сказано последним, — свой текст снимает согласие
    real, now = time.time, time.time()
    time.time = lambda: now
    try:
        for name, answers in (("после", ((yes, {}), ("подожди", free))), ("до", (("подожди", free), (yes, {})))):
            check(f"свой текст в ту же секунду, запись {name} «да», — согласие снято", said(*answers) is False)
        check("свой текст в ту же секунду в чужом окне — согласие в силе",
              said((yes, {}), ("подожди", {**free, "name": "a"})))
    finally:
        time.time = real
    said((yes, {}))
    os.symlink("/nonexistent", os.path.join(state, "owner-log", "b.md"))
    check("журнал-ссылка — не согласие", M.owner_said_yes(state, repo, 5, sha) is False)


def t_gate(h):
    """Настоящий guard: PR продукта с такой миграцией ждёт владельца, прочие миграции идут."""
    sha = h.sha["broker"]
    cmd = f"gh pr merge 5 --match-head-commit {sha}"

    def go(files, count=None, before=None):
        h.reset()
        h.gh(files)
        h.ci(GREEN, name="broker", changedFiles=len(files) if count is None else count)
        h.seed(rec("tests", "latark/broker", None, sha, "dev-opus"), rec("accept", "latark/broker", 5, sha),
               rec("talos", "latark/broker", 5, sha, "talos"))
        h.alert("2026-10-15 20:01 · athena-shop · latark/broker#5 ушло: правила; откат: git revert abc")
        if before:
            before()
        return h.pre(cmd, pdir="projects/broker")
    bad = [_file("drop table a;"), "README.md"]
    got = go(bad)
    merge_case("DROP TABLE без ответа владельца — отказ, хотя argus, talos и CI есть", got, False, "DROP TABLE")
    check("отказ: [id], номер PR, SHA и Touch ID", all(x in got[1] for x in (
        "[<id>]", "latark/broker#5", sha[:12], "pantheon merge request 5 -R latark/broker",
        "из списка metis-pantheon в [merge_repos]")), got[1])
    merge_case("миграция без удаления — проходит", go([_file("create table a (id int);")]), True)
    merge_case("без миграций — проходит", go(["src/a.ts"]), True)
    merge_case("список файлов неполон — отказ", go(["src/a.ts"], count=2), False, "metis-1438")
    q = f"вопрос: [athena-0464] Слить latark/broker#5 ({sha[:12]}) — миграция удалит данные: a?\nответ: "
    merge_case("«да» владельца — проходит", go(bad, before=lambda: _answer(h, q + "Да, слить")), True)
    merge_case("«нет» владельца — отказ", go(bad, before=lambda: _answer(h, q + "Нет")), False, "DROP TABLE")
    merge_case("строка Touch ID на этот SHA — проходит",
               go(bad, before=lambda: h.approve(f"{ts()} merge-approve latark/broker#5 {sha}")), True)
    merge_case("строка Touch ID на другой SHA — отказ",
               go(bad, before=lambda: h.approve(f"{ts()} merge-approve latark/broker#5 {OLD}")), False, "DROP TABLE")


def _parts(path, names):
    got = {}
    with open(path, encoding="utf-8") as fh:
        for n in ast.parse(fh.read()).body:
            if isinstance(n, ast.FunctionDef) and n.name in names:
                got[n.name] = ast.dump(n)
            elif isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name) and n.targets[0].id in names:
                got[n.targets[0].id] = ast.dump(n.value)
    return got


def t_copies(h):
    mine = os.path.join(HOOKS, "migration_gate.py")
    for file, names in (("review_rules.py", ("MIGRATION_FILE", "SQL_TOKEN", "SQL_COMMENT", "SQL_DO", "SQL_UPDATE",
                                             "SQL_UPDATE_PART", "SQL_PUBLICATION", "SQL_LOSS", "SQL_EDIT_MARK", "SQL_EDIT_BLOCK",
                                             "SQL_EDIT_PAIR", "sql_edit_cut", "sql_edit_plain", "sql_comment_end",
                                             "sql_update_all", "sql_plain", "sql_loss", "migration_loss")),
                        ("consent.py", ("CONSENT_ANSWER", "CONSENT_YES", "CONSENT_NO", "CONSENT_BUT", "CONSENT_LABEL",
                                        "consent_is_yes"))):
        a, b = _parts(mine, names), _parts(os.path.join(LIB, file), names)
        for n in names:
            check(f"{n}: дословно как в {file}", n in a and a.get(n) == b.get(n))


CASES = [t_loss, t_answer, t_gate, t_copies]


if __name__ == "__main__":
    sys.exit(main(CASES))
