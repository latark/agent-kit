// Одно постоянное подключение к браузеру по CDP (Node 22+, встроенный WebSocket).
// Запуск (Bash run_in_background):
//   node ~/.local/share/pantheon/current/lib/cdp-daemon.mjs [chrome|comet|chrome-beta|canary|chromium|edge|brave|arc|<папка профиля или файл DevToolsActivePort>] [--port N]
// Каждое подключение браузер подтверждает окном «Разрешить удалённую отладку?», поэтому процесс держим один на сессию.
// Порт проверяется ДО подключения: второй запуск на занятый порт выходит сразу и окно не вызывает.
// HTTP на 127.0.0.1, порт по умолчанию: chrome 9334, comet 9333, остальные 9335.
// Браузер по умолчанию (04.12.2026) — из ~/.config/cdp-daemon/default.json {"browser": "chrome", "port": 9334}: без аргумента
// демон берёт оттуда браузер и порт. Этот же файл читают клиенты (Харон и ваши скрипты),
// поэтому смена основного браузера — правка одного файла. Нет файла — chrome.
// Пароль: все команды, кроме короткого /health, — с заголовком X-CDP-Token из ~/.config/cdp-daemon/token, например
//   curl -s -H "X-CDP-Token: $(cat ~/.config/cdp-daemon/token)" -d '{"url":"…"}' 127.0.0.1:9334/open
// Без него — 401. /health без пароля отвечает только browser, port, connected (без адреса вкладки).
// Вкладки сессий (03.11.2026, metis-0764). Демон общий, а вкладка без поля session — одна на всех: две сессии в ней
// уводят друг у друга страницу, консоль и /events. Поэтому /open, /eval, /cmd, /console и /events принимают
// session — имя своей сессии (как в ListAgents: zeus, athena-app; буквы, цифры, ._@:-, до 64 знаков). Своя вкладка
// создаётся фоном первым /open с этим session, у неё свои консоль, фокус и /events; target:"work" с session — она же.
// Без session — общая вкладка, как раньше. Закончил — POST /close-tab {session}; брошенную демон закрывает сам через
// 6 часов без команд. Подключение к браузеру одно на все вкладки — окно «Разрешить» не повторяется. Вкладок сессий
// не больше 12 (429 — закройте свою).
//   GET  /health                           — браузер, порт, общая вкладка и её адрес, вкладки сессий
//   POST /open   {url, wait?, console?, focus?, session?} — открыть URL в рабочей вкладке (создаётся фоном при первом вызове), дождаться load;
//                                            focus:true — эмуляция фокуса для этой страницы (см. «Фоновая вкладка»); без поля — выключена
//                                            console:true — ловить консоль и ошибки JS этой страницы, false — выключить,
//                                            без поля — как было (по умолчанию выключено)
//   POST /console {on, session?}           — включить или выключить консоль без перехода
//   POST /eval   {expr, target?, world?, session?} — Runtime.evaluate с awaitPromise в изолированном мире; world:"main" — в мире страницы,
//                                            когда нужны её переменные, в том числе повешенные хуком из addScriptToEvaluateOnNewDocument
//                                            (без main чтение молча вернёт undefined). Без target — в рабочей вкладке
//   POST /cmd    {method, params, target?, session?} — любая команда CDP; без target — уровень браузера, target:"work" — рабочая вкладка
//   GET  /events [?session=…]              — запросы сайта (XHR, fetch, документы), журнал браузера, а при console:true консоль и ошибки JS
//   POST /close-tab {session}              — закрыть вкладку своей сессии (общую так не закрыть)
//   POST /close                            — закрыть все вкладки демона и отключиться: демон общий, это выключает его у всех сессий
// Тело ответа Network-запроса: /cmd {method:"Network.getResponseBody", params:{requestId}, target:"work"}.
// Следы автоматизации, которые ищут антиботы, и что с ними здесь (проверено в Chrome 153, 10–11.10.2026):
// - свой код в мире страницы — сайт оборачивает DOM-методы и видит чужие вызовы; /eval по умолчанию идёт в изолированный мир;
// - Runtime.enable ВИДЕН: старый признак (геттер stack у ошибки в console.debug) V8 закрыл в 2025 и rebrowser его не
//   ловит, но Brotector ловит по геттеру Error.prototype.name — на console.debug(new Error('')) его читают 3 раза
//   вместо 1. Поэтому Runtime включается только с console:true, а на сайтах с защитой его не включать.
//   Page, Network и Log этой проверкой не видны (1 чтение, как без отладчика);
// - navigator.webdriver — при отладке через chrome://inspect он false; true бывает только у браузера, запущенного
//   с --enable-automation или --headless, и Emulation.setAutomationOverride его не выключает.
// Фоновая вкладка (проверено 13–14.10.2026). Рабочая вкладка создаётся фоном, и её окно обычно
// закрыто другими: document.visibilityState = 'hidden', requestAnimationFrame стоит. Тогда ленивые части страницы не
// рисуются (данные не появляются в DOM), а меню на React молча не выполняет пункт после element.click().
// - Выводить окно вперёд (osascript activate, Page.bringToFront) НЕ надо: macOS через секунду снова помечает его
//   закрытым, а пользователю мешает. Пользователя держать браузер на экране не просить.
// - Надо, как Playwright: Emulation.setFocusEmulationEnabled {enabled:true} на вкладке — страница видима и в фокусе
//   (visible, hasFocus() = true), хотя окно скрыто. Включать ТОЛЬКО там, где нужно: /open {url, focus:true}; следующий
//   /open без focus выключает. На сайтах с защитой от ботов не проверено — там без focus. У демона, запущенного
//   до 14.10.2026, поля focus нет: /cmd Emulation.setFocusEmulationEnabled {enabled:true|false} с target:"work", и
//   после работы обязательно выключить — вкладка общая.
// - Нажатия — настоящие: /cmd Input.dispatchMouseEvent mouseMoved → mousePressed → mouseReleased (button:"left",
//   clickCount:1) в центр getBoundingClientRect() элемента. element.click() годится для простых кнопок, но не для меню.
// - Нажатие не сработало — сначала смотреть элемент, а не перебирать способы: el.disabled (элемент
//   неактивен, пока сайт занят), что лежит в точке нажатия (document.elementFromPoint), не сменилась ли страница.
// - Клавиша Escape через Input.dispatchKeyEvent может увести со страницы — закрывать меню
//   повторным нажатием на то, чем открыли, а не Escape.
// Вызов-ответ и блокировка вкладки (16.11.2026):
// - Обычные клиенты, как раньше, шлют X-CDP-Token. Клиент, который не хочет отдавать токен, шлёт X-CDP-Auth:
//   v1.<ts_мс>.<nonce_hex>.<hmac>, hmac = HMAC-SHA256(токен, "req\nМЕТОД\nURL\nts\nnonce\nsha256(тело)"); окно ±30 с,
//   повтор nonce отклоняется. Ответ на такой запрос несёт X-CDP-Proof = HMAC(токен, "res\nnonce\nстатус\nsha256(тело ответа)"):
//   так клиент видит, что отвечает настоящий демон, а не чужой процесс на порту.
// - POST /auth/challenge {nonce} (без пароля) → {proof}: HMAC(токен, "daemon\nпорт\nбраузер\nnonce"); клиент проверяет демон
//   до первой отправки чего-либо важного. Токена из proof не восстановить.
// - POST /lock {session?, on, nonce, ttl?, renew?} (с паролем): запирает вкладку за nonce (32–128 hex), ttl мс (по умолчанию 60000,
//   максимум 120000); блокировка снимается сама. Пока она есть, /eval, /cmd, /open, /events, /console, /quiet, /close-tab к этой вкладке
//   (в том числе по её targetId и Network.getResponseBody) принимаются только с заголовком X-CDP-Lock: <nonce>, остальным — 423.
//   Браузерный /cmd без этого заголовка не может назвать вкладку по targetId/sessionId и не может attach/close/читать cookie.
//   Межсайтовый iframe — отдельный target со своим targetId, и чей он, демон не разбирает (metis-1734): пока заперта хоть одна
//   вкладка, /eval и /cmd с target не-страницы (iframe, worker, tab) без этого заголовка — 423; другие страницы — как раньше.
//   renew:true продлевает свою блокировку (истекла — 410), on:false снимает (нужен свой nonce).
import fs from 'fs'; import { execFileSync } from 'child_process'; import http from 'http'; import os from 'os'; import path from 'path'; import crypto from 'crypto';

