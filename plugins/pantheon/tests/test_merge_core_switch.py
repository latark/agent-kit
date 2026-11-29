#!/usr/bin/env python3
"""Переключатель ревью ядра в проходе владельца (metis-1445, решение владельца 29.11): lib/merge.py и команда
`pantheon gate core-review off|on|status` (lib/core_review.py).

Пока в policy.toml [merge_core_review] off_until — строка «ГГГГ-ММ-ДДTЧЧ:ММ» позже часов прохода и не дальше 7 дней,
а decision по образцу, gate не требует двух «принять» argus у PR ядра latark/agent-kit: заявка ставится, окно Touch ID
называет «без ревью ядра», проход перед строкой согласия пишет STATE/logs/merge-unreviewed.jsonl, после слияния —
тревогу. Сборка окон (BUILD_FILES, window_core) — тоже ядро для переключателя (вариант Б). Срок прошёл до пальца,
PR вне ядра, журнал не записан — не слито. Отказ «0 из 2» подсказывает команду.
Команда off/on только кладёт заявку owner-edit, policy.toml не пишет. core_review_off и CORE_REVIEW_* дословно те же,
что в шлюзе guard (AST). Мутанты — внутри теста: копия плагинов с одной подменой в merge.py, случай краснеет.

Запуск: python3 -I plugins/pantheon/tests/test_merge_core_switch.py  (код выхода 0 — все прошли)
"""
import ast
import json
import os
import re
import shutil
import sys
import time
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_merge as tm  # noqa: E402  (Box, check, поддельные gh и окно)
import _merge_common as mc  # noqa: E402  (HARNESS, RUN_PY — подмена на копию плагина в мутантах)

NAMES = ("core_review_off", "CORE_REVIEW_SECTION", "CORE_REVIEW_MAX", "CORE_REVIEW_UNTIL", "CORE_REVIEW_DECISION",
         "CORE_REVIEW_REPOS", "CORE_REVIEW_JOURNAL", "CORE_REVIEW_TASK")
HINT = "pantheon gate core-review off --until"
BUILD = ["plugins/pantheon/lib/pantheon.py"]   # PR только сборки окон (BUILD_FILES): вариант Б лида 29.11


def at(shift):
    """Срок «ГГГГ-ММ-ДДTЧЧ:ММ» местного времени: часы прохода T0 + shift секунд."""
    return datetime.fromtimestamp(tm.T0 + shift).strftime("%Y-%m-%dT%H:%M")


def policy(b):
    return os.path.join(b.home, ".claude", "pantheon", "policy.toml")


def switch(b, body):
    with open(policy(b), encoding="utf-8") as fh:
        text = fh.read().split("[merge_core_review]")[0]
    with open(policy(b), "w", encoding="utf-8") as fh:
        fh.write(text + ("" if body is None else "[merge_core_review]\n" + body + "\n"))


def on(b, shift=2 * 86400, decision="[metis-1445]"):
    switch(b, f'off_until = "{at(shift)}"\ndecision = "{decision}"')


def journal(b):
    p = os.path.join(b.state, "logs", "merge-unreviewed.jsonl")
    return [json.loads(x) for x in open(p, encoding="utf-8") if x.strip()] if os.path.exists(p) else []


def box(files=None):
    """PR ядра (FILES по умолчанию) с записью тестов, без «принять» argus."""
    b = tm.Box()
    b.records = []
    b.add("tests", who="")
    b.view(tm.SHA, files=files)
    return b


def merged_unreviewed(b):
    """Заявка ставится, проход сливает: окно называет «без ревью ядра», журнал и тревога записаны → всё ли так."""
    r = b.request()
    ok = r.returncode == 0 and b.req() is not None
    b.run()
    w = b.windows()
    j = journal(b)
    return (ok and len(w) == 1 and "без ревью ядра" in w[0][0] and len(b.merges()) == 1 and len(j) == 1
            and j[0].get("sha") == tm.SHA and "ядро слито без ревью" in b.alerts()), (r.stdout, r.stderr, w, j)


