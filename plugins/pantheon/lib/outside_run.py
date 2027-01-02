"""`pantheon outside run --env` — скрипт проекта с ключом вне окна роли (metis-1287). Грузит outside.sub_mod("run").

  pantheon outside run --env ИМЯ [--pr N] [--approve] [--wait С] [-- арг…]   заявка из окна роли
  pantheon outside run --env-pass                                          проход заявок — только плановый проход
  pantheon outside run-allow [list] | add ФАЙЛ.toml | rm ИМЯ | key OWNER/REPO ИМЯ   список и ключи — владелец, терминал

Список — STATE/outside/run-allow.toml, секция на запись: repo, windows, script, app, args (наборы целиком), keys (имена),
hosts ("host:port"), per_hour, minutes. Окно передаёт только имя записи и один из её наборов аргументов.

Код — с сервера GitHub: свой bare, ветка по умолчанию (или head PR) со слов сервера, объекты сверены по хешу
(supabase_migrate); рабочая копия окна не читается. Согласие (решение владельца 20.11, В2 — Б): отпечаток записи — она
сама, тело скрипта, lock и настройки pnpm на main. Не подтверждён — отказ с причиной; с --approve — Touch ID один раз на
отпечаток; --pr — Touch ID на каждый запуск, отпечаток не запоминается. Файлы кода, которые зовёт скрипт, в отпечаток не
входят — окно это говорит. Склад pnpm и corepack у запуска с --pr свой, в его папке и с ней удаляется: общий склад
main код непринятого PR не пишет. .corepack.env из копии corepack не читает (COREPACK_ENV_FILE=0).

Ключ — только строка подключения роли Postgres pantheon_ro* с SELECT (В1 — А; docs/run-env-ro-role.sql). Лежит в
закрытой окнам папке test_env_dir()/run/, процессу приходит дескриптором уже удалённого файла: ни в argv, ни в envp его
нет (run_env_preload.cjs). Шаг установки (pnpm install без скриптов и pnpmfile) ключа не получает. Тело скрипта идёт
через sh -c, а не `pnpm run`: pre/post и node-options из .npmrc не действуют.

Профиль песочницы: запись только в копию и её TMPDIR; сеть закрыта, кроме портов своих туннелей (Tunnels) — каждый
соединяет ровно с одним host:port записи. Вывод — в закрытую папку; в runs/<ID>.log идёт вычищенным (mask): значение,
пароль, их base64, hex, urlencode и любые куски от GRAM знаков заменены на <ИМЯ>. Копия удаляется после прогона.

Остаток: своё кодирование и узкие каналы (длительность, код выхода), другой процесс того же пользователя (metis-1288);
процесс скрипта, ушедший в свою сессию и из папки копии, гашение не находит (README, `outside run --env`).
Отказ — код 2 и причина; каждый отказ, запуск и конец — строка logs/outside.jsonl без значения ключа.
"""
import base64
import contextlib
import getpass
import hashlib
import json
import os
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
import urllib.parse

P = O = None
KIND = "run-env"
USAGE = "pantheon outside run --env ИМЯ [--pr N] [--approve] [--wait С] [-- арг…]"
USAGE_ALLOW = "pantheon outside run-allow [list] | add ФАЙЛ.toml | rm ИМЯ | key OWNER/REPO ИМЯ"
PNPM = "pnpm"
NAME_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,40}")
REPO_RE = re.compile(r"[a-z0-9][a-z0-9._-]*/[a-z0-9][a-z0-9._-]*")
HOST_RE = re.compile(r"[a-z0-9][a-z0-9.-]{0,250}:([1-9]\d{0,4})")
ENTRY = {"repo", "windows", "script", "app", "args", "keys", "hosts", "per_hour", "minutes"}
REQUEST = {"v", "id", "kind", "time", "by", "name", "args", "pr", "approve"}
PINNED = ("pnpm-lock.yaml", "pnpm-workspace.yaml", ".npmrc", ".pnpmfile.cjs", ".pnpmfile.mjs")
KEY_DENY = {"NODE_OPTIONS", "NODE_PATH", "BASH_ENV", "ENV", "IFS"}
RO_USER = "pantheon_ro"     # имя роли с SELECT начинается так; у пулера Supabase — pantheon_ro.<проект>
WINDOW_MAX = 400            # длиннее помощник окна (touchid.swift) не показывает
PASS_MIN = 24               # короче — куски пароля в выводе не отличить от обычного текста
INSTALL_SEC = 600
OUT_MAX = 2 * 1024 * 1024   # вывода больше — процесс гасится, остальное не читается
GRAM = 12                   # такой кусок любой формы ключа в выводе уже закрывается маской


class Refused(Exception):
    """Отказ до запуска: текст — причина для окна и журнала, значений ключей в нём нет."""


