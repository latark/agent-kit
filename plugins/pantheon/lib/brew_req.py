"""Заявка на `brew install` / `brew upgrade` по «да» владельца — без команды владельцу в терминал (metis-1054).

  pantheon brew request install|upgrade <формула> [--cask] --task ID --why "зачем"   заявка + строка вопроса Зевсу
  pantheon brew status [ID]                                                            итог заявок
  pantheon brew cancel ID                                                              снять свою заявку
  pantheon brew run                                                                    проход — только вне окна роли

Образец — owner_edit.py: очередь в кэше окна (рядом с PANTHEON_TMP) или STATE, согласие — «да» владельца на вопрос
«[<id>] …» в окне вопросов Зевса (P.consent_found: тот же механизм, что у owner-edit и config-edit), одно «да» — одно
исполнение (журнал logs/brew-req.jsonl). Исполняет плановый проход (тик зовёт `pantheon brew run` из owner_edit_kick)
вне песочницы: только /opt/homebrew/bin/brew без оболочки, с таймаутом, окружение с нуля, лог — STATE/logs/brew-req/.
Узко: только install и upgrade; имя — строгий шаблон (без флагов, путей, URL; tap только homebrew/core и homebrew/cask);
--HEAD, --build-from-source и скрипты brew роль задать не может — флагов у команды нет, кроме --cask.
Взятая проходом заявка — <id>.req.json.taken. Проход убит во время brew — файл остаётся: status его показывает, а
следующий проход пишет итог failed «прерван» и второй раз brew не зовёт (metis-1552).
"""
import contextlib
import hashlib
import json
import os
import re
import secrets
import subprocess
import tempfile
import sys
from datetime import datetime

P = None  # модуль pantheon (lib/pantheon.py) — ставит set_core()


def set_core(mod):
    global P
    P = mod


BREW = "/opt/homebrew/bin/brew"
RUN_TIMEOUT = 1800
REQ_TTL = 24 * 3600
RESULT_TTL = 7 * 86400
FINAL = ("done", "failed", "declined", "refused", "dropped")
VERBS = ("install", "upgrade")
TAKEN = ".taken"   # хвост имени заявки, которую взял проход
NAME_RE = re.compile(r"(?:homebrew/(?:core|cask)/)?[A-Za-z0-9][A-Za-z0-9@.+_-]{0,79}")
ID_RE = re.compile(r"br-[0-9a-f]{32}")   # 35 знаков: answers.QID — до 41