def test_switch_merges():
    b = box()
    on(b)
    ok, detail = merged_unreviewed(b)
    tm.check("переключатель: PR ядра без «принять» — заявка, окно «без ревью ядра», слито, журнал, тревога", ok, detail)
    j = journal(b)
    tm.check("журнал: время, repo, pr, sha, decision, срок",
             j and j[0].get("repo") == tm.REPO and j[0].get("pr") == tm.PR and j[0].get("decision") == "[metis-1445]"
             and j[0].get("until") == at(2 * 86400) and j[0].get("time"), j)
    tm.check("журнал до строки согласия, строка согласия есть", len(b.approve_lines()) == 1, b.approve_lines())
    tm.check("тревога: «ядро слито без ревью: … #7 sha12 — ревью после срока (… metis-1445)»",
             re.search(r"ядро слито без ревью: latark/agent-kit#7 " + tm.SHA[:12] + r" — ревью после срока \(.*metis-1445\)",
                       b.alerts()), b.alerts())


def test_switch_off_hint():
    """Без переключателя — отказ «0 из 2» с одной строкой подсказки; битые и просроченные значения — так же."""
    b = box()
    r = b.request()
    tm.check("без переключателя: отказ «0 из 2» и подсказка команды",
             r.returncode != 0 and b.req() is None and "0 из 2" in r.stderr and HINT in r.stderr, r.stderr)
    for name, body in (("срок прошёл", f'off_until = "{at(-300)}"\ndecision = "[metis-1445]"'),
                       ("дальше 7 дней", f'off_until = "{at(7 * 86400 + 600)}"\ndecision = "[metis-1445]"'),
                       ("без кавычек", f'off_until = {at(86400)}:00\ndecision = "[metis-1445]"'),
                       ("нет decision", f'off_until = "{at(86400)}"'),
                       ("decision битый", f'off_until = "{at(86400)}"\ndecision = "a b"')):
        switch(b, body)
        r = b.request()
        tm.check(f"переключатель «{name}»: отказ «0 из 2»", r.returncode != 0 and "0 из 2" in r.stderr, r.stderr)
    tm.check("отказы: журнала нет", journal(b) == [], journal(b))


def test_switch_expires_before_finger():
    """Заявка поставлена при переключателе, а к пальцу срок прошёл — снята, не слито, журнала нет."""
    b = box()
    on(b, shift=3600)
    r = b.request()
    tm.check("заявка стоит", r.returncode == 0 and b.req() is not None, r.stderr)
    b.run(t=tm.T0 + 7200)
    tm.check("срок прошёл к пальцу: не слито, журнала нет", not b.merges() and journal(b) == [],
             (b.merges(), journal(b), b.outs[-1]))


def test_switch_noncore():
    """metis-1461: вне ядра без переключателя — отказ «принять» argus; с ним — заявка стоит (сливает координатор)."""
    b = box(files=tm.NONCORE)
    r = b.request()
    tm.check("вне ядра без переключателя: отказ", r.returncode != 0 and b.req() is None and "из" in r.stderr, r.stderr)
    on(b)
    r = b.request()
    tm.check("вне ядра с переключателем: заявка стоит, без Touch ID — сливает координатор шлюзом guard (metis-1461)",
             r.returncode == 0 and b.req() is not None and "0 из 2" not in r.stderr, (r.stdout, r.stderr))


def test_switch_build():
    """Вариант Б: PR только сборки окон (pantheon.py, window_core) переключатель тоже снимает — слито, журнал."""
    b = box(files=BUILD)
    r = b.request()
    tm.check("сборка окон без переключателя: отказ «0 из 2»", r.returncode != 0 and "0 из 2" in r.stderr, r.stderr)
    on(b)
    ok, detail = merged_unreviewed(b)
    tm.check("сборка окон с переключателем: заявка, окно «без ревью ядра», слито, журнал, тревога", ok, detail)


