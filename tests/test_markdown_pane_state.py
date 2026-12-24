"""Spec005 pane-state lifecycle regression in existing Explorer tab owner."""
import os
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

class MarkdownPaneStateTests(unittest.TestCase):
    def test_isolation_history_reload_and_generation(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node unavailable")
        script = r"""
const vm=require('vm'),fs=require('fs');
const code=['markdown_draft_diff.js','gallery_tabs.js'].map(f=>fs.readFileSync(process.env.LANTERN_ROOT+'/static/'+f,'utf8')).join('\n');
const data=new Map();let index=0;
const storage={getItem:k=>data.get(k)||null,setItem:(k,v)=>data.set(k,v)};
function start() {
 const document={getElementById(){return null},addEventListener(){}};
 const window={document,sessionStorage:storage,addEventListener(){},crypto:{randomUUID(){return '00000000-0000-4000-8000-'+(++index).toString(16).padStart(12,'0')}}};
 const context={window,document,console,setTimeout,clearTimeout};
 vm.createContext(context);vm.runInContext(code,context);
 return window.LanternExplorerTabs;
}
const adapter={captureState(){return {path:'Docs',navHistory:['Docs'],navIndex:0}},
 async restoreState(){return true}};
(async()=>{
 let api=start();await api.initialize(adapter);
 const tab=api.activeTab(),a=tab.panes[0],b=api.openPane({path:'b.md'}),c=api.openPane({path:'c.md'});
 if(!b||!c||api.openPane({path:'d.md'}))throw Error('pane limit/identity');
 const uuid=/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;
 if(![a,b,c].every(p=>uuid.test(p.paneInstanceId)))throw Error('pane IDs must be UUID v4');
 api.setPaneState(a.paneInstanceId,{mode:'source',draft:{content:'A'},scroll:{source:{top:81,left:15}}});
 api.setPaneState(b.paneInstanceId,{mode:'visual',draft:{content:'B'},sourceRevision:'v2'});
 api.setPaneState(c.paneInstanceId,{draft:{content:'C'}});
 const token=api.paneRequestIdentity(b.paneInstanceId);
 if(!api.paneResponseMatches(token))throw Error('identity false-negative');
 api.navigatePane(b.paneInstanceId,'else.md');
 if(api.paneResponseMatches(token))throw Error('stale load accepted');
 api.navigatePane(b.paneInstanceId,'b.md',{historyIndex:0});
 if(api.activeTab().panes[0].scroll.source.left!==15||api.activeTab().panes[0].draft.content!=='A')throw Error('A modified');
 if(api.activeTab().panes[1].draft.content!=='B'||api.activeTab().panes[2].draft.content!=='C')throw Error('draft lost');
 if(!api.closePane(c.paneInstanceId)||!api.reopenPane(c.paneInstanceId))throw Error('close/reopen');
 api.setActivePane(a.paneInstanceId);
 api=start();await api.initialize(adapter);
 if(api.activeTab().id!==tab.id||api.activeTab().activePaneId!==a.paneInstanceId||api.activeTab().panes.length!==3)throw Error('reload lost identity');
 const dupe=await api.duplicateActive({activate:false});
 if(!dupe||dupe.panes.some(p=>api.activeTab().panes.some(q=>p.paneInstanceId===q.paneInstanceId)))throw Error('duplicate identities');
 console.log('pane state ok');
})().catch(e=>{console.error(e);process.exitCode=1});
"""
        run = subprocess.run([node, "-e", script], cwd=ROOT, env={**os.environ, "LANTERN_ROOT": str(ROOT)}, capture_output=True, text=True, timeout=20)
        self.assertEqual(run.returncode, 0, run.stdout+run.stderr)
        self.assertIn("pane state ok", run.stdout)
