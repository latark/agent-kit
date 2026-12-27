#!/usr/bin/env python3
"""Stop исполнителя без кода palamedes (metis-0224, аудит v2 §12.6): без итога-файла с источниками работу не сдать.

Подключён в шапке роли palamedes (поле hooks: Stop — у субагента Claude Code превращает его в SubagentStop). Образец —
dev-stop-verify.py разработчиков, но проверка другая: у текста, юридического разбора и синтеза нет тестов и worktree.

Что проверяет — по отчёту исполнителя и файлу, который отчёт называет. Отчёт — сообщение, сданное вызовом
SubagentHandback (metis-1629: наверх уходит оно, а не последний текст), если после сдачи не было нового поручения и
сама сдача не вернулась ошибкой; иначе поле last_assistant_message события; иначе последний текст ассистента в
agent_transcript_path (только последний ход: ход без текста — работа возвращается). Сверка:
  1. в отчёте есть строка «Итог: <путь к файлу .md или .txt>» (путь абсолютный или от ~), файл лежит в
     ~/ai/pantheon/directions/<имя>/drafts/ (после realpath), есть и не пустой; <имя> — направление папки запуска окна
     (domains.json), как у guard (metis-0488); в окне Пританея (PANTHEON_ROLE=hq) и там, где направление не
     определить, — любое;
  2. в файле есть таблица Markdown «утверждение → источник»: в шапке столбцы со словами «утверждение» и «источник»,
     хотя бы одна строка, и у каждой строки обе ячейки заполнены — не пусто, не «—», не «?», не «нет»;
  3. в файле нет запрещённых слов: заглушек и следов черновика (TODO, TBD, FIXME, XXX, lorem ipsum, «[источник]»,
     «[вставить …]», «как языковая модель»), а также слов направления из directions/<имя>/stop-words.txt той папки, где
     лежит итог: по слову или фразе на строку, «#» в начале строки или после пробела — комментарий; целое слово без
     учёта регистра (словоформы — отдельными строками). Файла нет — только встроенные; не читается — возврат.
Не так — выход 2 и что поправить; не больше трёх возвратов подряд на одного исполнителя: дальше хук отпускает, а
исполнитель пишет в отчёте «заблокировано».

Счётчик возвратов не прочитался или не записался — возвраты не сосчитать: хук возвращает один раз (stop_hook_active
ложно), на следующей сдаче отпускает со словом «заблокировано»; оба раза — строка в logs/ctx-hooks.log.

Границы: нет last_assistant_message и agent_transcript_path — хук отпускает: transcript_path в SubagentStop —
транскрипт главной сессии, его не читаем. Запись palamedes только в drafts/ держит guard, а не этот хук.

Хук только читает: файл итога не запускает и не печатает его текст — только номера строк и найденное слово.
Python 3.11+: хуки запускает hooks/python.sh (metis-0571). Состояние — ~/.local/state/pantheon/ctx/text-stop/<agent_id>;
папки — PANTHEON_HOME, PANTHEON_STATE.
PANTHEON_TEXT_STOP_OFF=1 — выключить (как PANTHEON_DEV_STOP_OFF у разработчиков).
"""
import json
import os
import re
import sys
import unicodedata

HOME = os.path.expanduser("~")
STATE = os.path.realpath(os.environ.get("PANTHEON_STATE") or os.path.join(HOME, ".local", "state", "pantheon"))
PANTHEON = os.path.realpath(os.environ.get("PANTHEON_HOME") or os.path.join(HOME, "ai", "pantheon"))
DIRECTIONS = os.path.join(PANTHEON, "directions")
MAX_RETURNS = 3
HANDBACK = "SubagentHandback"
MAX_BYTES = 2 * 1024 * 1024
SUFFIXES = (".md", ".txt")
# «Итог: ~/путь.md», «- **Итог:** `путь с пробелами.md`»; путь с пробелами — только в обратных кавычках
RESULT_LINE = re.compile(r"^[ \t>*_-]*\**[ \t]*Итог[ \t]*\**[ \t]*:[ \t]*\**[ \t]*(?:`([^`\n]+)`|([^`\s]+))[ \t]*\**[ \t]*$",
                         re.I | re.M)
