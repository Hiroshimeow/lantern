"""Frozen black-box behavior captured from original lan_drive.py at fb06c40.

Do not rewrite the oracle when refactoring main.py. Recording requires an
explicit --record-legacy argument, and only reads the original entrypoint.
"""
from __future__ import annotations

import hashlib
import json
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
ORACLE = ROOT / "tests" / "fixtures" / "foundation_http_oracle.json"
PANE = "11111111-1111-4111-8111-111111111111"


def probe(entry: Path):
    with tempfile.TemporaryDirectory(prefix="lantern-foundation-oracle-") as tmp:
        root = Path(tmp) / "files"
        root.mkdir()
        (root / "doc.md").write_bytes(b"# Test heading\n\nOriginal body.\n")
        (root / "note.txt").write_bytes(b"File bytes 0123456789.")
        with socket.socket() as sk:
            sk.bind(("127.0.0.1", 0))
            port = sk.getsockname()[1]
        cmd = [sys.executable, str(entry), "--root", str(root), "--port", str(port),
               "--host", "127.0.0.1", "--cache-dir", str(Path(tmp) / "cache"),
               "--config", str(Path(tmp) / "machine.yaml")]
        process = subprocess.Popen(cmd, cwd=ROOT, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL)
        base = f"http://127.0.0.1:{port}"
        def request(method, target, data=None, headers=None):
            payload = None if data is None else json.dumps(data).encode("utf-8")
            rh = dict(headers or {})
            if payload is not None:
                rh["Content-Type"] = "application/json"
            req = urllib.request.Request(base + target, data=payload, headers=rh,
                                         method=method)
            try:
                response = urllib.request.urlopen(req, timeout=5)
            except urllib.error.HTTPError as error:
                response = error
            with response:
                body = response.read()
                return {
                    "status": response.status,
                    "content_type": response.headers.get("Content-Type", ""),
                    "accept_ranges": response.headers.get("Accept-Ranges", ""),
                    "cache_control": response.headers.get("Cache-Control", ""),
                    "body": body,
                }
        try:
            for _ in range(120):
                try:
                    candidate = request("GET", "/api/info")
                    if candidate["status"] == 200:
                        break
                except (OSError, TimeoutError):
                    if process.poll() is not None:
                        raise AssertionError(f"App exited unexpectedly: {process.returncode}")
                    time.sleep(.1)
            else:
                raise AssertionError("App failed to bind test port")
            record = {}
            for name, endpoint in (
                ("info", "/api/info"), ("terminal_auth", "/api/terminal/auth"),
                ("plugin_info", "/api/plugin/info"),
                ("list", "/api/list?p=/"),
                ("work", "/api/work?p=doc.md&paneInstanceId=" + PANE),
                ("md_document", "/api/md/document?p=doc.md"),
                ("plugin_preview", "/api/plugin/preview?p=doc.md"),
                ("browse", "/"),
                ("direct_file", "/note.txt"),
                ("range_file", "/note.txt"),
                ("chat_asset", "/static/chatbot.js"),
                ("missing", "/file-missing.txt"),
            ):
                headers = {"Range": "bytes=3-7"} if name == "range_file" else {}
                item = request("GET", endpoint, headers=headers)
                if item["status"] >= 500:
                    raise AssertionError(f"{name}: " + item["body"][:1200].decode("utf-8", "replace"))
                rep = {
                    "status": item["status"],
                    "content_type": item["content_type"],
                    "accept_ranges": item["accept_ranges"],
                    "cache_control": item["cache_control"],
                }
                if name in ("direct_file", "range_file", "chat_asset"):
                    rep["sha256"] = hashlib.sha256(item["body"]).hexdigest()
                if name in ("info", "terminal_auth", "plugin_info", "list", "work", "md_document"):
                    data = json.loads(item["body"])
                    rep["top_keys"] = sorted(data)
                    if name == "info":
                        rep["app"] = data["app"]
                        rep["defaults"] = data["defaults"]
                        rep["terminal"] = data["terminal"]
                        rep["plugin_enabled"] = data["plugin"]["enabled"]
                    elif name == "list":
                        rep["items_names"] = sorted(x.get("name") for x in data.get("items", []))
                    elif name == "work":
                        rep["state"] = data.get("state")
                        rep["content"] = (data.get("work") or data.get("saved") or {}).get("content")
                    elif name == "md_document":
                        rep["content"] = data.get("content")
                if name in ("browse", "plugin_preview"):
                    rep["has_chat_script"] = b"/static/chatbot.js" in item["body"]
                record[name] = rep
            first = request("GET", "/api/work?p=doc.md&paneInstanceId=" + PANE)
            state = json.loads(first["body"])
            before = b"# Test heading\n\nOriginal body.\n"
            edited = "# Test heading\n\nUpdated body.\n"
            written = request("POST", "/api/work/write", {
                "path": "doc.md", "content": edited, "baseVersion": state["saved"]["version"],
                "expectHash": state.get("work", {}).get("hash") if state.get("work") else None,
                "userDraft": True, "paneInstanceId": PANE,
            })
            record["write"] = {
                "status": written["status"],
                "top_keys": sorted(json.loads(written["body"])),
                "disk_updated": (root / "doc.md").read_text(encoding="utf-8") == edited,
            }
            current = json.loads(request("GET", "/api/work?p=doc.md&paneInstanceId=" + PANE)["body"])
            record["before_accept"] = {
                "state": current["state"],
                "md_temp_unchanged": current["saved"]["content"].encode("utf-8") == before,
            }
            saved = request("POST", "/api/work/save", {
                "path": "doc.md",
                "expectHash": json.loads(written["body"])["hash"],
                "expectSavedVersion": current["saved"]["version"],
                "paneInstanceId": PANE,
            })
            after = json.loads(request("GET", "/api/work?p=doc.md&paneInstanceId=" + PANE)["body"])
            record["accept"] = {
                "status": saved["status"],
                "top_keys": sorted(json.loads(saved["body"])),
                "state": after["state"],
                "saved_updated": after["saved"]["content"] == edited,
            }
            return record
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)


