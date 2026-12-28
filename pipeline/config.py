"""meeting_stt.toml 設定檔讀取（stdlib tomllib，Python 3.11+）。

搜尋順序：
  1. ``--config`` 明確指定的路徑
  2. ``./meeting_stt.toml``（工作目錄）
  3. ``~/.config/meeting-stt/config.toml``

CLI 旗標的優先度高於設定檔，由呼叫端（meeting_pipeline.py）負責合併。
"""
import math
import re
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from pipeline.engines.base import normalize_language_hint

# 測試 monkeypatch 覆寫用；未覆寫（None）時由 load_config() 依當前 HOME 動態組裝搜尋清單
_CONFIG_SEARCH_PATHS: list[Path] | None = None


def default_user_config_path() -> Path:
    """回傳使用者預設設定檔路徑（於執行期動態依當前 HOME 解析）。"""
    return Path.home() / ".config" / "meeting-stt" / "config.toml"


def _default_config_search_paths() -> list[Path]:
    """回傳預設設定檔搜尋清單（工作目錄優先，其次使用者家目錄設定檔）。"""
    return [
        Path("meeting_stt.toml"),
        default_user_config_path(),
    ]

# Provider 名稱合法格式：小寫英數字、連字號與底線，長度 1–32
_PROVIDER_NAME_RE = re.compile(r'^[a-z0-9_-]{1,32}$')

#: 支援個別語言覆寫的 ASR 引擎名稱
KNOWN_ASR_ENGINES: tuple[str, ...] = ("cohere", "breeze", "qwen3")


def _clean_language_setting(value: str | None) -> str | None:
    """正規化設定層語言字串：保留有效代碼，各種大小寫的 ``'auto'`` 統一為 ``'auto'``，空白回傳 ``None``。"""
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    hint = normalize_language_hint(cleaned)
    return "auto" if hint is None else hint


def resolve_engine_language(
    engine_name: str,
    global_language: str | None,
    engine_languages: Mapping[str, str] | None,
) -> str | None:
    """解析單一引擎的實際有效語言：個別覆寫優先，否則退回全域語言。"""
    if engine_languages:
        cleaned_override = _clean_language_setting(engine_languages.get(engine_name))
        if cleaned_override is not None:
            return cleaned_override
    if isinstance(global_language, str):
        return _clean_language_setting(global_language)
    return global_language


def validate_engine_languages(
    raw: Any,
    *,
    allow_none_values: bool = False,
    prefix: str = "pipeline.engine_languages",
    suffix: str = "",
    asr_profiles: Mapping[str, "AsrProviderProfile"] | None = None,
) -> dict[str, str | None] | None:
    """驗證並正規化各 ASR 引擎個別語言覆寫表。"""
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError(f"{prefix} 須為表（dict）{suffix}")

    allowed = "、".join(KNOWN_ASR_ENGINES)
    configured = asr_profiles or {}
    parsed: dict[str, str | None] = {}
    for eng_name, lang_val in raw.items():
        is_configured_asr_profile = (
            eng_name.startswith("asr:")
            and eng_name[4:] in configured
        )
        if eng_name not in KNOWN_ASR_ENGINES and not is_configured_asr_profile:
            raise ValueError(
                f"{prefix} 包含不支援的引擎：{eng_name!r}；目前支援 {allowed} 與已設定的 asr:<name>{suffix}"
            )
        if lang_val is None:
            if not allow_none_values:
                raise ValueError(f"{prefix}.{eng_name} 須為非空字串{suffix}")
            parsed[eng_name] = None
            continue
        if not isinstance(lang_val, str):
            raise ValueError(f"{prefix}.{eng_name} 須為非空字串{suffix}")
        cleaned = _clean_language_setting(lang_val)
        if cleaned is None:
            if not allow_none_values:
                raise ValueError(f"{prefix}.{eng_name} 須為非空字串{suffix}")
            parsed[eng_name] = None
            continue
        if eng_name == "cohere" and cleaned == "auto":
            raise ValueError(
                f"{prefix}.cohere 不可設為 'auto'（Cohere 不支援自動偵測）{suffix}"
            )
        parsed[eng_name] = cleaned

    if not allow_none_values and not parsed:
        return None
    return parsed


