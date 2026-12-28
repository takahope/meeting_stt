"""LocalProvider（llama-server 子程序）的生命週期測試；不啟動真實 llama-server。"""
from unittest import mock

import pytest

from pipeline.llm.base import ProviderError
from pipeline.llm.providers import local as local_mod
from pipeline.llm.providers.local import LocalProvider


class FakeProc:
    def __init__(self, exited: bool = False):
        self.terminated = False
        self._exited = exited

    def poll(self):
        return 1 if self._exited else None

    def terminate(self):
        self.terminated = True

    def wait(self, timeout=None):
        return 0

    def kill(self):
        self.terminated = True


@pytest.fixture
def healthy(monkeypatch):
    proc = FakeProc()
    monkeypatch.setattr(local_mod.subprocess, "Popen", lambda *a, **k: proc)
    monkeypatch.setattr(local_mod.urllib.request, "urlopen", mock.MagicMock())
    monkeypatch.setattr(local_mod, "_find_free_port", lambda: 18080)
    return proc


def test_locality_is_local():
    assert LocalProvider("/m.gguf").locality == "local"


def test_context_manager_starts_and_stops_server(healthy):
    with LocalProvider("/m.gguf") as p:
        assert p._proc is healthy
    assert healthy.terminated


def test_lazy_start_registers_atexit_stop(healthy, monkeypatch):
    registered = []
    monkeypatch.setattr(local_mod.atexit, "register", lambda fn: registered.append(fn))
    p = LocalProvider("/m.gguf")
    with mock.patch.object(local_mod.OpenAICompatProvider, "complete", return_value="ok"):
        assert p.complete("s", "u") == "ok"
    assert registered, "懶啟動必須註冊 atexit 停止，避免留下孤兒 llama-server"
    registered[0]()
    assert healthy.terminated


def test_server_exit_during_startup_raises(monkeypatch):
    monkeypatch.setattr(local_mod.subprocess, "Popen", lambda *a, **k: FakeProc(exited=True))
    monkeypatch.setattr(
        local_mod.urllib.request, "urlopen", mock.MagicMock(side_effect=OSError("refused"))
    )
    with pytest.raises(ProviderError, match="意外結束"):
        LocalProvider("/m.gguf")._start()


def test_health_timeout_allows_large_model_load():
    # 35B GGUF 冷啟動載入可能超過數分鐘
    assert LocalProvider._HEALTH_TIMEOUT_SEC >= 600


def test_local_provider_passes_ctx_size_and_sampling_params(monkeypatch):
    """一次性 LocalProvider 啟動應帶入 --ctx-size，請求 body 應含取樣參數與條件式 max_tokens。"""
    import json

    captured_cmds: list[list[str]] = []
    captured_bodies: list[dict] = []

    def _fake_popen(cmd, **kw):
        captured_cmds.append(list(cmd))
        return FakeProc()

    class _FakeResp:
        def __init__(self, payload: bytes):
            self._payload = payload

        def read(self):
            return self._payload

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

    def _fake_urlopen(req, *a, **kw):
        return _FakeResp(b'{"status": "ok"}')

    def _fake_transport(*, url, headers, body, timeout, cancel_token):
        captured_bodies.append(json.loads(body.decode("utf-8")))
        return 200, {}, json.dumps({"choices": [{"message": {"content": "ok"}}]}).encode()

    monkeypatch.setattr(local_mod.subprocess, "Popen", _fake_popen)
    monkeypatch.setattr(local_mod.urllib.request, "urlopen", _fake_urlopen)
    monkeypatch.setattr(local_mod, "_find_free_port", lambda: 18080)
    monkeypatch.setattr(
        "pipeline.llm.providers.openai_compat._http_client_transport",
        _fake_transport,
    )

    from pipeline.config import ProviderProfile
    from pipeline.llm.registry import parse_provider

    prof = ProviderProfile(
        kind="llama-server",
        locality="local",
        model_path="/m.gguf",
        correction_thinking=False,
        summary_thinking=True,
        temperature=0.75,
        top_p=0.9,
        top_k=30,
        min_p=0.05,
        max_tokens=1024,
        context_size=32768,
        extra_args=["--flash-attn"],
    )
    provider = parse_provider("profile:local", profiles={"local": prof}, purpose="correction")
    with provider:
        assert provider.complete("sys", "usr") == "ok"

    from pathlib import Path

    assert Path(captured_cmds[0][0]).name == "llama-server"
    assert captured_cmds[0][1:8] == [
        "-m", "/m.gguf", "--port", "18080", "--jinja", "--ctx-size", "32768",
    ]
    assert "--flash-attn" in captured_cmds[0]
    assert captured_bodies[0]["temperature"] == 0.75
    assert captured_bodies[0]["top_p"] == 0.9
    assert captured_bodies[0]["top_k"] == 30
    assert captured_bodies[0]["min_p"] == 0.05
    assert captured_bodies[0]["max_tokens"] == 1024
    assert captured_bodies[0]["chat_template_kwargs"] == {"enable_thinking": False}


