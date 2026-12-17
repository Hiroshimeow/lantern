"""Scripted Playwright E2E for relay access (REG-RELAY-READ/FULL-PASS/
ADMIN/LOCK/YAML at browser level).

The real ``lantern/http/server.py`` wiring is a separate integration step
(it must not be edited while the host-rebinding lane is dirty there), so
this harness serves a minimal page backed by the *real*
:class:`AccessController` authorize/handle_api path, exactly as the
integration will call it.  Peer simulation: the harness (test code only,
never the module) maps ``X-Test-Peer``/``X-Test-Relay`` headers to the
peer/relay arguments; production integration passes the TCP peer and the
relay agent's internal flag instead.

Run: ``uv run --locked --with playwright python -m unittest
tests.test_relay_access_e2e`` (skips cleanly without Playwright/Chromium).
"""
from __future__ import annotations

import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

try:
    from playwright.sync_api import sync_playwright
except Exception:  # pragma: no cover
    sync_playwright = None

from lantern.relay_access import AccessController, RelayAccessConfig, hash_full_password

PASSWORD = "e2e-full-password"
PAGE = """<!doctype html><title>Lantern pair</title>
<div id=pair><h1>Pair this device</h1>
<input id=code placeholder="pairing code"><button id=pairBtn>Pair</button></div>
<div id=app hidden><div id=files></div>
<button id=listBtn>List files</button><button id=writeBtn>Delete file</button>
<div id=terminalPopup><input id=pw type=password placeholder="terminal password">
<button id=unlockBtn>Unlock</button></div><div id=msg></div></div>
<script>
const H=()=>({'Content-Type':'application/json','X-Test-Peer':'192.168.1.50',
 'Authorization':'Bearer '+(localStorage.token||''),
 'X-Session':localStorage.session||''});
async function api(path,body){const r=await fetch(path,{method:'POST',headers:H(),
 body:JSON.stringify(body||{})});const d=await r.json().catch(()=>({}));
 const sid=r.headers.get('X-Session'); if(sid)localStorage.session=sid;
 document.getElementById('msg').textContent=path+' '+r.status+' '+JSON.stringify(d);
 return [r.status,d];}
pairBtn.onclick=async()=>{const [s,d]=await api('/api/access/pair/request',
 {code:code.value,device_name:'e2e-phone',client_pubkey:'pk-e2e'});
 if(s==200){localStorage.pending=d.pending_id;
  const iv=setInterval(async()=>{const [s2,d2]=await api('/api/access/pair/status',
   {pending_id:localStorage.pending});
   if(d2.device_token){localStorage.token=d2.device_token;clearInterval(iv);
    pair.hidden=true;app.hidden=false;}},300);}};
listBtn.onclick=async()=>{const r=await fetch('/api/list',{headers:H()});
 files.textContent='list '+r.status+' '+(await r.text());};
writeBtn.onclick=()=>api('/api/delete',{path:'x'});
unlockBtn.onclick=()=>api('/api/access/unlock',{password:pw.value});
</script>"""


def make_server(ctrl):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _peer(self):
            # Harness-only peer simulation (see module docstring).
            return self.headers.get("X-Test-Peer") or self.client_address[0]

        def _token(self):
            auth = self.headers.get("Authorization") or ""
            return auth[7:] if auth.startswith("Bearer ") and len(auth) > 7 else None

        def _send(self, status, body, ctype="application/json", session=""):
            data = body if isinstance(body, bytes) else (
                json.dumps(body).encode() if ctype == "application/json"
                else str(body).encode())
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            if session:
                self.send_header("X-Session", session)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            peer, relay = self._peer(), bool(self.headers.get("X-Test-Relay"))
            if self.path in ("/", "/pair"):
                info = ctrl.session_info(peer, self._token(),
                                         self.headers.get("X-Session") or "",
                                         relay_frame=relay)
                return self._send(200, PAGE, "text/html",
                                  info.get("session_id", ""))
            decision = ctrl.authorize("GET", self.path, peer, token=self._token(),
                                      session_id=self.headers.get("X-Session") or "",
                                      relay_frame=relay)
            if not decision.allowed:
                return self._send(decision.status, {"error": decision.reason},
                                  session=decision.session_id)
            return self._send(200, {"files": ["hello.md"]},
                              session=decision.session_id)

        def do_POST(self):
            peer, relay = self._peer(), bool(self.headers.get("X-Test-Relay"))
            length = int(self.headers.get("Content-Length") or 0)
            try:
                body = json.loads(self.rfile.read(length) or b"{}")
            except Exception:
                body = {}
            if self.path.startswith("/api/access/"):
                status, payload = ctrl.handle_api(
                    "POST", self.path, peer, body=body, token=self._token(),
                    session_id=self.headers.get("X-Session") or "",
                    relay_frame=relay)
                return self._send(status, payload,
                                  session=payload.get("session_id", ""))
            decision = ctrl.authorize("POST", self.path, peer, token=self._token(),
                                      session_id=self.headers.get("X-Session") or "",
                                      relay_frame=relay)
            if not decision.allowed:
                return self._send(decision.status, {"error": decision.reason},
                                  session=decision.session_id)
            return self._send(200, {"ok": True}, session=decision.session_id)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


