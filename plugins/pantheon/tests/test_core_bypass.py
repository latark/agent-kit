#!/usr/bin/env python3
"""PR ядра, слитый мимо Touch ID (metis-1712, lib/core_bypass.py), — через `pantheon autoclose fetch` с поддельным gh:
обычный PR, слитый не через Пантеон, — без тревоги, задача из Closes закрыта; PR ядра без строки согласия на head — одна
срочная тревога с номером, ссылкой и откатом, повтор молчит; Touch ID — тихо; первый проход старые PR не поднимает; gh
не ответил — ждём, а не молчим навсегда и не кричим зря.

Запуск: python3 -I plugins/pantheon/tests/test_core_bypass.py  (код выхода 0 — все прошли)
"""
import atexit
import contextlib
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _py311 import PY311  # CLI pantheon — только на Python 3.11+

_ROOT = tempfile.mkdtemp(prefix="core-bypass-root-")
tempfile.tempdir = _ROOT
os.environ["TMPDIR"] = _ROOT
atexit.register(shutil.rmtree, _ROOT, True)

LIB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lib")
CLI = os.path.join(LIB, "pantheon.py")
RUN_PY = os.path.join(LIB, "run.py")  # загрузчик, как bin/pantheon
sys.path.insert(0, LIB)
import tasks as T  # noqa: E402

T0 = 1_792_000_000
results = []
REPO = "latark/agent-kit"
CORE = "plugins/guard/hooks/merge_gate.py"
PANTHEON = "plugins/pantheon/lib/pantheon.py"
FAKE_GH = """#!/bin/sh
d="$FAKE_GH_DIR"; repo=""; state=""; prev=""
echo "$@" >> "$d/calls.log"
for a in "$@"; do
  case "$prev" in --repo) repo="$a";; --state) state="$a";; esac
  prev="$a"
done
if [ "$1 $2" = "pr list" ]; then
  f="$d/$(echo "$repo" | tr / _)-$state.json"
  [ -f "$f" ] && cat "$f" || echo "[]"
  exit 0
fi
if [ "$1" = "api" ]; then
  f="$d/api/$(printf %s "$2" | tr -c 'A-Za-z0-9.' _)"
  [ -f "$f" ] && cat "$f" && exit 0
  echo "нет ответа" >&2
fi
exit 1
"""
DIRS = '[[direction]]\nname = "metis-pantheon"\nproject = "Пантеон"\n\n[[direction]]\nname = "demo"\nproject = "Демо"\n'
POLICY = '[merge_repos]\nmetis-pantheon = ["latark/agent-kit"]\ndemo = ["acme/site"]\n'


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("ok  " if ok else "FAIL") + " " + name + ("" if ok or not detail else f"  [{detail}]"))


def text(p):
    with open(p, encoding="utf-8") as fh:
        return fh.read()


def write(p, s):
    with open(p, "w", encoding="utf-8") as fh:
        fh.write(s)


def make():
    tmp = os.path.realpath(tempfile.mkdtemp(prefix="core-bypass-test-"))
    home, state, view, gh = (os.path.join(tmp, x) for x in ("pantheon", "state", "view", "gh"))
    for d in ("directions/metis-pantheon/tasks", "directions/demo/tasks", "inbox/tasks"):
        os.makedirs(os.path.join(home, d))
    os.makedirs(view)
    os.makedirs(gh)
    os.makedirs(os.path.join(tmp, ".claude", "pantheon"))
    write(os.path.join(home, "schedule.toml"), 'primary_host = "mac-a"\n')
    write(os.path.join(home, "directions.toml"), DIRS)
    write(os.path.join(tmp, ".claude", "pantheon", "policy.toml"), POLICY)
    write(os.path.join(gh, "gh"), FAKE_GH)
    os.chmod(os.path.join(gh, "gh"), 0o755)
    env = {"PATH": gh + ":" + os.environ["PATH"], "HOME": tmp, "PANTHEON_HOME": home, "PANTHEON_STATE": state,
           "PANTHEON_VIEW": view, "PANTHEON_HOST": "mac-a", "PANTHEON_DRYRUN": "1", "PANTHEON_NO_NOTIFY": "1",
           "PANTHEON_FAKE_IDLE": "0", "FAKE_GH_DIR": gh, "PANTHEON_GH": os.path.join(gh, "gh"), "TMPDIR": tmp}
    return tmp, home, state, gh, env


def pan(env, t, *a):
    return subprocess.run([PY311, "-I", RUN_PY, *a], env=dict(env, PANTHEON_NOW=str(t)), capture_output=True, text=True,
                          timeout=120)


