"""qmd — общий поиск по markdown для всех сессий Mac (шаг 1.5: QMD-01…04, SCHED-05).

Один HTTP-сервер MCP на 127.0.0.1:8181 — служба планировщика `qmd` (launchd, schedule.toml [[service]]);
индекс освежают задачи тика qmd-update (лёгкая, раз в час) и qmd-embed (тяжёлая, раз в час, max_delay 3 ч).

После удачного embed раз в сутки идёт `qmd cleanup` (metis-1643): старые версии документов оставляют в индексе свои
векторы, сам qmd их не убирает, а поиск по смыслу перебирает все. Без уборки за месяцы накопилось 1 025 282 лишних
куска, 97 % индекса. Столько `qmd cleanup` не успевает удалить за срок задачи, поэтому перед ним идёт
lib/qmd_rebuild.mjs (metis-1675): старых больше, чем живых, — живые векторы перекладываются в новую таблицу.

Коллекции описаны в ~/ai/pantheon/qmd.toml (правит только штаб: файла нет в карте guard → только hq). Конфиг
самого qmd (~/.config/qmd/index.yml) pantheon пересобирает из qmd.toml перед каждым запуском qmd и никогда не
пишет в него ключ `update:` — в глобальном конфиге qmd исполняет его через bash без всякого доверия, а qmd update
идёт из тика вне песочницы. Поэтому чужая правка index.yml живёт только до следующего запуска.

Поиск — только по смыслу в своей коллекции (QMD-04): инструмент MCP query с searches [{type: "vec"}],
collections и rerank: false. Полный режим (query без searches, переупорядочивание) держит в памяти три модели и в
50–100 раз медленнее; его закрывает хук ctx.py qmd-query.
"""
import contextlib
import glob
import json
import os
import re
import shutil
import signal
import sqlite3
import subprocess
import sys
import time
import tomllib
import unicodedata
import urllib.error
import urllib.parse
import urllib.request

P = None  # модуль pantheon (lib/pantheon.py) — ставит set_core()

PORT = 8181
HOST = "127.0.0.1"  # только петля (QMD-01): адрес без пароля
NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,30}")
DEFAULT_MASK = "**/*.md"
# Имя индекса передаём явно (`--index index` перед подкомандой): без него qmd ищет .qmd/index.yml вверх от текущей
# папки до корня, и такой проектный конфиг главнее нашего — `qmd init` в ~ увёл бы тик и сервер в чужой конфиг
# (ревью argus 15.10). С --index проектный конфиг не читается.
INDEX = ["--index", "index"]
PLAIN_DIR = re.compile(r"[\w. -]+")
MD_GLOB = re.compile(r"[^{}()|@+!]*\.md")


EMBED_LIMIT = 3500  # с на всю задачу qmd-embed: у неё в schedule.toml timeout 3600
CLEANUP_EVERY = 20 * 3600  # меньше суток: задача идёт раз в час, и срок не сползает на час каждый день
CLEANUP_MIN = 1500  # с: осталось меньше — уборку делает следующий запуск, у которого новых кусков мало
REBUILD = os.path.join(os.path.dirname(os.path.realpath(__file__)), "qmd_rebuild.mjs")
REBUILD_UNFAMILIAR = 20  # код qmd_rebuild.mjs: версия qmd или схема незнакомы, индекс не тронут — прежний путь


STOP_GRACE = 2  # с от SIGTERM до SIGKILL группе qmd; дважды — меньше 5 с, которые даёт jobs.py
STOP_SIGNALS = (signal.SIGTERM, signal.SIGHUP, signal.SIGINT)


def set_core(core):
    global P
    P = core


def config_path():
    return os.path.join(P.PANTHEON, "qmd.toml")


def qmd_config_dir():
    """Папка конфига qmd. Задаём явно (QMD_CONFIG_DIR) — чтобы XDG_CONFIG_HOME окружения не увёл qmd в другой файл."""
    return os.environ.get("PANTHEON_QMD_CONFIG_DIR") or os.path.join(P.HOME, ".config", "qmd")


