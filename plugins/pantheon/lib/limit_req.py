"""Разрешение на расход сверх линии недели по «да» владельца — без ручной правки schedule.toml (metis-1459).

  pantheon limit request --pct N --until "ГГГГ-ММ-ДД[ ЧЧ:ММ]" --target <направление>[,…] [--runs N] --why "зачем"
  pantheon limit status

Слово владельца 29.11 18:04 «нужно чтобы автоматически было»: Зевс записал [limits.allow] по словам владельца в чате,
а decision с target открывает запуск только по ответу на вопрос «[limit-…]» (metis-1285), и окно не поднялось. Теперь
Зевс подаёт заявку одной командой: она сама даёт номер limit-…, строку вопроса и варианты. Владелец отвечает «да» в
окне вопросов (или выбором варианта в чате) — разрешение действует сразу, без правки файла: night.allow_read берёт его,
когда в schedule.toml нет действующей записи [limits.allow]. Согласие — только запись хука в owner-log/zeus.md на этот
вопрос «[id] …» (P.consent_found, как у brew; текст вопроса не сверяется — п. 1.3 плана трения, 13.12); текст заявки
согласием не считается. Заявка без «да»
старше суток и разрешение после until не действуют; «да», данное позже суток после заявки, тоже не действует — нужна
новая заявка (metis-1552). Данное вовремя «да» действует до until. status при исчерпанных запусках пишет «взято N из M»,
а не «действует» (metis-1560).
"""
import contextlib
import hashlib
import json
import os
import re
import secrets
import stat
import sys

P = None  # модуль pantheon — ставит night._limit_req()


def set_core(mod):
    global P
    P = mod


ID_RE = re.compile(r"limit-[0-9a-f]{32}")   # 38 знаков: answers.QID — до 41


