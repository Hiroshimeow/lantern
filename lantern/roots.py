"""The set of served roots and the logical path space built on top of them.

One root keeps the historical logical paths ("docs/a.md").  With two or more
roots the first logical segment names the root ("Downloads/docs/a.md") and the
empty path is a virtual page that lists one tile per root.  Every module that
maps between logical paths and real paths goes through this class, so
containment is always checked on the resolved path against the root it names.
"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Optional, Sequence


class RootSet:
    def __init__(self, roots: Sequence[Path], labels: Optional[Sequence[str]] = None,
                 *, virtual_dir: Optional[Path] = None) -> None:
        resolved = [Path(r).resolve(strict=False) for r in roots]
        if not resolved:
            raise ValueError("at least one root is needed")
        self.roots: tuple[Path, ...] = tuple(resolved)
        if labels is None:
            labels = [""] * len(resolved)
        if len(labels) != len(resolved):
            raise ValueError("one label per root")
        self.labels: tuple[str, ...] = tuple(labels)
        self.multi = len(resolved) > 1
        if self.multi and (len(set(x.casefold() for x in self.labels)) != len(self.labels)
                           or any(not x or "/" in x or "\\" in x for x in self.labels)):
            raise ValueError("root labels must be unique plain names")
        self.primary = self.roots[0]
        # An empty real directory stands in for the page that lists the roots, so
        # code that stats or lists the logical root never needs a special case.
        self.virtual: Optional[Path] = None
        if self.multi:
            base = Path(virtual_dir) if virtual_dir else Path(tempfile.gettempdir()) / "lantern-virtual-root"
            base.mkdir(parents=True, exist_ok=True)
            self.virtual = base.resolve(strict=False)

    @classmethod
    def from_config(cls, config) -> "RootSet":
        from .config import root_labels
        served = tuple(getattr(config, "roots", ()) or (config.root,))
        cache = getattr(config, "cache_dir", None)
        return cls(served, root_labels(served) if len(served) > 1 else None,
                   virtual_dir=(Path(cache) / "virtual-root") if cache else None)

    # -- logical -> real ------------------------------------------------
    def root_for_parts(self, parts: Sequence[str]) -> tuple[Path, tuple[str, ...]]:
        """Return (root path, remaining parts); the virtual page for no parts."""
        if not self.multi:
            return self.primary, tuple(parts)
        if not parts:
            return self.virtual, ()
        wanted = parts[0].casefold() if os.name == "nt" else parts[0]
        for label, root in zip(self.labels, self.roots):
            if (label.casefold() if os.name == "nt" else label) == wanted:
                return root, tuple(parts[1:])
        raise PermissionError("unknown root")

    # -- real -> logical ------------------------------------------------
    def locate(self, resolved: Path) -> Optional[tuple[str, Path]]:
        """The (label, root) a resolved path lives in, or None when outside every root."""
        for label, root in zip(self.labels, self.roots):
            if resolved == root or root in resolved.parents:
                return label, root
        return None

    def mount(self, resolved: Path) -> tuple[Path, str]:
        """(root, served prefix) of a resolved path: the prefix is the root's name with several roots."""
        found = self.locate(resolved)
        if found is None:
            return self.primary, ""
        label, root = found
        return root, label if self.multi else ""

    def root_containing(self, resolved: Path) -> Path:
        """The root a resolved path lives in (the first root when it lives in none)."""
        found = self.locate(resolved)
        return found[1] if found else self.primary

    def is_virtual(self, resolved: Path) -> bool:
        return self.virtual is not None and resolved == self.virtual

    def logical(self, resolved: Path) -> str:
        """Logical path of a resolved path ("" for the root page / the only root)."""
        if self.is_virtual(resolved):
            return ""
        found = self.locate(resolved)
        if found is None:
            raise ValueError("path is outside every root")
        label, root = found
        rel = resolved.relative_to(root).as_posix()
        rel = "" if rel == "." else rel
        if not self.multi:
            return rel
        return label if not rel else label + "/" + rel

    def contains(self, resolved: Path) -> bool:
        return self.is_virtual(resolved) or self.locate(resolved) is not None

    def tiles(self) -> list[tuple[str, Path]]:
        return list(zip(self.labels, self.roots))
