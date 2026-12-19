
import email.utils
import gzip
import json
import mimetypes
import os
import re
import shutil
import tempfile
import threading
import tarfile
import time
import urllib.parse
import zipfile
from pathlib import Path
from typing import List, Optional, Tuple

from lantern.config import (CHUNK_SIZE, MAX_TEXT_PREVIEW, MAX_ZIP_PAYLOAD, normalize_conflict, normalize_recursive_depth, normalize_sort)
from lantern.filesystem import BadRequest
from lantern.md_editor import MarkdownEditorError, read_document as read_markdown_document
from lantern.text_file import TextFileError


MAX_UPLOAD_CHUNK_BYTES = 64 * 1024 * 1024  # 64 MiB per chunk cap
CHUNK_STAGE_TTL_SEC = 24 * 3600
_CHUNK_LOCKS_GUARD = threading.Lock()
_CHUNK_LOCKS: dict[str, threading.Lock] = {}
_CANCEL_LOCKS: dict[str, threading.Lock] = {}
_LAST_CHUNK_SWEEP_AT = 0.0


def _get_chunk_lock(upload_id: str) -> threading.Lock:
    with _CHUNK_LOCKS_GUARD:
        lock = _CHUNK_LOCKS.get(upload_id)
        if lock is None:
            lock = threading.Lock()
            _CHUNK_LOCKS[upload_id] = lock
        return lock


def _drop_chunk_lock(upload_id: str) -> None:
    with _CHUNK_LOCKS_GUARD:
        _CHUNK_LOCKS.pop(upload_id, None)


def _get_cancel_lock(upload_id: str) -> threading.Lock:
    with _CHUNK_LOCKS_GUARD:
        lock = _CANCEL_LOCKS.get(upload_id)
        if lock is None:
            lock = threading.Lock()
            _CANCEL_LOCKS[upload_id] = lock
        return lock


_BUILD_STAMP = None


def _build_stamp() -> str:
    global _BUILD_STAMP
    if _BUILD_STAMP is None:
        try:
            from lantern import updater
            head = str(updater.status(fetch=False).get('head') or '')
        except Exception:
            head = ''
        _BUILD_STAMP = head[:7] or 'dev'
    return _BUILD_STAMP


