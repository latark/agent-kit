#!/usr/bin/env python3
"""metrics.py (metis-0294): строка учёта при закрытии задачи, свод неделя / с начала, задним числом с пометкой «оценка».

Всё — во временной папке: поддельные транскрипты в HOME/.claude/projects, задачи, журнал шлюза и журнал владельца.
Модуль — напрямую; CLI `pantheon task set … status=done`, `pantheon metrics backfill` и `pantheon board` —
подпроцессом тем же Python (_py311).

Запуск: python3 -I plugins/pantheon/tests/test_metrics.py  (код выхода 0 — все прошли)
"""
import atexit
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN = os.path.dirname(HERE)
sys.path.insert(0, HERE)
from _py311 import PY311  # noqa: E402

CLI = os.path.join(PLUGIN, "lib", "pantheon.py")
RUN_PY = os.path.join(os.path.dirname(CLI), "run.py")  # загрузчик, как bin/pantheon: .pyc (metis-0544)
spec = importlib.util.spec_from_file_location("metrics_under_test", os.path.join(PLUGIN, "lib", "metrics.py"))
M = importlib.util.module_from_spec(spec)
spec.loader.exec_module(M)

results = []


def ai(*a):
    """argus_info без поля last: эти проверки сравнивают rounds/first_pass/rejects, last — в своих тестах."""
    return {k: v for k, v in M.argus_info(*a).items() if k != "last"}


def check(name, ok, got=None):
    results.append(bool(ok))
    print(("ok  " if ok else "FAIL") + " " + name + ("" if ok or got is None else f" — получено {got!r}"))


T0 = datetime(2026, 10, 19, 15, 0).timestamp()  # понедельник: неделя 2026-W43 начинается в этот день
KIT, OTHER = "latark/agent-kit", "latark/other-app"
REPOS = {"metis-pantheon": [KIT], "hermes-demo": [OTHER]}  # [merge_repos] policy.toml: «PR #N» в журнале metis — PR agent-kit
SECRET = "текст-поручения-не-сохранять"
SEQ = [0]


def req(model, out_tokens, effort=None, branch=None, cwd=None, rid=None):
    """Запись assistant. Вывод: opus-5-5 — 20 $ за 1M (100000 = 2 $), sonnet-5-5 — 10 $ за 1M (100000 = 1 $)."""
    SEQ[0] += 1
    d = {"type": "assistant", "requestId": rid or f"r{SEQ[0]}", "cwd": cwd or "/w/main", "gitBranch": branch or "main",
         "message": {"id": f"m{SEQ[0]}", "model": f"claude-{model}", "usage": {"input_tokens": 0,
                                                                              "output_tokens": out_tokens}}}
    if effort:
        d["effort"] = effort
    return d


def prompt(text):
    return {"type": "user", "message": {"role": "user", "content": text}}


def write_jsonl(path, records):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        for r in records:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")


def sub(proj, sid, name, agent_type, records):
    p = os.path.join(proj, sid, "subagents", f"agent-{name}.jsonl")
    write_jsonl(p, records)
    if agent_type:
        with open(p[:-len(".jsonl")] + ".meta.json", "w") as fh:
            json.dump({"agentType": agent_type}, fh)


def task_text(head, body):
    lines = ["---"] + [f"{k}: {json.dumps(v, ensure_ascii=False) if isinstance(v, str) and ' ' in v else v}"
                       for k, v in head.items()] + ["---", "", body]
    return "\n".join(lines) + "\n"


def setup():
    tmp = os.path.realpath(tempfile.mkdtemp(prefix="metrics-test-"))
    atexit.register(shutil.rmtree, tmp, True)
    pantheon, state, view = (os.path.join(tmp, x) for x in ("pantheon", "state", "view"))
    proj = os.path.join(tmp, ".claude", "projects", "-w")
    # основная сессия metis: запись в ветке metis-0903-fix — 1 $ на 0903; запись, где id только в тексте, — не в счёт
    write_jsonl(os.path.join(proj, "s1.jsonl"), [
        {"type": "agent-setting", "agentSetting": "domain-coordinator"},
        prompt("обсуждаем metis-0903 и metis-0901"),
        req("sonnet-5-5", 100_000, "medium", branch="metis-0903-fix", cwd="/w/.claude/worktrees/x"),
        req("sonnet-5-5", 500_000, "medium"),
    ])
    # dev-opus по metis-0901: 2 запроса opus high по 2 $ + повтор того же requestId (не считается дважды) = 4 $
    sub(proj, "s1", "d1", "dev-opus", [prompt(f"Задача: metis-0901 — {SECRET}"),
                                       req("opus-5-5", 100_000, "high", rid="q1"), req("opus-5-5", 100_000, "high"),
                                       req("opus-5-5", 100_000, "high", rid="q1")])
    # argus по metis-0901: 1 $ — рецензент, в исполнители не идёт, считается в review_usd
    sub(proj, "s1", "a1", "argus", [prompt("Ревью PR #77 (metis-0901)"), req("sonnet-5-5", 100_000, "high")])
    # argus по metis-0907, исполнителя в транскриптах нет: argus в исполнители не идёт и тогда
    sub(proj, "s1", "a2", "argus", [prompt("Ревью metis-0907"), req("sonnet-5-5", 100_000, "high")])
    # dev-sonnet на две задачи сразу: 2 $ пополам — по 1 $ на metis-0902 и metis-0903
    sub(proj, "s1", "d2", "dev-sonnet", [prompt("Задачи metis-0902 и metis-0903, ещё zzz-0001 (не задача)"),
                                         req("sonnet-5-5", 200_000, "medium")])
    tasks_dir = os.path.join(pantheon, "directions", "metis-pantheon", "tasks")
    other_dir = os.path.join(pantheon, "directions", "athena-shop", "tasks")
    for d in (tasks_dir, other_dir, os.path.join(pantheon, "inbox", "tasks"), view):
        os.makedirs(d, exist_ok=True)
    with open(os.path.join(pantheon, "schedule.toml"), "w") as fh:
        fh.write('primary_host = "mac-a"\n')

    def head(tid, status, closed=None, updated="2026-10-19T12:00:00", direction="metis-pantheon", **kw):
        h = {"type": "task", "id": tid, "title": f"Задача {tid}", "status": status, "project": direction,
             "direction": direction, "owner": direction, "created": "2026-10-19", "updated": updated,
             "schema_version": 1}
        if closed:
            h["closed"] = closed
        h.update(kw)
        return h

    j = "## Журнал\n\n"
    specs = {
        "metis-0901": (head("metis-0901", "done", "2026-10-19"),
                       j + "- 2026-10-19 10:00 — dev-opus: взял dev-opus до 11:00\n"
                           "- 2026-10-19 11:00 — metis: PR #77 argus вернуть, ещё упомянут #99\n"),
        "metis-0902": (head("metis-0902", "done", "2026-10-19", updated="2026-10-19T14:00:00"),
                       j + "- 2026-10-19 09:00 — агент: создана\n- 2026-10-19 13:00 — metis: PR #78 слит\n"),
        "metis-0903": (head("metis-0903", "done", "2026-10-19"), j + "- 2026-10-19 08:00 — агент: создана\n"),
        "athena-0904": (head("athena-0904", "done", "2026-10-19", direction="athena-shop", executor="codex"),
                        j + "- 2026-10-19 08:00 — агент: создана\n"),
        "metis-0905": (head("metis-0905", "dropped", "2026-10-18", updated="2026-10-18T20:00:00"),
                       j + "- 2026-10-18 10:00 — агент: создана\n"),
        "metis-0906": (head("metis-0906", "doing"), j + "- 2026-10-19 10:00 — dev: взял dev-opus до 11:00\n"),
        "metis-0907": (head("metis-0907", "done", "2026-10-19"),
                       j + "- 2026-10-19 12:30 — metis: revert metis-0901 после слияния — сломал сборку\n"),
        "metis-0908": (head("metis-0908", "done", "2026-10-10", updated="2026-10-10T18:00:00"),
                       j + "- 2026-10-10 10:00 — агент: создана\n"),
    }
    tasks = {}
    for tid, (h, body) in specs.items():
        d = other_dir if h["direction"] == "athena-shop" else tasks_dir
        p = os.path.join(d, tid + ".md")
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(task_text(h, body))
        tasks[tid] = (p, h, body)
    # шлюз: PR 77 — «вернуть» дважды на один SHA (один круг), затем «принять» на новый; PR 78 — «принять» сразу;
    # PR 99 упомянут в журнале 0901 мимоходом — у него один вердикт, кругов 0901 он не сбивает
    # PR 77 другого репозитория — три «вернуть» и «принять»: кругов 0901 они не добавляют (номер тот же, repo чужой)
    gate = [{"kind": "reject", "repo": [KIT], "pr": 77, "sha": "a1", "time": "2026-10-19T10:30:00"},
            {"kind": "reject", "repo": [KIT], "pr": 77, "sha": "a1", "time": "2026-10-19T10:40:00"},
            {"kind": "tests", "repo": [KIT], "pr": 77, "sha": "b2", "time": "2026-10-19T10:50:00"},
            {"kind": "accept", "repo": [KIT], "pr": 77, "sha": "b2", "time": "2026-10-19T11:00:00"},
            {"kind": "accept", "repo": [KIT], "pr": 78, "sha": "c3", "time": "2026-10-19T13:00:00"},
            {"kind": "accept", "repo": [KIT], "pr": 99, "sha": "d4", "time": "2026-10-19T13:00:00"}]
    gate += [{"kind": "reject", "repo": [OTHER], "pr": 77, "sha": x, "time": "2026-10-18T10:00:00"} for x in "xyz"]
    gate += [{"kind": "accept", "repo": [OTHER], "pr": 77, "sha": "w", "time": "2026-10-18T11:00:00"}]
    write_jsonl(os.path.join(state, "merge-gate", "records.jsonl"), gate)
    write_jsonl(os.path.join(state, "owner-log", "board.jsonl"), [
        {"kind": "move", "id": "metis-0901", "src": "На проверке", "dst": "В работе", "time": "2026-10-19T11:10:00"},
        {"kind": "note", "id": "metis-0901", "text": "поправь", "time": "2026-10-19T11:11:00"},
        {"kind": "move", "id": "metis-0902", "src": "Очередь", "dst": "В работе", "time": "2026-10-19T11:12:00"}])
    with open(os.path.join(pantheon, "directions", "metis-pantheon", "review-77.md"), "w", encoding="utf-8") as fh:
        fh.write("# Ревью PR #77 (metis-0901)\n\n**Вердикт: вернуть.**\n")
    return tmp, pantheon, state, view, tasks