def test_switch_journal_fail():
    """Журнал не записан (logs — симлинк) — заявка снята, не слито, тревога."""
    b = box()
    on(b)
    r = b.request()
    tm.check("заявка стоит", r.returncode == 0 and b.req() is not None, r.stderr)
    logs = os.path.join(b.state, "logs")
    real = os.path.join(b.tmp, "logs-real")
    if os.path.isdir(logs) and not os.path.islink(logs):
        shutil.move(logs, real)
    else:
        os.makedirs(real, exist_ok=True)
    os.symlink(real, logs)
    b.run()
    tm.check("журнал не записан: не слито, строки согласия нет, заявка снята",
             not b.merges() and not b.approve_lines() and b.req() is None, (b.merges(), b.outs[-1]))
    tm.check("журнал не записан: тревога «не слито» с причиной", "не слито" in b.alerts() and "журнал" in b.alerts(),
             b.alerts())
    tm.check("журнал не записан: в чужую папку не записан",
             not os.path.exists(os.path.join(real, "merge-unreviewed.jsonl")), os.listdir(real))


def test_gate_command():
    """`pantheon gate core-review`: off/on — заявка owner-edit, policy.toml не тронут; status — состояние."""
    b = tm.Box()
    before = open(policy(b), encoding="utf-8").read()
    queue = os.path.join(b.state, "owner-edit", "queue")

    def reqs():
        return [json.load(open(os.path.join(queue, f))) for f in sorted(os.listdir(queue))] \
            if os.path.isdir(queue) else []
    r = b.cli(["gate", "core-review", "status"])
    tm.check("status без раздела: «ревью ядра в силе»", r.returncode == 0 and "ревью ядра в силе" in r.stdout, r.stdout)
    r = b.cli(["gate", "core-review", "off", "--until", at(2 * 86400), "--decision", "[metis-1445]"])
    got = reqs()
    tm.check("off: код 0, одна заявка owner-edit с [merge_core_review]",
             r.returncode == 0 and len(got) == 1 and got[0]["file"] == ".claude/pantheon/policy.toml"
             and f'off_until = "{at(2 * 86400)}"' in got[0]["new"] and 'decision = "[metis-1445]"' in got[0]["new"]
             and got[0]["task"] == "metis-1445", (r.stdout, r.stderr, got))
    tm.check("off: policy.toml не тронут", open(policy(b), encoding="utf-8").read() == before)
    for name, args in (("срок дальше 7 дней", ["--until", at(7 * 86400 + 600), "--decision", "[metis-1445]"]),
                       ("срок прошёл", ["--until", at(-600), "--decision", "[metis-1445]"]),
                       ("срок не по образцу", ["--until", at(86400) + ":00", "--decision", "[metis-1445]"]),
                       ("decision с пробелом", ["--until", at(86400), "--decision", "[a b]"]),
                       ("без decision", ["--until", at(86400)]),
                       ("лишний флаг", ["--until", at(86400), "--decision", "x", "--evil", "1"])):
        r = b.cli(["gate", "core-review", "off", *args])
        tm.check(f"off, {name}: код не 0, заявки нет", r.returncode != 0 and len(reqs()) == 1 and r.stderr.strip(),
                 (r.returncode, r.stderr))
    on(b)
    r = b.cli(["gate", "core-review", "status"])
    tm.check("status при разделе: «отложено до <срок>»", r.returncode == 0 and f"отложено до {at(2 * 86400)}" in r.stdout,
             r.stdout)
    shutil.rmtree(queue)
    r = b.cli(["gate", "core-review", "on"])
    got = reqs()
    tm.check("on: заявка, в новом тексте раздела нет, остальное как было",
             r.returncode == 0 and len(got) == 1 and "merge_core_review" not in got[0]["new"]
             and got[0]["new"].strip() == before.strip(), (r.stdout, r.stderr, got))
    switch(b, None)
    shutil.rmtree(queue)
    r = b.cli(["gate", "core-review", "on"])
    tm.check("on без раздела: код 0, «уже в силе», заявки нет", r.returncode == 0 and "уже в силе" in r.stdout
             and reqs() == [], (r.stdout, r.stderr))
    r = b.cli(["gate", "nope"])
    tm.check("gate без core-review: код 2 и вызов", r.returncode == 2 and "вызов" in r.stderr, r.stderr)


def _parts(path):
    got = {}
    for n in ast.parse(open(path, encoding="utf-8").read()).body:
        if isinstance(n, ast.FunctionDef) and n.name in NAMES:
            got[n.name] = n
        elif isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name) \
                and n.targets[0].id in NAMES:
            got[n.targets[0].id] = n
    return got


