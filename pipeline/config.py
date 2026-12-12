"""meeting_stt.toml 設定檔讀取（stdlib tomllib，Python 3.11+）。

搜尋順序：
  1. ``--config`` 明確指定的路徑
  2. ``./meeting_stt.toml``（工作目錄）
  3. ``~/.config/meeting-stt/config.toml``

CLI 旗標的優先度高於設定檔，由呼叫端（meeting_pipeline.py）負責合併。
"""
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

_CONFIG_SEARCH_PATHS: list[Path] = [
    Path("meeting_stt.toml"),
    Path.home() / ".config" / "meeting-stt" / "config.toml",
]

# Provider 名稱合法格式：小寫英數字、連字號與底線，長度 1–32
_PROVIDER_NAME_RE = re.compile(r'^[a-z0-9_-]{1,32}$')


@dataclass
class ProviderProfile:
    """具名 LLM Provider 設定檔（`[providers.<name>]` 區段）。"""

    kind: str
    """Provider 類型；目前只支援 ``"openai-compat"``。"""

    base_url: str
    """OpenAI 相容端點的 base URL（例如 ``http://localhost:1234/v1``）。"""

    model: str = "default"
    """模型名稱（預設 ``"default"``，伺服器自行決定）。"""

    api_key_env: str | None = None
    """存放 API 金鑰的環境變數名稱（選填；優先於 secrets 檔）。"""

    locality: Literal["local", "cloud"] | None = None
    """位置覆寫（``None`` 表示依 base_url 主機自動判定）。"""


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
    providers: dict[str, ProviderProfile] = field(default_factory=dict)


def _parse_providers(data: dict, path: Path) -> dict[str, ProviderProfile]:
    """把 TOML data 中的 ``providers`` 區段解析為 ``{name: ProviderProfile}``。

    Raises
    ------
    ValueError
        名稱不合法、缺少必填欄位或欄位值無效。
    """
    providers_raw = data.get("providers")
    if not providers_raw:
        return {}

    result: dict[str, ProviderProfile] = {}
    for name, prof_data in providers_raw.items():
        if not _PROVIDER_NAME_RE.match(name):
            raise ValueError(
                f"設定檔 providers 名稱不合法：{name!r}（{path}）；"
                f"僅允許 [a-z0-9_-]，長度 1–32"
            )

        kind = prof_data.get("kind")
        if kind != "openai-compat":
            raise ValueError(
                f"設定檔 providers.{name}.kind 不支援：{kind!r}（{path}）；"
                f"目前只支援 'openai-compat'"
            )

        base_url = prof_data.get("base_url")
        if not base_url:
            raise ValueError(
                f"設定檔 providers.{name}.base_url 為必填（{path}）"
            )

        locality_raw = prof_data.get("locality")
        if locality_raw not in (None, "local", "cloud"):
            raise ValueError(
                f"設定檔 providers.{name}.locality 無效：{locality_raw!r}（{path}）；"
                f"應為 'local' 或 'cloud'"
            )

        result[name] = ProviderProfile(
            kind=kind,
            base_url=base_url,
            model=prof_data.get("model", "default"),
            api_key_env=prof_data.get("api_key_env"),
            locality=locality_raw,
        )

    return result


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

        providers = _parse_providers(data, path)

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
            providers=providers,
        )

    return Config()
