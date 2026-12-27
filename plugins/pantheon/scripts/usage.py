"""Расход токенов Claude Code по локальным транскриптам: только поля usage, без текста переписки.
Стоимость — в эквиваленте цен API (USD за 1M токенов, platform.claude.com/docs/en/about-claude/pricing, дата — PRICE_DATE)."""
import calendar, glob, json, math, os, re, sys, time
from collections import defaultdict

PRICE_DATE = '27.12.2026'  # когда таблица сверена со страницей цен; единственное место с ценами
# in, cache write 5m, cache write 1h, cache read, out. Быстрый режим (speed: fast) дороже — его цен здесь нет
PRICE = {
    'fable-5-2': (8, 10, 16, 0.20, 40),
    'mythos-5-2': (8, 10, 16, 0.20, 40),
    'fable-5-1': (10, 12.5, 20, 0.25, 50),
    'mythos-5-1': (10, 12.5, 20, 0.25, 50),
    'fable-5': (10, 12.5, 20, 1, 50),
    'mythos-5': (10, 12.5, 20, 1, 50),
    'opus-5-6': (4, 5, 8, 0.20, 20),
    'opus-5-5': (4, 5, 8, 0.20, 20),
    'opus-5': (5, 6.25, 10, 0.50, 25),
    'opus-4-8': (5, 6.25, 10, 0.50, 25),
    'opus-4-7': (5, 6.25, 10, 0.50, 25),
    'opus-4-6': (5, 6.25, 10, 0.50, 25),
    'opus-4-5': (5, 6.25, 10, 0.50, 25),
    'opus-4-1': (15, 18.75, 30, 1.50, 75),
    'opus-4': (15, 18.75, 30, 1.50, 75),
    'sonnet-5-6': (2, 2.5, 4, 0.10, 10),
    'sonnet-5-5': (2, 2.5, 4, 0.10, 10),
    'sonnet-5': (2, 2.5, 4, 0.20, 10),
    'sonnet-4-6': (3, 3.75, 6, 0.30, 15),
    'sonnet-4-5': (3, 3.75, 6, 0.30, 15),
    'sonnet-4': (3, 3.75, 6, 0.30, 15),
    'haiku-5-5': (0.10, 0.125, 0.20, 0.01, 0.50),
    'haiku-5-5-long': (0.50, 0.625, 1, 0.05, 2.50),  # запрос длиннее 100 тыс. токенов
    'haiku-4-5': (1, 1.25, 2, 0.10, 5),
}
MODEL_RE = re.compile(r'(?:claude-)?([a-z]+-\d+(?:-\d{1,2})?)(?:-\d{8})?(?:\[1m\])?')


def family(model):
    """Модель транскрипта → ключ PRICE; только точное имя (с датой выпуска и [1m] или без): opus-5-6 — не opus-5.
    Нет в таблице — None, цены нет."""
    m = MODEL_RE.fullmatch(model or '')
    return m.group(1) if m and m.group(1) in PRICE else None


def _cache_writes(u):
    cc = u.get('cache_creation') or {}
    w5, w1 = cc.get('ephemeral_5m_input_tokens', 0) or 0, cc.get('ephemeral_1h_input_tokens', 0) or 0
    return (w5, w1) if w5 or w1 else (u.get('cache_creation_input_tokens', 0) or 0, 0)


def tokens(u):
    """Токены сообщения по видам — без цены, для любой модели."""
    return {'input': u.get('input_tokens', 0) or 0, 'write': sum(_cache_writes(u)),
            'read': u.get('cache_read_input_tokens', 0) or 0, 'output': u.get('output_tokens', 0) or 0,
            'thinking': ((u.get('output_tokens_details') or {}).get('thinking_tokens', 0) or 0)}


def cost(fam, u):
    (w5, w1), t = _cache_writes(u), tokens(u)
    if fam == 'haiku-5-5' and t['input'] + t['write'] + t['read'] > 100_000:
        fam = 'haiku-5-5-long'
    p = PRICE[fam]
    parts = {'input': t['input'] * p[0], 'write': w5 * p[1] + w1 * p[2], 'read': t['read'] * p[3],
             'output': t['output'] * p[4]}
    return {k: v / 1e6 for k, v in parts.items()}, t


def session_of(f):
    """Id сессии: основной транскрипт — его имя; субагент — папка перед /subagents/."""
    if '/subagents/' in f:
        return f.split('/subagents/')[0].rsplit('/', 1)[-1]
    return os.path.basename(f)[:-len('.jsonl')]

def main_role(f):
    """Роль основной сессии — служебная запись agent-setting; нет записи — None. Текст переписки не читается."""
    role = None
    for line in open(f, errors='replace'):
        if '"agent-setting"' not in line:
            continue
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if d.get('type') == 'agent-setting' and d.get('agentSetting'):
            role = d['agentSetting']
    return role

def sub_role(f):
    """Роль субагента — agentType из agent-<id>.meta.json рядом с транскриптом; нет файла — None."""
    try:
        with open(f[:-len('.jsonl')] + '.meta.json') as fh:
            return json.load(fh).get('agentType') or None
    except (OSError, ValueError, AttributeError):
        return None

