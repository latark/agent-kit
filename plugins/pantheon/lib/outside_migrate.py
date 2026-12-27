"""`pantheon supabase migrate <файл> [--dry-run]` из окна роли — заявкой плановому проходу (metis-1133, решение владельца
13.11 «Вне окна»: запись в базу не из окна и без шагов владельца).

Окно (PANTHEON_WINDOW) кладёт в свою очередь outside заявку вида supabase-migrate: корень репозитория, путь файла в нём,
sha256 его содержимого и --dry-run. Адреса репозитория и ключа в ней нет: их окно не выбирает и не видит.

Проход (`pantheon outside run --migrate-pass`, раз в минуту, замок outside-migrate, по одной заявке) работает вне
песочницы и диск окна не читает:
  1. окно — имя папки очереди (подделать нельзя), а не поле заявки. Репозиторий — только своего направления и только из
     списка, закреплённого сборкой окна (STATE/repo-origins/<окно>.json); очередь без окна — отказ;
  2. файл берётся из ветки по умолчанию origin (свой bare, ls-remote и fetch по ssh, объекты по хешу —
     supabase_migrate._from_branch) и проходит check_sql; sha256 заявки равен sha256 текста из ветки — иначе у роли на
     диске не то, что слито. Нет в ветке, отличается, не миграция — отказ до ключа и до базы;
  3. --dry-run кончается здесь. Иначе ключ SUPABASE_DB_URL — только из файла этого репозитория
     STATE/outside/test-env/<owner>__<repo>.env (кладёт владелец: `pantheon outside key OWNER/REPO SUPABASE_DB_URL`;
     каталог окнам закрыт). Он идёт в psql и pg_dump через PG* окружения, а из журналов, причин и итога вырезается;
  4. применение и сверка схемы — supabase_migrate.run_sql, журнал — STATE/logs/supabase-migrate/<время>-<версия>/.
Итог — в STATE/outside/runs/<ID>.json, рядом с заявкой (его ждёт команда роли) и событием в logs/outside.jsonl.

Проход прерван: до записи в базу — «подай заново»; во время записи — «применена или нет, неизвестно» и тревога, сам он
миграцию не повторяет. Повтор ID отклоняется, итог прежней заявки не тронут.

Из терминала владельца команда идёт прямо (supabase_migrate.main, ключ — в окружении); из Claude Code вне окна роли —
отказ. Код: 0 — применено (или --dry-run прошёл), 1 — отказ или сбой, 2 — не тот вызов, 75 — итога ещё нет.
Остаток: ключ — тот же, что у `outside test --script` (одна тестовая база проекта); боевой базе нужен свой.
"""

import hashlib
import json
import os
import re
import secrets
import sys
import time

KIND = "supabase-migrate"
WAIT = 110                  # с, меньше предела Bash по умолчанию (120 с)
ROUNDS = 20                 # заявок за заход: дальше — следующий тик
FILE_MAX = 5 * 1024 * 1024
FIELDS = {"v", "id", "kind", "time", "by", "dir", "path", "sha256"}
P = O = None


class Refused(Exception):
    """Отказ прохода: текст — причина для роли, значений ключей в нём нет."""


def set_core(p, o):
    global P, O
    P, O = p, o


def S():  # noqa: N802 — supabase_migrate.py: сверка с веткой, проверка SQL, применение
    return O.sub_mod("claude-sync").sm()


def live_file():
    return O.root("migrate-live.json")


# --- окно роли: заявка --------------------------------------------------------------------------------------------

def check(req):
    """Причина отказа по форме заявки или None (её же зовёт outside.check_request в проходе)."""
    if set(req) - {"dry"} != FIELDS or req.get("dry", True) is not True:
        return "заявка миграции не в формате (лишнее или недостающее поле)"
    if not all(isinstance(req[k], str) for k in FIELDS - {"v"}):
        return "заявка миграции не в формате (не строка)"
    if not os.path.isabs(req["dir"]) or os.path.normpath(req["dir"]) != req["dir"] or "\0" in req["dir"]:
        return "в заявке миграции нет папки репозитория"
    if not S().MIGRATION.fullmatch(req["path"]):
        return f"{req['path'][:120]}: не миграция Supabase — нужен файл supabase/migrations/<версия>_<имя>.sql"
    if not re.fullmatch(r"[0-9a-f]{64}", req["sha256"]):
        return "в заявке миграции нет sha256 файла"
    return None


