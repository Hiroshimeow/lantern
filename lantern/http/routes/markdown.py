import os
import re
import shutil
import time
import urllib.parse
from pathlib import Path

from lantern.md_editor import MarkdownEditorError, read_document as read_markdown_document, MAX_MARKDOWN_EDITOR_BYTES
from lantern.working_copy import WorkingCopyError
from lantern.live_markdown import LiveMarkdownStore

_MD_IMAGE_RE = re.compile(r'!\[[^\]]*\]\(\s*(?:<([^>\r\n]+)>|([^\s)\r\n]+))(?:\s+["\'][^"\']*["\'])?\s*\)')
_HTML_IMG_RE = re.compile(r'<img\b[^>]*?\bsrc\s*=\s*(?:["\']([^"\']+)["\']|([^\s>]+))', re.IGNORECASE)
_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".bmp", ".avif"}


class MarkdownRoutes:
    def _work_store(self) -> LiveMarkdownStore:
        if self.app.work is None:
            raise WorkingCopyError(503, "Working-copy store is not initialized")
        return self.app.work

    def api_work_get(self, query: str) -> None:
        qs = urllib.parse.parse_qs(query, keep_blank_values=True)
        rel = qs.get("p", [""])[0]
        pane_id = qs.get("paneInstanceId", [None])[0]
        try:
            self.send_json(200, {"ok": True, **self._work_store().get(
                rel, pane_instance_id=pane_id,
            )})
        except WorkingCopyError as exc:
            self.send_json(exc.status, {"error": str(exc), **exc.details})

    def api_work_write(self) -> None:
        data = self.read_json(max_bytes=MAX_MARKDOWN_EDITOR_BYTES * 5)
        try:
            result = self._work_store().write(
                data.get("path"),
                data.get("content"),
                expect_hash=data.get("expectHash"),
                base_version=data.get("baseVersion"),
                allow_concurrent=bool(data.get("allowConcurrent")),
                user_draft=bool(data.get("userDraft")),
                pane_instance_id=data.get("paneInstanceId"),
                lock=bool(data.get("lock")),
            )
            self.send_json(200, {"ok": True, **result})
        except WorkingCopyError as exc:
            self.send_json(exc.status, {"error": str(exc), **exc.details})

    def api_work_patch(self) -> None:
        data = self.read_json(max_bytes=MAX_MARKDOWN_EDITOR_BYTES * 2)
        try:
            result = self._work_store().patch(
                data.get("path"),
                data.get("patches"),
                expect_hash=data.get("expectHash"),
                base_version=data.get("baseVersion"),
                allow_concurrent=bool(data.get("allowConcurrent")),
                user_draft=bool(data.get("userDraft")),
                pane_instance_id=data.get("paneInstanceId"),
                lock=bool(data.get("lock")),
            )
            self.send_json(200, {"ok": True, **result})
        except WorkingCopyError as exc:
            self.send_json(exc.status, {"error": str(exc), **exc.details})

    def api_work_save(self) -> None:
        data = self.read_json(max_bytes=MAX_MARKDOWN_EDITOR_BYTES * 2)
        try:
            result = self._work_store().save(
                data.get("path"),
                expect_hash=data.get("expectHash"),
                expect_saved_version=data.get("expectSavedVersion"),
                pane_instance_id=data.get("paneInstanceId"),
                scope=data.get("scope"),
                choices=data.get("choices"),
            )
            self.send_json(200, {"ok": True, **result})
        except WorkingCopyError as exc:
            self.send_json(exc.status, {"error": str(exc), **exc.details})

    def api_work_discard(self) -> None:
        data = self.read_json(max_bytes=64 * 1024)
        try:
            result = self._work_store().discard(
                data.get("path"),
                expect_hash=data.get("expectHash"),
                pane_instance_id=data.get("paneInstanceId"),
            )
            self.send_json(200, {"ok": True, **result})
        except WorkingCopyError as exc:
            self.send_json(exc.status, {"error": str(exc), **exc.details})

    def api_md_versions(self, query: str) -> None:
        qs = urllib.parse.parse_qs(query)
        rel = qs.get("p", [""])[0]
        try:
            result = self._work_store().list_versions(rel)
            self.send_json(200, {"ok": True, **result})
        except WorkingCopyError as exc:
            self.send_json(exc.status, {"error": str(exc), **exc.details})

    def api_md_status(self, query: str) -> None:
        """Dot per .md file of one folder: diff (red), new (green), clean (no dot).

        Lazy and read-only: it never creates a baseline and reads nothing for
        a file whose size and mtime are unchanged since the last answer.
        """
        qs = urllib.parse.parse_qs(query)
        folder = qs.get("dir", [""])[0].strip().replace("\\", "/").strip("/")
        try:
            store = self._work_store()
            base = store._real(folder)
            store.roots.logical(base)
            if not base.is_dir():
                raise WorkingCopyError(404, "Folder not found")
            names = []
            requested = qs.get("name")
            if requested is not None:
                if len(requested) > 100:
                    raise WorkingCopyError(400, "Too many Markdown status names")
                for name in dict.fromkeys(requested):
                    if not name or name in (".", "..") or "/" in name or "\\" in name:
                        raise WorkingCopyError(400, "Invalid Markdown status name")
                    item = base / name
                    if (item.suffix.lower() in store.suffixes and not item.is_symlink()
                            and item.is_file()):
                        names.append((folder + "/" if folder else "") + name)
            else:
                with os.scandir(base) as entries:
                    for entry in entries:
                        if entry.is_file(follow_symlinks=False) and Path(entry.name).suffix.lower() in store.suffixes:
                            names.append((folder + "/" if folder else "") + entry.name)
            self.send_json(200, {"ok": True, "dir": folder, "status": store.status_of(names)})
        except ValueError:
            self.send_json(403, {"error": "Folder escapes project root"})
        except OSError:
            self.send_json(403, {"error": "Folder cannot be read"})
        except WorkingCopyError as exc:
            self.send_json(exc.status, {"error": str(exc), **exc.details})

    def api_md_cache(self) -> None:
        """Snapshot: give every .md directly in a folder (or beside a file) a baseline, no age limit."""
        data = self.read_json(max_bytes=64 * 1024)
        target = str(data.get("path") or "").strip().replace("\\", "/").strip("/")
        try:
            store = self._work_store()
            full = store._real(target)
            logical = store.roots.logical(full)
            if not full.exists():
                raise WorkingCopyError(404, "Snapshot target not found")
            folder = logical if full.is_dir() else (Path(logical).parent.as_posix() if logical else "")
            folder = "" if folder == "." else folder
            self.send_json(200, {"ok": True, "dir": folder, **store.cache_folder(folder, snapshot=True)})
        except ValueError:
            self.send_json(403, {"error": "Path escapes project root"})
        except WorkingCopyError as exc:
            self.send_json(exc.status, {"error": str(exc), **exc.details})

    def api_md_version_restore(self) -> None:
        data = self.read_json(max_bytes=64 * 1024)
        rel = str(data.get("path") or "").strip()
        version_id = str(data.get("versionId") or data.get("id") or "").strip()
        version_hash = str(data.get("version") or "").strip()
        try:
            result = self._work_store().restore_version(
                rel,
                version_id=version_id,
                version_hash=version_hash,
                pane_instance_id=data.get("paneInstanceId"),
            )
            self.send_json(200, {"ok": True, **result})
        except WorkingCopyError as exc:
            self.send_json(exc.status, {"error": str(exc), **exc.details})

    @staticmethod
    def _extract_markdown_image_refs(md_text: str) -> list[str]:
        # Strip fenced code blocks before scanning for image references
        lines = md_text.splitlines()
        prose_lines: list[str] = []
        in_fence = False
        for line in lines:
            if re.match(r"^\s*(?:`{3,}|~{3,})", line):
                in_fence = not in_fence
                continue
            if not in_fence:
                prose_lines.append(line)
        cleaned = "\n".join(prose_lines)
        raw_refs: list[str] = []
        for m in _MD_IMAGE_RE.finditer(cleaned):
            ref = (m.group(1) or m.group(2) or "").strip()
            if ref:
                raw_refs.append(ref)
        for m in _HTML_IMG_RE.finditer(cleaned):
            ref = (m.group(1) or m.group(2) or "").strip()
            if ref:
                raw_refs.append(ref)
        filtered: list[str] = []
        for ref in raw_refs:
            lower = ref.lower()
            if lower.startswith(("http://", "https://", "data:", "blob:", "mailto:", "//")):
                continue
            clean_ref = urllib.parse.unquote(ref.split("#", 1)[0].split("?", 1)[0]).strip()
            if clean_ref:
                filtered.append(clean_ref)
        return filtered

    def _compute_md_image_audit(self, target: Path) -> dict:
        root = self.app.files.roots.root_containing(target.resolve())
        md_dir = target.parent.resolve()
        text = target.read_text(encoding="utf-8", errors="replace")
        refs = self._extract_markdown_image_refs(text)
        missing: list[str] = []
        valid: list[str] = []
        referenced_resolved: set[str] = set()
        seen_refs: set[str] = set()

        for ref in refs:
            norm_ref = ref.replace("\\", "/")
            if norm_ref.startswith("/"):
                cand = (root / norm_ref.lstrip("/")).resolve()
            else:
                cand = (md_dir / norm_ref).resolve()
            try:
                cand.relative_to(root)
            except ValueError:
                if norm_ref not in seen_refs:
                    seen_refs.add(norm_ref)
                    missing.append(norm_ref)
                continue
            norm_abs = os.path.normcase(str(cand))
            referenced_resolved.add(norm_abs)
            if cand.is_file():
                if norm_ref not in seen_refs:
                    seen_refs.add(norm_ref)
                    valid.append(norm_ref)
            else:
                if norm_ref not in seen_refs:
                    seen_refs.add(norm_ref)
                    missing.append(norm_ref)

        scan_dirs: list[Path] = [md_dir]
        for sub_name in ("assets", "images", "img", "media", f"{target.stem}_assets", f"{target.stem}.assets"):
            sub_dir = md_dir / sub_name
            if sub_dir.is_dir():
                scan_dirs.append(sub_dir.resolve())

        unreferenced: list[str] = []
        seen_unused: set[str] = set()
        for sdir in scan_dirs:
            try:
                for entry in sorted(sdir.iterdir()):
                    if not entry.is_file() or entry.name.startswith("."):
                        continue
                    if entry.suffix.lower() not in _IMAGE_SUFFIXES:
                        continue
                    resolved_entry = entry.resolve()
                    # Never flag already-archived images under assets/old/
                    if "old" in [p.lower() for p in resolved_entry.relative_to(md_dir).parts[:-1]]:
                        continue
                    norm_entry = os.path.normcase(str(resolved_entry))
                    if norm_entry not in referenced_resolved and norm_entry not in seen_unused:
                        seen_unused.add(norm_entry)
                        try:
                            rel_to_md = resolved_entry.relative_to(md_dir).as_posix()
                        except ValueError:
                            rel_to_md = resolved_entry.relative_to(root).as_posix()
                        unreferenced.append(rel_to_md)
            except Exception:
                continue

        # Map each image ref to its first 1-based line number in the markdown text
        ref_lines: dict[str, int] = {}
        in_fence_scan = False
        for line_idx, raw_line in enumerate(text.splitlines(), 1):
            if re.match(r"^\s*(?:`{3,}|~{3,})", raw_line):
                in_fence_scan = not in_fence_scan
                continue
            if in_fence_scan:
                continue
            for m in _MD_IMAGE_RE.finditer(raw_line):
                r_raw = (m.group(1) or m.group(2) or "").strip()
                c_ref = urllib.parse.unquote(r_raw.split("#", 1)[0].split("?", 1)[0]).strip().replace("\\", "/")
                if c_ref and c_ref not in ref_lines:
                    ref_lines[c_ref] = line_idx
            for m in _HTML_IMG_RE.finditer(raw_line):
                r_raw = (m.group(1) or m.group(2) or "").strip()
                c_ref = urllib.parse.unquote(r_raw.split("#", 1)[0].split("?", 1)[0]).strip().replace("\\", "/")
                if c_ref and c_ref not in ref_lines:
                    ref_lines[c_ref] = line_idx

        items: list[dict] = []
        for v_ref in valid:
            cand = (root / v_ref.lstrip("/")).resolve() if v_ref.startswith("/") else (md_dir / v_ref).resolve()
            img_url = self.app.files.rel_url_for_path(cand) if cand.is_file() else ""
            items.append({
                "ref": v_ref,
                "name": Path(v_ref).name,
                "line": ref_lines.get(v_ref, 1),
                "status": "ok",
                "url": img_url,
            })
        for m_ref in missing:
            items.append({
                "ref": m_ref,
                "name": Path(m_ref).name,
                "line": ref_lines.get(m_ref, 1),
                "status": "missing",
                "url": "",
            })
        for u_ref in unreferenced:
            cand = (md_dir / u_ref).resolve()
            if not cand.is_file():
                cand = (root / u_ref.lstrip("/")).resolve()
            img_url = self.app.files.rel_url_for_path(cand) if cand.is_file() else ""
            items.append({
                "ref": u_ref,
                "name": Path(u_ref).name,
                "line": 0,
                "status": "unused",
                "url": img_url,
            })

        return {
            "path": self.app.files.rel_url_for_path(target),
            "referencedCount": len(seen_refs),
            "validCount": len(valid),
            "valid": valid,
            "missing": missing,
            "missingCount": len(missing),
            "unreferenced": unreferenced,
            "unreferencedCount": len(unreferenced),
            "items": items,
        }

    def api_md_image_audit(self, query: str) -> None:
        qs = urllib.parse.parse_qs(query)
        rel = qs.get("p", [""])[0]
        if not isinstance(rel, str) or not rel.strip():
            self.send_json(400, {"error": "Markdown path required"}); return
        target = self.app.files.safe_join("/" + self.app.files.quote_path(rel))
        if not target.is_file() or target.suffix.lower() not in {".md", ".markdown"}:
            self.send_json(404, {"error": "Markdown file not found"}); return
        try:
            audit = self._compute_md_image_audit(target)
        except OSError as exc:
            self.send_json(400, {"error": str(exc)}); return
        self.send_json(200, {"ok": True, **audit})

    def api_md_image_move_to_old(self) -> None:
        data = self.read_json(max_bytes=256 * 1024)
        rel = str(data.get("path") or "").strip()
        if not rel:
            self.send_json(400, {"error": "Markdown path required"}); return
        target = self.app.files.safe_join("/" + self.app.files.quote_path(rel))
        if not target.is_file() or target.suffix.lower() not in {".md", ".markdown"}:
            self.send_json(404, {"error": "Markdown file not found"}); return
        root = self.app.files.roots.root_containing(target.resolve())
        md_dir = target.parent.resolve()
        try:
            audit = self._compute_md_image_audit(target)
        except OSError as exc:
            self.send_json(400, {"error": str(exc)}); return

        requested_files = data.get("files")
        unused_set = set(audit.get("unreferenced") or [])
        if isinstance(requested_files, list) and requested_files:
            to_move = [str(f).replace("\\", "/").strip() for f in requested_files if str(f).replace("\\", "/").strip() in unused_set]
        else:
            to_move = list(audit.get("unreferenced") or [])

        old_dir = (md_dir / "assets" / "old").resolve()
        try:
            old_dir.relative_to(root)
        except ValueError:
            self.send_json(403, {"error": "Invalid assets/old directory"}); return

        moved: list[dict[str, str]] = []
        if to_move:
            old_dir.mkdir(parents=True, exist_ok=True)
            for rel_img in to_move:
                src_path = (md_dir / rel_img.lstrip("/")).resolve()
                try:
                    src_path.relative_to(md_dir)
                except ValueError:
                    continue
                if not src_path.is_file() or src_path.suffix.lower() not in _IMAGE_SUFFIXES:
                    continue
                if old_dir in src_path.parents:
                    continue
                dest_path = old_dir / src_path.name
                if dest_path.exists():
                    dest_path = old_dir / f"{src_path.stem}-{int(time.time())}{src_path.suffix}"
                try:
                    shutil.move(str(src_path), str(dest_path))
                    moved.append({
                        "from": rel_img,
                        "to": dest_path.relative_to(md_dir).as_posix(),
                    })
                except OSError:
                    continue

        updated_audit = self._compute_md_image_audit(target)
        self.send_json(200, {
            "ok": True,
            "moved": moved,
            "movedCount": len(moved),
            "targetDir": "assets/old",
            **updated_audit,
        })

    def api_md_document(self, query: str) -> None:
        qs = urllib.parse.parse_qs(query)
        rel = qs.get("p", [""])[0]
        target = self.app.files.safe_join("/" + self.app.files.quote_path(rel))
        try:
            result = read_markdown_document(target)
            self.send_json(200, {"ok": True, "path": self.app.files.rel_url_for_path(target), **result})
        except MarkdownEditorError as exc:
            self.send_json(exc.status, {"error": str(exc), **exc.details})

    def api_md_render(self) -> None:
        data = self.read_json(max_bytes=MAX_MARKDOWN_EDITOR_BYTES * 5)
        rel = data.get("path")
        content = data.get("content")
        if not isinstance(rel, str) or not rel:
            self.send_json(400, {"error": "Markdown path required"}); return
        if not isinstance(content, str):
            self.send_json(400, {"error": "Markdown content must be text"}); return
        if len(content.encode("utf-8")) > MAX_MARKDOWN_EDITOR_BYTES:
            self.send_json(413, {"error": "Markdown draft exceeds editor size limit"}); return
        if self.app.plugin is None or not hasattr(self.app.plugin, "render_markdown_draft"):
            self.send_json(503, {"error": "Markdown preview plugin unavailable"}); return
        target = self.app.files.safe_join("/" + self.app.files.quote_path(rel))
        if not target.is_file() or target.suffix.lower() not in {".md", ".markdown"}:
            self.send_json(404, {"error": "Markdown file not found"}); return
        try:
            mount_root, mount_prefix = self.app.files.roots.mount(target.resolve())
            body = self.app.plugin.render_markdown_draft(content, target, mount_root, mount_prefix)
            self.send_json(200, {"ok": True, "html": body})
        except (ValueError, OSError) as exc:
            self.send_json(400, {"error": str(exc)})
