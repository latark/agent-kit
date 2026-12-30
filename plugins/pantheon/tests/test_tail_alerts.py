#!/usr/bin/env python3
"""metis-0504: хвосты не теряются. Тик (check --quiet) поднимает три тревоги: (а) строка журнала задачи со словами
«хвост / остаток / не сделано / вынесен / позже» без id задачи в строке (в `check` без --quiet — ещё и предупреждение
«внимание», не ошибка); (б) файл knowledge/inbox старше суток без ссылки из задач (findings: 0 — исключение);
(в) directions/*/review-*.md с находкой класса Д без ссылки из задач. Один раз на ключ; первый проход — одна
сводная тревога без перечня (metis-0572).

Запуск: python3 -I plugins/pantheon/tests/test_tail_alerts.py  (код выхода 0 — все прошли)
"""
import json
import os
import subprocess
import sys
import tempfile
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _py311 import PY311  # CLI pantheon — только на Python 3.11+
import atexit as _atexit
import shutil as _shutil

_ROOT = tempfile.mkdtemp(prefix="tail-root-")
tempfile.tempdir = _ROOT
os.environ["TMPDIR"] = _ROOT
_atexit.register(_shutil.rmtree, _ROOT, True)

LIB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lib")
CLI = os.path.join(LIB, "pantheon.py")
RUN_PY = os.path.join(os.path.dirname(CLI), "run.py")  # загрузчик, как bin/pantheon: .pyc (metis-0544)
sys.path.insert(0, LIB)
import tasks as T

T0 = datetime(2026, 10, 24, 12, 0).timestamp()
results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("ok  " if ok else "FAIL") + " " + name + ("" if ok or not detail else f"  [{detail}]"))


def make():
    tmp = os.path.realpath(tempfile.mkdtemp(prefix="tail-test-"))
    home, state, view = (os.path.join(tmp, x) for x in ("pantheon", "state", "view"))
    for d in ("directions/metis-pantheon/tasks", "inbox/tasks"):
        os.makedirs(os.path.join(home, d))
    os.makedirs(os.path.join(tmp, "ai", "knowledge", "inbox"))
    os.makedirs(view)
    open(os.path.join(home, "schedule.toml"), "w").write('primary_host = "mac-a"\n')
    env = {"PATH": os.environ["PATH"], "HOME": tmp, "PANTHEON_HOME": home, "PANTHEON_STATE": state,
           "PANTHEON_VIEW": view, "PANTHEON_HOST": "mac-a", "PANTHEON_DRYRUN": "1", "PANTHEON_NO_NOTIFY": "1",
           "PANTHEON_FAKE_IDLE": "0", "PANTHEON_ALERTS_IN_DRYRUN": "1"}
    return tmp, home, state, env


def run(env, *args, t=T0):
    return subprocess.run([PY311, "-I", RUN_PY, *args], env=dict(env, PANTHEON_NOW=str(t)), capture_output=True,
                          text=True, timeout=300)


def read(p):
    return open(p, encoding="utf-8").read()


def alerts_of(home):
    p = os.path.join(home, "alerts.md")
    return read(p) if os.path.exists(p) else ""


def new(env, text, t=T0):
    return run(env, "task", "new", "--direction", "metis-pantheon", "--title", "Проба", "--text", text, t=t)


def put(path, text, age_h=48):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    open(path, "w", encoding="utf-8").write(text)
    m = T0 - age_h * 3600
    os.utime(path, (m, m))


def lines_with(home, word):
    """Строки тревог со словом, кроме сводной тревоги первого прохода (её проверяют отдельно)."""
    return [ln for ln in alerts_of(home).splitlines() if word in ln and SUMMARY not in ln]


SUMMARY = "хвосты: слежение начато"


def merged_stuck_e2e():
    """metis-1255: PR слит с Closes, пункты не отмечены, задача висит в review — через 3 суток одна тревога «сверка»."""
    tmp6, home6, state6, env6 = make()
    t6 = datetime(2026, 11, 3, 12, 0).timestamp()
    new(env6, "задача", t=t6)
    run(env6, "check", "--quiet", t=t6 + 10)  # первый проход: слежение начато
    p6 = os.path.join(home6, "directions", "metis-pantheon", "tasks", "metis-0001.md")
    put(p6, read(p6).replace("status: todo", "status: review")
        .replace(T.DONE_WHEN_HINT, "тест краснеет на откате\n- [ ] живая проба после выпуска").rstrip("\n")
        + "\n- 2026-11-03 13:00 — плановый проход: PR #422 (latark/agent-kit) слит, неотмечено 2 (пункты 1, 2)\n", age_h=0)
    run(env6, "check", "--quiet", t=t6 + 2 * 86400)
    check("1255: висит 2 сут после слияния — тревоги «сверка» нет", not lines_with(home6, "PR слит больше 3 суток"),
          alerts_of(home6))
    run(env6, "check", "--quiet", t=t6 + 3 * 86400 + 7200)
    got6 = lines_with(home6, "PR слит больше 3 суток")
    check("1255: висит 3 сут — одна тревога с id, PR и текстом неотмеченных пунктов, без «завести задачу»",
          len(got6) == 1 and "metis-0001: PR #422 слит 3 сут назад, неотмечено 2: п.1 «тест краснеет на "
          "откате», п.2 «живая проба после выпуска»" in got6[0] and "завести задачу" not in got6[0], alerts_of(home6))
    run(env6, "check", "--quiet", t=t6 + 4 * 86400)
    bp6 = os.path.join(tmp6, "view", "Доска", "Хвосты.md")
    check("1255: следующий проход тревогу не повторяет; хвост — в STATE/tails.json карточки",
          len(lines_with(home6, "PR слит больше 3 суток")) == 1
          and "PR слит, задача висит" in str(json.loads(read(os.path.join(state6, "tails.json"))).get("metis-0001")),
          alerts_of(home6) + (read(bp6) if os.path.exists(bp6) else ""))
    merged_stuck_hold(env6, state6, t6 + 5 * 86400)


