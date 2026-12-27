#!/usr/bin/env python3
"""Одобрение агента проекта: черновик, причины отказа, якоря YAML (metis-1531, lib/agent_ok.py). Остальное — test_owner_edit.

Запуск: python3 -I plugins/pantheon/tests/test_agent_ok.py  (код выхода 0 — все прошли)
Временный HOME и STATE, окно Touch ID и тревоги подменены, как в test_owner_edit.py. Проверяет:
  [черновик] файл --from удалён до применения — своя причина отказа с советом, одобрения нет; команда велит его держать;
             папки ~/.claude/pantheon ещё нет — проход её заводит (0700) и пишет одобрение;
  [якорь]    has_ref видит якорь в значении ключа-вложения (`[[x]:&a Bash]`) и ссылку сразу за «:»;
  [причина]  отказ называет, какой случай сработал: не закрыто, лишний текст, «#» у левого края, «? » и «: » строкой;
  [ключи]    текст, на который guard не советует approve-agent, она и правда не примет;
  [строки]   «82 строки» — склонение числа в вопросе.
"""
import atexit
import contextlib
import io
import json
import os
import shutil
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from _py311 import mkroot  # noqa: E402

_ROOT = os.path.realpath(mkroot("agent-ok-"))
atexit.register(shutil.rmtree, _ROOT, True)
HOME = os.path.join(_ROOT, "home")
STATE = os.path.join(HOME, ".local", "state", "pantheon")
os.makedirs(STATE)
os.makedirs(os.path.join(HOME, "ai", "pantheon"))
for k in [k for k in os.environ if k.startswith(("PANTHEON_", "GIT_", "CLAUDE", "XDG_"))]:
    os.environ.pop(k)
BASE_ENV = {"PANTHEON_STATE": STATE, "PANTHEON_HOME": os.path.join(HOME, "ai", "pantheon"), "PANTHEON_NO_NOTIFY": "1",
            "PANTHEON_TEST": "1"}
os.environ.update(dict(BASE_ENV, HOME=HOME))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "lib"))
import pantheon as P  # noqa: E402

OE = P.owner_edit_mod()
P.merge_mod().TEST = {"env": BASE_ENV}
AOK = OE.agent_mod()
OE.ask = lambda text: 1
P.idle_sec = lambda: 10.0 ** 6   # владелец не у Mac: окна Touch ID нет, только «да» в журнале
P.alert_once = lambda *a, **kw: None
PC = AOK.load_guard().protect_config
AGENTS = os.path.join(HOME, ".claude", "pantheon", "agents.toml")
AGENT = os.path.join(HOME, "projects", "projA", ".claude", "agents", "probe.md")
DRAFT = os.path.join(_ROOT, "work", "draft.md")
TEXT = "---\nname: probe\ndescription: d\ntools: Read, Bash\n---\nтело\n"
FAILS, TOTAL = [], [0]


def check(name, cond, extra=""):
    TOTAL[0] += 1
    print(("ok   " if cond else "FAIL ") + name + ("" if cond else f"  [{str(extra)[-800:]}]"))
    if not cond:
        FAILS.append(name)


def quiet(fn, *a):
    out, errb = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(errb):
        rc = fn(*a)
    return rc, out.getvalue(), errb.getvalue()


def write(p, text):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as fh:
        fh.write(text)


def read(p):
    with open(p, encoding="utf-8") as fh:
        return fh.read()


def fresh():
    for d in ("owner-edit", "owner-log", "logs"):
        shutil.rmtree(os.path.join(STATE, d), ignore_errors=True)


def reqs():
    out = []
    for d, _ in OE.queue_dirs():
        with contextlib.suppress(OSError):
            out += [json.loads(read(os.path.join(d, n))) for n in sorted(os.listdir(d)) if n.endswith(".req.json")]
    return out


def approve(*args):
    return quiet(P.main, ["packs", "approve-agent", *args])


def say_yes_and_run(req):
    """«Да» владельца в журнале и плановый проход → последняя строка журнала правок."""
    write(os.path.join(STATE, "owner-log", "zeus.md"),
          f"\n## {time.strftime('%Y-%m-%d %H:%M:%S')} · окно вопросов\nвопрос: {OE.question(req)}\n"
          "ответ: А — Да, применить\n")
    quiet(OE.main, ["run"])
    os.environ.clear()                 # clean_env прохода сняла окружение теста — вернуть
    os.environ.update(dict(BASE_ENV, HOME=HOME))
    p = os.path.join(STATE, "logs", "owner-edit.jsonl")
    return json.loads(read(p).splitlines()[-1]) if os.path.exists(p) else {}


def refused(fn, *a):
    """Причина Refuse или пустая строка."""
    try:
        fn(*a)
    except OE.Refuse as e:
        return str(e)
    return ""


write(os.path.join(STATE, "domains.json"), json.dumps({"domains": {"athena-proja": ["~/projects/projA"]}}))

