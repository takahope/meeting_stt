"""LLM Provider 規格字串解析的單元測試。"""
import pytest

from pipeline.llm.providers.agy import AgyProvider
from pipeline.llm.providers.claude import ClaudeProvider
from pipeline.llm.providers.codex import CodexProvider
from pipeline.llm.providers.local import LocalProvider
from pipeline.llm.providers.openai_compat import OpenAICompatProvider
from pipeline.llm.registry import parse_provider


class TestParseProvider:
    def test_agy(self):
        p = parse_provider("agy")
        assert isinstance(p, AgyProvider)
        assert p.name == "agy"

    def test_agy_with_model(self):
        p = parse_provider("agy:Gemini 3.8 Flash (High)")
        assert isinstance(p, AgyProvider)
        assert p.name == "agy:Gemini 3.8 Flash (High)"

    def test_claude(self):
        p = parse_provider("claude")
        assert isinstance(p, ClaudeProvider)
        assert p.locality == "cloud"

    def test_codex(self):
        p = parse_provider("codex")
        assert isinstance(p, CodexProvider)
        assert p.locality == "cloud"

    def test_openai_compat_local(self):
        p = parse_provider("openai-compat:http://localhost:8080/v1")
        assert isinstance(p, OpenAICompatProvider)
        assert p.locality == "local"

    def test_openai_compat_cloud(self):
        p = parse_provider("openai-compat:https://api.openai.com/v1")
        assert isinstance(p, OpenAICompatProvider)
        assert p.locality == "cloud"

    def test_local(self):
        p = parse_provider("local:/path/to/model.gguf")
        assert isinstance(p, LocalProvider)
        assert p.locality == "local"
        assert p.name == "local:/path/to/model.gguf"

    def test_unknown_spec_raises_value_error(self):
        with pytest.raises(ValueError, match="無法辨識"):
            parse_provider("unknown-provider")

    def test_openai_compat_missing_url_raises(self):
        with pytest.raises(ValueError, match="base_url"):
            parse_provider("openai-compat:")

    def test_local_missing_path_raises(self):
        with pytest.raises(ValueError, match="模型路徑"):
            parse_provider("local:")


class TestParseProviderProfile:
    """profile:<name> 規格字串解析測試。"""

    def _make_profiles(self, **kwargs):
        from pipeline.config import ProviderProfile
        return {
            name: ProviderProfile(
                kind="openai-compat",
                base_url=kwargs.get("base_url", "http://localhost:1234/v1"),
                model=kwargs.get("model", "default"),
                api_key_env=kwargs.get("api_key_env"),
                locality=kwargs.get("locality"),
            )
            for name in ["lmstudio"]
        }

    def test_profile_spec_creates_openai_compat_provider(self):
        from pipeline.config import ProviderProfile
        profiles = {"lmstudio": ProviderProfile(kind="openai-compat", base_url="http://localhost:1234/v1")}
        p = parse_provider("profile:lmstudio", profiles=profiles)
        assert isinstance(p, OpenAICompatProvider)

    def test_profile_spec_passes_model(self):
        from pipeline.config import ProviderProfile
        profiles = {"lmstudio": ProviderProfile(kind="openai-compat", base_url="http://localhost:1234/v1", model="qwen3-14b")}
        p = parse_provider("profile:lmstudio", profiles=profiles)
        assert p._model == "qwen3-14b"

    def test_profile_local_url_is_local(self):
        from pipeline.config import ProviderProfile
        profiles = {"lmstudio": ProviderProfile(kind="openai-compat", base_url="http://localhost:1234/v1")}
        p = parse_provider("profile:lmstudio", profiles=profiles)
        assert p.locality == "local"

    def test_profile_remote_url_is_cloud(self):
        from pipeline.config import ProviderProfile
        profiles = {"cloudp": ProviderProfile(kind="openai-compat", base_url="https://api.openai.com/v1")}
        p = parse_provider("profile:cloudp", profiles=profiles)
        assert p.locality == "cloud"

    def test_profile_locality_override_local(self):
        """locality='local' 覆寫讓遠端位址也視為本機。"""
        from pipeline.config import ProviderProfile
        profiles = {"mylocal": ProviderProfile(kind="openai-compat", base_url="https://api.example.com/v1", locality="local")}
        p = parse_provider("profile:mylocal", profiles=profiles)
        assert p.locality == "local"

    def test_profile_locality_override_cloud(self):
        """locality='cloud' 覆寫讓本機位址也視為雲端。"""
        from pipeline.config import ProviderProfile
        profiles = {"mycloud": ProviderProfile(kind="openai-compat", base_url="http://localhost:1234/v1", locality="cloud")}
        p = parse_provider("profile:mycloud", profiles=profiles)
        assert p.locality == "cloud"

    def test_unknown_profile_raises_value_error(self):
        from pipeline.config import ProviderProfile
        profiles = {"lmstudio": ProviderProfile(kind="openai-compat", base_url="http://localhost:1234/v1")}
        with pytest.raises(ValueError, match="找不到.*設定檔"):
            parse_provider("profile:nonexistent", profiles=profiles)

    def test_profile_missing_name_raises(self):
        with pytest.raises(ValueError, match="設定檔名稱"):
            parse_provider("profile:", profiles={})

    def test_profile_loads_config_when_profiles_none(self, tmp_path, monkeypatch):
        """profiles=None 時自動從設定檔載入。"""
        from pipeline.config import ProviderProfile
        cfg_file = tmp_path / "meeting_stt.toml"
        cfg_file.write_text(
            '[providers.auto]\nkind = "openai-compat"\nbase_url = "http://localhost:9999/v1"\nmodel = "auto-model"\n',
            encoding="utf-8",
        )
        monkeypatch.chdir(tmp_path)
        p = parse_provider("profile:auto")
        assert isinstance(p, OpenAICompatProvider)
        assert p._model == "auto-model"

    def test_profile_api_key_env_passed_to_provider(self, monkeypatch):
        """api_key_env 傳入 provider，讓 provider 在 complete 時查找。"""
        from pipeline.config import ProviderProfile
        profiles = {"myp": ProviderProfile(kind="openai-compat", base_url="http://localhost:1234/v1", api_key_env="MY_KEY")}
        monkeypatch.setenv("MY_KEY", "sk-from-env")
        p = parse_provider("profile:myp", profiles=profiles)
        # 能建立不出錯，且 api_key_env 設定正確
        assert p._api_key_env == "MY_KEY"

    def test_purpose_still_works_with_profile(self):
        """purpose 參數不受 profile 路徑影響。"""
        from pipeline.config import ProviderProfile
        profiles = {"lmstudio": ProviderProfile(kind="openai-compat", base_url="http://localhost:1234/v1")}
        p = parse_provider("profile:lmstudio", purpose="correction", profiles=profiles)
        assert isinstance(p, OpenAICompatProvider)