def main():
    DAYS = int(sys.argv[1]) if len(sys.argv) > 1 else 30
    since = time.time() - DAYS * 86400
    files, skipped = [], 0
    for f in glob.glob(os.path.expanduser('~/.claude/projects/**/*.jsonl'), recursive=True):
        try:
            if os.path.getmtime(f) < since:
                continue
            open(f, 'rb').close()  # metis-0208: недоступный транскрипт (PermissionError) пропускаем, а не падаем
        except OSError:
            skipped += 1
            continue
        files.append(f)
    if skipped and not files:  # все за период закрыты — нули читались бы как «расхода не было» (metis-0539)
        print(f'usage: расход не посчитан — все транскрипты за период недоступны ({skipped})', file=sys.stderr)
        sys.exit(2)

    agg = defaultdict(lambda: defaultdict(float))       # (kind, model, effort) -> sums
    sess_ctx = defaultdict(list)                         # main session -> context sizes per request
    spawn_first = []                                     # first-request context of each subagent
    by_role = defaultdict(lambda: defaultdict(float))   # роль -> requests, $
    role_sess = defaultdict(set)                         # роль -> id сессий
    sess_cost = defaultdict(float)                       # id сессии -> $ (основная + её субагенты)
    sess_role = {}                                       # id сессии -> роль основной
    seen = set()
    unknown = defaultdict(int)
    for f in files:
        kind = 'subagent' if '/subagents/' in f else 'main'
        first = True
        sid = session_of(f)
        if kind == 'main':
            role = main_role(f) or 'без роли'
            sess_role[sid] = role
        else:
            role = sub_role(f) or 'субагент без типа'
        for line in open(f, errors='replace'):
            try:
                d = json.loads(line)
            except ValueError:
                continue
            m = d.get('message') or {}
            u = m.get('usage')
            if d.get('type') != 'assistant' or not u:
                continue
            ts = d.get('timestamp', '')
            try:
                if calendar.timegm(time.strptime(ts[:19], '%Y-%m-%dT%H:%M:%S')) < since:  # timestamp — в UTC
                    continue
            except ValueError:
                pass
            key = d.get('requestId') or m.get('id')
            if key in seen:
                continue
            seen.add(key)
            fam = family(m.get('model'))
            if not fam:
                unknown[m.get('model')] += 1
                continue
            k = 'subagent' if (kind == 'subagent' or d.get('isSidechain')) else 'main'
            eff = d.get('effort') or '-'
            c, t = cost(fam, u)
            tc = sum(c.values())
            by_role[role]['requests'] += 1
            by_role[role]['$'] += tc
            role_sess[role].add(sid)
            sess_cost[sid] += tc
            a = agg[(k, fam, eff)]
            a['requests'] += 1
            for kk, v in c.items():
                a['$' + kk] += v
            for kk, v in t.items():
                a[kk] += v
            ctx = t['input'] + t['write'] + t['read']
            if k == 'main':
                sess_ctx[f].append(ctx)
            elif first:
                spawn_first.append(ctx)
            first = False

    tot = sum(sum(v for kk, v in a.items() if kk.startswith('$')) for a in agg.values())
    print(f'Период: {DAYS} дн., файлов: {len(files)}, запросов: {len(seen)}, неизвестные модели: {dict(unknown)}')
    if skipped:
        print(f'Пропущено недоступных транскриптов: {skipped}')
    print(f'Итого в ценах API: ${tot:,.0f}\n')
    print(f"{'кто':9} {'модель':11} {'effort':7} {'запр.':>6} {'$':>8} {'доля':>5} | {'чтение кэша':>11} {'запись':>7} {'вывод':>7} {'из них мысли':>12} | {'$чтение':>7} {'$запись':>7} {'$вывод':>7}")
    for (k, fam, eff), a in sorted(agg.items(), key=lambda x: -sum(v for kk, v in x[1].items() if kk.startswith('$'))):
        s = sum(v for kk, v in a.items() if kk.startswith('$'))
        print(f"{k:9} {fam:11} {eff:7} {a['requests']:6.0f} {s:8.0f} {s / tot:5.0%} | {a['read'] / 1e6:10.1f}M {a['write'] / 1e6:6.1f}M {a['output'] / 1e6:6.2f}M {a['thinking'] / 1e6:11.2f}M | {a['$read']:7.0f} {a['$write']:7.0f} {a['$output']:7.0f}")

    print('\nПо ролям (основная сессия — по agent-setting, субагент — по agentType из meta):')
    print(f"{'роль':26} {'запр.':>6} {'$':>8} {'доля':>5} {'сессий':>7}")
    for r, a in sorted(by_role.items(), key=lambda x: -x[1]['$']):
        print(f"{r[:26]:26} {a['requests']:6.0f} {a['$']:8.0f} {a['$'] / tot if tot else 0:5.0%} {len(role_sess[r]):7}")

    if sess_cost:
        ranked = sorted(sess_cost.items(), key=lambda x: -x[1])
        n = max(1, math.ceil(len(ranked) * 0.10))
        top = ranked[:n]
        share = sum(v for _, v in top) / tot if tot else 0
        print(f'\nТоп-10 % сессий (сессия = основной транскрипт вместе с его субагентами): {n} из {len(ranked)}, '
              f'на них ${sum(v for _, v in top):,.0f} = {share:.0%} всех $')
        for sid, v in top[:5]:
            print(f"  {sid[:8]}  {sess_role.get(sid, 'без роли'):26} ${v:,.0f}")

    ctxs = sorted(x for v in sess_ctx.values() for x in v)
    if ctxs:
        q = lambda p: ctxs[min(len(ctxs) - 1, int(p * len(ctxs)))]
        print(f'\nКонтекст одного запроса основной сессии: медиана {q(.5)/1e3:.0f}K, 75% {q(.75)/1e3:.0f}K, 90% {q(.9)/1e3:.0f}K, макс {ctxs[-1]/1e3:.0f}K')
        big = sum(1 for x in ctxs if x >= 150_000) / len(ctxs)
        print(f'Запросов основной сессии с контекстом от 150K: {big:.0%}')
    if spawn_first:
        spawn_first.sort()
        print(f'Субагентов: {len(spawn_first)}, стартовый контекст: медиана {spawn_first[len(spawn_first)//2]/1e3:.0f}K')


if __name__ == '__main__':
    main()
