"""Isolated persistent-search benchmark for Lantern File Manager.

Run: uv run --locked python tools/benchmark_search_index.py
The benchmark uses temporary roots only. It creates a real 10k-file tree and a
100k-row synthetic metadata set, then prints one JSON evidence record.
"""
from __future__ import annotations

import argparse
import json
import platform
import statistics
import sys
import tempfile
import time
import tracemalloc
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from lantern.search.index import SQLiteMetadataIndex, normalize_search_text


def elapsed_ms(started: float) -> float:
    return round((time.perf_counter() - started) * 1000.0, 3)


def percentile(values: list[float], fraction: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round((len(ordered) - 1) * fraction)))
    return round(ordered[index], 3)


def database_bytes(path: Path) -> int:
    return sum(
        candidate.stat().st_size
        for candidate in (
            path,
            Path(str(path) + "-wal"),
            Path(str(path) + "-shm"),
        )
        if candidate.exists()
    )


def filesystem_search(root: Path, query: str) -> int:
    normalized = normalize_search_text(query)
    matches = 0
    stack = [root]
    while stack:
        folder = stack.pop()
        with __import__("os").scandir(folder) as entries:
            for entry in entries:
                if entry.is_symlink():
                    continue
                if normalized in normalize_search_text(entry.name):
                    matches += 1
                if entry.is_dir(follow_symlinks=False):
                    stack.append(Path(entry.path))
    return matches