@dataclass
class AsrProviderProfile:
    """具名 ASR 雲端／HTTP Provider 設定（``[asr_providers.<name>]``）。"""

    kind: Literal["gemini-transcribe", "openai-audio-compat"]
    name: str = ""
    model: str = ""
    auth_mode: Literal["ai-studio", "vertex-ai"] = "ai-studio"
    project: str | None = None
    location: str | None = None
    mode: Literal["verbatim", "smart"] = "verbatim"
    base_url: str = ""
    api_key_env: str | None = None
    locality: Literal["local", "cloud"] | None = None
    supports_word_timestamps: bool = True
    whole_audio: bool = True
    max_upload_mb: float = 24.0
    timeout_sec: float = 120.0
    api_key: str | None = field(default=None, repr=False, compare=False)

    @property
    def effective_locality(self) -> Literal["local", "cloud"]:
        if self.locality is not None:
            return self.locality
        if self.kind == "gemini-transcribe":
            return "cloud"
        from urllib.parse import urlparse  # noqa: PLC0415
        import ipaddress  # noqa: PLC0415
        host = urlparse(self.base_url).hostname or ""
        try:
            address = ipaddress.ip_address(host)
            is_local = address.is_loopback or address.is_private or address.is_link_local
        except ValueError:
            is_local = host.lower() in {"localhost", "localhost.localdomain"} or host.lower().endswith(".local")
        return "local" if is_local else "cloud"


@dataclass
class ProviderProfile:
    """具名 LLM Provider 設定檔（`[providers.<name>]` 區段）。"""

    kind: str
    """Provider 類型；支援 ``"openai-compat"`` 與 ``"llama-server"``。"""

    # openai-compat 欄位
    base_url: str = ""
    """OpenAI 相容端點的 base URL（``openai-compat`` 必填）。"""

    model: str = "default"
    """模型名稱（預設 ``"default"``，伺服器自行決定）。"""

    api_key_env: str | None = None
    """存放 API 金鑰的環境變數名稱（選填；優先於 secrets 檔）。"""

    locality: Literal["local", "cloud"] | None = None
    """位置覆寫（``None`` 表示依 base_url 主機自動判定；``llama-server`` 固定為 ``"local"``）。"""

    correction_reasoning_effort: str | None = None
    """融合校正的思考模式強度（``openai-compat`` 選填：``none``／``minimal``／``low``／``medium``／``high``；``None`` 表示不傳送）。"""

    supports_summary_json: bool = False
    supports_sampling: bool = False
    summary_reasoning_effort: str | None = None
    """會議總結的思考模式強度（``openai-compat`` 選填：``none``／``minimal``／``low``／``medium``／``high``；``None`` 表示不傳送）。"""

    # llama-server 欄位（ticket 40）
    model_path: str | None = None
    """GGUF 模型路徑（``llama-server`` 必填）。"""

    correction_thinking: bool = False
    """融合校正是否啟用思考模式（``llama-server`` 預設 off，與 ticket 26 一致）。"""

    summary_thinking: bool = True
    """會議總結是否啟用思考模式（``llama-server`` 預設 on，與 ticket 26 一致）。"""

    idle_timeout_min: int = 10
    """閒置逾時分鐘數，逾時後自動關閉 llama-server（預設 10 分鐘，必須 > 0）。"""

    extra_args: list[str] = field(default_factory=list)
    """傳給 llama-server 的額外命令列參數。"""

    temperature: float = 1.0
    """取樣溫度（``>= 0.0``，預設 1.0）。"""

    top_p: float = 0.95
    """Nucleus sampling 累積機率上限（``0.0 < top_p <= 1.0``，預設 0.95）。"""

    top_k: int = 20
    """Top-K 取樣候選數（``>= 0`` 整數，``0`` 代表停用，預設 20）。"""

    min_p: float = 0.0
    """Min-P 取樣閾值（``0.0 <= min_p <= 1.0``，``0.0`` 代表停用，預設 0.0）。"""

    max_tokens: int | None = None
    """單次回應最大輸出 token 數（``None`` 代表不限制；有值時須為 ``>= 1`` 整數）。"""

    context_size: int = 128000
    """上下文視窗大小（``>= 0`` 整數，``0`` 代表依模型預設；預設 128000）。"""


