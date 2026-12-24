"""Three-way region merge for live Markdown.

Three texts, one rule set (owner decisions, Dec 2026):

* ``T`` accepted baseline (``md_temp``)
* ``I`` the file on disk (anyone may have written it: Lantern bot, VS Code, ...)
* ``U`` the user's draft

``T -> I`` changes are the outside (green) ones, ``T -> U`` changes are the user's
(blue) ones.  No distinction is made about who wrote them.  The text is cut into
*clusters*: maximal groups of overlapping changes.  A cluster is

``green``     only I changed it
``blue``      only U changed it
``same``      both changed it to the same text
``conflict``  both changed it, differently

Applying a save decides each cluster inside the chosen scope and returns the new
``I``, ``T`` and ``U``.  A conflict is never written unless a choice is given,
and nothing the user typed is dropped: whatever is not resolved stays in ``U``.

Pure functions only; no I/O.  Offsets are line indexes, never guessed positions.
"""
from __future__ import annotations

import difflib
import hashlib
from dataclasses import dataclass, field
from typing import Iterable, Mapping

GREEN, BLUE, SAME, CONFLICT = "green", "blue", "same", "conflict"
CHOICE_I, CHOICE_U, CHOICE_T = "I", "U", "T"


def _norm(line: str) -> str:
    return line.replace("\r\n", "\n").replace("\r", "\n")


def _lines(text: str) -> list[str]:
    return text.splitlines(keepends=True)


SMALL_DIFF = 40_000        # len(a) * len(b) below this goes straight to difflib


def _opcodes(a: list[str], b: list[str]) -> list[tuple[str, int, int, int, int]]:
    """difflib-style opcodes that stay fast on long documents.

    difflib is quadratic on texts with many repeated lines (blank lines, rules), which a
    several-thousand-line Markdown file always has.  Equal lines at both ends are cut off,
    then lines that occur exactly once on each side anchor the rest (a patience diff);
    only the short stretches between anchors go to difflib.
    """
    if len(a) * len(b) <= SMALL_DIFF:
        return difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes()
    ops: list[tuple[str, int, int, int, int]] = []

    def emit(tag: str, i1: int, i2: int, j1: int, j2: int) -> None:
        if i1 == i2 and j1 == j2:
            return
        if ops and ops[-1][0] == tag == "equal" and ops[-1][2] == i1 and ops[-1][4] == j1:
            ops[-1] = ("equal", ops[-1][1], i2, ops[-1][3], j2)
        else:
            ops.append((tag, i1, i2, j1, j2))

    def change(i1: int, i2: int, j1: int, j2: int) -> None:
        if i1 == i2 and j1 == j2:
            return
        tag = "insert" if i1 == i2 else "delete" if j1 == j2 else "replace"
        if ops and ops[-1][0] != "equal" and ops[-1][2] == i1 and ops[-1][4] == j1:
            p = ops[-1]
            i1, j1 = p[1], p[3]
            ops.pop()
            tag = "insert" if i1 == i2 else "delete" if j1 == j2 else "replace"
        ops.append((tag, i1, i2, j1, j2))

    def walk(i1: int, i2: int, j1: int, j2: int) -> None:
        lo = 0
        while i1 + lo < i2 and j1 + lo < j2 and a[i1 + lo] == b[j1 + lo]:
            lo += 1
        hi = 0
        while i2 - hi > i1 + lo and j2 - hi > j1 + lo and a[i2 - 1 - hi] == b[j2 - 1 - hi]:
            hi += 1
        emit("equal", i1, i1 + lo, j1, j1 + lo)
        ai, aj, bi, bj = i1 + lo, i2 - hi, j1 + lo, j2 - hi
        if ai < aj or bi < bj:
            if (aj - ai) * (bj - bi) <= SMALL_DIFF or not _anchor(ai, aj, bi, bj):
                for tag, x1, x2, y1, y2 in difflib.SequenceMatcher(
                        None, a[ai:aj], b[bi:bj], autojunk=False).get_opcodes():
                    if tag == "equal":
                        emit("equal", ai + x1, ai + x2, bi + y1, bi + y2)
                    else:
                        change(ai + x1, ai + x2, bi + y1, bi + y2)
        emit("equal", i2 - hi, i2, j2 - hi, j2)

    def _anchor(ai: int, aj: int, bi: int, bj: int) -> bool:
        """Split a[ai:aj] / b[bi:bj] on lines unique to both; False when there are none."""
        count_a: dict[str, int] = {}
        for k in range(ai, aj):
            count_a[a[k]] = count_a.get(a[k], 0) + 1
        count_b: dict[str, int] = {}
        for k in range(bi, bj):
            count_b[b[k]] = count_b.get(b[k], 0) + 1
        where_b = {b[k]: k for k in range(bi, bj) if count_b[b[k]] == 1}
        pairs = [(k, where_b[a[k]]) for k in range(ai, aj)
                 if count_a[a[k]] == 1 and a[k] in where_b]
        if not pairs:
            return False
        tails: list[int] = []            # longest increasing subsequence on the b index
        tail_pair: list[int] = []
        prev: list[int] = [-1] * len(pairs)
        import bisect
        for n, (_x, y) in enumerate(pairs):
            at = bisect.bisect_left(tails, y)
            if at == len(tails):
                tails.append(y); tail_pair.append(n)
            else:
                tails[at] = y; tail_pair[at] = n
            prev[n] = tail_pair[at - 1] if at else -1
        chain: list[tuple[int, int]] = []
        n = tail_pair[-1]
        while n != -1:
            chain.append(pairs[n]); n = prev[n]
        chain.reverse()
        pi, pj = ai, bi
        for x, y in chain:
            walk(pi, x, pj, y)
            emit("equal", x, x + 1, y, y + 1)
            pi, pj = x + 1, y + 1
        walk(pi, aj, pj, bj)
        return True

    walk(0, len(a), 0, len(b))
    return ops


