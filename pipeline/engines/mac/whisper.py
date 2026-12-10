"""Whisper Large-v3-turbo Mac MLX 引擎（mlx-whisper 路徑，spec §5.2）。

模型：``mlx-community/whisper-large-v3-turbo``（bf16，與舊 ``pipeline/asr.py`` 相同模型）。
特性：
- 支援詞彙偏置（``supports_biasing = True``）：``initial_prompt``。
- 組字級單字時間戳記（CJK 多字一筆）。
- 輸出簡體中文，``ensemble._postprocess`` 會套用 OpenCC 繁體化。
- 重型 import（mlx_whisper）延遲在 ``load()`` 內；
  ``release()`` 重設 ModelHolder 並清除 MLX 快取。

M0 實測（docs/notes/2026-12-10-m0-mac-engine-findings.md §1.1）：
- 轉錄速度：0.33 s / 15 s 音訊（已快取）。
- 峰值 MLX 記憶體：1.9 GB（最節省）。
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from pipeline.engines.base import EnginePrompt, EngineResult, SegmentAudio

if TYPE_CHECKING:
    pass

#: 預設模型 ID（HuggingFace）
DEFAULT_MODEL_ID = "mlx-community/whisper-large-v3-turbo"

#: 預設繁中 initial_prompt
DEFAULT_INITIAL_PROMPT = "以下是繁體中文的專案會議記錄，包含專業術語與待辦事項討論。"


class WhisperMacEngine:
    """Whisper Large-v3-turbo Mac MLX ASR 引擎（mlx-whisper）。

    Args:
        model_id:       HuggingFace 模型 ID，預設為 mlx-community/whisper-large-v3-turbo。
        initial_prompt: 覆蓋預設 initial_prompt（None 時使用 DEFAULT_INITIAL_PROMPT）。
    """

    name: str = "whisper"
    supports_biasing: bool = True
    supports_word_timestamps: bool = True  # 組字級

    def __init__(
        self,
        model_id: str = DEFAULT_MODEL_ID,
        initial_prompt: str | None = None,
    ) -> None:
        self._model_id = model_id
        self._initial_prompt = initial_prompt

    def load(self) -> None:
        """載入 Whisper MLX 模型（延遲 import mlx_whisper）。"""
        import gc  # noqa: PLC0415

        gc.collect()
        try:
            import mlx.core as mx  # noqa: PLC0415
            mx.metal.clear_cache()
        except (ImportError, AttributeError):
            pass

        import mlx_whisper  # noqa: F401, PLC0415  # 預熱

    def transcribe(
        self,
        segments: list[SegmentAudio],
        prompt: EnginePrompt | None,
        language: str | None,
    ) -> list[EngineResult]:
        """對所有 Segment 進行轉錄，透過 ``initial_prompt`` 注入詞彙偏置。"""
        import mlx_whisper  # noqa: PLC0415

        from pipeline.models import WordToken  # noqa: PLC0415

        if prompt is not None and prompt.text is not None:
            initial_prompt: str | None = prompt.text
        elif self._initial_prompt is not None:
            initial_prompt = self._initial_prompt
        else:
            initial_prompt = DEFAULT_INITIAL_PROMPT

        lang = language if language and language != "auto" else "zh"
        call_kwargs: dict[str, Any] = {
            "path_or_hf_repo": self._model_id,
            "word_timestamps": True,
            "condition_on_previous_text": False,
            "hallucination_silence_threshold": 2.0,
        }
        if lang != "auto":
            call_kwargs["language"] = lang
        if initial_prompt:
            call_kwargs["initial_prompt"] = initial_prompt

        results: list[EngineResult] = []
        for seg in segments:
            try:
                result = mlx_whisper.transcribe(seg.wav_path, **call_kwargs)

                raw_text = "".join(
                    s.get("text", "") if isinstance(s, dict) else getattr(s, "text", "")
                    for s in result.get("segments", [])
                ).strip()
                text: str | None = raw_text or None

                word_tokens: list[WordToken] | None = None
                raw_words: list[Any] = []
                for s in result.get("segments", []):
                    ws = s.get("words", []) if isinstance(s, dict) else getattr(s, "words", [])
                    raw_words.extend(ws or [])

                if raw_words:
                    wt_list: list[WordToken] = []
                    for w in raw_words:
                        word_str = w.get("word", "") if isinstance(w, dict) else getattr(w, "word", "")
                        start = float(w.get("start", 0.0) if isinstance(w, dict) else getattr(w, "start", 0.0))
                        end = float(w.get("end", start) if isinstance(w, dict) else getattr(w, "end", start))
                        if word_str.strip():
                            wt_list.append(WordToken(word=word_str, start=start, end=end))
                    word_tokens = wt_list or None

                results.append(EngineResult(segment_id=seg.segment_id, text=text, words=word_tokens, error=None))
            except Exception as exc:  # noqa: BLE001
                results.append(EngineResult(segment_id=seg.segment_id, text=None, words=None, error=str(exc)))

        return results

    def release(self) -> None:
        """釋放 MLX 記憶體（gc + ModelHolder 重設 + mx.metal.clear_cache）。"""
        import gc  # noqa: PLC0415

        gc.collect()
        try:
            from mlx_whisper.transcribe import ModelHolder  # noqa: PLC0415
            ModelHolder.model = None
            ModelHolder.model_path = None
        except (ImportError, AttributeError):
            pass
        try:
            import mlx.core as mx  # noqa: PLC0415
            mx.metal.clear_cache()
        except (ImportError, AttributeError):
            pass
