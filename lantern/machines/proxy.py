"""Pure rules for proxying a user's session to a registered machine.

URL space on the proxying machine A:  ``/m/<machine-id>/<path-on-B>``.

Nothing here does I/O, so every rule is unit-tested in isolation:

* what path is acceptable and which machine it names;
* which request headers may travel to B (never A's credentials);
* cookies: B's cookies are stored in the browser under ``m_<id>__<name>`` with
  ``Path=/m/<id>/`` so they cannot collide with A's own (same names!);
* redirects stay inside the proxied prefix and never leave to other hosts;
* B's HTML gets its root-relative URLs prefixed and the client shim injected.
"""
from __future__ import annotations

import re
import urllib.parse
import zlib
from typing import Dict, List, Optional, Tuple

PREFIX = "/m/"
SHIM_SRC = "/static/machine_base.js"
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")

# Request headers that may reach B.  Authorization/Cookie of the *user* never do.
_FORWARD_REQUEST = {
    "accept", "accept-language", "content-type", "content-length", "range",
    "if-none-match", "if-modified-since", "if-range", "cache-control", "user-agent",
    "x-requested-with",
}
# Response headers returned to the browser.
_FORWARD_RESPONSE = {
    "content-type", "content-encoding", "content-length", "content-disposition", "etag", "last-modified",
    "cache-control", "accept-ranges", "content-range", "expires", "vary", "x-content-type-options",
}
_HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailer",
        "transfer-encoding", "upgrade"}


class ProxyPathError(ValueError):
    pass


def parse_proxy_path(raw_path: str) -> Optional[Tuple[str, str]]:
    """``/m/b/api/list?x=1`` -> ("b", "/api/list?x=1"); None if not a proxy path.

    Raises ProxyPathError for proxy paths that must be refused.
    """
    if not raw_path.startswith(PREFIX):
        return None
    rest = raw_path[len(PREFIX):]
    machine_id, sep, tail = rest.partition("/")
    machine_id, _, query_only = machine_id.partition("?")
    if not _ID_RE.match(machine_id):
        raise ProxyPathError("bad machine id")
    if not sep:
        tail = "/" + (("?" + query_only) if query_only else "")
    else:
        tail = "/" + tail
    path_part = tail.split("?", 1)[0]
    if tail.startswith("//") or "\\" in tail or any(ord(c) < 32 or ord(c) == 127 for c in tail):
        raise ProxyPathError("bad path")
    segments = urllib.parse.unquote(path_part).split("/")
    if ".." in segments:
        raise ProxyPathError("parent traversal")
    return machine_id, tail


def cookie_prefix(machine_id: str) -> str:
    return f"m_{machine_id}__"


def request_headers(client_headers, *, token: str, via: str, cookies: str, gzip: bool) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for key in client_headers.keys():
        low = key.lower()
        if low in _FORWARD_REQUEST:
            out[key] = client_headers[key]
    out["Accept-Encoding"] = "gzip" if gzip else "identity"   # nothing else can be unpacked here
    if token:
        out["Authorization"] = "Bearer " + token
    if via:
        out["X-Lantern-Via"] = via
    if cookies:
        out["Cookie"] = cookies
    return out


def map_request_cookies(cookie_header: str, machine_id: str) -> str:
    """Only B's cookies (``m_<id>__name``), renamed back; A's own are dropped."""
    prefix = cookie_prefix(machine_id)
    kept: List[str] = []
    for part in (cookie_header or "").split(";"):
        name, eq, value = part.strip().partition("=")
        if eq and name.startswith(prefix) and len(name) > len(prefix):
            kept.append(f"{name[len(prefix):]}={value}")
    return "; ".join(kept)


def rewrite_set_cookie(value: str, machine_id: str) -> str:
    """Store B's cookie under a private name and path.  Domain is dropped."""
    parts = [p.strip() for p in value.split(";")]
    name, eq, val = parts[0].partition("=")
    if not eq or not name:
        return ""
    attrs = [f"{cookie_prefix(machine_id)}{name}={val}"]
    for attr in parts[1:]:
        low = attr.lower()
        if low.startswith(("path=", "domain=")):
            continue
        attrs.append(attr)
    attrs.append(f"Path={PREFIX}{machine_id}/")
    return "; ".join(attrs)


def rewrite_location(location: str, machine_id: str, upstream_origin: str) -> Optional[str]:
    """Keep redirects inside the proxy; refuse anything that would leave it."""
    loc = (location or "").strip()
    if not loc:
        return None
    base = f"{PREFIX}{machine_id}"
    if loc.startswith(upstream_origin + "/") or loc == upstream_origin:
        loc = loc[len(upstream_origin):] or "/"
    if loc.startswith("//") or re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", loc):
        return None                                   # scheme-relative or foreign absolute
    if loc.startswith("/"):
        return base + loc
    return loc                                         # relative to the current proxied path


def response_headers(upstream: Dict[str, str], *, machine_id: str, upstream_origin: str,
                     set_cookies: List[str]) -> List[Tuple[str, str]]:
    out: List[Tuple[str, str]] = []
    for key, value in upstream.items():
        low = key.lower()
        if low in _HOP or low in ("set-cookie", "location", "content-security-policy"):
            continue
        if low in _FORWARD_RESPONSE:
            out.append((key, value))
    lowered = {k.lower(): v for k, v in upstream.items()}
    if "location" in lowered:
        moved = rewrite_location(lowered["location"], machine_id, upstream_origin)
        if moved:
            out.append(("Location", moved))
    for cookie in set_cookies:
        rewritten = rewrite_set_cookie(cookie, machine_id)
        if rewritten:
            out.append(("Set-Cookie", rewritten))
    return out


def gunzip(body: bytes, limit: int) -> bytes:
    """Unpack at most ``limit`` + 1 bytes, so a tiny body cannot expand without bound."""
    return zlib.decompressobj(zlib.MAX_WBITS | 16).decompress(body, limit + 1)


_ATTR_RE = re.compile(rb'''(\s(?:src|href|action|poster|data-src)\s*=\s*)(["'])/(?!/)''', re.I)
# The dashboard and access module always belong to the machine the user is on.
_HUB_ASSET_RE = rb"""/static/((?:dashboard|gallery_workspace)\.(?:js|css))(?:\?[^"'\s>]*)?"""
_HEAD_RE = re.compile(rb"<head[^>]*>", re.I)


def rewrite_html(body: bytes, machine_id: str) -> bytes:
    """Prefix root-relative URLs in markup and inject the runtime shim first.

    The shim (``/static/machine_base.js`` on *this* machine) patches fetch,
    XHR, WebSocket and EventSource for URLs created at run time.
    """
    prefix = f"{PREFIX}{machine_id}".encode()
    body = _ATTR_RE.sub(lambda m: m.group(1) + m.group(2) + prefix + b"/", body)
    body = re.sub(prefix + _HUB_ASSET_RE, rb"/static/\1", body)
    inject = (b'<script>window.__LANTERN_PROXY_BASE="' + prefix + b'";</script>'
              b'<script src="' + SHIM_SRC.encode() + b'"></script>')
    match = _HEAD_RE.search(body)
    if match:
        return body[:match.end()] + inject + body[match.end():]
    return inject + body
