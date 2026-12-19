"""Host-side permission, pairing and device-token core for Lantern Relay.

Implements spec ``lantern-relay-spec-20261217.md`` sections 3, 4 and 4A:
admin (localhost / Tailscale direct peer) vs paired-read vs paired-full
(unlock grant from the yaml full password) vs unpaired, pairing codes
(single use, 5 minutes, admin approval), 90-day device tokens (hash only
at rest), revocation, admin lock (``full`` / ``all``) and fail-closed
yaml handling.

This module is deliberately transport-agnostic and has no dependency on
the HTTP handler: the host integration (``lantern/http/server.py``) calls
:meth:`AccessController.authorize` for every HTTP request / WS upgrade
and :meth:`AccessController.handle_api` for ``/api/access/*``.  Origin is
classified here from the *direct TCP peer* plus an internal
``relay_frame`` flag set only by the host relay agent; forwarding headers
are never consulted, so a relay frame can never look like localhost.
"""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

try:  # PyYAML is a Lantern dependency; absence must fail closed, not crash.
    import yaml
except Exception:  # pragma: no cover - exercised only without PyYAML
    yaml = None  # type: ignore[assignment]

# ---------------------------------------------------------------- scopes
READ, WRITE, TERMINAL, BOT, UPDATE, SETTINGS, SECURITY_ADMIN = (
    "read", "write", "terminal", "bot", "update", "settings", "security-admin",
)
ALL_SCOPES = frozenset({READ, WRITE, TERMINAL, BOT, UPDATE, SETTINGS, SECURITY_ADMIN})
#: Scopes an unlock grant may ever carry.  ``settings``/``security-admin``
#: are admin-only and are stripped from yaml ``full_scopes``.
FULL_SCOPES_ALLOWED = frozenset({WRITE, TERMINAL, BOT, UPDATE})
DEFAULT_FULL_SCOPES = (WRITE, TERMINAL, BOT, UPDATE)

ORIGIN_ADMIN_LOCAL = "admin-local"
ORIGIN_ADMIN_TAILSCALE = "admin-tailscale"
ORIGIN_RELAY = "relay"
ORIGIN_LAN = "lan"
ADMIN_ORIGINS = frozenset({ORIGIN_ADMIN_LOCAL, ORIGIN_ADMIN_TAILSCALE})

ROLE_ADMIN, ROLE_PAIRED_READ, ROLE_PAIRED_FULL, ROLE_UNPAIRED = (
    "admin", "paired-read", "paired-full", "unpaired",
)

PAIRING_CODE_TTL_SECONDS = 5 * 60
PAIRING_MAX_FAILURES = 5
DEVICE_TOKEN_TTL_SECONDS = 90 * 24 * 60 * 60
UNLOCK_MAX_FAILURES = 5
UNLOCK_LOCKOUT_SECONDS = 15 * 60

_CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_TAILSCALE_V4 = ipaddress.ip_network("100.64.0.0/10")
_TAILSCALE_V6 = ipaddress.ip_network("fd7a:115c:a1e0::/48")


