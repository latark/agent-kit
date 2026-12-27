"""Ревью argus в своде недели (metis-0112): итоги, снятые «вернуть» и «подозрительно чисто».

Источник — реестр шлюза STATE/merge-gate/records.jsonl. В нём только вердикты: замечание, с которым argus всё-таки
принял PR, туда не пишется, поэтому «ревью без замечаний» здесь — ревью без «вернуть».

Подозрительно чисто — argus репозитория только принимает дольше CLEAN_DAYS: либо код безупречен, либо ревью перестало
искать. Снятое «вернуть» — тот же argus принял тот же head без новой правки: замечание отклонено. Отклонение внутри
принятого ревью нигде не записано — «нет данных».
"""
from collections import defaultdict

NO_DATA = "нет данных"
DAY = 86400
# Порог — по реестру за 15.10–27.12.2026: argus возвращал около 29 % вердиктов, а промежуток между «вернуть» в живом
# репозитории бывал и до 12 дней, но при считаных ревью. Поэтому условий два. Неделя — период свода: короче неё пауза
# обычна. Десять «принять» подряд при доле «вернуть» 29 % случайны в 3 % случаев (0,71 в степени 10); меньше — мало ревью.
CLEAN_DAYS = 7
CLEAN_MIN = 10


def verdicts(records, epoch):
    """Вердикты argus по времени: [(время, repo, номер PR, SHA, кто, «вернул ли»)]. epoch — разбор времени учёта."""
    out = []
    for r in records:
        by, repo, t = r.get("by"), r.get("repo"), epoch(str(r.get("time")))
        if r.get("kind") in ("accept", "reject") and isinstance(by, dict) and by.get("agent_type") == "argus" \
                and isinstance(repo, list) and repo and t is not None:
            out.append((t, str(repo[0]).lower(), str(r.get("pr")), str(r.get("sha")).lower(),
                        str(by.get("agent_id") or ""), r["kind"] == "reject"))
    return sorted(out)


def withdrawn(found, w0, t):
    """Сколько «вернуть» за неделю снял тот же argus на том же head; argus без id не сличить — не в счёт."""
    returned, n = set(), 0
    for at, *key, rejected in found:
        key = tuple(key)
        if rejected:
            returned.add(key)
        elif key[-1] and key in returned:
            returned.discard(key)
            n += w0 <= at <= t
    return n


def clean(found, t):
    """[(repo, дней, «принять» подряд)] — где argus давно ничего не возвращал. Дни — от последнего «вернуть» (не было —
    от первого вердикта) до последнего «принять»; репозиторий без ревью за CLEAN_DAYS не в счёт: там нечего искать."""
    by = defaultdict(list)
    for at, repo, _, _, _, rejected in found:
        if at <= t:
            by[repo].append((at, rejected))
    out = []
    for repo, rows in sorted(by.items()):
        back = [i for i, (_, rejected) in enumerate(rows) if rejected]
        start, streak = rows[back[-1] if back else 0][0], len(rows) - (back[-1] + 1 if back else 0)
        days = (rows[-1][0] - start) / DAY
        if days > CLEAN_DAYS and streak >= CLEAN_MIN and t - rows[-1][0] <= CLEAN_DAYS * DAY:
            out.append((repo, int(days), streak))
    return out


def section(records, epoch, w0, t):
    found = verdicts(records, epoch)
    lines = ["## Ревью argus за неделю (metis-0112)", "",
             "По реестру шлюза: в нём вердикты, а не замечания. «Подозрительно чисто» — в репозитории дольше "
             f"{CLEAN_DAYS} дней ни одного «вернуть» и не меньше {CLEAN_MIN} «принять» подряд.", ""]
    if not found:
        return lines + [f"- Вердикты: {NO_DATA}", f"- Подозрительно чисто: {NO_DATA}",
                        f"- Отклонённые замечания: {NO_DATA}", ""]
    week = [rejected for at, *_, rejected in found if w0 <= at <= t]
    lines.append(f"- Вердикты: «принять» — {len(week) - sum(week)}, «вернуть» — {sum(week)}" if week
                 else "- Вердикты: за неделю ревью не было")
    lines += [f"- Подозрительно чисто: {repo} — {days} дн. без «вернуть», «принять» подряд: {n}"
              for repo, days, n in clean(found, t)] or ["- Подозрительно чисто: таких репозиториев нет"]
    return lines + [f"- Отклонённые замечания: снятых «вернуть» на том же head — {withdrawn(found, w0, t)}; замечания, "
                    f"отклонённые внутри принятого ревью, — {NO_DATA} (не записываются)", ""]