// имя папки и программы — ключ с заглавной, как в captcha.py
const cap = k => k[0].toUpperCase() + k.slice(1);
const PROFILES = { comet: cap('comet'), chrome: 'Google/Chrome', 'chrome-beta': 'Google/Chrome Beta', canary: 'Google/Chrome Canary', chromium: 'Chromium', edge: 'Microsoft Edge', brave: 'BraveSoftware/Brave-Browser', arc: 'Arc/User Data' };
const PORTS = { comet: 9333, chrome: 9334 };
const argv = process.argv.slice(2), pi = argv.indexOf('--port');
let DEFAULT = {};
try { DEFAULT = JSON.parse(fs.readFileSync(path.join(os.homedir(), '.config', 'cdp-daemon', 'default.json'), 'utf8')) || {}; } catch {}
const browser = argv.filter((a, i) => pi < 0 || (i !== pi && i !== pi + 1))[0] || DEFAULT.browser || 'chrome';
let file = PROFILES[browser] ? path.join(os.homedir(), 'Library/Application Support', PROFILES[browser], 'DevToolsActivePort') : path.resolve(browser);
if (fs.existsSync(file) && fs.statSync(file).isDirectory()) file = path.join(file, 'DevToolsActivePort');
const name = PROFILES[browser] ? browser : path.basename(path.dirname(file));
const PORT = pi >= 0 ? +argv[pi + 1] : (browser === DEFAULT.browser && +DEFAULT.port) || PORTS[browser] || 9335;

