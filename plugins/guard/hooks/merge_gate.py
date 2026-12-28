"""Запор слияния guard (P1-4, Д2, Д3, guard 0.5.4) — часть ядра защит: ядро — весь plugins/guard/**, общие роли
plugins/pantheon/roles/**, CI .github/** и правила окон plugins/pantheon/lib/window_rules.py, casefold; файлы из
pulls/N/files с previous_filename. PR, задевающий ядро, агенты не сливают: он ждёт слияния владельцем (Д3).
PR защит, который правит version в plugins/*/.claude-plugin/plugin.json или трогает .claude-plugin/releases.json, не
проходит совсем (metis-0512, _version_problem): номер поднимает workflow release на main после слияния.

Модуль без своего состояния: общие помощники guard_rules.py (load_policy, privileged, private_conf, _inside, _norm, _key,
STATE_DIR, PANTHEON, HOME, DOMAINS_FILE…) берутся через G — модуль guard_rules: при импорте — из sys.modules, а
guard_rules._mg() присваивает его при первом обращении (`merge_gate.G = <модуль guard>`). Пути считаются при вызове, а не
при импорте: тесты подменяют HOME.

Две части.
1. Журнал проверок STATE_DIR/merge-gate/records.jsonl. Пишет только хук guard на PostToolUse (record): команда
   Bash успешно завершилась, она простая (без ; | & && || $( ` и перенаправлений) и это `pantheon review <вид> …`.
     tests          — `pantheon review test -- <команда>`: SHA — HEAD папки cwd, дерево чистое; repo — её remote;
                      программа после обёрток (heavy, env VAR=…, time, nice, timeout N, uv run) и присваиваний VAR=x — не
                      пустая (true, echo…, python3 -c pass, sh -c '', node без скрипта); неразобранное слово
                      (`$UNSET/t.py`) и относительный путь (`./test`) пустыми не считаются; саму команду после -- guard судит как голую (guard.py, 0.5.8);
     accept, reject — `pantheon review accept|reject <owner/repo> <PR> <SHA> [--opened … --ran … --unchecked …]`,
                      только agent_type argus; у accept все три поля перечня (Б6) обязательны и непусты;
     talos          — `pantheon review talos <owner/repo> <PR> <SHA>`, только agent_type talos.
   Строка: {"v":1,"kind","repo":[owner/repo…],"pr":N|null,"sha","by":{agent_type,agent_id,session_id},"cwd","time",
   "tool_use_id","cmd"}, у accept (и у reject с полями) — ещё "checklist":{"opened","ran","unchecked"}, у обоих — "models":[…] или
   "models_note" (metis-0176), у пустого "models": [] — оба (metis-0413); рядом с "models" — "efforts":[…], effort
   запросов argus из транскрипта (agent_facts, metis-1065: лёгкий PR ядра); с флагами --criteria (по одному на пункт
   «Готово, когда», metis-1004) — "criteria":[строки как есть]: шлюз их не читает, разбирает autoclose pantheon.
   Подделать запись роль не может:
   ~/.local/state/pantheon закрыт ролям песочницей и pantheon-acl, а вид записи хук берёт из agent_type события, а не
   из текста команды. Битые строки при чтении пропускаются: битая запись может только не дать разрешения.
2. merge_problem — правило gh pr merge: кто сливает (координатор или его лид), чьё направление, защиты, затем запор:
   один номер PR, без --auto и --admin, ровно один --match-head-commit <SHA> (его сверяет GitHub), все репозитории
   команды — из [merge_repos] направления, запись tests на (repo, SHA), вердикты argus на (repo, PR, SHA): рецензент —
   пара (session_id, agent_id), у каждого считается его последний вердикт; пускает, только если рецензент есть,
   последний вердикт каждого — accept с полным перечнем проверенного (Б6) и ни один рецензент не тот, кто сливает.
   reject привязан к PR, на каком бы head он ни был (metis-0415, решение владельца 24.10): его снимает только
   записанное после него accept с перечнем (_lifts): 1) того же рецензента на том же head; 2) на сливаемый SHA при
   reject на другом head — того же рецензента или другого argus, если коды reject и сливаемого SHA посчитаны и
   различаются (0415b: accept другого argus на код, равный коду reject, reject не снимает; код не посчитан — тоже);
   3) на третьем head с другим кодом от той же merge-base, если код сливаемого SHA — не код reject (_held; metis-0158:
   два argus на одном head — accept и reject в любом порядке дают отказ); 4) того же рецензента на третьем head с
   тем же кодом, что у сливаемого SHA (отпечаток или слияние), и при другой merge-base (_same_code, metis-1249).
   Поле «вернули» в поручении argus — слово
   лида, а не факт (metis-0497, Д1 ревью PR #149 r2): record пишет в вердикт субагента "returned" — пары
   agent8/сессия8 последнего «вернули: …» его поручений — и "reported" — пары успешных `pantheon review report`
   (agent_rounds). Правила 2 и 3 для другого argus с полем «вернули» снимают reject, только если его пара в
   reported (returned_lifts); поле, назвавшее рецензента без reject на PR раньше этого accept, — accept не в счёт
   (returned_lie). Перенос accept: accept с перечнем на
   прошлом head PR засчитывается на новом SHA, если собственный дифф PR (merge-base с живой вершиной ветки base
   PR..head, metis-0471: не снимок baseRefOid) тот же —
   отпечаток _fingerprint по содержимому файлов (решение владельца 25.10 23:05): `git diff --raw -z --no-abbrev
   --no-renames --no-relative --ignore-submodules=none` без pathspec — режим, sha блоба или gitlink, статус и путь
   каждого файла; фильтр plugin.json и сортировка по пути — в Python, plugin.json плагинов сверяется по канону без
   version с учётом режима. Настройки git (diff.*, core.abbrev, submodule.*.ignore, атрибуты, GIT_* окружения) на
   отпечаток не влияют: окружение без GIT_*, явный --git-dir. Вывод --raw разбирается строго (формат, \0 в конце,
   путь один раз), иначе отпечатка нет. Отпечаток другой, а код тот же (main правил файл PR, базовый PR слит
   squash) — переносится, если собственный дифф прошлого head, наложенный на merge-base нового (git merge-tree
   --write-tree с явной --merge-base, argus #375), без конфликтов даёт ровно дерево нового head, кроме номера версии
   (_merge_same, metis-0445 и 0674). Не посчитано (сбой, таймаут, бюджет) — не переносит и «вернуть» не снимает. Засчитывается — и прямо на своём head, и переносом — только accept, записанное позже
   каждого reject PR, кроме reject, снятого accept с перечнем того же рецензента на том же head (_floor, _carried,
   #134 п.2, argus-b r2): иначе откат к коду, принятому до reject (force-push на старый head после снятия reject
   правилом 3), прошёл бы по старому accept; отказ называет такое accept и reject. Сверяются CARRY_HEADS последних head за
   CARRY_BUDGET секунд (запас только в тесте — GUARD_TEST_CARRY_BUDGET), у git — таймаут _git_timeout: 3–6 с по
   остатку срока хука (metis-0787). Нет отпечатка — нет
   переноса: папка слияния не клон репозитория PR, shallow, info/grafts, нет коммита base или head, больше двух
   merge-base или две, которые сами не сливаются (две — дифф от их слияния, _virtual_base, metis-1249), вывод --raw
   не разобрать, plugin.json — не
   файл, сбой или таймаут git; git replace не действует. Тесты и talos не
   переносятся; каждый перенос — строка в STATE_DIR/merge-gate/carry.jsonl, не записалась — отказ; продукт — ещё запись talos и строка в ~/ai/pantheon/alerts.md со ссылкой
   owner/repo#N и словом «откат»; миграция, которая удаляет данные, — ещё «да» владельца (migration_gate.py,
   metis-1438), в любом репозитории; защиты — ещё Д3: PR не задевает ядро (CORE_DIR и CORE_FILES, сборка окон в pantheon.py и запуск окон в sessions.py по AST — metis-0404, 0552), casefold;
   файлы из pulls/N/files с previous_filename; PR, задевающий ядро, проходит только со строкой
   `<время> merge-approve <owner/repo>#<N> <sha>` для того же репозитория, PR и SHA в owner-log/merge-approve.log —
   её пишет тик после Touch ID владельца (metis-0285, `pantheon merge`) или проход по фразе владельца «слей #N <hex>»
   (metis-0959), не старше суток. В защитах accept засчитывается, только если его ran начинается с
   «модель: claude-opus» (metis-0176) — но лишь в PR, который задевает ядро (или ядро не проверить): вне ядра один
   argus на любой модели, в том числе Sonnet (упрощение п. 9, 27.10). accept другой модели в PR ядра — как будто его
   нет, reject любой модели в силе.
   Ревью ядра отложено владельцем (metis-1445): пока [merge_core_review] policy.toml в силе (off_until — строка
   «ГГГГ-ММ-ДДTЧЧ:ММ» в будущем, не дальше 7 дней; decision по образцу — core_review_off), любой PR latark/agent-kit — в
   ядре (CORE_FILES, CORE_DIR, сборка окон BUILD_ROOTS) и вне его (metis-1461) — проходит без accept argus; reject,
   тесты или CI, у PR ядра строка merge-approve и прочее в силе.
   Перед пропуском — строка STATE_DIR/logs/merge-unreviewed.jsonl и тревога в alerts.md; не записались — отказ.
   Незаменённый шаблон «<ID>» в ran — отказ ещё до записи. Модель сверяется и с транскриптом argus: record пишет в
   accept и reject поле "models" — значения message.model его assistant-записей; в PR ядра accept засчитывается,
   только если все они claude-opus и среди них модель из ran. Транскрипта нет — поле "models_note": у главной сессии
   argus судим по ran, у субагента (agent_id есть) — пометка NO_AGENT_TRANSCRIPT, в PR ядра accept не в счёт
   (metis-0489); транскрипт найден, а моделей в нём нет — "models": [] и пометка NO_MODELS, тоже не в счёт (metis-0413).
   Последним во всех режимах — проверки GitHub (metis-0297), один gh pr view на Д3 и проверки: PR на этом SHA, rollup зелёный;
   красная или идущая проверка, нет ответа gh — отказ; проверок нет — пропуск, только если .github/workflows нет ни на
   head, ни на base PR. У репозитория из REQUIRED_CHECKS (agent-kit: tests/affected на PR в main, check-traces/traces —
   metis-0633; приватные проекты владельца — по ключу sha256 owner/name, metis-1116) обязательны эти имена, и закрывает их только запуск Actions от pull_request на этом SHA с SUCCESS
   (два GET REST, _ci_runs): нет такого — отказ «ещё не встали», SKIPPED или красная — отказ, дубль — худший итог;
   красная необязательная — пропуск со строкой systemMessage (предупреждение едет возвратом Allow до guard_rules.main,
   а не списком модуля — metis-0650). PR из форка (isCrossRepository): pull_requests у его запусков пуст, поэтому
   засчитывается запуск с head_repository и head_branch его форка и ветки (ci_fork, metis-0649). Ждать CI в хуке
   нельзя (10 с): отказ даёт команду ожидания. Запасной путь (metis-0655): красные обязательные — FAILURE с аннотацией
   лимита минут или оплаты GitHub Actions и job без раннера и шагов (ci_billing, ещё GET аннотаций и GET job на каждую
   такую), остальные обязательные — SUCCESS: вместо CI засчитывается запись tests на этот SHA с командой полного
   набора FULL_TESTS (_billing_problem, full_tests_record) — пропуск со строкой systemMessage, без записи — отказ с
   командой, у репозитория без FULL_TESTS — отказ. Засчитывается и узкая запись
   `pantheon outside test --affected` (narrow_tests_record): FULL_TESTS с `--affected --base <SHA>`, files и map; база —
   единственная merge-base head и base PR, карта — sha256 affected-map.json в дереве head (_narrow_problem). С
   metis-1050 (решение владельца 09.11) — у любого PR, и ядра, и пачки: полный набор идёт ночью на main и слияние не
   держит. Дельта мелкой правки (metis-0784): база узкой записи — прошлый head P, а не merge-base, если P — предок
   head, на P есть запись полного набора или годная узкая (цепочка до DELTA_DEPTH), а дельта P..head (git diff
   --numstat) не задевает файлы шлюза DELTA_GATE_FILES, без двоичных файлов и не длиннее DELTA_MAX_LINES строк
   (_delta_link, delta_problem).
Записи tests нет — отказ называет узкую команду репозитория из NARROW_TESTS (metis-0666): `--affected`
run-tests.py в своей worktree без heavy; на основном пути она засчитывается, как любая непустая запись.
У репозитория из CI_FULL_TESTS (обязательный job CI сам гоняет полный набор — metis-1305) запись не нужна, если все
его обязательные проверки для base PR — SUCCESS запуска от pull_request на этом head (ci_full_tests); agent-kit там нет.
Кроме PR, который меняет .github/ или пути команды полного набора из строки CI_FULL_TESTS (workflow GitHub берёт с head
PR): ему нужна запись tests, как всем (ci_full_files_problem, metis-1306).
Модель argus guard берёт из его транскрипта, а не только со слов ran (metis-0176): Claude Code не передаёт путь к
транскрипту субагента в PreToolUse/PostToolUse (agent_transcript_path — только в SubagentStop), он выводится из входа
хука — transcript_path, session_id, agent_id — по раскладке Claude Code. Это защита от ошибки шаблона и от запуска
или подмены модели (запасная модель после отметки), а не от подделки транскрипта.
Чего guard не проверяет: правдивость строки в сводке и перечня argus и то, что выбранная команда тестов — настоящие
тесты: пустую программу (true, echo…, python3 -c pass, sh -c '') он ловит по короткому списку, а придуманную
пустышку вроде `python3 -c "import os"` — нет (защита от ошибки, не от обхода).
"""

import ast
import fnmatch
import glob
import hashlib
import json
import os
import posixpath
import re
import shlex
import signal
import subprocess
import symtable
import threading
import sys
import time
from datetime import datetime

# модуль guard_rules.py: его _mg() присваивает G при первом обращении к этому модулю (metis-0330: merge_gate грузится
# лениво). Прямой `import merge_gate` после `import guard_rules` (тесты, pantheon) берёт загруженный guard_rules сразу
G = sys.modules.get("guard_rules")

MERGE_CLOSED = ("слияние делает лид направления (hephaestus-*, apollo-* субагентом) или главная сессия его "
                "координатора. Вместо него отправь свою ветку, открой PR (`pantheon pr create`) и в отчёте лиду напиши, "
                "что "
                "проверено и что меняется.")
MERGE_LEADS = ("hephaestus", "apollo")  # лиды: <база>-<направление после первого «-»>, как их собирает pantheon roles build
# форма команды слияния в подсказках — с -R: правило autoMode «Pantheon Gated Merge» покрывает только её (metis-0154)
MERGE_CMD = "gh pr merge N -R <owner/repo> --match-head-commit <SHA> --merge"
MERGE_INTERNAL = ("Внутреннее сливай после записей шлюза слияния: тесты (`pantheon review test -- <команда>`) и "
                  f"«принять» от argus на этот SHA, затем {MERGE_CMD}.")
MERGE_PRODUCT = ("Продукт для клиентов сливай после записей шлюза слияния: тесты, «принять» от argus и проверка talos "
                 "на этот SHA, строка в сводке «что ушло» со ссылкой owner/repo#N и откатом (`pantheon alert`), затем "
                 f"{MERGE_CMD}.")
MERGE_PROTECT = ("Защиты сливает только Метида или её лид через шлюз слияния: тесты и «принять» от argus на этот SHA, "
                 f"{MERGE_CMD}; PR, который задевает ядро защит (весь plugins/guard/, plugins/pantheon/roles/, .github/, "
                 "plugins/pantheon/lib/window_rules.py, merge.py, ctx.py, сборка окон sandbox_build и запуск окон в "
                 "plugins/pantheon/lib/pantheon.py и sessions.py и "
                 ".claude-plugin/marketplace.json), ждёт слияния владельцем (Д3): "
                 "заявка `pantheon merge request N -R <owner/repo>`, сливает плановый проход после Touch ID владельца.")
MERGE_OWNER = "Слияние делает владелец."
MERGE_AMBIGUOUS = "\0два направления"
MERGE_CORE = "ядро защит — PR ждёт слияния владельцем (Д3)"
MERGE_CORE_HIT = MERGE_CORE + ": PR задевает "
# согласие владельца на слияние ядра (metis-0285): строку пишет только тик после Touch ID или по фразе владельца
# (metis-0959), в owner-log роли не пишут
APPROVE_FILE = "merge-approve.log"
APPROVE_RE = re.compile(r"(\S+) merge-approve ([a-z0-9_.-]+/[a-z0-9_.-]+)#([1-9][0-9]{0,8}) ([0-9a-f]{40})")
# срок строки согласия: старше суток или из будущего (дальше пяти минут) — не в силе; время без пояса — не в силе
APPROVE_TTL = 24 * 3600
APPROVE_SKEW = 300
# ядро защит (Д3): эти файлы агенты не сливают — гарантия, что запор не ослабит сам себя
CORE_FILES = ("plugins/guard/hooks/merge_gate.py", "plugins/guard/hooks/protect_config.py",
              "plugins/guard/managed-settings.json",
              # правила autoMode и permissions окон: разрешают слияние через шлюз и запись вердиктов (metis-0174)
              "plugins/pantheon/lib/window_rules.py",
              # metis-0598 (решение владельца 30.10): журнал ваших слов owner-log (ctx.py) и регистрация хуков
              # Пантеона (hooks.json), слияние ядра по Touch ID (merge.py), карта плагинов и MCP окон и ролей
              # (plugin_map.py и её данные plugins-by-role.toml)
              "plugins/pantheon/hooks/ctx.py", "plugins/pantheon/hooks/hooks.json", "plugins/pantheon/lib/merge.py",
              # metis-1533: обход принятых PR вынесен из merge.py (его грузит merge.py) — ядром и остаётся
              "plugins/pantheon/lib/merge_stuck.py",
              "plugins/pantheon/lib/plugin_map.py", "plugins/pantheon/plugins-by-role.toml",
              # metis-0858 (решение владельца 05.11): что ядро берёт из других файлов, тоже ядро — правило вердиктов
              # argus шлюза владельца (review_rules.py, его зовёт merge.py) и разбор ваших ответов (answers.py, его
              # грузит ctx.py); сверяет tests/test_core_deps.py
              "plugins/pantheon/lib/review_rules.py", "plugins/pantheon/lib/answers.py",
              # metis-1051 (решение владельца 13.11): миграции Supabase только из main — запись в базу проекта
              "plugins/pantheon/lib/supabase_migrate.py", "plugins/pantheon/lib/outside_migrate.py",
              # metis-1084, 1131: какие пакеты (хуки и серверы MCP) получит окно направления
              "plugins/pantheon/lib/packs_local.py",
              # metis-1321: помощник окна Touch ID — его код выхода 0 и есть согласие владельца на слияние
              "plugins/pantheon/lib/touchid.swift",
              # metis-1548: живые пробы claude вне окна — их список и ограничения (песочница, права, расход)
              "plugins/pantheon/lib/outside_probe.py", "plugins/pantheon/probes.toml",
              # metis-1708: модули Claude Code из "modules" файла hooks.json — модуль сам регистрирует любой хук; что
              # каждый такой файл здесь есть, сверяет tests/test_core_deps.py
              "plugins/pantheon/hooks/waiting.tsx",
              ".claude-plugin/marketplace.json")  # откуда ставятся плагины: подмена источника guard (metis-0115)
# и папки целиком: весь плагин guard (metis-0092) — код, тесты, README, настройки; общие роли Пантеона — в них
# правила ролей, которые guard проверяет по agent_type (metis-0182). Папки может ещё не быть в main — путь всё равно ядро
CORE_DIR = ("plugins/guard", "plugins/pantheon/roles",
            # CI с правом записи в main (metis-0512): workflow release и его скрипт .github/scripts/release.py
            ".github",
            # metis-0951 (решение владельца 06.11, metis-0933): пакеты окон направлений — их хуки и команды
            # исполняются вне песочницы
            "plugins/pantheon/packs")
GH_TIMEOUT = 6
SHA_RE = re.compile(r"[0-9a-f]{40}")
REPO_RE = re.compile(r"[a-z0-9_.-]+/[a-z0-9_.-]+")
PR_RE = re.compile(r"[1-9][0-9]{0,8}")
RECORD_V = 1
REVIEW_KINDS = {"accept": "argus", "reject": "argus", "talos": "talos"}  # вид записи → кто её пишет
# простая команда: без цепочек, конвейеров, подстановок и перенаправлений (разбор guard для неё не нужен)
NOT_SIMPLE = re.compile(r"[;|&<>`\n\r]|\$\(")
# перечень проверенного в «принять» (Б6): что argus открыл, что запустил, чего не проверял — поля записи и флаги
CHECKLIST = ("opened", "ran", "unchecked")
CHECKLIST_HINT = '--opened "<что открыл>" --ran "<что запустил>" --unchecked "<что не проверял>"'
# metis-1004: вердикт argus по пункту «Готово, когда» задачи из Closes — флаг --criteria у accept и reject, по одному на
# пункт; запись несёт их списком строк "criteria" как есть, разбирает и сверяет с карточкой pantheon (autoclose)
CRITERIA = "criteria"
# PR ядра: «принять» засчитывается, только если argus проверял на Opus — поле ran начинается с «модель: claude-opus»
# (metis-0176; вне ядра модель не проверяется — упрощение п. 9). Незаменённый шаблон «<ID>» в ran — ошибка шаблона роли, а не модель
OPUS_RAN = re.compile(r"\s*модель:\s*claude-opus", re.I)
UNFILLED_ID = re.compile(r"<\s*id\s*>", re.I)
RAN_MODEL = re.compile(r"\s*модель:\s*(claude-[a-z0-9.-]*[a-z0-9])", re.I)  # ID модели из --ran
SEGMENT_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")  # session_id и agent_id в пути транскрипта — одним сегментом
NO_TRANSCRIPT = "транскрипта argus нет — модель по --ran"
NO_MODELS = "транскрипт argus найден, но моделей в нём нет — модель не подтвердить"  # metis-0413: не молча как NO_TRANSCRIPT
# metis-0489 (Д1 ревью PR #146): у субагента argus (agent_id есть) свой транскрипт не найден — Claude Code сменил
# раскладку или файла нет. Модель не подтвердить: в PR ядра «принять» не в счёт, а не молча «по --ran»
NO_AGENT_TRANSCRIPT = "транскрипт субагента argus не найден — модель не подтвердить"
# поле «вернули: <agent8/сессия8, …>» в поручении повторного круга argus (metis-0420, 0497) и пары в нём; пара
# `pantheon review report` — agent8 или agent8/сессия8, от 4 знаков, как REVIEW_AGENT в lib/review.py (Д2 argus
# #382). Поле — в любом регистре: «Вернули:» с заглавной выключало бы проверку (Д1 argus #382)
RETURNED_FIELD = re.compile(r"вернули:[ \t]*([^\n»]*)", re.I)
NO_RETURNS = re.compile(r"нет(?![\w-])", re.I)  # «вернули: нет …» — пар нет, что бы ни шло дальше в строке (metis-1018)
RETURNED_PAIRS = re.compile(r"(?<![0-9a-f])[0-9a-f]{8,64}/[0-9a-f]{8,64}(?![0-9a-f])", re.I)
RETURNED_PAIR = re.compile(r"[0-9a-f]{4,64}(?:/[0-9a-f]{4,64})?", re.I)
# хвост `pantheon review report …` — перенаправление вывода: `2>&1`, `> файл`, `>> файл`, `2> файл` (Д2 argus #382)
REPORT_TAIL = re.compile(r"(?:\s+(?:2>&1|[12]?>>?[ \t]*[^\s;|&<>`$()'\"\\]+))+\s*$")
UNFILLED_ID_HINT = ("в --ran остался шаблон «<ID>»: подставь ID своей модели из системной подсказки — "
                    "`--ran \"модель: claude-opus-…, что запустил\"`")
# пустая команда тестов: программа, которая ничего не проверяет (защита от ошибки, список короткий и явный); ещё
# python без скрипта или с пустым -c и оболочка без скрипта или с пустым -c (metis-0157, guard 0.5.8)
EMPTY_TEST_PROGRAMS = {"true", ":", "echo", "printf", "exit", "test", "[", "sleep", "yes"}
EMPTY_PYTHON = re.compile(r"python[0-9.]*t?|pypy[0-9.]*")  # и python3.14t (free-threaded), pypy3
EMPTY_SHELLS = {"sh", "bash", "zsh", "dash", "ksh"}
# обёртки перед программой тестов: имя → флаги, за которыми идёт отдельное значение
TEST_WRAPPERS = {"heavy": set(), "env": {"-u", "--unset", "-C", "--chdir"}, "time": set(),
                 "nice": {"-n", "--adjustment"}, "timeout": {"-s", "--signal", "-k", "--kill-after"},
                 # оболочечные и пакетные обёртки (metis-0194): `command true`, `exec true`, `npx true`, `uvx true`
                 "command": set(), "exec": {"-a"}, "npx": {"-p", "--package"},
                 "uvx": {"--from", "--with", "-p", "--python", "--index", "--index-url"},
                 # `uv run <программа>` (metis-0177): uv run python без скрипта — такой же пустой python
                 "uv run": {"--with", "--with-editable", "--with-requirements", "-p", "--python", "--project",
                            "--directory", "--package", "--extra", "--group", "--only-group", "--no-group",
                            "--env-file", "--index", "--default-index", "-w"}}
UV_VALUE_OPTS = {"--directory", "--project", "--config-file", "--cache-dir", "--color", "--python", "-p"}
# присваивание перед программой (`CI=1 true`): оболочка его не запускает — судим программу за ним (metis-0177)
ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")
# node без скрипта или с -e/-p из литералов, process.exit и console.log литерала — ничего не проверяет (metis-0177)
EMPTY_NODE = {"node", "nodejs"}
NODE_NOOP_ARGS = {"-", "-v", "--version", "-h", "--help", "-c", "--check"}  # --check без скрипта читает stdin
NODE_EVAL = {"-e", "--eval", "-p", "--print"}
_JS_LIT = r"""(?:-?\d+(?:\.\d+)?|true|false|null|undefined|'[^'\\]*'|"[^"\\]*")"""
NODE_NOOP_CODE = re.compile(rf"\s*(?:(?:{_JS_LIT}|process\.exit\(\s*{_JS_LIT}?\s*\)|console\.log\(\s*{_JS_LIT}?\s*\))"
                            r"\s*(?:;\s*)?)*")


def _str_list(v):
    """Непустой список непустых строк — или None: строка вместо списка перебиралась бы по буквам, и корнем стал бы «/»."""
    return v if isinstance(v, list) and v and all(isinstance(x, str) and x.strip() for x in v) else None


def _repo_arg(value):
    """Значение -R/--repo → owner/repo (github.com) или host/owner/repo, в нижнем регистре."""
    v = (value or "").strip().lower()
    v = re.sub(r"^https?://", "", v)
    v = re.sub(r"^(?:www\.)?github\.com/", "", v)
    return re.sub(r"(?:\.git)?/*$", "", v)


