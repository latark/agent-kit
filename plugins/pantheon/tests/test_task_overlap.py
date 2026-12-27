#!/usr/bin/env python3
"""Пересечение файлов внутри направления перед раздачей (metis-0665): `pantheon task overlap ID` и предупреждение при
`task set ID status=doing` / `task claim` — touches задачи против живых (doing, review) задач своего направления и
файлов открытых PR его репозиториев ([merge_repos] policy.toml). Вывод — с чем пересекается, какие файлы, и выбор с
готовыми командами: очередь (ждать слияния PR) или ветка от ветки PR (stacked PR, argus только на дельту). gh не
ответил — кэш планового прохода или строка «не проверено», не молчание. Предупреждение, не отказ: код 0, запись сделана.
gh подделан скриптом (PANTHEON_GH).

Запуск: python3 -I plugins/pantheon/tests/test_task_overlap.py  (код выхода 0 — все прошли)
"""
import atexit
import json
import os
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _py311 import PY311  # CLI pantheon — только на Python 3.11+

_ROOT = tempfile.mkdtemp(prefix="overlap-root-")
tempfile.tempdir = _ROOT
os.environ["TMPDIR"] = _ROOT
atexit.register(shutil.rmtree, _ROOT, True)

LIB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lib")
RUN_PY = os.path.join(LIB, "run.py")
sys.path.insert(0, LIB)
import tasks as T  # noqa: E402
import autoclose as A  # noqa: E402

T0 = 1_793_000_000
results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("ok  " if ok else "FAIL") + " " + name + ("" if ok or not detail else f"  [{detail}]"))


FAKE_GH = """#!/bin/sh
d="$FAKE_GH_DIR"; repo=""; prev=""
echo "$@" >> "$d/calls.log"
echo "host=$GH_HOST repo=$GH_REPO" >> "$d/env.log"
[ -f "$d/slow" ] && exec sleep 20
if [ -f "$d/fail" ]; then
  if [ -s "$d/fail" ]; then cat "$d/fail" >&2; else echo "error connecting to api.github.com" >&2; fi
  exit 1
fi
for a in "$@"; do
  case "$prev" in -R|--repo) repo="$a";; esac
  prev="$a"
done
if [ "$1 $2" = "pr list" ]; then
  f="$d/$(echo "$repo" | tr / _ | tr A-Z a-z).json"  # GitHub регистр имени не различает, а файлы Linux — да
  [ -f "$f" ] && cat "$f" || echo "[]"
  exit 0
fi
exit 1
"""

DIRS = '[[direction]]\nname = "metis-pantheon"\nproject = "Пантеон"\n\n[[direction]]\nname = "demo"\nproject = "Демо"\n'
POLICY = '[merge_repos]\nmetis-pantheon = ["latark/agent-kit"]\ndemo = ["acme/site"]\n'
GATE, MERGE = "plugins/guard/hooks/merge_gate.py", "plugins/pantheon/lib/merge.py"


def make(policy=POLICY):
    tmp = os.path.realpath(tempfile.mkdtemp(prefix="overlap-test-"))
    home, state, view, gh = (os.path.join(tmp, x) for x in ("pantheon", "state", "view", "gh"))
    for d in ("directions/metis-pantheon/tasks", "directions/demo/tasks", "inbox/tasks"):
        os.makedirs(os.path.join(home, d))
    for d in (view, gh, state, os.path.join(tmp, ".claude", "pantheon")):
        os.makedirs(d, exist_ok=True)
    open(os.path.join(home, "schedule.toml"), "w").write('primary_host = "mac-a"\n')
    open(os.path.join(home, "directions.toml"), "w", encoding="utf-8").write(DIRS)
    if policy is not None:
        open(os.path.join(tmp, ".claude", "pantheon", "policy.toml"), "w", encoding="utf-8").write(policy)
    with open(os.path.join(gh, "gh"), "w") as fh:
        fh.write(FAKE_GH)
    os.chmod(os.path.join(gh, "gh"), 0o755)
    env = {"PATH": os.environ["PATH"], "HOME": tmp, "PANTHEON_HOME": home, "PANTHEON_STATE": state,
           "PANTHEON_VIEW": view, "PANTHEON_HOST": "mac-a", "PANTHEON_DRYRUN": "1", "PANTHEON_NO_NOTIFY": "1",
           "PANTHEON_FAKE_IDLE": "0", "FAKE_GH_DIR": gh, "PANTHEON_GH": os.path.join(gh, "gh"), "TMPDIR": tmp,
           "PANTHEON_METRICS": "0"}
    return tmp, home, state, gh, env


def pan(env, *a):
    return subprocess.run([PY311, "-I", RUN_PY, *a], env=dict(env, PANTHEON_NOW=str(T0)), capture_output=True, text=True,
                          timeout=120)


def open_prs(env, direction="metis-pantheon"):
    """overlap_open_prs в отдельном процессе с подменённым HOME → (prs, notes)."""
    code = (f"import json, sys; sys.path.insert(0, {LIB!r}); import pantheon as P; "
            f"print(json.dumps(P.overlap_open_prs({direction!r})))")
    r = subprocess.run([PY311, "-I", "-c", code], env=dict(env, PANTHEON_NOW=str(T0)), capture_output=True, text=True,
                       timeout=120)
    return json.loads(r.stdout) if r.returncode == 0 else ([], [r.stderr[-300:]])


def put(home, direction, tid, status="todo", touches=None, **f):
    lines = ["---", "type: task", f"id: {tid}", f"title: Задача {tid}", f"status: {status}",
             f"project: {'Пантеон' if direction == 'metis-pantheon' else 'Демо'}", f"direction: {direction}",
             f"owner: {f.pop('owner', direction)}", "created: 2026-11-01", "updated: 2026-11-01T10:00:00",
             "schema_version: 1"]
    if touches:
        lines.append(f"touches: [{', '.join(touches)}]")
    for k, v in f.items():
        lines.append(f"{k}: {v}")
    lines += ["---", "", f"# Задача {tid}", "", "Текст.", "", "## Журнал", "", "- 2026-11-01 10:00 — агент: создана", ""]
    open(os.path.join(home, "directions", direction, "tasks", tid + ".md"), "w", encoding="utf-8").write("\n".join(lines))


