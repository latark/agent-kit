"""Срок задачи в пачке (metis-0756): старый due задачи из прежней жизни не даёт ложной просрочки.

Начало пачки — раннее из start и night пачки, без них — created; конец — её due. Пачка без due срок задач не трогает.
Только стандартная библиотека; задачи — словарь load_tasks: {id: (путь, шапка, текст)}.
"""

CLOSED = ("done", "dropped")
LINE_MAX = 300 - len("журнал: ")  # снимок Зевса (snapshot.s_alerts) режет текст тревоги на 300 знаках вместе с пометкой


def window(sid, tasks):
    """(начало ГГГГ-ММ-ДД, due пачки) или None — не пачка или у неё нет due."""
    s = tasks.get(sid, (None, {}, None))[1]
    if s.get("type") != "story" or not s.get("due"):
        return None
    end = str(s["due"])
    starts = [str(s[k])[:10] for k in ("start", "night") if s.get(k)]
    start = min(starts) if starts else str(s.get("created") or end)[:10]
    return min(start, end[:10]), end


def inherited(head, tasks):
    """due пачки для задачи, которую в неё кладут: своего нет или он раньше начала пачки. Иначе None."""
    w = window(head.get("parent"), tasks) if head.get("type") == "task" else None
    if w and (not head.get("due") or str(head["due"])[:10] < w[0]):
        return w[1]
    return None


def on_new(head, load):
    """task new --parent без --due: срок берётся из пачки. load() → tasks."""
    if head.get("parent") and not head.get("due"):
        due = inherited(head, load())
        if due:
            head["due"] = due


def on_set(tasks, tid, changes, note):
    """Прикрепление к другой пачке (task set parent=, task attach) → (changes, note) со сроком пачки.
    due, названный в той же правке, главнее."""
    head = tasks[tid][1]
    par = changes.get("parent")
    if not par or par == head.get("parent") or "due" in changes:
        return changes, note
    due = inherited(dict(head, parent=par), tasks)
    if not due:
        return changes, note
    was = head.get("due")
    said = f"срок из пачки: {due}" + (f" (был {was})" if was else "")
    return dict(changes, due=due), f"{note}; {said}" if note else said


def effective(head, tasks, due_ts):
    """Срок, по которому считается просрочка: due задачи раньше due пачки — срок пачки."""
    own = head.get("due")
    w = window(head.get("parent"), tasks) if own and head.get("type") == "task" else None
    if not w:
        return own
    a, b = due_ts(own), due_ts(w[1])
    return w[1] if a is not None and b is not None and a < b else own


def warnings(tasks):
    """[(id, текст)] для pantheon check: due открытой задачи вне срока её пачки."""
    out = []
    for tid, (_, h, _b) in sorted(tasks.items()):
        if h.get("type") != "task" or h.get("status") in CLOSED or not h.get("due"):
            continue
        w = window(h.get("parent"), tasks)
        if w and not w[0] <= str(h["due"])[:10] <= w[1][:10]:
            out.append((tid, f"due задачи вне срока её пачки: {h['due']}, пачка {h['parent']} — {w[0]}…{w[1][:10]}"))
    return out


def batch_line(new):
    """[(id, срок)] → сводка не длиннее LINE_MAX: не поместившиеся задачи не режутся молча, а названы числом."""
    head = f"просрочены задачи ({len(new)}): "
    items = [f"{tid} (срок {d})" for tid, d in new]
    line, n = head + ", ".join(items), len(items)
    while len(line) > LINE_MAX and n > 1:
        n -= 1
        line = head + ", ".join(items[:n]) + f" и ещё {len(items) - n} — на доске"
    return line


def tell_overdue(late, state, tasks, alert, primary):
    """late — {id: срок} просроченных этого прохода доски; новые с прошлого прохода (state["overdue"]) — одной строкой
    alerts.md (metis-1025), одна новая — своей. Копия (не primary) просрочки не смотрит и отметку не трогает."""
    if not primary:
        return
    told = state.get("overdue")
    told = told if isinstance(told, dict) else {}  # битая отметка — все просрочки новые, проход доски не падает
    new = [(tid, d) for tid, d in late.items() if told.get(tid) != d]
    if len(new) == 1:
        tid, d = new[0]
        alert(f"overdue-{tid}", d, f"просрочена: {tasks[tid][1].get('title')} ({tid}), срок {d}", "board")
    elif new:
        alert("overdue-batch", ",".join(f"{tid}={d}" for tid, d in new), batch_line(new), "board")
    state["overdue"] = late