class AppHttpContractTests(unittest.TestCase):
    def test_refactor_matches_frozen_legacy_server_oracle(self):
        import os
        expected = json.loads(ORACLE.read_text(encoding="utf-8"))
        if "info" in expected and "terminal" in expected["info"]:
            expected["info"]["terminal"]["pty"] = "conpty" if os.name == "nt" else "pty"
        got = probe(ROOT / "main.py")
        # The frozen 2026-11-22 oracle predates the intentional 2026-12-04
        # chatbot.js commit (819fd2c), the 2026-12-17 Esc-close commit
        # (5d4db49) the 2026-12-18 bot-above-status-bar change and the
        # 2026-12-18 integration (bot push/status + relay unlock popup) and
        # the 2026-12-19 in-page dialogs and the 2026-12-22 pane-scoped Markdown diff read
        # and the 2026-12-24 phone-dense Lanbot (class on the "Context is OFF" hint);
        # preserve the historical observation.
        frozen_chat_hash = "b38fde99881fb14126fcd83225ce2b27eded3c5049bcfc3566eba9a324ed2de0"
        committed_chat_hash = "36ea14f6f22cd71e69ca93cbc999221d10072c618852053611f77884a7c343d9"
        self.assertEqual(expected["chat_asset"]["sha256"], frozen_chat_hash)
        # Normalize CRLF checkouts (Windows) to the committed LF bytes.
        raw_chat_bytes = (ROOT / "static" / "chatbot.js").read_bytes()
        served_chat_hash = hashlib.sha256(raw_chat_bytes).hexdigest()
        chat_bytes = raw_chat_bytes.replace(b"\r\n", b"\n")
        self.assertEqual(hashlib.sha256(chat_bytes).hexdigest(), committed_chat_hash)
        # Intentional 2026-12-17 change: HTML/JSON are no-store so a cached
        # index cannot pin old assets; oracle predates it.
        for _k in ("info", "plugin_info", "list", "work", "md_document", "browse", "plugin_preview"):
            if _k in expected:
                expected[_k]["cache_control"] = "no-store"
        # Intentional 2026-12-18 relay wiring: terminal auth also reports
        # access role/scopes so the popup can take the full password.
        if "terminal_auth" in expected:
            expected["terminal_auth"]["top_keys"] = sorted(
                set(expected["terminal_auth"]["top_keys"]) | {
                    "accessRole", "accessScopes", "fullPasswordConfigured",
                    "accessLockEngaged"})
        # Intentional 2026-12-21 one save function: every /api/work call names a pane;
        # typing stages a draft (the file changes on Save) and Save answers with the full
        # pane state, merge clusters included.
        pane_keys = ["currentVersion", "live", "merge", "ok", "paneInstanceId", "path", "realContent",
                     "realPath", "realVersion", "saved", "state", "tempPath", "turnActive",
                     "userDraft", "work"]
        expected["work"]["top_keys"] = pane_keys
        expected["write"] = {**expected["write"], "disk_updated": False, "top_keys": [
            "baseVersion", "currentVersion", "hasConflict", "hash", "mergedContent", "ok",
            "paneInstanceId", "path", "realVersion", "state", "updatedAt", "userDraft"]}
        expected["accept"]["top_keys"] = sorted(set(pane_keys) | {
            "bytes", "conflicts", "resolved", "version", "written"})
        for key in expected:
            with self.subTest(key=key):
                if key == "chat_asset":
                    self.assertEqual(got.get(key), {**expected[key], "sha256": served_chat_hash})
                else:
                    self.assertEqual(got.get(key), expected[key])


if __name__ == "__main__":
    unittest.main()
