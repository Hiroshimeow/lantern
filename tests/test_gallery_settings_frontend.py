from __future__ import annotations

import os
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class SettingsFrontendContracts(unittest.TestCase):
    def test_settings_module_is_separate_from_host_yaml(self) -> None:
        views = (ROOT / "lantern/views.py").read_text(encoding="utf-8")
        app = (ROOT / "static/gallery_app.js").read_text(encoding="utf-8")
        js = (ROOT / "static/gallery_settings.js").read_text(encoding="utf-8")
        routes = (ROOT / "lantern/http/routes/files.py").read_text(encoding="utf-8")
        self.assertIn('asset_url("gallery_settings.js")', views)
        self.assertLess(views.index('src="{gallery_settings_js}"'), views.index('src="{gallery_app_js}"'))
        self.assertIn("window.LanternSettings", js)
        self.assertIn("PreferencesStore", js)
        self.assertIn("LanternSettings?.get", app)
        self.assertIn("LanternSettings?.set", app)
        self.assertIn('id="settingsStatus"', routes)
        self.assertNotIn("fetch('/api/config'", app[app.index('  function savePrefs('):app.index('  async function api(')])

    def test_versioned_migration_storage_denial_and_validation(self) -> None:
        node = shutil.which("node")
        if not node:
            self.skipTest("node not available")
        script = r'''
const fs = require('fs'), vm = require('vm');
const source = fs.readFileSync('static/gallery_settings.js', 'utf8');
const back = new Map([['lanDrive:sort', 'mtime-desc'], ['lanDrive:page_limit', '220'],
                      ['lanDrive:folders_first', 'false'], ['lanDrive:view', 'garbage'],
                      ['lanDrive:lang', 'vi']]);
const storage = {getItem:k=>back.has(k)?back.get(k):null,setItem:(k,v)=>back.set(k,String(v))};
const window = {localStorage:storage, APP:{rootId:'first'}};
vm.runInNewContext(source, {window, console, document:{getElementById:()=>null}});
const Store = window.LanternSettings.PreferencesStore;
const a = new Store({storage, storageKey:'settings-A'});
if (a.get('sort','name-asc') !== 'mtime-desc' || a.get('view','grid') !== 'grid'
    || a.get('folders_first','true') !== 'false' || a.get('lang','en') !== 'vi')
  throw Error('migration validation failed');
const v1 = JSON.parse(back.get('settings-A'));
if (v1.version !== 1 || v1.values.page_limit !== 220 || v1.values.folders_first !== false)
  throw Error('typed envelope not persisted');
if (!back.has('lanDrive:sort')) throw Error('legacy key lost');
if (a.set('page_limit', '-1')) throw Error('invalid page limit accepted');
if (!a.set('view', 'details')) throw Error('valid update rejected');
const again = new Store({storage,storageKey:'settings-A'});
if (again.get('view','grid') !== 'details') throw Error('reload did not restore v1');
back.set('future', '{"version":9,"values":{"lang":"en"}}');
const f = new Store({storage,storageKey:'future'});
f.set('lang','vi');
if (!f.warning || !back.get('future').includes('"version":9')) throw Error('unknown version overwritten');
const failedStorage = { getItem(){throw Error('denied')}, setItem(){throw Error('denied')} };
const b = new Store({storage:failedStorage,storageKey:'denied'});
b.set('view','grid');
if (!b.warning || b.get('view','list') !== 'grid') throw Error('session fallback failed');
const isolated = new Store({storage,storageKey:'settings-B'});
if (isolated.get('view','grid') === 'details') throw Error('scopes collided');
console.log('settings store ok');
'''
        proc = subprocess.run([node, "-e", script], cwd=ROOT,
                              capture_output=True, text=True, timeout=20)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("settings store ok", proc.stdout)


if __name__ == "__main__":
    unittest.main()
