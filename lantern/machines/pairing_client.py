"""This machine pairing *to* another machine (outbound), using its normal pair flow.

The other machine already implements the protocol: an admin there issues a
short-lived code, a client presents it (``pair/request``), the admin approves,
and the client claims the device token exactly once (``pair/status``).  This
module is that client.  The resulting token is stored in the registry and is
only ever used server-side; browsers never see it.

Identity is read first and its fingerprint shown to the user so they can see
*which* machine they are pairing with; later requests re-check it.
"""
from __future__ import annotations

import json
import threading
import time
from typing import Any, Dict, Optional

from lantern.machines import outbound
from lantern.machines.registry import MachineRegistry, RegistryError

PENDING_TTL = 10 * 60
_JSON = {"Content-Type": "application/json", "Accept": "application/json",
         "User-Agent": "Lantern-machine-pair"}


class PairingError(RegistryError):
    pass


def _json_call(url: str, method: str, path: str, payload: Optional[dict], *, allow_loopback: bool) -> Dict[str, Any]:
    body = None if payload is None else json.dumps(payload).encode("utf-8")
    try:
        reply = outbound.request(url, method, path, headers=_JSON, body=body, timeout=4.0,
                                 allow_loopback=allow_loopback)
    except OSError as exc:
        raise PairingError(f"machine unreachable ({type(exc).__name__})") from exc
    try:
        data = json.loads(reply.body.decode("utf-8")) if reply.body else {}
    except ValueError as exc:
        raise PairingError("machine did not answer like Lantern") from exc
    if not isinstance(data, dict):
        raise PairingError("machine did not answer like Lantern")
    if reply.status != 200:
        raise PairingError(str(data.get("error") or f"http {reply.status}"))
    return data


def fetch_identity(url: str, *, allow_loopback: bool = False) -> Dict[str, Any]:
    data = _json_call(url, "GET", "/api/identity", None, allow_loopback=allow_loopback)
    if not data.get("device_id") or not data.get("fingerprint"):
        raise PairingError("machine did not identify itself")
    return {"device_id": str(data["device_id"]), "fingerprint": str(data["fingerprint"]),
            "name": str(data.get("name") or data.get("title") or "")}


class PairingSessions:
    """In-memory pending pairings, keyed by registry machine id."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._items: Dict[str, Dict[str, Any]] = {}

    def put(self, machine_id: str, record: Dict[str, Any]) -> None:
        with self._lock:
            self._items[machine_id] = dict(record, expires=time.monotonic() + PENDING_TTL)

    def get(self, machine_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            item = self._items.get(machine_id)
            if item and item["expires"] < time.monotonic():
                del self._items[machine_id]
                return None
            return dict(item) if item else None

    def drop(self, machine_id: str) -> None:
        with self._lock:
            self._items.pop(machine_id, None)


def start_pairing(registry: MachineRegistry, sessions: PairingSessions, machine_id: str, code: str,
                  *, device_name: str = "Lantern machine") -> Dict[str, Any]:
    machine = registry.get(machine_id)
    if machine is None:
        raise PairingError("unknown machine")
    if not str(code or "").strip():
        raise PairingError("pairing code is empty")
    loop = registry.allow_loopback
    identity = fetch_identity(machine["url"], allow_loopback=loop)
    data = _json_call(machine["url"], "POST", "/api/access/pair/request",
                      {"code": str(code), "device_name": str(device_name)[:80]}, allow_loopback=loop)
    pending_id = str(data.get("pending_id") or "")
    if not pending_id:
        raise PairingError("machine did not start pairing")
    sessions.put(machine_id, {"pending_id": pending_id, "identity": identity})
    return {"status": "pending", "fingerprint": identity["fingerprint"], "remote_name": identity["name"]}


def finish_pairing(registry: MachineRegistry, sessions: PairingSessions, machine_id: str) -> Dict[str, Any]:
    """Poll once.  ``paired`` when the remote admin approved; otherwise its status."""
    item = sessions.get(machine_id)
    if item is None:
        raise PairingError("no pairing in progress (start again)")
    data = _json_call(registry.get(machine_id)["url"], "POST", "/api/access/pair/status",
                      {"pending_id": item["pending_id"]}, allow_loopback=registry.allow_loopback)
    status = str(data.get("status") or "unknown")
    token = str(data.get("device_token") or "")
    if status == "approved" and token:
        identity = item["identity"]
        registry.mark_paired(machine_id, token=token, fingerprint=identity["fingerprint"],
                             device_id=identity["device_id"])
        sessions.drop(machine_id)
        return {"status": "paired", "fingerprint": identity["fingerprint"]}
    if status in ("rejected", "unknown", "claimed", "expired"):
        sessions.drop(machine_id)
    return {"status": status}
