#!/usr/bin/env python3
"""Зоны недельного лимита (план трения 13.12, п. 1 / решение владельца 14.12): темп выше линии не стопорит фон, пока до
потолка владельца далеко.

Запуск: python3 -I plugins/pantheon/tests/test_limit_zones.py  (код выхода 0 — все прошли)
- зелёная — неделя ≤ линии + warn_pp; жёлтая — выше, но ниже порога красной; красная — от red_pct (65 по умолчанию,
  [limits] red_pct) или hard_pct (85); потолок владельца [limits.owner_cap] опускает порог до pct − 10 (60 → 50),
  выше red_pct не поднимает; stop_pp больше не читается;
- 28.11: неделя 23 % при линии 14 % — жёлтая, autostart, wake и respawn идут; 66 % и 86 % — красная, отказ;
- жёлтая: одна строка журнала в день «идём быстрее нормы: …» без уведомления; красная — строка владельцу с
  уведомлением, тоже раз в день;
- `pantheon task set <id> --note` с заметкой «красная зона … очередь не беру» в карточку не пишет: одна строка журнала
  «очередь <направление> стоит: …» в день на направление; обычная заметка — в карточку; поля меняются и без заметки.
Мутанты внутри теста (подмена исходника, MUTANTS): каждый откат правила роняет набор.
"""
import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _py311 import PY311  # noqa: E402  — Python 3.11+ и PANTHEON_TEST=1

ROOT = os.path.realpath(tempfile.mkdtemp(prefix="limit-zones-"))
tempfile.tempdir = ROOT
os.environ["TMPDIR"] = ROOT
PLUGIN = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LIB = os.path.join(PLUGIN, "lib")
WEEK = 7 * 86400
T0 = datetime(2026, 10, 15, 14, 0).timestamp()  # четверг, день: ночь и вечер не мешают
RESETS = T0 + 0.86 * WEEK  # линия недели в T0 — 14 %
DIR = "metis-pantheon"
PARK = "28.11: красная зона недели (23 % при линии 14,1 %) — без слова владельца очередь не беру"
results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"  [{str(detail)[:800]}]"))


def setup(tag):
    """Свои HOME, PANTHEON, STATE до загрузки pantheon.py: константы модуля берутся из окружения при загрузке."""
    d = os.path.join(ROOT, tag)
    home, pan, state = (os.path.join(d, x) for x in ("home", "pantheon", "state"))
    for p in (os.path.join(home, ".local", "state", "claude-statusline"), os.path.join(pan, "directions", DIR, "tasks"),
              os.path.join(pan, "inbox", "tasks"), os.path.join(state, "owner-log")):
        os.makedirs(p, exist_ok=True)
    open(os.path.join(pan, "directions.toml"), "w").write(f'[[direction]]\nname = "{DIR}"\nproject = "Пантеон"\n')
    os.environ.update({"HOME": home, "PANTHEON_HOME": pan, "PANTHEON_STATE": state, "PANTHEON_HOST": "mac-a",
                       "PANTHEON_SCHEDULE_DEFAULTS": os.devnull, "PANTHEON_FAKE_AC": "1", "PANTHEON_FAKE_BATT": "100",
                       "PANTHEON_FAKE_IDLE": "0", "PANTHEON_NO_NOTIFY": "1", "PANTHEON_GH": "/usr/bin/false",
                       "PANTHEON_NOW": str(T0)})
    for k in ("PANTHEON_DRYRUN", "PANTHEON_FAKE_LIMIT", "PANTHEON_ROLE", "PANTHEON_SESSION", "PANTHEON_TMP"):
        os.environ.pop(k, None)
    return home, pan, state


def sched(pan, extra=""):
    open(os.path.join(pan, "schedule.toml"), "w").write('primary_host = "mac-a"\n' + extra)


def snap(home, used, t=T0, resets=RESETS):
    sl = os.path.join(home, ".local", "state", "claude-statusline")
    open(os.path.join(sl, "five-hour"), "w").write(f"10 {t + 3600:.0f} {t:.0f}\n")
    open(os.path.join(sl, "seven-day"), "w").write(f"{used!r} {resets:.0f} {t:.0f}\n")


