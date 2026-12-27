"""Принятые PR без заявки на слияние: обход планового прохода (metis-1533; вынесен из lib/merge.py).

«Принять» argus есть, CI зелёный, а заявку никто не подал или шлюз её однажды снял — PR стоял сутками молча. Раз в
STUCK_EVERY `pantheon merge run` обходит открытые PR [merge_repos] metis-pantheon (stuck_pass). Обход ничего не сливает
и согласия не пишет: он ставит обычную заявку (дальше — окно Touch ID, фраза или шлюз guard) или тревогу.

- Шлюз пройден — заявка. Вне ядра (light_paths) — одиночная, окна у неё нет. С окном — не больше одного окна за обход:
  готовые PR одного репозитория — одной пачкой (до MAX_BATCH), PR с неудачей на этом head — одиночно, остальные ждут
  следующего обхода. В очереди уже есть заявка с окном — новых с окном нет; сверка — под замком merge-queue, вместе с
  записью: заявку, поданную ролью посреди обхода, она видит (metis-1595).
- Шлюз не пройден, а «принять» старше STUCK_AGE — тревога раз в сутки: причина и координатор направления репозитория.
  PR вне ядра с одним «принять» — не «1 из 2»: шлюзу guard его хватает, о том и тревога.
- Отказ в окне (refused) или `pantheon merge cancel` на этот head, «не сливай #N» владельца последним словом о номере
  (без срока, на любой head) — ни заявки, ни тревоги. «Не сливай» снимает более поздняя фраза «слей #N <hex>».
- Погасла без ответа (expired) — только тревога. Сняли по другой причине — снова не раньше STUCK_RETRY, а после
  STUCK_TRIES неудач на head — больше никогда, одна тревога.
- Перед записью заявки очередь, журнал и слова владельца читаются заново под замком merge-queue: снятая посреди обхода
  не возвращается. Замок merge-run обход не держит: сеть идёт минутами, а под ним ждут окна.
- Слияние после пальца идёт вне замков: заявки уже нет, а итога в журнале ещё нет. Поэтому head со строкой согласия
  моложе STUCK_RETRY заявки не получает (approved, metis-1574) и очередь к окну не занимает: проход мог упасть между
  согласием и записью итога (metis-1595).
- Журнал merge.jsonl или owner-log есть, но не читается — исключение: отказа не видно, заявку ставить нельзя.

M — функции lib/merge.py, P — ядро pantheon: их ставит загрузчик merge.stuck_mod().
"""
import json
import os
import re
import stat
import subprocess
import time
from datetime import datetime

STUCK_FILE = "merge-stuck.json"   # STATE: {at} — начало последнего обхода
STUCK_EVERY = 3600
STUCK_AGE = 24 * 3600             # последнее «принять» старше — тревога, раз в сутки на PR
STUCK_RETRY = 6 * 3600            # заявку на тот же head сняли — снова не раньше
STUCK_TRIES = 3                   # неудач на одном head: дальше заявок нет, одна тревога
STUCK_LIST = 100                  # открытых PR в одном gh pr list
STUCK_MAX = 20                    # PR со сверкой шлюза за обход
STUCK_TIME = 120                  # с: после этого новых сверок в обходе нет
FAILS = ("merge-failed", "no-window", "gate", "gate-after", "batch-broken", "batch-stopped", "error")
APPROVE_RE = re.compile(r"(\S+) merge-approve (\S+)#(\d+) ([0-9a-f]{40})")   # строку пишет merge.approve
FEW_RE = re.compile(r"«принять» от argus на Opus — (\d+) из \d+")

M = P = None


def set_core(merge, core):
    global M, P
    M, P = merge, core


def stuck_due():
    """Пора ли обходить (спрашивают и тик, и проход). Метки нет или она из будущего — отсчёт с этой минуты, первый
    обход через STUCK_EVERY."""
    if not M.allowed_repos():
        return False
    p, t = P.path(STUCK_FILE), P.now()
    st = P.read_json(p, {})
    at = st.get("at") if isinstance(st, dict) else None
    if isinstance(at, (int, float)) and at <= t:
        return t - at >= STUCK_EVERY
    P.write_json(p, {"at": int(t)})
    return False


def stuck_list(repo):
    """Открытые PR repo без черновиков: [(updatedAt, repo, номер, head)] или None — gh не ответил."""
    try:
        r = M.gh_run(["pr", "list", "-R", repo, "--state", "open", "--limit", str(STUCK_LIST), "--json",
                      "number,headRefOid,isDraft,baseRefName,updatedAt"])
        rows = json.loads(r.stdout) if r.returncode == 0 else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    if not isinstance(rows, list):
        return None
    out = []
    for x in rows:
        sha = str(x.get("headRefOid") or "").lower() if isinstance(x, dict) else ""
        if M.SHA_RE.fullmatch(sha) and type(x.get("number")) is int and not x.get("isDraft"):
            out.append((str(x.get("updatedAt") or ""), repo, x["number"], sha))
    return out


