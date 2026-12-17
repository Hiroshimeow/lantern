"""Composition layer for Pi process, transport, protocol, and request state."""
from __future__ import annotations

from typing import Any, Callable, Mapping, Optional, Sequence
from uuid import uuid4

from .event_decoder import DecodedPiLine, PiEventDecoder
from .pending_requests import PendingRequestRegistry
from .process_supervisor import PiProcessSupervisor
from .transport import PiTransport


class PiRuntime:
    """Coordinate low-level Pi runtime components without owning product policy.

    Retry decisions, session repair, model policy, turn state, and UI events stay
    in the Lantern agent facade. This class owns the mechanics shared by those
    policies: process lifecycle delegation, JSONL transport/decoding, and exact
    request/response correlation.
    """

    def __init__(
        self,
        *,
        process_supervisor: Optional[PiProcessSupervisor] = None,
        transport: Optional[PiTransport] = None,
        pending_requests: Optional[PendingRequestRegistry] = None,
        event_decoder: Optional[PiEventDecoder] = None,
        request_id_factory: Optional[Callable[[], str]] = None,
    ) -> None:
        self.process_supervisor = (
            process_supervisor if process_supervisor is not None else PiProcessSupervisor()
        )
        self.transport = transport if transport is not None else PiTransport()
        self.pending_requests = (
            pending_requests if pending_requests is not None else PendingRequestRegistry()
        )
        self.event_decoder = (
            event_decoder if event_decoder is not None else PiEventDecoder()
        )
        self._request_id_factory = request_id_factory or (lambda: uuid4().hex)

    def request(
        self,
        process: Any,
        command: Mapping[str, Any],
        *,
        timeout: float,
    ) -> dict[str, Any]:
        """Send one RPC request and wait for its exact terminal outcome."""
        payload = dict(command)
        request_id = str(payload.get("id") or self._request_id_factory())
        if not request_id:
            raise ValueError("request id is required")
        payload["id"] = request_id
        pending = self.pending_requests.register(request_id)
        try:
            self.transport.send(process, payload)
        except Exception:
            self.pending_requests.discard(request_id)
            raise

        wait = max(0.0, float(timeout))
        if not pending.event.wait(wait):
            if self.pending_requests.expire(request_id, pending):
                raise TimeoutError(
                    f"LanternBot runtime request timed out: {payload.get('type')}"
                )
            # Completion won the deadline race. Registry completion signals the
            # waiter under its lock, so this cannot wait on an unowned request.
            pending.event.wait()

        if pending.error is not None:
            raise pending.error
        response = pending.response or {}
        if response.get("success") is False:
            raise RuntimeError(
                str(
                    response.get("error")
                    or f"LanternBot runtime failed: {payload.get('type')}"
                )
            )
        return response

    def try_send(self, process: Any, payload: Mapping[str, Any]) -> bool:
        return self.transport.try_send(process, payload)

    def decode_line(self, raw: str) -> DecodedPiLine:
        return self.event_decoder.decode_line(raw)

    def claim_response(self, event: dict[str, Any]) -> bool:
        request_id = self.event_decoder.response_id(event)
        return bool(
            request_id and self.pending_requests.resolve(request_id, event)
        )

    def extract_stream_deltas(self, event: dict[str, Any]) -> tuple[str, str]:
        return self.event_decoder.extract_stream_deltas(event)

    def fail_all(self, error: BaseException) -> int:
        return self.pending_requests.fail_all(error)

    def is_running(self, process: Any) -> bool:
        return self.process_supervisor.is_running(process)

    def hidden_startupinfo(self) -> Any:
        return self.process_supervisor.hidden_startupinfo()

    def spawn(
        self,
        argv: Sequence[str],
        *,
        cwd: str,
        env: Mapping[str, str],
        startupinfo: Any = None,
    ) -> Any:
        return self.process_supervisor.spawn(
            argv,
            cwd=cwd,
            env=env,
            startupinfo=startupinfo,
        )

    def wait_for_early_exit(
        self,
        process: Any,
        *,
        checks: int = 8,
        interval: float = 0.04,
    ) -> Optional[int]:
        return self.process_supervisor.wait_for_early_exit(
            process,
            checks=checks,
            interval=interval,
        )

    def stop(
        self,
        process: Any,
        *,
        graceful_timeout: float = 2.0,
        kill_timeout: float = 1.0,
        kill_tree: bool = True,
    ) -> Optional[int]:
        return self.process_supervisor.stop(
            process,
            graceful_timeout=graceful_timeout,
            kill_timeout=kill_timeout,
            kill_tree=kill_tree,
        )
