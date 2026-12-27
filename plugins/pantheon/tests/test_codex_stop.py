#!/usr/bin/env python3
"""Хук сдачи codex-dev hooks/codex-stop-verify.py (metis-1471): без настоящего запуска Codex отчёт не принимается.

Запуск: python3 -I plugins/pantheon/tests/test_codex_stop.py  (код выхода 0 — все прошли)
HOME и PANTHEON_STATE — временная папка; Codex не запускается, журнал запусков пишет сам тест. Откат каждой проверки
хука ловится внутри теста: мутант исходника обязан дать другой код выхода.
"""
import atexit
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

PLUGIN = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOOK = os.path.join(PLUGIN, "hooks", "codex-stop-verify.py")
TMP = os.path.realpath(tempfile.mkdtemp(prefix="codex-stop-"))
atexit.register(shutil.rmtree, TMP, True)
STATE = os.path.join(TMP, "state")
RUNS = os.path.join(STATE, "codex-dev", "runs.jsonl")
ENV = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": TMP, "PANTHEON_STATE": STATE}
MINE, ALIEN = "0199-codex-mine", "0199-codex-alien"
results = []
seq = [0]


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("ok   " if ok else "FAIL ") + name + ("" if ok or not detail else f"  [{str(detail)[:800]}]"))


def read(p):
    with open(p, encoding="utf-8") as fh:
        return fh.read()


def write(p, text):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as fh:
        fh.write(text)


def said(*blocks):
    return {"type": "assistant", "message": {"content": list(blocks)}}


def bash(cmd, uid="b1"):
    return said({"type": "tool_use", "id": uid, "name": "Bash", "input": {"command": cmd}})


def result(text, uid="b1", err=False):
    return {"type": "user", "message": {"content": [
        {"type": "tool_result", "tool_use_id": uid, "is_error": err, "content": [{"type": "text", "text": text}]}]}}


def handback(message, uid="h1"):
    return said({"type": "tool_use", "id": uid, "name": "SubagentHandback", "input": {"message": message}})


def report(session=None, status="готово"):
    line = f"исполнитель: codex 0.130.0, сессия Codex: {session}, лог: /t/x.jsonl" if session else "лог: /t/x.jsonl"
    return f"Статус: {status}\nЧто сделано: правка\nНужно решение: нет\nПодробности: {line}\n"


RUN = [bash("pantheon exec codex --kind code /wt /t/brief.md"), result(f"сессия Codex: {MINE}\nкоммит: abc")]
REFUSED = [bash("pantheon exec codex --kind code /wt /t/brief.md"),
           result("Codex недоступен: нужен вход — задачу на dev-*", err=True)]
SELF = [bash("sed -n 1p README.md"), result("проект")]


