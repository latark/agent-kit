"""Карта тестов не устаревает на main (metis-0842 п.2, metis-0692 п.1; решение владельца 08.11, вариант В): плановый
проход сам пересобирает affected-map.json частями (`affected-map.py --update`) и пушит отдельный коммит «карта: …» в
main — так же, как release_tick пушит выпуск.

Тик основного Mac зовёт tick(t). Проверка — не чаще раза в CHECK_EVERY (10 мин); load выше порога (outside.load_state,
metis-0901) — пропуск без проверки, повтор на следующем тике. Репозиторий — agent-kit из [merge_repos]. Код
affected-map.py исполняется только из своей копии на свежем origin/main (STATE/map/<имя>, класс metis-0902), готовится
тем же release_tick.prepare; рабочие копии владельца и ролей проход не трогает.

Условия запуска (все):
1. Выпуск не ждёт: после последнего коммита «выпуск: …» на первой родительской линии нет слияний. Слияние и выпуск
   идут первыми, карта — после них и строится по дереву с новой версией. Слияние может прийти и во время сборки —
   тогда готовая карта ложится поверх него (ниже).
2. После последнего слияния карты ещё не было: идём по первой родительской линии от head, коммиты «выпуск: …» и «карта: …»
   не считаются; слияние раньше коммита, на котором собрана последняя карта (<sha7> в её теме), — нужна, даже если сама
   «карта» лежит поверх слияния: она его не видела (metis-1541). Дошли до <sha7> без слияний — уже была. Это обрывает
   цикл: коммит карты меняет plugins/pantheon, release.py поднимает версию (plugin.json сдвигает sums), и без этого
   правила каждый выпуск звал бы новую карту, а каждая карта — новый выпуск.
3. `affected-map.py --check` на этой копии: код 1 — устарела; 0 — свежая, ничего; другой код — сбой, тревога.
Тогда в фоне (своя группа процессов; тик не ждёт — сборка идёт десятки минут) идёт работник: `heavy python3 -I
affected-map.py --update <папки плагинов>` с таймаутом UPDATE_TIMEOUT, затем проверка, что изменилась одна карта,
коммит «карта: affected-map на <sha7>» от pantheon-tick и обычный `git push origin HEAD:main`. main ушёл вперёд
(push отклонён) — не сбой: коммит карты перекладывается поверх нового main, до PUSH_RETRIES раз, а после выпуска
пришедшего слияния карта собирается снова (условие 2); не лёг — следующая проверка начнёт заново. Итог работника — STATE/map-tick.json (result), тик
пишет его строкой `map-tick:` в logs/tick.log; сбой — тревога alert_once без critical, удача её снимает.
Упавший при сборке файл (поле broken карты) карту не держит (metis-1169, решение 27.11): его связей в карте нет, а
run-tests.py --affected гоняет его при любой правке (always = broken | readers). Раньше такая карта в main не шла, и пять
файлов, падавших при сборке, держали её старой с 13.11 — affected в CI гонял почти всё. Теперь карта коммитится, а
упавшие файлы (кроме BROKEN_OK) называются в итоге; хвост вывода каждого (строки «     | …» под его FAIL в выводе
--update, до TAIL_LINES) — в STATE/map-tick.json, ключ broken_tails {sha, files: {файл: [строки]}}, для разбора причины.
Push в main этим процессом идёт вне окон ролей: хук push защиты (guard) на него не действует; ветка main должна
принимать push от входа gh владельца так же, как для release.py --push.
PANTHEON_DRYRUN=1 (тесты тика) — ничего не делает.
"""
import json
import os
import re
import signal
import subprocess
import sys
import time

P = None  # модуль pantheon (lib/pantheon.py) — ставит set_core()

