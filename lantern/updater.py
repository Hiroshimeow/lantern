"""Safe self-update for Lantern (Settings > Check for updates).

Flow: git fetch -> fast-forward only -> uv sync -> detached restart helper
-> health check. Refuses dirty tracked trees, detached HEAD, missing
upstream and diverged histories. Never stashes or deletes user work;
untracked files (e.g. .specify/) are ignored. On uv/restart/health
failure it rolls back to the previous HEAD, but only after re-verifying
the tree is still clean.
"""
from __future__ import annotations

import ipaddress
import json
import os
import re
import secrets
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Callable, Optional

_LOCK = threading.Lock()
_STATE: dict[str, Any] = {"phase": "idle", "step": "", "error": "", "stderr_tail": "",
                          "prev_head": "", "new_head": "", "rollback": "", "updated_at": 0}
IGNORED_UNTRACKED_PREFIXES = (".specify/", ".specify\\")


def repo_dir() -> Path:
    override = os.environ.get("LANTERN_REPO_DIR")
    if override:
        return Path(override).expanduser().resolve()
    return Path(__file__).resolve().parents[1]


def _env() -> dict[str, str]:
    env = dict(os.environ)
    env.pop("PYTHONHOME", None)
    env.pop("PYTHONPATH", None)
    env["GIT_TERMINAL_PROMPT"] = "0"
    return env


def run_argv(argv: list[str], cwd: Path, timeout: int = 120) -> tuple[int, str, str]:
    try:
        p = subprocess.run(argv, cwd=str(cwd), capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout, env=_env())
        return p.returncode, p.stdout or "", p.stderr or ""
    except subprocess.TimeoutExpired as exc:
        return 124, exc.stdout or "", f"timeout after {timeout}s"
    except OSError as exc:
        return 127, "", str(exc)


def git(repo: Path, *args: str, timeout: int = 120) -> tuple[int, str, str]:
    return run_argv(["git", *args], repo, timeout)


def _out(repo: Path, *args: str) -> str:
    rc, out, _ = git(repo, *args)
    return out.strip() if rc == 0 else ""


def dirty_tracked(repo: Path) -> list[str]:
    rc, out, _ = git(repo, "status", "--porcelain=v1", "--untracked-files=all")
    if rc != 0:
        return ["<git status failed>"]
    dirty = []
    for line in out.splitlines():
        if len(line) < 4:
            continue
        code, path = line[:2], line[3:].strip().strip('"')
        if code == "??":
            continue  # untracked user work (incl. .specify/) never blocks
        dirty.append(path)
    return dirty


def version_of(repo: Path) -> str:
    try:
        text = (repo / "pyproject.toml").read_text(encoding="utf-8", errors="replace")
        m = re.search(r'(?m)^version\s*=\s*"([^"]+)"', text)
        return m.group(1) if m else ""
    except OSError:
        return ""


def status(repo: Optional[Path] = None, *, fetch: bool = False) -> dict[str, Any]:
    repo = repo or repo_dir()
    branch = _out(repo, "branch", "--show-current")
    head = _out(repo, "rev-parse", "HEAD")
    upstream = _out(repo, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}")
    remote = upstream.split("/", 1)[0] if "/" in upstream else ""
    fetch_error = ""
    if fetch and remote:
        rc, _, err = git(repo, "fetch", "--prune", remote, timeout=180)
        if rc != 0:
            fetch_error = err.strip()[-500:]
    ahead = behind = 0
    commits: list[dict[str, str]] = []
    diverged = False
    if upstream and head:
        counts = _out(repo, "rev-list", "--left-right", "--count", f"HEAD...{upstream}")
        parts = counts.split()
        if len(parts) == 2:
            ahead, behind = int(parts[0]), int(parts[1])
        diverged = ahead > 0 and behind > 0
        if behind:
            log = _out(repo, "log", "--max-count=20",
                       "--format=%H%x1f%ad%x1f%s", "--date=iso-strict", f"HEAD..{upstream}")
            for line in log.splitlines():
                bits = line.split("\x1f")
                if len(bits) == 3:
                    commits.append({"sha": bits[0], "date": bits[1], "subject": bits[2]})
    dirty = dirty_tracked(repo)
    return {
        "ok": True,
        "version": version_of(repo),
        "branch": branch,
        "detached": not branch,
        "head": head,
        "head_short": head[:8],
        "head_subject": _out(repo, "log", "-1", "--format=%s") if head else "",
        "head_date": _out(repo, "log", "-1", "--format=%ad", "--date=iso-strict") if head else "",
        "upstream": upstream,
        "remote": remote,
        "ahead": ahead,
        "behind": behind,
        "diverged": diverged,
        "update_available": behind > 0 and not diverged,
        "commits": commits,
        "dirty": dirty,
        "clean": not dirty,
        "fetch_error": fetch_error,
        "checked_at": int(time.time()) if fetch else 0,
        "state": dict(_STATE),
        "repo": str(repo),
    }


