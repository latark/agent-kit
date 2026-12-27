"""Установленный браузер владельца в прогоне `pantheon outside test` (metis-1650). Грузит outside.sub_mod("browser").

Профиль прогона закрывает LaunchServices (metis-1291), и Google Chrome.app на старте падает SIGABRT: Playwright с
`channel: "chrome"` поднимает его заново на каждый тест, и у владельца — пачка окон macOS о сбое. Два рубежа:
- refusal — понятный отказ до запуска, когда по команде и настройке Playwright видно, что поднимется APPS. Только при
  уверенности: `--project` (браузер решает выбранный проект) и channel по условию не судим;
- APPS в запрете process-exec профиля (outside.profile_text) — для всего, чего refusal не увидел (channel в самих
  тестах, turbo, `cd …`, сервер): запуск браузера — обычная ошибка теста, без падения и окна.
Свой Chromium Playwright (без channel) — не APPS, его не трогаем. Ядро зовётся через O (lib/outside.py)."""
import os
import re

P = None
O = None

CONFIG_MAX = 256 * 1024
APPS = tuple(f"/Applications/{x}.app/Contents/MacOS/{x}" for x in (
    "Google Chrome", "Google Chrome Beta", "Google Chrome Dev", "Google Chrome Canary",
    "Microsoft Edge", "Microsoft Edge Beta", "Microsoft Edge Dev", "Microsoft Edge Canary"))
CONFIGS = tuple(f"playwright.config.{x}" for x in ("ts", "js", "mts", "mjs", "cts", "cjs"))
# вложенный скрипт: «pnpm run e2e», «npm -s run e2e», «yarn e2e»; с --filter, -C имя не узнаём — не судим
NESTED = re.compile(r"\b(?:pnpm|npm|yarn|bun)\s+(?:(?:run|-s|--silent)\s+)*([\w:.-]+)")
CD = re.compile(r"\bcd\s")
PLAYWRIGHT = re.compile(r"\bplaywright\s+test\b([^&|;\n]*)")
CONFIG_ARG = re.compile(r"(?:^|\s)(?:-c|--config)[\s=]+[\"']?([^\s\"']+)")
# строка — группа 1 (остаётся как есть), комментарий вырезается: шаблон Playwright несёт channel в комментарии
COMMENT = re.compile(r"""("(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'|`(?:\\.|[^`\\])*`)|//[^\n]*|/\*.*?\*/""", re.S)
CHANNEL = re.compile(r"""\bchannel["']?\s*:\s*(["'`])((?:chrome|msedge)(?:-(?:beta|dev|canary))?)\1""")
ADVICE = ("Под sandbox-exec он падает на старте, и у владельца — окна о сбое. Что делать: убери channel — Playwright "
          "возьмёт свой chromium headless shell (`playwright install --only-shell chromium`); нужен именно "
          "установленный браузер — гоняй e2e не через outside, а в CI или в выкладке проекта")


def set_core(p, o):
    global P, O
    P, O = p, o


def bodies(cwd, line):
    """Тексты команд: line и тела скриптов package.json папки cwd, которые она зовёт (каждый — один раз)."""
    scripts, seen, out, todo = O._scripts(O._pkg(cwd)), set(), [], [line.split("  # ")[0]]
    while todo:
        out.append(todo.pop())
        for name in () if CD.search(out[-1]) else NESTED.findall(out[-1]):   # после cd скрипты — другой папки
            if name not in seen and isinstance(scripts.get(name), str):
                seen.add(name)
                todo.append(scripts[name])
    return out


def config_channel(d, cwd, args):
    """(файл от корня копии, channel) настройки Playwright, которую возьмёт `playwright test args` в cwd; иначе None.
    Читается только обычный файл внутри копии d."""
    m, top = CONFIG_ARG.search(args), os.path.realpath(d)
    for name in (m[1],) if m else CONFIGS:
        path = os.path.realpath(os.path.join(cwd, name))
        text = O._small(path, CONFIG_MAX) if O.inside(path, [top]) else None
        if text is None:
            continue
        hit = CHANNEL.search(COMMENT.sub(lambda c: c[1] or " ", text))
        return (os.path.relpath(path, top), hit[2]) if hit else None   # Playwright берёт первый найденный
    return None


def refusal(d, cwd, line):
    """Команда line в папке cwd копии d поднимет установленный браузер → причина отказа; не видно — None."""
    for body in bodies(cwd, line):
        app = next((x for x in APPS if x in body.replace("\\ ", " ")), None)
        if app:
            return f"прогон не начат: команда запускает установленный браузер {app}. {ADVICE}"
        if CD.search(body):   # папка настройки неизвестна
            continue
        for args in PLAYWRIGHT.findall(body):
            hit = None if "--project" in args else config_channel(d, cwd, args)
            if hit:
                return (f"прогон не начат: {hit[0]} — channel: \"{hit[1]}\", Playwright поднимет установленный "
                        f"браузер из /Applications. {ADVICE}")
    return None
