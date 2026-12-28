"""Уборка копий .claude/worktrees: что нельзя сохранить — нельзя и убирать (metis-1629). Модуль без ядра: git ему передают
функцией (watch._git_bytes), решает и удаляет lib/watch.py (wt_one, wt_save). Любое «не знаю» — отказ с причиной. Здесь
же тексты уборки: где в копии слишком много записей и чья заявка снята неисполненной (metis-0912); состав архива копии
(metis-1654), срок его хранения (metis-1649) и предел места (metis-1583)."""
import contextlib
import errno
import functools
import os
import re
import shlex
import stat
import subprocess
import sys
import time
from collections import Counter

# --ignore-submodules=dirty: внутрь подмодуля git не заходит (его фильтры и хуки не наши), но сдвиг коммита и снятие
# подмодуля видны. Один набор на все сравнения копии с HEAD: с разными «чистая» и «сохранено» расходились (metis-1629).
DIFF_HEAD = ("HEAD", "--binary", "--no-ext-diff", "--no-textconv", "--ignore-submodules=dirty")
# строки заголовка патча о подмодуле; строки содержимого начинаются с «+», «-» или пробела и сюда не попадают
GITLINK = re.compile(rb"^(?:index [0-9a-f.]+ 160000|(?:new file|deleted file|old|new) mode 160000)$", re.M)

NEVER = ("node_modules", ".venv")   # чужие пакеты: внутрь не заходим даже за .env*
# папка с таким именем — сборка, только если рядом с ней обычный файл сборщика; иначе это чья-то работа (metis-1654)
BUILT = {
    "target": ("Cargo.toml", "pom.xml", "build.sbt", "dbt_project.yml"),
    "build": ("package.json", "build.gradle", "build.gradle.kts", "CMakeLists.txt", "meson.build", "setup.py",
              "pyproject.toml", "pubspec.yaml"),
    "dist": ("package.json", "tsconfig.json", "setup.py", "pyproject.toml", ".goreleaser.yml", ".goreleaser.yaml"),
    "out": ("package.json", "tsconfig.json", "foundry.toml"),
}
TAKE, SKIPPED, ENVS = "take", "skipped", "envs"   # где мы: обычное место, внутри пропускаемой папки, внутри её .env*


def _built(parent, name):
    """Рядом с папкой name есть признак сборки (обычный файл, не ссылка)."""
    for sign in BUILT[name]:
        try:
            if stat.S_ISREG(os.lstat(os.path.join(parent, sign)).st_mode):
                return True
        except OSError:
            continue
    return False


def _step(place, parent, name, folder, skip):
    """Запись name папки parent при place → её место или None (в архив не идёт). folder — это папка."""
    if name in NEVER:
        return None
    if place == SKIPPED and name.lower().startswith(".env"):
        return ENVS
    if place == TAKE and name in skip and (name not in BUILT or (folder and _built(parent, name))):
        place = SKIPPED
    return None if place == SKIPPED and not folder else place


def _collect(wt, rel, skip):
    """Запись rel списка git («x/» — папка: вложенный репозиторий или целиком игнорируемая) → имена файлов для архива.
    Обход без перехода по ссылкам; папка не прочиталась — OSError."""
    parts = rel.rstrip("/").split("/")
    top = os.path.join(wt, *parts)
    folder = rel.endswith("/") and os.path.isdir(top) and not os.path.islink(top)
    place, parent = TAKE, wt
    for i, name in enumerate(parts):
        place = _step(place, parent, name, folder or i < len(parts) - 1, skip)
        if place is None:
            return
        parent = os.path.join(parent, name)
    if not folder:
        yield "/".join(parts)
        return
    stack = [("/".join(parts), place)]
    while stack:
        cur, place = stack.pop()
        base = os.path.join(wt, cur)
        with os.scandir(base) as it:
            for e in it:
                sub = e.is_dir(follow_symlinks=False)
                got = _step(place, base, e.name, sub, skip)
                if got and sub:
                    stack.append((f"{cur}/{e.name}", got))
                elif got:
                    yield f"{cur}/{e.name}"