def new(env, home, t, direction, title, *extra):
    r = pan(env, t, "task", "new", "--text", "тест", "--direction", direction, "--title", title, *extra)
    tid, rel = (r.stdout.split() + ["", ""])[:2]
    return tid, os.path.join(home, rel), r


def write_gh(gh, repo, state, prs):
    write(os.path.join(gh, repo.replace("/", "_") + "-" + state + ".json"), json.dumps(prs))


def iso_utc(t):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))


def pr(n, branch, body, t, oid):
    return {"number": n, "title": "t", "headRefName": branch, "body": body, "createdAt": iso_utc(t - 3600),
            "mergedAt": iso_utc(t), "mergeCommit": {"oid": oid}}


def sha(s):
    return hashlib.sha1(str(s).encode()).hexdigest()


class Case:
    """Папка с поддельным gh. merged — слитые PR, api — ответы `gh api`; первый проход (since) уже был в T0 - 7200."""

    def __init__(self, first=True):
        self.tmp, self.home, self.state, self.gh, env = make()
        self.env = dict(env, PANTHEON_ALERTS_IN_DRYRUN="1", PANTHEON_NOTIFY_LOG=os.path.join(self.tmp, "notify.log"))
        self.api, self.rows = os.path.join(self.gh, "api"), []
        os.makedirs(self.api)
        if first:
            self.fetch(T0 - 7200)

    def answer(self, url, text):
        with open(os.path.join(self.api, re.sub(r"[^A-Za-z0-9.]", "_", url)), "w", encoding="utf-8") as fh:
            fh.write(text)

    def merge(self, n, paths, body="", t=T0 - 600, base="main", api=True, **f):
        """Слитый PR: строка списка gh и ответы api о нём."""
        head, b = sha(f"h{n}"), sha(f"b{n}")
        row = dict(pr(n, f"fix-{n}", body, t, oid=sha(f"o{n}")), headRefOid=head, baseRefName=base,
                   changedFiles=len(paths), files=[{"path": p, "changeType": "MODIFIED"} for p in paths])
        self.rows.append(dict(row, **f))
        write_gh(self.gh, REPO, "merged", self.rows)
        if api:
            self.details(n, [{"filename": p, "status": "modified"} for p in paths])
        return head, b

    def details(self, n, files, count=None):
        self.answer(f"repos/{REPO}/pulls/{n}", json.dumps(
            {"head": {"sha": sha(f"h{n}")}, "base": {"sha": sha(f"b{n}")}, "changed_files": len(files) if count is None else count}))
        self.answer(f"repos/{REPO}/pulls/{n}/files?per_page=100", "".join(json.dumps(f) + "\n" for f in files))

    def blobs(self, n, old, new, want=PANTHEON):
        head, b = sha(f"h{n}"), sha(f"b{n}")
        self.answer(f"repos/{REPO}/compare/{b}...{head}", b + "\n")
        self.answer(f"repos/{REPO}/contents/{want}?ref={b}", old)
        self.answer(f"repos/{REPO}/contents/{want}?ref={head}", new)

    def approve(self, n, head, repo=REPO):
        d = os.path.join(self.state, "owner-log")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "merge-approve.log"), "a", encoding="utf-8") as fh:
            fh.write(f"2026-10-13T10:00:00+07:00 merge-approve {repo}#{n} {head}\n")

    def fetch(self, t=T0):
        with contextlib.suppress(FileNotFoundError):
            os.remove(os.path.join(self.gh, "calls.log"))
        self.last = pan(self.env, t, "autoclose", "fetch")
        return self.last

    def _lines(self, path):
        return text(path).splitlines() if os.path.exists(path) else []

    def alerts(self, word="КРИТИЧНО"):
        return [ln for ln in self._lines(os.path.join(self.home, "alerts.md")) if "PR" in ln and word in ln]

    def pushes(self):
        return [ln for ln in self._lines(os.path.join(self.tmp, "notify.log")) if "мимо Touch ID" in ln]

    def asked(self):
        return [ln for ln in self._lines(os.path.join(self.gh, "calls.log")) if ln.startswith("api") and "/pulls/" in ln]

    def pending(self):
        return sorted(json.load(open(os.path.join(self.state, "core-bypass.json"), encoding="utf-8"))["pending"])

    def dump(self):
        return self.last.stdout + self.last.stderr + "\n".join(self.alerts(""))


@contextlib.contextmanager
def case(first=True):
    c = Case(first)
    try:
        yield c
    finally:
        shutil.rmtree(c.tmp, True)


