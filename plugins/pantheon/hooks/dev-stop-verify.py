#!/usr/bin/env python3
"""Stop разработчика (DONE-02 карты решений): с непроверенной или красной работой не сдать.

Подключён в ролях dev-opus, dev-sonnet, dev-haiku (поле hooks: Stop — у субагента Claude Code превращает его в
SubagentStop). Основа — stop-verify.sh одного из проектов: ход, закончившийся текстом, — ещё не готовность, а правку
без прогона проверок никто не смотрел.

Хук сам код проекта НЕ запускает: хуки идут вне песочницы, а `.pantheon-verify`, `package.json` и тесты в worktree
разработчик может поменять — запуск их из хука был бы выходом из песочницы (находка проверки безопасности 15.10).
Вместо этого хук читает транскрипт разработчика (agent_transcript_path) и требует, чтобы проверку проекта он прогнал
сам — в своей песочнице, через `heavy` — и чтобы последний её прогон после последней правки был зелёным. Тестам
нужен порт или сокет, которых в окне нет, — прогоном считается и `pantheon outside test --wait N` (N > 0, без
--script и --sha: --sha гоняет другой коммит в копии прохода, а не эту worktree, metis-0779): плановый проход гоняет проверку проекта вне окна на закоммиченном HEAD, код выхода — код тестов, 75 —
итога не дождался (красный).

Фоновый прогон (metis-0905: роли велят долгие команды запускать с run_in_background — /clear у запустившего обрывает
команду на переднем плане) судится по уведомлению <task-notification> с тем же tool-use-id: зелёный — только status
completed (у `run-tests.py --affected` ещё код 3). Уведомление берётся только из записи, которую вставляет сам
Claude Code, — type=user со строкой в message.content (агент ждал) или вложение queued_command с commandMode
task-notification (агент был занят), — и только первое на tool-use-id: тот же текст в ответе модели, в tool_result
или во входе инструмента не засчитывается. Уведомления ещё нет — прогон идёт: это возврат «дождись
итога» в общем счёте (не больше трёх), а не отпуск — итог не известен.

Какая проверка — по версии файлов в точке, от которой ответвилась ветка разработчика (не по его правкам):
  Прямой прогон раннера тестов `node_modules/.bin/<имя>` этой worktree (vitest, jest, mocha, ava, playwright или имя из
  строки проверки) тоже прогон — только в двух случаях (metis-1482, metis-1492): в AGENTS.md или CLAUDE.md проекта (в
  точке ответвления) есть пометка «pnpm запрещён», либо строка проверки сводится к тестам (`pnpm test`, `vitest run`);
  для `pnpm run check`, линтера и сборки прямой раннер не подменяет проверку. Не `--watch`, не `..`, не чужой путь.
  0. строка `ci: <команда>` .pantheon-verify — тесты репозитория идут в CI (GitHub Actions на PR и ночью; metis-1115,
     agent-kit): локально хук ждёт только эту команду (линтер), итога локальных тестов не требует. Прогоном считается
     и `pantheon outside test` — запасной путь, когда Actions не запустились;
  1. строка `dev: <команда>` .pantheon-verify в корне репозитория (узкая проверка исполнителя), иначе его первая
     строка (её кладёт лид или координатор; это полный набор для записи шлюза);
  2. иначе скрипт test, а без него check из package.json — менеджером из packageManager или lock-файла;
  3. иначе pytest, если в pyproject.toml есть [tool.pytest] (через uv, если есть uv.lock).
Нечем проверить или правок нет — не держит. Иначе — выход 2 с тем, что запустить; не больше трёх возвратов подряд
на одного разработчика: дальше хук отпускает, а разработчик пишет в отчёте «заблокировано» (лид выносит наверх).

Python 3.11+: хуки запускает hooks/python.sh (metis-0571). Состояние — ~/.local/state/pantheon/ctx/dev-stop/<agent_id>.
"""
import json
import os
import re
import subprocess
import sys

