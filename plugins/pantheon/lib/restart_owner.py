"""Перезапуск окон по согласию владельца (metis-1122, 1139, 1153; вынесено из watch.py в metis-1143).

- owner_named() — окна, которые владелец назвал в вопросе «[id] Перезапустить окна: a, b?» с ответом «да»;
- owner_used(), owner_use() — одно «да» — один перезапуск окна: метка STATE/restart-owner/<id>@<окно> (O_EXCL);
- restart_only() — `pantheon restart --only <окно> --owner <id>`; restart_merged() — окно, названное в заявке на
  слияние, после Touch ID; общая часть — restart_one().

`pantheon restart --go --owner` живёт в watch.py (restart) и берёт отсюда же owner_named, owner_used и owner_use. Модуль
грузит watch.py и отдаёт его имена как свои (их зовут merge.py и тесты); P — ядро, остальное ставит set_core.
"""
import contextlib
import os
import re

P = None
is_pantheon = domains = saved_agent = saved_sid = None   # функции watch.py


def set_core(core, is_pantheon_, domains_, saved_agent_, saved_sid_):
    global P, is_pantheon, domains, saved_agent, saved_sid
    P, is_pantheon, domains, saved_agent, saved_sid = core, is_pantheon_, domains_, saved_agent_, saved_sid_


RESTART_USAGE = ("pantheon restart --prepare [причина] | --status | --go [--force | --owner <id>] | --done | --cancel | "
                 "--only <сессия> --owner <id>")
ONLY_TEXT = ("[Пантеон: окно перезапущено по слову владельца] Сессия перезапущена одна, по «да» владельца. Прочитай свой "
             "файл состояния (STATUS.md направления или файл задачи мастерской) и продолжай со следующего шага. Запрос "
             "разрешения, на котором окно стояло, снят — правку зоны владельца ставь заявкой, а не Edit. Это не ответ "
             "владельца и не согласие.")
COPY_NAME = re.compile(r"(.+?) \(\d{1,3}\)")


def base_session(name):
    """metis-1122: имя без номера копии — «zeus (2)» → «zeus». Claude Code нумерует копию с тем же именем; список
    перезапуска и метки `pantheon saved` ведутся по имени без номера, поэтому годятся оба написания."""
    s = " ".join(str(name or "").split())
    m = COPY_NAME.fullmatch(s)
    return m.group(1) if m else s


def _opt(rest, k):
    return rest[rest.index(k) + 1] if k in rest and rest.index(k) + 1 < len(rest) else None


def owner_named(qid, names):
    """metis-1122: окна из names, перечисленные в вопросе строгой формы «[qid] Перезапустить окна: a, b?»
    (P.CONSENT_RESTART_Q), последний ответ владельца на который — «да» (окно вопросов, ответ в чате или галочка на
    карточке, не старше суток). Имя окна в вопросе другой формы (push, правка, «всех, кроме X») — не согласие.
    Журнал не читается — P.ConsentLogError."""
    if not P.CONSENT_ID.fullmatch(str(qid or "")):
        return set()
    # Несимметрия с гашением процессов — намеренная (metis-1137): галочка на карточке доски засчитывается перезапуску
    # окна (consent_found берёт board.jsonl), а «да» на «Погасить процессы Пантеона» галочкой не засчитывается
    # (lib/consent.py, hestia_reap_off_board). Перезапуск обратим и окно сохраняется, гашение pid — нет. Ослабить reap
    # до перезапуска или ужесточить перезапуск — правка защиты, только по «да» владельца; тест держит оба поведения
    # (test_consent_note.py, «несимметрия доски»).
    found = P.consent_found(qid, P.HESTIA_CONSENT_DAYS)[0]
    final = {}
    for _, _, body in found:  # позднее «нет» на тот же вопрос отменяет прежнее «да» (как pantheon consent)
        final[body.split("\nответ:")[0].strip().casefold()] = body  # id любым регистром — один вопрос
    out = set()
    for body in final.values():
        if P.consent_is_yes(body):  # имена окон — из исходного текста вопроса, не из ключа в нижнем регистре
            out |= set(names) & set(P.restart_q_names(body.split("\nответ:")[0].strip(), qid))
    return out


def owner_used_path(qid):
    return P.path("restart-owner", qid)


