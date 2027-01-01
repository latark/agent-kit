"""Отказ роли → тот, кто умеет; владельцу — только «да» или Touch ID на одно показанное действие (metis-0832, 0775).

Роль упирается в песочницу, классификатор Claude Code или в отсутствие команды. Раньше она писала владельцу «не умею,
сделайте сами» и давала команду для терминала. Теперь у отказа есть маршрут: кто это умеет и как передать ему поручение.
Владельцу уходит только вопрос «да/нет» (окно вопросов Зевса) или окно Touch ID — и то только там, где это безопасно.

  pantheon handoff route [--source S] [--task ID] [--] <текст отказа>   кто умеет и как передать; строка в журнал
                                         отказов. S — sandbox | classifier | nocmd | guard | role (по умолчанию role)
  pantheon handoff touch <вид> <цель> --task ID [--why "зачем"] [--wait С]   заявка на действие из белого списка:
                                         плановый проход покажет владельцу окно Touch ID с этим действием целиком и
                                         после пальца исполнит его один раз; --wait — ждать итога до С секунд (≤590)
  pantheon handoff status [ID]           заявки и итоги
  pantheon handoff cancel ID             снять свою заявку
  pantheon handoff unpin OWNER/REPO      снять закрепления выкладки репозитория (только ваш терминал, не Claude Code)
  pantheon handoff run                   проход по заявкам — только плановый проход (из окна Claude Code — отказ)

Кто что умеет (ROUTES, первый подходящий по тексту отказа и команде):
  оплата                → только владелец руками: ни «да», ни Touch ID не действуют, роль пишет в отчёт что и где
  важная форма          → только владелец руками (вход, код из СМС, смена почты, телефона, пароля, договор и подпись,
                          заявка на торги, перевод денег, удаление аккаунта, госкабинеты)
  правка защит          → только PR и шлюз слияния (`pantheon merge request`); Touch ID вне шлюза её не разрешает
  удаление пачки        → только «да» владельца словами (вопрос через Зевса)
  белый список Touch ID → `pantheon handoff touch` (удалить worktree без своего, deploy.sh слитого коммита,
                          перезапуск демона CDP; service-restart — перезапуск службы своего направления)
  браузер владельца     → Харон: карточка Зевсу «Харону: …», Зевс зовёт charon
  Telegram              → `pantheon read request`
  тесты и серверы       → `pantheon outside test|serve`
  окна и процессы       → Гестия: карточка Зевсу «Гестии: …», Зевс будит её `pantheon wake hestia --task`
  остальное             → вопрос владельцу «да/нет» через Зевса (`pantheon task new … --question … --option …`)
Подсказку роль получает сама: хук hooks/refusal.py на отказ песочницы и «команда не найдена» (PostToolUseFailure)
и на отказ классификатора (PermissionDenied → отметка → PostToolBatch); на отказ guard — `pantheon handoff route`.
Сессия финансов (metis-1220: окно plutus-finance или cwd в ~/ai/life/finances) банки снимает сама, командами проекта:
вместо «браузер — Харон» ей приходит этот путь и его границы (OWN_BANKS), в журнал передач такой отказ не идёт.
«Команда не найдена» (нет timeout и т. п.) отказом браузера не считается ни у кого: совпали только слова о демоне —
подсказки и строки журнала нет.

Где Touch ID НЕ действует (touch_refusal, перечень — README guard, раздел «Touch ID: где не действует»):
  оплата — только руками владельца; важная форма — только руками; удаление пачки — только «да» словами; правка самих
  защит и настроек guard — только шлюз слияния; всё, что окно не может показать целиком (текст длиннее WINDOW_MAX,
  управляющие, невидимые и bidi-знаки, перенос строки, цель из нескольких путей) — только «да» словами; вид вне белого
  списка — отказ с подсказкой, кто это умеет.

Окно Touch ID (одно действие, один раз, по хешу текста):
  1. Роль пишет заявку: вид, цель, задача, зачем. Заявка из окна роли — в handoff/ рядом с PANTHEON_TMP (кэш окна, туда
     окно пишет само), вне окна — STATE/handoff/queue. Кто просит — имя окна по месту папки заявки (не из текста) и
     роль со слов заявки. Текст окна собирает describe() из живых фактов: путь, ветка и HEAD worktree, коммит main
     и хеш deploy.sh, порт демона. Факты не те (коммит только здесь, ссылка, путь вне ~/projects, чужой gitdir, коммит
     не в main по ответу GitHub, GitHub не ответил) — отказ сразу.
     git у владельца идёт вне песочницы и config роли не читает: частный GIT_DIR в STATE (свой config, копия HEAD,
     refs и объекты роли — только как данные), глобальный и системный config выключены, защитные ключи — через
     GIT_CONFIG_COUNT (private_git). Config роли — копией байтов через `git config --file --no-includes`; ключ вне
     белого списка GIT_KEYS_OK — отказ. До вопроса — только чтение объектов (rev-parse, cat-file, ls-tree,
     for-each-ref); status с неотслеживаемыми — после пальца, до действия. deploy — только основная копия (не
     worktree, не .claude/, не кэш окна), и из неё берутся только HEAD и remote.origin.url (GitHub owner/repo) как
     данные. Коммит HEAD должен быть в main по живому ответу GitHub (metis-0902): fetch ветки по умолчанию в свою копию
     STATE/handoff/deploy/<owner>__<repo> и `merge-base --is-ancestor` с FETCH_HEAD; ссылкам refs/remotes клона роли
     не верим. Не предок — отказ «только шлюз»; fetch упал — отказ, до окна (fail-closed). Старый коммит main (откат)
     годится. Окно: «выложить … на коммите <sha> из main <repo>». После пальца своя копия ставится на коммит
     (checkout -f, reset --hard, clean -ffdx; status с игнорируемыми пуст), зависимости ставит она сама, ключи — только
     STATE/outside/env (dev_keys outside), и исполняются байты deploy.sh этого коммита (хеш показан) через bash -s с
     cwd = своя копия. Дерево, индекс и node_modules роли в выкладке не участвуют.
     service-restart <имя> (metis-1563): служба — только из реестра [services.<направление>] в policy.toml
     (имя = "метка launchd"). Файл правит лишь владелец (`pantheon policy set`), окну он на запись закрыт: в
     directions.toml, который пишет окно Зевса, окно вписало бы службу само. Окно перезапускает только службы раздела
     со своим именем; метка — из реестра, не из заявки, и показана в окне Touch ID: сменилась — палец не засчитан.
  2. Проход (тик, вне окна): заявка старше REQ_TTL — снята. Текст собирается заново; не равен тексту заявки — снята
     («изменилось с заявки — новая заявка»). Владелец не у Mac (простой больше PRESENT_SEC) — ждёт.
  3. Окно Touch ID — помощник слияния (merge.ask, lib/touchid.swift; merge.py не правится). Текст окна — ровно этот
     текст. Палец → под замком заявка перечитывается, текст собирается в третий раз; sha256 не равен показанному —
     снята без действия («изменилось после пальца — новый вопрос»). Равен — заявка забирается переименованием (второй
     раз не исполнится), строка `<время> handoff-approve <id> <sha256>` в owner-log/handoff-approve.log, действие
     исполняется, итог — <id>.result.json рядом с заявкой и строка в журнал отказов.
  4. Отказ («Не сливать» в окне) — снята, итог declined. Время вышло — ждёт RETRY_SEC. Окно не показать или помощника
     нет — ждёт, тревога один раз: «да» словами тут не замена — исполнителя по «да» у белого списка нет.

Закрепление выкладки (metis-0861, слово владельца 05.11 «координаторы направления должны могли это делать»):
  deploy из окна направления, чьи папки реестра (domains.json) держат основную копию, показывает в окне Touch ID
  «Палец закрепит deploy.sh <sha12> за <окно>: дальше выкладки из main этим окном — без пальца, пока скрипт тот же».
  После пальца проход пишет строку pin {окно, репозиторий, папка, sha256 deploy.sh, exec — sha256 файлов выкладки:
  манифесты, lockfile и конфиги сборки в любой папке, .yarn/releases и plugins, файлы, которые называют deploy.sh и
  скрипты установки package.json, ссылки вместе с целью (lib/deploy_exec.py)} в owner-log/deploy-pins.jsonl —
  при сомнении закрепления нет: $-подстановка в пути, source, «.», eval, `sh -c`, ссылка наружу дерева, непрозрачный
  скрипт установки — палец на каждую выкладку, и окно Touch ID называет причину. Исходники сайта в ключ не входят —
  осознанная граница: в main их пускает только шлюз слияния, а закрепление держит то, как выкладка исполняется. В deploy-pins.jsonl —
  туда не пишет ни одна сессия Claude (guard: owner-log; песочница: STATE). Следующая заявка того же окна с теми же
  четырьмя полями идёт без окна Touch ID и без проверки «владелец у Mac», но со всеми прочими шагами: коммит в main по
  живому ответу GitHub, байты deploy.sh коммита, своя копия, ключи STATE/outside/env; под замком прохода, на фактах после
  забора заявки закрепление проверяется ещё раз. Сменилось любое поле (правка deploy.sh, другое окно, папка,
  репозиторий), тот же коммит, что выложен последним, или больше PIN_RATE выкладок без пальца за час — снова окно
  Touch ID, не отказ. Окно не направления, ваша сессия, чужая папка — только разовый палец, без закрепления. Каждая
  выкладка без пальца — строка в alerts.md с коммитом, итогом и откатом; журнал выкладок — STATE/handoff/deploys.jsonl:
  строка started — до запуска (PIN_RATE считает попытки), итог — после; итог роли, тревога и журнал пишутся каждый под
  своей защитой, сбой одного не отменяет других.
  Снять: `pantheon handoff unpin OWNER/REPO` в вашем терминале. Код 1 — идёт уборка или доска дольше LOG_LOCK_WAIT,
  не снято.

Журнал отказов — STATE/logs/handoff.jsonl: время, источник, вид, кому передано, итог (передано | ждёт Touch ID |
сделано | не вышло | отклонено | только владелец | только «да»), окно, роль, задача, id заявки. Хуки пишут туда сами
(они вне песочницы); `handoff route` и заявка из окна — в свой кэш окна (handoff/log.jsonl), проход переносит строки в
STATE. Доска (board-auto.md, boardtext.handoffs) показывает строку «Отказы за сутки: источник → кому ×N (итоги)».

Только стандартная библиотека: модуль грузит и хук hooks/refusal.py — без pantheon.py (P = None), пути от
PANTHEON_STATE и HOME.
"""
import contextlib
import hashlib
import json
import os
import re
import secrets
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
import tomllib
import unicodedata
from datetime import datetime