def _ops(base_keys: list[str], other_keys: list[str]) -> list[tuple[str, int, int, int, int]]:
    out: list[tuple[str, int, int, int, int]] = []
    for tag, t1, t2, o1, o2 in _opcodes(base_keys, other_keys):
        if tag == "replace" and t2 - t1 == o2 - o1 and t2 - t1 > 1:
            # Same number of lines on both sides: line n became line n, so each
            # line is its own change and neighbours do not become one conflict.
            out.extend(("replace", t1 + k, t1 + k + 1, o1 + k, o1 + k + 1) for k in range(t2 - t1))
        else:
            out.append((tag, t1, t2, o1, o2))
    return out


def _pos(opcodes: list[tuple[str, int, int, int, int]], t: int, *, after: bool = False) -> int:
    """Map a T boundary, distinguishing the two sides of a boundary insertion."""
    positions = []
    for tag, t1, t2, o1, o2 in opcodes:
        if t1 <= t <= t2:
            if tag == "equal":
                positions.append(o1 + (t - t1))
            elif tag == "insert":
                positions.extend((o1, o2))
            else:
                positions.append(o1 if t == t1 else o2)
    if positions:
        return max(positions) if after else min(positions)
    return opcodes[-1][4] if opcodes else 0


def _split_shared_boundary_insertions(ops, peer_ops, keys, peer_keys):
    """Factor a common boundary insertion out of a compound replacement.

    A carried draft can describe an identical outside insertion plus an adjacent
    user edit in one replacement. Represent their shared insertion only once.
    """
    inserts = {a: peer_keys[x:y] for tag, a, b, x, y in peer_ops if tag == "insert"}
    result = []
    for tag, a, b, x, y in ops:
        if tag != "replace" or y-x <= b-a:
            result.append((tag, a, b, x, y))
            continue
        left = inserts.get(a, [])
        right = inserts.get(b, [])
        if left and keys[x:x+len(left)] == left and y-x >= len(left):
            result.append(("insert", a, a, x, x+len(left)))
            x += len(left)
        suffix = None
        if right and y-x >= len(right) and keys[y-len(right):y] == right:
            suffix = ("insert", b, b, y-len(right), y)
            y -= len(right)
        result.append(("replace" if y>x else "delete", a, b, x, y))
        if suffix:
            result.append(suffix)
    return result


def _side_span(all_ops, members, ts: int, te: int) -> tuple[int, int]:
    """Lines of one side that make up the T range [ts, te)."""
    if not members:
        if ts == te:
            point = _pos(all_ops, ts)
            return point, point
        return _pos(all_ops, ts, after=True), _pos(all_ops, te)
    first, last = members[0], members[-1]
    return first[3] - (first[1] - ts), last[4] + (te - last[2])


