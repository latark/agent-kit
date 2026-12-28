#!/usr/bin/env python3
"""pantheon handoff touch service-restart <имя>: служба своего направления из реестра по Touch ID (metis-1563).

Запуск: python3 -I plugins/pantheon/tests/test_handoff_service.py  (код выхода 0 — все прошли)
Временный HOME и PANTHEON_STATE. Окно Touch ID и простой владельца подменены, вместо launchctl — скрипт, который
пишет свои аргументы в журнал: настоящих служб и пальца тест не трогает. Сценарии идут дважды: на коде как есть (все
зелёные) и на копиях handoff.py со сломанной проверкой (мутанты) — названный сценарий обязан покраснеть.
"""
import atexit
import contextlib
import importlib.util
import io
import json
import os
import re
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN = os.path.dirname(HERE)
sys.path.insert(0, HERE)
from _py311 import mkroot  # noqa: E402

_ROOT = os.path.realpath(mkroot("handoff-service-"))
atexit.register(shutil.rmtree, _ROOT, True)
HOME = os.path.join(_ROOT, "home")
STATE = os.path.join(HOME, ".local", "state", "pantheon")
CACHES = os.path.join(HOME, "Library", "Caches", "pantheon-sandbox")
POLICY = os.path.join(HOME, ".claude", "pantheon", "policy.toml")
for d in (STATE, CACHES, os.path.dirname(POLICY), os.path.join(HOME, "ai", "pantheon")):
    os.makedirs(d)
for k in [k for k in os.environ if k.startswith(("PANTHEON_", "GIT_", "CLAUDE", "XDG_"))]:
    os.environ.pop(k)
os.environ.update({"HOME": HOME, "PANTHEON_STATE": STATE, "PANTHEON_HOME": os.path.join(HOME, "ai", "pantheon"),
                   "PANTHEON_NO_NOTIFY": "1", "PANTHEON_TEST": "1"})
sys.path.insert(0, os.path.join(PLUGIN, "lib"))
import pantheon as P  # noqa: E402

FAKE, CALLS, FAIL = (os.path.join(_ROOT, n) for n in ("launchctl", "calls.log", "fail"))
with open(FAKE, "w", encoding="utf-8") as fh:
    fh.write(f"#!/bin/sh\nprintf '%s\\n' \"$*\" >> '{CALLS}'\n"
             f"if [ -f '{FAIL}' ]; then echo 'Could not find service' >&2; exit 113; fi\nexit 0\n")
os.chmod(FAKE, 0o755)

WIN, OTHER = "win-a", "win-b"
LABEL = "com.example.bot"
GOOD = f'[services.{WIN}]\nbot = "{LABEL}"\n\n[services.{OTHER}]\nother = "com.example.other"\n'
KICK = f"kickstart -k gui/{os.getuid()}/{LABEL}"
ASKED, ANSWER = [], {"code": 0, "during": None}
IDLE = [0.0]
P.idle_sec = lambda: IDLE[0]
P.alert_once = P.alert = lambda *a, **kw: None

FAILS, TOTAL = [], [0]


def check(name, cond, extra=""):
    TOTAL[0] += 1
    print(("ok   " if cond else "FAIL ") + name + ("" if cond else f"  [{str(extra)[-600:]}]"))
    if not cond:
        FAILS.append(name)


def fake_ask(text):
    ASKED.append(text)
    if ANSWER["during"]:
        ANSWER["during"]()
    return ANSWER["code"]


def policy(text):
    if text is None:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(POLICY)
        return
    with open(POLICY, "w", encoding="utf-8") as fh:
        fh.write(text)


def fresh(code=0, during=None, idle=0.0):
    for d in [os.path.join(STATE, "handoff"), *(os.path.join(CACHES, n) for n in os.listdir(CACHES))]:
        shutil.rmtree(d, True)
    for f in (CALLS, FAIL):
        with contextlib.suppress(FileNotFoundError):
            os.unlink(f)
    ASKED.clear()
    ANSWER.update(code=code, during=during)
    IDLE[0] = idle
    policy(GOOD)


def calls():
    if not os.path.exists(CALLS):
        return []
    with open(CALLS, encoding="utf-8") as fh:
        return fh.read().splitlines()


def qdir(win):
    return os.path.join(CACHES, win, "handoff") if win else os.path.join(STATE, "handoff", "queue")


def queued(win):
    d = qdir(win)
    return [n for n in os.listdir(d) if n.endswith(".req.json")] if os.path.isdir(d) else []


def touch(H, name, win=WIN):
    """→ (код, id или None, весь вывод); win=None — сессия владельца, не окно."""
    os.environ.pop("PANTHEON_TMP", None)
    if win:
        tmp = os.path.join(CACHES, win, "tmp")
        os.makedirs(tmp, exist_ok=True)
        os.environ["PANTHEON_TMP"] = tmp
    out = io.StringIO()
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            rc = H.main(["touch", "service-restart", name, "--task", "metis-1563", "--why", "бот завис"])
    finally:
        os.environ.pop("PANTHEON_TMP", None)
    m = re.search(r"заявка (\d{8}-\d{6}-[0-9a-f]{6})", out.getvalue())
    return rc, (m.group(1) if m else None), out.getvalue()


