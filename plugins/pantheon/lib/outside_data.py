"""Копии данных проекта для сервера `pantheon outside serve` (metis-1443, вариант Б владельца 29.11).

Проект, чей dev-сервер читает данные из папки по переменной окружения (english-coach: EN_DATA_DIR), объявляет их в
файле владельца STATE/outside/env/<owner>__<repo>.data.toml — там же, где dev-ключи: окнам ролей и профилю прохода
эта папка закрыта, заявка роли источник не задаёт (её --env — только NEXT_PUBLIC_*). Формат:

    [[copy]]
    env = "EN_DATA_DIR"
    sqlite = "~/ai/life/english/english.db"

Перед запуском сервера проход снимает согласованную копию (VACUUM INTO из соединения mode=ro: оригинал не пишется,
строки из WAL попадают в копию) в TMPDIR сервера, в tmp/data/<имя>/<файл базы>, и ставит переменную на эту папку.
Копия живёт и гаснет вместе с TMPDIR сервера. Кривой файл или несъёмная копия — отказ заявки до запуска: сервер не
идёт ни на пустой базе, ни на настоящей. Грузит outside.sub_mod("data").
"""
import os
import re
import sqlite3
import urllib.parse

P = None
O = None


def set_core(p, o):
    global P, O
    P, O = p, o


DATA_ENV_RE = re.compile(r"[A-Z][A-Z0-9_]{0,60}")
DATA_MAX = 5                         # копий на проект
DATA_SUFFIX = ".data.toml"


def conf(repo):
    """Данные для копии сервера проекта repo (metis-1443, вариант Б владельца 29.11): файл
    env_dir()/<owner>__<repo>.data.toml — там же, где dev-ключи (кладёт владелец, окнам и профилю закрыт):
    [[copy]] env = "EN_DATA_DIR", sqlite = "~/путь/база.db". → ([(ИМЯ, настоящий путь базы)], причина отказа или None).
    Источник — только отсюда, не из заявки роли; путь — абсолютный или от ~/, без ссылок, обычный файл."""
    names = O.env_names(repo)
    text = O._env_file(names[0][:-len(".env")] + DATA_SUFFIX) if names else None
    if text is None:
        return [], None
    try:
        conf = P.tomllib.loads(text)
    except ValueError as e:
        return [], f"{names[0][:-4]}{DATA_SUFFIX}: не TOML ({e})"
    items = conf.get("copy") or []
    if not isinstance(items, list) or len(items) > DATA_MAX:
        return [], f"{DATA_SUFFIX}: copy — список до {DATA_MAX} записей [[copy]]"
    out = []
    for it in items:
        env, src = (it or {}).get("env"), (it or {}).get("sqlite")
        if not (isinstance(env, str) and DATA_ENV_RE.fullmatch(env)) or env in O.RESERVED_ENV \
                or env.startswith(O.RESERVED_ENV_PREFIX) or env in {e for e, _ in out}:
            return [], f"{DATA_SUFFIX}: env {str(env)[:40]} — заглавные буквы, цифры, _; не служебное и не дважды"
        if not isinstance(src, str):
            return [], f"{DATA_SUFFIX}: у {env} нет sqlite = \"путь к базе\""
        path = os.path.join(P.HOME, src[2:]) if src.startswith("~/") else src
        if not os.path.isabs(path) or ".." in src.split("/") or os.path.normpath(path) != os.path.realpath(path):
            return [], f"{DATA_SUFFIX}: {env}: путь {src} — абсолютный или от ~/, без ссылок и «..»"
        if not os.path.isfile(path):
            return [], f"{DATA_SUFFIX}: {env}: базы {src} нет"
        out.append((env, os.path.realpath(path)))
    return out, None


def copies(items, tmp):
    """Согласованные копии баз items в tmp/data/<имя>/ (VACUUM INTO из соединения только на чтение: оригинал не
    меняется, WAL учтён) → {ИМЯ: папка копии}. Сбой — RuntimeError: сервер не идёт ни на пустых, ни на настоящих данных."""
    out = {}
    for env, src in items:
        dst = os.path.join(tmp, "data", env.lower())
        os.makedirs(dst, mode=0o700, exist_ok=True)
        try:
            con = sqlite3.connect("file:" + urllib.parse.quote(src) + "?mode=ro", uri=True)
            try:
                con.execute("VACUUM INTO ?", (os.path.join(dst, os.path.basename(src)),))
            finally:
                con.close()
        except sqlite3.Error as e:
            raise RuntimeError(f"копия базы для {env} не снялась: {e}") from e
        out[env] = dst
    return out
