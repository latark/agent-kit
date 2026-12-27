#!/usr/bin/env python3
"""outside test и установленный Chrome владельца (metis-1650, lib/outside_browser.py).

Запуск: python3 -I plugins/pantheon/tests/test_outside_browser.py  (код выхода 0 — все прошли)
Проверяет: прогон, чья настройка Playwright поднимет установленный браузер (channel), — отказ до запуска с советом:
прямо, через вложенный скрипт, --config, --app и путь браузера в команде; channel в комментарии, свой Chromium,
--project, `cd …`, ссылка наружу копии и channel по условию — не отказ; полный Chromium (channel "chromium",
headless: false, metis-1665, `--headed`, metis-1666) — отказ, кроме firefox и webkit, а аргументы вложенному скрипту и
`--` учтены (metis-1672); профиль закрывает запуск установленных браузеров.
sandbox-exec подменён заглушкой, которая команду не исполняет: ни Playwright, ни браузер тест не запускает.
"""
import atexit
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from _py311 import PY311, mkroot  # noqa: E402,F401  pantheon.py — только на Python 3.11+

_ROOT = os.path.realpath(mkroot("outside-browser-"))
tempfile.tempdir = _ROOT
atexit.register(shutil.rmtree, _ROOT, True)

HOME = os.path.join(_ROOT, "home")
STATE = os.path.join(HOME, ".local", "state", "pantheon")
os.makedirs(STATE)
os.makedirs(os.path.join(HOME, "ai", "pantheon"))
for k in [k for k in os.environ if k.startswith(("PANTHEON_", "GIT_", "CLAUDE"))]:
    os.environ.pop(k)
os.environ.update({"HOME": HOME, "PANTHEON_STATE": STATE, "PANTHEON_HOME": os.path.join(HOME, "ai", "pantheon"),
                   "PANTHEON_NO_NOTIFY": "1", "PANTHEON_TEST": "1", "TMPDIR": _ROOT})
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "lib"))
import pantheon as P  # noqa: E402
O = P.outside_mod()

FAILS, TOTAL = [], [0]


def check(name, cond, extra=""):
    TOTAL[0] += 1
    print(("ok   " if cond else "FAIL ") + name + ("" if cond else f"  [{str(extra)[-800:]}]"))
    if not cond:
        FAILS.append(name)


REC = os.path.join(_ROOT, "calls")
FAKE = os.path.join(_ROOT, "fake-sandbox-exec")
with open(FAKE, "w") as fh:
    fh.write(f"#!{sys.executable}\nwith open({REC!r}, 'a') as fh:\n    fh.write('x\\n')\n")
os.chmod(FAKE, 0o755)
O.SANDBOX_EXEC = FAKE
O.HEAVY = None


def ncalls():
    try:
        with open(REC) as fh:
            return len(fh.read().splitlines())
    except OSError:
        return 0


RK = os.path.join(HOME, "projects", "e2e")
QD = os.path.join(_ROOT, "q")
os.makedirs(RK)
os.makedirs(QD)
N = [0]


def git(*args):
    r = subprocess.run(["git", "-C", RK, "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false",
                        *args], capture_output=True, text=True)
    assert r.returncode == 0, (args, r.stderr)


git("init", "-q", "-b", "feat")
git("remote", "add", "origin", "git@github.com:latark/e2e.git")
CFG = "playwright.config.ts"
CHROME = 'export default defineConfig({ use: { headless: true, channel: "chrome" } });\n'
OWN = "export default defineConfig({ use: { headless: true } });\n"