def untracked(git, wt, env, deps, junk, max_files):
    """Файлы копии, которых нет в git, для архива → [(путь, имя в архиве)] или None: git не ответил или папка не
    прочиталась — тогда копия остаётся. Неотслеживаемое — без папок deps, игнорируемое (.gitignore) — без junk
    (metis-0835 D2). Имя папки не решает само (metis-1654): .env* берём и из пропускаемых (.vercel/.env.development.local
    — единственная копия), кроме NEVER, а out, build, dist и target пропускаем только с признаком сборки рядом (BUILT).
    Папку, где игнорируется всё, git выдаёт дважды — «x/» и «x/файл»: каждый файл берём один раз.
    Список длиннее max_files обрывается: вызывающий видит превышение и копию не трогает."""
    out, seen = [], set()
    for extra, skip in (((), deps), (("--ignored", "--directory"), junk)):
        r = git("-C", wt, "ls-files", "-o", *extra, "--exclude-standard", "-z", env=env)
        if r.returncode != 0:
            return None
        try:
            for raw in filter(None, r.stdout.split(b"\0")):
                for name in _collect(wt, os.fsdecode(raw), skip):
                    if name in seen:
                        continue
                    seen.add(name)
                    out.append((os.path.join(wt, name), name))
                    if len(out) > max_files:
                        return out
        except OSError:
            return None
    return out


def over_limits(files, max_files, max_mb):
    """Список untracked → причина, почему его не архивировать, или None: не прочитан, файлов или мегабайт больше предела."""
    if files is None:
        return "список неотслеживаемого не прочитан"
    if len(files) > max_files:
        return f"неотслеживаемых и игнорируемых файлов больше {max_files} — архив не собираю"
    total = 0
    for p, _ in files:
        with contextlib.suppress(OSError):
            total += os.lstat(p).st_size
    if total > max_mb * 1024 * 1024:
        return f"неотслеживаемого и игнорируемого {total / 1048576:.0f} МБ — больше предела {max_mb} МБ"
    return None


def free_stem(base, name):
    """Имя архива копии: <имя>, <имя>-2, …: прежний патч и архив той же копии не затираем."""
    for i in range(1, 100):
        stem = name if i == 1 else f"{name}-{i}"
        if not (os.path.lexists(os.path.join(base, "patches", stem + ".patch"))
                or os.path.lexists(os.path.join(base, "untracked", stem + ".tar.gz"))):
            return stem
    return f"{name}-{int(time.time())}"


CLOCK_FILE = "wt-archive-clock.json"   # STATE: {last — прошлый проход, since — с какого времени часы идут ровно}
CLOCK_WAIT = 3 * 86400   # с: столько ровного хода часов нужно до удаления; прыжок дольше — отсчёт заново
ARCHIVE_DAYS = 90    # срок хранения архива копий; назван в README — менять вместе
ARCHIVE_MAX_MB = 10240   # предел патчей и tar.gz вместе (metis-1583): две самые большие копии `wt done` (watch.CMD_MAX_MB)
ARCHIVE_MIN_AGE = 86400  # с: моложе предел не трогает — это единственная копия только что убранной работы
# свои имена в wt-archive и двух его папках: их пишут watch.wt_save и wt_journal, прочее не наше
ARCHIVE_FILES = (("", re.compile(r"removed-\d{4}-\d\d-\d\d\.txt")), ("patches", re.compile(r".+\.patch", re.S)),
                 ("untracked", re.compile(r".+\.tar\.gz", re.S)))
# флаги, с которыми unlink откажет (chflags uchg, uappnd и системные): у файла или у его папки
LOCKED = stat.UF_IMMUTABLE | stat.UF_APPEND | stat.SF_IMMUTABLE | stat.SF_APPEND


