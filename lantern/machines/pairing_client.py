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
import secrets
import threading
import time
from typing import Any, Dict, Optional

from lantern.machines import outbound
from lantern.machines.registry import MachineRegistry, RegistryError, normalize_url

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
            "name": str(data.get("name") or data.get("title") or ""), "role": str(data.get("role") or "")}


class PairingSessions:
    """In-memory pending pairings, keyed by a random pairing id."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._items: Dict[str, Dict[str, Any]] = {}

    def put(self, pairing_id: str, record: Dict[str, Any]) -> None:
        with self._lock:
            self._items[pairing_id] = dict(record, expires=time.monotonic() + PENDING_TTL)

    def get(self, pairing_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            item = self._items.get(pairing_id)
            if item and item["expires"] < time.monotonic():
                del self._items[pairing_id]
                return None
            return dict(item) if item else None

    def drop(self, pairing_id: str) -> None:
        with self._lock:
            self._items.pop(pairing_id, None)


def connect(registry: MachineRegistry, sessions: PairingSessions, url: Any, name: Any = "", code: Any = "",
            *, own_device_id: str = "", device_name: str = "Lantern machine") -> Dict[str, Any]:
    """Decide whether ``url`` may be added.  Nothing is saved unless it may.

    The other machine makes the decision: it answers ``role: admin`` when it
    trusts this machine's network address (Tailscale), so no code is needed.
    Otherwise the code must be accepted there and an admin there must approve.
    """
    loop = registry.allow_loopback
    clean = normalize_url(url, allow_loopback=loop)
    identity = fetch_identity(clean, allow_loopback=loop)
    trusted = identity["role"] == "admin"
    code = str(code or "").strip()
    if own_device_id and identity["device_id"] == own_device_id:
        raise PairingError("that address is this machine")
    for other in registry.list():
        same = other["url"] == clean
        if (same and trusted and not code) or (not same and other["device_id"] == identity["device_id"]):
            raise PairingError(f"already added as {other['name']} ({other['url']})")
    label = str(name or "").strip() or identity["name"] or clean.split("://", 1)[1]
    if not code:
        if not trusted:
            return {"status": "code_required", "remote_name": identity["name"]}
        return {"status": "added", "machine": registry.add(
            label, clean, device_id=identity["device_id"], fingerprint=identity["fingerprint"])}
    data = _json_call(clean, "POST", "/api/access/pair/request",
                      {"code": code, "device_name": str(device_name)[:80]}, allow_loopback=loop)
    pending_id = str(data.get("pending_id") or "")
    if not pending_id:
        raise PairingError("machine did not start pairing")
    pairing_id = secrets.token_urlsafe(12)
    sessions.put(pairing_id, {"pending_id": pending_id, "identity": identity, "url": clean, "name": label})
    return {"status": "pending", "pairing_id": pairing_id, "fingerprint": identity["fingerprint"],
            "remote_name": identity["name"]}


def finish_connect(registry: MachineRegistry, sessions: PairingSessions, pairing_id: str) -> Dict[str, Any]:
    """Poll once.  Saves the machine only when the other side approved."""
    item = sessions.get(pairing_id)
    if item is None:
        return {"status": "expired"}
    data = _json_call(item["url"], "POST", "/api/access/pair/status",
                      {"pending_id": item["pending_id"]}, allow_loopback=registry.allow_loopback)
    status = str(data.get("status") or "unknown")
    token = str(data.get("device_token") or "")
    if status == "approved" and token:
        identity = item["identity"]
        machine = next((m for m in registry.list() if m["url"] == item["url"]), None) \
            or registry.add(item["name"], item["url"])
        machine = registry.mark_paired(machine["id"], token=token, fingerprint=identity["fingerprint"],
                                       device_id=identity["device_id"])
        sessions.drop(pairing_id)
        return {"status": "paired", "machine": machine}
    if status != "pending":
        sessions.drop(pairing_id)
    return {"status": status}
