"""Пантеон: pantheon review — записи для шлюза слияния guard (P1-4, guard 0.5.4): test, accept, reject, talos,
begin, miss, sample, status, report (metis-0602: отчёт прежнего argus из его транскрипта), delta (metis-0784: какой
нужен круг argus — дельта от прошлого проверенного head или полный — и готов ли head). accept — только на head с
записью тестов шлюза (где есть FULL_TESTS — не ruff, metis-1676) или зелёным CI (review_ready, metis-0669): иначе код 1, и хук guard «принять» не пишет.

Вынесено из pantheon.py (metis-0586) без изменения поведения. P — модуль pantheon: его ставит загрузчик
pantheon._attach до выполнения этого файла, имена из __all__ становятся именами pantheon (P.review_cmd и т. д.).
"""
import glob
import json
import os
import re
import shlex
import subprocess
import sys
from datetime import datetime

__all__ = [
    "REVIEW_SHA", "REVIEW_REPO", "REVIEW_PR", "REVIEW_USAGE", "_review_verdict", "_review_git", "_review_state",
    "review_tally", "REVIEW_PENDING_TTL", "_review_pending_path", "_record_epoch", "review_pending", "review_cmd",
    "REVIEW_AGENT", "REVIEW_HEAD", "review_find_transcripts", "review_last_report", "NODE_MODULES_LINK", "tree_clean",
    "CRITERIA", "CRITERIA_FMT", "CRITERIA_STUB", "review_criteria_ticks", "review_ready", "review_delta",
    "review_criteria_probes", "review_rounds", "review_loop", "REVIEW_LOOP_ROUND", "REVIEW_LOOP_AGE",
]


# --- review: записи для шлюза слияния guard (P1-4, guard 0.5.4) -------------------------------------------------
# Сама команда ничего не пишет: журнал STATE/merge-gate/records.jsonl пишет хук guard на PostToolUse по успешной
# простой команде `pantheon review …` и по agent_type сессии (accept, reject — argus, talos — talos). Поэтому
# запись нельзя сделать текстом команды от чужой роли, а сама команда только проверяет условия и формат.
REVIEW_SHA = re.compile(r"[0-9a-f]{40}")
REVIEW_REPO = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
REVIEW_PR = re.compile(r"[1-9][0-9]{0,8}")
REVIEW_USAGE = ("pantheon review test -- <команда…> (запись делает хук guard только на эту простую команду не в "
                "фоне: без cd, &&, |, перенаправлений) | accept <owner/repo> <PR> <SHA 40 знаков> --opened \"<что "
                "открыл>\" --ran \"<что запустил>\" --unchecked \"<что не проверял>\" | reject <owner/repo> <PR> <SHA> "
                "[те же флаги] (у accept и reject ещё --criteria \"<id>#<N> <хеш> да|нет|проба <опора>\" на пункт «Готово, "
                "когда»; у accept — на каждый неотмеченный пункт задач из Closes и пунктов «пункт N <id>» тела PR) | talos <owner/repo> <PR> <SHA> | begin <owner/repo> <PR> <SHA> | miss "
                "<owner/repo>#<PR> --by <argus> --text \"…\" | sample | criteria <id задачи>… | status [<owner/repo> <PR>] "
                "| report <owner/repo> <PR> <agent8>[/<сессия8>] [--out ПУТЬ] | delta <owner/repo> <PR> (из клона: "
                "дельта-круг или полный, готов ли head к argus)")
# Правило засчитывания вердиктов (REVIEW_CHECKLIST, OPUS_RAN, RAN_MODEL, review_accept_full, review_accept_counts,
# review_records) — в lib/review_rules.py, ядре защит (metis-0858): здесь только P.<имя>, копии правила нет.

# metis-1193: и задачи не из Closes, если тело PR называет пункт «пункт N <id>» (autoclose.tick_named).
# metis-1004: вердикт argus по пункту «Готово, когда» задачи из Closes — `--criteria "<id>#<N> <хеш> да|нет|проба <опора>"`
# у accept и reject, флаг на пункт (разбор — tasks.parse_criterion). Хеш — tasks.criterion_hash текста пункта: правка
# пункта после приёмки его меняет. Хук guard кладёт значения в запись полем "criteria", autoclose при слиянии PR
# отмечает пункты с «да» из засчитанных «принять» на head слияния (criteria_accepted). Готовые строки с хешами —
# `pantheon review criteria <id>`; в них опора — заглушка CRITERIA_STUB, её надо заменить.
# metis-1260: три отметки — «да» (проверено, опора — файл:строка или тест), «нет» (не выполнено: только в «вернуть»),
# «проба» (проверяется вживую после выпуска, опора — что проверить). У «принять» отметка нужна каждому неотмеченному
# пункту задач из Closes и пунктов «пункт N <id>» тела PR (criteria_required): нет хоть одной — код 1, записи нет
# (_accept_unmarked); то же сверяет `pantheon merge request` по записям на head (review_criteria_gap). При слиянии
# «да» и «проба» отмечают пункт (criteria_accepted), «проба» ещё даёт задачу-пробу (criteria_probes, autoclose).
# Правило отметок (criteria_accepted, criteria_probes, criteria_required, criteria_unmarked, review_criteria_gap) — в
# lib/review_rules.py, ядре защит: его зовёт шлюз merge.py (test_core_deps); здесь только P.<имя>.
CRITERIA = "criteria"
CRITERIA_FMT = '"<id задачи>#<номер пункта> <хеш 12 знаков> да|нет|проба <опора: файл:строка, тест; у пробы — что проверить вживую>"'
CRITERIA_STUB = "ОПОРА"


def _review_criteria_problem(sub, items):
    """Значения --criteria у accept|reject (metis-1004) → текст ошибки или None. Каждое — в формате CRITERIA_FMT, без
    повторов пункта; задача есть, пункт N в её «Готово, когда» есть и не заглушка, хеш — от его нынешнего текста;
    опора — не заглушка «ОПОРА»; у «проба» опора — что проверить вживую (без неё — отказ, metis-1260). У accept «нет» —
    ошибка (пункт не выполнен — это «вернуть»). Отметку на каждом пункте задач PR сверяет не эта функция, а
    _accept_unmarked. Команда с кодом не 0 записи не даёт (хук пишет только успешную)."""
    T = P.tasks_mod()
    tasks = T.load_tasks(P.PANTHEON, T.WORK_TYPES)
    seen = {}
    for v in items:
        got = T.parse_criterion(v)
        bits = v.split() if isinstance(v, str) else []
        if not got and len(bits) == 3 and bits[2] == T.CRITERION_PROBE:
            return (f"--{CRITERIA} {bits[0]}: «{T.CRITERION_PROBE}» без опоры — допиши, что проверить вживую после "
                    "выпуска (команда, страница, что увидеть)")
        if not got:
            return f"--{CRITERIA} «{v[:80]}» не в формате {CRITERIA_FMT}"
        tid, n, h, verdict, basis = got
        if basis == CRITERIA_STUB:
            what = "что проверить вживую после выпуска" if verdict == T.CRITERION_PROBE else "файл:строка или тест"
            return f"--{CRITERIA} {tid}#{n}: вместо «{CRITERIA_STUB}» — опора: {what}"
        if n in seen.get(tid, ()):
            return f"--{CRITERIA} {tid}#{n} указан дважды"
        if sub == "accept" and verdict == "нет":
            return (f"--{CRITERIA} {tid}#{n} «нет» в «принять»: пункт не выполнен — это «вернуть». Запиши `pantheon "
                    f"review reject …` с теми же --{CRITERIA}")
        if tid not in tasks:
            return f"--{CRITERIA} {tid}#{n}: задачи {tid} нет (или её шапка не проходит проверку)"
        crit = T.done_criteria(tasks[tid][2])
        if not 1 <= n <= len(crit) or T._is_stub(crit[n - 1][1]):
            return f"--{CRITERIA} {tid}#{n}: в «Готово, когда» задачи {tid} нет пункта {n} (пунктов {len(crit)})"
        if T.criterion_hash(crit[n - 1][1]) != h:
            return (f"--{CRITERIA} {tid}#{n}: хеш {h} не от нынешнего текста пункта — пункт изменён или номер не тот; "
                    f"строки с хешами — `pantheon review criteria {tid}`")
        seen.setdefault(tid, set()).add(n)
    return None


