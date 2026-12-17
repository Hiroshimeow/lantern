"""Atomic and conflict-safe File Manager mutation primitives."""
from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import Callable, Optional
from uuid import uuid4

from lantern.text_file import (
    MAX_TEXT_FILE_BYTES,
    read_text_snapshot,
    save_text_cas,
)

ReplaceFunction = Callable[[str | os.PathLike[str], str | os.PathLike[str]], None]


class FileMutationService:
    """Own low-level create, text-save and rename mechanics.

    Path containment, protected-file policy, HTTP responses and search-index
    notifications remain with ``FileService`` and the route layer. This service
    provides deterministic filesystem mutation semantics that can be exercised
    without a server.
    """

    def __init__(
        self,
        *,
        replace: ReplaceFunction = os.replace,
        max_text_bytes: int = MAX_TEXT_FILE_BYTES,
    ) -> None:
        self._replace = replace
        self.max_text_bytes = max(1, int(max_text_bytes))
        self._lock = threading.RLock()

    def read_text(self, path: Path) -> dict[str, object]:
        return read_text_snapshot(Path(path), self.max_text_bytes)

    def save_text(
        self,
        path: Path,
        content: str,
        expected_version: str,
    ) -> dict[str, object]:
        return save_text_cas(
            Path(path),
            content,
            expected_version,
            self.max_text_bytes,
        )

    def create_directory(self, path: Path) -> Path:
        target = Path(path)
        with self._lock:
            target.mkdir(parents=False, exist_ok=False)
        return target

    def create_file(self, path: Path) -> Path:
        target = Path(path)
        with self._lock:
            # ``xb`` is the portable exclusive-create primitive. It cannot
            # truncate an existing file between a preflight check and creation.
            with target.open("xb"):
                pass
        return target

    @staticmethod
    def _exists(path: Path) -> bool:
        return path.exists() or path.is_symlink()

    @staticmethod
    def _same_parent(first: Path, second: Path) -> bool:
        try:
            return first.parent.resolve(strict=False) == second.parent.resolve(
                strict=False
            )
        except OSError:
            return first.parent.absolute() == second.parent.absolute()

    @classmethod
    def _is_case_only(cls, source: Path, destination: Path) -> bool:
        return (
            cls._same_parent(source, destination)
            and source.name != destination.name
            and source.name.casefold() == destination.name.casefold()
        )

    @staticmethod
    def _same_existing_file(source: Path, destination: Path) -> bool:
        try:
            return os.path.samefile(source, destination)
        except (FileNotFoundError, OSError):
            return False

    def _temporary_rename_path(self, source: Path) -> Path:
        for _ in range(32):
            candidate = source.with_name(
                f".lantern-op-rename-{uuid4().hex}.tmp"
            )
            if not self._exists(candidate):
                return candidate
        raise FileExistsError("cannot allocate a temporary rename path")

    def rename(self, source: Path, destination: Path) -> Path:
        """Rename without replacing an unrelated destination.

        A case-only rename is always performed through a same-directory
        temporary path. That gives Windows, default macOS volumes and Linux the
        same observable behavior. If the second step fails, the source name is
        restored before the original error is re-raised.
        """
        source = Path(source)
        destination = Path(destination)
        with self._lock:
            if not self._exists(source):
                raise FileNotFoundError(source)
            # ``WindowsPath.__eq__`` folds case, which would incorrectly turn a
            # requested case-only rename into a no-op. Compare normalized path
            # spellings without case folding instead.
            source_spelling = os.path.abspath(os.fspath(source))
            destination_spelling = os.path.abspath(os.fspath(destination))
            if source_spelling == destination_spelling:
                return destination
            if not destination.parent.is_dir():
                raise FileNotFoundError(destination.parent)

            case_only = self._is_case_only(source, destination)
            destination_exists = self._exists(destination)
            aliases_source = (
                destination_exists
                and self._same_existing_file(source, destination)
            )
            if destination_exists and not (case_only and aliases_source):
                raise FileExistsError(destination)

            if not case_only:
                # Lantern serializes its own mutations with this lock and never
                # intentionally overwrites a pre-existing target.
                self._replace(source, destination)
                return destination

            temporary = self._temporary_rename_path(source)
            self._replace(source, temporary)
            try:
                # Once source has moved away, a real destination here can only
                # be a conflicting external mutation. Preserve it.
                if self._exists(destination):
                    raise FileExistsError(destination)
                self._replace(temporary, destination)
            except BaseException as error:
                rollback_error: Optional[BaseException] = None
                if self._exists(temporary):
                    try:
                        self._replace(temporary, source)
                    except BaseException as exc:  # recovery artifact is retained
                        rollback_error = exc
                if rollback_error is not None:
                    try:
                        error.add_note(
                            "case-only rename rollback failed; recovery data remains "
                            f"at {temporary}: {rollback_error}"
                        )
                    except AttributeError:
                        pass
                raise
            return destination

    @staticmethod
    def _path_spelling(path: Path) -> str:
        return os.path.abspath(os.fspath(path))

    @classmethod
    def _identity_key(cls, path: Path) -> str:
        return os.path.normcase(cls._path_spelling(path))

    @staticmethod
    def _is_nested_source(parent: Path, child: Path) -> bool:
        try:
            return child.resolve(strict=False).is_relative_to(
                parent.resolve(strict=False)
            ) and child.resolve(strict=False) != parent.resolve(strict=False)
        except (AttributeError, OSError):
            try:
                child.resolve(strict=False).relative_to(parent.resolve(strict=False))
                return child.resolve(strict=False) != parent.resolve(strict=False)
            except (ValueError, OSError):
                return False

    def batch_rename(
        self,
        pairs: list[tuple[Path, Path]],
    ) -> list[tuple[Path, Path]]:
        """Apply a same-parent rename batch with cycle support and rollback.

        Every source is first moved to a private same-directory staging name.
        Only after all sources are staged are final destinations published. This
        supports swaps and longer rename cycles without overwriting user data.
        On failure, committed destinations are moved back to staging and all
        staged entries are restored to their original names. Recovery artifacts
        are retained only when rollback itself fails.
        """
        requested = [(Path(source), Path(destination)) for source, destination in pairs]
        with self._lock:
            planned: list[tuple[Path, Path]] = []
            source_keys: dict[str, Path] = {}
            destination_keys: dict[str, Path] = {}

            for source, destination in requested:
                if self._path_spelling(source) == self._path_spelling(destination):
                    continue
                if not self._exists(source):
                    raise FileNotFoundError(source)
                if not destination.parent.is_dir():
                    raise FileNotFoundError(destination.parent)
                if not self._same_parent(source, destination):
                    raise ValueError("batch rename destinations must stay in the source folder")

                source_key = self._identity_key(source)
                destination_key = self._identity_key(destination)
                if source_key in source_keys:
                    raise ValueError(f"duplicate source in batch: {source.name}")
                if destination_key in destination_keys:
                    raise ValueError(f"duplicate target in batch: {destination.name}")
                source_keys[source_key] = source
                destination_keys[destination_key] = destination
                planned.append((source, destination))

            for index, (source, _destination) in enumerate(planned):
                for other_source, _other_destination in planned[index + 1:]:
                    if self._is_nested_source(source, other_source) or self._is_nested_source(
                        other_source, source
                    ):
                        raise ValueError("batch rename cannot include nested source paths")

            for source, destination in planned:
                if not self._exists(destination):
                    continue
                destination_key = self._identity_key(destination)
                aliases_source = self._same_existing_file(source, destination)
                if destination_key not in source_keys and not aliases_source:
                    raise FileExistsError(destination)

            staged: list[tuple[Path, Path, Path]] = []
            committed: list[tuple[Path, Path, Path]] = []
            try:
                for source, destination in planned:
                    temporary = self._temporary_rename_path(source)
                    self._replace(source, temporary)
                    staged.append((source, destination, temporary))

                for source, destination, temporary in staged:
                    if self._exists(destination):
                        raise FileExistsError(destination)
                    self._replace(temporary, destination)
                    committed.append((source, destination, temporary))
                return [(source, destination) for source, destination, _temporary in staged]
            except BaseException as error:
                rollback_errors: list[str] = []

                for source, destination, temporary in reversed(committed):
                    if self._exists(destination) and not self._exists(temporary):
                        try:
                            self._replace(destination, temporary)
                        except BaseException as exc:
                            rollback_errors.append(
                                f"cannot recover {destination} to {temporary}: {exc}"
                            )

                for source, _destination, temporary in reversed(staged):
                    if not self._exists(temporary):
                        continue
                    if self._exists(source):
                        rollback_errors.append(
                            f"source was recreated during rollback: {source}; "
                            f"recovery data remains at {temporary}"
                        )
                        continue
                    try:
                        self._replace(temporary, source)
                    except BaseException as exc:
                        rollback_errors.append(
                            f"cannot restore {source} from {temporary}: {exc}"
                        )

                if rollback_errors:
                    try:
                        error.add_note("; ".join(rollback_errors))
                    except AttributeError:
                        pass
                raise