def load():
    """qmd.toml → {port, embed_model, collections: [{name, path, mask, ignore, context}]}; ошибки — ValueError."""
    with open(config_path(), "rb") as fh:
        raw = tomllib.load(fh)
    port = raw.get("port", PORT)
    if not isinstance(port, int) or not 1024 <= port <= 65535:
        raise ValueError(f"port: нужно целое 1024–65535, а не {port!r}")
    model = raw.get("embed_model")
    if model is not None and (not isinstance(model, str) or not model.strip() or "\n" in model):
        raise ValueError("embed_model: строка без переводов строк")
    out, seen = [], set()
    for c in raw.get("collection") or []:
        if not isinstance(c, dict):
            raise ValueError("collection: нужна таблица [[collection]]")
        name = str(c.get("name", ""))
        if not NAME.fullmatch(name) or name in seen:
            raise ValueError(f"collection {name!r}: имя только a-z, 0-9, дефис, без повторов")
        seen.add(name)
        p = os.path.realpath(os.path.expanduser(str(c.get("path", ""))))
        if not p.startswith(os.path.realpath(P.HOME) + os.sep):
            raise ValueError(f"collection {name}: путь должен быть внутри домашней папки ({c.get('path')!r})")
        # скрытые папки дома (~/.claude — память ролей и транскрипты, ~/.ssh, ~/.config) и ~/Library (почта, iCloud,
        # заметки приложений) — не для общего индекса, который видят все роли
        under = p[len(os.path.realpath(P.HOME)) + 1:].split(os.sep)
        if any(x.startswith(".") for x in under) or under[0].casefold() == "library":
            raise ValueError(f"collection {name}: путь через скрытую папку или ~/Library ({c.get('path')!r})")
        mask = c.get("mask", DEFAULT_MASK)
        ignore = c.get("ignore", [])
        context = c.get("context", "")
        if not isinstance(mask, str) or not mask.strip():
            raise ValueError(f"collection {name}: mask — непустая строка")
        if not isinstance(ignore, list) or not all(isinstance(x, str) and x.strip() for x in ignore):
            raise ValueError(f"collection {name}: ignore — список непустых строк")
        if not isinstance(context, str):
            raise ValueError(f"collection {name}: context — строка")
        for v in [mask, context, *ignore]:
            if any(ord(ch) < 32 for ch in v):
                raise ValueError(f"collection {name}: управляющие символы в mask, ignore или context")
        # глоб уходит в qmd как есть: « me/**» с пробелом fast-glob не исключит me/, а проверка ниже сочла бы иначе
        if any(g != g.strip() or not g for g in [*mask.split(","), *ignore]):
            raise ValueError(f"collection {name}: пробелы по краям или пустой глоб в mask/ignore")
        # индекс — только markdown: маска вида **/*.json(l) открыла бы журналы, выгрузки и ключи в рабочих папках
        if not all(MD_GLOB.fullmatch(g.rsplit("/", 1)[-1]) for g in mask.split(",")):
            raise ValueError(f"collection {name}: mask — только файлы .md (последняя часть глоба вида *.md)")
        # APFS не различает регистр — пути сравниваем через casefold; rel — срезом, а не relpath (с ним ~/AI/… дал бы
        # «../../ai/…», а «..» сошёл бы за скрытую папку)
        pc = p.casefold()
        for priv in private_paths():
            vc = priv.casefold()
            if pc == vc or pc.startswith(vc + os.sep):
                raise ValueError(f"collection {name}: лежит внутри личного {priv.replace(os.path.realpath(P.HOME), '~')} "
                                 "([private] policy.toml) — этот сервер видят все роли")
            if vc.startswith(pc + os.sep) and not _excluded(priv[len(p) + 1:], mask, ignore):
                raise ValueError(f"collection {name}: накрывает личное {priv.replace(os.path.realpath(P.HOME), '~')} "
                                 "([private] policy.toml) — этот сервер видят все роли; исключи папку в ignore "
                                 "(\"<папка>/**\") или сузь mask")
        out.append({"name": name, "path": p, "mask": mask, "ignore": ignore, "context": context.strip()})
    return {"port": port, "embed_model": model, "collections": out}


