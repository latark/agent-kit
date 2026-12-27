"""Возраст записей кэша песочниц (metis-1243): обход дерева и память о нём между проходами.

Уборка (watch.sandbox_clean) спрашивает у каждой записи, менялось ли в ней что-то за последние дни. Большое дерево
обходится секундами, а плановый проход идёт каждые 5 минут, поэтому ответ «свежая» по большому дереву запоминается в
STATE/sandbox-walk.json до срока: время найденной свежей записи + дни хранения. До срока дерево не обходим: убирать его
рано при любом ответе. Ответ «старая» не запоминается — запись тут же убирают. Память только откладывает уборку:
битый файл, другая папка под тем же именем (inode) или незаписанный файл значат лишний обход, а не удаление.
"""
import contextlib
import json
import os

LIMIT = 1_000_000    # записей в одном дереве; больше — возраст не узнан, считаем свежей и смотрим снова через RETRY
RETRY = 86400
REMEMBER = 1000      # дерево меньше обходится за миллисекунды — не запоминаем


def walk(path, lim):
    """→ (mtime первой записи новее lim, None — новее нет, inf — не уложились в LIMIT; сколько записей обошли). Сама
    запись и всё вложенное, без перехода по ссылкам."""
    n, stack = 0, [path]
    while stack:
        cur = stack.pop()
        try:
            mtime = os.lstat(cur).st_mtime
            if mtime > lim:
                return mtime, n
            if not os.path.isdir(cur) or os.path.islink(cur):
                continue
            with os.scandir(cur) as it:
                for e in it:
                    n += 1
                    if n > LIMIT:
                        return float("inf"), n
                    stack.append(e.path)
        except OSError:
            continue
    return None, n


def held(root, opened):
    """Пути под root, которые держит процесс, вместе со всеми папками над ними: запись занята, если она здесь есть."""
    out = set()
    for p in opened:
        while p.startswith(root + os.sep) and p not in out:
            out.add(p)
            p = os.path.dirname(p)
    return out


class Memo:
    """Память обходов одного прохода: newer() — вместо walk, save() — в конце прохода."""

    def __init__(self, path, t):
        self.path, self.t, self.old, self.new = path, t, {}, {}
        with contextlib.suppress(OSError, ValueError), open(path, encoding="utf-8") as fh:
            data = json.load(fh)
            self.old = data if isinstance(data, dict) else {}

    def newer(self, p, lim):
        """Менялось ли что-то в p позже lim — как walk, но большое дерево до запомненного срока не обходим."""
        try:
            ino = os.lstat(p).st_ino
        except OSError:
            return False
        rec = self.old.get(p)
        if (isinstance(rec, dict) and rec.get("ino") == ino and isinstance(rec.get("until"), (int, float))
                and self.t < rec["until"]):
            self.new[p] = rec
            return True
        mtime, n = walk(p, lim)
        if mtime is None:
            return False
        if n >= REMEMBER:  # время из будущего — как «сейчас»: срок не дальше дней хранения
            until = self.t + (RETRY if mtime == float("inf") else min(mtime, self.t) - lim)
            self.new[p] = {"ino": ino, "until": until}
        return True

    def save(self):
        """Только встреченные в этом проходе; не изменилось — файл не трогаем."""
        if self.new == self.old:
            return
        tmp = f"{self.path}.{os.getpid()}.tmp"
        with contextlib.suppress(OSError):
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(self.new, fh, ensure_ascii=False)
            os.replace(tmp, self.path)
