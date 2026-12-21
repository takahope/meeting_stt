"""雲端 LLM 重試協調、錯誤分類與可中止 HTTP 傳輸的行為測試。"""
from __future__ import annotations

import email.utils
from datetime import datetime, timezone

import pytest

from pipeline.cancellation import CancelledError, CancelToken
from pipeline.llm.base import ProviderError
from pipeline.llm.retry import (
    CORRECTION_RETRY_POLICY,
    SUMMARY_RETRY_POLICY,
    AttemptProgress,
    RetryPolicy,
    call_with_retry,
    parse_retry_after,
)


class TestProviderErrorAndPolicies:
    def test_provider_error_preserves_legacy_positional_init(self):
        err = ProviderError("連線失敗")
        assert str(err) == "連線失敗"
        assert err.http_status is None
        assert err.retryable is False
        assert err.circuit_break is False
        assert err.retry_after_sec is None
        assert err.attempts == 1

    def test_provider_error_accepts_structured_metadata(self):
        err = ProviderError(
            "無效的金鑰",
            http_status=401,
            retryable=False,
            circuit_break=True,
            retry_after_sec=None,
            attempts=1,
        )
        assert err.http_status == 401
        assert err.retryable is False
        assert err.circuit_break is True
        assert err.attempts == 1

    def test_default_retry_policies_match_spec(self):
        assert SUMMARY_RETRY_POLICY == RetryPolicy(
            timeout_sec=180.0,
            max_attempts=3,
            backoff_sec=(5.0, 15.0),
            retry_after_cap_sec=60.0,
        )
        assert CORRECTION_RETRY_POLICY == RetryPolicy(
            timeout_sec=60.0,
            max_attempts=2,
            backoff_sec=(5.0,),
            retry_after_cap_sec=60.0,
        )


class TestParseRetryAfter:
    def test_parses_integer_seconds_and_rejects_invalid(self):
        assert parse_retry_after("10") == 10.0
        assert parse_retry_after(" 3600 ") == 3600.0
        assert parse_retry_after("0") == 0.0
        assert parse_retry_after("-1") is None
        assert parse_retry_after("not-a-number") is None
        assert parse_retry_after(None) is None
        assert parse_retry_after("") is None

    def test_parses_http_date_relative_to_now(self):
        base = datetime(2026, 12, 21, 10, 0, 0, tzinfo=timezone.utc)
        target = datetime(2026, 12, 21, 10, 0, 25, tzinfo=timezone.utc)
        header = email.utils.format_datetime(target, usegmt=True)
        assert parse_retry_after(header, now=base.timestamp()) == pytest.approx(25.0, abs=0.5)

        past = datetime(2026, 12, 21, 9, 59, 50, tzinfo=timezone.utc)
        past_header = email.utils.format_datetime(past, usegmt=True)
        assert parse_retry_after(past_header, now=base.timestamp()) == 0.0


