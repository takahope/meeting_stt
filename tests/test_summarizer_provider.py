"""generate_meeting_summary 以 Provider 介面運作的測試（與既有 test_summarizer.py 分離，
確保 Provider 路徑與舊 agy 路徑可獨立驗證）。"""
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from pipeline.llm.base import ProviderError
from pipeline.summarizer import build_agy_prompt, generate_meeting_summary


def _make_provider(text="摘要結果", raises=None):
    """建立一個替身 Provider。"""
    provider = MagicMock()
    provider.name = "mock-provider"
    provider.locality = "local"
    provider.max_prompt_bytes = None
    if raises:
        provider.complete.side_effect = raises
    else:
        provider.complete.return_value = text
    return provider


class TestGenerateMeetingSummaryWithProvider:
    def test_provider_called_with_agy_prompt_text(self, tmp_path: Path):
        transcript = tmp_path / "t_transcript.md"
        transcript.write_text("**[00:00:01,000 - 00:00:02,000] [SPEAKER_00]**\n內容", encoding="utf-8")
        summary = tmp_path / "t_summary.md"
        provider = _make_provider()

        ok = generate_meeting_summary(transcript, summary, provider=provider)

        assert ok is True
        provider.complete.assert_called_once()
        call_kwargs = provider.complete.call_args.kwargs
        user = call_kwargs.get("user") or provider.complete.call_args.args[1]
        # user 應等於 build_agy_prompt(transcript_text)（字節相同）
        expected_prompt = build_agy_prompt(
            "**[00:00:01,000 - 00:00:02,000] [SPEAKER_00]**\n內容"
        )
        assert user == expected_prompt

    def test_provider_result_written_atomically(self, tmp_path: Path):
        transcript = tmp_path / "t_transcript.md"
        transcript.write_text("逐字稿", encoding="utf-8")
        summary = tmp_path / "t_summary.md"
        provider = _make_provider(text="  # 標題\n內容\n\n")

        ok = generate_meeting_summary(transcript, summary, provider=provider)

        assert ok is True
        assert summary.read_text(encoding="utf-8") == "# 標題\n內容\n"
        assert list(tmp_path.glob("*.tmp")) == []

    def test_provider_error_returns_false_and_prints_stderr(self, tmp_path: Path, capsys):
        transcript = tmp_path / "t_transcript.md"
        transcript.write_text("逐字稿", encoding="utf-8")
        summary = tmp_path / "t_summary.md"
        provider = _make_provider(raises=ProviderError("連線失敗"))

        ok = generate_meeting_summary(transcript, summary, provider=provider)

        assert ok is False
        assert not summary.exists()
        assert list(tmp_path.glob("*.tmp")) == []
        err = capsys.readouterr().err
        assert "連線失敗" in err
        assert "--summarize-only" in err

    def test_provider_oversized_prompt_rejected(self, tmp_path: Path, capsys):
        transcript = tmp_path / "t_transcript.md"
        transcript.write_text("字" * 35_000, encoding="utf-8")  # 每字 3 bytes → >100_000
        summary = tmp_path / "t_summary.md"
        provider = MagicMock()
        provider.name = "mock"
        provider.locality = "local"
        provider.max_prompt_bytes = 100_000

        ok = generate_meeting_summary(transcript, summary, provider=provider)

        assert ok is False
        provider.complete.assert_not_called()
        assert "過長" in capsys.readouterr().err

    def test_provider_no_max_prompt_bytes_allows_large_prompt(self, tmp_path: Path):
        transcript = tmp_path / "t_transcript.md"
        transcript.write_text("字" * 35_000, encoding="utf-8")
        summary = tmp_path / "t_summary.md"
        provider = _make_provider(text="摘要")
        provider.max_prompt_bytes = None

        ok = generate_meeting_summary(transcript, summary, provider=provider)

        assert ok is True
        provider.complete.assert_called_once()
