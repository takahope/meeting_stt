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


def _make_popen_mock(*, returncode: int = 0, stdout: str = "", stderr: str = "", communicate_side_effect=None):
    """建立模擬 subprocess.Popen 回傳值的假 Popen 物件。"""
    proc = MagicMock()
    proc.returncode = returncode
    proc.poll.return_value = returncode
    if communicate_side_effect is not None:
        proc.communicate.side_effect = communicate_side_effect
    else:
        proc.communicate.return_value = (stdout, stderr)
    return proc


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
        with patch("pipeline.llm.providers.agy.subprocess.Popen") as mock_popen:
            proc = _make_popen_mock(returncode=0, stdout="結果", stderr="")
            mock_popen.return_value = proc
            result = AgyProvider().complete(system="", user="提示詞內容")
        assert result == "結果"
        cmd = mock_popen.call_args.args[0]
        assert Path(cmd[0]).name == "agy"
        assert cmd[1] == "-p"
        assert "提示詞內容" in cmd[2]
        assert "--print-timeout" in cmd
        assert "--mode" not in cmd
        assert mock_popen.call_args.kwargs.get("stdin") == subprocess.DEVNULL
        assert proc.communicate.call_args.kwargs.get("timeout") == 330

    def test_complete_includes_model_when_set(self):
        with patch("pipeline.llm.providers.agy.subprocess.Popen") as mock_popen:
            mock_popen.return_value = _make_popen_mock(returncode=0, stdout="結果", stderr="")
            AgyProvider(model="Claude 3.7").complete(system="", user="提示詞")
        cmd = mock_popen.call_args.args[0]
        assert cmd[-2:] == ["--model", "Claude 3.7"]

    def test_complete_merges_system_and_user(self):
        with patch("pipeline.llm.providers.agy.subprocess.Popen") as mock_popen:
            mock_popen.return_value = _make_popen_mock(returncode=0, stdout="結果", stderr="")
            AgyProvider().complete(system="系統指示", user="使用者訊息")
        prompt = mock_popen.call_args.args[0][2]
        assert "系統指示" in prompt
        assert "使用者訊息" in prompt

    def test_complete_raises_on_nonzero_exit(self):
        with patch("pipeline.llm.providers.agy.subprocess.Popen") as mock_popen:
            mock_popen.return_value = _make_popen_mock(returncode=1, stdout="", stderr="未登入")
            with pytest.raises(ProviderError, match="結束碼"):
                AgyProvider().complete(system="", user="x")

    def test_complete_raises_on_empty_stdout(self):
        with patch("pipeline.llm.providers.agy.subprocess.Popen") as mock_popen:
            mock_popen.return_value = _make_popen_mock(returncode=0, stdout="  \n", stderr="")
            with pytest.raises(ProviderError, match="沒有輸出"):
                AgyProvider().complete(system="", user="x")

    def test_complete_raises_on_timeout(self):
        with patch("pipeline.llm.providers.agy.subprocess.Popen") as mock_popen:
            mock_popen.return_value = _make_popen_mock(
                communicate_side_effect=subprocess.TimeoutExpired(cmd="agy", timeout=330)
            )
            with pytest.raises(ProviderError, match="逾時"):
                AgyProvider().complete(system="", user="x")

    def test_complete_raises_on_file_not_found(self):
        with patch("pipeline.llm.providers.agy.subprocess.Popen") as mock_popen:
            mock_popen.side_effect = FileNotFoundError("agy")
            with pytest.raises(ProviderError, match="找不到"):
                AgyProvider().complete(system="", user="x")

    def test_complete_raises_on_oversized_prompt(self):
        with patch("pipeline.llm.providers.agy.subprocess.Popen") as mock_popen:
            with pytest.raises(ProviderError, match="過長"):
                AgyProvider().complete(system="", user="字" * 35_000)  # 每字 3 bytes → >100_000
        mock_popen.assert_not_called()


# ── ClaudeProvider ────────────────────────────────────────────────────────────

