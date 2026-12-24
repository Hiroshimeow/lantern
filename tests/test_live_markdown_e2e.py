"""Real Edge checks for original-file live editing and diff checkpoints."""
from __future__ import annotations
import json
import os, socket, subprocess, sys, tempfile, time, unittest
from pathlib import Path

ROOT=Path(__file__).resolve().parent.parent

@unittest.skipUnless(os.environ.get("LANTERN_E2E")=="1", "set LANTERN_E2E=1")
class LiveMarkdownE2E(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright
        from urllib.request import urlopen
        cls.tmp=tempfile.TemporaryDirectory(prefix="lantern-live-",ignore_cleanup_errors=True)
        cls.root=Path(cls.tmp.name)/"root";cls.root.mkdir()
        sock=socket.socket();sock.bind(("127.0.0.1",0));cls.port=sock.getsockname()[1];sock.close()
        cls.base=f"http://127.0.0.1:{cls.port}"
        env=dict(os.environ,LANTERN_WORK_DIR=str(Path(cls.tmp.name)/"work"))
        cls.proc=subprocess.Popen([sys.executable,str(ROOT/"main.py"),"--root",str(cls.root),
            "--host","127.0.0.1","--port",str(cls.port)],cwd=ROOT,env=env,
            stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        for _ in range(130):
            try:
                with urlopen(cls.base+"/api/info",timeout=.5):break
            except OSError:time.sleep(.1)
        else:raise RuntimeError("Live E2E server not ready")
        cls.play=sync_playwright().start()
        cls.browser=cls.play.chromium.launch(channel="msedge",headless=True)

    @classmethod
    def tearDownClass(cls):
        cls.browser.close();cls.play.stop();cls.proc.terminate()
        try:cls.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:cls.proc.kill()
        cls.tmp.cleanup()

    @staticmethod
    def source_text(page):
        return page.evaluate(
            "() => window.__lanternMdVisual.state.instance.getMarkdown()"
        )

    def test_source_edit_is_user_draft_until_explicit_accept(self):
        file=self.root/"live.md"
        original=b"# Live\n\nOriginal text.\n"
        edited="# Live\n\nEdited in Source.\n"
        file.write_bytes(original)
        context=self.browser.new_context(viewport={"width":1200,"height":780})
        page=context.new_page(); errors=[]
        page.on("pageerror",lambda err:errors.append(str(err)))
        try:
            page.add_init_script("sessionStorage.setItem('lantern-md-lock', 'off')")
            page.goto(self.base+"/api/plugin/preview?p=live.md&paneInstanceId=11111111-1111-4111-8111-111111111111")
            page.get_by_role("button",name="Source",exact=True).click()
            area=page.get_by_role("textbox",name="Markdown source")
            area.wait_for(timeout=12000)
            with page.expect_response(
                lambda response: response.url.endswith("/api/work/patch")
                and response.request.method == "POST"
                and response.request.post_data_json.get("userDraft") is True,
                timeout=15000,
            ) as wrote:
                area.fill(edited)
            self.assertTrue(wrote.value.ok)
            page.wait_for_function(
                "async () => { const s=await (await fetch('/api/work?p=live.md&paneInstanceId=11111111-1111-4111-8111-111111111111')).json(); "
                "return s.userDraft?.content === " + json.dumps(edited) + "; }",
                timeout=12000,
            )
            state=page.evaluate("async()=>(await(await fetch('/api/work?p=live.md&paneInstanceId=11111111-1111-4111-8111-111111111111')).json())")
            self.assertEqual(file.read_bytes(),original)
            self.assertEqual(state["saved"]["content"],original.decode("utf-8"))
            self.assertEqual(state["userDraft"]["content"],edited)
            self.assertEqual(page.locator(".cm-lantern-deletion").count(),1)
            self.assertEqual(page.locator(".cm-lantern-diff-gutter").count(),1)
            draft=Path(state["tempPath"]).parent / "panes" / "11111111-1111-4111-8111-111111111111" / ".user_draft.md"
            self.assertTrue(draft.is_file())
            self.assertEqual(draft.read_text(encoding="utf-8"),edited)
            with page.expect_response(
                lambda response: response.url.endswith("/api/work/save")
                and response.request.method == "POST",
                timeout=15000,
            ) as saved:
                page.keyboard.press("Control+s")
            self.assertTrue(saved.value.ok)
            page.wait_for_function(
                "async () => { const s=await (await fetch('/api/work?p=live.md&paneInstanceId=11111111-1111-4111-8111-111111111111')).json(); "
                "return s.state === 'clean' && !s.work && s.userDraft?.content === s.saved?.content && s.saved?.content === " + json.dumps(edited) + "; }",
                timeout=12000,
            )
            state=page.evaluate("async()=>(await(await fetch('/api/work?p=live.md&paneInstanceId=11111111-1111-4111-8111-111111111111')).json())")
            self.assertEqual(file.read_bytes(),edited.encode("utf-8"))
            self.assertEqual(state["saved"]["content"],edited)
            self.assertIsNone(state.get("work"))
            self.assertEqual(state["userDraft"]["content"], edited)
            self.assertEqual(state["realContent"], edited)
            self.assertEqual(Path(state["tempPath"]).read_bytes(), file.read_bytes())
            self.assertTrue(draft.is_file())
            self.assertEqual(draft.read_text(encoding="utf-8"), edited)
            self.assertEqual(errors,[])
        finally:context.close()

    def test_vscode_live_change_shows_preview_diff_and_per_hunk_undo(self):
        target=self.root/"vscode.md"
        before="# External\n\nOld paragraph.\n\nLast paragraph.\n"
        edited="# External\n\nVS Code edited.\n\nLast paragraph.\n"
        target.write_text(before,encoding="utf-8",newline="")
        ctx=self.browser.new_context(viewport={"width":1380,"height":840})
        page=ctx.new_page()
        try:
            page.goto(self.base+"/api/plugin/preview?p=vscode.md")
            page.wait_for_function("() => !!window.__lanternMdVisual.state.currentVersion")
            started=time.perf_counter()
            target.write_text(edited,encoding="utf-8",newline="")
            page.wait_for_function(
                "() => !!document.querySelector('.md-preview-diff-mod')",
                timeout=13000)
            detected=time.perf_counter()-started
            self.assertLess(detected,5.5,detected)
            self.assertIn("VS Code edited.",page.locator("article.md-preview").inner_text())
            state=page.evaluate("async()=>(await(await fetch('/api/work?p=vscode.md&paneInstanceId=11111111-1111-4111-8111-111111111111')).json())")
            self.assertEqual(state["saved"]["content"],before)
            self.assertEqual(state["work"]["content"],edited)
            page.locator(".md-hunk-button",has_text="Undo").first.click()
            page.wait_for_function("() => document.documentElement.dataset.mdPendingHunks === '0'",timeout=10000)
            self.assertEqual(target.read_text(encoding="utf-8"),before)
        finally:ctx.close()

    def test_two_hunks_accept_one_undo_other_and_source_inline_rows(self):
        file=self.root/"partial.md"
        before="# Changes\n\nFirst OLD.\n\nMiddle untouched.\n\nLast OLD.\n"
        edited="# Changes\n\nFirst NEW.\n\nMiddle untouched.\n\nLast NEW.\n"
        file.write_text(before,encoding="utf-8",newline="")
        ctx=self.browser.new_context(viewport={"width":1250,"height":800})
        page=ctx.new_page()
        try:
            page.goto(self.base+"/api/plugin/preview?p=partial.md")
            page.get_by_role("button",name="Source",exact=True).click()
            area=page.get_by_role("textbox",name="Markdown source")
            area.wait_for()
            area.fill(edited)
            page.wait_for_function(
                "() => !!window.__lanternMdVisual.state.workHash"
                " && document.querySelectorAll('.cm-lantern-deletion').length >= 2",timeout=12000)
            self.assertEqual(file.read_text(encoding="utf-8"),edited)
            self.assertEqual(page.locator(".cm-lantern-diff-gutter").count(),1)
            page.locator(".cm-lantern-deletion").first.get_by_role("button",name="Accept").click()
            page.wait_for_function(
                "() => document.querySelectorAll('.cm-lantern-deletion').length === 1",timeout=10000)
            state=page.evaluate("async()=>(await(await fetch('/api/work?p=partial.md&paneInstanceId=11111111-1111-4111-8111-111111111111')).json())")
            self.assertIn("First NEW.",state["saved"]["content"])
            self.assertIn("Last OLD.",state["saved"]["content"])
            self.assertEqual(file.read_text(encoding="utf-8"),edited)
            page.locator(".cm-lantern-deletion").first.get_by_role("button",name="Undo").click()
            page.wait_for_function("() => document.documentElement.dataset.mdPendingHunks === '0'",timeout=10000)
            self.assertIn("First NEW.",file.read_text(encoding="utf-8"))
            self.assertIn("Last OLD.",file.read_text(encoding="utf-8"))
        finally:ctx.close()


    def test_mixed_eol_partial_accept_then_undo_preserves_exact_raw_bytes(self):
        file=self.root/"mixed-hunks.md"
        before=(
            b"# Mixed\r\n\r\n"
            b"First OLD.\n"
            b"Middle stable.\r\n\r\n"
            b"Last OLD."
        )
        edited=before.replace(b"First OLD.",b"First NEW.").replace(
            b"Last OLD.",b"Last NEW.")
        accepted_first=before.replace(b"First OLD.",b"First NEW.")
        file.write_bytes(before)
        ctx=self.browser.new_context(viewport={"width":1250,"height":800})
        page=ctx.new_page()
        try:
            page.goto(self.base+"/api/plugin/preview?p=mixed-hunks.md")
            page.get_by_role("button",name="Source",exact=True).click()
            page.get_by_role("textbox",name="Markdown source").wait_for(timeout=12000)
            state=page.evaluate(
                "async()=>(await(await fetch('/api/work?p=mixed-hunks.md&paneInstanceId=11111111-1111-4111-8111-111111111111')).json())")
            temp=Path(state["tempPath"])
            self.assertEqual(temp.read_bytes(),before)

            file.write_bytes(edited)
            page.wait_for_function(
                "() => document.querySelectorAll('.cm-lantern-deletion').length === 2",
                timeout=9000)
            page.locator(".cm-lantern-deletion").first.get_by_role(
                "button",name="Accept").click()
            page.wait_for_function(
                "() => document.querySelectorAll('.cm-lantern-deletion').length === 1",
                timeout=9000)
            self.assertEqual(file.read_bytes(),edited)
            self.assertEqual(temp.read_bytes(),accepted_first)

            page.locator(".cm-lantern-deletion").first.get_by_role(
                "button",name="Undo").click()
            page.wait_for_function(
                "() => document.documentElement.dataset.mdPendingHunks === '0'",
                timeout=9000)
            self.assertEqual(file.read_bytes(),accepted_first)
            self.assertEqual(temp.read_bytes(),accepted_first)
            self.assertIn(b"\r\n",accepted_first)
            self.assertIn(b"First NEW.\n",accepted_first)
            self.assertFalse(accepted_first.endswith((b"\n",b"\r")))
        finally:
            ctx.close()

    def _check_obsolete_hunk(self,edge):
        import hashlib, urllib.parse, urllib.request
        n='rendered-'+edge+'.md';o='# Review\r\n\r\nOld line.\nTail';a=o.replace('Old line.','First outside.');b=o.replace('Old line.','SECOND outside.');f=self.root/n;f.write_bytes(o.encode());ctx=self.browser.new_context();p=ctx.new_page()
        ID='9ceff5ed-0142-4c0d-80b0-32e141562e87';url=self.base+'/api/work?'+urllib.parse.urlencode({'p':n,'paneInstanceId':ID});preview=self.base+'/api/plugin/preview?'+urllib.parse.urlencode({'p':n,'paneInstanceId':ID})
        def snapshot():
            with urllib.request.urlopen(url,timeout=4) as r:j=json.load(r)
            return {'I':f.read_bytes().decode(),'T':Path(j['tempPath']).read_bytes().decode(),'U':(j['userDraft'] or {}).get('content'),'savedVersion':j['saved']['version'],'realVersion':j['realVersion'],'state':j['state']}
        log={'edge':edge,'requests':[]}; second_written=False
        post_status=[]
        p.on('response',lambda res:post_status.append(res.status) if res.request.method=='POST' and res.url.endswith('/api/work/save') else None)
        try:
            p.goto(preview);p.get_by_role('button',name='Source',exact=True).click();p.get_by_role('textbox',name='Markdown source').wait_for()
            st=snapshot();self.assertEqual(st['T'],o);self.assertIsNone(st['U']);f.write_bytes(a.encode())
            p.wait_for_function("s=>window.__lanternMdVisual?.state?.instance?.getMarkdown()?.includes(s) && document.querySelector('.cm-lantern-deletion button')",arg='First outside.',timeout=12000)
            p.evaluate("""() => {window.capturedClicks=[];addEventListener('click',e=>{if(e.target.closest('.cm-lantern-deletion button'))window.capturedClicks.push(window.__lanternMdVisual.state.instance.getMarkdown());},true);}""")
            def intercept(route):
                nonlocal second_written
                req=route.request
                if not second_written and ((edge=='before-read' and req.method=='GET' and '/api/work?' in req.url) or (edge=='before-post' and req.method=='POST' and req.url.endswith('/api/work/save'))):
                    visible=p.evaluate('()=>window.capturedClicks.at(-1)||null')
                    if visible is not None:
                        self.assertIn('First outside.',visible)
                        f.write_bytes(b.encode());second_written=True;log['secondWriteAt']=req.method;log['visibleAtFirstClick']=visible
                if req.method=='POST' and req.url.endswith('/api/work/save'):
                    log['requests'].append({k:v for k,v in req.post_data_json.items() if k in ('scope','choices','expectHash','expectSavedVersion')})
                route.continue_()
            p.route('**/api/work**',intercept)
            btn=p.locator('.cm-lantern-deletion').first.get_by_role('button',name='Accept');btn.click()
            stop=time.monotonic()+6
            while not second_written and time.monotonic()<stop:p.wait_for_timeout(15)
            self.assertTrue(second_written,'race not armed')
            # Wait for actual fresh version to be reflected or incorrectly accepted.
            p.wait_for_function("s=>window.__lanternMdVisual.state.realVersion===s && !window.__lanternMdVisual.state.saving",arg=hashlib.sha256(b.encode()).hexdigest(),timeout=10000)
            check=snapshot();log['afterObsoleteClick']=check;log['message']=p.locator('[data-md-status]').first.text_content()
            log['firstActionStatuses']=list(post_status);log['firstActionRequests']=len(log['requests'])
            self.assertEqual(check['I'],b);self.assertEqual(check['T'],o,'unseen outside text was accepted');self.assertEqual(check['U'],st['U'])
            if edge=='before-read':self.assertEqual(log['firstActionRequests'],0,'stale displayed content must not POST')
            else:self.assertEqual(post_status,[409],'stale human choice must not replay automatically')
            p.wait_for_function("()=>window.__lanternMdVisual.state.instance.getMarkdown().includes('SECOND outside.') && document.querySelector('.cm-lantern-deletion button')",timeout=6000)
            btn.click();deadline=time.monotonic()+7
            while time.monotonic()<deadline:
                end=snapshot()
                if end['T']==b and end['I']==b:break
                p.wait_for_timeout(25)
            log['afterFreshClick']=end;log['clicks']=p.evaluate('()=>window.capturedClicks');self.assertEqual(end['I'],b);self.assertEqual(end['T'],b);self.assertIn(end['U'],(None,b));self.assertEqual(len(log['clicks']),2)
        finally:ctx.close()
    def test_stale_rendered_hunk_before_action_read(self):self._check_obsolete_hunk('before-read')
    def test_stale_rendered_hunk_before_scoped_post(self):self._check_obsolete_hunk('before-post')

    def test_stale_external_write_refuses_rendered_hunk_without_corruption(self):
        file=self.root/"stale-hunk.md"
        before=b"# Stale\r\n\r\nOld value.\nTail"
        first=before.replace(b"Old value.",b"First external.")
        newer=before.replace(b"Old value.",b"NEWER authoritative.")
        file.write_bytes(before)
        ctx=self.browser.new_context(viewport={"width":1250,"height":800})
        page=ctx.new_page()
        action_statuses=[]
        page.on("response",lambda response: action_statuses.append(response.status)
                if "/api/work/accept-hunk" in response.url else None)
        try:
            page.goto(self.base+"/api/plugin/preview?p=stale-hunk.md")
            page.get_by_role("button",name="Source",exact=True).click()
            page.get_by_role("textbox",name="Markdown source").wait_for(timeout=12000)
            initial=page.evaluate(
                "async()=>(await(await fetch('/api/work?p=stale-hunk.md&paneInstanceId=11111111-1111-4111-8111-111111111111')).json())")
            temp=Path(initial["tempPath"])
            self.assertEqual(temp.read_bytes(),before)

            file.write_bytes(first)
            page.wait_for_function(
                "() => document.querySelectorAll('.cm-lantern-deletion').length === 1",
                timeout=9000)
            rendered_version=page.evaluate(
                "() => window.__lanternMdVisual.state.currentVersion")
            file.write_bytes(newer)
            page.locator(".cm-lantern-deletion").first.get_by_role(
                "button",name="Accept").click()
            page.wait_for_function(
                "(old) => window.__lanternMdVisual.state.currentVersion !== old",
                arg=rendered_version,timeout=9000)
            self.assertEqual(file.read_bytes(),newer)
            self.assertEqual(temp.read_bytes(),before)
            self.assertTrue(
                not action_statuses or 409 in action_statuses,
                action_statuses)
            self.assertIn(
                "File changed elsewhere",
                page.locator("[data-md-status]").inner_text())
        finally:
            ctx.close()

    def test_context_menu_selection_flashes_for_half_second_in_visual(self):
        file=self.root/"flash.md"
        file.write_text("# Anchor\n\nFirst block.\n\nUnique target text for highlight.\n",
                        encoding="utf-8",newline="")
        ctx=self.browser.new_context(viewport={"width":1120,"height":820})
        page=ctx.new_page()
        try:
            page.goto(self.base+"/api/plugin/preview?p=flash.md")
            page.evaluate("""() => {
              const p=[...document.querySelectorAll('article.md-preview p')].find(
                e=>e.textContent.includes('Unique target text for highlight.'));
              const range=document.createRange();range.selectNodeContents(p);
              getSelection().removeAllRanges();getSelection().addRange(range);
              p.dispatchEvent(new MouseEvent('contextmenu',{bubbles:true,cancelable:true,
                clientX:130,clientY:220}));
            }""")
            page.evaluate("""() => {
              const orig=window.__lanternMdVisual.open;
              window.__lanternMdVisual.open=(...args)=>{window.__flashBookmark=args[1];return orig(...args);};
              window.__flashObserved=0;
              const origAdd=DOMTokenList.prototype.add;
              DOMTokenList.prototype.add=function(...tokens){
                if(tokens.includes('lantern-md-anchor-highlight'))window.__flashObserved++;
                return origAdd.apply(this,tokens);
              };
            }""")
            page.get_by_role("button",name="Edit selection in Visual").click()
            page.locator(".md-visual-host .ProseMirror").wait_for(timeout=24000)
            page.wait_for_timeout(420)
            debug=page.evaluate("""() => ({
              count:window.__flashObserved,bookmark:window.__flashBookmark,
              mappedLine:window.__lanternMdVisual.state.instance?.sourceBlockAtLine(
                window.__flashBookmark?.line)?.textContent,
              visualMode:window.__lanternMdVisual.state.mode
            })""")
            self.assertGreater(debug["count"],0,debug)
            page.wait_for_timeout(650)
            self.assertEqual(page.locator(".lantern-md-anchor-highlight").count(),0)
        finally:ctx.close()

    def test_visual_hunk_buttons_undo_real_file_without_accepting_others(self):
        file=self.root/"visual-hunks.md"
        original="# Visual hunks\n\nFirst old.\n\nStable middle.\n\nLast old.\n"
        updated="# Visual hunks\n\nFirst new.\n\nStable middle.\n\nLast new.\n"
        file.write_text(original,encoding="utf-8",newline="")
        ctx=self.browser.new_context(viewport={"width":1290,"height":820})
        page=ctx.new_page()
        try:
            page.goto(self.base+"/api/plugin/preview?p=visual-hunks.md")
            page.get_by_role("button",name="Source",exact=True).click()
            page.get_by_role("textbox",name="Markdown source").fill(updated)
            page.wait_for_function("() => !!window.__lanternMdVisual.state.workHash",timeout=10000)
            self.assertEqual(file.read_text(encoding="utf-8"),updated)
            page.get_by_role("button",name="Edit visually",exact=True).click()
            page.locator(".md-visual-host .ProseMirror").wait_for(timeout=24000)
            page.wait_for_function(
                "() => document.querySelectorAll('.md-visual-hunk-actions').length >= 2",
                timeout=10000)
            page.locator(".md-visual-hunk-actions").first.get_by_role(
                "button",name="Undo").click()
            page.wait_for_function(
                "() => document.querySelectorAll('.md-visual-hunk-actions').length === 1",
                timeout=10000)
            real=file.read_text(encoding="utf-8")
            self.assertIn("First old.",real)
            self.assertIn("Last new.",real)
            state=page.evaluate("async()=>(await(await fetch('/api/work?p=visual-hunks.md&paneInstanceId=11111111-1111-4111-8111-111111111111')).json())")
            self.assertEqual(state["saved"]["content"],original)
            self.assertIn("Last new.",state["work"]["content"])
        finally:ctx.close()

    def test_chat_log_order_and_f5_replay(self):
        file=self.root/"chat-history.md"
        file.write_text("# Chat history\n\nBody.\n",encoding="utf-8",newline="")
        ctx=self.browser.new_context()
        page=ctx.new_page()
        page.add_init_script("""window.WebSocket = class FakeWS {
          static OPEN=1; static CONNECTING=0;
          constructor(){ this.readyState=1; window.__fakeChatSocket=this;
            setTimeout(()=>this.onopen?.(),10); }
          send(raw) {
            const data=JSON.parse(raw);
            if (data.type==='chat_sync') setTimeout(()=>this.emit({
              type:'chat_state',
              state:{sessionId:'ui-history-session'},
              summary:{streaming:false,policy:{greeting:''}},
              messages:[],models:[]
            }),10);
          }
          emit(value) { this.onmessage?.({data:JSON.stringify(value)}); }
          close(){ this.readyState=3;this.onclose?.(); }
        };""")
        try:
            page.goto(self.base+"/api/plugin/preview?p=chat-history.md")
            page.locator(".lantern-chat-launch").click()
            page.wait_for_function("() => !!window.__fakeChatSocket")
            page.wait_for_function("() => document.querySelector('#lanternChatStatus')?.textContent === 'Ready'")
            page.evaluate("""() => {
              const s=window.__fakeChatSocket;
              s.emit({type:'chat_bot_event',event:{
                type:'tool_execution_start',toolCallId:'one',toolName:'powershell',
                args:{command:'echo test'}}});
              s.emit({type:'chat_bot_event',event:{
                type:'tool_execution_end',toolCallId:'one'}});
              s.emit({type:'chat_bot_event',event:{
                type:'message_start',message:{role:'assistant'}}});
              s.emit({type:'chat_bot_event',event:{
                type:'message_update',delta:'Command completed.'}});
              s.emit({type:'chat_bot_event',event:{
                type:'message_end',message:{role:'assistant',content:[
                  {type:'text',text:'Command completed.'}]}}});
              s.emit({type:'chat_bot_event',event:{type:'agent_settled'}});
            }""")
            page.wait_for_timeout(350)
            items=page.locator("#lanternChatMessages > *")
            self.assertEqual(items.count(),2)
            self.assertIn("powershell",items.nth(0).inner_text())
            self.assertIn("Command completed.",items.nth(1).inner_text())
            page.reload(wait_until="domcontentloaded")
            page.locator(".lantern-chat-launch").click()
            page.wait_for_function("() => document.querySelectorAll('#lanternChatMessages > *').length === 2")
            items=page.locator("#lanternChatMessages > *")
            self.assertIn("powershell",items.nth(0).inner_text())
            self.assertIn("Command completed.",items.nth(1).inner_text())
        finally:ctx.close()

    def test_paged_visual_auto_writes_real_and_bot_roundtrip_without_mode_switch(self):
        target=self.root/"paged-live-bot.md"
        original="# Paged\n\nIntro stable.\n\n" + "".join(
            "## Section %s\n\n%s\n\n" % (i,"A"*450) for i in range(172))
        target.write_text(original,encoding="utf-8",newline="")
        ctx=self.browser.new_context(viewport={"width":1300,"height":830})
        page=ctx.new_page()
        errors=[]
        page.on("pageerror",lambda e:errors.append(str(e)))
        try:
            page.goto(self.base+"/api/plugin/preview?p=paged-live-bot.md")
            page.get_by_role("button",name="Edit visually",exact=True).click()
            page.wait_for_function("() => !!window.__lanternMdPaged?.active",timeout=32000)
            editor=page.locator("#md-paged-edit-host .ProseMirror")
            editor.wait_for(timeout=25000)
            para=editor.get_by_text("Intro stable.",exact=True)
            para.click()
            page.keyboard.press("End")
            page.keyboard.type(" LOCAL")
            page.wait_for_function(
                "() => window.__lanternMdPaged.source.includes('Intro stable. LOCAL')"
                " && !window.__lanternMdPaged.saving",timeout=18000)
            self.assertIn("Intro stable. LOCAL",target.read_text(encoding="utf-8"))
            old=page.evaluate("async()=>(await(await fetch('/api/work?p=paged-live-bot.md&paneInstanceId=11111111-1111-4111-8111-111111111111')).json())")
            self.assertEqual(old["saved"]["content"].replace("\r\n","\n"),original)
            page.keyboard.press("Control+s")
            page.wait_for_function(
                "() => window.__lanternMdPaged.statusEl?.textContent.includes('Saved diff baseline')",
                timeout=14000)
            # Chat turn is valid while the section editor remains visible.
            page.evaluate("""async() => await window.LanternChat.prepareMarkdownTurn({
              kind:'markdown',path:'paged-live-bot.md',markdownMode:'visual'
            })""")
            self.assertTrue(page.evaluate("() => window.__lanternMdPaged.botTurnActive"))
            updated=page.evaluate("""async() => {
              const s=await(await fetch('/api/work?p=paged-live-bot.md&paneInstanceId=11111111-1111-4111-8111-111111111111')).json();
              const content=s.saved.content.replace('Intro stable. LOCAL','Intro stable. BOT');
              const r=await fetch('/api/work/write',{
                method:'POST',headers:{'Content-Type':'application/json'},
                body:JSON.stringify({path:'paged-live-bot.md',content,
                  expectHash:s.work?.hash||null,baseVersion:s.saved.version})
              });
              if(!r.ok)throw Error(await r.text());
              return await r.json();
            }""")
            page.evaluate("""async(h)=>window.__lanternMdVisual.onWorkChanged(
              'paged-live-bot.md',h,true)""",updated["hash"])
            page.wait_for_function("""() => !!window.__lanternMdPaged?.active &&
              !window.__lanternMdPaged.botTurnActive &&
              document.querySelector('#md-paged-edit-host')?.textContent.includes('Intro stable. BOT')""",
              timeout=25000)
            self.assertIn("Intro stable. BOT",target.read_text(encoding="utf-8"))
            editor.get_by_text("Intro stable. BOT",exact=True).click()
            page.keyboard.press("End")
            page.keyboard.type(" NEXT")
            page.wait_for_function(
                "() => window.__lanternMdPaged.source.includes('Intro stable. BOT NEXT')"
                " && !window.__lanternMdPaged.saving",timeout=18000)
            self.assertIn("Intro stable. BOT NEXT",target.read_text(encoding="utf-8"))
            self.assertEqual(errors,[],errors)
        finally:ctx.close()

    def test_two_browser_clients_cannot_blind_overwrite_same_line(self):
        file=self.root/"two-clients.md"
        original="# Concurrent\n\nOriginal line.\n"
        file.write_text(original,encoding="utf-8",newline="")
        ctx=self.browser.new_context(viewport={"width":1100,"height":800})
        first,second=ctx.new_page(),ctx.new_page()
        try:
            for page in (first,second):
                page.goto(self.base+"/api/plugin/preview?p=two-clients.md")
                page.get_by_role("button",name="Source",exact=True).click()
                page.get_by_role("textbox",name="Markdown source").wait_for(timeout=12000)
            first.get_by_role("textbox",name="Markdown source").fill("# Concurrent\n\nClient A.\n")
            first.wait_for_function("() => !!window.__lanternMdVisual.state.workHash",timeout=10000)
            self.assertIn("Client A.",file.read_text(encoding="utf-8"))
            second.get_by_role("textbox",name="Markdown source").fill("# Concurrent\n\nClient B.\n")
            second.wait_for_function(
                "() => window.__lanternMdVisual.state.conflict === true",timeout=10000)
            self.assertEqual(file.read_text(encoding="utf-8"),"# Concurrent\n\nClient A.\n")
            self.assertIn("Client B.",self.source_text(second))
            second.keyboard.press("Control+s")
            self.assertEqual(file.read_text(encoding="utf-8"),"# Concurrent\n\nClient A.\n")
        finally:ctx.close()


    def test_accept_then_browser_undo_redo_keeps_md_temp_at_accepted_version(self):
        file=self.root/"accept-undo.md"
        original="# Accept undo\n\nBase.\n"
        accepted="# Accept undo\n\nAccepted.\n"
        redone="# Accept undo\n\nAccepted. MORE\n"
        file.write_text(original,encoding="utf-8",newline="")
        ctx=self.browser.new_context(viewport={"width":1100,"height":800})
        page=ctx.new_page()
        try:
            page.goto(self.base+"/api/plugin/preview?p=accept-undo.md")
            page.get_by_role("button",name="Source",exact=True).click()
            area=page.get_by_role("textbox",name="Markdown source")
            area.wait_for(timeout=12000)
            area.fill(accepted)
            page.wait_for_function(
                "() => window.__lanternMdVisual.state.lastSaved.includes('Accepted.')",
                timeout=12000)
            page.keyboard.press("Control+s")
            page.wait_for_function(
                "() => document.documentElement.dataset.mdPendingHunks === '0'",
                timeout=12000)
            accepted_state=page.evaluate(
                "async()=>(await(await fetch('/api/work?p=accept-undo.md&paneInstanceId=11111111-1111-4111-8111-111111111111')).json())")
            temp=Path(accepted_state["tempPath"])
            self.assertEqual(temp.read_bytes(),file.read_bytes())
            accepted_temp=temp.read_bytes()

            area.click()
            page.keyboard.press("Control+End")
            page.keyboard.press("ArrowLeft")
            page.keyboard.insert_text(" MORE")
            page.wait_for_function(
                "() => window.__lanternMdVisual.state.lastSaved.includes('Accepted. MORE')",
                timeout=12000)
            self.assertEqual(file.read_text(encoding="utf-8"),redone)
            self.assertEqual(temp.read_bytes(),accepted_temp)

            page.keyboard.press("Control+z")
            page.wait_for_timeout(700)
            self.assertEqual(self.source_text(page),accepted)
            page.wait_for_function(
                "() => window.__lanternMdVisual.state.lastSaved.endsWith('Accepted.\\n')",
                timeout=12000)
            self.assertEqual(file.read_text(encoding="utf-8"),accepted)
            self.assertEqual(temp.read_bytes(),accepted_temp)

            page.keyboard.press("Control+y")
            page.wait_for_function(
                "() => window.__lanternMdVisual.state.lastSaved.includes('Accepted. MORE')",
                timeout=12000)
            self.assertEqual(file.read_text(encoding="utf-8"),redone)
            self.assertEqual(temp.read_bytes(),accepted_temp)
            final=page.evaluate(
                "async()=>(await(await fetch('/api/work?p=accept-undo.md&paneInstanceId=11111111-1111-4111-8111-111111111111')).json())")
            self.assertEqual(final["saved"]["content"],accepted)
            self.assertEqual(final["work"]["content"],redone)
        finally:
            ctx.close()

    def assert_committed_bytes(self, file, expected, page):
        # A pane PATCH acknowledgement can precede the asynchronous Lock write
        # to the actual project file. Gate the chosen interleaving on real disk
        # bytes, not lastSaved alone. A nonmatching final file remains a failure.
        deadline = time.monotonic() + 8
        while file.read_bytes() != expected and time.monotonic() < deadline:
            page.wait_for_timeout(20)
        self.assertEqual(file.read_bytes(), expected)

    def test_two_browser_clients_nonoverlap_changes_auto_merge_without_lost_update(self):
        file=self.root/"two-clients-nonoverlap.md"
        original="# Concurrent\n\nA old.\n\nB old.\n"
        first_text="# Concurrent\n\nA NEW.\n\nB old.\n"
        second_text="# Concurrent\n\nA old.\n\nB NEW.\n"
        merged="# Concurrent\n\nA NEW.\n\nB NEW.\n"
        file.write_text(original,encoding="utf-8",newline="")
        ctx=self.browser.new_context(viewport={"width":1100,"height":800})
        first,second=ctx.new_page(),ctx.new_page()
        try:
            for page in (first,second):
                page.goto(self.base+"/api/plugin/preview?p=two-clients-nonoverlap.md")
                page.get_by_role("button",name="Source",exact=True).click()
                page.get_by_role("textbox",name="Markdown source").wait_for(timeout=12000)

            # Freeze B's *actual* PATCH built from the old buffer; if B first
            # observes A's new text, a full fill of second_text intentionally
            # reverts A and is not a nonoverlapping edit.
            held = []
            def hold_first_patch(route):
                if route.request.method == "POST" and not held:
                    held.append(route)
                else:
                    route.continue_()
            second.route("**/api/work/patch", hold_first_patch)
            second.get_by_role("textbox",name="Markdown source").fill(second_text)
            deadline = time.monotonic() + 8
            while not held and time.monotonic() < deadline:
                second.wait_for_timeout(20)
            self.assertEqual(len(held), 1, "B did not submit its real PATCH")
            first.get_by_role("textbox",name="Markdown source").fill(first_text)
            first.wait_for_function(
                "() => window.__lanternMdVisual.state.lastSaved.includes('A NEW.')",
                timeout=12000)
            self.assert_committed_bytes(file, first_text.encode("utf-8"), first)
            held[0].continue_()
            second.wait_for_function(
                "() => window.__lanternMdVisual.state.lastSaved.includes('A NEW.')"
                " && window.__lanternMdVisual.state.lastSaved.includes('B NEW.')",
                timeout=12000)
            self.assertEqual(file.read_text(encoding="utf-8"),merged)
            self.assertFalse(second.evaluate(
                "() => window.__lanternMdVisual.state.conflict"))
            self.assertEqual(
                self.source_text(second),
                merged)
            # Query the last writer's real pane, not the test suite's fixed UUID.
            # A/C: Lock writes I and then advances T; clean U may be retained
            # byte-identically or removed. Never lose either browser's edit.
            pane_key = "lantern-md-own-pane:two-clients-nonoverlap.md"
            ids = [page.evaluate("k => sessionStorage.getItem(k)", pane_key)
                   for page in (first, second)]
            self.assertTrue(all(ids))
            self.assertNotEqual(*ids)
            state = second.evaluate("""async id => {
                const u = new URL('/api/work', location.origin);
                u.searchParams.set('p','two-clients-nonoverlap.md');
                u.searchParams.set('paneInstanceId',id);
                const response = await fetch(u);
                if(!response.ok) throw Error('work read '+response.status);
                return await response.json();
            }""", ids[1])
            self.assertEqual(file.read_bytes(), merged.encode("utf-8"))
            self.assertEqual(state["realContent"], merged)
            self.assertEqual(state["saved"]["content"], merged)
            self.assertFalse(state.get("conflicts"))
            for field in ("work", "userDraft"):
                if state.get(field) is not None:
                    self.assertEqual(state[field]["content"], merged)
        finally:
            ctx.close()



    def test_source_discards_delayed_poll_after_real_keystroke(self):
        name = "delayed-source-poll.md"
        old = "# stale read fixture\n"
        updated = "X" + old
        external = updated + "\nexternal tail\n"
        file = self.root / name
        file.write_bytes(old.encode())
        ctx = self.browser.new_context()
        try:
            page = ctx.new_page()
            page.goto(self.base + "/api/plugin/preview?p=" + name)
            page.get_by_role("button",name="Source",exact=True).click()
            area = page.get_by_role("textbox",name="Markdown source")
            area.wait_for()
            page.wait_for_function("() => window.__lanternMdVisual.state.instance?.kind === 'codemirror-source'")
            captured = []
            def hold_first_get(route):
                if route.request.method != "GET" or captured:
                    return route.continue_()
                response = route.fetch(timeout=10000)
                captured.append((route, response, response.json()))
            page.route("**/api/work?**", hold_first_get)
            # Deliver the real server response later, rather than guessing the
            # client's next poll interval or manufacturing a response body.
            page.evaluate("""() => { const v=window.__lanternMdVisual.state;
                const oldFetch=window.fetch.bind(window);let first=true;
                window.fetch=async (...args)=>{
                    if(!first || !String(args[0]).includes('/api/work?')) return oldFetch(...args);
                    first=false; const response=await oldFetch(...args);
                    const json=response.json.bind(response);
                    response.json=async()=>{const data=await json();
                       requestAnimationFrame(()=>requestAnimationFrame(()=>window._oldWorkGetConsumed=true));return data;};
                    return response;};
                const editor=v.instance, oldReplace=editor.replaceExternalText.bind(editor);
                window._sourceReplacements=[];
                editor.replaceExternalText=(...args)=>{const from=editor.getMarkdown();
                    const ret=oldReplace(...args);window._sourceReplacements.push([from,editor.getMarkdown()]);return ret;};
                v.lastRefreshAt=0;window.dispatchEvent(new Event('focus')); }""")
            deadline = time.monotonic() + 8
            while not captured and time.monotonic() < deadline:
                page.wait_for_timeout(20)
            self.assertEqual(len(captured), 1)
            route, response, snapshot = captured[0]
            self.assertEqual(snapshot["realContent"], old)
            self.assertEqual(snapshot["saved"]["content"], old)
            area.click()
            page.keyboard.press("Control+Home")
            page.keyboard.type("X")
            page.wait_for_function("s=>window.__lanternMdVisual.state.lastSaved===s",arg=updated)
            self.assertEqual(self.source_text(page), updated)
            self.assert_committed_bytes(file, updated.encode(), page)
            route.fulfill(response=response)
            page.wait_for_function("() => window._oldWorkGetConsumed === true",timeout=4000)
            self.assertNotIn([updated,old],page.evaluate("() => window._sourceReplacements"))
            self.assertEqual(self.source_text(page), updated)
            self.assertEqual(file.read_bytes(), updated.encode())
            # Rejecting a stale GET must not switch off genuine outside edits.
            page.unroute("**/api/work?**",hold_first_get)
            file.write_bytes(external.encode())
            page.evaluate("() => {window.__lanternMdVisual.state.lastRefreshAt=0;window.dispatchEvent(new Event('focus'));}")
            page.wait_for_function("s=>window.__lanternMdVisual.state.instance.getMarkdown()===s",arg=external,timeout=12000)
        finally:
            ctx.close()

    def test_external_poll_refreshes_source_and_visual_without_accepting_temp(self):
        for mode in ("source","visual"):
            with self.subTest(mode=mode):
                name=f"external-{mode}.md"
                file=self.root/name
                original=f"# External {mode}\n\nOld block.\n"
                edited=f"# External {mode}\n\nNew block.\n"
                file.write_text(original,encoding="utf-8",newline="")
                ctx=self.browser.new_context(viewport={"width":1150,"height":800})
                page=ctx.new_page()
                try:
                    page.goto(self.base+"/api/plugin/preview?p="+name)
                    if mode=="source":
                        page.get_by_role("button",name="Source",exact=True).click()
                        editor=page.get_by_role("textbox",name="Markdown source")
                    else:
                        page.get_by_role("button",name="Edit visually",exact=True).click()
                        editor=page.locator(".md-visual-host .ProseMirror")
                    editor.wait_for(timeout=24000)
                    initial=page.evaluate(
                        f"async()=>(await(await fetch('/api/work?p={name}&paneInstanceId=11111111-1111-4111-8111-111111111111')).json())")
                    temp=Path(initial["tempPath"])
                    accepted_bytes=temp.read_bytes()
                    file.write_text(edited,encoding="utf-8",newline="")
                    if mode=="source":
                        page.wait_for_function(
                            "() => window.__lanternMdVisual.state.instance.getMarkdown().includes('New block.')",
                            timeout=9000)
                    else:
                        page.wait_for_function(
                            "() => document.querySelector('.md-visual-host .ProseMirror')?.textContent.includes('New block.')",
                            timeout=9000)
                    state=page.evaluate(
                        f"async()=>(await(await fetch('/api/work?p={name}&paneInstanceId=11111111-1111-4111-8111-111111111111')).json())")
                    self.assertEqual(state["saved"]["content"],original)
                    self.assertEqual(state["work"]["content"],edited)
                    self.assertEqual(temp.read_bytes(),accepted_bytes)
                    self.assertFalse(page.evaluate(
                        "() => window.__lanternMdVisual.state.conflict"))
                finally:
                    ctx.close()

    def test_external_delete_and_rename_fail_visible_without_recreating_old_path(self):
        for action in ("delete","rename"):
            with self.subTest(action=action):
                name=f"missing-{action}.md"
                file=self.root/name
                moved=self.root/(name+".moved")
                original="# Missing path\n\nKeep recovery text.\n"
                file.write_text(original,encoding="utf-8",newline="")
                ctx=self.browser.new_context(viewport={"width":1100,"height":800})
                page=ctx.new_page()
                try:
                    page.goto(self.base+"/api/plugin/preview?p="+name)
                    area=None
                    if action=="delete":
                        page.get_by_role("button",name="Source",exact=True).click()
                        area=page.get_by_role("textbox",name="Markdown source")
                        area.wait_for(timeout=12000)
                        file.unlink()
                    else:
                        page.locator("article.md-preview").wait_for(timeout=12000)
                        file.rename(moved)
                    page.wait_for_function(
                        "() => window.__lanternMdVisual.state.conflict === true",
                        timeout=9000)
                    self.assertFalse(file.exists())
                    if area is not None:
                        self.assertEqual(self.source_text(page),original)
                    else:
                        self.assertIn("Keep recovery text.",
                                      page.locator("article.md-preview").inner_text())
                    status_node=page.locator("[data-md-status]")
                    status=status_node.inner_text().lower()
                    self.assertTrue(
                        "unavailable" in status or "missing" in status,
                        status)
                    self.assertTrue(status_node.is_visible(),status)
                    page.wait_for_timeout(700)
                    self.assertFalse(file.exists())
                    if action=="rename":
                        moved.replace(file)
                        page.evaluate("() => window.dispatchEvent(new Event('focus'))")
                        page.wait_for_function(
                            "() => window.__lanternMdVisual.state.conflict === false",
                            timeout=9000)
                        self.assertFalse(status_node.is_visible())
                finally:
                    ctx.close()
                    if moved.exists():
                        moved.unlink()



    def test_delete_during_pending_local_write_retains_text_and_never_recreates_file(self):
        file=self.root/"delete-pending.md"
        original="# Delete pending\n\nOriginal line.\n"
        local="# Delete pending\n\nLocal recovery line.\n"
        file.write_text(original,encoding="utf-8",newline="")
        ctx=self.browser.new_context(viewport={"width":1100,"height":800})
        page=ctx.new_page()
        intercepted=[]
        def delete_before_write(route):
            if not intercepted:
                intercepted.append(True)
                if file.exists():
                    file.unlink()
            route.continue_()
        page.route("**/api/work/patch",delete_before_write)
        try:
            page.goto(self.base+"/api/plugin/preview?p=delete-pending.md")
            page.get_by_role("button",name="Source",exact=True).click()
            area=page.get_by_role("textbox",name="Markdown source")
            area.wait_for(timeout=12000)
            area.fill(local)
            page.wait_for_function(
                "() => window.__lanternMdVisual.state.conflict === true",
                timeout=12000)
            self.assertTrue(intercepted)
            self.assertFalse(file.exists())
            self.assertEqual(self.source_text(page),local)
            status=page.locator("[data-md-status]").inner_text().lower()
            self.assertTrue(
                "retained" in status or "unavailable" in status,
                status)
            page.wait_for_timeout(1000)
            self.assertFalse(file.exists())
            self.assertEqual(self.source_text(page),local)
        finally:
            ctx.close()

    def test_external_overlap_during_local_write_retains_local_recovery_and_real_external_bytes(self):
        file=self.root/"external-overlap.md"
        original="# External overlap\n\nOriginal line.\n"
        local="# External overlap\n\nLocal browser line.\n"
        external="# External overlap\n\nVS Code line.\n"
        file.write_text(original,encoding="utf-8",newline="")
        ctx=self.browser.new_context(viewport={"width":1100,"height":800})
        page=ctx.new_page()
        intercepted=[]
        def is_edit(request):
            return (request.method == "POST"
                    and request.url.split("?", 1)[0].endswith(("/api/work/patch", "/api/work/write"))
                    and request.post_data_json.get("path") == "external-overlap.md")
        def race(route):
            if not intercepted and is_edit(route.request):
                intercepted.append(route.request.url)
                file.write_text(external,encoding="utf-8",newline="")
            route.continue_()
        page.route("**/api/work/**", race)
        try:
            page.add_init_script("sessionStorage.setItem('lantern-md-lock', 'on')")
            page.goto(self.base+"/api/plugin/preview?p=external-overlap.md&paneInstanceId=11111111-1111-4111-8111-111111111111")
            page.get_by_role("button",name="Source",exact=True).click()
            area=page.get_by_role("textbox",name="Markdown source")
            area.wait_for(timeout=12000)
            with page.expect_response(lambda r: is_edit(r.request), timeout=15000):
                area.fill(local)
            self.assertTrue(intercepted, "external edit was injected before forwarding the actual editor request")
            page.wait_for_function(
                "async () => {const s=await (await fetch('/api/work?p=external-overlap.md&paneInstanceId=11111111-1111-4111-8111-111111111111')).json(); "
                "return s.userDraft?.content === " + json.dumps(local) + " && s.merge?.some(c=>c.kind==='conflict');}",
                timeout=12000)
            self.assertTrue(intercepted)
            self.assertEqual(file.read_text(encoding="utf-8"),external)
            self.assertEqual(self.source_text(page),local)
            state=page.evaluate(
                "async()=>(await(await fetch('/api/work?p=external-overlap.md&paneInstanceId=11111111-1111-4111-8111-111111111111')).json())")
            self.assertEqual(state["saved"]["content"],original)
            self.assertEqual(state["realContent"],external)
            self.assertEqual(state["userDraft"]["content"],local)
            self.assertTrue(any(c["kind"]=="conflict" for c in state["merge"]))
            draft=Path(state["tempPath"]).parent / "panes" / "11111111-1111-4111-8111-111111111111" / ".user_draft.md"
            self.assertEqual(draft.read_text(encoding="utf-8"),local)
            with page.expect_response(lambda r:r.url.endswith("/api/work/save") and r.request.method=="POST",timeout=15000) as save:
                page.keyboard.press("Control+s")
            self.assertTrue(save.value.ok)
            self.assertTrue(save.value.json()["conflicts"])
            page.wait_for_function("() => document.querySelector('[data-md-status]')?.textContent.includes('same lines')")
            self.assertEqual(file.read_text(encoding="utf-8"),external)
            self.assertEqual(draft.read_text(encoding="utf-8"),local)
            self.assertEqual(Path(state["tempPath"]).read_text(encoding="utf-8"),original)
            self.assertEqual(self.source_text(page),local)
        finally:
            ctx.close()

    def test_self_write_echo_and_large_noop_poll_do_not_write_or_rebuild(self):
        file=self.root/"poll-echo.md"
        original="# Poll echo\n\nOriginal.\n"
        edited="# Poll echo\n\nEdited.\n"
        file.write_text(original,encoding="utf-8",newline="")
        ctx=self.browser.new_context(viewport={"width":1200,"height":800})
        page=ctx.new_page()
        requests=[]
        page.on("request",lambda req:requests.append((req.method,req.url)))
        try:
            page.goto(self.base+"/api/plugin/preview?p=poll-echo.md")
            page.get_by_role("button",name="Source",exact=True).click()
            area=page.get_by_role("textbox",name="Markdown source")
            area.wait_for(timeout=12000)
            requests.clear()
            area.fill(edited)
            page.wait_for_function(
                "() => window.__lanternMdVisual.state.lastSaved.includes('Edited.')",
                timeout=12000)
            posts=lambda:sum(
                method=="POST" and (
                    "/api/work/write" in url or "/api/work/patch" in url
                )
                for method,url in requests)
            self.assertEqual(posts(),1,requests)
            posts_after_write=posts()
            page.wait_for_timeout(3200)
            self.assertEqual(posts(),posts_after_write,requests)
            self.assertEqual(file.read_text(encoding="utf-8"),edited)
        finally:
            ctx.close()

        large=self.root/"poll-large.md"
        text="# Large poll\n\n"+"".join(
            f"line {i:05d} "+("x"*70)+"\n" for i in range(6200))
        large.write_text(text,encoding="utf-8",newline="")
        ctx=self.browser.new_context(viewport={"width":1200,"height":800})
        page=ctx.new_page()
        requests=[]
        page.on("request",lambda req:requests.append((req.method,req.url)))
        try:
            page.goto(self.base+"/api/plugin/preview?p=poll-large.md")
            page.get_by_role("button",name="Source",exact=True).click()
            area=page.get_by_role("textbox",name="Markdown source")
            area.wait_for(timeout=18000)
            page.evaluate("""() => {
              const content=document.querySelector('[data-lantern-source-content]');
              const host=content?.closest('.cm-editor') ||
                document.querySelector('.md-source-editor');
              if(!host) throw new Error('CodeMirror Source missing');
              window.__pollMutations={records:0,added:0,removed:0};
              new MutationObserver(records=>{
                for(const r of records){
                  __pollMutations.records++;
                  __pollMutations.added+=r.addedNodes.length;
                  __pollMutations.removed+=r.removedNodes.length;
                }
              }).observe(host,{childList:true,subtree:true});
            }""")
            requests.clear()
            page.wait_for_timeout(3200)
            work_gets=sum(
                method=="GET" and "/api/work?p=poll-large.md&paneInstanceId=11111111-1111-4111-8111-111111111111" in url
                for method,url in requests)
            work_posts=sum(
                method=="POST" and (
                    "/api/work/write" in url or "/api/work/patch" in url
                )
                for method,url in requests)
            mutations=page.evaluate("() => window.__pollMutations")
            self.assertGreaterEqual(work_gets,1,requests)
            self.assertEqual(work_posts,0,requests)
            self.assertEqual(mutations,{"records":0,"added":0,"removed":0})

            initial_state=page.evaluate(
                "async()=>(await(await fetch('/api/work?p=poll-large.md&paneInstanceId=11111111-1111-4111-8111-111111111111')).json())")
            temp=Path(initial_state["tempPath"])
            accepted_bytes=temp.read_bytes()
            page.evaluate("""() => {
              Object.defineProperty(document,'hidden',{
                configurable:true,get:()=>true
              });
              document.dispatchEvent(new Event('visibilitychange'));
            }""")
            requests.clear()
            page.wait_for_timeout(2900)
            hidden_gets=sum(
                method=="GET" and "/api/work?p=poll-large.md&paneInstanceId=11111111-1111-4111-8111-111111111111" in url
                for method,url in requests)
            self.assertEqual(hidden_gets,0,requests)

            external=text.replace("# Large poll","# Large poll external",1)
            large.write_text(external,encoding="utf-8",newline="")
            started=time.perf_counter()
            page.evaluate("""() => {
              Object.defineProperty(document,'hidden',{
                configurable:true,get:()=>false
              });
              document.dispatchEvent(new Event('visibilitychange'));
              window.dispatchEvent(new Event('focus'));
            }""")
            page.wait_for_function(
                "() => window.__lanternMdVisual.state.instance.getMarkdown()"
                ".startsWith('# Large poll external')",
                timeout=2000)
            self.assertLess(time.perf_counter()-started,2.0)
            visible_gets=sum(
                method=="GET" and "/api/work?p=poll-large.md&paneInstanceId=11111111-1111-4111-8111-111111111111" in url
                for method,url in requests)
            visible_posts=sum(
                method=="POST" and (
                    "/api/work/write" in url or "/api/work/patch" in url
                )
                for method,url in requests)
            self.assertGreaterEqual(visible_gets,1,requests)
            self.assertEqual(visible_posts,0,requests)
            state=page.evaluate(
                "async()=>(await(await fetch('/api/work?p=poll-large.md&paneInstanceId=11111111-1111-4111-8111-111111111111')).json())")
            self.assertEqual(state["saved"]["content"],text)
            self.assertEqual(state["work"]["content"],external)
            self.assertEqual(temp.read_bytes(),accepted_bytes)
        finally:
            ctx.close()

    def test_wide_window_left_aligns_content_beside_chat(self):
        file=self.root/"layout.md"
        file.write_text("# Layout\n\nBody text.\n",encoding="utf-8",newline="")
        ctx=self.browser.new_context(viewport={"width":1930,"height":920})
        page=ctx.new_page()
        try:
            page.goto(self.base+"/api/plugin/preview?p=layout.md")
            page.locator(".lantern-chat-launch").click()
            page.wait_for_function("() => document.body.classList.contains('lantern-chat-open')")
            metrics=page.evaluate("""() => {
              const article=document.querySelector('article.md-preview').getBoundingClientRect();
              const drawer=document.querySelector('.lantern-chat-drawer').getBoundingClientRect();
              return {left:article.left,right:article.right,chatLeft:drawer.left};
            }""")
            self.assertLess(metrics["left"],30,metrics)
            self.assertLessEqual(metrics["right"],metrics["chatLeft"]+3,metrics)
        finally:ctx.close()
