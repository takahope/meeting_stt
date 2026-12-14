"""設定檔載入的單元測試。"""
from pathlib import Path

import pytest

from pipeline.config import Config, ProviderProfile, load_config, read_raw_config_toml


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

    def test_load_config_resolves_home_dynamically_after_import(
        self, tmp_path: Path, monkeypatch
    ):
        """模組匯入後切換 HOME，load_config() 應動態讀取新 HOME 的 config.toml 而非快取舊 HOME。"""
        workdir = tmp_path / "empty_cwd"
        workdir.mkdir()
        monkeypatch.chdir(workdir)

        home_a = tmp_path / "home_a"
        cfg_a = home_a / ".config" / "meeting-stt" / "config.toml"
        cfg_a.parent.mkdir(parents=True)
        cfg_a.write_text('user = "alice"\njobs_db = "sqlite:///a.db"\n', encoding="utf-8")

        home_b = tmp_path / "home_b"
        home_b.mkdir()

        monkeypatch.setenv("HOME", str(home_a))
        loaded_a = load_config()
        assert loaded_a.user == "alice"
        assert loaded_a.jobs_db == "sqlite:///a.db"

        monkeypatch.setenv("HOME", str(home_b))
        loaded_b = load_config()
        assert loaded_b == Config()


class TestLoadConfigProviders:
    def test_no_providers_gives_empty_dict(self, tmp_path: Path):
        cfg_file = tmp_path / "meeting_stt.toml"
        cfg_file.write_text('user = "u"\n', encoding="utf-8")
        config = load_config(cfg_file)
        assert config.providers == {}

    def test_providers_parsed(self, tmp_path: Path):
        cfg_file = tmp_path / "meeting_stt.toml"
        cfg_file.write_text(
            '[providers.lmstudio]\n'
            'kind = "openai-compat"\n'
            'base_url = "http://localhost:1234/v1"\n'
            'model = "qwen3-14b"\n'
            'api_key_env = "LMSTUDIO_KEY"\n'
            'locality = "local"\n',
            encoding="utf-8",
        )
        config = load_config(cfg_file)
        assert "lmstudio" in config.providers
        p = config.providers["lmstudio"]
        assert isinstance(p, ProviderProfile)
        assert p.kind == "openai-compat"
        assert p.base_url == "http://localhost:1234/v1"
        assert p.model == "qwen3-14b"
        assert p.api_key_env == "LMSTUDIO_KEY"
        assert p.locality == "local"

    def test_provider_model_defaults_to_default(self, tmp_path: Path):
        cfg_file = tmp_path / "meeting_stt.toml"
        cfg_file.write_text(
            '[providers.myp]\nkind = "openai-compat"\nbase_url = "http://localhost:8080/v1"\n',
            encoding="utf-8",
        )
        config = load_config(cfg_file)
        assert config.providers["myp"].model == "default"

    def test_provider_optional_fields_default_to_none(self, tmp_path: Path):
        cfg_file = tmp_path / "meeting_stt.toml"
        cfg_file.write_text(
            '[providers.myp]\nkind = "openai-compat"\nbase_url = "http://localhost:8080/v1"\n',
            encoding="utf-8",
        )
        config = load_config(cfg_file)
        p = config.providers["myp"]
        assert p.api_key_env is None
        assert p.locality is None

    def test_multiple_providers(self, tmp_path: Path):
        cfg_file = tmp_path / "meeting_stt.toml"
        cfg_file.write_text(
            '[providers.a]\nkind = "openai-compat"\nbase_url = "http://localhost:1/v1"\n'
            '[providers.b]\nkind = "openai-compat"\nbase_url = "http://localhost:2/v1"\n',
            encoding="utf-8",
        )
        config = load_config(cfg_file)
        assert set(config.providers.keys()) == {"a", "b"}

    def test_invalid_provider_name_raises(self, tmp_path: Path):
        cfg_file = tmp_path / "meeting_stt.toml"
        cfg_file.write_text(
            '[providers."My Provider!"]\n'
            'kind = "openai-compat"\nbase_url = "http://localhost/v1"\n',
            encoding="utf-8",
        )
        with pytest.raises(ValueError, match="providers"):
            load_config(cfg_file)

    def test_unsupported_kind_raises(self, tmp_path: Path):
        cfg_file = tmp_path / "meeting_stt.toml"
        cfg_file.write_text(
            '[providers.myp]\nkind = "anthropic"\nbase_url = "http://localhost/v1"\n',
            encoding="utf-8",
        )
        with pytest.raises(ValueError, match="kind"):
            load_config(cfg_file)

    def test_missing_base_url_raises(self, tmp_path: Path):
        cfg_file = tmp_path / "meeting_stt.toml"
        cfg_file.write_text(
            '[providers.myp]\nkind = "openai-compat"\n',
            encoding="utf-8",
        )
        with pytest.raises(ValueError, match="base_url"):
            load_config(cfg_file)

    def test_invalid_locality_raises(self, tmp_path: Path):
        cfg_file = tmp_path / "meeting_stt.toml"
        cfg_file.write_text(
            '[providers.myp]\nkind = "openai-compat"\nbase_url = "http://localhost/v1"\n'
            'locality = "unknown"\n',
            encoding="utf-8",
        )
        with pytest.raises(ValueError, match="locality"):
            load_config(cfg_file)

    def test_provider_name_with_hyphens_and_numbers(self, tmp_path: Path):
        """名稱允許 a-z、0-9、- 與 _。"""
        cfg_file = tmp_path / "meeting_stt.toml"
        cfg_file.write_text(
            '[providers.my-provider-01]\nkind = "openai-compat"\nbase_url = "http://localhost/v1"\n',
            encoding="utf-8",
        )
        config = load_config(cfg_file)
        assert "my-provider-01" in config.providers


