import gzip
import json
import socketserver
import sys
import time
import urllib.parse
from typing import Any, Dict, Optional
from http.server import SimpleHTTPRequestHandler

from lantern.config import (MAX_JSON_BODY)
from lantern.filesystem import BadRequest
from lantern.ws import host_authority_allowed, same_origin, upgrade as upgrade_websocket

from lantern.http.routes.app import AppRoutes
from lantern.http.routes.chatbot import ChatbotRoutes
from lantern.http.routes.plugin import PluginRoutes
from lantern.http.routes.media import MediaRoutes
from lantern.http.routes.crop import CropRoutes
from lantern.http.routes.markdown import MarkdownRoutes
from lantern.http.routes.files import FilesRoutes
from lantern.http.routes.machines import MachinesRoutes


class LanternHTTPServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    allow_reuse_address = True
    daemon_threads = True
    request_queue_size = 64

    def __init__(self, server_address, handler, app):
        self.app = app
        super().__init__(server_address, handler)

    def handle_error(self, request, client_address):
        exc = sys.exc_info()[1]
        if isinstance(exc, (BrokenPipeError, ConnectionResetError, ConnectionAbortedError)):
            return
        super().handle_error(request, client_address)

    def server_close(self) -> None:
        """Close the application resources owned by this server exactly once."""
        try:
            super().server_close()
        finally:
            close = getattr(self.app, "close", None)
            if callable(close):
                close()


def tunnel_host(handler) -> bool:
    """A request for a configured public hostname, from the loopback tunnel process."""
    ctrl = getattr(getattr(handler, "app", None), "access", None)
    hosts = getattr(getattr(ctrl, "config", None), "tunnel_hosts", ())
    if not hosts:
        return False
    host = (handler.headers.get("Host") or "").strip().lower()
    host = host.rsplit(":", 1)[0] if host.count(":") == 1 else host
    try:
        import ipaddress
        loopback = ipaddress.ip_address(handler.client_address[0]).is_loopback
    except ValueError:
        loopback = False
    return loopback and host.rstrip(".") in hosts


def host_ok(handler) -> bool:
    """Host-authority gate; module level so it works on any handler-shaped object."""
    return host_authority_allowed(handler.headers.get("Host"), handler.client_address[0]) or tunnel_host(handler)


