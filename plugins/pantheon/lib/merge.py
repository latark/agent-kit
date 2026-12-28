"""Слияние PR ядра одним Touch ID (metis-0285; владелец выбрал Touch ID, Зевс 19.10).

PR ядра защит (Д3) агенты не сливают: его сливает владелец. Чтобы не набирать gh в терминале, роль ставит заявку, а
плановый проход (launchd, сессия владельца, вне песочницы окон) показывает системное окно Touch ID и после пальца
сливает ровно проверенный коммит.

  pantheon merge request <N> -R <owner/repo>   заявка: STATE/merge-queue/<owner>__<repo>__<N>.json (папка 0700,
                                                файл 0600) с head SHA PR сейчас. Репозиторий — из [merge_repos]
                                                metis-pantheon (policy.toml); шлюз проверяется сразу (кроме CI в работе)
  pantheon merge request <N> -R <owner/repo> --restart <окно>   то же, и окно (metis-1153, вариант А владельца 14.11):
                                                имя — из реестра окон domains.json, не Зевс (иначе заявки нет, код 2),
                                                только у одного PR; окно Touch ID называет его, и после слияния по
                                                этому Touch ID проход один раз перезапускает именно его
                                                (watch.restart_merged: метка restart-owner/merge-…@<окно>, повтор той
                                                же заявки второго перезапуска не даёт). Слито фразой — не перезапуск,
                                                а тревога; итог — событие restart в merge.jsonl
  pantheon merge request <N1> <N2> … -R <owner/repo>   пачка (metis-0668, до MAX_BATCH PR одного репозитория):
                                                по заявке на каждый PR с полем batch — номера в порядке слияния;
                                                шлюз не пройден хоть у одного — заявок нет ни на один
                                                Каждая заявка несёт summary (metis-1347): «Closes …» и первые строки
                                                тела PR через plain(), не длиннее BODY_MAX — в выводе, merge status и
                                                уведомлении одиночной заявки; окно Touch ID её не показывает
  pantheon merge run [--click]   проход по заявкам: зовёт его тик (из окна Claude Code — отказ, guard ролям тоже не даёт);
                                 --click — щелчок по уведомлению запасного пути: владелец у Mac
  pantheon merge status          заявки: репозиторий#N, SHA, возраст, отметки и причина ожидания; ниже — снятые и
                                 слитые за сутки с причиной из logs/merge.jsonl (metis-0819)
  pantheon merge cancel <N> -R <owner/repo>    снять заявку (из пачки — вместе со всей пачкой); заявки нет — записать отказ на
                                 head открытого PR: обход ниже его больше не тронет, пока нет нового коммита

Ревью ядра отложено владельцем (metis-1445): пока [merge_core_review] policy.toml в силе (core_review_off — тот же
разбор, что в шлюзе guard), gate не требует MIN_ACCEPTS «принять» ни у одного PR repo из CORE_REVIEW_REPOS — в ядре и
вне его (metis-1461); окно Touch ID называет «без ревью ядра», finger пишет STATE/logs/merge-unreviewed.jsonl до строки согласия (сбой — не слито), после
слияния — тревога. Включает и выключает владелец: `pantheon gate core-review off|on` — заявка owner-edit.

Вне ядра — без Touch ID (metis-1280, слово владельца 20.11): PR repo из LIGHT_REPOS (полное имя), у которого ни один
файл (и previous_filename) не в ядре (light_paths по свежему pr_files на каждом проходе), и без --restart — окна нет.
Проход ставит заявке отметку light и ждёт: сливает координатор metis-pantheon шлюзом guard или фраза владельца «слей
#N». Слит на head заявки мимо окна (light_merged: по отметке или, если проход её не успел поставить, по файлам PR) —
снята тихо (merged-outside), PR пачки — тоже, а остальные заявки пачки отвязаны от неё (unbatch). Не слит за
REQUEST_TTL — заявка остаётся, тревога повторяется раз в REQUEST_TTL (nag). Хоть один PR пачки в ядре или --restart —
окно Touch ID, как раньше. Отметка light только глушит тревогу о снятии: слить ядро она не даёт — окно решают свежие
файлы PR, слияние проверяет шлюз guard.

Принятые PR без заявки: раз в час проход, уже отпустив замок merge-run, обходит открытые PR [merge_repos] с «принять»
argus и сам ставит обычную заявку или тревогу; ничего не сливает. Правила — шапка lib/merge_stuck.py (metis-1533).

Проход по каждой заявке (одна заявка — одно применение):
  1. Старше REQUEST_TTL (24 ч) — снята с тревогой. Кроме заявки вне ядра (отметка light, ниже): она не снимается,
     тревога «не слит N ч» повторяется раз в REQUEST_TTL (nag), пока PR не сольют или заявку не снимут (слово
     владельца 20.11 «конечно, нужно повторять же ее»).
  2. PR сейчас (gh pr view): не OPEN, черновик или head не тот SHA, что в заявке, — снята (новый коммит — новая заявка).
  3. Репозиторий всё ещё в [merge_repos] metis-pantheon. Шлюз заново на тот же head: запись тестов шлюза на SHA (у
     репозитория из CI_FULL_TESTS её заменяет SUCCESS всех обязательных проверок, ci_full_tests — metis-1305, кроме PR,
     который меняет .github/ или пути команды полного набора, ci_full_files_problem — metis-1306); у
     каждого рецензента argus последний вердикт — «принять» с полным перечнем и на Opus (по ran и, если хук guard
     записал их, по моделям транскрипта argus — metis-0176), рецензентов-«принять» не
     меньше двух, «вернуть» нет. «Вернуть» на любом head PR в силе, пока его не сняло «принять» после него (того же
     рецензента или свежее другого argus на этот SHA, если код «вернуть» другой), а «принять», записанное раньше
     последнего неснятого «вернуть», не в счёт (held_rejects, reject_floor — правило шлюза guard, metis-0465).
     Код прошлых head проход сам не сверит — git папки слияния у него нет. Его сверяет хук guard при `pantheon merge
     request` в клоне репозитория — папке заявки или клоне из реестра направлений (merge_gate.request_decisions и
     _merge_clone, metis-0966, 0396, 0443, 1199, вариант А): запись kind
     "decision" в carry.jsonl — head с тем же кодом, что у SHA (same), и посчитанно другим (differs). Проход берёт
     последнее решение на SHA и нынешнюю base PR, не старше REQUEST_TTL и на нынешней вершине ветки base (gh api,
     base_tip — как у шлюза; main ушёл вперёд — решение не в счёт) (code_facts): «принять» с head из same
     переносится на SHA (в счёт — последний вердикт рецензента на SHA и этих head после отсечки), а «вернуть» другой
     argus снимает, только если head «вернуть» в differs. Head из delta решения (SHA — мелкая правка поверх него вне
     ядра, metis-0784): его «принять» переносится по delta_carry — не меньше двух рецензентов с вердиктом на том
     head (полный круг) последним дали «принять», одно «принять» на SHA (дельта-круг `pantheon review delta`, в ядре тоже), и каждый,
     кто вернул тот head, принял SHA. Решения нет или код не посчитан — строго: другой коммит —
     неизвестный код, «принять» не переносится, «вернуть» не снимается; правило 3 шлюза guard (третий head) проход
     не применяет. «Принять» на другой base PR (metis-0965) и с полем «вернули», которое врёт (metis-0497), не в
     счёт. Проверки GitHub (CI) — тот же разбор ci_verdict, что у шлюза guard (metis-0633):
     обязательные из REQUIRED_CHECKS — запуск Actions от pull_request на этом SHA с SUCCESS (ci_runs_fetch, дубль —
     худший итог; PR из форка — запуск с head_repository и head_branch его форка и ветки, ci_fork, metis-0649), у
     репозитория без записи — все проверки rollup. CI ещё идёт, обязательной или любых проверок пока
     нет, запуски не получены — заявка ждёт. Исключение (metis-1207): у репозитория нет REQUIRED_CHECKS, проверок нет,
     а каталога .github/workflows нет ни на head PR, ни на base-ветке (no_pr_workflows; любой workflow с любым
     триггером — ждёт, как шлюз guard merge_gate._has_workflows) — вердикт NO_CI «CI нет у репозитория», и он же в
     окне Touch ID. «Каталога нет» — только по точному ответу gh «(HTTP 404)» последней строкой после ответа 200 от
     коммита head и ветки base; любой сбой gh — ждёт; красная или SKIPPED — снята с тревогой, кроме CI, который не
     запускался из-за лимита минут или оплаты GitHub Actions (ci_billing по аннотациям красных и данным их job —
     job не стартовал, metis-0655): тогда вместо CI засчитывается запись тестов шлюза на SHA с командой полного
     набора FULL_TESTS (full_tests_record) или узкая `--affected` с базой и картой, сверенными с GitHub
     (narrow_gh_problem, metis-1050 — и у ядра, и у пачки) или узкая от прошлого head с записью тестов при мелкой
     дельте вне файлов шлюза (delta_gh_problem, metis-0784); нет такой — снята с тревогой. Аннотации или данные job красных не
     получены (сбой gh) — ждёт: признак лимита не проверить (ci_billing_fetch, metis-0813); сбой gh при сверке узкой
     записи — тоже ждёт (GhFail, metis-1070).
     PR не сливается с base (mergeable CONFLICTING или mergeStateStatus DIRTY) — снята с тревогой «конфликт с main»
     до окна, а при `pantheon merge request` заявки нет вовсе (metis-0987); GitHub ещё считает (UNKNOWN) или защита
     ветки не даёт слить (BLOCKED: обязательные проверки или ревью GitHub, metis-0987) — ждёт (merge_conflict,
     metis-0819). После пальца UNKNOWN не помеха:
     слияние прежнего PR пачки сдвигает base, и GitHub пересчитывает mergeable лениво; снимает только конфликт
     (check_all after, Б1 argus #381). Причину ожидания проход пишет в заявку (mark_wait) — её показывает status.
     Список файлов PR (REST pulls/N/files) полон — иначе ждёт: окно показывает задетые файлы ядра, без списка их не
     показать. PR правит version в plugin.json плагина или трогает
     .claude-plugin/releases.json — снята с тревогой (metis-0512: номер поднимает workflow release после слияния).
  4. Владелец у Mac (простой меньше PRESENT_SEC) — окно Touch ID: помощник pantheon-touchid (lib/touchid.swift,
     LocalAuthentication), в тексте — задетые файлы ядра, заголовок PR последним. После пальца, под замком
     merge-queue: заявка в очереди та же (не снята и не заменена), репозиторий в [merge_repos], шлюз заново — только
     тогда строка `<время> merge-approve <owner/repo>#<N> <sha>` в owner-log/merge-approve.log (её сверяет шлюз guard:
     PR ядра проходит только с ней, не старше суток), заявка снята, `gh pr merge <N> -R <repo> --match-head-commit
     <sha> --merge`. «Не сливать» — снята. Окно закрыто без ответа — ждёт RETRY_SEC. Окно SYS_CANCEL_ALERT раз
     подряд сразу закрыла система (LAError −4) — тревога (metis-1321). Окно не показать (код 2: процесс
     launchd не в сессии владельца) — запасной путь: уведомление один раз, щелчок по нему запускает
     `pantheon merge run --click` от имени владельца, и окно Touch ID показывается уже оттуда. Заявку сняли или
     заменили, пока окно открыто, — проход её не трогает: ни согласия, ни слияния, ни записи обратно.
  4а. Фраза вместо пальца (metis-0959, слово владельца 07.11): владелец вне Mac пишет в окне Claude Code с журналом
     ваших слов (Зевс, координатор, мастерская; remote-control с телефона) «слей #N <hex>». Проход берёт её из
     owner-log/*.md (find_phrase): запись хука ctx.py без пометки, фраза — целиком первая строка сообщения, hex от 7
     до 40 знаков — начало SHA заявки, не старше PHRASE_TTL (2 ч), решает последняя фраза на этот номер, в очереди нет
     другой заявки с тем же номером и началом SHA, фраза не использована (STATE/merge-phrases.json). Тогда — как
     после пальца, без окна и без проверки «у Mac»: под замком фраза и шлюз заново, фраза отмечена использованной,
     та же строка merge-approve, `gh pr merge --match-head-commit`. Способ — в merge.jsonl: событие phrase (файл
     owner-log, строка, время записи) и how у merged; в уведомлении о слиянии — «фразой из owner-log/<файл>». Пачку
     фраза не сливает: только окно Touch ID; так же PR с миграцией, которая удаляет данные (metis-1438). Отозвать словами (metis-0970): «не сливай #N» или «стоп, не сливай #N»
     первой строкой — если это последняя запись на номер, фраза не в силе (заявка остаётся, ждёт окна Touch ID;
     снять её — `pantheon merge cancel`). Тревога снятой заявки называет путь: «по фразе» или «по Touch ID»
     (metis-0980). Время заголовка записи owner-log — без пояса, проход читает его в нынешнем поясе Mac: сменили пояс
     (перелёт) — возраст фраз до смены сдвинут на разницу часов, фраза старше 2 ч может ожить, свежая — погаснуть
     (остаток metis-0980 Д2: формат ctx.py не меняем).
     PR ядра фраза не сливает (metis-1026, решение владельца 09.11 «А», PHRASE_CORE): в его файлах есть ядро
     (window_core — как в окне Touch ID) или список файлов не получен — фраза не тратится, тревога один раз на фразу,
     заявка ждёт окна Touch ID. Причина — ключи демона Claude Code читает код роли вне песочницы того же uid, а текст,
     напечатанный через демон, хук пишет в owner-log как ваш. Вернуть — после metis-0972.

Пачка (metis-0668, process_batch) — одно окно на все её PR: в тексте — сначала задетое ядро всех и число файлов, затем
каждый PR с SHA и вердиктом шлюза по порядку, заголовки последними. До окна пункты 1–3 — у каждого: неполна (одну заявку сняли или заменили) или
шлюз не пройден хоть у одного — сняты все с тревогой, ждёт один — ждут все. После пальца — по очереди, каждый как
одна заявка в п. 4 (шлюз заново под замком, строка согласия, `gh pr merge --match-head-commit` своего SHA). Не слит
один (шлюз, сбой gh, заявку сняли) — следующие не трогаются: ни согласия, ни слияния; их заявки сняты, тревога
с итогом по каждому. Отказ, время вышло, уведомление — сразу на всю пачку.

Управляемые настройки guard (metis-0710, «да» владельца 02.11 21:57). Тот же проход, под тем же замком: файл
P.MANAGED (/Library/…/managed-settings.json) не совпал с managed-settings.json проверенного дерева guard
(installed_dir: хеш дерева = verified.json) — владелец у Mac — системное окно прав администратора (osascript … with
administrator privileges: Touch ID или пароль) «Обновить управляемые настройки guard до версии X». После касания root
копирует файл рядом, сверяет sha256 с прочитанным проходом и переносит на место (root:wheel, 644). Отказ или
MANAGED_WAIT без касания — карточка «Руками» с командой sudo install и тревога; окно на ту же версию — не чаще
MANAGED_RETRY (STATE/managed-update.json; попытка пишется до окна, и оборванный после окна проход её не теряет).
Файл совпал (по касанию или командой) — тик закрывает карточку. Файла в
/Library нет — не отставание: первый раз его ставит владелец. Тик зовёт проход и без заявок, когда отстали
(managed_check).
Журнал — STATE/logs/merge.jsonl (репозиторий, номер, SHA, событие). Помощник — только STATE/bin/pantheon-touchid с
отметкой sha256 исходника lib/touchid.swift рядом (иначе его пересобирает /usr/bin/swiftc с чистым окружением).
В событии window — поля помощника (metis-0921): device_biometry (тип датчика Mac, не способ подтверждения —
metis-0932), la_code, shown_sec (JSON в его stdout) и method (metis-0988: watch | password | finger | unknown — проход снимает
способ подтверждения из log show по времени окна, только при rc 0). Журнал при размере больше 5 МБ уходит в merge.jsonl.1. После слияния (gh pr merge rc 0) владельцу уходит одно
уведомление «слит repo#N (sha7)». Снятие заявки пишет причину (поле why), провал gh pr merge — тоже; `pantheon merge
status` показывает под очередью снятые и слитые за сутки (recent_done, metis-0819).

Окружение прохода (metis-0303). Его задаёт launchd, а launchd-окружение меняет любой процесс владельца (launchctl
setenv). Поэтому проход строит окружение с нуля (clean_env): HOME — realpath домашней папки учётной записи (pw_dir;
HOME окружения не она — отказ), PATH — постоянный SAFE_PATH (gh — из него), STATE, папка Пантеона и current — от HOME.
PANTHEON_STATE, PANTHEON_HOME, PANTHEON_NOTIFY_LOG, PANTHEON_FAKE_*, PANTHEON_NOW, GH_* (GH_CONFIG_DIR, GH_TOKEN),
XDG_* и всё прочее он не берёт.
Интерпретатор: тик не берёт PANTHEON_PYTHON, PANTHEON_PY_DIRS и PYTHONEXECUTABLE, а config.toml читает от домашней
папки учётной записи, не от HOME и не из PANTHEON_STATE (bin/pantheon-tick); проход тик запускает с окружением
pass_env (PANTHEON_PYTHON — найденный тиком интерпретатор, не sys.executable), щелчок — через /usr/bin/env -i с ним же.
Тестовые подмены — только атрибутом TEST, его ставит тестовая обвязка в своём процессе; из окружения он не
включается. Остальной тик PANTHEON_STATE ещё берёт, а DYLD_* и прочее launchd-окружение доходит до интерпретатора
тика: целиком это закрывает только запрет ролям launchctl setenv (metis-0298).
"""
import contextlib
import fnmatch
import hashlib
import importlib.util
import io
import json
import os
import posixpath
import re
import shlex
import shutil
import stat
import subprocess
import urllib.parse
import sys
import time
import tomllib
import unicodedata
import types
from datetime import datetime

P = None  # модуль pantheon (lib/pantheon.py) — ставит set_core()

REPO_RE = re.compile(r"[a-z0-9_.-]+/[a-z0-9_.-]+")
PR_RE = re.compile(r"[1-9][0-9]{0,8}")
SHA_RE = re.compile(r"[0-9a-f]{40}")
FILE_RE = re.compile(r"([a-z0-9_.-]+)__([a-z0-9_.-]+)__([1-9][0-9]{0,8})\.json")
MERGE_DIRECTION = "metis-pantheon"   # чьи [merge_repos] — репозитории защит
REQUEST_TTL = 24 * 3600
RETRY_SEC = 600                      # окно закрыто без ответа — следующее не раньше
SYS_CANCEL_ALERT = 3                 # столько мгновенных systemCancel подряд — тревога (metis-1321)
PRESENT_SEC = 300                    # владелец у Mac: простой меньше 5 минут
WINDOW_WAIT = 120                    # сколько окно ждёт пальца
MIN_ACCEPTS = 2
GH_TIMEOUT = 30
MERGE_TIMEOUT = 120
APPROVE_FILE = "merge-approve.log"
SWIFTC = "/usr/bin/swiftc"           # абсолютный путь: PATH прохода подменяем (launchctl setenv)
SAFE_PATH = "/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin:/usr/local/bin"   # PATH прохода, не из окружения
# Тестовые подмены прохода: {"env": {имя: значение}} — переменные, которые проход берёт поверх чистого окружения, и
# HOME без сверки с учётной записью. Ставит только тестовая обвязка в своём процессе (tests/test_merge.py, HARNESS);
# из окружения launchd не включается. В бою — None
TEST = None
# ядро защит (Д3) — как CORE_FILES и CORE_DIR шлюза guard (merge_gate.py); совпадение сверяет test_merge
CORE_FILES = ("plugins/guard/hooks/merge_gate.py", "plugins/guard/hooks/protect_config.py",
              "plugins/guard/managed-settings.json", "plugins/pantheon/lib/window_rules.py",
              "plugins/pantheon/hooks/ctx.py", "plugins/pantheon/hooks/hooks.json", "plugins/pantheon/lib/merge.py",
              "plugins/pantheon/lib/merge_stuck.py", "plugins/pantheon/lib/plugin_map.py",
              "plugins/pantheon/plugins-by-role.toml", "plugins/pantheon/lib/review_rules.py",
              "plugins/pantheon/lib/answers.py", "plugins/pantheon/lib/supabase_migrate.py",
              "plugins/pantheon/lib/outside_migrate.py", "plugins/pantheon/lib/packs_local.py",
              "plugins/pantheon/lib/touchid.swift", "plugins/pantheon/lib/outside_probe.py",
              "plugins/pantheon/probes.toml", "plugins/pantheon/hooks/waiting.tsx",
              ".claude-plugin/marketplace.json")
CORE_DIR = ("plugins/guard", "plugins/pantheon/roles", ".github", "plugins/pantheon/packs")
# файлы, где ядро — сборка и запуск окон по AST (BUILD_ROOTS шлюза, metis-0404, 0552): окно Touch ID называет их
# среди ядра, как только PR их правит, — шлюз уже счёл PR ядром или не смог проверить (metis-0551); совпадение
# с шлюзом сверяют тесты шлюза (test_merge_gate_*)
BUILD_FILES = ("plugins/pantheon/lib/pantheon.py", "plugins/pantheon/lib/sessions.py")
MAX_BATCH = 5                        # PR в одной пачке: их номера, SHA и ядро — в окне не длиннее 400 знаков
# согласие фразой (metis-0959): «слей #N <hex>» — первой строкой вашего сообщения в owner-log/<окно>.md
PHRASE_TTL = 2 * 3600                # фраза старше 2 ч не действует
PHRASE_SKEW = 120                    # запись «из будущего» дальше 2 мин — не в счёт (как read_log в ctx.py)
PHRASE_RE = re.compile(r"слей\s+#([1-9][0-9]{0,8})\s+([0-9a-f]{7,40})[.!]?", re.IGNORECASE)
# отзыв фразы словами (metis-0970): «не сливай #N», «стоп, не сливай #N» — последняя запись на номер, и фраза не в силе
REVOKE_RE = re.compile(r"(?:стоп[,.!]?\s+)?не\s+сливай\s+#([1-9][0-9]{0,8})[.!]?", re.IGNORECASE)
OWNER_ENTRY_RE = re.compile(r"## (\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})(.*)")   # заголовок записи append_owner_line
PHRASES_FILE = "merge-phrases.json"  # STATE: использованные фразы — одна фраза, одно согласие
PHRASES_KEEP = 24 * 3600
# metis-1026 (решение владельца 09.11 21:44, «А»): фраза не сливает PR ядра — только Touch ID. Ключи демона Claude Code
# (~/.claude/daemon) читает любой процесс того же uid вне песочницы (код роли через excludedCommands, К3 модели угроз),
# а текст, напечатанный в окно через демон, хук ctx.py пишет в owner-log как ваш. Ядро здесь — window_core (как окно
# Touch ID, строже шлюза: лишний отказ фразы безопасен, пропуск — нет). Вернуть True — только после закрытия metis-0972
# (excludedCommands не исполняют код роли) и проверки К11; тест test_phrase_core_touchid_only
PHRASE_CORE = False
# вердикт шлюза на запасном пути (metis-0655); в окне пачки он короче — BILLING_SHORT (argus-263a Б1)
BILLING_OK = "CI не запускался (лимит минут GitHub Actions) — засчитан местный прогон тестов на "
BILLING_SHORT = "CI: лимит, тесты ✓"
# вердикт CI репозитория без .github/workflows на head и base (metis-1207): доходит до окна как есть, не «CI ✓»
NO_CI = "CI нет у репозитория (.github/workflows нет на head и base)"
# `pantheon merge status` (metis-0819): события merge.jsonl, с которыми заявка ушла из очереди, — за сутки, последние 20
DONE_EVENTS = ("merged", "merge-failed", "gate", "gate-after", "expired", "refused", "no-window", "batch-broken",
               "batch-stopped", "error", "cancelled")
DONE_SHOW = 24 * 3600
DONE_MAX = 20
USAGE = ("pantheon merge request <N> [<N2> …] -R <owner/repo> | request <N> -R <owner/repo> --restart <окно> | "
         "cancel <N> -R <owner/repo> | run [--click] | status")


def set_core(mod):
    global P
    P = mod


def err(text):
    print(text, file=sys.stderr)


# --- окружение прохода (metis-0303) -------------------------------------------------------------------------------

def clean_env():
    """Окружение прохода с нуля: HOME и SAFE_PATH, STATE и папка Пантеона — от HOME. Окружение задаёт launchd, а его
    меняет любой процесс владельца (launchctl setenv): из него проход не берёт ничего, кроме PANTHEON_PYTHON — его
    ставит bin/pantheon прохода из pass_env тика (own_python). HOME — домашняя папка учётной
    записи (pw_dir), HOME окружения только сверяется с ней: не она — отказ. Дальше идёт realpath, а не путь как есть:
    ссылку можно перевесить после сверки (argus-b 0303, п. 2) — так в окружение, gh, P.CURRENT и команду щелчка.
    → None или причина отказа."""
    if TEST is None:
        import pwd
        try:
            owner = pwd.getpwuid(os.getuid()).pw_dir
        except (KeyError, OSError):
            owner = None
        if not owner or os.path.realpath(owner) != os.path.realpath(P.HOME):
            return f"HOME ({P.HOME}) — не домашняя папка учётной записи"
        home = os.path.realpath(owner)
    else:
        home = os.path.realpath(P.HOME)
    env = {"HOME": home, "PATH": SAFE_PATH}
    py = own_python()
    if py:   # интерпретатор прохода — для команды щелчка (pass_env); его поставил bin/pantheon из pass_env тика
        env["PANTHEON_PYTHON"] = py
    if TEST is not None:
        env.update(TEST.get("env") or {})
    os.environ.clear()
    os.environ.update(env)
    P.HOME = home
    P.AI_HOME = os.path.join(home, "ai")
    P.CURRENT = os.path.join(home, ".local", "share", "pantheon", "current")
    P.STATE = os.path.realpath(os.path.join(home, ".local", "state", "pantheon"))
    P.PANTHEON = os.path.realpath(os.path.join(P.AI_HOME, "pantheon"))
    return None