class TestCallWithRetry:
    def test_succeeds_on_second_attempt_and_reports_progress(self):
        calls = 0
        sleeps: list[float] = []
        progress_events: list[AttemptProgress] = []

        def fn() -> str:
            nonlocal calls
            calls += 1
            if calls == 1:
                raise ProviderError("讀取逾時", retryable=True)
            return "成功摘要"

        result = call_with_retry(
            fn,
            SUMMARY_RETRY_POLICY,
            on_attempt=progress_events.append,
            sleep_fn=sleeps.append,
        )

        assert result == "成功摘要"
        assert calls == 2
        assert sleeps == [5.0]
        assert [
            (p.attempt, p.max_attempts, p.retry_in_sec) for p in progress_events
        ] == [
            (1, 3, None),
            (1, 3, 5.0),
            (2, 3, None),
        ]
        assert progress_events[1].last_error == "讀取逾時"

    def test_exhausts_all_attempts_and_reports_attempts_and_last_error(self):
        calls = 0
        sleeps: list[float] = []

        def fn() -> str:
            nonlocal calls
            calls += 1
            raise ProviderError(f"第 {calls} 次連線逾時", http_status=503, retryable=True)

        with pytest.raises(ProviderError) as exc_info:
            call_with_retry(fn, SUMMARY_RETRY_POLICY, sleep_fn=sleeps.append)

        assert calls == 3
        assert sleeps == [5.0, 15.0]
        assert exc_info.value.attempts == 3
        assert exc_info.value.http_status == 503
        assert "3/3" in str(exc_info.value)
        assert "第 3 次連線逾時" in str(exc_info.value)

    def test_non_retryable_error_fails_immediately_preserving_circuit_break(self):
        calls = 0
        sleeps: list[float] = []

        def fn() -> str:
            nonlocal calls
            calls += 1
            raise ProviderError("認證失敗", http_status=401, retryable=False, circuit_break=True)

        with pytest.raises(ProviderError) as exc_info:
            call_with_retry(fn, SUMMARY_RETRY_POLICY, sleep_fn=sleeps.append)

        assert calls == 1
        assert sleeps == []
        assert exc_info.value.attempts == 1
        assert exc_info.value.http_status == 401
        assert exc_info.value.circuit_break is True

    def test_retry_after_within_cap_overrides_backoff(self):
        calls = 0
        sleeps: list[float] = []
        progress_events: list[AttemptProgress] = []

        def fn() -> str:
            nonlocal calls
            calls += 1
            if calls == 1:
                raise ProviderError("限流", http_status=429, retryable=True, retry_after_sec=10.0)
            return "ok"

        result = call_with_retry(
            fn,
            SUMMARY_RETRY_POLICY,
            on_attempt=progress_events.append,
            sleep_fn=sleeps.append,
        )
        assert result == "ok"
        assert sleeps == [10.0]
        assert progress_events[1].retry_in_sec == 10.0

    def test_retry_after_exceeding_cap_fails_early_without_retry(self):
        calls = 0
        sleeps: list[float] = []

        def fn() -> str:
            nonlocal calls
            calls += 1
            raise ProviderError("限流", http_status=429, retryable=True, retry_after_sec=3600.0)

        with pytest.raises(ProviderError) as exc_info:
            call_with_retry(fn, SUMMARY_RETRY_POLICY, sleep_fn=sleeps.append)

        assert calls == 1
        assert sleeps == []
        assert exc_info.value.http_status == 429
        assert exc_info.value.retryable is False
        assert exc_info.value.attempts == 1
        assert "60" in str(exc_info.value)

    def test_cancel_during_backoff_stops_before_next_attempt(self):
        token = CancelToken()
        calls = 0

        def fn() -> str:
            nonlocal calls
            calls += 1
            raise ProviderError("暫時錯誤", http_status=502, retryable=True)

        def cancel_on_sleep(_sec: float) -> None:
            token.cancel()
            token.raise_if_cancelled()

        with pytest.raises(CancelledError):
            call_with_retry(
                fn,
                SUMMARY_RETRY_POLICY,
                cancel_token=token,
                sleep_fn=cancel_on_sleep,
            )

        assert calls == 1


import http.server
import json
import socket
import threading
import time
from pipeline.llm.providers.openai_compat import OpenAICompatProvider


def _start_test_server(handler_cls):
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server


