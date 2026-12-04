from __future__ import annotations

import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class GallerySelectionContracts(unittest.TestCase):
    def test_selection_module_is_loaded_before_gallery_app_and_touch_targets_are_accessible(self) -> None:
        views = (ROOT / "lantern" / "views.py").read_text(encoding="utf-8")
        routes = (ROOT / "lantern" / "http" / "routes" / "files.py").read_text(encoding="utf-8")
        app = (ROOT / "static" / "gallery_app.js").read_text(encoding="utf-8")
        css = (ROOT / "static" / "gallery.css").read_text(encoding="utf-8")

        self.assertIn('asset_url("gallery_selection.js")', views)
        self.assertLess(
            views.index('src="{gallery_selection_js}"'),
            views.index('src="{gallery_app_js}"'),
        )
        self.assertIn('id="grid" class="dropzone grid" role="listbox"', routes)
        self.assertIn('aria-multiselectable="true"', routes)
        self.assertIn("window.LanternSelection.createModel", app)
        self.assertIn("createLongPressController", app)
        self.assertIn("e.key === 'ContextMenu'", app)
        self.assertIn("e.shiftKey && e.key === 'F10'", app)
        self.assertRegex(css, r"@media \(max-width: 900px\)[\s\S]*?\.check\s*\{[\s\S]*?width:\s*44px;[\s\S]*?height:\s*44px;")
        self.assertRegex(css, r"\.ctx-menu button\s*\{[^}]*min-height:\s*44px;")

    def test_selection_model_and_long_press_state_machine_in_node(self) -> None:
        script = r'''
const fs = require('fs');
const vm = require('vm');
const assert = require('assert');
const sandbox = {
  window: {},
  setTimeout,
  clearTimeout,
  Date,
  console,
};
sandbox.window.window = sandbox.window;
vm.createContext(sandbox);
vm.runInContext(
  fs.readFileSync('static/gallery_selection.js', 'utf8'),
  sandbox,
  { filename: 'static/gallery_selection.js' },
);

const api = sandbox.window.LanternSelection;
assert.ok(api);
const model = api.createModel();
const ordered = ['alpha', 'beta', 'charlie', 'delta', 'echo'];
const initial = api.createModel();
initial.moveCursor(ordered, 'ArrowRight', { columns: 2 });
assert.deepStrictEqual(Array.from(initial.selected), ['alpha']);
assert.strictEqual(initial.cursor, 'alpha');

model.toggle('alpha', { orderedPaths: ordered });
assert.deepStrictEqual(Array.from(model.selected), ['alpha']);
assert.strictEqual(model.anchor, 'alpha');
assert.strictEqual(model.cursor, 'alpha');
assert.strictEqual(model.active, 'alpha');

model.toggle('charlie', { orderedPaths: ordered, extendRange: true });
assert.deepStrictEqual(Array.from(model.selected), ['alpha', 'beta', 'charlie']);
assert.strictEqual(model.anchor, 'alpha');
assert.strictEqual(model.cursor, 'charlie');

model.moveCursor(ordered, 'ArrowRight', { columns: 2 });
assert.deepStrictEqual(Array.from(model.selected), ['delta']);
assert.strictEqual(model.cursor, 'delta');

model.moveCursor(ordered, 'ArrowLeft', { columns: 2, extendRange: true });
assert.deepStrictEqual(Array.from(model.selected), ['charlie', 'delta']);
assert.strictEqual(model.anchor, 'delta');
assert.strictEqual(model.cursor, 'charlie');

model.moveCursor(ordered, 'End', { moveOnly: true });
assert.deepStrictEqual(Array.from(model.selected), ['charlie', 'delta']);
assert.strictEqual(model.cursor, 'echo');
assert.strictEqual(model.active, 'echo');

model.selectVisible(['alpha', 'echo']);
assert.deepStrictEqual(Array.from(model.selected), ['alpha', 'echo']);
model.reconcile(['echo', 'zulu']);
assert.deepStrictEqual(Array.from(model.selected), ['echo']);
assert.strictEqual(model.anchor, 'echo');
assert.strictEqual(model.cursor, 'echo');
model.clear();
assert.strictEqual(model.size, 0);
assert.strictEqual(model.anchor, '');

(async () => {
  const fired = [];
  const states = [];
  const longPress = api.createLongPressController({
    holdMs: 15,
    moveTolerance: 8,
    onLongPress: (item, point) => fired.push([item, point.clientX, point.clientY]),
    onStateChange: (item, active) => states.push([item, active]),
  });
  assert.strictEqual(longPress.pointerDown({ pointerType: 'mouse', button: 0 }, 'ignored'), false);
  assert.strictEqual(longPress.pointerDown({ pointerType: 'touch', pointerId: 7, button: 0, clientX: 10, clientY: 20 }, 'alpha'), true);
  longPress.pointerMove({ pointerId: 7, clientX: 14, clientY: 23 });
  await new Promise(resolve => setTimeout(resolve, 25));
  assert.deepStrictEqual(fired, [['alpha', 10, 20]]);
  assert.strictEqual(longPress.consumeSuppressedClick('alpha'), true);
  assert.strictEqual(longPress.consumeSuppressedClick('alpha'), false);
  longPress.pointerEnd({ pointerId: 7 });

  longPress.pointerDown({ pointerType: 'touch', pointerId: 9, button: 0, clientX: 2, clientY: 3 }, 'alpha');
  await new Promise(resolve => setTimeout(resolve, 25));
  assert.strictEqual(longPress.consumeSuppressedClick('different-item'), false);

  longPress.pointerDown({ pointerType: 'pen', pointerId: 8, button: 0, clientX: 0, clientY: 0 }, 'beta');
  longPress.pointerMove({ pointerId: 8, clientX: 20, clientY: 0 });
  await new Promise(resolve => setTimeout(resolve, 25));
  assert.strictEqual(fired.length, 2);
  assert.deepStrictEqual(fired[1], ['alpha', 2, 3]);
  assert.ok(states.some(entry => entry[0] === 'beta' && entry[1] === false));
  console.log('selection-model-ok');
})().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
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
        self.assertIn("selection-model-ok", completed.stdout)


if __name__ == "__main__":
    unittest.main()
