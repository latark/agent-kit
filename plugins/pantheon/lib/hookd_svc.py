"""Служба hookd плановым проходом: запуск установщика guard и сверка «всё совпало» (metis-0845, metis-1629 пункт 13).
Решение «ставить ли» — _hookd_sync в lib/pantheon.py.

Установщик идёт своей группой процессов. По таймауту её гасит сам проход; убит проход (SIGKILL, выключение службы
тика) — гасит следящий процесс: /bin/sh в своей сессии ждёт конца трубы, пишущий конец которой держит только проход.
Тесты: test_svc_hookd.py.
"""
import contextlib
import os
import signal
import subprocess

# P — модуль pantheon: его ставит загрузчик pantheon._attach до выполнения файла, «P = None» здесь затёр бы его.

__all__ = ["_hookd_install", "_hookd_pin_id", "_hookd_settled"]
WATCH = 'read -r pg && { read -r _; kill -9 "-$pg"; }'  # вторая read кончается, только когда прохода больше нет


@contextlib.contextmanager
def _orphan_watch():
    """Следящий процесс: отдаёт функцию «следи за группой pid». Обычный выход снимает его раньше, чем закрывает трубу, —
    группу, которая уже кончилась, он не трогает."""
    r, w = os.pipe()  # не наследуется: у установщика пишущего конца нет
    try:
        try:
            g = subprocess.Popen(["/bin/sh", "-c", WATCH], stdin=r, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, start_new_session=True)
        finally:
            os.close(r)
        try:
            yield lambda pid: os.write(w, f"{pid}\n".encode())
        finally:
            g.kill()
            g.wait()
    finally:
        os.close(w)


def _hookd_install(inst):
    """`hookd-install.sh --no-probe` → (код, причина). Своя группа процессов: по таймауту гасится вся (sh, cc, codesign,
    launchctl), а не один /bin/sh — брошенная сборка дописывала бы pantheon-hookd уже после отбоя (metis-0845)."""
    try:
        with _orphan_watch() as watch:
            return _run(inst, watch)
    except OSError as e:
        return type(e).__name__, str(e)


def _run(inst, watch):
    limit = P.HOOKD_INSTALL_TIMEOUT
    p = subprocess.Popen(["/bin/sh", inst, "--no-probe"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                         env=P._hookd_env(), stdin=subprocess.DEVNULL, start_new_session=True)
    try:
        watch(p.pid)
        out, err = p.communicate(timeout=limit)
        return p.returncode, P._last_line(err, out)
    except BaseException as e:
        with contextlib.suppress(OSError):
            os.killpg(p.pid, signal.SIGKILL)  # pid группы = pid sh; sh ещё не дождались — номер не переиспользован
        with contextlib.suppress(subprocess.TimeoutExpired):
            p.communicate(timeout=10)
        if not isinstance(e, subprocess.TimeoutExpired):
            raise
        return "timeout", f"не уложился в {limit} с"


def _hookd_pin_id():
    """Время записи pantheon-hookd.hooks (нс) или None: установщик переписывает файл при каждой установке."""
    try:
        return os.stat(os.path.join(P.HOOKD_DIR, "bin", "pantheon-hookd.hooks")).st_mtime_ns
    except OSError:
        return None


def _hookd_settled(ver, inst, st, cur):
    """Всё совпало, ставить нечего. Прошлая установка упала уже после пересборки — тревога о доступе, которую она не
    дала. pantheon-hookd.hooks с тех пор переписан — поставил владелец своей установкой с пробой доступа, и без сбоя
    метку сменил тоже он: просто запомнить (metis-1629)."""
    pin = _hookd_pin_id()
    if "failed_tree" in st and "sum" in st and st.get("failed_pin", pin) == pin:
        P._hookd_tcc(ver, inst, st["sum"], cur)
    new = {k: v for k, v in st.items() if not k.startswith("failed_")} | {"sum": cur}
    if new != st:
        P.write_json(P.path("svc-hookd.json"), new)
    P.clear_once("svc-hookd")
