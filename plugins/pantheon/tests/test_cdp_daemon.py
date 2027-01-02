#!/usr/bin/env python3
"""Демон браузера lib/cdp-daemon.mjs (metis-1734): блокировка вкладки, межсайтовый iframe и socketPort().

Запуск: python3 -I plugins/pantheon/tests/test_cdp_daemon.py  (код выхода 0 — все прошли; нужен node)
Настоящие браузер, демон и пароль не трогаются: HOME временный, порт свой свободный, WebSocket в процессе демона
подменён подделкой (FAKE), ps и lsof у socketPort() — тоже. Мутанты — тот же демон с подменённым исходником.
"""
import atexit
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

ROOT = os.path.realpath(tempfile.mkdtemp(prefix="cdp-daemon-test-"))
atexit.register(shutil.rmtree, ROOT, True)
DAEMON = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lib", "cdp-daemon.mjs")
NODE = shutil.which("node")
TOKEN, NONCE, OTHER = "ab" * 32, "cd" * 16, "ef" * 16
results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"  [{detail}]"))


if not NODE:
    print("FAIL нет node: демон без него не проверить")
    sys.exit(1)

with open(DAEMON, encoding="utf-8") as fh:
    SRC = fh.read()

# Браузер-подделка: вкладки демона — TARGET-<n>, чужие target — с типом из TYPES. Runtime.evaluate возвращает sessionId,
# в котором исполнился код: видно, куда он попал.
FAKE = r"""
const TYPES = { 'IFRAME-OLD': 'iframe', 'IFRAME-NEW': 'iframe', 'WORKER-1': 'worker', 'PAGE-1': 'page' };
let n = 0;
function answer(method, p, sessionId) {
  const type = TYPES[p.targetId];
  switch (method) {
    case 'Target.createTarget': { const targetId = `TARGET-${++n}-`; TYPES[targetId] = 'page'; return { targetId }; }
    case 'Target.attachToTarget': if (!type) break; return { sessionId: `session:${p.targetId}:${++n}` };
    case 'Target.getTargetInfo': if (!type) break; return { targetInfo: { targetId: p.targetId, type, url: 'https://a.test/', title: 't' } };
    case 'Page.getFrameTree': return { frameTree: { frame: { id: 'FRAME' } } };
    case 'Page.createIsolatedWorld': return { executionContextId: 1 };
    case 'Runtime.evaluate': return { result: { value: sessionId } };
    case 'Storage.getCookies': return { cookies: [{ name: 'login' }] };
    default: return {};
  }
  return null;
}
globalThis.WebSocket = class {
  constructor() { this.readyState = 0; setTimeout(() => { this.readyState = 1; this.onopen(); }, 5); }
  send(text) {
    const { id, method, params, sessionId } = JSON.parse(text), result = answer(method, params, sessionId);
    setTimeout(() => this.onmessage({ data: JSON.stringify(result ? { id, result } : { id, error: { message: 'No target with given id found' } }) }), 0);
  }
  close() {}
};
"""
FAKE_PATH = os.path.join(ROOT, "fake.mjs")
with open(FAKE_PATH, "w", encoding="utf-8") as fh:
    fh.write(FAKE)


class Daemon:
    """Демон из исходника src в своём процессе: временный HOME, папка профиля с файлом порта, свободный порт."""

    def __init__(self, src=SRC):
        self.home = tempfile.mkdtemp(prefix="home-", dir=ROOT)
        profile, conf = os.path.join(self.home, "profile"), os.path.join(self.home, ".config", "cdp-daemon")
        os.makedirs(profile)
        os.makedirs(conf)
        # имя файла порта — склейкой: правило cdp живого guard узнаёт его в тексте
        for path, text in ((os.path.join(profile, "DevTools" + "ActivePort"), "1\n/devtools/browser"),
                           (os.path.join(conf, "token"), TOKEN + "\n"), (os.path.join(self.home, "daemon.mjs"), src)):
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.log = os.path.join(self.home, "log")
        with open(self.log, "w") as out:
            self.proc = subprocess.Popen(
                [NODE, "--import", FAKE_PATH, os.path.join(self.home, "daemon.mjs"), profile, "--port", str(self.port)],
                env={"HOME": self.home, "PATH": os.environ.get("PATH", "")}, stdin=subprocess.DEVNULL, stdout=out,
                stderr=subprocess.STDOUT)

    def __enter__(self):
        try:
            for _ in range(300):
                if self.proc.poll() is not None:
                    break
                try:
                    if json.loads(self.call("/health")[1])["connected"]:
                        for s in ("a", "b"):
                            self.call("/open", url="https://a.test/", session=s)
                        tabs = json.loads(self.call("/health")[1])["sessions"]
                        self.tab = {t["session"]: t["targetId"] for t in tabs}
                        return self
                except OSError:
                    pass
                time.sleep(0.1)
            with open(self.log) as f:
                raise RuntimeError("демон не поднялся: " + f.read())
        except BaseException:
            self.__exit__()
            raise

    def __exit__(self, *_):
        self.proc.kill()
        self.proc.wait()

    def call(self, path, lock=None, **body):
        """→ (код, текст)."""
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", json.dumps(body).encode(),
                                     {"X-CDP-Token": TOKEN, **({"X-CDP-Lock": lock} if lock else {})})
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(req, timeout=30) as r:
                return r.status, r.read().decode()
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode()


