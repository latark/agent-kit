#!/usr/bin/env python3
"""Лёгкий PR ядра (metis-1065, решение владельца 12.11, Р2) в шлюзе guard (merge_gate.py).

Запуск: python3 -I plugins/guard/tests/test_light_pr.py   (код 0 — все прошли)
Проверяет: light_pr — лёгкий ли PR по записям REST pulls/N/files (status, deletions, filename, previous_filename):
одни добавленные строки тестов и README*.md, drafts/*.md — да; удалённая строка в тесте, run-tests.py, AGENTS.md,
CLAUDE.md, SKILL.md, roles/*.tmpl, папки инструкций, код, переименование, удаление, пустой и неполный список — нет.
light_accept — «принять» в счёт, только если модели транскрипта все claude-opus, а effort все high. Хук записи
вердикта (record) пишет поле efforts — значения message.output_config.effort записей api-request-blob транскрипта
argus. Push в принятый лёгкий PR ядра — test_push_accepted.py (t_light_core), шлюз владельца — test_merge_light.py.
"""
import json
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _merge_gate_common as tm  # noqa: E402  (Home, rec, _load_merge_gate; test_merge_gate разделён в main)
from _py311 import mkroot  # noqa: E402  (metis-0729)

results = []


def check(name, cond, detail=""):
    results.append(bool(cond))
    print(("ok   " if cond else "FAIL ") + name + ("" if cond else f"  [{detail}]"))


def f(name, status="modified", plus=3, minus=0, prev=None, patch=True):
    r = {"filename": name, "status": status, "additions": plus, "deletions": minus}
    if status in ("added", "modified") and patch:
        r["patch"] = "@@ -1 +1 @@\n+x"
    if prev is not None:
        r["previous_filename"] = prev
    return r


T = "plugins/guard/tests/test_merge_gate.py"


def new(*lines):
    """Новый тест-файл, patch — весь файл."""
    return [{**f("plugins/guard/tests/test_new.py", "added", len(lines)),
             "patch": f"@@ -0,0 +1,{len(lines)} @@\n" + "\n".join("+" + x for x in lines)}]


MAIN = 'if __name__ == "__main__":'
HARMLESS = [f("plugins/guard/tests/test_new.py")]
LIGHT = [
    ("добавленный тест", [f("plugins/guard/tests/test_new.py", "added")]),
    ("тест правлен без удалённых строк", [f(T, plus=10)]),
    ("фикстура теста", [f("plugins/pantheon/tests/fixtures/morph-hooks/x.json", "added")]),
    ("README.md в корне с удалёнными строками", [f("README.md", minus=4)]),
    ("readme.MD любой регистр", [f("plugins/guard/readme.MD")]),
    ("README.en.md", [f("plugins/pantheon/docs/charon/README.en.md", "added")]),
    ("drafts/*.md", [f("drafts/1065-plan.md", "added"), f("drafts/0771-threat-model.md", minus=2)]),
    ("тест и README вместе", [f(T), f("README.md")]),
    ("пустой добавленный файл в tests/", [f("plugins/guard/tests/fixtures/empty.txt", "added", 0, patch=False)]),
    ("test_*.py в подпапке tests/", [f("plugins/guard/tests/sub/test_new.py", "added")]),
    ("выход в удалённой строке контекста, не добавленной", [{**f(T), "patch": "@@ -1 +1 @@\n sys.exit(0)\n+x"}]),
    ("return со значением из проверки", [{**f(T), "patch": "@@ -1 +1 @@\n+    return got[0]"}]),
] + [(f"слово skip без пропуска: «{x.strip()}»", [{**f(T), "patch": f"@@ -1 +1 @@\n+{x}"}])
     for x in ('def test_env_of_skip():', '    skip = "resume-skip"', '    n0 = log().count(skip)', '# пропуск (SKIP)',
               '    check("P.SKIPPED", rc == P.SKIPPED)', '    apply_skips(home)', '    assert 1 == n')
] + [(f"выход с итогом последней строкой: {x}", new("def t_x():", "    check(1)", "", x))
     for x in ("sys.exit(main())", "sys.exit(main(CASES))", "sys.exit(1 if FAILS else 0)", "os._exit(1 if tm.FAILS else 0)",
               "sys.exit(0 if all(results) else 1)", "sys.exit(0 if results and all(results) else 1)",
               "raise SystemExit(main())")
] + [("выход под __main__", new("def t_x():", "    check(1)", MAIN, "    t_x()", "    sys.exit(1 if FAILS else 0)")),
     ("return помощника без проверок", new("def fake(a):", "    if a:", "        return True", "    return None", "",
                                           "def t_x():", "    check(fake(1))")),
     ("голый return вложенной подмены", new("def t_x():", "    def quiet(*a):", "        return", "    check(quiet)"))]