def merged_stuck_hold(env, state, t):
    """metis-1255, Д1: сбой board_merged_open("merged_stuck") — None, check передаёт tail_alert hold=("сверка",): ключ
    «сверка|metis-0001» остаётся в tail-seen.json, и после починки тревога не приходит заново."""
    import importlib.util
    saved = dict(os.environ)
    os.environ.update(env, PANTHEON_NOW=str(t))
    try:
        spec = importlib.util.spec_from_file_location("pantheon_tail_hold", CLI)
        P = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = P
        spec.loader.exec_module(P)
        real = P.board_merged_open
        P.board_merged_open = lambda T, t, fn="merged_open": None if fn == "merged_stuck" else real(T, t, fn)
        for _ in (1, 2):
            try:
                P.check(quiet=True)
            except SystemExit:
                pass
            if P.board_merged_open is not real:
                kept = json.loads(read(os.path.join(state, "tail-seen.json")))
                P.board_merged_open = real
    finally:
        os.environ.clear()
        os.environ.update(saved)
    check("1255 Д1: сбой источника «сверки» — прежний ключ в tail-seen.json не стёрт", "сверка|metis-0001" in kept,
          str(kept))
    check("1255 Д1: после сбоя источник снова читается — тревога не повторяется",
          len(lines_with(env["PANTHEON_HOME"], "PR слит больше 3 суток")) == 1, alerts_of(env["PANTHEON_HOME"]))


def unread_source():
    """metis-0541: папка или файл не прочитались — прежние ключи остаются, после починки тревога не приходит заново."""
    tmp, home, state, env = make()
    inbox = os.path.join(tmp, "ai", "knowledge", "inbox")
    dirp = os.path.join(home, "directions", "metis-pantheon")
    seen_p = os.path.join(state, "tail-seen.json")
    put(os.path.join(inbox, "research-old.md"), "# a\n")
    put(os.path.join(dirp, "review-1-argus.md"), "1. Д a.py:1 долг\n")
    new(env, "задача с хвостом")
    run(env, "task", "set", "metis-0001", "--note", "остался хвост по resume")

    def locked(path, t):
        mode = os.stat(path).st_mode & 0o777
        os.chmod(path, 0)
        try:
            return run(env, "check", "--quiet", t=t)
        finally:
            os.chmod(path, mode)

    locked(inbox, T0 + 5)
    check("0541: первый проход без прочитанного inbox — слежение не начато", not os.path.exists(seen_p))
    run(env, "check", "--quiet", t=T0 + 10)
    before = json.loads(read(seen_p))
    n = len(alerts_of(home).splitlines())
    check("0541: первый проход по всем источникам запомнил все три вида",
          {k.split("|")[0] for k in before} >= {"хвост", "отчёт", "ревью"}, str(before))
    for i, (what, path) in enumerate((("папка inbox", inbox), ("файл ревью", os.path.join(dirp, "review-1-argus.md")),
                                      ("папка задач", os.path.join(dirp, "tasks")))):
        r = locked(path, T0 + 60 * (i + 1))
        kept = json.loads(read(seen_p))
        check(f"0541: {what} не читается — ключи tail-seen.json на месте", set(before) <= set(kept),
              f"{kept} {r.stderr}")
        run(env, "check", "--quiet", t=T0 + 60 * (i + 1) + 30)
        got = [ln for ln in alerts_of(home).splitlines()[n:]
               if "хвост в журнале" in ln or "файл inbox старше" in ln or "ревью с находкой Д" in ln]
        check(f"0541: {what} снова читается — повторной тревоги нет", not got, str(got))


def broken_file():
    """metis-0541, ревью PR 754: один нечитаемый файл держит только свой ключ; долго не читается — тревога."""
    tmp, home, state, env = make()
    dir_a, dir_b = (os.path.join(home, "directions", x) for x in ("metis-pantheon", "zz-other"))
    seen_p = os.path.join(state, "tail-seen.json")
    old = os.path.join(dir_a, "review-1-a.md")
    put(old, "- Д долг\n")
    new(env, "первая")
    new(env, "вторая")
    run(env, "task", "set", "metis-0001", "--note", "остался хвост по resume")
    run(env, "check", "--quiet", t=T0 + 10)
    before = json.loads(read(seen_p))
    os.chmod(old, 0)
    loop = os.path.join(dir_a, "review-2-loop.md")
    os.symlink(loop, loop)
    hidden = os.path.join(dir_a, "review-3-hidden.md")
    put(hidden, "- Д долг\n")
    os.chmod(hidden, 0)
    put(os.path.join(dir_b, "review-4-b.md"), "- Д долг\n")
    run(env, "check", "--quiet", t=T0 + 60)
    check("0541: битый файл в a, новый долг в b — тревога есть", lines_with(home, "review-4-b.md"), alerts_of(home))
    check("0541: ключ долга из битого файла не стёрт", set(before) <= set(json.loads(read(seen_p))), str(before))
    check("0541: один проход без чтения — тревоги о нём нет", not lines_with(home, "придержаны"), alerts_of(home))
    for i in (2, 3, 4):
        run(env, "check", "--quiet", t=T0 + 60 * i)
    got = lines_with(home, "не читается 3 прохода подряд")
    check("0541: три прохода подряд — одна тревога с файлом", len(got) == 1 and "review-2-loop.md" in got[0],
          alerts_of(home))
    os.chmod(old, 0o644)
    os.chmod(hidden, 0o644)
    os.remove(loop)
    run(env, "check", "--quiet", t=T0 + 600)
    check("0541: после починки долг из битого файла назван, прежний — не повторён",
          len(lines_with(home, "review-3-hidden.md:1")) == 1 and not lines_with(home, "review-1-a.md:1"),
          alerts_of(home))

    task = os.path.join(dir_a, "tasks", "metis-0001.md")
    os.chmod(task, 0)
    run(env, "task", "set", "metis-0002", "--note", "остался хвост по очереди", t=T0 + 700)
    run(env, "check", "--quiet", t=T0 + 760)
    check("0541: нечитаемая задача держит свой ключ, хвост другой задачи назван",
          any(k.startswith("хвост|metis-0001:") for k in json.loads(read(seen_p)))
          and lines_with(home, "metis-0002: «"), alerts_of(home))
    os.chmod(task, 0o644)


