"""Перенос папок системы (metis-0899): одна таблица «старый путь → новый» на две команды.

`pantheon migrate-paths <перенос>… [--dry-run]` — разовый шаг после того, как папку перенесли:
  1. папки истории ~/.claude/projects/<ключ> — под новый ключ (только переименование папок: транскрипты *.jsonl не
     переписываются и поле cwd внутри не меняется — инвариант sessync «транскрипты только дописываются»): сама папка;
     её настоящие подпапки (ключ соседней папки вроде `agent-kit-old` — нет: в ключе «/» и «-» одинаковы, подпапку
     сверяет диск); папки старых worktree `<ключ>--claude-worktrees-<имя>`; для мастерской ещё ключи `<ключ>-<хвост>`,
     у которых папки нет ни на старом, ни на новом месте (удалённые задачи), если хвост не принадлежит живой соседней
     папке (в том числе под соседом вроде `workshop-keep`, чьей подпапки или worktree уже нет). Папка ключа, которая
     сама ссылка, не переносится и названа в выводе (код 1), её memory/ не читается. Ключи удалённых задач заменяются
     и в текстах. Ключ, где старый ключ стоит не в начале (вложенный `-Users-x--claude-projects--Users-x-…`), — нет. Новая
     папка уже есть — слияние по файлам: переносятся файлы и подпапки, которых там нет; файл с тем же именем не
     трогается («конфликт файл …», код 1); старая папка удаляется, только если опустела. --dry-run печатает план
     (папок, слияний, конфликтов) и ничего не меняет; без него — отказ, пока идёт sessync (`pgrep -f "sessync _run"`):
     он увидит переименование как удаление старых путей и выгрузку новых;
  2. записи projects в ~/.claude.json (доверие, mcpServers, allowedTools) — под новый путь;
  3. старые пути → новые во всех текстовых файлах ~/ai и ~/.claude, в том числе в архивах и закрытых задачах (Зевс
     06.11 06:06). Код agent-kit (рабочая копия на старом и новом месте) — нет: его пути меняет PR через шлюз.
  Шаги 2 и 3 пишут через временный файл рядом и os.replace: оборванный запуск оставляет файл прежним или новым целиком,
  а не обрезанным; права файла прежние. Не трогает историю git (.git), транскрипты сессий (~/.claude/projects/**,
  кроме memory/, и history.jsonl), кэши и код установленных плагинов (~/.claude/plugins), копии веток
  (.claude/worktrees) и личное в ~/ai/knowledge (me, Self, Areas, People — его меняет Мнемозина). Без --dry-run —
  только для переноса, который уже сделан: старой папки нет, новая есть; иначе отказ и ничего не меняет. Запускать
  при остановленных сессиях: Claude Code сам переписывает ~/.claude.json. Плановый проход её не вызывает (её нет в
  TICK_SUBCOMMANDS): запуск — разовый, вручную после переноса папки и «да» владельца на план.

workshop_root(home) — папка мастерской по факту на диске (вариант А, координатор 06.11 18:06): новая ~/ai/workshop,
если она есть и не ссылка, иначе старая (workshop в ~/projects). Правило — в pantheon.workshop_root (ядро): по нему
песочница окна workshop, `pantheon start workshop` и текст роли; здесь и в ctx.py — копии (argus-4 Б1), совпадение
трёх держит test_workshop_sockets.

`pantheon check --moved` — те же файлы (и личное, если читается, — только числом, без имён файлов): старый путь
сделанного переноса — предупреждение, чтобы агент не вернул его из памяти. Код 1 — старые пути есть, 0 — нет.
"""
import json
import os
import re
import subprocess