def test_plain():
    """Пункт 1: PR вне ядра, слитый не через Пантеон (ни заявки, ни согласия)."""
    with case() as c:
        tid, p, _ = new(c.env, c.home, T0 - 7200, "metis-pantheon", "Обычная", "--status", "doing", "--next", "x")
        c.merge(5, ["plugins/pantheon/lib/tasks.py"], f"Closes {tid}")
        r = c.fetch()
        check("[п. 1] обычный PR мимо Пантеона: задача из Closes закрыта", r.returncode == 0
              and T.read(p)[0].get("status") == "done", c.dump())
        check("[п. 1] …тревоги и уведомления нет, gh лишний раз не спрошен",
              not c.alerts() and not c.pushes() and not c.alerts("ядро") and not c.asked(), c.dump())


def test_bypass():
    """Пункт 3: ядро без согласия — одна срочная тревога; карточка всё равно закрывается, повтор молчит."""
    with case() as c:
        tid, p, _ = new(c.env, c.home, T0 - 7200, "metis-pantheon", "Ядро", "--status", "doing", "--next", "x")
        head, _b = c.merge(6, [CORE], f"Closes {tid}")
        c.fetch()
        got = c.alerts()
        check("[п. 3] ядро мимо Touch ID: одна тревога с номером, ссылкой и откатом", len(got) == 1
              and f"{REPO}#6" in got[0] and f"https://github.com/{REPO}/pull/6 " in got[0]
              and f"`gh pr revert 6 -R {REPO}`" in got[0] and head[:12] in got[0], c.dump())
        check("[п. 3] …она срочная: уведомление «критично» сразу", len(c.pushes()) == 1 and "критично" in c.pushes()[0],
              str(c.pushes()))
        check("[п. 3] …задача закрыта в том же проходе", T.read(p)[0].get("status") == "done", c.dump())
        c.fetch(T0 + 600)
        check("[п. 3] повторный проход: второй тревоги нет, gh не спрошен",
              len(c.alerts()) == 1 and len(c.pushes()) == 1 and not c.asked(), c.dump())
        os.remove(os.path.join(c.state, "core-bypass.json"))
        c.fetch(T0 + 1200)
        c.fetch(T0 + 1800)
        check("состояние пропало: старые PR заново не поднимаются", len(c.alerts()) == 1, c.dump())


def test_touch_id():
    with case() as c:
        for n in (11, 12, 13):  # пачка одним касанием: строка на каждый PR со своим head
            head, _b = c.merge(n, [CORE])
            c.approve(n, head)
        c.fetch()
        check("слияние по Touch ID, и пачкой: тревоги нет, gh не спрошен", not c.alerts() and not c.asked(), c.dump())
    for name, args in (("другой head", (14, sha("другой"))), ("другой PR", (15, sha("h14"))),
                       ("другой репозиторий", (14, sha("h14"), "acme/site"))):
        with case() as c:
            c.merge(14, [CORE])
            c.approve(*args)
            c.fetch()
            check(f"согласие на {name} не в счёт: тревога есть", len(c.alerts()) == 1, c.dump())
    with case() as c:
        head, _b = c.merge(16, [CORE])
        os.makedirs(os.path.join(c.state, "logs"), exist_ok=True)
        with open(os.path.join(c.state, "logs", "merge.jsonl"), "w", encoding="utf-8") as fh:
            fh.write(json.dumps({"event": "merged", "repo": REPO, "pr": 16, "head": head}) + "\n")
        c.fetch()
        check("запись logs/merge.jsonl согласием не считается", len(c.alerts()) == 1, c.dump())


def test_first_run_and_late():
    with case(first=False) as c:
        c.merge(20, [CORE])
        c.fetch()
        c.fetch(T0 + 600)
        check("первый проход после выпуска: старый PR ядра тревоги не поднимает", not c.alerts() and not c.asked(), c.dump())
        c.merge(21, [CORE], t=T0 + 900)
        c.fetch(T0 + 1200)
        check("…а слитый после него — поднимает", len(c.alerts()) == 1 and "#21" in c.alerts()[0], c.dump())
    with case() as c:
        head, _b = c.merge(22, [CORE], t=T0 - 30)
        c.merge(23, [CORE], t=T0 - 30)
        c.fetch()
        check("слит 30 с назад, согласия ещё нет: ждём", not c.alerts() and c.pending() == ["22", "23"], c.dump())
        c.approve(22, head)
        c.fetch(T0 + 600)
        check("согласие записано позже — тихо, у соседа его так и нет — тревога",
              len(c.alerts()) == 1 and "#23" in c.alerts()[0] and not c.pending(), c.dump())


