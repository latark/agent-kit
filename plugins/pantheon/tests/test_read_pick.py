#!/usr/bin/env python3
"""Какой чат читать (metis-0272, lib/read_pick.py): «чат Y в Z», тема форума, снимок экрана, выбор из нескольких.

Запуск: python3 -I plugins/pantheon/tests/test_read_pick.py  (код выхода 0 — все прошли)
Поддельные источник и claude, временные папки. Главное: названия чужих чатов (канарейки) есть только в файлах заявки, но
не в выводе, state.json, журнале, карточках и уведомлениях; выбранный чат назван в вопросе о согласии (metis-1284); снимок — 0600 в папке 0700 и исчезает вместе с заявкой;
несколько подходящих — вопрос владельцу, а не догадка.
"""
import atexit
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from _py311 import PY311, mkroot  # CLI pantheon — только на Python 3.11+

_ROOT = mkroot("read-pick-")
tempfile.tempdir = _ROOT
os.environ["TMPDIR"] = _ROOT
atexit.register(shutil.rmtree, _ROOT, True)
LIBDIR = os.path.join(os.path.dirname(HERE), "lib")
RUN_PY = os.path.join(LIBDIR, "run.py")
sys.path.insert(0, LIBDIR)
import read as READ
PICK = READ.PICK
T0 = 1_792_000_000
PNG = b"\x89PNG\r\n\x1a\n" + b"p" * 64
PINE, SPRUCE, LINDEN, OAK, TOPIC = "-1001", "-1002", "-1003", "-1004", "-1007.5"
CANARIES = ("СОСНА", "ЕЛЬ", "ЛИПА", "ДУБ", "КОСТЁР", "ТРОПА", "ПЧЕЛА")   # названия чатов: кроме выбранного — только файлом

FAKE_SRC = r"""
import json, os, sys
with open(os.path.join(os.environ["FAKE_REC"], "src.jsonl"), "a") as fh:
    fh.write(json.dumps(sys.argv[1:]) + "\n")
mode = os.environ.get("FAKE_SRC_MODE", "")
CHATS = {"-1001": "Двор СОСНА", "-1002": "Двор ЕЛЬ", "-1003": "Дом ЛИПА большая", "-1004": "Клён ДУБ",
         "-1007.5": "КОСТЁР", "-1007.6": "ТРОПА север", "-1007.7": "ТРОПА юг"}
CHATS.update({"-20%02d" % i: "Рой ПЧЕЛА %d" % i for i in range(12)})
FOLDERS = {"Работа": ["-1001", "-1002", "-1003"], "Пусто": []}
ALIAS = {"@elka": "-1002", "@dub": "-1004"}
row = lambda c: {"id": c, "title": CHATS[c], "kind": "группа", "messages": 3}
sys.stderr.write(" ".join(CHATS.values()))
if sys.argv[1] != "resolve":
    sys.exit(1)
kind, q = sys.argv[sys.argv.index("--kind") + 1], sys.argv[sys.argv.index("--") + 1]
if mode == kind + "75":
    sys.exit(75)
if kind == "folder":
    hits = FOLDERS.get(q)
    out = {"status": "ok", "chats": [row(c) for c in hits]} if hits is not None else {"status": "not_found"}
else:
    if kind == "topic":
        if mode == "notopics":
            sys.exit(2)
        group = next(a[5:] for a in sys.argv if a.startswith("--in="))
        ids = [c for c in CHATS if c.startswith("-1007.")] if group == "Лес" else []
    else:
        ids = [c for c in CHATS if "." not in c or c == q]
    low = q.lower()
    hits = ([c for c in ids if c == ALIAS.get(q, q)] or [c for c in ids if CHATS[c].lower() == low]
            or [c for c in ids if low in CHATS[c].lower()])
    if mode == "swap" and hits:
        hits = ["-1004"]
    rows = [row(c) for c in hits]
    out = ({"status": "not_found"} if not rows else {"status": "ok", "chats": rows} if len(rows) == 1
           else {"status": "ambiguous", "candidates": rows})
print(json.dumps(out, ensure_ascii=False))
"""

FAKE_CLAUDE = r"""
import json, os, sys
mode = lambda p: oct(os.stat(p).st_mode & 0o777)
with open(os.path.join(os.environ["FAKE_REC"], "claude.jsonl"), "a") as fh:
    fh.write(json.dumps({"argv": sys.argv[1:], "cwd": os.getcwd(), "dir": mode("."),
                         "ls": {f: mode(f) for f in sorted(os.listdir("."))}}) + "\n")
print(os.environ.get("FAKE_SHOT", ""))
sys.exit(int(os.environ.get("FAKE_SHOT_RC", "0")))
"""


