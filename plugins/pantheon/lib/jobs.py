"""Пантеон: запуск задач и служб плановым проходом (pantheon run-job, service-run) и пульт задач (pantheon jobs).

Вынесено из pantheon.py (metis-0586) без изменения поведения. P — модуль pantheon: его ставит загрузчик
pantheon._attach до выполнения этого файла, имена из __all__ становятся именами pantheon.
"""
import contextlib
import os
import signal
import subprocess
import sys
import time

__all__ = [
    "service_run", "run_job", "run_direction_job", "next_run", "jobs_show", "svc_unknown", "svc_forget", "tail_hold",
]

SVC_UNKNOWN_PASSES = 3  # столько проходов подряд без ответа launchctl — тревога
TAIL_HOLD_PASSES = 3  # столько проходов подряд файл хвостов не читается — тревога


def _counts(name):
    """(путь счётчиков проходов, что в файле, годные счётчики): не словарь или не число — пусто, файл перезапишется."""
    p = P.path(name)
    raw = P.read_json(p, {})
    good = {k: v for k, v in raw.items() if isinstance(v, int)} if isinstance(raw, dict) else {}
    return p, raw, good


def tail_hold(failed):
    """failed — что не прочитал проход хвостов; TAIL_HOLD_PASSES проходов подряд — одна тревога на этот набор."""
    p, raw, seen = _counts("tail-hold.json")
    now = {f: min(seen.get(f, 0) + 1, TAIL_HOLD_PASSES) for f in failed}
    if now != raw:
        P.write_json(p, now)
    stuck = [f for f, n in now.items() if n >= TAIL_HOLD_PASSES]
    if not stuck:
        P.clear_once("tail-hold")
        return
    more = f" и ещё {len(stuck) - 5}" if len(stuck) > 5 else ""
    P.alert_once("tail-hold", "\n".join(stuck), f"хвосты: не читается {TAIL_HOLD_PASSES} прохода подряд — "
                 f"{', '.join(stuck[:5])}{more}; тревоги по этому придержаны — проверить права и ссылки",
                 "pantheon-tick")


def svc_unknown(name, state):
    """True — launchctl print не ответил (state == SVC_UNKNOWN): сверка службы пропускается. SVC_UNKNOWN_PASSES раз
    подряд — одна тревога (metis-1463): иначе нужная служба тихо не поднимается, след — только строка stderr."""
    p, raw, seen = _counts("svc-unknown.json")
    unknown = state == P.SVC_UNKNOWN
    n = min(seen.get(name, 0) + 1, SVC_UNKNOWN_PASSES) if unknown else 0
    new = {**seen, name: n} if n or name in seen else seen
    if new != raw:
        P.write_json(p, new)
    if not unknown:
        P.clear_once("svc-unknown-" + name)
        return False
    print(f"pantheon: служба {name}: launchctl print не ответил — сверка пропущена", file=sys.stderr)
    if n >= SVC_UNKNOWN_PASSES:
        P.alert_once("svc-unknown-" + name, "unknown", f"служба {name}: состояние не узнать {n} прохода подряд "
                     "(launchctl print не отвечает) — она может не работать; проверить: launchctl print "
                     f"gui/{os.getuid()}/{P.SVC_PREFIX}{name}", "pantheon-tick",
                     note=f"Служба {name}: состояние не узнать")
    return True


def svc_forget(want):
    """Имена служб расписания (want); счёт «не узнать» выбывших сбрасывается — вернётся служба, считать заново."""
    p, _, seen = _counts("svc-unknown.json")
    kept = {k: v for k, v in seen.items() if k in want}
    if kept != seen:
        P.write_json(p, kept)
        for name in seen.keys() - kept.keys():
            P.clear_once("svc-unknown-" + name)
    return set(want)


