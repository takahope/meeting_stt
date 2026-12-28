"""本機會議總結草稿僅在明確選用時生效。"""
from unittest.mock import Mock

import pytest

from pipeline.config import ProviderProfile
from pipeline.llm.base import ProviderError
from pipeline.llm.providers.openai_compat import OpenAICompatProvider
from pipeline.llm.registry import parse_provider
from pipeline.summarizer import run_meeting_summary


def test_draft_is_explicit_and_local_only():
    with pytest.raises(ValueError, match="qwen4"):
        parse_provider("qwen4-draft", profiles={})
    with pytest.raises(ValueError, match="llama-server"):
        parse_provider("qwen4-draft", profiles={"qwen4": ProviderProfile(kind="openai-compat")})
    with pytest.raises(ValueError, match="總結"):
        parse_provider("qwen4-draft", purpose="correction", profiles={})


@pytest.mark.parametrize("resident", [True, False])
def test_draft_keeps_correction_settings_and_uses_evidence(tmp_path, resident):
    profile = ProviderProfile(kind="llama-server", model_path="/test/Qwen4.gguf")
    profiles = {"qwen4": profile}
    manager = Mock() if resident else None
    provider = parse_provider("qwen4-draft", purpose="summary", profiles=profiles, llama_manager=manager)
    assert provider.locality == "local"
    assert provider.name == "qwen4-draft"
    assert (provider._temperature, provider._top_p, provider._top_k, provider._min_p) == (
        0.3, 0.85, 15, 0.02,
    )
    assert provider._thinking is True
    assert provider._max_tokens is None
    assert profile.temperature == 1.0
    assert profile.summary_thinking is True
    assert profile.max_tokens is None
    other = parse_provider("profile:qwen4", purpose="correction", profiles=profiles)
    assert other._temperature == 1.0
    assert other._thinking is False
    path = tmp_path / "a_transcript.md"
    path.write_text("我們回去再看看。", encoding="utf-8")
    provider.complete = Mock(return_value="總結草稿")
    result = run_meeting_summary(path, tmp_path / "a_summary.md", provider=provider)
    assert result.ok
    prompt = provider.complete.call_args.kwargs["user"]
    assert "待確認（TBD）" in prompt
    assert "附條件決議" in prompt
    assert "推論其姓名" not in prompt
    assert prompt.count("我們回去再看看。") == 1


def test_length_limit_does_not_publish_partial_summary(tmp_path, capsys):
    provider = OpenAICompatProvider(
        "http://localhost:8080/v1",
        transport=lambda **kw: (200, {}, b'{"choices":[{"message":{"content":"part"},"finish_reason":"length"}]}'),
    )
    with pytest.raises(ProviderError, match="截斷"):
        provider.complete("", "請整理")
    transcript = tmp_path / "a_transcript.md"
    transcript.write_text("逐字稿", encoding="utf-8")
    target = tmp_path / "a_summary.md"
    assert not run_meeting_summary(transcript, target, provider=provider).ok
    assert not target.exists()
    assert not list(tmp_path.glob("*.tmp"))
    assert "截斷" in capsys.readouterr().err


def test_cli_summary_uses_local_profile_and_preserves_prior_result(tmp_path, monkeypatch):
    from pipeline.cli import main
    from pipeline.llm.providers.local import LocalProvider

    config = tmp_path / "local.toml"
    config.write_text('[providers.qwen4]\nkind="llama-server"\nmodel_path="Qwen4.gguf"\n')
    transcript = tmp_path / "demo_transcript.md"
    transcript.write_text("這件事下次再議。", encoding="utf-8")
    old = tmp_path / "demo_summary.md"
    old.write_text("前次結果", encoding="utf-8")
    complete = Mock(return_value="新草稿")
    monkeypatch.setattr(LocalProvider, "complete", complete)
    assert main(["summarize", str(transcript), "--local-only", "--config", str(config),
                 "--summary-llm", "qwen4-draft"]) == 0
    complete.assert_called_once()
    assert "待確認（TBD）" in complete.call_args.kwargs["user"]
    assert old.read_text() == "前次結果"
    assert (tmp_path / "demo_summary_1.md").read_text() == "新草稿\n"
