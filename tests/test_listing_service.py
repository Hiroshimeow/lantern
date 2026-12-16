from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from lantern.files.listing import ListingRequest, ListingService


class ListingServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="lantern-listing-")
        self.root = Path(self.temp.name)
        self.scans = 0

        def hidden(_parent: Path, name: str, **_kwargs: object) -> bool:
            return name.startswith(".")

        def classify(path: Path, is_dir: bool) -> str:
            if is_dir:
                return "folder"
            if path.suffix.casefold() == ".png":
                return "image"
            return path.suffix.lower().lstrip(".") or "file"

        def sort_key(
            name: str,
            is_dir: bool,
            stat_result: os.stat_result | None,
            sort_mode: str,
            path: Path,
        ) -> object:
            if sort_mode.startswith("mtime"):
                return getattr(stat_result, "st_mtime", 0.0)
            if sort_mode.startswith("size"):
                return -1 if is_dir else getattr(stat_result, "st_size", 0)
            if sort_mode.startswith("type"):
                return (classify(path, is_dir), path.suffix.casefold(), name.casefold())
            if sort_mode.startswith("ext"):
                return (path.suffix.casefold(), name.casefold())
            return name.casefold()

        def render(
            path: Path,
            name: str,
            stat_result: os.stat_result,
            is_dir: bool,
            _base_path: Path | None,
        ) -> dict[str, object]:
            return {
                "name": name,
                "rel": path.relative_to(self.root).as_posix(),
                "is_dir": is_dir,
                "size": 0 if is_dir else stat_result.st_size,
            }

        self.service = ListingService(
            root=self.root,
            should_hide=hidden,
            classify=classify,
            sort_key=sort_key,
            render_entry=render,
            max_snapshots=2,
        )

    def tearDown(self) -> None:
        self.temp.cleanup()

    def request(self, **overrides: object) -> ListingRequest:
        values: dict[str, object] = {
            "path": self.root,
            "offset": 0,
            "limit": 2,
            "sort_mode": "name-asc",
            "query": "",
            "folders_first": True,
            "show_hidden": False,
            "show_system": False,
            "media_filter": "",
        }
        values.update(overrides)
        return ListingRequest(**values)

    def test_second_page_reuses_sorted_snapshot_without_rescanning(self) -> None:
        for name in ("d.txt", "a.txt", "c.txt", "b.txt", "e.txt"):
            (self.root / name).write_text(name, encoding="utf-8")

        original = os.scandir

        def counted(path: object):
            self.scans += 1
            return original(path)

        with patch("lantern.files.listing.os.scandir", counted):
            first = self.service.list_page(self.request(offset=0))
            second = self.service.list_page(self.request(offset=first.next_offset))

        self.assertEqual([item["name"] for item in first.entries], ["a.txt", "b.txt"])
        self.assertEqual([item["name"] for item in second.entries], ["c.txt", "d.txt"])
        self.assertFalse(first.cache_hit)
        self.assertTrue(second.cache_hit)
        self.assertEqual(first.generation, second.generation)
        self.assertEqual(self.scans, 1)

    def test_metadata_sort_reuses_generation_until_explicit_invalidation(self) -> None:
        for name, size in (("small.bin", 1), ("medium.bin", 5), ("large.bin", 9)):
            (self.root / name).write_bytes(b"x" * size)

        first = self.service.list_page(
            self.request(limit=1, sort_mode="size-desc", folders_first=False)
        )
        second = self.service.list_page(
            self.request(
                offset=first.next_offset,
                limit=1,
                sort_mode="size-desc",
                folders_first=False,
            )
        )
        self.assertEqual([item["name"] for item in first.entries], ["large.bin"])
        self.assertEqual([item["name"] for item in second.entries], ["medium.bin"])
        self.assertTrue(second.cache_hit)
        self.assertEqual(first.generation, second.generation)

        (self.root / "small.bin").write_bytes(b"y" * 20)
        self.service.invalidate_path(self.root / "small.bin")
        refreshed = self.service.list_page(
            self.request(limit=1, sort_mode="size-desc", folders_first=False)
        )
        self.assertFalse(refreshed.cache_hit)
        self.assertGreater(refreshed.generation, first.generation)
        self.assertEqual([item["name"] for item in refreshed.entries], ["small.bin"])

    def test_external_create_changes_signature_and_rebuilds_snapshot(self) -> None:
        (self.root / "alpha.txt").write_text("a", encoding="utf-8")
        first = self.service.list_page(self.request(limit=20))
        (self.root / "beta.txt").write_text("b", encoding="utf-8")
        second = self.service.list_page(self.request(limit=20))

        self.assertEqual([item["name"] for item in first.entries], ["alpha.txt"])
        self.assertEqual(
            [item["name"] for item in second.entries],
            ["alpha.txt", "beta.txt"],
        )
        self.assertFalse(second.cache_hit)
        self.assertGreater(second.generation, first.generation)

    def test_disappearing_entry_repairs_page_cursor_without_duplicates(self) -> None:
        for name in ("a.txt", "b.txt", "c.txt", "d.txt"):
            (self.root / name).write_text(name, encoding="utf-8")
        deleted = False
        original_render = self.service.render_entry

        def render(*args: object, **kwargs: object):
            nonlocal deleted
            result = original_render(*args, **kwargs)
            if not deleted and result["name"] == "a.txt":
                deleted = True
                (self.root / "b.txt").unlink()
            return result

        self.service.render_entry = render
        first = self.service.list_page(self.request(offset=0))
        second = self.service.list_page(self.request(offset=first.next_offset))

        self.assertEqual([item["name"] for item in first.entries], ["a.txt", "c.txt"])
        self.assertEqual([item["name"] for item in second.entries], ["d.txt"])
        self.assertEqual(first.errors, 1)
        self.assertEqual(first.next_offset, 2)
        self.assertFalse(second.has_more)

    def test_unicode_query_hidden_filter_and_media_filter_are_exact(self) -> None:
        special_name = "\u0110\u1eb7c bi\u1ec7t #1 & 100%.txt"
        image_name = "\u1ea3nh \u65e5\u672c.png"
        (self.root / special_name).write_text("x", encoding="utf-8")
        (self.root / image_name).write_bytes(b"png")
        (self.root / ".secret.txt").write_text("hidden", encoding="utf-8")
        (self.root / "Folder").mkdir()

        unicode_page = self.service.list_page(
            self.request(limit=20, query="\u65e5\u672c", folders_first=False)
        )
        media_page = self.service.list_page(
            self.request(limit=20, media_filter="image")
        )

        self.assertEqual([item["name"] for item in unicode_page.entries], [image_name])
        self.assertEqual(
            [item["name"] for item in media_page.entries],
            ["Folder", image_name],
        )
        self.assertNotIn(".secret.txt", [item["name"] for item in media_page.entries])

    def test_lru_is_bounded_and_explicit_invalidation_covers_parent(self) -> None:
        first = self.root / "first"
        second = self.root / "second"
        third = self.root / "third"
        for folder in (first, second, third):
            folder.mkdir()
            (folder / "item.txt").write_text("x", encoding="utf-8")
            self.service.list_page(self.request(path=folder, limit=20))

        self.assertEqual(self.service.cache_size, 2)
        self.service.invalidate_path(second / "item.txt")
        page = self.service.list_page(self.request(path=second, limit=20))
        self.assertFalse(page.cache_hit)

    def test_rendered_page_cache_skips_rerender_and_invalidate_clears_it(self) -> None:
        for index in range(5):
            (self.root / f"item-{index}.txt").write_text("x", encoding="utf-8")
        renders = 0
        original = self.service.render_entry

        def counting_render(*args: object, **kwargs: object) -> dict[str, object]:
            nonlocal renders
            renders += 1
            return original(*args, **kwargs)  # type: ignore[arg-type]

        self.service.render_entry = counting_render  # type: ignore[method-assign]
        first = self.service.list_page(self.request(limit=3))
        after_first = renders
        second = self.service.list_page(self.request(limit=3))
        self.assertEqual(renders, after_first)
        self.assertTrue(second.cache_hit)
        self.assertEqual(
            [item["name"] for item in first.entries],
            [item["name"] for item in second.entries],
        )
        second.entries[0]["name"] = "mutated"
        third = self.service.list_page(self.request(limit=3))
        self.assertNotEqual(third.entries[0]["name"], "mutated")
        self.service.invalidate_path(self.root / "item-0.txt")
        self.service.list_page(self.request(limit=3))
        self.assertGreater(renders, after_first)


if __name__ == "__main__":
    unittest.main()