// Пароль на команды (27.10.2026): окна ролей получают локальные порты, а демон держит вкладку со входами
// пользователя. Файл 0600 вне ~/.claude; песочница окон его не читает (denyRead), поэтому команды шлют только сессии
// пользователя. Создаётся при первом запуске, общий для всех демонов.
const TOKEN_FILE = path.join(os.homedir(), '.config', 'cdp-daemon', 'token');
function loadToken() {
  try { const t = fs.readFileSync(TOKEN_FILE, 'utf8').trim(); if (/^[0-9a-f]{64}$/.test(t)) return t; } catch {}
  fs.mkdirSync(path.dirname(TOKEN_FILE), { recursive: true, mode: 0o700 });
  const t = (globalThis.crypto.getRandomValues(new Uint8Array(32))).reduce((s, b) => s + b.toString(16).padStart(2, '0'), '');
  fs.writeFileSync(TOKEN_FILE, t + '\n', { mode: 0o600 });
  return t;
}
const TOKEN = loadToken();
const sha = d => crypto.createHash('sha256').update(d).digest('hex');
const hmac = (...parts) => crypto.createHmac('sha256', TOKEN).update(parts.join('\n')).digest('hex');
const eqStr = (a, b) => { const x = Buffer.from(String(a ?? '')), y = Buffer.from(String(b ?? '')); return x.length === y.length && crypto.timingSafeEqual(x, y); };
// X-CDP-Auth: проверка подписи запроса; повтор nonce в течение окна — отказ. Возвращает nonce или null
const seenNonce = new Map(), AUTH_WINDOW_MS = 30e3;
function checkHmac(req, body) {
  const m = /^v1\.(\d{10,15})\.([0-9a-f]{16,64})\.([0-9a-f]{64})$/.exec(String(req.headers['x-cdp-auth'] ?? ''));
  if (!m) return null;
  const [, ts, nonce, mac] = m, now = Date.now();
  if (Math.abs(now - +ts) > AUTH_WINDOW_MS || seenNonce.has(nonce)) return null;
  if (!eqStr(mac, hmac('req', req.method, req.url, ts, nonce, sha(body)))) return null;
  for (const [n, t] of seenNonce) if (now - t > 2 * AUTH_WINDOW_MS) seenNonce.delete(n);
  seenNonce.set(nonce, now); return nonce;
}