def alerts(pan):
    try:
        return open(os.path.join(pan, "alerts.md"), encoding="utf-8").read().splitlines()
    except OSError:
        return []


def zone_cases(P, N, home, pan, out):
    sched(pan)
    snap(home, 23.0)
    m = N.measure(T0)
    out("28.11: неделя 23 % при линии 14 % — жёлтая, порог красной 65", m["zone"] == "yellow"
        and abs(m["line"] - 14) < 1e-6 and m["red_pct"] == 65, m)
    for kind in ("autostart", "wake", "respawn"):
        got = N.gate(kind, T0, heavy=0)
        out(f"жёлтая днём: {kind} идёт", got == (True, ""), got)
    sched(pan, "[limits]\nstop_pp = 5\n")
    out("stop_pp из schedule.toml больше не делает красную", N.measure(T0)["zone"] == "yellow", N.measure(T0))
    sched(pan)
    for used, want in ((15.9, "green"), (16.1, "yellow"), (64.9, "yellow"), (65.0, "red"), (66.0, "red"),
                       (86.0, "red")):
        snap(home, used)
        out(f"неделя {used} % при линии 14 % → {want}", N.measure(T0)["zone"] == want, N.measure(T0))
    snap(home, 66.0)
    ok, why = N.gate("autostart", T0, heavy=0)
    out("66 %: autostart — отказ «красная зона», порог 65 в причине", not ok and why.startswith("красная зона")
        and "65 %" in why and "66 %" in why, why)
    ok, why = N.gate("respawn", T0)
    out("66 %: respawn днём — отказ", not ok and why.startswith("красная зона"), why)
    snap(home, 86.0)
    ok, why = N.gate("wake", T0, heavy=0)
    out("86 %: wake — отказ «красная зона»", not ok and why.startswith("красная зона"), why)
    sched(pan, "[limits]\nred_pct = 90\n")
    snap(home, 86.0)
    m = N.measure(T0)
    out("red_pct 90: 86 % — красная по hard_pct 85, порог в замере 85", m["zone"] == "red" and m["red_pct"] == 85, m)
    snap(home, 84.0)
    out("red_pct 90: 84 % — жёлтая", N.measure(T0)["zone"] == "yellow", N.measure(T0))
    sched(pan, "[limits]\nred_pct = 40\n")
    snap(home, 41.0)
    out("red_pct 40 из schedule.toml: 41 % — красная", N.measure(T0)["zone"] == "red", N.measure(T0))
    snap(home, 39.0)
    out("red_pct 40: 39 % — жёлтая", N.measure(T0)["zone"] == "yellow", N.measure(T0))
    sched(pan, '[limits.owner_cap]\npct = 60\ndecision = "zeus-x"\n')
    snap(home, 50.0)
    m = N.measure(T0)
    out("потолок 60 → red_pct 50: 50 % — красная", m["zone"] == "red" and m["red_pct"] == 50, m)
    snap(home, 49.9)
    out("потолок 60: 49,9 % — жёлтая", N.measure(T0)["zone"] == "yellow", N.measure(T0))
    sched(pan, '[limits.owner_cap]\npct = 90\ndecision = "zeus-x"\n')
    snap(home, 66.0)
    m = N.measure(T0)
    out("потолок 90 порог не поднимает: 66 % — красная, порог 65", m["zone"] == "red" and m["red_pct"] == 65, m)
    sched(pan, '[limits.owner_cap]\npct = 75\ndecision = "zeus-x"\nsince = "2026-10-16"\n')
    snap(home, 60.0)
    out("потолок ещё не действует (since завтра): 60 % — жёлтая, порог 65",
        N.measure(T0)["zone"] == "yellow" and N.measure(T0)["red_pct"] == 65, N.measure(T0))


