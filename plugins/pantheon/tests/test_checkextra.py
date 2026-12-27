#!/usr/bin/env python3
"""Предупреждения `pantheon check` о ролях и установленных плагинах (lib/checkextra.py): личный шаблон отстал от общего
или лишний (metis-0257). Код выхода check они не меняют.

Запуск: python3 -I plugins/pantheon/tests/test_checkextra.py  (код выхода 0 — все прошли).
Всё во временных папках: HOME, PANTHEON_HOME, PANTHEON_STATE, PANTHEON_VIEW и PANTHEON_PLUGIN_ROLES подменены.
"""
import atexit
import os
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _py311 import PY311, mkroot  # noqa: E402

ROOT = os.path.realpath(mkroot("checkextra-"))
atexit.register(shutil.rmtree, ROOT, True)
RUN_PY = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lib", "run.py")
HOME, PAN, STATE, ROLES = (os.path.join(ROOT, x) for x in ("home", "pantheon", "state", "roles"))
AGENTS = os.path.join(HOME, ".claude", "agents")
results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"  [{detail}]"))


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb" if isinstance(text, bytes) else "w", **({} if isinstance(text, bytes) else {"encoding": "utf-8"})) as fh:
        fh.write(text)


def run(*args):
    env = {"PATH": os.environ["PATH"], "HOME": HOME, "PANTHEON_HOME": PAN, "PANTHEON_STATE": STATE,
           "PANTHEON_VIEW": os.path.join(ROOT, "view"), "PANTHEON_PLUGIN_ROLES": ROLES, "PANTHEON_NO_NOTIFY": "1",
           "TMPDIR": ROOT}
    return subprocess.run([PY311, "-I", RUN_PY, "check", *args], env=env, capture_output=True, text=True, timeout=120)


def alerts():
    p = os.path.join(PAN, "alerts.md")
    if not os.path.exists(p):
        return ""
    with open(p, encoding="utf-8") as fh:
        return fh.read()


def warned(r, *words):
    return any(ln.startswith("предупреждение · ") and all(w in ln for w in words) for ln in r.stdout.splitlines())


def test_templates():
    common = "---\nname: argus\n---\nПервое правило.\nВторое правило.\n"
    write(os.path.join(ROLES, "argus.tmpl"), common)
    mine = os.path.join(AGENTS, "argus.tmpl")
    write(os.path.join(AGENTS, "own.tmpl"), "---\nname: own\n---\nтолько личная\n")
    r = run()
    check("0257: личного шаблона поверх общего нет — молчит, и о чисто личной роли тоже", "личный шаблон" not in r.stdout,
          r.stdout[-400:])
    base = r.returncode

    write(mine, common.replace("Второе правило.\n", "Своё правило.\n"))
    r = run()
    check("0257: в личном нет строки общего — «отстал», строка названа, код check прежний",
          warned(r, "argus.tmpl отстал от общего", "— 1,", "«Второе правило.»") and r.returncode == base,
          (r.returncode, r.stdout[-400:], r.stderr[-300:]))
    run("--quiet")
    check("0257: плановый проход — тревога с именем шаблона", "argus.tmpl отстал от общего" in alerts(), alerts()[-400:])

    write(mine, common)
    r = run()
    check("0257: личный совпал с общим — «лишний», а не «отстал»", warned(r, "argus.tmpl лишний")
          and "отстал" not in r.stdout, r.stdout[-400:])
    write(mine, common + "Своё правило.\n")
    r = run()
    check("0257: личный только добавляет строки — молчит", "личный шаблон" not in r.stdout, r.stdout[-400:])
    write(mine, b"\xff\xfe\n")
    r = run()
    check("0257: личный не читается — назван, без трассировки", warned(r, "argus.tmpl не сверен", "UnicodeDecodeError")
          and "Traceback" not in r.stderr and r.returncode == base, (r.returncode, r.stdout[-300:], r.stderr[-300:]))
    os.remove(mine)


for d in (AGENTS, os.path.join(PAN, "directions"), os.path.join(PAN, "inbox", "tasks"), STATE):
    os.makedirs(d, exist_ok=True)
write(os.path.join(PAN, "directions.toml"), '[[direction]]\nname = "demo-app"\nproject = "Демо"\n')
test_templates()
print(f"{sum(results)}/{len(results)} прошли")
sys.exit(0 if all(results) else 1)
