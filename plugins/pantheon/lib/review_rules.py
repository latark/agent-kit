"""Пантеон: правило засчитывания вердиктов argus — ядро защит (Д3, metis-0858).

Одно правило для шлюза владельца (merge.gate, слияние PR ядра по Touch ID) и итога `pantheon review status`
(review_tally), чтобы они не разошлись (metis-0393). Раньше оно жило в lib/review.py, а тот не ядро: обычный PR в
review.py ослаблял бы шлюз ядра. Теперь файл в CORE_FILES шлюза guard, копии правила в review.py нет — это сверяет
plugins/guard/tests/test_core_deps.py.

P — модуль pantheon: его ставит загрузчик pantheon._attach до выполнения этого файла, имена из __all__ становятся
именами pantheon (P.review_records, P.review_accept_counts). Пути — через P в момент вызова, а не копией при
загрузке: merge.clean_env и тесты подменяют P.STATE.

Ещё здесь (metis-1260, решение владельца 15.11): правило отметок «Готово, когда» в шлюзе merge request, разбор
тела и ветки PR (Closes, «часть», «пункт N <id>») и какие отметки засчитаны (CRITERION_OK). autoclose.py и
tasks.py грузят этот файл по пути рядом и берут их отсюда — без P: разбор и константы P не трогают. Функции
merge.py (base_counts, returned_lie, pr_files, window_core, repo_dirs) правило получает параметром M.

И признак миграции, которая удаляет данные (migration_loss, metis-1438): merge.py называет её в окне Touch ID. Копия
дословно — в plugins/guard/hooks/migration_gate.py, сверяет plugins/guard/tests/test_migration_gate.py.
"""
import json
import os
import re
from datetime import datetime

__all__ = ["REVIEW_CHECKLIST", "OPUS_RAN", "RAN_MODEL", "review_accept_full", "review_accept_counts", "review_records",
           "carry_records", "review_decisions", "criteria_accepted", "criteria_probes", "criteria_tasks",
           "criteria_required", "criteria_dirs", "same_code_heads", "criteria_unmarked", "review_criteria_gap", "migration_loss"]

# перечень проверенного в «принять» (Б6, guard 0.5.6): у accept все три поля обязательны и непусты, у reject — по
# желанию. Тот же разбор — в merge_gate.verdict_parse плагина guard (он и решает, будет ли запись)
REVIEW_CHECKLIST = {"opened": "открыл", "ran": "запустил", "unchecked": "не проверял"}
OPUS_RAN = re.compile(r"\s*модель:\s*claude-opus", re.I)   # как в шлюзе guard (metis-0176)
RAN_MODEL = re.compile(r"\s*модель:\s*(claude-[a-z0-9.-]*[a-z0-9])", re.I)  # ID модели из ran, как в шлюзе guard


def review_accept_full(r):
    """«Принять» с полным перечнем «открыл / запустил / не проверял» (Б6) — любая модель. Вне ядра шлюз guard считает
    такое «принять» (simplify п. 9); в PR ядра нужен ещё Opus — review_accept_counts."""
    c = r.get("checklist")
    return isinstance(c, dict) and all(isinstance(c.get(k), str) and c[k].strip() for k in REVIEW_CHECKLIST)


def review_accept_counts(r):
    """«Принять» в счёт шлюза ядра (metis-0176, Б6): полный перечень и --ran с «модель: claude-opus» в начале, а если хук
    guard записал модели из транскрипта argus (поле models) — все они claude-opus и среди них модель из ran (тот же ID
    или он с датой), как opus_problem шлюза guard. Поля models нет: у субагента argus (agent_id есть) с пометкой
    models_note — свой транскрипт не найден, не в счёт (metis-0489); у главной сессии argus или записи старше без
    пометки — судим по ran. Одно правило для шлюза владельца (merge.gate) и итога `review status` (review_tally),
    чтобы они не разошлись (metis-0393). Шлюз ядра владельца — только для PR ядра, там Opus обязателен."""
    c = r.get("checklist")
    if not (review_accept_full(r) and OPUS_RAN.match(c["ran"])):
        return False
    if "models" not in r:
        by = r.get("by") if isinstance(r.get("by"), dict) else {}
        return not (r.get("models_note") and by.get("agent_id"))
    seen = r["models"]
    if not isinstance(seen, list) or not all(isinstance(m, str) and m.startswith("claude-opus") for m in seen):
        return False   # пустой список отсеет any() ниже
    said = RAN_MODEL.match(c["ran"])
    said = said.group(1).lower() if said else ""
    return any(re.fullmatch(re.escape(said) + r"(-\d{8})?", m) for m in seen)