def watch_cases(P, N, home, pan, out):
    calls = []
    P.notify_soon = lambda key, text, **k: calls.append(key)
    sched(pan)
    snap(home, 23.0)
    N.watch([], [], {}, T0)
    N.watch([], [], {}, T0 + 600)
    want = ("журнал: идём быстрее нормы: неделя 23 % при линии 14 % (запас +9 п.п., красная с 65 %) — жёлтая зона, "
            "фоновые запуски идут")
    got = [x for x in alerts(pan) if "быстрее нормы" in x]
    out("жёлтая: одна строка журнала за день, без уведомления", len(got) == 1 and got[0].endswith(want)
        and "limit-zone-yellow" not in calls, (got, calls))
    snap(home, 40.0, t=T0 + 86400)  # линия через сутки ≈ 28,3 %: снова жёлтая
    os.environ["PANTHEON_NOW"] = str(T0 + 86400)
    N.watch([], [], {}, T0 + 86400)
    got = [x for x in alerts(pan) if "быстрее нормы" in x]
    out("жёлтая: на другой день — вторая строка", len(got) == 2, got)
    snap(home, 66.0, t=T0 + 86400 + 600)
    N.watch([], [], {}, T0 + 86400 + 600)
    N.watch([], [], {}, T0 + 86400 + 900)
    red = [x for x in alerts(pan) if "зона красная" in x]
    out("красная: строка владельцу (без пометки журнала) и одно уведомление", len(red) == 1
        and "журнал:" not in red[0] and "65 %" in red[0] and calls.count("limit-zone-red") == 1, (red, calls))
    os.environ["PANTHEON_NOW"] = str(T0)


def route_cases(P, N, out):
    R = P.notify_mod()
    m = {"used": 23.0, "line": 14.1, "over": 8.9, "red_pct": 65.0}
    out("строка жёлтой — вид журнала «темп недели выше нормы»",
        R.alert_route(N.yellow_line(m), False, "night") == ("journal", "темп недели выше нормы"), N.yellow_line(m))
    line = f"очередь {DIR} стоит: красная зона недельного лимита — заметки о стоянке в карточки не пишутся"
    out("строка стоянки очереди — вид журнала", R.alert_route(line, False, "night")[0] == "journal")
    out("строка красной зоны — владельцу", R.alert_route("Недельный лимит: 66 % при пороге красной 65 % (линия 14 %) — "
                                                         "зона красная: новых фоновых запусков нет, идущие работают",
                                                         False, "night")[0] == "owner")


PARKED = (PARK, "красная зона недели — новую работу не беру", "красная зона лимита недели: очередь направления стоит",
          "ждёт решения по пачке abc-0001 (красная зона недели, вопрос Зевсу 28.11)",
          "ждёт решения о лимите недели (64 %, красная зона) — abc-0002",
          "ждёт сброса недели пт 04.12 03:00 по ответу владельца А на 0003 (красная зона, 39 %)",
          "29.11 17:5x: красная зона недели (69 %), потолок 75 % — только под abc-0004 (решение limit-x); ждёт сброса пт "
          "04.12 03:00 вместе с abc-0005.",
          "28.11. Красная зона недели — очередь не беру", "Очередь стоит. Красная зона недели, не беру")
KEPT = ("красная зона недели снята — очередь беру снова", "красная зона лимита недели снята, без слова владельца беру снова",
        "PR 5 слит, красная зона недели — очередь не беру", "28.11. PR 5 слит. Красная зона недели — очередь не беру",
        "Очередь стоит, PR 5 слит. Красная зона недели, не беру",
        "неделя сброшена: вышли из красной зоны недели, раньше очередь стояла",
        "ждёт решения по пачке abc-0001 (красная зона недели); п. 2 (проба под нагрузкой) не выполнен — доделать",
        "красная зона недели: очередь PR разобрана, осталось 2", "ждёт слияния; красная зона — только бета",
        "закрыть 8–15 ч вторым исполнителем (лимит 71 %, красная зона)", "ждёт сброса недели (abc-0006)",
        "ревизия F4 — дописать в этот разбор; красная зона в коде — вопрос владельцу задаёт Зевс",
        "красная зона памяти (своп 5 ГБ) — новых окон не беру",
        "ждёт слова владельца по договору аренды (красная зона недели)", "ждёт ответа банка по счёту (лимит недели)",
        "ждёт ответа банка (красная зона, лимит недели)", "ждёт решения владельца по договору (красная зона недели)",
        "ждёт сброса пароля в банке (красная зона недели)",
        "красная зона недели (69 %), потолок 75 %; ждёт слова владельца по договору",
        "Готово: PR 5 слит. Красная зона недели — очередь не беру",
        "готово, красная зона недели: очередь не беру", "красная зона недели — очередь не беру. Готово: PR 5 слит",
        "PR 5 слит. Красная зона недели — очередь не беру", "PR 5 слит\nкрасная зона недели — очередь не беру")
