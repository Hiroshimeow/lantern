"""Persistent, incremental SQLite metadata search for Lantern File Manager.

The index stores exact logical paths separately from normalized search values.
Filesystem identity therefore remains case-sensitive where the host filesystem is
case-sensitive, while user queries use Unicode NFC plus casefold matching.
"""
from __future__ import annotations

import os
import sqlite3
import threading
import time
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Optional, Sequence


SCHEMA_VERSION = "1"

_HEAVY_HIDDEN_NAMES = {
    "node_modules",
    "__pycache__",
    ".git",
    ".venv",
    "venv",
    ".mypy_cache",
    ".pytest_cache",
}
_SYSTEM_NAMES = {
    "$recycle.bin",
    "system volume information",
    "recovery",
    "$winreagent",
    "$sysreset",
    "config.msi",
    "msocache",
    "pagefile.sys",
    "hiberfil.sys",
    "swapfile.sys",
    "dumpstack.log.tmp",
    "thumbs.db",
    "desktop.ini",
    "proc",
    "sys",
    "run",
    "dev",
}
_INTERNAL_PREFIXES = (
    ".lantern-uploading-",
    ".lantern-password-",
    ".lantern-op-",
)


def normalize_search_text(value: Any) -> str:
    """Normalize text for matching without changing filesystem identity."""
    return unicodedata.normalize("NFC", str(value or "")).casefold()


def _escape_like(value: str) -> str:
    """Escape SQLite LIKE metacharacters using '^' as the escape character."""
    return value.replace("^", "^^").replace("%", "^%").replace("_", "^_")


@dataclass(frozen=True)
class SearchPage:
    items: list[dict[str, Any]]
    total: int
    offset: int
    limit: int
    has_more: bool
    cancelled: bool = False
    ready: bool = False


@dataclass(frozen=True)
class ReconcileResult:
    completed: bool
    cancelled: bool
    scanned: int
    indexed: int
    removed: int
    errors: int
    generation: int
    duration_ms: float