VALID_REASONING_EFFORTS: tuple[str, ...] = ("none", "minimal", "low", "medium", "high")


def validate_reasoning_effort(
    value: Any,
    *,
    field_name: str,
    prefix: str = "",
    suffix: str = "",
) -> str | None:
    """驗證並正規化 OpenAI 相容端點的 reasoning_effort 設定值。"""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, str):
        raise ValueError(
            f"{prefix}{field_name} 須為字串（允許值：{', '.join(VALID_REASONING_EFFORTS)}）{suffix}"
        )
    normalized = value.strip().lower()
    if not normalized:
        return None
    if normalized not in VALID_REASONING_EFFORTS:
        raise ValueError(
            f"{prefix}{field_name} 無效：{value!r}；允許值：{', '.join(VALID_REASONING_EFFORTS)}{suffix}"
        )
    return normalized


def validate_llama_server_params(
    *,
    temperature: Any = 1.0,
    top_p: Any = 0.95,
    top_k: Any = 20,
    min_p: Any = 0.0,
    max_tokens: Any = None,
    context_size: Any = 128000,
    prefix: str = "",
    suffix: str = "",
) -> tuple[float, float, int, float, int | None, int]:
    """驗證並正規化 llama-server 六項推論取樣與上下文參數。"""
    if isinstance(temperature, bool) or not isinstance(temperature, (int, float)) or not math.isfinite(temperature) or temperature < 0.0:
        raise ValueError(f"{prefix}temperature 須為大於等於 0 的數值{suffix}")
    if isinstance(top_p, bool) or not isinstance(top_p, (int, float)) or not math.isfinite(top_p) or not (0.0 < top_p <= 1.0):
        raise ValueError(f"{prefix}top_p 須為大於 0 且小於等於 1 的數值{suffix}")
    if isinstance(top_k, bool) or not isinstance(top_k, int) or top_k < 0:
        raise ValueError(f"{prefix}top_k 須為大於等於 0 的整數{suffix}")
    if isinstance(min_p, bool) or not isinstance(min_p, (int, float)) or not math.isfinite(min_p) or not (0.0 <= min_p <= 1.0):
        raise ValueError(f"{prefix}min_p 須為介於 0 與 1 之間的數值{suffix}")
    if max_tokens is not None and (isinstance(max_tokens, bool) or not isinstance(max_tokens, int) or max_tokens < 1):
        raise ValueError(f"{prefix}max_tokens 須為大於等於 1 的整數或省略{suffix}")
    if isinstance(context_size, bool) or not isinstance(context_size, int) or context_size < 0:
        raise ValueError(f"{prefix}context_size 須為大於等於 0 的整數{suffix}")
    return (
        float(temperature),
        float(top_p),
        int(top_k),
        float(min_p),
        int(max_tokens) if max_tokens is not None else None,
        int(context_size),
    )