# --- [черновик] ------------------------------------------------------------------------------------------------------
write(DRAFT, TEXT)
rc, out, errs = approve(AGENT, "--from", DRAFT)
q = reqs()
check("--from: заявка есть, команда велит не удалять черновик до применения", rc == 0 and len(q) == 1
      and "не удаляй" in out and "draft.md" in out.strip().splitlines()[-1], (rc, out, errs))
os.unlink(DRAFT)
last = say_yes_and_run(q[0])
check("черновик удалён до применения — своя причина и совет, одобрения нет", last.get("state") == "refused"
      and "черновика уже нет" in last.get("note", "") and "держи до её применения" in last.get("note", "")
      and "не тот текст" not in last.get("note", "") and not os.path.exists(AGENTS), last)
fresh()
write(DRAFT, TEXT)
approve(AGENT, "--from", DRAFT)
CONF = os.path.dirname(AGENTS)
had = os.path.lexists(CONF)   # новый Mac: ~/.claude/pantheon ещё нет, её заводит первая запись
last = say_yes_and_run(reqs()[0])
check("черновик на месте, папки ~/.claude/pantheon не было — одобрение записано, папка только для владельца", not had
      and os.path.exists(AGENTS) and OE.sha(TEXT) in read(AGENTS) and os.stat(CONF).st_mode & 0o777 == 0o700, (had, last))
fresh()
write(AGENT, TEXT + "ещё\n")
rc, out, errs = approve(AGENT)
check("без --from про черновик не говорит", rc == 0 and "Черновик" not in out, (rc, out, errs))

# --- [якорь] ---------------------------------------------------------------------------------------------------------
for first, rest, want in (
        ("[[x]:&a Bash]", [], True), ("[{x: 1}:*a]", [], True), ('["x":&a Bash]', [], True), ('{"x":*a}', [], True),
        ("", ["  - [[x]:&a Bash]"], True), ("[[x]:!t Bash]", [], True),
        ("[[x]:a, b]", [], False), ('{"x":"&a"}', [], False), ("[[x], y&a]", [], False), ("[[x] ]", [], False)):
    check(f"has_ref {first!r} {rest!r} → {want}", AOK.has_ref(first, rest) is want)

# --- [причина] -------------------------------------------------------------------------------------------------------
WHYS = (PC.UNCLOSED, PC.UNCLOSED_NESTED, PC.EXTRA_TEXT, PC.CUT_BY_HASH, PC.SPLIT_PAIR)
for value, want in ((' "x\ntools: Read\ncolor: x"', PC.UNCLOSED), (' "x" y', PC.EXTRA_TEXT),
                    ('\n  a: "x', PC.UNCLOSED_NESTED), (' "a\n# "\n  b"', PC.CUT_BY_HASH),
                    ("\n  ? a\n  : b", PC.SPLIT_PAIR)):
    why = refused(AOK.parse, f"---\nname: x\ndescription:{value}\n---\nт\n")
    check(f"parse description:{value!r}: причина — {want}", [w for w in WHYS if w in why] == [want]
          and "«description»" in why, why)
fresh()
write(DRAFT, '---\nname: probe\ndescription: "x\ntools: Read\ncolor: x"\n---\nт\n')
rc, out, errs = approve(AGENT, "--from", DRAFT)
check("approve-agent, «color: x\"» закрывает кавычку description: отказ называет случай, заявки нет", rc == 2
      and "«description»" in errs and PC.UNCLOSED in errs.strip().splitlines()[-1] and not reqs(), (rc, out, errs))

# --- [ключи] ---------------------------------------------------------------------------------------------------------
for fm, state in (("Tools: Read", "spelled"), ("allowed-tools: Bash", "spelled"),
                  ("tools: Read\npermission-mode: plan", "spelled"), ("tools: Bash\nHooks: {}", "refused"),
                  ("hooks: {}", "refused"), ("tools: Bash", "ask"), ("description: d", "ask")):
    text = f"---\nname: probe\n{fm}\n---\nт\n"
    write(DRAFT, text)
    why = refused(AOK.check, {"direction": "athena-proja", "path": "~/projects/projA/.claude/agents/probe.md",
                              "source": DRAFT, "text": text})
    check(f"{fm!r}: guard — {state}, approve-agent {'примет' if state == 'ask' else 'откажет'}",
          PC._agent_state(text) == state and bool(why) is (state != "ask"), (PC._agent_state(text), why))

# --- [строки] --------------------------------------------------------------------------------------------------------
for n, want in ((1, "строка"), (2, "строки"), (5, "строк"), (11, "строк"), (12, "строк"), (14, "строк"), (21, "строка"),
                (22, "строки"), (25, "строк"), (82, "строки"), (111, "строк"), (112, "строк"), (0, "строк")):
    check(f"{n} {want}", AOK._lines(n) == f"{n} {want}", AOK._lines(n))
fresh()
write(DRAFT, TEXT + "т\n" * (82 - len(TEXT.splitlines())))
approve(AGENT, "--from", DRAFT)
q = reqs()
check("вопрос владельцу: «82 строки»", len(q) == 1 and "(82 строки)" in OE.question(q[0], plain=True), q)

print(f"\n{TOTAL[0] - len(FAILS)}/{TOTAL[0]} прошли")
sys.exit(1 if FAILS else 0)
