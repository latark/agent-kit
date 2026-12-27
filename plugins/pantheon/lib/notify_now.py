"""`pantheon notify` — уведомление macOS сразу, с кодом доставки и учётом в политике (metis-0907, metis-0917).

  pantheon notify [--title Т] [--group Г] [--target ссылка] <текст>

Зовёт хук wait-owner («Окно ждёт вас»). Политика уведомлений его не задерживает: ни присутствие, ни тихие часы, ни
бюджет — сначала отправка, потом учёт, как у критичного (notify_critical): used в STATE/notify.json и строка
notify-log.jsonl с id = --group (без неё — «notify»). В учёт идёт только доставленное.

Код выхода: 0 — доставлено; 2 — неверный вызов; иначе код osascript (последнего пути), 124 — он завис, 127 — его нет;
причина по каждому пути — последней строкой stderr. Сбой учёта (замок занят, файл не пишется) — строка stderr и код
0: уведомление владелец уже видел.

Отправка здесь своя: P.notify() зовут проходы, которым код не нужен, и она его не возвращает. Проверку «это тест,
на экран не показывать» и запись в PANTHEON_NOTIFY_LOG делает по-прежнему P.notify().
"""
import os
import re
import subprocess
import sys

# P ставит загрузчик pantheon._attach до exec_module (см. tasknote.py).

__all__ = ["notify_cmd"]

LOCK_WAIT = 3  # секунд ждать замок «notify»: дольше хук не держим


def _run(args, timeout):
    """→ (код, причина): 124 — завис, 127 — не запустился."""
    try:
        r = subprocess.run(args, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return 124, f"завис, {timeout} с"
    except OSError as e:
        return 127, f"{type(e).__name__}: {e.strerror or e}"
    err = r.stderr or b""
    err = err.decode("utf-8", "replace") if isinstance(err, bytes) else err
    return r.returncode, f"код {r.returncode} {' '.join(err.split())[:120]}".strip()


def deliver(text, title, target=None, group=None):
    """→ (код, причина, показано ли). Аргументы программ — те же, что у P.notify()."""
    if os.environ.get("PANTHEON_NOTIFY_LOG"):
        P.notify(text, title=title, target=target, group=group)
        return 0, "", True
    if os.environ.get("PANTHEON_NO_NOTIFY") or os.environ.get("PANTHEON_DRYRUN") == "1" or P.notify_offscreen():
        P.notify(text, title=title, target=target, group=group)
        return 0, "", False
    text = " ".join(str(text).split())
    why = []
    tn = P._notifier()
    if tn:
        args = [tn, "-title", title, "-message", text, "-open", target or P.board_url()]
        if group:
            args += ["-group", "pantheon-" + re.sub(r"[^\w.-]", "_", group)[:60]]
        code, reason = _run(args, 15)
        if code == 0:
            return 0, "", True
        why.append("terminal-notifier: " + reason)
    esc = lambda s: s.replace("\\", "\\\\").replace('"', '\\"')
    code, reason = _run(["osascript", "-e", f'display notification "{esc(text)}" with title "{esc(title)}"'], 10)
    if code == 0:
        return 0, "", True
    why.append("osascript: " + reason)
    return code, "; ".join(why), False


def account(text, title, group=None):
    """Учесть показанное в политике. → причина сбоя или пустая строка."""
    try:
        with P.lock_wait("notify", LOCK_WAIT) as got:
            if not got:
                return "замок notify занят"
            pol = P.notify_policy()
            pol.critical(text, title, send=False, nid=group or "notify")
            pol.save()
    except Exception as e:  # учёт не должен превратить доставленное в «не доставлено»
        return f"{type(e).__name__}: {e}"
    return ""


def notify_cmd(rest):
    opts = {"--title": "Пантеон", "--group": None, "--target": None}
    words = []
    it = iter(rest)
    for a in it:
        if a in opts:
            v = next(it, None)
            if v is None:
                print(f"pantheon notify: после {a} нужно значение", file=sys.stderr)
                return 2
            opts[a] = v
        else:
            words.append(a)
    text = " ".join(words)[:300]
    if not text.strip():
        print("pantheon notify: пустой текст", file=sys.stderr)
        return 2
    code, why, shown = deliver(text, opts["--title"], opts["--target"], opts["--group"])
    if code:
        print(f"pantheon notify: не доставлено — {why}", file=sys.stderr)
        return code
    if shown:
        why = account(text, opts["--title"], opts["--group"])
        if why:
            print(f"pantheon notify: доставлено, но не учтено в журнале уведомлений — {why}", file=sys.stderr)
    return 0
