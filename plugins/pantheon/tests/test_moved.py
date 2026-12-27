#!/usr/bin/env python3
"""pantheon migrate-paths и check --moved (metis-0899): одна таблица переносов, временный HOME.
Старые пути в тесте собраны из частей: так файл сам не попадает под check --moved."""
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _py311 import PY311, mkroot  # CLI pantheon — только на Python 3.11+
import tempfile
import atexit as _atexit
import shutil as _shutil
_ROOT = mkroot("moved-root-")  # окно роли: metis-0941
tempfile.tempdir = _ROOT
os.environ["TMPDIR"] = _ROOT
_atexit.register(_shutil.rmtree, _ROOT, True)
# pgrep подставной для всех запусков CLI: настоящий видит `sessync _run` этого Mac, migrate-paths отказывает — и тест
# падал при сборке карты плановым проходом (metis-1542). Есть файл BUSY — «sessync идёт».
_BIN = os.path.join(_ROOT, "bin")
BUSY = os.path.join(_BIN, "busy")
os.mkdir(_BIN)
with open(os.path.join(_BIN, "pgrep"), "w", encoding="utf-8") as _fh:
    _fh.write(f"#!/bin/sh\n[ -e {shlex.quote(BUSY)} ] && echo 1\n")
os.chmod(os.path.join(_BIN, "pgrep"), 0o755)
os.environ["PATH"] = _BIN + os.pathsep + os.environ["PATH"]
# и замок sessync — свой: вызовы migrate внутри теста читают XDG_STATE_HOME и HOME этого процесса (metis-1542)
STATE = os.path.join(_ROOT, "state")
os.environ["XDG_STATE_HOME"] = STATE

RUN_PY = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lib", "run.py")
MOVED_PY = os.path.join(os.path.dirname(RUN_PY), "moved.py")
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
results = []
P = "projects"
AK, WS, FIN = f"{P}/agent-kit", f"{P}/workshop", f"{P}/other/finances"   # старые пути от HOME


def check(name, cond):
    results.append(bool(cond))
    print(("ok   " if cond else "FAIL ") + name)


def write(p, text, mode="w"):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, mode, **({} if "b" in mode else {"encoding": "utf-8"})) as fh:
        fh.write(text)


def read(p):
    with open(p, encoding="utf-8") as fh:
        return fh.read()


def snapshot(root):
    out = {}
    for d, dirs, names in os.walk(root):
        for x in names + [y for y in dirs if os.path.islink(os.path.join(d, y))]:
            p = os.path.join(d, x)
            out[os.path.relpath(p, root)] = (hashlib.sha256(open(p, "rb").read()).hexdigest()
                                             if os.path.isfile(p) and not os.path.islink(p) else "dir")
        for x in dirs:
            out.setdefault(os.path.relpath(os.path.join(d, x), root), "dir")
    return out


