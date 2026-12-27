#!/usr/bin/env python3
"""Список разрешённых MCP окна — hooks/mcp_gate.py (metis-1051).

Запуск: python3 -I plugins/guard/tests/test_mcp_gate.py  (код выхода 0 — все прошли)
- разрешённый сервер и инструмент по шаблону — код 0; неразрешённый — код 2, причина последней строкой stderr;
- сервер «qmd__x» не проходит под записью «qmd»; пустой список — ни одного MCP; не mcp__ — не наше дело (0);
- плохой вход, нет аргумента списка, запись не по образцу — код 2 (защита не пропускает непонятное);
- каждая запись mcp и mcp_extra окон настоящей карты plugins-by-role.toml проходит образец хука; ни одно окно карты
  не получает execute_sql Supabase (возврат записи в карту — тест красный);
- ступень согласия Upstash и Vast (metis-1566): деньги, удаление и незнакомый инструмент — «ask», в bypassPermissions и
  dontAsk — «deny»; чтение и обычная работа — без вывода; прочие серверы не тронуты; вне списка окна — код 2 без вопроса;
- мутанты внутри теста: без проверки «__» в имени инструмента, без шаблона, с пропуском отказа — тест их ловит.
"""
import importlib.util
import json
import os
import re
import subprocess
import sys
import tomllib

HERE = os.path.dirname(os.path.abspath(__file__))
GATE = os.path.join(os.path.dirname(HERE), "hooks", "mcp_gate.py")
MAP = os.path.join(os.path.dirname(os.path.dirname(HERE)), "pantheon", "plugins-by-role.toml")
PY = sys.executable
results = []


def check(name, cond, extra=""):
    results.append(bool(cond))
    print(("ok   " if cond else "FAIL ") + name + ("" if cond else f"  {extra}"))


def load(src=None):
    """Модуль хука; src — подменённый текст (мутант)."""
    spec = importlib.util.spec_from_file_location("mcp_gate_t", GATE)
    m = importlib.util.module_from_spec(spec)
    if src is None:
        spec.loader.exec_module(m)
    else:
        exec(compile(src, GATE, "exec"), m.__dict__)
    return m


def ev(tool, name="PreToolUse"):
    return json.dumps({"hook_event_name": name, "tool_name": tool, "tool_input": {}}).encode()


def run(argv, raw, env=None):
    return subprocess.run([PY, "-I", GATE, *argv], input=raw, capture_output=True, timeout=30,
                          env={**os.environ, **(env or {})})


LIST = "qmd,chrome-devtools,supabase__list_*,supabase__execute_sql"
G = load()

r = run([LIST], ev("mcp__qmd__query"))
check("сервер из списка — код 0, без вывода", r.returncode == 0 and not r.stderr, r.stderr)
r = run([LIST], ev("mcp__chrome-devtools__click"))
check("сервер с дефисом — код 0", r.returncode == 0, r.stderr)
r = run([LIST], ev("mcp__supabase__list_tables"))
check("инструмент по шаблону supabase__list_* — код 0", r.returncode == 0, r.stderr)
r = run([LIST], ev("mcp__supabase__apply_migration"), {"PANTHEON_WINDOW": "athena-x"})
last = r.stderr.decode().strip().splitlines()[-1] if r.stderr.strip() else ""
check("supabase__apply_migration вне списка — код 2, причина последней строкой с окном и подсказкой",
      r.returncode == 2 and "mcp__supabase__apply_migration" in last and "athena-x" in last
      and "pantheon supabase migrate" in last, r.stderr)