def run(files, scripts=None, app=None, links=()):
    """Коммит с одними этими файлами → (итог run_test --script e2e, запускалась ли команда)."""
    for name in os.listdir(RK):
        if name != ".git":
            p = os.path.join(RK, name)
            shutil.rmtree(p) if os.path.isdir(p) and not os.path.islink(p) else os.remove(p)
    pkg = json.dumps({"name": "e", "scripts": scripts or {"e2e": "playwright test"}})
    for name, text in {os.path.join(app or "", "package.json"): pkg, **files}.items():
        p = os.path.join(RK, name)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as fh:
            fh.write(text)
    for name, to in links:
        os.symlink(to, os.path.join(RK, name))
    git("add", "-A")
    git("commit", "-q", "--allow-empty", "-m", "c")
    N[0] += 1
    n0 = ncalls()
    res = O.run_test(f"20261227-{N[0]:06d}-abcdef", RK, "e2e", "metis-l", QD, [RK], app=app) or {}
    return res, ncalls() > n0


def refused(name, says, *a, **kw):
    res, ran = run(*a, **kw)
    why = res.get("why") or ""
    check(f"отказ до запуска: {name}", res.get("state") == "failed" and not ran and says in why
          and "headless shell" in why and "прогон не начат" in why, (res, ran))


def passes(name, *a, **kw):
    res, ran = run(*a, **kw)
    check(f"не отказ: {name}", ran and res.get("state") == "done", (res, ran))


refused("channel chrome в playwright.config.ts", f'{CFG} — channel: "chrome"', {CFG: CHROME})
refused("msedge-beta, ключ в кавычках", 'channel: "msedge-beta"', {"playwright.config.js": "x({ 'channel': 'msedge-beta' })"})
refused("вложенный скрипт", CFG, {CFG: CHROME},
        {"e2e": "pnpm run build && npm -s run pw", "build": "true", "pw": "playwright test a"})
refused("--config", "e2e/pw.ts", {CFG: OWN, "e2e/pw.ts": CHROME}, {"e2e": "playwright test --config=e2e/pw.ts"})
refused("-c", "e2e/pw.ts", {CFG: OWN, "e2e/pw.ts": CHROME}, {"e2e": "playwright test -c e2e/pw.ts"})
refused("--app: настройка в папке приложения", f"web/{CFG}", {f"web/{CFG}": CHROME}, app="web")
refused("channel после строки с // и комментария с кавычкой", CFG,
        {CFG: 'x({ u: "http://a", /* " */ channel: "chrome" })'})
refused("путь браузера в команде", "/Applications/Google Chrome.app", {},
        {"e2e": "/Applications/Google\\ Chrome.app/Contents/MacOS/Google\\ Chrome --headless"})

passes("свой Chromium Playwright", {CFG: OWN})
passes("channel только в комментариях", {CFG: '// channel: "chrome"\n/* channel:\n "chrome", channel: "chrome" */\n' + OWN})
passes("channel по условию", {CFG: 'x({ channel: process.env.CI ? undefined : "chrome" })'})
for _name, _text in (
        ("спред тернарного", 'x({ use: { ...(process.env.CI ? { channel: "chrome" } : {}) } })'),
        ("ветка «иначе»", 'x({ use: process.env.CI ? {} : { headless: true, channel: "chrome" } })'),
        ("&&", 'x({ use: { ...(process.env.CI && { channel: "chrome" }) } })'),
        ("массив projects", 'x({ projects: [...(process.env.CI ? [{ use: { channel: "chrome" } }] : [])] })'),
        ("блок if", 'if (process.env.CI) {\n  a();\n  c.use = { channel: "chrome" };\n}'),
        ("headless: false по условию", 'x({ use: process.env.CI ? {} : { headless: false } })')):
    passes(f"под условием: {_name}", {CFG: _text})
refused("условие у соседнего поля", CFG, {CFG: 'x({ retries: process.env.CI ? 2 : 0, use: { channel: "chrome" } })'})
refused("условие в выражении выше, без точки с запятой", CFG,
        {CFG: 'const port = process.env.PORT || 3000\nexport default x({ use: { channel: "chrome" } })'})
