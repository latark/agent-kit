#!/usr/bin/env python3
"""pantheon check ловит задачу без карточки и карточку без задачи (metis-0579): тик (--quiet) пишет тревогу один раз
на находку, руками — предупреждения.

Запуск: python3 -I plugins/pantheon/tests/test_cardcheck.py  (код выхода 0 — все прошли)
Всё во временных папках: HOME, PANTHEON_HOME, PANTHEON_STATE, PANTHEON_VIEW подменены; задачи заводит `pantheon task new`.
"""
import atexit
import contextlib
import io
import os
import shutil
import subprocess
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _py311 import PY311, mkroot  # noqa: E402

ROOT = os.path.realpath(mkroot("cardcheck-"))
atexit.register(shutil.rmtree, ROOT, True)
RUN_PY = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lib", "run.py")
T0 = 1_792_000_000  # 2026-10-15
OLD = T0 - 7200
DIR = "alpha-pantheon"
PHRASE = "доска и задачи расходятся"
results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"  [{detail}]"))


class Stand:
    def __init__(self, name, board=True):
        self.tmp = os.path.join(ROOT, name)
        self.home, self.state, view = (os.path.join(self.tmp, x) for x in ("pantheon", "state", "view"))
        self.tasks = os.path.join(self.home, "directions", DIR, "tasks")
        self.board = os.path.join(view, "Доска")
        os.makedirs(self.tasks)
        os.makedirs(self.board if board else view)
        self.write(os.path.join(self.home, "schedule.toml"), 'primary_host = "mac-a"\n')
        self.env = {"PATH": os.environ["PATH"], "HOME": self.tmp, "PANTHEON_HOME": self.home,
                    "PANTHEON_STATE": self.state, "PANTHEON_VIEW": view, "PANTHEON_HOST": "mac-a",
                    "PANTHEON_DRYRUN": "1", "PANTHEON_ALERTS_IN_DRYRUN": "1", "PANTHEON_NO_NOTIFY": "1",
                    "PANTHEON_FAKE_IDLE": "0", "TZ": "Europe/Moscow"}
        self.last = None

    def run(self, *args, t=T0):
        r = subprocess.run([PY311, "-I", RUN_PY, *args], env=dict(self.env, PANTHEON_NOW=str(t)),
                           capture_output=True, text=True, timeout=300)
        self.last = r
        return r

    def write(self, path, text, mtime=OLD):
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.utime(path, (mtime, mtime))

    def task(self, title, mtime=OLD):
        """Задача через CLI → (id, путь); mtime — от него считается «свежий файл»."""
        r = self.run("task", "new", "--text", "тест", "--direction", DIR, "--title", title, "--next", "сделать")
        tid = r.stdout.split()[0]
        path = os.path.join(self.tasks, next(n for n in os.listdir(self.tasks) if n.startswith(tid)))
        os.utime(path, (mtime, mtime))
        if os.path.isdir(self.board):
            for n in os.listdir(self.board):  # карточку, если её нарисовал CLI, убираем: тест сам решает, есть ли она
                if n.startswith(tid):
                    os.remove(os.path.join(self.board, n))
        return tid, path

    def card(self, cid, name=None, mtime=OLD):
        path = os.path.join(self.board, (name or cid) + ".md")
        self.write(path, f"---\nid: {cid}\n---\n", mtime)
        return path

    def alerts(self):
        try:
            with open(os.path.join(self.home, "alerts.md"), encoding="utf-8") as fh:
                return [line for line in fh if PHRASE in line]
        except FileNotFoundError:
            return []

    def quiet(self, t=T0):
        self.run("check", "--quiet", t=t)
        return self.alerts()

    def out(self):
        return self.last.stdout + self.last.stderr


# задача без карточки: одна тревога, повтор молчит, исчезла и вернулась — снова
s = Stand("nocard")
tid, path = s.task("Без карточки")
a = s.quiet()
check("задача без карточки: тревога с id", len(a) == 1 and f"{tid} — файл есть, карточки нет" in a[0], (a, s.out()))
a = s.quiet(T0 + 300)
check("следующий проход: повтора нет", len(a) == 1 and "Traceback" not in s.out(), (a, s.out()))
card = s.card(tid)
a = s.quiet(T0 + 600)
check("карточка есть: новой тревоги нет", len(a) == 1, a)
os.remove(card)
a = s.quiet(T0 + 900)
check("карточка пропала снова: тревога повторяется", len(a) == 2, a)

# руками — предупреждение, тревоги нет
s = Stand("manual")
tid, path = s.task("Руками")
r = s.run("check")
check("check руками: предупреждение в выводе", f"внимание · доска: {tid} — файл есть, карточки нет" in r.stdout, s.out())
check("check руками: тревоги нет", not s.alerts(), s.alerts())

# свежий файл и свежая карточка: доска ещё не прошла
s = Stand("fresh")
s.task("Свежая", mtime=T0 - 60)
s.card("alpha-0077", mtime=T0 - 60)
a = s.quiet()
check("моложе часа — молчит", not a and "Traceback" not in s.out(), (a, s.out()))

# давно закрытая задача без карточки — норма
s = Stand("done")
tid, path = s.task("Закрытая")
with open(path, encoding="utf-8") as fh:
    text = fh.read()
lines = ["status: done" if x.startswith("status: ") else "updated: 2026-09-01" if x.startswith("updated: ") else x
         for x in text.split("\n")]
s.write(path, "\n".join(lines))
a = s.quiet()
check("закрытая больше 7 суток назад — молчит", not a and "Traceback" not in s.out(), (a, s.out()))

