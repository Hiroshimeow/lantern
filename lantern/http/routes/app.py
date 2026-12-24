import os
import platform
import ssl
from typing import Any, Dict

from lantern.config import (APP_NAME, config_to_dict, normalize_animation, normalize_conflict, normalize_fit, normalize_page_limit, normalize_sort, normalize_view, write_config_file)
from lantern.media import HAS_PIL, FFMPEG, FFPROBE
from lantern.system_telemetry import get_system_telemetry


class AppRoutes:
    def api_terminal_auth(self) -> None:
        access = self.app.terminal_access
        if access is None:
            self.send_json(503, {"error": "Terminal auth is not ready"})
            return
        ip = self.client_address[0]
        is_local = access.is_local(ip) if hasattr(access, "is_local") else False
        lan_sessions = access.active_lan_sessions() if hasattr(access, "active_lan_sessions") else 0
        lan_locked = bool(getattr(access, "lan_locked", False))
        info = self._access_session_info() if hasattr(self, "_access_session_info") else {}
        is_admin = info.get("role", "admin") == "admin"
        scopes = info.get("scopes") or []
        authenticated = (access.permitted(ip, self.headers.get("Cookie", ""))
                         if is_admin else "terminal" in scopes)
        self.send_bytes(200, self.app.files.json_dumps({
            "required": access.required(ip) if is_admin else not authenticated,
            "authenticated": authenticated,
            "configured": (access.configured if is_admin
                           else bool(info.get("full_password_configured"))),
            "isLocal": is_local,
            "lanSessions": lan_sessions if is_local else 0,
            "lanLocked": lan_locked,
            "accessRole": info.get("role", "admin"),
            "accessScopes": scopes,
            "fullPasswordConfigured": bool(info.get("full_password_configured")),
            "accessLockEngaged": bool(info.get("lock_engaged")),
        }).encode("utf-8"), "application/json; charset=utf-8", {"Cache-Control": "no-store"})

    def api_terminal_login(self) -> None:
        access = self.app.terminal_access
        if access is None:
            self.send_json(503, {"error": "Terminal auth is not ready"}); return
        if not self.headers.get("Content-Type", "").lower().startswith("application/json"):
            self.send_json(415, {"error": "JSON required"}); return
        data = self.read_json(max_bytes=4096)
        code, token = access.login(self.client_address[0], data.get("password"))
        if code != 200:
            message = (
                "LAN access is locked by the localhost host" if code == 403 else
                "Set a Terminal password on the Lantern host first" if code == 503 else
                "Too many attempts. Try again in five minutes." if code == 429 else
                "Incorrect password"
            )
            self.send_json(code, {"error": message}); return
        if hasattr(self.app.ws, "notify_local_auth_state"):
            self.app.ws.notify_local_auth_state(access)
        secure = self.headers.get("X-Forwarded-Proto", "").lower() == "https"
        self.send_bytes(200, b'{"ok":true}', "application/json; charset=utf-8", {
            "Set-Cookie": access.cookie_header(token, secure=secure),
            "Cache-Control": "no-store",
        })

    def api_terminal_logout(self) -> None:
        access = self.app.terminal_access
        if access is None:
            self.send_json(503, {"error": "Terminal auth is not ready"}); return
        ip = self.client_address[0]
        is_local = access.is_local(ip) if hasattr(access, "is_local") else False
        try:
            data = self.read_json(max_bytes=4096) if int(self.headers.get("Content-Length") or 0) > 0 else {}
        except Exception:
            data = {}
        if is_local and hasattr(access, "revoke_all_lan"):
            hard_lock = data.get("hardLock") if isinstance(data, dict) and "hardLock" in data else None
            if hard_lock is True and not getattr(access, "configured", False):
                revoked = access.revoke_all_lan(hard_lock=True)
                if hasattr(self.app.ws, "close_lan_peers"):
                    self.app.ws.close_lan_peers(access)
                if hasattr(self.app.ws, "notify_local_auth_state"):
                    self.app.ws.notify_local_auth_state(access)
                self.send_json(409, {
                    "ok": False,
                    "error": "Chưa cấu hình mật khẩu Terminal (chạy python main.py --set-terminal-password). LAN đã bị khóa và không thể đăng nhập cho tới khi đặt mật khẩu hoặc Unlock.",
                    "isLocal": True,
                    "configured": False,
                    "revokedLanSessions": revoked,
                    "lanSessions": access.active_lan_sessions(),
                    "lanLocked": True,
                })
                return
            revoked = access.revoke_all_lan(hard_lock=hard_lock)
            if hasattr(self.app.ws, "close_lan_peers"):
                self.app.ws.close_lan_peers(access)
            if hasattr(self.app.ws, "notify_local_auth_state"):
                self.app.ws.notify_local_auth_state(access)
            payload = self.app.files.json_dumps({
                "ok": True,
                "isLocal": True,
                "configured": bool(getattr(access, "configured", True)),
                "revokedLanSessions": revoked,
                "lanSessions": access.active_lan_sessions(),
                "lanLocked": bool(getattr(access, "lan_locked", False)),
            }).encode("utf-8")
            self.send_bytes(200, payload, "application/json; charset=utf-8", {
                "Cache-Control": "no-store",
            })
            return

        token = access.cookie_token(self.headers.get("Cookie", ""))
        access.logout(token)
        self.app.ws.close_token(token)
        if hasattr(self.app.ws, "notify_local_auth_state"):
            self.app.ws.notify_local_auth_state(access)
        secure = self.headers.get("X-Forwarded-Proto", "").lower() == "https"
        self.send_bytes(200, b'{"ok":true}', "application/json; charset=utf-8", {
            "Set-Cookie": access.clear_cookie(secure=secure),
            "Cache-Control": "no-store",
        })

    def api_sysstats(self) -> None:
        self.send_bytes(
            200,
            self.app.files.json_dumps(get_system_telemetry()).encode("utf-8"),
            "application/json; charset=utf-8",
            {"Cache-Control": "no-store"},
        )

    def api_info(self) -> None:
        info = self._access_session_info() if hasattr(self, "_access_session_info") else {}
        is_admin = info.get("role", "admin") == "admin"
        data = {
            "app": APP_NAME,
            # Paired-read gets the root name, not host filesystem paths.
            "root": " | ".join(str(r) for r in self.app.files.roots.roots) if is_admin else ("Roots" if self.app.files.roots.multi else self.app.config.root.name),
            "platform": platform.platform(),
            "pillow": HAS_PIL,
            "ffmpeg": bool(FFMPEG),
            "ffprobe": bool(FFPROBE),
            "config": str(self.app.config.config_path) if is_admin else "",
            "defaults": {
                "default_sort": self.app.config.default_sort,
                "default_view": self.app.config.default_view,
                "page_limit": self.app.config.page_limit,
                "folders_first": self.app.config.folders_first,
                "search_debounce_ms": self.app.config.search_debounce_ms,
                "terminal_enabled": self.app.config.terminal_enabled,
                "terminal_max_buffer_chars": self.app.config.terminal_max_buffer_chars,
                "terminal_start_height_px": self.app.config.terminal_start_height_px,
                "terminal_mobile_extra_keys": self.app.config.terminal_mobile_extra_keys,
                "thumb_fit": self.app.config.thumb_fit,
                "folder_preview_enabled": self.app.config.folder_preview_enabled,
                "folder_preview_animation": self.app.config.folder_preview_animation,
                "upload_parallel": self.app.config.upload_parallel,
                "upload_conflict": self.app.config.upload_conflict,
            },
            "terminal": {
                "enabled": self.app.config.terminal_enabled,
                "transport": "websocket",
                "renderer": "xterm.js",
                "pty": "conpty" if os.name == "nt" else "pty",
            },
            "plugin": {
                "enabled": self.app.files.plugin_enabled(),
                "config": str(self.app.files.plugin_config_path()) if is_admin else "",
            },
        }
        self.send_json(200, data)

    # --- Settings auto-update (REG-SETTINGS-AUTO-UPDATE) ---
    def _update_via_tunnel(self) -> bool:
        """A configured tunnel hostname is this machine's own address: the owner
        guards it in front (Cloudflare Zero Trust), so it counts like localhost."""
        return bool(getattr(self, "_tunnel_host", lambda: False)())

    def _update_loopback_authority(self) -> bool:
        from lantern import updater
        return self._update_via_tunnel() or updater.is_loopback_host_authority(self.headers.get("Host"))

    def _update_has_proxy_forwarding_headers(self) -> bool:
        """Fail closed on forwarding metadata; values are never trusted.

        Header presence counts even when the value is empty/whitespace-only.
        Host/proto/port are included because proxies commonly rewrite request
        authority and transport metadata alongside client-address headers.
        The configured tunnel always adds them, and is treated as localhost.
        """
        if self._update_via_tunnel():
            return False
        names = (
            "X-Forwarded-For", "X-Real-IP", "Forwarded",
            "X-Forwarded-Host", "X-Forwarded-Proto", "X-Forwarded-Port",
        )
        return any(name in self.headers for name in names)

    def _update_origin_refusal(self, origin: str) -> str:
        """Say why the same-origin check failed; the check itself never relaxes.

        The G6 relay (/m/...) drops the browser Origin and rewrites Host, so
        the target never sees a same-origin POST. That cannot be verified here,
        so it stays refused and points at direct, authenticated access.
        (A present but wrong Origin, including https behind a TLS proxy, is
        already refused earlier by the server's POST Origin gate.)
        """
        via_relay = (not origin) and (self._relayed()
                                      or (self.headers.get("Authorization") or "").lower().startswith("bearer "))
        if via_relay:
            return ("Update cannot be verified through another Lantern (relay). "
                    "Open this machine at its own address and update from there.")
        return "Update requires a same-origin browser request (Origin header)."

    def _update_authorized(self):
        """(ok, reason). Origin required + same-origin for POST update
        actions; LAN IP alone is not auth (see updater.authorized_update)."""
        from lantern import updater
        import urllib.parse as _up
        origin = (self.headers.get("Origin") or "").strip()
        host = (self.headers.get("Host") or "").strip().lower()
        parsed = _up.urlsplit(origin)
        request_scheme = "https" if isinstance(self.connection, ssl.SSLSocket) else "http"
        schemes =("http", "https") if self._update_via_tunnel() else (request_scheme,)
        if (not origin or parsed.scheme not in schemes
                or parsed.netloc.lower() != host):
            return False, self._update_origin_refusal(origin)
        if not self._update_has_proxy_forwarding_headers():
            # Paired-full unlock grant carries the update scope.
            info = self._access_session_info() if hasattr(self, "_access_session_info") else {}
            if "update" in (info.get("scopes") or []):
                return True, ""
        return updater.authorized_update(
            self.client_address[0], getattr(self.app, "terminal_access", None),
            self.headers.get("Cookie", ""),
            self.headers.get("X-Lantern-Update-Token", ""),
            forwarded_headers=self._update_has_proxy_forwarding_headers(),
            loopback_host_authority=self._update_loopback_authority())

    def _update_status_payload(self, fetch=False):
        from lantern import updater
        data = updater.status(fetch=fetch)
        ok, reason = updater.authorized_update(
            self.client_address[0], getattr(self.app, "terminal_access", None),
            self.headers.get("Cookie", ""),
            self.headers.get("X-Lantern-Update-Token", ""),
            forwarded_headers=self._update_has_proxy_forwarding_headers(),
            loopback_host_authority=self._update_loopback_authority())
        if not ok and not self._update_has_proxy_forwarding_headers():
            info = self._access_session_info() if hasattr(self, "_access_session_info") else {}
            if "update" in (info.get("scopes") or []):
                ok, reason = True, ""
        data["can_update"] = ok
        data["update_auth_reason"] = "" if ok else reason
        try:
            import json as _json
            sf = self.app.config.cache_dir / "lantern-update-status.json"
            if sf.exists():
                saved = _json.loads(sf.read_text(encoding="utf-8", errors="replace") or "{}")
                if isinstance(saved, dict) and saved.get("phase"):
                    # Helper-written restart state wins while restarting/failed,
                    # and a done state matching current HEAD stays visible.
                    if saved.get("phase") in ("restarting", "failed") or saved.get("new_head") == data.get("head"):
                        data["state"] = {**data.get("state", {}), **saved}
        except Exception:
            pass
        return data

    def api_update_status(self) -> None:
        self.send_json(200, self._update_status_payload(fetch=False))

    def api_update_check(self) -> None:
        ok, reason = self._update_authorized()
        if not ok:
            self.send_json(403, {"ok": False, "error": reason}); return
        self.send_json(200, self._update_status_payload(fetch=True))

    def api_update_apply(self) -> None:
        import json as _json, os as _os, subprocess as _sp, sys as _sys, threading as _th
        from lantern import updater
        ok, reason = self._update_authorized()
        if not ok:
            self.send_json(403, {"ok": False, "error": reason}); return
        repo = updater.repo_dir()
        cache_dir = self.app.config.cache_dir
        cache_dir.mkdir(parents=True, exist_ok=True)
        status_file = cache_dir / "lantern-update-status.json"
        port = self.app.config.port
        server = self.server

        def restart(new_head, prev_head):
            if new_head == prev_head:
                return True, "already running this version; no restart needed"
            plan = {
                "old_pid": _os.getpid(), "prev_head": prev_head, "new_head": new_head,
                "argv": [_sys.executable, str(repo / "main.py")] + list(_sys.argv[1:]),
                "cwd": str(repo), "repo": str(repo),
                "health_url": f"http://127.0.0.1:{port}/api/update/status",
                "status_file": str(status_file),
                "lock_path": str(updater.lock_path(repo)),
                "uv_cmd": updater._uv_cmd(repo),
            }
            plan_file = cache_dir / "lantern-update-plan.json"
            plan_file.write_text(_json.dumps(plan), encoding="utf-8")
            env = dict(_os.environ); env.pop("PYTHONHOME", None); env.pop("PYTHONPATH", None)
            kwargs = {"cwd": str(repo), "env": env, "stdout": _sp.DEVNULL,
                      "stderr": _sp.DEVNULL, "stdin": _sp.DEVNULL}
            if _os.name == "nt":
                kwargs["creationflags"] = 0x00000008 | 0x00000200
            else:
                kwargs["start_new_session"] = True
            _sp.Popen([_sys.executable, "-m", "lantern.update_helper", str(plan_file)], **kwargs)
            # Response goes out first; helper waits for this process to exit,
            # starts the new server, health-checks, rolls back on failure.
            _th.Timer(1.0, server.shutdown).start()
            return True, "restart helper spawned"

        result = updater.apply_update(repo, restart=restart, lock_transferred_on_restart=True)
        self.send_json(200 if result.get("ok") else 409, result)

    def api_config_get(self) -> None:
        self.send_json(200, config_to_dict(self.app.config))

    def api_config_post(self) -> None:
        data = self.read_json()
        changed: Dict[str, Any] = {}
        if "default_sort" in data:
            self.app.config.default_sort = normalize_sort(data.get("default_sort"))
            changed["default_sort"] = self.app.config.default_sort
        if "default_view" in data:
            self.app.config.default_view = normalize_view(data.get("default_view"))
            changed["default_view"] = self.app.config.default_view
        if "page_limit" in data:
            self.app.config.page_limit = normalize_page_limit(data.get("page_limit"))
            changed["page_limit"] = self.app.config.page_limit
        if "folders_first" in data:
            self.app.config.folders_first = bool(data.get("folders_first"))
            changed["folders_first"] = self.app.config.folders_first
        if "show_hidden" in data:
            self.app.config.show_hidden = bool(data.get("show_hidden"))
            changed["show_hidden"] = self.app.config.show_hidden
        if "show_system" in data:
            self.app.config.show_system = bool(data.get("show_system"))
            changed["show_system"] = self.app.config.show_system
        if "search_debounce_ms" in data:
            try:
                self.app.config.search_debounce_ms = max(100, min(int(data.get("search_debounce_ms")), 1500))
            except Exception:
                pass
            changed["search_debounce_ms"] = self.app.config.search_debounce_ms
        if "thumb_fit" in data:
            self.app.config.thumb_fit = normalize_fit(data.get("thumb_fit"))
            changed["thumb_fit"] = self.app.config.thumb_fit
        if "folder_preview_fit" in data:
            self.app.config.folder_preview_fit = normalize_fit(data.get("folder_preview_fit"))
            changed["folder_preview_fit"] = self.app.config.folder_preview_fit
        if "folder_preview_enabled" in data:
            self.app.config.folder_preview_enabled = bool(data.get("folder_preview_enabled"))
            changed["folder_preview_enabled"] = self.app.config.folder_preview_enabled
        if "folder_preview_animation" in data:
            self.app.config.folder_preview_animation = normalize_animation(data.get("folder_preview_animation"))
            changed["folder_preview_animation"] = self.app.config.folder_preview_animation
        if "upload_conflict" in data:
            self.app.config.upload_conflict = normalize_conflict(data.get("upload_conflict"))
            changed["upload_conflict"] = self.app.config.upload_conflict
        if "upload_parallel" in data:
            try:
                self.app.config.upload_parallel = max(1, min(int(data.get("upload_parallel") or 3), 8))
            except Exception:
                pass
            changed["upload_parallel"] = self.app.config.upload_parallel
        if changed:
            write_config_file(self.app.config)
        self.send_json(200, {"ok": True, "changed": changed})


    def api_lan_settings_get(self) -> None:
        access = self.app.terminal_access
        ip = self.client_address[0]
        is_local = bool(access and hasattr(access, "is_local") and access.is_local(ip))
        cfg = self.app.config
        bot_cfg = cfg.lantern_bot
        loc = bot_cfg.local_access
        lan = bot_cfg.lan_access
        lan_tools_mode = "full" if lan.is_full_tools else ("none" if lan.tools == ("none",) else ("code" if "edit" in lan.tools else "readonly"))
        self.send_json(200, {
            "ok": True,
            "isLocal": is_local,
            "lanLocked": bool(getattr(access, "lan_locked", False)),
            "passwordConfigured": bool(getattr(access, "configured", False)),
            "lanSessions": access.active_lan_sessions() if (access and is_local) else 0,
            "terminalEnabled": bool(cfg.terminal_enabled),
            "lanbotEnabled": bool(bot_cfg.enabled),
            "localSelection": {
                "provider": loc.provider or "",
                "model": loc.model or "",
                "lockProvider": bool(loc.lock_provider),
                "lockModel": bool(loc.lock_model),
            },
            "lanSelection": {
                "provider": lan.provider or "",
                "model": lan.model or "",
                "lockProvider": bool(lan.lock_provider),
                "lockModel": bool(lan.lock_model),
            },
            "lanToolsMode": lan_tools_mode,
        })

    def api_lan_settings_post(self) -> None:
        import dataclasses
        from lantern.bot_config import _TOOL_MODE_PRESETS
        access = self.app.terminal_access
        ip = self.client_address[0]
        is_local = bool(access and hasattr(access, "is_local") and access.is_local(ip))
        if not is_local:
            self.send_json(403, {"error": "Only localhost can modify LAN & Workspace Settings"})
            return
        data = self.read_json()
        cfg = self.app.config

        # 1. Password update (4-12 chars) or clear
        if "password" in data or data.get("clearPassword"):
            raw_pwd = "" if data.get("clearPassword") else str(data.get("password") or "").strip()
            if raw_pwd and (len(raw_pwd) < 4 or len(raw_pwd) > 12):
                self.send_json(400, {"error": "Mật khẩu LAN phải từ 4 đến 12 ký tự (Password must be 4-12 characters)."})
                return
            if access and hasattr(access, "set_password"):
                encoded = access.set_password(raw_pwd, cfg.config_path)
                cfg.terminal_password_hash = encoded

        # 2. LAN lock state
        if "lanLocked" in data and access and hasattr(access, "revoke_all_lan"):
            want_lock = bool(data.get("lanLocked"))
            access.revoke_all_lan(hard_lock=want_lock)
            if want_lock and hasattr(self.app.ws, "close_lan_peers"):
                self.app.ws.close_lan_peers(access)

        # 3. Terminal & Lanbot enable/disable switches
        if "terminalEnabled" in data:
            cfg.terminal_enabled = bool(data.get("terminalEnabled"))
        bot_cfg = cfg.lantern_bot
        next_enabled = bool(data["lanbotEnabled"]) if "lanbotEnabled" in data else bot_cfg.enabled

        # 4. Pinned Provider / Model for LAN (Localhost Keyholder is NEVER locked by LAN settings)
        loc = dataclasses.replace(bot_cfg.local_access, lock_provider=False, lock_model=False)
        if isinstance(data.get("localSelection"), dict):
            lsel = data["localSelection"]
            l_prov = str(lsel.get("provider") or "").strip()
            l_mod = str(lsel.get("model") or "").strip()
            if "/" in l_mod and not l_prov:
                l_prov, l_mod = l_mod.split("/", 1)
            loc = dataclasses.replace(loc, provider=l_prov, model=l_mod, lock_provider=False, lock_model=False)

        lan = bot_cfg.lan_access
        if isinstance(data.get("lanSelection"), dict):
            nsel = data["lanSelection"]
            n_prov = str(nsel.get("provider") or "").strip()
            n_mod = str(nsel.get("model") or "").strip()
            if "/" in n_mod and not n_prov:
                n_prov, n_mod = n_mod.split("/", 1)
            n_lock_m = bool(nsel.get("lockModel")) and bool(n_prov and n_mod)
            n_lock_p = (bool(nsel.get("lockProvider")) or n_lock_m) and bool(n_prov)
            lan = dataclasses.replace(lan, provider=n_prov, model=n_mod, lock_provider=n_lock_p, lock_model=n_lock_m)

        if "lanToolsMode" in data:
            tmode = str(data.get("lanToolsMode") or "readonly").strip().lower()
            preset = _TOOL_MODE_PRESETS.get(tmode, ("read", "grep", "find", "ls"))
            lan = dataclasses.replace(lan, tools=preset)

        cfg.lantern_bot = dataclasses.replace(bot_cfg, enabled=next_enabled, local_access=loc, lan_access=lan)
        if self.app.bot is not None and hasattr(self.app.bot, "update_bot_config"):
            self.app.bot.update_bot_config(cfg.lantern_bot)
        elif self.app.bot is not None:
            self.app.bot.bot_config = cfg.lantern_bot
            for b_inst in getattr(self.app.bot, "_all_bot_instances", lambda: [])():
                b_inst.bot_config = cfg.lantern_bot

        write_config_file(cfg)
        if access and hasattr(self.app.ws, "notify_local_auth_state"):
            self.app.ws.notify_local_auth_state(access)
        return self.api_lan_settings_get()