class TestClaudeProvider:
    def test_locality_is_cloud(self):
        assert ClaudeProvider().locality == "cloud"

    def test_complete_parses_result_field(self):
        response_json = json.dumps({"result": "摘要內容", "session_id": "abc"})
        with patch("pipeline.llm.providers.claude.subprocess.Popen") as mock_popen:
            mock_popen.return_value = _make_popen_mock(returncode=0, stdout=response_json, stderr="")
            result = ClaudeProvider().complete(system="", user="提示詞")
        assert result == "摘要內容"
        cmd = mock_popen.call_args.args[0]
        assert Path(cmd[0]).name == "claude"
        assert cmd[1] == "-p"
        assert "--output-format" in cmd
        assert "json" in cmd

    def test_complete_raises_on_nonzero_exit(self):
        with patch("pipeline.llm.providers.claude.subprocess.Popen") as mock_popen:
            mock_popen.return_value = _make_popen_mock(returncode=1, stdout="", stderr="err")
            with pytest.raises(ProviderError):
                ClaudeProvider().complete(system="", user="x")

    def test_complete_raises_on_missing_result_field(self):
        with patch("pipeline.llm.providers.claude.subprocess.Popen") as mock_popen:
            mock_popen.return_value = _make_popen_mock(
                returncode=0, stdout=json.dumps({"output": "x"}), stderr=""
            )
            with pytest.raises(ProviderError, match="格式異常"):
                ClaudeProvider().complete(system="", user="x")

    def test_complete_raises_on_file_not_found(self):
        with patch("pipeline.llm.providers.claude.subprocess.Popen") as mock_popen:
            mock_popen.side_effect = FileNotFoundError()
            with pytest.raises(ProviderError, match="找不到"):
                ClaudeProvider().complete(system="", user="x")


# ── CodexProvider ─────────────────────────────────────────────────────────────

class TestCodexProvider:
    def test_locality_is_cloud(self):
        assert CodexProvider().locality == "cloud"

    def test_complete_reads_stdout(self):
        with patch("pipeline.llm.providers.codex.subprocess.Popen") as mock_popen:
            mock_popen.return_value = _make_popen_mock(returncode=0, stdout="最終訊息", stderr="")
            result = CodexProvider().complete(system="", user="問題")
        assert result == "最終訊息"
        cmd = mock_popen.call_args.args[0]
        assert Path(cmd[0]).name == "codex"
        assert "exec" in cmd

    def test_complete_raises_on_nonzero_exit(self):
        with patch("pipeline.llm.providers.codex.subprocess.Popen") as mock_popen:
            mock_popen.return_value = _make_popen_mock(returncode=1, stdout="", stderr="")
            with pytest.raises(ProviderError):
                CodexProvider().complete(system="", user="x")

    def test_complete_raises_on_empty_stdout(self):
        with patch("pipeline.llm.providers.codex.subprocess.Popen") as mock_popen:
            mock_popen.return_value = _make_popen_mock(returncode=0, stdout="", stderr="")
            with pytest.raises(ProviderError, match="沒有輸出"):
                CodexProvider().complete(system="", user="x")

    def test_complete_raises_on_file_not_found(self):
        with patch("pipeline.llm.providers.codex.subprocess.Popen") as mock_popen:
            mock_popen.side_effect = FileNotFoundError()
            with pytest.raises(ProviderError, match="找不到"):
                CodexProvider().complete(system="", user="x")

    @pytest.mark.parametrize(
        ("provider_cls", "popen_target"),
        [
            (AgyProvider, "pipeline.llm.providers.agy.subprocess.Popen"),
            (ClaudeProvider, "pipeline.llm.providers.claude.subprocess.Popen"),
            (CodexProvider, "pipeline.llm.providers.codex.subprocess.Popen"),
        ],
    )
    def test_cli_providers_cancel_terminates_proc_and_raises(self, provider_cls, popen_target):
        from pipeline.cancellation import CancelledError, CancelToken

        token = CancelToken()
        proc = MagicMock()
        proc.poll.return_value = None
        proc.returncode = -15

        def _communicate(timeout=None):
            token.cancel()
            return "", ""

        proc.communicate.side_effect = _communicate
        with patch(popen_target, return_value=proc):
            with pytest.raises(CancelledError):
                provider_cls().complete(system="", user="x", cancel_token=token)
        proc.terminate.assert_called_once()


# ── OpenAICompatProvider ──────────────────────────────────────────────────────

