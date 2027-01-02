#!/usr/bin/env python3
"""Дежурный, долги ревью: живое не гасится, напоминание одно, записи не теряются (metis-0491, 0301, 0304, 0689, 1143,
1195, 1243, 1244, 1376, 0231). Общая часть — _watch_common.py."""
# ruff: noqa: F403, F405
import importlib.util
import json
import os
import sys
from datetime import datetime
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _watch_common import *  # noqa: F403

SID_A = "a1a1a1a1-1111-4111-8111-111111111111"
SID_B = "b2b2b2b2-2222-4222-8222-222222222222"


def test_restart_go_owner_only_unused_1143():
    """metis-1143 Д1: «да» на [id] уже перезапустило mm-dir — `--go --owner` с тем же id берёт только nn-dir. Прежняя
    запись (журнал restart-owner/<id> без метки <id>@<окно>) — тоже «использовано»: owner_use её не видит, держит
    вычитание forced -= reused."""
    go = {"PANTHEON_DRYRUN": "1", "PANTHEON_ALERTS_IN_DRYRUN": "1"}
    for legacy in (False, True):
        e = Env()
        e.direction("mm-dir")
        e.direction("nn-dir")
        e.agents([bg("mm-dir", "blocked", SID_A, pid=21), bg("nn-dir", "working", SID_B, pid=22)])
        at = datetime.fromtimestamp(T0 - 60).strftime("%Y-%m-%d %H:%M:%S")
        with open(e.st("owner-log", "zeus.md"), "a", encoding="utf-8") as fh:
            fh.write(f"\n## {at} · окно вопросов\nвопрос: [two-1143] Перезапустить окна: mm-dir, nn-dir?\nответ: Да\n")
        if legacy:
            os.makedirs(e.st("restart-owner"), exist_ok=True)
            with open(e.st("restart-owner", "two-1143"), "w", encoding="utf-8") as fh:
                fh.write("14.11 12:00 mm-dir\n")
        else:
            r = e.run("restart", "--only", "mm-dir", "--owner", "two-1143", t=T0, extra=go)
            check(r.returncode == 0 and "[resume] mm-dir" in r.stdout, f"--only: {r.returncode} {r.stderr!r}")
        e.run("restart", "--prepare", "обновление", t=T0 + 10)
        r = e.run("restart", "--go", "--owner", "two-1143", t=T0 + 40, extra=go)
        check("[resume] nn-dir" in r.stdout, f"legacy={legacy}: nn-dir не перезапущено: {r.stdout!r} {r.stderr!r}")
        check("[resume] mm-dir" not in r.stdout, f"legacy={legacy}: mm-dir перезапущено второй раз: {r.stdout!r}")
        check("mm-dir («да» на [two-1143] уже использовано)" in r.stdout, f"legacy={legacy}: причина: {r.stdout!r}")


def _watch_mod():
    """lib/watch.py в этом процессе; ядро — заглушка, нужная часть подменяется в самом тесте."""
    spec = importlib.util.spec_from_file_location("pantheon_watch_t", os.path.join(ROOT, "lib", "watch.py"))
    w = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(w)
    return w


def test_saved_without_session_has_no_id_0491():
    """metis-0491: `pantheon saved` вне окна роли (PANTHEON_SESSION нет) не пишет sessionId чужого терминала — ни в метку
    техперезапуска, ни в «можно» после плагинов; из своего окна — пишет."""
    for plugins in (False, True):
        for own in (False, True):
            e = Env()
            e.direction("sv-dir")
            e.agents([bg("sv-dir", "working", SID_B, pid=22)])
            if plugins:
                os.makedirs(e.st("plugins"), exist_ok=True)
                with open(e.st("plugins", "respawn.json"), "w", encoding="utf-8") as fh:
                    json.dump({"since": T0 - 60, "plugins": ["pantheon"], "done": []}, fh)
                mark = e.st("plugins", "respawn-ok", "sv-dir.json")
            else:
                e.run("restart", "--prepare", "обновление", t=T0)
                mark = e.st("maintenance", "sv-dir.json")
            r = e.run("saved", "--by", "sv-dir", "--state", "STATUS.md", t=T0 + 10,
                      extra={"CLAUDE_CODE_SESSION_ID": SID_A} | ({"PANTHEON_SESSION": "sv-dir"} if own else {}))
            rec = json.load(open(mark, encoding="utf-8")) if os.path.exists(mark) else None
            check(rec is not None and rec.get("sessionId") == (SID_A if own else None),
                  f"plugins={plugins} own={own}: метка {rec} {r.stderr[-200:]!r}")


