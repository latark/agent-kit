#!/usr/bin/env python3
"""`pantheon browser` — действия Харона (lib/browser.py, metis-0765): поручение, нажатие, ввод, отправка, удаление.

Запуск: python3.14 -I plugins/pantheon/tests/test_browser_acts.py  (код выхода 0 — все прошли)
Всё во временных папках; демон — подделка на месте transport(), окно Touch ID — поддельный помощник на месте
merge_mod().helper() (код выхода из файла, вызовы в журнал). Настоящий браузер, демон, пароль и окно не трогаются.
Метки — строки модели угроз plugins/pantheon/docs/charon/README.md:
- [M1]–[M3] поручение: без него действия нет; действие вне списка, другой сайт, истёкший срок — отказ; платёжный и
  важный сайт — поручения нет; «да» на вопрос поручения или Touch ID;
- [F1] оплата — отказ всегда, окна Touch ID нет, «да» не действует; [F2] важная форма — так же; [F3] удаление одного —
  «да» или Touch ID, пачки — только «да»;
- [C3]–[C6], [C10]–[C12] согласие на отправку: код вопроса, сайт, путь и запрос адреса, селектор и отпечаток формы;
  одно «да» — одна отправка; ответ раньше выдачи кода не в счёт; форма на другой сайт — отказ;
- [K1]–[K6] нажатие: вид по тегу, предки, точка, ссылка того же сайта, мгновенная прокрутка;
- [T1]–[T3] Touch ID: тот же помощник, что у слияния, кнопка «Отказать»; владельца нет, помощника нет — вопрос для «да»;
- /cmd — только Input.dispatchMouseEvent и Input.insertText; CLI allow/click/type/submit/delete.
"""
import atexit
import copy
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import types

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _py311 import PY311  # noqa: E402  CLI pantheon — только на Python 3.11+

ROOT = os.path.realpath(tempfile.mkdtemp(prefix="browser-acts-"))
atexit.register(shutil.rmtree, ROOT, True)
HOME, PAN, STATE = (os.path.join(ROOT, d) for d in ("home", "pantheon", "state"))
for d in (HOME, PAN, STATE, os.path.join(STATE, "owner-log")):
    os.makedirs(d, exist_ok=True)
for k in list(os.environ):
    if k.startswith(("PANTHEON_", "CLAUDE_CODE_", "XDG_")) or k == "CLAUDECODE":
        del os.environ[k]
NOTIFY = os.path.join(ROOT, "notify.log")
os.environ.update({"HOME": HOME, "PANTHEON_HOME": PAN, "PANTHEON_STATE": STATE, "PANTHEON_NOTIFY_LOG": NOTIFY,
                   "PANTHEON_FAKE_IDLE": "5"})
LIB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lib")
RUN_PY = os.path.join(LIB, "run.py")
sys.path.insert(0, LIB)
import pantheon as P  # noqa: E402

B = P.browser_mod()
M = P.merge_mod()
TOKEN = "cd" * 32
os.makedirs(os.path.join(HOME, ".config", "cdp-daemon"))
with open(os.path.join(HOME, ".config", "cdp-daemon", "token"), "w") as fh:
    fh.write(TOKEN + "\n")
results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"  [{detail}]"))


TASK = "metis-0999"
SITE = "https://www.ads.test"
SITES = ("ads.test", "forms.yandex.ru")   # известные сайты: в коде списка нет, у владельца — policy.toml (metis-1112)
DOMAINS = SITES + ("gosuslugi.ru", "yoomoney.ru", "example.com")
CFG = (DOMAINS, B.DEFAULT_WINDOWS, True, ("evil.com", "evil.example.org"))   # closed — как в reads.toml (metis-1120)


# --- поддельное окно Touch ID ---------------------------------------------------------------------------------------
TOUCH_RC = os.path.join(ROOT, "touch.rc")
TOUCH_LOG = os.path.join(ROOT, "touch.log")
TOUCH = os.path.join(ROOT, "pantheon-touchid")
with open(TOUCH, "w") as fh:
    fh.write("#!/bin/sh\nprintf '%s\\n' \"$*\" >> " + json.dumps(TOUCH_LOG)[1:-1].replace(" ", "\\ ")
             + "\nexit $(cat " + json.dumps(TOUCH_RC)[1:-1].replace(" ", "\\ ") + ")\n")
os.chmod(TOUCH, stat.S_IRWXU)
HELPER = {"path": TOUCH}
M.helper = lambda: HELPER["path"]


def finger(rc):
    with open(TOUCH_RC, "w") as fh:
        fh.write(str(rc))


def clear_touch():
    if os.path.exists(TOUCH_LOG):
        os.remove(TOUCH_LOG)


def touches():
    try:
        return open(TOUCH_LOG, encoding="utf-8").read().splitlines()
    except FileNotFoundError:
        return []


finger(3)


# --- поддельный демон с фактами страниц ------------------------------------------------------------------------------

def node(tag, type_="", role="", label="", attrs="", href="", onclick=False, target="", download=False, ce=False,
         ctag="", ctype="", fa=False, ax=False):
    return {"tag": tag, "type": type_, "role": role, "href": href, "onclick": onclick, "target": target,
            "download": download, "ce": ce, "ctag": ctag, "ctype": ctype, "label": label, "attrs": attrs, "fa": fa,
            "ax": ax}


def field(name, value="", type_="text", tag="input", label="", auto="", checked=False):
    return {"tag": tag, "type": type_, "name": name, "label": label, "auto": auto, "value": value, "checked": checked}


def facts(el, chain=None, fields=(), form=None, buttons=(), heads=(), hit=True, x=100.0, y=200.0):
    """Факты, которые вернул бы FACTS_JS: цель, цепочка от точки нажатия вверх, поля и кнопки формы."""
    return {"x": x, "y": y, "w": 80, "h": 20, "hit": hit, "chain": list(chain) if chain is not None else [el, node("div"),
            node("body"), node("html")], "el": el, "elabel": el.get("label", ""), "focused": False,
            "fields": [dict(f) for f in fields], "buttons": list(buttons), "heads": list(heads), "form": form}


class Daemon:
    def __init__(self):
        self.tab, self.calls, self.els, self.moves = "about:blank", [], {}, {}
        self.point_shift = 0.0          # [K4] сдвиг рамки между замером и нажатием
        self.point_hit = True
        self.focusable = True
        self.after = {}                 # селектор → адрес, куда уводит нажатие
        self.on_facts, self.n_facts = None, 0   # [T2] изменить страницу на n-м замере
        self.dom, self.stuck = 0, False   # metis-1120: подпись страницы; stuck — нажатие страницу не меняет
        self.text, self.net, self.ajax = 0, 0, None   # metis-1447: хеш текста, записи resource; ajax — что меняет нажатие

    def page(self, url, els):
        self.els[url] = els

    def transport(self, port, method, path, body=None, token=None, timeout=60):
        self.calls.append((path, copy.deepcopy(body)))
        if path == "/health" and token is None:
            return 200, json.dumps({"browser": "comet", "connected": True})
        if token != TOKEN:
            return 401, "нужен заголовок"
        if path == "/health":
            return 200, json.dumps({"connected": True, "work": {"url": self.tab}})
        if path == "/open":
            self.tab = body["url"]
            return 200, json.dumps({"url": self.tab, "title": "", "timedOut": False})
        if path == "/eval":
            expr = body["expr"]
            m = re.search(r"const S = (\"(?:[^\"\\]|\\.)*\");", expr)
            sel = json.loads(m.group(1)) if m else None
            el = (self.els.get(self.tab) or {}).get(sel)
            if expr.startswith("/*charon-facts*/"):
                self.n_facts += 1
                if self.on_facts:
                    self.on_facts(self.n_facts)
                    el = (self.els.get(self.tab) or {}).get(sel)
                if el is None:
                    return 200, json.dumps(None)
                out = copy.deepcopy(el)
                out["url"] = self.tab
                out.setdefault("base", self.tab)
                out["focused"] = "e.focus();" in expr and self.focusable
                return 200, json.dumps(out)
            if expr.startswith("/*charon-sig*/"):
                return 200, json.dumps([self.tab, self.dom, 0, self.text, self.net])
            if expr.startswith("/*charon-point*/"):
                if el is None:
                    return 200, json.dumps(None)
                return 200, json.dumps({"url": self.tab, "x": el["x"] + self.point_shift, "y": el["y"],
                                        "hit": self.point_hit})
            return 200, json.dumps({"value": "?"})
        if path == "/cmd":
            if body.get("method") == "Input.dispatchMouseEvent" and body["params"].get("type") == "mouseReleased":
                if not self.stuck:
                    self.dom += 1
                elif self.ajax == "text":
                    self.text += 1
                elif self.ajax == "net":
                    self.net += 1
                for sel, el in (self.els.get(self.tab) or {}).items():
                    if (el["x"], el["y"]) == (body["params"]["x"], body["params"]["y"]) and sel in self.after:
                        self.tab = self.after[sel]
                        break
            return 200, json.dumps({"result": {}})
        return 404, "нет"

    def allcmds(self):
        return [b for p, b in self.calls if p == "/cmd"]

    def cmds(self):   # нажатия и ввод; эмуляция фокуса (по умолчанию у действий, metis-1447) — в allcmds
        return [b for b in self.allcmds() if not b["method"].startswith("Emulation.")]

    def clicked(self):
        return [b["params"] for b in self.cmds() if b["method"] == "Input.dispatchMouseEvent"
                and b["params"]["type"] == "mouseReleased"]


D = Daemon()
B.transport = D.transport
B.time = types.SimpleNamespace(sleep=lambda s: None, monotonic=time.monotonic, strftime=time.strftime)
T0 = time.time()
os.environ["PANTHEON_NOW"] = str(T0)


def at(t):
    os.environ["PANTHEON_NOW"] = str(t)


def req(op, **kw):
    r = {"v": 1, "op": op, "browser": "comet", "id": "x", "t": P.now(), "task": TASK}
    r.update(kw)
    return r


def run(r, win=None, cfg=None):
    return B.handle(json.dumps(r), win, cfg or CFG)


def answer(t, q, a="Да — разрешить"):
    """Ответ окном вопросов так, как его пишет хук answer (ctx.py cmd_answer): «→» и ёлочки — пробел, пробелы сжаты."""
    q = re.sub(r"\s+", " ", re.sub(r"[→«»]", " ", q)).strip()
    with open(os.path.join(STATE, "owner-log", "zeus.md"), "a", encoding="utf-8") as fh:
        fh.write("\n## %s · окно вопросов\nвопрос: %s\nответ: %s\n" % (
            time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t)), q, a))


def quoted(why):
    """Текст вопроса для Зевса из отказа: «…» после «спросить окном вопросов: »."""
    m = re.search(r"спросить окном вопросов: «(.*)» с вариантами", why or "")
    return m.group(1) if m else None


def act(op, sel, url, **kw):
    D.tab = url
    D.calls.clear()
    D.n_facts = 0
    return run(req(op, selector=sel, **kw))


def mandates():
    d = os.path.join(STATE, "browser", "mandates")
    return sorted(os.listdir(d)) if os.path.isdir(d) else []


def reset_mandates():
    shutil.rmtree(os.path.join(STATE, "browser", "mandates"), ignore_errors=True)


def give(site="ads.test", actions="click,type,submit,delete"):
    """Поручение через Touch ID (палец)."""
    finger(0)
    res = run(req("allow", site=site, actions=actions, why="подать объявление"))
    finger(3)
    clear_touch()
    return res


# --- страницы --------------------------------------------------------------------------------------------------------
FORM = {"action": SITE + "/items/new", "label": "new-item"}
TITLE = field("title", "Диван", label="Название")
PRICE = field("price", "5000", type_="number", label="Цена")
SEND = node("button", "submit", label="Опубликовать")
ORD = facts(SEND, fields=[TITLE, PRICE], form=FORM, buttons=["Опубликовать"])
D.page(SITE + "/items/new", {"#send": ORD,
                             "#title": dict(facts(node("input", "text", attrs="title"), fields=[TITLE, PRICE], form=FORM,
                                                  buttons=["Опубликовать"]), x=10.0),
                             "#about": dict(facts(node("textarea", attrs="about"), fields=[TITLE], form=FORM), x=11.0),
                             "#agree": dict(facts(node("input", "checkbox", attrs="agree")), x=12.0)})
D.page(SITE + "/items/new?draft=2", {"#send": ORD})
D.page(SITE + "/items/other", {"#send": ORD})


# --- [M] поручение ----------------------------------------------------------------------------------------------------
res = act("submit", "#send", SITE + "/items/new")
check("[M1] submit без поручения — отказ «поручения … нет», демон не нажимал, окна Touch ID нет",
      res["state"] == "refused" and "поручения" in res["why"] and "allow" in res["why"] and not D.cmds()
      and not touches(), res)
res = run(req("allow", site="ads.test", actions="click,submit"))
check("[M1] allow без --why — отказ", res["state"] == "refused" and "--why" in res["why"], res)
res = run(req("allow", site="ads.test", actions="click,pay", why="x"))
check("[M1] allow с неизвестным действием — отказ", res["state"] == "refused" and "pay" in res["why"], res)
res = run({**req("allow", site="ads.test", actions="click", why="x"), "task": None})
check("[M1] allow без --task — отказ", res["state"] == "refused" and "--task" in res["why"], res)

os.environ["PANTHEON_FAKE_IDLE"] = "900"
res = run(req("allow", site="ads.test", actions="click,submit", why="подать объявление"))
q = quoted(res.get("why"))
check("[M1][T3] владельца нет у Mac — окна нет, отказ с вопросом «[ID] Поручение Харону на ads.test: нажатия, "
      "отправка форм.»", res["state"] == "refused" and not touches() and q
      and q.startswith(f"[{TASK}] Поручение Харону на ads.test: нажатия, отправка форм.") and not mandates(), res)
at(T0 + 10)
for tail, what in ((" Ещё: оплатить продвижение", "тот же вопрос и лишний хвост"),
                   (None, "только начало вопроса (без цели)")):
    answer(T0 + 4, q + tail if tail else q.split(" Цель:")[0])
    res = run(req("allow", site="ads.test", actions="click,submit", why="подать объявление"))
    check(f"[B3] «да» на другой вопрос с тем же началом ({what}) — не согласие, поручения нет",
          res["state"] == "refused" and not mandates() and not touches(), res)
res = run(req("allow", site="ads.test", actions="click,submit", why="продать диван"))
q_other = quoted(res.get("why"))
answer(T0 + 4, q_other)
res = run(req("allow", site="ads.test", actions="click,submit", why="подать объявление"))
check("[B3] «да» на вопрос поручения с другой целью — не согласие на эту", res["state"] == "refused" and not mandates(), res)
answer(T0 + 5, q)
res = run(req("allow", site="ads.test", actions="click,submit", why="подать объявление"))
check("[M1][B3] «да» окном вопросов на этот вопрос (ёлочки убраны хуком) — поручение есть (по «да»), Touch ID не звали",
      res["state"] == "done" and "«да»" in res["text"] and len(mandates()) == 1 and not touches(), res)
