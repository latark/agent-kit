"""Автосохранение базы знаний ~/ai/knowledge плановым проходом (metis-1113, п. 3).

Базу сохранял только плагин obsidian-git, а он работает лишь при открытом в Obsidian хранилище: в декабре 2026 база стояла
без коммита 11 дней. `pantheon commit` после ~/ai/pantheon зовёт knowledge_save(): не чаще раза в SAVE_EVERY, коммит →
fetch и слияние без rebase → push в уже настроенный origin. Obsidian открыт и сохранил сам — здесь делать нечего.

В базу пишут и роли, а этот код идёт мимо песочницы. Поэтому git — git_hard (без хуков и GIT_* окна), конфиг с чужими
командами (outside.unsafe_config) или с подменой адреса (git_origin) — отказ. Полный адрес origin запоминается при
первом сохранении: сменился — ни коммита, ни push, тревога (в базе личное); fetch и push называют origin и ветку явно.
Вложенный репозиторий git проверял бы по его собственному конфигу, поэтому в add он не попадает; подмодуль в индексе —
отказ. Сам код в папку .git ничего не пишет. Сбой базы код
`pantheon commit` не меняет: тревога — одна на состояние, сеть — только если копии на GitHub нет дольше суток.
P — модуль pantheon, его ставит pantheon._attach.
"""
import os
import re
import stat
import subprocess
import sys

__all__ = ["knowledge_save"]

SAVE_EVERY = 30 * 60
LOCK_OLD = 3600                 # index.lock старше — не идущий git, а след прерванного
OFFLINE_ALERT = 24 * 3600
NET_TIMEOUT = 45                # на fetch и на push: у задачи commit общий срок 180 с, обрыв по нему не дал бы записать состояние
MAX_BYTES = 20 * 1024 * 1024    # новый файл больше — не в git (GitHub не примет больше 100 МБ, история не чистится)
WHO = "pantheon-commit"
IN_PROGRESS = ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge", "rebase-apply")


def _last(text):
    """Причина из вывода git: строка fatal/error (или её перевод), иначе последняя не подсказка."""
    lines = [x for x in (text or "").strip().splitlines() if not re.match(r"(hint|подсказка):", x)] or [""]
    return next((x for x in lines if re.match(r"(fatal|error|[а-я ]*ошибка):", x)), lines[-1])[:200]


def _trouble(kind, text):
    P.alert_once("knowledge-save", kind, f"~/ai/knowledge не сохраняется: {text}", WHO,
                 note="База знаний не сохраняется")
    print(f"knowledge: {text}", file=sys.stderr)
    return kind


def _skip(root, git):
    """Что не берём в git: вложенные репозитории и новые файлы больше MAX_BYTES — исключения для `git add`, по тревоге
    на каждое. В .git/info/exclude не пишем: на его месте может лежать ссылка."""
    out = []
    for d, dirs, files in os.walk(root):
        if d != root and any(x.lower() == ".git" for x in dirs + files):
            rel = os.path.relpath(d, root)
            dirs[:] = []
            if git("check-ignore", "-q", "--", rel).returncode == 0:
                continue    # под .gitignore: git его и так не берёт, а на исключение такого пути add отвечает ошибкой
            out.append(rel)
            P.alert_once("knowledge-nested:" + rel, 1, f"~/ai/knowledge: {rel} — вложенный репозиторий, в копию базы не "
                         "идёт. Нужны его файлы — уберите из папки .git", WHO)
        elif d == root:
            dirs[:] = [x for x in dirs if x.lower() != ".git"]
    for rel in filter(None, git("ls-files", "--others", "--exclude-standard", "-z").stdout.split("\0")):
        try:
            st = os.lstat(os.path.join(root, rel))
        except OSError:
            continue
        if not stat.S_ISREG(st.st_mode) or st.st_size <= MAX_BYTES:
            continue
        out.append(rel)
        P.alert_once("knowledge-big:" + rel, 1, f"~/ai/knowledge: {rel} ({st.st_size / 1048576:.0f} МБ) в git не идёт — "
                     "слишком большой, копии на GitHub у него нет", WHO)
    return [f":(exclude,top,literal){rel}" for rel in out]


