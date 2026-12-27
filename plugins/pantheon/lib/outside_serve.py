"""Стадии запуска `pantheon outside serve` и продление живого сервера (metis-1667; вынесено из outside.py).

Стадия — «копия», «установка», «сборка», «ожидание порта», «снятие копии»: проход пишет её в итог заявки вместе с
последней строкой журнала (без значений ключей), `status` и ответ `stop` называют, что идёт и сколько. Сборку от
ожидания порта отличает журнал: команда сервера одна (`next build && next start`), своих границ у неё нет.

`pantheon outside extend ID [--minutes N] [--wait С]` — добавить минуты живому серверу без новой сборки. Окну STATE
закрыт, поэтому команда кладёт <ID>.extend в свою папку заявок, а исполняет проход серверов (extended из sweep). Он
читает метку только из папки заявки сервера и из очереди терминала владельца — чужое окно продлить не может. Всего с
подъёма сервер живёт не больше SERVE_MAX минут."""
import json
import os
import re
import secrets
import time

P = None  # модуль pantheon — ставит set_core()
O = None  # модуль outside

USAGE = "pantheon outside extend ID [--minutes N] [--wait С]"
CHUNK = 128 * 1024   # конца журнала читаем столько: вырезаем ключи из всего куска и только потом режем до хвоста
LAST_CHARS = 200
BUILD_RE = re.compile(r"(?i)creating an optimized production build|building (client environment )?for production"
                      r"|\b(next|vite|astro|nuxt|tsc|webpack|turbo)( run)? build\b")
UP_RE = re.compile(r"(?i)\bready in\b|\blocal:\s|listening (on|at)\b|started server|\((static|dynamic)\)\s")


def set_core(p, o):
    global P, O
    P, O = p, o


def _clean(log, keys):
    """Конец журнала без значений ключей (O.redact); нет файла — ''."""
    try:
        with open(log, "rb") as fh:
            fh.seek(0, 2)
            fh.seek(max(0, fh.tell() - CHUNK))
            text = fh.read().decode("utf-8", "replace")
    except OSError:
        return ""
    return O.redact(text, keys)


def phase(text):
    """«сборка» или «ожидание порта» — по последней метке журнала. Строки-эхо команды («$ …», «> …») не в счёт."""
    for ln in reversed(text.splitlines()):
        if ln.lstrip().startswith(("$ ", "> ")):
            continue
        if UP_RE.search(ln):
            break
        if BUILD_RE.search(ln):
            return "сборка"
    return "ожидание порта"


def dur(sec):
    m, s = divmod(max(0, int(sec)), 60)
    return f"{m} мин {s} с" if m else f"{s} с"


class Stage:
    """Стадия идущей заявки serve. show(имя, итог) — войти в стадию и записать итог; tick() — из цикла ожидания."""

    def __init__(self, qdir, rid, log, keys, res):
        self.qdir, self.rid, self.log, self.keys = qdir, rid, log, keys   # keys — вызываемое: ключи читаются позже
        self.name, self.since, self.res, self.shown = None, 0.0, {}, None
        self.show("копия", res)

    def tail(self):
        return "\n".join(_clean(self.log, self.keys()).splitlines()[-O.TAIL_LINES:])[-O.TAIL_CHARS:]

    def _last(self, text):
        return next((ln.strip()[:LAST_CHARS] for ln in reversed(text.splitlines()) if ln.strip()), "")

    def _publish(self, last):
        if self.shown != (self.name, last, self.res):
            self.shown = (self.name, last, self.res)
            O.save_result(self.qdir, self.rid, {**self.res, "stage": self.name, "stage_since": self.since,
                                                **({"last": last} if last else {})})

    def _enter(self, name):
        if name != self.name:
            self.name, self.since = name, P.now()

    def show(self, name, res):
        self._enter(name)
        self.res = res
        self._publish(self._last(_clean(self.log, self.keys())))

    def tick(self):
        text = _clean(self.log, self.keys())
        if self.name in ("сборка", "ожидание порта"):
            self._enter(phase(text))
        self._publish(self._last(text))

    def end(self, why):
        """Запуск не удался (why) или отменён (''): → (поля стадии для итога, why со стадией). До конца уборки копии
        в итоге — stopping."""
        self.tick()
        out = {"stage": self.name, "stage_sec": int(P.now() - self.since),
               **({"last": self.shown[1]} if self.shown[1] else {})}
        self.show("снятие копии", {**self.res, "state": "stopping"})
        return out, why and f"{why} — стадия: {out['stage']}, шла {dur(out['stage_sec'])}"


def stage_text(res):
    """Строки стадии для show(); '' — стадии в итоге нет. У конченой заявки сама стадия — уже в «причине»."""
    if not res.get("stage"):
        return ""
    over = "stage_sec" in res
    out = "" if over and res.get("state") == "failed" else (
        f"стадия: {res['stage']}, {'шла' if over else 'идёт'} "
        f"{dur(res['stage_sec'] if over else P.now() - res.get('stage_since', P.now()))}\n")
    return out + (f"последняя строка журнала: {res['last']}\n" if res.get("last") else "")


def doing(res):
    """«; идёт: …» для ответа stop, '' — стадии нет."""
    text = stage_text(res or {}).strip().replace("\n", "; ")
    return f"; {text}" if text else ""


def still_up(rid, res, wait):
    """Ответ stop, когда за wait с заявка не кончилась."""
    head = (f"{rid}: за {wait} с не кончилось{doing(res)}" if (res or {}).get("stage")
            else f"{rid}: за {wait} с не погас (состояние: {(res or {}).get('state', '?')})")
    return f"{head} — «стоп» лежит, проход погасит его на следующем круге; итог: pantheon outside status {rid}"