HOME = os.path.expanduser("~")
STATE = os.path.realpath(os.environ.get("PANTHEON_STATE") or os.path.join(HOME, ".local", "state", "pantheon"))
MAX_RETURNS = 3
EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
# Bash, после которого файлы могли поменяться (защита от ошибки, а не от обмана: проверку можно и не запускать)
BASH_WRITES = re.compile(r"(?:^|[;&|]\s*)(?:sed\s+-i|perl\s+-[a-z]*i|mv|cp|rm|tee|touch|patch|truncate|"
                         r"git\s+(?:apply|am|checkout|switch|restore|merge|rebase|cherry-pick|reset|stash|pull|revert)|"
                         r"\S*(?:pnpm|npm|yarn|npx)\s+(?:add|remove|install|i|up|update)|"
                         r"\S*pantheon\s+exec\s+codex)\b"  # Codex правит worktree за роль — это правка
                         r"|[^<>&0-9]>{1,2}\s*[^&\s]")
# проверка проекта вне окна (lib/outside.py): с ожиданием итога и без --script — это прогон самой проверки проекта;
# --sha — прогон коммита в копии прохода, а не этой worktree (metis-0779): не засчитывается
OUTSIDE_TEST = re.compile(r"(?:^|[;&|]\s*)\S*pantheon\s+outside\s+test\b(?![^;&|]*--(?:script|sha)\b)"
                          r"(?=[^;&|]*--wait\s+[1-9])")
# прямой прогон тестов проекта (metis-1482): в проектах, где агентам запрещён pnpm, команда проверки `pnpm test`
# недоступна, и разработчик гонит `node_modules/.bin/vitest run`. Засчитывается узко: путь `node_modules/.bin/<имя>`
# (относительный или внутри этой worktree), имя — известный раннер тестов или имя из строки проверки проекта
DIRECT_BIN = re.compile(r"(?:^|[;&|]\s*)(\S*node_modules/\.bin/([\w.-]+))((?:\s[^;&|]*)?)")
TEST_RUNNERS = {"vitest", "jest", "mocha", "ava", "playwright"}
WATCH = re.compile(r"\s(?:--watch|-w|--ui)\b")


def git(cwd, *args):
    r = subprocess.run(["git", "-C", cwd, *args], capture_output=True, text=True, timeout=30)
    return r.stdout.strip() if r.returncode == 0 else ""


def own_commits(root):
    """Коммиты, которые есть только на ветке разработчика (worktree ответвилась от ветки эпика)."""
    branch = git(root, "symbolic-ref", "-q", "HEAD")
    if not branch:
        return 0
    short = branch[len("refs/heads/"):]  # для --branches git сравнивает --exclude с коротким именем
    n = git(root, "rev-list", "--count", "HEAD", "--not", f"--exclude={short}", "--branches", "--remotes")
    return int(n) if n.isdigit() else 0


def show(root, rev, name):
    r = subprocess.run(["git", "-C", root, "show", f"{rev}:{name}"], capture_output=True, text=True, timeout=30)
    return r.stdout if r.returncode == 0 else None


def verify_commands(root, base):
    """→ (как назвать, [варианты строки команды], тесты в CI) по файлам из точки ответвления base."""
    text = show(root, base, ".pantheon-verify")
    if text:
        rows = [x.strip() for x in text.splitlines() if x.strip() and not x.startswith("#")]
        # строка `ci: <команда>` — тесты идут в CI, локально только эта команда (metis-1115)
        ci = next((x[3:].strip() for x in rows if x.startswith("ci:")), "")
        if ci:
            return ci, [ci], True
        # строка `dev: <команда>` — узкая проверка исполнителя (metis-0653); первая строка остаётся полным набором,
        # его берут запись шлюза и `pantheon outside` (lib/outside.py `dev:` не читает)
        dev = next((x[4:].strip() for x in rows if x.startswith("dev:")), "")
        line = dev or next((x for x in rows if not x.startswith(("dev:", "ci:"))), "")
        if line:
            return line, [line], False
    pkg = show(root, base, "package.json")
    if pkg:
        try:
            data = json.loads(pkg)
        except ValueError:
            data = {}
        scripts = data.get("scripts") or {}
        script = "test" if "test" in scripts else "check" if "check" in scripts else None
        if script:
            pm = (data.get("packageManager") or "").split("@")[0]
            if not pm:
                pm = "pnpm" if show(root, base, "pnpm-lock.yaml") is not None else \
                    "yarn" if show(root, base, "yarn.lock") is not None else "npm"
            return f"{pm} run {script}", [f"{pm} run {script}", f"{pm} {script}"], False
    pyproject = show(root, base, "pyproject.toml")
    if pyproject and re.search(r"^\[tool\.pytest", pyproject, re.M):
        return ("uv run pytest" if show(root, base, "uv.lock") is not None else "python3 -m pytest"), ["pytest"], False
    return None, [], False


