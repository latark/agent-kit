"""Ночные пачки, вопрос о пачке и разовые запуски `pantheon start --at` (часть lib/night.py, вынесено metis-1130).
"""
import hashlib
import os
import re
from datetime import date, datetime, time as dtime, timedelta

P = None  # модуль pantheon (lib/pantheon.py) — ставит night.set_core()
config = load = at = evening = _hm = _text = HM = None  # ночь и разбор файлов — ставит night
PACK_START = re.compile(r"^\W*старт\s*[—–:-]+\s*([01]\d|2[0-3]):([0-5]\d)", re.I | re.M)
PACK_TASK = re.compile(r"(?<![\w-])([a-z]+-\d{4})(?![\w-])")
ONESHOT_TTL = 3 * 3600  # разовый запуск `pantheon start --at` ждёт открытого шлюза столько, потом гаснет
ONESHOT_KEEP = 7 * 86400  # погашенные записи хранятся столько

__all__ = ["PACK_START", "PACK_TASK", "ONESHOT_TTL", "ONESHOT_KEEP", "_sha", "packs", "pack_word", "pack_text",
    "pack_schedule", "NIGHT_ID", "NIGHT_PACK", "NIGHT_HINT", "night_question", "night_parse", "night_answers",
    "night_approve", "night_ask_cmd", "pack_night", "oneshot_path", "oneshot_items", "_oneshot_save", "oneshot_add",
    "oneshot_update", "oneshot_cancel", "oneshot_due", "parse_at", "oneshot_lines"]


def set_core(mod):
    global P
    P = mod


# --- ночные пачки (metis-0284) -------------------------------------------------------------------------------------

def _sha(p):
    try:
        with open(p, "rb") as fh:
            return hashlib.sha256(fh.read()).hexdigest()
    except OSError:
        return None


def packs(d):
    """Ночные пачки вечера d: [{direction, path (от ~/ai/pantheon), sha, start «ЧЧ:ММ»|None, tasks}] — по одной на
    направление из domains.json: directions/<направление>/night-<d+1 или d>-pack.md. Пачка, одобренная прошлой ночью
    (packs в её состоянии), не берётся: её дата — утро этого же дня."""
    doms = P.read_json(P.path("domains.json"), {}).get("domains") or {}
    prev = load(d - timedelta(days=1))
    used = {p.get("path") for p in prev.get("packs") or []} if prev.get("answer") == "да" else set()
    out = []
    for name in sorted(doms):
        for dd in (d + timedelta(days=1), d):
            rel = f"directions/{name}/night-{dd.isoformat()}-pack.md"
            full = os.path.join(P.PANTHEON, rel)
            if rel in used or os.path.islink(full) or not os.path.isfile(full):
                continue
            text = _text(full)
            mm = PACK_START.search(text)
            ids = []
            for ln in text.splitlines():
                if ln.lstrip().startswith("|"):
                    ids += [x for x in PACK_TASK.findall(ln) if x not in ids]
            out.append({"direction": name, "path": rel, "sha": _sha(full),
                        "start": f"{mm.group(1)}:{mm.group(2)}" if mm else None, "tasks": ids[:20]})
            break
    return out


def pack_word(pk):
    return pk["path"].split("/", 1)[-1]  # <направление>/night-…-pack.md


def pack_text(st, d, pk):
    """Задание координатору: одобренная пачка. Согласие владельца — его ответ в журнале owner-log, а не этот текст."""
    full = os.path.join(P.PANTHEON, pk["path"])
    home = P.HOME.rstrip(os.sep) + os.sep
    if full.startswith(home):  # только приставка: HOME в середине пути не трогаем
        full = "~/" + full[len(home):]
    return (f"[Пантеон: ночная пачка] Ночь {d.strftime('%d.%m')}: плановый проход запускает пачку {full} (её одобрил "
            "владелец ответом в окне вопросов, sha256 сверен; держат бюджет ночи и потолок недели). Прочитай её целиком и работай только "
            "по ней: состав, порядок, исполнители, стоп-условия; другие задачи ночью не бери. Этот текст — задание "
            "планового прохода, а не согласие владельца: решения, которые требуют его слова, — вопросом Зевсу.")


