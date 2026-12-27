"""Просроченное «принять» argus без записи tests: тревога дежурному (metis-0733, metis-1115; вынесено из outside.py,
metis-1121).

Список просроченных — O.overdue_accepts, метки и начало ожидания — STATE/outside/auto.json. Тут — что с CI на head и
текст тревоги. Общее ядро зовётся через O (lib/outside.py) и P в момент вызова, поэтому подмены в тестах действуют.
Грузит outside.sub_mod("overdue")."""
import os

P = None
O = None

CI_POLL = 600       # с: пока CI на head «ждёт», gh спрашивается не чаще (metis-1121); тик — раз в минуту
RUFF = "uvx ruff@0.17.3 check ."    # проверка строки `ci:` agent-kit: запись tests при зелёной CI (metis-1115)


def set_core(p, o):
    global P, O
    P, O = p, o


def ci_head_state(repo, pr, sha):
    """metis-1115: проверки CI на head PR у репозитория с обязательными проверками шлюза (REQUIRED_CHECKS: agent-kit —
    affected и traces) → "ok" (зелёные: тесты прошли в Actions), "fail" (красные), "billing" (Actions не запустились:
    лимит минут, merge.ci_billing_fetch), "wait" (идут, ещё не встали, запуски не получены, gh не ответил, красное, а
    признак лимита не проверить) или None — у репозитория обязательных проверок нет (gh не спрашивается), номер PR не
    известен, PR уже на другом head. Судит merge.ci_state, как шлюз Touch ID."""
    M = P.merge_mod()
    if not pr or not M.required_checks(repo, None):
        return None
    view = M.pr_view(repo, pr)
    if not isinstance(view, dict):
        return "wait"
    if str(view.get("headRefOid") or "").lower() != str(sha).lower():
        return None
    runs = M.ci_runs_fetch(repo, pr, sha, M.ci_fork(view))
    required = M.required_checks(repo, view.get("baseRefName"))
    state, _, _ = M.ci_state(view.get("statusCheckRollup"), required, runs, M.optional_checks(repo))
    if state == "fail":
        return {True: "billing", False: "fail"}.get(M.ci_billing_fetch(repo, runs, required), "wait")
    return state if state in ("ok", "wait") else None


def text(repo, sha, pr, ci, waited):
    """Текст тревоги alert_overdue по состоянию CI на head (ci_head_state)."""
    head = f"«принять» argus {repo}@{sha[:12]}" + (f" (PR #{pr})" if pr else "")
    checks = f"`gh pr checks {pr} -R {repo}`" if pr else "проверки PR"
    hours = O.ALERT_AFTER // 3600
    if ci == "ok":
        cmd = RUFF if repo.split("/")[-1] == "agent-kit" else "<проверка проекта>"
        return (f"{head}: CI зелёный, но записи tests на head нет дольше {hours} ч, шлюз не сольёт — роль пишет её из "
                f"копии на этом head: `pantheon review test -- {cmd}`")
    if ci == "fail":
        return (f"{head}: CI красный на head — тесты упали в GitHub Actions, чинить код ({checks}); запись tests "
                "тут не поможет")
    if ci == "billing":
        return (f"{head}: Actions не запустились — лимит минут GitHub ({checks}), код ни при чём; роль подаёт "
                "`pantheon outside test` на итоговый head")
    if ci == "wait":
        return (f"{head}: CI на head не встал или gh не отвечает {int(waited // 3600)} ч — проверь Actions ({checks}); "
                "не запустились (лимит минут, сбой) — роль подаёт `pantheon outside test` на итоговый head")
    return (f"{head} без записи tests дольше {hours} ч, head ещё открыт: тесты сами не идут — роль подаёт "
            "`pantheon outside test` на итоговый head")


def alert_overdue(t=None):
    """Тревога дежурному про каждый просроченный «принять» без tests (overdue_accepts), одна на (repo, sha): метка пишется
    до тревоги, повтор не шлётся. Текст — по CI на head (ci_head_state): зелёный — «нет записи tests» с командой,
    красный — «чинить код», лимит минут — «подать outside test». Ждёт ("wait") — ни метки, ни тревоги, пока ожидание
    (начало — auto.json ci_wait) не дольше CI_WAIT_MAX, потом тревога «CI не встал» (Д3 argus #430); gh в ожидании
    спрашивается раз в CI_POLL (auto.json ci_polled), а после CI_WAIT_MAX — заново. → число тревог."""
    t = P.now() if t is None else t
    todo = O.overdue_accepts(t=t)
    if not todo:
        return 0
    a = P.read_json(O.root("auto.json"), {})

    def fresh(d):
        return {k: v for k, v in (d or {}).items() if isinstance(v, (int, float)) and 0 <= t - v <= 2 * O.AUTO_TTL}

    al, waits, polled = fresh(a.get("alerted")), fresh(a.get("ci_wait")), fresh(a.get("ci_polled"))
    fire = []
    for repo, sha, pr in todo:
        key = f"{repo}@{sha}"
        waited = t - waits.get(key, t)
        if waited <= O.CI_WAIT_MAX and key in polled and t - polled[key] < CI_POLL:
            continue
        state = O.ci_head_state(repo, pr, sha)
        if state == "wait":
            waits.setdefault(key, t)
            polled[key] = t
            if waited <= O.CI_WAIT_MAX:
                continue
        al[key] = t
        waits.pop(key, None)
        polled.pop(key, None)
        fire.append((repo, sha, pr, state, waited))
    a["alerted"], a["ci_wait"], a["ci_polled"] = al, waits, polled
    os.makedirs(O.root(), mode=0o700, exist_ok=True)
    P.write_json(O.root("auto.json"), a)
    for repo, sha, pr, state, waited in fire:
        P.alert(text(repo, sha, pr, state, waited), "pantheon-outside")
    return len(fire)