def script(path, body):
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("#!" + sys.executable + "\n" + body)
    os.chmod(path, 0o755)
    return path


def shot_env(folder, chat, **kw):
    return {"FAKE_SHOT": json.dumps({"folder": folder, "chat": chat}, ensure_ascii=False), **kw}


def read(p):
    if not os.path.exists(p):
        return ""
    with open(p, encoding="utf-8", errors="replace") as fh:
        return fh.read()


def perm(p):
    return stat.S_IMODE(os.lstat(p).st_mode)


class Box:
    def __init__(self):
        self.tmp = tempfile.mkdtemp(prefix="box-")
        self.home = os.path.join(self.tmp, "home")
        self.pantheon = os.path.join(self.home, "ai", "pantheon")
        self.state = os.path.join(self.home, ".local", "state", "pantheon")
        self.rec = os.path.join(self.tmp, "rec")
        self.nlog = os.path.join(self.tmp, "notify.log")
        agents = os.path.join(self.home, ".claude", "agents")
        for d in (os.path.join(self.pantheon, "directions", "demo-dir"), os.path.join(self.pantheon, "inbox"),
                  self.state, self.rec, agents):
            os.makedirs(d)
        src = script(os.path.join(self.tmp, "fake_src"), FAKE_SRC)
        self.claude = script(os.path.join(self.tmp, "fake_claude"), FAKE_CLAUDE)
        with open(os.path.join(agents, "tg-reader.md"), "w", encoding="utf-8") as fh:
            fh.write("---\nname: tg-reader\ndescription: x\nmodel: opus\n---\n\nТы читатель.\n")
        with open(os.path.join(self.state, "config.toml"), "w", encoding="utf-8") as fh:
            fh.write('[read]\nsource = %s\nreader = "tg-reader"\n' % json.dumps(src))
        self.png = self.file("screen.png", PNG)
        self.outs = []

    def file(self, name, data):
        p = os.path.join(self.tmp, name)
        with open(p, "wb") as fh:
            fh.write(data)
        return p

    def cli(self, args, t=T0, extra=None):
        env = {"PATH": "/usr/bin:/bin", "HOME": self.home, "PANTHEON_HOME": self.pantheon, "PANTHEON_STATE": self.state,
               "PANTHEON_NOW": str(t), "PANTHEON_HOST": "mac-a", "PANTHEON_NOTIFY_LOG": self.nlog,
               "PANTHEON_CLAUDE": self.claude, "FAKE_REC": self.rec, "TMPDIR": _ROOT, **(extra or {})}
        r = subprocess.run([PY311, "-I", RUN_PY] + args, env=env, capture_output=True, text=True, timeout=60)
        self.outs.append(r.stdout + r.stderr)
        return r

    def ask(self, *specs, extra=None):
        """Подать заявку. → (процесс, номер или None)."""
        r = self.cli(["read", "request", "--direction", "demo-dir", *specs, "--since", "2026-10-18", "--until",
                      "2026-10-18", "--why", "о чём договорились"], extra=extra)
        m = re.search(r"Заявка read-(\S+):", r.stdout)
        return r, (m.group(1) if m else None)

    def run(self, t=T0 + 10, **extra):
        return self.cli(["read", "run"], t=t, extra=extra)

    def go(self, *specs, **extra):
        """Заявка и первый проход. → (номер, вывод прохода)."""
        r, rid = self.ask(*specs)
        assert rid, r.stderr
        return rid, self.run(**extra).stdout

    def folder(self, rid):
        return os.path.join(self.state, "read", rid)

    def st(self, rid):
        return json.loads(read(os.path.join(self.folder(rid), "state.json")) or "{}")

    def chats(self, rid):
        return [c["id"] for c in json.loads(read(os.path.join(self.folder(rid), "chats.json")) or "[]")]

    def answer(self, t, q, a):
        os.makedirs(os.path.join(self.state, "owner-log"), exist_ok=True)
        with open(os.path.join(self.state, "owner-log", "zeus.md"), "a", encoding="utf-8") as fh:
            fh.write("\n## %s · окно вопросов\nвопрос: %s\nответ: %s\n"
                     % (datetime.fromtimestamp(t).strftime("%Y-%m-%d %H:%M:%S"), q, a))

    def calls(self, name):
        return [json.loads(x) for x in read(os.path.join(self.rec, name + ".jsonl")).splitlines()]

    def events(self):
        return [json.loads(x)["event"] for x in read(os.path.join(self.state, "logs", "read.jsonl")).splitlines()]

    def cards(self, text="какой чат читать"):
        """Статусы карточек Зевса с этим текстом."""
        out = []
        for d, _, files in os.walk(os.path.join(self.pantheon, "inbox")):
            for body in (read(os.path.join(d, f)) for f in files):
                m = re.search(r"^status:\s*\"?(\w+)", body, re.M)
                if m and text in body:
                    out.append(m.group(1))
        return sorted(out)

    def leaks(self, rid=None):
        """Названия чатов там, где их быть не должно: вывод, state.json, журнал, карточки, уведомления, направление."""
        self.cli(["read", "status"])
        texts = self.outs + [read(self.nlog), read(os.path.join(self.state, "logs", "read.jsonl"))]
        if rid:
            texts.append(json.dumps(self.st(rid), ensure_ascii=False))
        for d, _, files in os.walk(self.pantheon):
            texts += [read(os.path.join(d, f)) for f in files]
        return [c for c in CANARIES if any(c in t for t in texts)]


