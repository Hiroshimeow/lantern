"""REG-PWA-INSTALL (spec 13.2): installable PWA, offline shell, no stale cache.

HTTP contract tests always run. Browser tests need LANTERN_E2E=1:
  LANTERN_E2E=1 uv run --locked --with playwright python -m unittest \
      tests.test_pwa_install_e2e -v

No-stale is asserted by poisoning Cache Storage with a fake old build /
old API payload and proving the live page and API still come from the
network, plus seeding an obsolete lantern-pwa-* cache and proving a
fresh activation purges it.
"""
from __future__ import annotations

import json
import os
import socket
import struct
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _png_size(data: bytes):
    assert data[:8] == b"\x89PNG\r\n\x1a\n", "not a PNG"
    return struct.unpack(">II", data[16:24])


class PwaServerFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="lantern-pwa-",
                                              ignore_cleanup_errors=True)
        cls.root = Path(cls.tmp.name) / "files"
        (cls.root / "sub-a").mkdir(parents=True)
        (cls.root / "sub-a" / "deep.txt").write_text("deep\n")
        (cls.root / "alpha.txt").write_text("alpha\n")
        with socket.socket() as sk:
            sk.bind(("127.0.0.1", 0))
            cls.port = sk.getsockname()[1]
        cls.base = f"http://127.0.0.1:{cls.port}"
        cls.proc = subprocess.Popen(
            [sys.executable, str(ROOT / "main.py"), "--root", str(cls.root),
             "--host", "127.0.0.1", "--port", str(cls.port),
             "--cache-dir", str(Path(cls.tmp.name) / "cache"),
             "--config", str(Path(cls.tmp.name) / "machine.yaml")],
            cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(100):
            try:
                urllib.request.urlopen(cls.base + "/api/info", timeout=.5)
                break
            except OSError:
                time.sleep(.1)
        else:
            raise RuntimeError("lantern fixture server did not start")

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        try:
            cls.proc.wait(timeout=10)
        except Exception:
            cls.proc.kill()
        cls.tmp.cleanup()

    def get(self, path):
        with urllib.request.urlopen(self.base + path, timeout=5) as r:
            return r.status, r.headers, r.read()


class PwaHttpContractTest(PwaServerFixture):
    def test_manifest_icons_and_shell_links(self):
        status, headers, body = self.get("/static/manifest.webmanifest")
        self.assertEqual(status, 200)
        self.assertIn("application/manifest+json",
                      headers.get("Content-Type", ""))
        self.assertEqual(headers.get("Cache-Control"), "no-cache")
        manifest = json.loads(body)
        self.assertEqual(manifest["name"], "Lantern")
        self.assertEqual(manifest["short_name"], "Lantern")
        self.assertEqual(manifest["display"], "standalone")
        self.assertEqual(manifest["scope"], "/")
        self.assertTrue(manifest["start_url"].startswith("/"))
        self.assertEqual(manifest["theme_color"], "#0b0e14")
        sizes = {}
        for icon in manifest["icons"]:
            s, h, data = self.get(icon["src"])
            self.assertEqual(s, 200, icon)
            self.assertIn("image/png", h.get("Content-Type", ""))
            w, hh = _png_size(data)
            self.assertEqual(f"{w}x{hh}", icon["sizes"], icon)
            sizes[icon["sizes"]] = icon.get("purpose", "any")
        self.assertIn("192x192", sizes)
        self.assertIn("512x512", sizes)
        self.assertIn("maskable", sizes.values())

        status, headers, body = self.get("/")
        html = body.decode("utf-8", "ignore")
        self.assertEqual(headers.get("Cache-Control"), "no-store")
        self.assertIn('rel="manifest" href="/static/manifest.webmanifest"', html)
        self.assertIn('name="theme-color" content="#0b0e14"', html)
        self.assertIn('name="mobile-web-app-capable" content="yes"', html)
        self.assertIn("apple-touch-icon", html)
        self.assertIn("/static/pwa.js?v=", html)
        self.assertIn("/static/pwa.css?v=", html)

    def test_service_worker_headers_and_offline_shell(self):
        status, headers, body = self.get("/static/sw.js")
        self.assertEqual(status, 200)
        self.assertIn("javascript", headers.get("Content-Type", ""))
        # Root scope from /static/ requires this header; without it the
        # worker can only control /static/* and the app is not a PWA.
        self.assertEqual(headers.get("Service-Worker-Allowed"), "/")
        # The worker script itself must revalidate, never immutable.
        self.assertEqual(headers.get("Cache-Control"), "no-cache")
        sw = body.decode("utf-8")
        self.assertIn("skipWaiting", sw)
        self.assertIn("clients.claim", sw)
        self.assertIn("/static/offline.html", sw)

        status, headers, body = self.get("/static/offline.html")
        self.assertEqual(status, 200)
        self.assertIn(b"Lantern is offline", body)


@unittest.skipUnless(os.environ.get("LANTERN_E2E") == "1", "set LANTERN_E2E=1")
class PwaInstallBrowserTest(PwaServerFixture):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from playwright.sync_api import sync_playwright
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
        super().tearDownClass()

    def phone_page(self):
        ctx = self.browser.new_context(
            viewport={"width": 390, "height": 844},
            has_touch=True, is_mobile=True,
            user_agent=("Mozilla/5.0 (Linux; Android 14; Pixel 8) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) "
                        "Chrome/126.0 Mobile Safari/537.36"))
        self.addCleanup(ctx.close)
        page = ctx.new_page()
        page.set_default_timeout(10000)
        return ctx, page

    def wait_sw_active(self, page):
        page.wait_for_function(
            """async () => {
              if (!('serviceWorker' in navigator)) return false;
              const reg = await navigator.serviceWorker.getRegistration('/');
              return Boolean(reg && reg.active);
            }""", timeout=15000)

    def test_reg_pwa_install_offline_and_no_stale_cache(self):
        ctx, page = self.phone_page()
        page.goto(self.base + "/", wait_until="domcontentloaded")
        page.wait_for_selector('.card[data-rel="alpha.txt"]')
        self.wait_sw_active(page)
        page.reload(wait_until="domcontentloaded")
        page.wait_for_selector('.card[data-rel="alpha.txt"]')
        self.wait_sw_active(page)

        state = page.evaluate(
            """async () => {
              const reg = await navigator.serviceWorker.getRegistration('/');
              const manifest = await (await fetch('/static/manifest.webmanifest')).json();
              return {
                scope: reg && reg.scope,
                controlled: Boolean(navigator.serviceWorker.controller),
                display: manifest.display,
                startUrl: manifest.start_url,
                iconSizes: manifest.icons.map(i => i.sizes),
                cacheKeys: await caches.keys(),
              };
            }""")
        self.assertEqual(state["scope"], self.base + "/", state)
        self.assertTrue(state["controlled"], state)
        self.assertEqual(state["display"], "standalone")
        self.assertIn("192x192", state["iconSizes"])
        self.assertIn("512x512", state["iconSizes"])
        self.assertTrue(any(k.startswith("lantern-pwa-")
                            for k in state["cacheKeys"]), state)

        # No stale cache: poison every lantern cache with an old build /
        # old API payload; navigation and API must still hit network.
        page.evaluate(
            """async () => {
              for (const key of await caches.keys()) {
                const cache = await caches.open(key);
                await cache.put('/', new Response('POISONED-OLD-BUILD',
                  {headers: {'Content-Type': 'text/html'}}));
                await cache.put('/api/info', new Response('{"app":"POISONED"}',
                  {headers: {'Content-Type': 'application/json'}}));
              }
            }""")
        page.reload(wait_until="domcontentloaded")
        page.wait_for_selector('.card[data-rel="alpha.txt"]')
        body_text = page.evaluate("() => document.body.innerText")
        self.assertNotIn("POISONED-OLD-BUILD", body_text)
        self.assertTrue(page.locator("#buildStamp").count() >= 1)
        api_app = page.evaluate(
            "async () => (await (await fetch('/api/info')).json()).app")
        self.assertNotEqual(api_app, "POISONED")

        # Obsolete caches are purged on activation.
        page.evaluate(
            """async () => {
              const stale = await caches.open('lantern-pwa-shell-v0-stale');
              await stale.put('/static/offline.html', new Response('old'));
              const reg = await navigator.serviceWorker.getRegistration('/');
              await reg.unregister();
              await navigator.serviceWorker.register('/static/sw.js',
                {scope: '/', updateViaCache: 'none'});
              await navigator.serviceWorker.ready;
            }""")
        page.wait_for_function(
            "async () => !(await caches.keys())"
            ".includes('lantern-pwa-shell-v0-stale')", timeout=15000)
        page.reload(wait_until="domcontentloaded")
        page.wait_for_selector('.card[data-rel="alpha.txt"]')
        self.wait_sw_active(page)

        # Phone offline UX: banner in-app, offline shell on reload,
        # automatic reconnect back into the app when online again.
        ctx.set_offline(True)
        page.wait_for_selector("#pwaOfflineBanner", state="visible")
        page.reload(wait_until="domcontentloaded")
        page.wait_for_selector("#offlineTitle", state="visible")
        self.assertIn("offline", page.locator("#offlineTitle").inner_text().lower())
        ctx.set_offline(False)
        page.wait_for_selector('.card[data-rel="alpha.txt"]', timeout=15000)

        artifacts = ROOT / ".test-artifacts"
        artifacts.mkdir(exist_ok=True)
        page.screenshot(path=str(artifacts / "reg-pwa-install-phone.png"))

    def test_reg_pwa_launch_restores_last_workspace(self):
        ctx, page = self.phone_page()
        page.goto(self.base + "/sub-a/", wait_until="domcontentloaded")
        page.wait_for_selector('.card[data-rel="sub-a/deep.txt"]')
        page.wait_for_timeout(1200)  # last-path remember tick
        saved = page.evaluate(
            "() => localStorage.getItem('lantern-pwa-last-path')")
        self.assertEqual(saved, "/sub-a/")
        # Installed-icon launch (manifest start_url) reopens last workspace.
        page.goto(self.base + "/?source=pwa", wait_until="domcontentloaded")
        page.wait_for_url("**/sub-a/", timeout=10000)
        page.wait_for_selector('.card[data-rel="sub-a/deep.txt"]')


if __name__ == "__main__":
    unittest.main()
