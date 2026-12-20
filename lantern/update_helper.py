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
import math
import os
import re
import subprocess
import sys
import time
import urllib.parse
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


def _windows_pid_alive(pid: int) -> bool:
    # os.kill(pid, 0) succeeds for an exited process while its parent still holds the
    # process handle, so it cannot tell "exited" from "running" on Windows. The updater
    # checks the process handle itself; "unknown" stays alive (fail closed).
    from lantern import updater
    state, _ = updater._windows_process_details(pid)
    return state != "dead"


def _posix_pid_alive(pid: int) -> bool:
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


def pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        return _windows_pid_alive(pid)
    return _posix_pid_alive(pid)


def validate_plan(plan) -> str:
    """Return an error for an unsafe restart plan, or an empty string if valid."""
    if not isinstance(plan, dict):
        return "plan must be an object"

    required = (
        "old_pid", "prev_head", "new_head", "repo", "cwd",
        "argv", "health_url", "status_file",
    )
    missing = [key for key in required if key not in plan]
    if missing:
        return f"missing required plan fields: {', '.join(missing)}"

    old_pid = plan["old_pid"]
    if isinstance(old_pid, bool) or not isinstance(old_pid, int) or old_pid <= 0:
        return "old_pid must be a positive integer"

    for key in ("prev_head", "new_head"):
        value = plan[key]
        if not isinstance(value, str) or re.fullmatch(r"[0-9a-fA-F]{40}", value) is None:
            return f"{key} must be a 40-character hexadecimal git SHA"

    repo_value = plan["repo"]
    cwd_value = plan["cwd"]
    if (not isinstance(repo_value, str) or not repo_value.strip()
            or not isinstance(cwd_value, str) or not cwd_value.strip()):
        return "repo and cwd must be non-empty strings"
    try:
        repo = Path(repo_value).resolve(strict=True)
        cwd = Path(cwd_value).resolve(strict=True)
        if not repo.is_dir() or not cwd.is_dir():
            return "repo and cwd must resolve to existing directories"
        if os.path.normcase(str(repo)) != os.path.normcase(str(cwd)):
            return "cwd must resolve to the repo directory"
    except (OSError, RuntimeError, ValueError):
        return "repo and cwd must resolve to the same existing directory"

    argv = plan["argv"]
    if not isinstance(argv, list) or not argv or any(not isinstance(item, str) for item in argv):
        return "argv must be a non-empty list of strings"
    if len(argv) < 2 or not argv[0] or not argv[1]:
        return "argv must contain the Python executable and repo main.py"
    try:
        executable = Path(sys.executable).resolve(strict=True)
        argv_executable = Path(argv[0]).resolve(strict=True)
        entrypoint = (repo / "main.py").resolve(strict=True)
        argv_entrypoint = Path(argv[1]).resolve(strict=True)
        if os.path.normcase(str(argv_executable)) != os.path.normcase(str(executable)):
            return "argv[0] must resolve to the current Python executable"
        if os.path.normcase(str(argv_entrypoint)) != os.path.normcase(str(entrypoint)):
            return "argv[1] must resolve to repo/main.py"
        if not entrypoint.is_file():
            return "repo/main.py must be an existing file"
    except (OSError, RuntimeError, ValueError):
        return "argv executable and entrypoint must resolve to existing paths"

    health_url = plan["health_url"]
    if not isinstance(health_url, str) or not health_url:
        return "health_url must be a non-empty string"
    try:
        parsed = urllib.parse.urlsplit(health_url)
        port = parsed.port
        if (parsed.scheme != "http"
                or parsed.hostname not in ("127.0.0.1", "localhost")
                or port is None or not 1 <= port <= 65535
                or parsed.path != "/api/update/status"
                or parsed.username is not None or parsed.password is not None
                or parsed.query or parsed.fragment or "?" in health_url or "#" in health_url):
            return "health_url must be an explicit-port loopback HTTP status URL"
    except ValueError:
        return "health_url is malformed"

    for key in ("status_file", "lock_path"):
        if key in plan and (
                not isinstance(plan[key], str) or not plan[key].strip()):
            return f"{key} must be a non-empty string"

    if "status_file" not in plan:
        return "status_file is required"

    if "old_exit_timeout_s" in plan:
        timeout = plan["old_exit_timeout_s"]
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)):
            return "old_exit_timeout_s must be a finite number between 0 and 3600"
        try:
            if not math.isfinite(timeout) or not 0 <= timeout <= 3600:
                return "old_exit_timeout_s must be a finite number between 0 and 3600"
        except (OverflowError, TypeError, ValueError):
            return "old_exit_timeout_s must be a finite number between 0 and 3600"

    if "uv_cmd" in plan:
        try:
            from lantern import updater
            expected_uv_cmd = updater._uv_cmd(repo)
        except Exception:
            return "could not recompute the configured uv command"
        if plan["uv_cmd"] != expected_uv_cmd:
            return "uv_cmd does not match the helper's configured uv command"

    return ""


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
    if validate_plan(plan):
        return 1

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
        # The old server has already exited: restore the previous code and start it again.
        return _restore_previous(plan, status_file, f"Could not start the replacement server: {exc};")
    if health(plan["health_url"], plan.get("new_head", "")):
        write_status(status_file, phase="done", step="done", error="",
                     new_pid=proc.pid, rollback="")
        return 0
    # Health failed: kill new, then roll back and restart the previous server.
    try:
        proc.kill()
        proc.wait(timeout=10)
    except Exception:
        pass
    return _restore_previous(plan, status_file, "New version failed health check;")


