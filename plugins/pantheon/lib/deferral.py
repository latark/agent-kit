"""metis-0834: вопрос владельцу после DEFER_LIMIT «отложить» по задаче не повторяется (вызов — шаг 5а board_sync
в tasks.py). Модуль tasks передаётся аргументом T: его грузят и под другим именем."""
import os
import re
import time

# metis-0834: после DEFER_LIMIT «отложить» по одной задаче тот же вопрос владельцу не повторяется (athena-0205 переносили
# 11 раз, проход каждые часы снова спрашивал). Вместо этого координатору направления (Зевсу — у входящих и у
# направления без координатора) уходит задача «найти исполнителя или решение», а владельцу — строка суточной сводки.
DEFER_LIMIT = 3
# metis-0995: переносом считается ответ, у которого выбранный вариант ЦЕЛИКОМ «отложить / перенести / спроси позже /
# завтра / через N / напомни». Подстрока не годится: «не переноси», «перенос данных», «без переноса сроков»,
# «закрыть 20, отложить 33» переносом не являются.
_MARK_RE = re.compile(r"^\s*(?:[A-Za-zА-Яа-я]|\d{1,2})\s*(?:[—–-]\s+|[).:]\s*)")
_WHEN = (r"(?:до|на\s+(?:завтра|потом|позже|\d+|неделю|месяц|день|час|выходные)|ещ[ёе]|позже|потом|завтра|"
         r"через\s+\S+|вопрос|решение)")
DEFER_RE = re.compile(
    r"^(?:(?:отложи(?:ть|м)?|перенес(?:ти|и|[ёе]м)|перенеси)(?:\s+" + _WHEN + r"\b.*)?"
    r"|спроси(?:\s+меня)?\s+(?:ещ[ёе]|позже|завтра|через)\b.*"
    r"|завтра|потом|позже|через\s+\d+\s+\S+.*|напомни(?:\s+(?:позже|завтра|потом|через)\b.*)?)$", re.I)
WINDOW_ANSWER_RE = re.compile(r"^## \d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} · (?:окно вопросов|ответ в чате)\s*$", re.M)


def _read_zeus_log(board_log_path):
    """owner-log/zeus.md рядом с журналом доски; нет файла — пусто."""
    try:
        with open(os.path.join(os.path.dirname(board_log_path), "zeus.md"), encoding="utf-8") as fh:
            return fh.read()
    except (OSError, UnicodeDecodeError):
        return ""


def _qkey(text):
    """Вопрос для сверки — в одну строку, без пробелов по краям (как tasks._question_key)."""
    t = re.sub(r"\s+", " ", str(text or "")).strip()
    return t[1:] if re.match(r"\\[-*+]\s*\[", t) else t


def is_defer(answer):
    """Выбранный вариант целиком — «отложить / перенести / спроси позже / завтра / через N / напомни». Буква или номер
    варианта, скобки («(совет)») и конечная пунктуация не в счёт; отрицание и перенос чего-то другого — нет."""
    t = _MARK_RE.sub("", str(answer or ""), count=1)
    t = re.sub(r"\([^)]*\)", " ", t)
    t = re.sub(r"\s+", " ", t).strip(" .!,;")
    return bool(DEFER_RE.match(t))


def deferral_counts(board_recs, zeus_log_text="", heads=None):
    """{id задачи: сколько раз владелец отложил ТЕКУЩИЙ вопрос} — ответы доски (owner-log/board.jsonl, kind answer) и окна
    вопросов с чатом (owner-log/zeus.md: «вопрос: [id] …», «ответ: …»), где вариант целиком «отложить» (is_defer).
    heads — {id: шапка задачи}: тогда считаются только ответы на нынешний вопрос и нынешние варианты; новый вопрос
    или смена вариантов счётчик обнуляет (запись без вопроса или обрезанная — не считается). Без heads — по задаче целиком."""
    heads = heads or {}

    def current(tid, rq, ans):
        h = heads.get(tid)
        if h is None:
            return True
        q = _qkey(h.get("question"))
        opts = [_qkey(o) for o in h.get("options") or []]
        if opts and _qkey(ans) not in opts:
            return False
        return not q or (bool(_qkey(rq)) and len(rq or "") < 2000 and _qkey(rq) == q)

    out = {}
    for tid, recs in (board_recs or {}).items():
        n = sum(1 for r in recs if r.get("kind") == "answer" and is_defer(r.get("answer"))
                and current(tid, r.get("question"), r.get("answer")))
        if n:
            out[tid] = n
    text = zeus_log_text or ""
    heads_ = list(WINDOW_ANSWER_RE.finditer(text))
    for k, m in enumerate(heads_):
        block = text[m.end():heads_[k + 1].start() if k + 1 < len(heads_) else len(text)]
        q = re.match(r"\s*вопрос: \[([a-z0-9][a-z0-9-]{0,40})\]([^\n]*)", block)
        a = re.search(r"^ответ: (.+)$", block, re.M)
        if not (q and a and is_defer(a.group(1))):
            continue
        h = heads.get(q.group(1))
        if h is not None:  # в журнале окна первая строка вопроса: должна быть началом нынешнего
            hq, zq = _qkey(h.get("question")), _qkey(q.group(2))
            if hq and not (zq and hq.startswith(zq)):
                continue
        out[q.group(1)] = out.get(q.group(1), 0) + 1
    return out


