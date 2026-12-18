"""HTTP routes for the machine registry (``/api/machines*``).

Listing is a read operation (the dashboard shows it to paired-read devices
and never includes tokens).  Every mutation and the export are admin-only,
enforced by ``relay_access.required_scope`` (unknown/POST routes fail closed
to ``security-admin``).
"""
from __future__ import annotations

from lantern.filesystem import BadRequest
from lantern.machines.registry import RegistryError


class MachinesRoutes:
    def _machines(self):
        registry = getattr(self.app, "machines", None)
        if registry is None:
            raise BadRequest("machine registry is not available")
        return registry

    def api_machines_get(self, path: str) -> None:
        registry = self._machines()
        if path == "/api/machines":
            return self.send_json(200, {"machines": registry.list()})
        if path == "/api/machines/export":
            return self.send_json(200, registry.export())
        self.send_json(404, {"error": "not found"})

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
            if route == "/api/machines/import":
                return self.send_json(200, dict(registry.import_machines(data), ok=True))
        except RegistryError as exc:
            raise BadRequest(str(exc)) from exc
        self.send_json(404, {"error": "not found"})