def main():
    tmp = os.path.realpath(tempfile.mkdtemp(prefix="moved-test-"))
    key = lambda rel: re.sub(r"[^A-Za-z0-9]", "-", tmp + "/" + rel)   # ключ истории Claude Code
    env = {"PATH": os.environ["PATH"], "HOME": tmp, "PANTHEON_HOME": os.path.join(tmp, "ai", "pantheon"),
           "PANTHEON_STATE": os.path.join(tmp, "state"), "PANTHEON_NO_NOTIFY": "1"}
    run = lambda *a: subprocess.run([PY311, "-I", RUN_PY, *a], env=env, capture_output=True, text=True)

    # старые папки на месте; файлы со старыми путями во всех видах
    for rel in (AK, f"{WS}/avito", FIN):
        os.makedirs(os.path.join(tmp, rel))
    task = os.path.join(tmp, "ai", "pantheon", "directions", "metis-pantheon", "tasks", "metis-0001.md")
    write(task, f"---\nstatus: done\ntouches: [~/{AK}/plugins/x.py]\n---\nсм. ~/{AK}. И $HOME/{WS}/avito, "
                f"/Users/someone/{FIN}/a.csv и {tmp}/{AK}/README.md.\nНе путь: ~/{AK}-old, ~/{AK}.git, ~/{P}/workshopx\n")
    agent = os.path.join(tmp, ".claude", "agents", "x.md")
    write(agent, f"папка ~/{WS}/<задача>\n")
    mem_dir = os.path.join(tmp, ".claude", "projects", key(AK), "memory")
    write(os.path.join(mem_dir, "MEMORY.md"), f"история — ~/.claude/projects/{key(AK)}/; worktree — "
                                              f"{key(AK)}--claude-worktrees-a1\n")
    transcript = os.path.join(tmp, ".claude", "projects", key(AK), "s1.jsonl")
    write(transcript, json.dumps({"cwd": f"{tmp}/{AK}"}) + "\n")
    wt_hist = os.path.join(tmp, ".claude", "projects", key(AK) + "--claude-worktrees-a1", "s2.jsonl")
    write(wt_hist, "{}\n")
    ws_hist = os.path.join(tmp, ".claude", "projects", key(f"{WS}/avito"), "s3.jsonl")
    write(ws_hist, "{}\n")
    write(os.path.join(tmp, ".claude", "history.jsonl"), f'{{"project": "{tmp}/{AK}"}}\n')
    write(os.path.join(tmp, ".claude", "plugins", "cache", "c.py"), f"~/{AK}\n")
    gitf = os.path.join(tmp, "ai", "pantheon", ".git", "COMMIT_EDITMSG")
    write(gitf, f"~/{AK}\n")
    personal = os.path.join(tmp, "ai", "knowledge", "Areas", "money.md")
    write(personal, f"~/{FIN}\n")
    binary = os.path.join(tmp, "ai", "bin.dat")
    write(binary, b"\0" + f"~/{AK}".encode(), "wb")
    code = os.path.join(tmp, AK, "README.md")
    write(code, f"код: ~/{WS}\n")
    wt_code = os.path.join(tmp, AK, ".claude", "worktrees", "a1", "README.md")
    write(wt_code, f"код: ~/{WS}\n")
    # Д3: соседние живые папки с тем же началом ключа и настоящая подпапка (у неё ключ тоже с хвостом)
    hist = lambda rel: os.path.join(tmp, ".claude", "projects", key(rel), "s.jsonl")
    for rel in (f"{AK}-old", f"{P}/workshop_notes", f"{AK}-x", f"{AK}/plugins", f"{AK}/x"):
        os.makedirs(os.path.join(tmp, rel), exist_ok=True)
    for rel in (f"{AK}-old", f"{AK}-v2", f"{P}/workshop_notes", f"{AK}-x", f"{AK}/plugins"):
        write(hist(rel), "{}\n")   # agent-kit-v2 — папки нет; agent-kit/x и agent-kit-x — ключ один, неоднозначно
    write(os.path.join(tmp, "ai", "pantheon", "notes.md"),
          f"история {key(AK + '-old')} и {key(AK + '/plugins')}; {key(P + '/workshop_notes')}\n")
    # argus-2 Б1: код agent-kit (настоящие тесты и данные guard) migrate-paths не переписывает
    guard_copy = os.path.join(tmp, AK, "plugins", "guard")
    _shutil.copytree(os.path.join(REPO, "plugins", "guard"), guard_copy,
                     ignore=_shutil.ignore_patterns("__pycache__", "*.pyc"))
    guard_before = snapshot(guard_copy)
    # Д2 argus-2: ссылка-файл в ~/ai на внешний файл со старым путём — не переписывается
    ext = os.path.join(_ROOT, "external.md")
    write(ext, f"~/{AK}\n")
    os.symlink(ext, os.path.join(tmp, "ai", "link.md"))
    cj = os.path.join(tmp, ".claude.json")
    write(cj, json.dumps({"projects": {f"{tmp}/{AK}": {"hasTrustDialogAccepted": True, "allowedTools": ["x"]},
                                       f"{tmp}/{WS}/avito": {"hasTrustDialogAccepted": True},
                                       "/other": {"lastCwd": f"{tmp}/{FIN}/sub"}}, "n": 1}, indent=2))

    r = run("migrate-paths")
    check("migrate-paths без переноса — код 2, подсказка", r.returncode == 2 and "agent-kit|workshop|finances" in r.stderr)
    r = run("migrate-paths", "nope", "--dry-run")
    check("migrate-paths с неизвестным переносом — код 2", r.returncode == 2 and "nope" in r.stderr)
    r = run("migrate-paths", "agent-kit", "--bogus")
    check("migrate-paths с неизвестным флагом — код 2", r.returncode == 2 and "--bogus" in r.stderr)

    before = snapshot(tmp)
    r = run("migrate-paths", "agent-kit", "workshop", "finances", "--dry-run")
    out = r.stdout
    check("--dry-run до переноса: код 0, план есть, «внимание» про старую папку",
          r.returncode == 0 and "внимание agent-kit: старая папка ещё на месте" in out and "итог: файлов" in out
          and "--dry-run, ничего не изменено" in out)
    check("--dry-run: в плане карточка (закрытая), роль, автопамять, код agent-kit, история, ~/.claude.json",
          "~/ai/pantheon/directions/metis-pantheon/tasks/metis-0001.md: 5" in out and "~/.claude/agents/x.md: 1" in out
          and "MEMORY.md: 2" in out and f"~/{AK}/README.md" not in out and "plugins/guard" not in out
          and f"история {key(AK)} → {key('ai/agent-kit')}" in out and "~/.claude.json: 3" in out
          and f"история {key(f'{WS}/avito')} → {key('ai/workshop/avito')}" in out)
    check("--dry-run: транскрипты, history.jsonl, .git, плагины, worktree, личное, двоичное — вне плана",
          "s1.jsonl" not in out and "history.jsonl" not in out and ".git" not in out and "plugins/cache" not in out
          and "worktrees/a1" not in out and "money.md" not in out and "bin.dat" not in out)
    check("--dry-run: папка истории worktree — в плане, план истории и предупреждение про sessync в конце",
          f"история {key(AK)}--claude-worktrees-a1 → {key('ai/agent-kit')}--claude-worktrees-a1 (worktree)" in out
          and "план истории: папок" in out and out.rstrip().splitlines()[-1].startswith("внимание: sessync увидит")
          and "sessync deletes --apply" in out.rstrip().splitlines()[-1])
    check("--dry-run ничего не меняет на диске", snapshot(tmp) == before)
    r = run("migrate-paths", "agent-kit")
    check("без --dry-run до переноса — отказ, код 1, ничего не изменено",
          r.returncode == 1 and "отказ   agent-kit: старая папка ещё на месте" in r.stdout and snapshot(tmp) == before)

    r = run("check", "--moved")
    check("check --moved до переноса: старые пути не ищет, код 0",
          r.returncode == 0 and "перенос agent-kit ещё не сделан" in r.stdout and "старых путей нет" in r.stdout)
    cj_before = read(cj)
    r = run("check", "--quiet")
    check("check --quiet до переноса: ~/.claude.json не тронут (чинит только сделанные переносы)",
          read(cj) == cj_before and "moved:" not in r.stdout)

    # перенос папок (его делает плановый проход), затем check и migrate
    os.makedirs(os.path.join(tmp, "ai", "life"))
    os.rename(os.path.join(tmp, AK), os.path.join(tmp, "ai", "agent-kit"))
    os.rename(os.path.join(tmp, WS), os.path.join(tmp, "ai", "workshop"))
    os.rename(os.path.join(tmp, FIN), os.path.join(tmp, "ai", "life", "finances"))
    code, wt_code, guard_copy = (p.replace(f"/{AK}/", "/ai/agent-kit/") for p in (code, wt_code, guard_copy))
    r = run("check", "--moved")
    check("check --moved после переноса: файлы со старыми путями — предупреждение, код 1; личное тоже",
          r.returncode == 1 and "предупреждение · старый путь · ~/ai/pantheon/directions" in r.stdout
          and "~/.claude.json" in r.stdout and "s1.jsonl" not in r.stdout and "history.jsonl" not in r.stdout
          and "личное ~/ai/knowledge" in r.stdout and ": 1 файлов — его меняет Мнемозина" in r.stdout)
    check("check --moved: имени личного файла и кода agent-kit в выводе нет (argus-2 Б2, Б1)",
          "money" not in r.stdout and "Areas/" not in r.stdout and "plugins/guard" not in r.stdout)
    r = run("check")
    check("pantheon check: старые пути — строкой «предупреждение», на код выхода не влияют",
          "предупреждение · старый путь" in r.stdout)

    new_av = os.path.join(tmp, ".claude", "projects", key("ai/workshop/avito"))
    write(os.path.join(new_av, "keep.jsonl"), "{}\n")
    write(os.path.join(new_av, "s3.jsonl"), "другой\n")   # одноимённый файл: конфликт, прежний остаётся
    tr_before = read(transcript)
    write(BUSY, "")
    before = snapshot(tmp)
    r = run("migrate-paths", "agent-kit", "workshop", "finances")
    check("идёт sessync (CLI берёт pgrep теста, а не этого Mac): отказ, код 1, ничего не изменено",
          r.returncode == 1 and "отказ   идёт sessync" in r.stdout and snapshot(tmp) == before)
    os.remove(BUSY)
    r = run("migrate-paths", "agent-kit", "workshop", "finances")
    out = r.stdout
    check("слияние истории: одноимённый файл — конфликт, код 1, файл и старая папка на месте, остальное сделано",
          r.returncode == 1 and f"конфликт файл {key('ai/workshop/avito')}/s3.jsonl" in out
          and read(os.path.join(new_av, "s3.jsonl")) == "другой\n" and os.path.isfile(ws_hist)
          and os.path.isfile(os.path.join(new_av, "keep.jsonl"))
          and os.path.isdir(os.path.join(tmp, ".claude", "projects", key("ai/agent-kit"))))
    text = read(task)
    check("карточка: все виды путей заменены, похожие — нет",
          "touches: [~/ai/agent-kit/plugins/x.py]" in text and "см. ~/ai/agent-kit." in text
          and "$HOME/ai/workshop/avito" in text and "/Users/someone/ai/life/finances/a.csv" in text
          and f"{tmp}/ai/agent-kit/README.md" in text and f"~/{AK}-old" in text and f"~/{AK}.git" in text
          and f"~/{P}/workshopx" in text)
    check("роль заменена; код agent-kit на новом месте — нет (его меняет PR)",
          read(agent) == "папка ~/ai/workshop/<задача>\n" and read(code) == f"код: ~/{WS}\n")
    check("копия plugins/guard в ~/ai/agent-kit побайтно прежняя — набор guard не сломан (argus-2 Б1)",
          snapshot(guard_copy) == guard_before)
    check("ссылка-файл в ~/ai: внешний файл не тронут, ссылка на месте",
          read(ext) == f"~/{AK}\n" and os.path.islink(os.path.join(tmp, "ai", "link.md")))
    pk = lambda rel: os.path.isfile(hist(rel))
    check("история: соседи agent-kit-old, agent-kit-v2, workshop_notes и неоднозначный agent-kit-x — на месте",
          all(pk(x) for x in (f"{AK}-old", f"{AK}-v2", f"{P}/workshop_notes", f"{AK}-x"))
          and not os.path.lexists(hist("ai/agent-kit-old")) and not os.path.lexists(hist("ai/agent-kit-x")))
    check("история: настоящая подпапка agent-kit/plugins — под новым ключом",
          not pk(f"{AK}/plugins") and os.path.isfile(hist("ai/agent-kit/plugins")))
    notes = read(os.path.join(tmp, "ai", "pantheon", "notes.md"))
    check("ключи в тексте: подпапка заменена, соседи — нет",
          key("ai/agent-kit/plugins") in notes and key(AK + "-old") in notes and key(P + "/workshop_notes") in notes)
    mem = read(os.path.join(tmp, ".claude", "projects", key("ai/agent-kit"), "memory", "MEMORY.md"))
    check("автопамять: папка под новым ключом, ключ в тексте заменён, ключ worktree — нет",
          f"projects/{key('ai/agent-kit')}/" in mem and f"{key('ai/agent-kit')}--claude-worktrees-a1" in mem
          and key(AK) not in mem)
    new_wt = os.path.join(tmp, ".claude", "projects", key("ai/agent-kit") + "--claude-worktrees-a1", "s2.jsonl")
    check("история worktree перенесена под новый ключ, транскрипт внутри побайтно тот же",
          not os.path.lexists(os.path.dirname(wt_hist)) and read(new_wt) == "{}\n")
    check("транскрипт, history.jsonl, .git, плагины, worktree, личное, двоичное — не тронуты",
          read(transcript.replace(key(AK), key("ai/agent-kit"))) == tr_before
          and f"{tmp}/{AK}" in read(os.path.join(tmp, ".claude", "history.jsonl"))
          and read(gitf) == f"~/{AK}\n" and read(os.path.join(tmp, ".claude", "plugins", "cache", "c.py")) == f"~/{AK}\n"
          and read(wt_code) == f"код: ~/{WS}\n" and read(personal) == f"~/{FIN}\n"
          and open(binary, "rb").read() == b"\0" + f"~/{AK}".encode())
    data = json.load(open(cj, encoding="utf-8"))
    check("~/.claude.json: записи под новым ключом с доверием и allowedTools, строки заменены, прочее как было",
          data["projects"].get(f"{tmp}/ai/agent-kit") == {"hasTrustDialogAccepted": True, "allowedTools": ["x"]}
          and data["projects"].get(f"{tmp}/ai/workshop/avito") == {"hasTrustDialogAccepted": True}
          and data["projects"]["/other"]["lastCwd"] == f"{tmp}/ai/life/finances/sub" and data["n"] == 1
          and f"{tmp}/{AK}" not in data["projects"])
    r = run("migrate-paths", "agent-kit", "finances")
    check("повтор: замен нет, код 0", r.returncode == 0 and "итог: файлов 0, замен 0, папок истории 0, замен в "
          "~/.claude.json 0" in r.stdout)
    r = run("check", "--moved")
    check("check --moved после замены: осталось только личное — код 1, числом, без имени; карточки нет",
          r.returncode == 1 and "личное ~/ai/knowledge" in r.stdout and "money" not in r.stdout
          and "metis-0001" not in r.stdout)
    # argus-2 Б2: тревога планового прохода (check --quiet) — личное только числом
    with __import__("contextlib").suppress(OSError):
        os.remove(os.path.join(tmp, "state", "moved-check.stamp"))
    run("check", "--quiet")
    alerts = os.path.join(tmp, "ai", "pantheon", "alerts.md")
    al = read(alerts) if os.path.isfile(alerts) else ""
    check("check --quiet: тревога о старых путях есть, имени личного файла в alerts.md нет",
          "старые пути перенесённых папок" in al and "money" not in al and "Areas/" not in al)
    os.remove(personal)
    r = run("check", "--moved")
    check("check --moved: старых путей нет — код 0", r.returncode == 0 and "старых путей нет" in r.stdout)

    # ключ .claude.json уже есть под новым путём — старая запись остаётся, код 1
    write(cj, json.dumps({"projects": {f"{tmp}/{FIN}": {"a": 1}, f"{tmp}/ai/life/finances": {"b": 2}}}))
    r = run("migrate-paths", "finances")
    data = json.load(open(cj, encoding="utf-8"))
    check("конфликт ~/.claude.json: обе записи на месте, код 1",
          r.returncode == 1 and "конфликт ~/.claude.json" in r.stdout
          and data["projects"] == {f"{tmp}/{FIN}": {"a": 1}, f"{tmp}/ai/life/finances": {"b": 2}})
    # тик (check --quiet) сам чинит ключи, которые вернуло окно, открытое до переноса; check --moved — только смотрит
    write(cj, json.dumps({"projects": {f"{tmp}/{AK}": {"hasTrustDialogAccepted": True}, "/other": {}}}))
    cj_before = read(cj)
    run("check", "--moved")
    check("check --moved: ~/.claude.json не переписывает", read(cj) == cj_before)
    r = run("check", "--quiet")
    data = json.load(open(cj, encoding="utf-8"))
    check("check --quiet: старый ключ ~/.claude.json — под новым путём, строка moved: в выводе",
          data["projects"] == {f"{tmp}/ai/agent-kit": {"hasTrustDialogAccepted": True}, "/other": {}}
          and "moved: ~/.claude.json: 1" in r.stdout)
    write(cj, json.dumps({"projects": {f"{tmp}/{FIN}": {"a": 1}, f"{tmp}/ai/life/finances": {"b": 2}}}))
    r1, r2 = run("check", "--quiet"), run("check", "--quiet")
    check("check --quiet: конфликт — обе записи целы, строка один раз, а не каждый проход",
          "moved: конфликт ~/.claude.json" in r1.stdout and "moved:" not in r2.stdout
          and len(json.load(open(cj, encoding="utf-8"))["projects"]) == 2)
    conflict = read(cj)
    write(cj, "{}")
    run("check", "--quiet")   # чистый проход забывает прошлую строку
    write(cj, conflict)
    check("check --quiet: конфликт, чистый проход, тот же конфликт — строка печатается снова (metis-1320)",
          "moved: конфликт ~/.claude.json" in run("check", "--quiet").stdout)
    # исключение из claude_json не срывает проверку и не повторяется каждый проход
    stamp = os.path.join(tmp, "state", "moved-check.stamp")
    with __import__("contextlib").suppress(OSError):
        os.remove(stamp)
    code = ("import sys; sys.path.insert(0, sys.argv[1]); import pantheon as P\n"
            "def boom(*a, **k): raise RuntimeError('проба')\n"
            "P.moved_mod().claude_json = boom\n"
            "P.check_moved(True, False)\n")
    crash = lambda: subprocess.run([PY311, "-I", "-c", code, os.path.dirname(RUN_PY)], env=env, capture_output=True,
                                   text=True)
    r1 = crash()
    went_on = os.path.isfile(stamp)
    r2 = crash()
    check("check --quiet: исключение claude_json — строка «moved: сбой починки» один раз, проверка идёт дальше",
          r1.returncode == 0 and "moved: сбой починки ~/.claude.json: RuntimeError: проба" in r1.stdout and went_on
          and r2.returncode == 0 and "moved: сбой починки" not in r2.stdout)
    write(cj, "{не json")
    r = run("check", "--quiet")
    check("check --quiet: битый ~/.claude.json — не тронут, строка о сбое", read(cj) == "{не json" and "moved: сбой" in r.stdout)

    edge_cases()
    history_cases()
    link_cases()
    surrogate_cases()
    print(f"\n{sum(results)} из {len(results)} прошли")
    sys.exit(0 if all(results) else 1)


