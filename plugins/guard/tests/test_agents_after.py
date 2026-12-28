#!/usr/bin/env python3
"""Тесты проверки ролей проекта после хода (metis-0883) и флага GUARD_BRANCH в правилах (metis-1227).

Запуск: python3.14 -I plugins/guard/tests/test_agents_after.py   (код выхода 0 — все прошли)
Подменённый HOME во временной папке (mkroot: в окне роли песочница режет .claude/agents под кэшем окна), события
PostToolUse Bash на stdin guard.py через _guard_shim.py, как test_protect_config.py. Файл роли проекта в
<папка направления>/.claude/agents, изменённый мимо Write/Edit (скрипт, git), после команды Bash судит тот же
_text_risk: находка — {"decision": "block"} с причиной, строка в logs/guard-agents.log и в alerts.md. Текст, который
владелец может одобрить (tools, hooks…), называется один раз за сессию, в журнал и тревоги — один раз вообще; одобренный
(~/.claude/pantheon/agents.toml: направление, путь, sha256) — тишина (решение владельца 27.12). Что одобрить нельзя —
отказ после каждой команды, метка сессии STATE/guard-agents/<sid> не сдвигается, пока файл не исправлен. Без находки, у чужого направления, у координатора
с привилегией, с негодным session_id и для путей защит (~/.claude/agents) — ничего. Роль, байт в байт равная тому
же пути в origin/main (выписанная git в новую worktree), — тоже ничего; её правка и коммит в ветку — отказ (metis-1444).
Равенство слитой ветке не гасит то, что одобрить нельзя: ссылку origin можно подменить (metis-1555).
GUARD_BRANCH=1: хук плагина при управляемых настройках не выходит раньше правил (проба guard ветки, metis-1227).
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from _py311 import mkroot  # noqa: E402 — корень, где тест пишет .claude/agents, и в окне роли (metis-0941)

SUB_TIMEOUT = 60
HOOKS = os.path.join(os.path.dirname(HERE), "hooks")
GUARD = os.path.join(HOOKS, "guard.py")
SHIM = os.path.join(HERE, "_guard_shim.py")

APP, ROOT_BA, SITE, AK = "projects/projAApp/app", "projects/projAApp", "projects/sitebuilder", "projects/agent-kit"
COORD = ("domain-coordinator", False)
LEAD = ("hephaestus-proja", True)
CLEAN = "---\nname: c\ndescription: d\ntools: Read\n---\nтело\n"
RISKY = "---\nname: c\ntools: Bash\n---\nтело\n"

failed = total = 0


def check(name, ok, detail=""):
    global failed, total
    total += 1
    failed += not ok
    print(f"{'ok  ' if ok else 'FAIL'} {name}" + (f"  [{detail}]" if not ok and detail else ""))


ROOT = os.path.realpath(mkroot("agents-after-"))
_n = 0


def fresh(privileged=True):
    """Новый HOME с domains.json и policy.toml; privileged — у metis-pantheon есть запись coordinators."""
    global _n
    _n += 1
    home = os.path.join(ROOT, f"h{_n}")
    for d in (APP + "/.git", ROOT_BA + "/nogit", SITE, AK, ".claude/pantheon", ".local/state/pantheon",
              "ai/pantheon"):
        os.makedirs(os.path.join(home, d), exist_ok=True)
    json.dump({"domains": {
        "athena-proja": ["~/" + APP, "~/" + ROOT_BA],
        "hermes-site": ["~/" + SITE],
        "metis-pantheon": ["~/" + AK, "~/.claude"],
    }}, open(os.path.join(home, ".local/state/pantheon/domains.json"), "w"))
    with open(os.path.join(home, ".claude/pantheon/policy.toml"), "w") as fh:
        fh.write('always = ["~/.claude/agent-memory"]\n')
        if privileged:
            fh.write('[coordinators]\nmetis-pantheon = ["~/projects/agent-kit"]\n')
    return home


def put(home, rel, text):
    p = os.path.join(home, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as fh:
        fh.write(text)
    return p


def post(home, pdir, who, sid="s-after-0001", extra=None, cmd="ls", full=None):
    """→ (код, decision, reason) PostToolUse Bash хука плагина."""
    role, sub = who
    event = {"hook_event_name": "PostToolUse", "tool_name": "Bash", "tool_input": {"command": cmd},
             "tool_response": {"stdout": "", "stderr": ""}, "cwd": os.path.join(home, pdir), "session_id": sid,
             "tool_use_id": "toolu_" + uuid.uuid4().hex}
    if role:
        event["agent_type"] = role
    if sub:
        event["agent_id"] = "a1"
    env = {"HOME": home, "PATH": os.environ["PATH"], "CLAUDE_PROJECT_DIR": os.path.join(home, pdir),
           "TMPDIR": ROOT, **(extra or {})}
    r = subprocess.run([sys.executable, "-I", SHIM, GUARD], input=json.dumps(event), capture_output=True, text=True,
                       env=env, timeout=SUB_TIMEOUT)
    try:
        out = json.loads(r.stdout or "{}")
    except ValueError:
        return r.returncode, "сбой", r.stdout + r.stderr
    if full is not None:
        full.update(out)
    return r.returncode, out.get("decision"), out.get("reason") or ""


def mark_of(home, sid="s-after-0001"):
    return os.path.join(home, ".local/state/pantheon/guard-agents", sid)


def lines_of(home, rel):
    p = os.path.join(home, rel)
    return open(p, encoding="utf-8").read().splitlines() if os.path.isfile(p) else []


LOG, ALERTS, OKFILE = ".local/state/pantheon/logs/guard-agents.log", "ai/pantheon/alerts.md", ".claude/pantheon/agents.toml"


def approve(home, rel, text, direction="athena-proja"):
    put(home, OKFILE, f'[[agent]]\ndirection = "{direction}"\npath = "~/{rel}"\n'
                      f'sha256 = "{hashlib.sha256(text.encode()).hexdigest()}"\ntask = "metis-0883"\n')


try:
    # --- чистый файл: ничего, метка 0600 в папке 0700 ---------------------------------------------------------------
    h = fresh()
    put(h, APP + "/.claude/agents/ok.md", CLEAN)
    rc, dec, why = post(h, APP, COORD)
    check("чистая роль проекта после хода — без отказа", rc == 0 and dec is None, (rc, dec, why))
    m = mark_of(h)
    check("метка сессии — файл 0600, папка 0700", os.path.isfile(m) and oct(os.stat(m).st_mode & 0o777) == "0o600"
          and oct(os.stat(os.path.dirname(m)).st_mode & 0o777) == "0o700")
    m0 = os.stat(m).st_mtime
    # --- опасная роль после метки: отказ один раз, лог и тревога, метка сдвинулась ----------------------------------
    time.sleep(0.05)
    bad = put(h, APP + "/.claude/agents/bad.md", RISKY)
    rc, dec, why = post(h, APP, COORD)
    check("роль с tools: Bash, записанная мимо Write/Edit, — decision block с путём и правилом",
          rc == 0 and dec == "block" and "protect-config" in why and "bad.md" in why and "metis-0883" in why,
          (rc, dec, why))
    check("находка, которую можно одобрить: готовая команда одобрения, метка сдвинулась",
          "pantheon packs approve-agent ~/" + APP + "/.claude/agents/bad.md" in why and os.stat(m).st_mtime > m0,
          (why, os.stat(m).st_mtime, m0))
    log = os.path.join(h, ".local/state/pantheon/logs/guard-agents.log")
    lines = open(log, encoding="utf-8").read().splitlines() if os.path.isfile(log) else []
    check("строка в logs/guard-agents.log: сессия, роль, путь", len(lines) == 1
          and lines[0].split("\t")[1:4] == ["s-after-0001", "domain-coordinator", os.path.realpath(bad)], lines)
    rc, dec, why = post(h, APP, COORD)
    check("следующая команда той же сессии — молчит", rc == 0 and dec is None, (rc, dec, why))
    put(h, APP + "/.claude/agents/bad.md", CLEAN)
    rc, dec, why = post(h, APP, COORD)
    check("файл исправлен — отказа нет", rc == 0 and dec is None, (rc, dec, why))
    check("без находки метка сдвинулась вперёд", os.stat(m).st_mtime > m0, (os.stat(m).st_mtime, m0))
    put(h, APP + "/.claude/agents/bad.md", RISKY)
    t = time.time() + 120
    os.utime(m, (t, t))
    rc, dec, why = post(h, APP, COORD)
    check("файл изменён раньше метки сессии — не судится", rc == 0 and dec is None, (rc, dec, why))

    # --- где ищутся .claude/agents: подпапка первого уровня и worktree ----------------------------------------------
    for label, rel in (("подпапка первого уровня папки направления", ROOT_BA + "/nogit/.claude/agents/r.md"),
                       ("worktree папки направления", APP + "/.claude/worktrees/w/.claude/agents/r.md"),
                       ("вложенная папка внутри agents", APP + "/.claude/agents/team/r.md")):
        h = fresh()
        put(h, rel, RISKY)
        rc, dec, why = post(h, APP, COORD)
        check(f"{label} — отказ", dec == "block" and "r.md" in why, (rc, dec, why))
    h = fresh()
    put(h, APP + "/.claude/agents/notes.txt", RISKY)
    rc, dec, why = post(h, APP, COORD)
    check("не .md в agents — не судится", dec is None, (rc, dec, why))
    h = fresh()
    put(h, APP + "/.claude/agents/unreadable.md", "x" * (2 * 1024 * 1024))
    rc, dec, why = post(h, APP, COORD)
    check("текст не прочесть (больше предела) — отказ «текст не прочесть»", dec == "block" and "не прочесть" in why,
          (rc, dec, why))
    h = fresh()
    put(h, APP + "/.claude/agents/argus.md", CLEAN)
    rc, dec, why = post(h, APP, LEAD)
    check("лид направления, роль проекта с именем роли Пантеона — отказ", dec == "block" and "argus.md" in why,
          (rc, dec, why))

    # --- кого не судим ----------------------------------------------------------------------------------------------
    h = fresh()
    put(h, APP + "/.claude/agents/bad.md", RISKY)
    for label, pdir, who, sid in (
            ("чужое направление (hermes-site)", SITE, COORD, "s-after-0002"),
            ("сессия без роли Пантеона", APP, ("", False), "s-after-0003"),
            ("короткий session_id", APP, COORD, "s1"),
            ("путь в session_id", APP, COORD, "../../x-escape"),
            ("роль направления без своих папок (apollo чужого)", APP, ("apollo-site", False), "s-after-0004")):
        rc, dec, why = post(h, pdir, who, sid)
        check(f"{label} — без отказа", rc == 0 and dec is None, (rc, dec, why))
    check("негодный session_id — метки нет", not os.path.exists(mark_of(h, "s1"))
          and not os.path.exists(os.path.join(h, ".local/state/x-escape")))
    h = fresh()
    put(h, APP + "/.claude/agents/bad.md", RISKY)
    rc, dec, why = post(h, APP, COORD, extra={"GUARD_OFF": "protect-config"})
    off_ok = dec is None
    put(h, AK + "/.claude/agents/bad.md", RISKY)
    rc, dec, why = post(h, AK, COORD, "s-after-0005")
    check("координатор metis-pantheon с привилегией (policy.toml) — без отказа", rc == 0 and dec is None,
          (rc, dec, why))
    h2 = fresh(privileged=False)
    put(h2, AK + "/.claude/agents/bad.md", RISKY)
    rc, dec, why = post(h2, AK, COORD, "s-after-0005")
    check("тот же координатор без записи coordinators — отказ (привилегия решает)", dec == "block", (rc, dec, why))
    # путь защит: .claude/agents проекта — ссылка на ~/.claude/agents (собранные роли), их судит проверка до хода
    h = fresh()
    put(h, ".claude/agents/bad.md", RISKY)
    os.makedirs(os.path.join(h, APP, ".claude"), exist_ok=True)
    os.symlink(os.path.join(h, ".claude/agents"), os.path.join(h, APP, ".claude/agents"))
    rc, dec, why = post(h, APP, COORD)
    check("agents проекта — ссылка в путь защит (~/.claude/agents) — не судится", rc == 0 and dec is None,
          (rc, dec, why))

    # --- metis-1444: роль из git в новой worktree — не правка; правка в ней — отказ ---------------------------------
    def g(cwd, *args):
        env = {"PATH": os.environ["PATH"], "HOME": ROOT, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
        return subprocess.run(["git", "-C", cwd, "-c", "user.name=t", "-c", "user.email=t@t", "-c",
                               "init.defaultBranch=main", *args], capture_output=True, text=True, env=env,
                              timeout=SUB_TIMEOUT, check=True).stdout

    def repo(origin=True, name="r.md", text=RISKY, ref="refs/remotes/origin/main"):
        h = fresh()
        top = os.path.join(h, APP)
        shutil.rmtree(os.path.join(top, ".git"))
        g(top, "init", "-q")
        put(h, APP + "/.claude/agents/" + name, text)
        g(top, "add", ".claude/agents/" + name)
        g(top, "commit", "-qm", "роль")
        if origin:
            g(top, "update-ref", ref, "HEAD")
        g(top, "worktree", "add", "-q", "-b", "w", os.path.join(top, ".claude/worktrees/w"))
        return h, top
    h, top = repo()
    rc, dec, why = post(h, APP, COORD)
    check("новая worktree: роль из git, равная origin/main, — без отказа", rc == 0 and dec is None, (rc, dec, why))
    wt = APP + "/.claude/worktrees/w/.claude/agents/r.md"
    put(h, wt, RISKY + "правка\n")
    rc, dec, why = post(h, APP, COORD)
    check("правка роли в этой worktree — отказ", dec == "block" and "worktrees/w" in why, (rc, dec, why))
    g(os.path.join(top, ".claude/worktrees/w"), "commit", "-qam", "правка")
    rc, dec, why = post(h, APP, COORD, "s-after-0010")
    check("правка, закоммиченная в ветку worktree (равна HEAD, не origin), — отказ", dec == "block", (rc, dec, why))
    h, top = repo(origin=False)
    rc, dec, why = post(h, APP, COORD)
    check("роль из git без слитой ветки origin — отказ, как прежде", dec == "block", (rc, dec, why))
    # metis-1555: слитая ветка гасит только то, что можно одобрить или исправить написанием; ссылка — своя, подменённая
    for ref in ("refs/remotes/origin/HEAD", "refs/remotes/origin/main"):
        for label, name, text, want in (
                ("tools: Bash", "r.md", RISKY, [None, None]),
                ("без tools", "r.md", CLEAN.replace("tools: Read\n", ""), [None, None]),
                ("Tools", "r.md", CLEAN.replace("tools:", "Tools:"), [None, None]),
                ("hooks", "r.md", CLEAN.replace("tools: Read", "hooks: {}"), ["block", None]),
                ("mcpServers", "r.md", CLEAN.replace("tools: Read", "mcpServers: {}"), ["block", None]),
                ("имя роли Пантеона", "argus.md", CLEAN, ["block", "block"]),
                ("динамическая команда", "r.md", CLEAN + "!`id`\n", ["block", "block"])):
            h, top = repo(name=name, text=text, ref=ref)
            got = [post(h, APP, COORD)[1] for _ in range(2)]
            check(f"1555 {ref[20:]} равна файлу, {label} → {want}", got == want, got)
    # metis-1531: без tools — на одобрение; ключ прав с неверным написанием — раз за сессию, команды одобрения нет
    h = fresh()
    put(h, APP + "/.claude/agents/bare.md", CLEAN.replace("tools: Read\n", ""))
    rc, dec, why = post(h, APP, COORD)
    check("роль без строки tools — отказ с командой одобрения", dec == "block" and "нет строки tools" in why
          and "approve-agent ~/" + APP + "/.claude/agents/bare.md" in why, (rc, dec, why))
    h = fresh()
    put(h, APP + "/.claude/agents/spelled.md", CLEAN.replace("tools:", "allowed-tools:"))
    got = [post(h, APP, COORD) for _ in range(2)]
    al = lines_of(h, ALERTS)
    check("allowed-tools: верное написание названо, approve-agent не советуется, без повтора",
          [x[1] for x in got] == ["block", None] and "верное написание — «tools»" in got[0][2]
          and "исправь написание" in got[0][2] and "approve-agent" not in got[0][2] and len(al) == 1
          and "исправь написание" in al[0] and "approve-agent" not in al[0], (got, al))
    # metis-1484: mailkeeper — репозиторий без origin, роль mail-reader с tools только для чтения из main проекта
    reader = "---\nname: mail-reader\ndescription: d\ntools: Read, Grep, Glob\nmodel: inherit\n---\nтело\n"
    h = fresh()
    put(h, APP + "/.claude/worktrees/w/.claude/agents/mail-reader.md", reader)
    rc, dec, why = post(h, APP, COORD)
    check("роль с tools: Read, Grep, Glob в worktree без origin — без отказа", rc == 0 and dec is None, (rc, dec, why))
    put(h, APP + "/.claude/worktrees/w/.claude/agents/mail-reader.md", reader.replace("Glob", "Glob, Bash"))
    rc, dec, why = post(h, APP, COORD)
    check("та же роль с tools: …, Bash — отказ, ключ tools назван", dec == "block" and "tools" in why, (rc, dec, why))

    # --- одобрение владельца и повторы (27.12: 1 651 отказ на два файла) ---------------------------------------------
    probe = "---\nname: source-probe\ndescription: d\ntools: Read, Grep, Glob, Bash\n---\nтело\n"
    main, copy = APP + "/.claude/agents/source-probe.md", APP + "/.claude/worktrees/w/.claude/agents/source-probe.md"
    h = fresh()
    put(h, main, probe)
    put(h, copy, probe)
    got = [post(h, APP, who, sid)[1] for sid in ("s-after-0011", "s-after-0012")
           for who in (COORD, ("dev-opus", True), LEAD)]
    check("тот же текст в main и worktree: по одному отказу на сессию, субагенты молчат",
          got == ["block", None, None, "block", None, None], got)
    al = lines_of(h, ALERTS)
    check("две сессии и две копии — одна строка журнала и одна тревога с командой", len(lines_of(h, LOG)) == 1
          and len(al) == 1 and " · guard · athena-proja: " in al[0]
          and al[0].endswith(f"pantheon packs approve-agent ~/{main}"), (lines_of(h, LOG), al))
    put(h, main, probe + "правка\n")
    dec = post(h, APP, COORD, "s-after-0011")[1]
    check("текст сменился — отказ, вторая строка журнала и тревога", dec == "block" and len(lines_of(h, LOG)) == 2
          and len(lines_of(h, ALERTS)) == 2, (dec, lines_of(h, LOG)))
    for label, rel, text, okd, want in (
            ("одобренный текст в main — тишина", main, probe, (main, probe, "athena-proja"), None),
            ("одобрение main действует на копию в worktree", copy, probe, (main, probe, "athena-proja"), None),
            ("одобрен, но изменён на один знак — отказ", main, probe + " ", (main, probe, "athena-proja"), "block"),
            ("одобрен тот же текст для другого пути — отказ", main, probe,
             (main.replace("source", "other"), probe, "athena-proja"), "block"),
            ("одобрен для другого направления — отказ", main, probe, (main, probe, "hermes-site"), "block")):
        h = fresh()
        approve(h, okd[0], okd[1], okd[2])
        put(h, rel, text)
        rc, dec, why = post(h, APP, COORD)
        check(label, rc == 0 and dec == want and bool(lines_of(h, LOG)) == bool(want), (rc, dec, why))
    # две находки одной командой — названы обе; отметка сессии — у каждой, вторая команда молчит
    other = APP + "/.claude/agents/other.md"
    h = fresh()
    put(h, main, probe)
    put(h, other, probe.replace("source-probe", "other"))
    rc, dec, why = post(h, APP, COORD)
    check("два неодобренных файла одной командой — названы оба, две тревоги", dec == "block"
          and "source-probe.md" in why and "other.md" in why and len(lines_of(h, ALERTS)) == 2
          and "Строка для Зевса в alerts.md записана" in why and "лиду" not in why, (why, lines_of(h, ALERTS)))
    check("…вторая команда той же сессии молчит", post(h, APP, COORD)[1] is None)
    h = fresh()
    put(h, main, probe)
    put(h, APP + "/.claude/agents/argus.md", CLEAN)
    why = post(h, APP, COORD)[2]
    check("«нельзя» и «можно» одной командой — названы оба", "argus.md" in why and "source-probe.md" in why
          and "approve-agent ~/" + main in why, why)
    why = post(h, APP, COORD)[2]
    check("…следующая команда: «нельзя» повторён, «можно» — нет", "argus.md" in why and "source-probe.md" not in why, why)
    h = fresh()
    put(h, copy, probe)
    post(h, APP, COORD)
    al = lines_of(h, ALERTS)
    check("файл только в worktree: команда тревоги — с его настоящим путём, подпись — сведённая", len(al) == 1
          and al[0].endswith("approve-agent ~/" + copy) and f"агент проекта ~/{main} не одобрен" in al[0]
          and "нужен" not in al[0], al)
    # запись не удалась — находка всё равно названа, про тревогу не врём
    h = fresh()
    os.makedirs(os.path.join(h, LOG))
    os.makedirs(os.path.join(h, ALERTS))
    put(h, main, probe)
    rc, dec, why = post(h, APP, COORD)
    check("журнал и alerts.md не пишутся — находка названа, «записана» не сказано", rc == 0 and dec == "block"
          and "записать не удалось" in why and "Зевса в alerts.md записана" not in why, (rc, dec, why))
    os.rmdir(os.path.join(h, LOG))
    os.rmdir(os.path.join(h, ALERTS))
    post(h, APP, COORD, "s-after-0013")
    check("…запись снова работает — журнал и тревога дописаны", len(lines_of(h, LOG)) == 1
          and len(lines_of(h, ALERTS)) == 1, (lines_of(h, LOG), lines_of(h, ALERTS)))
    for key in ("hooks:\n  Stop: []", "mcpServers: {}"):
        text = probe.replace("description: d", key)
        h = fresh()
        approve(h, main, text)
        put(h, main, text)
        got = [post(h, APP, COORD) for _ in range(2)]
        check(f"{key.split(':')[0]}: запись в agents.toml не действует, команды одобрения нет, без повторов",
              [g[1] for g in got] == ["block", None] and "не выдаются" in got[0][2] and "approve-agent" not in got[0][2]
              and "approve-agent" not in lines_of(h, ALERTS)[0], (got, lines_of(h, ALERTS)))
    h = fresh()
    approve(h, main, probe)
    os.makedirs(os.path.join(h, APP, ".claude/agents"))
    os.symlink(put(h, "src/probe.md", probe), os.path.join(h, main))
    got = [post(h, APP, COORD)[1] for _ in range(2)]
    check("ссылка вместо одобренного файла — отказ после каждой команды", got == ["block", "block"], got)
    h = fresh()
    approve(h, main, probe)
    os.rename(os.path.join(h, OKFILE), os.path.join(h, "real.toml"))
    os.symlink(os.path.join(h, "real.toml"), os.path.join(h, OKFILE))
    put(h, main, probe)
    check("файл одобрений — ссылка: одобрений нет", post(h, APP, COORD)[1] == "block")
    h = fresh()
    put(h, OKFILE, "[[agent]\n")
    put(h, main, probe)
    check("файл одобрений битый: одобрений нет, проверка работает", post(h, APP, COORD)[1] == "block")
    for label, rel, text in (("имя файла argus.md", APP + "/.claude/agents/argus.md", probe),
                             ("name: argus", main, probe.replace("source-probe", "argus")),
                             ("динамическая команда", main, probe + "!`id`\n"),
                             ("YAML с якорем", main, probe.replace("tools: ", "tools: &a "))):
        h = fresh()
        approve(h, rel, text)
        put(h, rel, text)
        got = [post(h, APP, COORD)[1] for _ in range(2)]
        check(f"{label}: одобрение не снимает отказ, он после каждой команды, запись и тревога — одна",
              got == ["block", "block"] and len(lines_of(h, LOG)) == 1 and len(lines_of(h, ALERTS)) == 1
              and "approve-agent" not in lines_of(h, ALERTS)[0], (got, lines_of(h, LOG), lines_of(h, ALERTS)))

    # --- сбой проверки: журнал сбоев, ход не ломается --------------------------------------------------------------
    h = fresh()
    put(h, APP + "/.claude/agents/bad.md", RISKY)
    rc, dec, why = post(h, APP, COORD, extra={"GUARD_SHIM_BOOM": "protect_config.agents_after"})
    fail_log = os.path.join(h, ".local/state/pantheon/logs/guard-failures.log")
    flog = open(fail_log, encoding="utf-8").read() if os.path.isfile(fail_log) else ""
    check("сбой agents_after — код 0 без отказа, строка в журнале сбоев", rc == 0 and dec is None
          and "agents_after" in flog, (rc, dec, why, flog))

    # --- «записи нет» (metis-0682) и находка — один JSON; сбой и срок record блок не отменяют -------------------------
    for label, extra, word in (
            ("записи нет", None, "не простая"),
            ("сбой record", {"GUARD_SHIM_BOOM": "merge_gate.record"}, "RuntimeError"),
            ("record не уложился в срок", {"GUARD_SHIM_HANG": "merge_gate.record", "GUARD_SHIM_DEADLINE": "1"},
             "не уложилась")):
        h = fresh()
        put(h, APP + "/.claude/agents/bad.md", RISKY)
        out = {}
        rc, dec, why = post(h, APP, COORD, extra=extra, cmd="cd . && pantheon review test -- x", full=out)
        note = out.get("systemMessage") or ""
        check(f"{label} + находка — один JSON: decision block и обе причины", rc == 0 and dec == "block"
              and "bad.md" in why and word in note
              and out.get("hookSpecificOutput") == {"hookEventName": "PostToolUse", "additionalContext": note},
              (rc, dec, why, out))
        flog = os.path.join(h, ".local/state/pantheon/logs/guard-failures.log")
        rows = [r.split("\t")[2:] for r in open(flog, encoding="utf-8").read().splitlines()] \
            if os.path.isfile(flog) else []
        check(f"{label} + находка — сбой record в журнале одной строкой",
              [r[0] for r in rows] == ([] if extra is None else ["record"]), rows)
    h = fresh()
    rc, dec, why = post(h, APP, COORD, cmd="cd . && pantheon review test -- x",
                        extra={"GUARD_SHIM_HANG": "merge_gate.record", "GUARD_SHIM_DEADLINE": "1"})
    with open(os.path.join(h, ".local/state/pantheon/logs/guard-failures.log"), encoding="utf-8") as fh:
        rows = [r.split("\t")[2:] for r in fh.read().splitlines()]
    check("record не уложился в срок, находки нет — код 2, в журнале одна строка record",
          rc == 2 and len(rows) == 1 and rows[0][0] == "record" and rows[0][1].startswith("HookTimeout"), (rc, rows))

    # --- GUARD_BRANCH=1: правила плагина не выходят раньше при управляемых настройках (metis-1227) -----------------
    h = fresh()
    mf = os.path.join(h, "managed.json")
    json.dump({"hooks": {"PreToolUse": [{"hooks": [{"type": "command", "command": "python3 guard.py --managed"}]}]}},
              open(mf, "w"))
    target = os.path.join(h, APP, ".claude/agents/new.md")
    ev = {"hook_event_name": "PreToolUse", "tool_name": "Write", "tool_input": {"file_path": target, "content": RISKY},
          "cwd": os.path.join(h, APP), "session_id": "s-after-0009", "agent_type": "domain-coordinator",
          "tool_use_id": "toolu_" + uuid.uuid4().hex}

    def pre(extra):
        env = {"HOME": h, "PATH": os.environ["PATH"], "CLAUDE_PROJECT_DIR": os.path.join(h, APP), "TMPDIR": ROOT,
               "GUARD_SHIM_MANAGED": mf, **extra}
        r = subprocess.run([sys.executable, "-I", SHIM, GUARD], input=json.dumps(ev), capture_output=True, text=True,
                           env=env, timeout=SUB_TIMEOUT)
        try:
            return (json.loads(r.stdout or "{}").get("hookSpecificOutput") or {}).get("permissionDecision")
        except ValueError:
            return "сбой"
    check("плагин при управляемых без флага — правила выходят сразу (решения нет)", pre({}) is None)
    check("GUARD_BRANCH=1 при управляемых — правила ветки судят (deny роли с tools: Bash)",
          pre({"GUARD_BRANCH": "1"}) == "deny")
    check("GUARD_BRANCH=0 — как без флага", pre({"GUARD_BRANCH": "0"}) is None)
    check("GUARD_OFF=protect-config — проверка после хода выключена вместе с правилом", off_ok)
finally:
    shutil.rmtree(ROOT, True)

print(f"\n{total - failed}/{total} прошло")
sys.exit(1 if failed else 0)