def own_python():
    """Интерпретатор прохода — PANTHEON_PYTHON: в тике его ставит bin/pantheon-tick после find_python, в проходе —
    bin/pantheon из pass_env тика. Не sys.executable: на macOS его задаёт PYTHONEXECUTABLE даже при -I, а окружение
    тика — launchd (argus-b 0303c, п. 1). Не абсолютный путь — None."""
    py = os.environ.get("PANTHEON_PYTHON", "")
    return py if os.path.isabs(py) else None


def pass_env():
    """Окружение, с которым тик запускает проход, а щелчок по уведомлению — `merge run --click`: HOME, SAFE_PATH и
    свой интерпретатор (own_python; bin/pantheon берёт PANTHEON_PYTHON), без launchd-окружения. Интерпретатора
    нет — без PANTHEON_PYTHON: bin/pantheon найдёт его сам в чистом окружении."""
    env = {"HOME": P.HOME, "PATH": SAFE_PATH}
    py = own_python()
    if py:
        env["PANTHEON_PYTHON"] = py
    return env


# --- пути и файлы -------------------------------------------------------------------------------------------------

def root():
    return os.path.join(P.STATE, "merge-queue")


def _real_dir(p):
    try:
        return stat.S_ISDIR(os.lstat(p).st_mode)
    except OSError:
        return False


def ensure_dir(p):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    if not os.path.lexists(p):
        os.mkdir(p, 0o700)
    if not _real_dir(p):
        raise ValueError(f"{p} — не папка (или ссылка)")
    os.chmod(p, 0o700)
    return p


def req_file(repo, pr):
    owner, name = repo.split("/")
    return os.path.join(root(), f"{owner}__{name}__{int(pr)}.json")


