from __future__ import annotations

import os
import shutil
import subprocess
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class GalleryQuickLookContracts(unittest.TestCase):
    def test_quick_look_is_modular_keyboard_and_touch_accessible(self) -> None:
        views = (ROOT / "lantern" / "views.py").read_text(encoding="utf-8")
        routes = (ROOT / "lantern" / "http" / "routes" / "files.py").read_text(encoding="utf-8")
        app = (ROOT / "static" / "gallery_app.js").read_text(encoding="utf-8")
        quicklook = (ROOT / "static" / "gallery_quicklook.js").read_text(encoding="utf-8")
        css = (ROOT / "static" / "gallery.css").read_text(encoding="utf-8")

        self.assertIn('asset_url("gallery_quicklook.js")', views)
        self.assertLess(
            views.index('src="{gallery_quicklook_js}"'),
            views.index('src="{gallery_app_js}"'),
        )
        for marker in (
            'id="quickLookModal"',
            'id="quickLookTitle"',
            'id="quickLookBody"',
            'id="quickLookCloseBtn"',
            'id="quickLookOpenBtn"',
            'aria-labelledby="quickLookTitle"',
        ):
            self.assertIn(marker, routes)
        self.assertNotIn(
            'id="previewBtn" class="btn small desktop-only',
            routes,
        )
        self.assertIn("window.LanternQuickLook", quicklook)
        self.assertIn("AbortController", quicklook)
        self.assertIn("Range: 'bytes=0-199999'", quicklook)
        self.assertIn("LanternMedia.openPreview", quicklook)
        self.assertIn("LanternQuickLook?.handleKeydown", app)
        self.assertIn("openQuickLook", app)
        self.assertNotIn("window.open(previewUrl(rel), '_blank')", app)
        self.assertIn(".quick-look-box", css)
        self.assertRegex(
            css,
            r"@media \(max-width: 768px\)[\s\S]*?\.quick-look-close[\s\S]*?min-height:\s*44px",
        )

    def test_quick_look_state_machine_in_node(self) -> None:
        node = shutil.which("node")
        if not node:
            self.skipTest("node not available")
        script = r'''
const fs = require('fs');
const vm = require('vm');
const ROOT = process.env.LANTERN_ROOT;
const source = fs.readFileSync(ROOT + '/static/gallery_quicklook.js', 'utf8');

class ClassList {
  constructor(...items) { this.values = new Set(items); }
  add(...items) { items.forEach(item => this.values.add(item)); }
  remove(...items) { items.forEach(item => this.values.delete(item)); }
  contains(item) { return this.values.has(item); }
  toggle(item, force) {
    const enabled = force === undefined ? !this.values.has(item) : Boolean(force);
    if (enabled) this.values.add(item); else this.values.delete(item);
    return enabled;
  }
}
class Element {
  constructor(tag = 'div', id = '') {
    this.tagName = String(tag).toUpperCase();
    this.id = id;
    this.classList = new ClassList();
    this.children = [];
    this.attributes = {};
    this.textContent = '';
    this.href = '';
    this.src = '';
    this.dataset = {};
    this.focusCount = 0;
  }
  setAttribute(name, value) { this.attributes[name] = String(value); }
  getAttribute(name) { return this.attributes[name] ?? null; }
  append(...children) { this.children.push(...children); }
  appendChild(child) { this.children.push(child); return child; }
  replaceChildren(...children) { this.children = [...children]; }
  addEventListener() {}
  focus() { this.focusCount += 1; document.activeElement = this; }
  querySelectorAll() { return []; }
}
const ids = ['quickLookModal','quickLookTitle','quickLookMeta','quickLookBody','quickLookCloseBtn','quickLookOpenBtn'];
const elements = Object.fromEntries(ids.map(id => [id, new Element('div', id)]));
elements.quickLookModal.classList.add('modal');
elements.quickLookCloseBtn.tagName = 'BUTTON';
elements.quickLookOpenBtn.tagName = 'A';
const trigger = new Element('button', 'trigger');
const document = {
  activeElement: trigger,
  body: new Element('body', 'body'),
  getElementById(id) { return elements[id] || null; },
  querySelector(selector) { return selector.startsWith('#') ? elements[selector.slice(1)] || null : null; },
  createElement(tag) { return new Element(tag); },
  addEventListener() {},
};
let mediaCalls = [];
let fetchCalls = [];
const window = {
  document,
  LanternMedia: {
    openPreview(kind, url, name, rel) { mediaCalls.push({ kind, url, name, rel }); },
    fileUrl(rel) { return '/file/' + encodeURIComponent(rel); },
    previewUrl(rel) { return '/api/plugin/preview?p=' + encodeURIComponent(rel); },
  },
  addEventListener() {},
  removeEventListener() {},
};
const fetch = async (url, options = {}) => {
  fetchCalls.push({ url: String(url), options });
  return {
    ok: true,
    status: 206,
    text: async () => 'hello unicode \u65e5\u672c',
    headers: { get(name) { return name.toLowerCase() === 'content-range' ? 'bytes 0-18/300000' : null; } },
  };
};
const sandbox = { window, document, console, fetch, AbortController, URL, setTimeout, clearTimeout };
sandbox.globalThis = window;
vm.createContext(sandbox);
vm.runInContext(source, sandbox, { filename: 'gallery_quicklook.js' });

(async () => {
  const api = window.LanternQuickLook;
  if (!api) throw new Error('LanternQuickLook missing');
  if (api.canOpen({ kind: 'folder', rel: 'Docs' })) throw new Error('folder must not quick look');
  if (!api.canOpen({ kind: 'text', rel: 'readme.txt' })) throw new Error('text must quick look');
  if (!api.canOpen({ kind: 'file', rel: 'custom.bin', canPreview: true })) throw new Error('plugin preview missing');

  const mediaOpened = await api.open({ kind: 'image', rel: 'photo.jpg', name: 'photo.jpg', url: '/photo.jpg' });
  if (!mediaOpened || mediaCalls.length !== 1 || mediaCalls[0].rel !== 'photo.jpg') throw new Error('media delegation failed');

  document.activeElement = trigger;
  const textOpened = await api.open({ kind: 'text', rel: 'notes/hello.txt', name: 'hello.txt' });
  if (!textOpened || !elements.quickLookModal.classList.contains('show')) throw new Error('text modal did not open');
  if (fetchCalls.length !== 1 || fetchCalls[0].options.headers.Range !== 'bytes=0-199999') throw new Error('bounded text fetch missing');
  if (elements.quickLookBody.children[0]?.tagName !== 'PRE') throw new Error('text preview not rendered');
  if (!elements.quickLookBody.children[0]?.textContent.includes('\u65e5\u672c')) throw new Error('unicode text lost');
  if (!elements.quickLookMeta.textContent.includes('200 KB')) throw new Error('truncation metadata missing');

  let prevented = false;
  const handled = api.handleKeydown({ key: ' ', preventDefault() { prevented = true; }, stopPropagation() {} });
  if (!handled || !prevented || api.isOpen()) throw new Error('Space did not close quick look');
  if (trigger.focusCount !== 1) throw new Error('focus was not restored');

  await api.open({ kind: 'pdf', rel: 'manual.pdf', name: 'manual.pdf' });
  if (elements.quickLookBody.children[0]?.tagName !== 'IFRAME') throw new Error('PDF iframe missing');
  if (!elements.quickLookBody.children[0]?.src.includes('manual.pdf')) throw new Error('PDF URL missing');
  api.close();

  await api.open({ kind: 'file', rel: 'report.docx', name: 'report.docx', canPreview: true });
  if (elements.quickLookBody.children[0]?.tagName !== 'IFRAME') throw new Error('plugin iframe missing');
  if (!elements.quickLookBody.children[0]?.src.includes('/api/plugin/preview')) throw new Error('plugin preview URL missing');
  api.close();

  console.log('GALLERY_QUICKLOOK_NODE_OK');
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
            f"Node Quick Look contract failed:\nSTDOUT: {result.stdout}\nSTDERR: {result.stderr}",
        )
        self.assertIn("GALLERY_QUICKLOOK_NODE_OK", result.stdout)


if __name__ == "__main__":
    unittest.main()
