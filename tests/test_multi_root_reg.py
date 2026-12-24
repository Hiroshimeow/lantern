"""REG-MULTI-ROOT: two or more --root folders served by the real app.

Starts the real server in a temp dir with two roots (the second has a space in its
name) and checks the root page, per-root browsing, containment (resolved, source and
destination), cross-root copy/move, Markdown, search and the root page being read-only.
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

PANE = "6f1c2d3e-4b5a-4c6d-8e7f-0a1b2c3d4e5f"
ROOT = Path(__file__).resolve().parent.parent


class MultiRootTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="lantern-multi-", ignore_cleanup_errors=True)
        base = Path(cls.tmp.name)
        cls.one, cls.two = base / "Downloads", base / "Second Drive"
        (cls.one / "docs").mkdir(parents=True)
        (cls.two / "pics").mkdir(parents=True)
        (cls.one / "docs" / "a.md").write_text("# A\n\nalpha needle\n", encoding="utf-8")
        (cls.one / "note.txt").write_text("one\n", encoding="utf-8")
        (cls.two / "b.md").write_text("# B\n\nbeta\n", encoding="utf-8")
        (cls.two / "pics" / "needle.txt").write_text("two\n", encoding="utf-8")
        (base / "outside.txt").write_text("secret\n", encoding="utf-8")
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0)); cls.port = s.getsockname()[1]
        cls.base = f"http://127.0.0.1:{cls.port}"
        env = dict(os.environ, LANTERN_WORK_DIR=str(base / "work"), PYTHONIOENCODING="utf-8")
        env.pop("PYTHONHOME", None); env.pop("PYTHONPATH", None)
        py = ROOT / ".venv" / "Scripts" / "python.exe"
        cls.proc = subprocess.Popen(
            [str(py) if py.exists() else sys.executable, str(ROOT / "main.py"),
             "--root", str(cls.one), "--root", str(cls.two) + os.sep, "--root", str(cls.one),
             "--host", "127.0.0.1", "--port", str(cls.port),
             "--config", str(base / "c.yaml"), "--cache-dir", str(base / "cache")],
            cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        for _ in range(200):
            try:
                with urllib.request.urlopen(cls.base + "/api/info", timeout=.5):
                    break
            except OSError:
                if cls.proc.poll() is not None:
                    raise RuntimeError(cls.proc.stdout.read().decode("utf-8", "replace"))
                time.sleep(.1)
        else:
            raise RuntimeError("server did not start")

    @classmethod
    def tearDownClass(cls):
        cls.proc.kill()
        try:
            cls.proc.stdout.close()
        except Exception:
            pass
        cls.tmp.cleanup()

    def get(self, route, **q):
        url = self.base + route + ("?" + urllib.parse.urlencode(q) if q else "")
        try:
            with urllib.request.urlopen(url) as r:
                return r.status, json.loads(r.read() or b"{}") if "json" in r.headers.get("Content-Type", "") else r.read()
        except urllib.error.HTTPError as e:
            body = e.read()
            try:
                return e.code, json.loads(body)
            except ValueError:
                return e.code, body

    def post(self, route, data):
        req = urllib.request.Request(self.base + route, data=json.dumps(data).encode(),
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            body = e.read()
            try:
                return e.code, json.loads(body)
            except ValueError:
                return e.code, body

    def names(self, path="", **q):
        code, body = self.get("/api/list", path=path, **q)
        self.assertEqual(code, 200, body)
        return [(e["name"], e["rel"], e["is_dir"]) for e in body["items"]]

    def test_root_page_has_one_tile_per_root_and_duplicates_collapse(self):
        self.assertEqual(self.names(""), [("Downloads", "Downloads", True), ("Second Drive", "Second Drive", True)])

    def test_each_root_opens_and_paths_carry_the_root_name(self):
        one, two = self.names("Downloads"), self.names("Second Drive")
        self.assertIn(("docs", "Downloads/docs", True), one)
        self.assertTrue(all(r.startswith("Downloads/") for _n, r, _d in one))
        self.assertIn(("pics", "Second Drive/pics", True), two)
        self.assertIn(("b.md", "Second Drive/b.md", False), two)
        self.assertTrue(all(r.startswith("Second Drive/") for _n, r, _d in two))
        code, body = self.get("/Second%20Drive/b.md")
        self.assertEqual((code, bytes(body).strip()[:3]), (200, b"# B"))

    def test_unknown_root_and_parent_traversal_are_refused(self):
        for path in ("Nope", "Downloads/../outside.txt", "../outside.txt", "Downloads/..", "Second Drive/../Downloads"):
            code, _ = self.get("/api/list", path=path)
            self.assertIn(code, (400, 403, 404), path)
        code, body = self.get("/Downloads/%2e%2e/outside.txt")
        self.assertNotEqual(body, b"secret\n")

    def test_symlink_or_junction_leaving_a_root_is_refused(self):
        link = self.one / "escape"
        try:
            if os.name == "nt":
                import _winapi
                _winapi.CreateJunction(str(self.tmp.name), str(link))
            else:
                link.symlink_to(self.tmp.name, target_is_directory=True)
        except OSError:
            self.skipTest("cannot create a link here")
        try:
            code, _ = self.get("/api/list", path="Downloads/escape")
            self.assertIn(code, (400, 403, 404))
            code, body = self.get("/Downloads/escape/outside.txt")
            self.assertNotEqual(body, b"secret\n")
        finally:
            try:
                os.rmdir(link)
            except OSError:
                link.unlink()

    def test_reg_snapshot_nested_secondary_root_uses_exact_folder(self):
        nested = self.two / "snapshot-test"
        nested.mkdir()
        f = nested / "nested.md"
        f.write_text("nested unique\n", encoding="utf-8")
        code, body = self.get("/api/md/status", dir="Second Drive/snapshot-test")
        self.assertEqual(code, 200, body)
        self.assertEqual(body["status"]["Second Drive/snapshot-test/nested.md"], "new")
        code, body = self.post("/api/md/cache", {"path": "Second Drive/snapshot-test"})
        self.assertEqual(code, 200, body)
        self.assertEqual(body["dir"], "Second Drive/snapshot-test")
        self.assertEqual(body["created"], 1)
        code, body = self.get("/api/md/status", dir="Second Drive/snapshot-test")
        self.assertEqual(body["status"]["Second Drive/snapshot-test/nested.md"], "clean")

    def test_reg_cross_mount_link_does_not_alias_other_root(self):
        link = self.one / "cross-mount"
        try:
            if os.name == "nt":
                import _winapi
                _winapi.CreateJunction(str(self.two), str(link))
            else:
                link.symlink_to(self.two, target_is_directory=True)
        except OSError:
            self.skipTest("cannot create a link here")
        try:
            code, _ = self.get("/api/list", path="Downloads/cross-mount")
            self.assertIn(code, (400, 403, 404))
            code, _ = self.get("/api/work", p="Downloads/cross-mount/b.md", paneInstanceId=PANE)
            self.assertIn(code, (400, 403, 404))
            code, _ = self.get("/api/work", p="Second Drive/b.md", paneInstanceId=PANE)
            self.assertEqual(code, 200)
        finally:
            try:
                os.rmdir(link)
            except OSError:
                link.unlink()

    def test_root_page_is_read_only_and_roots_cannot_be_deleted_or_moved(self):
        self.assertEqual(self.post("/api/mkdir", {"path": "", "name": "x"})[0], 400)
        self.assertEqual(self.post("/api/newfile", {"path": "", "name": "x.txt"})[0], 400)
        self.assertEqual(self.post("/api/copy", {"paths": ["Downloads/note.txt"], "dest": ""})[0], 400)
        self.assertEqual(self.post("/api/move", {"paths": ["Downloads"], "dest": "Second Drive"})[0], 400)
        self.assertEqual(self.post("/api/rename", {"path": "Downloads", "name": "Z"})[0], 400)
        self.assertTrue(self.one.is_dir())

    def test_create_copy_move_across_roots_and_back(self):
        self.assertEqual(self.post("/api/mkdir", {"path": "Second Drive", "name": "made"})[0], 200)
        self.assertTrue((self.two / "made").is_dir())
        code, body = self.post("/api/copy", {"paths": ["Downloads/note.txt"], "dest": "Second Drive/made"})
        self.assertEqual(code, 200, body)
        self.assertEqual((self.two / "made" / "note.txt").read_text(), "one\n")
        self.assertTrue((self.one / "note.txt").is_file())
        code, body = self.post("/api/move", {"paths": ["Second Drive/made/note.txt"], "dest": "Downloads/docs"})
        self.assertEqual(code, 200, body)
        self.assertTrue((self.one / "docs" / "note.txt").is_file())
        self.assertFalse((self.two / "made" / "note.txt").exists())
        # destination outside every root is refused after resolving
        code, _ = self.post("/api/copy", {"paths": ["Downloads/docs/a.md"], "dest": "Downloads/../.."})
        self.assertIn(code, (400, 403))
        code, _ = self.post("/api/copy", {"paths": ["Downloads/../outside.txt"], "dest": "Downloads"})
        self.assertIn(code, (400, 403))

    def test_search_finds_files_in_every_root_from_the_root_page(self):
        rows = self.names("", q="needle", recursive_depth="8")
        rels = sorted(r for _n, r, _d in rows)
        self.assertEqual(rels, ["Second Drive/pics/needle.txt"])
        rows = self.names("Downloads", q="a.md", recursive_depth="8")
        self.assertIn("Downloads/docs/a.md", [r for _n, r, _d in rows])

    def test_tree_lists_roots_and_expands_each(self):
        code, body = self.get("/api/tree", path="")
        self.assertEqual(code, 200, body)
        self.assertEqual([c["rel"] for c in body["children"]], ["Downloads", "Second Drive"])
        code, body = self.get("/api/tree", path="Second Drive/pics", ancestors="1")
        self.assertEqual(code, 200, body)
        self.assertIn("Second Drive", body["nodes"])
        self.assertEqual([c["rel"] for c in body["nodes"]["Second Drive"]["children"] if c["rel"].endswith("pics")], ["Second Drive/pics"])

    def test_markdown_work_copy_and_save_per_root(self):
        for rel, root, text in (("Downloads/docs/a.md", self.one / "docs" / "a.md", "# A\n\nalpha needle\n"),
                                ("Second Drive/b.md", self.two / "b.md", "# B\n\nbeta\n")):
            code, state = self.get("/api/work", p=rel, paneInstanceId=PANE)
            self.assertEqual(code, 200, state)
            self.assertEqual(state["path"], rel)
            code, res = self.post("/api/work/write", {"path": rel, "content": text + "edited\n", "paneInstanceId": PANE,
                                                      "userDraft": True, "baseVersion": state.get("currentVersion") or state.get("realVersion"),
                                                      "expectHash": None})
            self.assertEqual(code, 200, res)
            code, res = self.post("/api/work/save", {"path": rel, "paneInstanceId": PANE})
            self.assertEqual(code, 200, res)
            self.assertEqual(root.read_text(), text + "edited\n")
        code, st = self.get("/api/md/status", dir="Second Drive")
        self.assertEqual(code, 200, st)
        self.assertIn("Second Drive/b.md", st["status"])
        code, _ = self.get("/api/work", p="Nope/x.md")
        self.assertIn(code, (400, 403, 404))

    def test_preview_page_carries_the_root_name_in_its_paths_and_links(self):
        (self.two / "links.md").write_text("# L\n\n[b](b.md) ![p](pics/needle.txt)\n", encoding="utf-8")
        code, body = self.get("/api/plugin/preview", p="Second Drive/links.md")
        self.assertEqual(code, 200)
        page = bytes(body).decode("utf-8")
        self.assertIn('data-path="Second Drive/links.md"', page)
        self.assertIn('href="/Second%20Drive/b.md"', page)
        self.assertNotIn('data-path="links.md"', page)

    def test_file_in_other_root_with_same_relative_name_gets_its_own_history(self):
        (self.one / "same.md").write_text("one\n", encoding="utf-8")
        (self.two / "same.md").write_text("two\n", encoding="utf-8")
        a = self.get("/api/work", p="Downloads/same.md", paneInstanceId="11111111-1111-4111-8111-111111111111")[1]
        b = self.get("/api/work", p="Second Drive/same.md", paneInstanceId="11111111-1111-4111-8111-111111111111")[1]
        self.assertNotEqual(a.get("identifier") or a["path"], b.get("identifier") or b["path"])
        self.assertIn("one", json.dumps(a)); self.assertIn("two", json.dumps(b))


if __name__ == "__main__":
    unittest.main()