CHECK_EVERY = 10 * 60
RELEASE_PREFIX = "выпуск: "
MAP_RE = re.compile(r"карта: affected-map на [0-9a-f]{7}")  # тема коммита карты; тема squash-слияния PR («карта: … (#N)») не она
MAP_AUTHOR = "pantheon-tick"  # и автор: узнаём коммит карты по обоим признакам
MAP_SCRIPT = os.path.join("plugins", "pantheon", "scripts", "affected-map.py")
MAP_REL = "plugins/pantheon/scripts/affected-map.json"
BROKEN_OK = frozenset({"pantheon/test_run_tests.py"})  # его красит сама прошлая карта (см. test_run_tests.py) — в итоге не называется
TAIL_LINES = 40  # строк хвоста на упавший при сборке файл в broken_tails
PLUGIN_DIRS = ("plugins/guard", "plugins/pantheon", "plugins/project-tools")
REPO_NAME = "agent-kit"   # имя репозитория каталога; владелец — из known_marketplaces этой установки (metis-1389)
LOG_DEPTH = 200
CHECK_TIMEOUT = 300
UPDATE_TIMEOUT = 3 * 3600
PUSH_RETRIES = 3  # сколько раз переложить готовую карту на ушедший вперёд main
PUSH_BEHIND = re.compile(r"\[rejected\]|non-fast-forward|fetch first")  # «[remote rejected]» — отказ, а не отставание
PUSH_TIMEOUT = 120
DIED_GRACE = 120     # с: «running» без живого процесса дольше этого — работник погиб
ALERT_KEY = "map-tick"
NOCAT_KEY = "map-tick-nocatalog"
WHO = "pantheon-tick"
TERM_GRACE = 10      # с между TERM и KILL группе процессов работника (как у review test)


def set_core(mod):
    global P
    P = mod


def state_file():
    return P.path("map-tick.json")


def repos():
    own = P.catalog_repo()   # owner/repo установки; нет источника — не засчитываем ничего
    if not own or own.rsplit("/", 1)[-1] != REPO_NAME:
        return []
    return sorted(r for r in P.merge_mod().allowed_repos() if r == own)


def load_state():
    """(load, порог) — то же, что у ожидания полного набора (outside.load_state, metis-0901)."""
    return P.outside_mod().load_state()


def heavy_prefix():
    return [P.outside_mod().heavy_bin()]


def is_map(author, subject):
    return author == MAP_AUTHOR and MAP_RE.fullmatch(subject) is not None


def history_need(rows):
    """rows — [(sha, автор, тема)] первой родительской линии от head → (нужна ли карта, почему). Условия 1 и 2."""
    rel = next((i for i, (_, _a, s) in enumerate(rows) if s.startswith(RELEASE_PREFIX)), None)
    if rel is None:
        return False, f"коммита «{RELEASE_PREFIX}…» нет в {LOG_DEPTH} последних"
    if any(not is_map(a, s) for _, a, s in rows[:rel]):
        return False, "слияние ждёт выпуска"
    base = None  # <sha7> последней карты: дерево, на котором она собрана
    for sha, a, s in rows:
        if base and sha.startswith(base):
            return False, "после последнего слияния карта уже обновлялась"
        if is_map(a, s):
            base = base or s.rsplit(" ", 1)[-1]
        elif not s.startswith(RELEASE_PREFIX):
            return True, ("слияние пришло, пока собиралась последняя карта" if base
                          else "после последней карты были слияния")
    if base:
        return False, "после последнего слияния карта уже обновлялась"
    return True, f"карты в {LOG_DEPTH} последних нет"


def first_parent_rows(RT, copy, sha):
    code, out = RT.git(copy, "log", "--first-parent", f"-n{LOG_DEPTH}", "--format=%H%x09%an%x09%s", sha)
    if code != 0:
        return None, f"git log: {out[-200:]}"
    rows = [tuple((ln.split("\t", 2) + ["", ""])[:3]) for ln in out.splitlines()]
    return rows, None


def map_stale(RT, copy):
    """Условие 3 → (True/False, текст) или (None, причина сбоя)."""
    try:
        r = subprocess.run([sys.executable, "-I", os.path.join(copy, MAP_SCRIPT), "--check", *PLUGIN_DIRS], cwd=copy,
                           capture_output=True, text=True, timeout=CHECK_TIMEOUT, env=RT._env(),
                           stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError) as e:
        return None, f"affected-map --check не запустился: {type(e).__name__}"
    lines = [ln for ln in (r.stdout + "\n" + r.stderr).splitlines() if ln.strip()]
    last = (lines[-1].strip() if lines else "")[:200]
    if r.returncode in (0, 1):
        return r.returncode == 1, last
    return None, f"affected-map --check код {r.returncode}: {last}"


# --- работник (отдельный процесс) --------------------------------------------------------------------------------

def _patch_state(path, fn):
    try:
        with open(path, encoding="utf-8") as fh:
            st = json.load(fh)
    except (OSError, ValueError):
        st = {}
    fn(st)
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(st, fh, ensure_ascii=False)
    os.replace(tmp, path)


def _run(argv, cwd, env, timeout, keep=1):
    """→ (код, последняя строка вывода); не запустился или таймаут — (None, причина). Группа процессов гасится целиком."""
    return _run_out(argv, cwd, env, timeout, keep)[:2]