DONE = KEPT[-5]


def note_cases(N, out):
    for x in PARKED:
        out(f"стоянка: {x[:60]}", N.is_park(x) and not N._leaf("night_park").has_more(x), x)
    for x in KEPT:
        out(f"не стоянка: {x[:60]}", not N.is_park(x), x)
    for x in KEPT:
        if x.startswith(("PR 5", "28.11", "Очередь стоит")):
            out(f"в заметке есть дело: {x[:60]}", N._leaf("night_park").has_more(x), x)
    out("«зона ещё не снята — очередь не беру» — стоянка", N.is_park("красная зона недели не снята — очередь не беру"))


def run_cli(lib, env, *args, t=T0):
    return subprocess.run([PY311, "-I", os.path.join(lib, "run.py"), *args], env=dict(env, PANTHEON_NOW=str(t)),
                          capture_output=True, text=True, timeout=300)


def card(pan, tid):
    p = os.path.join(pan, "directions", DIR, "tasks", tid + ".md")
    return open(p, encoding="utf-8").read() if os.path.exists(p) else ""


def park_cases(lib, out):
    home, pan, state = setup("park")
    sched(pan)
    env = {k: os.environ[k] for k in ("HOME", "PANTHEON_HOME", "PANTHEON_STATE", "PANTHEON_HOST", "PANTHEON_FAKE_IDLE",
                                     "PANTHEON_NO_NOTIFY", "PANTHEON_SCHEDULE_DEFAULTS", "PANTHEON_TEST", "TMPDIR")}
    env.update(PATH=os.environ.get("PATH", "/usr/bin:/bin"), PANTHEON_DRYRUN="1", PANTHEON_ALERTS_IN_DRYRUN="1",
               PANTHEON_VIEW=os.path.join(ROOT, "park-view"), PANTHEON_GH="/usr/bin/false")
    ids = []
    for i in range(3):
        r = run_cli(lib, env, "task", "new", "--direction", DIR, "--title", f"Задача {i}", "--text", "т",
                    t=T0 - 3600 + i)
        ids.append(r.stdout.split()[0] if r.returncode == 0 and r.stdout.split() else f"нет-{i}")
    out("три карточки заведены", all(card(pan, x) for x in ids), ids)
    r1 = run_cli(lib, env, "task", "set", ids[0], "--note", PARK)
    r2 = run_cli(lib, env, "task", "set", ids[1], "--note", PARK, t=T0 + 60)
    out("заметка о стоянке: код 0, в карточки не записана", r1.returncode == 0 and r2.returncode == 0
        and "очередь не беру" not in card(pan, ids[0]) and "очередь не беру" not in card(pan, ids[1]),
        (r1.returncode, r1.stderr[-300:], r2.returncode, card(pan, ids[0])[-400:]))
    got = [x for x in alerts(pan) if "стоит: красная зона" in x]
    out("одна строка журнала в день на направление", len(got) == 1 and f"журнал: очередь {DIR} стоит" in got[0]
        and ids[0] in got[0], got)
    r = run_cli(lib, env, "task", "set", ids[1], "--note", PARK, t=T0 + 86400)
    got = [x for x in alerts(pan) if "стоит: красная зона" in x]
    out("на другой день — вторая строка", r.returncode == 0 and len(got) == 2, got)
    r = run_cli(lib, env, "task", "set", ids[2], "priority=0", "--note", PARK, t=T0 + 120)
    out("поле меняется, заметка о стоянке не пишется", r.returncode == 0 and "\npriority: 0\n" in card(pan, ids[2])
        and "очередь не беру" not in card(pan, ids[2]), (r.returncode, r.stderr[-300:], card(pan, ids[2])[-400:]))
    r = run_cli(lib, env, "task", "set", ids[2], "--note", "обычная заметка о ходе работы", t=T0 + 180)
    out("обычная заметка — в карточку", r.returncode == 0 and "обычная заметка о ходе работы" in card(pan, ids[2]),
        (r.returncode, r.stderr[-300:]))
    n = len(alerts(pan))
    r = run_cli(lib, env, "task", "set", ids[2], "status=чушь", "--note", PARK, t=T0 + 5 * 86400)
    out("отказ task_set: код не 0, строки журнала нет", r.returncode != 0 and len(alerts(pan)) == n,
        (r.returncode, r.stdout[-200:], alerts(pan)[n:]))
    r = run_cli(lib, env, "task", "set", "metis-9999", "--note", PARK, t=T0 + 5 * 86400)
    out("задачи нет: код не 0, строки журнала нет", r.returncode != 0 and len(alerts(pan)) == n, r.returncode)
    r = run_cli(lib, env, "task", "set", ids[2], "--note", DONE, t=T0 + 190)
    out("«Готово» перед красной зоной — в карточку", r.returncode == 0 and DONE in card(pan, ids[2]), r.stderr[-300:])
    r = run_cli(lib, env, "task", "set", ids[2], "--note", KEPT[0], t=T0 + 200)
    out("«зона снята — беру снова» — в карточку", r.returncode == 0 and KEPT[0] in card(pan, ids[2]), r.stderr[-300:])
    mem = "красная зона памяти (своп 5 ГБ) — новых окон не беру"
    r = run_cli(lib, env, "task", "set", ids[2], "--note", mem, t=T0 + 240)
    out("заметка о красной зоне памяти — в карточку, не стоянка", r.returncode == 0 and mem in card(pan, ids[2]),
        (r.returncode, r.stderr[-300:]))


