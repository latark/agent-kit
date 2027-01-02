#!/usr/bin/env python3
"""Пачки (story) и пульт проектов (metis-0069): attach/detach, сумма оценок в show, release вместо wave, пересечения
областей, заметки проектов со счётчиками и сверка их с задачами в `pantheon check`.

Запуск: python3 -I plugins/pantheon/tests/test_story.py  (код выхода 0 — все прошли)
"""
import os
import re
import subprocess
import sys
import tempfile
import atexit
import shutil
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _py311 import PY311  # CLI pantheon — только на Python 3.11+

_ROOT = tempfile.mkdtemp(prefix="story-root-")
tempfile.tempdir = _ROOT
os.environ["TMPDIR"] = _ROOT
atexit.register(shutil.rmtree, _ROOT, True)

LIB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lib")
CLI = os.path.join(LIB, "pantheon.py")
RUN_PY = os.path.join(os.path.dirname(CLI), "run.py")  # загрузчик, как bin/pantheon: .pyc (metis-0544)
sys.path.insert(0, LIB)
import tasks as T  # noqa: E402

T0 = 1_792_000_000  # 2026-10-15
results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("ok  " if ok else "FAIL") + " " + name + ("" if ok or not detail else f"  [{detail}]"))


DIRS = '''[[direction]]
name = "metis-pantheon"
project = "Пантеон"
mark = "🟪"

[[direction]]
name = "athena-shop"
project = "Магазин"
'''


def make():
    tmp = os.path.realpath(tempfile.mkdtemp(prefix="story-test-"))
    home, state, view = (os.path.join(tmp, x) for x in ("pantheon", "state", "view"))
    for d in ("directions/metis-pantheon/tasks", "directions/athena-shop/tasks", "inbox/tasks"):
        os.makedirs(os.path.join(home, d))
    os.makedirs(view)
    open(os.path.join(home, "schedule.toml"), "w").write('primary_host = "mac-a"\n')
    open(os.path.join(home, "directions.toml"), "w", encoding="utf-8").write(DIRS)
    env = {"PATH": os.environ["PATH"], "HOME": tmp, "PANTHEON_HOME": home, "PANTHEON_STATE": state,
           "PANTHEON_VIEW": view, "PANTHEON_HOST": "mac-a", "PANTHEON_DRYRUN": "1", "PANTHEON_NO_NOTIFY": "1",
           "PANTHEON_FAKE_IDLE": "0"}
    return tmp, home, state, view, env


def run(env, *args, t=T0):
    e = dict(env, PANTHEON_NOW=str(t))
    return subprocess.run([PY311, "-I", RUN_PY, *args], env=e, capture_output=True, text=True, timeout=60)


def new(env, *args, t=T0):
    r = run(env, "task", "new", "--text", "тест", "--direction", "metis-pantheon", *args, t=t)
    assert r.returncode == 0, r.stderr
    return r.stdout.split()[0], r.stdout.split()[1]


def head(home, rel):
    return T.split(open(os.path.join(home, rel), encoding="utf-8").read())[0]


