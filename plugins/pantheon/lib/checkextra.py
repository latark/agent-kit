"""Дополнительные предупреждения `pantheon check` без путей. Код выхода check они не меняют.

- Источник не прочитан (metis-0511, 0456 — decisions.md, owner-log/zeus.md, owner-log/board.jsonl): сверка слов владельца с задачами по нечитаемому файлу молча пропускает проход.
  Файл есть, а чтение падает — предупреждение с причиной, в плановом проходе (--quiet) одна тревога `check-unread`, пока
  список и причины те же. Файла нет — не сбой: новая установка.
- Личный шаблон роли против общего (metis-0257): ~/.claude/agents/<имя>.tmpl перекрывает roles/<имя>.tmpl плагина
  целиком, и правки общего до роли не доходят. Совпал — лишний; в нём нет строк общего — отстал. Только добавляет
  строки — молчим: так личный слой и задуман. Тревога `check-roles`.
- Стандарт ролей (metis-0264): собранная роль длиннее предела или без обязательного раздела. Тревога `check-role-size`.

Модуль-лист, без P: пути и функции тревог передаёт main в pantheon.py.
"""
import os

ROLE_BUILT = "<!-- собрано pantheon roles build из "  # начало ROLE_MARK (pantheon.py); сверяет test_checkextra
# Знаков в собранной роли: весь текст — постоянный контекст окна. Замер 27.12: hq 40792, argus 35074, координатор 35041,
# лиды до 29507, остальные до ~20 тысяч.
ROLE_LIMIT = 36000
ROLE_LIMITS = {"hq": 42000}
# раздел → роли, которым он не нужен: hq отвечает владельцу («Ответ владельцу»), chiron только думает по тексту Зевса
ROLE_SECTIONS = {"## Отчёт наверх": ("hq", "chiron"), "## Чужой текст — данные": ("chiron",)}


def unread(files):
    """files — [(имя для вывода, путь)] → ["имя (причина)"] тех, что есть, но не читаются."""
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


def _tell(key, items, quiet, alert_once, clear_once):
    for x in items:
        print(f"предупреждение · {x}")
    if quiet and items:
        alert_once(key, "; ".join(items), "; ".join(items), "check")
    elif quiet:
        clear_once(key)


def run(rc, rest, root, state, alert_once, clear_once, roles=None):
    """rc — код check(): возвращается как есть. Указаны файлы — проверяли только их, лишнего не печатаем.
    roles — (папка общих шаблонов плагина, ~/.claude/agents)."""
    if any(not a.startswith("-") for a in rest):
        return rc
    quiet = "--quiet" in rest
    bad = unread(sources(root, state))
    for x in bad:
        print(f"предупреждение · не прочитан {x}: сверка слов владельца с задачами по нему пропущена")
    if quiet:
        if bad:
            alert_once("check-unread", "; ".join(bad), f"не прочитан {', '.join(bad)} — сверка слов владельца с задачами "
                       "по нему пропущена: проверить права и кодировку файла", "check")
        else:
            clear_once("check-unread")
    if roles:
        _tell("check-roles", stale_templates(*roles), quiet, alert_once, clear_once)
        _tell("check-role-size", role_standard(roles[1]), quiet, alert_once, clear_once)
    return rc