# Таблица переносов: имя → (старый, новый) — части пути от HOME. Части, а не «~/…» целиком: так таблица не попадает
# ни под замену, ни под check --moved.
MOVES = {
    "agent-kit": (("projects", "agent-kit"), ("ai", "agent-kit")),
    "workshop": (("projects", "workshop"), ("ai", "workshop")),
    "finances": (("projects", "other", "finances"), ("ai", "life", "finances")),
}
SKIP_NAMES = {".git", "node_modules", ".venv", "venv", "__pycache__", ".next", ".turbo"}
# ~/.claude: история и кэши сессий, код установленных плагинов — не живые файлы
CLAUDE_SKIP = {"projects", "plugins", "file-history", "shell-snapshots", "debug", "todos", "paste-cache", "session-env",
               "statsig", "telemetry", "backups", "cache", "logs", "ide", "downloads", "image-cache", "jobs",
               "history.jsonl"}
PERSONAL = ("me", "Self", "Areas", "People")   # ~/ai/knowledge/<x> — меняет Мнемозина
MAX_BYTES = 8 << 20
WT_MARK = "--claude-worktrees-"   # ключ папки истории worktree: <ключ папки>--claude-worktrees-<имя>
DELETED_TASKS = {"workshop"}      # переносы, у которых под папкой жили задачи, удалённые с диска (ключи без папки)
SESSYNC_WARN = ("sessync увидит переименование как удаление старых путей и выгрузку новых; если проверка удалений "
                "остановит — `sessync deletes`, разрешить — `sessync deletes --apply` (владелец)")


def keyify(p):
    """Путь → ключ папки истории Claude Code (~/.claude/projects/<ключ>): всё, кроме букв и цифр, — «-»."""
    return re.sub(r"[^A-Za-z0-9]", "-", p)


def paths(name, home):
    old, new = MOVES[name]
    return os.path.join(home, *old), os.path.join(home, *new)


def done(name, home):
    """Перенос сделан: старой папки нет, новая есть."""
    old, new = paths(name, home)
    return not os.path.lexists(old) and os.path.isdir(new)


def workshop_root(home):
    """Папка мастерской по факту: новая (~/ai/workshop), если она есть и не ссылка, иначе старая (workshop в ~/projects).
    Копия pantheon.workshop_root (ядро; окно workshop собирается по нему, не по этой) — совпадение держит
    test_workshop_sockets."""
    old, new = paths("workshop", home)
    return new if os.path.isdir(new) and not os.path.islink(new) else old


def _is_sub(d, rest, skip=()):
    """Есть ли под папкой d настоящая папка с ключом истории rest («-a-b»: d/a/b, d/a-b …). Ссылки не проходит;
    имена skip на первом уровне не смотрит."""
    if not rest:
        return True
    try:
        names = os.listdir(d)
    except OSError:
        return False
    for x in names:
        if x in skip:
            continue
        k = keyify("/" + x)
        p = os.path.join(d, x)
        if (rest == k or rest.startswith(k + "-")) and os.path.isdir(p) and not os.path.islink(p) \
                and _is_sub(p, rest[len(k):]):
            return True
    return False


def _ambiguous(key, sib):
    """Ключ может принадлежать живой соседней папке (…-agent-kit-old рядом с agent-kit): sib — {родитель: имя самой
    папки}; имя папки при сверке пропускается. Хватает и начала: сосед, чьё имя продолжает имя нашей папки, есть, а его
    подпапки или worktree из ключа уже нет."""
    return any(key.startswith(keyify(par) + "-")
               and (_is_sub(par, key[len(keyify(par)):], skip={own}) or _under_neighbour(key, par, own))
               for par, own in sib.items())


def _under_neighbour(key, par, own):
    """Ключ — живой соседней папки вида <own>-… или под ней."""
    try:
        names = os.listdir(par)
    except OSError:
        return False
    mine = keyify(os.path.join(par, own)) + "-"
    for x in names:
        p = os.path.join(par, x)
        k = keyify(p)
        if k.startswith(mine) and (key == k or key.startswith(k + "-")) and _is_dir(p):
            return True
    return False