RESULTS = []


def check(name, cond, detail=""):
    print(("ok   " if cond else "FAIL ") + name + ("" if cond else f" — {detail}"))
    RESULTS.append([name, bool(cond)])


# --- «чат Y в Z» ------------------------------------------------------------------------------------------------------

def test_in_folder():
    for args, want in ((("--chat", "ель", "--in", "Работа"), [SPRUCE]), (("--chat", "Двор сосна", "--in", "Работа"), [PINE]),
                       (("--chat", LINDEN, "--in", "Работа"), [LINDEN]), (("--chat", "@elka", "--in", "Работа"), [SPRUCE])):
        b = Box()
        rid, out = b.go(*args)
        check(f"чат в папке: {args[1]} — один id", b.st(rid)["phase"] == "requested" and b.chats(rid) == want, out)
        state = read(os.path.join(b.folder(rid), "state.json"))
        check(f"чат в папке: {args[1]} — остальных чатов папки в заявке нет",
              all(c not in state for c in {PINE, SPRUCE, LINDEN} - set(want)), state)


def test_in_folder_misses():
    b = Box()
    rid, out = b.go("--chat", "@dub", "--in", "Работа")
    st = b.st(rid)
    check("чат есть, но не в этой папке — отказ, а не чужой чат", st["phase"] == "refused"
          and "«@dub» в «Работа» — чата не нашлось" in st["reason"], st)
    b = Box()
    rid, out = b.go("--chat", "@elka", "--in", "Работа", FAKE_SRC_MODE="chat75")
    check("@имя в папке: источник ответил «временно» — заявка ждёт, а не отказ",
          b.st(rid)["phase"] == "resolving" and b.st(rid)["attempts"] == 1 and "временно" in out, out)
    b.run(T0 + 20)
    check("@имя в папке: следующий проход находит чат", b.chats(rid) == [SPRUCE], b.st(rid))


def test_topic():
    b = Box()
    rid, out = b.go("--chat", "Костёр", "--in", "Лес")
    check("тема форума — один id", b.st(rid)["phase"] == "requested" and b.chats(rid) == [TOPIC], (out, b.st(rid)))
    argv = [c for c in b.calls("src") if "topic" in c][0]
    check("тема форума: argv источника", argv[-5:] == ["--kind", "topic", "--in=Лес", "--", "Костёр"], argv)
    b = Box()
    rid, out = b.go("--chat", "Костёр", "--in", "Лес", FAKE_SRC_MODE="notopics")
    st = b.st(rid)
    check("источник тем не знает (код 2) — отказ с этой причиной, а не сбой",
          st["phase"] == "refused" and "искать темы форума источник не умеет" in st["reason"], st)
    b = Box()
    rid, out = b.go("--chat", "тропа", "--in", "Лес")
    st = b.st(rid)
    check("несколько тем — вопрос владельцу", st["phase"] == "choosing" and "подходит несколько: 2." in st["pick_question"],
          st)


