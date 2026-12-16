"""REG-SETTINGS-AUTO-UPDATE: safe self-update core (bare-remote fixture)."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from lantern import update_helper, updater  # noqa: E402


def git(cwd, *args):
    env = dict(os.environ)
    env.update({"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
                "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"})
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True,
                   text=True, env=env)


class UpdaterFixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.remote = base / "remote.git"
        git(base, "init", "--bare", "-b", "main", str(self.remote))
        self.seed = base / "seed"
        git(base, "clone", str(self.remote), str(self.seed))
        (self.seed / "pyproject.toml").write_text('[project]\nversion = "1.0.0"\n')
        (self.seed / "app.txt").write_text("v1\n")
        git(self.seed, "add", "-A"); git(self.seed, "commit", "-m", "v1")
        git(self.seed, "push", "origin", "main")
        self.repo = base / "repo"
        git(base, "clone", str(self.remote), str(self.repo))
        self.ok_uv = [sys.executable, "-c", "pass"]
        self.bad_uv = [sys.executable, "-c", "import sys; sys.stderr.write('uv boom'); sys.exit(3)"]

    def advance_remote(self, text="v2\n"):
        (self.seed / "app.txt").write_text(text)
        git(self.seed, "add", "-A"); git(self.seed, "commit", "-m", "v2 subject")
        git(self.seed, "push", "origin", "main")

    def test_behind_detection_and_ff_update(self):
        self.advance_remote()
        st = updater.status(self.repo, fetch=True)
        self.assertEqual(st["behind"], 1)
        self.assertTrue(st["update_available"])
        self.assertEqual(st["commits"][0]["subject"], "v2 subject")
        self.assertEqual(st["version"], "1.0.0")
        seen = []
        result = updater.apply_update(
            self.repo, uv_cmd=self.ok_uv,
            restart=lambda new, prev: seen.append((new, prev)) or (True, "ok"))
        self.assertTrue(result["ok"], result)
        self.assertEqual((self.repo / "app.txt").read_text(), "v2\n")
        self.assertEqual(seen[0][0], result["new_head"])
        self.assertNotEqual(result["prev_head"], result["new_head"])

    def test_dirty_tracked_refused_untracked_ignored(self):
        self.advance_remote()
        (self.repo / ".specify").mkdir()
        (self.repo / ".specify" / "x.md").write_text("keep\n")
        st = updater.status(self.repo, fetch=True)
        self.assertTrue(st["clean"], st["dirty"])
        (self.repo / "app.txt").write_text("dirty\n")
        result = updater.apply_update(self.repo, uv_cmd=self.ok_uv)
        self.assertFalse(result["ok"])
        self.assertIn("app.txt", result["dirty"])
        self.assertEqual((self.repo / "app.txt").read_text(), "dirty\n")
        self.assertTrue((self.repo / ".specify" / "x.md").exists())

    def test_diverged_refused(self):
        self.advance_remote()
        (self.repo / "local.txt").write_text("local\n")
        git(self.repo, "add", "-A"); git(self.repo, "commit", "-m", "local")
        result = updater.apply_update(self.repo, uv_cmd=self.ok_uv)
        self.assertFalse(result["ok"])
        self.assertIn("diverged", result["error"])

    def test_uv_failure_rolls_back(self):
        self.advance_remote()
        prev = updater.status(self.repo)["head"]
        restart_calls = []
        result = updater.apply_update(
            self.repo, uv_cmd=self.bad_uv,
            restart=lambda n, p: restart_calls.append((n, p)) or (True, "ok"))
        self.assertEqual(restart_calls, [], "no restart on failed rollback uv sync")
        self.assertFalse(result["ok"])
        self.assertEqual(result["step"], "syncing")
        self.assertIn("rolled back", result["rollback"])
        self.assertEqual(updater.status(self.repo)["head"], prev)
        self.assertEqual((self.repo / "app.txt").read_text(), "v1\n")

    def test_restart_failure_rolls_back(self):
        self.advance_remote()
        prev = updater.status(self.repo)["head"]
        calls = []
        def restart(new, old):
            calls.append(new)
            return (new == old, "health failed" if new != old else "ok")
        result = updater.apply_update(self.repo, uv_cmd=self.ok_uv, restart=restart)
        self.assertFalse(result["ok"])
        self.assertEqual(result["step"], "restarting")
        self.assertEqual(updater.status(self.repo)["head"], prev)

    def test_cross_process_lock_refuses_second_apply(self):
        self.advance_remote()
        holder = subprocess.Popen(
            [sys.executable, "-c",
             "import sys,time; sys.path.insert(0, sys.argv[1]);"
             "from pathlib import Path; from lantern import updater;"
             "print(updater.acquire_file_lock(Path(sys.argv[2]))[2] or 'locked', flush=True);"
             "time.sleep(20)", str(ROOT), str(self.repo)],
            stdout=subprocess.PIPE, text=True)
        try:
            self.assertEqual(holder.stdout.readline().strip(), "locked")
            result = updater.apply_update(self.repo, uv_cmd=self.ok_uv)
            self.assertFalse(result["ok"])
            self.assertIn("already running", result["error"])
            self.assertEqual((self.repo / "app.txt").read_text(), "v1\n")
        finally:
            holder.kill(); holder.wait(timeout=10)

    def test_authorized_update_fail_closed(self):
        self.assertTrue(updater.authorized_update("127.0.0.1")[0])
        self.assertFalse(updater.authorized_update("192.168.1.5")[0])
        self.assertFalse(updater.authorized_update("100.123.9.33")[0])
        class Access:
            configured = True
            def required(self, ip): return True
            def permitted(self, ip, cookie): return cookie == "good"
        self.assertTrue(updater.authorized_update("192.168.1.5", Access(), "good")[0])
        self.assertFalse(updater.authorized_update("192.168.1.5", Access(), "bad")[0])
        class Unlocked(Access):
            def required(self, ip): return False
            def permitted(self, ip, cookie): return True
        self.assertFalse(updater.authorized_update("192.168.1.5", Unlocked(), "good")[0])

    def test_helper_refuses_spawn_while_old_alive(self):
        status = Path(self.tmp.name) / "status.json"
        plan = {"old_pid": os.getpid(), "old_exit_timeout_s": 0.2,
                "prev_head": "a" * 40, "new_head": "b" * 40,
                "argv": [sys.executable, "-c", "pass"], "cwd": str(self.repo),
                "health_url": "http://127.0.0.1:1/api/update/status",
                "status_file": str(status), "repo": str(self.repo)}
        self.assertEqual(update_helper.run(plan), 1)
        self.assertIn("did not exit", status.read_text())

    def test_frontend_failed_branch_not_shadowed(self):
        js = (ROOT / "static" / "gallery_update.js").read_text(encoding="utf-8")
        self.assertLess(js.index("state.phase === 'failed'"),
                        js.index("!['idle','done'].includes(state.phase)"))
        self.assertIn("state.stderr_tail", js)

    def test_trusted_client(self):
        self.assertTrue(updater.trusted_client("127.0.0.1"))
        self.assertTrue(updater.trusted_client("192.168.1.5"))
        self.assertTrue(updater.trusted_client("100.123.9.33"))
        self.assertFalse(updater.trusted_client("8.8.8.8"))
        self.assertFalse(updater.trusted_client("not-an-ip"))


if __name__ == "__main__":
    unittest.main()