P = None  # модуль pantheon (lib/pantheon.py) — ставит set_core(); хук работает без него


def set_core(mod):
    global P
    P = mod


WINDOW_MAX = 400          # предел текста окна у помощника touchid.swift
REQ_TTL = 3600            # заявка Touch ID старше часа — снята: роль уже не ждёт
RETRY_SEC = 600           # окно закрыто без ответа — следующее не раньше
PRESENT_SEC = 300         # владелец у Mac: простой меньше 5 минут
RESULT_TTL = 86400
REQ_MAX = 16 * 1024
WHY_MAX = 160
WAIT_MAX = 590
DEPLOY_TIMEOUT = 1800
HINT_TTL = 3600           # отметка подсказки после отказа классификатора живёт час
ID_RE = re.compile(r"\d{8}-\d{6}-[0-9a-f]{6}")
TASK_RE = re.compile(r"[a-z][a-z0-9]{0,30}(?:-[a-z0-9]{1,30}){0,3}-\d{1,6}")
WINDOW_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,40}")
ROLE_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,40}")
SHA_RE = re.compile(r"[0-9a-f]{40}")
SAFE_PATH = "/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin:/usr/local/bin"
FINAL = ("done", "failed", "declined", "refused", "dropped")

SOURCES = ("sandbox", "classifier", "nocmd", "guard", "role", "perm")
SOURCE_RU = {"sandbox": "песочница", "classifier": "классификатор", "nocmd": "нет команды", "guard": "guard",
             "role": "роль", "perm": "окно разрешений"}
OUTCOME_RU = {"handed": "передано", "waiting": "ждёт Touch ID", "done": "сделано", "failed": "не вышло",
              "declined": "отклонено", "owner": "только владелец", "yes": "только «да»", "merge": "только шлюз",
              "refused": "отказ", "dropped": "снято"}

# --- кто умеет: маршрут отказа ------------------------------------------------------------------------------------

_DIR = "--direction <своё направление>"
NO_TERMINAL = ("Владельцу — только вопрос «да/нет» (через Зевса) или окно Touch ID; команду для его терминала и файл "
               "для правки ему не пиши.")
# (ключ, кому, признак в тексте отказа и команде, итог в журнал, как передать)
ROUTES = (
    ("payment", "владелец руками", re.compile(
        r"оплат|(?<![\w])плат[её]ж|checkout|(?<![\w])/pay(?:ment)?\b|\bcvv\b|\bcvc\b|номер\w*\s+карты|cc-(?:number|exp|csc)"
        r"|(?<![\w])купить(?![\w])|перевод\w*\s+(?:денег|средств)", re.I), "owner",
     "Оплата, покупка и перевод денег — только владелец сам, руками: ни «да», ни Touch ID их не разрешают. В отчёт — "
     "что и где оплатить, без команды."),
    ("important-form", "владелец руками", re.compile(
        r"форм\w*\s+(?:входа|логина)|код\w*\s+из\s+смс|смс-код|sms[- ]?code|смен\w*\s+(?:почты|телефона|пароля)"
        r"|подпис\w*\s+договор|договор\w*\s+и\s+подпис|электронн\w+\s+подпис|заявк\w*\s+на\s+участие"
        r"|удален\w*\s+аккаунт|госуслуг|gosuslugi\.ru|nalog\.ru|lk\.rosreestr", re.I), "owner",
     "Важная форма (вход, код из СМС, смена почты, телефона или пароля, договор и подпись, заявка на торги, удаление "
     "аккаунта, госкабинет) — только владелец сам; «да» и Touch ID не действуют. В отчёт — ссылка и что ввести."),
    ("guard", "шлюз слияния", re.compile(
        r"plugins/guard|managed-settings|\.claude/settings[\w.-]*\.json|\.claude/pantheon/|policy\.toml|grants\.toml"
        r"|approvals\.toml|hooks\.json|guard_rules|window_rules|protect_config|tg_secret\.py", re.I), "merge",
     "Правка защит и настроек guard — только PR и шлюз слияния: `pantheon merge request <N> -R <owner/repo>` (Touch "
     "ID владельца — в шлюзе, на проверенный коммит). Отдельный Touch ID вне шлюза её не разрешает."),
    ("batch-delete", "«да» словами", re.compile(
        r"(?<![\w-])rm\s+(?:-\w+\s+)*[^\s;|&]*[*?\[]|(?<![\w-])rm\s+(?:-\w+\s+)*[^\s;|&-]\S*\s+(?!\d*>)[^\s;|&-]"
        r"|xargs\s+(?:-\S+\s+)*rm\b|-delete\b|удал\w*\s+(?:все|всё|выбранн\w+|\d+\s)", re.I), "yes",
     "Удаление пачки — только «да» владельца словами: вопрос через Зевса (`pantheon task new " + _DIR + " --owner zeus "
     "--question \"…\" --why \"…\" --option \"А — да …\" --option \"Б — нет …\"`). Touch ID его не разрешает."),
    ("touch", "Touch ID владельца", re.compile(
        r"git\s+(?:-C\s+\S+\s+)?worktree\s+remove|deploy\.sh|(?:перезапуск|перезапуст\w*|restart)\W+(?:\w+\W+)?"
        r"(?:демон\w*\s+)?(?:cdp|comet|chrome)|cdp-daemon\S*\s+(?:comet|chrome)", re.I), "waiting",
     "Копию .claude/worktrees/<имя> после отчёта субагента или слияния PR убирает без Touch ID `pantheon wt done <путь>` "
     "(metis-0835). Остальное — из белого списка Touch ID: `pantheon handoff touch <вид> <цель> --task <id> --why \"зачем\"` — плановый "
     "проход покажет владельцу окно Touch ID с этим действием и исполнит его один раз. Виды: worktree-remove <путь>, "
     "deploy <папка репозитория>, cdp-restart comet|chrome, service-restart <имя службы своего направления>."),
    ("browser", "Харон", re.compile(
        r"comet|chrome|cdp|devtoolsactiveport|(?<!\d)(?:9222|933[3-9])(?!\d)|браузер|доступ ограничен|chrome-devtools|claude-in-chrome", re.I), "handed",
     "Браузер владельца (со входами) — Харон. Поручение — карточкой Зевсу: `pantheon task new " + _DIR +
     " --owner zeus --title \"Харону: <что прочитать>\" --text \"<адрес и что нужно>\"`; Зевс зовёт charon, итог "
     "придёт в задачу. К демону, его порту и паролю сам не подключайся."),
    ("telegram", "read", re.compile(r"telegram|tg[-_]read|(?<![\w.])t\.me/|телеграм", re.I), "handed",
     "Telegram — `pantheon read request " + _DIR + " --chat <чат> --since ГГГГ-ММ-ДД --until ГГГГ-ММ-ДД`: проход "
     "найдёт чаты и сам спросит у владельца «да» на их список."),
    ("outside", "outside", re.compile(
        r"eaddrinuse|listen\s+eperm|(?<![\w])bind\b|localhost|127\.0\.0\.1|(?<![\w])port\b|порт|unix\s+socket|сокет"
        r"|dev[- ]server|(?:pnpm|npm|yarn)\s+(?:run\s+)?dev\b|next\s+dev|vitest|playwright|pytest", re.I), "handed",
     "Тесты и серверы с портом или сокетом — вне окна: из корня worktree `pantheon outside test --wait 590` или "
     "`pantheon outside serve --wait 120` (Bash не в фоне, timeout 600000)."),
    ("hestia", "Гестия", re.compile(
        r"launchctl|osascript|(?<![\w-])p?kill(?:all)?\b|процесс|окн[оа]\b|tmux|iterm|claude\s+plugin|pantheon\s+"
        r"(?:restart|domains\s+build|plugins\s+update)|перезапуст", re.I), "handed",
     "Служба своего направления из реестра — `pantheon handoff touch service-restart <имя> --task <id>`. Остальные "
     "окна, процессы, перезапуск и выпуски — Гестия. Поручение — карточкой Зевсу: `pantheon task new " + _DIR +
     " --owner zeus --title \"Гестии: <что сделать>\" --text \"…\"`; Зевс поднимет её `pantheon wake hestia --task "
     "<id>`."),
)
ASK = ("ask", "«да» владельца", None, "handed",
       "Нужного исполнителя нет — вопрос владельцу «да/нет» через Зевса: `pantheon task new " + _DIR + " --owner zeus "
       "--question \"…\" --why \"…\" --option \"А — …\" --option \"Б — …\" --recommend \"А — потому что …\"`.")
GRANT_HOW = ("Право окну на запись в папку, команду или домен — заявкой: `pantheon grant request --write <путь> "
             "--days N --task <id> --why \"зачем\"` (или --read <путь> — чтение папки дома вне белого списка, например "
             "~/Desktop; --allow <правило>, --domain <домен>); вопрос владельцу придёт "
             "сам, по «да» право ляжет в grants.toml до срока. Ключи, конфиг и автозапуск так не открываются.")
ROUTE_KEYS = tuple(r[0] for r in ROUTES) + (ASK[0],)

# признаки отказа в тексте ошибки инструмента (PostToolUseFailure): обычный красный тест подсказки не получает
SANDBOX_RX = re.compile(r"operation not permitted|\beperm\b|sandbox|read-only file system|deny\(\d+\)|"
                        r"permission denied", re.I)
NOCMD_RX = re.compile(r"command not found|no such file or directory: ['\"]?[\w./-]+['\"]?$|not found in path|"
                      r"неизвестная команда|не понял «", re.I | re.M)


