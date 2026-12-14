"""Ticket 62：聲紋設定模型（[voiceprint]）與說話者名稱格式化測試。"""

from __future__ import annotations

from pathlib import Path

import pytest


def test_voiceprint_settings_defaults_attached_to_config(tmp_path: Path) -> None:
    """未設定 [voiceprint] 時，Config.voiceprint 應提供規格預設值。"""
    from pipeline.config import Config, VoiceprintSettings, load_config

    cfg = Config()
    assert isinstance(cfg.voiceprint, VoiceprintSettings)
    assert cfg.voiceprint.enabled is True
    assert cfg.voiceprint.campplus_threshold == 0.65
    assert cfg.voiceprint.campplus_margin == 0.08
    assert cfg.voiceprint.pyannote_threshold == 0.65
    assert cfg.voiceprint.pyannote_margin == 0.08
    assert cfg.voiceprint.ja_verified is False

    cfg_path = tmp_path / "empty.toml"
    cfg_path.write_text("", encoding="utf-8")
    loaded = load_config(cfg_path)
    assert loaded.voiceprint == VoiceprintSettings()


def test_voiceprint_settings_parsed_from_toml(tmp_path: Path) -> None:
    """load_config 正確解析 [voiceprint] 區段與邊界合法數值。"""
    from pipeline.config import load_config

    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text(
        "[voiceprint]\n"
        "enabled = false\n"
        "campplus_threshold = 0.72\n"
        "campplus_margin = 0.0\n"
        "pyannote_threshold = 1.0\n"
        "pyannote_margin = 1.0\n"
        "ja_verified = true\n",
        encoding="utf-8",
    )
    loaded = load_config(cfg_path)
    vp = loaded.voiceprint
    assert vp.enabled is False
    assert vp.campplus_threshold == 0.72
    assert vp.campplus_margin == 0.0
    assert vp.pyannote_threshold == 1.0
    assert vp.pyannote_margin == 1.0
    assert vp.ja_verified is True


@pytest.mark.parametrize(
    ("toml_line", "field_name"),
    [
        ("enabled = 1", "enabled"),
        ('enabled = "true"', "enabled"),
        ("ja_verified = 0", "ja_verified"),
        ('ja_verified = "false"', "ja_verified"),
        ("campplus_threshold = true", "campplus_threshold"),
        ("campplus_threshold = 0.0", "campplus_threshold"),
        ("campplus_threshold = -0.1", "campplus_threshold"),
        ("campplus_threshold = 1.01", "campplus_threshold"),
        ("pyannote_threshold = false", "pyannote_threshold"),
        ("pyannote_threshold = 0.0", "pyannote_threshold"),
        ("pyannote_threshold = 1.2", "pyannote_threshold"),
        ("campplus_margin = true", "campplus_margin"),
        ("campplus_margin = -0.01", "campplus_margin"),
        ("campplus_margin = 1.01", "campplus_margin"),
        ("pyannote_margin = false", "pyannote_margin"),
        ("pyannote_margin = -0.5", "pyannote_margin"),
        ("pyannote_margin = 1.5", "pyannote_margin"),
    ],
)
def test_voiceprint_settings_rejects_invalid_values(
    tmp_path: Path, toml_line: str, field_name: str
) -> None:
    """validate_voiceprint_settings 拒絕布林值冒充數值、越界數值與非布林旗標。"""
    from pipeline.config import load_config

    cfg_path = tmp_path / "bad.toml"
    cfg_path.write_text(f"[voiceprint]\n{toml_line}\n", encoding="utf-8")
    with pytest.raises(ValueError, match=field_name):
        load_config(cfg_path)


def test_validate_voiceprint_settings_direct_and_non_dict_section(tmp_path: Path) -> None:
    """validate_voiceprint_settings 可直接呼叫且非表型別 [voiceprint] 會拋出 ValueError。"""
    from pipeline.config import validate_voiceprint_settings

    vp = validate_voiceprint_settings(
        enabled=True,
        campplus_threshold=1,  # 整數 1 轉 float 1.0 合法
        campplus_margin=0,
        pyannote_threshold=0.7,
        pyannote_margin=0.1,
        ja_verified=False,
    )
    assert vp.campplus_threshold == 1.0
    assert isinstance(vp.campplus_threshold, float)
    assert vp.campplus_margin == 0.0
    assert isinstance(vp.campplus_margin, float)

    with pytest.raises(ValueError, match="campplus_threshold"):
        validate_voiceprint_settings(campplus_threshold=float("nan"))

    cfg_path = tmp_path / "bad_section.toml"
    cfg_path.write_text('voiceprint = "invalid"\n', encoding="utf-8")
    from pipeline.config import load_config

    with pytest.raises(ValueError, match="voiceprint"):
        load_config(cfg_path)


def test_format_display_names_roundtrip() -> None:
    """format_display_names 與 parse_display_names 互補，忽略空白並排序輸出。"""
    from pipeline.speakers import format_display_names, parse_display_names

    assert format_display_names({}) is None
    assert format_display_names({"SPEAKER_00": "  "}) is None
    formatted = format_display_names({"SPEAKER_01": "李主任", "SPEAKER_00": " 王經理 "})
    assert formatted == "SPEAKER_00=王經理,SPEAKER_01=李主任"
    assert parse_display_names(formatted) == {"SPEAKER_00": "王經理", "SPEAKER_01": "李主任"}