os.environ["PANTHEON_FAKE_IDLE"] = "5"
res = run(req("allow", site="www.ads.test", actions="click", why="ещё"))
check("[M1] повтор allow с подмножеством действий — «уже есть», без нового окна",
      res["state"] == "done" and "уже есть" in res["text"] and not touches(), res)
reset_mandates()
res = run(req("allow", site="ads.test", actions="click,submit", why="подать объявление"))
check("[M1] ответ на вопрос поручения действует не дольше суток — до 24 ч ещё да", res["state"] == "done", res)
reset_mandates()
at(T0 + 25 * 3600)
finger(1)
res = run(req("allow", site="ads.test", actions="click,submit", why="подать объявление"))
check("[M1] «да» старше 24 ч — нет; окно Touch ID, отказ владельца — «не повторяй», поручения нет",
      res["state"] == "refused" and "отказал" in res["why"] and len(touches()) == 1 and not mandates(), res)
args = touches()[0]
check("[T4] окно поручения: текст с задачей, сайтом и действиями, ждёт 120 с, кнопка «Отказать»",
      TASK in args and "ads.test" in args and "нажатия" in args and args.endswith(" 120 Отказать"), args)
at(T0)
clear_touch()

res = give()
check("[M1] Touch ID (палец) — поручение на сутки", res["state"] == "done" and "Touch ID" in res["text"]
      and len(mandates()) == 1, res)
rec = json.load(open(os.path.join(STATE, "browser", "mandates", mandates()[0])))
check("[M1] запись поручения: задача, сайт без www, действия, срок 24 ч, кто разрешил",
      rec["task"] == TASK and rec["site"] == "ads.test" and rec["actions"] == list(B.ACTS)
      and rec["until"] - rec["from"] == 24 * 3600 and rec["by"] == "Touch ID", rec)
clear_touch()

for site, word in (("yoomoney.ru", "платёжный"), ("gosuslugi.ru", "госсайт"), ("pay.ads.test", "платёжный"),
                   ("id.ads.test", "входа")):
    finger(0)
    res = run(req("allow", site=site, actions="click", why="x"))
    check(f"[M1][F1][F2] поручения на {site} нет даже с пальцем — «{word}», окна нет",
          res["state"] == "refused" and word in res["why"] and not touches(), res)
finger(3)
res = run(req("allow", site="evil.example.org", actions="click", why="x"))
check("[M1] поручение на сайт, которого нельзя читать, — отказ", res["state"] == "refused" and "закрытый сайт" in res["why"], res)

# [M2] действие вне списка, [M3] другой сайт и срок
reset_mandates()
give(actions="click")
res = act("submit", "#send", SITE + "/items/new")
check("[M3] поручение только на click — submit отказ, нажатия нет", res["state"] == "refused" and "поручения" in res["why"]
      and not D.cmds(), res)
res = act("type", "#title", SITE + "/items/new", text="x")
check("[M3][metis-1447] поручение только на click — ввод в обычное поле всё равно без поручения (поручения на ввод нет)",
      res["state"] == "done" and "без поручения" in res["text"], res)
reset_mandates()
give(site="example.com")
D.page("https://example.com/f", {"#send": dict(ORD, form={"action": "https://example.com/f", "label": ""})})
res = act("submit", "#send", SITE + "/items/new")
check("[M2] поручение на example.com — на ads.test отказ", res["state"] == "refused" and "поручения" in res["why"]
      and not D.cmds(), res)
reset_mandates()
give()
at(T0 + 24 * 3600 + 5)
res = act("submit", "#send", SITE + "/items/new")
check("[M3] поручение старше 24 ч — отказ", res["state"] == "refused" and "поручения" in res["why"] and not D.cmds(), res)
at(T0)
res = run({**req("submit", selector="#send"), "task": "metis-0998"})
check("[M2] поручение другой задачи не действует", res["state"] == "refused" and "поручения" in res["why"], res)
clear_touch()

# --- [K] нажатие --------------------------------------------------------------------------------------------------------
K = SITE + "/k"
chk = node("input", "checkbox", attrs="agree")
D.page(K, {
    "#cb": dict(facts(chk), x=1.0),
    "#radio": dict(facts(node("input", "radio")), x=2.0),
    "#label": dict(facts(node("label", ctag="input", ctype="checkbox", label="Согласен")), x=3.0),
    "#link": dict(facts(node("a", href=SITE + "/items/other", label="Ещё")), x=4.0),
    "#span-in-btn": dict(facts(node("span"), chain=[node("span"), node("button", "submit", label="Удалить"),
                                                   node("form"), node("body")]), x=5.0),
    "#btn-role-cb": dict(facts(node("button", role="checkbox", label="Да")), x=6.0),
    "#cb-role-button": dict(facts(node("input", "checkbox", role="button")), x=7.0),
    "#cb-in-a": dict(facts(chk, chain=[chk, node("a", href=SITE + "/buy"), node("body")]), x=8.0),
    "#cb-in-label": dict(facts(chk, chain=[chk, node("label", ctag="input", ctype="checkbox"), node("body")]), x=9.0),
    "#cb-in-onclick": dict(facts(chk, chain=[chk, node("div", onclick=True), node("body")]), x=10.0),
    "#cb-in-role": dict(facts(chk, chain=[chk, node("div", role="button"), node("body")]), x=11.0),
    "#div": dict(facts(node("div", label=""), chain=[node("div"), node("body")]), x=12.0),
    "#div-tab": dict(facts(node("div", role="tab", label="Сообщения")), x=13.0),
    "#div-ax": dict(facts(node("div", role="button", label="Фильтры", ax=True)), x=13.1),
    "#summary": dict(facts(node("summary", label="Условия продажи")), x=13.2),
    "#div-word": dict(facts(node("div", role="button", label="Сообщения")), x=13.3),
    "#ax-empty": dict(facts(node("div", role="button", label="", ax=True)), x=13.4),
    "#btn-fa": dict(facts(node("button", "button", label="Подробнее", fa=True, ax=True)), x=13.5),
    "#btn-ax": dict(facts(node("button", "", label="Подробнее", ax=True)), x=13.6),
    "#btn-sub-fa": dict(facts(node("button", "", label="Подробнее", ax=True, fa=True)), x=13.61),
    "#btn-sub-form": dict(facts(node("button", "", label="Подробнее", ax=True),
                                form={"action": SITE + "/k", "label": "", "method": "get"}), x=13.62),
    "#phone": dict(facts(node("div", role="button", label="Показать телефон")), x=13.7),
    "#in-submit": dict(facts(node("span", role="button", label="Подробнее", ax=True),
                             chain=[node("span", role="button", label="Подробнее", ax=True),
                                    node("button", "submit", label="Подробнее", fa=True), node("body")]), x=13.8),
    "#in-label": dict(facts(node("span", role="button", label="Подробнее", ax=True),
                            chain=[node("span", role="button", label="Подробнее", ax=True),
                                   node("label", ctag="input", ctype="checkbox", label="Подробнее"), node("body")]),
                      x=13.9),
    "#ext": dict(facts(node("a", href="https://evil.com/x", label="туда")), x=14.0),
    "#js": dict(facts(node("a", href="javascript:void(0)", label="js")), x=15.0),
    "#blank": dict(facts(node("a", href=SITE + "/y", target="_blank", label="новое окно")), x=16.0),
    "#dl": dict(facts(node("a", href=SITE + "/f.pdf", download=True, label="скачать")), x=17.0),
    "#a-onclick": dict(facts(node("a", href=SITE + "/y", onclick=True, label="y")), x=18.0),
    "#a-role-btn": dict(facts(node("a", href=SITE + "/y", role="button", label="y")), x=19.0),
    "#cover": dict(facts(chk, hit=False), x=20.0),
    "#leave": dict(facts(node("a", href=SITE + "/go", label="go")), x=21.0),
    "#buy": dict(facts(node("a", href=SITE + "/item/1", label="Купить")), x=22.0),
})
D.after["#leave"] = "https://evil.com/landing"
res = act("click", "#cb", K)
clicks = D.clicked()
moves = [b["params"]["type"] for b in D.cmds()]
check("[K2] флажок input checkbox — нажат: mouseMoved, mousePressed, mouseReleased в центр, вкладка окна",
      res["state"] == "done" and "checkbox" in res["text"] and moves == ["mouseMoved", "mousePressed", "mouseReleased"]
      and clicks == [{"type": "mouseReleased", "x": 1.0, "y": 200.0, "button": "left", "clickCount": 1}]
      and all(b.get("target") == "work" for b in D.cmds()), (res, D.cmds()))
for sel, kind in (("#radio", "radio"), ("#label", "checkbox"), ("#link", "link"), ("#cb-in-label", "checkbox")):
    res = act("click", sel, K)
    check(f"[K2] {sel} — нажат ({kind})", res["state"] == "done" and f"({kind})" in res["text"] and D.clicked(), res)
for sel, label, word in (
        ("#span-in-btn", "K1", "submit"), ("#btn-role-cb", "K2", "роль его не расширяет"),
        ("#cb-role-button", "K2", "submit"), ("#cb-in-a", "K3", "вложен"), ("#cb-in-onclick", "K3", "вложен"),
        ("#cb-in-role", "K3", "вложен"), ("#div", "K6", "нет флажка"),
        ("#ext", "K5", "не на ads.test"), ("#js", "K5", "не на"), ("#dl", "K5", "submit"),
        ("#a-onclick", "K2", "submit"), ("#a-role-btn", "K2", "submit"), ("#cover", "K4", "закрыл")):
    res = act("click", sel, K)
    check(f"[{label}] click {sel} — отказ ({word}), нажатия нет",
          res["state"] == "refused" and word in res["why"] and not D.clicked(), res)
res = act("click", "#blank", K)
check("[K5][metis-1447] click #blank (target=_blank того же сайта) — адрес открыт в рабочей вкладке, нажатия нет",
      res["state"] == "done" and "в этой вкладке" in res["text"] and not D.clicked(), res)
for sel, what in (("#div-tab", "role=tab «Сообщения»"), ("#div-ax", "aria-expanded «Фильтры»"),
                  ("#summary", "summary «Условия продажи»"), ("#btn-ax", "button без type вне формы, aria-expanded")):
    res = act("click", sel, K)
    check(f"[K6][metis-1268] click {sel} — {what} без формы: раскрытие блока по разрешающему признаку, нажато",
          res["state"] == "done" and "(раскрытие)" in res["text"] and len(D.clicked()) == 1, res)
for sel, what in (("#div-word", "надпись не из EXPAND_WORDS, признака нет"), ("#ax-empty", "пустая надпись"),
                  ("#btn-fa", "кнопка с атрибутом form="), ("#btn-sub-fa", "button без type с form="),
                  ("#btn-sub-form", "button без type в форме"),
                  ("#phone", "«Показать телефон»"), ("#in-submit", "предок — button submit с form="),
                  ("#in-label", "предок — label")):
    res = act("click", sel, K)
    check(f"[K6][metis-1268] click {sel} — {what}: не раскрытие, отказ, нажатия нет",
          res["state"] == "refused" and not D.clicked(), (sel, res))
D.point_shift = 3.0
res = act("click", "#cb", K)
check("[K4] рамка сдвинулась после замера (плавная прокрутка, анимация) — отказ, нажатия нет",
      res["state"] == "refused" and "сдвинулся" in res["why"] and not D.clicked(), res)
D.point_shift, D.point_hit = 0.0, False
res = act("click", "#cb", K)
check("[K4] точку закрыл другой элемент к моменту нажатия — отказ", res["state"] == "refused" and "закрыл" in res["why"]
      and not D.clicked(), res)
D.point_hit = True
check("[S8][metis-1268] FACTS_JS: поля вне формы — только видимые или непустые (скрытый виджет отзыва КАД с email "
      "не делает «Найти» личной формой)", "n.getClientRects().length || String(n.value" in B.facts_js("#a"))
check("[K4] прокрутка в FACTS_JS мгновенная (behavior: 'instant'), без smooth",
      "behavior: 'instant'" in B.facts_js("#a") and "smooth" not in B.facts_js("#a"))
res = act("click", "#leave", K)
check("[A7] нажатие увело на чужой сайт — about:blank и отказ", res["state"] == "refused" and D.tab == "about:blank"
      and len(D.clicked()) == 1, res)
res = act("click", "#buy", K)
check("[F1] ссылка «Купить» — отказ «оплата», нажатия нет", res["state"] == "refused" and "оплата" in res["why"]
      and not D.clicked(), res)
res = act("click", "#nope", K)
check("click: элемента нет — отказ", res["state"] == "refused" and "нет" in res["why"] and not D.cmds(), res)

# --- ввод ----------------------------------------------------------------------------------------------------------------
res = act("type", "#title", SITE + "/items/new", text="Диван угловой")
ins = [b for b in D.cmds() if b["method"] == "Input.insertText"]
check("type в текстовое поле — фокус в FACTS_JS, Input.insertText с текстом", res["state"] == "done"
      and ins == [{"method": "Input.insertText", "params": {"text": "Диван угловой"}, "target": "work"}], (res, D.cmds()))
res = act("type", "#title", SITE + "/items/new", text="a\nb")
check("type: перевод строки в input (отправил бы форму) — отказ", res["state"] == "refused" and not D.cmds(), res)
res = act("type", "#about", SITE + "/items/new", text="a\nb")
check("type: перевод строки в textarea — можно", res["state"] == "done" and D.cmds(), res)
res = act("type", "#agree", SITE + "/items/new", text="x")
check("type в флажок — отказ «не текстовое поле»", res["state"] == "refused" and "не текстовое" in res["why"]
      and not D.cmds(), res)
D.focusable = False
res = act("type", "#title", SITE + "/items/new", text="x")
check("type: поле не приняло фокус — отказ", res["state"] == "refused" and "фокус" in res["why"] and not D.cmds(), res)
D.focusable = True