refused("?. и знак условия в строке — не условие", CFG, {CFG: 'x(a?.b + "?" + f({ channel: "chrome" }))'})
refused("условие внутри соседних скобок — не наше", CFG, {CFG: 'x(f(a || b)({ channel: "chrome" }))'})
refused("второй channel без условия", CFG,
        {CFG: 'x({ a: process.env.CI ? { channel: "msedge" } : {}, use: { channel: "chrome" } })'})
_EXP = 'module.exports = { use: { channel: "chrome" } }'
refused("module.exports после блока if без точки с запятой", CFG, {CFG: "if (process.env.CI) { a() }\n" + _EXP})
passes("под условием: module.exports после if без скобок", {CFG: "if (process.env.CI) " + _EXP})
passes("под условием: module.exports внутри блока if", {CFG: "if (process.env.CI) {\n  " + _EXP + "\n}"})
passes("под условием: module.exports после else", {CFG: "if (process.env.CI) {}\nelse\n" + _EXP})
for _text, _says in (('x({ channel: "chromium" })', 'channel: "chromium"'),
                     ("x({ use: { headless: false } })", "headless: false")):
    refused(f"полный Chromium: {_says}", f"{CFG} — {_says}, Playwright поднимет полный Chromium", {CFG: _text})
refused("--headed", "команда — playwright test --headed, Playwright поднимет полный Chromium", {CFG: OWN},
        {"e2e": "playwright test --headed"})
refused("--headed без настройки, через вложенный скрипт", "--headed", {},
        {"e2e": "pnpm run pw", "pw": "playwright test a --headed"})
refused("--headed рядом с channel — причина настройки", f'{CFG} — channel: "chrome"', {CFG: CHROME},
        {"e2e": "playwright test --headed"})
passes("--project решает браузер", {CFG: CHROME}, {"e2e": "playwright test --project=own"})
passes("--headed с --project", {CFG: OWN}, {"e2e": "playwright test --headed --project=firefox"})
# metis-1672: другой движок — не полный Chromium
_HD = {"e2e": "playwright test --headed"}
for _name, _text in (("browserName firefox", 'x({ use: { browserName: "firefox" } })'),
                     ("defaultBrowserType webkit", "x({ use: { defaultBrowserType: 'webkit' } })"),
                     ("devices Firefox и Safari",
                      'x({ projects: [{ use: { ...devices["Desktop Firefox"] } }, { use: devices["iPhone 15"] }] })'),
                     ("browserName выражением", "x({ use: { browserName: process.env.B } })")):
    passes(f"--headed: {_name}", {CFG: _text}, _HD)
passes("headless: false у firefox", {CFG: 'x({ use: { browserName: "firefox", headless: false } })'})
passes("--headed --browser=firefox", {CFG: OWN}, {"e2e": "playwright test --headed --browser=firefox"})
passes("--headed --browser webkit", {}, {"e2e": "playwright test --browser webkit --headed"})
for _name, _text in (("firefox и chromium",
                      'x({ projects: [{ use: devices["Desktop Firefox"] }, { use: devices["Desktop Chrome"] }] })'),
                     ("browserName chromium", 'x({ use: { browserName: "chromium" } })'),
                     ("firefox только в комментарии", '// browserName: "firefox"\n' + OWN)):
    refused(f"--headed: {_name}", "playwright test --headed", {CFG: _text}, _HD)
refused("--headed --browser=chromium", "--headed", {CFG: 'x({ use: { browserName: "firefox" } })'},
        {"e2e": "playwright test --headed --browser=chromium"})
refused("channel chrome рядом с firefox — отказ прежний", 'channel: "chrome"',
        {CFG: 'x({ projects: [{ use: { browserName: "firefox" } }, { use: { channel: "chrome" } }] })'})
# metis-1672: аргументы вложенному скрипту
for _pm, _sep in (("npm run", " --"), ("npm -s run", " --"), ("pnpm run", ""), ("yarn", ""), ("pnpm run", " --")):
    passes(f"{_pm} pwh{_sep} --project=ff", {CFG: OWN},
           {"e2e": f"{_pm} pwh{_sep} --project=ff", "pwh": "playwright test --headed"})
