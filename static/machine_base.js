/* Lantern machine base-path shim (P2/M7).
 *
 * When a page is served through another Lantern at /m/<id>/..., every
 * root-relative URL the page builds at run time ("/api/list", "/ws", ...) would
 * hit the *outer* machine instead of the paired one. The proxy injects
 * window.__LANTERN_PROXY_BASE = "/m/<id>" before this file; here the browser
 * APIs that take URLs are patched so those requests keep going through the
 * proxy. With no base set this file does nothing except expose the helpers.
 *
 * Pure rules live in makeBase() so they can be unit-tested without a browser.
 */
(function (root) {
  'use strict';

  function makeBase(base, loc) {
    base = String(base || '').replace(/\/+$/, '');
    const origin = loc && loc.origin ? loc.origin : '';
    const host = loc && loc.host ? loc.host : '';

    function inside(path) {
      return path === base || path.startsWith(base + '/') || path.startsWith(base + '?') || path.startsWith(base + '#');
    }

    // The machine list and other machines' pages belong to the outer machine.
    function ofHub(path) { return /^\/(?:api\/machines(?:[/?#]|$)|m\/)/.test(path); }

    function prefixPath(path) {
      if (!base || !path.startsWith('/') || path.startsWith('//') || inside(path) || ofHub(path)) return path;
      return base + path;
    }

    // Any URL string -> the URL the page should really request.
    function url(value) {
      if (!base || typeof value !== 'string') return value;
      if (value.startsWith('/')) return prefixPath(value);
      const m = /^(https?|wss?):\/\/([^/?#]*)(.*)$/i.exec(value);
      if (!m) return value;
      const scheme = m[1].toLowerCase();
      const sameHost = m[2] === host;
      if (!sameHost) return value;
      const rest = m[3] || '/';
      return scheme + '://' + m[2] + prefixPath(rest.startsWith('/') ? rest : '/' + rest);
    }

    // location.pathname as the app sees it (without the proxy prefix).
    function path(pathname) {
      const p = String(pathname == null ? '/' : pathname);
      if (!base) return p;
      if (p === base) return '/';
      if (p.startsWith(base + '/')) return p.slice(base.length);
      return p;
    }

    // Markup built at run time: same rule the proxy applies to served HTML.
    const ATTR = /(\s(?:src|href|action|poster|data-src)\s*=\s*)(["'])\/(?!\/)/gi;
    function html(markup) {
      if (!base || typeof markup !== 'string') return markup;
      return markup.replace(ATTR, function (all, head, quote, offset, whole) {
        const rest = whole.slice(offset + all.length - 1);
        return inside(rest) || ofHub(rest) ? all : head + quote + base + '/';
      });
    }

    // The page's own path as the app sees it (proxy prefix removed).
    function pathname() { return path(loc && loc.pathname); }

    return { base: base, origin: origin, url: url, path: path, pathname: pathname, html: html, inside: inside };
  }

  function install(win, baseValue) {
    if (win.LanternBase && win.__lanternBaseInstalled) return win.LanternBase; // proxy + page both include us
    const api = makeBase(baseValue, win.location);
    win.__lanternBaseInstalled = true;
    win.LanternBase = api;
    if (!api.base) return api;

    const u = api.url;

    // All machines share one origin: a tab's folders, tabs and cached lists stay with their machine.
    try {
      const native = win.sessionStorage;
      const prefix = api.base + '|';
      const names = function () {
        return Object.keys(native).filter(function (k) { return k.startsWith(prefix); }).map(function (k) { return k.slice(prefix.length); });
      };
      const store = {
        getItem: function (k) { return native.getItem(prefix + k); },
        setItem: function (k, v) { native.setItem(prefix + k, v); },
        removeItem: function (k) { native.removeItem(prefix + k); },
        key: function (i) { const k = names()[i]; return k === undefined ? null : k; },
        clear: function () { names().forEach(store.removeItem); },
        get length() { return names().length; },
      };
      if (native) Object.defineProperty(win, 'sessionStorage', { configurable: true, value: new Proxy(store, {
        ownKeys: names,
        getOwnPropertyDescriptor: function (target, k) {
          const value = store.getItem(k);
          return value === null ? undefined : { configurable: true, enumerable: true, writable: true, value: value };
        },
      }) });
    } catch (_) { /* storage blocked */ }

    if (typeof win.fetch === 'function') {
      const nativeFetch = win.fetch.bind(win);
      win.fetch = function (input, init) {
        if (typeof input === 'string') return nativeFetch(u(input), init);
        if (input && typeof input.url === 'string' && typeof win.Request === 'function') {
          const next = u(input.url);
          if (next !== input.url) return nativeFetch(new win.Request(next, input), init);
        }
        return nativeFetch(input, init);
      };
    }

    if (win.XMLHttpRequest) {
      const open = win.XMLHttpRequest.prototype.open;
      win.XMLHttpRequest.prototype.open = function (method, address) {
        const args = Array.prototype.slice.call(arguments);
        if (typeof address === 'string') args[1] = u(address);
        else if (address && typeof address.href === 'string') args[1] = u(address.href);
        return open.apply(this, args);
      };
    }

    if (typeof win.WebSocket === 'function') {
      const Native = win.WebSocket;
      const Patched = function (address, protocols) {
        const next = typeof address === 'string' ? u(address) : (address && address.href ? u(address.href) : address);
        return protocols === undefined ? new Native(next) : new Native(next, protocols);
      };
      Patched.prototype = Native.prototype;
      ['CONNECTING', 'OPEN', 'CLOSING', 'CLOSED'].forEach(function (k) { Patched[k] = Native[k]; });
      win.WebSocket = Patched;
    }

    if (typeof win.EventSource === 'function') {
      const NativeES = win.EventSource;
      const PatchedES = function (address, options) { return new NativeES(u(String(address)), options); };
      PatchedES.prototype = NativeES.prototype;
      win.EventSource = PatchedES;
    }

    if (typeof win.open === 'function') {
      const nativeOpen = win.open.bind(win);
      win.open = function (address) {
        const args = Array.prototype.slice.call(arguments);
        if (typeof address === 'string') args[0] = u(address);
        return nativeOpen.apply(win, args);
      };
    }

    if (win.navigator && typeof win.navigator.sendBeacon === 'function') {
      const beacon = win.navigator.sendBeacon.bind(win.navigator);
      win.navigator.sendBeacon = function (address, data) { return beacon(u(String(address)), data); };
    }

    if (win.history) {
      ['pushState', 'replaceState'].forEach(function (name) {
        const native = win.history[name];
        if (typeof native !== 'function') return;
        win.history[name] = function (state, title, address) {
          return native.call(win.history, state, title, typeof address === 'string' ? u(address) : address);
        };
      });
    }

    // Attributes/properties set from script on elements.
    const Element = win.Element;
    if (Element && Element.prototype) {
      const setAttribute = Element.prototype.setAttribute;
      const URL_ATTRS = { src: 1, href: 1, action: 1, poster: 1, 'data-src': 1 };
      Element.prototype.setAttribute = function (name, value) {
        if (typeof value === 'string' && URL_ATTRS[String(name).toLowerCase()]) value = u(value);
        return setAttribute.call(this, name, value);
      };
      const insert = Element.prototype.insertAdjacentHTML;
      if (typeof insert === 'function') {
        Element.prototype.insertAdjacentHTML = function (where, markup) {
          return insert.call(this, where, api.html(markup));
        };
      }
      ['innerHTML', 'outerHTML'].forEach(function (prop) {
        const desc = Object.getOwnPropertyDescriptor(Element.prototype, prop);
        if (!desc || !desc.set) return;
        Object.defineProperty(Element.prototype, prop, {
          configurable: true,
          enumerable: desc.enumerable,
          get: desc.get,
          set: function (markup) { desc.set.call(this, api.html(markup)); },
        });
      });
    }
    [['HTMLImageElement', 'src'], ['HTMLScriptElement', 'src'], ['HTMLSourceElement', 'src'],
     ['HTMLMediaElement', 'src'], ['HTMLIFrameElement', 'src'], ['HTMLEmbedElement', 'src'],
     ['HTMLLinkElement', 'href'], ['HTMLAnchorElement', 'href'], ['HTMLFormElement', 'action'],
     ['HTMLVideoElement', 'poster']].forEach(function (pair) {
      const proto = win[pair[0]] && win[pair[0]].prototype;
      const desc = proto && Object.getOwnPropertyDescriptor(proto, pair[1]);
      if (!desc || !desc.set) return;
      Object.defineProperty(proto, pair[1], {
        configurable: true,
        enumerable: desc.enumerable,
        get: desc.get,
        set: function (value) { desc.set.call(this, typeof value === 'string' ? u(value) : value); },
      });
    });
    return api;
  }

  const exported = { makeBase: makeBase, install: install };
  if (typeof module === 'object' && module.exports) module.exports = exported;
  if (root && root.document) install(root, root.__LANTERN_PROXY_BASE);
}(typeof window !== 'undefined' ? window : undefined));