def digest(path):
    """sha256 обычного файла path (не ссылки) — чтобы роль не применила не тот текст, что у неё на диске."""
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as fh:
        body = fh.read(FILE_MAX + 1)
    if len(body) > FILE_MAX:
        raise OSError(f"файл больше {FILE_MAX} байт")
    return hashlib.sha256(body).hexdigest()


def cmd_request(argv):
    files = [a for a in argv[1:] if a != "--dry-run"]
    if argv[:1] != ["migrate"] or len(files) != 1 or files[0].startswith("-"):
        O.err(f"pantheon supabase: {S().USAGE}")
        return 2
    rid = time.strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(3)
    try:
        repo, rel = S().locate(files[0])
        req = {"v": 1, "id": rid, "kind": KIND, "time": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "dir": repo, "path": rel,
               "by": " ".join((os.environ.get("PANTHEON_SESSION") or os.environ.get("PANTHEON_ROLE") or "").split())[:40],
               "sha256": digest(os.path.join(repo, rel)), **({"dry": True} if "--dry-run" in argv else {})}
    except (S().Refused, OSError) as e:
        O.err(f"pantheon supabase: {e}; заявка не подана")
        return 1
    why = check(req)
    if why:
        O.err(f"pantheon supabase: {why}; заявка не подана")
        return 1
    q = O.own_qdir()
    queued = {"id": rid, "state": "queued", "kind": KIND, "updated": req["time"]}
    try:
        dfd = O._open_dir(q, create=True)
        if dfd is None:
            raise OSError(f"{q} — не папка")
        try:
            O._write_in(dfd, rid + ".result.json", json.dumps(queued, ensure_ascii=False, indent=1))
            O._write_in(dfd, rid + ".req.json", json.dumps(req, ensure_ascii=False))
        finally:
            os.close(dfd)
    except OSError as e:
        O.err(O.cant_write("заявку не записать", e))
        return 1
    print(f"заявка {rid}: миграция {rel}{' (--dry-run)' if 'dry' in req else ''} — её выполнит плановый проход вне окна")
    return O.wait_result(q, rid, WAIT)


# --- проход -------------------------------------------------------------------------------------------------------

def verified(req, window):
    """Сверка заявки без ключа и базы → (owner/repo, источник для run_sql). Refused — отказ."""
    if not window:
        raise Refused("миграцию подаёт только окно роли направления: у общей очереди репозиторий не закреплён")
    sm, seen = S(), []

    def by_ssh(url):   # https без помощника учётных данных к закрытому репозиторию не пройдёт — ключ ssh у прохода есть
        seen.append(sm.github_repo(url))
        return O.sub_mod("run").repo_url(seen[0])

    sm.own_repo(P.STATE, req["dir"], window)
    sha, _blob, body, version, name, base = sm._from_branch(P.STATE, req["dir"], req["path"], window, by_ssh)
    if hashlib.sha256(body).hexdigest() != req["sha256"]:
        raise Refused(f"{req['path']}: файл роли отличается от {base} {sha[:12]} — применяется только слитый текст")
    return seen[0], (req["dir"], req["path"], sha, body, version, name, base)


def db_keys(repo):
    """Ключ базы этого репозитория → {SUPABASE_DB_URL: строка}. Refused — нет или не разобрана (без её кусков)."""
    env = S().DB_ENV
    url = O.test_keys(repo)[0].get(env)
    if not url:
        raise Refused(f"у {repo} нет ключа {env} — кладёт владелец в своём терминале: pantheon outside key {repo} {env}")
    try:
        S().pg_env(url)
    except S().Refused:   # текст отказа называет параметр адреса — у кривой строки это кусок ключа
        raise Refused(f"{env} проекта {repo} не разобрана: нужна postgresql://…, из параметров — только sslmode") from None
    return {env: url}


