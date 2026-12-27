"""Дополнительные предупреждения `pantheon check` без путей. Код выхода check они не меняют.

- Источник не прочитан (metis-0511, 0456 — decisions.md, owner-log/zeus.md, owner-log/board.jsonl): сверка слов владельца с задачами по нечитаемому файлу молча пропускает проход.
  Файл есть, а чтение падает — предупреждение с причиной, в плановом проходе (--quiet) одна тревога `check-unread`, пока
  список и причины те же. Файла нет — не сбой: новая установка.
- Личный шаблон роли против общего (metis-0257): ~/.claude/agents/<имя>.tmpl перекрывает roles/<имя>.tmpl плагина
  целиком, и правки общего до роли не доходят. Совпал — лишний; в нём нет строк общего — отстал. Только добавляет
  строки — молчим: так личный слой и задуман. Тревога `check-roles`.

Модуль-лист, без P: пути и функции тревог передаёт main в pantheon.py.
"""
import os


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
    return rc
