"""Пантеон: пачка — одна ветка и один PR (metis-0757, решение владельца 03.11 [zeus-fast-2d]).

`pantheon batch start <story>` — ветка batch/<story> от origin/main и worktree .claude/worktrees/batch-<story> в
репозитории текущей папки — общей командой `pantheon worktree add` (metis-1226). fetch без сети — предупреждение и
имеющийся origin/main; в песочнице окна — подсказка `pantheon worktree add …` и повтор start, который запомнит ветку. `pantheon batch pr <story>` — один PR этой ветки в main (уже открыт — обновляет его тело).
Closes в теле — только задачам пачки, чей номер коммиты ветки от origin/main называют явно (branch_ids): имя влитой
ветки, «<id>: …» в начале или «(<id>)» в конце заголовка коммита, «Closes <id>» и «часть <id>» в сообщении; простое
упоминание номера не в счёт (metis-0761): по Closes плановый проход (lib/autoclose.py) ставит задаче review при открытом PR и done при слиянии, и
недоделанная задача не должна закрыться вместе с пачкой. Остальные открытые — списком «не вошли», без Closes.
Задача с неотмеченным пунктом «Готово, когда» или заглушкой (metis-0767) тоже без Closes: слитый PR оставил бы её в
review, а не в done; в stderr — «<id>: неотмечено N», строка тела «Не целиком, остаются открытыми».
`pantheon batch pr` идёт мимо песочницы окна (excludedCommands, BATCH_PR_OUT в pantheon.py, metis-1333): в окне
Связка закрыта, и gh там без входа. Поэтому git зовётся через git_window (gitout.py): папка git настоящая, репозиторий
своего направления, в конфиге нет ключей, которыми git исполнил бы код, url origin — только github.com; без хуков и
GIT_* окна; репозиторий origin — из [merge_repos] policy.toml своего направления. gh зовётся через pr_out.py
(metis-1334): `gh pr list` — gh_read, create и edit — pr_write с проверками `pantheon pr` (репозиторий — только origin
своей папки, ветка не базовая, окно без личного); окружение без GH_*, GIT_* окна и XDG_CONFIG_HOME и постоянный PATH
(GH_PATH в pr_out.py), а не PATH окна. Форму строки в окне проверяет guard (правило batch-pr-cmd).
Шлюз guard проверяет PR пачки как любой другой: с metis-1050 годится и узкая запись тестов (--affected), полный набор идёт ночью на main.
Карточка пачки помнит ветку и PR (поля branch и pr, tasks.FIELDS): start пишет branch, pr — branch и pr
(«владелец/репозиторий#N» по ссылке, которую печатает gh). По ним карточка пачки и board-auto показывают PR пачки.
После слияния задачи закрывает плановый проход по Closes; саму пачку (story) он не трогает — её статус идёт по составу
(lib/boardstatus.py).

P — модуль pantheon: его ставит загрузчик pantheon._attach до выполнения этого файла.
"""
import json
import os
import re
import subprocess
import sys

__all__ = ["BATCH_ID", "batch_branch", "batch_body", "branch_ids", "batch_cmd"]

BATCH_ID = re.compile(r"[a-z][a-z0-9-]{0,40}-\d{4}")
BASE = "main"


def batch_branch(sid):
    return "batch/" + sid


def _git(args, cwd):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)


def _story(sid):
    """(карточка пачки, все задачи) или (None, причина)."""
    T = P.tasks_mod()
    tasks = T.load_tasks(P.PANTHEON, T.WORK_TYPES)
    if sid not in tasks or tasks[sid][1].get("type") != "story":
        return None, f"пачки {sid} нет (нужна карточка type: story)"
    if not [x for _, x in T.done_criteria(tasks[sid][2]) if not T._is_stub(x)]:
        return None, (f"у пачки {sid} нет критериев «Готово, когда» (только заглушка или раздела нет) — впиши проверяемые "
                      f"пункты в карточку story (pantheon task set {sid} --body-file …), заглушка пачку не закроет (metis-0766)")
    return tasks, None


ID_IN = re.compile(r"(?<![\w-])[a-z][a-z0-9]{1,11}-\d{3,}(?![\w])")  # номер задачи, как ID_RE в autoclose.py