def gh_prs(gh, repo, prs):
    open(os.path.join(gh, repo.replace("/", "_").lower() + ".json"), "w").write(json.dumps(prs))


def calls(gh):
    p = os.path.join(gh, "calls.log")
    return open(p).read() if os.path.exists(p) else ""


PR248 = {"number": 248, "headRefName": "ci-billing-0655", "body": "Closes metis-0655",
         "files": [{"path": GATE}, {"path": MERGE}, {"path": "README.md"}]}
PR250 = {"number": 250, "headRefName": "other-0656", "body": "Closes metis-0656", "files": [{"path": "plugins/pantheon/lib/board.py"}]}


def pure():
    tasks = {
        "metis-0001": ("", {"type": "task", "direction": "metis-pantheon", "status": "todo",
                            "touches": ["plugins/guard/", MERGE], "depends_on": ["metis-0009"]}, ""),
        "metis-0002": ("", {"type": "task", "direction": "metis-pantheon", "status": "doing", "owner": "dev-a",
                            "touches": [GATE]}, ""),
        "metis-0003": ("", {"type": "task", "direction": "metis-pantheon", "status": "review", "touches": [MERGE]}, ""),
        "metis-0004": ("", {"type": "task", "direction": "metis-pantheon", "status": "todo", "touches": [GATE]}, ""),
        "metis-0005": ("", {"type": "task", "direction": "metis-pantheon", "status": "done", "touches": [GATE]}, ""),
        "demo-0001": ("", {"type": "task", "direction": "demo", "status": "doing", "touches": [GATE]}, ""),
        "metis-0006": ("", {"type": "story", "direction": "metis-pantheon", "status": "doing", "touches": [GATE]}, ""),
        "metis-0007": ("", {"type": "task", "direction": "metis-pantheon", "status": "doing", "touches": ["plugins/guardx"]}, ""),
    }
    got = T.overlap_tasks(tasks, "metis-0001")
    check("overlap_tasks: doing и review своего направления; todo, done, чужое направление, пачка, соседняя папка — нет",
          [g[0] for g in got] == ["metis-0002", "metis-0003"], got)
    check("overlap_tasks: общая область — более узкая (файл, а не папка задачи), owner и статус в строке",
          got[0] == ("metis-0002", "doing", "dev-a", [GATE]) and got[1][3] == [MERGE], got)
    tasks["metis-0001"][1]["touches"] = []
    check("overlap_tasks: без touches — пусто", T.overlap_tasks(tasks, "metis-0001") == [])
    tasks["metis-0001"][1]["touches"] = ["plugins/guard/", MERGE]
    head = tasks["metis-0001"][1]
    prs = [{"repo": "latark/agent-kit", "number": 248, "branch": "ci-billing-0655", "files": [GATE, MERGE, "README.md"],
            "ids": ["metis-0655"], "closes": ["metis-0655"]},
           {"repo": "latark/agent-kit", "number": 249, "branch": "mine-0001", "files": [GATE], "ids": ["metis-0001"],
            "closes": ["metis-0001"]},
           {"repo": "latark/agent-kit", "number": 251, "branch": "nofiles", "files": None, "ids": [], "closes": []},
           {"repo": "latark/agent-kit", "number": 252, "branch": "far", "files": ["docs/x.md"], "ids": [], "closes": []}]
    cp = T.overlap_prs("metis-0001", head, prs)
    check("overlap_prs: PR с общими файлами — с их списком; свой PR, PR без файлов и без пересечения — нет",
          [(p["number"], c) for p, c in cp] == [(248, sorted([GATE, MERGE]))], cp)
    # metis-1664: голый номер «часть №1» — только задаче направления самого PR
    bare = [dict(prs[0], number=n, branch=br, closes=cl, parts=["1", *pt]) for n, br, cl, pt in (
        (1, "a", ["metis-0655"], []), (2, "b", [], ["metis-0655"]), (3, "batch/metis-0100", [], []), (4, "c", [], []),
        (5, "d", ["metis-0655", "athena-0002"], []), (6, "e", [], ["athena-0001"]))]
    seen = {t: [p["number"] for p, _ in T.overlap_prs(t, head, bare)] for t in ("athena-0001", "metis-0001")}
    check("1664: задача с тем же номером в другом направлении видит PR направления metis (Closes, «часть <id>», batch)",
          seen["athena-0001"] == [1, 2, 3, 4, 5], seen)
    check("1664: своему направлению голый номер прячет PR; направление не определить или их два — PR виден",
          seen["metis-0001"] == [4, 5, 6], seen)
    text = "\n".join(T.overlap_text("metis-0001", head, got + [("metis-0655", "doing", "", [GATE])], cp))
    check("overlap_text: названы задачи и PR с файлами",
          "задача metis-0002 (doing, dev-a, открытого PR нет): " + GATE in text
          and "задача metis-0655 (doing, PR #248): " + GATE in text
          and f"PR #248 latark/agent-kit (ветка ci-billing-0655, metis-0655): {GATE}, {MERGE}" in text, text)
    for frag in ("gh pr view 248 -R latark/agent-kit --json state,mergedAt",
                 "pantheon git fetch origin && git switch -c metis-0001 origin/main",
                 "pantheon task set metis-0001 status=todo depends_on=metis-0009,metis-0655",
                 "pantheon git fetch origin && git switch -c metis-0001 origin/ci-billing-0655",
                 "pantheon pr create --base ci-billing-0655 --title … --body-file …  (репозиторий — origin папки, latark/agent-kit)",
                 "argus — только дельта своего PR: git diff origin/ci-billing-0655...HEAD",
                 "после слияния #248 (--merge): pantheon pr edit <свой N> --base main — head тот же",
                 "конфликт с main — git merge origin/main, не rebase",
                 "#248 слит squash или rebase — «принять» на новый head не переносится",
                 "Без открытого PR: metis-0002, metis-0003 — очередь: pantheon task set metis-0001 status=todo "
                 "depends_on=metis-0009,metis-0002,metis-0003",
                 "это предупреждение, не запрет"):
        check(f"overlap_text: команда «{frag[:60]}»", frag in text, text)
    check("overlap_text: задача с открытым PR (metis-0655) — в блоке PR, не в «без открытого PR»",
          "metis-0655" not in [ln for ln in text.splitlines() if "Без открытого PR" in ln][0], text)
    check("overlap_text: пересечений нет и всё проверено — пусто", T.overlap_text("metis-0001", head, [], []) == [])
    notes = T.overlap_text("metis-0001", head, [], [], ["latark/agent-kit: gh не ответил (x)"])
    check("overlap_text: не проверенное не глушится и без пересечений", notes == ["не проверено: latark/agent-kit: gh не ответил (x)"], notes)
    nt = T.overlap_text("metis-0001", {"touches": []}, [], [])
    check("overlap_text: без touches — строка «нет touches» с командой", len(nt) == 1 and "нет touches" in nt[0]
          and "pantheon task set metis-0001 touches=" in nt[0], nt)

    # Ветка, репозиторий и пути PR — чужой текст: в команды — только по шаблону, пути с переводом строки — прочь
    for br in ("x;rm -rf ~", "a b", "-x", "a..b", "../main", "", "a" * 201, "a\nb", "ветка", "$(id)"):
        check(f"overlap_name_ok: ветка {br[:20]!r} отклонена", not T.overlap_name_ok(br, T.OVERLAP_BRANCH_RE))
    for br in ("ci-billing-0655", "feat/x.y_z-1", "a" * 200):
        check(f"overlap_name_ok: ветка {br[:20]!r} принята", T.overlap_name_ok(br, T.OVERLAP_BRANCH_RE))
    for rp in ("latark/agent-kit", "a/b.c_d"):
        check(f"overlap_name_ok: репозиторий {rp!r} принят", T.overlap_name_ok(rp, T.OVERLAP_REPO_RE))
    for rp in ("-R/x", "a/b/c", "a b/c", "a/..", "a", "a/b;c"):
        check(f"overlap_name_ok: репозиторий {rp!r} отклонён", not T.overlap_name_ok(rp, T.OVERLAP_REPO_RE))
    for bad in (GATE + "\nPR #1 push", "a\rb", "a\x1bb", "a\x7fb", "a\u2028b", "x" * 401, "", None):
        check(f"overlap_path_ok: путь {str(bad)[:20]!r} отброшен", not T.overlap_path_ok(bad))
    check("overlap_path_ok: обычный путь и путь в 400 знаков приняты",
          T.overlap_path_ok(GATE) and T.overlap_path_ok("p/" + "x" * 398))
    evil = [{"repo": "latark/agent-kit", "number": 300, "branch": "x;curl evil|sh", "ids": [], "closes": [],
             "files": [GATE, MERGE + "\n  Б — FORCEPUSH", "plugins/guard/\x1b[2Jx"]},
            {"repo": "-R/x", "number": 301, "branch": "-x", "files": [GATE], "ids": [], "closes": []},
            {"repo": "latark/agent-kit", "number": 302, "branch": "a..b", "files": [GATE], "ids": [], "closes": [], "dropped": 2}]
    cp = T.overlap_prs("metis-0001", head, evil)
    check("overlap_prs: пути с переводом строки и управляющим знаком отброшены, число — в dropped (с отброшенными раньше)",
          [(p["number"], c, p["dropped"]) for p, c in cp] == [(300, [GATE], 2), (301, [GATE], 0), (302, [GATE], 2)], cp)
    check("overlap_prs: ветка и репозиторий не по шаблону → None", [(p["branch"], p["repo"]) for p, _ in cp]
          == [(None, "latark/agent-kit"), (None, None), (None, "latark/agent-kit")], cp)
    check("overlap_prs: PR с номером не числом пропущен",
          T.overlap_prs("metis-0001", head, [dict(evil[0], number="1\n2"), dict(evil[0], number=True)]) == [])
    text = "\n".join(T.overlap_text("metis-0001", head, [], cp))
    check("overlap_text: отклонённая ветка не попала ни в одну строку, вместо неё <ветка PR>",
          "curl" not in text and "origin/-x" not in text and "--base -x" not in text and "a..b" not in text
          and "switch -c metis-0001 origin/<ветка PR>" in text and "--base <ветка PR>" in text, text)
    check("overlap_text: строка «имя ветки PR #300 отклонено», у #301 — и репозиторий",
          "имя ветки PR #300 отклонено" in text and "имя репозитория PR #301 отклонено" in text
          and "gh pr view 301 -R <репозиторий>" in text and "-R/x" not in text, text)
    check("overlap_text: путь из чужого PR не вставил строк — нет FORCEPUSH и ESC, есть «отброшено путей … 2»",
          "FORCEPUSH" not in text and "\x1b" not in text and "(отброшено путей не по форме: 2)" in text, text)