def _restore_previous(plan: dict, status_file: str, reason: str) -> int:
    """Roll code and dependencies back to prev_head, then start the previous server.

    Shared by a replacement that cannot start and one that fails its health check.
    The old server has already exited by then, so this is the only way to restore service.
    """
    repo = Path(plan["repo"])
    sys.path.insert(0, str(repo))
    from lantern import updater  # noqa: E402
    dirty = updater.dirty_tracked(repo)
    conflicts = updater.untracked_conflicts(repo, plan["prev_head"])
    if dirty or conflicts:
        write_status(status_file, phase="failed", step="restarting",
                     error=f"{reason} rollback aborted to preserve user data.",
                     rollback=f"aborted tracked={dirty[:10]} untracked_conflicts={conflicts[:10]}")
        return 1
    rc, _, err = updater.git(repo, "reset", "--hard", plan["prev_head"], timeout=120)
    if rc != 0:
        write_status(status_file, phase="failed", step="restarting",
                     error=f"{reason} rollback reset failed.",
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
            error=f"{reason} Previous code and dependencies were restored, but the previous server could not start: {exc}. Service is unavailable.",
            rollback=f"code and dependencies restored to {str(plan.get('prev_head', ''))[:8]}; process start failed; service unavailable",
            code_rollback_complete=True, dependencies_rollback_complete=True,
            rollback_process_started=False, rollback_health=None,
            service_available=False, new_pid=None)
        return 1
    ok = health(plan["health_url"], plan.get("prev_head", ""))
    if ok:
        error = f"{reason} previous server restarted and passed its health check."
        rollback = f"code and dependencies restored to {str(plan.get('prev_head',''))[:8]}; process started and health check passed"
    else:
        error = f"{reason} previous server process started but failed its health check. Service health is not confirmed."
        rollback = f"code and dependencies restored to {str(plan.get('prev_head',''))[:8]}; process started but health check failed"
    write_status(status_file, phase="failed", step="restarting", error=error,
                 rollback=rollback, code_rollback_complete=True,
                 dependencies_rollback_complete=True, rollback_process_started=True,
                 rollback_health=ok, service_available=ok, new_pid=proc2.pid)
    return 0 if ok else 1


if __name__ == "__main__":
    plan = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    raise SystemExit(run(plan))
