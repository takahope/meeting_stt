from __future__ import annotations

import stat
from pathlib import Path

import pytest

from pipeline.config import load_config, validate_engine_languages
from pipeline.llm.secrets import (
    delete_asr_api_key,
    read_api_key,
    read_asr_api_key,
    write_api_key,
    write_asr_api_key,
)


def test_asr_profiles_parse_defaults_and_dynamic_engine_settings(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    path.write_text(
        """
[asr_providers.google]
kind = "gemini-transcribe"
model = "gemini-transcribe-1"
[asr_providers.local_whisper]
kind = "openai-audio-compat"
base_url = "http://192.168.1.8:8000/v1"
model = "whisper-1"
[pipeline]
engines = ["breeze", "asr:google", "asr:local_whisper"]
timing_engine = "asr:google"
[pipeline.engine_languages]
"asr:google" = "auto"
"asr:local_whisper" = "en"
""",
        encoding="utf-8",
    )

    config = load_config(path)

    google = config.asr_providers["google"]
    assert google.effective_locality == "cloud"
    assert google.auth_mode == "ai-studio"
    assert google.mode == "verbatim"
    assert google.supports_word_timestamps is True
    assert google.whole_audio is True
    local = config.asr_providers["local_whisper"]
    assert local.effective_locality == "local"
    assert local.max_upload_mb == 24
    assert config.pipeline.engine_languages == {
        "asr:google": "auto",
        "asr:local_whisper": "en",
    }


def test_asr_profile_rejects_invalid_vertex_configuration(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    path.write_text(
        '[asr_providers.bad]\nkind = "gemini-transcribe"\nmodel = "m"\n'
        'auth_mode = "vertex-ai"\n',
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="project"):
        load_config(path)


def test_asr_language_validation_rejects_unknown_profile() -> None:
    with pytest.raises(ValueError, match="asr:missing"):
        validate_engine_languages({"asr:missing": "en"}, asr_profiles={})


def test_asr_and_llm_secrets_are_isolated_and_private(tmp_path: Path) -> None:
    path = tmp_path / "secrets.toml"
    write_api_key("shared", "llm-secret", secrets_path=path)
    write_asr_api_key("shared", "asr-secret", secrets_path=path)

    assert read_api_key("shared", secrets_path=path) == "llm-secret"
    assert read_asr_api_key("shared", secrets_path=path) == "asr-secret"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert delete_asr_api_key("shared", secrets_path=path) is True
    assert read_api_key("shared", secrets_path=path) == "llm-secret"
