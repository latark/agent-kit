#!/usr/bin/env python3
"""web-private (metis-1450): роль с вебом не читает личное владельца ([private] web_paths), остальное — как было.

На подменённом HOME (настоящее личное не читается), решение — хук PreToolUse внутри процесса теста (_guard_common.run):
- веб роли — по tools и disallowedTools её файла (~/.claude/agents, затем .claude/agents проекта); файла нет — есть;
- личное закрыто Read, Grep, Glob и Bash: прямой путь, обход папки выше, ссылка, другой регистр, /System/Volumes/Data;
  рабочее открыто; роль без веба, сам координатор и личная сессия владельца — без изменений;
- своя папка направления открыта, чужая в ~/ai/life закрыта; слово владельца открывает названный файл, соседний — нет;
  grant read окна открывает путь до срока; owner-copy этим правилом не судится; текст отказа говорит, как открыть.

Запуск: python3 -I plugins/guard/tests/test_web_private.py   (код 0 — все прошли)
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _guard_common import RULES, run  # noqa: E402

HOOKS = os.path.dirname(RULES)
results = []


def check(name, ok, info=None):
    results.append(bool(ok))
    print(("ok  " if ok else "FAIL") + " " + name + ("" if ok or not info else "\n     " + str(info)[:700]))


root = os.path.realpath(tempfile.mkdtemp(prefix="guard-webprivate-"))
home = os.path.join(root, "home")
H = lambda rel: os.path.join(home, rel)  # noqa: E731


def touch(rel, text="x"):
    os.makedirs(os.path.dirname(H(rel)), exist_ok=True)
    with open(H(rel), "w", encoding="utf-8") as fh:
        fh.write(text)


for rel in ("ai/life/finances/a.csv", "ai/life/finances/b.csv", "ai/life/health/h.md", "Documents/Private/p.pdf",
            "Documents/work.md", "Downloads/d.csv", "Library/Mail/V10/m.emlx", "Library/Messages/chat.db",
            "Library/Containers/com.apple.mail/x", "projects/shop/src/a.py", "ai/knowledge/wiki/w.md",
            "ai/pantheon/STATUS.md", "ai/workshop/visa/n.md"):
    touch(rel)
os.symlink(H("ai/life/health"), H("projects/shop/link"))
for role, head in {
        "prometheus": "disallowedTools: Agent, mcp__x", "dev-opus": "disallowedTools: Agent", "workshop": "model: x",
        "momus": "tools: Read, Grep, WebSearch\ndisallowedTools: Bash", "hq": "disallowedTools: WebFetch, WebSearch",
        "chiron": "disallowedTools: WebFetch, WebSearch", "domain-coordinator": "disallowedTools: WebFetch, WebSearch",
        "tg-reader": "tools: Read, Grep, Glob", "block": "disallowedTools:\n  - WebFetch\n  - WebSearch\nmodel: x",
        "half": "disallowedTools: WebFetch", "charon": "tools: Bash, Read\ndisallowedTools: WebFetch, WebSearch"}.items():
    touch(f".claude/agents/{role}.md", f"---\nname: {role}\n{head}\n---\nтекст: WebFetch\n")
touch("projects/shop/.claude/agents/mail-reader.md", "---\nname: mail-reader\ntools: [Read, Grep]\n---\n")
touch("projects/shop/.claude/agents/probe.md", "---\nname: probe\ntools: Read, WebFetch\n---\n")
touch(".local/state/pantheon/domains.json", json.dumps({"domains": {
    "shop": ["~/projects/shop"], "plutus-finance": ["~/ai/life/finances"], "asclepius-health": ["~/ai/life/health"]}}))


def env(role, win, session=None):
    return {"PANTHEON_ROLE": role, "PANTHEON_WINDOW": win, "PANTHEON_SESSION": session or win}


SHOP, FIN = env("domain-coordinator", "shop"), env("domain-coordinator", "plutus-finance")
WS, HQ = env("workshop", "workshop", "daedalus-visa"), env("hq", "hq", "zeus")
R = lambda rel: ("Read", {"file_path": H(rel)})  # noqa: E731
G = lambda rel, **kw: ("Grep", {"pattern": "x", "path": H(rel), **kw})  # noqa: E731
B = lambda cmd: ("Bash", {"command": cmd})  # noqa: E731


def out(role, call, penv, sub=True, pdir="projects/shop"):
    return run(home, pdir, role, *call, sub=sub, raw=True, penv=penv)


def case(name, want, *a, **kw):
    o = out(*a, **kw)
    check(name, ('"deny"' in o and "web-private" in o) == want and (want or '"deny"' not in o), o)


try:
    # --- личное закрыто, рабочее открыто ---------------------------------------------------------------------------
    for rel in ("ai/life/health/h.md", "Documents/Private/p.pdf", "Library/Mail/V10/m.emlx", "Library/Messages/chat.db",
                "Library/Containers/com.apple.mail/x", "projects/shop/link/h.md", "ai/life/новый/файл.md"):
        case(f"субагент с вебом: Read {rel} — отказ", True, "prometheus", R(rel), SHOP)
    for rel in ("projects/shop/src/a.py", "ai/knowledge/wiki/w.md", "Downloads/d.csv", "Documents/work.md",
                "ai/pantheon/STATUS.md"):
        case(f"субагент с вебом: Read {rel} — открыт", False, "prometheus", R(rel), SHOP)
    case("Grep по личной папке — отказ", True, "prometheus", G("ai/life"), SHOP)
    case("Grep по папке выше — отказ (обход читает личное)", True, "prometheus", G("Documents"), SHOP)
    case("Grep по папке выше с исключением — открыт", False, "prometheus", G("Documents", glob="!Private/**"), SHOP)
    case("Grep по проекту — открыт", False, "prometheus", G("projects/shop/src"), SHOP)
    case("Glob внутри личного — отказ", True, "prometheus", ("Glob", {"pattern": "**/*.md", "path": H("ai/life")}), SHOP)
    case("Glob шаблоном от папки выше внутрь личного — отказ", True, "prometheus",
         ("Glob", {"pattern": "life/**/*.md", "path": H("ai")}), SHOP)
    case("Glob по папке выше — список имён открыт", False, "prometheus", ("Glob", {"pattern": "*", "path": H("ai")}), SHOP)
    for cmd in ("cat ~/ai/life/health/h.md", "cd ~/ai/life && ls", "grep -r x ~/Documents", "cat ~/ai/life/*/h.md",
                "cat < ~/Library/Messages/chat.db", "cat link/h.md"):
        case(f"Bash «{cmd}» — отказ", True, "prometheus", B(cmd), SHOP)
    for cmd in ("cat ~/Downloads/d.csv", "ls src", "grep -r x src", "echo ~/ai/life", "ls ~/ai"):
        case(f"Bash «{cmd}» — открыт", False, "prometheus", B(cmd), SHOP)
    if sys.platform == "darwin":
        case("другой регистр пути — отказ", True, "prometheus", R("AI/Life/health/h.md"), SHOP)
        case("/System/Volumes/Data — отказ", True, "prometheus",
             ("Read", {"file_path": "/System/Volumes/Data" + H("ai/life/health/h.md")}), SHOP)

    # --- кому ------------------------------------------------------------------------------------------------------
    HEALTH = R("ai/life/health/h.md")
    for role, want in (("momus", True), ("half", True), ("charon", True), ("general-purpose", True), ("probe", True),
                       ("tg-reader", False), ("block", False), ("mail-reader", False)):
        case(f"субагент {role}: личное {'закрыто' if want else 'как было'}", want, role, HEALTH, SHOP)
    case("chiron в окне Пританея — как было", False, "chiron", HEALTH, HQ, pdir="ai/pantheon")
    case("окно Пританея (главная без agent_type) — как было", False, "", HEALTH, HQ, sub=False, pdir="ai/pantheon")
    case("prometheus в окне Пританея — отказ", True, "prometheus", HEALTH, HQ, pdir="ai/pantheon")
    case("само окно координатора — как было", False, "domain-coordinator", HEALTH, SHOP, sub=False)
    case("окно координатора без agent_type — как было", False, "", HEALTH, SHOP, sub=False)
    case("мастерская (главная без agent_type) — отказ", True, "", HEALTH, WS, sub=False, pdir="ai/workshop/visa")
    case("личная сессия владельца — без изменений", False, "", HEALTH, {}, sub=False)
    case("субагент в личной сессии владельца — без изменений", False, "dev-opus", HEALTH, {})
    case("роль с вебом главной сессией без окна (--agent momus) — отказ", True, "momus", HEALTH, {}, sub=False)

    # --- своя папка направления ------------------------------------------------------------------------------------
    fin = {"pdir": "ai/life/finances"}
    case("разработчик окна финансов: своя папка открыта", False, "dev-opus", R("ai/life/finances/a.csv"), FIN, **fin)
    case("… и Bash в ней", False, "dev-opus", B("grep -r x . && cat a.csv"), FIN, **fin)
    case("… и Grep по ней", False, "dev-opus", G("ai/life/finances"), FIN, **fin)
    case("чужая область — отказ", True, "dev-opus", HEALTH, FIN, **fin)
    case("чужая область через «..» в Bash — отказ", True, "dev-opus", B("cat ../health/h.md"), FIN, **fin)
    case("Grep по ~/ai/life целиком — отказ", True, "dev-opus", G("ai/life"), FIN, **fin)

    # --- слово владельца -------------------------------------------------------------------------------------------
    stamp = lambda t: time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t))  # noqa: E731
    touch(".local/state/pantheon/owner-log/daedalus-visa.md",
          f"## {stamp(time.time() - 60)}\nвозьми ~/ai/life/finances/a.csv и папку ~/Documents/Private/\n")
    ws = {"sub": False, "pdir": "ai/workshop/visa"}
    case("названный владельцем файл открыт", False, "workshop", R("ai/life/finances/a.csv"), WS, **ws)
    case("Grep по названному файлу открыт", False, "workshop", G("ai/life/finances/a.csv"), WS, **ws)
    case("файл названной папки открыт", False, "workshop", R("Documents/Private/p.pdf"), WS, **ws)
    case("соседний файл закрыт", True, "workshop", R("ai/life/finances/b.csv"), WS, **ws)
    case("Bash названного файла закрыт (для него — копия)", True, "workshop", B("cat ~/ai/life/finances/a.csv"), WS, **ws)
    case("слово в другом окне не открывает", True, "prometheus", R("ai/life/finances/a.csv"), SHOP)
    case("GUARD_OFF=owner-path — слово не действует", True, "workshop", R("ai/life/finances/a.csv"),
         {**WS, "GUARD_OFF": "owner-path"}, **ws)
    case("GUARD_OFF=web-private выключает правило", False, "workshop", HEALTH, {**WS, "GUARD_OFF": "web-private"}, **ws)

    # --- grant read ------------------------------------------------------------------------------------------------
    day = lambda n: time.strftime("%Y-%m-%d", time.localtime(time.time() + n * 86400))  # noqa: E731
    grant = lambda win, until, path: f'[[grant]]\nwindow = "{win}"\nuntil = "{until}"\nread = ["{path}"]\n'  # noqa: E731
    G_FILE = ".claude/pantheon/grants.toml"
    touch(G_FILE, grant("shop", day(3), "~/ai/life/health"))
    case("grant read окна — Read открыт", False, "prometheus", HEALTH, SHOP)
    case("grant read окна — Bash открыт", False, "prometheus", B("cat ~/ai/life/health/h.md"), SHOP)
    case("grant read — соседняя папка закрыта", True, "prometheus", R("ai/life/finances/b.csv"), SHOP)
    case("grant read другого окна не действует", True, "workshop", HEALTH, WS, **ws)
    touch(G_FILE, grant("shop", day(-1), "~/ai/life/health"))
    case("grant истёк — отказ", True, "prometheus", HEALTH, SHOP)
    touch(G_FILE, grant("*", day(3), "~/ai/life/health"))
    case("grant «*» — окну направления открыт", False, "prometheus", HEALTH, SHOP)
    case("grant «*» — окну Пританея нет", True, "prometheus", HEALTH, HQ, pdir="ai/pantheon")
    touch(G_FILE, grant("shop", day(3), "~/"))
    case("grant на весь дом не открывает", True, "prometheus", HEALTH, SHOP)
    touch(G_FILE, 'grant = [1, "x"]\n')
    case("битые записи grants.toml — отказ, а не сбой", True, "prometheus", HEALTH, SHOP)
    os.remove(H(G_FILE))

    # --- policy.toml, текст, owner-copy ----------------------------------------------------------------------------
    touch(".claude/pantheon/policy.toml", '[private]\nweb_paths = []\n')
    case("web_paths = [] — умолчание, а не «открыто»", True, "prometheus", HEALTH, SHOP)
    touch(".claude/pantheon/policy.toml", '[private]\nweb_paths = ["~/Downloads"]\n')
    case("свой web_paths закрывает своё", True, "prometheus", R("Downloads/d.csv"), SHOP)
    case("свой web_paths — вместо умолчания", False, "prometheus", HEALTH, SHOP)
    os.remove(H(".claude/pantheon/policy.toml"))
    text = out("prometheus", HEALTH, SHOP)
    check("отказ называет закрытое, причину и как открыть", all(x in text for x in (
        "~/ai/life", "~/Documents/Private", "Почему", "в чате этого окна", "pantheon grant request --read")), text)
    code = ("import sys; sys.path.insert(0, sys.argv[1]); import owner_copy, guard_rules as g\n"
            "ev = {'agent_type': 'workshop', 'cwd': g.HOME}; p = g.HOME + '/ai/life/health/h.md'\n"
            "print(owner_copy._guard_check(ev)(p), bool(g.check_roles(ev, 'Read', {'file_path': p})))")
    r = subprocess.run([sys.executable, "-I", "-c", code, HOOKS], capture_output=True, text=True, timeout=60,
                       env={"HOME": home, "PATH": os.environ["PATH"], "TMPDIR": root, **WS})
    check("owner-copy: правило копию названного файла не держит, а Read держит", r.stdout.split() == ["None", "True"],
          (r.stdout, r.stderr))
finally:
    shutil.rmtree(root, ignore_errors=True)

print(f"\n{sum(results)}/{len(results)}")
sys.exit(0 if all(results) else 1)
