"""REG-RELAY-* host-side tests (spec lantern-relay-spec-20261217 §4A/3/4/11)."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from lantern.relay_access import (
    AccessController, AccessDenied, RelayAccessConfig, classify_origin,
    hash_full_password, required_scope, verify_full_password,
)

ADMIN = "127.0.0.1"
TAILSCALE = "100.96.221.75"
LAN = "192.168.1.50"
FAST_HASH = {"memory_cost": 8192, "time_cost": 1, "parallelism": 1}
PASSWORD = "correct horse battery staple"


class Clock:
    def __init__(self):
        self.now = 1_700_000_000.0

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


def make_controller(clock=None, *, password=None, state_path=None,
                    yaml_path=None, **config_kw):
    cfg = RelayAccessConfig(**config_kw)
    if password:
        cfg.full_password_hash = hash_full_password(password, **FAST_HASH)
    return AccessController(cfg, state_path=state_path, yaml_path=yaml_path,
                            host_device_id="hostdev1", clock=clock or Clock())


def pair_device(ctrl, peer=LAN, name="phone"):
    issued = ctrl.issue_pairing_code(ADMIN)
    pending = ctrl.request_pair(issued["code"], name, "client-pubkey-" + name)
    ctrl.approve_pair(ADMIN, pending["pending_id"])
    status = ctrl.pair_status(pending["pending_id"])
    assert status["status"] == "approved", status
    return status["device_token"]


class OriginTests(unittest.TestCase):
    def test_reg_relay_admin_classification(self):
        self.assertEqual(classify_origin("127.0.0.1"), "admin-local")
        self.assertEqual(classify_origin("::1"), "admin-local")
        self.assertEqual(classify_origin(TAILSCALE), "admin-tailscale")
        self.assertEqual(classify_origin("fd7a:115c:a1e0::1"), "admin-tailscale")
        self.assertEqual(classify_origin(LAN), "lan")
        self.assertEqual(classify_origin("8.8.8.8"), "lan")
        # Relay frames are never admin, even proxied from loopback.
        self.assertEqual(classify_origin(ADMIN, relay_frame=True), "relay")
        # Tailscale allowlist tightens admin.
        self.assertEqual(
            classify_origin(TAILSCALE, tailscale_ips=["100.64.0.9"]), "lan")
        self.assertEqual(
            classify_origin(TAILSCALE, tailscale_ips=[TAILSCALE]),
            "admin-tailscale")

    def test_reg_relay_admin_xff_never_consulted(self):
        # authorize() has no header input at all: a LAN peer claiming
        # X-Forwarded-For: 127.0.0.1 in the real handler still arrives
        # here as its TCP peer and is not admin.
        ctrl = make_controller()
        decision = ctrl.authorize("POST", "/api/access/pair/issue", LAN)
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.origin, "lan")


class PairingTests(unittest.TestCase):
    def test_pair_happy_path_and_single_use(self):
        ctrl = make_controller()
        token = pair_device(ctrl)
        info = ctrl.session_info(LAN, token)
        self.assertEqual(info["role"], "paired-read")
        self.assertEqual(info["scopes"], ["read"])

    def test_code_reuse_expired_and_wrong(self):
        clock = Clock()
        ctrl = make_controller(clock)
        issued = ctrl.issue_pairing_code(ADMIN)
        ctrl.request_pair(issued["code"], "phone", "pk")
        with self.assertRaises(AccessDenied):  # reuse
            ctrl.request_pair(issued["code"], "phone2", "pk2")
        issued2 = ctrl.issue_pairing_code(ADMIN, kind="manual")
        clock.advance(301)
        with self.assertRaises(AccessDenied):  # expired (5 min)
            ctrl.request_pair(issued2["code"], "phone", "pk")

    def test_five_wrong_codes_kill_outstanding_code(self):
        ctrl = make_controller()
        issued = ctrl.issue_pairing_code(ADMIN)
        for _ in range(5):
            with self.assertRaises(AccessDenied):
                ctrl.request_pair("ZZZZZZZZ", "attacker", "pk")
        with self.assertRaises(AccessDenied):  # correct code now dead
            ctrl.request_pair(issued["code"], "phone", "pk")

    def test_no_token_without_admin_approval(self):
        ctrl = make_controller()
        issued = ctrl.issue_pairing_code(ADMIN)
        pending = ctrl.request_pair(issued["code"], "phone", "pk")
        self.assertEqual(ctrl.pair_status(pending["pending_id"])["status"],
                         "pending")
        ctrl.reject_pair(ADMIN, pending["pending_id"])
        self.assertEqual(ctrl.pair_status(pending["pending_id"])["status"],
                         "rejected")
        self.assertEqual(ctrl.list_devices(ADMIN), [])

    def test_reg_admin_issue_code_only_admin(self):
        ctrl = make_controller(password=PASSWORD)
        token = pair_device(ctrl)
        for peer, relay in ((LAN, False), (LAN, True), (ADMIN, True)):
            with self.assertRaises(AccessDenied):
                ctrl.issue_pairing_code(peer, relay_frame=relay)
        # Even paired-full cannot issue codes / approve / revoke.
        info = ctrl.session_info(LAN, token)
        ctrl.unlock(LAN, token, info["session_id"], PASSWORD)
        status, _ = ctrl.handle_api("POST", "/api/access/pair/issue", LAN,
                                    body={}, token=token)
        self.assertEqual(status, 403)
        # Admin can issue + cancel; cancelled code is rejected.
        issued = ctrl.issue_pairing_code(TAILSCALE)
        self.assertTrue(ctrl.cancel_pairing_code(ADMIN, issued["code_id"])["cancelled"])
        with self.assertRaises(AccessDenied):
            ctrl.request_pair(issued["code"], "phone", "pk")


class TokenTests(unittest.TestCase):
    def test_token_hash_only_at_rest_and_90_day_sliding(self):
        clock = Clock()
        with tempfile.TemporaryDirectory() as td:
            state = Path(td) / "state.json"
            ctrl = make_controller(clock, state_path=state)
            token = pair_device(ctrl)
            raw = state.read_text()
            self.assertNotIn(token.split(".")[1], raw)
            clock.advance(89 * 86400)
            self.assertEqual(ctrl.session_info(LAN, token)["role"], "paired-read")
            clock.advance(89 * 86400)  # sliding renewal kept it alive
            self.assertEqual(ctrl.session_info(LAN, token)["role"], "paired-read")
            clock.advance(91 * 86400)  # unused past 90 days -> expired
            self.assertEqual(ctrl.session_info(LAN, token)["role"], "unpaired")

    def test_revoke_kills_session_other_device_unaffected(self):
        ctrl = make_controller()
        token_a = pair_device(ctrl, name="a")
        token_b = pair_device(ctrl, name="b")
        info_a = ctrl.session_info(LAN, token_a)
        ctrl.revoke_device(ADMIN, info_a["token_id"])
        self.assertEqual(ctrl.session_info(LAN, token_a, info_a["session_id"])["role"],
                         "unpaired")
        self.assertEqual(ctrl.session_info(LAN, token_b)["role"], "paired-read")
        ctrl.revoke_all(ADMIN)
        self.assertEqual(ctrl.session_info(LAN, token_b)["role"], "unpaired")


class PermissionTests(unittest.TestCase):
    def test_reg_relay_read(self):
        ctrl = make_controller(password=PASSWORD)
        token = pair_device(ctrl)
        for method, path in (("GET", "/api/list"), ("GET", "/api/thumb"),
                             ("GET", "/api/search"), ("GET", "/some/file.md")):
            self.assertTrue(ctrl.authorize(method, path, LAN, token=token).allowed,
                            (method, path))
        for method, path in (("POST", "/api/delete"), ("POST", "/api/upload"),
                             ("POST", "/api/save"), ("GET", "/ws"),
                             ("POST", "/api/chatbot/reset"),
                             ("POST", "/api/update/apply"),
                             ("GET", "/api/config"), ("GET", "/api/lan-settings"),
                             ("POST", "/api/access/lock")):
            d = ctrl.authorize(method, path, LAN, token=token)
            self.assertFalse(d.allowed, (method, path))
            self.assertEqual(d.status, 403)

    def test_unpaired_only_pair_screen(self):
        ctrl = make_controller()
        self.assertTrue(ctrl.authorize("GET", "/pair", LAN).allowed)
        self.assertTrue(ctrl.authorize("POST", "/api/access/pair/request", LAN).allowed)
        for path in ("/api/list", "/api/info", "/file.md"):
            d = ctrl.authorize("GET", path, LAN)
            self.assertFalse(d.allowed, path)
            self.assertEqual(d.status, 401)

    def test_reg_relay_full_pass_no_password_locks_full(self):
        ctrl = make_controller()  # yaml hash empty
        token = pair_device(ctrl)
        info = ctrl.session_info(LAN, token)
        with self.assertRaises(AccessDenied):
            ctrl.unlock(LAN, token, info["session_id"], "anything")
        self.assertFalse(ctrl.authorize("POST", "/api/delete", LAN, token=token).allowed)
        # Admin localhost/Tailscale is never locked.
        self.assertTrue(ctrl.authorize("POST", "/api/delete", ADMIN).allowed)
        self.assertTrue(ctrl.authorize("POST", "/api/delete", TAILSCALE).allowed)

    def test_reg_relay_full_pass_unlock(self):
        ctrl = make_controller(password=PASSWORD)
        token = pair_device(ctrl)
        info = ctrl.session_info(LAN, token)
        with self.assertRaises(AccessDenied):
            ctrl.unlock(LAN, token, info["session_id"], "wrong")
        grant = ctrl.unlock(LAN, token, info["session_id"], PASSWORD)
        self.assertEqual(grant["role"], "paired-full")
        sid = info["session_id"]
        for method, path in (("POST", "/api/delete"), ("GET", "/ws"),
                             ("POST", "/api/chatbot/reset"),
                             ("POST", "/api/update/apply")):
            self.assertTrue(ctrl.authorize(method, path, LAN, token=token,
                                           session_id=sid).allowed, path)
        # security-admin/settings never come from unlock.
        for method, path in (("POST", "/api/access/lock"),
                             ("POST", "/api/access/set-password"),
                             ("GET", "/api/config")):
            self.assertFalse(ctrl.authorize(method, path, LAN, token=token,
                                            session_id=sid).allowed, path)
        # Grant is bound to its session: a fresh session is read-only.
        self.assertFalse(ctrl.authorize("POST", "/api/delete", LAN,
                                        token=token).allowed)
        # Relock drops back to read immediately.
        ctrl.relock(LAN, token, sid)
        self.assertFalse(ctrl.authorize("POST", "/api/delete", LAN, token=token,
                                        session_id=sid).allowed)

    def test_unlock_rate_limit_five_failures(self):
        clock = Clock()
        ctrl = make_controller(clock, password=PASSWORD)
        token = pair_device(ctrl)
        sid = ctrl.session_info(LAN, token)["session_id"]
        for _ in range(5):
            with self.assertRaises(AccessDenied):
                ctrl.unlock(LAN, token, sid, "wrong")
        with self.assertRaises(AccessDenied) as ctx:  # even correct now locked
            ctrl.unlock(LAN, token, sid, PASSWORD)
        self.assertEqual(ctx.exception.status, 429)
        clock.advance(15 * 60 + 1)
        self.assertEqual(ctrl.unlock(LAN, token, sid, PASSWORD)["role"],
                         "paired-full")

    def test_unlock_ttl_and_idle_expiry(self):
        clock = Clock()
        ctrl = make_controller(clock, password=PASSWORD,
                               unlock_ttl_minutes=30, unlock_idle_minutes=10)
        token = pair_device(ctrl)
        sid = ctrl.session_info(LAN, token)["session_id"]
        ctrl.unlock(LAN, token, sid, PASSWORD)
        clock.advance(11 * 60)  # idle expiry
        self.assertFalse(ctrl.authorize("POST", "/api/delete", LAN, token=token,
                                        session_id=sid).allowed)
        ctrl.unlock(LAN, token, sid, PASSWORD)
        for _ in range(5):  # stay active, still dies at absolute TTL
            clock.advance(5 * 60)
            ctrl.authorize("GET", "/api/list", LAN, token=token, session_id=sid)
        clock.advance(6 * 60)
        self.assertFalse(ctrl.authorize("POST", "/api/delete", LAN, token=token,
                                        session_id=sid).allowed)

    def test_password_change_and_publish_off_revoke_grants(self):
        ctrl = make_controller(password=PASSWORD)
        token = pair_device(ctrl)
        sid = ctrl.session_info(LAN, token)["session_id"]
        ctrl.unlock(LAN, token, sid, PASSWORD)
        ctrl.set_full_password(ADMIN, "new password", _hash_params=FAST_HASH)
        self.assertFalse(ctrl.authorize("POST", "/api/delete", LAN, token=token,
                                        session_id=sid).allowed)
        ctrl.unlock(LAN, token, sid, "new password")
        ctrl.set_publish(ADMIN, False)
        self.assertFalse(ctrl.authorize("POST", "/api/delete", LAN, token=token,
                                        session_id=sid).allowed)


class LockTests(unittest.TestCase):
    def _unlocked(self, ctrl):
        token = pair_device(ctrl)
        sid = ctrl.session_info(LAN, token)["session_id"]
        ctrl.unlock(LAN, token, sid, PASSWORD)
        return token, sid

    def test_reg_relay_lock_full_scope(self):
        ctrl = make_controller(password=PASSWORD)
        token, sid = self._unlocked(ctrl)
        ctrl.set_lock(ADMIN, True, "full")
        self.assertTrue(ctrl.authorize("GET", "/api/list", LAN, token=token,
                                       session_id=sid).allowed)  # read stays
        self.assertFalse(ctrl.authorize("POST", "/api/delete", LAN, token=token,
                                        session_id=sid).allowed)
        with self.assertRaises(AccessDenied):  # correct password cannot unlock
            ctrl.unlock(LAN, token, sid, PASSWORD)
        ctrl.set_lock(ADMIN, False, "full")
        # Unlocking the lock does not restore the old grant.
        self.assertFalse(ctrl.authorize("POST", "/api/delete", LAN, token=token,
                                        session_id=sid).allowed)
        ctrl.unlock(LAN, token, sid, PASSWORD)
        self.assertTrue(ctrl.authorize("POST", "/api/delete", LAN, token=token,
                                       session_id=sid).allowed)

    def test_reg_relay_lock_all_scope_and_restart_persistence(self):
        with tempfile.TemporaryDirectory() as td:
            state, yml = Path(td) / "state.json", Path(td) / "cfg.yaml"
            ctrl = make_controller(password=PASSWORD, state_path=state,
                                   yaml_path=yml)
            token, sid = self._unlocked(ctrl)
            ctrl.set_lock(ADMIN, True, "all")
            d = ctrl.authorize("GET", "/api/list", LAN, token=token, session_id=sid)
            self.assertFalse(d.allowed)
            self.assertTrue(ctrl.authorize("GET", "/api/list", ADMIN).allowed)
            # Restart: lock still engaged (state + yaml), admin still in.
            cfg2 = RelayAccessConfig.from_yaml_file(yml)
            ctrl2 = AccessController(cfg2, state_path=state, yaml_path=yml,
                                     clock=Clock())
            self.assertTrue(ctrl2.lock_engaged)
            self.assertEqual(ctrl2.lock_scope, "all")
            self.assertFalse(ctrl2.authorize("GET", "/api/list", LAN,
                                             token=token).allowed)


class YamlTests(unittest.TestCase):
    def test_reg_relay_yaml_broken_hash_fail_closed_admin_ok(self):
        with tempfile.TemporaryDirectory() as td:
            yml = Path(td) / "cfg.yaml"
            yml.write_text("relay:\n  access:\n    full_password_hash: 'garbage'\n")
            cfg = RelayAccessConfig.from_yaml_file(yml)
            self.assertFalse(cfg.password_configured)
            ctrl = AccessController(cfg, yaml_path=yml, clock=Clock())
            token = pair_device(ctrl)
            sid = ctrl.session_info(LAN, token)["session_id"]
            with self.assertRaises(AccessDenied):
                ctrl.unlock(LAN, token, sid, "garbage")
            self.assertTrue(ctrl.authorize("POST", "/api/delete", ADMIN).allowed)
            # Admin can repair by setting a real password; yaml holds hash only.
            ctrl.set_full_password(ADMIN, PASSWORD, _hash_params=FAST_HASH)
            text = yml.read_text()
            self.assertIn("argon2id$v=19$", text)
            self.assertNotIn(PASSWORD, text)
            ctrl.unlock(LAN, token, sid, PASSWORD)

    def test_reg_relay_yaml_unparseable_and_full_scopes_subset(self):
        with tempfile.TemporaryDirectory() as td:
            yml = Path(td) / "cfg.yaml"
            yml.write_text("relay: [unclosed\n")
            cfg = RelayAccessConfig.from_yaml_file(yml)
            self.assertFalse(cfg.password_configured)
            self.assertTrue(cfg.config_error)
        cfg = RelayAccessConfig.from_dict({"relay": {"access": {
            "full_password_hash": hash_full_password(PASSWORD, **FAST_HASH),
            "full_scopes": ["write", "terminal", "bot", "security-admin"],
        }}})
        self.assertEqual(set(cfg.full_scopes), {"write", "terminal", "bot"})
        ctrl = AccessController(cfg, clock=Clock())
        token = pair_device(ctrl)
        sid = ctrl.session_info(LAN, token)["session_id"]
        ctrl.unlock(LAN, token, sid, PASSWORD)
        self.assertTrue(ctrl.authorize("POST", "/api/delete", LAN, token=token,
                                       session_id=sid).allowed)
        self.assertFalse(ctrl.authorize("POST", "/api/update/apply", LAN,
                                        token=token, session_id=sid).allowed)

    def test_argon2id_hash_format_and_verify(self):
        encoded = hash_full_password(PASSWORD, **FAST_HASH)
        self.assertTrue(encoded.startswith("argon2id$v=19$"))
        self.assertTrue(verify_full_password(PASSWORD, encoded))
        self.assertTrue(verify_full_password(PASSWORD, "$" + encoded))
        self.assertFalse(verify_full_password("nope", encoded))
        self.assertFalse(verify_full_password(PASSWORD, "argon2id$v=19$m=999999999,t=3,p=4$AAAA$AAAA"))


class RouteScopeTests(unittest.TestCase):
    def test_required_scope_table(self):
        self.assertIsNone(required_scope("GET", "/pair"))
        self.assertEqual(required_scope("GET", "/api/list"), "read")
        self.assertEqual(required_scope("POST", "/api/delete"), "write")
        self.assertEqual(required_scope("GET", "/ws"), "terminal")
        self.assertEqual(required_scope("POST", "/api/chatbot/reset"), "bot")
        self.assertEqual(required_scope("POST", "/api/update/apply"), "update")
        self.assertEqual(required_scope("GET", "/api/config"), "settings")
        self.assertEqual(required_scope("POST", "/api/access/pair/issue"),
                         "security-admin")
        self.assertEqual(required_scope("GET", "/api/unknown-thing"),
                         "security-admin")  # fail closed


if __name__ == "__main__":
    unittest.main()