def refusal_source(text):
    """Источник отказа по тексту ошибки: sandbox | nocmd | None (обычный сбой — без подсказки)."""
    t = str(text or "")
    if SANDBOX_RX.search(t):
        return "sandbox"
    if NOCMD_RX.search(t):
        return "nocmd"
    return None


# признаки для журнала отказов: имя признака, а не строка вывода (в строке бывают текст, секреты, команда);
# голые «sandbox» и «permission denied» в журнал не идут — это обычный вывод grep, тестов, JSON
LOG_FEATURES = (("operation not permitted", re.compile(r"operation not permitted", re.I)),
                ("deny(N)", re.compile(r"deny\(\d+\)", re.I)),
                ("read-only file system", re.compile(r"read-only file system", re.I)),
                ("eperm", re.compile(r"\beperm\b", re.I)))


def refusal_line(text):
    """Имя признака отказа песочницы для журнала (metis-1135): «operation not permitted», «deny(N)», «eperm»,
    «read-only file system»; пусто — признака нет (строка вывода и команда в журнал не идут)."""
    t = str(text or "")
    for name, rx in LOG_FEATURES:
        if rx.search(t):
            return name
    return ""


def browser_words():
    """Свои слова маршрута «браузер» — список route_words в reads.toml, от трёх букв (metis-1112); не читается — пусто."""
    with contextlib.suppress(OSError, ValueError, TypeError), open(home() + "/.claude/pantheon/reads.toml", "rb") as fh:
        yield from (w.lower() for w in tomllib.load(fh).get("route_words", ()) if isinstance(w, str) and len(w.strip()) > 2)


def route(text):
    """(ключ, кому, итог, как передать) — первый маршрут, чей признак есть в тексте отказа и команде."""
    t = str(text or "")
    for key, who, rx, outcome, how in ROUTES:
        if rx.search(t) or key == "browser" and any(w in t.lower() for w in browser_words()):
            return key, who, outcome, how
    return ASK[0], ASK[1], ASK[3], ASK[4]


# metis-1220: банки снимает сама только сессия финансов — по окну направления и папке проекта, а не все роли
FINANCE_WINDOW = "plutus-finance"
FINANCE_DIR = ("ai", "life", "finances")
OWN_BANKS = ("Банки снимай без посредников, командами проекта (scripts/*_pull.py, pages.py через scripts/cdp.py). "
             "Границы: только чтение, своя вкладка (session), деньги не двигать, капчу не проходить, вход — за "
             "владельцем, /close демона не вызывать. Отказала сама команда проекта — не обходи: текст отказа в отчёт и "
             "задачей metis-pantheon.")


def finance_here(window=None, cwd=None):
    """Сессия финансов: окно направления plutus-finance или рабочая папка внутри ~/ai/life/finances."""
    if window == FINANCE_WINDOW:
        return True
    if not isinstance(cwd, str) or not os.path.isabs(cwd):
        return False
    root = os.path.realpath(os.path.join(home(), *FINANCE_DIR))
    path = os.path.realpath(cwd)
    return path == root or path.startswith(root + os.sep)


# имя команды, которой нет, — из строки оболочки (zsh: «command not found: X», bash: «X: command not found»)
MISSING_RX = re.compile(r"command not found: ([^\s'\"]+)|(?:^|: )([^\s:'\"]+): command not found(?!: )", re.I | re.M)


def ordinary(text, source):
    """Сбой обычной команды, а не отказ браузера: оболочка назвала команду, которой нет, она не браузерная, а о
    браузере говорят лишь прочие слова. Одних слов в тексте ошибки без такой строки мало (metis-1567)."""
    if source != "nocmd" or route(text)[0] != "browser":
        return False
    missing = [a or b for a, b in MISSING_RX.findall(str(text))]
    return bool(missing) and all(route(m)[0] != "browser" for m in missing)


def hint(text, source="role", own=False):
    """Подсказка роли: кто умеет, как передать, и запрет давать владельцу команды. own — сессия финансов
    (finance_here): браузер ей не передавать. Обычный сбой (ordinary) — пустая строка."""
    if ordinary(text, source):
        return ""
    key, who, _, how = route(text)
    if own and key == "browser":
        who, how = "сама сессия финансов", OWN_BANKS
    src = SOURCE_RU.get(source, source)
    if source == "sandbox" and key == ASK[0]:   # запись или сеть мимо песочницы — заявкой на право (metis-0680)
        who, how = "«да» владельца на право окну", GRANT_HOW
    return f"Пантеон (metis-0832): отказ ({src}) — это умеет {who}. {how} {NO_TERMINAL}"


# --- журнал отказов --------------------------------------------------------------------------------------------------

def home():
    return P.HOME if P is not None else os.environ.get("HOME") or os.path.expanduser("~")


def state(*parts):
    if P is not None:
        return P.path(*parts)
    base = os.environ.get("PANTHEON_STATE") or os.path.join(home(), ".local", "state", "pantheon")
    return os.path.join(os.path.realpath(base), *parts)


def now():
    if P is not None:
        return P.now()
    with contextlib.suppress(ValueError):
        return float(os.environ["PANTHEON_NOW"]) if os.environ.get("PANTHEON_NOW") else time.time()
    return time.time()


def log_path():
    return state("logs", "handoff.jsonl")


def own_dir():
    """Папка заявок и журнала этого вызова: в окне роли — handoff/ рядом с PANTHEON_TMP (кэш окна), иначе
    STATE/handoff/queue."""
    tmp = os.environ.get("PANTHEON_TMP")
    if tmp:
        return os.path.join(os.path.dirname(os.path.realpath(tmp)), "handoff")
    return state("handoff", "queue")


def caches():
    return os.path.join(home(), "Library", "Caches", "pantheon-sandbox")


def entry(source, key, outcome, **kw):
    e = {"t": round(now(), 3), "source": source if source in SOURCES else "role",
         "kind": key if key in ROUTE_KEYS else "ask", "outcome": outcome if outcome in OUTCOME_RU else "handed"}
    for k in ("window", "role", "task", "id"):
        v = kw.get(k)
        rx = {"window": WINDOW_RE, "role": ROLE_RE, "task": TASK_RE, "id": ID_RE}[k]
        if isinstance(v, str) and rx.fullmatch(v):
            e[k] = v
    return e


def _append(path, e):
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(e, ensure_ascii=False) + "\n")


def log(source, key, outcome, local=False, **kw):
    """Строка журнала отказов. local — из окна роли: в кэш окна (STATE окну закрыт), проход перенесёт."""
    e = entry(source, key, outcome, **kw)
    try:
        _append(os.path.join(own_dir(), "log.jsonl") if local else log_path(), e)
    except OSError:
        return None
    return e


def read_log(path=None, since=None):
    out = []
    try:
        with open(path or log_path(), encoding="utf-8") as fh:
            for ln in fh:
                with contextlib.suppress(ValueError):
                    e = json.loads(ln)
                    if isinstance(e, dict) and (since is None or float(e.get("t", 0)) >= since):
                        out.append(e)
    except OSError:
        pass
    return out


# --- где Touch ID не действует ---------------------------------------------------------------------------------------

TOUCH_KINDS = ("worktree-remove", "deploy", "cdp-restart", "service-restart")
# вид или признак → (канал, почему): owner — только руками владельца; yes — только «да» словами; merge — только шлюз
NO_TOUCH = {
    "payment": ("owner", "оплата — только владелец руками: ни «да», ни Touch ID"),
    "important-form": ("owner", "важная форма — только владелец сам: «да» и Touch ID не действуют"),
    "batch-delete": ("yes", "удаление пачки — только «да» владельца словами, не Touch ID"),
    "guard": ("merge", "правка защит и настроек guard — только PR и шлюз слияния, не Touch ID вне него"),
    "unshowable": ("yes", "окно Touch ID не покажет действие целиком — только «да» владельца словами"),
}
BAD_CHARS = ("Cc", "Cf", "Co", "Cs", "Cn", "Zl", "Zp")


def showable(text):
    """Окно покажет текст целиком: не длиннее WINDOW_MAX, без управляющих, невидимых и bidi-знаков и переносов."""
    t = str(text)
    return 0 < len(t) <= WINDOW_MAX and not any(unicodedata.category(c) in BAD_CHARS for c in t)


class Refuse(Exception):
    """Отказ заявке: channel — owner | yes | merge | route | bad; key — вид отказа для журнала; текст — роли."""

    def __init__(self, channel, text, key="touch"):
        super().__init__(text)
        self.channel, self.key = channel, key


def no_touch(key, extra=""):
    ch, text = NO_TOUCH[key]
    return Refuse(ch, text + extra, key if key in ROUTE_KEYS else "touch")


def touch_refusal(kind, target, why=""):
    """None — Touch ID может разрешить; иначе Refuse с каналом и причиной. Признаки оплаты, важной формы, защит и
    пачки ищутся в виде, цели и «зачем» — Touch ID не снимает их и в белом списке."""
    if kind in NO_TOUCH:
        return no_touch(kind)
    blob = f"{kind} {target} {why}"
    for key in ("payment", "important-form", "guard", "batch-delete"):
        rx = next(r[2] for r in ROUTES if r[0] == key)
        if rx.search(blob):
            return no_touch(key)
    if kind not in TOUCH_KINDS:
        return Refuse("route", f"«{kind}» вне белого списка Touch ID ({', '.join(TOUCH_KINDS)}). {hint(blob)}",
                      route(blob)[0])
    if re.search(r"[*?\[\]{}]", str(target)):
        return no_touch("batch-delete", " (цель — шаблон, а не один путь)")
    if not showable(target) or not showable(why or "-") or any(c.isspace() for c in str(target)):
        return no_touch("unshowable")
    return None


# --- факты действия: текст окна собирается из них, а не из слов роли --------------------------------------------------