def made_home(prefix):
    """Временный HOME с уже перенесёнными папками. → (moved, home, ключ пути от HOME, путь в папке истории)."""
    M = load_moved()
    M.sessync_running = lambda: False
    home = os.path.join(os.path.realpath(tempfile.mkdtemp(prefix=prefix)), "h")
    for rel in ("ai/agent-kit", "ai/workshop", "ai/life/finances"):
        os.makedirs(os.path.join(home, rel))
    key = lambda rel: re.sub(r"[^A-Za-z0-9]", "-", home + "/" + rel)
    hp = lambda rel, *more: os.path.join(home, ".claude", "projects", key(rel), *more)
    return M, home, key, hp


def link_cases():
    """Ссылки в папках истории и права перенесённых файлов (metis-0942), сбои переименования (metis-1319)."""
    M, home, key, hp = made_home("moved-link-")
    ext = os.path.join(os.path.dirname(home), "ext")
    old_path = f"~/{WS}\n"
    write(os.path.join(ext, "key", "memory", "MEMORY.md"), old_path)
    write(os.path.join(ext, "sub", "s.md"), old_path)
    os.makedirs(os.path.dirname(hp("x")))
    os.symlink(os.path.join(ext, "key"), hp(f"{WS}--claude-worktrees-ln"))   # папка ключа сама ссылка
    log = []
    rc = M.migrate(["workshop"], False, home, out=log.append)
    check("папка ключа — ссылка: не переносится, названа, код 1, memory по ней не переписана",
          rc == 1 and os.path.islink(hp(f"{WS}--claude-worktrees-ln"))
          and not os.path.lexists(hp("ai/workshop--claude-worktrees-ln"))
          and any("папка ключа — ссылка" in x and key(WS) in x for x in log)
          and read(os.path.join(ext, "key", "memory", "MEMORY.md")) == old_path)
    os.remove(hp(f"{WS}--claude-worktrees-ln"))

    # в новой папке ключа подпапка — ссылка наружу: слияние в неё ничего не пишет
    write(hp(f"{WS}", "sub", "a.jsonl"), "a")
    os.makedirs(hp("ai/workshop"))
    os.symlink(os.path.join(ext, "sub"), hp("ai/workshop", "sub"))
    log = []
    rc = M.migrate(["workshop"], False, home, out=log.append)
    check("подпапка-ссылка внутри новой папки ключа: наружу ничего не записано, старое на месте, код 1",
          rc == 1 and os.listdir(os.path.join(ext, "sub")) == ["s.md"] and os.path.isfile(hp(f"{WS}", "sub", "a.jsonl")))
    _shutil.rmtree(hp(f"{WS}"))
    _shutil.rmtree(hp("ai/workshop"))

    # ссылка в самой перенесённой папке — не подпапка: её ключ не уходит как «подпапка»
    os.symlink(ext, os.path.join(home, "ai", "agent-kit", "ln"))
    write(hp(f"{AK}-ln", "s.jsonl"), "a")
    check("ссылка под перенесённой папкой — не подпапка", M.sub_keys("agent-kit", home) == set())

    # права перенесённого файла прежние, а не 0600 временного
    task = os.path.join(home, "ai", "mode.md")
    write(task, old_path)
    os.chmod(task, 0o644)
    M.migrate(["workshop"], False, home, out=lambda x: None)
    check("права перенесённого файла прежние (0644)", read(task) == "~/ai/workshop\n" and os.stat(task).st_mode & 0o777 == 0o644)

    # новая не папка — конфликт, сбой os.rename — сбой; обе ветки кодом 1
    write(hp(f"{WS}-f", "s.jsonl"), "a")
    write(hp("ai/workshop-f"), "файл")
    log = []
    rc = M.migrate(["workshop"], False, home, out=log.append)
    check("история: новая не папка — конфликт, код 1, обе на месте",
          rc == 1 and any("новая не папка" in x for x in log) and read(hp("ai/workshop-f")) == "файл"
          and os.path.isfile(hp(f"{WS}-f", "s.jsonl")))
    os.remove(hp("ai/workshop-f"))
    real_rename = M.os.rename

    def boom(*a, **k):
        raise OSError(5, "сбой переименования (проба)")
    M.os.rename = boom
    try:
        log = []
        rc = M.migrate(["workshop"], False, home, out=log.append)
    finally:
        M.os.rename = real_rename
    check("история: сбой os.rename — строка «сбой история», код 1, папка на месте",
          rc == 1 and any(x.startswith("сбой    история") and "проба" in x for x in log)
          and os.path.isfile(hp(f"{WS}-f", "s.jsonl")))
    _shutil.rmtree(os.path.dirname(home), True)


