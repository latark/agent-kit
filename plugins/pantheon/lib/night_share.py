"""Доли недельного лимита — Пантеон и проекты — и потолок по доле (часть lib/night.py, metis-0484).

Счёт — по журналу учёта metrics/tasks.jsonl (lib/metrics.py), нового сбора нет: расход ($) задач, закрытых в этой неделе
лимита (после досрочного сброса — после его отметки), делит расход недели на две доли в % недели. Пантеон — направления
PANTHEON_SIDE, остальные — проекты. Это оценка: расход задачи целиком относится ко дню закрытия, незакрытые не видны.
Данных нет (неделя неизвестна, записей с расходом нет) — «доли неизвестны», а не ноль; у одной из сторон задачи закрыты,
но расход ни у одной не записан — неизвестна её доля.

Потолок по доле — раздел ~/.claude/pantheon/policy.toml, ключа нет — потолка нет, запуски как раньше:

  [week_share]
  pantheon = 50   # Пантеон съел столько % недели и больше — новых ночных заходов Пантеона нет
  projects = 50   # то же для всех проектов вместе

Держит только ночью и только новое (autostart, wake — шлюз night.gate); продолжение прерванной (respawn), день и запуск по
живому слову владельца не трогает, ничего не разрешает сверх прежних правил. Доля не больше всей недели: пока неделя ниже
потолка, заход идёт и без журнала. Неделя на потолке или выше, а доля неизвестна, или значение ключа кривое — ночью отказ:
без данных лишнего не открываем.
"""
import math
import os
import tomllib

P = None  # модуль pantheon (lib/pantheon.py) — ставит night.set_core()
num = None  # число по-русски — ставит night
WEEK = 7 * 86400
SECTION = "week_share"
SIDES = {"pantheon": "Пантеон", "projects": "проекты"}
# сам Пантеон: направление, Пританей (его задачи — без направления, inbox) и служебные окна
PANTHEON_SIDE = ("metis-pantheon", "inbox", "zeus", "hestia")

__all__ = ["week_shares", "share_caps", "share_hold", "share_notes", "share_lines"]


def set_core(mod):
    global P
    P = mod


def _usd(row):
    """Расход задачи в $ или None: не записан (0 — сессий задачи не нашли) или кривой."""
    v = row.get("usd")
    ok = isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and v > 0
    return float(v) if ok else None


def side_of(direction):
    return "pantheon" if not direction or direction in PANTHEON_SIDE else "projects"


def week_shares(t, m):
    """Доли недели на момент t по замеру m (night.measure): {"pantheon": п. п.|None, "projects": п. п.|None, "by":
    {проект: п. п.}, "blind": задач без расхода} или None — доли неизвестны."""
    if m["used"] is None or not m["resets"] or m["resets"] <= t:
        return None
    M = P.metrics_mod()
    start = max(m["resets"] - WEEK, m["mark_at"] or 0.0)
    by, blind = {}, []
    for r in M.latest(M.read_rows(os.path.join(P.PANTHEON, "metrics", "tasks.jsonl"))):
        at = M.epoch(r.get("closed_at") or r.get("closed"))
        if at is None or not start <= at <= t:
            continue
        d, usd = str(r.get("direction") or ""), _usd(r)
        if usd is None:
            blind.append(side_of(d))
        else:
            by[d] = by.get(d, 0.0) + usd
    total = sum(by.values())
    if not total:
        return None
    pp = {d: m["used"] * v / total for d, v in by.items()}
    out = {"by": {d: v for d, v in pp.items() if side_of(d) == "projects"}, "blind": len(blind)}
    for side in SIDES:
        x = sum(v for d, v in pp.items() if side_of(d) == side)
        out[side] = None if not x and side in blind else x
    return out


