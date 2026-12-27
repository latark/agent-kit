"""Уборка копий .claude/worktrees: что нельзя сохранить — нельзя и убирать (metis-1629). Модуль без ядра: git ему передают
функцией (watch._git_bytes), решает и удаляет lib/watch.py (wt_one, wt_save). Любое «не знаю» — отказ с причиной."""
import re

# --ignore-submodules=dirty: внутрь подмодуля git не заходит (его фильтры и хуки не наши), но сдвиг коммита и снятие
# подмодуля видны. Один набор на все сравнения копии с HEAD: с разными «чистая» и «сохранено» расходились (metis-1629).
DIFF_HEAD = ("HEAD", "--binary", "--no-ext-diff", "--no-textconv", "--ignore-submodules=dirty")
# строки заголовка патча о подмодуле; строки содержимого начинаются с «+», «-» или пробела и сюда не попадают
GITLINK = re.compile(rb"^(?:index [0-9a-f.]+ 160000|(?:new file|deleted file|old|new) mode 160000)$", re.M)


def patch(git, wt, env):
    """Патч копии: `git diff HEAD`, а пуст он — проиндексированное (`--cached`, metis-1244) → (байты, None) или
    (None, причина). Правку подмодуля патч не сохраняет — в нём только номер коммита, а сам коммит и файлы ушли бы с
    копией."""
    d = git("-C", wt, "diff", *DIFF_HEAD, env=env)
    if d.returncode == 0 and not d.stdout:
        d = git("-C", wt, "diff", "--cached", *DIFF_HEAD, env=env)
    if d.returncode != 0:
        return None, "git diff HEAD не прошёл"
    if GITLINK.search(d.stdout):
        return None, "в ней правка подмодуля — патч её не сохранит"
    return d.stdout, None