def surrogate_cases():
    """Соседи по началу пути, удалённые задачи в текстах (metis-1319), суррогат в ~/.claude.json (metis-1320)."""
    M, home, key, hp = made_home("moved-tail-")
    os.makedirs(os.path.join(home, P, "workshop-keep"))
    gone = (f"{WS}-keep-gone", f"{WS}-keep--claude-worktrees-x")
    for rel in (*gone, f"{WS}-push-probe"):
        write(hp(rel, "s.jsonl"), "a")
    note = os.path.join(home, "ai", "n.md")
    keys = " ".join(key(r) for r in (f"{WS}-push-probe", *gone))
    write(note, keys + "\n")
    rc = M.migrate(["workshop"], False, home, out=lambda x: None)
    check("удалённые подпапка и worktree живого соседа workshop-keep — на месте",
          rc == 0 and all(os.path.isdir(hp(r)) for r in gone))
    check("ключ удалённой задачи в тексте заменён, ключи соседа — нет",
          read(note) == " ".join([key("ai/workshop-push-probe"), *(key(r) for r in gone)]) + "\n")
    write(note, key(f"{WS}-push-probe") + "\n")   # после переноса: папка истории уже под новым ключом
    check("check: старый ключ удалённой задачи виден после переноса", M.check(home, ["workshop"])[0] == [(note, 1)])
    os.remove(note)

    cj = os.path.join(home, ".claude.json")
    half = chr(0xd800)
    write(cj, json.dumps({"projects": {f"{home}/{WS}/a": {"t": half}}}))
    log = []
    n, rc = M.claude_json(["workshop"], False, home, out=log.append)
    data = json.loads(read(cj))["projects"]
    check("суррогат в ~/.claude.json: записан без исключения, значение то же",
          (n, rc) == (1, 0) and data == {f"{home}/ai/workshop/a": {"t": half}})
    write(cj, json.dumps({"projects": {f"{home}/{WS}/{half}": {}, f"{home}/ai/workshop/{half}": {}}}))
    log = []
    M.claude_json(["workshop"], False, home, out=log.append)
    check("суррогат в ключе конфликта: строка печатается (кодируется в UTF-8)",
          len(log) == 1 and "\\ud800" in log[0] and log[0].encode("utf-8"))
    _shutil.rmtree(os.path.dirname(home), True)