def set_core(p, o):
    global P, O
    P, O = p, o


def S():  # noqa: N802 — supabase_migrate.py: свой bare, fetch со сверкой, объекты по хешу
    return O.sub_mod("claude-sync").sm()


def repo_url(repo):
    return f"git@github.com:{repo}.git"


def home(*parts):
    """Закрытая папка раннера: внутри test_env_dir(), её окнам, прогонам и серверам закрывают прежние правила."""
    return os.path.join(os.path.realpath(O.test_env_dir()), "run", *parts)


# --- список -------------------------------------------------------------------------------------------------------

def _strings(v, rx, least=1):
    return isinstance(v, list) and len(v) >= least and all(isinstance(x, str) and rx.fullmatch(x) for x in v)


def check_entry(name, e):
    """Запись с умолчаниями или Refused: лишнее поле, неверный вид — отказ, а не пропуск."""
    def bad(what):
        raise Refused(f"запись «{name}» списка: {what}")
    if not isinstance(e, dict) or not NAME_RE.fullmatch(name):
        bad("не секция с именем из a-z, 0-9 и -")
    if set(e) - ENTRY:
        bad(f"лишние поля: {', '.join(sorted(set(e) - ENTRY))}")
    e = {"app": ".", "args": [[]], "per_hour": 6, "minutes": 5, **e}
    if not isinstance(e.get("repo"), str) or not REPO_RE.fullmatch(e["repo"]):
        bad("repo — owner/repo строчными")
    if not _strings(e.get("windows"), NAME_RE):
        bad("windows — список имён окон")
    if not isinstance(e.get("script"), str) or not O.SCRIPT_RE.fullmatch(e["script"]):
        bad("script — имя скрипта package.json")
    if not isinstance(e["app"], str) or not re.fullmatch(r"\.|[A-Za-z0-9][\w.-]*(/[A-Za-z0-9][\w.-]*)*", e["app"]):
        bad("app — папка приложения внутри репозитория или «.»")
    sets = e["args"]
    if not isinstance(sets, list) or not sets or not all(_strings(a, re.compile(r"[^\x00-\x1f]{1,200}"), 0) for a in sets):
        bad("args — список наборов, набор — список строк")
    if not _strings(e.get("keys"), O.ENV_KEY_RE):
        bad("keys — имена ключей")
    if any(k in O.RESERVED_ENV or k in KEY_DENY or k.startswith(O.RESERVED_ENV_PREFIX + ("NPM_", "npm_", "GIT_"))
           for k in e["keys"]):
        bad("keys — служебное имя окружения")
    if not _strings(e.get("hosts"), HOST_RE) or any(int(h.rsplit(":", 1)[1]) > 65535 for h in e["hosts"]):
        bad("hosts — список \"host:port\"")
    for f, top in (("per_hour", 60), ("minutes", 15)):
        if type(e[f]) is not int or not 1 <= e[f] <= top:
            bad(f"{f} — от 1 до {top}")
    return e


def parse_list(text):
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise Refused(f"список не разобран: {e}") from None
    return {n: check_entry(n, e) for n, e in data.items()}


def load_list():
    """Записи списка; файла нет — пусто. Файл есть, но не читается (окну он закрыт, ссылка, велик) — отказ: пустой
    список врал бы, а add затёр бы прежние записи."""
    text = O._env_file("run-allow.toml", O.root())
    if text is None:
        try:
            os.lstat(O.root("run-allow.toml"))
        except FileNotFoundError:
            return {}
        except OSError:
            pass
        raise Refused("список run-allow.toml не прочитать (окну роли он закрыт; иначе — ссылка, чужой или велик)")
    return parse_list(text)


def dump_list(entries):
    out = ["# pantheon outside run-allow — скрипты с ключами вне окна (metis-1287); правит владелец командой"]
    for n in sorted(entries):
        out.append(f"\n[{n}]")
        out += [f"{k} = {json.dumps(v, ensure_ascii=False)}" for k, v in sorted(entries[n].items())]
    return "\n".join(out) + "\n"


def _private(path, text):
    """Файл 600 заменой целиком в папке 700."""
    d = os.path.dirname(path)
    os.makedirs(d, mode=0o700, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".tmp-")
    with os.fdopen(fd, "w") as fh:
        fh.write(text)
    os.replace(tmp, path)


def load_state():
    st = P.read_json(home("state.json"), {})
    st = st if isinstance(st, dict) else {}
    return {"approved": st.get("approved") or {}, "starts": st.get("starts") or {}, "live": st.get("live")}


def save_state(st):
    _private(home("state.json"), json.dumps(st, ensure_ascii=False, indent=1))