def share_caps():
    """({сторона: потолок в % недели | None — значение кривое}, пометка о файле или ""). Нет файла или раздела — {}. Файл
    не разобран, но раздел в нём назван — потолки есть, а какие — неизвестно (None)."""
    try:
        with open(os.path.join(P.HOME, ".claude", "pantheon", "policy.toml"), "rb") as fh:
            raw = fh.read()
    except FileNotFoundError:
        return {}, ""
    except OSError as e:
        return {}, f"policy.toml не читается ({type(e).__name__}) — потолок, если он там задан, не действует"
    try:
        sec = tomllib.loads(raw.decode("utf-8")).get(SECTION)
    except ValueError:  # не TOML или не UTF-8
        named = f"[{SECTION}]".encode() in raw
        return (dict.fromkeys(SIDES) if named else {}), "policy.toml не разобран" if named else ""
    if sec is None:
        return {}, ""
    if not isinstance(sec, dict):
        return dict.fromkeys(SIDES), f"{SECTION} — не раздел"
    odd = ", ".join(str(k)[:30] for k in sec if k not in SIDES)  # опечатка в ключе не должна молча снять потолок
    return ({s: _pct(sec[s]) for s in SIDES if s in sec},
            f"неизвестный ключ в policy.toml [{SECTION}]: {odd} (есть pantheon и projects)" if odd else "")


def _pct(v):
    ok = isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v <= 100  # nan сравнение не проходит
    return float(v) if ok else None


def _side_why(side, cap, m, shares):
    """Почему сторона side ночью не берёт нового (или пусто)."""
    name = SIDES[side]
    if cap is None:
        return f"потолок доли «{name}» в policy.toml [{SECTION}] не разобран (нужно число 0–100)"
    if m["used"] is not None and m["used"] < cap:  # доля не больше всей недели
        return ""
    got = shares[side] if shares else None
    if got is None:
        return f"доли неизвестны, а неделя не ниже потолка доли «{name}» {num(cap)} %"
    return f"доля «{name}» {num(got)} % недели при потолке {num(cap)} %" if got >= cap else ""


def share_hold(t, m, target):
    """Шлюз нового ночного захода: (можно ли, почему нет). target — имя направления; без имени чья это доля, не
    известно, и держит любой достигнутый потолок."""
    caps = share_caps()[0]
    if target:
        caps = {s: c for s, c in caps.items() if s == side_of(target)}
    if not caps:
        return True, ""
    shares = week_shares(t, m)
    why = next(filter(None, (_side_why(s, c, m, shares) for s, c in caps.items())), "")
    return not why, why + (" — новых ночных заходов этой доли нет" if why else "")


def share_notes():
    """Непорядок с потолком по доле в policy.toml — строка для status и ежедневной сводки; порядок — пусто."""
    note = share_caps()[1]
    return [f"Потолок по доле: {note}"] if note else []


def share_lines(t, m):
    """Строки `pantheon night status`: доли недели и, если потолок по доле задан, он сам."""
    s = week_shares(t, m)
    if s is None:
        out = ["Доли недели: доли неизвестны (в журнале учёта за эту неделю расхода нет)" if m["used"] is not None else
               "Доли недели: доли неизвестны (расхода недели нет)"]
    else:
        def word(side):
            return f"{SIDES[side]} " + ("неизвестно" if s[side] is None else f"{num(s[side])} %")
        names = ", ".join(f"{d} {num(v)} %" for d, v in sorted(s["by"].items(), key=lambda x: (-x[1], x[0])))
        out = [f"Доли недели (оценка по закрытым задачам): {word('pantheon')} · {word('projects')}"
               + (f" ({names})" if names else "")
               + (f" · без записи расхода задач: {s['blind']}" if s["blind"] else "")]
    out += share_notes()
    for side, cap in share_caps()[0].items():
        why = _side_why(side, cap, m, s)
        out.append(f"Потолок по доле: {why} — новых ночных заходов этой доли нет" if why else
                   f"Потолок по доле: {SIDES[side]} — {num(cap)} % недели, не достигнут")
    return out