def load_moved():
    import importlib.util
    spec = importlib.util.spec_from_file_location("moved_t", MOVED_PY)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def edge_cases():
    """Ссылки, done() без новой папки (мутанты argus-2 Д2) и запись целиком (Д2 argus-1)."""
    M = load_moved()
    lock = os.path.join(STATE, "sessync", "lock")
    os.makedirs(lock)
    held = M.sessync_running()
    os.rmdir(lock)
    check("замок sessync берётся из папки состояния теста, а не этого Mac", held and not M.sessync_running())
    tmp = os.path.realpath(tempfile.mkdtemp(prefix="moved-edge-"))
    ext = os.path.join(tmp, "ext")
    write(os.path.join(ext, "agents", "x.md"), f"~/{WS}\n")
    home = os.path.join(tmp, "h")
    os.makedirs(os.path.join(home, "ai"))
    os.symlink(ext, os.path.join(home, ".claude"))   # ~/.claude — ссылка: обходить её нельзя
    log = []
    rc = M.migrate(["workshop"], False, home, out=log.append)
    check("done(): ни старой, ни новой папки — отказ, код 1", rc == 1 and any("новой папки нет" in x for x in log))
    os.makedirs(os.path.join(home, "ai", "workshop"))
    write(os.path.join(home, ".claude.json"), "{не json")
    log = []
    rc = M.migrate(["workshop"], False, home, out=log.append)
    check("migrate: битый ~/.claude.json — код 1, строка «не JSON», файл цел (metis-1320)",
          rc == 1 and any("не JSON" in x for x in log) and read(os.path.join(home, ".claude.json")) == "{не json")
    n, rc = M.claude_json(["workshop"], False, home, out=lambda x: None)
    check("claude_json: битый ~/.claude.json — (0 замен, код 1)", (n, rc) == (0, 1))
    os.remove(os.path.join(home, ".claude.json"))
    log = []
    rc = M.migrate(["workshop"], False, home, out=log.append)
    check("~/.claude — ссылка: внешние файлы не тронуты", rc == 0 and read(os.path.join(ext, "agents", "x.md")) == f"~/{WS}\n")
    # запись целиком: сбой os.replace — ~/.claude.json и файл прежние, временных файлов нет, код 1
    os.remove(os.path.join(home, ".claude"))
    task = os.path.join(home, "ai", "t.md")
    write(task, f"~/{WS}\n")
    cj = os.path.join(home, ".claude.json")
    write(cj, json.dumps({"projects": {f"{home}/{WS}/a": {"x": 1}}}))
    os.chmod(cj, 0o600)
    cj_before, task_before = read(cj), read(task)
    real_replace = os.replace

    def boom(*a, **k):
        raise OSError(5, "сбой записи (проба)")
    os.replace = boom
    try:
        log = []
        rc = M.migrate(["workshop"], False, home, out=log.append)
    finally:
        os.replace = real_replace
    left = [x for d, _, ns in os.walk(home) for x in ns if x.endswith(".moved")]
    check("сбой записи: ~/.claude.json и файл целы, временных файлов нет, код 1",
          rc == 1 and read(cj) == cj_before and read(task) == task_before and not left
          and any("сбой    ~/.claude.json" in x for x in log))
    log = []
    rc = M.migrate(["workshop"], False, home, out=log.append)
    check("запись после сбоя: заменено, права ~/.claude.json прежние (0600)",
          rc == 0 and f"{home}/ai/workshop/a" in read(cj) and read(task) == "~/ai/workshop\n"
          and (os.stat(cj).st_mode & 0o777) == 0o600)
    # окно, открытое до переноса, при выходе вернуло старый ключ: claude_json (его зовёт тик) чинит только ~/.claude.json
    write(cj, json.dumps({"projects": {f"{home}/{WS}/b": {"y": 2}}}))
    write(task, f"~/{WS}\n")
    log = []
    n, rc = M.claude_json(["workshop"], False, home, out=log.append)
    check("тик: старый ключ ~/.claude.json — под новым путём, текстовые файлы не тронуты",
          n == 1 and rc == 0 and f"{home}/ai/workshop/b" in read(cj) and f"{WS}/b" not in read(cj)
          and read(task) == f"~/{WS}\n")
    n, rc = M.claude_json(["workshop"], False, home, out=log.append)
    check("тик: повтор — замен нет", n == 0 and rc == 0)
    # Claude Code переписал файл между чтением и заменой — не трогаем, чиним в следующий раз
    write(cj, json.dumps({"projects": {f"{home}/{WS}/c": {}}}))
    real_read = M.read_text
    calls = []

    def racing(p):
        calls.append(p)
        if len(calls) == 2:   # повторное чтение перед заменой: файл уже другой
            write(cj, json.dumps({"projects": {f"{home}/{WS}/c": {}, "/other": {}}}))
        return real_read(p)
    M.read_text = racing
    try:
        log = []
        n, rc = M.claude_json(["workshop"], False, home, out=log.append)
    finally:
        M.read_text = real_read
    check("тик: файл изменился во время замены — не перезаписан, запись Claude Code цела",
          n == 0 and rc == 1 and "/other" in read(cj) and any("изменился во время замены" in x for x in log))
    _shutil.rmtree(tmp, True)


