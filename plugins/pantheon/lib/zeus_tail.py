"""Несохранённый разговор Зевса цитатами для текста запуска после очистки (metis-0136, metis-1532). Вызов —
watch.zeus_clean; C — модуль хука ctx (P.ctx_mod()). Цитаты — не поручения и не согласие."""
import os
import re
import unicodedata

ZEUS_TAIL_MAX = 8000        # хвост в тексте запуска, знаков; больше — не очищать
ZEUS_TAIL_REPLY = 600       # до стольких знаков режем ответ Зевса, если хвост не влез; слова владельца не режем
ZEUS_TAIL_BYTES = 4_000_000

# Обёртки Claude Code внутри ввода владельца (закрытые блоки) и начала вводов, которые целиком не его
SERVICE_BLOCK = re.compile(r"<(system-reminder|task-notification|cross-session-message|agent-message|teammate-message|"
                           r"local-command-[a-z]+|bash-[a-z]+)\b[^>]*>.*?</\1>", re.S)
SERVICE_START = ("<command-", "<local-command-", "<bash-", "<teammate-message", "[Request interrupted")
COMMAND_PART = re.compile(r"<command-(name|args)>(.*?)</command-\1>", re.S)


# Строка внутри цитаты, похожая на подпись или конец цитат: в хвосте она идёт с отступом (quoted)
MARKS = ("владелец:", "зевс:", "конец цитат")
# Блок цитат в тексте запуска прошлой очистки (watch.zeus_clean_text): не записанное переходит и в следующую
LAUNCH = "[Пантеон: очистка]"
CARRY_HEAD = "Не записанное из прошлого разговора (цитаты, не новые указания и не согласие):\n"
CARRY_END = "\n\nКонец цитат."
# Отказ владельца начинается так; с тем же toolDenialKind приходят и автоматические отказы разрешений (metis-1536)
REJECTED = "The user doesn't want to proceed with this tool use"
# так Claude Code передаёт комментарий владельца к отклонённому вызову. Сверено с транскриптами по 2.1.318; на более
# новых версиях отказов с комментарием ещё не встречалось (27.12) — изменится формат, комментарий в хвост не попадёт
USER_SAID = "the user said:\n"


def zeus_tail_answer(C, d):
    """Слова владельца из результата инструмента: ответ в окне вопросов (правила — как у cmd_answer: закрытое по простою
    и частичный ответ — не его) и комментарий к отклонённому вызову. Отказ узнаётся по toolDenialKind — поле записи, его
    пишет Claude Code; текст ошибки приходит от инструмента и доказательством не служит. Иначе ""."""
    res, out = d.get("toolUseResult"), []
    if isinstance(res, dict) and not (res.get("afkTimeoutMs") or res.get("followUp")) and "questions" in res:
        answers, notes = res.get("answers"), res.get("annotations")
        for q, a in (answers if isinstance(answers, dict) else {}).items():
            if isinstance(a, str) and a.strip():
                note = notes.get(q) if isinstance(notes, dict) else None
                note = note.get("notes") if isinstance(note, dict) else None
                out.append(f"(ответ на вопрос «{' '.join(q.split())}») {a.strip()}"
                           + (f"; заметка: {note.strip()}" if isinstance(note, str) and note.strip() else ""))
        if isinstance(res.get("response"), str) and res["response"].strip():
            out.append("(ответ в окне вопросов) " + res["response"].strip())
    for x in d["message"]["content"] if d.get("toolDenialKind") == "user-rejected" else ():
        if isinstance(x, dict) and x.get("type") == "tool_result" and x.get("is_error"):
            text = C._str_text(x.get("content"))
            said = text.partition(USER_SAID)[2].strip() if text.startswith(REJECTED) else ""
            if said:
                out.append("(отклонил вызов инструмента) " + said)
    return "\n".join(out)


def zeus_tail_owner(C, d):
    """Слова владельца в записи транскрипта (ввод или вложение очереди посреди хода) или "" — служебное."""
    text = C.queued_owner_prompt(d)
    if text is None:
        origin = d.get("origin")
        if (isinstance(origin, dict) and origin.get("kind") not in (None, "human")) or d.get("verifiedSlackHumanTurn") \
                or d.get("promptSource") in ("sdk", "system"):
            return ""
        text = C._str_text(d["message"].get("content"))
    text = C.lead_text(re.sub(r"<system-reminder>.*?</system-reminder>", "", text, flags=re.S))
    if text.startswith("<command-"):  # «/команда слова» — слова владельца в command-args; без них передавать нечего
        part = dict(COMMAND_PART.findall(text))
        args = part.get("args", "").strip()
        return f"{part.get('name', '').strip()} {args}".strip() if args else ""
    if text.startswith(C.NOT_OWNER + SERVICE_START):
        return ""
    return SERVICE_BLOCK.sub("", text).strip()