# --- заявка -------------------------------------------------------------------------------------------------------

def check(req):
    """Причина отказа или None (outside.check_request). Набор полей строгий: заявка не несёт ни окружения, ни папки."""
    extra = sorted(set(req) - REQUEST)
    if extra:
        return f"лишние поля заявки: {', '.join(extra)[:200]}"
    if not isinstance(req.get("name"), str) or not NAME_RE.fullmatch(req["name"]):
        return "имя записи не по образцу (a-z, 0-9, -)"
    a = req.get("args", [])
    if not isinstance(a, list) or len(a) > 20 or not all(isinstance(x, str) and len(x) <= 200 for x in a):
        return "args — список строк"
    pr = req.get("pr")
    if pr is not None and (type(pr) is not int or not 1 <= pr < 10**7):
        return "pr — номер PR"
    if req.get("approve") not in (None, True):
        return "approve — только true"
    return None


def cmd_request(args):
    """Заявка → 0 и код скрипта — прошёл, 2 — отказ, 75 — итога ещё нет."""
    args, tail = (args[:args.index("--")], args[args.index("--") + 1:]) if "--" in args else (args, [])
    f = O._flags(args, {"--env", "--pr", "--wait"}, bools=("--approve",))
    try:
        wait = max(0, min(int(f.get("--wait", 110)), O.WAIT_MAX))
        pr = int(f["--pr"]) if "--pr" in f else None
    except (AttributeError, ValueError):
        O.err(f"pantheon outside: {USAGE}")
        return 2
    rid = time.strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(3)
    req = {"v": 1, "id": rid, "kind": KIND, "time": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "name": f["--env"],
           "by": " ".join((os.environ.get("PANTHEON_SESSION") or os.environ.get("PANTHEON_ROLE") or "").split())[:40]}
    req.update({k: v for k, v in (("args", tail), ("pr", pr), ("approve", f.get("--approve"))) if v})
    why = check(req)
    if why:
        O.err(f"pantheon outside run: {why}")
        return 2
    q = O.own_qdir()
    try:
        dfd = O._open_dir(q, create=True)
        if dfd is None:
            raise OSError(f"{q} — не папка")
        try:
            O._write_in(dfd, rid + ".req.json", json.dumps(req, ensure_ascii=False))
            O._write_in(dfd, rid + ".result.json", json.dumps(
                {"id": rid, "state": "queued", "kind": KIND, "updated": P.stamp()}, ensure_ascii=False, indent=1))
        finally:
            os.close(dfd)
    except OSError as e:
        O.err(O.cant_write("заявку не записать", e))
        return 1
    print(f"заявка {rid}: run --env {req['name']} — её исполнит плановый проход (раз в минуту)")
    if not wait:
        print(f"итог: pantheon outside status {rid}")
        return 0
    code = O.wait_result(q, rid, wait)
    res = O.load_result(q, rid) or {}
    return 2 if res.get("state") == "failed" and not res.get("started") else code


# --- код с сервера и отпечаток ------------------------------------------------------------------------------------

def fetch(bare, repo, pr=None):
    """→ (sha main, sha запуска): оба со слов сервера, сверены после fetch."""
    s, url = S(), repo_url(repo)
    main = s._fetch_verified(bare, url)[1]
    if not pr:
        return main, main
    ref = f"refs/pull/{pr}/head"
    ls = s._git(bare, "ls-remote", url, ref)
    tip = (ls.stdout.split() or [""])[0]
    if ls.returncode or not O.SHA_RE.fullmatch(tip):
        raise Refused(f"PR {pr} в {repo} не найден")
    got = s._git(bare, "fetch", "--quiet", "--no-tags", "--no-recurse-submodules", "--depth=1", url,
                 f"+{ref}:refs/pantheon/pr")
    head = s._git(bare, "rev-parse", "--verify", "--quiet", "refs/pantheon/pr^{commit}").stdout.strip()
    if got.returncode or head != tip:
        raise Refused(f"head PR {pr} не получен или сдвинулся — повтори заявку")
    return main, tip


def fingerprint(entry, bare, sha):
    """→ (тело скрипта, отпечаток): запись, тело и файлы, решающие, какие зависимости встанут."""
    rel = "package.json" if entry["app"] == "." else entry["app"] + "/package.json"
    text = S()._blob_at(bare, sha, rel)[1]
    try:
        body = json.loads(text or b"{}").get("scripts", {}).get(entry["script"])
    except (ValueError, AttributeError):
        body = None
    if not isinstance(body, str) or not body.strip():
        raise Refused(f"скрипта {entry['script']} нет в {rel} на {sha[:12]}")
    files = {f: S()._blob_at(bare, sha, f)[0] for f in PINNED}
    if not files["pnpm-lock.yaml"]:
        raise Refused(f"pnpm-lock.yaml нет на {sha[:12]} — раннер ставит только по lock pnpm")
    doc = json.dumps({"entry": entry, "body": body, "files": files}, sort_keys=True, ensure_ascii=False)
    return body, hashlib.sha256(doc.encode()).hexdigest()