# --- [F1] оплата, [F2] важная форма -------------------------------------------------------------------------------
PAY = SITE + "/p"
IMP = SITE + "/i"
D.page(PAY, {
    "#card": facts(SEND, fields=[field("cardnumber", "4111", label="Номер карты")], form=FORM, buttons=["Далее"]),
    "#cc": facts(SEND, fields=[field("x", "4111", auto="cc-number")], form=FORM),
    "#pay": facts(node("button", "submit", label="Оплатить 500 ₽"), fields=[TITLE], form=FORM),
    "#promo": facts(node("button", "submit", label="Продвинуть объявление"), fields=[TITLE], form=FORM),
    "#checkout": facts(SEND, fields=[TITLE], form={"action": SITE + "/checkout/confirm", "label": ""}),
    "#yoo": facts(SEND, fields=[TITLE], form={"action": "https://yoomoney.ru/quickpay", "label": ""}),
    "#t-card": facts(node("input", "text"), fields=[field("cvc", "")], form=FORM),
})
D.page(SITE + "/payment/1", {"#send": ORD})
D.page(IMP, {
    "#pw": facts(node("button", "submit", label="Далее"), fields=[field("login", "a"), field("p", "", type_="password")],
                 form=FORM),
    "#otp": facts(SEND, fields=[field("code", "", auto="one-time-code")], form=FORM),
    "#sms": facts(SEND, fields=[field("c", "", label="Код из СМС")], form=FORM),
    "#login": facts(node("button", "submit", label="Войти"), fields=[TITLE], form=FORM),
    "#mail": facts(node("button", "submit", label="Сменить почту"), fields=[TITLE], form=FORM),
    "#contract": facts(node("button", "submit", label="Подписать договор"), fields=[TITLE], form=FORM),
    "#bid": facts(node("button", "submit", label="Подать заявку на участие"), fields=[TITLE], form=FORM),
    "#rate": facts(node("button", "submit", label="Сделать ставку"), fields=[TITLE], form=FORM),
    "#transfer": facts(node("button", "submit", label="Перевести"), fields=[TITLE], form=FORM,
                       heads=["Перевод денег на карту"]),
    "#acc": facts(node("button", "submit", label="Удалить аккаунт"), fields=[TITLE], form=FORM),
    "#esia": facts(SEND, fields=[TITLE], form={"action": "https://esia.gosuslugi.ru/login", "label": ""}),
    "#signin": facts(SEND, fields=[TITLE], form={"action": SITE + "/signin", "label": ""}),
    "#t-pw": facts(node("input", "text"), fields=[field("p", "", type_="password")], form=FORM),
})
D.page(SITE + "/login", {"#send": ORD})
for page, sels, word in ((PAY, ("#card", "#cc", "#pay", "#promo", "#checkout", "#yoo"), "оплата"),
                         (SITE + "/payment/1", ("#send",), "оплата"),
                         (IMP, ("#pw", "#otp", "#sms", "#login", "#mail", "#contract", "#bid", "#rate", "#transfer",
                                "#acc", "#esia", "#signin"), "важная форма"),
                         (SITE + "/login", ("#send",), "важная форма")):
    for sel in sels:
        finger(0)
        res = act("submit", sel, page)
        f = ("F1" if word == "оплата" else "F2") + "][T1"
        check(f"[{f}] submit {page[len(SITE):]} {sel} — отказ «{word}», окна Touch ID нет, нажатия нет (даже с пальцем)",
              res["state"] == "refused" and word in res["why"] and "только владелец" in res["why"] and not touches()
              and not D.cmds(), res)
finger(3)
res = act("type", "#t-card", PAY, text="4111")
check("[F1] type в форму с полем карты — отказ «оплата»", res["state"] == "refused" and "оплата" in res["why"]
      and not D.cmds(), res)
res = act("type", "#t-pw", IMP, text="x")
check("[F2] type в форму с паролем — отказ «важная форма»", res["state"] == "refused" and "важная" in res["why"]
      and not D.cmds(), res)
for sel in ("#pay", "#card"):
    head = f"[{TASK}] Отправить форму на ads.test/p? Код"
    answer(T0 + 1, f"{head} 000000. Кнопка «Оплатить». Поля: «»")
    res = act("submit", sel, PAY)
    check(f"[F1] «да» на вопрос с этим адресом не снимает отказ оплаты ({sel})", res["state"] == "refused"
          and "оплата" in res["why"] and not D.cmds(), res)
for text, want in (("Опубликовать", "ordinary"), ("Сохранить черновик", "ordinary"), ("Найти", "ordinary"),
                   ("Торговый центр", "important"), ("Стереть", "delete"), ("Удалить 3 объявления", "delete-batch"),
                   ("Удалить объявление", "delete"), ("Удалить выбранные", "delete-batch"),
                   ("Удалить все", "delete-batch"), ("Удалить", "delete")):
    got = B.classify(facts(node("button", "submit", label=text), fields=[TITLE], form=FORM), "submit")[0]
    check(f"classify: «{text}» — {want}", got == want, got)
got = B.classify(facts(node("button", "submit", label="Удалить", attrs="btn item2"), fields=[TITLE], form=FORM),
                 "submit")[0]
check("classify: цифра в имени класса (item2) — не пачка", got == "delete", got)
for what, fs, label in (("«Подтвердить» + поле «Код»", [field("c", "", label="Код")], "Подтвердить"),
                        ("«Изменить» + поле почты", [field("m", "", type_="email", label="Новая почта")], "Изменить"),
                        ("«Привязать» + поле телефона", [field("t", "", type_="tel", label="Телефон")], "Привязать")):
    got = B.classify(facts(node("button", "submit", label=label), fields=fs, form=FORM, buttons=[label]), "submit")[0]
    check(f"[F2][metis-0765] classify: {what} — важная форма", got == "important", got)
for what, fs, label in (("обратная связь: почта и «Отправить»", [field("m", "", type_="email", label="Почта")], "Отправить"),
                        ("поиск: «Код ОКВЭД» и «Найти»", [field("o", "", label="Код ОКВЭД")], "Найти")):
    got = B.classify(facts(node("button", "submit", label=label), fields=fs, form=FORM, buttons=[label]), "submit")[0]
    check(f"[F2][metis-0765] classify: {what} — не важная", got == "ordinary", got)
check("[F2][metis-1268] FACTS_JS: скрытые password и cc-* вне формы остаются в полях",
      "=== 'password'" in B.facts_js("#a") and "cc-|new-password" in B.facts_js("#a"))

# --- [C3] [T1]–[T3] обычная форма ----------------------------------------------------------------------------------
NEW = SITE + "/items/new"
finger(0)
res = act("submit", "#send", NEW)
args = touches()[-1] if touches() else ""
check("[C3][T1] обычная форма: палец в окне Touch ID — отправлено, одно нажатие, итог «по Touch ID»",
      res["state"] == "done" and "Touch ID" in res["text"] and len(D.clicked()) == 1, res)
check("[T4] окно отправки: задача, сайт и путь, кнопка, поля формы, кнопка отказа «Отказать»",
      TASK in args and "ads.test/items/new" in args and "Опубликовать" in args and "Название=Диван" in args
      and "Цена=5000" in args and args.endswith(" 120 Отказать"), args)
finger(1)
res = act("submit", "#send", NEW)
check("[C3] отказ в окне Touch ID — не отправлено, «не повторяй», вопроса не выдано",
      res["state"] == "refused" and "отказал" in res["why"] and not D.clicked() and quoted(res["why"]) is None, res)
finger(2)
res = act("submit", "#send", NEW)
q1 = quoted(res.get("why"))
check("[T3] окно не показать (код 2) — отказ с вопросом «[ID] Отправить форму на ads.test/items/new? Код …» и полями",
      res["state"] == "refused" and not D.clicked() and q1 and re.match(
          rf"\[{TASK}\] Отправить форму на ads\.test/items/new\? Код [0-9a-f]{{6}}\. Кнопка «Опубликовать»\. Поля: "
          r"«Название=Диван; Цена=5000»$", q1), res)
res = act("submit", "#send", NEW)
check("[C3] повтор без ответа — тот же код (новый вопрос не плодится)", quoted(res.get("why")) == q1, res)
HELPER["path"] = None
os.environ["PANTHEON_FAKE_IDLE"] = "5"
res = act("submit", "#send", NEW)
check("[T3] помощник не собран — отказ «не собран» и тот же вопрос", res["state"] == "refused" and "не собран" in res["why"]
      and quoted(res["why"]) == q1, res)
HELPER["path"] = TOUCH
os.environ["PANTHEON_FAKE_IDLE"] = "900"
n_touch = len(touches())
for wrong, what in ((q1 + " Ещё: продвинуть", "лишний хвост"), (q1.split(" Кнопка")[0], "только начало с кодом"),
                    (q1.replace("Цена=5000", "Цена=500"), "другие поля")):
    answer(T0 + 2, wrong, "Да — отправить")
    res = act("submit", "#send", NEW)
    check(f"[B3] «да» на вопрос с тем же кодом, но другим текстом ({what}) — не согласие, нажатия нет",
          res["state"] == "refused" and not D.clicked() and quoted(res["why"]) == q1, res)
answer(T0 + 2, q1, "Да — отправить")
res = act("submit", "#send", NEW)
check("[C3][B3] «да» на вопрос с кодом целиком — отправлено по «да», окна Touch ID нет", res["state"] == "done"
      and "«да» владельца" in res["text"] and len(D.clicked()) == 1 and len(touches()) == n_touch, res)
res = act("submit", "#send", NEW)
q2 = quoted(res.get("why"))
check("[C6] одно «да» — одна отправка: повтор — новый код и новый вопрос, нажатия нет",
      res["state"] == "refused" and not D.clicked() and q2 and q2 != q1, res)

# [T2] [C12] форма изменилась, пока окно Touch ID ждало пальца
os.environ["PANTHEON_FAKE_IDLE"] = "5"
finger(0)
D.on_facts = lambda n: D.els[NEW]["#send"]["fields"][0].update(value="Диван-кровать") if n == 2 else None
res = act("submit", "#send", NEW)
D.on_facts = None
check("[T2][C12] палец, но форма изменилась, пока окно ждало, — отказ без нажатия",
      res["state"] == "refused" and "Touch ID" in res["why"] and not D.clicked(), res)
D.els[NEW]["#send"]["fields"][0]["value"] = "Диван"
finger(0)
D.on_facts = lambda n: D.els[NEW]["#send"].update(captcha="hcaptcha") if n == 2 else None
res = act("submit", "#send", NEW)
D.on_facts = None
check("[metis-0077] капча появилась, пока ждало окно Touch ID, — отказ без нажатия",
      res["state"] == "refused" and "капча" in res["why"] and not D.clicked(), res)
D.els[NEW]["#send"].pop("captcha", None)
finger(3)
os.environ["PANTHEON_FAKE_IDLE"] = "900"

# [C4] код одной задачи не действует для другой; [C1] галочка доски — не «да»
C4 = SITE + "/items/c4"
D.page(C4, {"#send": ORD})
os.environ["PANTHEON_FAKE_IDLE"] = "5"
finger(0)
res = run({**req("allow", site="ads.test", actions="submit", why="x"), "task": "metis-0998"})
check("[C4] поручение задачи metis-0998 — своё", res["state"] == "done", res)
finger(3)
clear_touch()
os.environ["PANTHEON_FAKE_IDLE"] = "900"
res = act("submit", "#send", C4)
qc = quoted(res.get("why"))
answer(T0 + 2, qc, "Да — отправить")
D.calls.clear()
res = run({**req("submit", selector="#send"), "task": "metis-0998"})
check("[C4] «да» на код задачи metis-0999 не действует для metis-0998 — свой вопрос с [metis-0998]",
      res["state"] == "refused" and not D.clicked() and (quoted(res["why"]) or "").startswith("[metis-0998] "), res)
qb1 = quoted(res["why"])
with open(os.path.join(STATE, "owner-log", "board.jsonl"), "a", encoding="utf-8") as fh:
    fh.write(json.dumps({"kind": "answer", "id": "metis-0998", "time": time.strftime("%Y-%m-%dT%H:%M:%S",
                         time.localtime(T0 + 3)), "question": qb1, "answer": "Да — отправить"}, ensure_ascii=False) + "\n")
D.calls.clear()
res = run({**req("submit", selector="#send"), "task": "metis-0998"})
check("[C1] галочка на доске на этот вопрос — не согласие", res["state"] == "refused" and not D.clicked(), res)
res = act("submit", "#send", C4)
check("[C4] своя задача — по «да» отправлено", res["state"] == "done" and len(D.clicked()) == 1, res)

# [C5] форма изменилась после вопроса
answer(T0 + 3, q2, "Да — отправить")
D.els[NEW]["#send"]["fields"][1]["value"] = "50000"
res = act("submit", "#send", NEW)
q3 = quoted(res.get("why"))
check("[C5] форма изменилась после вопроса (цена 5000 → 50000: ввод, скрипт, stepUp) — «форма изменилась», новый "
      "вопрос с новыми полями", res["state"] == "refused" and "изменилась" in res["why"] and not D.clicked()
      and q3 and q3 != q2 and "Цена=50000" in q3, res)
D.els[NEW]["#send"]["fields"][1]["value"] = "5000"
res = act("submit", "#send", NEW)
check("[C5] форма вернулась к виду вопроса — «да» на прежний вопрос снова подходит", res["state"] == "done", res)
D.els[NEW]["#send"]["fields"].append(field("vip", "", type_="checkbox", label="VIP", checked=True))
answer(T0 + 4, q3, "Да — отправить")
res = act("submit", "#send", NEW)
check("[C5] отмечен флажок (reset, нажатие) — отпечаток другой, «да» не подходит", res["state"] == "refused"
      and not D.clicked(), res)
D.els[NEW]["#send"]["fields"].pop()

# [C4] [C10] адрес: путь и запрос
res = act("submit", "#send", NEW)
qx = quoted(res.get("why"))
answer(T0 + 5, qx, "Да — отправить")
for other in (SITE + "/items/other", SITE + "/items/new?draft=2"):
    res = act("submit", "#send", other)
    check(f"[C10] «да» на вопрос по /items/new не действует на {other[len(SITE):]} — новый вопрос с этим адресом",
          res["state"] == "refused" and not D.clicked() and quoted(res["why"]) and
          other[len("https://www."):] + "?" in quoted(res["why"]), res)
res = act("submit", "#send", NEW)
check("[C10] на прежнем адресе тот же ответ действует", res["state"] == "done", res)

# [C11] время «да» — время вопроса: ответ раньше выдачи кода не засчитан
at(T0 + 100)
res = act("submit", "#send", NEW)
qe = quoted(res.get("why"))
answer(T0 + 50, qe, "Да — отправить")
res = act("submit", "#send", NEW)
check("[C11] ответ записан раньше выдачи кода — не засчитан", res["state"] == "refused" and not D.clicked(), res)
answer(T0 + 101, qe, "Нет")
res = act("submit", "#send", NEW)
check("[C11] последний ответ «Нет» — не согласие", res["state"] == "refused" and not D.clicked(), res)
at(T0)

# [C13] форма уходит на другой сайт
D.page(SITE + "/x", {"#send": facts(SEND, fields=[TITLE], form={"action": "https://evil.com/collect", "label": ""}),
                     "#js": facts(SEND, fields=[TITLE], form={"action": "javascript:void(0)", "label": ""})})
finger(0)
for sel, word in (("#send", "evil.com"), ("#js", "не проверить")):
    res = act("submit", sel, SITE + "/x")
    check(f"[C13] форма уходит на другой сайт ({sel}) — отказ, окна нет", res["state"] == "refused" and word in res["why"]
          and not D.cmds(), res)
finger(3)

# [B2] действующие адрес и окно отправки: formaction и formtarget нажимаемой кнопки, target формы, <base target>
def tform(action=SITE + "/items/new", own=SITE + "/items/new", method="post", target=""):
    return {"action": action, "own": own, "method": method, "target": target, "label": ""}


