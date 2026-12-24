"""REG-ROOT-CLI: repeatable --root parsing, normalisation and run-only override."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from lantern import config as cfg


class RootCliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        for n in ("Downloads", "Other", "a b"):
            (self.base / n).mkdir()
        self.yaml = self.base / "c.yaml"
        self.yaml.write_text('root: "' + str(self.base / "Other").replace("\\", "/") + '"\nport: 9\n', encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def _build(self, *roots):
        argv = ["--config", str(self.yaml)]
        for r in roots:
            argv += ["--root", str(r)]
        import sys
        old = sys.argv
        sys.argv = ["main.py", *argv]
        try:
            return cfg.build_config(cfg.parse_args())
        finally:
            sys.argv = old

    def test_no_root_keeps_yaml_root(self):
        c = self._build()
        self.assertEqual(c.root, (self.base / "Other").resolve())
        self.assertEqual(c.roots, ())

    def test_one_root_replaces_yaml_and_keeps_old_shape(self):
        c = self._build(self.base / "Downloads")
        self.assertEqual(c.root, (self.base / "Downloads").resolve())
        self.assertEqual(c.roots, ())

    def test_two_roots_replace_yaml_and_leave_yaml_untouched(self):
        before = self.yaml.read_text(encoding="utf-8")
        c = self._build(self.base / "Downloads", self.base / "a b")
        self.assertEqual(c.roots, ((self.base / "Downloads").resolve(), (self.base / "a b").resolve()))
        self.assertNotIn(self.base / "Other", c.roots)
        self.assertEqual(self.yaml.read_text(encoding="utf-8"), before)

    def test_duplicates_collapse_and_trailing_slash_or_quote_is_normalised(self):
        d = self.base / "Downloads"
        got = cfg.normalise_roots([str(d), str(d) + os.sep, '"' + str(d) + '"', str(d).upper() if os.name == "nt" else str(d)])
        self.assertEqual(got, [d.resolve()])

    def test_nested_roots_are_refused(self):
        with self.assertRaises(ValueError):
            cfg.normalise_roots([str(self.base), str(self.base / "Downloads")])

    def test_empty_root_is_refused(self):
        with self.assertRaises(ValueError):
            cfg.normalise_roots(["  "])

    @unittest.skipUnless(os.name == "nt", "drive roots are Windows only")
    def test_drive_labels_and_bare_drive(self):
        got = cfg.normalise_roots(["E:"])
        self.assertEqual(str(got[0]).upper(), "E:\\")
        self.assertEqual(cfg.root_labels([Path("C:/Users/admin/Downloads"), Path("E:/")]), ["Downloads", "E:"])

    def test_same_folder_name_gets_unique_labels(self):
        self.assertEqual(cfg.root_labels([Path("/x/Downloads"), Path("/y/downloads")]),
                         ["Downloads", "downloads (2)"])


class RootStartupTests(unittest.TestCase):
    def test_several_roots_start_and_every_root_is_served(self):
        # Owner 2026-12-20: multi-root is required; the old refusal is gone.
        from lantern import application
        with tempfile.TemporaryDirectory() as t:
            a, b = Path(t, "a"), Path(t, "b")
            a.mkdir(); b.mkdir()
            c = cfg.AppConfig(root=a, roots=(a, b), port=0, host="127.0.0.1", title="x",
                              cache_dir=Path(t, "cache"), config_path=Path(t, "c.yaml"))
            app = application.make_application(c)
            try:
                self.assertEqual(app.files.roots.labels, ("a", "b"))
                self.assertEqual(app.files.roots.roots, (a.resolve(), b.resolve()))
            finally:
                app.files.close()

    def test_missing_extra_root_is_reported(self):
        from lantern import application
        with tempfile.TemporaryDirectory() as t:
            a = Path(t, "a"); a.mkdir()
            c = cfg.AppConfig(root=a, roots=(a, Path(t, "gone")), port=0, host="127.0.0.1", title="x",
                              cache_dir=Path(t, "cache"), config_path=Path(t, "c.yaml"))
            with self.assertRaises(ValueError) as ctx:
                application.make_application(c)
            self.assertIn("does not exist", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
