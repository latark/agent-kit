"""Пантеон: pantheon task … — разбор флагов и подкоманды задач (new, set, show, goal, ready, claim, split, attach,
cost, migrate-*). Сами задачи и доска — lib/tasks.py.

Вынесено из pantheon.py (metis-0586) без изменения поведения. P — модуль pantheon: его ставит загрузчик
pantheon._attach до выполнения этого файла, имена из __all__ становятся именами pantheon.
"""
import importlib.util
import json
import os
import re
import sys
import time

__all__ = [
    "TASK_NEW_VALUE_FLAGS", "TASK_NEW_BOOL_FLAGS", "TASK_SPLIT_VALUE_FLAGS", "TASK_SET_VALUE_FLAGS",
    "TASK_REPEATABLE_FLAGS", "TASK_FLAG_ALIASES", "task_repeat_error", "task_flag_error", "task_body_arg",
    "_read_or_empty", "READ_SUBS", "_cards_fp", "_task_cmd", "cost_mod", "session_noted", "owner_word_mark", "cost_cmd", "cost_pass", "task_new_notify", "goal_line", "overlap_open_prs", "no_parent_hint", "ready_overlap_lines", "overlap_lines", "batch_suggest_cmd", "task_cmd",
]


# Флаги `task new` (metis-0402): неизвестный флаг — отказ с его именем, а не молчаливо потерянное поле.
TASK_NEW_VALUE_FLAGS = {"--direction", "--title", "--project", "--text", "--body", "--body-file", "--type", "--status",
                        "--priority", "--due", "--next", "--owner", "--release", "--wave", "--batch", "--mode", "--mode-why",
                        "--touches", "--night", "--estimate", "--actual", "--acceptance", "--waiting-on", "--question",
                        "--why", "--recommend", "--if-no-answer", "--option", "--depends-on", "--executor", "--parent",
                        "--from", "--source", "--done-when", "--goal-metric"}
TASK_NEW_BOOL_FLAGS = {"--risky"}
TASK_SPLIT_VALUE_FLAGS = {"--title", "--done-when", "--text", "--mode", "--mode-why"}
TASK_SET_VALUE_FLAGS = {"--note", "--option", "--body", "--body-file", "--force"}
# `task set`: флаги ночного цикла — то же, что поле=значение. --wave — прежнее имя --release (metis-0069): выпуск
# строкой «pantheon 0.11.50»
TASK_SET_FIELD_FLAGS = {"--release": "release", "--wave": "release", "--batch": "batch", "--night": "night",
                        "--estimate": "estimate", "--actual": "actual", "--acceptance": "acceptance", "--mode": "mode",
                        "--mode-why": "mode_why", "--goal-metric": "goal_metric"}
# Флаги со значением по подкомандам — для flag_pairs; у остальных подкоманд — TASK_OTHER_VALUE_FLAGS
TASK_VALUE_FLAGS = {"new": TASK_NEW_VALUE_FLAGS, "split": TASK_SPLIT_VALUE_FLAGS,
                    "set": TASK_SET_VALUE_FLAGS | set(TASK_SET_FIELD_FLAGS)}
TASK_OTHER_VALUE_FLAGS = {"--direction", "--owner", "--by", "--hours", "--days"}
# Повторяемые флаги — списки; любой другой повторённый флаг — отказ (argus b, круг 2): `opt()` берёт последнее
# значение, и `--body "Цель" --body "Готово, когда"` молча терял бы первую часть. --wave — прежнее имя --release.
TASK_REPEATABLE_FLAGS = {"--option", "--touches", "--depends-on", "--done-when"}
TASK_FLAG_ALIASES = {"--wave": "--release"}


def flag_pairs(args, value_flags):
    """Аргументы → [(слово, значение или None)] слева направо: слово после флага со значением — его значение, даже если
    похоже на флаг. `--note "--body"` не подменяет текст задачи словом, которое стоит после (metis-0490)."""
    out, i = [], 0
    while i < len(args):
        val = args[i + 1] if args[i] in value_flags and i + 1 < len(args) else None
        out.append((args[i], val))
        i += 1 if val is None else 2
    return out


def task_repeat_error(sub, a, seen):
    """Отказ, если одиночный флаг `a` уже был (seen пополняется), иначе None."""
    key = TASK_FLAG_ALIASES.get(a, a)
    if key in TASK_REPEATABLE_FLAGS:
        return None
    if key in seen:
        return (f"pantheon task {sub}: флаг {a} повторён — он одиночный, значения не склеиваются; весь текст — одним "
                f"флагом (длинный — --body-file <путь>), повторяются только {', '.join(sorted(TASK_REPEATABLE_FLAGS))}"
                " — ничего не записано")
    seen.add(key)
    return None


def task_flag_error(sub, args, value_flags, bool_flags=()):
    """Первая ошибка во флагах `--…` (неизвестный, без значения, повтор одиночного, лишнее слово) или None. Значение
    флага пропускается."""
    i, seen = 0, set()
    while i < len(args):
        a = args[i]
        if a in bool_flags:
            err = task_repeat_error(sub, a, seen)
            if err:
                return err
            i += 1
        elif a in value_flags:
            if i + 1 >= len(args):
                return f"pantheon task {sub}: у флага {a} нет значения"
            err = task_repeat_error(sub, a, seen)
            if err:
                return err
            i += 2
        elif a.split("=", 1)[0] in value_flags | set(bool_flags):
            return f"pantheon task {sub}: пишите «{a.split('=', 1)[0]} значение» через пробел, не «{a[:40]}» — ничего не записано"
        elif a.startswith("--"):
            return f"pantheon task {sub}: неизвестный флаг {a.split('=', 1)[0]} — ничего не записано"
        else:
            return f"pantheon task {sub}: лишнее «{a}» — значения идут после своего флага"
    return None


# metis-1266: пункт раздела без чекбокса — «1. …», «2) …», «- …», «* …», или номер с чекбоксом «1. [x] …»;
# done_criteria такой не видит, argus не отметит
_DW_LOOSE = re.compile(r"^(\s*)(?:\d{1,3}[.)]\s+(\[[ xXхХ]\])|\d{1,3}[.)]|[-*])\s+(?!\[[ xXхХ]\])(\S.*?)\s*$")