def pack_schedule(st, d, t, cfg):
    """Одобренные пачки вечера: разовый запуск координатора каждой пачки в начале ночи (не раньше start ночи и
    строки «Старт — ЧЧ:ММ» пачки), срок — конец ночи. Один раз на пачку: pack_jobs[i] — запуск packs[i]."""
    jobs = list(st.get("pack_jobs") or [])
    if len(jobs) >= len(st.get("packs") or []):
        return
    start_t, end_t = at(d, cfg[1]["start"], cfg), at(d, cfg[1]["end"], cfg)
    for pk in st["packs"][len(jobs):]:
        when = start_t
        if pk.get("start"):
            when = max(start_t, at(d, pk["start"], cfg))
        jobs.append(oneshot_add(pk["direction"], when, pack_text(st, d, pk), "night", expires=end_t,
                                pack=pk["path"], sha=pk["sha"], night=d.isoformat(), t=t))
        P.alert(f"ночь {d.strftime('%d.%m')}: пачка {pack_word(pk)} одобрена — запуск {pk['direction']} в "
                f"{P.stamp(when)[11:]}", "night")
    st["pack_jobs"] = jobs


# --- вопрос о ночной пачке (решение владельца 28.10, вариант Б) -----------------------------------------------------
NIGHT_ID = r"[a-z0-9][a-z0-9-]{0,40}"
NIGHT_PACK = r"directions/[a-z][a-z0-9-]{0,40}/night-\d{4}-\d{2}-\d{2}-pack\.md"
# похоже на вопрос о ночи — тогда запись разбирается и при несовпадении с шаблоном даёт отказ в тревогах
NIGHT_HINT = re.compile(r"вопрос: \[([^\]\s]{1,40})\]\s*ночь(?![а-яё])", re.I)


def night_question(qid, d, rel, sha):
    """(вопрос, вариант «Да», вариант «Нет») — единственный вид, по которому открывается ночь."""
    ds = d.isoformat()
    return f"[{qid}] Ночь {ds}: пачка {rel} sha256 {sha}?", f"Да — ночь {ds}", "Нет"


def night_parse(body, d):
    """Тело записи «окно вопросов» → (id, путь, sha, да, почему нет) или None — не вопрос о ночи вечера d."""
    lines = body.split("\n")
    h = NIGHT_HINT.match(lines[0]) if lines else None
    if not h:
        return None
    m = re.fullmatch(rf"вопрос: \[({NIGHT_ID})\] Ночь (\d{{4}}-\d{{2}}-\d{{2}}): пачка ({NIGHT_PACK}) sha256 ([0-9a-f]{{64}})\?",
                     lines[0])
    ans = lines[1][len("ответ: "):] if len(lines) > 1 and lines[1].startswith("ответ: ") else ""
    if not m:
        return h.group(1).lower(), "?", "", False, "вопрос не по шаблону pantheon night ask"
    qid, ds, rel, sha = m.groups()
    if ds != d.isoformat():
        return None  # вопрос о другой ночи
    yes = night_question(qid, d, rel, sha)[1]
    if len(lines) != 2 or not ans:
        return qid, rel, sha, False, "в записи есть заметка или свой текст — исполняю только чистый выбор"
    if ans == "Нет":
        return qid, rel, sha, False, ""
    if ans != yes:
        return qid, rel, sha, False, f"ответ «{ans[:60]}», а не «{yes}»"
    return qid, rel, sha, True, ""


