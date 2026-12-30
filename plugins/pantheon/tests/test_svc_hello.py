#!/usr/bin/env python3
"""Память ответов подключения в прокси qmd (metis-1722): поздний ответ qmd, одно обращение на ключ,
EMFILE у accept, суррогаты, когда из памяти не отвечаем.

Запуск: python3 -I plugins/pantheon/tests/test_svc_hello.py  (код выхода 0 — все прошли).
Поддельный qmd и обвязка прокси — _svc_common.py, общая с test_svc_ondemand.py; отдельный файл, чтобы тот не рос за
1500 строк.
"""
import errno
import os
import socket
import sys
import tempfile
import time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _svc_common import FAIL, LIB, OK, check, hello_reply, hello_req, http_req, queue_proxy


def test_hello_late():
    """metis-1722: окну — ответ из памяти через HELLO_WAIT, а qmd дочитывают и запоминают, но не дольше HELLO_LATE."""
    with queue_proxy() as q:
        od = q.od
        old = od.HELLO_WAIT, od.HELLO_LATE
        od.HELLO_WAIT, od.HELLO_LATE = 0.5, 20

        def revs():
            return [r["result"]["rev"] for r in list(q.proxy.hello.known.values())]
        try:
            hello_reply(q.ask(hello_req("initialize")))
            for rev, gone in ((2, False), (3, True)):
                q.until(lambda: not getattr(q.proxy, "asking", None))
                with q.qmd.loop:
                    q.qmd.rev = rev
                    c = q.ask(hello_req("initialize", f"поздно-{rev}"))
                    if gone:
                        c.close()
                        time.sleep(od.HELLO_WAIT + 0.5)
                    else:
                        got = hello_reply(c, 8)
                        check("подключение: медленный qmd — окну сразу прежний ответ",
                              got[0] == 200 and got[2]["result"]["rev"] == rev - 1, str(got))
                name = "окно ушло" if gone else "окно с ответом"
                check(f"подключение: поздний ответ qmd обновил память ({name})",
                      q.until(lambda rev=rev: revs() == [rev], 5), str(revs()))
            od.HELLO_LATE = 0.5
            with q.qmd.loop:
                got = hello_reply(q.ask(hello_req("initialize")), 8)
                check("подключение: молчащий дольше HELLO_LATE qmd не держит соединения",
                      got[0] == 200 and q.until(lambda: not q.proxy.conns, 5), f"{got} {len(q.proxy.conns)}")
        finally:
            od.HELLO_WAIT, od.HELLO_LATE = old


def test_hello_one_late():
    """metis-1726: к молчащему qmd на один ключ идёт одно обращение, остальные окна получают ответ из памяти."""
    with queue_proxy() as q:
        od = q.od
        old = od.HELLO_WAIT, od.HELLO_LATE
        od.HELLO_WAIT, od.HELLO_LATE = 1, 20

        def got(c, rid):
            code, _, msg, _ = hello_reply(c, 8)
            return code == 200 and msg["id"] == rid

        def idle():
            return q.until(lambda: not q.proxy.conns, 5)
        try:
            hello_reply(q.ask(hello_req("initialize")))
            idle()
            before = len(q.qmd.seen)
            with q.qmd.loop:
                cs = [(q.ask(hello_req("initialize", f"разом-{i}")), f"разом-{i}") for i in range(5)]
                ok = [got(c, rid) for c, rid in cs]
                t0 = time.monotonic()
                late = got(q.ask(hello_req("initialize", "позже")), "позже")
                sec = time.monotonic() - t0
            check("одно дочитывание: все 5 разом получили ответ со своим id", all(ok), str(ok))
            check("одно дочитывание: пришедший позже получил ответ сразу", late and sec < od.HELLO_WAIT, f"{late} {sec}")
            idle()
            time.sleep(0.2)
            check("одно дочитывание: на 6 запросов — одно обращение к qmd", len(q.qmd.seen) == before + 1,
                  str(len(q.qmd.seen) - before))
            hello_reply(q.ask(hello_req("initialize")))
            check("одно дочитывание: после него qmd спрашивают снова", len(q.qmd.seen) == before + 2)
            idle()
            od.HELLO_LATE = 0.5
            with q.qmd.loop:
                got(q.ask(hello_req("initialize", "обрыв")), "обрыв")
                idle()
                check("одно дочитывание: не дождались HELLO_LATE — отметка снята", not q.proxy.asking,
                      str(q.proxy.asking))
        finally:
            od.HELLO_WAIT, od.HELLO_LATE = old


def test_accept_emfile():
    """metis-1726: EMFILE у accept — пауза и повтор, прокси живёт и принимает то же соединение."""
    q = queue_proxy()
    real, fails = q.lst.accept, [errno.EMFILE, errno.ENFILE]

    def accept():
        if fails:
            code = fails.pop(0)
            raise OSError(code, os.strerror(code))
        return real()
    q.lst.accept = accept
    with q:
        got = hello_reply(q.ask(hello_req("initialize")), 8)
        check("accept: дескрипторы кончились — прокси жив и отвечает после паузы",
              got[0] == 200 and not fails and q.thread.is_alive(), f"{got} {fails}")


