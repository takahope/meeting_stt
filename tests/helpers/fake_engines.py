"""平行 ensemble 測試用假引擎（子程序以模組路徑 import）。"""

from __future__ import annotations

import sys
import time

from pipeline.engines.base import EngineResult


class SleepyEngine:
    supports_biasing = False
    supports_word_timestamps = False

    def __init__(self, model_id: str = "0.0") -> None:
        self._model_id = model_id
        self.name = f"sleepy{model_id}"

    def load(self) -> None:
        # 大量 stderr 輸出：模擬下載進度條，確認不會塞滿管線而死結
        sys.stderr.write("x" * 200_000)
        sys.stderr.flush()

    def transcribe(self, segments, prompt, language):
        time.sleep(float(self._model_id))
        return [EngineResult(s.segment_id, f"{self.name}:{s.wav_path}", None, None) for s in segments]

    def release(self) -> None:
        pass