@dataclass
class PipelineSettings:
    """``[pipeline]`` 段落流程設定（ticket 39）。每個欄位均選填，``None`` 表示未設定。"""

    engines: list[str] | None = None
    """ASR 引擎清單（例如 ``["cohere", "breeze", "qwen3"]``）。"""

    timing_engine: str | None = None
    """Timing Engine 名稱（例如 ``"cohere"``）。"""

    diarization: str | None = None
    """說話者辨識後端（例如 ``"nemotron3"``）。"""

    engine_concurrency: int | None = None
    """並行引擎數（預設 3）。"""

    language: str | None = None
    """語言代碼（例如 ``"zh"``）。"""

    domain: str | None = None
    """詞庫領域標籤（例如 ``"資安"``）。"""

    correction_llm: str | None = None
    """融合校正 LLM Provider 規格字串。"""

    summary_llm: str | None = None
    summary_options: dict | None = None
    """會議總結 LLM Provider 規格字串。"""

    no_summary: bool | None = None
    """``true`` 表示不產生會議總結。"""

    no_correction: bool | None = None
    """``true`` 表示跳過 LLM 融合校正。"""

    docx: bool | None = None
    """``true`` 表示同時輸出 .docx 格式。"""

    engine_languages: dict[str, str] | None = None
    """各 ASR 引擎個別語言覆寫（對應 ``[pipeline.engine_languages]``）。"""


@dataclass
class VoiceprintSettings:
    """``[voiceprint]`` 說話者聲紋資料庫與自動辨識設定。"""

    enabled: bool = True
    """是否啟用轉錄後自動聲紋辨識預填顯示名稱（預設開啟）。"""

    campplus_threshold: float = 0.65
    """CAM++ 餘弦相似度最低採信門檻 ``(0.0, 1.0]``。"""

    campplus_margin: float = 0.08
    """CAM++ Top-1 與 Top-2 最小分數差距 ``[0.0, 1.0]``。"""

    pyannote_threshold: float = 0.65
    """pyannote 原生向量餘弦相似度最低採信門檻 ``(0.0, 1.0]``。"""

    pyannote_margin: float = 0.08
    """pyannote 原生向量 Top-1 與 Top-2 最小分數差距 ``[0.0, 1.0]``。"""

    ja_verified: bool = False
    """日文聲紋跨語言比對驗證閘門（預設未通過驗證前保留未知）。"""


def validate_voiceprint_settings(
    *,
    enabled: Any = True,
    campplus_threshold: Any = 0.65,
    campplus_margin: Any = 0.08,
    pyannote_threshold: Any = 0.65,
    pyannote_margin: Any = 0.08,
    ja_verified: Any = False,
    prefix: str = "voiceprint.",
    suffix: str = "",
) -> VoiceprintSettings:
    """驗證並正規化 ``[voiceprint]`` 區段各項設定值。"""
    if not isinstance(enabled, bool):
        raise ValueError(f"{prefix}enabled 須為布林值{suffix}")
    if not isinstance(ja_verified, bool):
        raise ValueError(f"{prefix}ja_verified 須為布林值{suffix}")

    for field_name, val in (
        ("campplus_threshold", campplus_threshold),
        ("pyannote_threshold", pyannote_threshold),
    ):
        if (
            isinstance(val, bool)
            or not isinstance(val, (int, float))
            or not math.isfinite(val)
            or not (0.0 < float(val) <= 1.0)
        ):
            raise ValueError(
                f"{prefix}{field_name} 須為大於 0 且小於等於 1 的數值{suffix}"
            )

    for field_name, val in (
        ("campplus_margin", campplus_margin),
        ("pyannote_margin", pyannote_margin),
    ):
        if (
            isinstance(val, bool)
            or not isinstance(val, (int, float))
            or not math.isfinite(val)
            or not (0.0 <= float(val) <= 1.0)
        ):
            raise ValueError(
                f"{prefix}{field_name} 須為介於 0 與 1 之間的數值{suffix}"
            )

    return VoiceprintSettings(
        enabled=enabled,
        campplus_threshold=float(campplus_threshold),
        campplus_margin=float(campplus_margin),
        pyannote_threshold=float(pyannote_threshold),
        pyannote_margin=float(pyannote_margin),
        ja_verified=ja_verified,
    )