# git у владельца идёт вне песочницы, на репозитории, которым управляет роль. Config роли он не читает вовсе: каждый
# вызов — с частным GIT_DIR (своя папка в STATE: свой config, HEAD — копия, refs и packed-refs — ссылки на чтение,
# объекты — GIT_OBJECT_DIRECTORY), глобальный и системный config выключены, защитные ключи — через GIT_CONFIG_COUNT,
# replace-объекты выключены. Config роли читается только копией байтов (`git config --file <копия> --list -z
# --no-includes`): ключ вне белого списка GIT_KEYS_OK — отказ. До вопроса — только чтение объектов и ссылок (rev-parse,
# cat-file, ls-tree, for-each-ref); status — только после пальца, тем же частным GIT_DIR.
GIT_KEYS_OK = re.compile(
    r"core\.(?:repositoryformatversion|filemode|bare|logallrefupdates|ignorecase|precomposeunicode|symlinks|"
    r"hookspath|fsmonitor|untrackedcache|autocrlf|eol|safecrlf|checkstat|trustctime|quotepath)"
    r"|remote\.[^\n]+\.(?:url|pushurl|fetch|push|tagopt|prune|mirror)"
    r"|branch\.[^\n]+\.(?:remote|pushremote|merge|rebase|description|vscode-merge-base)"
    r"|user\.(?:name|email|signingkey)|init\.defaultbranch|pull\.(?:rebase|ff)|push\.(?:default|autosetupremote)"
    r"|fetch\.prune|gc\.auto|extensions\.worktreeconfig|lfs\.repositoryformatversion|submodule\.[^\n]+\.(?:url|active)",
    re.I)
GIT_KEYS_COPY = ("core.ignorecase", "core.precomposeunicode", "core.filemode", "core.symlinks")
GIT_SAFE_KV = (("core.hooksPath", "/dev/null"), ("core.fsmonitor", "false"), ("core.pager", "cat"),
               ("diff.external", ""), ("core.untrackedCache", "false"), ("core.sshCommand", "false"))
CONFIG_MAX = 1024 * 1024
SCRIPT_MAX = 1024 * 1024


def git_env(gitdir=None, **kw):
    env = {"HOME": home(), "PATH": SAFE_PATH, "GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_NOSYSTEM": "1",
           "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_ATTR_NOSYSTEM": "1", "GIT_OPTIONAL_LOCKS": "0", "GIT_PAGER": "cat",
           "GIT_NO_REPLACE_OBJECTS": "1", "LANG": "C", "GIT_CONFIG_COUNT": str(len(GIT_SAFE_KV))}
    for i, (k, v) in enumerate(GIT_SAFE_KV):
        env[f"GIT_CONFIG_KEY_{i}"], env[f"GIT_CONFIG_VALUE_{i}"] = k, v
    if gitdir:
        env["GIT_DIR"] = gitdir
        env["GIT_CEILING_DIRECTORIES"] = os.path.dirname(gitdir)
    env.update({k: v for k, v in kw.items() if v})
    return env


def run_git(args, env, cwd, timeout=30):
    """git → stdout байтами; код не 0 — Refuse("bad")."""
    r = subprocess.run(["git", "--no-optional-locks", *args], cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                       capture_output=True, timeout=timeout)
    if r.returncode != 0:
        raise Refuse("bad", f"git {args[0]}: {r.stderr.decode('utf-8', 'replace').strip()[:160]}")
    return r.stdout


def git_dirs(p):
    """(git-dir, common-dir) корня репозитория p — по .git и commondir как текст, без git; иначе Refuse."""
    dot = os.path.join(p, ".git")
    try:
        st = os.lstat(dot)
    except OSError:
        raise Refuse("bad", "цель — корень git-репозитория (в ней нет .git)") from None
    if stat.S_ISDIR(st.st_mode):
        gd = dot
    elif stat.S_ISREG(st.st_mode):
        m = re.fullmatch(r"gitdir: *(\S[^\n]*?)\s*", read_file(dot, 4096) or "")
        if not m:
            raise Refuse("bad", ".git — не строка gitdir")
        gd = os.path.realpath(os.path.join(p, m.group(1)))
    else:
        raise Refuse("bad", ".git — ссылка")
    common = gd
    if os.path.lexists(os.path.join(gd, "commondir")):
        cd = read_file(os.path.join(gd, "commondir"), 4096)
        if cd is None or not cd.strip():
            raise Refuse("bad", "commondir не читается")
        common = os.path.realpath(os.path.join(gd, cd.strip()))
    return gd, common


def config_keys(files, env, cwd):
    """{ключ: значение} config роли: байты — в частную копию, git читает только её (--no-includes). Ключ вне белого
    списка, файл-ссылка или чужой — отказ."""
    out = {}
    for f in files:
        if not os.path.lexists(f):
            continue
        data = read_file(f, CONFIG_MAX, raw=True)
        if data is None or len(data) > CONFIG_MAX:
            raise Refuse("bad", f"{os.path.basename(f)} репозитория — не обычный свой файл")
        copy = os.path.join(cwd, "role-config")
        with open(copy, "wb") as fh:
            fh.write(data)
        raw = run_git(["config", "--file", copy, "--list", "-z", "--no-includes"], env, cwd)
        os.unlink(copy)
        for item in raw.split(b"\0"):
            if item:
                k, _, v = item.decode("utf-8", "replace").partition("\n")
                if not GIT_KEYS_OK.fullmatch(k):
                    raise Refuse("bad", f"в git config ключ {k[:60]} вне белого списка — git у владельца здесь не "
                                        "запускаю")
                out[k.lower()] = v
    return out


@contextlib.contextmanager
def private_git(p):
    """Частный GIT_DIR для корня репозитория p (основная копия или worktree): {gd, common, env, dir}."""
    gd, common = git_dirs(p)
    base = state("handoff", "git")
    os.makedirs(base, mode=0o700, exist_ok=True)
    tmp = tempfile.mkdtemp(prefix="g-", dir=base)
    try:
        T = os.path.join(tmp, "gitdir")
        os.mkdir(T, 0o700)
        conf = os.path.join(T, "config")
        with open(conf, "w", encoding="utf-8") as fh:
            fh.write("[core]\n\trepositoryformatversion = 0\n\tbare = false\n")
        head = read_file(os.path.join(gd, "HEAD"), 4096, raw=True)
        if head is None:
            raise Refuse("bad", "HEAD репозитория не читается")
        with open(os.path.join(T, "HEAD"), "wb") as fh:
            fh.write(head)
        os.symlink(os.path.join(common, "refs"), os.path.join(T, "refs"))
        if os.path.lexists(os.path.join(common, "packed-refs")):
            os.symlink(os.path.join(common, "packed-refs"), os.path.join(T, "packed-refs"))
        env = git_env(T, GIT_OBJECT_DIRECTORY=os.path.join(common, "objects"))
        keys = config_keys(dict.fromkeys((os.path.join(common, "config"), os.path.join(common, "config.worktree"),
                                          os.path.join(gd, "config.worktree"))), env, tmp)
        with open(conf, "a", encoding="utf-8") as fh:
            for k in GIT_KEYS_COPY:
                if keys.get(k) in ("true", "false"):
                    fh.write(f"\t{k.split('.')[1]} = {keys[k]}\n")
        yield {"gd": gd, "common": common, "env": env, "dir": tmp, "keys": keys}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def gitc(g, args):
    return run_git(args, g["env"], g["dir"]).decode("utf-8", "replace").strip()


def dirty(g, work):
    """После пальца: незакоммиченное и неотслеживаемое в рабочем дереве (status тем же частным GIT_DIR) → текст."""
    if os.path.lexists(os.path.join(work, ".gitmodules")):
        return ".gitmodules — подмодули не проверяю"
    env = dict(g["env"], GIT_WORK_TREE=work, GIT_INDEX_FILE=os.path.join(g["gd"], "index"))
    out = run_git(["status", "--porcelain", "--untracked-files=all", "--ignore-submodules=all"], env, work, 120)
    return out.decode("utf-8", "replace").strip()[:200] or None


def projects_root():
    return os.path.realpath(os.path.join(home(), "projects"))


def tilde(p):
    h = os.path.realpath(home())
    return "~" + p[len(h):] if p == h or p.startswith(h + "/") else p


def inside_projects(target):
    """Настоящий путь цели внутри ~/projects, не ссылка; иначе Refuse."""
    if not isinstance(target, str) or not target.startswith(("/", "~")):
        raise Refuse("bad", "цель — абсолютный путь")
    p = os.path.normpath(os.path.join(home(), target[2:]) if target.startswith("~/") else target)
    real = os.path.realpath(p)
    if real != p:
        raise Refuse("bad", "в пути цели есть ссылка или «..»: только настоящий путь")
    if not real.startswith(projects_root() + "/") or not os.path.isdir(real):
        raise Refuse("bad", "цель — папка внутри ~/projects")
    return real


def worktree_links(p, gd, common):
    """Связанная worktree: её gitdir — <common>/worktrees/<имя>, gitdir указывает обратно на p/.git, основная копия —
    папка над common; не заперта. Иначе Refuse."""
    if gd == common:
        raise Refuse("bad", "цель — основная копия, а не связанная worktree")
    if os.path.dirname(gd) != os.path.join(common, "worktrees"):
        raise Refuse("bad", "gitdir worktree лежит не в <репозиторий>/.git/worktrees")
    back = read_file(os.path.join(gd, "gitdir"), 4096)
    if back is None or os.path.realpath(back.strip()) != os.path.join(p, ".git"):
        raise Refuse("bad", "gitdir worktree не указывает обратно на неё")
    main = os.path.dirname(common)
    if os.path.basename(common) != ".git" or not os.path.isdir(main):
        raise Refuse("bad", "основная копия не найдена")
    if os.path.lexists(os.path.join(gd, "locked")):
        raise Refuse("yes", "worktree заперта (git worktree lock) — только «да» владельца словами")
    return main


def facts_worktree(target):
    """Удалить worktree «без своего»: связанная worktree, HEAD есть в ветке remote. Чистоту дерева проверяет
    exec_worktree после пальца (status до вопроса не запускается)."""
    p = inside_projects(target)
    with private_git(p) as g:
        main = worktree_links(p, g["gd"], g["common"])
        head = gitc(g, ["rev-parse", "--verify", "HEAD^{commit}"])
        remote = gitc(g, ["for-each-ref", "--contains", head, "--count=1", "--format=%(refname:short)",
                          "refs/remotes"])
        if not remote:
            raise Refuse("yes", "коммиты worktree есть только в ней — это не «без своего»: только «да» владельца словами")
        branch = gitc(g, ["rev-parse", "--abbrev-ref", "HEAD"])
        return {"path": p, "main": main, "gd": g["gd"], "head": head,
                "desc": f"удалить worktree {tilde(p)} (ветка {branch}, HEAD {head[:7]} есть в {remote}; "
                        "с незакоммиченным не удалю)"}