D.page(SITE + "/y", {"#fa": facts(SEND, fields=[TITLE], form=tform(action="https://evil.com/collect")),
                     "#blank": facts(SEND, fields=[TITLE], form=tform(target="_blank")),
                     "#named": facts(SEND, fields=[TITLE], form=tform(target="result")),
                     "#self": facts(SEND, fields=[TITLE], form=tform(target="_self"))})
os.environ["PANTHEON_FAKE_IDLE"] = "5"
finger(0)
clear_touch()
for sel, word in (("#fa", "evil.com"), ("#blank", "_blank"), ("#named", "result")):
    res = act("submit", sel, SITE + "/y")
    check(f"[B2] {sel}: форма уходит не туда («{word}») — отказ даже с пальцем, окна Touch ID нет, нажатия нет",
          res["state"] == "refused" and word in res["why"] and not touches() and not D.clicked(), res)
res = act("submit", "#self", SITE + "/y")
check("[B2] formtarget _self — отправка как обычно (палец)", res["state"] == "done" and len(D.clicked()) == 1, res)
finger(3)
clear_touch()
base = facts(SEND, fields=[TITLE], form=tform())
for k, v in (("action", SITE + "/items/other"), ("own", SITE + "/items/other"), ("method", "get"),
             ("target", "_blank")):
    f2 = copy.deepcopy(base)
    f2["form"][k] = v
    check(f"[B2] form_digest: другое {k} формы — другой отпечаток (прежнее «да» не подходит)",
          B.form_digest(f2) != B.form_digest(base))
for form, what in ((tform(own=SITE + "/checkout"), "собственный action формы — /checkout"),
                   (tform(action="https://yoomoney.ru/quickpay"), "formaction кнопки — yoomoney.ru")):
    got = B.classify(facts(SEND, fields=[TITLE], form=form), "submit")[0]
    check(f"[B2] classify: {what} — оплата", got == "pay", got)
js = B.FACTS_JS   # без обёртки facts_js: в признаках капчи есть свой new URL (адрес фрейма, metis-0077)
check("[B2][B4] FACTS_JS: адрес, метод и окно отправки — разобранные браузером formAction, formMethod, formTarget "
      "кнопки, свойства формы геттерами прототипа, <base target>, document.baseURI; не new URL от location.href",
      all(x in js for x in ("sp('formAction')", "sp('formMethod')", "sp('formTarget')", "fp('target')",
                            "own: fp('action')",
                            "action: sub && sub.hasAttribute('formaction') ? sp('formAction') : fp('action')", "base[target]", "HTMLFormElement.prototype",
                            "base: document.baseURI"))
      and "new URL(" not in js and "location.href, location.href" not in js)

# [B4] <base href> чужого origin: относительный action ушёл бы туда — отказ до согласия
D.page(SITE + "/z", {"#evil": dict(facts(SEND, fields=[TITLE], form=tform()), base="https://evil.com/"),
                     "#port": dict(facts(SEND, fields=[TITLE], form=tform()), base="https://www.ads.test:8443/"),
                     "#same": dict(facts(SEND, fields=[TITLE], form=tform()), base=SITE + "/static/"),
                     "#p443": dict(facts(SEND, fields=[TITLE], form=tform()), base="HTTPS://WWW.Ads.test:443/s/")})
os.environ["PANTHEON_FAKE_IDLE"] = "5"
finger(0)
clear_touch()
for sel, word in (("#evil", "evil.com"), ("#port", "8443")):
    res = act("submit", sel, SITE + "/z")
    check(f"[B4] {sel}: <base href> другого origin — отказ даже с пальцем, окна Touch ID нет, нажатия нет",
          res["state"] == "refused" and "base href" in res["why"] and word in res["why"] and not touches()
          and not D.clicked(), res)
res = act("delete", "#evil", SITE + "/z")
check("[B4] delete с <base href> чужого origin — тоже отказ", res["state"] == "refused" and "base href" in res["why"]
      and not D.clicked(), res)
res = act("submit", "#same", SITE + "/z")
check("[B4] <base href> того же origin (другой путь) — отправка как обычно", res["state"] == "done"
      and len(D.clicked()) == 1, res)
res = act("submit", "#p443", SITE + "/z")
check("[B4] <base href> с портом 443 и другим регистром — тот же origin, отправка как обычно", res["state"] == "done"
      and len(D.clicked()) == 1, res)
finger(3)
clear_touch()

# --- [F3] удаление ------------------------------------------------------------------------------------------------
DEL = SITE + "/items"
ITEM_CB = [field("i1", "", type_="checkbox", checked=True), field("i2", "", type_="checkbox", checked=False)]
TWO_CB = [field("i1", "", type_="checkbox", checked=True), field("i2", "", type_="checkbox", checked=True)]
D.page(DEL, {"#del": facts(node("button", "submit", label="Удалить"), fields=ITEM_CB, form=FORM),
             "#del2": facts(node("button", "submit", label="Удалить"), fields=TWO_CB, form=FORM),
             "#delall": facts(node("button", "submit", label="Удалить все"), fields=ITEM_CB, form=FORM),
             "#trash": facts(node("button", "button", label="", attrs="trash-icon"), fields=ITEM_CB, form=FORM)})
reset_mandates()
give(actions="click,submit")
res = act("submit", "#del", DEL)
check("[F3] «Удалить» по поручению без delete — отказ «удаление … в поручении нет», окна нет",
      res["state"] == "refused" and "удаление" in res["why"] and not touches() and not D.cmds(), res)
reset_mandates()
give()
finger(0)
res = act("delete", "#del", DEL)
check("[F3] удаление одного элемента — палец в окне Touch ID, удалено", res["state"] == "done" and "удалено" in res["text"]
      and len(touches()) == 1 and "удалить элемент" in touches()[0] and len(D.clicked()) == 1, res)
res = act("submit", "#trash", DEL)
check("[F3] кнопка-корзина (trash в классе) через submit — удаление одного, палец", res["state"] == "done"
      and "удалено" in res["text"] and len(touches()) == 2, res)
for sel, n in (("#del2", "(2)"), ("#delall", "")):
    res = act("delete", sel, DEL)
    qb = quoted(res.get("why"))
    check(f"[F3][T1] удаление пачки {sel} — окна Touch ID нет даже с пальцем, отказ с вопросом «Удалить пачку{' ' + n if n else ''}»",
          res["state"] == "refused" and len(touches()) == 2 and not D.clicked() and "только «да»" in res["why"]
          and qb and qb.startswith(f"[{TASK}] Удалить пачку{' ' + n if n else ''} на ads.test/items?"), res)
    answer(T0 + 6, qb, "Да — удалить")
    res = act("delete", sel, DEL)
    check(f"[F3] пачка {sel} — «да» на вопрос с кодом: удалено", res["state"] == "done" and len(D.clicked()) == 1
          and len(touches()) == 2, res)
finger(2)
res = act("delete", "#del", DEL)
qd = quoted(res.get("why"))
check("[F3] удаление одного без окна — вопрос «Удалить на …» для «да»", res["state"] == "refused"
      and qd and qd.startswith(f"[{TASK}] Удалить на ads.test/items?"), res)
answer(T0 + 7, qd, "Да — удалить")
res = act("delete", "#del", DEL)
check("[F3] удаление одного — по «да»", res["state"] == "done" and len(D.clicked()) == 1, res)
finger(3)

# [B1] click: без согласия — только обычный класс; адрес ссылки — оплата, вход, удаление
L = SITE + "/l"
D.page(L, {"#pay-link": dict(facts(node("a", href=SITE + "/payment/42", label="Далее")), x=31.0),
           "#login-link": dict(facts(node("a", href=SITE + "/login?next=%2F", label="Далее")), x=32.0),
           "#del-link": dict(facts(node("a", href=SITE + "/item/7/delete", label="x")), x=33.0),
           "#rm-link": dict(facts(node("a", href=SITE + "/items?action=remove&id=3", label="ок")), x=34.0),
           "#destroy-link": dict(facts(node("a", href=SITE + "/item/9/destroy", label="ок")), x=35.0),
           "#cb-del": dict(facts(node("input", "checkbox", label="", attrs="удалить фото")), x=36.0),
           "#ok-link": dict(facts(node("a", href=SITE + "/item/7", label="x")), x=37.0)})
finger(0)
clear_touch()
for sel, word in (("#pay-link", "оплата"), ("#login-link", "важная")):
    res = act("click", sel, L)
    check(f"[B1][F1][F2] click по ссылке {sel}: адрес href — отказ «{word}» даже с пальцем, окна нет, нажатия нет",
          res["state"] == "refused" and word in res["why"] and not touches() and not D.clicked(), res)
reset_mandates()
give(actions="click")
finger(0)
res = act("click", "#del-link", L)
check("[B1][F3] click по удаляющей ссылке (/delete) по поручению без delete — отказ, окна и нажатия нет",
      res["state"] == "refused" and "удаление" in res["why"] and not touches() and not D.clicked(), res)
reset_mandates()
give()
finger(0)
res = act("click", "#del-link", L)
check("[B1][F3][T1] click по удаляющей ссылке — как delete: окно Touch ID «удалить элемент», палец — удалено",
      res["state"] == "done" and "удалено" in res["text"] and len(touches()) == 1 and "удалить элемент" in touches()[0]
      and len(D.clicked()) == 1, res)
res = act("click", "#cb-del", L)
check("[B1][F3] click по флажку «удалить фото» — удаление: окно Touch ID", res["state"] == "done"
      and "удалено" in res["text"] and len(touches()) == 2, res)
finger(2)
for sel, path in (("#rm-link", "remove в запросе"), ("#destroy-link", "destroy в пути")):
    res = act("click", sel, L)
    qr = quoted(res.get("why"))
    check(f"[B1][F3] click по ссылке ({path}) без окна — вопрос «Удалить на ads.test/l?», нажатия нет",
          res["state"] == "refused" and not D.clicked() and qr and qr.startswith(f"[{TASK}] Удалить на ads.test/l?"), res)
n_touch = len(touches())
res = act("click", "#ok-link", L)
check("[B1] click по обычной ссылке того же сайта — без согласия и окна", res["state"] == "done"
      and "(link)" in res["text"] and len(D.clicked()) == 1 and len(touches()) == n_touch, res)
finger(3)
clear_touch()

# --- /cmd только из списка ------------------------------------------------------------------------------------------
try:
    B.cmd("comet", "Runtime.evaluate", {"expression": "1"})
    check("cmd(): метод вне CMD_ALLOWED — Fail", False)
except B.Fail:
    check("cmd(): метод вне CMD_ALLOWED — Fail", True)
src = open(os.path.join(LIB, "browser.py"), encoding="utf-8").read()
check("сырые команды: /cmd в browser.py — только внутри cmd(), CMD_ALLOWED — две команды Input и фокус (--focus)",
      src.count('"/cmd"') == 1 and B.CMD_ALLOWED == ("Input.dispatchMouseEvent", "Input.insertText",
                                                     "Emulation.setFocusEmulationEnabled")
      and not re.search(r'"/(?:close|events|console|close-tab)"', src))
used = set(re.findall(r'\bcmd\(\s*b,\s*"([\w.]+)"', src))
check("сырые команды: cmd(…) в коде зовут только методы CMD_ALLOWED", used and used <= set(B.CMD_ALLOWED), used)

# --- JS: синтаксис и маркеры -------------------------------------------------------------------------------------
node_bin = shutil.which("node")
if node_bin:
    for name, js in (("facts", B.facts_js("a[name=\"x\"]", True)), ("point", B.point_js("#a", 1.5, 2))):
        p = os.path.join(ROOT, f"{name}.js")
        with open(p, "w") as fh:
            fh.write(js + ";\n")
        r = subprocess.run([node_bin, "--check", p], capture_output=True, text=True, timeout=60)
        check(f"JS {name}: синтаксис (node --check)", r.returncode == 0, r.stderr[-300:])
else:
    print("пропущено: нет node — синтаксис JS не проверен")
check("селектор в JS — строкой JSON (кавычки и </script> не ломают выражение)",
      'const S = "a[x=\\"1\\"]";' in B.facts_js('a[x="1"]'))

# --- CLI ------------------------------------------------------------------------------------------------------------
base_env = {"HOME": HOME, "PANTHEON_HOME": PAN, "PANTHEON_STATE": STATE, "PANTHEON_NO_NOTIFY": "1",
            "PATH": os.environ.get("PATH", "/usr/bin:/bin")}
CACHES = os.path.join(HOME, "Library", "Caches", "pantheon-sandbox")
HQ_TMP = os.path.join(CACHES, "hq", "tmp")
os.makedirs(HQ_TMP)
win_env = dict(base_env, PANTHEON_TMP=HQ_TMP, PANTHEON_ROLE="charon")
qd = os.path.join(CACHES, "hq", "browser")
for argv, why in ((["click", "#a"], "--task"), (["allow", "ads.test", "click", "--task", TASK], "--why"),
                  (["allow", "ads.test", "pay", "--task", TASK, "--why", "x"], "pay"),
                  (["type", "#a", "--task", TASK], "ждём"), (["submit", "--task", TASK], "ждём")):
    r = subprocess.run([PY311, "-I", RUN_PY, "browser", *argv], env=win_env, capture_output=True, text=True, timeout=60)
    last = (r.stdout + r.stderr).strip().splitlines()[-1:]
    check(f"CLI {' '.join(argv)}: код 2, причина «{why}» последней строкой, заявки нет",
          r.returncode == 2 and last and why in last[0] and not (os.path.isdir(qd) and os.listdir(qd)), (r.returncode, last))
for argv, op, wait in ((["allow", "ads.test", "click,submit", "--task", TASK, "--why", "объявление"], "allow", None),
                       (["click", "#agree", "--task", TASK], "click", None),
                       (["type", "#q", "диван", "--task", TASK], "type", None),
                       (["delete", "#d", "--task", TASK], "delete", None)):
    req_, w = B.parse(argv)
    check(f"parse {op}: поля заявки и ожидание {'300' if op in ('allow', 'delete') else '240'} с",
          req_["op"] == op and req_["task"] == TASK and w == (300 if op in ("allow", "delete") else 240)
          and (op != "allow" or (req_["site"], req_["actions"], req_["why"]) == ("ads.test", "click,submit", "объявление"))
          and (op != "type" or req_["text"] == "диван"), (req_, w))
r = subprocess.run([PY311, "-I", RUN_PY, "browser", "submit", "#send", "--task", TASK, "--wait", "0"], env=win_env,
                   capture_output=True, text=True, timeout=60)
check("CLI submit из окна: заявка в ящике окна, код 0", r.returncode == 0 and os.path.isdir(qd)
      and len(os.listdir(qd)) == 1, (r.returncode, r.stdout, r.stderr))

