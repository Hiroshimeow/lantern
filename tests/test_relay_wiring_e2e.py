"""REG-RELAY-WIRING: real-server access enforcement (spec 4A).

Starts the real Lantern server on 0.0.0.0 and talks to it as two
different TCP peers: admin via 127.0.0.1 and a LAN device via this
host's non-loopback IPv4 (so origin classification is exercised for
real, including X-Forwarded-For spoofing). Covers unpaired denial,
pair screen, pairing (5-min single-use code + admin approval),
paired-read, full unlock via the YAML password, relock, admin lock,
revoke, no-password full-locked, WS per-message scope gates, and a
scripted browser pass through the pairing UI + terminal popup.

Run: python -m unittest tests.test_relay_wiring_e2e -v
Browser pass additionally needs LANTERN_E2E=1 + Playwright/Chromium.
"""
from __future__ import annotations

import base64
import hashlib
import ipaddress
import json
import os
import re
import socket
import struct
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FULL_PW = "full-pass-1234"
FAST_HASH = {"memory_cost": 8192, "time_cost": 1, "parallelism": 1}


def lan_ip() -> str:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.connect(("8.8.8.8", 80))
        ip = sock.getsockname()[0]
    addr = ipaddress.ip_address(ip)
    assert not addr.is_loopback, ip
    assert addr not in ipaddress.ip_network("100.64.0.0/10"), ip
    return ip


