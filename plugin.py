#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Optional document preview plugin for LAN Drive.

This file is intentionally dependency-light. main.py must keep working when
this plugin is absent or broken. The public surface is small:
  - can_preview(path, config_path=None)
  - render_preview_page(path, root, config_path=None, app_title='LAN Drive')
  - info(config_path=None)
  - add_extension(config_path, pattern) / remove_extension(...)

Custom extension/pattern examples:
  .foo
  *.env.*
  *secret*
"""
from __future__ import annotations

import csv
import fnmatch
import html
import io
import json
import os
import re
import secrets
import string
import subprocess
import threading
import zipfile
import zlib
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple
from urllib.parse import quote, unquote, urlsplit, urlunsplit
from xml.etree import ElementTree as ET
from xml.parsers import expat

VERSION = "0.1.0"
MAX_PREVIEW_BYTES = 8 * 1024 * 1024
MAX_TEXT_CHARS = 600_000
MAX_TABLE_ROWS = 10000
MAX_TABLE_BATCH_ROWS = 160
MAX_TABLE_COLS = 64
MAX_OFFICE_XML_BYTES = 16 * 1024 * 1024
MAX_OFFICE_META_BYTES = 512 * 1024
MAX_CELL_CHARS = 2048
MAX_PDF_OUTPUT_BYTES = 1 * 1024 * 1024
MAX_PDF_INFLATE_BYTES = 4 * 1024 * 1024
MAX_PDF_PAGES = 25
MAX_PDF_SECONDS = 12
MARKDOWN_EXTS = {".md", ".markdown"}

BUILTIN_PATTERNS = [
    ".txt", ".text", ".md", ".markdown", ".rst", ".log",
    ".csv", ".tsv", ".json", ".jsonl", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".conf",
    ".env", "*.env", "*.env.*", "*.env-*", "env.*", "*env.local", "*env.production", "*env.development",
    ".py", ".sh", ".bash", ".zsh", ".fish", ".ps1", ".bat", ".cmd",
    ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".css", ".scss", ".html", ".htm",
    ".xml", ".svg", ".sql", ".go", ".rs", ".c", ".h", ".cpp", ".hpp", ".java",
    ".kt", ".swift", ".php", ".rb", ".lua", ".r", ".dockerfile",
    "dockerfile", "makefile", "readme", "license", "authorized_keys", "known_hosts", "hosts", "config",
    ".pdf", ".docx", ".xlsx", ".xlsm",
]

TEXTISH_EXTS = {
    ".txt", ".text", ".md", ".markdown", ".rst", ".log",
    ".csv", ".tsv", ".json", ".jsonl", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".conf", ".env",
    ".py", ".sh", ".bash", ".zsh", ".fish", ".ps1", ".bat", ".cmd", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx",
    ".css", ".scss", ".html", ".htm", ".xml", ".svg", ".sql", ".go", ".rs", ".c", ".h", ".cpp", ".hpp",
    ".java", ".kt", ".swift", ".php", ".rb", ".lua", ".r", ".dockerfile",
}

TEXTISH_NAMES = {
    "dockerfile", "makefile", "readme", "license", "authorized_keys", "known_hosts", "hosts", "config",
    ".env", ".gitignore", ".dockerignore", ".npmrc", ".yarnrc", ".pnpmrc", ".bashrc", ".zshrc", ".profile",
}


def h(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _default_config_path() -> Path:
    return Path(os.environ.get("LAN_DRIVE_PLUGIN_CONFIG", "/tmp/lan-drive-plugin-config.json"))


def _config_path(config_path: Optional[Path | str]) -> Path:
    return Path(config_path).expanduser().resolve() if config_path else _default_config_path()


def _load_config(config_path: Optional[Path | str]) -> Dict[str, Any]:
    path = _config_path(config_path)
    try:
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {"custom_patterns": []}


def _save_config(config_path: Optional[Path | str], data: Dict[str, Any]) -> None:
    path = _config_path(config_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _normalize_pattern(pattern: str) -> str:
    p = (pattern or "").strip().lower().replace("\\", "/")
    if not p:
        return ""
    if "/" in p:
        p = p.rsplit("/", 1)[-1]
    if not any(ch in p for ch in "*?[]") and not p.startswith("."):
        # `envx` should mean extension `.envx` rather than an exact filename.
        p = "." + p
    return p[:160]


def custom_patterns(config_path: Optional[Path | str] = None) -> List[str]:
    data = _load_config(config_path)
    out: List[str] = []
    for item in data.get("custom_patterns", []):
        p = _normalize_pattern(str(item))
        if p and p not in out:
            out.append(p)
    return out


def add_extension(config_path: Optional[Path | str], pattern: str) -> Dict[str, Any]:
    p = _normalize_pattern(pattern)
    if not p:
        raise ValueError("empty extension/pattern")
    data = _load_config(config_path)
    arr = custom_patterns(config_path)
    if p not in arr:
        arr.append(p)
    data["custom_patterns"] = arr
    _save_config(config_path, data)
    return info(config_path)


def remove_extension(config_path: Optional[Path | str], pattern: str) -> Dict[str, Any]:
    p = _normalize_pattern(pattern)
    data = _load_config(config_path)
    data["custom_patterns"] = [x for x in custom_patterns(config_path) if x != p]
    _save_config(config_path, data)
    return info(config_path)


def _suffix_chain(name: str) -> List[str]:
    # pathlib only returns the last suffix; for app.env.local we want .env.local and .local too.
    lname = name.lower()
    parts = lname.split(".")
    if len(parts) <= 1:
        return []
    return ["." + ".".join(parts[i:]) for i in range(1, len(parts))]


def _matches_any(path: Path, patterns: Iterable[str]) -> bool:
    name = path.name.lower()
    suffixes = set(_suffix_chain(name))
    suffixes.add(path.suffix.lower())
    for raw in patterns:
        p = _normalize_pattern(raw)
        if not p:
            continue
        if any(ch in p for ch in "*?[]"):
            if fnmatch.fnmatch(name, p):
                return True
        elif p.startswith("."):
            if p in suffixes or name.endswith(p):
                return True
        else:
            if name == p:
                return True
    return False


def can_preview(path: Path | str, config_path: Optional[Path | str] = None) -> bool:
    p = Path(path)
    if not p.is_file():
        return False
    return _matches_any(p, BUILTIN_PATTERNS) or _matches_any(p, custom_patterns(config_path))


def _kind(path: Path, config_path: Optional[Path | str] = None) -> str:
    name = path.name.lower()
    ext = path.suffix.lower()
    if ext in MARKDOWN_EXTS:
        return "markdown"
    if ext == ".pdf":
        return "pdf"
    if ext == ".docx":
        return "docx"
    if ext in {".xlsx", ".xlsm"}:
        return "xlsx"
    if ext in {".csv", ".tsv"}:
        return "csv"
    if ext in TEXTISH_EXTS or name in TEXTISH_NAMES or _matches_any(path, custom_patterns(config_path)) or _matches_any(path, ["*.env.*", "*.env-*"]):
        return "text"
    return "text"


def _read_limited_bytes(path: Path, limit: int = MAX_PREVIEW_BYTES) -> Tuple[bytes, bool]:
    # Slice-after-read defeats the memory cap for multi-gigabyte files.
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    return data[:limit], len(data) > limit


def _decode_text(data: bytes) -> str:
    for enc in ("utf-8-sig", "utf-8", "cp932", "cp1252", "latin-1"):
        try:
            return data.decode(enc)
        except Exception:
            continue
    return data.decode("utf-8", "replace")


def _is_probably_binary(data: bytes) -> bool:
    if b"\x00" in data[:4096]:
        return True
    if not data:
        return False
    sample = data[:4096]
    bad = sum(1 for b in sample if b < 9 or (13 < b < 32))
    return bad / max(1, len(sample)) > 0.18


def _render_text(path: Path) -> Tuple[str, str]:
    data, truncated = _read_limited_bytes(path)
    if _is_probably_binary(data):
        return "Binary-ish file", "<p>File này có vẻ là binary. Không render dạng text để tránh rác màn hình.</p>"
    text = _decode_text(data)
    if len(text) > MAX_TEXT_CHARS:
        text = text[:MAX_TEXT_CHARS]
        truncated = True
    note = "<div class='note'>Đã cắt preview để giữ UI nhẹ.</div>" if truncated else ""
    return "Text preview", f"{note}<pre class='text-preview'>{h(text)}</pre>"


def _trim_c0(value: str) -> str:
    return value.strip("".join(chr(i) for i in range(33)))


def _safe_markdown_target(url: str, source_path: Path, root: Path, image: bool = False, prefix: str = "") -> Optional[str]:
    raw = re.sub(r"[\t\r\n]", "", url)
    raw = _trim_c0(html.unescape(raw)).replace("\\", "/")
    if not raw or raw.startswith("//"):
        return None
    if raw.startswith("#"):
        return raw

    split = urlsplit(raw)
    scheme = split.scheme.lower()
    if scheme:
        if image or scheme not in {"http", "https", "mailto"}:
            return None
        return urlunsplit((scheme, split.netloc, split.path, split.query, split.fragment))

    decoded_path = unquote(split.path)
    if re.search(r"%(?:2e%?2e|2f)", decoded_path, flags=re.I):
        return None

    root_resolved = root.resolve()
    parent = source_path.resolve().parent
    if decoded_path.startswith("/"):
        relative = decoded_path.lstrip("/")
    else:
        try:
            parent_rel = parent.relative_to(root_resolved).as_posix()
        except ValueError:
            return None
        relative = "/".join(x for x in (parent_rel, decoded_path) if x)

    target = (root_resolved / Path(*[x for x in relative.split("/") if x not in {"", "."}])).resolve()
    try:
        rel = target.relative_to(root_resolved).as_posix()
    except ValueError:
        return None

    # With several roots the served path starts with the root's name (prefix).
    logical = "/".join(x for x in (prefix, rel) if x and x != ".")
    encoded = "/" + "/".join(quote(segment, safe="") for segment in logical.split("/") if segment)
    if split.query:
        encoded += "?" + split.query
    if split.fragment:
        encoded += "#" + split.fragment
    return encoded or "/"


_MD_PROTECTED_INLINE_RE = re.compile(
    r"\\([" + re.escape(string.punctuation) + r"])|`([^`\n]+)`"
)


def _md_inline(text: str, source_path: Path, root: Path, prefix: str = "") -> str:
    stash: List[str] = []

    def keep(fragment: str) -> str:
        token = f"\u0000MD{len(stash)}\u0000"
        stash.append(fragment)
        return token

    # Protect escaped punctuation and code spans BEFORE applying emphasis or
    # link markup. Escapes cannot become formatting delimiters, and backslashes
    # inside code spans are literal text rather than Markdown escapes.
    def preserve_literal(match: re.Match[str]) -> str:
        if match.group(1) is not None:
            return keep(h(match.group(1)))
        return keep(f"<code>{h(match.group(2))}</code>")

    work = _MD_PROTECTED_INLINE_RE.sub(preserve_literal, text)
    # Permit only safe Markdown hard breaks. All other inline HTML stays escaped;
    # escaped \<br> and backtick code are protected above and remain literal.
    work = re.sub(r"(?i)<br\s*/?>", lambda _: keep("<br>"), work)

    def image_repl(match: re.Match[str]) -> str:
        alt = match.group(1)
        target = _safe_markdown_target(match.group(2), source_path, root, image=True, prefix=prefix)
        if target is None:
            return alt
        return keep(f'<img src="{h(target)}" alt="{h(alt)}">')

    work = re.sub(r"!\[([^\]]*)\]\(([^)\r\n]*)\)", image_repl, work)

    def link_repl(match: re.Match[str]) -> str:
        label = match.group(1)
        target = _safe_markdown_target(match.group(2), source_path, root, image=False, prefix=prefix)
        if target is None:
            return label
        if target.startswith("#") or (target.startswith("/") and not target.startswith("//")):
            return keep(f'<a href="{h(target)}">{h(label)}</a>')
        return keep(
            f'<a href="{h(target)}" target="_blank" rel="noopener noreferrer">{h(label)}</a>'
        )

    work = re.sub(r"\[([^\]]+)\]\(([^)\r\n]*)\)", link_repl, work)
    escaped = h(work)
    escaped = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", escaped)
    # Unlike asterisks, CommonMark underscores inside words are literal.
    # Without word-boundary checks, names such as foo_bar_baz silently lose _.
    escaped = re.sub(r"(?<![\w_])__([^_\n]+)__(?![\w_])", r"<strong>\1</strong>", escaped)
    escaped = re.sub(r"(?<!\*)\*([^*\n]+)\*(?!\*)", r"<em>\1</em>", escaped)
    escaped = re.sub(r"(?<![\w_])_([^_\n]+)_(?![\w_])", r"<em>\1</em>", escaped)

    changed = True
    while changed:
        changed = False
        for i in range(len(stash) - 1, -1, -1):
            token = f"\u0000MD{i}\u0000"
            if token in escaped:
                escaped = escaped.replace(token, stash[i])
                changed = True
    return escaped


def _flush_md_paragraph(out: List[str], lines: List[str], source_path: Path, root: Path, prefix: str = "") -> None:
    if not lines:
        return
    text = " ".join(x.strip() for x in lines).strip()
    if text:
        out.append(f"<p>{_md_inline(text, source_path, root, prefix)}</p>")
    lines.clear()


def _split_table_row(line: str) -> List[str]:
    """Split GFM cells only at pipes outside code spans or escaped literals."""
    line = line.strip()
    cells: List[str] = []
    cell: List[str] = []
    code_ticks = 0
    i = 0
    while i < len(line):
        char = line[i]
        if char == "\\" and i + 1 < len(line) and line[i + 1] == "|":
            cell.append("|")
            i += 2
            continue
        if char == "`":
            end = i
            while end < len(line) and line[end] == "`":
                end += 1
            count = end - i
            if code_ticks == 0:
                code_ticks = count
            elif code_ticks == count:
                code_ticks = 0
            cell.append(line[i:end])
            i = end
            continue
        if char == "|" and code_ticks == 0:
            cells.append("".join(cell).strip())
            cell.clear()
        else:
            cell.append(char)
        i += 1
    cells.append("".join(cell).strip())
    if line.startswith("|"):
        cells.pop(0)
    if line.endswith("|") and cells:
        cells.pop()
    return cells[:MAX_TABLE_COLS]


def _is_table_separator(line: str) -> bool:
    cells = _split_table_row(line)
    return bool(cells) and all(re.fullmatch(r":?-+:?", cell) for cell in cells)


def _hide_md_html_comments(text: str) -> str:
    """Hide HTML comments in Preview, preserving fenced/inline code samples.

    Original Markdown bytes are never changed. Each removed comment line keeps
    its newline so comment-internal Markdown cannot become visible tables.
    """
    result: List[str] = []
    in_comment = False
    fence_char = ""
    fence_run = 0
    for line in text.splitlines(keepends=True):
        stripped = line.rstrip("\r\n")
        ending = line[len(stripped):]
        opener = re.match(r"^ {0,3}([`~])\1{2,}(.*)$", stripped)
        if fence_char:
            result.append(line)
            if re.fullmatch(rf" {{0,3}}{re.escape(fence_char)}{{{fence_run},}}\s*", stripped):
                fence_char = ""
                fence_run = 0
            continue
        if not in_comment and opener:
            fence_char = opener.group(1)
            fence_run = len(stripped.lstrip()) - len(stripped.lstrip().lstrip(fence_char))
            result.append(line)
            continue
        output: List[str] = []
        code_ticks = 0
        i = 0
        while i < len(stripped):
            if in_comment:
                close = stripped.find("-->", i)
                if close < 0:
                    break
                in_comment = False
                i = close + 3
                continue
            if stripped[i] == "\\" and i + 1 < len(stripped):
                output.append(stripped[i:i + 2])
                i += 2
                continue
            if stripped[i] == "`":
                end = i
                while end < len(stripped) and stripped[end] == "`":
                    end += 1
                count = end - i
                if code_ticks == 0:
                    code_ticks = count
                elif code_ticks == count:
                    code_ticks = 0
                output.append(stripped[i:end])
                i = end
                continue
            if code_ticks == 0 and stripped.startswith("<!--", i):
                in_comment = True
                i += 4
                continue
            output.append(stripped[i])
            i += 1
        result.append("".join(output) + ending)
    return "".join(result)


def _render_markdown_text(
    text: str,
    path: Path,
    root: Path,
    *,
    anchors: bool = False,
    truncated: bool = False,
    prefix: str = "",
) -> Tuple[str, str]:
    text = str(text).replace("\x00", "")
    if len(text) > MAX_TEXT_CHARS:
        text = text[:MAX_TEXT_CHARS]
        truncated = True

    lines = _hide_md_html_comments(text).splitlines()
    out: List[str] = []
    para: List[str] = []
    para_start = 0
    list_type = ""
    in_quote = False
    mermaid_count = 0

    def marker(line: int) -> str:
        return f' data-l="{line}"' if anchors else ''

    def flush() -> None:
        if not para:
            return
        before = len(out)
        _flush_md_paragraph(out, para, path, root, prefix)
        if len(out) > before:
            out[-1] = out[-1].replace("<p>", f'<p{marker(para_start + 1)}>', 1)

    def close_list() -> None:
        nonlocal list_type
        if list_type:
            out.append(f"</{list_type}>")
            list_type = ""

    def close_quote() -> None:
        nonlocal in_quote
        if in_quote:
            out.append("</blockquote>")
            in_quote = False

    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()

        opener = re.match(r"^ {0,3}([`~])\1{2,}(.*)$", line)
        if opener:
            code_line = i + 1
            flush()
            close_list()
            close_quote()
            char = opener.group(1)
            run = len(line.lstrip()) - len(line.lstrip().lstrip(char))
            info = opener.group(2).strip()
            close_re = re.compile(rf"^ {{0,3}}{re.escape(char)}{{{run},}}\s*$")
            end = i + 1
            while end < len(lines) and not close_re.match(lines[end]):
                end += 1
            code_lines = lines[i + 1:end]
            language = info.split(None, 1)[0] if info else ""
            if end >= len(lines):
                body = "\n".join(code_lines)
                attr = f' data-language="{h(language)}"' if language else ""
                out.append(f'<pre class="md-code"{marker(code_line)}{attr}><code>{h(body)}</code></pre>')
                break
            body = "\n".join(code_lines)
            if language.lower() == "mermaid" and mermaid_count < 24:
                mermaid_count += 1
                out.append(
                    f'<div class="mermaid-diagram"{marker(code_line)} data-diagram-index="{mermaid_count}">'
                    f'<pre class="mermaid-source"><code>{h(body)}</code></pre>'
                    '<div class="mermaid-output"></div>'
                    f'<button class="btn" type="button" data-action="png" data-diagram-index="{mermaid_count}" hidden>PNG</button>'
                    "</div>"
                )
            else:
                attr = f' data-language="{h(language)}"' if language else ""
                out.append(f'<pre class="md-code"{marker(code_line)}{attr}><code>{h(body)}</code></pre>')
            i = end + 1
            continue

        if i + 1 < len(lines) and "|" in line and _is_table_separator(lines[i + 1]):
            flush()
            close_list()
            close_quote()
            headers = _split_table_row(line)
            table_header_line = i + 1
            head = "".join(f"<th>{_md_inline(cell, path, root, prefix)}</th>" for cell in headers)
            i += 2
            # Keep a bounded row batch for DOM/layout cost, but do not leave
            # table mode when the batch fills. Each continuation repeats the
            # heading row; all remaining rows stay structured HTML, not a
            # paragraph of literal Markdown pipes.
            while True:
                rows: List[Tuple[int, List[str]]] = []
                while (i < len(lines) and "|" in lines[i] and lines[i].strip()
                       and len(rows) < MAX_TABLE_BATCH_ROWS):
                    rows.append((i + 1, _split_table_row(lines[i])))
                    i += 1
                body_rows = []
                for source_line, row in rows:
                    cells = row + [""] * max(0, len(headers) - len(row))
                    body_rows.append(
                        f'<tr{marker(source_line)}>' + "".join(
                            f"<td>{_md_inline(cell, path, root, prefix)}</td>"
                            for cell in cells[:len(headers)]
                        ) + "</tr>"
                    )
                out.append(
                    f'<div class="table-wrap"{marker(rows[0][0] if rows and rows[0][0] != table_header_line + 2 else table_header_line)}><table{marker(table_header_line)}><thead><tr>'
                    + head
                    + "</tr></thead><tbody>"
                    + "".join(body_rows)
                    + "</tbody></table></div>"
                )
                if i >= len(lines) or "|" not in lines[i] or not lines[i].strip():
                    break
            continue

        if not stripped:
            flush()
            close_list()
            close_quote()
            i += 1
            continue

        heading = re.match(r"^(#{1,6})\s+(.+?)\s*#*\s*$", stripped)
        if heading:
            flush()
            close_list()
            close_quote()
            level = len(heading.group(1))
            out.append(f'<h{level}{marker(i+1)}>{_md_inline(heading.group(2), path, root, prefix)}</h{level}>')
            i += 1
            continue

        if re.match(r"^(-{3,}|\*{3,}|_{3,})$", stripped):
            flush()
            close_list()
            close_quote()
            out.append(f'<hr{marker(i+1)}>')
            i += 1
            continue

        quote_match = re.match(r"^>\s?(.*)$", line)
        if quote_match:
            flush()
            close_list()
            if not in_quote:
                out.append("<blockquote>")
                in_quote = True
            out.append(f'<p{marker(i+1)}>{_md_inline(quote_match.group(1), path, root, prefix)}</p>')
            i += 1
            continue

        close_quote()
        ul = re.match(r"^\s*[-+*]\s+(.+)$", line)
        ol = re.match(r"^\s*\d+[.)]\s+(.+)$", line)
        if ul or ol:
            flush()
            tag = "ul" if ul else "ol"
            if list_type != tag:
                close_list()
                out.append(f"<{tag}>")
                list_type = tag
            item = (ul or ol).group(1)
            task = re.match(r"^\[([ xX])\]\s+(.*)$", item)
            if task:
                checked = " checked" if task.group(1).lower() == "x" else ""
                out.append(
                    f'<li class="task-item"{marker(i+1)}><input type="checkbox" disabled aria-label="task"'
                    + checked
                    + ">"
                    + _md_inline(task.group(2), path, root, prefix)
                    + "</li>"
                )
            else:
                out.append(f'<li{marker(i+1)}>{_md_inline(item, path, root, prefix)}</li>')
            i += 1
            continue

        close_list()
        if not para:
            para_start = i
        para.append(line)
        i += 1

    flush()
    close_list()
    close_quote()
    note = "<div class='note'>Preview truncated to keep the UI bounded.</div>" if truncated else ""
    return "Markdown preview", note + "<article class='md-preview'>" + "\n".join(out) + "</article>"


def _render_markdown(path: Path, root: Path, *, anchors: bool = False, prefix: str = "") -> Tuple[str, str]:
    data, truncated = _read_limited_bytes(path)
    text = _decode_text(data)
    return _render_markdown_text(text, path, root, anchors=anchors, truncated=truncated, prefix=prefix)


def render_markdown_draft(content: str, path: Path | str, root: Path | str, prefix: str = "") -> str:
    """Render an unsaved Markdown draft using the same safe parser and source anchors."""
    p = Path(path).resolve()
    rootp = Path(root).resolve()
    p.relative_to(rootp)
    _title, body = _render_markdown_text(content, p, rootp, anchors=True, prefix=prefix)
    return body


def _render_csv(path: Path) -> Tuple[str, str]:
    raw, truncated = _read_limited_bytes(path)
    text = _decode_text(raw)
    dialect = csv.excel_tab if path.suffix.lower() == ".tsv" else csv.excel
    reader = csv.reader(io.StringIO(text), dialect=dialect)
    rows: List[List[str]] = []
    for i, row in enumerate(reader):
        if i >= MAX_TABLE_ROWS:
            truncated = True
            break
        rows.append(row[:MAX_TABLE_COLS])
    if not rows:
        return "CSV preview", "<p>CSV/TSV rỗng.</p>"
    maxcols = max(len(r) for r in rows)
    html_rows = []
    for i, row in enumerate(rows):
        cells = "".join(("<th>" if i == 0 else "<td>") + h(row[j] if j < len(row) else "") + ("</th>" if i == 0 else "</td>") for j in range(maxcols))
        html_rows.append(f"<tr>{cells}</tr>")
    note = "<div class='note'>Đã cắt bảng preview.</div>" if truncated else ""
    return "CSV/TSV preview", note + "<div class='table-wrap'><table>" + "\n".join(html_rows) + "</table></div>"


def _xml_text(elem: ET.Element) -> str:
    return "".join(elem.itertext())


class _PreviewBudgetExceeded(ValueError):
    """A document is too large to preview inside the configured work budget."""


class _BudgetReader:
    """Limit actual decompressed ZIP bytes across all selected members, not file size."""

    def __init__(self, stream: Any, remaining: List[int]):
        self.stream = stream
        self.remaining = remaining

    def read(self, n: int = -1) -> bytes:
        if self.remaining[0] <= 0:
            # Detect whether more decompressed bytes exist without reading them.
            if self.stream.read(1):
                raise _PreviewBudgetExceeded("Preview exceeds decompressed XML budget")
            return b""
        want = min(n if n >= 0 else 16384, self.remaining[0] + 1)
        data = self.stream.read(want)
        if len(data) > self.remaining[0]:
            raise _PreviewBudgetExceeded("Preview exceeds decompressed XML budget")
        self.remaining[0] -= len(data)
        return data


def _zip_small_xml(z: zipfile.ZipFile, name: str) -> ET.Element:
    info = z.getinfo(name)
    if info.file_size > MAX_OFFICE_META_BYTES:
        raise _PreviewBudgetExceeded("Office metadata exceeds preview budget")
    with z.open(name) as stream:
        raw = stream.read(MAX_OFFICE_META_BYTES + 1)
    if len(raw) > MAX_OFFICE_META_BYTES:
        raise _PreviewBudgetExceeded("Office metadata exceeds preview budget")
    return ET.fromstring(raw)


def _render_docx(path: Path) -> Tuple[str, str]:
    """Stream Word text with incremental Expat callbacks; never construct the XML tree."""
    parts: List[str] = []
    remaining_xml = [MAX_OFFICE_XML_BYTES]
    visible_chars = 0
    truncated = False
    try:
        with zipfile.ZipFile(path) as z:
            names = (["word/document.xml"] +
                     [n for n in z.namelist() if n.startswith("word/") and n.endswith(".xml")
                      and any(k in n for k in ("header", "footer", "footnotes", "endnotes"))])
            # Only a bounded number of author-content parts are sampled.
            if len(names) > 9:
                truncated = True
            for name in names[:9]:
                if visible_chars >= MAX_TEXT_CHARS:
                    truncated = True
                    break
                pieces: List[str] = []
                state = {"text_depth": 0, "depth": 0, "remaining": MAX_TEXT_CHARS - visible_chars}
                parser = expat.ParserCreate(namespace_separator="}")

                def put(value: str) -> None:
                    if not value:
                        return
                    allowed = min(len(value), state["remaining"])
                    if allowed:
                        pieces.append(value[:allowed])
                        state["remaining"] -= allowed
                    if allowed < len(value) or state["remaining"] == 0:
                        raise _PreviewBudgetExceeded("DOCX text preview limit reached")

                def start(tag: str, attrs: Dict[str, str]) -> None:
                    local = tag.rsplit("}", 1)[-1].rsplit(":", 1)[-1]
                    state["depth"] += 1
                    if local == "t":
                        state["text_depth"] += 1
                    elif local == "tab":
                        put("\t")
                    elif local in {"br", "cr"}:
                        put("\n")

                def stop(tag: str) -> None:
                    local = tag.rsplit("}", 1)[-1].rsplit(":", 1)[-1]
                    if local == "t":
                        state["text_depth"] = max(0, state["text_depth"] - 1)
                    elif local == "p":
                        put("\n")
                    state["depth"] -= 1

                def characters(value: str) -> None:
                    if state["text_depth"]:
                        put(value)

                parser.StartElementHandler = start
                parser.EndElementHandler = stop
                parser.CharacterDataHandler = characters
                # Disable DTD, entity and external-resource processing in preview XML.
                parser.StartDoctypeDeclHandler = lambda *_args: (_ for _ in ()).throw(
                    _PreviewBudgetExceeded("DOCTYPE is not supported in preview"))
                parser.ExternalEntityRefHandler = lambda *_args: 0
                try:
                    with z.open(name) as stream:
                        reader = _BudgetReader(stream, remaining_xml)
                        while True:
                            chunk = reader.read(16384)
                            if not chunk:
                                parser.Parse(b"", True)
                                break
                            parser.Parse(chunk, False)
                except KeyError:
                    continue
                except (_PreviewBudgetExceeded, expat.ExpatError):
                    truncated = True
                text_part = "".join(pieces).strip()
                if text_part:
                    visible_chars += len(text_part)
                    parts.append(f"--- {name.replace('word/', '')} ---\n{text_part}")
                if truncated:
                    break
        body = "\n\n".join(parts).strip() or "Không trích được text từ DOCX này."
        if len(body) > MAX_TEXT_CHARS:
            body = body[:MAX_TEXT_CHARS]
            truncated = True
        if truncated:
            body += "\n\n[truncated: preview resource limit; open raw file for full document]"
        return "DOCX preview", f"<pre class='text-preview'>{h(body)}</pre>"
    except (zipfile.BadZipFile, OSError):
        return "DOCX preview", "<p>DOCX không đọc được hoặc tệp bị hỏng.</p>"


def _xlsx_sheet_names(z: zipfile.ZipFile) -> List[Tuple[str, str]]:
    try:
        root = _zip_small_xml(z, "xl/workbook.xml")
    except (KeyError, ET.ParseError):
        return []
    ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    rel_ns = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
    return [(s.attrib.get("name", "Sheet"), s.attrib.get(rel_ns + "id", ""))
            for s in root.findall(f".//{ns}sheet")[:5]]


def _xlsx_rels(z: zipfile.ZipFile) -> Dict[str, str]:
    try:
        root = _zip_small_xml(z, "xl/_rels/workbook.xml.rels")
    except (KeyError, ET.ParseError):
        return {}
    rels: Dict[str, str] = {}
    for rel in root:
        rid, target = rel.attrib.get("Id", ""), rel.attrib.get("Target", "")
        if rid and target:
            rels[rid] = ("xl/" + target) if not target.startswith("/") else target.lstrip("/")
    return rels


def _xlsx_shared_strings(z: zipfile.ZipFile, needed: set[int], budget: List[int]) -> Dict[int, str]:
    """SAX-stream shared strings without retaining an XML tree of omitted indices."""
    if not needed:
        return {}
    result: Dict[int, str] = {}
    state: Dict[str, Any] = {"index": -1, "chosen": False, "text": False, "pieces": [], "chars": 0, "cut": False}
    class _Complete(Exception):
        pass

    def start(tag: str, _attrs: Dict[str, str]) -> None:
        local = tag.rsplit("}", 1)[-1].rsplit(":", 1)[-1]
        if local == "si":
            state["index"] += 1
            state["chosen"] = state["index"] in needed
            state["pieces"] = []
            state["chars"] = 0
            state["cut"] = False
        elif local == "t":
            state["text"] = True

    def chars(value: str) -> None:
        if state["chosen"] and state["text"]:
            available = max(0, MAX_CELL_CHARS - state["chars"])
            state["pieces"].append(value[:available])
            state["chars"] += min(len(value), available)
            if len(value) > available:
                state["cut"] = True

    def end(tag: str) -> None:
        local = tag.rsplit("}", 1)[-1].rsplit(":", 1)[-1]
        if local == "t":
            state["text"] = False
        elif local == "si":
            if state["chosen"]:
                result[state["index"]] = "".join(state["pieces"]) + (" [truncated]" if state["cut"] else "")
            if len(result) >= len(needed) or state["index"] >= max(needed):
                raise _Complete()

    parser = expat.ParserCreate(namespace_separator="}")
    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CharacterDataHandler = chars
    parser.StartDoctypeDeclHandler = lambda *_args: (_ for _ in ()).throw(
        _PreviewBudgetExceeded("DOCTYPE is not supported in preview"))
    parser.ExternalEntityRefHandler = lambda *_args: 0
    try:
        with z.open("xl/sharedStrings.xml") as stream:
            reader = _BudgetReader(stream, budget)
            while True:
                chunk = reader.read(16384)
                if not chunk:
                    parser.Parse(b"", True)
                    break
                parser.Parse(chunk, False)
    except (KeyError, _PreviewBudgetExceeded, _Complete, expat.ExpatError):
        pass
    return result


def _cell_value(cell: ET.Element, shared: List[str]) -> str:
    ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    typ = cell.attrib.get("t", "")
    if typ == "inlineStr":
        return "".join(cell.itertext())
    v = cell.find(f"{ns}v")
    if v is None or v.text is None:
        return ""
    raw = v.text
    if typ == "s":
        try:
            return shared[int(raw)]
        except (IndexError, TypeError, ValueError):
            return raw
    return raw


def _xlsx_stream_rows(
    z: zipfile.ZipFile, target: str, budget: List[int]
) -> Tuple[List[List[Tuple[str, Any]]], set[int], bool]:
    """Process worksheet cells using SAX events, without retaining an XML element tree."""
    rows: List[List[Tuple[str, Any]]] = []
    references: set[int] = set()
    limited = False
    state: Dict[str, Any] = {
        "depth": 0, "in_sheet": False, "row": None, "cells": 0,
        "capture": False, "kind": "", "value": [], "chars": 0, "reading": False,
    }

    class _DoneSheet(Exception):
        pass

    def start(tag: str, attrs: Dict[str, str]) -> None:
        nonlocal limited
        local = tag.rsplit("}", 1)[-1].rsplit(":", 1)[-1]
        state["depth"] += 1
        if state["depth"] > 128:
            raise _PreviewBudgetExceeded("Worksheet XML nesting limit exceeded")
        if local == "sheetData":
            state["in_sheet"] = True
        elif local == "row" and state["in_sheet"]:
            if len(rows) >= MAX_TABLE_ROWS:
                limited = True
                raise _DoneSheet()
            state["row"] = []
            state["cells"] = 0
        elif local == "c" and state["row"] is not None:
            state["cells"] += 1
            state["capture"] = state["cells"] <= MAX_TABLE_COLS
            if not state["capture"]:
                limited = True
            else:
                state["kind"] = attrs.get("t", "")
                state["value"] = []
                state["chars"] = 0
        elif state["capture"] and (
            (local == "v" and state["kind"] != "inlineStr")
            or (local == "t" and state["kind"] == "inlineStr")
        ):
            state["reading"] = True

    def characters(value: str) -> None:
        nonlocal limited
        if not state["reading"]:
            return
        allowed = max(0, MAX_CELL_CHARS - state["chars"])
        if allowed:
            state["value"].append(value[:allowed])
            state["chars"] += min(allowed, len(value))
        if len(value) > allowed:
            limited = True

    def end(tag: str) -> None:
        local = tag.rsplit("}", 1)[-1].rsplit(":", 1)[-1]
        if local in {"v", "t"}:
            state["reading"] = False
        elif local == "c":
            if state["capture"] and state["row"] is not None:
                value = "".join(state["value"])
                if state["kind"] == "s":
                    try:
                        idx = int(value)
                        if idx < 0:
                            raise ValueError("negative index")
                        references.add(idx)
                        state["row"].append(("ref", idx))
                    except ValueError:
                        state["row"].append(("text", "[invalid shared string]"))
                else:
                    state["row"].append(("text", value))
            state["capture"] = False
            state["reading"] = False
        elif local == "row" and state["row"] is not None:
            rows.append(state["row"])
            state["row"] = None
        elif local == "sheetData":
            state["in_sheet"] = False
        state["depth"] -= 1

    parser = expat.ParserCreate(namespace_separator="}")
    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CharacterDataHandler = characters
    parser.StartDoctypeDeclHandler = lambda *_args: (_ for _ in ()).throw(
        _PreviewBudgetExceeded("DOCTYPE is not supported in preview"))
    parser.ExternalEntityRefHandler = lambda *_args: 0
    try:
        with z.open(target) as stream:
            reader = _BudgetReader(stream, budget)
            while True:
                chunk = reader.read(16384)
                if not chunk:
                    parser.Parse(b"", True)
                    break
                parser.Parse(chunk, False)
    except (_PreviewBudgetExceeded, expat.ExpatError, _DoneSheet):
        limited = True
    return rows, references, limited


def _render_xlsx(path: Path) -> Tuple[str, str]:
    budget = [MAX_OFFICE_XML_BYTES]
    sheets_data: List[Tuple[str, List[List[Tuple[str, Any]]]]] = []
    references: set[int] = set()
    limited = False
    ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    try:
        with zipfile.ZipFile(path) as z:
            try:
                names = _xlsx_sheet_names(z)
                rels = _xlsx_rels(z)
            except _PreviewBudgetExceeded:
                return "Excel preview", "<p>Office metadata vượt giới hạn preview; mở file gốc.</p>"
            for sheet_name, rid in names[:5]:
                target = rels.get(rid)
                if not target or target not in z.namelist():
                    continue
                rows, needed, partial = _xlsx_stream_rows(z, target, budget)
                references.update(needed)
                limited = limited or partial
                if rows:
                    sheets_data.append((sheet_name, rows))
                if not budget[0]:
                    limited = True
                    break
            shared = _xlsx_shared_strings(z, references, budget)
            if len(shared) != len(references):
                limited = True
    except (zipfile.BadZipFile, OSError):
        return "Excel preview", "<p>Excel không đọc được hoặc tệp bị hỏng.</p>"

    blocks: List[str] = []
    used_html = 0
    for sheet_name, rows in sheets_data:
        table_rows: List[str] = []
        for cells in rows:
            vals = [shared.get(value, "[shared string not available within preview limit]")
                    if kind == "ref" else str(value) for kind, value in cells]
            row_html = "<tr>" + "".join(f"<td>{h(val)}</td>" for val in vals) + "</tr>"
            if used_html + len(row_html) > MAX_TEXT_CHARS:
                limited = True
                break
            table_rows.append(row_html)
            used_html += len(row_html)
        if table_rows:
            blocks.append(f"<h2>{h(sheet_name)}</h2><div class='table-wrap'><table>{''.join(table_rows)}</table></div>")
        if limited and used_html >= MAX_TEXT_CHARS - MAX_CELL_CHARS:
            break
    if not blocks:
        return "Excel preview", "<p>Không thấy sheet/cell để preview.</p>"
    note = "<div class='note'>Preview tối đa 5 sheet, 160 hàng, 32 cột mỗi sheet; không tính công thức/style.</div>"
    if limited:
        note += "<div class='note'>[truncated] Preview bị giới hạn tài nguyên; mở file gốc để xem đầy đủ.</div>"
    return "Excel preview", note + "".join(blocks)


def _decode_pdf_string(s: str) -> str:
    # Minimal PDF literal string unescape.
    s = s.replace(r"\(", "(").replace(r"\)", ")").replace(r"\\", "\\")
    s = re.sub(r"\\n", "\n", s)
    s = re.sub(r"\\r", "\n", s)
    s = re.sub(r"\\t", "\t", s)
    def repl_oct(m: re.Match[str]) -> str:
        try:
            return chr(int(m.group(1), 8))
        except Exception:
            return ""
    return re.sub(r"\\([0-7]{1,3})", repl_oct, s)


def _extract_pdf_text_naive(data: bytes) -> str:
    """Best-effort fallback; cap expanded Flate streams before scanning text."""
    parts: List[str] = []
    expanded_budget = MAX_PDF_INFLATE_BYTES
    text_budget = MAX_TEXT_CHARS
    streams = re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", data, flags=re.S)
    any_stream = False
    for index, match in enumerate(streams):
        if index >= 400 or text_budget <= 0 or expanded_budget <= 0:
            break
        any_stream = True
        raw = match.group(1)
        header = data[max(0, match.start() - 300):match.start()]
        if b"FlateDecode" in header:
            try:
                inflater = zlib.decompressobj()
                raw = inflater.decompress(raw, expanded_budget)
            except zlib.error:
                continue
        if len(raw) > expanded_budget:
            raw = raw[:expanded_budget]
        expanded_budget -= len(raw)
        decoded = raw.decode("latin-1", "replace")
        for item in re.findall(r"\((?:\\.|[^\\)]){1,1000}\)\s*Tj", decoded):
            if text_budget <= 0:
                break
            value = _decode_pdf_string(item.rsplit(")", 1)[0][1:])
            parts.append(value[:text_budget])
            text_budget -= min(text_budget, len(value))
        if text_budget <= 0:
            break
        for arr in re.findall(r"\[(.*?)\]\s*TJ", decoded, flags=re.S):
            if text_budget <= 0:
                break
            vals = re.findall(r"\((?:\\.|[^\\)])*\)", arr)
            if vals:
                value = "".join(_decode_pdf_string(v[1:-1]) for v in vals)
                parts.append(value[:text_budget])
                text_budget -= min(text_budget, len(value))
    if not any_stream and data:
        plain = data[:MAX_PDF_INFLATE_BYTES].decode("latin-1", "replace")
        parts = [_decode_pdf_string(m.rsplit(")", 1)[0][1:])[:MAX_TEXT_CHARS]
                 for m in re.findall(r"\((?:\\.|[^\\)]){1,1000}\)\s*Tj", plain)[:400]]
    out = "\n".join(t.strip() for t in parts if t.strip())
    return re.sub(r"\n{3,}", "\n\n", out).strip()[:MAX_TEXT_CHARS]


def _pdftotext_bounded(path: Path) -> tuple[str, bool] | None:
    """Bound subprocess output without capture_output/communicate buffering whole PDFs."""
    command = ["pdftotext", "-f", "1", "-l", str(MAX_PDF_PAGES),
               "-layout", "-enc", "UTF-8", str(path), "-"]
    try:
        proc = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    except (FileNotFoundError, OSError):
        return None
    chunks: List[bytes] = []
    def read_stdout() -> None:
        if proc.stdout:
            chunks.append(proc.stdout.read(MAX_PDF_OUTPUT_BYTES + 1))
    reader = threading.Thread(target=read_stdout, daemon=True)
    try:
        reader.start()
        reader.join(MAX_PDF_SECONDS)
        if reader.is_alive():
            return ("", True)
        if proc.poll() is None and len(chunks[0]) > MAX_PDF_OUTPUT_BYTES:
            return (chunks[0][:MAX_PDF_OUTPUT_BYTES].decode("utf-8", "replace")[:MAX_TEXT_CHARS], True)
        try:
            exit_code = proc.wait(timeout=1)
        except subprocess.TimeoutExpired:
            return ("", True)
        if exit_code != 0:
            return None
        raw = chunks[0] if chunks else b""
        return raw[:MAX_PDF_OUTPUT_BYTES].decode("utf-8", "replace")[:MAX_TEXT_CHARS], (
            len(raw) > MAX_PDF_OUTPUT_BYTES)
    finally:
        if proc.poll() is None:
            proc.kill()
        try:
            proc.wait(timeout=1)
        except subprocess.TimeoutExpired:
            pass
        reader.join(timeout=1)
        if proc.stdout:
            proc.stdout.close()


def _render_pdf(path: Path) -> Tuple[str, str]:
    extracted = _pdftotext_bounded(path)
    if extracted is not None:
        text, limited = extracted
        if text.strip():
            note = "<div class='note'>Văn bản từ pdftotext, tối đa 25 trang đầu.</div>"
            if limited:
                note += "<div class='note'>[truncated] Đã dừng ở giới hạn preview.</div>"
            return "PDF preview", note + f"<pre class='text-preview'>{h(text)}</pre>"
        if limited:
            return "PDF preview", "<p>PDF preview vượt giới hạn thời gian/tài nguyên; mở file gốc.</p>"
    data, truncated = _read_limited_bytes(path, MAX_PREVIEW_BYTES)
    text = _extract_pdf_text_naive(data)
    if not text:
        return "PDF preview", "<p>Không trích được text bằng parser nhẹ; có thể mở PDF gốc.</p>"
    note = "<div class='note'>PDF parser dự phòng; Unicode/font phức tạp có thể thiếu.</div>"
    if truncated:
        note += "<div class='note'>[truncated] Chỉ đọc phần đầu file.</div>"
    return "PDF preview", note + f"<pre class='text-preview'>{h(text)}</pre>"


def render_content(path: Path | str, config_path: Optional[Path | str] = None, root: Optional[Path | str] = None, prefix: str = "") -> Tuple[str, str]:
    p = Path(path)
    kind = _kind(p, config_path)
    if kind == "markdown":
        return _render_markdown(p, Path(root) if root is not None else p.parent, prefix=prefix)
    if kind == "pdf":
        return _render_pdf(p)
    if kind == "docx":
        return _render_docx(p)
    if kind == "xlsx":
        return _render_xlsx(p)
    if kind == "csv":
        return _render_csv(p)
    return _render_text(p)


def render_preview_page(path: Path | str, root: Path | str, config_path: Optional[Path | str] = None, app_title: str = "LAN Drive", *, pdf_text: bool = False, anchor_spike: bool = False, embedded: bool = False, prefix: str = "") -> bytes:
    p = Path(path)
    rootp = Path(root)
    try:
        rel = p.resolve().relative_to(rootp.resolve()).as_posix()
    except Exception:
        rel = p.name
    rel = "/".join(x for x in (prefix, rel) if x)     # several roots: the served path starts with the root's name
    visual_markdown = p.suffix.lower() in {".md", ".markdown"} and _kind(p, config_path) == "markdown"
    is_pdf = p.suffix.lower() == ".pdf" and _kind(p, config_path) == "pdf"
    raw_url = "/" + "/".join([quote_component(x) for x in rel.split("/")])
    preview_url = "/api/plugin/preview?p=" + quote_component(rel)
    if is_pdf and not pdf_text:
        # Native PDF viewers preserve pages, fonts, images and scrolling.
        # Embedding the existing range-capable file endpoint is O(1) in the
        # document size and never runs pdftotext on the initial click.
        title = "PDF preview"
        body = (
            '<div class="pdf-viewer">'
            f'<iframe class="pdf-native" title="PDF document" src="{h(raw_url)}">'
            '</iframe></div>'
            '<div class="note pdf-fallback">If your browser cannot display PDFs inline, '
            f'<a href="{h(raw_url)}" target="_blank" rel="noopener noreferrer">Open PDF in a new tab</a>'
            ' or download the original.</div>'
        )
    elif visual_markdown and anchor_spike:
        # Render once. Source-line metadata is required by normal mode switching.
        title, body = _render_markdown(p, rootp, anchors=True, prefix=prefix)
    else:
        title, body = render_content(p, config_path, rootp, prefix)
    nonce = secrets.token_urlsafe(24)
    csp = (
        "default-src 'none'; "
        f"script-src 'nonce-{nonce}'; "
        "style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data: blob:; "
        + "connect-src 'self' ws: wss:; worker-src 'self' blob:; "
        + ("frame-src 'self'; " if is_pdf and not pdf_text else "")
        + "base-uri 'none'; "
        + "object-src 'none'; "
        + "form-action 'none'"
    )
    css = """
