"""HTTP routes for the machine registry (``/api/machines*``).

Listing is a read operation (the dashboard shows it to paired-read devices
and never includes tokens).  Every mutation and the export are admin-only,
enforced by ``relay_access.required_scope`` (unknown/POST routes fail closed
to ``security-admin``).
"""
from __future__ import annotations

import http.client

from lantern.filesystem import BadRequest
from lantern.machines import health, outbound, proxy
from lantern.machines.pairing_client import PairingSessions, finish_pairing, start_pairing
from lantern.machines.registry import RegistryError
from lantern.relay_access import fingerprint as _fingerprint


class MachinesRoutes:
    def _machines(self):
        registry = getattr(self.app, "machines", None)
        if registry is None:
            raise BadRequest("machine registry is not available")
        return registry

    MAX_REWRITE_BODY = 8 * 1024 * 1024

    def proxy_machine(self, method: str) -> None:
        """Serve ``/m/<id>/...`` by relaying to a registered, paired machine."""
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
        if not machine["paired"] or not token:
            return self.send_json(409, {"error": "machine is not paired", "machine": machine_id})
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
        ctrl = getattr(self.app, "access", None)
        via = (ctrl.host_device_id if ctrl else "") or "lantern-proxy"
        headers = proxy.request_headers(
            self.headers, token=token, via=via,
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
                if len(data) > self.MAX_REWRITE_BODY:
                    return self.send_json(502, {"error": "page too large to proxy"})
                rewritten = proxy.rewrite_html(data, machine_id)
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
            if route == "/api/machines/add":
                return self.send_json(200, {"ok": True, "machine": registry.add(data.get("name"), data.get("url"))})
            if route == "/api/machines/update":
                return self.send_json(200, {"ok": True, "machine": registry.update(
                    str(data.get("id", "")), name=data.get("name"), url=data.get("url"))})
            if route == "/api/machines/remove":
                return self.send_json(200, {"ok": registry.remove(str(data.get("id", "")))})
            if route == "/api/machines/pair/start":
                started = start_pairing(registry, self._pair_sessions(), str(data.get("id", "")),
                                        str(data.get("code", "")),
                                        device_name=self.app.config.title or "Lantern machine")
                return self.send_json(200, dict(started, ok=True))
            if route == "/api/machines/pair/finish":
                return self.send_json(200, dict(finish_pairing(
                    registry, self._pair_sessions(), str(data.get("id", ""))), ok=True))
            if route == "/api/machines/import":
                return self.send_json(200, dict(registry.import_machines(data), ok=True))
        except RegistryError as exc:
            raise BadRequest(str(exc)) from exc
        self.send_json(404, {"error": "not found"})