def checkout(bare, sha, copy):
    for cmd in (["read-tree", sha], ["checkout-index", "-a", "-f"]):
        if S()._git(bare, "--work-tree=" + copy, *cmd).returncode:
            raise Refused(f"копия {sha[:12]} не собрана ({cmd[0]})")


# --- согласие -----------------------------------------------------------------------------------------------------

def touch_window(text):
    """Окно Touch ID помощника слияния → 0 палец, 1 отказ, 2 не показать, 3 ответа нет (время вышло или окно закрыла система)."""
    h = P.merge_mod().helper()
    if not h:
        return 2
    try:
        return subprocess.run([h, text[:400], "120", "Не запускать"], stdin=subprocess.DEVNULL, capture_output=True,
                              timeout=180).returncode
    except (OSError, subprocess.SubprocessError):
        return 2


def touch(text):
    if P.idle_sec() > P.owner_edit_mod().PRESENT_SEC:
        raise Refused("нужен Touch ID, а владельца нет у Mac — повтори, когда он вернётся")
    rc = touch_window("".join(c if c.isprintable() else " " for c in text))
    if rc:
        raise Refused({1: "владелец отказал в Touch ID", 3: "окно Touch ID закрыто без ответа"}
                      .get(rc, "окно Touch ID не показать"))


def window_text(head, body):
    """head и тело скрипта не длиннее окна; тело не вошло — явная пометка с его длиной, а не тихий срез."""
    room = WINDOW_MAX - len(head)
    if len(body) <= room:
        return head + body
    mark = f"… [обрезано, всего {len(body)} знаков]"
    if room < len(mark):
        raise Refused("текст окна Touch ID не помещается — сократи имена в записи списка")
    return head + body[:room - len(mark)] + mark


def consent(st, req, entry, window, body, pin, main_pin, sha):
    who = f"окно {window}" if window else "вне окна роли"
    keys = ", ".join(entry["keys"])
    if req.get("pr"):
        diff = "" if pin == main_pin else " Строка скрипта, lock или настройки pnpm ИЗМЕНЕНЫ."
        touch(window_text(f"Запустить {req['name']} с ключом {keys}, {who}. Код взят из PR {req['pr']} {entry['repo']} "
                          f"({sha[:10]}), а не из main, и отличается от main.{diff} Скрипт: ", body))
        return
    old = st["approved"].get(req["name"])
    if old == pin:
        return
    if not req.get("approve"):
        raise Refused(("тело скрипта, lock или запись на main изменились после подтверждения" if old else
                       "этот скрипт с main ещё не подтверждён") + " — повтори с --approve (окно Touch ID у владельца)")
    touch(window_text(f"Разрешить {req['name']} с ключом {keys} без вопросов, пока запись, строка скрипта, lock и "
                      f"настройки pnpm на main {entry['repo']} те же ({sha[:10]}), {who}. Файлы кода могут меняться без "
                      "нового окна. Скрипт: ", body))
    st["approved"][req["name"]] = pin
    save_state(st)


# --- ключи и маска ------------------------------------------------------------------------------------------------

def key_file(repo):
    return repo.replace("/", "__") + ".env"


def key_problem(value, hosts=None):
    """Причина, почему значение — не строка подключения роли только с SELECT; само значение в причину не попадает."""
    try:
        u = urllib.parse.urlsplit(value)
        user, pw = urllib.parse.unquote(u.username or ""), urllib.parse.unquote(u.password or "")
        where, extra = f"{u.hostname}:{u.port or 5432}", {k for k, _ in urllib.parse.parse_qsl(u.query, True)}
    except ValueError:
        return "строка подключения не разобрана"
    if u.scheme not in ("postgres", "postgresql") or not u.hostname:
        return "нужна строка postgresql://…"
    if user.split(".")[0] != RO_USER and not user.startswith(RO_USER + "_"):
        return f"пользователь базы — не роль {RO_USER} (только SELECT)"
    if len(pw) < PASS_MIN:
        return f"пароль короче {PASS_MIN} знаков"
    if extra - {"sslmode"}:
        return "в строке подключения разрешён только параметр sslmode"
    if hosts is not None and where not in hosts:
        return "узел базы не из hosts записи"
    return None


