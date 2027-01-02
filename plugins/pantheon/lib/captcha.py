"""Капча на странице Харона (metis-0077): уведомление владельцу и показ вкладки по его команде.

Решение владельца 15.10: капчу решает только он. Харон её не трогает (действия на странице с капчей — отказ, lib/
browser.py) и окно вперёд не выводит. Вкладку показывает `pantheon browser show НОМЕР` — запускает владелец сам в своём
терминале; из Claude Code — отказ. Кнопки в уведомлении нет: notify умеет только открыть ссылку (-open), не команду.

Признаки узкие (ложное срабатывание хуже пропуска) и все перечислены в JS ниже:
- страница проверки Google (google.*, путь /sorry/) и Яндекса (yandex.*, ya.ru, путь /showcaptcha);
- видимый фрейм reCAPTCHA (anchor, bframe), hCaptcha (frame=checkbox или challenge), Яндекс SmartCaptcha (checkbox,
  advanced), пока поле ответа пустое; невидимые (size=invisible) и пройденные — не капча. Turnstile не ловим: он часто
  проходит сам. Фрейм должен хотя бы частью быть в видимой области окна (перекрывающий страницу — в ней): капча формы
  далеко внизу чтению и действиям не мешает; перед действием цель прокручивается в вид, и капча рядом с ней видна.
Проверяются чтение (read) и действия; open, eval и net страницу на капчу не проверяют.

Уведомление — одно на вкладку и сайт (запись STATE/browser/captcha/<номер>.json), сразу, без тихих часов; в нём только
домен. Запись убирается, когда чтение того же сайта капчи не нашло, — следующая капча уведомит снова.
"""
import contextlib
import hashlib
import json
import os
import re
import subprocess

B = None                                      # globals() lib/browser.py — ставит bind
APPS = {"chrome": "Google Chrome", "comet": "comet".capitalize()}
MARKS = frozenset(("google-sorry", "yandex-page", "recaptcha", "hcaptcha", "smartcaptcha"))
ID_RE = re.compile(r"[0-9a-f]{8}")
JS = r"""(() => { /*charon-captcha*/
const h = location.hostname, p = location.pathname;
if (/(^|\.)google\.(com|ru|com\.[a-z]{2}|[a-z]{2})$/.test(h) && p.startsWith('/sorry/')) return 'google-sorry';
if (/(^|\.)(yandex\.(ru|com|by|kz|com\.tr)|ya\.ru)$/.test(h) && /^\/showcaptcha(\/|$)/.test(p)) return 'yandex-page';
const empty = n => ![...document.querySelectorAll('[name="' + n + '"]')].some(x => x.value);
const seen = f => { const r = f.getBoundingClientRect(), s = getComputedStyle(f);
  return r.width >= 100 && r.height >= 60 && r.right > 0 && r.left < innerWidth && r.bottom > 0 && r.top < innerHeight
    && s.visibility !== 'hidden'
    && s.display !== 'none' && s.opacity !== '0'; };
for (const f of document.querySelectorAll('iframe[src]')) {
  let u; try { u = new URL(f.src); } catch (e) { continue; }
  let kind = '', field = '';
  if (/^(www\.google\.com|www\.recaptcha\.net)$/.test(u.hostname) && /^\/recaptcha\/(api2|enterprise)\/(anchor|bframe)$/.test(u.pathname)
      && u.searchParams.get('size') !== 'invisible') { kind = 'recaptcha'; field = 'g-recaptcha-response'; }
  else if (/(^|\.)hcaptcha\.com$/.test(u.hostname) && /frame=(checkbox|challenge)/.test(u.hash)
      && !/size=invisible/.test(u.hash)) { kind = 'hcaptcha'; field = 'h-captcha-response'; }
  else if (u.hostname === 'smartcaptcha.yandexcloud.net' && /^\/(checkbox|advanced)/.test(u.pathname)) {
    kind = 'smartcaptcha'; field = 'smart-token'; }
  if (kind && seen(f) && empty(field)) return kind;
}
return ''; })()"""


def bind(browser_globals):
    global B
    B = browser_globals


def record(cid):
    return B["root"]("captcha", cid + ".json")


def load(cid):
    try:
        with open(record(cid), encoding="utf-8") as fh:
            rec = json.load(fh)
    except (OSError, ValueError):
        return None
    return rec if isinstance(rec, dict) else None