@contextlib.contextmanager
def _dirs(base):
    """({sub: fd}, [что не вышло], прочитаны ли все) для base, patches и untracked: fd папки без перехода по ссылке.
    Папки нет — не сбой; ссылка или файл вместо папки — не наша; любой другой сбой открытия — «не все» (metis-1679)."""
    fds, bad, whole = {}, [], True
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    try:
        for sub, _names in ARCHIVE_FILES:
            try:
                fds[sub] = os.open(sub or ".", flags, dir_fd=fds[""]) if sub else os.open(base, flags)
            except FileNotFoundError:
                pass
            except OSError as e:
                bad.append(f"{sub or 'папка архива'}: {e.strerror}")
                whole = whole and e.errno in (errno.ELOOP, errno.ENOTDIR)
            if "" not in fds:
                break
        yield fds, bad, whole
    finally:
        for fd in fds.values():
            os.close(fd)


def _old(st, limit):
    """Обычный файл не новее limit. Возраст — от позднейшего из mtime и ctime (вернули из копии с прежним mtime — срок
    заново); время нулевое или из будущего — неясно, не старый."""
    return stat.S_ISREG(st.st_mode) and min(st.st_mtime, st.st_ctime) > 0 and max(st.st_mtime, st.st_ctime) < limit


def _copies(fds, bad, whole):
    """Свои обычные файлы архива группами: патч и tar.gz одной копии — одна группа, они уходят только вместе (metis-1591);
    журнал дня — сам по себе. patches или untracked прочитаны не все — пару не собрать, их файлы не отдаются."""
    groups = {}
    for sub, names in ARCHIVE_FILES:
        if sub not in fds:
            continue
        try:
            for name in filter(names.fullmatch, sorted(os.listdir(fds[sub]))):
                try:
                    st = os.stat(name, dir_fd=fds[sub], follow_symlinks=False)
                except FileNotFoundError:
                    continue
                if stat.S_ISREG(st.st_mode):
                    stem = name.removesuffix(".patch" if sub == "patches" else ".tar.gz") if sub else name
                    groups.setdefault((not sub, stem), []).append((sub, name, st))
        except OSError as e:
            bad.append(f"{sub or 'wt-archive'}: {e.strerror}")
            whole = False
    return [rows for (journal, _), rows in groups.items() if whole or journal]


def _deny(fds, sub, st):
    """unlink заведомо откажет: папка не даёт удалять или на файле либо папке флаг LOCKED — PermissionError."""
    if not os.access(".", os.W_OK, dir_fd=fds[sub]):
        raise PermissionError(errno.EACCES, os.strerror(errno.EACCES))
    # st_flags есть на macOS и BSD, на Linux его нет
    if (getattr(st, "st_flags", 0) | getattr(os.fstat(fds[sub]), "st_flags", 0)) & LOCKED:
        raise PermissionError(errno.EPERM, os.strerror(errno.EPERM))


def _stuck(fds, copies, limit):
    """Копии старше limit, которые удалить нельзя (_deny) → (байт, [почему]); пара идёт в счёт целиком."""
    size, why = 0, []
    for rows in copies:
        if all(_old(st, limit) for _, _, st in rows):
            try:
                for sub, name, st in rows:
                    _deny(fds, sub, st)
            except OSError as e:
                size += sum(st.st_size for _, _, st in rows)
                why.append(f"{clean(os.path.join(sub, name))}: {e.strerror}")
    return size, why


def _remove(fds, rows):
    """Удалить файлы одной группы → ([удалённые байты по файлу], [что не вышло]). Файл подменён после осмотра, папка не
    даёт удалять или на файле либо папке флаг LOCKED — целы все; не удалился первый — второй не трогаем."""
    gone = []
    try:
        for sub, name, st in rows:
            now = os.stat(name, dir_fd=fds[sub], follow_symlinks=False)
            if (now.st_ino, now.st_ctime_ns, now.st_size) != (st.st_ino, st.st_ctime_ns, st.st_size):
                return gone, []
            _deny(fds, sub, now)
        for sub, name, st in rows:
            os.unlink(name, dir_fd=fds[sub])
            gone.append(st.st_size)
    except FileNotFoundError:
        pass
    except OSError as e:
        return gone, [f"{clean(os.path.join(sub, name))}: {e.strerror}"]
    return gone, []