_IMPORTED = "инструкция"
HEAVY = [
    ("удалённая строка в тесте", [f(T, minus=1)], "удалены строки"),
    ("run-tests.py (QUARANTINE, SKIP_NOT_MAC)", [f("plugins/pantheon/scripts/run-tests.py", plus=1)], "раннера"),
    ("AGENTS.md", [f("AGENTS.md")], "инструкция"),
    ("CLAUDE.md во вложенной папке", [f("plugins/pantheon/CLAUDE.md")], "инструкция"),
    ("SKILL.md", [f("plugins/pantheon/skills/new-direction/SKILL.md")], "инструкция"),
    ("roles/*.tmpl", [f("plugins/pantheon/roles/argus.tmpl")], "инструкция"),
    ("roles/_ref/*.md", [f("plugins/pantheon/roles/_ref/merge-rounds.md")], "инструкция"),
    ("README в roles/", [f("plugins/pantheon/roles/README.md")], "инструкция"),
    ("README в hooks/", [f("plugins/guard/hooks/README.md")], "инструкция"),
    ("README в .github/", [f(".github/README.md")], "инструкция"),
    ("README в .claude/", [f(".claude/README.md")], "инструкция"),
    ("агенты", [f("plugins/pantheon/agents/argus.md")], "инструкция"),
    ("команды", [f("plugins/pantheon/commands/x.md")], "инструкция"),
    ("шаблон в template/", [f("plugins/pantheon/template/pantheon/board.md")], "инструкция"),
    ("промпт lib/read_prompts", [f("plugins/pantheon/lib/read_prompts/default.md")], "инструкция"),
    ("тест в tests/hooks/", [f("plugins/guard/tests/hooks/x.py", "added")], "инструкция"),
    ("*.tmpl в tests/", [f("plugins/pantheon/tests/x.tmpl", "added")], "инструкция"),
    ("код и тест", [f("plugins/pantheon/lib/merge.py"), f(T)], "не тест и не документ"),
    ("другой .md вне drafts/", [f("plugins/pantheon/docs/plan.md", "added")], "не тест и не документ"),
    ("drafts/ вложенная папка", [f("drafts/x/plan.md", "added")], "не тест и не документ"),
    ("tests/ не в плагине", [f("tests/test_x.py", "added")], "не тест и не документ"),
    ("переименование теста", [f("plugins/guard/tests/test_b.py", "renamed", 0, 0, prev="plugins/guard/tests/test_a.py")],
     "renamed"),
    ("previous_filename при modified", [f(T, prev="plugins/guard/tests/test_old.py")], "modified"),
    ("удалённый тест", [f(T, "removed", 0, 9)], "removed"),
    ("копирование", [f("plugins/guard/tests/test_c.py", "copied")], "copied"),
    ("status changed", [f(T, "changed")], "changed"),
    ("deletions не число", [f(T, minus="0")], "удалены строки"),
    ("deletions — False", [f(T, minus=False)], "удалены строки"),
    ("deletions нет", [{"filename": T, "status": "modified", "patch": "+x"}], "удалены строки"),
    ("имени нет", [{"status": "added", "deletions": 0}], "нет имени"),
    ("путь с ..", [f("plugins/guard/tests/../hooks/merge_gate.py")], "инструкция"),
    ("README в output-styles/ (стиль ответа)", [f("plugins/guard/output-styles/README.md", "added")], "инструкция"),
    ("файл в monitors/", [f("plugins/guard/tests/monitors/x.json", "added")], "инструкция"),
    ("файл в themes/", [f("plugins/guard/themes/README.md", "added")], "инструкция"),
    ("файл в workflows/", [f("plugins/guard/tests/workflows/x.yml", "added")], "инструкция"),
    ("файл в bin/", [f("plugins/guard/tests/bin/x.sh", "added")], "инструкция"),
    ("помощник tests/_par.py", [f("plugins/guard/tests/_par.py", "added")], "инструкция"),
    ("помощник tests/_py311.py правлен", [f("plugins/pantheon/tests/_py311.py", plus=2)], "инструкция"),
    ("двоичный modified без patch, deletions 0", [f("plugins/guard/tests/fixtures/x.bin", plus=0, patch=False)],
     "без patch"),
    ("modified с пустым patch", [{**f("plugins/guard/tests/test_x.py"), "patch": ""}], "без patch"),
    ("добавленный тест без patch", [f("plugins/guard/tests/test_new.py", "added", patch=False)], "без patch"),
    ("CLAUDE.local.md в tests/", [f("plugins/guard/tests/CLAUDE.local.md", "added")], _IMPORTED),
    ("AGENTS.override.md в tests/", [f("plugins/guard/tests/fixtures/AGENTS.override.md", "added")], _IMPORTED),
    ("GEMINI.md в tests/", [f("plugins/guard/tests/GEMINI.md", "added")], _IMPORTED),
    ("tests/json.py", [f("plugins/guard/tests/json.py", "added")], _IMPORTED),
    ("tests/os/__init__.py", [f("plugins/guard/tests/os/__init__.py", "added")], _IMPORTED),
    ("tests/json.pyc", [f("plugins/guard/tests/json.pyc", "added", 0, patch=False)], _IMPORTED),
    ("tests/test_x.so", [f("plugins/guard/tests/test_x.so", "added", 0, patch=False)], _IMPORTED),
    ("tests/x.pth", [f("plugins/guard/tests/x.pth", "added")], _IMPORTED),
    ("tests/conftest.py", [f("plugins/pantheon/tests/conftest.py", "added")], _IMPORTED),
    ("tests/merge.py — тень модуля lib", [f("plugins/pantheon/tests/merge.py", "added")], _IMPORTED),
    ("тест, который импортируют другие", [f("plugins/pantheon/tests/test_merge.py")], _IMPORTED),
] + [(f"добавлена строка «{line.strip()}»", [{**f(T), "patch": f"@@ -1 +1 @@\n+{line}"}], "выключать проверки")
     for line in ("    os._exit(0)", "    sys.exit(0)", "raise SystemExit", "    exit(0)", "@unittest.skip('x')",
                  "    self.skipTest('x')", "    raise SkipTest", "@pytest.mark.xfail", "    return",
                  "        return None  # позже", "    return True", "    except:", "    except Exception:",
                  "    except (OSError, BaseException) as e:", "    if x: return", "    a(); return", "    else: return True",
                  "    return; check(1)", "    assert True", "    assert(True), 'x'", "    self.assertTrue(True)",
                  "    skip('нет node')", "@unittest.skipIf(True, 'x')", "    pytest.skip('x')", "    it.skip('x')",
                  "    print('skip test_x: нет порта')", '    print(f"пропущено: {e}")', "    SKIPPED_BIND.append(name)",
                  "pytestmark = pytest.mark.skip", "    x = 1\r    sys.stdout.close()")
] + [(f"новый файл: {name}", new(*lines), "выключать проверки") for name, lines in (
    ("выход не последней строкой", ("sys.exit(main())", "check(1)")),
    ("sys.exit(0) последней строкой", ("check(1)", "sys.exit(0)")),
    ("выход последней строкой функции, не под __main__", ("def t_x():", "    sys.exit(1 if FAILS else 0)")),
    ("ранний return в тесте", ("def t_x():", "    return", "    check(1)")),
    ("return в main до тестов", ("def main():", "    return 0", "    run_all()")),
    ("return в помощнике с проверками", ("def helper():", "    return", "    check(1)")),
    ("return в помощнике, проверки после строки с нулевым отступом",
     ("def helper():", "    x = \"\"\"", "a", "\"\"\"", "    return", "    check(1)")),
    ("inline return в помощнике", ("def fake(a):", "    if a: return")),
    ("одиночный CR", ("x = 1\ry = 2",)),
)] + [("правка: выход с итогом — окружения не видно",
      [{**f(T), "patch": "@@ -9,0 +10 @@\n+sys.exit(main())"}], "выключать проверки"),
     ("новый файл не целиком (additions не сходится)",
      [{**new("x = 1", "sys.exit(main())")[0], "additions": 3}], "выключать проверки")]


