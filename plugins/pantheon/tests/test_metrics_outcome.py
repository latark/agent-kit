#!/usr/bin/env python3
"""Показатели metis-0112 в своде недели: исходы задач, ревью argus, цена обвязки, расход простоя.

Всё — во временной папке: строки учёта, журналы и транскрипты поддельные. Каждый показатель проверяется дважды: числом
на известных данных и «нет данных» без источника.

Запуск: python3 -I plugins/pantheon/tests/test_metrics_outcome.py  (код выхода 0 — все прошли)
"""
import atexit
import importlib.util
import json
import os
import shutil
import sys
import tempfile
from datetime import datetime

PLUGIN = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location("metrics_under_test", os.path.join(PLUGIN, "lib", "metrics.py"))
M = importlib.util.module_from_spec(spec)
spec.loader.exec_module(M)

results = []
T = datetime(2026, 10, 21, 15, 0).timestamp()  # среда; неделя 2026-W43 началась 19.10


def check(name, ok, got=None):
    results.append(bool(ok))
    print(("ok  " if ok else "FAIL") + " " + name + ("" if ok or got is None else f" — получено {got!r}"))


def put(root, name, records):
    path = os.path.join(root, name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.writelines(json.dumps(r, ensure_ascii=False) + "\n" for r in records)
    os.utime(path, (T, T))  # отбор транскриптов — по времени файла, а «сейчас» в тесте своё


def world():
    tmp = os.path.realpath(tempfile.mkdtemp(prefix="metrics-outcome-"))
    atexit.register(shutil.rmtree, tmp, True)
    return tmp, M.Ctx(os.path.join(tmp, "pantheon"), os.path.join(tmp, "state"), tmp, T)


def lines(ctx, tasks=None, **kw):
    """Строки «- название: значение» свода → {название: значение}."""
    md = M.week_md(M.weekly(ctx, tasks or {}, **kw), ctx.t)
    return dict(x[2:].split(": ", 1) for x in md.split("\n") if x.startswith("- ") and ": " in x)


def outcomes():
    tmp, ctx = world()
    names = ("Без вмешательства владельца", "Причины эскалаций (задач)", "Попыток на задачу", "Цена принятой задачи")
    got = lines(ctx)
    check("исходы: задач нет — «нет данных» у всех четырёх", [got.get(n) for n in names] == ["нет данных"] * 4, got)

    def row(n, closed="2026-10-20T12:00:00", **kw):
        return {"id": f"x-000{n}", "status": "done", "closed": closed[:10], "closed_at": closed, "argus_last": "принять",
                "argus_rounds": 1, "tokens_total": 1000, "usd": 1.0, **kw}

    put(tmp, "pantheon/metrics/tasks.jsonl", [
        row(1), row(2, usd=3.0, argus_rounds=4, owner_answers=2, owner_notes=1),
        row(3, usd=8.0, argus_rounds=1, owner_moves=1, owner_returns=1), row(4, tokens_total=0, usd=0, argus_rounds=0),
        row(5, argus_last="вернуть", usd=500.0, owner_notes=1),       # не принята
        row(6, closed="2026-10-10T12:00:00", usd=900.0, argus_rounds=9)])  # другая неделя
    got = lines(ctx)
    check("исходы: журнала владельца нет — вмешательства «нет данных», а не 100 %",
          [got[n] for n in names[:2]] == ["нет данных"] * 2, got)
    put(tmp, "state/owner-log/board.jsonl", [{"kind": "move", "id": "x-0002", "question": "Опубликовать страницу?"}])
    got = lines(ctx)
    check("исходы: доля без владельца — 2 из 4 принятых", got[names[0]] == "50% (2 из 4 принятых)", got[names[0]])
    want = "ответ на вопрос — 1, заметка — 1, перенос карточки — 1, из них возврат назад — 1; темы ответов"
    check("исходы: доля — только по доске, чат и Touch ID названы как «нет данных»",
          "слова владельца в чате и Touch ID по задачам — нет данных" in M.week_md(M.weekly(ctx, {}), T))
    check("исходы: причины по видам, темы без журнала ответов — «нет данных»", got[names[1]] == want + ": нет данных",
          got[names[1]])
    ctx.acts, ctx.to_owner = lambda: {"x-0002": [T - 3600]}, lambda text, who: False
    got = lines(ctx)
    check("исходы: тема ответа — по тексту вопроса", got[names[1]] == want + " недели: «необратимое» — 1", got[names[1]])
    check("исходы: попытки — среднее, наибольшее и у скольких известно",
          got[names[2]] == "в среднем 2.0, больше всего 4 (x-0002); известно у 3 из 4", got[names[2]])
    check("исходы: цена — среднее и медиана по задачам с расходом",
          got[names[3]].startswith("в среднем ≈ $4.00, медиана $3.00; расход найден у 3 из 4"), got[names[3]])


def gate():
    tmp, ctx = world()
    clean, away, seq = "Подозрительно чисто", "Отклонённые замечания", [0]

    def v(kind, days, repo="o/a", sha=None, who="argus-1", agent="argus"):
        """Вердикт days дней назад; без sha — свой head."""
        seq[0] += 1
        return {"kind": kind, "repo": [repo], "pr": 7, "sha": sha or f"s{seq[0]}", "time": M.iso(T - days * 86400),
                "by": {"agent_type": agent, "agent_id": who}}

    def got(records):
        put(tmp, "state/merge-gate/records.jsonl", records)
        return lines(ctx)

    out = lines(ctx)
    check("ревью: реестра нет — «нет данных» у вердиктов, чистоты и отклонённых",
          [out.get(k) for k in ("Вердикты", clean, away)] == ["нет данных"] * 3, out)
    none = "таких репозиториев нет"
    run = lambda n, last=0.0, first=8.0, **kw: [v("accept", first - (first - last) * i / (n - 1), **kw) for i in range(n)]
    out = got([v("reject", 9)] + run(10))
    check("ревью: 9 дней без «вернуть», 10 «принять» — подозрительно чисто",
          out[clean] == "o/a — 9 дн. без «вернуть», «принять» подряд: 10", out[clean])
    check("ревью: «вернуть» не было вовсе — счёт от первого вердикта", got(run(10))[clean].startswith("o/a — 8 дн."))
    check("ревью: девять «принять» — мало ревью, строки нет", got([v("reject", 9)] + run(9))[clean] == none)
    check("ревью: ровно 7 дней — порог не пройден", got([v("reject", 7)] + run(10, first=6))[clean] == none)
    check("ревью: свежее «вернуть» обрывает серию", got(run(12, last=0.5) + [v("reject", 0)])[clean] == none)
    check("ревью: «вернуть» другого репозитория серию не обрывает",
          got(run(10) + [v("reject", 0, repo="o/b")])[clean].startswith("o/a — "))
    check("ревью: «вернуть» не от argus серию не обрывает",
          got(run(10) + [v("reject", 0, agent="talos")])[clean].startswith("o/a — "))
    check("ревью: репозиторий без ревью больше недели — не чисто, а заброшен",
          got(run(12, last=8, first=30))[clean] == none)
    out = got([v("reject", 1, sha="h1"), v("accept", 0.5, sha="h1"),                 # снято
               v("reject", 1, sha="h2"), v("accept", 0.5, sha="h2", who="argus-2"),  # принял другой argus
               v("reject", 1, sha="h3"), v("accept", 0.5, sha="h4"),                 # новая правка
               v("reject", 1, sha="h5", who=""), v("accept", 0.5, sha="h5", who=""),  # argus без id
               v("reject", 12, sha="h6"), v("accept", 11, sha="h6")])                # прошлая неделя
    check("ревью: отклонённое — только снятое тем же argus на том же head этой недели",
          out[away].startswith("снятых «вернуть» на том же head — 1; ") and "нет данных (не записываются)" in out[away], out)
    check("ревью: вердикты недели", out["Вердикты"] == "«принять» — 4, «вернуть» — 4", out["Вердикты"])


SEQ = [0]


def msg(at, usd=1.0, cwd="/w/core", model="sonnet-5-5", **kw):
    """Сообщение модели в минуту at: sonnet-5-5 — 10 $ за 1M вывода."""
    SEQ[0] += 1
    return {"type": "assistant", "timestamp": M.iso(at), "cwd": cwd, "gitBranch": "main", "requestId": f"r{SEQ[0]}",
            "message": {"id": f"m{SEQ[0]}", "model": f"claude-{model}",
                        "usage": {"input_tokens": 0, "output_tokens": int(usd * 100_000)}}, **kw}


def registry(tmp):
    os.makedirs(os.path.join(tmp, "pantheon"), exist_ok=True)
    with open(os.path.join(tmp, "pantheon", "directions.toml"), "w", encoding="utf-8") as fh:
        for name, folder in ((M.CORE_DIRECTION, "/w/core"), ("athena-shop", "/w/shop"), ("hermes-demo", "/w/demo")):
            fh.write(f'[[direction]]\nname = "{name}"\nfolders = ["{folder}"]\n')


def wrap():
    tmp, ctx = world()
    core, products = f"Цена обвязки ({M.CORE_DIRECTION})", "Продуктовые направления вместе"
    outside = "Вне направлений (окна и папки без направления)"
    log = ".claude/projects/-w/s1.jsonl"
    put(tmp, log, [msg(T - 60)])
    check("обвязка: реестра направлений нет — «нет данных»", any(
        x.startswith("- Цена обвязки: нет данных — реестр") for x in M.week_md(M.weekly(ctx, {}), T).split("\n")))
    registry(tmp)
    put(tmp, log, [msg(T - 9 * 86400, 70.0)])
    got = lines(ctx)
    check("обвязка: сообщений недели нет — «нет данных», а не 0",
          got["Цена обвязки"].startswith("нет данных — сообщений"), got["Цена обвязки"])
    put(tmp, log, [msg(T - 60, 3.0), msg(T - 50, 4.0, cwd="/w/shop"), msg(T - 40, 2.0, cwd="/w/demo/x"),
                   msg(T - 30, 1.0, cwd="/w/none"), msg(T - 5 * 86400, 70.0)])
    got = lines(ctx)
    check("обвязка: ядро против суммы продуктов, «вне направлений» отдельно, прошлая неделя не в счёт",
          [got.get(k) for k in (core, products, outside)] == ["300 тыс. токенов, ≈ $3.00 (30%)",
           "600 тыс. токенов, ≈ $6.00 (60%)", "100 тыс. токенов, ≈ $1.00 (10%)"], got)
    check("обвязка: всё прочитано — оговорки нет", "Число неполное" not in got)
    s = M.weekly(ctx, {})
    s["spend"]["wrap"]["denied"] = 2
    check("обвязка: не открылись транскрипты — «число неполное»",
          "- Число неполное: не открылось транскриптов или папок: 2" in M.week_md(s, T))
    mod = M.lib_mod("metrics_spend.py")
    mod.LIMIT = -1
    late = mod.wrap(M.cost_mod(), ctx, {}, M.week_start(T), M.CORE_DIRECTION)
    check("обвязка: не уложились в предел — причина вместо чисел", isinstance(late, str) and "не прочитаны" in late, late)
    M.publish(ctx, {})
    with open(os.path.join(tmp, "pantheon", "metrics", "week-2026-W43.md"), encoding="utf-8") as fh:
        text = fh.read()
    check("обвязка: плановый проход транскрипты не читает — в файле недели отсылка к команде",
          mod.SKIPPED in text and core not in text, text[-1500:])


def turn(at, kind, source="system", **origin):
    """Запись user, начинающая ход."""
    SEQ[0] += 1
    return {"type": "user", "uuid": f"u{SEQ[0]}", "timestamp": M.iso(at), "turnOrigin": kind, "promptSource": source,
            "origin": {"kind": kind, **origin}, "message": {"role": "user", "content": "x"}}


def service(at, **kw):
    SEQ[0] += 1
    return {"uuid": f"u{SEQ[0]}", "timestamp": M.iso(at), **kw}


def idle():
    tmp, ctx = world()
    registry(tmp)
    compact, peer, goal, cron = "Сжатие в простое", "Сообщения сессий", "Проверки /goal", "Расписание"
    log = ".claude/projects/-w/s1.jsonl"
    got = lines(ctx)
    check("простой: транскриптов нет — «нет данных» у всех четырёх",
          all(got[k].startswith("нет данных — ") for k in (compact, peer, goal, cron)), got)

    def run(*records):
        put(tmp, log, records)
        return lines(ctx)

    def boundary(at, trigger="auto"):
        return service(at, type="system", subtype="compact_boundary", compactMetadata={"trigger": trigger,
                                                                                         "preTokens": 250_000})

    out = run(msg(T - 9000), boundary(T - 9000 + 1800),  # простой
              msg(T - 6000), boundary(T - 6000 + 299),   # посреди работы
              msg(T - 5000), boundary(T - 5000 + 1800, "manual"),
              msg(T - 9 * 86400), boundary(T - 9 * 86400 + 1800),
              msg(T - 2000), {"type": "user", "timestamp": M.iso(T - 1000), "message": {"content": [
                  {"type": "tool_result", "content": "долгая команда"}]}}, boundary(T - 990))
    check("простой: сжатие — только авто после паузы от 5 минут на этой неделе",
          out[compact].startswith("1 раз, сжато контекста 250 тыс. токенов; $ — нет данных"), out[compact])

    meta = {"type": "user", "timestamp": M.iso(T - 90), "turnOrigin": "peer", "isMeta": True, "message": {"content": "y"}}
    fire = turn(T - 60, "scheduled")
    del fire["origin"]  # так пишет Claude Code
    inside = [{"type": "user", "timestamp": M.iso(T - 95), "message": {"content": "z"}, **kw} for kw in (
        {"isCompactSummary": True}, {"toolUseResult": {"role": "assistant"}})]
    records = [turn(T - 100, "peer"), meta, msg(T - 95, 1.0), *inside, msg(T - 94, 2.0),
               turn(T - 90, "human", "typed"), msg(T - 85, 50.0),
               turn(T - 80, "peer", handback=True), msg(T - 75, 60.0),
               fire, msg(T - 55, 4.0), turn(T - 50, "task_notification"), msg(T - 45, 70.0),
               turn(T - 9 * 86400, "peer"), msg(T - 9 * 86400, 80.0)]
    out = run(*records)
    check("простой: сообщения сессий — ход целиком, без отчётов субагентов и прошлой недели",
          out[peer] == "ходов 1, 300 тыс. токенов, ≈ $3.00", out[peer])
    check("простой: расписание — свой ход, остальное «нет данных»",
          out[cron].startswith("ходов 1, 400 тыс. токенов, ≈ $4.00; запуски") and "нет данных" in out[cron], out[cron])
    put(tmp, ".claude/projects/-w/s2.jsonl", records)
    put(tmp, ".claude/projects/-w/s1/subagents/agent-a.jsonl", [turn(T - 30, "peer"), msg(T - 29, 9.0)])
    check("простой: копия сессии и транскрипт субагента счёта не меняют", lines(ctx)[peer] == out[peer], lines(ctx)[peer])
    put(tmp, ".claude/projects/-w/s2.jsonl", [])  # иначе расход копии войдёт в суммы проверок ниже
    old = {"type": "user", "timestamp": M.iso(T - 20), "message": {"content": "ввод старого формата"}}
    out = run(turn(T - 100, "peer"), msg(T - 90, 1.0), old, msg(T - 10, 5.0))
    check("простой: ввод без turnOrigin кончает ход сообщения сессии",
          out[peer] == "ходов 1, 100 тыс. токенов, ≈ $1.00", out[peer])

    status = lambda at, **kw: service(at, type="attachment", attachment={"type": "goal_status", "met": False, **kw})
    out = run(msg(T - 99), status(T - 90, sentinel=True), status(T - 80), status(T - 70), status(T - 9 * 86400))
    check("простой: /goal — проверки недели без постановки цели", out[goal].startswith("2; $ — нет данных"), out[goal])


outcomes()
gate()
wrap()
idle()
print(f"{sum(results)} из {len(results)} прошли")
sys.exit(0 if all(results) else 1)