def tick(H):
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        H.cmd_run()


def result(rid, win=WIN):
    try:
        with open(os.path.join(qdir(win), f"{rid}.result.json"), encoding="utf-8") as fh:
            return json.load(fh)
    except OSError:
        return {}


def plant(H, win, target, text, **extra):
    """Заявка, вписанная в очередь окна руками, мимо cmd_touch; хеш текста верный."""
    rid = H.new_id()
    os.makedirs(qdir(win), exist_ok=True)
    with open(os.path.join(qdir(win), f"{rid}.req.json"), "w", encoding="utf-8") as fh:
        json.dump({"id": rid, "kind": "service-restart", "target": target, "task": "metis-1563", "why": "",
                   "role": None, "created": H.now(), "text": text, "sha": H.sha(text), **extra}, fh)
    return rid


def refused(H, name, need, win=WIN):
    """Подача отклонена: код 2, причина need в выводе, заявки нет, launchctl не звали. Падение — не отказ."""
    try:
        rc, rid, out = touch(H, name, win)
    except Exception as e:  # noqa: BLE001 — любое падение подачи — красный сценарий с причиной, а не обрыв набора
        return False, f"подача упала: {type(e).__name__}: {e}"
    tick(H)
    return rc == 2 and rid is None and need in out and not queued(win) and not ASKED and not calls(), (rc, out)


def suite(H):
    """Сценарии на модуле H → {имя: (верно, подробности)}."""
    R = {}
    fresh()
    rc, rid, out = touch(H, "bot")
    before = calls()
    tick(H)
    tick(H)
    R["палец → один kickstart метки из реестра"] = (
        rc == 0 and not before and calls() == [KICK] and result(rid).get("state") == "done", (out, calls(), result(rid)))
    R["окно называет службу, метку и направление, показано один раз"] = (
        len(ASKED) == 1 and all(w in ASKED[0] for w in ("Перезапустить службу bot", LABEL, WIN, "один раз")), ASKED)

    for code, st in ((1, "declined"), (2, None), (3, None), (None, None)):
        fresh(code=code)
        _, rid, _ = touch(H, "bot")
        tick(H)
        R[f"окно ответило {code} → не перезапущено"] = (
            len(ASKED) == 1 and not calls() and result(rid).get("state") == st, (ASKED, calls(), result(rid)))
    fresh(idle=H.PRESENT_SEC + 1)
    touch(H, "bot")
    tick(H)
    R["владелец не у Mac → ни окна, ни перезапуска, заявка ждёт"] = (
        not ASKED and not calls() and len(queued(WIN)) == 1, (ASKED, calls()))

    for name, arg, need, win, pol in (
            ("чужая служба", "other", f"служба направления {OTHER}", WIN, GOOD),
            ("служба вне реестра", "nope", "нет в реестре", WIN, GOOD),
            ("метка вместо имени", LABEL, "нет в реестре", WIN, GOOD),
            ("не из окна роли", "bot", "только из окна направления", None, GOOD),
            ("файла policy.toml нет", "bot", "нет в реестре", WIN, None),
            ("policy.toml не TOML", "bot", "реестр не читается", WIN, "[services\n"),
            ("services — не раздел", "bot", "нет в реестре", WIN, 'services = "bot"\n'),
            ("раздел направления — не таблица", "bot", "нет в реестре", WIN, f'[services]\n{WIN} = "bot"\n'),
            ("метка уводит в другой домен", "bot", "не метка launchd", WIN,
             f'[services.{WIN}]\nbot = "../../system/com.apple.x"\n'),
            ("метка — не строка", "bot", "не метка launchd", WIN, f"[services.{WIN}]\nbot = [\"a\"]\n")):
        fresh()
        policy(pol)
        R[f"отказ: {name}"] = refused(H, arg, need, win)

    fresh()
    _, rid, _ = touch(H, "bot")
    policy(GOOD.replace(LABEL, "com.example.changed"))
    tick(H)
    R["метка сменилась до окна → снято"] = (not ASKED and not calls() and result(rid).get("state") == "dropped",
                                            (ASKED, calls(), result(rid)))
    for name, pol in (("метка сменилась", GOOD.replace(LABEL, "com.example.changed")), ("служба убрана", "")):
        fresh(during=lambda pol=pol: policy(pol))
        _, rid, _ = touch(H, "bot")
        tick(H)
        R[f"{name}, пока окно открыто → снято после пальца"] = (
            len(ASKED) == 1 and not calls() and result(rid).get("state") == "dropped", (ASKED, calls(), result(rid)))

    fresh()
    text = H.describe({"kind": "service-restart", "target": "other", "window": OTHER, "task": "metis-1563"})[0]
    rid = plant(H, WIN, "other", text, window=OTHER)
    tick(H)
    R["вписанная руками заявка с полем window чужого окна → отказ"] = (
        not ASKED and not calls() and result(rid).get("state") == "refused", (ASKED, calls(), result(rid)))
    fresh()
    with open(FAIL, "w", encoding="utf-8"):
        pass
    _, rid, _ = touch(H, "bot")
    tick(H)
    tick(H)
    res = result(rid)
    R["launchctl вернул не 0 → failed с кодом и причиной, без повтора"] = (
        calls() == [KICK] and res.get("state") == "failed" and "код 113 — Could not find service" in res.get("note", "")
        and "не перезапущена" in res["note"], (calls(), res))
    fresh()
    keep, H.LAUNCHCTL = H.LAUNCHCTL, os.path.join(_ROOT, "нет-такого")
    _, rid, _ = touch(H, "bot")
    tick(H)
    H.LAUNCHCTL = keep
    R["launchctl не запустился → failed с причиной"] = (
        result(rid).get("state") == "failed" and "launchctl не отработал" in result(rid).get("note", ""), result(rid))
    return R


