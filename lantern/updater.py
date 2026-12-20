"""Safe self-update for Lantern (Settings > Check for updates).

Flow: git fetch -> fast-forward only -> uv sync -> detached restart helper
-> health check. Refuses dirty tracked trees, detached HEAD, missing
upstream and diverged histories. Never stashes or deletes user work;
untracked files are preserved, and path collisions with update/rollback
targets fail closed. On failure it rolls back only after re-verifying
the target cannot overwrite untracked data.
"""
from __future__ import annotations

import errno
import hashlib
import ipaddress
import json
import os
import re
import secrets
import shutil
import subprocess
import threading
import time
from bisect import bisect_left
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Optional

_LOCK = threading.Lock()
_STATE: dict[str, Any] = {"phase": "idle", "step": "", "error": "", "stderr_tail": "",
                          "prev_head": "", "new_head": "", "rollback": "", "updated_at": 0}


def repo_dir() -> Path:
    override = os.environ.get("LANTERN_REPO_DIR")
    if override:
        return Path(override).expanduser().resolve()
    return Path(__file__).resolve().parents[1]


def _env() -> dict[str, str]:
    env = dict(os.environ)
    for name in (
        "PYTHONHOME", "PYTHONPATH", "GIT_SSL_NO_VERIFY", "GIT_SSL_CERT",
        "GIT_SSL_KEY", "GIT_SSL_CAINFO", "GIT_SSH", "GIT_SSH_COMMAND",
        "GIT_ASKPASS", "SSH_ASKPASS", "GIT_PROXY_COMMAND", "GIT_EXEC_PATH",
        "GIT_TEMPLATE_DIR", "GIT_CONFIG_COUNT", "GIT_CONFIG_GLOBAL",
        "GIT_CONFIG_SYSTEM", "GIT_CONFIG_NOSYSTEM", "GIT_DIR", "GIT_WORK_TREE",
        "GIT_COMMON_DIR", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY",
        "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_NAMESPACE", "GIT_EXTERNAL_DIFF",
        "GIT_PAGER", "PAGER", "GIT_EDITOR", "GIT_SEQUENCE_EDITOR",
    ):
        env.pop(name, None)
    for name in tuple(env):
        if name.startswith(("GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_", "GIT_TRACE")):
            env.pop(name, None)
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    env["GIT_CONFIG_GLOBAL"] = os.devnull
    env["GIT_CONFIG_SYSTEM"] = os.devnull
    env["GIT_TERMINAL_PROMPT"] = "0"
    return env


# Fixed-name command/config execution hooks are neutralized for every updater Git call.
# core.editor is intentionally omitted: updater merges are --ff-only and cannot invoke it.
_GIT_CONFIG_OVERRIDES = (
    ("core.sshCommand", "ssh"),
    ("core.gitProxy", ""),
    ("credential.helper", ""),
    ("core.fsmonitor", "false"),
    ("core.hooksPath", "NUL"),
    ("core.alternateRefsCommand", ""),
    ("core.pager", "cat"),
    ("diff.external", ""),
    ("http.sslVerify", "true"),
    ("protocol.ext.allow", "never"),
)


def run_argv(argv: list[str], cwd: Path, timeout: int = 120) -> tuple[int, str, str]:
    try:
        p = subprocess.run(argv, cwd=str(cwd), capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout, env=_env())
        return p.returncode, p.stdout or "", p.stderr or ""
    except subprocess.TimeoutExpired as exc:
        return 124, exc.stdout or "", f"timeout after {timeout}s"
    except OSError as exc:
        return 127, "", str(exc)


_AUTOCRLF_BY_REPO: dict[str, str] = {}


def _user_autocrlf(repo: Path) -> str:
    """core.autocrlf as the user's own git resolves it for this checkout.

    Git for Windows sets it system-wide; checkouts then hold CRLF while blobs stay LF.
    Without it, git re-hashes a touched CRLF file as changed and the updater refuses
    every update. Only this one line-ending setting is carried over; every other
    system/global setting stays neutralised by _env().
    """
    key = str(repo)
    if key not in _AUTOCRLF_BY_REPO:
        try:
            probe = subprocess.run(["git", "-C", key, "config", "--get", "core.autocrlf"],
                                   capture_output=True, text=True, timeout=30)
            value = probe.stdout.strip().lower() if probe.returncode == 0 else ""
        except (OSError, subprocess.TimeoutExpired):
            value = ""
        _AUTOCRLF_BY_REPO[key] = value if value in ("true", "input", "false") else ""
    return _AUTOCRLF_BY_REPO[key]