def review_criteria_cmd(ids):
    """pantheon review criteria <id>… (metis-1004): пункты «Готово, когда» задач с номером, отметкой и готовой строкой
    --criteria с хешем; argus меняет «да» на «нет», если пункт не выполнен, или на «проба», если его проверить можно
    только вживую после выпуска, и «ОПОРА» — на файл:строка или тест (у «проба» — что проверить)."""
    T = P.tasks_mod()
    if not ids or any(not T.ID_RE.fullmatch(i) for i in ids):
        print("pantheon review criteria <id задачи>…", file=sys.stderr)
        return 2
    tasks = T.load_tasks(P.PANTHEON, T.WORK_TYPES)
    for tid in ids:
        if tid not in tasks:
            print(f"pantheon review criteria: задачи {tid} нет (или её шапка не проходит проверку)", file=sys.stderr)
            return 1
        items = [(i, ok, x) for i, (ok, x) in enumerate(T.done_criteria(tasks[tid][2]), 1) if not T._is_stub(x)]
        if not items:
            print(f"{tid}: пунктов «Готово, когда» нет — --{CRITERIA} не нужен")
        for i, ok, x in items:
            print(f"{tid}#{i} [{'x' if ok else ' '}] {x}")
            print(f'  --{CRITERIA} "{tid}#{i} {T.criterion_hash(x)} да {CRITERIA_STUB}"')
    return 0


def review_criteria_ticks(repo, row, fn=None):
    """Для autoclose (metis-1004): строка кэша слитого PR (number, head, base, core) → criteria_accepted по журналу
    шлюза. Нет head в строке (кэш до metis-1004) — пусто; нет core — как ядро (строже); нет
    mergedAt — без отметок с прошлых head (metis-1263)."""
    n, head = row.get("number"), str(row.get("head") or "").lower()
    if not isinstance(n, int) or isinstance(n, bool) or not REVIEW_SHA.fullmatch(head):
        return {}
    return (fn or P.criteria_accepted)(P.review_records(repo, n), n, head, row.get("base"),
                                       row.get("core") is not False, P.merge_mod(),
                                       P.same_code_heads(repo, n, head, row.get("base"), row.get("mergedAt")))


def review_criteria_probes(repo, row):
    """Для autoclose (metis-1260): строка кэша слитого PR → criteria_probes, по тем же правилам, что review_criteria_ticks."""
    return review_criteria_ticks(repo, row, P.criteria_probes)


def _accept_unmarked(repo, pr, crit, M):
    """metis-1260: «принять» без отметки на каждом пункте задач PR (criteria_required) → причина или None. crit —
    значения --criteria этой команды (формат уже проверен). Тело и ветку PR даёт gh; нет задач с неотмеченными
    пунктами — gh не зовём. Сбой gh — причина: без тела не узнать, какие пункты нужны. M — модуль merge (gh)."""
    loaded = P.criteria_tasks()
    T = loaded[0]
    if not any(T.unchecked_numbers(h, b) for _, h, b in loaded[1].values()
               if h.get("type") == "task" and h.get("status") not in ("done", "dropped")):
        return None
    why = ""
    try:
        # M.gh_run: при сбое TLS (x509 в песочнице окна) — повторы с паузой (metis-1273)
        r = M.gh_run(["pr", "view", str(pr), "-R", repo, "--json", "body,headRefName"])
        view = json.loads(r.stdout) if r.returncode == 0 else None
        why = "" if r.returncode == 0 else f" ({M.gh_why(r)})"
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        view, why = None, f" ({type(e).__name__})"
    if not isinstance(view, dict):
        return (f"gh pr view не дал тело PR{why} — не проверить, у всех ли пунктов «Готово, когда» есть отметка; "
                "повтори")
    have = {}
    for got in filter(None, map(T.parse_criterion, crit)):
        if got[3] in T.CRITERION_OK:
            have.setdefault(got[0], {})[got[1]] = got[2]
    # направления — тем же criteria_dirs, что у merge request (metis-1266: одно приведение регистра ключей policy.toml)
    need = P.criteria_required(repo, view.get("headRefName") or "", view.get("body") or "", P.criteria_dirs(repo, M),
                               loaded)
    miss = P.criteria_unmarked(need, have)
    return miss and (f"пункты «Готово, когда» без отметки: {miss}. Дай --{CRITERIA} да|проба на каждый (строки — "
                     f"`pantheon review criteria <id>`) или «вернуть» с «нет»")


def _review_verdict(sub, args):
    """accept|reject|talos: → (позиционные [repo, PR, SHA], перечень {поле: значение}, None) или (…, текст ошибки)."""
    flags = sub in ("accept", "reject")
    fmt = f"pantheon review {sub} <owner/repo> <номер PR> <SHA 40 знаков>" + (
        ' --opened "<что открыл>" --ran "<что запустил>" --unchecked "<что не проверял>"' if sub == "accept"
        else " [--opened … --ran … --unchecked …]" if flags else "")
    pos, checklist, i, names = [], {}, 0, P.REVIEW_CHECKLIST
    while i < len(args):
        a = args[i]
        if flags and a.startswith("--") and len(a) > 2:
            name, eq, val = a[2:].partition("=")
            if name not in names and name != CRITERIA:
                return pos, {}, f"неизвестный флаг --{name}. Формат: {fmt}"
            if name in checklist and name != CRITERIA:
                return pos, {}, f"--{name} указан дважды. Формат: {fmt}"
            if not eq:
                if i + 1 >= len(args):
                    return pos, {}, f"у --{name} нет значения. Формат: {fmt}"
                i += 1
                val = args[i]
            if val.strip().startswith("--"):  # `--opened --ran …`: имя флага — не значение
                return pos, {}, f"значение --{name} начинается с «--»: похоже, пропущено значение. Формат: {fmt}"
            if name == CRITERIA:  # metis-1004: по флагу на пункт, как в merge_gate.verdict_parse
                if not val.strip():
                    return pos, {}, f"--{CRITERIA} пустой. Формат пункта: {CRITERIA_FMT}"
                checklist.setdefault(CRITERIA, []).append(val.strip())
            else:
                checklist[name] = val.strip()
        else:
            pos.append(a)
        i += 1
    if len(pos) != 3 or not REVIEW_REPO.fullmatch(pos[0]) or not REVIEW_PR.fullmatch(pos[1]) \
            or not REVIEW_SHA.fullmatch(pos[2].lower()):
        return pos, {}, f"аргументы не в формате {fmt} (SHA — полный: gh pr view N --json headRefOid)"
    if sub == "accept":
        missing = [f"--{k}" for k in names if not checklist.get(k)]
        if missing:
            return pos, {}, (f"«принять» без перечня проверенного (Б6): нет или пусто {', '.join(missing)}. Формат: "
                             f"{fmt}. Шлюз слияния guard пускает только «принять», где сказано, что открыто, что "
                             "запущено и чего не проверял")
    return pos, {k: v for k, v in checklist.items() if v}, None


