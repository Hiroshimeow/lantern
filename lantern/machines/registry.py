"""Server-side registry of other Lantern machines.

The registry is the single source of truth for which machines this Lantern
may talk to.  It is also the *allowlist* for the proxy: nothing outside the
registry is ever contacted, so the proxy cannot become an open relay (SSRF).

Outbound tokens (this machine acting as a client of another) live here and are
never returned by any public method; only the server-side proxy/health code
calls :meth:`MachineRegistry.token_for`.
"""
from __future__ import annotations

import ipaddress
import contextlib
import copy
import json
import os
import re
import secrets
import tempfile
import threading
import time
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

SCHEMA_VERSION = 1
MAX_MACHINES = 64
_NAME_MAX = 80
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
_HOST_RE = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?$")


class RegistryError(ValueError):
    """The machine record is invalid or the operation is not allowed."""


@dataclass
class Machine:
    id: str
    name: str
    url: str                       # canonical base: scheme://host[:port], no path
    fingerprint: str = ""          # filled when pairing verifies the machine
    device_id: str = ""
    added_at: float = 0.0
    paired: bool = False
    route: str = "auto"            # how the browser reaches it: auto | direct | via_a
    _token: str = field(default="", repr=False)   # outbound token, server-only

    def public(self) -> Dict[str, Any]:
        return {
            "id": self.id, "name": self.name, "url": self.url,
            "fingerprint": self.fingerprint, "device_id": self.device_id,
            "added_at": self.added_at, "paired": self.paired, "route": self.route,
        }


ROUTES = ("auto", "direct", "via_a")


def _clean_route(value: Any, *, strict: bool = True) -> str:
    route = str(value or "auto").strip().lower()
    if route in ROUTES:
        return route
    if strict:
        raise RegistryError("route must be auto, direct or via_a")
    return "auto"


_LOCAL_SUFFIXES = (".local", ".lan", ".home", ".internal", ".localdomain", ".home.arpa")


def _default_scheme(text: str) -> str:
    """Scheme for an address typed without one.

    A public DNS name with no port (``lantern.example.com``) is a web site
    behind TLS, typically a tunnel that answers plain http with a redirect the
    proxy never follows, so it gets https.  Everything else (IPs, bare LAN
    names, ``host:port``) keeps http, as Lantern itself serves plain http.
    """
    host_port = text.split("/", 1)[0].rsplit("@", 1)[-1]
    if host_port.startswith("[") or ":" in host_port:
        return "http"                              # IPv6 literal or explicit port
    host = host_port.strip().lower().rstrip(".")
    try:
        ipaddress.ip_address(host)
        return "http"
    except ValueError:
        pass
    if "." not in host or host.endswith(_LOCAL_SUFFIXES):
        return "http"
    return "https"


def normalize_url(raw: str, *, allow_loopback: bool = False) -> str:
    """Canonical ``scheme://host[:port]`` or :class:`RegistryError`.

    Rejected so the registry cannot aim the proxy at something it must not
    reach: credentials in the URL, any path/query/fragment, non-http(s)
    schemes, loopback/unspecified/link-local/multicast addresses (cloud
    metadata, this machine's own services).  LAN, Tailscale and DNS names are
    allowed.  DNS names are not resolved here; the proxy re-checks the
    resolved address at connect time.
    """
    text = str(raw or "").strip()
    if not text:
        raise RegistryError("url is empty")
    if "://" not in text:
        text = _default_scheme(text) + "://" + text
    parts = urllib.parse.urlsplit(text)
    if parts.scheme not in ("http", "https"):
        raise RegistryError("url must be http or https")
    if parts.username or parts.password or "@" in parts.netloc:
        raise RegistryError("url must not contain credentials")
    if parts.path not in ("", "/") or parts.query or parts.fragment:
        raise RegistryError("url must be a bare origin (no path, query or fragment)")
    host = (parts.hostname or "").strip().lower()
    try:
        port = parts.port
    except ValueError as exc:
        raise RegistryError("url has an invalid port") from exc
    if not host:
        raise RegistryError("url has no host")
    check_host_allowed(host, allow_loopback=allow_loopback)
    default = 443 if parts.scheme == "https" else 80
    shown = f"[{host}]" if ":" in host else host
    netloc = shown if port in (None, default) else f"{shown}:{port}"
    return f"{parts.scheme}://{netloc}"


