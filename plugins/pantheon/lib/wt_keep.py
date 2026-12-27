"""То, что остаётся после уборки копий worktree (metis-1583): журнал убранного, имя и срок хранения архива wt-archive
и команда, которую советует тревога «копия не убрана». Листовой модуль (без P и G): пути и функции — аргументами;
зовёт lib/watch.py.

Архив: патчи и tar.gz живут KEEP_DAYS дней, а вместе — не больше MAX_MB. Удаляются только обычные файлы из
<архив>/patches и <архив>/untracked, по ссылкам не ходим; журналы removed-<день>.txt не трогаем. Сверх предела уходят
самые старые, но не моложе MIN_DAYS — это единственная копия только что убранной работы."""
import os
import re
import shlex
import time
from datetime import datetime

KEEP_DAYS = 30
MAX_MB = 10240               # две самые большие копии `pantheon wt done` (CMD_MAX_MB в watch.py)
MIN_DAYS = 1
SUBDIRS = ("patches", "untracked")
# отказы, которые идут от узких пределов дежурного, а не от копии: у `pantheon wt done` пределы выше (metis-1562)
LIMIT_RE = re.compile(r"файлов больше \d+|больше предела \d+|обход длиннее лимита")


def free_stem(root, name):
    """Имя архива копии: <имя>, <имя>-2, …: прежний патч и архив той же копии не затираем."""
    for i in range(1, 100):
        stem = name if i == 1 else f"{name}-{i}"
        if not (os.path.lexists(os.path.join(root, "patches", stem + ".patch"))
                or os.path.lexists(os.path.join(root, "untracked", stem + ".tar.gz"))):
            return stem
    return f"{name}-{int(time.time())}"


def journal(path, t, home, repo, wt, branch, head, kind, saved):
    """Строка убранной копии в removed-<день>.txt: время, репозиторий, копия, ветка, HEAD, почему, архивы. → путь
    журнала или None (не записался — копия уже убрана, это скажет итог)."""
    line = "\t".join([datetime.fromtimestamp(t).strftime("%H:%M"), repo.replace(home, "~"), os.path.basename(wt),
                      branch or "detached", head, kind, " ".join(x.replace(home, "~") for x in saved)])
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError:
        return None
    return path


def advice(reason, requested, passes, repo, wt, short):
    """Что писать после «координатору: » о копии, которую не убрали. requested — отказала сама `wt done`; passes() —
    прошла бы она здесь (зовётся только для отказа дежурного по пределу). Голую команду советуем, лишь когда она
    сработает, иначе — сначала что устранить."""
    done = "pantheon wt done " + (short if re.fullmatch(r"[\w./~-]+", short) else shlex.quote(wt))
    if not requested and LIMIT_RE.search(reason) and passes():
        return done
    fix = "устранить причину"
    if reason.startswith("lock не субагента"):
        fix = (f"проверить, зачем lock, и если не нужен — git -C {shlex.quote(repo)} worktree unlock "
               f"{shlex.quote(wt)}")
    return f"wt done сейчас откажет — сначала {fix}, затем {done}"


def _files(root):
    """[(mtime, размер, путь)] обычных файлов архива, старые первыми. Папка-ссылка — не наш архив, пропускаем."""
    out = []
    if os.path.islink(root):
        return out
    for sub in SUBDIRS:
        d = os.path.join(root, sub)
        if os.path.islink(d) or not os.path.isdir(d):
            continue
        with os.scandir(d) as it:
            for e in it:
                if e.is_file(follow_symlinks=False):
                    st = e.stat(follow_symlinks=False)
                    out.append((st.st_mtime, st.st_size, e.path))
    return sorted(out)


def sweep(root, t, home, alert):
    """Убрать из архива старое и лишнее сверх предела; что сделано и что осталось сверх — строкой через alert
    (P.alert_once)."""
    try:
        files = _files(root)
    except OSError as ex:
        alert("watch-wt-archive-read", str(ex.errno), f"архив копий не читается ({ex.strerror}) — координатору: "
              f"посмотреть {root.replace(home, '~')}", "watch")
        return
    total = sum(size for _, size, _ in files)
    cap = MAX_MB * 1024 * 1024
    old = over = freed = 0
    for mtime, size, path in files:
        days = (t - mtime) / 86400
        expired = days > KEEP_DAYS
        if not expired and not (total > cap and days >= MIN_DAYS):
            continue
        try:
            os.remove(path)
        except OSError:
            continue  # останется в total: о выходе за предел скажет строка ниже, о старом — следующий проход
        total -= size
        freed += size
        old, over = old + expired, over + (not expired)
    short = root.replace(home, "~")
    if old or over:
        text = (f"архив копий: убрано старше {KEEP_DAYS} дн. — {old}, сверх предела {MAX_MB} МБ — {over} "
                f"({freed // 1048576} МБ): {short}")
        alert("watch-wt-archive", f"{t}", text, "watch")
    if total > cap:
        alert("watch-wt-archive-over", datetime.fromtimestamp(t).strftime("%Y-%m-%d"),
              f"архив копий {total // 1048576} МБ при пределе {MAX_MB} МБ, удалить нечего (моложе {MIN_DAYS} дн. "
              f"или не удаляется) — координатору: посмотреть {short}", "watch")