class TestLoadConfigLlamaServerParams:
    """llama-server 六項推論取樣與上下文參數解析與驗證（Ticket 55）。"""

    def test_legacy_llama_server_profile_gets_new_defaults(self, tmp_path: Path):
        cfg_file = tmp_path / "meeting_stt.toml"
        cfg_file.write_text(
            '[providers.qwen4]\n'
            'kind = "llama-server"\n'
            'model_path = "/models/qwen4.gguf"\n',
            encoding="utf-8",
        )
        config = load_config(cfg_file)
        p = config.providers["qwen4"]
        assert p.temperature == 1.0
        assert p.top_p == 0.95
        assert p.top_k == 20
        assert p.min_p == 0.0
        assert p.max_tokens is None
        assert p.context_size == 128000

    def test_explicit_and_boundary_values_parsed(self, tmp_path: Path):
        cfg_file = tmp_path / "meeting_stt.toml"
        cfg_file.write_text(
            '[providers.qwen4]\n'
            'kind = "llama-server"\n'
            'model_path = "/models/qwen4.gguf"\n'
            'temperature = 0\n'
            'top_p = 1.0\n'
            'top_k = 0\n'
            'min_p = 1\n'
            'max_tokens = 4096\n'
            'context_size = 0\n',
            encoding="utf-8",
        )
        config = load_config(cfg_file)
        p = config.providers["qwen4"]
        assert p.temperature == 0.0
        assert isinstance(p.temperature, float)
        assert p.top_p == 1.0
        assert p.top_k == 0
        assert p.min_p == 1.0
        assert isinstance(p.min_p, float)
        assert p.max_tokens == 4096
        assert p.context_size == 0

    @pytest.mark.parametrize(
        ("toml_line", "field_name"),
        [
            ("temperature = true", "temperature"),
            ("temperature = -0.1", "temperature"),
            ('temperature = "1.0"', "temperature"),
            ("top_p = true", "top_p"),
            ("top_p = 0.0", "top_p"),
            ("top_p = -0.5", "top_p"),
            ("top_p = 1.01", "top_p"),
            ("top_k = false", "top_k"),
            ("top_k = -1", "top_k"),
            ("top_k = 1.5", "top_k"),
            ("min_p = false", "min_p"),
            ("min_p = -0.01", "min_p"),
            ("min_p = 1.01", "min_p"),
            ("max_tokens = true", "max_tokens"),
            ("max_tokens = 0", "max_tokens"),
            ("max_tokens = -10", "max_tokens"),
            ("max_tokens = 10.5", "max_tokens"),
            ("context_size = false", "context_size"),
            ("context_size = -1", "context_size"),
            ("context_size = 32768.5", "context_size"),
        ],
    )
    def test_invalid_llama_server_params_raise_value_error(
        self, tmp_path: Path, toml_line: str, field_name: str
    ):
        cfg_file = tmp_path / "meeting_stt.toml"
        cfg_file.write_text(
            '[providers.qwen4]\n'
            'kind = "llama-server"\n'
            'model_path = "/models/qwen4.gguf"\n'
            f'{toml_line}\n',
            encoding="utf-8",
        )
        with pytest.raises(ValueError, match=field_name):
            load_config(cfg_file)


def test_read_raw_config_toml_returns_empty_or_parsed_dict(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    missing = tmp_path / "missing.toml"
    assert read_raw_config_toml(missing) == {}

    cfg_file = tmp_path / "meeting_stt.toml"
    cfg_file.write_text("[voiceprint]\nenabled = false\n", encoding="utf-8")
    assert read_raw_config_toml(cfg_file) == {"voiceprint": {"enabled": False}}

    monkeypatch.setattr("pipeline.config._CONFIG_SEARCH_PATHS", [cfg_file])
    assert read_raw_config_toml() == {"voiceprint": {"enabled": False}}
