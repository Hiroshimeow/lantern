from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from lantern.files import FileMutationService
from lantern.text_file import TextFileError


class FileMutationServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="lantern-file-mutations-")
        self.root = Path(self.temp.name)
        self.service = FileMutationService()

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_text_snapshot_and_save_require_exact_revision(self) -> None:
        target = self.root / "ghi ch\u00e9p \U0001f4dd.txt"
        target.write_bytes(b"\xef\xbb\xbfalpha\r\nbeta\r\n")
        before = self.service.read_text(target)

        saved = self.service.save_text(
            target,
            "alpha\ngamma\n",
            before["version"],
        )

        self.assertEqual(target.read_bytes(), b"\xef\xbb\xbfalpha\r\ngamma\r\n")
        self.assertNotEqual(saved["version"], before["version"])
        with self.assertRaises(TextFileError) as caught:
            self.service.save_text(target, "stale", before["version"])
        self.assertEqual(caught.exception.status, 409)
        self.assertEqual(target.read_bytes(), b"\xef\xbb\xbfalpha\r\ngamma\r\n")

    def test_create_file_and_directory_are_exclusive_and_unicode_safe(self) -> None:
        folder = self.root / "Th\u01b0 m\u1ee5c \u65e5\u672c"
        created_folder = self.service.create_directory(folder)
        self.assertEqual(created_folder, folder)
        self.assertTrue(folder.is_dir())
        with self.assertRaises(FileExistsError):
            self.service.create_directory(folder)

        target = folder / "t\u1eadp tin \U0001f4c4.txt"
        created_file = self.service.create_file(target)
        self.assertEqual(created_file, target)
        self.assertEqual(target.read_bytes(), b"")
        target.write_text("keep", encoding="utf-8")
        with self.assertRaises(FileExistsError):
            self.service.create_file(target)
        self.assertEqual(target.read_text(encoding="utf-8"), "keep")

    def test_case_only_and_unicode_rename_preserve_bytes(self) -> None:
        source = self.root / "B\u00e1o C\u00e1o \u65e5\u672c.TXT"
        source.write_bytes(b"payload")
        destination = self.root / "b\u00e1o c\u00e1o \u65e5\u672c.txt"

        result = self.service.rename(source, destination)

        self.assertEqual(result, destination)
        self.assertEqual(destination.read_bytes(), b"payload")
        self.assertIn(destination.name, [entry.name for entry in self.root.iterdir()])

    def test_rename_conflict_never_overwrites_destination(self) -> None:
        source = self.root / "source.txt"
        destination = self.root / "destination.txt"
        source.write_text("source", encoding="utf-8")
        destination.write_text("destination", encoding="utf-8")

        with self.assertRaises(FileExistsError):
            self.service.rename(source, destination)

        self.assertEqual(source.read_text(encoding="utf-8"), "source")
        self.assertEqual(destination.read_text(encoding="utf-8"), "destination")

    def test_case_only_second_step_failure_rolls_back_source(self) -> None:
        source = self.root / "Report.TXT"
        destination = self.root / "report.txt"
        source.write_text("original", encoding="utf-8")
        calls: list[tuple[Path, Path]] = []

        def replace(first: str | Path, second: str | Path) -> None:
            src = Path(first)
            dst = Path(second)
            calls.append((src, dst))
            if len(calls) == 2:
                raise OSError("simulated second-step failure")
            src.replace(dst)

        service = FileMutationService(replace=replace)
        with self.assertRaisesRegex(OSError, "second-step"):
            service.rename(source, destination)

        self.assertTrue(source.is_file())
        self.assertEqual(source.read_text(encoding="utf-8"), "original")
        self.assertFalse(any(p.name.startswith(".lantern-op-rename-") for p in self.root.iterdir()))


    def test_batch_rename_supports_swap_without_data_loss(self) -> None:
        first = self.root / "first.txt"
        second = self.root / "second.txt"
        first.write_text("FIRST", encoding="utf-8")
        second.write_text("SECOND", encoding="utf-8")

        renamed = self.service.batch_rename(
            [(first, second), (second, first)]
        )

        self.assertEqual(renamed, [(first, second), (second, first)])
        self.assertEqual(first.read_text(encoding="utf-8"), "SECOND")
        self.assertEqual(second.read_text(encoding="utf-8"), "FIRST")
        self.assertFalse(
            any(item.name.startswith(".lantern-op-rename-") for item in self.root.iterdir())
        )

    def test_batch_rename_commit_failure_rolls_back_every_source(self) -> None:
        first = self.root / "one.txt"
        second = self.root / "two.txt"
        first.write_text("ONE", encoding="utf-8")
        second.write_text("TWO", encoding="utf-8")
        calls = 0

        def replace(source: str | Path, destination: str | Path) -> None:
            nonlocal calls
            calls += 1
            if calls == 4:
                raise OSError("simulated batch commit failure")
            Path(source).replace(Path(destination))

        service = FileMutationService(replace=replace)
        with self.assertRaisesRegex(OSError, "batch commit"):
            service.batch_rename([(first, second), (second, first)])

        self.assertEqual(first.read_text(encoding="utf-8"), "ONE")
        self.assertEqual(second.read_text(encoding="utf-8"), "TWO")
        self.assertFalse(
            any(item.name.startswith(".lantern-op-rename-") for item in self.root.iterdir())
        )

    def test_batch_rename_rejects_duplicate_and_unplanned_targets(self) -> None:
        first = self.root / "one.txt"
        second = self.root / "two.txt"
        occupied = self.root / "occupied.txt"
        first.write_text("ONE", encoding="utf-8")
        second.write_text("TWO", encoding="utf-8")
        occupied.write_text("KEEP", encoding="utf-8")

        with self.assertRaisesRegex(ValueError, "duplicate target"):
            self.service.batch_rename(
                [(first, self.root / "same.txt"), (second, self.root / "same.txt")]
            )
        with self.assertRaises(FileExistsError):
            self.service.batch_rename([(first, occupied)])

        self.assertEqual(first.read_text(encoding="utf-8"), "ONE")
        self.assertEqual(second.read_text(encoding="utf-8"), "TWO")
        self.assertEqual(occupied.read_text(encoding="utf-8"), "KEEP")



if __name__ == "__main__":
    unittest.main()
