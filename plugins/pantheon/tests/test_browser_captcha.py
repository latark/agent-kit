#!/usr/bin/env python3
"""Капча на странице Харона (metis-0077, lib/captcha.py): уведомление, отказ действия, `pantheon browser show`.

Запуск: python3.14 -I plugins/pantheon/tests/test_browser_captcha.py  (код выхода 0 — все прошли)
Всё во временных папках; демон — подделка на месте transport(), `open -a` — подделка на месте subprocess: настоящие
браузер, демон и пароль не трогаются. Признаки капчи (JS) проверяются в node на поддельном document.
"""
import atexit
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import types

ROOT = os.path.realpath(tempfile.mkdtemp(prefix="captcha-test-"))
atexit.register(shutil.rmtree, ROOT, True)
HOME, PAN, STATE = (os.path.join(ROOT, d) for d in ("home", "pantheon", "state"))
for d in (HOME, PAN, STATE):
    os.makedirs(d, exist_ok=True)
for k in list(os.environ):
    if k.startswith(("PANTHEON_", "CLAUDE_CODE_", "XDG_")) or k == "CLAUDECODE":
        del os.environ[k]
NOTIFY = os.path.join(ROOT, "notify.log")
os.environ.update({"HOME": HOME, "PANTHEON_HOME": PAN, "PANTHEON_STATE": STATE, "PANTHEON_NOTIFY_LOG": NOTIFY})
LIB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lib")
sys.path.insert(0, LIB)
import pantheon as P  # noqa: E402

B = P.browser_mod()
TOKEN = "ab" * 32
os.makedirs(os.path.join(HOME, ".config", "cdp-daemon"))
with open(os.path.join(HOME, ".config", "cdp-daemon", "token"), "w") as fh:
    fh.write(TOKEN + "\n")
results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"  [{detail}]"))


URL = "https://www.ads.test/secret/path?token=hidden"


class Daemon:
    """Подделка демона: одна вкладка с targetId; mark — что ответил бы JS признаков (None — поля нет)."""

    def __init__(self):
        self.calls, self.tab, self.mark, self.tid, self.cmd_error = [], URL, "recaptcha", "T1", False

    def transport(self, port, method, path, body=None, token=None, timeout=60):
        self.calls.append((path, body))
        if path == "/health" and token is None:
            return 200, json.dumps({"browser": {v: k for k, v in B.BROWSERS.items()}[port], "connected": True})
        if token != TOKEN:
            return 401, "нет пароля"
        if path == "/health":
            return 200, json.dumps({"connected": True, "work": {"url": self.tab, "targetId": self.tid}})
        if path == "/eval":
            expr = body["expr"]
            out = {"url": self.tab}
            if self.mark is not None:
                out["captcha"] = self.mark
            if expr == B.READ_JS:
                out.update(title="Проверка", text="я не робот", links=[])
            else:
                out.update(w=80, h=20)   # замер действия: без размера отказ «не виден» раньше проверки капчи
            return 200, json.dumps(out)
        if path == "/open":
            self.tab = body["url"]
            return 200, json.dumps({"url": self.tab})
        if path == "/cmd":
            return 200, json.dumps({"error": "нет такой вкладки"} if self.cmd_error else {})
        return 404, "нет"


D = Daemon()
B.transport = D.transport
SITES = ("ads.test", "forms.yandex.ru")   # известные сайты: в коде списка нет, у владельца — policy.toml (metis-1112)
CFG = (SITES, B.DEFAULT_WINDOWS, True, ())


def run(op, **kw):
    r = {"v": 1, "op": op, "browser": "comet", "id": "x", "t": P.now()}
    r.update(kw)
    return B.handle(json.dumps(r), None, CFG)


def notes():
    try:
        with open(NOTIFY, encoding="utf-8") as fh:
            return [x for x in fh.read().splitlines() if "Капча" in x]
    except OSError:
        return []


def methods():
    return [(c[1] or {}).get("method") for c in D.calls if c[0] == "/cmd"]


# --- уведомление при чтении ---------------------------------------------------------------------------------------
res = run("read", here=True, task="metis-0001")
check("капча при чтении: одно уведомление, итог говорит об этом", res["state"] == "done" and len(notes()) == 1
      and "капча на ads.test" in res["why"], (res, notes()))
text = notes()[0] if notes() else ""
check("в уведомлении сайт, задача, что сделать и команда показа", all(w in text for w in
      ("ads.test", "metis-0001", "пройдите её сами в " + "comet".capitalize())) and re.search(r"pantheon browser show [0-9a-f]{8}", text), text)
