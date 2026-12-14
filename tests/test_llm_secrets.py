"""secrets.toml 讀寫、金鑰優先序與遮罩輔助函式的單元測試。"""
import os
import stat
from pathlib import Path

import pytest

from pipeline.llm.secrets import delete_api_key, mask_api_key, read_api_key, write_api_key


class TestReadWriteApiKey:
    def test_read_nonexistent_returns_none(self, tmp_path: Path):
        result = read_api_key("lmstudio", secrets_path=tmp_path / "secrets.toml")
        assert result is None

    def test_write_and_read_roundtrip(self, tmp_path: Path):
        p = tmp_path / "secrets.toml"
        write_api_key("lmstudio", "sk-abc123", secrets_path=p)
        assert read_api_key("lmstudio", secrets_path=p) == "sk-abc123"

    def test_write_multiple_providers(self, tmp_path: Path):
        p = tmp_path / "secrets.toml"
        write_api_key("lmstudio", "sk-aaa", secrets_path=p)
        write_api_key("openai", "sk-bbb", secrets_path=p)
        assert read_api_key("lmstudio", secrets_path=p) == "sk-aaa"
        assert read_api_key("openai", secrets_path=p) == "sk-bbb"

    def test_write_overwrite_existing(self, tmp_path: Path):
        p = tmp_path / "secrets.toml"
        write_api_key("myp", "old-key", secrets_path=p)
        write_api_key("myp", "new-key", secrets_path=p)
        assert read_api_key("myp", secrets_path=p) == "new-key"

    def test_write_creates_0600_permissions(self, tmp_path: Path):
        p = tmp_path / "secrets.toml"
        write_api_key("lmstudio", "sk-abc", secrets_path=p)
        mode = stat.S_IMODE(p.stat().st_mode)
        assert mode == 0o600

    def test_write_creates_parent_dirs(self, tmp_path: Path):
        p = tmp_path / "nested" / "dir" / "secrets.toml"
        write_api_key("lmstudio", "sk-abc", secrets_path=p)
        assert p.is_file()

    def test_read_missing_provider_returns_none(self, tmp_path: Path):
        p = tmp_path / "secrets.toml"
        write_api_key("lmstudio", "sk-abc", secrets_path=p)
        assert read_api_key("nonexistent", secrets_path=p) is None

    def test_secrets_path_from_env_var(self, tmp_path: Path, monkeypatch):
        p = tmp_path / "my_secrets.toml"
        monkeypatch.setenv("MEETING_SECRETS_PATH", str(p))
        write_api_key("test", "sk-env")
        assert read_api_key("test") == "sk-env"

    def test_explicit_path_overrides_env_var(self, tmp_path: Path, monkeypatch):
        """明確傳入的路徑比 MEETING_SECRETS_PATH 優先。"""
        env_path = tmp_path / "env_secrets.toml"
        explicit_path = tmp_path / "explicit_secrets.toml"
        monkeypatch.setenv("MEETING_SECRETS_PATH", str(env_path))
        write_api_key("test", "env-key", secrets_path=env_path)
        write_api_key("test", "explicit-key", secrets_path=explicit_path)
        assert read_api_key("test", secrets_path=explicit_path) == "explicit-key"

    def test_key_with_special_chars_round_trips(self, tmp_path: Path):
        """金鑰含特殊字元（引號、反斜線）能正確序列化與還原。"""
        p = tmp_path / "secrets.toml"
        key = 'sk-"test\\key'
        write_api_key("myp", key, secrets_path=p)
        assert read_api_key("myp", secrets_path=p) == key

    def test_default_secrets_path_resolves_home_dynamically_after_import(
        self, tmp_path: Path, monkeypatch
    ):
        """模組匯入後切換 HOME，讀寫刪預設 secrets.toml 應落於新 HOME 目錄。"""
        monkeypatch.delenv("MEETING_SECRETS_PATH", raising=False)
        home_a = tmp_path / "home_a"
        home_b = tmp_path / "home_b"
        home_a.mkdir()
        home_b.mkdir()

        monkeypatch.setenv("HOME", str(home_a))
        write_api_key("lmstudio", "sk-home-a-secret")
        secrets_a = home_a / ".config" / "meeting-stt" / "secrets.toml"
        assert secrets_a.is_file()
        assert read_api_key("lmstudio") == "sk-home-a-secret"

        monkeypatch.setenv("HOME", str(home_b))
        assert read_api_key("lmstudio") is None
        write_api_key("lmstudio", "sk-home-b-secret")
        secrets_b = home_b / ".config" / "meeting-stt" / "secrets.toml"
        assert secrets_b.is_file()
        assert read_api_key("lmstudio") == "sk-home-b-secret"
        assert delete_api_key("lmstudio") is True
        assert read_api_key("lmstudio") is None

        # home_a 的檔案不受 home_b 操作影響
        monkeypatch.setenv("HOME", str(home_a))
        assert read_api_key("lmstudio") == "sk-home-a-secret"


class TestMaskApiKey:
    def test_long_key_shows_prefix_ellipsis_suffix(self):
        result = mask_api_key("sk-1234567890abcdef")
        assert result.endswith("def")
        assert "…" in result
        assert not result.startswith("sk-1234567890abcdef")

    def test_short_key_fully_masked(self):
        result = mask_api_key("short")
        assert result == "***"

    def test_exactly_8_chars_fully_masked(self):
        result = mask_api_key("12345678")
        assert result == "***"

    def test_9_char_key_shows_last_3(self):
        result = mask_api_key("123456789")
        assert result.endswith("789")
        assert "…" in result

    def test_format_sk_style_key(self):
        """sk-abc...xyz 風格的金鑰遮罩後前綴可辨識。"""
        key = "sk-proj-aaabbbcccddd"
        result = mask_api_key(key)
        assert result.endswith("ddd")
        assert result.startswith("sk-pro")