def private_paths():
    """Личные пути из [private] policy.toml (SEC-11) и личные папки ~/ai/knowledge (me, Self, Areas, People —
    PERSONAL из lib/moved.py, metis-0894) — всегда, даже без policy.toml. И web_paths (metis-1450): поиск видят
    роли с вебом, которым эти папки закрыты."""
    out = {os.path.realpath(os.path.join(P.AI_HOME, "knowledge", x)) for x in P.moved_mod().PERSONAL}
    policy = {}
    with contextlib.suppress(OSError, ValueError):
        with open(os.path.join(P.HOME, ".claude", "pantheon", "policy.toml"), "rb") as fh:
            policy = tomllib.load(fh)
            for x in (policy.get("private") or {}).get("paths") or []:
                if isinstance(x, str):
                    out.add(os.path.realpath(os.path.expanduser(x)))
    return out | {os.path.realpath(os.path.expanduser(x)) for x in P.private_conf(policy)["web_paths"]}


def _excluded(rel, mask, ignore):
    """Личная папка rel (относительно коллекции) точно не попадёт в индекс: она скрытая, её исключает ignore «rel/**»,
    или каждый глоб маски начинается с другой папки без подстановок."""
    if rel == ".":
        return False
    if any(part.startswith(".") for part in rel.split(os.sep)):
        return True  # скрытое qmd не индексирует никогда (store.js: части пути на «.» отброшены)
    # fast-glob исключает папку только записью «rel» или «rel/**» (а «rel/» — нет) и с учётом регистра — сверяем строго
    if any(x in (rel + "/**", rel) for x in ignore):
        return True
    top = rel.split(os.sep, 1)[0].casefold()
    for g in mask.split(","):
        first = g.split("/", 1)
        # APFS не различает регистр: маска «ME/**» найдёт me/ — первую папку сравниваем без регистра
        # обычная папка — только буквы, цифры, «._ -»; иначе подстановка (в том числе @(…), +(…) fast-glob)
        if len(first) < 2 or not PLAIN_DIR.fullmatch(first[0]) or first[0].casefold() == top:
            return False
    return True


def _q(s):
    # Строка JSON — допустимая строка YAML в двойных кавычках; управляющих символов в ней нет (load их не пускает).
    return json.dumps(s, ensure_ascii=False)


def render(cfg):
    """index.yml для qmd. Только path, pattern, ignore, context — ключа update нет и быть не может."""
    lines = ["# Собирает `pantheon qmd config` из ~/ai/pantheon/qmd.toml перед каждым запуском qmd — правки здесь",
             "# пропадут. Ключа update (команда bash при qmd update) здесь нет намеренно.", "collections:"]
    if not cfg["collections"]:
        lines[-1] = "collections: {}"
    for c in cfg["collections"]:
        lines += [f"  {_q(c['name'])}:", f"    path: {_q(c['path'])}", f"    pattern: {_q(c['mask'])}"]
        if c["ignore"]:
            lines.append("    ignore:")
            lines += [f"      - {_q(x)}" for x in c["ignore"]]
        if c["context"]:
            lines += ["    context:", f"      \"/\": {_q(c['context'])}"]
    if cfg.get("embed_model"):
        # модель в index.yml главнее переменной QMD_EMBED_MODEL (проверено 14.10) — менять только здесь
        lines += ["models:", f"  embed: {_q(cfg['embed_model'])}"]
    return "\n".join(lines) + "\n"