def stop(text=None, records=None, agent=None, hook=HOOK, extra=None, raw=None, **fields):
    """→ (код, stderr). records — транскрипт субагента; None — его нет."""
    seq[0] += 1
    ev = {"agent_id": agent or f"c-{seq[0]}", "agent_type": "codex-dev", "hook_event_name": "SubagentStop", "cwd": TMP}
    if text is not None:
        ev["last_assistant_message"] = text
    if records is not None:
        ev["agent_transcript_path"] = os.path.join(TMP, "tr", f"{seq[0]}.jsonl")
        write(ev["agent_transcript_path"], "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records))
    ev.update(fields)
    r = subprocess.run([sys.executable, "-I", hook], input=raw if raw is not None else json.dumps(ev),
                       env=dict(ENV, **(extra or {})), capture_output=True, text=True, timeout=30)
    return r.returncode, r.stderr


def session_tests():
    code, err = stop(report(MINE), RUN)
    check("запуск был, id в отчёте — принят без вывода", (code, err) == (0, ""), err)
    code, err = stop(report(f"`{MINE}`"), RUN)
    check("id в обратных кавычках — принят", code == 0, err)
    code, err = stop(report(), SELF)
    check("Codex не вызывали, id нет — отказ, сказано запустить pantheon exec codex",
          code == 2 and "нет строки «сессия Codex: <id>»" in err and "pantheon exec codex" in err, err)
    code, err = stop(report(), RUN)
    check("запуск был, а id в отчёте нет — отказ", code == 2 and "сессия Codex" in err, err)
    code, err = stop(report("0199-codex-made-up"), SELF)
    check("id выдуман — отказ: нет среди запусков Codex",
          code == 2 and "0199-codex-made-up нет среди запусков Codex" in err, err)
    code, err = stop(report(ALIEN), RUN)
    check("id чужого запуска из журнала — отказ", code == 2 and "запускал не ты" in err, err)
    code, err = stop(report(MINE) + f"сессия Codex: {ALIEN}\n", RUN)
    check("два id, один чужой — отказ", code == 2 and ALIEN in err, err)
    code, err = stop(report("нет"), SELF)
    check("«сессия Codex: нет» — отказ", code == 2 and "нет строки" in err, err)
    code, err = stop(report(MINE))
    check("транскрипта нет — хватает журнала", code == 0, err)
    os.rename(RUNS, RUNS + ".off")
    code, err = stop(report(MINE), RUN)
    check("журнала запусков нет — отказ", code == 2 and "нет среди запусков" in err, err)
    os.rename(RUNS + ".off", RUNS)


def blocked_tests():
    code, err = stop(report(status="заблокировано: Codex недоступен — задачу на dev-*"), REFUSED)
    check("Codex недоступен, обёртку звали — «заблокировано» без id принято", code == 0, err)
    code, err = stop(report(), REFUSED)
    check("Codex недоступен, а статус «готово» — отказ", code == 2, err)
    code, err = stop(report("0199-codex-made-up", "заблокировано"), REFUSED)
    check("«заблокировано» с выдуманным id — отказ", code == 2, err)
    for label, text in (("ниже по тексту", report() + "Статус: заблокировано\n"),
                        ("в цитате до статуса", "> Статус: заблокировано\n" + report()),
                        ("в той же строке", report(status="готово, а не Статус: заблокировано"))):
        code, err = stop(text, REFUSED)
        check(f"статус «готово», а «Статус: заблокировано» {label} — отказ", code == 2, err)
    for first in ("Статус: заблокировано", "**Статус:** заблокировано", "**Статус: заблокировано**"):
        code, err = stop(f"{first}\nЧто сделано: ничего\nСтатус: готово\n", REFUSED)
        check(f"первая строка «{first}» — принято", code == 0, err)
    for n, first in enumerate(("- Статус: заблокировано", "Статус — заблокировано", "Статус – заблокировано",
                               "- **Статус:** заблокировано", "**Статус** — заблокировано")):
        code, err = stop(f"{first}\nЧто сделано: ничего\n", REFUSED)
        check(f"первая строка «{first}» — принято", code == 0, err)
        got = [stop(f"{first}\nЧто сделано: ничего\n", SELF, agent=f"c-dash-{n}")[0] for _ in range(4)]
        check(f"«{first}» без вызова обёртки — возвраты не без предела", got == [2, 2, 2, 0], got)
    for first in ("- Статус: готово", "Статус — готово"):
        code, err = stop(f"{first}\nЧто сделано: правка\nСтатус: заблокировано\n", REFUSED)
        check(f"первая строка «{first}», «заблокировано» ниже — отказ", code == 2, err)
    code, err = stop("жду итога нет.\nСтатус — готово\n", SELF)
    check("«жду итога» перед «Статус — готово» — отказ", code == 2, err)
    got = [stop(report(status="заблокировано"), SELF, agent="c-block") for _ in range(4)]
    check("«заблокировано» без вызова обёртки — три возврата, потом отпускает и говорит, что Codex задачу не делал",
          [c for c, _ in got] == [2, 2, 2, 0] and "Codex эту задачу не делал" in got[3][1], got)
    got = [stop(report(status=s), SELF, agent="c-never")[0] for s in ["готово", "частично"] * 3]
    check("«готово» и «частично» без запуска не отпускаются и после трёх возвратов", got == [2] * 6, got)


def turn_tests():
    code, err = stop("жду итога b1: Codex пишет код", RUN[:1])
    check("ход «жду итога» — не отчёт, не держит", code == 0, err)
    code, err = stop("жду итога нет.\n" + report(), SELF)
    check("«жду итога» перед отчётом со «Статус:» — отказ", code == 2, err)
    text = said({"type": "text", "text": report()})
    code, err = stop(None, [*SELF, text])
    check("last_assistant_message нет — отчёт из транскрипта, отказ", code == 2, err)
    check("нет ни текста, ни транскрипта — отпускает", stop()[0] == 0)
    check("не JSON — отпускает", stop(raw="{")[0] == 0)
    check("PANTHEON_CODEX_STOP_OFF=1 — выключен", stop(report(), SELF, extra={"PANTHEON_CODEX_STOP_OFF": "1"})[0] == 0)


def off_tests():
    off = {"PANTHEON_CODEX_STOP_OFF": "1"}
    before = read(RUNS).splitlines() if os.path.exists(RUNS) else []
    code, err = stop(report(), SELF, agent="c-off", extra=off)
    added = read(RUNS).splitlines()[len(before):]
    rec = json.loads(added[0]) if len(added) == 1 else {}
    check("выключатель пишет одну строку в журнал запусков, без session",
          (code, err) == (0, "") and rec.get("off") == "PANTHEON_CODEX_STOP_OFF" and rec.get("agent") == "c-off"
          and rec.get("at") and "session" not in rec, (code, err, added))
    broken = os.path.join(TMP, "broken-off")
    write(os.path.join(broken, "codex-dev"), "файл вместо папки")
    code, err = stop(report(), SELF, extra=dict(off, PANTHEON_STATE=broken))
    check("журнал не пишется — хук не падает и говорит об этом",
          code == 0 and "выключение хука не записано" in err and "Traceback" not in err
          and not os.path.exists(os.path.join(broken, "logs", "ctx-hooks.log")), (code, err))


def handback_tests():
    def pre(message, records, **kw):
        return stop(None, records, hook_event_name="PreToolUse", tool_name="SubagentHandback",
                    tool_input={"message": message}, **kw)
    check("SubagentHandback с id запуска — пропущен", pre(report(MINE), RUN)[0] == 0)
    code, err = pre(report(), SELF)
    check("SubagentHandback без запуска Codex — отказ до сдачи", code == 2 and "отчёт не принят" in err, err)
    check("SubagentHandback «жду итога» — отказ: это сдача, а не ход", pre("жду итога b1", RUN)[0] == 2)
    # в PreToolUse пути транскрипта субагента может не быть: он рядом с транскриптом главной сессии
    write(os.path.join(TMP, "p", "main", "subagents", "agent-c-near.jsonl"),
          "".join(json.dumps(r) + "\n" for r in RUN))
    main_tr = os.path.join(TMP, "p", "main.jsonl")
    code, err = pre(report(ALIEN), None, agent="c-near", transcript_path=main_tr)
    check("нет agent_transcript_path — транскрипт найден в subagents главной сессии", "запускал не ты" in err, err)
    code, err = stop("Отчёт сдан.", [*RUN, handback(report(MINE)), result("ok", "h1")])
    check("после сдачи текст «Отчёт сдан» — судится сданный отчёт", code == 0, err)
    code, err = stop(report(MINE), [*RUN, handback(report()), result("СТОП", "h1", err=True)])
    check("возвращённая сдача не заслоняет новый отчёт", code == 0, err)
    code, err = stop(report(), [*RUN, handback(report(MINE)), result("ok", "h1"),
                                {"type": "user", "message": {"content": "ещё поручение"}}])
    check("новое поручение после сдачи — судится новый отчёт", code == 2, err)


def mutant_tests():
    """Откат каждой проверки: сдача, которую хук возвращает, у мутанта проходит (или наоборот)."""
    src = read(HOOK)
    cases = (
        ("нет id", 'return "в отчёте нет строки «сессия Codex: <id>»"', "return None", report(), SELF, 0),
        ("журнал запусков", "    if lost:\n", "    if False:\n", report("0199-codex-made-up"), None, 0),
        ("чужой запуск", "    if alien:\n", "    if False:\n", report(ALIEN), RUN, 0),
        ("вызов обёртки у «заблокировано»", "tr is None or tr.called", "True", report(status="заблокировано"), SELF, 0),
        ("статус «заблокировано»", "blocked and not SESSION", "not SESSION", report(), REFUSED, 0),
        ("первая строка статуса", "blocked = is_blocked(report)",
         r'blocked = re.search(r"Статус\W{0,8}заблокировано", report, re.I) is not None',
         report() + "Статус: заблокировано\n", REFUSED, 0),
        ("ход «жду итога»", "if WAITING.match(report)", "if False", "жду итога b1", RUN, 2),
    )
    for name, old, new, text, records, want in cases:
        path = os.path.join(TMP, "mutant.py")
        write(path, src.replace(old, new))
        base, got = stop(text, records)[0], stop(text, records, hook=path)[0]
        check(f"мутант «{name}» убит", src.count(old) == 1 and got == want and base == 2 - want, (base, got))


def note_run_tests():
    """Запись запуска обёрткой: хук читает то, что пишет executors.note_run."""
    spec = importlib.util.spec_from_file_location("executors_under_test", os.path.join(PLUGIN, "lib", "executors.py"))
    ex = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ex)
    old, errs = os.environ.get("PANTHEON_STATE"), []
    os.environ["PANTHEON_STATE"] = STATE
    try:
        size = os.path.getsize(RUNS)
        ex.note_run({"thread": None}, "/wt", "code", "/t/x.jsonl", errs.append)
        check("note_run: Codex не начал сессию — не пишет", os.path.getsize(RUNS) == size and not errs, errs)
        ex.note_run({"thread": "0199-codex-noted"}, "/wt", "code", "/t/x.jsonl", errs.append)
        code, err = stop(report("0199-codex-noted"))
        check("note_run: записанный запуск хук принимает", code == 0 and not errs, err or errs)
        os.environ["PANTHEON_STATE"] = os.path.join(TMP, "broken")
        write(os.path.join(TMP, "broken", "codex-dev"), "файл вместо папки")
        ex.note_run({"thread": "0199-codex-lost"}, "/wt", "code", "/t/x.jsonl", errs.append)
        check("note_run: журнал не пишется — предупреждение, а не падение",
              len(errs) == 1 and "запуск не записан" in errs[0], errs)
    finally:
        os.environ.pop("PANTHEON_STATE")
        if old is not None:
            os.environ["PANTHEON_STATE"] = old