def benchmark_real_files(base: Path, count: int) -> dict[str, Any]:
    root = base / "real-root"
    cache = base / "real-cache"
    root.mkdir()
    token = "Caf\u00e9-\u6570\u636e"
    folders = max(1, min(200, count // 100 or 1))
    create_started = time.perf_counter()
    for number in range(count):
        folder = root / f"bucket-{number % folders:04d}"
        folder.mkdir(exist_ok=True)
        (folder / f"{token}-needle-{number:05d}.txt").write_text(
            f"payload-{number}", encoding="utf-8"
        )
    creation_ms = elapsed_ms(create_started)

    database = cache / "metadata.sqlite3"
    index = SQLiteMetadataIndex(root, database, batch_size=512)
    tracemalloc.start()
    crawl_started = time.perf_counter()
    result = index.reconcile()
    crawl_wall_ms = elapsed_ms(crawl_started)
    _current, crawl_peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    target_number = max(0, count - 766)
    query = f"needle-{target_number:05d}"
    cold_started = time.perf_counter()
    cold_page = index.search(query, limit=50)
    cold_ms = elapsed_ms(cold_started)
    warm_ms: list[float] = []
    for _ in range(30):
        started = time.perf_counter()
        index.search(query, limit=50)
        warm_ms.append((time.perf_counter() - started) * 1000.0)

    traverse_started = time.perf_counter()
    traverse_matches = filesystem_search(root, query)
    traversal_ms = elapsed_ms(traverse_started)

    created = root / f"incremental-{token}.txt"
    mutation_started = time.perf_counter()
    created.write_text("incremental", encoding="utf-8")
    index.upsert_path(created)
    create_convergence_ms = elapsed_ms(mutation_started)
    create_hits = index.search("incremental-caf\u00e9").total

    renamed = root / f"renamed-{token}.txt"
    mutation_started = time.perf_counter()
    created.rename(renamed)
    index.move_path(created, renamed)
    rename_convergence_ms = elapsed_ms(mutation_started)
    rename_hits = index.search("renamed-caf\u00e9").total

    mutation_started = time.perf_counter()
    renamed.unlink()
    index.remove_path(renamed)
    delete_convergence_ms = elapsed_ms(mutation_started)
    delete_hits = index.search("renamed-caf\u00e9").total

    index.close()
    reopen_started = time.perf_counter()
    reopened = SQLiteMetadataIndex(root, database)
    reopen_ms = elapsed_ms(reopen_started)
    reopen_query_started = time.perf_counter()
    reopen_hits = reopened.search(query, limit=50).total
    reopen_query_ms = elapsed_ms(reopen_query_started)
    reopened.close()

    return {
        "entries_requested": count,
        "files_created_ms": creation_ms,
        "crawl": {
            "wall_ms": crawl_wall_ms,
            "reported_ms": round(result.duration_ms, 3),
            "scanned": result.scanned,
            "indexed": result.indexed,
            "errors": result.errors,
            "python_peak_mb": round(crawl_peak / (1024 * 1024), 3),
        },
        "database_mb": round(database_bytes(database) / (1024 * 1024), 3),
        "query": {
            "text": query,
            "cold_ms": cold_ms,
            "warm_p50_ms": percentile(warm_ms, 0.50),
            "warm_p95_ms": percentile(warm_ms, 0.95),
            "warm_mean_ms": round(statistics.fmean(warm_ms), 3),
            "index_hits": cold_page.total,
            "filesystem_traversal_ms": traversal_ms,
            "filesystem_hits": traverse_matches,
        },
        "incremental": {
            "create_ms": create_convergence_ms,
            "create_hits": create_hits,
            "rename_ms": rename_convergence_ms,
            "rename_hits": rename_hits,
            "delete_ms": delete_convergence_ms,
            "delete_hits": delete_hits,
        },
        "restart": {
            "open_ms": reopen_ms,
            "query_ms": reopen_query_ms,
            "hits": reopen_hits,
        },
    }


def synthetic_row(number: int) -> tuple[Any, ...]:
    folder = f"folder-{number % 1000:04d}"
    name = f"Caf\u00e9-needle-{number:06d}.dat"
    logical = f"{folder}/{name}"
    return (
        logical,
        folder,
        name,
        normalize_search_text(name),
        normalize_search_text(logical),
        "dat",
        0,
        number % 65536,
        number,
        number,
        f"synthetic:{number}",
        2,
        0,
        0,
        1,
        1,
    )


def benchmark_synthetic_metadata(base: Path, count: int) -> dict[str, Any]:
    root = base / "synthetic-root"
    root.mkdir()
    database = base / "synthetic-cache" / "metadata.sqlite3"
    index = SQLiteMetadataIndex(root, database, batch_size=1000)

    tracemalloc.start()
    insert_started = time.perf_counter()
    for first in range(0, count, 1000):
        index._upsert_rows(
            synthetic_row(number)
            for number in range(first, min(count, first + 1000))
        )
    with index._lock:
        index._set_metadata({"ready": "1", "current_generation": "1"})
        index._connection().commit()
        index.ready = True
    insert_ms = elapsed_ms(insert_started)
    _current, insert_peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    target_number = max(0, count - 1)
    query = f"needle-{target_number:06d}"
    cold_started = time.perf_counter()
    cold = index.search(query, limit=100)
    cold_ms = elapsed_ms(cold_started)
    warm_ms: list[float] = []
    for _ in range(30):
        started = time.perf_counter()
        index.search(query, limit=100)
        warm_ms.append((time.perf_counter() - started) * 1000.0)
    page_started = time.perf_counter()
    page = index.search("caf\u00e9-needle", offset=max(0, count - 200), limit=100)
    page_ms = elapsed_ms(page_started)
    index.close()

    reopen_started = time.perf_counter()
    reopened = SQLiteMetadataIndex(root, database)
    reopen_ms = elapsed_ms(reopen_started)
    reopen_query_started = time.perf_counter()
    reopen_hits = reopened.search(query, limit=100).total
    reopen_query_ms = elapsed_ms(reopen_query_started)
    reopened.close()

    return {
        "rows": count,
        "insert_ms": insert_ms,
        "python_peak_mb": round(insert_peak / (1024 * 1024), 3),
        "database_mb": round(database_bytes(database) / (1024 * 1024), 3),
        "query": {
            "text": query,
            "cold_ms": cold_ms,
            "warm_p50_ms": percentile(warm_ms, 0.50),
            "warm_p95_ms": percentile(warm_ms, 0.95),
            "warm_mean_ms": round(statistics.fmean(warm_ms), 3),
            "hits": cold.total,
            "late_page_ms": page_ms,
            "late_page_items": len(page.items),
        },
        "restart": {
            "open_ms": reopen_ms,
            "query_ms": reopen_query_ms,
            "hits": reopen_hits,
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--real-files", type=int, default=10_000)
    parser.add_argument("--synthetic-rows", type=int, default=100_000)
    args = parser.parse_args()
    if args.real_files < 1 or args.synthetic_rows < 1:
        raise SystemExit("benchmark sizes must be positive")

    with tempfile.TemporaryDirectory(
        prefix="lantern-search-benchmark-", ignore_cleanup_errors=True
    ) as temp_name:
        base = Path(temp_name)
        evidence = {
            "platform": platform.platform(),
            "python": sys.version.split()[0],
            "real_files": benchmark_real_files(base, args.real_files),
            "synthetic_metadata": benchmark_synthetic_metadata(
                base, args.synthetic_rows
            ),
        }
    print(json.dumps(evidence, ensure_ascii=True, indent=2))


if __name__ == "__main__":
    main()