def _git_config_args(repo: Path) -> list[str]:
    args = [part for key, value in _GIT_CONFIG_OVERRIDES
            for part in ("-c", f"{key}={value}")]
    autocrlf = _user_autocrlf(repo)
    if autocrlf:
        args += ["-c", f"core.autocrlf={autocrlf}"]
    return args


def git(repo: Path, *args: str, timeout: int = 120) -> tuple[int, str, str]:
    # Repo-local parameterized command keys remain trusted: write access to this
    # updater-managed checkout already grants write access to the updater code.
    return run_argv(["git", *_git_config_args(repo), *args], repo, timeout)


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
        if code != "??":
            dirty.append(path)
    return dirty


def untracked_paths(repo: Path) -> list[str]:
    """Return all untracked paths, including ignored user data."""
    rc, out, _ = git(repo, "ls-files", "--others", "-z")
    if rc != 0:
        return ["<git untracked-path inspection failed>"]
    return [path for path in out.split("\0") if path]


def untracked_conflicts(repo: Path, target_ref: str) -> list[str]:
    """Find untracked files that target_ref would overwrite or remove."""
    rc, out, _ = git(repo, "ls-tree", "-r", "--name-only", "-z", target_ref)
    if rc != 0:
        return ["<git target-tree inspection failed>"]
    target_paths = sorted(path.casefold()
                          for path in out.split("\0") if path)
    target_set = set(target_paths)
    conflicts = []
    for raw_path in untracked_paths(repo):
        path = raw_path.casefold()
        if path.startswith("./"):
            path = path[2:]
        if path in target_set:
            conflicts.append(raw_path)
            continue
        parts = path.split("/")
        if any("/".join(parts[:index]) in target_set
               for index in range(1, len(parts))):
            conflicts.append(raw_path)
            continue
        child_index = bisect_left(target_paths, path + "/")
        if child_index < len(target_paths) and target_paths[child_index].startswith(path + "/"):
            conflicts.append(raw_path)
    return conflicts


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
    upstream_sha = ""
    if upstream:
        candidate = _out(repo, "rev-parse", "--verify", f"{upstream}^{{commit}}")
        if re.fullmatch(r"[0-9a-fA-F]{40}", candidate):
            upstream_sha = candidate.lower()
    ahead = behind = 0
    commits: list[dict[str, str]] = []
    diverged = False
    if upstream_sha and head:
        counts = _out(repo, "rev-list", "--left-right", "--count", f"HEAD...{upstream_sha}")
        parts = counts.split()
        if len(parts) == 2:
            ahead, behind = int(parts[0]), int(parts[1])
        diverged = ahead > 0 and behind > 0
        if behind:
            log = _out(repo, "log", "--max-count=20",
                       "--format=%H%x1f%ad%x1f%s", "--date=iso-strict", f"HEAD..{upstream_sha}")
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
        "upstream_sha": upstream_sha,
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
    uv = shutil.which("uv") or "uv"
    default = [uv, "sync", "--locked", "--offline"]
    override = os.environ.get("LANTERN_UPDATE_UV_CMD")
    if not override:
        return default
    try:
        command = json.loads(override)
    except (TypeError, ValueError, RecursionError):
        return default
    if (not isinstance(command, list) or not command
            or any(not isinstance(part, str) or not part.strip() for part in command)):
        return default
    return command


def lock_path(repo: Path) -> Path:
    git_dir = _out(repo, "rev-parse", "--git-dir")
    base = Path(git_dir) if git_dir else repo / ".git"
    if not base.is_absolute():
        base = repo / base
    return base / "lantern-update.lock"