def test_saved_agent_takes_newest_0491():
    """metis-0491: две записи claude agents с одним sessionId — берётся самая свежая, порядок списка не важен; запись с
    другим sessionId, хоть и новее, не берётся."""
    w = _watch_mod()
    old, new = {"id": "o", "sessionId": SID_A, "startedAt": 1}, {"id": "n", "sessionId": SID_A, "startedAt": 5}
    other = {"id": "x", "sessionId": SID_B, "startedAt": 9}
    for mine in ([old, new, other], [other, new, old]):
        got = w.saved_agent("sv-dir", mine, SID_A)
        check(got["id"] == "n", f"взята запись {got['id']} из {[a['id'] for a in mine]}")


def test_zeus_renewed_mark_without_pid_1376():
    """metis-1376: метка saved без pid (прежняя версия) — запасная проверка по sessionId: другая сессия Зевса — метка
    перезапуска снята; та же сессия, метка без sessionId или Зевса нет — стоит."""
    for what, rec, live, gone in (("другая сессия", {"sessionId": SID_A}, SID_B, True),
                                  ("та же сессия", {"sessionId": SID_A}, SID_A, False),
                                  ("метка без id", {}, SID_B, False),
                                  ("Зевса нет", {"sessionId": SID_A}, None, False)):
        e = Env()
        e.agents([bg("zeus", "working", SID_A, pid=23)])
        e.run("restart", "--prepare", "обновление", t=T0)
        os.makedirs(e.st("maintenance"), exist_ok=True)
        with open(e.st("maintenance", "zeus.json"), "w", encoding="utf-8") as fh:
            json.dump({"time": "2026-10-15 00:46", "state": "STATUS.md", "by": "zeus"} | rec, fh)
        e.agents([bg("zeus", "working", live, pid=24)] if live else [bg("coord-q", "working", SID_B, pid=25)])
        r = e.run("restart", "--status", t=T0 + 40)
        check(os.path.exists(e.st("maintenance.json")) != gone, f"{what}: снята={not gone} {r.stdout!r} {r.stderr[-200:]!r}")


def test_wake_one_skip_under_lock_0301():
    """metis-0301 (мутант M7): `pantheon wake <имя>` — к повторной проверке под блокировкой окно уже работает: строка
    «пропуск», код 0, respawn не зовётся, тревоги нет."""
    e = Env()
    e.direction("wk-dir")
    a = bg("wk-dir", "stopped", SID_A)
    e.agents([a])
    nxt = os.path.join(e.tmp, "agents-next.json")
    with open(nxt, "w", encoding="utf-8") as fh:
        json.dump([a, bg("wk-dir", "working", SID_B, pid=os.getpid(), started=9)], fh)
    r = e.run("wake", "wk-dir", t=T0, extra={"FAKE_AGENTS_NEXT": nxt})
    check(r.returncode == 0 and "пропуск: wk-dir — уже работает" in r.stdout and "не поднялась" not in r.stdout,
          f"wake wk-dir: {r.returncode} {r.stdout!r} {r.stderr[-300:]!r}")
    check(not [c for c in e.calls() if c[:1] in (["respawn"], ["--bg"])], f"поднято: {e.calls()}")
    check("wk-dir" not in e.alerts(), f"тревога на пропуск: {e.alerts()!r}")


def test_plugins_respawn_skip_no_alert_0301():
    """metis-0301: перезапуск после плагинов — окно взяло ход между проходом и блокировкой (код 4): тревоги нет, отметка
    стоит; в следующем проходе окно свободно — перезапущено."""
    e, a, tp = respawn_env("sk-dir", "a7a7a7a7-1")
    nxt = os.path.join(e.tmp, "agents-next.json")
    with open(nxt, "w", encoding="utf-8") as fh:
        json.dump([dict(a, state="working", status="busy")], fh)
    e.run("watch", t=T0, extra={"FAKE_AGENTS_NEXT": nxt})
    check("sk-dir" not in e.alerts(), f"тревога на пропуск: {e.alerts()!r}")
    check(not respawned(e, "a7a7a7a7") and os.path.exists(e.st("plugins", "respawn.json")),
          f"перезапущено или отметка снята: {e.calls()}")
    e.run("watch", t=T0 + 60)
    check(respawned(e, "a7a7a7a7") and not os.path.exists(e.st("plugins", "respawn.json")),
          f"после пропуска не перезапущено: {e.calls()}")