def check_host_allowed(host: str, *, allow_loopback: bool = False) -> None:
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        if not _HOST_RE.match(host) or ".." in host:
            raise RegistryError("host is not a valid name")
        if host in ("localhost",) or host.endswith(".localhost"):
            if not allow_loopback:
                raise RegistryError("loopback hosts are not allowed")
        return
    mapped = getattr(ip, "ipv4_mapped", None)
    if mapped is not None:
        ip = mapped
    if ip.is_unspecified or ip.is_multicast or ip.is_link_local or ip.is_reserved:
        raise RegistryError("address class is not allowed")
    if ip.is_loopback and not allow_loopback:
        raise RegistryError("loopback hosts are not allowed")


def _clean_name(raw: Any) -> str:
    name = " ".join(str(raw or "").split())
    if not name:
        raise RegistryError("name is empty")
    return name[:_NAME_MAX]


def _slug(name: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:24]
    return base or "machine"


class MachineRegistry:
    """Thread-safe, atomically persisted machine list."""

    def __init__(self, path: Path, *, allow_loopback: bool = False) -> None:
        self.path = Path(path)
        self.allow_loopback = bool(allow_loopback)
        self._lock = threading.RLock()
        self._machines: Dict[str, Machine] = {}
        self._load()

    # ------------------------------------------------------------ storage
    def _load(self) -> None:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        except (OSError, ValueError):
            # A corrupt file must not silently become an empty registry that
            # the next save overwrites; keep it aside and start empty.
            try:
                self.path.replace(self.path.with_name(self.path.name + f".corrupt-{int(time.time())}"))
            except OSError:
                pass
            return
        items = raw.get("machines") if isinstance(raw, dict) else None
        for item in items if isinstance(items, list) else []:
            try:
                m = Machine(
                    id=str(item["id"]), name=_clean_name(item["name"]),
                    url=normalize_url(item["url"], allow_loopback=self.allow_loopback),
                    fingerprint=str(item.get("fingerprint", "")),
                    device_id=str(item.get("device_id", "")),
                    added_at=float(item.get("added_at", 0.0)),
                    paired=bool(item.get("paired", False)),
                    route=_clean_route(item.get("route"), strict=False),
                    _token=str(item.get("token", "")),
                )
            except (KeyError, TypeError, ValueError):
                continue
            if _ID_RE.match(m.id):
                self._machines[m.id] = m

    def _save(self) -> None:
        payload = {
            "version": SCHEMA_VERSION,
            "machines": [dict(m.public(), token=m._token) for m in self._machines.values()],
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=self.path.name + ".", suffix=".tmp", dir=str(self.path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, ensure_ascii=False, indent=2)
                handle.flush()
                os.fsync(handle.fileno())
            try:
                os.chmod(tmp, 0o600)
            except OSError:
                pass
            os.replace(tmp, self.path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    # ------------------------------------------------------------- queries
    def list(self) -> List[Dict[str, Any]]:
        with self._lock:
            return [m.public() for m in sorted(self._machines.values(), key=lambda m: (m.added_at, m.id))]

    def get(self, machine_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            m = self._machines.get(str(machine_id))
            return m.public() if m else None

    def token_for(self, machine_id: str) -> str:
        """Outbound token for the proxy/health client.  Server-side use only."""
        with self._lock:
            m = self._machines.get(str(machine_id))
            return m._token if m else ""

    def __len__(self) -> int:
        with self._lock:
            return len(self._machines)

    def has_url(self, url: str) -> bool:
        with self._lock:
            return any(m.url == url for m in self._machines.values())

    # ----------------------------------------------------------- mutations
    @contextlib.contextmanager
    def _rollback(self):
        """Undo in-memory changes when a mutation (including its save) fails."""
        snapshot = copy.deepcopy(self._machines)
        try:
            yield
        except BaseException:
            self._machines = snapshot
            raise

    def add(self, name: Any, url: Any, *, device_id: str = "", fingerprint: str = "") -> Dict[str, Any]:
        clean_name = _clean_name(name)
        clean_url = normalize_url(url, allow_loopback=self.allow_loopback)
        with self._lock, self._rollback():
            if len(self._machines) >= MAX_MACHINES:
                raise RegistryError("too many machines")
            if any(m.url == clean_url for m in self._machines.values()):
                raise RegistryError("machine already registered")
            machine_id = self._new_id(clean_name)
            machine = Machine(id=machine_id, name=clean_name, url=clean_url, added_at=time.time(),
                              device_id=str(device_id), fingerprint=str(fingerprint))
            self._machines[machine_id] = machine
            self._save()
            return machine.public()

    def _new_id(self, name: str) -> str:
        base = _slug(name)
        candidate = base
        while candidate in self._machines:
            candidate = f"{base}-{secrets.token_hex(2)}"
        return candidate

    def update(self, machine_id: str, *, name: Any = None, url: Any = None, route: Any = None) -> Dict[str, Any]:
        with self._lock, self._rollback():
            m = self._machines.get(str(machine_id))
            if m is None:
                raise RegistryError("unknown machine")
            if name is not None:
                m.name = _clean_name(name)
            if route is not None:
                m.route = _clean_route(route)
            if url is not None:
                new_url = normalize_url(url, allow_loopback=self.allow_loopback)
                if any(o.url == new_url and o.id != m.id for o in self._machines.values()):
                    raise RegistryError("machine already registered")
                if new_url != m.url:
                    # A different address is a different machine until it is
                    # paired again: drop trust learned for the old one.
                    m.url, m.paired, m._token, m.fingerprint, m.device_id = new_url, False, "", "", ""
            self._save()
            return m.public()

    def remove(self, machine_id: str) -> bool:
        with self._lock, self._rollback():
            if self._machines.pop(str(machine_id), None) is None:
                return False
            self._save()
            return True

    def mark_paired(self, machine_id: str, *, token: str, fingerprint: str, device_id: str) -> Dict[str, Any]:
        with self._lock, self._rollback():
            m = self._machines.get(str(machine_id))
            if m is None:
                raise RegistryError("unknown machine")
            if not token:
                raise RegistryError("token is empty")
            m._token, m.fingerprint, m.device_id, m.paired = str(token), str(fingerprint), str(device_id), True
            self._save()
            return m.public()

    def clear_pairing(self, machine_id: str) -> None:
        with self._lock, self._rollback():
            m = self._machines.get(str(machine_id))
            if m is None:
                raise RegistryError("unknown machine")
            m._token, m.paired = "", False
            self._save()

    # --------------------------------------------------- export / import
    def export(self) -> Dict[str, Any]:
        """Portable copy for moving the registry to another machine.  No tokens."""
        with self._lock:
            return {"version": SCHEMA_VERSION, "machines": [
                {"name": m.name, "url": m.url} for m in self._machines.values()]}

    def import_machines(self, data: Any) -> Dict[str, int]:
        items = data.get("machines") if isinstance(data, dict) else None
        if not isinstance(items, list):
            raise RegistryError("import data has no machines list")
        added = skipped = 0
        for item in items:
            try:
                self.add(item.get("name"), item.get("url"))
                added += 1
            except (RegistryError, AttributeError):
                skipped += 1
        return {"added": added, "skipped": skipped}