def unit():
    tmp, pantheon, state, view, tasks = setup()
    board = os.path.join(view, "Доска")
    ctx = M.Ctx(pantheon, state, tmp, T0, board, REPOS)
    os.makedirs(os.path.join(pantheon, "metrics"))
    with open(os.path.join(pantheon, "metrics", "since"), "w") as fh:
        fh.write("2026-10-19\n")
    rows_path = ctx.rows_path

    r1 = M.record(ctx, tasks, "metis-0901")
    check("закрытие: строка metis-0901 записана", r1 is not None and len(M.read_rows(rows_path)) == 1)
    r1 = r1 or {}
    check("строка учёта хранит итог последнего круга argus_last", r1.get("argus_last") == "принять", r1.get("argus_last"))
    check("исполнитель — роль субагента с наибольшим расходом, не рецензент: dev-opus",
          r1.get("executor") == "dev-opus", r1.get("executor"))
    check("модель и effort исполнителя: opus-5-5, high",
          (r1.get("model"), r1.get("effort")) == ("opus-5-5", "high"), (r1.get("model"), r1.get("effort")))
    check("расход: 4 $ dev-opus (повтор requestId не задвоен) + 1 $ argus = 5 $; argus — в review_usd",
          abs(r1.get("usd", 0) - 5.0) < 1e-6 and abs(r1.get("review_usd", 0) - 1.0) < 1e-6,
          (r1.get("usd"), r1.get("review_usd")))
    check("токены: вывод 300000, по ролям — dev-opus 200000",
          r1.get("tokens", {}).get("output") == 300_000 and r1.get("roles", {}).get("dev-opus", {}).get("tokens")
          == 200_000, (r1.get("tokens"), r1.get("roles")))
    check("запись основной сессии, где id только в тексте, не засчитана (связка — поручение)",
          r1.get("link") == ["поручение"], r1.get("link"))
    check("круги argus: вернуть (повтор на тот же SHA — один круг) → принять = 2, не с первого круга",
          (r1.get("argus_rounds"), r1.get("argus_first_pass"), r1.get("argus_rejects")) == (2, False, 1),
          (r1.get("argus_rounds"), r1.get("argus_first_pass"), r1.get("argus_rejects")))
    check("владелец: перенос назад «На проверке» → «В работе» — возврат; заметка — правка",
          (r1.get("owner_returns"), r1.get("owner_notes"), r1.get("owner_moves")) == (1, 1, 1))
    check("возвратов = «вернуть» argus + переносы владельцем назад = 2", r1.get("returns") == 2, r1.get("returns"))
    check("возврат после слияния: metis-0907 с revert metis-0901", r1.get("post_merge") == ["metis-0907"],
          r1.get("post_merge"))
    check("время: от аренды 10:00 до закрытия 12:00 = 2 ч, источник — claim",
          (r1.get("hours"), r1.get("start_source")) == (2.0, "claim"), (r1.get("hours"), r1.get("start_source")))
    check("закрытие после начала учёта — не оценка", r1.get("estimate") is False)
    raw = open(rows_path, encoding="utf-8").read()
    check("текст поручения и заметки владельца («поправь») в строку учёта не попал",
          SECRET not in raw and "обсуждаем" not in raw and "поправь" not in raw)

    check("повторное закрытие той же задачи строку не дублирует",
          M.record(ctx, tasks, "metis-0901") is None and len(M.read_rows(rows_path)) == 1)
    check("незакрытая задача строку не пишет", M.record(ctx, tasks, "metis-0906") is None)

    asked, orig = [], M.usage_for
    M.usage_for = lambda projects, tids, *a, **k: asked.append(sorted(tids)) or orig(projects, tids, *a, **k)
    try:
        rows = {r["id"]: r for r in M.sync(ctx, tasks)}
        again = M.sync(ctx, tasks)
    finally:
        M.usage_for = orig
    check("плановый проход не читает транскрипты задач, у которых строка уже есть (0901), второй — ничьих",
          asked and all("metis-0901" not in x for x in asked) and len(asked) <= 2, asked)
    check("плановый проход: дописаны закрытые за 3 дня без строки, без 0901 и без давней 0908",
          sorted(rows) == ["athena-0904", "metis-0902", "metis-0903", "metis-0905", "metis-0907"], sorted(rows))
    r2, r3 = rows.get("metis-0902", {}), rows.get("metis-0903", {})
    check("поручение на две задачи: 2 $ пополам — 0902 = 1 $, shared = 2",
          abs(r2.get("usd", 0) - 1.0) < 1e-6 and r2.get("shared") == 2, (r2.get("usd"), r2.get("shared")))
    check("0903: половина поручения 1 $ + ветка metis-0903-fix 1 $ = 2 $, связки обе",
          abs(r3.get("usd", 0) - 2.0) < 1e-6 and r3.get("link") == ["ветка/папка", "поручение"],
          (r3.get("usd"), r3.get("link")))
    check("0903: исполнитель — dev-sonnet (1 $) не перебит основной сессией (1 $ — тоже не рецензент) по имени",
          r3.get("executor") in ("dev-sonnet", "domain-coordinator") and r3.get("model") == "sonnet-5-5")
    check("0902: PR 78 принят сразу — с первого круга", (r2.get("argus_rounds"), r2.get("argus_first_pass")) == (1, True))
    check("0902: перенос владельцем вперёд (Очередь → В работе) — не возврат", r2.get("owner_returns") == 0)
    r4 = rows.get("athena-0904", {})
    check("без транскриптов и с executor=codex — исполнитель codex, модель codex, расход 0",
          (r4.get("executor"), r4.get("model"), r4.get("usd"), r4.get("link")) == ("codex", "codex", 0.0, ["нет"]),
          (r4.get("executor"), r4.get("model"), r4.get("usd"), r4.get("link")))
    r7 = rows.get("metis-0907", {})
    check("только argus в транскриптах — исполнитель не argus, а владелец задачи; 1 $ — в review_usd",
          (r7.get("executor"), r7.get("model"), r7.get("review_usd")) == ("metis-pantheon", "—", 1.0),
          (r7.get("executor"), r7.get("model"), r7.get("review_usd")))
    check("закрыта до начала учёта (18.10 < since 19.10) — плановый проход ставит «оценка»",
          rows.get("metis-0905", {}).get("estimate") is True and r2.get("estimate") is False)
    check("второй плановый проход ничего не дописывает", again == [])

    dry = M.backfill(ctx, tasks, "2026-10-01", "2026-10-19", dry=True)
    n_before = len(M.read_rows(rows_path))
    check("задним числом --dry-run: одна строка (0908), файл не тронут",
          [r["id"] for r in dry] == ["metis-0908"] and n_before == 6, ([r["id"] for r in dry], n_before))
    bf = M.backfill(ctx, tasks, "2026-10-01", "2026-10-19")
    check("задним числом: строка 0908 с пометкой «оценка», существующие строки не тронуты",
          [(r["id"], r["estimate"]) for r in bf] == [("metis-0908", True)]
          and len(M.read_rows(rows_path)) == 7)
    check("задним числом повторно — ничего", M.backfill(ctx, tasks, "2026-10-01", "2026-10-19") == [])

    s = M.summary(M.read_rows(rows_path), T0, M.post_merge_index(tasks))
    check("свод: неделя 2026-W43", s["week_name"] == "2026-W43", s["week_name"])
    wk, al = s["week"], s["all"]
    g = wk["by_executor"].get(("dev-opus", "opus-5-5", "high"), {})
    check("неделя × исполнитель×модель×effort: dev-opus/opus-5-5/high — 1 задача, 0 из 1 с первого круга, 5 $",
          (g.get("tasks"), g.get("first_pass"), g.get("first_known"), g.get("usd_per_task")) == (1, 0, 1, 5.0), g)
    check("неделя: отменённая 18.10 и давняя 0908 — не в неделе; с начала — все 7",
          wk["total"]["tasks"] + wk["total"]["dropped"] == 5 and al["total"]["tasks"] + al["total"]["dropped"] == 7,
          (wk["total"], al["total"]))
    check("с начала: отменено 1, оценок 2 (0905, 0908)", (al["total"]["dropped"], al["total"]["estimate"]) == (1, 2),
          al["total"])
    check("по направлениям: athena-shop — 1 задача, metis-pantheon — 4 за неделю",
          wk["by_direction"].get("athena-shop", {}).get("tasks") == 1
          and wk["by_direction"].get("metis-pantheon", {}).get("tasks") == 4,
          {k: v["tasks"] for k, v in wk["by_direction"].items()})
    check("после слияния: в своде metis-pantheon — 1 задача с возвратом", wk["by_direction"]["metis-pantheon"]
          ["post_merge"] == 1)
    md = M.week_md(s, T0)
    check("week md: разделы недели и с начала, строка dev-opus",
          "## Неделя 2026-W43" in md and "## С начала учёта" in md and "| dev-opus | opus-5-5 | high | 1 |" in md)

    udir = os.path.join(board, M.DIR_NAME)
    os.makedirs(udir)
    with open(os.path.join(udir, "моя заметка.md"), "w", encoding="utf-8") as fh:
        fh.write("---\nТип: заметка\n---\nчужое\n")
    with open(os.path.join(udir, "старое-учёт.md"), "w", encoding="utf-8") as fh:
        fh.write('---\nТип: "учёт"\nПериод: "неделя"\n---\n')
    M.publish(ctx, tasks)
    week_file = os.path.join(pantheon, "metrics", "week-2026-W43.md")
    check("publish: metrics/week-2026-W43.md записан", os.path.isfile(week_file))
    notes = sorted(os.listdir(udir))
    check("publish: своя устаревшая заметка убрана, чужая на месте",
          "моя заметка.md" in notes and "старое-учёт.md" not in notes, notes)
    wn = [n for n in notes if n.startswith("неделя-исполнитель-dev-opus")]
    text = open(os.path.join(udir, wn[0]), encoding="utf-8").read() if wn else ""
    check("заметка Пульта: Тип учёт, Период неделя, Срез исполнитель, Модель, Долларов на задачу",
          'Тип: "учёт"' in text and 'Период: "неделя"' in text and 'Срез: "исполнитель"' in text
          and 'Модель: "opus-5-5"' in text and "Долларов на задачу: 5.0" in text, text)
    check("заметки на неделю и с начала, по исполнителю и направлению",
          any(n.startswith("всё-направление-athena-shop") for n in notes)
          and any(n.startswith("неделя-направление-metis-pantheon") for n in notes), notes)
    mt = os.path.getmtime(week_file)
    time.sleep(0.05)
    M.publish(ctx, tasks)
    check("повторный publish без изменений файл не переписывает", os.path.getmtime(week_file) == mt)


