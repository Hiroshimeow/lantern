"""Machine registry: validation (SSRF allowlist), persistence, token privacy."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from lantern.machines.registry import MachineRegistry, RegistryError, normalize_url


class NormalizeUrlTests(unittest.TestCase):
    def test_canonical_forms(self):
        self.assertEqual(normalize_url("b.tailnet.ts.net:9999"), "http://b.tailnet.ts.net:9999")
        self.assertEqual(normalize_url("http://100.64.1.2:9999/"), "http://100.64.1.2:9999")
        self.assertEqual(normalize_url("https://Lantern.Example.com:443"), "https://lantern.example.com")
        self.assertEqual(normalize_url("http://192.168.1.5:80"), "http://192.168.1.5")

    def test_reg_public_name_without_scheme_is_https(self):
        # Owner 2026-12-24: adding "lantern.hcu-lab.me" must just work; over http
        # Cloudflare answers 301, which the proxy never follows.
        self.assertEqual(normalize_url("lantern.hcu-lab.me"), "https://lantern.hcu-lab.me")
        self.assertEqual(normalize_url("Lantern.HCU-lab.me/"), "https://lantern.hcu-lab.me")
        self.assertEqual(normalize_url("http://lantern.hcu-lab.me"), "http://lantern.hcu-lab.me")  # typed scheme wins
        for local in ("g6:9999", "nas", "100.64.1.2", "192.168.1.5:9999", "g6.local", "box.lan",
                      "b.tailnet.ts.net:9999", "[fd7a::1]:9999"):
            with self.subTest(local=local):
                self.assertTrue(normalize_url(local).startswith("http://"), normalize_url(local))

    def test_rejects_unsafe_targets(self):
        for bad in (
            "", "ftp://b:9999", "http://user:pw@b:9999", "http://b:9999/api", "http://b:9999?x=1",
            "http://b:9999#f", "http://127.0.0.1:9999", "http://localhost:9999", "http://[::1]:9999",
            "http://0.0.0.0:9999", "http://169.254.169.254", "http://224.0.0.1", "http://b:notaport",
            "http://bad host", "http://a..b",
        ):
            with self.subTest(url=bad):
                with self.assertRaises(RegistryError):
                    normalize_url(bad)

    def test_loopback_only_when_explicitly_allowed(self):
        self.assertEqual(normalize_url("http://127.0.0.1:9999", allow_loopback=True), "http://127.0.0.1:9999")


class RegistryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / ".lantern-machines.json"
        self.reg = MachineRegistry(self.path)

    def tearDown(self):
        self.tmp.cleanup()

    def test_add_list_update_remove_persist(self):
        b = self.reg.add("Máy B", "b:9999")
        self.assertEqual(b["url"], "http://b:9999")
        self.assertRegex(b["id"], r"^[a-z0-9][a-z0-9_-]*$")
        self.assertFalse(b["paired"])
        reopened = MachineRegistry(self.path)
        self.assertEqual([m["id"] for m in reopened.list()], [b["id"]])
        reopened.update(b["id"], name="B laptop")
        self.assertEqual(MachineRegistry(self.path).get(b["id"])["name"], "B laptop")
        self.assertTrue(reopened.remove(b["id"]))
        self.assertFalse(reopened.remove(b["id"]))
        self.assertEqual(MachineRegistry(self.path).list(), [])

    def test_duplicate_url_and_limit(self):
        self.reg.add("B", "b:9999")
        with self.assertRaises(RegistryError):
            self.reg.add("B again", "http://b:9999/")
        self.assertEqual(len(self.reg), 1)

    def test_same_name_gets_distinct_ids(self):
        ids = {self.reg.add("Same", f"h{i}:9999")["id"] for i in range(5)}
        self.assertEqual(len(ids), 5)

    def test_token_never_in_public_views_or_export(self):
        b = self.reg.add("B", "b:9999")
        self.reg.mark_paired(b["id"], token="SECRET-TOKEN", fingerprint="fp", device_id="dev")
        blobs = [json.dumps(self.reg.list()), json.dumps(self.reg.get(b["id"])), json.dumps(self.reg.export()), repr(self.reg._machines)]
        for blob in blobs:
            self.assertNotIn("SECRET-TOKEN", blob)
        self.assertEqual(self.reg.token_for(b["id"]), "SECRET-TOKEN")
        self.assertTrue(self.reg.get(b["id"])["paired"])
        self.assertEqual(MachineRegistry(self.path).token_for(b["id"]), "SECRET-TOKEN")

    def test_changing_url_drops_trust(self):
        b = self.reg.add("B", "b:9999")
        self.reg.mark_paired(b["id"], token="T", fingerprint="fp", device_id="dev")
        self.reg.update(b["id"], url="c:9999")
        self.assertEqual(self.reg.token_for(b["id"]), "")
        self.assertFalse(self.reg.get(b["id"])["paired"])
        self.assertEqual(self.reg.get(b["id"])["fingerprint"], "")

    def test_clear_pairing_keeps_machine(self):
        b = self.reg.add("B", "b:9999")
        self.reg.mark_paired(b["id"], token="T", fingerprint="fp", device_id="dev")
        self.reg.clear_pairing(b["id"])
        self.assertEqual(self.reg.token_for(b["id"]), "")
        self.assertIsNotNone(self.reg.get(b["id"]))

    def test_export_import_roundtrip_has_no_trust(self):
        self.reg.add("B", "b:9999")
        self.reg.add("C", "c:9999")
        data = self.reg.export()
        other = MachineRegistry(Path(self.tmp.name) / "other.json")
        self.assertEqual(other.import_machines(data), {"added": 2, "skipped": 0})
        self.assertEqual(other.import_machines(data), {"added": 0, "skipped": 2})
        self.assertTrue(all(not m["paired"] for m in other.list()))
        with self.assertRaises(RegistryError):
            other.import_machines({"nope": 1})

    def test_corrupt_file_is_set_aside_not_overwritten(self):
        self.path.write_text("{not json", encoding="utf-8")
        reg = MachineRegistry(self.path)
        self.assertEqual(reg.list(), [])
        self.assertTrue(any(p.name.startswith(self.path.name + ".corrupt-") for p in self.path.parent.iterdir()))

    def test_unknown_ids_are_errors(self):
        for call in (lambda: self.reg.update("nope", name="x"),
                     lambda: self.reg.mark_paired("nope", token="t", fingerprint="", device_id=""),
                     lambda: self.reg.clear_pairing("nope")):
            with self.assertRaises(RegistryError):
                call()
        self.assertEqual(self.reg.token_for("nope"), "")


if __name__ == "__main__":
    unittest.main()


class MachineRouteTests(unittest.TestCase):
    """The per-machine route preference is stored, validated and survives a reload."""

    def setUp(self):
        import tempfile
        from pathlib import Path
        from lantern.machines.registry import MachineRegistry
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "machines.json"
        self.reg = MachineRegistry(self.path, allow_loopback=True)
        self.addCleanup(self.tmp.cleanup)

    def test_default_is_auto_and_update_persists(self):
        from lantern.machines.registry import MachineRegistry
        m = self.reg.add("B", "http://192.168.10.20:9999")
        self.assertEqual(m["route"], "auto")
        self.assertEqual(self.reg.update(m["id"], route="via_a")["route"], "via_a")
        again = MachineRegistry(self.path, allow_loopback=True)
        self.assertEqual([x["route"] for x in again.list()], ["via_a"])

    def test_invalid_route_is_rejected_and_unchanged(self):
        from lantern.machines.registry import RegistryError
        m = self.reg.add("B", "http://192.168.10.20:9999")
        with self.assertRaises(RegistryError):
            self.reg.update(m["id"], route="teleport")
        self.assertEqual(self.reg.update(m["id"], name="B2")["route"], "auto")


class MachineSaveFailureTests(unittest.TestCase):
    """A failed save must not leave the registry changed in memory."""

    def setUp(self):
        import tempfile
        from pathlib import Path
        from lantern.machines.registry import MachineRegistry
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.reg = MachineRegistry(Path(self.tmp.name) / "m.json", allow_loopback=True)
        self.m = self.reg.add("B", "http://192.168.10.20:9999")

    def _fail_save(self):
        def boom():
            raise OSError("disk full")
        self.reg._save = boom

    def test_update_is_rolled_back(self):
        self._fail_save()
        with self.assertRaises(OSError):
            self.reg.update(self.m["id"], route="via_a", name="X")
        cur = self.reg.list()[0]
        self.assertEqual((cur["route"], cur["name"]), ("auto", "B"))

    def test_add_and_remove_are_rolled_back(self):
        self._fail_save()
        with self.assertRaises(OSError):
            self.reg.add("C", "http://192.168.10.21:9999")
        with self.assertRaises(OSError):
            self.reg.remove(self.m["id"])
        self.assertEqual([x["name"] for x in self.reg.list()], ["B"])
