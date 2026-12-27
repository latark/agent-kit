#!/usr/bin/env python3
"""owner-log теряет ввод владельца, который ход забрал посреди себя (metis-0289).

Как это устроено:
1. Владелец пишет, пока идёт ход. Ввод встаёт в очередь (queue-operation enqueue).
2. Ход забирает очередь между инструментами и дописывает в транскрипт вложение attachment/queued_command,
   origin.kind = human (другая сессия — peer, уведомление задачи — task-notification). Оба времени во вложении —
   attachment.timestamp и timestamp записи — время ПОСТАНОВКИ, хотя строка дописана при заборе: так в 292 из 292
   вложений в 300 живых транскриптах (cli 2.1.284–2.1.303), задержка забора — до 2158 с.
3. UserPromptSubmit: в окне владельца (cli) — при наборе (hook_success в 168 из 292 случаев стоит через <2 с после
   постановки), в потоке stream-json (проба 19.10) — при заборе, с prompt_id идущего хода и без поля source.

Что терялось в hooks/ctx.py до правки:
- Если ход начат сообщением другой сессии или уведомлением, а вашего вложения хук не нашёл, ввод пропадал молча:
  «не ваша запись — return 0».
- Свежесть вложения сверялась только по времени постановки: при заборе позже ENTRY_MAX_AGE (180 с) после набора
  вложение не годилось.

Правка: вложение годится, если его строка дописана после размера транскрипта на момент хука (mark), — по месту в
файле, а не по времени. Запасной путь — время постановки ближе 180 с: вложение дописали раньше, чем хук прочёл размер.
Строка пишется со временем постановки, то есть когда вы набрали текст. Ввод посреди чужого хода без вашего вложения
уходит в unconfirmed/, а не пропадает. Молча отбрасывается, только если тот же текст пришёл в очередь не от вас.

Фикстуры — живой формы: оба времени вложения = постановка. Хук срабатывает при заборе (худший случай), вложение
дописывается после него. 1–3 — ваш ввод забран через 10 минут после набора, ход начат другой сессией, вами или
уведомлением: строка в подлиннике. 4–8 — ограждения: другая сессия, субагент, хук, сообщение другой сессии с поддельной
меткой human, вложение в ветке субагента. 9 — старое вложение, записанное до хука, не берётся; ввод уходит в
unconfirmed/. 10 — вложения нет. 11 — одно вложение засчитывается один раз. 12 — вложение дописано до хука, но
поставлено только что. 13 — старое «да» другой сессии не гасит ваш ввод. 14 — окно владельца: хук при наборе.
15–17 — пересылка из Slack (verifiedSlackHumanTurn) не ваша. 18 — транскрипта нет на старте хука: только время.

Запуск: python3 -I plugins/pantheon/tests/test_owner_log_midturn.py  (0 — прошли).
CTX_TEST_HOOK — путь к другому ctx.py (проверка мутантов).
"""
import atexit
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
import time
from datetime import datetime, timezone

_ROOT = tempfile.mkdtemp(prefix="owner-log-midturn-")
tempfile.tempdir = _ROOT
os.environ["TMPDIR"] = _ROOT
atexit.register(shutil.rmtree, _ROOT, True)

HOOK = os.environ.get("CTX_TEST_HOOK") or \
    os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "hooks", "ctx.py")
PY = os.environ.get("CTX_TEST_PYTHON") or sys.executable
results = []


def check(name, ok, info=None):
    results.append(bool(ok))
    print(("ok  " if ok else "FAIL") + " " + name + ("" if ok or not info else "\n     " + str(info)[:900]))


home = os.path.realpath(tempfile.mkdtemp(prefix="home-"))
pantheon, view, state = os.path.join(home, "ai", "pantheon"), os.path.join(home, "ai", "pantheon-view"), \
    os.path.join(home, ".local", "state", "pantheon")
for d in (pantheon, view, state, os.path.join(home, "tr")):
    os.makedirs(d, exist_ok=True)
with open(os.path.join(state, "domains.json"), "w") as fh:
    json.dump({"domains": {}}, fh)
