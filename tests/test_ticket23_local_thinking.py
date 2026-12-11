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


_ENV_VARS = ("MEETING_CORRECTION_THINKING", "MEETING_SUMMARY_THINKING", "MEETING_LLM_THINKING")


def _local_delegate_body(monkeypatch, env=None, **kw):
    """建立 LocalProvider 並攔截啟動，回傳送出的請求 body。env：{變數: 值}。"""
    from pipeline.llm.providers import local as local_mod

    for k in _ENV_VARS:
        monkeypatch.delenv(k, raising=False)
    for k, v in (env or {}).items():
        monkeypatch.setenv(k, v)
    p = local_mod.LocalProvider("/m.gguf", **kw)
    with patch.object(local_mod.subprocess, "Popen") as popen, \
            patch.object(local_mod.urllib.request, "urlopen"):
        popen.return_value.poll.return_value = None
        p._start()
    return _capture(p._delegate)


_OFF = {"enable_thinking": False}


# ── Ticket 26：校正與總結各自的思考開關 ──────────────────────────────────


def test_correction_thinking_off_by_default(monkeypatch):
    assert _local_delegate_body(monkeypatch, purpose="correction")["chat_template_kwargs"] == _OFF


def test_correction_thinking_on_via_env(monkeypatch):
    body = _local_delegate_body(monkeypatch, {"MEETING_CORRECTION_THINKING": "on"}, purpose="correction")
    assert "chat_template_kwargs" not in body


def test_summary_thinking_on_by_default(monkeypatch):
    assert "chat_template_kwargs" not in _local_delegate_body(monkeypatch, purpose="summary")


def test_summary_thinking_off_via_env(monkeypatch):
    body = _local_delegate_body(monkeypatch, {"MEETING_SUMMARY_THINKING": "off"}, purpose="summary")
    assert body["chat_template_kwargs"] == _OFF


def test_no_purpose_behaves_like_summary(monkeypatch):
    assert "chat_template_kwargs" not in _local_delegate_body(monkeypatch)


def test_switches_are_independent(monkeypatch):
    env = {"MEETING_CORRECTION_THINKING": "off", "MEETING_SUMMARY_THINKING": "on"}
    assert _local_delegate_body(monkeypatch, env, purpose="correction")["chat_template_kwargs"] == _OFF
    assert "chat_template_kwargs" not in _local_delegate_body(monkeypatch, env, purpose="summary")


def test_explicit_thinking_param_overrides_env(monkeypatch):
    body = _local_delegate_body(
        monkeypatch, {"MEETING_SUMMARY_THINKING": "on"}, purpose="summary", thinking=False
    )
    assert body["chat_template_kwargs"] == _OFF


def test_old_single_switch_is_ignored(monkeypatch):
    """MEETING_LLM_THINKING 已移除，不再影響任何用途。"""
    body = _local_delegate_body(monkeypatch, {"MEETING_LLM_THINKING": "on"}, purpose="correction")
    assert body["chat_template_kwargs"] == _OFF


def test_parse_provider_passes_purpose():
    from pipeline.llm.registry import parse_provider

    assert parse_provider("local:/m.gguf", purpose="correction")._purpose == "correction"
    assert parse_provider("local:/m.gguf")._purpose is None
    parse_provider("agy", purpose="summary")  # 非 local Provider 忽略 purpose


def test_call_sites_pass_purpose():
    """校正呼叫點傳 correction、總結呼叫點傳 summary。"""
    import re
    from pathlib import Path

    root = Path(__file__).resolve().parents[1] / "pipeline"
    calls = []
    for f in (root / "cli" / "__init__.py", root / "import_service.py"):
        calls += re.findall(r"parse_provider\(([^)]*effective_(?:correction|summary)_llm[^)]*)\)", f.read_text(encoding="utf-8"))
    corr = [c for c in calls if "correction_llm" in c]
    assert len(corr) == 2 and all('purpose="correction"' in c for c in corr)
    summ = [c for c in calls if "summary_llm" in c]
    assert len(summ) == 3 and all('purpose="summary"' in c for c in summ)
