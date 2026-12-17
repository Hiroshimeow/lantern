from __future__ import annotations

import unittest

from lantern.agent.runtime.process_supervisor import PiProcessSupervisor


class _Stream:
    def __init__(self, *, close_error: BaseException | None = None) -> None:
        self.close_calls = 0
        self.close_error = close_error

    def close(self) -> None:
        self.close_calls += 1
        if self.close_error is not None:
            raise self.close_error


class _Process:
    def __init__(
        self,
        *,
        pid: int = 4321,
        poll_result=None,
        wait_results: list[object] | None = None,
    ) -> None:
        self.pid = pid
        self.stdin = _Stream()
        self.stdout = _Stream()
        self.stderr = _Stream()
        self.poll_result = poll_result
        self.wait_results = list(wait_results or [0])
        self.terminate_calls = 0
        self.kill_calls = 0
        self.wait_timeouts: list[float] = []

    def poll(self):
        return self.poll_result

    def terminate(self) -> None:
        self.terminate_calls += 1

    def kill(self) -> None:
        self.kill_calls += 1

    def wait(self, timeout: float):
        self.wait_timeouts.append(timeout)
        result = self.wait_results.pop(0) if self.wait_results else 0
        if isinstance(result, BaseException):
            raise result
        self.poll_result = result
        return result


class _StartupInfo:
    def __init__(self) -> None:
        self.dwFlags = 4
        self.wShowWindow = -1


class _SubprocessApi:
    PIPE = object()
    STARTF_USESHOWWINDOW = 8
    SW_HIDE = 0
    STARTUPINFO = _StartupInfo

    def __init__(self) -> None:
        self.popen_calls: list[tuple[list[str], dict]] = []
        self.run_calls: list[tuple[list[str], dict]] = []
        self.next_process = _Process()
        self.kill_process_on_run = False

    def Popen(self, argv, **kwargs):
        self.popen_calls.append((list(argv), dict(kwargs)))
        return self.next_process

    def run(self, argv, **kwargs):
        self.run_calls.append((list(argv), dict(kwargs)))
        if self.kill_process_on_run:
            self.next_process.poll_result = 1
        return object()