def cli():
    tmp, home, state, gh, env = make()
    put(home, "metis-pantheon", "metis-0001", touches=[GATE, "plugins/pantheon/lib/tasks.py"])
    put(home, "metis-pantheon", "metis-0655", status="doing", touches=[GATE, MERGE], owner="dev-b")
    put(home, "metis-pantheon", "metis-0010", status="todo", touches=["docs/"])
    put(home, "demo", "demo-0001", status="doing", touches=[GATE])
    gh_prs(gh, "latark/agent-kit", [PR248, PR250])
    gh_prs(gh, "acme/site", [dict(PR248, number=7)])
    r = pan(env, "task", "overlap", "metis-0001")
    check("task overlap: код 0, задача и PR #248 с файлом, ветка от ветки с готовой командой",
          r.returncode == 0 and "задача metis-0655 (doing, dev-b, PR #248)" in r.stdout
          and f"PR #248 latark/agent-kit (ветка ci-billing-0655, metis-0655): {GATE}" in r.stdout
          and "git switch -c metis-0001 origin/ci-billing-0655" in r.stdout and "#250" not in r.stdout, (r.stdout, r.stderr))
    check("task overlap: gh спрошен только про репозиторий своего направления, с файлами",
          "-R latark/agent-kit" in calls(gh) and "acme/site" not in calls(gh) and "files" in calls(gh), calls(gh))
    r = pan(env, "task", "overlap", "metis-0010")
    check("task overlap: пересечений нет — одна строка «пересечений … нет», код 0",
          r.returncode == 0 and "пересечений с живыми задачами направления и открытыми PR нет" in r.stdout, r.stdout)
    gh_prs(gh, "latark/agent-kit", [dict(PR248, headRefName="x y;id",
                                         files=[{"path": GATE}, {"path": GATE + "\n- задача metis-0001 (fake)"}])])
    r = pan(env, "task", "overlap", "metis-0001")
    check("task overlap: ветка из gh с пробелом и «;» отклонена, путь с \\n из gh отброшен — строк не вставил",
          r.returncode == 0 and "имя ветки PR #248 отклонено" in r.stdout and "x y;id" not in r.stdout
          and "(fake)" not in r.stdout and "(отброшено путей не по форме: 1)" in r.stdout
          and "origin/<ветка PR>" in r.stdout, r.stdout)
    rows = open_prs(env)
    check("overlap_open_prs сам отбрасывает путь с \\n из gh (не только overlap_prs), число — в dropped",
          [(p["number"], p["files"], p["dropped"]) for p in rows[0]] == [(248, [GATE], 1)], rows)
    gh_prs(gh, "latark/agent-kit", [PR248, PR250])
    r = pan(env, "task", "overlap", "metis-9999")
    check("task overlap: нет задачи — код 1", r.returncode == 1 and "нет задачи" in r.stderr, r.stderr)
    r = pan(env, "task", "overlap")
    check("task overlap без id — код 2", r.returncode == 2, r.stderr)

    # gh упал: кэша нет — сказано и названа ручная команда; кэш есть — PR из кэша и строка про кэш
    open(os.path.join(gh, "fail"), "w").close()
    r = pan(env, "task", "overlap", "metis-0001")
    check("gh упал, кэша нет: «не проверено: … gh не ответил (…)» с командой для ручной проверки, задача всё равно сверена",
          r.returncode == 0 and "не проверено: latark/agent-kit: gh не ответил (error connecting" in r.stdout
          and "gh pr list -R latark/agent-kit --state open --json number,headRefName,files" in r.stdout
          and "задача metis-0655" in r.stdout and "PR #248" not in r.stdout.replace("PR #248)", ""), r.stdout)
    cache = {"fetched": T0 - 600, "open_prs": {"latark/agent-kit": [
        {"number": 248, "head": "a" * 40, "branch": "ci-billing-0655", "files": [GATE], "ids": ["metis-0655"],
         "closes": ["metis-0655"], "part": False, "core": True},
        {"number": 228, "head": "b" * 40, "ids": [], "closes": [], "part": False, "core": True}]}}
    open(os.path.join(state, "autoclose-prs.json"), "w").write(json.dumps(cache))
    from datetime import datetime as _dt
    before = calls(gh).count("pr list")
    r = pan(env, "task", "overlap", "metis-0001")
    # metis-1333 (К1): в песочнице окна Связка закрыта, gh без входа — свежий кэш (до часа) основной источник, gh не зовётся
    check("свежий кэш (10 мин): PR #248 из кэша без «gh не ответил», gh не позван, PR без файлов назван",
          r.returncode == 0 and "gh не ответил" not in r.stdout and calls(gh).count("pr list") == before
          and "в кэше планового прохода без списка файлов: #228" in r.stdout
          and f"PR #248 latark/agent-kit (ветка ci-billing-0655, metis-0655): {GATE}" in r.stdout, (r.stdout, calls(gh)))
    cache["fetched"] = T0 - 7200
    open(os.path.join(state, "autoclose-prs.json"), "w").write(json.dumps(cache))
    r = pan(env, "task", "overlap", "metis-0001")
    check("кэш старше часа: сначала gh, упал — PR #248 из кэша, строка «из кэша планового прохода от …», PR без файлов назван",
          r.returncode == 0 and calls(gh).count("pr list") == before + 1
          and f"gh не ответил (error connecting to api.github.com) — открытые PR из кэша планового прохода от "
              f"{_dt.fromtimestamp(T0 - 7200).strftime('%d.%m %H:%M')}" in r.stdout and "без списка файлов: #228" in r.stdout
          and f"PR #248 latark/agent-kit (ветка ci-billing-0655, metis-0655): {GATE}" in r.stdout, r.stdout)
    os.remove(os.path.join(gh, "fail"))
    r = pan(env, "task", "overlap", "metis-0001")
    check("кэш старше часа, gh ответил: PR из gh (#250 из gh есть, кэша — нет строки), без «не проверено»",
          r.returncode == 0 and "не проверено" not in r.stdout and "#228" not in r.stdout
          and f"PR #248 latark/agent-kit (ветка ci-billing-0655, metis-0655): {GATE}" in r.stdout, r.stdout)
    open(os.path.join(gh, "fail"), "w").close()
    cache["fetched"] = T0 - 600
    cache["open_prs"]["latark/agent-kit"][0].update(branch="-x;id", files=[GATE, GATE + "\nevil line"],
                                                    ids=["metis-0655", "x\ny"], closes=["metis-0655\n; rm"])
    open(os.path.join(state, "autoclose-prs.json"), "w").write(json.dumps(cache))
    r = pan(env, "task", "overlap", "metis-0001")
    check("кэш с чужой веткой, путём с \\n и мусорными id: ветка отклонена, путь отброшен, id без перевода строки",
          r.returncode == 0 and "имя ветки PR #248 отклонено" in r.stdout and "-x;id" not in r.stdout
          and "evil line" not in r.stdout and "(отброшено путей не по форме: 1)" in r.stdout
          and "x\ny" not in r.stdout and "; rm" not in r.stdout, r.stdout)
    rows = open_prs(env)
    p248 = [p for p in rows[0] if p["number"] == 248]
    check("overlap_open_prs из кэша: путь с \\n отброшен (dropped 1), id не по шаблону — прочь",
          p248 and p248[0]["files"] == [GATE] and p248[0]["dropped"] == 1 and p248[0]["ids"] == ["metis-0655"]
          and p248[0]["closes"] == [], rows)
    open(os.path.join(gh, "fail"), "w").write("HTTP 502\n- задача metis-0001 (вставка)\x1b[2J\n")
    os.remove(os.path.join(state, "autoclose-prs.json"))  # без кэша — gh зовётся, ответ об ошибке виден
    r = pan(env, "task", "overlap", "metis-0001")
    line = [ln for ln in r.stdout.splitlines() if "gh не ответил" in ln]
    check("ответ gh об ошибке с переводами строк и ESC — в одну строку, своих строк не вставил",
          r.returncode == 0 and line and "HTTP 502 - задача metis-0001 (вставка)" in line[0] and "\x1b" not in r.stdout
          and not any(ln.startswith("- задача metis-0001") for ln in r.stdout.splitlines()), r.stdout)
    open(os.path.join(gh, "fail"), "w").close()
    # metis-0808: репозиторий в errors кэша — строки прежние, подпись времени из stale[repo], а не нынешнего fetched;
    # metis-1333: с ошибкой по репозиторию свежий fetched кэш не основной — сначала gh
    cache["errors"] = {"latark/agent-kit": "HTTP 401"}
    cache["stale"] = {"latark/agent-kit": T0 - 7200}
    open(os.path.join(state, "autoclose-prs.json"), "w").write(json.dumps(cache))
    r = pan(env, "task", "overlap", "metis-0001")
    check("кэш: репозиторий в errors — «от» время последнего успеха (stale), не fetched",
          f"из кэша планового прохода от {_dt.fromtimestamp(T0 - 7200).strftime('%d.%m %H:%M')}" in r.stdout
          and f"от {_dt.fromtimestamp(T0 - 600).strftime('%d.%m %H:%M')}" not in r.stdout and "PR #248" in r.stdout, r.stdout)
    cache["stale"] = {"latark/agent-kit": 0}
    open(os.path.join(state, "autoclose-prs.json"), "w").write(json.dumps(cache))
    r = pan(env, "task", "overlap", "metis-0001")
    check("кэш: в errors и stale 0 — «данных по репозиторию нет», проверь вручную, PR из кэша не берём",
          "данных по репозиторию нет" in r.stdout and "gh pr list -R latark/agent-kit" in r.stdout
          and "из кэша планового прохода от" not in r.stdout and f"PR #248 latark/agent-kit (ветка ci-billing-0655, metis-0655): {GATE}" not in r.stdout, r.stdout)
    cache.pop("errors"); cache.pop("stale")
    cache["fetched"] = T0 - 5400
    open(os.path.join(state, "autoclose-prs.json"), "w").write(json.dumps(cache))
    r = pan(env, "task", "overlap", "metis-0001")
    check("кэш без errors, старше часа, gh упал — по-прежнему «от» fetched",
          f"от {_dt.fromtimestamp(T0 - 5400).strftime('%d.%m %H:%M')}" in r.stdout, r.stdout)
    open(os.path.join(state, "autoclose-prs.json"), "w").write("[1, 2]")
    r = pan(env, "task", "overlap", "metis-0001")
    check("gh упал, кэш не словарь — как нет кэша: строка «кэша … нет», код 0",
          r.returncode == 0 and "кэша планового прохода нет" in r.stdout, (r.stdout, r.stderr))
    os.remove(os.path.join(gh, "fail"))
    gh_prs(gh, "latark/agent-kit", [dict(PR248, body=5)])
    r = pan(env, "task", "overlap", "metis-0001")
    check("тело PR не строка — PR всё равно сверен по файлам, без падения",
          r.returncode == 0 and f"PR #248 latark/agent-kit (ветка ci-billing-0655): {GATE}" in r.stdout, (r.stdout, r.stderr))
    gh_prs(gh, "latark/agent-kit", [PR248, PR250])
    code = (f"import sys; sys.path.insert(0, {LIB!r}); import pantheon as P\n"
            "def boom(*a, **k):\n    raise RuntimeError('сломано')\n"
            "P.task_cmd.__globals__['overlap_lines'] = boom\n"
            "sys.exit(P.task_cmd(['set', 'metis-0010', 'status=doing']))\n")
    r = subprocess.run([PY311, "-I", "-c", code], env=dict(env, PANTHEON_NOW=str(T0)), capture_output=True, text=True,
                       timeout=120)
    check("сверка упала при status=doing — запись сделана, код 0, в stderr «сверка пересечения не прошла (RuntimeError…)»",
          r.returncode == 0 and "предупреждение · сверка пересечения не прошла (RuntimeError: сломано)" in r.stderr
          and "pantheon task overlap metis-0010" in r.stderr, (r.returncode, r.stderr[-500:]))
    put(home, "metis-pantheon", "metis-0010", status="todo", touches=["docs/"])

    # task set status=doing — предупреждение в stderr, запись сделана, код 0
    os.remove(os.path.join(gh, "calls.log"))
    r = pan(env, "task", "set", "metis-0001", "priority=1")
    check("task set без status=doing — gh не зовётся, предупреждения нет",
          r.returncode == 0 and calls(gh) == "" and "предупреждение" not in r.stderr, (r.stderr, calls(gh)))
    r = pan(env, "task", "set", "metis-0001", "status=doing")
    head = T.read(os.path.join(home, "directions", "metis-pantheon", "tasks", "metis-0001.md"))[0]
    check("task set status=doing: код 0, статус записан, в stderr — пересечение и выбор с командами",
          r.returncode == 0 and head.get("status") == "doing"
          and "предупреждение · metis-0001 пересекается по файлам" in r.stderr and "PR #248" in r.stderr
          and "git switch -c metis-0001 origin/ci-billing-0655" in r.stderr, (r.stdout, r.stderr))
    r = pan(env, "task", "set", "metis-0010", "status=doing")
    check("task set status=doing без пересечений — без предупреждения", r.returncode == 0 and "предупреждение" not in r.stderr,
          r.stderr)
    put(home, "metis-pantheon", "metis-0011")
    r = pan(env, "task", "set", "metis-0011", "status=doing")
    check("task set status=doing без touches — одна строка-подсказка", r.returncode == 0
          and r.stderr.count("предупреждение ·") == 1 and "нет touches" in r.stderr, r.stderr)
    put(home, "metis-pantheon", "metis-0012", touches=[MERGE])
    r = pan(env, "task", "claim", "metis-0012", "--by", "dev-c")
    check("task claim: тоже предупреждает о пересечении", r.returncode == 0 and "пересекается по файлам" in r.stderr
          and "metis-0655" in r.stderr, r.stderr)

    # task ready (metis-0667): предупреждение на пересечение с открытым PR, без пересечения — тишина
    put(home, "metis-pantheon", "metis-0020", touches=[GATE])
    put(home, "metis-pantheon", "metis-0021", touches=["docs/"])
    os.remove(os.path.join(gh, "calls.log"))
    r = pan(env, "task", "ready", "--direction", "metis-pantheon")
    check("task ready: пересечение с PR #248 — «metis-0020: пересечение с PR #248 (файлы …)» в stderr, список в stdout цел",
          r.returncode == 0 and f"metis-0020: пересечение с PR #248 (файлы {GATE}" in r.stderr
          and "metis-0020\t" in r.stdout and "metis-0021\t" in r.stdout, (r.stdout, r.stderr))
    check("task ready: без пересечения (docs/, нет touches) — про них ни слова; gh позван один раз на направление",
          "metis-0021:" not in r.stderr and "metis-0011:" not in r.stderr and calls(gh).count("pr list") == 1,
          (r.stderr, calls(gh)))
    put(home, "metis-pantheon", "metis-0020", status="done", touches=[GATE])
    os.remove(os.path.join(gh, "calls.log"))
    r = pan(env, "task", "ready", "--direction", "metis-pantheon")
    check("task ready: пересекающаяся задача ушла из todo — предупреждений нет", r.returncode == 0
          and "пересечение с PR" not in r.stderr, r.stderr)
    put(home, "metis-pantheon", "metis-0020", touches=[GATE])
    os.remove(os.path.join(gh, "gh"))
    r = pan(env, "task", "ready", "--direction", "metis-pantheon")
    check("task ready: gh недоступен — «не проверено», код 0, список цел", r.returncode == 0
          and "не проверено" in r.stderr and "metis-0020\t" in r.stdout, (r.stdout, r.stderr))

    # policy.toml нет — сказано, что открытые PR не проверены
    tmp2, home2, _, gh2, env2 = make(policy=None)
    put(home2, "metis-pantheon", "metis-0001", touches=[GATE])
    r = pan(env2, "task", "overlap", "metis-0001")
    check("нет policy.toml: «не проверено: нет …policy.toml», gh не зовётся",
          r.returncode == 0 and "не проверено: нет" in r.stdout and "policy.toml" in r.stdout and calls(gh2) == "", r.stdout)
    tmp4, home4, _, gh4, env4 = make(policy='[merge_repos]\nmetis-pantheon = ["-x/y", "a b/c", "latark/agent-kit"]\n')
    put(home4, "metis-pantheon", "metis-0001", touches=[GATE])
    gh_prs(gh4, "latark/agent-kit", [PR248])
    r = pan(env4, "task", "overlap", "metis-0001")
    check("[merge_repos] с именами не owner/name: они отклонены и не напечатаны, gh зовётся только с годным",
          r.returncode == 0 and "отклонено имён не owner/name: 2" in r.stdout and "-x/y" not in r.stdout
          and "a b/c" not in r.stdout and "-x/y" not in calls(gh4) and "-R latark/agent-kit" in calls(gh4)
          and "PR #248" in r.stdout, (r.stdout, calls(gh4)))
    tmp5, home5, _, gh5, env5 = make(policy='[merge_repos]\nmetis-pantheon = ["-x/y"]\n')
    put(home5, "metis-pantheon", "metis-0001", touches=[GATE])
    r = pan(env5, "task", "overlap", "metis-0001")
    check("[merge_repos] только с негодным именем: сказано, gh не зовётся",
          r.returncode == 0 and "отклонено имён не owner/name: 1" in r.stdout and calls(gh5) == "", r.stdout)
    tmp3, home3, _, gh3, env3 = make(policy='[merge_repos]\ndemo = ["acme/site"]\n')
    put(home3, "metis-pantheon", "metis-0001", touches=[GATE])
    r = pan(env3, "task", "overlap", "metis-0001")
    check("у направления нет [merge_repos]: сказано, gh не зовётся",
          r.returncode == 0 and "нет репозиториев в [merge_repos]" in r.stdout and calls(gh3) == "", r.stdout)


