"""Установленный браузер владельца в прогоне `pantheon outside test` (metis-1650). Грузит outside.sub_mod("browser").

Профиль прогона закрывает LaunchServices (metis-1291), и Google Chrome.app на старте падает SIGABRT: Playwright с
`channel: "chrome"` поднимает его заново на каждый тест, и у владельца — пачка окон macOS о сбое. Два рубежа:
- refusal — понятный отказ до запуска, когда по команде и настройке Playwright видно, что поднимется APPS. Только при
  уверенности: `--project` (браузер решает выбранный проект) и channel по условию не судим. Так же отказ про полный
  Chromium (metis-1665: channel "chromium", headless: false; `--headed`, metis-1666) — ему нужен headless shell;
- APPS в запрете process-exec профиля (outside.profile_text) — для всего, чего refusal не увидел (channel в самих
  тестах, turbo, `cd …`, сервер): запуск браузера — обычная ошибка теста, без падения и окна.
Свой Chromium Playwright не APPS: запрет профиля его не трогает. Ядро зовётся через O (lib/outside.py)."""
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
FULL = re.compile(r"""\bchannel["']?\s*:\s*(["'`])chromium\1|\bheadless["']?\s*:\s*false\b""")
STRING = re.compile(r""""(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'|`(?:\\.|[^`\\])*`""")
# `}` и module.exports с новой строки без `;` (metis-1666): конец оператора; пробел после `}` меняется на `;`
BLOCK_END = re.compile(r"\}\s(?=\s*module\.exports\b)")
# скобки открывающие и закрывающие, границы выражения, знаки условия — для conditional
TOKEN = re.compile(r"([([{])|([)\]}])|([;,]|\b(?:export|import|const|let|var|return)\b)"
                   r"|(\?(?![.:])|&&|\|\||\b(?:if|else|case)\b)")
ADVICE = ("Под sandbox-exec он падает на старте, и у владельца — окна о сбое. Что делать: убери channel — Playwright "
          "возьмёт свой chromium headless shell (`playwright install --only-shell chromium`); нужен именно "
          "установленный браузер — гоняй e2e не через outside, а в CI или в выкладке проекта")
FULL_ADVICE = ("Это полный Chromium, а не headless shell: под sandbox-exec он может упасть на старте с окнами о сбое у "
               "владельца. Что делать: убери channel: \"chromium\", headless: false и --headed — Playwright возьмёт chromium "
               "headless shell (`playwright install --only-shell chromium`); нужен полный браузер — гоняй e2e не через "
               "outside, а в CI или в выкладке проекта")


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


def conditional(text, pos):
    """Место pos настройки (комментарии вырезаны) стоит под условием: `?`, `&&`, `||` в выражении вокруг него или в
    объемлющем, `if`/`else`/`case` перед блоком. Без `;` соседнее выражение отделяют `export`, `const` и т. п., а
    `module.exports` — только сразу после `}` (`if (CI) module.exports = …` остаётся под условием). Ошибка
    в сторону «под условием» — не отказ: запуск держит профиль."""
    depth, done = 0, False
    masked = BLOCK_END.sub("};", STRING.sub(lambda s: " " * len(s[0]), text))
    for t in reversed(list(TOKEN.finditer(masked, 0, pos))):
        opening, closing, edge, cond = t.groups()
        if closing:
            depth += 1
        elif opening:
            if depth:
                depth -= 1
            else:
                done = False   # вышли в объемлющее выражение — его условия тоже наши
        elif not depth:
            if edge:
                done = True
            elif cond and not done:
                return True
    return False


def config_browser(d, cwd, args):
    """(файл от корня копии, что в нём, совет) — настройка Playwright, которую возьмёт `playwright test args` в cwd,
    поднимет установленный или полный браузер; иначе None. Читается только обычный файл внутри копии d."""
    m, top = CONFIG_ARG.search(args), os.path.realpath(d)
    for name in (m[1],) if m else CONFIGS:
        path = os.path.realpath(os.path.join(cwd, name))
        text = O._small(path, CONFIG_MAX) if O.inside(path, [top]) else None
        if text is None:
            continue
        text = COMMENT.sub(lambda c: c[1] or " ", text)
        rel = os.path.relpath(path, top)
        for rx, says, advice in (
                (CHANNEL, "{}, Playwright поднимет установленный браузер из /Applications", ADVICE),
                (FULL, "{}, Playwright поднимет полный Chromium", FULL_ADVICE)):
            for hit in rx.finditer(text):
                if not conditional(text, hit.start()):
                    what = f'channel: "{hit[2]}"' if rx is CHANNEL else hit[0]
                    return rel, says.format(what), advice
        return None   # Playwright берёт первый найденный
    return None


def refusal(d, cwd, line):
    """Команда line в папке cwd копии d поднимет установленный браузер или полный Chromium → причина отказа; не видно — None."""
    for body in bodies(cwd, line):
        app = next((x for x in APPS if x in body.replace("\\ ", " ")), None)
        if app:
            return f"прогон не начат: команда запускает установленный браузер {app}. {ADVICE}"
        if CD.search(body):   # папка настройки неизвестна
            continue
        for args in PLAYWRIGHT.findall(body):
            if "--project" in args:
                continue
            hit = config_browser(d, cwd, args)
            if not hit and "--headed" in args.split():   # то же, что headless: false в настройке (metis-1666)
                hit = "команда", "playwright test --headed, Playwright поднимет полный Chromium", FULL_ADVICE
            if hit:
                return f"прогон не начат: {hit[0]} — {hit[1]}. {hit[2]}"
    return None