class PiProcessSupervisorTests(unittest.TestCase):
    def test_spawn_uses_utf8_text_pipes_and_preserves_arguments(self) -> None:
        api = _SubprocessApi()
        supervisor = PiProcessSupervisor(platform="linux", subprocess_api=api)
        env = {"PYTHONUTF8": "1"}

        process = supervisor.spawn(
            ["pi", "--mode", "rpc"],
            cwd="C:/repo with spaces",
            env=env,
            startupinfo="hidden",
        )

        self.assertIs(process, api.next_process)
        argv, kwargs = api.popen_calls[0]
        self.assertEqual(argv, ["pi", "--mode", "rpc"])
        self.assertEqual(kwargs["cwd"], "C:/repo with spaces")
        self.assertIs(kwargs["env"], env)
        self.assertEqual(kwargs["startupinfo"], "hidden")
        self.assertIs(kwargs["stdin"], api.PIPE)
        self.assertIs(kwargs["stdout"], api.PIPE)
        self.assertIs(kwargs["stderr"], api.PIPE)
        self.assertTrue(kwargs["text"])
        self.assertEqual(kwargs["encoding"], "utf-8")
        self.assertEqual(kwargs["errors"], "replace")
        self.assertEqual(kwargs["bufsize"], 1)

    def test_hidden_startupinfo_is_windows_only(self) -> None:
        api = _SubprocessApi()
        windows = PiProcessSupervisor(platform="windows", subprocess_api=api)
        linux = PiProcessSupervisor(platform="linux", subprocess_api=api)

        info = windows.hidden_startupinfo()

        self.assertIsInstance(info, _StartupInfo)
        self.assertEqual(info.dwFlags, 12)
        self.assertEqual(info.wShowWindow, 0)
        self.assertIsNone(linux.hidden_startupinfo())

    def test_wait_for_early_exit_is_bounded(self) -> None:
        sleeps: list[float] = []
        process = _Process(poll_result=None)
        supervisor = PiProcessSupervisor(
            platform="linux",
            subprocess_api=_SubprocessApi(),
            sleep=sleeps.append,
        )

        result = supervisor.wait_for_early_exit(process, checks=3, interval=0.04)

        self.assertIsNone(result)
        self.assertEqual(sleeps, [0.04, 0.04, 0.04])

    def test_wait_for_early_exit_returns_without_extra_sleep(self) -> None:
        sleeps: list[float] = []
        process = _Process(poll_result=7)
        supervisor = PiProcessSupervisor(
            platform="macos",
            subprocess_api=_SubprocessApi(),
            sleep=sleeps.append,
        )

        self.assertEqual(supervisor.wait_for_early_exit(process), 7)
        self.assertEqual(sleeps, [])

    def test_stop_posix_closes_streams_and_terminates(self) -> None:
        process = _Process(poll_result=None, wait_results=[0])
        supervisor = PiProcessSupervisor(platform="linux", subprocess_api=_SubprocessApi())

        result = supervisor.stop(process, graceful_timeout=1.5, kill_timeout=0.5)

        self.assertEqual(result, 0)
        self.assertEqual(process.terminate_calls, 1)
        self.assertEqual(process.kill_calls, 0)
        self.assertEqual(process.wait_timeouts, [1.5])
        self.assertEqual(process.stdin.close_calls, 1)
        self.assertEqual(process.stdout.close_calls, 1)
        self.assertEqual(process.stderr.close_calls, 1)

    def test_stop_falls_back_to_kill_after_terminate_wait_failure(self) -> None:
        process = _Process(
            poll_result=None,
            wait_results=[TimeoutError("still running"), 9],
        )
        supervisor = PiProcessSupervisor(platform="macos", subprocess_api=_SubprocessApi())

        result = supervisor.stop(process, graceful_timeout=2.0, kill_timeout=0.75)

        self.assertEqual(result, 9)
        self.assertEqual(process.terminate_calls, 1)
        self.assertEqual(process.kill_calls, 1)
        self.assertEqual(process.wait_timeouts, [2.0, 0.75])

    def test_stop_windows_requests_exact_tree_kill_command_once(self) -> None:
        api = _SubprocessApi()
        process = _Process(poll_result=None)
        api.next_process = process
        api.kill_process_on_run = True
        supervisor = PiProcessSupervisor(platform="windows", subprocess_api=api)

        supervisor.stop(process)

        self.assertEqual(len(api.run_calls), 1)
        argv, kwargs = api.run_calls[0]
        self.assertEqual(argv, ["taskkill", "/F", "/T", "/PID", "4321"])
        self.assertTrue(kwargs["capture_output"])
        self.assertEqual(kwargs["timeout"], 2.5)
        self.assertEqual(process.terminate_calls, 0)
        self.assertEqual(process.kill_calls, 0)

    def test_stop_already_exited_skips_signals_but_closes_streams(self) -> None:
        process = _Process(poll_result=3)
        supervisor = PiProcessSupervisor(platform="linux", subprocess_api=_SubprocessApi())

        self.assertEqual(supervisor.stop(process), 3)
        self.assertEqual(process.terminate_calls, 0)
        self.assertEqual(process.kill_calls, 0)
        self.assertEqual(process.stdin.close_calls, 1)
        self.assertEqual(process.stdout.close_calls, 1)
        self.assertEqual(process.stderr.close_calls, 1)

    def test_stop_tolerates_stream_close_errors(self) -> None:
        process = _Process(poll_result=0)
        process.stdin = _Stream(close_error=OSError("closed"))
        process.stdout = _Stream(close_error=OSError("closed"))
        process.stderr = _Stream(close_error=OSError("closed"))
        supervisor = PiProcessSupervisor(platform="linux", subprocess_api=_SubprocessApi())

        self.assertEqual(supervisor.stop(process), 0)


if __name__ == "__main__":
    unittest.main()
