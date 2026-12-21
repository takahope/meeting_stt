"""共用取消原語（pipeline.cancellation）的行為測試。"""
from __future__ import annotations

import subprocess
import sys
import threading
import time

import pytest

from pipeline.cancellation import CancelledError, CancelToken, terminate_process


class TestCancelToken:
    def test_cancel_is_idempotent_and_updates_flag(self):
        token = CancelToken()
        assert token.is_cancelled is False
        token.raise_if_cancelled()  # 未取消不應拋出

        calls = 0

        def on_cancel() -> None:
            nonlocal calls
            calls += 1

        token.register_hook(on_cancel)
        token.cancel()
        token.cancel()  # 第二次呼叫應為冪等

        assert token.is_cancelled is True
        assert calls == 1
        with pytest.raises(CancelledError):
            token.raise_if_cancelled()

    def test_register_hook_after_cancel_runs_immediately_and_unregister_skips(self):
        token = CancelToken()
        ran: list[str] = []

        unregister = token.register_hook(lambda: ran.append("removed"))
        unregister()
        token.register_hook(lambda: ran.append("kept"))

        token.cancel()
        assert ran == ["kept"]

        # 已取消後再註冊應立即執行
        token.register_hook(lambda: ran.append("late"))
        assert ran == ["kept", "late"]

    def test_hook_exception_does_not_block_other_hooks_and_runs_outside_lock(self):
        token = CancelToken()
        order: list[str] = []

        def bad_hook() -> None:
            order.append("bad")
            raise RuntimeError("boom")

        def reentrant_hook() -> None:
            # 驗證執行 hook 時未持有內部鎖（否則此處會死鎖）
            assert token.is_cancelled is True
            token.register_hook(lambda: order.append("nested"))
            order.append("good")

        token.register_hook(bad_hook)
        token.register_hook(reentrant_hook)
        token.cancel()

        assert "bad" in order
        assert "good" in order
        assert "nested" in order

    def test_sleep_completes_when_not_cancelled(self):
        token = CancelToken()
        token.sleep(0.01)

    def test_sleep_raises_immediately_when_cancelled_before_or_during(self):
        already = CancelToken()
        already.cancel()
        with pytest.raises(CancelledError):
            already.sleep(5.0)

        token = CancelToken()
        t0 = time.monotonic()
        timer = threading.Timer(0.05, token.cancel)
        timer.start()
        try:
            with pytest.raises(CancelledError):
                token.sleep(5.0)
        finally:
            timer.cancel()
        elapsed = time.monotonic() - t0
        assert elapsed < 0.5


class TestTerminateProcess:
    def test_terminate_process_stops_sleeping_subprocess_within_grace(self):
        proc = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(30)"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        t0 = time.monotonic()
        terminate_process(proc, grace_sec=1.5)
        elapsed = time.monotonic() - t0
        assert proc.poll() is not None
        assert elapsed < 2.0

    def test_terminate_process_escalates_to_kill_when_sigterm_ignored(self):
        proc = subprocess.Popen(
            [
                sys.executable,
                "-c",
                "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); "
                "print('ready', flush=True); time.sleep(30)",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
        )
        assert proc.stdout is not None
        assert proc.stdout.readline().strip() == "ready"
        t0 = time.monotonic()
        terminate_process(proc, grace_sec=0.1)
        elapsed = time.monotonic() - t0
        assert proc.poll() is not None
        assert elapsed < 1.5