def service_run(name):
    """Точка входа службы для launchd: перечитать расписание, проверить и заменить себя командой."""
    try:
        sched = P.load_schedule()
    except (OSError, ValueError) as e:
        print(f"schedule.toml не читается: {e}", file=sys.stderr)
        time.sleep(60)
        return 1
    svc = next((s for s in sched.get("service") or [] if s["name"] == name), None)
    if name == P.HOOKD_SVC:
        # демон хуков guard идёт своим plist (pantheon-hookd), его ставит установщик guard (metis-0845), не service-run
        print(f"служба {name}: её запускает launchd через pantheon-hookd, а не service-run", file=sys.stderr)
        return 2
    ok, why = P.service_wanted(svc, sched) if svc else (False, "нет в schedule.toml")
    if not ok:
        print(f"{P.stamp()} служба {name} не идёт: {why}", file=sys.stderr)
        time.sleep(60)  # KeepAlive перезапустит; тик снимет задачу launchd за минуту
        return 0
    argv = P.parse_service_command(svc.get("command"))
    print(f"{P.stamp()} служба {name}: {' '.join(argv)}", file=sys.stderr, flush=True)
    env = P.run_env()
    if P.svc_socket(svc) is not None:
        # служба по требованию: сокет ждёт у launchd (запись Listeners в plist), простой — до выхода
        env["PANTHEON_SVC_SOCKET"] = "Listeners"
        env["PANTHEON_SVC_IDLE"] = str(int(P.svc_idle(svc)))
    os.chdir(P.HOME)
    os.execve(argv[0], argv, env)


def run_job(name):
    sched = P.load_schedule()
    job = next((j for j in sched.get("job") or [] if j["name"] == name), None)
    if not job:
        return 2
    if P.direction_job(job) is not None:
        return run_direction_job(name, job)
    argv = P.parse_command(job.get("command"))
    if argv is None:
        return 2
    heavy = job.get("class") == "heavy"
    with P.lock("job-" + name, block=False) as got:
        if not got:
            return 0
        # задача на Claude — только в песочнице своего окна (P0-3): окна нет — не запускать, а не запускать без неё.
        # Запуск считается сбоем: срок задачи сдвигается, тяжёлые задачи за ней не ждут каждый тик
        bad = P.job_window_problem(argv)
        if bad:
            P.alert_once("job-window-" + name, bad, f"задача {name} не идёт: {bad}. Окна задач собирает `pantheon domains "
                       "build`", "pantheon-tick",
                       note=f"Задача {name} не идёт: нет окна песочницы")
            st = P.job_state(name)
            st.update(last_start=P.now(), last_end=P.now(), last_rc=P.ALERTED, fails=int(st.get("fails") or 0) + 1)
            st.pop("waiting", None)
            P.save_job_state(name, st)
            return P.ALERTED
        P.clear_once("job-window-" + name)
        if P.job_cap_hold(name, argv, P.job_state(name), P.now()):  # и прямой run-job: тик проверял до запуска процесса
            return 0
        with (P.lock("heavy-run", block=False) if heavy else contextlib.nullcontext(True)) as hgot:
            if not hgot:
                return 0
            fp0 = P.tick_fingerprint(job)  # до прогона: что изменилось за время работы, поймает следующий тик
            st = P.job_state(name)
            st.update(last_start=P.now())
            P.save_job_state(name, st)
            os.makedirs(P.path("logs"), exist_ok=True)
            log = P.path("logs", name + ".log")
            started = time.time()
            started_at = P.now()
            timeout = max(float(job.get("timeout", 600)), TIMEOUT_FLOOR.get(name, 0))
            # Своя группа процессов: по таймауту гасится вся задача, а не только первый процесс.
            proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    text=True, env=P.claude_env() if os.path.basename(argv[0]) == "claude" else P.run_env(), cwd=P.HOME,
                                    start_new_session=True)
            try:
                out, _ = proc.communicate(timeout=timeout)
                rc = proc.returncode
            except subprocess.TimeoutExpired:
                for sig in (signal.SIGTERM, signal.SIGKILL):
                    with contextlib.suppress(ProcessLookupError):
                        os.killpg(proc.pid, sig)
                    try:
                        out, _ = proc.communicate(timeout=5)
                        break
                    except subprocess.TimeoutExpired:
                        out = ""
                rc, out = 124, f"таймаут {int(timeout)} с, группа процессов остановлена\n{out or ''}"
            with open(log, "a", encoding="utf-8") as fh:
                fh.write(f"--- {P.stamp()} rc={rc} {time.time() - started:.1f} с\n{(out or '')[-4000:]}")
            P.trim_log(log)
            st = P.job_state(name)
            st.update(last_end=P.now(), last_rc=rc)
            st.pop("running", None)
            if rc == 0 and fp0:
                st.update(skip_fp=fp0, skip_at=started_at)
            else:
                st.pop("skip_fp", None)
                st.pop("skip_at", None)
            if rc == P.TEMPFAIL:
                st["waiting"] = tempfail_reason(out)
                alarm = False
            else:
                alarm = settle(name, rc, st, log)  # до записи состояния: помечает одиночный таймаут
            P.save_job_state(name, st)
            if heavy:
                P.write_json(P.path("heavy.json"), {"last_end": P.now()})
            if alarm:
                tail = (out or "").strip().splitlines()[-1:] or [""]
                route = P.alert(f"задача {name} упала (код {rc}, подряд {st['fails']}): {tail[0][:200]} — журнал "
                                f"{log.replace(P.HOME, '~')}", "pantheon-tick")
                if job.get("notify", True) and route != "journal":  # первый сбой — журнал (план трения 1.6)
                    P.notify_soon("job-" + name, f"Задача {name} упала (код {rc})")
            return rc