def defer_escalation(T, pantheon, t, tid, head, n, registry):
    """Поручение координатору (задача task_new, как у остальных путей тика): найти исполнителя или решение вместо
    очередного вопроса владельцу. → id новой задачи."""
    d = head.get("direction")
    hq = any(d in r["directions"] and r.get("hq_led") for r in (registry or {}).values())
    owner = "zeus" if hq or d in (None, "", "inbox") else d
    title = f"Найти исполнителя или решение по {tid}: владелец отложил вопрос {n} раз"
    text = (f"Владелец {n} раз отложил вопрос по [[{tid}]] ({T.one_line(head.get('title') or tid)[:120]}). Плановый проход "
            f"больше не пингует его по этой задаче. Найди, что снимает вопрос без владельца: Харон (браузер), `pantheon "
            f"outside`, другая роль или готовое решение. Нашёл — запиши в задачу {tid} и сними вопрос; не нашёл — один "
            f"раз вернись к владельцу с новым вариантом, а не тем же вопросом. Отложенные вопросы владелец видит "
            f"одной суточной сводкой.")
    ndir = d if d and d != "inbox" and os.path.isdir(os.path.join(pantheon, "directions", d)) else "inbox"
    new, _ = T.task_new(pantheon, t, ndir, title, project=head.get("project") if ndir != "inbox" else "входящие",
                      owner=owner, actor="плановый проход", text=text, priority=2,
                      done_when=[f"по {tid} назван исполнитель или решение, либо владельцу задан один новый вопрос"])
    return new


def hold(T, pantheon, t, tasks, cards, log_path, registry, primary, policy, alert, done_lines):
    """Шаг 5а доски (T — модуль tasks): задачи, ждущие владельца и отложенные DEFER_LIMIT раз. Каждой — один раз
    поручение координатору и строка суточной сводки; → их id (пингов по ним нет)."""
    defers = deferral_counts(T.owner_answers_all(log_path), _read_zeus_log(log_path),
                             {tid: h for tid, (_, h, _) in tasks.items()})
    held = {tid for tid, (_, h, _) in tasks.items() if defers.get(tid, 0) >= DEFER_LIMIT
            and h.get("status") == "waiting" and h.get("waiting_on") == "human" and T._live(h, t)}
    for tid in sorted(held):
        st = cards.setdefault(tid, {})
        if primary and not st.get("defer_task"):  # поручение координатору — один раз на задачу
            try:
                st["defer_task"] = defer_escalation(T, pantheon, t, tid, tasks[tid][1], defers[tid], registry)
                done_lines.append(f"{tid}: вопрос отложен {defers[tid]} раз — поручение {st['defer_task']}")
            except (ValueError, OSError) as e:
                alert(f"defer-task-{tid}", "1", f"отложенный {defers[tid]} раз вопрос {tid}: поручение координатору "
                      f"не создать ({e})", "board")
        if policy is not None:  # владельцу — строка суточной сводки (очередь дайджеста), не пинг
            policy.later("defer", tid, f"↻ Отложен {defers[tid]} раз, не спрашиваю снова: "
                                       f"{T.one_line(tasks[tid][1].get('title') or tid)[:100]}"
                                       + (f" — поручение {st['defer_task']}" if st.get("defer_task") else ""))
    return held


# metis-1453: окно athena 29.11 пять раз возвращалось с вопросом, на который владелец уже ответил: фраза запуска «ответа
# на это нет, задай вопрос снова» ответов не искала. Здесь — поиск ответа и предел повторов одного вопроса.
ASK_REPEAT_MAX = 2
ASK_REPEAT_DAYS = 14  # после предела подъём срока не продлевает; под общим ярлыком новый запрос разрешён (metis-1560)
_LEAD_ID = re.compile(r"\s*\[([a-z0-9][a-z0-9-]{0,40})\]\s*")
_LAUNCH_ASK = re.compile(r"(?:запустить|перезапустить|вернуть)\s+[a-z][a-z0-9-]*\?$", re.I)
ASK_TEXT_MIN = 30  # вопрос без [id] сверяется по тексту, только если общая часть не короче