def test_same_as_guard():
    """core_review_off и CORE_REVIEW_* в merge.py дословно те же, что в merge_gate.py (AST)."""
    mine = _parts(os.path.join(tm.LIBDIR, "merge.py"))
    gate = _parts(os.path.join(tm.GUARD_HOOKS, "merge_gate.py"))
    for k in NAMES:
        tm.check(f"merge.py {k} == merge_gate.py {k}",
                 k in mine and k in gate and ast.dump(mine[k]) == ast.dump(gate[k]), k)


def _off(src_path, sub=None):
    """core_review_off из файла (с подменой sub = (старое, новое)) — отдельно, в своих globals."""
    src = open(src_path, encoding="utf-8").read()
    parts = _parts(src_path)
    code = "\n".join(ast.get_source_segment(src, parts[k]) for k in NAMES)
    if sub:
        tm.check(f"мутант ложится: {sub[0]!r}", sub[0] in code, sub[0])
        code = code.replace(sub[0], sub[1], 1)
    g = {"re": re, "datetime": datetime, "time": time}
    exec(code, g)   # исходник репозитория, не чужой текст
    return g["core_review_off"]


def _off_cases(f):
    now = time.time()

    def t(shift):
        return datetime.fromtimestamp(now + shift).strftime("%Y-%m-%dT%H:%M")

    def sec(u, d="[metis-1445]"):
        return {"merge_core_review": {"off_until": u, "decision": d}}
    one = datetime.fromtimestamp(now + 86400).replace(minute=5).strftime("%Y-%m-%dT%H:") + "5"   # минута одной цифрой
    return [
        ("через 2 дня — в силе", f(sec(t(2 * 86400)), now) is not None),
        ("через 6 дней 23 ч — в силе", f(sec(t(7 * 86400 - 3600)), now) is not None),
        ("decision без скобок — в силе", f(sec(t(86400), "metis-1445"), now) is not None),
        ("прошёл — нет", f(sec(t(-600)), now) is None),
        ("дальше 7 дней — нет", f(sec(t(7 * 86400 + 600)), now) is None),
        ("не строка — нет", f({"merge_core_review": {"off_until": datetime.now(), "decision": "x"}}, now) is None),
        ("с секундами — нет", f(sec(t(86400) + ":00"), now) is None),
        ("месяц 13 — нет", f(sec("2026-13-01T10:00"), now) is None),
        ("минута одной цифрой (strptime её берёт) — нет", f(sec(one), now) is None),
        ("decision пустой — нет", f(sec(t(86400), ""), now) is None),
        ("decision с пробелом — нет", f(sec(t(86400), "[a b]"), now) is None),
        ("decision без закрывающей скобки — нет", f(sec(t(86400), "[metis-1445"), now) is None),
        ("decision числом — нет", f(sec(t(86400), 5), now) is None),
        ("раздел не таблица — нет", f({"merge_core_review": "x"}, now) is None),
        ("policy не dict — нет", f(None, now) is None),
        ("раздела нет — нет", f({}, now) is None),
    ]


OFF_MUTANTS = (
    ("предел 7 дней снят", ("t < end <= t + CORE_REVIEW_MAX", "t < end")),
    ("срок не проверяется", ("t < end <= t + CORE_REVIEW_MAX", "end <= t + CORE_REVIEW_MAX")),
    ("формат срока не проверяется", ("not CORE_REVIEW_UNTIL.fullmatch(until) or", "")),
    ("decision не проверяется", ("or not CORE_REVIEW_DECISION.fullmatch(decision)", "")),
)


def test_core_review_off():
    """Разбор переключателя: в силе только строка срока в (сейчас, сейчас + 7 дней] и decision по образцу."""
    for name, ok in _off_cases(_off(os.path.join(tm.LIBDIR, "merge.py"))):
        tm.check(f"core_review_off: {name}", ok)
    for name, sub in OFF_MUTANTS:
        bad = [n for n, ok in _off_cases(_off(os.path.join(tm.LIBDIR, "merge.py"), sub)) if not ok]
        tm.check(f"мутант core_review_off «{name}» убит", bad, name)