# запрет самого pnpm агентам (metis-1494): «pnpm запрещён» — слово запрета рядом с pnpm, без запятой, точки и другого
# менеджера между ними; в обеих ветках pnpm без подкоманды после (metis-1495: «pnpm install без lock запрещён» — запрет
# одной команды, не менеджера)
PNPM_SUB = (r"(?!\s+(?:install|i|add|remove|rm|update|up|publish|run|exec|dlx|create|link|dev|build|start|test|store|"
            r"prune|fetch)\b)")
PNPM_BAN = re.compile(r"\bpnpm\b" + PNPM_SUB + r"(?:(?!\b(?:npm|yarn|bun)\b)[^\n.,;]){0,40}?"
                      r"(?:запрещ|не разреш|forbidden|banned|not allowed)"
                      r"|(?:запрещ|не разреш|forbidden|banned)[^\n.,;]{0,40}?\bpnpm\b" + PNPM_SUB, re.I)
TESTS_ONLY = re.compile(r"(?:^|[\s:/])(?:test|vitest|jest|mocha|ava|playwright|pytest)(?:\s|$)")


def direct_allowed(root, base, variants):
    """Засчитывать ли прямой прогон раннера (metis-1492): в проекте есть пометка «pnpm запрещён» (AGENTS.md или
    CLAUDE.md в точке ответвления) или строка проверки сводится к тестам. Иначе `vitest run` не заменяет проверку
    (`pnpm run check`: линтер, типы, сборка)."""
    if any(PNPM_BAN.search(show(root, base, f) or "") for f in ("AGENTS.md", "CLAUDE.md")):
        return True
    return any(TESTS_ONLY.search(v) and not re.search(r"\b(?:lint|check|build|typecheck|tsc)\b", v) for v in variants)


def norm(cmd):
    return " ".join(str(cmd).split())


def runner_names(variants):
    """Имена раннеров, прямой прогон которых засчитывается: известные раннеры тестов и `node_modules/.bin/<имя>` из
    строки проверки проекта."""
    names = set(TEST_RUNNERS)
    for v in variants:
        names.update(m.group(1) for m in re.finditer(r"node_modules/\.bin/([\w.-]+)", v))
    return names


def direct_run(cmd, root, names):
    """Команда — прямой прогон раннера тестов из node_modules/.bin этой worktree (metis-1482). Путь — относительный
    без `..` или внутри root; режим наблюдения (--watch) не прогон. Хук ничего не запускает, только разбирает текст."""
    if not root:
        return False
    for m in DIRECT_BIN.finditer(cmd):
        path, name, rest = m.groups()
        if name not in names or WATCH.search(" " + rest) or ".." in path.split("/"):
            continue
        if path.startswith("/") and not os.path.realpath(path).startswith(os.path.realpath(root) + os.sep):
            continue
        if name == "vitest" and not re.search(r"\s(?:run|--run)\b", " " + rest):  # без run — режим наблюдения
            continue
        if path.startswith(("~", "$")):
            continue
        return True
    return False


AFFECTED = re.compile(r"run-tests\.py\b.*--affected\b")
EXIT3 = re.compile(r"\s*Exit code 3\b")
# фоновый прогон (metis-0905): ответ Bash при запуске — «Command running in background», не итог; итог — уведомление
# <task-notification> с тем же tool-use-id: status completed (код 0) или failed (summary «… exit code N»)
TASK_NOTE = re.compile(r"<task-notification>.*?<tool-use-id>(toolu_[A-Za-z0-9_]+)</tool-use-id>.*?"
                       r"<status>(\w+)</status>(?:(?:(?!</task-notification>).)*?<summary>(.*?)</summary>)?", re.S)
EXIT_N = re.compile(r"exit code (\d+)")