r = run([LIST], ev("mcp__plugin_supabase_supabase__execute_sql"))
check("сервер вне списка (plugin_supabase_supabase) — код 2", r.returncode == 2, r.stderr)
r = run([LIST], ev("mcp__upstash__redis_delete"))
check("сервер вне списка (upstash) — код 2", r.returncode == 2, r.stderr)
r = run([LIST], ev("mcp__qmd__x__query"))
check("сервер «qmd__x» под записью «qmd» не проходит — код 2", r.returncode == 2, r.stderr)
r = run([LIST], ev("mcp__qmd___x"))
check("сервер «qmd_» под записью «qmd» (три подчёркивания) не проходит — код 2", r.returncode == 2, r.stderr)
r = run([LIST], ev("mcp__qmdx__query"))
check("сервер с тем же началом имени (qmdx) — код 2", r.returncode == 2, r.stderr)
r = run([LIST], ev("mcp__qmd__"))
check("пустое имя инструмента — код 2", r.returncode == 2, r.stderr)
r = run([LIST], ev("mcp__SUPABASE__list_tables"))
check("регистр имени сервера учитывается — код 2", r.returncode == 2, r.stderr)
r = run([""], ev("mcp__qmd__query"))
check("пустой список — ни одного MCP (код 2)", r.returncode == 2 and "ни одного" in r.stderr.decode(), r.stderr)
r = run([LIST], ev("Bash"))
check("не mcp__ — код 0 (matcher его не шлёт)", r.returncode == 0, r.stderr)
r = run([], ev("mcp__qmd__query"))
check("нет аргумента списка — код 2", r.returncode == 2 and "список" in r.stderr.decode(), r.stderr)
r = run([LIST, "лишний"], ev("mcp__qmd__query"))
check("два аргумента — код 2", r.returncode == 2, r.stderr)
r = run(["qmd,bad name"], ev("mcp__qmd__query"))
check("запись не по образцу — код 2 и её имя в причине", r.returncode == 2 and "bad name" in r.stderr.decode(), r.stderr)
r = run(["qmd,a___b"], ev("mcp__qmd__query"))
check("тройное подчёркивание в записи — не по образцу, код 2", r.returncode == 2, r.stderr)
for raw, what in ((b"not json", "не JSON"), (ev("mcp__qmd__query", "PostToolUse"), "не PreToolUse"),
                  (json.dumps({"hook_event_name": "PreToolUse"}).encode(), "нет tool_name"),
                  (b"\xff\xfe", "не UTF-8")):
    r = run([LIST], raw)
    check(f"плохой вход ({what}) — код 2", r.returncode == 2, r.stderr)

# образец записи карты — тот же
with open(MAP, "rb") as fh:
    real = tomllib.load(fh)
entries = [x for w in real["window"].values() for x in w.get("mcp", []) + w.get("mcp_extra", [])]
bad = [x for x in entries if not G.ENTRY.fullmatch(x)]
check("каждая запись mcp и mcp_extra окон настоящей карты проходит образец хука", entries and not bad, bad)
d = real["window"]["direction"]
allow = G.parse(",".join(d["mcp"] + d.get("mcp_extra", [])))
want_ok = ["mcp__qmd__query", "mcp__chrome-devtools__take_snapshot", "mcp__next-devtools__nextjs_index",
           "mcp__supabase__list_tables", "mcp__plugin_supabase_supabase__list_tables", "mcp__shadcn__x",
           "mcp__claude_ai_Claude_Docs__read", "mcp__plugin_context7_context7__query-docs"]
want_no = ["mcp__plugin_supabase_supabase__execute_sql", "mcp__supabase__execute_sql",
           "mcp__plugin_supabase_supabase__apply_migration",
           "mcp__supabase__apply_migration", "mcp__supabase__deploy_edge_function", "mcp__plugin_Notion_notion__search",
           "mcp__computer-use__click", "mcp__claude_ai_Gmail__send"]
check("окно направления: нужные серверы разрешены (chrome-devtools, next-devtools, shadcn, чтение supabase)",
      all(G.allowed(t, allow) for t in want_ok), [t for t in want_ok if not G.allowed(t, allow)])
check("окно направления: запись supabase, Notion, computer-use и незнакомый сервер — нет",
      not any(G.allowed(t, allow) for t in want_no), [t for t in want_no if G.allowed(t, allow)])
sql_ok = [w for w, v in real["window"].items() for srv in ("supabase", "plugin_supabase_supabase")
          if G.allowed(f"mcp__{srv}__execute_sql", G.parse(",".join(v.get("mcp", []) + v.get("mcp_extra", []))))]
check("ни одно окно карты не получает execute_sql Supabase (read_only по имени сервера не проверить)", not sql_ok,
      sql_ok)
pack_ok = [(w, srv) for w, v in real["window"].items() for srv in ("grafana", "upstash", "vast-ai")
           if G.allowed(f"mcp__{srv}__x", G.parse(",".join(v.get("mcp", []) + v.get("mcp_extra", []))))]
check("серверы пакета одного направления (grafana, upstash, vast-ai) — ни у одного окна общей карты, только в личной "
      "записи окна", not pack_ok, pack_ok)
h = real["window"]["hestia"]
check("Гестия: ни одного MCP", not G.allowed("mcp__qmd__query", G.parse(",".join(h["mcp"] + h.get("mcp_extra", [])))))

