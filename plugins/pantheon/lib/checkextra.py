"""Дополнительные предупреждения `pantheon check` без путей. Код выхода check они не меняют.

- Источник не прочитан (metis-0511, 0456 — decisions.md, owner-log/zeus.md, owner-log/board.jsonl): сверка слов владельца с задачами по нечитаемому файлу молча пропускает проход.
  Файл есть, а чтение падает — предупреждение с причиной, в плановом проходе (--quiet) одна тревога `check-unread`, пока
  список и причины те же. Файла нет — не сбой: новая установка.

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


def run(rc, rest, root, state, alert_once, clear_once):
    """rc — код check(): возвращается как есть. Указаны файлы — проверяли только их, лишнего не печатаем."""
    if any(not a.startswith("-") for a in rest):
        return rc
    bad = unread(sources(root, state))
    for x in bad:
        print(f"предупреждение · не прочитан {x}: сверка слов владельца с задачами по нему пропущена")
    if "--quiet" in rest:
        if bad:
            alert_once("check-unread", "; ".join(bad), f"не прочитан {', '.join(bad)} — сверка слов владельца с задачами "
                       "по нему пропущена: проверить права и кодировку файла", "check")
        else:
            clear_once("check-unread")
    return rc
