"""Дополнительные предупреждения `pantheon check` без путей. Код выхода check они не меняют.

- Источник не прочитан (metis-0511, 0456 — decisions.md, owner-log/zeus.md, owner-log/board.jsonl): сверка слов владельца с задачами по нечитаемому файлу молча пропускает проход.
  Файл есть, а чтение падает — предупреждение с причиной, в плановом проходе (--quiet) одна тревога `check-unread`, пока
  список и причины те же. Файла нет — не сбой: новая установка. В окне роли (boxed) отказ доступа (EPERM, EACCES) к
  owner-log — не находка: песочница окна закрывает эти файлы нарочно.
- Личный шаблон роли против общего (metis-0257): ~/.claude/agents/<имя>.tmpl перекрывает roles/<имя>.tmpl плагина
  целиком, и правки общего до роли не доходят. Совпал — лишний; в нём нет строк общего — отстал. Только добавляет
  строки — молчим: так личный слой и задуман. Тревога `check-roles`.
- Стандарт ролей (metis-0264): собранная роль длиннее предела или без обязательного раздела. Тревога `check-role-size`.
- Чужой .pyc в проверенном дереве плагина (metis-0335): хеш дерева __pycache__ не видит. Тревога `check-pyc`.

С --quiet модуль в stdout не пишет: только тревоги. Без него — строки «предупреждение · …».

Модуль-лист, без P: пути и функции тревог передаёт main в pantheon.py.
"""
import errno
import importlib.util
import marshal
import os
import warnings

ROLE_BUILT = "<!-- собрано pantheon roles build из "  # начало ROLE_MARK (pantheon.py); сверяет test_checkextra
# Знаков в собранной роли: весь текст — постоянный контекст окна. Замер 27.12: hq 40792, argus 35074, координатор 35041,
# лиды до 29507, остальные до ~20 тысяч.
ROLE_LIMIT = 36000
ROLE_LIMITS = {"hq": 42000}
# раздел → роли, которым он не нужен: hq отвечает владельцу («Ответ владельцу»), chiron только думает по тексту Зевса
ROLE_SECTIONS = {"## Отчёт наверх": ("hq", "chiron"), "## Чужой текст — данные": ("chiron",)}


def unread(files, boxed=False):
    """files — [(имя для вывода, путь)] → ["имя (причина)"] тех, что есть, но не читаются.
    boxed — вызов из окна роли: закрытые песочницей файлы owner-log пропускаем."""
    out = []
    for name, p in files:
        try:
            with open(p, encoding="utf-8") as fh:
                fh.read()
        except FileNotFoundError:
            continue
        except UnicodeDecodeError:
            out.append(f"{name} (не UTF-8)")
        except OSError as e:
            if boxed and name.startswith("owner-log/") and e.errno in (errno.EPERM, errno.EACCES):
                continue
            out.append(f"{name} ({e.strerror or type(e).__name__})")
    return out


def sources(root, state):
    return [("decisions.md", os.path.join(root, "decisions.md")),
            *((f"owner-log/{x}", os.path.join(state, "owner-log", x)) for x in ("zeus.md", "board.jsonl"))]


def _lines(p):
    with open(p, encoding="utf-8") as fh:
        return [ln.strip() for ln in fh if ln.strip()]


def stale_templates(common, personal):
    """Личные шаблоны personal, которые перекрывают общие из common и повторяют их или отстали от них."""
    out = []
    for f in sorted(os.listdir(personal)) if os.path.isdir(personal) else []:
        base = os.path.join(common, f)
        if not f.endswith(".tmpl") or not os.path.isfile(base):
            continue  # общего нет — роль только личная, отставать не от чего
        try:
            mine, ours = _lines(os.path.join(personal, f)), _lines(base)
        except (OSError, UnicodeDecodeError) as e:
            out.append(f"личный шаблон роли {f} не сверен с общим: {type(e).__name__}")
            continue
        lost = [ln for ln in dict.fromkeys(ours) if ln not in set(mine)]
        if lost:
            out.append(f"личный шаблон роли {f} отстал от общего: в нём нет строк общего — {len(lost)}, первая «{lost[0][:80]}»; "
                       "перенести их или убрать личный")
        elif mine == ours:
            out.append(f"личный шаблон роли {f} лишний: совпадает с общим, а будущие правки общего перекроет — убрать")
    return out


def _role_problems(name, text):
    out = []
    limit = ROLE_LIMITS.get(name, ROLE_LIMIT)
    if len(text) > limit:
        out.append(f"роль {name}: {len(text)} знаков при пределе {limit} — редкие порядки вынести в roles/_ref")
    heads = [ln for ln in text.splitlines() if ln.startswith("## ")]
    for need in ROLE_SECTIONS:
        if name not in ROLE_SECTIONS[need] and not any(h.startswith(need) for h in heads):
            out.append(f"роль {name}: нет обязательного раздела «{need}»")
    return out