class AccessDenied(Exception):
    """Authorization failure carrying the HTTP status to return."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


# ---------------------------------------------------------------- origin
def _peer_ip(peer_ip: Any) -> Optional[ipaddress._BaseAddress]:
    try:
        ip = ipaddress.ip_address(str(peer_ip or "").strip())
    except ValueError:
        return None
    mapped = getattr(ip, "ipv4_mapped", None)
    return mapped if mapped is not None else ip


def classify_origin(peer_ip: Any, *, relay_frame: bool = False,
                    tailscale_ips: Any = ()) -> str:
    """Classify a connection by its direct TCP peer.

    ``relay_frame`` marks a request that was relayed by another process
    (the host relay agent, or another Lantern proxying for a user via the
    ``X-Lantern-Via`` header).  Such a request is never admin: the TCP peer
    is the relay, not the person.  The flag can only *demote*, so deriving it
    from that header is safe.  ``X-Forwarded-For``/``Forwarded`` are ignored
    by construction (this function never sees them).
    """
    if relay_frame:
        return ORIGIN_RELAY
    ip = _peer_ip(peer_ip)
    if ip is None:
        return ORIGIN_LAN
    if ip.is_loopback:
        return ORIGIN_ADMIN_LOCAL
    in_tailscale = ip in (_TAILSCALE_V4 if ip.version == 4 else _TAILSCALE_V6)
    if in_tailscale:
        allow = [str(a).strip() for a in (tailscale_ips or ()) if str(a).strip()]
        if not allow or str(ip) in allow:
            return ORIGIN_ADMIN_TAILSCALE
    return ORIGIN_LAN


def is_admin_origin(origin: str) -> bool:
    return origin in ADMIN_ORIGINS


# ------------------------------------------------------- password hashing
# Argon2id via argon2-cffi (a vetted library; no homebrew crypto).  The
# stored form follows the spec example ``argon2id$v=19$m=...,t=...,p=...``
# (PHC string without the leading ``$``); verification accepts both.
_ARGON2_RE = re.compile(
    r"^\$?argon2id\$v=(\d+)\$m=(\d+),t=(\d+),p=(\d+)\$"
    r"([A-Za-z0-9+/=]+)\$([A-Za-z0-9+/=]+)$"
)


def _argon2_params(encoded: Any) -> Optional[tuple[int, int, int]]:
    if not isinstance(encoded, str):
        return None
    m = _ARGON2_RE.match(encoded.strip())
    if not m:
        return None
    version, mem, time_cost, par = (int(m.group(i)) for i in range(1, 5))
    # Reject absurd parameters from a hand-edited yaml (DoS guard):
    # memory is KiB, so cap at 1 GiB; spec default is 65536/3/4.
    if version != 19 or not (8 <= mem <= 1024 * 1024) or not (1 <= time_cost <= 10) \
            or not (1 <= par <= 16):
        return None
    return mem, time_cost, par


def password_hash_valid(encoded: Any) -> bool:
    return _argon2_params(encoded) is not None


def hash_full_password(password: str, *, memory_cost: int = 65536,
                       time_cost: int = 3, parallelism: int = 4) -> str:
    if not isinstance(password, str) or not (1 <= len(password) <= 1024):
        raise ValueError("password must be 1-1024 characters")
    from argon2 import PasswordHasher

    phc = PasswordHasher(time_cost=time_cost, memory_cost=memory_cost,
                         parallelism=parallelism).hash(password)
    return phc.lstrip("$")


def verify_full_password(password: Any, encoded: Any) -> bool:
    if not isinstance(password, str) or not password or not password_hash_valid(encoded):
        return False
    try:
        from argon2 import PasswordHasher
        from argon2.exceptions import VerificationError

        phc = str(encoded).strip()
        if not phc.startswith("$"):
            phc = "$" + phc
        try:
            return bool(PasswordHasher().verify(phc, password))
        except VerificationError:
            return False
    except Exception:
        return False


# ---------------------------------------------------------------- config
@dataclass
class RelayAccessConfig:
    publish: bool = False
    device_id: str = ""
    device_name: str = ''
    full_password_hash: str = ""
    full_scopes: tuple = DEFAULT_FULL_SCOPES
    unlock_ttl_minutes: int = 30
    unlock_idle_minutes: int = 10
    lock_engaged: bool = False
    lock_scope: str = "full"  # "full" | "all"
    tailscale_ips: tuple = ()
    #: Public hostnames a tunnel (cloudflared) serves this machine under.
    #: Requests for them from the loopback tunnel process are relayed, never admin.
    tunnel_hosts: tuple = ()
    #: Non-empty when the yaml was unreadable/invalid; full stays off.
    config_error: str = ""

    @property
    def password_configured(self) -> bool:
        """True only for a parseable Argon2id hash (fail-closed otherwise)."""
        return password_hash_valid(self.full_password_hash)

    @classmethod
    def from_dict(cls, data: Any) -> "RelayAccessConfig":
        cfg = cls()
        if not isinstance(data, dict):
            cfg.config_error = "config root is not a mapping"
            return cfg
        relay = data.get("relay") if isinstance(data.get("relay"), dict) else {}
        access = relay.get("access") if isinstance(relay.get("access"), dict) else {}
        admin = relay.get("admin") if isinstance(relay.get("admin"), dict) else {}
        cfg.publish = relay.get("publish") is True
        cfg.device_id = str(relay.get("device_id") or "").strip()[:128]
        cfg.device_name = str(relay.get("device_name") or "").strip()[:80]
        raw_hash = access.get("full_password_hash")
        cfg.full_password_hash = raw_hash.strip() if isinstance(raw_hash, str) else ""
        if cfg.full_password_hash and not cfg.password_configured:
            cfg.config_error = "full_password_hash is not a valid argon2id hash"
        raw_scopes = access.get("full_scopes")
        if isinstance(raw_scopes, (list, tuple)):
            # settings/security-admin can never be granted via unlock.
            cfg.full_scopes = tuple(
                s for s in DEFAULT_FULL_SCOPES
                if s in {str(x).strip() for x in raw_scopes} and s in FULL_SCOPES_ALLOWED
            )
        cfg.unlock_ttl_minutes = _clamp_int(access.get("unlock_ttl_minutes"), 30, 1, 24 * 60)
        cfg.unlock_idle_minutes = _clamp_int(access.get("unlock_idle_minutes"), 10, 1, 24 * 60)
        cfg.lock_engaged = access.get("lock_engaged") is True
        scope = str(access.get("lock_scope") or "full").strip().lower()
        cfg.lock_scope = scope if scope in ("full", "all") else "full"
        tunnel = relay.get("tunnel") if isinstance(relay.get("tunnel"), dict) else {}
        raw_hosts = tunnel.get("hosts")
        if isinstance(raw_hosts, (list, tuple)):
            cfg.tunnel_hosts = tuple(
                h for h in (str(x).strip().lower().rstrip(".") for x in raw_hosts)
                if re.fullmatch(r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+", h))
        raw_ips = admin.get("tailscale_ips")
        if isinstance(raw_ips, (list, tuple)):
            cfg.tailscale_ips = tuple(str(x).strip() for x in raw_ips if str(x).strip())
        return cfg

    @classmethod
    def from_yaml_file(cls, path: Any) -> "RelayAccessConfig":
        """Load yaml fail-closed: any error leaves full locked, admin OK."""
        p = Path(path)
        if not p.exists():
            return cls()
        if yaml is None:
            cfg = cls()
            cfg.config_error = "PyYAML unavailable"
            return cfg
        try:
            data = yaml.safe_load(p.read_text(encoding="utf-8"))
        except Exception as exc:
            cfg = cls()
            cfg.config_error = f"yaml unreadable: {exc.__class__.__name__}"
            return cfg
        if data is None:
            return cls()
        return cls.from_dict(data)


def _clamp_int(value: Any, default: int, lo: int, hi: int) -> int:
    try:
        return max(lo, min(hi, int(value)))
    except (TypeError, ValueError):
        return default


# ------------------------------------------------------------ route scope
_WRITE_POST_ROUTES = frozenset({
    "/api/upload", "/api/upload/chunk", "/api/upload/complete", "/api/upload/abort",
    "/api/image/overwrite", "/api/image/undo", "/api/save", "/api/work/write",
    "/api/work/patch", "/api/work/save", "/api/work/accept-hunk",
    "/api/work/discard", "/api/md/save", "/api/md/versions/restore",
    "/api/md/image-audit/move-to-old", "/api/mkdir", "/api/newfile",
    "/api/rename", "/api/operations/copy", "/api/operations/move",
    "/api/operations/pause", "/api/operations/resume", "/api/operations/cancel",
    "/api/operations/retry", "/api/operations/resolve", "/api/copy",
    "/api/move", "/api/duplicate", "/api/batch_rename", "/api/extract",
    "/api/delete", "/api/archive", "/api/zip",
})
_READ_GET_ROUTES = frozenset({
    "/api/info", "/api/list", "/api/tree", "/api/properties", "/api/operations",
    "/api/image/version", "/api/thumb", "/api/folder_preview", "/api/video_info",
    "/api/subtitle", "/api/work", "/api/md/document", "/api/md/versions",
    "/api/md/image-audit", "/api/plugin/info", "/api/plugin/preview",
    "/api/preview", "/api/search",
    "/api/machines",  # dashboard list (public fields only, never tokens)
    "/api/machines/health", "/api/machines/self", "/api/health",  # on-demand snapshots
})
#: Reachable without pairing (pair screen + pair request + whoami only).
UNPAIRED_ROUTES = frozenset({
    "/pair", "/favicon.ico", "/api/access/session", "/api/access/pair/request",
    "/api/access/pair/status", "/api/identity",
})


def required_scope(method: str, path: str) -> Optional[str]:
    """Scope a route needs; ``None`` = unpaired-reachable shell/pair route.

    Unknown API routes fail closed (``security-admin`` = admin only).
    ``/ws`` carries terminal+bot+scm: upgrade requires ``terminal`` and
    the integration must additionally check ``bot`` per bot message.
    """
    method = (method or "GET").upper()
    path = (path or "/").split("?", 1)[0]
    if path in UNPAIRED_ROUTES or path.startswith("/static/"):
        return None
    if path.startswith("/m/"):
        # Proxy to a registered machine.  Here only "may you use the dashboard"
        # (read); the target machine enforces its own scopes on the relayed call.
        return READ
    if path.startswith("/api/access/"):
        # Pair request/status handled above; everything else (issue code,
        # approve, revoke, lock, set password, device list) is admin-only,
        # except unlock/relock which the controller checks as paired.
        if path in ("/api/access/unlock", "/api/access/relock"):
            return READ
        return SECURITY_ADMIN
    if path == "/ws":
        return TERMINAL
    if path.startswith("/api/chatbot/") or path in ("/chat", "/lanbot"):
        return BOT
    if path.startswith("/api/update/"):
        return UPDATE
    if path in ("/api/config", "/api/plugin/extensions"):
        return SETTINGS
    if path in ("/api/lan-settings", "/api/sysstats"):
        return SECURITY_ADMIN
    if path == "/api/terminal/auth":
        # Paired-read must see the lock state to render the existing
        # terminal popup (where the full password is entered).
        return READ
    if path.startswith("/api/terminal/"):
        return TERMINAL
    if path == "/api/update/status":
        return READ
    if path in ("/api/upload/check", "/api/upload/status"):
        return WRITE
    if method in ("GET", "HEAD"):
        if path in _READ_GET_ROUTES or not path.startswith("/api/"):
            return READ
        return SECURITY_ADMIN
    if path == "/api/md/render":
        return READ
    if path in _WRITE_POST_ROUTES:
        return WRITE
    return SECURITY_ADMIN


@dataclass
class Decision:
    allowed: bool
    status: int
    role: str
    origin: str
    scopes: frozenset = frozenset()
    required: Optional[str] = None
    reason: str = ""
    token_id: str = ""
    session_id: str = ""


# -------------------------------------------------------------- controller
@dataclass
class _Session:
    session_id: str
    token_id: str
    origin: str
    created: float
    last_seen: float
    unlock_expires: float = 0.0
    unlock_idle_deadline: float = 0.0


class AccessController:
    """Pairing, device tokens, unlock grants, lock and authorization."""

    def __init__(self, config: RelayAccessConfig, *, state_path: Any = None,
                 yaml_path: Any = None, host_device_id: str = "",
                 clock: Callable[[], float] = time.time):
        self.config = config
        self.state_path = Path(state_path) if state_path else None
        self.yaml_path = Path(yaml_path) if yaml_path else None
        self.host_device_id = host_device_id
        self._clock = clock
        self._lock = threading.RLock()
        self._devices: dict[str, dict] = {}       # token_id -> record (hash only)
        self._sessions: dict[str, _Session] = {}
        self._codes: dict[str, dict] = {}          # code_id -> record (hash only)
        self._pending: dict[str, dict] = {}        # pending_id -> pair request
        self._unlock_failures: dict[str, list] = {}
        self._last_state_save = 0.0
        self._unlock_locked_until: dict[str, float] = {}
        self._lock_engaged = bool(config.lock_engaged)
        self._lock_scope = config.lock_scope
        self._load_state()

    # -- persistence ----------------------------------------------------
    def _load_state(self) -> None:
        if not self.state_path or not self.state_path.exists():
            return
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
        except Exception:
            return  # corrupt state: no devices, full locked, admin still OK
        if isinstance(data, dict):
            if isinstance(data.get("devices"), dict):
                self._devices = {k: v for k, v in data["devices"].items()
                                 if isinstance(v, dict)}
            # Lock persists across restart; yaml OR state engaged = locked.
            if data.get("lock_engaged") is True:
                self._lock_engaged = True
            if data.get("lock_scope") in ("full", "all"):
                self._lock_scope = data["lock_scope"]

    def _save_state(self, *, force: bool = True) -> None:
        if not self.state_path:
            return
        now = self._now()
        if not force and now - self._last_state_save < 3600:
            return
        payload = {"devices": self._devices, "lock_engaged": self._lock_engaged,
                   "lock_scope": self._lock_scope}
        try:
            _atomic_write(self.state_path, json.dumps(payload, indent=1).encode())
            self._last_state_save = now
        except OSError:
            # In-memory state stays authoritative for this process; a
            # read-only config dir must not 500 every paired request.
            pass

    def _update_yaml(self, mutate: Callable[[dict], None]) -> None:
        if not self.yaml_path or yaml is None:
            return
        data: dict = {}
        if self.yaml_path.exists():
            try:
                loaded = yaml.safe_load(self.yaml_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    data = loaded
            except Exception:
                data = {}
        relay = data.setdefault("relay", {})
        if not isinstance(relay, dict):
            relay = data["relay"] = {}
        access = relay.setdefault("access", {})
        if not isinstance(access, dict):
            access = relay["access"] = {}
        mutate(data)
        _atomic_write(self.yaml_path,
                      yaml.safe_dump(data, sort_keys=False).encode())

    # -- helpers ---------------------------------------------------------
    def _now(self) -> float:
        return float(self._clock())

    def _origin(self, peer_ip: Any, relay_frame: bool) -> str:
        return classify_origin(peer_ip, relay_frame=relay_frame,
                               tailscale_ips=self.config.tailscale_ips)

    @staticmethod
    def _require_admin(origin: str) -> None:
        if not is_admin_origin(origin):
            raise AccessDenied(403, "admin only (localhost/Tailscale)")

    @property
    def lock_engaged(self) -> bool:
        return self._lock_engaged

    @property
    def lock_scope(self) -> str:
        return self._lock_scope

    # -- pairing ---------------------------------------------------------
    def issue_pairing_code(self, peer_ip: Any, *, kind: str = "qr",
                           relay_frame: bool = False) -> dict:
        """Admin-only: mint a single-use pairing code (5 minute TTL)."""
        origin = self._origin(peer_ip, relay_frame)
        self._require_admin(origin)
        if kind == "manual":
            code = "".join(secrets.choice("0123456789") for _ in range(6))
        elif kind == "qr":
            code = "".join(secrets.choice(_CROCKFORD) for _ in range(8))
        else:
            raise AccessDenied(400, "kind must be qr or manual")
        code_id = secrets.token_urlsafe(9)
        now = self._now()
        with self._lock:
            self._prune(now)
            self._codes[code_id] = {
                "hash": _sha256(_normalize_code(code)), "kind": kind,
                "created": now, "expires": now + PAIRING_CODE_TTL_SECONDS,
                "attempts": 0,
            }
        return {"code_id": code_id, "code": code, "kind": kind,
                "expires_in": PAIRING_CODE_TTL_SECONDS,
                "device_id": self.host_device_id,
                "qr_payload": qr_payload(self.host_device_id, "", code)
                if kind == "qr" else ""}

    def cancel_pairing_code(self, peer_ip: Any, code_id: str,
                            *, relay_frame: bool = False) -> dict:
        self._require_admin(self._origin(peer_ip, relay_frame))
        with self._lock:
            existed = self._codes.pop(str(code_id), None) is not None
        return {"cancelled": existed}

    def request_pair(self, code: Any, device_name: Any = "",
                     client_pubkey: Any = "") -> dict:
        """Client presents a pairing code; creates a pending approval.

        The code is consumed on first correct presentation.  Five wrong
        presentations kill every outstanding code (spec: lock after 5).
        A correct code alone never issues a token: admin must approve.
        """
        now = self._now()
        presented = _sha256(_normalize_code(str(code or "")))
        with self._lock:
            self._prune(now)
            matched = None
            for code_id, rec in self._codes.items():
                if hmac.compare_digest(rec["hash"], presented):
                    matched = code_id
            if matched is None:
                for rec in self._codes.values():
                    rec["attempts"] += 1
                dead = [cid for cid, r in self._codes.items()
                        if r["attempts"] >= PAIRING_MAX_FAILURES]
                for cid in dead:
                    del self._codes[cid]
                raise AccessDenied(403, "pairing code rejected")
            del self._codes[matched]  # single use
            pending_id = secrets.token_urlsafe(12)
            pubkey = str(client_pubkey or "")[:4096]
            self._pending[pending_id] = {
                "device_name": str(device_name or "device")[:80],
                "client_pubkey": pubkey,
                "fingerprint": fingerprint(pubkey),
                "created": now, "expires": now + PAIRING_CODE_TTL_SECONDS,
                "status": "pending",
            }
        return {"pending_id": pending_id, "status": "pending",
                "expires_in": PAIRING_CODE_TTL_SECONDS}

    def pair_status(self, pending_id: str) -> dict:
        with self._lock:
            self._prune(self._now())
            rec = self._pending.get(str(pending_id))
            if not rec:
                return {"status": "unknown"}
            out = {"status": rec["status"]}
            if rec["status"] == "approved" and rec.get("token"):
                # Token is handed out exactly once via status polling.
                out["device_token"] = rec.pop("token")
                rec["status"] = "claimed"
            return out

    def list_pending(self, peer_ip: Any, *, relay_frame: bool = False) -> list:
        self._require_admin(self._origin(peer_ip, relay_frame))
        with self._lock:
            self._prune(self._now())
            return [{"pending_id": pid, "device_name": r["device_name"],
                     "fingerprint": r["fingerprint"], "status": r["status"]}
                    for pid, r in self._pending.items() if r["status"] == "pending"]

    def approve_pair(self, peer_ip: Any, pending_id: str,
                     *, relay_frame: bool = False) -> dict:
        """Admin-only approval: mint the 90-day device token (hash stored)."""
        self._require_admin(self._origin(peer_ip, relay_frame))
        now = self._now()
        with self._lock:
            self._prune(now)
            rec = self._pending.get(str(pending_id))
            if not rec or rec["status"] != "pending":
                raise AccessDenied(404, "no such pending pair request")
            token_id = secrets.token_urlsafe(12)
            secret = secrets.token_urlsafe(32)  # 256-bit secret
            self._devices[token_id] = {
                "secret_hash": _sha256(secret),
                "name": rec["device_name"],
                "client_pubkey": rec["client_pubkey"],
                "fingerprint": rec["fingerprint"],
                "created": now, "last_used": now,
                "expires": now + DEVICE_TOKEN_TTL_SECONDS,
                "revoked": False,
            }
            token = f"{token_id}.{secret}"
            rec["status"] = "approved"
            rec["token"] = token
            rec["token_id"] = token_id
            self._save_state()
        # The token itself is delivered once to the client via pair/status,
        # never echoed back to the approving admin session.
        return {"status": "approved", "token_id": token_id,
                "expires_in": DEVICE_TOKEN_TTL_SECONDS}

    def reject_pair(self, peer_ip: Any, pending_id: str,
                    *, relay_frame: bool = False) -> dict:
        self._require_admin(self._origin(peer_ip, relay_frame))
        with self._lock:
            rec = self._pending.get(str(pending_id))
            if rec and rec["status"] == "pending":
                rec["status"] = "rejected"
                return {"status": "rejected"}
        raise AccessDenied(404, "no such pending pair request")

    # -- devices / revocation ---------------------------------------------
    def list_devices(self, peer_ip: Any, *, relay_frame: bool = False) -> list:
        self._require_admin(self._origin(peer_ip, relay_frame))
        with self._lock:
            return [{"token_id": tid, "name": r.get("name", ""),
                     "fingerprint": r.get("fingerprint", ""),
                     "created": r.get("created"), "last_used": r.get("last_used"),
                     "expires": r.get("expires"), "revoked": bool(r.get("revoked"))}
                    for tid, r in self._devices.items()]

    def revoke_device(self, peer_ip: Any, token_id: str,
                      *, relay_frame: bool = False) -> dict:
        self._require_admin(self._origin(peer_ip, relay_frame))
        with self._lock:
            rec = self._devices.get(str(token_id))
            if not rec:
                raise AccessDenied(404, "no such device")
            rec["revoked"] = True
            killed = self._kill_sessions(token_id=str(token_id))
            self._save_state()
        return {"revoked": str(token_id), "sessions_killed": killed}

    def revoke_all(self, peer_ip: Any, *, relay_frame: bool = False) -> dict:
        self._require_admin(self._origin(peer_ip, relay_frame))
        with self._lock:
            for rec in self._devices.values():
                rec["revoked"] = True
            killed = self._kill_sessions()
            self._save_state()
        return {"revoked_all": True, "sessions_killed": killed}

    def _kill_sessions(self, *, token_id: str = "", relay_only: bool = False) -> int:
        doomed = [sid for sid, s in self._sessions.items()
                  if (not token_id or s.token_id == token_id)
                  and (not relay_only or s.origin == ORIGIN_RELAY)]
        for sid in doomed:
            del self._sessions[sid]
        return len(doomed)

    # -- authentication / sessions -----------------------------------------
    def _authenticate(self, token: Any, origin: str,
                      session_id: str = "") -> tuple[str, _Session]:
        """Validate a device token; create/refresh its session.

        Sliding renewal: each use extends expiry to now + 90 days.
        """
        now = self._now()
        if self._lock_engaged and self._lock_scope == "all" \
                and not is_admin_origin(origin):
            raise AccessDenied(403, "locked by admin")
        if not isinstance(token, str) or "." not in token:
            raise AccessDenied(401, "pairing required")
        token_id, _, secret = token.partition(".")
        with self._lock:
            rec = self._devices.get(token_id)
            if not rec or rec.get("revoked"):
                raise AccessDenied(401, "device token revoked or unknown")
            if not hmac.compare_digest(str(rec.get("secret_hash", "")),
                                       _sha256(secret)):
                raise AccessDenied(401, "device token rejected")
            if float(rec.get("expires") or 0) <= now:
                raise AccessDenied(401, "device token expired")
            rec["last_used"] = now
            rec["expires"] = now + DEVICE_TOKEN_TTL_SECONDS
            sid = str(session_id or "")
            session = self._sessions.get(sid) if sid else None
            if session is None or session.token_id != token_id:
                sid = secrets.token_urlsafe(18)
                session = _Session(sid, token_id, origin, now, now)
                self._sessions[sid] = session
            session.origin = origin
            session.last_seen = now
            self._save_state(force=False)
            return token_id, session

    def _session_scopes(self, session: _Session) -> frozenset:
        now = self._now()
        if self._lock_engaged or not self.config.password_configured:
            return frozenset({READ})
        if session.unlock_expires > now and session.unlock_idle_deadline > now:
            return frozenset({READ, *self.config.full_scopes})
        return frozenset({READ})

    def session_info(self, peer_ip: Any, token: Any = None,
                     session_id: str = "", *, relay_frame: bool = False) -> dict:
        origin = self._origin(peer_ip, relay_frame)
        if is_admin_origin(origin):
            return {"role": ROLE_ADMIN, "origin": origin,
                    "scopes": sorted(ALL_SCOPES), "lock_engaged": self._lock_engaged,
                    "lock_scope": self._lock_scope,
                    "full_password_configured": self.config.password_configured}
        try:
            token_id, session = self._authenticate(token, origin, session_id)
        except AccessDenied as exc:
            return {"role": ROLE_UNPAIRED, "origin": origin, "scopes": [],
                    "reason": exc.message, "lock_engaged": self._lock_engaged,
                    "lock_scope": self._lock_scope,
                    "full_password_configured": self.config.password_configured}
        scopes = self._session_scopes(session)
        return {"role": ROLE_PAIRED_FULL if len(scopes) > 1 else ROLE_PAIRED_READ,
                "origin": origin, "scopes": sorted(scopes),
                "token_id": token_id, "session_id": session.session_id,
                "lock_engaged": self._lock_engaged, "lock_scope": self._lock_scope,
                "full_password_configured": self.config.password_configured}

    # -- authorization ------------------------------------------------------
    def authorize(self, method: str, path: str, peer_ip: Any, *,
                  token: Any = None, session_id: str = "",
                  relay_frame: bool = False) -> Decision:
        """Per-request host-side scope check (never UI-only)."""
        origin = self._origin(peer_ip, relay_frame)
        required = required_scope(method, path)
        if is_admin_origin(origin):
            return Decision(True, 200, ROLE_ADMIN, origin, ALL_SCOPES, required)
        if required is None:
            return Decision(True, 200, ROLE_UNPAIRED, origin, frozenset(), None)
        try:
            token_id, session = self._authenticate(token, origin, session_id)
        except AccessDenied as exc:
            return Decision(False, exc.status, ROLE_UNPAIRED, origin,
                            frozenset(), required, exc.message)
        scopes = self._session_scopes(session)
        role = ROLE_PAIRED_FULL if len(scopes) > 1 else ROLE_PAIRED_READ
        if required not in scopes:
            reason = ("locked by admin" if self._lock_engaged else
                      "full functions locked: set a password from "
                      "localhost/Tailscale" if not self.config.password_configured
                      else f"scope {required} requires unlock")
            return Decision(False, 403, role, origin, scopes, required, reason,
                            token_id, session.session_id)
        if len(scopes) > 1:  # activity extends the idle deadline, not TTL
            session.unlock_idle_deadline = (
                self._now() + self.config.unlock_idle_minutes * 60)
        return Decision(True, 200, role, origin, scopes, required, "",
                        token_id, session.session_id)

    # -- unlock / lock / password / publish --------------------------------
    def unlock(self, peer_ip: Any, token: Any, session_id: str,
               password: Any, *, relay_frame: bool = False) -> dict:
        """Exchange the yaml full password for a short-lived unlock grant.

        Bound to (device token + session); TTL and idle limits from yaml.
        No-password-configured and wrong-password are indistinguishable.
        """
        origin = self._origin(peer_ip, relay_frame)
        if is_admin_origin(origin):
            return {"role": ROLE_ADMIN, "scopes": sorted(ALL_SCOPES)}
        token_id, session = self._authenticate(token, origin, session_id)
        now = self._now()
        with self._lock:
            if self._lock_engaged:
                raise AccessDenied(403, "locked by admin")
            if now < self._unlock_locked_until.get(token_id, 0):
                raise AccessDenied(429, "unlock temporarily locked")
            if not self.config.password_configured or not verify_full_password(
                    password, self.config.full_password_hash):
                failures = [t for t in self._unlock_failures.get(token_id, [])
                            if now - t < UNLOCK_LOCKOUT_SECONDS]
                failures.append(now)
                self._unlock_failures[token_id] = failures
                if len(failures) >= UNLOCK_MAX_FAILURES:
                    self._unlock_locked_until[token_id] = now + UNLOCK_LOCKOUT_SECONDS
                    self._unlock_failures[token_id] = []
                raise AccessDenied(403, "unlock rejected")
            self._unlock_failures.pop(token_id, None)
            session.unlock_expires = now + self.config.unlock_ttl_minutes * 60
            session.unlock_idle_deadline = now + self.config.unlock_idle_minutes * 60
        return {"role": ROLE_PAIRED_FULL, "session_id": session.session_id,
                "scopes": sorted(self._session_scopes(session)),
                "expires_in": self.config.unlock_ttl_minutes * 60}

    def relock(self, peer_ip: Any, token: Any, session_id: str,
               *, relay_frame: bool = False) -> dict:
        origin = self._origin(peer_ip, relay_frame)
        _tid, session = self._authenticate(token, origin, session_id)
        with self._lock:
            session.unlock_expires = 0.0
            session.unlock_idle_deadline = 0.0
        return {"role": ROLE_PAIRED_READ, "scopes": [READ]}

    def set_lock(self, peer_ip: Any, engaged: bool, scope: str = "full",
                 *, relay_frame: bool = False) -> dict:
        """Admin lock: grants die immediately; ``all`` also kills sessions."""
        self._require_admin(self._origin(peer_ip, relay_frame))
        if scope not in ("full", "all"):
            raise AccessDenied(400, "lock scope must be full or all")
        with self._lock:
            self._lock_engaged = bool(engaged)
            self._lock_scope = scope
            killed = 0
            if engaged:
                for s in self._sessions.values():
                    s.unlock_expires = 0.0
                    s.unlock_idle_deadline = 0.0
                if scope == "all":
                    killed = self._kill_sessions()
            self._save_state()
        self._update_yaml(lambda d: d["relay"]["access"].update(
            {"lock_engaged": self._lock_engaged, "lock_scope": self._lock_scope}))
        return {"lock_engaged": self._lock_engaged, "lock_scope": self._lock_scope,
                "sessions_killed": killed}

    def set_full_password(self, peer_ip: Any, password: Any,
                          *, relay_frame: bool = False,
                          _hash_params: Optional[dict] = None) -> dict:
        """Admin-only: store only the Argon2id hash in yaml; revoke grants."""
        self._require_admin(self._origin(peer_ip, relay_frame))
        encoded = "" if not password else hash_full_password(
            str(password), **(_hash_params or {}))
        with self._lock:
            self.config.full_password_hash = encoded
            self.config.config_error = ""
            for s in self._sessions.values():
                s.unlock_expires = 0.0
                s.unlock_idle_deadline = 0.0
        self._update_yaml(lambda d: d["relay"]["access"].update(
            {"full_password_hash": encoded}))
        return {"full_password_configured": bool(encoded)}

    def set_publish(self, peer_ip: Any, publish: bool,
                    *, relay_frame: bool = False) -> dict:
        self._require_admin(self._origin(peer_ip, relay_frame))
        with self._lock:
            self.config.publish = bool(publish)
            killed = 0
            if not publish:
                for s in self._sessions.values():
                    s.unlock_expires = 0.0
                    s.unlock_idle_deadline = 0.0
                killed = self._kill_sessions(relay_only=True)
        self._update_yaml(lambda d: d["relay"].update({"publish": bool(publish)}))
        return {"publish": bool(publish), "sessions_killed": killed}

    # -- HTTP-ish dispatch for /api/access/* --------------------------------
    def handle_api(self, method: str, path: str, peer_ip: Any, *,
                   body: Optional[dict] = None, token: Any = None,
                   session_id: str = "", relay_frame: bool = False
                   ) -> tuple[int, dict]:
        body = body if isinstance(body, dict) else {}
        path = (path or "").split("?", 1)[0]
        try:
            if path == "/api/access/session":
                return 200, self.session_info(peer_ip, token, session_id,
                                              relay_frame=relay_frame)
            if path == "/api/access/pair/issue":
                return 200, self.issue_pairing_code(
                    peer_ip, kind=str(body.get("kind") or "qr"),
                    relay_frame=relay_frame)
            if path == "/api/access/pair/cancel":
                return 200, self.cancel_pairing_code(
                    peer_ip, str(body.get("code_id") or ""), relay_frame=relay_frame)
            if path == "/api/access/pair/request":
                return 200, self.request_pair(body.get("code"),
                                              body.get("device_name"),
                                              body.get("client_pubkey"))
            if path == "/api/access/pair/status":
                return 200, self.pair_status(str(body.get("pending_id") or ""))
            if path == "/api/access/pair/pending":
                return 200, {"pending": self.list_pending(peer_ip,
                                                          relay_frame=relay_frame)}
            if path == "/api/access/pair/approve":
                return 200, self.approve_pair(
                    peer_ip, str(body.get("pending_id") or ""),
                    relay_frame=relay_frame)
            if path == "/api/access/pair/reject":
                return 200, self.reject_pair(
                    peer_ip, str(body.get("pending_id") or ""),
                    relay_frame=relay_frame)
            if path == "/api/access/devices":
                return 200, {"devices": self.list_devices(peer_ip,
                                                          relay_frame=relay_frame)}
            if path == "/api/access/revoke":
                return 200, self.revoke_device(
                    peer_ip, str(body.get("token_id") or ""), relay_frame=relay_frame)
            if path == "/api/access/revoke-all":
                return 200, self.revoke_all(peer_ip, relay_frame=relay_frame)
            if path == "/api/access/unlock":
                return 200, self.unlock(peer_ip, token,
                                        str(body.get("session_id") or session_id),
                                        body.get("password"),
                                        relay_frame=relay_frame)
            if path == "/api/access/relock":
                return 200, self.relock(peer_ip, token,
                                        str(body.get("session_id") or session_id),
                                        relay_frame=relay_frame)
            if path == "/api/access/lock":
                return 200, self.set_lock(peer_ip, bool(body.get("engaged")),
                                          str(body.get("scope") or "full"),
                                          relay_frame=relay_frame)
            if path == "/api/access/set-password":
                return 200, self.set_full_password(peer_ip, body.get("password"),
                                                   relay_frame=relay_frame)
            if path == "/api/access/publish":
                return 200, self.set_publish(peer_ip, bool(body.get("publish")),
                                             relay_frame=relay_frame)
            return 404, {"error": "unknown access route"}
        except AccessDenied as exc:
            return exc.status, {"error": exc.message}

    # -- housekeeping ---------------------------------------------------------
    def _prune(self, now: float) -> None:
        self._codes = {k: v for k, v in self._codes.items() if v["expires"] > now}
        self._pending = {k: v for k, v in self._pending.items()
                         if v["expires"] > now or v["status"] == "claimed"}


# ------------------------------------------------------------------ utils
def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _normalize_code(code: str) -> str:
    return re.sub(r"[^0-9A-Za-z]", "", code or "").upper()


def fingerprint(pubkey: Any) -> str:
    raw = pubkey.encode() if isinstance(pubkey, str) else bytes(pubkey or b"")
    return hashlib.sha256(raw).hexdigest()[:16] if raw else ""


def qr_payload(device_id: str, host_fingerprint: str, code: str) -> str:
    return (f"https://lantern.hcu-lab.me/p/{device_id}"
            f"#k={host_fingerprint}&c={code}")


def _atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".lantern-access-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            try:
                os.fsync(stream.fileno())
            except OSError:
                pass
        if os.name != "nt":
            os.chmod(name, 0o600)
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)
