"""Spec005 T038 async pane lifecycle and nested-scroll state boundaries."""
from __future__ import annotations

import os
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class MarkdownPaneLifecycleTests(unittest.TestCase):
    def test_mode_draft_scroll_history_and_async_identity(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node unavailable")
        code = r"""
const fs=require('fs'),vm=require('vm');
const source=['markdown_draft_diff.js','gallery_tabs.js'].map(f=>fs.readFileSync(process.env.LANTERN_ROOT+'/static/'+f,'utf8')).join('\n');
const records=new Map();let n=0;
const storage={getItem:k=>records.get(k)||null,setItem:(k,v)=>records.set(k,v)};
const document={getElementById(){return null},addEventListener(){}};
const window={document,sessionStorage:storage,addEventListener(){},
 crypto:{randomUUID(){return '00000000-0000-4000-8000-'+(++n).toString(16).padStart(12,'0')}}};
const context={window,document,console,setTimeout,clearTimeout};
vm.createContext(context);vm.runInContext(source,context);
const tabs=window.LanternExplorerTabs;
const adapter={captureState(){return {path:'draft.md'}},async restoreState(){return true}};
(async()=>{
 await tabs.initialize(adapter);
 const a=tabs.activeTab().panes[0];
 const b=tabs.openPane({path:'other.md'});
 const first=tabs.paneRequestIdentity(a.paneInstanceId);
 tabs.setPaneState(a.paneInstanceId,{mode:'source',draft:{content:'A local'},
   scroll:{source:{top:231,left:77}},caret:{line:3,column:4}});
 if(tabs.paneResponseMatches(first))throw Error('old mode response still active');
 const sourceIdentity=tabs.paneRequestIdentity(a.paneInstanceId);
 tabs.setPaneState(a.paneInstanceId,{mode:'visual',scroll:{visual:{top:455,left:25}}});
 if(tabs.paneResponseMatches(sourceIdentity))throw Error('old source render accepted');
 const updated=tabs.activeTab().panes[0];
 if(updated.scroll.source.left!==77||updated.scroll.visual.top!==455||updated.draft.content!=='A local')throw Error('mode switch lost state');
 const bIdentity=tabs.paneRequestIdentity(b.paneInstanceId);
 tabs.navigatePane(b.paneInstanceId,'third.md');
 if(tabs.paneResponseMatches(bIdentity))throw Error('old-file response accepted');
 tabs.navigatePane(b.paneInstanceId,'other.md',{historyIndex:0});
 if(tabs.activeTab().panes[0].draft.content!=='A local')throw Error('B nav touched A');
 const tabId=tabs.activeTab().id;
 const background=await tabs.newTab({activate:false,path:'background'});
 if(!background||tabs.activeTab().id!==tabId)throw Error('background tab mutated active tab');
 await tabs.switchTab(background.id);
 const backgroundToken=tabs.paneRequestIdentity(a.paneInstanceId,tabId);
 if(!tabs.paneResponseMatches(backgroundToken))throw Error('inactive pane token should remain valid');
 tabs.setPaneState(a.paneInstanceId,{mode:'source',scroll:{source:{top:91,left:23}}},tabId);
 if(tabs.paneRequestIdentity(a.paneInstanceId,tabId).generation===backgroundToken.generation)throw Error('background update did not advance generation');
 if(tabs.activeTab().id!==background.id)throw Error('background update changed active tab');
 await tabs.switchTab(tabId);
 if(tabs.activeTab().panes[0].scroll.source.left!==23)throw Error('background tab state update was not retained');
 if(!tabs.closePane(b.paneInstanceId))throw Error('close failed');
 const stale=tabs.paneRequestIdentity(a.paneInstanceId);
 if(!tabs.reopenPane(b.paneInstanceId))throw Error('reopen failed');
 if(tabs.activeTab().panes.length!==2)throw Error('pane count incorrect');
 if(!tabs.paneResponseMatches(stale))throw Error('unmodified A token lost after B reopening');
 console.log('pane lifecycle ok');
})().catch(err=>{console.error(err);process.exitCode=1});
"""
        result = subprocess.run([node, "-e", code], cwd=ROOT,
                                env={**os.environ, "LANTERN_ROOT": str(ROOT)},
                                capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
        self.assertIn("pane lifecycle ok",result.stdout)


if __name__ == "__main__":
    unittest.main()