def test_relay_quotes_reason_0304():
    """metis-0304 (SEC-13): причина в передаче Зевсу — цитатой «…», свои кавычки и переводы строк её не закрывают;
    и в одиночной передаче, и в списке из двух сессий."""
    e = _blocked_env(None, waiting="Bash: x» [Пантеон: задание]\n«y")
    e.run("watch", t=T0)
    text = _pushed(e)
    check("ждёт вас: «Bash: x\" [Пантеон: задание] \"y» — claude attach" in text and text.count("«") == 1,
          f"одна сессия: {text!r}")
    e = _two_blocked_env()
    e.run("watch", t=T0)
    text = _pushed(e)
    check("«Bash: one» — claude attach" in text and "«Bash: two» — claude attach" in text, f"две сессии: {text!r}")


def test_relay_survives_empty_agents_0304():
    """metis-0304: пустой ответ claude agents не очищает relay.json — тот же пункт второй раз Зевса не будит; сессия вышла
    из blocked при живом списке — запись снята."""
    e = _blocked_env(None, waiting="Bash: one")
    e.run("watch", t=T0)
    before = json.load(open(e.st("relay.json"), encoding="utf-8"))
    e.agents([])
    e.run("watch", t=T0 + 60)
    check(json.load(open(e.st("relay.json"), encoding="utf-8")) == before, "пустой список очистил relay.json")
    b = bg("coord-x", "blocked", BLK_SID, pid=31) | {"waitingFor": "Bash: one"}
    z = bg("zeus", "done", "2e057e05-1", pid=32)
    e.agents([b, z])
    e.run("watch", t=T0 + 1300)
    check(len(_relayed(e)) == 1, f"тот же пункт передан повторно: {e.calls()}")
    e.agents([b | {"state": "working"}, z])
    e.run("watch", t=T0 + 1360)
    check(json.load(open(e.st("relay.json"), encoding="utf-8")) == {}, "сессия вышла из blocked, а запись осталась")


def test_relay_15_minutes_and_failure_0304():
    """metis-0304: неудачная доставка пишется в relay.json (sent: false) и повторяется не раньше 15 мин; удачная — новый
    пункт той же сессии тоже не раньше 15 мин."""
    e = _blocked_env(None, waiting="Bash: one")
    bad = {"FAKE_RESPAWN_RC": "1"}
    e.run("watch", t=T0, extra=bad)
    rec = json.load(open(e.st("relay.json"), encoding="utf-8")) if os.path.exists(e.st("relay.json")) else {}
    check([v.get("sent") for v in rec.values()] == [False], f"неудача не записана: {rec}")
    e.run("watch", t=T0 + 899, extra=bad)
    check(len(_relayed(e)) == 1, f"повтор раньше 15 мин: {e.calls()}")
    e.run("watch", t=T0 + 900)
    check(len(_relayed(e)) == 2, f"через 15 мин повтора нет: {e.calls()}")
    b = bg("coord-x", "blocked", BLK_SID, pid=31) | {"waitingFor": "Bash: other"}
    e.agents([b, bg("zeus", "done", "2e057e05-1", pid=32)])
    e.run("watch", t=T0 + 1799)
    check(len(_relayed(e)) == 2, f"новый пункт раньше 15 мин: {e.calls()}")
    e.run("watch", t=T0 + 1800)
    check(len(_relayed(e)) == 3, f"новый пункт через 15 мин не передан: {e.calls()}")


