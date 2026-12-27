"""Сценарий формы из мастерской: `pantheon browser submit --script ПУТЬ --task ID` (metis-1211, вариант А metis-1038).

Мастерская (daedalus-*) браузера не имеет (cdp-role), а многошаговая форма по одному действию долгая. Она кладёт
сценарий — JSON с шагами — в папку своей задачи, а Харон запускает его целиком. Почему шаги, а не программа: программа с
паролем демона обошла бы запреты оплаты, капчи, входа и пароля. Шаг — та же заявка, что `pantheon browser open|type|
click|submit`, и проходит те же проверки (execute, act): новых прав сценарий не даёт, согласие на каждую отправку и
поручения остаются.

Файл: <мастерская>/<задача>/…/<имя>.json, до 32 КБ, без ссылок в пути, имена — латиница, цифры, «_», «-»:
  {"site": "example.com", "steps": [["open", "https://example.com/form"], ["type", "#name", "текст"],
                                    ["click", "#agree"], ["submit", "#send"]]}
Первый шаг — open; все адреса и действия — только на site (`only_site` в act). Закрытый, платёжный и важный сайт — отказ.

Согласие — на каждый запуск: Touch ID или «да» окном вопросов на вопрос с сайтом, SHA-256 файла и кодом. Код
одноразовый (запись script-<код> в asks). Файл читается один раз, и хеш считается по тем же байтам, что выполняются:
правка файла после «да» — новый вопрос. Команда — ключ у submit, а не новое слово: guard открывает submit только charon.

Сбой или отказ шага останавливает сценарий: итог называет номер шага и сколько сделано; повтор идёт с начала и с новым
согласием. Модуль грузит lib/browser.py (bind — его глобальные имена), как captcha.py.

Скрипт — `pantheon browser script ПУТЬ.py --task ID` (решение владельца 28.12 «Нужны и скрипты»): программа Python, когда
шаги зависят от страницы. Файл и согласие — как у сценария, в первых строках `# site: example.com`. Скрипт получает
только объект page: open(адрес), read() → текст страницы, click(селектор), type(селектор, текст), submit(селектор);
print идёт в итог. Каждый вызов — строка JSON проходу, и проход выполняет её как шаг сценария, с теми же проверками.
Сам скрипт — отдельный процесс под sandbox-exec (PROFILE): ни сети, ни файлов владельца, ни записи, ни дочерних
процессов, пустая среда; пароля и порта демона у него нет. Исполняются байты, хеш которых назван в вопросе: они идут
процессу через stdin, файл второй раз не читается. Отказ или сбой шага останавливает скрипт — перехватить его нельзя.
Скрипт читает страницу, поэтому его print, текст исключения, селекторы и адреса — данные, как сама страница. В причине
отказа (она идёт в журнал и к модели) — только номер и вид шага, строка и имя типа исключения; остальное — в data
отказа, то есть в text итога, который show печатает в метках данных.
"""
import hashlib
import json
import os
import re
import secrets
import stat
import subprocess
import sys
import threading
import time

