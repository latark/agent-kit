# ruff: noqa: F405
"""`pantheon outside probe` (metis-1548, lib/outside_probe.py): список проб плагина верен, заявка несёт только имя из
него, claude зовётся с Haiku и пределом, итог — в файле и карточке, предел суток, прерванный проход. claude подменён.
Запуск: python3.14 -I tests/test_outside_probe.py."""
import contextlib
import io
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _outside_common import *  # noqa: F403,E402
from _outside_common import _ROOT  # noqa: E402

M = O.sub_mod("probe")
Q = O.root("queue")


def quiet(fn, *a):
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        rc = fn(*a)
    return rc, out.getvalue()


# --- настоящий список плагина ----------------------------------------------------------------------------------------
try:
    real, why = M.probes(), ""
except ValueError as e:
    real, why = {}, e
check("probes.toml плагина проходит проверку", bool(real), why)
BOX = {"enabled": True, "failIfUnavailable": True, "allowUnsandboxedCommands": False}
OK = {"name": "p-one", "title": "т", "tasks": ["metis-0001"], "max_usd": 0.5, "timeout": 20, "prompt": "скажи ДА"}
BAD = {"Bash без песочницы": {"tools": ["Bash"]},
       "Bash с excludedCommands": {"tools": ["Bash"], "settings": {"sandbox": {**BOX, "excludedCommands": ["x"]}}},
       "Bash только в allow": {"allow": ["Bash(ls:*)"]}, "расход больше предела": {"max_usd": 1.5},
       "срок больше предела": {"timeout": 4000}, "файл вне папки": {"files": {"../x": "y"}},
       "лишнее поле": {"model": "opus"}, "bench": {"bench": "x"},
       "запись файлов": {"tools": ["Write"]}, "запись у субагента": {"agents": {"a": {"tools": ["Edit"], "model": "haiku"}}},
       "субагент без tools": {"agents": {"a": {"model": "haiku"}}},
       "субагент не на Haiku": {"agents": {"a": {"tools": ["Read"], "model": "opus"}}},
       "Bash у субагента без песочницы": {"agents": {"a": {"tools": ["Bash"], "model": "haiku"}}},
       "чужой сервер MCP": {"mcp": ["chrome-devtools"]}, "хуки в settings": {"settings": {"hooks": {}}},
       "песочница с allowWrite": {"tools": ["Bash"], "settings": {"sandbox": {**BOX, "filesystem": {"allowWrite": ["/"]}}}},
       "песочница с сетью": {"tools": ["Bash"], "settings": {"sandbox": {**BOX, "network": {"allowedDomains": ["*"]}}}}}
check("годная запись проходит", M.problem(OK) is None, M.problem(OK))
check("Bash в песочнице проходит", M.problem({**OK, "tools": ["Bash"], "settings": {"sandbox": BOX}}) is None)
for name, extra in BAD.items():
    check(f"отказ списка: {name}", bool(M.problem({**OK, **extra})))

fs = M.box({"sandbox": {**BOX, "filesystem": {"denyWrite": ["x"]}}})["sandbox"]["filesystem"]
check("Bash пробы: дом и STATE закрыты на чтение и запись, свои запреты целы", {HOME, STATE} <= set(fs["denyRead"])
      and {"x", HOME, STATE, f"/private/tmp/claude-{os.getuid()}"} <= set(fs["denyWrite"]), fs)

# --- свой список, подставной claude, карточка ------------------------------------------------------------------------
LIST, ARGV = os.path.join(_ROOT, "probes.toml"), os.path.join(_ROOT, "argv.json")
with open(LIST, "w", encoding="utf-8") as fh:
    fh.write('''[[probe]]
name = "good"
title = "т"
tasks = ["metis-0001"]
max_usd = 0.5
timeout = 60
prompt = "скажи ДА"
expect = "ДА"
present = ["in.txt", "made.txt"]
files = { "in.txt" = "x" }

[[probe]]
name = "bad"
title = "т"
tasks = ["metis-0001"]
max_usd = 0.5
timeout = 60
prompt = "скажи НЕТ"
expect = "НЕТ"
absent = ["made.txt"]
''')
M.list_file = lambda: LIST
BIN = os.path.join(_ROOT, "cbin")
os.makedirs(BIN)
with open(os.path.join(BIN, "claude"), "w", encoding="utf-8") as fh:
    fh.write(f"""#!{sys.executable}
import json, os, sys
json.dump({{"argv": sys.argv[1:], "cwd": os.getcwd(), "env": sorted(os.environ), "in": sys.stdin.read()}}, open({ARGV!r}, "w"))
open("made.txt", "w").close()
print(json.dumps({{"is_error": False, "result": "ДА", "total_cost_usd": 0.01}}))
""")
os.chmod(os.path.join(BIN, "claude"), 0o755)
real_env = M.env
M.env = lambda: {**real_env(), "PATH": BIN + os.pathsep + real_env()["PATH"]}
CARDS = os.path.join(HOME, "ai", "pantheon", "directions", "metis-pantheon", "tasks")
os.makedirs(CARDS)
CARD = os.path.join(CARDS, "metis-0001.md")
with open(CARD, "w", encoding="utf-8") as fh:
    fh.write("---\ntype: task\nid: metis-0001\ntitle: Проба\nstatus: waiting\nwaiting_on: metis-1548\nproject: Пантеон\ndirection: metis-pantheon\n"
             "created: 2026-12-28\nupdated: 2026-12-28\nschema_version: 1\n---\n\n# Проба\n\n## Журнал\n\n"
             "- 2026-12-28 10:00 — агент: создана\n")


