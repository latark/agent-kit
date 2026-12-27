"""Слова экрана `pantheon status`, которые собираются из меток и ответов системы. Модуль-лист: без P, зовётся через
_plugin_map_mod.

sync_lines — раздел «Синхронизация ~/.claude» по меткам sync.sh (metis-1247). `.sync-held` — карантин правок, строки
«ключ=значение»: files, hash, solo, reason. Слова — те же, что в `~/.claude/statusline.sh` (metis-1240), без приставки
«sync: »: одно состояние — одно имя на экране и в строке статуса. Меняешь слова здесь — поменяй и там.

host_name — имя Mac в первой строке экрана (metis-1030). Источники по порядку: PANTHEON_HOST, LocalHostName (scutil),
имя ядра. Ответ «Unknown», пустой или localhost — не имя: берётся следующий источник, а не нашлось ни в одном — причина
по каждому. Только для показа: сверку с primary_host ведёт P.host(), она прежняя.

sessions — список сессий для раздела «Сессии»: claude нет, не запустился или молчит дольше срока — строка с причиной, а
не трассировка вместо всего экрана (metis-1247).
"""
import os
import socket
import subprocess

PLAIN = ((".sync-incoming", "правка с другого компьютера — на доске"),
         (".sync-conflict", "конфликт с другим компьютером"),
         (".sync-error", "ошибка синхронизации"))
NOT_NAMES = {"", "unknown", "localhost", "(null)"}


def _scutil():
    """LocalHostName от scutil → (имя, причина отказа)."""
    try:
        r = subprocess.run(["scutil", "--get", "LocalHostName"], capture_output=True, text=True, timeout=5)
    except subprocess.TimeoutExpired:
        return "", "нет ответа за 5 с"
    except OSError as e:
        return "", type(e).__name__
    return (r.stdout, "") if r.returncode == 0 else ("", f"код {r.returncode}")


def _kernel():
    try:
        return socket.gethostname().split(".")[0], ""
    except OSError as e:
        return "", type(e).__name__


def host_name():
    """Имя Mac для показа или строка причины, почему его нет."""
    why = []
    for source, get in (("PANTHEON_HOST", lambda: (os.environ.get("PANTHEON_HOST") or "", "")),
                        ("scutil", _scutil), ("hostname", _kernel)):
        name, fail = get()
        name = " ".join(name.split())
        if name.lower() not in NOT_NAMES:
            return name
        why.append(f"{source} — {fail or (f'«{name}»' if name else 'пусто')}")
    return "имя Mac не определить (" + ", ".join(why) + ")"


def sessions(agents_all):
    """P.agents_all() для показа → (список сессий или None, строка причины). Сама agents_all по-прежнему бросает
    исключение: при запуске окна незапуск claude не должен сойти за «сессий нет» (metis-1175)."""
    try:
        data = agents_all()
    except subprocess.TimeoutExpired as e:
        return None, f"claude agents не ответил за {e.timeout:g} с"
    except OSError as e:
        return None, f"claude agents не запустился: {type(e).__name__}"
    return data, "" if data is not None else "claude agents не ответил"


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
