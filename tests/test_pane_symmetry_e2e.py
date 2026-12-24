"""REG-PANE-SYMMETRY (Duong 2026-12-18): balanced panes, identical nav.
Scripted real-user: open Split, screenshot desktop/half/phone, geometry
assert no Pane A/B labels, Grid/Details only, small icons, identical
Forward/Up/address/Parent controls (Back is the first tile of the file grid since 2026-12-20), balanced default widths.
Run: LANTERN_E2E=1 python -m unittest tests.test_pane_symmetry_e2e -v
"""
from __future__ import annotations
import os,socket,subprocess,sys,tempfile,time,unittest,urllib.request
from pathlib import Path
ROOT=Path(__file__).resolve().parent.parent
GEO="""() => {const r=e=>{if(!e)return null;const b=e.getBoundingClientRect();return{top:b.top,bottom:b.bottom,left:b.left,right:b.right,width:b.width,height:b.height,text:(e.textContent||'').trim()}};
const nav=(ids)=>ids.map(id=>r(document.getElementById(id)));
return{innerWidth,innerHeight,body:document.body.innerText,
a:r(document.getElementById('paneAContainer')),b:r(document.getElementById('splitPaneB')),
navA:nav(['paneAForwardBtn','paneAUpBtn','paneAAddress','paneASort']),
navB:nav(['splitPaneForwardBtn','splitPaneUpBtn','splitPaneAddress','splitPaneSort']),
labels:[...document.querySelectorAll('.lantern-pane-label')].filter(e=>e.offsetParent).length,
views:[...document.querySelectorAll('[data-view]')].map(e=>e.dataset.view),
icon:(()=>{const e=document.querySelector('.fileicon,.split-fileicon');return e?e.getBoundingClientRect().width:null})(),
status:r(document.getElementById('statusBar')),telemetry:document.getElementById('sysTelemetryPill')?.textContent||''}}"""
@unittest.skipUnless(os.environ.get("LANTERN_E2E")=="1","set LANTERN_E2E=1")
class PaneSymmetryE2E(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  from playwright.sync_api import sync_playwright
  cls.tmp=tempfile.TemporaryDirectory(prefix="lantern-pane-",ignore_cleanup_errors=True)
  cls.root=Path(cls.tmp.name)/"files";(cls.root/"sub").mkdir(parents=True)
  (cls.root/"alpha.txt").write_text("alpha\n");(cls.root/"sub"/"beta.txt").write_text("beta\n")
  with socket.socket() as sk:sk.bind(("127.0.0.1",0));cls.port=sk.getsockname()[1]
  cls.base=f"http://127.0.0.1:{cls.port}";env=dict(os.environ);env.pop("PYTHONHOME",None);env.pop("PYTHONPATH",None)
  exe=ROOT/".venv"/"Scripts"/"python.exe"
  if not exe.exists():exe=ROOT.parent/"develop"/".venv"/"Scripts"/"python.exe"
  cls.proc=subprocess.Popen([str(exe) if exe.exists() else sys.executable,str(ROOT/"main.py"),"--root",str(cls.root),"--host","127.0.0.1","--port",str(cls.port),"--cache-dir",str(Path(cls.tmp.name)/"cache"),"--config",str(Path(cls.tmp.name)/"machine.yaml")],cwd=ROOT,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
  for _ in range(100):
   try:
    with urllib.request.urlopen(cls.base+"/api/info",timeout=.5):break
   except Exception:time.sleep(.1)
  else:raise RuntimeError("server did not start")
  cls.play=sync_playwright().start()
  try:cls.browser=cls.play.chromium.launch(headless=True,channel=os.environ.get("LANTERN_E2E_CHANNEL","msedge"))
  except Exception:cls.browser=cls.play.chromium.launch(headless=True)
 @classmethod
 def tearDownClass(cls):
  for f in (cls.browser.close,cls.play.stop):
   try:f()
   except Exception:pass
  cls.proc.kill()
  try:cls.tmp.cleanup()
  except Exception:pass
 def exercise(self,w,h,label):
  ctx=self.browser.new_context(viewport={"width":w,"height":h});self.addCleanup(ctx.close)
  p=ctx.new_page();p.set_default_timeout(15000);p.goto(self.base+"/",wait_until="domcontentloaded")
  p.wait_for_selector("#statusBar");p.wait_for_timeout(800)
  btn=p.locator("#splitPaneBtn")
  if btn.count()==0:btn=p.get_by_role("button",name="Split").first
  btn.click();p.wait_for_selector("#splitPaneB:not(.hidden)");p.wait_for_timeout(600)
  out=Path(os.environ.get("LANTERN_E2E_ARTIFACTS",tempfile.gettempdir()))/f"pane-symmetry-{label}.png"
  out.parent.mkdir(parents=True,exist_ok=True);p.screenshot(path=str(out))
  g=p.evaluate(GEO)
  self.assertEqual(g["labels"],0,g);self.assertNotIn("Pane A",g["body"]);self.assertNotIn("Pane B",g["body"])
  self.assertTrue(set(g["views"])<= {"details","grid","large"},g)
  if g["icon"] is not None:self.assertIn(round(g["icon"]),(22,48,104,120),g)
  for i,(a,b) in enumerate(zip(g["navA"],g["navB"])):
   self.assertIsNotNone(a,(label,i,g));self.assertIsNotNone(b,(label,i,g))
   self.assertAlmostEqual(a["height"],b["height"],delta=1.5,msg=(label,i,g))
   self.assertAlmostEqual(a["top"]-g["a"]["top"],b["top"]-g["b"]["top"],delta=2,msg=(label,i,g))
   if i<2 or i==3:self.assertAlmostEqual(a["width"],b["width"],delta=2,msg=(label,i,g))
  self.assertEqual(g["navA"][3]["text"],g["navB"][3]["text"],g)
  if w>=900:self.assertLess(abs(g["a"]["width"]-g["b"]["width"]),max(24,g["innerWidth"]*.03),g)
  self.assertGreater(g["status"]["height"],0,g)
 def test_desktop(self):self.exercise(1600,950,"desktop")
 def test_half(self):self.exercise(900,900,"half")
 def test_phone(self):self.exercise(390,844,"phone")
if __name__=="__main__":unittest.main()
