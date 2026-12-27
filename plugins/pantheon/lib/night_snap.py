"""Снимок недельного лимита из файлов строки статуса и отметка досрочного сброса (часть lib/night.py, вынесено
metis-1130).
"""
import contextlib
import math
import os

P = None  # модуль pantheon (lib/pantheon.py) — ставит night.set_core()
_finite = None  # night_caps._finite — ставит night

__all__ = ["_text", "_nums", "statusline_dir", "week_lines", "reset_mark_path", "_num_or_none", "reset_mark",
    "stale_after_mark", "NEAR_REPEAT_SEC", "NEAR_RISE_PP", "near_repeated", "mark_lock", "mark_max_save", "mark_write",
    "MARK_JUMP_PP", "REFUTED_SEC", "mark_auto", "_pair", "mark_split", "mark_jump_save", "week_rows", "snapshot"]


def set_core(mod):
    global P
    P = mod


# --- снимок лимита -----------------------------------------------------------------------------------------------

def _text(p):
    try:
        with open(p, encoding="utf-8") as fh:
            return fh.read()
    except (OSError, UnicodeDecodeError):
        return ""


def _nums(line):
    parts = line.split()
    try:
        vals = [float(x) for x in parts[:3]]
    except ValueError:
        return None
    return vals if len(vals) == 3 and all(map(math.isfinite, vals)) else None


def statusline_dir():
    return os.path.dirname(P.LIMIT_SNAPSHOT)


def week_lines():
    """Строки week-usage: [(now, resets_at, pct)] в порядке файла, кривые пропущены."""
    out = []
    for ln in _text(os.path.join(statusline_dir(), "week-usage")).splitlines():
        v = _nums(ln)
        if v:
            out.append(tuple(v))
    return out


def reset_mark_path():
    return P.path("limit", "reset-mark.json")