def _remote_id(url):
    """Адрес remote → owner/repo (github.com) или host/owner/repo, в нижнем регистре. git@github.com:o/r.git,
    https://github.com/o/r(.git), ssh://git@github.com/o/r; локальный путь и прочее — как есть."""
    u = (url or "").strip()
    m = re.match(r"^[a-z][a-z0-9+.-]*://(?:[^@/]*@)?([^/:]+)(?::\d*)?/+(.+)$", u, re.I) or \
        re.match(r"^(?:[^@/:]+@)?([^/:]+):(?!/)(.+)$", u)
    if not m:
        return u.lower()
    host, path = m.group(1).lower(), re.sub(r"(?:\.git)?/*$", "", m.group(2).lower()).strip("/")
    return path if host in ("github.com", "www.github.com") else f"{host}/{path}"


def _repo_tail(repo):
    """owner/repo без хоста: псевдоним ssh (git@gh-alias:org/repo) gh понимает как github.com, поэтому
    репозитории сравниваются по двум последним частям, а не по хосту."""
    return "/".join(repo.split("/")[-2:])


def _git_env():
    """Окружение без GIT_*: GIT_DIR подменил бы репозиторий."""
    return {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}


GIT_TIMEOUT = 3  # с на местный git без таймера хука
GIT_TIMEOUT_MAX = 6  # с: потолок одного местного git под таймером хука
GIT_MARGIN = 1.5  # с до срока хука, которые git оставляет шлюзу на отказ с причиной
GIT_TIMEOUT_MIN = 0.05  # с: до срока хука меньше GIT_MARGIN — git гаснет сразу, шлюз отказывает с причиной (metis-0975)


def _hook_left():
    """Сколько секунд до срока хука (таймер ITIMER_REAL guard_rules.set_deadline); 0 — таймера нет."""
    try:
        return signal.getitimer(signal.ITIMER_REAL)[0]
    except (AttributeError, OSError, ValueError):
        return 0


def _git_timeout():
    """Срок одного местного git (metis-0787). Под нагрузкой Mac git бывал дольше 3 с, и шлюз отказывал «git не ответил»
    или «не клон» ложно. Под таймером хука (ITIMER_REAL, guard_rules.set_deadline) git ждёт столько, сколько осталось
    до срока без GIT_MARGIN, но не дольше GIT_TIMEOUT_MAX. Остаток меньше GIT_TIMEOUT — меньше и срок git (metis-0975):
    иначе git пережил бы срок хука, и хук погас бы без причины; осталось меньше GIT_MARGIN — GIT_TIMEOUT_MIN, git не
    ответил, и это «не посчитано» — отказ. Без таймера (pantheon, тест в процессе) — GIT_TIMEOUT. Сеть git здесь не
    трогает: только чтение своего репозитория."""
    try:
        left = signal.getitimer(signal.ITIMER_REAL)[0]
    except (AttributeError, OSError, ValueError):
        left = 0
    if not left:
        return GIT_TIMEOUT
    return min(GIT_TIMEOUT_MAX, max(GIT_TIMEOUT_MIN, left - GIT_MARGIN))


def _git(d, *args):
    """Вывод git в папке d; None — git не ответил (не репозиторий, сбой, таймаут _git_timeout)."""
    try:
        r = subprocess.run(["git", "-C", d, *args], capture_output=True, text=True, timeout=_git_timeout(),
                           env=_git_env())
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    return r.stdout if r.returncode == 0 else None


def _git_remotes(d):
    """Адреса remote репозитория в папке d; None — git не ответил (не репозиторий, сбой, таймаут)."""
    out = _git(d, "remote", "-v")
    if out is None:
        return None
    return sorted({_remote_id(ln.split()[1]) for ln in out.splitlines() if len(ln.split()) >= 2})


def _gh_resolved(d):
    """Значения remote.<имя>.gh-resolved (gh repo set-default): gh может слить туда, а не в remote. «base» — это
    сам remote, его пропускаем. → список owner/repo; код 1 (ключей нет) — пусто; другой сбой — None."""
    try:
        r = subprocess.run(["git", "-C", d, "config", "--get-regexp", r"^remote\..*\.gh-resolved$"],
                           capture_output=True, text=True, timeout=_git_timeout(), env=_git_env())
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    if r.returncode == 1 and not r.stdout.strip():
        return []
    if r.returncode != 0:
        return None
    out = []
    for ln in r.stdout.splitlines():
        parts = ln.split(None, 1)
        if len(parts) != 2:
            return None
        if parts[1].strip().lower() != "base":
            out.append(_repo_arg(parts[1]))
    return out