def stuck_accepts(repo):
    """{номер PR: время последнего «принять» argus на любом head} по журналу шлюза; время не разобрать — 0."""
    out = {}
    for r in P.review_records(repo):
        by = r.get("by") if isinstance(r.get("by"), dict) else {}
        if r.get("kind") == "accept" and by.get("agent_type") == "argus" and type(r.get("pr")) is int:
            try:
                at = datetime.fromisoformat(str(r.get("time"))).timestamp()
            except ValueError:
                at = 0
            out[r["pr"]] = max(at, out.get(r["pr"], 0))
    return out


def stuck_past():
    """{(repo, номер, head): {событие из DONE_EVENTS: (время последнего, сколько раз)}} по merge.jsonl и прошлой его
    половине. Файл есть, но не читается — исключение: без журнала не видно отказа владельца, заявку ставить нельзя."""
    out = {}
    for name in ("merge.jsonl.1", "merge.jsonl"):
        try:
            with open(P.path("logs", name), encoding="utf-8", errors="replace") as fh:
                lines = fh.read().splitlines()
        except FileNotFoundError:
            continue
        for ln in lines:
            try:
                rec = json.loads(ln)
            except ValueError:
                continue
            if not isinstance(rec, dict) or rec.get("event") not in M.DONE_EVENTS:
                continue
            try:
                at = datetime.strptime(str(rec.get("time")), "%Y-%m-%d %H:%M").timestamp()
            except ValueError:
                at = 0
            was = out.setdefault((rec.get("repo"), rec.get("pr"), rec.get("sha")), {})
            was[rec["event"]] = (at, was.get(rec["event"], (0, 0))[1] + 1)
    return out


