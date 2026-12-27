#!/usr/bin/env python3
"""`pantheon browser submit --script` — сценарий формы из мастерской (lib/browser_script.py, metis-1211).

Запуск: python3.14 -I plugins/pantheon/tests/test_browser_script.py  (код выхода 0 — все прошли)
Всё во временных папках; демон и окно Touch ID — подделки, настоящий браузер не трогается. Проверяет: согласие на каждый
запуск и на каждую отправку, одно «да» — один запуск, правка файла после «да», чужая папка и ссылка в пути, закрытый и
платёжный сайт, шаг на другом сайте, оплата и поручение внутри сценария, остановка на сбойном шаге, разбор команды.
"""
import atexit
import json
import os
import re
import shutil
import sys
import tempfile
import time
import types

ROOT = os.path.realpath(tempfile.mkdtemp(prefix="browser-script-"))
atexit.register(shutil.rmtree, ROOT, True)
HOME, PAN, STATE = (os.path.join(ROOT, d) for d in ("home", "pantheon", "state"))
SHOP = os.path.join(HOME, "ai", "workshop")
for d in (PAN, os.path.join(STATE, "owner-log"), os.path.join(SHOP, "form"), os.path.join(HOME, ".config", "cdp-daemon")):
    os.makedirs(d)
for k in list(os.environ):
    if k.startswith(("PANTHEON_", "CLAUDE_CODE_", "XDG_")) or k == "CLAUDECODE":
        del os.environ[k]
os.environ.update({"HOME": HOME, "PANTHEON_HOME": PAN, "PANTHEON_STATE": STATE, "PANTHEON_FAKE_IDLE": "5",
                   "PANTHEON_NOTIFY_LOG": os.path.join(ROOT, "notify.log")})
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lib"))
import pantheon as P  # noqa: E402

B = P.browser_mod()
with open(os.path.join(HOME, ".config", "cdp-daemon", "token"), "w") as fh:
    fh.write("ab" * 32)
B.time = types.SimpleNamespace(sleep=lambda s: None, monotonic=time.monotonic, strftime=time.strftime)
results = []
TASK, SITE = "metis-0999", "https://www.avito.ru"
CFG = (B.DEFAULT_DOMAINS + ("example.com", "yoomoney.ru"), B.DEFAULT_WINDOWS, True, ("evil.com",))
T0 = time.time()
os.environ["PANTHEON_NOW"] = str(T0)
FINGER, ASKED = [], []        # ответы окна Touch ID по очереди; тексты окон


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"  [{detail}]"))


def touch(text):
    ASKED.append(text)
    rc = FINGER.pop(0) if FINGER else 3
    return rc, {0: "палец", 1: "владелец отказал в окне Touch ID"}.get(rc, "окно закрыто без ответа")


B.touch = touch


def el(tag, typ, label, x, form=None, fields=()):
    node = {"tag": tag, "type": typ, "role": "", "href": "", "onclick": False, "target": "", "download": False, "ce": False,
            "ctag": "", "ctype": "", "label": label, "attrs": label, "fa": False, "ax": False}
    rest = [{**node, "tag": t, "type": "", "label": "", "attrs": ""} for t in ("div", "body", "html")]
    return {"x": x, "y": 5.0, "w": 80, "h": 20, "hit": True, "chain": [node, *rest], "el": node, "elabel": label,
            "focused": False, "fields": list(fields), "buttons": [label] if tag == "button" else [], "heads": [],
            "form": form}


TITLE = {"tag": "input", "type": "text", "name": "title", "label": "Название", "auto": "", "value": "Диван",
         "checked": False}
FORM = {"action": SITE + "/items/new", "label": "new-item"}
PAGE = {"#title": el("input", "text", "title", 1.0, FORM, [TITLE]), "#agree": el("input", "checkbox", "agree", 2.0),
        "#send": el("button", "submit", "Опубликовать", 3.0, FORM, [TITLE]),
        "#pay": el("button", "submit", "Оплатить картой", 4.0, FORM, [TITLE])}


