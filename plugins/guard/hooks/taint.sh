#!/bin/sh
# Быстрый вход PreToolUse для tg-taint (metis-1442): /bin/sh taint.sh <python.sh> <taint.py>
# taint.py на PreToolUse отвечает только сессии с флагом ~/.local/state/tg-taint/<session_id>, а Python запускался на
# каждый Bash, правку и вызов MCP. Здесь: ни одного имени из папки флагов в тексте события нет — значит, и флага этой
# сессии нет, ответ пустой с кодом 0, как у taint.py. Имя нашлось где угодно в событии (и в тексте команды) — решает
# taint.py: лишний запуск безвреден.
# Любое сомнение — тоже taint.py (медленный путь с прежними отказами): нет HOME, папка флагов не читается или она
# ссылка в никуда, флаг с именем-хешем h-… (его session_id в событии другой), событие не похоже на JSON хука
# PreToolUse, в нём есть «\u00…» (так можно записать и session_id), нет файла скрипта или правил.
# Только для PreToolUse: PostToolUse и UserPromptSubmit ставят и снимают флаг, им нужен разбор события.
ev=$(/bin/cat)
slow() {
    printf '%s\n' "$ev" | /bin/sh "$@"
    exit $?
}
[ ${#ev} -gt 1000000 ] && slow "$@"   # поиск имён в большом событии оболочкой — секунды, Python быстрее
h=${2%/*}
[ -n "${HOME:-}" ] && [ -s "$2" ] && [ -r "$2" ] && [ -s "$h/taint_rules.py" ] && [ -r "$h/taint_rules.py" ] || slow "$@"
d=$HOME/.local/state/tg-taint
if [ -e "$d" ] || [ -L "$d" ]; then
    [ -d "$d" ] && [ -r "$d" ] && [ -x "$d" ] || slow "$@"
fi
# в подоболочке: LC_ALL=C (сравнение по байтам, быстрее на длинных событиях) не должен дойти до Python
(
    LC_ALL=C
    case $ev in
        "{"*'"hook_event_name"'*"}") ;;
        *) exit 1 ;;
    esac
    case $ev in
        *'\u00'*) exit 1 ;;
    esac
    case $ev in
        *'"PreToolUse"'*) ;;
        *) exit 1 ;;
    esac
    case $ev in
        *'"session_id":"'[A-Za-z0-9_-]*|*'"session_id": "'[A-Za-z0-9_-]*) ;;
        *) exit 1 ;;
    esac
    for f in "$d"/*; do
        n=${f##*/}
        case $n in
            '*') continue ;;
            h-*) exit 1 ;;
        esac
        case $ev in
            *"$n"*) exit 1 ;;
        esac
    done
    exit 0
) && exit 0
slow "$@"