def test_accept_log_once():
    """metis-1727: серия EMFILE/ENFILE — одна строка журнала; после принятого соединения новая серия — снова строка."""
    sys.path.insert(0, LIB)
    import ondemand as od
    lines, plan = [], []

    class Listener:
        def accept(self):
            code = plan.pop(0)
            if code:
                raise OSError(code, os.strerror(code))
            return "соединение", None
    old = od.ACCEPT_PAUSE, od.log
    od.ACCEPT_PAUSE, od.log = 0, lines.append
    try:
        proxy, lst = od.Proxy([], None, 60), Listener()
        for series in (1, 2):
            plan += [errno.EMFILE, errno.ENFILE, errno.EWOULDBLOCK, errno.EMFILE, 0]
            got = [proxy._accept(lst) for _ in range(len(plan))]
            check(f"accept: серия {series} отказов — одна новая строка журнала",
                  len(lines) == series and got[-1] == "соединение", f"{lines} {got}")
    finally:
        od.ACCEPT_PAUSE, od.log = old


def test_hello_down_while_waiting():
    """metis-1727: сервер не поднялся, пока второй запрос ждал чужое обращение, — из памяти ему не отвечают."""
    with queue_proxy() as q:
        hello_reply(q.ask(hello_req("initialize")))
        q.until(lambda: not q.proxy.conns)
        req = q.od.cut_request(hello_req("initialize"))[1]
        q.proxy._ask = lambda *a, **k: None  # сам qmd не отвечает: байты могут прийти только из памяти
        for down, want in ((True, False), (False, True)):
            class Other:
                def wait(self, timeout, down=down):
                    q.proxy.down = down
            q.proxy.down = False
            q.proxy.asking[req.key] = Other()
            a, b = socket.socketpair()
            with a, b:
                q.proxy._hello(a, req)
                a.shutdown(socket.SHUT_WR)
                check(f"подключение: пока ждали, сервер не поднялся={down} — ответ из памяти={want}",
                      bool(b.recv(65536)) is want)
        q.proxy.asking.clear()
        q.proxy.down = False


def test_hello_surrogate():
    """metis-1722: одиночный суррогат в ответе qmd не оставляет окно без ответа — ни от qmd, ни из памяти."""
    sys.path.insert(0, LIB)
    import ondemand as od
    with tempfile.TemporaryDirectory() as tmp:
        with queue_proxy(hello=od.Hello(os.path.join(tmp, "hello.json"), lambda: "v1")) as q:
            raw = hello_req("initialize", version="суррогат")
            got = hello_reply(q.ask(raw), 8)
            check("суррогат: ответ qmd дошёл до окна", got[0] == 200 and got[2]["result"]["instructions"] == "\ud800",
                  str(got))
            with q.qmd.loop:
                got = hello_reply(q.ask(raw), 8)
            check("суррогат: ответ из памяти дошёл до окна",
                  got[0] == 200 and got[2]["result"]["instructions"] == "\ud800", str(got))
    gate = od.Gate()
    gate.status = (1, {"content": [{"type": "text", "text": "\ud800"}]})
    reply = gate.own_status(od.cut_request(http_req("status"))[1])
    check("суррогат: status из памяти прокси собирается", od.mcp_result(reply)["content"][1]["text"] == "\ud800")


def test_hello_guards():
    """metis-1722: из памяти не отвечаем за несостоявшийся сервер (_hello) и чужому Origin во время запуска (_early)."""
    with queue_proxy() as q:
        hello_reply(q.ask(hello_req("initialize")))
        q.until(lambda: not q.proxy.conns)
        req = q.od.cut_request(hello_req("initialize"))[1]
        ticket = object()
        q.proxy.gate.enter(ticket, lambda: False)  # очередь занята: qmd не спрашиваем, ответить можно только из памяти
        try:
            for down, want in ((True, False), (False, True)):
                q.proxy.down = down
                a, b = socket.socketpair()
                with a, b:
                    q.proxy._hello(a, req)
                    a.shutdown(socket.SHUT_WR)
                    check(f"подключение: сервер не поднялся={down} — ответ из памяти={want}", bool(b.recv(65536)) is want)
        finally:
            q.proxy.gate.leave(ticket)
    q = queue_proxy()
    q.proxy.hello.known = {req.key: {"type": "application/json", "result": {"от": "память"}}}
    q.qmd.ready = False
    with q:
        c = q.ask(hello_req("initialize", extra="Origin: https://example.com\r\n"))
        got = hello_reply(c, 1)
        check("подключение: сервер запускается, чужой Origin — из памяти не отвечаем", got[0] is None, str(got))


if __name__ == "__main__":
    test_hello_late()
    test_hello_one_late()
    test_accept_emfile()
    test_accept_log_once()
    test_hello_down_while_waiting()
    test_hello_surrogate()
    test_hello_guards()
    print(f"{len(OK)} из {len(OK) + len(FAIL)} прошли")
    sys.exit(1 if FAIL else 0)