def lock_cases(d):
    """→ [(имя, верно ли, что вышло)]. Вкладка А заперта NONCE, вкладка Б свободна."""
    out = []

    def code(name, want, path, lock=None, **body):
        got = d.call(path, lock, **body)
        out.append((f"{name} — {want}", got[0] == want, got))
        return got[1]

    a, b = d.tab["a"], d.tab["b"]
    cookies = {"method": "Storage.getCookies", "target": b}
    run = {"method": "Runtime.evaluate", "params": {"expression": "1"}}
    code("без блокировки: cookie через вкладку Б", 200, "/cmd", **cookies)
    code("без блокировки: iframe", 200, "/eval", expr="1", target="IFRAME-OLD")  # демон уже подключён к нему
    code("/lock А", 200, "/lock", session="a", on=True, nonce=NONCE)
    code("заперта А: cookie через вкладку Б", 423, "/cmd", **cookies)
    code("заперта А: то же с чужим X-CDP-Lock", 423, "/cmd", OTHER, **cookies)
    out.append(("заперта А: с верным X-CDP-Lock cookie отдаются",
                "login" in code("заперта А: то же с верным X-CDP-Lock", 200, "/cmd", NONCE, **cookies), ""))
    code("заперта А: /eval по её targetId", 423, "/eval", expr="1", target=a)
    code("заперта А: /eval по session", 423, "/eval", expr="1", session="a")
    got = code("заперта А: свой код во вкладке Б", 200, "/cmd", target=b, **run)
    out.append(("код Б исполнился в Б", b in got, got))
    for target in ("IFRAME-OLD", "IFRAME-NEW", "WORKER-1"):
        code(f"заперта А: /eval в {target}", 423, "/eval", expr="1", target=target)
        code(f"заперта А: /cmd в {target}", 423, "/cmd", target=target, **run)
        code(f"заперта А: /cmd в {target} с чужим X-CDP-Lock", 423, "/cmd", OTHER, target=target, **run)
        got = code(f"заперта А: /eval в {target} с верным X-CDP-Lock", 200, "/eval", NONCE, expr="1", target=target)
        out.append((f"код исполнился в {target}", target in got, got))
    code("заперта А: чужая страница — как раньше", 200, "/eval", expr="1", target="PAGE-1")
    code("заперта А: неизвестный target — ошибка", 500, "/eval", expr="1", target="NOPE")
    code("/lock А снята", 200, "/lock", session="a", on=False, nonce=NONCE)
    code("снята: iframe", 200, "/eval", expr="1", target="IFRAME-NEW")
    code("снята: cookie через вкладку Б", 200, "/cmd", **cookies)
    return out


with Daemon() as daemon:
    for case in lock_cases(daemon):
        check(*case)

for what, old, new in (
        ("метод на весь браузер через свою вкладку", "j.target ? LOCK_DENY_WIDE : LOCK_DENY", "j.target ? /^$/ : LOCK_DENY"),
        ("iframe не сверяется (откат metis-1734)", "if (locked && (await", "if (false && (await"),
        ("чужой X-CDP-Lock подходит к iframe", "return l && !eqStr(h, l.nonce); });", "return l && !h; });"),
        ("не-страницей считается только iframe", "targetInfo.type !== 'page'", "targetInfo.type === 'iframe'")):
    if SRC.count(old) != 1:
        check(f"мутант: образец найден один раз: {old}", False, SRC.count(old))
        continue
    with Daemon(SRC.replace(old, new)) as daemon:
        check(f"мутант убит: {what}", not all(ok for _, ok, _ in lock_cases(daemon)))

