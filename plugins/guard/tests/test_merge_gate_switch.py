#!/usr/bin/env python3
"""Запор слияния guard, часть «switch»: переключатель ревью ядра [merge_core_review] (metis-1445, решение владельца 29.11).

Пока в policy.toml off_until — строка «ГГГГ-ММ-ДДTЧЧ:ММ» в будущем, не дальше 7 дней, и decision по образцу, PR ядра
latark/agent-kit проходит шлюз guard без «принять» argus, но только со строкой согласия владельца (Touch ID), записью
тестов или CI и со строкой журнала STATE/logs/merge-unreviewed.jsonl и тревогой в alerts.md. Срок прошёл, дальше
7 дней, поле битое, PR вне ядра (сборка окон pantheon.py и sessions.py — ядро, вариант Б), продукт, «вернуть» в
силе, журнал не записан — отказ, как без переключателя.

Мутанты — внутри теста (t_mutants): копия плагина guard с одной подменой в merge_gate.py, тот же случай должен
покраснеть. Общее (поддельный HOME, gh, записи журнала) — _merge_gate_common.py.
Запуск: python3 -I plugins/guard/tests/test_merge_gate_switch.py   (код 0 — все прошли)
"""
# ruff: noqa: F403, F405
import os
import sys
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _merge_gate_common import *  # noqa: E402, F403

KIT = "projects/agent-kit"
JOURNAL = ".local/state/pantheon/logs/merge-unreviewed.jsonl"
NO_ACCEPT = "нет «принять»"
# PR только сборки окон (вариант Б лида 29.11): pantheon.py переименован — Д3 «PR задевает» без git, файла ядра нет
BUILD = ({"filename": "plugins/pantheon/lib/pantheon.py", "status": "renamed",
          "previous_filename": "plugins/pantheon/lib/old_build.py"},)


def until(**shift):
    return (datetime.now() + timedelta(**shift)).strftime("%Y-%m-%dT%H:%M")


def switch(h, body):
    """policy.toml Home и раздел [merge_core_review] с текстом body (None — без раздела)."""
    p = h.j(".claude/pantheon/policy.toml")
    with open(p, encoding="utf-8") as fh:
        text = fh.read().split("[merge_core_review]")[0]
    with open(p, "w", encoding="utf-8") as fh:
        fh.write(text + ("" if body is None else "[merge_core_review]\n" + body + "\n"))


def on(h, decision="[metis-1445]", **shift):
    switch(h, f'off_until = "{until(**(shift or {"days": 2}))}"\ndecision = "{decision}"')


def journal(h):
    p = h.j(JOURNAL)
    if not os.path.exists(p):
        return []
    with open(p, encoding="utf-8") as fh:
        return [json.loads(x) for x in fh if x.strip()]


def alerts(h):
    with open(h.j("ai/pantheon/alerts.md"), encoding="utf-8") as fh:
        return fh.read()


def core_pr(h, files=("README.md", "plugins/guard/hooks/merge_gate.py"), approve=True, tests=True):
    """PR agent-kit#7 на текущем SHA: файлы, запись тестов, строка согласия владельца; «принять» argus нет."""
    sha = h.sha["agent-kit"]
    if os.path.exists(h.records):
        os.remove(h.records)
    if os.path.exists(h.approve_path):
        os.remove(h.approve_path)
    if tests:
        h.seed(rec("tests", "latark/agent-kit", None, sha, "dev-opus"))
    h.gh(list(files))
    if approve:
        h.approve(f"{ts()} merge-approve latark/agent-kit#7 {sha}")
    return f"gh pr merge 7 --match-head-commit {sha}"


def t_switch_on(h):
    """Переключатель в силе: PR ядра без «принять» проходит со строкой согласия; журнал и тревога записаны."""
    sha = h.sha["agent-kit"]
    cmd = core_pr(h)
    merge_case("без переключателя: ядро без «принять» — отказ", h.pre(cmd, pdir=KIT), False, NO_ACCEPT)
    check("без переключателя: журнал не пишется", journal(h) == [], journal(h))
    on(h)
    merge_case("переключатель: ядро без «принять», со строкой согласия — проходит", h.pre(cmd, pdir=KIT), True)
    got = journal(h)
    check("переключатель: строка журнала с repo, pr, sha, decision, time",
          len(got) == 1 and got[0].get("repo") == "latark/agent-kit" and got[0].get("pr") == 7
          and got[0].get("sha") == sha and got[0].get("decision") == "[metis-1445]" and got[0].get("time"), got)
    check("переключатель: тревога «ядро слито без ревью» с #7 и sha12",
          "ядро слито без ревью" in alerts(h) and "#7" in alerts(h) and sha[:12] in alerts(h)
          and "metis-1445" in alerts(h), alerts(h))
    mode = os.stat(h.j(JOURNAL)).st_mode & 0o777
    check("журнал — 0600", mode == 0o600, oct(mode))


