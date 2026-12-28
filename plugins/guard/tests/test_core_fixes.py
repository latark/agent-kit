#!/usr/bin/env python3
"""Пачка правок guard_rules (metis-1608): на каждый снятый ложный отказ — рядом опасный случай, который по-прежнему
отклоняется. metis-0152, 0280 (п. 1), 0376, 0610, 0684, 0762, 0913, 0986, 1177, 1245, 1274, 1534 и долг #730.

Запуск: python3 -I plugins/guard/tests/test_core_fixes.py
"""
import contextlib
import importlib.util
import io
import json
import os
import re
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _guard_common import *  # noqa: E402,F403

RULES = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "hooks", "guard_rules.py")
results = []


def check(name, ok, info=None):
    results.append(bool(ok))
    print(("ok  " if ok else "FAIL") + " " + name + ("" if ok or not info else "\n     " + str(info)[:600]))


home = new_home()  # noqa: F405
os.environ["HOME"] = home
j = lambda rel: os.path.join(home, rel)
SHOP, KIT, KN = "projects/shopKeeperApp", "projects/agent-kit", "ai/knowledge"


def win(role, window=None):
    return {"PANTHEON_ROLE": role, "PANTHEON_WINDOW": window or role}


def ask(tool, ti, role="dev-sonnet", pdir=SHOP, sub=True, cwd=None, penv=None):
    """→ (deny|allow, причина, вывод)."""
    out = run(home, pdir, role, tool, ti, sub, cwd, raw=True, penv=penv)  # noqa: F405
    spec = json.loads(out).get("hookSpecificOutput", {}) if out.strip() else {}
    deny = spec.get("permissionDecision") == "deny"
    return "deny" if deny else "allow", spec.get("permissionDecisionReason") or "", spec


def bash(cmd, **kw):
    return ask("Bash", {"command": cmd}, **kw)


def expect(name, want, got, why=""):
    check(name, got[0] == want and why in got[1], got[:2])


