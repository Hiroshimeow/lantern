from __future__ import annotations

import json
import threading
import unittest

from lantern.agent.runtime.pending_requests import PendingRequestRegistry
from lantern.agent.runtime.runtime import PiRuntime


class _Stream:
    def __init__(self, on_write=None, error: BaseException | None = None) -> None:
        self.on_write = on_write
        self.error = error
        self.frames: list[str] = []
        self.flushes = 0
        self.written = threading.Event()

    def write(self, frame: str) -> int:
        if self.error is not None:
            raise self.error
        self.frames.append(frame)
        self.written.set()
        if self.on_write is not None:
            self.on_write(json.loads(frame))
        return len(frame)

    def flush(self) -> None:
        self.flushes += 1


class _Process:
    def __init__(self, stdin=None, poll_result=None) -> None:
        self.stdin = stdin
        self.poll_result = poll_result

    def poll(self):
        return self.poll_result


class _Supervisor:
    def __init__(self) -> None:
        self.calls: list[tuple[str, object]] = []
        self.spawned = _Process()

    def is_running(self, process) -> bool:
        self.calls.append(("is_running", process))
        return process is not None and process.poll() is None

    def hidden_startupinfo(self):
        self.calls.append(("hidden_startupinfo", None))
        return "hidden"

    def spawn(self, argv, *, cwd, env, startupinfo=None):
        self.calls.append(("spawn", (list(argv), cwd, dict(env), startupinfo)))
        return self.spawned

    def wait_for_early_exit(self, process, *, checks=8, interval=0.04):
        self.calls.append(("wait_for_early_exit", (process, checks, interval)))
        return process.poll()

    def stop(self, process, *, graceful_timeout=2.0, kill_timeout=1.0, kill_tree=True):
        self.calls.append(
            ("stop", (process, graceful_timeout, kill_timeout, kill_tree))
        )
        return 0


class PiRuntimeTests(unittest.TestCase):
    def test_empty_injected_pending_registry_is_preserved(self) -> None:
        registry = PendingRequestRegistry()

        runtime = PiRuntime(pending_requests=registry)

        self.assertIs(runtime.pending_requests, registry)
    def test_request_registers_before_send_and_claims_response(self) -> None:
        runtime: PiRuntime

        def reply(payload: dict) -> None:
            self.assertEqual(len(runtime.pending_requests), 1)
            self.assertTrue(
                runtime.claim_response(
                    {
                        "type": "response",
                        "id": payload["id"],
                        "success": True,
                        "data": "Tiếng Việt 日本語 😀",
                    }
                )
            )

        stream = _Stream(on_write=reply)
        runtime = PiRuntime(request_id_factory=lambda: "generated-id")

        response = runtime.request(
            _Process(stream),
            {"type": "get_state"},
            timeout=0.2,
        )

        self.assertEqual(response["id"], "generated-id")
        self.assertEqual(response["data"], "Tiếng Việt 日本語 😀")
        self.assertEqual(len(runtime.pending_requests), 0)
        self.assertEqual(stream.flushes, 1)
        self.assertEqual(json.loads(stream.frames[0])["id"], "generated-id")

    def test_request_preserves_explicit_id(self) -> None:
        runtime: PiRuntime

        def reply(payload: dict) -> None:
            runtime.claim_response(
                {"type": "response", "id": payload["id"], "success": True}
            )

        stream = _Stream(on_write=reply)
        runtime = PiRuntime(request_id_factory=lambda: "unused")

        response = runtime.request(
            _Process(stream),
            {"type": "get_state", "id": "caller-id"},
            timeout=0.2,
        )

        self.assertEqual(response["id"], "caller-id")
        self.assertEqual(json.loads(stream.frames[0])["id"], "caller-id")

    def test_timeout_removes_exact_pending_request(self) -> None:
        runtime = PiRuntime(request_id_factory=lambda: "timeout-id")

        with self.assertRaisesRegex(
            TimeoutError,
            "LanternBot runtime request timed out: get_state",
        ):
            runtime.request(
                _Process(_Stream()),
                {"type": "get_state"},
                timeout=0.01,
            )

        self.assertEqual(len(runtime.pending_requests), 0)
        self.assertFalse(
            runtime.claim_response(
                {"type": "response", "id": "timeout-id", "success": True}
            )
        )

    def test_send_failure_discards_registration(self) -> None:
        runtime = PiRuntime(request_id_factory=lambda: "broken-id")
        broken = BrokenPipeError("closed")

        with self.assertRaises(BrokenPipeError):
            runtime.request(
                _Process(_Stream(error=broken)),
                {"type": "get_state"},
                timeout=0.2,
            )

        self.assertEqual(len(runtime.pending_requests), 0)

    def test_fail_all_wakes_request_with_same_error(self) -> None:
        runtime = PiRuntime(request_id_factory=lambda: "wait-id")
        stream = _Stream()
        process = _Process(stream)
        captured: list[BaseException] = []

        def worker() -> None:
            try:
                runtime.request(
                    process,
                    {"type": "get_state"},
                    timeout=2.0,
                )
            except BaseException as exc:
                captured.append(exc)

        thread = threading.Thread(target=worker)
        thread.start()
        self.assertTrue(stream.written.wait(0.5))
        failure = RuntimeError("runtime exited")

        self.assertEqual(runtime.fail_all(failure), 1)
        thread.join(timeout=1)

        self.assertFalse(thread.is_alive())
        self.assertEqual(captured, [failure])
        self.assertEqual(len(runtime.pending_requests), 0)

    def test_decode_and_response_claiming_share_runtime_components(self) -> None:
        runtime = PiRuntime()
        pending = runtime.pending_requests.register("req-1")

        decoded = runtime.decode_line(
            '{"type":"response","id":"req-1","success":true}\n'
        )

        self.assertIsNotNone(decoded.event)
        self.assertTrue(runtime.claim_response(decoded.event or {}))
        self.assertTrue(pending.event.is_set())
        self.assertEqual(pending.response, decoded.event)

        warning = runtime.decode_line("{bad json\n")
        self.assertIsNone(warning.event)
        self.assertEqual(warning.warning_line, "{bad json")

    def test_try_send_delegates_best_effort_control_frames(self) -> None:
        runtime = PiRuntime()
        stream = _Stream()

        self.assertTrue(runtime.try_send(_Process(stream), {"type": "abort"}))
        self.assertFalse(runtime.try_send(None, {"type": "abort"}))
        self.assertEqual(json.loads(stream.frames[0]), {"type": "abort"})

    def test_process_lifecycle_methods_delegate_to_supervisor(self) -> None:
        supervisor = _Supervisor()
        runtime = PiRuntime(process_supervisor=supervisor)
        process = _Process(poll_result=None)

        self.assertTrue(runtime.is_running(process))
        self.assertEqual(runtime.hidden_startupinfo(), "hidden")
        spawned = runtime.spawn(
            ["pi", "--mode", "rpc"],
            cwd="C:/repo",
            env={"PYTHONUTF8": "1"},
            startupinfo="hidden",
        )
        self.assertIs(spawned, supervisor.spawned)
        self.assertIsNone(runtime.wait_for_early_exit(spawned))
        self.assertEqual(
            runtime.stop(
                spawned,
                graceful_timeout=1.5,
                kill_timeout=0.5,
                kill_tree=False,
            ),
            0,
        )
        self.assertEqual(
            [name for name, _value in supervisor.calls],
            [
                "is_running",
                "hidden_startupinfo",
                "spawn",
                "wait_for_early_exit",
                "stop",
            ],
        )


if __name__ == "__main__":
    unittest.main()
