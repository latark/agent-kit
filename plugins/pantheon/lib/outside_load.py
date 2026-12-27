"""Ожидание спада нагрузки до копии `pantheon outside test --sha` (metis-1086 Д4). Грузит outside.sub_mod("load").

Раньше полный набор --sha ждал спада уже в готовой копии: уступив очередь (Defer.back), он снимал её, а взятый снова —
ещё раз делал копию и ставил зависимости. Теперь ожидание — до копии; сам прогон (O.run_test) сверяет нагрузку ещё раз,
в том же общем сроке LOAD_WAIT_MAX. Ядро зовётся через O (lib/outside.py) в момент вызова."""
import time

P = None
O = None


def set_core(p, o):
    global P, O
    P, O = p, o


def wait_before_copy(rid, d, sha, base, watch, window, qdir, defer):
    """Полный набор на коммите sha (папка заявки d) под нагрузкой ждёт спада до копии → итог заявки (снята, уступила
    очередь или запись по дереву уже есть) или None — делать копию. Не заявка очереди (defer нет), нагрузка в норме или
    проверка проекта в d — не полный набор: None сразу. base — поля итога заявки --sha. После ожидания его начало лежит
    в defer.deferred: ожидание в run_test не начинает срок LOAD_WAIT_MAX заново."""
    load, limit = O.load_state()
    if defer is None or load <= limit:
        return None
    argv, line = O.command(d, "test")
    m = P.merge_mod()
    if not argv or not any(m.full_tests_record(r, {"cmd": line}) for r in O.remotes(d)):
        return None
    done = O.tree_record(rid, d, window, qdir, sha=sha)   # зелёный набор на этом дереве уже есть — ждать нечего
    if done:
        return done
    since = defer.since() or time.time()
    waited = O.wait_load(qdir, rid, watch, {**base, "sha": sha, "cmd": line, "dir": str(d)}, defer=defer)
    if waited == "stop":
        return watch.stopped(**base)
    if waited == "yield":           # заявка снова в очереди, итог queued записал Defer.back
        O.log_event(id=rid, kind="test-defer", window=window, sha=sha, load=round(O.load_state()[0]))
        return O.load_result(qdir, rid) or {"state": "queued", "kind": "test", "sha": sha}
    if waited:
        defer.deferred.setdefault((qdir, rid), since)
    return None
