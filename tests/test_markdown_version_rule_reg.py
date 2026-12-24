"""REG-VERSION-90 / REG-VERSION-EXTERNAL: sliding 90-second version rule."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from lantern.live_markdown import LiveMarkdownStore, VERSION_COALESCE_WINDOW_SEC


PANE = "11111111-1111-4111-8111-111111111111"


class VersionRule(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.docs = root / "docs"
        self.docs.mkdir()
        self.f = self.docs / "a.md"
        self.f.write_text("v0\n", encoding="utf-8")
        self.store = LiveMarkdownStore(self.docs, root / "work", {".md"})
        self.store.get("a.md", pane_instance_id=PANE)                       # creates baseline + initial version
        _l, _r, self.ident, _t = self.store._resolve("a.md")

    def tearDown(self):
        self.tmp.cleanup()

    def rec(self, text, ts):
        return self.store._record_version_snapshot(self.ident, text.encode(), ts=ts)

    def idx(self):
        return self.store._load_version_index(self.ident)

    def test_window_is_90_seconds(self):
        self.assertEqual(VERSION_COALESCE_WINDOW_SEC, 90.0)

    def test_changes_at_0_89_178_share_one_entry_and_268_opens_a_new_one(self):
        t0 = 10_000_000.0
        first = self.rec("v1\n", t0)                  # after initial -> new entry
        self.assertEqual(len(self.idx()), 2)
        a = self.rec("v2\n", t0 + 89)                 # 89 s after previous change
        b = self.rec("v3\n", t0 + 178)                # 89 s after *that* change (timer slid)
        self.assertEqual(len(self.idx()), 2)
        self.assertEqual(first["id"], a["id"])
        self.assertEqual(first["id"], b["id"])
        entry = self.idx()[-1]
        self.assertEqual(entry["timestamp"], t0 + 178)  # last-updated time kept
        self.assertEqual(entry["bytes"], len(b"v3\n"))
        self.rec("v4\n", t0 + 268)                    # 90 s idle -> new entry
        self.assertEqual(len(self.idx()), 3)
        self.assertNotEqual(self.idx()[-1]["id"], first["id"])

    def test_same_content_does_not_reset_the_timer(self):
        t0 = 20_000_000.0
        self.rec("v1\n", t0)
        self.rec("v1\n", t0 + 80)                     # save without change
        self.rec("v2\n", t0 + 100)                    # 100 s after the last *change*
        self.assertEqual(len(self.idx()), 3)

    def test_initial_entry_is_never_overwritten(self):
        initial_hash = self.idx()[0]["version"]
        self.rec("v1\n", self.idx()[0]["timestamp"] + 1)
        self.assertEqual(self.idx()[0]["version"], initial_hash)
        self.assertEqual(len(self.idx()), 2)

    def test_reg_restoring_initial_then_coalescing_keeps_initial(self):
        initial = self.idx()[0]
        initial_hash = initial["version"]
        t0 = initial["timestamp"] + 1
        original = self.f.read_bytes()
        self.rec("edited\n", t0)
        self.rec(original.decode("utf-8"), t0 + 1)
        self.rec("new edit\n", t0 + 2)
        self.assertTrue(any(e["id"] == initial["id"] and e["version"] == initial_hash
                            and e["isInitial"] for e in self.idx()))
        self.assertEqual((self.store._version_dir_for(self.ident) / f"{initial_hash}.md").read_bytes(), original)

    def test_reg_returning_to_old_content_coalesces_current_not_old_entry(self):
        t0 = self.idx()[0]["timestamp"] + 200
        older = self.rec("version B\n", t0)
        current = self.rec("version C\n", t0 + 100)
        restored = self.rec("version B\n", t0 + 105)
        self.assertEqual(restored["id"], current["id"])
        self.assertEqual(restored["timestamp"], t0 + 105)
        self.assertEqual(len(self.idx()), 3)
        self.assertEqual(self.idx()[1]["id"], older["id"])
        self.assertEqual(self.idx()[1]["timestamp"], t0)
        self.rec("version D\n", t0 + 106)
        self.assertEqual(len(self.idx()), 3)
        self.assertEqual(self.idx()[1]["version"], older["version"])
        blob = self.store._version_dir_for(self.ident) / f"{older['version']}.md"
        self.assertEqual(blob.read_bytes(), b"version B\n")

    def test_reg_returning_to_old_content_after_idle_opens_new_entry(self):
        t0 = self.idx()[0]["timestamp"] + 200
        b = self.rec("version B\n", t0)
        c = self.rec("version C\n", t0 + 100)
        d = self.rec("version B\n", t0 + 200)
        self.assertEqual(len(self.idx()), 4)
        self.assertNotIn(d["id"], (b["id"], c["id"]))
        self.assertEqual(d["timestamp"], t0 + 200)
        self.assertEqual(self.idx()[1]["id"], b["id"])

    def test_author_does_not_matter_external_change_seen_on_read(self):
        # Another program rewrites the file twice, 10 s apart, then once 200 s later.
        base = 30_000_000.0
        for text, ts in (("ext1\n", base), ("ext2\n", base + 10), ("ext3\n", base + 210)):
            self.f.write_text(text, encoding="utf-8")
            os.utime(self.f, (ts, ts))
            self.store.get("a.md", pane_instance_id=PANE)
        entries = self.idx()
        self.assertEqual(len(entries), 3)             # initial, ext1+ext2 merged, ext3
        versions = [self.store._version_dir_for(self.ident) / f"{e['version']}.md" for e in entries]
        self.assertEqual(versions[1].read_text(encoding="utf-8"), "ext2\n")
        self.assertEqual(versions[2].read_text(encoding="utf-8"), "ext3\n")


if __name__ == "__main__":
    unittest.main()