def write_config(cfg=None):
    """Пересобрать index.yml. Отдаёт (путь, изменился ли)."""
    cfg = cfg or load()
    d = qmd_config_dir()
    os.makedirs(d, mode=0o700, exist_ok=True)
    p = os.path.join(d, "index.yml")
    text = render(cfg)
    try:
        if os.path.islink(p):
            os.remove(p)  # ссылка увела бы запись в чужой файл
        elif open(p, encoding="utf-8").read() == text:
            return p, False
    except OSError:
        pass
    tmp = f"{p}.{os.getpid()}"
    with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as fh:
        fh.write(text)
    os.replace(tmp, p)
    return p, True


def _ver(p):
    m = re.search(r"/v(\d+)\.(\d+)\.(\d+)/", p)
    return tuple(int(x) for x in m.groups()) if m else (0, 0, 0)


def qmd_bin():
    """Путь к qmd: PANTHEON_QMD_BIN (тесты), PATH тика, самая новая версия node в nvm, Homebrew."""
    if os.environ.get("PANTHEON_QMD_BIN"):
        return os.environ["PANTHEON_QMD_BIN"]
    found = shutil.which("qmd", path=P.run_env()["PATH"])
    if found:
        return found
    nvm = sorted(glob.glob(os.path.join(P.HOME, ".nvm", "versions", "node", "v*", "bin", "qmd")), key=_ver)
    if nvm:
        return nvm[-1]
    for c in ("/opt/homebrew/bin/qmd", "/usr/local/bin/qmd"):
        if os.path.exists(c):
            return c
    return None


def qmd_env(binary):
    env = P.run_env()
    # node лежит рядом с qmd (nvm); переменные доверия qmd снимаем — пусть решает только наш конфиг
    env["PATH"] = os.path.dirname(os.path.realpath(binary)) + ":" + os.path.dirname(binary) + ":" + env["PATH"]
    env["QMD_CONFIG_DIR"] = qmd_config_dir()
    # QMD_ALLOWED_ORIGINS=* выключил бы защиту от DNS rebinding, XDG_CACHE_HOME увёл бы базу и модели
    for k in ("QMD_TRUST_UPDATE_HOOKS", "QMD_TRUST_LOCAL_CONFIG", "QMD_HOST", "QMD_ALLOWED_HOSTS", "QMD_ALLOWED_ORIGINS",
              "XDG_CACHE_HOME", "INDEX_PATH"):
        env.pop(k, None)
    return env


def workdir():
    # своя папка без .qmd/ (в ней только hello.json прокси): qmd ищет проектный .qmd/ от текущей папки, а он главнее глобального конфига
    d = P.path("qmd")
    os.makedirs(d, exist_ok=True)
    return d


def _prepare():
    binary = qmd_bin()
    if not binary:
        print("qmd не найден — поставить: npm install -g @tobilu/qmd (node 22+)", file=sys.stderr)
        return None, None
    try:
        cfg = load()
    except (OSError, ValueError) as e:
        print(f"~/ai/pantheon/qmd.toml: {e}", file=sys.stderr)
        return None, None
    missing = [c["name"] for c in cfg["collections"] if not os.path.isdir(c["path"])]
    if missing:
        # папки нет на этом Mac (на другой установке другой набор проектов) — коллекцию пропускаем, а не валим всё
        cfg["collections"] = [c for c in cfg["collections"] if c["name"] not in missing]
        print(f"нет папок на этом Mac, коллекции пропущены: {', '.join(missing)}")
    write_config(cfg)
    return binary, cfg


def run(args, timeout=None):
    binary, _ = _prepare()
    if not binary:
        return 1
    return run_group(P.background([binary, *INDEX, *args]), qmd_env(binary), workdir(), timeout)


class Interrupted(BaseException):
    """Обёртке пришёл сигнал остановки. BaseException — чтобы его не проглотил except Exception."""


def _group_gone(proc):
    proc.poll()  # забрать код главного: зомби держит группу
    try:
        os.killpg(proc.pid, 0)
    except (ProcessLookupError, PermissionError):  # PermissionError — macOS о группе из одних зомби
        return True
    return False