def _is_deleted(rest, old, new, sib):
    """Хвост удалённой задачи: не worktree самой папки, подпапки нет ни на старом, ни на новом месте и живой соседней
    папке он не принадлежит."""
    return (not rest.startswith("--") and not any(_is_sub(b, rest) for b in (old, new))
            and not any(_ambiguous(keyify(b) + rest, sib) for b in (old, new)))


def deleted_tails(name, home):
    """Хвосты ключей удалённых задач (DELETED_TASKS) для замены в текстах. Ключи берутся и по старому, и по новому
    началу: после переноса папки истории уже под новым, а тексты могут помнить старый."""
    projects = os.path.join(home, ".claude", "projects")
    out = set()
    if name not in DELETED_TASKS or not os.path.isdir(projects) or os.path.islink(projects):
        return out
    old, new = paths(name, home)
    sib = {os.path.dirname(x): os.path.basename(x) for x in (old, new)}
    for key in os.listdir(projects):
        for pre in (keyify(old), keyify(new)):
            if key.startswith(pre + "-") and _is_deleted(key[len(pre):], old, new, sib):
                out.add(key[len(pre):])
    return out


def sub_keys(name, home):
    """Хвосты ключей истории ~/.claude/projects, которые — настоящие подпапки переносимой папки (старой или новой —
    какая есть на диске): «-plugins-guard» для …-agent-kit-plugins-guard. Ключ соседней папки (…-agent-kit-old,
    …-agent-kit-v2, …-workshop-notes) сюда не попадает: такой подпапки нет, а если есть и живая соседняя папка с тем же
    ключом — ключ неоднозначен и тоже не попадает. Ключи worktree (`--claude-worktrees-…`) прямо под папкой — нет."""
    projects = os.path.join(home, ".claude", "projects")
    old, new = paths(name, home)
    base = new if os.path.isdir(new) else old
    out = set()
    if not os.path.isdir(projects) or os.path.islink(projects):
        return out
    sib = {os.path.dirname(x): os.path.basename(x) for x in (old, new)}   # родитель → имя самой папки
    for key in os.listdir(projects):
        for pre in (keyify(old), keyify(new)):
            rest = key[len(pre):]
            if not key.startswith(pre + "-") or rest.startswith("--") or not _is_sub(base, rest):
                continue
            if _ambiguous(key, sib):
                continue   # соседняя живая папка с тем же ключом: чья история — не понять, не трогаю
            out.add(rest)
    return out


def rules(names, home, subs=None):
    """[(regex, замена)] по таблице: пути от ~, $HOME, /Users/<имя> и самого HOME; ключи истории -Users-<имя>-…
    Конец пути — не буква, не «-» и не «.буква» (точка в конце фразы — конец пути). Ключ истории — целиком: сама папка,
    её подпапка из subs ({перенос: хвосты}, по умолчанию sub_keys и deleted_tails) или worktree
    (`<ключ>--claude-worktrees-<имя>`: его папка истории переименовывается вместе), а не любой ключ с тем же
    началом."""
    homes = sorted({home, os.path.realpath(home)}, key=len, reverse=True)
    pre = "|".join([re.escape(h) for h in homes] + [r"~", r"\$HOME", r"\$\{HOME\}", r"/Users/[A-Za-z0-9._-]+"])
    kpre = "|".join([re.escape(keyify(h)) for h in homes] + [r"-Users-[A-Za-z0-9_-]+?"])
    out = []
    for n in names:
        old, new = MOVES[n]
        out.append((re.compile(rf"(?P<pre>{pre})/{re.escape('/'.join(old))}(?![\w-]|\.\w)"),
                    r"\g<pre>/" + "/".join(new)))
        found = subs[n] if subs is not None and n in subs else sub_keys(n, home) | deleted_tails(n, home)
        tails = sorted(found, key=len, reverse=True)
        alts = [re.escape(WT_MARK) + "[A-Za-z0-9-]+"] + [re.escape(t) for t in tails]   # worktree и подпапки
        sub = "(?P<sub>" + "|".join(alts) + ")?"
        out.append((re.compile(rf"(?P<pre>{kpre}){re.escape(keyify('/' + '/'.join(old)))}{sub}(?![A-Za-z0-9_.-])"),
                    r"\g<pre>" + keyify("/" + "/".join(new)) + r"\g<sub>"))
    return out