# мутанты: каждая ветка решения нужна
SRC = open(GATE, encoding="utf-8").read()


def mutant(old, new):
    src = SRC.replace(old, new, 1)
    assert src != SRC, old
    return load(src)


M1 = mutant('if not name or "__" in name or name.startswith("_"):', 'if not name or name.startswith("_"):')
check("мутант (нет проверки «__» в имени инструмента) пускает сервер qmd__x — тест это видит",
      M1.allowed("mcp__qmd__x__query", M1.parse("qmd")) and not G.allowed("mcp__qmd__x__query", G.parse("qmd")))
M1b = mutant('if not name or "__" in name or name.startswith("_"):', 'if not name or "__" in name:')
check("мутант (имя инструмента с «_» в начале) пускает сервер qmd_ — тест это видит",
      M1b.allowed("mcp__qmd___x", M1b.parse("qmd")) and not G.allowed("mcp__qmd___x", G.parse("qmd")))
M2 = mutant("if pat is None or fnmatch.fnmatchcase(name, pat):", "if True:")
check("мутант (шаблон инструмента не сверяется) пускает apply_migration — тест это видит",
      M2.allowed("mcp__supabase__apply_migration", M2.parse("supabase__list_*"))
      and not G.allowed("mcp__supabase__apply_migration", G.parse("supabase__list_*")))
M3 = mutant('if not rest.startswith(server + "__"):', 'if not rest.startswith(server):')
check("мутант (имя сервера без «__») пускает qmdx — тест это видит",
      M3.allowed("mcp__qmdxxquery", M3.parse("qmd")) and not G.allowed("mcp__qmdxxquery", G.parse("qmd")))
M4 = mutant("    if allowed(tool, entries):\n        return 0, \"\"", "    if True:\n        return 0, \"\"")
check("мутант (отказ пропущен) — decide даёт 0 там, где настоящий даёт 2",
      M4.decide([LIST], ev("mcp__upstash__x"))[0] == 0 and G.decide([LIST], ev("mcp__upstash__x"))[0] == 2)
M5 = mutant('return 2, "guard mcp: событие не разобрано', 'return 0, "guard mcp: событие не разобрано')
check("мутант (плохой вход пропущен) — тест это видит", M5.decide([LIST], b"x")[0] == 0 and G.decide([LIST], b"x")[0] == 2)

# --- ступень согласия Upstash и Vast (metis-1566) ---
UP, RUN = "mcp__upstash__", "redis_database_run_redis_commands"
SPEND_LIST = "qmd,upstash,plugin_upstash_upstash,vast-ai"
ASK = [
    (UP + "redis_database_create_new", {"name": "x"}), (UP + "redis_database_delete", {"database_id": "x"}),
    (UP + "redis_database_update_regions", {}), (UP + "redis_database_reset_password", {}),
    (UP + "redis_database_manage_backup", {"operation": "delete"}),
    (UP + "redis_database_manage_backup", {"operation": "restore"}),
    (UP + "qstash_schedules_manage", {"operation": "delete"}), (UP + "workflow_dlq_manage", {"action": "delete"}),
    (UP + "box_manage", {"action": "create"}), (UP + "box_manage", {"action": "delete"}), (UP + "box_manage", {}),
    (UP + "box_manage", {"action": ["list"]}), (UP + "box_agent_run", {}), (UP + "box_snapshots", {"action": "delete"}),
    (UP + RUN, {"commands": [["GET", "a"], ["flushall"]]}), (UP + RUN, {"commands": [["DEL", "a"]]}),
    (UP + RUN, {"commands": "FLUSHDB"}), (UP + RUN, {"commands": []}), (UP + RUN, {"commands": [[]]}), (UP + RUN, {}),
    (UP + "brand_new_tool", {}), ("mcp__plugin_upstash_upstash__redis_database_delete", {}),
    ("mcp__vast-ai__create_instance", {}), ("mcp__vast-ai__destroy_instance", {}),
]
PASS = [
    (UP + "redis_database_list_databases", {}), (UP + "redis_database_get_details", {}),
    (UP + "redis_database_manage_backup", {"operation": "create"}), (UP + "qstash_publish_message", {}),
    (UP + "qstash_schedules_manage", {"operation": "pause"}), (UP + "workflow_dlq_manage", {"action": "restart"}),
    (UP + "box_manage", {"action": "resume"}), (UP + "box_exec", {"command": "ls"}),
    (UP + RUN, {"commands": [["get", "a"], ["SET", "a", "1"]]}),
    ("mcp__plugin_upstash_upstash__redis_database_list_databases", {}),
    ("mcp__vast-ai__search_vast_ai_documentation", {"query": "x"}),
    ("mcp__qmd__redis_database_delete", {}),
]


