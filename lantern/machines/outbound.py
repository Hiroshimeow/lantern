"""The one place this machine opens connections to other machines.

Health probes, outbound pairing and the proxy all go through here so the
safety rules exist exactly once: connect only to an address that passed the
registry's address policy at resolution time, never follow redirects, cap the
response, and bound every call with a timeout.
"""
from __future__ import annotations

import http.client
import socket
import ssl
import urllib.parse
from dataclasses import dataclass
from typing import Dict, Optional

from lantern.machines.registry import RegistryError, check_host_allowed

MAX_BODY = 64 * 1024


class CheckedConnection(http.client.HTTPConnection):
    """HTTP(S) connection that dials a validated address (no re-resolve)."""

    def __init__(self, host: str, port: int, *, timeout: float, allow_loopback: bool, tls: bool) -> None:
        super().__init__(host, port, timeout=timeout)
        self._allow_loopback = allow_loopback
        self._tls = tls

    def connect(self) -> None:
        infos = socket.getaddrinfo(self.host, self.port, type=socket.SOCK_STREAM)
        last: Optional[Exception] = None
        for family, kind, proto, _canon, sockaddr in infos:
            try:
                check_host_allowed(sockaddr[0], allow_loopback=self._allow_loopback)
            except RegistryError as exc:
                last = exc
                continue
            sock = socket.socket(family, kind, proto)
            sock.settimeout(self.timeout)
            try:
                sock.connect(sockaddr)
            except OSError as exc:
                sock.close()
                last = exc
                continue
            if self._tls:
                sock = ssl.create_default_context().wrap_socket(sock, server_hostname=self.host)
            self.sock = sock
            return
        raise OSError(f"no permitted address for {self.host}: {last}")


@dataclass
class Reply:
    status: int
    headers: Dict[str, str]
    body: bytes
    truncated: bool = False


def request(url: str, method: str = "GET", path: str = "/", *, headers: Optional[Dict[str, str]] = None,
            body: Optional[bytes] = None, timeout: float = 2.0, allow_loopback: bool = False,
            max_body: int = MAX_BODY) -> Reply:
    """One bounded request to ``url`` (a registry origin).  Raises OSError/HTTPException."""
    parts = urllib.parse.urlsplit(url)
    tls = parts.scheme == "https"
    port = parts.port or (443 if tls else 80)
    conn = CheckedConnection(parts.hostname or "", port, timeout=timeout,
                             allow_loopback=allow_loopback, tls=tls)
    try:
        conn.request(method, path, body=body, headers=dict(headers or {}))
        response = conn.getresponse()
        data = response.read(max_body + 1)
        truncated = len(data) > max_body
        return Reply(response.status, {k.lower(): v for k, v in response.getheaders()},
                     data[:max_body], truncated)
    finally:
        conn.close()


@dataclass
class Stream:
    """An open upstream response the caller reads incrementally, then closes."""
    conn: CheckedConnection
    response: http.client.HTTPResponse

    @property
    def status(self) -> int:
        return self.response.status

    def headers(self) -> Dict[str, str]:
        return {k: v for k, v in self.response.getheaders() if k.lower() != "set-cookie"}

    def set_cookies(self) -> list:
        return self.response.msg.get_all("Set-Cookie") or []

    def read(self, n: int) -> bytes:
        return self.response.read(n)

    def close(self) -> None:
        try:
            self.conn.close()
        except Exception:
            pass


def open_stream(url: str, method: str, path: str, *, headers: Dict[str, str],
                body_length: int = 0, body_reader=None, connect_timeout: float = 5.0,
                read_timeout: float = 60.0, allow_loopback: bool = False) -> Stream:
    """Send a request, streaming its body from ``body_reader(n)``; return the open response.

    ``body_reader`` is called with a max size and returns bytes (b"" at the end).
    Exactly ``body_length`` bytes are sent so the upstream framing is fixed and
    a client cannot smuggle a second request through the body.
    """
    parts = urllib.parse.urlsplit(url)
    tls = parts.scheme == "https"
    port = parts.port or (443 if tls else 80)
    conn = CheckedConnection(parts.hostname or "", port, timeout=connect_timeout,
                             allow_loopback=allow_loopback, tls=tls)
    try:
        conn.putrequest(method, path, skip_accept_encoding=True)
        for key, value in headers.items():
            if key.lower() not in ("content-length", "host"):
                conn.putheader(key, value)
        if method in ("POST", "PUT", "PATCH"):
            conn.putheader("Content-Length", str(max(0, int(body_length))))
        conn.endheaders()
        if conn.sock is not None:
            conn.sock.settimeout(read_timeout)
        remaining = max(0, int(body_length))
        while remaining > 0 and body_reader is not None:
            chunk = body_reader(min(65536, remaining))
            if not chunk:
                raise OSError("client body ended early")
            conn.send(chunk)
            remaining -= len(chunk)
        return Stream(conn, conn.getresponse())
    except BaseException:
        conn.close()
        raise
