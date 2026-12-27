#!/usr/bin/env python3
"""pantheon direction check: долги metis-1046 и metis-1318 — странный AGENTS.md, planned без «да», ответ project-tools не
словарём, журнал окна вопросов, закрытый окну роли. Временный HOME, как в test_direction.py.
Запуск: python3 -I plugins/pantheon/tests/test_direction_debts.py  (код выхода 0 — все прошли)
"""
import atexit
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _py311 import PY311  # CLI pantheon — только на Python 3.11+

ROOT = os.path.realpath(tempfile.mkdtemp(prefix="direction-debts-"))
atexit.register(shutil.rmtree, ROOT, True)
tempfile.tempdir = os.environ["TMPDIR"] = ROOT

LIB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lib")
sys.path.insert(0, LIB)
import dircheck  # noqa: E402 — из lib, путь добавлен строкой выше

HOME = os.path.join(ROOT, "home")
PAN, STATE = os.path.join(HOME, "ai", "pantheon"), os.path.join(HOME, "state")
REPO = os.path.join(HOME, "projects", "demo")
AGENTS = os.path.join(REPO, "AGENTS.md")
BOARD = os.path.join(STATE, "owner-log", "board.jsonl")
ASK = "ваше «Да…» в окне вопросов или галочка"
results = []


def check(name, cond, detail=""):
    results.append(bool(cond))
    print(("ok   " if cond else "FAIL ") + name + ("" if cond or not detail else f"\n     {detail}"))


def write(p, text):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as fh:
        fh.write(text)


def run(name, verb="check"):
    """(код, stdout, stderr) direction <verb>; завис — код None."""
    env = {"PATH": os.environ["PATH"], "HOME": HOME, "PANTHEON_HOME": PAN, "PANTHEON_STATE": STATE,
           "PANTHEON_NO_NOTIFY": "1"}
    try:
        r = subprocess.run([PY311, "-I", os.path.join(LIB, "run.py"), "direction", verb, name], env=env,
                           capture_output=True, text=True, timeout=60)
    except subprocess.TimeoutExpired:
        return None, "", "завис"
    return r.returncode, r.stdout, r.stderr


def yes(*names):
    iso = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime())
    write(BOARD, "".join(json.dumps({"time": iso, "kind": "answer", "id": "x-0001", "answer": "Да — завести",
                                     "question": f"Завести направление {n}?"}, ensure_ascii=False) + "\n" for n in names))


def setup():
    entry = lambda name, folder, extra="": (
        f'[[direction]]\nname = "{name}"\nproject = "p"\nfolders = ["{folder}"]\n{extra}'
        'does = "Демо"\ndoes_not = "Чужое"\nexamples = ["раз", "два", "три"]\n')
    write(os.path.join(PAN, "directions.toml"),
          entry("iris-demo", "~/projects/demo") + entry("iris-later", "~/projects/later-not-yet", "planned = true\n")
          + entry("iris-early", "~/projects/demo", "planned = true\n"))
    write(os.path.join(PAN, "decisions.md"), "| 15.10.2026 | Новое направление `iris-demo`. Ваши слова: «да» | — |\n")
    write(os.path.join(REPO, "package.json"), json.dumps({"dependencies": {"next": "^16.0.0"}}))


def test_agents_md():
    os.mkfifo(AGENTS)
    code, out, err = run("iris-demo")
    check("AGENTS.md — FIFO: проверка не виснет, предупреждение об инструментах есть",
          code == 1 and "ВНИМАНИЕ" in out and "next-devtools" in out, f"{code} {out[-300:]} {err[-300:]}")
    os.remove(AGENTS)
    tool = os.path.join(ROOT, "tool-ok")
    fake_tool(tool, '{"missing": [{"tool": "context7", "stack": "next"}]}')
    refusal = "Отказ: context7 — не нужен.\n"
    write(AGENTS, refusal)
    check("отказ в AGENTS.md снимает предупреждение", dircheck.folder_tools_warning(tool, REPO, "demo") is None)
    write(AGENTS, "x\n" * (2 << 20) + refusal)
    check("AGENTS.md читается до 4 МиБ: отказ за пределом не прочитан",
          "context7 (next)" in (dircheck.folder_tools_warning(tool, REPO, "demo") or ""))
    with open(AGENTS, "wb") as fh:
        fh.write(b"\xff\xfe\n" + refusal.encode())
    check("AGENTS.md не в UTF-8: без падения, отказ виден", dircheck.folder_tools_warning(tool, REPO, "demo") is None)
    os.remove(AGENTS)
    target, missing = os.path.join(ROOT, "target.md"), os.path.join(ROOT, "нет-такого")
    write(target, refusal)
    os.symlink(target, AGENTS)
    check("AGENTS.md — ссылка на обычный файл: читается", dircheck.read_plain(AGENTS) == refusal)
    os.remove(AGENTS)
    os.mkdir(AGENTS)
    code, out, err = run("iris-demo")
    check("AGENTS.md — папка: проверка не падает, предупреждение об инструментах есть",
          code == 1 and "ВНИМАНИЕ" in out and "Traceback" not in err, f"{code} {out[-300:]} {err[-300:]}")
    fifo = os.path.join(ROOT, "fifo")
    os.mkfifo(fifo)
    spare = os.open(os.devnull, os.O_RDONLY)  # наименьший свободный fd: утечка сдвинула бы его
    os.close(spare)
    got = [dircheck.read_plain(p) for p in (AGENTS, fifo, missing, os.devnull, target)]
    after = os.open(os.devnull, os.O_RDONLY)
    os.close(after)
    check("папка, FIFO, нет файла, устройство — пусто, обычный файл — текст", got == ["", "", "", "", refusal], got)
    check("файловые дескрипторы не утекают", after == spare, f"{spare} → {after}")
    os.rmdir(AGENTS)