def _set_state(**kw: Any) -> None:
    _STATE.update(kw)
    _STATE["updated_at"] = int(time.time())


def _uv_cmd(repo: Path) -> list[str]:
    override = os.environ.get("LANTERN_UPDATE_UV_CMD")
    if override:
        return json.loads(override)
    uv = shutil.which("uv") or "uv"
    return [uv, "sync", "--locked"] if (repo / "uv.lock").exists() else [uv, "sync"]


def lock_path(repo: Path) -> Path:
    git_dir = _out(repo, "rev-parse", "--git-dir")
    base = Path(git_dir) if git_dir else repo / ".git"
    if not base.is_absolute():
        base = repo / base
    return base / "lantern-update.lock"


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def acquire_file_lock(repo: Path) -> tuple[Optional[Path], str, str]:
    """Cross-process lock (O_EXCL lock file in .git). Steals only a lock
    whose owner pid is dead or older than 30 minutes."""
    path = lock_path(repo)
    token = secrets.token_hex(8)
    for _ in range(2):
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            with os.fdopen(fd, "w") as fh:
                fh.write(json.dumps({"pid": os.getpid(), "token": token,
                                     "at": int(time.time())}))
            return path, token, ""
        except FileExistsError:
            try:
                info = json.loads(path.read_text(encoding="utf-8", errors="replace") or "{}")
            except Exception:
                info = {}
            owner = int(info.get("pid") or 0)
            age = int(time.time()) - int(info.get("at") or 0)
            if _pid_alive(owner) and age < 1800:
                return None, "", f"An update is already running (pid {owner})."
            try:
                path.unlink()
            except OSError:
                return None, "", "An update lock exists and could not be cleared."
        except OSError as exc:
            return None, "", f"Could not create update lock: {exc}"
    return None, "", "An update is already running."


def release_file_lock(path: Optional[Path], token: str) -> None:
    if not path:
        return
    try:
        info = json.loads(path.read_text(encoding="utf-8", errors="replace") or "{}")
        if info.get("token") == token:
            path.unlink()
    except Exception:
        pass


def authorized_update(ip: str, access: Any = None, cookie: str = "",
                      token_header: str = "") -> tuple[bool, str]:
    """Fail-closed auth for check/apply. Trusted-network IP alone is NOT
    auth: allow loopback (host), an authenticated terminal-password LAN
    session (password configured + LAN locked + valid cookie), or the
    LANTERN_UPDATE_TOKEN env token via X-Lantern-Update-Token."""
    expected = os.environ.get("LANTERN_UPDATE_TOKEN", "")
    if expected and token_header and secrets.compare_digest(token_header, expected):
        return True, "token"
    try:
        if ipaddress.ip_address(ip).is_loopback:
            return True, "loopback"
    except ValueError:
        return False, "Invalid client address."
    if access is not None and getattr(access, "configured", False) \
            and access.required(ip) and access.permitted(ip, cookie or ""):
        return True, "terminal-password session"
    return False, ("Update requires localhost, a terminal-password sign-in, "
                   "or LANTERN_UPDATE_TOKEN. LAN/trusted-network alone is not auth.")


def apply_update(repo: Optional[Path] = None, *,
                 restart: Optional[Callable[[str, str], tuple[bool, str]]] = None,
                 uv_cmd: Optional[list[str]] = None,
                 lock_transferred_on_restart: bool = False) -> dict[str, Any]:
    """Fetch + ff-only + uv sync + restart callback(new_head, prev_head).

    The restart callback performs the detached restart + health check and
    returns (ok, detail). On uv/restart failure: rollback to prev HEAD
    (clean-tree re-checked) + uv sync + restart(old).
    """
    repo = repo or repo_dir()
    if not _LOCK.acquire(blocking=False):
        return {"ok": False, "phase": "failed", "error": "An update is already running."}
    lock_file, token, lock_error = acquire_file_lock(repo)
    if lock_error:
        _LOCK.release()
        return {"ok": False, "phase": "failed", "step": "checking", "error": lock_error}
    transferred = False
    try:
        result = _apply_locked(repo, restart=restart, uv_cmd=uv_cmd)
        # Restart helper owns (and removes) the lock once spawned; the
        # owner pid exiting also makes a leftover lock stealable.
        transferred = bool(lock_transferred_on_restart and result.get("ok")
                           and result.get("new_head") != result.get("prev_head"))
        return result
    finally:
        if not transferred:
            release_file_lock(lock_file, token)
        _LOCK.release()