def checklist_done_when(T, text):
    """Раздел «Готово, когда» в новом тексте задачи (`task new`, `task set --body`; T — модуль tasks): пункты
    нумерованным или простым списком без чекбокса → «- [ ] …», номер с чекбоксом «1. [x] …» → «- [x] …», строка с отступом после такого пункта — его продолжение
    (склеивается через пробел). Раздел начинается и кончается, как у T.done_criteria: строкой «Готово, когда» и
    заголовком или строкой не из списка. → (текст, сколько пунктов приведено). Старые карточки не переразбираются:
    зовут только с новым текстом (metis-1266)."""
    out, on, n, last = [], False, 0, None
    for ln in (text or "").split("\n"):
        m = _DW_LOOSE.match(ln) if on and not T._DW_ITEM.match(ln) else None
        if not on:
            on = bool(T._DW_LINE.match(ln))
        elif m:
            ln, last, n = f"{m.group(1)}- {m.group(2) or '[ ]'} {m.group(3)}", len(out), n + 1
        elif T._DW_ITEM.match(ln):
            last = None
        elif last is not None and ln.strip() and ln[:1].isspace():
            out[last] += " " + ln.strip()
            continue
        elif ln.strip():
            on, last = False, None
        out.append(ln)
    return "\n".join(out), n


def task_body_arg(sub, opt, T):
    """Текст из --text, --body, --body-file (в этом порядке, через пустую строку) → (текст или None, ошибка или None).
    Пункты «Готово, когда» без чекбокса — приведены к «- [ ] …» (checklist_done_when) со строкой об этом в stderr."""
    parts = [opt("--text"), opt("--body")]
    bf = opt("--body-file")
    if bf:
        try:
            with open(bf, encoding="utf-8") as fh:
                parts.append(fh.read())
        except (OSError, UnicodeDecodeError) as e:
            return None, f"pantheon task {sub}: --body-file {bf} не читается ({getattr(e, 'strerror', None) or e})"
    parts = [x for x in parts if x and x.strip()]
    if not parts:
        return None, None
    # metis-1266: пункты «Готово, когда» списком без чекбокса argus не отметил бы — приводим к «- [ ] …» и говорим
    text, n = checklist_done_when(T, "\n\n".join(x.strip() for x in parts))
    if n:
        print(f"pantheon task {sub}: пунктов «Готово, когда» без чекбокса — {n}, записаны как «- [ ] …»: argus "
              "отмечает и autoclose закрывает только такие", file=sys.stderr)
    return text, None


def task_new_error(T, opt, body_text):
    """Отказ `task new` по тексту и вопросу или None — до записи. Закрытой сразу (--status done) задача с неотмеченными
    пунктами «Готово, когда» не создаётся: то же правило, что у `task set status=done` (metis-0543 Д2)."""
    full = T.is_full_question({"question": opt("--question"), "why": opt("--why"), "options": opt("--option", True)})
    if opt("--why") is not None and not opt("--why").strip():  # metis-0511: из пробелов — не причина
        return "--why пустой или из одних пробелов — назовите причину вопроса; ничего не записано"
    if body_text is None and opt("--question") and not full:
        # metis-0402, argus a: без текста суть карточки вопроса — в её полях, поэтому они должны быть полными
        return ("вопрос без текста задачи — нужны --why и не меньше двух --option (или текст --text/--body/--body-file); "
                "ничего не записано")
    if body_text is None and not opt("--question"):
        return ("нужен текст задачи — --text, --body или --body-file <путь> (цель и «готово, когда»); "
                "задача без описания не создаётся (вопрос владельцу — с --question, --why и вариантами)")
    left = [x for done, x in T.done_criteria(T.escape_desc(body_text)) if not done] + opt("--done-when", True)
    left = [x for x in left if x.strip() and not T._is_stub(x)]
    if opt("--status") == "done" and left:
        return (f"--status done, а пунктов «{T.DONE_WHEN}» неотмечено: {len(left)} — отметьте их в тексте (- [x]) или "
                "заведите задачу открытой и закройте: pantheon task set <id> status=done --force \"причина\"; "
                "ничего не записано")
    return None


def _read_or_empty(p):
    try:
        with open(p, encoding="utf-8") as fh:
            return fh.read()
    except (OSError, UnicodeDecodeError):
        return ""


def task_new_notify(T, tid, direction, title, text):
    """Уведомление координатору направления (metis-0402 в): файл в directions/<направление>/inbox/ — входящие он
    разбирает при старте и по ним его будит передача задания. Тот же канал, что находки. Сбой записи не отменяет
    задачу: строка в stderr и тревога."""
    if direction == "inbox" or os.environ.get("PANTHEON_SESSION") == direction:  # свою задачу координатор знает
        return
    ib = os.path.join(P.PANTHEON, "directions", direction, "inbox")
    fname = f"{P.stamp()[:10]}-{P.stamp()[11:13]}{P.stamp()[14:16]}-task-{tid}.md"
    # без переменных роли — «агент»: «владелец» подписывает только owner-log, а не тот, кто вызвал команду (argus b)
    who = os.environ.get("PANTHEON_SESSION") or os.environ.get("PANTHEON_ROLE") or "агент"
    try:
        os.makedirs(ib, exist_ok=True)
        P.write_atomic(os.path.join(ib, fname),
                     f"# Новая задача {tid}: {' '.join(title.split())[:120]}\n\nОт: {who}\n\n"
                     f"{T.NOTICE_MARK} задача уже заведена (`pantheon task show {tid}`), заводить её заново не нужно. "
                     f"Возьми её в работу и перенеси этот файл в `inbox/done/`.\n")
    except OSError as e:
        print(f"предупреждение · уведомление координатору {direction} не записано: {e.strerror or e}", file=sys.stderr)
        P.alert(f"новая задача {tid} ({direction}): уведомление в inbox не записано — {e.strerror or e}", "task-new")


OVERLAP_GH_TIMEOUT = 30  # секунд на репозиторий: `task set status=doing` не должен висеть на сети
OVERLAP_BUDGET = 60  # секунд на все репозитории вместе: медленный gh не умножается на их число (metis-0676)
# свежий кэш планового прохода — основной источник открытых PR (metis-1333, К1): в песочнице окна Связка закрыта,
# и gh там без входа (401). Старше часа или с ошибкой по репозиторию — сначала gh, как у outside before_test
OVERLAP_CACHE_FRESH = 3600