def spend(tool, ti, mode="default", argv=(SPEND_LIST,)):
    """→ (код, решение или None, причина) настоящего процесса хука."""
    raw = json.dumps({"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": ti, "permission_mode": mode})
    r = run(list(argv), raw.encode())
    out = json.loads(r.stdout)["hookSpecificOutput"] if r.stdout.strip() else {}
    return r.returncode, out.get("permissionDecision"), out.get("permissionDecisionReason", "")


for tool, ti in ASK:
    for argv in ((SPEND_LIST,), ("--spend",)):
        got = spend(tool, ti, argv=argv)
        check(f"согласие: {tool[5:]} {ti} ({argv[0][:7]}) — ask", got[:2] == (0, "ask") and "spend" in got[2], got)
for tool, ti in PASS:
    for argv in ((SPEND_LIST,), ("--spend",)):
        got = spend(tool, ti, argv=argv)
        check(f"без вопроса: {tool[5:]} {ti} ({argv[0][:7]})", got[:2] == (0, None), got)
for mode in ("bypassPermissions", "dontAsk"):
    got = spend(UP + "redis_database_delete", {}, mode)
    check(f"режим {mode}: вопрос не показать — deny с причиной", got[:2] == (0, "deny") and mode in got[2], got)
    check(f"режим {mode}: чтение идёт", spend(UP + "redis_database_list_databases", {}, mode)[:2] == (0, None))
check("режим auto — ask", spend(UP + "redis_database_delete", {}, "auto")[1] == "ask")
got = spend(UP + "redis_database_delete", {}, argv=("qmd",))
check("вне списка окна — код 2, вопроса нет", got[:2] == (2, None), got)
for raw in (b"x", b"[]", b"{}", b"\xff"):
    r = run(["--spend"], raw)
    check(f"--spend, плохой вход {raw!r} — код 2 с причиной", r.returncode == 2 and b"guard mcp" in r.stderr, r.stderr)

with open(os.path.join(os.path.dirname(GATE), "hooks.json"), encoding="utf-8") as fh:
    pre = json.load(fh)["hooks"]["PreToolUse"]
rx = [g["matcher"] for g in pre if any(h["command"].endswith("mcp_gate.py\" --spend") for h in g["hooks"])]
names = [t for t, _ in ASK + PASS] + ["mcp__claude_ai_Upstash__x", "mcp__vastai__x"]
check("hooks.json: хук --spend есть, его matcher берёт те же серверы, что SPEND_SERVER",
      len(rx) == 1 and all(bool(re.search(rx[0], t)) == bool(G.SPEND_SERVER.search(t.split("__")[1])) for t in names), rx)

SPEND_MUTANTS = (
    ("незнакомый инструмент Upstash проходит", '        return f"Upstash: {name}"\n    return None',
     "        return None\n    return None"),
    ("инструмент Vast проходит", 'return None if name in VAST_OK else f"Vast: {name}"', "return None"),
    ("действие не сверяется", "isinstance(op, str) and op in free", "True"),
    ("команда Redis не сверяется", "if word.upper() not in REDIS_OK:", "if False:"),
    ("непонятные команды Redis проходят", "if not isinstance(cmds, list) or not cmds:\n            return",
     "if not isinstance(cmds, list) or not cmds:\n            return None and"),
    ("чтение спрашивает", "    if name in UPSTASH_OK:\n        return None\n", ""),
    ("регистр команды Redis", "word.upper() not in", "word not in"),
)
for what, old, new in SPEND_MUTANTS:
    m = mutant(old, new)
    check(f"мутант убит: {what}", any(m.spends(t, ti) is None for t, ti in ASK)
          or any(m.spends(t, ti) is not None for t, ti in PASS))
m = mutant('NO_ASK_MODES = ("bypassPermissions", "dontAsk")', "NO_ASK_MODES = ()")
raw = json.dumps({"tool_name": UP + "box_agent_run", "permission_mode": "bypassPermissions"}).encode()
check("мутант убит: в bypassPermissions «ask» вместо «deny»",
      [x.consent(raw)["hookSpecificOutput"]["permissionDecision"] for x in (m, G)] == ["ask", "deny"])

print(f"\n{sum(results)}/{len(results)}")
sys.exit(0 if all(results) else 1)