def _replace_file(p, data, expect=None):
    """Запись целиком: временный файл рядом, fsync, права прежнего файла, os.replace. Сбой — прежний файл цел.
    expect — текст, из которого собран data: файл к мгновению перед os.replace стал другим (его пишет Claude Code) —
    замены нет, временный файл убран. → True, если заменён."""
    import tempfile
    mode = os.stat(p).st_mode & 0o7777
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(p), prefix="." + os.path.basename(p) + ".", suffix=".moved")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, mode)
        if expect is not None and read_text(p) != expect:
            os.unlink(tmp)
            return False
        os.replace(tmp, p)
        return True
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def apply(text, rs):
    total = 0
    for rx, rep in rs:
        text, n = rx.subn(rep, text)
        total += n
    return text, total


def roots(home):
    """Где искать: ~/ai и ~/.claude."""
    return [os.path.join(home, "ai"), os.path.join(home, ".claude")]


def personal_dirs(home):
    return {os.path.join(home, "ai", "knowledge", x) for x in PERSONAL}


def is_personal(p, home):
    return any(p.startswith(d + os.sep) for d in personal_dirs(home))


def files(home, personal=False):
    """Живые файлы для замены и проверки (без ~/.claude.json — его разбирают отдельно). Ссылки не проходит. Код
    agent-kit (рабочая копия на старом и новом месте) — нет: его пути и тестовые данные ядра guard меняет PR через
    шлюз, а не перепись мимо него (argus-2 Б1 к PR #371)."""
    claude = os.path.join(home, ".claude")
    projects = os.path.join(claude, "projects")
    skip = set(paths("agent-kit", home)) | (set() if personal else personal_dirs(home))
    for root in roots(home):
        if not os.path.isdir(root) or os.path.islink(root):
            continue
        for d, dirs, names in os.walk(root):
            if d == claude:
                dirs[:] = [x for x in dirs if x not in CLAUDE_SKIP]
                names = [x for x in names if x not in CLAUDE_SKIP]
            dirs[:] = sorted(x for x in dirs if x not in SKIP_NAMES and os.path.join(d, x) not in skip
                             and not (x == "worktrees" and os.path.basename(d) == ".claude"))
            for x in sorted(names):
                p = os.path.join(d, x)
                if not os.path.islink(p) and os.path.isfile(p):
                    yield p
    # автопамять проектов — живая, транскрипты рядом с ней — история
    if os.path.isdir(projects) and not os.path.islink(projects):
        for key in sorted(os.listdir(projects)):
            mem = os.path.join(projects, key, "memory")
            if os.path.islink(os.path.dirname(mem)) or os.path.islink(mem) or not os.path.isdir(mem):
                continue
            for d, dirs, names in os.walk(mem):
                for x in sorted(names):
                    p = os.path.join(d, x)
                    if not os.path.islink(p) and os.path.isfile(p):
                        yield p


