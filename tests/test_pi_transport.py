from __future__ import annotations

import json
import threading
import time
import unittest

from lantern.agent.runtime.transport import PiTransport


class _Stream:
    def __init__(self) -> None:
        self.frames: list[str] = []
        self.flushes = 0
        self.active = 0
        self.max_active = 0
        self.guard = threading.Lock()

    def write(self, value: str) -> int:
        with self.guard:
            self.active += 1
            self.max_active = max(self.max_active, self.active)
        try:
            time.sleep(0.001)
            self.frames.append(value)
            return len(value)
        finally:
            with self.guard:
                self.active -= 1

    def flush(self) -> None:
        self.flushes += 1


class _BrokenStream:
    def write(self, value: str) -> int:
        raise BrokenPipeError("closed")

    def flush(self) -> None:
        raise AssertionError("flush must not run after write failure")


class _Process:
    def __init__(self, stdin) -> None:
        self.stdin = stdin


class PiTransportTests(unittest.TestCase):
    def test_encode_produces_one_compact_unicode_jsonl_frame(self) -> None:
        payload = {
            "type": "prompt",
            "text": "Tiếng Việt 日本語 😀",
            "path": "Thư mục/100% #?.md",
        }

        frame = PiTransport.encode(payload)

        self.assertTrue(frame.endswith("\n"))
        self.assertEqual(frame.count("\n"), 1)
        self.assertNotIn('\\u', frame)
        self.assertNotIn(': ', frame)
        self.assertEqual(json.loads(frame), payload)

    def test_send_writes_and_flushes_exactly_once(self) -> None:
        stream = _Stream()
        transport = PiTransport()

        transport.send(_Process(stream), {"type": "get_state", "id": "req-1"})

        self.assertEqual(stream.flushes, 1)
        self.assertEqual(len(stream.frames), 1)
        self.assertEqual(json.loads(stream.frames[0]), {"type": "get_state", "id": "req-1"})

    def test_send_fails_closed_when_process_or_stdin_is_unavailable(self) -> None:
        transport = PiTransport()
        for process in (None, _Process(None)):
            with self.subTest(process=process):
                with self.assertRaisesRegex(RuntimeError, "stdin unavailable"):
                    transport.send(process, {"type": "get_state"})

    def test_try_send_reports_unavailable_or_broken_stream(self) -> None:
        transport = PiTransport()
        self.assertFalse(transport.try_send(None, {"type": "abort"}))
        self.assertFalse(transport.try_send(_Process(None), {"type": "abort"}))
        self.assertFalse(transport.try_send(_Process(_BrokenStream()), {"type": "abort"}))

    def test_send_propagates_broken_pipe_to_request_owner(self) -> None:
        transport = PiTransport()
        with self.assertRaises(BrokenPipeError):
            transport.send(_Process(_BrokenStream()), {"type": "get_state"})

    def test_concurrent_frames_are_serialized_without_interleaving(self) -> None:
        stream = _Stream()
        transport = PiTransport()
        start = threading.Barrier(17)
        threads: list[threading.Thread] = []

        def worker(index: int) -> None:
            start.wait()
            transport.send(_Process(stream), {"type": "prompt", "index": index})

        for index in range(16):
            thread = threading.Thread(target=worker, args=(index,))
            threads.append(thread)
            thread.start()
        start.wait()
        for thread in threads:
            thread.join(timeout=2)
            self.assertFalse(thread.is_alive())

        self.assertEqual(stream.max_active, 1)
        self.assertEqual(stream.flushes, 16)
        self.assertEqual(
            {json.loads(frame)["index"] for frame in stream.frames},
            set(range(16)),
        )
        self.assertTrue(all(frame.endswith("\n") for frame in stream.frames))


if __name__ == "__main__":
    unittest.main()