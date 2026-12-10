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
