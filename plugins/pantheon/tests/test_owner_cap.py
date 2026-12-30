#!/usr/bin/env python3
"""Недельный потолок владельца ([limits.owner_cap], metis-0403; раньше дневной metis-0275).

Потолок только сужает: достигнут (неделя ≥ pct) — autostart, wake и respawn отказаны днём и ночью, новые субагенты из
окон координаторов и штаба — тоже (хук `pantheon night agent-gate`); задачи `claude -p` тика ждут, запуск по ответу в
окне вопросов отказан (metis-0444; ручные start и wake — test_start.py); ниже потолка — поведение как без него (жёлтая
и красная зона, hard_pct, ночь), только порог красной зоны не выше pct − 10 (план трения 13.12, п. 1 / решение
владельца 14.12). При достижении — одна тревога и одна карточка Зевсу на неделю и pct.

Запуск: python3 -I plugins/pantheon/tests/test_owner_cap.py  (код выхода 0 — все прошли)
Помощники (Env, hm, check) — из test_night.py.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _py311 import PY311  # noqa: E402
import json
import subprocess
from datetime import datetime, timedelta

import test_night as TN

check, hm, Env, N, P, EVENING, WEEK = TN.check, TN.hm, TN.Env, TN.N, TN.P, TN.EVENING, TN.WEEK
T = hm("12:00", EVENING - timedelta(days=1))  # среда 14.10, 12:00 — день
TN_NIGHT = hm("23:30", EVENING - timedelta(days=1))  # та же неделя, ночь
DAY = datetime.fromtimestamp(T).date()
CAP50 = '[limits.owner_cap]\npct = 50\ndecision = "zeus-limit-budget"\n'


def env(used, line, sec=CAP50, t=T, host="mac-a"):
    """Окружение: неделя used % при линии line % в момент t (сброс подобран под линию)."""
    e = Env(f'primary_host = "{host}"\n' + sec)
    e.resets = t + WEEK * (1 - line / 100.0)
    e.snap(t, used, e.resets)
    return e


def cap_alerts(e):
    return e.alerts().count("потолок владельца")


def with_role(role, fn):
    old = os.environ.get("PANTHEON_ROLE")
    if role is None:
        os.environ.pop("PANTHEON_ROLE", None)
    else:
        os.environ["PANTHEON_ROLE"] = role
    try:
        return fn()
    finally:
        if old is None:
            os.environ.pop("PANTHEON_ROLE", None)
        else:
            os.environ["PANTHEON_ROLE"] = old


def test_criterion_cap50_week50():
    """Критерий metis-0403: потолок 50, неделя 50 → autostart, wake, respawn и Agent из окна координатора отказаны с
    причиной; карточка одна, тревога одна."""
    e = env(50.0, 50.0, sec="")  # зелёная зона; без потолка всё открыто
    for kind in ("autostart", "wake", "respawn"):
        ok, why = N.gate(kind, T, heavy=0)
        check(ok, f"без потолка, неделя 50 в зелёной, {kind}: {ok} {why}")
    check(with_role("domain-coordinator", lambda: N.agent_gate(T)) is None, "без потолка agent_gate отказал")
    e = env(50.0, 50.0)
    m = N.measure(T)  # потолок 50 опускает порог красной до 40 (решение владельца 14.12); отказ — всё равно по потолку
    check(m["zone"] == "red" and m["red_pct"] == 40, f"потолок 50: зона {m['zone']}, порог {m['red_pct']}")
    for _ in range(3):
        for kind in ("autostart", "wake", "respawn"):
            ok, why = N.gate(kind, T, heavy=0)
            check(not ok and "потолок владельца 50 %" in why and "неделя 50 %" in why and "zeus-limit-budget" in why,
                  f"потолок 50, неделя 50, {kind}: {ok} {why}")
        e.watch(T + 60)
    # ночью тоже: потолок не ждёт открытой ночи
    check(N.night_of(TN_NIGHT, N.config()) is not None, "23:30 не ночь")
    e.snap(TN_NIGHT, 50.0, e.resets)
    for kind in ("autostart", "wake", "respawn"):
        ok, why = N.gate(kind, TN_NIGHT, heavy=0)
        check(not ok and "потолок владельца" in why, f"ночь, потолок достигнут, {kind}: {ok} {why}")
    # окно координатора, мастерская и штаб (metis-0444) — отказ с причиной; окна задач и терминал — нет
    for role in ("domain-coordinator", "workshop", "hq"):
        why = with_role(role, lambda: N.agent_gate(TN_NIGHT))  # noqa: B023
        check(why and "потолок владельца 50 %" in why and "не запускай" in why, f"agent_gate {role}: {why!r}")
    hq_why = with_role("hq", lambda: N.agent_gate(TN_NIGHT)) or ""
    check(hq_why.startswith("Пантеон: недельный потолок") and "Субагентов не запускай" in hq_why
          and "отвечай владельцу сам" in hq_why and "остановилась" not in hq_why, f"agent_gate hq: {hq_why!r}")
    for role in ("job", "clio", "hestia", "", None):
        check(with_role(role, lambda: N.agent_gate(TN_NIGHT)) is None, f"agent_gate отказал роли {role!r}")
    cards = e.cards()
    check(len(cards) == 1, f"карточек должна быть одна: {sorted(cards)}")
    h = next(iter(cards.values()), {})
    body = json.dumps(h, ensure_ascii=False)
    check(h.get("owner") == "zeus" and h.get("status") == "waiting" and "поднять потолок до 60 %" in str(h.get("title"))
          and "[zeus-limit-budget]" in body, f"карточка: {h}")
    check(cap_alerts(e) == 1, f"тревога потолка должна быть одна: {e.alerts()!r}")
    st = json.load(open(os.path.join(e.state, "owner-cap.json")))
    check([c.get("card_id") for c in st["cards"].values()] == list(cards), f"owner-cap.json: {st}")
    # новая неделя (другой сброс) — новый вопрос; та же неделя, другой pct — тоже
    e.snap(T + WEEK, 50.0, e.resets + WEEK)
    N.gate("wake", T + WEEK, heavy=0)
    check(len(e.cards()) == 2 and cap_alerts(e) == 2, f"новая неделя без нового вопроса: {len(e.cards())}")
    st = json.load(open(os.path.join(e.state, "owner-cap.json")))
    check(len(st["cards"]) == 1, f"запись прошлой недели не убрана: {st}")


def test_watch_alone_notices():
    """Плановый проход сам заводит карточку и тревогу при достижении, без попытки запуска; повтор — молчит."""
    e = env(50.0, 50.0)
    for k in range(3):
        e.watch(T + 60 * k)
    check(len(e.cards()) == 1 and cap_alerts(e) == 1, f"watch: карточек {len(e.cards())}, тревог {cap_alerts(e)}")


def test_cap_reached_dryrun_and_not_primary():
    """Пробный запуск и не главный Mac: отказ есть, карточки и тревоги нет."""
    e = env(55.0, 54.0)
    os.environ["PANTHEON_DRYRUN"] = "1"
    try:
        ok, why = N.gate("wake", T, heavy=0)
    finally:
        os.environ.pop("PANTHEON_DRYRUN", None)
    check(not ok and "потолок" in why and not e.cards() and cap_alerts(e) == 0, f"пробный запуск: {ok} {e.cards()}")
    e = env(55.0, 54.0, host="mac-b")
    ok, why = N.gate("autostart", T, heavy=0)
    check(not ok and "потолок" in why and not e.cards(), f"не главный Mac: {ok} {why} {e.cards()}")


def test_below_cap_yellow_as_without():
    """Критерий metis-0403: ниже порога красной неделя в жёлтой зоне с потолком — как без потолка (днём и ночью).
    Решение владельца 14.12 (план трения 13.12, п. 1): потолок 50 опускает порог красной до 40 — неделя 39 жёлтая и с
    потолком, а 45 с потолком красная (без потолка — жёлтая), причина — красная зона, не потолок; жёлтая днём идёт."""
    for t in (T, TN_NIGHT):
        e = env(39.0, 36.0, sec="", t=t)
        check(N.measure(t)["zone"] == "yellow", f"зона не жёлтая: {N.measure(t)}")
        base = {k: N.gate(k, t, heavy=0) for k in ("autostart", "wake", "respawn")}
        e = env(39.0, 36.0, t=t)
        got = {k: N.gate(k, t, heavy=0) for k in ("autostart", "wake", "respawn")}
        check(got == base, f"39 в жёлтой с потолком 50 ≠ без потолка: {got} vs {base}")
        check(not e.cards() and cap_alerts(e) == 0, "ниже потолка — карточка или тревога")
        check(with_role("domain-coordinator", lambda: N.agent_gate(t)) is None, "ниже потолка agent_gate отказал")  # noqa: B023 — зовётся сразу
    e = env(39.0, 36.0, sec="")
    check(N.gate("wake", T, heavy=0) == (True, ""), f"жёлтая днём держит: {N.gate('wake', T, heavy=0)}")
    e = env(45.0, 36.0, sec="")
    check(N.measure(T)["zone"] == "yellow" and N.gate("wake", T, heavy=0) == (True, ""), "45 без потолка — не жёлтая")
    e = env(45.0, 36.0)
    ok, why = N.gate("wake", T, heavy=0)
    check(N.measure(T)["zone"] == "red" and not ok and why.startswith("красная зона") and "40 %" in why
          and "потолок" not in why, f"45 при потолке 50 (порог красной 40): {ok} {why}")
    check(not e.cards() and cap_alerts(e) == 0, "ниже потолка в красной — карточка или тревога потолка")


def test_cap_only_narrows():
    """Потолок выше расхода не снимает красную зону, heavy_max и hard_pct (дневной metis-0275 снимал) и порог красной
    выше red_pct не поднимает (решение владельца 14.12: порог — не выше pct − 10, не ниже — нет правила)."""
    env(66.0, 60.0, sec='[limits.owner_cap]\npct = 90\n')  # красная: неделя 66 ≥ red_pct 65
    check(N.measure(T)["red_pct"] == 65, f"потолок 90 поднял порог красной: {N.measure(T)['red_pct']}")
    for kind in ("wake", "autostart", "respawn"):
        ok, why = N.gate(kind, T, heavy=0)
        check(not ok and "красная зона" in why, f"потолок 90 открыл красную, {kind}: {ok} {why}")
    env(66.0, 60.0, sec=f'[limits.owner_cap]\ndate = "{DAY}"\npct = 90\n')  # красная, старый вид записи
    for kind in ("wake", "autostart"):
        ok, why = N.gate(kind, T, heavy=0)
        check(not ok and "красная зона" in why, f"дневной потолок открыл красную, {kind}: {ok} {why}")
    env(40.0, 40.0, sec='[limits.owner_cap]\npct = 90\n')
    check(N.gate("wake", T, heavy=0)[0], "зелёная ниже потолка закрыта")
    check(not N.gate("autostart", T, heavy=2)[0], "потолок отменил heavy_max")
    env(86.0, 85.0, sec='[limits.owner_cap]\npct = 99\n')
    ok, why = N.gate("wake", T, heavy=0)
    check(not ok and "красная зона" in why, f"hard_pct отменён потолком: {ok} {why}")


def test_cap_boundary_and_stale_snapshot():
    """Граница: 49,9 — не достигнут, 50 — достигнут. Старый снимок ≥ потолка — достигнут (расход не убывает); новая
    неделя (сброс в прошлом) — не достигнут."""
    e = env(49.9, 49.0)  # красная (порог 40 при потолке 50, решение 14.12), но не по потолку
    check("потолок" not in N.gate("wake", T, heavy=0)[1], "49,9 при потолке 50 закрыт потолком")
    e = env(50.0, 49.0)
    ok, why = N.gate("wake", T, heavy=0)
    check(not ok and "потолок" in why, f"50 при потолке 50 не закрыт потолком: {ok} {why}")
    e = env(52.0, 50.0)
    e.snap(T - 3 * 3600, 52.0, e.resets)  # снимок трёхчасовой: лимит неизвестен, но потолок уже был достигнут
    ok, why = N.gate("respawn", T, heavy=0)
    check(not ok and "потолок владельца" in why, f"старый снимок ≥ потолка: {ok} {why}")
    check(with_role("domain-coordinator", lambda: N.agent_gate(T)) is not None, "старый снимок: agent_gate пустил")
    e = env(52.0, 50.0)
    e.snap(T - 3 * 3600, 52.0, T - 60)  # сброс прошёл после снимка — неделя новая
    ok, why = N.gate("respawn", T, heavy=0)
    check("потолок" not in why, f"сброс прошёл, а потолок держит: {ok} {why}")


def test_cap_terms():
    """Срок потолка: без срока — каждую неделю; until дата; until = "reset" с since; since в будущем; старый date."""
    d = DAY.isoformat()
    yday = (DAY - timedelta(days=1)).isoformat()
    tomorrow = (DAY + timedelta(days=1)).isoformat()
    ten = (DAY - timedelta(days=10)).isoformat()
    cases = [
        ("", True, "каждую неделю"),
        (f'until = "{tomorrow}"\n', True, "по 15.10"),
        (f'until = "{d}"\n', True, "по 14.10"),
        (f'until = "{yday}"\n', False, "истёк 13.10"),
        (f'until = {yday}\n', False, "истёк 13.10"),
        (f'until = "reset"\nsince = "{d}"\n', True, "до сброса недели"),
        (f'until = "reset"\nsince = "{d} 09:30"\n', True, "до сброса недели"),
        (f'until = "reset"\nsince = {d}T09:30:00\n', True, "до сброса недели"),
        (f'until = "reset"\nsince = "{ten}"\n', False, "истёк"),
        ('until = "reset"\n', False, "без since"),
        (f'since = "{tomorrow}"\n', False, "действует с"),
        (f'since = "{d} 13:00"\n', False, "действует с"),
        (f'date = "{d}"\n', True, "на 14.10"),
        (f'date = {d}\n', True, "на 14.10"),
        (f'date = "{yday}"\n', False, "не сегодня"),
        ('until = "завтра"\n', False, "не разобрана"),
        ('since = "вчера"\n', False, "не разобрана"),
    ]
    for extra, on, word in cases:
        env(50.0, 49.0, sec=CAP50 + extra)
        cap, note = N.cap_read(T)
        check(bool(cap) == on and word in ((cap or {}).get("scope", "") + note), f"срок {extra!r}: {cap} {note!r}")
        ok, why = N.gate("wake", T, heavy=0)
        check(ok == (not on), f"срок {extra!r}: gate {ok} {why}")


def test_cap_since_reset_day():
    """since — дата дня сброса, сброс позже в тот же день: до сброса потолок держит, после сброса — истёк."""
    t2 = hm("19:00", DAY)  # новая неделя уже началась в 18:00
    # сброс 14.10 18:00; в 19:00 следующий — 21.10 18:00. Дата — по конец суток: запись после сброса держит до
    # следующего; время 00:00 — до сброса дня, после него истёк
    for t, used, line, since, on in ((T, 50.0, 96.43, f'"{DAY.isoformat()}"', True),
                                     (T, 50.0, 96.43, f'"{DAY.isoformat()} 00:00"', True),
                                     (t2, 0.2, 0.6, f'"{DAY.isoformat()}"', True),
                                     (t2, 0.2, 0.6, f'"{DAY.isoformat()} 00:00"', False)):
        env(used, line, sec=CAP50 + f'until = "reset"\nsince = {since}\n', t=t)
        cap, note = N.cap_read(t)
        check(bool(cap) == on and (on or "истёк" in note), f"since {since} в {t}: {cap} {note!r}")
        ok, why = N.gate("wake", t, heavy=0)
        check(ok == (not (on and used >= 50.0)), f"since {since} в {t}: gate {ok} {why}")  # новая неделя — потолок не достигнут


def test_cap_since_date_after_reset_hour():
    """Argus B: потолок 25, неделя 30, сброс был сегодня в 10:00, since — дата сброса, сейчас 12:00: потолок держит
    (раньше дата считалась с 00:00 и потолок сразу «истекал»); неделей позже — истёк."""
    d = DAY.isoformat()
    e = env(30.0, 100.0 * 2 / (7 * 24), sec=CAP50.replace("50", "25") + f'until = "reset"\nsince = "{d}"\n')
    cap, note = N.cap_read(T)
    check(cap and cap["pct"] == 25.0, f"потолок не действует: {cap} {note!r}")
    check(not N.gate("wake", T, heavy=0)[0], "gate wake пропустил")
    why = with_role("domain-coordinator", lambda: N.agent_gate(T))
    check(why and "потолок владельца 25 %" in why, f"agent_gate не отказал: {why!r}")
    t3 = T + WEEK  # следующая неделя: потолок записан на ту, что кончилась
    e.snap(t3, 5.0, e.resets + WEEK)
    cap, note = N.cap_read(t3)
    check(cap is None and "истёк" in note, f"через неделю: {cap} {note!r}")


def test_cap_bad_record_alert_once():
    """Кривая или истёкшая запись — одна тревога в watch с причиной; повтор молчит; исправили — тревога снимается."""
    for sec, word in ((CAP50 + 'until = "сброс"\n', "не разобрана"),
                      (CAP50 + 'until = "reset"\nsince = "2020-01-01"\n', "истёк")):
        e = env(10.0, 10.0, sec=sec)
        for k in range(3):
            e.watch(T + 60 * k)
        al = e.alerts()
        check(al.count("потолок владельца не действует") == 1 and word in al, f"{word}: {al!r}")
        # metis-0446: запись исправили и сломали так же — тревога снова, а не молчание по старой отметке
        for k, cur in ((3, CAP50), (4, sec)):
            with open(os.path.join(e.pantheon, "schedule.toml"), "w") as fh:
                fh.write('primary_host = "mac-a"\n' + cur)
            e.watch(T + 60 * k)
        check(e.alerts().count("потолок владельца не действует") == 2, f"{word}, снова: {e.alerts()!r}")


def test_cap_broken_records():
    """Кривая запись — как без потолка, а status говорит почему."""
    for bad in ('[limits.owner_cap]\npct = "много"\n', '[limits.owner_cap]\ndecision = "x"\n', 'limits.owner_cap = 5\n',
                '[limits.owner_cap]\npct = true\n', '[limits.owner_cap]\npct = 0\n', '[limits.owner_cap]\npct = -5\n',
                '[limits.owner_cap]\npct = 101\n', '[limits.owner_cap]\npct = nan\n', '[limits.owner_cap]\npct = inf\n',
                '[limits.owner_cap]\npct = -inf\n'):
        env(60.0, 59.0, sec=bad)
        check(N.owner_cap(T) is None, f"кривой потолок принят: {bad!r}")
        check(N.gate("wake", T, heavy=0)[0], f"кривой потолок закрыл: {bad!r}")
        ln = N.status_lines(T)[3]
        check(ln.startswith("Потолок владельца: не действует — запись [limits.owner_cap] не разобрана"), ln)
    env(60.0, 59.0, sec='[limits]\nwarn_pp = 2\n')
    check(N.owner_cap(T) is None and N.cap_read(T)[1] == "", "без раздела — пометка")


def test_status_line():
    """`pantheon night status` и сводка: потолок и запас до него."""
    e = env(45.0, 45.0)
    lines = N.status_lines(T)
    check(lines[3] == "Потолок владельца: 50 % каждую неделю · решение zeus-limit-budget · запас 5 п.п.", lines[3])
    check(lines[2].startswith("Снимок лимита"), lines[2])
    check(N.cap_line(T, N.measure(T)) in N.report_lines(T), "в сводке нет потолка")
    e = env(51.0, 50.0)
    check(N.status_lines(T)[3] == "Потолок владельца: 50 % каждую неделю · решение zeus-limit-budget · достигнут "
          "(неделя 51 %) — новые запуски и исполнители стоят", N.status_lines(T)[3])
    e = env(45.0, 45.0, sec="")
    check(N.status_lines(T)[3] == "Потолок владельца: нет", N.status_lines(T)[3])
    e = env(45.0, 45.0)
    e.snap(T, 45.0, T - 60)
    check(N.status_lines(T)[3].endswith("запас неизвестен (расхода недели нет)"), N.status_lines(T)[3])


def _cli_env(e, t, role="domain-coordinator", **kw):
    env_ = {"PATH": os.path.dirname(PY311) + ":/usr/bin:/bin", "HOME": e.home, "PANTHEON_HOME": e.pantheon,
            "PANTHEON_STATE": e.state, "PANTHEON_NOW": str(t), "PANTHEON_HOST": "mac-a", "PANTHEON_NO_NOTIFY": "1",
            "TMPDIR": e.tmp, "CLAUDE_PLUGIN_ROOT": TN.ROOT, "PANTHEON_SCHEDULE_DEFAULTS": os.devnull}
    if role is not None:
        env_["PANTHEON_ROLE"] = role
    if "TZ" in os.environ:
        env_["TZ"] = os.environ["TZ"]
    env_.update(kw)
    return env_


def _hook_cmd():
    h = json.load(open(os.path.join(TN.ROOT, "hooks", "hooks.json"), encoding="utf-8"))
    cmds = [x["command"] for g in h["hooks"]["PreToolUse"] if g.get("matcher") == "Agent|Task" for x in g["hooks"]]
    check(len(cmds) == 1 and "night agent-gate" in cmds[0], f"в hooks.json нет хука agent-gate на Agent|Task: {cmds}")
    return cmds[0] if cmds else "exit 0"


EVENT = json.dumps({"hook_event_name": "PreToolUse", "tool_name": "Agent",
                    "tool_input": {"subagent_type": "dev-opus", "prompt": "x"}})


def test_hook_agent_gate():
    """hooks.json: оболочка не запускает python без роли координатора и без owner_cap; с ними — `pantheon night
    agent-gate` отказывает (deny JSON) при достигнутом потолке и молчит ниже него."""
    sh = _hook_cmd()
    run = lambda env_: subprocess.run(["sh", "-c", sh], input=EVENT, env=env_, capture_output=True,  # noqa: E731
                                      text=True, timeout=60)
    # поддельный плагин: bin/pantheon только отмечает запуск
    e = env(50.0, 50.0)
    fake = os.path.join(e.tmp, "fakeplugin")
    os.makedirs(os.path.join(fake, "bin"))
    with open(os.path.join(fake, "bin", "pantheon"), "w") as fh:
        fh.write("#!/bin/sh\necho STARTED \"$@\"\n")
    os.chmod(os.path.join(fake, "bin", "pantheon"), 0o755)
    for role in ("job", "clio", "", None):
        r = run(_cli_env(e, T, role=role, CLAUDE_PLUGIN_ROOT=fake))
        check(r.returncode == 0 and r.stdout == "", f"роль {role!r}: хук запустил pantheon: {r.stdout!r}")
    for role in ("domain-coordinator", "workshop", "hq"):
        r = run(_cli_env(e, T, role=role, CLAUDE_PLUGIN_ROOT=fake))
        check(r.stdout.strip() == "STARTED night agent-gate", f"{role} с owner_cap: {r.stdout!r} {r.stderr!r}")
    e2 = env(50.0, 50.0, sec="")
    r = run(_cli_env(e2, T, CLAUDE_PLUGIN_ROOT=fake))
    check(r.returncode == 0 and r.stdout == "", f"без owner_cap хук запустил pantheon: {r.stdout!r}")
    r = run(_cli_env(e2, T, CLAUDE_PLUGIN_ROOT=fake, PANTHEON_HOME=os.path.join(e2.tmp, "нет")))
    check(r.returncode == 0 and r.stdout == "", f"без schedule.toml хук запустил pantheon: {r.stdout!r}")
    # настоящий плагин: достигнут — отказ с причиной, код 0
    for role in ("domain-coordinator", "workshop", "hq"):
        r = run(_cli_env(e, T, role=role))
        try:
            out = json.loads(r.stdout)["hookSpecificOutput"]
        except (ValueError, KeyError, TypeError):
            out = {}
        check(r.returncode == 0 and out.get("permissionDecision") == "deny" and out.get("hookEventName") == "PreToolUse"
              and "потолок владельца 50 %" in out.get("permissionDecisionReason", ""),
              f"хук {role}, потолок достигнут: {r.returncode} {r.stdout!r} {r.stderr[-300:]!r}")
    check(not e.cards(), "хук окна завёл карточку (её заводит плановый проход)")
    e3 = env(49.0, 49.0)
    r = run(_cli_env(e3, T))
    check(r.returncode == 0 and r.stdout == "", f"ниже потолка хук отказал: {r.stdout!r} {r.stderr[-300:]!r}")
    # сбой расчёта — не отказ: код 1 и причина последней строкой stderr
    r = run(_cli_env(e, T, PANTHEON_NOW="не-время"))
    last = (r.stderr.strip().splitlines() or [""])[-1]
    check(r.returncode == 1 and r.stdout == "" and last.startswith("pantheon night agent-gate: потолок не проверен"),
          f"сбой хука: {r.returncode} {r.stdout!r} {r.stderr[-300:]!r}")


def _fake_plugin(e):
    """Поддельный плагин: bin/pantheon только отмечает запуск."""
    fake = os.path.join(e.tmp, "fakeplugin")
    os.makedirs(os.path.join(fake, "bin"))
    with open(os.path.join(fake, "bin", "pantheon"), "w") as fh:
        fh.write("#!/bin/sh\necho STARTED \"$@\"\n")
    os.chmod(os.path.join(fake, "bin", "pantheon"), 0o755)
    return fake


ALLOW30 = '[limits.allow]\npct = 30\nuntil = "2030-01-01"\ndecision = "owner-word-ref"\n'


def test_hook_agent_gate_allow_only_1128():
    """metis-1128: в schedule.toml один [limits.allow] без owner_cap — оболочка хука запускает agent-gate, и на pct разрешения
    субагент из окна координатора отказан; ниже pct и без обеих записей — не запускает и не отказывает."""
    sh = _hook_cmd()
    run = lambda env_: subprocess.run(["sh", "-c", sh], input=EVENT, env=env_, capture_output=True,  # noqa: E731
                                      text=True, timeout=60)
    e = env(34.0, 34.0, sec=ALLOW30)
    fake = _fake_plugin(e)
    r = run(_cli_env(e, T, role="domain-coordinator", CLAUDE_PLUGIN_ROOT=fake))
    check(r.stdout.strip() == "STARTED night agent-gate", f"1128: один [limits.allow] — хук не зовёт pantheon: {r.stdout!r}")
    r = run(_cli_env(e, T, role="domain-coordinator"))
    try:
        out = json.loads(r.stdout)["hookSpecificOutput"]
    except (ValueError, KeyError, TypeError):
        out = {}
    check(r.returncode == 0 and out.get("permissionDecision") == "deny" and "потолок владельца 30 %" in
          out.get("permissionDecisionReason", ""), f"1128: на pct разрешения хук не отказал: {r.stdout!r} {r.stderr[-300:]!r}")
    e2 = env(25.0, 25.0, sec=ALLOW30)
    r = run(_cli_env(e2, T, role="domain-coordinator"))
    check(r.returncode == 0 and r.stdout == "", f"1128: ниже pct разрешения хук отказал: {r.stdout!r}")
    e3 = env(34.0, 34.0, sec="")
    r = run(_cli_env(e3, T, role="domain-coordinator", CLAUDE_PLUGIN_ROOT=_fake_plugin(e3)))
    check(r.returncode == 0 and r.stdout == "", f"1128: без обеих записей хук зовёт pantheon: {r.stdout!r}")


def with_session(name, fn):
    old = os.environ.get("PANTHEON_SESSION")
    os.environ["PANTHEON_SESSION"] = name
    try:
        return fn()
    finally:
        if old is None:
            os.environ.pop("PANTHEON_SESSION", None)
        else:
            os.environ["PANTHEON_SESSION"] = old


def test_red_zone_names_broken_allow_1454():
    """metis-1454: запись [limits.allow] есть, но не разобрана (decision с target не [limit-…], 29.11) — отказ красной
    зоны называет её причину; истёкшее разрешение в отказ не пишется; [limit-…] — запуск открыт."""
    bad = ('[limits.allow]\npct = 75\nuntil = "2030-01-01"\ndecision = "metis-1452-go"\ntarget = ["dir-alpha"]\n')
    env(66.0, 36.0, sec=bad)
    ok, why = N.gate("autostart", T, heavy=0, target="dir-alpha")
    check(not ok and "красная зона" in why and "[limits.allow] не действует" in why and "limit-" in why,
          f"1454: причина не названа: {why!r}")
    env(66.0, 36.0, sec=bad.replace("2030-01-01", "2020-01-01"))
    ok, why = N.gate("autostart", T, heavy=0, target="dir-alpha")
    check(not ok and "не действует" not in why, f"1454: истёкшее разрешение в отказе: {why!r}")
    env(66.0, 36.0, sec=bad.replace("metis-1452-go", "limit-1452-2911"))
    check(N.gate("autostart", T, heavy=0, target="dir-alpha")[0], "1454: [limit-…] с target не открыл запуск")


def _say(e, q, a):
    """Ответ «сейчас» — по P.now(), как created заявки: PANTHEON_NOW из Env.watch сдвигает оба (metis-1552)."""
    _say_at(P.now(), q, a)


def _request(*args, role="hq"):
    import contextlib
    import io
    out, errs = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(errs):
        rc = with_role(role, lambda: N.limit_main(["request", *args]))
    text = out.getvalue()
    q = next((ln.strip() for ln in text.splitlines() if ln.strip().startswith("[limit-")), "")
    return rc, q, text + errs.getvalue()


def test_limit_request_1459():
    """metis-1459 (слово владельца 29.11 «нужно чтобы автоматически было»): `pantheon limit request` даёт [limit-…] и
    вопрос; без ответа и с «нет» — запуск закрыт; «да» на вопрос дословно — открыт только названному, без правки
    schedule.toml; окно роли заявку не подаёт. П. 1.3 плана трения (решение владельца 13.12): «да» засчитывается по [id],
    текст вопроса не сверяется — пересказ Зевса открывает запуск по значениям заявки."""
    e = env(66.0, 36.0, sec="")
    rc, q, out = _request("--pct", "75", "--until", "2030-01-01 23:00", "--target", "dir-alpha", "--why",
                          "поднять окно Метиды на metis-1452")
    check(rc == 0 and q.startswith("[limit-") and "75 процентов" in q and "dir-alpha" in q, f"1459: заявка: {out!r}")
    check("ответ засчитывается только в окне Зевса; в своём окне владельца не спрашивай — передай вопрос Зевсу (SendMessage)" in out and "Спроси владельца" not in out, f"1704: подсказка: {out!r}")
    ok, why = N.gate("autostart", T, heavy=0, target="dir-alpha")
    check(not ok and "красная зона" in why, f"1459: без ответа открыт: {why!r}")
    _say(e, q.split(" Разрешить")[0] + " Поднять окно Метиды?", "Б — Нет")
    check(not N.gate("autostart", T, heavy=0, target="dir-alpha")[0], "1459: «нет» на пересказ открыл запуск")
    _say(e, q.split(" Разрешить")[0] + " Поднять окно Метиды?", "А — Да, разрешить")
    check(N.gate("autostart", T, heavy=0, target="dir-alpha")[0], "1.3: «да» на пересказ с [id] не открыл запуск")
    _say(e, q, "А — Да, разрешить")
    ok, why = N.gate("autostart", T, heavy=0, target="dir-alpha")
    check(ok, f"1459: «да» на вопрос не открыл запуск: {why!r}")
    check(not N.gate("autostart", T, heavy=0, target="dir-beta")[0], "1459: открыто не названному направлению")
    check(N.allow_read(T)[0]["decision"] == q[1:q.index("]")], f"1459: decision не id заявки: {N.allow_read(T)}")
    # PR #622, проверка безопасности: «да» по [id] без сверки текста держится за содержимое — номер несёт его хеш;
    # заявка, переписанная после «да» (другой target), невалидна, запуск закрыт
    rid = q[1:q.index("]")]
    rp = os.path.join(P.STATE, "hq-rw", "limit-req", rid + ".json")
    saved = open(rp, encoding="utf-8").read()
    data = json.loads(saved)
    data["targets"] = ["dir-beta"]
    with open(rp, "w", encoding="utf-8") as fh:
        json.dump(data, fh)
    check(not N.gate("autostart", T, heavy=0, target="dir-beta")[0], "622: заявка, переписанная после «да», открыла")
    with open(rp, "w", encoding="utf-8") as fh:
        fh.write(saved)
    _say(e, q, "Б — Нет")
    check(not N.gate("autostart", T, heavy=0, target="dir-alpha")[0], "1459: последнее «нет» не закрыло")
    env(66.0, 36.0, sec="")
    rc, q2, out = _request("--pct", "75", "--until", "2030-01-01", "--target", "dir-alpha", "--why", "x",
                           role="domain-coordinator")
    check(rc == 2 and not q2, f"1459: окно роли подало заявку: {out!r}")
    for bad in (("--pct", "0"), ("--pct", "101"), ("--until", "2020-01-01"), ("--target", "Dir Alpha"),
                ("--why", "**жирно**"), ("--runs", "0")):
        args = dict(zip(("--pct", "--until", "--target", "--why"), ("75", "2030-01-01", "dir-alpha", "зачем")))
        args.update([bad])
        rc, q2, out = _request(*[x for kv in args.items() for x in kv])
        check(rc != 0 and not q2, f"1459: кривая заявка {bad} принята: {out!r}")


def test_limit_bind_fields_1520():
    """metis-1520: подмена любого поля заявки [limit-…] (всё, что входит в номер) делает её невалидной."""
    env(66.0, 36.0, sec="")
    _, q, out = _request("--pct", "75", "--until", "2030-01-01 23:00", "--target", "dir-alpha", "--why", "зачем",
                         "--runs", "2")
    with open(os.path.join(P.STATE, "hq-rw", "limit-req", q[1:q.index("]")] + ".json"), encoding="utf-8") as fh:
        req = json.load(fh)
    other = {"pct": 90.0, "until": "2030-01-02", "targets": ["dir-beta"], "runs": 9, "why": "другое", "nonce": "0" * 16,
             "role": "x", "window": "x"}
    lr = N._limit_req()
    check(lr.valid(req, N._NightRules), f"1520: заявка сама по себе не годится: {req!r} {out!r}")
    for key in sorted(set(req) - {"id", "created"}):
        check(key in other and not lr.valid(dict(req, **{key: other[key]}), N._NightRules), f"1520: подмена поля {key} принята: {req!r}")


def _limit_status():
    import contextlib
    import io
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        N.limit_main(["status"])
    return out.getvalue()


def _aged_request(age):
    """Заявка, поданная age секунд назад (created в хеш номера не входит) → (вопрос, её created)."""
    _, q, _ = _request("--pct", "75", "--until", "2030-01-01 23:00", "--target", "dir-alpha", "--why", "запуск")
    p = os.path.join(P.STATE, "hq-rw", "limit-req", q[1:q.index("]")] + ".json")
    with open(p, encoding="utf-8") as fh:
        data = json.load(fh)
    data["created"] -= age
    with open(p, "w", encoding="utf-8") as fh:
        json.dump(data, fh)
    return q, data["created"]


def _say_at(when, q, a):
    os.makedirs(os.path.join(P.STATE, "owner-log"), exist_ok=True)
    with open(os.path.join(P.STATE, "owner-log", "zeus.md"), "a", encoding="utf-8") as fh:
        fh.write(f"\n## {datetime.fromtimestamp(when).strftime('%Y-%m-%d %H:%M:%S')} · окно вопросов\nвопрос: {q}\n"
                 f"ответ: {a}\n")


def test_late_yes_1552():
    """metis-1552: «да» на заявку старше REQ_TTL (сутки) не действует, status говорит то же; вовремя данное «да»
    действует и на старой заявке; позднее «да» не снимает вовремя данного, а позднее «нет» снимает."""
    day = 86400
    def opened():
        return N.gate("autostart", T, heavy=0, target="dir-alpha")[0]
    e = env(66.0, 36.0, sec="")
    q, _ = _aged_request(2 * day)
    _say(e, q, "А — Да, разрешить")
    check(not opened() and N.allow_read(T)[0] is None, f"1552: «да» на просроченную заявку открыло: {N.allow_read(T)}")
    st = _limit_status()
    check("позже суток" in st and "не действует" in st and "  действует" not in st, f"1552: status: {st!r}")
    e = env(66.0, 36.0, sec="")
    q, made = _aged_request(2 * day)
    _say_at(made + 3600, q, "А — Да, разрешить")
    check(opened(), f"1552: вовремя данное «да» на старой заявке не действует: {_limit_status()!r}")
    check("  действует" in _limit_status(), f"1552: status вовремя данного: {_limit_status()!r}")
    _say(e, q, "А — Да, разрешить")
    check(opened(), "1552: повторное позднее «да» сняло вовремя данное")
    _say(e, q, "Б — Нет")
    check(not opened(), "1552: позднее «нет» не закрыло")
    _say(e, q, "А — Да, разрешить")
    check(not opened(), "1552: позднее «да» после «нет» открыло")


def test_expired_allow_falls_to_request():
    """План трения 13.12, п. 1.7: истёкшая запись [limits.allow] не заслоняет заявку с «да» владельца — проверка идёт
    к заявке (на этом 13.12 встал запуск Плутоса); без «да» — закрыто, пометка «истекло» остаётся для тревоги."""
    old = '[limits.allow]\npct = 75\nuntil = "2020-01-01"\ndecision = "limit-old"\ntarget = ["dir-alpha"]\n'
    e = env(66.0, 36.0, sec=old)
    rc, q, out = _request("--pct", "75", "--until", "2030-01-01 23:00", "--target", "dir-alpha", "--why", "запуск")
    check(rc == 0 and q, f"1.7: заявка: {out!r}")
    al, note = N.allow_read(T)
    check(al is None and note.startswith("истекло"), f"1.7: без «да» не «истекло»: {(al, note)!r}")
    check(not N.gate("autostart", T, heavy=0, target="dir-alpha")[0], "1.7: без «да» открыт")
    _say(e, q, "А — Да, разрешить")
    al, note = N.allow_read(T)
    check(al and al["decision"] == q[1:q.index("]")] and note == "", f"1.7: заявка за истёкшей не взята: {(al, note)!r}")
    ok, why = N.gate("autostart", T, heavy=0, target="dir-alpha")
    check(ok, f"1.7: «да» по заявке при истёкшей записи не открыл запуск: {why!r}")


def test_limit_request_hq_rw_1481():
    """metis-1481: заявка лежит в STATE/hq-rw/limit-req (окно Зевса пишет только туда), читается status и allow_read;
    старая STATE/limit-req читается; ссылка и чужой/жёсткий файл вместо заявки — отказ записи и чтения; «да» нужен."""
    e = env(66.0, 36.0, sec="")
    rc, q, out = _request("--pct", "75", "--until", "2030-01-01 23:00", "--target", "dir-alpha", "--why", "запуск")
    rid = q[1:q.index("]")]
    new_p = os.path.join(P.STATE, "hq-rw", "limit-req", rid + ".json")
    check(rc == 0 and os.path.isfile(new_p) and not os.path.exists(os.path.join(P.STATE, "limit-req")),
          f"1481: заявка не в hq-rw/limit-req: {out!r}")
    check(not N.gate("autostart", T, heavy=0, target="dir-alpha")[0], "1481: заявка без «да» открыла запуск")
    _say(e, q, "А — Да, разрешить")
    check(N.gate("autostart", T, heavy=0, target="dir-alpha")[0], "1481: «да» не открыл запуск по новой папке")
    # старая папка: заявка читается
    old_d = os.path.join(P.STATE, "limit-req")
    os.makedirs(old_d)
    os.replace(new_p, os.path.join(old_d, rid + ".json"))
    check(N.gate("autostart", T, heavy=0, target="dir-alpha")[0], "1481: заявка из старой папки не читается")
    os.replace(os.path.join(old_d, rid + ".json"), new_p)
    # ссылка вместо файла: запись отказана, чтение — нет заявки
    real = os.path.join(P.STATE, "elsewhere.json")
    os.replace(new_p, real)
    os.symlink(real, new_p)
    check(not N.gate("autostart", T, heavy=0, target="dir-alpha")[0], "1481: ссылка на заявку прочитана")
    os.unlink(new_p)
    os.link(real, new_p)  # жёсткая ссылка: две ссылки на файл
    check(not N.gate("autostart", T, heavy=0, target="dir-alpha")[0], "1481: жёсткая ссылка прочитана")
    os.unlink(new_p)
    os.unlink(real)
    d = os.path.join(P.STATE, "hq-rw", "limit-req")
    victim = os.path.join(P.STATE, "victim.txt")
    with open(victim, "w", encoding="utf-8") as fh:
        fh.write("keep")
    # подложенная ссылка на имя будущей заявки: запись отказана, файл по ссылке цел
    LR = N._limit_req()
    LR.secrets = type("S", (), {"token_hex": staticmethod(lambda n: "abcd")})
    try:
        body = {"pct": 75, "until": "2030-01-01", "targets": ["dir-alpha"], "runs": None, "why": "запуск", "nonce": "abcd"}
        rid2 = "limit-" + LR.bind(body)
        os.symlink(victim, os.path.join(d, rid2 + ".json"))
        rc, q2, out = _request("--pct", "75", "--until", "2030-01-01", "--target", "dir-alpha", "--why", "запуск")
        check(rc == 3 and open(victim, encoding="utf-8").read() == "keep", f"1481: запись по ссылке: {rc} {out!r}")
    finally:
        import secrets
        LR.secrets = secrets


def test_allow_target_1128():
    """metis-1128 (hermes-0069): разрешение с target и decision открывает именно названный запуск — выше потолка владельца
    и при красной зоне; остальным запускам (другое направление, без имени) не действует; без decision, с кривым target,
    после until и на своём pct — не открывает."""
    cap90 = '[limits.owner_cap]\npct = 90\ndecision = "zeus-limit"\n'
    cap100 = '[limits.owner_cap]\npct = 100\ndecision = "zeus-limit"\n'
    al = ('[limits.allow]\npct = 100\nuntil = "2030-01-01"\ndecision = "limit-0069-1611"\n'
          'target = ["dir-alpha", "dir-beta"]\n')
    # 16.11: потолок 90 достигнут (неделя 95), слово «обоих сейчас» — названным открыто, остальным стоп
    env(95.0, 95.0, sec=cap90 + al)
    for tg in ("dir-alpha", "dir-beta"):
        for kind in ("autostart", "wake", "respawn"):
            ok, why = N.gate(kind, T, heavy=0, target=tg)
            check(ok, f"1128: {tg} {kind} выше потолка при разрешении: {why}")
        check(N.launch_cap("tick", t=T, target=tg) is None, f"1128: launch_cap {tg} отказал")
    for tg in (None, "", "dir-gamma"):
        ok, why = N.gate("autostart", T, heavy=0, target=tg)
        check(not ok and "потолок владельца 90 %" in why, f"1128: {tg!r} не названо, а запуск открыт: {ok} {why}")
        check(N.launch_cap("tick", t=T, target=tg) is not None, f"1128: launch_cap {tg!r} открыт")
    check(with_session("dir-alpha", lambda: with_role("domain-coordinator", lambda: N.agent_gate(T))) is None,
          "1128: субагенты окна dir-alpha отказаны при разрешении на него")
    for ses in ("dir-gamma", ""):
        why = with_session(ses, lambda: with_role("domain-coordinator", lambda: N.agent_gate(T)))  # noqa: B023
        check(why and "потолок владельца 90 %" in why, f"1128: окно {ses!r} не названо, а субагенты открыты: {why!r}")
    lines = N.status_lines(T)
    check(any(x.startswith("Разрешение до даты") and "только для dir-alpha, dir-beta" in x and
              "limit-0069-1611" in x for x in lines), f"1128: status: {lines}")
    # неделя дошла до pct разрешения — стоп и для названных
    # metis-1128: линия 100 ставила сброс недели ровно на T — measure() считал неделю новой, расход неизвестным
    env(100.0, 95.0, sec=cap90 + al)
    ok, why = N.gate("autostart", T, heavy=0, target="dir-alpha")
    check(not ok and "потолок владельца 100 %" in why, f"1128: на pct разрешения названному открыто: {ok} {why}")
    # красная зона при потолке 100 (hard_pct): названному запуск открыт, остальным красная держит
    env(90.0, 90.0, sec=cap100 + al)
    check(N.measure(T, target="dir-alpha")["zone"] == "green" and N.measure(T)["zone"] == "red"
          and N.measure(T, target="x")["zone"] == "red", "1128: зоны target")
    for kind in ("autostart", "wake", "respawn"):
        check(N.gate(kind, T, heavy=0, target="dir-alpha") == (True, ""), f"1128: красная держит названного, {kind}")
        ok, why = N.gate(kind, T, heavy=0, target="dir-gamma")
        check(not ok and "красная" in why, f"1128: красная не держит чужого, {kind}: {ok} {why}")
    ok, why = N.gate("autostart", T, heavy=0)
    check(not ok and "красная" in why, f"1128: красная не держит запуск без имени: {ok} {why}")
    # после until, кривая запись, нет decision — не открывает
    bad = (('until = "2020-01-01"\n', "истекло"), ('until = "2030-01-01"\ntarget = 5\n', "target"),
           ('until = "2030-01-01"\ntarget = []\n', "target"), ('until = "2030-01-01"\ntarget = ["a", 3]\n', "target"))
    for body, why_part in bad:
        env(90.0, 90.0, sec=cap100 + "[limits.allow]\npct = 100\ndecision = \"limit-x-1\"\n"
            + body + ("" if "target" in body else 'target = "dir-alpha"\n'))
        ok, why = N.gate("autostart", T, heavy=0, target="dir-alpha")
        st = "\n".join(N.status_lines(T))
        check(not ok and "красная" in why and why_part in st, f"1128: {body!r}: {ok} {why} {st}")
    env(90.0, 90.0, sec=cap100 + '[limits.allow]\npct = 100\nuntil = "2030-01-01"\ntarget = "dir-alpha"\n')
    ok, why = N.gate("autostart", T, heavy=0, target="dir-alpha")
    check(not ok and "красная" in why and "нет decision" in "\n".join(N.status_lines(T)), f"1128: без decision: {ok} {why}")
    # target строкой
    env(90.0, 90.0, sec=cap100 + '[limits.allow]\npct = 100\nuntil = "2030-01-01"\ndecision = "limit-x-1"\n'
        'target = "dir-alpha"\n')
    check(N.gate("autostart", T, heavy=0, target="dir-alpha") == (True, ""), "1128: target строкой")


def _take(name):
    return N._limit_runs().take(name, N.allow_for, T)


def test_allow_runs_1285():
    """metis-1285: [limit-…] с runs = N и target пускает ровно N запусков (take списывает), (N+1)-й — отказ;
    слово с посторонним [id] красную зону и потолок не открывает."""
    cap = '[limits.owner_cap]\npct = 100\ndecision = "zeus-limit"\n'
    al = ('[limits.allow]\npct = 100\nuntil = "2030-01-01"\ndecision = "limit-1285-test"\n'
          'target = "dir-alpha"\nruns = 2\n')
    env(90.0, 90.0, sec=cap + al)  # красная зона
    for i in (1, 2):
        check(N.gate("autostart", T, heavy=0, target="dir-alpha") == (True, ""), f"1285: запуск {i} открыт")
        check(_take("dir-alpha") == "limit-1285-test", f"1285: запуск {i} списан")
    ok, why = N.gate("autostart", T, heavy=0, target="dir-alpha")
    check(not ok and "красная" in why, f"1285: (N+1)-й открыт: {ok} {why}")
    check("кончились" in "\n".join(N.status_lines(T)), "1285: status не говорит, что запуски кончились")
    check(_take("dir-alpha") is None, "1285: сверх N списан")
    # чужой target и разрешение без runs не списываются
    env(90.0, 90.0, sec=cap + al)
    check(_take("dir-gamma") is None, "1285: чужой target списан")
    env(90.0, 90.0, sec=cap + al.replace("runs = 2\n", ""))
    check(_take("dir-alpha") is None, "1285: без runs списан")
    # кривой runs не действует
    for bad in ("runs = 0\n", "runs = true\n", 'runs = "2"\n'):
        env(90.0, 90.0, sec=cap + al.replace("runs = 2\n", bad))
        ok, why = N.gate("autostart", T, heavy=0, target="dir-alpha")
        check(not ok and "красная" in why, f"1285: {bad!r} открыт")
    # посторонний [id] в красной зоне запуск не открывает
    env(90.0, 90.0, sec=cap + al.replace("limit-1285-test", "zeus-other-1"))
    ok, why = N.gate("autostart", T, heavy=0, target="dir-alpha")
    check(not ok and "красная" in why and "[limit-" in "\n".join(N.status_lines(T)),
          f"1285: посторонний [id] открыл: {ok} {why}")


def test_launch_cap():
    """metis-0444: launch_cap — причина отказа ручному запуску по origin; --over-cap снимает только у owner; ниже
    потолка и без него — None; достигнут — карточка одна; сбой расчёта — не отказ, строка в stderr и тревога."""
    e = env(50.0, 50.0)
    own = N.launch_cap("owner", t=T)
    check(own and own.startswith("недельный потолок владельца 50 % достигнут: неделя 50 %") and "zeus-limit-budget" in own
          and "до сброса недели" in own and "с --over-cap" in own and "может только владелец" not in own, f"owner: {own!r}")
    check(N.launch_cap("owner", True, t=T) is None, "--over-cap из терминала не снял отказ")
    for origin in ("zeus", "tick"):
        why = N.launch_cap(origin, t=T)
        check(why and "может только владелец" in why and "--over-cap" not in why, f"{origin}: {why!r}")
        why = N.launch_cap(origin, True, t=T)
        check(why and "может только владелец" in why and "только в его терминале" in why, f"{origin} + over: {why!r}")
    check(len(e.cards()) == 1 and cap_alerts(e) == 1, f"карточек {len(e.cards())}, тревог {cap_alerts(e)}")
    e = env(49.9, 49.0)
    check(all(N.launch_cap(o, t=T) is None for o in ("owner", "zeus", "tick")), "ниже потолка — отказ")
    e = env(90.0, 50.0, sec="")
    check(all(N.launch_cap(o, t=T) is None for o in ("owner", "zeus", "tick")), "без потолка — отказ")
    e = env(60.0, 50.0)
    import contextlib
    import io
    real, err = N.measure, io.StringIO()
    N.measure = lambda *a, **k: 1 / 0
    try:
        with contextlib.redirect_stderr(err):
            got = N.launch_cap("tick", t=T)
    finally:
        N.measure = real
    last = (err.getvalue().strip().splitlines() or [""])[-1]
    check(got is None and last.startswith("pantheon: потолок владельца не проверен (ZeroDivisionError")
          and "потолок владельца не проверен" in e.alerts(), f"сбой расчёта: {got!r} {last!r}")


JOBS = ('[[job]]\nname = "clio-weekly"\ncommand = "claude -p --agent clio \\"проход\\""\nevery = 5\n'
        '[[job]]\nname = "scout"\ncommand = "claude -p --agent iris \\"x\\""\nevery = 5\nclass = "heavy"\nclaude = true\n'
        '[[job]]\nname = "view"\ncommand = "pantheon view"\nevery = 5\n')


def _runs(e):
    p = os.path.join(e.state, "dryrun.log")
    return [ln.split()[1] for ln in open(p)] if os.path.exists(p) else []


def _jst(e, name):
    p = os.path.join(e.state, "jobs", name + ".json")
    return json.load(open(p)) if os.path.exists(p) else {}


def test_tick_claude_jobs_wait():
    """metis-0444: потолок достигнут — задачи `claude -p` тика (лёгкая и тяжёлая) не запускаются и ждут с причиной,
    срок не сдвигается; остальные задачи идут. Ниже потолка — запускаются."""
    e = env(60.0, 50.0, sec=CAP50 + JOBS)
    fake = {"PANTHEON_DRYRUN": "1", "PANTHEON_FAKE_WAKE": str(T - 7200), "PANTHEON_FAKE_AC": "1",
            "PANTHEON_FAKE_IDLE": "1200", "PANTHEON_FAKE_LIMIT": "10"}
    r = subprocess.run([PY311, "-I", os.path.join(TN.LIB, "run.py"), "tick"],
                       env=_cli_env(e, T, role=None, **fake), capture_output=True, text=True, timeout=60)
    check(r.returncode == 0, f"тик: {r.returncode} {r.stderr[-300:]!r}")
    check(_runs(e) == ["view"], f"под потолком тик запустил: {_runs(e)}")
    for name in ("clio-weekly", "scout"):
        st = _jst(e, name)
        check("потолок владельца 50 %" in str(st.get("waiting")) and st.get("last_start") is None,
              f"{name} под потолком: {st}")
    e.snap(T + 120, 49.0, e.resets)
    r = subprocess.run([PY311, "-I", os.path.join(TN.LIB, "run.py"), "tick"],
                       env=_cli_env(e, T + 120, role=None, **fake), capture_output=True, text=True, timeout=60)
    check(sorted(_runs(e)) == ["clio-weekly", "scout", "view"], f"ниже потолка тик не запустил: {_runs(e)} {r.stderr[-300:]!r}")
    check(not _jst(e, "scout").get("waiting"), f"ждёт после снятия: {_jst(e, 'scout')}")


def test_run_job_claude_cap():
    """metis-0444: прямой `pantheon run-job` задачи `claude -p` при потолке — код 0, claude не зовётся, задача ждёт;
    ниже потолка — claude идёт."""
    e = env(60.0, 50.0, sec=CAP50 + JOBS)
    os.makedirs(os.path.join(e.state, "settings"), exist_ok=True)
    open(os.path.join(e.state, "settings", "job-clio.json"), "w").write("{}")
    bindir, mark = os.path.join(e.tmp, "bin"), os.path.join(e.tmp, "claude-ran")
    os.makedirs(bindir)
    with open(os.path.join(bindir, "claude"), "w") as fh:
        fh.write(f"#!/bin/sh\necho \"$@\" >> {mark}\n")
    os.chmod(os.path.join(bindir, "claude"), 0o755)

    def run_job(t):
        env_ = _cli_env(e, t, role=None, PANTHEON_FAKE_IDLE="1200", PANTHEON_FAKE_AC="1")
        env_["PATH"] = bindir + ":" + env_["PATH"]
        return subprocess.run([PY311, "-I", os.path.join(TN.LIB, "run.py"), "run-job", "clio-weekly"], env=env_,
                              capture_output=True, text=True, timeout=60)
    r = run_job(T)
    st = _jst(e, "clio-weekly")
    check(r.returncode == 0 and not os.path.exists(mark) and "потолок владельца 50 %" in str(st.get("waiting"))
          and st.get("last_start") is None, f"run-job под потолком: {r.returncode} {st} {r.stderr[-300:]!r}")
    e.snap(T + 60, 49.0, e.resets)
    r = run_job(T + 60)
    check(r.returncode == 0 and os.path.exists(mark) and "waiting" not in _jst(e, "clio-weekly"),
          f"run-job ниже потолка: {r.returncode} {_jst(e, 'clio-weekly')} {r.stderr[-300:]!r}")


def test_word_launch_cap():
    """metis-0444: ответ «Да — запустить|перезапустить|вернуть» при достигнутом потолке не исполняется — причина в
    результате; ниже потолка проверка потолка не мешает."""
    W = P.watch_mod()
    env(60.0, 50.0)
    for verb in ("запустить", "перезапустить", "вернуть"):
        res = W._word_do(verb, "athena-shop", "metis-0001", "2026-10-14 12:00:00", f"Да — {verb} athena-shop", [], [])
        check(res.startswith("не исполняю: недельный потолок владельца 50 %"), f"{verb}: {res!r}")
    # Гестию потолок не держит (решение владельца 29.10, PR #193): до запуска доходит — «уже поднято этим проходом»
    W.ONESHOT_STARTED.append("hestia")
    try:
        res = W._word_do("запустить", "hestia", "metis-0001", "2026-10-14 12:00:00", "Да — запустить hestia", [], [])
    finally:
        W.ONESHOT_STARTED.remove("hestia")
    check(res == "уже поднято этим проходом", f"hestia под потолком: {res!r}")
    env(49.0, 49.0)
    W.ONESHOT_STARTED.append("athena-shop")  # дальше — «уже поднято этим проходом», без запуска
    try:
        res = W._word_do("запустить", "athena-shop", "metis-0001", "2026-10-14 12:00:00", "Да — запустить athena-shop",
                         [], [])
    finally:
        W.ONESHOT_STARTED.remove("athena-shop")
    check(res == "уже поднято этим проходом", f"ниже потолка: {res!r}")


def test_cap_stop_after_allow_1629():
    """metis-1629: срок «до …» разрешения называется, только если расход ниже owner_cap; иначе после него держит
    потолок владельца до сброса недели."""
    al = '[limits.allow]\npct = 40\nuntil = "2026-10-15"\n'
    for used, held in ((70.0, True), (45.0, False)):
        env(used, 30.0, sec=CAP50 + al)
        m = N.measure(T)
        got = N.cap_stop(m, N.owner_cap(T, m))
        if held:
            check(got.startswith("до сброса недели") and "потолок владельца 50 %" in got, f"потолок держит: {got!r}")
        else:
            check(got.startswith("до 2026-10-1") and "сброса" not in got, f"ниже потолка: {got!r}")


def test_cap_stop_own_end_1629():
    """metis-1629 (19): потолок со своим сроком раньше сброса недели стоит до этого срока, а не «до сброса недели»;
    срок позже сброса — до сброса. После разрешения держит потолок с until — до его until."""
    head = '[limits.owner_cap]\npct = 50\n'
    allow = '[limits.allow]\npct = 40\nuntil = "2026-10-15 09:00"\n'
    for sec, want in ((head + f'date = "{DAY}"\n', "до 2026-10-15 00:00"),
                      (head + 'until = "2026-10-15 18:00"\n', "до 2026-10-15 18:00"),
                      (head + 'until = "2026-10-15 18:00"\n' + allow,
                       "до 2026-10-15 18:00: и после 2026-10-15 09:00 держит потолок владельца 50 %"),
                      (head + 'until = "2026-12-31"\n', "до сброса недели")):
        env(70.0, 30.0, sec=sec)
        m = N.measure(T)
        got = N.cap_stop(m, N.owner_cap(T, m))
        check(got.startswith(want) and ("сброса" in got) == ("сброса" in want), f"{sec!r}: {got!r}, ждали {want!r}")


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in tests:
        try:
            fn()
        except Exception as ex:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            TN.FAILS.append(f"{fn.__name__}: {type(ex).__name__}: {ex}")
            print("ОШИБКА:", fn.__name__, type(ex).__name__, ex)
    print(f"тестов: {len(tests)}, не прошло: {len(TN.FAILS)}")
    sys.exit(1 if TN.FAILS else 0)