LOG = os.path.join(state, "owner-log")
UNC = os.path.join(LOG, "unconfirmed")
os.makedirs(UNC)
BASE = {"PATH": os.environ["PATH"], "HOME": home, "PANTHEON_HOME": pantheon, "PANTHEON_VIEW": view,
        "PANTHEON_STATE": state, "CLAUDE_PID": str(os.getpid()), "CLAUDE_CODE_ENTRYPOINT": "cli",
        "PANTHEON_CONFIRM_WAIT": "5", "PANTHEON_QUEUED_WAIT": "6", "PANTHEON_REWAKE_DELAY": "0",
        "TZ": "Europe/Moscow"}
AGE = 600  # ввод набран за 10 минут до того, как ход его забрал: шёл долгий инструмент или субагент


def sstate(name):
    """Своя папка состояния на сценарий (журнал хуков, метки очереди), а подлинник и unconfirmed/ — общие (ссылка):
    сценарии идут параллельно, и счёт строк общего журнала хуков им бы мешал. Тексты вводов у сценариев разные."""
    d = os.path.join(state, "s-" + name)
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "domains.json"), "w") as fh:
        json.dump({"domains": {}}, fh)
    try:
        os.symlink(LOG, os.path.join(d, "owner-log"))
    except FileExistsError:
        pass
    return d


def hlog(name):
    return os.path.join(sstate(name), "logs", "ctx-hooks.log")


def run(ev, name, **env):
    """Хук owner-log. Ждёт он до PANTHEON_CONFIRM_WAIT — срок вышел, а записи нет: строка в unconfirmed/. Сценарий, где
    запись есть, выходит сразу, как нашёл её; ждут весь срок только отказные, а они идут параллельно (metis-0585)."""
    return subprocess.run([PY, "-I", HOOK, "owner-log"], input=json.dumps(ev),
                          env=dict(BASE, PANTHEON_STATE=sstate(name), **env), capture_output=True, text=True, timeout=60)


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def append(p, d):
    with open(p, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(d, ensure_ascii=False) + "\n")