def history_cases():
    """Папки истории (metis-0899): worktree, удалённые задачи, соседи, слияние, dry-run, sessync, повтор."""
    M = load_moved()
    tmp = os.path.realpath(tempfile.mkdtemp(prefix="moved-hist-"))
    home = os.path.join(tmp, "h")
    key = lambda rel: re.sub(r"[^A-Za-z0-9]", "-", home + "/" + rel)
    proj = os.path.join(home, ".claude", "projects")
    hp = lambda rel, *more: os.path.join(proj, key(rel), *more)
    for rel in ("ai/agent-kit", "ai/workshop", "ai/life/finances", f"{P}/workshop-keep", f"{P}/agent-kit-old"):
        os.makedirs(os.path.join(home, rel))
    raw = b'{"cwd": "/old/\xd0\xbf\xd1\x83\xd1\x82\xd1\x8c"}\r\n\n{"x": 1}'   # без перевода строки в конце
    for rel in (f"{AK}--claude-worktrees-w1", f"{FIN}--claude-worktrees-f1", f"{WS}--claude-worktrees-k1",
                f"{WS}-push-probe", f"{WS}-keep", f"{AK}-old", f"{AK}-v2"):
        write(hp(rel, "s.jsonl"), raw, "wb")
    nested = "-Users-x--claude-projects-" + key(f"{WS}-foo")   # старый ключ не в начале
    write(os.path.join(proj, nested, "s.jsonl"), raw, "wb")
    write(os.path.join(home, "ai", "n.md"), f"{key(AK)}--claude-worktrees-w1 и {key(AK)}-old\n")
    before = snapshot(home)

    # --dry-run: план есть, диск не тронут
    log = []
    rc = M.migrate(["agent-kit", "workshop", "finances"], True, home, out=log.append)
    plan = [x for x in log if x.startswith("план истории")]
    check("history --dry-run: план (папок 4, слияний 0, конфликтов 0), предупреждение последней строкой, диск тот же",
          rc == 0 and plan == ["план истории: папок 4, слияний 0, конфликтов 0"] and "sessync deletes --apply" in log[-1]
          and snapshot(home) == before)

    # sessync идёт: реальный запуск — отказ, код 1, диск тот же; dry-run не отказывает
    real = M.sessync_running
    M.sessync_running = lambda: True
    try:
        log = []
        rc = M.migrate(["agent-kit", "workshop", "finances"], False, home, out=log.append)
        rc_dry = M.migrate(["agent-kit"], True, home, out=lambda x: None)
    finally:
        M.sessync_running = real
    check("sessync идёт: отказ, код 1, ничего не изменено; --dry-run при этом работает",
          rc == 1 and any("идёт sessync" in x for x in log) and snapshot(home) == before and rc_dry == 0)
    probe_cases(M)
    history_real_cases(M, home, hp, key, nested, raw, real)
    _shutil.rmtree(tmp, True)