def story_checks(env, home):
    sid, srel = new(env, "--type", "story", "--done-when", "пункт", "--title", "Пачка вечера", "--estimate", "1 % недели",
                    "--night", "2026-10-19")
    check("task new --type story: карточка type story", head(home, srel).get("type") == "story", head(home, srel))
    a, arel = new(env, "--title", "Первая", "--estimate", "0,2 % недели", "--touches", "plugins/pantheon/lib/", "--mode", "self")
    b, brel = new(env, "--title", "Вторая", "--estimate", "0,2 % недели", "--touches",
                  "plugins/pantheon/lib/tasks.py", "--mode", "parallel")
    c, crel = new(env, "--title", "Третья", "--estimate", "0,5 % недели", "--mode", "single")
    for x in (a, b, c):
        r = run(env, "task", "attach", x, sid, t=T0 + 10)
        check(f"attach {x} → пачка", r.returncode == 0 and head(home, arel if x == a else brel if x == b else crel)
              .get("parent") == sid, r.stderr[-200:])
    r = run(env, "task", "show", sid, t=T0 + 20)
    check("show пачки: «сумма 0,9 % из бюджета 1 %» и три задачи", r.returncode == 0 and "сумма 0,9 % из бюджета 1 %"
          in r.stdout and all(x in r.stdout for x in (a, b, c)), r.stdout[-400:])
    check("show пачки: пересечение по области первой и второй", f"{a} и {b}: plugins/pantheon/lib" in r.stdout,
          r.stdout[-300:])
    sjournal = open(os.path.join(home, srel), encoding="utf-8").read()
    check("attach: строка в журнал пачки", f"прикреплена задача {a}" in sjournal)
    r = run(env, "task", "attach", a, sid, t=T0 + 30)
    check("attach в ту же пачку — отказ", r.returncode != 0 and "уже в пачке" in r.stderr, r.stderr[-200:])
    s2, s2rel = new(env, "--type", "story", "--done-when", "пункт", "--title", "Другая пачка")
    r = run(env, "task", "attach", c, s2, t=T0 + 40)
    check("attach в другую пачку: «была в», строка в журнал прежней",
          r.returncode == 0 and f"была в {sid}" in r.stdout and head(home, crel).get("parent") == s2
          and f"задача {c} перенесена в {s2}" in open(os.path.join(home, srel), encoding="utf-8").read(), r.stdout)
    r = run(env, "task", "show", sid, t=T0 + 50)
    check("после переноса сумма пачки 0,4 %", "сумма 0,4 % из бюджета 1 %" in r.stdout, r.stdout[-300:])
    r = run(env, "task", "attach", a, c, t=T0 + 55)
    check("attach к задаче, а не к пачке — отказ", r.returncode != 0 and "не пачка" in r.stderr, r.stderr[-200:])
    r = run(env, "task", "detach", c, t=T0 + 60)
    check("detach: parent снят, строка в журнал пачки", r.returncode == 0 and "parent" not in head(home, crel)
          and f"откреплена задача {c}" in open(os.path.join(home, s2rel), encoding="utf-8").read(), r.stderr[-200:])
    r = run(env, "task", "detach", c, t=T0 + 70)
    check("detach задачи вне пачки — понятная ошибка", r.returncode != 0 and "откреплять нечего" in r.stderr,
          r.stderr[-200:])
    return sid, a, b, c


