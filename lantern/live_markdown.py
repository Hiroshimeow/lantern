"""Live Markdown editing: project .md is authoritative, md_temp is an accepted snapshot.

A write from the browser updates the real .md with compare-and-swap. Pi edits
that same real path through its native edit tool; VS Code changes are observed
by reading the real file. Ctrl+S accepts the current bytes into md_temp only.

v7.92 upgrades:
- 90-second idle-timer coalescing: a change within 90s of the previous change updates the
  latest version in place (timer restarts on every change); after 90s idle a new version opens.
- Automatic migration of md_temp baseline and md_versions history when a .md file is
  renamed or moved (via inode + SHA-256 tracking and explicit Explorer hooks).
- Automatic garbage collection of orphaned / ghost md_temp and md_versions folders.
- Concurrent user Save / Undo and shadow-draft 3-way merge while Lanbot is editing.
"""
from __future__ import annotations

import datetime
import hashlib
import json
import os
import shutil
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Iterable
from uuid import UUID, uuid4

from .text_file import (
    MAX_TEXT_FILE_BYTES, TextFileError, read_text_snapshot,
    patch_text_cas, save_text_cas, snapshot_from_bytes,
)
from . import markdown_merge as merge3
from .roots import RootSet
from .working_copy import WorkingCopyError

VERSION_COALESCE_WINDOW_SEC = 90.0
AUTO_CACHE_MAX_AGE_SEC = 72 * 3600.0     # opening a file caches siblings changed in the last 72 h
CACHE_MAX_FILES = 50                    # per action, newest first
AUTO_CACHE_REPEAT_SEC = 30.0
ORPHAN_GC_INTERVAL_SEC = 60.0