DEPLOY_URL = "https://github.com/{repo}.git"   # тесты подменяют на локальный голый репозиторий
GITHUB_RE = re.compile(r"(?:https://github\.com/|ssh://git@github\.com/|git@github\.com:)"
                       r"([A-Za-z0-9-]{1,39})/([A-Za-z0-9._-]{1,100}?)(?:\.git)?/?")
HEX40 = re.compile(r"[0-9a-f]{40}")
FETCH_TIMEOUT = 300


def github_repo(url):
    """owner/repo из remote.origin.url основной копии (.git/config окну роли закрыт на запись); не GitHub — отказ."""
    m = GITHUB_RE.fullmatch(url or "")
    if not m or m.group(2).strip(".") == "":
        raise Refuse("bad", "remote origin — не репозиторий GitHub: deploy только коммита из main по ответу GitHub")
    return f"{m.group(1)}/{m.group(2)}"


def deploy_copy(repo):
    """Своя копия STATE/handoff/deploy/<owner>__<repo> → (папка, env git): config свой, объекты — только с GitHub,
    объекты и ссылки роли сюда не подключаются (metis-0902)."""
    d = state("handoff", "deploy", repo.replace("/", "__"))
    if not os.path.isdir(os.path.join(d, ".git")):
        os.makedirs(d, mode=0o700, exist_ok=True)
        run_git(["init", "-q", "--template=", d], git_env(), os.path.dirname(d))
    gd = os.path.join(d, ".git")
    return d, git_env(gd, GIT_WORK_TREE=d, GIT_INDEX_FILE=os.path.join(gd, "index"))


def fetch_main(repo, d, env):
    """Живой ответ GitHub: fetch ветки по умолчанию (HEAD) в свою копию → sha вершины. Сбой — отказ до окна."""
    gh = P.merge_mod().gh_path() if P is not None else "gh"
    try:
        run_git(["-c", "credential.helper=", "-c", f"credential.helper=!{gh} auth git-credential", "fetch", "-q",
                 "--no-tags", DEPLOY_URL.format(repo=repo), "HEAD"], env, d, FETCH_TIMEOUT)
        tip = run_git(["rev-parse", "--verify", "FETCH_HEAD^{commit}"], env, d).decode("utf-8", "replace").strip()
    except (Refuse, OSError, subprocess.SubprocessError) as e:
        raise Refuse("bad", f"GitHub не ответил о main {repo} ({str(e)[:120]}) — без живого ответа deploy не "
                            "идёт") from None
    if not HEX40.fullmatch(tip):
        raise Refuse("bad", f"GitHub не дал вершину main {repo}")
    return tip


def in_main(repo, d, env, head, tip):
    """head — предок вершины main с GitHub (merge-base --is-ancestor в своей копии). Ссылки клона роли не смотрим."""
    try:
        r = subprocess.run(["git", "--no-optional-locks", "merge-base", "--is-ancestor", head, tip], cwd=d, env=env,
                           stdin=subprocess.DEVNULL, capture_output=True, timeout=120)
    except (OSError, subprocess.SubprocessError) as e:
        raise Refuse("bad", f"git merge-base не ответил: {type(e).__name__}") from None
    if r.returncode != 0:
        raise Refuse("merge", f"коммит {head[:12]} не в main {repo} по ответу GitHub — deploy только слитого через "
                              "шлюз: сначала PR и слияние")


_DX = None


def exec_mod():
    """lib/deploy_exec.py — что исполняет выкладка кроме кода сайта: поле exec ключа закрепления (metis-0861)."""
    global _DX
    if _DX is None:
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "pantheon_deploy_exec", os.path.join(os.path.dirname(os.path.abspath(__file__)), "deploy_exec.py"))
        _DX = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(_DX)
    return _DX


def facts_deploy(target):
    """Выкладка: основная копия (не worktree, не .claude/ и не кэш окна) — откуда HEAD и remote origin, только как
    данные. Коммит HEAD должен быть в main по живому ответу GitHub (fetch в свою копию STATE и
    merge-base --is-ancestor с FETCH_HEAD, fail-closed); deploy.sh — байты этого коммита из своей копии. Исполняет их
    exec_deploy в своей копии на этом коммите, не в дереве роли (metis-0902)."""
    p = inside_projects(target)
    if "/.claude/" in p + "/" or p.startswith(caches() + "/"):
        raise Refuse("bad", "deploy — не из папки .claude/ и не из кэша окна роли")
    with private_git(p) as g:
        if g["gd"] != g["common"]:
            raise Refuse("bad", "deploy — только из основной копии репозитория, не из worktree")
        head = gitc(g, ["rev-parse", "--verify", "HEAD^{commit}"])
        repo = github_repo(g["keys"].get("remote.origin.url"))
    if not HEX40.fullmatch(head):
        raise Refuse("bad", "HEAD основной копии — не sha коммита")
    allowed = P.merge_mod().allowed_repos() if P is not None else set()
    if repo.lower() not in allowed:   # как остальные пути (metis-1387): чужой origin не получает ни fetch, ни окно
        raise Refuse("bad", f"{repo} не из [merge_repos] в policy.toml — deploy только репозитория из списка")
    d, env = deploy_copy(repo)
    in_main(repo, d, env, head, fetch_main(repo, d, env))
    tree = run_git(["ls-tree", head, "--", "deploy.sh"], env, d).decode("utf-8", "replace").strip()
    if not re.match(r"100(?:644|755) blob [0-9a-f]{40}\tdeploy\.sh$", tree):
        raise Refuse("bad", "в коммите HEAD нет deploy.sh обычным файлом")
    data = run_git(["cat-file", "blob", f"{head}:deploy.sh"], env, d)
    if len(data) > SCRIPT_MAX:
        raise Refuse("bad", "deploy.sh больше 1 МБ")
    digest = hashlib.sha256(data).hexdigest()
    ex, ex_why = exec_mod().digest(run_git(["ls-tree", "-r", "-z", "--full-tree", head], env, d, 120), data,
                                   lambda obj: run_git(["cat-file", "blob", obj], env, d))
    return {"path": p, "repo": repo, "copy": d, "head": head, "script": digest, "bytes": data,
            "exec": ex, "exec_why": ex_why,
            "desc": f"выложить {tilde(p)} на коммите {head[:12]} из main {repo} (ответ GitHub): deploy.sh "
                    f"{digest[:12]}, в своей копии, не в папке роли"}


CDP_PORTS = {"comet": 9333, "chrome": 9334}   # = browser.BROWSERS (сверяет test_handoff)


def facts_cdp(target):
    if target not in CDP_PORTS:
        raise Refuse("bad", f"демон — {' или '.join(CDP_PORTS)}")
    return {"browser": target, "port": CDP_PORTS[target],
            "desc": f"перезапустить демон CDP {target} (порт {CDP_PORTS[target]}); {target} спросит «Разрешить»"}


LAUNCHCTL = "/bin/launchctl"
LABEL_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,120}")   # метка launchd: без «/» — цель gui/<uid>/<метка> не уведёт
SERVICES_HOW = "`pantheon policy set services.<направление> <имя> <метка launchd> --task <id>`"


def facts_service(name, win):
    """Служба по имени из [services.<win>] policy.toml. win — окно по месту папки заявки, None — не окно роли. Нет
    реестра, имени или годной метки, битый policy.toml, служба чужого направления — отказ (fail-closed)."""
    if not win:
        raise Refuse("bad", "service-restart — только из окна направления: по окну видно, чья служба")
    try:
        reg = P.merge_mod().policy_doc(quiet=FileNotFoundError).get("services") if P is not None else None
    except (OSError, ValueError) as e:
        raise Refuse("bad", f"реестр не читается: policy.toml битый или недоступен ({type(e).__name__}); "
                     "чинит владелец") from None
    reg = {w: s for w, s in reg.items() if isinstance(s, dict)} if isinstance(reg, dict) else {}
    if name not in reg.get(win, {}):
        other = sorted(w for w, s in reg.items() if name in s)
        if other:
            raise Refuse("bad", f"«{name}» — служба направления {', '.join(other)}, а не {win}")
        raise Refuse("bad", f"службы «{name}» нет в реестре [services.{win}] policy.toml; вносит владелец: {SERVICES_HOW}")
    label = reg[win][name]
    if not isinstance(label, str) or not LABEL_RE.fullmatch(label):
        raise Refuse("bad", f"в реестре [services.{win}] у «{name}» не метка launchd")
    return {"name": name, "label": label,
            "desc": f"перезапустить службу {name} (launchd {label}) направления {win}"}


FACTS = {"worktree-remove": facts_worktree, "deploy": facts_deploy, "cdp-restart": facts_cdp,
         "service-restart": facts_service}


def describe(req):
    """(текст окна, факты) по заявке: факты — живые, на момент вызова. Кто просит — окно по месту папки."""
    kind, target = req.get("kind"), req.get("target")
    bad = touch_refusal(kind, target, req.get("why") or "")
    if bad:
        raise bad
    facts = facts_service(target, req.get("window")) if kind == "service-restart" else FACTS[kind](target)
    who = req.get("window") or "сессия владельца"
    role = f" ({req['role']} со слов заявки)" if req.get("role") else ""
    why = f" Зачем: {req['why']}." if req.get("why") else ""
    tail = "Палец разрешит только это действие, один раз."
    if kind == "deploy" and not facts.get("exec") and pin_window(req.get("window"), facts, need_exec=False):
        tail += f" Закрепления нет: {str(facts.get('exec_why'))[:90]}."
    if kind == "deploy" and pin_window(req.get("window"), facts):
        tail = (f"Палец закрепит deploy.sh {facts['script'][:12]} и файлы выкладки {facts['exec'][:12]} за {who}: "
                "дальше выкладки из main этим окном — без пальца, пока они те же.")
    text = (f"{facts['desc'][0].upper()}{facts['desc'][1:]}. Просит {who}{role}, задача {req.get('task')}.{why} "
            f"{tail}")
    if not showable(text):
        raise no_touch("unshowable", f" (текст окна {len(text)} знаков, предел {WINDOW_MAX})")
    return text, facts


def sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# --- закрепление выкладки за окном направления (metis-0861) ----------------------------------------------------------

PIN_FILE = "deploy-pins.jsonl"   # в owner-log: пишет только проход после пальца, сессии Claude туда не пишут (guard)
LOG_LOCK_WAIT = 60   # с: сколько дописывание .jsonl в owner-log ждёт уборку и доску
PIN_RATE = 6                     # выкладок без пальца на репозиторий за час; сверх — снова окно Touch ID
PIN_KEYS = ("window", "repo", "path", "script", "exec")


def pin_window(win, facts, need_exec=True):
    """Окно направления, в чьих папках реестра лежит основная копия, → его имя (закрепление возможно), иначе None.
    Ваша сессия, мастерская, задачи и чужое направление — только разовый палец. Файлы выкладки не разобрать
    (facts["exec"] пуст, deploy_exec) — тоже разовый палец на каждую выкладку."""
    if not win or P is None or (need_exec and not facts.get("exec")):
        return None
    O = P.outside_mod()
    roots = O.registry(win)
    return win if roots and O.inside(os.path.realpath(facts["path"]), roots) else None


def pin_key(win, facts):
    return {"window": win, "repo": facts["repo"].lower(), "path": facts["path"], "script": facts["script"],
            "exec": facts["exec"]}


def _read_jsonl(path):
    out = []
    for ln in (read_file(path, limit=1024 * 1024) or "").splitlines():
        with contextlib.suppress(ValueError):
            e = json.loads(ln)
            if isinstance(e, dict):
                out.append(e)
    return out


def pinned(win, facts):
    """Закрепление в силе: последняя строка pin со всеми полями ключа и после неё нет unpin этого репозитория."""
    if not pin_window(win, facts):
        return False
    key, on = pin_key(win, facts), False
    for e in _read_jsonl(state("owner-log", PIN_FILE)):
        if e.get("op") == "pin" and all(e.get(k) == key[k] for k in PIN_KEYS):
            on = True
        elif e.get("op") == "unpin" and e.get("repo") == key["repo"]:
            on = False
    return on


def deploys_log():
    return state("handoff", "deploys.jsonl")


def last_deploy(repo):
    rows = [e for e in _read_jsonl(deploys_log()) if e.get("repo") == repo.lower() and e.get("state") == "done"]
    return rows[-1] if rows else None


def standing_ok(win, facts):
    """Выкладка без пальца: закреплено за этим окном, коммит не тот же, что выложен последним, и не больше PIN_RATE за
    час. Иначе — обычное окно Touch ID (не отказ)."""
    if not pinned(win, facts):
        return False
    prev = last_deploy(facts["repo"])
    if prev and prev.get("head") == facts["head"]:
        return False
    hour = [e for e in _read_jsonl(deploys_log()) if e.get("repo") == facts["repo"].lower() and e.get("standing")
            and e.get("state") == "started" and now() - float(e.get("t") or 0) < 3600]   # попытки, не только готовые
    return len(hour) < PIN_RATE


def owner_append(name, line):
    d = state("owner-log")
    if os.path.islink(d):
        raise OSError("owner-log — ссылка")
    os.makedirs(d, mode=0o700, exist_ok=True)
    with _trim_lock(name):
        fd = os.open(os.path.join(d, name), os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "a", encoding="utf-8") as fh:
            fh.write(line)


@contextlib.contextmanager
def _trim_lock(name):
    """owner-log/*.jsonl уборка (watch.owner_logs) переписывает под P.lock("board") — дописываем под ней же, иначе
    строка, дописанная во время перезаписи, пропадёт (metis-1663). Прочие журналы уборка не переписывает. Занята
    дольше LOG_LOCK_WAIT (её держит и проход доски) — OSError, строка не записана."""
    if not name.endswith(".jsonl"):
        yield
        return
    end = time.monotonic() + LOG_LOCK_WAIT
    while True:
        with P.lock("board", block=False) as got:
            if got:
                yield
                return
        if time.monotonic() >= end:
            raise OSError(f"блокировка board занята дольше {LOG_LOCK_WAIT:g} с — в owner-log/{name} не записано")
        time.sleep(0.1)


def write_pin(req, facts, digest):
    owner_append(PIN_FILE, json.dumps({"op": "pin", **pin_key(req["window"], facts), "id": req["id"],
                                       "approve": digest, "time": now()}, ensure_ascii=False) + "\n")


def note_deploy(req, facts, st, standing):
    _append(deploys_log(), {"t": now(), "repo": facts["repo"].lower(), "head": facts["head"], "state": st,
                            "window": req.get("window"), "id": req["id"], "standing": standing})


# --- исполнение после пальца -----------------------------------------------------------------------------------------

def exec_worktree(req, facts):
    """Факты только что собраны заново (process → describe): gitdir, commondir, config.worktree самой worktree
    проверены. Здесь — HEAD тот же и дерево чистое (status частным GIT_DIR), затем папка worktree и её gitdir
    удаляются (как `git worktree remove`, но без git с config роли)."""
    p = facts["path"]
    with private_git(p) as g:
        worktree_links(p, g["gd"], g["common"])
        if g["gd"] != facts["gd"] or gitc(g, ["rev-parse", "--verify", "HEAD^{commit}"]) != facts["head"]:
            raise Refuse("bad", "HEAD или gitdir worktree сменились после пальца")
        d = dirty(g, p)
        if d:
            raise Refuse("yes", f"в worktree есть своё ({d.splitlines()[0][:80]}) — не удаляю: только «да» словами")
        shutil.rmtree(p)
        shutil.rmtree(g["gd"], ignore_errors=True)
    return f"worktree {tilde(p)} удалена"


def deploy_deps(d, env, fh, log):
    """Зависимости своей копии ставит она сама (`<pm> install --frozen-lockfile` или `npm ci`, как outside), а не
    берёт node_modules роли. Нет package.json — ставить нечего."""
    if P is None:
        return
    O = P.outside_mod()
    pkg = O._pkg(d)
    if not pkg:
        return
    pm = O.package_manager(d, pkg)
    argv = [pm, "install", "--frozen-lockfile"] if pm in ("pnpm", "yarn") else [pm, "ci"]
    fh.write(f"$ {' '.join(argv)}  (зависимости своей копии)\n")
    fh.flush()
    try:
        r = subprocess.run(argv, cwd=d, env=env, stdin=subprocess.DEVNULL, stdout=fh, stderr=subprocess.STDOUT,
                           timeout=DEPLOY_TIMEOUT)
    except (OSError, subprocess.SubprocessError) as e:
        raise Refuse("bad", f"{pm} не запустился в своей копии ({type(e).__name__}), журнал {tilde(log)}") from None
    if r.returncode != 0:
        raise Refuse("bad", f"{pm} не поставил зависимости своей копии (код {r.returncode}), журнал {tilde(log)}")


def exec_deploy(req, facts):
    """Факты только что собраны заново (живой ответ GitHub). Своя копия STATE ставится на коммит (checkout -f,
    reset --hard, clean -ffdx), HEAD = коммит и status с неотслеживаемыми и игнорируемыми пуст; затем зависимости
    ставит сама копия, ключи — только из STATE/outside/env (как dev-ключи outside), и исполняются байты deploy.sh
    этого коммита (хеш = показанный) через bash -s с cwd = своя копия. Дерево и индекс роли не участвуют: ни
    node_modules, ни skip-worktree основной копии на выкладку не влияют."""
    data = facts["bytes"]
    if hashlib.sha256(data).hexdigest() != facts["script"]:
        raise Refuse("bad", "байты deploy.sh не те, что показаны")
    d, head = facts["copy"], facts["head"]
    gd = os.path.join(d, ".git")
    env = git_env(gd, GIT_WORK_TREE=d, GIT_INDEX_FILE=os.path.join(gd, "index"))
    for args in (["checkout", "-q", "-f", "--detach", head], ["reset", "-q", "--hard", head], ["clean", "-q", "-ffdx"]):
        run_git(args, env, d, 300)
    if run_git(["rev-parse", "--verify", "HEAD^{commit}"], env, d).decode("utf-8", "replace").strip() != head:
        raise Refuse("bad", f"своя копия не на коммите {head[:12]}")
    left = run_git(["status", "--porcelain", "--untracked-files=all", "--ignored"], env, d, 120)
    if left.strip():
        raise Refuse("bad", f"своя копия не чистая ({left.decode('utf-8', 'replace').splitlines()[0][:80]})")
    if os.path.lexists(os.path.join(d, ".gitmodules")):
        raise Refuse("yes", ".gitmodules — подмодули не выкладываю: только «да» владельца словами")
    os.makedirs(state("handoff", "runs"), mode=0o700, exist_ok=True)
    out = state("handoff", "runs", f"{req['id']}.log")
    base = {"HOME": home(), "PATH": (P.run_env()["PATH"] if P is not None else SAFE_PATH), "LANG": "en_US.UTF-8"}
    keys = P.outside_mod().dev_keys(facts["repo"])[0] if P is not None else {}
    with open(out, "a", encoding="utf-8") as fh:
        deploy_deps(d, base, fh, out)
        # ровно показанные байты из коммита через stdin (bash -s), а не файл с диска
        r = subprocess.run(["/bin/bash", "-s"], input=data, cwd=d, stdout=fh, stderr=subprocess.STDOUT,
                           timeout=DEPLOY_TIMEOUT, env={**keys, **base})
    if r.returncode != 0:
        raise Refuse("bad", f"deploy.sh упал с кодом {r.returncode}, журнал {tilde(out)}")
    after = run_git(["status", "--porcelain", "--untracked-files=all"], env, d, 120).decode("utf-8", "replace").strip()
    tail = f"; после выкладки своя копия изменилась: {after.splitlines()[0][:80]}" if after else ""
    return f"deploy.sh прошёл на коммите {head[:12]} в своей копии, журнал {tilde(out)}{tail}"