def _read(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return fh.read()
    except (OSError, UnicodeDecodeError):
        return ""


def ask_answer(q, since, log_text, decisions_text="", heads=None, today="", name=""):
    """Что уже известно по вопросу q окна name, начатого в since → (вид, строка) или None.
    "answer" — в owner-log после since есть ответ на этот же вопрос: совпали и [id], и весь текст. "maybe" — запись по
    тому же [id] с другим или обрезанным вопросом, вопрос с тем же текстом без общего [id] (его мог задать и другой —
    ответ не цитируем) или строка decisions.md: окно сверяет само и, если она о другом, спрашивает снова.
    "later" — карточка waiting с due впереди: ответа нет, окно ждёт. [id] — только ведущий у вопроса;
    ответ по нему показываем, лишь если карточка — этого направления (чужие ответы в текст окна не идут). Ответы на
    вопросы запуска окон не в счёт. Это подсказка, где читать, а не согласие: его подтверждает только owner-log."""
    q = _qkey(q)
    lead = _LEAD_ID.match(q)
    qid = lead.group(1) if lead else ""
    bare = _qkey(q[lead.end():] if lead else q)
    base = re.match(r"[a-z]+-\d{4}", qid)
    card = (heads or {}).get(qid) or (heads or {}).get(base.group(0) if base else "") or {}
    mine = bool(qid) and name in (card.get("direction"), card.get("owner"))
    same = near = None
    marks = list(WINDOW_ANSWER_RE.finditer(log_text))
    for k, m in enumerate(marks):
        stamp = m.group(0)[3:22]
        block = log_text[m.end():marks[k + 1].start() if k + 1 < len(marks) else len(log_text)]
        rq = re.match(r"\s*вопрос: ([^\n]*)", block)
        ans = re.search(r"^ответ: (.+)$", block, re.M)
        if not (rq and ans) or _when(stamp) < since:
            continue
        rid = _LEAD_ID.match(rq.group(1))
        text = _qkey(rq.group(1)[rid.end():] if rid else rq.group(1))
        if _LAUNCH_ASK.match(text) or (rid and qid and rid.group(1) != qid):
            continue
        n = min(len(bare), len(text))
        by_id = bool(rid and mine and rid.group(1) == qid)
        if by_id and bare == text:
            same = f"владелец ответил {stamp[:16]}: «{_qkey(ans.group(1))[:160]}»"
        elif by_id:
            near = f"{stamp[:16]} владелец отвечал по [{qid}] на вопрос «{text[:120]}»: «{_qkey(ans.group(1))[:160]}»"
        elif not (rid and qid) and n >= ASK_TEXT_MIN and bare[:n] == text[:n]:
            near = near or f"в owner-log за {stamp[:16]} есть ответ на вопрос с таким же текстом, чей он — не видно"
    if same:
        return "answer", same
    if near:
        return "maybe", near
    day = time.strftime("%Y-%m-%d", time.localtime(since))
    for ln in decisions_text.splitlines():
        d = re.match(r"- (\d\d)\.(\d\d) ", ln)
        if d and mine and f"[{qid}]" in ln:
            # года в строке нет: берётся ближайший к началу сессии день, не раньше него — не дальше полугода
            y = int(day[:4])
            if any(0 <= _days(day, f"{yy}-{d.group(2)}-{d.group(1)}") <= 183 for yy in (y, y + 1)):
                near = f"в decisions.md есть строка по [{qid}] от {d.group(1)}.{d.group(2)}"
    if near:
        return "maybe", near
    due = str(card.get("due") or "")[:10]
    if mine and card.get("status") == "waiting" and re.fullmatch(r"\d{4}-\d\d-\d\d", due) and due > today:
        return "later", f"карточка {card.get('id') or qid} ждёт до {due}"
    return None


def _when(stamp):
    try:
        return time.mktime(time.strptime(stamp, "%Y-%m-%d %H:%M:%S"))
    except (ValueError, OverflowError):
        return float("-inf")


def _days(a, b):
    try:
        return (time.mktime(time.strptime(b, "%Y-%m-%d")) - time.mktime(time.strptime(a, "%Y-%m-%d"))) / 86400
    except (ValueError, OverflowError):
        return float("inf")


def asks_text(P, T, name, verb, asked, since):
    """→ (хвост текста запуска, count) по вопросам окна asked — [(id сессии, вопрос)]; since — {id сессии: её начало}.
    Отвеченный — где ответ, без ответа — «задай снова», больше ASK_REPEAT_MAX раз — не спрашивать. count() пишет счётчик
    и тревогу; зовётся только после удачного подъёма: окно, которое текста не получило, повтора не тратит (metis-1540)."""
    t = P.now()
    log, dec = _read(P.path("owner-log", "zeus.md")), _read(os.path.join(P.PANTHEON, "decisions.md"))
    try:
        heads = {i: h for i, (_, h, _) in T.load_tasks(P.PANTHEON).items()}
    except Exception:  # noqa: BLE001 — сбой чтения доски не должен ронять запуск по ответу
        heads = {}
    p = P.path("asks-repeat.json")
    st = P.read_json(p, {})
    st = {k: v for k, v in (st if isinstance(st, dict) else {}).items()
          if isinstance(v, list) and len(v) == 2 and all(type(x) in (int, float) for x in v) and t - v[1] < ASK_REPEAT_DAYS * 86400}
    done, maybe, later, again, stop, common, alerts = [], [], [], [], [], [], []
    generic = P.watch_mod().GENERIC_WHY  # «permission prompt» и подобные: ярлык, а не вопрос (metis-1560)
    seen = set()
    for aid, q in asked:
        got = ask_answer(q, since.get(aid, t), log, dec, heads, time.strftime("%Y-%m-%d", time.localtime(t)), name)
        # metis-1554: без id сессии — после перезапуска id новый, и предел обнулялся. Общий waitingFor («permission
        # prompt») поэтому один счётчик на направление
        key = f"{name}|{_qkey(q)[:160]}"
        if got:
            {"answer": done, "maybe": maybe, "later": later}[got[0]].append(f"«{q[:160]}» — {got[1]}")
            st.pop(key, None)
            continue
        if key in seen:  # один подъём — один повтор, сколько бы сессий ни спрашивали то же самое
            continue
        seen.add(key)
        was = st.get(key, [0, t])
        n = was[0] + 1
        st[key] = [n, t if n <= ASK_REPEAT_MAX else was[1]]  # metis-1560: после предела срок не продлевается
        label = not q or bool(generic.fullmatch(q))  # под одним ярлыком бывают разные запросы — новый не запрещаем
        (again if n <= ASK_REPEAT_MAX else common if label else stop).append(f"«{q[:160]}»")
        if n == ASK_REPEAT_MAX + 1:
            then = "новый запрос под тем же названием окну разрешён" if label else "окно больше его не повторяет"
            alerts.append(f"{name}: вопрос «{q[:120]}» возвращался {ASK_REPEAT_MAX} раза без ответа — {then}; "
                          "ответьте Зевсу, когда удобно")

    def count():
        P.write_json(p, st)
        for a in alerts:
            P.alert(a, "watch")
    out = ""
    if done:
        out += (" Перед смертью окно спрашивало владельца, и ответ уже есть: " + "; ".join(done)
                + ". Тот же вопрос снова не задавай.")
    if maybe:
        out += (" Перед смертью окно спрашивало владельца, есть похожая запись: " + "; ".join(maybe)
                + ". Прочитай её: отвечает на твой вопрос — не переспрашивай; она о другом — задай вопрос снова один раз. "
                "По догадке не продолжай.")
    if later:
        out += (" Перед смертью окно спрашивало владельца: " + "; ".join(later) + ". Ответа ещё нет: до этого срока не "
                "переспрашивай и по догадке не продолжай, бери другую работу.")
    if again:
        out += (" Перед смертью окно спрашивало владельца: " + "; ".join(again) + " — ответа на это нет (ответ «Да — "
                + verb + "» только поднял окно): не продолжай по догадке, задай вопрос снова один раз. Вопрос задан — "
                "это поручение выполнено, повторять его в каждом отчёте не нужно.")
    if stop:
        out += (" Эти вопросы уже задавались несколько раз и ждут владельца: " + "; ".join(stop) + " — не повторяй их и "
                "не продолжай по догадке; бери другую работу, а если её нет — отчёт «Статус: заблокировано».")
    if common:
        out += (" Перед смертью окно не раз ждало на общем запросе " + "; ".join(common) + " — это название, а не вопрос, "
                "и чей был запрос, не видно. Нужно новое разрешение или есть новый вопрос владельцу — спрашивай как "
                "обычно; по прежнему, оставшемуся без ответа, по догадке не продолжай.")
    return out, count