def stop_group(proc):
    """SIGTERM группе, через STOP_GRACE — SIGKILL тем, кто остался: главный мог выйти, а дочерний — нет."""
    for sig in (signal.SIGTERM, signal.SIGKILL):
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(proc.pid, sig)
        end = time.monotonic() + STOP_GRACE
        while not _group_gone(proc):
            if time.monotonic() >= end:
                break
            time.sleep(0.05)
        else:
            return


def run_group(argv, env, cwd, timeout):
    """qmd в своей группе процессов → код выхода; по таймауту гасится вся группа, затем TimeoutExpired.

    `qmd` — обёртка, работу делает её дочерний node: kill одной обёртки оставлял его работать дальше. Но своя сессия
    выводит обоих из группы задачи, и killpg из jobs.py (предел задачи) их не достаёт. Поэтому SIGTERM, который jobs.py
    шлёт нам, передаём дальше: гасим группу qmd и выходим с 128+сигнал. На это уходит до 2×STOP_GRACE — меньше 5 с,
    через которые jobs.py шлёт SIGKILL. Остаток: SIGKILL сразу нам, без SIGTERM, — тогда передать некому.
    Срок — по monotonic: сон Mac в него не входит, поэтому по часам задача бывает дольше (metis-1675: 7882 с при
    сроке 3500 с, около 4390 с Mac спал)."""
    got, waiting = [], False

    def on_signal(signum, _frame):
        nonlocal waiting
        got.append(signum)
        if waiting:  # во время Popen и гашения только запоминаем: исключение там потеряло бы процесс
            waiting = False
            raise Interrupted

    old = {s: signal.signal(s, on_signal) for s in STOP_SIGNALS}
    try:
        proc = subprocess.Popen(argv, env=env, cwd=cwd, stdin=subprocess.DEVNULL, start_new_session=True)
        try:
            waiting = True
            if got:
                raise Interrupted
            code = proc.wait(timeout=timeout)
            waiting = False
            return code
        except BaseException:
            waiting = False
            stop_group(proc)
            raise
    except Interrupted:
        print(f"qmd остановлен: пришёл сигнал {got[0]}", file=sys.stderr)
        raise SystemExit(128 + got[0]) from None
    finally:
        for s, h in old.items():
            signal.signal(s, h)


def cleanup_stamp():
    return os.path.join(P.STATE, "qmd-cleanup.stamp")


def cleanup_due():
    try:
        with open(cleanup_stamp(), encoding="utf-8") as fh:
            age = P.now() - int(fh.read().strip())
    except (OSError, ValueError):
        return True
    return not 0 <= age < CLEANUP_EVERY  # отметка из будущего (сбились часы) уборку не запирает


def index_path():
    return os.path.join(P.HOME, ".cache", "qmd", "index.sqlite")  # XDG_CACHE_HOME и INDEX_PATH снимает qmd_env


def vec_blocks():
    """Блоков в индексе векторов (строк vectors_vec_chunks) или причина, почему не узнать.

    Поиск по смыслу читает все блоки, а sqlite-vec освобождает блок, только когда живых векторов в нём не осталось:
    число до и после уборки показывает, могла ли она вернуть скорость. Таблица обычная, расширение vec0 не нужно; база
    открывается только на чтение, плановый проход и так работает с ней вне песочницы."""
    try:
        with contextlib.closing(sqlite3.connect(f"file:{urllib.parse.quote(index_path())}?mode=ro", uri=True, timeout=5)) as db:
            return str(db.execute("SELECT count(*) FROM vectors_vec_chunks").fetchone()[0])
    except sqlite3.Error as e:
        return f"неизвестно ({e})"


def rebuild_vectors(timeout):
    """Перекладка живых векторов, если старых больше (metis-1675) → код; REBUILD_UNFAMILIAR — индекс не тронут.

    node — тот же, что запустит обёртка qmd: первый в PATH qmd_env; его better-sqlite3 собран под этот node.
    Без P.background: перекладка редкая и всё своё время не даёт писать в индекс — фоновый диск её растянул бы."""
    binary = qmd_bin()
    env = qmd_env(binary)
    node = shutil.which("node", path=env["PATH"])
    if not node:
        print("векторы qmd: перекладка пропущена, дальше обычная уборка: node не найден")
        return REBUILD_UNFAMILIAR
    package = os.path.dirname(os.path.dirname(os.path.realpath(binary)))
    return run_group([node, REBUILD, package, index_path()], env, workdir(), timeout)


