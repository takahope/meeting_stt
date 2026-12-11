"""Ticket 23：本機 LLM 可關閉思考模式（chat_template_kwargs.enable_thinking=false）。"""
from __future__ import annotations

import json
from unittest.mock import MagicMock, patch


def _capture(provider):
    resp = MagicMock()
    resp.read.return_value = json.dumps({"choices": [{"message": {"content": "ok"}}]}).encode()
    resp.__enter__ = lambda s: s
    resp.__exit__ = lambda *a: None
    with patch("pipeline.llm.providers.openai_compat.urllib.request.urlopen", return_value=resp) as m:
        assert provider.complete("sys", "user") == "ok"
    return json.loads(m.call_args[0][0].data.decode())


def test_openai_compat_merges_extra_body():
    from pipeline.llm.providers.openai_compat import OpenAICompatProvider

    p = OpenAICompatProvider("http://127.0.0.1:1/v1", extra_body={"chat_template_kwargs": {"enable_thinking": False}})
    body = _capture(p)
    assert body["chat_template_kwargs"] == {"enable_thinking": False}
    assert body["messages"][-1]["content"] == "user"


def test_openai_compat_default_has_no_extra_keys():
    from pipeline.llm.providers.openai_compat import OpenAICompatProvider

    body = _capture(OpenAICompatProvider("http://127.0.0.1:1/v1"))
    assert "chat_template_kwargs" not in body


def _local_delegate_body(monkeypatch, env=None, **kw):
    from pipeline.llm.providers import local as local_mod

    if env is None:
        monkeypatch.delenv("MEETING_LLM_THINKING", raising=False)
    else:
        monkeypatch.setenv("MEETING_LLM_THINKING", env)
    p = local_mod.LocalProvider("/m.gguf", **kw)
    with patch.object(local_mod.subprocess, "Popen") as popen, \
            patch.object(local_mod.urllib.request, "urlopen"):
        popen.return_value.poll.return_value = None
        p._start()
    return _capture(p._delegate)


def test_local_thinking_off_by_default(monkeypatch):
    body = _local_delegate_body(monkeypatch)
    assert body["chat_template_kwargs"] == {"enable_thinking": False}


def test_local_thinking_on_via_env(monkeypatch):
    body = _local_delegate_body(monkeypatch, env="on")
    assert "chat_template_kwargs" not in body


def test_local_thinking_param_overrides_env(monkeypatch):
    body = _local_delegate_body(monkeypatch, env="on", thinking=False)
    assert body["chat_template_kwargs"] == {"enable_thinking": False}