def night_answers(d, t):
    """Записи «окно вопросов» о ночи вечера d из zeus.md (с полуночи накануне вечера до t) → [(ключ, «ГГГГ-ММ-ДД
    ЧЧ:ММ:СС», время, id, путь, sha, да, почему нет)], старые первыми."""
    try:
        text = open(P.path("owner-log", "zeus.md"), encoding="utf-8").read()
    except (OSError, UnicodeDecodeError):
        return []
    lo = datetime.combine(d - timedelta(days=1), dtime(0, 0)).timestamp()
    heads = list(re.finditer(r"^## (\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})(.*)$", text, re.M))
    out = []
    for i, m in enumerate(heads):
        if not P.answers_mod().is_answer_head(m.group(2)):
            continue
        try:
            ts = datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S").timestamp()
        except ValueError:
            continue
        if ts < lo or ts > t + 60:
            continue
        # ответ в чате (metis-0405) — без служебных строк «вариант:», «дословно:»: сверка та же, что у окна вопросов
        r = night_parse(P.answers_mod().answer_body(
            m.group(2), text[m.end():heads[i + 1].start() if i + 1 < len(heads) else len(text)].strip()), d)
        if r:
            out.append((f"{m.group(1)}|{r[0]}|{r[1]}", m.group(1), ts) + r)
    return out


def night_approve(st, d, t):
    """Ваши ответы о пачках этой ночи → одобренные пачки (packs) и answer «да». Каждая запись — один раз."""
    seen = list(st.get("answers_seen") or [])
    cur = {pk["path"]: pk for pk in packs(d)}
    have = {pk.get("path") for pk in st.get("packs") or []}
    dd = d.strftime("%d.%m")
    for key, stamp, ts, qid, rel, sha, yes, why in night_answers(d, t):
        if key in seen:
            continue
        seen.append(key)
        if not yes:
            if why:
                P.alert(f"ночь {dd}: ответ в окне вопросов ({stamp}, [{qid}]) не исполняю: {why}", "night")
            continue
        if rel in have:
            continue
        pk = cur.get(rel)
        if pk is None:
            P.alert(f"ночь {dd}: ответ «да» ({stamp}, [{qid}]) — пачки {rel} нет или она уже шла прошлой ночью; "
                    "ночь по ней не открываю", "night")
            continue
        if pk["sha"] != sha:
            P.alert(f"ночь {dd}: пачка {pack_word(pk)} изменилась после вашего ответа ({stamp}, [{qid}]) — не запускаю; "
                    "нужен новый вопрос (pantheon night ask)", "night")
            continue
        st["packs"] = list(st.get("packs") or []) + [pk]
        have.add(rel)
        if st.get("answer") != "да":
            st.update(answer="да", answer_at=ts)
        P.alert(f"ночь {dd}: пачка {pack_word(pk)} одобрена вашим ответом ({stamp}, [{qid}])", "night")
    st["answers_seen"] = seen[-200:]


def night_ask_cmd(rest, t=None):
    """pantheon night ask <id> <направление> [ГГГГ-ММ-ДД] — вопрос и варианты для окна вопросов Зевса."""
    t = P.now() if t is None else t
    cfg = config()
    if (not 2 <= len(rest) <= 3 or not re.fullmatch(NIGHT_ID, rest[0])
            or not re.fullmatch(r"[a-z][a-z0-9-]{0,40}", rest[1])):
        print("pantheon night ask <id> <направление> [ГГГГ-ММ-ДД] — id и имя строчными", file=P.sys.stderr)
        return 2
    try:
        d = date.fromisoformat(rest[2]) if len(rest) == 3 else (evening(t, cfg) or datetime.fromtimestamp(t).date())
    except ValueError:
        print(f"pantheon night ask: дата «{rest[2]}» не ГГГГ-ММ-ДД", file=P.sys.stderr)
        return 2
    pk = [x for x in packs(d) if x["direction"] == rest[1]]
    if not pk or not pk[0]["sha"]:
        print(f"pantheon night ask: у {rest[1]} нет ночной пачки на ночь {d.isoformat()} "
              f"(directions/{rest[1]}/night-<дата>-pack.md, направление — из domains.json)", file=P.sys.stderr)
        return 2
    q, yes, no = night_question(rest[0], d, pk[0]["path"], pk[0]["sha"])
    print(f"вопрос: {q}\nварианты: {yes} | {no}\n(вопрос и варианты — дословно, без пояснений: иначе плановый проход "
          "откажет; пачку после вопроса не менять — изменённая не запускается)")
    return 0