@dataclass
class Cluster:
    index: int
    t_start: int
    t_end: int
    kind: str
    t_text: str
    i_text: str
    u_text: str
    i_span: tuple[int, int]
    u_span: tuple[int, int]
    id: str = ""

    def public(self) -> dict:
        return {"id": self.id, "kind": self.kind, "tStart": self.t_start, "tEnd": self.t_end,
                "iSpan": list(self.i_span), "uSpan": list(self.u_span),
                "tText": self.t_text, "iText": self.i_text, "uText": self.u_text}


@dataclass
class MergeResult:
    clusters: list[Cluster]
    new_i: str
    new_t: str
    new_u: str
    written: list[str] = field(default_factory=list)      # cluster ids that changed the file on disk
    resolved: list[str] = field(default_factory=list)     # cluster ids now equal in T, U and I
    pending: list[str] = field(default_factory=list)      # cluster ids still different afterwards
    conflicts: list[str] = field(default_factory=list)    # in-scope conflicts left without a choice

    @property
    def changed_disk(self) -> bool:
        return bool(self.written)


def _overlap(a_start: int, a_end: int, b_start: int, b_end: int) -> bool:
    if a_start == a_end and b_start == b_end:
        return a_start == b_start                       # two insertions at the same point
    return a_start < b_end and b_start < a_end          # real intersection (touching is fine)


def cluster_id(t_start: int, t_end: int, i_text: str, u_text: str) -> str:
    """Identity from span plus content, so a stale hunk never matches a moved one."""
    digest = hashlib.sha1(f"{_norm(i_text)}\0{_norm(u_text)}".encode("utf-8", "surrogatepass")).hexdigest()[:8]
    return f"{t_start}-{t_end}:{digest}"


def analyse(t: str, i: str, u: str, hold: Iterable[tuple[str, str]] = ()) -> list[Cluster]:
    held = [(_norm(a), _norm(b)) for a, b in hold]
    t_lines, i_lines, u_lines = _lines(t), _lines(i), _lines(u)
    t_keys = [_norm(x) for x in t_lines]
    i_keys, u_keys = [_norm(x) for x in i_lines], [_norm(x) for x in u_lines]
    i_ops, u_ops = _ops(t_keys, i_keys), _ops(t_keys, u_keys)
    i_ops, u_ops = (_split_shared_boundary_insertions(i_ops, u_ops, i_keys, u_keys),
                    _split_shared_boundary_insertions(u_ops, i_ops, u_keys, i_keys))
    changes = [(op[1], op[2], "I", op) for op in i_ops if op[0] != "equal"]
    changes += [(op[1], op[2], "U", op) for op in u_ops if op[0] != "equal"]
    changes.sort(key=lambda c: (c[0], c[1], c[2]))
    groups: list[dict] = []
    for start, end, side, op in changes:
        if groups and _overlap(groups[-1]["s"], groups[-1]["e"], start, end):
            g = groups[-1]
            g["e"] = max(g["e"], end)
        else:
            g = {"s": start, "e": end, "I": [], "U": []}
            groups.append(g)
        g[side].append(op)
    # Grouping is a sweep, so a later change may reach back into an earlier group's range.
    merged = True
    while merged:
        merged = False
        for n in range(len(groups) - 1):
            a, b = groups[n], groups[n + 1]
            if _overlap(a["s"], a["e"], b["s"], b["e"]):
                a["e"] = max(a["e"], b["e"])
                a["I"] += b["I"]; a["U"] += b["U"]
                del groups[n + 1]
                merged = True
                break
    clusters: list[Cluster] = []
    for g in groups:
        start, end = g["s"], g["e"]
        has_i, has_u = bool(g["I"]), bool(g["U"])
        i_span = _side_span(i_ops, g["I"], start, end)
        u_span = _side_span(u_ops, g["U"], start, end)
        t_text = "".join(t_lines[start:end])
        i_text = "".join(i_lines[i_span[0]:i_span[1]])
        u_text = "".join(u_lines[u_span[0]:u_span[1]])
        if has_i and not has_u:
            kind = GREEN
        elif has_u and not has_i:
            kind = BLUE
        else:
            kind = SAME if _norm(i_text) == _norm(u_text) else CONFLICT
        # The draft was typed on an older file and its text meets newer outside text
        # here: that is a conflict even though the accepted text already holds the outside text.
        # The held outside text names the region, so editing or deleting the user's text
        # there does not turn it into a plain edit.
        if kind == BLUE:
            # Expanding a previously held conflict to adjacent lines must not
            # turn it into an ordinary blue replacement. Compare whole lines,
            # not arbitrary substrings, and err on retaining a conflict.
            current_lines = _lines(_norm(i_text))
            def contains_held(hi):
                if not hi:
                    return not i_text
                needle = _lines(hi)
                return any(current_lines[n:n+len(needle)] == needle
                           for n in range(len(current_lines)-len(needle)+1))
            if any(contains_held(hi) for hi, _hu in held):
                kind = CONFLICT
        # A change that nets out to no text difference is not a cluster to show or save.
        if kind == GREEN and _norm(i_text) == _norm(t_text):
            continue
        if kind == BLUE and _norm(u_text) == _norm(t_text):
            continue
        cl = Cluster(len(clusters), start, end, kind, t_text, i_text, u_text, i_span, u_span)
        cl.id = cluster_id(start, end, i_text, u_text)
        clusters.append(cl)
    return clusters