def bind(req):
    """Хвост номера — sha256 содержимого заявки (всё, кроме id и created; nonce — для разных номеров одной команды); 32 hex = 128 бит — подбор пары заявок с одним хвостом
    (дни рождения) недостижим.
    «Да» засчитывается по [id] без сверки текста (п. 1.3), а файл заявки лежит в кэше окна роли: правка заявки после
    «да» меняет хеш, номер с ним не сходится — заявка невалидна (находка проверки безопасности PR #622)."""
    body = {k: v for k, v in req.items() if k not in ("id", "created")}
    return hashlib.sha256(json.dumps(body, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:32]
USAGE = ("pantheon brew request install|upgrade <формула> [--cask] --task ID --why \"зачем\" | status [ID] | cancel ID")


class Refuse(Exception):
    pass


def E():  # noqa: N802 — owner_edit.py: очередь в кэше окна, чтение своих файлов, атомарная запись, who(), md
    return P.owner_edit_mod()


def err(text, code=2):
    print(text, file=sys.stderr)
    return code


FILE_EXT = (".rb", ".json", ".tar", ".gz", ".tgz", ".zip", ".bottle")   # brew читает такое имя как путь к файлу


def name_ok(name):
    """Имя формулы, а не путь: brew принимает `x.rb`/`x.json` как локальный файл (проверка безопасности PR #574)."""
    return bool(NAME_RE.fullmatch(name)) and ".." not in name and not name.lower().endswith(FILE_EXT)


def valid(req, fname):
    return isinstance(req, dict) and ID_RE.fullmatch(str(req.get("id"))) is not None \
        and fname == f"{req['id']}.req.json" and req.get("verb") in VERBS and isinstance(req.get("name"), str) \
        and name_ok(req["name"]) and isinstance(req.get("cask"), bool) and isinstance(req.get("task"), str) \
        and E().TASK_RE.fullmatch(req["task"]) is not None and isinstance(req.get("why"), str) \
        and E().why_ok(req["why"]) and isinstance(req.get("created"), (int, float)) and req["id"] == "br-" + bind(req)


def own_dir():
    tmp = os.environ.get("PANTHEON_TMP")
    if tmp:
        return os.path.join(os.path.dirname(os.path.realpath(tmp)), "brew-req")
    return P.path("brew-req", "queue")


def queue_dirs():
    """[(папка, окно)]: окно None — очередь STATE, иначе имя окна по папке кэша (не из текста заявки)."""
    out = [(P.path("brew-req", "queue"), None)]
    with contextlib.suppress(OSError):
        for name in sorted(os.listdir(E().caches())):
            d = os.path.join(E().caches(), name, "brew-req")
            if E().WINDOW_RE.fullmatch(name) and E()._is_dir(d) and not os.path.islink(os.path.join(E().caches(), name)):
                out.append((d, name))
    return out


def open_queue(win):
    base, parts = (P.path(), ("brew-req", "queue")) if win is None else (E().caches(), (win, "brew-req"))
    try:
        fd = os.open(base, os.O_RDONLY | os.O_DIRECTORY)
    except OSError:
        return None
    try:
        for part in parts:
            nfd = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = nfd
    except OSError:
        os.close(fd)
        return None
    return fd


def load_req(fname, dir_fd=None):
    raw = E().read_file(fname, 64 * 1024, dir_fd=dir_fd)
    if raw is None:
        return None
    with contextlib.suppress(ValueError):
        req = json.loads(raw)
        if valid(req, os.path.basename(fname).removesuffix(TAKEN)):
            return req
    return None


def command(req):
    return f"brew {req['verb']}{' --cask' if req['cask'] else ''} {req['name']}"


def question(req, plain=False):
    """Вопрос Зевсу — одна строка; «[id]» в начале — по нему сверка ищет ответ. Всё, что пришло от роли, — через md."""
    fix = str if plain else E().md
    why = f" Пояснение роли: {fix(E().mark(req['why']))}" if req.get("why") else ""
    return f"[{req['id']}] Выполнить {fix(command(req))} (задача {req['task']})?{why}"


def journal(rec):
    rec = dict(rec, time=datetime.fromtimestamp(P.now()).astimezone().isoformat(timespec="seconds"))
    os.makedirs(P.path("logs"), exist_ok=True)
    fd = os.open(P.path("logs", "brew-req.jsonl"), os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, ensure_ascii=False) + "\n")