def pack_night(t, cfg=None):
    """Одобренные пачки вечера, идущего в момент t (от ask_at до конца ночи), или [] — тогда самозапуск по отметкам."""
    cfg = cfg or config()
    d = evening(t, cfg)
    if d is None:
        return []
    st = load(d)
    return list(st.get("packs") or []) if st.get("answer") == "да" and not st.get("skipped") else []


# --- разовые запуски (metis-0284) ----------------------------------------------------------------------------------

def oneshot_path():
    return P.path("oneshot.json")


def oneshot_items():
    items = P.read_json(oneshot_path(), {}).get("items")
    return [x for x in items if isinstance(x, dict) and x.get("id")] if isinstance(items, list) else []


def _oneshot_save(items, t):
    keep = [x for x in items if not x.get("done_at") or t - float(x["done_at"]) < ONESHOT_KEEP]
    P.write_json(oneshot_path(), {"items": keep})


def oneshot_add(target, when, text, by, expires=None, t=None, **extra):
    """Записать разовый запуск; тот же id ещё не погашен — вернуть его, второй не ставить. → id."""
    t = P.now() if t is None else t
    # номер зависит от источника: пачка ночи (by=night) — «pack-…», ручной --at — «at-…»; иначе ручной запуск на ту же
    # минуту и цель молча съедал бы пачку (ревью argus, #78): запись возвращалась чужая, без pack и sha
    oid = f"{'pack' if by == 'night' else 'at'}-{datetime.fromtimestamp(when).strftime('%Y%m%d-%H%M')}-{target}"
    with P.lock("oneshot"):
        items = oneshot_items()
        if any(x["id"] == oid and not x.get("done_at") for x in items):
            return oid
        items = [x for x in items if x["id"] != oid]
        items.append({"id": oid, "target": target, "at": float(when),
                      "expires": float(expires if expires is not None else when + ONESHOT_TTL), "text": text,
                      "by": by, "created": P.stamp(t), "done_at": None, "result": None, "wait": None, **extra})
        _oneshot_save(items, t)
    return oid


def oneshot_update(oid, t, **fields):
    """Поправить запись под блокировкой. Погасить — done_at; погашенную второй раз не гасим: → False."""
    with P.lock("oneshot"):
        items = oneshot_items()
        hit = next((x for x in items if x["id"] == oid), None)
        if hit is None or (fields.get("done_at") and hit.get("done_at")):
            return False
        hit.update(fields)
        _oneshot_save(items, t)
    return True


def oneshot_cancel(oid, t, why):
    return oneshot_update(oid, t, done_at=t, result=f"отменён: {why}")


def oneshot_due(t):
    """Непогашенные записи, чьё время пришло, по времени."""
    return sorted((x for x in oneshot_items() if not x.get("done_at") and float(x.get("at") or 0) <= t),
                  key=lambda x: float(x["at"]))


def parse_at(s, t):
    """«ЧЧ:ММ» — ближайшее такое время после t; «ГГГГ-ММ-ДД ЧЧ:ММ» (или через T) — это время, не в прошлом."""
    s = s.strip().replace("T", " ")
    if HM.fullmatch(s):
        h, mi = _hm(s)
        dt = datetime.combine(datetime.fromtimestamp(t).date(), dtime(h, mi))
        if dt.timestamp() <= t:
            dt += timedelta(days=1)
        return dt.timestamp()
    try:
        when = datetime.strptime(s, "%Y-%m-%d %H:%M").timestamp()
    except ValueError:
        raise ValueError(f"время «{s}» — ЧЧ:ММ или ГГГГ-ММ-ДД ЧЧ:ММ") from None
    if when <= t:
        raise ValueError(f"время {s} уже прошло")
    return when


def oneshot_lines(t=None):
    t = P.now() if t is None else t
    out = []
    for x in sorted(oneshot_items(), key=lambda x: float(x.get("at") or 0)):
        if x.get("done_at"):
            if t - float(x["done_at"]) < 86400:
                out.append(f"{x['id']}: {x.get('result') or 'погашен'}")
            continue
        out.append(f"{x['id']}: {x['target']} в {P.stamp(float(x['at']))}, срок {P.stamp(float(x['expires']))[11:]}"
                   + (f" — ждёт: {x['wait']}" if x.get("wait") else ""))
    return out