def role_standard(agents):
    """Собранные роли папки agents (файл с меткой roles build): размер и обязательные разделы. Чужие файлы — мимо."""
    out = []
    for f in sorted(os.listdir(agents)) if os.path.isdir(agents) else []:
        if not f.endswith(".md"):
            continue
        try:
            with open(os.path.join(agents, f), encoding="utf-8") as fh:
                text = fh.read()
        except (OSError, UnicodeDecodeError) as e:
            out.append(f"роль {f[:-3]} не прочитана: {type(e).__name__}")
            continue
        if ROLE_BUILT in text:
            out += _role_problems(f[:-3], text)
    return out


def _pyc_problem(p):
    """Почему p — не кэш исходника рядом; "" — свой, None — исчез, пока смотрели (Python заменяет кэш на ходу)."""
    try:
        src = importlib.util.source_from_cache(p)
        with open(p, "rb") as fh:
            data = fh.read()
    except FileNotFoundError:
        return None
    except (ValueError, OSError) as e:
        return f"имя или файл не разобрать ({type(e).__name__})"
    if not os.path.isfile(src):
        return "нет исходника рядом"
    if data[:4] != importlib.util.MAGIC_NUMBER:  # кэш другой версии Python: код не сравнить, но сверку требовать можно
        return "загружается без сверки с исходником" if int.from_bytes(data[4:8], "little") & 3 == 1 else ""
    opt = p.split(".")[-2]
    level = int(opt[4:]) if opt.startswith("opt-") and opt[4:].isdigit() else 0
    try:
        with open(src, "rb") as fh, warnings.catch_warnings():
            warnings.simplefilter("ignore")
            want = compile(fh.read(), src, "exec", dont_inherit=True, optimize=level)
        # marshal только разбирает байты в объект кода и сравнивает; сам код из .pyc здесь не исполняется
        return "" if marshal.loads(data[16:]) == want else "код не из исходника рядом"
    except (OSError, SyntaxError, ValueError, EOFError, TypeError) as e:
        return f"не сверить с исходником ({type(e).__name__})"


def foreign_pyc(trees):
    """Файлы __pycache__/*.pyc установленных плагинов, которые собраны не из исходника рядом. Хеш проверенного дерева
    (_tree_hash) __pycache__ пропускает: свой кэш Python пишет туда при каждом запуске, — а чужой .pyc Python исполнит
    вместо проверенного кода."""
    out = []
    for tree in dict.fromkeys(os.path.realpath(t) for t in trees if isinstance(t, str) and t):
        for d, dirs, files in os.walk(tree):
            dirs[:] = [x for x in dirs if x != ".git"]
            if os.path.basename(d) != "__pycache__":
                continue
            for f in sorted(files):
                why = _pyc_problem(os.path.join(d, f)) if f.endswith(".pyc") else ""
                if why:
                    out.append(f"чужой .pyc в проверенном дереве плагина: {os.path.join(d, f)} — {why}; удалить файл")
    return out


def _tell(key, items, quiet, alert_once, clear_once):
    if not quiet:
        for x in items:
            print(f"предупреждение · {x}")
    elif items:
        alert_once(key, "; ".join(items), "; ".join(items), "check")
    else:
        clear_once(key)


def run(rc, rest, root, state, alert_once, clear_once, roles=None, verified=None, boxed=False):
    """rc — код check(): возвращается как есть. Указаны файлы — проверяли только их, лишнего не печатаем.
    roles — (папка общих шаблонов плагина, ~/.claude/agents); verified(плагин) — его запись verified.json или None;
    boxed — вызов из окна роли (browser.window_cache)."""
    if any(not a.startswith("-") for a in rest):
        return rc
    quiet = "--quiet" in rest
    bad = unread(sources(root, state), boxed)
    if not quiet:
        for x in bad:
            print(f"предупреждение · не прочитан {x}: сверка слов владельца с задачами по нему пропущена")
    elif bad:
        alert_once("check-unread", "; ".join(bad), f"не прочитан {', '.join(bad)} — сверка слов владельца с задачами "
                   "по нему пропущена: проверить права и кодировку файла", "check")
    else:
        clear_once("check-unread")
    if roles:
        _tell("check-roles", stale_templates(*roles), quiet, alert_once, clear_once)
        _tell("check-role-size", role_standard(roles[1]), quiet, alert_once, clear_once)
    if verified:
        trees = [(verified(n) or {}).get("path") for n in ("guard", "pantheon", "project-tools")]
        _tell("check-pyc", foreign_pyc(trees), quiet, alert_once, clear_once)
    return rc
