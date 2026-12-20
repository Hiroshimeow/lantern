"""REG-PERF-SYSSTATS: telemetry refresh must not stall every concurrent request.

Owner report (2026-12-20): Lantern on port 9999 lags and stutters at intervals.
Cause: each telemetry refresh runs the temperature sensor query, which on Windows
is a PowerShell + CIM call that takes about 1.2 s. Concurrent requests that find
the cache expired each started their own refresh, and every one of them waited.
"""
import threading
import time
import unittest
from unittest import mock

from lantern import system_telemetry as telemetry


class SysstatsRefreshTests(unittest.TestCase):
    def setUp(self):
        self._saved = (telemetry._CACHED_STATS, telemetry._CACHE_TS, telemetry._TEMP_TS, telemetry._TEMP_VALUE)
        telemetry._CACHED_STATS = None
        telemetry._CACHE_TS = 0.0
        telemetry._TEMP_TS = float("-inf")
        telemetry._TEMP_VALUE = None
        self._patches = [
            mock.patch.object(telemetry, "_query_nvidia_smi", return_value=[]),
            mock.patch.object(telemetry, "_query_linux_drm_gpus", return_value=[]),
            mock.patch.object(telemetry, "_query_cpu_percent", return_value=1.0),
        ]
        for patch in self._patches:
            patch.start()

    def tearDown(self):
        for patch in self._patches:
            patch.stop()
        telemetry._CACHED_STATS, telemetry._CACHE_TS, telemetry._TEMP_TS, telemetry._TEMP_VALUE = self._saved

    def _slow_temperature(self, calls, delay=0.3):
        def fake():
            calls.append(time.monotonic())
            time.sleep(delay)
            return 42.0
        return fake

    def test_REG_PERF_SYSSTATS_refresh_is_single_flight(self):
        calls = []
        with mock.patch.object(telemetry, "_query_cpu_temperature", side_effect=self._slow_temperature(calls)):
            barrier = threading.Barrier(6)
            errors = []

            def call():
                try:
                    barrier.wait()
                    telemetry.get_system_telemetry()
                except Exception as exc:  # pragma: no cover - surfaced below
                    errors.append(exc)

            threads = [threading.Thread(target=call) for _ in range(6)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(5)
        self.assertEqual(errors, [])
        self.assertEqual(len(calls), 1, "concurrent requests must share one refresh, not start six")

    def test_REG_PERF_SYSSTATS_stale_snapshot_served_while_refreshing(self):
        # Warm the cache, then expire it so the next call must refresh.
        with mock.patch.object(telemetry, "_query_cpu_temperature", return_value=40.0):
            telemetry.get_system_telemetry(force=True)
        telemetry._CACHE_TS = 0.0
        telemetry._TEMP_TS = float("-inf")  # force the slow sensor read during the refresh
        started = threading.Event()
        release = threading.Event()

        def blocked_temperature():
            started.set()
            release.wait(5)
            return 41.0

        with mock.patch.object(telemetry, "_query_cpu_temperature", side_effect=blocked_temperature):
            slow = threading.Thread(target=telemetry.get_system_telemetry)
            slow.start()
            self.assertTrue(started.wait(5))
            t0 = time.monotonic()
            snapshot = telemetry.get_system_telemetry()
            elapsed = time.monotonic() - t0
            release.set()
            slow.join(5)
        self.assertIsNotNone(snapshot)
        self.assertLess(elapsed, 0.2, "a request during a refresh must not wait for the sensor")

    def test_REG_PERF_SYSSTATS_temperature_sensor_not_queried_on_every_refresh(self):
        calls = []
        with mock.patch.object(telemetry, "_query_cpu_temperature", side_effect=lambda: calls.append(1) or 40.0):
            telemetry.get_system_telemetry(force=True)
            telemetry.get_system_telemetry(force=True)
            telemetry.get_system_telemetry(force=True)
        self.assertEqual(len(calls), 1, "the slow sensor must be cached, not run on each refresh")


if __name__ == "__main__":
    unittest.main()