def test_usage():
    b = Box()
    for args, why in ((("--in", "Работа", "--chat", "x"), "--in раньше --chat"),
                      (("--folder", "Работа", "--in", "x"), "--in у папки"),
                      (("--chat", "x", "--in", "a", "--in", "b"), "два --in"),
                      (("--chat", "x", "--in", " "), "пустой --in"), (("--chat", "x", "--in", "a>>>"), "метка в --in"),
                      (("--chat-image", b.png, "--chat-image", b.png), "два снимка"), ((), "без указаний")):
        r, rid = b.ask(*args)
        check(f"request: отказ — {why}", r.returncode == 2 and rid is None and r.stderr.strip(), r.stdout + r.stderr)
    check("request: после отказов заявок нет", not os.path.exists(os.path.join(b.state, "read")))


def test_hash_unchanged():
    """Заявки, поданные до обновления: их хеш согласия прежний — «да» на них действует."""
    req = {k: k for k in READ.FIELDS}
    chats = [{"id": "-1", "title": "т", "kind": "группа", "messages": 1}]
    old = json.dumps({"req": req, "chats": [["-1", "т", "группа", 1]]}, ensure_ascii=False, sort_keys=True)
    want = hashlib.sha256(old.encode("utf-8")).hexdigest()[:READ.HASH_LEN]
    check("хеш заявки без снимка — прежний", READ.consent_hash(req, chats) == want)
    check("хеш заявки со снимком — другой",
          READ.consent_hash(dict(req, image={"sha256": "0" * 64, "type": "png"}), chats) != want)


# --- снимок -----------------------------------------------------------------------------------------------------------

def test_shot_flow():
    b = Box()
    r, rid = b.ask("--chat-image", b.png)
    d = b.folder(rid)
    shot = os.path.join(d, "shot", "shot.png")
    check("снимок в папке заявки: 0600, папки 0700", perm(d) == 0o700 and perm(os.path.dirname(shot)) == 0o700
          and perm(shot) == 0o600, r.stdout)
    b.run(**shot_env("Работа", "Дом ЛИПА…"))
    st, calls = b.st(rid), b.calls("claude")
    check("снимок: по названиям с него найден один id", st["phase"] == "requested" and b.chats(rid) == [LINDEN], st)
    check("снимок: читатель запущен один раз", len(calls) == 1, calls)
    c = calls[0]
    check("снимок: рабочая папка читателя — shot/, в ней только снимок",
          os.path.realpath(c["cwd"]) == os.path.realpath(os.path.dirname(shot)) and c["ls"] == {"shot.png": "0o600"}
          and c["dir"] == "0o700", c)
    a = c["argv"]
    check("снимок: читатель без Bash, сети и записи", "--restricted" in a and a[a.index("--tools") + 1] == "Read,Grep,Glob"
          and a[a.index("--agent") + 1] == "tg-reader" and "--no-session-persistence" in a, a)
    check("снимок: поручение — только о снимке, вопроса заявки в нём нет",
          "shot.png" in a[-1] and "договорились" not in " ".join(a), a[-1])
    check("снимок: ответ читателя не остаётся, указание — 0600",
          not os.path.exists(os.path.join(d, "shot.out")) and perm(os.path.join(d, "shot.json")) == 0o600)
    check("снимок: вне файлов заявки — только название найденного чата, и то не в выводе", b.leaks(rid) == ["ЛИПА"]
          and "ЛИПА" not in "".join(b.outs), b.leaks(rid))
    check("снимок: из найденного в state только этот чат", "ЛИПА" in st["question"] and PINE not in json.dumps(st), st)
    b.answer(T0 + 20, st["question"], "Да")
    b.run(T0 + 30)
    ex = [x for x in b.calls("src") if x[0] == "export"]
    check("снимок: после «да» выгружается ровно найденный чат", [x[-1] for x in ex] == [LINDEN], ex)
    b.cli(["read", "cancel", rid], t=T0 + 40)
    check("снимок удаляется вместе с заявкой: cancel", not os.path.exists(d))


def test_shot_expires():
    b = Box()
    rid, _ = b.go("--chat-image", b.png, **shot_env(None, "Клён ДУБ"))
    check("снимок без папки: чат найден по названию", b.chats(rid) == [OAK], b.st(rid))
    b.run(T0 + READ.REQUEST_TTL + 100)
    check("снимок удаляется вместе с заявкой: срок вышел", not os.path.exists(b.folder(rid)))
    b = Box()
    rid, _ = b.go("--chat-image", b.png, **shot_env(None, "Клён ДУБ"))
    b.answer(T0 + 20, b.st(rid)["question"], "Нет")
    b.run(T0 + 30)
    check("снимок удаляется вместе с заявкой: владелец отказал", not os.path.exists(b.folder(rid)))


