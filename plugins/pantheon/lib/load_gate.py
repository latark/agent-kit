"""Перегруженный Mac: самозапуск ждёт (metis-0700). Часть lib/night.py, P ставит set_core.

load_wait(target, t, per_core) — причина отложить самозапуск или «». Нужны оба признака: load1 выше per_core на ядро
([limits] load_per_core в schedule.toml, по умолчанию 2) и заняты оба места очереди heavy (locks/heavy-cmd-1, -2).
Одна высокая нагрузка бывает от сборки или Spotlight, одна занятая очередь — обычный прогон. Признак не узнать —
не держим. Числа в причине нет: она повторяется каждый проход, и меняющийся текст слал бы новую строку тревоги.
Число — в capacity.jsonl (result «deferred», origin «autostart»), строка на направление раз в LOG_GAP; отметка —
load-gate.json. PANTHEON_DRYRUN=1 — без записи."""
import os

P = None  # модуль pantheon — ставит set_core()
SLOTS = ("heavy-cmd-1", "heavy-cmd-2")  # места очереди, как SLOTS в bin/heavy
LOG_GAP = 600
__all__ = ["load_wait"]


def set_core(mod):
    global P
    P = mod


def load1():
    try:
        return os.getloadavg()[0]
    except OSError:
        return None


def load_wait(target, t, per_core):
    load, top = load1(), per_core * (os.cpu_count() or 1)
    if load is None or load <= top or not all(P.lock_held(s) is True for s in SLOTS):
        return ""
    why = f"Mac перегружен: нагрузка выше {top:g} и оба места heavy заняты"
    _log(target or "?", t, load, why)
    return why


def _log(target, t, load, why):
    if os.environ.get("PANTHEON_DRYRUN") == "1":
        return
    seen = P.read_json(P.path("load-gate.json"), {})
    seen = seen if isinstance(seen, dict) else {}
    last = seen.get(target)
    if isinstance(last, (int, float)) and 0 <= t - last < LOG_GAP:
        return
    try:
        P.write_json(P.path("load-gate.json"), {**seen, target: t})
    except OSError:
        return  # без отметки строка писалась бы каждый проход и вытеснила бы из журнала замеры запусков
    P.capacity_log({"t": round(t), "at": P.stamp(t), "target": target, "origin": "autostart", "load1": round(load, 1),
                    "result": "deferred", "why": why})