def expire(base, t, days=ARCHIVE_DAYS):
    """Удалить из архива копий base файлы старше days (metis-1649) → (сколько удалено, [что не вышло]). Удаление
    необратимо, поэтому сомнение — оставить: только обычные файлы со своими именами в самом base, patches и untracked
    (_dirs, _copies), возраст ясен (_old) у всех файлов копии."""
    gone, limit = 0, t - days * 86400
    with _dirs(base) as (fds, bad, whole):
        for rows in _copies(fds, bad, whole):
            if all(_old(st, limit) for _, _, st in rows):
                cut, more = _remove(fds, rows)
                gone += len(cut)
                bad += more
    return gone, bad


def shrink(base, t, remove=True, cap=ARCHIVE_MAX_MB * 1024 * 1024, held=None):
    """Архив копий больше cap байт — удалить самые старые копии, пока не войдёт (metis-1583): патч и tar.gz вместе,
    журналы дней в предел не входят; моложе ARCHIVE_MIN_AGE и с неясным возрастом (_old) остаются. Неудаляемое само
    больше cap (_stuck) — предел недостижим, не удаляется ничего (metis-1680), а в список held пишется их объём
    (metis-1682). remove=False — только посчитать. → (сколько удалено, байт удалено, байт осталось, [что не вышло])."""
    sizes = []
    with _dirs(base) as (fds, bad, whole):
        copies = [rows for rows in _copies(fds, bad, whole) if rows[0][0]]
        copies.sort(key=lambda rows: max(max(st.st_mtime, st.st_ctime) for _, _, st in rows))
        total = left = sum(st.st_size for rows in copies for _, _, st in rows)
        stuck, why = _stuck(fds, copies, t - ARCHIVE_MIN_AGE) if remove else (0, [])
        if stuck > cap:
            bad, remove = bad + why, False
            if held is not None:
                held.append(stuck)
        for rows in copies if remove else ():
            if left <= cap:
                break
            if all(_old(st, t - ARCHIVE_MIN_AGE) for _, _, st in rows):
                cut, more = _remove(fds, rows)
                left -= sum(cut)   # не удалённое остаётся в счёте (metis-1680)
                sizes += cut
                bad += more
    return len(sizes), sum(sizes), total - sum(sizes), bad


def clock_steady(t, core):
    """Часам можно верить: проходы идут без перерыва и прыжка дольше CLOCK_WAIT, и так не меньше CLOCK_WAIT подряд
    (metis-1649). Прошлый проход и начало ровного хода — STATE/CLOCK_FILE. Часы, ушедшие вперёд, стёрли бы весь архив;
    первый проход, прыжок в любую сторону и долгий простой Mac начинают отсчёт заново."""
    was = core.read_json(core.path(CLOCK_FILE), {})
    last, since = (was.get("last"), was.get("since")) if isinstance(was, dict) else (None, None)
    good = all(isinstance(x, (int, float)) for x in (last, since)) and 0 <= t - last <= CLOCK_WAIT and since <= last
    since = since if good else t
    core.write_json(core.path(CLOCK_FILE), {"last": t, "since": since})
    return t - since >= CLOCK_WAIT


