#!/usr/bin/env python3
"""Список разрешённых инструментов MCP окна роли (metis-1051, ревизия автономности 09.11 F1, решение владельца
[metis-1049-supabase] «А»).

Серверы MCP идут вне песочницы окна, а правила permissions.deny окна закрывают только серверы из [catalog] карты
plugins-by-role.toml. Сервер из .mcp.json проекта, пакета направления или плагина (supabase с записью в базу проекта)
шёл мимо всего. Этот хук — список «разрешено», а не «запрещено»: всё, что в нём не названо, — отказ.

Запуск — хук PreToolUse окна с matcher «mcp__.*» и onFailure "block" (его пишет `pantheon domains build`,
plugin_map.window_apply, из проверенного дерева guard рядом со строгим guard.py):
    /bin/sh hooks/python.sh hooks/mcp_gate.py "<запись>,<запись>,…"
Запись списка — «сервер» (все его инструменты) или «сервер__инструмент», в имени инструмента можно «*»
(«supabase__list_*»). Список окна — ключи mcp (серверы каталога) и mcp_extra (остальное) его записи в карте.

Решение по tool_name события «mcp__<сервер>__<инструмент>»:
  - «сервер» пускает mcp__<сервер>__<инструмент>, если в <инструмент> нет «__»: иначе сервер «qmd__x» из чужого
    .mcp.json прошёл бы под записью «qmd»;
  - «сервер__шаблон» — то же, и <инструмент> подходит под шаблон (fnmatch с учётом регистра).
Код 0 — разрешено (или инструмент не mcp__: matcher его не шлёт); код 2 и причина последней строкой stderr — отказ.
Плохой вход (не JSON, не PreToolUse, нет tool_name), нет аргумента списка или запись не по образцу — тоже код 2:
защита, которая не поняла вызов, его не пропускает. Пустой список («») — окну не разрешён ни один MCP.

Ступень согласия (metis-1566, решение владельца 09.11 [metis-1049-upstash-vast]: «полный доступ + согласие на деньги и
удаление»): у серверов Upstash и Vast вызов, который тратит деньги или удаляет, — вопрос владельцу («ask» хука, как
tg-taint; в окне роли его везёт Зевсу `pantheon perm ask`). Без вопроса идут только названные ниже чтение и обычная
работа (UPSTASH_OK, UPSTASH_OPS, REDIS_OK, VAST_OK); инструмент, которого в списках нет, спрашивает. Списки сверены с
@upstash/mcp-server 0.3.0 и https://docs.vast.ai/mcp (tools/list, 27.12.2026: только чтение документации). Вопрос не
показать (bypassPermissions, dontAsk) — отказ. Ступень идёт после списка окна: вне списка — отказ, как раньше.
Второй запуск — хук плагина guard для всех сессий, `mcp_gate.py --spend`: без списка окна, только эта ступень.

Только stdlib; Python 3.11+ (hooks/python.sh). Образец записи — тот же, что MCP_ENTRY в plugins/pantheon/lib/plugin_map.py
(связей между плагинами нет, храповик metis-0854): test_mcp_gate сверяет, что каждая запись настоящей карты проходит.
"""
import fnmatch
import json
import os
import re
import sys

# сервер — слова из [A-Za-z0-9-] через одиночное «_» (plugin_supabase_supabase, claude_ai_Claude_Docs); после «__» —
# шаблон инструмента, в нём ещё «*»
SERVER = r"[A-Za-z0-9-]+(?:_[A-Za-z0-9-]+)*"
ENTRY = re.compile(rf"({SERVER})(?:__([A-Za-z0-9*-]+(?:_[A-Za-z0-9*-]+)*))?")

