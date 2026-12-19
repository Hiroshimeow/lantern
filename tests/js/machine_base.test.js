'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { makeBase, install } = require('../../static/machine_base.js');

const loc = { origin: 'http://a.local:9999', host: 'a.local:9999' };
const b = makeBase('/m/b', loc);

test('url: root-relative gets the prefix once', () => {
  assert.equal(b.url('/api/list?path=x'), '/m/b/api/list?path=x');
  assert.equal(b.url('/m/b/api/list'), '/m/b/api/list');
  assert.equal(b.url('/m/b'), '/m/b');
  // REG-HUB-REGISTRY: the machine list and other machines belong to the outer machine.
  assert.equal(b.url('/m/bb/api'), '/m/bb/api');
  assert.equal(b.url('/api/machines'), '/api/machines');
  assert.equal(b.url('/api/machines/health?ids=x'), '/api/machines/health?ids=x');
  assert.equal(b.url('/api/machinesx'), '/m/b/api/machinesx');
});
test('url: protocol-relative, relative and foreign URLs untouched', () => {
  assert.equal(b.url('//cdn.example/x.js'), '//cdn.example/x.js');
  assert.equal(b.url('static/x.js'), 'static/x.js');
  assert.equal(b.url('https://other.example/api'), 'https://other.example/api');
  assert.equal(b.url('data:text/plain,hi'), 'data:text/plain,hi');
  assert.equal(b.url('blob:http://a.local:9999/uuid'), 'blob:http://a.local:9999/uuid');
});
test('url: same-origin absolute and ws URLs get the prefix', () => {
  assert.equal(b.url('http://a.local:9999/api/x'), 'http://a.local:9999/m/b/api/x');
  assert.equal(b.url('ws://a.local:9999/ws'), 'ws://a.local:9999/m/b/ws');
  assert.equal(b.url('ws://a.local:9999'), 'ws://a.local:9999/m/b/');
  assert.equal(b.url('http://a.local:9999/m/b/api/x'), 'http://a.local:9999/m/b/api/x');
});
test('url: non-strings pass through', () => {
  const u = new URL('http://x/y');
  assert.equal(b.url(u), u);
  assert.equal(b.url(null), null);
});
test('path: strips the prefix for the app', () => {
  assert.equal(b.path('/m/b'), '/');
  assert.equal(b.path('/m/b/'), '/');
  assert.equal(b.path('/m/b/docs/a'), '/docs/a');
  assert.equal(b.path('/m/bb/x'), '/m/bb/x');
  assert.equal(b.path('/docs'), '/docs');
});
test('html: run-time markup is prefixed once', () => {
  const out = b.html('<img src="/api/thumb?p=1"><a href=\'/x\'>x</a><a href="//cdn/x">c</a><img src="/m/b/api/t">');
  assert.equal(out, '<img src="/m/b/api/thumb?p=1"><a href=\'/m/b/x\'>x</a><a href="//cdn/x">c</a><img src="/m/b/api/t">');
});
test('no base: everything is identity', () => {
  const n = makeBase('', loc);
  assert.equal(n.url('/api/x'), '/api/x');
  assert.equal(n.path('/docs'), '/docs');
  assert.equal(n.html('<img src="/a">'), '<img src="/a">');
});

function fakeWindow() {
  const calls = { fetch: [], open: [], ws: [], es: [], push: [], win: [], beacon: [] };
  class XHR { open(method, address) { calls.xhr = [method, address]; } }
  class WS { constructor(a, p) { calls.ws.push([a, p]); } }
  WS.OPEN = 1;
  class ES { constructor(a) { calls.es.push(a); } }
  class El {
    constructor() { this.attrs = {}; this._inner = ''; }
    setAttribute(n, v) { this.attrs[n] = v; }
    insertAdjacentHTML(w, m) { calls.adj = m; }
    get innerHTML() { return this._inner; }
    set innerHTML(v) { this._inner = v; }
  }
  const win = {
    location: loc,
    document: {},
    fetch: (i, o) => { calls.fetch.push([i, o]); return Promise.resolve(); },
    XMLHttpRequest: XHR,
    WebSocket: WS,
    EventSource: ES,
    open: (...a) => { calls.win.push(a); },
    navigator: { sendBeacon: (a, d) => { calls.beacon.push([a, d]); return true; } },
    history: { pushState: (s, t, a) => calls.push.push(a), replaceState: (s, t, a) => calls.push.push('r:' + a) },
    Element: El,
  };
  return { win, calls, El };
}

