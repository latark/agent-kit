"""Возраст записей кэша песочниц (metis-1243): обход дерева и память о нём между проходами.

Уборка (watch.sandbox_clean) спрашивает у каждой записи, менялось ли в ней что-то за последние дни. Большое дерево
обходится секундами, а плановый проход идёт каждые 5 минут, поэтому ответ «свежая» по большому дереву запоминается в
STATE/sandbox-walk.json до срока: время найденной свежей записи + дни хранения. До срока дерево не обходим: убирать его
рано при любом ответе. Ответ «старая» не запоминается — запись тут же убирают. Память только откладывает уборку:
битый файл, другая папка под тем же именем (inode) или незаписанный файл значат лишний обход, а не удаление.
Здесь же помощники уборки без ядра: пути процессов (lsof), открытие папки без ссылок, права, размер (du).
"""
import contextlib
import json
import os
import stat
import subprocess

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


def open_paths():
    """Пути, которые сейчас держат процессы (lsof -Fn: файлы, cwd, сокеты), или None, если lsof не ответил (сбой
    запуска, срок, пустой вывод, ни одного пути, metis-0637) — тогда уборка ничего не удаляет."""
    try:
        r = subprocess.run(["lsof", "-nP", "-Fn"], capture_output=True, text=True, errors="surrogateescape", timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None
    return {ln[1:] for ln in r.stdout.splitlines() if ln.startswith("n/")} or None


def open_dir(name, dir_fd=None):
    """Открыть папку без перехода по ссылке (O_NOFOLLOW): ссылка вместо папки — OSError."""
    return os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=dir_fd)


def unlock_tree(name, dir_fd, depth=0):
    """metis-1379, metis-1423: тесты оставляют в кэше папки без права записи и чтения (0o555, 0o500, 0o000): rmtree в
    них падает EACCES. Возвращает владельцу rwx на папке и на всех вложенных за один проход: права снимаются ДО
    открытия папки (os.fwalk открывал потомка раньше, чем доходил до chmod, и 0o000 снималась по уровню за проход).
    Идём по дескрипторам, ссылки не трогаем: цель ссылки чужая. Ошибки глотаем: что не открылось, удалит повторный
    rmtree или останется в счёте."""
    if depth > 200:
        return
    try:
        if not stat.S_ISDIR(os.stat(name, dir_fd=dir_fd, follow_symlinks=False).st_mode):
            return
        os.chmod(name, 0o700, dir_fd=dir_fd, follow_symlinks=False)
        fd = open_dir(name, dir_fd)
    except OSError:
        return
    try:
        for entry in os.listdir(fd):
            unlock_tree(entry, fd, depth + 1)
    except OSError:
        pass
    finally:
        os.close(fd)


def du_mb(root):
    try:
        r = subprocess.run(["du", "-sk", root], capture_output=True, text=True, timeout=120)
        return int(r.stdout.split()[0]) // 1024
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return None


def top_sig(root):
    """Отпечаток верхнего уровня кэша: имена папок окон и их mtime (не глубже)."""
    try:
        return sorted([e.name, int(e.stat(follow_symlinks=False).st_mtime)] for e in os.scandir(root))
    except OSError:
        return None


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