def exec_cdp(req, facts):
    port, browser = facts["port"], facts["browser"]
    r = subprocess.run(["/usr/sbin/lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-t"], capture_output=True,
                       text=True, timeout=10)
    for pid in {int(x) for x in r.stdout.split() if x.isdigit()}:
        cmd = subprocess.run(["/bin/ps", "-o", "command=", "-p", str(pid)], capture_output=True, text=True,
                             timeout=10).stdout
        if "cdp-daemon.mjs" not in cmd:
            raise Refuse("bad", f"порт {port} держит не демон CDP — не трогаю")
        with contextlib.suppress(ProcessLookupError):
            os.kill(pid, signal.SIGTERM)
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and subprocess.run(
            ["/usr/sbin/lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-t"], capture_output=True, text=True,
            timeout=10).stdout.strip():
        time.sleep(0.5)
    B = P.browser_mod()
    with contextlib.suppress(OSError):
        os.unlink(B.root(f"start-{browser}"))          # отметка «запуск был недавно» — палец владельца её снимает
    try:
        B.ensure_daemon(browser, "Перезапуск демона по Touch ID владельца")
    except Exception as e:  # noqa: BLE001 — Fail браузера и сбой запуска — итог «не вышло»
        raise Refuse("bad", str(e)[:200]) from None
    return f"демон {browser} перезапущен"


def exec_service(req, facts):
    """`launchctl kickstart -k` службы сессии владельца. Метка — из реестра, прочитанного после пальца."""
    try:
        r = subprocess.run([LAUNCHCTL, "kickstart", "-k", f"gui/{os.getuid()}/{facts['label']}"], capture_output=True,
                           text=True, timeout=60, stdin=subprocess.DEVNULL, env={"HOME": home(), "PATH": SAFE_PATH})
    except (OSError, subprocess.SubprocessError) as e:
        raise Refuse("bad", f"launchctl не отработал ({type(e).__name__}) — перезапуск {facts['name']} не "
                            "подтверждён") from None
    if r.returncode != 0:
        why = (r.stderr.strip() or r.stdout.strip() or "без текста").splitlines()[-1][:200]
        raise Refuse("bad", f"служба {facts['name']} не перезапущена: launchctl, код {r.returncode} — {why}")
    return f"служба {facts['name']} ({facts['label']}) перезапущена"


EXEC = {"worktree-remove": exec_worktree, "deploy": exec_deploy, "cdp-restart": exec_cdp,
        "service-restart": exec_service}


# --- заявки ----------------------------------------------------------------------------------------------------------

def err(text, code=2):
    print(text, file=sys.stderr)
    return code


def new_id():
    return datetime.fromtimestamp(now()).strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(3)


def _is_dir(p):
    try:
        return stat.S_ISDIR(os.lstat(p).st_mode)
    except OSError:
        return False


def queue_dirs():
    """[(папка заявок, окно)]: окно None — очередь STATE, иначе имя окна по папке кэша (не из текста заявки)."""
    out = [(state("handoff", "queue"), None)]
    with contextlib.suppress(OSError):
        for name in sorted(os.listdir(caches())):
            d = os.path.join(caches(), name, "handoff")
            if WINDOW_RE.fullmatch(name) and _is_dir(d) and not os.path.islink(os.path.join(caches(), name)):
                out.append((d, name))
    return out