test('install: fetch/XHR/WebSocket/EventSource/open/beacon/history are redirected', async () => {
  const { win, calls } = fakeWindow();
  const api = install(win, '/m/b');
  assert.equal(win.LanternBase, api);
  await win.fetch('/api/list');
  assert.equal(calls.fetch[0][0], '/m/b/api/list');
  new win.XMLHttpRequest().open('GET', '/api/x');
  assert.deepEqual(calls.xhr, ['GET', '/m/b/api/x']);
  new win.WebSocket('ws://a.local:9999/ws', ['p']);
  assert.deepEqual(calls.ws[0], ['ws://a.local:9999/m/b/ws', ['p']]);
  new win.WebSocket('ws://a.local:9999/ws');
  assert.equal(calls.ws[1][1], undefined);
  new win.EventSource('/events');
  assert.equal(calls.es[0], '/m/b/events');
  win.open('/preview/x', '_blank');
  assert.equal(calls.win[0][0], '/m/b/preview/x');
  win.navigator.sendBeacon('/api/beacon', 'x');
  assert.equal(calls.beacon[0][0], '/m/b/api/beacon');
  win.history.pushState({}, '', '/docs');
  win.history.replaceState({}, '', '/docs/a');
  assert.deepEqual(calls.push, ['/m/b/docs', 'r:/m/b/docs/a']);
  assert.equal(win.WebSocket.OPEN, 1);
});

test('install: Request objects are rewritten, other fetch inputs pass through', async () => {
  const { win, calls } = fakeWindow();
  win.Request = class { constructor(url, init) { this.url = url; this.init = init; } };
  install(win, '/m/b');
  const req = { url: '/api/q' };
  await win.fetch(req);
  assert.equal(calls.fetch[0][0].url, '/m/b/api/q');
  const other = { url: 'https://other.example/x' };
  await win.fetch(other);
  assert.equal(calls.fetch[1][0], other);
});

test('install: element attributes and markup', () => {
  const { win, calls, El } = fakeWindow();
  install(win, '/m/b');
  const el = new El();
  el.setAttribute('src', '/api/thumb');
  el.setAttribute('title', '/not-a-url');
  assert.equal(el.attrs.src, '/m/b/api/thumb');
  assert.equal(el.attrs.title, '/not-a-url');
  el.innerHTML = '<img src="/api/t">';
  assert.equal(el.innerHTML, '<img src="/m/b/api/t">');
  el.insertAdjacentHTML('beforeend', '<a href="/x">x</a>');
  assert.equal(calls.adj, '<a href="/m/b/x">x</a>');
});

test('install without a base leaves the browser APIs alone', () => {
  const { win } = fakeWindow();
  const nativeFetch = win.fetch;
  const api = install(win, '');
  assert.equal(win.fetch, nativeFetch);
  assert.equal(api.url('/a'), '/a');
});

test('install twice does not wrap twice', async () => {
  const { win, calls } = fakeWindow();
  install(win, '/m/b');
  const once = win.fetch;
  install(win, '/m/b');
  assert.equal(win.fetch, once);
  await win.fetch('/api/x');
  assert.equal(calls.fetch[0][0], '/m/b/api/x');
});

test('REG-MACHINE-TAB-STATE: each machine keeps its own tab state, the hub its own', () => {
  const raw = Object.create({
    getItem(k) { return Object.hasOwn(raw, k) ? raw[k] : null; },
    setItem(k, v) { raw[k] = String(v); },
    removeItem(k) { delete raw[k]; },
  });
  raw.setItem('tabs', 'hub folders');
  const { win } = fakeWindow();
  win.sessionStorage = raw;
  install(win, '/m/b');
  const seen = win.sessionStorage;
  assert.equal(seen.getItem('tabs'), null);
  seen.setItem('tabs', 'b folders');
  seen.setItem('list:/a/', '1');
  assert.deepEqual(Object.keys(seen).sort(), ['list:/a/', 'tabs']);
  assert.equal(seen.length, 2);
  assert.equal(raw.getItem('tabs'), 'hub folders');
  seen.clear();
  assert.equal(seen.length, 0);
  assert.equal(raw.getItem('tabs'), 'hub folders');
});