def fetch_cache():
    tmp, home, state, gh, env = make()
    # фальшивый gh отдаёт один и тот же список на merged и open: слитый без plugin.json fetch просто запомнит
    gh_prs(gh, "latark/agent-kit", [dict(PR248, headRefOid="c" * 40)])
    cache_file, state_file = os.path.join(state, "c.json"), os.path.join(state, "s.json")
    A.fetch(cache_file, state_file, T0, ["latark/agent-kit"], env=env)
    got = json.load(open(cache_file))["open_prs"]["latark/agent-kit"][0]
    check("autoclose fetch: open_prs несёт branch и files (кэш для сверки, когда gh в окне не отвечает)",
          got.get("branch") == "ci-billing-0655" and got.get("files") == [GATE, MERGE, "README.md"], got)
    gh_prs(gh, "latark/agent-kit", [dict(PR248, headRefOid="d" * 40, files=PR248["files"] + [
        {"path": "a\nb"}, {"path": "x" * 401}, {"path": "a\x1bb"}])])
    A.fetch(cache_file, state_file, T0 + 600, ["latark/agent-kit"], env=env)
    got = json.load(open(cache_file))["open_prs"]["latark/agent-kit"][0]
    check("autoclose fetch: пути с переводом строки, управляющим знаком и длиннее 400 в кэш не пишутся",
          got.get("files") == [GATE, MERGE, "README.md"], got)
    check("autoclose _path_ok и tasks.overlap_path_ok согласны",
          all(A._path_ok(x) == T.overlap_path_ok(x) for x in (GATE, "a\nb", "x" * 400, "x" * 401, "a\x7f", "a\u2029", "", None)))