try:
    # metis-0376
    got = bash('echo x > "$R/f"')
    expect("0376: совет про временную папку — mktemp -d -p с шаблоном", "deny", got,
           'mktemp -d -p "$TMPDIR" tmp-<задача>-XXXXXX')

    # metis-0280, пункт 1
    for cmd in ("pantheon role propose x --direction d", "pantheon role apply x", "pantheon role cancel x",
                "pantheon role $A x"):
        expect(f"0280: роль — {cmd} — отказ", "deny", bash(cmd), "команда пульта" if "$" not in cmd else "")
    expect("0280: роль — pantheon role status — можно", "allow", bash("pantheon role status"))
    for cmd in ("echo pantheon role apply x", "grep -rn pantheon role .", "pantheon role", "pantheon role -h",
                "pantheon role --help"):
        expect(f"0280: роль — {cmd} — можно", "allow", bash(cmd))
    for cmd in ("env X=1 pantheon role apply x", "timeout 5 pantheon role apply x", "bash -c 'pantheon role apply x'",
                "sh ~/.local/bin/pantheon role apply x", "python3 ~/.local/bin/pantheon.py role apply x",
                "cd /tmp && pantheon role apply x", "$P role apply x"):
        got = bash(cmd)
        check(f"0280: роль — {cmd} — отказ", got[0] == "deny", got[:2])
    expect("0280: сессия без роли — pantheon role apply — можно", "allow", bash("pantheon role apply x", role=None, sub=False))

    # metis-0762
    hq = win("hq")
    for cmd in ("pantheon browser click a", "pantheon browser type a b", "pantheon browser submit f --task metis-1",
                "pantheon browser --task metis-1 delete a", "sh ~/.local/bin/pantheon browser --here click a",
                "pantheon browser --script form/a.json submit --task metis-1",
                "pantheon browser --task metis-1 --script form/a.json submit",
                "pantheon browser script form/a.py --task metis-1", "pantheon browser --task metis-1 script form/a.py",
                "pantheon browser $A a"):
        expect(f"0762: субагент окна штаба — {cmd} — отказ", "deny",
               bash(cmd, role="general-purpose", pdir="ai/pantheon", penv=hq), "metis-0762")
    expect("0762: лид — browser click — отказ", "deny", bash("pantheon browser click a", role="hephaestus-shop"),
           "metis-0762")
    expect("0762: главная сессия штаба — browser click — отказ", "deny",
           bash("pantheon browser click a", role="hq", sub=False, pdir="ai/pantheon", penv=hq), "metis-0762")
    for cmd in ("pantheon browser click a", "pantheon browser submit f --task metis-1",
                "pantheon browser script form/a.py --task metis-1"):
        got = bash(cmd, role="charon", pdir="ai/pantheon", penv=hq)
        check(f"0762: charon — {cmd} — не отклоняется этим правилом", "metis-0762" not in got[1], got[:2])
    kit = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    flags = []
    for path, rx in (("guard/hooks/guard_rules.py", r"_BROWSER_VALUE_FLAGS = \{([^}]*)\}"),
                     ("pantheon/lib/browser.py", r"if a in \((\"--browser\"[^)]*)\)")):
        with open(os.path.join(kit, path), encoding="utf-8") as fh:
            flags.append(sorted(re.findall(r"--[a-z]+", re.search(rx, fh.read()).group(1))))
    check("0762: ключи browser со значением — те же, что в browser.py parse", flags[0] == flags[1], flags)
    got = bash("pantheon browser open https://example.com", role="general-purpose", pdir="ai/pantheon", penv=hq)
    check("0762: чтение — не отклоняется этим правилом", "metis-0762" not in got[1], got[:2])
    expect("0762: своя сессия без роли — можно", "allow", bash("pantheon browser click a", role=None, sub=False))
    expect("0762: субагент своей сессии без роли — можно", "allow",
           bash("pantheon browser click a", role="general-purpose"))

    # metis-0913
    expect("0913: окно роли — owner-edit run — отказ с подсказкой", "deny",
           bash("pantheon owner-edit run", role="domain-coordinator", sub=False, pdir=KIT,
                penv=win("domain-coordinator", "metis-pantheon")), "owner-edit propose")
    expect("0913: роль — owner-edit run по пути — отказ", "deny",
           bash("python3 ~/.local/bin/pantheon.py owner-edit run", role="hephaestus-pantheon", pdir=KIT), "metis-0913")
    got = bash("pantheon owner-edit status", role="hephaestus-pantheon", pdir=KIT)
    check("0913: owner-edit status этим правилом не отклоняется", "metis-0913" not in got[1], got[:2])

    # metis-0152: цикл по репозиториям
    w = win("domain-coordinator", "athena-shop")
    kw = dict(role="domain-coordinator", sub=False, penv=w)
    expect("0152: цикл git -C \"$d\" log — можно", "allow",
           bash('cd ~/projects && for d in */; do git -C "$d" log --oneline -1; done', **kw))
    for tail in ("push", "pull", "$x", "fetch origin"):
        expect(f"0152: git -C \"$d\" {tail} — отказ", "deny", bash(f'for d in */; do git -C "$d" {tail}; done', **kw),
               "Правило")
    for cmd in ('for d in */; do git -C "${d}" status --short 2>/dev/null; done',
                'for d in */; do echo "== $d"; git -C "$d" log --format="%h %s" -3; git -C "$d" branch --show-current; done',
                'for d in */; do git -C "$d" diff --stat 2>&1 | head -5 && git -C "$d" rev-parse HEAD; done'):
        expect(f"0152: {cmd} — можно", "allow", bash(cmd, **kw))
    loop = 'git -C "$d" log'
    for cmd in (  # обходы, найденные проверками; значение разбору неизвестно (for … in */)
            'for d in */; do eval git -C "$d" log; done', "for d in */; do eval 'git -C $d log'; done",
            'for d in */; do git --namespace -C "$d" origin HEAD; done', 'for d in */; do git "-C" $d log; done',
            'IFS=x; for d in */; do git -C $d log; done', 'for d in */; do git -c $d log; done',
            'for d in */; do git -C $d log; done', 'git -C ${d} log', 'git -C "$@" log', 'git -C "${a[@]}" log',
            'git -C "$(cat f)" log', 'git -C "$d"$x log', 'git -C "${d:-.}" log', 'git -c "$x" log',
            'git -C "$d" $x', 'git -C "$d" commit -m x', 'git -C "$d" branch -D x', 'git -C "$d" log $x',
            'git -C "$d" log --format="$f"', 'git -C  "$d" log', 'git --no-pager -C "$d" log',
            # всё, что рядом с точной формой
            f'eval "{loop}"', f"bash -c '{loop}'", f"source x; {loop}", f". ./x; {loop}", f"trap x EXIT; {loop}",
            f"alias g=x; {loop}", f"IFS=, ; {loop}", f"exec {loop}", f"{loop} | xargs echo", f"echo `date`; {loop}",
            f"x=$(date); {loop}", f"cat <<E\nE\n{loop}", f"{loop} & wait", f"{loop}; echo push", f'{loop}; g"i"t -c "$x" log',
            f"{loop}; $x log", 'git -C "$d" log; g"i"t -C $d log', f"env X=1 {loop}", f"e\\val x; {loop}"):
        # отказ любого правила: запись и eval часто раньше ловит pantheon-acl
        expect(f"0152: {cmd} — отказ", "deny", bash(cmd, **kw), "Правило")


    # долг #730 и metis-1534
    me = j(f"{KN}/me/finance.md")
    expect("730: Read $HOME/… — буквальное имя, не личное", "allow",
           ask("Read", {"file_path": "$HOME/ai/knowledge/me/finance.md"}))
    expect("730: Read полного личного пути — отказ", "deny", ask("Read", {"file_path": me}), "private")
    expect("730: Read ~/… — отказ", "deny", ask("Read", {"file_path": "~/ai/knowledge/me/finance.md"}), "private")
    expect("1534: Grep path с пробелом впереди — отказ", "deny",
           ask("Grep", {"pattern": "x", "path": " " + me}), "private")
    lit = {"Grep path": ("Grep", {"pattern": "x", "path": "$HOME/ai/knowledge/me"}),
           "Glob path": ("Glob", {"pattern": "*.md", "path": "$HOME/ai/knowledge/me"}),
           "Glob pattern": ("Glob", {"pattern": "$HOME/ai/knowledge/me/*.md"})}
    for name, (tool, ti) in lit.items():
        expect(f"730: {name} с $HOME — буквальное имя, не личное", "allow", ask(tool, ti))
    hint = "Исключения rg ставь последними"
    expect("1534: rg: подсказка о порядке исключений", "deny",
           bash("rg -g '!me' -g '!Self' -g '!Areas' -g '!People' -g 'm*' x ~/ai/knowledge"), hint)
    got = bash("rg -g '!me' x ~/ai/knowledge")
    check("1534: rg без отменённых исключений — без подсказки о порядке", got[0] == "deny" and hint not in got[1], got[:2])
    expect("1534: git log --grep с личным путём в тексте — можно", "allow",
           bash("git log --grep '~/ai/knowledge/me'"))
    expect("1534: cat личного файла — отказ", "deny", bash("cat ~/ai/knowledge/me/finance.md"), "private")
    ex = "-g '!me' -g '!Self' -g '!Areas' -g '!People'"
    expect("1534: rg с исключениями — можно", "allow", bash(f"rg {ex} x ~/ai/knowledge"))
    expect("1534: rg: положительный -g *.md после исключений — можно", "allow",
           bash(f"rg {ex} -g '*.md' x ~/ai/knowledge"))
    for pos in ("'**'", "'*'", "me"):
        expect(f"1534: rg: -g {pos} после исключений снимает их — отказ", "deny",
               bash(f"rg {ex} -g {pos} x ~/ai/knowledge"), "private")

    # metis-1534: оба прочтения пути с пробелами по краям
    for name, tool, ti in (
            ("Read с пробелом впереди", "Read", {"file_path": " " + me}),
            ("Read с пробелом в конце", "Read", {"file_path": me + " "}),
            ("NotebookRead с пробелом впереди", "NotebookRead", {"notebook_path": " " + me}),
            ("Grep path с пробелом в конце", "Grep", {"pattern": "x", "path": me + " "}),
            ("Glob path с пробелом в конце", "Glob", {"pattern": "*", "path": j(f"{KN}/me") + " "}),
            ("Glob pattern с пробелом впереди", "Glob", {"pattern": " " + j(f"{KN}/me/*.md")}),
            ("Write с пробелом впереди", "Write", {"file_path": " " + me, "content": "x"})):
        expect(f"1534: {name} — отказ", "deny", ask(tool, ti), "private")

    # metis-1534: rg — исключение не в счёт, если дальше положительный глоб, кроме простого расширения
    for tail in ("-g '!me' -g 'm*'", "-g '!me' -g 'me/**'", "-g '!me' -g '{me,x}'", "-g '!me' --glob='m?'",
                 "-g '!me' -ig 'm*'", "-g '!me' -g \"$G\"", "--iglob 'ME' -g '!me'", "-g '!me' --iglob '*.md'",
                 "-g '!**/me/**' -g '*.md'"):
        expect(f"1534: rg {tail} — отказ", "deny",
               bash(f"rg -g '!Self' -g '!Areas' -g '!People' {tail} x ~/ai/knowledge"), "private")
    for tail in ("-g '!me' -g '*.md'", "-g '*.md' -g '!me'", "-g='!me' -g'*.py'",
                 "-g '!**/me/**'"):
        expect(f"1534: rg {tail} — можно", "allow",
               bash(f"rg -g '!Self' -g '!Areas' -g '!People' {tail} x ~/ai/knowledge"))

    expect("1534: rg: -g 'm*' до исключений — можно", "allow",
           bash("rg -g 'm*' -g '!me' -g '!Self' -g '!Areas' -g '!People' x ~/ai/knowledge"))

    # metis-1534: невычислимый глоб слитно с флагом отменяет исключения; невычислимый шаблон поиска — нет
    for g in ('-g"$G"', "-g$G", '--glob="$G"', '--iglob="$G"', "-g{'**',x}", '-ig"a$G"',
              '"-g$G"', '"--glob=$G"', "-g'*'$G"):
        expect(f"1534: rg {g} после исключений — отказ", "deny", bash(f"rg {ex} {g} x ~/ai/knowledge"), "private")
    expect("1534: rg \"$pat\" с исключениями — можно", "allow", bash(f'rg "$pat" ~/ai/knowledge {ex}'))

    expect("0152: git --namespace -C \"$d\" origin при d=push — отказ", "deny",
           bash('for d in push; do git --namespace -C "$d" origin; done', **kw), "git-out")

    # metis-1534: --grep — текст только у log, rev-list, shortlog и до --; -m — не у grep, diff и не после --
    p = "~/ai/knowledge/me/finance.md"
    for cmd in (f"git grep --no-index -e . -e --grep {p}", f"git grep --no-index . -- --grep {p}",
                f"git diff --no-index -- --grep {p}", f"git diff --no-index -- -m {p}", f"git grep --no-index -e . -m {p}",
                f"git diff --no-index --grep {p} x",
                f"git log -p -m {p}", f"git show -m {p}", f'git -C "$d" diff --no-index -m {p} /dev/null'):
        expect(f"1534: {cmd} — отказ", "deny", bash(cmd), "private")
    for cmd in (f"git log --grep {p}", f"git rev-list --all --grep={p}", f"git shortlog --grep {p}",
                f"git commit -m '{p}'", 'git commit -m "про me/ и ' + p + '"',
                f"git -C ~/projects/shopKeeperApp commit -m '{p}'", f"git tag -a v1 -m '{p}'", f"git merge -m '{p}' x"):
        got = bash(cmd)
        check(f"1534: {cmd} — не private", "private" not in got[1], got[:2])

    # metis-1245: хвостовой перевод строки и heredoc
    for cmd in ("pantheon worktree add x\n", "cat > \"$TMPDIR/n.md\" <<'EOF'\npantheon worktree add x\nEOF\n"):
        got = bash(cmd, **kw)
        check(f"1245: {cmd!r} — не отклоняется worktree-cmd", "worktree" not in got[1], got[:2])
    for cmd in ("pantheon worktree add x\nrm -f y\n", "bash <<'EOF'\npantheon worktree add x\nEOF",
                "cat <<'EOF' | sh\npantheon worktree add x\nEOF", "cat <<EOF\n$(pantheon worktree add x)\nEOF",
                "cat <<'EOF'\ntext\nEOF\npantheon worktree add x; id",
                "cat <<'EOF'\npantheon worktree add x\nEOF\npantheon worktree add y && id"):
        expect(f"1245: {cmd!r} — отказ", "deny", bash(cmd, **kw), "")

    # metis-0986: регистр назначения fetch
    spec = importlib.util.spec_from_file_location("guard_under_test", RULES)
    g = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(g)
    check("0986: push — «Heads/main» по-прежнему main",
          any(r.lower() == "refs/heads/main" for r in g._dst_refs("Heads/main")))

    # metis-1177: подсказка
    verify = j(f"{SHOP}/.pantheon-verify")
    with open(verify, "w") as fh:
        fh.write("ci: tests\n")
    hint = lambda got: got[2].get("additionalContext", "")
    for cmd in ("python3 tests/test_x.py", "python3.14 -I plugins/x/scripts/run-tests.py", "python3 -m pytest", "pytest -q"):
        got = bash(cmd, role="hephaestus-shop")
        check(f"1177: {cmd} — подсказка, не отказ", got[0] == "allow" and "gh pr checks" in hint(got), got[2])
    for cmd, kw2 in (("heavy --probe python3 tests/test_x.py", {}), ("python3 app.py", {}),
                     ("python3 tests/test_x.py", {"role": None, "sub": False})):
        got = bash(cmd, **{"role": "hephaestus-shop", **kw2})
        check(f"1177: {cmd} {kw2} — без подсказки", not hint(got), got[2])
    # systemMessage шлюза слияния не теряется рядом с подсказкой
    spec = importlib.util.spec_from_file_location("guard_rules_hint", RULES)
    g = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(g)
    g.MODE, g.check_roles = "strict", lambda *a, **k: g.allow(["красная проверка"])
    g.check_window = g.check_pantheon = g.check_protect_config = g.check_domain = lambda *a: None
    buf, saved = io.StringIO(), dict(os.environ)
    os.environ["PANTHEON_ROLE"] = "domain-coordinator"
    try:
        with contextlib.redirect_stdout(buf):
            g.main(json.dumps({"hook_event_name": "PreToolUse", "tool_name": "Bash", "cwd": j(SHOP),
                               "tool_input": {"command": "pytest -q"}}).encode())
    finally:
        os.environ.clear()
        os.environ.update(saved)
    said = json.loads(buf.getvalue())
    check("1177: подсказка CI и systemMessage шлюза — вместе", "красная проверка" in said.get("systemMessage", "")
          and "gh pr checks" in said["hookSpecificOutput"].get("additionalContext", ""), said)
    os.remove(verify)
    got = bash("pytest -q", role="hephaestus-shop")
    check("1177: репозиторий без ci: — без подсказки", not hint(got), got[2])

    # metis-1274 и 0610: окно с личным
    pol_f, dom_f = j(".claude/pantheon/policy.toml"), j(".local/state/pantheon/domains.json")
    dom = json.loads(open(dom_f).read())
    dom["domains"]["mnemo-brain"] = ["~/ai/knowledge"]
    with open(dom_f, "w") as fh:
        json.dump(dom, fh)
    pol = open(pol_f).read()
    with open(pol_f, "w") as fh:
        fh.write(pol + 'mnemo-brain = ["latark/knowledge"]\n' if pol.rstrip().split("\n[")[-1].startswith("merge_repos")
                 else pol.replace("[merge_repos]\n", '[merge_repos]\nmnemo-brain = ["latark/knowledge"]\n'))
    mn = dict(role="domain-coordinator", sub=False, pdir=KN, cwd=f"{KN}/raw", penv=win("domain-coordinator", "mnemo-brain"))
    expect("1274: push окна с личным — причина называет папки из [private]", "deny",
           bash("git push origin HEAD:feat", role="domain-coordinator", sub=False, pdir=KN), "~/ai/knowledge/me/")
    # cwd — raw/ (личного внутри нет), папка запуска — с личным: признак берётся по папке запуска (0610)
    for cmd, why in (("gh pr create -R latark/knowledge -t t -b b", "откроет или сольёт владелец"),
                     ("gh pr merge 5 -R latark/knowledge --squash", "Сольёт владелец")):
        got = bash(cmd, **mn)
        expect(f"0610: {cmd} из raw/ — отказ окну с личным", "deny", got, why)
        check(f"0610: {cmd} — причина без «лид» и «слиять»", "лид" not in got[1] and "слиять" not in got[1], got[1])
        if "create" in cmd:
            check("1274: gh-out называет папки из [private]", "~/ai/knowledge/me/" in got[1], got[1])
    shop = dict(role="domain-coordinator", sub=False, penv=win("domain-coordinator", "athena-shop"))
    for sub in ("create -t t -b b", "comment 5 -b b"):
        got = bash(f"gh pr {sub} -R latark/shopkeeperapp", **shop)
        check(f"0610: окно продукта gh pr {sub.split()[0]} — подсказка pantheon pr, а не «с личным»",
              "с личным" not in got[1] and "pantheon pr" in got[1], got[:2])
    got = bash("gh pr merge 5 -R latark/shopkeeperapp --squash", **shop)
    check("0610: окно продукта gh pr merge — gh-out не отклоняет", "с личным" not in got[1] and "gh-out" not in got[1],
          got[:2])

    # metis-0684: мутанты ревью #257 (merge_gate не меняется — только тесты)
    mg = g._mg()
    check("0684 N1: один невычислимый адрес и merge в -H — не «лишнее слово»",
          not mg.api_loose([None, "-H", "x: merge"]))
    check("0684: адрес и лишнее слово — «лишнее слово»", mg.api_loose([None, None]))
    check("0684 N12: адрес слияния в значении поля при лишнем слове — отказ",
          isinstance(mg.api_merge_args(["-X", "POST", "repos/o/r/issues/1", None, "-f",
                                        "x=see/repos/o/r/pulls/7/merge"]), str))
    check("0684 n09: два позиционных и невычислимое значение -H — отказ",
          isinstance(mg.api_merge_args(["-X", "PUT", "repos/o/r/issues/1", "repos/o/r/pulls/7/merge", "-H", None]), str))
    for f in ("-q", "-t", "--template", "--jq"):
        check(f"0684 N23: merge только в {f} — не в счёт", not mg.api_says_merge([None, None, f, ".merged"]))
    for f in ("-H", "-p"):
        check(f"0684 n30: merge только в {f} — в счёт", mg.api_says_merge([None, None, f, "merge"]))
    a = "repos/o/r/pulls/9/merge"
    check("0684 N19: -X GET -iF — чтение", not g._gh_api_writes(["-X", "GET", "-iF", "a=b", a]))
    check("0684 N19: -iF без GET — запись", g._gh_api_writes(["-iF", "a=b", a]))
    check("0684 N21: -iX get — чтение", not g._gh_api_writes(["-iX", "get", a]))
    expect("0684 n26: роль — gh api -iiX PUT …/merge — отказ", "deny",
           bash("gh api -iiX PUT repos/o/r/pulls/7/merge", role="hephaestus-shop"), "Правило push")

    # metis-0934: после `cd X &&` папка только X; cd, который мог не сработать, прежнюю папку не снимает
    os.makedirs(j("tmpd"), exist_ok=True)
    acl = {"role": "prometheus", "pdir": "ai/pantheon", "penv": {"TMPDIR": j("tmpd")}}
    for cmd in ("cd $TMPDIR && echo x > f.txt", 'mkdir -p "$TMPDIR/s" && cd "$TMPDIR/s" && cat f > g',
                'cd "$TMPDIR"; python3 x.py > out.log 2>&1', 'D="$TMPDIR/q"; cd "$D" && echo x > f',
                "cd /tmp &&\n echo x > f", "cd /tmp || exit 1; echo x > f"):
        expect(f"0934: {cmd!r} — можно", "allow", bash(cmd, **acl))
    for cmd in ("cd /tmp/no-0934; rm alerts.md", "cd /tmp/no-0934 && a; rm alerts.md",
                "cd /tmp/no-0934 && a || rm alerts.md", "cd /tmp & rm alerts.md", "cd /tmp && a & rm alerts.md",
                "(cd /tmp); rm alerts.md", "true | cd /tmp && rm alerts.md", "cd /tmp && cd - && rm alerts.md",
                "cd /tmp/x-0934/.. && rm alerts.md", "cd /tmp && cd .. && rm alerts.md",
                "cd /tmp && env -C ~/ai/pantheon rm alerts.md", "cd /tmp && eval 'cd ..' && rm alerts.md",
                "pushd /usr && cd /tmp && popd && rm alerts.md", "if x; then\ncd /tmp\nfi; rm alerts.md",
                "true || cd /tmp && rm alerts.md", "true ||\ncd /tmp && rm alerts.md",
                "true ||\n\ncd /tmp && rm alerts.md", "false && cd /tmp; rm alerts.md", "f() { cd /tmp; }\nrm alerts.md", "cd $X && rm alerts.md",
                "cd /tmp && rm ~/ai/pantheon/alerts.md", "cd ~/ai/pantheon && rm alerts.md"):
        expect(f"0934: {cmd!r} — отказ", "deny", bash(cmd, **acl))
    # metis-1696: cd через ссылку не сужает, имя cd в кавычках узнаётся, назад — все прежние папки строки
    W = j("ai/pantheon")
    os.symlink(j("tmpd"), W + "/lnk")
    for cmd in (f"cd {W}/lnk && \\cd .. && rm alerts.md", "cd /tmp && 'cd' .. && rm alerts.md",
                "cd /tmp && c\\d .. && rm alerts.md"):
        expect(f"1696: {cmd!r} — отказ", "deny", bash(cmd, **acl))
    cmd = f"cd {W} && cd {W}/lnk && cd .. && rm alerts.md"
    expect(f"1696: {cmd!r} из другой папки — отказ", "deny", bash(cmd, **{**acl, "pdir": "tmpd"}))
    os.unlink(W + "/lnk")

    # metis-0279: имя сокета Telegram в тексте — не подключение
    tg = {"role": "domain-coordinator", "sub": False, "penv": win("shop")}
    for cmd in ("echo tg-readd.sock | wc -c", "grep -rn tg-readd.sock README.md", "git commit -m 'tg-readd.sock: срок'"):
        expect(f"0279: {cmd} — можно", "allow", bash(cmd, **tg))
    for cmd in ("nc -U ~/x/tg-readd.sock", "echo tg-readd.sock | xargs nc -U", "S=tg-readd.sock; nc -U $S",
                "nc -U < tg-readd.sock", "cat < tg-readd.sock", "echo 'nc -U tg-readd.sock' | sh",
                "echo $(nc -U tg-readd.sock)", "python3 - <<'E'\nopen('tg-readd.sock')\nE",
                "git -c alias.x='!nc -U tg-readd.sock' x", "GIT_SSH_COMMAND='nc -U tg-readd.sock' git log",
                "GIT_EXTERNAL_DIFF='nc -U tg-readd.sock' git diff", "GH_PAGER='nc -U tg-readd.sock' gh pr view 1",
                "X=tg-readd.sock; echo $X; GH_PAGER=\"nc -U $X\" gh pr view 1", "echo tg-readd.sock > $(date)"):
        expect(f"0279: {cmd!r} — отказ", "deny", bash(cmd, **tg), "Правило tg-role")

    # metis-0197: codex-dev — роль Пантеона и главной сессией (`--agent codex-dev`, без agent_id)
    for rel, want in (("ai/pantheon/board.md", "deny"), (".claude/agent-memory/clio/x.md", "deny"),
                      (".claude/agent-memory/codex-dev/x.md", "allow"), (SHOP + "/x.md", "allow")):
        expect(f"0197: главная сессия codex-dev, Write {rel} — {want}", want,
               ask("Write", {"file_path": j(rel), "content": "x"}, role="codex-dev", sub=False))
finally:
    shutil.rmtree(home, ignore_errors=True)

print(f"\n{sum(results)} из {len(results)} прошли")
sys.exit(0 if all(results) else 1)
