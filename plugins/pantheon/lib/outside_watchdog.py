"""Сторож заявок test `pantheon outside` (metis-0723, metis-0736; вынесен из outside.py, metis-1504).

Зовётся своим проходом `outside run --watch` (блокировка outside-watch, metis-1093) и из cmd_run до блокировки дорожки full. Свой
проход нужен потому, что тик не зовёт проход дорожки, пока её блокировка занята: зависший заход сам держал сторожа выключенным.
running дольше WATCH_RUNNING при живом заходе снимается (заход и его
потомки — SIGKILL), queued дольше WATCH_QUEUED — одна тревога. Поведение прежнее; общее ядро (константы, чтение и
запись заявок, журнал) — через O (lib/outside.py) в момент вызова, поэтому подмены O._born, O._run_holder,
O._watch_due и O._holder_owns в тестах действуют. Грузит outside.sub_mod("watchdog")."""
import contextlib
import os
import signal

P = None
O = None


def set_core(p, o):
    global P, O
    P, O = p, o


def guarded():
    """watchdog под блокировкой outside-watch: два сторожа сразу не идут, занят — этот молча кончает. Сбой сторожа (битая
    запись runs/) не роняет вызвавшего: событие watchdog-error (metis-0736)."""
    with P.lock("outside-watch", block=False) as got:
        if got:
            try:
                O.watchdog()
            except Exception as e:
                O.log_event(kind="watchdog-error", why=f"{type(e).__name__}: {e}")


def cmd_watch():
    """`outside run --watch` — проход сторожа, блокировок дорожек не берёт (metis-1093). → код; из окна Claude Code — 2."""
    if O._in_claude():
        return 2
    guarded()
    return 0


def holder_owns(holder, rid, t):
    """Держатель замка holder — заход устаревшей running-записи rid (metis-0736, argus #284 Д2)? Перед SIGKILL запись
    читается заново: она всё ещё test в running и старше WATCH_RUNNING, а держатель запущен не позже её последней записи
    (заход пишет running под замком, уже после старта). → True; итог уже записан или держатель новее записи (прежний
    заход кончился, замок взял следующий) → False — не трогать; время старта не узнать → None."""
    fp = O.root("runs", rid + ".json")
    res = P.read_json(fp, {})
    try:
        mt = os.lstat(fp).st_mtime
    except OSError:
        return False
    if not (isinstance(res, dict) and res.get("kind") == "test" and res.get("state") == "running") \
            or t - mt <= O.WATCH_RUNNING:
        return False
    born = O._born(holder)
    if born is None:
        return None
    return born <= mt + 1           # +1 с: время старта — с точностью до секунды



def _holder_tree(holder, table):
    """[(pid, pgid)] всех потомков держателя по ppid, в любых группах (metis-0736 С1: heavy → тест в группе тика иначе
    переживали SIGKILL держателя до recover_results). Собирать до сигнала: после него сироты уходят к launchd."""
    kids = {}
    for p, (pp, _g, _r) in table.items():
        kids.setdefault(pp, []).append(p)
    seen, todo = set(), list(kids.get(holder, ()))
    while todo:
        p = todo.pop()
        if p in seen or p == holder:
            continue
        seen.add(p)
        todo.extend(kids.get(p, ()))
    return [(p, table[p][1]) for p in sorted(seen)]



def _mark(rid):
    """Метка runs/<ID>.alerted: тревога о заявке уже была. → True, если метку поставили сейчас (первая тревога)."""
    os.makedirs(O.root("runs"), mode=0o700, exist_ok=True)
    try:
        os.close(os.open(O.root("runs", rid + ".alerted"), os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600))
    except OSError:
        return False
    return True


def _watch_due(t=None):
    """[(вид, папка заявок, id)] того, что сторож должен разобрать: running теста в runs/ старше WATCH_RUNNING (по mtime
    записи захода) и queued с лежащей .req.json старше WATCH_QUEUED, о котором ещё не было тревоги."""
    t = P.now() if t is None else t
    out = []
    runs = O.root("runs")
    for name in O._listdir_safe(runs):
        rid = name[:-len(".json")]
        if not name.endswith(".json") or not O.ID_RE.fullmatch(rid):
            continue
        res = P.read_json(os.path.join(runs, name), {})
        try:
            old = t - os.lstat(os.path.join(runs, name)).st_mtime > O.WATCH_RUNNING
        except OSError:
            continue
        if (old and isinstance(res, dict) and res.get("kind") == "test" and res.get("state") == "running"
                and not os.path.lexists(O.root("runs", rid + ".alerted"))):
            out.append(("running", res.get("qdir"), rid))
    for qdir, _ in O.queue_dirs():
        dfd = O._open_dir(qdir)
        if dfd is None:
            continue
        try:
            names = O._listdir_safe(dfd)
            for name in names:
                rid = name[:-len(".result.json")]
                if not name.endswith(".result.json") or not O.ID_RE.fullmatch(rid) or rid + ".req.json" not in names:
                    continue
                if os.path.lexists(O.root("runs", rid + ".alerted")):
                    continue
                res = O._parse(O._read_in(dfd, name, 1024 * 1024))
                try:
                    old = t - os.lstat(name, dir_fd=dfd).st_mtime > O.WATCH_QUEUED
                except OSError:
                    continue
                if old and isinstance(res, dict) and res.get("kind") == "test" and res.get("state") == "queued":
                    out.append(("queued", qdir, rid))
        finally:
            os.close(dfd)
    return out