check("адрес в уведомлении — только домен", not any(w in text for w in ("secret", "path", "hidden", "www.", "https")), text)
found = re.search(r"browser show ([0-9a-f]{8})", text)
CID = found.group(1) if found else "00000000"
run("read", here=True, task="metis-0001")
check("повтор на ту же вкладку не шлётся", len(notes()) == 1, notes())
D.tid = "T2"
run("read", here=True)
check("другая вкладка — новое уведомление", len(notes()) == 2, notes())
for mark in (None, "чужое", 1):
    D.mark = mark
    res = run("read", here=True)
    check(f"ответ признаков {mark!r} — не капча и запись не убрана", res["state"] == "done" and not res.get("why")
          and len(notes()) == 2 and os.path.exists(B.CAP.record(CID)), (res, notes()))
D.mark = ""
res = run("read", here=True)
check("капчи нет — запись убрана", not res.get("why") and not os.path.exists(B.CAP.record(CID)), res)
D.mark = "recaptcha"
run("read", here=True)
check("новая капча после пройденной уведомляет снова", len(notes()) == 3, notes())
shown = []
B.print = lambda *a, **k: shown.append(" ".join(map(str, a)))
B.show({"state": "done", "text": "т", "why": "капча на ads.test"})
check("show: строка о капче видна и при «сделано»", "капча на ads.test" in shown, shown)
del B.print

# --- действие: отказ, Харон ничего не нажимает и не выводит --------------------------------------------------------
os.unlink(B.CAP.record(CID))
for op, kw in (("click", {}), ("type", {"text": "а"}), ("submit", {}), ("delete", {})):
    D.calls.clear()
    res = run(op, selector="#x", task="metis-0001", **kw)
    check(f"{op} на странице с капчей: отказ, без Input, без Target и без вывода окна", res["state"] == "refused"
          and "капча на ads.test" in res["why"]
          and not [m for m in methods() if m != "Emulation.setFocusEmulationEnabled"]
          and not [c for c in D.calls if c[0] == "/open"], (res, D.calls))
check("действия на той же вкладке — одно уведомление", len(notes()) == 4, notes())
check("JS замера действий несёт признаки капчи", "charon-captcha" in B.facts_js("#x")
      and B.facts_js("#x").startswith("/*charon-facts*/") and "charon-captcha" in B.READ_JS)

# --- pantheon browser show ------------------------------------------------------------------------------------------
opened = []
fake = types.SimpleNamespace(returncode=0)
B.CAP.subprocess = types.SimpleNamespace(run=lambda argv, **k: opened.append(argv) or fake,
                                         TimeoutExpired=subprocess.TimeoutExpired)
for var in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT"):
    os.environ[var] = "1"
    D.calls.clear()
    check(f"show из Claude Code ({var}) — отказ, ничего не тронуто", B.main(["show", CID]) == 2
          and not D.calls and not opened, (D.calls, opened))
    del os.environ[var]
D.calls.clear()
code = B.main(["show", CID])
cmds = [c[1] for c in D.calls if c[0] == "/cmd"]
check("show: вперёд только вкладка с капчей", code == 0 and cmds == [
      {"method": "Target.activateTarget", "params": {"targetId": "T2"}}]
      and opened == [["open", "-a", "comet".capitalize()]], (code, cmds, opened))
for name, args in (("без номера", []), ("не номер", ["../../x"]), ("лишний аргумент", [CID, "x"])):
    D.calls.clear()
    check(f"show {name} — код 2", B.main(["show", *args]) == 2 and not D.calls)
check("show неизвестного номера — код 1", B.main(["show", "deadbeef"]) == 1 and not D.calls)
D.tid, D.calls = "T3", []
check("вкладки больше нет — код 1, ничего не выведено", B.main(["show", CID]) == 1 and not methods()
      and len(opened) == 1, D.calls)
D.tid, D.cmd_error = "T2", True
check("демон вернул ошибку — код 1, приложение не поднимается", B.main(["show", CID]) == 1 and len(opened) == 1, opened)
D.cmd_error, fake.returncode = False, 1
check("open -a не удался — код 1", B.main(["show", CID]) == 1)
saved = B.transport


def down(*a, **k):
    raise ConnectionError("Connection refused")


B.transport = down
check("демон не отвечает — код 1", B.main(["show", CID]) == 1)
B.transport = saved


def boom(argv, **k):
    raise OSError("нет open")


B.CAP.subprocess.run = boom
check("open не запустился — код 1, не падение", B.main(["show", CID]) == 1)

# --- вкладка окна (демон со вкладками сессий) и неизвестная вкладка -------------------------------------------------
saved_call = B.call
B.call = lambda b, path, body=None: {"work": {"targetId": "W"}, "sessions": [{"session": "zeus", "targetId": "Z"}]}
check("вкладка окна — своя, а не общая", B.CAP.tab_of("comet", "zeus") == "Z" and B.CAP.tab_of("comet", None) == "W"
      and B.CAP.tab_of("comet", "hq") == "")
B.call = saved_call
D.tid = ""
before = len(notes())
B.CAP.note("comet", None, "", "site.ru", "hcaptcha")
check("демон не назвал вкладку — уведомление без команды показа", len(notes()) == before + 1
      and "browser show" not in notes()[-1], notes()[-1:])