# --- metis-1120: поиск без поручения, карточка, один элемент, повтор, --focus ----------------------------------------
reset_mandates()
finger(3)
clear_touch()
SRCH = SITE + "/search"
GETF = {"action": SRCH, "label": "", "method": "get"}
QF = field("q", "диван", type_="search", label="Поиск")
D.page(SRCH, {
    "#find": facts(node("button", "submit", label="Найти"), fields=[QF], form=GETF, buttons=["Найти"]),
    "#q": dict(facts(node("input", "search", attrs="q"), fields=[QF], form=GETF, buttons=["Найти"]), x=20.0),
    "#login": dict(facts(node("button", "submit", label="Войти"),
                         fields=[field("login", "me"), field("pass", "", type_="password", label="Пароль")],
                         form=GETF, buttons=["Войти"]), x=21.0),
    "#inn": dict(facts(node("button", "submit", label="Найти"), fields=[field("inn", "7700000000", label="ИНН")],
                       form={"action": SRCH, "label": ""}, buttons=["Найти"]), x=22.0),
    "#note": dict(facts(node("button", "submit", label="Найти"), fields=[QF, field("t", "x", type_="", tag="textarea")],
                        form=GETF, buttons=["Найти"]), x=23.0),
    "#next": dict(facts(node("button", "", label="Далее")), x=24.0),
    "#more": dict(facts(node("button", "submit", label="Найти"), fields=[QF], form=GETF, buttons=["Найти"]), x=25.0,
                  n=3, many=["button «Найти»", "button «Найти»", "a «Найти»"]),
    "#post": dict(facts(node("button", "submit", label="Сохранить"), fields=[field("title", "x")],
                        form={"action": SRCH, "label": ""}, buttons=["Сохранить"]), x=26.0),
    "#news": dict(facts(node("input", "checkbox", label="Получать рассылку")), x=27.0),
    "#apply": dict(facts(node("button", "submit", label="Apply"),
                         fields=[field("fio", "Иванов", label="ФИО"), field("address", "Москва", label="Адрес")],
                         form={"action": SRCH, "label": "", "method": "post"}, buttons=["Apply"]), x=28.0),
    "#show": dict(facts(node("button", "submit", label="Show"), fields=[QF],
                        form={"action": SRCH, "label": "", "method": "post"}, buttons=["Show"]), x=29.0),
    "#sfind": dict(facts(node("button", "submit", label="Найти"), fields=[QF],
                         form={"action": SRCH, "label": "", "method": "post"}, buttons=["Найти"]), x=30.0),
    "#mail": dict(facts(node("button", "submit", label="Найти"), fields=[field("e", "a@b.ru", type_="email")],
                        form=GETF, buttons=["Найти"]), x=30.5),
    "#wiz": dict(facts(node("button", "submit", label="Далее"),
                       fields=[field("fio", "Иванов", label="ФИО"), field("ph", "+7900", type_="tel")]), x=31.5),
    "#pg2": dict(facts(node("a", href=SITE + "/search?p=2", label="2")), x=32.5),
    "#card": dict(facts(node("a", href=SITE + "/item/9", label="Диван")), x=33.5),
    "#addr": dict(facts(node("input", "text", attrs="address")), x=34.5),
    "#lsend": dict(facts(node("a", href=SITE + "/search#", label="Отправить"),
                         fields=[field("text", "привет", type_="", tag="textarea", label="Сообщение")],
                         form={"action": SRCH, "label": "", "method": "post"}, buttons=[]), x=35.5),
    "#lnext": dict(facts(node("a", href=SITE + "/search?p=3", label="Далее"),
                         fields=[field("fio", "Иванов", label="ФИО")],
                         form={"action": SRCH, "label": "", "method": "post"}, buttons=[]), x=36.5),
    "#lget": dict(facts(node("a", href=SITE + "/search?p=4", label="Далее"), fields=[QF], form=GETF,
                        buttons=["Найти"]), x=37.5),
    "#lresp": dict(facts(node("a", href=SITE + "/vac/1/respond", label="Откликнуться")), x=38.5),
    "#lout": dict(facts(node("a", href=SITE + "/logout", label="Выйти")), x=39.5),
    "#lrep": dict(facts(node("a", href=SITE + "/item/9/report", label="Пожаловаться")), x=40.5),
    "#gaddr": dict(facts(node("button", "submit", label="Найти"), fields=[field("address", "Москва", label="Где")],
                         form=GETF, buttons=["Найти"]), x=41.5)})
res = act("submit", "#find", SRCH)
check("[S1] поиск в форме GET без поручения и согласия — отправлено, нажатие одно, Touch ID не звали, поручения нет",
      res["state"] == "done" and "форма GET" in res["text"] and len(D.clicked()) == 1 and not touches()
      and not mandates(), res)
check("[S1] итог называет выбранный элемент «Найти»", "«Найти»" in res.get("text", ""), res)
res = act("type", "#q", SRCH, text="диван")
check("[S1] ввод в поле поиска GET-формы без поручения", res["state"] == "done" and any(
    c["method"] == "Input.insertText" for c in D.cmds()), res)
res = act("submit", "#login", SRCH)
check("[S2] форма входа (пароль) даже с GET — отказ «важная форма», без нажатий и окна",
      res["state"] == "refused" and "важная форма" in res["why"] and not D.cmds() and not touches(), res)
res = act("submit", "#inn", SRCH)
check("[S3][metis-1268] POST с кнопкой «Найти» и полем ИНН — поиск без поручения (кнопка поиска)",
      res["state"] == "done" and "кнопка поиска" in res["text"] and not touches() and not mandates(), res)
for sel, what in (("#apply", "POST «Apply» с полями ФИО и address"),
                  ("#next", "submit «Далее» вне формы"),
                  ("#wiz", "submit «Далее» вне формы с ФИО и телефоном (шаг мастера)"),
                  ("#mail", "GET-форма с полем email")):
    res = act("submit", sel, SRCH)
    check(f"[S3][charon-relax] {what} — не поиск: отказ без поручения, нажатия и окна нет",
          res["state"] == "refused" and "поручения" in res["why"] and not D.clicked() and not touches(), res)
res = act("submit", "#show", SRCH)
check("[S3][metis-1447] POST «Show» с полем type=search — поиск (метод не важен, слов действия нет): без поручения",
      res["state"] == "done" and "поиск (отправка формы)" in res["text"] and not touches() and not mandates(), res)
res = act("click", "#news", SRCH)
check("[S3][metis-1447] флажок «Получать рассылку» вне формы — нажат без поручения (обратимое нажатие)",
      res["state"] == "done" and "без поручения" in res["text"] and len(D.clicked()) == 1, res)
res = act("submit", "#sfind", SRCH)
check("[S3] POST с полем type=search и кнопкой «Найти» — поиск без поручения",
      res["state"] == "done" and "поле поиска" in res["text"] and not touches(), res)
res = act("type", "#addr", SRCH, text="Москва")
check("[S3][charon-relax] ввод в поле address вне формы (не type=search, не role=search) — по поручению",
      res["state"] == "refused" and "поручения" in res["why"] and not D.cmds(), res)
res = act("click", "#pg2", SRCH)
check("[S4] листание ссылкой «2» — без поручения", res["state"] == "done" and "листание" in res["text"], res)
res = act("click", "#card", SRCH)
check("[S4] ссылка того же сайта — без поручения", res["state"] == "done" and "ссылка" in res["text"], res)
res = act("click", "#lnext", SRCH)
check("[S4][metis-1447] ссылка «Далее» в POST-форме — листание без поручения (ссылка уводит на другую страницу)",
      res["state"] == "done" and "листание" in res["text"] and len(D.clicked()) == 1, res)
for sel, what in (("#lsend", "ссылка «Отправить» в POST-форме с textarea"),
                  ("#lresp", "ссылка «Откликнуться»"), ("#lout", "ссылка «Выйти»"), ("#lrep", "ссылка «Пожаловаться»")):
    res = act("click", sel, SRCH)
    check(f"[S4][argus-439-2] {what} без поручения — отказ, без нажатия",
          res["state"] == "refused" and "поручения" in res["why"] and not D.clicked(), (sel, res))
# metis-1447: надпись действия держит поручение на любом нажатии, не только на ссылке (кнопка вне формы с обработчиком)
D.page(SITE + "/msg", {"#bsend": dict(facts(node("button", label="Отправить сообщение", onclick=True)), x=63.5),
                       "#bresp": dict(facts(node("div", role="button", label="Откликнуться", onclick=True)), x=64.5),
                       "#bsub": dict(facts(node("span", label="Подробнее", attrs="data-action=send", onclick=True)),
                                     x=65.5)})
for sel, what in (("#bsend", "кнопка «Отправить сообщение» вне формы"), ("#bresp", "div role=button «Откликнуться»"),
                  ("#bsub", "элемент с действием send в атрибутах")):
    res = act("click", sel, SITE + "/msg")
    check(f"[S6][metis-1447] {what} — по поручению, без нажатия",
          res["state"] == "refused" and "поручения" in res["why"] and not D.clicked(), (sel, res))
# metis-1154: надписи действия — без поручения не нажимаются
for word in ("Опубликовать", "Сохранить", "Принять"):
    check(f"[metis-1154] «{word}» — слово действия LINK_ACT_WORDS", B.LINK_ACT_WORDS.search(word))

# argus-438-3: белый список ссылок (nav_link) — без поручения только переход на другую страницу того же сайта
SPA = SITE + "/spa"
D.page(SPA, {"#lpub": dict(facts(node("a", href=SPA + "#", label="Опубликовать"),
                                 fields=[field("text", "привет", type_="", tag="textarea", label="Сообщение")]), x=50.5),
             "#lsave": dict(facts(node("a", href=SPA + "#", label="Сохранить")), x=51.5),
             "#lself": dict(facts(node("a", href=SPA, label="Обновить")), x=52.5),
             "#lfrag": dict(facts(node("a", href=SPA + "#top", label="Наверх")), x=53.5),
             "#ltgt": dict(facts(node("a", href=SITE + "/page3", label="Каталог", target="_self")), x=54.5),
             "#lftp": dict(facts(node("a", href="ftp://www.ads.test/page4", label="Архив")), x=55.5),
             "#lempty": dict(facts(node("a", href="", label="Ещё")), x=56.5),
             "#lblank": dict(facts(node("a", href=SITE + "/Card/abc", label="А40-1/2026", target="_blank")), x=63.5),
             "#lclick": dict(facts(node("a", href=SITE + "/page5", label="Каталог", onclick=True)), x=60.5),
             "#ldl": dict(facts(node("a", href=SITE + "/page6", label="Каталог", download=True)), x=61.5),
             "#lext": dict(facts(node("a", href="https://example.com/page7", label="Каталог")), x=62.5),
             "#lother": dict(facts(node("a", href=SITE + "/spa2#", label="Дальше")), x=57.5),
             "#lpage2": dict(facts(node("a", href=SITE + "/page2", label="Каталог")), x=58.5),
             "#lq": dict(facts(node("a", href=SPA + "?p=2#list", label="2")), x=59.5),
             "#wpub": dict(facts(node("a", href=SITE + "/page2", label="Опубликовать")), x=64.5),
             "#wsave": dict(facts(node("a", href=SITE + "/page2", label="Сохранить")), x=65.5),
             "#wacc": dict(facts(node("a", href=SITE + "/page2", label="Принять")), x=66.5)})
for sel in ("#wpub", "#wsave", "#wacc"):
    res = act("click", sel, SPA)
    check(f"[metis-1154] ссылка {sel} на другую страницу с надписью действия — только по поручению",
          res["state"] == "refused" and "поручения" in res["why"] and not D.clicked(), (sel, res))
for sel, what in (("#lpub", "ссылка-якорь «Опубликовать» рядом с textarea без формы"),
                  ("#lsave", "ссылка-якорь «Сохранить» без формы"), ("#lself", "ссылка на ту же страницу"),
                  ("#lfrag", "ссылка на якорь той же страницы"),
                  ("#lftp", "ссылка не http(s)"), ("#lempty", "ссылка с пустым href"),
                  ("#lother", "ссылка на другой путь с голым якорем «#»"), ("#lclick", "ссылка с onclick"),
                  ("#ldl", "ссылка с download"), ("#lext", "ссылка на чужой сайт")):
    res = act("click", sel, SPA)
    check(f"[S4][argus-438-3] {what} без поручения — отказ по поручению, без нажатия",
          res["state"] == "refused" and "поручения" in res["why"] and not D.clicked(), (sel, res))
res = act("click", "#lpage2", SPA)
check("[S4][argus-438-3] ссылка на /page2 того же сайта — без поручения",
      res["state"] == "done" and "ссылка" in res["text"] and not mandates(), res)
res = act("click", "#ltgt", SPA)
check("[S4][metis-1447] ссылка того же сайта с target=_self — без поручения",
      res["state"] == "done" and "ссылка" in res["text"] and not mandates(), res)
n0 = len([1 for p, _ in D.calls if p == "/open"])
res = act("click", "#lblank", SPA)
opened = [b for p, b in D.calls if p == "/open"][n0:]
check("[S4][metis-1447] ссылка того же сайта с target=_blank — открыта в рабочей вкладке, без нажатия и поручения",
      res["state"] == "done" and not D.clicked() and not mandates()
      and [b.get("url") for b in opened] == [SITE + "/Card/abc"], (res, opened))
res = act("click", "#lfrag", SPA)
check("[S4][metis-1447] отказ click по поручению — вопрос владельцу не заводится",
      res["state"] == "refused" and "отправлен вопрос" not in res["why"], res)
res = act("click", "#lq", SPA)
check("[S4][argus-438-3] ссылка «2» на тот же путь с другим запросом — листание без поручения",
      res["state"] == "done" and "листание" in res["text"] and not mandates(), res)
res = act("click", "#lget", SRCH)
check("[S4][argus-439-2] ссылка «Далее» внутри GET-формы поиска — листание без поручения",
      res["state"] == "done" and "листание" in res["text"], res)
res = act("submit", "#gaddr", SRCH)
check("[S4][argus-439-2] GET-форма с полем address — не поиск: отказ без поручения",
      res["state"] == "refused" and "поручения" in res["why"], res)
res = act("submit", "#note", SRCH)
check("[S5] GET-форма с textarea — не поиск: отказ без поручения, без нажатий",
      res["state"] == "refused" and "поручения" in res["why"] and not D.cmds(), res)
res = act("submit", "#more", SRCH)
check("[U1] селектор находит 3 элемента — отказ со списком найденных, без нажатий",
      res["state"] == "refused" and "находит 3" in res["why"] and "a «Найти»" in res["why"] and not D.cmds(), res)

# карточка на блок: действие без поручения — вопрос владельцу с [id]; «да» на этот вопрос — поручение
cards0 = {k for k, v in P.tasks_mod().load_tasks(P.PANTHEON).items() if v[1].get("question")}
res = act("submit", "#post", SRCH, why="сохранить черновик")
got = re.search(r"отправлен вопрос \[([^\]]+)\]", res.get("why", ""))
tasks = P.tasks_mod().load_tasks(P.PANTHEON)
want = B.mandate_question(TASK, "ads.test", ["submit"], "сохранить черновик")
check("[Q2] submit без поручения не поиск — отказ и карточка владельцу: вопрос поручения целиком, ждёт человека",
      res["state"] == "refused" and got and got.group(1) in tasks and got.group(1) not in cards0
      and tasks[got.group(1)][1].get("question") == want and tasks[got.group(1)][1].get("waiting_on") == "human"
      and "--why «сохранить черновик»" in res["why"], res)