def test_shot_specs():
    for folder, chat, want, why in (("Все чаты", "Клён ДУБ", [OAK], "подпись — не папка: ищется по названию чата"),
                                    ("Лес", "КОСТЁР", [TOPIC], "тема форума"),
                                    ("Работа", None, [PINE, SPRUCE, LINDEN], "видна только папка")):
        b = Box()
        rid, out = b.go("--chat-image", b.png, **shot_env(folder, chat))
        check(f"снимок: {why}", b.st(rid)["phase"] == "requested" and b.chats(rid) == want, (out, b.st(rid)))
    b = Box()
    rid, _ = b.go("--chat-image", b.png, FAKE_SRC_MODE="notopics", **shot_env("Все чаты", "Клён ДУБ"))
    check("снимок: источник тем не знает — чат всё равно ищется по названию", b.chats(rid) == [OAK], b.st(rid))
    b = Box()
    rid, _ = b.go("--folder", "Работа", "--chat-image", b.png, **shot_env(None, "Клён ДУБ"))
    check("снимок вместе с папкой: чаты обоих указаний", b.chats(rid) == [PINE, SPRUCE, LINDEN, OAK], b.st(rid))
    b = Box()
    rid, _ = b.go("--chat-image", b.png, **shot_env("Работа", "КОСТЁР-2"))
    st = b.st(rid)
    check("снимок: чата не нашлось — отказ без названий", st["phase"] == "refused"
          and "чат со снимка — чата не нашлось" in st["reason"] and b.leaks(rid) == [], (st, b.leaks(rid)))
    b = Box()
    rid, _ = b.go("--chat-image", b.png, **shot_env("Работа", "Двор"))
    st = b.st(rid)
    check("снимок: подходит несколько — вопрос владельцу без названий", st["phase"] == "choosing"
          and "чат со снимка — подходит несколько: 2." in st["pick_question"] and b.leaks(rid) == [], (st, b.leaks(rid)))


def test_shot_unread():
    b = Box()
    rid, out = b.go("--chat-image", b.png, FAKE_SHOT="На снимке чат ДУБ, а ещё СОСНА")
    check("снимок: ответ не по образцу — ещё одна попытка", b.st(rid)["phase"] == "resolving" and "попытка 1" in out, out)
    b.run(T0 + 20, FAKE_SHOT="снова ЕЛЬ")
    st = b.st(rid)
    check("снимок: вторая неудача — отказ с причиной", st["phase"] == "refused" and st["error"] == "shot-unread"
          and "не разобрать" in st["reason"], st)
    b.run(T0 + 30, FAKE_SHOT="x")
    check("снимок: больше двух раз читатель не запускается", len(b.calls("claude")) == 2)
    check("снимок: текст негодного ответа никуда не попал", b.leaks(rid) == [], b.leaks(rid))
    check("снимок: источник о негодном ответе не спрошен", b.calls("src") == [], b.calls("src"))
    b = Box()
    rid, _ = b.go("--chat-image", b.png, **shot_env(None, "Клён ДУБ", FAKE_SHOT_RC="1"))
    check("снимок: читатель упал — его ответ не берётся", b.st(rid)["phase"] == "resolving" and b.chats(rid) == [])
    b.run(T0 + 20, **shot_env(None, "Клён ДУБ"))
    check("снимок: вторая попытка удалась", b.chats(rid) == [OAK], b.st(rid))


def test_shot_tampered():
    b = Box()
    _, rid = b.ask("--chat-image", b.png)
    with open(os.path.join(b.folder(rid), "shot", "shot.png"), "ab") as fh:
        fh.write(b"!")
    out = b.run(**shot_env(None, "Клён ДУБ")).stdout
    check("снимок изменился после заявки — сбой, читатель не запущен", b.st(rid)["phase"] == "failed"
          and b.st(rid)["error"] == "shot-bad" and not b.calls("claude"), out)