def probe_cases(M):
    """sessync_running: папка блокировки sessync и разбор ответа pgrep."""
    real_run = M.subprocess.run
    res =lambda code, so: type("R", (), {"returncode": code, "stdout": so})()
    st = tempfile.mkdtemp()
    real_xdg = os.environ.get("XDG_STATE_HOME")
    os.environ["XDG_STATE_HOME"] = st
    try:
        M.subprocess.run = lambda *a, **k: res(0, "123\n")
        yes = M.sessync_running()
        M.subprocess.run = lambda *a, **k: res(0, "\n")
        empty = M.sessync_running()
        M.subprocess.run = lambda *a, **k: res(1, "")
        no = M.sessync_running()

        def nopgrep(*a, **k):
            raise OSError(2, "нет pgrep")
        M.subprocess.run = nopgrep
        err = M.sessync_running()
        os.makedirs(os.path.join(st, "sessync", "lock"))
        M.subprocess.run = lambda *a, **k: res(1, "")
        locked = M.sessync_running()   # ручной sessync без _run: держит только папку блокировки
    finally:
        M.subprocess.run = real_run
        if real_xdg is None:
            os.environ.pop("XDG_STATE_HOME", None)
        else:
            os.environ["XDG_STATE_HOME"] = real_xdg
        _shutil.rmtree(st, True)
    check("sessync_running: папка блокировки sessync есть — да (и без pgrep _run)", locked)
    check("sessync_running: pgrep нашёл — да; пусто, код 1, pgrep нет — нет", yes and not (empty or no or err))