@unittest.skipUnless(sync_playwright, "playwright not installed")
class RelayAccessE2ETests(unittest.TestCase):
    def test_reg_relay_read_full_pass_admin_lock_yaml(self):
        # REG-RELAY-YAML: broken hash -> full locked; admin repairs it.
        cfg = RelayAccessConfig.from_dict({"relay": {"access": {
            "full_password_hash": "broken"}}})
        ctrl = AccessController(cfg, host_device_id="hostdev1")
        server, base = make_server(ctrl)
        try:
            with sync_playwright() as pw:
                try:
                    browser = pw.chromium.launch()
                except Exception as exc:  # no browser binary in this env
                    self.skipTest(f"chromium unavailable: {exc}")
                page = browser.new_page()
                # REG-LANTERN-DOMAIN-GATE / unpaired: pair screen only,
                # direct listing API is blocked.
                page.goto(base + "/")
                self.assertTrue(page.locator("#pair").is_visible())
                status = page.evaluate(
                    "fetch('/api/list',{headers:{'X-Test-Peer':'192.168.1.50'}})"
                    ".then(r=>r.status)")
                self.assertEqual(status, 401)
                # REG-ADMIN-ISSUE-CODE: LAN peer cannot issue; admin can.
                status = page.evaluate(
                    "fetch('/api/access/pair/issue',{method:'POST',"
                    "headers:{'X-Test-Peer':'192.168.1.50','X-Forwarded-For':'127.0.0.1'},"
                    "body:'{}'}).then(r=>r.status)")
                self.assertEqual(status, 403)
                issued = ctrl.issue_pairing_code("127.0.0.1")
                # Pair as a user: type code, click, admin approves.
                page.fill("#code", issued["code"])
                page.click("#pairBtn")
                page.wait_for_function("localStorage.pending")
                pending = ctrl.list_pending("127.0.0.1")
                self.assertEqual(len(pending), 1)
                ctrl.approve_pair("100.96.221.75", pending[0]["pending_id"])
                page.wait_for_selector("#app:not([hidden])")
                # REG-RELAY-READ: list OK, write blocked at host.
                page.click("#listBtn")
                page.wait_for_function(
                    "document.getElementById('files').textContent.includes('200')")
                page.click("#writeBtn")
                page.wait_for_function(
                    "document.getElementById('msg').textContent.includes('/api/delete 403')")
                # REG-RELAY-FULL-PASS: broken yaml hash -> unlock impossible;
                # admin sets password, terminal popup unlock opens write.
                page.fill("#pw", PASSWORD)
                page.click("#unlockBtn")
                page.wait_for_function(
                    "document.getElementById('msg').textContent.includes('unlock 403')")
                ctrl.set_full_password("127.0.0.1", PASSWORD,
                                       _hash_params={"memory_cost": 8192,
                                                     "time_cost": 1,
                                                     "parallelism": 1})
                self.assertTrue(cfg.full_password_hash.startswith("argon2id$v=19$"))
                self.assertNotIn(PASSWORD, cfg.full_password_hash)
                page.click("#unlockBtn")
                page.wait_for_function(
                    "document.getElementById('msg').textContent.includes('unlock 200')")
                page.click("#writeBtn")
                page.wait_for_function(
                    "document.getElementById('msg').textContent.includes('/api/delete 200')")
                # REG-RELAY-LOCK: admin lock -> write blocked, read stays,
                # correct password cannot unlock while locked.
                ctrl.set_lock("127.0.0.1", True, "full")
                page.click("#writeBtn")
                page.wait_for_function(
                    "document.getElementById('msg').textContent.includes('/api/delete 403')")
                page.click("#listBtn")
                page.wait_for_function(
                    "document.getElementById('files').textContent.includes('200')")
                page.click("#unlockBtn")
                page.wait_for_function(
                    "document.getElementById('msg').textContent.includes('unlock 403')")
                ctrl.set_lock("127.0.0.1", False, "full")
                browser.close()
        finally:
            server.shutdown(); server.server_close()


if __name__ == "__main__":
    unittest.main()
