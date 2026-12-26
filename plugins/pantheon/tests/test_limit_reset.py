#!/usr/bin/env python3
"""Досрочный сброс недели признаётся сам и кривые пороги [limits] (план 23.12, В2 п. 1 и 7; долг ревью #626).

Случай 23.12: неделю сбросили раньше срока, resets_at прежний, простаивающие окна дальше пишут старый pct — Пантеон
держал 72 % вместо 12 %. Контрольная проба (заглушка probe_run, лимит не тратится) ставит отметку сброса сама.

Запуск: python3 -I plugins/pantheon/tests/test_limit_reset.py  (код выхода 0 — все прошли)
Помощники (Env, hm, check, open_night) — из test_night.py.
"""
import json
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _py311  # noqa: E402, F401  — Python 3.11+ и PANTHEON_TEST=1

import test_night as TN

check, hm, day, Env, N, P, WEEK = TN.check, TN.hm, TN.day, TN.Env, TN.N, TN.P, TN.WEEK
CAP75 = 'primary_host = "mac-a"\n[limits.owner_cap]\npct = 75\ndecision = "zeus-x"\n'
SAID = "неделю лимита сбросили досрочно"
T = day("14:00")
RESETS = float(int(T + 0.4 * WEEK))  # линия 60 %


def event(t, week, resets, five=0.1):
    """Настоящее событие пробы с подставленными расходом недели и сроками."""
    return (TN.REAL_EVENT.replace("1793941200", f"{resets:.0f}").replace("1793635800", f"{t + 3600:.0f}")
            .replace('"utilization":0.35', f'"utilization":{week / 100:g}').replace('"utilization":0.1', f'"utilization":{five}'))


def go(e, t, out=None, rc=0):
    """Проход дежурного с пробой, отвечающей out (None — пусто). → сколько раз пробу звали."""
    calls = []

    def stub():
        calls.append(t)
        return rc, out or ""
    N.probe_run = stub
    try:
        e.watch(t)
    finally:
        N.probe_run = TN._no_probe
    return len(calls)


def mark():
    return P.read_json(N.reset_mark_path()) or None


def week():
    return (N.snapshot()["week"] or (None,))[0]


def stuck(used=72.0, sched=CAP75, t=T):
    """Простаивающее окно только что записало старый used: снимок свежий, но завышенный."""
    e = Env(sched)
    e.week_usage([(t - 86400 + 1000 * k, RESETS, used - 20 + k) for k in range(21)])
    e.snap(t - 60, used, RESETS)
    return e


def test_early_reset_marked_by_probe():
    """72 % по окнам, проба показала 12 %: отметка сама, неделя 12, запуск открыт, владельцу одна строка."""
    e = stuck()
    check(not N.gate("autostart", T, heavy=0)[0], "до пробы красная зона не держит — случай не воспроизведён")
    soon, real = [], P.notify_soon
    P.notify_soon = lambda key, note, **k: soon.append(note)
    try:
        n = go(e, T, event(T, 12, RESETS))
    finally:
        P.notify_soon = real
    check(n == 1, "завышенный свежий снимок в красной зоне — контрольной пробы нет")
    d = mark() or {}
    check(d.get("auto") is True and d.get("at") == T and d.get("resets_at") == RESETS and d.get("pre") == 72
          and d.get("max") == 12, f"отметка: {d}")
    check(week() == 12 and N.gate("autostart", T, heavy=0) == (True, ""), f"после отметки: {week()} {N.gate('autostart', T, heavy=0)}")
    check(e.alerts().count(SAID) == 1 and "12 % вместо 72 %" in e.alerts(), f"строка владельцу: {e.alerts()!r}")
    check(sum(SAID in x for x in soon) == 1, f"уведомление: {soon}")
    # простаивающие окна пишут 72 и 60 — неделя не поднимается; второй отметки и строки нет
    for k, old in enumerate((72.0, 60.0, 71.8, 60.0), 1):
        t = T + 2000 * k
        e.snap(t - 30, old, RESETS)
        go(e, t, event(t, 12, RESETS))
        check(week() == 12 and N.measure(t)["zone"] == "green", f"старый pct {old} поднял неделю: {week()}")
    check(mark()["at"] == T and e.alerts().count(SAID) == 1, f"сброс признан дважды: {mark()} {e.alerts()!r}")
    # живое окно растёт дальше обычными шагами
    for k, used in enumerate((13.0, 16.5, 20.0), 1):
        e.snap(T + 9000 + 300 * k, used, RESETS)
        check(week() == used, f"настоящий расход {used} не принят: {week()}")


def test_red_without_fix():
    """Откат: без признания сброса (probe_accept) или без контрольной пробы (control_gap) неделя остаётся 72 %."""
    for name, off in (("probe_accept", lambda *a: False), ("control_gap", lambda *a: None)):
        e, real = stuck(), getattr(N, name)
        setattr(N, name, off)
        try:
            go(e, T, event(T, 12, RESETS))
        finally:
            setattr(N, name, real)
        check(week() == 72 and mark() is None and not N.gate("autostart", T, heavy=0)[0], f"{name}: откат не виден: {week()}")