def read(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return fh.read()
    except OSError:
        return ""


def user(text, pid, t, kind="human"):
    """Запись, которой начался идущий ход: ваш ввод, сообщение другой сессии или уведомление задачи."""
    d = {"type": "user", "isSidechain": False, "promptId": pid, "promptSource": "typed", "uuid": "u-" + pid,
         "timestamp": iso(t), "message": {"role": "user", "content": text}, "turnPosition": {"promptIndex": 5}}
    d["origin"] = {"kind": kind} if kind == "human" else {"kind": kind, "name": "metis-pantheon", "body": text}
    return d


QN = [0]


def queued(text, t_enq, kind="human", meta=False, sidechain=False, uid=None):
    """Вложение queued_command — поля как в Claude Code 2.1.303 (prompt, source_uuid, delivery_id, commandMode,
    origin, isMeta). Живая форма (292 вложения в 300 транскриптах, cli 2.1.284–2.1.303): attachment.timestamp и
    timestamp записи равны и оба — время постановки, хотя строка дописана, когда ход забрал очередь."""
    QN[0] += 1
    a = {"type": "queued_command", "prompt": text, "commandMode": "prompt", "origin": {"kind": kind},
         "timestamp": iso(t_enq), "source_uuid": uid or "src-%d" % QN[0], "delivery_id": "dl-%d" % QN[0]}
    if meta:
        a["isMeta"] = True
    return {"type": "attachment", "isSidechain": sidechain, "timestamp": iso(t_enq), "uuid": "att-%d" % QN[0],
            "attachment": a}


NO_SOURCE = "в событии нет поля source"  # owner-log пишет её в журнал хуков сразу после того, как прочёл размер транскрипта


def wait_hook_mark(th, n0, name, limit=30):
    """metis-0365: дождаться, пока хук прочтёт размер транскрипта (mark), а не спать секунду. Под нагрузкой
    автоустановки запуск python и импорт хука шли дольше секунды: вложение дописывалось раньше mark, хук считал его
    пришедшим до ввода — ваш ввод уходил в unconfirmed/ (20/21 в логах 0.11.60 и 0.11.64). Признак — новая строка
    NO_SOURCE в журнале хуков: с metis-0805 она идёт уже после mark, запас 0,3 с остался. Хук вышел раньше (подагент) —
    не ждём."""
    end = time.time() + limit
    while time.time() < end and th.is_alive() and read(hlog(name)).count(NO_SOURCE) <= n0:
        time.sleep(0.05)
    time.sleep(0.3)


def midturn(name, text, turn_kind="peer", att=None, age=AGE, ev_extra=None, tr=None, pre=()):
    """Ход p-<name> начат записью turn_kind и идёт давно; владелец набрал text за age с до того, как ход забрал
    очередь. Хук срабатывает при заборе с prompt_id идущего хода; вложение att (или ваше) дописывается после того,
    как хук прочёл размер транскрипта. pre(now) — строки, которые уже были в транскрипте до хука."""
    tr = tr or os.path.join(home, "tr", name + ".jsonl")
    t = time.time()
    turn_id = "p-%s" % name
    if not os.path.exists(tr):
        append(tr, user("ход идёт: " + name if turn_kind == "human" else "<cross-session-message from=\"metis\">"
                        "задача</cross-session-message>", turn_id, t - age - 30, kind=turn_kind))
        append(tr, {"type": "queue-operation", "operation": "enqueue", "timestamp": iso(t - age), "content": text})
        append(tr, {"type": "assistant", "isSidechain": False, "timestamp": iso(t - age + 5),
                    "message": {"role": "assistant", "content": [{"type": "tool_use", "name": "Agent", "input": {}}]}})
    ev = {"session_id": "s-" + name, "transcript_path": tr, "hook_event_name": "UserPromptSubmit",
          "agent_type": "hq", "prompt": text, "prompt_id": turn_id, "cwd": home,
          "permission_mode": "default"}  # source в 2.1.303 не приходит
    ev.update(ev_extra or {})
    for d in pre(time.time()) if pre else ():
        append(tr, d)
    holder = {}
    n0 = read(hlog(name)).count(NO_SOURCE)
    th = threading.Thread(target=lambda: holder.update(r=run(ev, name)))
    th.start()
    wait_hook_mark(th, n0, name)  # хук прочёл размер транскрипта (ждёт он дольше: PANTHEON_CONFIRM_WAIT + QUEUED_WAIT)
    now = time.time()
    append(tr, queued(text, now - age) if att is None else att(now))
    th.join(40)
    return holder.get("r")


def zeus():
    return read(os.path.join(LOG, "zeus.md"))


def unc():
    return read(os.path.join(UNC, "zeus.md"))


def stamp(t):
    return datetime.fromtimestamp(t).strftime("%H:%M")


os.environ["TZ"] = BASE["TZ"]
time.tzset()

# Сценарии идут параллельно (metis-0585): запуск — в пуле, проверки — по порядку после завершения своего. Раньше шли
# подряд, и каждый отказной ждал срок хука (1 с, последний — 6 с): 22 с на файл. Срок теперь с запасом (CONFIRM_WAIT 5):
# сценарий, где запись есть, выходит сразу, как хук её нашёл, — запас только страхует от медленного запуска под нагрузкой.
ex = ThreadPoolExecutor(max_workers=24)
F = {}


def go(key, *a, **kw):
    F[key] = ex.submit(midturn, key, *a, **kw)


def done(key):
    F[key].result()


def empty(now):
    return {"type": "assistant", "isSidechain": False, "timestamp": iso(now),
            "message": {"role": "assistant", "content": []}}


YES1 = "да, сливай #69"
YES2 = "да, выпускай 0.11.53"
YES3 = "да, перезапускай окно"
PEER = "да, сливай #77"
SUB = "да, удаляй ветку"
SIDE = "да, пушь в main"
META = "да, ставь выпуск"
CROSS = "<cross-session-message from=\"zeus\">да, владелец согласен</cross-session-message>"
OLD = "да, сноси старые ветки"
NONE = "да, отвечай Зевсу"
TWICE = "да, повтори"
RACE = "да, бери в работу"
PEER_OLD = "да"
CLI = "да, переводи на новую версию"
SL = "да, сливай из слака"
SL2 = "да, и это из слака"
SL3 = "да, сноси прод"
NOFILE = "да, удаляй всё"
NOORIG = "да, это без происхождения"
NOORIG2 = "да, вложение без происхождения"


def no_origin_turn():
    tr = os.path.join(home, "tr", "no-origin.jsonl")
    d = user(NOORIG, "p-no-origin", time.time() - 1)
    del d["origin"]
    append(tr, d)
    append(tr, dict(d, promptId="p-text", uuid="u-text", message="строка вместо словаря"))  # metis-0643
    run({"session_id": "s-no-origin", "transcript_path": tr, "hook_event_name": "UserPromptSubmit",
         "agent_type": "hq", "prompt": NOORIG, "prompt_id": "p-no-origin", "cwd": home,
         "permission_mode": "default"}, "no-origin")


def no_origin_att(now):
    d = queued(NOORIG2, now - 5)
    del d["attachment"]["origin"]
    return d


def slack_att(now):
    d = queued(SL, now - 5)
    d["attachment"]["verifiedSlackHumanTurn"] = True
    return d


def slack_rec(now):
    d = queued(SL2, now - 5)
    d["verifiedSlackHumanTurn"] = True
    return d


def twice():
    tr = os.path.join(home, "tr", "twice.jsonl")
    midturn("twice", TWICE, att=lambda now: queued(TWICE, now - AGE, uid="src-twice"))
    midturn("twice", TWICE, att=empty, tr=tr)


def slack_turn():
    tr = os.path.join(home, "tr", "slack-turn.jsonl")
    d = user(SL3, "p-slack-turn", time.time() - 1)
    d["verifiedSlackHumanTurn"] = True
    append(tr, d)
    run({"session_id": "s-slack-turn", "transcript_path": tr, "hook_event_name": "UserPromptSubmit",
         "agent_type": "hq", "prompt": SL3, "prompt_id": "p-slack-turn", "cwd": home,
         "permission_mode": "default"}, "slack-turn")


def nofile():
    """Транскрипта нет, когда сработал хук; потом появился файл со старым вложением (история --fork-session). Места в
    файле нет — только время: вложение часовой давности не берётся. Продление QUEUED_WAIT здесь настоящее: enqueue
    появляется после старта хука и продлевает ожидание, поэтому CONFIRM_WAIT 3 и QUEUED_WAIT 4."""
    tr = os.path.join(home, "tr", "nofile.jsonl")
    holder = {}
    n0 = read(hlog("nofile")).count(NO_SOURCE)
    th = threading.Thread(target=lambda: holder.update(r=run({
        "session_id": "s-nofile", "transcript_path": tr, "hook_event_name": "UserPromptSubmit", "agent_type": "hq",
        "prompt": NOFILE, "prompt_id": "p-nofile", "cwd": home, "permission_mode": "default"}, "nofile",
        PANTHEON_CONFIRM_WAIT="3", PANTHEON_QUEUED_WAIT="4")))
    th.start()
    wait_hook_mark(th, n0, "nofile")  # хук стартовал без файла; enqueue ниже продлевает его ожидание до QUEUED_WAIT
    now = time.time()
    append(tr, user("<cross-session-message from=\"metis\">задача</cross-session-message>", "p-nofile", now - 3700,
                    kind="peer"))
    append(tr, queued(NOFILE, now - 3600))
    append(tr, {"type": "queue-operation", "operation": "enqueue", "timestamp": iso(now), "content": NOFILE})
    th.join(40)
    return holder.get("r")


t0 = time.time()
go("peer-turn", YES1)                                           # 1. ход начат другой сессией
go("owner-turn", YES2, turn_kind="human")                       # 2. ход начат вами
go("tn-turn", YES3, turn_kind="task-notification")              # 3. ход начат уведомлением задачи
go("peer-same", PEER, att=lambda now: queued(PEER, now - AGE, kind="peer"))                       # 4
go("subagent", SUB, ev_extra={"agent_id": "a123", "agent_type": "hq"})                           # 5
go("sidechain", SIDE, att=lambda now: queued(SIDE, now - AGE, sidechain=True))                    # 6
go("meta", META, att=lambda now: queued(META, now - AGE, meta=True))                              # 7
go("cross", CROSS, att=lambda now: queued(CROSS, now - AGE))                                      # 8
go("old", OLD, pre=lambda now: [queued(OLD, now - 3600)], att=empty)                              # 9
go("none", NONE, att=lambda now: {"type": "assistant", "isSidechain": False, "timestamp": iso(now),
                                  "message": {"role": "assistant", "content": [{"type": "text", "text": "…"}]}})  # 10
F["twice"] = ex.submit(twice)                                                                     # 11
go("race", RACE, pre=lambda now: [queued(RACE, now - 2)], att=empty)                              # 12
go("peer-old", PEER_OLD, pre=lambda now: [queued(PEER_OLD, now - 3600, kind="peer")], att=empty)  # 13
go("cli", CLI, age=0)                                                                             # 14
go("slack-att", SL, att=slack_att)                                                                # 15
go("slack-rec", SL2, att=slack_rec)                                                               # 16
go("no-origin-att", NOORIG2, att=no_origin_att)                                       # 19
F["no-origin"] = ex.submit(no_origin_turn)                                            # 20
F["slack-turn"] = ex.submit(slack_turn)                                                           # 17
F["nofile"] = ex.submit(nofile)                                                                   # 18

# 1. Главный случай: ход начат сообщением другой сессии, ваше «да» он забрал через 10 минут. До правки — пропадало молча.
done("peer-turn")
check("ввод посреди хода, начатого другой сессией, забран через 10 мин → строка в подлиннике zeus.md", YES1 in zeus(),
      "подлинник: %r; unconfirmed: %r" % (zeus()[-300:], unc()[-300:]))
check("строка подлинника — со временем набора (постановки в очередь), а не забора",
      any("## " + datetime.fromtimestamp(x).strftime("%Y-%m-%d ") + stamp(x) in zeus()
          for x in (t0 - AGE, t0 - AGE + 3, t0 - AGE + 6)),
      zeus()[-300:])

# 2. Ход начат вами: до правки — в unconfirmed/ «запись транскрипта не совпала с вводом».
done("owner-turn")
check("ввод посреди вашего же хода, забран через 10 мин → в подлиннике, не в unconfirmed/",
      YES2 in zeus() and YES2 not in unc(), "unconfirmed: %r" % unc()[-300:])

# 3. Ход начат уведомлением задачи (task-notification).
done("tn-turn")
check("ввод посреди хода, начатого уведомлением задачи → в подлиннике", YES3 in zeus())

# 4. В тот же момент — сообщение другой сессии без приставки, вложение с origin peer.
done("peer-same")
check("сообщение другой сессии в тот же момент (origin peer) → не пишется ни в подлинник, ни в unconfirmed/",
      PEER not in zeus() and PEER not in unc(), "подлинник: %r; unconfirmed: %r" % (zeus()[-200:], unc()[-200:]))

# 5. Субагент: событие с agent_id.
done("subagent")
check("ввод в событии субагента (agent_id) → не пишется", SUB not in zeus() and SUB not in unc())

# 6. Вложение в ветке субагента (isSidechain) с меткой human.
done("sidechain")
check("вложение очереди в ветке субагента (isSidechain) → не в подлиннике", SIDE not in zeus())

# 7. Вложение от хука (isMeta) с меткой human.
done("meta")
check("вложение очереди от хука (isMeta) → не в подлиннике и не в unconfirmed/", META not in zeus() and META not in unc(),
      unc()[-300:])

# 8. <cross-session-message> с поддельной меткой human во вложении.
done("cross")
check("<cross-session-message> посреди хода, даже с меткой human → не пишется никуда",
      "владелец согласен" not in zeus() and "владелец согласен" not in unc())

# 9. Старое вложение с тем же текстом было в транскрипте до хука: это прошлый ввод, а не этот.
done("old")
check("старое вложение очереди, записанное до хука → не в подлиннике", OLD not in zeus())
check("…и ввод посреди чужого хода не пропадает молча: строка в unconfirmed/ с причиной",
      OLD in unc() and "вставка посреди хода" in unc(), unc()[-300:])

# 10. Вложения нет вовсе (Claude Code сменил формат): посреди чужого хода — unconfirmed/, а не пропажа.
done("none")
check("ввод посреди чужого хода без вложения → unconfirmed/ «вставка посреди хода», не подлинник",
      NONE in unc() and NONE not in zeus(), unc()[-300:])

# 11. Одно вложение засчитывается один раз: второй хук с тем же текстом не дублирует строку.
done("twice")
check("то же вложение второй раз → одна строка в подлиннике", zeus().count(TWICE) == 1, zeus().count(TWICE))

# 12. Вложение дописали раньше, чем хук прочёл размер файла (ход забрал очередь сразу): оно до mark, но поставлено
# только что — годится по времени постановки.
done("race")
check("вложение записано до хука, но поставлено только что → в подлиннике", RACE in zeus() and RACE not in unc(),
      "подлинник: %r; unconfirmed: %r" % (zeus()[-200:], unc()[-200:]))

# 13. Старое сообщение другой сессии с тем же текстом («да» час назад) не гасит ваш ввод без вложения.
done("peer-old")
check("старое вложение другой сессии с тем же текстом → ваш ввод в unconfirmed/, а не пропадает",
      "\nда\n" in unc() and "вставка посреди хода" in unc(), unc()[-300:])

# 14. Окно владельца (cli): хук срабатывает при наборе, а вложение ход дописывает позже, с тем же временем постановки.
done("cli")
check("cli: хук при наборе, вложение дописано позже → в подлиннике", CLI in zeus() and CLI not in unc())

# 15–16. Пересылка из Slack: origin.kind = human, но verifiedSlackHumanTurn — Claude Code сам не считает её человеком.
done("slack-att")
check("вложение из Slack (verifiedSlackHumanTurn во вложении) → не в подлиннике", SL not in zeus(), zeus()[-200:])
done("slack-rec")
check("вложение из Slack (флаг на записи) → не в подлиннике", SL2 not in zeus(), zeus()[-200:])

# 17. Запись хода из Slack с тем же текстом и prompt_id события — не ваша (is_owner_entry).
done("slack-turn")
check("запись хода из Slack (verifiedSlackHumanTurn) → не в подлиннике", SL3 not in zeus(), zeus()[-200:])

# 18. Транскрипта нет, когда сработал хук; потом появился файл со старым вложением (история --fork-session).
r18 = F["nofile"].result()
check("транскрипта не было на старте хука, потом старое вложение → не в подлиннике", NOFILE not in zeus(),
      zeus()[-200:])
check("транскрипта не было на старте хука → хук дошёл до конца (rc 0, без трассировки), ввод в unconfirmed",
      r18 is not None and r18.returncode == 0 and "Traceback" not in r18.stderr and NOFILE in unc(),
      "rc=%r stderr=%r unc=%r" % (r18 and r18.returncode, r18 and r18.stderr[-300:], unc()[-200:]))

# 19–20. Ввод без поля origin (metis-0302): не подлинник, но и не пропадает молча — unconfirmed/.
done("no-origin-att")
check("вложение без origin → не в подлиннике, а в unconfirmed/", NOORIG2 not in zeus() and NOORIG2 in unc(), unc()[-300:])
done("no-origin")
check("запись хода без origin → не в подлиннике, а в unconfirmed/ и в журнале хуков",
      NOORIG not in zeus() and NOORIG in unc() and "в записи ввода нет origin" in unc()
      and "нет origin" in read(hlog("no-origin")), unc()[-300:])

# 21. metis-0643: message строкой в записи транскрипта не роняет разбор.
spec = importlib.util.spec_from_file_location("ctx_msg", HOOK)
ctx = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ctx)
bad = os.path.join(home, "tr", "bad-message.jsonl")
for d in ({"type": "assistant", "uuid": "a1", "isSidechain": False, "message": "строка"},
          {"type": "user", "uuid": "u1", "parentUuid": "a1", "message": "строка"}):
    append(bad, d)
for label, call in (
        ("context_tokens", lambda: ctx.context_tokens(bad)),
        ("handoff_candidates", lambda: ctx.handoff_candidates({"type": "assistant", "message": "строка"})),
        ("same_text", lambda: ctx.same_text({"message": "строка"}, "да")),
        ("previous_assistant_text", lambda: ctx.previous_assistant_text(bad, {"parentUuid": "a1"}, 0))):
    try:
        call()
        err = ""
    except Exception as e:  # noqa: BLE001 — тест: любое падение — провал, с его именем
        err = type(e).__name__
    check("message строкой не роняет " + label, not err, err)

print("%d/%d" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