@dataclass
class Config:
    """本 ticket 範圍內使用的設定值。未設定的欄位為 None。"""

    user: str | None = None
    privacy: Literal["local-only", "allow-cloud"] | None = None
    llm: str | None = None
    correction_llm: str | None = None
    summary_llm: str | None = None
    summary_options: dict | None = None
    agy_model: str | None = None
    glossary_url: str | None = None
    jobs_db: str | None = None
    domain: str | None = None
    providers: dict[str, ProviderProfile] = field(default_factory=dict)
    asr_providers: dict[str, AsrProviderProfile] = field(default_factory=dict)
    pipeline: PipelineSettings = field(default_factory=PipelineSettings)
    voiceprint: VoiceprintSettings = field(default_factory=VoiceprintSettings)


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
        if kind not in ("openai-compat", "llama-server"):
            raise ValueError(
                f"設定檔 providers.{name}.kind 不支援：{kind!r}（{path}）；"
                f"目前支援 'openai-compat' 與 'llama-server'"
            )

        if kind == "openai-compat":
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

            correction_reasoning_effort = validate_reasoning_effort(
                prof_data.get("correction_reasoning_effort"),
                field_name="correction_reasoning_effort",
                prefix=f"設定檔 providers.{name}.",
                suffix=f"（{path}）",
            )
            summary_reasoning_effort = validate_reasoning_effort(
                prof_data.get("summary_reasoning_effort"),
                field_name="summary_reasoning_effort",
                prefix=f"設定檔 providers.{name}.",
                suffix=f"（{path}）",
            )

            result[name] = ProviderProfile(
                kind=kind,
                base_url=base_url,
                model=prof_data.get("model", "default"),
                api_key_env=prof_data.get("api_key_env"),
                locality=locality_raw,
                correction_reasoning_effort=correction_reasoning_effort,
                supports_summary_json=prof_data.get("supports_summary_json") is True,
                supports_sampling=prof_data.get("supports_sampling") is True,
                summary_reasoning_effort=summary_reasoning_effort,
            )

        else:  # llama-server
            model_path = prof_data.get("model_path")
            if not model_path:
                raise ValueError(
                    f"設定檔 providers.{name}.model_path 為必填（kind=llama-server）（{path}）"
                )

            idle_timeout = prof_data.get("idle_timeout_min", 10)
            if isinstance(idle_timeout, bool) or not isinstance(idle_timeout, int) or idle_timeout <= 0:
                raise ValueError(
                    f"設定檔 providers.{name}.idle_timeout_min 須為正整數（{path}）"
                )

            extra_args = prof_data.get("extra_args", [])
            if not isinstance(extra_args, list) or not all(isinstance(a, str) for a in extra_args):
                raise ValueError(
                    f"設定檔 providers.{name}.extra_args 須為字串陣列（{path}）"
                )

            temperature, top_p, top_k, min_p, max_tokens, context_size = validate_llama_server_params(
                temperature=prof_data.get("temperature", 1.0),
                top_p=prof_data.get("top_p", 0.95),
                top_k=prof_data.get("top_k", 20),
                min_p=prof_data.get("min_p", 0.0),
                max_tokens=prof_data.get("max_tokens", None),
                context_size=prof_data.get("context_size", 128000),
                prefix=f"設定檔 providers.{name}.",
                suffix=f"（{path}）",
            )

            result[name] = ProviderProfile(
                kind=kind,
                base_url="",
                model=prof_data.get("model", "default"),
                locality="local",  # llama-server 固定為本機
                model_path=model_path,
                correction_thinking=bool(prof_data.get("correction_thinking", False)),
                summary_thinking=bool(prof_data.get("summary_thinking", True)),
                idle_timeout_min=idle_timeout,
                extra_args=list(extra_args),
                temperature=temperature,
                top_p=top_p,
                top_k=top_k,
                min_p=min_p,
                max_tokens=max_tokens,
                context_size=context_size,
            )

    return result