EMPTY_CELL = {"", "-", "—", "–", "?", "…", "...", "нет", "n/a", "na", "tbd", "todo"}
FORBIDDEN = [
    (re.compile(r"\bTODO\b", re.I), "TODO"),
    (re.compile(r"\bTBD\b", re.I), "TBD"),
    (re.compile(r"\bFIXME\b", re.I), "FIXME"),
    (re.compile(r"\bXXX\b"), "XXX"),
    (re.compile(r"lorem\s+ipsum", re.I), "lorem ipsum"),
    (re.compile(r"\[\s*источник\s*\]", re.I), "[источник]"),
    (re.compile(r"[\[<{]\s*вставить", re.I), "[вставить …]"),
    (re.compile(r"как\s+(?:языковая\s+модель|ии\b|искусственный\s+интеллект)", re.I), "как языковая модель"),
    (re.compile(r"\bas\s+an\s+ai\b", re.I), "as an AI"),
]


def records(ev):
    """Записи транскрипта исполнителя — объекты JSON; транскрипта нет или не читается — пусто.
    transcript_path в SubagentStop — транскрипт главной сессии, а не исполнителя: его не читаем (metis-0473)."""
    path = ev.get("agent_transcript_path")
    if not isinstance(path, str) or not path:
        return []
    out = []
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:  # битый байт не отменяет проверку (metis-0481)
            for line in fh:
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                if isinstance(d, dict):  # JSON-строка не объект (metis-1575)
                    out.append(d)
    except OSError:
        return []
    return out


def body(rec):
    """→ (id сообщения, блоки content, тексты); строка content — один текст."""
    m = rec.get("message")
    m = m if isinstance(m, dict) else {}
    content = m.get("content")
    if isinstance(content, str):
        return m.get("id"), [], [content]
    blocks = [x for x in content if isinstance(x, dict)] if isinstance(content, list) else []
    return m.get("id"), blocks, [x["text"] for x in blocks if x.get("type") == "text" and isinstance(x.get("text"), str)]


def handed_report(recs):
    """Отчёт, сданный последним вызовом SubagentHandback, или None (metis-1629, как Transcript в codex-stop-verify.py).
    Новое поручение после сдачи и сдача, вернувшаяся ошибкой, её снимают; сдача без текста — пустая строка (отказ)."""
    handed, handed_id = None, None
    for rec in recs:
        _, blocks, texts = body(rec)
        if rec.get("type") == "user" and any(t.strip() for t in texts):
            handed = None
        for x in blocks:
            if x.get("type") == "tool_use" and x.get("name") == HANDBACK:
                inp = x.get("input")
                msg = inp.get("message") if isinstance(inp, dict) else None
                handed, handed_id = msg if isinstance(msg, str) else "", x.get("id")
            elif x.get("type") == "tool_result" and x.get("is_error") and x.get("tool_use_id") == handed_id:
                handed = None
    return handed


def last_turn(recs):
    """Текст последнего хода исполнителя. Ход без текста — пустая строка (более ранний текст за него не сдаётся,
    metis-0485); ходов нет — None."""
    last, turn = None, None  # тексты последнего сообщения ассистента и его id
    for rec in recs:
        if rec.get("type") == "user" and last is not None:  # результат инструмента: прежний текст — не последний ход
            last, turn = [], None
        if rec.get("type") != "assistant":
            continue
        mid, _, texts = body(rec)
        if mid is None or mid != turn:  # блоки одного сообщения идут строками с общим id
            last, turn = [], mid
        last += texts
    return None if last is None else "\n".join(last)


def report_text(ev):
    """Отчёт исполнителя: сданный через SubagentHandback, иначе поле события, иначе последний ход транскрипта.
    None — взять неоткуда."""
    recs = records(ev)
    handed = handed_report(recs)
    if handed is not None:
        return handed
    msg = ev.get("last_assistant_message")
    return msg if isinstance(msg, str) else last_turn(recs)


def cells(line):
    s = line.strip()
    if "|" not in s:
        return None
    s = s.strip("|")
    return [c.strip() for c in re.split(r"(?<!\\)\|", s)]


def is_separator(row):
    return bool(row) and all(re.fullmatch(r":?-{3,}:?", c.replace(" ", "")) for c in row)


def blank(cell):
    c = re.sub(r"[*_`]", "", cell).strip().lower()
    return c in EMPTY_CELL