def _merge_domains():
    """Реестр направлений для слияния: {имя: [корни]}; None — реестр пуст или битый (тогда слияние закрыто).
    Только domains.json, без отката на старый ~/.claude/hooks/domains.json, как у load_domains(): в старом реестре
    направления шире, и с ним координатор слил бы в чужой репозиторий (ревью argus 210766a)."""
    try:
        with open(G.DOMAINS_FILE, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    dom = data.get("domains") if isinstance(data, dict) else None
    if not isinstance(dom, dict) or not dom:
        return None
    out = {}
    for name, paths in dom.items():
        paths = _str_list(paths)
        if paths is None:
            return None
        out[name] = G._norm(paths)
    return out


def _merge_owner(domains, path):
    """Направление папки — по самому длинному совпавшему корню: корень «~/projects» у одного направления не
    открывает папку другого внутри. Два направления с одним корнем — MERGE_AMBIGUOUS (не совпадёт ни с кем)."""
    best, size = None, -1
    for name, roots in domains.items():
        for r in roots:
            if G._inside(path, [r]):
                n = len(G._key(r).rstrip("/"))
                if n > size:
                    best, size = name, n
                elif n == size and name != best:
                    best = MERGE_AMBIGUOUS
    return best


def _merge_args(args):
    """Разбор флагов gh pr merge: (ошибка, [значения -R], [номера PR], --auto, [значения --match-head-commit])."""
    takes_value = {"--body", "--body-file", "--author-email", "--subject"}
    nxt = None  # чьё значение — следующее слово: "repo", "head" или "skip"
    repos, numbers, heads, auto = [], [], [], False
    for a in args:
        if nxt:
            if nxt == "repo":
                repos.append(a)
            elif nxt == "head":
                heads.append(a or "")
            nxt = None
            continue
        if not a:
            return "PR указывай номером", repos, numbers, auto, heads
        if a == "--admin" or a.startswith("--admin="):  # gh принимает --admin=true (ревью argus 15.10)
            return "без --admin", repos, numbers, auto, heads
        if a == "--auto" or a.startswith("--auto="):
            auto = True
        elif a == "--repo":
            nxt = "repo"
        elif a.startswith("--repo="):
            repos.append(a[7:])
        elif a == "--match-head-commit":
            nxt = "head"
        elif a.startswith("--match-head-commit="):
            heads.append(a[20:])
        elif a.startswith("-") and not a.startswith("--") and len(a) > 1:
            # короткие флаги склеиваются (pflag): -dR<репо> — это -d и -R <репо>, -st<текст> — -s и -t <текст>
            for i, c in enumerate(a[1:]):
                rest = a[2 + i:]
                if c in "RtbFA":  # флаг со значением: остаток токена — его значение
                    if c == "R":
                        rest = rest[1:] if rest.startswith("=") else rest
                    kind = "repo" if c == "R" else "skip"
                    if not rest:
                        nxt = kind
                    elif kind == "repo":
                        repos.append(rest)
                    break
                if c not in "dsmr":
                    break
        elif a in takes_value or a.split("=", 1)[0] in takes_value:
            nxt = "skip" if "=" not in a else None
        elif a.isdigit():
            numbers.append(int(a))
        elif not a.startswith("-"):
            return "PR указывай номером", repos, numbers, auto, heads
    if nxt == "repo":
        return "-R без репозитория", repos, numbers, auto, heads
    if nxt == "head":
        heads.append("")
    return None, repos, numbers, auto, heads


def _merge_repo_ok(value, repos):
    """-R для gh pr merge: owner/repo (или github.com/owner/repo) ровно из [merge_repos] направления."""
    v = (value or "").strip().lower()
    v = re.sub(r"^https?://", "", v)
    v = re.sub(r"^github\.com/", "", v)
    v = re.sub(r"(?:\.git)?/?$", "", v)
    return bool(REPO_RE.fullmatch(v)) and v in repos


# --- журнал проверок --------------------------------------------------------------------------------------------

def gate_dir():
    return os.path.join(G.STATE_DIR, "merge-gate")


def records_file():
    return os.path.join(gate_dir(), "records.jsonl")


def _valid(rec):
    """Строка журнала в формате v1 — иначе пропускается."""
    if not isinstance(rec, dict) or rec.get("v") != RECORD_V or rec.get("kind") not in ("tests", "accept", "reject",
                                                                                          "talos"):
        return False
    repo, pr, sha, by = rec.get("repo"), rec.get("pr"), rec.get("sha"), rec.get("by")
    if not (isinstance(repo, list) and repo and all(isinstance(r, str) for r in repo)):
        return False
    if not (isinstance(sha, str) and SHA_RE.fullmatch(sha)):
        return False
    if rec["kind"] == "tests":
        if pr is not None:
            return False
    elif not (isinstance(pr, int) and not isinstance(pr, bool) and pr > 0):
        return False
    return isinstance(by, dict) and all(isinstance(by.get(k, ""), str) for k in ("agent_type", "agent_id", "session_id"))


def read_records():
    """Записи журнала по порядку; нет файла — пусто; папка или файл — симлинк, файл не читается — None."""
    d = gate_dir()
    if os.path.islink(d):
        return None
    try:
        fd = os.open(records_file(), os.O_RDONLY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return []
    except OSError:
        return None
    out = []
    with os.fdopen(fd, "rb") as fh:
        for raw in fh:
            try:
                rec = json.loads(raw.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                continue
            if _valid(rec):
                out.append(rec)
    return out


def append_record(rec):
    d = gate_dir()
    if os.path.islink(d):
        raise OSError("merge-gate — симлинк")
    os.makedirs(d, mode=0o700, exist_ok=True)
    os.chmod(d, 0o700)
    fd = os.open(records_file(), os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        os.write(fd, (json.dumps(rec, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8"))
    finally:
        os.close(fd)


def verdict_args(args):
    """<owner/repo> <PR> <SHA 40 знаков> → (repo, pr, sha) в нижнем регистре; None — не тот формат."""
    if len(args) != 3 or any(not isinstance(a, str) for a in args):
        return None
    repo, pr, sha = args[0].lower(), args[1], args[2].lower()
    if not REPO_RE.fullmatch(repo) or not PR_RE.fullmatch(pr) or not SHA_RE.fullmatch(sha):
        return None
    return repo, int(pr), sha


def verdict_parse(kind, args):
    """Аргументы `pantheon review accept|reject|talos …` → ((repo, pr, sha), перечень {поле: значение}, None) или
    (None, None, текст ошибки). Флаги перечня (Б6) — только у accept и reject, в любом месте, `--ran X` или
    `--ran=X`; у accept все три обязательны и непусты, у reject — по желанию (пустые не сохраняются). --criteria
    (metis-1004) можно повторять: значения — списком в перечне под ключом "criteria", record выносит их в поле записи."""
    flags = kind in ("accept", "reject")
    fmt = f"`pantheon review {kind} <owner/repo> <номер PR> <SHA 40 знаков>" + (
        f" {CHECKLIST_HINT}`" if kind == "accept" else " [--opened … --ran … --unchecked …]`" if flags else "`")
    pos, checklist, i = [], {}, 0
    while i < len(args):
        a = args[i]
        if not isinstance(a, str):
            return None, None, f"{fmt} — аргументы не в этом формате"
        if flags and a.startswith("--") and len(a) > 2:
            name, eq, val = a[2:].partition("=")
            if name not in CHECKLIST and name != CRITERIA:
                return None, None, f"{fmt} — неизвестный флаг --{name}"
            if name in checklist and name != CRITERIA:
                return None, None, f"{fmt} — --{name} указан дважды"
            if not eq:
                if i + 1 >= len(args) or not isinstance(args[i + 1], str):
                    return None, None, f"{fmt} — у --{name} нет значения"
                i += 1
                val = args[i]
            if val.strip().startswith("--"):  # `--opened --ran …`: имя флага — не значение (ревью argus, PR #25)
                return None, None, f"{fmt} — значение --{name} начинается с «--»: похоже, пропущено значение"
            if name == CRITERIA:  # metis-1004: по флагу на пункт «Готово, когда»; формат судит pantheon review
                if val.strip():
                    checklist.setdefault(CRITERIA, []).append(val.strip())
            else:
                checklist[name] = val.strip()
        else:
            pos.append(a)
        i += 1
    parsed = verdict_args(pos)
    if parsed is None:
        return None, None, f"{fmt} — аргументы не в этом формате (SHA — полный, из `gh pr view N --json headRefOid`)"
    if kind == "accept":
        missing = [f"--{k}" for k in CHECKLIST if not checklist.get(k)]
        if missing:
            return None, None, (f"«принять» без перечня проверенного (Б6): нет или пусто {', '.join(missing)}. Формат: "
                                f"{fmt}. Шлюз слияния пускает только «принять», где сказано, что открыто, что запущено и "
                                "чего argus не проверял")
        if UNFILLED_ID.search(checklist.get("ran", "")):
            return None, None, f"«принять» не записан: {UNFILLED_ID_HINT}"
    return parsed, {k: v for k, v in checklist.items() if v}, None


def checklist_ok(rec):
    """У записи accept — полный перечень Б6: словарь с непустыми строками opened, ran, unchecked."""
    c = rec.get("checklist")
    return isinstance(c, dict) and all(isinstance(c.get(k), str) and c[k].strip() for k in CHECKLIST)


def _prog(word):
    """Имя программы в нижнем регистре (macOS не различает регистр: TRUE — это true); None — слово не разобрано
    (разбор Bash отдаёт None для `$UNSET`, `${X:-y}`): неизвестно, что запустится (metis-0164)."""
    return os.path.basename(word.rstrip("/")).lower() if isinstance(word, str) else None


def _program_at(argv):
    """Индекс программы после обёрток TEST_WRAPPERS и присваиваний VAR=x; None — после них ничего нет."""
    i = 0
    while i < len(argv):
        if isinstance(argv[i], str) and ASSIGNMENT.match(argv[i]):
            i += 1
            continue
        name = _prog(argv[i])
        if name == "uv":
            j = i + 1
            while j < len(argv) and isinstance(argv[j], str) and argv[j].startswith("-") and argv[j] != "--":
                # общие флаги uv (--quiet, --offline); с отдельным значением — --directory x, --project x (metis-0194)
                j += 2 if argv[j] in UV_VALUE_OPTS else 1
            if j >= len(argv) or argv[j] != "run":
                return i  # uv pip, uv sync … — сама программа uv
            i, name = j, "uv run"
        elif name not in TEST_WRAPPERS:
            return i
        at, (takes, i) = i, (TEST_WRAPPERS[name], i + 1)
        while i < len(argv):
            a = argv[i]
            if not isinstance(a, str):
                break  # неразобранное слово: дальше судить нечего, его и считаем программой (неизвестной)
            if a == "--":
                i += 1
                break
            if name == "command" and a[:1] == "-" and set(a[1:]) & {"v", "V"}:
                return at  # `command -v pytest` печатает путь, а не запускает (metis-0194): программа — сам command
            if a in takes:
                i += 2
            elif a.startswith("-") or (name == "env" and "=" in a):
                i += 1
            else:
                break
        if name == "timeout":
            i += 1  # длительность
    return None


def _py_code(args):
    """Аргументы python → тело -c; "" — ни скрипта, ни -c, ни -m (читает stdin); None — скрипт, модуль (-m) или
    неразобранное слово (`$UNSET/t.py`): что запустится, неизвестно, — не пусто."""
    i = 0
    while i < len(args):
        a = args[i]
        if not isinstance(a, str):
            return None
        if a == "--":
            return None if i + 1 < len(args) else ""
        if not a.startswith("-"):
            return None  # скрипт
        if a == "-" or a.startswith("--"):
            i += 1
            continue
        for j, c in enumerate(a[1:], 2):
            if c in "cm":
                if c == "m":
                    return None
                body = a[j:] if a[j:] else (args[i + 1] if i + 1 < len(args) else "")
                return body if isinstance(body, str) else None
            if c in "WX":  # флаг со значением: остаток токена или следующее слово
                i += 0 if a[j:] else 1
                break
        i += 1
    return ""


def _py_empty(code):
    """Тело python -c из pass, литералов и print/exit/quit с литералами — ничего не проверяет."""
    try:
        tree = ast.parse(code)
    except (SyntaxError, ValueError):
        return False

    def noop(n):
        if isinstance(n, ast.Pass):
            return True
        if not isinstance(n, ast.Expr):
            return False
        v = n.value
        if isinstance(v, ast.Call) and isinstance(v.func, ast.Name) and v.func.id in ("print", "exit", "quit"):
            return not v.keywords and all(isinstance(x, ast.Constant) for x in v.args)
        return isinstance(v, ast.Constant)
    return all(noop(n) for n in tree.body)


def _sh_code(args):
    """Аргументы sh/bash/zsh → тело -c; "" — ни -c, ни скрипта (читает stdin); None — скрипт из файла или
    неразобранное слово (`bash $UNSET/run.sh`, `sh -c "$UNSET"`): не пусто."""
    i, want_c = 0, False
    while i < len(args):
        a = args[i]
        if not isinstance(a, str):
            return None
        if a == "--":
            i += 1
            break
        if a in ("-o", "+o", "-O", "+O", "--rcfile", "--init-file"):
            i += 2
            continue
        if a[:1] in "-+" and len(a) > 1:
            want_c = want_c or (a[0] == "-" and not a.startswith("--") and "c" in a[1:])
            i += 1
            continue
        break
    if want_c:
        return (args[i] if isinstance(args[i], str) else None) if i < len(args) else ""
    return None if i < len(args) else ""


def _relative(word):
    """Путь со «/», но не абсолютный: `./test`, `script/test` — скрипт проекта. `/usr/bin/true` судится по имени."""
    return "/" in word and not word.startswith("/")


def _node_empty(args):
    """Аргументы node без скрипта: только флаги из NODE_NOOP_ARGS и -e/-p с пустым кодом (`node -e 0`). Слова после
    кода -e/-p — process.argv, а не скрипт: `node -pe 1 pytest` печатает 1 (metis-0194)."""
    i, evaled = 0, False
    while i < len(args):
        a = args[i]
        if not isinstance(a, str):
            return False
        if evaled and not a.startswith("-"):
            return True
        if a in NODE_EVAL or (a[:1] == "-" and a[1:2] != "-" and len(a) > 1 and set(a[1:]) <= {"p", "e"}):
            code = args[i + 1] if i + 1 < len(args) else ""  # -pe 1: связка коротких флагов (metis-0194)
            if not isinstance(code, str) or not NODE_NOOP_CODE.fullmatch(code):
                return False
            i, evaled = i + 2, True
        elif a in NODE_NOOP_ARGS:
            i += 1
        else:
            return False  # скрипт, --test, --require … — что запустится, не судим
    return True


def _empty_run(argv, depth=0):
    """Команда ничего не проверяет → имя программы для текста отказа («нет» — пусто); иначе None. Пусто: программы
    EMPTY_TEST_PROGRAMS, python без скрипта или с -c из pass/литералов/print/exit, оболочка без скрипта или с -c,
    где каждая команда пустая (`sh -c ''`, `bash -c 'true'`). Неразобранное слово (None) — неизвестно, не пусто;
    относительный путь (`./test`, `bin/test`) — скрипт проекта, а не программа из списка (metis-0164)."""
    i = _program_at(argv)
    if i is None:
        return "нет"
    word, rest = argv[i], argv[i + 1:]
    prog = _prog(word)
    if prog is None:
        return None
    if not prog or (prog in EMPTY_TEST_PROGRAMS and not _relative(word)):
        return prog or "нет"
    if prog == "command":  # _program_at остановился на нём — это `command -v/-V`: только печать пути
        return "command -v"
    if prog in EMPTY_NODE and _node_empty(rest):
        return f"{prog} без тестов"
    if EMPTY_PYTHON.fullmatch(prog):
        code = _py_code(rest)
        return f"{prog} без тестов" if code is not None and _py_empty(code) else None
    if prog in EMPTY_SHELLS and depth < 3:
        code = _sh_code(rest)
        if code is None or re.search(r"[;|&`<>(\n]", code):
            return None  # скрипт из файла или цепочка, конвейер, подстановка — не судим (review test их и так не пустит)
        try:
            words = shlex.split(code)
        except ValueError:
            return None
        if not words or _empty_run(words, depth + 1):
            return f"{prog} без тестов"
    return None


def empty_test_problem(argv):
    """Команда тестов ничего не проверяет (true, echo ok, heavy :, env X=1 timeout 5 sleep 1, python3 -c pass,
    sh -c '', bash -c 'true') — текст отказа; иначе None. Защита от ошибки, а не от обхода: список короткий и явный."""
    prog = _empty_run(argv)
    if prog:
        shown = " ".join(w if isinstance(w, str) else "?" for w in argv)  # None — неразобранное слово
        return (f"команда тестов `{shown or 'пусто'}` ничего не проверяет (программа «{prog}»): "
                "шлюз слияния пишет тесты только для настоящей команды — например, `pantheon review test -- heavy python3 -I "
                "tests/test_x.py` или `pantheon review test -- heavy pnpm test`")
    return None


BARE_VAR = re.compile(r"\$(?:[A-Za-z_][A-Za-z0-9_]*|\{[A-Za-z_][A-Za-z0-9_]*\})")


def vanishing_test_problem(cmd):
    """`pantheon review test -- python3 -I $TESTFILE`: слово `$X`/`${X}` целиком и без кавычек при незаданной
    переменной исчезает (окружение между вызовами Bash не сохраняется — частая ошибка агента). Команду судим так,
    будто его нет: пустая → текст отказа; иначе None. Разбор Bash отдаёт None и для `$X`, и для `$X/t.py` — их
    различает только исходный текст: токены с кавычками (posix=False) и сравнение с BARE_VAR (metis-0164)."""
    try:
        raw = shlex.split(cmd or "", posix=False)
    except ValueError:
        return None
    k = next((i for i in range(len(raw) - 2) if raw[i:i + 3] == ["review", "test", "--"]), None)
    if k is None:
        return None
    rest = raw[k + 3:]
    gone = [t for t in rest if BARE_VAR.fullmatch(t)]
    if not gone:
        return None
    try:
        words = shlex.split(" ".join(t for t in rest if not BARE_VAR.fullmatch(t)))
    except ValueError:
        return None
    prog = _empty_run(words)
    if not prog:
        return None
    return (f"в команде тестов `{' '.join(rest)}` слово {', '.join(gone)} без кавычек при незаданной переменной "
            f"исчезает, и остаётся `{' '.join(words) or 'пусто'}` — ничего не проверяет (программа «{prog}»). "
            "Окружение между вызовами Bash не сохраняется — пиши путь буквально: `pantheon review test -- heavy "
            "python3 -I tests/test_x.py`")


def _is_pantheon(word):
    return isinstance(word, str) and os.path.basename(word.rstrip("/")) == "pantheon"


def simple_review(cmd):
    """Простая команда `pantheon review <вид> …` → список слов после pantheon; иначе None."""
    if not cmd or NOT_SIMPLE.search(cmd):
        return None
    try:
        words = shlex.split(cmd)
    except ValueError:
        return None
    if len(words) < 3 or not _is_pantheon(words[0]) or words[1] != "review":
        return None
    return words[1:]


def _bg_id(resp):
    """Фоновая — только если backgroundTaskId непустой (строка или число); null и пустое — не фон."""
    v = resp.get("backgroundTaskId")
    return (isinstance(v, str) and bool(v.strip())) or (isinstance(v, (int, float)) and not isinstance(v, bool))


# `pantheon review <вид с записью>` на месте команды в непростой строке (цепочка, конвейер, `cd …&&`) — запись по ней не
# делается, и хук это говорит (metis-0682)
REVIEW_WRITE_KINDS = ("test", "accept", "reject", "talos")
REVIEW_WRITE = re.compile(r"(?:^|[;&|\n(])[ \t]*(?:\S*/)?pantheon[ \t]+review[ \t]+(test|accept|reject|talos)(?![\w-])")


def _review_write(cmd, cwd):
    """Вид `pantheon review <вид с записью>`, который строка выполняет, или None. Смотрим команды разбора
    (G.bash_analysis: и внутри sh -c, eval, heredoc оболочки), а не текст: в кавычках, комментарии и heredoc файла это
    слова. Строка не разобрана, а команд нет или среди них оболочка — по тексту, REVIEW_WRITE."""
    targets, cmds = G.bash_analysis(cmd, cwd)
    for name, words in cmds:
        if _is_pantheon(name) and len(words) > 1 and words[0] == "review" and words[1] in REVIEW_WRITE_KINDS:
            return words[1]
    if any(t.startswith("\0") for t in targets) and (not cmds or any(n in EMPTY_SHELLS for n, _ in cmds)):
        m = REVIEW_WRITE.search(cmd)
        return m.group(1) if m else None
    return None


def _not_recorded(kind, why, notes):
    """Причина «записи нет» — вызывающему (notes): на stdout хука её кладёт guard_rules._post_bash вместе с остальным
    ответом, одним JSON."""
    if notes is not None:
        notes.append(f"guard: по `pantheon review {kind}` запись в журнал проверок не сделана — {why}.")



def record(event, notes=None):
    """PostToolUse (только успешная команда): запись в журнал проверок или ничего. Команда `pantheon review
    test|accept|reject|talos` без записи — причина словами в notes (_not_recorded, metis-0682); прочие команды — молча."""
    if event.get("tool_name") != "Bash":
        return None
    tool_input, resp = event.get("tool_input") or {}, event.get("tool_response")
    cmd = (tool_input.get("command") or "") if isinstance(tool_input, dict) else ""
    words = simple_review(cmd)
    if not words:
        kind = "pantheon" in cmd and "review" in cmd and _review_write(cmd, event.get("cwd") or "/")
        return _not_recorded(kind, "команда не простая (есть ; | & < > ` $( или перевод строки, в том числе внутри "
                                         "кавычек): повтори `pantheon review …` отдельным вызовом Bash, без `cd`, цепочек "
                                         "и перенаправлений", notes) if kind else None
    kind, args = words[1], words[2:]
    if kind != "test" and kind not in REVIEW_KINDS:
        return None

    def skip(why):
        return _not_recorded(kind, why, notes)

    # фоновая команда: Claude Code шлёт PostToolUse при запуске, а не по итогу, и PostToolUseFailure не будет
    # (ревью argus PR #18) — по ней ничего не пишем; уведённую в фон (Ctrl+B) выдаёт backgroundTaskId в ответе
    if tool_input.get("run_in_background") or (isinstance(resp, dict) and _bg_id(resp)):
        return skip("команда ушла в фон, итога хук не видит: запусти на переднем плане")
    if not isinstance(resp, dict):
        return skip("в событии хука нет ответа команды")
    # упавшая команда приходит PostToolUseFailure; если код выхода всё же есть в ответе и он не 0 — тоже не пишем
    code = next((resp[k] for k in ("exit_code", "exitCode", "returnCode") if resp.get(k) not in (0, None)), None)
    if code is not None:
        return skip(f"команда завершилась с кодом {code}")
    role = event.get("agent_type") or ""
    cwd = os.path.realpath(event.get("cwd") or "")
    if kind == "test":
        if len(args) < 2 or args[0] != "--":
            return skip("нет команды тестов после `--`")
        empty = empty_test_problem(args[1:]) or vanishing_test_problem(cmd)
        if empty:
            return skip(empty)
        sha = (_git(cwd, "rev-parse", "HEAD") or "").strip().lower()
        status = _git(cwd, "status", "--porcelain")
        remotes = _git_remotes(cwd)
        if not SHA_RE.fullmatch(sha) or status is None:
            return skip(f"git в {cwd} не отдал HEAD или состояние дерева")
        if status.strip():
            return skip(f"дерево в {cwd} не чистое (git status): закоммить и повтори")
        if not remotes:
            return skip(f"у репозитория {cwd} нет remote: запись привязана к репозиторию GitHub")
        rec_kind, repos, pr = "tests", sorted({_repo_tail(r) for r in remotes}), None
    else:
        if role != REVIEW_KINDS[kind]:
            return skip(f"этот вид пишет только {REVIEW_KINDS[kind]}, а роль вызова — «{role or 'главная сессия'}»")
        parsed, checklist, error = verdict_parse(kind, args)
        if not parsed:
            return skip(f"аргументы не разобраны: {error}")
        repo, pr, sha = parsed
        rec_kind, repos = kind, [repo]
    rec = {"v": RECORD_V, "kind": rec_kind, "repo": repos, "pr": pr, "sha": sha,
           "by": {"agent_type": role, "agent_id": event.get("agent_id") or "",
                  "session_id": event.get("session_id") or ""},
           "cwd": cwd, "time": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
           "tool_use_id": event.get("tool_use_id") or "", "cmd": cmd}
    crit = checklist.pop(CRITERIA, None) if rec_kind in ("accept", "reject") and checklist else None
    if rec_kind in ("accept", "reject") and checklist:
        rec["checklist"] = checklist
    if crit:
        rec["criteria"] = crit
    if rec_kind in ("accept", "reject"):  # модель argus — из данных сессии, а не со слов ran (metis-0176)
        facts = agent_facts(event)
        if facts is None:  # у субагента — своя пометка: его «принять» в PR ядра не в счёт (metis-0489)
            rec["models_note"] = NO_AGENT_TRANSCRIPT if event.get("agent_id") else NO_TRANSCRIPT
        else:  # [] — транскрипт найден, моделей нет (сменился формат?): в защитах не в счёт, а не «как без транскрипта»
            models, rec["efforts"] = facts  # metis-1065: effort запросов argus — для лёгкого PR ядра (light_accept)
            rec["models"] = models
            if not models:
                rec["models_note"] = NO_MODELS
        # metis-0965: base PR в момент вердикта. Шлюзы сверяют base только у «принять» (base_counts), поэтому gh — только
        # для него и только если успевает до срока хука (_gh_fits): иначе срок вышел бы, и запись не сделалась бы вовсе
        if rec_kind == "accept" and _gh_fits():
            rec.update(_verdict_base(repos[0], pr))
        rounds = agent_rounds(event, repos[0], pr)  # metis-0497: «вернули» лида и взятые отчёты — для шлюза
        if rounds and rounds[0] is not None:
            rec["returned"], rec["reported"] = rounds
    append_record(rec)
    return rec_kind


def _verdict_base(repo, pr):
    """{"base": baseRefName PR} для записи вердикта (metis-0965) или {} — gh не ответил, ответ не тот: «принять» без
    поля base шлюз не засчитывает (base_counts)."""
    got = _gh_json(["pr", "view", str(pr), "-R", repo, "--json", "baseRefName"])
    got = got[0] if isinstance(got, list) and len(got) == 1 and isinstance(got[0], dict) else {}
    base = got.get("baseRefName")
    return {"base": base} if isinstance(base, str) and base else {}


def agent_models(event):
    """Модели сессии argus по её транскрипту (metis-0176): отсортированные значения message.model assistant-записей,
    без «<synthetic>»; [] — моделей в нём нет, None — транскрипта нет или не прочесть. Путь у субагента —
    <папка transcript_path>/<session_id>/subagents/agent-<agent_id>.jsonl, у агента из Workflow — на две подпапки
    глубже, subagents/workflows/<runId>/agent-<agent_id>.jsonl (transcriptSubdir Claude Code, metis-0413); ищется и
    одна подпапка. У главной сессии (agent_id нет) — сам transcript_path. Свой файл субагента не нашёлся — None, а не
    главный transcript_path: он чужой (сессия того, кто позвал argus)."""
    facts = agent_facts(event)
    return None if facts is None else facts[0]


def agent_facts(event):
    """(модели, effort) сессии argus по её транскрипту за один проход (путь — как в agent_models) или None — транскрипта
    нет или не прочесть. Модели — как в agent_models. Effort (metis-1065) — отсортированные значения
    message.output_config.effort записей type "api-request-blob" (запросы Claude Code к API); [] — их нет."""
    fd = _agent_transcript(event)
    if fd is None:
        return None
    models, efforts = set(), set()
    with os.fdopen(fd, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            blob = '"api-request-blob"' in line and '"output_config"' in line
            if '"assistant"' not in line and not blob:
                continue
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            kind = entry.get("type") if isinstance(entry, dict) else None
            msg = entry.get("message") if kind in ("assistant", "api-request-blob") else None
            if not isinstance(msg, dict):
                continue
            if kind == "assistant":
                model = msg.get("model")
                if isinstance(model, str) and model.strip() and model != "<synthetic>":
                    models.add(model.strip().lower())
                continue
            effort = msg.get("output_config").get("effort") if isinstance(msg.get("output_config"), dict) else None
            if isinstance(effort, str) and effort.strip():
                efforts.add(effort.strip().lower())
    return sorted(models), sorted(efforts)


def _agent_transcript(event):
    """Открытый на чтение транскрипт argus (дескриптор, O_NOFOLLOW) по входу хука — путь, как в agent_models; None —
    не найден или не открыть."""
    tp, sid, aid = (event.get(k) for k in ("transcript_path", "session_id", "agent_id"))
    if not isinstance(tp, str) or not os.path.isabs(tp):
        return None
    if aid:
        if not (isinstance(aid, str) and isinstance(sid, str) and SEGMENT_ID.fullmatch(aid)
                and SEGMENT_ID.fullmatch(sid)):
            return None
        base, name = os.path.join(os.path.dirname(tp), sid, "subagents"), f"agent-{aid}.jsonl"
        paths = [os.path.join(base, name)] + [p for sub in (("*",), ("*", "*")) for p in
                                              sorted(glob.glob(os.path.join(glob.escape(base), *sub, name)))]
    else:
        paths = [tp]
    for path in paths:
        try:
            return os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        except OSError:
            continue
    return None


def _commission(entry):
    """Текст поручения лида в записи транскрипта субагента или None: запись user со строкой — первое поручение (не
    isMeta) или сообщение лида по ходу работы (origin.kind coordinator, SendMessage). Уведомления о задачах
    (task-notification), результаты инструментов (content — список) и записи самого argus — не поручение."""
    msg = entry.get("message") if entry.get("type") == "user" else None
    text = msg.get("content") if isinstance(msg, dict) else None
    if not isinstance(text, str):
        return None
    origin = entry.get("origin") if isinstance(entry.get("origin"), dict) else {}
    if origin.get("kind") == "coordinator" or (not entry.get("isMeta") and not origin.get("kind")):
        return text
    return None


def agent_rounds(event, repo, pr):
    """Поле «вернули» и взятые отчёты argus-субагента по его транскрипту (metis-0497, Д1 ревью PR #149 r2: поле —
    слово лида, а не факт продолжения) → (returned, reported) или None (не субагент, транскрипта нет).
    returned — пары agent8/сессия8 из последнего «вернули: …» в поручениях (_commission): сообщение лида по ходу
    круга без поля повторный круг не отменяет; None — поля нет ни в одном поручении (свежий argus, полный круг). «нет…»
    в начале поля — пар нет ([]); «вернули: …» внутри «…» той же строки — цитата: пар не даёт и поле не заменяет, а если
    кроме цитат поля нет — [] (повторный круг, строже, а не None) (metis-1018). reported — пары успешных `pantheon review report <repo> <pr> <пара>` argus (результат без
    is_error, metis-0602: новый argus взял отчёт вернувшего — его Б он видел)."""
    if not event.get("agent_id"):
        return None
    fd = _agent_transcript(event)
    if fd is None:
        return None
    field, cited, asked, done = None, False, {}, []
    with os.fdopen(fd, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if not isinstance(entry, dict):
                continue
            text = _commission(entry) or ""
            for m in RETURNED_FIELD.finditer(text):
                head = text[text.rfind("\n", 0, m.start()) + 1:m.start()]
                if head.count("«") > head.count("»"):
                    cited = True
                else:
                    field = m.group(1)
            msg = entry.get("message")
            blocks = msg.get("content") if isinstance(msg, dict) else None
            for b in blocks if isinstance(blocks, list) else ():
                if not isinstance(b, dict):
                    continue
                if entry.get("type") == "assistant" and b.get("type") == "tool_use" and b.get("name") == "Bash":
                    pair = _report_pair(b.get("input"), repo, pr)
                    if pair:
                        asked[b.get("id")] = pair
                elif entry.get("type") == "user" and b.get("type") == "tool_result" and not b.get("is_error") \
                        and b.get("tool_use_id") in asked:
                    # фоновый запуск (Д5 argus #382): результат — о запуске, а не итог; отчёт не засчитан
                    res = entry.get("toolUseResult")
                    if not (isinstance(res, dict) and _bg_id(res)):
                        done.append(asked.pop(b.get("tool_use_id")))
    if field is None:
        returned = [] if cited else None
    elif NO_RETURNS.match(field):
        returned = []
    else:
        returned = sorted({m.group(0).lower() for m in RETURNED_PAIRS.finditer(field)})
    return returned, sorted(set(done))


def _report_pair(tool_input, repo, pr):
    """Пара из `pantheon review report <repo> <pr> <пара> [--out П|--out=П] [перенаправление]` в вызове Bash argus →
    строка в нижнем регистре или None (не тот вызов, фон, не та пара). Разбор — как у review_report (lib/review.py):
    --out один раз и с путём; пара — 4–64 hex, как REVIEW_AGENT (Д2 argus #382). Фон (run_in_background) — None:
    его результат приходит при запуске, а не по итогу (Д5)."""
    if not isinstance(tool_input, dict) or tool_input.get("run_in_background"):
        return None
    cmd = tool_input.get("command")
    words = simple_review(REPORT_TAIL.sub("", cmd) if isinstance(cmd, str) else None) or []
    if words[1:2] != ["report"]:
        return None
    pos, outs, i = [], 0, 2
    while i < len(words):
        w = words[i]
        if w == "--out" or w.startswith("--out="):
            outs += 1
            path = w[6:] if w.startswith("--out=") else (words[i + 1] if i + 1 < len(words) else "")
            i += 1 if w.startswith("--out=") else 2
            if not path or path.startswith("--") or outs > 1:
                return None
            continue
        pos.append(w)
        i += 1
    if len(pos) != 3 or pos[0].lower() != str(repo).lower() or pos[1] != str(pr) or not RETURNED_PAIR.fullmatch(pos[2]):
        return None
    return pos[2].lower()


def opus_problem(rec):
    """Почему «принять» в защитах не засчитан (metis-0176), или None — засчитан: ran начинается с «модель:
    claude-opus», а если в записи есть модели из транскрипта — все они claude-opus и среди них модель из ran (тот же
    ID или он с датой: claude-opus-4-1 и claude-opus-4-1-20250805). Транскрипт найден, а моделей нет ("models": []) —
    не засчитан с причиной NO_MODELS (metis-0413). Транскрипта нет (models_note), а запись от субагента (agent_id
    есть) — не засчитан с причиной NO_AGENT_TRANSCRIPT (metis-0489): его файл должен быть, и «нет» — смена раскладки
    Claude Code или сбой, а не повод судить по --ran. Так и у записей с прежней пометкой NO_TRANSCRIPT."""
    ran = rec["checklist"]["ran"]
    if not OPUS_RAN.match(ran):
        return "по --ran"
    if "models" not in rec:
        if rec.get("models_note") and rec["by"].get("agent_id"):
            return NO_AGENT_TRANSCRIPT
        return None  # главная сессия argus без транскрипта или запись до metis-0176 (пометки нет) — судим по ran
    seen = rec["models"]
    if seen == []:
        return NO_MODELS  # metis-0413: транскрипт без моделей не равен «транскрипта нет»
    if not isinstance(seen, list) or not seen or not all(isinstance(m, str) for m in seen):
        return "модели транскрипта не разобрать"
    if not all(m.startswith("claude-opus") for m in seen):
        return f"по транскрипту argus — {', '.join(seen)}"
    said = RAN_MODEL.match(ran)
    said = said.group(1).lower() if said else ""
    if not any(re.fullmatch(re.escape(said) + r"(-\d{8})?", m) for m in seen):
        return f"в --ran {said or '?'}, а по транскрипту argus — {', '.join(seen)}"
    return None


def review_problem(role, args, cmd="", background=False):
    """PreToolUse: `pantheon review test|accept|reject|talos …`, после которой записи не будет, — сразу отказ, чем
    команда пройдёт, а запись не появится: в фоне, не простой командой, не той ролью, с плохими аргументами.
    args — слова после pantheon, cmd — вся команда Bash, background — run_in_background."""
    if len(args) < 2 or args[0] != "review" or (args[1] != "test" and args[1] not in REVIEW_KINDS):
        return None
    kind = args[1]
    if background:
        return (f"`pantheon review {kind}` в фоне (run_in_background) записи не даст: фоновую команду хук видит при "
                "запуске, а не по итогу. Запусти без фона — запись делается по итогу команды.")
    if kind == "accept" and UNFILLED_ID.search(cmd or ""):  # раньше NOT_SIMPLE: в «<ID>» есть < и >
        return f"«принять» не записан: {UNFILLED_ID_HINT}. Записи не будет."
    if NOT_SIMPLE.search(cmd or ""):
        return (f"`pantheon review {kind}` — только отдельной простой командой, без `;`, `|`, `&`, `<`, `>`, `$(`, "
                "обратных кавычек и переводов строки: иначе код выхода был бы не от тестов, и запись не сделается.")
    if kind == "test":
        why = empty_test_problem(args[3:]) if len(args) >= 4 and args[2] == "--" else None
        why = why or vanishing_test_problem(cmd)
        return f"{why}. Записи не будет." if why else None
    need = REVIEW_KINDS[kind]
    if role != need:
        return (f"`pantheon review {kind}` записывает только {need}: хук guard пишет вердикт по роли, у роли "
                f"«{role or 'субагент'}» записи не будет. Позови {need} — он проверит и запишет сам.")
    _, _, why = verdict_parse(kind, args[2:])
    return f"{why}. Записи не будет." if why else None


# --- запор gh pr merge ------------------------------------------------------------------------------------------

def _alert_ok(repo, pr):
    """Строка «что ушло» в ~/ai/pantheon/alerts.md: `YYYY-MM-DD HH:MM · кто · текст` со ссылкой owner/repo#N и
    словом «откат». Правдивость строки guard не проверяет."""
    try:
        fd = os.open(os.path.join(G.PANTHEON, "alerts.md"), os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(fd, encoding="utf-8", errors="replace") as fh:
            lines = fh.read().splitlines()
    except OSError:
        return False
    ref = re.compile(r"(?<![\w.-])" + re.escape(repo) + "#" + str(pr) + r"(?!\d)", re.I)
    head = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2} · ")
    return any(head.match(ln) and ref.search(ln) and "откат" in ln.lower() for ln in lines)


GH_MARGIN = 1.5  # metis-1146: запас до срока хука на отказ шлюза после gh
GH_MIN = 0.5  # metis-1146: срок короче — gh не запускаем, вызов не уложился
_GH_LATE = None  # metis-1146: список вызовов gh, не уложившихся в срок хука, — только внутри _gh_in_time


def _gh_budget(timeout):
    """Срок вызова gh внутри шлюза (metis-1146): не дольше остатка DEADLINE хука минус GH_MARGIN; None — не
    уложится. Вне _gh_in_time (запись, push) и без таймера — timeout как есть."""
    left = _hook_left()
    if _GH_LATE is None or not left:
        return timeout
    t = min(timeout, left - GH_MARGIN)
    return t if t >= GH_MIN else None


def _gh_proc(args, timeout=GH_TIMEOUT):
    """subprocess.run gh без GH_REPO/GH_HOST со сроком из _gh_budget; None — не уложился в срок или сбой запуска.
    Не уложившийся вызов шлюза пишется в _GH_LATE: _gh_in_time тогда откажет (metis-1146)."""
    timeout = _gh_budget(timeout)
    env = {k: v for k, v in os.environ.items() if k not in ("GH_REPO", "GH_HOST")}
    try:
        if timeout is None:
            raise subprocess.TimeoutExpired(["gh"] + args, 0)
        return subprocess.run(["gh"] + args, capture_output=True, text=True, timeout=timeout, env=env)
    except subprocess.TimeoutExpired:
        if _GH_LATE is not None:
            _GH_LATE.append(" ".join(args[:2]))
        return None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def _gh_in_time(fn, *a, **kw):
    """fn (решение шлюза) со сроком gh из остатка DEADLINE хука (metis-1146). Хоть один вызов gh не уложился —
    отказ «GitHub не ответил вовремя», даже если fn пропустил бы: без ответа GitHub шлюз закрыт."""
    global _GH_LATE
    _GH_LATE = []
    try:
        why = fn(*a, **kw)
        late = list(_GH_LATE)
    finally:
        _GH_LATE = None
    if not late:
        return why
    return (f"GitHub не ответил вовремя (gh {', gh '.join(late)}): шлюз не уложился в срок хука guard и без "
            f"ответа GitHub не пускает — повтори слияние через минуту. Что ещё не сверено: {why or 'ничего'}")


def _gh_json(args, timeout=GH_TIMEOUT):
    """Вывод gh как список JSON-значений подряд (--paginate склеивает страницы: `[..][..]` или объекты по строкам);
    None — сбой gh или неразборный ответ. timeout — срок gh, с (решение шлюза при заявке — короче, metis-1181)."""
    try:
        r = _gh_proc(args, timeout)
        if r is None or r.returncode != 0:
            return None
        dec, text, pos, out = json.JSONDecoder(), r.stdout, 0, []
        while True:
            while pos < len(text) and text[pos].isspace():
                pos += 1
            if pos >= len(text):
                return out
            val, pos = dec.raw_decode(text, pos)
            if isinstance(val, list):
                out.extend(val)
            else:
                out.append(val)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def _gh_timed(args, timeout):
    """_gh_json со сроком timeout; срок по умолчанию — прежний вызов с одним аргументом (его подменяют тесты)."""
    return _gh_json(args) if timeout == GH_TIMEOUT else _gh_json(args, timeout)


def _is_core(path, core_files):
    """Ядро (metis-0092, решение владельца 15.10): папки CORE_DIR целиком без учёта регистра и отдельные файлы вне них."""
    p = posixpath.normpath(path.strip("/") or ".").strip("/").casefold()  # ./, //, a/../b (metis-0194)
    return p in core_files or any(p == d or p.startswith(d + "/") for d in CORE_DIR)


# Сборка окон в pantheon.py — тоже ядро (metis-0404, «да» владельца 27.10): sandbox_build пишет settings/<окно>.json —
# песочницу, permissions и env окон ролей. Признак — не весь файл, а то, от чего зависит записанное: функции
# SANDBOX_BUILD_ROOTS (сборка, её вызов с папками и лидами из реестра, файл запуска окна, запуск окна — metis-0951) и всё, на что они ссылаются по
# именам, транзитивно в пределах файла (role_settings, JOB_ROLES, SANDBOX_DOMAINS…). Правка — инструкция верхнего уровня
# с другим AST (комментарии не в счёт), которая задаёт или меняет такое имя: def и class — своё имя, global, запись в
# элемент или поле, метод-мутатор; прочие инструкции — все свои имена. Файл до и после — из git папки слияния
# (merge-base PR и head, как у переноса «принять»). Имена сборки — объединение замыканий на merge-base, head, base PR
# и живой вершине ветки base (gh api …/git/ref/heads/<base>): соседний PR, слитый в base после ответвления, мог
# добавить в сборку вызов функции, которую правит этот PR (ревью argus-b PR #160, Б1). Не получить, не разобрать, нет
# корня, файл переименован или в другом регистре — ядро. Вне признака: обращения по строке (getattr, globals()),
# псевдоним изменяемого значения (env = os.environ), os.putenv, другие файлы (window_rules.py — в CORE_FILES)
SANDBOX_BUILD_FILE = "plugins/pantheon/lib/pantheon.py"
SANDBOX_BUILD_ROOTS = ("sandbox_build", "domains_build", "run_settings", "window_launch")
# Запуск окон с --settings (metis-0552, Д2 argus-160b): продолжение сессии _resume_session и окна задач расписания
# parse_command собирают argv `claude … --settings <окно>`; без --settings окно ушло бы без песочницы. Мелкие корни
# защит запуска (Б1 и Б2 argus PR #394): флаги claude со значением CLAUDE_VALUE_FLAGS, окно задачи
# job_window_problem, отказ в запуске из папки с allow cwd_allow_problems, снятие роли у дочерних claude claude_env и
# ROLE_ENV (metis-0321), цель pantheon start start_target и окно её --settings direction_target, живые копии окна
# live_copies, их остановка stop_copies, список сессий agents_all; помощники запуска окон из sessions.py: отказ без
# окна window_missing и no_window_reason, снятие прежних копий rm_previous, текст старта push_text, замок имени lock.
# Все они идут с тем же полным замыканием, что SANDBOX_BUILD_ROOTS, без барьеров: в ядре и то, что они зовут и
# читают (NO_WINDOW, TICK_SUBCOMMANDS — Б1 и Б2 argus R3-2). metis-0550 убирает только ложные связи: MODULE_CALLS
# и локальные имена функций (_def_names); корни и данные модуля — все
LAUNCH_ROOTS = ("_resume_session", "parse_command", "CLAUDE_VALUE_FLAGS", "ROLE_ENV", "job_window_problem",
                "cwd_allow_problems", "claude_env", "start_target", "direction_target", "live_copies", "stop_copies",
                "agents_all", "window_missing", "no_window_reason", "rm_previous", "push_text", "lock",
                # metis-0550: их зовёт запуск из других файлов — sessions.py (загрузчики night_mod и watch_mod, тревога
                # вкладки alert_fold и alert_fold_clear), qmd.py, plugins.py, mcp_report.py для сборки и старта; прежде
                # они попадали в замыкание только через os.remove
                "night_mod", "watch_mod", "alert_fold", "alert_fold_clear", "moved_mod", "_memory_pressure_direct",
                "project_tools_cmd",
                # запуск по расписанию: launch поднимает процесс run-job, а run_job и run_direction_job (jobs.py) берут
                # отсюда вид задачи, окно направления и недельный потолок. Полноту по sessions.py и jobs.py сверяет
                # t_core_launch_names в test_merge_gate_sandbox
                "launch", "direction_job", "direction_job_problem", "job_cap_hold",
                # metis-1003: их берут через P. вызывающие корни sessions.py (SESSIONS_CALLERS)
                "browser_mod", "lead_session", "maintenance_active")
# Ворота, а не запуск (metis-0550): личная роль не получает hooks, settings, mcpServers и permissionMode и ставится
# только по галочке владельца; direction_gate — ворота нового направления, «да» владельца в них подтверждает
# owner_approved. Прежде — в ядре через os.remove
GATE_ROOTS = ("ROLE_HEAD_DENY", "role_head_problem", "role_static_gate", "role_apply", "owner_approved",
              "direction_gate")
# Корни, которых может ещё не быть в файле: запуск окна window_launch (metis-0951) приходит отдельным PR, в старых
# версиях файла нет части корней запуска. Нет его в версии — замыкание идёт по остальным корням; появился, пропал или
# изменился — правка его имени, ядро. Без остальных корней — по-прежнему None (ядро)
SANDBOX_BUILD_OPTIONAL = frozenset({"window_launch", *LAUNCH_ROOTS, *GATE_ROOTS})
SESSIONS_FILE = "plugins/pantheon/lib/sessions.py"
# Запуск окон в sessions.py (metis-0552): _start_session, _fresh_start и start собирают argv `claude … --settings
# <окно>`, fresh_target даёт _fresh_start окно цели (Д1 обоих argus PR #394). Замыкание полное, как у pantheon.py;
# fresh_target может не быть в версии — пропажа в одной версии — правка имени, ядро. Вызывающие эти корни
# resume_session, fresh_start, wake_hestia, wake_lead — тоже корни (metis-1003): подменённый в них запуск или прямой argv
# claude без --settings шлюз иначе не видел бы; их тоже может не быть
SESSIONS_CALLERS = ("resume_session", "fresh_start", "wake_hestia", "wake_lead")
SESSIONS_ROOTS = ("_start_session", "_fresh_start", "start", "fresh_target", *SESSIONS_CALLERS)
# файл → (корни замыкания, корни, которых может не быть). Один признак на шлюз, окно Touch ID merge.py и доску
# autoclose.py (metis-0551) — sandbox_build_changes по каждому файлу
BUILD_ROOTS = {SANDBOX_BUILD_FILE: ((*SANDBOX_BUILD_ROOTS, *LAUNCH_ROOTS, *GATE_ROOTS), SANDBOX_BUILD_OPTIONAL),
               SESSIONS_FILE: (SESSIONS_ROOTS, frozenset({"fresh_target", *SESSIONS_CALLERS}))}
MUTATORS = frozenset({"append", "extend", "insert", "update", "setdefault", "pop", "popitem", "remove", "clear", "add",
                      "discard", "sort", "reverse", "__setitem__", "__delitem__", "__iadd__", "__ior__"})
# Функции модулей, чьё имя совпало с методом-мутатором (metis-0550): `os.remove(файл)` модуль os не меняет, а связывал
# через имя os каждую удаляющую файл функцию со сборкой. Запись в os.environ, os.path, sys.path, sys.modules — по-прежнему
# изменение модуля: окна наследуют окружение процесса, такая функция — ядро
MODULE_CALLS = frozenset({("os", "remove")})
_DEFS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


def _base_name(n):
    """Имя в основании a.b[c].d — или None."""
    while isinstance(n, (ast.Attribute, ast.Subscript)):
        n = n.value
    return n.id if isinstance(n, ast.Name) else None


def _mutated(node):
    """Имена, которые node меняет на месте: global/nonlocal, запись и del в элемент или поле, метод-мутатор."""
    out = set()
    for n in ast.walk(node):
        if isinstance(n, (ast.Global, ast.Nonlocal)):
            out.update(n.names)
        elif isinstance(n, (ast.Attribute, ast.Subscript)) and isinstance(n.ctx, (ast.Store, ast.Del)):
            out.add(_base_name(n))
        elif isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr in MUTATORS \
                and not (isinstance(n.func.value, ast.Name) and (n.func.value.id, n.func.attr) in MODULE_CALLS):
            out.add(_base_name(n.func.value))
    out.discard(None)
    return out


def _all_names(node):
    """Все имена в node: Name, имена def и class, import."""
    out = set()
    for n in ast.walk(node):
        if isinstance(n, ast.Name):
            out.add(n.id)
        elif isinstance(n, _DEFS):
            out.add(n.name)
        elif isinstance(n, ast.alias):
            out.add((n.asname or n.name).split(".")[0])
    return out


def _def_names(st, tables):
    """Имена модуля, от которых зависит инструкция верхнего уровня st. У функции — имена заголовка (декораторы,
    значения по умолчанию, аннотации) и глобальные имена тела и вложенных областей по symtable: локальная переменная
    `check` не тянет в сборку функцию модуля check (metis-0550). Не функция, класс внутри, нет её таблицы или их две
    в tables ((имя, строка) → таблицы) — все имена, как _all_names."""
    found = tables.get((st.name, st.lineno), []) if isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef)) else []
    if len(found) != 1 or any(isinstance(n, ast.ClassDef) for n in ast.walk(st)):
        return _all_names(st)
    out, todo = {st.name}, list(found)
    for field, value in ast.iter_fields(st):
        if field != "body":
            for n in value if isinstance(value, list) else [value]:
                out |= _all_names(n) if isinstance(n, ast.AST) else set()
    while todo:
        t = todo.pop()
        out |= {s.get_name() for s in t.get_symbols() if s.is_global()}
        todo.extend(t.get_children())
    return out


def _touched(st, data):
    """Имена, которые задаёт или меняет инструкция верхнего уровня st; data — имена данных модуля (у def и class
    засчитывается изменение только их, а не своих локальных переменных)."""
    if isinstance(st, _DEFS):
        return {st.name} | (_mutated(st) & data)
    if isinstance(st, (ast.Assign, ast.AnnAssign, ast.AugAssign, ast.Delete)):
        targets = st.targets if isinstance(st, (ast.Assign, ast.Delete)) else [st.target]
        out = _mutated(st)
        for t in targets:
            out |= {n.id for n in ast.walk(t) if isinstance(n, ast.Name) and isinstance(n.ctx, (ast.Store, ast.Del))}
        return out
    # import, выражение, if/try/for/with верхнего уровня: что в них присваивается, объявляется и меняется на месте
    out = _mutated(st)
    for n in ast.walk(st):
        if isinstance(n, ast.Name) and isinstance(n.ctx, (ast.Store, ast.Del)):
            out.add(n.id)
        elif isinstance(n, _DEFS):
            out.add(n.name)
        elif isinstance(n, ast.alias):
            out.add((n.asname or n.name).split(".")[0])
    return out


def _defs_closure(src, path=SANDBOX_BUILD_FILE):
    """Исходник файла path → (имя → дампы его инструкций по порядку, замыкание корней BUILD_ROOTS[path]) или None: не
    разобрать, нет обязательного корня функцией верхнего уровня."""
    roots, optional = BUILD_ROOTS[path]
    try:
        tree = ast.parse(src)
        top = symtable.symtable(src, path, "exec")
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return None
    tables = {}
    for t in top.get_children():
        tables.setdefault((t.get_name(), t.get_lineno()), []).append(t)
    defs, dumps = {}, {}
    data = set()
    for st in tree.body:
        if not isinstance(st, _DEFS):
            data |= _touched(st, set())
    for st in tree.body:
        for name in _touched(st, data):
            defs.setdefault(name, []).append(st)
    if not all(any(isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef)) and st.name == r for st in tree.body)
               for r in roots if r not in optional):
        return None
    seen, todo = set(), list(roots)
    while todo:
        name = todo.pop()
        if name in seen or name not in defs:
            continue
        seen.add(name)
        for st in defs[name]:
            todo.extend(_def_names(st, tables))
    memo = {id(st): ast.dump(st) for st in tree.body}
    for name, sts in defs.items():
        dumps[name] = [memo[id(st)] for st in sts]
    return dumps, seen


def sandbox_build_changes(old, new, *tips, path=SANDBOX_BUILD_FILE):
    """Исходники файла path из BUILD_ROOTS (pantheon.py, sessions.py) до и после → имена сборки и запуска окон, которые
    PR задевает (отсортированы), или None — не разобрать или нет корня: тогда ядро. tips — исходники на вершинах base:
    их замыкания тоже в счёт (Б1 PR #160 — в base после ответвления PR сборка стала звать функцию, которую PR правит)."""
    a, b = _defs_closure(old, path), _defs_closure(new, path)
    more = [_defs_closure(t, path) for t in tips]
    if a is None or b is None or any(c is None for c in more):
        return None
    names = a[1] | b[1]
    for c in more:
        names |= c[1]
    return sorted(n for n in names if a[0].get(n, []) != b[0].get(n, []))


def _blob(gd, rev, path):
    """Текст обычного файла path в коммите rev из git gd или None (нет, ссылка, подмодуль, не UTF-8, сбой)."""
    out = _git_bytes(gd, "ls-tree", "-z", rev, "--", path)
    m = re.fullmatch(rb"(100644|100755) blob ([0-9a-f]{40,64})\t([^\0]*)\0", out or b"")
    if not m or m.group(3) != path.encode():
        return None
    raw = _git_bytes(gd, "cat-file", "blob", m.group(2).decode())
    try:
        return raw.decode("utf-8") if raw is not None else None
    except UnicodeDecodeError:
        return None


BRANCH_RE = re.compile(r"(?!.*\.\.)(?!/)(?!.*//)[A-Za-z0-9._/-]{1,200}(?<![/.])")


def _base_tip(repo, branch, memo=None, timeout=GH_TIMEOUT):
    """Живая вершина ветки branch в repo (gh api …/git/ref/heads/<branch>) — SHA коммита или None (сбой gh, не та
    ветка, не коммит, имя ветки не по формату). memo — словарь одного шлюза (metis-0974): вершина спрашивается у gh
    один раз и для переноса «принять», и для сборки окон; сбой (None) тоже запоминается — второй запрос не пустит
    то, чему отказал первый. timeout — срок gh (_gh_json)."""
    if memo is not None:
        if (repo, branch) not in memo:
            memo[(repo, branch)] = _base_tip(repo, branch, timeout=timeout)
        return memo[(repo, branch)]
    if not isinstance(branch, str) or not BRANCH_RE.fullmatch(branch):
        return None
    got = _gh_timed(["api", f"repos/{repo}/git/ref/heads/{branch}"], timeout)
    ref = got[0] if isinstance(got, list) and len(got) == 1 and isinstance(got[0], dict) else {}
    obj = ref.get("object") if isinstance(ref.get("object"), dict) else {}
    sha = obj.get("sha")
    if ref.get("ref") != "refs/heads/" + branch or obj.get("type") != "commit" or not isinstance(sha, str) \
            or not SHA_RE.fullmatch(sha.lower()):
        return None
    return sha.lower()


def _sandbox_problem(cwd, repo, base, sha, branch=None, tip_memo=None, path=SANDBOX_BUILD_FILE):
    """PR правит файл path из BUILD_ROOTS (pantheon.py, sessions.py): ядро ли это (metis-0404, 0552) — текст для списка задетого ядра или None (сборку окон не
    задевает). base — baseRefOid, branch — baseRefName: замыкание берётся и на живой вершине ветки (Б1 PR #160);
    tip_memo — память вершин шлюза (_base_tip, metis-0974)."""
    gd, why = _carry_git(cwd, repo, base)
    if gd is None:
        return f"{path} (сборку окон не проверить: {why})"
    if _git_bytes(gd, "cat-file", "-e", sha + "^{commit}") is None:
        return f"{path} (сборку окон не проверить: коммита {sha[:12]} нет в git папки — сделай git fetch)"
    out = _git_bytes(gd, "merge-base", "--all", base.lower(), sha)
    mbs = out.split() if out is not None else []
    if len(mbs) != 1:
        return f"{path} (сборку окон не проверить: у {sha[:12]} и base PR нет единственной merge-base)"
    tip = _base_tip(repo, branch, tip_memo)
    if tip is None:
        return f"{path} (сборку окон не проверить: вершину ветки base PR ({branch}) не получить от gh)"
    if _git_bytes(gd, "cat-file", "-e", tip + "^{commit}") is None:
        return f"{path} (сборку окон не проверить: вершины base {tip[:12]} нет в git папки — сделай " \
               f"git fetch)"
    mb = mbs[0].decode("ascii", "replace")
    old, new = _blob(gd, mb, path), _blob(gd, sha, path)
    tips = [_blob(gd, r, path) for r in dict.fromkeys((base.lower(), tip)) if r != mb]
    ok = old is not None and new is not None and all(t is not None for t in tips)
    got = sandbox_build_changes(old, new, *tips, path=path) if ok else None
    if got is None:
        return f"{path} (сборку окон не проверить: файла нет до или после, не разобрать или нет " \
               f"{'/'.join(r for r in BUILD_ROOTS[path][0] if r not in BUILD_ROOTS[path][1])})"
    if got:
        shown = ", ".join(got[:8]) + (f" и ещё {len(got) - 8}" if len(got) > 8 else "")
        return f"{path} (сборка окон: {shown})"
    return None


# isCrossRepository, headRepository, headRefName — голова PR из форка для ci_fork (metis-0649)
PR_VIEW_FIELDS = ("headRefOid,baseRefOid,baseRefName,changedFiles,statusCheckRollup,isCrossRepository,headRepository,"
                  "headRefName")


def _pr_view(repo, pr, timeout=GH_TIMEOUT):
    """Один gh pr view на шлюз — и для Д3, и для проверок GitHub (таймаут хука 10 с): словарь или None (сбой).
    timeout — срок gh (_gh_json)."""
    got = _gh_timed(["pr", "view", str(pr), "-R", repo, "--json", PR_VIEW_FIELDS], timeout)
    data = got[0] if isinstance(got, list) and len(got) == 1 else None
    return data if isinstance(data, dict) else None


def _pr_files(repo, pr):
    """Файлы PR из REST pulls/N/files (status, previous_filename, patch) — список или None (сбой gh)."""
    return _gh_json(["api", f"repos/{repo}/pulls/{pr}/files?per_page=100", "--paginate", "--jq", ".[]"])


def _pr_paths(files, count):
    """Пути ответа _pr_files (filename и previous_filename) или None — список не получен, не из записей, путь не
    строка или записей не столько, сколько changedFiles (count) у gh pr view (metis-1306)."""
    if not isinstance(files, list) or not all(isinstance(f, dict) for f in files) or not isinstance(count, int) \
            or isinstance(count, bool) or len(files) != count:
        return None
    paths = [f.get(k) for f in files for k in ("filename", "previous_filename") if f.get(k) is not None]
    return paths if all(isinstance(p, str) for p in paths) else None


_FETCH = object()  # _core_problem без files: список запросить здесь


def _core_problem(repo, pr, sha, data, files=_FETCH, cwd=None, tip_memo=None):
    """Д3: PR защит, который задевает ядро, ждёт слияния владельцем. data — ответ _pr_view. Файлы — из REST
    pulls/N/files (там есть status и previous_filename: переименование ядра не прячет старый путь); files — уже
    полученный ответ _pr_files, в том числе None (сбой gh — отказ, без второго запроса: argus-b PR #153 Б1), без
    него — запрос здесь. Список файлов неполон, PR на другом коммите — тоже отказ. tip_memo — память вершин base шлюза
    (metis-0974)."""
    count, head = data.get("changedFiles"), data.get("headRefOid")
    if files is _FETCH:
        files = _pr_files(repo, pr)
    paths = None
    if isinstance(files, list) and all(isinstance(f, dict) for f in files):
        paths = []
        for f in files:
            paths.append(f.get("filename"))
            if f.get("previous_filename") is not None:
                paths.append(f.get("previous_filename"))
    if paths is None or not all(isinstance(p, str) for p in paths) or not isinstance(count, int) \
            or isinstance(count, bool) or len(files) != count:
        return f"{MERGE_CORE}: список файлов PR не получен или неполон, ядро не проверить"
    if not isinstance(head, str) or head.lower() != sha:
        return f"{MERGE_CORE}: PR сейчас на другом коммите ({head}), а не на {sha}"
    core = {c.casefold() for c in CORE_FILES}
    hit = [p for p in paths if _is_core(p, core)]
    # сборка окон в pantheon.py (metis-0404) и запуск окон в sessions.py (metis-0552): ядро, если PR задевает их имена;
    # переименование и другой регистр — ядро
    norm = [p.strip("/").casefold() for p in paths]
    while any(p.startswith("./") for p in norm):
        norm = [p[2:].lstrip("/") if p.startswith("./") else p for p in norm]
    for path in BUILD_ROOTS:
        if path not in norm:
            continue
        own = [f for f in files if path in [str(n).strip("/").casefold().lstrip("./")
                                            for n in (f.get("filename"), f.get("previous_filename"))]]
        if len(own) != 1 or own[0].get("filename") != path or own[0].get("previous_filename") is not None:
            hit.append(f"{path} (переименован, удалён, добавлен или путь в другом регистре)")
        else:
            why = _sandbox_problem(cwd, repo, data.get("baseRefOid"), sha, data.get("baseRefName"), tip_memo, path)
            if why:
                hit.append(why)
    if hit:
        return f"{MERGE_CORE_HIT}{', '.join(hit)}"
    return None


# номер версии плагина поднимает workflow release на main после слияния (metis-0512, вариант Б): PR его не трогает,
# иначе соседние PR конфликтуют в plugin.json после каждого слияния. Отказ — и с Touch ID владельца: коммиты выпуска
# Action идут в main мимо PR, а номер в PR — всегда ошибка автора
PLUGIN_MANIFEST_RE = re.compile(r"plugins/[^/]+/\.claude-plugin/plugin\.json")
RELEASES_FILE = ".claude-plugin/releases.json"
JSON_STR_RE = re.compile(r'"(?:[^"\\]|\\.)*"')
MERGE_VERSION = ("номер версии поднимает workflow release на main после слияния (metis-0512): убери из PR правку "
                 "version в plugin.json и файл .claude-plugin/releases.json; новый коммит — новые записи тестов и argus")


def _touches_version(patch):
    """В строках +/- патча есть JSON-строка "version" (и с \\u-экранированием, без учёта регистра) — True."""
    for line in patch.splitlines():
        if line[:1] not in ("+", "-"):
            continue
        for m in JSON_STR_RE.finditer(line[1:]):
            try:
                val = json.loads(m.group(0))
            except ValueError:
                return True  # строку не разобрать — считаем правкой номера
            if isinstance(val, str) and val.strip().casefold() == "version":
                return True
    return False


def _version_problem(files):
    """metis-0512: PR правит version в plugins/*/.claude-plugin/plugin.json или трогает .claude-plugin/releases.json —
    текст отказа, иначе None. files — ответ _pr_files; сбой и неполный список решает _core_problem. Новый и удалённый
    plugin.json (новый плагин или его удаление) — можно. Патча нет — отказ: правку version не проверить."""
    if not isinstance(files, list):
        return None
    hit = []
    for f in files:
        if not isinstance(f, dict):
            return None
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


def _ui_glob(pat):
    """Шаблон [merge_client_ui] → regex пути: `**/` — ноль и больше папок, `**` — что угодно, `*` и `?` — без «/»."""
    out, i = "", 0
    while i < len(pat):
        if pat.startswith("**/", i):
            out, i = out + "(?:.*/)?", i + 3
        elif pat.startswith("**", i):
            out, i = out + ".*", i + 2
        else:
            out, i = out + {"*": "[^/]*", "?": "[^/]"}.get(pat[i], re.escape(pat[i])), i + 1
    return re.compile(out, re.DOTALL)


def _ui_problem(policy, name, sha, view, files):
    """metis-0906, 0863: нужна ли talos продукту. Пути живого приложения — [merge_client_ui] направления в policy.toml
    владельца (не из head PR): шаблоны, «!шаблон» — исключение (тесты, документы). None — дифф вне этих путей, talos
    не нужна; иначе причина. Без раздела, сбой gh, неполный список, другой head — нужна (как до 0906). Свой шаблон
    без учёта регистра, исключение — с учётом: спорный путь уходит к talos."""
    pats = policy.get("merge_client_ui")
    pats = _str_list(pats.get(name)) if isinstance(pats, dict) and name else None
    if not pats:
        return f"нет [merge_client_ui] {name or '?'} в policy.toml"
    count = view.get("changedFiles") if isinstance(view, dict) else None
    if not isinstance(files, list) or not all(isinstance(f, dict) for f in files) or not isinstance(count, int) \
            or isinstance(count, bool) or len(files) != count:
        return "список файлов PR не получен или неполон"
    if str(view.get("headRefOid") or "").lower() != sha:
        return f"PR сейчас на другом коммите ({view.get('headRefOid')})"
    inc = [_ui_glob(p.strip().casefold()) for p in pats if not p.strip().startswith("!")]
    exc = [_ui_glob(p.strip()[1:]) for p in pats if p.strip().startswith("!")]
    if not inc:  # одни «!шаблоны» — ошибка политики: без путей приложения не решить, что talos не нужна (argus 14.11)
        return f"в [merge_client_ui] {name} нет путей приложения, только исключения"
    hit = []
    for f in files:
        old = f.get("previous_filename")
        for n in [f.get("filename")] + ([old] if old is not None else []):  # переименование: и старый путь
            p = n.strip("/") if isinstance(n, str) else None
            # знак управления в имени (\n, \x00…) — к talos, а не мимо шаблонов (проверка безопасности 14.11)
            if p is None or any(ord(c) < 32 or ord(c) == 127 for c in p) \
                    or any(r.fullmatch(p.casefold()) for r in inc) and not any(r.fullmatch(p) for r in exc):
                hit.append(str(n))
    return f"дифф задевает живое приложение: {', '.join(hit[:5])}" if hit else None


# проверки GitHub на head PR (metis-0297, 0633, 0649). Разбор — ci_verdict, ci_runs, ci_fork и required_checks — один
# код здесь и в plugins/pantheon/lib/merge.py (слияние по Touch ID): плагины ставятся порознь и не импортируют друг
# друга, поэтому текст функций (и ci_billing_ids, ci_billing, ci_job_unstarted, full_tests_record — metis-0655;
# optional_checks, repo_entry — metis-1116; narrow_tests_record, narrow_map_path — metis-1050; ci_full_tests,
# CI_FULL_TESTS — metis-1305; ci_full_files_problem — metis-1306), REQUIRED_CHECKS, OPTIONAL_CHECKS, CI_RUNS_API,
# CI_BILLING, CI_ANNOTATIONS_API, CI_JOBS_API, FULL_TESTS, MAP_HASH_RE, CI_OK, CI_WAIT и CI_NONE совпадает дословно — сверяет
# test_merge (AST)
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

# узкая запись тестов исполнителя (metis-0666, решение владельца 02.11): затронутые PR файлы тестов (--affected,
# карта affected-map) в своей worktree, без очереди heavy — команда для подсказки в отказе «нет записи тестов».
# Основной путь (CI зелёный) засчитывает любую непустую запись tests на SHA, эту тоже; запасной (CI без минут) —
# FULL_TESTS или узкую запись outside с базой SHA, files и map у любого PR (narrow_tests_record, metis-1050; у этой
# команды база — ref, а не SHA, поэтому там она не в счёт). Не в зеркале lib/merge.py: подсказка, а не правило
NARROW_TESTS = {"agent-kit": ("python3.14 -I plugins/pantheon/scripts/run-tests.py -j 3 --affected --base origin/main "
                              "plugins/guard plugins/pantheon plugins/project-tools")}


def narrow_hint(repo):
    """Строка отказа «нет записи тестов» с узкой командой репозитория из NARROW_TESTS; нет строки — пусто."""
    cmd = repo_entry(NARROW_TESTS, repo)
    return (f" Узкая запись (затронутые тесты, своя worktree, без heavy): `pantheon review test -- {cmd}` — она в счёт "
            "только вместе с зелёным CI на этом коммите. CI не запустился из-за лимита минут GitHub — узкая не годится, "
            "нужен полный набор: `pantheon outside test --wait 590`." if cmd else "")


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


# узкая запись на запасном пути (metis-0734, «да» владельца 05.11; с metis-1050 09.11 — и для ядра и пачки):
# затронутые тесты вместо полного набора. Схема — как у дозапуска metis-0735: cmd, files (прогнанные метки), map
# (sha256 карты affected-map.json); база дифф — в самой команде (`--base <SHA>`), второго поля для неё нет.
# narrow_tests_record, narrow_map_path и MAP_HASH_RE — в зеркале lib/merge.py (сверяет test_merge): проход Touch ID
# сверяет базу и карту через GitHub API, git у него нет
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


# дельта мелкой правки проверенного PR (metis-0784, 0669): правка поверх прошлого head P, где уже есть полная запись
# тестов и вердикты argus. Тесты — запись `--affected --base P` на новом head плюс запись на P (цепочка до DELTA_DEPTH
# звеньев), если дельта P..head не задевает файлы шлюза DELTA_GATE_FILES и не длиннее DELTA_MAX_LINES строк. Argus —
# «принять» на P остаётся в силе в шлюзе владельца (lib/merge.py gate), если дельта не задевает ядро и на новом head
# есть «принять» другого argus. Дельта считается только поверх: P — предок head (rebase между кругами её рвёт, тогда
# круг полный). DELTA_* и delta_problem — дословно те же в зеркале lib/merge.py (сверяет test_merge)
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


def _numstat(gd, old, new):
    """git diff --numstat old new (без переименований, внешних диффов и textconv) → [(путь, добавлено, удалено)],
    у двоичного файла числа None; None — сбой git или вывод не по формату."""
    out = _git_bytes(gd, "diff", "--numstat", "-z", "--no-renames", "--no-relative", "--ignore-submodules=none",
                     "--no-ext-diff", "--no-textconv", old, new)
    if out is None or out and not out.endswith(b"\0"):
        return None
    rows = []
    for part in out[:-1].split(b"\0") if out else []:
        bits = part.split(b"\t", 2)
        if len(bits) != 3 or not bits[2]:
            return None
        nums = [int(b) if b.isdigit() else None if b == b"-" else -1 for b in bits[:2]]
        if -1 in nums:
            return None
        rows.append((os.fsdecode(bits[2]), nums[0], nums[1]))
    return rows


def _rename_problem(gd, old, new):
    """Переименование в дельте old..new → DELTA_RENAME, сбой git → почему, иначе None (Д1 argus #420): _numstat
    считает без переименований, а GitHub compare (проход владельца, delta_gh_problem) — с ними; чтобы оба шлюза судили
    одинаково, дельта с переименованием (git diff -M, как status renamed у GitHub) не годится ни там, ни там."""
    out = _git_bytes(gd, "diff", "-z", "--name-only", "--diff-filter=R", "-M", "--no-relative",
                     "--ignore-submodules=none", "--no-ext-diff", old, new)
    if out is None:
        return "дельту с прошлого head не посчитать"
    return DELTA_RENAME if out else None


def _delta_link(gd, sha, base, cover, depth):
    """Узкая запись на sha посчитана от прошлого head base (metis-0784) → None или почему нет: base — предок sha,
    дельта base..sha годится для тестов (delta_problem без core), а base покрыт (cover(base, depth) — запись полного
    набора на base или узкая, годная для base сама, до DELTA_DEPTH звеньев)."""
    if _git_code(gd, "merge-base", "--is-ancestor", base, sha) != (0, b""):
        return "база не предок head — дельтой не засчитать (rebase между кругами: нужен полный круг)"
    why = _rename_problem(gd, base, sha) or delta_problem(_numstat(gd, base, sha))
    if why:
        return why
    if depth <= 0:
        return f"цепочка дельт длиннее {DELTA_DEPTH}"
    return cover(base, depth - 1)


def _narrow_problem(cwd, repo, sha, base_oid, base, mp, tests=None, depth=DELTA_DEPTH, gd=None):
    """Узкая запись (база base, карта mp) годится для head sha PR с base PR base_oid → None или почему нет. Дифф
    раннера — от base: она должна быть единственной merge-base head и base PR (её считает git папки слияния): другая
    база — дифф не тот (ветка от другой ветки, старый origin/main в клоне). Карта — sha256 файла карты в дереве head:
    раннер выбирал файлы по ней, а не по своей старой копии. Git папки — _carry_git (клон repo, полная история).
    tests — записи tests репозитория из журнала: с ними база годится и как прошлый head (дельта, _delta_link,
    metis-0784), если на нём есть запись полного набора или годная узкая. gd — git папки, уже найденный звеном выше
    по цепочке дельт: _carry_git не повторяется на каждом звене (Д3 argus #420)."""
    gd, why = (gd, None) if gd else _carry_git(cwd, repo, base_oid)
    if why:
        return why
    if _git_bytes(gd, "cat-file", "-e", sha + "^{commit}") is None:
        return f"коммита head {sha[:12]} нет в git папки слияния — сделай git fetch"
    out = _git_bytes(gd, "merge-base", "--all", sha, base_oid.lower())
    mbs = out.decode("ascii", "replace").split() if out is not None else []
    if len(mbs) != 1 or not SHA_RE.fullmatch(mbs[0]):
        return f"merge-base head {sha[:12]} и base PR {base_oid[:12]} не одна или не посчитана"
    if mbs[0] != base:
        def cover(prev, left):
            mine = [r for r in tests if r["sha"] == prev]
            if any(full_tests_record(repo, r) for r in mine):
                return None
            whys = [_narrow_problem(cwd, repo, prev, base_oid, *got, tests, left, gd) for r in mine
                    for got in [narrow_tests_record(repo, r)] if got] or [f"на {prev[:12]} нет записи тестов"]
            return None if None in whys else whys[-1]
        delta = _delta_link(gd, sha, base, cover, depth) if tests is not None else ""
        if delta is None:
            return _map_problem(gd, repo, sha, mp)
        return (f"узкий набор посчитан от {base[:12]}, а merge-base head и base PR — {mbs[0][:12]}: дифф не тот (база "
                "не та или origin/main в клоне старый) — сделай git fetch и повтори узкий прогон или прогони полный"
                + (f"; как дельта прошлого head не засчитан: {delta}" if delta else ""))
    return _map_problem(gd, repo, sha, mp)


def _map_problem(gd, repo, sha, mp):
    """Карта узкой записи mp — sha256 файла карты в дереве sha → None или почему нет."""
    path = narrow_map_path(repo)
    blob = _git_bytes(gd, "cat-file", "blob", f"{sha}:{path}") if path else None
    if blob is None:
        return f"карты {path or 'affected-map.json'} нет в дереве head {sha[:12]}"
    if hashlib.sha256(blob).hexdigest() != mp:
        return f"карта в записи не та, что {path} в дереве head {sha[:12]} — повтори узкий прогон на этом коммите"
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


def _has_workflows(repo, sha):
    """Есть ли на коммите папка .github/workflows: True, False (ответ 404) или None (сбой gh или сети)."""
    r = _gh_proc(["api", f"repos/{repo}/contents/.github/workflows?ref={sha}"])
    if r is None:
        return None
    if r.returncode == 0:
        try:
            return bool(json.loads(r.stdout))
        except ValueError:
            return None
    return False if "(HTTP 404)" in (r.stderr or "") else None


def allow(notes):
    """None без предупреждений, иначе Allow(notes) — пропуск с предупреждениями (metis-0633, 0650). Класс Allow живёт
    в guard_rules.py (metis-0330): этот модуль грузится по первому обращению, а guard_rules сверяет isinstance со
    своим классом."""
    return G.allow(notes)


def notes_of(result):
    """Предупреждения пропуска: notes у Allow, у отказа (строка) и None — пусто."""
    return G.notes_of(result)


CI_WATCH = ("ждать — командой вне хука, не моделью: `gh pr checks {pr} -R {repo} --watch` (Bash не в фоне, timeout "
            "до 600000 мс), затем повтори слияние")


def _ci_runs(repo, pr, sha, fork=None):
    """Запуски Actions на head SHA с событием (metis-0633): два GET REST по CI_RUNS_API, список ci_runs или None
    (сбой gh, неразборный ответ); fork — голова PR из форка (ci_fork, metis-0649). Зовётся, только когда у
    репозитория есть обязательные проверки."""
    got = []
    for api in CI_RUNS_API:
        one = _gh_json(["api", api.format(repo=repo, sha=sha)])
        if not (isinstance(one, list) and len(one) == 1):
            return None
        got.append(one[0])
    return ci_runs(got[0], got[1], sha, pr, fork)


def _ci_notes(repo, ids):
    """Аннотации проверок ids (metis-0655): {id: список по CI_ANNOTATIONS_API или None — сбой gh}. Один GET на
    проверку из ci_billing_ids (обязательные красные с аннотациями — у agent-kit не больше двух); пусто —
    запросов нет."""
    return {i: _gh_json(["api", CI_ANNOTATIONS_API.format(repo=repo, id=i)]) for i in ids}


def _ci_jobs(repo, ids):
    """Данные job проверок ids (metis-0655): {id: ответ CI_JOBS_API или None — сбой gh}; id проверки = id job. Один
    GET на проверку из ci_billing_ids; пусто — запросов нет. _gh_json отдаёт значения JSON подряд, а ответ job — один
    объект: не ровно одно значение — None."""
    out = {}
    for i in ids:
        got = _gh_json(["api", CI_JOBS_API.format(repo=repo, id=i)])
        out[i] = got[0] if isinstance(got, list) and len(got) == 1 else None
    return out


def _billing_problem(repo, pr, sha, narrow=None, base_oid=None):
    """Запасной путь (metis-0655, решение владельца 02.11): CI на head не запускался из-за лимита минут или оплаты
    GitHub Actions (ci_billing) — вместо CI засчитывается запись tests на этот SHA и этот репозиторий из журнала
    шлюза (ту же пишет хук guard на `pantheon review test` в любой сессии) с командой полного набора FULL_TESTS
    (full_tests_record). narrow — папка слияния: годится и узкая запись (narrow_tests_record, metis-0734; с
    metis-1050 — и у PR ядра), если её база — merge-base head и base PR base_oid, а карта — из дерева head
    (_narrow_problem), или база — прошлый head с полной или годной узкой записью, а дельта мелкая и не задевает файлы
    шлюза (metis-0784, _delta_link); без папки (narrow None) — только полный набор. Есть — пропуск с предупреждением; нет, журнал не
    читается или у репозитория нет FULL_TESTS — отказ (с командой записи, если она известна). Возврат, как у
    _ci_problem, — (текст отказа или None, предупреждения пропуска)."""
    where = f"{repo}#{pr}@{sha[:12]}"
    cmd = repo_entry(FULL_TESTS, repo)
    if not cmd:
        return (f"CI на {where} не запускался (лимит минут или оплата GitHub Actions), а запасного пути у репозитория "
                "нет: команды полного набора в FULL_TESTS (merge_gate.py) для него нет — подними лимит в GitHub "
                f"Billing и перезапусти CI; {OWNER_EMERGENCY}"), ()
    records = read_records()
    if records is None:
        return (f"CI на {where} не запускался (лимит минут или оплата GitHub Actions), а журнал записей тестов "
                "~/.local/state/pantheon/merge-gate/records.jsonl не читается (симлинк или сбой) — местный прогон не "
                "сверить"), ()
    tests = [r for r in records if r["kind"] == "tests" and repo.lower() in [x.lower() for x in r["repo"]]]
    mine = [r for r in tests if r["sha"] == sha]
    if any(full_tests_record(repo, r) for r in mine):
        return None, (f"CI не запускался: лимит минут GitHub Actions, засчитан местный прогон (запись полного набора "
                      f"тестов на этом коммите) на {where}",)
    narrows = [(r, got) for r in mine for got in [narrow_tests_record(repo, r)] if got]
    note = ""
    if narrow is not None:
        whys = []
        for r, (base, mp) in narrows:
            why = _narrow_problem(narrow, repo, sha, str(base_oid or ""), base, mp, tests)
            if why is None:
                return None, (f"CI не запускался: лимит минут GitHub Actions, засчитан местный узкий прогон (затронутые "
                              f"PR тесты, файлов {len(r['files'])}) на {where}",)
            whys.append(why)
        note = (f" Узкая запись есть, но не засчитана: {whys[-1]}." if whys else "") + (
            " Годится и узкий прогон: из корня чистой копии на этом коммите "
            "`pantheon outside test --affected --wait 590` (затронутые тесты от merge-base с origin/main), а после "
            "мелкой правки поверх head с записью тестов — `--affected --base <тот head>` (дельта, metis-0784).")
    return (f"CI на {where} не запускался: лимит минут или оплата GitHub Actions (аннотация «{CI_BILLING}…», job "
            f"не стартовал). Запасной путь — местный полный прогон с записью на этом коммите (засчитывается только "
            f"эта команда: {cmd}). Основной способ: из корня чистой копии на {sha[:12]} запусти `pantheon outside "
            "test --wait 590` (Bash не в фоне, timeout 600000 мс): прогон `.pantheon-verify` вне окна до 2 ч, запись "
            "пишет плановый проход; код 75 — итога ещё нет, смотри `pantheon outside status <ID>`. Вариант — "
            f"`pantheon review test -- {cmd}` (не в фоне: фоновый прогон записи не пишет, а полный набор с очередью "
            f"heavy бывает дольше 600 с).{note} Затем повтори слияние"), ()


def _ci_problem(repo, pr, sha, data, owner=False, narrow=None, no_tests=None):
    """Проверки GitHub на head PR зелёные — иначе текст отказа (metis-0297: 19.10 дважды ушёл PR с красной
    check-traces). data — ответ _pr_view; его rollup — проверки коммита headRefOid, а он сверяется с SHA из
    --match-head-commit: PR на другом коммите — отказ. Разбор — ci_verdict с обязательными проверками репозитория
    (required_checks по baseRefName, metis-0633; их запуски — _ci_runs на этом SHA, засчитывается только
    pull_request с SUCCESS): красная или пропущенная обязательная — отказ, кроме CI, который не запускался из-за
    лимита минут или оплаты (ci_billing по аннотациям красных и данным их job, metis-0655): тогда _billing_problem —
    запись полного набора тестов на этом SHA вместо CI, предупреждения о красных необязательных — вместе со строкой
    о лимите (С1 argus #248); нет обязательной или идёт — отказ «дождись» с
    командой ожидания вне хука, красная из OPTIONAL_CHECKS — пропуск с предупреждением, красная вне обоих
    списков — отказ (Д1 argus #235). Ждать в хуке нельзя:
    таймаут хука 10 с. Обязательных нет и проверок нет: пропуск, только если .github/workflows нет ни на head, ни на
    base PR (ответ 404 на оба): PR, который удаляет или переименовывает папку workflows, проверок не получает, а на
    base она есть (ревью argus 0297b). Сбой любого запроса — отказ; base спрашивается, только когда rollup пуст и на
    head папки нет. owner — путь без роли (owner_ci_problem): записей там не просят, а в текстах отказа — аварийный
    путь OWNER_EMERGENCY вместо «сливает владелец» (Д2, Д4' argus #235). narrow — папка слияния PR вне ядра: на
    запасном пути годится и узкая запись (metis-0734, _billing_problem). no_tests — текст отказа «нет записи тестов»,
    когда записи tests на SHA нет, а репозиторий в CI_FULL_TESTS (metis-1305): CI зелёный, но не все обязательные
    проверки — SUCCESS запуска от pull_request на этом head (ci_full_tests), — отказ этим текстом; иначе пропуск со
    строкой «засчитан CI». Возврат — (текст отказа или None,
    предупреждения пропуска): их несёт возврат, а не модуль (metis-0650)."""
    head = data.get("headRefOid")
    if not isinstance(head, str) or head.lower() != sha:
        return f"PR сейчас на другом коммите ({head}), а не на {sha} — проверки GitHub сверяются на проверенном SHA", ()
    required = required_checks(repo, data.get("baseRefName"))
    runs = _ci_runs(repo, pr, sha, ci_fork(data)) if required else None
    state, text, notes = ci_verdict(data.get("statusCheckRollup"), required, runs, optional_checks(repo))
    if state == "fail" and text.startswith(CI_NONE):
        return f"{text} на {repo}#{pr}@{sha[:12]} — повтори слияние позже", ()
    if state == "fail":
        ids = ci_billing_ids(runs, required)
        notes_by, jobs = _ci_notes(repo, ids), _ci_jobs(repo, ids)
        if any(notes_by.get(i) is None or jobs.get(i) is None for i in ids):
            # сбой gh на аннотациях или job (metis-0813: TLS x509 из окна) — лимит ли это, не проверить: отказ, но
            # «повтори позже», а не «почини»: красная может быть лимитом минут, и тогда хватит записи тестов; владельцу —
            # и аварийный путь, как в других отказах его пути (С1 argus #381)
            return (f"{text} на {repo}#{pr}@{sha[:12]}; аннотации CI или данные job красной проверки не получены (сбой "
                    "gh) — не лимит ли это минут GitHub Actions, не проверить: повтори слияние позже"
                    + (f"; {OWNER_EMERGENCY}" if owner else "")), ()
        if ci_billing(runs, required, notes_by, jobs):
            # предупреждения о красных необязательных — и на запасном пути, рядом со строкой о лимите (С1 argus #248)
            why, extra = _billing_problem(repo, pr, sha, narrow, data.get("baseRefOid"))
            return (why, ()) if why else (None, extra + tuple(f"{n} на {repo}#{pr}@{sha[:12]}" for n in notes))
        if owner:
            return f"{text} на {repo}#{pr}@{sha[:12]} — почини и сделай новый коммит; {OWNER_EMERGENCY}", ()
        return f"{text} на {repo}#{pr}@{sha[:12]} — почини и сделай новый коммит с новыми записями", ()
    if state == "wait":
        return f"{text} на {repo}#{pr}@{sha[:12]} — {CI_WATCH.format(pr=pr, repo=repo)}", ()
    if no_tests is not None:
        # metis-1305: записи tests нет — пускает только зелёный обязательный CI с полным набором (CI_FULL_TESTS)
        if not (state == "ok" and ci_full_tests(repo, data.get("baseRefName"), runs)):
            return no_tests, ()
        notes = [*notes, "записи tests нет — засчитан зелёный обязательный CI с полным набором тестов (CI_FULL_TESTS)"]
    if state == "empty":
        base = data.get("baseRefOid")
        if not isinstance(base, str) or not SHA_RE.fullmatch(base.lower()):
            return f"{CI_NONE}: проверок на {repo}#{pr} нет, а коммит base PR ({base}) не получен", ()
        for ref, where in ((sha, "head PR"), (base.lower(), "base PR")):
            wf = _has_workflows(repo, ref)
            if wf is None:
                return (f"{CI_NONE}: проверок на {repo}#{pr} нет, а gh api не ответил, есть ли .github/workflows "
                        f"на {where} ({ref[:12]})"), ()
            if wf:
                tail = (f"PR, который убирает workflows, — {OWNER_EMERGENCY}" if owner
                        else "PR, который убирает workflows, сливает владелец")
                return (f"проверки GitHub ещё не встали на {repo}#{pr}@{sha[:12]}: на {where} ({ref[:12]}) "
                        f".github/workflows есть, а проверок нет — дождись и повтори слияние; {tail}"), ()
    return None, tuple(f"{n} на {repo}#{pr}@{sha[:12]}" for n in notes)


def approve_file():
    return os.path.join(G.STATE_DIR, "owner-log", APPROVE_FILE)


def _approve_time(token):
    """Время строки согласия (ISO 8601 с поясом, как пишет тик) → секунды эпохи; не разобрать или без пояса — None."""
    try:
        t = datetime.fromisoformat(token)
    except ValueError:
        return None
    return t.timestamp() if t.tzinfo is not None else None


def owner_approved(repo, pr, sha, now=None):
    """Строка `<время> merge-approve <owner/repo>#<N> <sha>` в owner-log/merge-approve.log (metis-0285): её пишет
    только тик после Touch ID владельца или проход по его фразе «слей #N <hex>» (metis-0959); роли в owner-log не пишут (песочница и pantheon-acl). Сверка — ровно этот
    репозиторий, этот PR и этот SHA, и строка не старше APPROVE_TTL (не из будущего дальше APPROVE_SKEW). Симлинк
    папки или файла, сбой чтения — нет согласия. now — только для тестов."""
    t_now = time.time() if now is None else now
    d = os.path.join(G.STATE_DIR, "owner-log")
    try:
        if os.path.islink(d):
            return False
        fd = os.open(approve_file(), os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(fd, encoding="utf-8", errors="replace") as fh:
            lines = fh.read().splitlines()
    except OSError:
        return False
    for ln in lines:
        m = APPROVE_RE.fullmatch(ln.strip())
        if m and m.group(2).lower() == repo.lower() and int(m.group(3)) == int(pr) and m.group(4) == sha.lower():
            t = _approve_time(m.group(1))
            if t is not None and -APPROVE_SKEW <= t_now - t <= APPROVE_TTL:
                return True
    return False


# --- ревью ядра отложено владельцем (metis-1445, решение владельца 29.11) ----------------------------------------
# Переключатель [merge_core_review] в policy.toml: off_until = "ГГГГ-ММ-ДДTЧЧ:ММ" (местное время), decision = "[id]".
# Пока он в силе, «принять» argus не нужно ни одному PR CORE_REVIEW_REPOS — ни в ядре, ни вне его (metis-1461). Остальное
# в силе: тесты или CI, один --match-head-commit, [merge_repos], у PR ядра — строка согласия (Touch ID), без --auto.
# Нет раздела, поле не строка или не по образцу, срок прошёл или дальше CORE_REVIEW_MAX от сейчас — переключателя нет.
# policy.toml роли не пишут: его правит только owner-edit по «да» владельца (`pantheon gate core-review off|on`).
# core_review_off и CORE_REVIEW_* дословно те же в pantheon/lib/merge.py — сверяет test_merge_core_review (AST)
CORE_REVIEW_SECTION = "merge_core_review"
CORE_REVIEW_MAX = 7 * 86400
CORE_REVIEW_UNTIL = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}")
CORE_REVIEW_DECISION = re.compile(r"\[[A-Za-z0-9][A-Za-z0-9_.-]{0,63}\]|[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
CORE_REVIEW_REPOS = ("latark/agent-kit",)
CORE_REVIEW_JOURNAL = "merge-unreviewed.jsonl"
CORE_REVIEW_TASK = "metis-1445"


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


def unreviewed_file():
    """Журнал слияний ядра без ревью (metis-1445) — рядом с merge.jsonl прохода слияния."""
    return os.path.join(G.STATE_DIR, "logs", CORE_REVIEW_JOURNAL)


def core_review_skip(policy, repo, protect, view, core_why):
    """Переключатель для этого PR (metis-1445): его данные или None — правило ревью argus в силе. Только защиты
    (protect) и репозиторий из CORE_REVIEW_REPOS; задевает ли PR ядро — неважно (metis-1461): отсрочка снимает
    «принять» argus со всех PR этого репозитория до off_until, остальной шлюз в силе."""
    # metis-1461 (владелец 29.11 18:48 [merge-586-gate], «давай» на Б): пока отсрочка в силе, она и для PR вне ядра —
    # иначе PR ядра шли без ревью, а PR вне ядра ждали двух argus. core_why больше не сужает
    if not protect or repo not in CORE_REVIEW_REPOS:
        return None
    off = core_review_off(policy)
    return off if off is not None and isinstance(view, dict) else None


def note_unreviewed(repo, pr, sha, off, me):
    """Строка журнала merge-unreviewed.jsonl и тревога в alerts.md: слияние ядра без ревью (metis-1445). Сбой —
    OSError: шлюз тогда не пускает (fail closed)."""
    d = os.path.dirname(unreviewed_file())
    if os.path.islink(d):
        raise OSError(f"{d} — симлинк")
    os.makedirs(d, exist_ok=True)
    rec = {"time": datetime.now().astimezone().isoformat(timespec="seconds"), "repo": repo, "pr": pr, "sha": sha,
           "decision": off["decision"], "until": off["until"], "how": "guard",
           "by": {"session_id": me[0], "agent_id": me[1]}}
    fd = os.open(unreviewed_file(), os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        os.write(fd, (json.dumps(rec, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8"))
    finally:
        os.close(fd)
    fd = os.open(os.path.join(G.PANTHEON, "alerts.md"), os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o644)
    try:
        os.write(fd, (f"{datetime.now().strftime('%Y-%m-%d %H:%M')} · guard · ядро слито без ревью: {repo}#{pr} "
                      f"{sha[:12]} — ревью после срока ({off['decision']}, {CORE_REVIEW_TASK}); шлюз guard пустил "
                      "gh pr merge\n").encode("utf-8"))
    finally:
        os.close(fd)


# перенос «принять» после подтягивания main (metis-0415, решение владельца 24.10 17:54 [metis-0384b]): «принять»
# с прошлого head переходит на новый, только если собственный дифф PR от merge-base с base PR тот же — по содержимому
# файлов (git diff --raw, решение владельца 25.10 23:05), кроме строки version в plugin.json; сбой git и неполная
# история — не переходит
CARRY_HEADS = 8  # сколько прошлых head с вердиктами сверять (кроме нового); старые — без отпечатка
CARRY_BUDGET = 4  # с на все отпечатки одного шлюза: дальше — без отпечатка (таймаут хука 10 с, ещё gh pr view и CI)
# запас только в тестах (metis-0696, решение владельца 06.11 «А: запас только в тестах»): под нагрузкой Mac сверка
# в test_merge_gate_r4 (r6) не укладывалась в 4 с. GUARD_TEST_CARRY_BUDGET=<с> ставит только тест, как
# GUARD_TEST_DEADLINE у загрузчика tests/_cached_main.py; бюджет только растёт и не выше CARRY_BUDGET_MAX, чтобы
# опечатка не повесила хук. Пусто, не число, не больше 4 — боевые CARRY_BUDGET
CARRY_BUDGET_ENV = "GUARD_TEST_CARRY_BUDGET"
CARRY_BUDGET_MAX = 30
PLUGIN_JSON_RE = re.compile(rb"plugins/[^/]*/\.claude-plugin/plugin\.json")
# дифф без pathspec и без текста: от конфига git (diff.*, core.abbrev, атрибуты, diff.submodule) вывод не зависит,
# orderFile меняет только порядок строк — сортировка в Python (threat-134-carry п.2)
RAW_FLAGS = ("--raw", "-z", "--no-abbrev", "--no-renames", "--no-relative", "--ignore-submodules=none")
# «:режим режим sha sha статус» строки --raw; --no-renames — статус одной буквой без процента, sha1 или sha256
RAW_META_RE = re.compile(rb":([0-7]{6}) ([0-7]{6}) ([0-9a-f]{40}(?:[0-9a-f]{24})?) ([0-9a-f]{40}(?:[0-9a-f]{24})?) "
                         rb"([ADMT])")


def _git_code(gd, *args, input=None, where=None):
    """(код выхода, вывод в байтах) git в git dir gd без рабочего дерева, без подмен git replace; None — не запустился
    или таймаут. Код нужен merge-tree: 1 — конфликт, а не сбой (argus #375 Б2). where — папка запуска вместо gd:
    .gitattributes git читает из неё (metis-0969). Атрибуты системы (GIT_ATTR_NOSYSTEM) и core.attributesFile
    выключены у всех вызовов: отпечатку и diff --raw они не нужны, а merge-tree по ним выбрал бы драйвер слияния."""
    env = dict(_git_env(), GIT_NO_REPLACE_OBJECTS="1", GIT_ATTR_NOSYSTEM="1")
    try:
        r = subprocess.run(["git", "-C", where or gd, "--git-dir=" + gd, "--no-replace-objects", "-c",
                            "core.quotePath=true", "-c", "core.attributesFile=" + os.devnull, *args], input=input,
                           capture_output=True, timeout=_git_timeout(), env=env)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    return r.returncode, r.stdout


def _git_bytes(gd, *args, input=None):
    """Вывод git (байты), как _git_code; None — сбой, таймаут, код не 0."""
    got = _git_code(gd, *args, input=input)
    return got[1] if got is not None and got[0] == 0 else None


def _carry_git(cwd, repo, base):
    """Git папки слияния для сверки диффов → (git dir, None) или (None, почему не переносится). Нужны: папка — клон
    repo (remote), полная история (не shallow, без info/grafts), свои объекты (без objects/info/alternates) и коммит
    base PR в git папки."""
    remotes = _git_remotes(cwd) if cwd else None
    if remotes is None or repo not in {_repo_tail(r) for r in remotes}:
        return None, f"папка слияния — не клон {repo}, диффы не сверить (сливай из клона {repo})"
    out = _git(cwd, "rev-parse", "--absolute-git-dir")
    gd = (out or "").strip()
    if not gd:
        return None, "git папки слияния не ответил"
    shallow = _git_bytes(gd, "rev-parse", "--is-shallow-repository")
    if shallow is None or shallow.strip() != b"false":
        return None, "неполная история в git папки (shallow clone, git fetch --depth) — сделай git fetch --unshallow"
    grafts = _git_bytes(gd, "rev-parse", "--git-path", "info/grafts")
    if grafts is None:
        return None, "git папки слияния не ответил"
    if os.path.lexists(os.path.join(gd, os.fsdecode(grafts.strip()))):
        return None, "в git папки есть info/grafts — история подменена"
    # объекты из чужой папки (git clone --reference, подложенный alternates) — «тот же код» по ним не сверить
    alt = _git_bytes(gd, "rev-parse", "--git-path", "objects/info/alternates")
    if alt is None:
        return None, "git папки слияния не ответил"
    if os.path.lexists(os.path.join(gd, os.fsdecode(alt.strip()))):
        return None, "в git папки есть objects/info/alternates — объекты из другой папки, диффы не сверить"
    if not isinstance(base, str) or not SHA_RE.fullmatch(base.lower()) \
            or _git_bytes(gd, "cat-file", "-e", base.lower() + "^{commit}") is None:
        return None, f"коммита base PR ({str(base)[:12]}) нет в git папки — сделай git fetch"
    return gd, None


def _manifest_canon(raw):
    """plugin.json без поля version — каноничная строка; не JSON-объект, два одинаковых ключа или version не
    строкой — ValueError."""
    def pairs(items):
        keys = [k for k, _ in items]
        if len(keys) != len(set(keys)):
            raise ValueError("два одинаковых ключа")
        return dict(items)
    obj = json.loads(raw.decode("utf-8"), object_pairs_hook=pairs)
    if not isinstance(obj, dict) or not isinstance(obj.get("version", ""), str):
        raise ValueError("не объект или version не строкой")
    obj.pop("version", None)
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _raw_entries(gd, mb, head):
    """git diff --raw mb..head без pathspec → [(режим, режим, sha, sha, статус, путь)] (байты) или None: сбой git
    или вывод не по формату (строгий разбор: лишнее поле или статус — None)."""
    out = _git_bytes(gd, "diff", *RAW_FLAGS, mb, head)
    if out is None:
        return None
    if not out:
        return []
    if not out.endswith(b"\0"):
        return None
    parts = out[:-1].split(b"\0")
    if len(parts) % 2:
        return None
    entries = []
    for meta, path in zip(parts[::2], parts[1::2]):
        m = RAW_META_RE.fullmatch(meta)
        if not m or not path:
            return None
        entries.append(m.groups() + (path,))
    if len({e[5] for e in entries}) != len(entries):
        return None
    return entries


def _manifests(gd, entries):
    """Правки plugin.json плагинов (из _raw_entries) без строки version → список строк или None (не разобрать).
    Пропускается только правка, где поменялся один номер версии: режим тот же, канон без version тот же."""
    out = []
    for om, nm, osha, nsha, st, path in entries:
        sides = {b"A": (nsha,), b"D": (osha,), b"M": (osha, nsha)}.get(st)
        if sides is None:
            return None
        canon = []
        for blob_sha in sides:
            blob = _git_bytes(gd, "cat-file", "blob", blob_sha)
            if blob is None:
                return None
            try:
                canon.append(_manifest_canon(blob))
            except (ValueError, UnicodeDecodeError, RecursionError):
                return None
        if st == b"M" and om == nm and canon[0] == canon[1]:
            continue  # поменялся только номер версии
        out.append("\0".join((st.decode(), om.decode(), nm.decode(), os.fsdecode(path), *canon)))
    return sorted(out)


def _fingerprint(gd, base, head):
    """Отпечаток собственного диффа PR: merge-base(base, head)..head — строки git diff --raw (режимы, sha блобов и
    gitlink, статус, путь; решение владельца 25.10 23:05), сортированные по пути, кроме plugin.json плагинов — их
    правки без строки version → (отпечаток, merge-base) или (None, почему не посчитан). Две merge-base — база
    диффа их слияние (_virtual_base, metis-1249): тогда вторая часть ответа — SHA дерева, а не коммита."""
    if not SHA_RE.fullmatch(head) or _git_bytes(gd, "cat-file", "-e", head + "^{commit}") is None:
        return None, f"коммита {head[:12]} нет в git папки — сделай git fetch"
    out = _git_bytes(gd, "merge-base", "--all", base, head)
    mbs = [m.decode("ascii", "replace") for m in out.split()] if out is not None else []
    if len(mbs) == 2:
        # две merge-base (metis-1249): одна ветка — develop — влита и в head, и в base PR. Собственный дифф — от
        # виртуальной merge-base, как у git merge: дерево слияния двух баз; конфликт или сбой — отпечатка нет
        mb = _virtual_base(gd, *mbs)
        if mb is None:
            return None, f"у {head[:12]} и base PR две merge-base, а их слияние не посчитать (конфликт или сбой git)"
    elif len(mbs) != 1:
        return None, f"у {head[:12]} и base PR нет единственной merge-base (их {len(mbs) or 'ни одной'})"
    else:
        mb = mbs[0]
    entries = _raw_entries(gd, mb, head)
    if entries is None:
        return None, f"git diff --raw на {head[:12]} не ответил или не разобрать"
    plugins = _manifests(gd, [e for e in entries if PLUGIN_JSON_RE.fullmatch(e[5])])
    if plugins is None:
        return None, f"plugin.json на {head[:12]} не разобрать (не JSON, два ключа, version не строкой, не файл)"
    rows = sorted((e for e in entries if not PLUGIN_JSON_RE.fullmatch(e[5])), key=lambda e: e[5])
    import hashlib  # по первому обращению: отпечаток нужен только шлюзу слияния (metis-0330)
    h = hashlib.sha256(b"carry-v3\0" + b"".join(b" ".join(e[:5]) + b"\0" + e[5] + b"\0" for e in rows) + b"\0"
                       + "\0".join(plugins).encode("utf-8"))
    return h.hexdigest(), mb


def _merge_same(gd, head, hb, mb, sha, note=None):
    """Собственный дифф head (от hb — его merge-base с base PR), наложенный на mb (merge-base нового head sha с base
    PR), — ровно дерево sha (metis-0445, вариант argus-134r2): `git merge-tree --write-tree --merge-base=hb head mb`
    без конфликтов, а дифф его дерева с sha — только номер версии в plugin.json плагинов. Так «принять» переходит,
    когда main сдвинул строки в файле PR или когда базовый PR слит squash, а этот перенесён rebase --onto main
    (metis-0674): отпечаток собственного диффа там другой, а код тот же. База слияния — явная: свою git выбрала бы
    старее, если sha — squash на старую базу, и правки main из дерева head сошли бы за код PR (argus #375 Б1 круг 2).
    Место правки учитывается — слияние по строкам, а не patch-id (владелец 25.10 10:08).
    Три ответа (argus #375 Б2): True — тот же код; False — посчитано, код другой (конфликт, другой файл, другое поле
    plugin.json); None — не посчитано: сбой или таймаут git, git старше 2.40 без --merge-base, чужой вывод.
    Драйвер слияния из атрибутов (merge=ours, union) решил бы конфликт «чисто», и откат правки main сошёл бы за тот же
    код (metis-0969, Д1 argus #375). Поэтому атрибутов нет: git зовётся из новой пустой папки (.gitattributes он берёт
    из папки запуска), без системных и core.attributesFile (_git_code), с merge.renormalize=false (иначе core.autocrlf
    конфига снял бы конфликт перевода строк) и merge.default=text (драйвер по умолчанию из конфига git папки, например
    ours, — тот же обход без атрибутов, долг #388); info/attributes в git папки не выключить — с ним None. note(текст) — причина «не посчитано» для отказа (metis-0981: git старше 2.40)."""
    got = _safe_merge_tree(gd, ("--merge-base=" + hb, head, mb), note)
    if got is None:
        return None
    code, tree = got
    if code == 1:
        return False  # конфликт
    entries = _raw_entries(gd, tree, sha)
    if entries is None:
        return None
    if any(not PLUGIN_JSON_RE.fullmatch(e[5]) for e in entries):
        return False
    man = _manifests(gd, entries)
    return None if man is None else man == []


def _safe_merge_tree(gd, args, note=None):
    """`git merge-tree --write-tree --no-messages <args>` без драйверов слияния из атрибутов и конфига (metis-0969,
    долг #388: из новой пустой папки, merge.renormalize=false, merge.default=text; с info/attributes в git папки —
    None) → (код 0 или 1 — конфликт, SHA дерева) или None — не посчитано (сбой, таймаут, git без --merge-base, чужой
    вывод). note(текст) — причина «не посчитано» для отказа."""
    note = note or (lambda why: None)
    attrs = _git_bytes(gd, "rev-parse", "--git-path", "info/attributes")
    if attrs is None:
        return None
    if os.path.lexists(os.path.join(gd, os.fsdecode(attrs.strip()))):
        note("в git папки есть info/attributes — слияние по атрибутам не сверить")
        return None
    import tempfile  # по первому обращению, как hashlib в _fingerprint (metis-0330)
    try:
        with tempfile.TemporaryDirectory(prefix="guard-merge-tree-") as empty:
            got = _git_code(gd, "-c", "merge.renormalize=false", "-c", "merge.default=text", "merge-tree",
                            "--write-tree", "--no-messages", *args, where=empty)
    except OSError:
        note("папку для git merge-tree не создать")
        return None
    if got is not None and got[0] == 129:
        note("git старше 2.40 — у merge-tree нет --merge-base, слиянием не сверить (обнови git)")
    if got is None or got[0] not in (0, 1):
        return None
    tree = got[1].split(b"\n", 1)[0].strip().decode("ascii", "replace")
    if not re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", tree):
        return None
    return got[0], tree


def _virtual_base(gd, mb1, mb2):
    """Виртуальная merge-base при двух merge-base head и base PR (metis-1249): дерево слияния двух баз — так их сводит
    и сам git merge (стратегия ort). Случай — одна ветка (develop) влита и в ветку PR, и в base: собственный дифф PR
    от одной из баз нёс бы чужие правки другой. Конфликт при слиянии баз или сбой — None: отпечатка нет, «принять» не
    переносится и «вернуть» не снимается (как раньше при «не одной merge-base»)."""
    got = _safe_merge_tree(gd, (mb1, mb2))
    return got[1] if got is not None and got[0] == 0 else None


def _carry_heads(verdicts, sha):
    """Head, у которых считается отпечаток: sha и CARRY_HEADS последних (по последней записи) других head."""
    order = []
    for r in reversed(verdicts):
        if r["sha"] != sha and r["sha"] not in order:
            order.append(r["sha"])
    return {sha, *order[:CARRY_HEADS]}


def _self_lift(a, r):
    """«Принять» a с перечнем того же рецензента на том же head, что «вернуть» r: рецензент сам снял своё «вернуть»
    (правило 1 _lifts и отсечка _carried; без перечня не снимает — metis-0415, Зевс 25.10 23:10)."""
    return _reviewer(a) == _reviewer(r) and a["sha"] == r["sha"] and checklist_ok(a)


def _lifts(a, r, sha, fp):
    """Снимает ли «принять» a (записано после «вернуть» r) это «вернуть» для слияния sha. fp(head) → (отпечаток,
    merge-base) или None. Все правила — только «принять» с перечнем (Б6). 1: тот же рецензент на том же head.
    2: на sha, r — на другом head: тот же рецензент — снимает; другой argus — только если код sha посчитан и не
    равен коду r (решение 25.10 23:10, 0415b: иначе «вернуть» обходится выбором рецензента; код не посчитан — не
    снимает). 3: на третьем head с другим кодом от той же merge-base, если код sha — не код r. Код sha — код r и
    тогда, когда head r, слитый с merge-base sha, даёт ровно sha (fp.merged, _merge_same; argus #375 Б1): иначе
    вернулись к коду r и подтянули main со сдвигом строк — «вернуть» снято, а «принять» с r переносится слиянием.
    Слияние не посчитано (None: сбой, таймаут, бюджет) — не снимает (argus #375 Б2, metis-0973). Правила 2 и 3 для
    другого argus — ещё returned_lifts (metis-0497): «принять» повторного круга (поле «вернули») снимает «вернуть»
    другого, только если взяло его отчёт. 4 (metis-1249, BA #72): тот же рецензент на третьем head с тем же кодом,
    что sha (_same_code: отпечаток или слияние), — он принял ровно этот код после своего «вернуть», а потом в ветку
    лишь подтянули base; merge-base тут может быть другой. Код sha другой или не посчитан — не снимает; код sha — код
    самого r (_not_code_of) или это не посчитано — тоже не снимает."""
    if not checklist_ok(a):
        return False
    if _self_lift(a, r):
        return True
    if a["sha"] == sha:
        if r["sha"] == sha:
            return False
        if _reviewer(a) == _reviewer(r):
            return True
        if not returned_lifts(a, r):
            return False
        fr, fs = fp(r["sha"]), fp(sha)
        return bool(fr and fs) and fs[0] != fr[0] and _code_of(fp, r["sha"]) is False
    if r["sha"] == sha or a["sha"] == r["sha"]:
        return False
    if _reviewer(a) == _reviewer(r) and _same_code(fp, a["sha"], sha) and _not_code_of(fp, r["sha"], sha):
        return True  # правило 4 (metis-1249)
    if _reviewer(a) != _reviewer(r) and not returned_lifts(a, r):
        return False
    fr, fa, fs = fp(r["sha"]), fp(a["sha"]), fp(sha)
    return (bool(fr and fa and fs) and fr[1] == fa[1] and fr[0] != fa[0] and fs[0] != fr[0]
            and _code_of(fp, r["sha"]) is False)


# поле «вернули» (metis-0497, Д1 ревью PR #149 r2): pair_match, returned_lie и returned_lifts — дословно те же в
# plugins/pantheon/lib/merge.py (held_rejects и gate шлюза владельца), сверяет test_merge (AST)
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


def _split_off_base(verdicts, pr_view):
    """(вердикты без «принять» на другой base PR, эти «принять») — metis-0965: «принять», записанное на другой base
    (или до 0965, без поля base), не в счёт, как будто его нет. pr_view() не ответил — не отсеиваем: шлюз всё равно
    откажет «gh pr view не ответил». «Принять» нет — gh не зовём."""
    if not any(r["kind"] == "accept" for r in verdicts) or pr_view() is None:
        return verdicts, []
    off = [r for r in verdicts if r["kind"] == "accept" and not base_counts(r, pr_view())]
    return [r for r in verdicts if not any(r is x for x in off)], off


def _off_base_hint(off_base, view):
    """Текст отказа о «принять», записанных на другой base PR или до metis-0965 (без поля base)."""
    if not off_base:
        return ""
    now = (view or {}).get("baseRefName") or "неизвестна (gh не дал baseRefName)"
    who = "; ".join(_who(a) + " на " + a["sha"][:12] + " (base " + str(a.get("base") or "?") + ")" for a in off_base)
    return (f" «Принять» {who} не в счёт: base PR сейчас {now}, а «принять» записано на другой base или до "
            "metis-0965 (без base) — нужен свежий argus.")


def _empty_field_hint(verdicts):
    """Текст отказа о «принять», у которых в поручении поле «вернули» без пар (Д3 argus #382): шаблон «<agent_id/
    сессия>» или номер круга вместо пар. Это повторный круг (returned — []), и чужое «вернуть» он снимает только
    взятым отчётом; «пусто» за свежий круг не считается — строже, но причина названа."""
    empty = [a for a in verdicts if a["kind"] == "accept" and a.get("returned") == []]
    if not empty:
        return ""
    return (f" У «принять» {'; '.join(_who(a) + ' на ' + a['sha'][:12] for a in empty)} в поручении поле «вернули» без "
            "пар agent8/сессия8 (metis-0497): шлюз считает это повторным кругом, и чужое «вернуть» такой argus "
            "снимает, только взяв отчёт вернувшего (`pantheon review report <repo> <PR> <пара>`). Нужен свежий полный круг — "
            "позови argus без поля «вернули».")


def _unreported_hint(verdicts, repo, pr):
    """Текст отказа о «принять» повторного круга без засчитанного отчёта (metis-1204): returned с чужими парами,
    reported пуст — argus звал `review report` с `cd …&&`, `echo;`, `| head` или в фоне (_report_pair), либо не звал."""
    out = []
    for a in (a for a in verdicts if a["kind"] == "accept" and not a.get("reported")):
        pairs = [p for p in a.get("returned") or [] if not pair_match(p, a)]  # свою пару отчётом не подтверждают
        if pairs:
            out.append(f"{_who(a)} на {a['sha'][:12]} (вернули: {', '.join(pairs)})")
    if not out:
        return ""
    return (f" «Принять» {'; '.join(out)} не снимает чужое «вернуть»: ни один `pantheon review report` этого argus не "
            f"засчитан. Что сделать: тот же argus берёт отчёт каждой пары — `pantheon review report {repo} {pr} <пара>` — "
            "отдельным вызовом Bash, не в фоне, без `cd`, `&&`, `;`, `|` и `echo`, — и повторяет `pantheon review accept` "
            "(metis-1204). Отчёт взять нельзя (команда отказывает: в нём нет строки «Head:» или другой head) — позови "
            "свежего argus без поля «вернули»: он ведёт полный круг и снимает «вернуть» на другом коде (metis-1265).")


def returned_lifts(a, r):
    """Может ли «принять» a другого argus снять «вернуть» r (metis-0497). Без поля «вернули» — да, как раньше:
    свежий argus ведёт полный круг. С полем — повторный круг: снимает, только если a взяло отчёт вернувшего (его
    пара в reported — успешный `pantheon review report`, metis-0602). Иначе a — продолженный argus, Б вернувшего он
    не видел, и «вернуть» снимает только сам вернувший тем же вызовом (Д1 ревью PR #149 r2)."""
    if not isinstance(a.get("returned"), list):
        return True
    got = a.get("reported")
    return isinstance(got, list) and any(pair_match(p, r) for p in got)


def _code_of(fp, head):
    """Код сливаемого sha — код head при другом отпечатке: head, слитый с merge-base sha, даёт sha (fp.merged) →
    True, False или None (не посчитано). У fp без merged (тесты правил) — False, как раньше."""
    merged = getattr(fp, "merged", None)
    return False if merged is None else merged(head)


def _same_code(fp, head, sha):
    """Код head — код sha (правило 4 _lifts, metis-1249): отпечатки посчитаны и равны или head, слитый с merge-base
    sha, даёт ровно sha (fp.merged). Не посчитано — False."""
    fh, fs = fp(head), fp(sha)
    if not (fh and fs):
        return False
    return fh[0] == fs[0] or _code_of(fp, head) is True


def _not_code_of(fp, head, sha):
    """Код sha точно не код head («вернуть» правила 4): отпечатки посчитаны и разные, и head, слитый с merge-base sha,
    не даёт sha. Не посчитано — False: сливается, может быть, ровно тот код, что вернули."""
    fh, fs = fp(head), fp(sha)
    return bool(fh and fs) and fh[0] != fs[0] and _code_of(fp, head) is False


def _held(verdicts, sha, fp):
    """«Вернуть» на PR (любой head), которые в силе: ни одно «принять», записанное после, их не сняло (_lifts)."""
    return [r for i, r in enumerate(verdicts) if r["kind"] == "reject"
            and not any(a["kind"] == "accept" and _lifts(a, r, sha, fp) for a in verdicts[i + 1:])]


def _floor(verdicts):
    """Отсечка (#134 п.2, argus-b r2): номер последнего «вернуть» PR, которое не снял тот же рецензент «принять» с
    перечнем на том же head (_self_lift), или -1. «Принять», записанное до отсечки, не засчитывается ни прямо на своём
    head, ни переносом: иначе откат к коду, принятому до «вернуть» (force-push на старый head), прошёл бы по старому
    «принять», если «вернуть» снято «принять» на другом коде (правило 3 _lifts)."""
    floor = -1
    for i, r in enumerate(verdicts):
        if r["kind"] == "reject" and not any(a["kind"] == "accept" and _self_lift(a, r) for a in verdicts[i + 1:]):
            floor = i
    return floor


def _carried(verdicts, sha, fp, cut=None, merged=None):
    """«Принять» с перечнем на других head того же PR, чей отпечаток равен отпечатку sha, записанные позже отсечки
    _floor. merged(head) → True — код head, слитый с base sha, и есть sha (_merge_same): такое «принять» тоже
    переносится; False и None (не посчитано) — нет. cut — список: в него пары («принять», отсёкшее его «вернуть») с тем же кодом, но записанные раньше
    отсечки (для текста отказа)."""
    fs = fp(sha)
    if not fs:
        return []
    floor = _floor(verdicts)
    out = []
    for i, a in enumerate(verdicts):
        if a["kind"] == "accept" and a["sha"] != sha and checklist_ok(a):
            fa = fp(a["sha"])
            if fa and (fa[0] == fs[0] or (merged is not None and merged(a["sha"]) is True)):
                if i > floor:
                    out.append(a)
                elif cut is not None:
                    cut.append((a, verdicts[floor]))
    return out


def _carry_budget():
    """Бюджет сверки, с: CARRY_BUDGET, в тесте — GUARD_TEST_CARRY_BUDGET (больше 4, не выше CARRY_BUDGET_MAX)."""
    try:
        v = float(os.environ.get(CARRY_BUDGET_ENV, ""))
    except ValueError:
        return CARRY_BUDGET
    return min(v, CARRY_BUDGET_MAX) if v > CARRY_BUDGET else CARRY_BUDGET  # nan > 4 — False


class _Prints:
    """Отпечатки head для одного шлюза: git папки и base PR — один раз, отпечаток — по запросу и только для
    _carry_heads; why — почему чего-то не посчитали (для текста отказа). tips — память вершин base шлюза
    (_base_tip, metis-0974): вершину берёт и сборка окон (_core_problem). Бюджет сверки считается от конца запросов gh
    (gh pr view и вершина base), а не от создания: gh — до GH_TIMEOUT каждый, и под нагрузкой они съедали бы бюджет
    git, давая ложное «сверка дольше» (metis-0974)."""

    def __init__(self, cwd, repo, sha, verdicts, view, tips=None):
        self.cwd, self.repo, self.sha, self.view = cwd, repo, sha, view
        self.tips = {} if tips is None else tips
        self.allowed = _carry_heads(verdicts, sha)
        self.memo, self.why, self.gd, self.base, self.ready = {}, [], None, None, False
        self.t0, self.budget = time.monotonic(), _carry_budget()

    def _note(self, why):
        if why and why not in self.why:
            self.why.append(why)

    def __call__(self, head):
        if head not in self.allowed:
            self._note(f"head {head[:12]} старше {CARRY_HEADS} последних — не сверялся")
            return None
        if not self.ready:
            self.ready = True
            v = self.view()
            base = v.get("baseRefOid") if isinstance(v, dict) else None
            if base is None:
                self._note("gh pr view не ответил — base PR неизвестна")
            else:
                # база отпечатков — живая вершина ветки base, а не снимок baseRefOid (metis-0471): в ветку PR влили X
                # и откатили, а X уже в main — против снимка дифф PR тот же, против вершины в нём откат X
                branch = v.get("baseRefName")
                tip = _base_tip(self.repo, branch, self.tips)
                if tip is None:
                    self._note(f"вершину ветки base PR ({branch}) не получить от gh — дифф PR не сверить")
                else:
                    self.t0 = time.monotonic()  # бюджет — git сверки, а не ожидание gh (metis-0974)
                    self.gd, why = _carry_git(self.cwd, self.repo, tip)
                    self.base = tip if self.gd else None
                    self._note(why)
        if not self.gd:
            return None
        if head not in self.memo and self._late():
            return None
        if head not in self.memo:
            got = _fingerprint(self.gd, self.base, head)
            self.memo[head] = got if got[0] else None
            if not got[0]:
                self._note(got[1])
        return self.memo[head]

    def _late(self):
        if time.monotonic() - self.t0 > self.budget:
            self._note(f"сверка дольше {self.budget:g} с — остановлена (таймаут хука 10 с)")
            return True
        # до срока хука меньше GIT_MARGIN (metis-1181): git там гаснет за GIT_TIMEOUT_MIN, но на 8 head таких вызовов
        # десятки, и вместе они дошли бы до HookTimeout — команда встала бы отказом по сроку
        left = _hook_left()
        if left and left < GIT_MARGIN:
            self._note(f"срок хука: до него меньше {GIT_MARGIN:g} с — сверка остановлена")
            return True
        return False

    def merged(self, head):
        """Собственный дифф head на merge-base шлюзуемого sha — ровно sha (_merge_same, metis-0445 и 0674): True,
        False или None — не посчитано (нет отпечатка, бюджет, сбой git)."""
        fs, fa = self(self.sha), self(head)
        key = ("merged", head)
        if not (fs and fa):
            return None
        if key not in self.memo:
            if self._late():
                return None
            self.memo[key] = _merge_same(self.gd, head, fa[1], fs[1], self.sha, self._note)
        return self.memo[key]


def carry_file():
    """Журнал переносов «принять» (metis-0415) — отдельно от records.jsonl: тот читают pantheon review status и
    метрики, вида carry там нет."""
    return os.path.join(gate_dir(), "carry.jsonl")


def append_carry(rec):
    d = gate_dir()
    if os.path.islink(d):
        raise OSError("merge-gate — симлинк")
    os.makedirs(d, mode=0o700, exist_ok=True)
    os.chmod(d, 0o700)
    fd = os.open(carry_file(), os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        os.write(fd, (json.dumps(rec, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8"))
    finally:
        os.close(fd)


# --- решение шлюза для прохода владельца (metis-0966, 0396, 0443, вариант А) -------------------------------------
# Шлюз владельца (pantheon/lib/merge.py, слияние PR ядра по Touch ID или фразе) работает в плановом проходе без git
# папки слияния: «тот же код» на другом head он не сверит, и раньше другой коммит считался другим кодом — второй argus
# снимал «вернуть» после rebase с тем же кодом, а «принять» после release.py и rebase не переносилось. Теперь при
# `pantheon merge request` хук guard в клоне repo (папка заявки или клон из реестра, _merge_clone, metis-1199) сверяет
# код нового head с кодом каждого прошлого head с вердиктами argus — те же _Prints, что у шлюза gh pr merge, — и
# пишет в carry.jsonl запись kind
# "decision": same — head с тем же кодом (отпечаток или слияние, _merge_same), differs — посчитано, код другой,
# delta — head, от которых новый head — мелкая правка поверх вне ядра (_delta_heads, metis-0784): их «принять» проход
# засчитывает вместе со свежим «принять» другого argus на новом head.
# Чего не посчитали (не клон, сбой gh или git, бюджет, срок хука), того нет ни там, ни там: проход судит строго.
# Не дошли до сверки (срок хука, gh pr view не ответил) — след kind "decision-miss" с причиной (metis-1181): проход
# велит повторить заявку, а не звать нового argus.
# Запись — факт о коде, а не вердикт: вердикты проход считает сам по records.jsonl. Пишет её только хук guard
# (STATE закрыт ролям правилом pantheon-acl), сбой записи команду не останавливает — проход тогда судит строго.

def request_decisions(event, args, cwd):
    """PreToolUse `pantheon merge request <N>… -R <owner/repo>`: запись kind "decision" в carry.jsonl на каждый PR, у
    которого есть вердикты argus на других head. args — слова после pantheon, cwd — папка команды (None — в команде
    cd, папка не та). Ничего не возвращает и не бросает (сбой — записи нет)."""
    if not cwd or args[:2] != ["merge", "request"] or not all(isinstance(a, str) for a in args):
        return
    rest = args[2:]
    if "--restart" in rest:   # окно для перезапуска после слияния (metis-1153) — не номер PR
        j = rest.index("--restart")
        rest = rest[:j] + rest[j + 2:]
    if "-R" not in rest or rest.index("-R") + 1 >= len(rest):
        return
    i = rest.index("-R")
    repo = rest[i + 1].lower()
    nums = [a for j, a in enumerate(rest) if j not in (i, i + 1)]
    if not REPO_RE.fullmatch(repo) or not all(PR_RE.fullmatch(a) for a in nums):
        return
    try:
        records = read_records()
        tips, clone = {}, []
        for pr in dict.fromkeys(int(a) for a in nums):
            _decision(event, records or [], repo, pr, cwd, tips, clone)
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return


def _is_clone(d, repo):
    """Папка d — клон repo: среди её remote есть repo (как проверяет _carry_git)."""
    remotes = _git_remotes(d) if d else None
    return remotes is not None and repo in {_repo_tail(r) for r in remotes}


def _merge_clone(cwd, repo):
    """Папка для сверки кода при `pantheon merge request` (metis-1199): папка команды, если она клон repo; иначе — клон
    repo из реестра: корни domains.json (_merge_domains) тех направлений, у которых repo в [merge_repos] policy.toml,
    сам корень или его подпапка с именем repo. Папке не верим: годится только та, чей remote — repo. Заявки на PR
    продукта подаёт и сессия metis-pantheon из worktree agent-kit — без этого «вернуть» старого head не снималось
    никогда. Клона нет — cwd (сверка запишет «не клон»)."""
    if _is_clone(cwd, repo):
        return cwd
    domains = _merge_domains() or {}
    repos = G.load_policy().get("merge_repos")
    name = repo.split("/")[-1]
    for direction, listed in (repos.items() if isinstance(repos, dict) else ()):
        if repo not in {str(x).strip().lower() for x in (listed if isinstance(listed, list) else ())}:
            continue
        for root in domains.get(direction) or ():
            for d in (root, os.path.join(root, name)):
                if os.path.isdir(d) and _is_clone(d, repo):
                    return d
    return cwd


# Срок одного gh в решении шлюза при заявке (metis-1181). Под DEADLINE 8 с хука с общим GH_TIMEOUT 6 второй gh (вершина
# base после gh pr view) шёл, только если всё до него укладывалось в ~1,5 с, — на #461 (14.11) решения не было дважды
# подряд, хотя вне хука оно считается за 1,8 с. gh pr view и вершина base отвечают за 0,5–1,5 с; 3 с на каждый
# оставляют git сверки остаток срока. Срок хука (hooks.json 10 с, DEADLINE 8 с) общий для всех PreToolUse — его не
# трогаем, чтобы не замедлять остальные команды.
DECISION_GH_TIMEOUT = 3


def _decision_by(event):
    return {"agent_type": event.get("agent_type") or "", "session_id": event.get("session_id") or "",
            "agent_id": event.get("agent_id") or ""}


def _decision_miss(event, repo, pr, sha, why):
    """След несделанной сверки (metis-1181): запись kind "decision-miss" в carry.jsonl — шлюз владельца (merge.py)
    назовёт причину и велит повторить `pantheon merge request`, а не звать нового argus. Фактов о коде в ней нет:
    review_decisions её не берёт."""
    append_carry({"v": RECORD_V, "kind": "decision-miss", "repo": [repo], "pr": pr, "sha": sha, "why": [why],
                  "by": _decision_by(event), "time": datetime.now().astimezone().isoformat(timespec="seconds")})


def _decision(event, records, repo, pr, cwd, tips, clone=None):
    """Решение шлюза для repo#pr (request_decisions): gh pr view и вершина base — каждый со сроком
    DECISION_GH_TIMEOUT и только если успевает до срока хука (_gh_fits), git — со сроком от остатка (_git_timeout).
    Не успели или gh не ответил — след _decision_miss вместо молчаливого выхода."""
    verdicts = argus_verdicts(records, repo, pr)
    if not verdicts:
        return
    if not _gh_fits(DECISION_GH_TIMEOUT):
        return _decision_miss(event, repo, pr, "", "срок хука: на gh pr view не осталось времени")
    view = _pr_view(repo, pr, DECISION_GH_TIMEOUT)
    sha = str((view or {}).get("headRefOid") or "").lower()
    base = (view or {}).get("baseRefName")
    if not SHA_RE.fullmatch(sha) or not isinstance(base, str) or not base:
        return _decision_miss(event, repo, pr, sha if SHA_RE.fullmatch(sha) else "",
                              f"gh pr view не ответил за {DECISION_GH_TIMEOUT} с или без head и base PR")
    others = list(dict.fromkeys(r["sha"] for r in reversed(verdicts) if r["sha"] != sha))
    if not others:
        return
    if not _gh_fits(DECISION_GH_TIMEOUT):
        return _decision_miss(event, repo, pr, sha, "срок хука: на вершину ветки base не осталось времени")
    # вершина base — здесь, со своим сроком: _Prints возьмёт её из памяти tips и gh со сроком GH_TIMEOUT не позовёт
    _base_tip(repo, base, tips, DECISION_GH_TIMEOUT)
    # папка сверки — клон repo (_merge_clone, metis-1199), один раз на все PR заявки: clone — память request_decisions
    clone = [] if clone is None else clone
    if not clone:
        clone.append(_merge_clone(cwd, repo))
    fp = _Prints(clone[0], repo, sha, verdicts, lambda: view, tips)
    same, differs = [], []
    fs = fp(sha)
    for h in others if fs else []:
        fa = fp(h)
        if not fa:
            continue
        if fa[0] == fs[0]:
            same.append(h)
            continue
        got = fp.merged(h)
        if got is True:
            same.append(h)
        elif got is False:
            differs.append(h)
    append_carry({"v": RECORD_V, "kind": "decision", "repo": [repo], "pr": pr, "sha": sha, "base": base,
                  "base_oid": fp.base, "same": same, "differs": differs,
                  "delta": _delta_heads(fp, sha, [h for h in others if h not in same]) if fs else [],
                  "why": list(fp.why), "by": _decision_by(event),
                  "time": datetime.now().astimezone().isoformat(timespec="seconds")})


def _delta_core(path):
    """Ядро для дельты круга argus (metis-0784): ядро шлюза (_is_core) или файл сборки окон (BUILD_ROOTS) — как
    window_core окна Touch ID. path уже сведён delta_problem."""
    return _is_core(path, CORE_FILES) or path in BUILD_ROOTS


def _delta_heads(fp, sha, heads):
    """Прошлые head с вердиктами, от которых sha — мелкая правка вне ядра (metis-0784): head — предок sha, дельта
    head..sha годится для круга argus (delta_problem с _delta_core). Только из окна _carry_heads и в бюджете сверки."""
    out = []
    for h in heads:
        if not fp.gd or fp._late():
            break
        if h in fp.allowed and _git_code(fp.gd, "merge-base", "--is-ancestor", h, sha) == (0, b"") \
                and _rename_problem(fp.gd, h, sha) is None \
                and delta_problem(_numstat(fp.gd, h, sha), core=_delta_core) is None:
            out.append(h)
    return out


def _reviewer(rec):
    """Рецензент записи — пара (session_id, agent_id): два argus одной сессии — разные рецензенты (metis-0158)."""
    return rec["by"].get("session_id") or "", rec["by"].get("agent_id") or ""


def _who(rec):
    """Чей вердикт — для текста отказа: роль, первые 8 знаков agent_id и session_id, время записи."""
    sid, aid = _reviewer(rec)
    return (f"{rec['by'].get('agent_type') or '?'} agent {aid[:8] or '—'}, сессия {sid[:8] or '—'}, "
            f"запись {rec.get('time') if isinstance(rec.get('time'), str) else '?'}")


def argus_verdicts(records, repo, pr):
    """Вердикты argus («принять», «вернуть») на PR repo#pr — на любом head, по порядку записи."""
    return [r for r in records if r["kind"] in ("accept", "reject") and r["by"].get("agent_type") == "argus"
            and r["pr"] == pr and repo in [x.lower() for x in r["repo"]]]


def head_verdicts(verdicts, sha):
    """Вердикты на head sha: (latest — рецензент → его последний вердикт на sha, порядок по первой записи; direct —
    «принять» из latest, записанные после отсечки _floor; cut — пары («принять» до отсечки, «вернуть» отсечки)).
    Прямое «принять» на sha — тоже только после отсечки (argus-b r2): откат force-push на head, принятый до
    «вернуть». Общее для шлюза (gate_problem) и push в принятый PR (accepted_push_problem, metis-0794)."""
    latest = {}
    for r in verdicts:
        if r["sha"] == sha:
            latest[_reviewer(r)] = r
    floor = _floor(verdicts)
    pos = {id(r): i for i, r in enumerate(verdicts)}
    cut = [(r, verdicts[floor]) for r in latest.values() if r["kind"] == "accept" and pos[id(r)] <= floor]
    direct = [r for r in latest.values() if r["kind"] == "accept" and pos[id(r)] > floor]
    return latest, direct, cut


# --- push в принятый PR (metis-0794, «да» владельца 04.11 13:00) ------------------------------------------------
# Новый коммит в ветке PR сжигает вердикты argus на прошлом head и требует нового круга. Если на текущем head PR
# «принять» уже столько, сколько нужно для слияния, а «вернуть» нет, долг ревью (Д, С) в этот PR не тянут: он идёт
# задачей, а PR — к слиянию (roles/_ref/merge-rounds.md, «Находки ревью: Б, Д, С»). Счёт — как у шлюза и итога
# `pantheon review status`: последний вердикт каждого рецензента на head (head_verdicts), «принять» с перечнем (Б6),
# в PR ядра — только на Opus (opus_problem) и их CORE_ACCEPTS, а в лёгком PR ядра (light_pr, metis-1065) — одно
# Opus с effort high (light_accept), как в шлюзе владельца; вне ядра — одно. Ядро ли — _core_problem шлюза; файлы
# не получены или сборку окон не проверить — считаем ядром (нужно больше «принять», реже отказ). Файлы PR
# запрашиваются вместе с gh pr view, параллельно (metis-0809): по очереди второй gh не укладывался в срок хука, и PR
# вне ядра считался ядром. Принудительная отправка (--force, --force-with-lease, +ветка) судится так же: amend и
# force сжигают вердикты, как новый коммит (metis-0809, случай #296). Push пропускается: нет записей «принять» на
# вершине ветки, ветка remote по адресу (не имени), PR не открыт, не та ветка, другой head, конфликт с base,
# отправляется тот же коммит, строка «Б: <причина>» в новых коммитах PR (правка блокера от argus или владельца, красные
# тесты; свои коммиты ветки и слияния — _push_says_why, metis-0884; коммиты base — main, подтянутый слиянием, — не в
# счёт, metis-0809), подтянут base без правок (в новых
# коммитах есть слияние, а собственный дифф PR — отпечаток _fingerprint, как у переноса «принять» шлюзом, — тот же
# или его не посчитать), сбой git или gh. Модель угроз — ошибка агента, не обход (README guard).
CORE_ACCEPTS = 2  # «принять» argus на Opus в PR ядра — как MIN_ACCEPTS шлюза владельца (pantheon/lib/merge.py)
PUSH_REMOTE_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")  # имя remote, а не адрес
PUSH_BLOCKER_RE = re.compile(r"^Б[0-9]*:[ \t]*\S", re.M)  # «Б: …», «Б1: …» — новый коммит правит блокер
PUSH_GH_MARGIN = 0.5  # с сверх GH_TIMEOUT: меньше осталось до срока хука — gh не зовём (fail-open, а не отказ по сроку)
PUSH_VIEW_FIELDS = "headRefOid,headRefName,baseRefOid,baseRefName,changedFiles,state,mergeable"


def _gh_fits(timeout=GH_TIMEOUT):
    """Успеет ли ещё один gh со сроком timeout до своего срока хука (таймер ITIMER_REAL guard_rules.set_deadline):
    нет таймера — да."""
    try:
        left = signal.getitimer(signal.ITIMER_REAL)[0]
    except (AttributeError, OSError, ValueError):
        return True
    return not left or left > timeout + PUSH_GH_MARGIN


def push_accepts(records, repo, pr, sha, core, view, light=False):
    """Сколько «принять» argus засчитано на head sha PR repo#pr для слияния; 0 — есть «вернуть» в силе на sha (последний
    вердикт рецензента) или «принять» нет. core — PR ядра: «принять» не на Opus выбывает, как в шлюзе (weak). view —
    ответ gh pr view PR: «принять» на другой base PR (base_counts, metis-0965) и с полем «вернули», которое называет
    рецензента без «вернуть» на PR (returned_lie, metis-0497), не в счёт, как в шлюзе (Д6 долга #388). light — лёгкий
    PR ядра (metis-1065): в счёт только «принять» Opus с effort high по транскрипту (light_accept)."""
    verdicts = [r for r in argus_verdicts(records, repo, pr) if r["kind"] != "accept" or base_counts(r, view)]
    verdicts = [r for r in verdicts if not (r["kind"] == "accept" and returned_lie(r, verdicts))]
    if core:
        verdicts = [r for r in verdicts if not (r["kind"] == "accept" and checklist_ok(r) and opus_problem(r))]
    if light:
        verdicts = [r for r in verdicts if r["kind"] != "accept" or light_accept(r)]
    latest, direct, _ = head_verdicts(verdicts, sha)
    if any(r["kind"] == "reject" for r in latest.values()):
        return 0
    return sum(1 for r in direct if checklist_ok(r))


def _push_bases(d, remote, view):
    """Коммиты base PR в git папки: baseRefOid из gh и вершина ветки base у remote (refs/remotes/<remote>/<base>) —
    то, что подтягивают слиянием. Список sha (0–2): чего нет в git папки, того нет и в списке."""
    out = []
    name = view.get("baseRefName")
    refs = [str(view.get("baseRefOid") or "").lower()]
    if isinstance(name, str) and BRANCH_RE.fullmatch(name):
        refs.append(f"refs/remotes/{remote}/{name}")
    for ref in refs:
        if not ref:
            continue
        got = (_git(d, "rev-parse", "--verify", "-q", f"{ref}^{{commit}}") or "").strip().lower()
        if SHA_RE.fullmatch(got) and got not in out:
            out.append(got)
    return out


def _push_base_merged(d, repo, view, tip, new, bases):
    """Подтянут base без правок: в коммитах tip..new вне base есть слияние, а собственный дифф PR (отпечаток
    _fingerprint от merge-base с base) на new тот же, что на tip, — шлюз перенесёт «принять» сам. Оба отпечатка — от
    одной базы, живой вершины ветки base у remote (последний из bases; нет её — baseRefOid), как у шлюза (metis-1249):
    baseRefOid GitHub обновляет с опозданием, и отпечаток tip от старой base нёс бы правки, уже влитые в base, — чистое
    подтягивание выглядело бы правкой. Отпечаток не посчитать (не клон, shallow, нет коммита base) — тоже да: сбой git
    — пропуск. Слияния нет — нет."""
    merges = _git(d, "rev-list", "--merges", f"{tip}..{new}", "--not", *bases)
    if merges is None:
        return True
    if not merges.strip():
        return False
    if not bases:
        return True
    gd, _ = _carry_git(d, repo, bases[-1])
    if gd is None:
        return True
    old, _ = _fingerprint(gd, bases[-1], tip)
    cur, _ = _fingerprint(gd, bases[-1], new)
    return old is None or cur is None or old == cur


def _push_says_why(d, tip, new, bases):
    """Есть ли в новых коммитах «Б: <причина>»; git не ответил — да (сбой — пропуск, как в правиле push). Берутся только
    свои коммиты ветки и сообщения слияний (--first-parent): «Б:» из подтянутой чужой ветки не в счёт. Переписанная
    ветка (tip не предок new: amend, rebase) — сообщение, дословно бывшее у старых коммитов, не новое (metis-0884)."""
    msgs = _git(d, "log", "--first-parent", "-z", "--format=%B", f"{tip}..{new}", "--not", *bases)
    if msgs is None:
        return True
    found = [m.strip() for m in msgs.split("\0") if PUSH_BLOCKER_RE.search(m)]
    if not found:
        return False
    old = _git(d, "log", "-z", "--format=%B", tip, "--not", new, *bases)
    return old is None or bool(set(found) - {m.strip() for m in old.split("\0")})


def _light_again(repo, pr, tip, view):
    """Лёгкий PR ядра в правиле push (metis-1065): файлы шли параллельно с gh pr view, push в PR между запросами дал бы
    файлы другого head — после них gh pr view ещё раз, head, base и changedFiles те же (light_same_head), и файлы
    compare base...tip (привязаны к коммиту, metis-1073) тоже лёгкие. Время хука кончилось или gh не ответил — не
    лёгкий."""
    if not _gh_fits():
        return False
    got = _gh_json(["pr", "view", str(pr), "-R", repo, "--json", "headRefOid,baseRefName,changedFiles"])
    if not light_same_head(view, got[0] if isinstance(got, list) and len(got) == 1 else None, tip):
        return False
    base = str(view.get("baseRefName") or "").replace("%", "%25").replace("#", "%23")
    if not base or not _gh_fits():
        return False
    cmp = _gh_json(["api", f"repos/{repo}/compare/{base}...{tip}"])
    one = cmp[0] if isinstance(cmp, list) and len(cmp) == 1 and isinstance(cmp[0], dict) else {}
    return light_pr(one.get("files"), view.get("changedFiles"))[0]


def accepted_push_problem(d, remote, pairs):
    """Текст отказа push в принятый PR или None (metis-0794). d — папка git, remote — имя remote из команды или
    @{push}, pairs — [(что отправляется, ветка назначения)] (guard_rules._push_parse)."""
    if not remote or not PUSH_REMOTE_RE.fullmatch(remote):
        return None
    records = read_records()
    if not records:
        return None
    url = (_git(d, "remote", "get-url", remote) or "").strip()
    repo = _repo_tail(_remote_id(url)) if url else ""
    if not REPO_RE.fullmatch(repo):
        return None
    for src, dst in pairs:
        tip = (_git(d, "rev-parse", "--verify", "-q", f"refs/remotes/{remote}/{dst}^{{commit}}") or "").strip().lower()
        prs = sorted({r["pr"] for r in records if r["kind"] == "accept" and r["sha"] == tip
                      and r["by"].get("agent_type") == "argus" and repo in [x.lower() for x in r["repo"]]})
        if not SHA_RE.fullmatch(tip) or not prs:
            continue
        new = (_git(d, "rev-parse", "--verify", "-q", f"{src}^{{commit}}") or "").strip().lower()
        if not SHA_RE.fullmatch(new) or new == tip:
            continue
        for pr in prs[:2]:
            if not _gh_fits():
                return None
            # файлы PR — параллельно с gh pr view (metis-0809): оба gh укладываются в один GH_TIMEOUT
            box = []
            th = threading.Thread(target=lambda pr=pr, box=box: box.append(_pr_files(repo, pr)), daemon=True)
            th.start()
            got = _gh_json(["pr", "view", str(pr), "-R", repo, "--json", PUSH_VIEW_FIELDS])
            view = got[0] if isinstance(got, list) and len(got) == 1 and isinstance(got[0], dict) else None
            if view is None or str(view.get("state") or "").upper() != "OPEN" or view.get("headRefName") != dst \
                    or str(view.get("headRefOid") or "").lower() != tip \
                    or str(view.get("mergeable") or "").upper() == "CONFLICTING":
                continue
            # «Б:» — только в коммитах PR: коммиты base (main, подтянутый слиянием) не в счёт (metis-0809)
            bases = _push_bases(d, remote, view)
            if _push_says_why(d, tip, new, bases) or _push_base_merged(d, repo, view, tip, new, bases):
                continue
            n, need = push_accepts(records, repo, pr, tip, True, view), CORE_ACCEPTS
            if n < need and push_accepts(records, repo, pr, tip, False, view) >= 1:
                th.join(GH_TIMEOUT)
                if box and _core_problem(repo, pr, tip, view, box[0]) is None:
                    n, need = push_accepts(records, repo, pr, tip, False, view), 1
            # лёгкий PR ядра (metis-1065): хватает одного «принять» argus Opus с effort high, как в шлюзе владельца
            if n < need and push_accepts(records, repo, pr, tip, True, view, light=True) >= 1:
                th.join(GH_TIMEOUT)
                if box and light_pr(box[0], view.get("changedFiles"))[0] and _light_again(repo, pr, tip, view):
                    n, need = push_accepts(records, repo, pr, tip, True, view, light=True), 1
            if n >= need:
                return (f"Правило push: PR {repo}#{pr} уже принят на {tip[:12]} — «принять» argus {n} (нужно {need}), "
                        "«вернуть» нет. Новый коммит в ветке (и amend с принудительной отправкой) сожжёт эти вердикты "
                        "и потребует нового круга ревью. Долг ревью (Д, С) в принятый PR не тянут: заведи задачу "
                        "`pantheon task new … --from ревью`, а PR веди к слиянию (ядро — `pantheon merge request "
                        + str(pr) + "`, иначе gh pr merge через шлюз). Подтянуть base без правок — `git merge "
                        f"{remote}/<base>` без своих коммитов: собственный дифф PR тот же, push пройдёт, а шлюз "
                        "перенесёт «принять» сам; с правкой конфликта — строка «Б: …» и новый круг. Правка "
                        "блокера (Б от argus или владельца, красные тесты) — строка «Б: <причина>» в сообщении нового "
                        "своего коммита ветки или слияния (не в подтянутой ветке и не дословно прежнее после amend), тогда push пройдёт; «вернуть» argus на этот head тоже снимает остановку.")
    return None


def gate_problem(event, policy, repo_name, cmd_repos, numbers, auto, heads, advice, protect, cwd=None):
    """Запор (P1-4): то, что проверено, — ровно то, что сливается. Текст отказа, None или Allow — пропуск с
    предупреждениями CI (metis-0650)."""
    if auto:
        return f"без --auto: сливается сейчас ровно проверенный PR, а не позже сам. {advice}"
    if len(numbers) != 1:
        return f"ровно один номер PR: шлюз слияния сверяет записи на этот PR. {advice}"
    if len(heads) != 1 or not SHA_RE.fullmatch((heads[0] or "").lower()):
        return ("нужен ровно один --match-head-commit <SHA 40 знаков> — коммит, который проверили тесты и argus "
                f"(GitHub сольёт, только если PR на нём). {advice}")
    sha, pr = heads[0].lower(), numbers[0]
    allowed = policy.get("merge_repos")
    allowed = allowed.get(repo_name) if isinstance(allowed, dict) and repo_name else None
    allowed = {r.strip().lower() for r in allowed if isinstance(r, str)} if isinstance(allowed, list) else set()
    tails = sorted({_repo_tail(r) for r in cmd_repos})
    bad = [t for t in tails if t not in allowed]
    if bad:
        return (f"репозиторий {', '.join(bad)} не из [merge_repos] направления {repo_name or '?'} в policy.toml: "
                f"сливать можно только перечисленные там. Нужен — попроси Метиду добавить. {advice}")
    if len(tails) != 1:
        return (f"у папки несколько репозиториев ({', '.join(tails)}) — укажи нужный: gh pr merge {pr} -R "
                f"<owner/repo> --match-head-commit {sha} --merge. {advice}")
    repo = tails[0]
    records = read_records()
    if records is None:
        return ("журнал проверок ~/.local/state/pantheon/merge-gate/records.jsonl не читается (симлинк или сбой) — "
                f"записи не сверить. {MERGE_OWNER}")
    no_tests = None
    if not any(r["kind"] == "tests" and r["sha"] == sha and repo in [x.lower() for x in r["repo"]] for r in records):
        no_tests = (f"нет записи тестов на {repo}@{sha[:12]}: в чистом дереве на этом коммите запусти "
                    f"`pantheon review test -- <команда тестов>` (запишет хук guard).{narrow_hint(repo)} Тесты долгие: "
                    f"запускай `pantheon review test` не в фоне, с timeout до 600000 мс (у Bash по умолчанию 120 с). "
                    f"Тестам нужен порт или сокет, которых в окне нет, — `pantheon outside test --wait 590` в той же "
                    f"копии (запись tests сделает плановый проход; dev-сервер — `pantheon outside serve --sha {sha} "
                    f"--wait 120`)")
        # metis-1305: у репозитория из CI_FULL_TESTS запись заменяет зелёный обязательный CI — решает _ci_problem ниже
        if not repo_entry(CI_FULL_TESTS, repo):
            return f"{no_tests}. {advice}"

    def mine(r, kinds, who):
        return (r["kind"] in kinds and r["by"].get("agent_type") == who and r["pr"] == pr and r["sha"] == sha
                and repo in [x.lower() for x in r["repo"]])

    # вердикты argus на PR — на любом head (metis-0415): «вернуть» привязано к PR, «принять» переносится по отпечатку
    pr_verdicts = argus_verdicts(records, repo, pr)
    seen_view = []
    seen_files = []
    tips = {}  # вершины base — один gh на шлюз (metis-0974)

    def pr_view():
        if not seen_view:
            seen_view.append(_pr_view(repo, pr))
        return seen_view[0]

    pr_verdicts, off_base = _split_off_base(pr_verdicts, pr_view)  # metis-0965

    def pr_files():
        # один запрос файлов на шлюз: сбой (None) не повторяется в _core_problem, а даёт там отказ — иначе удачный
        # второй запрос пропустил бы PR с правкой version мимо _version_problem (argus-b PR #153 Б1)
        if not seen_files:
            seen_files.append(_pr_files(repo, pr))
        return seen_files[0]

    # защиты (metis-0176, simplify п. 9): «принять» не на Opus не засчитывается — как будто его нет — только в PR,
    # который задевает ядро; вне ядра один argus на любой модели. «Вернуть» любой модели в силе, «принять» без перечня
    # остаётся, чтобы отказ Б6 ниже сказал о перечне. Ядро ли — по тому же _core_problem, что и Д3; не удалось
    # проверить (gh не ответил, список файлов неполон) — считаем ядром: строже, а отказ Д3 ниже всё равно будет
    weak = [r for r in pr_verdicts if protect and r["kind"] == "accept" and checklist_ok(r) and opus_problem(r)]
    if weak:
        view = pr_view()
        if view is not None and _core_problem(repo, pr, sha, view, pr_files(), cwd, tips) is None:
            weak = []
    verdicts = [r for r in pr_verdicts if not any(r is w for w in weak)]
    # metis-0497: поле «вернули» называет рецензента без «вернуть» на PR — поле врёт, «принять» не в счёт
    lied = [(r, returned_lie(r, pr_verdicts)) for r in verdicts if r["kind"] == "accept"]
    lied = [(r, bad) for r, bad in lied if bad]
    verdicts = [r for r in verdicts if not any(r is x for x, _ in lied)]

    fp = _Prints(cwd, repo, sha, pr_verdicts, pr_view, tips)

    def why_fp():
        return (" Перенос не сверен: " + "; ".join(fp.why) + ".") if fp.why else ""

    held = _held(verdicts, sha, fp)
    if held:
        return (f"«вернуть» (reject) на {repo}#{pr} от {'; '.join(_who(r) + ' на ' + r['sha'][:12] for r in held)}: "
                "«вернуть» привязано к PR, а не к коммиту. Его снимает «принять» с перечнем, записанное после него: "
                "того же рецензента (верни ему исправление) или свежее «принять» argus на новый коммит "
                f"{sha[:12]} с другим кодом — `pantheon review accept {repo} {pr} {sha} {CHECKLIST_HINT}`. «Принять» "
                "другого argus на тот же коммит, на коммит с тем же кодом, что у «вернуть» (и на сливаемый), или с "
                "другой merge-base «вернуть» не перекрывает; код не посчитан — тоже."
                + why_fp() + _empty_field_hint(verdicts) + _unreported_hint(verdicts, repo, pr) + f" {advice}")
    latest, direct, cut = head_verdicts(verdicts, sha)
    carried = [] if direct else _carried(verdicts, sha, fp, cut, fp.merged)
    # metis-1445: ревью ядра отложено владельцем ([merge_core_review]) — любой PR без «принять» argus, остальной шлюз
    # (тесты или CI, у ядра строка согласия Touch ID, version) в силе; без журнала и тревоги ниже — отказ
    unreviewed = None
    if not direct and not carried and protect and repo in CORE_REVIEW_REPOS and core_review_off(policy) \
            and pr_view() is not None:
        unreviewed = core_review_skip(policy, repo, protect, pr_view(),
                                      _core_problem(repo, pr, sha, pr_view(), pr_files(), cwd, tips))
    if not direct and not carried and unreviewed is None:
        lied_here = [(r, bad) for r, bad in lied if r["sha"] == sha]
        if lied_here:
            return (f"«принять» на {repo}#{pr}@{sha[:12]} от "
                    f"{'; '.join(_who(r) + ' (вернули: ' + ', '.join(bad) + ')' for r, bad in lied_here)} не в счёт: "
                    "поле «вернули» в поручении argus называет рецензента, чьего «вернуть» на этом PR в журнале нет "
                    "(metis-0497). В «вернули» — пары agent8/сессия8 из `pantheon review status` тех, чей последний "
                    "вердикт — «reject»; поправь поручение и повтори круг тем же argus." + f" {advice}")
        fs = fp(sha) if weak else None
        weak_used = [r for r in weak if r["sha"] == sha or (fs and fp(r["sha"]) and fp(r["sha"])[0] == fs[0])]
        if weak_used:
            unfilled = any(UNFILLED_ID.search(r["checklist"]["ran"]) for r in weak_used)
            return (f"«принять» на {repo}#{pr}@{sha[:12]} от "
                    f"{'; '.join(_who(r) + ' на ' + r['sha'][:12] + ' (' + opus_problem(r) + ')' for r in weak_used)}"
                    " — не на Opus: "
                    "в PR, который задевает ядро защит (или ядро не проверить), шлюз засчитывает только проверку argus "
                    "на модели claude-opus (--ran начинается с «модель: claude-opus»). Проверку повторяет argus на Opus и записывает `pantheon review accept "
                    f"{repo} {pr} {sha} --ran \"модель: claude-opus-…, что запустил\" …`."
                    + (f" Кроме того, {UNFILLED_ID_HINT}." if unfilled else "") + f" {advice}")
        return (f"нет «принять» от argus на {repo}#{pr}@{sha[:12]}: позови argus, он проверит и запишет "
                f"`pantheon review accept {repo} {pr} {sha} {CHECKLIST_HINT}`. «Принять» с прошлого head PR переходит "
                "на новый, только если собственный дифф PR от merge-base с живой вершиной base PR тот же (кроме "
                "номера версии в plugin.json) или прошлый head, слитый с этой merge-base без конфликтов, даёт ровно "
                "новый, и «принять» записано после каждого «вернуть» PR." + why_fp()
                + (f" Дифф тот же у «принять» {'; '.join(_who(a) + ' на ' + a['sha'][:12] for a, _ in cut)}, но оно "
                   f"записано раньше «вернуть» {_who(cut[0][1])} на {cut[0][1]['sha'][:12]}: после «вернуть» старое "
                   "«принять» не засчитывается ни на своём head, ни переносом (откат к принятому коду), нужен свежий "
                   "argus." if cut else "")
                + _off_base_hint(off_base, pr_view())
                + f" {advice}")
    old = [r for r in direct if not checklist_ok(r)]
    if old:
        return (f"«принять» на {repo}#{pr}@{sha[:12]} от {'; '.join(_who(r) for r in old)} — без перечня "
                f"проверенного (Б6): запись старого формата или неполная. Тот же argus, повтори `pantheon review "
                f"accept {repo} {pr} {sha} {CHECKLIST_HINT}`. {advice}")
    me = ((event or {}).get("session_id") or "", (event or {}).get("agent_id") or "")
    if me in latest or me in {_reviewer(r) for r in carried}:
        return (f"рецензент и сливающий — одна и та же сессия: «принять» должен дать отдельный argus, а среди "
                f"рецензентов {repo}#{pr}@{sha[:12]} — и сливающий. {advice}")
    if advice == MERGE_PRODUCT:
        ui = None if any(mine(r, ("talos",), "talos") for r in records) else \
            _ui_problem(policy, repo_name, sha, pr_view(), pr_files())
        if ui:
            return (f"продукт — нет проверки talos на {repo}#{pr}@{sha[:12]} ({ui}): позови talos, он проверит живое "
                    f"приложение и запишет `pantheon review talos {repo} {pr} {sha}` (talos не переносится "
                    f"с прошлого head). {advice}")
        if not _alert_ok(repo, pr):
            return (f"продукт — нет строки «что ушло» в ~/ai/pantheon/alerts.md со ссылкой {repo}#{pr} и словом "
                    f"«откат»: `pantheon alert \"{repo}#{pr}: что ушло; откат: <команда>\"`. {advice}")
    view = pr_view()
    if view is None:
        return (f"{CI_NONE}: gh pr view {pr} -R {repo} не ответил — без него не сверить ни проверки GitHub, ни "
                f"файлы PR (ядро), повтори позже. {advice}")
    if protect:
        files = pr_files()
        why = _version_problem(files)
        if why:
            return f"{why}. {MERGE_VERSION}. {advice}"
        why = _core_problem(repo, pr, sha, view, files, cwd, tips)
        # Д3 через Touch ID (metis-0285) или фразу владельца (metis-0959): его согласие на этот PR и этот SHA — строка
        # тика в owner-log. Пускает
        # только задетое ядро; сбой gh, неполный список файлов и другой head — отказ и со строкой
        if why and not (why.startswith(MERGE_CORE_HIT) and owner_approved(repo, pr, sha)):
            return f"{why}. {MERGE_PROTECT}"
    if no_tests is not None:
        # metis-1306 (Д1 argus #523): PR правит workflow или команду полного набора — CI вместо записи не засчитан
        why = ci_full_files_problem(repo, _pr_paths(pr_files(), view.get("changedFiles")))
        if why:
            return f"{no_tests} ({why}). {advice}"
    # узкая запись тестов на запасном пути — в защитах, у PR ядра и пачки тоже (metis-0734, 1050)
    why, notes = _ci_problem(repo, pr, sha, view, narrow=cwd, no_tests=no_tests)
    if why:
        return f"{why}. {advice}"
    import migration_gate   # metis-1438; по первому обращению, как hashlib в _fingerprint
    why = migration_gate.problem(repo, pr, sha, pr_files(), view.get("changedFiles"),
                                 lambda: owner_approved(repo, pr, sha)
                                 or migration_gate.owner_said_yes(G.STATE_DIR, repo, pr, sha))
    if why:
        return f"{why}. {advice}"
    if carried:
        try:
            append_carry({"v": RECORD_V, "kind": "carry", "repo": [repo], "pr": pr, "sha": sha, "base": fp.base,
                          "fp": fp(sha)[0], "by": {"session_id": me[0], "agent_id": me[1]},
                          "from": [{"sha": r["sha"], "by": r["by"], "time": r.get("time")} for r in carried],
                          "time": datetime.now().astimezone().isoformat(timespec="seconds")})
        except (OSError, TypeError, ValueError) as e:
            return (f"перенос «принять» на {repo}#{pr}@{sha[:12]} не записать в журнал "
                    f"~/.local/state/pantheon/merge-gate/carry.jsonl ({e}) — без записи переноса шлюз не пускает. "
                    f"{MERGE_OWNER}")
    if unreviewed is not None:
        try:
            note_unreviewed(repo, pr, sha, unreviewed, me)
        except (OSError, TypeError, ValueError) as e:
            return (f"ядро {repo}#{pr}@{sha[:12]} без ревью ({CORE_REVIEW_TASK}): журнал "
                    f"~/.local/state/pantheon/logs/{CORE_REVIEW_JOURNAL} или тревога alerts.md не записаны ({e}) — "
                    f"без записи шлюз не пускает. {MERGE_OWNER}")
        notes = list(notes) + [f"ядро без ревью argus до {unreviewed['until']} ({unreviewed['decision']}, "
                               f"{CORE_REVIEW_TASK}) — записано в журнал {CORE_REVIEW_JOURNAL}"]
    return allow(notes)

# аварийный путь (metis-0655): слияние, которое шлюз не пускает, а ждать нельзя, — владелец сам в своём терминале
OWNER_EMERGENCY = ("аварийный путь — `gh pr merge` в собственном терминале владельца, вне Claude: guard его не "
                   "проверяет")
OWNER_CI = ("слияние из сессии без роли проверяет только CI (решение владельца 01.11, metis-0633): записи тестов и "
            "argus не нужны, а красный или незавершённый CI — отказ; CI не запускался из-за лимита минут — "
            "нужна запись полного набора тестов на этом коммите — `pantheon outside test` или `pantheon review test` "
            "(metis-0655)")


def owner_ci_problem(cwd, moved, args):
    """gh pr merge из сессии Claude без роли (окно владельца, metis-0633: #223 и #225 ушли так на красном CI) —
    только проверка CI тем же _ci_problem, без записей тестов и argus, без [merge_repos] и прочих правил ролей.
    Репозиторий — -R или remote папки cwd (не cd в команде), PR — ровно один номер, SHA — --match-head-commit, без
    него — текущий head PR. Не понять, что сливается, или gh не ответил — отказ с тем, что указать. Слово команды не
    вычислить (переменная, $(…), xargs — None в args) — отказ сразу (Д1' argus #235). Текст, None или Allow — пропуск
    с предупреждениями CI (metis-0650)."""
    if any(not isinstance(a, str) for a in args):
        return (f"слово команды не вычислить (переменная, $(…), xargs) — укажи номер PR, -R и --match-head-commit "
                f"буквально. {OWNER_CI}")
    # --admin владельцу не закрыт (судим только CI), а _merge_args на нём обрывает разбор
    _, repos, numbers, _, heads = _merge_args([a for a in args if a != "--admin" and not a.startswith("--admin=")])
    if len(numbers) != 1:
        return f"укажи один номер PR: без него CI не сверить. {OWNER_CI}"
    pr = numbers[0]
    if repos:
        tails = {_repo_tail(_repo_arg(r)) for r in repos}
    elif moved:
        return f"с cd в команде укажи репозиторий: gh pr merge {pr} -R <owner/repo>. {OWNER_CI}"
    else:
        remotes, resolved = _git_remotes(cwd), _gh_resolved(cwd)
        tails = {_repo_tail(r) for r in (remotes or []) + (resolved or [])}
        if not remotes or resolved is None:
            return f"не понять репозиторий папки — укажи -R <owner/repo>. {OWNER_CI}"
    if len(tails) != 1:
        return f"репозиторий не один ({', '.join(sorted(tails))}) — укажи -R <owner/repo>. {OWNER_CI}"
    return _gh_in_time(_owner_ci_view, tails.pop(), pr, heads)


def _owner_ci_view(repo, pr, heads):
    """Хвост owner_ci_problem: gh pr view и CI — под сроком хука _gh_in_time (metis-1146)."""
    view = _pr_view(repo, pr)
    if view is None:
        return f"{CI_NONE}: gh pr view {pr} -R {repo} не ответил — повтори позже. {OWNER_CI}"
    head = (heads[0] or "").lower() if len(heads) == 1 else str(view.get("headRefOid") or "").lower()
    if len(heads) > 1 or not SHA_RE.fullmatch(head):
        return f"--match-head-commit — один SHA из 40 знаков или без него. {OWNER_CI}"
    why, notes = _ci_problem(repo, pr, head, view, owner=True)
    return f"{why}. {OWNER_CI}" if why else allow(notes)


# Слияние PR через API (metis-0663): REST `PUT repos/{owner}/{repo}/pulls/{N}/merge` (поле sha — тот же смысл, что
# --match-head-commit) и GraphQL. Для записи gh api в сессии без роли — одно правило fail closed (фоновая проверка
# 02.11): шлюз разбирает только простую форму, всё прочее — отказ, а не пропуск. Адрес — после api_norm (%XX, //, ./).
# Ветка в ветку (`…/merges`, mergeBranch) — не PR, это push в base. Модель угроз — ошибка агента, а не обход: новые
# формы той же природы — остаток README guard, а не новый разбор.
API_FLAGS_VALUE = ("-X", "--method", "-f", "-F", "--field", "--raw-field", "-H", "--header", "--input", "-q", "--jq",
                   "-t", "--template", "-p", "--preview", "--cache", "-R", "--repo", "--hostname")
API_FLAGS_BOOL = ("--paginate", "--slurp", "-i", "--include", "--silent", "--verbose", "--allow-escape-sequences")
API_FLAGS_EQ = tuple(f + "=" for f in API_FLAGS_VALUE if f.startswith("--"))
API_FIELD_FLAGS = ("-f", "-F", "--field", "--raw-field")
API_OUTPUT_FLAGS = ("-q", "--jq", "-t", "--template")  # фильтр вывода: значение — не адрес и не запрос
API_REST_MERGE = re.compile(r"(?:https://api\.github\.com/|/)?repos/([^/?#\s]+)/([^/?#\s]+)/pulls/([^/?#\s]+)/merge",
                            re.I)
API_GQL_PATH = re.compile(r"(?:^|/)graphql/?(?:$|[?#])", re.I)
API_MERGE_GQL = re.compile(r"\b(?:mergePullRequest|enablePullRequestAutoMerge|enqueuePullRequest)\b", re.I)
API_MERGE_HINT = ("сливай `gh pr merge N -R <owner/repo> --match-head-commit <SHA>` — его шлюз сверяет CI так же")
API_UNKNOWN = f"слово не вычислить (переменная, $(…)) — {API_MERGE_HINT}"


def api_norm(word):
    """Слово gh api, как его поймёт сервер: %XX раскрыты, `//` схлопнуты, сегменты `./` убраны."""
    w = re.sub(r"%([0-9A-Fa-f]{2})", lambda m: chr(int(m[1], 16)), word)  # без urllib.parse: +9 мс на вызов хука
    w = re.sub(r"(?<!:)/{2,}", "/", w)
    while True:
        w2 = re.sub(r"(^|/)\.(?:/|$)", r"\1", w)
        if w2 == w:
            return w
        w = w2


def api_words(words):
    """Слова gh api (без api; флаги до api тоже) → (pos, fields, bad): pos — позиционные слова по порядку (адрес —
    первое, после `--` — все), fields — (флаг, значение) у флагов со значением, bad — первый склеенный или незнакомый
    флаг (`-XPUT`, `-iX`, `-fsha=…`) или None. Невычислимое слово — None на своём месте: в pos или значением флага."""
    pos, fields, bad, i = [], [], None, 0
    while i < len(words):
        w = words[i]
        if w == "--":
            pos += words[i + 1:]
            break
        if w is None or not w.startswith("-") or w == "-":
            pos.append(w)
            i += 1
        elif w in API_FLAGS_VALUE and i + 1 < len(words):
            fields.append((w, words[i + 1]))
            i += 2
        elif w in API_FLAGS_BOOL:
            i += 1
        elif w.startswith(API_FLAGS_EQ):
            fields.append(tuple(w.split("=", 1)))
            i += 1
        else:
            bad = bad or w
            i += 1
    return pos, fields, bad


def api_loose(words):
    """Невычислимое позиционное слово gh api рядом с другим (`gh api …/merge $F`, `gh api $URL $F`) может оказаться
    флагом записи (-X PUT, -f …): по словам запись не видна, но и не исключена. Единственный адрес и значения флагов
    (`gh api repos/o/r/pulls/$N --jq .merged`) флагом не станут — это чтение (Д1 argus #257).
    Остаток (metis-0684): одно невычислимое позиционное слово, которое bash или zsh развернут в несколько (массив
    `"${A[@]}"`, переменная без кавычек), — пос. слово одно, и запись с merge проходит без CI; защита от ошибки, а не
    от обхода."""
    pos = api_words(words)[0]
    return None in pos and len(pos) > 1


def api_says_merge(words):
    """Слово merge в словах gh api, кроме значений фильтров вывода -q, --jq, -t, --template (`--jq .merged`)."""
    pos, fields, bad = api_words(words)
    return any("merge" in (w or "").casefold() for w in pos + [bad] + [v for f, v in fields if f not in API_OUTPUT_FLAGS])


def api_merge_path(p):
    """Адрес (после api_norm) похож на слияние PR: в сегментах после repos/<owner>/<repo>/ — во всём адресе, если такой
    части нет, — есть сегмент pulls, а за ним сегмент со словом merge. Имя репозитория (`repos/o/merge-bot/pulls`) и
    ветки (`…/git/refs/heads/fix-pulls-merge`) не в счёт (Д5 argus #257)."""
    m = re.search(r"(?:^|/)repos/[^/?#]*/[^/?#]*", p, re.I)
    segs = re.split(r"[/?#]", (p[m.end():] if m else p).lower())
    return "pulls" in segs and any("merge" in s for s in segs[segs.index("pulls") + 1:])


def api_merge_args(words):
    """Слова gh api с записью (без api; флаги до api тоже) → None — не слияние PR; строка — отказ; список — слова
    gh pr merge для owner_ci_problem: номер, -R owner/repo из адреса (у `{owner}/{repo}` -R нет — gh берёт репозиторий
    папки, его так же находит owner_ci_problem), --match-head-commit из каждого поля sha.
    Отказ (fail closed): адрес не вычислить; флаг склеенный (`-XPUT`, `-iX`, `-fsha=…`) или незнакомый; `..` в адресе;
    адрес слияния (api_merge_path) — не ровно repos/<owner>/<repo>/pulls/<N>/merge (полный адрес — только
    https://api.github.com/; CI сверяется на github.com), --hostname не github.com; адрес graphql — не ровно `graphql`,
    или поле из файла (`-F x=@f`, `--input`), или мутация слияния (mergePullRequest, enablePullRequestAutoMerge,
    enqueuePullRequest). Невычислимое значение флага или лишнее слово — отказ только у адреса слияния и graphql:
    `-f body="$B"` на …/issues/N/comments слиянием не станет (Д2 argus #257)."""
    pos, fields, bad = api_words(words)
    if bad:
        return (f"флаг {bad[:40]} шлюз не разбирает (склеенный или незнакомый) — пиши флаги отдельными словами: "
                f"-X PUT, -f sha=… — или {API_MERGE_HINT}")
    if pos[:1] == [None]:
        return API_UNKNOWN
    unknown = None in pos or any(v is None for _, v in fields)
    # адрес — первое позиционное слово, но невычислимое слово рядом может оказаться флагом и сдвинуть его
    # (`gh api repos/o/r/issues/1 $X repos/o/r/pulls/7/merge -X PUT`): при лишнем слове любой известный адрес слияния
    # или graphql среди позиционных слов и значений полей — отказ (фоновая проверка безопасности 02.11, круг 3)
    if unknown and len(pos) > 1 and any(w and (api_merge_path(api_norm(w)) or API_GQL_PATH.search(api_norm(w)))
                                        for w in pos[1:] + [v for _, v in fields]):
        return API_UNKNOWN
    if any(v and API_MERGE_GQL.search(v) for _, v in fields):
        return (f"слияние через GraphQL (mergePullRequest, enablePullRequestAutoMerge, enqueuePullRequest) шлюз не "
                f"разбирает — {API_MERGE_HINT}")
    p = api_norm(pos[0] if pos else "")
    if ".." in p:
        return f"`..` в адресе ({p[:80]}) шлюз не разбирает — {API_MERGE_HINT}"
    if API_GQL_PATH.search(p):
        if not re.fullmatch(r"/?graphql", p, re.I):
            return f"адрес graphql не в форме `graphql` ({p[:80]}) — {API_MERGE_HINT}"
        if unknown:
            return API_UNKNOWN
        if any(f in ("--input", "-F", "--field") and (f == "--input" or "=@" in v) for f, v in fields):
            return f"запрос graphql из файла (-F …=@файл, --input) шлюз не проверяет — слияние ли это, не видно — {API_MERGE_HINT}"
        return None
    if not api_merge_path(p):
        return None
    if unknown:
        return API_UNKNOWN
    m = API_REST_MERGE.fullmatch(p)
    if not m:
        return f"адрес слияния не в форме repos/<owner>/<repo>/pulls/<N>/merge ({p[:80]}) — {API_MERGE_HINT}"
    host = [v for f, v in fields if f == "--hostname" and v.lower() != "github.com"]
    if host:
        return (f"--hostname {host[0][:40]} — проверка CI идёт по github.com, другой хост шлюз не сверяет — "
                f"{API_MERGE_HINT}")
    owner, name, pr = m.groups()
    if not PR_RE.fullmatch(pr):
        return f"номер PR в адресе …/pulls/{pr}/merge — не число, CI не сверить — {API_MERGE_HINT}"
    args = [pr]
    if (owner, name) != ("{owner}", "{repo}"):
        if "{" in owner + name or "}" in owner + name:
            return f"репозиторий в адресе ({owner}/{name}) — плейсхолдер вперемешку с именем — {API_MERGE_HINT}"
        args += ["-R", f"{owner}/{name}"]
    for f, v in fields:
        if f in API_FIELD_FLAGS and v.startswith("sha="):
            args += ["--match-head-commit", v[4:]]
    return args


def merge_problem(role, sub, pdir, cwd, moved, args, cmd="", event=None):
    """gh pr merge (metis-0038, guard 0.5.0; запор P1-4, guard 0.5.4). Сливает главная сессия координатора
    направления или его лид (metis-0054): субагент hephaestus-<short> или apollo-<short>, где short — имя направления
    папки запуска после первого «-» (apollo-shop → shop). Дальше лид проверяется как координатор: личное, Метида,
    защиты — те же правила. Режим: защиты — cwd в папках [coordinators] metis-pantheon или репозиторий команды (-R или
    remote папки cwd) совпадает с remote этих папок: только Метида или её лид; продукт ([merge_client]) и внутреннее
    (своё направление по domains.json, для совместимости — [merge]). Затем во всех режимах — запор (gate_problem).
    Любой сбой (политика, реестр, git, журнал, gh) — отказ. Возвращает текст отказа (с тем, что делать), None или
    Allow — пропуск с предупреждениями CI (metis-0650)."""
    lead = bool(sub) and role.startswith(G.PANTHEON_ROLE_PREFIXES)
    if not lead and (role != "domain-coordinator" or sub):
        return MERGE_CLOSED
    lead_role = role
    if lead:
        role = "domain-coordinator"  # лид сливает за координатора: privileged() ниже — по роли координатора
    policy = G.load_policy()
    coords = policy.get("coordinators")
    if not isinstance(coords, dict):
        # без политики (нет policy.toml или он не разбирается) guard не знает папок защит — закрыто всем
        return "политика ~/.claude/pantheon/policy.toml не прочиталась, а без неё папки защит неизвестны. " + MERGE_OWNER
    metis = _str_list(coords.get("metis-pantheon"))
    if metis is None:
        return ("в policy.toml нет списка папок [coordinators] metis-pantheon, а без него папки защит неизвестны. "
                + MERGE_OWNER)
    metis_roots = G._norm(metis)
    conf = G.private_conf(policy)
    ppaths, pcoords = _str_list(conf["paths"]), conf["coordinators"]
    # guard читает [private] мягко (0163: неверное значение — умолчание), а шлюз слияния на неверном [private] закрыт:
    # опечатка в списке coordinators не должна молча открыть слияние координатору с личным. Пустой список [] — как у
    # guard: roles и coordinators — никого, paths — умолчание (ревью PR #35)
    raw = policy.get("private", {})
    if not isinstance(raw, dict) or any(
            k in raw and _str_list(raw[k]) is None and raw[k] != [] for k in G.DEFAULT_PRIVATE):
        ppaths = None
    if ppaths is None or not isinstance(pcoords, list) or not all(isinstance(c, str) for c in pcoords):
        return "[private] в policy.toml не разобрать, а без него неизвестно, у кого личное. " + MERGE_OWNER
    if any(G._inside(x, [pdir]) for x in G._norm(ppaths)) or any(G.privileged(policy, c, role, pdir) for c in pcoords):
        return ("координатор с доступом к личному не сливает: третье свойство (наружу) ему закрыто, как и push "
                "(SEC-13). " + MERGE_OWNER)
    domains = _merge_domains()
    if domains is None:
        return "реестр направлений ~/.local/state/pantheon/domains.json пуст или не разбирается. " + MERGE_OWNER
    name = _merge_owner(domains, pdir)
    if lead:
        # лид — только своего направления: имя роли собирает pantheon roles build из имени направления
        short = name.split("-", 1)[1] if name and name != MERGE_AMBIGUOUS and "-" in name else None
        if not short or lead_role not in {f"{b}-{short}" for b in MERGE_LEADS}:
            where = (name if short else f"у направления {name} нет лидов по имени" if name and name != MERGE_AMBIGUOUS
                     else "направление не установлено")
            return (f"{lead_role} — не лид направления этой сессии ({where}): "
                    "лид сливает только PR своего направления. " + MERGE_CLOSED)
    # лид получает права Метиды только как лид metis-pantheon: папка из её [coordinators], которую реестр по ошибке
    # отдал другому направлению, лиду того направления защиты не открывает
    metis_ok = G.privileged(policy, "metis-pantheon", role, pdir) and (not lead or name == "metis-pantheon")
    is_metis = metis_ok or name == "metis-pantheon"
    if moved:
        return "только из папки своего репозитория, без cd в команде. " + (MERGE_PROTECT if is_metis else MERGE_INTERNAL)
    if re.search(r"\bGH_[A-Z0-9_]+", cmd):  # GH_REPO, GH_HOST, GH_CONFIG_DIR, GH_TOKEN — уводят gh от проверенного
        return "без переменных GH_* в команде (GH_REPO, GH_HOST и другие). " + (MERGE_PROTECT if is_metis else MERGE_INTERNAL)
    # то же из окружения окна (metis-0312): gh возьмёт GH_REPO, GH_HOST и GH_CONFIG_DIR сам, а шлюз сверял репозиторий
    # папки или -R; без роли эту сверку делает check_owner_merge
    env = [v for v in G.GH_REDIRECT_ENV if os.environ.get(v)]
    if env:
        return (f"без {', '.join(env)} в окружении окна: gh ушёл бы от проверенного репозитория. "
                + (MERGE_PROTECT if is_metis else MERGE_INTERNAL))
    why, repos, numbers, auto, heads = _merge_args(args)
    # репозитории защит — remote папок metis-pantheon: gh сливает в репозиторий из remote папки, а не в папку, и клон
    # agent-kit в своей папке иначе слился бы как внутреннее
    protect_repos = set()
    for r in metis_roots:
        if os.path.lexists(os.path.join(r, ".git")):
            remotes = _git_remotes(r)
            if remotes is None:
                return (f"у папки защит {r.replace(G.HOME, '~')} не читается git remote — репозитории защит не "
                        "установить. " + MERGE_OWNER)
            protect_repos |= {_repo_tail(x) for x in remotes}
    if repos:
        cmd_repos = [_repo_arg(r) for r in repos]
    else:
        cmd_repos = _git_remotes(cwd)
        if not cmd_repos:
            return ("не понять репозиторий: папка не репозиторий git, у него нет remote или git не ответил. "
                    + (MERGE_PROTECT if is_metis else MERGE_INTERNAL))
        resolved = _gh_resolved(cwd)
        if resolved is None:
            return ("не понять репозиторий: git config (gh-resolved, gh repo set-default) не читается. "
                    + (MERGE_PROTECT if is_metis else MERGE_INTERNAL))
        cmd_repos = sorted(set(cmd_repos) | set(resolved))
    # защиты — по пути и по репозиторию, раньше реестра: domains.json может по ошибке отдать agent-kit другому
    protect = G._inside(cwd, metis_roots) or any(_repo_tail(r) in protect_repos for r in cmd_repos)
    repo_name = name  # чей [merge_repos]: направление по domains.json (в режиме 0.4.7 — имя из [merge])
    if protect:
        if not metis_ok:
            return ("это защиты (папка или репозиторий metis-pantheon), а сессия запущена не Метидой. " + MERGE_PROTECT +
                    " Нужна правка защит — опиши её Метиде файлом в ~/ai/pantheon/directions/metis-pantheon/inbox/.")
        advice = MERGE_PROTECT
    elif not isinstance(policy.get("merge_client"), dict):
        # новая схема включается строкой [merge_client] в policy.toml (шаг Метиды); до неё — как в 0.4.7: сливают
        # только направления из [merge], в его папках, -R — из [merge_repos] по имени из [merge]
        merge = policy.get("merge")
        found = next(((n, G._norm(v)) for n, v in (merge.items() if isinstance(merge, dict) else ())
                      if _str_list(v) and G._inside(pdir, G._norm(v))), None)
        if not found:
            return ("слияние делает владелец: новая схема не включена ([merge_client] в policy.toml нет), а "
                    "направления нет в [merge]. " + MERGE_INTERNAL)
        repo_name, roots = found
        if not G._inside(cwd, roots):
            return "только из папки своего репозитория из [merge]. " + MERGE_INTERNAL
        advice = MERGE_INTERNAL
    else:
        def listed(table):
            t = policy.get(table)
            v = _str_list(t.get(name)) if isinstance(t, dict) and name else None
            return G._norm(v) if v else []
        client = listed("merge_client")
        owner = _merge_owner(domains, cwd)
        mine = owner == name if owner is not None else G._inside(cwd, listed("merge") + client)
        if not name or name == MERGE_AMBIGUOUS or not mine:
            return ("только в папках своего направления (domains.json), а это чужая папка — её сливает свой "
                    "координатор или владелец. " + MERGE_INTERNAL)
        advice = MERGE_PRODUCT if G._inside(cwd, client) else MERGE_INTERNAL
    if why:
        return f"{why}. {advice}"
    if repos:
        # -R — только репозиторий из [merge_repos] направления: сессия координатора стоит в одном
        # репозитории, а сливает и PR соседнего репозитория направления (решение владельца 15.10). Сверка по точному owner/repo на github.com
        allowed = policy.get("merge_repos")
        allowed = allowed.get(repo_name) if isinstance(allowed, dict) and repo_name else None
        allowed = {r.strip().lower() for r in allowed if isinstance(r, str)} if isinstance(allowed, list) else set()
        if not all(_merge_repo_ok(r, allowed) for r in repos):
            return f"без чужого репозитория (-R): только из [merge_repos] своего направления. {advice}"
        if not numbers:
            return f"с -R PR указывай номером. {advice}"
    return _gh_in_time(gate_problem, event, policy, repo_name, cmd_repos, numbers, auto, heads, advice, protect,
                       cwd=cwd)
