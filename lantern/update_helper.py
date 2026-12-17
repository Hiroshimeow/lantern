"""Detached restart helper for Lantern self-update.

Plan JSON: {old_pid, prev_head, new_head, argv, cwd, health_url,
status_file, repo, uv_cmd}. Waits for the old server to exit, starts the
new one, health-checks /api/update/status head == new_head. On failure:
kills the new process, rolls back (clean-tree re-checked) + uv sync +
restarts the old code. Writes progress to status_file for the UI.
"""
from __future__ import annotations

import errno
import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path


def write_status(path: str, **kw) -> None:
    try:
        data = {}
        p = Path(path)
        if p.exists():
            data = json.loads(p.read_text(encoding="utf-8", errors="replace") or "{}")
        data.update(kw)
        data["updated_at"] = int(time.time())
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(data), encoding="utf-8")
    except Exception:
        pass


def pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError as exc:
        if exc.errno == errno.ESRCH:
            return False
        return True


def health(url: str, expect_head: str, timeout_s: float = 60) -> bool:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=3) as resp:
                data = json.loads(resp.read().decode("utf-8", "replace"))
            if resp.status == 200 and (not expect_head or data.get("head") == expect_head):
                return True
        except Exception:
            pass
        time.sleep(0.5)
    return False


def spawn(argv: list[str], cwd: str) -> subprocess.Popen:
    env = dict(os.environ)
    env.pop("PYTHONHOME", None)
    env.pop("PYTHONPATH", None)
    kwargs: dict = {"cwd": cwd, "env": env, "stdout": subprocess.DEVNULL,
                    "stderr": subprocess.DEVNULL, "stdin": subprocess.DEVNULL}
    if os.name == "nt":
        kwargs["creationflags"] = 0x00000008 | 0x00000200  # DETACHED | NEW_GROUP
    else:
        kwargs["start_new_session"] = True
    return subprocess.Popen(argv, **kwargs)


def run(plan: dict) -> int:
    lock = Path(plan["lock_path"]) if plan.get("lock_path") else None
    lock_token = ""
    lock_owner_identity = ""
    if lock:
        from lantern import updater
        lock_token, error = updater.transfer_file_lock(
            lock, int(plan.get("old_pid") or 0), os.getpid())
        if error:
            write_status(plan["status_file"], phase="failed", step="restarting",
                         error=f"Update helper could not acquire lock ownership: {error}")
            return 1
        lock_owner_identity = updater._process_start_identity(os.getpid()) or ""
        if not lock_owner_identity:
            write_status(plan["status_file"], phase="failed", step="restarting",
                         error="Update helper process identity is unavailable; lock retained.")
            return 1
    try:
        return _run(plan)
    finally:
        if lock and lock_token:
            from lantern import updater
            updater.release_file_lock(lock, lock_token, owner_pid=os.getpid(),
                                      owner_identity=lock_owner_identity)


def _run(plan: dict) -> int:
    status_file = plan["status_file"]
    write_status(status_file, phase="restarting", step="restarting",
                 prev_head=plan.get("prev_head", ""), new_head=plan.get("new_head", ""))
    deadline = time.time() + float(plan.get("old_exit_timeout_s") or 30)
    while pid_alive(int(plan.get("old_pid") or 0)) and time.time() < deadline:
        time.sleep(0.25)
    if pid_alive(int(plan.get("old_pid") or 0)):
        # Never spawn a replacement while the old server still holds the
        # port (race / double-bind). Fail closed; old server keeps serving.
        write_status(status_file, phase="failed", step="restarting",
                     error="Old server did not exit in time; replacement not started.",
                     rollback="")
        return 1
    try:
        proc = spawn(plan["argv"], plan["cwd"])
    except Exception as exc:
        write_status(
            status_file, phase="failed", step="restarting",
            error=f"Could not start the replacement server: {exc}. The previous server has exited; service is unavailable.",
            rollback="not attempted; replacement process not started; service unavailable",
            replacement_started=False, service_available=False, new_pid=None)
        return 1
    if health(plan["health_url"], plan.get("new_head", "")):
        write_status(status_file, phase="done", step="done", error="",
                     new_pid=proc.pid, rollback="")
        return 0
    # Health failed: kill new, rollback, restart old.
    try:
        proc.kill()
        proc.wait(timeout=10)
    except Exception:
        pass
    repo = Path(plan["repo"])
    sys.path.insert(0, str(repo))
    from lantern import updater  # noqa: E402
    dirty = updater.dirty_tracked(repo)
    conflicts = updater.untracked_conflicts(repo, plan["prev_head"])
    if dirty or conflicts:
        write_status(status_file, phase="failed", step="restarting",
                     error="New version failed health check; rollback aborted to preserve user data.",
                     rollback=f"aborted tracked={dirty[:10]} untracked_conflicts={conflicts[:10]}")
        return 1
    rc, _, err = updater.git(repo, "reset", "--hard", plan["prev_head"], timeout=120)
    if rc != 0:
        write_status(status_file, phase="failed", step="restarting",
                     error="Health check failed and rollback reset failed.",
                     stderr_tail=err[-800:], rollback="reset failed")
        return 1
    rc, _, err = updater.run_argv(plan.get("uv_cmd") or updater._uv_cmd(repo), repo, timeout=600)
    if rc != 0:
        # Do not start the old server on a failed rollback sync (broken env).
        write_status(status_file, phase="failed", step="restarting",
                     error="Rolled back code but rollback uv sync failed; old server not started.",
                     stderr_tail=err[-800:],
                     rollback=f"code rolled back to {str(plan.get('prev_head',''))[:8]}, uv sync failed")
        return 1
    try:
        proc2 = spawn(plan["argv"], plan["cwd"])
    except Exception as exc:
        write_status(
            status_file, phase="failed", step="restarting",
            error=f"Previous code and dependencies were restored, but the previous server could not start: {exc}. Service is unavailable.",
            rollback=f"code and dependencies restored to {str(plan.get('prev_head', ''))[:8]}; process start failed; service unavailable",
            code_rollback_complete=True, dependencies_rollback_complete=True,
            rollback_process_started=False, rollback_health=None,
            service_available=False, new_pid=None)
        return 1
    ok = health(plan["health_url"], plan.get("prev_head", ""))
    if ok:
        error = "New version failed health check; previous server restarted and passed its health check."
        rollback = f"code and dependencies restored to {str(plan.get('prev_head',''))[:8]}; process started and health check passed"
    else:
        error = "New version failed health check; previous server process started but failed its health check. Service health is not confirmed."
        rollback = f"code and dependencies restored to {str(plan.get('prev_head',''))[:8]}; process started but health check failed"
    write_status(status_file, phase="failed", step="restarting", error=error,
                 rollback=rollback, code_rollback_complete=True,
                 dependencies_rollback_complete=True, rollback_process_started=True,
                 rollback_health=ok, service_available=ok, new_pid=proc2.pid)
    return 0 if ok else 1


if __name__ == "__main__":
    plan = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    raise SystemExit(run(plan))