FILE_MAX = 32 * 1024
STEPS_MAX = 60
RUN_MAX = 240                     # с на весь сценарий: проход один на все окна, их нажатия ждут не дольше REQ_TTL (300)
STEP_FIELDS = {"open": ("url",), "click": ("selector",), "type": ("selector", "text"), "submit": ("selector",)}
STEP_WORDS = {"open": "открыть", "click": "нажатия", "type": "ввод", "submit": "отправка форм"}
# точки в именах папок нельзя: «mail.ru/x.json» в вопросе сошло бы за сайт, и «да» открыло бы его чтение (question_hosts)
PATH_RE = re.compile(r"[A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+)+\.(json|py)")
PY_FIELDS = {**STEP_FIELDS, "read": ()}
SITE_LINE = re.compile(r"^#\s*site:\s*(\S+)\s*$", re.M)
LINE_MAX = 64 * 1024              # одна строка от скрипта
LAST_WAIT = 5                     # с скрипту на конец после последнего шага, даже если RUN_MAX вышел
SANDBOX = "/usr/bin/sandbox-exec"
# читать — только сам Python и системные библиотеки; сеть, запись, fork, mach и остальное закрывает deny default.
# kern.proc* и process-info* — аргументы и среда чужих процессов (KERN_PROCARGS2: там бывают токены), как в lint_edit.py
PROFILE = """(version 1)
(deny default)
(allow process-exec (subpath (param "PY")))
(allow file-read* (subpath (param "PY")) (subpath "/usr/lib") (subpath "/System/Library")
  (subpath "/System/Volumes/Preboot/Cryptexes") (literal "/") (literal "/dev/null") (literal "/dev/urandom"))
(allow file-read-metadata (path-ancestors (param "PY")))
(allow sysctl-read)
(deny sysctl-read (sysctl-name-regex #"^kern\\.proc"))
(deny process-info*)
(allow process-info-pidinfo (target self))
"""
TYPE_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,39}")   # имя типа исключения в причине
PRELUDE = r"""
import io, json, sys
def _start():
    src, send, recv = json.loads(sys.stdin.buffer.readline()), sys.stdout.buffer, sys.stdin.buffer
    said = sys.stdout = io.StringIO()
    def call(*step):
        send.write(json.dumps(step).encode() + b"\n")
        send.flush()
        return json.loads(recv.readline())
    class Page:
        def open(self, url): call("open", url)
        def read(self): return call("read")
        def click(self, selector): call("click", selector)
        def type(self, selector, text): call("type", selector, text)
        def submit(self, selector): call("submit", selector)
    end, line, kind = "done", 0, ""
    try:
        exec(compile(src, "script", "exec"), {"__name__": "__main__", "page": Page()})
    except SystemExit as e:
        if e.code:
            end, kind = "fail", "SystemExit"
            print(e.code)
    except BaseException as e:
        end, kind, tb, line = "fail", type(e).__name__, e.__traceback__, getattr(e, "lineno", 0)
        while tb:
            line, tb = tb.tb_lineno if tb.tb_frame.f_code.co_filename == "script" else line, tb.tb_next
        print(f"{kind}: {e}"[:500])
    send.write(json.dumps([end, said.getvalue()[-5000:], line, kind]).encode() + b"\n")
    send.flush()
_start()
"""
B = {}


def bind(browser_globals):
    global B
    B = browser_globals


