from __future__ import annotations

import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class GalleryDragDropContracts(unittest.TestCase):
    def test_dragdrop_module_is_shared_by_cards_tree_and_touch_fallback(self) -> None:
        views = (ROOT / "lantern" / "views.py").read_text(encoding="utf-8")
        routes = (ROOT / "lantern" / "http" / "routes" / "files.py").read_text(encoding="utf-8")
        app = (ROOT / "static" / "gallery_app.js").read_text(encoding="utf-8")
        tree = (ROOT / "static" / "gallery_tree.js").read_text(encoding="utf-8")
        css = (ROOT / "static" / "gallery.css").read_text(encoding="utf-8")

        self.assertIn('asset_url("gallery_dragdrop.js")', views)
        self.assertLess(
            views.index('src="{gallery_dragdrop_js}"'),
            views.index('src="{gallery_tree_js}"'),
        )
        self.assertIn("window.LanternDragDrop.beginDrag", app)
        self.assertIn("grid.addEventListener('dragstart'", app)
        self.assertIn("window.LanternDragDrop?.inspectDrag", tree)
        self.assertIn("window.LanternDragDrop?.readDrop", tree)
        self.assertIn('id="mobileMoreActBtn"', routes)
        for action in ('copy', 'cut', 'move', 'paste'):
            self.assertIn(f'data-act="{action}"', routes)
        self.assertIn(".drag-source", css)
        self.assertIn(".drop-target", css)

    def test_payload_filtering_modifier_and_drag_session_in_node(self) -> None:
        script = r'''
const fs = require('fs');
const vm = require('vm');
const assert = require('assert');
const sandbox = { window: {}, console };
sandbox.window.window = sandbox.window;
vm.createContext(sandbox);
vm.runInContext(
  fs.readFileSync('static/gallery_dragdrop.js', 'utf8'),
  sandbox,
  { filename: 'static/gallery_dragdrop.js' },
);

const api = sandbox.window.LanternDragDrop;
assert.ok(api);
assert.strictEqual(api.MIME, 'application/x-lantern-paths');

const unicodePath = 'Docs/\u0110\u1eb7c bi\u1ec7t #1 & 100%.txt';
const encoded = api.encodePayload([
  { path: unicodePath, isDir: false },
  { path: 'Folder', isDir: true },
  { path: unicodePath, isDir: false },
]);
const decoded = api.decodePayload(encoded);
assert.strictEqual(
  JSON.stringify(decoded.map(item => [item.path, item.isDir])),
  JSON.stringify([[unicodePath, false], ['Folder', true]]),
);
assert.ok(!encoded.includes('%23'));

let prepared = api.prepareTransfer(decoded, 'Target', 'move');
assert.strictEqual(JSON.stringify(prepared.paths), JSON.stringify([unicodePath, 'Folder']));
assert.strictEqual(prepared.mode, 'move');
assert.strictEqual(prepared.destination, 'Target');

prepared = api.prepareTransfer(
  [{ path: 'Folder', isDir: true }, { path: 'Folder/child.txt', isDir: false }],
  'Folder/Subdir',
  'move',
);
assert.strictEqual(JSON.stringify(prepared.paths), '[]');
assert.ok(prepared.rejected.some(item => item.reason === 'self-nesting'));

prepared = api.prepareTransfer([{ path: 'Target/a.txt', isDir: false }], 'Target', 'move');
assert.strictEqual(JSON.stringify(prepared.paths), '[]');
assert.strictEqual(prepared.rejected[0].reason, 'same-parent');
prepared = api.prepareTransfer([{ path: 'Target/a.txt', isDir: false }], 'Target', 'copy');
assert.strictEqual(JSON.stringify(prepared.paths), JSON.stringify(['Target/a.txt']));

assert.strictEqual(api.requestedMode({}), 'move');
assert.strictEqual(api.requestedMode({ ctrlKey: true }), 'copy');
assert.strictEqual(api.requestedMode({ metaKey: true }), 'copy');
assert.strictEqual(api.requestedMode({ altKey: true }), 'copy');

const stored = new Map();
const dataTransfer = {
  types: [],
  effectAllowed: '',
  dropEffect: '',
  setData(type, value) {
    stored.set(type, value);
    if (!this.types.includes(type)) this.types.push(type);
  },
  getData(type) { return stored.get(type) || ''; },
};
const start = api.beginDrag(
  { dataTransfer },
  [{ path: unicodePath, isDir: false }, { path: 'Folder', isDir: true }],
);
assert.strictEqual(start.accepted, true);
assert.strictEqual(dataTransfer.effectAllowed, 'copyMove');
assert.ok(stored.get(api.MIME).includes('100%.txt'));

const protectedTransfer = {
  types: [api.MIME],
  getData() { return ''; },
};
const hover = api.inspectDrag({ dataTransfer: protectedTransfer, ctrlKey: true }, 'Target');
assert.strictEqual(hover.kind, 'internal');
assert.strictEqual(hover.accepted, true);
assert.strictEqual(hover.mode, 'copy');
assert.strictEqual(JSON.stringify(hover.paths), JSON.stringify([unicodePath, 'Folder']));

const drop = api.readDrop({ dataTransfer, altKey: false }, 'Target');
assert.strictEqual(drop.kind, 'internal');
assert.strictEqual(drop.mode, 'move');
assert.strictEqual(JSON.stringify(drop.paths), JSON.stringify([unicodePath, 'Folder']));

api.endDrag();
const afterEnd = api.inspectDrag({ dataTransfer: protectedTransfer }, 'Target');
assert.strictEqual(afterEnd.accepted, true);
assert.strictEqual(JSON.stringify(afterEnd.paths), '[]');

const filesDrop = api.inspectDrag({ dataTransfer: { types: ['Files'] } }, 'Target');
assert.strictEqual(filesDrop.kind, 'files');
assert.strictEqual(filesDrop.accepted, true);
assert.strictEqual(filesDrop.mode, 'copy');
console.log('dragdrop-ok');
'''
        completed = subprocess.run(
            ["node", "-e", script],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn("dragdrop-ok", completed.stdout)


if __name__ == "__main__":
    unittest.main()