"""HTTP routes for the machine registry (``/api/machines*``).

Listing is a read operation (the dashboard shows it to paired-read devices
and never includes tokens).  Every mutation and the export are admin-only,
enforced by ``relay_access.required_scope`` (unknown/POST routes fail closed
to ``security-admin``).
"""
from __future__ import annotations

import gzip
import http.client
import zlib

from lantern.filesystem import BadRequest
from lantern.machines import health, outbound, proxy
from lantern.machines.pairing_client import PairingSessions, connect, finish_connect
from lantern.machines.registry import RegistryError
from lantern.relay_access import ROLE_ADMIN, fingerprint as _fingerprint


class MachinesRoutes:
    def _machines(self):
        registry = getattr(self.app, "machines", None)
        if registry is None:
            raise BadRequest("machine registry is not available")
        return registry

    MAX_REWRITE_BODY = 8 * 1024 * 1024

    def proxy_machine(self, method: str) -> None:
        """Serve ``/m/<id>/...`` by relaying to a registered machine."""
        try:
            parsed = proxy.parse_proxy_path(self.path)
        except proxy.ProxyPathError as exc:
            return self.send_json(400, {"error": str(exc)})
        if parsed is None:
            return self.send_json(404, {"error": "not found"})
        machine_id, upstream_path = parsed
        registry = getattr(self.app, "machines", None)
        machine = registry.get(machine_id) if registry else None
        if machine is None:
            return self.send_json(404, {"error": "unknown machine"})
        token = registry.token_for(machine_id)
        ctrl = getattr(self.app, "access", None)
        # An admin here (localhost/Tailscale) could open the target directly,
        # so the target applies its own rule to this machine's address.  Anyone
        # else is announced as relayed, which the target never treats as admin.
        admin = ctrl is None or self._access_decision.role == ROLE_ADMIN
        via = "" if admin else ctrl.host_device_id or "lantern-proxy"
        if not token and not admin:
            return self.send_json(409, {"error": "machine is not paired", "machine": machine_id})
        if method == "GET" and "websocket" in (self.headers.get("Upgrade") or "").lower():
            return self._proxy_websocket(machine, token, via, upstream_path)
        length = 0
        if method == "POST":
            if self.headers.get("Transfer-Encoding"):
                return self.send_json(411, {"error": "Content-Length required"})
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                return self.send_json(400, {"error": "bad Content-Length"})
            if length < 0:
                return self.send_json(400, {"error": "bad Content-Length"})
        headers = proxy.request_headers(
            self.headers, token=token, via=via, gzip=self._accepts_gzip(),
            cookies=proxy.map_request_cookies(self.headers.get("Cookie", ""), machine_id))
        try:
            stream = outbound.open_stream(
                machine["url"], "GET" if method == "HEAD" else method, upstream_path,
                headers=headers, body_length=length, body_reader=self.rfile.read,
                allow_loopback=registry.allow_loopback)
        except (OSError, http.client.HTTPException) as exc:
            return self.send_json(502, {"error": "machine unreachable", "detail": type(exc).__name__})
        try:
            upstream_headers = stream.headers()
            lowered = {k.lower(): v for k, v in upstream_headers.items()}
            is_html = lowered.get("content-type", "").lower().startswith("text/html")
            out = proxy.response_headers(upstream_headers, machine_id=machine_id,
                                         upstream_origin=machine["url"], set_cookies=stream.set_cookies())
            rewritten = None
            if is_html and method != "HEAD" and stream.status == 200:
                data = stream.read(self.MAX_REWRITE_BODY + 1)
                packed = lowered.get("content-encoding", "").lower() == "gzip"
                if packed:
                    try:
                        data = proxy.gunzip(data, self.MAX_REWRITE_BODY)
                    except zlib.error:
                        return self.send_json(502, {"error": "machine sent a damaged page"})
                if len(data) > self.MAX_REWRITE_BODY:
                    return self.send_json(502, {"error": "page too large to proxy"})
                rewritten = proxy.rewrite_html(data, machine_id)
                if packed:
                    rewritten = gzip.compress(rewritten, compresslevel=3)
                out = [(k, v) for k, v in out if k.lower() != "content-length"]
                out.append(("Content-Length", str(len(rewritten))))
            self.send_response(stream.status)
            for key, value in out:
                self.send_header(key, value)
            for cookie in getattr(self, "_pending_cookies", []):
                self.send_header("Set-Cookie", cookie)
            self._pending_cookies = []
            self.send_header("X-Lantern-Proxied-Machine", machine_id)
            if "content-length" not in {k.lower() for k, _ in out}:
                self.close_connection = True
            self.end_headers()
            if method == "HEAD":
                return
            if rewritten is not None:
                self.wfile.write(rewritten)
                return
            while True:
                chunk = stream.read(65536)
                if not chunk:
                    break
                self.wfile.write(chunk)
        finally:
            stream.close()

    def _proxy_websocket(self, machine, token: str, via: str, upstream_path: str) -> None:
        """Tunnel a browser WebSocket to the target.  Frames are opaque to us.

        The handshake is rebuilt (never copied) so the user's credentials and
        Origin do not reach the target; the target sees its own origin plus
        this machine's token and, for a relayed user, ``X-Lantern-Via``.  After ``101`` the two
        sockets are joined byte for byte.
        """
        import select
        import socket
        import urllib.parse

        registry = self.app.machines
        key = self.headers.get("Sec-WebSocket-Key") or ""
        if not key or (self.headers.get("Sec-WebSocket-Version") or "") != "13":
            return self.send_json(400, {"error": "bad WebSocket handshake"})
        parts = urllib.parse.urlsplit(machine["url"])
        tls = parts.scheme == "https"
        conn = outbound.CheckedConnection(parts.hostname or "", parts.port or (443 if tls else 80),
                                          timeout=5.0, allow_loopback=registry.allow_loopback, tls=tls)
        try:
            conn.connect()
        except OSError as exc:
            return self.send_json(502, {"error": "machine unreachable", "detail": type(exc).__name__})
        upstream = conn.sock
        lines = [f"GET {upstream_path} HTTP/1.1", f"Host: {parts.netloc}", "Upgrade: websocket",
                 "Connection: Upgrade", f"Sec-WebSocket-Key: {key}", "Sec-WebSocket-Version: 13",
                 f"Origin: {machine['url']}"]
        if token:
            lines.append(f"Authorization: Bearer {token}")
        if via:
            lines.append(f"X-Lantern-Via: {via}")
        protocol = self.headers.get("Sec-WebSocket-Protocol")
        if protocol:
            lines.append(f"Sec-WebSocket-Protocol: {protocol}")
        cookies = proxy.map_request_cookies(self.headers.get("Cookie", ""), machine["id"])
        if cookies:
            lines.append(f"Cookie: {cookies}")
        try:
            upstream.sendall(("\r\n".join(lines) + "\r\n\r\n").encode("latin-1"))
            buffer = b""
            while b"\r\n\r\n" not in buffer and len(buffer) < 16384:
                piece = upstream.recv(4096)
                if not piece:
                    break
                buffer += piece
        except OSError:
            conn.close()
            return self.send_json(502, {"error": "machine unreachable"})
        head, _, early = buffer.partition(b"\r\n\r\n")
        status_line = head.split(b"\r\n", 1)[0].decode("latin-1")
        if " 101 " not in status_line + " ":
            conn.close()
            code = 502
            if status_line.split(" ")[1:2] in (["401"], ["403"]):
                code = int(status_line.split(" ")[1])
            return self.send_json(code, {"error": "machine refused the WebSocket", "status": status_line})
        keep = ("upgrade", "connection", "sec-websocket-accept", "sec-websocket-protocol")
        out = [status_line]
        for raw in head.split(b"\r\n")[1:]:
            name, _, value = raw.decode("latin-1").partition(":")
            if name.strip().lower() in keep:
                out.append(f"{name.strip()}: {value.strip()}")
        client = self.connection
        client.sendall(("\r\n".join(out) + "\r\n\r\n").encode("latin-1") + early)
        self.close_connection = True
        upstream.settimeout(None)
        client.settimeout(None)
        try:
            while True:
                ready, _, _ = select.select([client, upstream], [], [], 120)
                if not ready:
                    continue            # idle: the app's own ping/pong keeps it alive
                for sock in ready:
                    data = sock.recv(65536)
                    if not data:
                        return
                    (upstream if sock is client else client).sendall(data)
        except OSError:
            return
        finally:
            conn.close()

    def api_health(self) -> None:
        """This machine's snapshot.  Built on request, never on a timer."""
        ctrl = getattr(self.app, "access", None)
        device_id = ctrl.host_device_id if ctrl else ""
        name = (ctrl.config.device_name if ctrl else "") or self.app.config.title
        snap = health.local_health(name=name, device_id=device_id,
                                   fingerprint=_fingerprint(device_id), root=self.app.config.root)
        self.send_bytes(200, self.app.files.json_dumps(snap).encode("utf-8"),
                        "application/json; charset=utf-8", {"Cache-Control": "no-store"})

    def api_machines_get(self, path: str) -> None:
        registry = self._machines()
        if path == "/api/machines/health":
            ids = set(filter(None, (self._query_param("ids") or "").split(",")))
            machines = [m for m in registry.list() if not ids or m["id"] in ids]
            results = health.probe_all(machines, registry.token_for)
            return self.send_json(200, {"checkedAt": results[0]["checkedAt"] if results else None,
                                        "machines": results})
        if path == "/api/machines/self":
            return self.api_health()      # this machine, even from a page of another one
        if path == "/api/machines":
            return self.send_json(200, {"machines": registry.list()})
        if path == "/api/machines/export":
            return self.send_json(200, registry.export())
        self.send_json(404, {"error": "not found"})

    def _pair_sessions(self) -> PairingSessions:
        sessions = getattr(self.app, "machine_pairings", None)
        if sessions is None:
            sessions = self.app.machine_pairings = PairingSessions()
        return sessions

    def _query_param(self, name: str) -> str:
        import urllib.parse
        query = urllib.parse.urlsplit(self.path).query
        return urllib.parse.parse_qs(query).get(name, [""])[0]

    def api_machines_post(self, route: str) -> None:
        registry = self._machines()
        data = self.read_json()
        try:
            if route == "/api/machines/connect":
                ctrl = getattr(self.app, "access", None)
                return self.send_json(200, dict(connect(
                    registry, self._pair_sessions(), data.get("url"), data.get("name"), data.get("code"),
                    own_device_id=ctrl.host_device_id if ctrl else "",
                    device_name=(ctrl.config.device_name if ctrl else "") or self.app.config.title), ok=True))
            if route == "/api/machines/connect/finish":
                return self.send_json(200, dict(finish_connect(
                    registry, self._pair_sessions(), str(data.get("pairing_id", ""))), ok=True))
            if route == "/api/machines/update":
                return self.send_json(200, {"ok": True, "machine": registry.update(
                    str(data.get("id", "")), name=data.get("name"), url=data.get("url"), route=data.get("route"))})
            if route == "/api/machines/remove":
                return self.send_json(200, {"ok": registry.remove(str(data.get("id", "")))})
            if route == "/api/machines/import":
                return self.send_json(200, dict(registry.import_machines(data), ok=True))
        except RegistryError as exc:
            raise BadRequest(str(exc)) from exc
        self.send_json(404, {"error": "not found"})