def load_keys(entry):
    have = O.parse_env(O._env_file(key_file(entry["repo"]), home()) or "")[0]
    out = {}
    for k in entry["keys"]:
        if not have.get(k):
            raise Refused(f"ключа {k} проекта {entry['repo']} нет — владелец: pantheon outside run-allow key "
                          f"{entry['repo']} {k}")
        why = key_problem(have[k], entry["hosts"])
        if why:
            raise Refused(f"ключ {k}: {why}")
        out[k] = have[k]
    return out


def forms(value):
    """Виды, в которых значение может оказаться в выводе: как есть, urlencode, base64 с любого места, hex, JSON."""
    texts = {value, urllib.parse.unquote(value)}
    with contextlib.suppress(ValueError):
        pw = urllib.parse.urlsplit(value).password or ""
        texts |= {pw, urllib.parse.unquote(pw)}
    out = set()
    for t in texts - {""}:
        raw = t.encode()
        hx = raw.hex()
        out |= {raw, urllib.parse.quote(t, safe="").encode(), json.dumps(t)[1:-1].encode(), hx.encode(),
                hx.upper().encode(), raw.hex(" ").encode()}
        for enc in (base64.b64encode, base64.urlsafe_b64encode):
            for shift in range(3):
                body = enc(b"\0" * shift + raw).rstrip(b"=")
                out.add(body[(0, 2, 3)[shift]:len(body) - (1 if (shift + len(raw)) % 3 else 0)])
    return out


def mask(data, keys):
    """Вывод без ключей: каждый кусок от GRAM байт любой формы ключа закрыт меткой <ИМЯ>."""
    names, grams = list(keys), {}
    for n, k in enumerate(names):
        for f in forms(keys[k]):
            for i in range(len(f) - GRAM + 1):
                grams.setdefault(f[i:i + GRAM], n + 1)
    cover = bytearray(len(data))
    for i in range(len(data) - GRAM + 1):
        n = grams.get(data[i:i + GRAM])
        if n:
            cover[i:i + GRAM] = bytes([n]) * GRAM
    out, hits = [], 0
    for m in re.finditer(rb"(.)\1*", bytes(cover), re.S):
        n = m.group(1)[0]
        out.append(f"<{names[n - 1]}>".encode() if n else data[m.start():m.end()])
        hits += bool(n)
    return b"".join(out), hits


# --- сеть и профиль -----------------------------------------------------------------------------------------------

class Tunnels:
    """На каждый host:port записи — слушатель 127.0.0.1:<порт>, который соединяет только с ним. ports — {узел: порт}."""

    def __init__(self, hosts):
        self.ports, self.socks = {}, []
        for h in hosts:
            s = socket.create_server(("127.0.0.1", 0))
            self.socks.append(s)
            self.ports[h] = s.getsockname()[1]
            host, port = h.rsplit(":", 1)
            threading.Thread(target=self._serve, args=(s, (host, int(port))), daemon=True).start()

    def _serve(self, srv, dest):
        while True:
            try:
                a = srv.accept()[0]
            except OSError:
                return
            try:
                b = socket.create_connection(dest, timeout=20)
                b.settimeout(None)
            except OSError:
                a.close()
                continue
            self.socks += [a, b]
            for x, y in ((a, b), (b, a)):
                threading.Thread(target=self._pump, args=(x, y), daemon=True).start()

    @staticmethod
    def _pump(x, y):
        with contextlib.suppress(OSError):
            while data := x.recv(65536):
                y.sendall(data)
        with contextlib.suppress(OSError):
            y.shutdown(socket.SHUT_WR)

    def close(self):
        for s in self.socks:
            with contextlib.suppress(OSError):
                s.shutdown(socket.SHUT_RDWR)
            s.close()


def profile(top, ports=None, store=None):
    """Общий профиль outside и поверх него: запись — только копия и TMPDIR (у установки ещё склад store); ports — запуск с
    ключом: сеть закрыта, кроме этих портов на 127.0.0.1 и unix-сокетов в TMPDIR (IPC tsx)."""
    q, tmp = O._q, os.path.join(top, "t")
    dirs = [os.path.join(top, "c"), tmp] + ([store or home("store")] if ports is None else [])
    lines = [O.profile_text(()), "(deny file-write*)",
             '(allow file-write* (literal "/dev/null") (literal "/dev/dtracehelper") (literal "/dev/tty"))',
             "(allow file-read* file-write* " + " ".join(f"(subpath {q(d)})" for d in dirs) + ")",
             # stat предков копии нужен getcwd и поиску pnpm-workspace.yaml; содержимое файлов остаётся закрытым
             f"(allow file-read-metadata (literal {q(os.path.realpath(O.test_env_dir()))}) (subpath {q(home())}))",
             f"(allow file-read* (literal {q(os.path.join(top, 'preload.cjs'))}))"]
    if ports is not None:
        lines += ["(deny network*)", '(deny mach-lookup (global-name "com.apple.pasteboard.1"))',
                  *[f'(allow network-outbound (remote ip "localhost:{int(p)}"))' for p in ports],
                  f"(allow network-bind network-inbound (local unix-socket (subpath {q(tmp)})))",
                  f"(allow network-outbound (remote unix-socket (subpath {q(tmp)})))"]
    path = os.path.join(top, "install.sb" if ports is None else "run.sb")
    _private(path, "\n".join(lines) + "\n")
    return path