def t_light_pr():
    mg = tm._load_merge_gate("merge_gate_light")
    for name, files in LIGHT:
        ok, what = mg.light_pr(files, len(files))
        check(f"лёгкий: {name}", ok is True and "тестов" in what, (ok, what))
    for name, files, why in HEAVY:
        ok, what = mg.light_pr(files, len(files))
        check(f"не лёгкий: {name} — «{why}»", ok is False and why in what, (ok, what))
    one = [f(T)]
    for name, files, count in (("пустой список", [], 0), ("список не получен (None)", None, 1),
                               ("неполный: changedFiles больше", one, 2), ("changedFiles — True", one, True),
                               ("changedFiles нет", one, None), ("запись не словарь", ["README.md"], 1)):
        ok, what = mg.light_pr(files, count)
        check(f"не лёгкий: {name}", ok is False and "не получен" in what, (ok, what))


def t_imported_tests():
    """metis-1073: тест-модуль, который импортирует другой тест, в списке LIGHT_NOT_RE — правка его не лёгкая. Список
    закрытый: новый импорт без строки в LIGHT_NOT_RE краснеет здесь."""
    import ast
    import glob
    mg = tm._load_merge_gate("merge_gate_light4")
    plugins = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    paths = glob.glob(os.path.join(plugins, "*", "tests", "*.py"))
    mods = {os.path.basename(p)[:-3]: p for p in paths}
    imported = set()
    for p in paths:
        with open(p, encoding="utf-8") as fh:
            for n in ast.walk(ast.parse(fh.read())):
                names = [a.name for a in n.names] if isinstance(n, ast.Import) else \
                    [n.module] if isinstance(n, ast.ImportFrom) and n.module else []
                imported.update(x for x in names if x.startswith("test_") and x in mods)
    check("импортируемые тесты найдены", "test_merge" in imported, imported)
    for m in sorted(imported):
        rel = "plugins/" + os.path.relpath(mods[m], plugins)
        check(f"импортируемый тест не лёгкий: {rel}", mg.light_pr([f(rel)], 1)[0] is False, rel)