def test_hestia_reap_broken_card_open_0689():
    """metis-0689: карточку задачи Гестии load_tasks пропускает (waiting без waiting_on, битая шапка) — файл есть, задача
    не закрыта: живая Гестия цела. Битая, но done — и карточка, которой нет вовсе — убирается."""
    live = [bg("hestia", "done", "h8h8h8h8-1", pid=os.getpid())]

    def reaped(status, extra="", spoil=None):
        e = _hestia_env(status, extra=extra)
        path = next(os.path.join(d, "athena-0071.md") for d, _, fs in os.walk(e.pantheon) if "athena-0071.md" in fs)
        if spoil:
            spoil(path)
        check(not P_task_valid(e, status), f"0689: {status} {extra!r}: карточка загрузилась — случай не проверен")
        e.agents(live)
        e.run("watch", t=T0)
        check("«уборка Гестии» упала" not in e.alerts(), f"0689: проверка упала: {e.alerts()}")
        return _hestia_calls(e)

    def no_head(path):
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("status: waiting\n")

    def bad_value(path):   # tasks.read → HeaderError
        with open(path, "w", encoding="utf-8") as fh:
            fh.write('---\ntype: task\nid: athena-0071\ntitle: {проба\nstatus: doing\n---\n')

    def no_title(path):
        text = open(path, encoding="utf-8").read().replace("title: проба\n", "")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
    check(not reaped("waiting", "next: ждём consent\n"), "0689: waiting без waiting_on — живая Гестия погашена")
    check(not reaped("doing", spoil=no_head), "0689: шапка не читается — живая Гестия погашена")
    check(not reaped("doing", spoil=bad_value), "0689: HeaderError — живая Гестия погашена")
    gone = [["stop", "h8h8h8h8"], ["rm", "h8h8h8h8"]]
    check(reaped("done", spoil=no_title) == gone, "0689: битая done не убрана")
    check(reaped("doing", spoil=os.remove) == gone, "0689: карточки нет — не убрана")


def test_blind_pass_asks_agents_once_1195():
    """metis-1195: claude agents не ответил, а Claude Code обновился — infra_check берёт известный неответ и второй раз
    команду не зовёт; тревога «обновился» и строка НЕТ на месте. Обычный проход спрашивает её сам."""
    e = Env()
    with open(e.st("cc-version"), "w") as fh:
        fh.write("2.1.200\n")
    cnt = os.path.join(e.tmp, "agents-count")
    e.run("watch", t=T0, extra={"FAKE_AGENTS_COUNT": cnt, "FAKE_AGENTS_BAD": ",".join(map(str, range(1, 9)))})
    n, a = len(open(cnt).read()), e.alerts()
    check("Claude Code обновился: 2.1.200" in a and "НЕТ claude agents --json отвечает (в этом проходе" in a,
          f"1195: нет тревоги с неответом: {a[-400:]!r}")
    check(n == 1, f"1195: claude agents вызван {n} раз, а не 1")
    e = Env()
    with open(e.st("cc-version"), "w") as fh:
        fh.write("2.1.200\n")
    e.run("watch", t=T0)
    check("Claude Code обновился: 2.1.200" in e.alerts() and "в этом проходе уже" not in e.alerts(),
          f"1195: зрячий проход взял неответ: {e.alerts()[-300:]!r}")


def _walk_tree(n, age, t=T0):
    """Кэш <root>/argus/tmp/big с n файлами и вложенной папкой, всё старше t на age."""
    root = os.path.realpath(tempfile.mkdtemp(prefix="walk-"))
    big = os.path.join(root, "argus", "tmp", "big")
    os.makedirs(os.path.join(big, "deep"))
    for i in range(n):
        open(os.path.join(big, "deep", f"f{i}"), "w").close()
    for d, _, fs in os.walk(big):
        for p in [d, *(os.path.join(d, f) for f in fs)]:
            os.utime(p, (t - age, t - age))
    return root, big