# --- установка и запуск -------------------------------------------------------------------------------------------

def base_env(top, store=None):
    env = O.sandbox_env(os.path.join(top, "t"), "serve")
    env.pop("PANTHEON_STATE", None)
    env.update({"HOME": os.path.join(top, "t"), "CI": "1", "NPM_CONFIG_USERCONFIG": "/dev/null",
                "COREPACK_ENABLE_STRICT": "0", "COREPACK_ENV_FILE": "0",
                "COREPACK_HOME": os.path.join(store or home("store"), "corepack")})
    for k, v in (("manage_package_manager_versions", "false"), ("package_manager_strict", "false")):
        env["npm_config_" + k] = env["pnpm_config_" + k] = v
    return env


def _spawn(argv, prof, cwd, env, out, secs, fds=()):
    """→ (код, причина остановки или ""). Группа и всё, что осталось с папкой в копии, гасятся всегда."""
    note, copy = "", os.path.join(os.path.dirname(prof), "c")
    with open(out, "ab") as fh:
        proc = subprocess.Popen(O.wrap(argv, prof, heavy=False), cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=fh,
                                stderr=fh, pass_fds=fds, start_new_session=True)
    big = []

    def tick():
        if os.path.getsize(out) > OUT_MAX:
            big.append(1)
        return bool(big)
    try:
        code = O.wait_proc(proc, secs, tick)
        if big:
            code, note = 125, f"вывода больше {OUT_MAX // 1024 // 1024} МБ — остановлен"
    except subprocess.TimeoutExpired:
        code, note = 124, f"не уложился в {secs} с — остановлен"
    finally:
        O.kill_group(proc.pid)
        kill_in(copy)
        with contextlib.suppress(subprocess.TimeoutExpired):
            proc.wait(timeout=5)
    return code, note


def kill_in(copy):
    for pid in O.work_procs(copy):
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.kill(pid, signal.SIGKILL)


def install(top, store=None):
    argv = [PNPM, "install", "--frozen-lockfile", "--ignore-scripts", "--ignore-pnpmfile", "--store-dir",
            os.path.join(store or home("store"), "pnpm"), "--package-import-method=clone-or-copy"]
    out = os.path.join(top, "install.out")
    code, note = _spawn(argv, profile(top, store=store), os.path.join(top, "c"), base_env(top, store), out, INSTALL_SEC)
    if code:
        raise Refused(f"зависимости не встали (код {code}{', ' + note if note else ''}): {O.tail(out)[-600:]}")


def key_fd(top, keys):
    """Дескриптор на чтение файла с ключами, которого на диске уже нет."""
    path = os.path.join(top, "k")
    _private(path, json.dumps(keys))
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    os.unlink(path)
    return fd


def execute(top, entry, body, args, keys, store=None):
    copy, pre = os.path.join(top, "c"), os.path.join(top, "preload.cjs")
    shutil.copyfile(os.path.join(os.path.dirname(os.path.abspath(__file__)), "run_env_preload.cjs"), pre)
    cwd = os.path.normpath(os.path.join(copy, entry["app"]))
    env = base_env(top, store)
    env["PATH"] = ":".join([os.path.join(cwd, "node_modules", ".bin"), os.path.join(copy, "node_modules", ".bin"),
                            env["PATH"]])
    tun, fd = Tunnels(entry["hosts"]), key_fd(top, keys)
    try:
        env.update({"NODE_OPTIONS": f'--require "{pre}"', "PANTHEON_RUN_FD": str(fd),
                    "PANTHEON_RUN_TUNNELS": json.dumps(tun.ports)})
        return _spawn(["/bin/sh", "-c", body + ' "$@"', "sh", *args], profile(top, tun.ports.values()), cwd, env,
                      os.path.join(top, "out"), entry["minutes"] * 60, (fd,))
    finally:
        os.close(fd)
        tun.close()


def publish(rid, out, keys):
    """Вычищенный вывод → runs/<ID>.log. → (путь, сколько мест закрыто). Обрезанный конец мог разрубить ключ на кусок
    короче GRAM — последние байты среза не пишутся."""
    with open(out, "rb") as fh:
        data = fh.read(OUT_MAX + 1)
    if len(data) > OUT_MAX:
        data = data[:OUT_MAX - GRAM]
    text, hits = mask(data, keys)
    path, fd = O.new_log(rid)
    with os.fdopen(fd, "wb") as fh:
        fh.write(text)
    return path, hits


