from __future__ import annotations

import os
import shutil
import subprocess
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class GalleryExplorerTabsContracts(unittest.TestCase):
    def test_tabs_are_modular_touch_safe_and_loaded_before_gallery_app(self) -> None:
        views = (ROOT / "lantern" / "views.py").read_text(encoding="utf-8")
        routes = (ROOT / "lantern" / "http" / "routes" / "files.py").read_text(encoding="utf-8")
        app = (ROOT / "static" / "gallery_app.js").read_text(encoding="utf-8")
        identity = (ROOT / "static" / "markdown_draft_diff.js").read_text(encoding="utf-8")
        self.assertIn("window.crypto?.getRandomValues", identity)
        for client in ("chatbot.js", "markdown_visual_shell.js"):
            js = (ROOT / "static" / client).read_text(encoding="utf-8")
            self.assertIn("LanternPaneIdentity.forSession(", js)
            self.assertNotIn("crypto.randomUUID()", js)
        tabs = (ROOT / "static" / "gallery_tabs.js").read_text(encoding="utf-8")
        css = (ROOT / "static" / "gallery.css").read_text(encoding="utf-8")

        self.assertIn('asset_url("gallery_tabs.js")', views)
        self.assertIn('asset_url("markdown_draft_diff.js")', views)
        self.assertLess(views.index('src="{markdown_draft_diff_js}"'),
                        views.index('src="{gallery_tabs_js}"'))
        self.assertLess(
            views.index('src="{gallery_tabs_js}"'),
            views.index('src="{gallery_app_js}"'),
        )
        for marker in (
            'id="explorerTabsBar"',
            'id="explorerTabsList"',
            'id="explorerTabSelect"',
            'id="explorerTabNewBtn"',
            'role="tablist"',
        ):
            self.assertIn(marker, routes)
        self.assertIn("window.LanternExplorerTabs", tabs)
        self.assertIn("sessionStorage", tabs)
        self.assertIn("STORAGE_VERSION", tabs)
        self.assertNotIn("fetch(", tabs)
        self.assertNotIn("/api/", tabs)
        self.assertNotIn("workspace", tabs.lower())
        self.assertIn("LanternExplorerTabs?.initialize", app)
        self.assertIn("LanternExplorerTabs?.syncActive", app)
        self.assertIn("LanternExplorerTabs?.openPath", app)
        self.assertNotIn("activeButton?.scrollIntoView", tabs)
        self.assertIn("list.scrollLeft", tabs)
        self.assertIn(".explorer-tabs-bar", css)
        self.assertRegex(
            css,
            r"@media \(max-width: 900px\)[\s\S]*?\.explorer-tab-select[\s\S]*?min-height:\s*44px",
        )
        self.assertRegex(
            css,
            r"@media \(max-width: 900px\)[\s\S]*?\.explorer-tab-action[\s\S]*?min-width:\s*44px",
        )

    def test_tab_model_state_machine_and_reload_restore_in_node(self) -> None:
        node = shutil.which("node")
        if not node:
            self.skipTest("node not available")
        script = r'''
const fs = require('fs');
const vm = require('vm');
const ROOT = process.env.LANTERN_ROOT;
const source = ['markdown_draft_diff.js','gallery_tabs.js'].map(f => fs.readFileSync(ROOT + '/static/' + f,'utf8')).join('\n');
const backing = new Map();

function makeContext(currentRef, restores, failPaths = new Set()) {
  const listeners = {};
  const sessionStorage = {
    get length() { return backing.size; },
    key(index) { return [...backing.keys()][index] ?? null; },
    getItem(key) { return backing.has(key) ? backing.get(key) : null; },
    setItem(key, value) { backing.set(String(key), String(value)); },
    removeItem(key) { backing.delete(String(key)); },
    clear() { backing.clear(); },
  };
  const document = {
    getElementById() { return null; },
    addEventListener(name, fn) { (listeners[name] ||= []).push(fn); },
    activeElement: null,
  };
  const window = {
    document,
    sessionStorage,
    addEventListener(name, fn) { (listeners[name] ||= []).push(fn); },
    removeEventListener() {},
    setTimeout,
    clearTimeout,
    crypto: { randomUUID: () => '00000000-0000-4000-8000-' + Math.random().toString(16).slice(2).padEnd(12, '0').slice(0,12) },
  };
  const sandbox = {
    window,
    document,
    sessionStorage,
    console,
    setTimeout,
    clearTimeout,
    crypto: window.crypto,
  };
  sandbox.globalThis = window;
  vm.createContext(sandbox);
  vm.runInContext(source, sandbox, { filename: 'gallery_tabs.js' });
  const originalCrypto = window.crypto;
  window.crypto = {getRandomValues: a => require('crypto').randomFillSync(a)};
  const pane = window.LanternPaneIdentity.forSession('test-http-lan-pane');
  if (!window.LanternPaneIdentity.UUID_V4.test(pane) ||
      pane !== window.LanternPaneIdentity.forSession('test-http-lan-pane') ||
      pane === window.LanternPaneIdentity.forSession('test-other-pane'))
    throw Error('HTTP LAN pane identity must be stable per key and distinct across keys');
  window.crypto = originalCrypto;
  const adapter = {
    captureState() { return JSON.parse(JSON.stringify(currentRef.value)); },
    async restoreState(snapshot, meta) {
      restores.push({ snapshot: JSON.parse(JSON.stringify(snapshot)), meta: { ...meta } });
      currentRef.value = JSON.parse(JSON.stringify(snapshot));
      return !failPaths.has(snapshot.path);
    },
    titleForPath(path) { return path ? path.split('/').pop() : 'Root'; },
  };
  return { sandbox, api: window.LanternExplorerTabs, adapter };
}

(async () => {
  const rootState = {
    path: '', title: 'Root', navHistory: ['', 'Alpha'], navIndex: 0,
    sort: 'name-asc', view: 'grid', query: '', recursiveDepth: '0',
    foldersFirst: true, showHidden: false,
    scrollY: 17, gridScrollTop: 3,
  };
  const current1 = { value: JSON.parse(JSON.stringify(rootState)) };
  const restores1 = [];
  const failPaths = new Set();
  const first = makeContext(current1, restores1, failPaths);
  const initial = await first.api.initialize(first.adapter, { maxTabs: 5 });
  if (initial.restored) throw new Error('fresh initialization should not report restored');
  if (first.api.snapshot().tabs.length !== 1) throw new Error('fresh tab missing');

  current1.value = {
    ...current1.value,
    path: 'Alpha', title: 'Alpha', navHistory: ['', 'Alpha'], navIndex: 1,
    sort: 'mtime-desc', view: 'details', query: 'needle', recursiveDepth: 'all',
    showHidden: true, scrollY: 220, gridScrollTop: 44,
  };
  first.api.syncActive();
  const alphaId = first.api.activeTab().id;

  const docs = await first.api.openPath('Docs', { activate: true });
  if (docs.path !== 'Docs' || first.api.snapshot().tabs.length !== 2) throw new Error('new path tab missing');
  current1.value = {
    ...current1.value,
    path: 'Docs/Specs', title: 'Specs', navHistory: ['Docs', 'Docs/Specs'], navIndex: 1,
    sort: 'size-desc', view: 'list', query: 'unicode-日本', recursiveDepth: '2',
    foldersFirst: false, showHidden: false,
    scrollY: 901, gridScrollTop: 123,
  };
  first.api.syncActive();
  const docsId = first.api.activeTab().id;

  await first.api.switchTab(alphaId);
  const alpha = first.api.activeTab();
  if (alpha.path !== 'Alpha' || alpha.sort !== 'mtime-desc' || alpha.view !== 'details') throw new Error('alpha state lost');
  if (alpha.query !== 'needle' || alpha.scrollY !== 220 || !alpha.showHidden) throw new Error('alpha search/scroll state lost');
  await first.api.switchTab(docsId);
  const specs = first.api.activeTab();
  if (specs.path !== 'Docs/Specs' || specs.query !== 'unicode-日本') throw new Error('docs state lost');
  if (specs.navHistory.join('|') !== 'Docs|Docs/Specs' || specs.navIndex !== 1) throw new Error('docs history lost');
  if (specs.scrollY !== 901 || specs.gridScrollTop !== 123) throw new Error('docs scroll lost');

  const duplicate = await first.api.duplicateActive();
  if (duplicate.id === docsId || duplicate.path !== 'Docs/Specs') throw new Error('duplicate state invalid');
  if (first.api.snapshot().tabs.length !== 3) throw new Error('duplicate count invalid');
  const closed = await first.api.closeTab(duplicate.id);
  if (!closed || first.api.snapshot().tabs.length !== 2) throw new Error('close failed');

  // Failed navigation must not commit a new active tab or delete the current
  // tab. The adapter intentionally applies the target snapshot before failing
  // to reproduce a partial UI restore.
  failPaths.add('Broken');
  const beforeFailure = first.api.activeTab();
  const failedOpen = await first.api.openPath('Broken', { activate: true });
  if (failedOpen !== null) throw new Error('failed open unexpectedly committed');
  if (first.api.activeTab().id !== beforeFailure.id || current1.value.path !== beforeFailure.path) {
    throw new Error('failed open did not roll back active tab state');
  }
  if (first.api.snapshot().tabs.length !== 2) throw new Error('failed open leaked a tab');

  const brokenBackground = await first.api.openPath('Broken', { activate: false });
  if (!brokenBackground || first.api.snapshot().tabs.length !== 3) throw new Error('background tab creation failed');
  const failedSwitch = await first.api.switchTab(brokenBackground.id);
  if (failedSwitch !== null || first.api.activeTab().id !== beforeFailure.id) {
    throw new Error('failed switch changed active identity');
  }
  if (current1.value.path !== beforeFailure.path) throw new Error('failed switch did not restore visible state');

  const failedClose = await first.api.closeTab(beforeFailure.id);
  if (failedClose !== false || first.api.activeTab().id !== beforeFailure.id) {
    throw new Error('failed close removed the active tab');
  }
  if (first.api.snapshot().tabs.length !== 3) throw new Error('failed close changed tab count');
  if (!(await first.api.closeTab(brokenBackground.id)) || first.api.snapshot().tabs.length !== 2) {
    throw new Error('inactive failed tab cleanup failed');
  }

  // Re-evaluate the module in a fresh VM while preserving sessionStorage.
  const reloadCurrent = { value: { ...rootState, path: 'server-path', title: 'server-path' } };
  const reloadRestores = [];
  const second = makeContext(reloadCurrent, reloadRestores);
  const reloaded = await second.api.initialize(second.adapter, { maxTabs: 5 });
  if (!reloaded.restored) throw new Error('reload did not restore persisted tabs');
  if (second.api.snapshot().tabs.length !== 2) throw new Error('reload tab count lost');
  if (second.api.activeTab().path !== 'Docs/Specs') throw new Error('reload active path lost');
  if (reloadRestores.length !== 1 || !reloadRestores[0].meta.initial) throw new Error('reload adapter restore missing');
  if (reloadRestores[0].snapshot.query !== 'unicode-日本') throw new Error('reload unicode query lost');

  // Corrupt persistence must fall back to a safe single current tab.
  backing.set(second.api.storageKey, '{broken-json');
  const fallbackCurrent = { value: { ...rootState, path: 'Fallback', title: 'Fallback' } };
  const third = makeContext(fallbackCurrent, []);
  const fallback = await third.api.initialize(third.adapter, { maxTabs: 5 });
  if (fallback.restored) throw new Error('corrupt store should not report restored');
  if (third.api.snapshot().tabs.length !== 1 || third.api.activeTab().path !== 'Fallback') {
    throw new Error('corrupt store fallback invalid');
  }

  console.log('GALLERY_TABS_NODE_OK');
})().catch(error => { console.error(error); process.exit(1); });
'''
        result = subprocess.run(
            [node, "-e", script],
            cwd=ROOT,
            env={**os.environ, "LANTERN_ROOT": str(ROOT)},
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(
            result.returncode,
            0,
            f"Node explorer-tab contract failed:\nSTDOUT: {result.stdout}\nSTDERR: {result.stderr}",
        )
        self.assertIn("GALLERY_TABS_NODE_OK", result.stdout)


if __name__ == "__main__":
    unittest.main()
