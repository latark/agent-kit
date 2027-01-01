"""Кто зовёт команду «только владелец в своём терминале» — владелец или агент (metis-1718).

Метки CLAUDECODE и CLAUDE_CODE_ENTRYPOINT ставит сессия Claude, но их наследует и терминал, открытый из неё: `open -a iTerm`
передаёт своё окружение, и метку получают все вкладки. Поэтому при этих метках решает не окружение, а кто запустил команду:
цепочка процессов вверх до /usr/bin/login (его ставит вкладка Terminal и iTerm) должна состоять только из оболочек и самой
команды. Есть в ней что-то ещё (claude, codex, node, script, tmux), login не нашёлся или ps не ответил — считаем агентом.
Метки роли, Codex и Kimi — всегда агент. Это защита от ошибок агента, а не от намеренного обхода. Модуль-лист: ядро не импортирует.
clean_env() — окружение для `open -a`: программа, запущенная из сессии агента, его меток не получает.
"""
import os
import subprocess

SOFT = ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT")   # могли достаться терминалу по наследству
HARD = ("PANTHEON_ROLE", "PANTHEON_SESSION", "CODEX_THREAD_ID", "CODEX_SESSION_ID", "CODEX_TOOL_CALL_ID", "CODEX_SANDBOX",
        "KIMI_CODE_SESSION_ID")
SHELLS = ("sh", "bash", "zsh", "fish", "dash", "env", "pantheon")
HINT = "Если вы сами в терминале — закройте его полностью и откройте заново: он запущен из сессии Claude, Codex или Kimi и хранит её метку."


def clean_env():
    return {k: v for k, v in os.environ.items() if k not in SOFT + HARD}


def table():
    """{pid: (ppid, имя)} всех процессов; {} — ps не ответил."""
    try:
        r = subprocess.run(["/bin/ps", "-axo", "pid=,ppid=,comm="], capture_output=True, text=True, errors="replace", timeout=10)
    except (OSError, subprocess.SubprocessError):
        return {}
    rows = [line.split(None, 2) for line in r.stdout.splitlines()] if r.returncode == 0 else []
    return {int(x[0]): (int(x[1]), x[2]) for x in rows if len(x) == 3 and x[0].isdigit() and x[1].isdigit()}


def own_tab(procs, pid):
    """От pid вверх до login — только оболочки и Python самой команды."""
    seen = set()
    while pid in procs and pid not in seen:
        seen.add(pid)
        pid, comm = procs[pid]
        name = os.path.basename(comm.strip()).lstrip("-").lower()
        if name == "login":
            return True
        if name not in SHELLS and not name.startswith("python"):
            return False
    return False


def by_agent():
    """Команду позвал агент (True) или владелец из своей вкладки (False)."""
    if any(k in os.environ for k in HARD):
        return True
    return any(k in os.environ for k in SOFT) and not own_tab(table(), os.getpid())
