"""Уборка копий .claude/worktrees: что нельзя сохранить — нельзя и убирать (metis-1629). Модуль без ядра: git ему передают
функцией (watch._git_bytes), решает и удаляет lib/watch.py (wt_one, wt_save). Любое «не знаю» — отказ с причиной. Здесь
же тексты уборки: где в копии слишком много записей и чья заявка снята неисполненной (metis-0912)."""
import os
import re
import shlex
from collections import Counter

# --ignore-submodules=dirty: внутрь подмодуля git не заходит (его фильтры и хуки не наши), но сдвиг коммита и снятие
# подмодуля видны. Один набор на все сравнения копии с HEAD: с разными «чистая» и «сохранено» расходились (metis-1629).
DIFF_HEAD = ("HEAD", "--binary", "--no-ext-diff", "--no-textconv", "--ignore-submodules=dirty")
# строки заголовка патча о подмодуле; строки содержимого начинаются с «+», «-» или пробела и сюда не попадают
GITLINK = re.compile(rb"^(?:index [0-9a-f.]+ 160000|(?:new file|deleted file|old|new) mode 160000)$", re.M)


def hidden(git, wt, env):
    """Правки, которых git не показывает (metis-0912, Д6): файл с пометкой assume-unchanged или skip-worktree в status и
    diff чистый, что бы в нём ни лежало, — патч его не сохранит. → причина или None. Не держит только skip-worktree без
    файла на диске: так выглядит частичная выписка (sparse checkout)."""
    r = git("-C", wt, "ls-files", "-v", "-z", env=env)
    if r.returncode != 0:
        return "git ls-files не прошёл — скрытые правки не проверить"
    for row in r.stdout.split(b"\0"):
        tag, name = row[:1], row[2:]
        if tag in b"Ss" and tag and not os.path.lexists(os.path.join(os.fsencode(wt), name)):
            continue
        if tag == b"S" or tag.islower():
            return (f"файл «{clean(os.fsdecode(name))}» помечен skip-worktree или assume-unchanged — правок в нём git не "
                    "показывает; снять пометку: git update-index --no-skip-worktree --no-assume-unchanged")
    return None


def clean(text, n=120):
    """Имя или путь для alerts.md: без управляющих знаков и разметки, не длиннее n."""
    return re.sub(r"[^\w./~ @+,=-]", "?", str(text))[:n]


def why_long(wt, limit, deps_limit, skip, over):
    """Где в копии слишком много записей (metis-0912): тот же обход и счёт, что у watch.outward_links, — вне зависимостей и
    сборки (skip) до limit, внутри — до deps_limit. → хвост причины или "" (копия изменилась, предел не превышен). Без
    самих чисел: причина — значение alert_once, меняющийся счёт повторял бы тревогу. over() бросает, когда срок вышел."""
    root = os.path.realpath(wt)
    free, deps = Counter(), Counter()
    for d, dirs, files in os.walk(root, followlinks=False):
        over()
        if d == root and ".git" in dirs:
            dirs.remove(".git")
        parts = [] if d == root else os.path.relpath(d, root).split(os.sep)
        dep = next((x for x in parts if x in skip), None)
        if dep:
            deps[dep] += len(dirs) + len(files)
            if deps.total() > deps_limit:
                return f"в зависимостях и сборке больше {deps_limit}, больше всего в «{clean(deps.most_common(1)[0][0])}»"
        else:
            free[parts[0] if parts else ""] += len(dirs) + len(files)
            if free.total() > limit * 4:  # хватает, чтобы назвать папку; дальше не обходим
                break
    if free.total() <= limit:
        return ""
    top = free.most_common(1)[0][0]
    return f"вне зависимостей и сборки больше {limit}, больше всего " + (f"в «{clean(top)}»" if top else "в корне копии")


def foreign(wt, when, t, days):
    """Заявка `wt done` на живую копию, но не из папок этого окна (metis-0912, Д3): её снимают с тревогой, а не молча.
    Битая, просроченная и на то, чего нет, — не она."""
    if not isinstance(wt, str) or not isinstance(when, (int, float)) or not t - when <= days * 86400:
        return False
    real = os.path.realpath(wt)
    return os.path.dirname(real).endswith(os.path.join(os.sep, ".claude", "worktrees")) and os.path.isdir(real)


def foreign_text(window, paths):
    """Тревога о снятых заявках окна window; пути пришли из окна — чистим и кавычим."""
    args = [shlex.quote(clean(p, 300)) for p in sorted(set(paths))]
    return (f"заявка `pantheon wt done` окна «{clean(window)}» снята, копия цела — она не из папок этого окна: "
            + ", ".join(args[:3]) + (f" и ещё {len(args) - 3}" if len(args) > 3 else "")
            + f". Координатору направления этой папки: pantheon wt done {args[0]}")


def patch(git, wt, env):
    """Патч копии: `git diff HEAD`, а пуст он — проиндексированное (`--cached`, metis-1244) → (байты, None) или
    (None, причина). Скрытые правки (hidden) — отказ и у чистой копии. Правку подмодуля патч не сохраняет — в нём только номер коммита, а сам коммит и файлы ушли бы с
    копией."""
    why = hidden(git, wt, env)
    if why:
        return None, why
    d = git("-C", wt, "diff", *DIFF_HEAD, env=env)
    if d.returncode == 0 and not d.stdout:
        d = git("-C", wt, "diff", "--cached", *DIFF_HEAD, env=env)
    if d.returncode != 0:
        return None, "git diff HEAD не прошёл"
    if GITLINK.search(d.stdout):
        return None, "в ней правка подмодуля — патч её не сохранит"
    return d.stdout, None