def drop(top):
    shutil.rmtree(top, ignore_errors=True)
    if os.path.lexists(top):          # скрипт мог снять права с папок копии
        subprocess.run(["/bin/chmod", "-R", "u+rwX", top], capture_output=True)
        shutil.rmtree(top, ignore_errors=True)
    return not os.path.lexists(top)


# --- проход -------------------------------------------------------------------------------------------------------

def log(rid, req, window, event, **kw):
    O.log_event(id=rid, kind=KIND, event=event, window=window, name=req.get("name"), pr=req.get("pr"), **kw)


def admit(st, req, window):
    """Запись списка для этой заявки или Refused; место в часе занимается до сети и Touch ID — окно ими не зальёт."""
    entry = load_list().get(req["name"])
    if not entry:
        raise Refused(f"«{req['name']}» нет в списке скриптов с ключами — добавляет владелец: {USAGE_ALLOW}")
    if window is not None and window not in entry["windows"]:
        raise Refused(f"окну {window} скрипт «{req['name']}» не разрешён")
    if req.get("args", []) not in entry["args"]:
        raise Refused("такого набора аргументов нет в записи; разрешены: "
                      + "; ".join(" ".join(a) or "без аргументов" for a in entry["args"]))
    now = P.now()
    starts = [t for t in st["starts"].get(req["name"], []) if now - t < 3600]
    if len(starts) >= entry["per_hour"]:
        raise Refused(f"предел {entry['per_hour']} запусков в час у «{req['name']}» исчерпан")
    st["starts"][req["name"]] = starts + [now]
    return entry


def handle(st, qdir, window, rid, req):
    if os.path.lexists(O.root("runs", rid + ".json")):
        log(rid, req, window, "refused", why="повтор ID — итог прежней заявки не тронут")
        return
    st["live"] = {"id": rid, "qdir": qdir}
    save_state(st)
    O.save_result(qdir, rid, {"kind": KIND, "state": "running", "script": req["name"]})
    os.makedirs(home("w"), mode=0o700, exist_ok=True)
    top = tempfile.mkdtemp(dir=home("w"), prefix="")
    res, info, started = {}, {}, None
    try:
        entry = admit(st, req, window)
        save_state(st)
        for d in ("b", "c", "t", "s"):
            os.mkdir(os.path.join(top, d), 0o700)
        os.makedirs(home("store"), mode=0o700, exist_ok=True)
        store = os.path.join(top, "s") if req.get("pr") else None   # код PR общий склад main не пишет
        bare, copy = os.path.join(top, "b"), os.path.join(top, "c")
        if S()._git(bare, "init", "--quiet", "--bare", "--template=").returncode:
            raise Refused("свой репозиторий раннера не создан")
        main, sha = fetch(bare, entry["repo"], req.get("pr"))
        body, pin = fingerprint(entry, bare, sha)
        info = {"repo": entry["repo"], "sha": sha, "pin": pin[:16], "keys": entry["keys"]}
        keys = load_keys(entry)
        main_pin = None if req.get("pr") else pin
        if req.get("pr"):
            with contextlib.suppress(Refused):   # скрипта на main ещё нет — в окне это «изменены»
                main_pin = fingerprint(entry, bare, main)[1]
        consent(st, req, entry, window, body, pin, main_pin, sha)
        checkout(bare, sha, copy)
        install(top, store)
        started, t0 = P.stamp(), time.monotonic()
        log(rid, req, window, "start", **info)
        code, note = execute(top, entry, body, req.get("args", []), keys, store)
        path, hits = publish(rid, os.path.join(top, "out"), keys)
        res = {"state": "done", "code": code, "sha": sha, "started": started, "log": path, "tail": O.tail(path),
               "note": "; ".join(x for x in (note, f"ключ в выводе закрыт: {hits}" if hits else "") if x)}
        log(rid, req, window, "done", code=code, secs=round(time.monotonic() - t0), masked=hits, **info)
    except (Refused, S().Refused) as e:
        res = {"state": "failed", "refused": True, "code": 2, "why": str(e)}
        log(rid, req, window, "refused", why=str(e)[:600], **info)
    except Exception as e:  # текст чужого исключения может нести ключ — наружу только класс
        res = {"state": "failed", "why": f"сбой прохода ({type(e).__name__})", **({"started": started} if started else {})}
        log(rid, req, window, "failed", why=res["why"], **info)
    finally:
        if not drop(top):
            res["note"] = "; ".join(x for x in (res.get("note"), "копия не удалена") if x)
            P.alert_once("run-env-copy", rid, f"outside run --env: копия заявки {rid} не удалена: {top}", "pantheon-tick")
        st["live"] = None
        save_state(st)
    O.save_result(qdir, rid, {"kind": KIND, "script": req["name"], **res})


