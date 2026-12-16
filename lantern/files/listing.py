"""Bounded directory listing, pagination and snapshot caching.

The service owns direct-folder browse semantics. Recursive/indexed search stays
in the search subsystem and calls the same entry renderer at the FileService
facade. Snapshots keep only stable lexical identity and sort metadata; page
materialization re-stats entries so stale rows cannot be published.
"""
from __future__ import annotations

import os
import stat as stat_module
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Callable, Optional, Sequence


@dataclass(frozen=True)
class ListingRequest:
    path: Path
    offset: int = 0
    limit: int = 220
    sort_mode: str = "name-asc"
    query: str = ""
    folders_first: bool = True
    show_hidden: Optional[bool] = None
    show_system: Optional[bool] = None
    media_filter: str = ""

    def normalized(self) -> "ListingRequest":
        media_filter = str(self.media_filter or "").strip().lower()
        if media_filter not in {"", "all", "media", "image", "video"}:
            media_filter = ""
        return replace(
            self,
            path=Path(self.path).resolve(strict=False),
            offset=max(0, int(self.offset or 0)),
            limit=max(1, int(self.limit or 1)),
            sort_mode=str(self.sort_mode or "name-asc").strip().lower(),
            query=str(self.query or "").strip(),
            folders_first=bool(self.folders_first),
            media_filter=media_filter,
        )


@dataclass(frozen=True)
class DirectoryPage:
    entries: list[dict[str, Any]]
    next_offset: int
    has_more: bool
    errors: int
    total: int
    generation: int
    cache_hit: bool
    freshness: str

    def as_legacy_tuple(self) -> tuple[list[dict[str, Any]], int, bool, int, int]:
        return self.entries, self.next_offset, self.has_more, self.errors, self.total


@dataclass(frozen=True)
class _DirectorySignature:
    mtime_ns: int
    ctime_ns: int
    size: int
    device: int
    inode: int

    @classmethod
    def read(cls, path: Path) -> "_DirectorySignature":
        stat_result = path.stat()
        return cls(
            mtime_ns=int(getattr(stat_result, "st_mtime_ns", 0)),
            ctime_ns=int(getattr(stat_result, "st_ctime_ns", 0)),
            size=int(getattr(stat_result, "st_size", 0)),
            device=int(getattr(stat_result, "st_dev", 0)),
            inode=int(getattr(stat_result, "st_ino", 0)),
        )

    def token(self) -> str:
        return ":".join(
            str(value)
            for value in (
                self.mtime_ns,
                self.ctime_ns,
                self.size,
                self.device,
                self.inode,
            )
        )


@dataclass(frozen=True)
class _SnapshotKey:
    folder: str
    sort_mode: str
    query_casefold: str
    folders_first: bool
    show_hidden: Optional[bool]
    show_system: Optional[bool]
    media_filter: str


@dataclass(frozen=True)
class _ListingRow:
    name: str
    is_dir: bool
    sort_key: Any
    lower_name: str


@dataclass(frozen=True)
class _RenderedPage:
    entries: tuple[dict[str, Any], ...]
    next_offset: int
    has_more: bool
    errors: int
    total: int
    stored_at: float


@dataclass(frozen=True)
class _DirectorySnapshot:
    key: _SnapshotKey
    signature: _DirectorySignature
    rows: tuple[_ListingRow, ...]
    generation: int
    scan_errors: int = 0


ShouldHide = Callable[..., bool]
Classify = Callable[[Path, bool], str]
SortKey = Callable[[str, bool, Optional[os.stat_result], str, Path], Any]
RenderEntry = Callable[[Path, str, os.stat_result, bool, Optional[Path]], dict[str, Any]]


