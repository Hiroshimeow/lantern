from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _node(script: str) -> subprocess.CompletedProcess:
    node = shutil.which("node")
    assert node, "node is required for perf-cache frontend tests"
    env = {**os.environ, "LANTERN_ROOT": str(ROOT)}
    return subprocess.run(
        [node, "-e", script], capture_output=True, text=True, env=env, timeout=60,
    )


def test_perf_cache_lru_ttl_virtual_window_and_timing() -> None:
    result = _node(r"""
const assert = require('assert');
const perf = require(process.env.LANTERN_ROOT + '/static/gallery_perf_cache.js');

// LRU eviction + dispose + prefix invalidation
let disposed = 0;
const lru = new perf.LruCache(2);
lru.set('A:x', { dispose() { disposed++; } });
lru.set('A:y', 2);
assert.strictEqual(lru.get('A:x').dispose !== undefined, true); // touch -> MRU
lru.set('B:z', 3); // evicts A:y (LRU), not A:x
assert.strictEqual(lru.peek('A:y'), undefined);
assert.ok(lru.peek('A:x'));
assert.strictEqual(lru.invalidatePrefix('A:'), 1);
assert.strictEqual(disposed, 1);

// TTL expiry (listing-state cache contract)
let now = 1000;
const ttl = new perf.LruCache(4, { ttlMs: 5000, now: () => now });
ttl.set('B:folder', { items: [1] });
now += 4999; assert.ok(ttl.get('B:folder'));
now += 2; assert.strictEqual(ttl.get('B:folder'), undefined);
assert.strictEqual(ttl.stats.expirations, 1);

// Virtual window math: 1530 items, 6 cols, scrolled mid-list
const win = perf.virtualWindow({ scrollTop: 18000, viewportHeight: 900,
  rowHeight: 180, columns: 6, total: 1530, overscanRows: 2 });
assert.ok(win.startIndex > 0 && win.endIndex <= 1530);
assert.ok(win.endIndex - win.startIndex <= 6 * 11, 'window stays small');
assert.ok(win.topSpacer > 0 && win.bottomSpacer >= 0);

// Timing recorder stats
const rec = new perf.TimingRecorder();
[5, 10, 15, 20, 100].forEach(ms => rec.record('pane-switch', ms));
const stats = rec.stats('pane-switch');
assert.strictEqual(stats.count, 5);
assert.strictEqual(stats.median, 15);
assert.strictEqual(stats.max, 100);

// Lazy thumb activation is one-shot
const img = { dataset: { thumbSrc: '/thumb/1' }, classList: { remove() {} }, src: '' };
assert.strictEqual(perf.activateThumb(img), true);
assert.strictEqual(img.src, '/thumb/1');
assert.strictEqual(perf.activateThumb(img), false);
console.log('perf-cache pure helpers OK');
""")
    assert result.returncode == 0, result.stdout + result.stderr


def test_keep_alive_dom_swap_preserves_nodes_and_is_fast() -> None:
    result = _node(r"""
const assert = require('assert');
const perf = require(process.env.LANTERN_ROOT + '/static/gallery_perf_cache.js');

class FakeNode {
  constructor(id) { this.id = id; this.parent = null; this.children = []; }
  get firstChild() { return this.children[0] || null; }
  appendChild(node) {
    if (node.isFragment) {
      [...node.children].forEach(child => this.appendChild(child));
      node.children = [];
      return node;
    }
    if (node.parent) node.parent.removeChild(node);
    node.parent = this; this.children.push(node); return node;
  }
  removeChild(node) {
    const i = this.children.indexOf(node);
    if (i >= 0) this.children.splice(i, 1);
    node.parent = null; return node;
  }
}
const makeFragment = () => { const f = new FakeNode('frag'); f.isFragment = true; return f; };
const cache = new perf.KeepAliveDomCache(4, { createFragment: makeFragment });
const grid = new FakeNode('grid');
grid.scrollTop = 420;
const folderA = Array.from({ length: 220 }, (_, i) => new FakeNode('a' + i));
folderA.forEach(n => grid.appendChild(n));

// Leave A (capture), show B, then swap back: same node objects return.
cache.capture('B:folder-a', grid, { state: { scrollTop: 420 } });
assert.strictEqual(grid.children.length, 0);
const folderB = Array.from({ length: 220 }, (_, i) => new FakeNode('b' + i));
folderB.forEach(n => grid.appendChild(n));

const samples = [];
for (let i = 0; i < 50; i++) {
  const t0 = performance.now();
  const back = cache.swap(grid, 'B:folder-b', 'B:folder-a');
  const forth = cache.swap(grid, 'B:folder-a', 'B:folder-b');
  samples.push(performance.now() - t0);
  assert.ok(back.hit && forth.hit);
}
samples.sort((a, b) => a - b);
const median = samples[Math.floor(samples.length / 2)];
const p95 = samples[Math.floor(samples.length * 0.95)];
assert.ok(median < 50, `cached pane swap median ${median}ms must be <50ms`);
assert.ok(p95 < 50, `cached pane swap p95 ${p95}ms must be <50ms`);
assert.strictEqual(grid.children[0], folderB[0], 'node identity preserved');
assert.strictEqual(grid.children.length, 220);
console.log(`keep-alive swap 220 nodes x2: median=${median.toFixed(3)}ms p95=${p95.toFixed(3)}ms`);
""")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "median=" in result.stdout


def test_perf_cache_integration_markers() -> None:
    views = (ROOT / "lantern" / "views.py").read_text(encoding="utf-8")
    app = (ROOT / "static" / "gallery_app.js").read_text(encoding="utf-8")
    split = (ROOT / "static" / "gallery_split.js").read_text(encoding="utf-8")
    tree = (ROOT / "static" / "gallery_tree.js").read_text(encoding="utf-8")
    panes = (ROOT / "static" / "gallery_panes.js").read_text(encoding="utf-8")
    css = (ROOT / "static" / "gallery.css").read_text(encoding="utf-8")

    # Perf module loads before every consumer.
    assert 'asset_url("gallery_perf_cache.js")' in views
    assert views.index("gallery_perf_cache_js") < views.index("gallery_tree_js")
    assert views.index('src="{gallery_perf_cache_js}"') < views.index('src="{gallery_app_js}"')

    # Lazy thumbs: no eager src in either grid renderer.
    assert 'data-thumb-src="${escHtml(it.thumb)}"' in app
    assert 'data-thumb-src="${esc(item.thumb)}"' in split
    assert 'class="thumb" loading="lazy" decoding="async" src=' not in app

    # Render-signature keep-alive in primary, split and tree.
    assert "lastRenderSignature" in app and "renderSignature" in app
    assert "lastRenderSignature" in split
    assert "lastTreeSignature" in tree and "treeSignature" in tree

    # Listing-state LRU + fresh refresh bypass in split pane.
    assert "listingState" in split and "listingCacheKey" in split
    assert "fetchList(true, { fresh: true })" in split

    # Pane layer uses shared keep-alive caches, not HTML-string rebuilds.
    assert "LanternPerfCache" in panes
    assert "listingDom.swap" in panes
    assert "grid.innerHTML = cached.html" not in panes
    assert "perf?.timings?.record('pane-switch'" in panes

    # Markdown editor frames are LRU-bounded.
    assert "markdownFrames.size > 9" in split

    # Virtualization scoped by view with sane intrinsic sizes.
    assert ".grid:not(.list):not(.view-details) .card" in css
    assert "contain-intrinsic-size:auto 44px" in css
    assert ".card,.split-item{content-visibility:auto" not in css