# карточка без файла, файл без шапки, дубль id; карточки без id и сводка — не в счёт
s = Stand("other")
tid, path = s.task("Дубль")
s.card(tid)
with open(path, encoding="utf-8") as fh:
    s.write(os.path.join(s.tasks, "zzz-copy.md"), fh.read())
s.write(os.path.join(s.tasks, "alpha-0009.md"), "текст без шапки\n")
s.card("alpha-0009")  # битый файл — тоже файл: карточка не «без файла»
s.card("alpha-0077", name="Сирота")
s.write(os.path.join(s.tasks, "alpha-0010.md"), "---\nстрока без ключа\n")  # шапка не читается
s.card("alpha-0010")
s.write(os.path.join(s.board, "Новая.md"), "просто текст\n")
s.card("alpha-0088", name="Сводка")
s.quiet()
a = s.quiet(T0 + 300)  # «без файла» называется со второго прохода, остальные — с первого
text = " ".join(a) if len(a) == 2 else ""
check("карточка без файла", "карточка «Сирота» — файла задачи alpha-0077 нет" in text, a)
check("файл без шапки", "alpha-0009.md — файл без шапки" in text, a)
check("второй файл с тем же id", f"тот же id {tid}" in text, a)
check("новая карточка и сводка — не находки",
      bool(text) and "alpha-0088" not in text and "Новая" not in text and "файла задачи alpha-0009" not in text
      and "файла задачи alpha-0010" not in text, a)

# больше 12 находок: остальные — следующим проходом
s = Stand("many")
for i in range(13):
    s.card("alpha-%04d" % (100 + i))
a = s.quiet()
check("первый проход: карточки без файла ждут", not a and "Traceback" not in s.out(), (a, s.out()))
a = s.quiet(T0 + 300)
check("названы 12, остаток посчитан", len(a) == 1 and a[0].count("файла задачи") == 12 and "и ещё 1" in a[0], a)
a = s.quiet(T0 + 600)
check("остаток — следующим проходом", len(a) == 2 and a[1].count("файла задачи") == 1, a)
a = s.quiet(T0 + 900)
check("всё названо — молчит", len(a) == 2, a)

# карточка без файла мигнула (видна один проход) — тревоги нет; два прохода подряд — есть
s = Stand("blink")
card = s.card("alpha-0077")
a = s.quiet()
check("один проход: тревоги нет", not a and "Traceback" not in s.out(), (a, s.out()))
os.remove(card)
s.quiet(T0 + 300)
s.card("alpha-0077")
a = s.quiet(T0 + 600)
check("проходы не подряд: тревоги нет", not a and "Traceback" not in s.out(), (a, s.out()))
a = s.quiet(T0 + 900)
check("два прохода подряд: тревога", len(a) == 1 and "файла задачи alpha-0077 нет" in a[0], (a, s.out()))

# id списком в шапке задачи и карточки — check не падает, остальные находки названы
s = Stand("listid")
s.write(os.path.join(s.tasks, "alpha-0009.md"), "---\ntype: task\nid: [x]\n---\n")
s.write(os.path.join(s.board, "Список.md"), "---\nid: [y]\n---\n")
s.write(os.path.join(s.tasks, "alpha-0010.md"), "текст без шапки\n")
a = s.quiet()
check("id списком: check не падает, сверка идёт дальше",
      "Traceback" not in s.out() and len(a) == 1 and "alpha-0010.md — файл без шапки" in a[0], (a, s.out()))

# доски нет — молча
s = Stand("noboard", board=False)
s.write(os.path.join(s.tasks, "alpha-0009.md"), "текст без шапки\n")
a = s.quiet()
check("папки «Доска» нет — тревоги нет", not a and "Traceback" not in s.out(), (a, s.out()))

# копия: доску рисует главный Mac — молча
s = Stand("copy")
s.card("alpha-0077")
s.env["PANTHEON_HOST"] = "mac-b"
a = s.quiet()
check("не главный Mac — тревоги нет", not a and "Traceback" not in s.out(), (a, s.out()))

# память о названных не записать — предупреждение вместо тревоги на каждом проходе
s = Stand("nostate")
# файл без шапки называется с первого прохода: без return после сбоя записи тревога ушла бы
s.write(os.path.join(s.tasks, "alpha-0009.md"), "текст без шапки\n")
os.makedirs(os.path.join(s.state, "cardcheck.json"))
a = s.quiet()
check("cardcheck.json не записать: тревоги нет, причина в выводе", not a and "cardcheck.json не записан" in s.out(),
      (a, s.out()))

# пробный прогон без тревог не запоминает названное
s = Stand("dry")
s.write(os.path.join(s.tasks, "alpha-0009.md"), "текст без шапки\n")
del s.env["PANTHEON_ALERTS_IN_DRYRUN"]
s.run("check", "--quiet")
check("пробный прогон: cardcheck.json не пишется",
      PHRASE in s.last.stdout and not os.path.exists(os.path.join(s.state, "cardcheck.json")), s.out())


# расписание не читается — причина в выводе, check идёт дальше
def broken_schedule():
    raise ValueError("битый toml")


sys.path.insert(0, os.path.dirname(RUN_PY))
import cardcheck  # noqa: E402 — из lib, путь добавлен строкой выше

cardcheck.P = types.SimpleNamespace(load_schedule=broken_schedule)
err = io.StringIO()
with contextlib.redirect_stderr(err):
    cardcheck.cards_check(None, True)
check("битый schedule.toml: сверка пропущена с причиной", "сверка карточек пропущена" in err.getvalue(), err.getvalue())

print(f"{sum(results)}/{len(results)} прошли")
sys.exit(0 if all(results) else 1)
