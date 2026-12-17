"""Ticket 71：meeting transcribe 的 ASR 動態解析與隱私守門。"""
from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from pipeline.cli import main


CONFIG = """\
[pipeline]
no_summary = true
no_correction = true

[asr_providers.remote]
kind = "openai-audio-compat"
base_url = "https://api.example.test/v1"
model = "whisper-1"
"""


def _audio(tmp_path: Path) -> tuple[Path, Path, Path]:
    audio = tmp_path / "private.m4a"
    audio.write_bytes(b"audio")
    config = tmp_path / "config.toml"
    config.write_text(CONFIG, encoding="utf-8")
    return audio, config, tmp_path / "out"


def test_transcribe_local_only_rejects_cloud_asr_before_transcription(tmp_path: Path, capsys) -> None:
    """--local-only 應明確指出受阻 asr: 引擎，且不得建立輸出或開始轉錄。"""
    audio, config, output = _audio(tmp_path)
    with patch("pipeline.transcription.run_transcription") as transcribe:
        with pytest.raises(SystemExit) as exc:
            main([
                "transcribe", str(audio), "--config", str(config),
                "--engines", "cohere,asr:remote", "--diarization", "none",
                "--local-only", "--output-dir", str(output),
            ])
    assert exc.value.code == 2
    error = capsys.readouterr().err
    assert "local_only" in error
    assert "asr:remote" in error
    transcribe.assert_not_called()
    assert not output.exists()


def test_transcribe_builds_profile_aware_engine_and_passes_dynamic_languages(tmp_path: Path) -> None:
    """允許上雲時 CLI 要用共用 engine resolver，而非固定本機 engine registry。"""
    audio, config, output = _audio(tmp_path)
    config.write_text(CONFIG + '\n[pipeline.engine_languages]\n"asr:remote" = "auto"\n', encoding="utf-8")
    cloud_engine = MagicMock()
    raw_path = tmp_path / "audio_raw_asr.json"
    with (
        patch("pipeline.engines.get_engine", return_value=cloud_engine) as get_engine,
        patch("pipeline.diarization_backends.get_backend", return_value=MagicMock()),
        patch("pipeline.transcription.compile_glossary_asr_prompts", return_value=None),
        patch("pipeline.transcription.run_transcription", return_value=raw_path) as transcribe,
        patch("pipeline.cli._run_import_raw", return_value=0),
    ):
        code = main([
            "transcribe", str(audio), "--config", str(config),
            "--engines", "asr:remote", "--timing-engine", "asr:remote",
            "--diarization", "none", "--output-dir", str(output),
        ])
    assert code == 0
    get_engine.assert_called_once()
    assert get_engine.call_args.args[0] == "asr:remote"
    assert get_engine.call_args.kwargs["asr_profiles"]["remote"].model == "whisper-1"
    assert transcribe.call_args.kwargs["engine_list"] == [cloud_engine]
    assert transcribe.call_args.kwargs["engine_languages"] == {"asr:remote": "auto"}