def bind(req):
    """Хвост номера — sha256 содержимого заявки (всё, кроме id и created; nonce — для разных номеров; 32 hex = 128 бит, подбор пары под один хвост недостижим): «да» по [id]
    без сверки текста (п. 1.3) держится за содержимое — правка файла после «да» номер не сохранит (PR #622)."""
    body = {k: v for k, v in req.items() if k not in ("id", "created")}
    return hashlib.sha256(json.dumps(body, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:32]
TARGET_RE = re.compile(r"[a-z][a-z0-9]{0,30}(?:-[a-z0-9]{1,30}){0,3}")
REQ_TTL = 24 * 3600
USAGE = ('pantheon limit request --pct N --until "ГГГГ-ММ-ДД[ ЧЧ:ММ]" --target <направление>[,…] [--runs N] '
         '--why "зачем" | status')
FLAGS = ("--pct", "--until", "--target", "--runs", "--why")


def E():  # noqa: N802 — owner_edit.py: why_ok, one_line, plain_ok_text
    return P.owner_edit_mod()


def err(text, code=2):
    print(text, file=sys.stderr)
    return code


SUB = "limit-req"


def qdir():
    """Папка заявок — STATE/hq-rw/limit-req: окно Зевса пишет только туда (metis-1481, как start-req)."""
    return P.path(P.HQ_RW, SUB)


def old_qdir():
    """Прежняя папка STATE/limit-req (до metis-1481): заявки в ней читаются, пока не истекли; новые не пишутся."""
    return P.path(SUB)


def question(req):
    """Строка вопроса окну вопросов — одна, без знаков Markdown («%» — словом); «[id]» в начале — по нему ищется ответ."""
    runs = f", не больше {req['runs']} запусков" if req.get("runs") else ""
    return (f"[{req['id']}] Разрешить расход до {num(req['pct'])} процентов недели до {req['until']} только для "
            f"{', '.join(req['targets'])}{runs} (сверх линии темпа и потолка)? Зачем: {req['why']}")


def num(x):
    return str(int(x)) if float(x).is_integer() else str(x)


def valid(req, night):
    """Заявка из файла — по тем же правилам, что запись [limits.allow]; кривая — None."""
    try:
        ok = (isinstance(req, dict) and ID_RE.fullmatch(str(req.get("id"))) is not None
              and isinstance(req.get("pct"), (int, float)) and not isinstance(req["pct"], bool) and 0 < req["pct"] <= 100
              and isinstance(req.get("until"), str) and isinstance(req.get("targets"), list) and req["targets"]
              and all(isinstance(x, str) and TARGET_RE.fullmatch(x) for x in req["targets"])
              and (req.get("runs") is None or (isinstance(req["runs"], int) and not isinstance(req["runs"], bool)
                                               and req["runs"] >= 1))
              and isinstance(req.get("why"), str) and E().why_ok(req["why"])
              and isinstance(req.get("created"), (int, float)) and req["id"] == "limit-" + bind(req))
        if ok:
            night._cap_moment(req["until"])
        return req if ok else None
    except (ValueError, TypeError, OverflowError, OSError):
        return None


def load_all(night):
    out, seen = [], set()
    for d in (qdir(), old_qdir()):  # новая папка первой: заявка с тем же id из старой не дублируется
        with contextlib.suppress(OSError):
            for n in sorted(os.listdir(d)):
                if not n.endswith(".json"):
                    continue
                with contextlib.suppress(OSError, ValueError):
                    req = valid(_read(d, n), night)
                    if req and n == req["id"] + ".json" and req["id"] not in seen:
                        seen.add(req["id"])
                        out.append(req)
    return out


def _read(d, n):
    """JSON из файла папки заявок: ссылка, не обычный файл, чужой или с жёсткой ссылкой — ValueError (не читается)."""
    try:
        fd = os.open(os.path.join(d, n), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as e:
        if e.errno in P.HQ_BAD_ERRNO:
            raise ValueError(f"{n}: ссылка или не файл") from None
        raise
    with os.fdopen(fd, encoding="utf-8") as fh:
        st = os.fstat(fh.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_uid != os.getuid():
            raise ValueError(f"{n}: не обычный файл или чужой")
        return json.load(fh)


def said(req):
    """«yes» — «да» владельца у Зевса на вопрос «[id] …», не раньше заявки и не позже REQ_TTL после неё; «late» — «да»
    только на просроченную заявку (metis-1552), не действует; «no» — другой ответ (в любой срок); None — ответа нет.
    Текст вопроса не сверяется (п. 1.3 плана трения, решение владельца 13.12): заявка после подачи не меняется, [id]
    её и называет, а пересказ Зевса не должен стоить нового круга. Журнал не читается — ConsentLogError наружу."""
    days = min(30.0, max(0.1, (P.now() - req["created"]) / 86400 + 0.01))
    found = [(t, h, b) for t, h, b in P.consent_found(req["id"], days)[0]
             if h.endswith(" у Зевса") and t >= int(req["created"])]
    state = None
    for t, _, body in found:  # позднее «да» не открывает ничего нового, но и вовремя данное не снимает
        if not P.consent_is_yes(body):
            state = "no"
        elif t <= req["created"] + REQ_TTL:
            state = "yes"
        elif state != "yes":
            state = "late"
    return state


def granted(t, night):
    """Действующее разрешение по заявке с «да» владельца → {"pct", "until", "targets", "decision", "runs"} или None.
    Из нескольких — последнее по времени заявки."""
    best = None
    for req in load_all(night):
        end = night._cap_moment(req["until"])[1]
        if t >= end:
            continue
        try:
            if said(req) != "yes":
                continue
        except P.ConsentLogError:
            return None
        if req.get("runs") and night.limit_runs().runs_out(req["id"], req["runs"]):
            continue
        if best is None or req["created"] > best[0]:
            best = (req["created"], {"pct": float(req["pct"]), "until": end, "targets": tuple(req["targets"]),
                                     "decision": req["id"], "runs": req.get("runs")})
    return best[1] if best else None


def cmd_request(args, night):
    prog = "pantheon limit request"
    role = os.environ.get("PANTHEON_ROLE") or ""
    if role not in ("", "hq"):
        return err(f"{prog}: отказ — окно роли ({role}); разрешение на расход просит Зевс у владельца")
    kv, i = {}, 0
    while i < len(args):
        a = args[i]
        if a not in FLAGS or a in kv or i + 1 >= len(args):
            return err(f"{prog}: отказ — {a!r}: флаги {', '.join(FLAGS)}, у каждого одно значение\n{USAGE}")
        kv[a] = args[i + 1]
        i += 2
    try:
        pct = float(kv.get("--pct", ""))
        runs = int(kv["--runs"]) if "--runs" in kv else None
    except ValueError:
        return err(f"{prog}: отказ — --pct и --runs числа")
    until = " ".join(kv.get("--until", "").split())
    targets = [x.strip() for x in kv.get("--target", "").split(",") if x.strip()]
    why = " ".join(kv.get("--why", "").split())
    req = {"pct": int(pct) if pct.is_integer() else pct, "until": until, "targets": targets, "runs": runs,
           "why": why, "nonce": secrets.token_hex(8), "created": P.now()}
    req = {"id": "limit-" + bind(req), **req}
    if not why or not targets or not until or valid(req, night) is None:
        return err(f"{prog}: отказ — нужны --pct от 0 до 100, --until датой, --target именами направлений, --why до "
                   f"{E().WHY_MAX} знаков без невидимых; --runs — целое от 1\n{USAGE}")
    if P.now() >= night._cap_moment(until)[1]:
        return err(f"{prog}: отказ — until уже прошёл")
    q = question(req)
    if not E().plain_ok_text(q):
        return err(f"{prog}: отказ — в --why знаки Markdown, окну вопросов вопрос не годится; перепиши словами")
    try:
        P.hq_put(SUB, req["id"] + ".json", json.dumps(req, ensure_ascii=False, indent=1))
    except OSError as e:  # UnsafeFile — тоже OSError
        return err(f"{prog}: заявку не записать ({e})", 3)
    print(f"заявка {req['id']}. {E().ZEUS_ONLY}\nВопрос Зевсу окном вопросов (AskUserQuestion), строкой целиком:\n  {q}\n"
          f"Варианты: «А — Да, разрешить» и «Б — Нет». После «да» разрешение действует само, schedule.toml не правь;\n"
          f"проверка — pantheon night status (строка «Разрешение до даты»), pantheon limit status.")
    return 0


def cmd_status(night):
    rows = []
    for req in load_all(night):
        try:
            s = said(req)
        except P.ConsentLogError as e:
            s = f"журнал не читается ({e})"
        state = {"yes": "действует" if P.now() < night._cap_moment(req["until"])[1] else "истекло",
                 "no": "владелец не дал «да»",
                 "late": "«да» позже суток после заявки — не действует, нужна новая заявка", None: "ждёт «да»"}.get(s, s)
        if s is None and P.now() - req["created"] > REQ_TTL:
            state = "без ответа больше суток — не действует"
        if state == "действует" and req.get("runs"):
            n = night.limit_runs().taken(req["id"])
            if n is None:
                state = "счёт запусков не читается — новых запусков нет"
            elif n >= req["runs"]:
                state = f"взято {n} из {req['runs']} — новых запусков нет"
        rows.append(f"{req['id']}  {state}  до {num(req['pct'])} % до {req['until']}  {', '.join(req['targets'])}")
    print("\n".join(rows) if rows else "заявок на разрешение расхода нет")
    return 0


def main(rest, night):
    if rest[:1] == ["request"]:
        return cmd_request(rest[1:], night)
    if rest == ["status"]:
        return cmd_status(night)
    return err(USAGE)