# --- длинный заголовок задачи --------------------------------------------------------------------------------------
B.P._task_head = lambda tid: "х" * 300
B.CAP.notify("comet", "metis-0001", "ads.test", "0123abcd")
late = notes()[-1]
check("длинный заголовок задачи не вытесняет команду показа", "х" * 300 in late
      and late.index("pantheon browser show 0123abcd") < late.index("Задача"), late)

# --- признаки капчи (JS) на поддельном document ---------------------------------------------------------------------
RC = "https://www.google.com/recaptcha/api2/"
CASES = [
    ("google sorry", "google-sorry", {"host": "www.google.com", "path": "/sorry/index"}),
    ("поиск google", "", {"host": "www.google.com", "path": "/search"}),
    ("чужой /sorry/", "", {"host": "example.org", "path": "/sorry/x"}),
    ("yandex showcaptcha", "yandex-page", {"host": "yandex.ru", "path": "/showcaptcha"}),
    ("чужой /showcaptcha", "", {"host": "example.org", "path": "/showcaptcha"}),
    ("reCAPTCHA флажок", "recaptcha", {"frames": [{"src": RC + "anchor?k=1&size=normal"}]}),
    ("reCAPTCHA задание", "recaptcha", {"frames": [{"src": RC + "bframe?k=1", "w": 400, "h": 580}]}),
    ("reCAPTCHA невидимая", "", {"frames": [{"src": RC + "anchor?k=1&size=invisible", "w": 256}]}),
    ("reCAPTCHA скрытое задание", "", {"frames": [{"src": RC + "bframe?k=1", "visibility": "hidden"}]}),
    ("reCAPTCHA за экраном", "", {"frames": [{"src": RC + "bframe?k=1", "top": -10000}]}),
    ("reCAPTCHA ниже экрана", "", {"frames": [{"src": RC + "anchor?k=1", "top": 2000}]}),
    ("reCAPTCHA правее экрана", "", {"frames": [{"src": RC + "anchor?k=1", "left": 1300}]}),
    ("reCAPTCHA левее экрана", "", {"frames": [{"src": RC + "anchor?k=1", "left": -500}]}),
    ("reCAPTCHA видна частью", "recaptcha", {"frames": [{"src": RC + "anchor?k=1", "top": 760}]}),
    ("reCAPTCHA пройдена", "", {"frames": [{"src": RC + "anchor?k=1"}], "values": {"g-recaptcha-response": "ok"}}),
    ("мелкий фрейм", "", {"frames": [{"src": RC + "anchor?k=1", "w": 1, "h": 1}]}),
    ("hCaptcha флажок", "hcaptcha", {"frames": [{"src": "https://newassets.hcaptcha.com/c.html#frame=checkbox&id=1"}]}),
    ("hCaptcha невидимая", "", {"frames": [{"src": "https://newassets.hcaptcha.com/c.html#frame=checkbox&size=invisible"}]}),
    ("SmartCaptcha", "smartcaptcha", {"frames": [{"src": "https://smartcaptcha.yandexcloud.net/checkbox.html"}]}),
    ("Turnstile — не ловим", "", {"frames": [{"src": "https://challenges.cloudflare.com/turnstile/x"}]}),
    ("обычная страница", "", {}),
]
HARNESS = """const cases = %s, js = %s;
const out = cases.map(c => {
  const location = { hostname: c.host || 'site.ru', pathname: c.path || '/' };
  const frames = (c.frames || []).map(f => ({ src: f.src, f,
    getBoundingClientRect: () => { const w = f.w || 300, h = f.h || 80, top = f.top || 100, left = f.left || 0;
      return { width: w, height: h, top, left, right: left + w, bottom: top + h }; } }));
  const document = { querySelectorAll: s => s === 'iframe[src]' ? frames
    : [{ value: (c.values || {})[s.split('"')[1]] || '' }] };
  const style = n => ({ visibility: n.f.visibility || 'visible', display: 'block', opacity: '1' });
  return new Function('location', 'document', 'getComputedStyle', 'innerWidth', 'innerHeight', 'return ' + js)(
    location, document, style, 1200, 800);
});
process.stdout.write(JSON.stringify(out));
"""
node = shutil.which("node")
if node:
    path = os.path.join(ROOT, "captcha.js")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(HARNESS % (json.dumps([c[2] for c in CASES]), json.dumps(B.CAP.JS)))
    r = subprocess.run([node, path], capture_output=True, text=True, timeout=60)
    got = json.loads(r.stdout) if r.returncode == 0 else []
    check("JS признаков выполняется", len(got) == len(CASES), r.stderr[-400:])
    for (name, want, _), have in zip(CASES, got):
        check(f"признаки: {name} → {want!r}", have == want, have)
    check("каждый вид из MARKS находится", {w for _, w, _ in CASES if w} == B.CAP.MARKS)
else:
    print("пропущено: нет node — признаки капчи (JS) не проверены")

print(f"\n{sum(results)}/{len(results)} прошли")
sys.exit(0 if all(results) else 1)