class FilesRoutes:
    def api_list(self, query: str) -> None:
        qs = urllib.parse.parse_qs(query)
        rel = qs.get("path", [""])[0]
        try:
            offset = int(qs.get("offset", ["0"])[0] or 0)
            limit = int(
                qs.get("limit", [str(self.app.config.page_limit)])[0]
                or self.app.config.page_limit
            )
        except (TypeError, ValueError) as exc:
            raise BadRequest("invalid listing pagination") from exc
        if offset < 0:
            raise BadRequest("listing offset must be non-negative")
        if limit <= 0 or limit > 1000:
            raise BadRequest("listing limit must be between 1 and 1000")

        sort_mode = normalize_sort(
            qs.get("sort", [self.app.config.default_sort])[0]
        )
        q = qs.get("q", [""])[0]
        recursive_depth_raw = qs.get("recursive_depth", ["0"])[0]
        recursive_depth = normalize_recursive_depth(recursive_depth_raw)
        folders_first_raw = qs.get(
            "folders_first",
            ["true" if self.app.config.folders_first else "false"],
        )[0]
        folders_first = str(folders_first_raw).lower() not in {
            "0", "false", "no", "off"
        }
        target = self.app.files.safe_join(
            "/" + self.app.files.quote_path(rel)
        )
        if not target.is_dir():
            self.send_json(404, {"error": "not a folder"})
            return

        sh_raw = qs.get("show_hidden", [None])[0]
        ss_raw = qs.get("show_system", [None])[0]
        show_hidden = (
            None
            if sh_raw is None
            else str(sh_raw).lower() in {"1", "true", "yes", "on"}
        )
        show_system = (
            show_hidden
            if ss_raw is None
            else str(ss_raw).lower() in {"1", "true", "yes", "on"}
        )
        media_filter = str(
            qs.get("media_filter", [""])[0] or ""
        ).strip().lower()
        if media_filter not in {"", "all", "media", "image", "video"}:
            media_filter = ""
        fresh = str(qs.get("fresh", ["0"])[0]).lower() in {
            "1", "true", "yes", "on"
        }
        include_listing_meta = str(
            qs.get("listing_meta", ["0"])[0]
        ).lower() in {"1", "true", "yes", "on"}
        recursive_enabled = bool(str(q or "").strip()) and recursive_depth != 0

        listing_page = None
        if recursive_enabled:
            items, next_offset, has_more, errors, total = (
                self.app.files.list_entries_page(
                    target,
                    offset,
                    limit,
                    sort_mode,
                    q,
                    folders_first,
                    recursive_depth,
                    show_hidden=show_hidden,
                    show_system=show_system,
                    media_filter=media_filter,
                    fresh=fresh and offset == 0,
                )
            )
        else:
            listing_page = self.app.files.list_directory_page(
                target,
                offset,
                limit,
                sort_mode,
                q,
                folders_first,
                show_hidden=show_hidden,
                show_system=show_system,
                media_filter=media_filter,
                fresh=fresh and offset == 0,
            )
            items, next_offset, has_more, errors, total = (
                listing_page.as_legacy_tuple()
            )

        payload = {
            "items": items,
            "nextOffset": next_offset,
            "hasMore": has_more,
            "errors": errors,
            "total": total,
            "sort": sort_mode,
            "folders_first": folders_first,
            "recursive_depth": recursive_depth_raw if q.strip() else "0",
        }
        if media_filter:
            payload["media_filter"] = media_filter
        if include_listing_meta and listing_page is not None:
            payload["listing"] = {
                "generation": listing_page.generation,
                "freshness": listing_page.freshness,
                "cacheHit": listing_page.cache_hit,
            }
        self.send_json(200, payload)


    def api_tree(self, query: str) -> None:
        qs = urllib.parse.parse_qs(query)
        rel = qs.get("path", qs.get("p", [""]))[0]
        ancestors = str(qs.get("ancestors", ["0"])[0]).lower() in {"1", "true", "yes"}
        try:
            max_children = max(50, min(int(qs.get("limit", ["500"])[0] or 500), 2000))
        except Exception:
            max_children = 500
        target = self.app.files.safe_join("/" + self.app.files.quote_path(rel))
        if not target.is_dir():
            self.send_json(404, {"error": "not a folder"}); return
        sh_raw = qs.get("show_hidden", [None])[0]
        ss_raw = qs.get("show_system", [None])[0]
        show_hidden = None if sh_raw is None else (str(sh_raw).lower() in {"1", "true", "yes", "on"})
        show_system = show_hidden if ss_raw is None else (str(ss_raw).lower() in {"1", "true", "yes", "on"})
        if ancestors:
            payload = self.app.files.list_tree_with_ancestors(target, max_children=max_children, show_hidden=show_hidden, show_system=show_system)
        else:
            payload = self.app.files.list_tree_children(target, max_children=max_children, show_hidden=show_hidden, show_system=show_system)
        self.send_json(200, payload)

    def api_properties(self, query: str) -> None:
        qs = urllib.parse.parse_qs(query)
        rel = qs.get("p", qs.get("path", [""]))[0]
        target = self.app.files.safe_join("/" + self.app.files.quote_path(rel))
        if not target.exists():
            self.send_json(404, {"error": "not found"}); return
        self.send_json(200, self.app.files.get_item_properties(target))

    def api_operations(self, query: str) -> None:
        qs = urllib.parse.parse_qs(query)
        operation_id = str(qs.get("id", [""])[0] or "").strip()
        try:
            if operation_id:
                self.send_json(
                    200,
                    {"operation": self.app.files.get_operation(operation_id).to_dict()},
                )
                return
            try:
                limit = max(1, min(int(qs.get("limit", ["100"])[0] or 100), 1000))
            except (TypeError, ValueError):
                raise BadRequest("invalid operation limit")
            self.send_json(
                200,
                {
                    "operations": [
                        record.to_dict()
                        for record in self.app.files.list_operations(limit=limit)
                    ]
                },
            )
        except KeyError:
            self.send_json(404, {"error": "operation not found"})

    @staticmethod
    def _operation_id(data: dict) -> str:
        operation_id = str(data.get("id") or "").strip()
        if not operation_id:
            raise BadRequest("operation id is required")
        return operation_id

    def _sources_already_in(self, sources: List[str], destination: str) -> List[str]:
        """Logical paths of the sources whose parent folder is the destination."""
        files = self.app.files
        dest = files.rel_path_for_path(files.safe_join_rel(str(destination or "")))
        found = []
        for logical in sources:
            rel = files.rel_path_for_entry(files.resolve_entry(str(logical)))
            if rel.rpartition("/")[0] == dest:
                found.append(rel)
        return found

    def api_operation_copy(self) -> None:
        data = self.read_json()
        sources = self.app.files.payload_paths(data)
        destination = str(
            data.get("dest")
            if data.get("dest") is not None
            else data.get("dest_dir", "")
        )
        conflict = str(data.get("conflict") or "ask")
        if conflict == "ask" and self._sources_already_in(sources, destination):
            # Copying next to the original can only mean "make another one".
            conflict = "rename"
        record = self.app.files.submit_copy_operation(
            sources,
            destination,
            conflict=conflict,
        )
        self.send_json(202, {"ok": True, "operation": record.to_dict()})

    def api_operation_move(self) -> None:
        data = self.read_json()
        sources = self.app.files.payload_paths(data)
        destination = str(
            data.get("dest")
            if data.get("dest") is not None
            else data.get("dest_dir", "")
        )
        already = self._sources_already_in(sources, destination)
        if already:
            where = "/" + str(destination).strip("/")
            raise BadRequest(
                f"\u201c{already[0].rsplit('/', 1)[-1]}\u201d is already in {where}; "
                "choose a different destination folder"
            )
        record = self.app.files.submit_move_operation(
            sources,
            destination,
            conflict=str(data.get("conflict") or "ask"),
        )
        self.send_json(202, {"ok": True, "operation": record.to_dict()})

    def _apply_operation_action(self, action: str) -> None:
        data = self.read_json()
        operation_id = self._operation_id(data)
        try:
            if action == "pause":
                record = self.app.files.pause_operation(operation_id)
            elif action == "resume":
                record = self.app.files.resume_operation(operation_id)
            elif action == "cancel":
                record = self.app.files.cancel_operation(operation_id)
            elif action == "retry":
                record = self.app.files.retry_operation(operation_id)
            elif action == "resolve":
                decision = str(data.get("decision") or "").strip().lower()
                if not decision:
                    raise BadRequest("conflict decision is required")
                record = self.app.files.resolve_operation_conflict(
                    operation_id,
                    decision,
                )
            else:
                raise BadRequest(f"unsupported operation action: {action}")
        except KeyError:
            self.send_json(404, {"error": "operation not found"})
            return
        except ValueError as exc:
            status = 400 if action == "resolve" and "unsupported conflict" in str(exc) else 409
            self.send_json(status, {"error": str(exc)})
            return
        self.send_json(200, {"ok": True, "operation": record.to_dict()})

    def api_operation_pause(self) -> None:
        self._apply_operation_action("pause")

    def api_operation_resume(self) -> None:
        self._apply_operation_action("resume")

    def api_operation_cancel(self) -> None:
        self._apply_operation_action("cancel")

    def api_operation_retry(self) -> None:
        self._apply_operation_action("retry")

    def api_operation_resolve(self) -> None:
        self._apply_operation_action("resolve")

    def resolve_upload_target(self, base_rel: str, name: str) -> Path:
        """Use identical path validation for lightweight preflight and upload."""
        if not name:
            raise BadRequest("missing name")
        # Query fields are already decoded by parse_qs. Encode as URL path
        # before safe_join so folders containing #, ? or % survive intact.
        base = self.app.files.safe_join("/" + self.app.files.quote_path(base_rel))
        if base.exists() and not base.is_dir():
            raise BadRequest("upload path is not a folder")
        parts: List[str] = []
        for part in name.replace("\\", "/").split("/"):
            if part and part not in {".", ".."}:
                parts.append(self.app.files.clean_component(part))
        if not parts:
            raise BadRequest("bad filename")
        return self.app.files.ensure_under_root(base.joinpath(*parts))

    def api_upload_check(self, query: str) -> None:
        qs = urllib.parse.parse_qs(query)
        dest = self.resolve_upload_target(qs.get("path", [""])[0], qs.get("name", [""])[0])
        self.send_json(200, {"exists": dest.exists()})

    def api_upload(self, query: str) -> None:
        qs = urllib.parse.parse_qs(query)
        base_rel = qs.get("path", [""])[0]
        name = qs.get("name", [""])[0]
        conflict = normalize_conflict(qs.get("conflict", [self.app.config.upload_conflict])[0])
        total = self.content_length()
        try:
            dest = self.resolve_upload_target(base_rel, name)
        except (BadRequest, PermissionError):
            self.app.files.drain_stream(self.rfile, total)
            raise
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists():
            if conflict == "skip":
                self.app.files.drain_stream(self.rfile, total)
                self.send_json(200, {"ok": True, "skipped": True, "file": self.app.files.rel_url_for_path(dest), "reason": "exists"}); return
            if conflict == "ask":
                self.app.files.drain_stream(self.rfile, total)
                self.send_json(409, {"error": "exists", "file": self.app.files.rel_url_for_path(dest)}); return
            # Rename is finalized *after* receiving the complete upload.
            # An exists() / os.replace() pair is not atomic under concurrency.

        tmp: Optional[Path] = None
        written = 0
        remaining = total
        try:
            fd, tmp_name = tempfile.mkstemp(prefix=".lantern-uploading-", dir=str(dest.parent))
            tmp = Path(tmp_name)
            with os.fdopen(fd, "wb") as f:
                while remaining > 0:
                    chunk = self.rfile.read(min(CHUNK_SIZE, remaining))
                    if not chunk:
                        break
                    f.write(chunk)
                    written += len(chunk)
                    remaining -= len(chunk)
                f.flush()
                try:
                    os.fsync(f.fileno())
                except OSError:
                    pass
            if written != total or remaining != 0:
                raise BadRequest(f"incomplete upload: got {written} of {total} bytes")
            if conflict == "overwrite":
                # Share the image content-version lock with Crop Overwrite.
                # Otherwise a simultaneous ordinary upload could bypass the
                # expected-version check before publishing an image.
                with self.app.crop.lock:
                    os.replace(tmp, dest)
                tmp = None
            else:
                # Atomic no-clobber publication: bytes are complete in a
                # same-directory temp; os.link never replaces an existing name.
                # On an unsupported filesystem, fail closed (not os.replace).
                for index in range(10000 if conflict == "rename" else 1):
                    candidate = dest if index == 0 else dest.with_name(f"{dest.stem} ({index}){dest.suffix}")
                    try:
                        os.link(tmp, candidate)
                    except FileExistsError:
                        if conflict == "skip":
                            self.send_json(200, {"ok": True, "skipped": True,
                                                 "file": self.app.files.rel_url_for_path(dest), "reason": "exists"}); return
                        if conflict == "ask":
                            self.send_json(409, {"error": "exists", "file": self.app.files.rel_url_for_path(dest)}); return
                        continue
                    except OSError as exc:
                        raise BadRequest(f"atomic no-overwrite upload unsupported on this filesystem: {exc}") from exc
                    dest = candidate
                    tmp.unlink()
                    tmp = None
                    break
                else:
                    self.send_json(409, {"error": "all rename candidates exist",
                                         "file": self.app.files.rel_url_for_path(dest)}); return
        finally:
            if tmp is not None:
                try:
                    tmp.unlink(missing_ok=True)
                except Exception:
                    pass
        self.app.files.notify_search_upsert(dest)
        self.send_json(200, {"ok": True, "file": self.app.files.rel_url_for_path(dest), "bytes": written})


    def _cleanup_stale_chunk_stages(self, base: Path) -> None:
        global _LAST_CHUNK_SWEEP_AT
        now = time.time()
        with _CHUNK_LOCKS_GUARD:
            if now - _LAST_CHUNK_SWEEP_AT < 300.0:
                return
            _LAST_CHUNK_SWEEP_AT = now
        cutoff = now - CHUNK_STAGE_TTL_SEC
        for root_dir in (base, (self.app.config.cache_dir / "upload_outcomes").resolve()):
            if not root_dir.is_dir():
                continue
            try:
                for entry in root_dir.iterdir():
                    try:
                        if entry.stat().st_mtime < cutoff:
                            if entry.is_dir():
                                shutil.rmtree(entry, ignore_errors=True)
                            else:
                                entry.unlink(missing_ok=True)
                    except OSError:
                        continue
            except OSError:
                pass

    def _chunk_stage_dir(self, upload_id: str) -> Tuple[str, Path]:
        clean_id = re.sub(r"[^A-Za-z0-9._-]", "", str(upload_id or ""))[:80]
        if len(clean_id) < 6:
            raise BadRequest("invalid upload id")
        base = (self.app.config.cache_dir / "upload_chunks").resolve()
        self._cleanup_stale_chunk_stages(base)
        stage = (base / clean_id).resolve()
        try:
            stage.relative_to(base)
        except ValueError:
            raise BadRequest("invalid upload id")
        return clean_id, stage

    def _outcome_path(self, clean_id: str) -> Path:
        base = (self.app.config.cache_dir / "upload_outcomes").resolve()
        base.mkdir(parents=True, exist_ok=True)
        return (base / f"{clean_id}.json").resolve()

    def _cancel_path(self, clean_id: str) -> Path:
        base = (self.app.config.cache_dir / "upload_outcomes").resolve()
        base.mkdir(parents=True, exist_ok=True)
        return (base / f"{clean_id}.cancel").resolve()

    def _cancel_requested(self, clean_id: str) -> bool:
        with _get_cancel_lock(clean_id):
            return self._cancel_path(clean_id).is_file()

    def _request_cancel(self, clean_id: str) -> None:
        with _get_cancel_lock(clean_id):
            marker = self._cancel_path(clean_id)
            tmp = marker.with_name(f".{clean_id}.{os.getpid()}.{threading.get_ident()}.cancel.tmp")
            try:
                tmp.write_text("cancel", encoding="utf-8")
                os.replace(tmp, marker)
            finally:
                tmp.unlink(missing_ok=True)

    def _clear_cancel(self, clean_id: str) -> None:
        with _get_cancel_lock(clean_id):
            self._cancel_path(clean_id).unlink(missing_ok=True)

    def _record_aborted_upload(self, clean_id: str, stage: Path) -> dict:
        shutil.rmtree(stage, ignore_errors=True)
        record = {
            "state": "aborted-before-publication",
            "published": False,
            "aborted": True,
            "updatedAt": time.time(),
        }
        self._write_upload_outcome(clean_id, record)
        self._clear_cancel(clean_id)
        return record

    def _read_upload_outcome(self, clean_id: str) -> Optional[dict]:
        """Read one atomic outcome receipt through transient Windows locks.

        Windows antivirus/indexing and an immediately preceding ``os.replace``
        can briefly deny a concurrent open. Treat that as retryable I/O, not as
        proof that the upload has no terminal state.
        """
        p = self._outcome_path(clean_id)
        for attempt in range(6):
            try:
                if not p.is_file():
                    return None
                value = json.loads(p.read_text(encoding="utf-8"))
                return value if isinstance(value, dict) else None
            except (OSError, json.JSONDecodeError):
                if attempt >= 5:
                    return None
                time.sleep(0.004 * (attempt + 1))
        return None

    def _write_upload_outcome(self, clean_id: str, record: dict) -> None:
        """Atomically publish a parseable receipt before returning."""
        p = self._outcome_path(clean_id)
        tmp = p.with_name(f".{clean_id}.{os.getpid()}.{threading.get_ident()}.tmp")
        payload = json.dumps(record, ensure_ascii=False)
        try:
            with tmp.open("w", encoding="utf-8", newline="") as stream:
                stream.write(payload)
                stream.flush()
                try:
                    os.fsync(stream.fileno())
                except OSError:
                    pass
            last_replace_error: Optional[OSError] = None
            for attempt in range(8):
                try:
                    os.replace(tmp, p)
                    last_replace_error = None
                    break
                except PermissionError as exc:
                    last_replace_error = exc
                    if attempt >= 7:
                        raise
                    time.sleep(0.004 * (attempt + 1))
            if last_replace_error is not None:
                raise last_replace_error
            observed = self._read_upload_outcome(clean_id)
            if observed != record:
                raise OSError("upload outcome receipt was not readable after publication")
        finally:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass

    def api_upload_status(self, query: str) -> None:
        qs = urllib.parse.parse_qs(query)
        upload_id = qs.get("id", [""])[0]
        clean_id, stage = self._chunk_stage_dir(upload_id)
        with _get_chunk_lock(clean_id):
            outcome = self._read_upload_outcome(clean_id)
            if outcome:
                self.send_json(200, {"ok": True, "id": clean_id, **outcome})
                return
            if self._cancel_requested(clean_id):
                record = self._record_aborted_upload(clean_id, stage)
                self.send_json(409, {"error": "upload aborted before publication", "code": "aborted", **record})
                return
        self.send_json(200, {
            "ok": True, "id": clean_id,
            "state": "not-published", "published": False, "aborted": False,
        })

    def api_upload_chunk(self, query: str) -> None:
        qs = urllib.parse.parse_qs(query)
        upload_id = qs.get("id", [""])[0]
        try:
            index = int(qs.get("index", ["-1"])[0])
            total_chunks = int(qs.get("total", ["0"])[0])
        except ValueError:
            raise BadRequest("invalid chunk index")
        if index < 0 or total_chunks <= 0 or index >= total_chunks or total_chunks > 10000:
            raise BadRequest("chunk index out of range")
        total = self.content_length()
        if total < 0 or total > MAX_UPLOAD_CHUNK_BYTES:
            raise BadRequest(f"chunk size out of range (max {MAX_UPLOAD_CHUNK_BYTES} bytes)")
        clean_id, stage = self._chunk_stage_dir(upload_id)

        with _get_chunk_lock(clean_id):
            outcome = self._read_upload_outcome(clean_id)
            if outcome and outcome.get("state") in {"aborted-before-publication", "published"}:
                self.send_json(409, {
                    "error": f"upload already {outcome.get('state')}",
                    "code": "aborted" if outcome.get("state") == "aborted-before-publication" else "published",
                    "state": outcome.get("state"),
                    "published": bool(outcome.get("published")),
                })
                return
            if self._cancel_requested(clean_id):
                record = self._record_aborted_upload(clean_id, stage)
                self.send_json(409, {"error": "upload aborted before publication", "code": "aborted", **record})
                return
            stage.mkdir(parents=True, exist_ok=True)
            if not outcome:
                self._write_upload_outcome(clean_id, {
                    "state": "not-published", "published": False, "aborted": False, "updatedAt": time.time(),
                })

        part_path = stage / f"part-{index:06d}"
        tmp: Optional[Path] = None
        written = 0
        remaining = total
        try:
            fd, tmp_name = tempfile.mkstemp(prefix=f".chunk-{index:06d}-", dir=str(stage))
            tmp = Path(tmp_name)
            with os.fdopen(fd, "wb") as out:
                while remaining > 0:
                    buf = self.rfile.read(min(CHUNK_SIZE, remaining))
                    if not buf:
                        break
                    out.write(buf)
                    written += len(buf)
                    remaining -= len(buf)
            if written != total or remaining != 0:
                raise BadRequest("incomplete chunk body")
            with _get_chunk_lock(clean_id):
                outcome = self._read_upload_outcome(clean_id)
                if (outcome and outcome.get("state") in {"aborted-before-publication", "published"}) or not stage.is_dir():
                    self.send_json(409, {
                        "error": "upload aborted or completed",
                        "code": "aborted",
                        "state": (outcome or {}).get("state", "aborted-before-publication"),
                        "published": bool((outcome or {}).get("published")),
                    })
                    return
                if self._cancel_requested(clean_id):
                    record = self._record_aborted_upload(clean_id, stage)
                    self.send_json(409, {"error": "upload aborted before publication", "code": "aborted", **record})
                    return
                os.replace(tmp, part_path)
                tmp = None
        finally:
            if tmp is not None:
                try:
                    tmp.unlink(missing_ok=True)
                except OSError:
                    pass
        self.send_json(200, {"ok": True, "id": clean_id, "index": index, "written": written, "state": "not-published"})

    def api_upload_complete(self) -> None:
        data = self.read_json()
        upload_id = str(data.get("id") or "")
        base_rel = str(data.get("path") or "")
        name = str(data.get("name") or "")
        conflict = normalize_conflict(str(data.get("conflict") or self.app.config.upload_conflict))
        try:
            total_chunks = int(data.get("total") or 0)
        except (TypeError, ValueError):
            raise BadRequest("invalid total chunks")
        if total_chunks <= 0 or total_chunks > 10000:
            raise BadRequest("invalid total chunks")
        clean_id, stage = self._chunk_stage_dir(upload_id)

        dest = self.resolve_upload_target(base_rel, name)
        self.app.files.protect_config_mutation(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)

        with _get_chunk_lock(clean_id):
            outcome = self._read_upload_outcome(clean_id)
            if outcome:
                st = outcome.get("state")
                if st == "published":
                    self.send_json(200, {"ok": True, "id": clean_id, **outcome})
                    return
                if st == "aborted-before-publication":
                    self.send_json(409, {
                        "error": "upload aborted before publication",
                        "code": "aborted",
                        "state": "aborted-before-publication",
                        "published": False,
                        "aborted": True,
                    })
                    return
            if not stage.is_dir():
                self.send_json(409, {
                    "error": "upload session already completed or aborted",
                    "code": "aborted",
                    "state": "aborted-before-publication",
                    "published": False,
                    "aborted": True,
                })
                return
            parts = [stage / f"part-{i:06d}" for i in range(total_chunks)]
            missing = [i for i, p in enumerate(parts) if not p.is_file()]
            if missing:
                raise BadRequest(f"missing chunks: {missing[:5]}")

            self._write_upload_outcome(clean_id, {
                "state": "publishing", "published": False, "aborted": False, "updatedAt": time.time(),
            })

            tmp: Optional[Path] = None
            written = 0
            final_dest = dest
            try:
                fd, tmp_name = tempfile.mkstemp(prefix=".lantern-uploading-", dir=str(dest.parent))
                tmp = Path(tmp_name)
                with os.fdopen(fd, "wb") as out:
                    for p in parts:
                        with open(p, "rb") as src_f:
                            while True:
                                buf = src_f.read(CHUNK_SIZE)
                                if not buf:
                                    break
                                out.write(buf)
                                written += len(buf)
                    out.flush()
                    try:
                        os.fsync(out.fileno())
                    except OSError:
                        pass

                if conflict == "overwrite":
                    # Serialize explicit overwrite with image content-version/CAS lock.
                    cancelled = False
                    with self.app.crop.lock:
                        with _get_cancel_lock(clean_id):
                            cancelled = self._cancel_path(clean_id).is_file()
                            if not cancelled:
                                os.replace(tmp, dest)
                    if cancelled:
                        record = self._record_aborted_upload(clean_id, stage)
                        self.send_json(409, {"error": "upload aborted before publication", "code": "aborted", **record})
                        return
                    final_dest = dest
                    tmp = None
                else:
                    # Atomic no-clobber publication via os.link (never replaces an existing path).
                    for index in range(10000 if conflict == "rename" else 1):
                        candidate = dest if index == 0 else dest.with_name(f"{dest.stem} ({index}){dest.suffix}")
                        cancelled = False
                        try:
                            with _get_cancel_lock(clean_id):
                                cancelled = self._cancel_path(clean_id).is_file()
                                if not cancelled:
                                    os.link(tmp, candidate)
                            if cancelled:
                                record = self._record_aborted_upload(clean_id, stage)
                                self.send_json(409, {"error": "upload aborted before publication", "code": "aborted", **record})
                                return
                        except FileExistsError:
                            if conflict == "skip":
                                record = {
                                    "state": "published",
                                    "published": True,
                                    "aborted": False,
                                    "skipped": True,
                                    "file": self.app.files.rel_url_for_path(dest),
                                    "reason": "exists",
                                    "updatedAt": time.time(),
                                }
                                self._write_upload_outcome(clean_id, record)
                                shutil.rmtree(stage, ignore_errors=True)
                                self.send_json(200, {"ok": True, "id": clean_id, **record})
                                return
                            if conflict == "ask":
                                self._write_upload_outcome(clean_id, {
                                    "state": "not-published", "published": False, "aborted": False, "updatedAt": time.time(),
                                })
                                self.send_json(409, {
                                    "error": "exists",
                                    "file": self.app.files.rel_url_for_path(dest),
                                    "state": "not-published",
                                })
                                return
                            continue
                        except OSError as exc:
                            self._write_upload_outcome(clean_id, {
                                "state": "failed", "published": False, "aborted": False,
                                "error": str(exc), "updatedAt": time.time(),
                            })
                            raise BadRequest(f"atomic no-overwrite upload unsupported on this filesystem: {exc}") from exc
                        final_dest = candidate
                        tmp.unlink()
                        tmp = None
                        break
                    else:
                        self._write_upload_outcome(clean_id, {
                            "state": "failed", "published": False, "aborted": False,
                            "error": "all rename candidates exist", "updatedAt": time.time(),
                        })
                        self.send_json(409, {
                            "error": "all rename candidates exist",
                            "file": self.app.files.rel_url_for_path(dest),
                            "state": "failed",
                        })
                        return
            except Exception as exc:
                if not isinstance(exc, BadRequest):
                    self._write_upload_outcome(clean_id, {
                        "state": "failed", "published": False, "aborted": False,
                        "error": str(exc), "updatedAt": time.time(),
                    })
                raise
            finally:
                if tmp is not None:
                    try:
                        tmp.unlink(missing_ok=True)
                    except OSError:
                        pass

            # Persist durable terminal published state BEFORE removing stage or returning.
            record = {
                "state": "published",
                "published": True,
                "aborted": False,
                "file": self.app.files.rel_url_for_path(final_dest),
                "size": written,
                "bytes": written,
                "updatedAt": time.time(),
            }
            self._clear_cancel(clean_id)
            self._write_upload_outcome(clean_id, record)
            shutil.rmtree(stage, ignore_errors=True)
            self.app.files.notify_search_upsert(final_dest)
        self.send_json(200, {"ok": True, "id": clean_id, **record})

    def api_upload_abort(self) -> None:
        data = self.read_json()
        upload_id = str(data.get("id") or "")
        if not upload_id:
            self.send_json(200, {"ok": True, "state": "aborted-before-publication", "aborted": True, "published": False})
            return
        try:
            clean_id, stage = self._chunk_stage_dir(upload_id)
        except BadRequest:
            self.send_json(200, {"ok": True, "state": "aborted-before-publication", "aborted": True, "published": False})
            return
        # Publish the cancellation intent before waiting for the completion
        # transaction.  Completion observes this marker at its final
        # pre-publication gate, including while waiting on the crop lock.
        self._request_cancel(clean_id)
        with _get_chunk_lock(clean_id):
            outcome = self._read_upload_outcome(clean_id)
            if outcome and outcome.get("state") == "published":
                # Publication already committed; NEVER report aborted or delete the file.
                self._clear_cancel(clean_id)
                self.send_json(200, {"ok": True, "id": clean_id, **outcome})
                return
            record = self._record_aborted_upload(clean_id, stage)
        self.send_json(200, {"ok": True, "id": clean_id, **record})

    def api_save(self) -> None:
        data = self.read_json()
        rel = str(data.get("path", ""))
        target = self.app.files.safe_join(
            "/" + self.app.files.quote_path(rel)
        )
        if not target.is_file():
            self.send_json(404, {"error": "file not found"})
            return
        if self.app.files.classify(target) != "text":
            self.send_json(400, {"error": "not a text file"})
            return
        expected_version = data.get("version")
        # Preserve the pre-revision API for older clients, but still take a
        # current snapshot and perform an atomic CAS so a concurrent writer can
        # never be overwritten between compatibility read and publication.
        if expected_version is None:
            try:
                expected_version = self.app.files.read_text_snapshot(target)["version"]
            except TextFileError as exc:
                self.send_json(
                    exc.status,
                    {"error": str(exc), **exc.details},
                )
                return
        try:
            result = self.app.files.save_text_revision(
                target,
                data.get("content"),
                expected_version,
            )
        except TextFileError as exc:
            self.send_json(
                exc.status,
                {"error": str(exc), **exc.details},
            )
            return
        self.send_json(200, {"ok": True, **result})

    def api_mkdir(self) -> None:
        data = self.read_json()
        base = self.app.files.safe_join(
            "/" + self.app.files.quote_path(str(data.get("path", "")))
        )
        try:
            destination = self.app.files.create_directory(
                base,
                str(data.get("name", "")),
            )
        except FileExistsError:
            self.send_json(409, {"error": "folder already exists"})
            return
        except FileNotFoundError:
            self.send_json(404, {"error": "parent folder not found"})
            return
        self.send_json(
            200,
            {"ok": True, "path": self.app.files.rel_url_for_path(destination)},
        )

    def api_newfile(self) -> None:
        data = self.read_json()
        base = self.app.files.safe_join(
            "/" + self.app.files.quote_path(str(data.get("path", "")))
        )
        try:
            destination = self.app.files.create_file(
                base,
                str(data.get("name", "")),
            )
        except FileExistsError:
            self.send_json(409, {"error": "file already exists"})
            return
        except FileNotFoundError:
            self.send_json(404, {"error": "parent folder not found"})
            return
        self.send_json(
            200,
            {
                "ok": True,
                "edit_url": self.app.files.rel_url_for_path(destination) + "?edit=1",
            },
        )

    def api_rename(self) -> None:
        data = self.read_json()
        target = self.app.files.safe_join_entry(
            "/" + self.app.files.quote_path(str(data.get("path", "")))
        )
        if not target.exists() and not target.is_symlink():
            self.send_json(404, {"error": "not found"})
            return
        try:
            old_rel, destination = self.app.files.rename_item(
                target,
                str(data.get("name", "")),
            )
        except FileExistsError:
            self.send_json(409, {"error": "target exists"})
            return
        new_rel = self.app.files.rel_url_for_entry(destination).lstrip("/")
        if getattr(self.app, "work", None) is not None:
            try:
                self.app.work.notify_moved(old_rel, new_rel)
            except Exception:
                pass
        self.send_json(
            200,
            {"ok": True, "path": self.app.files.rel_url_for_path(destination)},
        )

    def api_copy(self) -> None:
        data = self.read_json()
        dest_dir = self.app.files.resolve_destination_dir(data, current_path if (current_path := str(data.get("dest", data.get("dest_dir", "")))) is not None else "")
        conflict = normalize_conflict(data.get("conflict", "rename"))
        copied = []
        skipped = 0
        for rel in self.app.files.payload_paths(data):
            src = self.app.files.resolve_entry(rel)
            result = self.app.files.copy_item(src, dest_dir, conflict=conflict)
            if result is None:
                skipped += 1
            else:
                copied.append(self.app.files.rel_url_for_entry(result).lstrip("/"))
        self.send_json(200, {"ok": True, "copied": copied, "skipped": skipped})

    def api_move(self) -> None:
        data = self.read_json()
        dest_dir = self.app.files.resolve_destination_dir(data)
        conflict = normalize_conflict(data.get("conflict", "rename"))
        moved = []
        skipped = 0
        for rel in self.app.files.payload_paths(data):
            src = self.app.files.resolve_entry(rel)
            if self.app.files.is_root_entry(src):
                raise BadRequest("cannot move root")
            self.app.files.protect_config_mutation(src)
            old_rel = self.app.files.rel_url_for_entry(src).lstrip("/")
            result = self.app.files.move_item(src, dest_dir, conflict=conflict)
            if result is None:
                skipped += 1
            else:
                new_rel = self.app.files.rel_url_for_entry(result).lstrip("/")
                if getattr(self.app, "work", None) is not None:
                    try:
                        self.app.work.notify_moved(old_rel, new_rel)
                    except Exception:
                        pass
                moved.append(new_rel)
        self.send_json(200, {"ok": True, "moved": moved, "skipped": skipped})

    def api_duplicate(self) -> None:
        data = self.read_json()
        conflict = normalize_conflict(data.get("conflict", "rename"))
        duplicated = []
        skipped = 0
        for rel in self.app.files.payload_paths(data):
            src = self.app.files.resolve_entry(rel)
            if self.app.files.is_root_entry(src):
                raise BadRequest("cannot duplicate root")
            result = self.app.files.copy_item(src, src.parent, name=self.app.files.duplicate_name(src), conflict=conflict)
            if result is None:
                skipped += 1
            else:
                duplicated.append(self.app.files.rel_url_for_entry(result).lstrip("/"))
        self.send_json(200, {"ok": True, "duplicated": duplicated, "skipped": skipped})

    def api_batch_rename(self) -> None:
        data = self.read_json()
        items = data.get("items")
        if not isinstance(items, list) or not items:
            raise BadRequest("items must be a non-empty list")

        planned: List[Tuple[Path, str]] = []
        for item in items:
            if not isinstance(item, dict):
                raise BadRequest("each batch rename item must be an object")
            source = self.app.files.resolve_entry(str(item.get("path", "")))
            planned.append((source, str(item.get("name", ""))))

        try:
            renamed_paths = self.app.files.batch_rename_items(planned)
        except FileExistsError as exc:
            self.send_json(
                409,
                {"error": f"target exists: {Path(exc.filename or str(exc)).name}"},
            )
            return

        renamed = []
        for old_rel, destination in renamed_paths:
            new_rel = self.app.files.rel_url_for_path(destination).lstrip("/")
            if getattr(self.app, "work", None) is not None:
                try:
                    self.app.work.notify_moved(old_rel, new_rel)
                except Exception:
                    pass
            renamed.append({"from": old_rel, "to": new_rel})
        self.send_json(200, {"ok": True, "renamed": renamed})

    def api_extract(self) -> None:
        data = self.read_json()
        archive = self.app.files.resolve_existing(str(data.get("path", "")))
        if not archive.is_file():
            raise BadRequest("archive path must be a file")
        dest = self.app.files.resolve_destination_dir(data, archive.parent.resolve().relative_to(self.app.config.root.resolve()).as_posix())
        conflict = normalize_conflict(data.get("conflict", "rename"))
        result = self.app.files.extract_archive(archive, dest, conflict)
        result["dest"] = self.app.files.rel_url_for_path(dest).lstrip("/")
        self.send_json(200, result)

    def api_archive(self) -> None:
        payload = self.app.files.parse_archive_payload(self)
        md_rel = str(payload.get("mdPath") or "").strip() if isinstance(payload, dict) else ""
        if md_rel:
            md_target = self.app.files.resolve_existing(md_rel)
            if not md_target.is_file():
                raise BadRequest("Markdown path must be an existing file")
            md_dir = md_target.parent.resolve()
            stem = md_target.stem
            default_zip = self.app.files.ensure_under_root(md_dir / f"{stem}.zip")
            conflict_mode = str(payload.get("conflict") or "ask").strip().lower()
            if default_zip.exists() and conflict_mode == "ask":
                ts = int(time.time())
                self.send_json(200, {
                    "ok": False,
                    "conflict": True,
                    "existingName": default_zip.name,
                    "copyName": f"{stem}_{ts}.zip",
                })
                return
            if default_zip.exists() and conflict_mode == "copy":
                ts = int(time.time())
                dest_zip = self.app.files.ensure_under_root(md_dir / f"{stem}_{ts}.zip")
                idx = 1
                while dest_zip.exists():
                    dest_zip = self.app.files.ensure_under_root(md_dir / f"{stem}_{ts}_{idx}.zip")
                    idx += 1
            else:
                dest_zip = default_zip

            arch_paths: List[Path] = [md_target]
            for sub_name in ("assets", f"{stem}_assets", f"{stem}.assets", "images", "img", "media"):
                sub_dir = (md_dir / sub_name).resolve()
                if sub_dir.is_dir():
                    arch_paths.append(sub_dir)
            if hasattr(self, "_compute_md_image_audit"):
                try:
                    audit = self._compute_md_image_audit(md_target)
                    for ref_rel in (audit.get("valid") or []):
                        cand = (md_dir / str(ref_rel).lstrip("/")).resolve()
                        if cand.is_file() and not any(cand == p.resolve() or p.resolve() in cand.parents for p in arch_paths):
                            arch_paths.append(cand)
                except Exception:
                    pass

            tmp_zip = dest_zip.with_name(f".{dest_zip.name}.{os.getpid()}.tmp")
            written_count = 0
            try:
                with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=3) as zf:
                    for p_entry, arc in self.app.files.iter_archive_entries(arch_paths):
                        try:
                            if p_entry.resolve() in {dest_zip.resolve(), tmp_zip.resolve()}:
                                continue
                            if p_entry.is_dir():
                                zf.writestr(arc.rstrip("/") + "/", b"")
                            else:
                                zf.write(p_entry, arc)
                                written_count += 1
                        except Exception:
                            pass
                os.replace(tmp_zip, dest_zip)
                self.app.files.notify_search_upsert(dest_zip)
            finally:
                if tmp_zip.exists():
                    try:
                        tmp_zip.unlink()
                    except OSError:
                        pass
            self.send_json(200, {
                "ok": True,
                "conflict": False,
                "name": dest_zip.name,
                "path": self.app.files.rel_url_for_path(dest_zip).lstrip("/"),
                "filesCount": written_count,
            })
            return
        rels = self.app.files.payload_paths(payload)
        paths = [self.app.files.resolve_existing(rel) for rel in rels]
        fmt = str(payload.get("format", "zip")).lower()
        compression = str(payload.get("compression", "compress")).lower()
        if compression not in {"store", "compress"}:
            raise BadRequest("compression must be store or compress")
        filename, ctype, mode = self.app.files.archive_response_meta(fmt, compression)
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.end_headers()
        if mode == "zip":
            zip_compression = zipfile.ZIP_STORED if compression == "store" else zipfile.ZIP_DEFLATED
            with zipfile.ZipFile(self.wfile, "w", compression=zip_compression, compresslevel=(0 if compression == "store" else 3)) as zf:
                for path, arc in self.app.files.iter_archive_entries(paths):
                    try:
                        if path.is_dir():
                            zf.writestr(arc.rstrip("/") + "/", b"")
                        else:
                            zf.write(path, arc)
                    except Exception:
                        pass
        else:
            with tarfile.open(fileobj=self.wfile, mode=mode) as tf:
                for path, arc in self.app.files.iter_archive_entries(paths):
                    try:
                        tf.add(path, arcname=arc, recursive=False)
                    except Exception:
                        pass

    def api_delete(self) -> None:
        data = self.read_json()
        paths = data.get("paths") or []
        deleted = 0
        for rel in paths:
            target = self.app.files.safe_join_entry("/" + self.app.files.quote_path(str(rel)))
            if self.app.files.is_root_entry(target):
                continue
            self.app.files.protect_config_mutation(target)
            rel_del = self.app.files.rel_url_for_entry(target).lstrip("/")
            if target.is_dir() and not target.is_symlink():
                shutil.rmtree(target)
                deleted += 1
                self.app.files.notify_search_remove(rel_del)
                if getattr(self.app, "work", None) is not None:
                    try:
                        self.app.work.notify_deleted(rel_del)
                    except Exception:
                        pass
            elif target.exists() or target.is_symlink():
                target.unlink()
                deleted += 1
                self.app.files.notify_search_remove(rel_del)
                if getattr(self.app, "work", None) is not None:
                    try:
                        self.app.work.notify_deleted(rel_del)
                    except Exception:
                        pass
        self.send_json(200, {"ok": True, "deleted": deleted})

    def api_zip(self) -> None:
        # Accept form because browser download from fetch is more awkward; JSON fallback too.
        n = self.content_length(max_bytes=MAX_ZIP_PAYLOAD)
        raw = self.read_body_exact(n) if n else b""
        payload = {}
        ctype = self.headers.get("Content-Type", "")
        if "application/json" in ctype:
            payload = json.loads(raw.decode("utf-8", "replace")) if raw else {}
        else:
            form = urllib.parse.parse_qs(raw.decode("utf-8", "replace"))
            payload = json.loads(form.get("payload", ["{}"])[0])
        paths = payload.get("paths") or []
        filename = f"lan-drive-{int(time.time())}.zip"
        self.send_response(200)
        self.send_header("Content-Type", "application/zip")
        self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.end_headers()
        # ZipFile needs seekable output for central directory? It can write to unseekable in py3.5+ via data descriptors.
        with zipfile.ZipFile(self.wfile, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=3) as zf:
            for rel in paths:
                target = self.app.files.safe_join("/" + self.app.files.quote_path(str(rel)))
                if not target.exists():
                    continue
                if target.is_dir():
                    base = target.parent
                    for root, dirs, files in os.walk(target):
                        dirs[:] = [d for d in dirs if not self.app.files.should_hide_entry(Path(root), d)]
                        for fn in files:
                            if self.app.files.should_hide_entry(Path(root), fn):
                                continue
                            p = Path(root) / fn
                            try:
                                arc = p.relative_to(base).as_posix()
                                zf.write(p, arc)
                            except Exception:
                                pass
                else:
                    zf.write(target, target.name)

    def serve_directory(self, path: Path) -> None:
        rel = path.resolve().relative_to(self.app.config.root.resolve()).as_posix()
        if rel == ".": rel = ""
        esc_root = self.app.files.html_escape(str(self.app.config.root))
        esc_rel = self.app.files.html_escape(rel)
        build_stamp = _build_stamp()
        body = f"""
<div class="app explorer-app">
  <header class="top" id="topHeader">
    <div class="top-inner">
      <div class="brand">
        <button id="treeToggleBtn" class="btn icon-only" onclick="toggleTreePane()" title="Toggle folder tree (Ctrl+B)" aria-label="Toggle folder tree" aria-expanded="false" aria-controls="treePane">☰</button>
        <div class="brand-meta"><div class="brand-sub" title="{esc_root}">{esc_root}</div></div>
      </div>
      <div class="nav-cluster" role="group" aria-label="Folder history">
        <button id="navBackBtn" class="btn icon-only" onclick="navHistoryBack()" title="Back (Alt+Left)" aria-label="Back" disabled>←</button>
        <button id="navFwdBtn" class="btn icon-only" onclick="navHistoryForward()" title="Forward (Alt+Right)" aria-label="Forward" disabled>→</button>
        <button id="navUpBtn" class="btn icon-only" onclick="navParentFolder()" title="Parent folder (Alt+Up)" aria-label="Up">↑</button>
      </div>
      <div class="address-wrap" id="addressWrap" title="Click empty area or press Ctrl+L to type a path">
        <nav class="crumbs" id="crumbsBar" aria-label="Breadcrumb">{self.app.views.breadcrumb(rel)}</nav>
        <input id="addressInput" class="address-input hidden" type="text" spellcheck="false" autocomplete="off" placeholder="Enter path, e.g. Photos/2026" aria-label="Folder path">
      </div>
      <div class="search" id="searchCluster" role="search">
        <select id="recursiveDepth" class="search-depth" onchange="changeRecursiveDepth(this)" title="Search scope" aria-label="Search scope">
          <option value="0" data-i18n="scopeHere">Here</option>
          <option value="all" data-i18n="scopeAll">All</option>
          <option value="1">1 lvl</option>
          <option value="2">2 lvl</option>
          <option value="3">3 lvl</option>
        </select>
        <input id="q" type="search" placeholder="Search files... (Ctrl+K)" aria-label="Search files" aria-keyshortcuts="Control+K">
        <span id="searchCount" class="search-count" role="status" aria-live="polite"></span>
        <button id="searchClearBtn" class="btn ghost icon-only hidden" onclick="clearSearchInput()" title="Clear search" aria-label="Clear search">✕</button>
      </div>
      <div class="actions">
        <button id="mobileSearchBtn" class="btn icon-only mobile-only" onclick="toggleMobileSearch()" title="Search files" aria-label="Search" aria-expanded="false" aria-controls="mobileSearchBar">🔍</button>
        <button id="uploadBtn" class="btn" onclick="openUploadDialog()" title="Upload files or folders" aria-label="Upload">⬆️ <span class="label" data-i18n="upload">Upload</span></button>
        <button id="operationsBtn" class="btn operations-center-btn topbar-overflow" type="button" title="File operations" aria-label="Operations" aria-haspopup="dialog" aria-expanded="false" aria-controls="operationsPanel"><span aria-hidden="true">&#8644;</span><span class="label">Operations</span><span id="operationsBadge" class="operations-badge hidden" aria-hidden="true">0</span></button>
        <button id="newFolderTopBtn" class="btn desktop-only topbar-overflow" onclick="mkdir()" title="Create new folder" aria-label="New folder">➕ <span class="label" data-i18n="newFolder">New</span></button>
        <button class="btn terminal-btn desktop-only" onclick="toggleTerminal()" title="Open Terminal &amp; Git" aria-label="Terminal">⌨️ <span class="label">Terminal</span></button>
        <button id="favoritesBtn" class="btn icon-only" type="button" title="Favorites" aria-label="Favorites" aria-expanded="false" aria-controls="favoritesPanel"><span aria-hidden="true">&#9825;</span><span id="favoritesBadge" hidden>0</span></button>
        <button id="optionsBtn" class="btn icon-only" onclick="toggleOptionsMenu(event)" title="View, sort &amp; settings" aria-label="Options" aria-haspopup="dialog" aria-expanded="false" aria-controls="optionsMenu"><span aria-hidden="true">⚙</span></button>
      </div>
    </div>
    <div id="explorerTabsBar" class="explorer-tabs-bar" aria-label="Explorer tabs">
      <div id="explorerTabsList" class="explorer-tabs-list" role="tablist" aria-label="Open folders"></div>
      <label class="sr-only" for="explorerTabSelect">Active Explorer tab</label>
      <select id="explorerTabSelect" class="explorer-tab-select" aria-label="Active Explorer tab"></select>
      <div class="explorer-tab-actions" role="group" aria-label="Explorer tab actions">
        <button id="explorerTabDuplicateBtn" class="btn small icon-only explorer-tab-action" type="button" title="Duplicate tab" aria-label="Duplicate Explorer tab">&#10697;</button>
        <button id="explorerTabNewBtn" class="btn small icon-only explorer-tab-action" type="button" title="New tab" aria-label="New Explorer tab">&#43;</button>
        <button id="explorerTabCloseBtn" class="btn small icon-only explorer-tab-action explorer-tab-close-current" type="button" title="Close current tab" aria-label="Close current Explorer tab">&#10005;</button>
      </div>
    </div>
    <div id="mobileSearchBar" class="mobile-search-bar hidden" role="search" aria-label="Mobile file search">
      <select id="mobileRecursiveDepth" class="search-depth" onchange="changeRecursiveDepth(this)" aria-label="Search depth">
        <option value="0" data-i18n="scopeHere">Here</option><option value="all" data-i18n="scopeAll">All</option><option value="1">1 lvl</option><option value="2">2 lvl</option>
      </select>
      <input id="mobileQ" type="search" placeholder="Search files..." aria-label="Search files">
      <button class="btn icon-only ghost" onclick="clearSearchInput(); toggleMobileSearch(false)" aria-label="Close search">✕</button>
    </div>
    <div class="toolbar" id="subToolbar">
      <div class="mode-toggle" role="group" aria-label="Workspace mode">
        <button data-mode="explorer" class="active" aria-pressed="true" onclick="setAppMode('explorer')" data-i18n="modeExplorer">Explorer</button>
        <button data-mode="gallery" aria-pressed="false" onclick="setAppMode('gallery')" data-i18n="modeGallery">Gallery</button>
      </div>
      <div class="view-toggle desktop-only" role="group" aria-label="View layout">
        <button data-view="grid" onclick="setView('grid')" title="Standard grid">Grid</button>
        <button data-view="details" onclick="setView('details')" title="Detailed table">Details</button>
      </div>
      <div id="galleryFilterBar" class="gallery-filters hidden" role="group" aria-label="Media filter">
        <button data-media="all" class="active" aria-pressed="true" onclick="setMediaFilter('all')" data-i18n="filterAll">All</button>
        <button data-media="image" aria-pressed="false" onclick="setMediaFilter('image')" data-i18n="filterPhotos">Photos</button>
        <button data-media="video" aria-pressed="false" onclick="setMediaFilter('video')" data-i18n="filterVideos">Videos</button>
      </div>
      <select id="sortSelect" class="select desktop-only" onchange="changeSort(this)" title="Sort items" aria-label="Sort items">
        <option value="name-asc">Name A→Z</option>
        <option value="name-desc">Name Z→A</option>
        <option value="mtime-desc">Newest</option>
        <option value="mtime-asc">Oldest</option>
        <option value="size-desc">Largest</option>
        <option value="size-asc">Smallest</option>
        <option value="type-asc">Type A→Z</option>
        <option value="ext-asc">Extension A→Z</option>
      </select>
      <button id="previewPaneBtn" class="btn small desktop-only" onclick="togglePreviewPane()" title="Toggle side preview pane" aria-pressed="false">👁 <span class="label" data-i18n="preview">Preview</span></button>
      <button id="splitPaneBtn" class="btn small" type="button" title="Open split panels" aria-label="Open split panels" aria-controls="splitPaneB" aria-expanded="false" aria-pressed="false">&#9707; <span class="label">Split</span></button>
      <button id="splitPaneCopyBtn" class="btn small split-only hidden" type="button" title="Copy selected to other panel" aria-label="Copy to other panel">⧉→</button>
      <button id="splitPaneMoveBtn" class="btn small split-only hidden" type="button" title="Move selected to other panel" aria-label="Move to other panel">→</button>
      <button id="splitPaneSwapBtn" class="btn small split-only hidden" type="button" title="Swap panel locations" aria-label="Swap panels">⇄</button>
      <button id="refreshBtn" class="btn small icon-only desktop-only" onclick="refreshFolder()" title="Refresh folder (F5)" aria-label="↻ Refresh">↻</button>
      <span id="selCount" class="sub desktop-only"></span>
      <div class="grow"></div>
      <button id="pasteBtn" class="btn small primary hidden" onclick="pasteClipboard()" title="Paste here (Ctrl+V)" aria-label="Paste">📋 <span data-i18n="paste">Paste</span></button>
    </div>
  </header>
  <!-- REG-HEADER-STACK: outside .top (backdrop-filter makes a fixed child anchor to the header) -->
  <div id="selectionBar" class="selection-bar hidden" role="toolbar" aria-label="Selection actions">
      <span id="mobileSelCount" class="mobile-sel-count mobile-only"></span>
      <button class="btn small desktop-only" onclick="selectVisible()" title="Select all (Ctrl+A)" data-i18n="selectAll">Select all</button>
      <button class="btn small ghost desktop-only" onclick="clearSel()" data-i18n="clearSel">Clear</button>
      <button id="previewBtn" class="btn small hidden" onclick="previewSelected()" aria-label="Open">👁 <span data-i18n="open">Open</span></button>
      <button id="downloadBtn" class="btn small hidden" onclick="downloadSelected()" aria-label="Download">⬇️ <span data-i18n="download">Download</span></button>
      <button id="copyBtn" class="btn small desktop-only hidden" onclick="copySel()" title="Copy (Ctrl+C)">📋 <span data-i18n="copy">Copy</span></button>
      <button id="moveBtn" class="btn small desktop-only hidden" onclick="moveSel()" title="Move">➡️ <span data-i18n="move">Move</span></button>
      <button id="renameBtn" class="btn small warn desktop-only hidden" onclick="renameOne()" title="Rename (F2)">✏️ <span data-i18n="rename">Rename</span></button>
      <button id="duplicateBtn" class="btn small desktop-only hidden" onclick="duplicateSel()">⧉ <span data-i18n="duplicate">Duplicate</span></button>
      <button id="batchRenameBtn" class="btn small desktop-only hidden" onclick="batchRenameSel()">🔤 <span data-i18n="batchRename">Batch</span></button>
      <button id="archiveBtn" class="btn small desktop-only hidden" onclick="archiveSelected()">🗜 Zip</button>
      <button id="extractBtn" class="btn small desktop-only hidden" onclick="extractSelected()">📦 <span data-i18n="extract">Extract</span></button>
      <button id="shareBtn" class="btn small desktop-only hidden" onclick="shareOne()">🔗 Link</button>
      <button id="mobileMoreActBtn" class="btn small mobile-only" onclick="openMobileSelectionMenu(event)" aria-label="More actions" aria-haspopup="menu" aria-expanded="false" aria-controls="ctxMenu">⋯ <span data-i18n="more">More</span></button>
      <button id="deleteBtn" class="btn small danger hidden" onclick="deleteSel()" title="Delete (Del)" aria-label="Delete">🗑️ <span data-i18n="delete">Delete</span></button>
    </div>

  <div id="optionsMenu" class="options-menu hidden" role="dialog" aria-labelledby="optionsMenuTitle" onclick="event.stopPropagation()">
    <div class="opt-head">
      <span id="optionsMenuTitle" class="opt-title" data-i18n="optionsTitle">View &amp; Explorer Options</span>
      <button id="optionsCloseBtn" class="btn small icon-only ghost" onclick="closeOptionsMenu(true)" aria-label="Close options">✕</button>
    </div>
    <div class="opt-row">
      <span data-i18n="optViewLayout">Layout</span>
      <div class="view-toggle" role="group" aria-label="View layout">
        <button data-view="grid" onclick="setView('grid')">Grid</button>
        <button data-view="details" onclick="setView('details')">Details</button>
      </div>
    </div>
    <label class="opt-row"><span data-i18n="optSort">Sort by</span><select id="optSortSelect" class="select compact" onchange="changeSort(this)"><option value="name-asc">Name A→Z</option><option value="name-desc">Name Z→A</option><option value="mtime-desc">Newest</option><option value="mtime-asc">Oldest</option><option value="size-desc">Largest</option><option value="size-asc">Smallest</option></select></label>
    <label class="opt-row"><span data-i18n="optFoldersFirst">Folders before files</span><input id="foldersFirst" type="checkbox" onchange="changeFoldersFirst(this)"></label>
    <label class="opt-row"><span data-i18n="optShowHidden">Show hidden &amp; system (this tab)</span><input id="showHiddenToggle" type="checkbox" onchange="toggleShowHidden(this)"></label>
    <label class="opt-row"><span data-i18n="optFolderMosaic">Folder 2×2 preview mosaic</span><input id="folderPreviewToggle" type="checkbox" onchange="toggleFolderPreview(this)"></label>
    <label class="opt-row"><span data-i18n="optThumbFit">Thumbnail framing</span><select id="thumbFit" class="select compact" onchange="changeThumbFit(this)"><option value="contain">Fit (Full)</option><option value="cover">Crop (Fill)</option></select></label>
    <label class="opt-row"><span data-i18n="optPreviewAnim">Mosaic animation</span><select id="previewAnim" class="select compact" onchange="changePreviewAnimation(this)"><option value="none">None</option><option value="fade">Fade</option><option value="flip">Flip</option><option value="slide">Slide</option></select></label>
    <label class="opt-row"><span data-i18n="optPageLimit">Items per page</span><select id="limitSelect" class="select compact" onchange="changeLimit(this)"><option value="100">100</option><option value="220">220</option><option value="500">500</option><option value="1000">1000</option></select></label>
    <label class="opt-row"><span data-i18n="optLanguage">Language</span><select id="langSelect" class="select compact" onchange="setLanguage(this.value)"><option value="en">English</option><option value="vi">Tiếng Việt</option></select></label>
    <label class="opt-row"><span>Density / icon size</span><select id="densitySelect" class="select compact" onchange="changeDensity(this)"><option value="compact">Compact (small icons)</option><option value="comfortable">Comfortable</option></select></label>
    <div id="updateSection" class="opt-update">
      <div class="opt-row"><span><strong>Software update</strong> <span id="updateBadge" class="badge" hidden></span></span>
        <span><button id="updateCheckBtn" class="btn small" type="button">Check for updates</button>
        <button id="updateApplyBtn" class="btn small primary" type="button" hidden>Update &amp; restart</button></span></div>
      <div id="updateCurrent" class="sub">Version…</div>
      <div id="updateStatus" class="sub" role="status" aria-live="polite"></div>
      <div id="updateCommits"></div>
    </div>
    <div id="settingsStatus" class="sub" role="status" aria-live="polite">Browser preferences are device-local; server configuration is separate.</div>
    <div class="opt-actions">
      <button class="btn small" onclick="mkdir(); closeOptionsMenu()">➕ <span data-i18n="newFolder">New Folder</span></button>
      <button class="btn small" onclick="newFile(); closeOptionsMenu()">📝 <span data-i18n="newFile">New File</span></button>
      <button class="btn small" onclick="togglePreviewPane(); closeOptionsMenu()">👁 <span data-i18n="preview">Preview</span></button>
      <button id="optionsRefreshBtn" class="btn small" onclick="refreshFolder(); closeOptionsMenu()">↻ Refresh</button>
      <button class="btn small" onclick="toggleTerminal(); closeOptionsMenu()">⌨️ Terminal</button>
      <button id="optionsOperationsBtn" class="btn small" onclick="closeOptionsMenu(); document.getElementById('operationsBtn')?.click()">&#8644; Operations</button>
      <button class="btn small" onclick="addPreviewExtension(); closeOptionsMenu()">＋ Ext</button>
      <button id="optionsDashboardBtn" class="btn small" onclick="closeOptionsMenu(); window.LanternDashboard?.open?.()">Dashboard</button>
      <button id="optionsAccessBtn" class="btn small" onclick="closeOptionsMenu(); window.LanternWorkspace?.openAccess?.()">🔑 Devices &amp; access</button>
    </div>
  </div>

  <div id="treeBackdrop" class="tree-backdrop hidden" onclick="closeMobileTree(true)" aria-hidden="true"></div>

  <main class="main explorer-shell" id="explorerShell">
    <aside id="treePane" class="tree-pane" aria-label="Folder navigation">
      <div class="tree-head">
        <span id="treeHeadTitle" class="tree-head-title" data-i18n="folders">Folders</span>
        <div class="tree-head-actions">
          <button id="dashboardOpenBtn" class="btn small ghost" type="button" onclick="window.LanternDashboard?.open()" title="Open Dashboard" aria-label="Open Dashboard">Dashboard</button>
          <button class="btn small icon-only ghost" onclick="window.LanternTree?.refresh()" title="Refresh folder tree" aria-label="Refresh folder tree">↻</button>
          <button class="btn small icon-only ghost" onclick="window.LanternTree?.collapseAll()" title="Collapse all branches" aria-label="Collapse all folders">⊟</button>
          <button id="treeCloseBtn" class="btn small icon-only ghost" onclick="toggleTreePane()" title="Close folder tree" aria-label="Close folder tree">✕</button>
        </div>
      </div>
      <div id="treeBody" class="tree-body" role="tree" aria-label="Folder navigation"></div>
      <div id="treeLive" class="sr-only" aria-live="polite" aria-atomic="true"></div>
    </aside>
    <button id="treeReopenHint" class="tree-reopen-hint" type="button" onclick="toggleTreePane()" title="Show folder tree (Ctrl+B)" aria-label="Show folder tree">› Folders</button>
    <div id="treeResizer" class="tree-resizer" title="Drag to resize folder tree" role="separator" aria-orientation="vertical" aria-label="Resize folder tree"></div>
    <div id="browserArea" class="browser-area">
      <section id="grid" class="dropzone grid" role="listbox" aria-multiselectable="true" aria-label="File list" tabindex="0"><div class="skeleton"></div><div class="skeleton"></div><div class="skeleton"></div><div class="skeleton"></div></section>
      <section id="splitPaneB" class="split-pane split-pane-secondary hidden" aria-label="Split pane">
        <div class="split-pane-head">
          <div class="split-pane-nav" role="group" aria-label="Folder history">
            <button id="splitPaneBackBtn" class="btn small icon-only" type="button" title="Back" aria-label="Back">&#8592;</button>
            <button id="splitPaneForwardBtn" class="btn small icon-only" type="button" title="Forward" aria-label="Forward">&#8594;</button>
            <button id="splitPaneUpBtn" class="btn small icon-only" type="button" title="Parent folder" aria-label="Parent folder">&#8593;</button>
          </div>
          <input id="splitPaneAddress" class="split-pane-address" type="text" spellcheck="false" autocomplete="off" aria-label="Folder path" placeholder="Folder path">
          <select id="splitPaneSort" class="select split-pane-sort" title="Sort this panel" aria-label="Sort this panel">
            <option value="name-asc">Name A→Z</option><option value="name-desc">Name Z→A</option><option value="mtime-desc">Newest</option><option value="mtime-asc">Oldest</option><option value="size-desc">Largest</option><option value="size-asc">Smallest</option><option value="type-asc">Type A→Z</option><option value="ext-asc">Extension A→Z</option>
          </select>
          <div class="view-toggle split-pane-view" role="group" aria-label="View layout for this panel"><button type="button" data-view="grid" title="Grid" aria-label="Grid">Grid</button><button type="button" data-view="details" title="Details" aria-label="Details">Details</button></div>
        </div>
        <section id="splitPaneGrid" class="dropzone grid split-pane-grid" role="listbox" aria-multiselectable="true" aria-label="File list" tabindex="0"></section>
        <div class="split-pane-footer">
          <span id="splitPaneStatus" aria-live="polite">0 items</span>
          <button id="splitPaneLoadMoreBtn" class="btn small hidden" type="button">Load more</button>
        </div>
      </section>
      <aside id="sidePreview" class="side-preview" aria-label="File preview">
        <div class="side-title">
          <button id="sideCloseBtn" class="btn small ghost" onclick="closeSidePreview()" title="Close preview (Esc)" aria-label="Close preview">← <span data-i18n="close">Close</span></button>
          <span class="side-title-text" id="sidePreviewTitle" data-i18n="preview">Preview</span>
          <div class="side-nav top" id="sidePreviewActions"></div>
        </div>
        <div class="side-body" id="sidePreviewBody"><div class="side-empty" data-i18n="selectToPreview">Select a file to preview</div></div>
      </aside>
    </div>
  </main>

  <footer id="statusBar" class="status-bar">
    <span id="statusItems">0 items</span>
    <span id="statusSel" class="status-sep hidden"></span>
    <span id="statusClip" class="status-clip hidden"></span>
    <span class="status-grow"></span>
    <span id="buildStamp" class="status-hint" title="Lantern build (git HEAD)">build {build_stamp}</span>
    <span id="statusHint" class="status-hint">F2 Rename · Ctrl+C/X/V · Ctrl+L Address · Space Preview</span>
    <button type="button" id="sysTelemetryPill" class="sys-telemetry-pill" onclick="window.LanternDashboard?.togglePopover?.(this)" title="Machines" aria-label="Machines">💻 <span>System</span></button>
  </footer>
  <div id="a11yLive" class="sr-only" aria-live="polite" aria-atomic="true"></div>
</div>
<div id="favoritesBackdrop" class="favorites-backdrop" aria-hidden="true"></div>
<aside id="favoritesPanel" class="favorites-panel" role="dialog" aria-modal="false" aria-labelledby="favoritesTitle">
  <div class="favorites-head"><strong id="favoritesTitle">Favorites</strong><button id="favoritesCloseBtn" type="button" class="btn small" aria-label="Close Favorites">Close</button></div>
  <div id="favoritesStatus" role="status" aria-live="polite"></div>
  <div id="favoritesList" aria-label="Saved favorites"></div>
</aside>
<div id="operationsBackdrop" class="operations-backdrop hidden" aria-hidden="true"></div>
<aside id="operationsPanel" class="operations-panel hidden" role="dialog" aria-modal="false" aria-labelledby="operationsTitle" aria-describedby="operationsStatus">
  <div class="operations-head">
    <div>
      <div id="operationsTitle" class="operations-title">File operations</div>
      <div id="operationsStatus" class="operations-status" aria-live="polite">0 recent operations</div>
    </div>
    <div class="operations-head-actions">
      <button id="operationsClearBtn" class="btn small ghost hidden" type="button" title="Hide finished operations from this list" aria-label="Clear finished operations">Clear finished</button>
      <button id="operationsRefreshBtn" class="btn small icon-only ghost" type="button" title="Refresh operations" aria-label="Refresh operations">&#8635;</button>
      <button id="operationsCloseBtn" class="btn small icon-only" type="button" title="Close operations" aria-label="Close operations">&#10005;</button>
    </div>
  </div>
  <div id="operationsEmpty" class="operations-empty">Copy and move jobs will appear here.</div>
  <div id="operationsList" class="operations-list" aria-label="Operation history"></div>
</aside>
<input id="fileInput" class="hidden" type="file" multiple>
<input id="folderInput" class="hidden" type="file" webkitdirectory directory multiple>
<div id="modal" class="modal" role="dialog" aria-modal="true" aria-labelledby="modalTitle" onclick="if(event.target===this)closeModal()">
  <div class="modal-box">
    <div class="modal-head">
      <div class="modal-title-wrap"><div id="modalTitle" class="modal-title"></div><div id="modalMeta" class="modal-meta"></div></div>
      <div class="actions">
        <div id="modalImageTools" class="media-tools hidden">
          <button class="btn small icon-only" onclick="window.LanternMedia?.zoomBy(-0.25)" title="Zoom out (-)" aria-label="Zoom out">−</button>
          <button id="modalZoomLabel" class="btn small" onclick="window.LanternMedia?.resetZoom()" title="Fit to screen (0)" aria-label="Fit to screen">Fit</button>
          <button class="btn small" onclick="window.LanternMedia?.setActualSize()" title="Actual size 100% (1)" aria-label="Actual size 100%">1:1</button>
          <button class="btn small icon-only" onclick="window.LanternMedia?.zoomBy(0.25)" title="Zoom in (+)" aria-label="Zoom in">＋</button>
          <button class="btn small icon-only" onclick="window.LanternMedia?.rotateBy(90)" title="Rotate 90° (R)" aria-label="Rotate 90 degrees">↻</button>
        </div>
        <select id="modalVideoSpeed" class="select compact hidden" onchange="window.LanternMedia?.setVideoSpeed(this.value)" title="Playback speed" aria-label="Playback speed">
          <option value="0.5">0.5×</option><option value="0.75">0.75×</option><option value="1" selected>1×</option><option value="1.25">1.25×</option><option value="1.5">1.5×</option><option value="2">2×</option>
        </select>
        <button id="modalCropBtn" class="btn small hidden" onclick="cropViewedImage()" title="Crop into a new image" aria-label="Crop into a new image">✂ Crop</button>
        <button id="modalCropOverwriteBtn" class="btn small hidden" onclick="cropViewedImage(true)" title="Crop and overwrite original" aria-label="Crop and overwrite original">✂ Overwrite</button>
        <button class="btn small icon-only" onclick="window.LanternMedia?.toggleFullscreen()" title="Fullscreen (F)" aria-label="Toggle fullscreen">⛶</button>
        <button id="modalPrevBtn" class="btn small icon-only" onclick="stepMedia(-1,event)" title="Previous (Left)" aria-label="Previous media">←</button>
        <button id="modalNextBtn" class="btn small icon-only" onclick="stepMedia(1,event)" title="Next (Right)" aria-label="Next media">→</button>
        <button id="modalCloseBtn" class="btn small icon-only" onclick="closeModal()" title="Close (Esc)" aria-label="Close viewer">✕</button>
      </div>
    </div>
    <div class="modal-stage">
      <button id="modalPrevFloat" class="modal-nav modal-prev" onclick="stepMedia(-1,event)" title="Previous" aria-label="Previous media">‹</button>
      <div id="modalBody" class="modal-body"></div>
      <button id="modalNextFloat" class="modal-nav modal-next" onclick="stepMedia(1,event)" title="Next" aria-label="Next media">›</button>
    </div>
  </div>
</div>
<div id="quickLookModal" class="modal quick-look-modal" role="dialog" aria-modal="true" aria-hidden="true" aria-labelledby="quickLookTitle">
  <div class="quick-look-box">
    <div class="modal-head quick-look-head">
      <div class="modal-title-wrap">
        <div id="quickLookTitle" class="modal-title">Quick Look</div>
        <div id="quickLookMeta" class="modal-meta">Preview</div>
      </div>
      <div class="actions quick-look-actions">
        <a id="quickLookOpenBtn" class="btn small" href="#" target="_blank" rel="noopener">Open</a>
        <button id="quickLookCloseBtn" class="btn small icon-only quick-look-close" type="button" aria-label="Close Quick Look" title="Close (Space or Esc)">?</button>
      </div>
    </div>
    <div id="quickLookBody" class="quick-look-body"></div>
  </div>
</div>
<div id="uploadModal" class="upload-backdrop" role="dialog" aria-modal="true" aria-labelledby="uploadTargetTitle" onclick="if(event.target===this)closeUploadDialog()">
  <div class="upload-box">
    <div class="upload-head">
      <div><div id="uploadTargetTitle" class="upload-title">⬆️ Upload to: /{esc_rel}</div><div class="sub" data-i18n="uploadSub">Drop files or folders anytime. Large files (≥32 MB) upload in resumable 16 MB chunks.</div></div>
      <div style="display:flex;gap:6px"><button class="btn small ghost" onclick="closeUploadDialog()" title="Minimize to background" aria-label="Minimize upload dialog">—</button><button id="uploadCloseBtn" class="btn small" onclick="closeUploadDialog()" aria-label="Close upload dialog">✕</button></div>
    </div>
    <div class="upload-body">
      <div id="uploadDrop" class="upload-drop" role="button" tabindex="0" aria-label="Drop files or folders here"><div><div class="upload-plus">＋</div><b data-i18n="dropHere">Drop files or folders here</b><div data-i18n="orPickBelow">or use the buttons below</div></div></div>
      <div class="upload-options">
        <button class="btn" onclick="pickUploadFiles()" data-i18n="selectFiles">Select Files</button>
        <button class="btn" onclick="pickUploadFolder()" data-i18n="selectFolder">Select Folder</button>
        <label class="checkline"><span data-i18n="onConflict">On conflict:</span> <select id="uploadConflict" class="select compact"><option value="ask">Ask</option><option value="overwrite">Overwrite</option><option value="skip">Skip</option><option value="rename">Auto-rename</option></select></label>
        <button id="uploadPauseBtn" class="btn small hidden" onclick="window.LanternUpload?.togglePause()">⏸ Pause</button>
        <button id="uploadRetryBtn" class="btn small warn hidden" onclick="window.LanternUpload?.retryFailed()">↻ Retry Failed</button>
      </div>
      <div id="uploadQueue" class="upload-queue"></div>
    </div>
    <div class="upload-foot">
      <div id="uploadSummary" class="upload-summary">0 files</div>
      <div class="upload-progress"><span id="uploadModalBar"></span></div>
      <button class="btn ghost" onclick="clearUploadQueue()" data-i18n="clearSel">Clear</button>
      <button id="uploadStartBtn" class="btn primary" onclick="startUploadQueue()" data-i18n="startUpload">Start Upload</button>
    </div>
  </div>
</div>
<button type="button" id="uploadFloatPill" class="upload-float-pill hidden" onclick="openUploadDialog()" title="Open upload queue" aria-label="Open upload queue">
  <span id="uploadFloatText">⬆️ Uploading...</span>
  <div class="upload-float-bar"><span id="uploadFloatFill"></span></div>
</button>
<div id="propsModal" class="modal" role="dialog" aria-modal="true" aria-labelledby="propsTitle" onclick="if(event.target===this)closePropsModal()">
  <div class="props-box">
    <div class="modal-head"><div id="propsTitle" class="modal-title">Properties</div><button id="propsCloseBtn" class="btn small" onclick="closePropsModal()" aria-label="Close properties">✕</button></div>
    <div id="propsBody" class="props-body"></div>
  </div>
</div>
<div id="termDrawer" class="term-drawer" style="height:{int(self.app.config.terminal_start_height_px)}px" role="region" aria-label="Terminal and source control"></div>
<div id="ctxMenu" class="ctx-menu hidden" role="menu" aria-label="File actions" onclick="event.stopPropagation()">
  <button role="menuitem" tabindex="-1" data-act="selectAll" onclick="contextAction('selectAll')">☑️ <span data-i18n="selectAll">Select all</span></button>
  <button role="menuitem" tabindex="-1" data-act="clearSel" onclick="contextAction('clearSel')">⬜ <span data-i18n="clearSel">Clear selection</span></button>
  <button role="menuitem" tabindex="-1" data-act="open" onclick="contextAction('open')">↗ <span data-i18n="open">Open</span></button>
  <button role="menuitem" tabindex="-1" data-act="openTab" onclick="contextAction(\'openTab\')">&#128441; Open in Explorer tab</button>
  <button role="menuitem" tabindex="-1" data-act="openOtherPane" onclick="contextAction(\'openOtherPane\')">&#9707; Open in other pane</button>
  <button role="menuitem" tabindex="-1" data-act="preview" onclick="contextAction('preview')">👁 <span data-i18n="preview">Quick Preview</span></button>
  <button role="menuitem" tabindex="-1" data-act="edit" onclick="contextAction('edit')">📝 Edit</button>
  <button role="menuitem" tabindex="-1" data-act="rename" onclick="contextAction('rename')">✏️ <span data-i18n="rename">Rename</span> (F2)</button>
  <button role="menuitem" tabindex="-1" data-act="download" onclick="contextAction('download')">⬇️ <span data-i18n="download">Download</span></button>
  <button role="menuitem" tabindex="-1" data-act="copy" onclick="contextAction('copy')">📋 <span data-i18n="copy">Copy</span> (Ctrl+C)</button>
  <button role="menuitem" tabindex="-1" data-act="cut" onclick="contextAction('cut')">✂️ Cut (Ctrl+X)</button>
  <button role="menuitem" tabindex="-1" data-act="paste" onclick="contextAction('paste')">📥 <span data-i18n="paste">Paste</span> (Ctrl+V)</button>
  <button role="menuitem" tabindex="-1" data-act="move" onclick="contextAction('move')">➡️ <span data-i18n="move">Move</span>...</button>
  <button role="menuitem" tabindex="-1" data-act="duplicate" onclick="contextAction('duplicate')">⧉ <span data-i18n="duplicate">Duplicate</span></button>
  <button role="menuitem" tabindex="-1" data-act="batch" onclick="contextAction('batch')">🔤 <span data-i18n="batchRename">Batch Rename</span></button>
  <button role="menuitem" tabindex="-1" data-act="archive" onclick="contextAction('archive')">🗜 Archive (Zip/Tar)</button>
  <button role="menuitem" tabindex="-1" data-act="extract" onclick="contextAction('extract')">📦 <span data-i18n="extract">Extract</span></button>
  <button role="menuitem" tabindex="-1" data-act="share" onclick="contextAction('share')">🔗 Copy Link</button>
  <button role="menuitem" tabindex="-1" data-act="favorite" onclick="contextAction('favorite')">Favorite / Unfavorite</button>
  <button role="menuitem" tabindex="-1" data-act="properties" onclick="contextAction('properties')">ℹ️ Properties</button>
  <button role="menuitem" tabindex="-1" data-act="delete" class="danger" onclick="contextAction('delete')">🗑 <span data-i18n="delete">Delete</span> (Del)</button>
</div>
<div id="toast" class="toast" role="status" aria-live="polite"></div>
"""
        self.send_bytes(200, self.app.views.page_shell(self.app.config.title, body, "/" + rel), "text/html; charset=utf-8")

    def serve_editor(self, path: Path) -> None:
        if not path.is_file():
            self.send_error(404, "file not found"); return
        if self.app.files.classify(path) != "text":
            self.send_error(400, "not editable text"); return
        st = path.stat()
        if st.st_size > MAX_TEXT_PREVIEW:
            self.send_error(413, "text file too large to edit safely"); return
        rel = path.resolve().relative_to(self.app.config.root.resolve()).as_posix()
        is_markdown = path.suffix.lower() in {".md", ".markdown"}
        try:
            document = (
                read_markdown_document(path)
                if is_markdown
                else self.app.files.read_text_snapshot(path)
            )
            content = document["content"]
            version = document["version"]
        except (MarkdownEditorError, TextFileError) as e:
            self.send_error(e.status, str(e)); return
        except Exception as e:
            self.send_error(500, f"cannot read file: {e}"); return
        parent = Path(rel).parent.as_posix()
        back = "/" if parent == "." else "/" + self.app.files.quote_path(parent) + "/"
        body = f"""
<div class="editor">
  <div class="editorbar">
    <a class="btn" href="{back}">↩ Back</a>
    {f'<a class="btn" href="/api/plugin/preview?p={urllib.parse.quote(rel)}">Preview</a>' if is_markdown else ''}
    <div class="title">📝 {self.app.files.html_escape(rel)}</div>
    <div class="grow"></div>
    <span id="saveStatus" class="sub"></span>
    <button class="btn" type="button" onclick="toggleTerminal()">⌨️ Terminal</button>
    <button class="btn primary" onclick="saveEdit()">💾 Save</button>
  </div>
  <textarea id="editarea" class="editarea" spellcheck="false">{self.app.files.html_escape(content)}</textarea>
</div>
<div id="termDrawer" class="term-drawer" style="height:{int(self.app.config.terminal_start_height_px)}px" role="region" aria-label="Terminal and source control"></div>
<div id="toast" class="toast"></div>
<script>
const markdownSource = {self.app.files.json_dumps(is_markdown)};
let sourceVersion = {self.app.files.json_dumps(version)};
document.body.dataset.lanternChatKind = markdownSource ? "markdown" : "file";
document.body.dataset.lanternChatPath = {self.app.files.json_dumps(rel)};
if (window.APP) window.APP.currentPath = {self.app.files.json_dumps("" if parent == "." else parent)};
async function saveEdit(){{
  const st=document.getElementById('saveStatus'); st.textContent='Saving...';
  try{{
    const data={{path:{self.app.files.json_dumps(rel)},content:document.getElementById('editarea').value,version:sourceVersion}};
    const r=await fetch(markdownSource?'/api/md/save':'/api/save',{{
      method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify(data)
    }});
    const j=await r.json();
    if(r.status===409)throw new Error('Conflict: file changed on disk or another client. Your draft is retained; reload to reconcile.');
    if(!r.ok||j.error) throw new Error(j.error||r.statusText);
    sourceVersion=j.version;
    st.textContent='Saved'; setTimeout(()=>st.textContent='',2000);
  }}catch(e){{ st.textContent='Error: '+e.message; }}
}}
document.addEventListener('keydown',e=>{{if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==='s'){{e.preventDefault();saveEdit();}}}});
</script>
"""
        self.send_bytes(200, self.app.views.page_shell(f"Edit {path.name}", body, "/" + rel), "text/html; charset=utf-8")

    def serve_file(self, path: Path) -> None:
        # Revalidate images that external editors (Paint, Photoshop, etc.)
        # rewrite in place. Versioned list URLs avoid stale decoded bitmaps.
        mime = mimetypes.guess_type(str(path))[0] or ""
        self.serve_static_file(path, download=False,
                               cache_control="no-cache" if mime.startswith("image/") else None)

    def serve_static_file(self, path: Path, download: bool = False, ctype: Optional[str] = None, cache_control: Optional[str] = None) -> None:
        # PWA (REG-PWA-INSTALL): the service worker script lives under
        # /static/ but must control the root scope, which browsers only
        # allow with Service-Worker-Allowed. Exact app asset only, never
        # a user file that happens to be named sw.js.
        try:
            is_service_worker = path.resolve() == (self.app.static_dir / "sw.js").resolve()
        except Exception:
            is_service_worker = False
        st = path.stat()
        ctype = ctype or mimetypes.guess_type(str(path))[0] or "application/octet-stream"
        raw_etag = f'"{self.app.files.file_etag(path, st)}"'
        variant = (
            not download
            and not (self.headers.get("Range") or "")
            and 1024 <= st.st_size <= 8 * 1024 * 1024
            and self._is_compressible_ctype(ctype)
        )
        etag = raw_etag
        if variant and not raw_etag.startswith("W/"):
            # Identity and gzip representations share bytes but not wire
            # representation; use a weak validator for both variants.
            etag = "W/" + raw_etag
        if self.headers.get("If-None-Match") in {raw_etag, etag}:
            self.send_response(304)
            if variant:
                self.send_header("Vary", "Accept-Encoding")
            self.send_header("ETag", etag)
            if cache_control:
                self.send_header("Cache-Control", cache_control)
            if is_service_worker:
                self.send_header("Service-Worker-Allowed", "/")
            self.end_headers(); return

        range_header = self.headers.get("Range")
        if (
            not download
            and not range_header
            and 1024 <= st.st_size <= 8 * 1024 * 1024
            and hasattr(self, "_accepts_gzip")
            and self._accepts_gzip()
            and self._is_compressible_ctype(ctype)
        ):
            raw_bytes = path.read_bytes()
            gz_bytes = gzip.compress(raw_bytes, compresslevel=5)
            if len(gz_bytes) < len(raw_bytes):
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Encoding", "gzip")
                self.send_header("Vary", "Accept-Encoding")
                self.send_header("Content-Length", str(len(gz_bytes)))
                self.send_header("ETag", etag)
                self.send_header("Last-Modified", email.utils.formatdate(st.st_mtime, usegmt=True))
                if cache_control:
                    self.send_header("Cache-Control", cache_control)
                if is_service_worker:
                    self.send_header("Service-Worker-Allowed", "/")
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(gz_bytes)
                return
        start, end = 0, st.st_size - 1
        status = 200
        if range_header:
            m = re.match(r"bytes=(\d*)-(\d*)", range_header.strip())
            if m:
                a, b = m.group(1), m.group(2)
                if a == "" and b:
                    length = int(b)
                    start = max(0, st.st_size - length)
                else:
                    start = int(a or 0)
                    end = int(b) if b else st.st_size - 1
                if start >= st.st_size or end < start:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{st.st_size}")
                    self.end_headers(); return
                end = min(end, st.st_size - 1)
                status = 206

        length = max(0, end - start + 1)
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(length))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("ETag", etag)
        if variant:
            self.send_header("Vary", "Accept-Encoding")
        self.send_header("Last-Modified", email.utils.formatdate(st.st_mtime, usegmt=True))
        if cache_control:
            self.send_header("Cache-Control", cache_control)
        if is_service_worker:
            self.send_header("Service-Worker-Allowed", "/")
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{st.st_size}")
        if download:
            safe_ascii = path.name.encode("ascii", "ignore").decode("ascii").replace('"', "_").replace("\r", "").replace("\n", "") or "download"
            utf8_name = urllib.parse.quote(path.name, safe="")
            self.send_header("Content-Disposition", f'attachment; filename="{safe_ascii}"; filename*=UTF-8\'\'{utf8_name}')
        self.end_headers()
        if self.command == "HEAD":
            return
        with open(path, "rb") as f:
            f.seek(start)
            remaining = length
            while remaining > 0:
                chunk = f.read(min(CHUNK_SIZE, remaining))
                if not chunk:
                    break
                try:
                    self.wfile.write(chunk)
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    break
                remaining -= len(chunk)