:root{color-scheme:dark;--bg:#080a0f;--panel:#10151e;--line:#283343;--text:#f8fafc;--muted:#b9c4d0;--accent:#68e37a}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:14px/1.55 system-ui,-apple-system,Segoe UI,sans-serif}.bar{position:sticky;top:0;z-index:5;display:flex;flex-wrap:wrap;gap:10px;align-items:center;padding:10px 12px;background:rgba(16,21,30,.94);border-bottom:1px solid var(--line);backdrop-filter:blur(12px)}.title{font-weight:850;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.grow{flex:1}.btn{height:34px;padding:0 11px;border-radius:11px;border:1px solid rgba(255,255,255,.12);background:#151d29;color:var(--text);text-decoration:none;display:inline-flex;align-items:center;font-weight:750;cursor:pointer}.btn.primary{background:linear-gradient(135deg,#54ee69,#7eaaff);color:#061007;border:0}.md-modes{display:inline-flex;gap:3px;align-items:center;border:1px solid var(--line);border-radius:12px;padding:3px;background:#0a101b}.md-modes>.btn{border:0;height:30px;background:transparent}.md-modes>.btn[aria-pressed="true"]{background:#263957;color:#eaf7ff}.content{padding:14px}.note{padding:8px 10px;margin:0 0 10px;border:1px solid rgba(255,255,255,.1);border-radius:12px;background:rgba(255,255,255,.04);color:var(--muted)}.text-preview{margin:0;padding:14px;border:1px solid var(--line);border-radius:14px;background:#05070b;color:#eef7ef;white-space:pre-wrap;word-break:break-word;font:13px/1.5 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace}.md-preview{max-width:none;width:100%;margin:0;padding:18px 22px;border:1px solid var(--line);border-radius:16px;background:#0b1018;color:#edf5ff;font-size:15px;line-height:1.72}.md-preview h1,.md-preview h2,.md-preview h3{line-height:1.25;border-bottom:1px solid rgba(255,255,255,.1);padding-bottom:.28em}.md-preview a{color:#8db4ff}.md-preview img{max-width:min(100%,760px);max-height:70vh;width:auto;height:auto;object-fit:contain;vertical-align:middle}.md-preview code{background:#18202c;border:1px solid rgba(255,255,255,.09);border-radius:6px;padding:.1em .35em}.md-code{padding:12px 14px;border:1px solid #263142;border-radius:13px;background:#05070b;overflow:auto}.md-preview blockquote{margin:10px 0;padding:4px 12px;border-left:4px solid var(--accent);background:rgba(104,227,122,.06);color:var(--muted)}.md-preview hr{border:0;border-top:1px solid var(--line);margin:18px 0}.table-wrap{overflow:auto;border:1px solid var(--line);border-radius:14px;background:#070a10;margin:10px 0}.table-wrap table{border-collapse:collapse;min-width:100%;font:13px/1.4 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace}.table-wrap td,.table-wrap th{border:1px solid #263142;padding:6px 8px;vertical-align:top;max-width:360px;white-space:pre-wrap}.table-wrap th{background:#111827;position:sticky;top:0}h2{margin:18px 0 8px;font-size:16px}.muted{color:var(--muted)}.task-item{list-style:none}.task-item input{margin-right:.5em}.mermaid-diagram{margin:14px 0;padding:12px;border:1px solid var(--line);border-radius:14px;background:#fff;color:#111}.mermaid-output svg{max-width:100%;height:auto}.pdf-viewer{height:calc(100dvh - 126px);min-height:330px;border:1px solid var(--line);border-radius:12px;overflow:hidden;background:#20242d}.pdf-native{display:block;width:100%;height:100%;border:0}.pdf-fallback{font-size:12px;margin-top:8px;padding:7px 9px}.pdf-fallback a{color:#8db4ff}
body:has(.md-bar){padding-top:var(--md-bar-height,46px)}.bar.md-bar{position:fixed;top:0;left:0;right:0;z-index:50;display:flex;flex-wrap:wrap;align-items:center;gap:6px;padding:4px 10px;box-shadow:0 4px 14px rgba(0,0,0,.25)}.md-bar .bar-top{display:inline-flex;align-items:center;gap:6px;min-width:0;flex-shrink:0}.md-bar .bar-bottom{display:inline-flex;align-items:center;gap:6px;min-height:28px;padding-top:0;border-top:0;margin-top:0;flex:1 1 auto;min-width:0;overflow-x:auto;scrollbar-width:thin}.md-bar .title{max-width:min(24vw,280px);font-size:12.5px;color:#dbeafe}.md-bar .btn{height:27px;padding:0 8px;font-size:12px;border-radius:8px;white-space:nowrap;flex-shrink:0}.md-bar .md-modes{padding:2px;border-radius:9px}.md-bar .md-modes>.btn{height:25px}.md-bar .md-edit-actions{display:flex;align-items:center;gap:5px;flex-shrink:0}.md-bar .md-edit-actions[hidden],.md-bar .md-global-status[hidden]{display:none!important}.md-bar .md-global-status{flex:0 1 auto;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:#a9c2d3;font-size:11px}.md-bar .md-global-status[data-kind=error]{color:#ff9b9b}.md-bar .md-global-status[data-kind=warn]{color:#e9cb85}body:has(.md-bar) .content{padding:8px 12px}body:has(.md-bar) .content.md-editing>.note,body:has(.md-bar) .content.md-editing>.muted{display:none}body:has(.md-bar) .md-preview{max-width:none;width:100%;margin:0}html:has(.md-bar){scroll-padding-top:calc(var(--md-bar-height,82px) + 10px)}@media(max-width:760px){.md-bar .title{max-width:24vw}.md-bar .bar-top{gap:4px}.md-bar .bar-bottom{overflow-x:auto;scrollbar-width:thin}body:has(.md-bar) .content{padding:6px}body:has(.md-bar) .md-preview{padding:12px}}\n@media print{body:has(.md-bar){padding-top:0!important}}\n@media print{:root{color-scheme:light}body,.md-preview{background:#fff!important;color:#111!important}.bar,.muted,.note,.mermaid-diagram>.btn{display:none!important}.content{padding:0}.md-preview{max-width:none;border:0;padding:0}.table-wrap,.md-code{overflow:visible!important}th{position:static!important}pre{white-space:pre-wrap!important;overflow:visible!important}.mermaid-output svg{width:auto!important;max-width:100%!important;max-height:85vh!important;height:auto!important}.mermaid-output svg[aria-roledescription="gantt"] text{font-size:20px!important}.mermaid-output svg[aria-roledescription="gantt"] .titleText{font-size:24px!important}.md-preview h1,.md-preview h2,.md-preview h3{break-after:avoid-page}.mermaid-diagram{border:0;padding:0;break-inside:avoid-page;page-break-inside:avoid}}
"""
    mermaid_script = (
        f'<script nonce="{h(nonce)}" src="/static/vendor/mermaid-11.17.2.min.js" defer></script>\n'
        if 'class="mermaid-diagram"' in body else ""
    )
    helper_script = f'<script nonce="{h(nonce)}" src="/static/markdown_preview.js" defer></script>'
    if visual_markdown and anchor_spike:
        helper_script += f'<script nonce="{h(nonce)}" src="/static/markdown_anchor_bridge.js" defer></script>'
    if visual_markdown:
        helper_script += f'<script nonce="{h(nonce)}" src="/static/markdown_table_interactions.js" defer></script>'
        helper_script += f'<script nonce="{h(nonce)}" src="/static/markdown_draft_diff.js" defer></script>'
    if not embedded:
        helper_script += f'<script nonce="{h(nonce)}" src="/static/chatbot.js" defer></script>'
    visual_script = (
        f'<script nonce="{h(nonce)}" src="/static/markdown_visual_shell.js" defer></script>'
        if visual_markdown else ""
    )
    mode_controls = (
        '<div class="md-modes" role="group" aria-label="Markdown mode">'
        f'<button class="btn" type="button" data-action="mode-preview" aria-pressed="true" data-path="{h(rel)}">Preview</button>'
        + f'<button class="btn" type="button" data-action="visual-edit" aria-pressed="false" data-path="{h(rel)}">Edit visually</button>'
        + f'<button class="btn" type="button" data-action="mode-source" aria-pressed="false" data-path="{h(rel)}">Source</button>'
        + '</div>'
        if visual_markdown else f'<a class="btn" href="{h(preview_url)}">Preview</a>'
    )
    pdf_action = (
        f'<a class="btn" href="{h(preview_url)}&amp;view=text">Extract text (slower)</a>'
        if is_pdf and not pdf_text else
        f'<a class="btn" href="{h(preview_url)}">View PDF pages</a>'
        if is_pdf else ""
    )
    print_button = '' if (visual_markdown or (is_pdf and not pdf_text)) else (
        '<button class="btn" type="button" data-action="print">Print / Save as PDF</button>'
    )
    table_style = ('<link rel="stylesheet" href="/static/markdown_table_interactions.css">'
                   if visual_markdown else '')
    chat_style = '<link rel="stylesheet" href="/static/chatbot.css">'
    edit_actions = (
        '<div class="md-edit-actions" data-md-edit-actions hidden>'
        '<button class="btn primary" type="button" data-action="md-save">Save</button>'
        '</div>' if visual_markdown else ''
    )
    top_controls = (
        f'<button class="btn" type="button" data-action="back">↩ Back</button>'
        f'<div class="title">{h(rel)}</div>'
        f'{edit_actions}'
        if visual_markdown else (
            f'<button class="btn" type="button" data-action="back">↩ Back</button>'
            f'<div class="title">{h(title)} · {h(rel)}</div><div class="grow"></div>'
            f'{print_button}{pdf_action}'
            + f'<a class="btn" href="{h(raw_url)}?edit=1">Edit</a>'
            + f'<a class="btn" href="{h(raw_url)}" target="_blank" rel="noopener noreferrer">Open raw</a>'
            + f'<a class="btn primary" href="{h(raw_url)}?download=1">Download</a>'
        )
    )
    header = (
        f'<div class="bar-top">{top_controls}</div>'
        f'<div class="bar-bottom">{mode_controls}'
        '<span class="md-global-status" data-md-status role="status" aria-live="polite" hidden></span>'
        '</div>' if visual_markdown else top_controls + mode_controls
    )
    sub_banner = '' if visual_markdown else f'<div class="muted">{h(app_title)} plugin preview · {h(p.name)}</div>'
    body_attrs = f' data-lantern-chat-kind="{"markdown" if visual_markdown else "file"}" data-lantern-chat-path="{h(rel)}"'
    if embedded:
        # Embedded in a Markdown pane: the parent workspace owns ONE shared
        # toolbar (mode/save/terminal/split/wrap/version/formatting) acting
        # on the focused pane. This document is content only, edge-to-edge:
        # no duplicated bar, no floating card margins/max-width.
        body_attrs += ' class="md-embedded"'
        css += (
            'body.md-embedded{padding-top:0!important;height:100dvh;overflow:auto}'
            'body.md-embedded .bar{display:none!important}'
            'body.md-embedded .content{padding:0!important;margin:0!important;max-width:none!important;width:100%!important;min-height:100dvh}'
            'body.md-embedded .md-preview{border:0!important;border-radius:0!important;box-shadow:none!important;margin:0!important;max-width:none!important;width:100%!important;min-height:100dvh;padding:14px 18px!important}'
            'body.md-embedded .md-visual-shell{border:0!important;border-radius:0!important;margin:0!important;max-width:none!important;width:100%!important;min-height:100dvh}'
            'body.md-embedded .md-docx-ribbon,body.md-embedded .md-visual-tools{display:none!important}'
            'body.md-embedded .md-docx-studio{gap:0!important}'
            'body.md-embedded article.md-preview.md-docx-surface{border:0!important;border-radius:0!important;box-shadow:none!important;min-height:100dvh;padding:14px 18px!important}'
            'body.md-embedded .md-source-editor-wrap{border:0!important;border-radius:0!important;min-height:100dvh}'
            'body.md-embedded .content.md-split-active{gap:0!important}'
            'body.md-embedded .md-docx-table-bar{top:0!important;border-radius:0!important}'
        )
    page = f"""<!doctype html>
<html lang="vi"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta http-equiv="Content-Security-Policy" content="{h(csp)}"><title>{h(rel) if visual_markdown else f"{h(title)} - {h(rel)}"}</title><style>{css}</style>
{mermaid_script}{table_style}{chat_style}{helper_script}{visual_script}</head>
<body{body_attrs}>
<div class="bar{' md-bar' if visual_markdown else ''}">{header}</div>
<div class="content" data-doc-name="{h(p.stem)}">{sub_banner}{body}</div>
</body></html>"""
    return page.encode("utf-8", "surrogateescape")


def quote_component(s: str) -> str:
    from urllib.parse import quote
    return quote(s)


def info(config_path: Optional[Path | str] = None) -> Dict[str, Any]:
    return {
        "ok": True,
        "version": VERSION,
        "builtin_patterns": BUILTIN_PATTERNS,
        "custom_patterns": custom_patterns(config_path),
        "formats": ["markdown", "text/env/code/log", "csv/tsv", "pdf", "docx", "xlsx/xlsm"],
        "notes": [
            "DOCX/XLSX preview uses stdlib OOXML parsing, no formatting/macros.",
            "PDF opens immediately in the browser's native viewer; optional text extraction uses pdftotext when installed.",
            "Legacy .doc/.xls binary Office is not parsed by stdlib; use raw download or convert.",
        ],
    }