def test_unconfirmed_jump_after_mark():
    """После отметки по пробе замер выше на MARK_JUMP_PP не берётся без пробы: опроверг — больше не проверяется,
    подтвердил — берётся."""
    e = stuck()
    go(e, T, event(T, 12, RESETS))
    t = T + 2000
    e.snap(t - 30, 66.0, RESETS)
    check(N.snapshot()["jump"] == 66, f"неподтверждённый замер не виден: {N.snapshot()}")
    check(go(e, t, event(t, 14, RESETS)) == 1 and week() == 14 and mark()["refuted"] == [66], f"опровергнут: {mark()}")
    e.snap(t + 3600, 66.0, RESETS)
    check(go(e, t + 3630, event(t, 14, RESETS)) == 0 and week() == 14, "опровергнутый pct проверяется снова")
    t += 7200
    e.snap(t - 30, 67.5, RESETS)
    check(go(e, t, event(t, 67.5, RESETS)) == 1 and week() == 67.5 and N.measure(t)["zone"] == "red",
          f"большой расход подтверждён пробой, а неделя {week()}")
    check(e.alerts().count(SAID) == 1, "рост недели назван сбросом")


def test_no_mark():
    """Битая, пустая, частичная проба, ошибка, другая неделя, малое падение — отметки и строки нет."""
    ok = event(T, 12, RESETS)
    part = ok.replace('"seven_day"', '"x"')
    for name, out, rc in (("пустая", "", 0), ("оборвана", ok[:300], 0), ("без недели", part, 0), ("код 1", ok, 1),
                          ("расход nan", ok.replace('"utilization":0.12', '"utilization":NaN'), 0),
                          ("срок Infinity", ok.replace(f"{RESETS:.0f}", "Infinity"), 0),
                          ("срок другой недели", event(T, 12, RESETS + 2 * 86400), 0),
                          ("срок раньше на 2 ч", event(T, 12, RESETS - 7200), 0),
                          ("падение 19", event(T, 53, RESETS), 0)):
        e = stuck()
        check(go(e, T, out, rc) == 1, f"{name}: пробы не было")
        check(mark() is None and SAID not in e.alerts(), f"{name}: {mark()} {e.alerts()!r}")
    for name, pct, r in (("падение ровно 20", 52, RESETS), ("срок гуляет на 50 мин", 12, RESETS + 3000)):
        e = stuck()
        go(e, T, event(T, pct, r))
        check((mark() or {}).get("max") == pct and week() == pct, f"{name}: {mark()} {week()}")
    # строка статуса с низким pct отметку не ставит
    e = stuck()
    e.snap(T - 10, 12.0, RESETS)
    go(e, T, "")
    check(mark() is None and week() == 72, "сброс признан по строке статуса")


def test_control_probe_when():
    """Контрольная проба — только когда число держит, и не чаще PROBE_GAP; в спокойной жёлтой — реже."""
    calm = 'primary_host = "mac-a"\n'
    e = stuck(55.0, calm)  # ниже линии 60 — зелёная
    check(go(e, T, event(T, 5, RESETS)) == 0, "проба в зелёной зоне")
    e = stuck()
    n = [go(e, T + k, event(T, 72, RESETS)) for k in (0, 300, N.PROBE_GAP - 1, N.PROBE_GAP)]
    check(n == [1, 0, 0, 1], f"красная: пробы не раз в PROBE_GAP: {n}")
    # жёлтая: 64 % при линии 60 %
    e = stuck(64.0, calm)
    n = []
    for k in (0, N.PROBE_GAP, N.PROBE_CALM):
        e.snap(T + k - 30, 64.0, RESETS)
        check(N.measure(T + k)["zone"] == "yellow", f"зона: {N.measure(T + k)}")
        n.append(go(e, T + k, event(T, 64, RESETS)))
    check(n == [1, 0, 1], f"жёлтая без признака сброса: {n}")
    e.snap(T + N.PROBE_CALM + N.PROBE_GAP - 30, 7.0, RESETS)  # живое окно записало низкий pct — признак сброса
    check(go(e, T + N.PROBE_CALM + N.PROBE_GAP, "") == 1, "жёлтая с признаком сброса ждёт PROBE_CALM")
    # потолок держит и по старому снимку, вне красной зоны расчёта (known = False)
    e = stuck(76.0)
    e.snap(T - 7200, 76.0, RESETS)
    os.remove(os.path.join(e.sl, "week-usage"))
    check(not N.measure(T)["known"] and go(e, T, event(T, 10, RESETS)) == 1 and week() == 10, f"потолок: {mark()}")
    # расход ниже RESET_DROP_PP: падать некуда
    e = Env(calm)
    e.snap(T - 60, 15.0, T + 0.95 * WEEK)
    check(N.measure(T)["zone"] == "yellow" and go(e, T, "") == 0, "проба при неделе 15 %")
    # не главный Mac не пробует
    e = stuck(sched=CAP75.replace("mac-a", "mac-b"))
    check(go(e, T, event(T, 12, RESETS)) == 0 and mark() is None, "проба не на главном Mac")