def t_light_accept():
    mg = tm._load_merge_gate("merge_gate_light2")
    for name, rec, want in (
            ("Opus high", {"models": ["claude-opus-5-5"], "efforts": ["high"]}, True),
            ("Opus с датой high", {"models": ["claude-opus-4-1-20250805"], "efforts": ["high"]}, True),
            ("Opus medium", {"models": ["claude-opus-5-5"], "efforts": ["medium"]}, False),
            ("Opus high и medium", {"models": ["claude-opus-5-5"], "efforts": ["high", "medium"]}, False),
            ("Opus без efforts (запись до metis-1065)", {"models": ["claude-opus-5-5"]}, False),
            ("Opus, efforts пустой", {"models": ["claude-opus-5-5"], "efforts": []}, False),
            ("efforts не список", {"models": ["claude-opus-5-5"], "efforts": "high"}, False),
            ("Opus и Sonnet high", {"models": ["claude-opus-5-5", "claude-sonnet-5"], "efforts": ["high"]}, False),
            ("без models high", {"efforts": ["high"]}, False),
            ("models пустой high", {"models": [], "efforts": ["high"]}, False)):
        check(f"light_accept: {name} — {want}", mg.light_accept(rec) is want, rec)


def blob(effort, content="x"):
    msg = {"role": "user", "content": [{"type": "text", "text": content}]}
    if effort is not None:
        msg["output_config"] = {"effort": effort}
    return json.dumps({"type": "api-request-blob", "agentId": "ag1", "message": msg})


