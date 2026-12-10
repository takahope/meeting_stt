"""meeting_stt.toml 設定檔讀取（stdlib tomllib，Python 3.11+）。

搜尋順序：
  1. ``--config`` 明確指定的路徑
  2. ``./meeting_stt.toml``（工作目錄）
  3. ``~/.config/meeting-stt/config.toml``

CLI 旗標的優先度高於設定檔，由呼叫端（meeting_pipeline.py）負責合併。
"""
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

_CONFIG_SEARCH_PATHS: list[Path] = [
    Path("meeting_stt.toml"),
    Path.home() / ".config" / "meeting-stt" / "config.toml",
]


@dataclass
class Config:
    """本 ticket 範圍內使用的設定值。未設定的欄位為 None。"""

    user: str | None = None
    privacy: Literal["local-only", "allow-cloud"] | None = None
    llm: str | None = None
    correction_llm: str | None = None
    summary_llm: str | None = None
    agy_model: str | None = None
    glossary_url: str | None = None
    jobs_db: str | None = None
    domain: str | None = None


def load_config(config_path: Path | None = None) -> Config:
    """載入 TOML 設定檔，回傳 Config。

    - 若 ``config_path`` 為 None，依序嘗試 ``_CONFIG_SEARCH_PATHS``。
    - 找不到檔案 → 回傳空 Config（所有欄位為 None）。
    - 未知鍵忽略（其他 ticket 的鍵不影響本模組）。

    Raises
    ------
    ValueError
        檔案存在但解析失敗，或已知欄位值無效（如非法 privacy 值）。
    """
    paths: list[Path | None] = (
        [config_path] if config_path is not None else list(_CONFIG_SEARCH_PATHS)
    )

    for path in paths:
        if path is None:
            continue
        try:
            with open(path, "rb") as f:
                data = tomllib.load(f)
        except FileNotFoundError:
            continue
        except Exception as exc:
            raise ValueError(f"設定檔讀取失敗（{path}）：{exc}") from exc

        # 驗證已知欄位的值
        privacy_raw = data.get("privacy")
        if privacy_raw not in (None, "local-only", "allow-cloud"):
            raise ValueError(
                f"設定檔 privacy 值無效：{privacy_raw!r}；"
                f"應為 'local-only' 或 'allow-cloud'"
            )

        return Config(
            user=data.get("user"),
            privacy=privacy_raw,
            llm=data.get("llm"),
            correction_llm=data.get("correction_llm"),
            summary_llm=data.get("summary_llm"),
            agy_model=data.get("agy_model"),
            glossary_url=data.get("glossary_url"),
            jobs_db=data.get("jobs_db"),
            domain=data.get("domain"),
        )

    return Config()