def _eol_of(text: str) -> str | None:
    crlf = text.count("\r\n")
    counts = {"\r\n": crlf, "\n": text.count("\n") - crlf, "\r": text.count("\r") - crlf}
    present = [e for e, c in counts.items() if c]
    return present[0] if len(present) == 1 else None


def _fit_eol(piece: str, disk: str) -> str:
    eol = _eol_of(disk)
    if eol is None:
        return piece
    return _norm(piece).replace("\n", eol)


def merge(t: str, i: str, u: str, *, scope: Iterable[str] | None = None,
          choices: Mapping[str, str] | None = None,
          kinds: Iterable[str] | None = None,
          hold: Iterable[tuple[str, str]] = ()) -> MergeResult:
    """Decide the clusters inside ``scope`` (None = all) and build the new texts.

    ``kinds`` limits which cluster kinds may be decided at all (Lock writes only
    ``blue``).  ``choices`` maps a cluster id to ``"I"`` or ``"U"`` (needed for a conflict)
    or ``"T"`` (undo that chunk: file and draft return to the accepted text).
    ``hold`` lists (outside text, user text) pairs that conflicted when a stale draft was
    carried onto the current file; such a chunk stays a conflict until a choice is made.
    Everything not decided keeps its current text in all three versions.
    """
    clusters = analyse(t, i, u, hold)
    wanted = None if scope is None else set(scope)
    allowed = None if kinds is None else set(kinds)
    choices = choices or {}
    t_lines, i_lines, u_lines = _lines(t), _lines(i), _lines(u)
    out_i: list[str] = []
    out_t: list[str] = []
    out_u: list[str] = []
    written: list[str] = []
    resolved: list[str] = []
    pending: list[str] = []
    conflicts: list[str] = []
    prev_t, prev_i, prev_u = 0, 0, 0
    for cl in clusters:
        out_t.extend(t_lines[prev_t:cl.t_start])
        out_i.extend(i_lines[prev_i:cl.i_span[0]])
        out_u.extend(u_lines[prev_u:cl.u_span[0]])
        in_scope = (wanted is None or cl.id in wanted) and (allowed is None or cl.kind in allowed)
        new_text: str | None = None
        disk_text: str | None = None
        if in_scope:
            if choices.get(cl.id) == CHOICE_T:
                # Undo of one chunk: the file and the draft both go back to the accepted text.
                new_text = cl.t_text
                disk_text = cl.t_text
            elif cl.kind == GREEN or cl.kind == SAME:
                new_text = cl.i_text
            elif cl.kind == BLUE:
                new_text = cl.u_text
                disk_text = cl.u_text
            else:
                choice = choices.get(cl.id)
                if choice == CHOICE_U:
                    new_text = cl.u_text
                    disk_text = cl.u_text
                elif choice == CHOICE_I:
                    new_text = cl.i_text
                else:
                    conflicts.append(cl.id)
        if new_text is None:
            out_t.append(cl.t_text); out_i.append(cl.i_text); out_u.append(cl.u_text)
            pending.append(cl.id)
        else:
            out_t.append(_fit_eol(new_text, t))
            out_i.append(_fit_eol(disk_text, i) if disk_text is not None else cl.i_text)
            out_u.append(_fit_eol(new_text, u))
            resolved.append(cl.id)
            if disk_text is not None and _norm(disk_text) != _norm(cl.i_text):
                written.append(cl.id)
        prev_t, prev_i, prev_u = cl.t_end, cl.i_span[1], cl.u_span[1]
    out_t.extend(t_lines[prev_t:])
    out_i.extend(i_lines[prev_i:])
    out_u.extend(u_lines[prev_u:])
    return MergeResult(clusters, "".join(out_i), "".join(out_t), "".join(out_u),
                       written, resolved, pending, conflicts)