def owner_used(qid):
    """metis-1122 (Б3 argus): окна, которые «да» на [qid] уже перезапустило без метки saved. Одно «да» — один раз.
    Источники: метки restart-owner/<qid>@<окно> (metis-1139) и журнал restart-owner/<qid> (прежние записи)."""
    used = set()
    try:
        with open(owner_used_path(qid), encoding="utf-8") as fh:
            used = {ln.split()[-1] for ln in fh.read().splitlines() if ln.strip()}
    except FileNotFoundError:
        pass
    try:
        names = os.listdir(os.path.dirname(owner_used_path(qid)))
    except FileNotFoundError:
        names = []
    return used | {f[len(qid) + 1:] for f in names if f.startswith(qid + "@")}


def owner_use(qid, name):
    """Метка «[qid] использован для окна name» — до перезапуска (сбой записи — OSError, окно не трогаем).
    metis-1139: метка restart-owner/<qid>@<окно> создаётся с O_EXCL — из двух одновременных `--only` с тем же id
    проходит один, второй получает FileExistsError («уже использовано»); строка в журнал — после метки."""
    os.makedirs(os.path.dirname(owner_used_path(qid)), exist_ok=True)
    fd = os.open(owner_used_path(qid) + "@" + name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        os.write(fd, f"{P.stamp()} {name}\n".encode("utf-8"))
    finally:
        os.close(fd)
    with open(owner_used_path(qid), "a", encoding="utf-8") as fh:
        fh.write(f"{P.stamp()} {name}\n")


def restart_only(rest, who, m):
    """metis-1122: pantheon restart --only <сессия> --owner <id> — перезапуск одного окна без общего техперезапуска.
    Нужно «да» владельца на вопрос [id], где окно названо по имени: окно может стоять на запросе разрешения, и его
    сохранения (pantheon saved) не ждём. Зевс — сессия владельца, её поднимает он сам."""
    name, qid = base_session(_opt(rest, "--only")), _opt(rest, "--owner") or ""
    if not P.SESSION_NAME.fullmatch(name) or not P.CONSENT_ID.fullmatch(qid):
        print(RESTART_USAGE, file=P.sys.stderr)
        return 2
    if name.startswith("zeus"):
        print("pantheon restart --only: Зевс — ваша сессия, её поднимает владелец: pantheon start zeus --restart во "
              "вкладке iTerm", file=P.sys.stderr)
        return 2
    if not is_pantheon(name, domains()):
        print(f"pantheon restart --only: {name} — не окно Пантеона (нет в domains.json)", file=P.sys.stderr)
        return 2
    try:
        ok = name in owner_named(qid, [name])
    except P.ConsentLogError as e:
        print(e, file=P.sys.stderr)
        return 3
    if not ok:
        print(f"pantheon restart --only {name}: нет «да» владельца на вопрос «[{qid}] Перезапустить окна: …?» со списком, "
              f"где есть {name}, за сутки — попроси Зевса спросить «[{qid}] Перезапустить окно: {name}?»; ничего не "
              "перезапущено", file=P.sys.stderr)
        return 1
    used = (f"«да» на [{qid}] уже использовано для окна {name} — одно «да» на один перезапуск; новый вопрос с другим "
            "id. Ничего не перезапущено")
    return restart_one(name, qid, ONLY_TEXT, f"pantheon restart --only {name}", used,
                       f"«да» на [{qid}] для {name} израсходовано — повтор только по новому вопросу",
                       f"«да» владельца [{qid}]", who, m)


def restart_one(name, mark, text, cmd, used, spent, because, who, m=None):
    """Перезапуск одного окна по одному согласию (общая часть restart_only и restart_merged, metis-1122, 1153): метка
    restart-owner/<mark>@<окно> — одно согласие, один перезапуск (owner_use, O_EXCL); окно, остановленное вами, не
    трогается; сессия — из claude agents, как у restart_only. cmd — начало строк отказа, used — причина «уже
    перезапущено», spent — что сказать, если перезапуск после метки упал, because — чьё согласие (в тревоге). → код."""
    if name in owner_used(mark):
        print(f"{cmd}: {used}", file=P.sys.stderr)
        return 2
    if os.path.exists(P.path("stopped", name)):
        print(f"{cmd}: окно остановлено вами (pantheon stop) — вернуть: pantheon resume {name}", file=P.sys.stderr)
        return 1
    agents = P.agents_all()
    if agents is None:
        print("pantheon restart: claude agents --json не ответил", file=P.sys.stderr)
        return 1
    mine = [a for a in agents if base_session(a.get("name")) == name and a.get("id") and a.get("sessionId")]
    if not mine:
        print(f"{cmd}: нет фоновой сессии с этим именем — вкладка? перезапустить вручную", file=P.sys.stderr)
        return 1
    a = saved_agent(name, mine, saved_sid(name), warn=False)
    how = "ждала разрешения — сохранения не ждал" if a.get("state") == "blocked" else f"состояние {a.get('state') or '?'}"
    try:
        owner_use(mark, name)
    except FileExistsError:  # metis-1139: одновременный перезапуск по тому же согласию успел раньше
        print(f"{cmd}: {used}", file=P.sys.stderr)
        return 2
    except OSError as e:
        print(f"{cmd}: метку использования [{mark}] записать не удалось ({e}) — ничего не перезапущено",
              file=P.sys.stderr)
        return 3
    rc = P.resume_session(name, a, text, "restart",
                          recheck=lambda: "остановлено вами" if os.path.exists(P.path("stopped", name)) else None)[0]
    if rc != 0:
        print(f"{cmd}: перезапуск не удался, код {rc}; {spent}", file=P.sys.stderr)
        return 1
    if m and name in (m.get("sessions") or []):  # идёт общий перезапуск — отметить, как у --go
        os.makedirs(P.path("maintenance"), exist_ok=True)
        P.write_atomic(P.path("maintenance", name + ".done"), P.stamp() + "\n")
        with contextlib.suppress(FileNotFoundError):
            os.remove(P.path("maintenance", name + ".json"))
    P.alert(f"окно {name} перезапущено одно ({who}, {because}; {how})", "pantheon-restart")
    print(f"{name}: перезапущено ({how})")
    return 0


# metis-1153 (вариант А владельца 14.11 11:49): `pantheon merge request N -R repo --restart <окно>` — окно названо в
# заявке и в окне Touch ID; после слияния по этому Touch ID проход слияния (lib/merge.py, finger) один раз перезапускает
# именно это окно. Метка — restart-owner/merge-<owner>__<repo>__<N>-<sha12>@<окно>: повтор той же заявки второй
# перезапуск не даёт. Фраза «слей #N» окно не называла — по ней окно не перезапускается.
MERGE_TEXT = ("[Пантеон: окно перезапущено после слияния] PR {pr} слит по Touch ID владельца; это окно названо в заявке на "
              "слияние для перезапуска. Прочитай свой файл состояния и продолжай со следующего шага. Серверы MCP и "
              "настройки папки из PR окно видит, только если его папка уже на слитом коммите (`git log -1`); не на нём — "
              "скажи об этом в отчёте. Это не ответ владельца и не согласие на другое.")


def restart_target_problem(name):
    """metis-1153: можно ли назвать окно в заявке на слияние — имя сессии, не Зевс (его поднимает владелец), есть в
    реестре окон domains.json. → None или причина отказа."""
    if not P.SESSION_NAME.fullmatch(str(name or "")):
        return f"«{str(name)[:40]}» — не имя окна (строчные латинские буквы, цифры и дефис)"
    if name.startswith("zeus"):
        return "Зевс — ваша сессия, её поднимает владелец: pantheon start zeus --restart во вкладке iTerm"
    doms = domains()
    if not doms:
        return "реестр окон domains.json не прочитан (pantheon domains build)"
    if name not in doms:
        return f"{name} — нет в реестре окон domains.json"
    return None


def merge_mark(repo, pr, sha):
    return f"merge-{repo.replace('/', '__')}__{int(pr)}-{sha[:12]}"


def restart_merged(name, repo, pr, sha, who):
    """metis-1153: перезапуск окна name после слияния repo#pr (sha) по Touch ID, если окно названо в заявке. Один раз
    на слияние (метка merge_mark). → код (0 — перезапущено)."""
    why = restart_target_problem(name)
    cmd = f"перезапуск {name} после слияния {repo}#{pr}"
    if why:
        print(f"{cmd}: {why}", file=P.sys.stderr)
        return 2
    return restart_one(name, merge_mark(repo, pr, sha), MERGE_TEXT.format(pr=f"{repo}#{pr} ({sha[:7]})"), cmd,
                       "окно уже перезапущено по этому слиянию — один Touch ID, один перезапуск",
                       "перезапуск по этому слиянию израсходован — вручную: вопрос «[id] Перезапустить окно: "
                       f"{name}?» и pantheon restart --only", f"Touch ID слияния {repo}#{pr}", who)
