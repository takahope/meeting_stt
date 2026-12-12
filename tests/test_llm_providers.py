"""各 LLM Provider 的單元測試（以替身子程序／HTTP 隔離，不呼叫真實服務）。"""
import json
import subprocess
from io import BytesIO
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from pipeline.llm.base import ProviderError
from pipeline.llm.providers.agy import AgyProvider
from pipeline.llm.providers.claude import ClaudeProvider
from pipeline.llm.providers.codex import CodexProvider
from pipeline.llm.providers.openai_compat import OpenAICompatProvider


# ── AgyProvider ──────────────────────────────────────────────────────────────

class TestAgyProvider:
    def test_locality_is_cloud(self):
        assert AgyProvider().locality == "cloud"

    def test_name_without_model(self):
        assert AgyProvider().name == "agy"

    def test_name_with_model(self):
        assert AgyProvider(model="Gemini 3.8").name == "agy:Gemini 3.8"

    def test_max_prompt_bytes(self):
        assert AgyProvider().max_prompt_bytes == 100_000

    def test_complete_calls_agy_with_timeout_and_no_mode_flag(self):
        with patch("pipeline.llm.providers.agy.subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=0, stdout="結果", stderr="")
            result = AgyProvider().complete(system="", user="提示詞內容")
        assert result == "結果"
        cmd = mock_run.call_args.args[0]
        assert cmd[:2] == ["agy", "-p"]
        assert "提示詞內容" in cmd[2]
        assert "--print-timeout" in cmd
        assert "--mode" not in cmd
        assert mock_run.call_args.kwargs.get("stdin") == subprocess.DEVNULL

    def test_complete_includes_model_when_set(self):
        with patch("pipeline.llm.providers.agy.subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=0, stdout="結果", stderr="")
            AgyProvider(model="Claude 3.7").complete(system="", user="提示詞")
        cmd = mock_run.call_args.args[0]
        assert cmd[-2:] == ["--model", "Claude 3.7"]

    def test_complete_merges_system_and_user(self):
        with patch("pipeline.llm.providers.agy.subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=0, stdout="結果", stderr="")
            AgyProvider().complete(system="系統指示", user="使用者訊息")
        prompt = mock_run.call_args.args[0][2]
        assert "系統指示" in prompt
        assert "使用者訊息" in prompt

    def test_complete_raises_on_nonzero_exit(self):
        with patch("pipeline.llm.providers.agy.subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=1, stdout="", stderr="未登入")
            with pytest.raises(ProviderError, match="結束碼"):
                AgyProvider().complete(system="", user="x")

    def test_complete_raises_on_empty_stdout(self):
        with patch("pipeline.llm.providers.agy.subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=0, stdout="  \n", stderr="")
            with pytest.raises(ProviderError, match="沒有輸出"):
                AgyProvider().complete(system="", user="x")

    def test_complete_raises_on_timeout(self):
        with patch("pipeline.llm.providers.agy.subprocess.run") as mock_run:
            mock_run.side_effect = subprocess.TimeoutExpired(cmd="agy", timeout=330)
            with pytest.raises(ProviderError, match="逾時"):
                AgyProvider().complete(system="", user="x")

    def test_complete_raises_on_file_not_found(self):
        with patch("pipeline.llm.providers.agy.subprocess.run") as mock_run:
            mock_run.side_effect = FileNotFoundError("agy")
            with pytest.raises(ProviderError, match="找不到"):
                AgyProvider().complete(system="", user="x")

    def test_complete_raises_on_oversized_prompt(self):
        with patch("pipeline.llm.providers.agy.subprocess.run") as mock_run:
            with pytest.raises(ProviderError, match="過長"):
                AgyProvider().complete(system="", user="字" * 35_000)  # 每字 3 bytes → >100_000
        mock_run.assert_not_called()


# ── ClaudeProvider ────────────────────────────────────────────────────────────

class TestClaudeProvider:
    def test_locality_is_cloud(self):
        assert ClaudeProvider().locality == "cloud"

    def test_complete_parses_result_field(self):
        response_json = json.dumps({"result": "摘要內容", "session_id": "abc"})
        with patch("pipeline.llm.providers.claude.subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=0, stdout=response_json, stderr="")
            result = ClaudeProvider().complete(system="", user="提示詞")
        assert result == "摘要內容"
        cmd = mock_run.call_args.args[0]
        assert cmd[:2] == ["claude", "-p"]
        assert "--output-format" in cmd
        assert "json" in cmd

    def test_complete_raises_on_nonzero_exit(self):
        with patch("pipeline.llm.providers.claude.subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=1, stdout="", stderr="err")
            with pytest.raises(ProviderError):
                ClaudeProvider().complete(system="", user="x")

    def test_complete_raises_on_missing_result_field(self):
        with patch("pipeline.llm.providers.claude.subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(
                returncode=0, stdout=json.dumps({"output": "x"}), stderr=""
            )
            with pytest.raises(ProviderError, match="格式異常"):
                ClaudeProvider().complete(system="", user="x")

    def test_complete_raises_on_file_not_found(self):
        with patch("pipeline.llm.providers.claude.subprocess.run") as mock_run:
            mock_run.side_effect = FileNotFoundError()
            with pytest.raises(ProviderError, match="找不到"):
                ClaudeProvider().complete(system="", user="x")


# ── CodexProvider ─────────────────────────────────────────────────────────────

class TestCodexProvider:
    def test_locality_is_cloud(self):
        assert CodexProvider().locality == "cloud"

    def test_complete_reads_stdout(self):
        with patch("pipeline.llm.providers.codex.subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=0, stdout="最終訊息", stderr="")
            result = CodexProvider().complete(system="", user="問題")
        assert result == "最終訊息"
        cmd = mock_run.call_args.args[0]
        assert cmd[0] == "codex"
        assert "exec" in cmd

    def test_complete_raises_on_nonzero_exit(self):
        with patch("pipeline.llm.providers.codex.subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=1, stdout="", stderr="")
            with pytest.raises(ProviderError):
                CodexProvider().complete(system="", user="x")

    def test_complete_raises_on_empty_stdout(self):
        with patch("pipeline.llm.providers.codex.subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=0, stdout="", stderr="")
            with pytest.raises(ProviderError, match="沒有輸出"):
                CodexProvider().complete(system="", user="x")

    def test_complete_raises_on_file_not_found(self):
        with patch("pipeline.llm.providers.codex.subprocess.run") as mock_run:
            mock_run.side_effect = FileNotFoundError()
            with pytest.raises(ProviderError, match="找不到"):
                CodexProvider().complete(system="", user="x")


# ── OpenAICompatProvider ──────────────────────────────────────────────────────

class TestOpenAICompatProvider:
    def _make_response(self, content: str):
        """模擬 urllib.request.urlopen 的回應物件。"""
        body = json.dumps(
            {"choices": [{"message": {"content": content}}]}
        ).encode("utf-8")
        mock_resp = MagicMock()
        mock_resp.__enter__ = lambda s: s
        mock_resp.__exit__ = MagicMock(return_value=False)
        mock_resp.read.return_value = body
        return mock_resp

    def test_localhost_is_local(self):
        p = OpenAICompatProvider("http://localhost:8080/v1")
        assert p.locality == "local"

    def test_127_0_0_1_is_local(self):
        p = OpenAICompatProvider("http://127.0.0.1:8080/v1")
        assert p.locality == "local"

    def test_external_url_is_cloud(self):
        p = OpenAICompatProvider("https://api.openai.com/v1")
        assert p.locality == "cloud"

    def test_locality_can_be_overridden(self):
        p = OpenAICompatProvider("http://localhost:8080/v1", locality_override="cloud")
        assert p.locality == "cloud"

    def test_complete_posts_to_chat_completions(self):
        with patch("pipeline.llm.providers.openai_compat.urllib.request.urlopen") as mock_open:
            mock_open.return_value = self._make_response("回答")
            result = OpenAICompatProvider("http://127.0.0.1:8080/v1").complete(
                system="系統指示", user="問題"
            )
        assert result == "回答"
        req = mock_open.call_args.args[0]
        assert req.full_url.endswith("/chat/completions")
        body = json.loads(req.data)
        assert any(m["content"] == "系統指示" for m in body["messages"])
        assert any(m["content"] == "問題" for m in body["messages"])

    def test_complete_includes_json_schema_in_response_format(self):
        schema = {"name": "my_schema", "schema": {"type": "object"}}
        with patch("pipeline.llm.providers.openai_compat.urllib.request.urlopen") as mock_open:
            mock_open.return_value = self._make_response("{}")
            OpenAICompatProvider("http://127.0.0.1:8080/v1").complete(
                system="", user="x", json_schema=schema
            )
        body = json.loads(mock_open.call_args.args[0].data)
        assert body["response_format"]["type"] == "json_schema"
        assert body["response_format"]["json_schema"] == schema

    def test_complete_includes_api_key_when_env_set(self, monkeypatch):
        monkeypatch.setenv("MEETING_LLM_API_KEY", "sk-test-key")
        with patch("pipeline.llm.providers.openai_compat.urllib.request.urlopen") as mock_open:
            mock_open.return_value = self._make_response("ok")
            OpenAICompatProvider("http://127.0.0.1:8080/v1").complete(system="", user="x")
        req = mock_open.call_args.args[0]
        assert req.get_header("Authorization") == "Bearer sk-test-key"

    def test_complete_raises_on_http_error(self):
        import urllib.error
        with patch("pipeline.llm.providers.openai_compat.urllib.request.urlopen") as mock_open:
            mock_open.side_effect = urllib.error.HTTPError(
                url="http://x", code=401, msg="Unauthorized", hdrs=None, fp=None
            )
            with pytest.raises(ProviderError, match="401"):
                OpenAICompatProvider("http://127.0.0.1:8080/v1").complete(system="", user="x")

    def test_complete_raises_on_connection_error(self):
        import urllib.error
        with patch("pipeline.llm.providers.openai_compat.urllib.request.urlopen") as mock_open:
            mock_open.side_effect = urllib.error.URLError("Connection refused")
            with pytest.raises(ProviderError, match="連線失敗"):
                OpenAICompatProvider("http://127.0.0.1:8080/v1").complete(system="", user="x")

    def test_api_key_param_used_when_no_env(self, monkeypatch):
        """api_key= 建構子參數在環境變數未設時使用。"""
        monkeypatch.delenv("MEETING_LLM_API_KEY", raising=False)
        with patch("pipeline.llm.providers.openai_compat.urllib.request.urlopen") as mock_open:
            mock_open.return_value = self._make_response("ok")
            OpenAICompatProvider("http://127.0.0.1:8080/v1", api_key="sk-direct").complete(system="", user="x")
        req = mock_open.call_args.args[0]
        assert req.get_header("Authorization") == "Bearer sk-direct"

    def test_api_key_env_param_takes_precedence_over_api_key(self, monkeypatch):
        """api_key_env 指定的環境變數優先於 api_key= 參數（secrets）。"""
        monkeypatch.setenv("MY_CUSTOM_KEY", "sk-from-custom-env")
        with patch("pipeline.llm.providers.openai_compat.urllib.request.urlopen") as mock_open:
            mock_open.return_value = self._make_response("ok")
            OpenAICompatProvider(
                "http://127.0.0.1:8080/v1",
                api_key="sk-from-secrets",
                api_key_env="MY_CUSTOM_KEY",
            ).complete(system="", user="x")
        req = mock_open.call_args.args[0]
        assert req.get_header("Authorization") == "Bearer sk-from-custom-env"

    def test_api_key_param_used_when_api_key_env_not_set(self, monkeypatch):
        """api_key_env 環境變數未設時降級使用 api_key= 參數（secrets）。"""
        monkeypatch.delenv("MISSING_ENV_KEY", raising=False)
        monkeypatch.delenv("MEETING_LLM_API_KEY", raising=False)
        with patch("pipeline.llm.providers.openai_compat.urllib.request.urlopen") as mock_open:
            mock_open.return_value = self._make_response("ok")
            OpenAICompatProvider(
                "http://127.0.0.1:8080/v1",
                api_key="sk-from-secrets",
                api_key_env="MISSING_ENV_KEY",
            ).complete(system="", user="x")
        req = mock_open.call_args.args[0]
        assert req.get_header("Authorization") == "Bearer sk-from-secrets"

    def test_meeting_llm_api_key_still_works_as_fallback(self, monkeypatch):
        """MEETING_LLM_API_KEY 在沒有 api_key= 也沒有 api_key_env 時仍有效（向後相容）。"""
        monkeypatch.setenv("MEETING_LLM_API_KEY", "sk-fallback")
        with patch("pipeline.llm.providers.openai_compat.urllib.request.urlopen") as mock_open:
            mock_open.return_value = self._make_response("ok")
            OpenAICompatProvider("http://127.0.0.1:8080/v1").complete(system="", user="x")
        req = mock_open.call_args.args[0]
        assert req.get_header("Authorization") == "Bearer sk-fallback"

    def test_api_key_precedence_full_chain(self, monkeypatch):
        """完整優先序：api_key_env > api_key（secrets） > MEETING_LLM_API_KEY。"""
        monkeypatch.setenv("MEETING_LLM_API_KEY", "sk-lowest")
        monkeypatch.delenv("MY_KEY", raising=False)
        with patch("pipeline.llm.providers.openai_compat.urllib.request.urlopen") as mock_open:
            mock_open.return_value = self._make_response("ok")
            # api_key_env 未設時，secrets 優先於 MEETING_LLM_API_KEY
            OpenAICompatProvider(
                "http://127.0.0.1:8080/v1",
                api_key="sk-secrets",
                api_key_env="MY_KEY",
            ).complete(system="", user="x")
        req = mock_open.call_args.args[0]
        assert req.get_header("Authorization") == "Bearer sk-secrets"