def source_table(lines):
    """→ (номер строки шапки, [(номер строки, утверждение, источник)]) первой таблицы «утверждение → источник»
    или None."""
    for i, line in enumerate(lines[:-1]):
        head = cells(line) if "|" in line else None
        if not head:
            continue
        low = [h.lower() for h in head]
        ci = next((k for k, h in enumerate(low) if "утвержден" in h), None)
        si = next((k for k, h in enumerate(low) if "источник" in h), None)
        if ci is None or si is None or ci == si or not is_separator(cells(lines[i + 1]) or []):
            continue
        rows = []
        for j in range(i + 2, len(lines)):
            if "|" not in lines[j]:
                break
            row = cells(lines[j]) or []
            rows.append((j + 1, row[ci] if ci < len(row) else "", row[si] if si < len(row) else ""))
        return i + 1, rows
    return None


def log(text):
    try:
        os.makedirs(os.path.join(STATE, "logs"), exist_ok=True)
        with open(os.path.join(STATE, "logs", "ctx-hooks.log"), "a") as fh:
            fh.write(f"text-stop-verify\t{text}\n")
    except OSError:
        pass


def draft_direction(real):
    """Имя направления, в чьей папке drafts/ лежит файл; None — файл не в черновиках."""
    parts = os.path.relpath(real, DIRECTIONS).split(os.sep)
    return parts[0] if len(parts) > 2 and parts[0] != ".." and parts[1] == "drafts" else None


def own_direction(ev):
    """Направление папки запуска окна по domains.json — так же считает guard (drafts_allowed). None — окно Пританея
    (ему открыты черновики любого направления) или направление не определить."""
    pdir = os.environ.get("CLAUDE_PROJECT_DIR") or ev.get("cwd")
    if os.environ.get("PANTHEON_ROLE") == "hq" or not isinstance(pdir, str) or not pdir:
        return None
    pdir = os.path.realpath(pdir).casefold()  # macOS пути без регистра
    try:
        with open(os.path.join(STATE, "domains.json"), encoding="utf-8") as fh:
            for name, folders in json.load(fh)["domains"].items():
                for folder in folders:
                    root = os.path.realpath(os.path.expanduser(folder)).casefold()
                    if pdir == root or pdir.startswith(root + os.sep):
                        return name
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
        log(f"domains.json: {type(e).__name__}: {e}")
    return None


def word_rules(direction):
    """→ ([(шаблон, слово)] из stop-words.txt направления, [что не так]). Файла нет — пусто."""
    try:
        with open(os.path.join(DIRECTIONS, direction, "stop-words.txt"), encoding="utf-8-sig", errors="replace") as fh:
            lines = fh.read().splitlines()
    except FileNotFoundError:
        return [], []
    except OSError as e:
        log(f"stop-words.txt {direction}: {type(e).__name__}: {e}")
        return [], [f"слова направления directions/{direction}/stop-words.txt не прочитать ({type(e).__name__}) — "
                    "это не в твоей задаче: статус «заблокировано»"]
    rules = []
    for line in lines:
        parts = re.sub(r"(^|\s)#.*", "", unicodedata.normalize("NFC", line)).split()
        if parts:
            rx = r"(?<!\w)" + r"\s+".join(map(re.escape, parts)) + r"(?!\w)"
            rules.append((re.compile(rx, re.I), " ".join(parts)))
    return rules, []


def forbidden_words(lines, rules):
    """Встроенные запрещённые слова и слова направления → [что не так]: только слово и номер строки."""
    found = []
    for n, line in enumerate(lines, 1):
        line = unicodedata.normalize("NFC", line)
        for rx, word in FORBIDDEN + rules:
            if rx.search(line):
                found.append(f"«{word}» (строка {n})")
    if not found:
        return []
    return ["запрещённые слова: " + ", ".join(found[:10]) + (" и ещё" if len(found) > 10 else "")]