def bad_counters():
    """metis-1463, ревью PR 754: файл счётчиков не словарём не роняет сверку и перезаписывается."""
    import importlib.util
    tmp, home, state, env = make()
    saved = dict(os.environ)
    os.environ.update(env)
    try:
        spec = importlib.util.spec_from_file_location("pantheon_bad_counts", CLI)
        P = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = P
        spec.loader.exec_module(P)
        p = P.path("svc-unknown.json")
        for bad in ([1], {"qmd": "x"}):
            P.write_json(p, bad)
            ok = P.svc_unknown("qmd", P.SVC_UNKNOWN)
            check(f"1463: svc-unknown.json = {bad} — считается пустым и перезаписан", ok and P.read_json(p) == {"qmd": 1},
                  read(p))
        P.write_json(p, [1])
        check("1463: не словарь и служба отвечает — перезаписан пустым",
              not P.svc_unknown("qmd", 0) and json.loads(read(p)) == {}, read(p))
        P.write_json(p, {"qmd": 2, "gone": 2})
        P.services_sync({"service": []})  # обе выбыли из расписания
        check("1463: служба выбыла из расписания — счёт сброшен", P.read_json(p) == {}, read(p))
        P.write_json(p, {"qmd": 2, "gone": 2})
        check("1463: счёт службы из расписания остаётся", P.svc_forget({"qmd": {}}) == {"qmd"}
              and P.read_json(p) == {"qmd": 2}, read(p))
    finally:
        os.environ.clear()
        os.environ.update(saved)


def file_links():
    """metis-0542: общие имена и даты, строка таблицы, пробелы и точка в конце ссылки, предел чтения."""
    tmp = os.path.realpath(tempfile.mkdtemp(prefix="tail-links-"))
    inbox = os.path.join(tmp, "knowledge", "inbox")

    def orphans(body, *names):
        for n in names:
            put(os.path.join(inbox, n), "# a\n")
        tasks = {"x-0001": ("p", {"id": "x-0001"}, body)}
        got = {os.path.basename(p) for p, _ in T.inbox_orphans(tasks, inbox, T0)}
        for n in names:
            os.remove(os.path.join(inbox, n))
        return got

    generic = ("report.md", "audit.md", "plan.md", "2026-10-26.md", "report-2026-10-26.md")
    got = orphans("2026-10-26 report audit plan report.md audit.md plan.md report-2026-10-26.md", *generic)
    check("0542: общее имя и дата в имени не связаны с задачей только по имени", got == set(generic), str(got))
    got = orphans("см. inbox/report.md и research-qmd-2026-10-26.md", "report.md", "research-qmd-2026-10-26.md")
    check("0542: ссылка с папкой и ссылка на особое имя с датой — связь есть", not got, str(got))
    got = orphans("разбор «Отчёт по теме.md», затем notes-x.md. Ещё memo.md.", "Отчёт по теме.md", "notes-x.md",
                  "memo.md")
    check("0542: имя с пробелами и ссылка с точкой в конце фразы — тревоги нет", not got, str(got))
    check("0542: строка таблицы «| Д |» — долг; «| Б |» — нет",
          T.D_FINDING_RE.match("| Д | a.py:1 долг |") and T.D_FINDING_RE.match("|Д1|x|")
          and not T.D_FINDING_RE.match("| Б | a.py:1 |"))
    put(os.path.join(inbox, "research-huge.md"), "x" * T.READ_CHARS + "\nfindings: 0\n")
    review = os.path.join(tmp, "directions", "metis-pantheon", "review-9-huge.md")
    put(review, "x" * T.READ_CHARS + "\n- Д долг\n")
    got = [os.path.basename(p) for p, _ in T.inbox_orphans({}, inbox, T0)]
    check("0542: файл в одну строку читается до предела: findings: 0 и Д за пределом не видны",
          got == ["research-huge.md"] and T.review_debts({}, tmp, T0) == [(review, None)], str(got))
    put(review, "x\n" * 12000 + "?\n- Д долг\n")
    with open(review, "r+b") as fh:
        fh.seek(24000)
        fh.write(b"\xff")
    os.utime(review, (T0 - 48 * 3600,) * 2)
    got = T.review_debts({}, tmp, T0)
    check("0541: битый байт после 20 КБ не прячет находку Д", got == [(review, 12002)], str(got))


