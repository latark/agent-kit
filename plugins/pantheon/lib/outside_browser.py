"""Установленный браузер владельца в прогоне `pantheon outside test` (metis-1650). Грузит outside.sub_mod("browser").

Профиль прогона закрывает LaunchServices (metis-1291), и Google Chrome.app на старте падает SIGABRT: Playwright с
`channel: "chrome"` поднимает его заново на каждый тест, и у владельца — пачка окон macOS о сбое. Два рубежа:
- refusal — понятный отказ до запуска, когда по команде и настройке Playwright видно, что поднимется APPS. Только при
  уверенности: `--project` (браузер решает выбранный проект) и channel по условию не судим. Так же отказ про полный
  Chromium (metis-1665: channel "chromium", headless: false; `--headed`, metis-1666) — ему нужен headless shell; его нет,
  когда по команде или настройке идёт только firefox или webkit, а аргументы вложенному скрипту (`npm run pw --
  --project=ff`) читаются вместе с его телом (metis-1672);
- APPS в запрете process-exec профиля (outside.profile_text) — для всего, чего refusal не увидел (channel в самих
  тестах, turbo, `cd …`, сервер): запуск браузера — обычная ошибка теста, без падения и окна.
Свой Chromium Playwright не APPS: запрет профиля его не трогает. Ядро зовётся через O (lib/outside.py)."""
import os
import re
import shlex

P = None
O = None

CONFIG_MAX = 256 * 1024
APPS = tuple(f"/Applications/{x}.app/Contents/MacOS/{x}" for x in (
    "Google Chrome", "Google Chrome Beta", "Google Chrome Dev", "Google Chrome Canary",
    "Microsoft Edge", "Microsoft Edge Beta", "Microsoft Edge Dev", "Microsoft Edge Canary"))
CONFIGS = tuple(f"playwright.config.{x}" for x in ("ts", "js", "mts", "mjs", "cts", "cjs"))
# вложенный скрипт: «pnpm run e2e», «npm -s run e2e», «yarn e2e»; с --filter, -C имя не узнаём — не судим
# аргументы команды — до её конца; кавычки с пробелом или `=` перед ними — часть аргумента, иная кавычка их закрывает
ARGS = r"""((?:[^&|;\n"']|(?<=[\s=])"[^"\n]*"|(?<=[\s=])'[^'\n]*')*)"""
NESTED = re.compile(r"\b(pnpm|npm|yarn|bun)\s+(?:(?:run|-s|--silent)\s+)*([\w:.-]+)(?=" + ARGS + ")")
BODIES_MAX = 64   # скрипт, который зовёт себя с новым аргументом, растит их без конца
CD = re.compile(r"\bcd\s")
PLAYWRIGHT = re.compile(r"\bplaywright\s+test\b" + ARGS)
# движок настройки: browserName — литерал или выражение, devices["Desktop Firefox"]
ENGINE = re.compile(r"""\b(?:browserName|defaultBrowserType)["']?\s*:\s*(?:(["'`])(\w+)\1)?"""
                    r"""|\bdevices\s*\[\s*(["'`])([^"'`]+)\3""")
OTHER_DEVICE = re.compile(r"(?i)firefox|safari|iphone|ipad|blackberry")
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
    """Тексты команд: line и тела скриптов package.json папки cwd, которые она зовёт, с переданными им аргументами
    (скрипт с одними аргументами — один раз). npm отдаёт скрипту только то, что после ` -- `, остальные — всё."""
    scripts, seen, out = O._scripts(O._pkg(cwd)), set(), []
    todo = [re.split(r"  # |  \(приложение ", line)[0]]   # пометки command и serve_command — не команда
    while todo and len(out) < BODIES_MAX:
        out.append(todo.pop())
        for pm, name, args in () if CD.search(out[-1]) else NESTED.findall(out[-1]):   # после cd скрипты — другой папки
            args = f"{args} ".partition(" -- ")[2] if pm == "npm" else args
            call = name, args.strip()
            if call not in seen and isinstance(scripts.get(name), str):
                seen.add(call)
                todo.append(f"{scripts[name]} {call[1]}".rstrip())
    return out


def words(args):
    """Аргументы строкой → слова; кавычки не сошлись — по пробелам."""
    try:
        return shlex.split(args)
    except ValueError:
        return args.split()


def option(flags, *names):
    """Значение ключа (`-c x`, `--config=x`) среди слов flags или None."""
    for i, w in enumerate(flags):
        name, eq, value = w.partition("=")
        if name in names:
            return value if eq else next(iter(flags[i + 1:]), None)
    return None


def other_engine(flags, text):
    """Идёт только firefox или webkit: так сказано в --browser или в настройке text (комментарии вырезаны), и chromium в
    ней не назван. browserName выражением — тоже «другой»: ошибка в сторону запуска, а не отказа."""
    asked = option(flags, "--browser")
    if asked:
        return asked in ("firefox", "webkit")
    other = False
    for _q, name, _d, device in ENGINE.findall(text):
        if name == "chromium" or (device and not OTHER_DEVICE.search(device)):
            return False
        other = True
    return other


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


def config(d, cwd, flags):
    """(файл от корня копии, текст без комментариев) — настройка, которую возьмёт `playwright test flags` в cwd; нет —
    ("", ""). Читается только обычный файл внутри копии d."""
    given, top = option(flags, "-c", "--config"), os.path.realpath(d)
    for name in (given,) if given else CONFIGS:   # Playwright берёт первый найденный
        path = os.path.realpath(os.path.join(cwd, name))
        text = O._small(path, CONFIG_MAX) if O.inside(path, [top]) else None
        if text is not None:
            return os.path.relpath(path, top), COMMENT.sub(lambda c: c[1] or " ", text)
    return "", ""


def raises(d, cwd, args):
    """(где, что там, совет) — `playwright test args` в cwd поднимет установленный или полный браузер; иначе None."""
    given = words(args)
    if any(w.startswith("--project") for w in given):
        return None
    flags = given[:given.index("--")] if "--" in given else given   # после `--` — не ключи, а имена тестов
    rel, text = config(d, cwd, flags)
    checks = [(CHANNEL, "{}, Playwright поднимет установленный браузер из /Applications", ADVICE)]
    own = not other_engine(flags, text)
    if own:
        checks.append((FULL, "{}, Playwright поднимет полный Chromium", FULL_ADVICE))
    for rx, says, advice in checks:
        for hit in rx.finditer(text):
            if not conditional(text, hit.start()):
                return rel, says.format(f'channel: "{hit[2]}"' if rx is CHANNEL else hit[0]), advice
    if own and "--headed" in flags:   # то же, что headless: false в настройке (metis-1666)
        return "команда", "playwright test --headed, Playwright поднимет полный Chromium", FULL_ADVICE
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
            hit = raises(d, cwd, args)
            if hit:
                return f"прогон не начат: {hit[0]} — {hit[1]}. {hit[2]}"
    return None