def _parse_asr_providers(data: dict, path: Path) -> dict[str, AsrProviderProfile]:
    raw = data.get("asr_providers") or {}
    if not isinstance(raw, dict):
        raise ValueError(f"設定檔 [asr_providers] 段落格式不合法（{path}）")
    result: dict[str, AsrProviderProfile] = {}
    for name, values in raw.items():
        prefix = f"設定檔 asr_providers.{name}."
        suffix = f"（{path}）"
        if not _PROVIDER_NAME_RE.match(name) or not isinstance(values, dict):
            raise ValueError(f"設定檔 asr_providers 名稱或段落不合法：{name!r}{suffix}")
        kind = values.get("kind")
        if kind not in ("gemini-transcribe", "openai-audio-compat"):
            raise ValueError(f"{prefix}kind 不支援：{kind!r}{suffix}")
        model = values.get("model", "")
        if not isinstance(model, str) or not model.strip():
            raise ValueError(f"{prefix}model 為必填非空字串{suffix}")
        locality = values.get("locality")
        if locality not in (None, "local", "cloud"):
            raise ValueError(f"{prefix}locality 應為 'local' 或 'cloud'{suffix}")
        auth_mode = values.get("auth_mode", "ai-studio")
        if auth_mode not in ("ai-studio", "vertex-ai"):
            raise ValueError(f"{prefix}auth_mode 應為 'ai-studio' 或 'vertex-ai'{suffix}")
        mode = values.get("mode", "verbatim")
        if mode not in ("verbatim", "smart"):
            raise ValueError(f"{prefix}mode 應為 'verbatim' 或 'smart'{suffix}")
        project = values.get("project")
        location = values.get("location")
        if kind == "gemini-transcribe" and auth_mode == "vertex-ai" and (not project or not location):
            raise ValueError(f"{prefix}project 與 location 在 vertex-ai 模式為必填{suffix}")
        base_url = values.get("base_url", "")
        if kind == "openai-audio-compat" and (not isinstance(base_url, str) or not base_url):
            raise ValueError(f"{prefix}base_url 為必填{suffix}")
        supports_words = values.get("supports_word_timestamps", True)
        whole_audio = values.get("whole_audio", True)
        if not isinstance(supports_words, bool) or not isinstance(whole_audio, bool):
            raise ValueError(f"{prefix}supports_word_timestamps 與 whole_audio 須為布林值{suffix}")
        max_upload_mb = values.get("max_upload_mb", 24)
        timeout_sec = values.get("timeout_sec", 120)
        for key, number in (("max_upload_mb", max_upload_mb), ("timeout_sec", timeout_sec)):
            if isinstance(number, bool) or not isinstance(number, (int, float)) or not math.isfinite(number) or number <= 0:
                raise ValueError(f"{prefix}{key} 須為大於 0 的數值{suffix}")
        api_key_env = values.get("api_key_env")
        if api_key_env is not None and (not isinstance(api_key_env, str) or not api_key_env):
            raise ValueError(f"{prefix}api_key_env 須為非空字串{suffix}")
        result[name] = AsrProviderProfile(
            name=name,
            kind=kind,
            model=model,
            auth_mode=auth_mode,
            project=project,
            location=location,
            mode=mode,
            base_url=base_url,
            api_key_env=api_key_env,
            locality=locality,
            supports_word_timestamps=supports_words,
            whole_audio=whole_audio,
            max_upload_mb=float(max_upload_mb),
            timeout_sec=float(timeout_sec),
        )
    return result