def own_or_mention():
    """metis-0676 Д2: свой PR — id в ветке, Closes или «часть»; id просто в тексте PR не прячет. Ответ gh и кэш
    планового прохода (A.fetch) дают одно и то же."""
    tmp, home, state, gh, env = make()
    put(home, "metis-pantheon", "metis-0123", touches=[GATE])
    f = [{"path": GATE}]
    gh_prs(gh, "latark/agent-kit", [
        {"number": 1, "headRefName": "a", "body": "После metis-0123 чинит то же место", "files": f},
        {"number": 2, "headRefName": "b", "body": "Closes metis-0123", "files": f},
        {"number": 3, "headRefName": "metis-0123-x", "body": "", "files": f},
        {"number": 4, "headRefName": "d", "body": "часть metis-0123", "files": f},
        {"number": 5, "headRefName": "e", "body": "Closes metis-0456\n\nчасть №123", "files": f},
        {"number": 6, "headRefName": "g", "body": "Closes metis-0456\n\nчасть №1230", "files": f}])
    c = os.path.join(tmp, "c.json")
    A.fetch(c, os.path.join(tmp, "s.json"), T0, ["latark/agent-kit"], env=env)
    cache = {"fetched": T0 - 600, "open_prs": json.load(open(c))["open_prs"]}
    for src in ("gh", "кэш"):
        if src == "кэш":
            open(os.path.join(state, "autoclose-prs.json"), "w").write(json.dumps(cache))
            os.remove(os.path.join(gh, "calls.log"))
        r = pan(env, "task", "overlap", "metis-0123")
        shown = [n for n in range(1, 7) if f"- PR #{n} " in r.stdout]
        check(f"0676 ({src}): упоминание id PR не прячет; ветка, Closes, «часть <id>» и «часть №N» — свой PR",
              r.returncode == 0 and shown == [1, 6], (shown, r.stdout, r.stderr))
        check(f"0676 ({src}): пометка «упоминает metis-0123» — у #1, у чужого #6 её нет",
              f"PR #1 latark/agent-kit (ветка a, упоминает metis-0123): {GATE}" in r.stdout
              and f"PR #6 latark/agent-kit (ветка g, metis-0456): {GATE}" in r.stdout, r.stdout)
        r = pan(env, "task", "ready", "--direction", "metis-pantheon")
        check(f"0676 ({src}): task ready — та же пометка", f"PR #1 (файлы {GATE}, упоминает metis-0123)" in r.stderr
              and f"PR #6 (файлы {GATE})" in r.stderr and "PR #2 " not in r.stderr, r.stderr)
    check("0676: второй круг шёл из кэша, gh не звали", calls(gh) == "", calls(gh))