def review_records(repo=None, pr=None):
    """Записи журнала шлюза слияния (битые строки пропускаются); файл — симлинк или не читается — пусто."""
    try:
        fd = os.open(os.path.join(P.STATE, "merge-gate", "records.jsonl"), os.O_RDONLY | os.O_NOFOLLOW)
    except OSError:
        return []
    out = []
    with os.fdopen(fd, "rb") as fh:
        for raw in fh:
            try:
                rec = json.loads(raw.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                continue
            if not isinstance(rec, dict) or not isinstance(rec.get("repo"), list):
                continue
            if repo and repo.lower() not in [str(x).lower() for x in rec["repo"]]:
                continue
            if pr is not None and rec.get("pr") not in (pr, None):
                continue
            out.append(rec)
    return out



def carry_records(repo, pr):
    """Записи carry.jsonl шлюза guard на PR repo#pr по порядку записи: kind "carry" — перенос «принять» шлюзом gh pr
    merge (metis-0415), kind "decision" — решение о коде head при `pantheon merge request` (metis-0966). Битые строки
    пропускаются; файл — симлинк или не читается — пусто."""
    try:
        fd = os.open(os.path.join(P.STATE, "merge-gate", "carry.jsonl"), os.O_RDONLY | os.O_NOFOLLOW)
    except OSError:
        return []
    out = []
    with os.fdopen(fd, "rb") as fh:
        for raw in fh:
            try:
                rec = json.loads(raw.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                continue
            if isinstance(rec, dict) and rec.get("pr") == pr and isinstance(rec.get("repo"), list) \
                    and repo.lower() in [str(x).lower() for x in rec["repo"]]:
                out.append(rec)
    return out


def review_decisions(repo, pr):
    """Решения шлюза guard о коде head PR repo#pr (metis-0966): записи kind "decision" (carry_records) по порядку
    записи. Их пишет только хук guard при `pantheon merge request` (merge_gate.request_decisions); записи без списков
    строк same и differs пропускаются."""
    return [r for r in carry_records(repo, pr) if _is_decision(r)]


def _is_decision(r):
    return r.get("kind") == "decision" \
        and all(isinstance(r.get(k), list) and all(isinstance(x, str) for x in r[k]) for k in ("same", "differs"))


# --- разбор тела и ветки PR: какие задачи PR закрывает (metis-0308, 0583, 1193; ядро — metis-1260) -----------------
ID_RE = re.compile(r"(?<![\w-])[a-z][a-z0-9]{1,11}-\d{3,}(?![\w])")
# «часть» — только отдельным словом рядом с номером задачи: «часть metis-1051», «часть задачи metis-1051», «часть:
# metis-1051» (metis-1193). Номер — id с префиксом или цифры после № / # / «задачи» («часть №1051», «часть задачи 1051»);
# голое число («часть 100 строк», «часть 2026 года») — не номер. Между словом и номером — пробелы, знаки разметки
# (* _ ` ( [ # №, двоеточие, тире) и перед id не больше одного слова («часть работы metis-1051»), а ещё формы
# «часть пункта 2 metis-1051», «часть 1 из metis-1051», «часть пачки batch/metis-1048» (metis-1202). Слово в обычной
# фразе («личная часть карты», #441) PR частичным не делает.
_PART_GAP = r"[\s*_`(\[#№:—–-]*"
_PART_NUM = r"(?:[#№]|задачи" + _PART_GAP + r")\s*\d{3,}(?!\w)"
# номера пунктов списком и диапазоном («часть пунктов 1 и 2 …», «1–2»): между числами — разметка и тире из _PART_GAP,
# «,» или «и»; каждое повторение начинается с числа, поэтому разбор не ветвится
_PART_LIST = (r"\d{1,3}(?!\d)(?:" + _PART_GAP + r"(?:(?:,|и(?![^\W_]))" + _PART_GAP + r")*\d{1,3}(?!\d))*")
_PART_MID = (r"(?:(?:пункт[а-яё]*|\d{1,3}\s+из|пачки)" + _PART_GAP + r"(?:" + _PART_LIST + _PART_GAP + r")?"
             r"|[^\W\d_]+" + _PART_GAP + r")?(?:batch/)?")
PART_RE = re.compile(r"(?<![^\W_])часть(?![^\W_])" + _PART_GAP + r"(?:" + _PART_MID + ID_RE.pattern + r"|" + _PART_NUM
                     + r")", re.I)


def _squeeze(body):
    """Тело PR перед разбором: пробельная серия — один пробел или перевод строки, с двумя и более переводами —
    пустая строка. Смысл для регулярок тот же, а на теле из 65536 пробелов они не работают квадратично."""
    return re.sub(r"\s+", lambda m: "\n" * min(m.group(0).count("\n"), 2) or " ", body or "")


def find_ids(*texts):
    """Номера задач в порядке появления, без повторов."""
    out = []
    for text in texts:
        for m in ID_RE.finditer(text or ""):
            if m.group(0) not in out:
                out.append(m.group(0))
    return out


CLOSE_RE = re.compile(r"(?<!\w)(?i:close[sd]?|fix(?:es|ed)?|resolve[sd]?|закрыва(?:ет|ю)|закры(?:л|ла|ли|то)|исправля(?:ет|ю)|исправил[аи]?)"
                      r"\s*[:\-]?\s+(" + ID_RE.pattern + ")")
# перед глаголом отрицание («не закрывает», «не до конца закрывает», «doesn't fix», «not closing») — PR задачу не
# закрывает. Между отрицанием и глаголом — до двух слов; всё вместе действует и через один перевод строки («не
# полностью\nзакрывает», метка списка в новой строке не в счёт). Рвут отрицание пустая строка и глагол с заглавной в
# начале строки («не баг\nCloses», «нет\n- Closes» — закрывает, metis-0343)
_NEG_SEP = r"(?:[^\S\n]*\n[^\S\n]*(?:[-*][^\S\n]+)?|[^\S\n]+)"
NEG_BEFORE_RE = re.compile(r"(?:(?<!\w)(?:не|нет|not|never|no)|n['’]t)" + _NEG_SEP + r"(?:\w+" + _NEG_SEP + r"){0,2}$", re.I)


def _negated(body, m):
    """Стоит ли перед глаголом m (CLOSE_RE) отрицание — правило у NEG_BEFORE_RE."""
    lines = body[:m.start()].split("\n")
    if len(lines) > 1 and m.group(0)[0].isupper() and re.fullmatch(r"\s*(?:[-*]\s+)?", lines[-1]):
        return False
    return bool(NEG_BEFORE_RE.search("\n".join(lines[-2:])))  # две строки — не больше одного перевода


# после «Closes <id>» — список (metis-0583): «, <id>», «и <id>», «and <id>», «; <id>», «& <id>». Номер без префикса
# («Closes metis-0522, 0534 и 0535») берёт префикс прошлого id, если в нём столько же цифр и за ним конец, знак или «и»
LIST_NEXT_RE = re.compile(r"\s*(?:,|;|&|\s(?:и|and)(?=\s))\s*(?:(" + ID_RE.pattern + r")|(?<![\w-])(\d{3,})(?=$|[\s,;.()&]))", re.I)
BARE_END_RE = re.compile(r"\s*(?:$|[,;.()&—–-]|(?:и|and)\s)", re.I)


def _id_list(text, pos, first):
    """Номера после первого id списка «Closes a-1, a-2 и 0003» → [a-2, a-0003]; pos — конец первого id."""
    out, prev = [], first
    while True:
        m = LIST_NEXT_RE.match(text, pos)
        if not m:
            return out
        if m.group(1):
            prev = m.group(1)
        else:
            pre, num = prev.rsplit("-", 1)
            if len(m.group(2)) != len(num) or not BARE_END_RE.match(text, m.end()):
                return out  # «Closes metis-0522, 100 тестов» — число, а не номер задачи
            prev = f"{pre}-{m.group(2)}"
        out.append(prev)
        pos = m.end()


def closing_ids(branch, body):
    """Номера задач, которые PR закрывает: id в имени ветки или «Closes/Fixes <id>» в теле, со списком после него
    («Closes metis-0522, metis-0534 и 0535» — все три, metis-0583). Простое упоминание («См. также», «зависит от»,
    «часть») — нет.
    Ветка пачки `batch/<story-id>` (metis-1232): id в ней — это story, а не задача PR. Её пунктов «Готово, когда» PR
    пачки выполнить не может, и закрывать её при слиянии нельзя (batch.py: статус story идёт по составу), поэтому из
    имени такой ветки номер не берётся; задачи пачки — только по Closes в теле (их кладёт `pantheon batch pr`)."""
    body = _squeeze(body)
    ids = []
    for m in CLOSE_RE.finditer(body):
        if not _negated(body, m):
            ids += [m.group(1)] + _id_list(body, m.end(1), m.group(1))
    if (branch or "").startswith("batch/"):
        return find_ids(*ids)
    return find_ids(branch, *ids)


# «…это только часть\n\nCloses metis-1050»: «часть» кончает строку, а следующая начинает «Closes» с заглавной — это не
# «часть <id>» (metis-1202; то же правило новой строки, что у отрицания, _negated). «Часть:\nCloses <id>» — двоеточие
# ведёт к следующей строке, PR частичный; через пустую строку — уже нет. Английский глагол — и строчной («closes
# metis-1050»), строка — и заголовок («## Closes metis-1050»); русское строчное «закрывает» продолжает фразу.
_PART_THEN_CLOSE = re.compile(r"\n\s*(?:(?:[-*]|#{1,6})\s+)?(?=[A-ZА-ЯЁ]|(?:close|fix|resolve))")


def part_matches(body):
    """Совпадения PART_RE в теле PR, кроме «часть» перед строкой «Closes <id>»."""
    for m in PART_RE.finditer(_squeeze(body)):
        got = m.group(0)
        if not any(CLOSE_RE.match(got, n.end()) and ("\n\n" in n.group(0) or ":" not in got[:n.start()])
                   for n in _PART_THEN_CLOSE.finditer(got)):
            yield m


def is_part(body):
    return next(part_matches(body), None) is not None


# metis-1193: пункт задачи X, сделанный PR другой задачи (или проверяемый фактом после слияния — его принимают на
# следующем PR), argus принимает тем же --criteria на этом PR, а тело PR называет его: «пункт 3 metis-1050», «пункты
# 1, 2 и 4 metis-1117», «пункты 1, 2, и 4 metis-1117», «пункт 3 задачи metis-1050», «пункт №3 metis-1050», «пункт 3 в
# metis-1050», «пункты 1–3 metis-1050» (metis-1202). Не «часть metis-X»: «часть» в теле оставляет открытыми и задачи из Closes (is_part).
_ITEM_NUM = r"(?:№\s*)?\d{1,3}(?:\s*[-–—]\s*\d{1,3})?"
ITEM_RE = re.compile(r"(?<!\w)пункт(?:ы|ов|ах)?\s+(" + _ITEM_NUM + r"(?:\s*(?:,\s*и|,|и)\s*" + _ITEM_NUM
                     + r")*)\s+(?:(?:задачи|в)\s+)?(" + ID_RE.pattern + r")", re.I)


# metis-1669: «Не входит: пункт 3 metis-0700» — пункт не заявлен. Действует до конца фразы («.», «;», «, но», «, а») или
# строки; у заголовка («## Не входит») и фразы с «:» в конце — ещё и на список сразу под ней
_NOT_IN_RE = re.compile(r"^(#{1,6}[^\S\n]+)?(?:[^\n]*?(?<!\w))?не[^\S\n]+(?:вход(?:ит|ят)|вош(?:[её]л|ла|ло|ли))(?!\w)"
                        r"((?:(?!(?:[.;]|,\s(?:но|а|зато))\s)[^\n])*)", re.I | re.M)
_NOT_IN_LIST = re.compile(r"\n{1,2}(?:[ \t]*(?:[-*]|\d{1,2}[.)])[ \t][^\n]*(?:\n|$))+")


def _not_in_spans(body):
    """Куски тела (начало, конец), где пункты названы невходящими в PR."""
    out = []
    for m in _NOT_IN_RE.finditer(body):
        end = m.end()
        if m.group(1) or m.group(2).rstrip(" *_").endswith(":"):
            more = _NOT_IN_LIST.match(body, end)
            end = more.end() if more else end
        out.append((m.start(2), end))
    return out


def named_items(body):
    """Пункты чужих задач, названные в теле PR (metis-1193) → {id: {номера}}; «Не входит: пункт N <id>» — не в счёт
    (metis-1669)."""
    out, body = {}, _squeeze(body)
    skip = _not_in_spans(body)
    for m in ITEM_RE.finditer(body):
        if any(a <= m.start() < b for a, b in skip):
            continue
        nums = out.setdefault(m.group(2), set())
        for lo, hi in re.findall(r"(\d+)(?:\s*[-–—]\s*(\d+))?", m.group(1)):
            nums.update(range(int(lo), max(int(lo), int(hi or lo)) + 1))
    return out


# --- пункты «Готово, когда» в шлюзе слияния (metis-1004, metis-1260) ----------------------------------------------
# «да» и «проба» засчитаны, «нет» — нет (metis-1260); «проба» ещё даёт задачу-пробу после выпуска
CRITERION_PROBE, CRITERION_OK = "проба", ("да", "проба")
# Правило, какие отметки argus --criteria засчитаны на head PR (criteria_accepted, criteria_probes), каким пунктам
# отметка нужна (criteria_required) и отказ `pantheon merge request` без них (review_criteria_gap, его зовёт
# merge.py) — здесь, в ядре: обычный PR в review.py ослаблял бы шлюз ядра (test_core_deps). Вне ядра — только данные
# карточек задач и разбор значения --criteria (tasks.py через P.tasks_mod); направления репозитория из policy.toml даёт
# вызывающий параметром M (merge.repo_dirs, приведение регистра — criteria_dirs, одно на accept и merge request).
_SHA = re.compile(r"[0-9a-f]{40}")


def same_code_heads(repo, pr, head, base, merged_at):
    """Прошлые head слитого PR с тем же кодом, что head слияния, по журналу carry.jsonl хука guard (metis-1263). Берётся
    одна запись — последняя на head не позже слияния merged_at (mergedAt): перенос «принять» (kind "carry", поле from)
    или решение при заявке на ветку base (kind "decision", same без differs). Более ранние записи не в счёт: позднее
    differs снимает прежнее same. Дельта — не тот же код. Времени слияния нет или не разобрать — пусто (строже).
    До слияния правило другое, со сроком и живой вершиной base, — merge.code_facts (review_criteria_gap)."""
    end = _stamp(merged_at)
    for r in reversed(carry_records(repo, pr)) if end is not None else ():
        at = _stamp(r.get("time"))
        if r.get("sha") != head or at is None or at > end:
            continue
        if r.get("kind") == "carry":
            old = r.get("from") if isinstance(r.get("from"), list) else []
            return frozenset(f["sha"] for f in old if isinstance(f, dict) and isinstance(f.get("sha"), str)) - {head}
        if _is_decision(r) and base and r.get("base") == base:
            return frozenset(r["same"]) - set(r["differs"]) - {head}
    return frozenset()


def _stamp(iso):
    """Время записи или слияния (ISO, с «Z» тоже) → секунды; не разобрать — None."""
    try:
        return datetime.fromisoformat(str(iso).replace("Z", "+00:00")).timestamp()
    except (ValueError, OverflowError, OSError):
        return None


def criteria_accepted(recs, pr, head, base, core, M, same=frozenset()):
    """Пункты, которые argus принял на head слияния PR (metis-1004) → {id задачи: {номер пункта: хеш}}. recs — журнал
    шлюза по PR (review_records). В счёт — «принять» argus на этот PR и этот head, как у шлюза: последний вердикт
    своего рецензента (пара session_id, agent_id), полный перечень, а у PR ядра (core) ещё Opus (review_accept_counts),
    base записи — base PR (base_counts), без лживого поля «вернули» (returned_lie), позже каждого «вернуть» PR, кроме
    снятого «принять» того же рецензента на том же head (как _floor шлюза). Последний вердикт какого-нибудь
    рецензента на head — «вернуть» — не в счёт ничего. Пункт принят, если в засчитанных «принять» он есть, у всех —
    «да» или «проба» (T.CRITERION_OK, metis-1260) и один хеш. same — прошлые head с тем же кодом (до слияния
    merge.code_facts, после — same_code_heads, metis-1263): вердикты на них считаются вердиктами на head; запись остальных head не отмечает ничего. M — модуль merge или его функции (base_counts, returned_lie): ядро берёт их параметром."""
    return {tid: {n: h for n, (h, _) in items.items()} for tid, items in _criteria_ok(recs, pr, head, base, core, M, same).items()}


def criteria_probes(recs, pr, head, base, core, M, same=frozenset()):
    """Принятые пункты (как criteria_accepted), у которых хоть одна засчитанная отметка — «проба» (metis-1260) →
    {id задачи: {номер: (хеш, опоры проб через «; »)}}: их проверяют вживую после выпуска (autoclose.ensure_probe)."""
    out = {}
    for tid, items in _criteria_ok(recs, pr, head, base, core, M, same).items():
        got = {n: (h, "; ".join(bases)) for n, (h, bases) in items.items() if bases}
        if got:
            out[tid] = got
    return out


def _criteria_ok(recs, pr, head, base, core, M, same):
    """Общее у criteria_accepted и criteria_probes → {id: {номер: (хеш, [опоры отметок «проба»])}}."""
    T = P.tasks_mod()
    out = {}
    for (tid, n), vs in sorted(_criteria_votes(recs, pr, head, base, core, T, M, same).items()):
        if all(v in CRITERION_OK for _, v, _ in vs) and len({h for h, _, _ in vs}) == 1:
            probes = list(dict.fromkeys(b for _, v, b in vs if v == CRITERION_PROBE))
            out.setdefault(tid, {})[n] = (vs[0][0], probes)
    return out


def _criteria_votes(recs, pr, head, base, core, T, M, same):
    """Отметки засчитанных «принять» на head (правило — criteria_accepted) → {(id, номер): [(хеш, отметка, опора)]}."""
    rules, full = M, review_accept_full
    ok = review_accept_counts if core else full
    head = str(head or "").lower()
    if not _SHA.fullmatch(head):
        return {}
    verdicts = [dict(r, sha=head) if str(r.get("sha")).lower() in same else r for r in recs if r.get("kind") in ("accept", "reject") and r.get("pr") == pr
                and isinstance(r.get("by"), dict) and r["by"].get("agent_type") == "argus"
                and isinstance(r.get("sha"), str)]

    def who(r):
        return (r["by"].get("session_id") or "", r["by"].get("agent_id") or "")

    floor = -1
    for i, r in enumerate(verdicts):
        if r["kind"] == "reject" and not any(a["kind"] == "accept" and who(a) == who(r) and a["sha"].lower() ==
                                             r["sha"].lower() and full(a) for a in verdicts[i + 1:]):
            floor = i
    last = {}
    for i, r in enumerate(verdicts):
        if r["sha"].lower() == head:
            last[who(r)] = (i, r)
    if any(r["kind"] == "reject" for _, r in last.values()):
        return {}
    votes = {}
    for i, r in sorted(last.values(), key=lambda x: x[0]):
        if i <= floor or not ok(r) or not rules.base_counts(r, {"baseRefName": base}) or rules.returned_lie(r, verdicts):
            continue
        for v in r.get("criteria") if isinstance(r.get("criteria"), list) else []:
            got = T.parse_criterion(v)
            if got:
                votes.setdefault((got[0], got[1]), []).append((got[2], got[3], got[4]))
    return votes


def criteria_tasks():
    """(модуль tasks, задачи WORK_TYPES) — общее у criteria_required и review._accept_unmarked: задачи читаются один раз."""
    T = P.tasks_mod()
    return T, T.load_tasks(P.PANTHEON, T.WORK_TYPES)


def criteria_required(repo, branch, body, dirs, loaded=None):
    """Пункты, которым нужна отметка argus в «принять» PR (metis-1260) → {id: {номер: хеш нынешнего текста}}:
    неотмеченные пункты открытых задач из Closes и ветки (autoclose.closing_ids; у PR «часть» — нет) и пункты «пункт N
    <id>» тела (named_items). Задача — направления репозитория PR из dirs ({направления} по [merge_repos] policy.toml,
    как у autoclose: чужую задачу PR не закрывает); dirs None — политика не читается или репозитория в ней нет — любого
    (строже). loaded — criteria_tasks()."""
    T, tasks = loaded or criteria_tasks()
    want = {} if is_part(body) else {tid: None for tid in closing_ids(branch, body)}
    for tid, nums in named_items(body).items():
        want[tid] = nums if want.get(tid, ()) is not None else None
    out = {}
    for tid, nums in want.items():
        _, head, text = tasks.get(tid, ("", {}, ""))
        if head.get("type") != "task" or head.get("status") in ("done", "dropped") \
                or (dirs is not None and head.get("direction") not in dirs):
            continue
        crit = T.done_criteria(text)
        got = {n: T.criterion_hash(crit[n - 1][1]) for n in T.unchecked_numbers(head, text) if nums is None or n in nums}
        if got:
            out[tid] = got
    return out


def criteria_dirs(repo, M):
    """Направления репозитория PR для criteria_required (metis-1266) — одно место и для `review accept`
    (review._accept_unmarked), и для `merge request` (review_criteria_gap): M.repo_dirs() (merge.py, ключи в нижнем
    регистре) по repo в нижнем регистре. policy.toml не прочитан — None: строже, задачи любого направления."""
    try:
        return M.repo_dirs().get(str(repo).lower())
    except Exception:  # noqa: BLE001 — policy.toml не прочитан: строже, задачи любого направления
        return None


def criteria_unmarked(need, have):
    """Пункты need ({id: {номер: хеш}}) без отметки «да»/«проба» с тем же хешем в have → «id#N, …» или None."""
    miss = [f"{tid}#{n}" for tid, items in sorted(need.items()) for n, h in sorted(items.items())
            if (have.get(tid) or {}).get(n) != h]
    return ", ".join(miss) or None


def review_criteria_gap(repo, pr, sha, view, M):
    """Для `pantheon merge request` (metis-1260): у пунктов задач PR (criteria_required по телу и ветке view) нет
    отметки «да»/«проба» в засчитанных «принять» на head sha (criteria_accepted, хеш — нынешнего текста) → ("fail",
    причина) или None. Ядро — по файлам PR (window_core), файлы не получить — как ядро (строже). M — функции merge.py
    (base_counts, returned_lie, pr_files, window_core, repo_dirs, code_facts — head с тем же кодом по правилам
    шлюза, metis-1263): зовёт merge.py, файл ядра."""
    need = criteria_required(repo, view.get("headRefName") or "", view.get("body") or "", criteria_dirs(repo, M))
    if not need:
        return None
    files = M.pr_files(repo, pr, view)
    core = files is None or any(M.window_core(f) for f in files)
    miss = criteria_unmarked(need, criteria_accepted(review_records(repo, pr), pr, sha, view.get("baseRefName"), core, M,
                                                     M.code_facts(repo, pr, sha, view)[0]))
    return miss and ("fail", f"у пунктов «Готово, когда» {miss} нет отметки argus да|проба на head {sha[:12]} "
                             "(metis-1260) — нужен круг argus с --criteria на каждый")


# --- миграция, которая удаляет данные (metis-1438) — дословно как в guard/hooks/migration_gate.py -------------------
MIGRATION_FILE = re.compile(r"(?:.*/)?supabase/migrations/.+\.sql", re.I | re.S)
# незакрытое тянется до конца: иначе поиск конца шёл бы заново с каждого начала
SQL_TOKEN = re.compile(r"""--[^\n]*|/\*|\be'(?:\\.|''|[^'\\])*(?:'|\Z)|'(?:''|[^'])*(?:'|\Z)"""
                       r"""|"(?:""|[^"])*(?:"|\Z)|(?<![\w$])\$((?:[^\W\d]\w*)?)\$.*?(?:\$\1\$|\Z)""", re.I | re.S)
SQL_COMMENT = re.compile(r"/\*|\*/")
# в куске правки «--» и /* … */ — комментарий, только если раньше в строке нет ' или $, а " — только парами: `select '--'; drop …`
# и `… as "--"; drop …` остаются (metis-1696)
SQL_EDIT_MARK = re.compile(r"""--|/\*|['"$]""")
SQL_EDIT_BLOCK = re.compile(r"/\*[^'$\n]{0,300}?\*/")
SQL_EDIT_PAIR = re.compile(r'"[^\'"$\n]*"')
SQL_DO = re.compile(r"\bdo(?:\s+language\s+(?:\w+|''))?(?:\s+u&)?\s*$", re.I)
SQL_UPDATE = re.compile(r"\bupdate\s+(?:only\s+)?[\w.]+(?:\s*\*)?(?:\s+(?:as\s+)?\w+)?\s+set\b", re.I)
SQL_UPDATE_PART = re.compile(r"[()]|\b(?:where|update)\b", re.I)
# ALTER PUBLICATION … DROP TABLE убирает таблицу из публикации, а не из базы. Только целиком и до конца выражения:
# чужой DROP TABLE рядом остаётся в счёт. Пробелы к этому месту уже одиночные
SQL_PUBLICATION = re.compile(r"^ ?alter publication \w+ drop table (?:only )?[\w.]+(?: ?\*)?"
                             r"(?: ?, ?(?:table )?(?:only )?[\w.]+(?: ?\*)?)* ?$", re.I)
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


def sql_comment_end(sql, pos):
    """Конец комментария /* … */, открытого перед pos: в Postgres они вложенные. Не закрыт — конец текста."""
    depth = 1
    for m in SQL_COMMENT.finditer(sql, pos):
        depth += 1 if m.group(0) == "/*" else -1
        if not depth:
            return m.end()
    return len(sql)


def sql_plain(sql, code=False):
    """SQL без комментариев, строк и тел функций; имя в кавычках — слово q_…. Тело DO выполняется сразу, поэтому
    остаётся со строками (code): в них бывает EXECUTE 'drop table …'. DO ищется в уже очищенном тексте перед телом."""
    out, tail, last, joined = [], "", 0, False
    uescape = "uescape" in sql.lower()   # do U&'…' UESCAPE '!' — знак экранирования любой
    while m := SQL_TOKEN.search(sql, last):
        t, gap = m.group(0), sql[last:m.start()]
        last = sql_comment_end(sql, m.end()) if t == "/*" else m.end()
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
            if cut or do and ("\\" in t or uescape and tail.rstrip().lower().endswith("u&")):
                new = " ; delete from q_do ; "   # тело DO с экранированием не прочитать — считаем, что удаляет
            elif do:
                new = " " + sql_plain(t[t.index("'") + 1:-1].replace("''", "'"), True) + " "
        else:
            new = " "
        out += [gap, new]
        tail += new
    return "".join(out) + sql[last:]


def sql_edit_cut(row):
    """Где в строке куска явный комментарий: (начало, конец) или None. Один проход слева направо, без возвратов: у
    прежнего регулярного выражения время росло как квадрат длины строки (metis-1700)."""
    pos = 0
    while m := SQL_EDIT_MARK.search(row, pos):
        at = m.start()
        if m.group(0) == "--":
            return at, len(row)
        if m.group(0) == "/*":
            note = SQL_EDIT_BLOCK.match(row, at)
            if note:
                return note.span()
            pos = m.end()
        elif m.group(0) == '"' and (pair := SQL_EDIT_PAIR.match(row, at)):
            pos = pair.end()
        elif m.group(0) == "'" and row.count("'", at) % 2 == 0 and not re.search(r'["$]', row[at:]):
            tail = row.rfind("'") + 1
            end = row.rfind("*/", tail)
            cut = row.find("--", tail if end < 0 else end + 2)
            return (cut, len(row)) if cut >= 0 else None
        else:
            return None
    return None


def sql_edit_plain(sql, strict=False):
    """Кусок правки без явных комментариев. strict — строка с нечётным числом «"» остаётся целиком: кавычка открыта
    раньше, и что в строке имя, а что комментарий, неизвестно (metis-1700)."""
    rows = sql.split("\n")
    for i, row in enumerate(rows):
        cut = None if strict and row.count('"') % 2 else sql_edit_cut(row)
        if cut:
            rows[i] = row[:cut[0]] + " " + row[cut[1]:]
    return "\n".join(rows)


def sql_update_all(st):
    """Есть ли в выражении UPDATE без своего WHERE. Один проход: opened — уровни скобок, где UPDATE ещё ждёт WHERE.
    Скобка запроса с UPDATE закрылась или на том же уровне начался другой UPDATE — дальше чужой WHERE."""
    ends = {m.start(): m.end() for m in SQL_UPDATE.finditer(st)}
    depth, skip, opened = 0, 0, set()
    for w in SQL_UPDATE_PART.finditer(st) if ends else ():
        t = w.group(0).lower()
        if w.start() < skip:
            continue
        if t == "(":
            depth += 1
        elif t == "where":
            opened.discard(depth)
        elif depth in opened:
            return True
        elif t == ")":
            depth -= 1
        elif w.start() in ends:
            opened.add(depth)
            skip = ends[w.start()]
    return bool(opened)


def sql_loss(text):
    """Что удаляет данные в тексте SQL (sql_plain) — подписи SQL_LOSS и «UPDATE без WHERE»."""
    out = []
    for st in re.sub(r"\s+", " ", text).split(";"):
        st = SQL_PUBLICATION.sub(" ", st)
        for label, first, *then in SQL_LOSS:
            m = first.search(st)
            if m and (not then or then[0].search(st, m.end())):
                out.append(label)
        if sql_update_all(st):
            out.append("UPDATE без WHERE")
    return list(dict.fromkeys(out))


def migration_loss(files):
    """Миграции PR, которые удаляют данные (metis-1438) → [«<файл>: DROP TABLE, DELETE»] по записям REST pulls/N/files.
    Новый файл виден целиком, и комментарии, строки и тела функций в нём не в счёт; у правки видны куски — смотрим их
    как есть, без явных комментариев (sql_edit_plain). Дифф не показан или файл переименован — тоже в
    списке: что внутри, неизвестно. Удалённый файл базу не меняет."""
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
        # у правки — все чтения: как у нового файла, «--» всегда комментарий, «--» бывает в строке. Находки складываются:
        # WHERE из комментария или строки находку другого чтения не снимет. Строгое чтение (нечётная «"») — ещё одно, а
        # не вместо: `drop /* " */ table a` видно только без комментария
        texts = [sql_plain(new)] + ([] if f.get("status") == "added" else [
            t.replace('"', " ") for t in (re.sub(r"--[^\n]*", " ", new), sql_edit_plain(new), sql_edit_plain(new, True))])
        got = list(dict.fromkeys(x for t in texts for x in sql_loss(re.sub(r"\s*\.\s*", ".", t))))
        if got:
            out.append(f"{name}: {', '.join(got)}")
    return out