def _merge_repos(direction):
    """Репозитории направления из [merge_repos] policy.toml (как у автозакрытия) → (список, ошибка или None)."""
    p = os.path.join(P.HOME, ".claude", "pantheon", "policy.toml")
    try:
        with open(p, "rb") as fh:
            pol = P.tomllib.load(fh)
    except FileNotFoundError:
        return [], f"нет {p} — репозитории направления неизвестны, открытые PR не проверены"
    except (OSError, ValueError) as e:
        return [], f"{p} не читается ({type(e).__name__}) — открытые PR не проверены"
    repos = (pol.get("merge_repos") or {}).get(direction) if isinstance(pol.get("merge_repos"), dict) else None
    repos = [r for r in repos if isinstance(r, str) and r.strip()] if isinstance(repos, list) else []
    T = P.tasks_mod()
    ok = [r for r in repos if T.overlap_name_ok(r, T.OVERLAP_REPO_RE)]
    if len(ok) < len(repos):  # имя не owner/name — в команды и вывод не идёт; само имя не печатаем
        return ok, (f"в [merge_repos] {p} у {direction} отклонено имён не owner/name: {len(repos) - len(ok)} — "
                    "их открытые PR не проверены")
    return repos, None if repos else f"у {direction} нет репозиториев в [merge_repos] {p} — открытые PR не проверены"


def _pr_files(T, raw):
    """Пути файлов PR → (годные, сколько отброшено): путь с управляющим знаком, переводом строки или длиннее
    T.OVERLAP_PATH_MAX в вывод не идёт — чужой PR не вставит строки в предупреждение."""
    paths = [f for f in raw if isinstance(f, str)]
    good = [f for f in paths if T.overlap_path_ok(f)]
    return good, len(paths) - len(good)


def _pr_row(A, T, repo, pr, raw_files, branch):
    files, dropped = _pr_files(T, raw_files)
    return {"repo": repo, "number": pr.get("number"), "branch": branch, "files": files, "dropped": dropped,
            "ids": A.find_ids(branch, _body(pr)), "closes": A.closing_ids(branch, _body(pr)),
            "parts": A.part_keys(_body(pr))}


def _body(pr):
    body = pr.get("body")
    return body if isinstance(body, str) else ""


def _one_line(text):
    """Ответ gh об ошибке — в одну строку без управляющих знаков."""
    return " ".join("".join(c if c.isprintable() else " " for c in str(text)).split())[:200]


def _cache_rows(A, T, repo, rows):
    """Строки кэша планового прохода по репозиторию → строки сверки (номер, ветка, файлы, id): чужой текст — по шаблону."""
    out = []
    for r in rows:
        if isinstance(r, dict) and isinstance(r.get("number"), int) and isinstance(r.get("files"), list):
            files, dropped = _pr_files(T, r["files"])
            out.append({"repo": repo, "number": r["number"], "branch": str(r.get("branch") or ""),
                        "files": files, "dropped": dropped,
                        "ids": [i for i in r.get("ids") or [] if isinstance(i, str) and A.ID_RE.fullmatch(i)],
                        "closes": [i for i in r.get("closes") or [] if isinstance(i, str) and A.ID_RE.fullmatch(i)],
                        "parts": [i for i in r.get("parts") or [] if isinstance(i, str)
                                  and (A.ID_RE.fullmatch(i) or re.fullmatch(r"[0-9]{1,9}", i))]})
    return out


def _no_files(rows):
    """Номера PR кэша без списка файлов: «#1, #2» или пусто."""
    return ", ".join(f"#{r.get('number')}" for r in rows if isinstance(r, dict) and not isinstance(r.get("files"), list))


def _cache_ts(x):
    """Время из кэша → секунды или None: не число, не больше нуля или за краем календаря — как нет времени (metis-0676)."""
    if not isinstance(x, (int, float)) or isinstance(x, bool) or not x > 0:
        return None
    try:
        P.datetime.fromtimestamp(x)
    except (OverflowError, ValueError, OSError):
        return None
    return x


def _overlap_shared():
    """Общее на одну сверку: срок всех вызовов gh (until), уже полученные PR по репозиториям (got, metis-0693) и
    разобранный кэш планового прохода; битые поля — пустые."""
    cache = P.read_json(P.path("autoclose-prs.json"), {})
    cache = cache if isinstance(cache, dict) else {}  # кэш не словарь — как нет кэша
    return {"until": time.monotonic() + OVERLAP_BUDGET, "got": {}, "fetched": _cache_ts(cache.get("fetched")),
            **{k: cache[k] if isinstance(cache.get(k), dict) else {} for k in ("open_prs", "errors", "stale")}}


def _gh_prs(A, T, repo, until):
    """Открытые PR репозитория из gh → (строки сверки, None) или (None, почему нет). Ждёт не дольше OVERLAP_GH_TIMEOUT и
    половины остатка до until: gh_json на обрыве сети повторяет вызов. Остатка нет — gh не зовётся."""
    wait = min(OVERLAP_GH_TIMEOUT, (until - time.monotonic()) / 2)
    if wait < 1:
        return None, f"общее время сверки, {OVERLAP_BUDGET} с, вышло"
    env = {k: v for k, v in os.environ.items() if k not in ("GH_REPO", "GH_HOST")}
    data, gerr = A.gh_json(["pr", "list", "-R", repo, "--state", "open", "--limit", str(A.LIMIT), "--json",
                            "number,headRefName,body,files"], env, timeout=wait)
    if gerr or not isinstance(data, list):
        return None, _one_line(gerr or "ответ gh — не список")
    return [_pr_row(A, T, repo, pr, [f.get("path") for f in pr.get("files") or [] if isinstance(f, dict)],
                    str(pr.get("headRefName") or ""))
            for pr in data if isinstance(pr, dict) and isinstance(pr.get("number"), int)], None


def _stale_note(repo, why, shared):
    """gh не ответил: (годен ли прежний кэш, строка об этом)."""
    key, by_hand = repo.lower(), f"проверь вручную: gh pr list -R {repo} --state open --json number,headRefName,files"
    rows, at = shared["open_prs"].get(key), shared["fetched"]
    if not isinstance(rows, list) or at is None:
        return False, f"{repo}: gh не ответил ({why}), кэша планового прохода нет — {by_hand}"
    if key in shared["errors"]:  # metis-0808: строки прежние, время — последнего успеха, не нынешнего прохода
        at = _cache_ts(shared["stale"].get(key, at))
        if at is None:
            return False, f"{repo}: gh не ответил ({why}), в кэше планового прохода данных по репозиторию нет — {by_hand}"
    when, nofiles = P.datetime.fromtimestamp(at).strftime("%d.%m %H:%M"), _no_files(rows)
    return True, (f"{repo}: gh не ответил ({why}) — открытые PR из кэша планового прохода от {when}"
                  + (f"; без списка файлов: {nofiles}" if nofiles else ""))