def expire_told(base, t, core):
    """Срок (expire) и предел места (shrink) архива за проход. Удаляют оба, только если часам можно верить (clock_steady);
    выход за предел называется и без этого. Удалённое по сроку — в вывод, по пределу — строкой журнала, сбой и лишнее, что
    убрать нельзя, — тревогой. core — ядро (path, read_json, write_json, tilde, alert_once, clear_once)."""
    gone, bad = 0, []
    try:
        steady = clock_steady(t, core)
    except OSError as e:   # время прохода не записалось: сверить часы нечем
        steady, bad = False, [f"{CLOCK_FILE}: {e.strerror}"]
    if steady:
        gone, bad = expire(base, t)
    held = []
    cut, freed, left, more = shrink(base, t, steady, held=held)
    bad = list(dict.fromkeys(bad + more))
    if gone:
        print(f"архив копий: удалено файлов старше {ARCHIVE_DAYS} дн. — {gone}")
    if cut:
        core.alert_once("watch-wt-archive-cap", f"{t}", f"архив копий: сверх предела {ARCHIVE_MAX_MB} МБ убрано — {cut} "
                        f"({freed // 1048576} МБ): {core.tilde(base)}", "watch")
    if left > ARCHIVE_MAX_MB * 1024 * 1024:
        why = "моложе суток, возраст неясен или не удаляется" if steady else "часы Mac идут ровно меньше 3 дней"
        if held:
            why = "неудаляемое старше суток само больше предела, остальные копии оставлены намеренно"
        core.alert_once("watch-wt-archive-over", time.strftime("%Y-%m-%d", time.localtime(t)),
                        f"архив копий {left // 1048576} МБ при пределе {ARCHIVE_MAX_MB} МБ, лишнее не убрано ({why}) — "
                        f"координатору: посмотреть {core.tilde(base)}", "watch")
    else:
        core.clear_once("watch-wt-archive-over")
    if bad:
        core.alert_once("watch-wt-archive", "; ".join(bad), f"архив копий {core.tilde(base)}: старое не убрано — "
                        + "; ".join(bad[:3]), "watch")
    elif steady:
        core.clear_once("watch-wt-archive")


def keep_on_timeout(fn):
    """Решение о копии (watch.wt_one): git не ответил в срок — («keep», причина), а не исключение на весь проход
    (metis-1649). Копия цела; уже собранный архив остаётся — после `worktree remove` он может быть единственным."""
    @functools.wraps(fn)
    def inner(*args, **kw):
        try:
            return fn(*args, **kw)
        except subprocess.TimeoutExpired as e:
            return "keep", f"git не ответил за {e.timeout:g} с"
    return inner


def fail_on_timeout(fn):
    """Команда (watch.wt_cmd): git не ответил в срок — причина последней строкой и код 1, а не трассировка
    (metis-1649)."""
    @functools.wraps(fn)
    def inner(*args, **kw):
        try:
            return fn(*args, **kw)
        except subprocess.TimeoutExpired as e:
            print(f"git не ответил за {e.timeout:g} с — ничего не убрано, повторите позже", file=sys.stderr)
            return 1
    return inner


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
    """Имя или путь для alerts.md: без управляющих знаков и разметки, не длиннее n; обрезанный кончается на «…»."""
    text = re.sub(r"[^\w./~ @+,=-]", "?", str(text))
    return text if len(text) <= n else text[:n - 1] + "…"


def _heaviest(counts):
    """{путь папки (кортеж частей): записей} → путь «a/b/c» до самой крупной; "" — корень копии. Ниже
    верхней спускаемся, только пока в подпапке больше половины записей: иначе крупная — сама папка."""
    path, total = (), 0
    while True:
        sub = Counter()
        for key, n in counts.items():
            if len(key) > len(path) and key[:len(path)] == path:
                sub[key[len(path)]] += n
        if not sub:
            break
        name, n = sub.most_common(1)[0]
        if n * 2 <= total if path else n <= counts[()]:
            break
        path, total = (*path, name), n
    return "/".join(path)


def why_long(wt, limit, deps_limit, skip, over):
    """Где в копии слишком много записей (metis-0912): тот же обход и счёт, что у watch.outward_links, — вне зависимостей и
    сборки (skip) до limit, внутри — до deps_limit. → хвост причины или "" (копия изменилась, предел не превышен). Без
    самих чисел: причина — значение alert_once, меняющийся счёт повторял бы тревогу. Вне skip называет путь до самой
    крупной папки (_heaviest, metis-1665). over() бросает, когда срок вышел."""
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
            free[tuple(parts)] += len(dirs) + len(files)
            if free.total() > limit * 4:  # хватает, чтобы назвать папку; дальше не обходим
                break
    if free.total() <= limit:
        return ""
    top = _heaviest(free)
    return f"вне зависимостей и сборки больше {limit}, больше всего " + (f"в «{clean(top, 300)}»" if top else "в корне копии")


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