class Daemon:
    tab, dom, did, jump, stuck = "about:blank", 0, [], None, False

    def transport(self, port, method, path, body=None, token=None, timeout=60):
        if path == "/health":
            return 200, json.dumps({"browser": "comet", "connected": True, "work": {"url": self.tab}})
        if path == "/open":
            self.tab = self.jump or body["url"]
            self.did.append("open")
            return 200, json.dumps({"url": self.tab, "title": "", "timedOut": False})
        if path == "/cmd":
            kind = body["params"].get("type")
            if body["method"] == "Input.insertText":
                self.did.append("type " + body["params"]["text"])
            elif kind == "mouseReleased":
                self.dom += not (self.stuck and body["params"]["x"] == PAGE["#send"]["x"])
                self.did.append("click " + next(s for s, e in PAGE.items() if e["x"] == body["params"]["x"]))
            return 200, json.dumps({"result": {}})
        expr = body["expr"]
        m = re.search(r"const S = (\"(?:[^\"\\]|\\.)*\");", expr)
        hit = PAGE.get(json.loads(m.group(1))) if m else None
        if expr.startswith("/*charon-sig*/"):
            return 200, json.dumps([self.tab, self.dom, 0, 0, 0])
        if hit and expr.startswith("/*charon-facts*/"):
            return 200, json.dumps({**hit, "url": self.tab, "base": self.tab, "focused": "e.focus();" in expr})
        if hit and expr.startswith("/*charon-point*/"):
            return 200, json.dumps({"url": self.tab, "x": hit["x"], "y": hit["y"], "hit": True})
        return 200, json.dumps(None if m else {"value": "?"})


D = Daemon()
B.transport = D.transport
FULL = [["open", SITE + "/items/new"], ["type", "#title", "Диван"], ["click", "#agree"], ["submit", "#send"]]
DONE = ["open", "type Диван", "click #agree", "click #send"]


def script(steps, site="avito.ru", name="form/a.json"):
    with open(os.path.join(SHOP, name), "w", encoding="utf-8") as fh:
        json.dump({"site": site, "steps": steps}, fh, ensure_ascii=False)
    return name


def run(path="form/a.json", fingers=(), **kw):
    FINGER[:], ASKED[:], D.did, D.tab = list(fingers), [], [], "about:blank"
    return B.handle(json.dumps({"v": 1, "op": "submit", "browser": "comet", "id": "x", "t": P.now(), "task": TASK,
                                "script": path, **kw}), None, CFG)


def answer(why, dt):
    """«Да» владельца окном вопросов на вопрос из отказа (как пишет хук answer: ёлочки — пробел)."""
    q = re.search(r"спросить окном вопросов: «(.*)» с вариантами", why).group(1)
    q = re.sub(r"\s+", " ", re.sub(r"[→«»]", " ", q)).strip()
    with open(os.path.join(STATE, "owner-log", "zeus.md"), "a", encoding="utf-8") as fh:
        fh.write("\n## %s · окно вопросов\nвопрос: %s\nответ: Да — запустить\n" % (
            time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(T0 + dt)), q))
    os.environ["PANTHEON_NOW"] = str(T0 + dt + 2)


def refused(name, res, *words, did=()):
    check(name, res["state"] == "refused" and all(w in res["why"] for w in words) and D.did == list(did), (res, D.did))


def mandate(actions="click,type,submit"):
    FINGER[:] = [0]
    return B.handle(json.dumps({"v": 1, "op": "allow", "browser": "comet", "id": "x", "t": P.now(), "task": TASK,
                                "site": "avito.ru", "actions": actions, "why": "подать объявление"}), None, CFG)


# --- согласие на запуск
script(FULL)
res = run()
refused("без согласия сценарий не идёт: вопрос с сайтом, хешем и кодом", res, "согласия нет", "на avito.ru", "SHA-256", "Код ")
refused("отказ в окне Touch ID — не запущен", run(fingers=[1]), "не повторяй")
res = run(fingers=[0])
refused("запуск разрешён, но поручения нет — отправки нет, стоит на шаге 4", res, "шаг 4 из 4", "сделано 3", "allow",
        did=DONE[:3])
check("поручение на сайт дано", mandate()["state"] == "done")
res = run(fingers=[0, 0])
check("Touch ID на запуск и на отправку — все шаги сделаны по порядку", res["state"] == "done" and D.did == DONE
      and len(ASKED) == 2 and "сценарий form/a.json" in ASKED[0] and "отправить форму" in ASKED[1], (res, D.did, ASKED))
res = run(fingers=[0])
refused("согласие на запуск не заменяет согласия на отправку", res, "шаг 4 из 4", "согласия нет", did=DONE[:3])
res = run()
refused("прежнее согласие Touch ID на следующий запуск не действует", res, "Запустить сценарий")
answer(res["why"], 10)
res = run(fingers=[0])
check("«да» на вопрос о запуске — сценарий идёт, окно только у отправки", res["state"] == "done" and D.did == DONE
      and len(ASKED) == 1 and "«да» владельца" in res["text"], (res, ASKED))