def _repo_prs(A, T, repo, shared):
    """Открытые PR одного репозитория → (prs, notes): свежий кэш, иначе gh, иначе прежний кэш."""
    key, fetched = repo.lower(), shared["fetched"]
    rows = shared["open_prs"].get(key)
    if (isinstance(rows, list) and fetched is not None and key not in shared["errors"]
            and 0 <= P.now() - fetched <= OVERLAP_CACHE_FRESH):
        nofiles = _no_files(rows)
        return _cache_rows(A, T, repo, rows), (
            [f"{repo}: в кэше планового прохода без списка файлов: {nofiles}"] if nofiles else [])
    prs, why = _gh_prs(A, T, repo, shared["until"])
    if prs is not None:
        return prs, []
    usable, note = _stale_note(repo, why, shared)
    return _cache_rows(A, T, repo, rows) if usable else [], [note]


def overlap_open_prs(direction, shared=None):
    """Открытые PR репозиториев направления с файлами (metis-0665) → (prs, notes). Сначала свежий (до
    OVERLAP_CACHE_FRESH) кэш планового прохода autoclose-prs.json без ошибки по репозиторию (metis-1333: в песочнице
    окна Связка закрыта, gh там без входа); PR кэша без списка файлов — строкой. Кэша нет, он старше или с ошибкой —
    gh; не ответил — прежний кэш и строка, что взят кэш и почему; нет и его — строка «не проверено». Молча PR не
    пропускаются: notes уходят в вывод. На все репозитории — общее время OVERLAP_BUDGET (metis-0676).
    shared (_overlap_shared) — одна сверка на несколько направлений: репозиторий, что уже спрошен, — без второго gh и
    без повтора его notes (metis-0693)."""
    A, T = P.autoclose_mod(), P.tasks_mod()
    repos, err = _merge_repos(direction)
    if not repos:
        return [], [err]
    shared, prs, notes = shared or _overlap_shared(), [], [err] if err else []
    for repo in repos:
        key = repo.lower()
        if key not in shared["got"]:
            shared["got"][key], said = _repo_prs(A, T, repo, shared)
            notes += said
        prs += shared["got"][key]
    return prs, notes


def overlap_lines(T, tid, quiet_clean=False):
    """Строки предупреждения о пересечении задачи tid (metis-0665). quiet_clean — для `task set status=doing`: без
    touches — одна короткая строка-подсказка, а не весь разбор."""
    tasks = T.load_tasks(P.PANTHEON, T.WORK_TYPES)
    head = tasks[tid][1]
    if not head.get("touches"):
        return T.overlap_text(tid, head, [], []) if not quiet_clean else [
            f"у {tid} нет touches — пересечение с соседними задачами и открытыми PR не проверено "
            f"(pantheon task overlap {tid} после touches=…)"]
    prs, notes = overlap_open_prs(head.get("direction"))
    return T.overlap_text(tid, head, T.overlap_tasks(tasks, tid), T.overlap_prs(tid, head, prs), notes)


def _warn_overlap(T, tid):
    """После взятия в работу — предупреждение в stderr; сбой сверки задачу не отменяет."""
    try:
        lines = overlap_lines(T, tid, quiet_clean=True)
    except Exception as e:  # noqa: BLE001 — сверка — подсказка, запись уже сделана
        lines = [f"сверка пересечения не прошла ({type(e).__name__}: {e}) — повтори pantheon task overlap {tid}"]
    for ln in lines:
        print(ln if ln.startswith((" ", "-")) else f"предупреждение · {ln}", file=sys.stderr)


def ready_overlap_lines(T, rows):
    """Для `task ready` (metis-0667): по строке на готовую задачу с touches, чьи области пересекаются с открытым PR →
    "TID: пересечение с PR #N (файлы …)". Нет пересечений — пусто. gh — один раз на репозиторий, даже общий
    у направлений (metis-0693); нет touches ни у кого — не зовётся. Строки «не проверено» (gh не ответил) — тоже один
    раз на репозиторий, «нет policy» — на направление."""
    out, per_dir, shared = [], {}, _overlap_shared()
    for tid, h in rows:
        if not h.get("touches"):
            continue
        d = h.get("direction")
        if d not in per_dir:
            per_dir[d] = overlap_open_prs(d, shared)
            out += [f"не проверено: {n}" for n in per_dir[d][1]]
        for pr, common in T.overlap_prs(tid, h, per_dir[d][0]):
            more = f" и ещё {len(common) - 6}" if len(common) > 6 else ""
            own = f", упоминает {tid}" if pr.get("mentions") else ""
            out.append(f"{tid}: пересечение с PR #{pr.get('number')} (файлы {', '.join(common[:6])}{more}{own}) — "
                       f"до взятия: pantheon task overlap {tid}")
    return out


_COST = None


def cost_mod():
    """lib/taskcost.py — стоимость задачи по транскриптам; времена задачи и цены берёт из учёта (metrics.py)."""
    global _COST
    if _COST is None:
        spec = importlib.util.spec_from_file_location("pantheon_taskcost", os.path.join(P.LIB, "taskcost.py"))
        _COST = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(_COST)
        _COST.M = P.metrics_mod()
    return _COST