def _skip_event(rid, holder):
    """Событие watchdog-skip (metis-1504, argus #616) — раз на пару «запись rid / держатель (pid, время старта)»: отметка
    runs/<ID>.skipped хранит пару, повторный проход с той же парой молчит. Не тревога владельцу."""
    key = f"{holder}:{O._born(holder)}"
    fp = O.root("runs", rid + ".skipped")
    try:
        with open(fp, encoding="utf-8") as fh:
            if fh.read() == key:
                return
    except OSError:
        pass
    O.log_event(id=rid, kind="watchdog-skip",
                why="проверка заявок: running устарел, но итог уже записан или блокировку держит новый заход — не трогаю")
    try:                            # O_NOFOLLOW как в _mark: ссылку на месте метки не проходим
        fd = os.open(fp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(key)
    except OSError:
        pass                        # отметку не записать — событие повторится, проход не падает


def watchdog(t=None):
    """Сторож заявок test (metis-0723); зовётся до замка, чтобы видеть и живой заход. running дольше WATCH_RUNNING при
    живом заходе: заход (SIGKILL — итога за собой он не запишет) и все его потомки (свои группы — kill_group, в группе
    тика — по одному) гаснут, итог failed «сторож: дольше N». Перед SIGKILL запись и держатель сверяются заново
    (_holder_owns, metis-0736): итог уже есть или держатель новее записи — не трогать; замок держит не определить или
    его время старта не узнать — только тревога. queued с лежащей заявкой дольше WATCH_QUEUED: одна тревога
    на заявку (метка runs/<ID>.alerted), без снятия. Захода нет — running чинит recover_results. → число."""
    t = P.now() if t is None else t
    n = 0
    for kind, qdir, rid in O._watch_due(t):
        if kind == "queued":
            why = f"проверка заявок: заявка в очереди дольше {O.WATCH_QUEUED // 3600} ч, очередь стоит"
            if _mark(rid):
                P.alert(f"outside {rid}: {why} (pantheon outside status {rid})", who="outside")
                O.log_event(id=rid, kind="watchdog", why=why)
                n += 1
            continue
        lock = O.LANES[O.run_lane(rid) or "full"]   # metis-1081: заход дорожки этого прогона
        if not P.locked(lock):
            continue                # захода нет — recover_results
        holder = O._run_holder(lock)
        owns = None if holder is None else O._holder_owns(holder, rid, t)
        if owns is False:           # итог уже есть или замок держит более новый заход — его не трогать (metis-0736)
            _skip_event(rid, holder)
            continue
        if owns is None:
            if _mark(rid):
                P.alert(f"outside {rid}: running дольше {O.WATCH_RUNNING // 60} мин, заход не определить — снять "
                        f"вручную", who="outside")
            continue
        why = f"проверка заявок: дольше {O.WATCH_RUNNING // 60} мин — снято"
        desc = _holder_tree(holder, O.ps_table())
        own = {p for p, _ in desc}
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.kill(holder, signal.SIGKILL)
        for p, g in desc:
            if g == p:
                O.kill_group(p)       # своя группа потомка (heavy, тест) с её ушедшими потомками
            elif g not in own:      # в группе держателя — её делит тик: только сам процесс
                with contextlib.suppress(ProcessLookupError, PermissionError):
                    os.kill(p, signal.SIGKILL)
        O.drop_raw(rid)   # заход убит до flush_raw: сырой журнал с ключами тестов не остаётся (argus #410-2 Б1)
        qdirs = {q for q, _ in O.queue_dirs()}
        targets = [qdir] if O._str_in(qdir, qdirs) else [q for q in sorted(qdirs) if O._result_running(q, rid)]
        for q in targets or [None]:
            O.save_result(q, rid, {"kind": "test", "state": "failed", "why": why})
        O.log_event(id=rid, kind="watchdog", why=why)
        P.alert(f"outside {rid}: {why}", who="outside")
        n += 1
    return n