def read(path, ext="json"):
    """Путь из заявки → (путь от мастерской, байты). Ссылка, чужая папка, не файл, больше предела — Refuse."""
    root = os.path.realpath(B["P"].workshop_root())
    full = os.path.normpath(os.path.join(root, os.path.expanduser(path)))
    rel = os.path.relpath(full, root)
    m = PATH_RE.fullmatch(rel)
    if not m or m[1] != ext:
        raise B["Refuse"](f"сценарий — {root}/<задача>/<имя>.{ext}, имена из латиницы, цифр, «_» и «-»; {path[:200]} — нет")
    if os.path.realpath(full) != full:
        raise B["Refuse"](f"сценарий {rel}: в пути ссылка — не запускаю")
    try:
        fd = os.open(full, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as fh:
            regular = stat.S_ISREG(os.fstat(fd).st_mode)
            data = fh.read(FILE_MAX + 1) if regular else b""
    except OSError as e:
        raise B["Refuse"](f"сценарий {rel} не читается: {e.strerror}")
    if not regular or len(data) > FILE_MAX:
        raise B["Refuse"](f"сценарий {rel}: нужен обычный файл до {FILE_MAX // 1024} КБ")
    return rel, data


def parse(data, req):
    """Байты сценария → (сайт, заявки шагов). Всё проверяется до вопроса владельцу."""
    refuse = B["Refuse"]
    try:
        doc = json.loads(data.decode("utf-8"))
    except (ValueError, RecursionError):
        raise refuse("сценарий: не JSON в UTF-8")
    if not isinstance(doc, dict) or set(doc) != {"site", "steps"} or not isinstance(doc["site"], str):
        raise refuse('сценарий: нужны ровно "site" и "steps"')
    site = open_site(doc["site"])
    steps = doc["steps"]
    if not isinstance(steps, list) or not 0 < len(steps) <= STEPS_MAX:
        raise refuse(f"сценарий: шагов — от 1 до {STEPS_MAX}")
    out = [step_req(step, n, req, site) for n, step in enumerate(steps, 1)]
    if out[0]["op"] != "open":
        raise refuse("сценарий: первый шаг — open, иначе неизвестно, на какой странице он идёт")
    return site, out


def open_site(name):
    """Сайт сценария или скрипта → site_word; закрытый, платёжный и важный — Refuse."""
    host = B["url_host"](f"https://{name.strip().lower()}/")
    site = B["site_word"](host)
    if (B["closed"](host) or B["_host_hit"](f"https://{host}/", B["PAY_HOSTS"], B["PAY_HOST_PREFIX"])
            or B["_host_hit"](f"https://{host}/", B["IMPORTANT_HOSTS"], B["IMPORTANT_HOST_PREFIX"])):
        raise B["Refuse"](f"сценарий на {site}: сайт закрыт (почта, банк, оплата, вход, госкабинет или closed в reads.toml) — "
                          "только владелец сам")
    return site


def step_req(step, n, req, site, known=STEP_FIELDS):
    """Шаг [действие, поля…] → заявка на сайт site; известны только действия known."""
    op = step[0] if isinstance(step, list) and step and isinstance(step[0], str) else None
    fields = known.get(op)
    if fields is None or len(step) != len(fields) + 1 or not all(isinstance(x, str) for x in step):
        raise B["Refuse"](f"сценарий, шаг {n}: ждём [\"open\", адрес], [\"type\", селектор, текст], [\"click\", селектор] "
                          "или [\"submit\", селектор]")
    one = {"v": 1, "op": op, "browser": req["browser"], "task": req["task"], "only_site": site,
           **dict(zip(fields, step[1:]))}
    if op == "read":
        one["here"] = True
    B["check_req"](one)
    if op == "open" and not B["listed"](B["url_host"](one["url"]), (site,)):
        raise B["Refuse"](f"сценарий, шаг {n}: адрес не на {site}")
    return one


def question(rec):
    return (f"[{rec['task']}] Запустить {rec.get('word', 'сценарий')} {rec['path']} на {rec['site']}? Шаги: {rec['summary']}. "
            f"SHA-256 {rec['digest'][:16]}. Код {rec['code']}. Отправка каждой формы — отдельное согласие")


def consent(req, win, rel, digest, site, summary, word="сценарий"):
    """Согласие на этот запуск → как получено. Иначе Refuse или Blocked с вопросом."""
    P, task, now = B["P"], req["task"], B["P"].now()
    B["_prune"]("asks", 2 * B["ASK_TTL"])
    mine = [(n, r) for n, r in B["_load_all"]("asks") if r.get("kind") == "script" and r.get("task") == task
            and r.get("path") == rel and not r.get("used") and now - r["issued"] < B["ASK_TTL"]]
    stale = False
    for name, rec in mine:
        t = B["owner_yes"](task, lambda q, w=question(rec): B["same_question"](q, w))  # noqa: B008 — вопрос этой записи
        if t is None or t + 1 < rec["issued"]:
            continue
        if rec["digest"] != digest or rec["site"] != site or rec["browser"] != req["browser"]:
            stale = True
            continue
        rec["used"] = now             # одно «да» — один запуск; до первого шага
        B["_save"]("asks", name, rec)
        return f"«да» владельца {P.stamp(t)}"
    rc, why = B["touch"](f"Харон ({win or 'ваша сессия'}), задача {task}: запустить {word} {rel[:120]} на {site}. "
                         f"Шаги: {summary}. SHA-256 {digest[:16]}")
    if rc == 0:
        return "Touch ID"
    if rc == 1:
        raise B["Refuse"](f"{why} — {word} не запущен; не повторяй без нового слова владельца")
    rec = next((r for _, r in mine if (r["digest"], r["site"], r["browser"]) == (digest, site, req["browser"])), None)
    if rec is None:
        rec = {"kind": "script", "code": secrets.token_hex(3), "task": task, "path": rel, "digest": digest, "site": site,
               "browser": req["browser"], "window": win, "summary": summary, "word": word, "issued": now, "used": None}
        B["_save"]("asks", f"script-{rec['code']}.json", rec)
    yes, no = "Да — запустить", "Нет"
    raise B["Blocked"]((f"{word} изменился после вопроса — прежнее «да» не действует. " if stale else "")
                       + f"согласия нет ({why}). Попроси Зевса спросить окном вопросов: «{question(rec)}» с вариантами "
                         f"«{yes}» / «{no}»; после «да» повтори ту же команду, файл не меняй",
                       {"task": task, "question": question(rec), "why": f"{word} {rel} на {site}", "yes": yes, "no": no})


def run(req, win, domains):
    """Заявка submit или script с полем script → (state, text, why)."""
    if req["op"] == "script":
        return run_py(req, win, domains)
    rel, data = read(req["script"])
    site, steps = parse(data, req)
    summary = ", ".join(f"{word} {k}" for op, word in STEP_WORDS.items() if (k := sum(s["op"] == op for s in steps)))
    how = consent(req, win, rel, hashlib.sha256(data).hexdigest(), site, summary)
    end, lines = time.monotonic() + RUN_MAX, []
    for n, step in enumerate(steps, 1):
        at = f"сценарий {rel}, шаг {n} из {len(steps)} ({step['op']}; сделано {n - 1})"
        lines.append(f"{n}. {do_step(step, at, end, win, domains)}")
    return "done", f"сценарий {rel} на {site} выполнен по {how}:\n" + "\n".join(lines), ""


def do_step(step, at, end, win, domains):
    """Один шаг → его текст; отказ и сбой — с приставкой at."""
    try:
        if time.monotonic() > end:
            raise B["Fail"](f"дольше {RUN_MAX} с")
        _, text, _ = B["execute"](step, win, domains)
        if isinstance(text, B["Unsent"]):   # дальше нельзя: следующие шаги ушли бы с неотправленной формы
            raise with_data(B["Fail"]("страница не изменилась — отправка, похоже, не прошла"), text)
        return text
    except B["Blocked"] as e:
        raise B["Blocked"](f"{at}: {e}", e.card)
    except (B["Refuse"], B["Fail"]) as e:
        raise with_data(type(e)(f"{at}: {e}"), e.data)


# --- скрипт Python ------------------------------------------------------------------------------------------------

def with_data(e, text):
    """Исключение e со словами страницы или скрипта: они идут в text итога. Метку конца данных слова не подделают."""
    e.data = clean(text)
    return e


def clean(text):
    """Слова скрипта для итога: без суррогатов (итог не записался бы) и управляющих знаков, «---» в начале строки сбито."""
    text = str(text).encode("utf-8", "replace").decode("utf-8")
    text = "".join(c if c in "\n\t" or c.isprintable() else " " for c in text)
    return re.sub(r"(?m)^(\s*)---", r"\1- - -", text)


def fell(at, step):
    """Последняя строка упавшего скрипта ["fail", вывод, строка, тип] → Fail: вывод — только в data."""
    _, said, line, kind = step
    line = line if type(line) is int and 0 < line <= FILE_MAX else "?"
    kind = kind if isinstance(kind, str) and TYPE_RE.fullmatch(kind) else "исключение"
    return with_data(B["Fail"](f"{at}: скрипт упал — строка {line}, {kind}; его вывод — в тексте итога"), said)


def script_step(step, n, req, site, at, end, win, domains):
    """Шаг скрипта → (заявка, текст). Селектор и адрес выбрал скрипт, а в отказе бывают и слова страницы: в причине —
    только вид отказа, сам отказ — в data."""
    op = step[0] if isinstance(step[0], str) and step[0] in PY_FIELDS else "неизвестное действие"
    at = f"{at}, {op}"
    try:
        one = step_req(step, n, req, site, PY_FIELDS)
        if n == 1 and op != "open":
            raise B["Refuse"]("первый шаг — page.open")
        return one, do_step(one, at, end, win, domains)
    except B["Blocked"] as e:
        raise with_data(B["Blocked"](f"{at}: нужно согласие владельца, вопрос — в тексте итога", e.card), e)
    except B["Refuse"] as e:
        raise with_data(B["Refuse"](f"{at}: отказ по правилам, какой — в тексте итога"), e)
    except B["Fail"] as e:
        raise with_data(B["Fail"](f"{at}: сбой, какой — в тексте итога"), f"{e}\n{e.data}")
    except Exception as e:  # noqa: BLE001 — иначе handle написал бы текст исключения в причину
        raise with_data(B["Fail"](f"{at}: сбой прохода {type(e).__name__}"), e)


def command():
    """argv процесса скрипта. Песочницы нет или Python стоит слишком широко — Refuse: без неё скрипт не запускается."""
    py, base = os.path.realpath(sys.executable), os.path.realpath(sys.base_prefix)
    home = os.path.realpath(B["P"].HOME)
    if sys.platform != "darwin" or not os.access(SANDBOX, os.X_OK):
        raise B["Refuse"](f"скрипт: нет {SANDBOX} — без песочницы не запускаю")
    if (home + "/").startswith(base.rstrip("/") + "/") or not py.startswith(base + "/"):
        raise B["Refuse"](f"скрипт: Python {py} не в своей папке {base} — песочницу не собрать")
    return [SANDBOX, "-D", f"PY={base}", "-p", PROFILE, py, "-I", "-S", "-B", "-X", "utf8", "-c", PRELUDE]


class Child:
    """Процесс скрипта: строка туда, строка обратно; не ответил до срока — убит."""

    def __init__(self, argv, end):
        self.end, self.late = end, False
        self.proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                     env={}, cwd="/")

    def _kill(self):
        self.late = True
        self.proc.kill()

    def ask(self, value):
        """Ответ скрипту → его следующая строка (list) или None: процесс кончился или прислал не то."""
        timer = threading.Timer(max(LAST_WAIT, self.end - time.monotonic()), self._kill)
        timer.start()
        try:
            self.proc.stdin.write(json.dumps(value).encode() + b"\n")
            self.proc.stdin.flush()
            line = self.proc.stdout.readline(LINE_MAX + 1)
            step = json.loads(line) if line.endswith(b"\n") else None
            return step if isinstance(step, list) and step else None
        except (OSError, ValueError, RecursionError):
            return None
        finally:
            timer.cancel()

    def close(self):
        self.proc.kill()
        for fh in (self.proc.stdin, self.proc.stdout):
            try:
                fh.close()
            except OSError:
                pass
        self.proc.wait()