def _fail(step: str, error: str, stderr: str = "", **extra: Any) -> dict[str, Any]:
    _set_state(phase="failed", step=step, error=error, stderr_tail=stderr[-800:])
    return {"ok": False, "phase": "failed", "step": step, "error": error,
            "stderr_tail": stderr[-800:], **extra}


def _rollback(repo: Path, prev: str, uv_cmd: list[str],
              restart: Optional[Callable[[str, str], tuple[bool, str]]]) -> str:
    dirty = dirty_tracked(repo)
    if dirty:
        return f"rollback aborted: tree became dirty during update: {dirty[:10]}"
    rc, _, err = git(repo, "reset", "--hard", prev, timeout=120)
    if rc != 0:
        return f"rollback reset failed: {err.strip()[-300:]}"
    rc, _, err = run_argv(uv_cmd, repo, timeout=600)
    if rc != 0:
        return f"rolled back to {prev[:8]} but uv sync failed: {err.strip()[-300:]}"
    if restart is not None:
        ok, detail = restart(prev, prev)
        if not ok:
            return f"rolled back to {prev[:8]} but restart failed: {detail[-300:]}"
    return f"rolled back to {prev[:8]}"


def _apply_locked(repo: Path, *, restart, uv_cmd) -> dict[str, Any]:
    uv_cmd = uv_cmd or _uv_cmd(repo)
    _set_state(phase="checking", step="checking", error="", stderr_tail="", rollback="")
    st = status(repo)
    if st["detached"]:
        return _fail("checking", "Detached HEAD: update refused.")
    if not st["upstream"]:
        return _fail("checking", "No upstream branch configured: update refused.")
    if st["dirty"]:
        return _fail("checking", "Working tree has uncommitted tracked changes; "
                                 "commit or discard them first (nothing was stashed).",
                     dirty=st["dirty"])
    prev = st["head"]
    _set_state(prev_head=prev, phase="fetching", step="fetching")
    rc, _, err = git(repo, "fetch", "--prune", st["remote"], timeout=180)
    if rc != 0:
        return _fail("fetching", "git fetch failed.", err)
    st = status(repo)
    if st["diverged"]:
        return _fail("checking", f"History diverged (ahead {st['ahead']}, behind {st['behind']}): "
                                 "fast-forward impossible, update refused.")
    if st["behind"] == 0:
        _set_state(phase="done", step="done", new_head=prev)
        return {"ok": True, "phase": "done", "step": "done", "already_up_to_date": True,
                "prev_head": prev, "new_head": prev, "status": st}
    _set_state(phase="pulling", step="pulling")
    rc, _, err = git(repo, "merge", "--ff-only", st["upstream"], timeout=180)
    if rc != 0:
        return _fail("pulling", "Fast-forward merge failed.", err, prev_head=prev)
    new_head = _out(repo, "rev-parse", "HEAD")
    _set_state(new_head=new_head, phase="syncing", step="syncing")
    rc, out, err = run_argv(uv_cmd, repo, timeout=600)
    if rc != 0:
        rb = _rollback(repo, prev, uv_cmd, restart)
        _set_state(rollback=rb)
        return _fail("syncing", "uv sync failed after pull.", err or out,
                     prev_head=prev, new_head=new_head, rollback=rb)
    if restart is not None:
        _set_state(phase="restarting", step="restarting")
        ok, detail = restart(new_head, prev)
        if not ok:
            rb = _rollback(repo, prev, uv_cmd, restart)
            _set_state(rollback=rb)
            return _fail("restarting", "Restart/health check failed.", detail,
                         prev_head=prev, new_head=new_head, rollback=rb)
    _set_state(phase="done", step="done")
    return {"ok": True, "phase": "done", "step": "done", "prev_head": prev,
            "new_head": new_head, "status": status(repo)}


def trusted_client(ip: str) -> bool:
    """Read-only status visibility only. NOT auth for check/apply:
    see authorized_update()."""
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    if addr.is_loopback or addr.is_private or addr.is_link_local:
        return True
    return addr in ipaddress.ip_network("100.64.0.0/10")
