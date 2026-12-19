"""On-demand health: this machine's snapshot and probes of registered machines.

Nothing here runs on a timer.  A snapshot is built when ``/api/health`` is
asked for, and other machines are probed only when a dashboard requests it.
Every figure is either measured or ``None`` -- never invented.

Probes are the proxy's first outbound surface, so they are strict:

* only registry URLs are contacted (the caller passes the registry record);
* the host is resolved once, every address is re-checked against the
  registry's address policy, and the socket connects to that checked address
  (no second DNS lookup an attacker could flip);
* redirects are never followed;
* the response body is size-capped and parsed as JSON only.
"""
from __future__ import annotations

import http.client
import json
import shutil
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, List, Optional

from lantern.machines import outbound
from lantern.system_telemetry import get_system_telemetry

DEFAULT_TIMEOUT = 2.0
MAX_BODY = 64 * 1024
MIN_PROBE_INTERVAL = 2.0          # share one probe between concurrent dashboards
_STARTED = time.time()

_net_lock = threading.Lock()
_net_last: Optional[tuple[float, int, int]] = None


def _net_counters() -> Optional[tuple[int, int]]:
    """Total rx/tx bytes where the OS exposes them cheaply (Linux); else None."""
    try:
        total_rx = total_tx = 0
        with open("/proc/net/dev", "r", encoding="ascii", errors="replace") as handle:
            for line in handle.readlines()[2:]:
                name, _, rest = line.partition(":")
                if name.strip() == "lo":
                    continue
                cols = rest.split()
                total_rx += int(cols[0])
                total_tx += int(cols[8])
        return total_rx, total_tx
    except (OSError, ValueError, IndexError):
        return None


def _net_rate() -> Optional[Dict[str, float]]:
    global _net_last
    counters = _net_counters()
    if counters is None:
        return None
    now = time.monotonic()
    with _net_lock:
        previous, _net_last = _net_last, (now, counters[0], counters[1])
    if previous is None or now - previous[0] < 0.5:
        return None                      # first sample has no rate yet
    elapsed = now - previous[0]
    return {"rxBps": max(0.0, (counters[0] - previous[1]) / elapsed),
            "txBps": max(0.0, (counters[1] - previous[2]) / elapsed)}


def gpu_rows(stats: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Every GPU of a telemetry payload, in the shape ``/api/health`` publishes."""
    return [{"index": g.get("index"), "name": g.get("name"), "percent": g.get("utilPercent"),
             "vramUsedGb": g.get("vramUsedGb"), "vramTotalGb": g.get("vramTotalGb"),
             "vramPercent": g.get("vramPercent"), "tempC": g.get("tempC")}
            for g in (stats.get("gpus") or []) if isinstance(g, dict)]


def local_health(*, name: str, device_id: str, fingerprint: str, root: Path) -> Dict[str, Any]:
    stats = get_system_telemetry()
    mem = stats.get("memory") or {}
    cpu = stats.get("cpu") or {}
    gpu = stats.get("primaryGpu")
    try:
        usage = shutil.disk_usage(str(root))
        disk: Optional[Dict[str, float]] = {
            "totalGb": round(usage.total / 1e9, 1), "usedGb": round(usage.used / 1e9, 1),
            "percent": round(usage.used * 100.0 / usage.total, 1) if usage.total else 0.0}
    except OSError:
        disk = None
    return {
        "ok": True, "name": name, "device_id": device_id, "fingerprint": fingerprint,
        "ts": int(time.time() * 1000), "uptimeSec": int(time.time() - _STARTED),
        "cpu": {"percent": cpu.get("loadPercent"), "cores": cpu.get("cores"), "tempC": cpu.get("tempC")},
        "ram": {"percent": mem.get("percent", mem.get("usedPercent")), "usedGb": mem.get("usedGb"),
                "totalGb": mem.get("totalGb")},
        "gpu": ({"name": gpu.get("name"), "percent": gpu.get("utilPercent"), "tempC": gpu.get("tempC")}
                if gpu else None),
        "gpus": gpu_rows(stats),
        "tempC": stats.get("tempC"),
        "disk": disk,
        "net": _net_rate(),
    }


# ----------------------------------------------------------------- probes
_probe_lock = threading.Lock()
_probe_cache: Dict[str, tuple[float, Dict[str, Any]]] = {}


def probe(url: str, token: str = "", *, timeout: float = DEFAULT_TIMEOUT,
          allow_loopback: bool = False, path: str = "/api/health") -> Dict[str, Any]:
    """One bounded GET of ``url + path``; never raises."""
    started = time.monotonic()
    result: Dict[str, Any] = {"state": "offline", "latencyMs": None, "checkedAt": int(time.time() * 1000)}
    headers = {"Accept": "application/json", "User-Agent": "Lantern-machine-probe"}
    if token:
        headers["Authorization"] = "Bearer " + token
    try:
        reply = outbound.request(url, "GET", path, headers=headers, timeout=timeout,
                                 allow_loopback=allow_loopback, max_body=MAX_BODY)
    except (OSError, http.client.HTTPException) as exc:
        result["error"] = type(exc).__name__
        return result
    result["latencyMs"] = int((time.monotonic() - started) * 1000)
    if reply.status in (401, 403):
        result["state"] = "auth"
    elif 300 <= reply.status < 400:
        result["state"], result["error"] = "error", "redirect not followed"
    elif reply.status == 200 and not reply.truncated:
        try:
            data = json.loads(reply.body.decode("utf-8"))
            result["state"], result["data"] = "online", data if isinstance(data, dict) else {}
        except ValueError:
            result["state"], result["error"] = "error", "not a Lantern health response"
    else:
        result["state"], result["error"] = "error", f"http {reply.status}"
    return result


def probe_cached(key: str, url: str, token: str, **kwargs: Any) -> Dict[str, Any]:
    """Probe, but reuse a result younger than MIN_PROBE_INTERVAL (shared by tabs)."""
    now = time.monotonic()
    with _probe_lock:
        hit = _probe_cache.get(key)
        if hit and now - hit[0] < MIN_PROBE_INTERVAL:
            return hit[1]
    result = probe(url, token, **kwargs)
    result["access"] = "none" if result["state"] != "online" else "paired" if token else "trusted"
    data = result.get("data")
    if data and data.get("gpu") and "gpus" not in data:
        # A machine on an older build reports one GPU without VRAM here.
        full = probe(url, token, **dict(kwargs, path="/api/sysstats")).get("data")
        if full:
            data["gpus"] = gpu_rows(full)
    with _probe_lock:
        _probe_cache[key] = (time.monotonic(), result)
    return result


def probe_all(machines: List[Dict[str, Any]], token_for, *, timeout: float = DEFAULT_TIMEOUT,
              allow_loopback: bool = False) -> List[Dict[str, Any]]:
    """Probe machines in parallel; one slow/offline machine never delays the rest."""
    if not machines:
        return []
    with ThreadPoolExecutor(max_workers=min(16, len(machines)), thread_name_prefix="machine-probe") as pool:
        futures = [(m, pool.submit(probe_cached, m["id"] + "|" + m["url"], m["url"], token_for(m["id"]),
                                   timeout=timeout, allow_loopback=allow_loopback)) for m in machines]
        out = []
        for machine, future in futures:
            out.append(dict(future.result(), id=machine["id"]))
        return out