# как outside.GIT_SAFE (импорт из outside дал бы цикл): git окна с закрытой Связкой идёт мимо песочницы (metis-1279),
# значит конфиг и объекты репозитория не должны запускать код (fsmonitor, hooks) и подменять объекты (replace).
REVIEW_GIT_SAFE = ("--no-replace-objects", "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null", "-c",
                   "protocol.allow=never", "-c", "submodule.recurse=false")


def _review_git(*args):
    """Вывод git в текущей папке (без переменных GIT_*, с REVIEW_GIT_SAFE); None — не репозиторий или сбой."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    try:
        r = subprocess.run(["git", *REVIEW_GIT_SAFE, *args], capture_output=True, text=True, timeout=30,
                           env=env)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout if r.returncode == 0 else None


# Ссылка node_modules, которую разработчик кладёт в worktree для pnpm (metis-0721): в корне и в apps/*, packages/*.
NODE_MODULES_LINK = re.compile(r"\?\? (?:(?:apps|packages)/[^/]+/)?node_modules")


def tree_clean(status, top, ok_prefix=()):
    """Дерево чистое по выводу `git status --porcelain` (общая для outside и review test, metis-0721). Строки с
    ok_prefix не грязь. Неотслеживаемая СИМЛИНК node_modules в корне top и в apps/*, packages/* — тоже не грязь:
    папка node_modules, файл с этим именем, ссылка глубже и ссылка с другим именем — грязь, как любая правка."""
    if status is None:
        return False
    for ln in status.splitlines():
        if not ln.strip() or ln.startswith(tuple(ok_prefix)):
            continue
        if NODE_MODULES_LINK.fullmatch(ln) and top and os.path.islink(os.path.join(top, ln[3:])):
            continue
        return False
    return True


def _review_state():
    """(HEAD, дерево чистое) текущей папки; HEAD None — не git или коммитов нет."""
    head = (_review_git("rev-parse", "HEAD") or "").strip().lower()
    status = _review_git("status", "--porcelain")
    top = (_review_git("rev-parse", "--show-toplevel") or "").strip()
    return (head if REVIEW_SHA.fullmatch(head) else None), tree_clean(status, top)


REVIEW_AGENT = re.compile(r"([0-9a-f]{4,64})(?:/([0-9a-f]{4,64}))?", re.I)  # agent8[/сессия8], как в `review status`


def review_find_transcripts(agent, session):
    """Файлы субагента ~/.claude/projects/*/<сессия>/subagents/[*/[*/]]agent-<agent>.jsonl (путь шлюза guard:
    agent_models) по полным agent_id и сессии из журнала шлюза. Транскрипт прежнего argus переживает /clear, а
    SendMessage к нему уже нет (No transcript found) — отчёт читается из файла (metis-0602). Симлинки отбрасываются."""
    base = glob.escape(os.path.join(P.HOME, ".claude", "projects"))
    out = set()
    for sub in ((), ("*",), ("*", "*")):
        out.update(glob.glob(os.path.join(base, "*", glob.escape(session), "subagents", *sub,
                                          f"agent-{glob.escape(agent)}.jsonl")))
    return sorted(p for p in out if os.path.isfile(p) and not os.path.islink(p))


REVIEW_HEAD = re.compile(r"Head:\s*\**\s*([0-9a-f]{40})", re.I)


def review_last_report(path):
    """Итоговый отчёт субагента: input.message последнего блока tool_use *Handback; блока нет — последний длинный
    text (от 400 знаков). None — отчёта в транскрипте нет."""
    handback, texts = None, None
    try:
        fh = open(path, encoding="utf-8", errors="replace")
    except OSError:
        return None
    with fh:
        for line in fh:
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            msg = rec.get("message") if isinstance(rec, dict) else None
            blocks = msg.get("content") if isinstance(msg, dict) and rec.get("type") == "assistant" else None
            for b in blocks if isinstance(blocks, list) else []:
                if not isinstance(b, dict):
                    continue
                inp = b.get("input")
                if b.get("type") == "tool_use" and "Handback" in str(b.get("name")) and isinstance(inp, dict) \
                        and isinstance(inp.get("message"), str):
                    handback = inp["message"]
                elif b.get("type") == "text" and isinstance(b.get("text"), str) and len(b["text"]) >= 400:
                    texts = b["text"]
    return handback if handback is not None else texts


def _review_out_ok(out):
    """--out только под $TMPDIR (realpath) или /private/tmp: команду зовут роли, и писать им куда попало незачем."""
    roots = {os.path.realpath("/private/tmp")}
    if os.environ.get("TMPDIR"):
        roots.add(os.path.realpath(os.environ["TMPDIR"]))
    parent = os.path.realpath(os.path.dirname(os.path.abspath(out)))
    return any(parent == r or parent.startswith(r + os.sep) for r in roots)


def review_report(args):
    """pantheon review report <owner/repo> <PR> <agent8>[/<сессия8>] [--out ПУТЬ] (metis-0602)."""
    usage = "pantheon review report <owner/repo> <номер PR> <agent_id 8 знаков>[/<сессия 8 знаков>] [--out ПУТЬ]"
    out, pos, i = None, [], 0
    while i < len(args):
        if args[i] == "--out" or args[i].startswith("--out="):
            if out is not None:
                print(f"pantheon review report: --out указан дважды. Формат: {usage}", file=sys.stderr)
                return 2
            if args[i] == "--out":
                i += 1
                out = args[i] if i < len(args) else ""
            else:
                out = args[i][6:]
            if not out or out.startswith("--"):
                print(f"pantheon review report: у --out нет пути. Формат: {usage}", file=sys.stderr)
                return 2
        else:
            pos.append(args[i])
        i += 1
    m = REVIEW_AGENT.fullmatch(pos[2]) if len(pos) == 3 else None
    if not m or not REVIEW_REPO.fullmatch(pos[0]) or not REVIEW_PR.fullmatch(pos[1]):
        print(f"pantheon review report: аргументы не в формате {usage}", file=sys.stderr)
        return 2
    repo, pr, agent, session = pos[0], pos[1], m.group(1).lower(), (m.group(2) or "").lower()
    if out is not None and not _review_out_ok(out):
        print(f"pantheon review report: --out — только под $TMPDIR или /private/tmp, не {out}", file=sys.stderr)
        return 2
    # пара и последний head — из журнала шлюза: только argus, вынесший вердикт на этот PR, и только его последний head
    last, pairs = None, set()
    for r in P.review_records(repo, int(pr)):
        by = r.get("by") if isinstance(r.get("by"), dict) else {}
        a, ss = str(by.get("agent_id") or "").lower(), str(by.get("session_id") or "").lower()
        if (r.get("pr") == int(pr) and r.get("kind") in ("accept", "reject") and by.get("agent_type") == "argus"
                and a.startswith(agent) and ss.startswith(session) and isinstance(r.get("sha"), str)):
            pairs.add((a, ss))
            last = (a, ss, r["sha"].lower())
    if len(pairs) != 1:
        print(f"pantheon review report: в журнале {repo}#{pr} " + ("нет вердикта argus с такой парой" if not pairs else
              "под пару подходит несколько argus — укажи длиннее agent_id и сессию") + f" (`pantheon review status "
              f"{repo} {pr}`); отчёта нет — новый argus идёт полным кругом", file=sys.stderr)
        return 1
    files = review_find_transcripts(last[0], last[1])
    if len(files) != 1:
        print(f"pantheon review report: транскрипт agent-{last[0]}.jsonl сессии {last[1][:8]} "
              + ("не найден в ~/.claude/projects" if not files else "найден несколько раз:\n" + "\n".join(files))
              + "; отчёта нет — новый argus идёт полным кругом", file=sys.stderr)
        return 1
    text = review_last_report(files[0])
    if text is None:
        print(f"pantheon review report: в {files[0]} нет итогового отчёта (блок *Handback с полем message или длинный "
              "text) — новый argus идёт полным кругом", file=sys.stderr)
        return 1
    hm = REVIEW_HEAD.search(text)
    if not hm or hm.group(1).lower() != last[2]:
        print(f"pantheon review report: «Head:» отчёта ({hm.group(1)[:12] if hm else 'нет'}) не равен head последнего "
              f"вердикта этого argus в журнале ({last[2][:12]}) — отчёт не тот; новый argus идёт полным кругом",
              file=sys.stderr)
        return 1
    if out is None:
        print(text)
        return 0
    try:
        fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    except OSError as e:
        print(f"pantheon review report: в {out} записать нельзя: {e.strerror or e} (файл уже есть — возьми новое имя)",
              file=sys.stderr)
        return 1
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(text if text.endswith("\n") else text + "\n")
    print(f"pantheon review report: отчёт {repo}#{pr} от {agent} из {files[0]} записан в {out}")
    return 0


def tally_base(recs, pr):
    """base PR для итога `review status` без gh: base последней записи вердикта PR с полем base (metis-0965) или None."""
    got = [r.get("base") for r in recs if r.get("kind") in ("accept", "reject") and r.get("pr") == pr
           and isinstance(r.get("base"), str) and r["base"]]
    return got[-1] if got else None


def review_tally(recs, pr, opus_only=False, base=None, light=False):
    """Итог argus по head PR (metis-0393): {sha: (принять, вернуть)} по последнему вердикту каждого рецензента.
    Рецензент — пара (session_id, agent_id), как у шлюза слияния guard: «вернуть» снимает только «принять» того же
    вызова. По итогу прошлого head лид и argus решают, допустим ли узкий повтор, — не по отчётам и словам лида.
    «Принять» без полного перечня не в счёт: «вернуть» того же рецензента оно не снимает. Модель не смотрим — вне
    ядра шлюз guard считает «принять» на любой модели (simplify п. 9, 27.10); opus_only=True — как для PR ядра:
    ещё и на Opus (по --ran и по моделям транскрипта argus, P.review_accept_counts). Как в шлюзах (Д6 долга #388):
    «принять» на другой base PR, чем base (base_counts, metis-0965; base None — неизвестна, не в счёт), и с полем
    «вернули», которое называет рецензента без «вернуть» на PR (returned_lie, metis-0497), не в счёт. light=True — как
    для лёгкого PR ядра (metis-1065): ещё и effort high по транскрипту argus (light_accept шлюза владельца)."""
    rules, counts = P.merge_mod(), P.review_accept_counts

    def ok(r):
        if light:
            return counts(r) and rules.light_accept(r)
        return counts(r) if opus_only else P.review_accept_full(r)
    verdicts = [r for r in recs if r.get("kind") in ("accept", "reject") and r.get("pr") == pr
                and isinstance(r.get("by"), dict) and r["by"].get("agent_type") == "argus"
                and isinstance(r.get("sha"), str)]
    last = {r["sha"].lower(): {} for r in verdicts}  # head с вердиктами — в итоге и тогда, когда ни один не в счёт
    verdicts = [r for r in verdicts if r["kind"] == "reject" or ok(r) and rules.base_counts(r, {"baseRefName": base})]
    verdicts = [r for r in verdicts if not (r["kind"] == "accept" and rules.returned_lie(r, verdicts))]
    for r in verdicts:
        by = r["by"]
        last.setdefault(r["sha"].lower(), {})[(by.get("session_id") or "", by.get("agent_id") or "")] = r["kind"]
    return {sha: (sum(k == "accept" for k in v.values()), sum(k == "reject" for k in v.values()))
            for sha, v in last.items()}


def carry_lines(repo, pr):
    """Строки `review status` о записях carry.jsonl шлюза guard на PR (metis-0443): перенос «принять» шлюзом gh pr
    merge и решение о коде head при `pantheon merge request` (его читает шлюз владельца, merge.code_facts)."""
    out, decisions = [], P.review_decisions(repo, pr)
    for d in P.carry_records(repo, pr):
        sha, t = str(d.get("sha") or "")[:12], d.get("time", "?")
        if d.get("kind") == "carry" and isinstance(d.get("from"), list):
            src = ", ".join(str(x.get("sha") or "")[:12] for x in d["from"] if isinstance(x, dict))
            out.append(f"{t}  carry   шлюз guard перенёс «принять» с {src or '?'} на {sha} (тот же код)")
        elif d.get("kind") == "decision" and d in decisions:
            why = d.get("why") if isinstance(d.get("why"), list) else []
            out.append(f"{t}  decision  код {sha} (base {d.get('base')}): тот же — "
                       f"{', '.join(h[:12] for h in d['same']) or 'нет'}; другой — "
                       f"{', '.join(h[:12] for h in d['differs']) or 'нет'}"
                       + (f"; мелкая правка поверх (metis-0784) — {', '.join(str(h)[:12] for h in d['delta'])}"
                          if isinstance(d.get("delta"), list) and d["delta"] else "")
                       + (f"; не сверено: {'; '.join(map(str, why))}" if why else ""))
        elif d.get("kind") == "decision-miss":   # сверка не дошла до git (metis-1181)
            why = d.get("why") if isinstance(d.get("why"), list) else []
            out.append(f"{t}  decision  код {sha or '?'} не сверен: {'; '.join(map(str, why)) or '?'} — повтори "
                       "`pantheon merge request`")
    return out


# --- готовность к кругу argus и дельта-круг (metis-0669, 0784) -----------------------------------------------------
# argus смотрит PR только после зелёного CI или записи тестов шлюза на head (иначе ревью идёт по коду, который ещё
# упадёт). Полный круг — на свежем main (base не впереди head); повторный круг после мелкой правки поверх уже
# проверенного head — только дельта, без rebase: rebase рвёт дельту (прошлый head перестаёт быть предком), и круг
# снова полный. Правила дельты — merge.delta_problem (те же, что у шлюзов guard и владельца).

def _outside_test(base=None):
    """Команда записи тестов для подсказки роли. Узкая (`--affected`, от base, если задан) — только если проверка
    проекта (.pantheon-verify в корне git текущей папки) — run-tests.py: `outside test --affected` гоняет именно его,
    в репозитории без него узкой нет (Д2 argus #420). Иначе — полный набор."""
    top = (_review_git("rev-parse", "--show-toplevel") or "").strip()
    try:
        with open(os.path.join(top, ".pantheon-verify"), encoding="utf-8") as fh:
            runner = "run-tests.py" in fh.read()
    except (OSError, ValueError):
        runner = False
    if not top or not runner:
        return "pantheon outside test --wait 590"
    return "pantheon outside test --affected " + (f"--base {base} " if base else "") + "--wait 590"


def _tests_count(repo, sha, M, recs):
    """Есть ли на sha запись тестов, заменяющая CI и годная базой `--affected --base`: у репозитория со строкой в
    M.FULL_TESTS — полный набор или узкая (`review test -- uvx ruff …` — не тесты, metis-1676), без строки — любая."""
    mine = [r for r in recs if r.get("kind") == "tests" and r.get("sha") == sha]
    if not M.repo_entry(M.FULL_TESTS, repo):
        return bool(mine)
    return any(M.full_tests_record(repo, r) or M.narrow_tests_record(repo, r) for r in mine)


def review_ready(repo, pr, sha, M, recs, view=False):
    """Можно ли argus «принять» head sha PR repo#pr (metis-0669) → None или почему нет: на sha есть запись tests шлюза
    (recs — записи журнала этого репозитория; у репозитория со строкой в M.FULL_TESTS — только полный набор или узкая,
    `review test -- uvx ruff …` тестами не считается, metis-1676; без строки — любая) или CI на head PR зелёный (gh pr view, если view
    не передан). CI судится как в шлюзе слияния (metis-1194): обязательные (M.required_checks) — по запускам Actions
    на head, красная из M.optional_checks — строка предупреждения, идущая необязательная не мешает. Сбой gh, PR на
    другом head, обязательная проверка идёт или красная — причина."""
    if _tests_count(repo, sha, M, recs):
        return None
    mine = any(r.get("kind") == "tests" and r.get("sha") == sha for r in recs)
    lack = ("запись на этом SHA не тестовая (не полный набор шлюза и не узкая `--affected`)" if mine
            else "нет записи тестов шлюза")
    gh = []
    view = M.pr_view(repo, pr, gh) if view is False else view
    if not isinstance(view, dict):
        return (f"на {sha[:12]} {lack}, а gh pr view не ответил{f' ({gh[0]})' if gh else ''} — CI не "
                "проверить")
    head = str(view.get("headRefOid") or "").lower()
    if head != sha:
        return f"у PR head {head[:12] or '?'}, а не {sha[:12]} — ревью на старом коммите"
    required = M.required_checks(repo, view.get("baseRefName"))
    runs = M.ci_runs_fetch(repo, pr, sha, M.ci_fork(view)) if required else None
    state, why, notes = M.ci_state(view.get("statusCheckRollup"), required, runs, M.optional_checks(repo))
    if state == "ok":
        for note in notes:
            print(f"pantheon review: {note} — «принять» она не мешает, как и слиянию")
        return None
    # причина — последней строкой, команда — до неё (metis-1629)
    return (f"argus — только после зелёного CI или записи: `{_outside_test()}` из чистой копии на этом коммите "
            f"(metis-0669). Причина:\nна {sha[:12]} {lack}, а CI не зелёный ({why})")


def _delta_rows(old, new):
    """git diff --numstat old new в текущей папке → [(путь, добавлено, удалено)] (у двоичного — None) или None."""
    out = _review_git("diff", "--numstat", "-z", "--no-renames", "--no-relative", "--ignore-submodules=none",
                      "--no-ext-diff", "--no-textconv", old, new)
    if out is None or out and not out.endswith("\0"):
        return None
    rows = []
    for part in out[:-1].split("\0") if out else []:
        bits = part.split("\t", 2)
        if len(bits) != 3 or not bits[2] or not all(b.isdigit() or b == "-" for b in bits[:2]):
            return None
        rows.append((bits[2], *(int(b) if b.isdigit() else None for b in bits[:2])))
    return rows


def _delta_round(M, repo, head, base_name, verdicts):
    """(прошлый head или None, почему круг полный или None, строк дельты, годится ли дельта тестам, base свежий) для
    дельта-круга: прошлый head — последний с вердиктом argus, кроме head; он — предок head в git текущей папки, дельта
    годится по merge.delta_problem с ядром окна (window_core), тестам — без ядра (только файлы шлюза). Полный круг — на
    свежем base: он не впереди head (gh compare, behind_by 0)."""
    prev = next((r["sha"] for r in reversed(verdicts) if r["sha"] != head), None)
    why = "первый круг" if prev is None else None
    rows = ren = None
    if prev and _review_git("merge-base", "--is-ancestor", prev, head) is None:
        why = (f"прошлый head {prev[:12]} не предок {head[:12]} (rebase или его нет в git папки — pantheon git fetch): дельту не "
               "посчитать")
    elif prev:
        ren = _review_git("diff", "-z", "--name-only", "--diff-filter=R", "-M", "--no-relative",
                          "--ignore-submodules=none", "--no-ext-diff", prev, head)
        ren = "дельту с прошлого head не посчитать" if ren is None else M.DELTA_RENAME if ren else None
        rows = _delta_rows(prev, head)
        why = ren or M.delta_problem(rows, core=M.window_core)
    lines = sum((a or 0) + (d or 0) for _, a, d in rows or [])
    tests_ok = rows is not None and not ren and M.delta_problem(rows) is None
    if why:
        try:
            r = M.gh_run(["api", f"repos/{repo}/compare/{base_name}...{head}", "--jq", ".behind_by"])
            behind = r.stdout.strip() if r.returncode == 0 else ""
        except (OSError, subprocess.SubprocessError):
            behind = ""
        if behind != "0":
            why += (f"; полный круг — на свежем {base_name}: head отстаёт на {behind} коммитов — rebase на свежий "
                    f"{base_name} до круга" if behind.isdigit() else f"; свежесть {base_name} не проверить (gh)")
            return prev, why, lines, tests_ok, False
    return prev, why, lines, tests_ok, True


def _accept_unready(sub, args, crit=()):
    """metis-0669: «принять» — только на head с записью тестов или зелёным CI → причина или None (не accept — None);
    metis-1260: и с отметкой на каждом пункте задач PR (_accept_unmarked, crit — значения --criteria). Код не 0 у
    команды — хук guard «принять» не пишет."""
    if sub != "accept":
        return None
    repo, M = args[0].lower(), P.merge_mod()
    return (review_ready(repo, int(args[1]), args[2].lower(), M, P.review_records(repo))
            or _accept_unmarked(repo, int(args[1]), crit, M))


def review_delta(args):
    """`pantheon review delta <owner/repo> <PR>` из клона репозитория (metis-0784, 0669): какой нужен круг argus на
    нынешнем head PR — дельта от прошлого проверенного head или полный, — какой командой писать тесты и готов ли head к
    argus (запись тестов или зелёный CI, а для полного круга — свежий base). Код 0 — готов, 1 — нет, 2 — формат."""
    if len(args) != 2 or not REVIEW_REPO.fullmatch(args[0]) or not REVIEW_PR.fullmatch(args[1]):
        print("pantheon review delta <owner/repo> <номер PR> — из клона репозитория", file=sys.stderr)
        return 2
    repo, pr, M = args[0].lower(), int(args[1]), P.merge_mod()
    view = M.pr_view(repo, pr)
    head = str((view or {}).get("headRefOid") or "").lower()
    base_name = (view or {}).get("baseRefName")
    if not REVIEW_SHA.fullmatch(head) or not isinstance(base_name, str) or not base_name:
        print(f"pantheon review delta: gh pr view {pr} -R {repo} не дал head и base PR", file=sys.stderr)
        return 1
    recs = P.review_records(repo)
    verdicts = [r for r in recs if r.get("kind") in ("accept", "reject") and r.get("pr") == pr
                and isinstance(r.get("sha"), str) and isinstance(r.get("by"), dict)
                and r["by"].get("agent_type") == "argus"]
    prev, why, lines, tests_ok, fresh = _delta_round(M, repo, head, base_name, verdicts)
    if why:
        print(f"круг: полный на {head[:12]} — {why}")
    else:
        print(f"круг: дельта {prev[:12]}..{head[:12]} ({lines} строк, вне ядра) — argus смотрит только `git diff "
              f"{prev} {head}`; «принять» на {prev[:12]} шлюз владельца переносит, если "
              f"{M.delta_rule(prev[:12], head[:12])} (решение при `pantheon merge request`)")
    has_prev = tests_ok and _tests_count(repo, prev, M, recs)
    cmd = _outside_test(prev if has_prev else None)
    print(f"тесты: из чистой копии на head `{cmd}`"
          + (" (дельта от прошлого head с записью тестов)" if "--base" in cmd else ""))
    latest = {}
    for r in verdicts:
        latest[M._reviewer(r)] = r
    for (sid, aid), r in latest.items():
        if r["kind"] == "reject":
            who = f"{aid[:8]}/{sid[:8]}" if aid else sid[:8]
            print(f"вернул: {who or '—'} на {r['sha'][:12]} — в поручение нового argus: "
                  f"`pantheon review report {repo} {pr} {who}`")
    ready = review_ready(repo, pr, head, M, recs, view)
    if ready or not fresh:
        print(f"pantheon review delta: head {head[:12]} не готов к argus — {ready or why}", file=sys.stderr)
        return 1
    print(f"готов к argus: head {head[:12]}")
    return 0


REVIEW_PENDING_TTL = 2 * 3600  # метка «ревью идёт» устаревает через 2 часа


def _review_pending_path(repo, pr):
    return P.path("review-pending", f"{repo.lower().replace('/', '__')}__{pr}.json")


def _record_epoch(rec):
    try:
        d = datetime.fromisoformat(str(rec.get("time")))
        return d.timestamp()  # без пояса — местное время, как пишет хук guard
    except ValueError:
        return None


def review_pending(repo, pr, recs=None):
    """Метка «ревью идёт» для (repo, PR) или None: нет метки, старше 2 ч, или после неё есть вердикт на этот PR."""
    d = P.read_json(_review_pending_path(repo, pr), None)
    if not isinstance(d, dict) or not isinstance(d.get("t"), (int, float)):
        return None
    if not 0 <= P.now() - d["t"] < REVIEW_PENDING_TTL:
        return None
    for r in P.review_records(repo, int(pr)) if recs is None else recs:
        if r.get("kind") in ("accept", "reject") and (_record_epoch(r) or 0) >= d["t"] - 1 \
                and repo.lower() in [str(x).lower() for x in r.get("repo") or []]:
            return None  # вердикт на тот же sha — ревью кончилось; на другой — head сменился, метка устарела
    return d


# metis-1347 (приём PurpleFlow п. 1, разбор metis-1339): петля ревью видна из кода, а не только по правилу
# merge-rounds.md (круг 3 — «сузить», круг 4 и дальше — только словом владельца). Круг — один проверенный head, как в
# metrics.argus_info: все вердикты на тот же SHA — один круг; итог круга «вернуть», если последний вердикт хоть одного
# argus на нём «вернуть». Новой ступени нет: только тревога лиду и Метиде, шлюз её не читает.
REVIEW_LOOP_ROUND = 3
REVIEW_LOOP_AGE = 3 * 24 * 3600   # с: PR, где последний вердикт старше, не тревожит (давно слитые и брошенные)


def review_rounds(recs):
    """Записи шлюза → {(repo, PR): [(sha, «вернуть»|«принять», epoch последнего вердикта круга)…]} по порядку кругов."""
    per = {}
    for r in recs:
        if r.get("kind") not in ("accept", "reject") or not isinstance(r.get("pr"), int):
            continue
        by = r.get("by") if isinstance(r.get("by"), dict) else {}
        for repo in r.get("repo") or []:
            shas = per.setdefault((str(repo).lower(), r["pr"]), {})
            v = shas.setdefault(str(r.get("sha")), {"argus": {}, "t": None})
            v["argus"][str(by.get("agent_id") or by.get("session_id") or "")] = r["kind"]
            v["t"] = _record_epoch(r)
    return {k: [(sha, "вернуть" if "reject" in v["argus"].values() else "принять", v["t"]) for sha, v in shas.items()]
            for k, shas in per.items()}


def review_loop(t=None):
    """Проверка дежурного (watch): PR, у которого круг REVIEW_LOOP_ROUND и дальше кончился «вернуть», — тревога один
    раз на круг (alert_once по SHA): лиду и Метиде — сузить PR или спросить владельца. Возвращает ключи тревог."""
    t = P.now() if t is None else t
    out = []
    for (repo, pr), rounds in sorted(review_rounds(P.review_records()).items()):
        sha, last, when = rounds[-1]
        if len(rounds) < REVIEW_LOOP_ROUND or last != "вернуть" or when is None or not 0 <= t - when < REVIEW_LOOP_AGE:
            continue
        key = f"review-loop-{repo}#{pr}"
        P.alert_once(key, sha, f"петля ревью {repo}#{pr}: круг {len(rounds)} кончился «вернуть» (head {sha[:8]}, "
                     f"«вернуть» на {sum(k == 'вернуть' for _, k, _ in rounds)} из {len(rounds)} кругов) — лиду и "
                     "Метиде: сузить PR или спросить владельца; круг 4 и дальше — только словом владельца "
                     "(roles/_ref/merge-rounds.md)", "watch")
        out.append(key)
    return out


# metis-0513: запись tests пишет хук guard, когда команда вернулась. Инструмент Bash обрывает вызов на 600 с и хук не видит
# конца: ожидание места heavy (очередь) и сами тесты шли молча до обрыва, записи не было, причина не видна. Бюджет —
# меньше предела: ждать места heavy не дольше бюджета (HEAVY_WAIT_MAX — код 75 без запуска), а команда, не уложившаяся,
# гасится со строкой «для длинного набора — pantheon outside test». PANTHEON_REVIEW_TEST_BUDGET=<с> — свой бюджет
# (0 — без ограничения, как раньше).
REVIEW_TEST_BUDGET = 570


def _review_budget(env):
    try:
        return float(env.get("PANTHEON_REVIEW_TEST_BUDGET", REVIEW_TEST_BUDGET))
    except ValueError:
        return float(REVIEW_TEST_BUDGET)


def _gate_tests_cmd(cmd, M):
    """Команда — полный набор шлюза (merge.FULL_TESTS) или его узкий вариант от outside (`--affected`, `--base <ref>`)."""
    words = list(cmd)
    if "--affected" in words:
        words.remove("--affected")
        if "--base" in words:
            i = words.index("--base")
            del words[i:i + 2]
    line = shlex.join(words)
    # записи по короткому имени (agent-kit) — по ключам таблицы; по хешу owner/name (metis-1116) ключ именем не служит,
    # поэтому ещё remote текущего репозитория (Д1 argus #479)
    names = [n for n in M.FULL_TESTS if not n.startswith("sha256:")]
    try:
        names += P.outside_mod().remotes(os.getcwd())
    except Exception:   # noqa: BLE001 — без git/remote остаются короткие имена
        pass
    return any(M.full_tests_record(name, {"cmd": line}) for name in names)


def _review_test_run(cmd, M=None):
    """Команда `review test -- …` под бюджетом времени → (код, оборвана): 127 — не запустилась, 75 — не уложилась в
    бюджет; оборвана — запись и проверку HEAD после неё делать незачем."""
    env = dict(os.environ)
    # запасной путь «только CI» (metis-1174): heavy не отказывает тестам, только если команда — набор шлюза (полный
    # или узкий); любой другой команде переменная не ставится, и чужая HEAVY_LOCAL_TESTS снимается
    env.pop("HEAVY_LOCAL_TESTS", None)
    if M is not None and _gate_tests_cmd(cmd, M):
        env["HEAVY_LOCAL_TESTS"] = "1"
    budget = _review_budget(env)
    if budget > 0:
        try:
            own = float(env.get("HEAVY_WAIT_MAX") or 0)
        except ValueError:
            own = 0
        env["HEAVY_WAIT_MAX"] = str(int(min(own, budget) if own > 0 else budget))
    try:
        proc = subprocess.Popen(cmd, env=env)
    except OSError as e:
        print(f"pantheon review test: команда не запустилась: {e}", file=sys.stderr)
        return 127, True
    try:
        return proc.wait(timeout=budget if budget > 0 else None), False
    except subprocess.TimeoutExpired:
        proc.terminate()  # heavy и run-tests получают TERM и гасят дерево
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        print(f"pantheon review test: команда не уложилась в {int(budget)} с (предел вызова Bash — 600 с, ожидание места "
              "heavy входит в него) — остановлена, записи не будет. Длинный набор — `pantheon outside test --wait 590` "
              "из корня чистой копии", file=sys.stderr)
        return 75, True


# metis-0644: свою форму вызова команда не видит (запись делает хук guard по всей строке Bash) — говорит это всегда
REVIEW_TEST_FORM = ("pantheon review test: форму вызова команда не видит — хук guard пишет запись только на отдельную "
                    "простую команду не в фоне: `pantheon review test -- <команда>`, без `cd … &&`, `;`, `|`, "
                    "перенаправлений и run_in_background, timeout до 600000 мс")


def _review_test_cmd(rest):
    if len(rest) < 3 or rest[1] != "--":
        print(f"pantheon review: {REVIEW_USAGE}", file=sys.stderr)
        return 2
    head, clean = _review_state()
    if head is None:
        print("pantheon review test: папка не репозиторий git или в нём нет коммитов", file=sys.stderr)
        return 2
    if not clean:
        print("pantheon review test: дерево не чистое — закоммить или убери правки: тесты пишутся на коммит, "
              "а не на незакоммиченное", file=sys.stderr)
        return 2
    rc, over = _review_test_run(rest[2:], P.merge_mod())
    if over:
        return rc
    head2, clean2 = _review_state()
    if head2 != head or not clean2:
        print(f"pantheon review test: команда изменила HEAD или дерево (было {head}, стало {head2 or '?'}, "
              f"чистое: {'да' if clean2 else 'нет'}) — запись не делается", file=sys.stderr)
        return 3
    print(head)
    print(f"pantheon review test: код {rc} на {head}" + (" — запись тестов делает хук guard" if rc == 0 else
                                                         " — тесты не прошли, записи не будет"))
    print(REVIEW_TEST_FORM)
    return rc


def review_cmd(rest):
    sub = rest[0] if rest else ""
    if sub == "miss":
        m = re.fullmatch(r"(%s)#(%s)" % (REVIEW_REPO.pattern, REVIEW_PR.pattern), rest[1] if len(rest) > 1 else "")
        opts, i, bad = {}, 2, None
        while i < len(rest) and not bad:
            k = rest[i]
            if k not in ("--by", "--text", "--class") or k in opts or i + 1 >= len(rest) or rest[i + 1].startswith("--"):
                bad = f"лишнее или без значения: {k}"
            else:
                opts[k] = rest[i + 1].strip()
            i += 2
        if not m or bad or not opts.get("--by") or not opts.get("--text"):
            print(f"pantheon review miss: {bad + '. ' if bad else ''}формат: miss <owner/repo>#<PR> --by <argus> --text "
                  "\"<что пропустил>\" [--class защиты|ядро|вне ядра]", file=sys.stderr)
            return 2
        row, why = P.metrics_mod().add_miss(P.metrics_ctx(), m.group(1), int(m.group(2)), opts["--by"][:80],
                                          opts["--text"][:1000], opts.get("--class"))
        if why:
            print(f"pantheon review miss: {why}", file=sys.stderr)
            return 2
        print(f"pantheon review miss: {row['repo']}#{row['pr']} — пропуск argus записан (класс {row['class']}, "
              f"argus принявших: {row['argus']}); завести задачу «пропуск из PR #{row['pr']}», класс — строкой в "
              "agent-memory/argus")
        return 0
    if sub == "sample":
        res = P.metrics_mod().sample_pick(P.metrics_ctx())
        print(f"выборка недели {res['week']}: потолок {res['budget']} запуск(ов); узкий режим — дифф и тесты, "
              "модель и усилие как у argus вне ядра (medium)")
        if not res["targets"]:
            print(res["why"])
        for g in res["targets"]:
            print("  " + (" + ".join(f"{r}#{n}" for r, n in g)) + (" — суммарный дифф области" if len(g) > 1 else ""))
        return 0
    if sub == "begin":
        args, _, why = _review_verdict("talos", rest[1:])  # тот же разбор: repo, PR, SHA без флагов
        if why:
            print(f"pantheon review begin: {why.replace('review talos', 'review begin')}", file=sys.stderr)
            return 2
        repo, pr, sha = args[0].lower(), args[1], args[2].lower()
        who = " ".join((os.environ.get("PANTHEON_SESSION") or os.environ.get("PANTHEON_ROLE") or "").split())[:40]
        P.write_json(_review_pending_path(repo, pr), {"repo": repo, "pr": int(pr), "sha": sha, "t": P.now(),
                                                    "time": P.stamp(), "by": who or None})
        print(f"pantheon review begin: ревью {repo}#{pr} @ {sha[:8]} помечено «идёт» (не вердикт и не согласие; "
              f"шлюз метку не читает)")
        return 0
    if sub == "test":
        return _review_test_cmd(rest)
    if sub in ("accept", "reject", "talos"):
        args, checklist, why = _review_verdict(sub, rest[1:])
        crit = checklist.pop(CRITERIA, [])
        why = why or (_review_criteria_problem(sub, crit) if crit else None)
        if why:
            print(f"pantheon review {sub}: {why}", file=sys.stderr)
            return 2
        why = _accept_unready(sub, args, crit)
        if why:
            print(f"pantheon review accept: не записано — {why}", file=sys.stderr)
            return 1
        who = "argus" if sub != "talos" else "talos"
        print(f"pantheon review {sub}: {args[0].lower()}#{args[1]} @ {args[2].lower()} — записано хуком guard, "
              f"если роль подходит ({who})")
        for k, v in checklist.items():
            print(f"  {P.REVIEW_CHECKLIST[k]}: {v}")
        for v in crit:
            print(f"  пункт: {v}")
        return 0
    if sub in ("criteria", "delta", "report"):
        return {"criteria": review_criteria_cmd, "delta": review_delta, "report": review_report}[sub](rest[1:])
    if sub == "status":
        args = rest[1:]
        if args and (len(args) != 2 or not REVIEW_REPO.fullmatch(args[0]) or not REVIEW_PR.fullmatch(args[1])):
            print("pantheon review status [<owner/repo> <номер PR>]", file=sys.stderr)
            return 2
        recs = P.review_records(args[0] if args else None, int(args[1]) if args else None)
        pend = []
        if args:
            pend = [review_pending(args[0], args[1])]
        else:
            for f in sorted(glob.glob(P.path("review-pending", "*.json"))):
                d = P.read_json(f, None)
                if isinstance(d, dict) and d.get("repo") and d.get("pr"):
                    pend.append(review_pending(d["repo"], d["pr"]))
        for d in (x for x in pend if x):
            print(f"ревью идёт с {P.stamp(d['t'])[11:]} ({d['repo']}#{d['pr']}, head {str(d['sha'])[:8]}"
                  + (f", {d['by']}" if d.get("by") else "") + ") — второго argus не звать")
        if not recs:
            print("pantheon review status: записей нет")
        # строки про Opus — только там, где бывает ядро: репозиторий metis-pantheon в [merge_repos] или неизвестный
        # (строже); у репозитория продукта шлюз считает «принять» на любой модели, и эти строки только путают
        dirs = P.criteria_dirs(args[0], P.merge_mod()) if args else None
        core_repo = not dirs or "metis-pantheon" in dirs
        for r in recs:
            by = r.get("by") if isinstance(r.get("by"), dict) else {}
            pr = f"#{r['pr']}" if r.get("pr") else ""
            who = by.get("agent_type") or "—"
            if r.get("kind") in ("accept", "reject"):
                who += f" {str(by.get('agent_id') or '—')[:8]}/{str(by.get('session_id') or '—')[:8]}"
            print(f"{r.get('time', '?')}  {r.get('kind', '?'):<6}  {','.join(map(str, r['repo']))}{pr}  "
                  f"{str(r.get('sha', ''))[:12]}  {who}")
            if r.get("kind") == "tests" and r.get("rerun_of"):
                nf = len(r["files"]) if isinstance(r.get("files"), list) else 0
                print(f"    дозапуск от {r['rerun_of']}, файлов {nf}")
            cl = r.get("checklist") if isinstance(r.get("checklist"), dict) else {}
            if r.get("kind") == "accept" and not all(isinstance(cl.get(k), str) and cl[k].strip()
                                                     for k in P.REVIEW_CHECKLIST):
                print("    без перечня проверенного (Б6) — шлюз слияния такое «принять» не пускает")
            elif r.get("kind") == "accept" and not core_repo:
                pass
            elif r.get("kind") == "accept" and not P.OPUS_RAN.match(cl["ran"]):
                print("    не на Opus (--ran без «модель: claude-opus» в начале) — для PR ядра не в счёт; вне ядра "
                      "шлюз его считает")
            elif r.get("kind") == "accept" and r.get("models") == []:  # metis-0413: транскрипт найден, моделей нет
                print("    транскрипт argus найден, но моделей в нём нет — для PR ядра не в счёт; вне ядра шлюз его "
                      "считает")
            elif r.get("kind") == "accept" and "models" not in r and r.get("models_note") \
                    and (r.get("by") if isinstance(r.get("by"), dict) else {}).get("agent_id"):
                print("    транскрипт субагента argus не найден — модель не подтвердить: для PR ядра не в счёт "
                      "(metis-0489); вне ядра шлюз его считает")
            elif r.get("kind") == "accept" and not P.review_accept_counts(r):
                print("    не на Opus по транскрипту argus (поле models не сходится с --ran) — для PR ядра не в счёт; "
                      "вне ядра шлюз его считает")
            for k, label in P.REVIEW_CHECKLIST.items():
                if isinstance(cl.get(k), str) and cl[k].strip():
                    print(f"    {label}: {cl[k]}")
            for v in r.get("criteria") if isinstance(r.get("criteria"), list) else []:
                print(f"    пункт: {v}")
        if args:
            base = tally_base(recs, int(args[1]))
            # metis-0443: что шлюз guard решил о коде head — переносы «принять» и решения при `merge request`
            for line in carry_lines(args[0], int(args[1])):
                print(line)
            if any(r.get("kind") in ("accept", "reject") for r in recs):
                print(f"base PR для итога — {base or 'неизвестна (нет записи вердикта с base)'}: по последней записи "
                      "вердикта, gh не спрашиваем; «принять» на другой base или с полем «вернули» без «вернуть» на "
                      "PR не в счёт, как в шлюзе")
            strict = review_tally(recs, int(args[1]), opus_only=True, base=base)
            light = review_tally(recs, int(args[1]), base=base, light=True)
            for sha, (acc, rej) in review_tally(recs, int(args[1]), base=base).items():
                print(f"итог на {sha[:12]}: принять {acc}, вернуть {rej} — последний вердикт каждого argus")
                if core_repo and strict.get(sha, (0, 0)) != (acc, rej):   # для PR ядра — только «принять» на Opus
                    print(f"  для PR ядра (в счёт только «принять» на Opus): принять {strict.get(sha, (0, 0))[0]}, "
                          f"вернуть {strict.get(sha, (0, 0))[1]}")
                if core_repo and strict.get(sha, (0, 0))[0] == 1:   # metis-1065: одно «принять» — хватит ли его
                    print(f"  PR ядра: нужно 2 «принять» на Opus, лёгкому (шлюз по файлам PR: только добавленные "
                          f"строки тестов и README*.md, drafts/*.md) — 1 на Opus с effort high, таких "
                          f"{light.get(sha, (0, 0))[0]}")
        return 0
    print(f"pantheon review: {REVIEW_USAGE}", file=sys.stderr)
    return 2