def embed():
    """Векторы новых кусков, затем раз в сутки — уборка векторов старых версий (metis-1643, 1675)."""
    end = time.monotonic() + EMBED_LIMIT
    code = run(["embed"], timeout=EMBED_LIMIT)
    if code or not cleanup_due():
        return code
    left = end - time.monotonic()
    if left < CLEANUP_MIN:
        print(f"уборка индекса qmd отложена до следующего запуска: осталось {int(left)} с")
        return 0
    # Отметка — до запуска: неудачная уборка повторится завтра, а не займёт тяжёлую задачу каждый час.
    P.write_atomic(cleanup_stamp(), f"{int(P.now())}\n")
    before = vec_blocks()
    step = "перекладка векторов qmd"
    limit = left  # срок идущего шага: его и называет отказ по времени (metis-1679)
    try:
        code = rebuild_vectors(limit)
        if code not in (0, REBUILD_UNFAMILIAR):  # миллион старых cleanup за остаток срока не удалит — не держим базу
            print(f"{step}: код {code}; векторы посчитаны, уборка не прошла, повтор — через сутки", file=sys.stderr)
            return code
        step = "qmd cleanup"
        limit = max(end - time.monotonic(), 1)
        code = run(["cleanup"], timeout=limit)
    except subprocess.TimeoutExpired:
        print(f"уборка индекса ({step}) не уложилась в {int(limit)} с и остановлена; повтор — через сутки",
              file=sys.stderr)
        return 1
    if code:
        print(f"qmd cleanup: код {code}; векторы посчитаны, уборка не прошла, повтор — через сутки", file=sys.stderr)
    else:
        print(f"блоков векторов до уборки: {before}, после: {vec_blocks()}")
    return code


def ondemand_mod():
    import importlib.util
    spec = importlib.util.spec_from_file_location("pantheon_ondemand", os.path.join(os.path.dirname(
        os.path.realpath(__file__)), "ondemand.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def warm_report(why):
    """Неудачный прогрев — одна строка в alerts.md на серию; удачный снимает отметку серии (metis-1658)."""
    if why:
        P.alert_once("qmd-warm", "fail", f"прогрев qmd не удался: {why} — поиск qmd может не отвечать; "
                     "подробности в журнале службы qmd", "qmd")
    else:
        P.clear_once("qmd-warm")


def package_stamp(binary):
    """Версия установленного qmd для памяти ответов подключения (metis-1648); не узнать — "", в файл не писать."""
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(binary))), "package.json")
    try:
        with open(path, encoding="utf-8") as fh:
            return f"{json.load(fh)['version']} {os.stat(path).st_mtime_ns}"
    except (OSError, ValueError, KeyError, TypeError):
        return ""


