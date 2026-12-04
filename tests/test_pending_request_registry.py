from __future__ import annotations

import threading
import unittest

from lantern.agent.runtime.pending_requests import PendingRequestRegistry


class PendingRequestRegistryTests(unittest.TestCase):
    def test_response_resolves_exact_registered_request(self) -> None:
        registry = PendingRequestRegistry()
        pending = registry.register("req-1")

        self.assertTrue(registry.resolve("req-1", {"type": "response", "id": "req-1"}))
        self.assertTrue(pending.event.wait(0.1))
        self.assertEqual(pending.response, {"type": "response", "id": "req-1"})
        self.assertIsNone(pending.error)
        self.assertEqual(len(registry), 0)

    def test_unknown_or_late_response_is_not_claimed(self) -> None:
        registry = PendingRequestRegistry()
        self.assertFalse(registry.resolve("missing", {"id": "missing"}))

        pending = registry.register("req-1")
        self.assertIs(registry.discard("req-1"), pending)
        self.assertFalse(registry.resolve("req-1", {"id": "req-1"}))
        self.assertFalse(pending.event.is_set())

    def test_duplicate_request_id_is_rejected(self) -> None:
        registry = PendingRequestRegistry()
        registry.register("same")
        with self.assertRaises(ValueError):
            registry.register("same")

    def test_timeout_expire_only_claims_the_registered_waiter(self) -> None:
        registry = PendingRequestRegistry()
        pending = registry.register("req-1")

        self.assertFalse(registry.expire("req-1", registry.register("req-2")))
        self.assertTrue(registry.expire("req-1", pending))
        self.assertFalse(registry.resolve("req-1", {"id": "req-1"}))
        self.assertFalse(pending.event.is_set())

    def test_response_claimed_at_timeout_boundary_is_already_signaled(self) -> None:
        registry = PendingRequestRegistry()
        pending = registry.register("req-1")

        self.assertTrue(registry.resolve("req-1", {"id": "req-1"}))
        self.assertFalse(registry.expire("req-1", pending))
        self.assertTrue(pending.event.is_set())
        self.assertEqual(pending.response, {"id": "req-1"})

    def test_fail_all_is_atomic_and_wakes_every_waiter(self) -> None:
        registry = PendingRequestRegistry()
        pending = [registry.register(f"req-{idx}") for idx in range(8)]
        failure = RuntimeError("runtime exited")

        self.assertEqual(registry.fail_all(failure), len(pending))
        self.assertEqual(len(registry), 0)
        for item in pending:
            self.assertTrue(item.event.wait(0.1))
            self.assertIs(item.error, failure)
            self.assertIsNone(item.response)

    def test_resolve_and_fail_race_completes_once(self) -> None:
        for iteration in range(100):
            registry = PendingRequestRegistry()
            pending = registry.register(f"req-{iteration}")
            start = threading.Barrier(3)
            outcomes: list[tuple[str, object]] = []
            outcomes_lock = threading.Lock()

            def resolve() -> None:
                start.wait()
                result = registry.resolve(
                    f"req-{iteration}",
                    {"type": "response", "id": f"req-{iteration}"},
                )
                with outcomes_lock:
                    outcomes.append(("resolve", result))

            failure = RuntimeError("closed")

            def fail() -> None:
                start.wait()
                result = registry.fail_all(failure)
                with outcomes_lock:
                    outcomes.append(("fail", result))

            threads = [threading.Thread(target=resolve), threading.Thread(target=fail)]
            for thread in threads:
                thread.start()
            start.wait()
            for thread in threads:
                thread.join(timeout=2)
                self.assertFalse(thread.is_alive())

            self.assertTrue(pending.event.wait(0.1))
            self.assertEqual(len(registry), 0)
            completed = int(pending.response is not None) + int(pending.error is not None)
            self.assertEqual(completed, 1, outcomes)
            self.assertEqual(
                int(dict(outcomes)["resolve"] is True) + int(dict(outcomes)["fail"] == 1),
                1,
                outcomes,
            )


if __name__ == "__main__":
    unittest.main()