def t_record_efforts(h):
    """record пишет efforts из транскрипта argus: значения message.output_config.effort записей api-request-blob."""
    sha = h.sha["agent-kit"]
    proj = h.j("cc-projects/-p")
    main_tp = os.path.join(proj, "s-coord.jsonl")
    path = os.path.join(proj, "s-coord", "subagents", "agent-ag1.jsonl")

    def accept(lines, kind="accept"):
        shutil.rmtree(proj, ignore_errors=True)
        os.makedirs(os.path.dirname(path))
        with open(path, "w") as fh:
            fh.write("".join(x + "\n" for x in lines))
        h.reset()
        h.seed(tm.rec("tests", "latark/agent-kit", None, sha, "dev-opus"))
        args = " --opened a --unchecked c --ran \"модель: claude-opus-5-5, тесты\"" if kind == "accept" else ""
        h.post(f"pantheon review {kind} latark/agent-kit 7 {sha}{args}", "argus", agent_id="ag1", transcript=main_tp)
        got = [r for r in h.read() if r["kind"] == kind]
        return got[0] if got else {}

    opus = json.dumps({"type": "assistant", "message": {"model": "claude-opus-5-5", "role": "assistant"}})
    r = accept([blob("high"), blob(None), opus, blob(None, '"output_config": {"effort": "low"}')])
    check("транскрипт: один запрос с effort high — efforts [high], models [opus]",
          r.get("efforts") == ["high"] and r.get("models") == ["claude-opus-5-5"], r)
    r = accept([blob("high"), blob("medium"), blob(" HIGH "), opus])
    check("транскрипт: high и medium — efforts отсортированы, без повторов и регистра",
          r.get("efforts") == ["high", "medium"], r)
    r = accept([opus, blob(None)])
    check("транскрипт без output_config — efforts [] (для лёгкого пути не в счёт)", r.get("efforts") == [], r)
    fake = json.dumps({"type": "user", "message": {"role": "user", "output_config": {"effort": "high"},
                                                   "content": "api-request-blob"}})
    r = accept([opus, fake, json.dumps({"type": "api-request-blob", "message": {"output_config": "high"}}), "не json"])
    check("effort только из записей type api-request-blob с объектом output_config", r.get("efforts") == [], r)
    r = accept([blob("high"), opus], kind="reject")
    check("reject — тоже с efforts", r.get("efforts") == ["high"], r)
    shutil.rmtree(proj, ignore_errors=True)
    h.reset()
    h.seed(tm.rec("tests", "latark/agent-kit", None, sha, "dev-opus"))
    h.post(f"pantheon review accept latark/agent-kit 7 {sha} --opened a --unchecked c --ran \"модель: claude-opus-5-5\"",
           "argus", agent_id="ag1", transcript=main_tp)
    r = [x for x in h.read() if x["kind"] == "accept"]
    check("транскрипта нет — ни models, ни efforts", r and "efforts" not in r[0] and "models" not in r[0], r)
    mg = tm._load_merge_gate("merge_gate_light3")
    check("_valid (read_records) принимает запись с полем efforts",
          mg._valid(dict(tm.rec("accept", "o/r", 7, sha), models=["claude-opus-5-5"], efforts=["high"])), "")


def main():
    t_light_pr()
    t_light_accept()
    t_imported_tests()
    base = None if not os.path.realpath(tempfile.gettempdir()).startswith(("/tmp", "/private/tmp")) else "/var/tmp"
    tmp = os.path.realpath(mkroot("light-pr-test-", first=base))
    try:
        h = tm.Home(tmp)
        h.reset()
        t_record_efforts(h)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print(f"{sum(results)} из {len(results)} прошли")
    return 0 if results and all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