# мутант merge.py: (имя, старое, новое, случай → True, если случай прошёл как на настоящем коде)
MUTANTS = (
    ("gate не смотрит переключатель", "    skip = core_review_skip(repo, pr, view) if len(counted) < need else None\n",
     "    skip = None\n", "merge"),
    ("журнал не пишется", "                unreviewed = note_unreviewed(req)\n",
     "                unreviewed = {\"until\": \"\", \"decision\": \"\"}\n", "merge"),
    ("сбой журнала не держит", "                state, why = \"fail\", (f\"ядро без ревью",
     "                _ = \"fail\", (f\"ядро без ревью", "fail"),
    ("вне ядра не снимается (до metis-1461)", "    return \"ok\", off\n",
     "    return (\"ok\", off) if any(window_core(x) for x in pr_files(repo, pr, view) or ()) else None\n", "noncore"),
    ("нет подсказки", "                        + (CORE_REVIEW_HINT if repo in CORE_REVIEW_REPOS else \"\"))\n",
     "                        )\n", "hint"),
)


def _scene(kind):
    if kind == "merge":
        b = box()
        on(b)
        return merged_unreviewed(b)[0]
    if kind == "build":
        b = box(files=BUILD)
        on(b)
        return merged_unreviewed(b)[0]
    if kind == "noncore":
        b = box(files=tm.NONCORE)
        on(b)
        r = b.request()
        return r.returncode == 0 and b.req() is not None
    if kind == "hint":
        b = box()
        r = b.request()
        return r.returncode != 0 and HINT in r.stderr
    b = box()   # fail: logs — симлинк к пальцу
    on(b)
    b.request()
    logs = os.path.join(b.state, "logs")
    real = os.path.join(b.tmp, "logs-real")
    if os.path.isdir(logs) and not os.path.islink(logs):
        shutil.move(logs, real)
    else:
        os.makedirs(real, exist_ok=True)
    os.symlink(real, logs)
    b.run()
    return not b.merges() and not b.approve_lines()


def _mutant_plugins(old, new):
    """Копия plugins/pantheon и plugins/guard (без тестов) с одной подменой в lib/merge.py → папка lib копии."""
    root = os.path.join(mc._ROOT, "mutant-" + os.urandom(4).hex(), "plugins")
    src = os.path.dirname(os.path.dirname(tm.LIBDIR))
    for name in ("pantheon", "guard"):
        shutil.copytree(os.path.join(src, name), os.path.join(root, name),
                        ignore=shutil.ignore_patterns("tests", "__pycache__"))
    p = os.path.join(root, "pantheon", "lib", "merge.py")
    text = open(p, encoding="utf-8").read()
    tm.check(f"мутант ложится: {old.strip()[:50]!r}", text.count(old) == 1, text.count(old))
    with open(p, "w", encoding="utf-8") as fh:
        fh.write(text.replace(old, new, 1))
    return os.path.join(root, "pantheon", "lib")


def test_mutants():
    """Каждая подмена в merge.py ломает свой случай: на настоящем коде он проходит, на мутанте — нет."""
    harness, run_py = mc.HARNESS, mc.RUN_PY
    for name, old, new, kind in MUTANTS:
        mc.HARNESS, mc.RUN_PY = harness, run_py
        tm.check(f"мутант «{name}»: настоящий код — случай проходит", _scene(kind), kind)
        lib = _mutant_plugins(old, new)
        mc.HARNESS, mc.RUN_PY = harness.replace(repr(tm.LIBDIR), repr(lib)), os.path.join(lib, "run.py")
        tm.check(f"мутант «{name}» убит", not _scene(kind), kind)
    mc.HARNESS, mc.RUN_PY = harness, run_py


if __name__ == "__main__":
    sys.path.append(os.path.join(os.path.dirname(os.path.dirname(tm.HERE)), "guard", "tests"))
    from _par import run_cases  # случаи параллельно, каждый в своём fork (metis-0544)
    cases = [(k, v) for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    run_cases(cases, tm.FAILS, lambda name, err: tm.FAILS.append(name))
    n = len(cases)
    bad = len(set(tm.FAILS))
    print(f"\n{'ПРОВАЛ: ' + ', '.join(tm.FAILS) if tm.FAILS else 'все случаи прошли'}")
    print(f"тестов: {n - min(bad, n)} прошло, {min(bad, n)} не прошло")
    sys.stdout.flush()
    os._exit(1 if tm.FAILS else 0)