let ws, ready, bye = false, id = 0;
// Вкладки демона по ключу: '' — общая (без session), иначе имя сессии. У каждой свои события, запросы и загрузки.
const tabs = new Map(), creating = new Map(), pend = new Map(), sessions = {}, waiters = [];
const MAX_TABS = 12, TAB_IDLE_MS = 6 * 3600e3;
const httpErr = (status, msg) => Object.assign(new Error(msg), { status });
const tabKey = s => {
  if (s === undefined || s === null || s === '') return '';
  if (typeof s !== 'string' || !/^[\w.@:-]{1,64}$/.test(s)) throw httpErr(400, 'session: до 64 знаков из букв, цифр и ._@:-');
  return s;
};
// Блокировка вкладки: пока идёт ввод кода, к вкладке допускается только держатель nonce
const LOCK_DEFAULT_MS = 60e3, LOCK_MAX_MS = 120e3;
const lockOf = t => { if (t?.lock && Date.now() > t.lock.until) t.lock = null; return t?.lock || null; };
const gate = (t, h) => { const l = lockOf(t); if (l && !eqStr(h, l.nonce)) throw httpErr(423, 'вкладка заперта: идёт ввод кода'); };
const tabByTarget = t => [...tabs.values()].find(x => x.targetId === t || (sessions[t] && x.sessionId === sessions[t]));
// Куда целится /eval и /cmd: без target или "work" — вкладка сессии, иначе вкладка с таким targetId (если она наша)
const gateReq = async (j, key, h) => {
  if (!j.target || j.target === 'work') return gate(tabs.get(key), h);
  const own = tabByTarget(j.target); if (own) return gate(own, h);
  const locked = [...tabs.values()].some(t => { const l = lockOf(t); return l && !eqStr(h, l.nonce); });
  if (locked && (await send('Target.getTargetInfo', { targetId: j.target })).targetInfo.type !== 'page')
    throw httpErr(423, 'вкладка заперта: идёт ввод кода, а target — не страница (iframe или worker)');
};
// Браузерный /cmd (без target) не должен обходить блокировку: называть запертую вкладку, подключаться к вкладкам, читать cookie
const LOCK_DENY = /^(Target\.(attachToTarget|attachToBrowserTarget|sendMessageToTarget|closeTarget|activateTarget|detachFromTarget|exposeDevToolsProtocol|setAutoAttach)|Storage\.|Network\.(getAllCookies|getCookies|getResponseBody)|Fetch\.|Browser\.|Page\.)/;
// То же для /cmd в свою вкладку: эти методы действуют на весь браузер, с какой бы вкладки их ни позвали
const LOCK_DENY_WIDE = /^(Target\.|Storage\.|Network\.(getAllCookies|getCookies)|Browser\.)/;
function gateBrowserCmd(method, params, h, deny = LOCK_DENY) {
  for (const t of tabs.values()) {
    const l = lockOf(t); if (!l || eqStr(h, l.nonce)) continue;
    const s = JSON.stringify(params || {});
    if (deny.test(String(method)) || s.includes(t.targetId) || s.includes(t.sessionId)) throw httpErr(423, 'вкладка заперта: идёт ввод кода');
  }
}
const tabOf = sessionId => { for (const t of tabs.values()) if (t.sessionId === sessionId) return t; };
const send = async (method, params = {}, sessionId) => { await ready; return new Promise((res, rej) => { const i = ++id; pend.set(i, { res, rej }); ws.send(JSON.stringify({ id: i, method, params, sessionId })); }); };
// Свой JS выполняем в изолированном мире: DOM, cookie и fetch от имени сайта те же, а JS-окружение своё, поэтому
// обёртки сайта над querySelector, fetch и т. п. наших вызовов не видят. Переменные страницы доступны только с world:"main".
// Контекст мира живёт до следующего перехода: если страница перешла между createIsolatedWorld и evaluate, наш код
// ещё не запускался, и повтор безопасен. Опрос грузящейся вкладки с редиректом так проходит без ошибок; при переходах
// чаще нескольких раз в секунду пяти попыток может не хватить — тогда ошибка уходит вызывающему.
// У воркеров нет домена Page — там считаем в их единственном контексте.
async function evaluate(sessionId, expression, world) {
  const p = { expression, awaitPromise: true, returnByValue: true };
  for (let attempt = 0; world !== 'main'; attempt++) {
    let frameId;
    try { frameId = (await send('Page.getFrameTree', {}, sessionId)).frameTree.frame.id; } catch (e) {
      if (/wasn't found/.test(e.message)) break;
      throw e;
    }
    try {
      const { executionContextId } = await send('Page.createIsolatedWorld', { frameId, worldName: 'cdp-daemon' }, sessionId);
      return await send('Runtime.evaluate', { ...p, contextId: executionContextId }, sessionId);
    } catch (e) {
      if (attempt < 4 && /Cannot find context|No frame/.test(e.message)) { await new Promise(r => setTimeout(r, 100)); continue; }
      throw e;
    }
  }
  return send('Runtime.evaluate', p, sessionId);
}
// Адрес и заголовок вкладки — из браузера, без JS в странице.
const tabInfo = async targetId => { const { targetInfo: i } = await send('Target.getTargetInfo', { targetId }); return { url: i.url, title: i.title }; };
const waitEvent = (sessionId, method, ms, test = () => true) => new Promise((res, rej) => {
  const w = { sessionId, method, test, res }; waiters.push(w);
  setTimeout(() => { const i = waiters.indexOf(w); if (i >= 0) { waiters.splice(i, 1); rej(new Error('timeout')); } }, ms);
});

// Рабочая вкладка (общая или своя у сессии): фоном, с включёнными сетью и журналом, консоль — по просьбе.
// Закрыли — создаётся заново при следующем вызове.
async function workTab(key = '') {
  const have = tabs.get(key); if (have) { have.used = Date.now(); return have; }
  if (!creating.has(key)) creating.set(key, (async () => {
    try {
      if (key && [...tabs.keys()].filter(Boolean).length >= MAX_TABS)
        throw httpErr(429, `вкладок сессий уже ${MAX_TABS} — закройте свою: POST /close-tab {session}`);
      const { targetId } = await send('Target.createTarget', { url: 'about:blank', background: true });
      const { sessionId } = await send('Target.attachToTarget', { targetId, flatten: true });
      const t = { key, targetId, sessionId, frameId: null, console: false, used: Date.now(),
        post: false, quiet: false, events: [], netIds: new Set(), loads: new Set(), navs: new Set() };
      tabs.set(key, t);  // до enable: события новой вкладки сразу идут в её журнал
      try {
        for (const d of ['Page', 'Network', 'Log']) await send(d + '.enable', {}, sessionId);
        await send('Page.setLifecycleEventsEnabled', { enabled: true }, sessionId);
        t.frameId = (await send('Page.getFrameTree', {}, sessionId)).frameTree.frame.id;
      } catch (e) { tabs.delete(key); await send('Target.closeTarget', { targetId }).catch(() => {}); throw e; }
      return t;
    } finally { creating.delete(key); }
  })());
  return creating.get(key);
}
async function closeTab(key) {
  const t = tabs.get(key); if (!t) return false;
  tabs.delete(key); await send('Target.closeTarget', { targetId: t.targetId }).catch(() => {});
  return true;
}
// Свою вкладку создаёт только /open: /eval, /cmd и /console с session без неё — ошибка, а не пустая about:blank
const tabFor = key => key && !tabs.has(key) && !creating.has(key)
  ? Promise.reject(httpErr(404, `у сессии ${key} нет вкладки — сначала POST /open {url, session}`)) : workTab(key);
async function setConsole(key, on) {
  const w = await tabFor(key);
  if (w.console !== on) { await send(on ? 'Runtime.enable' : 'Runtime.disable', {}, w.sessionId); w.console = on; }
  return { console: on };
}
const sess = async (t, key) => !t || t === 'work' ? (await tabFor(key)).sessionId
  : sessions[t] || (sessions[t] = (await send('Target.attachToTarget', { targetId: t, flatten: true })).sessionId);
// Брошенные вкладки сессий (сессия кончилась без /close-tab) закрываем сами; общую не трогаем
setInterval(() => { for (const t of tabs.values()) if (t.key && Date.now() - t.used > TAB_IDLE_MS) closeTab(t.key); }, 600e3).unref();

// Загрузку ждём, как Puppeteer, по документу главного фрейма: тому, что вернул Page.navigate, или следующему, если
// страница сама ушла дальше (JS-редирект, заглушка, загрузка SPA). Документы, начатые до /open, не засчитываются —
// поздний load прошлой страницы ожидание не завершит. Без loaderId это переход внутри документа (по якорю), load не будет.
// Консоль включаем уже после загрузки: Runtime.enable отдаёт накопленные сообщения текущего документа, то есть новой страницы.
async function open(key, url, wait = 30000, withConsole, focus, post) {
  const w = await workTab(key);
  w.post = !!post;  // тела запросов в /events — только по просьбе этого /open
  if (withConsole === false) await setConsole(key, false);
  // Эмуляция фокуса — только для этого перехода и только по просьбе: на сайтах с защитой её не
  // проверяли, а вкладку могут делить сессии. Каждый /open ставит её заново, поэтому чужая сессия не унаследует включённую
  await send('Emulation.setFocusEmulationEnabled', { enabled: !!focus }, w.sessionId);
  const nav = new Set(); w.navs.add(nav);  // loaderId документов главного фрейма, начатых во время этого /open
  try {
    const r = await send('Page.navigate', { url }, w.sessionId);
    if (r.errorText) return { error: r.errorText };
    let timedOut = false;
    if (r.loaderId) {
      nav.add(r.loaderId);
      if (![...nav].some(l => w.loads.has(l)))
        timedOut = await waitEvent(w.sessionId, 'Page.lifecycleEvent', wait,
          p => p.name === 'load' && p.frameId === w.frameId && nav.has(p.loaderId)).then(() => false, () => true);
    }
    if (withConsole === true) await setConsole(key, true);
    return { ...await tabInfo(w.targetId), timedOut };
  } finally { w.navs.delete(nav); }
}

// P1 (16.11.2026): тела запросов (postData) по умолчанию НЕ сохраняем — в журнал идёт только их размер.
// Включить для отладки API: /open {post:true} (действует до следующего /open без post). На хостах из SECRET_HOST тело
// не сохраняется никогда, даже с post:true: туда может уйти код-пароль или логин.
const SECRET_HOST = /(^|\.)(tbank\.ru|tinkoff\.ru|sberbank\.ru|sber\.ru|sberbank-online\.ru|passport\.yandex\.[a-z]+|id\.yandex\.[a-z]+|gosuslugi\.ru|alfabank\.ru|vtb\.ru|raiffeisen\.ru)$/i;
const secretUrl = u => { try { return SECRET_HOST.test(new URL(u).hostname); } catch { return true; } };
const postOf = (tab, r) => {
  const d = r.postData; if (d === undefined && !r.hasPostData) return undefined;
  if (tab.post && !secretUrl(r.url)) return d?.slice(0, 2000);
  return `[скрыто${d ? ', ' + d.length + ' симв.' : ''}]`;
};

// Из событий рабочей вкладки оставляем то, что нужно для разбора сайта: консоль, ошибки и запросы без картинок и шрифтов.
function note(tab, m) {
  if (tab.quiet) return;  // P2: /quiet {on:true}
  const { netIds } = tab;
  const p = m.params, t = new Date().toISOString().slice(11, 19); let e = null;
  if (m.method === 'Network.requestWillBeSent' && !['Image', 'Font', 'Stylesheet', 'Media'].includes(p.type)) {
    netIds.add(p.requestId); if (netIds.size > 5000) netIds.delete(netIds.values().next().value);  // запросы без конца (WebSocket, long-poll)
    e = { t, net: 'request', id: p.requestId, method: p.request.method, type: p.type, url: p.request.url, post: postOf(tab, p.request) };
  } else if (m.method === 'Network.responseReceived' && netIds.has(p.requestId)) e = { t, net: 'response', id: p.requestId, status: p.response.status, mime: p.response.mimeType, url: p.response.url };
  else if (m.method === 'Network.loadingFailed' && netIds.has(p.requestId)) { netIds.delete(p.requestId); e = { t, net: 'failed', id: p.requestId, error: p.errorText }; }
  else if (m.method === 'Network.loadingFinished') netIds.delete(p.requestId);  // запрос закончен: id больше не нужен, тело — по requestId
  else if (m.method === 'Runtime.consoleAPICalled') e = { t, console: p.type, text: p.args.map(a => a.value ?? a.description ?? a.type).join(' ') };
  else if (m.method === 'Runtime.exceptionThrown') e = { t, error: p.exceptionDetails.exception?.description || p.exceptionDetails.text };
  else if (m.method === 'Log.entryAdded') e = { t, log: p.entry.level, text: p.entry.text, url: p.entry.url };
  if (e) { tab.events.push(e); if (tab.events.length > 2000) tab.events.shift(); }
}

// Команды принимаем только от локальных скриптов (curl, python, node). Запрос со страницы в браузере несёт Origin
// или Sec-Fetch-Site, а подмена DNS (rebinding) — чужой Host: без этой проверки любой сайт мог бы выполнить свой JS
// во вкладке, где пользователь вошёл в аккаунт.
const LOCAL_HOSTS = new Set([`127.0.0.1:${PORT}`, `localhost:${PORT}`]);
async function handle(req, res) {
  if (req.headers.origin || req.headers['sec-fetch-site'] || !LOCAL_HOSTS.has(req.headers.host)) { res.statusCode = 403; return res.end('только для локальных скриптов'); }
  // Куски склеиваем до декодирования: буква кириллицы на стыке двух кусков иначе превращается в «�»
  const chunks = []; for await (const c of req) chunks.push(c);
  const raw = Buffer.concat(chunks), b = raw.toString('utf8');
  // Два способа войти: X-CDP-Token (как раньше) или подпись X-CDP-Auth. Подпись есть, но неверна — 401, на токен не откатываемся
  const cnonce = checkHmac(req, raw), badHmac = req.headers['x-cdp-auth'] !== undefined && !cnonce;
  const authed = !badHmac && (!!cnonce || eqStr(req.headers['x-cdp-token'], TOKEN));
  if (cnonce) {  // ответ подписываем: клиент проверяет, что за портом настоящий демон
    const end = res.end.bind(res);
    res.end = chunk => { const body = chunk == null ? '' : String(chunk); res.setHeader('X-CDP-Proof', hmac('res', cnonce, res.statusCode, sha(body))); return end(body); };
  }
  const lockH = req.headers['x-cdp-lock'];
  try {
    const j = JSON.parse(b || '{}'), [u, qs] = req.url.split('?'); let out;
    const key = tabKey(j.session ?? new URLSearchParams(qs || '').get('session'));
    // доказательство демона без пароля: клиент шлёт свой nonce, получает HMAC, не раскрывающий токен
    if (u === '/auth/challenge' && req.method === 'POST') {
      if (typeof j.nonce !== 'string' || !/^[0-9a-f]{16,128}$/.test(j.nonce)) throw httpErr(400, 'nonce: 16–128 hex');
      res.end(JSON.stringify({ proof: hmac('daemon', PORT, name, j.nonce) })); return;
    }
    // без пароля — только «жив ли и к чему подключён» (проверка занятого порта, «уже запущен?»); адрес вкладки — с паролем
    if (u === '/health' && !authed) out = { browser: name, port: PORT, connected: ws?.readyState === 1 };
    else if (!authed) { res.statusCode = 401; return res.end(`нужен заголовок X-CDP-Token: $(cat ${TOKEN_FILE.replace(os.homedir(), '~')})`); }
    else if (u === '/health') {
      const info = async t => ({ targetId: t.targetId, console: t.console, url: (await tabInfo(t.targetId).catch(() => ({}))).url });
      const all = [...tabs.values()], shared = tabs.get('');
      out = { browser: name, port: PORT, connected: ws?.readyState === 1, work: shared ? await info(shared) : null,
        sessions: await Promise.all(all.filter(t => t.key).map(async t => ({ session: t.key, ...await info(t), idleMin: Math.round((Date.now() - t.used) / 60e3) }))) };
    }
    else if (u === '/open') { gate(tabs.get(key), lockH); out = await open(key, j.url, j.wait, j.console === undefined ? undefined : !!j.console, !!j.focus, !!j.post); }
    else if (u === '/quiet') {  // P2: пока on — события вкладки не пишутся; при включении журнал очищается
      const t = tabs.get(key); if (!t) throw httpErr(404, 'нет такой вкладки');
      gate(t, lockH); t.quiet = !!j.on; if (t.quiet) t.events = []; t.used = Date.now(); out = { quiet: t.quiet };
    }
    else if (u === '/lock') {
      const t = tabs.get(key); if (!t) throw httpErr(404, 'нет такой вкладки');
      if (typeof j.nonce !== 'string' || !/^[0-9a-f]{32,128}$/.test(j.nonce)) throw httpErr(400, 'nonce: 32–128 hex');
      const l = lockOf(t);
      if (j.on) {
        const ttl = Math.min(Math.max(+j.ttl || LOCK_DEFAULT_MS, 1000), LOCK_MAX_MS);
        if (j.renew && !l) throw httpErr(410, 'блокировка истекла');
        if (l && (!j.renew || !eqStr(j.nonce, l.nonce))) throw httpErr(423, 'вкладка уже заперта');
        t.lock = { nonce: j.nonce, until: Date.now() + ttl }; t.used = Date.now();
      } else if (l) { if (!eqStr(j.nonce, l.nonce)) throw httpErr(423, 'вкладка заперта другим'); t.lock = null; }
      out = { locked: !!t.lock };
    }
    else if (u === '/console') { gate(tabs.get(key), lockH); out = await setConsole(key, !!j.on); }
    else if (u === '/eval') {
      await gateReq(j, key, lockH);
      const r = await evaluate(await sess(j.target, key), j.expr, j.world);
      out = r.exceptionDetails ? { error: r.exceptionDetails.exception?.description || r.exceptionDetails.text } : r.result.value;
    } else if (u === '/cmd') {
      // Extensions.loadUnpacked подменяет ручную («Загрузить распакованное») установку расширения с тем же id
      // временной, привязанной к этому подключению: отключился демон — расширение пропало из браузера
      // (так пропадает установленное вручную расширение). Обновлять код — chrome.runtime.reload() или «Обновить».
      // Осознанная временная загрузка нового расширения — с полем temporary: true.
      if (j.method === 'Extensions.loadUnpacked' && j.temporary !== true)
        throw httpErr(409, 'Extensions.loadUnpacked заменит постоянную установку временной — расширение пропадёт при отключении демона. Обновление: chrome.runtime.reload() в его service worker или «Обновить» в chrome://extensions. Нарочно временно — temporary: true');
      if (j.target) await gateReq(j, key, lockH);
      gateBrowserCmd(j.method, j.params, lockH, j.target ? LOCK_DENY_WIDE : LOCK_DENY);
      out = await send(j.method, j.params || {}, j.target ? await sess(j.target, key) : undefined);
    } else if (u === '/events') { const t = tabs.get(key); gate(t, lockH); out = t ? t.events : []; if (t) { t.events = []; t.used = Date.now(); } }
    else if (u === '/close-tab') {
      if (!key) throw httpErr(400, 'нужен session: общую вкладку закрывает только /close');
      gate(tabs.get(key), lockH);
      out = { closed: await closeTab(key) };
    } else if (u === '/close') {
      for (const t of tabs.values()) gate(t, lockH);
      for (const t of [...tabs.keys()]) await closeTab(t);
      bye = true; res.end('closed'); ws.close(); server.close(); return;
    } else { res.statusCode = 404; out = 'есть /health /auth/challenge /lock /open /quiet /console /eval /cmd /events /close-tab /close'; }
    res.end(typeof out === 'string' ? out : JSON.stringify(out ?? null, null, 1));
  } catch (e) { res.statusCode = e.status || 500; res.end(String(e.message)); }
}

// Порт отладки без файла: слушающий сокет 127.0.0.1 главного процесса браузера (metis-1730, вариант А — ответ владельца 02.01.2027).
// Нужен демону из launchd: файл в профиле macOS ему не даёт, а список портов виден. Окно «Разрешить» остаётся. Идентификатор
// в пути /devtools/browser при включённом подтверждении не нужен (Chromium devtools_http_handler.cc; проверено в Chrome 159),
// но Google этого не обещает. Процессы с --user-data-dir, --headless и --remote-debugging-* — не браузер владельца, пропускаем.
// → порт; null — браузер закрыт или отладка выключена; undefined — узнать не вышло
const APPS = { chrome: 'Google Chrome', comet: cap('comet') };
function socketPort() {
  const app = PROFILES[browser] && APPS[browser];
  if (!app) return undefined;
  const run = (cmd, ...a) => execFileSync(cmd, a, { encoding: 'utf8', timeout: 10e3, maxBuffer: 32 << 20, stdio: ['ignore', 'pipe', 'ignore'] });
  try {
    const bin = `/${app}.app/Contents/MacOS/${app}`, pids = [];
    for (const l of run('/bin/ps', '-axww', '-U', String(process.getuid()), '-o', 'pid=,command=').split('\n')) {
      const m = /^\s*(\d+) (.*)$/.exec(l), at = m ? m[2].indexOf(bin) : -1;
      if (at < 0 || !/^\/(Applications|Users\/[^/]+\/Applications)$/.test(m[2].slice(0, at))) continue;
      const rest = m[2].slice(at + bin.length);
      if ((rest === '' || rest[0] === ' ') && !/ --(user-data-dir|headless|remote-debugging)/.test(rest)) pids.push(m[1]);
    }
    if (!pids.length) return null;
    let out;
    // lsof выходит с кодом 1, когда подходящих сокетов нет
    try { out = run('/usr/sbin/lsof', '-nP', '-a', '-p', pids.join(','), '-iTCP@127.0.0.1', '-sTCP:LISTEN', '-Fn'); } catch (e) { if (e.status === 1 && !e.stdout) return null; throw e; }
    const ports = [...new Set([...out.matchAll(/^n127\.0\.0\.1:(\d+)$/gm)].map(m => m[1]))];
    return ports.length === 1 ? ports[0] : ports.length ? undefined : null;
  } catch { return undefined; }
}

function connect() {
  let p;
  try { p = fs.readFileSync(file, 'utf8').split('\n'); } catch (e) {
    // EPERM при живом файле — macOS (TCC) не пускает процесс к данным Chrome: так бывает у запуска из launchd (30.12.2026, metis-1730)
    const denied = e.code === 'EPERM' || e.code === 'EACCES', port = denied ? socketPort() : null;
    if (port) p = [port, '/devtools/browser'];
    else if (denied && port === undefined) {
      console.log(`нет доступа (${e.code}) к ${file}: файл есть, но macOS не даёт этому процессу его читать — запустите демон из iTerm`);
      process.exit(1);
    } else {
    // текст «нет /…» узнаёт Пантеон (lib/browser_daemon.py, PATTERNS off)
    console.log(`нет ${file}. ` + (PROFILES[browser] ? 'Откройте в этом браузере chrome://inspect/#remote-debugging и включите отладку'
      : 'Запустите браузер с --remote-debugging-port=0 --user-data-dir=<эта папка>'));
    process.exit(1);
    }
  }
  console.log(`127.0.0.1:${PORT} свободен, подключаюсь к ${name} (порт браузера ${p[0]}) — в браузере нажмите «Разрешить»`);
  ws = new WebSocket(`ws://127.0.0.1:${p[0]}${p[1]}`);
  ready = new Promise(r => { ws.onopen = () => { console.log(`connected ${name}`); r(); }; });
  ws.onmessage = e => {
    const m = JSON.parse(e.data);
    if (m.id && pend.has(m.id)) { const x = pend.get(m.id); pend.delete(m.id); return m.error ? x.rej(new Error(JSON.stringify(m.error))) : x.res(m.result); }
    if (m.method === 'Target.detachedFromTarget') {
      for (const [k, t] of tabs) if (t.sessionId === m.params.sessionId) tabs.delete(k);
      for (const t in sessions) if (sessions[t] === m.params.sessionId) delete sessions[t];
    }
    const tab = m.sessionId && tabOf(m.sessionId);
    if (tab) note(tab, m);
    // Документы главного фрейма рабочей вкладки: init — новый документ (его ждёт идущий /open), load запоминаем,
    // потому что страница может загрузиться раньше, чем open() начнёт его ждать
    if (tab && m.method === 'Page.lifecycleEvent' && m.params.frameId === tab.frameId) {
      if (m.params.name === 'init') for (const n of tab.navs) n.add(m.params.loaderId);
      if (m.params.name === 'load') { tab.loads.add(m.params.loaderId); if (tab.loads.size > 200) tab.loads.delete(tab.loads.values().next().value); }
    }
    for (const w of waiters) if (w.sessionId === m.sessionId && w.method === m.method && w.test(m.params)) { waiters.splice(waiters.indexOf(w), 1); w.res(m.params); break; }
  };
  ws.onerror = () => {};
  ws.onclose = () => { console.log(bye ? 'отключился' : `ws closed — ${name} закрыт, отказал в доступе или порт ${p[0]} устарел`); process.exit(bye ? 0 : 1); };
}

const server = http.createServer(handle);
server.on('error', async e => {
  if (e.code !== 'EADDRINUSE') { console.log(e.message); process.exit(1); }
  const h = await fetch(`http://127.0.0.1:${PORT}/health`).then(r => r.json()).catch(() => null);
  console.log(h?.browser === name ? `уже запущен: ${name} на 127.0.0.1:${PORT} — работайте через него`
    : `порт ${PORT} занят (${h?.browser ? 'прокси к ' + h.browser : 'другой процесс'}) — проверьте lsof -nP -iTCP:${PORT} или задайте --port`);
  process.exit(h?.browser === name ? 0 : 1);
});
server.listen(PORT, '127.0.0.1', connect);