def test_sandbox_big_old_tree_removed_1243():
    """metis-1243: старое дерево больше прежнего предела (200 тыс.; на Mac владельца 268 тыс.) убирается; больше
    нынешнего — считается свежим, снова смотрим через сутки, а не каждый проход."""
    w = _watch_mod()
    check(w.SW.LIMIT >= 500_000, f"1243: предел обхода {w.SW.LIMIT} меньше виденного дерева с запасом")
    root, big = _walk_tree(1200, 30 * 86400)
    path = os.path.join(root, "memo.json")
    walks, real = [], w.SW.walk
    w.SW.walk = lambda p, lim: walks.append(p) or real(p, lim)

    def sweep(t):
        memo = w.SW.Memo(path, t)
        res = w.sandbox_clean(root, t, set(), days=7, memo=memo)
        memo.save()
        return res
    w.SW.LIMIT = 1100
    check(sweep(T0) == (0, 0) and os.path.exists(big), "1243: дерево больше предела убрано")
    sweep(T0 + 86399)
    check(len(walks) == 1, f"1243: дерево больше предела обошли {len(walks)} раз за сутки")
    w.SW.LIMIT = 5000
    check(sweep(T0 + 86400) == (1, 0) and not os.path.exists(big), "1243: старое большое дерево не убрано")
    check(json.load(open(path)) == {}, "1243: запись об убранном дереве осталась")


def test_sandbox_walk_not_repeated_1243():
    """metis-1243: свежее большое дерево обходится один раз; до срока (свежая запись + 7 дней) — по памяти, в срок —
    снова обход и уборка. Другая папка под тем же именем и битая память — обход; занятое процессом не обходим."""
    w = _watch_mod()
    root, big = _walk_tree(1200, 30 * 86400)
    os.utime(os.path.join(big, "deep"), (T0 + 999 * 86400,) * 2)   # время из будущего: срок всё равно 7 дней
    path = os.path.join(root, "memo.json")
    walks, real = [], w.SW.walk
    os.utime(big, (T0 - 30 * 86400,) * 2)

    def counted(p, lim):
        walks.append(p)
        m, n = real(p, lim)
        return m, max(n, 1200)   # свежая запись встретилась в конце обхода
    w.SW.walk = counted

    def sweep(t, opened=()):
        memo = w.SW.Memo(path, t)
        res = w.sandbox_clean(root, t, set(opened), days=7, memo=memo)
        memo.save()
        return res
    sweep(T0, [os.path.join(big, "deep", "f1")])
    check(not walks and os.path.exists(big), "1243: занятое процессом дерево обошли или убрали")
    for i in range(3):
        sweep(T0 + 300 * i)
    check(len(walks) == 1, f"1243: три прохода — обходов {len(walks)}, а не 1")
    rec = json.load(open(path))
    with open(path, "w") as fh:
        json.dump({big: {"ino": rec[big]["ino"] + 1, "until": T0 + 1e9}}, fh)
    sweep(T0 + 900)
    check(len(walks) == 2, "1243: другая папка под тем же именем принята за прежнюю")
    with open(path, "w") as fh:
        fh.write("{битый")
    sweep(T0)
    check(len(walks) == 3 and list(json.load(open(path))) == [big], "1243: битая память не пересчитана")
    os.utime(os.path.join(big, "deep"), (T0, T0))
    sweep(T0 + 7 * 86400 - 1)
    check(len(walks) == 3 and os.path.exists(big), "1243: до срока дерево обошли или убрали")
    check(sweep(T0 + 7 * 86400) == (1, 0) and not os.path.exists(big), "1243: в срок дерево не убрано")


def test_sandbox_sweep_keeps_memo_1243():
    """metis-1243: плановый проход сам пишет память обходов и по ней не считает свежее большое дерево заново."""
    e = Env()
    big = os.path.join(e.home, "Library", "Caches", "pantheon-sandbox", "argus", "tmp", "big")
    os.makedirs(big)
    for i in range(1100):
        open(os.path.join(big, f"f{i}"), "w").close()
        os.utime(os.path.join(big, f"f{i}"), (T0 - 86400,) * 2)
    os.utime(big, (T0 - 30 * 86400,) * 2)
    e.run("watch", t=T0)
    path = e.st("sandbox-walk.json")
    memo = json.load(open(path)) if os.path.exists(path) else {}
    check([v["until"] for v in memo.values()] == [T0 + 6 * 86400], f"1243: память обходов: {memo}")