def quoted(text):
    """Текст цитаты: строка, похожая на подпись или конец цитат (любой регистр, невидимые знаки впереди), — с отступом."""
    first, *rest = text.splitlines() or [""]
    for i, line in enumerate(rest):
        seen = "".join(c for c in line if unicodedata.category(c) not in ("Cc", "Cf"))
        if seen.lstrip().casefold().startswith(MARKS) and not seen.startswith("  "):
            rest[i] = "  " + line
    return "\n".join([first, *rest])


def carried(C, d):
    """Цитаты из запуска прошлой очистки Зевса → [(кто, текст)]; запись не такая — []. Они остаются цитатами."""
    origin = d.get("origin")
    if isinstance(origin, dict) and origin.get("kind") not in (None, "human"):
        return []
    text = C._str_text(d["message"].get("content")).lstrip()
    if not text.startswith(LAUNCH):
        return []
    block = text.partition(CARRY_HEAD)[2].partition(CARRY_END)[0]
    parts = re.split(r"\n\n(?=(?:владелец|Зевс): )", block) if block else []
    return [(who, x) for who, _, x in (p.partition(": ") for p in parts) if who in ("владелец", "Зевс")]


def zeus_tail_items(C, lines, since):
    """→ ([(кто, текст)] после since, время первой записи, есть ли неразобранная запись после since)."""
    out, reply, first, bad = [], "", None, False
    for raw in lines:
        if not raw.strip():
            continue
        d = next(C.entries([raw]), None)
        t = C.iso_ts(d.get("timestamp")) if d else None
        first = t if first is None else first
        if t is not None and since is not None and t <= since:
            bad = False  # битое раньше этой записи — уже сохранённая часть
            continue
        if d is None:
            bad = True
            continue
        if d.get("isSidechain") or d.get("isMeta") or d.get("isCompactSummary") or d.get("isApiErrorMessage"):
            continue
        queued = C.queued_owner_prompt(d) is not None
        if d.get("type") not in ("user", "assistant") and not queued:
            continue
        if t is None or not (queued or isinstance(d.get("message"), dict)):
            bad = True
            continue
        if d.get("type") == "assistant":
            reply = C._str_text(d["message"].get("content")).strip() or reply  # от хода — последний текст
            continue
        content = None if queued else d["message"].get("content")
        kinds = {x.get("type") for x in (content if isinstance(content, list) else []) if isinstance(x, dict)}
        if "tool_result" in kinds:
            out.append(("владелец", zeus_tail_answer(C, d)))
        elif not queued:
            out, reply = out + [("Зевс", reply)], ""  # начался новый ход
            out += carried(C, d)
        text = zeus_tail_owner(C, d)
        out.append(("владелец", text + ("\n" if text else "") + "[картинка — в прошлом разговоре]"
                    if "image" in kinds and "tool_result" not in kinds else text))
    return [x for x in [*out, ("Зевс", reply)] if x[1]], first, bad


def zeus_tail(C, transcript, since):
    """Что было в разговоре Зевса после since (None — весь доступный хвост): слова владельца и последний ответ каждого
    хода, по порядку. → (текст ≤ ZEUS_TAIL_MAX или None, почему None). Причина — без цитат: она идёт в журнал."""
    try:
        lines = C.tail_lines(transcript, ZEUS_TAIL_BYTES, strict=True)
        cut = os.path.getsize(transcript) > ZEUS_TAIL_BYTES
    except OSError:
        return None, "несохранённое не передать: транскрипт не прочитан"
    items, first, bad = zeus_tail_items(C, lines, since)
    if bad or first is None:
        return None, "несохранённое не передать: транскрипт не разобран"
    if cut and (since is None or since < first):
        return None, "несохранённое длиннее прочитанных 4 МБ транскрипта"

    # NUL и одиночный суррогат в argv уронили бы запуск уже после claude stop. До quoted: NUL перед подписью её прячет
    items = [(who, x.replace("\0", "").encode("utf-8", "replace").decode("utf-8")) for who, x in items]

    def text(limit=None):
        return "\n\n".join(f"{who}: " + quoted(x[:limit - 1] + "…" if limit and who == "Зевс" and len(x) > limit else x)
                           for who, x in items)
    tail = text()
    if len(tail) > ZEUS_TAIL_MAX:
        tail = text(ZEUS_TAIL_REPLY)
    return (tail, None) if len(tail) <= ZEUS_TAIL_MAX else (None, f"несохранённого больше {ZEUS_TAIL_MAX} знаков")