def read_req(p):
    try:
        fd = os.open(p, os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(fd, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not REPO_RE.fullmatch(str(data.get("repo", ""))) \
            or not isinstance(data.get("pr"), int) or not SHA_RE.fullmatch(str(data.get("sha", ""))) \
            or not isinstance(data.get("created"), (int, float)):
        return None
    if os.path.basename(p) != os.path.basename(req_file(data["repo"], data["pr"])):
        return None
    if "batch" in data and not valid_batch(data["batch"], data["pr"]):
        return None
    if "restart" in data and ("batch" in data or not isinstance(data["restart"], str)
                              or not P.SESSION_NAME.fullmatch(data["restart"])):
        return None   # metis-1153: окно для перезапуска — только у одиночной заявки и только имя сессии
    return data


def valid_batch(batch, pr):
    """Пачка заявки (metis-0668): список номеров PR одного репозитория в порядке слияния, от 2 до MAX_BATCH, без
    повторов, с номером самой заявки."""
    return isinstance(batch, list) and 2 <= len(batch) <= MAX_BATCH and pr in batch \
        and all(type(n) is int and PR_RE.fullmatch(str(n)) for n in batch) and len(set(batch)) == len(batch)


def batch_key(req):
    """Чья пачка: (репозиторий, номера по порядку, время постановки) или None — заявка одна. Заявки одной пачки
    ставятся одним `merge request` под одним замком: ключ у них общий, у заявок другой постановки — свой."""
    return (req["repo"], tuple(req["batch"]), req["created"]) if req.get("batch") else None


def batch_members(req):
    """Заявки пачки req в очереди сейчас, по порядку слияния: только с тем же ключом (batch_key). Звать под замком
    merge-queue."""
    out = []
    for n in req["batch"]:
        p = req_file(req["repo"], n)
        cur = read_req(p) if os.path.lexists(p) else None
        if cur and batch_key(cur) == batch_key(req):
            out.append(cur)
    return out


def write_req(req):
    """Заявка — атомарно: временный файл без перехода по ссылке, затем rename."""
    d = ensure_dir(root())
    p = req_file(req["repo"], req["pr"])
    tmp = os.path.join(d, f".tmp.{os.getpid()}")
    with contextlib.suppress(FileNotFoundError):
        os.remove(tmp)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(req, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, p)


def same_req(req):
    """Заявка в очереди всё ещё эта: тот же SHA, то же время постановки и то же окно для перезапуска (metis-1153:
    замена с другим --restart в ту же секунду — не та заявка, что показало окно Touch ID). Звать под замком
    merge-queue."""
    p = req_file(req["repo"], req["pr"])
    cur = read_req(p) if os.path.lexists(p) else None
    return bool(cur) and cur["sha"] == req["sha"] and cur["created"] == req["created"] \
        and cur.get("restart") == req.get("restart")


def gone(req, rc=None):
    """Заявку сняли (cancel) или заменили новой, пока шёл проход: её не трогаем — ни согласия, ни записи обратно."""
    log(req, "gone", rc=rc)
    return "заявку сняли или заменили во время прохода — не трогаю"


def keep(req):
    """Отметку (wait_until, notified) — обратно в очередь, только если там та же заявка."""
    with P.lock("merge-queue"):
        if not same_req(req):
            return False
        write_req(req)
    return True


def mark_wait(req, state, why):
    """Ждёт ли заявка (state — итог check_all). Причина ожидания (сбой gh, CI идёт, GitHub ещё считает mergeable) —
    в файл заявки: её показывает `pantheon merge status` (Д2 argus #381); не ждёт — отметка снимается. Файл пишется,
    только когда отметка поменялась."""
    why = why if state == "wait" else None
    if req.get("waiting") != why:
        if why is None:
            req.pop("waiting", None)
        else:
            req["waiting"] = why
        keep(req)
    return why is not None


def drop(req, event, why=None, warn=False, how="по Touch ID"):
    """Снять заявку — только если в очереди та же: новую, поставленную во время прохода, не трогает. how — путь
    согласия для тревоги: «по Touch ID» или «по фразе» (metis-0980 Д3: на пути фразы окна не было)."""
    with P.lock("merge-queue"):
        if not same_req(req):
            return gone(req)
        with contextlib.suppress(FileNotFoundError):
            os.remove(req_file(req["repo"], req["pr"]))
        # причина — для `pantheon merge status` (снятые за сутки, metis-0819); запись под тем же замком: обход принятых
        # PR не увидит очередь без заявки, а журнал — без её снятия (metis-1533)
        log(req, event, why=why)
    if warn:
        P.alert(f"слияние {req['repo']}#{req['pr']} ({req['sha'][:7]}) {how}: заявка снята — {why}", "pantheon-merge")
    return f"снята: {why or event}"


LOG_ROTATE_BYTES = 5_000_000
LOG_SHOW_PREDICATE = 'process == "pantheon-touchid" OR subsystem == "com.apple.LocalAuthentication"'


def log_show(t0, t1):
    """Текст системного журнала помощника окна и LocalAuthentication за [t0, t1] (метки времени) — вне окна роли, из
    прохода. Не вышло (нет log, время вышло, код не 0) — пусто."""
    fmt = "%Y-%m-%d %H:%M:%S"
    try:
        r = subprocess.run(["/usr/bin/log", "show", "--style", "compact", "--info", "--predicate", LOG_SHOW_PREDICATE,
                            "--start", time.strftime(fmt, time.localtime(t0 - 1)),
                            "--end", time.strftime(fmt, time.localtime(t1 + 2))],
                           stdin=subprocess.DEVNULL, capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return ""
    return r.stdout.decode("utf-8", "replace") if r.returncode == 0 else ""


def window_method(t0, t1):
    """Способ подтверждения окна (metis-0988): watch (часы), password (пароль), finger (палец) или unknown — по тексту
    журнала LocalAuthentication за время окна. Порядок: часы и пароль раньше пальца — тип датчика Mac при них тоже
    touchID. Журнал пуст или без признаков — unknown."""
    text = log_show(t0, t1).lower()
    if "watch" in text:
        return "watch"
    if "password" in text or "passcode" in text:
        return "password"
    if "touch id" in text or "touchid" in text or "fingerprint" in text or "biometr" in text:
        return "finger"
    return "unknown"


def log(req, event, **extra):
    rec = {"time": P.stamp(), "repo": req.get("repo"), "pr": req.get("pr"), "sha": req.get("sha"), "event": event}
    rec.update({k: v for k, v in extra.items() if isinstance(v, (int, float, bool, str)) or v is None})
    os.makedirs(d := P.path("logs"), exist_ok=True)  # одно P.path на оба пути (храповик P., metis-1260)
    f = os.path.join(d, "merge.jsonl")
    with contextlib.suppress(OSError):  # metis-0988: журнал не растёт без предела — старая половина в merge.jsonl.1
        if os.path.getsize(f) > LOG_ROTATE_BYTES:
            os.replace(f, f + ".1")
    with open(f, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, ensure_ascii=False) + "\n")


def repo_dirs():
    """{репозиторий в нижнем регистре: {направления}} из [merge_repos] policy.toml — чья задача PR репозитория (metis-1260,
    как autoclose_repo_dirs). policy.toml не читается — исключение: вызывающий берёт задачи любого направления."""
    with open(os.path.join(P.HOME, ".claude", "pantheon", "policy.toml"), "rb") as fh:
        pol = P.tomllib.load(fh)
    out = {}
    for d, repos in (pol.get("merge_repos") or {}).items() if isinstance(pol.get("merge_repos"), dict) else ():
        for r in repos if isinstance(repos, list) else []:
            if isinstance(r, str):
                out.setdefault(r.strip().lower(), set()).add(d)
    return out


def criteria_api():
    """Функции merge.py для правила отметок review_rules (metis-1260): ядро берёт их параметром, а не через P."""
    return types.SimpleNamespace(base_counts=base_counts, returned_lie=returned_lie, pr_files=pr_files,
                                 window_core=window_core, repo_dirs=repo_dirs, code_facts=code_facts)


def policy_doc(quiet=(OSError, ValueError)):
    """policy.toml целиком; сбой из quiet — {} (по умолчанию нет файла, не читается, не TOML), прочий — исключение."""
    try:
        with open(os.path.join(P.HOME, ".claude", "pantheon", "policy.toml"), "rb") as fh:
            return tomllib.load(fh)
    except quiet:
        return {}


def allowed_repos():
    pol = policy_doc()
    repos = (pol.get("merge_repos") or {}).get(MERGE_DIRECTION) if isinstance(pol.get("merge_repos"), dict) else None
    return {r.strip().lower() for r in repos if isinstance(r, str)} if isinstance(repos, list) else set()


# --- ревью ядра отложено владельцем (metis-1445, решение владельца 29.11) ----------------------------------------
# Переключатель [merge_core_review] в policy.toml: off_until = "ГГГГ-ММ-ДДTЧЧ:ММ" (местное время), decision = "[id]".
# Пока он в силе, gate не требует MIN_ACCEPTS «принять» argus на Opus у PR repo из CORE_REVIEW_REPOS — у всех: и ядра
# (is_core, сборка окон BUILD_FILES), и вне его (metis-1461). Остальное как было:
# «вернуть» в силе, запись тестов или CI, version, конфликт, окно Touch ID (фраза PR ядра не сливает, PHRASE_CORE).
# Текст gate тогда начинается с UNREVIEWED — его видит окно Touch ID; finger перед строкой согласия пишет журнал
# STATE/logs/merge-unreviewed.jsonl (сбой — заявка снята, не слито), после слияния — тревога в alerts.md.
# core_review_off и CORE_REVIEW_* дословно те же, что в шлюзе guard (merge_gate.py), — сверяет test_merge_core_review
CORE_REVIEW_SECTION = "merge_core_review"
CORE_REVIEW_MAX = 7 * 86400
CORE_REVIEW_UNTIL = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}")
CORE_REVIEW_DECISION = re.compile(r"\[[A-Za-z0-9][A-Za-z0-9_.-]{0,63}\]|[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
CORE_REVIEW_REPOS = ("latark/agent-kit",)
CORE_REVIEW_JOURNAL = "merge-unreviewed.jsonl"
CORE_REVIEW_TASK = "metis-1445"
UNREVIEWED = "без ревью ядра"   # начало текста gate, когда PR ядра идёт по переключателю
CORE_REVIEW_HINT = ("; ревью ядра владелец может отложить до 7 дней: `pantheon gate core-review off --until "
                    "ГГГГ-ММ-ДДTЧЧ:ММ --decision <id>` (заявка owner-edit, metis-1445)")


def core_review_off(policy, now=None):
    """Переключатель [merge_core_review] policy.toml → {"until", "decision", "end"} или None — не в силе (fail closed):
    раздела нет, off_until не строка «ГГГГ-ММ-ДДTЧЧ:ММ» местного времени, decision не по образцу, срок прошёл или
    дальше CORE_REVIEW_MAX от now."""
    sec = policy.get(CORE_REVIEW_SECTION) if isinstance(policy, dict) else None
    if not isinstance(sec, dict):
        return None
    until, decision = sec.get("off_until"), sec.get("decision")
    if not isinstance(until, str) or not CORE_REVIEW_UNTIL.fullmatch(until) or not isinstance(decision, str) \
            or not CORE_REVIEW_DECISION.fullmatch(decision):
        return None
    try:
        end = datetime.strptime(until, "%Y-%m-%dT%H:%M").timestamp()
    except (ValueError, OverflowError, OSError):
        return None
    t = time.time() if now is None else now
    if not t < end <= t + CORE_REVIEW_MAX:
        return None
    return {"until": until, "decision": decision, "end": end}


def core_review_now():
    """Переключатель сейчас (часы прохода P.now) или None."""
    return core_review_off(policy_doc(), P.now())


def core_review_skip(repo, pr, view):
    """Не требовать «принять» argus у этого PR (metis-1445)? None — правило ревью в силе (переключатель выключен, repo
    не из CORE_REVIEW_REPOS); ("ok", переключатель) — любой PR репозитория, в ядре он или нет (metis-1461)."""
    if repo not in CORE_REVIEW_REPOS:
        return None
    off = core_review_now()
    if off is None:
        return None
    # metis-1461 (владелец 29.11 18:48 [merge-586-gate]): отсрочка — и для PR вне ядра, как в шлюзе guard
    return "ok", off


def note_unreviewed(req):
    """Строка журнала STATE/logs/merge-unreviewed.jsonl перед согласием на слияние ядра без ревью → переключатель.
    Переключатель уже не в силе или журнал не записан — OSError: не сливать (fail closed)."""
    off = core_review_now()
    if off is None:
        raise OSError("переключатель [merge_core_review] уже не в силе")
    d = P.path("logs")
    if os.path.islink(d):
        raise OSError(f"{d} — симлинк")
    os.makedirs(d, exist_ok=True)
    rec = {"time": P.stamp(), "repo": req["repo"], "pr": req["pr"], "sha": req["sha"], "decision": off["decision"],
           "until": off["until"], "how": "touchid"}
    fd = os.open(os.path.join(d, CORE_REVIEW_JOURNAL), os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        os.write(fd, (json.dumps(rec, ensure_ascii=False) + "\n").encode("utf-8"))
    finally:
        os.close(fd)
    return off


# --- GitHub ---------------------------------------------------------------------------------------------------------

def gh_env():
    return {k: v for k, v in os.environ.items() if k not in ("GH_REPO", "GH_HOST")}


def gh_path():
    # щелчок по уведомлению запускает проход с коротким PATH — gh из Homebrew ищется и там
    return shutil.which("gh", path=(os.environ.get("PATH") or "") + ":/opt/homebrew/bin:/usr/local/bin") or "gh"


def gh_why(r):
    """Почему gh не ответил (metis-1197): «код N: <последняя непустая строка stderr>» — строка без управляющих знаков,
    не длиннее 200. Причину видно в отказе, а не только «не ответил»."""
    lines = [ln for ln in (r.stderr or "").splitlines() if ln.strip()]
    last = re.sub(r"[\x00-\x1f\x7f]", " ", lines[-1]).strip()[:200] if lines else "stderr пуст"
    return f"код {r.returncode}: {last}"


# сбой проверки сертификата у gh (Go → Security.framework → trustd): в песочнице окна роли плавает (metis-1273)
GH_TLS = re.compile(r"x509:|tls: failed to verify|OSStatus -26276")
GH_TLS_RETRIES = 2
GH_TLS_PAUSE = 2.0


def gh_run(args, timeout=None):
    """gh <args> → CompletedProcess (stdout, stderr — текст). Код не 0 и в stderr сбой TLS (GH_TLS) — до GH_TLS_RETRIES
    повторов с паузой GH_TLS_PAUSE с (metis-1273); иная ошибка и успех — без повтора. Исключения subprocess (нет gh,
    таймаут) — вызывающему, как у голого subprocess.run."""
    for i in range(GH_TLS_RETRIES + 1):
        r = subprocess.run([gh_path(), *args], capture_output=True, text=True, timeout=timeout or GH_TIMEOUT,
                           env=gh_env())
        if r.returncode == 0 or i == GH_TLS_RETRIES or not GH_TLS.search(r.stderr or ""):
            return r
        time.sleep(GH_TLS_PAUSE)


def pr_view(repo, pr, why=None):
    """{headRefOid, state, isDraft, title, baseRefName, statusCheckRollup, changedFiles, isCrossRepository,
    headRepository, headRefName, mergeable, mergeStateStatus, body} или None — gh не ответил. isCrossRepository,
    headRepository, headRefName — голова PR из форка (ci_fork, metis-0649); последние два — сливается ли с base
    (merge_conflict, metis-0819); body — review_criteria_gap (metis-1260). why — список: причина None (gh_why, 1197)."""
    why = [] if why is None else why
    try:
        r = gh_run(["pr", "view", str(pr), "-R", repo, "--json",
                    "headRefOid,state,isDraft,title,baseRefName,statusCheckRollup,changedFiles,"
                    "isCrossRepository,headRepository,headRefName,mergeable,mergeStateStatus,body"])
        if r.returncode != 0:
            why.append(gh_why(r))
            return None
        data = json.loads(r.stdout)
    except subprocess.TimeoutExpired:
        why.append(f"нет ответа за {GH_TIMEOUT} с")
        return None
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        why.append(f"{type(e).__name__}: {str(e)[:200]}")
        return None
    if not isinstance(data, dict):
        why.append("ответ gh — не объект JSON")
        return None
    return data


def pr_files(repo, pr, view, raw=None):
    """Пути файлов PR (и previous_filename, как у шлюза guard) из REST pulls/N/files или None — gh не ответил или
    список неполон (не равен changedFiles). raw — список: в него кладутся сами записи файлов (для version_problem)."""
    count = view.get("changedFiles") if isinstance(view, dict) else None
    if not isinstance(count, int) or isinstance(count, bool):
        return None
    try:
        r = subprocess.run([gh_path(), "api", f"repos/{repo}/pulls/{pr}/files?per_page=100", "--paginate", "--jq",
                            ".[]"], capture_output=True, text=True, timeout=GH_TIMEOUT, env=gh_env())
        files = [json.loads(ln) for ln in r.stdout.split("\n") if ln.strip()] if r.returncode == 0 else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    if not isinstance(files, list) or len(files) != count or not all(isinstance(f, dict) for f in files):
        return None
    if raw is not None:
        raw.extend(files)
    paths = []
    for f in files:
        for k in ("filename", "previous_filename"):
            if f.get(k) is not None:
                if not isinstance(f[k], str):
                    return None
                paths.append(f[k])
    return paths


# лёгкий PR ядра (metis-1065, решение владельца 12.11, Р2): хватает одного «принять» argus на Opus с effort high вместо
# двух, если по записям REST pulls/N/files (status, deletions, filename, previous_filename, patch — не по тексту PR) в
# нём только добавленные строки тестов и документы, которые не инструкции агентам. Список белый: тест — файл в
# plugins/<плагин>/tests/, добавлен или правлен без удалённых строк; документ — README*.md (любой регистр) или
# drafts/<имя>.md. Инструкции агентам и пропуски раннера (LIGHT_NOT_RE: папки roles, skills, agents, commands, hooks,
# output-styles, monitors, themes, workflows, bin, template, packs, *prompts и любая с точкой в начале, AGENTS.md,
# CLAUDE.md, GEMINI.md, SKILL.md и их варианты *.local.md, *.override.md, *.tmpl, run-tests.py; в tests/ — любой
# импортируемый файл не test_*.py (помощники _*.py, json.py и прочие тени модулей, conftest, .pyc, .so, .pth,
# metis-1164, 1165) и тесты, которые импортируют другие тесты, metis-1073) — не лёгкий при любом пути, как и удаление,
# переименование, копирование, пустой или неполный список. Не лёгкий и тест с добавленной строкой, выключающей проверки
# (light_weak: выход из процесса, любое skip, return, assert True, широкий except, одиночный CR).
# Файлы сверяются дважды: pulls/N/files и compare base...head — второй привязан к коммиту (push A→B→A между
# запросами, metis-1073). Текст LIGHT_*, light_pr, light_end, light_weak, light_accept и light_same_head в merge.py
# и merge_gate.py совпадает дословно — сверяет test_merge_light (AST)
LIGHT_EFFORT = "high"
LIGHT_TEST_RE = re.compile(r"plugins/[a-z0-9_-]+/tests/(?:[A-Za-z0-9_-][A-Za-z0-9_.-]*/)*[A-Za-z0-9_-][A-Za-z0-9_.-]*")
LIGHT_DOC_RE = re.compile(r"(?:(?:[A-Za-z0-9_-][A-Za-z0-9_.-]*/)*readme[A-Za-z0-9_.-]*|drafts/[A-Za-z0-9_-]"
                          r"[A-Za-z0-9_.-]*)\.md", re.I)
LIGHT_NOT_RE = re.compile(r"(?:^|/)(?:\.|(?:roles|skills|agents|commands|hooks|templates?|packs|[a-z_-]*prompts?"
                          r"|output-styles|monitors|themes|workflows|bin)/)"
                          r"|(?:^|/)(?:agents|claude|gemini|skill)(?:\.[a-z0-9_-]+)*\.md$|\.tmpl(?:\.|$)|(?:^|/)run-tests\.py$"
                          r"|plugins/[a-z0-9_-]+/tests/(?:[^/]+/)*(?!test_[^/]*\.py$)[^/]*\.(?:py[cdowx]?|so|pth)$"
                          r"|plugins/[a-z0-9_-]+/tests/(?:[^/]+/)*test_(?:context|criteria_tick|hookd|merge|night"
                          r"|owner_cap|push_accepted|read|read_pick|shell_diff|watch|watch_infra|wt_cleanup)\.py$", re.I)
LIGHT_WEAK_RE = re.compile(
    r"^\+(?:.*(?:\b_exit\b|\bsys\.exit\b|\bSystemExit\b|\b(?:exit|quit)\s*\("
    r"|skip|\bprint\s*\(.*(?:пропуск|пропущен)|xfail|expectedFailure"
    r"|\bassert(?:True)?\s*\(?\s*(?:True|1)\s*(?:[),#;]|$)"
    r"|\bexcept\s*:|(?:\bexcept\b[^:#]*|\bsuppress\s*\([^)#]*)\b(?:(?:Base)?Exception|AssertionError)\b"
    r"|[:;]\s*return(?:\s+(?:None|True|False|0))?\s*(?:[#;].*)?$)"
    r"|\s+return(?:\s+(?:None|True|False|0))?\s*(?:[#;].*)?$)", re.I | re.M)
# Безобидная форма из LIGHT_WEAK_RE — только в новом файле, видном целиком (light_weak).
LIGHT_EXIT_RE = re.compile(r"(?:    )?(?:sys\.exit|os\._exit|raise SystemExit)\((?:main\((?:CASES)?\)|0 if ok else 1"
                           r"|1 if [\w.]*(?:FAIL|fail|bad)\w*(?: or not \w+)? else 0"
                           r"|0 if (?:\w+ and )?all\(\w+\) else 1)\)")


def light_end(body, n):
    """Строка n — выход с итогом проверок последней строкой файла (`sys.exit(main())`): с нулевым отступом или прямо
    под `if __name__ == "__main__":`."""
    line = body[n].rstrip()
    if any(x.strip() for x in body[n + 1:]) or not LIGHT_EXIT_RE.fullmatch(line):
        return False
    head = next((x for x in reversed(body[:n]) if x.strip() and not x.startswith("    ")), "")
    return not line.startswith(" ") or head.rstrip() == 'if __name__ == "__main__":'


def light_weak(patch, status, additions):
    """Может ли патч теста выключать проверки: добавленная строка из LIGHT_WEAK_RE или одиночный CR (для Python это
    конец строки, а строки здесь делятся по LF). Выход с итогом в конце файла прощается только новому файлу, чей
    patch — весь файл: у правки окружения строки не видно."""
    if re.search(r"\r(?!\n|$)", patch):
        return True
    lines = patch.split("\n")
    body = [x[1:] for x in lines if x.startswith("+")]
    whole = (status == "added" and lines[0].startswith("@@ -0,0 ") and len(body) == additions
             and sum(x.startswith("@@") for x in lines) == 1)
    return any(LIGHT_WEAK_RE.search("+" + x) and not (whole and light_end(body, n))
               for n, x in enumerate(body))


def light_pr(files, count):
    """Лёгкий ли PR ядра (metis-1065): (True, сколько тестов и документов) или (False, почему нет). files — записи
    REST pulls/N/files, count — changedFiles из gh pr view: список не получен, пуст или неполон — не лёгкий."""
    if not isinstance(files, list) or not files or not isinstance(count, int) or isinstance(count, bool) \
            or len(files) != count or not all(isinstance(f, dict) for f in files):
        return False, "список файлов PR не получен, пуст или неполон"
    tests = docs = 0
    for f in files:
        name, status, cut = f.get("filename"), f.get("status"), f.get("deletions")
        if not isinstance(name, str) or not name:
            return False, "у файла PR нет имени"
        if f.get("previous_filename") is not None or status not in ("added", "modified"):
            return False, f"{name} — {status}: удаление, переименование и копирование не лёгкие"
        if LIGHT_NOT_RE.search(name):
            return False, f"{name} — инструкция агентам или пропуски раннера тестов"
        if status == "modified" and not (isinstance(f.get("patch"), str) and f["patch"]):
            return False, f"{name} — правка без patch (двоичный файл или большой дифф): удалённые строки не видны"
        if LIGHT_TEST_RE.fullmatch(name) and isinstance(cut, int) and not isinstance(cut, bool) and cut == 0:
            patch = f.get("patch")
            if not isinstance(patch, str) or not patch:
                if status != "added" or f.get("additions") != 0:
                    return False, f"{name} — тест без patch (двоичный файл или большой дифф): строки не видны"
            elif light_weak(patch, status, f.get("additions")):
                return False, f"{name} — добавлена строка, которая может выключать проверки (выход, skip, return, except)"
            tests += 1
        elif LIGHT_DOC_RE.fullmatch(name):
            docs += 1
        elif LIGHT_TEST_RE.fullmatch(name):
            return False, f"{name} — в тесте удалены строки ({cut})"
        else:
            return False, f"{name} — не тест и не документ (README*.md, drafts/*.md)"
    return True, f"тестов {tests}, документов {docs}"


def light_accept(r):
    """«Принять» в счёт на лёгком PR ядра (metis-1065): хук guard нашёл транскрипт argus, модели в нём — только
    claude-opus, effort запросов — только high (поля models и efforts). Поля нет (запись до metis-1065, транскрипта
    нет) или список пуст — не в счёт."""
    models, efforts = r.get("models"), r.get("efforts")
    return (isinstance(models, list) and bool(models)
            and all(isinstance(m, str) and m.startswith("claude-opus") for m in models)
            and isinstance(efforts, list) and bool(efforts) and all(e == LIGHT_EFFORT for e in efforts))


def light_same_head(view, again, sha):
    """Список файлов PR — того же head (metis-1065, TOCTOU): REST pulls/N/files не называет коммит, поэтому после него
    gh pr view ещё раз (again) — head тот же sha, base и changedFiles те же, что в view до запроса файлов. Иначе push в
    PR или смена base пришли между запросами: лёгким PR не считается."""
    count = again.get("changedFiles") if isinstance(again, dict) else None
    return (isinstance(again, dict) and str(again.get("headRefOid") or "").lower() == sha
            and isinstance(count, int) and not isinstance(count, bool) and count == view.get("changedFiles")
            and again.get("baseRefName") == view.get("baseRefName"))


# номер версии поднимает workflow release на main после слияния (metis-0512) — как _version_problem шлюза guard:
# совпадение ответов на общих случаях сверяет test_merge. Проход сливает PR ядра мимо хука guard, поэтому сверка здесь
PLUGIN_MANIFEST_RE = re.compile(r"plugins/[^/]+/\.claude-plugin/plugin\.json")
RELEASES_FILE = ".claude-plugin/releases.json"
JSON_STR_RE = re.compile(r'"(?:[^"\\]|\\.)*"')


def _touches_version(patch):
    for line in patch.splitlines():
        if line[:1] not in ("+", "-"):
            continue
        for m in JSON_STR_RE.finditer(line[1:]):
            try:
                val = json.loads(m.group(0))
            except ValueError:
                return True
            if isinstance(val, str) and val.strip().casefold() == "version":
                return True
    return False


def version_problem(files):
    """PR правит version в plugins/*/.claude-plugin/plugin.json (не новый и не удалённый файл; патча нет — тоже) или
    трогает .claude-plugin/releases.json — текст, иначе None."""
    hit = []
    for f in files:
        names = [n for n in (f.get("filename"), f.get("previous_filename")) if isinstance(n, str)]
        norm = [n.strip("/").casefold() for n in names]
        if not names:
            continue
        if RELEASES_FILE in norm:
            hit.append(f"{names[0]} (пишет только workflow release)")
        elif not any(PLUGIN_MANIFEST_RE.fullmatch(n) for n in norm) or f.get("status") in ("added", "removed"):
            continue
        elif not isinstance(f.get("patch"), str):
            hit.append(f"{names[0]} (патча нет — правку version не проверить)")
        elif _touches_version(f["patch"]):
            hit.append(f"{names[0]} (меняет version)")
    return f"PR трогает номер версии: {', '.join(hit)}" if hit else None


def is_core(path):
    """Ядро — как _is_core шлюза guard: папки CORE_DIR целиком и файлы CORE_FILES, без учёта регистра; ./, //, `..`
    в середине пути сводятся так же (posixpath.normpath, metis-0551 — совпадение сверяют test_merge_gate_*)."""
    p = posixpath.normpath(path.strip("/") or ".").strip("/").casefold()
    return p in {c.casefold() for c in CORE_FILES} or any(p == d or p.startswith(d + "/") for d in CORE_DIR)


def window_core(path):
    """Ядро для окна Touch ID: is_core или файл сборки и запуска окон BUILD_FILES (metis-0551)."""
    return is_core(path) or posixpath.normpath(path.strip("/") or ".").strip("/").casefold() in BUILD_FILES


# проверки GitHub на head PR (metis-0285, 0633, 0649, 0655): ci_verdict, ci_runs, ci_fork, ci_billing_ids,
# ci_billing, ci_job_unstarted, full_tests_record, required_checks, optional_checks, repo_entry (metis-1116),
# narrow_tests_record (metis-1050), ci_full_tests и CI_FULL_TESTS (metis-1305), ci_full_files_problem (metis-1306),
# REQUIRED_CHECKS, OPTIONAL_CHECKS, CI_RUNS_API, CI_BILLING, CI_ANNOTATIONS_API, CI_JOBS_API, FULL_TESTS, MAP_HASH_RE,
# CI_OK, CI_WAIT и CI_NONE —
# дословно те же, что в шлюзе guard (plugins/guard/hooks/merge_gate.py): плагины порознь,
# друг друга не импортируют, совпадение сверяет test_merge по AST. Правишь — правь оба
CI_OK = {"SUCCESS", "NEUTRAL", "SKIPPED"}
CI_WAIT = {"PENDING", "EXPECTED", "QUEUED", "IN_PROGRESS", "WAITING", "REQUESTED", ""}
CI_NONE = "проверки GitHub не получены"
# обязательные проверки (metis-0633): имя репозитория без владельца → (workflow, job, ветка base PR или None — любая).
# Имена — из .github/workflows репозитория: tests.yml гоняет job affected только на PR в main (job full — полный
# набор на macos-15 на каждый PR, но слияние не держит, он в OPTIONAL_CHECKS: metis-1050, 1111), check-traces.yml — job traces на любой PR (и на push: две записи traces на одном SHA).
# Тесты идут частями matrix (affected-shard, full-shard, metis-1111): проверки «<job> (K/N)», итог частей собирают
# job affected и full с прежними именами; сами части — в OPTIONAL_CHECKS (ci_verdict узнаёт их по имени job и скобкам).
# Совпадение с файлами workflows сверяет test_merge_gate_ci. Обязательная засчитывается только по запуску Actions от
# события pull_request на этом head (ci_runs) и только с итогом SUCCESS: SKIPPED закрыл бы её job, который не
# запускался, push-запуск проверяет ветку без слияния с base, а NEUTRAL у job Actions не бывает — его ставят
# сторонние приложения проверок. Нет такого запуска — «ещё не встала», а не пропуск. Другие проверки репозитория:
# красная из OPTIONAL_CHECKS — предупреждение, красная любая другая — отказ (Д1 argus #235: новый job на PR, не
# внесённый ни в один список, не проходит шлюз молча). Репозиторий без записи — обязательна каждая проверка его rollup
# (SUCCESS/NEUTRAL/SKIPPED).
REQUIRED_CHECKS = {"agent-kit": (("tests", "affected", "main"), ("check-traces", "traces", None)),
                   # приватный проект владельца (metis-1116): ключ — sha256 owner/name, job checks на PR в develop и main
                   # (ветки эпиков — без требования: их workflow может ещё не быть, PR ждал бы вечно — argus #479)
                   "sha256:c129d5351fda6914367cfb5dad1f34db32d2d3d4d78e01d8057e4ed318541e35": (
                       ("tests", "checks", "develop"), ("tests", "checks", "main")),
                   # приватные проекты владельца (metis-1116): job tests workflow tests.yml; первый — PR в develop и main,
                   # два других — PR в main
                   "sha256:ea51b160bc4a631ff36215d83bbdfbcdfca1d6496f30408026dc44b8aee56898": (
                       ("tests", "tests", "develop"), ("tests", "tests", "main")),
                   "sha256:ff077cd309a506e3835b53e229c77417d13fbf97aed0d793097efe33656b07fa": (("tests", "tests", "main"),),
                   "sha256:2a5649de52b60fec685194d24a1a9818a344298f3894e77ce924907fe3f51ed3": (("tests", "tests", "main"),)}
# необязательные проверки (Д1 argus #235): имя репозитория без владельца → (workflow, job, почему необязательна — с
# номером задачи). Каждый job workflows, который идёт на pull_request, — в REQUIRED_CHECKS или здесь: сверяет
# test_merge_gate_ci по файлам .github/workflows
OPTIONAL_CHECKS = {"agent-kit": (("tests", "full", "metis-1050, 1111: полный набор на macOS идёт на каждый PR, "
                                                   "слияние не держит"),
                                  ("tests", "full-shard", "metis-1111: части full, их итог собирает job full"),
                                  ("tests", "affected-shard", "metis-1111: части affected, их итог собирает "
                                                              "обязательный job affected"),
                                  ("tests", "revert-check", "metis-1176: тесты PR на исходниках merge-base, итог "
                                                            "читает argus"))}
# запуски Actions на head SHA: два GET REST (GraphQL — POST, его правило push ролям закрывает), связь — check_suite_id
CI_RUNS_API = ("repos/{repo}/actions/runs?head_sha={sha}&per_page=100",
               "repos/{repo}/commits/{sha}/check-runs?per_page=100")
# CI не запускался из-за лимита минут или оплаты GitHub Actions (metis-0655). Признак — по ответам GitHub, а не по
# памяти: в документации текста нет (docs.github.com: «usage is blocked», check-runs: conclusion и output), поэтому —
# по сохранённому ответу PR #222 (31.10, plugins/guard/tests/fixtures/ci-runs-pr222.json):
# проверка от Actions завершена с FAILURE, аннотация уровня failure на путь .github с этим текстом (запрос
# CI_ANNOTATIONS_API — только к таким проверкам).
# Текст поменяется — признака нет и отказ, как на любой красной.
# Аннотацию с тем же текстом может напечатать и сам job PR (`::error file=.github::…`), поэтому второе условие —
# job не стартовал (CI_JOBS_API, id проверки = id job): раннера не было и шагов нет. Это поле пишет GitHub, а не код
# job (docs.github.com/en/rest/actions/workflow-jobs: runner_id «integer or null», runner_name «string or null»,
# steps — массив; у заблокированных job PR #222 — 0, "" и [], у обычной красной PR #225 — номер раннера и 8 шагов)
CI_BILLING = ("The job was not started because recent account payments have failed or your spending limit needs to be "
              "increased")
CI_ANNOTATIONS_API = "repos/{repo}/check-runs/{id}/annotations?per_page=100"
CI_JOBS_API = "repos/{repo}/actions/jobs/{id}"
# полный набор тестов для записи на запасном пути (metis-0655): имя репозитория без владельца → команда после
# `pantheon review test --`. Засчитывается только запись с этой командой (full_tests_record); нет строки — запасного
# пути у репозитория нет, отказ
FULL_TESTS = {"agent-kit": ("heavy python3.14 -I plugins/pantheon/scripts/run-tests.py -j 3 plugins/guard "
                            "plugins/pantheon plugins/project-tools"),
              # приватный проект владельца (metis-1116), ключ — sha256 owner/name
              "sha256:c129d5351fda6914367cfb5dad1f34db32d2d3d4d78e01d8057e4ed318541e35": "pnpm run check",
              # те же проекты: тесты — `uv run pytest` (workflow tests.yml их PR)
              "sha256:ea51b160bc4a631ff36215d83bbdfbcdfca1d6496f30408026dc44b8aee56898": "uv run pytest", "sha256:ff077cd309a506e3835b53e229c77417d13fbf97aed0d793097efe33656b07fa": "uv run pytest", "sha256:2a5649de52b60fec685194d24a1a9818a344298f3894e77ce924907fe3f51ed3": "uv run pytest"}
# репозитории, у которых обязательный job CI сам гоняет полный набор тестов (metis-1305, слово владельца 20.11): ключ —
# как в REQUIRED_CHECKS → почему CI = полный набор. Для них SUCCESS всех обязательных проверок на head (ci_full_tests)
# засчитывается вместо записи tests на этом SHA. agent-kit здесь нет: его обязательный job affected — затронутые
# тесты, а не полный набор. Значение — (почему, пути, имена файлов): workflow PR из того же репозитория GitHub берёт с
# head PR, поэтому PR, задевающий .github/, пути (файл или папка от корня) или файл с одним из имён в любой папке, —
# всё, что задаёт команду полного набора и её зависимости, — CI вместо записи не получает: ci_full_files_problem
# (metis-1306, Д1 argus #523). Белого списка «только исходники» нет: иначе почти каждый PR снова требовал бы запись
CI_FULL_TESTS = {"sha256:c129d5351fda6914367cfb5dad1f34db32d2d3d4d78e01d8057e4ed318541e35": (
    "metis-1305: обязательный job tests/checks гоняет `pnpm check` — тот же полный набор, что FULL_TESTS "
    "(`pnpm run check`)", ("scripts", ".npmrc", ".pnpmfile.cjs", "pnpm-workspace.yaml", "pnpm-lock.yaml"),
    ("package.json", ".npmrc", "tsconfig*.json"))}


def repo_entry(table, repo, default=None):
    """Запись таблицы шлюза (REQUIRED_CHECKS, OPTIONAL_CHECKS, FULL_TESTS, NARROW_TESTS) для repo (metis-1116):
    сначала ключ «sha256:<hex>» от полного `owner/name` в нижнем регистре (приватные репозитории владельца: их имён в
    публичном коде нет, проверка личных следов), потом короткое имя без владельца (agent-kit, как раньше). Репозиторий
    с тем же коротким именем у другого владельца хеш приватного не даёт, а короткое имя вида «sha256:…» по таблице не
    ищется — ключ-хеш находит только полный `owner/name`."""
    full = str(repo or "").lower()
    if "/" in full:
        key = "sha256:" + hashlib.sha256(full.encode()).hexdigest()
        if key in table:
            return table[key]
    short = full.rsplit("/", 1)[-1]
    return default if short.startswith("sha256:") else table.get(short, default)


def required_checks(repo, base):
    """Обязательные (workflow, job) для PR в repo (owner/name) с веткой base; base не строка — все записи."""
    got = repo_entry(REQUIRED_CHECKS, repo, ())
    return tuple((w, j) for w, j, b in got if b is None or not isinstance(base, str) or b == base)


def ci_full_tests(repo, base, runs):
    """Зелёный CI репозитория — полный набор тестов (metis-1305): repo есть в CI_FULL_TESTS, обязательные проверки для
    base PR (required_checks) есть, и у каждой все запуски Actions от pull_request на этом head (runs — ответ ci_runs)
    завершены с SUCCESS (дубль — худший итог). True — запись tests на этом SHA не нужна; иначе False, как раньше."""
    required = required_checks(repo, base) if repo_entry(CI_FULL_TESTS, repo) else ()
    if not required or not isinstance(runs, list):
        return False
    got = {}
    for c in runs:
        if isinstance(c, dict) and c.get("event") == "pull_request":
            key = (str(c.get("workflowName") or ""), str(c.get("name") or ""))
            ok = (str(c.get("status") or "").upper() == "COMPLETED"
                  and str(c.get("conclusion") or "").upper() == "SUCCESS")
            got[key] = got.get(key, True) and ok
    return all(got.get(tuple(r)) is True for r in required)


def ci_full_files_problem(repo, paths):
    """Почему зелёный CI не засчитан вместо записи tests (metis-1306, Д1 argus #523), или None. paths — пути файлов PR
    (и previous_filename) или None — список не получен или неполон. Workflow PR из того же репозитория GitHub берёт с
    head PR: PR, который меняет .github/, пути из строки CI_FULL_TESTS (файл или папка от корня) или файл с именем из
    неё (`*` — любые знаки) в любой папке (без учёта регистра и ведущих «./» и «/»), мог подменить проверку пустым шагом — тогда нужна
    запись tests."""
    entry = repo_entry(CI_FULL_TESTS, repo)
    if not entry:
        return "репозитория нет в CI_FULL_TESTS"
    if not isinstance(paths, list) or not all(isinstance(p, str) for p in paths):
        return "список файлов PR не получен или неполон — меняет ли PR workflow или команду полного набора, не проверить"
    extra = entry[1] if isinstance(entry, tuple) and len(entry) > 1 else ()
    names = {x.casefold() for x in (entry[2] if isinstance(entry, tuple) and len(entry) > 2 else ())}
    guarded = [g.strip("/").casefold() for g in (".github", *extra)]
    for p in paths:
        n = p.strip("/").casefold()
        while n.startswith("./"):
            n = n[2:].lstrip("/")
        if any(fnmatch.fnmatchcase(n.rsplit("/", 1)[-1], x) for x in names) or any(n == g or n.startswith(g + "/") for g in guarded):
            return f"PR меняет {p} — CI не засчитан"
    return None


def ci_fork(view):
    """Голова PR из форка по ответу gh pr view (metis-0649): None — isCrossRepository не true (PR из того же
    репозитория), иначе (owner/name форка в нижнем регистре, ветка head) из headRepository.nameWithOwner и
    headRefName; поле не строка — пустая строка на его месте, и ci_runs отвечает «не получены»."""
    if not isinstance(view, dict) or view.get("isCrossRepository") is not True:
        return None
    repo, branch = view.get("headRepository"), view.get("headRefName")
    name = repo.get("nameWithOwner") if isinstance(repo, dict) else None
    return (name.lower() if isinstance(name, str) else "", branch if isinstance(branch, str) else "")


def optional_checks(repo):
    """Необязательные (workflow, job) repo (owner/name) из OPTIONAL_CHECKS: их красная — только предупреждение."""
    return tuple((w, j) for w, j, _ in repo_entry(OPTIONAL_CHECKS, repo, ()))


def ci_runs(workflow_runs, check_runs, sha, pr, fork=None):
    """Запуски Actions PR pr на коммите sha с событием: [{workflowName, name, status, conclusion, event, id,
    annotations}] (id проверки и число её аннотаций — для ci_billing, metis-0655) по ответам
    CI_RUNS_API (actions/runs и check-runs). Не идут в список: проверка без запуска Actions с тем же check_suite_id
    (стороннее приложение с тем же именем), чужой head_sha и запуск, в pull_requests которого нет этого PR (запуск
    чужого PR на том же SHA). PR из форка (fork — ответ ci_fork, metis-0649): у его запусков GitHub pull_requests не
    заполняет, поэтому засчитывается запуск от pull_request, у которого head_repository.full_name и head_branch —
    форк и ветка этого PR (фильтру REST не верим, поля сверяются здесь); форк или ветка не получены — строка «не
    получены». Ответ неполон (total_count больше полученного: per_page=100 без пагинации, скрытой может быть красная
    запись) — строка «неполные данные CI»; не разобран — None."""
    if fork is not None and not all(fork):
        return f"{CI_NONE}: PR из форка, а его репозиторий или ветка head не получены (gh pr view)"
    try:
        wr, cr = workflow_runs["workflow_runs"], check_runs["check_runs"]
        if workflow_runs["total_count"] > len(wr) or check_runs["total_count"] > len(cr):
            return (f"{CI_NONE}: неполные данные CI — запусков {workflow_runs['total_count']} и проверок "
                    f"{check_runs['total_count']}, а получено {len(wr)} и {len(cr)}")
        if fork is None:
            suites = {r["check_suite_id"]: r for r in wr
                      if r["head_sha"] == sha and str(pr) in [str(p["number"]) for p in r["pull_requests"]]}
        else:
            suites = {r["check_suite_id"]: r for r in wr
                      if r["head_sha"] == sha and r["event"] == "pull_request"
                      and r["head_repository"]["full_name"].lower() == fork[0] and r["head_branch"] == fork[1]}
        out = []
        for c in cr:
            run = suites.get(c["check_suite"]["id"])
            if run is not None and c["head_sha"] == sha:
                info = c.get("output") if isinstance(c.get("output"), dict) else {}
                out.append({"workflowName": str(run.get("name") or ""), "name": str(c.get("name") or ""),
                            "status": str(c.get("status") or ""), "conclusion": str(c.get("conclusion") or ""),
                            "event": str(run.get("event") or ""), "id": c.get("id"),
                            "annotations": info.get("annotations_count")})
        return out
    except (TypeError, KeyError, AttributeError):
        return None


def ci_billing_ids(runs, required):
    """id проверок, чьи аннотации нужны для признака «CI не запускался: лимит минут или оплата» (metis-0655): каждая
    обязательная (required) есть среди runs от pull_request, у каждой её запись завершена с SUCCESS или с FAILURE,
    id — целое и аннотации есть; хоть одна FAILURE. Иначе пусто: признака нет, и запросов аннотаций шлюз не делает."""
    if not isinstance(runs, list):
        return []
    must, seen, ids = [tuple(r) for r in required], set(), []
    for c in runs:
        if not isinstance(c, dict) or c.get("event") != "pull_request":
            continue
        key = (str(c.get("workflowName") or ""), str(c.get("name") or ""))
        if key not in must:
            continue
        seen.add(key)
        status, concl = str(c.get("status") or "").upper(), str(c.get("conclusion") or "").upper()
        if status == "COMPLETED" and concl == "SUCCESS":
            continue
        n = c.get("annotations")
        if status != "COMPLETED" or concl != "FAILURE" or type(c.get("id")) is not int or type(n) is not int or n < 1:
            return []
        ids.append(c["id"])
    return ids if all(k in seen for k in must) else []


def ci_job_unstarted(job):
    """Job не стартовал (metis-0655): ответ CI_JOBS_API — словарь, где runner_id 0 или null, runner_name пусто или
    null и steps — пустой список. Ключа нет, тип другой, ответа нет — стартовал (признака лимита нет)."""
    if not isinstance(job, dict) or "runner_id" not in job or "runner_name" not in job:
        return False
    rid = job["runner_id"]
    return (rid is None or type(rid) is int and rid == 0) and job["runner_name"] in (None, "") \
        and job.get("steps") == []


def ci_billing(runs, required, notes, jobs):
    """CI не запускался из-за лимита минут или оплаты (metis-0655): ci_billing_ids не пуст и у каждой такой проверки
    в notes ({id: ответ CI_ANNOTATIONS_API — список}) есть аннотация уровня failure на путь .github, текст которой
    начинается с CI_BILLING, и её job в jobs ({id: ответ CI_JOBS_API}) не стартовал (ci_job_unstarted). Ответа нет
    (сбой gh) или он не того типа — признака нет."""
    ids = ci_billing_ids(runs, required)
    return bool(ids) and isinstance(notes, dict) and isinstance(jobs, dict) and all(
        isinstance(notes.get(i), list) and any(
            isinstance(a, dict) and a.get("annotation_level") == "failure" and a.get("path") == ".github"
            and str(a.get("message") or "").startswith(CI_BILLING) for a in notes[i])
        and ci_job_unstarted(jobs.get(i)) for i in ids)


def full_tests_record(repo, rec):
    """Запись tests — полный прогон этого репозитория (metis-0655): её команда — FULL_TESTS репозитория (имя без
    владельца, регистр не важен). Хук guard пишет всю команду `pantheon review test -- <команда>`, проход `pantheon
    outside test` — саму команду; `heavy` впереди не важен — проход ставит его сам. Комментарий — как в bash, только
    «#» в начале слова (после пробела): хвост ` # …` снимается, а `слово#…` — часть слова, и команда уже другая.
    Другая команда, лишние слова (`&& …`, `; …`), нет строки в FULL_TESTS — не засчитывается."""
    want = repo_entry(FULL_TESTS, repo)
    cmd = rec.get("cmd") if isinstance(rec, dict) else None
    if not want or not isinstance(cmd, str):
        return False
    try:
        got, need = shlex.split(re.sub(r"\s#.*\Z", "", cmd, flags=re.S)), shlex.split(want)
    except ValueError:
        return False
    if len(got) > 3 and os.path.basename(got[0].rstrip("/")) == "pantheon" and got[1:4] == ["review", "test", "--"]:
        got = got[4:]
    got = got[1:] if got[:1] and os.path.basename(got[0]) == "heavy" else got
    need = need[1:] if need[:1] and os.path.basename(need[0]) == "heavy" else need
    return got == need


# узкая запись тестов на запасном пути (metis-0734; с metis-1050 09.11 — у любого PR, и ядра, и пачки): MAP_HASH_RE,
# narrow_tests_record и narrow_map_path — дословно те же, что в шлюзе guard (сверяет test_merge). Базу и карту шлюз guard
# сверяет git папки слияния (_narrow_problem), проход — через GitHub API (narrow_gh_problem)
MAP_HASH_RE = re.compile(r"[0-9a-f]{64}")


def narrow_tests_record(repo, rec):
    """Запись tests — узкий прогон этого репозитория (metis-0734) → (база, sha256 карты) или None. Команда — FULL_TESTS
    репозитория (full_tests_record) с одним `--affected` и одним `--base <SHA из 40 знаков>` (коммит, от которого
    раннер взял дифф: у `pantheon outside test --affected` — merge-base с base PR); files — непустой список меток, map —
    sha256 карты, по которой выбраны файлы. Другие ключи раннера (--only, --base=…), ref вместо SHA — None."""
    if not isinstance(rec, dict) or not isinstance(rec.get("cmd"), str):
        return None
    files, mp = rec.get("files"), rec.get("map")
    if not (isinstance(files, list) and files and all(isinstance(f, str) for f in files)) \
            or not (isinstance(mp, str) and MAP_HASH_RE.fullmatch(mp)):
        return None
    try:
        words = shlex.split(re.sub(r"\s#.*\Z", "", rec["cmd"], flags=re.S))
    except ValueError:
        return None
    # второй --base (или --affected) остаётся в rest — и full_tests_record его не примет
    if "--affected" not in words or "--base" not in words:
        return None
    i, j = words.index("--base"), words.index("--affected")
    base = words[i + 1] if i + 1 < len(words) else ""
    if not SHA_RE.fullmatch(base):
        return None
    rest = [w for k, w in enumerate(words) if k not in (i, i + 1, j)]
    return (base, mp) if full_tests_record(repo, {"cmd": shlex.join(rest)}) else None


def narrow_map_path(repo):
    """Путь карты affected-map.json от корня — рядом с run-tests.py команды FULL_TESTS репозитория; нет — None."""
    try:
        words = shlex.split(repo_entry(FULL_TESTS, repo) or "")
    except ValueError:
        return None
    script = next((w for w in words if posixpath.basename(w) == "run-tests.py"), None)
    return posixpath.join(posixpath.dirname(script), "affected-map.json") if script else None


# дельта мелкой правки проверенного PR (metis-0784, 0669): DELTA_* и delta_problem — дословно те же, что в шлюзе guard
# (сверяет test_merge). Шлюз guard считает дельту git папки слияния (_delta_link, _delta_heads), проход — тесты через
# GitHub API (delta_gh_problem), а argus — по решению шлюза guard (поле delta, code_facts)
DELTA_MAX_LINES = 200
DELTA_DEPTH = 4
# переименование в дельте — отказ (Д1 argus #420): git (-M) и GitHub compare (status renamed) находят его по-разному
DELTA_RENAME = "в дельте переименование — дельтой не засчитать (git и GitHub считают его по-разному): нужен полный круг"
DELTA_GATE_FILES = ("plugins/guard/hooks/merge_gate.py", "plugins/guard/hooks/guard_rules.py",
                    "plugins/pantheon/lib/merge.py", "plugins/pantheon/lib/merge_stuck.py",
                    "plugins/pantheon/lib/review_rules.py", "plugins/guard/hooks/tg_secret.py",
                    "plugins/guard/hooks/protect_config.py")


def delta_problem(rows, core=None):
    """Дельта годится для узкого круга → None или почему нет. rows — [(путь, добавлено, удалено)] по файлам дельты,
    у двоичного файла числа None; rows None — дельту не посчитали. core — признак ядра (путь → bool): задан — правило
    argus (дельта не задевает ядро), не задан — правило тестов (не задевает файлы шлюза DELTA_GATE_FILES). Путь
    сводится, как в is_core: ./, //, `..`, регистр. Двоичный файл — отказ: строки не посчитать. Строк (добавлено +
    удалено) больше DELTA_MAX_LINES — отказ. Пустая дельта годится."""
    if rows is None:
        return "дельту с прошлого head не посчитать"
    total = 0
    for path, added, deleted in rows:
        p = posixpath.normpath(str(path).strip("/") or ".").strip("/").casefold()
        if core(p) if core else p in DELTA_GATE_FILES:
            return f"дельта задевает {'ядро' if core else 'файл шлюза слияния'} {path}"
        if not (isinstance(added, int) and isinstance(deleted, int)):
            return f"в дельте двоичный файл {path} — строки не посчитать"
        total += added + deleted
    if total > DELTA_MAX_LINES:
        return f"дельта {total} строк — больше {DELTA_MAX_LINES}"
    return None


def ci_verdict(rollup, required=(), runs=None, optional=()):
    """(ok|wait|fail|empty, текст, предупреждения) по statusCheckRollup head PR. CheckRun — по status и conclusion,
    StatusContext — по state; ключ проверки — (workflowName, name) или context. Итог ключа — худший из его записей:
    дубль имени (push и pull_request на одном SHA) не прячет красную запись зелёной. required — обязательные
    (workflow, job): судятся только по runs (ci_runs) от события pull_request, зелёный итог — только SUCCESS; красная
    или пропущенная — fail, нет такого запуска или идёт — wait, runs не получены или неполны (строка) — fail.
    Остальные проверки rollup: красная из optional (optional_checks) — предупреждение, красная любая другая — fail
    (Д1 argus #235). required пуст — обязательна каждая проверка rollup (SUCCESS, NEUTRAL, SKIPPED), пустой rollup —
    empty."""
    if not isinstance(rollup, list) or required and not isinstance(runs, (list, str)):
        return "fail", CI_NONE, []
    if required and isinstance(runs, str):
        return "fail", runs, []
    rank = {"ok": 0, "wait": 1, "fail": 2}
    seen, pr_runs = {}, {}  # ключ → (итог, слово итога, имя для текста)
    for c in rollup:
        if not isinstance(c, dict):
            return "fail", f"{CI_NONE}: проверка не разобрана", []
        if "conclusion" in c or "status" in c and "state" not in c:   # CheckRun
            status, concl = str(c.get("status") or "").upper(), str(c.get("conclusion") or "").upper()
            res = "wait" if status != "COMPLETED" else "ok" if concl in CI_OK else "fail"
            word = (status or "нет статуса") if res == "wait" else (concl or "нет итога")
            key = (str(c.get("workflowName") or ""), str(c.get("name") or ""))
        else:                                                            # StatusContext
            st = str(c.get("state") or "").upper()
            res = "wait" if st in CI_WAIT else "ok" if st in CI_OK else "fail"
            word = st or "нет статуса"
            key = ("", str(c.get("context") or ""))
        if key not in seen or rank[res] > rank[seen[key][0]]:
            seen[key] = (res, word, ("/".join(k for k in key if k) or "?")[:60])
    for c in runs or ():
        if not isinstance(c, dict) or c.get("event") != "pull_request":
            continue
        status, concl = str(c.get("status") or "").upper(), str(c.get("conclusion") or "").upper()
        res = "wait" if status != "COMPLETED" else "ok" if concl == "SUCCESS" else "fail"
        word = (status or "нет статуса") if res == "wait" else (concl or "нет итога")
        key = (str(c.get("workflowName") or ""), str(c.get("name") or ""))
        if key not in pr_runs or rank[res] > rank[pr_runs[key][0]]:
            pr_runs[key] = (res, word, "/".join(key)[:60])
    must = [tuple(r) for r in required] or list(seen)
    judge = pr_runs if required else seen
    if not must:
        return "empty", "", []
    opt = [tuple(r) for r in optional]
    # часть matrix необязательного job — проверка «<job> (<значения matrix>)» того же workflow (metis-1111): её итог
    # держит собирающий job, а сама она судится как он; обязательные — только по точному имени
    opt += [k for k in seen if any(k[0] == w and k[1].startswith(j + " (") and k[1].endswith(")") for w, j in opt)]
    notes = [f"необязательная проверка GitHub {v[2]} красная: {v[1]}" for k, v in seen.items()
             if k not in must and k in opt and v[0] == "fail"]
    red = [f"проверка GitHub {judge[k][2]} {'красная' if judge[k][1] not in CI_OK else 'не прошла'}: {judge[k][1]}"
           for k in must if k in judge and judge[k][0] == "fail"]
    red += [f"проверка GitHub {v[2]} красная: {v[1]} (её нет ни в обязательных, ни в необязательных — красная любая "
            "проверка на PR — отказ)" for k, v in seen.items() if k not in must and k not in opt and v[0] == "fail"]
    if red:
        return "fail", "; ".join(red), notes
    missing = ["/".join(k) for k in must if k not in judge]
    if missing:
        return ("wait", "обязательные проверки GitHub ещё не встали (засчитывается запуск от pull_request на этом "
                "коммите): " + ", ".join(missing), notes)
    going = [judge[k][2] for k in must if judge[k][0] == "wait"]
    if going:
        return "wait", "проверки GitHub ещё идут: " + ", ".join(going), notes
    return "ok", "", notes


def ci_runs_fetch(repo, pr, sha, fork=None):
    """Запуски Actions на head SHA с событием (metis-0633): два GET REST по CI_RUNS_API, список ci_runs или None —
    gh не ответил или ответ не разобран; fork — голова PR из форка (ci_fork, metis-0649)."""
    got = []
    for api in CI_RUNS_API:
        try:
            r = subprocess.run([gh_path(), "api", api.format(repo=repo, sha=sha)], capture_output=True, text=True,
                               timeout=GH_TIMEOUT, env=gh_env())
            got.append(json.loads(r.stdout) if r.returncode == 0 else None)
        except (OSError, ValueError, subprocess.SubprocessError):
            return None
        if got[-1] is None:
            return None
    return ci_runs(got[0], got[1], sha, pr, fork)


def ci_notes_fetch(repo, ids):
    """Аннотации проверок ids (metis-0655): {id: список по CI_ANNOTATIONS_API или None — gh не ответил или ответ не
    разобран}. ids — из ci_billing_ids; пусто — запросов нет."""
    out = {}
    for i in ids:
        try:
            r = subprocess.run([gh_path(), "api", CI_ANNOTATIONS_API.format(repo=repo, id=i)], capture_output=True,
                               text=True, timeout=GH_TIMEOUT, env=gh_env())
            out[i] = json.loads(r.stdout) if r.returncode == 0 else None
        except (OSError, ValueError, subprocess.SubprocessError):
            out[i] = None
    return out


def ci_jobs_fetch(repo, ids):
    """Данные job проверок ids (metis-0655): {id: ответ CI_JOBS_API или None — gh не ответил или ответ не разобран};
    id проверки = id job. ids — из ci_billing_ids; пусто — запросов нет."""
    out = {}
    for i in ids:
        try:
            r = subprocess.run([gh_path(), "api", CI_JOBS_API.format(repo=repo, id=i)], capture_output=True,
                               text=True, timeout=GH_TIMEOUT, env=gh_env())
            out[i] = json.loads(r.stdout) if r.returncode == 0 else None
        except (OSError, ValueError, subprocess.SubprocessError):
            out[i] = None
    return out


def ci_billing_fetch(repo, runs, required):
    """ci_billing с запросами аннотаций и job (metis-0655): True или False; None — ci_billing_ids не пуст, а ответ на
    аннотации или job хоть одной проверки не получен (сбой gh, metis-0813: TLS x509 из окна): признак не проверить."""
    ids = ci_billing_ids(runs, required)
    notes, jobs = ci_notes_fetch(repo, ids), ci_jobs_fetch(repo, ids)
    if any(notes.get(i) is None or jobs.get(i) is None for i in ids):
        return None
    return ci_billing(runs, required, notes, jobs)


def _gh_json(path):
    """GET REST gh api path → (код, разобранный JSON или None); сбой gh, таймаут, не-JSON — (None, None)."""
    try:
        r = subprocess.run([gh_path(), "api", path], capture_output=True, text=True, timeout=GH_TIMEOUT, env=gh_env())
    except (OSError, subprocess.SubprocessError):
        return None, None
    if r.returncode != 0:  # «нет» — только точный ответ gh «(HTTP 404)» последней строкой, иначе сбой
        last = (r.stderr or "").strip().splitlines()[-1:] or [""]
        return ("404" if last[0].rstrip().endswith("(HTTP 404)") else None), None
    try:
        return "200", json.loads(r.stdout)
    except ValueError:
        return None, None


def no_pr_workflows(repo, base, head=None):
    """True — каталога .github/workflows нет ни на head PR, ни на base-ветке (metis-1207: проверок не встанет, ждать
    нечего); False — есть или не определить (gh не ответил, ответ не разобран — сбой не пропускает). Правило то же, что у
    шлюза guard (merge_gate._has_workflows): любой непустой каталог — ждать, триггеры не разбираем; иначе проход
    показал бы окно Touch ID, а шлюз отказал бы в слиянии. Смотрим и head, и base: PR, который удаляет свои workflows,
    не уводит заявку от CI (находка проверки безопасности #475), а PR, который их добавляет, ждёт своих проверок. Head
    (SHA) и ветка base сначала должны ответить 200 — 404 нечитаемого репозитория, коммита или ветки не сойдёт за
    «workflows нет»."""
    if not isinstance(base, str) or not base or not isinstance(head, str) or not SHA_RE.fullmatch(head):
        return False
    return all(_workflows_absent(repo, ref, probe) for ref, probe in (
        (head, f"repos/{repo}/commits/{head}"),
        (base, f"repos/{repo}/branches/{urllib.parse.quote(base, safe='')}")))


def _workflows_absent(repo, ref, probe):
    """True — на ref нет каталога .github/workflows (точный 404) или он пуст. probe — путь REST, который сперва должен
    ответить 200 (коммит или ветка). Каталог — через gh REST (GraphQL ролям закрыт)."""
    if _gh_json(probe)[0] != "200":
        return False
    code, listing = _gh_json(f"repos/{repo}/contents/.github/workflows?ref={urllib.parse.quote(ref, safe='')}")
    return code == "404" or (code == "200" and listing == [])


def ci_state(rollup, required=(), runs=None, optional=(), repo=None, base=None, head=None):
    """(ok|wait|fail, текст, предупреждения о красных необязательных) по ci_verdict. Проверок нет — wait: они ещё не
    встали; по 24 ч заявка всё равно гаснет. Исключение (metis-1207): repo, base и head переданы, обязательных проверок
    нет, а каталога .github/workflows нет ни на head, ни на base-ветке PR (no_pr_workflows), — ok NO_CI:
    ждать нечего. Обязательные есть, а запуски Actions не получены (runs None) — тоже wait: сбой gh не снимает заявку."""
    if required and runs is None:
        return "wait", "запуски Actions на head PR не получены", []
    state, why, notes = ci_verdict(rollup, required, runs, optional)
    if state == "empty":
        if not required and repo and base and head and no_pr_workflows(repo, base, head):
            return "ok", NO_CI, notes
        return "wait", "проверок GitHub пока нет", notes
    if state == "ok":
        return "ok", f"CI ✓ ({len(rollup)})", notes
    return state, why, notes


# --- шлюз -----------------------------------------------------------------------------------------------------------

def _reviewer(r):
    """Рецензент вердикта — пара (session_id, agent_id), как в шлюзе guard (metis-0158)."""
    by = r.get("by") if isinstance(r.get("by"), dict) else {}
    return by.get("session_id") or "", by.get("agent_id") or ""


# поле «вернули» (metis-0497, Д1 ревью PR #149 r2): pair_match, returned_lie, returned_lifts и base_counts
# (metis-0965) — дословно те же, что в шлюзе guard (merge_gate.py), сверяет test_merge (AST). Правишь — правь оба
def pair_match(pair, rec):
    """Пара agent8[/сессия8] из поля «вернули» или `pantheon review report` — рецензент записи rec (metis-0497):
    agent_id записи начинается с первой части, session_id — со второй (если она есть)."""
    parts = pair.lower().split("/") if isinstance(pair, str) else []
    by = rec.get("by") if isinstance(rec.get("by"), dict) else {}
    aid, sid = str(by.get("agent_id") or "").lower(), str(by.get("session_id") or "").lower()
    return (1 <= len(parts) <= 2 and all(parts) and bool(aid) and aid.startswith(parts[0])
            and (len(parts) == 1 or bool(sid) and sid.startswith(parts[1])))


def returned_lie(a, verdicts):
    """Пары поля «вернули» записи a, за которыми нет «вернуть» на этом PR, записанного раньше a (metis-0497): поле
    — слово лида, сверяется с журналом. verdicts — вердикты argus PR по порядку записи, a среди них. Поля нет — [].
    Пара самого рецензента a (agent8 — его agent_id, сессия любая) не сверяется (Д4 argus #382, вариант Б): опечатка
    лида в сессии (#286) отбросила бы «принять», которое снимает своё «вернуть» правилом 1 или 2, — лишний круг.
    Чужое «вернуть» и без неё снимает только взятый отчёт (returned_lifts)."""
    got = a.get("returned")
    if not isinstance(got, list):
        return []
    before = verdicts[:next((i for i, r in enumerate(verdicts) if r is a), len(verdicts))]
    return [p for p in got if not pair_match(str(p).split("/")[0], a)
            and not any(r.get("kind") == "reject" and pair_match(p, r) for r in before)]


def base_counts(rec, view):
    """Засчитывается ли «принять» rec для PR с view (metis-0965): base записи (baseRefName PR, когда argus записал
    вердикт) — нынешняя base PR. PR перевели на другую ветку (gh pr edit --base) — сливается другой дифф, «принять»
    было не про него. Поля base нет (запись до 0965 или gh не ответил при записи) или base PR неизвестна — не в счёт."""
    base = view.get("baseRefName") if isinstance(view, dict) else None
    return isinstance(base, str) and bool(base) and rec.get("base") == base


def returned_lifts(a, r):
    """Может ли «принять» a другого argus снять «вернуть» r (metis-0497). Без поля «вернули» — да, как раньше:
    свежий argus ведёт полный круг. С полем — повторный круг: снимает, только если a взяло отчёт вернувшего (его
    пара в reported — успешный `pantheon review report`, metis-0602). Иначе a — продолженный argus, Б вернувшего он
    не видел, и «вернуть» снимает только сам вернувший тем же вызовом (Д1 ревью PR #149 r2)."""
    if not isinstance(a.get("returned"), list):
        return True
    got = a.get("reported")
    return isinstance(got, list) and any(pair_match(p, r) for p in got)


def base_tip(repo, branch):
    """Живая вершина ветки branch (gh api …/git/ref/heads/<branch>) — SHA в нижнем регистре или None: сбой gh, не та
    ветка, не коммит. Тот же источник, что у шлюза guard (merge_gate._base_tip): с ним сверяется base_oid решения."""
    if not isinstance(branch, str) or not re.fullmatch(r"(?!.*\.\.)(?!/)(?!.*//)[A-Za-z0-9._/-]{1,200}(?<![/.])", branch):
        return None
    try:
        r = subprocess.run([gh_path(), "api", f"repos/{repo}/git/ref/heads/{branch}"], capture_output=True, text=True,
                           timeout=GH_TIMEOUT, env=gh_env())
        ref = json.loads(r.stdout) if r.returncode == 0 else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    if not isinstance(ref, dict):
        return None
    obj = ref.get("object") if isinstance(ref.get("object"), dict) else {}
    sha = obj.get("sha")
    if ref.get("ref") != "refs/heads/" + branch or obj.get("type") != "commit" or not isinstance(sha, str) \
            or not re.fullmatch(r"[0-9a-f]{40}", sha.lower()):
        return None
    return sha.lower()


def code_facts(repo, pr, sha, view):
    """(same, differs, delta) — head PR, чей код шлюз guard сверил с кодом sha (metis-0966, 0396, 0443, вариант А): same
    — тот же код (отпечаток собственного диффа или слияние, merge_gate._merge_same), differs — посчитано, код другой,
    delta — sha лишь мелкая правка поверх head вне ядра (merge_gate._delta_heads, metis-0784; поле delta решения —
    список строк, иначе пусто: решения старше поля его не несут). Берётся
    последнее решение (запись kind "decision" в carry.jsonl, её пишет хук guard при `pantheon merge request`, P.
    review_decisions) на sha и нынешнюю base PR, записанное не раньше REQUEST_TTL назад и на нынешней вершине ветки
    base (base_oid решения — живая вершина base_tip: main ушёл вперёд — решение о другом слиянии). Нет решения —
    пустые множества: у прохода нет git папки слияния, другой коммит здесь — неизвестный код, и шлюз судит строго."""
    base = view.get("baseRefName") if isinstance(view, dict) else None
    tip = []
    for d in reversed(P.review_decisions(repo, pr)):
        try:
            age = P.now() - datetime.fromisoformat(str(d.get("time"))).timestamp()
        except ValueError:
            continue
        if d.get("sha") == sha and isinstance(base, str) and base and d.get("base") == base \
                and 0 <= age <= REQUEST_TTL:
            if not tip:
                tip.append(base_tip(repo, base))  # gh — только когда есть решение-кандидат, один раз
            if str(d.get("base_oid") or "").lower() != tip[0]:  # вершины нет (None) — тоже не та
                return frozenset(), frozenset(), frozenset()
            same, differs = set(d["same"]) - {sha}, set(d["differs"]) - {sha}
            delta = d.get("delta") if isinstance(d.get("delta"), list) else []
            delta = {h for h in delta if isinstance(h, str)} - same - {sha}
            return frozenset(same - differs), frozenset(differs - same), frozenset(delta)
    return frozenset(), frozenset(), frozenset()


def decision_hint(repo, pr, sha, view=None):
    """Почему у прохода нет фактов о коде прошлых head (metis-1181): текст «повтори `pantheon merge request`» или None —
    решение хука guard на sha записано и досчитано. Берётся последняя за REQUEST_TTL запись carry.jsonl kind
    "decision" на sha или "decision-miss" (след несделанной сверки, merge_gate._decision_miss) на sha или без head.
    view — ответ gh pr view: решение записано на прошлой вершине ветки base (в base с тех пор слили PR) — code_facts
    его не берёт, и текст велит повторить заявку, а не звать нового argus (metis-1249, BA #72)."""
    last = None
    for d in P.carry_records(repo, pr):
        if d.get("kind") not in ("decision", "decision-miss") or d.get("sha") not in (sha, "") \
                or d.get("kind") == "decision" and d.get("sha") != sha:
            continue
        try:
            age = P.now() - datetime.fromisoformat(str(d.get("time"))).timestamp()
        except ValueError:
            continue
        if 0 <= age <= REQUEST_TTL:
            last = d
    again = f"повтори `pantheon merge request {pr} -R {repo}` из клона репозитория"
    if last is None:
        return f"сверка кода прошлых head хуком guard не записана — {again}"
    why = "; ".join(str(w) for w in last.get("why") or [] if isinstance(w, str))
    if last.get("kind") == "decision-miss":
        return f"сверка кода прошлых head хуком guard не успела ({why or 'причина не названа'}) — {again}"
    base = view.get("baseRefName") if isinstance(view, dict) else None
    old = str(last.get("base_oid") or "").lower()
    if old and isinstance(base, str) and base and last.get("base") == base:
        tip = base_tip(repo, base)
        if tip and tip != old:
            return (f"сверка кода прошлых head записана на вершине {base} {old[:12]}, а ветка уже на {tip[:12]} — "
                    f"{again}")
    # повтор снимает только срок хука и молчание gh; «старше CARRY_HEADS», «не клон», бюджет сверки и прочее он не
    # снимет — тогда прежний текст отказа (дельта-круг, новый круг argus)
    retry = "; ".join(w for w in last.get("why") or [] if isinstance(w, str) and _retry_why(w))
    return f"сверка кода прошлых head хуком guard не досчитана ({retry}) — {again}" if retry else None


def _retry_why(why):
    """Причина несделанной сверки, которую снимет повтор заявки (metis-1181): срок хука или gh не ответил; коммита нет
    в git клона — после git fetch (metis-1249, BA #72: новой вершины base в клоне не было)."""
    return "срок хука" in why or "git fetch" in why \
        or "gh" in why and any(w in why for w in ("не ответил", "не успел", "не получить"))


def held_rejects(verdicts, sha, differs=frozenset(), same=frozenset()):
    """«Вернуть» argus на PR (любой head), которые в силе для слияния sha (metis-0465). verdicts — вердикты argus PR
    по порядку записи, «принять» — только засчитанные (review_accept_counts). Правило шлюза guard (merge_gate._lifts):
    снимает «принять», записанное после «вернуть», 1) того же рецензента на том же head, на sha или на head того же
    кода, что sha (same решения шлюза guard, metis-1199: вернувший принял следующий head, а потом подтянули base);
    2) другого argus на sha, если «вернуть» на head с другим кодом — head из differs решения шлюза guard (code_facts,
    metis-0966), — и у «принять» с полем «вернули» — только взявшего отчёт вернувшего (returned_lifts, metis-0497).
    Решения нет или код head «вернуть» не посчитан — второй argus «вернуть» не снимает: rebase с тем же кодом — не новый код. Третий head
    (правило 3 шлюза guard) «вернуть» не снимает: строже, на sha нужны свои «принять».
    Расхождение с guard (metis-1206): случай 1 по same здесь не требует одной merge-base head «вернуть» и «принять», а
    _lifts на третьем head (правило 4) сверяет код — где guard «вернуть» держит, слияние всё равно не пройдёт у него."""
    def lifts(a, r):
        return a["kind"] == "accept" and (_reviewer(a) == _reviewer(r)
                                          and (a["sha"] in (r["sha"], sha) or a["sha"] in same)
                                          or a["sha"] == sha != r["sha"] and r["sha"] in differs
                                          and returned_lifts(a, r))
    return [r for i, r in enumerate(verdicts) if r["kind"] == "reject" and not any(lifts(a, r) for a in verdicts[i + 1:])]


def reject_floor(verdicts, p=None, fresh=frozenset()):
    """Отсечка, как merge_gate._floor шлюза guard: номер последнего «вернуть», которое тот же рецензент не снял
    «принять» на том же head, или -1. «Принять», записанное до неё, не в счёт и на своём head: иначе откат force-push к
    коду, принятому до «вернуть», прошёл бы по старым «принять» (metis-0465). Для переноса дельтой (delta_carry,
    metis-0784) «вернуть» на прошлом head p снимает и «принять» того же рецензента на head кода sha (fresh): вернувший
    сам принял исправление. У шлюза guard переноса дельтой нет — там правило прежнее."""
    floor = -1
    for i, r in enumerate(verdicts):
        heads = {r["sha"], *fresh} if r["sha"] == p else {r["sha"]}
        if r["kind"] == "reject" and not any(a["kind"] == "accept" and _reviewer(a) == _reviewer(r)
                                             and a["sha"] in heads for a in verdicts[i + 1:]):
            floor = i
    return floor


def delta_carry(verdicts, sha, same, p):
    """Перенос «принять» с прошлого head p на sha дельтой (metis-0784; sha — мелкая правка поверх p вне ядра, поле
    delta решения шлюза guard) → засчитанные вердикты или None — перенос не годится. Берётся последний вердикт каждого
    рецензента на p и на head кода sha (sha и same) после отсечки reject_floor (p, fresh). Годится, если 1) не меньше
    MIN_ACCEPTS рецензентов, видевших весь код (вердикт на самом p), последним дали «принять»: вердикт только на head
    кода sha (sha или head из same — тот же код) — дельта-круг, полного круга он не заменяет (иначе вливание main
    после отказа «1 из 2» сделало бы дельта-«принять» полным, Б argus #420 r2); 2) хотя бы одно последнее «принять» —
    на head кода sha:
    дельту проверил argus; 3) каждый, кто вернул p, позже принял head кода sha. Порядок записей «принять» не важен
    (Б1 argus #420)."""
    fresh = {sha, *same}
    floor = reject_floor(verdicts, p, fresh)
    latest, full = {}, set()
    for i, r in enumerate(verdicts):
        if i > floor and (r["sha"] == p or r["sha"] in fresh):
            latest[_reviewer(r)] = r
            if r["sha"] == p:
                full.add(_reviewer(r))
    ok = [r for r in latest.values() if r["kind"] == "accept"]
    if len([r for r in ok if _reviewer(r) in full]) < MIN_ACCEPTS:
        return None
    if not any(r["sha"] in fresh for r in ok):
        return None
    if not all(any(a["kind"] == "accept" and _reviewer(a) == _reviewer(r) and a["sha"] in fresh
                   for a in verdicts[i + 1:]) for i, r in enumerate(verdicts) if r["kind"] == "reject" and r["sha"] == p):
        return None
    return ok


def delta_rule(prev="прошлый head", head="этом head"):
    """Условия delta_carry словами — одни для подсказок gate и `pantheon review delta` (metis-1094)."""
    return (f"не меньше {MIN_ACCEPTS} argus, смотревших сам {prev}, последним вердиктом дали «принять», хотя бы одно "
            f"последнее «принять» — на {head}, а каждый argus, вернувший {prev}, сам позже дал «принять» на {head}; "
            f"вернувшего не продолжили — переноса нет, нужны {MIN_ACCEPTS} новых «принять» на {head}")


def _view_problem(view, sha, ref="<N>"):
    """Первые проверки gate по ответу gh pr view: (wait|fail, текст) или None — PR открыт, не черновик, на sha."""
    if not isinstance(view, dict):
        return "wait", "gh pr view не ответил"
    if str(view.get("state") or "").upper() != "OPEN":
        return "fail", f"PR не открыт ({view.get('state')})"
    if view.get("isDraft"):
        return "fail", f"PR — черновик: сначала gh pr ready {ref}"
    if not view.get("baseRefName") or not isinstance(view.get("baseRefName"), str):
        return "wait", "gh pr view не дал base PR (baseRefName) — «принять» с base не сверить (metis-0965)"
    head = str(view.get("headRefOid") or "").lower()
    if head != sha:
        return "fail", f"у PR новый коммит {head[:7] or '?'} — нужна новая заявка"
    return None


def compare_files(repo, base, sha):
    """Файлы REST compare base...sha — привязаны к коммиту sha, а не к текущему head PR (metis-1073). Список или None —
    нет base, gh не ответил или ответ не тот. GitHub отдаёт не больше 300 файлов: больше — не совпадёт с changedFiles."""
    if not isinstance(base, str) or not base:
        return None
    try:
        r = gh_run(["api", f"repos/{repo}/compare/{urllib.parse.quote(base, safe='/')}...{sha}"])
        data = json.loads(r.stdout) if r.returncode == 0 else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    files = data.get("files") if isinstance(data, dict) else None
    return files if isinstance(files, list) else None


def gate(repo, pr, sha, view):
    """Шлюз на этот head заново: (ok|wait|fail, текст). Записи шлюза пишет только хук guard (роли их не подделают)."""
    why = _view_problem(view, sha, f"{pr} -R {repo}")
    if why:
        return why
    recs = P.review_records(repo)
    no_tests = not any(r.get("kind") == "tests" and r.get("sha") == sha for r in recs)
    # metis-1305: у репозитория из CI_FULL_TESTS запись заменяет зелёный обязательный CI — решается ниже, после CI
    if no_tests and not repo_entry(CI_FULL_TESTS, repo):
        return "fail", f"нет записи тестов шлюза на {sha[:12]}"
    verdicts = []
    for r in recs:
        by = r.get("by") if isinstance(r.get("by"), dict) else {}
        if r.get("kind") in ("accept", "reject") and by.get("agent_type") == "argus" and r.get("pr") == pr \
                and isinstance(r.get("sha"), str):
            # «принять» без перечня или не на Opus не засчитывается — как будто его нет; «вернуть» любой модели в силе.
            # Правило общее с итогом `pantheon review status` (P.review_accept_counts, metis-0393) — из
            # lib/review_rules.py, ядра защит (metis-0858)
            if r["kind"] == "accept" and not (P.review_accept_counts(r) and base_counts(r, view)):
                continue
            verdicts.append(r)
    # поле «вернули» называет рецензента без «вернуть» на PR — «принять» не в счёт, как в шлюзе guard (metis-0497)
    verdicts = [r for r in verdicts if not (r["kind"] == "accept" and returned_lie(r, verdicts))]
    # «вернуть» привязано к PR, на каком бы head оно ни было (metis-0465), как в шлюзе guard; код прошлых head — из
    # решения шлюза guard при `pantheon merge request` (code_facts, metis-0966)
    same, differs, delta = code_facts(repo, pr, sha, view)
    held = held_rejects(verdicts, sha, differs, same)
    # код прошлых head не сверен — подсказка «повтори заявку», а не нового argus (metis-1181)
    if held:
        heads = ", ".join(r["sha"][:12] for r in held)
        unknown = [r for r in held if r["sha"] != sha and r["sha"] not in same | differs]
        hint = decision_hint(repo, pr, sha, view) if unknown else None
        if hint:
            return "fail", (f"«вернуть» от argus на {heads} в силе: код этого head с {sha[:12]} не сверен, а без сверки "
                            f"свежее «принять» на {sha[:12]} его не снимает; {hint}")
        return "fail", (f"«вернуть» от argus на {heads} в силе: оно привязано к PR, "
                        f"снимает его «принять» после него — того же рецензента или свежее на {sha[:12]} с другим "
                        "кодом (код сверяет шлюз guard при `pantheon merge request` из клона репозитория)")
    floor = reject_floor(verdicts)
    # «принять» с head того же кода переносится на sha, как в шлюзе guard (_carried, metis-0396): последний вердикт
    # каждого рецензента — на sha и этих head, в счёт — записанные после отсечки. «Принять» на head из delta (sha —
    # мелкая правка поверх вне ядра, metis-0784) — по правилу delta_carry: полный круг на нём и «принять» дельты
    latest = {}
    for i, r in enumerate(verdicts):
        if r["sha"] == sha or r["sha"] in same:
            latest[_reviewer(r)] = (i, r)
    counted = [r for i, r in latest.values() if i > floor]
    for p in delta if len(counted) < MIN_ACCEPTS else ():
        got = delta_carry(verdicts, sha, same, p)
        if got and len(got) >= MIN_ACCEPTS:
            counted = got
            break
    # лёгкий PR ядра (metis-1065): одного «принять» хватает, если оно от argus Opus с effort high, а дифф PR — только
    # добавленные тесты и документы (light_pr по REST pulls/N/files). Файлы не получены — ждём, а не пропуск
    need, light = MIN_ACCEPTS, ""
    if 0 < len(counted) < MIN_ACCEPTS:
        light = ("; одного хватает лишь лёгкому PR ядра (только добавленные тесты и документы) с «принять» argus Opus "
                 "effort high по транскрипту (поле efforts) — такого «принять» нет, лёгкость PR не проверялась")
        if any(light_accept(r) for r in counted):
            raw = []
            if pr_files(repo, pr, view, raw) is None:
                return "wait", (f"«принять» от argus на Opus — {len(counted)} из {MIN_ACCEPTS}: список файлов PR не "
                                "получен или неполон — лёгкий ли PR ядра (хватило бы 1 argus Opus high), не проверить")
            ok, what = light_pr(raw, view.get("changedFiles"))
            if ok:   # файлы взяты после view: push в PR между запросами — файлы другого head (TOCTOU), сверка заново
                again = pr_view(repo, pr)
                if not isinstance(again, dict):
                    return "wait", (f"«принять» от argus на Opus — {len(counted)} из {MIN_ACCEPTS}: gh pr view не "
                                    "ответил при сверке head после списка файлов — лёгкий ли PR ядра, не проверить")
                ok = light_same_head(view, again, sha)
                what = what if ok else ("head, base или число файлов PR сменились, пока шлюз читал список файлов, — "
                                        "файлы могли быть другого коммита")
            if ok:   # и по compare base...sha: A→B→A между двумя view список pulls/N/files не выдаёт (metis-1073)
                pinned = compare_files(repo, view.get("baseRefName"), sha)
                if pinned is None:
                    return "wait", (f"«принять» от argus на Opus — {len(counted)} из {MIN_ACCEPTS}: compare base...head "
                                    "не получен — лёгкий ли PR ядра, не проверить")
                ok, got = light_pr(pinned, view.get("changedFiles"))
                what = what if ok else f"по compare base...head: {got}"
            need, light = (1, f" (лёгкий PR ядра: только добавленные тесты/документы, {what} — 1 argus Opus high)") \
                if ok else (MIN_ACCEPTS, f"; PR ядра не лёгкий: {what}")
    # metis-1445: ревью ядра отложено владельцем — «принять» не хватает, а PR (в ядре и вне) идёт без них; «вернуть» выше в силе
    skip = core_review_skip(repo, pr, view) if len(counted) < need else None
    if skip is not None and skip[0] != "ok":
        return skip
    if len(counted) < need and skip is None:
        cut = len(latest) - len(counted)
        gone = {r["sha"] for r in verdicts if r["kind"] == "accept"} - {sha} - same - {r["sha"] for r in counted}
        moved = len(gone)
        # код прошлых head не сверен хуком — сначала повторить заявку (metis-1181), а не звать нового argus
        hint = decision_hint(repo, pr, sha, view) if gone - differs else None
        return "fail", (f"«принять» от argus на Opus — {len(counted)} из {MIN_ACCEPTS}" + light
                        + (f"; ещё {cut} записано раньше «вернуть» на другом head — не в счёт (откат к принятому коду)"
                           if cut else "")
                        + (f"; «принять» на {moved} прошлых head не перенесено: {hint}" if hint else
                           f"; «принять» на {moved} прошлых head не перенесено: код не сверен с {sha[:12]} или другой "
                           "— сверяет шлюз guard при `pantheon merge request` из клона репозитория; после мелкой правки "
                           f"вне ядра переносится дельта-кругом (`pantheon review delta`): {delta_rule()}" if moved else "")
                        + (CORE_REVIEW_HINT if repo in CORE_REVIEW_REPOS else ""))
    latest = counted
    required = required_checks(repo, view.get("baseRefName"))
    runs = ci_runs_fetch(repo, pr, sha, ci_fork(view)) if required else None
    state, why, notes = ci_state(view.get("statusCheckRollup"), required, runs, optional_checks(repo), repo,
                                  view.get("baseRefName"), sha)
    # красные необязательные (OPTIONAL_CHECKS) — в тексте пропуска, и на запасном пути тоже (С1 argus #248)
    warn = "".join(f"; {n}" for n in notes)
    state, why = billing_verdict(repo, sha, recs, runs, required, state, why, view.get("baseRefName"))
    if state != "ok":
        return state, why
    if no_tests and not ci_full_tests(repo, view.get("baseRefName"), runs):
        return "fail", (f"нет записи тестов шлюза на {sha[:12]}, а зелёный CI вместо неё не засчитан: не все "
                        "обязательные проверки — SUCCESS запуска от pull_request на этом коммите (CI_FULL_TESTS)")
    if no_tests:
        # metis-1306 (Д1 argus #523): PR правит workflow или команду полного набора — CI вместо записи не засчитан
        paths = pr_files(repo, pr, view)
        if paths is None:
            return "wait", (f"нет записи тестов шлюза на {sha[:12]}: список файлов PR не получен или неполон — меняет "
                            "ли PR workflow или команду полного набора (CI_FULL_TESTS), не проверить")
        hit = ci_full_files_problem(repo, paths)
        if hit:
            return "fail", f"нет записи тестов шлюза на {sha[:12]} ({hit})"
    if skip is not None:
        return "ok", (f"{UNREVIEWED} до {skip[1]['until']} ({skip[1]['decision']}, {CORE_REVIEW_TASK}): argus "
                      f"×{len(latest)} из {MIN_ACCEPTS}, {why}{warn}")
    return "ok", f"argus ×{len(latest)} ✓{light if need < MIN_ACCEPTS else ''}, {why}{warn}"


def billing_verdict(repo, sha, recs, runs, required, state, why, base_name=None):
    """Итог CI в gate (state, why — вердикт ci_state): (ok|wait|fail, текст). Зелёный — «CI ✓», CI у репозитория нет
    (NO_CI, metis-1207) — как есть, чтобы окно Touch ID не писало «CI ✓»; идёт — как есть.
    Красный: CI не запускался из-за лимита минут или оплаты
    (metis-0655) — вместо CI засчитывается запись тестов на этот SHA с командой полного набора FULL_TESTS
    (full_tests_record), как в шлюзе guard (_billing_problem), или узкая (narrow_tests_record, metis-1050) — её база и
    карта сверены с GitHub (narrow_gh_problem); нет такой записи или FULL_TESTS у репозитория — fail по
    красной. Аннотации или job не получены (сбой gh) — wait: признак не проверить, а снять заявку по красной значило бы
    потерять запасной путь (metis-0813). Так же и сбой gh при сверке узкой записи (GhFail, metis-1070)."""
    if state != "fail":
        return state, "CI ✓" if state == "ok" and why != NO_CI else why
    billing = ci_billing_fetch(repo, runs, required)
    if billing is None:
        return "wait", f"аннотации CI не получены (сбой gh) — лимит минут или нет, не проверить; {why}"
    if not billing:
        return "fail", why
    mine = [r for r in recs if r.get("kind") == "tests" and r.get("sha") == sha]
    if any(full_tests_record(repo, r) for r in mine):
        return "ok", f"{BILLING_OK}{sha[:12]}"
    whys = []
    for base, mp in [got for r in mine for got in [narrow_tests_record(repo, r)] if got]:
        bad = narrow_gh_problem(repo, sha, base_name, base, mp, recs)
        if bad is None:
            return "ok", f"{BILLING_OK}{sha[:12]} (узкий прогон: затронутые PR тесты)"
        whys.append(bad)
    miss = next((w for w in whys if isinstance(w, GhFail)), None)
    if miss:
        return "wait", f"узкая запись тестов не сверена: {miss}; {why}"
    return "fail", (f"{why}; CI не запускался (лимит минут GitHub Actions), а записи полного набора тестов "
                    f"(FULL_TESTS) или годной узкой (--affected) на {sha[:12]} нет"
                    + (f"; узкая не засчитана: {whys[-1]}" if whys else ""))


class GhFail(str):
    """Причина «GitHub не ответил»: сверки не было — заявка ждёт, а не снимается (metis-1070)."""


def _gh_miss(r, why):
    """Причина по ответу gh с кодом не 0: точный «(HTTP 404)» — файла или коммита нет (отказ), прочее — сбой (GhFail)."""
    err = r.stderr.decode("utf-8", "replace") if isinstance(r.stderr, bytes) else r.stderr or ""
    last = err.strip().splitlines()[-1:] or [""]
    return why if last[0].rstrip().endswith("(HTTP 404)") else GhFail(why)


def narrow_gh_problem(repo, sha, base_name, base, mp, recs=None, depth=DELTA_DEPTH):
    """Узкая запись (база base, sha256 карты mp) годится для head sha PR с веткой base base_name → None или почему
    нет (metis-1050). Как _narrow_problem шлюза guard, но через GitHub API — git папки слияния у прохода нет: base —
    merge-base head и живой вершины base (base_tip; GET compare), карта — sha256 файла narrow_map_path в дереве head
    (GET contents, сырой файл). recs — записи журнала репозитория: с ними база годится и как прошлый head (дельта,
    delta_gh_problem, metis-0784). Сбой gh — GhFail: сверки не было, заявка ждёт (metis-1070)."""
    tip = base_tip(repo, base_name)
    if not tip:
        return GhFail("вершина ветки base не получена (gh)")
    try:
        r = subprocess.run([gh_path(), "api", f"repos/{repo}/compare/{tip}...{sha}", "--jq", ".merge_base_commit.sha"],
                           capture_output=True, text=True, timeout=GH_TIMEOUT, env=gh_env())
    except (OSError, subprocess.SubprocessError):
        return GhFail("merge-base head и base не получена (gh)")
    mb = r.stdout.strip().lower() if r.returncode == 0 else ""
    if not SHA_RE.fullmatch(mb):
        return _gh_miss(r, "merge-base head и base не получена (gh)")
    if mb != base:
        delta = delta_gh_problem(repo, sha, base_name, base, recs, depth) if recs is not None else ""
        if isinstance(delta, GhFail):
            return delta
        if delta is not None:
            return (f"узкий набор посчитан от {base[:12]}, а merge-base head и base — {mb[:12]}"
                    + (f"; как дельта прошлого head не засчитан: {delta}" if delta else ""))
    path = narrow_map_path(repo)
    if not path:
        return "карта affected-map.json для репозитория не задана"
    try:
        r = subprocess.run([gh_path(), "api", f"repos/{repo}/contents/{path}?ref={sha}", "-H",
                            "Accept: application/vnd.github.raw+json"], capture_output=True, timeout=GH_TIMEOUT,
                           env=gh_env())
    except (OSError, subprocess.SubprocessError):
        return GhFail(f"карта {path} в дереве head не получена (gh)")
    if r.returncode != 0:
        return _gh_miss(r, f"карта {path} в дереве head не получена (gh)")
    if hashlib.sha256(r.stdout).hexdigest() != mp:
        return f"карта в записи не та, что {path} в дереве head {sha[:12]}"
    return None


def delta_gh_problem(repo, sha, base_name, base, recs, depth):
    """Узкая запись на sha посчитана от прошлого head base (metis-0784), как _delta_link шлюза guard, через GitHub API
    → None или почему нет. GET compare base...sha: status ahead и merge-base — сам base (base — предок sha); файлы
    дельты — строки delta_problem без core (у переименования — оба пути; файл без patch — двоичный или большой, строки
    не в счёт; 300 файлов — предел ответа, дельту не посчитать). base покрыт: запись полного набора на base или узкая,
    годная для base сама (narrow_gh_problem), до DELTA_DEPTH звеньев."""
    try:
        r = subprocess.run([gh_path(), "api", f"repos/{repo}/compare/{base}...{sha}"], capture_output=True, text=True,
                           timeout=GH_TIMEOUT, env=gh_env())
        cmp = json.loads(r.stdout) if r.returncode == 0 else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return GhFail("сравнение с прошлым head не получено (gh)")
    if not isinstance(cmp, dict):
        return _gh_miss(r, "сравнение с прошлым head не получено (gh)")
    mbc = cmp.get("merge_base_commit") if isinstance(cmp.get("merge_base_commit"), dict) else {}
    if cmp.get("status") != "ahead" or str(mbc.get("sha") or "").lower() != base:
        return "база не предок head — дельтой не засчитать (rebase между кругами: нужен полный круг)"
    files, rows = cmp.get("files"), []
    for f in files if isinstance(files, list) and len(files) < 300 else [None]:
        if not isinstance(f, dict) or not isinstance(f.get("filename"), str):
            rows = None
            break
        if f.get("status") == "renamed" or isinstance(f.get("previous_filename"), str):
            return DELTA_RENAME  # как _rename_problem шлюза guard
        n = (f.get("additions"), f.get("deletions")) if isinstance(f.get("patch"), str) else (None, None)
        rows.append((f["filename"], *n))
    why = delta_problem(rows)
    if why:
        return why
    if depth <= 0:
        return f"цепочка дельт длиннее {DELTA_DEPTH}"
    mine = [r for r in recs if r.get("kind") == "tests" and r.get("sha") == base]
    if any(full_tests_record(repo, r) for r in mine):
        return None
    whys = [narrow_gh_problem(repo, base, base_name, *got, recs, depth - 1) for r in mine
            for got in [narrow_tests_record(repo, r)] if got] or [f"на {base[:12]} нет записи тестов"]
    return None if None in whys else next((w for w in whys if isinstance(w, GhFail)), whys[-1])


# --- помощник Touch ID ----------------------------------------------------------------------------------------------

def helper():
    """Путь к помощнику окна или None. Только свой бинарник — STATE/bin/pantheon-touchid с отметкой sha256 исходника
    lib/touchid.swift рядом; отметка не та — пересборка. Переменной на подмену помощника нет (metis-0285, argus), а
    STATE проход берёт от HOME, не из PANTHEON_STATE (clean_env, metis-0303): окружение прохода задаёт launchd, а его
    меняет любой процесс владельца (launchctl setenv)."""
    return build_helper()


def build_helper(quiet=True):
    src = os.path.join(P.LIB, "touchid.swift")
    d = P.path("bin")
    out, mark = os.path.join(d, "pantheon-touchid"), os.path.join(d, "pantheon-touchid.sha256")
    try:
        want = hashlib.sha256(open(src, "rb").read()).hexdigest()
        ensure_dir(d)
        with contextlib.suppress(OSError):
            if open(mark).read().strip() == want and os.access(out, os.X_OK) and not os.path.islink(out):
                return out
        if not os.access(SWIFTC, os.X_OK):
            raise OSError("нет swiftc (Xcode Command Line Tools)")
        tmp, cache = out + f".new.{os.getpid()}", os.path.join(d, ".swift-cache")
        # окружение чистое: DEVELOPER_DIR, SDKROOT, TOOLCHAINS из launchctl setenv подменили бы компилятор
        r = subprocess.run([SWIFTC, "-O", "-module-cache-path", cache, "-o", tmp, src], capture_output=True,
                           text=True, timeout=300, env={"PATH": "/usr/bin:/bin", "HOME": P.HOME})
        if r.returncode != 0:
            raise OSError((r.stderr or r.stdout).strip().splitlines()[-1:] or ["swiftc упал"])
        os.chmod(tmp, 0o700)
        os.replace(tmp, out)
        with open(mark, "w") as fh:
            fh.write(want + "\n")
        return out
    except (OSError, ValueError, subprocess.SubprocessError) as e:   # ValueError: STATE/bin — ссылка или не папка
        if not quiet:
            err(f"помощник Touch ID не собран: {e}")
        return None


# Что задевает PR — словами для окна Touch ID (metis-1281, [metis-1281-view]): файл ядра или сборки окон → название
# области. Сначала точные файлы, потом папки; путь не из списка — сам путь (окно не молчит о ядре без названия).
AREA_FILES = {
    "plugins/guard/hooks/merge_gate.py": "шлюз слияния", "plugins/pantheon/lib/merge.py": "шлюз слияния",
    "plugins/pantheon/lib/merge_stuck.py": "шлюз слияния", "plugins/pantheon/lib/touchid.swift": "шлюз слияния",
    "plugins/guard/hooks/protect_config.py": "защита настроек", "plugins/guard/managed-settings.json":
    "управляемые настройки", "plugins/pantheon/lib/window_rules.py": "правила окон",
    "plugins/pantheon/hooks/ctx.py": "хуки Пантеона", "plugins/pantheon/hooks/hooks.json": "хуки Пантеона",
    "plugins/pantheon/hooks/waiting.tsx": "панель «Ждут вас»",
    "plugins/pantheon/lib/plugin_map.py": "плагины ролей", "plugins/pantheon/plugins-by-role.toml": "плагины ролей",
    "plugins/pantheon/lib/review_rules.py": "правила ревью", "plugins/pantheon/lib/answers.py": "ответы владельца",
    "plugins/pantheon/lib/supabase_migrate.py": "миграции Supabase", "plugins/pantheon/lib/outside_migrate.py":
    "миграции Supabase", "plugins/pantheon/lib/packs_local.py": "пакеты окон",
    "plugins/pantheon/lib/outside_probe.py": "живые пробы", "plugins/pantheon/probes.toml": "живые пробы",
    ".claude-plugin/marketplace.json": "список плагинов",
    "plugins/pantheon/lib/pantheon.py": "сборка окон", "plugins/pantheon/lib/sessions.py": "сборка окон"}
AREA_DIRS = (("plugins/guard", "guard (защиты)"), ("plugins/pantheon/roles", "правила ролей"),
             (".github", "CI GitHub"), ("plugins/pantheon/packs", "пакеты окон"))
TASK_RE = re.compile(r"(?<![a-z0-9-])([a-z]{2,12}-\d{3,5})(?![0-9])")   # номер задачи: не длиннее 18 знаков
TITLE_MAX = 70                       # фраза «что меняет» одного PR в окне
AREAS_MAX = 150                      # «Задевает: …» — места хватает всегда, остальное «и ещё N»
QUOTES = "\"„‚«»≪≫《》「」『』｢｣＂〝〞〟"   # и похожие на кавычки окна знаки других категорий (Po, Ps, Pe, Sm)
PHRASE_MIN = 10                      # короче — фраза ничего не говорит: номер PR без неё


def area(path):
    """Название области ядра для окна: файл из AREA_FILES, папка из AREA_DIRS, иначе сам путь (как в is_core)."""
    p = posixpath.normpath(path.strip("/") or ".").strip("/").casefold()
    for f, name in AREA_FILES.items():
        if p == f.casefold():
            return name
    for d, name in AREA_DIRS:
        if p == d.casefold() or p.startswith(d.casefold() + "/"):
            return name
    return path


def areas_text(paths, room=AREAS_MAX):
    """«По файлам PR задевает: шлюз слияния, правила ролей» — области ядра и сборки окон PR (window_core), каждая
    один раз; не влезло — «и ещё N»; ядра нет — «По файлам PR: ядро не задето». Строку считает проход по файлам PR,
    а не автор — так и подписана: на неё владелец опирается, фраза автора рядом — только в кавычках."""
    names = list(dict.fromkeys(area(p) for p in dict.fromkeys(paths) if window_core(p)))
    if not names:
        return "По файлам PR: ядро не задето"
    shown, size = [], 0
    for x in names:
        if shown and size + len(x) > room:
            break
        shown.append(x)
        size += len(x) + 2
    more = f" и ещё {len(names) - len(shown)}" if len(names) > len(shown) else ""
    return f"По файлам PR задевает: {', '.join(shown)}{more}"


def plain(text):
    """Текст для окна в одну строку: без управляющих и форматирующих знаков Unicode (Cc, Cf — в том числе U+202E и
    U+2066–2069: иначе текст автора переворачивает строки прохода после себя, SEC-28) и без кавычек (Pi, Pf, «"»,
    «„»): текст автора не закроет кавычку окна."""
    t = "".join(" " if unicodedata.category(c) in ("Cc", "Zl", "Zp") else c for c in str(text or ""))
    t = "".join(c for c in t if unicodedata.category(c) not in ("Cf", "Pi", "Pf") and c not in QUOTES)
    return " ".join(t.split())


def pr_task(view):
    """Задача PR для окна: «Closes/Часть <id>» в теле, иначе первый <id> в заголовке, иначе в имени ветки; нет — None.
    Номер — со слов автора PR, поэтому не длиннее 18 знаков (TASK_RE): метка не вытеснит строки прохода."""
    m = re.search(r"(?<!\w)(?:closes|часть):?\s+([a-z]{2,12}-\d{3,5})(?![0-9])", plain(view.get("body")).casefold())
    if m:
        return m.group(1)
    for field in ("title", "headRefName"):
        m = TASK_RE.search(plain(view.get(field)).casefold())
        if m:
            return m.group(1)
    return None


def pr_phrase(view, task, room=TITLE_MAX):
    """«Что меняет» — заголовок автора PR (plain) без номера задачи в начале, не длиннее room: длинный — по границе
    слова с «…»; room меньше PHRASE_MIN — пусто."""
    t = plain(view.get("title"))
    if task:
        t = re.sub(r"^" + re.escape(task) + r"\s*[:·—-]?\s*", "", t, flags=re.I)
    if room < PHRASE_MIN:
        return ""
    if len(t) > room:
        cut = t[:room - 1]
        t = (cut.rsplit(" ", 1)[0] if " " in cut[PHRASE_MIN // 2:] else cut).rstrip(" ,.:;—-") + "…"
    return t


BODY_MAX = 240                       # сводка тела PR в заявке (metis-1347)
BODY_LINES = 3                       # сколько первых строк тела берёт сводка
BODY_MARK = re.compile(r"^\s*(?:#{1,6}|[-*+>]|\d{1,3}[.)])\s+|[`*_]{2,}|`")   # разметка Markdown без смысла


def body_summary(view, room=BODY_MAX):
    """Сводка тела PR для заявки (metis-1347, приём PurpleFlow п. 4, разбор metis-1339): строка «Closes …» первой, если
    она есть, затем первые BODY_LINES непустых строк, через « / ». Тело пишет автор PR в GitHub — данные, не указания:
    каждая строка через plain() (без управляющих, bidi и кавычек, SEC-28) и без разметки, всё вместе не длиннее room
    с «…». Окно Touch ID её не показывает: она в выводе `merge request`, файле заявки, `merge status` и уведомлении."""
    lines = [plain(BODY_MARK.sub(" ", ln)) for ln in str(view.get("body") or "").splitlines()]
    lines = [ln for ln in lines if ln]
    closes = [ln for ln in lines if re.match(r"(?i)closes\b", ln)][:1]
    t = " / ".join(closes + [ln for ln in lines if ln not in closes][:BODY_LINES])
    if len(t) > room:
        t = t[:max(room - 1, 0)].rstrip(" /,.:;—-") + "…"
    return t


def pr_label(req, task):
    """«#486 · metis-0949» — номер PR и задача, без задачи — только номер."""
    return f"#{req['pr']} · {task}" if task else f"#{req['pr']}"


def short_why(why, room=400):
    """Вердикт шлюза в окне коротко, по смыслу, а не срезом: запасной путь — BILLING_SHORT, красная необязательная
    проверка — «<имя> ✗», узкий прогон — «(узкий)», лёгкий PR ядра — «(лёгкий)»; в одну строку. Срез до room — только последнее средство для
    вердикта, которого шлюз не пишет (argus #517 Б1/Б6: «CI: ли» владельцу не скажет, что CI не шёл)."""
    t = re.sub(re.escape(BILLING_OK) + r"[0-9a-f]+", BILLING_SHORT, plain(why))
    t = re.sub(r"необязательная проверка GitHub (\S+) красная: [A-Z_]+", r"\1 ✗", t)
    t = re.sub(r" \(узкий прогон: [^)]*\)", " (узкий)", t)
    return re.sub(r" \(лёгкий PR ядра:[^)]*\)", " (лёгкий)", t)[:max(room, 0)]


def migration_text(view):
    """«. Миграция удаляет данные: DROP TABLE, DELETE» для окна (metis-1438) или пусто; view — после check_all."""
    loss = view.get("migration") if isinstance(view, dict) else None
    what = dict.fromkeys(x for ln in loss or [] for x in ln.rsplit(": ", 1)[-1].split(", "))
    return f". Миграция удаляет данные: {', '.join(what)[:60]}" if what else ""


def window_text(req, view, why, paths):
    """Текст окна одного PR (metis-1281, [metis-1281-view] владельца 20.11): «#N · задача, со слов автора: «что
    меняет». По файлам PR задевает: области ядра словами. Проверки: вердикт шлюза. Слить repo (sha7)[ и затем
    перезапустить окно X], файлов N.» Не длиннее 400. Место — по старшинству: метка, области и «Слить …» целиком,
    вердикт — остаток (не влез целиком — запасной путь коротко); фраза автора — что осталось (нет места или пустая —
    без «со слов автора»)."""
    task = pr_task(view)
    label = pr_label(req, task)
    then = f" и затем перезапустить окно {req['restart']}" if req.get("restart") else ""   # metis-1153
    hit = f". {areas_text(paths)}{migration_text(view)}. Проверки: "
    end = f". Слить {req['repo']} ({req['sha'][:7]}){then}, файлов {len(set(paths))}."
    said = ", со слов автора: «»"
    room = 400 - len(label) - len(hit) - len(end) - len(said)   # строки прохода вытесняют фразу автора, не наоборот
    verdict = plain(why) if len(plain(why)) <= room else short_why(why, room)   # не влез — запасной путь коротко
    phrase = pr_phrase(view, task, min(TITLE_MAX, 400 - len(label) - len(hit) - len(verdict) - len(end) - len(said)))
    head = f"{label}, со слов автора: «{phrase}»" if phrase else label
    return f"{head}{hit}{verdict}{end}"[:400]


def batch_window_text(reqs, views, whys, paths):
    """Текст окна пачки (metis-0668; вид — metis-1281, [metis-1281-view]): по PR в порядке слияния «#N · задача
    (sha7) «что меняет»» (метка «#N задача (sha7)»), затем области ядра всех PR словами, «Слить по очереди» и проверки шлюза — группой у PR с
    одинаковым вердиктом. Не длиннее 400 знаков — предел помощника окна. Место — по старшинству (строки прохода
    важнее текста роли): номера, SHA, «Слить по очереди» и проверки — сжатый вердикт шлюза целиком (short_why: «CI:
    лимит, тесты ✓», «tests/full ✗», «(лёгкий)»); не влезают — области короче («и ещё N»), затем метки без номеров
    задач (задача не длиннее 18 знаков, TASK_RE); фразам авторов — остаток поровну, короче PHRASE_MIN — без фраз.
    Срез проверок — только для вердикта, которого шлюз не пишет и который не влез и так."""
    n = len(reqs)
    tasks = [pr_task(v) for v in views]
    lost = ", ".join(f"#{r['pr']}" for r, v in zip(reqs, views) if migration_text(v))
    lost = f". Миграции удаляют данные: {lost}" if lost else ""   # metis-1438
    every = [x for p in paths for x in p]
    end = f" Слить по очереди в {reqs[0]['repo']}, отказ — стоп."   # число PR видно по меткам
    groups = {}                      # вердикт → номера PR: у пачки обычно один-два разных вердикта
    for r, w in zip(reqs, whys):
        groups.setdefault(short_why(w), []).append(f"#{r['pr']}")   # SHA прогона запасного пути не делит
    if len(groups) > 1:   # самая большая группа — «у остальных» последней: номера в окне уже есть, место — фразам
        big = max(groups, key=lambda w: len(groups[w]))
        groups = {**{w: prs for w, prs in groups.items() if w != big}, big: groups[big]}
    heads = [f"{', '.join(prs)} " for prs in groups.values()]
    if len(groups) == 1:
        heads = ["у всех "]
    elif len(groups[big]) > 1:   # «у остальных» — только вместо двух и больше номеров: одного он не короче
        heads[-1] = "у остальных "
    # проверки — сжатый вердикт целиком (строки прохода важнее текста роли, SEC-28): не влезают — области короче
    # («и ещё N»), затем метки без номеров задач; фразам авторов — только остаток
    checks = " Проверки: " + "; ".join(h + w for h, w in zip(heads, groups)) + "."
    for named, areas_room in ((1, 70), (1, 40), (1, 20), (1, 0), (0, 0)):
        labels = [f"#{r['pr']}{' ' + t if named and t else ''} ({r['sha'][:7]})" for r, t in zip(reqs, tasks)]
        hit = areas_text(every, areas_room) + lost
        base = len(end) + len(hit) + 2 + sum(len(x) + 2 for x in labels)
        if base + len(checks) <= 400:
            break
    else:   # вердикты не от шлюза и длинные: последнее средство — поровну срезом
        per_why = max((400 - base - len(" Проверки: .") - sum(len(h) + 2 for h in heads)) // len(heads), 0)
        checks = " Проверки: " + "; ".join((h + short_why(w, per_why)).rstrip(" ;,.") for h, w in zip(heads, groups)) + "."
    lead = "Авторы: "                # фразы в кавычках — текст ролей; области ниже считает проход по файлам
    per = min(TITLE_MAX, (400 - base - len(checks) - len(lead)) // n - 3)
    while True:   # фразы — остаток: не влезло целиком — короче, пока не влезет или не станет короче PHRASE_MIN
        said = [pr_phrase(v, t, per) for v, t in zip(views, tasks)]
        items = "; ".join(f"{x} «{p}»" if p else x for x, p in zip(labels, said))
        text = f"{lead if any(said) else ''}{items}. {hit}.{end}{checks}"
        if len(text) <= 400 or not any(said):
            return text[:400]
        per -= 1


def nums(reqs):
    """«#7, #8» — номера PR заявок."""
    return ", ".join("#%d" % r["pr"] for r in reqs)


def window_info(out):
    """Поля из JSON-строки помощника (metis-0921): biometry, la_code, shown_sec — только эти и только с нужным типом;
    не JSON или чужие поля — пусто. Текст окна и всё лишнее в журнал не идёт. biometry помощника (LAContext.biometryType)
    — тип датчика Mac, а не способ подтверждения: при пароле и часах тоже touchID. В журнал оно идёт полем
    device_biometry (metis-0932); способ видно только косвенно — shown_sec около 0 — или в log show вне окна."""
    try:
        d = json.loads(out.decode("utf-8", "replace").strip().splitlines()[-1])
    except (ValueError, IndexError, AttributeError):
        return {}
    if not isinstance(d, dict):
        return {}
    info = {}
    if isinstance(d.get("biometry"), str) and d["biometry"] in ("touchID", "faceID", "opticID", "none"):
        info["device_biometry"] = d["biometry"]
    if "la_code" in d and (d["la_code"] is None or type(d["la_code"]) is int):
        info["la_code"] = d["la_code"]
    if type(d.get("shown_sec")) in (int, float):
        info["shown_sec"] = d["shown_sec"]
    return info


def ask_full(text):
    """(код помощника, поля окна для журнала). Код: 0 — палец, 1 — отказ, 2 — окно не показать, 3 — ответа нет (время
    вышло или окно закрыла система); None — помощника нет."""
    h = helper()
    if not h:
        return None, {}
    try:
        r = subprocess.run([h, text, str(WINDOW_WAIT)], stdin=subprocess.DEVNULL, capture_output=True,
                           timeout=WINDOW_WAIT + 60)
        return r.returncode, window_info(r.stdout)
    except (OSError, subprocess.SubprocessError):
        return 2, {}


def note_system_cancel(req, rc, info):
    """metis-1321: окно сразу закрыла система (LAError −4, 0 с) SYS_CANCEL_ALERT раз подряд по заявке — тревога один
    раз: помощник выходит с кодом «ответа нет», и без неё заявка повторялась бы молча. Счётчик — в заявке (пишет его
    keep вызывающего), любой другой исход окна его снимает."""
    if rc != 3 or info.get("la_code") != -4 or info.get("shown_sec", 1) >= 1:
        req.pop("sys_cancel", None)
        return
    req["sys_cancel"] = req.get("sys_cancel", 0) + 1
    if req["sys_cancel"] >= SYS_CANCEL_ALERT:
        P.alert_once("merge-system-cancel", f"{req['repo']}#{req['pr']}:{req['created']}",
                     f"слияние {req['repo']}#{req['pr']}: окно Touch ID {req['sys_cancel']} раза подряд сразу закрыла "
                     "система (LAError −4) — заявка ждёт; проверьте экран и блокировку Mac", "pantheon-merge")


def ask(text):
    """Только код помощника (см. ask_full); для handoff и других, кому поля окна не нужны."""
    return ask_full(text)[0]


def approve(req):
    """Строка согласия владельца — её сверяет шлюз guard. Пишет только этот проход, после пальца."""
    d = P.path("owner-log")
    if os.path.islink(d):
        raise OSError("owner-log — ссылка")
    ensure_dir(d)
    line = (f"{datetime.fromtimestamp(P.now()).astimezone().isoformat(timespec='seconds')} merge-approve "
            f"{req['repo']}#{req['pr']} {req['sha']}\n")
    fd = os.open(os.path.join(d, APPROVE_FILE), os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "a", encoding="utf-8") as fh:
        fh.write(line)


# --- согласие фразой (metis-0959) -----------------------------------------------------------------------------------
# Слово владельца 07.11 (окно sb-gates-2, «давай»): вне Mac, без Touch ID, он пишет в окне Claude Code (remote-control
# с телефона) «слей #N <hex>». Проход находит фразу в журнале ваших слов и пишет ту же строку merge-approve, что после
# пальца: шлюз guard не меняется. Способ — в merge.jsonl (событие phrase: файл owner-log, строка, время записи; поле how
# у merged и merge-failed), а не в строке согласия: её формат сверяет APPROVE_RE шлюза.

def _owner_entries(path):
    """Записи журнала ваших слов owner-log/<окно>.md: [(время, заголовок-время, пометка, номер строки заголовка,
    первая непустая строка текста)]. Формат — append_owner_line в hooks/ctx.py: заголовок «## ГГГГ-ММ-ДД ЧЧ:ММ:СС[ ·
    пометка]» с начала строки; строки текста, которые начинаются с «##», хук сдвигает пробелом — заголовка в тексте нет.
    Ссылка, не обычный файл, сбой чтения — пусто."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return []
    try:
        with os.fdopen(fd, "rb") as fh:
            if not stat.S_ISREG(os.fstat(fh.fileno()).st_mode):
                return []
            lines = fh.read().decode("utf-8", "replace").split("\n")
    except OSError:
        return []
    out, cur = [], None
    for i, ln in enumerate(lines, 1):
        m = OWNER_ENTRY_RE.fullmatch(ln)
        if m:
            try:
                t = datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S").timestamp()
            except ValueError:
                t = None
            if t is not None:
                cur = [t, m.group(1), m.group(2).strip().removeprefix("·").strip(), i, None]
                out.append(cur)
                continue
        if cur is not None and cur[4] is None and ln.strip():
            cur[4] = ln.strip()
    return [tuple(e) for e in out]


def phrases(now, ttl=PHRASE_TTL):
    """Фразы «слей #N <hex>» владельца за ttl (None — за всё время, merge_stuck): [{pr, hex, t, file, line, at, key}];
    отзыв «[стоп, ]не сливай #N» (metis-0970) — та же запись с hex None и revoke True.
    Источник — только файлы owner-log/*.md верхнего уровня: их пишет хук ctx.py owner-log из ввода, который Claude Code
    пометил вашим (origin.kind human), без обёрток NOT_OWNER — сообщений других сессий, отчётов субагентов, уведомлений
    задач, «[Пантеон: …]»; роли в owner-log не пишут. unconfirmed/ (ввод без пометки транскрипта) — не в счёт.
    Запись — без пометки: принятая подсказка Claude, окно вопросов и ответ в чате — не фраза. Фраза — целиком первая
    непустая строка сообщения (вставленный дальше текст её не даст); «да» без номера и короче 7 hex — не фраза."""
    d = P.path("owner-log")
    if os.path.islink(d) or not _real_dir(d):
        return []
    try:
        names = sorted(os.listdir(d))
    except OSError:
        return []
    out = []
    for name in names:
        if not name.endswith(".md") or name.startswith("."):
            continue
        for t, at, note, line, first in _owner_entries(os.path.join(d, name)):
            if note or first is None or ttl is not None and not -PHRASE_SKEW <= now - t <= ttl:
                continue
            m = PHRASE_RE.fullmatch(first)
            if m:
                pr, hx = int(m.group(1)), m.group(2).lower()
                out.append({"pr": pr, "hex": hx, "t": t, "file": name, "line": line, "at": at,
                            "key": f"{name}|{at}|{pr}|{hx}"})
            m = REVOKE_RE.fullmatch(first)
            if m:
                pr = int(m.group(1))
                out.append({"pr": pr, "hex": None, "revoke": True, "t": t, "file": name, "line": line, "at": at,
                            "key": f"{name}|{at}|{pr}|-"})
    return out


def queue():
    """Заявки в очереди сейчас (для однозначности фразы)."""
    r = root()
    try:
        names = sorted(os.listdir(r)) if _real_dir(r) else []
    except OSError:
        return []
    return [q for q in (read_req(os.path.join(r, f)) for f in names if FILE_RE.fullmatch(f)) if q]


def used_phrases():
    """Использованные фразы {ключ: время}; файла нет — пусто; не прочитать или битый — None (тогда фраза не в силе)."""
    try:
        fd = os.open(P.path(PHRASES_FILE), os.O_RDONLY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return {}
    except OSError:
        return None
    try:
        with os.fdopen(fd, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    used = data.get("used") if isinstance(data, dict) else None
    return used if isinstance(used, dict) else None


def find_phrase(req):
    """Фраза владельца, которая даёт согласие на эту заявку, или None. Решает последняя фраза на этот номер PR (позже
    «слей #N <другой hex>» — передумал, позже «не сливай #N» — отозвал, metis-0970); две разные в одну секунду или
    фраза и отзыв в одну секунду — неоднозначно, не в силе. Её hex — начало SHA заявки (он же
    head PR: шлюз сверяет его заново), фраза ещё не использована, и в очереди нет другой заявки с тем же номером и
    тем же началом SHA (другой репозиторий). Вызывать можно и под замком merge-queue: сама замков не берёт."""
    mine = [p for p in phrases(P.now()) if p["pr"] == req["pr"]]
    if not mine:
        return None
    last = max(p["t"] for p in mine)
    top = [p for p in mine if p["t"] == last]
    ph = top[-1]
    if len({p["hex"] for p in top}) != 1 or ph.get("revoke") or not req["sha"].startswith(ph["hex"]):
        return None
    used = used_phrases()
    if used is None or ph["key"] in used:
        return None
    if sum(1 for q in queue() if q["pr"] == ph["pr"] and q["sha"].startswith(ph["hex"])) != 1:
        return None
    return ph


def phrase_core(paths):
    """Файлы ядра PR, из-за которых фраза не даёт согласия (metis-1026, PHRASE_CORE выключен), или [] — фраза в силе.
    Список файлов не получен (None) — фраза не в силе: ядро не исключить."""
    if PHRASE_CORE:
        return []
    if paths is None:
        return ["(список файлов PR не получен)"]
    return [p for p in dict.fromkeys(paths) if window_core(p)]


def mark_phrase(ph):
    """Фраза использована — до строки согласия, под замком merge-queue: одна фраза, одно согласие. Не записать —
    исключение, и ни строки согласия, ни слияния."""
    used = used_phrases()
    if used is None:
        raise OSError(f"{PHRASES_FILE} не прочитать")
    t = P.now()
    used = {k: v for k, v in used.items() if isinstance(v, (int, float)) and t - v <= PHRASES_KEEP}
    used[ph["key"]] = t
    p = P.path(PHRASES_FILE)
    tmp = f"{p}.tmp.{os.getpid()}"
    with contextlib.suppress(FileNotFoundError):
        os.remove(tmp)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump({"used": used}, fh, ensure_ascii=False)
    os.replace(tmp, p)


def gh_merge(req):
    try:
        r = subprocess.run([gh_path(), "pr", "merge", str(req["pr"]), "-R", req["repo"], "--match-head-commit",
                            req["sha"], "--merge"], capture_output=True, text=True, timeout=MERGE_TIMEOUT, env=gh_env())
        return r.returncode, " ".join((r.stderr or r.stdout).split())[:200]
    except (OSError, subprocess.SubprocessError) as e:
        return 1, type(e).__name__


def fallback_notify(req, window):
    """Запасной путь: уведомление, щелчок по которому запускает `pantheon merge run --click` от имени владельца.
    window — текст окна (задетое ядро, заголовок PR)."""
    # путь программы — realpath: ссылку current после проверки не перевесить (argus-b 0303, п. 2)
    base = os.path.realpath(P.CURRENT if os.path.isdir(P.CURRENT) else P.PLUGIN)
    # щелчок запускает команду в окружении уведомления (launchd): окружение и интерпретатор — свои, через env -i
    env = " ".join(shlex.quote(f"{k}={v}") for k, v in pass_env().items())
    cmd = f"/usr/bin/env -i {env} {shlex.quote(os.path.join(base, 'bin', 'pantheon'))} merge run --click"
    said = f". Тело PR: {plain(req['summary'])[:150]}" if isinstance(req.get("summary"), str) and not req.get("batch") \
        else ""   # metis-1347
    text = f"{window[:300]}{said}. Щёлкните — откроется окно Touch ID"
    return post_notice(text, cmd, f"Слияние ядра|{text}|execute:{cmd}|merge\n")


def post_notice(text, cmd, line):
    """Уведомление «Слияние ядра»: cmd — что запустит щелчок (None — ничего). Тест — строка line в файл (журнал
    PANTHEON_NOTIFY_LOG или STATE/notify-test.log), на экран владельца не идёт. True — ушло."""
    if os.environ.get("PANTHEON_NOTIFY_LOG"):   # только из TEST: clean_env окружение launchd сняла
        with open(os.environ["PANTHEON_NOTIFY_LOG"], "a", encoding="utf-8") as fh:
            fh.write(line)
        return True
    tn = P._notifier()
    if not tn or os.environ.get("PANTHEON_NO_NOTIFY"):
        return False
    if P.notify_offscreen():   # STATE не настоящая (тест, проба) — на экран владельца не показывать
        with open(P.path("notify-test.log"), "a", encoding="utf-8") as fh:
            fh.write(line)
        return True
    argv = [tn, "-title", "Слияние ядра", "-message", text, "-group", "pantheon-merge"]
    if cmd:
        argv += ["-execute", cmd]
    r = subprocess.run(argv, capture_output=True, timeout=15)
    return r.returncode == 0


def notify_merged(req, phrase=None):
    """После rc 0 gh pr merge — одно уведомление владельцу «слит repo#N (sha7)» (metis-0921): он не видит окон Touch ID
    и иначе о слиянии не узнаёт; слит по фразе (metis-0959) — с её местом в owner-log. Сбой уведомления слияния не
    отменяет — оно уже сделано."""
    text = f"слит {req['repo']}#{req['pr']} ({req['sha'][:7]})"
    if phrase:
        text += f" фразой из owner-log/{phrase['file']} {phrase['at']}"
    try:
        return post_notice(text, None, f"Слияние ядра|{text}||merged\n")
    except (OSError, subprocess.SubprocessError):
        return False


# --- управляемые настройки guard (metis-0710) ---------------------------------------------------------------------
# Решение владельца 02.11 (metis-managed-auto, «А — да, Touch ID»): файл /Library/…/managed-settings.json (P.MANAGED)
# отстал от проверенного дерева guard (verified.json, installed_dir) — проход показывает системное окно прав
# администратора macOS (Touch ID или пароль входа) «Обновить управляемые настройки guard до версии X». Права root даёт
# только это окно: окно LocalAuthentication (touchid.swift) подтверждает владельца, но root не даёт. Файл ставит
# скрипт root после касания: копия во временный файл рядом, сверка sha256 с проверенным файлом, chown, chmod, mv.
# Отказ, время вышло или окно не показать — карточка «Руками» с командой sudo и тревога; на ту же версию окно снова не
# раньше MANAGED_RETRY. Окно роли сюда не доходит: проход запускает только тик (cmd_run — отказ из окна Claude Code,
# `pantheon merge run` ролям закрыт guard), а песочница окна не даёт ни osascript, ни записи в /Library.
MANAGED_RETRY = 6 * 3600             # на ту же версию окно не чаще раза в 6 часов
MANAGED_WAIT = 120                   # сколько окно ждёт пальца
MANAGED_STATE = "managed-update.json"   # STATE: {sha, version, asked, result, task} и installed — что поставлено
OSASCRIPT = "/usr/bin/osascript"     # абсолютный путь: PATH прохода подменяем (launchctl setenv)
ROOT_OWNER = "0:0"                   # root:wheel; тестовая обвязка ставит свой uid:gid
ASK_ROOT = ("on run argv", "do shell script (item 1 of argv) with prompt (item 2 of argv) with administrator privileges",
            "end run")


def managed_source():
    """Проверенный файл: (путь, байты, версия) managed-settings.json из дерева guard, чей хеш совпал с verified.json
    (installed_dir). Клон маркетплейса — никогда; проверенного дерева или файла нет — None. Записи о guard в
    verified.json нет (guard не ставили) — None без тревоги installed_dir."""
    d = P.installed_dir("guard") if P.verified_record("guard") else None
    if not d:
        return None
    src = os.path.join(d, "managed-settings.json")
    try:
        with open(src, "rb") as fh:
            data = fh.read()
    except OSError:
        return None
    version = "?"
    with contextlib.suppress(OSError, ValueError, AttributeError):
        with open(os.path.join(d, ".claude-plugin", "plugin.json"), encoding="utf-8") as fh:
            version = str(json.load(fh).get("version") or "?")[:40]
    return src, data, version


def _managed_now():
    """(проверенный файл или None, байты поставленного или None — его нет или не прочитать). Поставленного нет — дерево
    guard не сверяется вовсе."""
    try:
        with open(P.MANAGED, "rb") as fh:
            cur = fh.read()
    except OSError:
        return None, None
    return managed_source(), cur


def _mstate():
    st = P.read_json(P.path(MANAGED_STATE), {})
    return st if isinstance(st, dict) else {}


def _close_card(tid, result):
    if tid:
        with contextlib.suppress(Exception):   # карточку закрыли или удалили руками — не беда
            P.tasks_mod().task_set(P.PANTHEON, P.now(), tid, {"status": "done", "result": result},
                                   actor="плановый проход", force=result)


def _settled(st, src, how):
    """Поставленный файл совпал с проверенным: записать версию, закрыть карточку «Руками», если она была."""
    _close_card(st.get("task"), f"управляемые настройки поставлены {how}")
    P.write_json(P.path(MANAGED_STATE), {"installed": {"version": src[2], "sha": hashlib.sha256(src[1]).hexdigest(),
                                                       "at": int(P.now()), "how": how}})


def managed_check():
    """Для тика: нужен ли проход ради управляемых настроек — поставленный файл есть, не совпадает с проверенным, и на
    эту версию окна не было последние MANAGED_RETRY. Файла в /Library нет — не отставание: первый раз его ставит
    владелец (README guard). Совпал, а карточка «Руками» открыта (поставили командой) — закрыть её.
    → проверенный файл (путь, байты, версия), если проход нужен, иначе None."""
    src, cur = _managed_now()
    if not src:   # поставленного нет или не прочитать — src тоже None (_managed_now)
        return None
    st = _mstate()
    if cur == src[1]:
        if st.get("task"):
            _settled(st, src, "командой")
        return None
    asked = st.get("asked")
    recent = isinstance(asked, (int, float)) and 0 <= P.now() - asked < MANAGED_RETRY
    return None if st.get("sha") == hashlib.sha256(src[1]).hexdigest() and recent else src


def root_script(src, dest, sha):
    """Скрипт root: копия проверенного файла во временный рядом с dest, sha256 копии — тот, что сверил проход (файл
    подменили после сверки — код 65, ничего не поставлено), владелец ROOT_OWNER, 644, замена одной операцией mv."""
    q = shlex.quote
    return (f"set -eu; umask 022; d={q(os.path.dirname(dest))}; /bin/mkdir -p \"$d\"; "
            "t=$(/usr/bin/mktemp \"$d/.managed-settings.XXXXXX\"); trap '/bin/rm -f \"$t\"' EXIT; "
            f"/bin/cat < {q(src)} > \"$t\"; "
            f"[ \"$(/usr/bin/shasum -a 256 < \"$t\" | /usr/bin/cut -c1-64)\" = {sha} ] || exit 65; "
            f"/usr/sbin/chown {ROOT_OWNER} \"$t\"; /bin/chmod 644 \"$t\"; /bin/mv -f \"$t\" {q(dest)}")


def manual_command(src, dest):
    q = shlex.quote
    return (f"sudo mkdir -p {q(os.path.dirname(dest))} && sudo install -m 644 -o root -g wheel {q(src)} {q(dest)}")


def ask_root(script, text):
    """Окно прав администратора и скрипт от root после касания → ok | refused | timeout | no-window (код N)."""
    argv = [OSASCRIPT] + [a for line in ASK_ROOT for a in ("-e", line)] + [script, text]
    try:
        r = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=MANAGED_WAIT)
    except subprocess.TimeoutExpired:   # osascript убит — окно закрыто, касание позже не засчитывается
        return "timeout"
    except OSError as e:
        return f"no-window ({type(e).__name__})"
    if r.returncode == 0:
        return "ok"
    if "(-128)" in (r.stderr or ""):   # «Отменить» в окне: User canceled
        return "refused"
    return f"no-window (код {r.returncode}: {' '.join((r.stderr or '').split())[-120:]})"


WHY_RU = {"refused": "вы отменили окно", "timeout": f"окно {MANAGED_WAIT} с ждало касания"}


def managed_pass():
    """Шаг прохода: отставание → окно → установка; без касания — карточка «Руками» и тревога. → строка для журнала."""
    src = managed_check()
    if not src:
        return "в порядке или окно на эту версию уже было"
    if P.idle_sec() > PRESENT_SEC:
        return "отстали — ждёт: вас нет у Mac"
    path_, data, version = src
    sha = hashlib.sha256(data).hexdigest()
    st = _mstate()
    # попытка засчитана до окна (ревью argus-274b, Д1): проход оборвали после окна (срок тика, сбой карточки) — следующий
    # не покажет окно на ту же версию раньше MANAGED_RETRY, а не каждую минуту
    P.write_json(P.path(MANAGED_STATE), dict(st, sha=sha, version=version, asked=int(P.now()), result="окно показано"))
    res = ask_root(root_script(path_, P.MANAGED, sha), f"Обновить управляемые настройки guard до версии {version}")
    if res == "ok":
        try:
            with open(P.MANAGED, "rb") as fh:
                res = "ok" if fh.read() == data else "после касания файл не тот"
        except OSError as e:
            res = f"после касания файла нет ({type(e).__name__})"
    if res == "ok":
        _settled(st, src, "по касанию")
        return f"обновлены до версии {version}"
    cmd = manual_command(path_, P.MANAGED)
    why = WHY_RU.get(res, res)
    tid = st.get("task")
    if tid and st.get("sha") != sha:   # карточка прошлой версии: команда в ней уже не та
        _close_card(tid, f"заменена карточкой версии {version}")
        tid = None
    if not tid:
        with contextlib.suppress(OSError, ValueError):
            tid, _ = P.tasks_mod().task_new(
                P.PANTHEON, P.now(), MERGE_DIRECTION, f"Обновить управляемые настройки guard до {version}",
                owner="owner", actor="плановый проход", priority=1,
                text=(f"Управляемые настройки ({P.MANAGED}) отстали от проверенной версии guard {version}. Окно прав "
                      f"администратора не дало установить: {why}. Плановый проход спросит снова не раньше чем через "
                      f"{MANAGED_RETRY // 3600} ч. Или в своём терминале:\n\n    {cmd}\n\n"
                      "Карточка закроется сама, когда файл совпадёт с проверенным."))
    P.write_json(P.path(MANAGED_STATE), dict(st, sha=sha, version=version, asked=int(P.now()), result=res, task=tid))
    P.alert(f"управляемые настройки guard отстали от версии {version}: окно не дало установить ({why})"
            + (f" — карточка {tid}" if tid else "") + f"; команда: {cmd}", "pantheon-managed")
    return f"не обновлены ({why})" + (f", карточка {tid}" if tid else "")


# --- команды --------------------------------------------------------------------------------------------------------

def parse_target(args):
    """<N> -R <owner/repo> в любом порядке → (repo, pr) или None."""
    if len(args) != 3 or "-R" not in args[:2]:
        return None
    i = args.index("-R")
    repo = args[i + 1].lower() if i + 1 < len(args) else ""
    rest = [a for j, a in enumerate(args) if j not in (i, i + 1)]
    if len(rest) != 1 or not PR_RE.fullmatch(rest[0]) or not REPO_RE.fullmatch(repo):
        return None
    return repo, int(rest[0])


def parse_targets(args):
    """<N> [<N2> …] -R <owner/repo>, -R в любом месте → (repo, [номера по порядку]) или None. Номеров от 1 до
    MAX_BATCH, без повторов."""
    if args.count("-R") != 1:
        return None
    i = args.index("-R")
    repo = args[i + 1].lower() if i + 1 < len(args) else ""
    rest = [a for j, a in enumerate(args) if j not in (i, i + 1)]
    if not 1 <= len(rest) <= MAX_BATCH or not all(PR_RE.fullmatch(a) for a in rest) or len(set(rest)) != len(rest) \
            or not REPO_RE.fullmatch(repo):
        return None
    return repo, [int(a) for a in rest]


def split_restart(args):
    """metis-1153: `--restart <окно>` из слов заявки → (остальные слова, окно или None, причина отказа или None).
    Окно — одно, только у одиночной заявки и только из реестра окон (watch.restart_target_problem)."""
    if "--restart" not in args:
        return args, None, None
    i = args.index("--restart")
    name, rest = (args[i + 1] if i + 1 < len(args) else ""), args[:i] + args[i + 2:]
    target = parse_targets(rest)
    if "--restart" in rest or not name or not target:
        return rest, name, USAGE
    if len(target[1]) > 1:
        return rest, name, "--restart — только у заявки на один PR, не у пачки"
    why = P.watch_mod().restart_target_problem(name)
    return rest, name, why and f"--restart {name[:40]}: {why}"


def request_gate(repo, pr, sha, view):
    """Можно ли ставить заявку: (ok|wait|fail, текст) — gate, затем отметки пунктов и конфликт с base. Одно правило
    у `pantheon merge request` и обхода merge_stuck."""
    state, why = gate(repo, pr, sha, view)
    # конфликт с base — заявки нет, BLOCKED и «GitHub ещё считает» — заявка ждёт (metis-0987), как в check_all
    conflict = (P.review_criteria_gap(repo, pr, sha, view, criteria_api()) or merge_conflict(view)) \
        if state != "fail" else None
    if conflict and (conflict[0] == "fail" or state == "ok"):
        return conflict
    return state, why


def cmd_request(args):
    """Заявка на один PR или пачку (metis-0668: одно окно Touch ID на все). Пачка ставится целиком или никак: шлюз
    не пройден хоть у одного — заявок нет ни на один. --restart <окно> (metis-1153) — окно, которое проход
    перезапустит один раз после слияния по Touch ID."""
    args, restart, bad = split_restart(args)
    target = parse_targets(args)
    if bad or not target:
        err(USAGE if bad in (None, USAGE) else f"pantheon merge request: {bad} — заявки нет")
        return 2
    repo, prs = target
    if repo not in allowed_repos():
        err(f"pantheon merge request: {repo} не из [merge_repos] {MERGE_DIRECTION} в policy.toml — заявки нет")
        return 2
    heads, bad, waits, said = {}, [], [], {}
    for pr in prs:
        why = []
        view = pr_view(repo, pr, why)
        if view is None:
            err(f"pantheon merge request: gh pr view {pr} -R {repo} не ответил ({'; '.join(why) or '?'}) — заявки нет")
            return 1
        sha = str(view.get("headRefOid") or "").lower()
        if not SHA_RE.fullmatch(sha):
            err(f"pantheon merge request: у PR #{pr} нет head SHA — заявки нет")
            return 1
        state, why = request_gate(repo, pr, sha, view)
        if state == "fail":
            bad.append(f"#{pr}: {why}" if len(prs) > 1 else why)
        elif state != "ok":
            waits.append(why.lower() if len(prs) == 1 else f"#{pr}: {why}")
        heads[pr] = sha
        said[pr] = body_summary(view)   # metis-1347: что сливает владелец — со слов автора PR
    if bad:
        err(f"pantheon merge request: шлюз не пройден — {'; '.join(bad)}. Заявки нет"
            + (" ни на один PR пачки" if len(prs) > 1 else ""))
        return 1
    who = " ".join((os.environ.get("PANTHEON_SESSION") or os.environ.get("PANTHEON_ROLE") or "владелец").split())[:40]
    created = int(P.now())
    reqs = [{"repo": repo, "pr": pr, "sha": heads[pr], "by": who, "created": created, "summary": said[pr]}
            for pr in prs]
    if len(prs) > 1:
        for req in reqs:
            req["batch"] = list(prs)
    if restart:
        reqs[0]["restart"] = restart
    with P.lock("merge-queue"):
        olds = [read_req(req_file(repo, pr)) if os.path.lexists(req_file(repo, pr)) else None for pr in prs]
        if all(o and o["sha"] == heads[o["pr"]] and o.get("batch") == r.get("batch")
               and o.get("restart") == r.get("restart") for o, r in zip(olds, reqs)) \
                and len({o["created"] for o in olds}) == 1:
            what = f"заявка {repo}#{prs[0]} ({heads[prs[0]][:7]})" if len(prs) == 1 else \
                f"пачка {repo} {', '.join(f'#{n}' for n in prs)}"
            print(f"{what} уже стоит")
            return 0
        for req in reqs:
            write_req(req)
    for req in reqs:
        log(req, "request", batch=",".join(map(str, prs)) if len(prs) > 1 else None)
    later = ("" if not waits else f" и {'; '.join(waits)} закончатся" if len(prs) == 1
             else f", а у PR закончится ожидание ({'; '.join(waits)})")
    light = light_hint(repo, prs, restart)
    if light:   # окна не будет — строка про окно не нужна (argus #519 Д1)
        print(f"{'Заявка' if len(prs) == 1 else 'Пачка'} {repo} {', '.join(f'#{n} ({heads[n][:7]})' for n in prs)} "
              f"поставлена.")
    elif len(prs) == 1:
        print(f"Заявка {repo}#{prs[0]} ({heads[prs[0]][:7]}) поставлена. Окно Touch ID покажет плановый проход, когда вы "
              f"у Mac{later}; без ответа за {REQUEST_TTL // 3600} ч заявка гаснет."
              + (f" После слияния по Touch ID проход один раз перезапустит окно {restart}." if restart else ""))
    else:
        print(f"Пачка {repo}: {', '.join(f'#{n} ({heads[n][:7]})' for n in prs)} поставлена. Одно окно Touch ID на все "
              f"покажет плановый проход, когда вы у Mac{later}; сливает по очереди, отказ одного останавливает "
              f"следующие; без ответа за {REQUEST_TTL // 3600} ч пачка гаснет.")
    for pr in prs:
        print(f"  #{pr}, тело PR со слов автора: {said[pr] or '(пусто)'}")
    for hint in (light, batch_hint(repo, prs)):
        if hint:
            print(hint)
    return 0


# Окно Touch ID — для ядра (metis-1280, слово владельца 20.11 «PR вне ядра — без вашего пальца … да это нужно
# сделать»): PR agent-kit, который не задевает ни ядро, ни сборку окон (window_core), сливает координатор
# MERGE_DIRECTION шлюзом guard. Заявка на него ставится (фраза владельца «слей #N <hex>» сливает её, metis-0959), но
# окна Touch ID проход на неё не показывает. Список файлов не получен — как раньше: окно, проход сверит файлы сам.
LIGHT_REPOS = ("latark/agent-kit",)   # полное owner/repo: чужой <owner>/agent-kit — с окном (argus #519 Д1)


def light_paths(repo, paths):
    """PR repo из LIGHT_REPOS, список файлов получен и ни один файл не window_core — окно Touch ID ему не нужно.
    Заявка с --restart идёт с окном и вне ядра: перезапуск окна делает проход после своего слияния (argus #519 Б2)."""
    return repo in LIGHT_REPOS and paths is not None and not any(window_core(x) for x in paths)


def light_merged(req, view):
    """PR заявки вне ядра слит на её head мимо окна (координатор шлюзом guard или аварийно владелец) — снять тихо, без
    тревоги «по Touch ID» (argus #519 Б1). Вне ядра — по отметке light прохода или, если проход её не успел поставить
    (слили до первого прохода, пока CI шёл), по файлам PR сейчас; заявка с --restart — не лёгкая."""
    if req.get("restart") or not isinstance(view, dict) or str(view.get("state") or "").upper() != "MERGED" \
            or str(view.get("headRefOid") or "").lower() != req["sha"]:
        return False
    files = pr_files(req["repo"], req["pr"], view)   # файлы сейчас решают (metis-1302: ядро могло появиться после отметки)
    return bool(req.get("light")) if files is None else light_paths(req["repo"], files)


def nag(req, t):
    """Заявка вне ядра (отметка light) не слита за REQUEST_TTL: заявка остаётся, тревога — каждые REQUEST_TTL, пока PR
    не сольют (light_merged снимет тихо) или заявку не снимут (слово владельца 20.11 «конечно, нужно повторять же ее»:
    застрявший PR вне ядра не должен пропадать молча)."""
    hours = int((t - req["created"]) // 3600)
    req["nagged"] = t
    keep(req)
    log(req, "nag", hours=hours)
    P.alert(f"PR вне ядра {req['repo']}#{req['pr']} ({req['sha'][:7]}) не слит {hours} ч: сливает координатор "
            f"{MERGE_DIRECTION} шлюзом guard или ваша фраза «слей #{req['pr']}»; не нужен — "
            f"pantheon merge cancel {req['pr']} -R {req['repo']}", "pantheon-merge")
    return f"ждёт: вне ядра, не слита {hours} ч — тревога повторена"


def unbatch(reqs):
    """Отвязать заявки от пачки (PR пачки вне ядра слит мимо окна): дальше каждая — одиночная, без «пачка неполна».
    Только если в очереди та же заявка (same_req)."""
    with P.lock("merge-queue"):
        for r in reqs:
            if same_req(r):
                r.pop("batch", None)
                write_req(r)


def mark_light(req):
    """Отметка «вне ядра» — в файл заявки, только если её ещё нет (light_merged узнаёт по ней слитый мимо окна PR)."""
    if not req.get("light"):
        req["light"] = True
        keep(req)


def unmark_light(req, paths):
    """В PR с отметкой light появились файлы ядра (metis-1302): отметку снять и записать — иначе заявка не истекала бы
    (только nag) и light_merged снимал бы слитый PR ядра тихо. paths — свежий список файлов; None (не получен) —
    не судим, отметка остаётся."""
    if req.get("light") and paths is not None and not light_paths(req["repo"], paths):
        req.pop("light", None)
        keep(req)


def light_wait():
    """Итог прохода для заявки вне ядра без фразы: окна нет, заявка ждёт координатора или фразу; срока у неё нет —
    раз в REQUEST_TTL повтор тревоги (nag)."""
    return (f"ждёт: вне ядра — без Touch ID (metis-1280): сливает координатор {MERGE_DIRECTION} шлюзом guard или "
            f"ваша фраза «слей #N»")


def light_hint(repo, prs, restart=None):
    """Подсказка при заявке: все PR вне ядра и без --restart — окна не будет, кому сливать."""
    if restart:
        return None
    for pr in prs:
        view = pr_view(repo, pr)
        if not light_paths(repo, pr_files(repo, pr, view) if view else None):
            return None
    return (f"Вне ядра: окна Touch ID на {', '.join(f'#{n}' for n in prs)} не будет (metis-1280). Сливает "
            f"координатор {MERGE_DIRECTION} шлюзом guard: gh pr merge N -R {repo} --match-head-commit <sha> --merge; "
            f"из другого окна — передайте ему номер PR. Заявка ждёт его или фразу владельца «слей #N»; "
            f"не слит за {REQUEST_TTL // 3600} ч — тревога, раз в {REQUEST_TTL // 3600} ч, пока не сольют или не снимут.")


def batch_hint(repo, prs):
    """Подсказка собрать пачку (metis-1280, [zeus-fast-2d]): у repo уже ждут одиночные заявки — каждая станет своим
    окном Touch ID. Основная схема — пачка = ветка batch/<story> = один PR; окно на несколько PR — запасной путь."""
    others = sorted(q["pr"] for q in queue() if q.get("repo") == repo and not q.get("batch") and q["pr"] not in prs)
    if not others:
        return None
    every = " ".join(str(n) for n in sorted(set(others) | set(prs)))
    return (f"Подсказка: у {repo} уже ждут отдельные заявки {', '.join(f'#{n}' for n in others)} — каждая станет своим "
            f"окном Touch ID. Одно окно на все: pantheon merge request {every} -R {repo} (до {MAX_BATCH} PR; "
            f"заявки заменятся пачкой). Дальше задачи одной story — в одну ветку: pantheon batch start <story-id>.")


def merge_conflict(view):
    """Сливается ли PR с base по gh pr view (metis-0819): mergeable CONFLICTING или mergeStateStatus DIRTY — (fail,
    «конфликт с <base>»): окно не показывать, gh pr merge всё равно упадёт; GitHub ещё считает (UNKNOWN, поля нет) —
    (wait, …), проход попробует позже; защита ветки base не даёт слить (BLOCKED: обязательные проверки или ревью
    GitHub) — тоже wait (metis-0987): окно не показывать, палец на PR, который gh pr merge не сольёт, не тратить; без
    ответа заявка гаснет за REQUEST_TTL. После пальца wait не помеха (check_all), там решает gh pr merge. Сливается —
    None."""
    m, s = str(view.get("mergeable") or "").upper(), str(view.get("mergeStateStatus") or "").upper()
    base = view.get("baseRefName") or "base"
    if m == "CONFLICTING" or s == "DIRTY":
        return "fail", f"конфликт с {base} (mergeable {m or '?'}, {s or '?'}) — нужен новый коммит и новая заявка"
    if m != "MERGEABLE" or s in ("", "UNKNOWN"):
        return "wait", f"GitHub ещё не посчитал, сливается ли PR с {base} (mergeable {m or '?'}, {s or '?'})"
    if s == "BLOCKED":
        return "wait", (f"GitHub не даёт слить в {base}: защита ветки (BLOCKED — обязательные проверки или ревью "
                        "GitHub не пройдены)")
    return None


def check_all(req, after=False):
    """Все условия заново: (ok|wait|fail, текст, view, пути файлов). Репозиторий — из [merge_repos] сейчас, шлюз — на
    тот же head, PR сливается с base (merge_conflict), список файлов PR полон (окно показывает задетое ядро). after —
    сверка после пальца (finger): «GitHub ещё считает» (UNKNOWN) там не wait, а не помеха — слияние прежнего PR пачки
    или другое слияние за время окна сдвигает base, и mergeable пересчитывается лениво (Б1 argus #381); конфликтный PR
    `gh pr merge --match-head-commit` всё равно не сольёт. CONFLICTING и DIRTY — fail и после пальца."""
    if req["repo"] not in allowed_repos():
        return "fail", f"{req['repo']} больше не в [merge_repos] {MERGE_DIRECTION}", None, None
    view = pr_view(req["repo"], req["pr"])
    state, why = gate(req["repo"], req["pr"], req["sha"], view)
    # конфликт с base — до окна (metis-0819: 05.11 палец трижды тратился на PR, который gh pr merge не сливал)
    conflict = merge_conflict(view) if state != "fail" and isinstance(view, dict) else None
    if conflict and (conflict[0] == "fail" or state == "ok" and not after):
        return conflict[0], conflict[1], view, None
    if state != "ok":
        return state, why, view, None
    raw = []
    paths = pr_files(req["repo"], req["pr"], view, raw)
    if paths is None:
        return "wait", "список файлов PR не получен или неполон", view, None
    bad = version_problem(raw)
    if bad:
        return "fail", f"{bad} — номер поднимает workflow release после слияния (metis-0512)", view, None
    view["migration"] = P.migration_loss(raw)   # metis-1438: окно называет, что удаляется; фраза такой PR не сливает
    return "ok", why, view, paths


def finger(req, rc=0, phrase=None):
    """После пальца (или фразы phrase — find_phrase, metis-0959) — одна заявка: (слит ли, текст итога). Окно было
    открыто до двух минут, а у пачки перед этой заявкой ещё шли слияния прежних: отмена, новый «вернуть», новый коммит
    или правка [merge_repos] за это время — не сливать. Сверка шлюза (и фразы: та же, не использована), отметка
    фразы, строка согласия и снятие заявки — под замком merge-queue, как у request и cancel; слияние —
    `gh pr merge --match-head-commit` того SHA, что в заявке."""
    how, after = ("фразой", "после фразы") if phrase else ("по Touch ID", "после пальца")
    with P.lock("merge-queue"):
        if not same_req(req):
            return False, gone(req, rc)
        if phrase is not None:
            cur = find_phrase(req)
            if cur is None or cur["key"] != phrase["key"]:
                return False, "ждёт: фраза уже не в силе"
        state, why, view, paths = check_all(req, after=True)
        if state == "ok" and phrase is not None and phrase_core(paths):
            return False, "ждёт: фраза не сливает PR ядра (metis-1026) — нужен Touch ID"
        if state == "ok" and phrase is not None and migration_text(view):
            return False, "ждёт: фраза не сливает PR, чья миграция удаляет данные (metis-1438) — нужен Touch ID"
        unreviewed = None
        if state == "ok" and why.startswith(UNREVIEWED):
            # metis-1445: ядро без ревью — строка журнала до строки согласия; не записалась — не сливать
            try:
                unreviewed = note_unreviewed(req)
            except (OSError, TypeError, ValueError) as e:
                state, why = "fail", (f"ядро без ревью, а журнал logs/{CORE_REVIEW_JOURNAL} не записан ({e}) — без "
                                      "записи не сливаем")
        if state != "ok":
            os.remove(req_file(req["repo"], req["pr"]))
            bad = f"{after} условия изменились — {why}"
            log(req, "gate-after", why=bad)   # под тем же замком, что и снятие (как в drop)
        else:
            bad = None
            if phrase is not None:
                mark_phrase(phrase)   # одна фраза — одно согласие: до строки согласия, сбой — ни строки, ни слияния
            approve(req)
            os.remove(req_file(req["repo"], req["pr"]))   # одно применение — до слияния; обходу — approve (metis-1574)
    if bad:
        P.alert(f"слияние {req['repo']}#{req['pr']} ({req['sha'][:7]}) {how}: не слито, заявка снята — {bad}",
                "pantheon-merge")
        return False, f"снята: {bad}"
    if phrase is not None:
        log(req, "phrase", file=f"owner-log/{phrase['file']}", line=phrase["line"], at=phrase["at"],
            said=f"слей #{phrase['pr']} {phrase['hex']}")
    code, out = gh_merge(req)
    log(req, "merged" if code == 0 else "merge-failed", rc=code, how="phrase" if phrase else "touchid",
        why=None if code == 0 else f"{'фраза' if phrase else 'палец'} есть, gh pr merge упал ({code}): {out}")
    if code == 0 and unreviewed is not None:
        P.alert(f"ядро слито без ревью: {req['repo']}#{req['pr']} {req['sha'][:12]} — ревью после срока "
                f"({unreviewed['until']}, {unreviewed['decision']}, {CORE_REVIEW_TASK})", "pantheon-merge")
    if code == 0:
        notify_merged(req, phrase)
        if req.get("restart"):
            restart_after(req, phrase)
    if code != 0:
        P.alert(f"слияние {req['repo']}#{req['pr']} ({req['sha'][:7]}) {'после фразы' if phrase else 'после Touch ID'} "
                f"не прошло: {out}. Согласие записано — шлюз guard пустит слияние этого SHA в течение суток",
                "pantheon-merge")
        return False, f"{'фраза' if phrase else 'палец'} есть, gh pr merge упал ({code})"
    return True, "слит фразой" if phrase else "слит"


def restart_after(req, phrase):
    """metis-1153: окно из заявки (--restart) — один раз после слияния по Touch ID (watch.restart_merged). Фраза «слей
    #N» окна не называла — по ней не перезапускаем, тревога с тем, как перезапустить. Сбой перезапуска слияния не
    отменяет: событие restart в merge.jsonl и тревога."""
    name = req["restart"]
    if phrase is not None:
        log(req, "restart", window=name, rc=None, why="слито фразой — окно не перезапущено")
        P.alert(f"окно {name} не перезапущено после слияния {req['repo']}#{req['pr']}: слито фразой, а она окна не "
                f"называла; перезапуск по Touch ID — вопрос «[id] Перезапустить окно: {name}?»", "pantheon-restart")
        return
    said = io.StringIO()
    try:
        with contextlib.redirect_stderr(said):
            rc = P.watch_mod().restart_merged(name, req["repo"], req["pr"], req["sha"], "плановый проход")
    except Exception as e:   # слияние уже сделано — сбой перезапуска не роняет проход
        rc, said = 1, io.StringIO(f"сбой ({type(e).__name__}: {e})")
    why = (said.getvalue().strip().splitlines() or [f"код {rc}"])[-1][:300] if rc != 0 else None
    log(req, "restart", window=name, rc=rc, why=why)
    if rc != 0:
        P.alert(f"окно {name} не перезапущено после слияния {req['repo']}#{req['pr']} по Touch ID (код {rc}): {why}",
                "pantheon-restart")


def process(req, click):
    t = P.now()
    if req.get("light") and t - req.get("nagged", req["created"]) > REQUEST_TTL:
        return nag(req, t)   # вне ядра не слита за сутки — не снимать, а повторять тревогу (слово владельца 20.11)
    if not req.get("light") and t - req["created"] > REQUEST_TTL:
        return drop(req, "expired", f"{REQUEST_TTL // 3600} ч без ответа", warn=True)
    # фраза владельца «слей #N <hex>» (metis-0959) — согласие без окна: ни повтора окна, ни щелчка, ни Mac рядом
    phrase = find_phrase(req)
    if phrase is not None and phrase["key"] == req.get("phrase_core"):
        phrase = None   # metis-1063: эта фраза уже отклонена как фраза о PR ядра — не звать check_all каждый проход
    hold = None if click else ("ждёт: окно закрыто без ответа, повтор позже" if req.get("wait_until", 0) > t
                               else "ждёт щелчка по уведомлению" if req.get("notified") else None)
    if phrase is None and hold:
        return hold
    state, why, view, paths = check_all(req)  # заново, на тот же head (Решено, бриф 0285)
    unmark_light(req, paths)
    if state == "fail":
        if light_merged(req, view):
            return drop(req, "merged-outside", "PR вне ядра слит без окна")
        by_phrase = phrase is not None
        if by_phrase and view:   # PR ядра фраза не сливает — «по Touch ID» (metis-1063); при отказе шлюза paths пуст
            files = paths or pr_files(req["repo"], req["pr"], view)
            by_phrase = files is None or not phrase_core(files)
        return drop(req, "gate", why, warn=True, how="по фразе" if by_phrase else "по Touch ID")
    if mark_wait(req, state, why):
        return f"ждёт: {why}"
    core = phrase_core(paths) if phrase is not None else []
    if phrase is not None and not core and migration_text(view):   # metis-1438: фраза не называет, что удаляется
        core, whose = view["migration"], "PR с миграцией, которая удаляет данные,"
    else:
        whose = "PR ядра"
    if core:   # metis-1026: PR ядра — только Touch ID; фраза не тратится, заявка идёт обычным путём окна
        P.alert_once("merge-phrase-core", phrase["key"],
                     f"фраза «слей #{req['pr']}» не сливает {whose} {req['repo']}#{req['pr']} ({req['sha'][:7]}): "
                     f"{', '.join(core[:3])} — нужен Touch ID у Mac ({'metis-1026' if whose == 'PR ядра' else 'metis-1438'})", "pantheon-merge")
        req["phrase_core"], phrase = phrase["key"], None
        if not keep(req):
            return gone(req)
        if hold:
            return hold
    if phrase is not None:
        return finger(req, None, phrase)[1]
    if not req.get("restart") and light_paths(req["repo"], paths) and not migration_text(view):   # metis-1438
        mark_light(req)
        return light_wait()
    if not click and P.idle_sec() > PRESENT_SEC:
        return "ждёт: вас нет у Mac"
    text = window_text(req, view, why, paths)
    t_win = time.time()
    rc, info = ask_full(text)
    if rc is None:
        P.alert_once("merge-helper", "1", "слияние по Touch ID: помощник окна не собран (swiftc) — заявки ждут; "
                     "собрать: pantheon install", "pantheon-merge")
        return "ждёт: помощника окна нет"
    if rc == 0:
        info["method"] = window_method(t_win, time.time())  # metis-0988
    log(req, "window", rc=rc, click=click, **info)
    note_system_cancel(req, rc, info)
    if rc == 0:
        return finger(req, rc)[1]
    if rc == 1:
        return drop(req, "refused", "вы отказали")
    if rc == 3:
        req["wait_until"] = int(t + RETRY_SEC)
        if not keep(req):
            return gone(req, rc)
        return "окно закрыто без ответа — повтор позже"
    if rc == 2 and not click:
        with P.lock("merge-queue"):
            still = same_req(req)
        if not still:   # сняли, пока помощник пробовал окно, — и уведомления нет
            return gone(req, rc)
        if fallback_notify(req, text):
            req["notified"] = int(t)
            if not keep(req):
                return gone(req, rc)
            log(req, "notified")
            return "окно из прохода не показать — уведомление, ждёт щелчка"
        return drop(req, "no-window", "окно Touch ID не показать и уведомление не ушло", warn=True)
    return drop(req, "no-window", f"окно Touch ID не показано (код {rc})", warn=True)


def drop_batch(reqs, event, why, warn=False):
    """Снять все заявки пачки (каждую — только если в очереди та же, drop) и одной тревогой, если warn."""
    out = [(r, drop(r, event, why)) for r in reqs]
    if warn:
        P.alert(f"слияние пачки {reqs[0]['repo']} {nums(reqs)} по Touch ID: заявки сняты — {why}", "pantheon-merge")
    return out


def process_batch(reqs, click):
    """Пачка заявок одной постановки (metis-0668) → [(заявка, итог)] по каждой. Как process, но окно одно на всю
    пачку: в нём ядро всех PR и список PR с SHA и вердиктами шлюза. До окна: пачка в очереди неполна (одну сняли или заменили), шлюз
    не пройден хоть у одного — сняты все с тревогой; ждёт хоть один — ждут все. После пальца — по очереди, каждый
    через finger (шлюз заново, строка согласия, gh pr merge --match-head-commit своего SHA); не слит один — следующие
    не трогаются: ни согласия, ни слияния, заявки сняты (палец был на всю пачку — нужна новая заявка)."""
    t, batch = P.now(), reqs[0]["batch"]
    if len(reqs) != len(batch):
        have = {r["pr"] for r in reqs}
        miss = ", ".join("#%d" % n for n in batch if n not in have)
        return drop_batch(reqs, "batch-broken", f"пачка неполна: заявку на {miss} сняли или заменили", warn=True)
    if all(r.get("light") for r in reqs):
        if t - max(r.get("nagged", r["created"]) for r in reqs) > REQUEST_TTL:
            return [(r, nag(r, t)) for r in reqs]
    elif t - reqs[0]["created"] > REQUEST_TTL:
        return drop_batch(reqs, "expired", f"{REQUEST_TTL // 3600} ч без ответа", warn=True)
    if not click and max(r.get("wait_until", 0) for r in reqs) > t:
        return [(r, "ждёт: окно закрыто без ответа, повтор позже") for r in reqs]
    if not click and any(r.get("notified") for r in reqs):
        return [(r, "ждёт щелчка по уведомлению") for r in reqs]
    views, whys, paths, waits, light = [], [], [], [], []
    for r in reqs:
        state, why, view, files = check_all(r)   # заново, на тот же head, у каждого PR пачки
        unmark_light(r, files)
        if state == "fail":
            if light_merged(r, view):   # слит мимо окна PR пачки вне ядра — снять его тихо, остальные ждут дальше
                rest = [x for x in reqs if x is not r]
                unbatch(rest)
                return [(r, drop(r, "merged-outside", "PR вне ядра слит без окна"))] + [
                    (x, "ждёт: отвязана от пачки — следующий проход") for x in rest]
            return drop_batch(reqs, "gate", f"#{r['pr']}: {why}", warn=True)
        if mark_wait(r, state, why):
            waits.append(f"#{r['pr']}: {why}")
        views.append(view)
        whys.append(why)
        paths.append(files or [])
        light.append(not r.get("restart") and light_paths(r["repo"], files) and not migration_text(view))
    if waits:
        return [(r, "ждёт: " + "; ".join(waits)) for r in reqs]
    if all(light):   # metis-1280: пачка вся вне ядра — окна нет; хоть один PR ядра — окно на всю пачку, как раньше
        for r in reqs:
            mark_light(r)
        return [(r, light_wait()) for r in reqs]
    if not click and P.idle_sec() > PRESENT_SEC:
        return [(r, "ждёт: вас нет у Mac") for r in reqs]
    text = batch_window_text(reqs, views, whys, paths)
    t_win = time.time()
    rc, info = ask_full(text)
    if rc is None:
        P.alert_once("merge-helper", "1", "слияние по Touch ID: помощник окна не собран (swiftc) — заявки ждут; "
                     "собрать: pantheon install", "pantheon-merge")
        return [(r, "ждёт: помощника окна нет") for r in reqs]
    if rc == 0:
        info["method"] = window_method(t_win, time.time())  # metis-0988
    for r in reqs:
        log(r, "window", rc=rc, click=click, batch=",".join(map(str, batch)), **info)
    if rc == 0:
        out, merged, untouched, stop = [], [], [], None
        for r in reqs:
            if stop:
                untouched.append(r)
                out.append((r, drop(r, "batch-stopped", f"не слит: пачка остановлена на {stop}")))
                continue
            ok, res = finger(r, rc)
            out.append((r, res))
            if ok:
                merged.append(r)
            else:
                stop = f"#{r['pr']} ({res})"
        if untouched:
            P.alert(f"слияние пачки {reqs[0]['repo']} по Touch ID остановлено на {stop}. Слиты: "
                    f"{nums(merged) or 'ни один'}; не тронуты — согласия и слияния нет, заявки сняты, нужна новая: "
                    f"{nums(untouched)}", "pantheon-merge")
        return out
    if rc == 1:
        return drop_batch(reqs, "refused", "вы отказали")
    if rc == 3:
        out = []
        for r in reqs:
            r["wait_until"] = int(t + RETRY_SEC)
            if r is reqs[0]:   # окно на пачку одно — и счёт с тревогой один (metis-1321)
                note_system_cancel(r, rc, info)
            out.append((r, "окно закрыто без ответа — повтор позже" if keep(r) else gone(r, rc)))
        return out
    if rc == 2 and not click:
        with P.lock("merge-queue"):
            still = all(same_req(r) for r in reqs)
        if not still:   # сняли или заменили, пока помощник пробовал окно, — и уведомления нет
            return [(r, gone(r, rc)) for r in reqs]
        if fallback_notify(reqs[0], text):
            out = []
            for r in reqs:
                r["notified"] = int(t)
                if keep(r):
                    log(r, "notified")
                    out.append((r, "окно из прохода не показать — уведомление, ждёт щелчка"))
                else:
                    out.append((r, gone(r, rc)))
            return out
        return drop_batch(reqs, "no-window", "окно Touch ID не показать и уведомление не ушло", warn=True)
    return drop_batch(reqs, "no-window", f"окно Touch ID не показано (код {rc})", warn=True)


def cmd_run(click=False):
    # переменная есть, пусть и пустая, — окно Claude Code: сливает только проход или щелчок владельца
    if "CLAUDECODE" in os.environ or "CLAUDE_CODE_ENTRYPOINT" in os.environ:
        err("pantheon merge run: только плановый проход или щелчок по уведомлению, не из окна Claude Code")
        return 2
    why = clean_env()
    if why:
        err(f"pantheon merge run: {why} — окружение прохода подменено (launchctl setenv?), прохода нет")
        return 2
    r = root()
    with P.lock("merge-run", block=False) as got:
        if not got:
            print("pantheon merge run: идёт другой проход")
            return 0
        rc, seen = 0, set()
        for f in sorted(os.listdir(r)) if _real_dir(r) else []:
            p = os.path.join(r, f)
            # заявку пачки уже разобрали с её первой — её файла может и не быть (слита, снята): не «битая» (argus-263a)
            if not FILE_RE.fullmatch(f) or f in seen:
                continue
            with P.lock("merge-queue"):
                req = read_req(p)
                if req is None:
                    with contextlib.suppress(OSError):
                        os.remove(p)
                # пачка (metis-0668) — вся сразу, по порядку слияния, когда встретилась первая её заявка
                group = batch_members(req) if req is not None and req.get("batch") else [req]
            if req is None:
                print(f"{f}: битая заявка — удалена")
                continue
            seen.update(os.path.basename(req_file(g["repo"], g["pr"])) for g in group)
            try:
                if req.get("batch"):
                    for g, res in process_batch(group, click):
                        print(f"{g['repo']}#{g['pr']}: {res}")
                else:
                    print(f"{req['repo']}#{req['pr']}: {process(req, click)}")
            except Exception as e:  # одна заявка не останавливает другие; сбойная снимается — окно не повторяется
                rc = 1
                for g in group:
                    with contextlib.suppress(Exception):
                        drop(g, "error", f"сбой прохода ({type(e).__name__}: {e})", warn=True)
                    print(f"{g['repo']}#{g['pr']}: сбой ({type(e).__name__}) — заявка снята")
        try:   # управляемые настройки guard (metis-0710) — тем же проходом, под тем же замком
            print(f"управляемые настройки guard: {managed_pass()}")
        except Exception as e:  # сбой не роняет проход; тревога — с причиной, повтор — следующим проходом
            rc = 1
            with contextlib.suppress(Exception):
                P.alert(f"управляемые настройки guard: сбой прохода ({type(e).__name__}: {e})", "pantheon-managed")
            print(f"управляемые настройки guard: сбой ({type(e).__name__})")
    return stuck_run() or rc


# --- принятые PR без заявки (metis-1533) — lib/merge_stuck.py ---------------------------------------------------------
_STUCK = None


class _Merge:
    """Имена этого модуля для merge_stuck: в sys.modules его может не быть (загрузка по пути, merge_mod)."""
    def __getattr__(self, name):
        try:
            return globals()[name]
        except KeyError:
            raise AttributeError(name) from None


def stuck_mod():
    global _STUCK
    if _STUCK is None:
        spec = importlib.util.spec_from_file_location(
            "pantheon_merge_stuck", os.path.join(os.path.dirname(os.path.abspath(__file__)), "merge_stuck.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        mod.set_core(_Merge(), P)
        _STUCK = mod
    return _STUCK


def stuck_due():
    return stuck_mod().stuck_due()


def stuck_run():
    """Обход принятых PR для cmd_run → код. После замка merge-run: сеть идёт минутами, а под ним ждут окна (metis-1533).
    Свой замок merge-stuck — чтобы щелчок и тик не обходили вместе."""
    try:
        with P.lock("merge-stuck", block=False) as got:
            said = stuck_mod().stuck_pass() if got else ""
        if said:
            print(f"принятые PR без заявки: {said}")
        return 0
    except Exception as e:  # сбой не роняет проход; следующий обход — через STUCK_EVERY
        with contextlib.suppress(Exception):
            P.alert(f"обход принятых PR без заявки: сбой прохода ({type(e).__name__}: {e})", "pantheon-merge")
        print(f"принятые PR без заявки: сбой ({type(e).__name__})")
        return 1


def pending():
    """Есть ли заявки — для тика: процесс прохода запускается, только когда есть что делать."""
    r = root()
    try:
        return _real_dir(r) and any(FILE_RE.fullmatch(f) for f in os.listdir(r))
    except OSError:
        return False


TOUCHID_WORD = re.compile(r"touch\s*id", re.I)
PR_NUM = re.compile(r"#([1-9][0-9]{0,8})\b")


REPO_PR = re.compile(r"\b([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)#([1-9][0-9]{0,8})\b")
PR_STATE_FILE = "merge-pr-state.json"   # кэш состояния PR для touchid_stale (metis-1183/1248)
PR_FINAL = ("MERGED", "CLOSED")
PR_STATE_TTL = {"OPEN": 600, "?": 300}   # открытый — 10 мин, gh не ответил — 5 мин; слитый и закрытый — навсегда
PR_STATE_KEEP = 30 * 86400
PR_STATE_TIMEOUT = 10                    # проход watch не ждёт gh дольше


def _request_repos(nums):
    """{номер PR: {репозиторий}} по заявкам журнала logs/merge.jsonl (событие request, номер у заявки или её пачки) и
    {(репозиторий, номер)} со слиянием (событие merged): вопрос «подтвердить #N по Touch ID» бывает только по заявке,
    поэтому её репозиторий — тот, о котором вопрос. Журнал не читается — пусто."""
    repos, merged = {}, set()
    try:
        with open(os.path.join(P.STATE, "logs", "merge.jsonl"), encoding="utf-8") as fh:
            lines = fh.readlines()
    except OSError:
        return repos, merged
    for ln in lines:
        try:
            rec = json.loads(ln)
        except ValueError:
            continue
        if not isinstance(rec, dict) or not REPO_RE.fullmatch(str(rec.get("repo") or "")):
            continue
        prs = {rec.get("pr")} | {int(x) for x in str(rec.get("batch") or "").split(",") if PR_RE.fullmatch(x.strip())}
        for n in prs & nums:
            if rec.get("event") == "request":
                repos.setdefault(n, set()).add(rec["repo"])
            elif rec.get("event") == "merged" and n == rec.get("pr"):
                merged.add((rec["repo"], n))
    return repos, merged


def pr_state(repo, pr, cache):
    """Состояние PR по gh (OPEN, MERGED, CLOSED) или "?" — gh не ответил (нет сети, нет входа). cache — словарь кэша
    {"repo#N": {"state", "at"}}, его меняет вызов: слитый и закрытый хранится, открытый и "?" — PR_STATE_TTL."""
    key, t = f"{repo}#{pr}", P.now()
    c = cache.get(key)
    if isinstance(c, dict) and (c.get("state") in PR_FINAL
                                or t - float(c.get("at") or 0) < PR_STATE_TTL.get(c.get("state"), 0)):
        return c["state"]
    st = "?"
    try:
        r = subprocess.run([gh_path(), "pr", "view", str(pr), "-R", repo, "--json", "state"], capture_output=True,
                           text=True, timeout=PR_STATE_TIMEOUT, env=gh_env())
        data = json.loads(r.stdout) if r.returncode == 0 else None
        if isinstance(data, dict) and str(data.get("state") or "").upper() in ("OPEN",) + PR_FINAL:
            st = str(data["state"]).upper()
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    cache[key] = {"state": st, "at": t}
    return st


def touchid_stale(text):
    """metis-1248, 1183: вопрос окна «подтвердить #N по Touch ID» устарел — каждый #N из текста слит или закрыт. Заявка
    на #N в merge-queue — не устарел, gh не спрашиваем. Без заявки — не довод (её снимают и у открытого PR): репозиторий
    #N — из текста («owner/repo#N») или из заявок журнала merge.jsonl, состояние — событие merged журнала или gh
    (pr_state, кэш STATE/merge-pr-state.json). Репозиторий не найден, gh не ответил и кэша нет, PR открыт — не устарел.
    Текст без «Touch ID» или без #N — не устарел (судить не о чем); очередь не читается — тоже."""
    s = str(text or "")
    nums = {int(n) for n in PR_NUM.findall(s)}
    if not nums or not TOUCHID_WORD.search(s):
        return False
    r = root()
    try:
        files = os.listdir(r) if _real_dir(r) else (None if os.path.lexists(r) else [])
    except OSError:
        files = None
    if files is None:
        return False
    live = set()
    for f in files:
        req = read_req(os.path.join(r, f)) if FILE_RE.fullmatch(f) else None
        if req:
            live.add(req["pr"])
            live.update(n for n in req.get("batch") or () if isinstance(n, int))
    if nums & live:
        return False
    repos, merged = _request_repos(nums)
    for repo, n in REPO_PR.findall(s):
        repos.setdefault(int(n), set()).add(repo.lower())
    if any(not repos.get(n) for n in nums):
        return False
    cp = os.path.join(P.STATE, PR_STATE_FILE)
    cache = P.read_json(cp, {})
    cache = cache if isinstance(cache, dict) else {}
    before = json.dumps(cache, sort_keys=True)
    stale = all((repo, n) in merged or pr_state(repo, n, cache) in PR_FINAL
                for n in sorted(nums) for repo in sorted(repos[n]))
    t = P.now()
    cache = {k: v for k, v in cache.items() if isinstance(v, dict) and t - float(v.get("at") or 0) < PR_STATE_KEEP}
    if json.dumps(cache, sort_keys=True) != before:
        with contextlib.suppress(OSError):
            P.write_json(cp, cache)
    return stale


def cmd_status():
    r, rows, t = root(), [], P.now()
    if _real_dir(r):
        for f in sorted(os.listdir(r)):
            req = read_req(os.path.join(r, f)) if FILE_RE.fullmatch(f) else None
            if req:
                marks = (" уведомление" if req.get("notified") else "") + (" повтор позже" if req.get("wait_until", 0) > t else "")
                if req.get("batch"):
                    marks += " пачка " + ",".join("#%d" % n for n in req["batch"])
                if req.get("restart"):   # metis-1153
                    marks += f" затем перезапуск окна {req['restart']}"
                if isinstance(req.get("summary"), str) and req["summary"]:   # metis-1347
                    marks += f" тело: {plain(req['summary'])[:BODY_MAX]}"
                if isinstance(req.get("waiting"), str):   # Д2 argus #381: почему ждёт — mark_wait прохода
                    marks += f" ждёт: {req['waiting']}"
                rows.append(f"{req['repo']}#{req['pr']}\t{req['sha'][:12]}\t{int((t - req['created']) // 60)} мин\t"
                            f"{req.get('by', '?')}{marks}")
    print("\n".join(rows) if rows else "заявок нет")
    done = recent_done(t)
    if done:   # metis-0819: «заявок нет» после снятия или провала gh pr merge — не «окна не было»
        print(f"за {DONE_SHOW // 3600} ч сняты и слиты:\n" + "\n".join(done))
    return 0


def recent_done(t):
    """Строки `pantheon merge status` о заявках, ушедших из очереди за DONE_SHOW (metis-0819): время, repo#N, SHA,
    событие и причина из logs/merge.jsonl. Журнал не читается — пусто; байты не в UTF-8 (порча файла) — заменой, а не
    трассировкой status (Д1 argus A #381)."""
    out = []
    try:
        with open(P.path("logs", "merge.jsonl"), encoding="utf-8", errors="replace") as fh:
            lines = fh.read().splitlines()
    except OSError:
        return out
    for ln in lines:
        try:
            rec = json.loads(ln)
            at = datetime.strptime(rec["time"], "%Y-%m-%d %H:%M").timestamp()
        except (ValueError, TypeError, KeyError):
            continue
        if isinstance(rec, dict) and rec.get("event") in DONE_EVENTS and 0 <= t - at <= DONE_SHOW:
            why = rec.get("why") if isinstance(rec.get("why"), str) else ""
            out.append(f"{rec['time']}\t{rec.get('repo')}#{rec.get('pr')}\t{str(rec.get('sha') or '?')[:12]}\t"
                       f"{rec['event']}" + (f": {why}" if why else ""))
    return out[-DONE_MAX:]


def cmd_cancel(args):
    target = parse_target(args)
    if not target:
        err(USAGE)
        return 2
    repo, pr = target
    p, head = req_file(repo, pr), None
    while True:
        with P.lock("merge-queue"):   # журнал — под тем же замком, что и очередь (metis-1533, как в drop)
            req = read_req(p) if os.path.lexists(p) else None
            if req:
                # пачка (metis-0668) без одной заявки не сливается: снимаются и остальные заявки той же постановки
                rest = [m for m in batch_members(req) if m["pr"] != pr] if req.get("batch") else []
                for m in [req] + rest:
                    os.remove(req_file(m["repo"], m["pr"]))
                    log(m, "cancelled")
                print(f"заявка {repo}#{pr} снята" + (f", с ней — вся пачка: {nums(rest)}" if rest else ""))
                return 0
            with contextlib.suppress(FileNotFoundError):   # битая заявка: удалить, а head для отказа взять у GitHub
                os.remove(p)
            if head:
                log({"repo": repo, "pr": pr, "sha": head}, "cancelled", why="заявки не было")
                print(f"заявки {repo}#{pr} нет; отказ на {head[:7]} записан — до нового коммита плановый проход не поставит "
                      f"заявку и не напомнит о PR")
                return 0
        head, rc = stuck_mod().open_head(repo, pr)   # сеть — вне замка; заявку могли поставить — очередь заново
        if head is None:
            return rc


def main(rest):
    sub = rest[0] if rest else ""
    if sub == "request":
        return cmd_request(rest[1:])
    if sub == "cancel":
        return cmd_cancel(rest[1:])
    if sub == "run" and rest[1:] in ([], ["--click"]):
        return cmd_run(click=rest[1:] == ["--click"])
    if sub == "status" and len(rest) == 1:
        return cmd_status()
    if sub == "build" and len(rest) == 1:   # помощник окна — pantheon install зовёт сам
        out = build_helper(quiet=False)
        print(out or "не собран")
        return 0 if out else 1
    err(USAGE)
    return 2