def run_direction_job(name, job):
    """metis-0886: задача направления — не процесс `claude -p`, а разовый запуск окна координатора (STATE/oneshot.json,
    lib/night.py), как заявка Зевса на `pantheon start`: окно поднимает дежурный своим проходом (oneshots в watch.py) —
    тем же start, с теми же шлюзами недели и занятости, папкой из реестра и окном прав направления. Направления нет в
    реестре (domains.json), нет папки или координатора — запуск не ставится: одна тревога, код ALERTED, срок сдвигается."""
    _, text, _ = P.direction_job(job)
    with P.lock("job-" + name, block=False) as got:
        if not got:
            return 0
        t = P.now()
        st = P.job_state(name)
        bad = P.direction_job_problem(job)
        if bad:
            P.alert_once("job-dir-" + name, bad, f"задача {name} не идёт: окно направления не поднять — {bad}",
                         "pantheon-tick", note=f"Задача {name} не идёт: окно направления не поднять")
            st.update(last_start=t, last_end=t, last_rc=P.ALERTED, fails=int(st.get("fails") or 0) + 1)
            st.pop("waiting", None)
            P.save_job_state(name, st)
            return P.ALERTED
        P.clear_once("job-dir-" + name)
        d = job["direction"]
        oid = P.night_mod().oneshot_add(d, t, text, "job", t=t, job=name)
        os.makedirs(P.path("logs"), exist_ok=True)
        log = P.path("logs", name + ".log")
        with open(log, "a", encoding="utf-8") as fh:
            fh.write(f"--- {P.stamp()} rc=0 окно {d}: разовый запуск {oid}\n")
        P.trim_log(log)
        st.update(last_start=t, last_end=t, last_rc=0, fails=0)
        st.pop("waiting", None)
        st.pop("running", None)
        P.save_job_state(name, st)
        P.alert(f"задача {name}: окно {d} — разовый запуск {oid} (поднимет дежурный)", "pantheon-tick")
        return 0


# metis-1384: проход check обычно 2–15 с (logs/check.log), но под нагрузкой Mac (heavy-очередь, свопинг) доходил до
# 52–60 с и обрывался по timeout = 60 из schedule.toml (код 124, тревога). Читает он много (задачи, inbox, журналы), а не
# зависает, поэтому срок поднят полом здесь: schedule.toml лежит у владельца, а пол действует при любом его значении.
TIMEOUT_FLOOR = {"check": 180}
# metis-1025: эти задачи идут каждые 1–10 мин и под нагрузкой Mac изредка не укладываются в срок. Замер metis-1537:
# одиночных серий у view 104 из 150, у commit 64 из 102, строк за 24–27.12 — 62. Одиночный таймаут — только в журнале
# задачи и суммой за сутки в pantheon jobs; пятый подряд таймаут и любой другой код (и сразу после одиночного) — тревога.
LOAD_JOBS = frozenset({"view", "commit", "domains", "check", "agents", "autoclose-fetch"})


def lone_timeout(name, rc, fails):
    return rc == 124 and fails == 1 and name in LOAD_JOBS


BOARD_CUTS = 20  # столько проходов доски подряд кончились по бюджету — одна тревога


def board_cuts(name, st, cut, log):
    """Счёт проходов подряд, оборванных бюджетом: сбоем они не считаются, но и доходить до конца проход должен."""
    st["cuts"] = int(st.get("cuts") or 0) + 1 if cut else 0
    if st["cuts"] == BOARD_CUTS:
        P.alert(f"задача {name}: бюджет времени кончился {BOARD_CUTS} раз подряд — проход не доходит до конца; журнал "
                f"{log.replace(P.HOME, '~')}", "pantheon-tick")


