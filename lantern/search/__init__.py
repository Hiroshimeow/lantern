"""Persistent metadata search for Lantern File Manager."""

from .index import (
    ReconcileResult,
    SQLiteMetadataIndex,
    SearchPage,
    normalize_search_text,
)
from .service import SearchIndexService
from .watcher import SearchIndexWatcher

__all__ = [
    "ReconcileResult",
    "SQLiteMetadataIndex",
    "SearchPage",
    "SearchIndexService",
    "SearchIndexWatcher",
    "normalize_search_text",
]