def _normalize_line_endings(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")



class LiveMarkdownStore:
    live = True
    _normalized_text = staticmethod(_normalize_line_endings)

    def __init__(self, root: "Path | RootSet", work_dir: Path, suffixes: Iterable[str],
                 *, max_bytes: int = MAX_TEXT_FILE_BYTES):
        self.roots = root if isinstance(root, RootSet) else RootSet([root])
        self.root = self.roots.primary
        self.legacy_dir = Path(work_dir).expanduser().resolve()
        self.temp_dir = self.legacy_dir / "md_temp"
        self.temp_dir.mkdir(parents=True, exist_ok=True)
        self.versions_dir = self.legacy_dir / "md_versions"
        self.versions_dir.mkdir(parents=True, exist_ok=True)
        self.max_bytes = int(max_bytes)
        self.suffixes = frozenset(s.lower() for s in suffixes)
        self.lock = threading.RLock()
        self.turns: dict[str, str] = {}
        self._deferred: dict[str, dict[str, dict[str, Any]]] = {}   # saves waiting for the bot to finish
        self._lock_timers: dict[tuple[str, str], threading.Timer] = {}
        self._auto_cache_seen: dict[str, float] = {}
        self._status_cache: dict[str, tuple[tuple, str]] = {}
        self.lock_flush_delay = 0.2
        self._last_gc_ts: float = 0.0
        # Fail closed before a trusted prompt provides its origin-derived scope.
        self.active_scope = "lan"
        self.active_tools: tuple[str, ...] = ("read", "grep", "find", "ls")
        self.guard_path = self.temp_dir / ("live-guard-" +
            hashlib.sha256(os.path.normcase(str(self.root)).encode()).hexdigest()[:12] + ".json")
        self._write_guard()

    def _compute_identifier(self, logical: str) -> str:
        # Keyed by the real root and the path inside it, so a root's label never matters.
        try:
            root, rest = self.roots.root_for_parts([p for p in logical.split("/") if p])
        except PermissionError:
            root, rest = self.root, (logical,)
        key = os.path.normcase(str(root)) + "\0" + os.path.normcase("/".join(rest))
        return hashlib.sha256(key.encode("utf-8")).hexdigest()[:20]

    def _real(self, logical: str) -> Path:
        """Resolve a logical path using the same mount policy as file operations."""
        from .files.path_policy import PathPolicy
        try:
            return PathPolicy(self.roots).from_logical_path(logical.strip())
        except (PermissionError, ValueError) as exc:
            raise WorkingCopyError(403, "Markdown path escapes project root") from exc

    def _resolve(self, rel: str) -> tuple[str, Path, str, Path]:
        if not isinstance(rel, str) or not rel.strip():
            raise WorkingCopyError(400, "Markdown path is required")
        candidate = self._real(rel)
        try:
            logical = self.roots.logical(candidate)
        except ValueError as exc:
            raise WorkingCopyError(403, "Markdown path escapes project root") from exc
        if candidate.suffix.lower() not in self.suffixes:
            raise WorkingCopyError(415, "Only Markdown files can use live diff")
        identifier = self._compute_identifier(logical)
        return logical, candidate, identifier, self.temp_dir / identifier / candidate.name

    @staticmethod
    def _pane_id(value: str) -> str:
        try:
            if not isinstance(value, str):
                raise ValueError("invalid type")
            parsed = UUID(value)
            if parsed.version != 4 or str(parsed) != value.lower():
                raise ValueError("not a canonical UUID v4")
            return str(parsed)
        except (TypeError, ValueError, AttributeError) as exc:
            raise WorkingCopyError(400, "paneInstanceId must be a UUID v4") from exc

    def _pane_paths(self, identifier: str, pane_instance_id: str) -> tuple[Path, Path, str]:
        pane_id = self._pane_id(pane_instance_id)
        directory = self.temp_dir / identifier / "panes" / pane_id
        return directory / ".user_draft.md", directory / "draft.json", pane_id

    def _pane_meta(self, draft_path: Path, meta_path: Path, pane_id: str) -> dict[str, Any] | None:
        if not draft_path.exists() and not meta_path.exists():
            return None
        if not draft_path.is_file() or not meta_path.is_file():
            raise WorkingCopyError(409, "Pane draft is incomplete; recovery required",
                                   reason="pane_draft_incomplete", paneInstanceId=pane_id)
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            expected = meta["baseVersion"]
            if (meta.get("paneInstanceId") != pane_id
                    or not isinstance(expected, str) or len(expected) != 64
                    or any(char not in "0123456789abcdef" for char in expected)):
                raise ValueError("invalid pane draft metadata")
            return meta
        except (ValueError, TypeError, KeyError, OSError) as exc:
            raise WorkingCopyError(409, "Pane draft metadata cannot be trusted",
                                   reason="pane_draft_incomplete", paneInstanceId=pane_id) from exc

    def _save_pane_meta(self, path: Path, meta: dict[str, Any]) -> None:
        self._atomic_copy_bytes(path, json.dumps(meta, sort_keys=True).encode("utf-8"))

    @staticmethod
    def _pane_base_path(draft_path: Path) -> Path:
        """The source text a pane draft was based on, for merging after outside edits."""
        return draft_path.with_name(".base.md")

    def _drop_pane_draft(self, draft_path: Path, meta_path: Path) -> None:
        for path in (draft_path, meta_path, self._pane_base_path(draft_path)):
            path.unlink(missing_ok=True)
        try:
            draft_path.parent.rmdir()
        except OSError:
            pass

    def _pane_open(self, draft_path: Path, meta_path: Path, pane_id: str,
                   current_version: str) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        """Return (meta, draft). A draft holding no edits follows the file instead of going stale."""
        meta = self._pane_meta(draft_path, meta_path, pane_id)
        if meta is None:
            return None, None
        draft = self._read_real(draft_path)
        if draft["version"] == meta["baseVersion"] != current_version:
            self._drop_pane_draft(draft_path, meta_path)
            return None, None
        return meta, draft

    def _pane_adopt_real(self, draft_path: Path, meta_path: Path, pane_id: str,
                         raw: bytes, version: str) -> dict[str, Any]:
        """Start a pane draft from the source file exactly as it is on disk."""
        draft_path.parent.mkdir(parents=True, exist_ok=True)
        self._atomic_copy_bytes(draft_path, raw)
        self._atomic_copy_bytes(self._pane_base_path(draft_path), raw)
        meta = {"paneInstanceId": pane_id, "baseVersion": version, "updatedAt": time.time()}
        self._save_pane_meta(meta_path, meta)
        return meta

    def _draft_on_current(self, draft_path: Path, meta: dict[str, Any] | None,
                          current_text: str, draft_text: str
                          ) -> tuple[str, list[tuple[str, str]]]:
        """The draft's text carried onto the file as it is now, plus what still conflicts.

        A draft keeps the text it was typed on (its base).  Where the file moved on
        since, outside text is taken in and only the user's own edits remain, so
        saving a stale draft can never put older text back over newer text.  An edit
        on the same lines as an outside change stays in the draft and is reported as
        an (outside text, user text) pair that must be a conflict, not a write.
        """
        # A conflict reported by an earlier save stays held until the user chooses.
        held = [(str(a), str(b)) for a, b in (meta or {}).get("held", [])]
        base_file = self._pane_base_path(draft_path)
        if not base_file.is_file():
            return draft_text, held
        base_text = self._read_real(base_file)["content"]
        if merge3._norm(base_text) == merge3._norm(current_text):
            return draft_text, held
        carried = merge3.merge(base_text, current_text, draft_text)
        by_id = {c.id: c for c in carried.clusters}
        held += [(by_id[cid].i_text, by_id[cid].u_text) for cid in carried.pending
                 if cid in by_id and by_id[cid].kind == merge3.CONFLICT]
        return carried.new_u, held

    def _checkpoint_version(self, identifier: str, raw: bytes) -> None:
        """Keep text about to be replaced on disk recoverable from the Version menu."""
        version = hashlib.sha256(raw).hexdigest()
        entries = self._load_version_index(identifier)
        if any(str(e.get("version") or "") == version for e in entries):
            # A deliberate Restore/Discard is recoverable even if its prior real
            # contents were still inside the current automatic version window.
            # Do not protect ordinary observations or Save operations.
            if entries and str(entries[-1].get("version") or "") == version and not entries[-1].get("isInitial"):
                entries[-1]["isCheckpoint"] = True
                self._save_version_index(identifier, entries)
            return
        # An initial-type entry is never coalesced away by a save in the next minute.
        self._record_version_snapshot(identifier, raw, is_initial=True)

    def _pane_get(self, logical: str, real: Path, identifier: str, temp: Path,
                  pane_instance_id: str) -> dict[str, Any]:
        draft_path, meta_path, pane_id = self._pane_paths(identifier, pane_instance_id)
        baseline = self._baseline(real, identifier, temp, logical=logical)
        current = self._read_real(real)
        self._observe_real(identifier, real)
        meta, draft = self._pane_open(draft_path, meta_path, pane_id, current["version"])
        stale = bool(draft and meta["baseVersion"] != current["version"]
                     and draft["version"] != current["version"])
        work = None
        base_path = self._pane_base_path(draft_path)
        if draft and (draft["version"] != baseline["version"] or stale):
            work = {
                "content": draft["content"], "hash": draft["version"],
                "baseVersion": meta["baseVersion"], "realContent": current["content"],
                "realHash": current["version"], "userContent": draft["content"],
                "userHash": draft["version"], "hasConflict": stale,
                "baseContent": (self._read_real(base_path)["content"]
                                if stale and base_path.is_file() else None),
                "updatedAt": meta["updatedAt"],
            }
        elif current["version"] != baseline["version"]:
            work = {
                "content": current["content"], "hash": current["version"],
                "baseVersion": baseline["version"], "realContent": current["content"],
                "realHash": current["version"], "userContent": None,
                "userHash": None, "hasConflict": False,
                "updatedAt": real.stat().st_mtime,
            }
        merge_info = None
        if work is not None:
            effective, held = (self._draft_on_current(draft_path, meta, current["content"], draft["content"])
                               if draft else (current["content"], []))
            merge_info = [c.public() for c in merge3.analyse(baseline["content"], current["content"], effective, held)]
        return {
            "path": logical, "live": True, "paneInstanceId": pane_id,
            "merge": merge_info,
            "realPath": str(real), "tempPath": str(temp),
            "currentVersion": draft["version"] if draft else current["version"],
            "realVersion": current["version"], "realContent": current["content"],
            "saved": baseline, "work": work,
            "userDraft": ({
                "content": draft["content"], "version": draft["version"],
                "hash": draft["version"], "baseVersion": meta["baseVersion"],
                "updatedAt": meta["updatedAt"],
            } if draft else None),
            "turnActive": identifier in self.turns,
            "state": "pending" if work else "clean",
        }

    def _pane_stage(self, logical: str, real: Path, identifier: str, temp: Path,
                    pane_instance_id: str, *, content: str | None = None,
                    patches: list[dict[str, Any]] | None = None,
                    expect_hash: str | None, base_version: str,
                    user_draft: bool, lock: bool = False) -> dict[str, Any]:
        if not user_draft:
            raise WorkingCopyError(400, "Pane writes must stage a userDraft",
                                   reason="pane_requires_draft")
        if patches is None and not isinstance(content, str):
            raise WorkingCopyError(400, "Pane draft content must be a string")
        draft_path, meta_path, pane_id = self._pane_paths(identifier, pane_instance_id)
        self._baseline(real, identifier, temp, logical=logical)
        current = self._read_real(real)
        meta, _ = self._pane_open(draft_path, meta_path, pane_id, current["version"])
        new_draft = meta is None
        if new_draft:
            if base_version != current["version"]:
                if not lock:
                    raise WorkingCopyError(409, "Project file changed before pane draft",
                                           reason="stale", currentVersion=current["version"])
                # Lock on, first typed chunk written on an older file: no 409 for the
                # user.  The draft is based on the accepted text the editor was showing,
                # so the outside change is merged in when it is written, never undone.
                accepted = self._baseline(real, identifier, temp, logical=logical)
                base_raw = accepted["content"].encode("utf-8")
                if hashlib.sha256(base_raw).hexdigest() != base_version:
                    # The editor may have loaded unaccepted external text rather
                    # than T. Only recover bytes that match its actual revision.
                    if (not isinstance(base_version, str) or len(base_version) != 64
                            or any(c not in "0123456789abcdef" for c in base_version)):
                        raise WorkingCopyError(409, "Pane source revision is unavailable",
                                               reason="stale", currentVersion=current["version"])
                    blob = self._version_dir_for(identifier) / f"{base_version}.md"
                    try:
                        base_raw = blob.read_bytes()
                    except OSError:
                        base_raw = b""
                    if hashlib.sha256(base_raw).hexdigest() != base_version:
                        raise WorkingCopyError(409, "Pane source revision is unavailable; retain the draft",
                                               reason="stale", currentVersion=current["version"])
                meta = self._pane_adopt_real(draft_path, meta_path, pane_id, base_raw, base_version)
            else:
                if expect_hash not in (None, "", current["version"]):
                    raise WorkingCopyError(409, "Unexpected first pane draft hash",
                                           reason="stale", currentVersion=current["version"])
                meta = self._pane_adopt_real(draft_path, meta_path, pane_id,
                                             real.read_bytes(), current["version"])
        elif base_version != meta["baseVersion"]:
            if base_version == current["version"]:
                # Rebase onto the current real version: the editor took the file in before typing.
                meta["baseVersion"] = base_version
                self._atomic_copy_bytes(self._pane_base_path(draft_path), real.read_bytes())
            elif not lock:
                raise WorkingCopyError(409, "Pane source revision changed",
                                       reason="stale", currentVersion=meta["baseVersion"])
            # Lock on and a base the store does not hold: keep the base the draft was
            # typed on; the outside change is merged in when the draft is written.
        before = self._read_real(draft_path)
        # After a save the kept draft holds no edits, so an editor that knows of
        # no pending draft may start the next one without naming its hash.
        fresh_start = not expect_hash and before["version"] == meta["baseVersion"]
        if not new_draft and not fresh_start and expect_hash != before["version"]:
            raise WorkingCopyError(409, "Pane draft changed in another editor",
                                   reason="stale", currentVersion=before["version"])
        try:
            if patches is not None:
                result = patch_text_cas(draft_path, patches, before["version"], self.max_bytes)
            else:
                result = save_text_cas(draft_path, content, before["version"], self.max_bytes)
        except TextFileError as exc:
            if new_draft:
                self._drop_pane_draft(draft_path, meta_path)
            raise WorkingCopyError(exc.status, str(exc),
                                   reason="stale" if exc.status == 409 else "invalid_draft",
                                   **exc.details) from exc
        meta["updatedAt"] = time.time()
        self._save_pane_meta(meta_path, meta)
        draft = self._read_real(draft_path)
        if lock:
            self._schedule_lock_flush(logical, identifier, pane_id)
        return {
            "path": logical, "paneInstanceId": pane_id, "state": "pending",
            "hash": result["version"], "currentVersion": result["version"],
            "realVersion": current["version"], "baseVersion": meta["baseVersion"],
            "userDraft": True, "hasConflict": current["version"] != meta["baseVersion"],
            "updatedAt": meta["updatedAt"], "mergedContent": draft["content"],
        }

    def _decide_and_write(self, logical: str, real: Path, identifier: str, temp: Path,
                          draft: "tuple[Path, dict[str, Any] | None, str] | None", *, scope, choices,
                          kinds, now_ts: float | None = None):
        """The one place that merges T, I and U and writes the result.

        Disk first: new I is written with compare-and-swap, and when the file
        changed meanwhile the merge is redone from the fresh disk text (never
        rejected for an outside change).  Only after the write is verified does
        T follow.  Returns (MergeResult, raw bytes of I now, disk_changed).
        """
        baseline = self._baseline(real, identifier, temp, logical=logical)
        for _attempt in range(8):
            cur = self._read_real(real)
            # The draft is carried onto the file as it is NOW, on every attempt: a text
            # carried onto an older read must never be re-applied after an outside edit.
            u_text, hold = (self._draft_on_current(draft[0], draft[1], cur["content"], draft[2])
                            if draft else (cur["content"], []))
            res = merge3.merge(baseline["content"], cur["content"], u_text,
                               scope=scope, choices=choices, kinds=kinds, hold=hold)
            # Scope ids describe selected, displayed content. Recheck the whole
            # requested set on *each* CAS retry so a changed or moved hunk cannot
            # be silently accepted, nor can a partial set rebase an unrelated U.
            if scope is not None and not set(scope).issubset(c.id for c in res.clusters):
                raise WorkingCopyError(409, "File changed elsewhere. Review the updated diff.",
                                       reason="stale_hunk", currentVersion=cur["version"])
            disk_changed = res.new_i != cur["content"]
            expect = cur["version"]
            if disk_changed:
                try:
                    expect = save_text_cas(real, res.new_i, cur["version"], self.max_bytes)["version"]
                except TextFileError as exc:
                    if exc.status == 409:
                        continue                       # outside write won the race: merge again
                    raise WorkingCopyError(exc.status, str(exc), reason="invalid_draft",
                                           **exc.details) from exc
            raw = real.read_bytes()
            if hashlib.sha256(raw).hexdigest() != expect:
                continue                               # changed again before we could verify
            if res.pending:
                new_t = res.new_t.encode("utf-8")
            else:
                new_t = raw                            # everything decided: T is the file itself
            self._atomic_copy_bytes(temp, new_t)
            if disk_changed:
                self._record_version_snapshot(identifier, raw, ts=now_ts, is_initial=False)
            self._update_meta(identifier, logical, real, temp, real_sha=expect,
                              temp_sha=hashlib.sha256(new_t).hexdigest())
            return res, raw, disk_changed
        raise WorkingCopyError(409, "File kept changing while saving; nothing was lost, try again",
                               reason="stale")

    def _pane_merge_save(self, logical: str, real: Path, identifier: str, temp: Path,
                         pane_instance_id: str, *, scope=None, choices=None, kinds=None,
                         now_ts: float | None = None,
                         expect_seen: str | None = None) -> dict[str, Any]:
        if scope is not None and not (isinstance(scope, list) and all(isinstance(x, str) for x in scope)):
            raise WorkingCopyError(400, "scope must be a list of hunk ids")
        if choices is not None and not (isinstance(choices, dict) and all(
                isinstance(k, str) and v in (merge3.CHOICE_I, merge3.CHOICE_U, merge3.CHOICE_T)
                for k, v in choices.items())):
            raise WorkingCopyError(400, "choices must map hunk ids to 'I', 'U' or 'T'")
        draft_path, meta_path, pane_id = self._pane_paths(identifier, pane_instance_id)
        self._baseline(real, identifier, temp, logical=logical)
        current = self._read_real(real)
        meta, draft = self._pane_open(draft_path, meta_path, pane_id, current["version"])
        if draft is not None and expect_seen and expect_seen != draft["version"]:
            raise WorkingCopyError(409, "Pane draft changed in another editor",
                                   reason="stale", currentVersion=draft["version"])
        if identifier in self.turns:
            # The bot is writing this very file: keep the text in the draft and
            # write after the turn ends.  Other programs are never waited for.
            self._deferred.setdefault(identifier, {})[pane_id] = {
                "scope": scope, "choices": choices, "kinds": kinds}
            return {"state": "deferred", "reason": "bot_turn", "paneInstanceId": pane_id,
                    "path": logical}
        if meta is None and expect_seen and expect_seen != current["version"]:
            # Nothing was typed here, so Save would approve the file as it is on
            # disk; refuse to approve a revision the user never saw.
            raise WorkingCopyError(409, "Source changed before save",
                                   reason="stale", currentVersion=current["version"])
        res, raw, disk_changed = self._decide_and_write(
            logical, real, identifier, temp,
            (draft_path, meta, draft["content"]) if draft else None,
            scope=scope, choices=choices, kinds=kinds, now_ts=now_ts)
        version = hashlib.sha256(raw).hexdigest()
        if meta is not None:
            self._atomic_copy_bytes(draft_path, raw if not res.pending else res.new_u.encode("utf-8"))
            self._atomic_copy_bytes(self._pane_base_path(draft_path), raw)
            meta.update(baseVersion=version, savedVersion=version, updatedAt=time.time(),
                        held=[[c.i_text, c.u_text] for c in res.clusters
                              if c.id in res.pending and c.kind == merge3.CONFLICT])
            self._save_pane_meta(meta_path, meta)
        out = {"state": "pending" if res.pending else "clean", "paneInstanceId": pane_id,
               "version": version, "bytes": len(raw), "tempPath": str(temp),
               "written": res.written, "resolved": res.resolved,
               "conflicts": [c.public() for c in res.clusters if c.id in res.pending
                             and c.kind == merge3.CONFLICT]}
        if kinds is None:            # an explicit save answers with the whole state (one round trip)
            out = {**self._pane_get(logical, real, identifier, temp, pane_instance_id), **out}
        return out

    def _flush_deferred(self, logical: str, real: Path, identifier: str, temp: Path) -> None:
        for pane_id, request in list(self._deferred.pop(identifier, {}).items()):
            try:
                self._pane_merge_save(logical, real, identifier, temp, pane_id, **request)
            except WorkingCopyError as exc:
                # A stale explicit hunk choice needs a fresh user decision; its
                # draft remains unchanged. Do not replay this obsolete scope on
                # an unrelated future bot turn.
                if exc.details.get("reason") != "stale_hunk":
                    self._deferred.setdefault(identifier, {})[pane_id] = request

    def flush_lock(self, rel: str, pane_instance_id: str) -> dict[str, Any]:
        """Write what the user typed (Lock on) straight to the file now."""
        logical, real, identifier, temp = self._resolve(rel)
        with self.lock:
            self._lock_timers.pop((identifier, pane_instance_id), None)
            return self._pane_merge_save(logical, real, identifier, temp, pane_instance_id,
                                         kinds=[merge3.BLUE])

    def _schedule_lock_flush(self, rel: str, identifier: str, pane_instance_id: str) -> None:
        key = (identifier, pane_instance_id)
        if key in self._lock_timers:
            return                                    # chunks inside the window share one write
        def fire() -> None:
            try:
                self.flush_lock(rel, pane_instance_id)
            except (WorkingCopyError, OSError):
                pass                                  # file gone or busy: the text stays in the draft
        timer = threading.Timer(self.lock_flush_delay, fire)
        timer.daemon = True
        self._lock_timers[key] = timer
        timer.start()

    def _pane_save(self, logical: str, real: Path, identifier: str, temp: Path,
                   pane_instance_id: str, *, expect_hash: str | None,
                   expect_saved_version: str, now_ts: float | None,
                   scope=None, choices=None) -> dict[str, Any]:
        return self._pane_merge_save(logical, real, identifier, temp, pane_instance_id,
                                     scope=scope, choices=choices, now_ts=now_ts,
                                     expect_seen=expect_hash)

    def _pane_discard(self, logical: str, real: Path, identifier: str, temp: Path,
                      pane_instance_id: str, *, expect_hash: str | None) -> dict[str, Any]:
        draft_path, meta_path, pane_id = self._pane_paths(identifier, pane_instance_id)
        baseline = self._baseline(real, identifier, temp, logical=logical)
        current = self._read_real(real)
        meta, draft = self._pane_open(draft_path, meta_path, pane_id, current["version"])
        if draft and draft["version"] != meta["baseVersion"]:
            # The pane holds its own edits: drop those and never touch the file.
            if expect_hash != draft["version"]:
                raise WorkingCopyError(409, "Pane draft changed before discard",
                                       reason="stale", currentVersion=draft["version"])
            self._drop_pane_draft(draft_path, meta_path)
        elif current["version"] != baseline["version"]:
            # Only outside changes are pending: undo them on disk, like the
            # document-wide discard, after keeping a copy in the version list.
            if expect_hash != current["version"]:
                raise WorkingCopyError(409, "Source changed before discard",
                                       reason="stale", currentVersion=current["version"])
            self._checkpoint_version(identifier, real.read_bytes())
            try:
                save_text_cas(real, baseline["content"], current["version"], self.max_bytes)
            except TextFileError as exc:
                raise WorkingCopyError(exc.status, str(exc), reason="stale", **exc.details) from exc
            if meta is not None:
                self._drop_pane_draft(draft_path, meta_path)
            current = self._read_real(real)
            self._update_meta(identifier, logical, real, temp,
                              real_sha=current["version"], temp_sha=baseline["version"])
        return {"ok": True, "paneInstanceId": pane_id, "path": logical,
                "state": "pending" if current["version"] != baseline["version"] else "clean",
                "version": current["version"]}

    def _check_not_in_bot_turn(self, identifier: str) -> None:
        if identifier in self.turns:
            raise WorkingCopyError(
                409,
                "File is locked while LanternBot is editing it",
                reason="pi_turn",
            )

    def _read_real(self, real: Path) -> dict[str, Any]:
        try:
            return read_text_snapshot(real, self.max_bytes)
        except TextFileError as exc:
            raise WorkingCopyError(exc.status, str(exc), **exc.details) from exc

    @staticmethod
    def _atomic_copy_bytes(dst: Path, data: bytes) -> None:
        dst.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".lantern-md-temp-", suffix=".tmp", dir=dst.parent)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(data)
                stream.flush()
                try:
                    os.fsync(stream.fileno())
                except OSError:
                    pass
            for attempt in range(6):
                try:
                    os.replace(tmp, dst)
                    break
                except PermissionError:
                    if attempt == 5:
                        raise
                    time.sleep(0.025)
        finally:
            if os.path.exists(tmp):
                try:
                    os.unlink(tmp)
                except OSError:
                    pass

    def _version_dir_for(self, identifier: str) -> Path:
        d = self.versions_dir / identifier
        d.mkdir(parents=True, exist_ok=True)
        return d

    def _meta_path_for(self, identifier: str) -> Path:
        return self._version_dir_for(identifier) / "meta.json"

    def _load_meta(self, identifier: str) -> dict[str, Any]:
        mp = self.versions_dir / identifier / "meta.json"
        if not mp.is_file():
            return {}
        try:
            data = json.loads(mp.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _update_meta(self, identifier: str, logical: str, real: Path, temp: Path,
                     *, real_sha: str | None = None, temp_sha: str | None = None) -> None:
        try:
            st = real.stat() if real.is_file() else None
            if real_sha is None and real.is_file():
                real_sha = hashlib.sha256(real.read_bytes()).hexdigest()
            if temp_sha is None and temp.is_file():
                temp_sha = hashlib.sha256(temp.read_bytes()).hexdigest()
            meta = {
                "identifier": identifier,
                "root": os.path.normcase(str(self.roots.root_containing(real.resolve()))),
                "logicalPath": logical,
                "fileName": real.name,
                "inode": int(st.st_ino) if st else 0,
                "dev": int(st.st_dev) if st else 0,
                "size": int(st.st_size) if st else 0,
                "realSha256": real_sha or "",
                "tempSha256": temp_sha or "",
                "updatedAt": time.time(),
            }
            self._atomic_copy_bytes(
                self._meta_path_for(identifier),
                (json.dumps(meta, ensure_ascii=False, indent=2) + "\n").encode("utf-8"),
            )
        except Exception:
            pass

    def _migrate_identifier_storage(self, old_id: str, new_id: str, new_logical: str, new_real: Path, new_temp: Path) -> bool:
        if old_id == new_id:
            return False
        old_temp_dir = self.temp_dir / old_id
        old_vdir = self.versions_dir / old_id
        migrated = False
        try:
            if old_temp_dir.is_dir():
                temp_files = [f for f in old_temp_dir.iterdir() if f.is_file() and not f.name.startswith(".")]
                if temp_files:
                    new_temp.parent.mkdir(parents=True, exist_ok=True)
                    self._atomic_copy_bytes(new_temp, temp_files[0].read_bytes())
                    migrated = True
                shutil.rmtree(old_temp_dir, ignore_errors=True)
            if old_vdir.is_dir():
                new_vdir = self.versions_dir / new_id
                if new_vdir.exists():
                    shutil.rmtree(new_vdir, ignore_errors=True)
                shutil.move(str(old_vdir), str(new_vdir))
                migrated = True
            if migrated:
                self._update_meta(new_id, new_logical, new_real, new_temp)
        except Exception:
            return False
        return migrated

    def _try_migrate_renamed_or_moved(self, logical: str, real: Path, identifier: str, temp: Path) -> bool:
        """If `real` was renamed or moved on disk (externally or via Explorer),
        locate its previous md_temp/md_versions entry by OS inode or SHA-256 content hash
        and migrate its history seamlessly to the new path."""
        if not real.is_file():
            return False
        try:
            st = real.stat()
            raw = real.read_bytes()
            real_sha = hashlib.sha256(raw).hexdigest()
        except OSError:
            return False

        best_old_id: str | None = None
        # Pass 1: Look for an orphaned entry from the SAME root with matching inode or content hash
        norm_roots = {os.path.normcase(str(r)) for r in self.roots.roots}
        try:
            for vdir in self.versions_dir.iterdir():
                if not vdir.is_dir() or vdir.name == identifier:
                    continue
                meta = self._load_meta(vdir.name)
                meta_root = str(meta.get("root") or "")
                if meta_root and meta_root not in norm_roots:
                    continue
                old_logical = str(meta.get("logicalPath") or "")
                if old_logical:
                    old_real = self._real(old_logical)
                    if old_real.exists():
                        continue
                # Check inode match first (survives external rename + edit on same filesystem)
                old_ino = int(meta.get("inode") or 0)
                old_dev = int(meta.get("dev") or 0)
                if old_ino > 0 and st.st_ino > 0 and old_ino == st.st_ino and (old_dev == 0 or old_dev == st.st_dev):
                    best_old_id = vdir.name
                    break
                # Check SHA-256 match against realSha256, tempSha256, or any saved version snapshot
                if len(raw) > 0:
                    if real_sha and real_sha in {str(meta.get("realSha256") or ""), str(meta.get("tempSha256") or "")}:
                        best_old_id = vdir.name
                        break
                    if (vdir / f"{real_sha}.md").is_file():
                        best_old_id = vdir.name
                        break
        except Exception:
            return False

        if best_old_id:
            return self._migrate_identifier_storage(best_old_id, identifier, logical, real, temp)
        return False

    def notify_moved(self, old_rel: str, new_rel: str) -> bool:
        """Explicitly migrate md_temp and md_versions when a file or folder is renamed/moved in Lantern."""
        with self.lock:
            old_clean = old_rel.strip().replace("\\", "/").lstrip("/")
            new_clean = new_rel.strip().replace("\\", "/").lstrip("/")
            if not old_clean or not new_clean:
                return False
            # Support both single Markdown file move and parent directory move
            old_cand = self._real(old_clean)
            new_cand = self._real(new_clean)
            if new_cand.suffix.lower() in self.suffixes:
                old_id = self._compute_identifier(old_clean)
                new_id = self._compute_identifier(new_clean)
                new_temp = self.temp_dir / new_id / new_cand.name
                return self._migrate_identifier_storage(old_id, new_id, new_clean, new_cand, new_temp)
            # Directory move: migrate any tracked markdown files under old_clean/
            migrated_any = False
            prefix = old_clean.rstrip("/") + "/"
            new_prefix = new_clean.rstrip("/") + "/"
            try:
                for vdir in list(self.versions_dir.iterdir()):
                    if not vdir.is_dir():
                        continue
                    meta = self._load_meta(vdir.name)
                    tracked_rel = str(meta.get("logicalPath") or "")
                    if tracked_rel.startswith(prefix):
                        sub = tracked_rel[len(prefix):]
                        target_rel = new_prefix + sub
                        target_real = self._real(target_rel)
                        target_id = self._compute_identifier(target_rel)
                        target_temp = self.temp_dir / target_id / target_real.name
                        if self._migrate_identifier_storage(vdir.name, target_id, target_rel, target_real, target_temp):
                            migrated_any = True
            except Exception:
                pass
            return migrated_any

    def notify_deleted(self, rel: str) -> int:
        """Clean up md_temp and md_versions when a Markdown file or folder is deleted."""
        with self.lock:
            clean = rel.strip().replace("\\", "/").lstrip("/")
            if not clean:
                return 0
            removed = 0
            cand = self._real(clean)
            if cand.suffix.lower() in self.suffixes:
                ident = self._compute_identifier(clean)
                if (self.temp_dir / ident).exists():
                    shutil.rmtree(self.temp_dir / ident, ignore_errors=True)
                    removed += 1
                if (self.versions_dir / ident).exists():
                    shutil.rmtree(self.versions_dir / ident, ignore_errors=True)
                    removed += 1
                return removed
            prefix = clean.rstrip("/") + "/"
            try:
                for vdir in list(self.versions_dir.iterdir()):
                    if not vdir.is_dir():
                        continue
                    meta = self._load_meta(vdir.name)
                    tracked_rel = str(meta.get("logicalPath") or "")
                    if tracked_rel.startswith(prefix):
                        shutil.rmtree(self.temp_dir / vdir.name, ignore_errors=True)
                        shutil.rmtree(vdir, ignore_errors=True)
                        removed += 1
            except Exception:
                pass
            return removed

    def cleanup_orphans(self, *, max_orphan_age_sec: float = 0.0) -> int:
        """Scan md_temp and md_versions for ghost/orphaned entries whose project file no longer
        exists (after attempting migration to any renamed/moved file in the workspace)."""
        with self.lock:
            self._last_gc_ts = time.time()
            removed = 0
            # Collect all orphaned identifiers
            orphan_ids: list[str] = []
            seen_ids: set[str] = set()
            for base_dir in (self.versions_dir, self.temp_dir):
                if not base_dir.is_dir():
                    continue
                for child in list(base_dir.iterdir()):
                    if not child.is_dir() or child.name in seen_ids:
                        continue
                    seen_ids.add(child.name)
                    meta = self._load_meta(child.name)
                    meta_root = str(meta.get("root") or "")
                    if meta_root and meta_root not in {os.path.normcase(str(r)) for r in self.roots.roots}:
                        continue
                    logical = str(meta.get("logicalPath") or "")
                    if logical:
                        real_path = self._real(logical)
                        if real_path.is_file():
                            continue
                        # File is missing at its old path; check if it was renamed/moved anywhere in root
                        migrated = False
                        try:
                            for md_cand in (c for root in self.roots.roots for c in root.rglob("*")):
                                if not md_cand.is_file() or md_cand.suffix.lower() not in self.suffixes:
                                    continue
                                rel_cand = self.roots.logical(md_cand)
                                if rel_cand.startswith(".lantern"):
                                    continue
                                cand_id = self._compute_identifier(rel_cand)
                                if (self.temp_dir / cand_id / md_cand.name).is_file():
                                    continue
                                st = md_cand.stat()
                                old_ino = int(meta.get("inode") or 0)
                                if old_ino > 0 and st.st_ino == old_ino:
                                    cand_temp = self.temp_dir / cand_id / md_cand.name
                                    if self._migrate_identifier_storage(child.name, cand_id, rel_cand, md_cand, cand_temp):
                                        migrated = True
                                        break
                                if st.st_size > 0 and st.st_size == int(meta.get("size") or -1):
                                    sha = hashlib.sha256(md_cand.read_bytes()).hexdigest()
                                    if sha in {str(meta.get("realSha256") or ""), str(meta.get("tempSha256") or "")}:
                                        cand_temp = self.temp_dir / cand_id / md_cand.name
                                        if self._migrate_identifier_storage(child.name, cand_id, rel_cand, md_cand, cand_temp):
                                            migrated = True
                                            break
                        except Exception:
                            pass
                        if migrated:
                            continue
                        updated_at = float(meta.get("updatedAt") or 0.0)
                        if max_orphan_age_sec <= 0.0 or (time.time() - updated_at) >= max_orphan_age_sec:
                            orphan_ids.append(child.name)
                    else:
                        # No meta.json: check if any matching temp file still maps to an existing file
                        try:
                            mtime = child.stat().st_mtime
                        except OSError:
                            mtime = 0.0
                        if max_orphan_age_sec > 0.0 and (time.time() - mtime) < max(60.0, max_orphan_age_sec):
                            continue
                        orphan_ids.append(child.name)

            for oid in orphan_ids:
                t_dir = self.temp_dir / oid
                v_dir = self.versions_dir / oid
                if t_dir.exists():
                    shutil.rmtree(t_dir, ignore_errors=True)
                    removed += 1
                if v_dir.exists():
                    shutil.rmtree(v_dir, ignore_errors=True)
                    removed += 1
            return removed

    def _maybe_periodic_gc(self) -> None:
        now = time.time()
        if (now - self._last_gc_ts) >= ORPHAN_GC_INTERVAL_SEC:
            self.cleanup_orphans(max_orphan_age_sec=300.0)

    def _load_version_index(self, identifier: str) -> list[dict[str, Any]]:
        vdir = self._version_dir_for(identifier)
        idx_path = vdir / "index.json"
        if not idx_path.is_file():
            return []
        try:
            raw = json.loads(idx_path.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                return [item for item in raw if isinstance(item, dict)]
        except Exception:
            pass
        return []

    def _save_version_index(self, identifier: str, entries: list[dict[str, Any]]) -> None:
        vdir = self._version_dir_for(identifier)
        idx_path = vdir / "index.json"
        self._atomic_copy_bytes(
            idx_path,
            (json.dumps(entries[-120:], ensure_ascii=False, indent=2) + "\n").encode("utf-8"),
        )

    def _record_version_snapshot(
        self,
        identifier: str,
        raw: bytes,
        *,
        ts: float | None = None,
        is_initial: bool = False,
        coalesce_window_sec: float = VERSION_COALESCE_WINDOW_SEC,
    ) -> dict[str, Any] | None:
        """Record a version of the file on disk with a 90-second idle timer:
        - If content hash equals the latest version, no duplicate is created.
        - The same historical content may recur in distinct time windows; keep old entries.
        - A change less than `coalesce_window_sec` (90s) after the previous change (the latest
          entry's `timestamp`, which every change refreshes) updates that entry in place: newest
          content, last-updated time, same id. Nobody's authorship matters.
        - After 90s without a change the next change creates a new entry. The first
          (initial) entry is never overwritten, so the starting text stays recoverable.
        """
        ver_hash = hashlib.sha256(raw).hexdigest()
        vdir = self._version_dir_for(identifier)
        blob_path = vdir / f"{ver_hash}.md"
        if not blob_path.is_file():
            self._atomic_copy_bytes(blob_path, raw)
        entries = self._load_version_index(identifier)
        now_ts = float(ts if ts is not None else time.time())

        if entries:
            last_ver = str(entries[-1].get("version") or "")
            if last_ver == ver_hash:
                return None
            # Also check normalized text diff so CRLF/LF or no-diff saves never create a redundant version
            last_blob = vdir / f"{last_ver}.md"
            if last_blob.is_file():
                try:
                    norm_new = raw.decode("utf-8", errors="replace").replace("\r\n", "\n").rstrip("\n")
                    norm_old = last_blob.read_bytes().decode("utf-8", errors="replace").replace("\r\n", "\n").rstrip("\n")
                    if norm_new == norm_old:
                        return None
                except Exception:
                    pass

        # Coalesce consecutive automatic content changes within the sliding window.
        if not is_initial and entries and coalesce_window_sec > 0:
            last = entries[-1]
            last_is_initial = bool(last.get("isInitial", len(entries) == 1) or last.get("isCheckpoint"))
            last_change = float(last.get("timestamp") or 0.0)
            if not last_is_initial and last_change > 0 and 0.0 <= (now_ts - last_change) < coalesce_window_sec:
                old_hash = str(last.get("version") or "")
                last["version"] = ver_hash
                last["timestamp"] = now_ts
                last["bytes"] = len(raw)
                last["isInitial"] = False
                self._save_version_index(identifier, entries)
                # Remove superseded blob if no other entry references it
                if old_hash and old_hash != ver_hash and not any(str(e.get("version") or "") == old_hash for e in entries):
                    try:
                        (vdir / f"{old_hash}.md").unlink(missing_ok=True)
                    except OSError:
                        pass
                return last

        entry = {
            "id": f"v-{int(now_ts * 1000)}-{uuid4().hex[:6]}",
            "version": ver_hash,
            "timestamp": now_ts,
            "bytes": len(raw),
            "isInitial": bool(is_initial or not entries),
        }
        entries.append(entry)
        self._save_version_index(identifier, entries)
        return entry

    def _observe_real(self, identifier: str, real: Path) -> None:
        """Record the file on disk as a version when it changed behind our back.

        Whoever wrote it (Lantern bot, VS Code, Notepad) is irrelevant; the
        file's own mtime is the change time that drives the 90-second timer.
        """
        try:
            self._record_version_snapshot(
                identifier, real.read_bytes(),
                ts=real.stat().st_mtime, is_initial=False)
        except OSError:
            pass

    def record_version_if_changed(self, rel: str, raw: bytes) -> dict[str, Any] | None:
        _logical, _real, identifier, _temp = self._resolve(rel)
        with self.lock:
            return self._record_version_snapshot(identifier, raw)

    def ensure_baseline(self, rel: str) -> dict[str, Any]:
        if not isinstance(rel, str) or not rel.strip():
            raise WorkingCopyError(400, "Markdown attachment path is required", reason="invalid_attachment")
        norm = rel.strip().replace("\\", "/")
        try:
            cand = Path(norm)
            if cand.is_absolute():
                rel_posix = self.roots.logical(cand.resolve())
            else:
                rel_posix = norm.lstrip("/")
        except ValueError as exc:
            raise WorkingCopyError(403, "Markdown attachment escapes project root", reason="outside_root") from exc

        if rel_posix == ".lantern_uploads" or rel_posix.startswith(".lantern_uploads/"):
            raise WorkingCopyError(
                400,
                f"Cannot create Markdown baseline for uploaded copy '{Path(rel_posix).name}': "
                "original project file cannot be determined from an uploaded copy. "
                "Please attach or drag the original Markdown file from the Lantern workspace.",
                reason="upload_copy_no_original",
                path=rel_posix,
            )
        logical, real, identifier, temp = self._resolve(rel_posix)
        if not real.exists() or not real.is_file():
            raise WorkingCopyError(
                404,
                f"Original Markdown file not found in project: {logical}",
                reason="missing_original",
                path=logical,
            )
        with self.lock:
            already_existed = temp.is_file()
            baseline = self._baseline(real, identifier, temp, logical=logical)
            return {
                "path": logical,
                "realPath": str(real),
                "tempPath": str(temp),
                "version": baseline["version"],
                "created": not already_existed,
            }

    def cache_folder(self, rel_dir: str, *, snapshot: bool, now: float | None = None) -> dict[str, Any]:
        """Give the .md files directly inside a folder an accepted baseline (T).

        Not recursive and never above the folder.  Automatic caching (opening a
        file) only takes files changed in the last 72 hours; a manual Snapshot
        has no age limit.  At most 50 files per action, newest first.  An
        existing baseline is never overwritten, even when the file differs.
        """
        folder = self._real(rel_dir or "")
        try:
            self.roots.logical(folder)
        except ValueError as exc:
            raise WorkingCopyError(403, "Folder escapes project root") from exc
        if not folder.is_dir():
            raise WorkingCopyError(404, "Folder not found")
        cutoff = None if snapshot else float(now if now is not None else time.time()) - AUTO_CACHE_MAX_AGE_SEC
        found: list[tuple[float, str, Path]] = []
        try:
            with os.scandir(folder) as entries:
                for entry in entries:
                    if not entry.is_file(follow_symlinks=False):
                        continue
                    if Path(entry.name).suffix.lower() not in self.suffixes:
                        continue
                    try:
                        mtime = entry.stat(follow_symlinks=False).st_mtime
                    except OSError:
                        continue
                    if cutoff is not None and mtime < cutoff:
                        continue
                    found.append((mtime, entry.name, Path(entry.path)))
        except OSError as exc:
            raise WorkingCopyError(403, "Folder cannot be read") from exc
        found.sort(key=lambda item: (-item[0], item[1]))
        counts = {"created": 0, "existing": 0, "failed": 0, "considered": len(found[:CACHE_MAX_FILES]),
                  "skippedOverLimit": max(0, len(found) - CACHE_MAX_FILES)}
        for _mtime, _name, path in found[:CACHE_MAX_FILES]:
            try:
                logical, real, identifier, temp = self._resolve(self.roots.logical(path))
                with self.lock:
                    if temp.is_file():
                        counts["existing"] += 1
                        continue
                    self._baseline(real, identifier, temp, logical=logical)
                counts["created"] += 1
            except (WorkingCopyError, OSError, ValueError):
                counts["failed"] += 1
        return counts

    def _auto_cache_neighbours(self, logical: str) -> None:
        """Opening a file caches its folder-mates in the background, at most every 30 s per folder."""
        folder = Path(logical).parent.as_posix()
        folder = "" if folder == "." else folder
        now = time.monotonic()
        with self.lock:
            if now - self._auto_cache_seen.get(folder, -1e9) < AUTO_CACHE_REPEAT_SEC:
                return
            self._auto_cache_seen[folder] = now
        def work() -> None:
            try:
                self.cache_folder(folder, snapshot=False)
            except (WorkingCopyError, OSError):
                pass
        threading.Thread(target=work, name="md-auto-cache", daemon=True).start()

    def status_of(self, rels: Iterable[str]) -> dict[str, str]:
        """``diff`` (red), ``new`` (green: no baseline yet) or ``clean`` per file; never creates a baseline.

        Results are cached by the size and mtime of both files, so listing a
        folder twice reads nothing again.
        """
        out: dict[str, str] = {}
        for rel in list(rels)[:500]:
            try:
                logical, real, identifier, temp = self._resolve(rel)
                st_real = real.stat()
            except (WorkingCopyError, OSError):
                continue
            try:
                st_temp = temp.stat()
            except OSError:
                out[logical] = "new"
                continue
            key = (st_real.st_mtime_ns, st_real.st_size, st_temp.st_mtime_ns, st_temp.st_size)
            hit = self._status_cache.get(logical)
            if hit and hit[0] == key:
                out[logical] = hit[1]
                continue
            try:
                same = st_real.st_size == st_temp.st_size and real.read_bytes() == temp.read_bytes()
            except OSError:
                continue                                  # unreadable is not "clean"
            state = "clean" if same else "diff"
            if len(self._status_cache) > 5000:
                self._status_cache.clear()
            self._status_cache[logical] = (key, state)
            out[logical] = state
        return out

    def _baseline(self, real: Path, identifier: str, temp: Path, *, logical: str = "") -> dict[str, Any]:
        if not logical:
            try:
                logical = self.roots.logical(real.resolve())
            except Exception:
                logical = real.name
        if not temp.is_file():
            legacy = self.legacy_dir / identifier / real.name
            if legacy.is_file() and (legacy.parent / "meta.json").is_file():
                try:
                    if legacy.read_bytes() != real.read_bytes():
                        raise WorkingCopyError(
                            409, "Older Lantern draft exists. Export or accept it in "
                            "the previous version before switching to live editing.",
                            reason="legacy_pending", legacyPath=str(legacy))
                except OSError as exc:
                    raise WorkingCopyError(409, "Cannot inspect legacy draft",
                                           reason="legacy_pending") from exc
            # Attempt migration if this file was renamed or moved from an existing tracked .md file
            self._try_migrate_renamed_or_moved(logical, real, identifier, temp)

        if not temp.is_file():
            raw = real.read_bytes()
            if len(raw) > self.max_bytes:
                raise WorkingCopyError(413, "Markdown exceeds live edit size limit")
            snapshot_from_bytes(raw)
            self._atomic_copy_bytes(temp, raw)
            try:
                mtime = real.stat().st_mtime
            except OSError:
                mtime = time.time()
            self._record_version_snapshot(identifier, raw, ts=mtime, is_initial=True)
            sha = hashlib.sha256(raw).hexdigest()
            self._update_meta(identifier, logical, real, temp, real_sha=sha, temp_sha=sha)
        else:
            if not self._load_version_index(identifier):
                try:
                    raw_temp = temp.read_bytes()
                    self._record_version_snapshot(identifier, raw_temp, ts=temp.stat().st_mtime, is_initial=True)
                except Exception:
                    pass
            self._update_meta(identifier, logical, real, temp)
        return self._read_real(temp)

    def get(self, rel: str, *, pane_instance_id: str) -> dict[str, Any]:
        logical, real, identifier, temp = self._resolve(rel)
        with self.lock:
            state = self._pane_get(logical, real, identifier, temp, self._need_pane(pane_instance_id))
            self._auto_cache_neighbours(logical)
            return state

    def write(self, rel: str, content: str, *, expect_hash: str | None,
              base_version: str, allow_concurrent: bool = False,
              user_draft: bool = False, pane_instance_id: str,
              lock: bool = False) -> dict[str, Any]:
        logical, real, identifier, temp = self._resolve(rel)
        with self.lock:
            return self._pane_stage(
                logical, real, identifier, temp, self._need_pane(pane_instance_id),
                content=content, expect_hash=expect_hash, base_version=base_version,
                user_draft=user_draft, lock=lock,
            )

    def patch(self, rel: str, patches: list[dict[str, Any]], *,
              expect_hash: str | None, base_version: str,
              allow_concurrent: bool = False,
              user_draft: bool = False, pane_instance_id: str,
              lock: bool = False) -> dict[str, Any]:
        logical, real, identifier, temp = self._resolve(rel)
        with self.lock:
            return self._pane_stage(
                logical, real, identifier, temp, self._need_pane(pane_instance_id),
                patches=patches, expect_hash=expect_hash, base_version=base_version,
                user_draft=user_draft, lock=lock,
            )

    def save(self, rel: str, *, expect_hash: str | None,
             expect_saved_version: str, now_ts: float | None = None,
             pane_instance_id: str, scope=None, choices=None) -> dict[str, Any]:
        """The one save: Ctrl+S, the Save button and a per-chunk Save all end here."""
        logical, real, identifier, temp = self._resolve(rel)
        with self.lock:
            return self._pane_save(
                logical, real, identifier, temp, self._need_pane(pane_instance_id),
                expect_hash=expect_hash, expect_saved_version=expect_saved_version, now_ts=now_ts,
                scope=scope, choices=choices,
            )

    def list_versions(self, rel: str) -> dict[str, Any]:
        logical, real, identifier, temp = self._resolve(rel)
        with self.lock:
            current = self._read_real(real)
            baseline = self._baseline(real, identifier, temp, logical=logical)
            self._observe_real(identifier, real)
            entries = self._load_version_index(identifier)
            today_date = datetime.date.today()
            yesterday_date = today_date - datetime.timedelta(days=1)
            grouped_map: dict[str, dict[str, Any]] = {}
            flat_versions: list[dict[str, Any]] = []
            seen_hashes: set[str] = set()
            for item in reversed(entries):
                ver_hash_chk = str(item.get("version") or "")
                if ver_hash_chk and ver_hash_chk in seen_hashes:
                    continue
                if ver_hash_chk:
                    seen_hashes.add(ver_hash_chk)
                ts = float(item.get("timestamp") or time.time())
                dt = datetime.datetime.fromtimestamp(ts)
                d_key = dt.strftime("%Y-%m-%d")
                if dt.date() == today_date:
                    date_label = "Today"
                    date_sub = dt.strftime("%d/%m")
                elif dt.date() == yesterday_date:
                    date_label = dt.strftime("%d/%m")
                    date_sub = "Yesterday"
                else:
                    date_label = dt.strftime("%d/%m") if dt.year == today_date.year else dt.strftime("%d/%m/%Y")
                    date_sub = ""
                ver_hash = str(item.get("version") or "")
                v_info = {
                    "id": str(item.get("id") or ver_hash[:10]),
                    "version": ver_hash,
                    "timestamp": ts,
                    "dateKey": d_key,
                    "dateLabel": date_label,
                    "dateSub": date_sub,
                    "timeLabel": dt.strftime("%Hh%M"),
                    "timeFull": dt.strftime("%H:%M:%S"),
                    "bytes": int(item.get("bytes") or 0),
                    "isBaseline": ver_hash == baseline["version"],
                    "isCurrent": ver_hash == current["version"],
                }
                flat_versions.append(v_info)
                if d_key not in grouped_map:
                    grouped_map[d_key] = {
                        "dateKey": d_key,
                        "dateLabel": date_label,
                        "dateSub": date_sub,
                        "items": [],
                    }
                grouped_map[d_key]["items"].append(v_info)
            return {
                "path": logical,
                "currentVersion": current["version"],
                "baselineVersion": baseline["version"],
                "groups": list(grouped_map.values()),
                "versions": flat_versions,
            }

    def restore_version(self, rel: str, *, version_id: str = "", version_hash: str = "",
                        pane_instance_id: str) -> dict[str, Any]:
        """Put a saved version on disk. The replaced text stays in the version list."""
        logical, real, identifier, temp = self._resolve(rel)
        with self.lock:
            baseline = self._baseline(real, identifier, temp, logical=logical)
            entries = self._load_version_index(identifier)
            target_entry = None
            for item in entries:
                if version_id and str(item.get("id") or "") == version_id:
                    target_entry = item
                    break
                if version_hash and str(item.get("version") or "") == version_hash:
                    target_entry = item
                    break
            target_hash = str((target_entry or {}).get("version") or version_hash or "").strip()
            if not target_hash:
                raise WorkingCopyError(404, "Requested Markdown version not found")
            vdir = self._version_dir_for(identifier)
            blob_path = vdir / f"{target_hash}.md"
            if not blob_path.is_file():
                raise WorkingCopyError(404, "Version snapshot file is missing")
            raw_bytes = blob_path.read_bytes()
            snap = snapshot_from_bytes(raw_bytes)
            current = self._read_real(real)
            pane_files = None
            draft_path, meta_path, pane_id = self._pane_paths(identifier, self._need_pane(pane_instance_id))
            meta, _ = self._pane_open(draft_path, meta_path, pane_id, current["version"])
            if meta is not None:
                pane_files = (draft_path, meta_path)
                self._checkpoint_version(identifier, draft_path.read_bytes())
            self._checkpoint_version(identifier, real.read_bytes())
            try:
                save_text_cas(real, snap["content"], current["version"], self.max_bytes)
            except TextFileError as exc:
                raise WorkingCopyError(exc.status, str(exc), **exc.details) from exc
            if pane_files:
                self._drop_pane_draft(*pane_files)
            self._update_meta(identifier, logical, real, temp, real_sha=target_hash, temp_sha=baseline["version"])
            state = self.get(rel, pane_instance_id=pane_instance_id)
            return {
                "restoredVersion": target_hash,
                "restoredId": str((target_entry or {}).get("id") or ""),
                **state,
            }

    def discard(self, rel: str, *, expect_hash: str | None,
                pane_instance_id: str) -> dict[str, Any]:
        """Restore All resets disk; a pane with its own draft drops only that draft."""
        logical, real, identifier, temp = self._resolve(rel)
        with self.lock:
            return self._pane_discard(
                logical, real, identifier, temp, self._need_pane(pane_instance_id),
                expect_hash=expect_hash,
            )

    def begin_turn(self, rel: str, expect_hash: str | None) -> dict[str, Any]:
        """LanternBot starts writing this file: saves from panes wait until end_turn."""
        logical, real, identifier, temp = self._resolve(rel)
        with self.lock:
            if identifier in self.turns:
                raise WorkingCopyError(409, "LanternBot is already editing this file",
                                       reason="pi_turn")
            baseline = self._baseline(real, identifier, temp, logical=logical)
            current = self._read_real(real)
            self.turns[identifier] = current["version"]
            self._write_guard()
            return {"path": logical, "workingPath": str(real),
                    "hash": current["version"] if
                            current["version"] != baseline["version"] else None,
                    "startRealHash": current["version"]}

    def peek_hash(self, rel: str) -> str | None:
        _logical, real, _id, _temp = self._resolve(rel)
        return self._read_real(real)["version"]

    def end_turn(self, rel: str) -> dict[str, Any]:
        """The bot is done: panes' deferred saves run against the file as the bot left it."""
        logical, real, identifier, temp = self._resolve(rel)
        with self.lock:
            before = self.turns.pop(identifier, "")
            after = self._read_real(real)["version"]
            self._update_meta(identifier, logical, real, temp, real_sha=after)
            self._write_guard()
            self._flush_deferred(logical, real, identifier, temp)
            return {"path": logical, "hash": after,
                    "realTouched": bool(before and after != before), "conflict": False}

    def turn_active(self, rel: str) -> bool:
        _logical, _real, identifier, _temp = self._resolve(rel)
        return identifier in self.turns

    @staticmethod
    def _need_pane(pane_instance_id: "str | None") -> str:
        if not pane_instance_id:
            raise WorkingCopyError(400, "paneInstanceId is required", reason="pane_required")
        return pane_instance_id

    def working_path(self, rel: str) -> Path | None:
        _logical, real, _id, _temp = self._resolve(rel)
        return real

    def set_runtime_scope(self, scope: str, tools: Iterable[str]) -> None:
        with self.lock:
            if scope not in ("local", "lan"):
                raise WorkingCopyError(403, "Invalid LanternBot access scope")
            accepted = tuple(str(t).strip() for t in tools if str(t).strip())
            if not accepted:
                raise WorkingCopyError(403, "Empty LanternBot tool allowlist")
            self.active_scope = scope
            self.active_tools = accepted
            self._write_guard()

    def _write_guard(self) -> None:
        payload = {
            "staged": [], "turnWritable": [],
            "protectedDir": os.path.normcase(str(self.legacy_dir)),
            "liveWritable": [],
            "activeScope": self.active_scope,
            "allowedTools": list(self.active_tools),
            "rootDir": str(self.root),
            "rootDirs": [str(r) for r in self.roots.roots],
            "tempDir": str(self.temp_dir),
            "markdownSuffixes": sorted(self.suffixes),
        }
        self._atomic_copy_bytes(
            self.guard_path,
            (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8"),
        )