class TestOpenAICompatProvider:
    def _make_transport(self, content: str = "ok", *, status: int = 200, exc: Exception | None = None):
        """建立可記錄請求的假 HTTP transport，回傳 (transport, captured_list)。"""
        captured: list[dict] = []

        def transport(*, url, headers, body, timeout, cancel_token):
            captured.append({"url": url, "headers": dict(headers), "body": json.loads(body.decode("utf-8"))})
            if exc is not None:
                raise exc
            resp_bytes = json.dumps({"choices": [{"message": {"content": content}}]}).encode("utf-8")
            return status, {"Content-Type": "application/json"}, resp_bytes

        return transport, captured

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
        transport, captured = self._make_transport("回答")
        result = OpenAICompatProvider("http://127.0.0.1:8080/v1", transport=transport).complete(
            system="系統指示", user="問題"
        )
        assert result == "回答"
        assert captured[0]["url"].endswith("/chat/completions")
        body = captured[0]["body"]
        assert any(m["content"] == "系統指示" for m in body["messages"])
        assert any(m["content"] == "問題" for m in body["messages"])

    def test_complete_includes_json_schema_in_response_format(self):
        schema = {"name": "my_schema", "schema": {"type": "object"}}
        transport, captured = self._make_transport("{}")
        OpenAICompatProvider("http://127.0.0.1:8080/v1", transport=transport).complete(
            system="", user="x", json_schema=schema
        )
        body = captured[0]["body"]
        assert body["response_format"]["type"] == "json_schema"
        assert body["response_format"]["json_schema"] == schema

    def test_complete_includes_api_key_when_env_set(self, monkeypatch):
        monkeypatch.setenv("MEETING_LLM_API_KEY", "sk-test-key")
        transport, captured = self._make_transport("ok")
        OpenAICompatProvider("http://127.0.0.1:8080/v1", transport=transport).complete(system="", user="x")
        assert captured[0]["headers"].get("Authorization") == "Bearer sk-test-key"

    def test_complete_raises_on_http_error(self):
        transport, _ = self._make_transport(status=401)
        with pytest.raises(ProviderError, match="401"):
            OpenAICompatProvider("http://127.0.0.1:8080/v1", transport=transport).complete(system="", user="x")

    def test_complete_raises_on_connection_error(self):
        transport, _ = self._make_transport(exc=OSError("Connection refused"))
        with pytest.raises(ProviderError, match="連線失敗"):
            OpenAICompatProvider("http://127.0.0.1:8080/v1", transport=transport).complete(system="", user="x")

    def test_api_key_param_used_when_no_env(self, monkeypatch):
        """api_key= 建構子參數在環境變數未設時使用。"""
        monkeypatch.delenv("MEETING_LLM_API_KEY", raising=False)
        transport, captured = self._make_transport("ok")
        OpenAICompatProvider("http://127.0.0.1:8080/v1", api_key="sk-direct", transport=transport).complete(
            system="", user="x"
        )
        assert captured[0]["headers"].get("Authorization") == "Bearer sk-direct"

    def test_api_key_env_param_takes_precedence_over_api_key(self, monkeypatch):
        """api_key_env 指定的環境變數優先於 api_key= 參數（secrets）。"""
        monkeypatch.setenv("MY_CUSTOM_KEY", "sk-from-custom-env")
        transport, captured = self._make_transport("ok")
        OpenAICompatProvider(
            "http://127.0.0.1:8080/v1",
            api_key="sk-from-secrets",
            api_key_env="MY_CUSTOM_KEY",
            transport=transport,
        ).complete(system="", user="x")
        assert captured[0]["headers"].get("Authorization") == "Bearer sk-from-custom-env"

    def test_api_key_param_used_when_api_key_env_not_set(self, monkeypatch):
        """api_key_env 環境變數未設時降級使用 api_key= 參數（secrets）。"""
        monkeypatch.delenv("MISSING_ENV_KEY", raising=False)
        monkeypatch.delenv("MEETING_LLM_API_KEY", raising=False)
        transport, captured = self._make_transport("ok")
        OpenAICompatProvider(
            "http://127.0.0.1:8080/v1",
            api_key="sk-from-secrets",
            api_key_env="MISSING_ENV_KEY",
            transport=transport,
        ).complete(system="", user="x")
        assert captured[0]["headers"].get("Authorization") == "Bearer sk-from-secrets"

    def test_meeting_llm_api_key_still_works_as_fallback(self, monkeypatch):
        """MEETING_LLM_API_KEY 在沒有 api_key= 也沒有 api_key_env 時仍有效（向後相容）。"""
        monkeypatch.setenv("MEETING_LLM_API_KEY", "sk-fallback")
        transport, captured = self._make_transport("ok")
        OpenAICompatProvider("http://127.0.0.1:8080/v1", transport=transport).complete(system="", user="x")
        assert captured[0]["headers"].get("Authorization") == "Bearer sk-fallback"

    def test_api_key_precedence_full_chain(self, monkeypatch):
        """完整優先序：api_key_env > api_key（secrets） > MEETING_LLM_API_KEY。"""
        monkeypatch.setenv("MEETING_LLM_API_KEY", "sk-lowest")
        monkeypatch.delenv("MY_KEY", raising=False)
        transport, captured = self._make_transport("ok")
        # api_key_env 未設時，secrets 優先於 MEETING_LLM_API_KEY
        OpenAICompatProvider(
            "http://127.0.0.1:8080/v1",
            api_key="sk-secrets",
            api_key_env="MY_KEY",
            transport=transport,
        ).complete(system="", user="x")
        assert captured[0]["headers"].get("Authorization") == "Bearer sk-secrets"


