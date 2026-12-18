"""Run the Node unit tests of the browser base-path shim (P2/M7)."""
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class MachineBaseJs(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "node is required")
    def test_node_suite(self):
        result = subprocess.run(["node", "--test", str(ROOT / "tests" / "js" / "machine_base.test.js")],
                                capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stdout[-3000:] + result.stderr[-1000:])


if __name__ == "__main__":
    unittest.main()