_IDS = ID_IN.pattern + r"(?:\s*(?:,|и)\s*" + ID_IN.pattern + r")*"
HEAD_IDS = re.compile(r"^(" + _IDS + r")\s*(?::|—|–|\s-\s)")  # «metis-0901: …» в начале заголовка коммита
TAIL_IDS = re.compile(r"\((" + _IDS + r")(?:[,;][^()]*)?\)\.?$")  # «… (metis-0901)», «(metis-0901, ядро)» в конце
MERGED = re.compile(r"Merge (?:remote-tracking )?branch(?:es)? ('.*)")
MERGED_PR = re.compile(r"Merge pull request #\d+ from [^/\s]+/(\S+)")
# «часть <id>» в теле PR autoclose читает как «PR делает часть» и не закрывает НИ ОДНОЙ его задачи (PART_RE): слово
# «часть» в тело не кладём вовсе (ни из заголовка задачи, ни из нашего текста) — с запасом, хоть с metis-1193 без номера
# рядом оно и не в счёт
PART_WORD = re.compile(r"(?<!\w)часть(?!\w)", re.I)


def _subject_ids(subject):
    """Номера из заголовка коммита: имя влитой ветки (не той, в которую вливали), «<id>: …» или «… (<id>)»."""
    pr = MERGED_PR.match(subject)
    if pr:
        return ID_IN.findall(pr.group(1))
    merged = MERGED.match(subject)
    if merged:
        return [i for name in re.findall(r"'([^']+)'", merged.group(1).split(" into ")[0]) for i in ID_IN.findall(name)]
    return [i for m in (HEAD_IDS.search(subject), TAIL_IDS.search(subject)) if m for i in ID_IN.findall(m.group(1))]


def branch_ids(cwd, git=None):
    """(номера задач, которые называют коммиты ветки от origin/main; номера, которые хоть один коммит называет
    «часть <id>» — задача сделана не вся, Closes ей не ставим). Номер берётся только из имени влитой ветки, заголовка
    коммита («<id>: …», «… (<id>)») и явной метки «Closes <id>» или «часть <id>»: «ревью к <id>» или «после <id>»
    чужую задачу не закрывают (metis-0761). None — git не ответил.
    git — run из git_window (проверенный git мимо песочницы); без него — git папки cwd."""
    argv = ["log", "--format=%B%x00", "origin/" + BASE + "..HEAD"]
    r = git(argv) if git else _git(argv, cwd)
    if r.returncode != 0:
        return None
    AC = P.autoclose_mod()  # разбор Closes и «часть» — тот же, что у планового прохода
    done, part = set(), set()
    for msg in filter(None, (m.strip() for m in r.stdout.split("\0"))):
        done.update(_subject_ids(msg.splitlines()[0]), AC.closing_ids("", msg))
        part.update(got.group(0) for got in (AC.ID_RE.search(m.group(0)) for m in AC.PART_RE.finditer(msg)) if got)
    return done | part, part


PR_URL = re.compile(r"github\.com/([A-Za-z0-9][\w.-]{0,99}/[\w.-]{1,100})/pull/(\d{1,6})\b")


def _remember(sid, changes, what):
    """Поля branch/pr карточки пачки. Не записалось — предупреждение, а не провал: ветка и PR уже есть."""
    T = P.tasks_mod()
    try:
        head = T.load_tasks(P.PANTHEON, T.WORK_TYPES)[sid][1]
        changes = {k: v for k, v in changes.items() if head.get(k) != v}
        if changes:
            T.task_set(P.PANTHEON, P.now(), sid, changes, note=what, actor="pantheon batch")
    except (KeyError, ValueError, OSError) as e:
        print(f"pantheon batch: карточка {sid} не обновлена ({', '.join(changes)}): {e}", file=sys.stderr)


def _plain(text):
    return PART_WORD.sub("ч.", text)


def _unclose(text):
    """Глагол закрытия перед номером в тексте тела («исправляет metis-0555» из заголовка задачи) закрыл бы чужую задачу
    (CLOSE_RE autoclose): номер берём в кавычки. По всему тексту разом — глагол в конце заголовка цепляет и номер
    следующей строки списка."""
    close = P.autoclose_mod()._rules.CLOSE_RE
    return close.sub(lambda m: m.group(0)[:m.start(1) - m.start()] + "«" + m.group(1) + "»", text)


def unchecked(tasks, tid):
    """Число неотмеченных пунктов «Готово, когда» карточки; заглушка DONE_WHEN_HINT — тоже неотмечено (разбор —
    T.done_criteria, тот же, по которому autoclose считает «неотмечено N»)."""
    T = P.tasks_mod()
    return sum(1 for done, _ in T.done_criteria(tasks[tid][2]) if not done)


