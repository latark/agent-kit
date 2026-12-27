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
"""
import hashlib
import json
import os
import re
import secrets
import stat
import time

FILE_MAX = 32 * 1024
STEPS_MAX = 60
RUN_MAX = 240                     # с на весь сценарий: проход один на все окна, их нажатия ждут не дольше REQ_TTL (300)
STEP_FIELDS = {"open": ("url",), "click": ("selector",), "type": ("selector", "text"), "submit": ("selector",)}
STEP_WORDS = {"open": "открыть", "click": "нажатия", "type": "ввод", "submit": "отправка форм"}
# точки в именах папок нельзя: «mail.ru/x.json» в вопросе сошло бы за сайт, и «да» открыло бы его чтение (question_hosts)
PATH_RE = re.compile(r"[A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+)+\.json")
B = {}


def bind(browser_globals):
    global B
    B = browser_globals


def read(path):
    """Путь из заявки → (путь от мастерской, байты). Ссылка, чужая папка, не файл, больше предела — Refuse."""
    root = os.path.realpath(B["P"].workshop_root())
    full = os.path.normpath(os.path.join(root, os.path.expanduser(path)))
    rel = os.path.relpath(full, root)
    if not PATH_RE.fullmatch(rel):
        raise B["Refuse"](f"сценарий — {root}/<задача>/<имя>.json, имена из латиницы, цифр, «_» и «-»; {path[:200]} — нет")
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
    host = B["url_host"](f"https://{doc['site'].strip().lower()}/")
    site = B["site_word"](host)
    if (B["closed"](host) or B["_host_hit"](f"https://{host}/", B["PAY_HOSTS"], B["PAY_HOST_PREFIX"])
            or B["_host_hit"](f"https://{host}/", B["IMPORTANT_HOSTS"], B["IMPORTANT_HOST_PREFIX"])):
        raise refuse(f"сценарий на {site}: сайт закрыт (почта, банк, оплата, вход, госкабинет или closed в reads.toml) — "
                     "только владелец сам")
    steps = doc["steps"]
    if not isinstance(steps, list) or not 0 < len(steps) <= STEPS_MAX:
        raise refuse(f"сценарий: шагов — от 1 до {STEPS_MAX}")
    out = []
    for n, step in enumerate(steps, 1):
        op = step[0] if isinstance(step, list) and step and isinstance(step[0], str) else None
        fields = STEP_FIELDS.get(op)
        if fields is None or len(step) != len(fields) + 1 or not all(isinstance(x, str) for x in step):
            raise refuse(f"сценарий, шаг {n}: ждём [\"open\", адрес], [\"type\", селектор, текст], [\"click\", селектор] "
                         "или [\"submit\", селектор]")
        one = {"v": 1, "op": op, "browser": req["browser"], "task": req["task"], "only_site": site,
               **dict(zip(fields, step[1:]))}
        B["check_req"](one)
        if op == "open" and not B["listed"](B["url_host"](one["url"]), (site,)):
            raise refuse(f"сценарий, шаг {n}: адрес не на {site}")
        out.append(one)
    if out[0]["op"] != "open":
        raise refuse("сценарий: первый шаг — open, иначе неизвестно, на какой странице он идёт")
    return site, out


def question(rec):
    return (f"[{rec['task']}] Запустить сценарий {rec['path']} на {rec['site']}? Шаги: {rec['summary']}. "
            f"SHA-256 {rec['digest'][:16]}. Код {rec['code']}. Отправка каждой формы — отдельное согласие")


def consent(req, win, rel, digest, site, steps):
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
    summary = ", ".join(f"{word} {k}" for op, word in STEP_WORDS.items() if (k := sum(s["op"] == op for s in steps)))
    rc, why = B["touch"](f"Харон ({win or 'ваша сессия'}), задача {task}: запустить сценарий {rel[:120]} на {site}. "
                         f"Шаги: {summary}. SHA-256 {digest[:16]}")
    if rc == 0:
        return "Touch ID"
    if rc == 1:
        raise B["Refuse"](f"{why} — сценарий не запущен; не повторяй без нового слова владельца")
    rec = next((r for _, r in mine if (r["digest"], r["site"], r["browser"]) == (digest, site, req["browser"])), None)
    if rec is None:
        rec = {"kind": "script", "code": secrets.token_hex(3), "task": task, "path": rel, "digest": digest, "site": site,
               "browser": req["browser"], "window": win, "summary": summary, "issued": now, "used": None}
        B["_save"]("asks", f"script-{rec['code']}.json", rec)
    yes, no = "Да — запустить", "Нет"
    raise B["Blocked"](("сценарий изменился после вопроса — прежнее «да» не действует. " if stale else "")
                       + f"согласия нет ({why}). Попроси Зевса спросить окном вопросов: «{question(rec)}» с вариантами "
                         f"«{yes}» / «{no}»; после «да» повтори ту же команду, файл не меняй",
                       {"task": task, "question": question(rec), "why": f"сценарий {rel} на {site}", "yes": yes, "no": no})


def run(req, win, domains):
    """Заявка submit с полем script → (state, text, why)."""
    rel, data = read(req["script"])
    site, steps = parse(data, req)
    how = consent(req, win, rel, hashlib.sha256(data).hexdigest(), site, steps)
    end, lines = time.monotonic() + RUN_MAX, []
    for n, step in enumerate(steps, 1):
        at = f"сценарий {rel}, шаг {n} из {len(steps)} ({step['op']}; сделано {n - 1})"
        try:
            if time.monotonic() > end:
                raise B["Fail"](f"дольше {RUN_MAX} с")
            _, text, _ = B["execute"](step, win, domains)
            if isinstance(text, B["Unsent"]):   # дальше нельзя: следующие шаги ушли бы с неотправленной формы
                raise B["Fail"](text)
        except B["Blocked"] as e:
            raise B["Blocked"](f"{at}: {e}", e.card)
        except (B["Refuse"], B["Fail"]) as e:
            raise type(e)(f"{at}: {e}")
        lines.append(f"{n}. {text}")
    return "done", f"сценарий {rel} на {site} выполнен по {how}:\n" + "\n".join(lines), ""