def unit_checks():
    check("pct и pct_text: «0,5 % недели» → 0.5, 0.9 → «0,9 %»",
          T.pct("0,5 % недели") == 0.5 and T.pct("нет") is None and T.pct_text(0.9) == "0,9 %"
          and T.pct_text(1.0) == "1 %")
    for src, want in (("17 ч ≈ 15 % доли проектов", 15.0), ("≈ 20 ч ≈ 18 %", 18.0), ("0,5 % недели", 0.5), ("~1 %", 1.0),
                      ("0.5%", 0.5), ("1\u00a0%", 1.0), ("≈ 45 ч к бете, ≈ 15 ч после", None),
                      ("считается в reports/backlog-review-2026-10-26.md", None), ("", None), (None, None)):
        check(f"0654 pct({src!r}) → {want}", T.pct(src) == want, T.pct(src))
    for est, label in (("считается в reports/backlog-review-2026-10-26.md", "без %"), (None, "пусто")):
        tk = {"s-1": ("", {"type": "story", "id": "s-1", "title": "П", "status": "todo", "estimate": est}, ""),
              "t-1": ("", {"type": "task", "id": "t-1", "title": "З", "status": "todo", "parent": "s-1", "estimate": "2 % недели"}, "")}
        cd, bd = T.render_story_card(tk["s-1"][1], "", "x.md", T0, tk)
        check(f"0654 пачка {label}: «бюджет не задан», без ⚠, Бюджет пуст",
              "бюджет не задан" in bd and "⚠" not in bd and "⚠" not in cd["Сумма оценок"] and cd["Бюджет"] is None
              and "бюджет не задан" in T.story_text("s-1", tk) and "больше бюджета" not in T.story_text("s-1", tk), bd)
    tk["s-1"][1]["estimate"] = "1 % недели"
    cd, bd = T.render_story_card(tk["s-1"][1], "", "x.md", T0, tk)
    check("0654 бюджет 1 % при сумме 2 % — ⚠ и бюджет на месте", "⚠" in bd and cd["Бюджет"] == "1 % недели", bd)
    check("paths_cross: вложенные и та же — да, соседние и префикс имени — нет",
          T.paths_cross("plugins/pantheon/", "plugins/pantheon/lib/watch.py") and T.paths_cross("./a/b", "a/b/")
          and not T.paths_cross("plugins/pan", "plugins/pantheon") and not T.paths_cross("a/x", "a/y")
          and not T.paths_cross("", "a"))
    tasks = {i: ("", {"type": "task", "status": st, "touches": tc}, "") for i, st, tc in (
        ("t-1", "todo", ["a/b"]), ("t-2", "doing", ["a/b/c.py"]), ("t-3", "done", ["a"]), ("t-4", "todo", ["z"]),
        ("t-5", "todo", []))}
    check("crossings: только живые задачи с пересекающимися областями",
          T.crossings(tasks) == {"t-1": ["t-2"], "t-2": ["t-1"]}, T.crossings(tasks))
    # --- metis-0248, шаг 2: plan_batch и отказ --depends-on
    def mk(rows):
        return {i: ("", dict({"type": "task", "status": "todo", "updated": "2026-10-23T12:00:00"}, **h), "")
                for i, h in rows.items()}
    now = T.ts_of("2026-10-23T13:00:00")
    pl = T.plan_batch(mk({"a": {"depends_on": ["b"]}, "b": {}}), ["a", "b"], now)
    check("0248 plan: A зависит от B, отметки A, B → B, A", pl["go"] == ["b", "a"], pl)
    pl = T.plan_batch(mk({"a": {}, "b": {}, "c": {"depends_on": ["a"]}}), ["c", "b", "a"], now)
    check("0248 plan: при равенстве — отметки, зависимость раньше", pl["go"] == ["b", "a", "c"], pl)
    pl = T.plan_batch(mk({"a": {"depends_on": ["b"]}, "b": {"depends_on": ["a"]}, "c": {"depends_on": ["a"]}, "d": {}}),
                      ["a", "b", "c", "d"], now)
    check("0248 plan: цикл и зависящий от него — cycle, остальное идёт", set(pl["cycle"]) == {"a", "b", "c"}
          and pl["go"] == ["d"], pl)
    pl = T.plan_batch(mk({"a": {"depends_on": ["b"]}, "b": {"status": "waiting"}}), ["a"], now)
    check("0248 plan: предшественник waiting → stuck", pl["stuck"] == {"a": "b"} and not pl["go"], pl)
    pl = T.plan_batch(mk({"a": {"depends_on": ["b"]}, "b": {"status": "dropped"}}), ["a"], now)
    check("0248 plan: предшественник dropped → stuck", pl["stuck"] == {"a": "b"}, pl)
    pl = T.plan_batch(mk({"a": {"depends_on": ["b"]}, "b": {"status": "doing", "updated": "2026-10-22T12:00:00"}}), ["a"], now)
    check("0248 plan: без изменений > 24 ч вне пачки → stuck", pl["stuck"] == {"a": "b"}, pl)
    pl = T.plan_batch(mk({"a": {"depends_on": ["b"]}, "b": {"status": "doing"}}), ["a"], now)
    check("0248 plan: свежий предшественник вне пачки → wait, не stuck", pl["wait"] == {"a": "ждёт b"} and not pl["stuck"], pl)
    pl = T.plan_batch(mk({"a": {"depends_on": ["b"]}, "b": {"updated": "2026-10-01T12:00:00"}}), ["a", "b"], now)
    check("0248 plan: давняя todo в той же пачке — не зависшая", pl["go"] == ["b", "a"], pl)
    pl = T.plan_batch(mk({"a": {"depends_on": ["b"]}, "b": {"updated": "2026-10-01T12:00:00", "touches": ["x"]},
                          "o": {"status": "doing", "touches": ["x"]}}), ["a", "b"], now, busy={"o": "d2"})
    check("0248 plan: давняя b в пачке, но сама ждёт файлы → a ждёт, не зависший", "b" in pl["wait"] and "a" in pl["wait"]
          and not pl["stuck"], pl)
    pl = T.plan_batch(mk({"a": {"depends_on": ["b"]}, "b": {"status": "done"}}), ["a"], now)
    check("0248 plan: закрытый предшественник не мешает", pl["go"] == ["a"], pl)
    pl = T.plan_batch(mk({"a": {"touches": ["x/y.py"]}, "o": {"status": "doing", "touches": ["x"]}}), ["a"], now, busy={"o": "d2"})
    check("0248 plan: общий touches с идущей у другого → wait", "a" in pl["wait"] and not pl["go"], pl)
    pl = T.plan_batch(mk({"a": {}, "o": {"status": "doing"}}), ["a"], now, busy={"o": "d2"})
    check("0248 plan: пустой touches соседа другого направления не глушит", pl["go"] == ["a"] and not pl["wait"], pl)
    pl = T.plan_batch(mk({"a": {"touches": ["x"]}, "o": {"status": "doing", "touches": ["z"]}}), ["a"], now, busy={"o": "d2"})
    check("0248 plan: разные области → идёт", pl["go"] == ["a"], pl)
    busy3 = {f"o{n}": f"d{n}" for n in range(3)}
    pl = T.plan_batch(mk(dict({"a": {"touches": ["x"]}}, **{k: {"status": "doing", "touches": [k]} for k in busy3})),
                      ["a"], now, busy=busy3)
    check("0248 plan: потолок 3 исполнителей", "a" in pl["wait"] and not pl["go"], pl)
    base = mk({"a": {}, "b": {"depends_on": ["a"]}})
    for deps, why in ((["zz"], "нет задачи"), (["a", "zz"], "нет задачи")):
        try:
            T.check_depends(base, "a", deps)
            check(f"0248 check_depends {deps} отказ", False)
        except ValueError as ex:
            check(f"0248 check_depends {deps} отказ: {why}", why in str(ex), str(ex))
    try:
        T.check_depends(base, "a", ["b"])
        check("0248 check_depends: цикл a→b→a отказ", False)
    except ValueError as ex:
        check("0248 check_depends: цикл a→b→a отказ", "цикл" in str(ex), str(ex))
    try:
        T.check_depends(base, "a", ["a"])
        check("0248 check_depends: сама на себя отказ", False)
    except ValueError:
        check("0248 check_depends: сама на себя отказ", True)
    # п.2 ревью: новый цикл виден, даже если обход раньше упирается в старый (probe3)
    old = mk({"x": {}, "x2": {"depends_on": ["x"]}, "p": {"depends_on": ["q"]}, "q": {"depends_on": ["p"]}})
    for deps in (["p", "x2"], ["x2", "p"]):
        try:
            T.check_depends(old, "x", deps)
            check(f"0248 check_depends {deps} при старом цикле: отказ", False)
        except ValueError as ex:
            check(f"0248 check_depends {deps} при старом цикле: отказ", "цикл" in str(ex) and "x2" in str(ex), str(ex))
    # п.3: зависимость от пачки отклоняется
    try:
        T.check_depends(mk({"s": {"type": "story"}, "a": {}}), "a", ["s"])
        check("0248 check_depends: зависимость от пачки отказ", False)
    except ValueError as ex:
        check("0248 check_depends: зависимость от пачки отказ", "пачка" in str(ex), str(ex))
    check("0248 check_depends: верная зависимость принята", T.check_depends(base, "b", ["a"]) is None)
    wt = {i: ("", {"type": "task", "status": "waiting", "waiting_on": w, "direction": "d"}, "") for i, w in (
        ("w-1", "human"), ("w-2", "agent"), ("w-3", "dependency"))}
    cnt = T.project_counts(wt, T0, {"d"})
    check("project_counts: «Ждёт вас» — только waiting_on = human, ждущие не человека не считаются",
          cnt["Ждёт вас"] == 1 and cnt["Открыто"] == 3, cnt)
    base = {"type": "task", "id": "metis-0001", "title": "x", "status": "todo", "project": "p", "direction": "p",
            "owner": "p", "created": "2026-10-17", "updated": "2026-10-17T10:00", "schema_version": T.SCHEMA_VERSION}
    text = T.join(dict(base, wave=3), "\n# x\n")
    h = T.split(text)[0]
    check("прежний ключ wave в файле читается как release", h.get("release") in (3, "3")
          and "wave" not in h, h)