def test_shot_bad_files():
    b = Box()
    link = os.path.join(b.tmp, "link.png")
    os.symlink(b.png, link)
    big = b.file("big.png", PNG)
    os.truncate(big, PICK.SHOT_MAX + 1)
    for p, word in ((b.file("notes.png", b"token=1"), "не снимок"), (link, "не читается"), (big, "не читается"),
                    (os.path.join(b.tmp, "none.png"), "не читается"), (b.tmp, "не читается")):
        r, rid = b.ask("--chat-image", p)
        check(f"снимок: {os.path.basename(p)} — отказ «{word}»", r.returncode == 2 and rid is None and word in r.stderr,
              r.stdout + r.stderr)
    check("снимок: после отказов заявок нет", not os.path.exists(os.path.join(b.state, "read")))
    for data, kind in ((b"\xff\xd8\xff\xe0", "jpg"), (b"RIFF\n\0\0\0WEBPVP8", "webp"), (b"RIFF1234WAVE", None)):
        got = PICK.shot_meta(data)
        check(f"снимок: вид по содержимому — {kind}", (got or {}).get("type") == kind, got)


def test_parse_shot():
    def p(x):
        return PICK.parse_shot((x if isinstance(x, str) else json.dumps(x, ensure_ascii=False)).encode("utf-8"))
    for bad, why in (("[]", "список"), ('{"chat": "x"}', "нет folder"), ({"folder": None, "chat": None}, "оба пусты"),
                     ({"folder": None, "chat": "x", "others": ["y"]}, "лишнее поле"),
                     ({"folder": None, "chat": ["x"]}, "chat списком"), ({"folder": None, "chat": "a\nb"}, "две строки"),
                     ({"folder": None, "chat": "x" * 201}, "длинное"), ({"folder": "a", "chat": "<<<TG-1"}, "метка"),
                     ('{"folder": null,\n"chat": "x"}', "JSON не одной строкой"), ("```\n{}\n```", "ограда")):
        check(f"ответ о снимке не принят: {why}", p(bad) is None, p(bad))
    check("ответ о снимке не принят: не UTF-8", PICK.parse_shot(b"\xff\xfe") is None)
    check("ответ о снимке: чат в папке", p({"folder": "П", "chat": "Ч..."})
          == {"kind": "chat", "q": "Ч", "in": "П", "shot": True}, p({"folder": "П", "chat": "Ч..."}))


# --- очередь окна роли ------------------------------------------------------------------------------------------------

def window(b):
    cache = os.path.join(b.home, "Library", "Caches", "pantheon-sandbox", "demo-window")
    os.makedirs(os.path.join(cache, "tmp"), exist_ok=True)
    return {"PANTHEON_TMP": os.path.join(cache, "tmp")}, os.path.join(cache, "read")


def win_ask(b, env):
    os.chmod(b.state, 0o500)   # как песочница окна: запись в STATE закрыта
    try:
        return b.ask("--chat-image", b.png, extra=env)[1]
    finally:
        os.chmod(b.state, 0o700)


def test_queue():
    b = Box()
    env, q = window(b)
    rid = win_ask(b, env)
    check("окно: заявка и снимок в очереди, 0600", sorted(os.listdir(q)) == [f"{rid}.req.json", f"{rid}.shot"]
          and all(perm(os.path.join(q, x)) == 0o600 for x in os.listdir(q)), os.listdir(q))
    out = b.run(**shot_env(None, "Клён ДУБ")).stdout
    check("окно: проход забрал заявку со снимком, очередь пуста", os.listdir(q) == [] and b.chats(rid) == [OAK]
          and perm(os.path.join(b.folder(rid), "shot", "shot.png")) == 0o600, out)
    rid = win_ask(b, env)
    c = b.cli(["read", "cancel", rid], extra=env)
    check("окно: cancel убирает и снимок", c.returncode == 0 and os.listdir(q) == [], c.stderr)


def test_queue_bad_shot():
    def swap(b, p):
        with open(p, "wb") as fh:
            fh.write(PNG + b"other")

    def link(b, p):
        os.remove(p)
        os.symlink(b.png, p)   # тот же снимок, но по ссылке: проход ходит вне песочницы окна

    def hard(b, p):
        os.remove(p)
        os.link(b.png, p)

    for why, spoil in (("другой файл", swap), ("ссылка", link), ("жёсткая ссылка", hard), ("снимка нет", lambda b, p: os.remove(p))):
        b = Box()
        env, q = window(b)
        rid = win_ask(b, env)
        spoil(b, os.path.join(q, f"{rid}.shot"))
        b.run(**shot_env(None, "Клён ДУБ"))
        check(f"окно, {why}: заявки нет, очередь пуста, запись в журнале", not os.path.exists(b.folder(rid))
              and os.listdir(q) == [] and b.events() == ["queue-bad-shot"], (os.listdir(q), b.events()))
        check(f"окно, {why}: файл по ссылке цел", read(b.png) != "")