def _link(dot):
    """Первая ссылка внутри .git или None. git пишет в COMMIT_EDITMSG, FETCH_HEAD, logs/ и refs/ сквозь ссылку — в чужой
    файл; сам он ссылок там не делает (HEAD-ссылка — формат до 2005 года). Папку не прочитать — OSError: не проверено
    значит нельзя (knowledge_save превратит его в отказ с тревогой); исчезла по ходу (gc) — не ошибка."""
    def unread(e):
        if not isinstance(e, FileNotFoundError):
            raise e

    for d, dirs, files in os.walk(dot, onerror=unread):
        for x in dirs + files:
            if os.path.islink(os.path.join(d, x)):
                return os.path.join(d, x)
    return None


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
    link = _link(dot)
    if link:
        return "link", f"{P.tilde(link)} — ссылка: git записал бы по ней в чужой файл; удалите её"
    bad = P.outside_mod().unsafe_config(dot)
    if bad:
        return "config", bad
    if st.get("origin") and origin != st["origin"]:
        return "origin:" + origin, (f"адрес origin сменился: был {st['origin']}, стал {origin}. Если это вы — удалите "
                                    f"{P.tilde(P.path('knowledge-save.json'))}")
    return None


def _sync(git, st, t):
    """fetch, слияние без rebase и push текущей ветки в origin → вид сбоя, "busy" или None. fetch и слияние отдельно:
    срок обрывает только сеть, а не запись файлов базы."""
    ref = git("symbolic-ref", "-q", "HEAD").stdout.strip()
    if not ref.startswith("refs/heads/"):
        return _trouble("detached", "база не на ветке (detached HEAD): коммит есть, на GitHub не уходит")
    theirs = "refs/remotes/origin/" + ref[len("refs/heads/"):]

    def merging():
        return git("rev-parse", "-q", "--verify", "MERGE_HEAD").stdout.strip()

    res = git("fetch", "--no-recurse-submodules", "-q", "origin", f"+{ref}:{theirs}", timeout=NET_TIMEOUT)
    if res.returncode == 0:
        if merging():
            return "busy"       # слияние начал obsidian-git — отменять его не нам
        res = git("merge", "--no-edit", "-q", theirs)
        if res.returncode != 0 and merging():
            sha = merging()
            git("merge", "--abort")
            return _trouble("conflict:" + sha, "конфликт слияния с GitHub; ваш коммит цел, слияние отменено")
    if res.returncode == 0:
        res = git("-c", f"http.postBuffer={P.PUSH_POST_BUFFER}", "push", "--no-recurse-submodules", "--no-verify", "-q",
                  "origin", f"HEAD:{ref}", timeout=NET_TIMEOUT)
    if res.returncode == 0:
        st["pushed"] = t
        P.clear_once("knowledge-save")
        return None
    if t - st["pushed"] > OFFLINE_ALERT:
        return _trouble("push", f"копии на GitHub нет больше суток: {_last(res.stderr)}")
    print(f"knowledge: коммит есть, на GitHub не ушёл: {_last(res.stderr)}", file=sys.stderr)
    return "offline"


def _commit(root, git, t):
    """add и commit → вид сбоя, "busy" или None."""
    def failed(step, r):
        if os.path.lexists(os.path.join(root, ".git", "index.lock")):
            return "busy"       # obsidian-git начал после проверки — следующий проход
        return _trouble("commit", f"git {step}: {_last(r.stderr or r.stdout)}")

    index = git("ls-files", "-s", "-z")
    if index.returncode != 0:
        return _trouble("index", _last(index.stderr))
    if any(x.startswith("160000 ") for x in index.stdout.split("\0")):
        return _trouble("submodule", "в базе подмодуль — уберите его: git rm --cached <папка>")
    add = git("add", "-A", "--", ".", *_skip(root, git))
    if add.returncode != 0:
        return failed("add", add)
    if git("diff", "--cached", "--quiet", "--ignore-submodules=all").returncode == 0:
        return None
    r = git("commit", "-q", "-m", f"vault: автосохранение {P.stamp(t)}")
    return failed("commit", r) if r.returncode != 0 else None


def _save(root, t, f, st):
    dot = os.path.join(root, ".git")
    origin, bad = P.git_origin(root)
    why = ("config", bad) if bad else _blocked(dot, origin, st, t)
    if why:
        return why[0] if why[1] is None else _trouble(*why)

    def git(*args, timeout=None):
        try:
            return P.git_hard(root, ["-c", "diff.ignoreSubmodules=all", *args], check=False, timeout=timeout)
        except subprocess.TimeoutExpired:
            return subprocess.CompletedProcess(args, 124, "", f"error: git не ответил за {timeout} с")

    st["origin"] = origin
    st.setdefault("pushed", t)      # push ещё не было: сутки без копии считаем отсюда
    P.write_json(f, st)
    try:
        return _commit(root, git, t) or _sync(git, st, t)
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