def test_local_provider_cancel_during_health_polling_stops_under_two_seconds(monkeypatch):
    """LocalProvider 冷啟動輪詢 /health 期間收到取消時，立即中止等待並清理單次子程序，且保留 900s 上限。"""
    import time
    from pipeline.cancellation import CancelledError, CancelToken

    assert LocalProvider._HEALTH_TIMEOUT_SEC == 900

    proc = FakeProc()
    token = CancelToken()
    poll_calls = 0

    def _failing_urlopen(url, timeout=1):
        nonlocal poll_calls
        poll_calls += 1
        token.cancel()
        raise OSError("connection refused")

    monkeypatch.setattr(local_mod.subprocess, "Popen", lambda *a, **k: proc)
    monkeypatch.setattr(local_mod.urllib.request, "urlopen", _failing_urlopen)
    monkeypatch.setattr(local_mod, "_find_free_port", lambda: 18080)

    p = LocalProvider("/m.gguf")
    t0 = time.monotonic()
    with pytest.raises(CancelledError):
        p.complete("sys", "usr", cancel_token=token)
    assert time.monotonic() - t0 < 1.0
    assert poll_calls == 1
    assert proc.terminated is True
    assert p._proc is None
    assert p._delegate is None


def test_local_provider_cancel_aborts_active_request_and_skips_cloud_retry(monkeypatch):
    """LocalProvider 透過 OpenAICompatProvider 透傳 cancel_token，於 2 秒內中止卡住請求，且不套用雲端重試。"""
    import http.server
    import threading
    import time
    from pipeline.cancellation import CancelledError, CancelToken
    from pipeline.llm.retry import AttemptProgress

    entered = threading.Event()
    release = threading.Event()
    post_calls = 0

    class _Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"{}")

        def do_POST(self):
            nonlocal post_calls
            post_calls += 1
            length = int(self.headers.get("Content-Length", "0"))
            self.rfile.read(length)
            if post_calls == 1:
                entered.set()
                release.wait(timeout=10.0)
                return
            self.send_response(503)
            self.send_header("Content-Length", "0")
            self.end_headers()

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setattr(local_mod.subprocess, "Popen", lambda *a, **k: FakeProc())
    monkeypatch.setattr(local_mod, "_find_free_port", lambda: srv.server_address[1])

    token = CancelToken()
    p = LocalProvider("/m.gguf")
    try:
        def _cancel_when_waiting():
            entered.wait(timeout=2.0)
            time.sleep(0.05)
            token.cancel()

        threading.Thread(target=_cancel_when_waiting, daemon=True).start()
        t0 = time.monotonic()
        with pytest.raises(CancelledError):
            p.complete("sys", "u1", cancel_token=token)
        assert time.monotonic() - t0 < 1.5

        progress: list[AttemptProgress] = []
        with pytest.raises(ProviderError, match="503"):
            p.complete("sys", "u2", on_attempt=progress.append)
        assert post_calls == 2
        assert progress == [AttemptProgress(attempt=1, max_attempts=1, retry_in_sec=None)]
    finally:
        release.set()
        p._stop()
        srv.shutdown()
        srv.server_close()


def test_json_thinking_override_is_request_scoped(healthy, monkeypatch):
    bodies = []

    def capture(self, *args, **kwargs):
        bodies.append(self._extra_body)
        return "回覆"

    monkeypatch.setattr(local_mod.OpenAICompatProvider, "complete", capture)
    with LocalProvider("test.gguf", thinking=True, disable_json_thinking=True,
                       temperature=0.3) as provider:
        provider.complete("", "草稿")
        provider.complete("", "評審", json_schema={"name": "test"})
        provider.complete("", "草稿")
    assert bodies[0] == bodies[2]
    assert "chat_template_kwargs" not in bodies[0]
    assert bodies[1] == {**bodies[0], "chat_template_kwargs": {"enable_thinking": False}}
    assert provider._json_delegate is None


def test_calibrated_local_assessment_sampling_is_isolated(healthy, monkeypatch):
    from pipeline.config import ProviderProfile
    from pipeline.llm.registry import parse_provider
    bodies = []
    def capture(self, *args, **kwargs):
        bodies.append(self._extra_body)
        return "回覆"
    monkeypatch.setattr(local_mod.OpenAICompatProvider, "complete", capture)
    profile = ProviderProfile(kind="llama-server", model_path="test.gguf")
    with parse_provider("qwen4-calibrated",profiles={"qwen4":profile},purpose="summary") as provider:
        for stage in ("segment","assess","compose"):
            provider.complete("", "測試",json_schema={"name":stage})
    assert bodies[0] == bodies[2]
    assert bodies[1] == dict(bodies[0],temperature=0.1,top_p=0.8,top_k=10,min_p=0.03)
    assert provider._assess_delegate is None