def run(lib, tag):
    """Случаи на lib/ (настоящей или копии с мутантом) → [(имя, ок, подробность)]."""
    got = []

    def out(name, ok, detail=""):
        got.append((name, bool(ok), detail))
    home, pan, _ = setup("p-" + tag)
    spec = importlib.util.spec_from_file_location("pantheon_limit_zones_" + tag, os.path.join(lib, "pantheon.py"))
    P = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = P
    spec.loader.exec_module(P)
    N = P.night_mod()
    zone_cases(P, N, home, pan, out)
    watch_cases(P, N, home, pan, out)
    route_cases(P, N, out)
    note_cases(N, out)
    if tag == "mut" and not all(ok for _, ok, _ in got):
        return got  # мутант уже убит быстрыми случаями: случаи CLI (подпроцессы) не нужны, предел файла 600 с
    park_cases(lib, out)
    return got


MUTANTS = {
    "красная снова по запасу над линией (stop_pp)": ("lib/night.py", "    if w[0] >= red:  #",
                                                      "    if w[0] >= red or over > 5:  #"),
    "жёлтая днём держит запуск": ("lib/night.py", "    # жёлтая зона запуск не держит ни днём",
                                  "    if d is None and m[\"zone\"] == \"yellow\":\n        return False, \"жёлтая\"\n"
                                  "    # жёлтая зона запуск не держит ни днём"),
    "потолок не опускает порог": ("lib/night.py", 'red = min(red, cap["pct"] - RED_CAP_GAP)', "red = red"),
    "запас до потолка 0": ("lib/night.py", "RED_CAP_GAP = 10.0", "RED_CAP_GAP = 0.0"),
    "потолок поднимает порог": ("lib/night.py", 'red = min(red, cap["pct"] - RED_CAP_GAP)',
                                'red = cap["pct"] - RED_CAP_GAP'),
    "hard_pct не держит": ("lib/night.py", 'red = min(red_pct(t, lim, w[1]), lim["hard_pct"])',
                           "red = red_pct(t, lim, w[1])"),
    "red_pct из schedule.toml не читается": ("lib/night.py", 'red = lim["red_pct"]', "red = 65.0"),
    "жёлтая не журнал": ("lib/notify.py", '("темп недели выше нормы", r"идём', '("темп недели выше нормы", r"ИДЁМ'),
    "жёлтая каждый проход": ("lib/night.py", 'P.alert_once("limit-zone-yellow", day,',
                             'P.alert_once("limit-zone-yellow", str(t),'),
    "красная без уведомления": ("lib/night.py", 'P.alert_once("limit-zone-red", day, text, "night", note=text)',
                                'P.alert_once("limit-zone-red", day, text, "night")'),
    "заметка о стоянке — в карточку": ("lib/taskcli.py", "if note and P.night_mod().park_note(tid, note, write=False):",
                                        "if False:"),
    "строка стоянки на каждую карточку": ("lib/night.py", 'P.alert_once(f"limit-park-{d}",',
                                          'P.alert_once(f"limit-park-{tid}",'),
    "любая заметка — стоянка": ("lib/night.py", "if not note or not is_park(note):", "if not note:"),
    "снятие зоны — стоянка": ("lib/night_park.py", " and not PARK_OVER.search(note)", ""),
    "«ждёт решения» не ловится": ("lib/night_park.py", " or PARK_WAIT.fullmatch(note)", ""),
    "журнал раньше правки задачи": ("lib/taskcli.py", "park_note(tid, note, write=False)", "park_note(tid, note)"),
    "заметка о памяти — стоянка": ("lib/night_park.py", 'r"(?=.*?(недел|лимит))красн', 'r"красн'),
    "дело рядом со стоянкой теряется": ("lib/night_park.py", " and not has_more(note)", ""),
    "«готово» не в счёт": ("lib/night_park.py", "PARK_DONE.search(note) or ", ""),
    "фраза перед красной зоной не в счёт": ("lib/night_park.py",
                                           " or any(not PARK_IDLE.fullmatch(x) for x in parts)", ""),
    "дело до запятой не в счёт": ("lib/night_park.py", r"|,(?!\d)", ""),
    "дата и «очередь стоит» — дело": ("lib/night_park.py", "not PARK_IDLE.fullmatch(x)", "x.strip()"),
    "запятая в скобке — конец фразы": ("lib/night_park.py", 'm[0].replace(",", " ")', "m[0]"),
    "поля теряются вместе с заметкой": ("lib/taskcli.py", "if park is None or changes or new_body is not None:",
                                         "if park is None:"),
}