def settle(name, rc, st, log):
    """Учесть прогон с итогом (не TEMPFAIL) в состоянии st; True — слать «задача упала»."""
    st.pop("waiting", None)
    cut = name == "board" and rc == P.BUDGET_CUT  # 77 — «бюджет кончился» только у доски (metis-1014)
    st["fails"] = 0 if rc == 0 or cut else int(st.get("fails") or 0) + 1
    if name == "board":
        board_cuts(name, st, cut, log)
    else:
        st.pop("cuts", None)  # бюджет времени есть только у доски; прежний код писал всем «cuts: 0» (metis-1629)
    return fail_alarm(name, rc, st)


def lone_recent(st):
    """Одиночные таймауты задачи за последние сутки (времена)."""
    return [t for t in st.get("lone_at") or [] if P.now() - t < 86400]


def lone_summary(jobs):
    """Строка шапки pantheon jobs: одиночные таймауты за сутки суммой; нет ни одного — пусто."""
    n = {j["name"]: len(lone_recent(P.job_state(j["name"]))) for j in jobs}
    each = ", ".join(f"{k} {v}" for k, v in n.items() if v)
    return f"\nодиночные таймауты за сутки: {sum(n.values())} ({each})" if each else ""


def fail_alarm(name, rc, st):
    """Слать ли «задача упала» после прогона с кодом rc; st уже со счётчиком fails. Одиночный таймаут задачи из
    LOAD_JOBS молчит и помечается (quiet_timeout): следующий сбой с другим кодом — строка сразу (metis-1537)."""
    if rc == P.ALERTED or not st["fails"]:
        return False
    if lone_timeout(name, rc, st["fails"]):
        st["quiet_timeout"] = True
        st["lone_at"] = lone_recent(st) + [P.now()]
        return False
    alarm = st["fails"] in (1, 5, 20) or (rc != 124 and bool(st.get("quiet_timeout")))
    if alarm:
        st.pop("quiet_timeout", None)
    return alarm


TEMPFAIL_DEFAULT = "нет сети или GitHub недоступен"


def tempfail_reason(out):
    """Код 75 (TEMPFAIL) — почему задача ждёт: последняя непустая строка её вывода (metis-1180: у дежурного 75 — и
    «claude agents не ответил», а не только сеть); вывода нет — прежняя причина, сеть или GitHub."""
    lines = [x.strip() for x in (out or "").splitlines() if x.strip()]
    return lines[-1][:200] if lines else TEMPFAIL_DEFAULT


def next_run(job, st, t):
    if job.get("enabled") is False or st.get("disabled") or st.get("paused"):
        return "—"
    held = P.lock_held("job-" + job["name"])  # metis-0266: показ замок не пишет (в песочнице окна STATE/locks только читается)
    if held:
        return "идёт"
    if held is None:
        return "не знаю (блокировка не читается)"
    if st.get("waiting"):
        return "ждёт условий"
    if st.get("last_start") is None:
        return "на ближайшем плановом проходе"
    if job.get("every", "tick") == "tick":
        return "каждый плановый проход"
    left = st["last_start"] + P.every_sec(job) - t
    if left <= 60:
        return "на ближайшем плановом проходе"
    return f"через {int(left // 60)} мин" if left < 5400 else P.stamp(st["last_start"] + P.every_sec(job))


