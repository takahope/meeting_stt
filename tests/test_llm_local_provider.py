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

    assert captured_cmds[0][:8] == [
        "llama-server", "-m", "/m.gguf", "--port", "18080", "--jinja", "--ctx-size", "32768",
    ]
    assert "--flash-attn" in captured_cmds[0]
    assert captured_bodies[0]["temperature"] == 0.75
    assert captured_bodies[0]["top_p"] == 0.9
    assert captured_bodies[0]["top_k"] == 30
    assert captured_bodies[0]["min_p"] == 0.05
    assert captured_bodies[0]["max_tokens"] == 1024
    assert captured_bodies[0]["chat_template_kwargs"] == {"enable_thinking": False}