class RelayServer:
    """One real Lantern subprocess with relay access configured."""

    def __init__(self):
        from lantern.relay_access import hash_full_password

        self.tmp = tempfile.TemporaryDirectory(
            prefix="lantern-relay-wiring-", ignore_cleanup_errors=True)
        base = Path(self.tmp.name)
        self.root = base / "files"
        self.root.mkdir()
        (self.root / "alpha.txt").write_text("alpha\n")
        self.config = base / "machine.yaml"
        self.config.write_text(
            "title: RelayTest\n"
            "relay:\n"
            "  device_id: test-host-1\n"
            "  device_name: Test Host\n"
            "  access:\n"
            f'    full_password_hash: "{hash_full_password(FULL_PW, **FAST_HASH)}"\n',
            encoding="utf-8")
        with socket.socket() as sock:
            sock.bind(("0.0.0.0", 0))
            self.port = sock.getsockname()[1]
        self.lan = lan_ip()
        self.admin_base = f"http://127.0.0.1:{self.port}"
        self.lan_base = f"http://{self.lan}:{self.port}"
        env = dict(os.environ)
        env["LANTERN_WORK_DIR"] = str(base / "work")
        env.pop("PYTHONHOME", None)
        env.pop("PYTHONPATH", None)
        self.proc = subprocess.Popen(
            [sys.executable, str(ROOT / "main.py"), "--root", str(self.root),
             "--host", "0.0.0.0", "--port", str(self.port),
             "--cache-dir", str(base / "cache"),
             "--config", str(self.config)],
            cwd=ROOT, env=env,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(150):
            try:
                status, _data, _h = self.call(self.admin_base, "GET", "/api/identity")
                if status == 200:
                    break
            except OSError:
                pass
            time.sleep(0.1)
        else:
            raise RuntimeError("relay fixture server did not start")
        self.ws_host, self.ws_port = self.lan, self.port
        self.sim_servers = []
        if not self._lan_peer_reachable():
            # Sandboxed dev VMs may block non-loopback TCP entirely.
            # Fall back to an in-process server whose accept layer
            # presents a LAN peer address (exactly what the kernel
            # would report); every gate/WS/UI code path stays real.
            # CI uses the real LAN peer above.
            self.proc.kill()
            self._start_peer_sim(base)

    def _lan_peer_reachable(self) -> bool:
        try:
            with socket.create_connection((self.lan, self.port), timeout=3) as sock:
                sock.sendall(b"GET /api/identity HTTP/1.0\r\nHost: x\r\n\r\n")
                return sock.recv(64).startswith(b"HTTP/")
        except OSError:
            return False

    def _start_peer_sim(self, base):
        import argparse
        import threading

        from lantern.application import make_application
        from lantern.config import build_config
        from lantern.http.server import Handler, LanternHTTPServer

        class PeerSimServer(LanternHTTPServer):
            def get_request(self):
                request, _addr = super().get_request()
                return request, ("192.168.1.50", 40000)

        args = argparse.Namespace(
            config=str(self.config), root=str(self.root), port=self.port,
            host="127.0.0.1", title=None, cache_dir=str(base / "cache"),
            show_hidden=None, show_system=None, sort=None, view=None,
            page_limit=None)
        os.environ["LANTERN_WORK_DIR"] = str(base / "work")
        app = make_application(build_config(args))
        admin = LanternHTTPServer(("127.0.0.1", self.port), Handler, app)
        sim = PeerSimServer(("127.0.0.1", 0), Handler, app)
        self.sim_servers = [admin, sim]
        for server in self.sim_servers:
            threading.Thread(target=server.serve_forever, daemon=True).start()
        sim_port = sim.server_address[1]
        self.lan_base = f"http://127.0.0.1:{sim_port}"
        self.ws_host, self.ws_port = "127.0.0.1", sim_port

    def close(self):
        for server in getattr(self, "sim_servers", []):
            server.shutdown()
            server.server_close()
        self.proc.kill()
        try:
            self.proc.wait(timeout=5)
        except Exception:
            pass
        self.tmp.cleanup()

    def call(self, base, method, path, body=None, headers=None):
        data = None
        hdrs = {"Content-Type": "application/json"}
        if body is not None:
            data = json.dumps(body).encode()
        if headers:
            hdrs.update(headers)
        req = urllib.request.Request(base + path, data=data, headers=hdrs,
                                     method=method)
        try:
            with urllib.request.urlopen(req, timeout=10) as res:
                raw = res.read()
                return res.status, self._decode(raw), res.headers
        except urllib.error.HTTPError as exc:
            return exc.code, self._decode(exc.read()), exc.headers

    @staticmethod
    def _decode(raw):
        try:
            return json.loads(raw.decode())
        except Exception:
            return raw.decode("utf-8", "replace")

    # -- pairing helpers -------------------------------------------------
    def pair_device(self, name="phone"):
        status, issued, _ = self.call(
            self.admin_base, "POST", "/api/access/pair/issue", {"kind": "manual"})
        assert status == 200, issued
        status, pending, _ = self.call(
            self.lan_base, "POST", "/api/access/pair/request",
            {"code": issued["code"], "device_name": name})
        assert status == 200, pending
        status, approved, _ = self.call(
            self.admin_base, "POST", "/api/access/pair/approve",
            {"pending_id": pending["pending_id"]})
        assert status == 200, approved
        status, claimed, headers = self.call(
            self.lan_base, "POST", "/api/access/pair/status",
            {"pending_id": pending["pending_id"]})
        assert status == 200 and claimed.get("device_token"), claimed
        cookies = "; ".join(
            h.split(";", 1)[0] for h in headers.get_all("Set-Cookie") or [])
        return claimed["device_token"], cookies


class WsClient:
    """Minimal masked-frame WS client for scope-gate checks."""

    def __init__(self, host, port, cookie=""):
        self.sock = socket.create_connection((host, port), timeout=10)
        key = base64.b64encode(os.urandom(16)).decode()
        lines = [
            "GET /ws?v=2 HTTP/1.1", f"Host: {host}:{port}",
            "Upgrade: websocket", "Connection: Upgrade",
            f"Sec-WebSocket-Key: {key}", "Sec-WebSocket-Version: 13",
            f"Origin: http://{host}:{port}",
        ]
        if cookie:
            lines.append(f"Cookie: {cookie}")
        self.sock.sendall(("\r\n".join(lines) + "\r\n\r\n").encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                break
            buf += chunk
        head, _, rest = buf.partition(b"\r\n\r\n")
        self.status_line = head.decode("iso-8859-1").splitlines()[0]
        self.buf = rest

    def send(self, payload: dict):
        data = json.dumps(payload).encode()
        mask = os.urandom(4)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
        if len(data) < 126:
            head = struct.pack("!BB", 0x81, 0x80 | len(data))
        elif len(data) <= 0xFFFF:
            head = struct.pack("!BBH", 0x81, 0x80 | 126, len(data))
        else:
            head = struct.pack("!BBQ", 0x81, 0x80 | 127, len(data))
        self.sock.sendall(head + mask + masked)

    def recv_json(self, timeout=10):
        self.sock.settimeout(timeout)
        while True:
            frame = self._read_frame()
            if frame is None:
                continue
            try:
                return json.loads(frame)
            except Exception:
                continue

    def _read_exact(self, n):
        while len(self.buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise ConnectionError("ws closed")
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def _read_frame(self):
        head = self._read_exact(2)
        opcode = head[0] & 0x0F
        length = head[1] & 0x7F
        if length == 126:
            length = struct.unpack("!H", self._read_exact(2))[0]
        elif length == 127:
            length = struct.unpack("!Q", self._read_exact(8))[0]
        payload = self._read_exact(length) if length else b""
        if opcode != 1:
            return None
        return payload.decode("utf-8", "replace")

    def wait_type(self, wanted, timeout=15):
        deadline = time.time() + timeout
        seen = []
        while time.time() < deadline:
            msg = self.recv_json(timeout=max(1, deadline - time.time()))
            seen.append(msg.get("type"))
            if msg.get("type") in wanted:
                return msg
        raise AssertionError(f"ws types {seen}, wanted {wanted}")

    def close(self):
        try:
            self.sock.close()
        except Exception:
            pass


class RelayWiringHttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = RelayServer()

    @classmethod
    def tearDownClass(cls):
        cls.server.close()

    def test_reg_relay_unpaired_lan_denied_xff_ignored(self):
        s = self.server
        status, identity, _ = s.call(s.lan_base, "GET", "/api/identity")
        self.assertEqual(status, 200)
        self.assertEqual(identity["device_id"], "test-host-1")
        self.assertTrue(identity["fingerprint"])
        self.assertEqual(identity["role"], "unpaired")
        self.assertTrue(identity["pair_required"])
        # Browser navigation gets the pair screen, never files.
        status, page, _ = s.call(s.lan_base, "GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("pairCode", page)
        self.assertNotIn("alpha.txt", page)
        status, body, _ = s.call(s.lan_base, "GET", "/api/list?path=")
        self.assertEqual(status, 401, body)
        status, body, _ = s.call(s.lan_base, "POST", "/api/mkdir",
                                 {"path": "", "name": "nope"})
        self.assertEqual(status, 401, body)
        # Forwarding headers never make a LAN peer admin.
        status, body, _ = s.call(
            s.lan_base, "POST", "/api/access/pair/issue", {"kind": "manual"},
            headers={"X-Forwarded-For": "127.0.0.1",
                     "Forwarded": "for=127.0.0.1"})
        self.assertEqual(status, 401, body)
        self.assertEqual(body["origin"], "lan")
        status, body, _ = s.call(
            s.lan_base, "GET", "/api/list?path=",
            headers={"X-Forwarded-For": "127.0.0.1"})
        self.assertEqual(status, 401, body)
        # Static shell assets stay reachable for the pair screen.
        status, _body, _ = s.call(s.lan_base, "GET", "/static/gallery_workspace.js")
        self.assertEqual(status, 200)
        # Unpaired WS never upgrades.
        ws = WsClient(s.ws_host, s.ws_port)
        try:
            self.assertIn("401", ws.status_line)
        finally:
            ws.close()

    def test_reg_relay_pair_read_full_relock(self):
        s = self.server
        status, issued, _ = s.call(s.admin_base, "POST",
                                   "/api/access/pair/issue", {"kind": "manual"})
        self.assertEqual(status, 200, issued)
        self.assertEqual(issued["expires_in"], 300)
        status, body, _ = s.call(s.lan_base, "POST", "/api/access/pair/request",
                                 {"code": "000000", "device_name": "phone"})
        self.assertEqual(status, 403, body)
        status, pending, _ = s.call(
            s.lan_base, "POST", "/api/access/pair/request",
            {"code": issued["code"], "device_name": "phone"})
        self.assertEqual(status, 200, pending)
        # No token before admin approval; code is single-use.
        status, body, _ = s.call(s.lan_base, "POST", "/api/access/pair/status",
                                 {"pending_id": pending["pending_id"]})
        self.assertEqual(body["status"], "pending")
        self.assertNotIn("device_token", body)
        status, body, _ = s.call(
            s.lan_base, "POST", "/api/access/pair/request",
            {"code": issued["code"], "device_name": "phone2"})
        self.assertEqual(status, 403, body)
        status, listed, _ = s.call(s.admin_base, "POST",
                                   "/api/access/pair/pending", {})
        self.assertEqual([p["pending_id"] for p in listed["pending"]],
                         [pending["pending_id"]])
        status, _approved, _ = s.call(
            s.admin_base, "POST", "/api/access/pair/approve",
            {"pending_id": pending["pending_id"]})
        self.assertEqual(status, 200)
        status, claimed, headers = s.call(
            s.lan_base, "POST", "/api/access/pair/status",
            {"pending_id": pending["pending_id"]})
        self.assertEqual(claimed["status"], "approved")
        cred = claimed["device_token"]
        self.assertTrue(any("lantern_device=" in h
                            for h in headers.get_all("Set-Cookie") or []))
        # Token handed out exactly once.
        status, again, _ = s.call(s.lan_base, "POST", "/api/access/pair/status",
                                  {"pending_id": pending["pending_id"]})
        self.assertNotIn("device_token", again)
        auth = {"Authorization": f"Bearer {cred}"}
        status, session, _ = s.call(s.lan_base, "GET", "/api/access/session",
                                    headers=auth)
        self.assertEqual(session["role"], "paired-read")
        self.assertEqual(session["scopes"], ["read"])
        # Paired-read: read yes, write no, settings/admin no.
        status, listing, _ = s.call(s.lan_base, "GET", "/api/list?path=",
                                    headers=auth)
        self.assertEqual(status, 200, listing)
        status, body, _ = s.call(s.lan_base, "POST", "/api/mkdir",
                                 {"path": "", "name": "read-only"},
                                 headers=auth)
        self.assertEqual(status, 403, body)
        self.assertFalse((s.root / "read-only").exists())
        status, body, _ = s.call(s.lan_base, "GET", "/api/config", headers=auth)
        self.assertEqual(status, 403, body)
        # Terminal popup state: locked, full password configured.
        status, term, _ = s.call(s.lan_base, "GET", "/api/terminal/auth",
                                 headers=auth)
        self.assertEqual(status, 200)
        self.assertTrue(term["required"])
        self.assertFalse(term["authenticated"])
        self.assertTrue(term["configured"])
        self.assertEqual(term["accessRole"], "paired-read")
        # Unlock: wrong rejected, right grants full scopes for session.
        status, body, _ = s.call(s.lan_base, "POST", "/api/access/unlock",
                                 {"password": "wrong-pass"}, headers=auth)
        self.assertEqual(status, 403, body)
        status, unlocked, headers = s.call(
            s.lan_base, "POST", "/api/access/unlock",
            {"password": FULL_PW}, headers=auth)
        self.assertEqual(status, 200, unlocked)
        self.assertEqual(unlocked["role"], "paired-full")
        for scope in ("write", "terminal", "bot"):
            self.assertIn(scope, unlocked["scopes"])
        full = dict(auth)
        full["X-Lantern-Access-Session"] = unlocked["session_id"]
        status, body, _ = s.call(s.lan_base, "POST", "/api/mkdir",
                                 {"path": "", "name": "full-write"},
                                 headers=full)
        self.assertEqual(status, 200, body)
        self.assertTrue((s.root / "full-write").is_dir())
        # Relock drops back to read immediately.
        status, _body, _ = s.call(s.lan_base, "POST", "/api/access/relock",
                                  {}, headers=full)
        self.assertEqual(status, 200)
        status, body, _ = s.call(s.lan_base, "POST", "/api/mkdir",
                                 {"path": "", "name": "after-relock"},
                                 headers=full)
        self.assertEqual(status, 403, body)

    def test_reg_relay_lock_revoke_and_no_password(self):
        s = self.server
        cred, _cookies = s.pair_device("lock-phone")
        auth = {"Authorization": f"Bearer {cred}"}
        status, unlocked, _ = s.call(s.lan_base, "POST", "/api/access/unlock",
                                     {"password": FULL_PW}, headers=auth)
        self.assertEqual(status, 200, unlocked)
        full = dict(auth, **{"X-Lantern-Access-Session": unlocked["session_id"]})
        # Admin lock (full): grants die, read stays, unlock refused.
        status, locked, _ = s.call(s.admin_base, "POST", "/api/access/lock",
                                   {"engaged": True, "scope": "full"})
        self.assertEqual(status, 200, locked)
        status, body, _ = s.call(s.lan_base, "POST", "/api/mkdir",
                                 {"path": "", "name": "locked-write"},
                                 headers=full)
        self.assertEqual(status, 403, body)
        status, _listing, _ = s.call(s.lan_base, "GET", "/api/list?path=",
                                     headers=auth)
        self.assertEqual(status, 200)
        status, body, _ = s.call(s.lan_base, "POST", "/api/access/unlock",
                                 {"password": FULL_PW}, headers=auth)
        self.assertEqual(status, 403, body)
        # Admin (localhost) is never locked out.
        status, _listing, _ = s.call(s.admin_base, "GET", "/api/list?path=")
        self.assertEqual(status, 200)
        status, _unlocked, _ = s.call(s.admin_base, "POST", "/api/access/lock",
                                      {"engaged": False, "scope": "full"})
        self.assertEqual(status, 200)
        # Revoke kills the device token immediately.
        status, session, _ = s.call(s.lan_base, "GET", "/api/access/session",
                                    headers=auth)
        status, revoked, _ = s.call(s.admin_base, "POST", "/api/access/revoke",
                                    {"token_id": session["token_id"]})
        self.assertEqual(status, 200, revoked)
        status, body, _ = s.call(s.lan_base, "GET", "/api/list?path=",
                                 headers=auth)
        self.assertEqual(status, 401, body)
        # No full password configured => full locked (read still pairs).
        status, cleared, _ = s.call(s.admin_base, "POST",
                                    "/api/access/set-password", {"password": ""})
        self.assertEqual(status, 200, cleared)
        self.assertFalse(cleared["full_password_configured"])
        cred2, _c = s.pair_device("nopw-phone")
        auth2 = {"Authorization": f"Bearer {cred2}"}
        status, body, _ = s.call(s.lan_base, "POST", "/api/access/unlock",
                                 {"password": FULL_PW}, headers=auth2)
        self.assertEqual(status, 403, body)
        status, _listing, _ = s.call(s.lan_base, "GET", "/api/list?path=",
                                     headers=auth2)
        self.assertEqual(status, 200)
        # Admin sets a new full password: only the Argon2id hash in YAML.
        status, setpw, _ = s.call(s.admin_base, "POST",
                                  "/api/access/set-password",
                                  {"password": "new-full-pass-9"})
        self.assertEqual(status, 200, setpw)
        self.assertTrue(setpw["full_password_configured"])
        yaml_text = s.config.read_text(encoding="utf-8")
        self.assertIn("argon2id$", yaml_text)
        self.assertNotIn("new-full-pass-9", yaml_text)
        status, unlocked, _ = s.call(s.lan_base, "POST", "/api/access/unlock",
                                     {"password": "new-full-pass-9"},
                                     headers=auth2)
        self.assertEqual(status, 200, unlocked)
        # Restore the fixture password for other tests.
        s.call(s.admin_base, "POST", "/api/access/set-password",
               {"password": FULL_PW})

    def test_reg_relay_ws_scope_gates(self):
        s = self.server
        cred, cookies = s.pair_device("ws-phone")
        # Establish the access session cookie the WS will carry.
        status, _session, headers = s.call(
            s.lan_base, "GET", "/api/access/session",
            headers={"Cookie": cookies})
        self.assertEqual(status, 200)
        jar = {}
        for header in (headers.get_all("Set-Cookie") or []):
            pair = header.split(";", 1)[0]
            jar[pair.split("=", 1)[0]] = pair
        for pair in cookies.split("; "):
            if pair:
                jar.setdefault(pair.split("=", 1)[0], pair)
        cookie_header = "; ".join(jar.values())
        ws = WsClient(s.ws_host, s.ws_port, cookie=cookie_header)
        try:
            self.assertIn("101", ws.status_line)
            auth_msg = ws.wait_type({"terminal_auth"})
            self.assertTrue(auth_msg["required"], auth_msg)
            self.assertEqual(auth_msg["accessRole"], "paired-read")
            # Paired-read: terminal + bot locked, SCM read allowed.
            ws.send({"type": "terminal_create", "terminalId": "t-reg",
                     "title": "T", "cwd": "", "cols": 80, "rows": 24})
            err = ws.wait_type({"terminal_error"})
            self.assertEqual(err.get("code"), "terminal_auth_required", err)
            ws.send({"type": "chat_sync", "separateHistory": True})
            err = ws.wait_type({"chat_error"})
            self.assertIn("locked", err["error"].lower())
            ws.send({"type": "scm_status", "cwd": "", "reqId": "r1"})
            scm = ws.wait_type({"scm_data"})
            self.assertEqual(scm["kind"], "status")
            # Unlock full (same session cookie) -> terminal opens on the
            # already-connected WS (per-message re-check).
            status, unlocked, _ = s.call(
                s.lan_base, "POST", "/api/access/unlock",
                {"password": FULL_PW}, headers={"Cookie": cookie_header})
            self.assertEqual(status, 200, unlocked)
            ws.send({"type": "terminal_create", "terminalId": "t-reg",
                     "title": "T", "cwd": "", "cols": 80, "rows": 24})
            created = ws.wait_type({"terminal_created", "terminal_list"})
            self.assertIn(created["type"], ("terminal_created", "terminal_list"))
            ws.send({"type": "terminal_kill", "terminalId": "t-reg"})
        finally:
            ws.close()


@unittest.skipUnless(os.environ.get("LANTERN_E2E") == "1", "set LANTERN_E2E=1")
class RelayWiringBrowserE2E(unittest.TestCase):
    """Scripted real-user pass: admin issues code in Workspace panel,
    phone pairs on /pair, admin approves, phone reads, then unlocks
    full in the existing terminal popup."""

    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright

        cls.server = RelayServer()
        cls.play = sync_playwright().start()
        try:
            cls.browser = cls.play.chromium.launch(
                headless=True,
                channel=os.environ.get("LANTERN_E2E_CHANNEL", "msedge"))
        except Exception:
            cls.browser = cls.play.chromium.launch(headless=True)

    @classmethod
    def tearDownClass(cls):
        try:
            cls.browser.close()
        except Exception:
            pass
        try:
            cls.play.stop()
        except Exception:
            pass
        cls.server.close()

    def test_reg_relay_pairing_ui_and_terminal_popup(self):
        s = self.server
        admin_ctx = self.browser.new_context(viewport={"width": 1280, "height": 800})
        self.addCleanup(admin_ctx.close)
        admin = admin_ctx.new_page()
        admin.set_default_timeout(20000)
        admin.on("dialog", lambda d: d.accept())
        admin.goto(s.admin_base + "/", wait_until="domcontentloaded")
        admin.wait_for_function("() => Boolean(window.LanternDashboard && window.LanternWorkspace)")
        admin.evaluate("() => window.LanternWorkspace.openAccess()")
        admin.wait_for_selector("#accessIssueBtn")
        self.assertIn("admin", admin.locator("#accessRole").inner_text())
        admin.locator("#accessIssueBtn").click()
        admin.wait_for_function(
            "() => /Code: [A-Z0-9]+/.test(document.getElementById('accessCode')?.textContent || '')")
        code = re.search(r"Code: ([A-Z0-9]+)",
                         admin.locator("#accessCode").inner_text()).group(1)

        phone_ctx = self.browser.new_context(
            viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
        self.addCleanup(phone_ctx.close)
        phone = phone_ctx.new_page()
        phone.set_default_timeout(20000)
        phone.goto(s.lan_base + "/", wait_until="domcontentloaded")
        phone.wait_for_selector("#pairCode")
        phone.locator("#pairCode").fill(code)
        phone.locator("#pairName").fill("phone-e2e")
        phone.locator("#pairSubmit").click()
        phone.wait_for_function(
            "() => document.getElementById('pairStatus').textContent.includes('chờ')")

        admin.evaluate("() => window.LanternWorkspace.refreshAccess()")
        admin.wait_for_selector("[data-approve-pending]")
        admin.locator("[data-approve-pending]").first.click()
        phone.wait_for_function(
            "() => document.getElementById('pairStatus').textContent.includes('Đã pair')",
            timeout=20000)
        phone.locator("#pairStatus a").click()
        phone.wait_for_selector('.card[data-rel="alpha.txt"]', timeout=20000)
        # Paired-read shell: workspace panel shows the role.
        phone.evaluate("() => window.LanternWorkspace.openAccess()")
        phone.wait_for_selector("#accessUnlockBtn")
        self.assertIn("paired-read", phone.locator("#accessRole").inner_text())
        phone.keyboard.press("Escape")  # close the dashboard
        # Write is refused before unlock.
        denied = phone.evaluate(
            """async () => {
              const r = await fetch('/api/mkdir', {method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({path: '', name: 'phone-denied'})});
              return r.status;
            }""")
        self.assertEqual(denied, 403)
        # Existing terminal popup takes the full password.
        phone.locator(".terminal-btn").first.click()
        phone.wait_for_selector("#lxTermAuth:not(.hidden)", timeout=20000)
        phone.locator("#lxTermPassword").fill(FULL_PW)
        phone.locator("#lxTermAuthSubmit").click()
        phone.wait_for_function(
            "() => document.getElementById('lxTermAuth')?.classList.contains('hidden')",
            timeout=20000)
        allowed = phone.evaluate(
            """async () => {
              const r = await fetch('/api/mkdir', {method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({path: '', name: 'phone-full'})});
              return r.status;
            }""")
        self.assertEqual(allowed, 200)
        self.assertTrue((s.root / "phone-full").is_dir())


if __name__ == "__main__":
    unittest.main()