def waits_word():
    """metis-0542: «ждёт вас» из строки журнала не уходит в alerts.md и на доску."""
    tmp, home, state, env = make()
    new(env, "задача")
    os.makedirs(os.path.join(tmp, "view", "Доска"), exist_ok=True)
    run(env, "check", "--quiet", t=T0 + 10)
    run(env, "task", "set", "metis-0001", "--note", "остался хвост: ответ ждёт вас с пятницы", t=T0 + 20)
    run(env, "check", "--quiet", t=T0 + 60)
    board = read(os.path.join(tmp, "view", "Доска", "Хвосты.md"))  # папку создаём до check: без неё файла нет
    got = lines_with(home, "в журнале")
    check("0542: «ждёт вас» из журнала не попадает в alerts.md и Хвосты.md",
          len(got) == 1 and "ждёт-вас" in got[0] and "ждёт вас" not in got[0]  # в шапке alerts.md эти слова есть всегда
          and "ждёт-вас" in board and "ждёт вас с пятницы" not in board, f"{alerts_of(home)} {board}")


def main():
    tmp, home, state, env = make()
    inbox = os.path.join(tmp, "ai", "knowledge", "inbox")
    dirp = os.path.join(home, "directions", "metis-pantheon")
    seen_p = os.path.join(state, "tail-seen.json")

    # --- состояние до первого прохода: по одному кандидату каждого вида и «ссылка есть»
    new(env, "задача с хвостом")                                   # metis-0001
    new(env, "задача с отчётом, разбор research-linked.md")        # metis-0002
    run(env, "task", "set", "metis-0001", "--note", "сделано A; остался хвост по resume", t=T0)
    run(env, "task", "set", "metis-0002", "--note", "остаток вынесен в metis-0001", t=T0)
    put(os.path.join(inbox, "research-old.md"), "---\nfindings: 3\n---\n# a\n")
    put(os.path.join(inbox, "research-zero.md"), "---\nfindings: 0\n---\n# a\n")
    put(os.path.join(inbox, "research-linked.md"), "# a\n")
    put(os.path.join(inbox, "research-young.md"), "# a\n", age_h=1)
    put(os.path.join(dirp, "review-1-argus.md"), "Вердикт: принять\n- С заметка\n- Д · a.py:1 долг\n")
    put(os.path.join(dirp, "review-2-argus.md"), "Вердикт: принять\n- Б a.py:1 блокер\nДобавь Д3 в текст\n")
    put(os.path.join(dirp, "review-3-linked.md"), "1. Д a.py:1 долг\n")
    new(env, "из review-3-linked.md заведена")                     # metis-0003

    r = run(env, "check", "--quiet", t=T0 + 10)
    seen = json.loads(read(seen_p)) if os.path.exists(seen_p) else None
    check("первый проход: тревог по хвостам нет, всё запомнено в tail-seen.json",
          r.returncode == 0 and seen is not None and not lines_with(home, "в журнале") and not lines_with(home, "inbox")
          and not lines_with(home, "ревью") and any("research-old" in k for k in seen), (r.stderr, alerts_of(home), seen))
    summ = [ln for ln in alerts_of(home).splitlines() if SUMMARY in ln]
    check("0572: первый проход не молчит — одна сводная тревога: сколько всего и по видам, где список; без перечня",
          len(summ) == 1 and seen is not None and f"уже есть {len(seen)} —" in summ[0]
          and "хвост в журнале без задачи 1" in summ[0] and "ревью с находкой Д без задачи 1" in summ[0]
          and "Доска/Хвосты.md" in summ[0] and "metis-0001" not in alerts_of(home)
          and "research-old" not in alerts_of(home), (summ, seen))
    check("первый проход: кандидаты записаны, а findings: 0, ссылка, моложе суток, не-Д и ссылка из задач — нет",
          seen is not None and any("metis-0001" in k for k in seen) and any("review-1-argus" in k for k in seen)
          and not any(x in k for k in seen for x in ("research-zero", "research-linked", "research-young", "review-2",
                                                      "review-3", "metis-0002")), seen)

    # --- новое на втором проходе: по одному на каждый вид
    new(env, "ещё задача", t=T0 + 20)                              # metis-0004
    run(env, "task", "set", "metis-0004", "--note", "не сделано: кэш, позже", t=T0 + 30)
    put(os.path.join(inbox, "research-new.md"), "# b\n")
    put(os.path.join(dirp, "review-4-argus.md"), "x\n\n  * **Д** tasks.py:9 долг\n")
    run(env, "check", "--quiet", t=T0 + 60)
    a = alerts_of(home)
    check("новые: хвост без id — тревога с id задачи и строкой журнала",
          len(lines_with(home, "в журнале")) == 1 and "metis-0004" in lines_with(home, "в журнале")[0]
          and "не сделано: кэш, позже" in a and "metis-0001" not in a, a)
    check("новые: файл inbox — тревога с путём; прежние, findings: 0, ссылка, моложе суток молчат",
          len(lines_with(home, "inbox")) == 1 and "research-new.md" in a and "research-old" not in a
          and "research-zero" not in a and "research-linked" not in a and "research-young" not in a, a)
    check("новые: ревью с Д — тревога с путём и строкой (3); Б без Д, Д3 в тексте и ссылка из задач молчат",
          len(lines_with(home, "ревью")) == 1 and "review-4-argus.md:3" in a and "review-1" not in a
          and "review-2" not in a and "review-3" not in a, a)

    # --- второй проход не повторяет
    n = len(a.splitlines())
    run(env, "check", "--quiet", t=T0 + 120)
    check("второй проход: тот же набор — тревоги не повторяются, сводная тоже",
          len(alerts_of(home).splitlines()) == n and sum(SUMMARY in ln for ln in alerts_of(home).splitlines()) == 1)

    # --- ссылка появилась: тревоги нет и ключ уходит из файла
    new(env, "разбор research-new.md и review-4-argus.md", t=T0 + 130)  # metis-0005
    run(env, "check", "--quiet", t=T0 + 140)
    seen = json.loads(read(seen_p))
    check("ссылка из задачи есть: новых тревог нет, ключи исчезли из tail-seen.json",
          len(alerts_of(home).splitlines()) == n and not any("research-new" in k or "review-4" in k for k in seen), seen)

    # --- в check без --quiet это предупреждение, не ошибка
    r = run(env, "check", t=T0 + 150)
    check("check без --quiet: «внимание · metis-0004: хвост…», это не ОШИБКА",
          "внимание · metis-0004: хвост в журнале без задачи" in r.stdout
          and not any("хвост" in ln for ln in r.stdout.splitlines() if ln.startswith("ОШИБКА")), r.stdout[-600:])

    # --- испорченный seen — как первый проход
    put(os.path.join(inbox, "research-after-break.md"), "# c\n")
    open(seen_p, "w", encoding="utf-8").write("не json")
    run(env, "check", "--quiet", t=T0 + 200)
    check("испорченный tail-seen.json — запомнено заново, без перечня, одна новая сводная тревога",
          "after-break" not in alerts_of(home) and "after-break" in read(seen_p)
          and sum(SUMMARY in ln for ln in alerts_of(home).splitlines()) == 2)

    # --- больше 12 за проход: 12 + «и ещё», остаток — следующим проходом
    for i in range(14):
        put(os.path.join(inbox, f"research-many-{i:02d}.md"), "# m\n")
    n0 = len(lines_with(home, "inbox"))
    counts = []   # metis-1405: сколько строк прибавил каждый проход — предел TAIL_SHOWN виден только по проходам
    for dt in (300, 360, 420):
        run(env, "check", "--quiet", t=T0 + dt)
        counts.append(len(lines_with(home, "inbox")) - n0)
    check("14 новых файлов: за первый проход не больше 12 строк (TAIL_SHOWN), вторым — остальные 2, третьим — ничего",
          counts == [12, 14, 14], counts)
    ls = lines_with(home, "inbox")[n0:]
    # metis-1382: файл inbox — своя строка со свёрткой (alert_fold по файлу), а не одна на проход: 12 строк первым
    # проходом (TAIL_SHOWN), оставшиеся 2 — вторым, третий проход новых строк не даёт, «и ещё» в строках файлов нет
    check("14 новых файлов: каждый назван одной строкой — 12 первым проходом, 2 вторым, третий проход молчит",
          len(ls) == 14 and not any("и ещё" in ln for ln in ls) and len(lines_with(home, "inbox")[n0:]) == 14
          and all(sum(f"research-many-{i:02d}.md" in ln for ln in ls) == 1 for i in range(14)), ls)

    # --- чистые функции
    def mk(tid, body):
        return {tid: ("p", {"id": tid, "type": "task", "status": "todo"}, body)}

    def tl(body):
        return T.tail_lines(mk("x-0001", body), T0)

    j = "\n## Журнал\n\n- 2026-10-24 11:00 — агент: {}\n"
    check("tail_lines: каждое слово хвоста находится",
          all(tl(j.format(w)) for w in ("остался хвост", "Остаток не берём", "не сделано X", "вынесен позже", "потом, позже")))
    def tl2(text):
        return T.tail_lines(
            {"x-0001": ("p", {"id": "x-0001", "type": "task", "status": "todo"}, "\n## Журнал\n\n- 2026-10-24 11:00 — агент: " + text + "\n"),
             "metis-0009": ("p", {"id": "metis-0009", "type": "task", "status": "todo"}, "")}, T0)

    check("tail_lines: review-113, x86-64, свой id, несуществующий id — тревога; настоящий чужой id — гасит",
          all(tl2(x) for x in ("остаток из review-113-argus.md", "хвост на x86-64", "остаток: заведу metis-9999"))
          and not tl2("остаток вынесен в metis-0009") and not tl2("остаток: review-113, дальше metis-0009"))
    check("tail_lines: id задачи в строке гасит; слова без хвоста, actor check, старая и не-журнальная строки — нет",
          not tl2("остаток вынесен в metis-0009") and not tl(j.format("всё готово"))
          and not tl("\n## Журнал\n\n- 2026-10-24 11:00 — check: остаток\n")
          and not tl("\n## Журнал\n\n- 2026-10-01 11:00 — агент: остаток\n")
          and not tl("\nхвост в тексте, не в журнале\n\n## Журнал\n\n- 2026-10-24 11:00 — агент: создана\n"))
    # --- metis-0572: ложные хвосты не считаются, погашение строкой, часть-PR, доска
    def tl3(lines, status="todo", extra=None, own="x-0001"):
        body = "\n## Журнал\n\n" + "".join(f"- 2026-10-24 {h} — агент: {x}\n" for h, x in lines)
        ts = {own: ("p", {"id": own, "type": "task", "status": status}, body),
              "metis-0366": ("p", {"id": "metis-0366", "type": "task", "status": "todo"}, ""),
              "metis-0367": ("p", {"id": "metis-0367", "type": "task", "status": "todo"}, ""),
              "athena-0366": ("p", {"id": "athena-0366", "type": "task", "status": "todo"}, "")}
        ts.update(extra or {})
        return T.tail_lines(ts, T0)

    check("0572: строка открытой задачи о ней самой (её id) — не хвост; у закрытой — хвост",
          not tl3([("10:00", "остаток в x-0001")]) and tl3([("10:00", "остаток в x-0001")], status="done"))
    check("0572: остаток закрыт позже в той же задаче — не хвост; позже строка без слов закрытия — хвост",
          not tl3([("10:00", "остался хвост"), ("11:00", "остаток закрыт")])
          and tl3([("10:00", "остался хвост"), ("11:00", "работаю дальше")])
)
    check("0572: закрыт ПЕРЕД хвостом — хвост остаётся (порядок строк журнала)",
          tl3([("09:00", "остаток закрыт"), ("10:00", "остался хвост")]))
    check("0572: id без префикса: «0367» — одна задача, гасит; «0366» — две (metis, athena), не гасит; свой номер не гасит",
          not tl3([("10:00", "хвост → 0367")]) and tl3([("10:00", "хвост → 0366")])
          and tl3([("10:00", "хвост → 0001")], own="x-0001") and tl3([("10:00", "хвост 12 штук")]))
    check("0572: «не задача: …» в самой строке гасит хвост",
          not tl3([("10:00", "остаток, не задача: шум")]) and tl3([("10:00", "остаток, шум")]))
    check("0572: «из ревью …» в начале строки открытой задачи — находки дописаны в неё саму, не хвост",
          not tl3([("10:00", "из ревью PR #154 (область: роли): Д2 не сделано Codex")])
          and not tl3([("10:00", "23.10 22:1x из review-111-argus-b3: обёртка без хвоста")])
          and not tl3([("10:00", "Из ревью 154: остаток")], status="waiting"))
    check("0572: «из ревью» у закрытой задачи и не в начале строки — хвост",
          tl3([("10:00", "из ревью PR #154: Д2 не сделано")], status="done")
          and tl3([("10:00", "остаток из ревью PR #154")])
          and tl3([("10:00", "23.10 остаток из review-111")]) and tl3([("10:00", "из ревьюера: остаток")]))
    check("0572: «остаток недели / лимита / дня» — запас, не хвост; «остаток:» и другое слово хвоста в строке — хвост",
          not tl3([("10:00", "у разработчика (владелец: израсходовать остаток недели)")])
          and not tl3([("10:00", "остатка лимита хватит")]) and not tl3([("10:00", "Остаток дня — на ревью")])
          and tl3([("10:00", "остаток: тест смысла")]) and tl3([("10:00", "остаток недели, хвост по resume")]))
    check("0572: остаток времени/денег с любой формой слова — не хвост («остатком недели», «остатков лимита», «остаток месяца / "
          "бюджета / токенов / минут / часов / времени»)",
          not any(tl3([("10:00", x)]) for x in (
              "остатком недели хватит", "остатков лимита хватит", "остаток месяца", "остаток бюджета", "остаток токенов",
              "остаток минут", "остаток часов", "остаток часа", "остаток времени", "остатка дня", "остаток дней",
              "остаток дню", "остаток недель", "остатком минуты")))
    check("0572: «остаток временных файлов», «остаток часть тестов», «остатки тестов» — хвост (узкие основы)",
          all(tl3([("10:00", x)]) for x in ("остаток временных файлов уберу", "остаток часть тестов", "остатки тестов",
                                            "остаток частями", "остаток недельного плана перенесён",
                                            "остаток минутной проверки", "остаток дневного прогона",
                                            "остаток бюджетного модуля", "остаток токенизатора", "остаток лимитного теста",
                                            "остаток месячного отчёта")))
    check("0572: позже строка «→ <id>» или «не задача: …» гасит прежние хвосты задачи; обычная строка — нет",
          not tl3([("10:00", "остался хвост"), ("11:00", "→ metis-0367")])
          and not tl3([("10:00", "остался хвост"), ("11:00", "не задача: шум")])
          and tl3([("10:00", "остался хвост"), ("11:00", "дальше работаю")]))

    def part(lines, status="doing", t=T0):
        body = "\n## Журнал\n\n" + "".join(f"- 2026-10-{d} {h} — {a}: {x}\n" for d, h, a, x in lines)
        return T.part_stalled({"x-0001": ("p", {"id": "x-0001", "type": "task", "status": status}, body)}, t)

    note = "PR #155 (agent-kit) слит, в теле «часть» — задача не закрыта"
    check("0572: часть-PR: задача открыта, запись слияния старше 24 ч и последняя — тревога",
          part([("23", "10:00", "плановый проход", note)]))
    check("0572: часть-PR: моложе 24 ч, есть позже запись агента, задача закрыта — тревоги нет",
          not part([("24", "10:00", "плановый проход", note)]) and not part(
              [("23", "10:00", "плановый проход", note), ("23", "12:00", "агент", "взял в работу")])
          and not part([("23", "10:00", "плановый проход", note)], status="done")
          and not part([("23", "10:00", "плановый проход", "PR #5 (r) слит, закрыта")]))
    tmp2, home2, state2, env2 = make()
    new(env2, "задача", t=T0)
    run(env2, "task", "set", "metis-0001", "--note", "остался хвост", t=T0)
    os.makedirs(os.path.join(tmp2, "view", "Доска"), exist_ok=True)
    run(env2, "check", "--quiet", t=T0 + 10)
    bp = os.path.join(tmp2, "view", "Доска", "Хвосты.md")
    check("0572: Доска/Хвосты.md пишется и на первом проходе (тревоги нет): хвост виден владельцу",
          os.path.exists(bp) and "metis-0001" in read(bp) and "остался хвост" in read(bp)
          and not lines_with(home2, "в журнале"), read(bp) if os.path.exists(bp) else "нет файла")
    run(env2, "task", "set", "metis-0001", "--note", "→ metis-0001-x; не задача: шум", t=T0 + 20)
    run(env2, "check", "--quiet", t=T0 + 30)
    check("0572: после строки «не задача: …» Хвосты.md пустеет, файл не попадает на доску как карточка",
          "Нет — всё в порядке" in read(bp), read(bp))

    tmp3, home3, state3, env3 = make()
    new(env3, "задача без хвоста", t=T0)
    run(env3, "check", "--quiet", t=T0 + 10)
    check("0572: первый проход без хвостов — сводной тревоги нет, tail-seen.json пустой",
          SUMMARY not in alerts_of(home3) and os.path.exists(os.path.join(state3, "tail-seen.json"))
          and json.loads(read(os.path.join(state3, "tail-seen.json"))) == {}, alerts_of(home3))

    # 0572 (Д3): разное число хвостов по видам — счёт в сводной тревоге по виду, а не «всегда 1»
    tmp4, home4, state4, env4 = make()
    inbox4 = os.path.join(tmp4, "ai", "knowledge", "inbox")
    for i in range(3):
        new(env4, f"задача {i}", t=T0)
        run(env4, "task", "set", f"metis-000{i + 1}", "--note", "остался хвост", t=T0)
    for i in range(2):
        put(os.path.join(inbox4, f"research-n{i}.md"), "# a\n")
    put(os.path.join(home4, "directions", "metis-pantheon", "review-9-argus.md"), "- Д · a.py:1 долг\n")
    run(env4, "check", "--quiet", t=T0 + 10)
    s4 = [ln for ln in alerts_of(home4).splitlines() if SUMMARY in ln]
    check("0572: сводная тревога считает по видам: хвост 3, файл inbox 2, ревью 1, всего 6",
          len(s4) == 1 and "уже есть 6 —" in s4[0] and "хвост в журнале без задачи 3" in s4[0]
          and "файл inbox старше суток без задачи разбора 2" in s4[0] and "ревью с находкой Д без задачи 1" in s4[0], s4)

    # 0572 (Д3): запись tail-seen.json упала — сводной тревоги нет (следующий проход снова первый), тик не падает молча
    tmp5, home5, state5, env5 = make()
    new(env5, "задача", t=T0)
    run(env5, "task", "set", "metis-0001", "--note", "остался хвост", t=T0)
    os.makedirs(os.path.join(state5, "tail-seen.json"))  # папка на месте файла: чтение и запись — OSError
    r5 = run(env5, "check", "--quiet", t=T0 + 10)
    check("0572: запись tail-seen.json упала — сводной тревоги «слежение начато» нет",
          SUMMARY not in alerts_of(home5), (r5.returncode, r5.stderr[-300:], alerts_of(home5)))

    new(env2, "вторая", t=T0 + 40)
    run(env2, "check", "--quiet", t=T0 + 50)
    pt = os.path.join(home2, "directions", "metis-pantheon", "tasks", "metis-0002.md")
    put(pt, read(pt) + "- 2026-10-22 10:00 — плановый проход: PR #155 (agent-kit) слит, в теле «часть» — задача не закрыта\n", age_h=0)
    run(env2, "check", "--quiet", t=T0 + 60)
    check("0572: часть-PR без движения >24 ч — тревога «слит с «часть»» один раз и строка в Хвосты.md",
          len(lines_with(home2, "слит с «часть»")) == 1 and "metis-0002" in lines_with(home2, "слит с «часть»")[0]
          and "слит с «часть»" in read(bp), alerts_of(home2))
    with_part = read(pt)
    put(pt, with_part.replace("в теле «часть» — задача не закрыта", "задача не закрыта"), age_h=0)
    run(env2, "check", "--quiet", t=T0 + 60)
    put(pt, with_part, age_h=0)
    run(env2, "check", "--quiet", t=T0 + 61)
    check("1025: задача «часть» выпала из набора и вернулась — новой строки нет",
          len(lines_with(home2, "слит с «часть»")) == 1, alerts_of(home2))

    # metis-0615 п. 5: «часть» без неотмеченных пунктов — строка в Хвосты.md сразу, а не молчание
    empty = "PR слит с «часть», а неотмеченных пунктов «Готово, когда» нет** — metis-0002"
    check("0615: часть-PR, а пунктов остатка нет (одна заглушка) — строка в Хвосты.md и «Хвост» карточки, без тревоги",
          empty in read(bp) and "PR слит с «часть», остаток не записан" in str(
              json.loads(read(os.path.join(state2, "tails.json"))).get("metis-0002"))
          and not lines_with(home2, "неотмеченных пунктов"), read(bp))

    def pni(crit, status="doing", note_line=note):
        body = ("Готово, когда:\n" + "".join(f"- [{'x' if ok else ' '}] {x}\n" for ok, x in crit)
                + "\n## Журнал\n\n- 2026-10-24 11:00 — плановый проход: " + note_line + "\n")
        return T.part_no_items({"x-0001": ("p", {"id": "x-0001", "type": "task", "status": status}, body)})
    check("0615: part_no_items — без пунктов, все отмечены, одна заглушка → строка; сразу, без 24 ч",
          pni([]) and pni([(True, "а")]) and pni([(False, T.DONE_WHEN_HINT)])
          and pni([])[0] == ("x-0001", "- 2026-10-24 11:00 — плановый проход: " + note))
    check("0615: part_no_items — есть неотмеченный пункт, задача закрыта, «часть» не было — нет",
          not pni([(False, "остаток")]) and not pni([(True, "а"), (False, "б")]) and not pni([], status="done")
          and not pni([], note_line="PR #5 (r) слит, закрыта"))
    run(env2, "task", "set", "metis-0002", "--note", "остаток впишу пунктом", t=T0 + 62)
    pt_text = read(pt).replace(T.DONE_WHEN_HINT, "второй шаг остатка")
    put(pt, pt_text, age_h=0)
    run(env2, "check", "--quiet", t=T0 + 64)
    check("0615: пункт остатка вписан — строки «часть … пунктов нет» в Хвосты.md больше нет", empty not in read(bp), read(bp))

    # metis-0583: застой doing/review — без записи в журнале дольше 2 суток; в Хвосты.md, без тревоги
    def stl(lines, status="doing", updated="2026-10-20T10:00:00"):
        body = "\n## Журнал\n\n" + "".join(f"- 2026-10-{d} {h} — {a}: {x}\n" for d, h, a, x in lines)
        return T.stalled({"x-0001": ("p", {"id": "x-0001", "type": "task", "status": status, "updated": updated}, body)}, T0)
    check("0583: застой — doing и review, последняя запись старше 2 суток; запись check движением не считается",
          stl([("21", "10:00", "агент", "взял")]) == [("x-0001", "doing", 3)]
          and stl([("21", "10:00", "агент", "взял")], status="review") == [("x-0001", "review", 3)]
          and stl([("21", "10:00", "агент", "взял"), ("24", "10:00", "check", "сверка")]) == [("x-0001", "doing", 3)],
          str(stl([("21", "10:00", "агент", "взял")])))
    check("0583: не застой — свежая запись (<2 сут), todo/waiting/done; без журнала — по updated",
          not stl([("22", "13:00", "агент", "взял")]) and not stl([("21", "10:00", "агент", "x")], status="todo")
          and not stl([("21", "10:00", "агент", "x")], status="waiting") and not stl([("21", "10:00", "агент", "x")], status="done")
          and not stl([], updated="2026-10-23T12:00:00") and stl([], updated="2026-10-20T12:00:00"))
    new(env2, "третья", t=T0 - 5 * 86400)
    run(env2, "task", "set", "metis-0003", "status=doing", "mode=single", t=T0 - 5 * 86400)
    before = len(alerts_of(home2).splitlines())
    run(env2, "check", "--quiet", t=T0 + 70)
    r = run(env2, "check", t=T0 + 80)
    check("0583: застой — строка в Хвосты.md и в сводке check, тревоги нет",
          "застой doing/review** — metis-0003: doing, без записи в журнале 5 сут" in read(bp)
          and "внимание · застой: 1 задач" in r.stdout and "metis-0003" in r.stdout
          and not any("metis-0003" in x for x in alerts_of(home2).splitlines()[before:]), read(bp) + r.stdout[-600:])
    run(env2, "task", "set", "metis-0003", "--note", "жду живой проверки", t=T0 + 90)
    run(env2, "check", "--quiet", t=T0 + 100)
    check("0583: запись хода в журнал гасит застой", "metis-0003" not in read(bp), read(bp))

    dr = T.D_FINDING_RE
    check("D_FINDING_RE: «- Д ·», «1. Д —», «**Д**», «Д:», «- Д3 a», «Д1.», «**Д2** —» — да; «Д3б», «Добавь», «Б», «Дифф» — нет",
          all(dr.match(x) for x in ("- Д · a:1 x", "1. Д — a", "  * **Д** a", "Д: a", "- Д a", "- Д3 a", "Д1. a", "**Д2** — a", "- **Д12** a"))
          and not any(dr.match(x) for x in ("Д3б a", "Добавь Д", "- Б a", "Дифф 1", "Д", "- Д")))

    # metis-0540: моложе суток — не долг; ссылка по имени без расширения (stem) — ссылка есть
    tmp7 = os.path.realpath(tempfile.mkdtemp(prefix="tail-debts-"))
    for name, age in (("review-old.md", 48), ("review-young.md", 1), ("review-stem.md", 48)):
        put(os.path.join(tmp7, "directions", "metis-pantheon", name), "- Д · a.py:1 долг\n", age_h=age)
    debts = [os.path.basename(p) for p, _ in T.review_debts(mk("x-0001", "разбор review-stem заведён"), tmp7, T0)]
    check("0540: review_debts — свежее ревью (моложе суток) и ссылка без расширения не долг, старое без ссылки — долг",
          debts == ["review-old.md"], debts)

    print(f"\n{sum(results)}/{len(results)}")
    sys.exit(0 if all(results) else 1)


if __name__ == "__main__":
    merged_stuck_e2e()  # до main: main печатает итог по results и выходит
    unread_source()
    broken_file()
    bad_counters()
    file_links()
    waits_word()
    main()
