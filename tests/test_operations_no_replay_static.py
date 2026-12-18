"""REG-TOAST-STALE-REPLAY: reloading must not replay finished operations."""
import re
import unittest
from pathlib import Path

SRC = (Path(__file__).resolve().parents[1] / "static" / "gallery_operations.js").read_text(encoding="utf-8")


class OperationsNoReplayStatic(unittest.TestCase):
    def test_first_refresh_seeds_silently(self):
        self.assertRegex(SRC, r"const silent = !model\.seeded")
        self.assertRegex(SRC, r"forEach\(operation => upsert\(operation, silent\)\)")

    def test_silent_only_for_unknown_operations(self):
        # A completion of an operation this page already tracked must still fire.
        self.assertIn("if (silent && !previous) return;", SRC)
        # ...and the version is recorded before the early return, so it is not replayed later.
        self.assertLess(SRC.index("model.terminalVersions.set(operation.id, version);"),
                        SRC.index("if (silent && !previous) return;"))


if __name__ == "__main__":
    unittest.main()