def pult_checks(env, home, view, sid):
    board = os.path.join(view, "Доска")
    # просроченная задача и вопрос к владельцу в «Магазине»
    r = run(env, "task", "new", "--text", "тест", "--direction", "athena-shop", "--title", "Просрочка", "--due", "2026-10-01", t=T0)
    shop_tid = r.stdout.split()[0]
    r = run(env, "task", "new", "--text", "тест", "--direction", "athena-shop", "--title", "Вопрос", t=T0)
    q_tid = r.stdout.split()[0]
    r = run(env, "task", "set", q_tid, "status=waiting", "waiting_on=human", t=T0 + 5)
    check("задача ждёт владельца", r.returncode == 0, r.stderr[-300:])
    r = run(env, "board", t=T0 + 100)
    check("board: прошёл", r.returncode == 0, r.stderr[-400:])
    check("board: Пульт.base записан", os.path.isfile(os.path.join(board, "Пульт.base")))
    pn, sn = os.path.join(board, "Проекты", "Пантеон.md"), os.path.join(board, "Проекты", "Магазин.md")
    check("board: заметки проектов в Доска/Проекты/", os.path.isfile(pn) and os.path.isfile(sn),
          os.listdir(board))
    hp = T.split(open(pn, encoding="utf-8").read())[0] if os.path.isfile(pn) else {}
    hs = T.split(open(sn, encoding="utf-8").read())[0] if os.path.isfile(sn) else {}
    check("заметка «Пантеон»: Тип проект, 3 открытых, пачек 2, пересечений 2",
          hp.get("Тип") == "проект" and hp.get("Открыто") == 3 and hp.get("Пачек") == 2
          and hp.get("Пересечений") == 2, hp)
    check("заметка «Магазин»: просрочено 1, ждёт вас 1 — здоровье 🔴",
          hs.get("Просрочено") == 1 and hs.get("Ждёт вас") == 1 and str(hs.get("Здоровье", "")).startswith("🔴"), hs)
    story_card = next((f for f in os.listdir(board) if f.startswith(sid)), None)
    sc = T.split(open(os.path.join(board, story_card), encoding="utf-8").read()) if story_card else ({}, "")
    check("карточка пачки: Тип пачка, ссылка на пульт проекта, сумма оценок и «## Состав»",
          sc[0].get("Тип") == "пачка" and "Проекты/Пантеон" in str(sc[0].get("Пульт")) and sc[0].get("Сумма оценок")
          == "0,4 %" and "## Состав" in sc[1], sc[0])
    r = run(env, "check", t=T0 + 110)
    check("check: свежие счётчики пульта — ок (код 0)", r.returncode == 0 and "ОШИБКА" not in r.stdout,
          r.stdout[-400:] + r.stderr[-200:])
    # задача поменялась, счётчики те же — тик обновляет время заметки, сверка не выпадает
    run(env, "task", "set", shop_tid, "next=дальше", t=T0 + 120)
    run(env, "board", t=T0 + 130)
    newest = max(os.path.getmtime(os.path.join(dp, f)) for dp, _, fs in os.walk(os.path.join(home, "directions"))
                 for f in fs)
    check("тик: счётчики не изменились — время заметки не старше задач", os.path.getmtime(sn) >= newest)
    # подделка счётчика (вторая копия данных разошлась с задачами) — ошибка
    text = open(sn, encoding="utf-8").read()
    open(sn, "w", encoding="utf-8").write(re.sub(r"^Открыто: \d+$", "Открыто: 7", text, flags=re.M))
    r = run(env, "check", t=T0 + 140)
    check("check: счётчик заметки расходится с задачами — ОШИБКА и код 1",
          r.returncode == 1 and "ОШИБКА · Доска/Проекты/Магазин.md: счётчик «Открыто» 7, по задачам 2" in r.stdout,
          r.stdout[-400:])
    r = run(env, "check", "--quiet", t=T0 + 150)
    check("check --quiet (тик): расхождение — тревога, код 0", r.returncode == 0, r.stderr[-200:])
    run(env, "board", t=T0 + 200)
    r = run(env, "check", t=T0 + 210)
    check("тик перерисовал заметку — check снова 0", r.returncode == 0 and "ОШИБКА" not in r.stdout, r.stdout[-300:])
    # чужой файл в Проекты/ не сверяется и не перезаписывается
    alien = os.path.join(board, "Проекты", "Мои мысли.md")
    open(alien, "w", encoding="utf-8").write("---\nОткрыто: 99\n---\nсвоё\n")
    r = run(env, "check", t=T0 + 220)
    check("чужая заметка без «Тип: проект» в Проекты/ — не ошибка", r.returncode == 0, r.stdout[-300:])


