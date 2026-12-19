"""The one place this machine opens connections to other machines.

Health probes, outbound pairing and the proxy all go through here so the
safety rules exist exactly once: connect only to an address that passed the
registry's address policy at resolution time, never follow redirects, cap the
response, and bound every call with a timeout.
"""
from __future__ import annotations

import http.client
import select
import socket
import ssl
import threading
import time
import urllib.parse
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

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
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            if self._tls:
                sock = ssl.create_default_context().wrap_socket(sock, server_hostname=self.host)
            self.sock = sock
            return
        raise OSError(f"no permitted address for {self.host}: {last}")


class SpareConnections:
    """Connections opened ahead of use, so a request skips the handshake round trips.

    Lantern closes the connection after each response, so a spare serves one
    request and a new one is opened behind it.  Every spare went through the
    address policy in ``CheckedConnection.connect`` and lives at most MAX_AGE.
    """
    SPARES = 6          # a browser loads six resources at a time
    MAX_AGE = 20.0

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._idle: Dict[tuple, List[Tuple[float, CheckedConnection]]] = {}
        self._opening: Dict[tuple, int] = {}
        self._reaping = False

    def take(self, key: tuple, make) -> Optional[CheckedConnection]:
        """A live spare or None; either way spares are topped up in the background."""
        found = None
        while found is None:
            with self._lock:
                entry = self._idle[key].pop() if self._idle.get(key) else None
            if entry is None:
                break
            if time.monotonic() - entry[0] < self.MAX_AGE and self._alive(entry[1]):
                found = entry[1]
            else:
                entry[1].close()
        with self._lock:
            opening = self._opening.get(key, 0)
            missing = max(0, self.SPARES - len(self._idle.get(key, ())) - opening)
            self._opening[key] = opening + missing
        for _ in range(missing):
            threading.Thread(target=self._open, args=(key, make), name="machine-spare", daemon=True).start()
        return found

    @staticmethod
    def _alive(conn: CheckedConnection) -> bool:
        try:        # an idle connection with something to read was closed by the peer
            return not select.select([conn.sock], [], [], 0)[0]
        except (OSError, ValueError):
            return False

    def _open(self, key: tuple, make) -> None:
        conn = make()
        try:
            conn.connect()
        except OSError:
            conn = None
        with self._lock:
            self._opening[key] -= 1
            if not self._opening[key]:
                del self._opening[key]
            if conn is None:
                return
            self._idle.setdefault(key, []).append((time.monotonic(), conn))
            start, self._reaping = not self._reaping, True
        if start:
            threading.Thread(target=self._reap, name="machine-spare-reaper", daemon=True).start()

    def _reap(self) -> None:
        done = False
        while not done:
            time.sleep(self.MAX_AGE / 4)
            with self._lock:
                limit = time.monotonic() - self.MAX_AGE
                old = [conn for entries in self._idle.values() for born, conn in entries if born < limit]
                self._idle = {key: kept for key, entries in self._idle.items()
                              if (kept := [entry for entry in entries if entry[0] >= limit])}
                done = not self._idle
                self._reaping = not done
            for conn in old:
                conn.close()


_spares = SpareConnections()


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

    def make() -> CheckedConnection:
        return CheckedConnection(parts.hostname or "", port, timeout=connect_timeout,
                                 allow_loopback=allow_loopback, tls=tls)

    def send(conn: CheckedConnection) -> Stream:
        return _send(conn, method, path, headers, body_length, body_reader, read_timeout)

    # Only a read may be repeated, so only a read may use a spare that could
    # have died silently while it was idle.
    if method == "GET":
        spare = _spares.take((parts.scheme, parts.hostname, port, allow_loopback), make)
        if spare is not None:
            try:
                return send(spare)
            except TimeoutError:
                raise
            except (OSError, http.client.HTTPException):
                pass
    return send(make())


def _send(conn: CheckedConnection, method: str, path: str, headers: Dict[str, str],
          body_length: int, body_reader, read_timeout: float) -> Stream:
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