def fake_tool(path, answer):
    write(path, f"#!/bin/sh\ncat <<'X'\n{answer}\nX\n")
    os.chmod(path, 0o755)


def test_not_dict():
    tool = os.path.join(ROOT, "tool-bad")
    for answer, kind in (("[1]", "list"), ("null", "NoneType"), ('"x"', "str")):
        fake_tool(tool, answer)
        try:
            line = dircheck.folder_tools_warning(tool, REPO, "demo")
        except AttributeError as e:
            line = f"AttributeError: {e}"
        check(f"check --json вернул {answer} — строка «вернул не словарь, а {kind}»",
              line and line.startswith("ВНИМАНИЕ demo") and f"вернул не словарь, а {kind}" in line, line)
    fake_tool(tool, "не json")
    check("не JSON — молча, как раньше", dircheck.folder_tools_warning(tool, REPO, "demo") is None)
    # metis-1683: имена из чужого JSON — не строки и с управляющими символами
    fake_tool(tool, '{"missing": [{"tool": 5, "stack": ["a"]}, {"tool": "x\\u001b[31m", "stack": "n\\next\\u202e"}]}')
    try:
        line = dircheck.folder_tools_warning(tool, REPO, "demo")
    except TypeError as e:
        line = f"TypeError: {e}"
    check("нестроковые tool и stack не роняют, управляющие символы вырезаны",
          line and "5 (['a']), x[31m (next)." in line and line.isprintable(), repr(line))


def test_planned():
    code, out, err = run("iris-later")
    check("planned = true без «да»: обе строки о «да» — «НЕТ», «запланировано» видно, код 1",
          code == 1 and "НЕТ     ваше «да» в decisions.md" in out and "НЕТ     " + ASK in out
          and "готово  запланировано" in out and "папки направления есть" not in out, out + err)
    decisions = os.path.join(PAN, "decisions.md")
    write(decisions, "| 15.10.2026 | Направления `iris-later`, `iris-early`, `iris-demo`. Ваши слова: «да» | — |\n")
    check("planned = true: строки decisions.md без галочки мало — код 1", run("iris-later")[0] == 1)
    yes("iris-later", "iris-early")
    code, out, err = run("iris-later")
    check("planned = true с «да»: код 0, обе строки «готово»",
          code == 0 and "готово  ваше «да»" in out and "готово  " + ASK in out and "НЕТ" not in out, out + err)
    code, out, _ = run("iris-early")
    check("planned = true, а папки уже есть: полная сверка, «запланировано» не пишется",
          code == 1 and "запланировано" not in out and "готово  папки направления есть" in out, out)


def test_unseen_log():
    zlog = os.path.join(STATE, "owner-log", "zeus.md")
    note = "не видно из окна — сверка consent"
    ask = lambda out: next((l for l in out.splitlines() if ASK in l), "")
    if os.path.exists(BOARD):
        os.remove(BOARD)
    write(zlog, "")
    code, out, _ = run("iris-demo")
    check("журнал окна вопросов читается, «да» нет — просто «НЕТ»",
          code == 1 and ask(out).startswith("НЕТ") and note not in out, out)
    os.chmod(zlog, 0)
    for name in ("iris-demo", "iris-later"):
        code, out, err = run(name)
        check(f"{name}: журнал закрыт (окно роли) — «{note}», по-прежнему «НЕТ», код 1",
              code == 1 and ask(out).startswith("НЕТ") and note in ask(out) and "pantheon consent" in ask(out), out + err)
    code, out, err = run("iris-demo", "init")
    check("direction init: журнал закрыт — та же приписка у «НЕТ», код 1, ничего не создано",
          code == 1 and ask(out).startswith("НЕТ") and note in ask(out) and "ничего не создано" in out, out + err)
    yes("iris-demo")
    _, out, _ = run("iris-demo")
    check("журнал закрыт, но галочка на доске есть — «готово» без пометки",
          ask(out).startswith("готово") and note not in out, out)
    os.chmod(zlog, 0o600)


def main():
    setup()
    test_agents_md()
    test_not_dict()
    test_planned()
    test_unseen_log()
    print(f"\n{sum(results)} из {len(results)} прошли")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