def wait_port(proc, port, secs, tick):
    """Ждать порт сервера secs с; не открылся — RuntimeError с причиной, «стоп» (tick) — Cancelled. В servers() сервера
    ещё нет, поэтому лимит памяти дерева проверяется здесь (metis-1604): сборка перед стартом бывает долгой."""
    last = time.monotonic()
    deadline = last + secs
    while time.monotonic() < deadline and proc.poll() is None and not O.port_open(port):
        time.sleep(0.5)
        if time.monotonic() - last >= O.SWEEP_EVERY:
            last = time.monotonic()
            if tick():
                raise O.Cancelled
            mb = O.tree_mb(proc.pid, O.ps_table())
            if mb > O.SERVER_MEM_MB:
                raise O.OverMemory(mb)
    if proc.poll() is not None or not O.port_open(port):
        raise RuntimeError(f"сервер вышел с кодом {proc.returncode}" if proc.poll() is not None
                           else f"порт {port} не открылся за {secs} с")


# --- продление ----------------------------------------------------------------------------------------------------

def _take_mark(qdir, rid):
    """Текст метки <ID>.extend из папки qdir и снять её; None — метки нет или её уже взял другой проход."""
    dfd = O._open_dir(qdir)
    if dfd is None:
        return None
    try:
        text = O._read_in(dfd, rid + ".extend")
        return text if text is not None and O._take_in(dfd, rid + ".extend") else None
    finally:
        os.close(dfd)


def _apply(s, req, t):
    """Добавить минуты записи сервера s → (удалось, ответ)."""
    add = req.get("minutes")
    if type(add) is not int or add < 1:
        return False, "минуты — целое число от 1"
    if not s.get("begun"):
        return False, "сервер поднят прежней версией прохода — продлить нельзя, подай serve заново"
    cap = s["begun"] + O.SERVE_MAX * 60
    new = min(max(float(s.get("until") or 0), t) + add * 60, cap)
    if new <= float(s.get("until") or 0):
        return False, f"предел {O.SERVE_MAX} мин с подъёма уже выбран — сервер до {P.stamp(s['until'])}"
    cut = f" (предел {O.SERVE_MAX} мин с подъёма)" if new == cap else ""
    s["until"] = new
    return True, f"сервер продлён до {P.stamp(new)}{cut}, сборка не повторяется"


def _answer(rid, s, nonce, ok, text):
    res = P.read_json(O.root("runs", rid + ".json"), None) or {"state": "serving", "kind": "serve"}
    res = {k: v for k, v in res.items() if k not in ("id", "updated", "qdir", "lane")}
    res.update({"until": P.stamp(s.get("until") or 0), "extend": {"n": nonce, "ok": ok, "text": text}})
    O.save_result(s.get("qdir"), rid, res)
    O.log_event(id=rid, kind="extend", ok=ok, why=text)


def extended(srv, t):
    """Исполнить метки «продлить» живых серверов srv (из sweep, до проверки срока). → srv."""
    for rid, s in srv.items():
        for qdir in dict.fromkeys(q for q in (s.get("qdir"), O.root("queue")) if q):
            text = _take_mark(qdir, rid)
            if text is None:
                continue
            req = O._parse(text)
            req = req if isinstance(req, dict) else {}
            ok, answer = _apply(s, req, t)
            O.save_servers(srv)
            _answer(rid, s, req.get("n"), ok, answer)
    return srv


def _args(args):
    """→ (ID, минуты, ждать с) или None — разбор не удался."""
    f = O._flags(args[1:], {"--minutes", "--wait"}) if args and O.ID_RE.fullmatch(args[0]) else None
    if f is None:
        return None
    try:
        add, wait = int(f.get("--minutes", O.SERVE_MIN)), int(f.get("--wait", O.STOP_WAIT))
    except ValueError:
        return None
    return (args[0], add, max(0, min(wait, O.WAIT_MAX))) if 1 <= add <= O.SERVE_MAX else None


def cmd_extend(args):
    parsed = _args(args)
    if not parsed:
        O.err(f"{USAGE} (N — от 1 до {O.SERVE_MAX})")
        return 2
    rid, add, wait = parsed
    q = O.own_qdir()
    s = O.servers().get(rid)
    if not s:
        O.err(f"{rid}: живого сервера нет — продлевать нечего (pantheon outside status {rid})")
        return 1
    if q != O.root("queue") and os.path.realpath(s.get("qdir") or "") != os.path.realpath(q):
        O.err(f"{rid}: заявка не из этого окна — продлить её может только окно, подавшее заявку, или владелец")
        return 1
    nonce = secrets.token_hex(4)
    try:
        dfd = O._open_dir(q, create=True)
        if dfd is None:
            raise OSError(f"{q} — не папка")
        try:
            O._write_in(dfd, rid + ".extend", json.dumps({"n": nonce, "minutes": add}))
        finally:
            os.close(dfd)
    except OSError as e:
        O.err(O.cant_write("«продлить» не записать", e))
        return 1
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        time.sleep(0.5)
        res = O.load_result(s.get("qdir"), rid) or P.read_json(O.root("runs", rid + ".json"), None) or {}
        got = res.get("extend") or {}
        if got.get("n") == nonce:
            print(f"{rid}: {got.get('text')}")
            return 0 if got.get("ok") else 1
    print(f"{rid}: «продлить» записан, проход его ещё не исполнил — итог: pantheon outside status {rid}")
    return 75