def test_queue_orphan():
    b = Box()
    _, q = window(b)
    os.makedirs(q)
    old, new = (os.path.join(q, f"20261015-1200-0a0{i}.shot") for i in (1, 2))
    for p, age in ((old, READ.QUEUE_TMP_TTL + 60), (new, 0)):
        with open(p, "wb") as fh:
            fh.write(PNG)
        os.utime(p, (time.time() - age,) * 2)
    b.run()
    check("окно: брошенный снимок удаляется по сроку, свежий ждёт свою заявку",
          os.listdir(q) == [os.path.basename(new)] and b.events() == ["queue-bad-shot"], (os.listdir(q), b.events()))


# --- выбор из нескольких ----------------------------------------------------------------------------------------------

def test_pick():
    b = Box()
    rid, out = b.go("--chat", "двор", "--in", "Работа")
    st = b.st(rid)
    q = st["pick_question"]
    check("несколько: этап choosing и вопрос с числом", st["phase"] == "choosing" and "от 1 до 2" in q
          and q.startswith(f"[read-{rid}-chat] ") and "подходит несколько чатов (2)" in out, (st, out))
    cards = "".join(read(os.path.join(d, f)) for d, _, fs in os.walk(os.path.join(b.pantheon, "inbox")) for f in fs)
    check("несколько: вопрос дословно в карточке Зевса", b.cards() == ["waiting"] and q in cards, cards)
    check("несколько: ни названий, ни id вне файлов заявки", b.leaks(rid) == [] and PINE not in cards
          and PINE not in "".join(b.outs), (b.leaks(rid), cards))
    c = os.path.join(b.folder(rid), "candidates.md")
    check("несколько: названия с номерами — в файле 0600", perm(c) == 0o600 and f"1. {PINE} «Двор СОСНА»" in read(c)
          and f"2. {SPRUCE} «Двор ЕЛЬ»" in read(c), read(c))
    check("несколько: без ответа заявка ждёт", "ждёт, какой чат" in b.run(T0 + 15).stdout and b.cards() == ["waiting"])
    b.answer(T0 + 20, q, "2")
    b.run(T0 + 30)
    st = b.st(rid)
    check("выбор: чат под номером, дальше обычный вопрос о согласии", st["phase"] == "requested"
          and b.chats(rid) == [SPRUCE] and st["question"].startswith(f"[read-{rid}] "), st)
    check("выбор: карточка вопроса закрыта, список удалён", b.cards() == ["done"] and not os.path.exists(c)
          and not os.path.exists(os.path.join(b.folder(rid), "pick.json")), b.cards())
    check("выбор: номер — ещё не согласие на выгрузку", not [x for x in b.calls("src") if x[0] == "export"])
    check("выбор: вне файлов заявки — только название выбранного чата", b.leaks(rid) == ["ЕЛЬ"], b.leaks(rid))


def test_pick_none():
    b = Box()
    rid, _ = b.go("--chat", "двор")
    b.answer(T0 + 20, b.st(rid)["pick_question"], "Ни один")
    b.run(T0 + 30)
    st = b.st(rid)
    check("«ни один» — отказ с причиной, карточка закрыта", st["phase"] == "refused" and st["error"] == "not-chosen"
          and b.cards() == ["done"], (st, b.cards()))


def test_pick_answers():
    """Какие ответы не выбирают чат: до вопроса, на другой список, номер вне списка, непонятный."""
    b = Box()
    rid, _ = b.go("--chat", "двор")
    short = f"[read-{rid}-chat] Какой чат?"
    for t, q, a, why in ((T0 + 5, short, "1", "ответ до вопроса"), (T0 + 20, short + " хеш aaaaaaaaaaaa", "1", "другой хеш"),
                         (T0 + 21, short, "3", "номер вне списка"), (T0 + 22, short, "0", "ноль"),
                         (T0 + 23, short, "Да", "«да» без номера"), (T0 + 24, f"[read-{rid}] Какой чат?", "1", "вопрос о другом")):
        b.answer(t, q, a)
        b.run(T0 + 30)
        check(f"выбор не засчитан: {why}", b.st(rid)["phase"] == "choosing", b.st(rid))
    b.answer(T0 + 40, short, "1")
    b.answer(T0 + 41, short, "б — 2")
    b.run(T0 + 50)
    check("вопрос своими словами без хеша; действует последний ответ", b.chats(rid) == [SPRUCE], b.st(rid))


