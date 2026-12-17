"""ASR 引擎轉接介面（spec §5.1）。

設計原則：
- 重型 import 延遲在 ``load()`` 內，非目標平台也能 import 套件，測試以替身引擎隔離。
- 每個引擎跑完全部 Segment 才釋放（``release()``），即使轉錄拋錯也必須呼叫。
- ``EngineResult.error`` 記錄失敗原因，非 None 表示此段轉錄失敗，不中斷其他引擎。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable

from pipeline.models import WordToken


def normalize_language_hint(language: str | None) -> str | None:
    """正規化語言提示字串：去除前後空白，空字串或 ``'auto'``（不分大小寫）回傳 ``None``。"""
    if not isinstance(language, str):
        return None
    cleaned = language.strip()
    if not cleaned or cleaned.lower() == "auto":
        return None
    return cleaned


@dataclass(frozen=True, slots=True)
class SegmentAudio:
    """一個 Segment 的音訊描述，傳給引擎用。

    Attributes:
        segment_id: 唯一編號，對應 ``raw_asr.json`` 中的 segment_id。
        start:      未補墊的起始時間（秒），與 raw_asr.json 一致。
        end:        未補墊的結束時間（秒），與 raw_asr.json 一致。
        speaker:    說話者標籤（如 ``SPEAKER_00``）。
        wav_path:   已補墊 150 ms 的 WAV 切片路徑（供引擎讀取）。
    """

    segment_id: int
    start: float
    end: float
    speaker: str
    wav_path: str


@dataclass(frozen=True, slots=True)
class EnginePrompt:
    """此引擎本次使用的提示詞。

    Attributes:
        text: 提示詞文字；``None`` 表示此引擎不注入提示詞（如 cohere 不支援）。
    """

    text: str | None
    terms: list[str] | None = None


@dataclass(frozen=True, slots=True)
class EngineResult:
    """一個引擎對一個 Segment 的轉錄結果。

    Attributes:
        segment_id: 對應的 Segment 編號。
        text:       轉錄文字；幻覺或全段失敗時為 ``None``。
        words:      單字級時間戳記清單；引擎不支援時為 ``None``。
        error:      失敗原因描述；成功時為 ``None``。
    """

    segment_id: int
    text: str | None
    words: list[WordToken] | None
    error: str | None


@runtime_checkable
class AsrEngine(Protocol):
    """ASR 引擎轉接介面（spec §5.1）。

    實作規範：
    - ``name``：引擎識別名稱，如 ``"cohere"``、``"breeze"``、``"qwen3"``、``"whisper"``。
    - ``supports_biasing``：是否支援詞彙偏置（initial_prompt / context）。
    - ``supports_word_timestamps``：是否能回傳單字級時間戳記。
    - ``load()``：載入模型；重型 import 延遲在此執行。
    - ``transcribe()``：對所有 Segment 轉錄，回傳長度與輸入相同的 ``EngineResult`` list。
    - ``release()``：釋放模型，即使 ``transcribe()`` 拋錯也必須被呼叫（由 ensemble 保證）。
    """

    name: str
    supports_biasing: bool
    supports_word_timestamps: bool

    def load(self) -> None:
        """載入模型；重型 import 延遲在此執行。"""
        ...

    def transcribe(
        self,
        segments: list[SegmentAudio],
        prompt: EnginePrompt | None,
        language: str | None,
    ) -> list[EngineResult]:
        """對所有 Segment 進行轉錄。

        Args:
            segments: 所有待轉錄的 Segment 音訊描述。
            prompt:   此引擎的提示詞；``None`` 或 ``prompt.text is None`` 時不注入。
            language: 語言代碼（``"zh"``、``"en"``、``"ja"``）或 ``None``。

        Returns:
            與 ``segments`` 等長的 ``EngineResult`` list，順序對應。
        """
        ...

    def release(self) -> None:
        """釋放模型並清除快取。"""
        ...