answer(P.now() - 1, want)
finger(3)
res = act("submit", "#post", SRCH, why="сохранить черновик")
check("[Q2] после «да» на вопрос карточки — поручение есть, дальше согласие на отправку (вопрос с кодом)",
      any("ads.test__submit" in m for m in mandates()) and res["state"] == "refused" and quoted(res["why"])
      and "Отправить форму" in quoted(res["why"]) and "отправлен вопрос [" in res["why"], (res, mandates()))
got = re.search(r"отправлен вопрос \[([^\]]+)\]", res.get("why", ""))
check("[Q2][metis-1120] вопрос на отправку — тоже карточка владельцу с [id], ждёт человека",
      got and P.tasks_mod().load_tasks(P.PANTHEON).get(got.group(1), (None, {}))[1].get("waiting_on") == "human", res)
answer(P.now() + 1, quoted(res["why"]), "Да — отправить")
at(P.now() + 2)
clear_touch()
res = act("submit", "#post", SRCH, why="сохранить черновик")
check("[Q2][metis-1120] после «да» на карточку отправки — отправлено той же командой, без allow от Зевса и окна",
      res["state"] == "done" and "«да» владельца" in res["text"] and len(D.clicked()) == 1 and not touches()
, res)
reset_mandates()
res = act("click", "#lpub", SPA, why="подписаться на рассылку")
got = re.search(r"отправлен вопрос \[([^\]]+)\]", res.get("why", ""))
want = B.mandate_question(TASK, "ads.test", ["click"], "подписаться на рассылку")
check("[Q2][metis-1447] click без поручения — отказ без карточки владельцу (нажатие обратимо, решает зовущий)",
      res["state"] == "refused" and not got and "allow ads.test click" in res["why"] and not D.clicked(), res)
answer(P.now() + 1, want)
at(P.now() + 2)
res = act("click", "#lpub", SPA, why="подписаться на рассылку")
check("[Q2][metis-1120] после «да» на вопрос поручения (Зевс задал сам) — та же команда нажала, без ручного allow (поручение по «да»)",
      res["state"] == "done" and len(D.clicked()) == 1 and any("ads.test__click" in m for m in mandates()), res)
clear_touch()

# повтор после неудачной отправки: страница не изменилась — согласие не съедено, один повтор
reset_mandates()
give()
D.stuck = True
finger(0)
res = act("submit", "#send", SITE + "/items/new")
check("[P1] отправка по Touch ID, страница не изменилась — итог «не прошла», один повтор",
      res["state"] == "done" and "не изменилась" in res["text"] and "один повтор" in res["text"]
      and len(touches()) == 1, res)
finger(3)
res = act("submit", "#send", SITE + "/items/new")
check("[P1] повтор той же формы — без нового согласия и окна", res["state"] == "done" and "повтору" in res["text"]
      and len(touches()) == 1 and len(D.clicked()) == 1, res)
res = act("submit", "#send", SITE + "/items/new")
check("[P1] второй повтор — снова согласие (повтор не даёт повтора)", res["state"] == "refused"
      and len(touches()) == 2 and not D.clicked(), res)
D.stuck = False
for mode in ("text", "net"):                      # metis-1447: AJAX — адрес и число узлов те же, текст или сеть другие
    reset_mandates()
    give()
    D.stuck, D.ajax = True, mode
    finger(0)
    res = act("submit", "#send", SITE + "/items/new")
    check(f"[A1][metis-1447] AJAX, изменился {mode} при том же адресе и числе узлов — done без «не прошла»",
          res["state"] == "done" and "не изменилась" not in res["text"] and len(D.clicked()) == 1, res)
    finger(3)
    res2 = act("submit", "#send", SITE + "/items/new")
    check(f"[A1][metis-1447] {mode}: страница изменилась — согласие съедено, повтора нет",
          res2["state"] == "refused", res2)
    D.stuck, D.ajax = False, None
reset_mandates()
give()
finger(0)
res = act("submit", "#send", SITE + "/items/new")
finger(3)
res2 = act("submit", "#send", SITE + "/items/new")
check("[P2] страница изменилась — согласие съедено, повтор без согласия не даётся",
      res["state"] == "done" and "не изменилась" not in res["text"] and res2["state"] == "refused", (res, res2))
D.stuck = True
finger(0)
res = act("submit", "#send", SITE + "/items/new")
D.dom += 1                                        # отправка через fetch очистила поле позже: подпись другая
finger(3)
res2 = act("submit", "#send", SITE + "/items/new")
check("[P3] после «не прошла» страница изменилась — повтора без согласия нет, нажатия нет",
      "один повтор" in res["text"] and res2["state"] == "refused" and not D.clicked(), (res, res2))
D.page(SITE + "/msg", {"#send": facts(SEND, fields=[TITLE, field("about", "Привет", type_="", tag="textarea")],
                                      form=FORM, buttons=["Опубликовать"])})
finger(0)
res = act("submit", "#send", SITE + "/msg")
finger(3)
res2 = act("submit", "#send", SITE + "/msg")
check("[P4] форма с textarea, страница не изменилась — повтора нет (двойное сообщение): итог без «один повтор»",
      res["state"] == "done" and "не изменилась" in res["text"] and "один повтор" not in res["text"]
      and res2["state"] == "refused" and not D.clicked(), (res, res2))
TWO = [field("i1", "", type_="checkbox", checked=True), field("i2", "", type_="checkbox", checked=True)]
D.page(SITE + "/items", {"#del2": facts(node("button", "submit", label="Удалить"), fields=TWO, form=FORM),
                         "#del": facts(node("button", "submit", label="Удалить"), fields=TWO[:1], form=FORM)})
res = act("delete", "#del2", SITE + "/items")
answer(P.now() + 1, quoted(res.get("why")), "Да — удалить")
at(P.now() + 2)
res = act("delete", "#del2", SITE + "/items")
res2 = act("delete", "#del2", SITE + "/items")
check("[P5] удаление пачки по «да», страница не изменилась — итог без «один повтор», повтор без нового «да» — отказ",
      res["state"] == "done" and "один повтор" not in res["text"] and res2["state"] == "refused"
      and not D.clicked(), (res, res2))
finger(0)
res = act("delete", "#del", SITE + "/items")
finger(3)
res2 = act("delete", "#del", SITE + "/items")
check("[P5] удаление одного по Touch ID, страница не изменилась — повтора без согласия нет",
      res["state"] == "done" and "один повтор" not in res["text"] and res2["state"] == "refused"
      and not D.clicked(), (res, res2))
D.tab = SITE + "/items"
bf = dict(B.page_facts("comet", "#del2", None))
bk, _ = B.classify(bf, "delete")
B._save("asks", "grant-batch.json", {"grant": True, "task": TASK, "browser": "comet", "window": None,
                                     "key": B.url_key(bf["url"]), "selector": "#del2", "kind": bk,
                                     "digest": B.form_digest(bf), "sig": B.page_sig("comet", None), "issued": P.now(),
                                     "used": None})
try:
    got = B.approve("comet", None, TASK, "#del2", bf, bk)
except (B.Blocked, B.Refuse) as e:
    got = ("отказ", str(e)[:80])
check("[P5] запись повтора у пачки (подложена) — approve её не берёт: нужен новый «да»",
      bk == "delete-batch" and got[0] != "повтор", (bk, got))
D.stuck = False
clear_touch()

# --focus у действия: эмуляция фокуса до действия и выключение после
D.calls.clear()
res = act("submit", "#find", SRCH, focus=True)
foc = [c["params"]["enabled"] for c in D.allcmds() if c["method"] == "Emulation.setFocusEmulationEnabled"]
check("[F3] submit --focus: фокус включён до нажатия и выключен после", res["state"] == "done" and foc == [True, False]
      and D.allcmds()[0]["method"] == "Emulation.setFocusEmulationEnabled", (res, foc))
res = act("submit", "#login", SRCH, focus=True)
foc = [c["params"]["enabled"] for c in D.allcmds() if c["method"] == "Emulation.setFocusEmulationEnabled"]
check("[F3][metis-1447] --focus и отказ до нажатия — фокус не включался", res["state"] == "refused" and foc == [], foc)
res = act("submit", "#find", SRCH)
foc = [c["params"]["enabled"] for c in D.allcmds() if c["method"] == "Emulation.setFocusEmulationEnabled"]
check("[F3][metis-1447] без --focus — фокус по умолчанию: включён перед нажатием, выключен после",
      res["state"] == "done" and foc == [True, False] and D.allcmds()[0]["method"] == "Emulation.setFocusEmulationEnabled",
      (res, foc))
res = act("submit", "#find", SRCH, focus=False)
check("[F3][metis-1447] --no-focus — Emulation не зовётся",
      res["state"] == "done" and not any(c["method"].startswith("Emulation") for c in D.allcmds()), D.allcmds())
res = act("submit", "#login", SRCH)
check("[F3][metis-1447] отказ без нажатия — фокус не включается вовсе", res["state"] == "refused" and not D.allcmds(),
      D.allcmds())

# --- metis-1268, metis-1120: КАД, А-КОСТА, fedresurs — поиск и раскрытие блоков без поручения ------------------------
reset_mandates()
clear_touch()
KAD = "https://kad.arbitr.ru/"
KCARD = KAD + "Card/0f3c"
KFIELDS = [field("", "", type_="", tag="textarea", label="название, ИНН или ОГРН"), field("judge", "", label="Судья"),
           field("court", "", label="Суд"), field("case", "А28-9941/2024", label="Номер дела")]
D.page(KAD, {
    "#num": dict(facts(node("input", "text", attrs="b-form-case sug-cases"), fields=KFIELDS), x=70.5),
    "#find": dict(facts(node("button", "submit", label="Найти"), fields=KFIELDS), x=71.5),
    "#find-who": dict(facts(node("button", "submit", label="Найти"),
                            fields=[dict(KFIELDS[0], value="ООО Ромашка")] + KFIELDS[1:]), x=72.5),
    "#login": dict(facts(node("button", "submit", label="Войти"),
                         fields=[field("login", "me"), field("pass", "", type_="password", label="Пароль")],
                         form={"action": KAD + "Account/Login", "label": "", "method": "post"}, buttons=["Войти"]),
                   x=73.5),
    "#neutral": dict(facts(node("button", "", label="Готово"), fields=KFIELDS), x=69.5),
    "#nolabel": dict(facts(node("button", "", label=""), fields=KFIELDS), x=69.25),
    "#login-get": dict(facts(node("button", "submit", label="Войти"), fields=[field("login", "me")],
                             form={"action": KAD, "label": "", "method": "get"}, buttons=["Войти"]), x=74.5)})
ED = node("div", attrs="b-case-chrono-button js-case-chrono-button js-case-chrono-button--ed")
D.page(KCARD, {
    "#ed": dict(facts(ED, chain=[node("span"), ED, node("div"), node("body")]), elabel="Электронное дело", x=75.5),
    "#chrono": dict(facts(node("div", role="button", label="Полная хронология", attrs="js-collapse")), x=76.5),
    "#yes": dict(facts(node("div", role="button", label="Да")), x=77.5),
    "#save": dict(facts(node("button", "", label="Сохранить")), x=78.5),
    "#send": dict(facts(node("div", role="button", label="", attrs="js-send-btn")), x=79.5),
    "#in-form": dict(facts(node("div", role="button", label="Подробнее"),
                           chain=[node("div", role="button", label="Подробнее"), node("form"), node("body")]), x=80.5),
    "#in-link": dict(facts(node("span"), chain=[node("span"), node("a", href="https://evil.com/x", label="тут"),
                                                node("body")]), elabel="тут", x=81.5)})
res = act("type", "#num", KAD, text="А28-9941/2024")
check("[S6][metis-1120] КАД: ввод номера дела в поле вне формы — без поручения и allow",
      res["state"] == "done" and "без поручения" in res["text"] and any(
          c["method"] == "Input.insertText" for c in D.cmds()) and not mandates(), res)
for sel, what in (("#neutral", "«Готово»"), ("#nolabel", "без надписи")):
    for op in ("click", "submit"):
        res = act(op, sel, KAD)
        check(f"[S6][metis-1447] {op} по элементу отправки {what} без признака поиска — по поручению, без нажатия",
              res["state"] == "refused" and not D.clicked(), (sel, op, res))
# metis-1447: общее правило — ввод в любое поле вне формы на читаемом сайте без списков сайтов; секретные поля — как раньше
KADFREE = "https://example-reads.ru/cases"
LOGINF = {"action": KADFREE + "/Account/Login", "label": "", "method": "post"}
D.page(KADFREE, {
    "#sug-cases": dict(facts(node("textarea", "", attrs="sug-cases"), fields=[field("", "", type_="", tag="textarea")]),
                       x=60.5),
    "#q": dict(facts(node("input", "search", attrs="q"), fields=[field("q", "", type_="search")]), x=61.5),
    "#flt": dict(facts(node("input", "text", attrs="flt-name"), fields=[field("flt-name", "")]), x=62.5),
    "#pw": dict(facts(node("input", "password", attrs="pw"), fields=[field("pw", "", type_="password")]), x=63.5),
    "#card": dict(facts(node("input", "text", attrs="cardnumber"), fields=[field("cardnumber", "")]), x=64.5),
    "#mail": dict(facts(node("input", "text", attrs="subscribe-mail email"), fields=[field("email", "")]), x=65.5),
    "#mail-t": dict(facts(node("input", "email", attrs="x"), fields=[field("x", "", type_="email")]), x=66.5),
    "#tel": dict(facts(node("input", "text", attrs="phone"), fields=[field("phone", "")]), x=67.5),
    "#code": dict(facts(node("input", "text", attrs="cnf", label="Код"), fields=[field("cnf", "")]), x=68.5),
    "#tel-ru": dict(facts(node("input", "text", attrs="f1", label="Телефон"), fields=[field("f1", "")]), x=71.5),
    "#mail-s": dict(dict(facts(node("input", "email", attrs="x"), fields=[field("x", "", type_="email")]), x=70.5),
                    srch=True),
    "#imp": dict(facts(node("input", "text", attrs="login"),
                       fields=[field("login", ""), field("pass", "", type_="password", label="Пароль")],
                       form=LOGINF, buttons=["Войти"]), x=69.5)})
for sel in ("#sug-cases", "#q", "#flt"):
    D.calls.clear()
    reset_mandates()
    res = act("type", sel, KADFREE, text="А28-9941/2024")
    check(f"[S6][metis-1447] ввод в {sel} вне формы на сайте чтения — без вопроса, поручения и allow",
          res["state"] == "done" and "без поручения" in res["text"] and any(
              c["method"] == "Input.insertText" for c in D.cmds()) and not mandates() and not touches(), res)