def depends_cli_checks(env, home):
    """metis-0248, поправка 1: --depends-on с несуществующим id или циклом отклоняется при записи."""
    ok_id, _ = new(env, "--title", "предшественник")
    r = run(env, "task", "new", "--text", "тест", "--direction", "metis-pantheon", "--title", "x", "--depends-on", "metis-9999")
    check("0248 task new --depends-on несуществующий id → отказ, код не 0", r.returncode != 0 and "нет задачи" in r.stderr, r.stderr)
    r = run(env, "task", "new", "--text", "тест", "--direction", "metis-pantheon", "--title", "зависимая", "--depends-on", ok_id)
    check("0248 task new --depends-on существующий → принят", r.returncode == 0, r.stderr)
    dep = r.stdout.split()[0]
    r = run(env, "task", "set", ok_id, f"depends_on={dep}")
    check("0248 task set depends_on замыкает цикл → отказ, код не 0", r.returncode != 0 and "цикл" in r.stderr, r.stderr)
    r = run(env, "task", "set", ok_id, "depends_on=metis-9999")
    check("0248 task set depends_on несуществующий → отказ", r.returncode != 0 and "нет задачи" in r.stderr, r.stderr)
    r = run(env, "task", "set", dep, "depends_on=")
    check("0248 task set depends_on= (очистка) принято", r.returncode == 0, r.stderr)


