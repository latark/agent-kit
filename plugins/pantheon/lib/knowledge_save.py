"""Автосохранение базы знаний ~/ai/knowledge плановым проходом (metis-1113, п. 3).

Базу сохранял только плагин obsidian-git, а он работает лишь при открытом в Obsidian хранилище: в декабре 2026 база стояла
без коммита 11 дней. `pantheon commit` после ~/ai/pantheon зовёт knowledge_save(): не чаще раза в SAVE_EVERY, коммит →
pull без rebase → push в уже настроенный origin. Obsidian открыт и сохранил сам — здесь делать нечего.

git — git_hard (без хуков и GIT_* окна); конфиг с чужими командами (outside.unsafe_config) — отказ. Адрес origin
запоминается при первом сохранении: сменился — ни коммита, ни push, тревога (в базе личное). Сбой базы код
`pantheon commit` не меняет: тревога — одна на состояние, сеть — только если копии на GitHub нет дольше суток.
P — модуль pantheon, его ставит pantheon._attach.
"""
import os
import stat
import subprocess
import sys

__all__ = ["knowledge_save"]

SAVE_EVERY = 30 * 60
LOCK_OLD = 3600                 # index.lock старше — не идущий git, а след прерванного
OFFLINE_ALERT = 24 * 3600
MAX_BYTES = 20 * 1024 * 1024    # новый файл больше — не в git (GitHub не примет больше 100 МБ, история не чистится)
WHO = "pantheon-commit"
IN_PROGRESS = ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge", "rebase-apply")


def _last(text):
    return ((text or "").strip().splitlines() or [""])[-1][:200]


def _trouble(kind, text):
    P.alert_once("knowledge-save", kind, f"~/ai/knowledge не сохраняется: {text}", WHO,
                 note="База знаний не сохраняется")
    print(f"knowledge: {text}", file=sys.stderr)
    return kind


def _hide_big(root, git):
    """Новые файлы больше MAX_BYTES — в .git/info/exclude, по тревоге на файл."""
    for rel in filter(None, git("ls-files", "--others", "--exclude-standard", "-z").stdout.split("\0")):
        try:
            st = os.lstat(os.path.join(root, rel))
        except OSError:
            continue
        if not stat.S_ISREG(st.st_mode) or st.st_size <= MAX_BYTES:
            continue
        ex = os.path.join(root, ".git", "info", "exclude")
        os.makedirs(os.path.dirname(ex), exist_ok=True)
        with open(ex, "a", encoding="utf-8") as fh:
            fh.write("\n" + P._ignore_line(rel) + "\n")
        P.alert_once("knowledge-big:" + rel, 1, f"~/ai/knowledge: {rel} ({st.st_size / 1048576:.0f} МБ) в git не идёт — "
                     "слишком большой, копии на GitHub у него нет", WHO)


def _blocked(dot, origin, st, t):
    """Почему сохранять нельзя → (вид, текст); ("busy", None) — идёт чужой git, молча ждём; None — можно."""
    lock = os.path.join(dot, "index.lock")
    try:
        old = t - os.lstat(lock).st_mtime
    except OSError:
        old = None
    if old is not None:
        return ("lock", f"{P.tilde(lock)} лежит больше часа — git был прерван; удалите файл, если git не идёт") \
            if old > LOCK_OLD else ("busy", None)
    if any(os.path.lexists(os.path.join(dot, x)) for x in IN_PROGRESS):
        return "merge", "не закончено слияние или rebase — завершите или отмените его"
    bad = P.outside_mod().unsafe_config(dot)
    if bad:
        return "config", bad
    if st.get("origin") and origin != st["origin"]:
        return "origin:" + str(origin), (f"адрес origin сменился: был {st['origin']}, стал {origin or 'не GitHub'}. Если "
                                         f"это вы — удалите {P.tilde(P.path('knowledge-save.json'))}")
    return None


def _sync(git, st, t):
    """pull без rebase и push → вид сбоя или None."""
    pull = git("pull", "--no-rebase", "--no-edit", "-q")
    if pull.returncode != 0 and git("rev-parse", "-q", "--verify", "MERGE_HEAD").returncode == 0:
        theirs = git("rev-parse", "MERGE_HEAD").stdout.strip()
        git("merge", "--abort")
        return _trouble("conflict:" + theirs, "конфликт слияния с GitHub; ваш коммит цел, слияние отменено")
    res = pull
    if pull.returncode == 0:
        res = git("-c", f"http.postBuffer={P.PUSH_POST_BUFFER}", "push", "-q")
    if res.returncode == 0:
        st["pushed"] = t
        P.clear_once("knowledge-save")
        return None
    st.setdefault("pushed", t)      # первого push ещё не было: сутки считаем отсюда
    if t - st["pushed"] > OFFLINE_ALERT:
        return _trouble("push", f"копии на GitHub нет больше суток: {_last(res.stderr)}")
    print(f"knowledge: коммит есть, на GitHub не ушёл: {_last(res.stderr)}", file=sys.stderr)
    return "offline"


def _save(root, t, f, st):
    dot = os.path.join(root, ".git")
    origin = P.outside_mod().origin_id(dot)
    why = _blocked(dot, origin, st, t)
    if why:
        return why[0] if why[1] is None else _trouble(*why)

    def git(*args):
        return P.git_hard(root, list(args), check=False)

    try:
        _hide_big(root, git)
        dirty = git("status", "--porcelain")
        if dirty.returncode != 0:
            return _trouble("status", _last(dirty.stderr))
        if dirty.stdout.strip():
            for args in (("add", "-A"), ("commit", "-q", "-m", f"vault: автосохранение {P.stamp(t)}")):
                r = git(*args)
                if r.returncode != 0:
                    return _trouble("commit", f"git {args[0]}: {_last(r.stderr or r.stdout)}")
        if not origin:
            P.clear_once("knowledge-save")
            return None
        st["origin"] = origin
        return _sync(git, st, t)
    finally:
        P.write_json(f, st)


def knowledge_save():
    """→ вид сбоя, "busy", "offline" или None. Исключений наружу нет: коммит ~/ai/pantheon от базы не зависит."""
    root = os.path.join(P.AI_HOME, "knowledge")
    if os.path.islink(os.path.join(root, ".git")) or not os.path.isdir(os.path.join(root, ".git")):
        return None
    t, f = P.now(), P.path("knowledge-save.json")
    st = P.read_json(f)
    st = st if isinstance(st, dict) else {}
    last = st.get("t")
    if isinstance(last, (int, float)) and 0 <= t - last < SAVE_EVERY:
        return None
    st["t"] = t
    P.write_json(f, st)     # до работы: прерванный по сроку проход не повторяет её каждые 5 минут
    try:
        return _save(root, t, f, st)
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        return _trouble("error", f"{type(e).__name__}: {str(e)[:150]}")