def t_switch_still_needs(h):
    """Переключатель снимает только «ядро — два Opus»: строка согласия, тесты или CI, один head, без --auto — в силе."""
    sha = h.sha["agent-kit"]
    on(h)
    cmd = core_pr(h, approve=False)
    merge_case("переключатель: без строки согласия (Touch ID) — отказ", h.pre(cmd, pdir=KIT), False,
               CORE + ": PR задевает")
    check("отказ без согласия: журнал не пишется", journal(h) == [], journal(h))
    cmd = core_pr(h)
    h.ci([dict(AFFECTED, conclusion="FAILURE"), TRACES], name="agent-kit")
    merge_case("переключатель: проверка GitHub красная — отказ", h.pre(cmd, pdir=KIT), False, "tests/affected красная")
    check("отказ по CI: журнал не пишется", journal(h) == [], journal(h))
    h.ci(GREEN_KIT, name="agent-kit")
    merge_case("переключатель: --auto — отказ", h.pre(cmd + " --auto", pdir=KIT), False, "без --auto")
    merge_case("переключатель: два --match-head-commit — отказ",
               h.pre(f"{cmd} --match-head-commit {OLD}", pdir=KIT), False, "ровно один --match-head-commit")
    h.seed(rec("reject", "latark/agent-kit", 7, sha))
    merge_case("переключатель: «вернуть» argus в силе — отказ", h.pre(cmd, pdir=KIT), False, "«вернуть»")
    check("отказы: журнал не пишется", journal(h) == [], journal(h))


def t_switch_off_values(h):
    """Срок прошёл, дальше 7 дней, поле битое или раздела нет — переключателя нет, отказ как раньше."""
    cmd = core_pr(h)
    bad = {
        "срок прошёл": f'off_until = "{until(minutes=-5)}"\ndecision = "[metis-1445]"',
        "дальше 7 дней": f'off_until = "{until(days=7, minutes=10)}"\ndecision = "[metis-1445]"',
        "время без кавычек (datetime TOML)": f'off_until = {until(days=1)}:00\ndecision = "[metis-1445]"',
        "с секундами": f'off_until = "{until(days=1)}:00"\ndecision = "[metis-1445]"',
        "дата без времени": f'off_until = "{until(days=1)[:10]}"\ndecision = "[metis-1445]"',
        "нет decision": f'off_until = "{until(days=1)}"',
        "decision пустой": f'off_until = "{until(days=1)}"\ndecision = ""',
        "decision с пробелом": f'off_until = "{until(days=1)}"\ndecision = "[a b]"',
        "off_until числом": 'off_until = 1\ndecision = "[metis-1445]"',
        "месяц 13": 'off_until = "2026-13-01T10:00"\ndecision = "[metis-1445]"',
    }
    for name, body in bad.items():
        switch(h, body)
        merge_case(f"переключатель «{name}» — отказ", h.pre(cmd, pdir=KIT), False, NO_ACCEPT)
    p = h.j(".claude/pantheon/policy.toml")
    with open(p, "a", encoding="utf-8") as fh:
        fh.write("[merge_core_review\n")
    merge_case("policy.toml не TOML — отказ", h.pre(cmd, pdir=KIT), False, "")
    switch(h, None)
    merge_case("раздела нет — отказ", h.pre(cmd, pdir=KIT), False, NO_ACCEPT)
    check("отказы: журнал не пишется", journal(h) == [], journal(h))
    on(h, days=6, hours=23)
    merge_case("срок через 6 дней 23 ч — проходит", h.pre(cmd, pdir=KIT), True)


def t_switch_build(h):
    """Вариант Б: PR только сборки окон (pantheon.py) — тоже ядро для переключателя: без «принять», с Touch ID, журнал."""
    sha = h.sha["agent-kit"]
    cmd = core_pr(h, files=BUILD)
    merge_case("сборка окон без переключателя: без «принять» — отказ", h.pre(cmd, pdir=KIT), False, NO_ACCEPT)
    on(h)
    merge_case("сборка окон с переключателем: проходит", h.pre(cmd, pdir=KIT), True)
    got = journal(h)
    check("сборка окон: строка журнала", len(got) == 1 and got[0].get("sha") == sha, got)
    cmd = core_pr(h, files=BUILD, approve=False)
    merge_case("сборка окон с переключателем, без строки согласия — отказ", h.pre(cmd, pdir=KIT), False,
               CORE + ": PR задевает")