def _run_out(argv, cwd, env, timeout, keep=1):
    """Как _run, третьим — весь вывод (пустой, если не запустился или таймаут)."""
    try:
        proc = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, start_new_session=True)
    except OSError as e:
        return None, f"не запустился: {type(e).__name__}", ""
    try:
        out, _ = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        _stop_group(proc)
        return None, f"дольше {int(timeout)} с — остановлено", ""
    out = out or ""
    lines = [ln for ln in out.splitlines() if ln.strip()]
    return proc.returncode, " | ".join(ln.strip() for ln in lines[-keep:])[:400], out


def broken_tails(out, labels, limit=TAIL_LINES):
    """Вывод affected-map --update → {файл: последние limit строк «     | …» под его строкой FAIL} для файлов labels."""
    want, tails, cur = set(labels), {}, None
    for ln in out.splitlines():
        if ln.startswith("FAIL "):
            label = ln[5:].split(" · ", 1)[0].strip()
            cur = label if label in want else None
            if cur is not None:
                tails[cur] = []
        elif cur is not None and ln.startswith("     | "):
            tails[cur].append(ln[7:])
        else:
            cur = None
    return {lb: tails.get(lb, [])[-limit:] for lb in sorted(want)}


def _stop_group(proc):
    """TERM группе процессов, TERM_GRACE с на выход (heavy и run-tests гасят дерево сами), затем KILL."""
    for sig, wait in ((signal.SIGTERM, TERM_GRACE), (signal.SIGKILL, None)):
        try:
            os.killpg(proc.pid, sig)
        except OSError:
            pass
        try:
            proc.communicate(timeout=wait)
            return
        except subprocess.TimeoutExpired:
            continue


def _git(copy, env, *args, keep=1):
    return _run(["git", "-C", copy, *args], copy, env, PUSH_TIMEOUT, keep)


def _only_map_changed(copy, env):
    try:
        r = subprocess.run(["git", "-C", copy, "-c", "core.quotepath=off", "status", "--porcelain",
                            "--untracked-files=all"], capture_output=True, text=True, timeout=60, env=env)
    except (OSError, subprocess.SubprocessError):
        return False, "git status не выполнился"
    rows = [ln[3:] for ln in r.stdout.splitlines() if ln.strip()]
    if not rows:
        return False, "карта не изменилась"
    if rows != [MAP_REL]:
        return False, "--update тронул не только карту: " + ", ".join(rows[:5])
    return True, None


def _broken_left(copy):
    """Упавшие при сборке файлы тестов собранной карты (без BROKEN_OK) → (список, None) или (None, причина)."""
    try:
        with open(os.path.join(copy, MAP_REL), encoding="utf-8") as fh:
            raw = json.load(fh).get("broken") or []
    except (OSError, ValueError, AttributeError):
        return None, "собранная карта не читается как JSON"
    if not isinstance(raw, list):
        return None, "в собранной карте broken — не список"
    return sorted(str(b) for b in raw if b not in BROKEN_OK), None


def _onto_main(copy, env, sha):
    """Коммит карты — поверх нового main: сборка идёт около получаса, и main за это время уходит вперёд (metis-1541).
    Пришедших слияний карта не знает, как и после обычного слияния поверх неё: раннер сам считает устаревшими только
    изменённые файлы тестов, остальное закрывает пересборка — её по <sha7> из темы зовёт history_need. Карту в main поменял кто-то ещё или git отказал — False, остаётся прежний повтор сборки."""
    if _git(copy, env, "fetch", "-q", "origin", "main")[0] != 0:
        return False
    if _git(copy, env, "diff", "--quiet", sha, "FETCH_HEAD", "--", MAP_REL)[0] != 0:
        return False
    mine = _git(copy, env, "rev-parse", "HEAD")
    return (mine[0] == 0 and _git(copy, env, "checkout", "-q", "--detach", "FETCH_HEAD")[0] == 0
            and _git(copy, env, "-c", "user.name=pantheon-tick", "-c", "user.email=pantheon-tick@localhost",
                     "cherry-pick", mine[1])[0] == 0)


