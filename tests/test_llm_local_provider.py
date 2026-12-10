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