def jobs_show():
    lt = None
    with contextlib.suppress(OSError, ValueError):
        lt = float(open(P.path("last-tick")).read())
    tick_line = f"плановый проход: {P.ago(lt)}" if lt else "плановый проход: ещё не шёл (pantheon install)"
    if not os.path.exists(P.PLIST) and P.old_plists(P.OLD_TICK_GLOB):
        tick_line += " — старая метка launchd: выполните `pantheon install`"
    if lt and P.now() - lt > 180:
        tick_line += " — ПЛАНИРОВЩИК СТОИТ"
    if os.path.exists(P.path("paused")):
        tick_line += " · весь планировщик на паузе (pantheon jobs resume --all)"
    sched = P.load_schedule()
    print(f"{tick_line} · этот Mac: {P.host()} · главный: {sched.get('primary_host') or '—'}"
          f"{lone_summary(sched.get('job') or [])}\n")
    rows = [("задача", "класс", "где", "как часто", "последний запуск", "дальше", "состояние")]
    t = P.now()
    for job in sched.get("job") or []:
        st = P.job_state(job["name"])
        every = "каждый плановый проход" if job.get("every", "tick") == "tick" else f"{job['every']} мин"
        held = False
        if job.get("enabled") is False or st.get("disabled"):
            state = "выключена"
        elif st.get("paused"):
            state = f"пауза{': ' + st['paused_reason'] if st.get('paused_reason') else ''}"
        elif (held := P.lock_held("job-" + job["name"])):
            state = "идёт"
        elif P.direction_job(job) is not None and P.direction_job_problem(job):
            state = f"окно направления не поднять: {P.direction_job_problem(job)} — пропускается"
        elif P.direction_job(job) is None and P.parse_command(job.get("command")) is None:
            state = "команда не разрешена — пропускается"
        elif P.job_window_problem(P.parse_command(job.get("command"))):
            state = f"не идёт: {P.job_window_problem(P.parse_command(job.get('command')))} (pantheon domains build)"
        elif st.get("waiting"):
            state = f"ждёт: {st['waiting']}"
        elif st.get("last_rc") not in (None, 0):
            state = f"упала, код {st['last_rc']}"
        else:
            state = "ок"
        if held is None:  # metis-0266: замок не прочитан — «идёт» или нет, не знаем; остальное состояние выше верно
            state += " · идёт ли сейчас — не знаю (блокировка не читается)"
        if st.get("lease_until"):
            state += f" · аренда до {P.stamp(st['lease_until'])[:10]}"
        last = P.ago(st.get("last_start")) if st.get("last_start") else "—"
        rows.append((job["name"], job.get("class", "light"), job.get("hosts", "all"), every, last,
                     next_run(job, st, t), state))
    widths = [max(len(r[i]) for r in rows) for i in range(6)]
    for r in rows:
        print("  ".join(c.ljust(w) for c, w in zip(r[:6], widths)) + "  " + r[6])
    if sched.get("service"):
        print()
        rows = [("служба", "где", "состояние", "что")]
        for svc in sched["service"]:
            ok, why = P.service_wanted(svc, sched)
            pid = P.svc_running(svc["name"])
            if pid == P.SVC_UNKNOWN:
                # metis-1452: launchctl print не ответил (в окне роли — песочница), а не «не найдена» — не врать
                state = "состояние не узнать: launchctl print не ответил (в окне роли — песочница; смотрите вне окна)"
                if not ok:
                    state = f"{why}; {state}"
                pid = None
            elif ok and svc["name"] == P.HOOKD_SVC:  # сокет и простой — у демона guard, не в schedule.toml
                where = os.path.join(P.HOOKD_DIR, "hookd.sock").replace(P.HOME, "~")
                state = (f"идёт по запросу, pid {pid}" if pid else f"по требованию: ждёт запроса на {where}"
                         if pid == 0 else "не загружена — плановый проход поставит установщиком guard")
            elif ok and P.svc_persistent(svc):
                where = f"127.0.0.1:{P.svc_socket(svc)}"
                state = (f"идёт постоянно, pid {pid}; сокет {where}" if pid
                         else "загружена, процесса нет — launchd перезапускает, плановый проход сделает kickstart" if pid == 0
                         else "не загружена — плановый проход поднимет")
            elif ok and P.svc_on_demand(svc):
                where = f"127.0.0.1:{P.svc_socket(svc)}"
                state = (f"идёт по запросу, pid {pid}; выйдет после простоя {int(P.svc_idle(svc) // 60)} мин" if pid
                         else f"по требованию: ждёт запроса на {where}" if pid == 0
                         else "не загружена — плановый проход поднимет")
            else:
                state = (f"идёт, pid {pid}" if pid else "не идёт — плановый проход поднимет") if ok else why
            if not ok and pid:
                state += f" (ещё идёт, pid {pid}: плановый проход снимет)"
            rows.append((svc["name"], svc.get("hosts", "all"), state, str(svc.get("description", ""))[:70]))
        widths = [max(len(r[i]) for r in rows) for i in range(3)]
        for r in rows:
            print("  ".join(c.ljust(w) for c, w in zip(r[:3], widths)) + "  " + r[3])
