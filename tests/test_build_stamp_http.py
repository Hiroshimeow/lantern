"""REG-BUILD-STAMP-NO-STALE-INDEX: index HTML is no-store and shows build.

A heuristically cached index page pins old versioned assets, so a fixed
build looks unchanged ('sao van vay'). HTML/JSON must be no-store and the
status bar must show the running build stamp.
"""
import socket, subprocess, sys, tempfile, time, unittest, urllib.request
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]

class BuildStampHttpTest(unittest.TestCase):
    def test_index_no_store_and_build_stamp(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "files"; root.mkdir()
            (root / "a.txt").write_text("x")
            with socket.socket() as sk:
                sk.bind(("127.0.0.1", 0)); port = sk.getsockname()[1]
            proc = subprocess.Popen(
                [sys.executable, str(ROOT / "main.py"), "--root", str(root),
                 "--port", str(port), "--host", "127.0.0.1",
                 "--cache-dir", str(Path(tmp) / "cache"),
                 "--config", str(Path(tmp) / "machine.yaml")],
                cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                base = f"http://127.0.0.1:{port}"
                body = None; headers = None
                for _ in range(50):
                    try:
                        with urllib.request.urlopen(base + "/", timeout=5) as r:
                            body = r.read().decode("utf-8", "ignore"); headers = r.headers
                        break
                    except Exception:
                        time.sleep(0.2)
                self.assertIsNotNone(body)
                self.assertEqual(headers.get("Cache-Control"), "no-store")
                self.assertIn('id="buildStamp"', body)
                self.assertRegex(body, r"build [0-9a-f]{7}|build dev")
                with urllib.request.urlopen(base + "/api/info", timeout=5) as r:
                    self.assertEqual(r.headers.get("Cache-Control"), "no-store")
            finally:
                proc.terminate()
                try: proc.wait(timeout=10)
                except Exception: proc.kill()

if __name__ == "__main__":
    unittest.main()
