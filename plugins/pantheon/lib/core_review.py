"""Пантеон: pantheon gate core-review off|on|status — переключатель ревью ядра (metis-1445, решение владельца 29.11).

Пока переключатель в силе, шлюзы слияния (guard merge_gate.py и проход владельца merge.py) не требуют двух «принять»
argus на Opus у PR ядра latark/agent-kit; остальное в силе: тесты или CI, один --match-head-commit, [merge_repos],
Touch ID владельца, запрет --auto. Каждое такое слияние — строка STATE/logs/merge-unreviewed.jsonl и тревога.

Источник — раздел [merge_core_review] в ~/.claude/pantheon/policy.toml:
    off_until = "ГГГГ-ММ-ДДTЧЧ:ММ"   # местное время, не дальше 7 дней от сейчас
    decision = "[id]"                # решение владельца, по которому ревью отложено
Команды off и on файл не пишут: кладут заявку owner-edit, применяет её плановый проход по «да» владельца на вопрос
с [id] или по Touch ID (как `pantheon policy set`). Разбор срока — merge.core_review_off, тот же, что у шлюзов.

P — модуль pantheon: его ставит загрузчик pantheon._attach до выполнения этого файла.
"""
import sys
import tomllib
from datetime import datetime

__all__ = ["gate_cmd"]

USAGE = ("pantheon gate core-review off --until ГГГГ-ММ-ДДTЧЧ:ММ --decision <id> [--task ID] [--why \"зачем\"] | "
         "pantheon gate core-review on [--task ID] [--why \"зачем\"] | pantheon gate core-review status")
TASK = "metis-1445"


def _err(text, code=2):
    print(text, file=sys.stderr)
    return code


def drop_section(old, section):
    """policy.toml без раздела [section] (его заголовка и строк до следующего заголовка). Прочий текст как был;
    раздела нет — None. Итог сверяется целиком: равен старому без этого раздела, иначе — ValueError."""
    lines = old.splitlines(keepends=True)
    oe = P.owner_edit_mod()
    head = next((i for i, ln in enumerate(lines)
                 if (m := oe.HEADER_RE.fullmatch(ln.rstrip("\n"))) and m[1].replace(" ", "") == section), None)
    if head is None:
        return None
    end = next((i for i in range(head + 1, len(lines)) if lines[i].lstrip().startswith("[")), len(lines))
    while head > 0 and not lines[head - 1].strip():
        head -= 1
    new = "".join(lines[:head] + (["\n"] if head and end < len(lines) else []) + lines[end:])
    want = tomllib.loads(old)
    want.pop(section, None)
    if tomllib.loads(new) != want:
        raise ValueError(f"после удаления [{section}] файл отличается не только им — правьте через owner-edit propose")
    return new


def _status():
    M = P.merge_mod()
    sec = M.policy_doc().get(M.CORE_REVIEW_SECTION)
    off = M.core_review_now()
    if off is not None:
        print(f"ревью ядра отложено до {off['until']} (решение {off['decision']}, {TASK}): PR ядра "
              f"{', '.join(M.CORE_REVIEW_REPOS)} сливаются без «принять» argus, но с тестами или CI и Touch ID; "
              f"каждое слияние — в logs/{M.CORE_REVIEW_JOURNAL}")
    elif sec is None:
        print("ревью ядра в силе: раздела [merge_core_review] в policy.toml нет")
    else:
        print(f"ревью ядра в силе: [merge_core_review] не действует ({sec!r}) — срок прошёл, дальше 7 дней или поле "
              "не по образцу «ГГГГ-ММ-ДДTЧЧ:ММ»")
    return 0


def gate_cmd(rest):
    """pantheon gate core-review …: off и on — заявка owner-edit на policy.toml, status — состояние."""
    if rest[:1] != ["core-review"] or len(rest) < 2 or rest[1] not in ("off", "on", "status"):
        return _err("вызов: " + USAGE)
    act, args = rest[1], rest[2:]
    if act == "status":
        return _status() if not args else _err("вызов: " + USAGE)
    oe, M = P.owner_edit_mod(), P.merge_mod()
    prog = f"pantheon gate core-review {act}"
    try:
        pos, kv = oe.parse_opts(args, ("--until", "--decision", "--task", "--why") if act == "off" else
                                ("--task", "--why"))
    except ValueError as e:
        return _err(f"{prog}: {e}")
    task = kv.get("--task", TASK)
    if pos or not oe.TASK_RE.fullmatch(task):
        return _err("вызов: " + USAGE)
    why = " ".join(kv.get("--why", "").split())
    if len(why) > oe.WHY_MAX or oe.hidden_at(why, ""):
        return _err(f"{prog}: отказ — --why длиннее {oe.WHY_MAX} знаков или с невидимым знаком")
    try:
        cur = oe.read_target(oe.POLICY_REL)
        try:
            old = cur.decode("utf-8")
        except UnicodeDecodeError:
            raise oe.Refuse(f"~/{oe.POLICY_REL}: не UTF-8")
        if act == "on":
            try:
                new = drop_section(old, M.CORE_REVIEW_SECTION)
            except (ValueError, tomllib.TOMLDecodeError) as e:
                raise oe.Refuse(str(e))
            if new is None:
                print("ревью ядра уже в силе: раздела [merge_core_review] в policy.toml нет — править нечего")
                return 0
            why = why or "вернуть ревью ядра: два «принять» argus на Opus"
        else:
            until, decision = kv.get("--until", ""), kv.get("--decision", "")
            if not until or not decision:
                return _err("вызов: " + USAGE)
            if not M.CORE_REVIEW_DECISION.fullmatch(decision):
                raise oe.Refuse(f"--decision {decision[:40]!r} не по образцу: номер решения, например [metis-1445]")
            if M.core_review_off({M.CORE_REVIEW_SECTION: {"off_until": until, "decision": decision}},
                                 P.now()) is None:
                raise oe.Refuse(f"--until {until[:40]!r}: нужен срок «ГГГГ-ММ-ДДTЧЧ:ММ» местного времени позже "
                                f"сейчас ({datetime.fromtimestamp(P.now()).strftime('%Y-%m-%dT%H:%M')}) и не "
                                f"дальше {M.CORE_REVIEW_MAX // 86400} дней")
            new = oe.policy_text(old, M.CORE_REVIEW_SECTION, "off_until", [until])
            new = oe.policy_text(new, M.CORE_REVIEW_SECTION, "decision", [decision])
            why = why or f"ревью ядра отложить до {until} (решение {decision})"
    except oe.Refuse as e:
        return _err(f"{prog}: отказ — {e}")
    return oe._propose(oe.POLICY_REL, new, task, why, prog, cur)
