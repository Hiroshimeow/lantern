"""WebSocket tunnel through machine A to a fake machine B (raw upgrade + echo)."""
from __future__ import annotations

import base64
import hashlib
import socket
import socketserver
import tempfile
import threading
import unittest
from pathlib import Path

from lantern.config import AppConfig
from lantern.http.server import Handler, LanternHTTPServer
from lantern.machines.registry import MachineRegistry
from tests.test_file_mutation_http import _MutationApp

GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


class _FakeB(socketserver.BaseRequestHandler):
    last_request = ""
    refuse = False

    def handle(self):
        data = b""
        while b"\r\n\r\n" not in data:
            piece = self.request.recv(4096)
            if not piece:
                return
            data += piece
        text = data.decode("latin-1")
        type(self).last_request = text
        if type(self).refuse:
            self.request.sendall(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n")
            return
        key = [l.split(":", 1)[1].strip() for l in text.split("\r\n") if l.lower().startswith("sec-websocket-key")][0]
        accept = base64.b64encode(hashlib.sha1((key + GUID).encode()).digest()).decode()
        self.request.sendall(("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                              f"Sec-WebSocket-Accept: {accept}\r\n\r\n").encode())
        while True:
            chunk = self.request.recv(4096)
            if not chunk:
                return
            self.request.sendall(chunk.upper())


class _TCP(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


class ProxyWebSocketTests(unittest.TestCase):
    def setUp(self):
        _FakeB.refuse = False
        self.b = _TCP(("127.0.0.1", 0), _FakeB)
        threading.Thread(target=self.b.serve_forever, daemon=True).start()
        self.temp = tempfile.TemporaryDirectory()
        base = Path(self.temp.name); (base / "root").mkdir()
        cfg = AppConfig(root=base / "root", port=0, host="127.0.0.1", title="A", cache_dir=base / "cache",
                        config_path=base / "config.yaml", terminal_enabled=False)
        self.app = _MutationApp(cfg)
        self.app.machines = MachineRegistry(base / "m.json", allow_loopback=True)
        self.burl = "http://127.0.0.1:%d" % self.b.server_address[1]
        self.mid = self.app.machines.add("B", self.burl)["id"]
        self.app.machines.mark_paired(self.mid, token="B-TOKEN", fingerprint="f", device_id="d")
        self.a = LanternHTTPServer(("127.0.0.1", 0), Handler, self.app)
        threading.Thread(target=self.a.serve_forever, daemon=True).start()
        self.port = self.a.server_address[1]

    def tearDown(self):
        for s in (self.a, self.b):
            s.shutdown(); s.server_close()
        self.temp.cleanup()

    def handshake(self, path, extra="", auth="USER-TOKEN"):
        sock = socket.create_connection(("127.0.0.1", self.port), timeout=5)
        key = base64.b64encode(b"0123456789abcdef").decode()
        sock.sendall((f"GET {path} HTTP/1.1\r\nHost: localhost\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                      f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\nOrigin: https://lantern.hcu-lab.me\r\n"
                      f"Cookie: lantern_device=USER-A; m_{self.mid}__lantern_access_session=SB\r\n"
                      f"Authorization: Bearer {auth}\r\n{extra}\r\n").encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            piece = sock.recv(4096)
            if not piece:
                break
            buf += piece
        return sock, buf

    def test_handshake_is_rebuilt_and_bytes_flow_both_ways(self):
        sock, head = self.handshake(f"/m/{self.mid}/ws?v=2")
        self.assertTrue(head.startswith(b"HTTP/1.1 101"), head)
        self.assertIn(b"Sec-WebSocket-Accept", head)
        seen = _FakeB.last_request
        self.assertTrue(seen.startswith("GET /ws?v=2 HTTP/1.1"))
        self.assertIn("Authorization: Bearer B-TOKEN", seen)
        self.assertIn(f"Origin: {self.burl}", seen)
        self.assertNotIn("X-Lantern-Via:", seen)       # the user is admin on this machine
        self.assertIn("Cookie: lantern_access_session=SB", seen)
        for leaked in ("USER-TOKEN", "USER-A", "hcu-lab.me"):
            self.assertNotIn(leaked, seen)
        sock.sendall(b"hello tunnel")
        self.assertEqual(sock.recv(64), b"HELLO TUNNEL")
        sock.sendall(b"again")
        self.assertEqual(sock.recv(64), b"AGAIN")
        sock.close()

    def test_relayed_user_is_announced_to_the_target(self):
        from tests.test_relay_access import make_controller, pair_device
        self.app.access = make_controller()
        token = pair_device(self.app.access)
        sock, head = self.handshake(f"/m/{self.mid}/ws", "X-Lantern-Via: x\r\n", auth=token)
        sock.close()
        self.assertIn(b" 101 ", head[:20])
        self.assertIn("X-Lantern-Via: hostdev1", _FakeB.last_request)

    def test_refused_by_target_is_reported_not_upgraded(self):
        _FakeB.refuse = True
        sock, head = self.handshake(f"/m/{self.mid}/ws")
        self.assertTrue(head.startswith(b"HTTP/1.0 403") or head.startswith(b"HTTP/1.1 403"), head[:40])
        sock.close()

    def test_bad_handshake_and_unknown_machine(self):
        sock = socket.create_connection(("127.0.0.1", self.port), timeout=5)
        sock.sendall(f"GET /m/{self.mid}/ws HTTP/1.1\r\nHost: localhost\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n\r\n".encode())
        self.assertIn(b" 400 ", sock.recv(200)[:20] + b" ")
        sock.close()
        sock, head = self.handshake("/m/nope/ws")
        self.assertIn(b" 404", head[:20]); sock.close()


if __name__ == "__main__":
    unittest.main()
