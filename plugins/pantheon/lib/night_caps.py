"""Потолок владельца [limits.owner_cap] и разрешение [limits.allow]: разбор записей schedule.toml на момент t (часть
lib/night.py, вынесено metis-1130). Формат записей — шапка night.py.
"""
import contextlib
import math
import os
from datetime import date, datetime, time as dtime, timedelta

P = None  # модуль pantheon (lib/pantheon.py) — ставит night.set_core()
measure = when = None  # замер недели и подпись срока — ставит night
WEEK = 7 * 86400


def _leaf(name):
    """Соседний модуль lib/<name>.py по пути файла: lib не в sys.path."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("pantheon_" + name, os.path.join(os.path.dirname(
        os.path.abspath(__file__)), name + ".py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m

__all__ = ["_finite", "_cap_moment", "cap_read", "allow_read", "_by_request", "_NightRules", "_limit_req",
    "_limit_runs", "one_run", "child_env", "allow_for", "owner_cap"]


def set_core(mod):
    global P
    P = mod


def _finite(v):
    """Конечное число (не bool): nan и inf из TOML сравнения порогов молча выключают."""
    try:
        return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
    except OverflowError:  # целое TOML больше float
        return False


def _cap_moment(v):
    """Поле срока потолка → (начало, конец): дата — сутки целиком; дата-время TOML или «ГГГГ-ММ-ДД ЧЧ:ММ» — этот
    момент (начало = конец). Иначе ValueError."""
    if isinstance(v, datetime):  # раньше date: datetime — его подкласс
        return v.timestamp(), v.timestamp()
    if isinstance(v, date):
        return (datetime.combine(v, dtime()).timestamp(),
                datetime.combine(v + timedelta(days=1), dtime()).timestamp())
    if isinstance(v, str):
        s = v.strip().replace("T", " ")
        with contextlib.suppress(ValueError):
            return _cap_moment(datetime.strptime(s, "%Y-%m-%d %H:%M"))
        with contextlib.suppress(ValueError):
            return _cap_moment(datetime.strptime(s, "%Y-%m-%d").date())
    raise ValueError(f"срок {str(v)[:40]!r} — не дата")


def cap_read(t, m=None):
    """(потолок, пометка) из [limits.owner_cap] на момент t. Потолок — {"pct", "decision", "scope"} или None; пометка —
    почему не действует ("" — раздела нет). Есть свой срок (date, until-дата) — ключ "ends": с этого момента потолка нет. m — замер (нужен сброс недели для until = "reset"), иначе считается."""
    try:
        lim = P.load_schedule().get("limits")
    except Exception as e:  # noqa: BLE001 — нет или битый schedule.toml: как без потолка
        return None, f"schedule.toml не прочитать ({type(e).__name__})"
    c = lim.get("owner_cap") if isinstance(lim, dict) else None
    if c is None:
        return None, ""
    if not isinstance(c, dict):
        return None, "запись [limits.owner_cap] не разобрана: не таблица"
    pct = c.get("pct")
    if not _finite(pct) or not 0 < pct <= 100:
        return None, "запись [limits.owner_cap] не разобрана: pct — не число от 0 до 100"
    cap = {"pct": float(pct), "decision": " ".join(str(c.get("decision") or "").split())[:80], "scope": "каждую неделю"}
    try:
        if c.get("date") is not None:  # старый вид (metis-0275): один день
            a, b = _cap_moment(c["date"])
            if not a <= t < b:
                return None, f"потолок на {datetime.fromtimestamp(a).strftime('%d.%m')} — не сегодня"
            cap.update(scope=f"на {datetime.fromtimestamp(a).strftime('%d.%m')}", ends=b)
            return cap, ""
        since = _cap_moment(c["since"]) if c.get("since") is not None else None
        if since and t < since[0]:
            return None, f"действует с {P.stamp(since[0])}"
        u = c.get("until")
        if u is None:
            return cap, ""
        if u == "reset":
            if since is None:
                return None, "запись [limits.owner_cap] не разобрана: until = \"reset\" без since — неизвестно, какая неделя"
            r = (m if m is not None else measure(t)).get("resets")
            # неделя началась позже конца since (дата — конец суток, время — этот момент; допуск часа: сброс в снимке
            # гуляет) — потолок прошлой недели истёк. Дата дня сброса, записанная после часа сброса, держит до
            # следующего сброса: потолок только сужает, неоднозначный день лучше продлить (metis-0403, argus B)
            if r and r - WEEK > since[1] + 3600:
                return None, f"истёк: до сброса недели после {P.stamp(since[0])[:10]}"
            cap["scope"] = "до сброса недели" + (f" ({when(r)})" if r and r > t else "")
            return cap, ""
        a, b = _cap_moment(u)
        if t >= b:
            return None, f"истёк {datetime.fromtimestamp(b - 1).strftime('%d.%m')}"
        cap.update(scope=f"каждую неделю по {datetime.fromtimestamp(b - 1).strftime('%d.%m')}", ends=b)
        return cap, ""
    except (ValueError, TypeError, OverflowError, OSError) as e:
        return None, f"запись [limits.owner_cap] не разобрана: {str(e)[:80]}"


def allow_read(t):
    """(разрешение, пометка) из [limits.allow] на момент t. Разрешение — {"pct", "decision", "until"} или None; пометка —
    почему не действует ("" — раздела нет). metis-1124."""
    try:
        lim = P.load_schedule().get("limits")
    except Exception as e:  # noqa: BLE001 — нет или битый schedule.toml: как без разрешения
        return None, f"schedule.toml не прочитать ({type(e).__name__})"
    c = lim.get("allow") if isinstance(lim, dict) else None
    if c is None:
        return _by_request(t, "")
    if not isinstance(c, dict):
        return None, "запись [limits.allow] не разобрана: не таблица"
    pct = c.get("pct")
    if not _finite(pct) or not 0 < pct <= 100:
        return None, "запись [limits.allow] не разобрана: pct — не число от 0 до 100"
    if c.get("until") is None:
        return None, "запись [limits.allow] не разобрана: нет until"
    try:
        end = _cap_moment(c["until"])[1]
    except (ValueError, TypeError, OverflowError, OSError) as e:
        return None, f"запись [limits.allow] не разобрана: {str(e)[:80]}"
    if t >= end:  # план трения 13.12, п. 1.7: истёкшая запись не заслоняет заявку с «да» владельца
        return _by_request(t, f"истекло {P.stamp(end)}")
    tg = c.get("target")
    if tg is not None and not (isinstance(tg, str) and tg.strip()) and not (
            isinstance(tg, list) and tg and all(isinstance(x, str) and x.strip() for x in tg)):
        return None, "запись [limits.allow] не разобрана: target — не строка и не список строк"
    targets = None if tg is None else tuple(x.strip() for x in ([tg] if isinstance(tg, str) else tg))
    decision = " ".join(str(c.get("decision") or "").split())[:80]
    if targets and not decision:  # разрешение на названный запуск — только по слову владельца с [id]
        return None, "запись [limits.allow] не разобрана: у разрешения с target нет decision ([id] слова владельца)"
    if targets and not decision.strip("[]").startswith("limit-"):  # metis-1285: слово с другим [id] запуск не открывает
        return None, "запись [limits.allow] не разобрана: decision с target должен быть [limit-…]"
    runs = c.get("runs")
    if runs is not None and (isinstance(runs, bool) or not isinstance(runs, int) or runs < 1 or not targets):
        return None, "запись [limits.allow] не разобрана: runs — целое от 1 и только с target"
    if runs is not None and _limit_runs().runs_out(decision, runs):
        return _by_request(t, _limit_runs().out_why(decision, runs))
    return {"pct": float(pct), "until": end, "targets": targets, "decision": decision, "runs": runs}, ""


def _by_request(t, note):
    """metis-1459: нет действующей записи [limits.allow] — разрешение по заявке `pantheon limit request` с «да» владельца
    (lib/limit_req.py); нет и его — (None, note)."""
    try:
        g = _limit_req().granted(t, _NightRules)
    except Exception:  # noqa: BLE001 — сбой чтения заявок: как без разрешения
        g = None
    return (g, "") if g else (None, note)


_LR, _RUNS = [], []


class _NightRules:
    """Что lib/limit_req.py берёт из night: разбор until и счёт запусков (модуль загружен без sys.modules)."""
    _cap_moment = staticmethod(lambda u: _cap_moment(u))
    limit_runs = staticmethod(lambda: _limit_runs())


def _limit_req():
    if not _LR:
        m = _leaf("limit_req")
        m.set_core(P)
        _LR.append(m)
    return _LR[0]


def _limit_runs():
    if len(_RUNS) == 0:
        _RUNS.append(_leaf("limit_runs"))
        _RUNS[0].set_core(P)
    return _RUNS[0]


def one_run(name, start, lost, t=None):
    """Старт окна name со списанием запуска по разрешению с runs (lib/limit_runs.py)."""
    return _limit_runs().one_run(name, start, lost, allow_for, P.now() if t is None else t)


def child_env(name):
    """Окружение дочернего pantheon start name (watch.start_new): с пропуском шлюза по разрешению с runs."""
    return _limit_runs().child_env(P.claude_env(), name)


def allow_for(t, target=None):
    """Действующее разрешение [limits.allow] для запуска target (имя направления или окна) или None. Разрешение без
    target — для всех запусков; с target — только для названных: остальным оно не действует (metis-1128, слово владельца
    с [id] открывает именно названный запуск)."""
    al = allow_read(t)[0]
    if al and al["targets"] and (not target or target not in al["targets"]):
        return None
    return al


def owner_cap(t, m=None, target=None):
    """Действующий потолок владельца на момент t ({"pct", "decision", "scope"}) или None. Действующее разрешение
    [limits.allow] с pct ниже потолка (или без потолка) — тоже потолок: на его pct стоп (metis-1124). Разрешение с
    target для запуска target заменяет потолок и выше него: слово владельца с [id] на именно этот запуск (metis-1128)."""
    cap = cap_read(t, m)[0]
    al = allow_for(t, target)
    if al and (cap is None or al["pct"] < cap["pct"] or (al["targets"] and al["pct"] != cap["pct"])):
        return {"pct": al["pct"], "decision": al["decision"], "scope": f"разрешение до {P.stamp(al['until'])}", "until": al["until"]}
    return cap
