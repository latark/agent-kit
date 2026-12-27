"""Разрастание копий .claude/worktrees (metis-0619): дежурный считает их и объём по репозиториям и предупреждает владельца
заранее, сам ничего не удаляет (уборка — watch.worktrees). Проверка «число копий» прохода pantheon watch, раз в 5 мин.

Число — папки в <репозиторий>/.claude/worktrees (ссылки не в счёт), каждый проход. Объём — `du` по одной копии за проход:
у репозитория с десятками копий общий du не уложился бы в срок. Замеры копий — STATE/wt-storm.json, повтор через
REMEASURE; объём репозитория — сумма известных. Порог пройден уже по известным — тревога; снимается, только когда измерены
все копии и сумма в норме: неизмеренная копия и сбой du — «не знаю». Одна строка в alerts.md на репозиторий и вид."""
import hashlib
import os
import shlex

MAX_COPIES = 20             # копий в репозитории больше — тревога
MAX_MB = 10 * 1024          # объём копий репозитория по du больше — тревога
REMEASURE = 6 * 3600        # с: замер копии старше — мерим заново (и после сбоя du — не раньше)
STATE_FILE = "wt-storm.json"


def copies(root):
    """Папки копий репозитория: [путь]; нет папки — []; не прочитать — None («не знаю»)."""
    base = os.path.join(root, ".claude", "worktrees")
    try:
        with os.scandir(base) as it:
            return sorted(e.path for e in it if e.is_dir(follow_symlinks=False))
    except (FileNotFoundError, NotADirectoryError):
        return []
    except OSError:
        return None


def measure(old, paths, du, t):
    """Замеры копий: {путь: {time, mb}} — прежние (пропавшие копии забыты) и не больше одного нового: сперва неизмеренная,
    иначе самая старая из старше REMEASURE. mb None — du не ответил. → (замеры, менялись ли)."""
    now = {p: old[p] for p in paths if isinstance(old.get(p), dict) and isinstance(old[p].get("time"), (int, float))}
    due = [p for p in paths if p not in now or not 0 <= t - now[p]["time"] < REMEASURE]
    if due:
        p = min(due, key=lambda x: now[x]["time"] if x in now else float("-inf"))
        now[p] = {"time": t, "mb": du(p)}
    return now, now != old


def check(core, roots, du, t):
    """Счёт и тревоги по основным копиям roots. core — модуль pantheon, du(путь) → МБ или None."""
    found = {r: copies(r) for r in dict.fromkeys(roots)}
    path = core.path(STATE_FILE)
    old = core.read_json(path, {})
    old = old if isinstance(old, dict) else {}
    # репозиторий не прочитан — его замеры не забываем: в следующий раз не мерить всё заново
    lost = tuple(os.path.join(r, ".claude", "worktrees") + os.sep for r, c in found.items() if c is None)
    kept = {p: v for p, v in old.items() if lost and p.startswith(lost)}
    now, _ = measure(old, [p for c in found.values() for p in c or ()], du, t)
    if {**kept, **now} != old:
        core.write_json(path, {**kept, **now})
    for root, paths in found.items():
        if paths is None:
            continue
        sizes = [now.get(p, {}).get("mb") for p in paths]
        known = sum(x for x in sizes if x is not None)
        say(core, root, "n", len(paths) > MAX_COPIES, True, f"{len(paths)} копий, порог {MAX_COPIES}")
        say(core, root, "mb", known > MAX_MB, None not in sizes,
            f"копии занимают {known / 1024:.1f} ГБ, порог {MAX_MB / 1024:g} ГБ")


def say(core, root, kind, bad, sure, text):
    """Тревога на состояние: bad — одна строка, пока не снимется; снимается, только если sure («знаем, что в норме»)."""
    key = f"watch-wt-storm-{kind}-{hashlib.sha1(os.fsencode(root)).hexdigest()[:12]}"
    if bad:
        core.alert_once(key, "1", f"копии .claude/worktrees в {core.tilde(root)} разрастаются: {text}. Что уберётся само и "
                        f"что держит — pantheon wt plan {shlex.quote(root)}", "watch")
    elif sure:
        core.clear_once(key)