def t_switch_scope(h):
    """metis-1461: PR agent-kit вне ядра переключатель тоже снимает (журнал); в продукте он ничего не меняет."""
    on(h)
    cmd = core_pr(h, files=("README.md", "docs/x.md"))
    merge_case("переключатель: PR agent-kit вне ядра без «принять» — проходит (metis-1461)", h.pre(cmd, pdir=KIT), True)
    check("вне ядра agent-kit: строка журнала", len(journal(h)) == 1, journal(h))
    os.remove(h.j(JOURNAL))
    sha = h.sha["broker"]
    h.seed(rec("tests", "latark/broker", None, sha, "dev-opus"))
    h.gh(["plugins/guard/hooks/merge_gate.py"])
    h.approve(f"{ts()} merge-approve latark/broker#7 {sha}")
    merge_case("переключатель: продукт без «принять» — отказ",
               h.pre(f"gh pr merge 7 --match-head-commit {sha}", role="domain-coordinator", pdir="projects/broker",
                     session="s-athena"), False, NO_ACCEPT)
    sha = h.sha["tg-read"]
    h.seed(rec("tests", "latark/tg-read", None, sha, "dev-opus"))
    h.approve(f"{ts()} merge-approve latark/tg-read#7 {sha}")
    merge_case("переключатель: tg-read без «принять» — отказ",
               h.pre(f"gh pr merge 7 --match-head-commit {sha}"), False, NO_ACCEPT)
    check("продукт: журнал не пишется", journal(h) == [], journal(h))


def t_switch_journal_fail(h):
    """Журнал или тревога не записаны — отказ (fail closed)."""
    on(h)
    cmd = core_pr(h)
    logs = h.j(".local/state/pantheon/logs")
    os.makedirs(os.path.dirname(logs), exist_ok=True)
    open(logs, "w").close()   # logs — файл: makedirs падает
    merge_case("logs — файл: журнал не записать — отказ", h.pre(cmd, pdir=KIT), False, "без записи шлюз не пускает")
    os.remove(logs)
    real = h.j("logs-real")
    os.makedirs(real)
    os.symlink(real, logs)
    merge_case("logs — симлинк — отказ", h.pre(cmd, pdir=KIT), False, "без записи шлюз не пускает")
    check("симлинк: в чужую папку не записано", os.listdir(real) == [], os.listdir(real))
    os.remove(logs)
    os.makedirs(logs)
    os.symlink(h.j("nowhere.jsonl"), h.j(JOURNAL))
    merge_case("журнал — симлинк — отказ", h.pre(cmd, pdir=KIT), False, "без записи шлюз не пускает")
    check("журнал-симлинк: цель не создана", not os.path.exists(h.j("nowhere.jsonl")))
    os.remove(h.j(JOURNAL))
    alerts_p = h.j("ai/pantheon/alerts.md")
    os.remove(alerts_p)
    os.symlink(h.j("nowhere.md"), alerts_p)
    merge_case("alerts.md — симлинк — отказ", h.pre(cmd, pdir=KIT), False, "без записи шлюз не пускает")
    os.remove(alerts_p)
    open(alerts_p, "w").close()
    merge_case("всё на месте — проходит", h.pre(cmd, pdir=KIT), True)


# мутант: подмена в merge_gate.py (старый текст, новый) и случай, который должен покраснеть
MUTANTS = (
    ("переключатель не читается", "\n    unreviewed = None\n    if not direct and not carried and protect",
     "\n    unreviewed = None\n    if False and not direct and not carried and protect", "on"),
    ("Touch ID не нужен при переключателе",
     "why.startswith(MERGE_CORE_HIT) and owner_approved(repo, pr, sha)",
     "why.startswith(MERGE_CORE_HIT) and (unreviewed is not None or owner_approved(repo, pr, sha))", "no-touchid"),
    ("предел 7 дней снят", "if not t < end <= t + CORE_REVIEW_MAX:", "if not t < end:", "far"),
    ("срок не проверяется", "if not t < end <= t + CORE_REVIEW_MAX:", "if not end <= t + CORE_REVIEW_MAX:", "past"),
    ("журнал не пишется", "            note_unreviewed(repo, pr, sha, unreviewed, me)\n", "            pass\n", "on"),
    ("сбой журнала не держит",
     "        except (OSError, TypeError, ValueError) as e:\n            return (f\"ядро",
     "        except (OSError, TypeError, ValueError) as e:\n            e = None\n        if False:\n"
     "            return (f\"ядро", "fail"),
    ("вне ядра не снимается (до metis-1461)",
     "    if not protect or repo not in CORE_REVIEW_REPOS:\n        return None",
     "    if not protect or repo not in CORE_REVIEW_REPOS or not (core_why or \"\").startswith(MERGE_CORE_HIT):\n"
     "        return None", "noncore"),
    ("только файлы ядра, без сборки окон (вариант А)",
     "    return off if off is not None and isinstance(view, dict) else None\n",
     "    return off if off is not None and isinstance(view, dict) and any(c.casefold() in core_why.casefold() for c in "
     "CORE_FILES + CORE_DIR) else None\n", "build"),
)


