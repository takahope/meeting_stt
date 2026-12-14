"""Breeze-ASR-25 Mac MLX 引擎（mlx-whisper 路徑，spec §5.2）。

模型：``Maxkuo/Breeze-ASR-25-mlx-q8``（Q8 量化，mlx-whisper 相容）。

注意：
- BRlin/Breeze-ASR-25-mlx-bf16 無法載入（config 含多餘 transformers 欄位，
  mlx-whisper ``ModelDimensions.__init__()`` 拒絕）；改用社群轉換的 Q8 版本。
- 支援詞彙偏置（``supports_biasing = True``）：``initial_prompt``（≤ 200 tokens）有效。
- 原生繁體中文輸出（無需 OpenCC）。
- 重型 import（mlx_whisper）延遲在 ``load()`` 內；
  ``release()`` 重設 MLX ModelHolder 並清除快取。

M0 實測（docs/notes/2026-12-10-m0-mac-engine-findings.md §1.3）：
- 轉錄速度：1.4 s / 20 s 音訊（已快取）。
- 峰值 MLX 記憶體：2.5 GB。
- ``initial_prompt`` 對 4 個術語均有效（4/4 改善）。
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from pipeline.engines.base import EnginePrompt, EngineResult, SegmentAudio

if TYPE_CHECKING:
    pass

#: 預設模型 ID（HuggingFace，Q8 量化版）
DEFAULT_MODEL_ID = "Maxkuo/Breeze-ASR-25-mlx-q8"


class BreezeMacEngine:
    """Breeze-ASR-25 Mac MLX ASR 引擎（mlx-whisper）。

    Args:
        model_id:       HuggingFace 模型 ID，預設為 Maxkuo/Breeze-ASR-25-mlx-q8。
        initial_prompt: 覆蓋預設 initial_prompt（None 時使用 Breeze 推薦繁中提示）。
    """

    name: str = "breeze"
    supports_biasing: bool = True
    supports_word_timestamps: bool = True  # mlx-whisper 標準格式

    def __init__(
        self,
        model_id: str = DEFAULT_MODEL_ID,
        initial_prompt: str | None = None,
    ) -> None:
        self._model_id = model_id
        self._initial_prompt = initial_prompt

    def load(self) -> None:
        """載入 Breeze-ASR-25 MLX 模型（延遲 import mlx_whisper）。

        mlx-whisper 在 ``transcribe()`` 時才實際載入模型，
        此處僅做模組層級的 import 預熱。
        """
        import gc  # noqa: PLC0415

        gc.collect()
        try:
            import mlx.core as mx  # noqa: PLC0415
            mx.metal.clear_cache()
        except (ImportError, AttributeError):
            pass

        import mlx_whisper  # noqa: F401, PLC0415  # 預熱，確認套件可用

    def transcribe(
        self,
        segments: list[SegmentAudio],
        prompt: EnginePrompt | None,
        language: str | None,
    ) -> list[EngineResult]:
        """對所有 Segment 進行轉錄，透過 ``initial_prompt`` 注入詞彙偏置。

        單字時間戳記格式（mlx-whisper 標準）：
        ``{"word": "今天的", "start": float, "end": float, "probability": float}``
        """
        import mlx_whisper  # noqa: PLC0415

        from pipeline.models import WordToken  # noqa: PLC0415

        # 決定 initial_prompt：EnginePrompt > 建構子覆蓋 > Breeze 預設繁中提示
        if prompt is not None and prompt.text is not None:
            initial_prompt: str | None = prompt.text
        elif self._initial_prompt is not None:
            initial_prompt = self._initial_prompt
        else:
            initial_prompt = "繁體中文逐字稿。"

        cleaned = language.strip() if isinstance(language, str) else ""
        lang: str | None = None if (not cleaned or cleaned.lower() == "auto") else cleaned

        results: list[EngineResult] = []
        for seg in segments:
            try:
                result = mlx_whisper.transcribe(
                    seg.wav_path,
                    path_or_hf_repo=self._model_id,
                    language=lang,
                    word_timestamps=True,
                    initial_prompt=initial_prompt,
                    condition_on_previous_text=False,
                )
                # 組裝文字
                raw_text = "".join(
                    s.get("text", "") if isinstance(s, dict) else getattr(s, "text", "")
                    for s in result.get("segments", [])
                ).strip()
                text: str | None = raw_text or None

                # 組裝單字時間戳記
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
                        if word_str:
                            wt_list.append(WordToken(word=word_str, start=start, end=end))
                    word_tokens = wt_list or None

                results.append(EngineResult(segment_id=seg.segment_id, text=text, words=word_tokens, error=None))
            except Exception as exc:  # noqa: BLE001
                results.append(EngineResult(segment_id=seg.segment_id, text=None, words=None, error=str(exc)))

        return results

    def release(self) -> None:
        """釋放 MLX 記憶體（gc + mx.metal.clear_cache）。

        mlx-whisper 透過全域 ModelHolder 快取模型，
        此處清除快取並呼叫 gc 釋放記憶體。
        """
        import gc  # noqa: PLC0415

        gc.collect()
        try:
            import mlx.core as mx  # noqa: PLC0415
            mx.metal.clear_cache()
        except (ImportError, AttributeError):
            pass
        # 重設 mlx_whisper 的全域 ModelHolder
        try:
            from mlx_whisper.transcribe import ModelHolder  # noqa: PLC0415
            ModelHolder.model = None
            ModelHolder.model_path = None
        except (ImportError, AttributeError):
            pass
