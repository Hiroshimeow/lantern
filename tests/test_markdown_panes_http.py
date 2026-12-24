"""HTTP-level Spec005 pane draft isolation against disposable Lantern."""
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

ROOT = Path(__file__).resolve().parents[1]
A = "11111111-1111-4111-8111-111111111111"
B = "22222222-2222-4222-8222-222222222222"


class MarkdownPanesHTTPTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        base = Path(cls.temp.name)
        cls.root = base / "files"
        cls.root.mkdir()
        (cls.root / "concurrent.md").write_text("# Baseline\n", encoding="utf-8")
        (cls.root / "patch.md").write_text("# Title\n", encoding="utf-8")
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        cls.host = f"http://127.0.0.1:{port}"
        env = {**os.environ, "LANTERN_WORK_DIR": str(base / "work"),
               "LANTERN_CACHE_DIR": str(base / "cache"),
               "LANTERN_PI_SESSION_DIR": str(base / "pi")}
        cls.proc = subprocess.Popen(
            [sys.executable, str(ROOT / "main.py"), "--host", "127.0.0.1",
             "--root", str(cls.root), "--port", str(port),
             "--config", str(base / "config.yaml"), "--cache-dir", str(base / "cache")],
            cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        for _ in range(100):
            try:
                cls.get("/api/info")
                return
            except (OSError, TimeoutError):
                if cls.proc.poll() is not None:
                    break
                time.sleep(0.1)
        cls.tearDownClass()
        raise RuntimeError("isolated Lantern did not start")

    @classmethod
    def tearDownClass(cls):
        if hasattr(cls, "proc"):
            cls.proc.terminate()
            try:
                cls.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                cls.proc.kill()
                cls.proc.wait(timeout=5)
        if hasattr(cls, "temp"):
            cls.temp.cleanup()

    @classmethod
    def request(cls, path, data=None):
        request = urllib.request.Request(
            cls.host + path, data=None if data is None else json.dumps(data).encode(),
            method="GET" if data is None else "POST",
            headers={} if data is None else {"Content-Type": "application/json"},
        )
        try:
            reply = urllib.request.urlopen(request, timeout=6)
        except urllib.error.HTTPError as exc:
            reply = exc
        with reply:
            return reply.status, json.loads(reply.read().decode())

    @classmethod
    def get(cls, path):
        code, body = cls.request(path)
        if code != 200:
            raise AssertionError(f"GET {path}: {code} {body}")
        return body

    def state(self, doc, pane=None):
        path = "/api/work?p=" + urllib.parse.quote(doc)
        if pane is not None:
            path += "&paneInstanceId=" + urllib.parse.quote(pane)
        return self.get(path)

    def test_pane_http_save_conflict_and_draft_discard_isolated(self):
        doc = "concurrent.md"
        base = self.state(doc, A)
        original = (self.root / doc).read_bytes()
        for pane, text in [(A, "# Editor A\n"), (B, "# Editor B\n")]:
            code, body = self.request("/api/work/write", {
                "path": doc, "content": text, "baseVersion": base["realVersion"],
                "expectHash": None, "userDraft": True, "paneInstanceId": pane})
            self.assertEqual(code, 200, body)
        self.assertEqual((self.root / doc).read_bytes(), original)
        draft_a = self.state(doc, A)["userDraft"]
        draft_b = self.state(doc, B)["userDraft"]
        self.assertEqual(draft_a["content"].replace("\r\n","\n"), "# Editor A\n")
        self.assertEqual(draft_b["content"].replace("\r\n","\n"), "# Editor B\n")
        code, body = self.request("/api/work/save", {
            "path": doc, "expectHash": draft_a["hash"],
            "expectSavedVersion": base["saved"]["version"], "paneInstanceId": A})
        self.assertEqual(code, 200, body)
        self.assertEqual((self.root / doc).read_text(encoding="utf-8"), "# Editor A\n")
        code, body = self.request("/api/work/save", {
            "path": doc, "expectHash": draft_b["hash"],
            "expectSavedVersion": base["saved"]["version"], "paneInstanceId": B})
        # Owner decision (Dec 2026): Save merges instead of refusing.  Owner 2026-12-20: it never
        # overwrites newer accepted text, so B's edit of the line A already saved is a conflict:
        # the file keeps A's text and B's text stays in its draft.
        self.assertEqual(code, 200, body)
        self.assertEqual(len(body["conflicts"]), 1)
        self.assertEqual((self.root / doc).read_text(encoding="utf-8"), "# Editor A\n")
        self.assertEqual(self.state(doc, B)["userDraft"]["content"].replace("\r\n","\n"), "# Editor B\n")
        # A typed nothing since its own save, so its draft holds exactly the file.
        self.assertEqual(self.state(doc, A)["userDraft"]["content"].replace("\r\n","\n"), "# Editor A\n")
        code, body = self.request("/api/work/discard", {
            "path": doc, "expectHash": self.state(doc, B)["userDraft"]["hash"], "paneInstanceId": B})
        self.assertEqual(code, 200, body)
        # Discard drops B's text only; the file is not touched.
        self.assertEqual((self.root / doc).read_text(encoding="utf-8"), "# Editor A\n")

    def test_patch_and_invalid_identity_cannot_write_disk(self):
        doc = "patch.md"
        before = (self.root / doc).read_bytes()
        base = self.state(doc, A)
        code, body = self.request("/api/work/patch",{
            "path": doc,"paneInstanceId": A,"userDraft":True,
            "baseVersion":base["realVersion"],"expectHash":base["realVersion"],
            "patches":[{"from":{"line":1,"column":2},"to":{"line":1,"column":7},
                        "expected":"Title","insert":"Updated"}]})
        self.assertEqual(code, 200, body)
        self.assertEqual(self.state(doc, A)["userDraft"]["content"].replace("\r\n","\n"), "# Updated\n")
        self.assertEqual((self.root / doc).read_bytes(), before)
        code, error = self.request("/api/work/write",{
            "path":doc,"paneInstanceId":"../evil","userDraft":True,
            "baseVersion":base["realVersion"],"content":"hacked"})
        self.assertEqual(code, 400, error)
        self.assertEqual((self.root / doc).read_bytes(), before)
        self.assertIsNone(self.state(doc, B).get("userDraft"))   # the rejected identity left no draft anywhere


    def test_pane_hunk_accept_cas_and_other_pane_survival(self):
        # Per-chunk save goes through /api/work/save with a scope (accept-hunk is removed).
        doc = "hunk.md"
        (self.root / doc).write_bytes(b"one\ntwo\nthree\nfour\n")
        state = self.state(doc, A)
        drafts = {}
        for pane, text in ((A, "ONE\ntwo\nthree\nFOUR\n"), (B, "one\nTWO\nthree\nfour\n")):
            code, staged = self.request("/api/work/write", {
                "path": doc, "content": text, "userDraft": True,
                "paneInstanceId": pane, "baseVersion": state["realVersion"], "expectHash": None})
            self.assertEqual(code, 200, staged)
            drafts[pane] = staged
        ids = [c["id"] for c in self.state(doc, A)["merge"]]
        code, result = self.request("/api/work/save", {
            "path": doc, "paneInstanceId": A, "expectHash": drafts[A]["hash"], "scope": [ids[0]]})
        self.assertEqual(code, 200, result)
        self.assertEqual((self.root / doc).read_bytes(), b"ONE\ntwo\nthree\nfour\n")
        self.assertEqual(self.state(doc, A)["userDraft"]["content"], "ONE\ntwo\nthree\nFOUR\n")
        self.assertEqual(self.state(doc, B)["userDraft"]["content"], "one\nTWO\nthree\nfour\n")
        code, refused = self.request("/api/work/save", {
            "path": doc, "paneInstanceId": A, "scope": "not-a-list"})
        self.assertEqual(code, 400, refused)
        code, refused = self.request("/api/work/save", {
            "path": doc, "paneInstanceId": A, "choices": {"x": "Z"}})
        self.assertEqual(code, 400, refused)
        self.assertEqual((self.root / doc).read_bytes(), b"ONE\ntwo\nthree\nfour\n")
        req = urllib.request.Request(self.host + "/api/work/accept-hunk", data=b"{}",
                                     headers={"Content-Type": "application/json"})
        with self.assertRaises(urllib.error.HTTPError) as gone:
            urllib.request.urlopen(req)
        self.assertEqual(gone.exception.code, 404)


if __name__ == "__main__":
    unittest.main()
