"""隱私開關與 CLI 整合測試。"""
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from meeting_pipeline import main, parse_args


@pytest.fixture(autouse=True)
def _mock_darwin_for_legacy_cli(monkeypatch: pytest.MonkeyPatch) -> None:
    """舊版相容入口 meeting_pipeline.py 僅支援 macOS，於跨平台 CI 固定模擬 darwin。"""
    monkeypatch.setattr(sys, "platform", "darwin")


# ── parse_args 隱私驗收 ────────────────────────────────────────────────────────

class TestPrivacyParseArgs:
    """驗收 3：--local-only 搭配 cloud Provider 在建立輸出目錄前以結束碼 2 拒絕。"""

    def test_local_only_with_explicit_cloud_llm_exits_2(self, tmp_path: Path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        (tmp_path / "demo.m4a").write_bytes(b"fake")
        with pytest.raises(SystemExit) as exc:
            parse_args([str(tmp_path / "demo.m4a"), "--local-only", "--llm", "agy"])
        assert exc.value.code == 2

    def test_local_only_with_cloud_summary_llm_exits_2(self, tmp_path: Path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        (tmp_path / "demo.m4a").write_bytes(b"fake")
        with pytest.raises(SystemExit) as exc:
            parse_args([str(tmp_path / "demo.m4a"), "--local-only", "--summary-llm", "claude"])
        assert exc.value.code == 2

    def test_local_only_with_cloud_correction_llm_exits_2(self, tmp_path: Path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        (tmp_path / "demo.m4a").write_bytes(b"fake")
        with pytest.raises(SystemExit) as exc:
            parse_args([str(tmp_path / "demo.m4a"), "--local-only", "--correction-llm", "codex"])
        assert exc.value.code == 2

    def test_local_only_with_local_provider_ok(self, tmp_path: Path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        (tmp_path / "demo.m4a").write_bytes(b"fake")
        # local: Provider 是 local，不應被拒絕
        args = parse_args([
            str(tmp_path / "demo.m4a"),
            "--local-only",
            "--llm", "local:/path/model.gguf",
        ])
        assert args.local_only is True

    def test_local_only_with_localhost_openai_compat_ok(self, tmp_path: Path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        (tmp_path / "demo.m4a").write_bytes(b"fake")
        args = parse_args([
            str(tmp_path / "demo.m4a"),
            "--local-only",
            "--llm", "openai-compat:http://localhost:8080/v1",
        ])
        assert args.local_only is True

    def test_local_only_without_explicit_provider_ok(self, tmp_path: Path, monkeypatch):
        """--local-only 未設定 Provider 時不應在 parse_args 失敗（執行時跳過總結）。"""
        monkeypatch.chdir(tmp_path)
        (tmp_path / "demo.m4a").write_bytes(b"fake")
        args = parse_args([str(tmp_path / "demo.m4a"), "--local-only"])
        assert args.local_only is True

    def test_config_file_cloud_llm_with_local_only_flag_exits_2(
        self, tmp_path: Path, monkeypatch
    ):
        """設定檔中設定 cloud Provider，CLI 加 --local-only 應被拒絕。"""
        monkeypatch.chdir(tmp_path)
        (tmp_path / "demo.m4a").write_bytes(b"fake")
        cfg = tmp_path / "meeting_stt.toml"
        cfg.write_text('llm = "claude"\n', encoding="utf-8")
        with pytest.raises(SystemExit) as exc:
            parse_args([str(tmp_path / "demo.m4a"), "--local-only", "--config", str(cfg)])
        assert exc.value.code == 2

    def test_unknown_llm_spec_exits_2(self, tmp_path: Path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        (tmp_path / "demo.m4a").write_bytes(b"fake")
        with pytest.raises(SystemExit) as exc:
            parse_args([str(tmp_path / "demo.m4a"), "--llm", "unknown-provider"])
        assert exc.value.code == 2


# ── main() 隱私執行時行為 ─────────────────────────────────────────────────────

FAKE_WORDS = []
FAKE_TURNS = []


def _run_main_patched(argv, tmp_path, summary_ok=True):
    from pipeline.models import SpeakerTurn, WordToken
    fake_words = [WordToken(word="測試", start=0.0, end=1.0)]
    fake_turns = [SpeakerTurn(start=0.0, end=1.0, speaker="SPEAKER_00")]
    with (
        patch("meeting_pipeline.normalized_audio_wav") as mock_norm,
        patch("meeting_pipeline.transcribe_words", return_value=fake_words),
        patch("meeting_pipeline.diarize_speakers", return_value=fake_turns),
        patch("meeting_pipeline.generate_meeting_summary", return_value=summary_ok) as mock_sum,
    ):
        mock_norm.return_value.__enter__.return_value = tmp_path / "temp.wav"
        exit_code = main(argv)
    return exit_code, mock_sum


def test_local_only_without_explicit_provider_skips_summary(tmp_path: Path, capsys):
    """--local-only 且未設定 Provider（預設 agy）時，應跳過總結並印出提示，結束碼 0。"""
    audio = tmp_path / "demo.m4a"
    audio.write_bytes(b"fake")
    exit_code, mock_sum = _run_main_patched(
        [str(audio), "--local-only", "--output-dir", str(tmp_path / "out")],
        tmp_path,
    )
    assert exit_code == 0
    mock_sum.assert_not_called()
    err = capsys.readouterr().err
    assert "local-only" in err or "跳過" in err


def test_local_only_with_explicit_local_provider_calls_summary(tmp_path: Path):
    """--local-only 搭配 local Provider，總結應正常執行。"""
    audio = tmp_path / "demo.m4a"
    audio.write_bytes(b"fake")
    exit_code, mock_sum = _run_main_patched(
        [
            str(audio),
            "--local-only",
            "--summary-llm", "local:/path/model.gguf",
            "--output-dir", str(tmp_path / "out"),
        ],
        tmp_path,
    )
    # generate_meeting_summary 應被呼叫（帶 provider=）
    mock_sum.assert_called_once()
    # 呼叫時應包含 provider 參數（非 agy_model）
    kwargs = mock_sum.call_args.kwargs
    assert "provider" in kwargs


def test_explicit_llm_passed_as_provider_to_summary(tmp_path: Path):
    """--llm 指定 provider 時，summary 以 provider= 呼叫，不傳 agy_model。"""
    audio = tmp_path / "demo.m4a"
    audio.write_bytes(b"fake")
    exit_code, mock_sum = _run_main_patched(
        [
            str(audio),
            "--llm", "openai-compat:http://localhost:9090/v1",
            "--output-dir", str(tmp_path / "out"),
        ],
        tmp_path,
    )
    kwargs = mock_sum.call_args.kwargs
    assert "provider" in kwargs
    assert kwargs.get("agy_model") is None
