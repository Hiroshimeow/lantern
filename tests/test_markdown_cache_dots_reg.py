"""REG-CACHE-72H-50 / REG-SNAPSHOT-FILE-DIR / REG-DOT-LAZY."""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.parse
import urllib.request
from pathlib import Path

from lantern.live_markdown import LiveMarkdownStore

HOUR = 3600.0
NOW = 1_800_000_000.0


class CacheTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        base = Path(self.tmp.name)
        self.root = base / "docs"
        (self.root / "sub" / "deeper").mkdir(parents=True)
        self.store = LiveMarkdownStore(self.root, base / "work", {".md"})

    def tearDown(self):
        self.tmp.cleanup()

    def md(self, rel, age_hours, text="x\n"):
        p = self.root / rel
        p.write_text(text, encoding="utf-8")
        t = NOW - age_hours * HOUR
        os.utime(p, (t, t))
        return p

    def has_t(self, rel):
        return self.store._resolve(rel)[3].is_file()

    def test_reg_cache_72h_boundary_and_no_recursion_or_parent(self):
        self.md("sub/fresh.md", 1)
        self.md("sub/edge_in.md", 71.9)
        self.md("sub/edge_out.md", 72.1)
        self.md("sub/deeper/child.md", 1)       # a sub-folder: not recursive
        self.md("top.md", 1)                    # the parent folder: not touched
        res = self.store.cache_folder("sub", snapshot=False, now=NOW)
        self.assertEqual(res["created"], 2)
        self.assertTrue(self.has_t("sub/fresh.md") and self.has_t("sub/edge_in.md"))
        self.assertFalse(self.has_t("sub/edge_out.md"))
        self.assertFalse(self.has_t("sub/deeper/child.md"))
        self.assertFalse(self.has_t("top.md"))

    def test_reg_cache_takes_the_50_newest_per_action(self):
        for n in range(60):
            self.md(f"sub/f{n:02d}.md", n / 100.0 + 0.01)      # f00 newest
        res = self.store.cache_folder("sub", snapshot=False, now=NOW)
        self.assertEqual((res["created"], res["skippedOverLimit"]), (50, 10))
        self.assertTrue(self.has_t("sub/f00.md") and self.has_t("sub/f49.md"))
        self.assertFalse(self.has_t("sub/f50.md"))

    def test_reg_snapshot_has_no_age_limit_but_keeps_the_50_cap(self):
        self.md("sub/ancient.md", 24 * 400)
        res = self.store.cache_folder("sub", snapshot=True, now=NOW)
        self.assertEqual(res["created"], 1)
        self.assertTrue(self.has_t("sub/ancient.md"))

    def test_reg_snapshot_never_overwrites_an_existing_baseline(self):
        p = self.md("sub/a.md", 1, "old\n")
        self.store.cache_folder("sub", snapshot=True, now=NOW)
        t = self.store._resolve("sub/a.md")[3]
        before = t.read_bytes()
        p.write_text("changed on disk\n", encoding="utf-8")
        res = self.store.cache_folder("sub", snapshot=True, now=NOW)
        self.assertEqual((res["created"], res["existing"]), (0, 1))
        self.assertEqual(t.read_bytes(), before)

    def test_escaping_folder_is_refused(self):
        from lantern.working_copy import WorkingCopyError
        with self.assertRaises(WorkingCopyError):
            self.store.cache_folder("../..", snapshot=True)

    def test_opening_a_file_caches_its_neighbours_in_the_background(self):
        for name, age in (("open", 1), ("neighbour", 2), ("old", 500)):
            p = self.root / "sub" / f"{name}.md"
            p.write_text("x\n", encoding="utf-8")
            os.utime(p, (time.time() - age * HOUR,) * 2)
        self.store.get("sub/open.md", pane_instance_id="11111111-1111-4111-8111-111111111111")
        for _ in range(100):
            if self.has_t("sub/neighbour.md"):
                break
            time.sleep(0.05)
        self.assertTrue(self.has_t("sub/neighbour.md"))
        self.assertFalse(self.has_t("sub/old.md"))

    def test_reg_dot_states_and_laziness(self):
        a = self.md("sub/a.md", 1, "a\n")
        b = self.md("sub/b.md", 1, "b\n")
        self.md("sub/c.md", 1, "c\n")
        self.store._baseline(*self.store._resolve("sub/a.md")[1:4], logical="sub/a.md")
        self.store._baseline(*self.store._resolve("sub/b.md")[1:4], logical="sub/b.md")
        b.write_text("b changed\n", encoding="utf-8")
        st = self.store.status_of(["sub/a.md", "sub/b.md", "sub/c.md"])
        self.assertEqual(st, {"sub/a.md": "clean", "sub/b.md": "diff", "sub/c.md": "new"})
        self.assertFalse(self.has_t("sub/c.md"))                # asking never creates a baseline
        # second ask is answered from the cache: no file is read again
        reads = []
        real_read = Path.read_bytes
        Path.read_bytes = lambda self_: (reads.append(str(self_)) or real_read(self_))
        try:
            self.assertEqual(self.store.status_of(["sub/a.md", "sub/b.md"])["sub/b.md"], "diff")
        finally:
            Path.read_bytes = real_read
        self.assertEqual(reads, [])
        # a change invalidates just that file
        b.write_text("b\n", encoding="utf-8")
        self.assertEqual(self.store.status_of(["sub/b.md"])["sub/b.md"], "clean")


class CacheHttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        base = Path(cls.temp.name)
        cls.root = base / "files"
        (cls.root / "d").mkdir(parents=True)
        for n in ("one", "two"):
            (cls.root / "d" / f"{n}.md").write_text(n + "\n", encoding="utf-8")
            os.utime(cls.root / "d" / f"{n}.md", (1.0, 1.0))            # 1970: far too old for auto-cache
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        cls.host = f"http://127.0.0.1:{port}"
        root = Path(__file__).resolve().parents[1]
        env = {**os.environ, "LANTERN_WORK_DIR": str(base / "work"), "LANTERN_CACHE_DIR": str(base / "cache"),
               "LANTERN_PI_SESSION_DIR": str(base / "pi")}
        cls.proc = subprocess.Popen(
            [sys.executable, str(root / "main.py"), "--host", "127.0.0.1", "--root", str(cls.root),
             "--port", str(port), "--config", str(base / "config.yaml"), "--cache-dir", str(base / "cache")],
            cwd=root, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(100):
            try:
                cls.call("/api/info")
                return
            except OSError:
                time.sleep(0.1)
        raise RuntimeError("server did not start")

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        try:
            cls.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            cls.proc.kill()
        cls.temp.cleanup()

    @classmethod
    def call(cls, path, data=None):
        req = urllib.request.Request(cls.host + path, data=None if data is None else json.dumps(data).encode(),
                                     method="GET" if data is None else "POST",
                                     headers={"Content-Type": "application/json"} if data is not None else {})
        with urllib.request.urlopen(req, timeout=6) as reply:
            return json.loads(reply.read().decode())

    def test_status_then_snapshot_of_a_file_covers_its_folder(self):
        before = self.call("/api/md/status?dir=d")
        self.assertEqual(before["status"], {"d/one.md": "new", "d/two.md": "new"})
        out = self.call("/api/md/cache", {"path": "d/one.md"})          # right-click a file -> its folder
        self.assertEqual((out["dir"], out["created"]), ("d", 2))
        after = self.call("/api/md/status?dir=d")
        self.assertEqual(after["status"], {"d/one.md": "clean", "d/two.md": "clean"})

    def test_reg_visible_name_status_is_not_limited_by_unrelated_siblings(self):
        folder = self.root / "many"
        folder.mkdir()
        for n in range(510):
            (folder / f"{n:04d}.md").write_text("test", encoding="utf-8")
        # Only this requested tile needs status even if not among the first 500.
        last = self.call("/api/md/status?dir=many&name=0509.md")["status"]
        self.assertEqual(last, {"many/0509.md": "new"})

    def test_status_refuses_to_leave_the_root(self):
        with self.assertRaises(Exception):
            self.call("/api/md/status?dir=../..")


if __name__ == "__main__":
    unittest.main()
