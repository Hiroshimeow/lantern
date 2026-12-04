"""Serialized JSONL writes to a Pi RPC process."""
from __future__ import annotations

import json
import threading
from typing import Any, Mapping, Optional


class PiTransport:
    """Own Pi stdin framing and write serialization.

    Process creation and shutdown deliberately remain outside this class. The
    transport accepts the current process for each send so a supervisor can be
    introduced without coupling transport state to process lifecycle.
    """

    def __init__(self, write_lock: Optional[threading.Lock] = None) -> None:
        self._write_lock = write_lock or threading.Lock()

    @staticmethod
    def encode(payload: Mapping[str, Any]) -> str:
        """Encode one compact UTF-8-safe JSONL frame."""
        return json.dumps(
            dict(payload),
            ensure_ascii=False,
            separators=(",", ":"),
        ) + "\n"

    def send(self, process: Any, payload: Mapping[str, Any]) -> None:
        """Write one complete frame or raise to the request owner."""
        stream = getattr(process, "stdin", None) if process is not None else None
        if stream is None:
            raise RuntimeError("LanternBot runtime stdin unavailable")
        frame = self.encode(payload)
        with self._write_lock:
            stream.write(frame)
            stream.flush()

    def try_send(self, process: Any, payload: Mapping[str, Any]) -> bool:
        """Best-effort send for control frames that expect no response."""
        try:
            self.send(process, payload)
            return True
        except Exception:
            return False