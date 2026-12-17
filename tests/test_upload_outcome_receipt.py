from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import lantern.http.routes.files as files_routes

from lantern.http.routes.files import FilesRoutes


class UploadOutcomeReceiptTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="lantern-upload-outcome-")
        self.cache_dir = Path(self.temp.name) / "cache"
        self.routes = FilesRoutes()
        self.routes.app = SimpleNamespace(
            config=SimpleNamespace(cache_dir=self.cache_dir)
        )

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_writer_retries_transient_windows_replace_denial(self) -> None:
        upload_id = "receipt-replace"
        record = {
            "state": "publishing",
            "published": False,
            "aborted": False,
        }
        outcome_path = self.routes._outcome_path(upload_id)
        real_replace = files_routes.os.replace
        attempts = 0

        def transient_replace(source, destination):
            nonlocal attempts
            if Path(destination) == outcome_path:
                attempts += 1
                if attempts < 3:
                    raise PermissionError("simulated Windows sharing violation")
            return real_replace(source, destination)

        with patch.object(files_routes.os, "replace", side_effect=transient_replace):
            self.routes._write_upload_outcome(upload_id, record)

        self.assertEqual(attempts, 3)
        self.assertEqual(
            json.loads(outcome_path.read_text(encoding="utf-8")),
            record,
        )

    def test_writer_does_not_return_until_atomic_receipt_is_readable(self) -> None:
        upload_id = "receipt-readability"
        record = {
            "state": "publishing",
            "published": False,
            "aborted": False,
        }
        outcome_path = self.routes._outcome_path(upload_id)
        real_read_text = Path.read_text
        attempts = 0

        def transient_lock(path: Path, *args, **kwargs) -> str:
            nonlocal attempts
            if path == outcome_path:
                attempts += 1
                if attempts < 3:
                    raise PermissionError("simulated transient reader lock")
            return real_read_text(path, *args, **kwargs)

        with patch.object(Path, "read_text", transient_lock):
            self.routes._write_upload_outcome(upload_id, record)

        self.assertEqual(attempts, 3)
        self.assertEqual(
            json.loads(outcome_path.read_text(encoding="utf-8")),
            record,
        )


if __name__ == "__main__":
    unittest.main()