def _parse_pipeline(data: dict, path: Path, asr_profiles: Mapping[str, AsrProviderProfile]) -> PipelineSettings:
    """把 TOML data 中的 ``[pipeline]`` 區段解析為 ``PipelineSettings``。

    Raises
    ------
    ValueError
        欄位值型別不合法。
    """
    pipeline_raw = data.get("pipeline")
    if not pipeline_raw:
        return PipelineSettings()

    if not isinstance(pipeline_raw, dict):
        raise ValueError(f"設定檔 [pipeline] 段落格式不合法（{path}）")

    # engines
    engines = pipeline_raw.get("engines")
    if engines is not None:
        if not isinstance(engines, list) or not all(isinstance(e, str) for e in engines):
            raise ValueError(f"設定檔 pipeline.engines 須為字串陣列（{path}）")
        for engine in engines:
            if engine not in (*KNOWN_ASR_ENGINES, "whisper") and not (
                engine.startswith("asr:") and engine[4:] in asr_profiles
            ):
                raise ValueError(f"設定檔 pipeline.engines 包含未設定的引擎：{engine!r}（{path}）")

    # timing_engine
    timing_engine = pipeline_raw.get("timing_engine")
    if timing_engine is not None and not isinstance(timing_engine, str):
        raise ValueError(f"設定檔 pipeline.timing_engine 須為字串（{path}）")

    # diarization
    diarization = pipeline_raw.get("diarization")
    if diarization is not None and not isinstance(diarization, str):
        raise ValueError(f"設定檔 pipeline.diarization 須為字串（{path}）")

    # engine_concurrency
    engine_concurrency = pipeline_raw.get("engine_concurrency")
    if engine_concurrency is not None:
        if not isinstance(engine_concurrency, int) or engine_concurrency <= 0:
            raise ValueError(f"設定檔 pipeline.engine_concurrency 須為正整數（{path}）")

    # language
    language = pipeline_raw.get("language")
    if language is not None and not isinstance(language, str):
        raise ValueError(f"設定檔 pipeline.language 須為字串（{path}）")

    # domain
    domain = pipeline_raw.get("domain")
    if domain is not None and not isinstance(domain, str):
        raise ValueError(f"設定檔 pipeline.domain 須為字串（{path}）")

    # correction_llm / summary_llm
    correction_llm = pipeline_raw.get("correction_llm")
    if correction_llm is not None and not isinstance(correction_llm, str):
        raise ValueError(f"設定檔 pipeline.correction_llm 須為字串（{path}）")

    summary_llm = pipeline_raw.get("summary_llm")
    if summary_llm is not None and not isinstance(summary_llm, str):
        raise ValueError(f"設定檔 pipeline.summary_llm 須為字串（{path}）")

    # boolean flags
    no_summary = pipeline_raw.get("no_summary")
    if no_summary is not None and not isinstance(no_summary, bool):
        raise ValueError(f"設定檔 pipeline.no_summary 須為布林值（{path}）")

    no_correction = pipeline_raw.get("no_correction")
    if no_correction is not None and not isinstance(no_correction, bool):
        raise ValueError(f"設定檔 pipeline.no_correction 須為布林值（{path}）")

    docx = pipeline_raw.get("docx")
    if docx is not None and not isinstance(docx, bool):
        raise ValueError(f"設定檔 pipeline.docx 須為布林值（{path}）")

    # engine_languages
    raw_el = validate_engine_languages(
        pipeline_raw.get("engine_languages"),
        allow_none_values=False,
        prefix="設定檔 pipeline.engine_languages",
        suffix=f"（{path}）",
        asr_profiles=asr_profiles,
    )
    engine_languages: dict[str, str] | None = (
        {k: v for k, v in raw_el.items() if v is not None} or None
        if raw_el
        else None
    )

    return PipelineSettings(
        engines=list(engines) if engines is not None else None,
        timing_engine=timing_engine,
        diarization=diarization,
        engine_concurrency=engine_concurrency,
        language=language,
        domain=domain,
        correction_llm=correction_llm,
        summary_llm=summary_llm,
        summary_options=pipeline_raw.get("summary_options"),
        no_summary=no_summary,
        no_correction=no_correction,
        docx=docx,
        engine_languages=engine_languages,
    )


