"""Помощники `pantheon direction check` (metis-1043, 1046): чтение чужого AGENTS.md и итог project-tools.
Лист: ядро (P) не берёт, нужное приходит аргументами — pantheon.py зовёт отсюда функции из __all__ (pantheon._attach).
"""
import json
import os
import re
import stat
import subprocess

__all__ = ["TOOL_REFUSAL", "folder_tools_warning", "read_plain"]

TOOL_REFUSAL = "Отказ: <инструмент> — причина"
READ_MAX = 4 << 20


def read_plain(path, limit=READ_MAX):
    """Первые limit байт обычного файла текстом; нет файла, не читается, FIFO, устройство, папка — пусто. O_NONBLOCK:
    открытие FIFO без писателя иначе висит вечно, проверка типа — по уже открытому файлу (metis-1046)."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError:
        return ""
    with os.fdopen(fd, "rb") as fh:
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                return ""
            return fh.read(limit).decode("utf-8", "replace")
        except OSError:
            return ""


def folder_tools_warning(cmd, folder, shown):
    """Строка «ВНИМАНИЕ …» о папке или None: по карте стеков есть стек, а инструмента нет (`<cmd> check --json`), и в
    AGENTS.md папки нет пометки отказа. Команда упала или ответила не JSON — None: это совет, а не ворота. Ответ — JSON,
    но не словарь — строка о том, что сверки не было (metis-1046). shown — папка для вывода."""
    try:
        r = subprocess.run([cmd, "check", "--json", "--dir", folder], capture_output=True, text=True, timeout=60)
        data = json.loads(r.stdout) if r.returncode == 0 else {}
        if not isinstance(data, dict):
            return (f"ВНИМАНИЕ {shown}: инструменты не сверены — `project-tools check --json` вернул не словарь, а "
                    f"{type(data).__name__}")
        missing = [(m["tool"], m["stack"]) for m in data.get("missing") or []]
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
        return None
    refusals = [l for l in read_plain(os.path.join(folder, "AGENTS.md")).splitlines() if re.match(r"\W*отказ", l, re.I)]
    todo = [(t, st) for t, st in missing
            if not any(re.search(rf"(?<![\w-]){re.escape(t)}(?![\w-])", l) for l in refusals)]
    if not todo:
        return None
    return (f"ВНИМАНИЕ {shown}: стек есть, инструмента нет — " + ", ".join(f"{t} ({st})" for t, st in todo)
            + ". Подключить: навык project-tools (`project-tools check`); отказ — строка в AGENTS.md "
            + f"проекта «{TOOL_REFUSAL}»")