def gh_env_and_case():
    """metis-0676 Д3: GH_HOST и GH_REPO окна в gh не уходят; имя репозитория в policy.toml — в любом регистре."""
    tmp, home, state, gh, env = make(policy='[merge_repos]\nmetis-pantheon = ["Latark/Agent-Kit"]\n')
    put(home, "metis-pantheon", "metis-0001", status="doing", touches=[GATE])
    gh_prs(gh, "Latark/Agent-Kit", [PR248])
    prs, notes = open_prs(dict(env, GH_HOST="git.example.com", GH_REPO="evil/x"))
    seen = open(os.path.join(gh, "env.log")).read()
    check("0676: GH_HOST и GH_REPO из окружения сняты перед gh", [p["number"] for p in prs] == [248]
          and seen == "host= repo=\n", (prs, notes, seen))
    os.remove(os.path.join(gh, "calls.log"))
    r = pan(env, "task", "set", "metis-0001", "priority=1")
    check("0676: task set без status у задачи уже в doing — gh не зовётся", r.returncode == 0 and calls(gh) == "",
          (r.stderr, calls(gh)))

    def cached(**f):
        rows = [{"number": 77, "branch": "from-cache", "files": [GATE], "ids": [], "closes": []}]
        open(os.path.join(state, "autoclose-prs.json"), "w").write(json.dumps(
            {"fetched": T0 - 600, "open_prs": {"latark/agent-kit": rows}, **f}))
        return open_prs(env)
    prs, notes = cached()
    check("0676: «Latark/Agent-Kit» находит свежий кэш под «latark/agent-kit», gh не нужен",
          [p["number"] for p in prs] == [77] and notes == [] and calls(gh) == "", (prs, notes, calls(gh)))
    prs, notes = cached(errors={"latark/agent-kit": "HTTP 401"})
    check("0676: и ошибку в кэше по нему — тогда сначала gh", [p["number"] for p in prs] == [248] and notes == [], (prs, notes))
    open(os.path.join(gh, "fail"), "w").close()
    from datetime import datetime as _dt
    prs, notes = cached(errors={"latark/agent-kit": "HTTP 401"}, stale={"latark/agent-kit": T0 - 7200})
    check("0676: и время последнего успеха (stale)", [p["number"] for p in prs] == [77] and len(notes) == 1
          and _dt.fromtimestamp(T0 - 7200).strftime("%d.%m %H:%M") in notes[0], (prs, notes))
    for bad in (1e18, 10 ** 400, True, "вчера"):
        prs, notes = cached(fetched=bad)
        check(f"0676: fetched {str(bad)[:12]} — как нет кэша, без падения", prs == [] and len(notes) == 1
              and "кэша планового прохода нет" in notes[0], (prs, notes))
    prs, notes = cached(errors={"latark/agent-kit": "x"}, stale={"latark/agent-kit": 1e18})
    check("0676: stale за краем календаря — «данных по репозиторию нет», без падения", prs == [] and len(notes) == 1
          and "данных по репозиторию нет" in notes[0], (prs, notes))


