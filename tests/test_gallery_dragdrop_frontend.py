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

class GalleryDragDropPaneTransferContracts(unittest.TestCase):
    def test_pane_folder_tab_touch_conflict_and_undo_contracts(self) -> None:
        dragdrop = (ROOT / "static" / "gallery_dragdrop.js").read_text(encoding="utf-8")
        # Pane B folder cards and explorer tabs are claimed in capture phase
        # before the pane-grid handler can retarget the drop.
        self.assertIn(".split-item[data-isdir=\"1\"][data-rel]", dragdrop)
        self.assertIn("target.closest('.explorer-tab')", dragdrop)
        self.assertIn("document.addEventListener('dragover'", dragdrop)
        self.assertIn("document.addEventListener('drop'", dragdrop)
        # Conflict decisions stay with the operations panel.
        self.assertIn("'ask'", dragdrop)
        # Undo toast + cache purge + touch long-press fallback.
        self.assertIn("lantern:operation-completed", dragdrop)
        self.assertIn("buildUndoPlan", dragdrop)
        self.assertIn("purgeListingCaches", dragdrop)
        self.assertIn("installTouchDrag", dragdrop)
        self.assertIn("'touch', 'pen'", dragdrop)

    def test_undo_plan_and_destination_resolution_in_node(self) -> None:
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

// Move undo groups by original parent, skips skipped sources, and uses the
// actual (possibly conflict-renamed) result targets.
let plan = api.buildUndoPlan({
  command: {
    kind: 'move',
    sources: ['A/one.txt', 'B/two.txt', 'A/three.txt', 'C/skip.txt'],
    destination: 'Target',
  },
  result: {
    moved: ['Target/one.txt', 'Target/two (1).txt', 'Target/three.txt'],
    skipped: ['C/skip.txt'],
  },
});
assert.strictEqual(plan.count, 3);
assert.strictEqual(
  JSON.stringify(plan.actions),
  JSON.stringify([
    { kind: 'move', paths: ['Target/one.txt', 'Target/three.txt'], destination: 'A' },
    { kind: 'move', paths: ['Target/two (1).txt'], destination: 'B' },
  ]),
);

// Copy undo deletes exactly the copied result targets.
plan = api.buildUndoPlan({
  command: { kind: 'copy', sources: ['A/one.txt'], destination: 'Target' },
  result: { copied: ['Target/one (1).txt'], skipped: [] },
});
assert.strictEqual(
  JSON.stringify(plan.actions),
  JSON.stringify([{ kind: 'delete', paths: ['Target/one (1).txt'], destination: '' }]),
);
assert.strictEqual(api.buildUndoPlan({ command: { kind: 'move', sources: [] }, result: {} }).count, 0);

// Destination resolution: pane B folder card, then explorer tab title path.
function fakeElement(map) {
  return {
    dataset: map.dataset || {},
    title: map.title || '',
    closest(selector) { return map.closest?.[selector] || null; },
    querySelector(selector) { return map.query?.[selector] || null; },
  };
}
const splitFolder = fakeElement({ dataset: { rel: 'Docs/Sub', isdir: '1' } });
let target = fakeElement({ closest: { '.split-item[data-isdir="1"][data-rel]': splitFolder } });
let destination = api.destinationForElement(target);
assert.strictEqual(destination.path, 'Docs/Sub');
assert.strictEqual(destination.kind, 'folder');

const tabMain = fakeElement({ title: '/Projects/Alpha' });
const tab = fakeElement({ query: { '.explorer-tab-main': tabMain } });
target = fakeElement({ closest: { '.explorer-tab': tab } });
destination = api.destinationForElement(target);
assert.strictEqual(destination.path, 'Projects/Alpha');
assert.strictEqual(destination.kind, 'tab');
console.log('dragdrop-pane-ok');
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
        self.assertIn("dragdrop-pane-ok", completed.stdout)
