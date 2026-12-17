from __future__ import annotations

import os
import shutil
import subprocess
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class GalleryOperationCenterContracts(unittest.TestCase):
    def test_touch_safe_operation_center_is_loaded_and_wired(self) -> None:
        views = (ROOT / "lantern" / "views.py").read_text(encoding="utf-8")
        routes = (ROOT / "lantern" / "http" / "routes" / "files.py").read_text(encoding="utf-8")
        app = (ROOT / "static" / "gallery_app.js").read_text(encoding="utf-8")
        operations = (ROOT / "static" / "gallery_operations.js").read_text(encoding="utf-8")
        css = (ROOT / "static" / "gallery.css").read_text(encoding="utf-8")

        self.assertIn('asset_url("gallery_operations.js")', views)
        self.assertLess(
            views.index('src="{gallery_operations_js}"'),
            views.index('src="{gallery_app_js}"'),
        )
        for marker in (
            'id="operationsBtn"',
            'id="operationsPanel"',
            'id="operationsList"',
            'id="operationsStatus"',
            'aria-controls="operationsPanel"',
        ):
            self.assertIn(marker, routes)
        self.assertIn("window.LanternOperations", operations)
        self.assertIn("/api/operations/copy", operations)
        self.assertIn("/api/operations/move", operations)
        self.assertIn("/api/operations/resolve", operations)
        self.assertIn("AbortController", operations)
        self.assertIn("requestSequence", operations)
        self.assertIn("stale", operations)
        self.assertIn("LanternOperations.submit", app)
        self.assertNotIn("await api('/api/copy'", app)
        self.assertNotIn("await api('/api/move'", app)
        self.assertIn(".operations-panel", css)
        self.assertIn(".operation-actions .btn", css)
        self.assertRegex(
            css,
            r"@media \(max-width: 900px\)[\s\S]*?\.operations-panel[\s\S]*?width:\s*100vw",
        )
        self.assertRegex(
            css,
            r"@media \(max-width: 900px\)[\s\S]*?\.operation-actions \.btn[\s\S]*?min-height:\s*44px",
        )

    def test_operation_module_state_machine_in_node(self) -> None:
        node = shutil.which("node")
        if not node:
            self.skipTest("node not available")
        script = r'''
const fs = require('fs');
const vm = require('vm');
const ROOT = process.env.LANTERN_ROOT;

class ClassList {
  constructor(...initial) { this.values = new Set(initial); }
  add(...items) { items.forEach(item => this.values.add(item)); }
  remove(...items) { items.forEach(item => this.values.delete(item)); }
  contains(item) { return this.values.has(item); }
  toggle(item, force) {
    const on = force === undefined ? !this.values.has(item) : Boolean(force);
    if (on) this.values.add(item); else this.values.delete(item);
    return on;
  }
}
class El {
  constructor(id = '') {
    this.id = id;
    this.classList = new ClassList('hidden');
    this.attributes = {};
    this.innerHTML = '';
    this.textContent = '';
    this.listeners = {};
    this.dataset = {};
  }
  setAttribute(name, value) { this.attributes[name] = String(value); }
  getAttribute(name) { return this.attributes[name] ?? null; }
  addEventListener(name, fn) { (this.listeners[name] ||= []).push(fn); }
  focus() {}
  closest() { return null; }
}
const ids = ['operationsBtn','operationsBadge','operationsBackdrop','operationsPanel','operationsCloseBtn','operationsRefreshBtn','operationsStatus','operationsList','operationsEmpty'];
const elements = Object.fromEntries(ids.map(id => [id, new El(id)]));
elements.operationsPanel.classList.add('operations-panel');
elements.operationsList.classList.remove('hidden');
const listeners = {};
const timers = [];
const windowObj = {
  innerWidth: 390,
  addEventListener(name, fn) { (listeners[name] ||= []).push(fn); },
  removeEventListener() {},
  setTimeout(fn, _delay) { timers.push(fn); return timers.length; },
  clearTimeout() {},
  AbortController,
  CustomEvent: class { constructor(type, options) { this.type = type; this.detail = options?.detail; } },
  dispatchEvent() {},
};
const documentObj = {
  hidden: false,
  body: new El('body'),
  getElementById(id) { return elements[id] || null; },
  querySelector(selector) { return selector.startsWith('#') ? elements[selector.slice(1)] || null : null; },
  addEventListener(name, fn) { (listeners[name] ||= []).push(fn); },
};
windowObj.document = documentObj;

let calls = [];
let listResponse = { operations: [] };
let failNext = false;
windowObj.fetch = async (url, options = {}) => {
  calls.push({ url: String(url), method: options.method || 'GET', body: options.body || '' });
  if (failNext) { failNext = false; throw new Error('offline'); }
  if (String(url).endsWith('/api/operations/copy')) {
    return { ok: true, status: 202, json: async () => ({ operation: {
      id: 'op-copy', state: 'queued', sequence: 2,
      command: { kind: 'copy', sources: ['a.txt'], destination: 'dest', conflict: 'ask', options: {} },
      progress: { itemsTotal: 1, itemsDone: 0, bytesTotal: 10, bytesDone: 0, currentItem: '' },
      result: {}, conflict: {}, error: '', retryCount: 0, createdAt: 1, updatedAt: 1,
    } }) };
  }
  if (String(url).endsWith('/api/operations/resolve')) {
    return { ok: true, status: 200, json: async () => ({ operation: {
      ...listResponse.operations[0], state: 'queued', conflict: {}, updatedAt: 4,
    } }) };
  }
  if (String(url).includes('/api/operations')) {
    return { ok: true, status: 200, json: async () => listResponse };
  }
  throw new Error('unexpected URL ' + url);
};

const sandbox = {
  window: windowObj,
  document: documentObj,
  console,
  fetch: windowObj.fetch,
  setTimeout: windowObj.setTimeout,
  clearTimeout: windowObj.clearTimeout,
  AbortController,
  CustomEvent: windowObj.CustomEvent,
  URLSearchParams,
};
sandbox.globalThis = sandbox.window;
vm.createContext(sandbox);
vm.runInContext(fs.readFileSync(ROOT + '/static/gallery_operations.js', 'utf8'), sandbox, { filename: 'gallery_operations.js' });

(async () => {
  const api = sandbox.window.LanternOperations;
  if (!api) throw new Error('LanternOperations missing');
  api.initialize({ autoRefresh: false });
  const submitted = await api.submit('copy', ['a.txt'], 'dest', 'ask', { open: false });
  if (submitted.id !== 'op-copy') throw new Error('submit did not return operation');
  if (!calls.some(call => call.url.endsWith('/api/operations/copy'))) throw new Error('copy endpoint not called');

  listResponse = { operations: [{
    ...submitted,
    state: 'waiting_conflict',
    conflict: { target: 'dest/a.txt' },
    updatedAt: 3,
  }] };
  await api.refresh();
  if (!elements.operationsList.innerHTML.includes('Overwrite')) throw new Error('overwrite control missing');
  if (!elements.operationsList.innerHTML.includes('Keep both')) throw new Error('keep-both control missing');
  if (!elements.operationsList.innerHTML.includes('Skip')) throw new Error('skip control missing');

  await api.resolveConflict('op-copy', 'rename');
  if (!calls.some(call => call.url.endsWith('/api/operations/resolve') && call.body.includes('rename'))) {
    throw new Error('resolve endpoint not called');
  }

  failNext = true;
  await api.refresh({ throwOnError: false });
  if (!api.snapshot().stale) throw new Error('network failure did not mark state stale');
  if (!elements.operationsStatus.textContent.toLowerCase().includes('stale')) throw new Error('stale status not rendered');

  console.log('GALLERY_OPERATIONS_NODE_OK');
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
            f"Node operation-center contract failed:\nSTDOUT: {result.stdout}\nSTDERR: {result.stderr}",
        )
        self.assertIn("GALLERY_OPERATIONS_NODE_OK", result.stdout)


if __name__ == "__main__":
    unittest.main()
