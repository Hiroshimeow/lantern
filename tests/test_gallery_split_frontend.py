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
            'id="splitPaneControls"',
            'id="splitPaneAButton"',
            'id="splitPaneBButton"',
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
        self.assertRegex(
            css,
            r"@media \(max-width: 900px\)[\s\S]*?\.split-pane-controls[\s\S]*?min-height:\s*44px",
        )
        self.assertRegex(
            css,
            r"body\[data-split-active=.?B.?\][\s\S]*?#paneAContainer[\s\S]*?display:\s*none",
        )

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
restored.close();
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