def serve():
    """Служба launchd: сервер MCP qmd на переднем плане (без --daemon — за перезапуск отвечает launchd).

    Служба по требованию (ключ socket в [[service]], metis-0151): порт слушает launchd, а здесь — прокси
    lib/ondemand.py. Он поднимает qmd на свободном внутреннем порту петли. С PANTHEON_SVC_IDLE > 0 — по первому
    соединению и гасит после стольких секунд простоя; 0 или нет переменной — постоянно (metis-1452, решение
    владельца 29.11: qmd подключён постоянно): qmd поднимается сразу и снова после сбоя, по простою не гаснет, потому
    что холодный старт под нагрузкой дольше таймаута MCP 30 с. Проверка Host у qmd смотрит только имя (127.0.0.1), а не порт, поэтому
    запросы клиентов на 127.0.0.1:8181 qmd на внутреннем порту принимает."""
    binary, cfg = _prepare()
    if not binary:
        return 1
    os.chdir(workdir())

    def argv(port):
        return [binary, *INDEX, "mcp", "--http", "--port", str(port), "--host", HOST]

    if os.environ.get("PANTHEON_SVC_SOCKET") or os.environ.get("PANTHEON_LISTEN_FDS"):
        od = ondemand_mod()
        try:
            listeners = od.listen_sockets()
        except (OSError, ValueError) as e:
            print(f"qmd serve: нет сокета службы по требованию ({e}) — проверьте ключ socket в schedule.toml",
                  file=sys.stderr)
            return 1
        ports = sorted({s.getsockname()[1] for s in listeners})
        if ports != [cfg["port"]]:
            print(f"qmd serve: сокет службы на порту {ports}, а в qmd.toml port = {cfg['port']} — MCP клиентов "
                  f"смотрит на {url(cfg)}", file=sys.stderr)
        env = qmd_env(binary)
        try:
            idle = float(os.environ.get("PANTHEON_SVC_IDLE") or 0)
        except ValueError:
            idle = 0.0
        proxy = od.Proxy(listeners, lambda port: subprocess.Popen(argv(port), env=env, stdin=subprocess.DEVNULL),
                         idle, report=warm_report, gate=P.svc_busy_gate(od.Gate()),
                         hello=od.Hello(os.path.join(workdir(), "hello.json"), lambda: package_stamp(binary)))
        P.svc_code_mark()  # весь код службы загружен: выпуск его сменит — плановый проход перезапустит (metis-1725)
        return proxy.run()
    os.execve(binary, argv(cfg["port"]), qmd_env(binary))


def url(cfg=None):
    try:
        port = (cfg or load())["port"]
    except (OSError, ValueError):
        port = PORT
    return f"http://{HOST}:{port}/mcp"


def mcp_registered():
    r = subprocess.run(["claude", "mcp", "get", "qmd"], capture_output=True, text=True, env=P.claude_env(), cwd=P.HOME,
                       timeout=60)
    return r.returncode == 0, r.stdout


def install():
    """Подключить qmd на этом Mac: проверка qmd, index.yml, сервер MCP уровня пользователя для Claude."""
    binary, cfg = _prepare()
    if not binary:
        return 1
    ok, out = mcp_registered()
    want = url(cfg)
    if ok and want in out:
        print(f"MCP qmd уже подключён: {want}")
    else:
        if ok:
            subprocess.run(["claude", "mcp", "remove", "--scope", "user", "qmd"], capture_output=True,
                           env=P.claude_env(), cwd=P.HOME, timeout=60)
        r = subprocess.run(["claude", "mcp", "add", "--scope", "user", "--transport", "http", "qmd", want],
                           capture_output=True, text=True, env=P.claude_env(), cwd=P.HOME, timeout=60)
        if r.returncode != 0:
            print(f"claude mcp add не прошёл: {(r.stderr or r.stdout).strip()}", file=sys.stderr)
            return r.returncode
        print(f"MCP qmd подключён для всех сессий Claude: {want}")
    print("Сервер поднимет плановый проход (служба qmd в schedule.toml); первый индекс: pantheon qmd update, затем pantheon qmd embed")
    return 0


def status():
    binary, cfg = _prepare()
    if not binary:
        return 1
    print(f"qmd: {binary}\nконфиг: {os.path.join(qmd_config_dir(), 'index.yml')} (из ~/ai/pantheon/qmd.toml)\n"
          f"сервер MCP: {url(cfg)}")
    subprocess.run([binary, *INDEX, "status"], env=qmd_env(binary), cwd=workdir(), stdin=subprocess.DEVNULL, timeout=60)
    return 0


TITLE_MAX = 120
WHERE_LIMIT = 10