def _num_or_none(d, key):
    try:
        x = float(d[key])
    except (KeyError, TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def reset_mark():
    """Отметка досрочного сброса недели (pantheon limit reset-mark, metis-1067): (at, resets_at, max|None, pre|None)
    или None. max — наибольший pct недели, увиденный после отметки (его дописывает snapshot); pre — наибольший pct
    этого окна до отметки (пишет reset-mark, metis-1075). Кривые max и pre — как нет."""
    d = P.read_json(reset_mark_path(), {})
    try:
        at, resets = float(d["at"]), float(d["resets_at"])
    except (KeyError, TypeError, ValueError):
        return None
    return at, resets, _num_or_none(d, "max"), _num_or_none(d, "pre")


def stale_after_mark(pct, pre):
    """Замер после отметки — старый pct простаивающего окна (metis-1075): равен максимуму недели до отметки (допуск
    0,5). Окно, простаивавшее с последнего запроса до сброса, пишет seven-day с этим pct и после отметки; в max он
    прибил бы неделю к старому потолку до конца окна. Выше pre замер настоящий: старое окно больше pre не видело.
    Без pre (отметка до metis-1075) — ничего не отсекаем, как раньше. Неделя могла и правда дорасти до pre: одиночному
    замеру не верим, повторённому верим (near_repeated, metis-1079)."""
    return pre is not None and abs(pct - pre) <= 0.5


NEAR_REPEAT_SEC = 1800  # замер около pre держится столько — настоящий рост, а не строка статуса простаивавшего окна
NEAR_RISE_PP = 5.0  # и только если неделя после отметки уже подошла к pre на столько п. п.


def near_repeated(mark, got):
    """Настоящий рост недели до значения около pre после ручной отметки (metis-1079). got — [(pct, now)] замеры после
    отметки; → pct замеров около pre (stale_after_mark), которым можно верить, или [].
    Верим, если всё сразу: 1) неделя после отметки (max) уже не дальше NEAR_RISE_PP от pre — рост идёт через меньшие
    значения; при далёком max или без него это простаивающее окно: оно пишет старый pct со свежим now часами; 2) есть замер с временем не меньше чем на NEAR_REPEAT_SEC позже первого такого
    (один и тот же снимок, прочитанный много раз, — один замер); 3) между ними не было замера ниже полосы pre ± 0,5:
    работающее окно, которое видит меньше, значит, что около pre — старое, и счёт идёт заново.
    seven-day хранит один замер, поэтому время первого — в отметке (поле near); новая отметка начинает счёт заново,
    кривое поле — как нет. STATE не пишется (окно роли) — счёт ведёт плановый проход, здесь замеру не верим.
    Цена ошибки: рост учтён на полчаса позже; рост мимо последних NEAR_RISE_PP виден, только когда замер выше полосы;
    старое окно, которое у самого pre полчаса пишет одно, завысит неделю не больше чем на NEAR_RISE_PP + 0,5."""
    top, pre = mark[2], mark[3]
    if pre is None or top is None or top >= pre - 0.5:  # max уже в полосе: ждать нечего
        return []
    if pre - top > NEAR_RISE_PP:  # далеко: старый pct простаивающего окна, сколько бы он ни держался (metis-1075)
        return []
    old = _num_or_none(P.read_json(reset_mark_path(), {}), "near")
    low = max((at for pct, at in got if pct < pre - 0.5), default=mark[0])
    near = [(pct, at) for pct, at in got if stale_after_mark(pct, pre) and at > low]
    first = min([at for _, at in near] + ([old] if old is not None and old > low else []), default=None)
    if first != old:
        _mark_field_save(mark, "near", first)
    return [pct for pct, at in near if at - first >= NEAR_REPEAT_SEC]


@contextlib.contextmanager
def mark_lock():
    """Общий замок отметки (metis-1526): любая её запись — чтение и запись — под ним. Не взят — OSError."""
    with P.lock("limit-mark") as got:
        if not got:
            raise OSError("блокировка отметки limit-mark не взята — отметку не пишу")
        yield


def mark_max_save(mark, pct):
    """Дописать в отметку новый максимум недели после неё (атомарно, P.write_json). Отметку за это время сменили
    (другие at или resets_at) — не трогаем; там уже больше — не опускаем. STATE не пишется (окно роли) — молча:
    максимум допишет следующий проход с правом записи."""
    with contextlib.suppress(OSError), mark_lock():
        d = P.read_json(reset_mark_path(), {})
        cur = reset_mark()
        if not cur or cur[:2] != mark[:2] or (cur[2] is not None and cur[2] >= pct):
            return
        d["max"] = pct
        P.write_json(reset_mark_path(), d)


def mark_write(t, rows, last, **extra):
    """Записать отметку досрочного сброса окна last (момент t) — ручную (limit reset-mark) или по пробе (probe_accept):
    pre — максимум окна по всем замерам до отметки (metis-1075), его старый pct snapshot не берёт. OSError — наверх."""
    pre = max(r[0] for r in rows if abs(r[1] - last[1]) <= 3600)
    with mark_lock():
        P.write_json(reset_mark_path(), {"at": t, "resets_at": last[1], "pre": pre, "stamp": P.stamp(t),
                                         "week_end": P.stamp(last[1]), **extra})


# После отметки по пробе расход известен точно, и замер строки статуса выше известного больше чем на столько п. п. —
# скачок: старый pct простаивающего окна или большой расход мимо замеров. До ответа пробы он считается настоящим
MARK_JUMP_PP = 5.0
REFUTED_SEC = 7200  # столько опровергнутое пробой число не учитывается; дольше — настоящий рост до него был бы не виден


def mark_auto(t):
    """Отметка, поставленная по пробе (auto): {"refuted": [[pct, время]] — ещё действующие, "probed": время последней
    удачной пробы или None, "jump": (pct, время) или None}; отметка ручная или её нет — None."""
    d = P.read_json(reset_mark_path(), {})
    if not isinstance(d, dict) or d.get("auto") is not True:
        return None
    got = d.get("refuted") if isinstance(d.get("refuted"), list) else []
    j = d.get("jump")
    return {"refuted": [[float(x[0]), float(x[1])] for x in got if _pair(x) and abs(t - x[1]) < REFUTED_SEC],
            "probed": _num_or_none(d, "probed"), "jump": (float(j[0]), float(j[1])) if _pair(j) else None}


def _pair(x):
    return isinstance(x, list) and len(x) == 2 and all(map(_finite, x))


def mark_split(pcts, top, refuted):
    """Замеры после отметки по пробе → (принятые, неподтверждённые скачки). Опровергнутый (допуск 0,5) — ни там, ни там;
    не выше top больше чем на MARK_JUMP_PP — принят; остальные — скачки."""
    ok, left = [], []
    for p in sorted(pcts):
        if any(abs(p - x) <= 0.5 for x, _ in refuted):
            continue
        if p <= top + MARK_JUMP_PP:
            ok.append(p)
            top = max(top, p)
        else:
            left.append(p)
    return ok, left


def mark_jump_save(mark, jump):
    """Записать скачок (pct, время) в отметку или убрать (None): простаивающее окно перезапишет seven-day, а неделя до
    ответа пробы не убывает."""
    _mark_field_save(mark, "jump", list(jump) if jump else None)


def _mark_field_save(mark, key, value):
    """Поле key отметки: значение или убрать (None). Отметку сменили — не трогаем; STATE не пишется (окно роли) —
    молча, как mark_max_save."""
    with contextlib.suppress(OSError), mark_lock():
        d, cur = P.read_json(reset_mark_path(), {}), reset_mark()
        if not cur or cur[:2] != mark[:2]:
            return
        d.pop(key, None)
        if value is not None:
            d[key] = value
        P.write_json(reset_mark_path(), d)


def week_rows():
    """Замеры недели [(pct, resets, now)] по week-usage и seven-day и самый свежий из них (или None)."""
    sd = _nums(_text(os.path.join(statusline_dir(), "seven-day")).strip())
    rows = [(pct, resets, now_) for now_, resets, pct in week_lines()]
    if sd:
        rows.append(tuple(sd))
    # сброс с наибольшим resets_at: простаивающее окно после досрочного сброса пишет старый resets_at позже
    # новых строк, и перенос базы недели не должен идти назад (metis-0246)
    return rows, (max(rows, key=lambda r: (round(r[1] / 3600), r[2])) if rows else None)


def snapshot(t=None):
    """{"five": (pct, resets, at)|None, "week": (pct, resets, at)|None, "at": время замера|None, "mark_at", "sure":
    подтверждённый pct недели|None, "jumps": неподтверждённые скачки после отметки по пробе (mark_split; наибольший —
    уже в week), "jump_at": с какого времени}.
    Неделя не убывает в пределах окна сброса: pct — максимум по seven-day и строкам week-usage с тем же resets_at
    (допуск 1 ч), resets и at — от самого свежего замера (простаивающее окно пишет старый pct позже других).
    Досрочный сброс с тем же resets_at (metis-1067) отмечает владелец (`pantheon limit reset-mark`): при отметке
    того же окна (допуск 1 ч) замеры с now раньше отметки не учитываются, неделя — максимум по замерам после неё и
    max отметки; ни того ни другого — неделя неизвестна. Строка статуса после сброса week-usage не пишет (только
    pct выше максимума окна), а seven-day перезаписывают и простаивающие окна со старым pct, поэтому максимум после
    отметки хранит сама отметка (поле max, mark_max_save): неделя снова не убывает (metis-0243). Новая отметка —
    max заново; отметка другого окна не действует. Замер около pre (максимум до ручной отметки) входит в неделю,
    только если повторён (near_repeated, metis-1079). По падению pct сброс не угадывается (ревью argus #417)."""
    t = P.now() if t is None else t
    five = _nums(_text(P.LIMIT_SNAPSHOT).strip())
    rows, last = week_rows()
    week = mark_at = sure = jump_at = None
    jumps = []
    if rows:
        pcts = [r[0] for r in rows if abs(r[1] - last[1]) <= 3600]
        mark = reset_mark()
        if mark and abs(mark[1] - last[1]) <= 3600:
            mark_at = mark[0]  # время отметки этого окна — сброс для ночи (week_reset, metis-1498)
            auto = mark_auto(t) if mark[2] is not None else None
            if auto:  # старое число здесь отсекает refuted со сроком, а не pre навсегда
                since = max(mark[0], auto["probed"] or 0.0)
                got = [r[0] for r in rows if abs(r[1] - last[1]) <= 3600 and r[2] >= since]
                old = auto["jump"]
                seen, jumps = mark_split(got + ([old[0]] if old else []), mark[2], auto["refuted"])
            else:
                got = [(r[0], r[2]) for r in rows if abs(r[1] - last[1]) <= 3600 and r[2] >= mark[0]]
                seen = [x for x, _ in got if not stale_after_mark(x, mark[3])] + near_repeated(mark, got)
            if seen and (mark[2] is None or max(seen) > mark[2]):
                mark_max_save(mark, max(seen))
            if auto:
                new = (max(jumps), old[1] if old else t) if jumps else None
                jump_at = new[1] if new else None
                if new != old:
                    mark_jump_save(mark, new)
            pcts = seen + ([mark[2]] if mark[2] is not None else [])
        if pcts:
            sure = max(pcts)
            week = (max([sure, *jumps]), last[1], last[2])
    ats = [x[2] for x in (five, week) if x]
    return {"five": tuple(five) if five else None, "week": week, "at": max(ats) if ats else None, "mark_at": mark_at,
            "sure": sure, "jumps": jumps, "jump_at": jump_at}
