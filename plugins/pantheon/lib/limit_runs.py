"""Счёт запусков по разрешению с runs = N: [limits.allow] в schedule.toml и заявка `pantheon limit request --runs N`
(metis-1285, metis-1552).

Запуск берётся ДО старта окна, проверка и списание — под одним замком limit-runs: два одновременных старта при runs = 1
не пройдут оба (раньше проверял шлюз, а списывал уже удачный старт). Старт не вышел — запуск возвращается; срок старта
вышел (код 124, TimeoutExpired) или процесс убит — окно могло подняться, запуск остаётся взятым: лучше недодать, чем
превысить runs. Старт ответил неудачей, а у имени появилась новая живая сессия (claude вышел не 0, но окно поднял) —
запуск тоже остаётся взятым (metis-1603). claude agents не ответил до старта — новую копию не отличить от прежней,
запуск возвращается (metis-1624).

STATE/limit-runs.json: {"<decision>": сколько взято, "holders": {"<decision>": [имена взявших]}}; прежний вид — без
holders. Файл есть, но не читается (не JSON, не объект, счёт не целое от 0) — разрешения с runs считаются
исчерпанными: счёт не обнуляется и не перезаписывается (metis-1560). Окно поднялось под чужим именем (check_new_name)
— запуск остаётся взятым.
Взявшему окну исчерпанное по runs разрешение служит дальше, до until и pct: субагенты запущенного направления
работают (night.agent_gate, riding). Имя остаётся в holders, пока жив счёт: держат его только until и pct разрешения,
конец окна и неудачный повторный старт того же имени его не убирают. Новому запуску — нет, и чужому окну тоже.

Запуск, который шлюз пропустил только по такому разрешению (lean), а взять его уже не вышло, не идёт: разрешение забрал
другой. Запуск, которому разрешение не нужно (неделя ниже потолка и красной зоны), на счёт не смотрит.
Файл не читается — одна тревога с путём и действием (_tell, metis-1579), починенный файл отметку снимает.
claude вышел с ошибкой при запуске (код не 0 и не 124) — запуск возвращается; поднялось ли всё же окно, в этом случае
не проверяется.
"""
import contextlib
import json
import os
import subprocess
import sys

P = None  # модуль pantheon — ставит night._limit_runs()
LEAN_ENV = "PANTHEON_RUN_LEAN"  # «имя decision»: шлюз прохода передаёт дочернему pantheon start (watch.start_new)
START_TIMED_OUT = 124
_LEAN = {}     # имя → decision: шлюз этого процесса пропустил запуск только по разрешению с runs
_RIDE = []     # [(имя, decision или None — любое)]: чьё исчерпанное разрешение сейчас действует
_DEAD = set()  # decision, который не удалось списать (нет записи в STATE): этот процесс считает его исчерпанным
_CAME = set()  # имя: окно поднялось, хоть старт и ответил неудачей (metis-1560) — запуск не возвращается


def set_core(mod):
    global P
    P = mod


def _load():
    """Счёт из limit-runs.json: файла нет — пусто; не читается или не объект — None."""
    try:
        with open(P.path("limit-runs.json"), encoding="utf-8") as fh:
            st = json.load(fh)
    except FileNotFoundError:
        st = {}
    except (OSError, ValueError):
        st = None
    st = st if isinstance(st, dict) else None
    _tell(st)
    return st


def _tell(st):
    """Счёт не читается (весь файл или чьё-то число) — одна тревога: путь и что сделать; читается — отметку снять."""
    if os.environ.get("PANTHEON_DRYRUN") == "1":
        return
    # «ждёт вас» — alert() не повторит строку за сутки и там, где отметку alert_once не записать (окно в песочнице)
    with contextlib.suppress(Exception):  # тревога не должна ронять шлюз: отказ по счёту остаётся
        if st is not None and all(_count(st, k) is not None for k in st if k != "holders"):
            P.clear_once("limit-runs-broken")
            return
        text = (f"ждёт вас: счёт запусков по разрешению не читается — {P.path('limit-runs.json')}; новых запусков по runs "
                'нет. Что сделать: исправить файл (JSON вида {"limit-…": сколько взято}); удаление обнулит счёт')
        P.alert_once("limit-runs-broken", "broken", text, "night", note=text)


def cap_cards(st):
    """owner-cap.json → {ключ: запись}, по карточке на каждую границу (metis-1579); прежний вид — одна запись с key."""
    st = st if isinstance(st, dict) else {}
    got = st.get("cards", {st["key"]: st} if st.get("key") else {})
    return {k: v for k, v in got.items() if isinstance(v, dict)} if isinstance(got, dict) else {}


def out_why(decision, runs):
    """Почему по decision нет запуска: «кончились» и «счёт не читается» — разные причины (metis-1579)."""
    if taken(decision) is None:
        return f"счёт запусков по {decision} не читается ({P.path('limit-runs.json')})"
    if decision in _DEAD:
        return f"счёт запусков по {decision} не записать"
    return f"запуски по {decision} кончились ({runs} из {runs})"


def _count(st, decision):
    """Сколько запусков взято; None — счёт не читается, разрешение считается исчерпанным."""
    if st is None:
        return None
    n = st.get(decision, 0)
    return n if type(n) is int and n >= 0 else None


def taken(decision):
    return _count(_load(), decision)


def came_up(name):
    """Окно name поднялось (пусть под чужим именем): взятый им запуск не возвращать."""
    _CAME.add(name)


