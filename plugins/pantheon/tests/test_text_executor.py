#!/usr/bin/env python3
"""Исполнитель без кода palamedes и изоляция лидов (metis-0224, аудит v2 §12.5–12.7).

Запуск: python3 -I plugins/pantheon/tests/test_text_executor.py  (код выхода 0 — все прошли)
Проверяет:
  - Stop-хук hooks/text-stop-verify.py: пропуск при годном итоге и отказ (выход 2), когда нет строки «Итог:», файла,
    таблицы «утверждение → источник», источника в строке, есть заглушка;
    чтение отчёта из транскрипта, три возврата и отпуск, текст итога в вывод не попадает;
  - шапки ролей: нет isolation у hephaestus и apollo (в папке без git лид бы не поднялся), у palamedes — свой
    Stop-хук, закрыты веб, Bash, Agent и Skill (навык с context: fork поднял бы агента с вебом), список tools: —
    только файлы, ToolSearch и MCP qmd;
  - тексты: координатор передаёт лиду isolation только из папки в git и знает palamedes, brief.part — исключение «модель в вызове», имя в
    names.part, palamedes в списках окон HQ_AGENTS и COORDINATOR_AGENTS;
  - правило запуска окон (metis-1052): одно и одинаковое в hq.tmpl (ROLE-11, SCHED) и README, прежних правил «по слову
    владельца» нет; мутанты отката — внутри теста;
  - сборку ролей из шаблонов плагина (Python 3.11+): palamedes.md со Skill в запрете, лиды без isolation.
HOME, PANTHEON_HOME и PANTHEON_STATE подменены временной папкой. PANTHEON_TEST_TEXT_STOP_HOOK — путь к другой копии
хука (прогон мутантов).
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import atexit
import shutil

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _py311 import PY311  # noqa: E402

_ROOT = tempfile.mkdtemp(prefix="text-exec-root-")
tempfile.tempdir = _ROOT
os.environ["TMPDIR"] = _ROOT
atexit.register(shutil.rmtree, _ROOT, True)

PLUGIN = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROLES = os.path.join(PLUGIN, "roles")
HOOK = os.environ.get("PANTHEON_TEST_TEXT_STOP_HOOK") or os.path.join(PLUGIN, "hooks", "text-stop-verify.py")
LIB = os.path.join(PLUGIN, "lib", "pantheon.py")
RUN_PY = os.path.join(os.path.dirname(LIB), "run.py")  # загрузчик, как bin/pantheon: .pyc (metis-0544)
results = []


def check(name, cond):
    results.append(bool(cond))
    print(("ok   " if cond else "FAIL ") + name)


def write(p, text):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as fh:
        fh.write(text)


def read(p):
    return open(p, encoding="utf-8").read() if os.path.exists(p) else ""


def head(text):
    end = text.find("\n---\n", 3)
    return text[4:end] if text.startswith("---\n") and end > 0 else ""


GOOD = ("# Объявление\n\nДом 120 м², задаток 10 %. Секрет-строка-черновика.\n\n"
        "| Утверждение | Источник |\n|---|---|\n| Площадь 120 м² | lots/7.md:3 |\n| Задаток 10 % | lots/7.md:9 |\n")


def hook_tests():
    tmp = os.path.realpath(tempfile.mkdtemp(prefix="text-stop-"))
    home, state = os.path.join(tmp, "ai", "pantheon"), os.path.join(tmp, "state")
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": tmp, "PANTHEON_HOME": home,
           "PANTHEON_STATE": state}
    drafts = os.path.join(home, "directions", "example-content", "drafts")
    good = os.path.join(drafts, "c-1-avito.md")
    write(good, GOOD)
    n = [0]

    def stop(report=None, transcript=None, agent=None, extra_env=None, raw=None):
        n[0] += 1
        ev = {"agent_id": agent or f"p-{n[0]}", "agent_type": "palamedes", "hook_event_name": "SubagentStop",
              "cwd": tmp}
        if report is not None:
            ev["last_assistant_message"] = report
        if transcript is not None:
            ev["agent_transcript_path"] = transcript
        return subprocess.run([sys.executable, "-I", HOOK], input=raw if raw is not None else json.dumps(ev),
                              env=dict(env, **(extra_env or {})), capture_output=True, text=True, timeout=30)

    def rep(path):
        return f"Статус: готово\nЧто сделано: объявление\nНужно решение: нет\nПодробности: ветка нет\nИтог: {path}\n"

    r = stop(rep(good))
    check("text-stop: годный итог — пропуск без вывода", r.returncode == 0 and not r.stderr)
    r = stop(rep(good.replace(tmp, "~")))
    check("text-stop: путь от ~ — пропуск", r.returncode == 0)
    r = stop("Статус: готово\nПодробности: ветка нет\n- **Итог:** `" + good + "`\n")
    check("text-stop: «- **Итог:** `путь`» в разметке — пропуск", r.returncode == 0)
    r = stop("Статус: готово\nПодробности: Итог: " + good + "\n")
    check("text-stop: «Итог:» не отдельной строкой — отказ", r.returncode == 2 and "Итог:" in r.stderr)
    spaced = os.path.join(drafts, "c 2 пост.md")
    write(spaced, GOOD)
    r = stop(rep("`" + spaced + "`"))
    check("text-stop: путь с пробелами в обратных кавычках — пропуск", r.returncode == 0)

    r = stop("Статус: готово\nПодробности: черновик готов\n")
    check("text-stop: нет строки «Итог:» — отказ", r.returncode == 2 and "Итог:" in r.stderr and "1 из 3" in r.stderr)
    r = stop(rep("drafts/c-1-avito.md"))
    check("text-stop: путь не абсолютный — отказ", r.returncode == 2 and "не абсолютный" in r.stderr)
    r = stop(rep(os.path.join(drafts, "нет-такого.md")))
    check("text-stop: файла итога нет — отказ", r.returncode == 2 and "нет — сначала запиши" in r.stderr)
    sh = os.path.join(drafts, "x.sh")
    write(sh, GOOD)
    r = stop(rep(sh))
    check("text-stop: итог не .md/.txt — отказ", r.returncode == 2 and "не .md" in r.stderr)
    empty = os.path.join(drafts, "empty.md")
    write(empty, "  \n")
    r = stop(rep(empty))
    check("text-stop: пустой итог — отказ", r.returncode == 2 and "пуст" in r.stderr)

    cases = {
        "no-table.md": ("# Текст\n\nБез таблицы.\n", "нет таблицы"),
        "wrong-head.md": ("| Факт | Ссылка |\n|---|---|\n| a | b |\n", "нет таблицы"),
        "no-src-col.md": ("| Утверждение | Ссылка |\n|---|---|\n| a | b |\n", "нет таблицы"),
        "no-sep.md": ("| Утверждение | Источник |\n| a | b |\n", "нет таблицы"),
        "no-rows.md": ("| Утверждение | Источник |\n|---|---|\n\nТекст.\n", "пустая"),
        "dash.md": (GOOD + "| Срок 30 дней | — |\n", "не заполнены строки 9"),
        "blank.md": (GOOD + "| Срок 30 дней |  |\n", "не заполнены строки 9"),
        "short.md": (GOOD + "| Срок 30 дней |\n", "не заполнены строки 9"),
        "no-claim.md": (GOOD + "| ? | lots/7.md:1 |\n", "не заполнены строки 9"),
        "todo.md": (GOOD + "\nTODO: дописать цену\n", "«TODO» (строка 10)"),
        "src-ph.md": (GOOD.replace("lots/7.md:9", "[источник]"), "«[источник]»"),
        "insert.md": ("Цена [вставить цену]\n\n" + GOOD, "«[вставить …]»"),
        "ai.md": (GOOD + "\nКак языковая модель, я не могу.\n", "как языковая модель"),
        "lorem.md": (GOOD + "\nLorem ipsum dolor.\n", "lorem ipsum"),
        "xxx.md": (GOOD + "\nЦена XXX руб.\n", "«XXX»"),
    }
    for name, (text, want) in cases.items():
        p = os.path.join(drafts, name)
        write(p, text)
        r = stop(rep(p))
        check(f"text-stop: {name} — отказ «{want}»", r.returncode == 2 and want in r.stderr)
    p = os.path.join(drafts, "ok-words.md")
    write(p, GOOD + "\nТодорова — фамилия, xxx в нижнем регистре, ИИСУС — не слово «ИИ».\n")
    r = stop(rep(p))
    check("text-stop: похожие слова (Тодорова, xxx, ИИСУС) — не заглушки, пропуск", r.returncode == 0)

    # отчёт из транскрипта, когда поля last_assistant_message нет
    tr = os.path.join(tmp, "agent.jsonl")
    with open(tr, "w", encoding="utf-8") as fh:
        fh.write(json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": rep(good)}]}}) + "\n")
        fh.write(json.dumps({"type": "user", "message": {"content": "спасибо"}}) + "\n")
        fh.write(json.dumps({"type": "assistant", "message": {"content": [
            {"type": "tool_use", "id": "t1", "name": "Read", "input": {}}]}}) + "\n")
    r = stop(transcript=tr)
    check("text-stop: последний ход транскрипта без текста — более ранний «Итог:» не сдаёт, отказ",
          r.returncode == 2 and "Итог:" in r.stderr)
    turn_tests(stop, rep, tmp, tr, good)
    with open(tr, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": "Готово."}]}}) + "\n")
    r = stop(transcript=tr)
    check("text-stop: последний текст транскрипта без «Итог:» — отказ", r.returncode == 2 and "Итог:" in r.stderr)
    r = stop(transcript=os.path.join(tmp, "нет.jsonl"))
    check("text-stop: ни поля, ни транскрипта — не держит", r.returncode == 0)

    # три возврата подряд и отпуск; удача обнуляет счёт
    bad = os.path.join(drafts, "no-table.md")
    codes = [stop(rep(bad), agent="same").returncode for _ in range(3)]
    r = stop(rep(bad), agent="same")
    check("text-stop: три возврата (2, 2, 2), на четвёртый отпускает со «заблокировано»",
          codes == [2, 2, 2] and r.returncode == 0 and "заблокировано" in r.stderr)
    r = stop(rep(bad), agent="same")
    check("text-stop: после отпуска счёт заново — снова 1 из 3", r.returncode == 2 and "1 из 3" in r.stderr)
    stop(rep(good), agent="same")
    r = stop(rep(bad), agent="same")
    check("text-stop: годный итог обнуляет счёт", r.returncode == 2 and "1 из 3" in r.stderr)

    r = stop(rep(os.path.join(drafts, "dash.md")))
    check("text-stop: текст итога в вывод не попадает", "Секрет-строка" not in r.stderr + r.stdout)
    r = stop(raw="не json")
    check("text-stop: не JSON на входе — не держит", r.returncode == 0)
    r = stop(rep(bad), extra_env={"PANTHEON_TEXT_STOP_OFF": "1"})
    check("text-stop: PANTHEON_TEXT_STOP_OFF=1 — выключен", r.returncode == 0)

    odd_transcript_test(stop, tmp)
    handback_tests(stop, rep, tmp, good)
    main_transcript_test(env, tmp)
    direction_tests(stop, rep, tmp, home, state, drafts, good)
    own_direction_tests(stop, rep, tmp, home, state, good)


def turn_tests(stop, rep, tmp, tr, good):
    """metis-0485: сдаёт только последний ход."""
    r = stop("", transcript=tr)
    check("text-stop: пустой last_assistant_message — отказ", r.returncode == 2 and "Итог:" in r.stderr)

    def line(mid, block):
        return json.dumps({"type": "assistant", "message": {"id": mid, "content": [block]}}) + "\n"

    said, call = {"type": "text", "text": rep(good)}, {"type": "tool_use", "id": "t2", "name": "Read", "input": {}}
    done = json.dumps({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t2"}]}}) + "\n"
    for i, (name, body, code) in enumerate((
            ("отчёт из транскрипта (последний ход с текстом)", line("m1", call) + done + line("m2", said), 0),
            ("блоки одного сообщения — один ход", line("m1", said) + line("m1", call), 0),
            ("после текста новое сообщение без текста — отказ", line("m1", said) + line("m2", call), 2),
            ("после текста результат инструмента и тишина — отказ", line("m1", said) + done, 2))):
        t = os.path.join(tmp, f"turn-{i}.jsonl")
        write(t, body)
        r = stop(transcript=t)
        check(f"text-stop: {name}", r.returncode == code)
    r = stop("Итога нет", extra_env={"PANTHEON_TEXT_STOP_OFF": "0"})
    check("text-stop: PANTHEON_TEXT_STOP_OFF=0 — проверка идёт", r.returncode == 2)


def odd_transcript_test(stop, tmp):
    # metis-1575: странная строка транскрипта не роняет хук (падение он глушит выходом 0 — итог прошёл бы без проверки)
    odd = {"строка не объект": [[1], "x", 5, None],
           "message не объект": [{"type": "assistant", "message": "x"}],
           "text не строка": [{"type": "assistant", "message": {"content": [{"type": "text", "text": 5}]}}]}
    last = {"type": "assistant", "message": {"content": "Готово."}}
    for i, (name, lines) in enumerate(odd.items()):
        tr = os.path.join(tmp, f"odd-{i}.jsonl")
        write(tr, "".join(json.dumps(x) + "\n" for x in [last, *lines]))
        r = stop(transcript=tr)
        check(f"text-stop: транскрипт, {name} — проверка идёт, отказ", r.returncode == 2 and "Итог:" in r.stderr)


def handback_tests(stop, rep, tmp, good):
    """metis-1629: наверх уходит сообщение SubagentHandback — проверяется оно, а не последний текст."""
    def hand(msg, i="h1"):
        inp = msg if isinstance(msg, (dict, list)) else {"message": msg}
        return {"type": "assistant", "message": {"id": "m" + i, "content": [
            {"type": "tool_use", "id": i, "name": "SubagentHandback", "input": inp}]}}

    def result(i="h1", err=False):
        return {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": i, "is_error": err}]}}

    ok, bad = rep(good), "Статус: готово, итога нет"
    task = {"type": "user", "message": {"content": "Ещё одно поручение"}}
    cases = (
        ("сдан отчёт с «Итог:», последний текст посторонний — принят", [hand(ok), result()], "Сдал.", 0),
        ("сдан отчёт с «Итог:», последнего текста нет — принят", [hand(ok), result()], None, 0),
        ("сдан отчёт с «Итог:», последний текст пуст — принят", [hand(ok), result()], "", 0),
        ("сдан отчёт без «Итог:», а в последнем тексте он есть — отказ", [hand(bad), result()], ok, 2),
        ("из двух сдач берётся последняя", [hand(ok), result(), hand(bad, "h2"), result("h2")], ok, 2),
        ("сдача вернулась ошибкой — смотрит последний текст", [hand(ok), result(err=True)], bad, 2),
        ("ошибка другого инструмента сдачу не снимает", [hand(ok), result("t9", True)], bad, 0),
        ("новое поручение после сдачи — смотрит последний текст", [hand(ok), result(), task], bad, 2),
        ("сдача без текста — отказ", [hand({"message": 5}), result()], ok, 2),
        ("input сдачи не объект — отказ", [hand([1]), result()], ok, 2))
    for i, (name, recs, last, code) in enumerate(cases):
        t = os.path.join(tmp, f"hand-{i}.jsonl")
        write(t, "".join(json.dumps(x) + "\n" for x in recs))
        r = stop(last, transcript=t)
        check(f"text-stop: SubagentHandback, {name}", r.returncode == code)


def main_transcript_test(env, tmp):
    # metis-0473 Д1: transcript_path в SubagentStop — транскрипт главной сессии; без agent_transcript_path отпускаем
    main_tr = os.path.join(tmp, "main-session.jsonl")
    with open(main_tr, "w", encoding="utf-8") as fh:
        fh.write(json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": "Готово."}]}}) + "\n")
    ev0 = {"agent_id": "p-main", "agent_type": "palamedes", "hook_event_name": "SubagentStop", "cwd": tmp,
           "transcript_path": main_tr}
    r = subprocess.run([sys.executable, "-I", HOOK], input=json.dumps(ev0), env=env, capture_output=True, text=True,
                       timeout=30)
    check("text-stop: нет last_assistant_message и agent_transcript_path, есть transcript_path без «Итог:» — "
          "отпускает (выход 0, без вывода)", r.returncode == 0 and not r.stdout and not r.stderr)


def own_direction_tests(stop, rep, tmp, home, state, good):
    """metis-0488: итог — в drafts/ своего направления (по папке запуска окна, domains.json)."""
    mine, deep = os.path.join(tmp, "proj", "content"), os.path.join(tmp, "proj", "content", "sub")
    os.makedirs(deep)
    write(os.path.join(state, "domains.json"),
          json.dumps({"domains": {"example-content": ["~/proj/content"], "other": ["~/proj/other"]}}))
    foreign = os.path.join(home, "directions", "other", "drafts", "c.md")
    write(foreign, GOOD)
    write(os.path.join(home, "directions", "example-content", "c.md"), GOOD)
    drafts = os.path.dirname(good)
    for pdir in (mine, deep):
        env = {"CLAUDE_PROJECT_DIR": pdir}
        check("text-stop: итог в drafts своего направления — пропуск", stop(rep(good), extra_env=env).returncode == 0)
        r = stop(rep(foreign), extra_env=env)
        check("text-stop: итог в drafts чужого направления — отказ с причиной",
              r.returncode == 2 and "чужого направления «other»" in r.stderr and "example-content/drafts/" in r.stderr)
    env = {"CLAUDE_PROJECT_DIR": mine}
    for path, want in ((drafts + "/../c.md", "не в папке черновиков"),
                       (drafts + "/../../other/drafts/c.md", "чужого направления")):
        r = stop(rep(path), extra_env=env)
        check(f"text-stop: путь с «..» — отказ «{want}»", r.returncode == 2 and want in r.stderr)
    r = stop(rep(foreign), extra_env=dict(env, PANTHEON_ROLE="hq"))
    check("text-stop: окно Пританея — черновики любого направления", r.returncode == 0)
    r = stop(rep(foreign), extra_env={"CLAUDE_PROJECT_DIR": os.path.join(tmp, "proj", "content-2")})
    check("text-stop: папка запуска вне реестра — своё направление не определить, пропуск", r.returncode == 0)
    write(os.path.join(state, "domains.json"), "не json")
    r = stop(rep(foreign), extra_env=env)
    check("text-stop: битый domains.json — пропуск и строка в журнале",
          r.returncode == 0 and "domains.json" in read(os.path.join(state, "logs", "ctx-hooks.log")))
    os.remove(os.path.join(state, "domains.json"))


def direction_tests(stop, rep, tmp, home, state, drafts, good):
    """metis-0481: папка черновиков, stop-words.txt направления, битый байт, недоступный счётчик."""
    outside = os.path.join(tmp, "elsewhere", "c.md")
    of_direction = os.path.join(home, "directions", "example-content", "c.md")
    for p in (outside, of_direction, os.path.join(home, "drafts", "c.md")):
        write(p, GOOD)
        r = stop(rep(p))
        check(f"text-stop: итог вне drafts направления — отказ ({os.path.relpath(p, tmp)})",
              r.returncode == 2 and "не в папке черновиков" in r.stderr)
    link = os.path.join(drafts, "link.md")
    os.symlink(outside, link)
    r = stop(rep(link))
    check("text-stop: симлинк из drafts наружу — отказ", r.returncode == 2 and "не в папке черновиков" in r.stderr)
    deep = os.path.join(drafts, "sub", "c.md")
    write(deep, GOOD)
    check("text-stop: подпапка drafts — пропуск", stop(rep(deep)).returncode == 0)

    words = os.path.join(home, "directions", "example-content", "stop-words.txt")
    text = os.path.join(drafts, "words.md")
    write(text, GOOD + "\nГарантированный  Доход и эксклюзив.\nЭксклюзивность, C# — отдельно.\n")
    check("text-stop: stop-words.txt нет — поведение прежнее", stop(rep(text)).returncode == 0)
    write(words, "\ufeff# комментарий: эксклюзивность\n\nгарантированный доход\nэксклюзив  # после пробела\n")
    r = stop(rep(text))
    check("text-stop: слова и фразы направления держат сдачу, номера строк, без учёта регистра",
          r.returncode == 2 and "«гарантированный доход» (строка 10)" in r.stderr
          and "«эксклюзив» (строка 10)" in r.stderr)
    check("text-stop: часть слова и комментарий — не совпадение, текст итога не печатается",
          "строка 11" not in r.stderr and "отдельно" not in r.stderr)
    other = os.path.join(home, "directions", "other", "drafts", "words.md")
    write(other, read(text))
    check("text-stop: слова чужого направления не действуют", stop(rep(other)).returncode == 0)
    with open(words, "wb") as fh:
        fh.write(b"\xff\n" + "эксклюзив\n".encode())
    r = stop(rep(text))
    check("text-stop: битый байт в stop-words.txt — слова читаются", r.returncode == 2 and "«эксклюзив»" in r.stderr)
    os.remove(words)
    os.mkdir(words)
    r = stop(rep(good))
    check("text-stop: stop-words.txt не читается — отказ и строка в журнале",
          r.returncode == 2 and "не прочитать" in r.stderr
          and "stop-words.txt" in read(os.path.join(state, "logs", "ctx-hooks.log")))
    os.rmdir(words)

    tr = os.path.join(tmp, "broken-byte.jsonl")
    with open(tr, "wb") as fh:
        fh.write(b'{"type": "user", "message": {"content": "\xff"}}\n')
        fh.write(json.dumps({"type": "assistant", "message": {"content": "Готово."}}).encode() + b"\n")
    r = stop(transcript=tr)
    check("text-stop: битый байт в транскрипте — проверка идёт, отказ", r.returncode == 2 and "Итог:" in r.stderr)

    counter_tests(stop, state, tmp)


def counter_tests(stop, state, tmp):
    cdir = os.path.join(state, "ctx", "text-stop")
    os.makedirs(cdir, exist_ok=True)

    def broken(agent, value, mode, active):
        p = os.path.join(cdir, agent)
        write(p, value)
        os.chmod(p, mode)
        ev = {"agent_id": agent, "stop_hook_active": active, "cwd": tmp,
              "last_assistant_message": "Готово."}
        return stop(raw=json.dumps(ev))

    for name, value, mode in (("ro", "1", 0o400), ("ro-limit", "3", 0o400), ("wo", "1", 0o200)):
        r = broken(f"{name}-first", value, mode, False)
        check(f"text-stop: счётчик {name} — первый раз возврат с причиной",
              r.returncode == 2 and "счётчик возвратов недоступен" in r.stderr and "Итог:" in r.stderr)
        r = broken(f"{name}-again", value, mode, True)
        check(f"text-stop: счётчик {name} — повторно отпуск, не молча",
              r.returncode == 0 and "счётчик возвратов недоступен" in r.stderr and "заблокировано" in r.stderr)
    check("text-stop: сбой счётчика — в журнале", "счётчик возвратов" in read(os.path.join(state, "logs",
                                                                                         "ctx-hooks.log")))


PALAMEDES_TOOLS = {"Read", "Write", "Edit", "Glob", "Grep", "ToolSearch", "mcp__qmd__query", "mcp__qmd__get",
                   "mcp__qmd__multi_get", "mcp__qmd__status"}


def palamedes_tools(h):
    m = re.search(r"^tools:\s*(.+)$", h, re.M)
    return {x.strip() for x in m.group(1).split(",") if x.strip()} if m else None


def template_tests():
    t = {f[:-5]: read(os.path.join(ROLES, f)) for f in os.listdir(ROLES) if f.endswith(".tmpl")}
    for lead in ("hephaestus", "apollo"):
        check(f"{lead}.tmpl: в шапке нет isolation (Б1 ревью #137: папка без git)", "isolation" not in head(t[lead]))
    pal = t.get("palamedes", "")
    h = head(pal)
    check("palamedes.tmpl: name palamedes, без isolation", re.search(r"^name:\s*palamedes\s*$", h, re.M) is not None
          and "isolation" not in h)
    dis = re.search(r"^disallowedTools:\s*(.+)$", h, re.M)
    dis = {x.strip() for x in dis.group(1).split(",")} if dis else set()
    check("palamedes.tmpl: закрыты веб, Bash, Agent, Task, SendMessage, браузеры",
          {"WebFetch", "WebSearch", "Bash", "Agent", "Task", "SendMessage", "mcp__claude-in-chrome",
           "mcp__chrome-devtools", "mcp__computer-use"} <= dis)
    check("palamedes.tmpl: Skill закрыт целиком (Б2 ревью #137), а не отдельный навык", "Skill" in dis)
    tools = palamedes_tools(h)
    check("palamedes.tmpl: есть список tools: и в нём только разрешённое — файлы, ToolSearch, MCP qmd",
          tools is not None and {"Read", "Write", "Edit", "Glob", "Grep"} <= tools and tools <= PALAMEDES_TOOLS)
    check("palamedes.tmpl: в tools: нет Bash, Skill, веба, Agent, SendMessage и mcp__ кроме qmd",
          tools is not None and not any(x in ("Bash", "Skill", "Agent", "Task", "SendMessage") or x.startswith("Web")
                                        or x.split("(")[0] in ("Bash", "Skill", "Agent", "Task")
                                        or (x.startswith("mcp__") and not x.startswith("mcp__qmd__"))
                                        for x in tools))
    check("palamedes.tmpl: нет предзагрузки навыков (skills:) и велено читать SKILL.md, а не звать Skill",
          re.search(r"^skills:", h, re.M) is None and "Прочитай этот файл (Read)" in pal
          and "загрузи его до начала (Skill)" not in pal)
    m = re.search(r'command:\s*/bin/sh "\$HOME/\.local/share/pantheon/current/hooks/python\.sh" '
                  r'"\$HOME/\.local/share/pantheon/current/hooks/([\w.-]+)"', h)
    check("palamedes.tmpl: Stop-хук — text-stop-verify.py, файл есть в hooks/",
          m is not None and m.group(1) == "text-stop-verify.py" and "\n  Stop:" in h
          and os.path.isfile(os.path.join(PLUGIN, "hooks", m.group(1))))
    check("palamedes.tmpl: в отчёте строка «Итог: <путь>» и таблица «утверждение → источник»",
          "`Итог: <абсолютный путь к файлу>`" in pal and "| Утверждение | Источник |" in pal)
    stop_part = pal.partition("## Stop-хук")[2].partition("\n## ")[0]
    check("palamedes.tmpl: раздел Stop-хук называет stop-words.txt и отказ вне drafts (metis-1575)",
          "stop-words.txt" in stop_part and "drafts/`" in stop_part)
    dc = t["domain-coordinator"]
    check("domain-coordinator.tmpl: isolation лиду — только из папки в git, иначе без неё",
          'Лиду `isolation: "worktree"` передаёшь в вызове, только если твоя папка в git' in dc
          and "git rev-parse --is-inside-work-tree" in dc and "зови без isolation" in dc
          and "Лида зовёшь с `isolation" not in dc)
    check("domain-coordinator.tmpl: работа без кода — palamedes, модель и effort в вызове",
          "palamedes (Паламед)" in dc and "(`model`, `effort`)" in dc)
    check("hq.tmpl: palamedes и модель в вызове", "palamedes (Паламед)" in t["hq"] and "(`model`, `effort`)" in t["hq"])
    brief = read(os.path.join(ROLES, "_parts", "brief.part"))
    check("brief.part: исключение из «модель в вызове не передавай» — palamedes",
          "Модель в вызове не передавай" in brief and "Исключение — palamedes" in brief)
    check("names.part: Паламед (palamedes) среди «он»",
          re.search(r"- он:[^\n]*(?:\n  [^\n]*)*Паламед \(palamedes\)", read(os.path.join(ROLES, "_parts", "names.part")))
          is not None)
    src = read(LIB)
    for var in ("HQ_AGENTS", "COORDINATOR_AGENTS"):
        m = re.search(r"^" + var + r" = \[([^\]]*)\]", src, re.M)
        check(f"pantheon.py: palamedes в {var}", m is not None and '"palamedes"' in m.group(1))


def build_test():
    tmp = os.path.realpath(tempfile.mkdtemp(prefix="text-build-"))
    home = os.path.join(tmp, "ai", "pantheon")
    write(os.path.join(home, "directions.toml"),
          '[[direction]]\nname = "example-content"\nproject = "example"\nfolders = ["~/projects/example"]\n'
          'leads = ["hephaestus", "apollo"]\ndoes = "Тексты"\ndoes_not = "Код"\nexamples = ["а", "б", "в"]\n')
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": tmp, "PANTHEON_HOME": home,
           "PANTHEON_STATE": os.path.join(tmp, "state"), "PANTHEON_PLUGIN_ROLES": ROLES, "PANTHEON_NO_NOTIFY": "1",
           "PANTHEON_CLAUDE_TMP": os.path.join(tmp, "ctmp")}
    os.makedirs(env["PANTHEON_CLAUDE_TMP"])
    out = os.path.join(tmp, "out")
    r = subprocess.run([PY311, "-I", RUN_PY, "roles", "build", "--out", out], env=env, capture_output=True, text=True,
                       timeout=120)
    errs = [x for x in r.stderr.splitlines() if x.startswith("roles build:")]
    pal = read(os.path.join(out, "palamedes.md"))
    check("roles build: шаблоны плагина собираются без ошибок", r.returncode == 0 and not errs)
    check("roles build: palamedes.md собран, части вставлены, хук в шапке",
          pal.startswith("---\nname: palamedes\n") and "{{" not in pal and "Отчёт наверх" in pal
          and "text-stop-verify.py" in head(pal))
    for lead in ("hephaestus-content", "apollo-content"):
        built = read(os.path.join(out, lead + ".md"))
        check(f"roles build: {lead}.md собран, в шапке нет isolation (папка ~/projects/example без git)",
              built.startswith("---\nname: " + lead + "\n") and "isolation" not in head(built))
    check("roles build: palamedes.md — Skill в disallowedTools",
          re.search(r"^disallowedTools:[^\n]*\bSkill\b", head(pal), re.M) is not None)
    built_tools = palamedes_tools(head(pal))
    check("roles build: palamedes.md — tools: дошёл до сборки тем же списком",
          built_tools is not None and {"Read", "Write"} <= built_tools and built_tools <= PALAMEDES_TOOLS)


LAUNCH_RULE_START = "**Правило запуска окон (решение владельца 27.11, metis-1052).**"
LAUNCH_RULE_END = "(«остановлено вами»)."
# слова, без которых правило уже другое (решение владельца 27.11, metis-1052)
LAUNCH_RULE_MUST = ("Окна поднимаются сами: по расписанию, по очереди задач и по заявкам Зевса.",
                    "Упавшее окно Зевс поднимает сам, без вопроса владельцу",
                    "Расход держат потолок недели и бюджет ночи",
                    "Слово владельца для запуска нужно только в двух случаях: поднять потолок недели и вернуть окно")
# прежние правила, которые противоречили одному (ROLE-11 и SCHED до metis-1052)
LAUNCH_RULE_OLD = ("`--restart` — остановить и начать заново — только по слову владельца",
                   "Запуск и перезапуск окна по слову владельца",
                   "Технический перезапуск — только по слову владельца",
                   "слово в чате запуск не открывает")  # до metis-1114 (#621): живой запрос идёт мимо зон
# живой запрос (metis-1114, решение владельца 13.12 «мимо жёлтой и красной»): в ROLE-11, SCHED роли и в README
LIVE_WORD_ROLE = "сразу `pantheon start <имя>`: его слово в `owner-log/zeus.md` за 15 мин до прохода ведёт заявку"
LIVE_WORD_PARA = "Живой запрос (план трения 13.12, п. 1.1, metis-1114, решение владельца 13.12 «мимо жёлтой и красной»)"


def launch_rule(text):
    """Текст правила запуска окон между метками, пробелы и переносы сжаты; None — правила нет."""
    i = text.find(LAUNCH_RULE_START)
    j = text.find(LAUNCH_RULE_END, i) if i >= 0 else -1
    return " ".join(text[i:j + len(LAUNCH_RULE_END)].split()) if j >= 0 else None


def launch_rule_problems(hq, readme):
    """metis-1052: одно правило запуска окон, одинаковое в hq.tmpl и README → список расхождений (пусто — годно)."""
    a, b = launch_rule(hq), launch_rule(readme)
    out = [f"нет правила в {n}" for n, x in (("hq.tmpl", a), ("README", b)) if x is None]
    if a is not None and b is not None and a != b:
        out.append("правило в hq.tmpl и README различается")
    out += [f"в правиле нет «{w[:40]}…»" for w in LAUNCH_RULE_MUST if a is not None and w not in a]
    out += [f"прежнее правило в {n}: «{w[:40]}…»" for w in LAUNCH_RULE_OLD
            for n, x in (("hq.tmpl", hq), ("README", readme)) if w in " ".join(x.split())]
    out += [f"нет живого запроса в {n}" for n, x, w in (("hq.tmpl ROLE-11", hq, LIVE_WORD_ROLE),
                                                       ("hq.tmpl SCHED", hq, LIVE_WORD_PARA),
                                                       ("README", readme, LIVE_WORD_PARA)) if w not in " ".join(x.split())]
    return out


def launch_rule_tests():
    """metis-1052: правило запуска окон одно — в ROLE-11 и SCHED роли Зевса и в README пульта; мутанты — откат правки."""
    hq = read(os.path.join(ROLES, "hq.tmpl"))
    readme = read(os.path.join(os.path.dirname(os.path.dirname(PLUGIN)), "README.md"))
    got = launch_rule_problems(hq, readme)
    check(f"metis-1052: правило запуска окон одно и одинаковое в hq.tmpl и README {got}", got == [])
    check("metis-1052: ROLE-11 ссылается на правило, упавшее окно — без вопроса владельцу",
          "упавшее окно поднимаешь сам, без вопроса владельцу, — по правилу запуска окон" in " ".join(hq.split()))
    rule = launch_rule(hq) or ""
    mutants = {
        "откат ROLE-11 (--restart по слову владельца)": (hq + "\n" + LAUNCH_RULE_OLD[0], readme),
        "откат SCHED (запуск по слову владельца)": (hq + "\n- " + LAUNCH_RULE_OLD[1] + " — вопросом", readme),
        "откат техперезапуска": (hq, readme + "\n- " + LAUNCH_RULE_OLD[2] + ":"),
        "правила нет в README": (hq, readme.replace(LAUNCH_RULE_START, "")),
        "README расходится с hq.tmpl": (hq, readme.replace("по заявкам Зевса.", "по слову владельца.", 1)),
        "в правиле третий случай слова": (hq.replace("в двух случаях", "в трёх случаях", 1), readme),
        "откат ROLE-11 к limit request (слово в чате запуск не открывает)": (hq + "\n  " + LAUNCH_RULE_OLD[3] + ";", readme),
        "нет живого запроса в ROLE-11": (" ".join(hq.split()).replace(LIVE_WORD_ROLE, "", 1), readme),
        "нет живого запроса в SCHED": (" ".join(hq.split()).replace(LIVE_WORD_PARA, "", 1), readme),
        "нет живого запроса в README": (hq, " ".join(readme.split()).replace(LIVE_WORD_PARA, "", 1)),
    }
    alive = [n for n, (h, r) in mutants.items() if not launch_rule_problems(h, r)]
    check(f"metis-1052: мутанты правила запуска окон убиты (выжили: {alive})", rule and not alive)


# правило малого (план трения 13.12, п. 1.4): Зевс сам делает разовое и короткое без контекста направления
SMALL_RULE = "**Правило малого (план трения 13.12, п. 1.4).**"
SMALL_RULE_MUST = ("прочитать файл, который владелец принёс", "Не гоняй такую задачу по направлениям",
                   "Направлению отдаёшь, когда нужен код проекта, PR, журнал или план направления",
                   "Права это не расширяет")
# прежние формулировки, которые велели отдавать всё или запрещали делать самому
SMALL_RULE_OLD = ("код и длинные файлы сам не читаешь, задачи раздаёшь",
                  "- мелкое, личное, разовое, сайт с входами владельца — мастерская",
                  "- прочитать код или длинный файл — субагент Explore, тебе приходит итог;")


def small_rule_problems(hq):
    """п. 1.4 плана трения: правило малого одно, прежние запреты не вернулись → список расхождений."""
    t = " ".join(hq.split())
    out = [] if t.count(SMALL_RULE) == 1 else ["правила малого нет или оно не одно"]
    out += [f"в правиле нет «{w[:40]}…»" for w in SMALL_RULE_MUST if w not in t]
    out += [f"прежняя формулировка: «{w[:40]}…»" for w in SMALL_RULE_OLD if w in t]
    return out


def small_rule_tests():
    hq = read(os.path.join(ROLES, "hq.tmpl"))
    got = small_rule_problems(hq)
    check(f"п. 1.4: правило малого одно, прежних запретов нет {got}", got == [])
    flat = " ".join(hq.split())
    mutants = {
        "правило удалено": flat.replace(SMALL_RULE, "", 1),
        "правило задвоено": flat + " " + SMALL_RULE,
        "нет отсылки на направление": flat.replace("Не гоняй такую задачу по направлениям", "", 1),
        "нет оговорки о правах": flat.replace("Права это не расширяет", "", 1),
        "прежний запрет читать": flat + " " + SMALL_RULE_OLD[0],
        "прежнее «мелкое — мастерская»": flat + " " + SMALL_RULE_OLD[1],
        "прежнее «читать — Explore»": flat + " " + SMALL_RULE_OLD[2],
    }
    alive = [n for n, h in mutants.items() if not small_rule_problems(h)]
    check(f"п. 1.4: мутанты правила малого убиты (выжили: {alive})", not alive)


def main():
    hook_tests()
    template_tests()
    launch_rule_tests()
    small_rule_tests()
    build_test()
    bad = results.count(False)
    print(f"{len(results) - bad}/{len(results)} проверок прошли")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
