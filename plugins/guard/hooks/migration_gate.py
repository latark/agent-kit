"""Миграция базы, которая удаляет данные, — вопрос владельцу до слияния (metis-1438). Часть шлюза слияния guard.

Репозитории продуктов накатывают supabase/migrations/** на облачную базу сами, сразу после слияния: после него отвечать
уже поздно. Поэтому PR с такой миграцией (migration_loss) шлюз пускает только с согласием владельца; «принять» argus,
talos или Зевса его не заменяет. Согласие — одно из двух:
- «да» на вопрос с [id] (окно вопросов или варианты в чате; запись owner-log/*.md): вопрос называет <repo>#N, начало
  SHA и миграцию, ответу не больше суток, решает последний ответ, «да» с заметкой — не согласие (owner_said_yes);
- строка merge-approve этого PR и SHA (owner_approved в merge_gate.py): Touch ID, окно называет, что удаляется.
Прочие миграции (CREATE, ADD COLUMN, политики, функции) вопроса не требуют. Признак — по тексту диффа, а не разбор SQL:
DELETE в теле функции, которую миграция сама же и вызывает, он не увидит.

migration_loss, sql_* и SQL_*, MIGRATION_FILE дословно те же в pantheon/lib/review_rules.py (их зовёт merge.py),
consent_is_yes и CONSENT_* — в pantheon/lib/consent.py: сверяет tests/test_migration_gate.py (AST).
"""
import glob
import os
import re
import time

ANSWER_TTL = 24 * 3600
LOG_TAIL = 4 * 1024 * 1024   # хвост журнала: свежие ответы — в конце
LOG_HEAD = re.compile(r"^## (\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})(.*)$", re.M)
ANSWER_HEADS = ("· окно вопросов", "· ответ в чате")   # как lib/answers.py: «свой текст» и нераспознанное — не ответ
CONSENT_ANSWER = re.compile(r"^ответ:[ \t]*(.*)$", re.M)
CONSENT_YES = re.compile(r"да(?![\w-])", re.I)
CONSENT_NO = re.compile(r"(?<![\w-])(?:не|нет|no)(?![\w-])", re.I)
CONSENT_BUT = re.compile(r"(?<![\w-])(?:кроме|но|если|только|без|частично|исключ\w*|пропус[кт]\w*|пропущ\w*|"
                         r"вычет\w*|помимо|опус[кт]\w*|минус|"
                         r"except\w*|exclud\w*|but|unless|only|skip\w*)(?![\w-])", re.I)
CONSENT_LABEL = re.compile(r"(?:\((?:[а-яёa-z]|\d{1,2})\)\s*[—–.:-]?|(?:[а-яёa-z]|\d{1,2})\s*[—–.):-])\s*", re.I)

MIGRATION_FILE = re.compile(r"(?:.*/)?supabase/migrations/.+\.sql", re.I | re.S)
# незакрытое тянется до конца: иначе поиск конца шёл бы заново с каждого начала
SQL_TOKEN = re.compile(r"""--[^\n]*|/\*.*?(?:\*/|\Z)|\be'(?:\\.|''|[^'\\])*(?:'|\Z)|'(?:''|[^'])*(?:'|\Z)"""
                       r"""|"(?:""|[^"])*(?:"|\Z)|(?<![\w$])\$((?:[^\W\d]\w*)?)\$.*?(?:\$\1\$|\Z)""", re.I | re.S)
SQL_DO = re.compile(r"\bdo(?:\s+language\s+(?:\w+|''))?(?:\s+u&)?\s*$", re.I)
SQL_UPDATE = re.compile(r"\bupdate\s+(?:only\s+)?[\w.]+(?:\s*\*)?(?:\s+(?:as\s+)?\w+)?\s+set\b", re.I)
# узкий список (metis-1438): строки или таблица пропадают. DROP POLICY, FUNCTION, TRIGGER, INDEX, VIEW, CONSTRAINT,
# DEFAULT, NOT NULL данных не удаляют. Второе выражение ищем после первого
SQL_LOSS = (
    ("DROP TABLE", re.compile(r"\bdrop\s+(?:foreign\s+)?table\b", re.I)),
    ("DROP SCHEMA", re.compile(r"\bdrop\s+(?:schema|database|owned)\b", re.I)),
    ("DROP … CASCADE", re.compile(r"\bdrop\s+(?:type|domain|extension)\b", re.I), re.compile(r"\bcascade\b", re.I)),
    ("DROP COLUMN", re.compile(r"\bdrop\s+(?:column|attribute)\b", re.I)),
    ("DROP COLUMN", re.compile(r"\balter\s+(?:foreign\s+)?table\b", re.I),
     re.compile(r"\bdrop\s+(?!(?:constraint|default|expression|identity|not\s+null)\b)\w", re.I)),
    ("TRUNCATE", re.compile(r"\btruncate\s+(?!(?:on|or)\b)\w", re.I)),
    ("DELETE", re.compile(r"\bdelete\s+from\b", re.I)),
    ("DELETE", re.compile(r"\bmerge\s+into\b", re.I), re.compile(r"\bthen\s+delete\b", re.I)),
)


