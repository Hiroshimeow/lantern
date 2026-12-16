from __future__ import annotations

import os
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class GalleryFavoritesContracts(unittest.TestCase):
    def test_favorites_are_versioned_logical_path_persistent_and_touch_accessible(self) -> None:
        views = (ROOT / "lantern" / "views.py").read_text(encoding="utf-8")
        routes = (ROOT / "lantern" / "http" / "routes" / "files.py").read_text(encoding="utf-8")
        app = (ROOT / "static" / "gallery_app.js").read_text(encoding="utf-8")
        favorites = (ROOT / "static" / "gallery_favorites.js").read_text(encoding="utf-8")
        css = (ROOT / "static" / "gallery.css").read_text(encoding="utf-8")

        self.assertIn('asset_url("gallery_favorites.js")', views)
        self.assertLess(
            views.index('src="{gallery_favorites_js}"'),
            views.index('src="{gallery_app_js}"'),
        )
        for marker in (
            'id="favoritesBtn"',
            'id="favoritesBadge"',
            'id="favoritesBackdrop"',
            'id="favoritesPanel"',
            'id="favoritesList"',
            'id="favoritesStatus"',
            'data-act="favorite"',
        ):
            self.assertIn(marker, routes)
        self.assertIn("window.LanternFavorites", favorites)
        self.assertIn("FavoritesStore", favorites)
        self.assertIn("localStorage", favorites)
        self.assertIn("/api/properties?p=", favorites)
        self.assertIn("LanternFavorites?.initialize", app)
        self.assertIn("LanternFavorites?.updatePath", app)
        self.assertIn("LanternFavorites?.markMissing", app)
        self.assertIn(".favorites-panel", css)
        self.assertRegex(
            css,
            r"@media \(max-width: 900px\)[\s\S]*?\.favorites-panel[\s\S]*?width:\s*100vw",
        )
        self.assertRegex(
            css,
            r"@media \(max-width: 900px\)[\s\S]*?\.favorite-row button[\s\S]*?min-height:\s*44px",
        )

    def test_favorites_store_unicode_move_stale_and_reload_in_node(self) -> None:
        node = shutil.which("node")
        if not node:
            self.skipTest("node not available")
        script = r'''
const fs = require('fs');
const vm = require('vm');
const ROOT = process.env.LANTERN_ROOT;
const source = fs.readFileSync(ROOT + '/static/gallery_favorites.js', 'utf8');
const backing = new Map();
const localStorage = {
  getItem(key) { return backing.has(key) ? backing.get(key) : null; },
  setItem(key, value) { backing.set(String(key), String(value)); },
  removeItem(key) { backing.delete(String(key)); },
};
const window = { localStorage, addEventListener() {}, removeEventListener() {} };
const document = { getElementById() { return null; }, addEventListener() {}, body: { classList: { add(){}, remove(){}, toggle(){} } } };
window.document = document;
const sandbox = { window, document, localStorage, console, setTimeout, clearTimeout, AbortController, URLSearchParams };
sandbox.globalThis = window;
vm.createContext(sandbox);
vm.runInContext(source, sandbox, { filename: 'gallery_favorites.js' });
const Store = window.LanternFavorites.FavoritesStore;
const store = new Store({ storage: localStorage, storageKey: 'favorites-test', now: () => 1234 });
const unicode = 'Docs/Đặc biệt #1 & 100%/日本.txt';
store.add(unicode, { kind: 'file', label: '日本.txt' });
store.add('Folder', { kind: 'folder' });
store.add('Folder/child.txt', { kind: 'file' });
store.add(unicode, { kind: 'file' });
if (store.list().length !== 3) throw new Error('dedupe failed');
if (!store.has(unicode)) throw new Error('unicode path missing');
store.mark(unicode, 'missing', { error: 'not found' });
if (store.get(unicode).status !== 'missing') throw new Error('missing state not retained');
store.updatePath('Folder', 'Renamed # & 日本');
if (!store.has('Renamed # & 日本') || !store.has('Renamed # & 日本/child.txt')) throw new Error('folder descendants did not move');
if (store.has('Folder') || store.has('Folder/child.txt')) throw new Error('old folder paths retained');
const toggledOff = store.toggle(unicode);
if (toggledOff !== false || store.has(unicode)) throw new Error('toggle remove failed');
const toggledOn = store.toggle(unicode, { kind: 'file' });
if (toggledOn !== true || !store.has(unicode)) throw new Error('toggle add failed');
const restored = new Store({ storage: localStorage, storageKey: 'favorites-test', now: () => 2000 });
if (!restored.has(unicode) || !restored.has('Renamed # & 日本/child.txt')) throw new Error('reload restore failed');
const raw = backing.get('favorites-test');
if (!raw.includes('"version":1') || raw.includes('%23')) throw new Error('storage is not versioned logical-path JSON');
restored.markMissing(['Renamed # & 日本']);
if (restored.get('Renamed # & 日本').status !== 'missing') throw new Error('explicit missing state failed');
if (restored.get('Renamed # & 日本/child.txt').status !== 'missing') throw new Error('descendant missing state failed');
console.log('gallery favorites store ok');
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
        self.assertIn("gallery favorites store ok", proc.stdout)


    def test_corrupt_future_storage_is_preserved_and_paths_confined(self) -> None:
        node = shutil.which("node")
        if not node:
            self.skipTest("node not available")
        script = r'''
const fs = require('fs'), vm = require('vm');
const src = fs.readFileSync('static/gallery_favorites.js', 'utf8');
const backing = new Map([['future', '{"version":7,"items":[{"path":"keep"}]}'], ['broken', '{bad']]);
const storage = {
  getItem: k => backing.has(k) ? backing.get(k) : null,
  setItem: (k,v) => backing.set(k,v)
};
const window = {localStorage: storage};
vm.runInNewContext(src, {window, document:{getElementById:()=>null}, console, AbortController, URLSearchParams});
const Store = window.LanternFavorites.FavoritesStore;
for (const key of ['future','broken']) {
  const original = backing.get(key);
  const store = new Store({storage,storageKey:key});
  if (!store.warning) throw Error('corruption warning absent');
  store.add('safe.txt');
  if (backing.get(key) !== original) throw Error('unknown data overwritten');
}
const a = new Store({storage,storageKey:'rootA'});
const b = new Store({storage,storageKey:'rootB'});
for (const path of ['../escape', '/absolute', 'C:\\\\Windows', '//server/share', 'a/../b']) {
  if (a.add(path)) throw Error('unsafe path accepted: ' + path);
}
a.add('folder', {kind:'folder'});
a.add('folder/nested.txt');
a.add('occupied.txt');
if (a.updatePath('folder', 'occupied.txt')) throw Error('collision accepted');
if (!a.has('folder/nested.txt')) throw Error('collision lost child');
if (b.has('folder')) throw Error('storage roots leaked');
console.log('favorites safety ok');
'''
        proc = subprocess.run([node, "-e", script], cwd=ROOT, capture_output=True, text=True, timeout=20)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("favorites safety ok", proc.stdout)

if __name__ == "__main__":
    unittest.main()