def test_parse_pick():
    for a, want in (("2", 2), ("№ 2", 2), ("чат 2.", 2), ("(б) 2", 2), ("Ни один", 0), ("в — ни один", 0), ("нет", 0),
                    ("1 и 2", None), ("12", None), ("", None), ("первый", None)):
        check(f"ответ о чате: {a!r} → {want}", PICK.parse_pick(a, 3) == want, PICK.parse_pick(a, 3))


def test_pick_twice():
    b = Box()
    rid, _ = b.go("--chat", "двор", "--chat", "рой")
    b.answer(T0 + 20, f"[read-{rid}-chat] Какой чат?", "1")
    b.run(T0 + 30)
    st = b.st(rid)
    check("два указания: второй вопрос — после первого ответа, показаны первые 10", st["phase"] == "choosing"
          and "показаны первые 10" in st["pick_question"] and b.cards() == ["done", "waiting"], (st, b.cards()))
    check("два указания: ответ на первый вопрос второй не решает",
          "ждёт, какой чат" in b.run(T0 + 35).stdout and b.st(rid)["phase"] == "choosing")
    b.answer(T0 + 40, st["pick_question"], "3")
    b.run(T0 + 50)
    check("два указания: в заявке оба выбранных чата", b.chats(rid) == [PINE, "-2002"], b.st(rid))


def test_pick_with_problem():
    b = Box()
    rid, _ = b.go("--chat", "двор", "--chat", "@nobody")
    st = b.st(rid)
    check("другое указание не нашлось — отказ сразу, выбора не спрашивают", st["phase"] == "refused" and b.cards() == []
          and "подходит несколько (2)" in st["reason"] and "«@nobody» — чата не нашлось" in st["reason"], st)


def test_pick_failures():
    b = Box()
    rid, _ = b.go("--chat", "двор")
    b.answer(T0 + 20, b.st(rid)["pick_question"], "2")
    b.run(T0 + 30, FAKE_SRC_MODE="swap")
    st = b.st(rid)
    check("источник вернул не тот id, что выбран, — сбой, вопроса о согласии нет", st["phase"] == "failed"
          and st["error"] == "resolve-bad" and "question" not in st, st)
    b = Box()
    rid, _ = b.go("--chat", "двор")
    p = os.path.join(b.folder(rid), "pick.json")
    data = json.loads(read(p))
    data["cands"].reverse()
    with open(p, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False)
    b.answer(T0 + 20, b.st(rid)["pick_question"], "2")
    b.run(T0 + 30)
    check("список на выбор изменился — сбой, карточка закрыта", b.st(rid)["phase"] == "failed"
          and b.st(rid)["error"] == "pick-bad" and b.cards() == ["done"], (b.st(rid), b.cards()))


def test_pick_closed():
    b = Box()
    rid, _ = b.go("--chat", "двор")
    b.cli(["read", "cancel", rid], t=T0 + 20)
    check("cancel закрывает вопрос о чате", b.cards() == ["done"] and not os.path.exists(b.folder(rid)), b.cards())
    b = Box()
    rid, _ = b.go("--chat", "двор")
    b.run(T0 + READ.REQUEST_TTL + 100)
    check("срок заявки вышел — вопрос закрыт", b.cards() == ["done"] and not os.path.exists(b.folder(rid)), b.cards())


if __name__ == "__main__":
    sys.path.append(os.path.join(os.path.dirname(os.path.dirname(HERE)), "guard", "tests"))
    from _par import run_cases  # случаи параллельно, каждый в своём fork (metis-0544)
    run_cases([(k, v) for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)
               and (len(sys.argv) == 1 or k in sys.argv[1:])], RESULTS, lambda name, err: RESULTS.append([name, False]))
    good = sum(ok for _, ok in RESULTS)
    for name, ok in RESULTS:
        if not ok:
            print("ПРОВАЛ:", name)
    print(f"{good}/{len(RESULTS)} прошли")
    sys.stdout.flush()
    os._exit(0 if RESULTS and good == len(RESULTS) else 1)