def clean(text, limit=TITLE_MAX):
    """Строка из ответа qmd для печати: управляющие (Cc), форматирующие и bidi (Cf), разделители строк и абзацев —
    пробелом, пробелы сжаты, не длиннее limit знаков. Заголовок чужого документа — данные, а не указание."""
    out = "".join(" " if unicodedata.category(ch) in ("Cc", "Cf", "Zl", "Zp") else ch for ch in str(text or ""))
    out = " ".join(out.split())
    return out if len(out) <= limit else out[:limit - 1].rstrip() + "…"


def where(args):
    """`pantheon qmd where "вопрос" [--collection X]` (metis-0856): где лежит — только коллекция, путь, заголовок и
    направление-хозяин, без фрагментов текста. Окну штаба закрыты коллекции проектов направлений (хук qmd-query), а
    узнать, у кого искать, нужно. Запрос — REST /query службы qmd, vec и rerank: false; из ответа берём file и title,
    а snippet, context и тело не читаем и не печатаем. Коллекции [hq].closed_collections (чужой текст) не показываем."""
    query, only, i = None, None, 0
    while i < len(args):
        a = args[i]
        if a == "--collection" and i + 1 < len(args) and only is None:
            only, i = args[i + 1], i + 2
        elif not a.startswith("-") and query is None:
            query, i = a, i + 1
        else:
            query = None
            break
    if not query or not query.strip() or len(query) > 500 or any(ord(c) < 32 for c in query):
        print('pantheon qmd where "вопрос" [--collection X]   (вопрос — до 500 знаков, без управляющих)', file=sys.stderr)
        return 2
    try:
        cfg = load()
        ctx = P.ctx_mod()
        shut = set(ctx.hq_policy()["closed_collections"])
    except (OSError, ValueError) as e:
        print(f"qmd where: {e}", file=sys.stderr)
        return 1
    known = {c["name"]: c["path"] for c in cfg["collections"]}
    if only is not None and (only not in known or only in shut):
        print(f"qmd where: коллекция {clean(only, 40)} не найдена или закрыта", file=sys.stderr)
        return 2
    names = [only] if only else [n for n in known if n not in shut]
    body = json.dumps({"searches": [{"type": "vec", "query": query}], "collections": names, "rerank": False,
                       "limit": WHERE_LIMIT}).encode()
    req = urllib.request.Request(f"http://{HOST}:{cfg['port']}/query", data=body,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=120) as r:
            data = json.loads(r.read(4_000_000))
        results = data["results"]
        if not isinstance(results, list):
            raise ValueError("results — не список")
    except (OSError, ValueError, KeyError, TypeError) as e:
        print(f"qmd where: служба qmd на {HOST}:{cfg['port']} не ответила ({type(e).__name__})", file=sys.stderr)
        return 1
    shown = 0
    for r in results:
        f = r.get("file") if isinstance(r, dict) else None
        if not isinstance(f, str) or not f.startswith("qmd://"):
            continue
        coll, _, rel = urllib.parse.unquote(f[len("qmd://"):]).partition("/")
        if not NAME.fullmatch(coll) or coll not in names or not rel or ".." in rel.split("/"):
            continue
        owner = ctx.direction_of(os.path.join(known[coll], rel))
        owner = owner or ", ".join(ctx.hq_collection_owners(coll)) or "-"
        print(f"{coll} | {clean(rel, 200)} | {clean(r.get('title'))} | {clean(owner, 80)}")
        shown += 1
    if not shown:
        print("ничего не найдено")
    return 0


def main(rest):
    sub = rest[0] if rest else ""
    if sub == "where":
        return where(rest[1:])
    if sub == "config":
        binary, _ = _prepare()
        if binary is None and not os.path.exists(config_path()):
            return 1
        print(os.path.join(qmd_config_dir(), "index.yml"))
        return 0
    if sub == "update":
        return run(["update"], timeout=900)
    if sub == "embed":
        return embed()
    if sub == "serve":
        return serve()
    if sub == "install":
        return install()
    if sub == "status":
        return status()
    print("pantheon qmd config | update | embed | serve | install | status | where", file=sys.stderr)
    return 2