def problems(report, own=None):
    """→ (путь итога или None, [что не так])."""
    m = list(RESULT_LINE.finditer(report or ""))
    if not m:
        return None, ["в отчёте нет строки «Итог: <путь к файлу итога>» — допиши её в «Подробности»"]
    raw = (m[-1].group(1) or m[-1].group(2)).strip()
    path = os.path.expanduser(raw.replace("$HOME", HOME))
    if not os.path.isabs(path):
        return None, [f"путь итога «{raw}» не абсолютный — пиши его от / или ~"]
    real = os.path.realpath(path)
    if not real.lower().endswith(SUFFIXES):
        return real, [f"итог «{raw}» — не .md и не .txt"]
    direction = draft_direction(real)
    if direction is None:
        return real, [f"итог «{raw}» не в папке черновиков направления — запиши его в "
                      f"{DIRECTIONS}/<направление>/drafts/ и назови этот путь в «Итог:»"]
    if own and direction.casefold() != own.casefold():
        return real, [f"итог «{raw}» в черновиках чужого направления «{direction}» — запиши его в "
                      f"{DIRECTIONS}/{own}/drafts/ и назови этот путь в «Итог:»"]
    if not os.path.isfile(real):
        return real, [f"файла итога «{raw}» нет — сначала запиши черновик"]
    if os.path.getsize(real) > MAX_BYTES:
        return real, [f"итог «{raw}» больше {MAX_BYTES // (1024 * 1024)} МБ — это не черновик"]
    text = open(real, encoding="utf-8", errors="replace").read()
    if not text.strip():
        return real, [f"файл итога «{raw}» пуст"]
    out = []
    lines = text.splitlines()
    table = source_table(lines)
    if table is None:
        out.append("в итоге нет таблицы «утверждение → источник» (шапка | Утверждение | Источник |, под ней |---|---|)")
    else:
        at, rows = table
        if not rows:
            out.append(f"таблица «утверждение → источник» (строка {at}) пустая — добавь строки")
        bad = [n for n, claim, src in rows if blank(claim) or blank(src)]
        if bad:
            out.append("в таблице «утверждение → источник» не заполнены строки " + ", ".join(map(str, bad[:10]))
                       + (" и ещё" if len(bad) > 10 else "")
                       + " — у каждого утверждения источник: файл:строка, статья, ссылка; без источника — убери "
                       "утверждение из текста")
    rules, unread = word_rules(direction)
    out += unread
    out += forbidden_words(lines, rules)
    return real, out


def counter(agent_id, value=None):
    d = os.path.join(STATE, "ctx", "text-stop")
    p = os.path.join(d, re.sub(r"[^\w-]", "_", agent_id or "none"))
    if value is None:
        try:
            with open(p) as fh:
                return int(fh.read().strip() or 0)
        except (FileNotFoundError, ValueError):
            return 0  # прочие OSError — наверх: иначе счёт вечно «1» и возвраты без конца
    os.makedirs(d, exist_ok=True)
    with open(p, "w") as fh:
        fh.write(str(value))
    return value


def no_counter(ev, why, err):
    """Счётчик возвратов недоступен: один возврат по stop_hook_active, дальше отпуск — не молча и не по кругу."""
    log(f"счётчик возвратов: {type(err).__name__}: {err}")
    said = f"счётчик возвратов недоступен ({type(err).__name__}); " + "; ".join(why)
    if ev.get("stop_hook_active") is False:
        print(f"СТОП: итог не сдан — {said}. Поправь файл итога и отчёт; не выходит — статус «заблокировано». "
              "Следующую сдачу отпущу без проверки счёта.", file=sys.stderr)
        return 2
    print(f"Итог не прошёл проверку, отпускаю: {said}. В отчёте статус «заблокировано».", file=sys.stderr)
    return 0


def main():
    try:
        ev = json.load(sys.stdin)
    except ValueError:
        return 0
    if os.environ.get("PANTHEON_TEXT_STOP_OFF") == "1" or not isinstance(ev, dict):
        return 0
    report = report_text(ev)
    if report is None:
        return 0  # ни поля, ни транскрипта — проверить нечем, не держим
    agent = ev.get("agent_id") or ev.get("session_id") or ""
    _, why = problems(report, own_direction(ev))
    if not why:
        counter(agent, 0)
        return 0
    try:
        n = counter(agent) + 1
        counter(agent, 0 if n > MAX_RETURNS else n)
    except OSError as e:
        return no_counter(ev, why, e)
    if n > MAX_RETURNS:
        print(f"Итог не прошёл проверку после {MAX_RETURNS} возвратов — отпускаю. В отчёте статус «заблокировано»: "
              + "; ".join(why), file=sys.stderr)
        return 0
    print(f"СТОП ({n} из {MAX_RETURNS}): итог не сдан — " + "; ".join(why) + ". Поправь файл итога и отчёт. Если "
          "причина вне твоей задачи — опиши её в отчёте и закончи со статусом «заблокировано».", file=sys.stderr)
    return 2


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:  # сбой хука не держит исполнителя, но остаётся в журнале
        log(f"{type(e).__name__}: {e}")
        sys.exit(0)