def _mutant_hook(h, old, new):
    """Копия плагина guard с одной подменой в hooks/merge_gate.py → путь её guard.py."""
    src = os.path.dirname(os.path.dirname(GUARD))
    dst = os.path.join(h.root, "mutant-" + uuid.uuid4().hex[:8], "guard")
    shutil.copytree(src, dst, ignore=shutil.ignore_patterns("tests", "__pycache__"))
    p = os.path.join(dst, "hooks", "merge_gate.py")
    with open(p, encoding="utf-8") as fh:
        text = fh.read()
    check(f"мутант ложится: {old[:50]!r}", text.count(old) == 1, text.count(old))
    with open(p, "w", encoding="utf-8") as fh:
        fh.write(text.replace(old, new, 1))
    return os.path.join(dst, "hooks", "guard.py")


def _run(h, guard, cmd):
    event = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": h.j(KIT),
             "session_id": "s-coord", "tool_use_id": "toolu_" + uuid.uuid4().hex, "agent_type": "domain-coordinator"}
    r = subprocess.run([sys.executable, "-I", CACHED, guard], input=json.dumps(event), capture_output=True, text=True,
                       env=h.env(KIT), timeout=SUB_TIMEOUT)
    return decision(r)


def _scene(h, kind):
    """Случай для мутанта → (команда, ждём ли пропуск, проверка журнала после или None)."""
    if os.path.exists(h.j(JOURNAL)):
        os.remove(h.j(JOURNAL))
    logs = h.j(".local/state/pantheon/logs")
    if os.path.isfile(logs):
        os.remove(logs)
    if kind == "on":
        on(h)
        return core_pr(h), True, lambda: len(journal(h)) == 1
    if kind == "build":
        on(h)
        return core_pr(h, files=BUILD), True, lambda: len(journal(h)) == 1
    if kind == "noncore":
        on(h)
        return core_pr(h, files=("README.md", "docs/x.md")), True, lambda: len(journal(h)) == 1
    if kind == "no-touchid":
        on(h)
        return core_pr(h, approve=False), False, None
    if kind == "far":
        on(h, days=8)
        return core_pr(h), False, None
    if kind == "past":
        on(h, minutes=-5)
        return core_pr(h), False, None
    on(h)   # fail: logs — файл (прошлый случай мог оставить папку)
    cmd = core_pr(h)
    if os.path.isdir(logs) and not os.path.islink(logs):
        shutil.rmtree(logs)
    os.makedirs(os.path.dirname(logs), exist_ok=True)
    open(logs, "w").close()
    return cmd, False, None


def t_mutants(h):
    """Каждая подмена в merge_gate.py ломает свой случай: на настоящем коде он зелёный, на мутанте — красный."""
    for name, old, new, kind in MUTANTS:
        cmd, allow, after = _scene(h, kind)
        real = _run(h, GUARD, cmd)
        ok_real = (real[0] == "allow") == allow and (after is None or after())
        cmd, allow, after = _scene(h, kind)
        got = _run(h, _mutant_hook(h, old, new), cmd)
        ok_mut = (got[0] == "allow") == allow and (after is None or after())
        check(f"мутант «{name}»: настоящий код — {'пропуск' if allow else 'отказ'}", ok_real, real)
        check(f"мутант «{name}» убит", not ok_mut, got)


CASES = [t_switch_on, t_switch_still_needs, t_switch_off_values, t_switch_build, t_switch_scope, t_switch_journal_fail, t_mutants]


if __name__ == "__main__":
    code = main(CASES)
    print(f"тестов: {sum(results)} прошло, {len(results) - sum(results)} не прошло")
    sys.exit(code)