def slow_gh():
    """metis-0676 Д4: общее время gh на сверку: пять молчащих репозиториев не складывают свои ожидания."""
    repos = [f"acme/r{i}" for i in range(5)]
    tmp, home, state, gh, env = make(policy=f"[merge_repos]\nmetis-pantheon = {json.dumps(repos)}\n")
    open(os.path.join(gh, "slow"), "w").close()
    code = (f"import json, sys, time; sys.path.insert(0, {LIB!r}); import pantheon as P\n"
            "P.overlap_open_prs.__globals__['OVERLAP_BUDGET'] = 8\n"
            "t = time.monotonic(); got = P.overlap_open_prs('metis-pantheon')\n"
            "print(json.dumps([time.monotonic() - t, got]))\n")
    r = subprocess.run([PY311, "-I", "-c", code], env=dict(env, PANTHEON_NOW=str(T0)), capture_output=True, text=True,
                       timeout=200)
    spent, (prs, notes) = json.loads(r.stdout) if r.returncode == 0 else (999, ([], [r.stderr[-300:]]))
    check("0676: медленный gh — вся сверка в пределах общего времени, gh позван дважды (по половине остатка), не пять раз",
          spent < 16 and calls(gh).count("pr list") == 2, (spent, calls(gh)))
    check("0676: репозитории, до которых не дошли, названы, а не пропущены", prs == [] and len(notes) == 5
          and all(repo in n for repo, n in zip(repos, notes, strict=True))
          and all("общее время сверки" in n for n in notes[2:]) and "общее время" not in notes[0], notes)