def mutant(name):
    """Копия плагина без tests/ с подменой исходника; прогон случаев в отдельном процессе → код выхода (None — подмена
    не нашлась)."""
    fname, old, new = MUTANTS[name]
    root = os.path.join(ROOT, "mut-" + str(sorted(MUTANTS).index(name)))
    shutil.copytree(PLUGIN, root, ignore=shutil.ignore_patterns("__pycache__", "tests", ".git"))
    p = os.path.join(root, fname)
    src = open(p, encoding="utf-8").read()
    if old not in src:
        return None
    open(p, "w", encoding="utf-8").write(src.replace(old, new, 1))
    r = subprocess.run([sys.executable, "-I", os.path.abspath(__file__), "--lib", os.path.join(root, "lib")],
                       capture_output=True, text=True, timeout=600)
    return r.returncode


def main():
    if sys.argv[1:2] == ["--lib"]:
        got = run(sys.argv[2], "mut")
        for name, ok, _ in got:
            print(("ok   " if ok else "FAIL ") + name)
        return 0 if all(ok for _, ok, _ in got) else 1
    try:
        for name, ok, detail in run(LIB, "real"):
            check(name, ok, detail)
        for name in MUTANTS:
            rc = mutant(name)
            check(f"мутант «{name}» убит (случаи краснеют)", rc not in (None, 0), f"код {rc}; None — подмена не нашлась")
    finally:
        shutil.rmtree(ROOT, ignore_errors=True)
    print(f"\n{sum(results)}/{len(results)} ok")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