def run_py(req, win, domains):
    """Заявка script → (state, text, why)."""
    rel, data = read(req["script"], "py")
    try:
        src = data.decode("utf-8")
    except UnicodeDecodeError:
        raise B["Refuse"](f"скрипт {rel}: не UTF-8")
    names = SITE_LINE.findall(src)
    if len(names) != 1:
        raise B["Refuse"](f"скрипт {rel}: нужна ровно одна строка «# site: example.com» — сайт, на котором он работает")
    site, argv = open_site(names[0]), command()
    summary = f"программа Python, строк {len(src.splitlines())}, шаги на этом сайте выбирает сама"
    how = consent(req, win, rel, hashlib.sha256(data).hexdigest(), site, summary, "скрипт")
    end, lines, reply = time.monotonic() + RUN_MAX, [], src
    child = Child(argv, end)
    try:
        while True:
            step, n = child.ask(reply), len(lines) + 1
            at = f"скрипт {rel}, шаг {n} (сделано {n - 1})"
            if step is None:
                raise B["Fail"](f"{at}: " + (f"не ответил за {RUN_MAX} с — остановлен" if child.late
                                             else "процесс оборвался или прислал не шаг"))
            if step[0] in ("done", "fail") and len(step) == 4:
                if step[0] == "fail":
                    raise fell(at, step)
                said = clean(step[1])
                return "done", (f"скрипт {rel} на {site} выполнен по {how}, шагов {n - 1}:\n" + "\n".join(lines)
                                + (f"\n\nВывод скрипта:\n{said}" if said else "")), ""
            if n > STEPS_MAX:
                raise B["Refuse"](f"{at}: больше {STEPS_MAX} шагов")
            one, text = script_step(step, n, req, site, at, end, win, domains)
            reply = text if one["op"] == "read" else ""
            lines.append(f"{n}. " + ("прочитана страница" if one["op"] == "read" else clean(text)))
    finally:
        child.close()