def pack_due_checks(env, home):
    """metis-0756: срок задачи в пачке."""
    pk = lambda **kw: ("", dict({"type": "story", "created": "2026-10-10", "due": "2026-10-30"}, **kw), "")
    tk = lambda **kw: ("", dict({"type": "task", "status": "todo", "parent": "s"}, **kw), "")
    W = T._packdue.window
    check("0756 окно пачки: раннее из start и night, без них — created; конец — due",
          W("s", {"s": pk(start="2026-10-20", night="2026-10-18")}) == ("2026-10-18", "2026-10-30")
          and W("s", {"s": pk()}) == ("2026-10-10", "2026-10-30") and W("s", {"s": pk(due=None)}) is None
          and W("t", {"t": tk()}) is None and W(None, {}) is None)
    d = {"s": pk(), "old": tk(due="2026-10-01"), "none": tk(), "in": tk(due="2026-10-12"),
         "late": tk(due="2026-11-20"), "closed": tk(due="2026-10-01", status="done")}
    got = {i: T._packdue.inherited(d[i][1], d) for i in ("old", "none", "in", "late")}
    check("0756 due пачки берут задача без срока и со сроком раньше начала пачки",
          got == {"old": "2026-10-30", "none": "2026-10-30", "in": None, "late": None}, got)
    moved = {"s": pk(), "a": tk(due="2026-10-01", parent=None)}
    ch, note = T._packdue.on_set(moved, "a", {"parent": "s"}, "прикреплена")
    check("0756 on_set: прикрепление меняет due и пишет прежний в note",
          ch == {"parent": "s", "due": "2026-10-30"} and "был 2026-10-01" in note, (ch, note))
    check("0756 on_set: названный due, та же пачка и правка без parent — без подмены",
          T._packdue.on_set(moved, "a", {"parent": "s", "due": "2026-10-02"}, None)[0]["due"] == "2026-10-02"
          and T._packdue.on_set(d, "old", {"parent": "s"}, None) == ({"parent": "s"}, None)
          and T._packdue.on_set(d, "old", {"title": "x"}, None) == ({"title": "x"}, None))
    ids = [i for i, _ in T._packdue.warnings(d)]
    check("0756 предупреждение: открытая задача раньше начала или позже конца пачки", ids == ["late", "old"], ids)
    after = T.due_ts("2026-10-20")
    check("0756 просрочка задачи со сроком раньше пачки считается по сроку пачки",
          T.overdue(d["old"][1], after) and not T.overdue(d["old"][1], after, d)
          and T.overdue(d["old"][1], T.due_ts("2026-10-31"), d) and T.overdue(d["late"][1], T.due_ts("2026-11-21"), d))
    one = {"s": pk(title="П", direction="x"), "old": tk(due="2026-10-01", title="З", direction="x", id="old")}
    check("0756 счётчик «Просрочено» и раздел сводки — по сроку пачки",
          T.project_counts(one, after, {"x"})["Просрочено"] == 0
          and T.project_counts(one, T.due_ts("2026-10-31"), {"x"})["Просрочено"] == 1
          and "срок 2026-10-30" in str(T._summary(one, T.due_ts("2026-10-31")))
          and "срок 2026-10-01" not in str(T._summary(one, after)))
    card, _ = T.render_card(one["old"][1], "", "x.md", after, ctx=T.card_ctx("old", one["old"][1], one, {}, {}, after))
    check("0756 «Внимание» карточки: не «просрочено» до срока пачки",
          "просрочено" not in (card["Внимание"] or []), card["Внимание"])
    check("0756 card_ctx отдаёт срок пачки для «Внимания»",
          T.card_ctx("old", d["old"][1], d, {}, {})["due"] == "2026-10-30")

    sid, _ = new(env, "--type", "story", "--done-when", "пункт", "--title", "Пачка со сроком", "--due", "2026-10-30")
    a, arel = new(env, "--title", "Старый срок", "--due", "2026-10-01", "--mode", "self")
    r = run(env, "task", "attach", a, sid)
    check("0756 task attach: due задачи — из пачки", r.returncode == 0 and head(home, arel).get("due") == "2026-10-30",
          r.stderr + str(head(home, arel)))
    b, brel = new(env, "--title", "Без срока", "--parent", sid, "--mode", "self")
    check("0756 task new --parent: без --due срок пачки", head(home, brel).get("due") == "2026-10-30", head(home, brel))
    r = run(env, "task", "set", a, "due=2026-10-20")
    b2 = run(env, "task", "set", b, "due=2026-11-20")
    out = run(env, "check").stdout
    check("0756 check: due вне срока пачки — предупреждение только на задаче вне окна",
          r.returncode == 0 and b2.returncode == 0 and f"{b}: due задачи вне срока её пачки" in out
          and f"{a}: due задачи вне срока" not in out, out)
    t = T.due_ts("2026-10-25")
    out = run(env, "board", t=int(t)).stdout
    check("0756 доска: срок задачи прошёл, срок пачки нет — тревоги «просрочена» нет", a not in "".join(
        ln for ln in out.splitlines() if "просрочен" in ln), out)
    out = run(env, "board", t=int(T.due_ts("2026-10-31"))).stdout
    check("0756 доска: после срока пачки — «просрочена» со сроком пачки",
          any("просрочены задачи (2)" in ln and all(f"{x} (срок 2026-10-30)" in ln for x in (sid, a))
              and b not in ln for ln in out.splitlines()), out)
    late = [new(env, "--title", f"Долг {i}", "--due", "2026-10-02")[0] for i in (1, 2)]
    out = run(env, "board", t=int(T.due_ts("2026-10-31")) + 60).stdout
    got = [ln for ln in out.splitlines() if "просрочен" in ln and any(x in ln for x in late)]
    check("1025 доска: новые просрочки прохода — одной строкой",
          len(got) == 1 and "просрочены задачи (2)" in got[0] and all(x in got[0] for x in late), out)


