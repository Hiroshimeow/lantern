from __future__ import annotations

import threading
import unittest
from pathlib import Path

from lantern.agent.turn import TurnController


class TurnControllerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.now = 100.0
        self.controller = TurnController(clock=lambda: self.now)

    def test_default_scope_is_explicit_and_concurrent_begin_has_one_winner(self) -> None:
        self.assertEqual(self.controller.default_scope, "local")
        barrier = threading.Barrier(3)
        outcomes: list[str] = []
        outcome_lock = threading.Lock()

        def start(session_id: str) -> None:
            barrier.wait()
            try:
                self.controller.begin(scope="local", session_id=session_id)
                outcome = f"ok:{session_id}"
            except RuntimeError:
                outcome = f"busy:{session_id}"
            with outcome_lock:
                outcomes.append(outcome)

        threads = [
            threading.Thread(target=start, args=("a",)),
            threading.Thread(target=start, args=("b",)),
        ]
        for thread in threads:
            thread.start()
        barrier.wait()
        for thread in threads:
            thread.join(timeout=2.0)

        self.assertEqual(sum(item.startswith("ok:") for item in outcomes), 1)
        self.assertEqual(sum(item.startswith("busy:") for item in outcomes), 1)
        self.assertTrue(self.controller.in_progress)

    def test_exactly_one_active_turn_and_identity_are_owned_per_runtime(self) -> None:
        session_file = Path("session.jsonl")
        admission = self.controller.admit_prompt(max_age=25.0)
        self.assertTrue(admission.allowed)
        self.assertFalse(admission.recovered)

        self.controller.begin(
            scope="local",
            session_id="session-a",
            session_file=session_file,
        )
        self.assertTrue(self.controller.in_progress)
        self.assertFalse(self.controller.streaming)
        self.assertEqual(self.controller.started_at, 100.0)
        self.assertEqual(self.controller.active_scope, "local")
        self.assertEqual(self.controller.active_session_id, "session-a")
        self.assertEqual(self.controller.active_session_file, session_file)

        with self.assertRaisesRegex(RuntimeError, "already completing"):
            self.controller.begin(scope="lan", session_id="session-b")

        other = TurnController(clock=lambda: self.now)
        other.begin(scope="lan", session_id="session-b")
        self.assertTrue(other.in_progress)
        self.assertEqual(other.active_session_id, "session-b")
        self.assertEqual(self.controller.active_session_id, "session-a")

    def test_admission_recovers_orphaned_and_stale_turns_but_blocks_live_stream(self) -> None:
        self.controller.in_progress = True
        orphan = self.controller.admit_prompt(max_age=25.0)
        self.assertTrue(orphan.allowed)
        self.assertTrue(orphan.recovered)
        self.assertEqual(orphan.reason, "orphaned_lock")
        self.assertFalse(self.controller.in_progress)

        self.controller.begin(scope="local", session_id="live")
        pre_stream = self.controller.admit_prompt(max_age=25.0)
        self.assertFalse(pre_stream.allowed)
        self.assertEqual(pre_stream.reason, "active_turn")

        self.controller.mark_streaming(True)
        blocked = self.controller.admit_prompt(max_age=25.0)
        self.assertFalse(blocked.allowed)
        self.assertFalse(blocked.recovered)
        self.assertEqual(blocked.reason, "active_turn")

        self.now = 126.0
        stale = self.controller.admit_prompt(max_age=25.0)
        self.assertTrue(stale.allowed)
        self.assertTrue(stale.recovered)
        self.assertEqual(stale.reason, "stale_turn")
        self.assertFalse(self.controller.busy)

    def test_steer_queue_is_fifo_claimed_only_when_idle_and_reset_is_explicit(self) -> None:
        first_size = self.controller.enqueue_steer({"message": "first"})
        second_size = self.controller.enqueue_steer({"message": "second"})
        self.assertEqual((first_size, second_size), (1, 2))

        self.controller.begin(scope="local", session_id="busy")
        self.assertIsNone(self.controller.claim_next_steer())
        self.controller.finish()

        first = self.controller.claim_next_steer()
        self.assertEqual(first, {"message": "first"})
        first["message"] = "changed"
        self.assertEqual(self.controller.queue_size, 1)
        self.assertEqual(self.controller.claim_next_steer(), {"message": "second"})

        self.controller.enqueue_steer({"message": "third"})
        self.controller.begin(scope="lan", session_id="reset-me")
        self.controller.mark_streaming(True)
        self.controller.reset(clear_queue=True, clear_identity=True)
        self.assertFalse(self.controller.busy)
        self.assertEqual(self.controller.queue_size, 0)
        self.assertEqual(self.controller.active_session_id, "")
        self.assertIsNone(self.controller.active_session_file)
        self.assertEqual(self.controller.active_scope, "local")

    def test_finish_preserves_queue_and_identity_until_finalization_cleanup(self) -> None:
        self.controller.begin(
            scope="lan",
            session_id="shared-session",
            session_file=Path("shared.jsonl"),
        )
        self.controller.enqueue_steer({"message": "next"})
        self.controller.mark_streaming(True)

        self.controller.finish(clear_identity=False)

        self.assertFalse(self.controller.busy)
        self.assertEqual(self.controller.queue_size, 1)
        self.assertEqual(self.controller.active_scope, "lan")
        self.assertEqual(self.controller.active_session_id, "shared-session")
        self.assertEqual(self.controller.started_at, 0.0)


if __name__ == "__main__":
    unittest.main()
