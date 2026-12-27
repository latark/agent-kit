"""Слова экрана `pantheon status`, которые собираются из меток и ответов системы. Модуль-лист: без P, зовётся через
_plugin_map_mod.

sync_lines — раздел «Синхронизация ~/.claude» по меткам sync.sh (metis-1247). `.sync-held` — карантин правок, строки
«ключ=значение»: files, hash, solo, reason. Слова — те же, что в `~/.claude/statusline.sh` (metis-1240), без приставки
«sync: »: одно состояние — одно имя на экране и в строке статуса. Меняешь слова здесь — поменяй и там.
"""
import os

PLAIN = ((".sync-incoming", "правка с другого компьютера — на доске"),
         (".sync-conflict", "конфликт с другим компьютером"),
         (".sync-error", "ошибка синхронизации"))


def held_line(text):
    """Метка .sync-held → одна строка: что с карантином и где он ждёт."""
    kv = dict(ln.split("=", 1) for ln in text.splitlines() if "=" in ln)
    if kv.get("hash") == "error":  # проверки нет или она не сработала — про карантин ничего не известно
        return "проверка правок не сработала — ничего не отправлено (sync.log)"
    head = f"карантин (файлов: {kv.get('files') or '?'}) — "
    if kv.get("solo") != "1":
        return head + "на доске"
    return head + {"key": "похоже на ключ, держится здесь",
                   "old": "держится: другой Mac на прежнем sync.sh"}.get(kv.get("reason"), "держится здесь, без вопроса")


def sync_lines(cfg):
    """Строки раздела «Синхронизация ~/.claude» по меткам в папке cfg; пусто — всё в порядке."""
    out = []
    held = os.path.join(cfg, ".sync-held")
    if os.path.exists(held):
        try:
            with open(held, encoding="utf-8", errors="replace") as fh:
                out.append(held_line(fh.read()))
        except OSError as e:
            out.append(f"карантин правок — метка .sync-held не читается: {type(e).__name__}")
    return out + [what for name, what in PLAIN if os.path.exists(os.path.join(cfg, name))]