# сервер Upstash или Vast под любым именем: upstash, plugin_upstash_upstash, vast-ai, vastai, claude_ai_Upstash
SPEND_SERVER = re.compile(r"(?:^|[_-])(upstash|vast)(?:ai)?(?=[_-]|$)", re.I)
UPSTASH_OK = frozenset("""
util_timestamps_to_date util_dates_to_timestamps
redis_database_list_databases redis_database_get_details redis_database_get_statistics redis_database_list_backups
redis_database_start_free
qstash_get_user_token qstash_publish_message qstash_logs_list qstash_logs_get qstash_dlq_list qstash_dlq_get
qstash_schedules_list workflow_logs_list workflow_logs_get workflow_dlq_list workflow_dlq_get
box_exec box_logs box_runs
""".split())
# инструмент → (поле действия, действия без вопроса)
UPSTASH_OPS = {
    "redis_database_manage_backup": ("operation", {"create"}),
    "qstash_schedules_manage": ("operation", {"create", "update", "pause", "resume"}),
    "workflow_dlq_manage": ("action", {"restart", "resume"}),
    "box_manage": ("action", {"list", "get", "pause", "resume"}),
    "box_preview": ("action", {"list", "create"}),
    "box_snapshots": ("action", {"list", "list_all"}),
}
REDIS_TOOL = "redis_database_run_redis_commands"
# чтение и запись ключей; удаление (DEL, HDEL, FLUSHALL…), скрипты и настройки сервера — с вопросом
REDIS_OK = frozenset("""
PING ECHO TIME DBSIZE INFO TYPE EXISTS TTL PTTL SCAN KEYS RANDOMKEY STRLEN GET MGET GETRANGE
HGET HMGET HGETALL HKEYS HVALS HLEN HEXISTS HSCAN LRANGE LLEN LINDEX LPOS SMEMBERS SISMEMBER SMISMEMBER SCARD SSCAN
SRANDMEMBER ZRANGE ZREVRANGE ZRANGEBYSCORE ZREVRANGEBYSCORE ZCARD ZCOUNT ZSCORE ZMSCORE ZRANK ZREVRANK ZSCAN
XRANGE XREVRANGE XLEN XINFO XREAD PFCOUNT GETBIT BITCOUNT JSON.GET JSON.MGET JSON.TYPE
SET SETEX PSETEX SETNX MSET MSETNX APPEND INCR INCRBY INCRBYFLOAT DECR DECRBY EXPIRE PEXPIRE EXPIREAT PEXPIREAT PERSIST
HSET HMSET HSETNX HINCRBY HINCRBYFLOAT LPUSH RPUSH LPUSHX RPUSHX LSET SADD ZADD ZINCRBY XADD PFADD SETBIT JSON.SET
""".split())
VAST_OK = frozenset(("search_vast_ai_documentation", "query_docs_filesystem_vast_ai_documentation"))
NO_ASK_MODES = ("bypassPermissions", "dontAsk")


def parse(arg):
    """Строка «а,б,в» → [(сервер, шаблон или None)]; ValueError — запись не по образцу. Пустая строка — []."""
    out = []
    for item in arg.split(",") if arg else []:
        m = ENTRY.fullmatch(item.strip())
        if not m:
            raise ValueError(f"запись «{item}» списка MCP не по образцу «сервер» или «сервер__инструмент»")
        out.append((m.group(1), m.group(2)))
    return out


def allowed(tool, entries):
    """True, если инструмент tool («mcp__сервер__инструмент») разрешён одной из записей entries (parse)."""
    if not tool.startswith("mcp__"):
        return False
    rest = tool[len("mcp__"):]
    for server, pat in entries:
        if not rest.startswith(server + "__"):
            continue
        name = rest[len(server) + 2:]
        if not name or "__" in name or name.startswith("_"):  # «qmd___x» — сервер «qmd_», а не инструмент «_x»
            continue
        if pat is None or fnmatch.fnmatchcase(name, pat):
            return True
    return False