class Handler(
    AppRoutes,
    ChatbotRoutes,
    PluginRoutes,
    MediaRoutes,
    CropRoutes,
    MarkdownRoutes,
    FilesRoutes,
    MachinesRoutes,
    SimpleHTTPRequestHandler,
):
    @property
    def app(self):
        return self.server.app

    server_version = "Lantern/9.25"
    # Headers and body are separate writes; with Nagle the body of every small
    # response waits one round trip for the headers to be acknowledged.
    disable_nagle_algorithm = True

    def log_message(self, fmt: str, *args: Any) -> None:
        sys.stderr.write("[%s] %s - %s\n" % (time.strftime("%H:%M:%S"), self.address_string(), fmt % args))

    def end_headers(self) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        super().end_headers()

    def _accepts_gzip(self) -> bool:
        ae = (self.headers.get("Accept-Encoding") or "").strip()
        if not ae:
            return False
        gzip_q: Optional[float] = None
        star_q: Optional[float] = None
        for raw_part in ae.split(","):
            part = raw_part.strip()
            if not part:
                continue
            segs = [s.strip() for s in part.split(";")]
            coding = segs[0].lower()
            q = 1.0
            for param in segs[1:]:
                if param.lower().startswith("q="):
                    try:
                        q = float(param[2:].strip())
                    except ValueError:
                        q = 0.0
            if coding == "gzip":
                gzip_q = q
            elif coding == "*":
                star_q = q
        if gzip_q is not None:
            return gzip_q > 0.0
        if star_q is not None:
            return star_q > 0.0
        return False

    def _is_compressible_ctype(self, ctype: str) -> bool:
        low = (ctype or "").split(";", 1)[0].strip().lower()
        return low.startswith("text/") or low in {
            "application/json",
            "application/javascript",
            "application/x-javascript",
            "image/svg+xml",
        }

    def send_bytes(self, status: int, body: bytes, ctype: str = "text/html; charset=utf-8", extra: Optional[Dict[str, str]] = None) -> None:
        payload = body
        compressible = (
            status == 200
            and len(body) >= 1024
            and self._is_compressible_ctype(ctype)
            and not (extra and any(k.lower() == "content-encoding" for k in extra))
        )
        use_gzip = compressible and self._accepts_gzip()
        if use_gzip:
            compressed = gzip.compress(body, compresslevel=3)
            if len(compressed) < len(body):
                payload = compressed
            else:
                use_gzip = False
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        if use_gzip:
            self.send_header("Content-Encoding", "gzip")
        out_extra = dict(extra) if extra else {}
        # HTML/JSON must never be heuristically cached: a stale index page
        # pins old versioned assets and looks like 'nothing changed'.
        if ctype.split(';',1)[0].strip().lower() in ('text/html','application/json') and not any(k.lower()=='cache-control' for k in out_extra):
            out_extra['Cache-Control'] = 'no-store'
        if compressible:
            vary_key = next((k for k in out_extra if k.lower() == "vary"), None)
            if vary_key:
                existing_vary = [v.strip() for v in out_extra[vary_key].split(",") if v.strip()]
                if not any(v.lower() == "accept-encoding" for v in existing_vary):
                    existing_vary.append("Accept-Encoding")
                out_extra[vary_key] = ", ".join(existing_vary)
            else:
                out_extra["Vary"] = "Accept-Encoding"
        if use_gzip:
            etag_key = next((k for k in out_extra if k.lower() == "etag"), None)
            if etag_key and out_extra[etag_key].startswith('"'):
                out_extra[etag_key] = "W/" + out_extra[etag_key]
        self.send_header("Content-Length", str(len(payload)))
        for k, v in out_extra.items():
            self.send_header(k, v)
        for cookie in getattr(self, "_pending_cookies", []):
            self.send_header("Set-Cookie", cookie)
        self._pending_cookies = []
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(payload)

    def send_json(self, status: int, data: Dict[str, Any]) -> None:
        self.send_bytes(status, self.app.files.json_dumps(data).encode("utf-8"), "application/json; charset=utf-8")

    def content_length(self, *, max_bytes: Optional[int] = None) -> int:
        raw = self.headers.get("Content-Length") or "0"
        try:
            n = int(raw)
        except Exception:
            raise BadRequest("invalid Content-Length")
        if n < 0:
            raise BadRequest("invalid Content-Length")
        if max_bytes is not None and n > max_bytes:
            raise BadRequest(f"request body too large; max {self.app.files.size_fmt(max_bytes)}")
        return n

    def read_body_exact(self, n: int) -> bytes:
        data = self.rfile.read(n) if n else b""
        if len(data) != n:
            raise BadRequest("incomplete request body")
        return data

    def read_json(self, *, max_bytes: int = MAX_JSON_BODY) -> Dict[str, Any]:
        n = self.content_length(max_bytes=max_bytes)
        if n <= 0:
            return {}
        raw = self.read_body_exact(n)
        try:
            data = json.loads(raw.decode("utf-8", "replace"))
        except json.JSONDecodeError as e:
            raise BadRequest(f"invalid JSON: {e.msg}")
        if not isinstance(data, dict):
            raise BadRequest("JSON body must be an object")
        return data

    def serve_app_asset(self, url_path: str, query: str = "") -> None:
        root = self.app.static_dir
        rel = url_path[len("/static/"):].replace("\\", "/")
        target = (root / rel).resolve()
        try:
            target.relative_to(root)
        except ValueError:
            self.send_error(403, "invalid asset path"); return
        if not target.is_file():
            self.send_error(404, "asset not found"); return
        has_version = "v=" in (query or "")
        cc = "public, max-age=31536000, immutable" if has_version else "no-cache"
        return self.serve_static_file(target, cache_control=cc)


    # --- Relay access enforcement (pairing / paired-read / full) ---
    # Origin is classified from the direct TCP peer only; forwarding
    # headers are never consulted for privilege (spec 4A).
    def _queue_cookie(self, value: str) -> None:
        pending = getattr(self, "_pending_cookies", None)
        if pending is None:
            pending = self._pending_cookies = []
        pending.append(value)

    def _cookie_value(self, name: str) -> str:
        raw = self.headers.get("Cookie", "") or ""
        if len(raw) > 8192:
            return ""
        try:
            from http.cookies import SimpleCookie
            jar = SimpleCookie()
            jar.load(raw)
            item = jar.get(name)
            return item.value if item else ""
        except Exception:
            return ""

    def _device_credential(self) -> str:
        auth = (self.headers.get("Authorization") or "").strip()
        if auth.lower().startswith("bearer "):
            return auth[7:].strip()[:512]
        return self._cookie_value("lantern_device")[:512]

    def _access_session_cookie(self) -> str:
        header = (self.headers.get("X-Lantern-Access-Session") or "").strip()
        return (header or self._cookie_value("lantern_access_session"))[:512]

    def _cookie_flags(self) -> str:
        secure = "; Secure" if (self.headers.get("X-Forwarded-Proto", "").lower() == "https") else ""
        return f"; HttpOnly; SameSite=Lax; Path=/{secure}"

    def _queue_session_cookie(self, session_id: str) -> None:
        if session_id and session_id != self._access_session_cookie():
            self._queue_cookie(f"lantern_access_session={session_id}{self._cookie_flags()}")

    def _tunnel_host(self) -> bool:
        return tunnel_host(self)

    def _host_ok(self) -> bool:
        return host_ok(self)

    def _relayed(self) -> bool:
        """Request arrived through another Lantern's proxy (``X-Lantern-Via``).

        A proxied request is never local/Tailscale-admin on this machine: the
        TCP peer is the proxy, not the user.  The header can only *demote*
        (a forged one costs the sender access, never grants it), so it needs
        no signature.  Admin actions on this machine require going direct.

        A configured tunnel hostname (``relay.tunnel.hosts``) is *not* demoted:
        the owner puts access control in front of it (Cloudflare Zero Trust),
        so it behaves exactly like localhost on this machine.
        """
        return bool(self.headers.get("X-Lantern-Via"))

    def _access_session_info(self) -> dict:
        ctrl = getattr(self.app, "access", None)
        if ctrl is None:
            return {"role": "admin", "origin": "admin-local", "scopes": []}
        info = ctrl.session_info(self.client_address[0], self._device_credential(),
                                 self._access_session_cookie(), relay_frame=self._relayed())
        self._queue_session_cookie(str(info.get("session_id") or ""))
        return info

    def _access_gate(self, method: str, path: str) -> bool:
        ctrl = getattr(self.app, "access", None)
        if ctrl is None:
            return True
        decision = ctrl.authorize(method, path, self.client_address[0],
                                  token=self._device_credential(),
                                  session_id=self._access_session_cookie(),
                                  relay_frame=self._relayed())
        self._access_decision = decision
        self._queue_session_cookie(decision.session_id)
        if decision.allowed:
            return True
        if method in ("GET", "HEAD") and not path.startswith("/api/") \
                and decision.role == "unpaired":
            # Browser navigation by an unpaired device gets the pair
            # screen, never file content.
            self.serve_pair_page()
            return False
        self.send_json(decision.status, {
            "error": decision.reason or "access denied",
            "role": decision.role, "origin": decision.origin,
            "required": decision.required,
        })
        return False

    def serve_pair_page(self) -> None:
        target = self.app.static_dir / "pair.html"
        try:
            body = target.read_bytes()
        except OSError:
            self.send_error(404, "pair page not found"); return
        self.send_bytes(200, body, "text/html; charset=utf-8",
                        {"Cache-Control": "no-store"})

    def api_identity(self) -> None:
        ctrl = getattr(self.app, "access", None)
        info = self._access_session_info()
        device_id = ctrl.host_device_id if ctrl else ""
        from lantern.relay_access import fingerprint as _fp
        self.send_json(200, {
            "device_id": device_id,
            "fingerprint": _fp(device_id),
            "name": (ctrl.config.device_name if ctrl else "") or self.app.config.title,
            "title": self.app.config.title,
            "publish": bool(ctrl.config.publish) if ctrl else False,
            "role": info.get("role"), "origin": info.get("origin"),
            "scopes": info.get("scopes", []),
            "lock_engaged": info.get("lock_engaged", False),
            "lock_scope": info.get("lock_scope", "full"),
            "full_password_configured": info.get("full_password_configured", False),
            "pair_required": info.get("role") == "unpaired",
        })

    def api_access(self, method: str, path: str) -> None:
        ctrl = getattr(self.app, "access", None)
        if ctrl is None:
            self.send_json(503, {"error": "access controller not ready"}); return
        body = {}
        if method == "POST" and int(self.headers.get("Content-Length") or 0) > 0:
            body = self.read_json(max_bytes=65536)
        status, payload = ctrl.handle_api(
            method, path, self.client_address[0], body=body,
            token=self._device_credential(),
            session_id=self._access_session_cookie(),
            relay_frame=self._relayed())
        cred = payload.get("device_token") if isinstance(payload, dict) else None
        if cred:
            # 90-day device credential: HttpOnly cookie for the browser;
            # the body copy is handed out exactly once for API clients.
            self._queue_cookie(
                f"lantern_device={cred}; Max-Age={90 * 24 * 60 * 60}{self._cookie_flags()}")
        if isinstance(payload, dict) and payload.get("session_id"):
            self._queue_session_cookie(str(payload["session_id"]))
        self.send_json(status, payload)

    def do_HEAD(self) -> None:
        self.do_GET()

    def do_GET(self) -> None:
        try:
            if not host_ok(self):
                self.send_error(403, "Host authority is not allowed for this peer")
                return
            parsed = urllib.parse.urlsplit(self.path)
            if parsed.path == "/favicon.ico":
                self.send_response(204); self.end_headers(); return
            if parsed.path.startswith("/static/"):
                return self.serve_app_asset(parsed.path, parsed.query)
            if parsed.path == "/pair":
                return self.serve_pair_page()
            if parsed.path == "/ws":
                if self.app.terminal is None or self.app.scm is None or self.app.terminal_access is None:
                    self.send_error(503, "runtime not initialized"); return
                # Paired-read may upgrade so the terminal popup can take
                # the full password; per-message scope gates in ws.py
                # keep terminal/bot/scm locked until unlock. Unpaired
                # (or admin lock-all) never upgrades.
                info = self._access_session_info()
                if info.get("role") == "unpaired":
                    self.send_json(401, {"error": info.get("reason") or "pairing required",
                                         "role": "unpaired", "required": "read"})
                    return
                return upgrade_websocket(
                    self, self.app.ws, self.app.terminal, self.app.scm,
                    self.app.terminal_access, self.app.bot, self.app.pi_native,
                    access_controller=getattr(self.app, "access", None),
                    device_credential=self._device_credential(),
                    access_session_id=str(info.get("session_id") or self._access_session_cookie()),
                    relayed=self._relayed())
            if not self._access_gate("GET", parsed.path):
                return
            if parsed.path == "/api/identity":
                return self.api_identity()
            if parsed.path.startswith("/api/access/"):
                return self.api_access("GET", parsed.path)
            if parsed.path.startswith("/m/"):
                return self.proxy_machine("HEAD" if self.command == "HEAD" else "GET")
            if parsed.path == "/api/health":
                return self.api_health()
            if parsed.path == "/api/machines" or parsed.path.startswith("/api/machines/"):
                return self.api_machines_get(parsed.path)
            if parsed.path == "/api/terminal/auth":
                return self.api_terminal_auth()
            if parsed.path == "/api/info":
                return self.api_info()
            if parsed.path == "/api/sysstats":
                return self.api_sysstats()
            if parsed.path == "/api/update/status":
                return self.api_update_status()
            if parsed.path == "/api/config":
                return self.api_config_get()
            if parsed.path == "/api/lan-settings":
                return self.api_lan_settings_get()
            if parsed.path == "/api/list":
                return self.api_list(parsed.query)
            if parsed.path == "/api/tree":
                return self.api_tree(parsed.query)
            if parsed.path == "/api/properties":
                return self.api_properties(parsed.query)
            if parsed.path == "/api/operations":
                return self.api_operations(parsed.query)
            if parsed.path == "/api/upload/check":
                return self.api_upload_check(parsed.query)
            if parsed.path == "/api/upload/status":
                return self.api_upload_status(parsed.query)
            if parsed.path == "/api/image/version":
                return self.api_image_version(parsed.query)
            if parsed.path == "/api/thumb":
                return self.api_thumb(parsed.query)
            if parsed.path == "/api/folder_preview":
                return self.api_folder_preview(parsed.query)
            if parsed.path == "/api/video_info":
                return self.api_video_info(parsed.query)
            if parsed.path == "/api/subtitle":
                return self.api_subtitle(parsed.query)
            if parsed.path == "/api/work":
                return self.api_work_get(parsed.query)
            if parsed.path == "/api/md/document":
                return self.api_md_document(parsed.query)
            if parsed.path == "/api/md/versions":
                return self.api_md_versions(parsed.query)
            if parsed.path == "/api/md/status":
                return self.api_md_status(parsed.query)
            if parsed.path == "/api/md/image-audit":
                return self.api_md_image_audit(parsed.query)
            if parsed.path == "/api/plugin/info":
                return self.api_plugin_info()
            if parsed.path in ("/api/plugin/preview", "/api/preview"):
                return self.api_plugin_preview(parsed.query)
            if parsed.path in ("/chat", "/lanbot"):
                return self.serve_standalone_chat(parsed.query)
            if parsed.path == "/api/chatbot/export":
                return self.api_chatbot_export(parsed.query)
            if parsed.path == "/api/chatbot/subagent-transcript":
                return self.api_chatbot_subagent_transcript(parsed.query)
            if parsed.path == "/api/chatbot/file-index":
                return self.api_chatbot_file_index(parsed.query)
            if parsed.path == "/api/chatbot/commands":
                return self.api_chatbot_commands()
            if parsed.path == "/api/chatbot/prefs":
                return self.api_chatbot_prefs_get()
            if parsed.path == "/api/chatbot/tool-output":
                return self.api_chatbot_tool_output(parsed.query)

            target = self.app.files.safe_join(parsed.path)
            qs = urllib.parse.parse_qs(parsed.query)
            if "edit" in qs:
                return self.serve_editor(target)
            if target.is_dir():
                return self.serve_directory(target)
            if target.is_file():
                if "download" in qs:
                    return self.serve_static_file(target, download=True)
                return self.serve_file(target)
            self.send_error(404, "Not found")
        except BadRequest as e:
            self.send_json(400, {"error": str(e)})
        except PermissionError as e:
            self.send_error(403, str(e))
        except BrokenPipeError:
            return
        except Exception as e:
            self.send_error(500, f"Server error: {e}")

    def do_POST(self) -> None:
        try:
            if not host_ok(self):
                self.send_error(403, "Host authority is not allowed for this peer")
                return
            if self.headers.get("Origin") and not same_origin(self):
                self.send_error(403, "POST Origin must match Host")
                return
            parsed = urllib.parse.urlsplit(self.path)
            route = parsed.path
            if not self._access_gate("POST", route):
                return
            if route.startswith("/api/access/"):
                return self.api_access("POST", route)
            if route.startswith("/m/"):
                return self.proxy_machine("POST")
            if route.startswith("/api/machines/"):
                return self.api_machines_post(route)
            if route == "/api/terminal/login": return self.api_terminal_login()
            if route == "/api/terminal/logout": return self.api_terminal_logout()
            if route == "/api/upload": return self.api_upload(parsed.query)
            if route == "/api/upload/chunk": return self.api_upload_chunk(parsed.query)
            if route == "/api/upload/complete": return self.api_upload_complete()
            if route == "/api/upload/abort": return self.api_upload_abort()
            if route == "/api/image/overwrite": return self.api_image_overwrite(parsed.query)
            if route == "/api/image/undo": return self.api_image_undo(parsed.query)
            if route == "/api/save": return self.api_save()
            if route == "/api/work/write": return self.api_work_write()
            if route == "/api/work/patch": return self.api_work_patch()
            if route == "/api/work/save": return self.api_work_save()
            if route == "/api/work/discard": return self.api_work_discard()
            if route == "/api/md/render": return self.api_md_render()
            if route == "/api/md/versions/restore": return self.api_md_version_restore()
            if route == "/api/md/cache": return self.api_md_cache()
            if route == "/api/md/image-audit/move-to-old": return self.api_md_image_move_to_old()
            if route == "/api/mkdir": return self.api_mkdir()
            if route == "/api/newfile": return self.api_newfile()
            if route == "/api/rename": return self.api_rename()
            if route == "/api/operations/copy": return self.api_operation_copy()
            if route == "/api/operations/move": return self.api_operation_move()
            if route == "/api/operations/pause": return self.api_operation_pause()
            if route == "/api/operations/resume": return self.api_operation_resume()
            if route == "/api/operations/cancel": return self.api_operation_cancel()
            if route == "/api/operations/retry": return self.api_operation_retry()
            if route == "/api/operations/resolve": return self.api_operation_resolve()
            if route == "/api/copy": return self.api_copy()
            if route == "/api/move": return self.api_move()
            if route == "/api/duplicate": return self.api_duplicate()
            if route == "/api/batch_rename": return self.api_batch_rename()
            if route == "/api/extract": return self.api_extract()
            if route == "/api/delete": return self.api_delete()
            if route == "/api/archive": return self.api_archive()
            if route == "/api/zip": return self.api_zip()
            if route == "/api/update/check": return self.api_update_check()
            if route == "/api/update/apply": return self.api_update_apply()
            if route == "/api/config": return self.api_config_post()
            if route == "/api/lan-settings": return self.api_lan_settings_post()
            if route == "/api/plugin/extensions": return self.api_plugin_extensions()
            if route in ("/api/chatbot/prefs", "/api/chatbot/settings"): return self.api_chatbot_prefs_post()
            if route == "/api/chatbot/upload": return self.api_chatbot_upload()
            if route == "/api/chatbot/reset": return self.api_chatbot_reset()
            self.send_error(404, "API not found")
        except BadRequest as e:
            self.send_json(400, {"error": str(e)})
        except PermissionError as e:
            self.send_json(403, {"error": str(e)})
        except Exception as e:
            self.send_json(500, {"error": str(e)})
