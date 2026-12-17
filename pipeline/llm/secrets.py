"""LLM Provider API 金鑰的 secrets 檔讀寫。

secrets 檔路徑（優先序）：
  1. 呼叫端傳入的 ``secrets_path`` 參數
  2. 環境變數 ``MEETING_SECRETS_PATH``
  3. ``~/.config/meeting-stt/secrets.toml``（預設）

檔案格式（TOML）::

    [providers.lmstudio]
    api_key = "sk-abc123"

    [providers.openai]
    api_key = "sk-xyz789"

寫入時採原子操作（暫存檔 + ``os.replace``），並以 0600 權限建立，確保只有擁有者能讀取。
"""
from __future__ import annotations

import os
import tomllib
from pathlib import Path

def _get_secrets_path(secrets_path: Path | None = None) -> Path:
    """回傳 secrets 檔的有效路徑（預設依當前 HOME 動態解析）。"""
    if secrets_path is not None:
        return secrets_path
    env = os.environ.get("MEETING_SECRETS_PATH")
    if env:
        return Path(env)
    return Path.home() / ".config" / "meeting-stt" / "secrets.toml"


def read_api_key(name: str, *, secrets_path: Path | None = None) -> str | None:
    """讀取指定 Provider 的 API 金鑰。

    Parameters
    ----------
    name:
        Provider 名稱（與 ``[providers.<name>]`` 對應）。
    secrets_path:
        secrets 檔路徑（``None`` 時依優先序決定）。

    Returns
    -------
    str | None
        金鑰字串；找不到（檔案不存在或無對應 Provider）則回傳 ``None``。
    """
    path = _get_secrets_path(secrets_path)
    if not path.is_file():
        return None
    try:
        with open(path, "rb") as f:
            data = tomllib.load(f)
    except Exception:
        return None
    return data.get("providers", {}).get(name, {}).get("api_key")


def read_asr_api_key(name: str, *, secrets_path: Path | None = None) -> str | None:
    """讀取 ``[asr_providers.<name>]`` 的獨立 ASR API 金鑰。"""
    path = _get_secrets_path(secrets_path)
    if not path.is_file():
        return None
    try:
        with open(path, "rb") as f:
            data = tomllib.load(f)
    except Exception:
        return None
    return data.get("asr_providers", {}).get(name, {}).get("api_key")


def _write_api_key_in_section(name: str, key: str, section: str, *, secrets_path: Path | None = None) -> None:
    """寫入指定 Provider 的 API 金鑰（原子操作，0600 權限）。

    若 secrets 檔已存在，合併現有內容後寫回（不覆寫其他 Provider 的金鑰）。

    Parameters
    ----------
    name:
        Provider 名稱。
    key:
        API 金鑰字串。
    secrets_path:
        secrets 檔路徑（``None`` 時依優先序決定）。
    """
    path = _get_secrets_path(secrets_path)

    # 讀取現有內容（若存在）
    existing: dict = {}
    if path.is_file():
        try:
            with open(path, "rb") as f:
                existing = tomllib.load(f)
        except Exception:
            existing = {}

    # 更新指定 Provider 的金鑰
    if section not in existing:
        existing[section] = {}
    if name not in existing[section]:
        existing[section][name] = {}
    existing[section][name]["api_key"] = key

    # 序列化
    toml_str = _serialize_secrets(existing)

    # 建立父目錄
    path.parent.mkdir(parents=True, exist_ok=True)

    # 原子寫入（暫存檔 + os.replace），以限制性權限建立
    tmp_path = path.with_suffix(".toml.tmp")
    fd = os.open(str(tmp_path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(toml_str)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except Exception:
            pass
        raise
    os.replace(str(tmp_path), str(path))
    os.chmod(path, 0o600)


def write_api_key(name: str, key: str, *, secrets_path: Path | None = None) -> None:
    """寫入 LLM ``[providers.<name>]`` 金鑰。"""
    _write_api_key_in_section(name, key, "providers", secrets_path=secrets_path)


def write_asr_api_key(name: str, key: str, *, secrets_path: Path | None = None) -> None:
    """寫入 ASR ``[asr_providers.<name>]`` 金鑰，不影響 LLM 金鑰。"""
    _write_api_key_in_section(name, key, "asr_providers", secrets_path=secrets_path)


def _escape_toml_string(s: str) -> str:
    """對 TOML 基本字串（雙引號）中的特殊字元進行轉義。"""
    from pipeline.toml_writer import _escape_toml_string as _shared_escape  # noqa: PLC0415
    return _shared_escape(s)


def _serialize_secrets(data: dict) -> str:
    """把 ``{providers: {name: {api_key: "..."}}}`` 序列化為 TOML 字串。

    只處理 secrets 檔需要的簡單平坦結構，不依賴第三方 TOML 寫入庫。
    """
    from pipeline.toml_writer import serialize_toml  # noqa: PLC0415
    return serialize_toml(data)


def _delete_api_key_in_section(name: str, section: str, *, secrets_path: Path | None = None) -> bool:
    """刪除指定 Provider 的 API 金鑰。

    Parameters
    ----------
    name:
        Provider 名稱。
    secrets_path:
        secrets 檔路徑（``None`` 時依優先序決定）。

    Returns
    -------
    bool
        ``True`` 表示金鑰存在並已刪除；``False`` 表示金鑰本不存在。
    """
    path = _get_secrets_path(secrets_path)
    existing: dict = {}
    if path.is_file():
        try:
            with open(path, "rb") as f:
                existing = tomllib.load(f)
        except Exception:
            existing = {}

    providers = existing.get(section, {})
    if name not in providers or "api_key" not in providers.get(name, {}):
        return False

    del providers[name]["api_key"]
    if not providers[name]:
        del providers[name]
    if providers:
        existing[section] = providers
    elif section in existing:
        del existing[section]

    from pipeline.toml_writer import serialize_toml  # noqa: PLC0415
    toml_str = serialize_toml(existing)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(".toml.tmp")
    fd = os.open(str(tmp_path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(toml_str)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except Exception:
            pass
        raise
    os.replace(str(tmp_path), str(path))
    os.chmod(path, 0o600)
    return True


def delete_api_key(name: str, *, secrets_path: Path | None = None) -> bool:
    return _delete_api_key_in_section(name, "providers", secrets_path=secrets_path)


def delete_asr_api_key(name: str, *, secrets_path: Path | None = None) -> bool:
    return _delete_api_key_in_section(name, "asr_providers", secrets_path=secrets_path)


def mask_api_key(key: str) -> str:
    """遮罩 API 金鑰顯示（``sk-…abc`` 風格）。

    規則：
    - 長度 ≤ 8 → 完全遮罩（``"***"``）
    - 長度 > 8 → 保留前 6 字元、省略號 ``…``、最後 3 字元

    Parameters
    ----------
    key:
        原始 API 金鑰字串。

    Returns
    -------
    str
        遮罩後的顯示字串，不含任何中間部分。
    """
    if len(key) <= 8:
        return "***"
    prefix = key[:6]
    suffix = key[-3:]
    return f"{prefix}…{suffix}"
