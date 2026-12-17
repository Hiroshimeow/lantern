from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from lantern.config import AppConfig
from lantern.filesystem import FileService
from lantern.http.server import Handler, LanternHTTPServer


class _ListingApp:
    def __init__(self, config: AppConfig) -> None:
        self.config = config
        self.files = FileService(config, None)
        self.work = None
        self.terminal = None
        self.scm = None
        self.terminal_access = None
        self.bot = None
        self.ws = None
        self.static_dir = Path(__file__).resolve().parents[1] / "static"
        self._closed = False

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self.files.close()


class ListingHTTPTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="lantern-listing-http-")
        base = Path(self.temp.name)
        self.root = base / "root"
        self.root.mkdir()
        for index in range(45):
            (self.root / f"item-{index:03d}.txt").write_text(
                str(index), encoding="utf-8"
            )
        self.config = AppConfig(
            root=self.root,
            port=0,
            host="127.0.0.1",
            title="Listing HTTP Test",
            cache_dir=base / "cache",
            config_path=base / "config.yaml",
            terminal_enabled=False,
        )
        self.app = _ListingApp(self.config)
        self.server = LanternHTTPServer(("127.0.0.1", 0), Handler, self.app)
        self.thread = threading.Thread(
            target=self.server.serve_forever,
            name="lantern-listing-http",
            daemon=True,
        )
        self.thread.start()
        host, port = self.server.server_address[:2]
        self.base_url = f"http://{host}:{port}"

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.temp.cleanup()

    def post_json(
        self,
        route: str,
        payload: dict[str, object],
    ) -> tuple[int, dict[str, object]]:
        request = urllib.request.Request(
            self.base_url + route,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        try:
            response = urllib.request.urlopen(request, timeout=5)
        except urllib.error.HTTPError as exc:
            with exc:
                return exc.code, json.loads(exc.read().decode("utf-8"))
        with response:
            return response.status, json.loads(response.read().decode("utf-8"))

    def get_json(self, route: str) -> tuple[int, dict[str, object]]:
        request = urllib.request.Request(self.base_url + route, method="GET")
        try:
            response = urllib.request.urlopen(request, timeout=5)
        except urllib.error.HTTPError as exc:
            with exc:
                return exc.code, json.loads(exc.read().decode("utf-8"))
        with response:
            return response.status, json.loads(response.read().decode("utf-8"))

    def listing(self, **params: object) -> tuple[int, dict[str, object]]:
        query = urllib.parse.urlencode(params)
        return self.get_json("/api/list?" + query)

    def test_invalid_pagination_is_a_controlled_client_error(self) -> None:
        for params in (
            {"offset": "bad"},
            {"offset": -1},
            {"limit": "bad"},
            {"limit": 0},
            {"limit": 1001},
        ):
            with self.subTest(params=params):
                status, body = self.listing(**params)
                self.assertEqual(status, 400)
                self.assertIn("listing", str(body.get("error", "")).lower())

    def test_mutation_hint_invalidates_cached_parent_listing(self) -> None:
        status, first = self.listing(
            offset=0,
            limit=20,
            listing_meta=1,
            fresh=1,
        )
        self.assertEqual(status, 200)
        first_generation = first["listing"]["generation"]

        status, cached = self.listing(offset=0, limit=20, listing_meta=1)
        self.assertEqual(status, 200)
        self.assertTrue(cached["listing"]["cacheHit"])
        self.assertEqual(cached["listing"]["generation"], first_generation)

        status, created = self.post_json(
            "/api/mkdir",
            {"path": "", "name": "Unicode-\u65e5\u672c-#-&"},
        )
        self.assertEqual(status, 200)
        self.assertTrue(created.get("ok"))

        status, refreshed = self.listing(offset=0, limit=100, listing_meta=1)
        self.assertEqual(status, 200)
        self.assertFalse(refreshed["listing"]["cacheHit"])
        self.assertGreater(refreshed["listing"]["generation"], first_generation)
        self.assertIn(
            "Unicode-\u65e5\u672c-#-&",
            [item["name"] for item in refreshed["items"]],
        )

    def test_metadata_is_opt_in_and_pagination_reuses_one_generation(self) -> None:
        status, compatibility = self.listing(offset=0, limit=20)
        self.assertEqual(status, 200)
        self.assertNotIn("listing", compatibility)

        status, first = self.listing(
            offset=0,
            limit=20,
            listing_meta=1,
            fresh=1,
        )
        self.assertEqual(status, 200)
        first_meta = first.get("listing")
        self.assertIsInstance(first_meta, dict)
        self.assertFalse(first_meta["cacheHit"])
        self.assertIsInstance(first_meta["generation"], int)
        self.assertTrue(str(first_meta["freshness"]))
        self.assertEqual(first["nextOffset"], 20)
        self.assertTrue(first["hasMore"])

        status, second = self.listing(
            offset=first["nextOffset"],
            limit=20,
            listing_meta=1,
        )
        self.assertEqual(status, 200)
        second_meta = second["listing"]
        self.assertTrue(second_meta["cacheHit"])
        self.assertEqual(second_meta["generation"], first_meta["generation"])
        self.assertEqual(second_meta["freshness"], first_meta["freshness"])
        first_names = {item["name"] for item in first["items"]}
        second_names = {item["name"] for item in second["items"]}
        self.assertFalse(first_names & second_names)

        status, refreshed = self.listing(
            offset=0,
            limit=20,
            listing_meta=1,
            fresh=1,
        )
        self.assertEqual(status, 200)
        refreshed_meta = refreshed["listing"]
        self.assertFalse(refreshed_meta["cacheHit"])
        self.assertGreater(
            refreshed_meta["generation"], first_meta["generation"]
        )


if __name__ == "__main__":
    unittest.main()
