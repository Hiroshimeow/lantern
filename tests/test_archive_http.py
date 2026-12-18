"""Archive is a browser download: a form POST must return the zip bytes."""
from __future__ import annotations

import io
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

from lantern.config import AppConfig
from lantern.http.server import Handler, LanternHTTPServer
from tests.test_file_mutation_http import _MutationApp


class ArchiveHTTPTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="lantern-archive-")
        base = Path(self.temp.name)
        self.root = base / "root"
        self.root.mkdir()
        (self.root / "a.txt").write_text("alpha", encoding="utf-8")
        (self.root / "sub").mkdir()
        (self.root / "sub" / "b.txt").write_text("beta", encoding="utf-8")
        cfg = AppConfig(root=self.root, port=0, host="127.0.0.1", title="t",
                        cache_dir=base / "cache", config_path=base / "config.yaml",
                        terminal_enabled=False)
        self.app = _MutationApp(cfg)
        self.server = LanternHTTPServer(("127.0.0.1", 0), Handler, self.app)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        host, port = self.server.server_address[:2]
        self.url = f"http://{host}:{port}"
        self.origin = self.url

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.temp.cleanup()

    def post_form(self, route, payload, origin):
        data = urllib.parse.urlencode({"payload": json.dumps(payload)}).encode()
        req = urllib.request.Request(self.url + route, data=data, method="POST", headers={
            "Content-Type": "application/x-www-form-urlencoded", "Origin": origin})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, r.headers, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.headers, e.read()

    def test_form_post_returns_zip_with_content(self):
        status, headers, body = self.post_form("/api/archive", {"paths": ["a.txt", "sub"], "format": "zip"}, self.origin)
        self.assertEqual(status, 200, body[:200])
        self.assertIn("zip", headers.get("Content-Type", ""))
        self.assertIn("attachment", headers.get("Content-Disposition", ""))
        names = sorted(zipfile.ZipFile(io.BytesIO(body)).namelist())
        self.assertIn("a.txt", names)
        self.assertTrue(any(n.endswith("b.txt") for n in names), names)

    def test_foreign_origin_is_rejected(self):
        status, _, _ = self.post_form("/api/archive", {"paths": ["a.txt"], "format": "zip"}, "http://evil.example")
        self.assertEqual(status, 403)


if __name__ == "__main__":
    unittest.main()
