"""設定檔載入的單元測試。"""
from pathlib import Path

import pytest

from pipeline.config import Config, load_config


class TestLoadConfig:
    def test_missing_file_returns_empty_config(self, tmp_path: Path):
        config = load_config(tmp_path / "nonexistent.toml")
        assert config == Config()

    def test_loads_known_keys(self, tmp_path: Path):
        cfg_file = tmp_path / "meeting_stt.toml"
        cfg_file.write_text(
            'user = "kih"\nprivacy = "local-only"\nllm = "agy"\nagy_model = "Gemini"\n',
            encoding="utf-8",
        )
        config = load_config(cfg_file)
        assert config.user == "kih"
        assert config.privacy == "local-only"
        assert config.llm == "agy"
        assert config.agy_model == "Gemini"

    def test_ignores_unknown_keys(self, tmp_path: Path):
        cfg_file = tmp_path / "meeting_stt.toml"
        cfg_file.write_text(
            'unknown_key = "value"\nensemble = ["cohere", "breeze"]\nllm = "claude"\n',
            encoding="utf-8",
        )
        config = load_config(cfg_file)
        assert config.llm == "claude"

    def test_all_config_keys(self, tmp_path: Path):
        cfg_file = tmp_path / "meeting_stt.toml"
        cfg_file.write_text(
            'user = "u"\nprivacy = "allow-cloud"\n'
            'llm = "agy"\ncorrection_llm = "claude"\n'
            'summary_llm = "codex"\nagy_model = "M"\n',
            encoding="utf-8",
        )
        config = load_config(cfg_file)
        assert config.correction_llm == "claude"
        assert config.summary_llm == "codex"

    def test_invalid_privacy_value_raises(self, tmp_path: Path):
        cfg_file = tmp_path / "meeting_stt.toml"
        cfg_file.write_text('privacy = "invalid-value"\n', encoding="utf-8")
        with pytest.raises(ValueError, match="privacy"):
            load_config(cfg_file)

    def test_no_config_file_path_uses_search_order(self, tmp_path: Path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        cfg_file = tmp_path / "meeting_stt.toml"
        cfg_file.write_text('user = "search-order"\n', encoding="utf-8")
        config = load_config()
        assert config.user == "search-order"

    def test_no_config_found_returns_empty_config(self, tmp_path: Path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        # ~/.config/meeting-stt/config.toml も存在しないディレクトリに
        monkeypatch.setattr(
            "pipeline.config._CONFIG_SEARCH_PATHS",
            [tmp_path / "absent.toml", tmp_path / "also_absent.toml"],
        )
        config = load_config()
        assert config == Config()
