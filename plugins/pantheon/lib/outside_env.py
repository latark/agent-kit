"""`pantheon outside serve --env`: разбор и проверка пар ИМЯ=значение (metis-1277, metis-1482 п. 5; вынесено из outside.py, metis-1489).

NEXT_PUBLIC_* — публичные флаги сборки; имя сверх них — только объявленное проектом в SERVE_ENV_FILE коммита заявки,
значение — путь внутри worktree. Поведение и тексты отказов те же, что были в outside.py. Грузит outside.sub_mod("env");
в outside.py остались тонкие обёртки env_check, declared_env, path_env, split_env_args и константа SERVE_ENV_FILE.
"""
import os
import re

P = None
O = None


def set_core(p, o):
    global P, O
    P, O = p, o


ENV_NAME_RE = re.compile(r"NEXT_PUBLIC_[A-Z0-9_]+")   # metis-1277: --env — только публичные флаги сборки
ENV_VALUE_RE = re.compile(r"[ -~]{0,200}")           # печатный ASCII, без перевода строки и управляющих
ENV_MAX = 20
# metis-1482 п. 5: имя сверх NEXT_PUBLIC_* — только объявленное проектом в SERVE_ENV_FILE коммита заявки, значение —
# путь, realpath которого внутри worktree заявки (english-coach: EN_DATA_DIR — тестовая папка данных, а не живая база)
ENV_PATH_NAME_RE = re.compile(r"[A-Z][A-Z0-9_]{0,60}")
ENV_SECRETISH_RE = re.compile(r"KEY|SECRET|TOKEN|PASS|PWD|AUTH|CRED|PRIVATE|COOKIE|SESSION|SALT|DSN|CERT|DATABASE|DB_URL")
# имена, которые меняют загрузку кода или git и npm: путями из заявки их не ставим
ENV_PATH_DENY = {"BASH_ENV", "ENV", "ZDOTDIR"}
ENV_PATH_DENY_PREFIX = ("NODE_", "NPM_CONFIG_", "PYTHON", "GIT_", "NEXT_")


def env_path_name_why(k):
    """Имя переменной-пути (не NEXT_PUBLIC_*) → причина отказа или None. Объявление в SERVE_ENV_FILE не проверяет."""
    if not (isinstance(k, str) and ENV_PATH_NAME_RE.fullmatch(k)):
        return (f"--env {str(k)[:40]}: имя — NEXT_PUBLIC_* или имя-путь из {O.SERVE_ENV_FILE} проекта "
                "(заглавные буквы, цифры, _)")
    if ENV_SECRETISH_RE.search(k):
        return f"--env {k}: имя похоже на секрет — секреты через --env не идут (dev-ключи кладёт владелец)"
    if k in O.RESERVED_ENV or k.startswith(O.RESERVED_ENV_PREFIX) or k in ENV_PATH_DENY \
            or k.startswith(ENV_PATH_DENY_PREFIX):
        return f"--env {k}: служебное имя (окружение прохода, загрузка кода, git, npm) — через --env не ставится"
    return None


def env_check(env):
    """Пары --env заявки serve (dict ИМЯ → значение) → причина отказа или None (metis-1277). Имя — NEXT_PUBLIC_* или
    имя-путь (env_path_name_why); объявлено ли оно и куда ведёт путь — path_env (metis-1482)."""
    if not isinstance(env, dict) or len(env) > ENV_MAX:
        return f"env — не больше {ENV_MAX} пар ИМЯ=значение"
    for k, v in env.items():
        if not (isinstance(k, str) and ENV_NAME_RE.fullmatch(k)):
            why = env_path_name_why(k)
            if why:
                return why
        if not (isinstance(v, str) and ENV_VALUE_RE.fullmatch(v)):
            return f"--env {k}: значение — печатные ASCII до 200 знаков, без перевода строки"
    return None


def declared_env(text):
    """Текст SERVE_ENV_FILE (имя на строку, # — комментарий) → (множество имён, причина отказа или None)."""
    names = set()
    for i, ln in enumerate(text.splitlines(), 1):
        s = ln.split("#", 1)[0].strip()
        if not s:
            continue
        why = env_path_name_why(s)
        if why:
            return set(), f"{O.SERVE_ENV_FILE}:{i}: {why}"
        names.add(s)
    if len(names) > ENV_MAX:
        return set(), f"{O.SERVE_ENV_FILE}: не больше {ENV_MAX} имён"
    return names, None


def path_env(env, text, wt):
    """Пары --env сверх NEXT_PUBLIC_* (metis-1482 п. 5) → ({ИМЯ: realpath}, причина отказа или None). text — содержимое
    SERVE_ENV_FILE из коммита заявки (None — файла нет), wt — worktree заявки. Имя должно быть объявлено в файле;
    значение — путь (относительный — от wt), который есть и чей realpath строго внутри realpath(wt): ссылка наружу,
    «..» за корень и сам корень — отказ."""
    extra = {k: v for k, v in (env or {}).items() if not ENV_NAME_RE.fullmatch(k)}
    if not extra:
        return {}, None
    if text is None:
        return {}, (f"--env {sorted(extra)[0]}: в коммите нет файла {O.SERVE_ENV_FILE} — имена сверх NEXT_PUBLIC_* "
                    "проект объявляет в нём, по строке на имя")
    names, why = declared_env(text)
    if why:
        return {}, why
    top = os.path.realpath(wt)
    out = {}
    for k, v in sorted(extra.items()):
        why = env_path_name_why(k)
        if why:
            return {}, why
        if k not in names:
            return {}, f"--env {k}: имени нет в {O.SERVE_ENV_FILE} коммита — проект объявляет такие имена сам"
        if not v:
            return {}, f"--env {k}: значение — путь внутри worktree {top}"
        p = os.path.realpath(os.path.join(top, v))
        if p == top or not O.inside(p, [top]):
            return {}, f"--env {k}: {v} ведёт в {p} — вне worktree {top} (или ссылка наружу); только путь внутри неё"
        if not os.path.exists(p):
            return {}, f"--env {k}: {v} — такого пути в worktree {top} нет"
        out[k] = p
    return out, None


def split_env_args(args):
    """args без пар --env ИМЯ=значение → (args, dict пар, причина отказа или None)."""
    rest, pairs, i = [], {}, 0
    while i < len(args):
        if args[i] == "--env":
            if i + 1 >= len(args) or "=" not in args[i + 1]:
                return rest, pairs, "--env — ИМЯ=значение"
            k, _, v = args[i + 1].partition("=")
            pairs[k] = v
            i += 2
        else:
            rest.append(args[i])
            i += 1
    return rest, pairs, env_check(pairs)