def sql_plain(sql, code=False):
    """SQL без комментариев, строк и тел функций; имя в кавычках — слово q_…. Тело DO выполняется сразу, поэтому
    остаётся со строками (code): в них бывает EXECUTE 'drop table …'. DO ищется в уже очищенном тексте перед телом."""
    out, tail, last, joined = [], "", 0, False
    for m in SQL_TOKEN.finditer(sql):
        t, gap = m.group(0), sql[last:m.start()]
        last = m.end()
        tail = re.sub(r"\s+", " ", tail + gap)[-300:]
        do = not code and SQL_DO.search(tail)
        cut = joined and not gap.strip()   # do 'начало' 'конец' — одна строка, слово может быть разорвано
        joined = t[0] in "'eE" and bool(do) or cut and t[0] not in "'eE"
        if t[0] == '"':
            # drop table"a"cascade — слова раздельно, "public"."a" — вместе
            new = (" " if re.search(r"\w$", gap) else "") + "q_" + re.sub(r"\W", "_", t[1:-1]) \
                + (" " if re.match(r"\w", sql[last:last + 1]) else "")
        elif t[0] == "$":
            n = len(m.group(1)) + 2
            new = f" {sql_plain(t[n:-n], True)} " if code or do else " '' "
        elif t[0] in "'eE":
            new = f" {t} " if code else " '' "
            if cut or do and "\\" in t:
                new = " ; delete from q_do ; "   # тело DO с экранированием не прочитать — считаем, что удаляет
            elif do:
                new = " " + sql_plain(t[t.index("'") + 1:-1].replace("''", "'"), True) + " "
        else:
            new = " "
        out += [gap, new]
        tail += new
    return "".join(out) + sql[last:]


def sql_loss(text):
    """Что удаляет данные в тексте SQL (sql_plain) — подписи SQL_LOSS и «UPDATE без WHERE»."""
    out = []
    for st in re.sub(r"\s+", " ", text).split(";"):
        for label, first, *then in SQL_LOSS:
            m = first.search(st)
            if m and (not then or then[0].search(st, m.end())):
                out.append(label)
        for m in SQL_UPDATE.finditer(st):
            depth, where = 0, False
            for w in re.compile(r"[()]|\b(?:where|update)\b", re.I).finditer(st, m.end()):
                depth += {"(": 1, ")": -1}.get(w.group(0), 0)
                where = where or depth == 0 and w.group(0).lower() == "where"
                # скобка запроса с UPDATE закрылась или начался другой UPDATE — дальше чужой WHERE
                if depth < 0 or where or depth == 0 and w.group(0).lower() == "update":
                    break
            if not where:
                out.append("UPDATE без WHERE")
    return list(dict.fromkeys(out))


def migration_loss(files):
    """Миграции PR, которые удаляют данные (metis-1438) → [«<файл>: DROP TABLE, DELETE»] по записям REST pulls/N/files.
    Новый файл виден целиком, и комментарии, строки и тела функций в нём не в счёт; у правки видны куски — смотрим их
    как есть. Дифф не показан или файл переименован — тоже в списке: что внутри, неизвестно. Удалённый файл базу не меняет."""
    out = []
    for f in files:
        name, patch, plus = f.get("filename"), f.get("patch"), f.get("additions")
        if not isinstance(name, str) or not MIGRATION_FILE.fullmatch(name) or f.get("status") == "removed":
            continue
        rows = patch.split("\n") if isinstance(patch, str) else []
        added = sum(r.startswith("+") for r in rows)
        if not rows and plus == 0 and f.get("status") == "added":
            continue   # пустой файл
        # у переименования видны только куски вокруг правки, а под новым именем база накатит файл целиком
        if not rows or isinstance(plus, int) and plus != added or f.get("status") in ("renamed", "copied"):
            out.append(f"{name}: дифф не виден")
            continue
        new = "\n".join(";" if r.startswith("@@") else r[1:] for r in rows if r[:1] in ("+", " ", "@"))
        text = sql_plain(new) if f.get("status") == "added" else re.sub(r'--[^\n]*|"', " ", new)
        got = sql_loss(re.sub(r"\s*\.\s*", ".", text))
        if got:
            out.append(f"{name}: {', '.join(got)}")
    return out


