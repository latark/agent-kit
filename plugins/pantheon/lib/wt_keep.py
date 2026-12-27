"""Копия worktree не убрана: какую команду советует тревога (metis-1583). Листовой модуль (без P и G): пути и функции —
аргументами; зовёт lib/watch.py. Архив копий, его срок и предел — lib/wt_safe.py."""
import re
import shlex

# отказы, которые идут от узких пределов дежурного, а не от копии: у `pantheon wt done` пределы выше (metis-1562)
LIMIT_RE = re.compile(r"файлов больше \d+|больше предела \d+|обход длиннее лимита")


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
