"""generate_meeting_summary 以 Provider 介面運作的測試（與既有 test_summarizer.py 分離，
確保 Provider 路徑與舊 agy 路徑可獨立驗證）。"""
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from pipeline.cancellation import CancelledError, CancelToken
from pipeline.llm.base import ProviderError
from pipeline.llm.providers.openai_compat import OpenAICompatProvider
from pipeline.llm.retry import AttemptProgress, RetryPolicy
from pipeline.summarizer import (
    SummaryResult,
    build_agy_prompt,
    generate_meeting_summary,
    run_meeting_summary,
)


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


class TestRunMeetingSummaryRetryAndCancel:
    def test_cloud_retry_succeeds_on_second_attempt_and_reports_attempts(self, tmp_path: Path):
        transcript = tmp_path / "t_transcript.md"
        transcript.write_text("逐字稿內容", encoding="utf-8")
        summary = tmp_path / "t_summary.md"

        calls = 0

        def fake_transport(*, url, headers, body, timeout, cancel_token):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise TimeoutError("timed out")
            import json
            return 200, {}, json.dumps({"choices": [{"message": {"content": "# 總結\n重點"}}]}).encode("utf-8")

        provider = OpenAICompatProvider("https://api.example.com/v1", transport=fake_transport)
        progress: list[AttemptProgress] = []
        policy = RetryPolicy(timeout_sec=1.0, max_attempts=3, backoff_sec=(0.0, 0.0))

        res = run_meeting_summary(
            transcript,
            summary,
            provider=provider,
            on_attempt=progress.append,
            retry_policy=policy,
        )

        assert res == SummaryResult(ok=True, cancelled=False, error=None, attempts=2)
        assert summary.read_text(encoding="utf-8") == "# 總結\n重點\n"
        assert [(p.attempt, p.max_attempts) for p in progress] == [(1, 3), (1, 3), (2, 3)]

    def test_all_attempts_fail_preserves_existing_summary_and_cleans_tmp(self, tmp_path: Path):
        transcript = tmp_path / "t_transcript.md"
        transcript.write_text("逐字稿內容", encoding="utf-8")
        summary = tmp_path / "t_summary.md"
        summary.write_text("舊版總結\n", encoding="utf-8")

        def failing_transport(*, url, headers, body, timeout, cancel_token):
            raise TimeoutError("read timeout")

        provider = OpenAICompatProvider("https://api.example.com/v1", transport=failing_transport)
        policy = RetryPolicy(timeout_sec=1.0, max_attempts=3, backoff_sec=(0.0, 0.0))

        res = run_meeting_summary(transcript, summary, provider=provider, retry_policy=policy)

        assert res.ok is False
        assert res.cancelled is False
        assert res.attempts == 3
        assert res.error and "3/3" in res.error
        assert summary.read_text(encoding="utf-8") == "舊版總結\n"
        assert list(tmp_path.glob("*.tmp")) == []

    def test_before_commit_cancellation_prevents_writing_tmp_or_target(self, tmp_path: Path):
        transcript = tmp_path / "t_transcript.md"
        transcript.write_text("逐字稿內容", encoding="utf-8")
        summary = tmp_path / "t_summary.md"
        summary.write_text("舊版總結\n", encoding="utf-8")
        provider = _make_provider(text="遲到的新版總結")

        def reject_commit() -> bool:
            return False

        res = run_meeting_summary(
            transcript,
            summary,
            provider=provider,
            before_commit=reject_commit,
        )

        assert res.ok is False
        assert res.cancelled is True
        assert summary.read_text(encoding="utf-8") == "舊版總結\n"
        assert list(tmp_path.glob("*.tmp")) == []

    def test_cancel_token_aborts_and_does_not_print_failure_rerun(self, tmp_path: Path, capsys):
        transcript = tmp_path / "t_transcript.md"
        transcript.write_text("逐字稿內容", encoding="utf-8")
        summary = tmp_path / "t_summary.md"
        token = CancelToken()

        def aborting_transport(*, url, headers, body, timeout, cancel_token):
            token.cancel()
            raise CancelledError("已停止")

        provider = OpenAICompatProvider("https://api.example.com/v1", transport=aborting_transport)
        res = run_meeting_summary(transcript, summary, provider=provider, cancel_token=token)

        assert res.ok is False
        assert res.cancelled is True
        assert not summary.exists()
        assert list(tmp_path.glob("*.tmp")) == []
        err = capsys.readouterr().err
        assert "會議總結失敗" not in err
