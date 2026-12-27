#!/usr/bin/env python3
"""Пачка — одна ветка и один PR (metis-0757): pantheon batch start|pr.

Запуск: python3 -I plugins/pantheon/tests/test_batch.py  (код выхода 0 — все прошли)
"""
import atexit
import os
import shutil
import subprocess
import sys
import tempfile
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _py311 import PY311, readonly_dirs, rmtree_force  # CLI pantheon — только на Python 3.11+

_ROOT = tempfile.mkdtemp(prefix="batch-root-")
tempfile.tempdir = _ROOT
os.environ["TMPDIR"] = _ROOT
atexit.register(rmtree_force, _ROOT)  # metis-1400: каталоги 0o555 теста rmtree не берёт

LIB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lib")
RUN_PY = os.path.join(LIB, "run.py")
results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("ok  " if ok else "FAIL") + " " + name + ("" if ok or not detail else f"  [{detail}]"))


def card(path, head, body=""):
    lines = ["---"] + [f"{k}: {v}" for k, v in head.items()] + ["---", "", f"# {head['title']}", "", body]
    open(path, "w", encoding="utf-8").write("\n".join(lines) + "\n")


def git(cwd, *a):
    return subprocess.run(["git", *a], cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()


tmp = os.path.realpath(tempfile.mkdtemp(prefix="batch-test-"))
home, state, view, bindir = (os.path.join(tmp, x) for x in ("pantheon", "state", "view", "bin"))
tdir = os.path.join(home, "directions", "metis-pantheon", "tasks")
os.makedirs(tdir)
os.makedirs(view)
os.makedirs(bindir)
open(os.path.join(home, "schedule.toml"), "w").write('primary_host = "mac-a"\n')
open(os.path.join(home, "directions.toml"), "w", encoding="utf-8").write(
    '[[direction]]\nname = "metis-pantheon"\nproject = "Пантеон"\n')
base = {"project": "Пантеон", "direction": "metis-pantheon", "owner": "metis-pantheon", "created": "2026-11-03",
        "updated": "2026-11-03T12:00:00", "schema_version": 1}
card(os.path.join(tdir, "metis-0900.md"), {"type": "story", "id": "metis-0900", "title": '"П9 Пачка"',
                                           "status": "doing", **base}, "## Готово, когда\n\n- [ ] пачка слита, тесты зелёные")
STUB = "(впишите проверяемые пункты: что должно работать и как это проверить)"
card(os.path.join(tdir, "metis-0909.md"), {"type": "story", "id": "metis-0909", "title": '"Пачка-заглушка"',
                                           "status": "doing", **base}, "## Готово, когда\n\n- [ ]  " + STUB.replace(" ", "  ", 1))
card(os.path.join(tdir, "metis-0901.md"), {"type": "task", "id": "metis-0901", "title": '"Первая"', "status": "doing",
                                           "parent": "metis-0900", **base})
card(os.path.join(tdir, "metis-0902.md"), {"type": "task", "id": "metis-0902", "title": '"Вторая"', "status": "todo",
                                           "parent": "metis-0900", "depends_on": "[metis-0901]", **base})
card(os.path.join(tdir, "metis-0903.md"), {"type": "task", "id": "metis-0903", "title": '"Готовая часть работы"', "status": "done",
                                           "parent": "metis-0900", **base})
card(os.path.join(tdir, "metis-0904.md"), {"type": "task", "id": "metis-0904", "title": '"Чужая"', "status": "todo",
                                           **base})

# репозиторий с origin: голый origin, копия с main
origin = os.path.join(tmp, "origin.git")
repo = os.path.join(tmp, "repo")
subprocess.run(["git", "init", "-q", "--bare", "-b", "main", origin], check=True)
subprocess.run(["git", "init", "-q", "-b", "main", repo], check=True)
genv = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
os.environ.update(genv)
open(os.path.join(repo, "a.txt"), "w").write("a\n")
git(repo, "add", "a.txt")
git(repo, "commit", "-q", "-m", "init")
git(repo, "remote", "add", "origin", origin)
git(repo, "push", "-q", "origin", "main")
main_sha = git(repo, "rev-parse", "HEAD")

# поддельный gh: каждый вызов — строка аргументов через NUL в gh.log; `pr list` отдаёт номер из open_pr (если есть)
ghlog = os.path.join(tmp, "gh.log")
openpr = os.path.join(tmp, "open_pr")
open(os.path.join(bindir, "gh"), "w").write(
    "#!/bin/sh\n"
    f"printf '%s' \"$PATH\" > '{os.path.join(tmp, 'gh.path')}'\n"
    f"for a in \"$@\"; do printf '%s\\0' \"$a\"; done >> '{ghlog}'; printf '\\001' >> '{ghlog}'\n"
    f"if [ \"$1 $2\" = 'pr list' ]; then cat '{openpr}' 2>/dev/null; exit 0; fi\n"
    "if [ \"$1 $2\" = 'pr edit' ]; then echo https://github.com/x/y/pull/$3; exit 0; fi\n"
    "echo https://github.com/x/y/pull/9\n")
os.chmod(os.path.join(bindir, "gh"), 0o755)

# metis-1333: gh мимо песочницы ищется по GH_PATH, а не по PATH окна. GH_PATH — в pr_out.py: batch pr ходит через
# него (metis-1334). Копия lib, где GH_PATH — папка поддельного gh;
# PATH окна (env ниже) другой, и gh.path показывает, какой из них дошёл до gh.
GH_FIXED = 'GH_PATH = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"'
GH_TEST_PATH = f"{bindir}:/usr/bin:/bin"
_bsrc = open(os.path.join(LIB, "pr_out.py"), encoding="utf-8").read()
check("pr_out.py: GH_PATH — постоянная строка, одна (как GIT_PATH в gitout)", _bsrc.count(GH_FIXED) == 1)
GHLIB = os.path.join(_ROOT, "ghlib")
shutil.copytree(LIB, GHLIB, ignore=shutil.ignore_patterns("__pycache__"))
open(os.path.join(GHLIB, "pr_out.py"), "w", encoding="utf-8").write(_bsrc.replace(GH_FIXED, f'GH_PATH = "{GH_TEST_PATH}"'))
RUN_PY = os.path.join(GHLIB, "run.py")
# [merge_repos] policy.toml: git_window пускает только origin репозитория направления (Д2 argus)
os.makedirs(os.path.join(tmp, ".claude", "pantheon"))
open(os.path.join(tmp, ".claude", "pantheon", "policy.toml"), "w").write(
    '[merge_repos]\nmetis-pantheon = ["x/y"]\ndemo-other = ["a/b"]\n')


def gh_calls():
    if not os.path.exists(ghlog):
        return []
    return [ln.split("\0")[:-1] for ln in open(ghlog).read().split("\x01") if ln]


env = {"PATH": bindir + os.pathsep + os.environ["PATH"], "HOME": tmp, "PANTHEON_HOME": home, "PANTHEON_STATE": state,
       "PANTHEON_VIEW": view, "PANTHEON_HOST": "mac-a", "PANTHEON_DRYRUN": "1", "PANTHEON_NO_NOTIFY": "1",
       "PANTHEON_FAKE_IDLE": "0", "TMPDIR": _ROOT, "GH_REPO": "evil/repo", **genv}


def cli(cwd, *a):
    return subprocess.run([PY311, "-I", RUN_PY, *a], cwd=cwd, env=env, capture_output=True, text=True)


# разбор
for bad in ([], ["start"], ["go", "metis-0900"], ["start", "../x"], ["start", "metis-0900", "x"],
            ["start", "metis-0900", "--dry-run"]):
    r = cli(repo, "batch", *bad)
    check(f"разбор: batch {' '.join(bad) or '(пусто)'} → код 2", r.returncode == 2, r.stderr[-200:])
r = cli(repo, "batch", "start", "metis-0901")
check("start на задаче, не пачке → код 1, «нет»", r.returncode == 1 and "нет" in r.stderr, r.stderr)
for sub in (["start"], ["pr", "--dry-run"]):  # metis-0766: story без проверяемых пунктов — отказ с номером, ветки нет
    r = cli(repo, "batch", sub[0], "metis-0909", *sub[1:])
    check(f"{sub[0]} у story только с заглушкой → код 1, «нет критериев» с номером story, gh не зван",
          r.returncode == 1 and "нет критериев" in r.stderr and "metis-0909" in r.stderr and not gh_calls(), r.stderr)
check("start у story-заглушки ветку не создал",
      subprocess.run(["git", "rev-parse", "--verify", "--quiet", "refs/heads/batch/metis-0909"], cwd=repo).returncode != 0)

# start
r = cli(repo, "batch", "start", "metis-0900")
wt = os.path.join(repo, ".claude", "worktrees", "batch-metis-0900")
check("start: код 0, копия создана", r.returncode == 0 and os.path.isdir(wt), r.stdout + r.stderr)
check("start: ветка batch/metis-0900 от origin/main",
      os.path.isdir(wt) and git(wt, "rev-parse", "--abbrev-ref", "HEAD") == "batch/metis-0900"
      and git(wt, "rev-parse", "HEAD") == main_sha)
sys.path.insert(0, LIB)
import tasks as T  # noqa: E402


def story_head():
    return T.read(os.path.join(tdir, "metis-0900.md"))[0]


def story_body():
    return T.read(os.path.join(tdir, "metis-0900.md"))[1]


check("start: в карточке пачки branch = batch/metis-0900, pr нет, строка в журнале",
      story_head().get("branch") == "batch/metis-0900" and not story_head().get("pr")
      and "ветка пачки batch/metis-0900" in story_body(), str(story_head()))
check("start: шапка пачки с branch проходит проверку", T.check_head(story_head())[0] == [], T.check_head(story_head()))
r = cli(repo, "batch", "start", "metis-0900")
check("start повторно → код 1, «уже есть»", r.returncode == 1 and "уже есть" in r.stderr, r.stderr)
r = cli(wt, "batch", "start", "metis-0900")
check("start из копии пачки — тот же репозиторий, «уже есть»", r.returncode == 1 and "уже есть" in r.stderr, r.stderr)

# pr — мимо песочницы (metis-1333): url origin только github.com, поэтому origin на время pr — адрес GitHub
git(repo, "remote", "set-url", "origin", "https://github.com/x/y.git")
r = cli(repo, "batch", "pr", "metis-0900")
check("pr не из ветки пачки → код 2, gh не зван", r.returncode == 2 and not gh_calls(), r.stderr)
r = cli(wt, "batch", "pr", "metis-0900", "--dry-run")
check("pr --dry-run без коммитов задач: Closes нет, все открытые — «не вошли», gh не зван",
      r.returncode == 0 and "Closes" not in r.stdout and "остаются открытыми: metis-0901; metis-0902" in r.stdout
      and not gh_calls(), r.stdout + r.stderr)

# работа 0901 — коммитом в ветке пачки, 0902 — влитой веткой задачи
open(os.path.join(wt, "b.txt"), "w").write("b\n")
git(wt, "add", "b.txt")
git(wt, "commit", "-q", "-m", "metis-0901: первая")
r = cli(wt, "batch", "pr", "metis-0900", "--dry-run")
out = r.stdout
check("коммит с номером → Closes только ему, вторая — «не вошли»",
      "Closes metis-0901\n" in out and "остаются открытыми: metis-0902" in out and "Closes metis-0901, metis-0902" not in out, out)
check("тело: задачи пачки по порядку, закрытая без Closes, чужой нет",
      out.find("metis-0901") < out.find("metis-0902") and "metis-0903" in out and "metis-0904" not in out
      and "Closes metis-0900" not in out and "metis-0903" not in out.split("Closes", 1)[1], out)

sys.path.insert(0, LIB)
import autoclose as AC  # noqa: E402  — тот же разбор, что у планового прохода
# metis-1232: id пачки из ветки batch/<id> — не закрываемая задача (story закрывается по составу, batch.py)
check("autoclose: тело с «не вошли» закрывает только metis-0901 (и id пачки из ветки — не задача)",
      AC.closing_ids("batch/metis-0900", out.split("\n\n", 1)[1]) == ["metis-0901"],
      str(AC.closing_ids("batch/metis-0900", out)))

git(wt, "switch", "-q", "-c", "metis-0902-vtoraya")
open(os.path.join(wt, "c.txt"), "w").write("c\n")
git(wt, "add", "c.txt")
git(wt, "commit", "-q", "-m", "вторая задача")
git(wt, "switch", "-q", "batch/metis-0900")
git(wt, "merge", "-q", "--no-ff", "--no-edit", "metis-0902-vtoraya")
r = cli(wt, "batch", "pr", "metis-0900")
calls = gh_calls()
create = [c for c in calls if c[:2] == ["pr", "create"]]
check("pr: сначала gh pr list по ветке, затем create --base main --head batch/metis-0900",
      r.returncode == 0 and len(calls) == 2 and calls[0][:4] == ["pr", "list", "--head", "batch/metis-0900"]
      and len(create) == 1 and create[0][2:4] == ["--base=main", "--head=batch/metis-0900"], str(calls))
check("pr: gh получает репозиторий x/y из проверенного url origin (metis-1333), а не из папки; create — через pr_out",
      bool(create) and create[0][-1] == "--repo=x/y" and calls[0][-2:] == ["-R", "x/y"], str(calls))
_ghp = open(os.path.join(tmp, "gh.path")).read() if os.path.exists(os.path.join(tmp, "gh.path")) else None
check("pr: gh получает PATH из GH_PATH, а не PATH окна (откат env[\"PATH\"] = GH_PATH — тест красный)",
      _ghp == GH_TEST_PATH and env["PATH"] != GH_TEST_PATH, repr(_ghp))
check("влитая ветка metis-0902-… засчитана: Closes на обе",
      bool(create) and create[0][4].startswith("--title=Пачка metis-0900") and create[0][5].startswith("--body=")
      and "Closes metis-0901, metis-0902" in create[0][5] and "не вошли" not in create[0][5].lower(), str(create))
check("pr: ссылка gh в выводе", "pull/9" in r.stdout, r.stdout)
check("pr: в карточке пачки pr = x/y#9 и branch, строка «PR пачки» в журнале",
      story_head().get("pr") == "x/y#9" and story_head().get("branch") == "batch/metis-0900"
      and "PR пачки x/y#9" in story_body() and T.check_head(story_head())[0] == [], str(story_head()))

# PR уже открыт — повтор обновляет его тело, второго не создаёт
os.remove(ghlog)
# чужой PR из форка с тем же именем ветки (99) идёт первым — его не правим (metis-0761)
open(openpr, "w").write('[{"number":99,"isCrossRepository":true},{"number":17,"isCrossRepository":false}]\n')
r = cli(wt, "batch", "pr", "metis-0900")
calls = gh_calls()
check("повтор при открытом PR → gh pr edit 17 с новым телом, create нет",
      r.returncode == 0 and any(c[:3] == ["pr", "edit", "17"] and "Closes metis-0901, metis-0902" in c[-2] for c in calls)
      and not any(c[:2] == ["pr", "create"] for c in calls), str(calls))
check("повтор: gh pr edit 17 --repo=x/y", any(c[:3] == ["pr", "edit", "17"] and c[-1] == "--repo=x/y" for c in calls),
      str(calls))
check("повтор: pr пачки — открытый PR 17 (x/y#17)", story_head().get("pr") == "x/y#17", str(story_head()))

# коммит «часть <id>» — задача сделана не вся: Closes ей нет, в теле нет слова «часть» (autoclose снял бы весь PR)
open(os.path.join(wt, "d.txt"), "w").write("d\n")
git(wt, "add", "d.txt")
git(wt, "commit", "-q", "-m", "доработка, часть metis-0902")
r = cli(wt, "batch", "pr", "metis-0900", "--dry-run")
body = r.stdout.split("\n\n", 1)[1] if "\n\n" in r.stdout else ""
check("«часть metis-0902» в коммите → Closes только metis-0901, 0902 — «не целиком»",
      "Closes metis-0901\n" in body and "остаются открытыми: metis-0902" in body and "· частично ·" in body, body)
check("тело без слова «часть» (и из заголовка задачи): autoclose.is_part — нет",
      not AC.is_part(body) and "ч. работы" in body, body)
check("autoclose по телу закрывает только metis-0901",
      AC.closing_ids("batch/metis-0900", body) == ["metis-0901"], str(AC.closing_ids("batch/metis-0900", body)))

# metis-0767: Closes только задачам с отмеченными «Готово, когда»; [ ] и заглушка — «не целиком», в stderr «неотмечено N»
HINT = "(впишите проверяемые пункты: что должно работать и как это проверить)"
for n, dw in (("0905", "- [x] сделано\n- [ ] ещё не сделано\n- [ ] и это"), ("0906", "- [x] раз\n- [x] два"), ("0907", "- [ ] " + HINT)):
    card(os.path.join(tdir, f"metis-{n}.md"), {"type": "task", "id": f"metis-{n}", "title": f'"Карточка {n}"', "status": "doing",
                                               "parent": "metis-0900", **base}, "## Готово, когда\n\n" + dw + "\n")
    open(os.path.join(wt, f"{n}.txt"), "w").write(n)
    git(wt, "add", f"{n}.txt")
    git(wt, "commit", "-q", "-m", f"metis-{n}: работа")
r = cli(wt, "batch", "pr", "metis-0900", "--dry-run")
body = r.stdout.split("\n\n", 1)[1]
check("«Готово, когда» с [ ] → не в Closes, в строке «Не целиком, остаются открытыми»",
      "Closes metis-0901, metis-0906\n" in body and "metis-0905" not in body.split("Closes", 1)[1]
      and "Не целиком, остаются открытыми: metis-0902; metis-0905; metis-0907" in body, body)
check("все [x] → в Closes", "metis-0906" in body.split("Closes", 1)[1], body)
check("заглушка DONE_WHEN_HINT → не в Closes", "metis-0907" not in body.split("Closes", 1)[1], body)
check("stderr: «metis-0905: неотмечено 2 — отметь пункты в карточке или оставь открытой»",
      "metis-0905: неотмечено 2 — отметь пункты в карточке или оставь открытой" in r.stderr and "metis-0907: неотмечено 1" in r.stderr
      and "metis-0906" not in r.stderr, r.stderr)

# metis-0761: только PR из форка — свой не открыт: create, чужой не трогаем; ответ не JSON — код 1 с причиной
open(openpr, "w").write('[{"number":99,"isCrossRepository":true}]\n')
os.remove(ghlog)
# create пишет в карточку пачки ссылку нового PR (x/y#9) — после случая возвращаем карточку: дальше ждут x/y#17
story_md = os.path.join(tdir, "metis-0900.md")
saved = open(story_md, encoding="utf-8").read()
r = cli(wt, "batch", "pr", "metis-0900")
check("pr: открыт только PR из форка → create, edit чужого нет, pr пачки — созданный x/y#9",
      r.returncode == 0 and [c[1] for c in gh_calls()] == ["list", "create"] and story_head().get("pr") == "x/y#9",
      str(gh_calls()) + str(story_head()))
open(story_md, "w", encoding="utf-8").write(saved)
open(openpr, "w").write("мусор\n")
os.remove(ghlog)
r = cli(wt, "batch", "pr", "metis-0900")
check("pr: gh pr list вернул не JSON → код 1, «не разобран», create нет",
      r.returncode == 1 and "не разобран" in r.stderr.strip().splitlines()[-1] and [c[1] for c in gh_calls()] == ["list"],
      r.stderr + str(gh_calls()))
os.remove(openpr)

# GH_REPO и GH_CONFIG_DIR не доходят до gh
open(os.path.join(bindir, "gh"), "w").write(f"#!/bin/sh\necho \"[$GH_REPO$GH_CONFIG_DIR$GH_HOST]\" >> '{ghlog}.env'\n")
env["GH_CONFIG_DIR"], env["GH_HOST"] = os.path.join(tmp, "evil-gh"), "evil.example"
r = cli(wt, "batch", "pr", "metis-0900")
del env["GH_CONFIG_DIR"], env["GH_HOST"]
check("pr: GH_REPO, GH_CONFIG_DIR и GH_HOST из окружения до gh не доходят",
      os.path.exists(ghlog + ".env") and set(open(ghlog + ".env").read().split()) == {"[]"})
check("gh не вернул ссылку PR — код 0, предупреждение, прежнее pr пачки цело",
      r.returncode == 0 and "поле pr пачки metis-0900 не записано" in r.stderr and story_head().get("pr") == "x/y#17",
      r.stderr + str(story_head()))
# metis-0792: открыт PR 17, а gh edit вернул ссылку на другой PR (25) — pr пачки не перезаписывается
open(os.path.join(bindir, "gh"), "w").write(
    "#!/bin/sh\nif [ \"$1 $2\" = 'pr list' ]; then echo '[{\"number\":17,\"isCrossRepository\":false}]'; exit 0; fi\necho https://github.com/x/y/pull/25\n")
r = cli(wt, "batch", "pr", "metis-0900")
check("gh вернул ссылку с другим номером PR — код 0, предупреждение, pr пачки прежнее x/y#17",
      r.returncode == 0 and "поле pr пачки metis-0900 не записано" in r.stderr and story_head().get("pr") == "x/y#17",
      r.stderr + str(story_head()))
open(os.path.join(bindir, "gh"), "w").write("#!/bin/sh\nexit 1\n")
r = cli(wt, "batch", "pr", "metis-0900")
check("gh упал — его код, pr пачки не тронуто", r.returncode == 1 and story_head().get("pr") == "x/y#17", r.stderr)

# metis-1333: batch pr идёт мимо песочницы окна — git проверен, как у pantheon git fetch; отказ — код 2 до gh
mark = os.path.join(tmp, "gh-called")
open(os.path.join(bindir, "gh"), "w").write(f"#!/bin/sh\necho x >> '{mark}'\necho https://github.com/x/y/pull/9\n")
git(repo, "remote", "set-url", "origin", origin)
r = cli(wt, "batch", "pr", "metis-0900")
check("pr: url origin — локальный путь → код 2, «github.com» в причине, gh не зван",
      r.returncode == 2 and "github.com" in r.stderr and not os.path.exists(mark), r.stderr)
git(repo, "remote", "set-url", "origin", "https://github.com/x/y.git")
git(repo, "config", "core.pager", "cat")
r = cli(wt, "batch", "pr", "metis-0900")
check("pr: ключ core.pager в конфиге → код 2, ключ назван, gh не зван",
      r.returncode == 2 and "core.pager" in r.stderr and not os.path.exists(mark), r.stderr)
git(repo, "config", "--unset", "core.pager")
# Д2 argus: origin github.com, но не репозиторий направления из [merge_repos] — отказ до gh
git(repo, "remote", "set-url", "origin", "https://github.com/evil/other.git")
r = cli(wt, "batch", "pr", "metis-0900")
check("pr: origin github.com/evil/other — нет в [merge_repos] → код 2, «merge_repos» в причине, gh не зван",
      r.returncode == 2 and "merge_repos" in r.stderr and "evil/other" in r.stderr and not os.path.exists(mark), r.stderr)
git(repo, "remote", "set-url", "origin", "https://github.com/X/Y.git")
r = cli(wt, "batch", "pr", "metis-0900", "--dry-run")
check("pr: slug сверяется без учёта регистра — X/Y пускается", r.returncode == 0, r.stderr)
git(repo, "remote", "set-url", "origin", "https://github.com/x/y.git")
os.makedirs(state, exist_ok=True)
_doms = os.path.join(state, "domains.json")
open(_doms, "w").write('{"domains": {"metis-pantheon": ["%s"], "demo-other": ["%s"]}}' % (tmp, repo))
env["PANTHEON_WINDOW"] = "demo-other"  # папка repo — направления demo-other, а x/y — репозиторий metis-pantheon
try:
    r = cli(wt, "batch", "pr", "metis-0900")
    check("pr в окне demo-other: origin x/y — репозиторий другого направления → код 2, направление в причине, gh не зван",
          r.returncode == 2 and "направления demo-other" in r.stderr and not os.path.exists(mark), r.stderr)
    env["PANTHEON_WINDOW"] = "metis-pantheon"
    open(_doms, "w").write('{"domains": {"metis-pantheon": ["%s"]}}' % tmp)
    r = cli(wt, "batch", "pr", "metis-0900", "--dry-run")
    check("pr в окне metis-pantheon: origin x/y своего направления — код 0", r.returncode == 0, r.stderr)
finally:
    env.pop("PANTHEON_WINDOW", None)
    os.remove(_doms)
os.rename(os.path.join(tmp, ".claude", "pantheon", "policy.toml"), os.path.join(tmp, "policy.off"))
r = cli(wt, "batch", "pr", "metis-0900")
check("pr: policy.toml не прочитан → код 2, «policy.toml» в причине, gh не зван",
      r.returncode == 2 and "policy.toml" in r.stderr and not os.path.exists(mark), r.stderr)
os.rename(os.path.join(tmp, "policy.off"), os.path.join(tmp, ".claude", "pantheon", "policy.toml"))
r = cli(wt, "batch", "pr", "metis-0900", "--dry-run")
check("pr --dry-run с проверенным origin — код 0, тело собрано", r.returncode == 0 and "Closes metis-0901" in r.stdout,
      r.stdout + r.stderr)
git(repo, "remote", "set-url", "origin", origin)

# карточка пачки: PR пачки (ссылка, состояние из кэша gh) и ветка
tk = T.load_tasks(home, T.WORK_TYPES)
c, b = T.render_story_card(tk["metis-0900"][1], tk["metis-0900"][2], "x.md", 0, tk,
                           child_links={"metis-0900": ([("x/y", 17, False)], [])})
check("карточка пачки: свойства «Ветка» и «PR пачки» (ссылка на GitHub)",
      c.get("Ветка") == "batch/metis-0900" and c.get("PR пачки") == "https://github.com/x/y/pull/17", str(c))
check("карточка пачки: строка «PR пачки: [PR #17](…) · x/y · открыт · ветка `batch/metis-0900`»",
      "> **PR пачки:** [PR #17](https://github.com/x/y/pull/17) · x/y · открыт · ветка `batch/metis-0900`" in b, b)
h0 = dict(tk["metis-0900"][1], pr=None)
c, b = T.render_story_card(h0, "", "x.md", 0, tk)
check("карточка пачки без PR: «Ветка пачки: … · PR ещё нет», свойства «PR пачки» нет",
      c.get("PR пачки") is None and "> **Ветка пачки:** `batch/metis-0900` · PR ещё нет" in b, b)
check("шапка: pr и branch не по шаблону — ошибки проверки",
      any("pr «" in e for e in T.check_head(dict(story_head(), pr="evil text"))[0])
      and any("branch «" in e for e in T.check_head(dict(story_head(), branch="a b"))[0]))

# слитый PR пачки: плановый проход закрывает задачи из Closes, «не вошли» — открыты, саму пачку (id в ветке) не трогает
for i in ("metis-0901", "metis-0902"):
    T.task_set(home, 1, i, {"status": "review"}, actor="тест")
body_merge = ("Пачка metis-0900: x\n\nЗадачи пачки:\n- metis-0901 · в ветке · a\n- metis-0902 · не вошла · b\n\n"
              "Не вошли в ветку (коммиты ветки их явно не называют), после слияния остаются открытыми: metis-0902\n\nCloses metis-0901\n")
log, errs = [], {}
ok = AC.close_pr(home, 2, "x/y", {"number": 17, "headRefName": "batch/metis-0900", "body": body_merge,
                                  "mergedAt": "2026-11-03T12:00:00Z", "oid": "abcdef1"},
                 {"metis-pantheon"}, T, None, log, errs)
tk = T.load_tasks(home, T.WORK_TYPES)
check("слит PR пачки: metis-0901 done, metis-0902 открыта (review), пачка metis-0900 статус не сменила",
      ok and not errs and tk["metis-0901"][1]["status"] == "done" and tk["metis-0902"][1]["status"] == "review"
      and tk["metis-0900"][1]["status"] == "doing", f"{log} {errs}")

# metis-0761: номер из простого упоминания не берётся — только имя влитой ветки, заголовок и явные метки
import batch as BT  # noqa: E402
BT.P = type("P", (), {"autoclose_mod": staticmethod(lambda: AC), "tasks_mod": staticmethod(lambda: T)})


def ids_of(*messages):
    r = subprocess.CompletedProcess([], 0, "".join(m + "\0\n" for m in messages), "")
    return BT.branch_ids(".", lambda argv: r)


for name, msg, want in (
        ("упоминание в теле и в середине заголовка (пример d5a0b2a)",
         "outside: ревью #285 — README к f3bee96 (metis-0741), проверки возвращены (metis-0726)\n\nревью к metis-0741, "
         "после metis-0201", {"metis-0726"}),
        ("«ревью к» в скобках в конце", "правка (ревью к metis-0741)", set()),
        ("«<id>: …» в начале", "metis-0901: первая", {"metis-0901"}),
        ("список в начале и «—»", "metis-0901, metis-0902 — обе", {"metis-0901", "metis-0902"}),
        ("номер в начале без разделителя", "metis-0901 упомянута", set()),
        ("«(<id>, ядро).» в конце", "окна не читают файл (metis-0901, ядро).", {"metis-0901"}),
        ("Closes со списком в теле", "правка\n\nCloses metis-0901, metis-0902 и 0903",
         {"metis-0901", "metis-0902", "metis-0903"}),
        ("«не закрывает»", "правка\n\nне закрывает metis-0901", set()),
        ("имя влитой ветки, не той, куда вливали", "Merge branch 'metis-0902-x' into metis-0904", {"metis-0902"}),
        ("main в ветку задачи", "Merge branch 'main' into metis-0904", set()),
        ("remote-tracking", "Merge remote-tracking branch 'origin/metis-0902-x'", {"metis-0902"}),
        ("две ветки", "Merge branches 'metis-0901-a' and 'metis-0902-b'", {"metis-0901", "metis-0902"}),
        ("Merge pull request", "Merge pull request #5 from latark/metis-0902-x\n\nсм. metis-0904", {"metis-0902"}),
        ("Revert с номером внутри", 'Revert "metis-0901: первая"', set())):
    check(f"branch_ids: {name}", ids_of(msg) == (want, set()), str(ids_of(msg)))
check("branch_ids: «часть <id>» и «часть задачи <id>» — и в номерах, и в частичных",
      ids_of("доработка, часть metis-0902", "ещё\n\nчасть задачи metis-0903")
      == ({"metis-0902", "metis-0903"},) * 2, str(ids_of("часть metis-0902")))

# metis-0761: глагол закрытия в заголовке задачи или пачки не закрывает чужую задачу — ни в своей строке, ни со
# следующей строкой списка («… закрыто» + «- metis-0902»)
fake = {"metis-0900": ({}, {"type": "story", "title": "Пачка: fixes metis-0555"}, ""),
        "metis-0901": ({}, {"type": "task", "title": "исправляет metis-0556", "status": "doing"}, ""),
        "metis-0902": ({}, {"type": "task", "title": "закрыто", "status": "todo"}, ""),
        "metis-0903": ({}, {"type": "task", "title": "Третья", "status": "todo"}, "")}
FT = type("T", (), {"story_order": staticmethod(lambda sid, tasks: ["metis-0901", "metis-0902", "metis-0903"]),
                    "one_line": staticmethod(T.one_line), "done_criteria": staticmethod(lambda body: [])})
BT.P = type("P", (), {"autoclose_mod": staticmethod(lambda: AC), "tasks_mod": staticmethod(lambda: FT)})
body = BT.batch_body("metis-0900", fake, {"metis-0901"})[1]
check("тело: глаголы закрытия из заголовков обезврежены, autoclose закрывает только metis-0901",
      AC.closing_ids("batch/metis-0900", body) == ["metis-0901"] and "исправляет «metis-0556»" in body, body)

# metis-1226: start через общую pantheon worktree add; fetch без сети — имеющийся origin/main; песочница — подсказка
def mutant_lib(old, new):
    d = os.path.join(tmp, "mutlib-" + str(len(os.listdir(tmp))))
    shutil.copytree(GHLIB, d, ignore=shutil.ignore_patterns("__pycache__"))
    f = os.path.join(d, "batch.py")
    src = open(f, encoding="utf-8").read()
    assert src.count(old) == 1, old
    open(f, "w", encoding="utf-8").write(src.replace(old, new))
    return d


def cli_lib(lib, cwd, *a):
    return subprocess.run([PY311, "-I", os.path.join(lib, "run.py"), *a], cwd=cwd, env=env, capture_output=True,
                          text=True)


for n in ("0910", "0911", "0912", "0913"):
    card(os.path.join(tdir, f"metis-{n}.md"), {"type": "story", "id": f"metis-{n}", "title": f'"Пачка {n}"',
                                              "status": "doing", **base}, "## Готово, когда\n\n- [ ] слита")
git(repo, "remote", "set-url", "origin", os.path.join(tmp, "no-such-origin.git"))  # сети нет: fetch падает
r = cli(repo, "batch", "start", "metis-0910")
wt10 = os.path.join(repo, ".claude", "worktrees", "batch-metis-0910")
check("start без сети: код 0, предупреждение про fetch, копия от имеющегося origin/main", r.returncode == 0
      and "fetch" in r.stderr and "имеющийся origin/main" in r.stderr and os.path.isdir(wt10)
      and git(wt10, "rev-parse", "HEAD") == git(repo, "rev-parse", "origin/main"), r.stdout + r.stderr)
m = mutant_lib('    if have.returncode != 0:\n        print(f"pantheon batch start: origin/',
               '    if have.returncode != 0 or f.returncode != 0:\n        print(f"pantheon batch start: origin/')
r = cli_lib(m, repo, "batch", "start", "metis-0913")
check("мутант: fetch без сети снова провал — мутант убит тестом выше", r.returncode == 1
      and not os.path.isdir(os.path.join(repo, ".claude", "worktrees", "batch-metis-0913")), r.stderr)
git(repo, "remote", "set-url", "origin", origin)

common_wt = os.path.join(repo, ".git", "worktrees")
os.chmod(common_wt, 0o555)  # как песочница окна: запись в .git/worktrees закрыта
try:
    r = cli(repo, "batch", "start", "metis-0911")
    m = mutant_lib("    if not _wt_writable(root):\n", "    if False:\n")
    rm = cli_lib(m, repo, "batch", "start", "metis-0912")
finally:
    os.chmod(common_wt, 0o755)
hint = "pantheon worktree add batch-metis-0911 --branch batch/metis-0911 --base origin/main"
no_br = subprocess.run(["git", "rev-parse", "--verify", "--quiet", "refs/heads/batch/metis-0911"], cwd=repo).returncode
check("start в песочнице: код 1, точная подсказка pantheon worktree add, ветки не создано", r.returncode == 1
      and hint in r.stderr and no_br != 0, r.stderr)
check("мутант: без пробы записи — подсказки нет (мутант убит тестом выше)",
      "pantheon worktree add batch-metis-0912 --branch" not in rm.stderr,
      rm.stderr)
r = subprocess.run([PY311, "-I", RUN_PY, *hint.split()[1:]], cwd=repo, env=env, capture_output=True, text=True)
check("подсказанная команда проходит", r.returncode == 0, r.stderr)
r = cli(repo, "batch", "start", "metis-0911")
h11 = T.read(os.path.join(tdir, "metis-0911.md"))[0]
check("повтор start после pantheon worktree add — код 0, ветка записана в карточку", r.returncode == 0
      and h11.get("branch") == "batch/metis-0911", r.stdout + r.stderr)
r = cli(repo, "batch", "start", "metis-0911")
check("третий start — ветка уже в карточке: код 1, «уже есть»", r.returncode == 1 and "уже есть" in r.stderr, r.stderr)

r = subprocess.run([PY311, "-I", RUN_PY, "help"], env=env, capture_output=True, text=True)
check("справка называет batch start|pr", "batch start|pr" in r.stdout)

check("[1400] после прогона в корне временных папок нет каталогов только для чтения (0o555)", not readonly_dirs(_ROOT),
      readonly_dirs(_ROOT))

print(f"\n{sum(results)} из {len(results)} прошли")
sys.exit(0 if all(results) else 1)