def owner_word_mark(T, tid, touched=True):
    """from=«слово владельца» без записи в журнале владельца — пометка (lib/owner_word.py, metis-0515)."""
    if touched:
        spec = importlib.util.spec_from_file_location("pantheon_owner_word", os.path.join(P.LIB, "owner_word.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        mod.mark(P, T, tid)


def session_noted(res, tid, changed=True):
    """(путь, шапка) от task_set|task_claim → они же; статус сменён командой — запись «сессия → задача» (metis-0325)."""
    if changed:
        try:
            ctx = P.metrics_ctx()
            cost_mod().log_session(ctx.state, ctx.home, tid, res[1].get("status"))
        except Exception as e:  # noqa: BLE001 — статус уже записан: сбой учёта команду не роняет
            print(f"предупреждение · запись «сессия → задача» не сделана: {type(e).__name__}: {e}", file=sys.stderr)
    return res


def cost_cmd(T, args):
    """pantheon task cost ID | --week: только чтение."""
    if len(args) != 1 or (args[0].startswith("-") and args[0] != "--week"):
        print("pantheon task cost ID — стоимость задачи; pantheon task cost --week — за 7 дней по направлениям",
              file=sys.stderr)
        return 2
    C, tasks, ctx = cost_mod(), T.load_tasks(P.PANTHEON, T.WORK_TYPES), P.metrics_ctx()
    if args[0] == "--week":
        res = C.week_cost(ctx, tasks, T.load_directions(P.PANTHEON))
        print(C.week_text(res))
        return 1 if res[1] and not res[0] else 0
    if args[0] not in tasks:
        print(f"pantheon task cost: нет задачи {args[0]}", file=sys.stderr)
        return 1
    r = C.task_cost(ctx, tasks, args[0])
    print(C.task_text(args[0], r))
    return 0 if r["sum"].models else 1


def cost_pass(T, limit=600, days=2):
    """Плановый проход учёта: строка стоимости в журнал задач, закрытых за последние days дней, кем бы они ни были закрыты
    (при самом закрытии стоимость не считается: окну транскрипты закрыты, а чтение идёт около минуты). Транскрипты
    читаются один раз на всю пачку. Не успели за limit секунд или расчёт упал — ещё одна попытка следующим проходом,
    всего две (STATE/cost-tried.json: {id: [closed, попыток]}; после расчёта — {id: closed}). Связи нет — строки нет и
    повтора нет, полный подсчёт — pantheon task cost ID."""
    if os.environ.get("PANTHEON_METRICS") == "0":
        return
    C, tasks, ctx = cost_mod(), T.load_tasks(P.PANTHEON, T.WORK_TYPES), P.metrics_ctx()
    edge = time.strftime("%Y-%m-%d", time.localtime(ctx.t - days * 86400))
    closed = {i: str(h["closed"]) for i, (_, h, _) in tasks.items()
              if h.get("status") == "done" and str(h.get("closed") or "") >= edge}
    write, path = P.write_json, P.path("cost-tried.json")
    tried = P.read_json(path, {})
    failed = {i: v[1] for i, v in tried.items() if isinstance(v, list) and v[0] == closed.get(i)}  # расчётов не удалось
    tids = [i for i, d in closed.items()
            if tried.get(i) != d and failed.get(i, 0) < 2 and " — учёт: стоимость: " not in tasks[i][2]]
    if not tids:
        return
    done = {i: [d, failed[i]] if i in failed else d for i, d in closed.items()}
    write(path, {**done, **{i: [closed[i], failed.get(i, 0) + 1] for i in tids}})
    try:
        res = C.task_costs(ctx, tasks, tids, limit)
    except C.TooLate:
        return
    for tid, r in res.items():
        line = C.journal_line(r)
        if line:
            T.task_set(P.PANTHEON, P.card_now(), tid, {}, note=line, actor="учёт", keep_updated=True)
    write(path, {**done, **{i: closed[i] for i in tids}})


def batch_suggest_cmd(T, args, opt):
    """pantheon task batch-suggest [--direction D] [--json] [--apply] (metis-0595): открытые задачи без пачки →
    «в существующую пачку», «новая пачка», «дубли». Без модели и без записи; --apply прикрепляет (parent) только
    предложения «в существующую пачку» с пометкой «уверенно»."""
    bad = [a for i, a in enumerate(args) if a not in ("--json", "--apply", "--direction")
           and not (i and args[i - 1] == "--direction")]
    if bad or (("--direction" in args) and not opt("--direction")):
        print(f"pantheon task batch-suggest: не понял «{' '.join(bad) or '--direction'}» — допустимы "
              "--direction D, --json, --apply", file=sys.stderr)
        return 2
    B = P.batchsuggest_mod()
    tasks = T.load_tasks(P.PANTHEON, T.WORK_TYPES)
    dirs = [opt("--direction")] if opt("--direction") else sorted(
        {h.get("direction") for _, h, _ in tasks.values() if h.get("type") == "task" and h.get("direction")})
    results = [B.suggest(tasks, d) for d in dirs]
    applied, skipped = [], []
    if "--apply" in args:
        for res in results:
            d, s = B.apply(res, tasks, lambda tid, sid: T.task_attach(P.PANTHEON, P.card_now(), tid, sid, only_loose=True))
            applied += d
            skipped += s
    if "--json" in args:
        print(json.dumps({"results": results, "applied": applied, "skipped": skipped}, ensure_ascii=False, indent=1))
    else:
        print("\n\n".join(B.render(r) for r in results if r["open_loose"] or r["joins"] or r["groups"]) or "открытых задач без пачки нет")
        if "--apply" in args:
            print(f"\nприкреплено: {len(applied)}" + "".join(f"\n  {x}" for x in applied)
                  + "".join(f"\n  пропущено · {x}" for x in skipped))
    failed = B.write_failures(skipped)
    if failed:  # сбой записи — не «пропущено»: код 1 и строка в stderr (metis-1006)
        print(f"pantheon task batch-suggest: сбой записи у {len(failed)} — {failed[0]}", file=sys.stderr)
        return 1
    return 0


def no_parent_hint(T, tid, direction, mode=None):
    """Подсказка после `task new` без --parent (metis-0940, слово владельца 06.11: задачи — по пачкам): лучшая пачка из
    batch-suggest и готовая команда, иначе «без пачки: …». mode — значение --mode при создании: решённый режим в
    команду не повторяется (metis-0960). Сбой подсказки задачу не ломает — пустая строка."""
    try:
        B = P.batchsuggest_mod()
        j = B.best_join(B.suggest(T.load_tasks(P.PANTHEON, T.WORK_TYPES), direction), tid)
    except Exception:  # noqa: BLE001 — подсказка не должна ронять создание
        j = None
    if not j:
        return "без пачки: положите в пачку (pantheon task batch-suggest)"
    tail = "" if T.mode_decided({"mode": mode}) else ' mode=single mode_why="почему одна задача"'
    return (f"без пачки: кандидат {j['story']} «{j['story_title']}» ({j['score']}; {', '.join(j['reasons'])}) — "
            f"pantheon task set {tid} parent={j['story']}{tail}")


def goal_line(T, tid, head, tasks):
    """Строка цели окна по задаче (metis-0725, metis-0738): «<id>: снята с цели окна — почему» или «<id>: остаётся в
    цели окна — почему» по хранилищу на эту минуту. Окно — PANTHEON_SESSION (имя сессии роли, его ставит окно запуска):
    задачу, которую ведёт другая сессия (owner — не окно и не его команда, watch.owner_elsewhere), цель окна не держит.
    Флага окна нет нарочно: строку о своей цели сессия печатает только про себя."""
    window = (os.environ.get("PANTHEON_SESSION") or "").strip()
    out, why = T.goal_state(head, tasks, window, P.watch_mod().owner_elsewhere if window else None)
    return f"{tid}: {T.GOAL_OUT if out else T.GOAL_IN} — {why}"


READ_SUBS = {"show", "goal", "ready", "overlap", "failures", "cost"}  # подкоманды без записи: отпечаток карточек не нужен


def _cards_fp(T):
    """Отпечаток файлов задач (размер и время правки): по нему task_cmd узнаёт, что карточки изменились."""
    out = []
    for p in sorted(T.task_files(P.PANTHEON)):
        try:
            s = os.stat(p)
            out.append((p, s.st_size, s.st_mtime_ns))
        except OSError:
            out.append((p, None, None))
    return out


def task_cmd(rest):
    """pantheon task … Карточки изменились (любая подкоманда с записью) — копия Obsidian и доска сразу, без
    отдельной команды (P.refresh_kick, metis-0868 п. 4)."""
    T = P.tasks_mod()
    if not rest or rest[0] in READ_SUBS:
        return _task_cmd(rest)
    before = _cards_fp(T)
    try:  # task run — проход заметок чужих окон (lib/tasknote.py, metis-1187)
        return P.task_note_run() if rest == ["run"] else _task_cmd(rest)
    except PermissionError as e:  # claim, split, attach… задачи чужого направления из окна роли (metis-1187)
        why = ("окно роли пишет только папку задач своего направления, в чужую карточку — только `pantheon task set "
               "<id> --note`" if os.environ.get("PANTHEON_TMP") else "нет прав на запись — проверьте права папки задач")
        print(f"pantheon task: запись не разрешена ({e.filename or e}) — {why}. Остановлено на этой карточке: она не "
              "тронута, запись карточек до неё (attach к чужой пачке) осталась", file=sys.stderr)
        return 1
    finally:
        if _cards_fp(T) != before:
            P.refresh_kick()


def _task_cmd(rest):
    T = P.tasks_mod()
    if not rest:
        print("pantheon task new|set|show|goal|ready|claim|overlap|cost — справка: pantheon help", file=sys.stderr)
        return 2
    sub, args = rest[0], rest[1:]

    def opt(name, many=False):
        vals = [v for a, v in flag_pairs(args, TASK_VALUE_FLAGS.get(sub, TASK_OTHER_VALUE_FLAGS)) if a == name and v is not None]
        return vals if many else (vals[-1] if vals else None)

    try:
        if sub == "new":
            err = task_flag_error("new", args, TASK_NEW_VALUE_FLAGS, TASK_NEW_BOOL_FLAGS)
            if err:
                print(err, file=sys.stderr)
                return 2
            body_text, err = task_body_arg("new", opt, T)
            if err:
                print(err, file=sys.stderr)
                return 2
            err = task_new_error(T, opt, body_text)
            if err:
                print(f"pantheon task new: {err}", file=sys.stderr)
                return 2
            if body_text is not None and opt("--question") and not T.is_full_question(
                    {"question": opt("--question"), "why": opt("--why"), "options": opt("--option", True)}):
                print("предупреждение · вопрос владельцу без --why или без двух непустых --option: карточка выйдет "
                      "неполной (writing.part — суть, причина и варианты всегда)", file=sys.stderr)
            fields = {"status": opt("--status"), "priority": int(opt("--priority")) if opt("--priority") else None,
                      "due": opt("--due"), "next": opt("--next"), "owner": opt("--owner"),
                      "release": opt("--release") or opt("--wave"), "batch": opt("--batch"),
                      "mode": opt("--mode"), "mode_why": opt("--mode-why"), "touches": opt("--touches", True) or None,
                      "night": opt("--night"), "estimate": opt("--estimate"), "actual": opt("--actual"),
                      "acceptance": opt("--acceptance"),
                      "waiting_on": opt("--waiting-on"), "question": opt("--question"), "why": opt("--why"),
                      "recommend": opt("--recommend"), "if_no_answer": opt("--if-no-answer"),
                      "options": opt("--option", True) or None, "depends_on": opt("--depends-on", True) or None,
                      "risky": True if ("--risky", None) in flag_pairs(args, TASK_NEW_VALUE_FLAGS) else None, "executor": opt("--executor"), "parent": opt("--parent"),
                      "from": opt("--from"), "source": opt("--source"), "goal_metric": opt("--goal-metric")}
            if not opt("--direction") or not opt("--title"):
                print("pantheon task new: нужны --direction и --title", file=sys.stderr)
                return 2
            if opt("--direction") == "inbox":
                print("pantheon task new: входящие создаёт только доска владельца; Зевс заводит задачу сразу в направлении",
                      file=sys.stderr)
                return 2
            if (opt("--type") or "task") not in T.WORK_TYPES:
                print(f"pantheon task new: --type {opt('--type')} — только {' или '.join(T.WORK_TYPES)}", file=sys.stderr)
                return 2
            tid, p = T.task_new(P.PANTHEON, P.card_now(), opt("--direction"), opt("--title"), project=opt("--project"),
                                text=body_text, kind=opt("--type") or "task", done_when=opt("--done-when", True) or None,
                                need_story_criteria=True, **fields)
            print(f"{tid} {os.path.relpath(p, P.PANTHEON)}")
            task_new_notify(T, tid, opt("--direction"), opt("--title"), body_text)
            owner_word_mark(T, tid)
            for w in T.option_warns(fields):
                print(f"предупреждение · {w}", file=sys.stderr)
            if (not opt("--parent") and not opt("--batch") and (opt("--type") or "task") != "story"
                    and body_text is not None):  # --batch — старое поле пачки (metis-0505), parent с ним не ставят
                print(no_parent_hint(T, tid, opt("--direction"), opt("--mode")), file=sys.stderr)
        elif sub == "set" and args:
            tid, changes, note, i, seen, force = args[0], {}, None, 1, set(), None
            night_flags = TASK_SET_FIELD_FLAGS  # ночной цикл: флаги как у --due
            j = 1  # повтор одиночного флага — отказ до чтения --body-file и до записи; шаг — как в разборе ниже
            while j < len(args):
                if args[j] in TASK_SET_VALUE_FLAGS | set(night_flags) and j + 1 < len(args):
                    err = task_repeat_error("set", args[j], seen)
                    if err:
                        print(err, file=sys.stderr)
                        return 2
                    j += 2
                else:
                    j += 1
            new_body, err = task_body_arg("set", opt, T)
            if err:
                print(err, file=sys.stderr)
                return 2
            if new_body is None and (opt("--body") is not None or opt("--body-file") is not None):
                print("pantheon task set: --body/--body-file пусты — текст не заменён; ничего не записано", file=sys.stderr)
                return 2
            while i < len(args):
                if args[i] in ("--body", "--body-file") and i + 1 < len(args):  # тело уже взято task_body_arg
                    i += 2
                    continue
                if args[i] == "--note" and i + 1 < len(args):
                    note, i = args[i + 1], i + 2
                    continue
                if args[i] == "--force" and i + 1 < len(args):  # причина закрытия с неотмеченными пунктами (metis-0503)
                    force, i = args[i + 1], i + 2
                    continue
                if args[i] == "--option" and i + 1 < len(args):  # варианты с запятыми и кавычками (metis-0037)
                    changes["options"] = (changes.get("options") or []) + [args[i + 1]]  # и после options= (argus)
                    i += 2
                    continue
                if args[i].startswith("--") and not (args[i] in night_flags and i + 1 < len(args)):
                    # metis-0402: неизвестный флаг или флаг без значения — отказ с его именем, не «поле=значение»
                    known, name = {"--note", "--option", "--body", "--body-file", "--force", *night_flags}, args[i].split("=", 1)[0]
                    print("pantheon task set: " + (f"у флага {args[i]} нет значения" if args[i] in known
                          else f"пишите «{name} значение» через пробел, не «{args[i][:40]}»" if name in known
                          else f"неизвестный флаг {name}") + " — ничего не записано", file=sys.stderr)
                    return 2
                if args[i] in night_flags and i + 1 < len(args):
                    k, v, eq, step = night_flags[args[i]], args[i + 1], "=", 2
                else:
                    k, eq, v = args[i].partition("=")
                    k = T.LEGACY_KEYS.get(k, k)
                    step = 1
                if not eq:
                    print(f"pantheon task set: «{args[i]}» — нужно поле=значение", file=sys.stderr)
                    return 2
                if k in T.OWNER_ONLY_FIELDS:
                    print(f"pantheon task set: поле {k} ставит только доска владельца", file=sys.stderr)
                    return 2
                if k == "options" and v not in ("", "null"):
                    print("pantheon task set: варианты — повторяемым --option \"…\" (в тексте бывают запятые); "
                          "options= только чтобы очистить", file=sys.stderr)
                    return 2
                kind = T.FIELDS.get(k, ("str",))[0]
                changes[k] = None if v in ("", "null") else int(v) if kind == "int" else (v == "true") if kind == "bool" else \
                    [x.strip() for x in v.split(",") if x.strip()] if kind == "list" else v
                i += step
            if note and T.note_stamp(note)[1]:  # metis-0868 п. 5: время записи ставит код, а не агент
                print(f"предупреждение · время «{T.note_stamp(note)[1]}» в начале --note не записано: время строки "
                      "журнала ставит pantheon (часы системы)", file=sys.stderr)
            park = None  # решение владельца 14.12: стоянка — строкой в день, не в карточку
            if note and P.night_mod().park_note(tid, note, write=False):
                park, note = note, None
            if park is None or changes or new_body is not None:
                try:
                    p, head = session_noted(T.task_set(P.PANTHEON, P.card_now(), tid, changes, note=note, body=new_body,
                                                       force=force), tid, "status" in changes)
                except PermissionError as e:  # папка чужого направления из окна роли — только заметка, заявкой (metis-1187)
                    return P.task_note_foreign(T, tid, changes, note, new_body, force, e)
            if park:  # журнал — только после удачной правки остальных полей: отказ task_set строки не оставляет
                P.night_mod().park_note(tid, park)
                print(f"{tid}: заметка о красной зоне в карточку не записана — строка «очередь стоит» одна в день на "
                      "направление в alerts.md (журнал)")
                if not changes and new_body is None:
                    return 0
            print(f"{tid}: {head.get('status')} · {os.path.relpath(p, P.PANTHEON)}")
            owner_word_mark(T, tid, "from" in changes)
            if "owner" in changes and (os.environ.get("PANTHEON_SESSION") or "").strip():
                # metis-0725: owner сменили из окна — строка цели по нему (передал другой сессии — «снята», взял — «остаётся»)
                print(goal_line(T, tid, head, T.load_tasks(P.PANTHEON, T.WORK_TYPES)))
            elif head.get("status") == "waiting":  # metis-0714: строка для проверяющей модели цели окна (WAITING_GOAL)
                print(f"{tid}: {T.GOAL_OUT} — ждёт " + ("ответа владельца на вопрос" if head.get("waiting_on") == "human"
                                                       else f"задачу {head.get('waiting_on')}")
                      if T.goal_released(head, T.load_tasks(P.PANTHEON, T.WORK_TYPES))
                      else f"{tid}: {T.GOAL_IN} — «ждёт» снимает задачу с цели, только если waiting_on=human с question "
                           f"или waiting_on=<id другой задачи>, которая есть, не done/dropped и, если сама ждёт, "
                           f"снята с цели")
            if {"status", "waiting_on", "question"} & set(changes):  # metis-0714 (argus-280b): «снята» у ждущих её — отменить
                for did, blk, st in T.goal_held_dependents(tid, T.load_tasks(P.PANTHEON, T.WORK_TYPES)):
                    print(f"{did}: {T.GOAL_IN} — блокер {blk} {st}" + ("" if blk == tid else f", цепочка до {tid}"))
            if changes.get("status") == "doing" and head.get("status") == "doing":
                _warn_overlap(T, tid)
            if changes.get("status") in ("done", "dropped"):
                P.metrics_on_close(T, tid)
            for w in T.option_warns({"options": changes.get("options")}):
                print(f"предупреждение · {w}", file=sys.stderr)
        elif sub == "show" and args:
            tasks = T.load_tasks(P.PANTHEON, T.WORK_TYPES)
            if args[0] not in tasks:
                print(f"нет задачи {args[0]}", file=sys.stderr)
                return 1
            if tasks[args[0]][1].get("goal_metric"):
                print(f"Цель (было → стало): {tasks[args[0]][1]['goal_metric']}\n")
            print(open(tasks[args[0]][0], encoding="utf-8").read())
            if tasks[args[0]][1].get("type") == "story":
                print("## Состав пачки\n\n" + T.story_text(args[0], tasks) + "\n")
            words = T.owner_words(P.path("owner-log", "board.jsonl"), args[0])
            print("## Слова владельца (журнал владельца — только это подтверждает его решение)\n")
            for w in words or [{"time": "—", "kind": "нет записей"}]:
                print(f"- {w.get('time', '')[:16].replace('T', ' ')} · {w.get('kind')} · "
                      f"{w.get('dst') or w.get('answer') or w.get('text') or w.get('title') or ''}")
        elif sub == "goal":
            # metis-0725, metis-0738: строка цели окна по задачам на эту минуту — блокер мог закрыть другой, owner сменить Зевс
            if not args or any(a.startswith("-") for a in args):
                print("pantheon task goal ID [ID …] — строка цели окна по каждой задаче", file=sys.stderr)
                return 2
            tasks, rc = T.load_tasks(P.PANTHEON, T.WORK_TYPES), 0
            for tid in args:
                if tid not in tasks:
                    print(f"pantheon task goal: нет задачи {tid}", file=sys.stderr)
                    rc = 1
                    continue
                print(goal_line(T, tid, tasks[tid][1], tasks))
            return rc
        elif sub == "split" and args and not args[0].startswith("--"):
            err = task_flag_error("split", args[1:], TASK_SPLIT_VALUE_FLAGS)
            if err:
                print(err, file=sys.stderr)
                return 2
            tid0 = args[0]
            args = args[1:]
            if not opt("--title"):
                print("pantheon task split: нужен --title — название остатка; ничего не записано", file=sys.stderr)
                return 2
            tid, p = T.task_split(P.PANTHEON, P.card_now(), tid0, opt("--title"), done_when=opt("--done-when", True) or None,
                                  text=opt("--text"), mode=opt("--mode"), mode_why=opt("--mode-why"))
            print(f"{tid} {os.path.relpath(p, P.PANTHEON)} (остаток {tid0})")
            task_new_notify(T, tid, T.read(p)[0].get("direction"), opt("--title"), opt("--text"))
        elif sub == "attach" and len(args) == 2:
            old = T.task_attach(P.PANTHEON, P.card_now(), args[0], args[1])
            print(f"{args[0]} → пачка {args[1]}" + (f" (была в {old})" if old else ""))
        elif sub == "migrate-batches":
            if any(a != "--dry-run" for a in args):
                print(f"pantheon task migrate-batches: не понял «{' '.join(args)}» — допустим только --dry-run", file=sys.stderr)
                return 2
            dry = "--dry-run" in args
            plan = T.migrate_batches(P.PANTHEON, P.card_now(), dry_run=dry)
            print("\n".join(plan) if plan else "переносить нечего")
            if dry and plan:
                print("(--dry-run: ничего не записано)")
        elif sub == "migrate-mode":
            if any(a != "--dry-run" for a in args):
                print(f"pantheon task migrate-mode: не понял «{' '.join(args)}» — допустим только --dry-run", file=sys.stderr)
                return 2
            dry = "--dry-run" in args
            plan, failed = T.migrate_modes(P.PANTHEON, P.card_now(), dry_run=dry)
            print("\n".join(plan) if plan else "переносить нечего")
            if dry and plan:
                print("(--dry-run: ничего не записано)")
            if failed:
                print(f"pantheon task migrate-mode: не записано {failed} — строки «не записано» выше", file=sys.stderr)
                return 1
        elif sub == "migrate-project":
            if any(a != "--write" for a in args):
                print(f"pantheon task migrate-project: не понял «{' '.join(args)}» — допустим только --write", file=sys.stderr)
                return 2
            dirs = T.load_directions(P.PANTHEON)
            if dirs is None:
                print("pantheon task migrate-project: нет читаемого directions.toml", file=sys.stderr)
                return 1
            plan, failed = T.migrate_projects(P.PANTHEON, P.card_now(), dirs, dry_run="--write" not in args)
            print("\n".join(plan) if plan else "переносить нечего")
            if plan and "--write" not in args:
                print(f"(сухой прогон: {len(plan)} карточек, ничего не записано; запись — с --write)")
            if failed:
                print(f"не перенесено: {failed}", file=sys.stderr)
                return 1
        elif sub == "detach" and len(args) == 1:
            sid = T.task_detach(P.PANTHEON, P.card_now(), args[0])
            print(f"{args[0]}: откреплена от пачки {sid}")
        elif sub == "ready":
            rows = T.ready(P.PANTHEON, P.now(), opt("--direction"), opt("--owner"))
            for tid, h in rows:
                print(f"{tid}\t{T.PRIORITY.get(h.get('priority', 2), '')}\t{h.get('due') or '—'}\t{h.get('title')}")
            try:  # сверка — подсказка в stderr: список задач и код выхода она не меняет
                warns = ready_overlap_lines(T, rows)  # пачек (story) в rows нет: T.ready берёт только type: task
            except Exception as e:  # noqa: BLE001
                warns = [f"не проверено: сверка с открытыми PR не прошла ({type(e).__name__}: {e})"]
            for ln in warns:
                print(f"предупреждение · {ln}", file=sys.stderr)
        elif sub == "claim" and args and opt("--by"):
            p, head = session_noted(T.task_claim(P.PANTHEON, P.card_now(), args[0], opt("--by"),
                                                 float(opt("--hours") or 1)), args[0])
            print(f"{args[0]}: взята {opt('--by')} до {head.get('claimed_until')}")
            if head.get("status") == "doing":
                _warn_overlap(T, args[0])
        elif sub == "overlap" and len(args) == 1 and not args[0].startswith("--"):
            tasks = T.load_tasks(P.PANTHEON, T.WORK_TYPES)
            if args[0] not in tasks or tasks[args[0]][1].get("type", "task") != "task":
                print(f"pantheon task overlap: нет задачи {args[0]}", file=sys.stderr)
                return 1
            lines = overlap_lines(T, args[0])
            print("\n".join(lines) if lines else f"{args[0]}: пересечений с живыми задачами направления и открытыми PR нет")
        elif sub == "failures":  # metis-0859: сводка классов провалов из журналов задач
            days = int(opt("--days") or 7)
            res = T.failure_counts(T.load_tasks(P.PANTHEON, T.WORK_TYPES), P.now(), days)
            print(f"Провалы за {days} дн. по классам (строки «провал: <класс> — …» в журналах):")
            for c, ids in res.items():
                print(f"  {c}: {len(ids)}" + (f" ({', '.join(sorted(set(ids)))})" if ids else ""))
        elif sub == "cost":
            return cost_cmd(T, args)
        elif sub == "batch-suggest":
            return batch_suggest_cmd(T, args, opt)
        else:
            print(f"pantheon task: не понял «{' '.join(rest)}»", file=sys.stderr)
            return 2
    except ValueError as e:
        print(f"pantheon task: {e}", file=sys.stderr)
        return 1
    return 0