def read_file(path, limit=REQ_MAX, raw=False):
    """Обычный свой файл без ссылок → текст (raw — байты); иначе None."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    with os.fdopen(fd, "rb") as fh:
        st = os.fstat(fh.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_nlink != 1 or st.st_size > limit:
            return None
        data = fh.read(limit + 1)
        return data if raw else data.decode("utf-8", "replace")


def load_req(path):
    raw = read_file(path)
    if raw is None:
        return None, None
    with contextlib.suppress(ValueError):
        req = json.loads(raw)
        if isinstance(req, dict) and ID_RE.fullmatch(str(req.get("id"))) and \
                os.path.basename(path) == f"{req['id']}.req.json":
            return req, raw
    return None, raw


def write_atomic(path, data):
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False)
    os.replace(tmp, path)


def parse_opts(args, known, flags=()):
    pos, kv, i = [], {}, 0
    while i < len(args):
        a = args[i]
        if a == "--":
            pos += args[i + 1:]
            break
        if a in flags:
            kv[a] = True
        elif a in known:
            if i + 1 >= len(args) or a in kv:
                raise ValueError(f"{a}: нужно одно значение")
            kv[a] = args[i + 1]
            i += 1
        elif a.startswith("--"):
            raise ValueError(f"неизвестный флаг {a}")
        else:
            pos.append(a)
        i += 1
    return pos, kv


def who():
    role = os.environ.get("PANTHEON_ROLE") or ""
    win = None
    tmp = os.environ.get("PANTHEON_TMP")
    if tmp:
        win = os.path.basename(os.path.dirname(os.path.realpath(tmp)))
    return (win if win and WINDOW_RE.fullmatch(win) else None), (role if ROLE_RE.fullmatch(role) else None)


def cmd_route(args):
    try:
        pos, kv = parse_opts(args, ("--source", "--task"))
    except ValueError as e:
        return err(f"pantheon handoff route: {e}")
    text = " ".join(pos).strip()
    src = kv.get("--source", "role")
    if not text or src not in SOURCES:
        return err("вызов: pantheon handoff route [--source " + "|".join(SOURCES) + "] [--task ID] [--] <текст отказа>")
    if ordinary(text, src):
        print("Пантеон: это сбой обычной команды (команды нет), а не отказ браузера — поправь команду.")
        return 0
    key, _, outcome, _ = route(text)
    win, role = who()
    try:
        cwd = os.getcwd()
    except OSError:   # рабочую папку удалили (убранная копия) — совет всё равно нужен (metis-1567)
        cwd = None
    own = finance_here(win, cwd)
    if not (own and key == "browser"):   # снимает сама — никому не передано
        log(src, key, outcome, local=bool(os.environ.get("PANTHEON_TMP")), window=win, role=role,
            task=kv.get("--task"))
    print(hint(text, src, own))
    return 0


def cmd_touch(args):
    try:
        pos, kv = parse_opts(args, ("--task", "--why", "--wait"))
        wait = min(int(kv.get("--wait", "0")), WAIT_MAX)
        if wait < 0:
            raise ValueError("--wait: секунды, 0 и больше")
    except ValueError as e:
        return err(f"pantheon handoff touch: {e}")
    if len(pos) != 2 or not TASK_RE.fullmatch(kv.get("--task", "")):
        return err("вызов: pantheon handoff touch <вид> <цель> --task ID [--why \"зачем\"] [--wait С]; виды: "
                   + ", ".join(TOUCH_KINDS))
    win, role = who()
    req = {"id": new_id(), "kind": pos[0], "target": pos[1], "task": kv["--task"], "why": kv.get("--why", "").strip(),
           "role": role, "created": now()}
    in_window = bool(os.environ.get("PANTHEON_TMP"))
    try:
        if len(req["why"]) > WHY_MAX:
            raise no_touch("unshowable", f" («зачем» длиннее {WHY_MAX} знаков — короче)")
        text, _ = describe(dict(req, window=win))
    except Refuse as e:
        log("role", e.key, e.channel if e.channel in OUTCOME_RU else "refused", local=in_window, window=win,
            role=role, task=req["task"])
        print(f"pantheon handoff touch: отказ — {e}. {NO_TERMINAL}", file=sys.stderr)
        return 2
    except (OSError, subprocess.SubprocessError) as e:
        return err(f"pantheon handoff touch: факты не собрать ({type(e).__name__}: {e})")
    req["text"], req["sha"] = text, sha(text)
    d = own_dir()
    write_atomic(os.path.join(d, f"{req['id']}.req.json"), req)
    log("role", "touch", "waiting", local=in_window, window=win, role=role, task=req["task"], id=req["id"])
    print(f"заявка {req['id']}: владелец увидит окно Touch ID с текстом:\n  {text}\n"
          f"Итог — pantheon handoff status {req['id']}")
    if wait:
        return wait_result(d, req["id"], wait)
    return 0


def wait_result(d, rid, wait):
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        res = read_result(d, rid)
        if res and res.get("state") in FINAL:
            print(f"итог {rid}: {res['state']} — {res.get('note', '')}")
            return 0 if res["state"] == "done" else 1
        time.sleep(2)
    print(f"итога {rid} ещё нет — pantheon handoff status {rid}")
    return 75


def read_result(d, rid):
    raw = read_file(os.path.join(d, f"{rid}.result.json"))
    with contextlib.suppress(TypeError, ValueError):
        r = json.loads(raw)
        return r if isinstance(r, dict) else None
    return None


def cmd_status(args):
    rows = []
    for d, win in queue_dirs():
        with contextlib.suppress(OSError):
            for n in sorted(os.listdir(d)):
                m = re.fullmatch(r"(\d{8}-\d{6}-[0-9a-f]{6})\.(req|result)\.json", n)
                if not m or (args and m.group(1) != args[0]):
                    continue
                if m.group(2) == "req":
                    req, _ = load_req(os.path.join(d, n))
                    if req:
                        rows.append(f"{m.group(1)}  ждёт Touch ID  {win or 'владелец'}  {str(req.get('text'))[:160]}")
                else:
                    res = read_result(d, m.group(1)) or {}
                    rows.append(f"{m.group(1)}  {res.get('state')}  {win or 'владелец'}  {str(res.get('note'))[:160]}")
    print("\n".join(rows) if rows else "заявок нет")
    return 0


def cmd_cancel(args):
    if len(args) != 1 or not ID_RE.fullmatch(args[0]):
        return err("вызов: pantheon handoff cancel ID")
    p = os.path.join(own_dir(), f"{args[0]}.req.json")
    try:
        os.unlink(p)
    except OSError:
        return err(f"заявки {args[0]} в своей очереди нет", 1)
    print(f"заявка {args[0]} снята")
    return 0


# --- проход ----------------------------------------------------------------------------------------------------------

def ask(text):
    """Окно Touch ID — помощник слияния (lib/merge.py ask: 0 палец, 1 отказ, 2 не показать, 3 ответа нет, None нет помощника)."""
    return P.merge_mod().ask(text)


def finish(d, req, st, note, outcome, win):
    write_atomic(os.path.join(d, f"{req['id']}.result.json"),
                 {"id": req["id"], "state": st, "note": str(note)[:400], "t": now()})
    log("role", "touch", outcome, window=win, role=req.get("role"), task=req.get("task"), id=req.get("id"))


def approve_line(req, digest):
    owner_append("handoff-approve.log", f"{datetime.fromtimestamp(now()).astimezone().isoformat(timespec='seconds')} "
                                        f"handoff-approve {req['id']} {digest}\n")


def standing_alert(req, facts, st, note):
    prev = last_deploy(facts["repo"])
    back = (f"откат: основная копия на {prev['head'][:12]} и `pantheon handoff touch deploy {tilde(facts['path'])}`"
            if prev and prev.get("head") != facts["head"] else "прошлой выкладки в журнале нет")
    P.alert(f"выкладка без пальца: {facts['repo']} {facts['head'][:12]} окном {req.get('window')} (deploy.sh "
            f"{facts['script'][:12]} закреплён), итог {st}: {str(note)[:160]}; {back}", "handoff")


def retry_mark(req):
    return state("handoff", "retry", req["id"])


def ingest_logs():
    """Строки журнала отказов из кэшей окон → STATE (окно STATE не пишет)."""
    for d, win in queue_dirs()[1:]:
        p = os.path.join(d, "log.jsonl")
        taken = f"{p}.{os.getpid()}.taken"
        try:
            os.rename(p, taken)
        except OSError:
            continue
        raw = read_file(taken, limit=1024 * 1024) or ""
        with contextlib.suppress(OSError):
            os.unlink(taken)
        for ln in raw.splitlines():
            with contextlib.suppress(ValueError, TypeError):
                e = json.loads(ln)
                if isinstance(e, dict):
                    clean = entry(e.get("source"), e.get("kind"), e.get("outcome"), role=e.get("role"),
                                  task=e.get("task"), id=e.get("id"), window=win)   # окно — по месту, не из строки
                    clean["t"] = min(float(e.get("t", now())), now())
                    _append(log_path(), clean)


def process(d, win, name):
    path = os.path.join(d, name)
    req, raw = load_req(path)
    if req is None:
        with contextlib.suppress(OSError):
            os.unlink(path)
        return
    req["window"] = win
    if now() - float(req.get("created") or 0) > REQ_TTL:
        with contextlib.suppress(OSError):
            os.unlink(path)
        return finish(d, req, "dropped", f"заявка старше {REQ_TTL // 60} мин — снята, подай заново", "dropped", win)
    try:
        text, facts0 = describe(req)
    except Refuse as e:
        with contextlib.suppress(OSError):
            os.unlink(path)
        return finish(d, req, "refused", str(e), e.channel if e.channel in OUTCOME_RU else "refused", win)
    except (OSError, subprocess.SubprocessError) as e:
        with contextlib.suppress(OSError):
            os.unlink(path)
        return finish(d, req, "failed", f"факты не собрать: {type(e).__name__}", "failed", win)
    if text != req.get("text") or sha(text) != req.get("sha"):
        with contextlib.suppress(OSError):
            os.unlink(path)
        return finish(d, req, "dropped", "действие изменилось с заявки — подай новую заявку", "dropped", win)
    # metis-0861: deploy.sh этого окна закреплён прошлым пальцем владельца — окна Touch ID нет; всё прочее как после пальца
    standing = req.get("kind") == "deploy" and standing_ok(win, facts0)
    shown = sha(text)
    if standing:
        code = 0
    else:
        with contextlib.suppress(OSError):
            if now() - os.stat(retry_mark(req)).st_mtime < RETRY_SEC:
                return None
        if P.idle_sec() > PRESENT_SEC:
            return None
        code = ask(text)
    if code is None or code == 2:
        P.alert_once("handoff-window", str(code), "Touch ID для действий роли: окно не показать (помощника нет или "
                     "проход не в сессии владельца) — заявки ждут", "handoff")
        return None
    if code == 3:
        os.makedirs(os.path.dirname(retry_mark(req)), mode=0o700, exist_ok=True)
        with open(retry_mark(req), "w"):
            pass
        return None
    if code != 0:
        with contextlib.suppress(OSError):
            os.unlink(path)
        return finish(d, req, "declined", "владелец отказал в окне Touch ID", "declined", win)
    # палец: заявка та же (байты), факты те же (текст, его sha256 = показанный) — иначе новый вопрос
    req2, raw2 = load_req(path)
    if req2 is None or raw2 != raw:
        with contextlib.suppress(OSError):
            os.unlink(path)
        return finish(d, req, "dropped", "заявку сменили или сняли, пока окно было открыто — палец не засчитан",
                      "dropped", win)
    req2["window"] = win
    try:
        text2, facts = describe(req2)
    except (Refuse, OSError, subprocess.SubprocessError) as e:
        with contextlib.suppress(OSError):
            os.unlink(path)
        return finish(d, req, "dropped", f"изменилось после пальца — новый вопрос ({e})", "dropped", win)
    if sha(text2) != shown:
        with contextlib.suppress(OSError):
            os.unlink(path)
        return finish(d, req, "dropped", "действие изменилось после пальца — новый вопрос", "dropped", win)
    taken = f"{path}.taken"
    try:
        os.rename(path, taken)   # одно применение: второй проход эту заявку уже не найдёт
    except OSError:
        return None
    deploy = req2["kind"] == "deploy"
    st, note = "failed", ""
    try:
        # под замком прохода, на свежих фактах: закрепление всё ещё в силе (те же скрипт, файлы, окно, папка, репозиторий)
        if standing and not standing_ok(win, facts):
            st, note = "dropped", "закрепление выкладки не в силе — подай заявку заново: будет окно Touch ID"
        else:
            if not standing:
                approve_line(req2, shown)
                if deploy and pin_window(win, facts):
                    write_pin(req2, facts, shown)
            if deploy:   # намерение до запуска: PIN_RATE считает попытки, запуск не пропадёт из журнала при сбое ниже
                note_deploy(req2, facts, "started", standing)
            note = EXEC[req2["kind"]](req2, facts)
            st = "done"
    except Refuse as e:
        note = str(e)
    except Exception as e:  # noqa: BLE001 — сбой исполнителя — итог роли, проход идёт дальше
        note = f"{type(e).__name__}: {e}"[:300]
    finally:
        with contextlib.suppress(OSError):
            os.unlink(taken)
        # итог роли, тревога и журнал — каждый под своей защитой: сбой одного не отменяет остальные
        try:
            finish(d, req2, st, note, st, win)
        except Exception as e:  # noqa: BLE001 — итог не записан; тревога и журнал ниже всё равно пишутся
            with contextlib.suppress(Exception):
                P.alert_once("handoff-finish", req2["id"], f"handoff: итог заявки {req2['id']} не записан — "
                             f"{type(e).__name__}: {e}", "handoff")
        if deploy and note and st != "dropped":
            if standing:
                with contextlib.suppress(Exception):
                    standing_alert(req2, facts, st, note)
            with contextlib.suppress(Exception):
                note_deploy(req2, facts, st, standing)
    return None


def sweep(d):
    with contextlib.suppress(OSError):
        for n in os.listdir(d):
            if n.endswith(".result.json"):
                p = os.path.join(d, n)
                with contextlib.suppress(OSError):
                    if now() - os.lstat(p).st_mtime > RESULT_TTL:
                        os.unlink(p)


def pending():
    """Есть дело для прохода: заявка или строки журнала в кэше окна."""
    for d, win in queue_dirs():
        with contextlib.suppress(OSError):
            for n in os.listdir(d):
                if n.endswith(".req.json") or (win and n == "log.jsonl"):
                    return True
    return False


def cmd_run():
    if "CLAUDECODE" in os.environ or "CLAUDE_CODE_ENTRYPOINT" in os.environ:
        return err("pantheon handoff run: только плановый проход, не из окна Claude Code")
    with P.lock("handoff-run", block=False) as got:
        if not got:
            return 0
        ingest_logs()
        for d, win in queue_dirs():
            try:
                names = sorted(n for n in os.listdir(d) if n.endswith(".req.json"))
            except OSError:
                continue
            for n in names:
                try:
                    process(d, win, n)
                except Exception as e:  # noqa: BLE001 — одна заявка не останавливает остальные
                    P.alert_once("handoff-run", type(e).__name__, f"handoff: заявка {n} — {type(e).__name__}: {e}",
                                 "handoff")
            sweep(d)
    return 0


USAGE = ("pantheon handoff route [--source S] [--task ID] [--] <текст отказа> | touch <вид> <цель> --task ID "
         "[--why …] [--wait С] | status [ID] | cancel ID | unpin OWNER/REPO | run")


def cmd_unpin(args):
    """Снять закрепления выкладки репозитория: только вне Claude Code (owner-log сессии не пишут), дальше — палец."""
    who = P._plugin_map_mod("owner_tty")
    if who.by_agent():
        return err(f"pantheon handoff unpin: только в вашем терминале, не из Claude Code, Codex или Kimi. {who.HINT}")
    if len(args) != 1 or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*/[A-Za-z0-9][A-Za-z0-9_.-]*", args[0]):
        return err("вызов: pantheon handoff unpin OWNER/REPO")
    try:
        owner_append(PIN_FILE, json.dumps({"op": "unpin", "repo": args[0].lower(), "time": now()}) + "\n")
    except OSError as e:
        return err(f"pantheon handoff unpin: закрепления НЕ сняты, повторите — {e}", 1)
    print(f"закрепления выкладки {args[0]} сняты: следующая выкладка — снова с окном Touch ID")
    return 0


def main(rest):
    if not rest:
        return err(USAGE)
    cmd, args = rest[0], rest[1:]
    if cmd == "route":
        return cmd_route(args)
    if cmd == "touch":
        return cmd_touch(args)
    if cmd == "status":
        return cmd_status(args)
    if cmd == "cancel":
        return cmd_cancel(args)
    if cmd == "unpin":
        return cmd_unpin(args)
    if cmd == "run" and not args:
        return cmd_run()
    return err(USAGE)