def tabs(browser):
    """{session: targetId} вкладок демона; общая вкладка — ключ None."""
    st = B["call"](browser, "/health")
    st = st if isinstance(st, dict) else {}
    out = {x.get("session"): x.get("targetId") for x in st.get("sessions") or [] if isinstance(x, dict)}
    out[None] = (st.get("work") or {}).get("targetId")
    return out, "sessions" in st


def tab_of(browser, win):
    """targetId вкладки окна; "" — демон его не сказал."""
    try:
        all_tabs, per_session = tabs(browser)
    except B["Fail"]:
        return ""
    return str(all_tabs.get(B["session_of"](win) if per_session else None) or "")


def note(browser, win, task, host, mark):
    """mark — ответ JS: не строка из MARKS и не "" — не проверяли; "" — капчи нет, запись убрать; вид — уведомить,
    если на эту вкладку и сайт ещё не уведомляли. → строка для итога заявки или ""."""
    site = B["site_word"](host)
    cid = hashlib.sha256(f"{browser}|{win or '-'}|{site}".encode()).hexdigest()[:8]
    if mark == "":
        with contextlib.suppress(OSError):
            os.unlink(record(cid))
    if not isinstance(mark, str) or mark not in MARKS:
        return ""
    tab = tab_of(browser, win)
    old = load(cid)
    if old is None or old.get("tab") != tab:
        with contextlib.suppress(OSError):
            os.makedirs(os.path.dirname(record(cid)), exist_ok=True)
            with open(record(cid), "w", encoding="utf-8") as fh:
                json.dump({"browser": browser, "tab": tab, "site": site}, fh)
        notify(browser, task, site, cid if tab else None)
    return (f"капча на {site} — Харон её не трогает, владельцу отправлено уведомление; повторите позже ту же команду "
            "с --here или без перехода на другой адрес")


def notify(browser, task, site, cid):
    P, app, title = B["P"], APPS[browser], ""
    if task:
        with contextlib.suppress(Exception):
            title = P._task_head(task) or ""
    text = (f"Капча на {site}: пройдите её сами в {app}."
            + (f" Показать вкладку — в терминале: pantheon browser show {cid}." if cid else "")
            + (f" Задача {task}" + (f" — {title}" if title else "") + "." if task else ""))
    with contextlib.suppress(Exception):
        P.notify(text, "Харон: капча", group=f"captcha-{cid or site}")


def guard(browser, win, task, host, mark, what):
    """Действие на странице с капчей — отказ до нажатий и ввода."""
    line = note(browser, win, task, host, mark)
    if line:
        raise B["Refuse"](f"{what}: {line}; действия нет")


def cmd_show(args):
    """Владелец: вывести вперёд вкладку с капчей — только её."""
    err = B["err"]
    who = B["P"]._plugin_map_mod("owner_tty")
    if who.by_agent():
        err(f"pantheon browser show: только владелец в своём терминале, не из Claude Code, Codex или Kimi. {who.HINT}")
        return 2
    if len(args) != 1 or not ID_RE.fullmatch(args[0]):
        err("pantheon browser show НОМЕР — номер из уведомления о капче")
        return 2
    rec = load(args[0]) or {}
    browser, tab = rec.get("browser"), rec.get("tab")
    if browser not in B["BROWSERS"] or not tab:
        err(f"pantheon browser show: капчи {args[0]} нет (уже пройдена?)")
        return 1
    try:
        if tab not in tabs(browser)[0].values():
            err(f"pantheon browser show: вкладки с капчей в {APPS[browser]} больше нет")
            return 1
        out = B["call"](browser, "/cmd", {"method": "Target.activateTarget", "params": {"targetId": tab}})
    except B["Fail"] as e:
        err(f"pantheon browser show: {e}")
        return 1
    if isinstance(out, dict) and out.get("error"):
        err(f"pantheon browser show: вкладка не показана: {str(out['error'])[:300]}")
        return 1
    try:   # activateTarget выбирает вкладку и окно; само приложение поднимает open
        ok = subprocess.run(["open", "-a", APPS[browser]], env=who.clean_env(), capture_output=True, timeout=15).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        ok = False
    if not ok:
        err(f"pantheon browser show: вкладка выбрана, но {APPS[browser]} не поднялся — переключитесь на него сами")
        return 1
    print(f"показана вкладка с капчей на {rec.get('site')} в {APPS[browser]}")
    return 0
