"""background(argv) — argv под `taskpolicy -b`: фоновый класс macOS, экономичные ядра и медленный диск (metis-0700).

Для qmd (update, embed, cleanup) и учёта метрик; прогоны шлюза так не запускать. taskpolicy меняет класс до запуска
команды, а в песочнице окна это запрещено: он выходит с кодом 70, и команда не идёт вовсе. Поэтому сначала проба на
/usr/bin/true; не вышло или taskpolicy нет (Linux) — argv без изменений: работа важнее класса. Подключает _attach."""
import subprocess

P = None  # модуль pantheon — ставит _attach
TASKPOLICY = "/usr/sbin/taskpolicy"
__all__ = ["background"]


def background(argv):
    try:
        ok = subprocess.run([TASKPOLICY, "-b", "/usr/bin/true"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, timeout=10).returncode == 0
    except (OSError, subprocess.SubprocessError):
        ok = False
    return [TASKPOLICY, "-b", *argv] if ok else list(argv)
