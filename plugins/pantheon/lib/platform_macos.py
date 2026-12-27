"""Слой платформы Пантеона для macOS (решение 0155): всё, что зависит от системы, — здесь.

setup.py ходит к системе только через этот модуль: launchd, sandbox-exec, Связка ключей и текст про
уведомления. Другая платформа получит свой модуль с теми же функциями. Только стандартная библиотека.
"""
import os
import subprocess

NOTIFY_HELP = (
    "Чтобы уведомления Пантеона показывались: Системные настройки → Уведомления → terminal-notifier → "
    "«Разрешить уведомления» (стиль «Оповещения» или «Баннеры»). Пока terminal-notifier ни разу ничего не показал, "
    "в списке его нет: запустите `terminal-notifier -message проверка` и вернитесь в настройки. "
    "По шагам — README agent-kit, раздел «Установка на новый Mac»."
)


def is_macos():
    import platform
    return platform.system() == "Darwin"


def _run(argv, **kw):
    return subprocess.run(argv, capture_output=True, text=True, timeout=kw.pop("timeout", 600), **kw)


def launchd_bootstrap(plist, uid=None):
    uid = os.getuid() if uid is None else uid
    return _run(["launchctl", "bootstrap", f"gui/{uid}", plist])


def launchd_bootout(label, uid=None):
    uid = os.getuid() if uid is None else uid
    return _run(["launchctl", "bootout", f"gui/{uid}/{label}"])


def sandbox_exec(profile, argv, **kw):
    """Запуск argv под профилем песочницы (файл профиля). → CompletedProcess."""
    return _run(["sandbox-exec", "-f", profile, *argv], **kw)


def keychain_has(service):
    """Есть ли в Связке ключей запись службы. Значение не читается (нет флагов -w и -g)."""
    r = _run(["security", "find-generic-password", "-s", service])
    return r.returncode == 0


def keychain_add(service, account, secret):
    """Новая запись Связки ключей (без -U: существующую не перезаписывает). → (ok, причина). Секрет уходит в
    `security -i` через stdin, а не в argv (argv виден в `ps`); после добавления запись проверяется, потому что
    `security -i` на ошибке команды может выйти с кодом 0. В причину идёт последняя строка stderr."""
    if not secret or any(ch.isspace() or ch in "\"'\\" for ch in secret):
        return False, "секрет не годится для передачи через stdin"
    cmd = f'add-generic-password -s "{service}" -a "{account}" -w "{secret}"\n'
    try:
        r = _run(["security", "-i"], input=cmd, timeout=60)
        has = keychain_has(service) if r.returncode == 0 else False
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, type(e).__name__
    if r.returncode != 0:
        return False, ((r.stderr or "").strip().splitlines() or [f"security: код {r.returncode}"])[-1]
    if not has:
        return False, ((r.stderr or "").strip().splitlines() or ["запись не появилась в Связке ключей"])[-1]
    return True, ""