def argus_repo():
    """Вердикты шлюза — по repo и номеру PR: одинаковые номера разных репозиториев не смешиваются (ревью #83, п. 1)."""
    gate = [{"kind": "accept", "repo": [KIT], "pr": 83, "sha": "a", "time": "2026-10-19T11:00:00"}]
    gate += [{"kind": "reject", "repo": [OTHER], "pr": 83, "sha": x, "time": "2026-10-18T10:00:00"} for x in "bcd"]
    want = {"rounds": 1, "first_pass": True, "rejects": 0}
    full = "- 2026-10-19 11:00 — metis: PR latark/agent-kit#83 argus принять\n"
    got = ai("metis-0294", full, gate, [], None)
    check("owner/repo#N: круги только своего repo, три «вернуть» чужого #83 не в счёт", got == want, got)
    url = "- 2026-10-19 11:00 — metis: https://github.com/Latark/Agent-Kit/pull/83 слит\n"
    got = ai("metis-0294", url, gate, [], None)
    check("ссылка github.com/…/pull/N: repo из ссылки (без учёта регистра)", got == want, got)
    bare = "- 2026-10-19 11:00 — metis: PR #83 argus принять\n"
    got = ai("metis-0294", bare, gate, [], [KIT])
    check("«PR #N» без repo — repo направления из [merge_repos]", got == want, got)
    got = ai("metis-0294", bare, gate, [], [OTHER])
    check("«PR #N» у направления с другим repo — круги того repo",
          got == {"rounds": 3, "first_pass": False, "rejects": 3}, got)
    got = ai("metis-0294", bare, gate, [], None)
    check("«PR #N», repo направления не определить — не считается",
          got == {"rounds": 0, "first_pass": None, "rejects": 0}, got)


def argus_multi():
    """Направление с двумя repo (ревью #83, замечание 1): «PR #N» — только если вердикты на N у одного repo."""
    two = [KIT, OTHER]
    bare = "- 2026-10-19 11:00 — metis: PR #5 argus принять\n"
    gate = [{"kind": "accept", "repo": [KIT], "pr": 5, "sha": "a", "time": "2026-10-19T11:00:00"}]
    gate += [{"kind": "reject", "repo": [OTHER], "pr": 6, "sha": "q", "time": "2026-10-18T10:00:00"}]
    got = ai("metis-0294", bare, gate, [], two)
    check("два repo, вердикты на #5 только у одного — круги этого repo",
          got == {"rounds": 1, "first_pass": True, "rejects": 0}, got)
    gate += [{"kind": "reject", "repo": [OTHER], "pr": 5, "sha": x, "time": "2026-10-18T10:00:00"} for x in "bcd"]
    got = ai("metis-0294", bare, gate, [], two)
    check("два repo, вердикты на #5 у обоих — не считается",
          got == {"rounds": 0, "first_pass": None, "rejects": 0}, got)
    full = "- 2026-10-19 11:00 — metis: PR latark/agent-kit#5 argus принять\n"
    got = ai("metis-0294", full, gate, [], two)
    check("два repo, repo назван явно — круги названного",
          got == {"rounds": 1, "first_pass": True, "rejects": 0}, got)