def publish(job, env, left=None):
    """Проверка, коммит и push → (итог строкой, ok: True | False | None — push отклонён). left — список: в него
    кладутся упавшие при сборке файлы (без BROKEN_OK); карту они не держат (metis-1169)."""
    copy, sha = job["copy"], job["sha"]
    ok, why = _only_map_changed(copy, env)
    if not ok:
        return why, False
    got, why = _broken_left(copy)
    if got is None:
        return why, False
    if left is not None:
        left.extend(got)
    for args in (("add", "--", MAP_REL),
                 ("-c", "user.name=pantheon-tick", "-c", "user.email=pantheon-tick@localhost", "commit", "-q", "-m",
                  f"карта: affected-map на {sha[:7]}")):
        code, last = _git(copy, env, *args)
        if code != 0:
            return f"git {args[0] if args[0] != '-c' else 'commit'}: {last}", False
    code, last = _git(copy, env, "push", "origin", "HEAD:main", keep=8)
    for _ in range(PUSH_RETRIES):
        if code in (0, None) or not PUSH_BEHIND.search(last) or not _onto_main(copy, env, sha):
            break
        code, last = _git(copy, env, "push", "origin", "HEAD:main", keep=8)
    if code != 0:
        if PUSH_BEHIND.search(last):
            return f"main ушёл вперёд, push отклонён — повтор со следующей проверкой ({last})", None
        return f"git push код {code}: {last}", False
    note = (f"; упали при сборке ({len(got)}, идут всегда): {', '.join(got)[:250]} — хвосты в map-tick.json broken_tails"
            if got else "")
    return f"коммит карты на {sha[:7]} отправлен в main{note}", True


def work(job):
    """Работник: update под heavy → publish → итог в состоянии. Зовётся из отдельного процесса (main ниже)."""
    st_path = job["state"]
    _patch_state(st_path, lambda st: st.setdefault("running", {}).update(pid=os.getpid()))
    env = dict(os.environ)  # окружение дал spawn через env= Popen, а не argv: argv видит любой пользователь (ps)
    code, last, out = _run_out([*job["heavy"], sys.executable, "-I", os.path.join(job["copy"], MAP_SCRIPT), "--update",
                                *PLUGIN_DIRS], job["copy"], env, job.get("timeout", UPDATE_TIMEOUT))
    left = []
    if code != 0:
        text, ok = f"affected-map --update на {job['sha'][:7]}: код {code}: {last}", False
    else:
        text, ok = publish(job, env, left)
    res = {"sha": job["sha"], "repo": job["repo"], "text": text, "ok": ok, "t": time.time()}
    tails = {"sha": job["sha"], "files": broken_tails(out, left)} if left else None

    def put(st):
        st.pop("running", None)
        st.update(result=res)
        if tails:
            st["broken_tails"] = tails

    _patch_state(st_path, put)
    return 0 if ok is not False else 1


def worker_env():
    """Окружение release_tick, но PATH — Homebrew первым, как в CI и окнах (metis-1010). Команды /usr/bin на Mac —
    обёртки Xcode: git читает gitconfig из Xcode и при GIT_CONFIG_NOSYSTEM=1 (credential.helper — отказ уборки копий),
    а git и python3 добавляют детям SDKROOT и CPATH. От этого пять файлов тестов падали при каждой сборке карты."""
    env = dict(P.release_tick_mod()._env(), PATH=":".join(P.outside_mod().SAFE_PATH))
    for k in ("SDKROOT", "CPATH", "LIBRARY_PATH", "MANPATH"):
        env.pop(k, None)
    return env


def spawn(job):
    """Работник в своей группе процессов; тик его не ждёт. Тесты подменяют на прямой вызов work()."""
    log = os.path.join(os.path.dirname(job["state"]), "logs", "map-tick-worker.log")
    os.makedirs(os.path.dirname(log), exist_ok=True)
    with open(log, "a", encoding="utf-8") as fh:  # в argv — только job без окружения; env — отдельным аргументом Popen
        subprocess.Popen([sys.executable, "-I", os.path.abspath(__file__), json.dumps(job)], stdin=subprocess.DEVNULL,
                         stdout=fh, stderr=fh, start_new_session=True, cwd=job["copy"],
                         env=worker_env())


# --- тик ---------------------------------------------------------------------------------------------------------

def log(t, text):
    os.makedirs(P.path("logs"), exist_ok=True)
    with open(P.path("logs", "tick.log"), "a", encoding="utf-8") as fh:
        fh.write(f"{P.stamp(t)} map-tick: {' '.join(text.split())}\n")


def collect(t, st):
    """Итог прошлого работника → (строка, сбой или None) либо None, если собирать нечего; идущий работник — ("busy")."""
    run = st.get("running")
    if isinstance(run, dict):
        started = run.get("t") if isinstance(run.get("t"), (int, float)) else 0
        pid = run.get("pid")
        if pid is not None and P.pid_alive(pid):
            return "busy", None
        if pid is None and t - started < DIED_GRACE:
            return "busy", None
        st.pop("running", None)
        return _failed(st, run, "работник карты погиб без итога")
    res = st.pop("result", None)
    if isinstance(res, dict):
        if res.get("ok") is False:
            return _failed(st, res, res.get("text", "сбой"))
        return res.get("text", "?"), None
    return None


