from __future__ import annotations

import os
import shutil
import subprocess
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class GallerySplitPaneContracts(unittest.TestCase):
    def test_split_panes_are_modular_persistent_and_touch_accessible(self) -> None:
        views = (ROOT / "lantern" / "views.py").read_text(encoding="utf-8")
        routes = (ROOT / "lantern" / "http" / "routes" / "files.py").read_text(encoding="utf-8")
        app = (ROOT / "static" / "gallery_app.js").read_text(encoding="utf-8")
        split = (ROOT / "static" / "gallery_split.js").read_text(encoding="utf-8")
        css = (ROOT / "static" / "gallery.css").read_text(encoding="utf-8")

        self.assertIn('asset_url("gallery_split.js")', views)
        self.assertLess(
            views.index('src="{gallery_split_js}"'),
            views.index('src="{gallery_app_js}"'),
        )
        for marker in (
            'id="splitPaneBtn"',
            'split-only hidden',
            'id="splitPaneCopyBtn"',
            'id="splitPaneMoveBtn"',
            'id="splitPaneSwapBtn"',
            'id="splitPaneCloseBtn"',
            'id="splitPaneB"',
            'id="splitPaneGrid"',
            'data-act="openOtherPane"',
        ):
            self.assertIn(marker, routes)
        self.assertIn("window.LanternSplitPanes", split)
        self.assertIn("sessionStorage", split)
        self.assertIn("LanternOperations", split)
        self.assertIn("LanternDragDrop", split)
        self.assertIn("LanternSelection", split)
        self.assertIn("LanternSplitPanes?.initialize", app)
        self.assertIn("LanternSplitPanes?.openInOtherPane", app)
        self.assertIn("LanternSplitPanes?.syncPrimarySelection", app)
        self.assertIn("syncPrimarySelection", split)
        self.assertIn("runtime.scrollTop = grid.scrollTop", split)
        self.assertIn("runtime?.scrollTop", split)
        self.assertIn("body.split-panes-open", css)
        # Pane A/B row removed (Duong 2026-12-16): split ops are compact
        # toolbar icons; small screen keeps BOTH panels side by side.
        self.assertNotIn('id="splitPaneControls"', routes)
        self.assertNotIn('id="splitPaneAButton"', routes)
        self.assertIn('body.split-panes-open #browserArea{flex-direction:row!important}', css)
        # Panel width resize (Duong 2026-12-16): draggable divider,
        # persisted ratio, min-width clamp, double-click reset, separator.
        for marker in ("splitPaneDivider", "setRatio", "clampRatioForWidth",
                       "normalizeRatio", "'separator'", "dblclick",
                       "ArrowLeft", "ArrowRight", "--lantern-split-ratio"):
            self.assertIn(marker, split)
        for marker in (".split-pane-divider", "cursor:col-resize",
                       "--lantern-split-ratio", "body.split-resizing"):
            self.assertIn(marker, css)

    def test_split_pane_model_state_history_swap_and_reload_in_node(self) -> None:
        node = shutil.which("node")
        if not node:
            self.skipTest("node not available")
        script = r'''
const fs = require('fs');
const vm = require('vm');
const ROOT = process.env.LANTERN_ROOT;
const source = fs.readFileSync(ROOT + '/static/gallery_split.js', 'utf8');
const backing = new Map();
const sessionStorage = {
  getItem(key) { return backing.has(key) ? backing.get(key) : null; },
  setItem(key, value) { backing.set(String(key), String(value)); },
  removeItem(key) { backing.delete(String(key)); },
};
const window = { sessionStorage, addEventListener() {}, removeEventListener() {} };
const document = { getElementById() { return null; }, body: { classList: { add(){}, remove(){}, toggle(){} }, dataset: {} } };
window.document = document;
const sandbox = { window, document, sessionStorage, console, setTimeout, clearTimeout, AbortController };
sandbox.globalThis = window;
vm.createContext(sandbox);
vm.runInContext(source, sandbox, { filename: 'gallery_split.js' });
const Model = window.LanternSplitPanes.SplitPaneModel;
const first = new Model({ storage: sessionStorage, storageKey: 'split-test' });
if (first.snapshot().open) throw new Error('fresh split should be closed');
first.open('Docs', 'Root');
first.navigateSecondary('Docs/Specs');
first.navigateSecondary('Docs/Specs/API');
first.setSecondaryOptions({ sort: 'mtime-desc', view: 'details', query: 'unicode-日本', scrollTop: 145 });
first.setSecondarySelection(['Docs/Specs/API/a.txt', 'Docs/Specs/API/b.txt']);
if (first.snapshot().secondary.path !== 'Docs/Specs/API') throw new Error('secondary path missing');
if (first.snapshot().secondary.history.join('|') !== 'Docs|Docs/Specs|Docs/Specs/API') throw new Error('history missing');
if (first.backSecondary() !== 'Docs/Specs') throw new Error('back failed');
if (first.snapshot().secondary.selection.length !== 0 || first.snapshot().secondary.scrollTop !== 0) throw new Error('new history location was not clean');
if (first.forwardSecondary() !== 'Docs/Specs/API') throw new Error('forward failed');
first.setActivePane('B');
const plan = first.planSwap('Primary/Current');
if (plan.primaryTarget !== 'Docs/Specs/API' || plan.secondaryTarget !== 'Primary/Current') throw new Error('swap plan invalid');
first.commitSwap(plan);
if (first.snapshot().secondary.path !== 'Primary/Current') throw new Error('swap commit invalid');
first.persist();
const restored = new Model({ storage: sessionStorage, storageKey: 'split-test' });
const snapshot = restored.snapshot();
if (!snapshot.open || snapshot.activePane !== 'B') throw new Error('open/active state not restored');
if (snapshot.secondary.path !== 'Primary/Current') throw new Error('secondary path not restored');
if (snapshot.secondary.sort !== 'mtime-desc' || snapshot.secondary.view !== 'details') throw new Error('options not restored');
if (snapshot.secondary.query !== 'unicode-日本' || snapshot.secondary.scrollTop !== 145) throw new Error('query/scroll not restored');
if (snapshot.secondary.selection.join('|') !== 'Docs/Specs/API/a.txt|Docs/Specs/API/b.txt') throw new Error('selection not restored');
if (Math.abs(restored.snapshot().ratio - 0.5) > 1e-9) throw new Error('default ratio not 0.5');
restored.setRatio(0.68, 1280);
if (Math.abs(restored.snapshot().ratio - 0.68) > 1e-9) throw new Error('setRatio failed');
if (restored.setRatio(0.99, 1280) > 1 - 260 / 1280 + 1e-9) throw new Error('min clamp B failed');
if (restored.setRatio(0.01, 1280) < 260 / 1280 - 1e-9) throw new Error('min clamp A failed');
if (restored.setRatio(0.99, 390) > 0.7 + 1e-9) throw new Error('small-screen clamp failed');
restored.setRatio(0.63, 1280);
restored.close();
if (Math.abs(restored.snapshot().ratio - 0.63) > 1e-9) throw new Error('close must keep ratio');
const reopened = new Model({ storage: sessionStorage, storageKey: 'split-test' });
if (Math.abs(reopened.snapshot().ratio - 0.63) > 1e-9) throw new Error('ratio not restored on reload');
if (reopened.setRatio('junk') !== 0.5) throw new Error('invalid ratio must reset to 0.5');
if (restored.snapshot().open) throw new Error('close failed');
console.log('gallery split model ok');
'''
        proc = subprocess.run(
            [node, "-e", script],
            cwd=ROOT,
            env={**os.environ, "LANTERN_ROOT": str(ROOT)},
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)
        self.assertIn("gallery split model ok", proc.stdout)


if __name__ == "__main__":
    unittest.main()
