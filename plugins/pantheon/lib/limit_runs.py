"""Счёт запусков по разрешению с runs = N: [limits.allow] в schedule.toml и заявка `pantheon limit request --runs N`
(metis-1285, metis-1552).

Запуск берётся ДО старта окна, проверка и списание — под одним замком limit-runs: два одновременных старта при runs = 1
не пройдут оба (раньше проверял шлюз, а списывал уже удачный старт). Старт не вышел — запуск возвращается; срок старта
вышел (код 124, TimeoutExpired) или процесс убит — окно могло подняться, запуск остаётся взятым: лучше недодать, чем
превысить runs.

STATE/limit-runs.json: {"<decision>": сколько взято, "holders": {"<decision>": [имена взявших]}}; прежний вид — без
holders. Взявшему окну исчерпанное по runs разрешение служит дальше, до until и pct: субагенты запущенного направления
работают (night.agent_gate, riding). Новому запуску — нет, и чужому окну тоже.

Запуск, который шлюз пропустил только по такому разрешению (lean), а взять его уже не вышло, не идёт: разрешение забрал
другой. Запуск, которому разрешение не нужно (неделя ниже потолка и красной зоны), на счёт не смотрит.
"""
import os
import subprocess
import sys

P = None  # модуль pantheon — ставит night._limit_runs()
LEAN_ENV = "PANTHEON_RUN_LEAN"  # «имя decision»: шлюз прохода передаёт дочернему pantheon start (watch.start_new)
START_TIMED_OUT = 124
_LEAN = {}     # имя → decision: шлюз этого процесса пропустил запуск только по разрешению с runs
_RIDE = []     # [(имя, decision или None — любое)]: чьё исчерпанное разрешение сейчас действует
_DEAD = set()  # decision, который не удалось списать (нет записи в STATE): этот процесс считает его исчерпанным


def set_core(mod):
    global P
    P = mod


def _load():
    st = P.read_json(P.path("limit-runs.json"), {})
    return st if isinstance(st, dict) else {}


def _count(st, decision):
    n = st.get(decision)
    return n if isinstance(n, int) and not isinstance(n, bool) and n >= 0 else 0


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
    if _count(st, decision) < runs:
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
            if _count(st, dec) >= al["runs"]:  # allow_for мог пропустить по чужому riding — списание строже
                return None
            _save(st, dec, _count(st, dec) + 1, _names(st, dec) + [name])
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
            names = _names(st, decision)
            if name in names:
                names.remove(name)
                _save(st, decision, max(0, _count(st, decision) - 1), names)
    except OSError as e:
        print(f"pantheon: запуск {name} по {decision} не возвращён ({type(e).__name__}: {e}) — остаётся взятым",
              file=sys.stderr)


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
            why = f"запуск по {need} не взят: его забрал другой старт или разрешение кончилось"
            P.start_log(f"runs-skip\t{name}\t{why}")
            print(f"pantheon: {name} — пропуск, {why}", file=sys.stderr)
            return lost(why)
        return start()
    keep = True
    try:
        with riding(name, took):
            got = start()
        keep = (got[0] if isinstance(got, tuple) else got) in (0, START_TIMED_OUT)
        return got
    except subprocess.TimeoutExpired:
        raise
    except Exception:
        keep = False
        raise
    finally:
        _LEAN.pop(name, None)
        if not keep:
            give_back(name, took)