SRC = os.path.join(PLUGIN, "lib", "handoff.py")
with open(SRC, encoding="utf-8") as fh:
    CODE = fh.read()


def load(name, code):
    path = os.path.join(_ROOT, f"{name}.py")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(code)
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.set_core(P)
    return arm(mod)


def arm(mod):
    mod.ask, mod.LAUNCHCTL = fake_ask, FAKE
    return mod


check("настоящий launchctl — полным путём, не из PATH", 'LAUNCHCTL = "/bin/launchctl"' in CODE)
for name, (ok, extra) in suite(arm(P.handoff_mod())).items():
    check(name, ok, extra)

# мутант: (что сломано, было, стало, сценарий, который обязан покраснеть)
FAILED = "launchctl вернул не 0 → failed с кодом и причиной, без повтора"
MUTANTS = (
    ("окно берётся из любого раздела реестра", "    if name not in reg.get(win, {}):",
     "    win = next((w for w in reg if name in reg[w]), win)\n    if name not in reg.get(win, {}):",
     "отказ: чужая служба"),
    ("чужая служба названа «вне реестра»", "        if other:\n            raise Refuse(\"bad\", f\"«{name}» — служба",
     "        if False:\n            raise Refuse(\"bad\", f\"«{name}» — служба", "отказ: чужая служба"),
    ("заявка без окна", '    if not win:\n        raise Refuse("bad", "service-restart',
     '    if False:\n        raise Refuse("bad", "service-restart', "отказ: не из окна роли"),
    ("метка не сверяется", "not isinstance(label, str) or not LABEL_RE.fullmatch(label)", "False",
     "отказ: метка уводит в другой домен"),
    ("раздел — любой тип", "for w, s in reg.items() if isinstance(s, dict)}", "for w, s in reg.items()}",
     "отказ: раздел направления — не таблица"),
    ("код launchctl не смотрят", "        why = (r.stderr.strip()", "        return \"ok\"\n        why = (r.stderr.strip()",
     FAILED),
    ("метка не показана в окне", "(launchd {label}) направления", "направления",
     "метка сменилась, пока окно открыто → снято после пальца"),
    ("битый policy.toml — как пустой реестр", "policy_doc(quiet=FileNotFoundError)", "policy_doc()", "отказ: policy.toml не TOML"),
)
for i, (what, old, new, scenario) in enumerate(MUTANTS):
    if CODE.count(old) != 1:
        check(f"мутант «{what}»: место правки одно", False, CODE.count(old))
        continue
    try:
        got = suite(load(f"handoff_mut{i}", CODE.replace(old, new)))
        killed = not got[scenario][0]
    except Exception as e:  # noqa: BLE001 — мутант уронил сценарий: тоже убит, но причину печатаем
        killed = True
        print(f"     мутант «{what}» упал: {type(e).__name__}: {e}")
    check(f"мутант «{what}» убит: {scenario}", killed)

# metis-1112: имена сайтов для маршрута «браузер» — из настроек пользователя, а не из кода
H = load("handoff_words", CODE)
READS = os.path.join(os.path.dirname(POLICY), "reads.toml")
for body, key in ((None, "ask"), ('route_words = ["Example.com", 5, ""]\n', "browser"), ("route_words = 5\n", "ask"),
                  ('route_words = "example"\n', "ask"), ("битый [", "ask")):
    if body is not None:
        with open(READS, "w", encoding="utf-8") as fh:
            fh.write(body)
    got = H.route("Bash curl https://www.example.com/x")[0]
    check(f"маршрут: сайт из reads.toml ({body!r}) → {key}", got == key, got)

if FAILS:
    print(f"\nупали: {', '.join(FAILS)}")
print(f"\n{TOTAL[0] - len(FAILS)}/{TOTAL[0]} прошли")   # итог — последней строкой, с числа: так его читает run-tests.py
sys.exit(1 if FAILS else 0)