def history_real_cases(M, home, hp, key, nested, raw, real):
    """Реальный запуск: worktree, удалённая задача, соседи, текст, повтор, затем слияние."""
    proj = os.path.join(home, ".claude", "projects")

    # реальный запуск
    M.sessync_running = lambda: False
    try:
        log = []
        rc = M.migrate(["agent-kit", "workshop", "finances"], False, home, out=log.append)
    finally:
        M.sessync_running = real
    moved_ok = lambda rel: os.path.isfile(hp(rel, "s.jsonl")) and open(hp(rel, "s.jsonl"), "rb").read() == raw
    check("worktree: папки agent-kit, finances, workshop — под новым ключом, jsonl байт-в-байт тот же, старых нет",
          rc == 0 and moved_ok("ai/agent-kit--claude-worktrees-w1") and moved_ok("ai/life/finances--claude-worktrees-f1")
          and moved_ok("ai/workshop--claude-worktrees-k1")
          and not any(os.path.lexists(hp(r)) for r in (f"{AK}--claude-worktrees-w1", f"{FIN}--claude-worktrees-f1",
                                                       f"{WS}--claude-worktrees-k1")))
    check("удалённая задача мастерской (папки нет нигде) — под новым ключом",
          moved_ok("ai/workshop-push-probe") and not os.path.lexists(hp(f"{WS}-push-probe")))
    check("сосед с живой папкой (workshop-keep), agent-kit-old, agent-kit-v2 и вложенный ключ — на месте",
          moved_ok(f"{WS}-keep") and moved_ok(f"{AK}-old") and moved_ok(f"{AK}-v2")
          and os.path.isfile(os.path.join(proj, nested, "s.jsonl"))
          and not any(os.path.lexists(hp(r)) for r in ("ai/workshop-keep", "ai/agent-kit-old", "ai/agent-kit-v2")))
    check("ключи worktree в тексте заменены, сосед — нет",
          read(os.path.join(home, "ai", "n.md")) == f"{key('ai/agent-kit')}--claude-worktrees-w1 и {key(AK)}-old\n")

    # повтор после сделанного: ничего не делает, код 0
    snap = snapshot(home)
    M.sessync_running = lambda: False
    try:
        log = []
        rc = M.migrate(["agent-kit", "workshop", "finances"], False, home, out=log.append)
    finally:
        M.sessync_running = real
    check("повторный запуск после переноса идемпотентен: код 0, диск тот же, папок 0",
          rc == 0 and snapshot(home) == snap and any("папок истории 0," in x for x in log))

    merge_cases(M, home, hp, real)


def merge_cases(M, home, hp, real):
    """Слияние папки истории, когда новая уже есть."""
    write(hp("ai/workshop-m", "a.jsonl"), b"new-a", "wb")
    write(hp("ai/workshop-m", "sub", "x.jsonl"), b"new-x", "wb")
    write(hp(f"{WS}-m", "a.jsonl"), b"OLD-a", "wb")           # одноимённый — конфликт
    write(hp(f"{WS}-m", "b.jsonl"), b"old-b", "wb")           # нового нет — переносится
    write(hp(f"{WS}-m", "sub", "y.jsonl"), b"old-y", "wb")    # в общей подпапке — переносится
    write(hp(f"{WS}-m", "sub", "x.jsonl"), b"OLD-x", "wb")    # в общей подпапке одноимённый — конфликт
    M.sessync_running = lambda: False
    try:
        log = []
        rc = M.migrate(["workshop"], False, home, out=log.append)
    finally:
        M.sessync_running = real
    rd = lambda rel, *m: open(hp(rel, *m), "rb").read()
    check("слияние: недостающее перенесено, одноимённые не перезаписаны, конфликт — код 1, старая папка осталась",
          rc == 1 and rd("ai/workshop-m", "a.jsonl") == b"new-a" and rd("ai/workshop-m", "b.jsonl") == b"old-b"
          and rd("ai/workshop-m", "sub", "y.jsonl") == b"old-y" and rd("ai/workshop-m", "sub", "x.jsonl") == b"new-x"
          and rd(f"{WS}-m", "a.jsonl") == b"OLD-a" and rd(f"{WS}-m", "sub", "x.jsonl") == b"OLD-x"
          and not os.path.lexists(hp(f"{WS}-m", "b.jsonl")) and sum(x.startswith("конфликт файл") for x in log) == 2)
    # без конфликтов старая папка исчезает
    os.remove(hp(f"{WS}-m", "a.jsonl"))
    os.remove(hp(f"{WS}-m", "sub", "x.jsonl"))
    M.sessync_running = lambda: False
    try:
        rc = M.migrate(["workshop"], False, home, out=lambda x: None)
    finally:
        M.sessync_running = real
    check("слияние без конфликтов: старая папка удалена (опустела), код 0", rc == 0 and not os.path.lexists(hp(f"{WS}-m")))


if __name__ == "__main__":
    main()