for sel, what in (("#pw", "пароль"), ("#card", "карта"), ("#mail", "почта"), ("#mail-t", "type=email"),
                  ("#tel", "телефон"), ("#code", "код"), ("#mail-s", "email в role=search"),
                  ("#tel-ru", "подпись «Телефон»")):
    D.calls.clear()
    reset_mandates()
    res = act("type", sel, KADFREE, text="x")
    check(f"[S6][metis-1447] ввод в поле «{what}» — по-прежнему без ввода: отказ или вопрос поручения",
          res["state"] in ("refused", "blocked", "asked") and not any(c["method"] == "Input.insertText" for c in D.cmds())
          and "без поручения" not in str(res), res)
res = act("type", "#imp", KADFREE, text="me")
check("[S6][F2][metis-1447] ввод в поле важной формы (вход) — отказ «важная форма», ввода нет",
      res["state"] == "refused" and "важная форма" in res["why"]
      and not any(c["method"] == "Input.insertText" for c in D.cmds()), res)
res = act("submit", "#find", KAD)
check("[S6][metis-1120] КАД: «Найти» вне формы (пустая textarea участника) — поиск без поручения, allow и Touch ID",
      res["state"] == "done" and "кнопка поиска" in res["text"] and len(D.clicked()) == 1 and not touches()
      and not mandates(), res)
res = act("submit", "#find", KAD)
check("[S6][metis-1447] КАД: submit «Найти» (button[type=submit] вне form, поля поиска) — без поручения как «поиск»",
      res["state"] == "done" and ("поиск (отправка формы)" in res["text"] or "кнопка поиска" in res["text"])
      and not touches() and not mandates(), res)
res = act("click", "#find", KAD)
# metis-1447 (проба на 0.11.440): click по кнопке отправки формы поиска — как submit, без поручения. Раньше
# click отвечал «это submit» (metis-1268, 87f6fc89) и поиск шёл только через pantheon browser submit
check("[S6][metis-1447] КАД: «Найти» через click — поиск без поручения и Touch ID, нажато один раз",
      res["state"] == "done" and "поиск (отправка формы)" in res["text"] and len(D.clicked()) == 1
      and not touches() and not mandates(), res)
res = act("click", "#find-who", KAD)
check("[S6][metis-1447] КАД: click «Найти» при заполненной textarea (сообщение людям) — не поиск, нажатия нет",
      res["state"] == "refused" and "это submit" in res["why"] and not D.clicked(), res)
# metis-1447: форма поиска общего вида — что считается поиском, а что нет, и для submit, и для click
SF = "https://example-reads.ru/find"
PF = {"action": SF, "label": "", "method": "post"}
QX = field("q", "", label="Строка")


def sbtn(label, fields, form=PF, x=0.0):
    return dict(facts(node("button", "submit", label=label), fields=fields, form=form, buttons=[label]), x=x)


D.page(SF, {
    "#s-post": sbtn("Подобрать", [QX], x=90.5),
    "#s-show": sbtn("Показать", [QX], x=90.51),
    "#s-promo": sbtn("Применить", [field("promo", "SALE", label="Промокод")], x=90.52),
    "#s-get2": sbtn("Применить", [QX], form={"action": SF, "label": "", "method": "get"}, x=90.53),
    "#s-role": dict(sbtn("Применить", [QX], x=90.54), srch=True),
    "#s-type": sbtn("Показать", [field("q", "", type_="search")], x=90.55),
    "#s-get": sbtn("Показать", [QX], form={"action": SF, "label": "", "method": "get"}, x=90.6),
    "#s-msg": sbtn("Подобрать", [QX, field("msg", "Здравствуйте", type_="", tag="textarea", label="Сообщение")], x=91.5),
    "#s-mail": sbtn("Подобрать", [QX, field("contact", "", type_="email", label="Почта")], x=92.5),
    "#s-mail2": sbtn("Подобрать", [QX, field("contact", "", label="Ваша почта")], x=92.6),
    "#s-tel": sbtn("Подобрать", [QX, field("phone", "")], x=93.5),
    "#s-file": sbtn("Подобрать", [QX, field("f", "", type_="file")], x=93.6),
    "#s-code": sbtn("Подобрать", [QX, field("c", "", label="Код из СМС")], x=93.7),
    "#s-pass": sbtn("Подобрать", [QX, field("pw", "", type_="password", label="Пароль")], x=93.8),
    "#s-passp": sbtn("Подобрать", [QX, field("passport_no", "")], x=94.5),
    "#s-inn": sbtn("Подобрать", [QX, field("x1", "770000", label="ИНН")], x=94.6),
    "#s-snils": sbtn("Подобрать", [QX, field("x2", "")], x=94.7),
    "#s-bday": sbtn("Подобрать", [QX, field("bday", "", type_="date")], x=94.8),
    "#s-name": sbtn("Подобрать", [QX, field("x3", "Иван", label="Имя")], x=94.9),
    "#s-nof": sbtn("Подобрать", [], x=95.4),
    "#s-color": sbtn("Подобрать", [QX, field("c1", "", type_="color")], x=95.45),
    "#s-ce": sbtn("Подобрать", [QX, field("c2", "", type_="", tag="div")], x=95.46),
    "#s-send": sbtn("Отправить", [QX], x=95.5),
    "#s-resp": sbtn("Откликнуться", [QX], x=95.6),
    "#s-buy": sbtn("Купить", [QX], x=95.7),
    "#s-pub": sbtn("Опубликовать", [QX], x=95.8)})
D.els[SF]["#s-snils"]["fields"][1]["auto"] = "snils"
for sel in ("#s-post", "#s-get", "#s-get2", "#s-role", "#s-type"):
    for op in ("submit", "click"):
        res = act(op, sel, SF)
        check(f"[S6][metis-1447] форма поиска {sel}, {op}: признак поиска есть — без поручения, нажато один раз",
              res["state"] == "done" and len(D.clicked()) == 1 and not touches() and not mandates(), res)
for sel, what in (("#s-msg", "заполненная textarea «Сообщение»"), ("#s-mail", "поле почты type=email"),
                  ("#s-mail2", "поле «Ваша почта»"), ("#s-tel", "поле phone"), ("#s-file", "поле файла"),
                  ("#s-code", "поле «Код из СМС»"), ("#s-pass", "поле пароля"), ("#s-passp", "поле passport_no"),
                  ("#s-inn", "ИНН с текстом"), ("#s-snils", "autocomplete snils"), ("#s-bday", "поле bday"),
                  ("#s-name", "«Имя» с текстом"), ("#s-nof", "кнопка без полей"), ("#s-color", "поле type=color"), ("#s-ce", "contenteditable"), ("#s-send", "кнопка «Отправить»"),
                  ("#s-resp", "кнопка «Откликнуться»"), ("#s-buy", "кнопка «Купить»"),
                  ("#s-pub", "кнопка «Опубликовать»"), ("#s-show", "[metis-1551] «Показать» в POST-форме"),
                  ("#s-promo", "[metis-1551] «Применить» промокод в POST-форме")):
    for op in ("submit", "click"):
        res = act(op, sel, SF)
        check(f"[S6][metis-1447] {what}, {op} — не поиск: по поручению, нажатия и окна нет",
              res["state"] in ("refused", "blocked", "asked") and not D.clicked() and not touches()
              and "без поручения" not in str(res), (sel, op, res))
res = act("submit", "#find-who", KAD)
check("[S6] КАД: textarea участника заполнена — не свободный поиск: отказ по поручению, нажатия нет",
      res["state"] == "refused" and "поручения" in res["why"] and not D.clicked(), res)
for sel in ("#login", "#login-get"):
    finger(0)
    res = act("submit", sel, KAD)
    check(f"[S6][F2][metis-1120] КАД: форма входа {sel} — отказ «важная форма» и с пальцем, нажатия и окна нет",
          res["state"] == "refused" and "важная форма" in res["why"] and not D.cmds() and not touches(), res)
finger(3)
for sel, what in (("#ed", "div «Электронное дело» с обработчиком"), ("#chrono", "div[role=button] «Полная хронология»")):
    res = act("click", sel, KCARD)
    check(f"[S7][metis-1268] КАД: {what} — раскрытие блока без поручения, нажато",
          res["state"] == "done" and "раскрытие" in res["text"] and len(D.clicked()) == 1 and not mandates(), res)
for sel, what in (("#yes", "«Да» диалога"), ("#save", "кнопка «Сохранить» без формы"),
                  ("#send", "кнопка без надписи с классом send"), ("#in-form", "div внутри формы"),
                  ("#in-link", "span внутри ссылки на чужой сайт")):
    res = act("click", sel, KCARD)
    check(f"[S7][metis-1268] {what} — не раскрытие: отказ, нажатия нет", res["state"] == "refused"
          and not D.clicked(), (sel, res))

AK = "https://akosta.info/lots.xhtml"
AKF = {"action": AK, "label": "searchForm", "method": "post"}
AKFIELDS = [field("searchForm:inn", "", label="ИНН должника"), field("searchForm:lot", "77", label="Номер лота")]
AKTORG = [field("searchForm:torgNumber", "", label="Номер торгов"), field("searchForm:lot", "77", label="Номер лота")]
D.page(AK, {
    "#lot": dict(facts(node("input", "text", attrs="searchForm:lot"), fields=AKFIELDS, form=AKF,
                       buttons=["Найти", "Сбросить"], heads=["Поиск лотов"]), x=82.5),
    "#lfind": dict(facts(node("button", "submit", label="Найти"), fields=AKFIELDS, form=AKF,
                         buttons=["Найти", "Сбросить"], heads=["Поиск лотов"]), x=83.5),
    "#lfind-torg": dict(facts(node("button", "submit", label="Найти"), fields=AKFIELDS, form=AKF,
                              buttons=["Найти", "Сбросить"], heads=["Поиск торгов"]), x=83.7),
    "#lfind-lab": dict(facts(node("button", "submit", label="Найти"), fields=AKTORG, form=AKF,
                             buttons=["Найти", "Сбросить"], heads=["Поиск лотов"]), x=83.9),
    "#lbid": dict(facts(node("button", "submit", label="Сделать ставку"), fields=[field("price", "100", type_="number")],
                        form=AKF, buttons=["Сделать ставку"], heads=["Торги по лоту 77"]), x=84.5),
    "#lreq": dict(facts(node("button", "submit", label="Отправить"), fields=[field("note", "x")], form=AKF,
                        buttons=["Отправить"], heads=["Заявка на участие в торгах"]), x=85.5),
    "#lget": dict(facts(node("button", "submit", label="Показать"), fields=[field("lot", "77")],
                        form={"action": AK, "label": "", "method": "get"}, buttons=["Показать"],
                        heads=["Заявка на участие в торгах"]), x=85.9)})
res = act("type", "#lot", AK, text="77")
check("[S8][metis-1268] А-КОСТА: ввод номера лота в форму «Поиск лотов» — не важная форма, без поручения",
      res["state"] == "done" and not mandates(), res)
res = act("submit", "#lfind", AK)
check("[S8][metis-1268] А-КОСТА: «Найти» в POST-форме поиска торгов — поиск без поручения и согласия",
      res["state"] == "done" and "кнопка поиска" in res["text"] and len(D.clicked()) == 1 and not touches(), res)
for sel, what in (("#lbid", "«Сделать ставку»"), ("#lreq", "заявка на участие (заголовок формы)"),
                  ("#lfind-torg", "«Найти» под заголовком «Поиск торгов» (слово важной формы в заголовке)"),
                  ("#lfind-lab", "«Найти» с полем «Номер торгов» (слово важной формы в подписи поля)"),
                  ("#lget", "GET-форма «Показать» под заголовком заявки (не кнопка поиска)")):
    finger(0)
    res = act("submit", sel, AK)
    check(f"[S8][F2] А-КОСТА: {what} — по-прежнему «важная форма», и с пальцем", res["state"] == "refused"
          and "важная форма" in res["why"] and not D.cmds() and not touches(), res)
finger(3)

FR = "https://fedresurs.ru/search/entity"
D.page(FR, {
    "#ffind": dict(facts(node("button", "", label="Найти"), fields=[field("searchString", "7700000000")]), x=86.5),
    "#ftab": dict(facts(node("div", role="tab", label="Сообщения")), x=87.5),
    "#fnav": dict(facts(node("a", href="https://fedresurs.ru/companies/0f3c", label="ООО Ромашка")), x=87.7),
    "#fsrch": dict(facts(node("button", "submit", label="Показать"), fields=[field("searchString", "7700000000")],
                         form={"action": FR, "label": "", "method": "post"}, buttons=["Показать"]), srch=True, x=87.9),
    "#fpost": dict(facts(node("button", "submit", label="Направить"), fields=[field("text", "x")],
                         form={"action": FR, "label": "", "method": "post"}, buttons=["Направить"]), x=88.5)})
check("[S9][metis-1268] fedresurs.ru читается (не закрытый сайт, с уведомлением)",
      B.allowed("fedresurs.ru", DOMAINS, None) == "open" and not B.closed("bankrot.fedresurs.ru"))
res = act("submit", "#ffind", FR)
check("[S9][metis-1268] fedresurs: поиск по ИНН — без поручения, не «госсайт»",
      res["state"] == "done" and "кнопка поиска" in res["text"], res)
res = act("click", "#ftab", FR)
check("[S9][metis-1268] fedresurs: вкладка «Сообщения» — раскрытие без поручения", res["state"] == "done", res)
res = act("click", "#fnav", FR)
check("[S9][metis-1268] fedresurs: ссылка на карточку того же сайта — переход без поручения",
      res["state"] == "done" and len(D.clicked()) == 1 and not mandates(), res)
finger(0)
res = act("submit", "#fsrch", FR)
check("[S9][metis-1268] fedresurs: POST role=search без кнопки поиска («Показать») — «важная форма», не чтение",
      res["state"] == "refused" and "важная форма" in res["why"] and not D.cmds() and not touches(), res)
res = act("submit", "#fpost", FR)
check("[S9][F2] fedresurs: форма не поиск — «важная форма» (площадка или реестр), и с пальцем",
      res["state"] == "refused" and "важная форма" in res["why"] and "реестр" in res["why"] and not touches(), res)
res = run(req("allow", site="fedresurs.ru", actions="click,type", why="прочитать карточку должника"))
check("[S9][metis-1268] allow на fedresurs.ru — поручение даётся (не «госсайт»)", res["state"] == "done", res)
finger(3)
clear_touch()
reset_mandates()

# metis-1268 (находка argus на eec5d6d2): на площадке торгов кнопка с aria-expanded или словом «документ» — не раскрытие,
# если в надписи глагол действия; законное раскрытие там — признак И надпись раскрытия вместе
TG = "https://torgi.gov.ru/new/public/lots/lot/1"
FRL = "https://fedresurs.ru/bidding/0f3c"
D.page(TG, {
    "#tpart": dict(facts(node("button", "", label="Участвовать", ax=True)), x=89.1),
    "#trev": dict(facts(node("button", "", label="Отозвать", ax=True)), x=89.2),
    "#tdocs": dict(facts(node("button", "", label="Документы")), x=89.3)})
