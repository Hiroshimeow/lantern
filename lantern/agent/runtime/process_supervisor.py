"""Cross-platform lifecycle management for the Pi RPC process."""
from __future__ import annotations

import os
import subprocess
import sys
import time
from typing import Any, Callable, Mapping, Optional, Sequence


class PiProcessSupervisor:
    """Spawn and stop Pi processes without owning higher-level retry policy.

    Command construction, unsupported-flag recovery, session repair, and event
    handling remain in the Pi runtime/facade. This class owns only portable
    process mechanics so those policies can be tested independently.
    """

    def __init__(
        self,
        *,
        platform: Optional[str] = None,
        subprocess_api: Any = subprocess,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.platform = self._normalize_platform(platform)
        self._subprocess = subprocess_api
        self._sleep = sleep

    @staticmethod
    def _normalize_platform(value: Optional[str]) -> str:
        raw = str(value or "").strip().lower()
        if raw in {"win", "win32", "windows", "nt"}:
            return "windows"
        if raw in {"darwin", "mac", "macos", "osx"}:
            return "macos"
        if raw in {"linux", "posix"}:
            return "linux"
        if raw:
            raise ValueError(f"unsupported platform: {value}")
        if os.name == "nt":
            return "windows"
        if sys.platform == "darwin":
            return "macos"
        return "linux"

    def hidden_startupinfo(self) -> Any:
        """Return Windows hidden-console startup metadata when available."""
        if self.platform != "windows" or not hasattr(self._subprocess, "STARTUPINFO"):
            return None
        info = self._subprocess.STARTUPINFO()
        info.dwFlags |= getattr(self._subprocess, "STARTF_USESHOWWINDOW", 1)
        info.wShowWindow = getattr(self._subprocess, "SW_HIDE", 0)
        return info

    def spawn(
        self,
        argv: Sequence[str],
        *,
        cwd: str,
        env: Mapping[str, str],
        startupinfo: Any = None,
    ) -> Any:
        """Start one UTF-8 line-buffered Pi RPC child process."""
        return self._subprocess.Popen(
            list(argv),
            cwd=cwd,
            stdin=self._subprocess.PIPE,
            stdout=self._subprocess.PIPE,
            stderr=self._subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            startupinfo=startupinfo,
            env=env,
        )

    @staticmethod
    def _poll(process: Any) -> Optional[int]:
        try:
            return process.poll()
        except Exception:
            return None

    def is_running(self, process: Any) -> bool:
        return process is not None and self._poll(process) is None

    def wait_for_early_exit(
        self,
        process: Any,
        *,
        checks: int = 8,
        interval: float = 0.04,
    ) -> Optional[int]:
        """Poll briefly after spawn so immediate CLI failures can be classified."""
        for _ in range(max(0, int(checks))):
            code = self._poll(process)
            if code is not None:
                return code
            self._sleep(max(0.0, float(interval)))
        return self._poll(process)

    @staticmethod
    def _close_stream(stream: Any) -> None:
        if stream is None:
            return
        try:
            stream.close()
        except Exception:
            pass

    def _kill_windows_tree(self, process: Any) -> None:
        pid = getattr(process, "pid", None)
        if not pid:
            return
        try:
            self._subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(pid)],
                capture_output=True,
                timeout=2.5,
            )
        except Exception:
            pass

    def stop(
        self,
        process: Any,
        *,
        graceful_timeout: float = 2.0,
        kill_timeout: float = 1.0,
        kill_tree: bool = True,
    ) -> Optional[int]:
        """Stop one process, escalating from tree/terminate to kill as needed."""
        if process is None:
            return None

        self._close_stream(getattr(process, "stdin", None))
        code = self._poll(process)

        if code is None and self.platform == "windows" and kill_tree:
            self._kill_windows_tree(process)
            code = self._poll(process)

        if code is None:
            try:
                process.terminate()
                code = process.wait(timeout=max(0.0, float(graceful_timeout)))
            except Exception:
                try:
                    process.kill()
                    code = process.wait(timeout=max(0.0, float(kill_timeout)))
                except Exception:
                    code = self._poll(process)

        self._close_stream(getattr(process, "stdout", None))
        self._close_stream(getattr(process, "stderr", None))
        return code