def argus_sha():
    """Круг — один проверенный head (metis-0393): два argus и повторы на тот же SHA — один круг, «с первого круга» —
    итог первого SHA; файл ревью со строкой «модель: …» перед заголовком тоже читается."""
    tmp = os.path.realpath(tempfile.mkdtemp(prefix="metrics-sha-"))
    atexit.register(shutil.rmtree, tmp, True)
    d = os.path.join(tmp, "directions", "metis-pantheon")
    os.makedirs(d)
    h1, h2 = "1a2b3c4d5e6f708192a3b4c5d6e7f80912a3b4c5", "9f8e7d6"
    files = [("review-120-a.md",
              f"# Ревью PR #120 (metis-0950), argus a\n\nмодель: x\nHead: {h1}\n\nВердикт: вернуть\n"),
             ("review-120-b.md", f"модель: claude-opus-5-5\n\n# Ревью PR #120 (metis-0950), второй argus\n\n"
                                 f"Head {h1[:7]} (ls-remote совпал)\n\n**Вердикт: принять.**\n"),
             ("review-120-a2.md",
              f"# Ревью PR #120 (metis-0950), круг 2, дельта {h1[:7]}..{h2}\n\nВердикт: принять\n"),
             ("review-121.md",
              "модель: claude-opus-5-5\n# Ревью metis-0951 — argus\nHead: 0f0e0d0c\nВердикт: принять\n"),
             ("review-122-a.md", "# Ревью metis-0952 — argus a\n\nhead: decaffed, не сверен\nВердикт: вернуть\n"),
             ("review-122-b.md", "# Ревью metis-0952 — argus b «вернуть» на 3eb43c1\n\nВердикт: вернуть\n"),
             ("review-123-a.md", "# Ревью metis-0953 — argus a\nHead: 5c5c5c5\nВердикт: вернуть\n"),
             ("review-123-b.md", "# Ревью metis-0953 — argus b, обходы\nHead: 5c5c5c5\nВердикт: вернуть\n"),
             ("review-123-a2.md", "# Ревью metis-0953 — argus a, круг 2\nHead: 6d6d6d6\nВердикт: принять\n"),
             # узкий повтор (ревью #118 b, п. 3): «прошлый head» из поручения стоит раньше проверенного «Head:»
             ("review-124-a.md", "# Ревью metis-0954 — argus a\nHead: aaaaaa1\nВердикт: вернуть\n"),
             ("review-124-a2.md", "# Ревью metis-0954 — argus a, узкий\nУзкий повтор: прошлый head aaaaaa1. "
                                  "Head: bbbbbb2\nВердикт: вернуть\n"),
             ("review-124-a3.md", "# Ревью metis-0954 — argus a, круг 3\nHead: ccccc3c\nВердикт: принять\n")]
    for i, (name, text) in enumerate(files):
        f = os.path.join(d, name)
        with open(f, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.utime(f, (T0 + i, T0 + i))
    reviews = M.review_files(tmp)
    got_shas = sorted(((tuple(x) + (None,))[3] or "-") for x in reviews)  # до metis-0393 SHA в записи не было
    check("SHA из шапки: Head: <sha>, Head <sha>, конец дельты A..<sha>, «на <sha>» в заголовке; без SHA — None",
          got_shas == sorted([h1[:7], h1[:7], h2, "0f0e0d0", "-", "3eb43c1", "5c5c5c5", "5c5c5c5", "6d6d6d6",
                              "aaaaaa1", "bbbbbb2", "ccccc3c"]),
          got_shas)
    got = ai("metis-0954", "", [], reviews, None)
    check("узкий повтор: «прошлый head <sha>» из поручения — не SHA круга, берётся «Head:» после него — 3 круга",
          got == {"rounds": 3, "first_pass": False, "rejects": 2}, got)
    got = ai("metis-0953", "", [], reviews, None)
    check("два argus на один head, оба «вернуть», затем «принять» на новом — 2 круга, а не 3 файла",
          got == {"rounds": 2, "first_pass": False, "rejects": 1}, got)
    got = ai("metis-0950", "", [], reviews, None)
    check("два файла ревью на один SHA — один круг: 3 файла, 2 head; первый head с «вернуть» — не с первого круга",
          got == {"rounds": 2, "first_pass": False, "rejects": 1}, got)
    got = ai("metis-0951", "", [], reviews, None)
    check("файл со строкой «модель:» до заголовка читается: id в заголовке со второй строки",
          got == {"rounds": 1, "first_pass": True, "rejects": 0}, got)
    got = ai("metis-0952", "", [], reviews, None)
    check("файл без SHA — свой круг, файл с SHA — свой", got == {"rounds": 2, "first_pass": False, "rejects": 2}, got)
    def g(kind, sha, time, who):
        return {"kind": kind, "repo": [KIT], "pr": 120, "sha": sha, "time": time, "by": {"agent_id": who}}

    two = [g("accept", h1, "2026-10-19T10:30:00", "b"), g("reject", h1, "2026-10-19T10:20:00", "a")]
    body = "- 2026-10-19 11:00 — metis: PR latark/agent-kit#120 argus\n"
    got = ai("metis-0960", body, two, [], None)
    check("шлюз: два argus на один SHA, первый «вернуть», второй позже «принять» — один круг, не с первого",
          got == {"rounds": 1, "first_pass": False, "rejects": 1}, got)
    two += [g("accept", h1, "2026-10-19T10:40:00", "a"), g("accept", h2, "2026-10-19T11:00:00", "a")]
    got = ai("metis-0960", body, two, [], None)
    check("шлюз: тот же argus снял «вернуть» на том же SHA — круг принят; новый SHA — второй круг",
          got == {"rounds": 2, "first_pass": True, "rejects": 0}, got)


def race():
    """Закрытие и плановый проход одной задачи разом (ревью #83, п. 2): пока закрытие читает транскрипты, проход
    успевает записать строку — закрытие её не дублирует. Без потоков: проход запускается изнутри чтения транскриптов."""
    tmp, pantheon, state, view, tasks = setup()
    ctx = M.Ctx(pantheon, state, tmp, T0, None, REPOS)
    os.makedirs(os.path.join(pantheon, "metrics"))
    with open(os.path.join(pantheon, "metrics", "since"), "w") as fh:
        fh.write("2026-10-19\n")
    orig, busy, synced = M.usage_for, [False], []

    def slow(projects, tids, *a, **k):
        if not busy[0]:
            busy[0] = True
            synced.extend(r["id"] for r in M.sync(ctx, tasks))  # плановый проход посреди чтения при закрытии
        return orig(projects, tids, *a, **k)

    M.usage_for = slow
    try:
        got = M.record(ctx, tasks, "metis-0901")
    finally:
        M.usage_for = orig
    ids = [r["id"] for r in M.read_rows(ctx.rows_path)]
    check("гонка: проход записал 0901 раньше закрытия — в файле одна строка 0901, закрытие вернуло None",
          "metis-0901" in synced and ids.count("metis-0901") == 1 and got is None, (synced, ids, got))
    added = M.append_rows(ctx.rows_path, [{"id": "metis-0901", "closed": "2026-10-19"},
                                          {"id": "metis-0901", "closed": "2026-10-20"}])
    check("append_rows: строка с тем же (id, closed) второй раз не пишется, новая — пишется",
          added == [{"id": "metis-0901", "closed": "2026-10-20"}] and len(M.read_rows(ctx.rows_path)) == len(ids) + 1,
          added)


def cli():
    tmp, pantheon, state, view, tasks = setup()
    env = {"PATH": os.environ["PATH"], "HOME": tmp, "PANTHEON_HOME": pantheon, "PANTHEON_STATE": state,
           "PANTHEON_VIEW": view, "PANTHEON_HOST": "mac-a", "PANTHEON_DRYRUN": "1", "PANTHEON_NO_NOTIFY": "1",
           "PANTHEON_FAKE_IDLE": "0"}

    def run(*args, t=T0, **extra):
        return subprocess.run([PY311, "-I", RUN_PY, *args], env=dict(env, PANTHEON_NOW=str(t), **extra),
                              capture_output=True, text=True, timeout=120)

    rows_path = os.path.join(pantheon, "metrics", "tasks.jsonl")
    policy = os.path.join(tmp, ".claude", "pantheon", "policy.toml")
    os.makedirs(os.path.dirname(policy), exist_ok=True)
    with open(policy, "w", encoding="utf-8") as fh:
        fh.write(f'[merge_repos]\nmetis-pantheon = ["{KIT}"]\nhermes-demo = ["{OTHER}"]\n')
    p = run("task", "set", "metis-0906", "status=done")
    rows = M.read_rows(rows_path)
    check("CLI task set status=done: строка учёта записана", p.returncode == 0 and [r["id"] for r in rows]
          == ["metis-0906"], (p.returncode, p.stderr[-300:], rows))
    r = rows[0] if rows else {}
    check("CLI: время от аренды 10:00 до закрытия 15:00 = 5 ч, не оценка",
          (r.get("hours"), r.get("estimate"), r.get("closed")) == (5.0, False, "2026-10-19"),
          (r.get("hours"), r.get("estimate"), r.get("closed")))
    p = run("task", "set", "metis-0906", "status=doing")
    p = run("task", "set", "metis-0906", "status=dropped", PANTHEON_METRICS="0")
    check("PANTHEON_METRICS=0: закрытие без строки учёта", p.returncode == 0 and len(M.read_rows(rows_path)) == 1,
          (p.returncode, p.stderr[-300:]))
    os.rename(rows_path, rows_path + ".bak")
    os.makedirs(rows_path)  # tasks.jsonl — папка: запись падает, как у роли без доступа в metrics/
    p = run("task", "set", "metis-0906", "status=doing")
    p = run("task", "set", "metis-0906", "status=done")
    check("учёт не записался — закрытие всё равно прошло, предупреждение в stderr",
          p.returncode == 0 and "допишет плановый проход" in p.stderr, (p.returncode, p.stderr[-300:]))
    os.rmdir(rows_path)
    os.rename(rows_path + ".bak", rows_path)
    # metis-0820: metrics/ закрыта для записи, как песочница окна роли — не «предупреждение … PermissionError», а
    # строка «это не сбой»: роли принимали её за отказ task set (hermes-0018, 05.11)
    mdir = os.path.dirname(rows_path)
    os.rename(rows_path, rows_path + ".bak")  # строки нет — запись нужна, а папка её не пускает
    os.chmod(mdir, 0o500)
    try:
        if not os.access(mdir, os.W_OK):  # root пишет и без прав — проверять нечем
            p = run("task", "set", "metis-0906", "status=doing")
            p = run("task", "set", "metis-0906", "status=done")
            check("0820: metrics/ без записи — закрытие прошло, строка «это не сбой» без «предупреждение»",
                  p.returncode == 0 and "окно роли в metrics/ не пишет" in p.stderr and "это не сбой" in p.stderr
                  and "предупреждение · учёт" not in p.stderr and "metis-0906: done" in p.stdout,
                  (p.returncode, p.stdout[-200:], p.stderr[-300:]))
    finally:
        os.chmod(mdir, 0o755)
        os.replace(rows_path + ".bak", rows_path)

    p = run("metrics", "backfill", "--from", "2026-10-01", "--dry-run")
    check("CLI backfill --dry-run: строки с пометкой «оценка», файл не тронут",
          p.returncode == 0 and "оценка" in p.stdout and "проба, не записано" in p.stdout
          and len(M.read_rows(rows_path)) == 1, (p.returncode, p.stdout[-300:], p.stderr[-300:]))
    p = run("metrics", "backfill", "--from", "2026-10-15")
    rows = M.read_rows(rows_path)
    est = sorted(r["id"] for r in rows if r.get("estimate"))
    check("CLI backfill --from 2026-10-15: закрытые с 15.10 без строки — с пометкой «оценка», 0908 (10.10) — нет",
          p.returncode == 0 and est == ["athena-0904", "metis-0901", "metis-0902", "metis-0903", "metis-0905",
                                        "metis-0907"], (p.returncode, est, p.stderr[-300:]))
    r77 = next((r for r in rows if r["id"] == "metis-0901"), {})
    check("CLI: [merge_repos] из policy.toml — «PR #77» в журнале metis-0901 считается по repo направления",
          (r77.get("argus_rounds"), r77.get("argus_first_pass")) == (2, False),
          (r77.get("argus_rounds"), r77.get("argus_first_pass")))
    check("CLI backfill: свод недели записан", os.path.isfile(os.path.join(pantheon, "metrics", "week-2026-W43.md")))
    p = run("metrics", "backfill", "--from", "15.10")
    check("CLI backfill: дата не ГГГГ-ММ-ДД — код 2", p.returncode == 2)

    p = run("task", "set", "metis-0906", "status=doing")
    p = run("task", "set", "metis-0906", "status=done", t=T0 + 3600)
    os.remove(rows_path)
    p = run("board")
    for _ in range(100):  # учёт идёт фоновым процессом (metis-0320): board не ждёт его
        if M.read_rows(rows_path) and os.path.isdir(os.path.join(view, "Доска", M.DIR_NAME)):
            break
        time.sleep(0.2)
    time.sleep(1)
    rows = M.read_rows(rows_path)
    udir = os.path.join(view, "Доска", M.DIR_NAME)
    check("pantheon board: плановый проход дописал строки закрытий и заметки Пульта",
          p.returncode == 0 and len(rows) >= 7 and os.path.isdir(udir) and len(os.listdir(udir)) > 0,
          (p.returncode, len(rows), p.stderr[-300:]))
    p = run("metrics", "summary")
    check("CLI metrics summary: свод в окно", p.returncode == 0 and "По исполнителю × модели × effort" in p.stdout)
    check("CLI metrics summary: действия владельца посчитаны по журналу (metrics_ctx дал acts и to_owner)",
          "- «прочее»: " in p.stdout, p.stdout[-600:])
    with open(policy, "wb") as fh:
        fh.write(b'[merge_repos]\nx = ["\xff"]\n')
    p = run("metrics", "summary")
    check("policy.toml не в UTF-8: metrics без трассы, код 0",
          p.returncode == 0 and "Traceback" not in p.stderr, (p.returncode, p.stderr[-300:]))


def digest():
    """metis-0492, 0389 (шаг 1), 1055: «—» без принятых, «слит» по номеру, p50/p90, «нет данных», действия владельца."""
    def row(i, hours, rounds=1, status="done", **kw):
        r = {"id": f"x-{i:04d}", "status": status, "direction": "d", "executor": "e", "model": "m", "effort": "h",
             "start_at": "2026-10-19T00:00:00", "closed_at": f"2026-10-19T{hours:02d}:00:00", "hours": float(hours),
             "argus_rounds": rounds, "argus_rejects": 0, "returns": 0, "usd": 1.0, "tokens_total": 1000,
             "owner_notes": 1, "owner_answers": 0, "owner_moves": 0, "owner_returns": 0}
        r.update(kw)
        return r

    t = datetime(2026, 10, 20, 12, 0).timestamp()
    md = M.week_md(M.summary([row(1, 1, status="dropped", rounds=0)], t), t)
    line = [x for x in md.split("\n") if x.startswith("| 2026-W43 | 0 |")]
    check("0492: неделя без принятых — «без вмешательства» прочерк, не False%",
          line and "False" not in md and line[0].split(" | ")[-2] == "—", line)
    said = {f"a-{i}": ("p", {}, "- 2026-10-19 — " + x) for i, x in enumerate(
        ["#89 слит", "влит через #50", "#90 не слит", "#91 не влит", "слить #92 позже"])}
    check("0492: «#89 слит» и «влит через #50» — слияние; «не слит», «не влит», «слить» — нет",
          M.merged_index(said) == {"a-0", "a-1"}, M.merged_index(said))
    into = {"a-0": ({}, "", "main влит в #696")}
    check("0389: «main влит в #696» — не слияние PR", M.merged_index(into) == set(), M.merged_index(into))

    back = {f"a-{i}": ("p", {}, x) for i, x in enumerate(
        ["#287 влит main, head a3ba8e7c", "#150 влит origin/main (f64e3e5)", "#7 влит в main", "#8 слит, head 1a2b"])}
    check("1624: «#N влит main» — не слияние PR; «#N влит в main» и «#N слит» — слияние",
          M.merged_index(back) == {"a-2", "a-3"}, M.merged_index(back))

    # 0389 п.1–2: напечатанная строка замера — токенов на принятую (все круги) и вмешательства на задачу
    s = M.summary([row(1, 1, tokens_total=1000), row(2, 3, tokens_total=5000, owner_answers=1)], t)
    check("0389: строка замера — 3K токенов на принятую, заметок 1.00 и ответов 0.50 на задачу",
          "| 2026-W43 | 2 | 3K | 1.00 | 1.00 | 1.00 | 0.50 | 0.00 | 0.00 | 0% |" in M.week_md(s, t), M.week_md(s, t))

    tmp = tempfile.mkdtemp(prefix="tmp-metrics-owner-")
    atexit.register(shutil.rmtree, tmp, True)
    log = os.path.join(tmp, "notify-log.jsonl")
    ev = lambda hm, tid, **kw: dict({"time": f"2026-10-{hm}", "id": tid, "outcome": None}, **kw)
    write_jsonl(log, [ev("18T00:00:00", "z-0000"),
                      ev("19T01:00:00", "x-0001"),  # ждала 01:00–03:00 (ответ), закрытие цикла позже
                      ev("19T05:00:00", "x-0001", outcome="answer", answered="2026-10-19T03:00:00"),
                      ev("19T02:00:00", "x-0002")])  # вопрос открыт: ждёт до конца задачи (02:00–10:00)
    O = M.owner_mod()
    waits = O.waits(log)
    rows = [row(1, 4), row(2, 10), row(3, 20)]
    md = M.week_md(M.summary(rows, t, waits=waits), t)
    want = "| 2026-W43 | 3 | 10.0 | 20.0 | 2.0 | 20.0 | 2.0 | 8.0 | мало данных |"
    check("0389: p50/p90 — всего 10/20, работа 2/20, ждёт владельца 2/8, ячейка меньше 20 помечена", want in md,
          [x for x in md.split("\n") if x.startswith("| 2026-W43 | 3")])
    early = [row(4, 5, start_at="2026-10-17T00:00:00")]
    check("0389: задача взята раньше журнала — ожидание неизвестно, а не ноль",
          O.split(early[0], waits) is None and O.waits(os.path.join(tmp, "нет")) is None)
    # несрочный вопрос идёт сводкой: строки показа нет, только закрытие
    bare = os.path.join(tmp, "notify-bare.jsonl")
    write_jsonl(bare, [ev("18T00:00:00", "z-0000"),
                       ev("19T10:05:00", "x-0001", outcome="answer", answered="2026-10-19T10:00:00",
                          shown="2026-10-19T00:00:00"),
                       ev("19T10:00:00", "x-0002", outcome="closed", shown=None),
                       ev("18T12:00:00", "x-0003", outcome="closed", shown=None)])
    bw = O.waits(bare)
    check("0389: закрытие без строки показа — начало из shown: работа 2 ч, ожидание 10 ч",
          O.split(row(1, 12), bw) == (2.0, 10.0), O.split(row(1, 12), bw))
    check("0389: начала нет, цикл закрыт после взятия — ожидание неизвестно, а не ноль",
          O.split(row(2, 12), bw) is None, O.split(row(2, 12), bw))
    check("0389: цикл без начала закрыт до взятия — ожидание 0", O.split(row(3, 12), bw) == (12.0, 0.0),
          O.split(row(3, 12), bw))
    check("0389: без журнала — «нет данных» и число известных",
          "| 2026-W43 | 1 | 5.0 | 5.0 | нет данных | нет данных | нет данных | нет данных | мало данных, "
          "ожидание известно у 0 из 1 |" in M.week_md(M.summary([row(1, 5)], t), t))
    g = M.summary([row(1, 1, rounds=0)], t)
    check("0389: ноль возвратов без кругов argus — «нет данных», с кругом — 0; таблица помечает «мало данных»",
          "| нет данных | 0 | 1.0 | 0 | мало данных |" in M.week_md(g, t)
          and "| 0 | 0 | 1.0 | 0 | мало данных |" in M.week_md(M.summary([row(1, 1)], t), t), M.week_md(g, t))
    many = M.summary([row(i, 1) for i in range(20)], t)["week"]["total"]
    check("0389: 20 задач — без «мало данных»", M._cell(many)[-1] == "—", M._cell(many))

    owner_digest(tmp, t, rows)


def owner_digest(tmp, t, rows):
    """metis-1055: действия владельца по поддельному журналу."""
    O = M.owner_mod()
    ol = os.path.join(tmp, "owner-log")
    write_jsonl(os.path.join(ol, "board.jsonl"), [
        {"time": "2026-10-19T10:00:00", "kind": "answer", "id": "b-0002", "question": "Отправить письмо?", "answer": "да"}])
    with open(os.path.join(ol, "merge-approve.log"), "w", encoding="utf-8") as fh:
        fh.write("2026-10-19T10:00:00+0000 merge-approve o/r#1 abc\n2026-10-01T10:00:00+0000 merge-approve o/r#0 a\n")
    alerts = os.path.join(tmp, "alerts.md")
    cmd = "2026-10-19 09:00 · watch · окно ждёт вас: запустить `python3 -I refill.py`\n"
    with open(alerts, "w", encoding="utf-8") as fh:
        fh.write(cmd + cmd + "2026-10-19 09:00 · watch · журнал: выполните `make x`\n"
                 + "2026-10-01 09:00 · watch · запустить `old`\n2026-10-19 09:00 · watch · выполните `sudo y`\n")
    at = lambda h: datetime(2026, 10, 19, h, 0).timestamp()
    acts = {"b-0002": [at(10), at(10) + 30], "c-0003": [at(11)], "old-0001": [at(1) - 30 * 86400]}
    to_owner = lambda text, who: not text.startswith("журнал: ")
    a = O.owner_actions(ol, alerts, acts, {"c-0003": "Выбрать цвет"}, to_owner, M.week_start(t), t)
    check("1055: вход — Touch ID и sudo, необратимое — ответ про отправку, прочее — ответ и команда (раз)",
          {k: len(v) for k, v in a.items()} == {"вход": 2, "необратимое": 1, "прочее": 2}, a)
    md = M.week_md(M.summary([], t, owner=a), t)
    check("1055: три числа и каждая строка прочего с источником",
          "- «вход»: 2" in md and "- «необратимое»: 1" in md and "- «прочее»: 2" in md
          and "- ответ по задаче — c-0003" in md and "- команда `python3 -I refill.py` — alerts.md:1" in md, md)
    os.mkdir(os.path.join(ol, "zeus.md"))  # окно вопросов есть, но не читается — считать без него нельзя
    check("1055: zeus.md не читается — «нет данных», а не заниженный счёт",
          O.owner_actions(ol, alerts, acts, {}, to_owner, M.week_start(t), t) is None)
    os.rmdir(os.path.join(ol, "zeus.md"))
    check("1055: журнала владельца нет — «нет данных», а не нули",
          O.owner_actions(os.path.join(tmp, "нет"), alerts, {}, {}, to_owner, 0, t) is None
          and "нет данных: журнал владельца не прочитан" in M.week_md(M.summary([], t), t))
    ctx = M.Ctx(tmp, tmp, tmp, t)
    ctx.acts, ctx.to_owner = (lambda: acts), to_owner
    write_jsonl(ctx.rows_path, rows)
    s = M.weekly(ctx, {"c-0003": ("p", {"title": "Выбрать цвет"}, "")})
    check("1055/0389: weekly берёт журналы из ctx — действия и ожидания в своде",
          len(s["owner"]["прочее"]) == 2 and s["waits"] is not None, (s["owner"], s["waits"]))


def limit():
    """Замер «Лимит» (metis-0390): цена принятой задачи и вмешательства владельца на принятую."""
    def row(i, day, status="done", rounds=1, rejects=0, usd=10.0, tok=1000, **ow):
        d = f"2026-10-{day:02d}T12:00:00"
        r = {"id": f"x-{i:04d}", "status": status, "closed_at": d, "closed": d[:10], "direction": "d",
             "executor": "e", "model": "m", "effort": "h", "argus_rounds": rounds, "argus_rejects": rejects,
             "argus_first_pass": (rejects == 0) if rounds else None, "usd": usd, "tokens_total": tok, "returns": 0,
             "owner_notes": 0, "owner_answers": 0, "owner_moves": 0, "owner_returns": 0}
        r.update(ow)
        return r

    # W42 (12–18.10): 20 принятых по 10 $ (две с заметками, одна с возвратом), одна принятая со второго круга за 20 $,
    # отменённая 100 $ и не принятая (все круги «вернуть») 50 $; W43 (19–25.10): 2 принятых, третья — слитый PR без
    # вердиктов (id в merged)
    rows = [row(i, 14, owner_notes=2 if i < 2 else 0, owner_returns=1 if i == 0 else 0) for i in range(20)]
    rows += [row(30, 15, status="dropped", rounds=0, usd=100.0, tok=9000), row(31, 15, rounds=2, rejects=2, usd=50.0),
             row(32, 15, rounds=3, rejects=1, usd=20.0, tok=2000)]
    rows += [row(40, 20, usd=4.0, tok=400), row(41, 21, usd=6.0, tok=600, owner_answers=3),
             row(42, 22, rounds=0, usd=8.0, tok=800)]
    tmp = tempfile.mkdtemp(prefix="tmp-metrics-limit-")
    atexit.register(shutil.rmtree, tmp, True)
    path = os.path.join(tmp, "tasks.jsonl")
    write_jsonl(path, rows)  # фикстура tasks.jsonl
    s = M.summary(M.read_rows(path), datetime(2026, 10, 26, 12, 0).timestamp(), merged={"x-0042"})
    w42, w43 = s["weeks"]["2026-W42"], s["weeks"]["2026-W43"]
    check("замер: W42 — принято 21 (отменённая и все-«вернуть» не в счёте), W43 — 3 (слитый PR принят без вердикта)",
          (w42["accepted"], w43["accepted"]) == (21, 3), (w42["accepted"], w43["accepted"]))
    check("замер: цена принятой в W42 — (200 + 20) / 21 $ и токенов (20000 + 2000) / 21, а не по всем задачам",
          w42["acc_usd"] == round(220 / 21, 2) and w42["acc_tokens"] == int(22000 / 21), w42)
    check("замер: расход всего на принятую в W42 включает отменённую и не принятую: 370 / 21",
          w42["all_usd_per_acc"] == round(370 / 21, 2), w42["all_usd_per_acc"])
    check("замер: вмешательства на принятую — заметок 4/21, возвратов 1/21, без вмешательства 19 из 21",
          (w42["owner_notes"], w42["owner_returns"], round(w42["no_owner"] * 21)) == (round(4 / 21, 2), round(1 / 21, 2), 19),
          w42)
    check("замер: W43 — ответов 3/3 = 1, без вмешательства 2 из 3",
          (w43["owner_answers"], round(w43["no_owner"] * 3)) == (1.0, 2), w43)
    check("замер: «мало данных» — W42 (21 принятая) нет, W43 (3) есть", (w42["few"], w43["few"]) == (False, True))
    check("замер: ровно 19 принятых — мало данных, 20 — нет",
          M.summary([row(i, 14) for i in range(19)], T0)["weeks"]["2026-W42"]["few"] is True
          and M.summary([row(i, 14) for i in range(20)], T0)["weeks"]["2026-W42"]["few"] is False)
    check("замер: нет принятых — прочерк, не деление на ноль",
          M.summary([row(1, 14, status="dropped", rounds=0)], T0)["weeks"]["2026-W42"]["acc_usd"] is None)
    # последний круг (metis-0390): [принять, вернуть] без слияния — не принята; [вернуть, принять] — принята
    def acc(**kw):
        return M.accepted(row(1, 14, **kw), set())
    check("accepted: круги [принять, вернуть], argus_last=вернуть, без слияния — не принята",
          acc(rounds=2, rejects=1, argus_last="вернуть") is False)
    check("accepted: [принять, вернуть] со слитым PR — принята",
          M.accepted(row(1, 14, rounds=2, rejects=1, argus_last="вернуть"), {"x-0001"}) is True)
    check("accepted: [вернуть, принять], argus_last=принять — принята", acc(rounds=2, rejects=1, argus_last="принять") is True)
    check("accepted: старая строка без argus_last — прежнее правило (2 круга, 1 вернуть — принята; все вернуть — нет)",
          acc(rounds=2, rejects=1) is True and acc(rounds=2, rejects=2) is False)
    ar = M.argus_info("x-1", "", [], [("a.md", "x-1", "принять", "s1"), ("b.md", "x-1", "вернуть", "s2")])
    check("argus_info: last — итог последнего круга", ar["last"] == "вернуть" and ar["rounds"] == 2, ar)
    md = M.week_md(s, T0)
    check("week md: раздел замера, база до пачки и «мало данных» в строках W42/W43",
          "## Замер пачки «Лимит»" in md and "| 2026-W42 | 21 |" in md and "база до пачки" in md
          and "| 2026-W43 | 3 |" in md and "мало данных" in md, md[:900])
    t = {"a-1": ("p", {}, "- 2026-10-19 10:00 — x: PR #5 слит"), "a-2": ("p", {}, "- 2026-10-19 — PR #6 не слит"),
         "a-3": ("p", {}, "- 2026-10-19 — слит PR #7 в main"), "a-4": ("p", {}, "- 2026-10-19 — ветка слита")}
    check("merged_index: «PR слит» да, «не слит» и без PR — нет", M.merged_index(t) == {"a-1", "a-3"}, M.merged_index(t))


def speed():
    """metis-1610: четыре числа скорости из поддельных журналов; пусто — «нет данных»; чужая неделя не в счёт."""
    tmp = tempfile.mkdtemp()
    atexit.register(shutil.rmtree, tmp, True)
    state = os.path.join(tmp, "state")
    ctx = M.Ctx(os.path.join(tmp, "p"), state, tmp, T0 + 3600, None, None)

    def md():
        return M.week_md(M.weekly(ctx, {}), ctx.t)

    empty = md()
    check("скорость: журналов нет — все «нет данных», а не 0",
          all(f"- {n}: нет данных" in empty for n in ("Длительность задач планового прохода",
              "Длительность прогонов тестов (run-tests на Mac)", "Доля флаки-файлов", "PR от открытия до слияния"))
          and "целиком: нет данных" in empty, empty[:1200])

    def put(name, text):
        path = os.path.join(state, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)

    put("logs/a.log", "--- 2026-10-11 10:00 rc=0 900.0 с\n--- 2026-10-19 15:10 rc=0 2.0 с\nвывод\n"
        "--- 2026-10-19 15:20 rc=1 4.0 с\n")
    put("logs/b.log", "--- 2026-10-19 15:30 rc=0 9.0 с\n")
    total = "итого: файлов 2, ok 2, FAIL 0; проверок 5; {} с, воркеров 3\n"
    put("outside/runs/20261019-151000-aaaaaa.log", total.format(100))
    put("outside/runs/20261019-152000-bbbbbb.log", total.format(300))
    put("outside/runs/20261011-152000-cccccc.log", total.format(9000))
    run = lambda tree, failed, **kw: json.dumps({"time": "2026-10-19T15:30:00", "repo": ["r"], "tree": tree,
                                                 "env": "e", "failed": failed, **kw}) + "\n"
    # x прошёл на том же дереве (дозапуск его гонял) — флаки; y в дозапуске не гонялся, z — другое дерево
    put("outside/full.jsonl", run("t1", ["p/x.py", "p/y.py"]) + run("t1", [], files=["p/x.py"])
        + run("t2", ["p/z.py"]) + run("t3", []))
    pr = lambda a, b: {"createdAt": a, "mergedAt": b}
    put("autoclose-prs.json", json.dumps({"merged": {"r": [
        pr("2026-10-19T12:00:00", "2026-10-19T15:00:00"), pr("2026-10-19T10:00:00", "2026-10-19T15:00:00"),
        pr("2026-10-01T10:00:00", "2026-10-11T10:00:00"), {"mergedAt": "2026-10-19T15:00:00"}]}}))
    # проход целиком: чужая неделя (первая строка) и оборванная строка не в счёт
    wk = T0 + 3600
    put("tick-runs.log", f"{wk - 9e5:.0f} {wk - 9e5:.0f} 999.0\n{wk - 900:.0f} {wk - 890:.0f} 10.0\n"
        f"{wk - 600:.0f} {wk - 580:.0f} 20.0\n{wk - 300:.0f} {wk - 210:.0f} 90.0\n{wk - 100:.0f} 17")
    out = md()
    for name, want in (("Длительность планового прохода целиком", "медиана 20.0 с (замеров 3), самый долгий 90.0 с"),
                       ("Длительность задач планового прохода", "медиана 4.0 с (замеров 3)"),
                       ("Длительность прогонов тестов (run-tests на Mac)", "медиана 200.0 с (замеров 2)"),
                       ("Доля флаки-файлов", "33% (1 из 3 упавших)"),
                       ("PR от открытия до слияния", "медиана 4.0 ч (замеров 2)")):
        check(f"скорость: {name} — {want}", f"- {name}: {want}\n" in out, out[out.find("## Скорость"):][:600])
    # metis-1629 (18): хвост журнала начинается уже в этой неделе — «неделя неполная» у своей строки
    note = " — неделя неполная: журнал обрезан по 200 КБ, начало недели в него не попало\n"
    pad, job, tail = "x" * 199 + "\n", "--- 2026-10-{} rc=0 {} с\n", run("t3", [])
    jobs_line, flaky_line = "- Длительность задач планового прохода: медиана 4.0 с (замеров 3)", \
        "- Доля флаки-файлов: 33% (1 из 3 упавших)"
    check("скорость: журналы короче 200 КБ — пометки нет, хотя первая запись этой недели", "неделя неполная" not in out)
    put("logs/a.log", job.format("19 15:05", "700.0") + pad * 1100 + job.format("19 15:10", "2.0")
        + job.format("19 15:20", "4.0"))
    out = md()
    check("скорость: прогон ушёл за 200 КБ — «неделя неполная» у задач прохода и только у них",
          jobs_line + note in out and out.count("неделя неполная") == 1, out[out.find("## Скорость"):][:900])
    put("logs/a.log", pad * 200 + job.format("11 10:00", "900.0") + pad * 499 + job.format("19 15:10", "2.0")
        + pad * 450 + job.format("19 15:20", "4.0"))
    put("logs/c.log", pad * 1100)  # большой журнал без строк прогонов — не журнал задачи прохода
    check("скорость: начало недели в хвосте — пометки нет", jobs_line + "\n" in md(), md()[-3000:])
    full = open(os.path.join(state, "outside/full.jsonl"), encoding="utf-8").read()
    put("outside/full.jsonl", pad * 1100 + full + tail)
    out = md()
    check("скорость: full.jsonl обрезан — «неделя неполная» у флаки", flaky_line + note in out, out[-3000:])


def load():
    """metis-1611: доля времени под давлением из поддельного swap.jsonl; нет замеров — «нет данных»."""
    tmp = tempfile.mkdtemp()
    atexit.register(shutil.rmtree, tmp, True)
    state = os.path.join(tmp, "state")
    os.makedirs(state)
    ctx = M.Ctx(os.path.join(tmp, "p"), state, tmp, T0 + 3600, None, None)
    line = "- Доля времени под давлением памяти: "

    def md(rows):
        with open(os.path.join(state, "swap.jsonl"), "w", encoding="utf-8") as fh:
            fh.write("".join(r + "\n" for r in rows))
        return M.week_md(M.weekly(ctx, {}), ctx.t)

    def row(pressure, t=T0):
        return json.dumps({"t": t, "gb": 1.0, "working": 0, "pressure": pressure})

    old = json.dumps({"t": T0, "gb": 1.0, "working": 0})
    check("нагрузка: замеров с уровнем нет — «нет данных», а не 0", line + "нет данных\n" in md([old, row(None)]))
    out = md([row(1), row(1), row(1), row(1), row(1), row(2), row(2), row(4), row(4, T0 - 9 * 86400), row(4, T0 + 7200),
              old, row(None), "{обрыв", "[]"])
    want = "38% (предупреждение 25%, критично 12%; замеров 8, время сна Mac не в счёт)"
    check("нагрузка: доля замеров недели под давлением", line + want + "\n" in out, out[out.find("## Нагрузка"):][:300])


def tools():
    """metis-1612: петли и доля ошибок по ролям из поддельных транскриптов; нет вызовов — «нет данных»."""
    tmp = tempfile.mkdtemp()
    atexit.register(shutil.rmtree, tmp, True)
    pantheon, projects = os.path.join(tmp, "p"), os.path.join(tmp, ".claude", "projects")
    base = os.path.join(projects, "-x")
    os.makedirs(os.path.join(base, "s1", "subagents"))
    ctx = M.Ctx(pantheon, os.path.join(tmp, "state"), tmp, T0 + 3600, None, None)

    def md():
        return M.week_md(M.weekly(ctx, {}), ctx.t)

    empty = md()
    check("инструменты: транскриптов нет — «нет данных», таблицы и нулей нет",
          "Нет данных: в транскриптах" in empty and "| роль |" not in empty, empty[-1500:])

    def rec(kind, block, at):
        return json.dumps({"type": kind, "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(at)),
                           "message": {"content": [block]}})

    def use(i, arg, name="Bash", at=T0):
        return rec("assistant", {"type": "tool_use", "id": i, "name": name, "input": arg}, at)

    def res(i, err=False, at=T0):
        return rec("user", {"type": "tool_result", "tool_use_id": i, "is_error": err, "content": "SECRET-TEXT"}, at)

    def put(rel, lines, mtime=T0, role=None):
        p = os.path.join(base, rel)
        head = [json.dumps({"type": "agent-setting", "agentSetting": role})] if role else []
        with open(p, "w", encoding="utf-8") as fh:
            fh.write("".join(x + "\n" for x in head + lines))
        os.utime(p, (mtime, mtime))

    ls, pwd, same = {"c": "ls"}, {"c": "pwd"}, {"p": 1}
    main = [  # серия из трёх ls — одна петля; тот же вход у разных инструментов — не петля; pwd, pwd — вторая
        use("u1", ls), res("u1"), use("u2", ls), res("u2", True), use("u3", ls), res("u3"),
        use("u4", same, "Read"), res("u4"), use("u5", same, "Grep"), res("u5"),
        use("u6", pwd), res("u6"), use("u7", pwd),  # без итога: в долю не входит
        res("чужой", True),
        use("old", pwd, at=T0 - 9 * 86400), res("old", True, at=T0 - 9 * 86400), use("new", pwd, at=T0 + 7200),
        '{"tool_use" обрыв', '["tool_use"]', json.dumps({"timestamp": "кривое", "x": "tool_use"})]
    put("s1.jsonl", main, role="dev")
    put("s2.jsonl", main, role="dev")  # продолженная сессия с копией истории
    put("s1/subagents/agent-a.jsonl", [
        use("a1", {"a": "SECRET-ARG", "b": 2}), res("a1", True), use("a2", {"b": 2, "a": "SECRET-ARG"}), res("a2"),
        use("a3", {"c": "solo"}), res("a3")])
    with open(os.path.join(base, "s1", "subagents", "agent-a.meta.json"), "w") as fh:
        json.dump({"agentType": "talos"}, fh)
    put("s1/subagents/agent-b.jsonl", [use("b1", {"c": "solo"}), res("b1")])  # другой агент — серия не продолжается
    put("s3.jsonl", [use("n1", ls)])
    put("stale.jsonl", [use("o1", ls), res("o1")], mtime=T0 - 9 * 86400, role="stale")
    os.mkdir(os.path.join(base, "bad.jsonl"))  # не читается
    os.utime(os.path.join(base, "bad.jsonl"), (T0, T0))

    out = md()
    part = out[out.find("## Петли"):][:900]
    for name, row in (("dev: две петли, ошибки 1 из 6, чужая неделя и копия не в счёт", "| dev | 7 | 17% (1 из 6) | 2 |"),
                      ("субагент — роль из meta.json, порядок ключей входа не важен", "| talos | 3 | 33% (1 из 3) | 1 |"),
                      ("субагент без meta.json, чужая серия не продолжается", "| субагент без типа | 1 | 0% (0 из 1) | 0 |"),
                      ("вызовы без итога — «нет данных», а не 0%", "| без роли | 1 | нет данных | 0 |")):
        check(f"инструменты: {name}", row + "\n" in out, part)
    check("инструменты: файл старше недели по mtime не читается", "stale" not in part, part)
    check("инструменты: недоступный транскрипт назван", "Недоступных транскриптов: 1" in part, part)
    M.publish(ctx, {})
    written = ""
    for folder, _, names in os.walk(pantheon):
        for n in names:
            with open(os.path.join(folder, n), encoding="utf-8") as fh:
                written += fh.read()
    check("инструменты: плановый проход транскрипты не читает — в файле недели отсылка к команде, а не нули",
          "В файле недели не считается" in written and "| talos |" not in written, written[-1500:])
    check("инструменты: аргументов вызовов и текстов нет ни в выводе, ни в файлах метрик",
          "| talos |" in out and "SECRET" not in out + written, part)


unit()
speed()
load()
tools()
limit()
digest()
argus_repo()
argus_multi()
argus_sha()
race()
cli()
print(f"{sum(results)} из {len(results)} прошли")
sys.exit(0 if all(results) else 1)