class TestOpenAICompatProviderRetryAndCancel:
    def test_cloud_provider_retries_timeout_and_succeeds_on_second_attempt(self):
        attempts_received: list[bytes] = []
        gate = threading.Event()

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format, *args):  # noqa: A002
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                body = self.rfile.read(length)
                attempts_received.append(body)
                if len(attempts_received) == 1:
                    gate.wait(timeout=2.0)
                    return
                resp = json.dumps({"choices": [{"message": {"content": "第2次成功"}}]}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(resp)))
                self.end_headers()
                self.wfile.write(resp)

        srv = _start_test_server(Handler)
        try:
            port = srv.server_address[1]
            provider = OpenAICompatProvider(
                f"http://127.0.0.1:{port}/v1",
                model="test-model",
                locality_override="cloud",
            )
            policy = RetryPolicy(timeout_sec=0.15, max_attempts=3, backoff_sec=(0.01, 0.02))
            progress: list[AttemptProgress] = []
            result = provider.complete(
                "sys",
                "user",
                on_attempt=progress.append,
                retry_policy=policy,
            )
        finally:
            gate.set()
            srv.shutdown()
            srv.server_close()

        assert result == "第2次成功"
        assert len(attempts_received) == 2
        assert attempts_received[0] == attempts_received[1]  # 原樣重送
        assert [(p.attempt, p.max_attempts) for p in progress] == [(1, 3), (1, 3), (2, 3)]

    @pytest.mark.parametrize(
        ("status_code", "expect_circuit_break"),
        [(400, False), (401, True), (403, True), (404, True)],
    )
    def test_cloud_provider_does_not_retry_non_transient_http_errors(
        self, status_code: int, expect_circuit_break: bool
    ):
        calls = 0

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format, *args):  # noqa: A002
                pass

            def do_POST(self):
                nonlocal calls
                calls += 1
                length = int(self.headers.get("Content-Length", "0"))
                self.rfile.read(length)
                err_body = json.dumps({"error": {"message": f"err-{status_code}"}}).encode("utf-8")
                self.send_response(status_code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(err_body)))
                self.end_headers()
                self.wfile.write(err_body)

        srv = _start_test_server(Handler)
        try:
            port = srv.server_address[1]
            provider = OpenAICompatProvider(
                f"http://127.0.0.1:{port}/v1",
                locality_override="cloud",
                api_key="sk-secret-value-123",
            )
            policy = RetryPolicy(timeout_sec=1.0, max_attempts=3, backoff_sec=(0.01, 0.02))
            with pytest.raises(ProviderError) as exc_info:
                provider.complete("sys", "user", retry_policy=policy)
        finally:
            srv.shutdown()
            srv.server_close()

        assert calls == 1
        assert exc_info.value.http_status == status_code
        assert exc_info.value.retryable is False
        assert exc_info.value.circuit_break is expect_circuit_break
        assert "sk-secret-value-123" not in str(exc_info.value)

    def test_cloud_provider_429_respects_retry_after_and_caps_over_60s(self):
        calls = 0

        class HandlerOk(http.server.BaseHTTPRequestHandler):
            def log_message(self, format, *args):  # noqa: A002
                pass

            def do_POST(self):
                nonlocal calls
                calls += 1
                length = int(self.headers.get("Content-Length", "0"))
                self.rfile.read(length)
                if calls == 1:
                    self.send_response(429)
                    self.send_header("Retry-After", "1")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                resp = json.dumps({"choices": [{"message": {"content": "ok-after-429"}}]}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Length", str(len(resp)))
                self.end_headers()
                self.wfile.write(resp)

        srv = _start_test_server(HandlerOk)
        try:
            port = srv.server_address[1]
            provider = OpenAICompatProvider(f"http://127.0.0.1:{port}/v1", locality_override="cloud")
            slept: list[float] = []
            policy = RetryPolicy(timeout_sec=1.0, max_attempts=3, backoff_sec=(5.0, 15.0))
            out = provider.complete("sys", "user", retry_policy=policy, sleep_fn=slept.append)
            assert out == "ok-after-429"
            assert slept == [1.0]
        finally:
            srv.shutdown()
            srv.server_close()

        # Retry-After: 3600 -> 提前失敗不重試
        calls2 = 0

        class HandlerCap(http.server.BaseHTTPRequestHandler):
            def log_message(self, format, *args):  # noqa: A002
                pass

            def do_POST(self):
                nonlocal calls2
                calls2 += 1
                length = int(self.headers.get("Content-Length", "0"))
                self.rfile.read(length)
                self.send_response(429)
                self.send_header("Retry-After", "3600")
                self.send_header("Content-Length", "0")
                self.end_headers()

        srv2 = _start_test_server(HandlerCap)
        try:
            port2 = srv2.server_address[1]
            provider2 = OpenAICompatProvider(f"http://127.0.0.1:{port2}/v1", locality_override="cloud")
            with pytest.raises(ProviderError) as exc_info:
                provider2.complete(
                    "sys",
                    "user",
                    retry_policy=RetryPolicy(timeout_sec=1.0, max_attempts=3, backoff_sec=(0.01, 0.02)),
                )
            assert calls2 == 1
            assert exc_info.value.http_status == 429
            assert "60" in str(exc_info.value)
        finally:
            srv2.shutdown()
            srv2.server_close()

    def test_cancel_aborts_hang_before_headers_under_two_seconds(self):
        entered = threading.Event()
        release = threading.Event()

        class HangBeforeHeaders(http.server.BaseHTTPRequestHandler):
            def log_message(self, format, *args):  # noqa: A002
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                self.rfile.read(length)
                entered.set()
                release.wait(timeout=10.0)

        srv = _start_test_server(HangBeforeHeaders)
        token = CancelToken()
        try:
            port = srv.server_address[1]
            provider = OpenAICompatProvider(f"http://127.0.0.1:{port}/v1", locality_override="cloud")

            def trigger():
                entered.wait(timeout=2.0)
                time.sleep(0.05)
                token.cancel()

            threading.Thread(target=trigger, daemon=True).start()
            t0 = time.monotonic()
            with pytest.raises(CancelledError):
                provider.complete(
                    "sys",
                    "user",
                    cancel_token=token,
                    retry_policy=RetryPolicy(timeout_sec=30.0, max_attempts=3, backoff_sec=(5.0, 15.0)),
                )
            assert time.monotonic() - t0 < 1.5
        finally:
            release.set()
            srv.shutdown()
            srv.server_close()

    def test_cancel_aborts_hang_during_body_read_under_two_seconds(self):
        entered = threading.Event()
        release = threading.Event()

        class HangDuringBody(http.server.BaseHTTPRequestHandler):
            def log_message(self, format, *args):  # noqa: A002
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                self.rfile.read(length)
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", "200")
                self.end_headers()
                self.wfile.write(b'{"choices":[{"message":{"content":"partial')
                self.wfile.flush()
                entered.set()
                release.wait(timeout=10.0)

        srv = _start_test_server(HangDuringBody)
        token = CancelToken()
        try:
            port = srv.server_address[1]
            provider = OpenAICompatProvider(f"http://127.0.0.1:{port}/v1", locality_override="cloud")

            def trigger():
                entered.wait(timeout=2.0)
                time.sleep(0.05)
                token.cancel()

            threading.Thread(target=trigger, daemon=True).start()
            t0 = time.monotonic()
            with pytest.raises(CancelledError):
                provider.complete(
                    "sys",
                    "user",
                    cancel_token=token,
                    retry_policy=RetryPolicy(timeout_sec=30.0, max_attempts=3, backoff_sec=(5.0, 15.0)),
                )
            assert time.monotonic() - t0 < 1.5
        finally:
            release.set()
            srv.shutdown()
            srv.server_close()

    def test_local_provider_skips_cloud_timeout_and_retry_but_supports_cancel(self):
        seen_timeouts: list[float | None] = []
        calls = 0

        def fake_transport(*, url, headers, body, timeout, cancel_token):
            nonlocal calls
            calls += 1
            seen_timeouts.append(timeout)
            if calls == 1:
                raise TimeoutError("slow")
            return 200, {}, json.dumps({"choices": [{"message": {"content": "ok"}}]}).encode("utf-8")

        local_provider = OpenAICompatProvider(
            "http://127.0.0.1:8080/v1",
            transport=fake_transport,
        )
        assert local_provider.locality == "local"

        # 即使呼叫端傳入雲端重試策略，local Provider 也不套用雲端逾時與自動重試
        with pytest.raises(ProviderError):
            local_provider.complete("sys", "user", retry_policy=SUMMARY_RETRY_POLICY)
        assert calls == 1
        assert seen_timeouts == [None]

        # 但本機 Provider 若透過真實 socket 卡住，仍可被 cancel_token 中止
        entered = threading.Event()
        release = threading.Event()

        class SlowLocal(http.server.BaseHTTPRequestHandler):
            def log_message(self, format, *args):  # noqa: A002
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                self.rfile.read(length)
                entered.set()
                release.wait(timeout=10.0)

        srv = _start_test_server(SlowLocal)
        token = CancelToken()
        try:
            port = srv.server_address[1]
            p = OpenAICompatProvider(f"http://127.0.0.1:{port}/v1")
            assert p.locality == "local"

            def trigger():
                entered.wait(timeout=2.0)
                time.sleep(0.05)
                token.cancel()

            threading.Thread(target=trigger, daemon=True).start()
            t0 = time.monotonic()
            with pytest.raises(CancelledError):
                p.complete("sys", "user", cancel_token=token)
            assert time.monotonic() - t0 < 1.5
        finally:
            release.set()
            srv.shutdown()
            srv.server_close()

    def test_api_key_never_leaks_in_errors_or_progress(self):
        secret = "sk-top-secret-key-999"

        def failing_transport(*, url, headers, body, timeout, cancel_token):
            assert headers["Authorization"] == f"Bearer {secret}"
            raise OSError(f"failed with header Bearer {secret}")

        provider = OpenAICompatProvider(
            "https://api.example.com/v1",
            api_key=secret,
            transport=failing_transport,
        )
        progress: list[AttemptProgress] = []
        policy = RetryPolicy(timeout_sec=1.0, max_attempts=2, backoff_sec=(0.0,))

        with pytest.raises(ProviderError) as exc_info:
            provider.complete("sys", "user", on_attempt=progress.append, retry_policy=policy)

        assert secret not in str(exc_info.value)
        for p in progress:
            if p.last_error:
                assert secret not in p.last_error


class TestCliProvidersCancel:
    @pytest.mark.parametrize(
        ("provider_cls", "module_path"),
        [
            ("AgyProvider", "pipeline.llm.providers.agy"),
            ("ClaudeProvider", "pipeline.llm.providers.claude"),
            ("CodexProvider", "pipeline.llm.providers.codex"),
        ],
    )
    @pytest.mark.parametrize("ignore_sigterm", [False, True])
    def test_cli_provider_cancel_terminates_real_subprocess_under_two_seconds(
        self, tmp_path, monkeypatch, provider_cls: str, module_path: str, ignore_sigterm: bool
    ):
        import importlib
        import subprocess
        import sys

        mod = importlib.import_module(module_path)
        provider = getattr(mod, provider_cls)()

        ready_flag = tmp_path / "ready.txt"
        spawned: list[subprocess.Popen] = []
        orig_popen = subprocess.Popen

        child_code = (
            "import pathlib, signal, sys, time\n"
            + ("signal.signal(signal.SIGTERM, signal.SIG_IGN)\n" if ignore_sigterm else "")
            + "pathlib.Path(sys.argv[1]).write_text('1', encoding='utf-8')\n"
            "time.sleep(30)\n"
        )

        def _spawn_real_sleep(cmd, **kwargs):
            assert kwargs.get("stdin") == subprocess.DEVNULL
            proc = orig_popen([sys.executable, "-c", child_code, str(ready_flag)], **kwargs)
            spawned.append(proc)
            return proc

        monkeypatch.setattr(mod.subprocess, "Popen", _spawn_real_sleep)

        token = CancelToken()
        cancel_started_at: list[float] = []

        def _cancel_once_running():
            deadline = time.monotonic() + 5.0
            while not ready_flag.exists() and time.monotonic() < deadline:
                time.sleep(0.01)
            assert ready_flag.exists(), "子程序未及時啟動"
            cancel_started_at.append(time.monotonic())
            token.cancel()

        threading.Thread(target=_cancel_once_running, daemon=True).start()

        with pytest.raises(CancelledError):
            provider.complete("sys", "hello", cancel_token=token)

        elapsed_after_cancel = time.monotonic() - cancel_started_at[0]
        assert elapsed_after_cancel < 2.0
        assert len(spawned) == 1
        assert spawned[0].poll() is not None

    @pytest.mark.parametrize(
        ("provider_cls", "module_path"),
        [
            ("AgyProvider", "pipeline.llm.providers.agy"),
            ("ClaudeProvider", "pipeline.llm.providers.claude"),
            ("CodexProvider", "pipeline.llm.providers.codex"),
        ],
    )
    def test_cli_provider_pre_cancelled_does_not_spawn_subprocess(
        self, monkeypatch, provider_cls: str, module_path: str
    ):
        import importlib

        mod = importlib.import_module(module_path)
        provider = getattr(mod, provider_cls)()

        called = False

        def _unexpected_popen(*args, **kwargs):
            nonlocal called
            called = True
            raise AssertionError("不應啟動子程序")

        monkeypatch.setattr(mod.subprocess, "Popen", _unexpected_popen)

        token = CancelToken()
        token.cancel()
        with pytest.raises(CancelledError):
            provider.complete("sys", "hello", cancel_token=token)
        assert called is False

    @pytest.mark.parametrize(
        ("provider_cls", "module_path"),
        [
            ("AgyProvider", "pipeline.llm.providers.agy"),
            ("ClaudeProvider", "pipeline.llm.providers.claude"),
            ("CodexProvider", "pipeline.llm.providers.codex"),
        ],
    )
    def test_cli_provider_does_not_auto_retry_and_reports_single_attempt(
        self, monkeypatch, provider_cls: str, module_path: str
    ):
        import importlib

        mod = importlib.import_module(module_path)
        provider = getattr(mod, provider_cls)()

        calls = 0

        class _FailProc:
            returncode = 1

            def poll(self):
                return 1

            def communicate(self, timeout=None):
                return "", "cli error"

            def terminate(self):
                pass

            def kill(self):
                pass

            def wait(self, timeout=None):
                return 1

        def _popen(*args, **kwargs):
            nonlocal calls
            calls += 1
            return _FailProc()

        monkeypatch.setattr(mod.subprocess, "Popen", _popen)

        progress: list[AttemptProgress] = []
        with pytest.raises(ProviderError) as exc_info:
            provider.complete("sys", "hello", on_attempt=progress.append)

        assert calls == 1
        assert exc_info.value.attempts == 1
        assert progress == [AttemptProgress(attempt=1, max_attempts=1, retry_in_sec=None)]


class TestAbortableTcpConnect:
    """驗證 TCP connect 與 TLS handshake 期間可即時中止並釋放 socket。"""

    def test_cancel_aborts_pending_tcp_connect_under_one_point_five_seconds(self, monkeypatch):
        import errno
        import select as _select
        import socket as _socket

        from pipeline.llm.providers.openai_compat import _AbortableHTTPConnection

        connect_entered = threading.Event()
        closed_flag = threading.Event()

        class _HangingSock:
            def __init__(self, af, socktype, proto):
                self.closed = False
                self.shutdown_called = False

            def setblocking(self, flag):
                pass

            def settimeout(self, timeout):
                pass

            def bind(self, addr):
                pass

            def connect_ex(self, sa):
                connect_entered.set()
                return errno.EINPROGRESS

            def getsockopt(self, level, optname):
                return 0

            def shutdown(self, how):
                self.shutdown_called = True

            def close(self):
                self.closed = True
                closed_flag.set()

        created: list[_HangingSock] = []

        def _fake_socket(af, socktype, proto=0):
            s = _HangingSock(af, socktype, proto)
            created.append(s)
            return s

        monkeypatch.setattr(
            _socket,
            "getaddrinfo",
            lambda host, port, type=0: [(_socket.AF_INET, _socket.SOCK_STREAM, 6, "", ("192.0.2.1", port))],
        )
        monkeypatch.setattr(_socket, "socket", _fake_socket)
        monkeypatch.setattr(_select, "select", lambda r, w, x, timeout=None: (time.sleep(timeout or 0), ([], [], []))[1])

        token = CancelToken()
        conn = _AbortableHTTPConnection("192.0.2.1", port=443, timeout=30.0, cancel_token=token)
        unreg = token.register_hook(conn.abort)

        def _trigger():
            assert connect_entered.wait(timeout=2.0)
            time.sleep(0.05)
            token.cancel()

        threading.Thread(target=_trigger, daemon=True).start()
        t0 = time.monotonic()
        try:
            with pytest.raises(CancelledError):
                conn.connect()
        finally:
            unreg()

        assert time.monotonic() - t0 < 1.5
        assert len(created) == 1
        assert created[0].closed is True
        assert closed_flag.is_set()

    def test_cancel_during_https_wrap_socket_aborts_active_sock(self, monkeypatch):
        import socket as _socket

        from pipeline.llm.providers.openai_compat import _AbortableHTTPSConnection

        wrap_entered = threading.Event()
        raw_closed = threading.Event()

        class _FakeRawSock:
            def setblocking(self, flag):
                pass

            def settimeout(self, timeout):
                pass

            def connect_ex(self, sa):
                return 0

            def shutdown(self, how):
                pass

            def close(self):
                raw_closed.set()

        fake_raw = _FakeRawSock()

        class _FakeSSLContext:
            def wrap_socket(self, sock, server_hostname=None):
                assert sock is fake_raw
                wrap_entered.set()
                raw_closed.wait(timeout=2.0)
                raise OSError("socket closed during handshake")

        monkeypatch.setattr(
            _socket,
            "getaddrinfo",
            lambda host, port, type=0: [(_socket.AF_INET, _socket.SOCK_STREAM, 6, "", ("192.0.2.1", port))],
        )
        monkeypatch.setattr(_socket, "socket", lambda af, socktype, proto=0: fake_raw)

        token = CancelToken()
        conn = _AbortableHTTPSConnection("example.com", port=443, timeout=30.0, cancel_token=token)
        conn._context = _FakeSSLContext()  # type: ignore[assignment]
        unreg = token.register_hook(conn.abort)

        def _trigger():
            assert wrap_entered.wait(timeout=2.0)
            time.sleep(0.03)
            token.cancel()

        threading.Thread(target=_trigger, daemon=True).start()
        t0 = time.monotonic()
        try:
            with pytest.raises(CancelledError):
                conn.connect()
        finally:
            unreg()

        assert time.monotonic() - t0 < 1.5
        assert raw_closed.is_set()