def decide(argv, raw):
    """(код, причина) для аргументов хука argv и байтов события raw."""
    if len(argv) != 1:
        return 2, "guard mcp: хуку не передан список разрешённых MCP — вызов остановлен (пересобери окна: pantheon domains build)."
    try:
        entries = parse(argv[0])
    except ValueError as e:
        return 2, f"guard mcp: {e} — вызов остановлен (карта plugins-by-role.toml, пересборка окон)."
    try:
        ev = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        ev = None
    if not isinstance(ev, dict) or ev.get("hook_event_name") != "PreToolUse" or not isinstance(ev.get("tool_name"), str):
        return 2, "guard mcp: событие не разобрано (нужен PreToolUse с tool_name) — вызов остановлен."
    tool = ev["tool_name"]
    if not tool.startswith("mcp__"):
        return 0, ""
    if allowed(tool, entries):
        return 0, ""
    window = os.environ.get("PANTHEON_WINDOW") or "этого окна"
    names = ", ".join(s + (f"__{p}" if p else "") for s, p in entries) or "ни одного"
    return 2, (f"guard mcp: {tool} не в списке разрешённых MCP окна {window} (разрешены: {names}). Нужен ещё "
               "инструмент — правка plugins-by-role.toml (mcp или mcp_extra окна, ядро защит: «да» владельца); "
               "миграции Supabase — `pantheon supabase migrate`, а не MCP.")


def spends(tool, ti):
    """Что назвать владельцу, если вызов Upstash или Vast требует согласия; None — вызов идёт без вопроса."""
    server, _, name = tool.removeprefix("mcp__").partition("__")
    m = SPEND_SERVER.search(server) if tool.startswith("mcp__") else None
    if not m:
        return None
    ti = ti if isinstance(ti, dict) else {}
    if m.group(1).lower() == "vast":
        return None if name in VAST_OK else f"Vast: {name}"
    if name in UPSTASH_OK:
        return None
    if name in UPSTASH_OPS:
        field, free = UPSTASH_OPS[name]
        op = ti.get(field)
        return None if isinstance(op, str) and op in free else f"Upstash: {name}, {field} = {op}"
    if name == REDIS_TOOL:
        cmds = ti.get("commands")
        if not isinstance(cmds, list) or not cmds:
            return f"Upstash: {name}, команды не разобрать"
        for c in cmds:
            word = c[0] if isinstance(c, list) and c and isinstance(c[0], str) else ""
            if word.upper() not in REDIS_OK:
                return f"Upstash: команда Redis {word or 'не разобрана'}"
    else:
        return f"Upstash: {name}"
    return None


def consent(raw):
    """Решение хука (dict для stdout) для байтов события raw или None — спрашивать не о чем. ValueError — событие не
    разобрано."""
    ev = json.loads(raw.decode("utf-8"))
    if not isinstance(ev, dict) or not isinstance(ev.get("tool_name"), str):
        raise ValueError("нет tool_name")
    what = spends(ev["tool_name"], ev.get("tool_input"))
    if what is None:
        return None
    mode = ev.get("permission_mode")
    closed = mode in NO_ASK_MODES
    tail = (f"В режиме {mode} вопрос не показать, поэтому отказ: нужен режим с вопросами или «да» владельца через Зевса."
            if closed else "Разрешите, если согласны на эту трату или удаление.")
    return {"hookSpecificOutput": {
        "hookEventName": "PreToolUse", "permissionDecision": "deny" if closed else "ask",
        "permissionDecisionReason": f"Правило spend: {what} — вызов тратит деньги, удаляет или guard его не знает "
                                    f"(metis-1566). {tail}"}}


def main():
    argv, raw = sys.argv[1:], sys.stdin.buffer.read()
    code, why = (0, "") if argv == ["--spend"] else decide(argv, raw)
    if not code:
        try:
            out = consent(raw)
        except ValueError as e:
            code, why = 2, f"guard mcp: событие не разобрано ({type(e).__name__}) — вызов остановлен."
        else:
            if out:
                print(json.dumps(out, ensure_ascii=False))
    if why:
        sys.stderr.write(why + "\n")
    return code


if __name__ == "__main__":
    sys.exit(main())