def _names(st, decision):
    h = st.get("holders")
    got = h.get(decision) if isinstance(h, dict) else None
    return [x for x in got if isinstance(x, str)] if isinstance(got, list) else []


def _save(st, decision, n, names):
    h = st.get("holders")
    h = dict(h) if isinstance(h, dict) else {}
    h[decision] = names
    P.write_json(P.path("limit-runs.json"), {**st, decision: n, "holders": h})


def runs_out(decision, runs):
    """Запуски по decision кончились — для всех, кроме взявшего запуск имени из _RIDE."""
    if decision in _DEAD:
        return True
    st = _load()
    n = _count(st, decision)
    if n is None:
        return True
    if n < runs:
        return False
    names = _names(st, decision)
    return not any(name in names and only in (None, decision) for name, only in _RIDE)


class riding:
    """with riding(имя): исчерпанное разрешение, запуск по которому взяло это имя, действует (until и pct — прежние)."""

    def __init__(self, name, decision=None):
        self.item = (name, decision)

    def __enter__(self):
        _RIDE.append(self.item)

    def __exit__(self, *exc):
        _RIDE.remove(self.item)


def lean(name, al, held):
    """Шлюз пропускает запуск name: держится ли он на разрешении al с runs (held — без него был бы отказ)."""
    if name and held and al and al.get("runs"):
        _LEAN[name] = al["decision"]
    else:
        _LEAN.pop(name, None)


def child_env(env, name):
    """Окружение дочернего pantheon start: пропуск шлюза по разрешению с runs виден и там."""
    return {**env, LEAN_ENV: f"{name} {_LEAN[name]}"} if name in _LEAN else env


def take(name, allow_for, t):
    """Взять запуск name по действующему разрешению с runs → decision или None (разрешения нет, оно без runs, чужое или
    исчерпано). Проверка и списание — под замком limit-runs."""
    al = allow_for(t, name)
    if not al or not al.get("runs"):
        return None
    try:
        with P.lock("limit-runs"):
            al = allow_for(t, name)  # счёт мог измениться, пока ждали замка
            if not al or not al.get("runs"):
                return None
            st, dec = _load(), al["decision"]
            n = _count(st, dec)
            if n is None or n >= al["runs"]:  # allow_for мог пропустить по чужому riding — списание строже
                return None
            _save(st, dec, n + 1, _names(st, dec) + [name])
            return dec
    except OSError as e:
        _DEAD.add(al["decision"])
        print(f"pantheon: запуск {name} по {al['decision']} не списан ({type(e).__name__}: {e}) — разрешение не действует",
              file=sys.stderr)
        return None


def give_back(name, decision):
    try:
        with P.lock("limit-runs"):
            st = _load()
            n = _count(st, decision)
            if n is None:
                print(f"pantheon: запуск {name} по {decision} не возвращён — limit-runs.json не читается", file=sys.stderr)
                return
            names = _names(st, decision)
            if name in names:
                names.remove(name)
                _save(st, decision, max(0, n - 1), names)
    except OSError as e:
        print(f"pantheon: запуск {name} по {decision} не возвращён ({type(e).__name__}: {e}) — остаётся взятым",
              file=sys.stderr)


def _live(name):
    """id сессий разговоров живых копий name; claude agents не ответил — None."""
    try:
        agents = P.agents_all()
        return None if agents is None else {a.get("sessionId") for a in P.live_copies(name, agents) if a.get("id")}
    except (OSError, subprocess.SubprocessError):
        return None


def one_run(name, start, lost, allow_for, t):
    """Старт окна name: взять запуск, вызвать start() (код или кортеж с кодом первым), при неудаче вернуть. Шлюз
    пропустил запуск по разрешению с runs, а его уже забрали — start не зовётся, ответ — lost(причина)."""
    need = _LEAN.pop(name, None)
    passed = os.environ.pop(LEAN_ENV, "").split(" ", 1)
    if passed[0] == name and len(passed) == 2:
        need = need or passed[1]
    if os.environ.get("PANTHEON_DRYRUN") == "1":
        return start()
    took = take(name, allow_for, t)
    if took is None:
        al = allow_for(t, name) if need else None
        if need and (not al or al.get("runs")):
            why = f"запуск по {need} не взят: " + (f"счёт запусков не читается ({P.path('limit-runs.json')})"
                                                   if taken(need) is None else
                                                   "его забрал другой старт или разрешение кончилось")
            P.start_log(f"runs-skip\t{name}\t{why}")
            print(f"pantheon: {name} — пропуск, {why}", file=sys.stderr)
            return lost(why)
        return start()
    keep, got, before = True, None, _live(name)
    _CAME.discard(name)
    try:
        with riding(name, took):
            got = start()
        got_code = got[0] if isinstance(got, tuple) else got
        keep = got_code in (0, START_TIMED_OUT)
        return got
    except subprocess.TimeoutExpired:
        raise
    except Exception:
        keep = False
        raise
    finally:
        _LEAN.pop(name, None)
        # пропуск (SKIPPED) — claude не запускался: новая копия имени чужая
        # без списка до старта новую копию от прежней не отличить — прежнюю новой не считаем (metis-1624)
        if not keep and name not in _CAME and (got in (P.SKIPPED, (P.SKIPPED, None)) or before is None
                                               or not (_live(name) or set()) - before):
            give_back(name, took)