passes("--project через два скрипта", {CFG: CHROME},
       {"e2e": "npm run a -- --project=ff", "a": "pnpm run pw", "pw": "playwright test"})
passes("--project после имени теста с точкой с запятой", {CFG: CHROME},
       {"e2e": "npm run pw -- -g 'a; b' --project=ff", "pw": "playwright test"})
refused("--project соседней команде — не наш", CFG, {CFG: CHROME},
        {"e2e": "npm run pw && npm run o -- --project=ff", "pw": "playwright test", "o": "true"})
refused("скрипт с --project и без него — отказ по второму", CFG, {CFG: CHROME},
        {"e2e": "npm run pw -- --project=ff && npm run pw", "pw": "playwright test"})
refused("npm без ` -- ` ключ себе и берёт", CFG, {CFG: CHROME},
        {"e2e": "npm run pw --project=ff", "pw": "playwright test"})
refused("--headed вложенному скрипту", "--headed", {CFG: OWN}, {"e2e": "npm run pw -- --headed", "pw": "playwright test"})
passes("скрипт зовёт себя с новым аргументом", {CFG: OWN}, {"e2e": "npm run b -- x", "b": "npm run b -- x"})
# metis-1672: после `--` и внутри кавычек — не ключ
passes("--headed после --", {CFG: OWN}, {"e2e": "playwright test -- --headed"})
passes("pnpm отдаёт -- скрипту: --headed не ключ", {CFG: OWN},
       {"e2e": "pnpm run pw -- --headed", "pw": "playwright test"})
passes("--headed в имени теста", {CFG: OWN}, {"e2e": 'playwright test -g "a --headed b"'})
passes("cd: папка настройки неизвестна", {CFG: CHROME, f"web/{CFG}": OWN}, {"e2e": "cd web && playwright test"})
passes("cd: вложенный скрипт — другой папки", {CFG: CHROME}, {"e2e": "cd web && pnpm run pw", "pw": "playwright test"})
passes("первая настройка — та, что берёт Playwright", {CFG: OWN, "playwright.config.js": CHROME})
passes("скрипт без Playwright рядом с такой настройкой", {CFG: CHROME}, {"e2e": "vitest run"})
passes("скрипты зовут друг друга по кругу", {CFG: OWN}, {"e2e": "pnpm run b", "b": "pnpm run e2e"})
with open(os.path.join(_ROOT, "out.ts"), "w") as _fh:
    _fh.write(CHROME)
passes("настройка ссылкой наружу копии не читается", {}, links=[(CFG, os.path.join(_ROOT, "out.ts"))])

res, ran = run({CFG: OWN}, {"other": "true"})
check("нет скрипта — прежняя причина, без запуска", res.get("state") == "failed" and not ran
      and "нет скрипта" in (res.get("why") or ""), res)

# страховка: чего отказ не увидел, то закрывает профиль — ошибка запуска вместо падения с окном. Имена держит тест
for label, ports in (("профиль", ()), ("профиль с ключами", (5432,))):
    deny = next((x for x in O.profile_text((), ports).split("\n(") if x.startswith("deny process-exec")), "")
    for app in ("Google Chrome", "Google Chrome Beta", "Google Chrome Dev", "Google Chrome Canary",
                "Microsoft Edge", "Microsoft Edge Beta", "Microsoft Edge Dev", "Microsoft Edge Canary"):
        check(f"{label}: запуск {app} закрыт", f'(literal "/Applications/{app}.app/Contents/MacOS/{app}")' in deny, deny)
    check(f"{label}: launchctl и open закрыты по-прежнему",
          '"/bin/launchctl"' in deny and '"/usr/bin/open"' in deny, deny)

print(f"{TOTAL[0] - len(FAILS)} из {TOTAL[0]} прошли")
sys.exit(1 if FAILS else 0)