def ready_once():
    """metis-0693: `task ready` — сбой сверки не роняет список, без touches и для пачек gh не зовётся, общий у
    направлений репозиторий спрашивается один раз."""
    tmp, home, state, gh, env = make(
        policy='[merge_repos]\nmetis-pantheon = ["latark/agent-kit"]\ndemo = ["Latark/Agent-Kit"]\n')
    put(home, "metis-pantheon", "metis-0001")
    put(home, "metis-pantheon", "metis-0002", touches=[GATE])
    p = os.path.join(home, "directions", "metis-pantheon", "tasks", "metis-0002.md")
    text = open(p, encoding="utf-8").read()
    open(p, "w", encoding="utf-8").write(text.replace("type: task", "type: story"))
    gh_prs(gh, "latark/agent-kit", [PR248])
    r = pan(env, "task", "ready")
    check("0693: у задач нет touches, touches только у пачки (story) — gh не зовётся, предупреждений нет",
          r.returncode == 0 and "metis-0001\t" in r.stdout and calls(gh) == "" and "предупреждение" not in r.stderr,
          (r.stdout, r.stderr, calls(gh)))
    code = (f"import sys; sys.path.insert(0, {LIB!r}); import pantheon as P\n"
            "seen = []\nP.task_cmd.__globals__['ready_overlap_lines'] = lambda T, rows: seen.extend(i for i, _ in rows) or []\n"
            "P.main(['task', 'ready'])\nprint('в сверку:', ','.join(seen))\n")
    r = subprocess.run([PY311, "-I", "-c", code], env=dict(env, PANTHEON_NOW=str(T0)), capture_output=True, text=True,
                       timeout=120)
    check("0693: в сверку уходят только задачи, пачка отфильтрована", r.stdout.endswith("в сверку: metis-0001\n"),
          (r.stdout, r.stderr[-300:]))

    open(p, "w", encoding="utf-8").write(text)
    put(home, "demo", "demo-0001", touches=[GATE])
    r = pan(env, "task", "ready")
    check("0693: два направления, один репозиторий (в разном регистре) — gh позван один раз, строка есть у обеих задач",
          r.returncode == 0 and calls(gh).count("pr list") == 1 and "metis-0002: пересечение с PR #248" in r.stderr
          and "demo-0001: пересечение с PR #248" in r.stderr, (r.stderr, calls(gh)))
    plain = r.stdout
    open(os.path.join(gh, "fail"), "w").close()
    r = pan(env, "task", "ready")
    check("0693: gh не ответил — «не проверено» по общему репозиторию один раз", r.returncode == 0
          and r.stderr.count("не проверено") == 1, r.stderr)
    code = (f"import sys; sys.path.insert(0, {LIB!r}); import pantheon as P\n"
            "def boom(*a, **k):\n    raise RuntimeError('сломано')\n"
            "P.task_cmd.__globals__['ready_overlap_lines'] = boom\n"
            "sys.exit(P.main(['task', 'ready']))\n")
    r = subprocess.run([PY311, "-I", "-c", code], env=dict(env, PANTHEON_NOW=str(T0)), capture_output=True, text=True,
                       timeout=120)
    check("0693: сверка упала — task ready с кодом 0, обычный список цел, в stderr одна строка почему",
          r.returncode == 0 and r.stdout == plain and "metis-0002\t" in plain and r.stderr.count("\n") == 1
          and "сверка с открытыми PR не прошла (RuntimeError: сломано)" in r.stderr, (r.returncode, r.stdout, r.stderr))


def main():
    pure()
    cli()
    own_or_mention()
    gh_env_and_case()
    slow_gh()
    ready_once()
    fetch_cache()
    print(f"\n{sum(results)}/{len(results)}")
    sys.exit(0 if all(results) else 1)


if __name__ == "__main__":
    main()