def handle(qdir, window, rid, req):
    if os.path.lexists(O.root("runs", rid + ".json")):
        O.log_event(id=rid, kind=KIND, event="refused", window=window, why="повтор ID — итог прежней заявки не тронут")
        return
    live, keys = {"id": rid, "qdir": qdir, "phase": "check"}, {}
    info = {"path": req["path"], **({"dry": True} if "dry" in req else {})}

    def phase(name):
        live["phase"] = name
        P.write_json(live_file(), live)

    phase("check")
    O.save_result(qdir, rid, {"kind": KIND, "state": "running", **info})
    lines = []
    try:
        repo, source = verified(req, window)
        info.update(repo=repo, sha=source[2])
        if "dry" in req:
            lines.append(f"проверено: {source[1]} = {source[6]} {source[2][:12]} ({len(source[3])} байт); база не тронута "
                         "(--dry-run)")
        else:
            keys = db_keys(repo)
            run = S().run_sql(P.STATE, keys[S().DB_ENV], source, lines.append, lambda t: O.redact(t, keys),
                              O.libpq_bins(), lambda: phase("apply"))
            lines.append(f"журнал: {run}")
        res = {"state": "done", "code": 0, "note": O.redact("\n".join(lines), keys)}
    except (Refused, S().Refused) as e:
        res = {"state": "failed", "why": O.redact(str(e), keys)}
    except Exception as e:   # текст чужого исключения может нести ключ — наружу только класс
        res = {"state": "failed", "why": f"сбой прохода ({type(e).__name__}): {fate(live['phase'])}"}
    O.save_result(qdir, rid, {"kind": KIND, **info, **res})
    O.log_event(id=rid, kind=KIND, event=res["state"], window=window, **info,
                **({"why": res["why"][:600]} if "why" in res else {"code": res["code"]}))
    os.unlink(live_file())


def fate(phase):
    return ("применена миграция или нет, неизвестно — до повтора проверь schema_migrations и схему" if phase == "apply"
            else "база не изменена, подай заново")


def recover():
    """Прежний проход убит: его заявке — итог, но не повтор."""
    if not os.path.lexists(live_file()):
        return
    live = P.read_json(live_file(), None)   # битый файл — без итога, но снять: иначе проход звали бы каждый тик
    rid = str(live.get("id")) if isinstance(live, dict) else ""
    if O.ID_RE.fullmatch(rid) and (P.read_json(O.root("runs", rid + ".json"), None) or {}).get("state") not in O.FINAL:
        why = f"проход прерван: {fate(live.get('phase'))}"
        O.save_result(live.get("qdir"), rid, {"kind": KIND, "state": "failed", "why": why})
        O.log_event(id=rid, kind=KIND, event="recovered", why=why)
        if live.get("phase") == "apply":
            P.alert_once("supabase-migrate", rid, f"pantheon supabase migrate: заявка {rid} — {why}", "pantheon-tick")
    os.unlink(live_file())


def cmd_pass():
    if in_claude():
        O.err("pantheon outside run --migrate-pass: только плановый проход, не из окна Claude Code")
        return 2
    with P.lock("outside-migrate", block=False) as got:
        if not got:
            return 0
        recover()
        for _ in range(ROUNDS):   # по одной: убитый заход не теряет остальные заявки
            todo = O.requests((KIND,), limit=1)
            if not todo:
                break
            handle(*todo[0][2:])
    return 0


def in_claude():
    return "CLAUDECODE" in os.environ or "CLAUDE_CODE_ENTRYPOINT" in os.environ


def main(rest):
    """`outside run --migrate-pass` — проход; остальное — аргументы `pantheon supabase`."""
    if rest == ["run", "--migrate-pass"]:
        return cmd_pass()
    if os.environ.get("PANTHEON_WINDOW"):
        return cmd_request(rest)
    if in_claude():
        print("pantheon supabase: из Claude Code миграцию подаёт только окно роли направления (заявкой плановому "
              "проходу); прямо её запускает владелец в своём терминале", file=sys.stderr)
        return 1
    return S().main(rest, P.STATE)