class ListingService:
    """Create deterministic direct-folder pages with a bounded snapshot cache."""

    def __init__(
        self,
        *,
        root: Path,
        should_hide: ShouldHide,
        classify: Classify,
        sort_key: SortKey,
        render_entry: RenderEntry,
        max_snapshots: int = 64,
    ) -> None:
        self.root = Path(root).resolve(strict=False)
        self.should_hide = should_hide
        self.classify = classify
        self.sort_key = sort_key
        self.render_entry = render_entry
        self.max_snapshots = max(1, int(max_snapshots))
        self._lock = threading.RLock()
        self._generation = 0
        self._cache: "OrderedDict[_SnapshotKey, _DirectorySnapshot]" = OrderedDict()
        # Rendered pages are the expensive part (re-stat + entry dicts for
        # 220 rows). Cache them briefly, keyed by snapshot identity, so
        # back/forward navigation and multi-pane refreshes are near-free.
        # Directory signature + invalidate_* guard structure changes; the
        # short TTL bounds staleness of in-place file size/mtime edits.
        self._rendered: "OrderedDict[tuple, _RenderedPage]" = OrderedDict()
        self.rendered_ttl_seconds = 5.0
        self.max_rendered_pages = 128

    @property
    def cache_size(self) -> int:
        with self._lock:
            return len(self._cache)

    @staticmethod
    def _needs_stat_for_sort(sort_mode: str) -> bool:
        return sort_mode.startswith("mtime") or sort_mode.startswith("size")

    @classmethod
    def _cacheable(cls, sort_mode: str) -> bool:
        # Every page in one browse generation must share the same ordering,
        # including size/mtime sorts. File mutations and watcher hints
        # invalidate the snapshot, while explicit fresh requests start a new
        # generation. Re-scanning every metadata-sorted page would reintroduce
        # duplicates and gaps when entries change between offsets.
        return True

    @staticmethod
    def _matches_media_filter(kind: str, is_dir: bool, media_filter: str) -> bool:
        if not media_filter or media_filter == "all":
            return True
        if is_dir:
            return True
        if media_filter == "image":
            return kind == "image"
        if media_filter == "video":
            return kind == "video"
        if media_filter == "media":
            return kind in {"image", "video", "audio"}
        return True

    @staticmethod
    def _key_for(request: ListingRequest) -> _SnapshotKey:
        return _SnapshotKey(
            folder=str(request.path),
            sort_mode=request.sort_mode,
            query_casefold=request.query.casefold(),
            folders_first=request.folders_first,
            show_hidden=request.show_hidden,
            show_system=request.show_system,
            media_filter=request.media_filter,
        )

    def _next_generation(self) -> int:
        with self._lock:
            self._generation += 1
            return self._generation

    def _sort_rows(
        self,
        rows: list[_ListingRow],
        *,
        folders_first: bool,
        sort_mode: str,
    ) -> None:
        reverse = sort_mode.endswith("desc")

        def row_key(row: _ListingRow) -> Any:
            key = row.sort_key
            if folders_first:
                group = 0 if row.is_dir else 1
                if row.is_dir and sort_mode.startswith("size"):
                    key = row.lower_name
                return group, key, row.lower_name
            return key, row.lower_name

        rows.sort(key=row_key, reverse=reverse if not folders_first else False)
        if folders_first and reverse:
            directories = [row for row in rows if row.is_dir]
            files = [row for row in rows if not row.is_dir]
            directories.sort(key=lambda row: row_key(row)[1:], reverse=True)
            files.sort(key=lambda row: row_key(row)[1:], reverse=True)
            rows[:] = directories + files

    def _build_snapshot(
        self,
        request: ListingRequest,
        key: _SnapshotKey,
        signature: _DirectorySignature,
    ) -> _DirectorySnapshot:
        rows: list[_ListingRow] = []
        errors = 0
        needs_stat = self._needs_stat_for_sort(request.sort_mode)
        query_casefold = request.query.casefold()
        with os.scandir(request.path) as iterator:
            for entry in iterator:
                name = entry.name
                if self.should_hide(
                    request.path,
                    name,
                    show_hidden=request.show_hidden,
                    show_system=request.show_system,
                ):
                    continue
                if query_casefold and query_casefold not in name.casefold():
                    continue
                try:
                    is_dir = entry.is_dir(follow_symlinks=False)
                    path = request.path / name
                    kind = self.classify(path, is_dir)
                    if not self._matches_media_filter(kind, is_dir, request.media_filter):
                        continue
                    stat_result = entry.stat(follow_symlinks=False) if needs_stat else None
                    rows.append(
                        _ListingRow(
                            name=name,
                            is_dir=is_dir,
                            sort_key=self.sort_key(
                                name,
                                is_dir,
                                stat_result,
                                request.sort_mode,
                                path,
                            ),
                            lower_name=name.casefold(),
                        )
                    )
                except OSError:
                    errors += 1
        self._sort_rows(
            rows,
            folders_first=request.folders_first,
            sort_mode=request.sort_mode,
        )
        return _DirectorySnapshot(
            key=key,
            signature=signature,
            rows=tuple(rows),
            generation=self._next_generation(),
            scan_errors=errors,
        )

    def _remember(self, snapshot: _DirectorySnapshot) -> None:
        with self._lock:
            self._cache[snapshot.key] = snapshot
            self._cache.move_to_end(snapshot.key)
            while len(self._cache) > self.max_snapshots:
                self._cache.popitem(last=False)

    def _snapshot(self, request: ListingRequest) -> tuple[_DirectorySnapshot, bool]:
        signature = _DirectorySignature.read(request.path)
        key = self._key_for(request)
        if self._cacheable(request.sort_mode):
            with self._lock:
                cached = self._cache.get(key)
                if cached is not None and cached.signature == signature:
                    self._cache.move_to_end(key)
                    return cached, True
                if cached is not None:
                    self._cache.pop(key, None)
        snapshot = self._build_snapshot(request, key, signature)
        if self._cacheable(request.sort_mode):
            self._remember(snapshot)
        return snapshot, False

    def _repair_snapshot(
        self,
        snapshot: _DirectorySnapshot,
        rows: Sequence[_ListingRow],
        request: ListingRequest,
    ) -> _DirectorySnapshot:
        try:
            signature = _DirectorySignature.read(request.path)
        except OSError:
            self.invalidate_path(request.path)
            return replace(snapshot, rows=tuple(rows))
        repaired = replace(snapshot, signature=signature, rows=tuple(rows))
        if self._cacheable(request.sort_mode):
            self._remember(repaired)
        return repaired

    def list_page(self, request: ListingRequest) -> DirectoryPage:
        request = request.normalized()
        if not request.path.is_dir():
            raise NotADirectoryError(request.path)
        snapshot, cache_hit = self._snapshot(request)
        rendered_key = (
            snapshot.key,
            snapshot.signature.token(),
            snapshot.generation,
            request.offset,
            request.limit,
        )
        now = time.monotonic()
        with self._lock:
            rendered = self._rendered.get(rendered_key)
            if rendered is not None and now - rendered.stored_at <= self.rendered_ttl_seconds:
                self._rendered.move_to_end(rendered_key)
                return DirectoryPage(
                    entries=[dict(entry) for entry in rendered.entries],
                    next_offset=rendered.next_offset,
                    has_more=rendered.has_more,
                    errors=rendered.errors,
                    total=rendered.total,
                    generation=snapshot.generation,
                    cache_hit=True,
                    freshness=snapshot.signature.token(),
                )
            if rendered is not None:
                self._rendered.pop(rendered_key, None)
        rows = list(snapshot.rows)
        entries: list[dict[str, Any]] = []
        errors = snapshot.scan_errors
        cursor = min(request.offset, len(rows))
        stale_found = False

        while cursor < len(rows) and len(entries) < request.limit + 1:
            row = rows[cursor]
            path = request.path / row.name
            try:
                stat_result = os.lstat(path)
                if stat_module.S_ISLNK(stat_result.st_mode):
                    raise FileNotFoundError(path)
                is_dir = stat_module.S_ISDIR(stat_result.st_mode)
                if is_dir != row.is_dir:
                    raise FileNotFoundError(path)
                entries.append(
                    self.render_entry(
                        path,
                        row.name,
                        stat_result,
                        is_dir,
                        None,
                    )
                )
                cursor += 1
            except (OSError, ValueError):
                rows.pop(cursor)
                errors += 1
                stale_found = True

        if stale_found:
            snapshot = self._repair_snapshot(snapshot, rows, request)

        has_more = len(entries) > request.limit
        visible = entries[: request.limit]
        next_offset = min(len(rows), request.offset + len(visible))
        with self._lock:
            self._rendered[rendered_key] = _RenderedPage(
                entries=tuple(dict(entry) for entry in visible),
                next_offset=next_offset,
                has_more=has_more,
                errors=errors,
                total=len(rows),
                stored_at=time.monotonic(),
            )
            self._rendered.move_to_end(rendered_key)
            while len(self._rendered) > self.max_rendered_pages:
                self._rendered.popitem(last=False)
        return DirectoryPage(
            entries=visible,
            next_offset=next_offset,
            has_more=has_more,
            errors=errors,
            total=len(rows),
            generation=snapshot.generation,
            cache_hit=cache_hit,
            freshness=snapshot.signature.token(),
        )

    def invalidate_all(self) -> None:
        with self._lock:
            self._cache.clear()
            self._rendered.clear()

    def invalidate_path(self, path: Path) -> int:
        """Invalidate a changed path, its parent listing and cached subtree."""
        target = Path(path).resolve(strict=False)
        parent = target.parent
        removed = 0
        with self._lock:
            for key in list(self._cache):
                folder = Path(key.folder)
                affected = folder == target or folder == parent
                if not affected:
                    try:
                        folder.relative_to(target)
                        affected = True
                    except ValueError:
                        affected = False
                if affected:
                    self._cache.pop(key, None)
                    removed += 1
            if removed:
                self._rendered = OrderedDict(
                    (k, v) for k, v in self._rendered.items()
                    if k[0].folder not in {str(target), str(parent)}
                )
        return removed