def _parse_voiceprint(data: dict, path: Path) -> VoiceprintSettings:
    """把 TOML data 中的 ``[voiceprint]`` 區段解析為 ``VoiceprintSettings``。"""
    vp_raw = data.get("voiceprint")
    if vp_raw is None:
        return VoiceprintSettings()
    if not isinstance(vp_raw, dict):
        raise ValueError(f"設定檔 [voiceprint] 段落格式不合法（{path}）")

    return validate_voiceprint_settings(
        enabled=vp_raw.get("enabled", True),
        campplus_threshold=vp_raw.get("campplus_threshold", 0.65),
        campplus_margin=vp_raw.get("campplus_margin", 0.08),
        pyannote_threshold=vp_raw.get("pyannote_threshold", 0.65),
        pyannote_margin=vp_raw.get("pyannote_margin", 0.08),
        ja_verified=vp_raw.get("ja_verified", False),
        prefix="設定檔 voiceprint.",
        suffix=f"（{path}）",
    )


def _resolve_config_candidates(config_path: Path | None = None) -> list[Path | None]:
    """解析設定檔搜尋候選路徑清單。"""
    if config_path is not None:
        return [config_path]
    if _CONFIG_SEARCH_PATHS is not None:
        return list(_CONFIG_SEARCH_PATHS)
    return list(_default_config_search_paths())


def read_raw_config_toml(config_path: Path | None = None) -> dict[str, Any]:
    """讀取第一個存在的設定檔原始 TOML 字典（找不到任何檔案時回傳空字典）。

    Raises
    ------
    ValueError
        設定檔存在但 TOML 解析失敗。
    """
    for path in _resolve_config_candidates(config_path):
        if path is None:
            continue
        try:
            with open(path, "rb") as f:
                data = tomllib.load(f)
        except FileNotFoundError:
            continue
        except Exception as exc:
            raise ValueError(f"設定檔讀取失敗（{path}）：{exc}") from exc
        return data if isinstance(data, dict) else {}
    return {}


def load_config(config_path: Path | None = None) -> Config:
    """載入 TOML 設定檔，回傳 Config。

    - 若 ``config_path`` 為 None，依序嘗試 ``./meeting_stt.toml`` 與
      ``~/.config/meeting-stt/config.toml``（每次呼叫動態解析 ``HOME``）；
      若 ``_CONFIG_SEARCH_PATHS`` 被明確覆寫（例如測試 monkeypatch），則改用該清單。
    - 找不到檔案 → 回傳空 Config（所有欄位為 None）。
    - 未知鍵忽略（其他 ticket 的鍵不影響本模組）。

    Raises
    ------
    ValueError
        檔案存在但解析失敗，或已知欄位值無效（如非法 privacy 值）。
    """
    for path in _resolve_config_candidates(config_path):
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
        asr_providers = _parse_asr_providers(data, path)
        pipeline = _parse_pipeline(data, path, asr_providers)
        voiceprint = _parse_voiceprint(data, path)
        from pipeline.summary_method import validate_options
        validate_options(data.get("summary_options"))
        validate_options(getattr(pipeline, "summary_options", None))

        return Config(
            user=data.get("user"),
            privacy=privacy_raw,
            llm=data.get("llm"),
            correction_llm=data.get("correction_llm"),
            summary_llm=data.get("summary_llm"),
            summary_options=data.get("summary_options"),
            agy_model=data.get("agy_model"),
            glossary_url=data.get("glossary_url"),
            jobs_db=data.get("jobs_db"),
            domain=data.get("domain"),
            providers=providers,
            asr_providers=asr_providers,
            pipeline=pipeline,
            voiceprint=voiceprint,
        )

    return Config()