def read_text(p):
    """Текст файла или None: двоичный, не UTF-8, больше MAX_BYTES или не читается."""
    try:
        if os.path.getsize(p) > MAX_BYTES:
            return None
        with open(p, "rb") as fh:
            data = fh.read()
    except OSError:
        return None
    if b"\0" in data:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _walk_json(v, rs, conflicts):
    """Замена в ключах и строках JSON. → (новое значение, число замен)."""
    if isinstance(v, str):
        return apply(v, rs)
    if isinstance(v, list):
        out, n = [], 0
        for x in v:
            y, k = _walk_json(x, rs, conflicts)
            out.append(y)
            n += k
        return out, n
    if isinstance(v, dict):
        out, n = {}, 0
        for key, x in v.items():
            nk, k1 = apply(key, rs)
            y, k2 = _walk_json(x, rs, conflicts)
            if nk != key and (nk in v or nk in out):
                conflicts.append(nk)   # новый ключ уже есть: его запись остаётся, старая — тоже, под старым ключом
                nk, k1 = key, 0
            out[nk] = y
            n += k1 + k2
        return out, n
    return v, 0


def sessync_running():
    """Идёт ли sessync: папка блокировки ${XDG_STATE_HOME:-~/.local/state}/sessync/lock (её берёт любой запуск,
    и ручной `sessync`, `sessync deletes --apply`) или фоновый `sessync _run`. Переименование папок истории он увидит
    как удаление и выгрузку."""
    st = os.environ.get("XDG_STATE_HOME") or os.path.join(os.environ.get("HOME", ""), ".local", "state")
    if os.path.lexists(os.path.join(st, "sessync", "lock")):
        return True
    try:
        r = subprocess.run(["pgrep", "-f", "sessync _run"], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return False
    return r.returncode == 0 and bool(r.stdout.strip())


def history_renames(name, home):
    """[(ключ, новый ключ, вид)] папок истории ~/.claude/projects одного переноса: сама папка, настоящая подпапка,
    worktree и (для DELETED_TASKS) удалённая задача — хвост, которого нет на диске ни под старым, ни под новым местом
    и который не принадлежит живой соседней папке. Ключ, где старый ключ не в начале, не попадает."""
    projects = os.path.join(home, ".claude", "projects")
    if not os.path.isdir(projects) or os.path.islink(projects):
        return []
    old, new = paths(name, home)
    ok, nk = keyify(old), keyify(new)
    subs = sub_keys(name, home)   # только целый компонент пути: …-agent-kit-old — соседняя папка, не подпапка
    sib = {os.path.dirname(x): os.path.basename(x) for x in (old, new)}
    out = []
    for key in sorted(os.listdir(projects)):
        rest = key[len(ok):]
        if key == ok:
            kind = "папка"
        elif not key.startswith(ok + "-"):
            continue
        elif rest in subs:
            kind = "подпапка"
        elif rest.startswith(WT_MARK) and len(rest) > len(WT_MARK):
            kind = "worktree"
        elif name in DELETED_TASKS and _is_deleted(rest, old, new, sib):
            kind = "удалённая задача"
        else:
            continue
        out.append((key, nk + rest, kind))
    return out


def _is_dir(p):
    return os.path.isdir(p) and not os.path.islink(p)


def _merge(src, dst, dry_run, out, projects, tally):
    """Слияние папки src в существующую dst по файлам: чего в dst нет — переносится, одноимённый файл не трогается
    (конфликт), общие подпапки — рекурсивно. src удаляется, только если опустела. tally: moved, conflicts, failed."""
    rel = lambda q: os.path.relpath(q, projects)
    for x in sorted(os.listdir(src)):
        s, d = os.path.join(src, x), os.path.join(dst, x)
        if _is_dir(s) and _is_dir(d):
            _merge(s, d, dry_run, out, projects, tally)
        elif os.path.lexists(d):
            out(f"конфликт файл {rel(d)}: уже есть — не трогаю, старый остаётся в {rel(s)}")
            tally["conflicts"] += 1
        else:
            tally["moved"] += 1
            if not dry_run:
                try:
                    os.rename(s, d)
                except OSError as e:
                    out(f"сбой    история {rel(s)}: {e.strerror or e}")
                    tally["failed"] += 1
    if not dry_run:
        try:
            os.rmdir(src)   # опустела — убрать; нет — остаётся
        except OSError:
            pass


def _history_one(src, dst, key, target, kind, dry_run, out, projects, t):
    """Одна папка истории: переименование, слияние (новая уже есть) или конфликт (папка ключа — ссылка; новая не
    папка)."""
    if os.path.islink(src):
        out(f"конфликт история {key} → {target}: папка ключа — ссылка, не переношу")
        t["conflicts"] += 1
    elif not os.path.lexists(dst):
        out(f"история {key} → {target} ({kind})")
        t["renamed"] += 1
        if not dry_run:
            try:
                os.rename(src, dst)
            except OSError as e:
                out(f"сбой    история {key}: {e.strerror or e}")
                t["failed"] += 1
    elif _is_dir(src) and _is_dir(dst):
        before = dict(t)
        _merge(src, dst, dry_run, out, projects, t)
        out(f"слияние история {key} → {target} ({kind}): перенесено {t['moved'] - before['moved']}, "
            f"конфликтов {t['conflicts'] - before['conflicts']}")
        t["merged"] += 1
    else:
        out(f"конфликт история {key} → {target}: новая не папка — не переношу")
        t["conflicts"] += 1


def _history_step(names, home, dry_run, out):
    """Шаг 1: папки истории. → счётчики renamed, merged, conflicts, failed, moved; транскрипты не читаются и не
    переписываются."""
    projects = os.path.join(home, ".claude", "projects")
    t = {"renamed": 0, "merged": 0, "conflicts": 0, "failed": 0, "moved": 0}
    for n in names:
        for key, target, kind in history_renames(n, home):
            _history_one(os.path.join(projects, key), os.path.join(projects, target), key, target, kind,
                         dry_run, out, projects, t)
    return t


def claude_json(names, dry_run, home, out=print):
    """Шаг 2 migrate-paths для переносов names. → (замен, код: 0 или 1). Его же зовёт плановый проход
    (pantheon.fix_moved_claude_json): окно Claude Code, открытое до переноса, при выходе пишет ~/.claude.json из своей
    памяти и возвращает старые ключи (21.11, слово владельца «нужно сразу пофиксить»)."""
    return _claude_json_step(rules(names, home), home, dry_run, out)


def _claude_json_step(rs, home, dry_run, out):
    """Шаг 2: ~/.claude.json. → (число замен, код выхода)."""
    cj_path, rc = os.path.join(home, ".claude.json"), 0
    raw = read_text(cj_path) if os.path.isfile(cj_path) and not os.path.islink(cj_path) else None
    if raw is None:
        return 0, 0
    try:
        data = json.loads(raw)
    except ValueError:
        out("сбой    ~/.claude.json: не JSON — не трогаю")
        return 0, 1
    conflicts = []
    new, cj_n = _walk_json(data, rs, conflicts)
    for c in conflicts:
        c = c.encode("utf-8", "backslashreplace").decode("utf-8")   # половина суррогатной пары не печатается
        out(f"конфликт ~/.claude.json: запись {c} уже есть — старая оставлена под прежним ключом")
        rc = 1
    if cj_n:
        out(f"~/.claude.json: {cj_n}")
        if not dry_run:
            try:
                # сверка — после fsync, прямо перед os.replace: окно гонки с записью Claude Code — микросекунды
                # backslashreplace: одиночная половина суррогатной пары уходит обратно как \udXXX, а не роняет запись
                body = (json.dumps(new, ensure_ascii=False, indent=2) + "\n").encode("utf-8", "backslashreplace")
                if not _replace_file(cj_path, body, expect=raw):
                    out("~/.claude.json изменился во время замены (пишет Claude Code) — не трогаю, "
                        "повтор при следующем запуске")
                    cj_n, rc = 0, 1   # замены не было: ручной migrate-paths не кончается кодом 0
            except OSError as e:
                out(f"сбой    ~/.claude.json: {e.strerror or e}")
                rc = 1
    return cj_n, rc


def _text_step(rs, home, dry_run, out, short):
    """Шаг 3: текстовые файлы. → (файлов, замен, код выхода)."""
    n_files = n_rep = rc = 0
    for p in files(home):
        text = read_text(p)
        if text is None:
            continue
        new, k = apply(text, rs)
        if not k:
            continue
        n_files += 1
        n_rep += k
        out(f"{short(p)}: {k}")
        if not dry_run:
            try:
                _replace_file(p, new.encode("utf-8"))   # целиком или никак; права прежние
            except OSError as e:
                out(f"сбой    {short(p)}: {e.strerror or e}")
                rc = 1
    return n_files, n_rep, rc


def migrate(names, dry_run, home, out=print):
    """pantheon migrate-paths. → код выхода: 0 — сделано (или план при --dry-run), 1 — отказ, конфликт или сбой."""
    short = lambda p: "~" + p[len(home):] if p == home or p.startswith(home + "/") else p
    head = "--dry-run: ничего не меняю, только план" if dry_run else "перенос путей"
    out(f"{head}: " + ", ".join(f"{short(paths(n, home)[0])} → {short(paths(n, home)[1])}" for n in names))
    not_done = [n for n in names if not done(n, home)]
    for n in not_done:
        old, new = paths(n, home)
        why = "старая папка ещё на месте" if os.path.lexists(old) else "новой папки нет"
        out(("внимание " if dry_run else "отказ   ") + f"{n}: {why} — сначала перенести папку {short(old)} → {short(new)}")
    if not_done and not dry_run:
        out("ничего не изменено: перенос папок не сделан")
        return 1
    if not dry_run and sessync_running():
        out('отказ   идёт sessync (pgrep -f "sessync _run") — остановить его и повторить; ничего не изменено')
        return 1
    rs = rules(names, home)
    h = _history_step(names, home, dry_run, out)               # 1. папки истории
    cj_n, rc2 = _claude_json_step(rs, home, dry_run, out)      # 2. ~/.claude.json
    n_files, n_rep, rc3 = _text_step(rs, home, dry_run, out, short)   # 3. текстовые файлы
    rc = 1 if (h["conflicts"] or h["failed"] or rc2 or rc3) else 0
    out(f"личное ~/ai/knowledge/{{{','.join(PERSONAL)}}} не тронуто — его меняет Мнемозина")
    if dry_run:
        out(f"план истории: папок {h['renamed']}, слияний {h['merged']}, конфликтов {h['conflicts']}")
    out(f"итог: файлов {n_files}, замен {n_rep}, папок истории {h['renamed']}, замен в ~/.claude.json {cj_n}, "
        f"слияний {h['merged']}, конфликтов {h['conflicts']}" + (" — --dry-run, ничего не изменено" if dry_run else ""))
    out("внимание: " + SESSYNC_WARN)
    return rc


def check(home, names=None):
    """Старые пути сделанных переносов в живых файлах. → ([(файл, число)] без личного, [имена несделанных переносов],
    число личных файлов со старыми путями). Личное (~/ai/knowledge/{me,Self,Areas,People}) — только числом: имя
    личного файла не должно попасть в тревогу и вывод, которые читают роли (argus-2 Б2 к PR #371)."""
    names = list(names or MOVES)
    moved = [n for n in names if done(n, home)]
    found, n_personal = [], 0
    if not moved:
        return found, [n for n in names if n not in moved], 0
    rs = rules(moved, home)
    cj = os.path.join(home, ".claude.json")
    for p in list(files(home, personal=True)) + ([cj] if os.path.isfile(cj) and not os.path.islink(cj) else []):
        text = read_text(p)
        if text is None:
            continue
        k = sum(len(rx.findall(text)) for rx, _ in rs)
        if k and is_personal(p, home):
            n_personal += 1
        elif k:
            found.append((p, k))
    return found, [n for n in names if n not in moved], n_personal