def consent_is_yes(body):
    """Явное «да» владельца в записи ответа: текст варианта в строке «ответ: …» — без его метки «А — », «1. », «(б) »
    в начале — начинается словом «да», и в строке нет «не», «нет» («Да — отправить», «А — Да, пушить», «Да, по consent»
    — да; «Нет», «Б — Нет», «А — Да, но не сегодня», «Другое», «А — Другое» — нет). Метка снимается одна. «Да» с
    оговоркой (CONSENT_BUT: «кроме», «только», «если», «без», «исключая», «пропусти»…) — не «да» (metis-1139)."""
    m = CONSENT_ANSWER.search(body or "")
    ans = m.group(1).strip() if m else ""
    lab = CONSENT_LABEL.match(ans)
    text = ans[lab.end():] if lab else ans
    return bool(CONSENT_YES.match(text)) and not CONSENT_NO.search(ans) and not CONSENT_BUT.search(ans)

def owner_said_yes(state_dir, repo, pr, sha, now=None):
    """Последний ответ владельца об этом PR — «да» на вопрос о миграции этого SHA, не старше ANSWER_TTL. Журнал не читается
    или это ссылка — нет: в нём могло быть более позднее «нет»."""
    t_now = time.time() if now is None else now
    root = os.path.join(state_dir, "owner-log")
    named = re.compile(r"(?<![\w./-])" + re.escape(repo) + "#" + str(int(pr)) + r"(?!\d)", re.I)
    asks = re.compile(r"вопрос:\s*\[[a-z0-9][a-z0-9-]{0,40}\]\s*Слить\s+" + re.escape(repo) + "#" + str(int(pr))
                       + r"(?!\d)", re.I)
    last = None
    for path in [] if os.path.islink(root) else sorted(glob.glob(os.path.join(glob.escape(root), "*.md"))):
        try:
            with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), "rb") as fh:
                fh.seek(max(0, os.fstat(fh.fileno()).st_size - LOG_TAIL))
                text = fh.read().decode("utf-8", "replace")
        except OSError:
            return False
        heads = list(LOG_HEAD.finditer(text))
        for m, after in zip(heads, [h.start() for h in heads[1:]] + [len(text)], strict=True):
            body = text[m.end():after].strip()
            q, cut, _ = body.partition("\nответ:")
            note = m.group(2).strip()
            # «свой текст» в окне пишется без вопроса: снимает согласие из этого же журнала
            free = note == ANSWER_HEADS[0] + ", свой текст" and last is not None and last[2] == path
            if not note.startswith(ANSWER_HEADS) or not (named.search(body) or free):
                continue
            # согласие — только ответ на вопрос о слиянии этого SHA; любой более поздний ответ об этом PR его снимает
            fits = note in ANSWER_HEADS and cut and "миграц" in q.lower() and asks.match(q) \
                and any(sha.startswith(x) for x in re.findall(r"(?<!\w)[0-9a-f]{7,40}(?!\w)", q))
            if last is None or m.group(1) >= last[0]:
                last = m.group(1), text[m.end():after] if fits else "", path
    # заметка к варианту — слова владельца: в ней бывает условие («только после копии»), а не простое «да»
    if last is None or not consent_is_yes(last[1]) or re.search(r"^заметка:[ \t]*\S", last[1], re.M):
        return False
    try:
        t = time.mktime(time.strptime(last[0], "%Y-%m-%d %H:%M:%S"))
    except (ValueError, OverflowError):
        return False
    return -300 <= t_now - t <= ANSWER_TTL


def problem(repo, pr, sha, files, count, approved):
    """Отказ шлюза словами или None. files — записи REST pulls/N/files (None — сбой gh), count — changedFiles PR,
    approved() — есть ли согласие владельца: строка merge-approve или owner_said_yes."""
    if not isinstance(files, list) or not all(isinstance(f, dict) for f in files) or type(count) is not int \
            or len(files) < count:
        return (f"список файлов {repo}#{pr} не получен или неполон — не проверить, удаляет ли миграция данные "
                "(metis-1438). Повтори слияние позже")
    loss = migration_loss(files)
    if not loss or approved():
        return None
    return (f"миграция {repo}#{pr} удаляет данные ({'; '.join(loss)[:600]}), а после слияния она накатится сама: нужно "
            "«да» владельца до слияния, «принять» argus и Зевса его не заменяет (metis-1438). Спроси вопросом с [id]: "
            f"«[<id>] Слить {repo}#{pr} ({sha[:12]}) — миграция удалит данные: <что именно и есть ли копия>?», варианты "
            "«Да, слить» и «Нет». После «да» повтори слияние (ответ действует сутки и только на этот коммит). "
            f"Репозиторий из [merge_repos] — можно и `pantheon merge request {pr} -R {repo}`: Touch ID")