def batch_body(sid, tasks, done_ids, part_ids=()):
    """(заголовок, тело PR пачки): задачи по порядку пачки; Closes — открытым задачам (не story) с номером в коммитах
    ветки (done_ids), кроме названных в коммите «часть <id>» (part_ids) — они «частично»; прочие открытые — «не
    вошли». Ни те, ни другие Closes не получают."""
    T = P.tasks_mod()
    head = tasks[sid][1]
    ids = [i for i in T.story_order(sid, tasks) if tasks[i][1].get("type") != "story"]
    opened = [i for i in ids if tasks[i][1].get("status") not in ("done", "dropped")]
    half = [i for i in opened if i in part_ids]
    left = {i: unchecked(tasks, i) for i in opened if i in done_ids and i not in half}
    left = {i: n for i, n in left.items() if n}
    half += [i for i in opened if i in left]
    shut = [i for i in opened if i in done_ids and i not in half]
    for i, n in left.items():
        print(f"{i}: неотмечено {n} — отметь пункты в карточке или оставь открытой", file=sys.stderr)
    out = [i for i in opened if i not in done_ids and i not in half]
    lines = [f"Пачка {sid}: {_plain(T.one_line(head.get('title')))}", "", "Задачи пачки:"]
    for i in ids:
        h = tasks[i][1]
        mark = "в ветке" if i in shut else "частично" if i in half else "не вошла" if i in out else h.get("status") or "?"
        lines.append(f"- {i} · {mark} · {_plain(T.one_line(h.get('title')))}")
    if not ids:
        lines.append("- (задач нет)")
    if out:
        lines += ["", "Не вошли в ветку (коммиты ветки их явно не называют), после слияния остаются открытыми: " + "; ".join(out)]
    if half:
        lines += ["", "Не целиком, остаются открытыми: " + "; ".join(half)]
    body = _unclose("\n".join(lines))  # наша строка Closes — после: её обезвреживать нельзя
    if shut:
        body += "\n\nCloses " + ", ".join(shut)
    return f"Пачка {sid}: {T.one_line(head.get('title'))}"[:200], body + "\n"


def _root(cwd):
    """Корень основной копии репозитория текущей папки (из worktree — тоже основная) или None."""
    r = _git(["rev-parse", "--path-format=absolute", "--git-common-dir"], cwd)
    if r.returncode != 0 or not r.stdout.strip():
        return None
    return os.path.dirname(r.stdout.strip().rstrip("/"))


def _wt_branch(root, wt):
    """Ветка worktree по пути wt (refs/heads/… без приставки) или None — такой worktree у репозитория нет."""
    r = _git(["worktree", "list", "--porcelain"], root)
    cur = None
    for ln in r.stdout.splitlines() if r.returncode == 0 else []:
        if ln.startswith("worktree "):
            cur = os.path.realpath(ln[9:])
        elif ln.startswith("branch refs/heads/") and cur == os.path.realpath(wt):
            return ln[len("branch refs/heads/"):]
    return None


def _wt_writable(root):
    """Можно ли писать в .git/worktrees: в песочнице окна Claude Code закрывает её (EPERM), git упал бы на полпути."""
    r = _git(["rev-parse", "--path-format=absolute", "--git-common-dir"], root)
    d = os.path.join(r.stdout.strip().rstrip("/"), "worktrees")
    probe = os.path.join(d, f".pantheon-probe-{os.getpid()}")
    try:
        os.makedirs(d, exist_ok=True)
        os.mkdir(probe)
        os.rmdir(probe)
        return True
    except OSError:
        return False


def _start(sid, cwd, head=None):
    """Ветка batch/<sid> от origin/main и копия batch-<sid> — через общую команду pantheon worktree add (metis-1226):
    те же проверки пути и имени. fetch без сети — не провал: берётся имеющийся origin/main. В песочнице окна (запись в
    .git/worktrees закрыта) — подсказка `pantheon worktree add …` (она идёт мимо песочницы) и повтор start: ветка и
    копия уже есть, а в карточке ветки нет — start её запоминает."""
    root = _root(cwd)
    if not root:
        print("pantheon batch start: текущая папка не в git-репозитории", file=sys.stderr)
        return 2
    br, name = batch_branch(sid), "batch-" + sid
    wt = os.path.join(root, ".claude", "worktrees", name)
    if _git(["rev-parse", "--verify", "--quiet", "refs/heads/" + br], root).returncode == 0:
        if _wt_branch(root, wt) == br and (head or {}).get("branch") != br:
            _remember(sid, {"branch": br}, f"ветка пачки {br}")
            print(f"ветка {br} и копия {wt} уже есть — ветка записана в карточку пачки\nPR — pantheon batch pr {sid}")
            return 0
        hint = "" if _wt_branch(root, wt) == br else f" (копии нет — `pantheon worktree add {name} --branch {br}`)"
        print(f"pantheon batch start: ветка {br} уже есть — работай в ней{hint}", file=sys.stderr)
        return 1
    f = _git(["fetch", "-q", "origin", BASE], root)
    have = _git(["rev-parse", "--verify", "--quiet", "origin/" + BASE + "^{commit}"], root)
    if have.returncode != 0:
        print(f"pantheon batch start: origin/{BASE} нет, и git fetch не прошёл: {f.stderr.strip()[:300]}",
              file=sys.stderr)
        return 1
    if f.returncode != 0:
        print(f"pantheon batch start: git fetch origin {BASE} не прошёл ({f.stderr.strip()[:200]}) — беру имеющийся "
              f"origin/{BASE} {have.stdout.strip()[:12]}, он может отставать", file=sys.stderr)
    cmd = ["add", name, "--branch", br, "--base", "origin/" + BASE]
    if not _wt_writable(root):
        print(f"pantheon batch start: запись в .git/worktrees закрыта (песочница окна) — создай копию командой\n"
              f"  pantheon worktree {' '.join(cmd)}\nи повтори pantheon batch start {sid}: он запишет ветку в карточку",
              file=sys.stderr)
        return 1
    rc = P.worktree_cmd(cmd, cwd=root)
    if rc != 0:
        return rc
    _remember(sid, {"branch": br}, f"ветка пачки {br}")
    print(f"ветка {br} от origin/{BASE}, копия {wt}\nзадачи пачки — коммитами или слияниями в неё, узкие тесты; "
          f"PR — pantheon batch pr {sid}")
    return 0