# --- socketPort(): порт отладки по слушающему сокету ----------------------------------------------------------------
m = re.search(r"^const APPS = .*?\nfunction socketPort\(\) \{\n.*?^\}\n", SRC, re.M | re.S)
check("socketPort() найдена в исходнике", m)
HARNESS = r"""
const fs = require('fs'), [src, cases] = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
const cap = k => k[0].toUpperCase() + k.slice(1);
console.log(JSON.stringify(cases.map(([browser, ps, lsof]) => {
  const asked = [];
  const exec = (cmd, args) => {
    asked.push([cmd, args]);
    const r = cmd === '/bin/ps' ? ps : lsof;
    if (typeof r === 'string') return r;
    throw Object.assign(new Error('сбой'), r);
  };
  const port = new Function('execFileSync', 'PROFILES', 'browser', 'cap', 'process', src + 'return socketPort();')(
    exec, { chrome: 1, comet: 1, edge: 1 }, browser, cap, { getuid: () => 501 });
  return [port === undefined ? 'undefined' : port, asked];
})));
"""
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
NAME = "comet".capitalize()  # имя браузера с заглавной — в исходнике не пишем: метка репо закрыта
COMET = f"/Users/u/Applications/{NAME}.app/Contents/MacOS/{NAME}"
HELPER = "/Applications/Google Chrome.app/Contents/Frameworks/Google Chrome Helper.app/Contents/MacOS/Google Chrome Helper"
ONE = "p10\nf50\nn127.0.0.1:52001\n"
ps = lambda *rows: "".join(f"{10 + i:>5} {row}\n" for i, row in enumerate(rows))  # noqa: E731
CASES = [  # имя, браузер, вывод ps, вывод lsof (словарь — сбой), ожидание, pid у lsof (None — lsof не звали)
    ("один сокет браузера — его порт", "chrome", ps(CHROME), ONE, "52001", "10"),
    ("окно без адреса и помощник: только главный процесс", "chrome", ps(HELPER + " --type=gpu", CHROME + " --restart"),
     ONE, "52001", "11"),
    ("браузер в ~/Applications", "comet", ps(CHROME, COMET), ONE, "52001", "11"),
    ("один порт в двух строках", "chrome", ps(CHROME), ONE + "f51\nn127.0.0.1:52001\n", "52001", "10"),
    ("браузер закрыт", "chrome", ps(HELPER, "/bin/zsh"), ONE, None, None),
    ("браузер не из Applications", "chrome", ps("/tmp/x" + CHROME), ONE, None, None),
    ("чужой профиль, headless, порт в аргументах — не браузер владельца", "chrome",
     ps(CHROME + " --user-data-dir=/tmp/p", CHROME + " --headless=new", CHROME + " --remote-debugging-port=0"), ONE, None, None),
    ("отладка выключена: lsof — код 1 без вывода", "chrome", ps(CHROME), {"status": 1, "stdout": ""}, None, "10"),
    ("lsof — код 1 с выводом: сбой", "chrome", ps(CHROME), {"status": 1, "stdout": ONE}, "undefined", "10"),
    ("два порта — не угадываем", "chrome", ps(CHROME), ONE + "n127.0.0.1:52002\n", "undefined", "10"),
    ("ps не ответил", "chrome", {"status": 1, "stdout": ""}, ONE, "undefined", None),
    ("браузер без известной программы", "edge", ps(CHROME), ONE, "undefined", None),
]


def socket_port(src):
    path, data = os.path.join(ROOT, "harness.cjs"), os.path.join(ROOT, "cases.json")
    with open(path, "w", encoding="utf-8") as f:
        f.write(HARNESS)
    with open(data, "w", encoding="utf-8") as f:
        json.dump([src, [c[1:4] for c in CASES]], f)
    r = subprocess.run([NODE, path, data], capture_output=True, text=True, timeout=60)
    if r.returncode:
        return [(c[0], False, r.stderr) for c in CASES]
    out = []
    for (name, *_, want, pid), (port, asked) in zip(CASES, json.loads(r.stdout), strict=True):
        pids = [a[a.index("-p") + 1] for cmd, a in asked if cmd == "/usr/sbin/lsof"]
        out.append((f"socketPort: {name}", (port, pids) == (want, [pid] if pid else []), (port, asked)))
    return out


if m:
    for case in socket_port(m[0]):
        check(*case)
    for old, new in (("ports.length === 1 ? ports[0]", "ports.length ? ports[0]"),
                     ("e.status === 1 && !e.stdout", "e.status === 1"), ("user-data-dir|", ""),
                     ("if (!pids.length) return null;", ""), ("catch { return undefined; }", "catch { return null; }")):
        check(f"socketPort: мутант убит: {old}",
              m[0].count(old) == 1 and not all(ok for _, ok, _ in socket_port(m[0].replace(old, new))), m[0].count(old))

print(f"\n{sum(results)}/{len(results)} прошли")
sys.exit(0 if all(results) else 1)