def broken_overdue_checks():
    """metis-1025: битое state["overdue"] не роняет проход доски — просрочка пишется."""
    for bad in ("мусор", [1], 5):
        state, got = {"overdue": bad}, []
        T._packdue.tell_overdue({"x-1": "2026-10-01"}, state, {"x-1": ("", {"title": "т"}, "")},
                                lambda *a, got=got: got.append(a), True)
        check(f"1025 просрочки: битая отметка {bad!r}", len(got) == 1 and state["overdue"] == {"x-1": "2026-10-01"},
              (got, state))


def long_overdue_checks():
    """metis-1737: длинная сводка просрочек не режется снимком молча — 300 знаков с пометкой журнала и число скрытых."""
    for n in (2, 40):
        late, got = {f"metis-{1000 + i}": "2026-10-01" for i in range(n)}, []
        T._packdue.tell_overdue(late, {}, {}, lambda *a, got=got: got.append(a), True)
        line = got[0][2]
        named = [tid for tid in late if tid in line]
        hidden = re.search(r" и ещё (\d+) — на доске$", line)
        check(f"1737 просрочки: {n} задач — строка в 300 знаков, названные и скрытые в сумме все",
              len("журнал: " + line) <= 300 and f"({n})" in line and named
              and len(named) + (int(hidden.group(1)) if hidden else 0) == n and bool(hidden) == (n == 40), line)


def main():
    unit_checks()
    broken_overdue_checks()
    long_overdue_checks()
    tmp, home, state, view, env = make()
    sid, a, b, c = story_checks(env, home)
    pult_checks(env, home, view, sid)
    depends_cli_checks(env, home)
    pack_due_checks(env, home)
    print(f"\n{sum(results)} из {len(results)} прошли")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