def _failed(st, src, text):
    """Сбой работника: sha запоминается — --update на нём не повторяется, пока main не сдвинется (heavy не занимать часами)."""
    st["failed"] = {"sha": src.get("sha"), "text": text}
    return text, f"{src.get('repo')}: {text}"  # та же строка, что у check (там тик добавляет «репозиторий: »)


def check(repo, t, st):
    """Проверка репозитория → (итог, сбой или None, запуск работника был)."""
    RT = P.release_tick_mod()
    copy = P.path("map", repo.rsplit("/", 1)[-1])
    sha, err = RT.prepare(repo, copy)
    if err:
        return f"{repo}: {err}", err, False
    rows, err = first_parent_rows(RT, copy, sha)
    if err:
        return f"{repo}: {err}", err, False
    need, why = history_need(rows)
    if not need:
        return f"{repo}: не нужна — {why}", None, False
    ok, why = RT.copy_clean(copy, sha)
    if not ok:
        return f"{repo}: не запускаю — {why}", why, False
    failed = st.get("failed") if isinstance(st.get("failed"), dict) else {}
    if failed.get("sha") == sha:  # тот же текст сбоя: alert_once молчит, тревога одна на sha
        return f"{repo}: обновление на {sha[:7]} уже падало — жду нового main", failed.get("text"), False
    stale, why = map_stale(RT, copy)
    if stale is None:
        return f"{repo}: {why}", why, False
    if not stale:
        return f"{repo}: карта свежая — {why}", None, False
    job = {"repo": repo, "copy": copy, "sha": sha, "state": state_file(), "heavy": heavy_prefix()}
    st["running"] = {"t": t, "sha": sha, "repo": repo}
    P.write_json(state_file(), st)
    spawn(job)
    return f"{repo}: карта устарела на {sha[:7]} ({why}) — обновление запущено", None, True


def tick(t):
    """Проход тика: не чаще CHECK_EVERY, не под нагрузкой, по одному репозиторию. → итог или None (пропуск)."""
    if os.environ.get("PANTHEON_DRYRUN") == "1":
        return None
    st = P.read_json(state_file(), {})
    got = collect(t, st)
    if got and got[0] == "busy":
        return None
    if got:
        text, fail = got
        P.write_json(state_file(), st)
        log(t, text)
        _alert(fail)
        return text
    last = st.get("checked")
    if isinstance(last, (int, float)) and 0 <= t - last < CHECK_EVERY:
        return None
    if not P.catalog_repo():  # metis-1398: без каталога agent-kit repos() пуст — не молчим, а пишем строку и тревогу
        st["checked"] = t
        fresh = not st.get("nocat")  # metis-1428: строка в tick.log — при смене состояния, не на каждой проверке
        st["nocat"] = True
        P.write_json(state_file(), st)
        if fresh:
            log(t, "нет каталога")
        P.alert_once(NOCAT_KEY, "нет каталога", "карта тестов: нет каталога agent-kit (known_marketplaces) — карта не обновляется", WHO)
        return "нет каталога"
    P.clear_once(NOCAT_KEY)
    if st.pop("nocat", None):
        P.write_json(state_file(), st)
    todo = repos()
    if not todo:
        return None
    load, limit = load_state()
    if load > limit:
        return None
    st["checked"] = t
    P.write_json(state_file(), st)
    texts, fails, ran = [], [], False
    for repo in todo:
        text, fail, did = check(repo, t, st)
        texts.append(text)
        ran = ran or did
        if fail:
            fails.append(f"{repo}: {fail}")
    text = "; ".join(texts)
    if ran or text != st.get("last"):
        log(t, text)
    cur = P.read_json(state_file(), {})  # работник мог уже записать итог (running/result) — их не затираем
    cur["last"] = text
    P.write_json(state_file(), cur)
    _alert(_real_fail(fails) if fails else None)
    return text


def _alert(fail):
    P.alert_net(ALERT_KEY, fail[:300] if fail else None, "карта тестов: " + (fail or "")[:300], WHO)  # metis-1386


def _real_fail(fails):
    """metis-1403: сетевой признак — по каждой ошибке, не по склейке: сеть рядом с настоящей ошибкой не откладывает
    тревогу о ней. → строка для alert_net: только не сетевые, если они есть, иначе все."""
    bad = [f for f in fails if not P.net_error(f)]
    return "; ".join(bad or fails)


if __name__ == "__main__":
    sys.exit(work(json.loads(sys.argv[1])))