@contextmanager
def _lock_guard(path: Path):
    """Serialize lock metadata inspection/replacement across processes."""
    guard_path = Path(str(path) + ".guard")
    guard_path.parent.mkdir(parents=True, exist_ok=True)
    with guard_path.open("a+b") as guard:
        if os.name == "nt":
            import msvcrt
            guard.seek(0, os.SEEK_END)
            if guard.tell() == 0:
                guard.write(b"\0")
                guard.flush()
            guard.seek(0)
            msvcrt.locking(guard.fileno(), msvcrt.LK_LOCK, 1)
            try:
                yield
            finally:
                guard.seek(0)
                msvcrt.locking(guard.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(guard.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(guard.fileno(), fcntl.LOCK_UN)


def _windows_process_details(pid: int) -> tuple[str, Optional[str]]:
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.WaitForSingleObject.restype = wintypes.DWORD
    kernel32.GetProcessTimes.argtypes = [
        wintypes.HANDLE, ctypes.POINTER(wintypes.FILETIME),
        ctypes.POINTER(wintypes.FILETIME), ctypes.POINTER(wintypes.FILETIME),
        ctypes.POINTER(wintypes.FILETIME)]
    kernel32.GetProcessTimes.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel32.OpenProcess(0x1000 | 0x00100000, False, pid)
    if not handle:
        error = ctypes.get_last_error()
        return ("dead", None) if error in (87, 1168) else ("unknown", None)
    try:
        wait = kernel32.WaitForSingleObject(handle, 0)
        if wait == 0:
            return "dead", None
        if wait != 0x102:  # WAIT_TIMEOUT: process is still running
            return "unknown", None
        creation = wintypes.FILETIME()
        exit_time = wintypes.FILETIME()
        kernel_time = wintypes.FILETIME()
        user_time = wintypes.FILETIME()
        if not kernel32.GetProcessTimes(handle, ctypes.byref(creation),
                                        ctypes.byref(exit_time),
                                        ctypes.byref(kernel_time),
                                        ctypes.byref(user_time)):
            return "unknown", None
        identity = f"{creation.dwHighDateTime:08x}{creation.dwLowDateTime:08x}"
        return "alive", identity
    finally:
        kernel32.CloseHandle(handle)


def _process_start_identity(pid: int) -> Optional[str]:
    """Return an OS process-start identity; None means inspection is ambiguous."""
    if pid <= 0:
        return None
    if os.name == "nt":
        state, identity = _windows_process_details(pid)
        return identity if state == "alive" else None
    if os.path.exists(f"/proc/{pid}/stat"):
        try:
            stat = Path(f"/proc/{pid}/stat").read_text(encoding="ascii")
            fields = stat[stat.rfind(")") + 2:].split()
            return fields[19]  # Linux /proc stat field 22: process start ticks
        except (OSError, IndexError):
            return None
    try:
        result = subprocess.run(["ps", "-o", "lstart=", "-p", str(pid)],
                                capture_output=True, text=True, timeout=3)
        identity = result.stdout.strip()
        return f"ps:{identity}" if result.returncode == 0 and identity else None
    except (OSError, subprocess.TimeoutExpired):
        return None


def _process_state(pid: int, expected_identity: str) -> str:
    """Return alive, dead, reused, or unknown; ambiguous states fail closed."""
    if pid <= 0 or not expected_identity:
        return "unknown"
    if os.name == "nt":
        state, actual_identity = _windows_process_details(pid)
        if state != "alive":
            return state
        return "alive" if actual_identity == expected_identity else "reused"
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return "dead"
    except PermissionError:
        return "unknown"
    except OSError as exc:
        if exc.errno == errno.ESRCH:
            return "dead"
        return "unknown"
    actual_identity = _process_start_identity(pid)
    if actual_identity is None:
        return "unknown"
    return "alive" if actual_identity == expected_identity else "reused"


def _read_lock(path: Path) -> tuple[Optional[dict[str, Any]], str]:
    try:
        info = json.loads(path.read_text(encoding="utf-8"))
        if (not isinstance(info, dict) or not isinstance(info.get("token"), str)
                or not info["token"] or type(info.get("pid")) is not int
                or info["pid"] <= 0 or not isinstance(info.get("process_start"), str)
                or not info["process_start"] or type(info.get("created_at")) is not int
                or info["created_at"] < 0 or info.get("owner") not in ("server", "helper")
                or not isinstance(info.get("handoff_pending"), bool)):
            return None, "Update lock metadata is malformed; refusing to replace it."
        return info, ""
    except (OSError, ValueError, TypeError):
        return None, "Update lock metadata is unreadable; refusing to replace it."


def _write_lock(path: Path, info: dict[str, Any]) -> None:
    temp = Path(str(path) + "." + secrets.token_hex(8) + ".tmp")
    try:
        temp.write_text(json.dumps(info), encoding="utf-8")
        os.replace(temp, path)
    finally:
        try:
            temp.unlink()
        except FileNotFoundError:
            pass


def acquire_file_lock(repo: Path, *, handoff_pending: bool = False
                      ) -> tuple[Optional[Path], str, str]:
    """Acquire an exclusive process lock; never age-steal a live/ambiguous owner."""
    path = lock_path(repo)
    token = secrets.token_hex(16)
    identity = _process_start_identity(os.getpid())
    if identity is None:
        return None, "", "Could not identify this process; update lock acquisition refused."
    try:
        with _lock_guard(path):
            path.parent.mkdir(parents=True, exist_ok=True)
            if path.exists():
                info, error = _read_lock(path)
                if error:
                    return None, "", error
                owner = info["pid"]
                state = _process_state(owner, info["process_start"])
                if state != "dead":
                    return None, "", f"An update is already running or its owner is ambiguous (pid {owner})."
                age = int(time.time()) - info["created_at"]
                if info["handoff_pending"] and age < 1800:
                    return None, "", "Update helper handoff is pending; refusing to steal its lock."
                if age < 1800:
                    return None, "", f"An update lock for dead owner {owner} is still in its recovery grace period."
                path.unlink()
            fd = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(json.dumps({"pid": os.getpid(), "process_start": identity,
                                     "token": token, "created_at": int(time.time()),
                                     "owner": "server", "handoff_pending": handoff_pending}))
                fh.flush()
                os.fsync(fh.fileno())
            return path, token, ""
    except OSError as exc:
        return None, "", f"Could not create update lock: {exc}"


def transfer_file_lock(path: Path, expected_owner_pid: int,
                       new_owner_pid: int) -> tuple[str, str]:
    """Atomically transfer a pending server lock to its detached helper."""
    try:
        new_identity = _process_start_identity(new_owner_pid)
        if new_identity is None:
            return "", "Could not identify detached helper process; lock transfer refused."
        with _lock_guard(path):
            info, error = _read_lock(path)
            if error:
                return "", error
            if (info["pid"] != expected_owner_pid or info.get("owner") != "server"
                    or not info["handoff_pending"]):
                return "", "Update lock is not owned by the expected server handoff."
            owner_state = _process_state(expected_owner_pid, info["process_start"])
            if owner_state not in ("alive", "dead"):
                return "", "Original server ownership is ambiguous or PID was reused; lock transfer refused."
            info.update(pid=new_owner_pid, process_start=new_identity,
                        owner="helper", handoff_pending=False)
            _write_lock(path, info)
            return info["token"], ""
    except OSError as exc:
        return "", f"Could not transfer update lock: {exc}"


def release_file_lock(path: Optional[Path], token: str, *,
                      owner_pid: Optional[int] = None,
                      owner_identity: Optional[str] = None) -> None:
    if not path or not token:
        return
    expected_pid = os.getpid() if owner_pid is None else owner_pid
    expected_identity = owner_identity or _process_start_identity(expected_pid)
    if expected_identity is None:
        return
    try:
        with _lock_guard(path):
            info, error = _read_lock(path)
            if error:
                return
            if (info["token"] == token and info["pid"] == expected_pid
                    and info["process_start"] == expected_identity):
                path.unlink()
    except OSError:
        pass


def _terminal_session_matches_peer(access: Any, ip: str, cookie: str) -> bool:
    """Validate a terminal cookie without TerminalAccess's local bypass.

    A same-host reverse proxy makes the socket peer loopback even for remote
    clients. In that case the regular ``permitted`` method intentionally
    bypasses cookie checks for local UX, so validate its existing session
    record directly and keep the original peer-IP binding.
    """
    if access is None or not getattr(access, "configured", False):
        return False
    cookie_token = getattr(access, "cookie_token", None)
    sessions = getattr(access, "sessions", None)
    lock = getattr(access, "lock", None)
    if not callable(cookie_token) or not isinstance(sessions, dict) or lock is None:
        return False
    token = cookie_token(cookie or "")
    if not token:
        return False
    digest = hashlib.sha256(token.encode("ascii", "ignore")).hexdigest()
    with lock:
        entry = sessions.get(digest)
        if not entry:
            return False
        expiry, binding = entry
        if expiry <= time.time():
            sessions.pop(digest, None)
            return False
        return isinstance(binding, str) and secrets.compare_digest(binding, ip)


def is_loopback_host_authority(host: Optional[str]) -> bool:
    """Return whether a raw HTTP Host authority is strictly loopback-only.

    This is deliberately not a DNS lookup: names other than localhost never
    qualify, preventing a rebinding hostname from inheriting the loopback
    peer shortcut. Invalid/ambiguous authority syntax fails closed.
    """
    if not isinstance(host, str) or not host or host != host.strip():
        return False
    if any(ord(char) <= 32 or ord(char) >= 127 for char in host):
        return False

    hostname = host
    if host.startswith("["):
        closing = host.find("]")
        if closing < 0:
            return False
        hostname = host[1:closing]
        suffix = host[closing + 1:]
        if suffix:
            port = suffix[1:] if suffix.startswith(":") else ""
            if not port or len(port) > 5 or not port.isascii() or not port.isdigit():
                return False
            if not 1 <= int(port) <= 65535:
                return False
        try:
            address = ipaddress.ip_address(hostname)
        except ValueError:
            return False
        return address.version == 6 and address.is_loopback
    if host.count(":") > 1 or "@" in host or any(c in host for c in "/\\?#"):
        return False
    if ":" in host:
        hostname, port = host.rsplit(":", 1)
        if not port or len(port) > 5 or not port.isascii() or not port.isdigit():
            return False
        if not 1 <= int(port) <= 65535:
            return False
    if not hostname:
        return False
    hostname = hostname[:-1] if hostname.endswith(".") else hostname
    if hostname.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(hostname).is_loopback
    except ValueError:
        return False


def authorized_update(ip: str, access: Any = None, cookie: str = "",
                      token_header: str = "", *,
                      forwarded_headers: bool = False,
                      loopback_host_authority: bool = True) -> tuple[bool, str]:
    """Fail-closed auth for check/apply.

    Forwarding headers are never parsed or trusted. Their presence, or a
    non-loopback/invalid Host authority, disables only the loopback shortcut;
    token and valid terminal sessions still work. The Host argument defaults
    to True for backward compatibility with existing direct callers.
    """
    expected = os.environ.get("LANTERN_UPDATE_TOKEN", "")
    if expected and token_header and secrets.compare_digest(token_header, expected):
        return True, "token"
    try:
        is_loopback = ipaddress.ip_address(ip).is_loopback
    except ValueError:
        return False, "Invalid client address."
    if is_loopback:
        if not forwarded_headers and loopback_host_authority:
            return True, "loopback peer and loopback Host authority"
        if _terminal_session_matches_peer(access, ip, cookie or ""):
            return True, "terminal-password session"
        if forwarded_headers:
            return False, ("Proxy-forwarded headers are present; loopback alone is not "
                           "update authorization. Use a valid terminal-password session "
                           "or LANTERN_UPDATE_TOKEN.")
        return False, ("Loopback peer with a non-loopback or invalid Host authority "
                       "is not update authorization (DNS rebinding protection). Use "
                       "a valid terminal-password session or LANTERN_UPDATE_TOKEN.")
    if access is not None and getattr(access, "configured", False) \
            and access.required(ip) and access.permitted(ip, cookie or ""):
        return True, "terminal-password session"
    return False, ("Update requires localhost without proxy-forwarded headers, a "
                   "terminal-password sign-in, or LANTERN_UPDATE_TOKEN. "
                   "LAN/trusted-network alone is not auth.")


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
    lock_file, token, lock_error = acquire_file_lock(
        repo, handoff_pending=lock_transferred_on_restart)
    if lock_error:
        _LOCK.release()
        return {"ok": False, "phase": "failed", "step": "checking", "error": lock_error}
    transferred = False
    try:
        result = _apply_locked(repo, restart=restart, uv_cmd=uv_cmd)
        # The detached helper releases only its transferred token/owner.
        # A dead pending handoff is protected during the 1800-second grace period, then reclaimable.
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
    conflicts = untracked_conflicts(repo, prev)
    if dirty or conflicts:
        return (f"rollback aborted: tree became dirty during update: tracked={dirty[:10]} "
                f"untracked_conflicts={conflicts[:10]}")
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
    if not (repo / "uv.lock").is_file():
        head = _out(repo, "rev-parse", "HEAD")
        if head:
            return _fail(
                "checking",
                "Dependency-lock verification failed: uv.lock is missing; "
                "nothing was merged and HEAD remains unchanged.",
                prev_head=head, new_head=head)
        return _fail(
            "checking",
            "Dependency-lock verification failed: uv.lock is missing; "
            "nothing was merged, but HEAD could not be verified.")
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
    pinned_target = _out(repo, "rev-parse", "--verify", f"{st['upstream']}^{{commit}}")
    if (not re.fullmatch(r"[0-9a-fA-F]{40}", pinned_target)
            or not st.get("upstream_sha")
            or pinned_target.lower() != st["upstream_sha"]):
        return _fail("checking", "Provenance/target verification failed; nothing was merged.",
                     prev_head=prev, pinned_target=pinned_target or "")
    pinned_target = pinned_target.lower()
    if st["diverged"]:
        return _fail("checking", f"History diverged (ahead {st['ahead']}, behind {st['behind']}): "
                                 "fast-forward impossible, update refused.")
    if st["behind"] > 0:
        ancestor_rc, _, ancestor_err = git(repo, "merge-base", "--is-ancestor", prev, pinned_target)
        ahead_count = _out(repo, "rev-list", "--count", f"{pinned_target}..{prev}")
        behind_count = _out(repo, "rev-list", "--count", f"{prev}..{pinned_target}")
        if (ancestor_rc != 0 or not ahead_count.isdigit() or not behind_count.isdigit()
                or int(ahead_count) != st["ahead"] or int(behind_count) != st["behind"]):
            detail = ancestor_err.strip() or (
                f"pinned target counts differ from status (ahead={ahead_count!r}, "
                f"behind={behind_count!r}; status ahead={st['ahead']}, behind={st['behind']})")
            return _fail("checking", f"Provenance/target verification failed; nothing was merged. {detail}",
                         prev_head=prev, pinned_target=pinned_target)
        conflicts = untracked_conflicts(repo, pinned_target)
        if conflicts:
            return _fail("checking", "Untracked user data conflicts with the update target; "
                                     "update refused without modifying those files.",
                         untracked_conflicts=conflicts[:20])
    if st["behind"] == 0:
        _set_state(phase="done", step="done", new_head=prev)
        return {"ok": True, "phase": "done", "step": "done", "already_up_to_date": True,
                "prev_head": prev, "new_head": prev, "status": st}
    _set_state(phase="pulling", step="pulling")
    rc, _, err = git(repo, "merge", "--ff-only", pinned_target, timeout=180)
    if rc != 0:
        return _fail("pulling", "Fast-forward merge failed.", err, prev_head=prev)
    new_head = _out(repo, "rev-parse", "HEAD")
    if new_head.lower() != pinned_target:
        rb = _rollback(repo, prev, uv_cmd, restart)
        _set_state(rollback=rb, new_head=new_head)
        return _fail("provenance", "Provenance verification failed: post-merge HEAD does not "
                     "equal the pinned target; rollback attempted.", prev_head=prev,
                     new_head=new_head, pinned_target=pinned_target, rollback=rb)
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