def result_text(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(str(c.get("text", "")) for c in content if isinstance(c, dict))
    return ""


def run_state(cmd, result, background, note):
    """Прогон проверки → (зелёный, идёт ли ещё). result — (is_error, текст ответа Bash), note — (status, код) из
    уведомления о конце фоновой команды или None. run-tests.py --affected: код 3 — «нечего гонять» (правка не задевает
    тесты по карте), не падение."""
    err, text = result
    if err or not background:
        return not (err and not (AFFECTED.search(cmd) and EXIT3.match(text))), False
    if note is None:
        return False, True
    status, code = note
    return status == "completed" or (bool(AFFECTED.search(cmd)) and code == 3), False


def harness_text(rec, content):
    """Текст записи, которую вставляет сам Claude Code, или "". Две формы: агент ждал — запись type user со строкой в
    message.content; агент был занят — вложение type attachment, attachment.type queued_command с commandMode
    task-notification и текстом в prompt."""
    if rec.get("type") == "user":
        return content if isinstance(content, str) else ""
    a = rec.get("attachment")
    if (rec.get("type") == "attachment" and isinstance(a, dict) and a.get("type") == "queued_command"
            and a.get("commandMode") == "task-notification" and isinstance(a.get("prompt"), str)):
        return a["prompt"]
    return ""


def take_notes(rec, content, notes):
    """Уведомления о конце фоновых команд → notes {tool-use-id: (status, код)}. Только из записи, которую вставляет
    сам Claude Code (harness_text). Тот же текст в ответе модели, в tool_result (вывод команды, прочитанный файл) или
    во входе tool_use — подделка, не итог. На один tool-use-id — первое уведомление."""
    content = harness_text(rec, content)
    if "<task-notification>" not in content:
        return
    for tid, status, summary in TASK_NOTE.findall(content):
        code = EXIT_N.search(summary or "")
        notes.setdefault(tid, (status, int(code.group(1)) if code else None))


def scan_record(d, uses, results, order, bg, notes):
    """Одна запись транскрипта: вызовы инструментов, их ответы, уведённые в фон (backgroundTaskId) и уведомления."""
    content = (d.get("message") or {}).get("content")
    if not isinstance(content, list):
        take_notes(d, content, notes)
        return
    tur = d.get("toolUseResult")
    for x in content:
        if not isinstance(x, dict):
            continue
        if x.get("type") == "tool_use":
            uses[x.get("id")] = (x.get("name"), x.get("input") or {})
            order.append(x.get("id"))
        elif x.get("type") == "tool_result":
            results[x.get("tool_use_id")] = (bool(x.get("is_error")), result_text(x.get("content")))
            if isinstance(tur, dict) and tur.get("backgroundTaskId"):
                bg.add(x.get("tool_use_id"))


def last_runs(transcript, variants, root=None, direct=True):
    """По транскрипту: (был ли прогон проверки после последней правки, зелёный ли последний такой прогон, идёт ли он
    ещё в фоне). Фоновый прогон (run_in_background или уведённый в фон — backgroundTaskId) — по уведомлению о его
    конце: зелёный — только status completed; уведомления ещё нет — прогон идёт (metis-0905)."""
    uses, results, order, bg, notes = {}, {}, [], set(), {}
    try:
        fh = open(transcript, encoding="utf-8")
    except OSError:
        return None
    with fh:
        for line in fh:
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if isinstance(d, dict):
                scan_record(d, uses, results, order, bg, notes)
    names = runner_names(variants) if direct else set()
    last_edit, last_run = -1, None
    for i, uid in enumerate(order):
        name, inp = uses[uid]
        cmd = norm(inp.get("command", "")) if name == "Bash" else ""
        if name == "Bash" and (any(v in cmd for v in variants) or OUTSIDE_TEST.search(cmd)
                                      or direct_run(cmd, root, names)):
            if uid in results:
                green, pending = run_state(cmd, results[uid], inp.get("run_in_background") or uid in bg,
                                           notes.get(uid))
                last_run = (i, green, pending)
            continue
        if name in EDIT_TOOLS or (name == "Bash" and BASH_WRITES.search(cmd)):
            last_edit = i
    if last_run is None or last_run[0] < last_edit:
        return False, False, False
    return True, last_run[1], last_run[2]


def counter(agent_id, value=None):
    d = os.path.join(STATE, "ctx", "dev-stop")
    p = os.path.join(d, re.sub(r"[^\w-]", "_", agent_id or "none"))
    if value is None:
        try:
            return int(open(p).read().strip() or 0)
        except (OSError, ValueError):
            return 0
    os.makedirs(d, exist_ok=True)
    with open(p, "w") as fh:
        fh.write(str(value))
    return value


def main():
    try:
        ev = json.load(sys.stdin)
    except ValueError:
        return 0
    if os.environ.get("PANTHEON_DEV_STOP_OFF") == "1":
        return 0
    cwd = os.path.realpath(ev.get("cwd") or os.getcwd())
    root = git(cwd, "rev-parse", "--show-toplevel")
    if not root:
        return 0
    n_own = own_commits(root)
    dirty = bool(git(root, "status", "--porcelain", "--untracked-files=normal"))
    if not n_own and not dirty:
        return 0
    label, variants, ci = verify_commands(root, f"HEAD~{n_own}" if n_own else "HEAD")
    if not variants:
        return 0
    agent = ev.get("agent_id") or ev.get("session_id") or ""
    direct = not ci and direct_allowed(root, f"HEAD~{n_own}" if n_own else "HEAD", variants)
    seen = last_runs(ev.get("agent_transcript_path") or ev.get("transcript_path") or "", [norm(v) for v in variants], root,
                     direct)
    if seen is None:
        return 0  # транскрипта нет — проверить нечем, не держим
    ran, green, pending = seen
    if ran and green:
        counter(agent, 0)
        return 0
    n = counter(agent) + 1
    if n > MAX_RETURNS:
        counter(agent, 0)
        print(release_text(label, ran, pending), file=sys.stderr)
        return 0
    counter(agent, n)
    print(f"СТОП ({n} из {MAX_RETURNS}): {why_text(label, ran, pending, ci)} Если причина вне твоей задачи — опиши её в "
          "отчёте по формату «Находка» и закончи со статусом «заблокировано».", file=sys.stderr)
    return 2


def release_text(label, ran, pending):
    """Строка «отпускаю» после MAX_RETURNS возвратов."""
    if pending:  # фоновый прогон ещё идёт (metis-0905): отпускаю по пределу, итог не известен
        return (f"Фоновый прогон проверки проекта «{label}» ещё идёт — после {MAX_RETURNS} возвратов отпускаю. Отчёт — "
                "только после уведомления о его конце; без итога статус «заблокировано».")
    return (f"Проверка проекта «{label}» после последней правки {'красная' if ran else 'не прогнана'} — после "
            f"{MAX_RETURNS} возвратов отпускаю. В отчёте статус «заблокировано»: что падает и почему не починить.")


def why_text(label, ran, pending, ci=False):
    """Причина возврата: прогон идёт в фоне, красный или его не было. ci — тесты репозитория идут в CI (строка `ci:`)."""
    if pending:
        return (f"фоновый прогон проверки проекта «{label}» ещё идёт: дождись итога фонового прогона (уведомление) и "
                "проверь его. Закончи ход строкой «жду итога <ID>», отчёт — после итога.")
    if ran:
        return (f"последний прогон проверки проекта «{label}» после правок — красный. Работа не сдана, пока проверка не "
                "зелёная: почини и прогони снова.")
    if ci:
        return (f"после последней правки ты не прогнал локальную проверку `{label}`. Тесты этого репозитория идут в CI "
                "(GitHub Actions на PR) — локально их не гоняй, в отчёте пиши «тесты — в CI». Запусти `" + label
                + "` и добейся чистого результата. Actions не запустились (сбой GitHub, лимит минут) — "
                "`pantheon outside test --wait 590` на закоммиченной ветке, причину — в отчёт.")
    return (f"после последней правки ты не прогнал проверку проекта. Запусти `heavy {label}` (тестам нужен порт "
            "или сокет — `pantheon outside test --wait 590` на закоммиченной ветке) и добейся зелёного результата.")


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:  # сбой хука не держит разработчика, но остаётся в журнале
        try:
            os.makedirs(os.path.join(STATE, "logs"), exist_ok=True)
            with open(os.path.join(STATE, "logs", "ctx-hooks.log"), "a") as fh:
                fh.write(f"dev-stop-verify\t{type(e).__name__}: {e}\n")
        except OSError:
            pass
        sys.exit(0)