class TestOpenAICompatReasoningEffortConfigAndRegistry:
    """openai-compat reasoning_effort 設定解析、驗證與 parse_provider 注入測試。"""

    @pytest.mark.parametrize("effort", ["none", "minimal", "low", "medium", "high"])
    def test_validate_and_load_valid_reasoning_efforts(self, tmp_path: Path, effort: str) -> None:
        from pipeline.config import load_config, validate_reasoning_effort

        assert validate_reasoning_effort(f"  {effort.upper()}  ", field_name="correction_reasoning_effort") == effort
        assert validate_reasoning_effort(None, field_name="correction_reasoning_effort") is None
        assert validate_reasoning_effort("   ", field_name="correction_reasoning_effort") is None

        cfg_path = tmp_path / "config.toml"
        cfg_path.write_text(
            f"""\
[providers.nchc]
kind = "openai-compat"
base_url = "https://api.example.com/v1"
model = "kimi"
correction_reasoning_effort = "{effort}"
summary_reasoning_effort = "high"
""",
            encoding="utf-8",
        )
        cfg = load_config(config_path=cfg_path)
        prof = cfg.providers["nchc"]
        assert prof.correction_reasoning_effort == effort
        assert prof.summary_reasoning_effort == "high"

    def test_omitted_reasoning_effort_defaults_to_none(self, tmp_path: Path) -> None:
        from pipeline.config import load_config

        cfg_path = tmp_path / "config.toml"
        cfg_path.write_text(
            """\
[providers.plain]
kind = "openai-compat"
base_url = "https://api.example.com/v1"
""",
            encoding="utf-8",
        )
        cfg = load_config(config_path=cfg_path)
        assert cfg.providers["plain"].correction_reasoning_effort is None
        assert cfg.providers["plain"].summary_reasoning_effort is None

    @pytest.mark.parametrize("bad_value", ["turbo", True, 123])
    def test_invalid_reasoning_effort_raises_value_error(self, tmp_path: Path, bad_value: object) -> None:
        from pipeline.config import load_config, validate_reasoning_effort

        with pytest.raises(ValueError, match="reasoning_effort"):
            validate_reasoning_effort(bad_value, field_name="correction_reasoning_effort")

        cfg_path = tmp_path / "config.toml"
        toml_val = json.dumps(bad_value)
        cfg_path.write_text(
            f"""\
[providers.bad]
kind = "openai-compat"
base_url = "https://api.example.com/v1"
correction_reasoning_effort = {toml_val}
""",
            encoding="utf-8",
        )
        with pytest.raises(ValueError, match="correction_reasoning_effort"):
            load_config(config_path=cfg_path)

    def test_parse_provider_injects_reasoning_effort_by_purpose(self) -> None:
        from pipeline.config import ProviderProfile
        from pipeline.llm.registry import parse_provider

        profiles = {
            "nchc": ProviderProfile(
                kind="openai-compat",
                base_url="https://api.example.com/v1",
                model="Kimi-K3.1-Pro",
                locality="cloud",
                correction_reasoning_effort="none",
                summary_reasoning_effort=None,
            )
        }
        captured: list[dict] = []

        def fake_transport(*, url, headers, body, timeout, cancel_token=None):
            captured.append(json.loads(body.decode("utf-8")))
            return 200, {}, json.dumps({"choices": [{"message": {"content": "ok"}}]}).encode("utf-8")

        with patch("pipeline.llm.secrets.read_api_key", return_value=None):
            corr_prov = parse_provider("profile:nchc", purpose="correction", profiles=profiles)
            sum_prov = parse_provider("profile:nchc", purpose="summary", profiles=profiles)

        corr_prov._transport = fake_transport
        sum_prov._transport = fake_transport

        corr_prov.complete(system="s", user="u")
        sum_prov.complete(system="s", user="u")

        assert captured[0]["reasoning_effort"] == "none"
        assert "reasoning_effort" not in captured[1]