def recover(st):
    """Прежний проход убит: его заявке — итог, процессы копии погашены, копии удалены (под замком они ничьи)."""
    live = st["live"]
    if isinstance(live, dict) and O.ID_RE.fullmatch(str(live.get("id"))):
        O.save_result(live.get("qdir"), live["id"], {"kind": KIND, "state": "failed", "why": "проход прерван, подай заново"})
        O.log_event(id=live["id"], kind=KIND, event="recovered")
    with contextlib.suppress(OSError):
        for n in os.listdir(home("w")):
            kill_in(home("w", n, "c"))
            drop(home("w", n))
    if live:
        st["live"] = None
        save_state(st)


def cmd_pass():
    if O._in_claude():
        return 2
    with P.lock("outside-run-env", block=False) as got:
        if not got:
            return 0
        recover(load_state())
        for _t, _k, qdir, window, rid, req in O.requests((KIND,), limit=20):
            handle(load_state(), qdir, window, rid, req)
    return 0


# --- команды владельца --------------------------------------------------------------------------------------------

def cmd_allow(args):
    if args in ([], ["list"]):
        try:
            entries = load_list()
        except Refused as e:
            O.err(f"pantheon outside run-allow: {e}")
            return 1
        ok = load_state()["approved"]
        for n, e in sorted(entries.items()):
            print(f"{n}: {e['repo']} {e['app']} {e['script']}; окна {', '.join(e['windows'])}; ключи "
                  f"{', '.join(e['keys'])}; узлы {', '.join(e['hosts'])}; {e['per_hour']}/ч, {e['minutes']} мин; "
                  + ("подтверждён" if n in ok else "ещё не подтверждён"))
        print(f"записей: {len(entries)}")
        return 0
    if (args[0], len(args)) not in (("add", 2), ("rm", 2), ("key", 3)):
        O.err(USAGE_ALLOW)
        return 2
    who = P._plugin_map_mod("owner_tty")
    agent = who.by_agent()
    if agent or not sys.stdin.isatty():
        O.err("pantheon outside run-allow: список и ключи правит владелец в своём терминале, не Claude Code, Codex или "
              "Kimi; ничего не изменено" + (f". {who.HINT}" if agent else ""))
        return 1
    try:
        return {"add": allow_add, "rm": allow_rm, "key": allow_key}[args[0]](*args[1:])
    except (Refused, OSError, UnicodeDecodeError) as e:
        O.err(f"pantheon outside run-allow: {e}; ничего не изменено")
        return 1


def allow_add(path):
    with open(path, encoding="utf-8") as fh:
        new = parse_list(fh.read())
    if not new:
        raise Refused(f"в {path} нет ни одной записи")
    _private(O.root("run-allow.toml"), dump_list({**load_list(), **new}))
    print(f"в списке: {', '.join(sorted(new))}; первый запуск с main — с --approve и Touch ID")
    return 0


def allow_rm(name):
    entries = load_list()
    if name not in entries:
        raise Refused(f"«{name}» нет в списке")
    entries.pop(name)
    _private(O.root("run-allow.toml"), dump_list(entries))
    st = load_state()             # замок не нужен: проход, начатый раньше, вернёт согласие, но записи уже нет
    if st["approved"].pop(name, None):
        save_state(st)
    print(f"убрана запись {name}")
    return 0


def allow_key(repo, name):
    repo = repo.lower()
    if not REPO_RE.fullmatch(repo) or not O.ENV_KEY_RE.fullmatch(name):
        raise Refused("нужно OWNER/REPO и имя переменной")
    try:
        value = getpass.getpass(f"{name} для {repo} — строка роли {RO_USER} (ввод не виден; пусто — убрать): ").strip()
    except (EOFError, KeyboardInterrupt):
        raise Refused("отменено") from None
    why = value and (key_problem(value) or ("кавычка или пробел в строке" if re.search(r"[\s'\"]", value) else None))
    if why:
        raise Refused(f"{name}: {why}")
    keep = [ln for ln in (O._env_file(key_file(repo), home()) or "").splitlines() if not ln.startswith(name + "=")]
    _private(home(key_file(repo)), "\n".join(keep + ([f"{name}='{value}'"] if value else [])) + "\n")
    print(f"{'записан' if value else 'убран'} ключ {name} проекта {repo} (значение не показано)")
    return 0


def main(rest):
    if rest[0] == "run-allow":
        return cmd_allow(rest[1:])
    return cmd_pass() if rest[1:] == ["--env-pass"] else cmd_request(rest[1:])