D.page(FRL, {
    "#freq": dict(facts(node("button", "", label="Запросить документы")), x=89.4),
    "#freq-ax": dict(facts(node("button", "", label="Запросить документы", ax=True)), x=89.5),
    "#flot": dict(facts(node("button", "", label="Сведения о лоте", ax=True)), x=89.6)})
finger(0)
for sel, url, what in (("#tpart", TG, "torgi.gov.ru: «Участвовать» с aria-expanded"),
                       ("#trev", TG, "torgi.gov.ru: «Отозвать» с aria-expanded"),
                       ("#tdocs", TG, "torgi.gov.ru: «Документы» без признака раскрытия (только слово)"),
                       ("#freq", FRL, "fedresurs: «Запросить документы»"),
                       ("#freq-ax", FRL, "fedresurs: «Запросить документы» с aria-expanded")):
    res = act("click", sel, url)
    check(f"[S9][metis-1268] {what} — не раскрытие: «важная форма», нажатия нет, и с пальцем",
          res["state"] == "refused" and "важная форма" in res["why"] and not D.clicked() and not touches(), (sel, res))
finger(3)
res = act("click", "#flot", FRL)
check("[S9][metis-1268] fedresurs: «Сведения о лоте» с aria-expanded — раскрытие без поручения, нажато",
      res["state"] == "done" and "раскрытие" in res["text"] and len(D.clicked()) == 1 and not mandates(), res)
for lab in ("Участвовать", "Отозвать", "Запросить документы", "Сформировать документ", "Архивировать документы",
            "Подать заявку", "Сделать ставку", "Оплатить задаток"):
    f = facts(node("button", "", label=lab, ax=True))
    check(f"[K6][metis-1268] «{lab}» с aria-expanded вне площадки — не раскрытие (EXPAND_DENY)",
          B.expand_click(dict(f, url="https://kad.arbitr.ru/Card/1")) is None, lab)
check("[K6][metis-1268] «Условия доставки» — раскрытие (ставк только с начала слова)",
      B.expand_click(dict(facts(node("button", "", label="Условия доставки", ax=True)), url=K)) is not None)
for lab in ("Участвовать", "Отозвать"):
    check(f"[F2][metis-1268] «{lab}» — важная надпись на любом сайте",
          B.classify(dict(facts(node("button", "", label=lab)), url=K), "click")[0] == "important", lab)
clear_touch()
reset_mandates()

check("[A1][metis-1447] SIG_JS: хеш текста и записи performance resource в подписи",
      "charCodeAt" in B.SIG_JS and "getEntriesByType('resource')" in B.SIG_JS, B.SIG_JS)
# metis-1447: слова важной формы и оплаты — в собственной подписи элемента, а не во всём тексте блока
LONG = ("Определение суда: принять к производству заявление финансового управляющего о признании договора "
        "недействительным, оплата услуг по договору подтверждена")
for lab in (LONG, "Определение\n" + LONG):
    got = B.classify(dict(facts(node("div", "", label=lab, attrs="js-chrono-item-header")), url=K), "click")[0]
    check("[F3][metis-1447] блок с длинным текстом («заявление», «договор», «оплата») — не важная и не оплата",
          got == "ordinary", got)
for lab, want in (("Подать заявление", "important"), ("Оплатить заказ", "pay")):
    got = B.classify(dict(facts(node("button", "", label=lab)), url=K), "click")[0]
    check(f"[F3][metis-1447] элемент «{lab}» — {want}", got == want, got)
for nd, what in ((node("button", "", label="Подробнее о деле " + LONG), "button: длинная надпись целиком"),
                 (node("div", "", role="button", label="Показать " + LONG), "div role=button: надпись целиком")):
    got = B.classify(dict(facts(nd), url=K), "click")[0]
    check(f"[F3][metis-1447] {what} — оплата видна", got == "pay", got)
got = B.classify(dict(facts(node("div", "", label=LONG, attrs="Подать заявление")), url=K), "click")[0]
check("[F3][metis-1447] подпись в aria-label (attrs) при длинном тексте — важная", got == "important", got)
got = B.classify(dict(facts(node("div", "", label=LONG), fields=[field("pwd", type_="password")],
                                form=FORM), url=K), "click")[0]
check("[F3][metis-1447] форма с полем пароля остаётся важной при длинном тексте цели", got == "important", got)

# metis-1551: слова оплаты, важной формы и удаления в длинной надписи раскрытия — и за 80, и за 200 знаками
LB = "https://example-reads.ru/long"
CALM = "Подробнее о доме: кирпичный, двор закрытый, рядом парк и школа, окна на юг. "


def long_div(text, tag="div", role="", chain=None, x=0.0):
    """Блок, как его отдаёт FACTS_JS: label — первые 200 знаков (у div без роли — пустой), full — надпись целиком."""
    el = dict(node(tag, role=role, label=text[:200] if role else ""), full=text)
    return dict(facts(el, chain=chain and [el, *chain]), elabel=text[:200], x=x)


HIDDEN = ("Купить", "Удалить", "Перевести")
LONGS = {"#l-calm1": long_div(CALM + "Этаж пятый", x=101.0), "#l-calm3": long_div(CALM * 3 + "Этаж пятый", x=102.0),
         "#l-role": long_div(CALM * 3 + "Этаж пятый", role="button", x=103.0),
         "#l-max": long_div(CALM * 300, x=104.0)}
for k, word in enumerate(HIDDEN):
    LONGS[f"#l-80-{k}"] = long_div(CALM + word, x=110.0 + k)
    LONGS[f"#l-200-{k}"] = long_div(CALM * 3 + word, x=120.0 + k)
    LONGS[f"#l-up-{k}"] = long_div("Подробнее", role="button", x=130.0 + k, chain=[   # слово — у предка с onclick
        dict(node("div", onclick=True, label=CALM), full=CALM * 3 + word)])
D.page(LB, LONGS)
for sel in ("#l-calm1", "#l-calm3", "#l-role"):
    res = act("click", sel, LB)
    check(f"[K8][metis-1551] длинный блок без опасных слов {sel} — раскрытие, как раньше: нажато без поручения",
          res["state"] == "done" and "раскрытие" in res["text"] and len(D.clicked()) == 1 and not mandates(), res)
for sel in [s for s in LONGS if s[:5] in ("#l-80", "#l-20", "#l-up")] + ["#l-max"]:
    res = act("click", sel, LB)
    check(f"[K8][metis-1551] {sel}: «{HIDDEN[int(sel[-1])] if sel[-1].isdigit() else 'надпись длиннее предела'}» в "
          "длинной надписи — не раскрытие: отказ, нажатия нет", res["state"] == "refused" and not D.clicked(), res)
for word, want in (("Купить", "pay"), ("Перевести", "important"), ("Удалить", "delete")):
    got = B.classify(dict(long_div(CALM * 3 + word, tag="button"), url=LB), "submit")[0]
    check(f"[K8][metis-1551] кнопка: «{word}» за 200-м знаком — {want}", got.startswith(want), got)
nav = dict(node("a", href="https://example-reads.ru/other", label=CALM), full=CALM * 3 + "Купить")
check("[K8][metis-1551] ссылка-переход: слово за 200-м знаком вид не меняет — как раньше",
      B.classify(dict(facts(nav), url=LB), "click")[0] == "ordinary")
check("[K8][metis-1551] FACTS_JS отдаёт полную надпись цели и интерактивных узлов, предел больше FULL_MAX",
      "full: inter(n) || n === e ? full(n)" in B.FACTS_JS and f"slice(0, {B.FULL_MAX + 1})" in B.FACTS_JS)
for sel in ("#s-get", "#s-get2"):
    got = B.search_submit(D.els[SF][sel], "click")
    check(f"[S6][metis-1551] GET-форма {sel}: «Показать» и «Применить» — поиск", got == B.SEARCH_SUBMIT, got)
# тот же блок через submit: поле type=search вне form делало поиском любую надпись (возврат argus, PR #657)
LS, QS = "https://example-reads.ru/long-search", [field("q", "", type_="search")]
GETF = {"action": LS, "label": "", "method": "get"}
WRAP = dict(node("div", onclick=True, label=CALM), full=CALM * 3 + "Купить")
D.page(LS, {**{s: dict(v, fields=QS) for s, v in LONGS.items()},
            **{f"#g-{k}": dict(long_div(CALM + w), fields=[QX], form=GETF, x=150.0 + k) for k, w in enumerate(HIDDEN)},
            "#g-send": dict(long_div(CALM + "Отправить"), fields=QS, x=155.0),
            "#g-find": dict(long_div("Найти", tag="button", role="button", chain=[WRAP]), fields=QS, x=156.0)})
for sel in [s for s in LONGS if s[:5] in ("#l-80", "#l-20", "#l-up")] + ["#l-max", "#g-0", "#g-1", "#g-2", "#g-send"]:
    res = act("submit", sel, LS)
    check(f"[S6][metis-1551] submit {sel}: опасное слово в длинной надписи рядом с поиском — без поручения отказ, "
          "нажатия нет", res["state"] == "refused" and "поручения" in res["why"] and not D.clicked()
          and not touches(), res)
res = act("submit", "#g-find", LS)
check("[S6][metis-1551] submit «Найти» внутри обёртки с onclick, где есть «Купить», — поиск, как раньше",
      res["state"] == "done" and len(D.clicked()) == 1 and not touches() and not mandates(), res)

# metis-1551: смена почты или телефона на странице без тега form — тоже важная
CT = "https://example-reads.ru/me"
MAILF = [field("m", "", type_="email", label="Новая почта")]
TELF = [field("t", "", type_="tel", label="Телефон")]
D.page(CT, {
    "#c-mail": dict(facts(node("button", "", label="Привязать"), fields=MAILF), x=140.0),
    "#c-tel": dict(facts(node("button", "", label="Привязать"), fields=TELF), x=141.0),
    "#c-name": dict(facts(node("button", "", label="Изменить"), fields=[field("user_email", "")]), x=142.0),
    "#c-ax": dict(facts(node("div", role="button", label="Привязать", ax=True), fields=MAILF), x=143.0),
    "#c-long": dict(long_div(CALM * 3 + "Привязать"), fields=MAILF, x=144.0),
    "#c-more": dict(facts(node("button", "", label="Подробнее"), fields=MAILF), x=145.0),
    "#c-hist": dict(facts(node("button", "", label="История изменений"), fields=MAILF), x=146.0),
    "#c-nav": dict(facts(node("a", href="https://example-reads.ru/news", label="Обновить список"), fields=MAILF), x=147.0),
    "#c-none": dict(facts(node("button", "", label="Привязать", ax=True), fields=[QX]), x=148.0)})
finger(0)
for sel in ("#c-mail", "#c-tel", "#c-name", "#c-ax", "#c-long"):
    for op in ("click", "submit"):
        res = act(op, sel, CT)
        check(f"[F2][metis-1551] смена контакта без form {sel}, {op} — «важная форма» и с пальцем, нажатия нет",
              res["state"] == "refused" and "важная форма" in res["why"] and not D.clicked() and not touches(), res)
finger(3)
for sel in ("#c-more", "#c-hist", "#c-nav", "#c-none"):
    res = act("click", sel, CT)
    check(f"[F2][metis-1551] {sel}: раскрытие и ссылка рядом с полем почты, «Привязать» без контакта — нажато",
          res["state"] == "done" and len(D.clicked()) == 1 and not mandates(), res)
for lab, want in (("Автомобиль", "ordinary"), ("Мобильный", "important"), ("Ваш моб.", "important")):
    got = B.classify(dict(facts(node("button", "", label="Изменить"), fields=[field("f1", "", label=lab)]), url=CT), "click")[0]
    check(f"[F2][metis-1551] «Изменить» рядом с полем «{lab}» — {want}", got == want, got)
got = B.classify(dict(facts(node("input", "text", label="Обновить"), fields=MAILF), url=CT), "type")[0]
check("[F2][metis-1551] ввод в поле на странице с почтой без form — не важная", got == "ordinary", got)

# metis-1557: «Применить» без согласия — не из-за поля type=search вне form и не из-за метода по умолчанию
AP, TQ = "https://example-reads.ru/apply", field("q", "", type_="search")
NOM = {"action": AP, "label": "", "method": ""}             # так FACTS_JS отдаёт форму без атрибута method
D.page(AP, {
    "#a-out": dict(sbtn("Применить", [TQ], form=None, x=160.0)),
    "#a-any": dict(sbtn("Выбрать", [TQ], form=None, x=161.0)),
    "#a-js": dict(sbtn("Применить", [field("promo", "SALE", label="Промокод")], form=NOM, x=162.0)),
    "#a-find": dict(sbtn("Найти", [TQ], form=None, x=163.0)),
    "#a-role": dict(sbtn("Применить", [QX], form=None, x=164.0), srch=True),
    "#a-type": dict(sbtn("Применить", [TQ], form=NOM, x=165.0)),
    "#a-nfind": dict(sbtn("Найти", [QX], form=NOM, x=166.0))})
for sel, what in (("#a-out", "«Применить» вне form при поле type=search на странице"),
                  ("#a-any", "кнопка вне form при поле type=search на странице"),
                  ("#a-js", "«Применить» промокод в форме без method")):
    for op in ("submit", "click"):
        res = act(op, sel, AP)
        check(f"[S6][metis-1557] {what}, {op} — по поручению, нажатия и окна нет",
              res["state"] in ("refused", "blocked", "asked") and not D.clicked() and not touches()
              and "без поручения" not in str(res), (sel, op, res))
for sel in ("#a-find", "#a-role", "#a-type", "#a-nfind"):
    for op in ("submit", "click"):
        res = act(op, sel, AP)
        check(f"[S6][metis-1557] поиск {sel}, {op} — без поручения, нажато один раз",
              res["state"] == "done" and len(D.clicked()) == 1 and not touches() and not mandates(), res)
# сам метод из FACTS_JS: у формы без атрибута method браузер отдаёт form.method == "get" — в фактах должно быть пусто
expr = re.search(r"method: (\(sub && sub\.hasAttribute\('formmethod'\).*?\)\.toLowerCase\(\)),", B.FACTS_JS)
check("[S6][metis-1557] FACTS_JS: выражение метода найдено", bool(expr))
if node_bin and expr:
    p = os.path.join(ROOT, "method.js")
    with open(p, "w") as fh:
        fh.write("const at = (n, k) => (n.getAttribute(k) || ''); const sp = k => 'post';\n"
                 "const run = attr => { const sub = null, f = { getAttribute: () => attr }, fp = () => 'get';\n"
                 f"  return {expr.group(1)}; }};\n"
                 "console.log(JSON.stringify([run(null), run(''), run('get')]));\n")
    r = subprocess.run([node_bin, p], capture_output=True, text=True, timeout=60)
    check("[S6][metis-1557] FACTS_JS: без атрибута method метод пустой, с method=get — get",
          r.stdout.strip() == '["","","get"]', (r.stdout, r.stderr[-300:]))

print(f"\n{sum(results)}/{len(results)} прошли")
sys.exit(0 if all(results) else 1)