def ask(name):
    rc, out = quiet(M.cmd_probe, [name])
    return rc, out, out.split()[1].rstrip(":") if rc == 0 else None


def result(rid):
    return P.read_json(os.path.join(Q, rid + ".result.json"))


rc, out, _ = ask("no-such-probe")
check("имени нет в списке — код 1, заявки нет", rc == 1 and not M.pending(), out)
base = {"v": 1, "id": "x", "kind": "probe", "time": "t", "by": "", "name": "good"}
check("заявка с одним именем принята", M.check(base) is None, M.check(base))
for k in ("cmd", "prompt", "model"):
    check(f"заявка с полем {k} — отказ", bool(M.check({**base, k: "x"})))

rc, out, rid = ask("good")
check("заявка подана и видна тику", rc == 0 and M.pending(), out)
os.environ["CLAUDECODE"] = "1"
check("проход из Claude Code не идёт", quiet(M.main, [])[0] == 2 and M.pending())
del os.environ["CLAUDECODE"]
rc, out = quiet(M.main, [])
res, full = result(rid), P.read_json(O.root("probes", rid + ".json"))
check("итог: код 0, расход и ответ в файле", rc == 0 and res.get("code") == 0 and full.get("usd") == 0.01
      and full.get("answer") == "ДА", (out, res, full))
got = P.read_json(ARGV)
argv = got.get("argv", [])
opt = {a: b for a, b in zip(argv, argv[1:], strict=False) if a.startswith("--")}
check("claude: Haiku, предел расхода, без настроек пользователя, поручение из списка", opt.get("--model") == "haiku"
      and float(opt.get("--max-budget-usd", 9)) == 0.5 and opt.get("--setting-sources") == ""
      and got.get("in") == "скажи ДА", argv)
check("ключи прохода в пробу не ушли", "GH_TOKEN" not in got.get("env", ["GH_TOKEN"]), got.get("env"))
check("временная папка удалена", bool(got.get("cwd")) and not os.path.exists(os.path.dirname(got["cwd"])), got.get("cwd"))
card = open(CARD, encoding="utf-8").read()
check("карточка: код и путь к итогу, статус прежний", f"({rid}): код 0" in card and f"probes/{rid}.json" in card
      and "status: waiting" in card, (card[-300:], out))

rid = ask("bad")[2]
quiet(M.main, [])
res = result(rid)
check("ожидания не сошлись — код 1 и обе причины", res.get("code") == 1 and "нет «НЕТ»" in res.get("note", "")
      and "есть made.txt" in res["note"], res)

rid = "20261228-100000-abcdef"
left = os.path.realpath(tempfile.mkdtemp(prefix=M.TMP_PREFIX))
P.write_json(M.live_file(), {"id": rid, "qdir": Q, "name": "good", "tmp": left})
os.unlink(ARGV)
check("прерванная проба видна тику", M.pending())
quiet(M.main, [])
check("прерванной пробе — итог, повтора нет", (P.read_json(O.root("runs", rid + ".json")) or {}).get("code") == 1
      and not os.path.exists(ARGV) and not M.pending())
check("временная папка прерванной пробы удалена", not os.path.exists(left), left)

rid = "20261228-100001-abcdef"
alien = os.path.realpath(tempfile.mkdtemp(prefix="alien-"))
P.write_json(M.live_file(), {"id": rid, "qdir": Q, "name": "gone", "tmp": alien})
quiet(M.main, [])
check("пробы нет в списке — итог есть, метка снята, чужая папка цела",
      (P.read_json(O.root("runs", rid + ".json")) or {}).get("code") == 1 and not M.pending() and os.path.isdir(alien))
os.rmdir(alien)

P.write_json(M.spend_file(), [[P.now(), M.DAY_USD - 0.1]])
rid = ask("good")[2]
quiet(M.main, [])
check("предел суток — отказ до запуска", result(rid).get("state") == "failed" and "сутки" in result(rid).get("why", "")
      and not os.path.exists(ARGV), result(rid))

print(f"{TOTAL[0] - len(FAILS)}/{TOTAL[0]} прошли")
sys.exit(1 if FAILS else 0)