refused("одно «да» — один запуск", run(), "согласия нет")
res = run()
answer(res["why"], 20)
script(FULL[:3])
refused("файл изменился после «да» — новый вопрос", run(), "сценарий изменился после вопроса")

# --- отправка не изменила страницу
for steps, at in ((FULL + [["open", SITE + "/items/second"], ["type", "#title", "Стол"]], "шаг 4 из 6"), (FULL, "шаг 4 из 4")):
    script(steps)
    D.stuck = True
    res = run(fingers=[0, 0])
    D.stuck = False
    check(f"страница после отправки не изменилась — сценарий стоит, не «выполнен»: {at}", res["state"] == "failed"
          and res["code"] == 1 and at in res["why"] and "не прошла" in res["why"] and D.did == DONE, (res, D.did))

# --- что в сценарий не проходит
script([["open", SITE + "/items/new"], ["submit", "#pay"]])
refused("оплата в сценарии — отказ при любом согласии", run(fingers=[0, 0]), "шаг 2 из 2", "оплата", did=["open"])
script(FULL[:3])
D.jump = "https://example.com/"
refused("страница ушла на другой сайт — шаг не сделан", run(fingers=[0]), "шаг 2 из 3", "сценарий — на avito.ru",
        did=["open"])
D.jump = None
for name, steps, site, word in (
        ("закрытый сайт из reads.toml", [["open", "https://evil.com/"]], "evil.com", "сайт закрыт"),
        ("платёжный сайт", [["open", "https://yoomoney.ru/"]], "yoomoney.ru", "сайт закрыт"),
        ("open на другой сайт", [["open", "https://example.com/"]], "avito.ru", "адрес не на avito.ru"),
        ("первый шаг не open", FULL[1:], "avito.ru", "первый шаг"),
        ("eval", [FULL[0], ["eval", "1"]], "avito.ru", "шаг 2"),
        ("удаление", [FULL[0], ["delete", "#x"]], "avito.ru", "шаг 2"),
        ("лишнее поле шага", [FULL[0], ["click", "#agree", "x"]], "avito.ru", "шаг 2"),
        ("нет шагов", [], "avito.ru", "шагов"),
        ("61 шаг", [FULL[0]] * 61, "avito.ru", "шагов")):
    script(steps, site)
    res = run(fingers=[0])
    refused(f"до вопроса владельцу отказ: {name}", res, word)
    check(f"окна Touch ID нет: {name}", not ASKED, ASKED)

# --- файл
script(FULL)
with open(os.path.join(HOME, "out.json"), "w") as fh:
    fh.write("{}")
os.symlink(os.path.join(HOME, "out.json"), os.path.join(SHOP, "form", "link.json"))
os.makedirs(os.path.join(SHOP, "form", "dir.json"))
with open(os.path.join(SHOP, "form", "big.json"), "w") as fh:
    fh.write(" " * 40000)
with open(os.path.join(SHOP, "form", "bad.json"), "w") as fh:
    fh.write("import os")
for name, path in (("вне мастерской", os.path.join(HOME, "out.json")), ("выход через ..", "form/../../../out.json"),
                   ("ссылка", "form/link.json"), ("папка", "form/dir.json"), ("нет файла", "form/no.json"),
                   ("больше предела", "form/big.json"), ("не JSON", "form/bad.json"), ("программа", "form/a.py")):
    res = run(path, fingers=[0])
    check(f"файл: {name} — отказ без окна и без браузера", res["state"] == "refused" and not ASKED and not D.did, res)

# --- команда
req, wait = B.parse(["submit", "--script", "form/a.json", "--task", TASK])
check("команда: submit --script без селектора, ожидание — наибольшее", req["script"] == "form/a.json"
      and "selector" not in req and wait == B.WAIT_MAX, (req, wait))
for args in (["submit", "#send", "--script", "form/a.json", "--task", TASK], ["submit", "--script", "form/a.json"],
             ["click", "#a", "--script", "form/a.json", "--task", TASK], ["submit", "--script", "", "--task", TASK]):
    try:
        B.parse(args)
        got = "принята"
    except (ValueError, B.Refuse) as e:
        got = type(e).__name__
    check(f"команда: {' '.join(args)[:50]} — отказ", got != "принята", got)

print(f"\n{sum(results)}/{len(results)} прошли")
sys.exit(0 if all(results) else 1)