def stuck_words():
    """Номера PR, о которых последнее слово владельца — «не сливай #N» (без срока; в одну секунду со «слей» — тоже
    отказ). Папки owner-log нет — слов нет; есть, но не читается — исключение (merge.phrases такой сбой глотает)."""
    d = P.path("owner-log")
    if not os.path.lexists(d):
        return set()
    if os.path.islink(d):
        raise OSError("owner-log — ссылка")
    for name in os.listdir(d):
        if name.endswith(".md") and not name.startswith("."):
            fd = os.open(os.path.join(d, name), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            try:
                if not stat.S_ISREG(os.fstat(fd).st_mode):
                    raise OSError(f"owner-log/{name} — не файл")
            finally:
                os.close(fd)
    last = {}
    for ph in M.phrases(P.now(), ttl=None):
        last[ph["pr"]] = max(last.get(ph["pr"], (0, False)), (ph["t"], bool(ph.get("revoke"))))
    return {pr for pr, (_, revoke) in last.items() if revoke}


def approved(t):
    """{(repo, номер, head)} со строкой согласия моложе STUCK_RETRY: палец есть, слияние идёт или только что кончилось
    (metis-1574). Файла нет — пусто; есть, но не читается или ссылка — исключение, как у журнала."""
    try:
        fd = os.open(P.path("owner-log", M.APPROVE_FILE), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return set()
    with os.fdopen(fd, encoding="utf-8", errors="replace") as fh:
        lines = fh.read().splitlines()
    out = set()
    for m in filter(None, map(APPROVE_RE.fullmatch, lines)):
        try:
            at = datetime.fromisoformat(m.group(1)).timestamp()
        except ValueError:   # такую строку не примет и шлюз guard
            continue
        if abs(t - at) < STUCK_RETRY:
            out.add((m.group(2), int(m.group(3)), m.group(4)))
    return out


def coordinator(repo):
    """Чья очередь: направления репозитория из [merge_repos] кроме MERGE_DIRECTION (в её списке — и чужие репозитории);
    других нет или policy.toml не читается — она."""
    try:
        dirs = M.repo_dirs().get(repo, set()) - {M.MERGE_DIRECTION}
    except (OSError, ValueError):
        dirs = set()
    return ", ".join(sorted(dirs)) or M.MERGE_DIRECTION


def one_accept(repo, pr, sha, view, counted):
    """PR вне ядра с «принять» argus: проход засчитал counted > 0 или после последнего «вернуть» есть «принять» на этом
    head. Шлюзу guard хватает одного любой модели, а «N из 2» — правило прохода. Список файлов не получен — нет."""
    ok = counted > 0
    for r in P.review_records(repo):
        by = r.get("by") if isinstance(r.get("by"), dict) else {}
        if r.get("pr") == pr and by.get("agent_type") == "argus" and r.get("kind") in ("accept", "reject"):
            ok = r["kind"] == "accept" and (ok or r.get("sha") == sha and M.base_counts(r, view))
    paths = M.pr_files(repo, pr, view) if ok else None
    return paths is not None and not any(M.window_core(x) for x in paths)


def stuck_one(repo, pr, sha, accepted, was):
    """Один принятый PR без заявки: ответ gh pr view (словарь) — готов к заявке; «стоит» (тревога), «предел» (попытки
    кончились), «gh» (не ответил) или None — трогать нечего."""
    tries = sum(n for ev, (_, n) in was.items() if ev in FAILS)
    if tries >= STUCK_TRIES:
        ev = max((e for e in was if e in FAILS), key=lambda e: was[e][0])
        P.alert_once(f"merge-stuck-tries-{repo}-{pr}", sha,
                     f"PR {repo}#{pr} ({sha[:7]}): неудачных заявок на слияние — {tries} (последнее: {ev}) — "
                     f"сам больше не ставлю; разобрать координатору {coordinator(repo)}, причины — pantheon merge "
                     f"status и logs/merge.jsonl", "pantheon-merge")
        return "предел"
    view, t = M.pr_view(repo, pr), P.now()
    if view is None:
        return "gh"
    if M._view_problem(view, sha):   # закрыли, новый коммит, черновик — между списком и сверкой
        return None
    state, why = M.request_gate(repo, pr, sha, view)
    tail = ""
    if state == "ok" and "expired" in was:
        why = "шлюз пройден, но прошлая заявка погасла без ответа"
        tail = f"; поставить снова: pantheon merge request {pr} -R {repo}"
    elif state == "ok":
        return None if was and 0 <= t - max(at for at, _ in was.values()) < STUCK_RETRY else view
    if not accepted or t - accepted <= STUCK_AGE:
        return None
    # подсказка годится, только если её назвал и сам шлюз: при красном CI повтор заявки ничего не даст
    hint = M.decision_hint(repo, pr, sha, view) if state == "fail" else None
    few = FEW_RE.match(why) if state == "fail" else None
    if few and one_accept(repo, pr, sha, view, int(few.group(1))):
        why = "вне ядра: шлюзу guard хватает одного «принять», сливает координатор шлюзом guard (CI сверит он)"
    elif hint and hint in why:
        why, tail = why.replace(hint, "").rstrip(" ;:"), f"; {hint}"
    P.alert_daily(f"merge-stuck-{repo}-{pr}",
                  f"PR {repo}#{pr} ({sha[:7]}) не слит {int((t - accepted) // 3600)} ч после «принять» argus: "
                  f"{M.short_why(why)}; очередь координатора {coordinator(repo)}{tail}", "pantheon-merge")
    return "стоит"


def stuck_request(rows, light=None):
    """Заявка планового прохода на готовые PR rows [(repo, номер, head, view, журнал)]: один — одиночная, несколько —
    пачка. → сколько поставлено. Под замком merge-queue сверяет заново очередь, журнал, согласия и слова владельца:
    PR, который за время обхода сняли, запретили, поставили без нас или уже сливают, выпадает.
    light — у заявки с окном: {(repo, номер, head)} поставленных в этом обходе без окна. В очереди есть другая заявка с
    окном — не ставит ничего и возвращает None."""
    with P.lock("merge-queue") as got:
        if not got:   # замок не взят — сверка не в счёт
            return 0
        t = int(P.now())   # одно на всех: created — часть ключа пачки (merge.batch_key)
        past, words, merging = stuck_past(), stuck_words(), approved(t)
        reqs = [{"repo": repo, "pr": pr, "sha": sha, "by": "плановый проход", "created": t,
                 "summary": M.body_summary(view)} for repo, pr, sha, view, was in rows
                if pr not in words and past.get((repo, pr, sha), {}) == was and (repo, pr, sha) not in merging
                and not standing(repo, pr, sha)]
        # не в счёт — одиночная заявка прошлого head, которую новая заменит; занятый заявкой PR в reqs не попал (standing)
        mine = {(r["repo"], r["pr"]) for r in reqs}
        if light is not None and any(not q.get("light") and (q["repo"], q["pr"], q["sha"]) not in light
                                     and (q["repo"], q["pr"]) not in mine for q in M.queue()):
            return None
        batch = [r["pr"] for r in reqs]
        for r in reqs:
            if len(batch) > 1:
                r["batch"] = list(batch)
            M.write_req(r)
            M.log(r, "request", auto=True, batch=",".join(map(str, batch)) if len(batch) > 1 else None)
    return len(reqs)


def standing(repo, pr, sha):
    """В очереди уже заявка на этот head или заявка пачки — не трогать. Звать под замком merge-queue."""
    p = M.req_file(repo, pr)
    cur = M.read_req(p) if os.path.lexists(p) else None
    return bool(cur) and (cur["sha"] == sha or bool(cur.get("batch")))


def place(ready):
    """Заявки на готовые PR ready (порядок — давние первыми) → (поставлено, ждут окна). Вне ядра — все, поодиночке;
    с окном — одно окно: первый PR и, если неудач на head у него нет, такие же того же репозитория пачкой. PR со свежим
    согласием окна не ждёт и первым не считается: заявки ему всё равно не будет."""
    merging = approved(P.now())
    light, window = set(), []   # light — поставленные сейчас вне ядра: отметку light им даст только проход слияния
    for row in ready:
        if M.light_paths(row[0], M.pr_files(row[0], row[1], row[3])):
            if stuck_request([row]):
                light.add(row[:3])
        elif row[:3] not in merging:
            window.append(row)
    n = len(light)
    if not window:
        return n, 0
    first = window[0]
    group = [first] if first[4] else [r for r in window if r[0] == first[0] and not r[4]][:M.MAX_BATCH]
    placed = stuck_request(group, light)
    if placed is None:   # окно уже стоит
        return n, len(window)
    return n + placed, len(window) - len(group)


def found_prs(end, got):
    """Открытые PR с «принять» по всем репозиториям: ([(updatedAt, repo, номер, head)], {repo: {номер: время}})."""
    found, accepts = [], {}
    for repo in sorted(M.allowed_repos()):
        accepts[repo] = stuck_accepts(repo)
        if not accepts[repo]:
            continue
        rows = stuck_list(repo) if time.monotonic() < end else None
        if rows is None:
            got["gh"] += 1
        found += [x for x in rows or [] if x[2] in accepts[repo]]
    return sorted(found), accepts


def stuck_pass():
    """Обход открытых PR из [merge_repos] → строка итога, пусто — рано. Сначала давно не менявшиеся."""
    if not stuck_due():
        return ""
    P.write_json(P.path(STUCK_FILE), {"at": int(P.now())})   # до gh: сбой не повторяется каждую минуту
    end, got = time.monotonic() + STUCK_TIME, {"стоит": 0, "предел": 0, "gh": 0}
    found, accepts = found_prs(end, got)
    # очередь — раньше журнала: заявку, снятую между ними, журнал уже назовёт
    waiting = {(q["repo"], q["pr"], q["sha"]) for q in M.queue()}
    past, words = stuck_past(), stuck_words()
    done, left, ready = 0, 0, []
    for _, repo, pr, sha in found:
        was = past.get((repo, pr, sha), {})
        if (repo, pr, sha) in waiting or pr in words or "refused" in was or "cancelled" in was:
            continue
        if done >= STUCK_MAX or time.monotonic() >= end:
            left += 1
            continue
        done += 1
        res = stuck_one(repo, pr, sha, accepts[repo][pr], was)
        if isinstance(res, dict):
            ready.append((repo, pr, sha, res, was))
        elif res:
            got[res] += 1
    placed, wait = place(ready)
    more = (("gh не ответил", got["gh"]), ("не успел", left), ("ждут окна", wait), ("попытки кончились", got["предел"]))
    return (f"сверено {done}, заявок поставлено {placed}, стоят дольше суток {got['стоит']}"
            + "".join(f", {name}: {n}" for name, n in more if n))


def open_head(repo, pr):
    """Head PR, на который `pantheon merge cancel` без стоящей заявки запишет отказ: (sha, None) или (None, код выхода)
    — PR не под обходом (0) или gh не ответил (1: отказ не записан)."""
    if repo not in M.allowed_repos():
        print(f"заявки {repo}#{pr} нет")
        return None, 0
    why = []
    view = M.pr_view(repo, pr, why)
    sha = str(view.get("headRefOid") or "").lower() if view else ""
    if not M.SHA_RE.fullmatch(sha):
        M.err(f"pantheon merge cancel: заявки {repo}#{pr} нет, а gh pr view не ответил ({'; '.join(why) or 'нет head'}) — "
              f"отказ не записан, плановый проход может поставить заявку сам; повтори")
        return None, 1
    if str(view.get("state") or "").upper() != "OPEN":
        print(f"заявки {repo}#{pr} нет, PR не открыт")
        return None, 0
    return sha, None