class SQLiteMetadataIndex:
    """Persistent metadata index with cancellable reconciliation.

    One connection is shared behind an RLock. Filesystem traversal never holds
    that lock, and rows are committed in bounded batches so searches can run
    between batches during a long initial crawl.
    """

    def __init__(
        self,
        root: Path,
        database_path: Path,
        *,
        excluded_roots: Optional[Sequence[Path]] = None,
        batch_size: int = 512,
    ) -> None:
        self.root = Path(root).resolve(strict=False)
        self.database_path = Path(database_path).resolve(strict=False)
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self.batch_size = max(16, min(int(batch_size or 512), 4096))
        self._lock = threading.RLock()
        self._reconcile_lock = threading.RLock()
        self._closed = False
        self._conn: Optional[sqlite3.Connection] = None
        self.ready = False
        self.recovered_from_corruption = False
        self.excluded_roots = tuple(
            Path(path).resolve(strict=False) for path in (excluded_roots or ())
        )
        self._open_and_validate()

    # ------------------------------------------------------------------
    # SQLite lifecycle
    # ------------------------------------------------------------------
    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(
            self.database_path,
            timeout=10.0,
            check_same_thread=False,
        )
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA busy_timeout=10000")
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.execute("PRAGMA temp_store=MEMORY")
            return conn
        except BaseException:
            # A corrupt file can fail while applying the first PRAGMA, before
            # the connection is assigned to self._conn. Close it here so
            # Windows does not retain an unquarantinable file handle.
            conn.close()
            raise

    def _open_and_validate(self) -> None:
        existed = self.database_path.exists()
        try:
            self._conn = self._connect()
            if existed:
                result = self._conn.execute("PRAGMA quick_check").fetchone()
                if result is None or str(result[0]).lower() != "ok":
                    raise sqlite3.DatabaseError("SQLite quick_check failed")
        except sqlite3.DatabaseError:
            self._close_connection_only()
            self._quarantine_database()
            self.recovered_from_corruption = True
            self._conn = self._connect()
            existed = False

        if not existed:
            self._create_schema(reset=True)
            return

        try:
            metadata = self._metadata_map()
            if (
                metadata.get("schema_version") != SCHEMA_VERSION
                or metadata.get("root_path") != str(self.root)
            ):
                self._create_schema(reset=True)
                return
            self.ready = metadata.get("ready") == "1"
            # Validate that the expected table/columns are actually readable.
            self._connection().execute("SELECT logical_path FROM files LIMIT 1").fetchall()
        except sqlite3.DatabaseError:
            self._close_connection_only()
            self._quarantine_database()
            self.recovered_from_corruption = True
            self._conn = self._connect()
            self._create_schema(reset=True)

    def _quarantine_database(self) -> None:
        stamp = f"{time.time_ns()}"
        for suffix in ("", "-wal", "-shm"):
            source = Path(str(self.database_path) + suffix)
            if not source.exists():
                continue
            target = self.database_path.with_name(
                self.database_path.name + f".corrupt-{stamp}{suffix}"
            )
            try:
                os.replace(source, target)
            except OSError:
                # If a sidecar disappears between exists() and replace(), the
                # main database quarantine is still sufficient for recovery.
                if suffix == "":
                    raise

    def _create_schema(self, *, reset: bool) -> None:
        conn = self._connection()
        with self._lock:
            if reset:
                conn.executescript(
                    """
                    DROP TABLE IF EXISTS files;
                    DROP TABLE IF EXISTS metadata;
                    """
                )
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS metadata (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS files (
                    logical_path TEXT PRIMARY KEY,
                    parent_path TEXT NOT NULL,
                    name TEXT NOT NULL,
                    name_normalized TEXT NOT NULL,
                    path_normalized TEXT NOT NULL,
                    extension TEXT NOT NULL,
                    is_dir INTEGER NOT NULL,
                    size INTEGER NOT NULL,
                    mtime_ns INTEGER NOT NULL,
                    ctime_ns INTEGER NOT NULL,
                    identity_hint TEXT NOT NULL,
                    depth INTEGER NOT NULL,
                    hidden INTEGER NOT NULL,
                    system INTEGER NOT NULL,
                    scan_generation INTEGER NOT NULL,
                    last_seen_generation INTEGER NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_files_parent
                    ON files(parent_path);
                CREATE INDEX IF NOT EXISTS idx_files_name_normalized
                    ON files(name_normalized);
                CREATE INDEX IF NOT EXISTS idx_files_path_normalized
                    ON files(path_normalized);
                CREATE INDEX IF NOT EXISTS idx_files_extension
                    ON files(extension);
                CREATE INDEX IF NOT EXISTS idx_files_is_dir
                    ON files(is_dir);
                CREATE INDEX IF NOT EXISTS idx_files_mtime
                    ON files(mtime_ns);
                CREATE INDEX IF NOT EXISTS idx_files_size
                    ON files(size);
                CREATE INDEX IF NOT EXISTS idx_files_generation
                    ON files(last_seen_generation);
                """
            )
            conn.executemany(
                "INSERT OR REPLACE INTO metadata(key, value) VALUES (?, ?)",
                (
                    ("schema_version", SCHEMA_VERSION),
                    ("root_path", str(self.root)),
                    ("ready", "0"),
                    ("current_generation", "0"),
                ),
            )
            conn.commit()
            self.ready = False

    def _connection(self) -> sqlite3.Connection:
        if self._closed or self._conn is None:
            raise RuntimeError("search index is closed")
        return self._conn

    def _metadata_map(self) -> dict[str, str]:
        conn = self._connection()
        rows = conn.execute("SELECT key, value FROM metadata").fetchall()
        return {str(row["key"]): str(row["value"]) for row in rows}

    def _metadata_value(self, key: str, default: str = "") -> str:
        with self._lock:
            row = self._connection().execute(
                "SELECT value FROM metadata WHERE key = ?", (key,)
            ).fetchone()
        return default if row is None else str(row[0])

    def _set_metadata(self, values: Mapping[str, Any]) -> None:
        conn = self._connection()
        conn.executemany(
            "INSERT OR REPLACE INTO metadata(key, value) VALUES (?, ?)",
            [(str(key), str(value)) for key, value in values.items()],
        )

    def _close_connection_only(self) -> None:
        conn, self._conn = self._conn, None
        if conn is not None:
            try:
                conn.close()
            except sqlite3.Error:
                pass

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._close_connection_only()

    # ------------------------------------------------------------------
    # Path and row conversion
    # ------------------------------------------------------------------
    def _absolute_path(self, path: Path) -> Path:
        candidate = Path(path)
        if not candidate.is_absolute():
            candidate = self.root / candidate
        resolved = candidate.resolve(strict=False)
        try:
            resolved.relative_to(self.root)
        except ValueError as exc:
            raise ValueError("path is outside indexed root") from exc
        return resolved

    def _logical_path(self, path: Path) -> str:
        resolved = self._absolute_path(path)
        rel = resolved.relative_to(self.root).as_posix()
        return "" if rel == "." else rel

    def _is_excluded(self, path: Path) -> bool:
        resolved = Path(path).resolve(strict=False)
        for excluded in self.excluded_roots:
            try:
                resolved.relative_to(excluded)
                return True
            except ValueError:
                continue
        return False

    @staticmethod
    def _is_internal_name(name: str) -> bool:
        folded = name.casefold()
        return any(folded.startswith(prefix.casefold()) for prefix in _INTERNAL_PREFIXES)

    @staticmethod
    def _component_flags(
        name: str,
        *,
        inherited_hidden: bool,
        inherited_system: bool,
    ) -> tuple[bool, bool]:
        folded = name.casefold()
        hidden = inherited_hidden or name.startswith(".") or folded in _HEAVY_HIDDEN_NAMES
        system = (
            inherited_system
            or folded in _SYSTEM_NAMES
            or (name.startswith("$") and len(name) > 1)
        )
        return hidden, system

    def _row_for_path(
        self,
        path: Path,
        *,
        stat_result: os.stat_result,
        is_dir: bool,
        hidden: bool,
        system: bool,
        generation: int,
    ) -> tuple[Any, ...]:
        logical = self._logical_path(path)
        if not logical:
            raise ValueError("root itself is not indexed")
        name = path.name
        parent = Path(logical).parent.as_posix()
        if parent == ".":
            parent = ""
        extension = "" if is_dir else path.suffix.lstrip(".").casefold()
        size = 0 if is_dir else max(0, int(getattr(stat_result, "st_size", 0)))
        mtime_ns = int(
            getattr(
                stat_result,
                "st_mtime_ns",
                int(float(getattr(stat_result, "st_mtime", 0.0)) * 1_000_000_000),
            )
        )
        ctime_ns = int(
            getattr(
                stat_result,
                "st_ctime_ns",
                int(float(getattr(stat_result, "st_ctime", 0.0)) * 1_000_000_000),
            )
        )
        identity = f"{getattr(stat_result, 'st_dev', '')}:{getattr(stat_result, 'st_ino', '')}"
        return (
            logical,
            parent,
            name,
            normalize_search_text(name),
            normalize_search_text(logical),
            extension,
            1 if is_dir else 0,
            size,
            mtime_ns,
            ctime_ns,
            identity,
            logical.count("/") + 1,
            1 if hidden else 0,
            1 if system else 0,
            generation,
            generation,
        )

    def _flags_for_logical(self, logical: str) -> tuple[bool, bool]:
        hidden = False
        system = False
        for component in Path(logical).parts:
            hidden, system = self._component_flags(
                component,
                inherited_hidden=hidden,
                inherited_system=system,
            )
        return hidden, system

    # ------------------------------------------------------------------
    # Reconciliation and incremental mutation
    # ------------------------------------------------------------------
    @staticmethod
    def _cancelled(cancel_event: Optional[threading.Event]) -> bool:
        return bool(cancel_event is not None and cancel_event.is_set())

    def _upsert_rows(self, rows: Iterable[tuple[Any, ...]]) -> int:
        materialized = list(rows)
        if not materialized:
            return 0
        with self._lock:
            conn = self._connection()
            conn.executemany(
                """
                INSERT INTO files(
                    logical_path, parent_path, name, name_normalized,
                    path_normalized, extension, is_dir, size, mtime_ns,
                    ctime_ns, identity_hint, depth, hidden, system,
                    scan_generation, last_seen_generation
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(logical_path) DO UPDATE SET
                    parent_path = excluded.parent_path,
                    name = excluded.name,
                    name_normalized = excluded.name_normalized,
                    path_normalized = excluded.path_normalized,
                    extension = excluded.extension,
                    is_dir = excluded.is_dir,
                    size = excluded.size,
                    mtime_ns = excluded.mtime_ns,
                    ctime_ns = excluded.ctime_ns,
                    identity_hint = excluded.identity_hint,
                    depth = excluded.depth,
                    hidden = excluded.hidden,
                    system = excluded.system,
                    scan_generation = excluded.scan_generation,
                    last_seen_generation = excluded.last_seen_generation
                """,
                materialized,
            )
            conn.commit()
        return len(materialized)

    def reconcile(
        self,
        *,
        cancel_event: Optional[threading.Event] = None,
        progress_callback: Optional[Callable[[dict[str, Any]], None]] = None,
        batch_size: Optional[int] = None,
    ) -> ReconcileResult:
        started = time.perf_counter()
        if self._cancelled(cancel_event):
            return ReconcileResult(False, True, 0, 0, 0, 0, 0, 0.0)

        with self._reconcile_lock:
            if self._cancelled(cancel_event):
                return ReconcileResult(False, True, 0, 0, 0, 0, 0, 0.0)
            generation = int(self._metadata_value("current_generation", "0") or 0) + 1
            batch_limit = max(16, min(int(batch_size or self.batch_size), 4096))
            stack: list[tuple[Path, bool, bool]] = [(self.root, False, False)]
            batch: list[tuple[Any, ...]] = []
            scanned = 0
            indexed = 0
            errors = 0
            cancelled = False

            while stack:
                if self._cancelled(cancel_event):
                    cancelled = True
                    break
                folder, inherited_hidden, inherited_system = stack.pop()
                if self._is_excluded(folder):
                    continue
                try:
                    with os.scandir(folder) as iterator:
                        for entry in iterator:
                            if self._cancelled(cancel_event):
                                cancelled = True
                                break
                            scanned += 1
                            name = entry.name
                            if self._is_internal_name(name):
                                continue
                            entry_path = Path(entry.path)
                            if self._is_excluded(entry_path):
                                continue
                            try:
                                if entry.is_symlink():
                                    continue
                                is_dir = entry.is_dir(follow_symlinks=False)
                                stat_result = entry.stat(follow_symlinks=False)
                                hidden, system = self._component_flags(
                                    name,
                                    inherited_hidden=inherited_hidden,
                                    inherited_system=inherited_system,
                                )
                                batch.append(
                                    self._row_for_path(
                                        entry_path,
                                        stat_result=stat_result,
                                        is_dir=is_dir,
                                        hidden=hidden,
                                        system=system,
                                        generation=generation,
                                    )
                                )
                                if is_dir:
                                    stack.append((entry_path, hidden, system))
                            except (OSError, ValueError):
                                errors += 1
                                continue

                            if len(batch) >= batch_limit:
                                indexed += self._upsert_rows(batch)
                                batch.clear()
                                if progress_callback is not None:
                                    progress_callback(
                                        {
                                            "generation": generation,
                                            "scanned": scanned,
                                            "indexed": indexed,
                                            "errors": errors,
                                        }
                                    )
                except OSError:
                    errors += 1
                if cancelled:
                    break

            if batch:
                indexed += self._upsert_rows(batch)

            removed = 0
            if not cancelled:
                with self._lock:
                    conn = self._connection()
                    # An unreadable subtree is not proof that its indexed rows
                    # disappeared. Only a fully readable pass may prune stale rows.
                    if errors == 0:
                        cursor = conn.execute(
                            "DELETE FROM files WHERE last_seen_generation <> ?",
                            (generation,),
                        )
                        removed = max(0, int(cursor.rowcount or 0))
                    self._set_metadata(
                        {
                            "current_generation": generation,
                            "ready": "1",
                            "last_reconciled_ns": time.time_ns(),
                            "last_reconcile_errors": errors,
                        }
                    )
                    conn.commit()
                    self.ready = True

            duration_ms = (time.perf_counter() - started) * 1000.0
            return ReconcileResult(
                completed=not cancelled,
                cancelled=cancelled,
                scanned=scanned,
                indexed=indexed,
                removed=removed,
                errors=errors,
                generation=generation,
                duration_ms=duration_ms,
            )

    def _iter_subtree_rows(
        self,
        start: Path,
        *,
        generation: int,
        error_counter: list[int],
    ) -> Iterable[tuple[tuple[Any, ...], str]]:
        """Yield one subtree without materializing a large directory listing."""
        start = self._absolute_path(start)
        if self._is_excluded(start) or not start.exists() or start.is_symlink():
            return

        start_logical = self._logical_path(start)
        start_hidden, start_system = self._flags_for_logical(start_logical)
        try:
            start_stat = start.stat(follow_symlinks=False)
            start_is_dir = start.is_dir()
            if start_logical:
                yield (
                    self._row_for_path(
                        start,
                        stat_result=start_stat,
                        is_dir=start_is_dir,
                        hidden=start_hidden,
                        system=start_system,
                        generation=generation,
                    ),
                    start_logical,
                )
        except (OSError, ValueError):
            error_counter[0] += 1
            return
        if not start_is_dir:
            return

        stack: list[tuple[Path, bool, bool]] = [
            (start, start_hidden, start_system)
        ]
        while stack:
            folder, inherited_hidden, inherited_system = stack.pop()
            try:
                with os.scandir(folder) as iterator:
                    for entry in iterator:
                        if self._is_internal_name(entry.name):
                            continue
                        child = Path(entry.path)
                        if self._is_excluded(child):
                            continue
                        try:
                            if entry.is_symlink():
                                continue
                            is_dir = entry.is_dir(follow_symlinks=False)
                            stat_result = entry.stat(follow_symlinks=False)
                            hidden, system = self._component_flags(
                                entry.name,
                                inherited_hidden=inherited_hidden,
                                inherited_system=inherited_system,
                            )
                            logical = self._logical_path(child)
                            yield (
                                self._row_for_path(
                                    child,
                                    stat_result=stat_result,
                                    is_dir=is_dir,
                                    hidden=hidden,
                                    system=system,
                                    generation=generation,
                                ),
                                logical,
                            )
                            if is_dir:
                                stack.append((child, hidden, system))
                        except (OSError, ValueError):
                            error_counter[0] += 1
            except OSError:
                error_counter[0] += 1

    def upsert_path(self, path: Path) -> int:
        with self._reconcile_lock:
            logical = self._logical_path(path)
            absolute = self._absolute_path(path)
            if (
                self._is_excluded(absolute)
                or not absolute.exists()
                or absolute.is_symlink()
            ):
                return self.remove_logical_path(logical)

            # A unique negative token distinguishes this bounded subtree scan
            # from positive full-reconciliation generations.
            generation = -time.time_ns()
            batch: list[tuple[Any, ...]] = []
            indexed = 0
            errors = [0]
            for row, _logical in self._iter_subtree_rows(
                absolute,
                generation=generation,
                error_counter=errors,
            ):
                batch.append(row)
                if len(batch) >= self.batch_size:
                    indexed += self._upsert_rows(batch)
                    batch.clear()
            if batch:
                indexed += self._upsert_rows(batch)

            # Do not infer deletion from an unreadable subtree. A later watcher
            # hint or periodic full reconciliation will converge safely.
            if errors[0] == 0:
                with self._lock:
                    conn = self._connection()
                    if logical:
                        prefix = logical + "/"
                        conn.execute(
                            "DELETE FROM files WHERE "
                            "(logical_path = ? OR substr(logical_path, 1, ?) = ?) "
                            "AND last_seen_generation <> ?",
                            (logical, len(prefix), prefix, generation),
                        )
                    else:
                        conn.execute(
                            "DELETE FROM files WHERE last_seen_generation <> ?",
                            (generation,),
                        )
                    conn.commit()
            return indexed

    def remove_logical_path(self, logical_path: str) -> int:
        """Remove one exact logical path and its descendants without resolving it."""
        logical = str(logical_path or "").replace("\\", "/").strip("/")
        if not logical or logical in {".", ".."} or "/../" in f"/{logical}/":
            return 0
        prefix = logical + "/"
        with self._reconcile_lock:
            with self._lock:
                conn = self._connection()
                cursor = conn.execute(
                    "DELETE FROM files WHERE logical_path = ? "
                    "OR substr(logical_path, 1, ?) = ?",
                    (logical, len(prefix), prefix),
                )
                conn.commit()
                return max(0, int(cursor.rowcount or 0))

    def remove_path(self, path: Path) -> int:
        logical = self._logical_path(path)
        return self.remove_logical_path(logical)

    def move_path(self, old_path: Path, new_path: Path) -> int:
        with self._reconcile_lock:
            self.remove_path(old_path)
            return self.upsert_path(new_path)

    # ------------------------------------------------------------------
    # Query
    # ------------------------------------------------------------------
    def search(
        self,
        query: str,
        *,
        scope_path: str = "",
        scope: str = "root",
        recursive_depth: Optional[int] = None,
        offset: int = 0,
        limit: int = 200,
        sort_mode: str = "name-asc",
        folders_first: bool = True,
        extension: Optional[str] = None,
        file_type: Optional[str] = None,
        min_size: Optional[int] = None,
        max_size: Optional[int] = None,
        modified_after_ns: Optional[int] = None,
        modified_before_ns: Optional[int] = None,
        path_prefix: Optional[str] = None,
        show_hidden: bool = False,
        show_system: bool = False,
        cancel_event: Optional[threading.Event] = None,
    ) -> SearchPage:
        offset = max(0, int(offset or 0))
        limit = max(1, min(int(limit or 200), 2000))
        if self._cancelled(cancel_event):
            return SearchPage([], 0, offset, limit, False, True, self.ready)

        where: list[str] = []
        params: list[Any] = []
        scope_value = str(scope or "root").strip().lower()
        scope_logical = str(scope_path or "").replace("\\", "/").strip("/")
        if scope_value == "current":
            where.append("parent_path = ?")
            params.append(scope_logical)
        elif scope_value == "subtree":
            if scope_logical:
                scope_prefix = scope_logical + "/"
                where.append("substr(logical_path, 1, ?) = ?")
                params.extend((len(scope_prefix), scope_prefix))
                base_depth = scope_logical.count("/") + 1
            else:
                base_depth = 0
            if recursive_depth is not None:
                depth = max(0, int(recursive_depth))
                where.append("depth <= ?")
                params.append(base_depth + depth + 1)
        elif scope_value != "root":
            raise ValueError(f"unsupported search scope: {scope}")

        normalized_query = normalize_search_text(query).strip()
        if normalized_query:
            pattern = "%" + _escape_like(normalized_query) + "%"
            if scope_value == "current":
                where.append("name_normalized LIKE ? ESCAPE '^'")
                params.append(pattern)
            elif scope_value == "subtree" and scope_logical:
                normalized_prefix = normalize_search_text(scope_logical + "/")
                where.append(
                    "(name_normalized LIKE ? ESCAPE '^' "
                    "OR substr(path_normalized, ?) LIKE ? ESCAPE '^')"
                )
                params.extend((pattern, len(normalized_prefix) + 1, pattern))
            else:
                where.append(
                    "(name_normalized LIKE ? ESCAPE '^' OR path_normalized LIKE ? ESCAPE '^')"
                )
                params.extend((pattern, pattern))

        if path_prefix is not None:
            prefix = str(path_prefix).replace("\\", "/").lstrip("/")
            where.append("substr(logical_path, 1, ?) = ?")
            params.extend((len(prefix), prefix))

        if extension is not None and str(extension).strip():
            where.append("extension = ?")
            params.append(str(extension).strip().lstrip(".").casefold())

        kind = str(file_type or "").strip().lower()
        if kind in {"folder", "directory", "dir"}:
            where.append("is_dir = 1")
        elif kind in {"file", "regular"}:
            where.append("is_dir = 0")
        elif kind:
            raise ValueError(f"unsupported file type filter: {file_type}")

        if min_size is not None:
            where.append("size >= ?")
            params.append(max(0, int(min_size)))
        if max_size is not None:
            where.append("size <= ?")
            params.append(max(0, int(max_size)))
        if modified_after_ns is not None:
            where.append("mtime_ns >= ?")
            params.append(int(modified_after_ns))
        if modified_before_ns is not None:
            where.append("mtime_ns <= ?")
            params.append(int(modified_before_ns))
        if not show_hidden:
            where.append("hidden = 0")
        if not show_system:
            where.append("system = 0")

        where_sql = " WHERE " + " AND ".join(where) if where else ""
        sort = str(sort_mode or "name-asc").strip().lower()
        sort_map = {
            "name-asc": "name_normalized ASC, logical_path ASC",
            "name-desc": "name_normalized DESC, logical_path DESC",
            "mtime-asc": "mtime_ns ASC, name_normalized ASC, logical_path ASC",
            "mtime-desc": "mtime_ns DESC, name_normalized ASC, logical_path ASC",
            "size-asc": "size ASC, name_normalized ASC, logical_path ASC",
            "size-desc": "size DESC, name_normalized ASC, logical_path ASC",
            "ext-asc": "extension ASC, name_normalized ASC, logical_path ASC",
            "ext-desc": "extension DESC, name_normalized ASC, logical_path ASC",
            "type-asc": "is_dir DESC, extension ASC, name_normalized ASC",
            "type-desc": "is_dir ASC, extension DESC, name_normalized ASC",
        }
        order_sql = sort_map.get(sort, sort_map["name-asc"])
        if folders_first:
            if sort == "size-asc":
                order_sql = (
                    "is_dir DESC, "
                    "CASE WHEN is_dir = 1 THEN name_normalized END ASC, "
                    "CASE WHEN is_dir = 0 THEN size END ASC, "
                    "name_normalized ASC, logical_path ASC"
                )
            elif sort == "size-desc":
                order_sql = (
                    "is_dir DESC, "
                    "CASE WHEN is_dir = 1 THEN name_normalized END DESC, "
                    "CASE WHEN is_dir = 0 THEN size END DESC, "
                    "name_normalized DESC, logical_path DESC"
                )
            else:
                order_sql = "is_dir DESC, " + order_sql

        with self._lock:
            conn = self._connection()
            if cancel_event is not None:
                conn.set_progress_handler(
                    lambda: 1 if cancel_event.is_set() else 0,
                    1000,
                )
            try:
                total_row = conn.execute(
                    "SELECT COUNT(*) FROM files" + where_sql,
                    tuple(params),
                ).fetchone()
                total = int(total_row[0] if total_row is not None else 0)
                rows = conn.execute(
                    """
                    SELECT logical_path, parent_path, name, extension, is_dir,
                           size, mtime_ns, ctime_ns, identity_hint, depth,
                           hidden, system
                    FROM files
                    """
                    + where_sql
                    + f" ORDER BY {order_sql} LIMIT ? OFFSET ?",
                    tuple(params) + (limit, offset),
                ).fetchall()
            except sqlite3.OperationalError as exc:
                if cancel_event is not None and cancel_event.is_set():
                    return SearchPage([], 0, offset, limit, False, True, self.ready)
                raise exc
            finally:
                if cancel_event is not None:
                    conn.set_progress_handler(None, 0)

        if self._cancelled(cancel_event):
            return SearchPage([], 0, offset, limit, False, True, self.ready)
        items = [
            {
                "logical_path": str(row["logical_path"]),
                "parent_path": str(row["parent_path"]),
                "name": str(row["name"]),
                "extension": str(row["extension"]),
                "is_dir": bool(row["is_dir"]),
                "size": int(row["size"]),
                "mtime_ns": int(row["mtime_ns"]),
                "ctime_ns": int(row["ctime_ns"]),
                "identity_hint": str(row["identity_hint"]),
                "depth": int(row["depth"]),
                "hidden": bool(row["hidden"]),
                "system": bool(row["system"]),
            }
            for row in rows
        ]
        return SearchPage(
            items=items,
            total=total,
            offset=offset,
            limit=limit,
            has_more=offset + len(items) < total,
            cancelled=False,
            ready=self.ready,
        )