def test_mark_not_written():
    """Отметка не записалась — строки о сбросе нет, есть причина; проход не падает."""
    e = stuck()
    real = N.mark_write

    def broken(*a, **k):
        raise OSError("нет места")
    N.mark_write = broken
    try:
        go(e, T, event(T, 12, RESETS))
    finally:
        N.mark_write = real
    check(mark() is None and SAID not in e.alerts() and "не записать: нет места" in e.alerts(), e.alerts())


def test_night_counts_reset_once():
    """Сброс посреди ночи признан пробой: база ночи переносится один раз, дальше расход — от нового уровня."""
    e = Env('primary_host = "mac-a"\n[limits.night]\nbudget_pct = 60\ncap_pct = 60\n')
    TN.open_night(e)
    resets = float(int(hm("22:00") + 3.5 * 86400))  # линия ~50 %
    e.snap(hm("23:00") - 30, 66.0, resets)
    go(e, hm("23:00"), event(hm("23:00"), 66, resets))
    st = e.state_of()
    check(st["opened_at"] == hm("23:00") and st["start_pct"] == 66, f"ночь не открыта: {st}")
    t = hm("23:40")
    e.snap(t - 30, 68.0, resets)
    go(e, t, event(t, 3, resets))  # до сброса 2, после — 3
    st = e.state_of()
    check((mark() or {}).get("at") == t and st["spent"] == 3 and st["last_used"] == 3, f"перенос базы: {mark()} {st}")
    for s, used, want in (("23:50", 66.0, 3.0), ("00:20", 5.0, 5.0), ("00:25", 68.0, 5.0), ("00:55", 7.0, 7.0)):
        t = hm(s)
        e.snap(t - 30, used, resets)
        go(e, t, event(t, want, resets))
        st = e.state_of()
        check(abs(st["spent"] - want) < 1e-6 and st["last_used"] == want, f"{s}: {st}")
    check(e.alerts().count(SAID) == 1, f"строк о сбросе: {e.alerts().count(SAID)}")


def test_bad_limits_numbers():
    """nan, inf и не числа в [limits] — значение по умолчанию и видимая пометка; красная зона держит."""
    e = Env()
    for bad in ("nan", "inf", "-inf", '"65"', "true", "1" + "0" * 400):
        e = Env(f'primary_host = "mac-a"\n[limits]\nred_pct = {bad}\n')
        e.snap(T - 60, 70.0, RESETS)
        m = N.measure(T)
        check(m["zone"] == "red" and m["red_pct"] == 65, f"red_pct = {bad[:9]}: {m}")
        check(any("red_pct" in x and "действует 65" in x for x in N.status_lines(T)), f"status молчит: {bad[:9]}")
    for key in N.LIMITS:
        e = Env(f'primary_host = "mac-a"\n[limits]\n{key} = nan\n')
        check(N.config()[0] == N.LIMITS and len(N.config_notes()) == 1, f"{key} = nan: {N.config()[0]}")
    e = Env('primary_host = "mac-a"\n[limits]\nred_pct = nan\n[limits.night]\nbudget_pct = inf\nstart = "25:00"\n')
    e.snap(T - 60, 10.0, RESETS)
    e.watch(T)
    e.watch(T + 300)
    check(e.alerts().count("порог лимита не действует") == 1 and len(N.config_notes()) == 3, f"{e.alerts()!r} {N.config_notes()}")
    e = Env('primary_host = "mac-a"\n[limits]\nred_pct = 60\nstop_pp = 5\n')
    check(N.config_notes() == [], f"верные значения с пометкой: {N.config_notes()}")
    e = Env('primary_host = "mac-a"\n[limits.owner_cap]\npct = 1' + "0" * 400 + "\n")
    e.snap(T - 60, 10.0, RESETS)
    check(N.owner_cap(T) is None and "не разобрана" in N.cap_read(T)[1], "огромный потолок")
    # nan в снимке — как нет строки, а не зелёная зона; в отметке — как нет поля
    open(os.path.join(e.sl, "seven-day"), "w").write(f"nan {RESETS:.0f} {T:.0f}\n")
    check(N.snapshot()["week"] is None and not N.measure(T)["known"], f"nan в снимке: {N.snapshot()}")
    os.makedirs(os.path.dirname(N.reset_mark_path()), exist_ok=True)
    open(N.reset_mark_path(), "w").write(json.dumps({"at": T, "resets_at": RESETS, "max": float("nan")}))
    check(N.reset_mark()[2] is None, f"nan в отметке: {N.reset_mark()}")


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