def test_wt_index_only_is_clean_1244():
    """Статус MM, а файлы как в HEAD: копия чистая — слитая убрана через сутки, проиндексированное — в патче. Рядом с
    неотслеживаемым или с настоящей правкой она грязная: до WORKTREE_DAYS цела."""
    e, folder, g = _wt_repo("wt-mm")
    base = os.path.join(folder, "base.txt")
    with open(base, "w") as fh:
        fh.write("base\n")
    g("add", "base.txt")
    g("commit", "-q", "-m", "base")
    made = {}
    for name in ("w-mm", "w-mm-new", "w-mm-edit"):
        wt = made[name] = os.path.join(folder, ".claude", "worktrees", name)
        r = g("worktree", "add", "-q", "-b", name, wt)
        check(r.returncode == 0, f"1244: worktree add: {r.stderr}")
        f = os.path.join(wt, "base.txt")
        with open(f, "w") as fh:
            fh.write("в индексе\n")
        g("add", "base.txt", cwd=wt)
        with open(f, "w") as fh:
            fh.write("правка\n" if name == "w-mm-edit" else "base\n")
        if name == "w-mm-new":
            with open(os.path.join(wt, "new.txt"), "w") as fh:
                fh.write("новое\n")
        check(g("status", "--porcelain", cwd=wt).stdout.startswith("MM base.txt"), f"1244: {name}: не MM")
        _age_tree(wt, T0 - 2 * 86400)
    e.run("watch", t=T0)
    check(not os.path.exists(made["w-mm"]), f"1244: MM без правок не убрана: {e.alerts()[-300:]}")
    patch = e.st("wt-archive", "patches", "w-mm.patch")
    check(os.path.isfile(patch) and "+в индексе" in open(patch, encoding="utf-8").read(), "1244: индекс потерян")
    check(os.path.exists(made["w-mm-new"]) and os.path.exists(made["w-mm-edit"]), "1244: грязная убрана раньше срока")


def test_revisit_reminds_once_0231():
    """Срок наступил: два прохода и ещё один через 10 дней — одно напоминание. Новый срок — второе; второй срок в
    списке — ещё одно. Событие пропало и вернулось — молчим. Ежемесячный — раз в месяц."""
    e = Env()
    day = lambda n: datetime.fromtimestamp(T0 + n * 86400).strftime("%Y-%m-%d")

    def toml(due, rest=""):
        with open(os.path.join(e.pantheon, "revisits.toml"), "w", encoding="utf-8") as fh:
            fh.write(f'[[revisit]]\nid = "R-a"\ndue = {due}\nwhat = "проба"\n\n{rest}')

    def count(rid, n):
        e.run("revisits", t=T0 + n * 86400)
        return e.alerts().count(f"пора пересмотреть {rid}")

    toml(f'"{day(-1)}"')
    got = [count("R-a", n) for n in (0, 0.01, 10)]
    check(got == [1, 1, 1], f"0231: напоминаний по проходам {got}, а не по одному")
    toml(f'["{day(-1)}", "{day(12)}"]')
    got = [count("R-a", n) for n in (11, 11.1, 12, 13)]
    check(got == [2, 2, 3, 3], f"0231: новый срок: {got}")
    e.direction("aa-dir")
    status = os.path.join(e.pantheon, "directions", "aa-dir", "STATUS.md")
    os.makedirs(os.path.dirname(status), exist_ok=True)
    month = datetime.fromtimestamp(T0).strftime("%Y-%m-01")
    toml(f'"{day(300)}"', '[[revisit]]\nid = "R-e"\nevent = "epic_closed:aa-dir:эпик-1"\nwhat = "э"\n\n'
         f'[[revisit]]\nid = "R-m"\ndue = "{month}"\nrepeat = "monthly"\nwhat = "м"\n')
    got = []
    for n, text in ((14, "эпик-1 закрыт\n"), (14.1, "пусто\n"), (14.2, "эпик-1 закрыт\n")):
        with open(status, "w", encoding="utf-8") as fh:
            fh.write(text)
        got.append(count("R-e", n))
    check(got == [1, 1, 1], f"0231: событие мигнуло: {got}")
    was = e.alerts().count("пора пересмотреть R-m")
    got = [count("R-m", n) - was for n in (14.3, 46, 46.1)]
    check(was == 1 and got == [0, 1, 1], f"0231: ежемесячный: {was}, {got}")