def _pr(sid, tasks, cwd, dry):
    br = batch_branch(sid)
    git, repo, why = P.git_window(cwd)
    if git is None:
        print(f"pantheon batch pr: {why}", file=sys.stderr)
        return 2
    cur = git(["rev-parse", "--abbrev-ref", "HEAD"])
    if cur.returncode != 0 or cur.stdout.strip() != br:
        print(f"pantheon batch pr: запускай из копии ветки {br} (сейчас: {cur.stdout.strip() or '?'})", file=sys.stderr)
        return 2
    found = branch_ids(cwd, git)
    if found is None:
        print(f"pantheon batch pr: git log origin/{BASE}..HEAD не прошёл — Closes не из чего собрать", file=sys.stderr)
        return 1
    title, body = batch_body(sid, tasks, *found)
    if dry:
        print(title + "\n\n" + body, end="")
        return 0
    have = P.gh_read(["pr", "list", "--head", br, "--state", "open", "--json", "number,isCrossRepository",
                      "-R", repo], cwd)
    if have.returncode != 0:
        print(f"pantheon batch pr: gh pr list не прошёл: {have.stderr.strip()[:300]}", file=sys.stderr)
        return 1
    # --head у gh не принимает владельца: PR из форка с тем же именем ветки — чужой, его не правим
    try:
        own = [p["number"] for p in json.loads(have.stdout or "[]") if p["isCrossRepository"] is False]
    except (ValueError, TypeError, KeyError):
        print(f"pantheon batch pr: ответ gh pr list не разобран: {have.stdout.strip()[:200]}", file=sys.stderr)
        return 1
    num = str(own[0]) if own else ""
    try:  # запись — через проверки pantheon pr (pr_out.py, metis-1334): -R, ветка, окно с личным
        if num.isdigit():
            r = P.pr_write("edit", [num, "-R", repo, "--title", title, "--body", body], cwd, capture=True)
        else:
            r = P.pr_write("create", ["--base", BASE, "--head", br, "--title", title, "--body", body, "-R", repo], cwd,
                           capture=True)
    except P.PrRefuse as e:
        print(f"pantheon batch pr: {e}", file=sys.stderr)
        return 2
    print(r.stdout or "", end="")
    if r.returncode != 0:
        return r.returncode
    m = PR_URL.search(r.stdout or "")
    if m and (not num.isdigit() or m.group(2) == num):
        _remember(sid, {"branch": br, "pr": f"{m.group(1)}#{m.group(2)}"}, f"PR пачки {m.group(1)}#{m.group(2)}")
    else:
        print(f"pantheon batch pr: gh не вернул ссылку PR — поле pr пачки {sid} не записано", file=sys.stderr)
    return 0


def batch_cmd(args, cwd=None):
    """pantheon batch start <story> | pr <story> [--dry-run]"""
    cwd = cwd or os.getcwd()
    dry = "--dry-run" in args
    rest = [a for a in args if a != "--dry-run"]
    if len(rest) != 2 or rest[0] not in ("start", "pr") or not BATCH_ID.fullmatch(rest[1]) or (dry and rest[0] != "pr"):
        print("pantheon batch: start <story-id> | pr <story-id> [--dry-run]", file=sys.stderr)
        return 2
    sub, sid = rest
    tasks, why = _story(sid)
    if tasks is None:
        print(f"pantheon batch {sub}: {why}", file=sys.stderr)
        return 1
    return _start(sid, cwd, tasks[sid][1]) if sub == "start" else _pr(sid, tasks, cwd, dry)