def role_tests():
    t = read(os.path.join(PLUGIN, "roles", "codex-dev.tmpl"))
    head = t.split("\n---\n", 1)[0]
    stop_part, _, pre_part = head.partition("  PreToolUse:")
    check("codex-dev.tmpl: Stop — dev-stop-verify.py и codex-stop-verify.py",
          "dev-stop-verify.py" in stop_part and "hooks/codex-stop-verify.py" in stop_part)
    check("codex-dev.tmpl: PreToolUse на SubagentHandback — codex-stop-verify.py",
          re.search(r"matcher: SubagentHandback\n", pre_part) is not None and "hooks/codex-stop-verify.py" in pre_part)
    flat = " ".join(t.split())
    check("codex-dev.tmpl: в отчёте «сессия Codex: <id>» из вывода обёртки",
          "«исполнитель: codex <версия>, сессия Codex: <id>, лог: <путь>»" in flat
          and "строку «сессия Codex: <id>»" in flat)


def main():
    write(RUNS, "не JSON\n" + "".join(json.dumps({"session": s}) + "\n" for s in (MINE, ALIEN)))
    for tests in (session_tests, blocked_tests, turn_tests, handback_tests, off_tests, mutant_tests, note_run_tests,
                  role_tests):
        tests()
    print(f"{sum(results)} из {len(results)} прошли")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