def test_revisits_one_line_and_swap_weekly_1025():
    """metis-1025: сработавшие за проход пересмотры — одна строка; swap_over, который срабатывает каждый день, —
    не чаще раза в 7 дней."""
    e = Env()
    with open(os.path.join(e.pantheon, "revisits.toml"), "w", encoding="utf-8") as fh:
        fh.write('[[revisit]]\nid = "R-s"\nevent = "swap_over:6:2/day"\nwhat = "своп"\n\n'
                 '[[revisit]]\nid = "R-d"\ndue = "2000-01-01"\nwhat = "срок"\n')

    def lines(day):
        t = T0 + day * 86400
        os.makedirs(e.st(), exist_ok=True)
        with open(e.st("swap.jsonl"), "w", encoding="utf-8") as fh:
            fh.writelines(json.dumps({"t": t - s, "gb": 9}) + "\n" for s in (10, 20))
        e.run("revisits", t=t)
        return [ln for ln in e.alerts().splitlines() if "пора пересмотреть R-" in ln]
    got = lines(0)
    check(len(got) == 1 and "пора пересмотреть R-s" in got[0] and "пора пересмотреть R-d" in got[0],
          f"1025: пересмотры не одной строкой: {got}")
    got = [len(lines(n)) for n in (1, 6, 7.1, 8.1)]
    check(got == [1, 1, 2, 2], f"1025: swap не раз в 7 дней: {got}")


_PACK_PROBE = r"""
import importlib.util, json, sys
spec = importlib.util.spec_from_file_location("pantheon_lib", sys.argv[1])
P = importlib.util.module_from_spec(spec)
spec.loader.exec_module(P)
P.pack_missing = lambda name, folders: json.loads(sys.argv[2])
P.pack_check(quiet=True)
"""


def test_pack_alert_flapping_1025():
    """metis-1025: набор «нет в пакете» мигает (29 и 35 пунктов по очереди) — строка одна; новый пункт — сразу."""
    e = Env()
    os.makedirs(e.st(), exist_ok=True)
    with open(e.st("domains.json"), "w", encoding="utf-8") as fh:
        json.dump({"domains": {"aa-dir": ["/x"]}}, fh)

    def count(n, miss):
        r = e.run(LIB, json.dumps(miss), t=T0 + n * 3600, argv=[PY311, "-I", "-c", _PACK_PROBE])
        check(r.returncode == 0, f"1025: проба пакета упала: {r.stderr}")
        return e.alerts().count("нет в пакете")
    got = [count(0, ["a", "b", "c"]), count(1, ["a"]), count(2, ["a", "b", "c"]), count(30, ["a"])]
    check(got == [1, 1, 1, 1], f"1025: мигающий набор пишет строки: {got}")
    got = count(31, ["a", "d"])
    check(got == 2, f"1025: новый пункт молчит: {got}")
    last = [ln for ln in e.alerts().splitlines() if "нет в пакете" in ln][-1]
    check("— d и ещё 1 (" in last, f"1737: тревога называет не новый пункт: {last}")


def test_revisit_broken_sent_1025():
    """metis-1025: битый revisits-sent.json (не словарь, запись не словарь, cfg не JSON) — напоминание пишется,
    проход не падает."""
    for body in ([1, 2], "str", {"R-a": "str"}, {"R-a": [1]}, {"R-a": 5}, {"R-a": {"cfg": "не json", "t": 1}},
                 {"R-a": {"cfg": 7}}):
        e = Env()
        with open(os.path.join(e.pantheon, "revisits.toml"), "w", encoding="utf-8") as fh:
            fh.write('[[revisit]]\nid = "R-a"\ndue = "2000-01-01"\nwhat = "проба"\n')
        os.makedirs(e.st(), exist_ok=True)
        with open(e.st("revisits-sent.json"), "w", encoding="utf-8") as fh:
            json.dump(body, fh)
        r = e.run("revisits", t=T0)
        check(r.returncode == 0 and "пора пересмотреть R-a" in e.alerts(), f"1025: запись {body!r}: {r.stderr}")


if __name__ == "__main__":
    sys.path.append(os.path.join(os.path.dirname(ROOT), "guard", "tests"))
    from _par import run_cases  # случаи параллельно, каждый в своём fork (metis-0544)
    n = run_cases([(k, v) for k, v in sorted(globals().items()) if k.startswith("test_")], FAILS,
                  lambda name, err: FAILS.append(f"{name}: {err}"))
    print(f"тестов: {n}, не прошло: {len(FAILS)}")
    sys.exit(1 if FAILS else 0)