def test_unknown():
    with case() as c:
        c.merge(30, [CORE], api=False)
        c.merge(31, ["plugins/pantheon/lib/tasks.py"], api=False, changedFiles=300)
        c.fetch()
        check("gh не ответил: не кричим, PR ждут", not c.alerts("") and c.pending() == ["30", "31"], c.dump())
        c.rows = []
        write_gh(c.gh, REPO, "merged", [])  # PR ушли из кэша — ждущие не теряются
        c.fetch(T0 + 7 * 3600)
        c.fetch(T0 + 8 * 3600)
        slow = c.alerts("не узнать")
        check("не узнать дольше 6 ч: по одной обычной тревоге на PR, проверка идёт дальше", len(slow) == 2
              and not c.alerts() and not c.pushes() and c.pending() == ["30", "31"], c.dump())
        c.details(30, [{"filename": CORE, "status": "modified"}])
        c.details(31, [{"filename": "plugins/pantheon/lib/tasks.py", "status": "modified"}])
        c.fetch(T0 + 9 * 3600)
        check("gh ответил: ядро — тревога, обычный — тихо", len(c.alerts()) == 1 and "#30" in c.alerts()[0]
              and not c.pending(), c.dump())
    with case() as c:
        c.merge(32, ["docs/a.md"], api=False, changedFiles=300)
        c.details(32, [{"filename": "docs/a.md", "status": "modified"}], count=300)
        c.fetch()
        check("список файлов у gh неполон — «не знаю», а не «обычный»", c.pending() == ["32"], c.dump())
    with case() as c:
        head, _b = c.merge(33, [CORE])
        c.approve(33, head)
        log = os.path.join(c.state, "owner-log", "merge-approve.log")
        os.rename(log, log + ".real")
        os.symlink(log + ".real", log)
        c.fetch()
        check("журнал согласий не читается: «не знаю», а не «согласия нет»", not c.alerts() and c.pending() == ["33"], c.dump())


def test_core_rules():
    """core: True кэша — и «не сверить без сети»: уточнение по правилу шлюза."""
    src = text(CLI)
    inside = src.replace("    try:\n        with open(policy_path, \"rb\") as fh:",
                         "    _x = 1\n    try:\n        with open(policy_path, \"rb\") as fh:", 1)
    outside = src.replace("def autoclose_cmd(rest):\n", "def autoclose_cmd(rest):\n    _y = 1\n", 1)
    check("пробы правок отличаются от исходника", inside != src and outside != src)
    with case() as c:
        c.merge(40, [PANTHEON])
        c.blobs(40, src, outside)
        c.merge(41, [PANTHEON])
        c.blobs(41, src, inside)
        c.merge(42, [PANTHEON])  # compare не ответил
        c.fetch()
        check("pantheon.py: правка вне сборки окон — тихо, сборка — тревога, gh не ответил — ждём",
              len(c.alerts()) == 1 and "#41" in c.alerts()[0] and c.pending() == ["42"], c.dump())
    with case() as c:
        c.merge(43, ["docs/gate.py"], api=False, files=[{"path": "docs/gate.py", "changeType": "RENAMED"}])
        c.details(43, [{"filename": "docs/gate.py", "previous_filename": CORE, "status": "renamed"}])
        c.merge(44, ["docs/b.md"], api=False, files=[{"path": "docs/b.md", "changeType": "RENAMED"}])
        c.details(44, [{"filename": "docs/b.md", "previous_filename": "docs/a.md", "status": "renamed"}])
        c.merge(45, [PANTHEON], api=False)
        c.details(45, [{"filename": PANTHEON, "status": "removed"}])
        c.merge(46, [CORE], base="batch/metis-1")
        c.fetch()
        nums = sorted(re.search(r"#(\d+)", ln).group(1) for ln in c.alerts())
        check("ядро переименовано или файл сборки удалён — тревога; обычное переименование и PR не в main — тихо",
              nums == ["43", "45"] and not c.pending(), c.dump())


def test_failure():
    """Сбой самой проверки: fetch не падает, но и не молчит."""
    with case() as c:
        p = os.path.join(c.state, "core-bypass.json")
        os.remove(p)
        os.makedirs(p)
        r = c.fetch()
        c.fetch(T0 + 600)
        bad = [ln for ln in c._lines(os.path.join(c.home, "alerts.md")) if "мимо Touch ID не прошла" in ln]
        check("проверка упала: код fetch 0, причина в stderr, одна тревога", r.returncode == 0
              and "проверка не прошла" in r.stderr and len(bad) == 1, c.dump())


def main():
    test_plain()
    test_bypass()
    test_touch_id()
    test_first_run_and_late()
    test_unknown()
    test_core_rules()
    test_failure()
    print(f"{sum(results)} из {len(results)} прошли")
    sys.exit(0 if results and all(results) else 1)


if __name__ == "__main__":
    main()
