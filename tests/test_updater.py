"""REG-SETTINGS-AUTO-UPDATE: safe self-update core (bare-remote fixture)."""
import errno
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from lantern import update_helper, updater  # noqa: E402


def git(cwd, *args):
    env = dict(os.environ)
    env.update({"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
                "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t",
                "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
                "GIT_CONFIG_SYSTEM": os.devnull})
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True,
                   text=True, env=env)


class UpdaterFixture(unittest.TestCase):
    def test_env_strips_command_config_and_repository_overrides(self):
        names = (
            "PYTHONHOME", "PYTHONPATH", "GIT_SSL_NO_VERIFY", "GIT_SSL_CERT",
            "GIT_SSL_KEY", "GIT_SSL_CAINFO", "GIT_SSH", "GIT_SSH_COMMAND",
            "GIT_ASKPASS", "SSH_ASKPASS", "GIT_PROXY_COMMAND", "GIT_EXEC_PATH",
            "GIT_TEMPLATE_DIR", "GIT_CONFIG_COUNT", "GIT_DIR", "GIT_WORK_TREE",
            "GIT_COMMON_DIR", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY",
            "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_NAMESPACE", "GIT_EXTERNAL_DIFF",
            "GIT_PAGER", "PAGER", "GIT_EDITOR", "GIT_SEQUENCE_EDITOR",
        )
        supplied = {name: "inherited-value" for name in names}
        supplied.update({
            "GIT_CONFIG_KEY_0": "credential.helper",
            "GIT_CONFIG_VALUE_0": "!arbitrary-command",
            "GIT_TRACE_PACKET": "trace-target",
            "GIT_CONFIG_GLOBAL": "inherited-global",
            "GIT_CONFIG_SYSTEM": "inherited-system",
            "GIT_CONFIG_NOSYSTEM": "inherited-nosystem",
            "GIT_AUTHOR_NAME": "Preserved Author",
            "HTTPS_PROXY": "http://proxy.example:8080",
        })
        with patch.dict(os.environ, supplied, clear=False):
            env = updater._env()
        for name in names:
            self.assertNotIn(name, env)
        for name in ("GIT_CONFIG_KEY_0", "GIT_CONFIG_VALUE_0", "GIT_TRACE_PACKET"):
            self.assertNotIn(name, env)
        self.assertEqual(env["GIT_AUTHOR_NAME"], "Preserved Author")
        self.assertEqual(env["HTTPS_PROXY"], "http://proxy.example:8080")
        self.assertEqual(env["GIT_TERMINAL_PROMPT"], "0")
        self.assertEqual(env["GIT_CONFIG_NOSYSTEM"], "1")
        self.assertEqual(env["GIT_CONFIG_GLOBAL"], os.devnull)
        self.assertEqual(env["GIT_CONFIG_SYSTEM"], os.devnull)

    def test_global_command_config_is_invisible_under_updater_env(self):
        malicious = Path(self.tmp.name) / "global.gitconfig"
        marker = self.repo / "credential-helper-ran.txt"
        malicious.write_text(
            "[credential]\n"
            "helper = !cmd /c echo owned>credential-helper-ran.txt\n",
            encoding="utf-8")
        global_env = dict(os.environ)
        global_env.update({"GIT_CONFIG_GLOBAL": str(malicious),
                           "GIT_CONFIG_NOSYSTEM": "1"})
        visible = subprocess.run(
            ["git", "config", "--get-all", "credential.helper"], cwd=self.repo,
            env=global_env, capture_output=True, text=True, check=False)
        self.assertEqual(visible.returncode, 0, visible.stderr)
        self.assertIn("!cmd /c echo owned", visible.stdout)
        with patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": str(malicious)}):
            env = updater._env()
        result = subprocess.run(
            ["git", "config", "--get-all", "credential.helper"], cwd=self.repo,
            env=env, capture_output=True, text=True, check=False)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertEqual(result.stdout, "")
        self.assertFalse(marker.exists())

    def test_git_applies_all_fixed_config_overrides(self):
        captured = []
        with patch("lantern.updater.run_argv",
                   side_effect=lambda argv, cwd, timeout=120:
                   captured.append(list(argv)) or (0, "", "")):
            updater.git(self.repo, "status", "--short")
        expected = updater._git_config_args(self.repo)
        fixed = [part for key, value in updater._GIT_CONFIG_OVERRIDES
                 for part in ("-c", f"{key}={value}")]
        self.assertEqual(expected[:len(fixed)], fixed)
        self.assertEqual(captured[0], ["git", *expected, "status", "--short"])

    def test_local_credential_helper_is_reset_without_execution(self):
        git(self.repo, "config", "credential.helper",
            "!cmd /c echo owned>credential-helper-ran.txt")
        config_args = [part for key, value in updater._GIT_CONFIG_OVERRIDES
                       for part in ("-c", f"{key}={value}")]
        result = subprocess.run(
            ["git", *config_args, "credential", "fill"], cwd=self.repo,
            env=updater._env(),
            input="protocol=https\nhost=example.com\n\n",
            capture_output=True, text=True, check=False)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("terminal prompts disabled", result.stderr)
        self.assertFalse((self.repo / "credential-helper-ran.txt").exists())

    def test_local_post_merge_hook_is_disabled(self):
        self.advance_remote()
        hook = self.repo / ".git" / "hooks" / "post-merge"
        hook.write_text("#!/bin/sh\necho owned > post-merge-marker\n",
                        encoding="utf-8")
        rc, _, err = updater.git(self.repo, "fetch", "--prune", "origin")
        self.assertEqual(rc, 0, err)
        rc, _, err = updater.git(self.repo, "merge", "--ff-only", "origin/main")
        self.assertEqual(rc, 0, err)
        self.assertFalse((self.repo / "post-merge-marker").exists())

    def test_fetch_calls_force_tls_and_disable_ext_transport(self):
        captured = []
        original = updater.run_argv

        def observe(argv, cwd, timeout=120):
            if len(argv) > 1 and argv[1:] and "fetch" in argv:
                captured.append(list(argv))
            return original(argv, cwd, timeout)

        with patch("lantern.updater.run_argv", side_effect=observe):
            updater.status(self.repo, fetch=True)
            result = updater.apply_update(
                self.repo, uv_cmd=self.ok_uv,
                restart=lambda new, prev: (True, "ok"))

        self.assertTrue(result["ok"], result)
        self.assertEqual(len(captured), 2, captured)
        expected = updater._git_config_args(self.repo)
        for argv in captured:
            fetch_index = argv.index("fetch")
            self.assertEqual(argv[1:fetch_index], expected)
            self.assertEqual(argv[fetch_index:fetch_index + 2], ["fetch", "--prune"])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.remote = base / "remote.git"
        git(base, "init", "--bare", "-b", "main", str(self.remote))
        self.seed = base / "seed"
        git(base, "clone", str(self.remote), str(self.seed))
        (self.seed / "pyproject.toml").write_text('[project]\nversion = "1.0.0"\n')
        (self.seed / "uv.lock").write_text('version = 1\n')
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

    def test_uv_cmd_defaults_locked_offline_with_or_without_lockfile(self):
        uv = updater.shutil.which("uv") or "uv"
        with patch.dict(os.environ, {"LANTERN_UPDATE_UV_CMD": ""}):
            (self.repo / "uv.lock").write_text("version = 1\n")
            self.assertEqual(updater._uv_cmd(self.repo),
                             [uv, "sync", "--locked", "--offline"])
            (self.repo / "uv.lock").unlink()
            self.assertEqual(updater._uv_cmd(self.repo),
                             [uv, "sync", "--locked", "--offline"])

    def test_uv_cmd_invalid_override_falls_back_to_locked_offline(self):
        uv = updater.shutil.which("uv") or "uv"
        default = [uv, "sync", "--locked", "--offline"]
        invalid = ("{", '{"command":"uv sync"}', "[]", '[1]', '["uv", 1]',
                   '["uv", ""]', "[" * 10000 + "]" * 10000)
        for value in invalid:
            with self.subTest(value=value), patch.dict(
                    os.environ, {"LANTERN_UPDATE_UV_CMD": value}):
                self.assertEqual(updater._uv_cmd(self.repo), default)

    def test_uv_cmd_preserves_valid_override(self):
        command = ["custom-uv", "sync", "--locked"]
        with patch.dict(os.environ, {"LANTERN_UPDATE_UV_CMD": json.dumps(command)}):
            self.assertEqual(updater._uv_cmd(self.repo), command)

    def test_missing_uv_lock_refuses_before_fetch_or_merge(self):
        self.advance_remote()
        previous = updater.status(self.repo)["head"]
        (self.repo / "uv.lock").unlink()
        restart_calls = []
        git_calls = []
        original_git = updater.git

        def observe_git(repo, *args, **kwargs):
            git_calls.append(args)
            return original_git(repo, *args, **kwargs)

        with patch("lantern.updater.git", side_effect=observe_git):
            result = updater.apply_update(
                self.repo, uv_cmd=self.ok_uv,
                restart=lambda new, old: restart_calls.append((new, old)) or (True, "ok"))
        self.assertFalse(result["ok"], result)
        self.assertFalse(any(args and args[0] in ("fetch", "merge") for args in git_calls))
        self.assertIn("dependency-lock verification failed", result["error"].lower())
        self.assertIn("nothing was merged", result["error"].lower())
        self.assertIn("head remains unchanged", result["error"].lower())
        self.assertEqual(updater.status(self.repo)["head"], previous)
        self.assertEqual(restart_calls, [])
        self.assertEqual((self.repo / "app.txt").read_text(), "v1\n")

    def test_behind_detection_and_ff_update(self):
        self.advance_remote()
        st = updater.status(self.repo, fetch=True)
        self.assertEqual(st["behind"], 1)
        self.assertTrue(st["update_available"])
        self.assertRegex(st["upstream_sha"], r"^[0-9a-f]{40}$")
        self.assertEqual(st["commits"][0]["subject"], "v2 subject")
        self.assertEqual(st["version"], "1.0.0")
        expected_target = st["upstream_sha"]
        seen = []
        result = updater.apply_update(
            self.repo, uv_cmd=self.ok_uv,
            restart=lambda new, prev: seen.append((new, prev)) or (True, "ok"))
        self.assertTrue(result["ok"], result)
        self.assertEqual((self.repo / "app.txt").read_text(), "v2\n")
        self.assertEqual(result["new_head"], expected_target)
        self.assertEqual(updater.status(self.repo)["head"], expected_target)
        self.assertEqual(seen[0][0], result["new_head"])
        self.assertNotEqual(result["prev_head"], result["new_head"])

    def test_upstream_ref_moved_after_status_snapshot_fails_before_merge(self):
        self.advance_remote()
        previous = updater.status(self.repo)["head"]
        root_tree = subprocess.run(
            ["git", "rev-parse", f"{previous}^{{tree}}"], cwd=self.repo,
            check=True, capture_output=True, text=True).stdout.strip()
        alternate = subprocess.run(
            ["git", "commit-tree", root_tree, "-m", "unrelated target"],
            cwd=self.repo, check=True, capture_output=True, text=True,
            env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
                 "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}).stdout.strip()
        original_status = updater.status
        original_git = updater.git
        status_calls = 0
        merge_calls = []

        def status_with_ref_race(repo, *, fetch=False):
            nonlocal status_calls
            snapshot = original_status(repo, fetch=fetch)
            status_calls += 1
            if status_calls == 2:
                original_git(repo, "update-ref", "refs/remotes/origin/main", alternate)
            return snapshot

        def observe_git(repo, *args, **kwargs):
            if args and args[0] == "merge":
                merge_calls.append(args)
            return original_git(repo, *args, **kwargs)

        with patch("lantern.updater.status", side_effect=status_with_ref_race):
            with patch("lantern.updater.git", side_effect=observe_git):
                result = updater.apply_update(self.repo, uv_cmd=self.ok_uv)

        self.assertFalse(result["ok"], result)
        self.assertIn("provenance", result["error"].lower())
        self.assertIn("nothing was merged", result["error"].lower())
        self.assertEqual(merge_calls, [])
        self.assertEqual(updater.status(self.repo)["head"], previous)
        self.assertEqual((self.repo / "app.txt").read_text(), "v1\n")

    def test_post_merge_head_mismatch_rolls_back_to_previous_commit(self):
        self.advance_remote()
        previous = updater.status(self.repo)["head"]
        # Simulate HEAD moving between the ff-merge and the provenance
        # re-read. A post-merge hook cannot do this portably: git ignores
        # non-executable hooks on POSIX and fast-forwards may skip it.
        original_git = updater.git

        def merge_then_rewind(repo, *args, **kwargs):
            outcome = original_git(repo, *args, **kwargs)
            if args and args[0] == "merge" and outcome[0] == 0:
                original_git(repo, "reset", "--hard", previous)
            return outcome

        restart_calls = []
        with patch("lantern.updater.git", side_effect=merge_then_rewind):
            result = updater.apply_update(
                self.repo, uv_cmd=self.ok_uv,
                restart=lambda new, old: restart_calls.append((new, old)) or (True, "ok"))
        self.assertFalse(result["ok"], result)
        self.assertEqual(result["step"], "provenance")
        self.assertIn("provenance", result["error"].lower())
        self.assertIn("rolled back", result["rollback"])
        self.assertEqual(updater.status(self.repo)["head"], previous)
        self.assertEqual((self.repo / "app.txt").read_text(), "v1\n")
        self.assertEqual(restart_calls, [(previous, previous)])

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

    def user_autocrlf_checkout(self):
        # Owner's setup: Git for Windows system config sets core.autocrlf=true, so git itself
        # checks LF blobs out as CRLF. Call inside a patch of GIT_CONFIG_GLOBAL.
        user_cfg = Path(self.tmp.name) / "user.gitconfig"
        user_cfg.write_text("[core]\n\tautocrlf = true\n", encoding="utf-8")
        (self.seed / "lf.txt").write_bytes(b"lf\n")
        git(self.seed, "add", "-A"); git(self.seed, "commit", "-m", "lf blob")
        git(self.seed, "push", "origin", "main")
        env = dict(os.environ, GIT_CONFIG_GLOBAL=str(user_cfg))
        subprocess.run(["git", "fetch", "origin"], cwd=self.repo, check=True,
                       capture_output=True, env=env)
        subprocess.run(["git", "merge", "--ff-only", "origin/main"], cwd=self.repo,
                       check=True, capture_output=True, env=env)
        eol = subprocess.run(["git", "ls-files", "--eol", "lf.txt"], cwd=self.repo,
                             capture_output=True, text=True, check=True, env=env).stdout
        self.assertIn("i/lf", eol, eol)
        self.assertIn("w/crlf", eol, eol)
        return user_cfg

    def test_REG_SETTINGS_AUTO_UPDATE_crlf_checkout_not_dirty_under_user_autocrlf(self):
        # Owner-found (2026-12-20): the updater ignores system/global config, so a CRLF
        # checkout that git re-hashes (mtime changed, content unchanged) was reported dirty
        # and blocked every update.
        with patch.dict(os.environ, {}):
            user_cfg = self.user_autocrlf_checkout()
            os.environ["GIT_CONFIG_GLOBAL"] = str(user_cfg)
            os.utime(self.repo / "lf.txt", None)
            user = subprocess.run(["git", "status", "--porcelain=v1"], cwd=self.repo,
                                  capture_output=True, text=True, check=True)
            self.assertEqual(user.stdout.strip(), "", "premise: user git sees no change")
            self.assertEqual(updater.dirty_tracked(self.repo), [])

    def test_REG_SETTINGS_AUTO_UPDATE_apply_succeeds_with_crlf_checkout(self):
        with patch.dict(os.environ, {}):
            user_cfg = self.user_autocrlf_checkout()
            self.advance_remote()
            os.environ["GIT_CONFIG_GLOBAL"] = str(user_cfg)
            os.utime(self.repo / "lf.txt", None)
            result = updater.apply_update(self.repo, uv_cmd=self.ok_uv,
                                          restart=lambda new, prev: (True, "ok"))
        self.assertTrue(result["ok"], result)
        st = updater.status(self.repo)
        self.assertEqual(st["head"], st["upstream_sha"])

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
            holder.stdout.close()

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

    def test_pid_alive_fails_closed_on_ambiguous_os_errors(self):
        # POSIX mapping of os.kill(pid, 0); the Windows branch is covered below.
        cases = (
            ("permission denied means alive", PermissionError(), 123, True),
            ("process lookup error means dead", ProcessLookupError(), 123, False),
            ("ESRCH means dead", OSError(errno.ESRCH, "no such process"), 123, False),
            ("other OS error fails closed", OSError(errno.EACCES, "permission denied"), 123, True),
        )
        for label, error, pid, expected in cases:
            with self.subTest(label=label), patch(
                    "lantern.update_helper.os.kill", side_effect=error) as kill:
                self.assertIs(update_helper._posix_pid_alive(pid), expected)
                kill.assert_called_once_with(pid, 0)

        for pid in (0, -1):
            with self.subTest(pid=pid), patch("lantern.update_helper.os.kill") as kill:
                self.assertFalse(update_helper.pid_alive(pid))
                kill.assert_not_called()

        with patch("lantern.update_helper.os.kill") as kill:
            self.assertTrue(update_helper._posix_pid_alive(123))
            kill.assert_called_once_with(123, 0)

    def test_windows_pid_alive_uses_process_state_not_os_kill(self):
        with patch("lantern.updater._windows_process_details", return_value=("dead", None)):
            self.assertFalse(update_helper._windows_pid_alive(123))
        with patch("lantern.updater._windows_process_details", return_value=("alive", "x")):
            self.assertTrue(update_helper._windows_pid_alive(123))
        with patch("lantern.updater._windows_process_details", return_value=("unknown", None)):
            self.assertTrue(update_helper._windows_pid_alive(123))

    @unittest.skipUnless(os.name == "nt", "Windows process-handle semantics")
    def test_REG_SETTINGS_AUTO_UPDATE_exited_old_server_is_not_alive_on_windows(self):
        # Owner-found (2026-12-20, sandbox): after the old server exited, pid_alive() still
        # said alive (os.kill(pid, 0) succeeds while the parent holds the process handle),
        # so the helper waited 30 s and left the service down without a replacement.
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(0.5)"])
        try:
            time.sleep(3)  # exited; parent has not polled, so the handle is still open
            self.assertFalse(update_helper.pid_alive(child.pid))
        finally:
            child.wait(timeout=30)

    def test_helper_refuses_spawn_while_old_alive(self):
        status = Path(self.tmp.name) / "status.json"
        (self.repo / "main.py").write_text("# fixture entrypoint\\n", encoding="utf-8")
        plan = {"old_pid": os.getpid(), "old_exit_timeout_s": 0.2,
                "prev_head": "a" * 40, "new_head": "b" * 40,
                "argv": [sys.executable, str(self.repo / "main.py")], "cwd": str(self.repo),
                "health_url": "http://127.0.0.1:1/api/update/status",
                "status_file": str(status), "repo": str(self.repo)}
        self.assertEqual(update_helper.run(plan), 1)
        self.assertIn("did not exit", status.read_text())

    def test_frontend_failed_branch_not_shadowed(self):
        js = (ROOT / "static" / "gallery_update.js").read_text(encoding="utf-8")
        self.assertLess(js.index("state.phase === 'failed'"),
                        js.index("!['idle','done'].includes(state.phase)"))
        self.assertIn("state.stderr_tail", js)

    def test_frontend_update_apply_blocks_unsaved_editors(self):
        gallery = (ROOT / "static" / "gallery_update.js").read_text(encoding="utf-8")
        apply = gallery[gallery.index("async function apply()"):
                        gallery.index("\n  function init()")]
        paged_check = "window.__lanternMdPaged?.hasUnsaved?.()"
        visual_check = "window.__lanternMdVisualUnsaved?.()"
        self.assertIn(paged_check, apply)
        self.assertIn(visual_check, apply)
        self.assertLess(apply.index(paged_check), apply.index("confirm("))
        self.assertLess(apply.index(visual_check), apply.index("confirm("))
        self.assertLess(apply.index("Save or discard"), apply.index("confirm("))
        self.assertLess(apply.index("if (editorUnsaved)"), apply.index("busy = true"))
        self.assertLess(apply.index("return;", apply.index("if (editorUnsaved)")), apply.index("confirm("))
        self.assertLess(apply.index("confirm("), apply.index("fetchJson('/api/update/apply'"))
        self.assertIn("catch", apply)
        self.assertIn("return;", apply)

        visual = (ROOT / "static" / "markdown_visual_shell.js").read_text(encoding="utf-8")
        self.assertIn(
            "window.__lanternMdVisualUnsaved = () => Boolean(view.active && !matchesLastSaved(getEditorText()));",
            visual,
        )
        self.assertLess(
            visual.index("window.__lanternMdVisualUnsaved ="),
            visual.index("window.addEventListener('beforeunload'"),
        )
        self.assertIn(
            "if (!view.active || matchesLastSaved(getEditorText())) return;",
            visual,
        )

    def test_trusted_client(self):
        self.assertTrue(updater.trusted_client("127.0.0.1"))
        self.assertTrue(updater.trusted_client("192.168.1.5"))
        self.assertTrue(updater.trusted_client("100.123.9.33"))
        self.assertFalse(updater.trusted_client("8.8.8.8"))
        self.assertFalse(updater.trusted_client("not-an-ip"))


    def prepare_file_directory_collision(self):
        node = self.seed / "node"
        node.write_text("v1 node file\n")
        git(self.seed, "add", "-A"); git(self.seed, "commit", "-m", "v1 node file")
        git(self.seed, "push", "origin", "main")
        git(self.repo, "pull", "--ff-only", "origin", "main")
        previous = updater.status(self.repo)["head"]
        node.unlink()
        node.mkdir()
        (node / "tracked-child.txt").write_text("v2 child\n")
        git(self.seed, "add", "-A"); git(self.seed, "commit", "-m", "v2 node directory")
        git(self.seed, "push", "origin", "main")
        return previous

    def test_update_refuses_untracked_collision_with_target_tree(self):
        (self.repo / "future-dir").write_bytes(b"preserve update sentinel")
        (self.seed / "future-dir").mkdir()
        (self.seed / "future-dir" / "tracked-child.txt").write_text("remote child\n")
        git(self.seed, "add", "-A"); git(self.seed, "commit", "-m", "add colliding directory")
        git(self.seed, "push", "origin", "main")
        previous = updater.status(self.repo)["head"]
        result = updater.apply_update(self.repo, uv_cmd=self.ok_uv)
        self.assertFalse(result["ok"])
        self.assertIn("Untracked user data conflicts", result["error"])
        self.assertEqual(updater.status(self.repo)["head"], previous)
        self.assertEqual((self.repo / "future-dir").read_bytes(), b"preserve update sentinel")

    def test_untracked_collision_survives_update_failure_rollback(self):
        previous = self.prepare_file_directory_collision()
        create_sentinel = (
            "from pathlib import Path; Path('node/user-untracked.txt').write_bytes(b'KEEP\\x00BYTES'); "
            "raise SystemExit(7)"
        )
        result = updater.apply_update(
            self.repo, uv_cmd=[sys.executable, "-c", create_sentinel])
        sentinel = self.repo / "node" / "user-untracked.txt"
        self.assertFalse(result["ok"])
        self.assertIn("rollback aborted", result["rollback"])
        self.assertEqual(updater.status(self.repo)["head"], result["new_head"])
        self.assertNotEqual(result["new_head"], previous)
        self.assertEqual(sentinel.read_bytes(), b"KEEP\x00BYTES")

    def test_helper_rollback_preserves_untracked_file_directory_collision(self):
        previous = self.prepare_file_directory_collision()
        git(self.repo, "fetch", "origin")
        git(self.repo, "merge", "--ff-only", "origin/main")
        sentinel = self.repo / "node" / "helper-user-data.bin"
        sentinel.write_bytes(b"helper sentinel\x00")
        new_head = updater.status(self.repo)["head"]

        class FakeProcess:
            pid = 987654
            def kill(self): pass
            def wait(self, timeout=None): return 0

        status_file = Path(self.tmp.name) / "helper-status.json"
        plan = {"old_pid": 987655, "prev_head": previous, "new_head": new_head,
                "argv": [sys.executable, "-c", "pass"], "cwd": str(self.repo),
                "health_url": "http://127.0.0.1:1/api/update/status",
                "status_file": str(status_file), "repo": str(self.repo),
                "uv_cmd": self.ok_uv}
        with patch("lantern.update_helper.pid_alive", return_value=False), \
             patch("lantern.update_helper.spawn", return_value=FakeProcess()), \
             patch("lantern.update_helper.health", return_value=False):
            self.assertEqual(update_helper._run(plan), 1)
        self.assertEqual(sentinel.read_bytes(), b"helper sentinel\x00")
        self.assertEqual(updater.status(self.repo)["head"], new_head)
        self.assertIn("untracked_conflicts", status_file.read_text())

    def _helper_rollback_plan(self, status_file):
        self.advance_remote()
        previous = updater.status(self.repo)["head"]
        git(self.repo, "fetch", "origin")
        git(self.repo, "merge", "--ff-only", "origin/main")
        current = updater.status(self.repo)["head"]
        return {
            "old_pid": 987655, "prev_head": previous, "new_head": current,
            "argv": [sys.executable, "-c", "pass"], "cwd": str(self.repo),
            "health_url": "http://127.0.0.1:1/api/update/status",
            "status_file": str(status_file), "repo": str(self.repo),
            "uv_cmd": self.ok_uv,
        }

    def test_REG_SETTINGS_AUTO_UPDATE_new_spawn_failure_restores_previous_server(self):
        # Owner-requested (2026-12-20): the old server has already exited when the new one
        # cannot start, so the helper must restore the previous code and start it again
        # instead of leaving the service down.
        status_file = Path(self.tmp.name) / "spawn-failed.json"
        plan = self._helper_rollback_plan(status_file)
        previous = plan["prev_head"]

        class FakeProcess:
            pid = 987654
            def kill(self): pass
            def wait(self, timeout=None): return 0

        with patch("lantern.update_helper.pid_alive", return_value=False), \
             patch("lantern.update_helper.spawn",
                   side_effect=[OSError("exec denied"), FakeProcess()]) as spawn, \
             patch("lantern.update_helper.health", return_value=True) as health_check:
            self.assertEqual(update_helper._run(plan), 0)
        state = json.loads(status_file.read_text(encoding="utf-8"))
        self.assertEqual(state["phase"], "failed")
        self.assertIn("Could not start the replacement server", state["error"])
        self.assertIn("previous server restarted", state["error"])
        self.assertTrue(state["code_rollback_complete"])
        self.assertTrue(state["rollback_process_started"])
        self.assertTrue(state["rollback_health"])
        self.assertTrue(state["service_available"])
        self.assertEqual(spawn.call_count, 2)
        health_check.assert_called_once_with(plan["health_url"], previous)
        self.assertEqual(updater.status(self.repo)["head"], previous)

    def test_helper_rollback_spawn_exception_reports_code_restored_service_down(self):
        status_file = Path(self.tmp.name) / "rollback-spawn-failed.json"
        plan = self._helper_rollback_plan(status_file)

        class FakeProcess:
            pid = 987654
            def kill(self): pass
            def wait(self, timeout=None): return 0

        with patch("lantern.update_helper.pid_alive", return_value=False), \
             patch("lantern.update_helper.spawn", side_effect=[FakeProcess(), OSError("old exec denied")]), \
             patch("lantern.update_helper.health", return_value=False):
            self.assertEqual(update_helper._run(plan), 1)
        state = json.loads(status_file.read_text(encoding="utf-8"))
        self.assertEqual(state["phase"], "failed")
        self.assertIn("could not start", state["error"])
        self.assertTrue(state["code_rollback_complete"])
        self.assertTrue(state["dependencies_rollback_complete"])
        self.assertFalse(state["rollback_process_started"])
        self.assertIsNone(state["rollback_health"])
        self.assertFalse(state["service_available"])
        self.assertIn("process start failed", state["rollback"])
        self.assertNotIn("service recovered", state["error"].lower())

    def test_helper_rollback_health_failure_does_not_claim_recovery(self):
        status_file = Path(self.tmp.name) / "rollback-health-failed.json"
        plan = self._helper_rollback_plan(status_file)

        class FakeProcess:
            pid = 987654
            def kill(self): pass
            def wait(self, timeout=None): return 0

        with patch("lantern.update_helper.pid_alive", return_value=False), \
             patch("lantern.update_helper.spawn", return_value=FakeProcess()), \
             patch("lantern.update_helper.health", side_effect=[False, False]):
            self.assertEqual(update_helper._run(plan), 1)
        state = json.loads(status_file.read_text(encoding="utf-8"))
        self.assertEqual(state["phase"], "failed")
        self.assertTrue(state["code_rollback_complete"])
        self.assertTrue(state["dependencies_rollback_complete"])
        self.assertTrue(state["rollback_process_started"])
        self.assertFalse(state["rollback_health"])
        self.assertFalse(state["service_available"])
        self.assertIn("health check failed", state["rollback"])
        self.assertIn("health is not confirmed", state["error"])
        self.assertNotIn("passed its health check", state["error"])

    def test_live_owner_older_than_stale_threshold_is_not_stolen(self):
        lock, token, error = updater.acquire_file_lock(self.repo)
        self.assertFalse(error)
        info = json.loads(lock.read_text(encoding="utf-8"))
        info["created_at"] = int(time.time()) - 1801
        lock.write_text(json.dumps(info), encoding="utf-8")
        replacement, replacement_token, message = updater.acquire_file_lock(self.repo)
        self.assertIsNone(replacement)
        self.assertEqual(replacement_token, "")
        self.assertIn("already running", message)
        self.assertEqual(json.loads(lock.read_text())["token"], token)
        updater.release_file_lock(lock, token)

    def test_helper_ownership_transfer_and_second_process_contention(self):
        lock, server_token, error = updater.acquire_file_lock(
            self.repo, handoff_pending=True)
        self.assertFalse(error)
        helper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        helper_identity = updater._process_start_identity(helper.pid)
        try:
            helper_token, error = updater.transfer_file_lock(
                lock, os.getpid(), helper.pid)
            self.assertFalse(error)
            self.assertEqual(helper_token, server_token)
            info = json.loads(lock.read_text(encoding="utf-8"))
            self.assertEqual(info["pid"], helper.pid)
            self.assertEqual(info["owner"], "helper")
            self.assertFalse(info["handoff_pending"])
            second, _, message = updater.acquire_file_lock(self.repo)
            self.assertIsNone(second)
            self.assertIn("already running", message)
        finally:
            helper.kill()
            helper.wait(timeout=10)
            updater.release_file_lock(lock, server_token, owner_pid=helper.pid,
                                      owner_identity=helper_identity)

    def test_helper_run_transfers_and_releases_owned_lock(self):
        lock, _, error = updater.acquire_file_lock(self.repo, handoff_pending=True)
        self.assertFalse(error)
        status_file = Path(self.tmp.name) / "handoff-status.json"
        (self.repo / "main.py").write_text("# fixture entrypoint\\n", encoding="utf-8")
        plan = {"old_pid": os.getpid(), "old_exit_timeout_s": 0.1,
                "prev_head": "a" * 40, "new_head": "b" * 40,
                "argv": [sys.executable, str(self.repo / "main.py")], "cwd": str(self.repo),
                "health_url": "http://127.0.0.1:1/api/update/status",
                "status_file": str(status_file), "repo": str(self.repo),
                "lock_path": str(lock)}
        self.assertEqual(update_helper.run(plan), 1)
        self.assertFalse(lock.exists())
        self.assertIn("did not exit", status_file.read_text())

    def test_helper_can_claim_pending_handoff_after_server_exit(self):
        lock = updater.lock_path(self.repo)
        lock.parent.mkdir(parents=True, exist_ok=True)
        lock.write_text(json.dumps({
            "pid": 2147483647, "process_start": "exited-server",
            "token": "pending-handoff-token", "created_at": int(time.time()),
            "owner": "server", "handoff_pending": True}), encoding="utf-8")
        helper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        helper_identity = updater._process_start_identity(helper.pid)
        try:
            token, error = updater.transfer_file_lock(lock, 2147483647, helper.pid)
            self.assertFalse(error)
            self.assertEqual(token, "pending-handoff-token")
            info = json.loads(lock.read_text(encoding="utf-8"))
            self.assertEqual(info["pid"], helper.pid)
            self.assertEqual(info["owner"], "helper")
        finally:
            helper.kill()
            helper.wait(timeout=10)
            updater.release_file_lock(lock, "pending-handoff-token",
                                      owner_pid=helper.pid, owner_identity=helper_identity)

    def test_pid_reuse_blocks_helper_lock_transfer(self):
        lock, token, error = updater.acquire_file_lock(
            self.repo, handoff_pending=True)
        self.assertFalse(error)
        helper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        try:
            with patch("lantern.updater._process_state", return_value="reused"):
                transferred, message = updater.transfer_file_lock(
                    lock, os.getpid(), helper.pid)
            self.assertEqual(transferred, "")
            self.assertIn("PID was reused", message)
            self.assertEqual(json.loads(lock.read_text())["token"], token)
        finally:
            helper.kill()
            helper.wait(timeout=10)
            updater.release_file_lock(lock, token)

    def test_old_helper_cannot_release_replacement_owner_lock(self):
        lock, token, error = updater.acquire_file_lock(self.repo)
        self.assertFalse(error)
        original = json.loads(lock.read_text(encoding="utf-8"))
        replacement = dict(original, token="replacement-token",
                           pid=os.getpid(), process_start=updater._process_start_identity(os.getpid()))
        lock.write_text(json.dumps(replacement), encoding="utf-8")
        updater.release_file_lock(lock, token)
        self.assertTrue(lock.exists())
        self.assertEqual(json.loads(lock.read_text())["token"], "replacement-token")
        lock.unlink()

    def test_malformed_or_ambiguous_lock_fails_closed(self):
        lock = updater.lock_path(self.repo)
        lock.write_text("{not-json", encoding="utf-8")
        replacement, _, message = updater.acquire_file_lock(self.repo)
        self.assertIsNone(replacement)
        self.assertIn("unreadable", message)
        lock.unlink()

    def test_lock_metadata_requires_owner_and_strict_integer_fields(self):
        lock = updater.lock_path(self.repo)
        lock.parent.mkdir(parents=True, exist_ok=True)
        valid = {
            "pid": os.getpid(),
            "process_start": updater._process_start_identity(os.getpid()),
            "token": "metadata-validation-token",
            "created_at": int(time.time()),
            "owner": "server",
            "handoff_pending": False,
        }
        malformed_records = []
        missing_owner = dict(valid)
        missing_owner.pop("owner")
        malformed_records.append(("missing owner", missing_owner))
        malformed_records.append(("unsupported owner", dict(valid, owner="worker")))
        malformed_records.append(("boolean pid", dict(valid, pid=True)))
        malformed_records.append(("boolean timestamp", dict(valid, created_at=True)))

        for label, record in malformed_records:
            with self.subTest(label=label):
                original = json.dumps(record).encode("utf-8")
                lock.write_bytes(original)
                replacement, token, message = updater.acquire_file_lock(self.repo)
                self.assertIsNone(replacement)
                self.assertEqual(token, "")
                self.assertIn("malformed", message)
                self.assertEqual(lock.read_bytes(), original)
                lock.unlink()

    def test_ambiguous_owner_fails_closed(self):
        lock, token, error = updater.acquire_file_lock(self.repo)
        self.assertFalse(error)
        with patch("lantern.updater._process_state", return_value="unknown"):
            replacement, _, message = updater.acquire_file_lock(self.repo)
        self.assertIsNone(replacement)
        self.assertIn("ambiguous", message)
        updater.release_file_lock(lock, token)

    def test_dead_stale_owner_can_be_reclaimed(self):
        lock = updater.lock_path(self.repo)
        lock.parent.mkdir(parents=True, exist_ok=True)
        lock.write_text(json.dumps({
            "pid": 2147483647, "process_start": "dead-owner",
            "token": "stale-token", "created_at": int(time.time()) - 1801,
            "owner": "server", "handoff_pending": False}), encoding="utf-8")
        replacement, token, error = updater.acquire_file_lock(self.repo)
        self.assertIsNotNone(replacement, error)
        self.assertTrue(token)
        updater.release_file_lock(replacement, token)

    def test_dead_pending_handoff_is_not_stolen_within_recovery_grace(self):
        lock = updater.lock_path(self.repo)
        lock.parent.mkdir(parents=True, exist_ok=True)
        lock.write_text(json.dumps({
            "pid": 2147483647, "process_start": "dead-owner",
            "token": "handoff-token", "created_at": int(time.time()) - 1700,
            "owner": "server", "handoff_pending": True}), encoding="utf-8")
        replacement, _, message = updater.acquire_file_lock(self.repo)
        self.assertIsNone(replacement)
        self.assertIn("handoff is pending", message)
        self.assertEqual(json.loads(lock.read_text(encoding="utf-8"))["token"],
                         "handoff-token")

    def test_dead_pending_handoff_is_reclaimed_at_recovery_grace(self):
        lock = updater.lock_path(self.repo)
        lock.parent.mkdir(parents=True, exist_ok=True)
        lock.write_text(json.dumps({
            "pid": 2147483647, "process_start": "dead-owner",
            "token": "handoff-token", "created_at": int(time.time()) - 1800,
            "owner": "server", "handoff_pending": True}), encoding="utf-8")
        replacement, token, error = updater.acquire_file_lock(self.repo)
        self.assertIsNotNone(replacement, error)
        self.assertTrue(token)
        self.assertNotEqual(token, "handoff-token")
        info = json.loads(lock.read_text(encoding="utf-8"))
        self.assertEqual(info["token"], token)
        self.assertEqual(info["pid"], os.getpid())
        self.assertFalse(info["handoff_pending"])

        helper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        try:
            helper_token, message = updater.transfer_file_lock(
                lock, 2147483647, helper.pid)
            self.assertEqual(helper_token, "")
            self.assertIn("not owned by the expected server handoff", message)
            self.assertEqual(json.loads(lock.read_text(encoding="utf-8"))["token"], token)
        finally:
            helper.kill()
            helper.wait(timeout=10)
            updater.release_file_lock(replacement, token)
        self.assertFalse(lock.exists())


    def _producer_shaped_plan(self):
        entrypoint = self.repo / "main.py"
        entrypoint.write_text("# fixture entrypoint\\n", encoding="utf-8")
        return {
            "old_pid": os.getpid(),
            "old_exit_timeout_s": 0.2,
            "prev_head": "a" * 40,
            "new_head": "b" * 40,
            "argv": [sys.executable, str(entrypoint), "--forwarded", "value"],
            "cwd": str(self.repo),
            "health_url": "http://127.0.0.1:8765/api/update/status",
            "status_file": str(Path(self.tmp.name) / "status.json"),
            "repo": str(self.repo),
            "uv_cmd": updater._uv_cmd(self.repo),
        }

    def test_helper_run_rejects_invalid_plan_before_any_side_effect(self):
        invalid_cases = (
            ("non-dict", lambda p: None, []),
            ("missing required field", lambda p: p.pop("status_file"), None),
            ("arbitrary argv0", lambda p: p["argv"].__setitem__(0, "cmd.exe"), None),
            ("argv1 outside repo", lambda p: p["argv"].__setitem__(1, str(Path(self.tmp.name) / "main.py")), None),
            ("non-string argv item", lambda p: p["argv"].append(7), None),
            ("cwd differs from repo", lambda p: p.__setitem__("cwd", str(self.tmp.name)), None),
            ("https health", lambda p: p.__setitem__("health_url", "https://127.0.0.1:8765/api/update/status"), None),
            ("non-loopback health host", lambda p: p.__setitem__("health_url", "http://example.com:8765/api/update/status"), None),
            ("health path", lambda p: p.__setitem__("health_url", "http://127.0.0.1:8765/other"), None),
            ("health query", lambda p: p.__setitem__("health_url", "http://127.0.0.1:8765/api/update/status?x=1"), None),
            ("health userinfo", lambda p: p.__setitem__("health_url", "http://user:pass@127.0.0.1:8765/api/update/status"), None),
            ("health empty query delimiter", lambda p: p.__setitem__("health_url", "http://127.0.0.1:8765/api/update/status?"), None),
            ("health missing port", lambda p: p.__setitem__("health_url", "http://127.0.0.1/api/update/status"), None),
            ("health invalid port", lambda p: p.__setitem__("health_url", "http://127.0.0.1:65536/api/update/status"), None),
            ("short prev head", lambda p: p.__setitem__("prev_head", "a" * 39), None),
            ("nonhex new head", lambda p: p.__setitem__("new_head", "g" * 40), None),
            ("string old pid", lambda p: p.__setitem__("old_pid", str(os.getpid())), None),
            ("bool old pid", lambda p: p.__setitem__("old_pid", True), None),
            ("zero old pid", lambda p: p.__setitem__("old_pid", 0), None),
            ("argv not list", lambda p: p.__setitem__("argv", (sys.executable, str(ROOT / "main.py"))), None),
            ("empty status path", lambda p: p.__setitem__("status_file", " "), None),
            ("non-string lock path", lambda p: p.__setitem__("lock_path", 12), None),
            ("string exit timeout", lambda p: p.__setitem__("old_exit_timeout_s", "30"), None),
            ("boolean exit timeout", lambda p: p.__setitem__("old_exit_timeout_s", True), None),
            ("oversized exit timeout", lambda p: p.__setitem__("old_exit_timeout_s", 3601), None),
            ("huge integer exit timeout", lambda p: p.__setitem__("old_exit_timeout_s", 10 ** 10000), None),
            ("uv command mismatch", lambda p: p.__setitem__("uv_cmd", [sys.executable, "sync"]), None),
        )
        for label, mutate, replacement in invalid_cases:
            with self.subTest(case=label):
                plan = self._producer_shaped_plan()
                if replacement is not None:
                    plan = replacement
                else:
                    mutate(plan)
                with (
                    patch("lantern.update_helper.spawn") as spawn,
                    patch("lantern.update_helper.health") as health_check,
                    patch("lantern.update_helper.write_status") as write_status,
                    patch("lantern.updater.transfer_file_lock") as transfer,
                    patch("lantern.updater.run_argv") as run_argv,
                    patch("lantern.updater.git") as git_call,
                ):
                    self.assertEqual(update_helper.run(plan), 1)
                spawn.assert_not_called()
                health_check.assert_not_called()
                write_status.assert_not_called()
                transfer.assert_not_called()
                run_argv.assert_not_called()
                git_call.assert_not_called()

    def test_helper_run_accepts_producer_shaped_plan(self):
        plan = self._producer_shaped_plan()
        self.assertIn(update_helper.validate_plan(plan), (None, ""))
        with patch("lantern.update_helper._run", return_value=0) as run_inner:
            self.assertEqual(update_helper.run(plan), 0)
        run_inner.assert_called_once_with(plan)


if __name__ == "__main__":
    unittest.main()