def finished(rid):
    try:
        fh = open(P.path("logs", "brew-req.jsonl"), encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return False
    with fh:
        for ln in fh:
            if rid in ln:
                with contextlib.suppress(ValueError):
                    rec = json.loads(ln)
                    if isinstance(rec, dict) and rec.get("id") == rid and rec.get("state") in FINAL:
                        return True
    return False


def finish(dfd, req, state, note, **extra):
    journal(dict({"id": req["id"], "command": command(req), "task": req.get("task"), "window": req.get("window"),
                  "state": state, "note": str(note)[:400]}, **extra))
    try:
        E().write_atomic(f"{req['id']}.result.json", {"id": req["id"], "state": state, "note": str(note)[:400],
                                                      "t": P.now()}, dir_fd=dfd)
    except OSError as e:
        P.alert_once("brew-req-result", type(e).__name__, f"brew: итог {req['id']} ({state}) роли не записан — "
                     f"{type(e).__name__}: {e}; в журнале logs/brew-req.jsonl он есть", "brew-req")


# --- команды роли -------------------------------------------------------------------------------------------------

def cmd_request(args):
    prog = "pantheon brew request"
    cask, kv, pos, i = False, {}, [], 0
    while i < len(args):
        a = args[i]
        if a == "--cask":
            if cask:
                return err(f"{prog}: --cask повторён")
            cask = True
        elif a in ("--task", "--why"):
            if i + 1 >= len(args) or a in kv:
                return err(f"{prog}: {a} — нужно одно значение")
            kv[a] = args[i + 1]
            i += 1
        elif a.startswith("-"):
            return err(f"{prog}: отказ — флаг {a} не принимается (только --cask, --task, --why)")
        else:
            pos.append(a)
        i += 1
    why = " ".join(kv.get("--why", "").split())
    try:
        if len(pos) != 2 or pos[0] not in VERBS:
            raise Refuse("вызов: " + USAGE.split(" | ")[0] + " (только install и upgrade)")
        if not name_ok(pos[1]):
            raise Refuse(f"имя «{pos[1][:80]}» не годится: буквы, цифры и @ . + _ -, без флагов, путей и URL; tap только "
                         "homebrew/core и homebrew/cask")
        if not E().TASK_RE.fullmatch(kv.get("--task", "")) or not why:
            raise Refuse("нужны --task и --why (зачем)")
        if not E().why_ok(why):
            raise Refuse(f"--why длиннее {E().WHY_MAX} знаков или с невидимым знаком")
    except Refuse as e:
        return err(f"{prog}: отказ — {e}")
    win, role = E().who()
    req = {"verb": pos[0], "name": pos[1], "cask": cask, "task": kv["--task"], "why": why, "role": role,
           "nonce": secrets.token_hex(8), "created": P.now()}
    req = {"id": "br-" + bind(req), **req}
    try:
        E().write_atomic(os.path.join(own_dir(), f"{req['id']}.req.json"), req)
    except OSError as e:
        return err(f"{prog}: заявку не записать ({e})", 3)
    plain = question(req, plain=True)
    print(f"заявка {req['id']}: {command(req)}\n{E().ZEUS_ONLY}\n"
          + (f"Вопрос Зевсу окном вопросов (AskUserQuestion, варианты «А — Да, выполнить» и «Б — Нет»), строка целиком:\n"
             f"  {plain}\nЕсли окно вопросов открыть нельзя — сообщением в чате, строка целиком:\n  {question(req)}\n"
             if P.owner_edit_mod().plain_ok_text(plain) else
             f"Пояснение со знаками Markdown: окну вопросов не годится — только сообщением в чате, строка целиком:\n"
             f"  {question(req)}\n")
          + f"Выполнит плановый проход после «да» владельца. Итог — pantheon brew status {req['id']}")
    return 0


def read_result(d, rid):
    raw = E().read_file(os.path.join(d, f"{rid}.result.json"), 64 * 1024)
    with contextlib.suppress(TypeError, ValueError):
        r = json.loads(raw)
        return r if isinstance(r, dict) else None
    return None


TAKEN_WHY = "выполняется (если проход прерван — итог запишет следующий)"


def cmd_status(args):
    rows = []
    for d, win in queue_dirs() if not os.environ.get("PANTHEON_TMP") else [(own_dir(), E().who()[0])]:
        with contextlib.suppress(OSError):
            for n in sorted(os.listdir(d)):
                m = re.fullmatch(r"(br-[0-9a-f]{32})\.(req|result)\.json(\.taken)?", n)
                if not m or (args and m.group(1) != args[0]):
                    continue
                if m.group(2) == "req":
                    req = load_req(os.path.join(d, n))
                    if req and not (m.group(3) and read_result(d, m.group(1))):  # есть итог — его строка ниже
                        rows.append(f"{m.group(1)}  {TAKEN_WHY if m.group(3) else 'ждёт «да»'}  {win or 'вне окна'}  "
                                    f"{command(req)}")
                else:
                    res = read_result(d, m.group(1)) or {}
                    rows.append(f"{m.group(1)}  {res.get('state')}  {win or 'вне окна'}  {str(res.get('note'))[:200]}")
    print("\n".join(rows) if rows else "заявок нет")
    return 0


def cmd_cancel(args):
    if len(args) != 1 or not ID_RE.fullmatch(args[0]):
        return err("вызов: pantheon brew cancel ID")
    try:
        os.unlink(os.path.join(own_dir(), f"{args[0]}.req.json"))
    except OSError:
        return err(f"заявки {args[0]} в своей очереди нет", 1)
    print(f"заявка {args[0]} снята")
    return 0


# --- проход -------------------------------------------------------------------------------------------------------

def consent_decision(req):
    """Последний ответ владельца у Зевса на «[<id>] …» не раньше заявки → (вердикт, заголовок) или None. Вердикт: yes —
    «да», no — не «да». Текст вопроса не сверяется (п. 1.3 плана трения, решение владельца 13.12): команда берётся из
    заявки, а не из вопроса, [id] её и называет."""
    days = min(30.0, max(0.1, (P.now() - req["created"]) / 86400 + 0.01))
    found, _, _ = P.consent_found(req["id"], days)
    own = [(t, head, body) for t, head, body in found if head.endswith(" у Зевса") and t >= int(req["created"])]
    if not own:
        return None
    _, head, body = own[-1]
    return ("yes" if P.consent_is_yes(body) else "no"), head


def execute(req):
    """brew по абсолютному пути, без оболочки, окружение с нуля, таймаут → (код, путь лога). Код None — таймаут."""
    argv = [BREW, req["verb"], *(["--cask"] if req["cask"] else []), req["name"]]
    env = {"HOME": P.HOME, "PATH": "/opt/homebrew/bin:/opt/homebrew/sbin:/usr/bin:/bin:/usr/sbin:/sbin",
           "HOMEBREW_NO_AUTO_UPDATE": "1", "HOMEBREW_NO_ANALYTICS": "1", "HOMEBREW_NO_ENV_HINTS": "1",
           "NONINTERACTIVE": "1"}
    d = P.path("logs", "brew-req")
    os.makedirs(d, mode=0o700, exist_ok=True)
    log = os.path.join(d, f"{req['id']}.log")
    fd = os.open(log, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as fh, tempfile.TemporaryDirectory(dir=d) as cwd:   # пустая своя папка: имя не
        try:                                                                      # найдёт файл роли
            r = subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=fh, stderr=subprocess.STDOUT, env=env,
                               shell=False, timeout=RUN_TIMEOUT, cwd=cwd)
            return r.returncode, log
        except subprocess.TimeoutExpired:
            return None, log


def apply(dfd, name, req, evidence):
    taken = name + TAKEN
    try:
        os.rename(name, taken, src_dir_fd=dfd, dst_dir_fd=dfd)
    except OSError:
        return None
    try:
        with P.lock("brew-req-apply"):
            journal({"id": req["id"], "state": "started", "command": command(req)})
            try:
                code, log = execute(req)
            except OSError as e:
                return finish(dfd, req, "failed", f"{type(e).__name__}: {e}"[:300], evidence=evidence)
        if code == 0:
            return finish(dfd, req, "done", f"выполнено: {command(req)}; лог {log}", evidence=evidence, code=0)
        note = "таймаут" if code is None else f"код {code}"
        return finish(dfd, req, "failed", f"{command(req)}: {note}; лог {log}", evidence=evidence, code=code)
    finally:
        with contextlib.suppress(OSError):
            os.unlink(taken, dir_fd=dfd)


def drop(dfd, name, req, state, note):
    with contextlib.suppress(OSError):
        os.unlink(name, dir_fd=dfd)
    return finish(dfd, req, state, note)


def recover(dfd, win, taken):
    """Заявка, оставшаяся взятой от убитого прохода (замок brew-req-run у нас — другого прохода нет): итог failed, если
    его ещё нет. Сам brew не повторяется: чем он кончился, неизвестно, а «да» — на одно исполнение (metis-1552)."""
    req = load_req(taken, dir_fd=dfd)
    if req and not finished(req["id"]):
        req["window"] = win
        log = P.path("logs", "brew-req", f"{req['id']}.log")
        finish(dfd, req, "failed", f"{command(req)}: проход прерван во время brew, итог неизвестен; лог {log}; "
               "проверь, стоит ли пакет, если нет — новая заявка")
    with contextlib.suppress(OSError):
        os.unlink(taken, dir_fd=dfd)


def process(dfd, win, name):
    req = load_req(name, dir_fd=dfd)
    if req is None:
        with contextlib.suppress(OSError):
            os.unlink(name, dir_fd=dfd)
        return None
    req["window"] = win
    if finished(req["id"]):
        return drop(dfd, name, req, "refused", "итог этой заявки уже в журнале — второй раз не выполняется")
    try:
        req["created"] = min(req["created"], os.stat(name, dir_fd=dfd, follow_symlinks=False).st_ctime)
    except OSError:
        return None
    if P.now() - req["created"] > REQ_TTL:
        return drop(dfd, name, req, "dropped", f"заявка старше {REQ_TTL // 3600} ч без ответа — снята")
    try:
        said = consent_decision(req)
    except P.ConsentLogError as e:
        P.alert_once("brew-req-consent", type(e).__name__, f"brew: {e}", "brew-req")
        said = None
    if said and said[0] == "yes":
        return apply(dfd, name, req, said[1])
    if said:
        return drop(dfd, name, req, "declined", f"владелец ответил не «да» ({said[1]})")
    return None


def sweep(dfd):
    with contextlib.suppress(OSError):
        for n in os.listdir(dfd):
            if n.endswith(".result.json"):
                with contextlib.suppress(OSError):
                    if P.now() - os.stat(n, dir_fd=dfd, follow_symlinks=False).st_mtime > RESULT_TTL:
                        os.unlink(n, dir_fd=dfd)


def pending():
    for d, _ in queue_dirs():
        with contextlib.suppress(OSError):
            if any(n.endswith((".req.json", ".req.json" + TAKEN)) for n in os.listdir(d)):
                return True
    return False


def cmd_run():
    if "CLAUDECODE" in os.environ or "CLAUDE_CODE_ENTRYPOINT" in os.environ:
        return err("pantheon brew run: только плановый проход, не из окна Claude Code")
    why = P.merge_mod().clean_env()
    if why:
        return err(f"pantheon brew run: {why} — окружение прохода подменено, прохода нет")
    rc = 0
    with P.lock("brew-req-run", block=False) as got:
        if not got:
            return 0
        for _, win in queue_dirs():
            dfd = open_queue(win)
            if dfd is None:
                continue
            try:
                # взятые убитым проходом — первыми
                names = sorted((x for x in os.listdir(dfd) if x.endswith((".req.json", ".req.json" + TAKEN))),
                               key=lambda x: (not x.endswith(TAKEN), x))
                for n in names:
                    try:
                        (recover if n.endswith(TAKEN) else process)(dfd, win, n)
                    except Exception as e:  # noqa: BLE001 — одна заявка не останавливает остальные
                        rc = 1
                        P.alert_once("brew-req-run", type(e).__name__, f"brew: заявка {n} — {type(e).__name__}: {e}",
                                     "brew-req")
                sweep(dfd)
            except OSError:
                continue
            finally:
                os.close(dfd)
    return rc


def main(rest):
    if not rest:
        return err(USAGE)
    cmd, args = rest[0], rest[1:]
    if cmd == "request":
        return cmd_request(args)
    if cmd == "status":
        return cmd_status(args)
    if cmd == "cancel":
        return cmd_cancel(args)
    if cmd == "run" and not args:
        return cmd_run()
    return err(USAGE)
