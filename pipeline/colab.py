"""Colab 轉錄工作服務層（spec §10.2）。

提供 ``run_colab_transcription()``：Colab 環境的完整轉錄流程，
輸出可在 Mac 以 ``meeting import-raw`` 處理的 ``raw_asr.json``。

內部委派至 ``pipeline.transcription.run_transcription()``（Mac 與 Colab 共用協調層），
傳入 CUDA 引擎實例與 CUDA 說話者辨識後端。

可注入假引擎與假後端供測試使用（``_engine_instances``、``_diarization_backend``）。
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pipeline.diarization_backends import DiarizationBackend
    from pipeline.engines.base import AsrEngine


def run_colab_transcription(
    audio_path: Path | str,
    asr_prompts_path: Path | str | None = None,
    engines: tuple[str, ...] | list[str] = ("cohere", "breeze", "qwen3"),
    diarization: str = "nemotron3-cuda",
    language: str = "zh",
    num_speakers: int | None = None,
    output_dir: Path | str | None = None,
    # 測試注入點
    _engine_instances: list["AsrEngine"] | None = None,
    _diarization_backend: "DiarizationBackend | None" = None,
) -> Path:
    """執行完整 Colab 轉錄流程，回傳輸出的 raw_asr.json 路徑。

    Args:
        audio_path:              輸入音訊檔路徑（任何 FFmpeg 支援格式）。
        asr_prompts_path:        asr_prompts.json 路徑（選填）；None 表示不注入提示詞。
        engines:                 要使用的 ASR 引擎名稱（CUDA 路徑）。
        diarization:             說話者辨識後端名稱（``"nemotron3-cuda"`` 或其他已登錄後端）。
        language:                語言代碼（``"zh"``、``"en"``、``"ja"``）。
        num_speakers:            已知說話者人數；None 表示自動偵測。
        output_dir:              raw_asr.json 輸出目錄；None 時與音訊同目錄。
        _engine_instances:       測試注入：引擎實例清單（覆蓋 ``engines`` 參數）。
        _diarization_backend:    測試注入：說話者辨識後端實例（覆蓋 ``diarization`` 參數）。

    Returns:
        輸出的 ``raw_asr.json`` 路徑。

    Raises:
        FileNotFoundError: 音訊檔不存在。
        RuntimeError:      FFmpeg 失敗、引擎全部失敗等嚴重錯誤。
    """
    from pipeline.diarization_backends import get_backend  # noqa: PLC0415
    from pipeline.transcription import run_transcription  # noqa: PLC0415

    audio_path = Path(audio_path)

    # 建立引擎實例
    if _engine_instances is not None:
        engine_list = _engine_instances
    else:
        from pipeline.engines.cuda import get_engine  # noqa: PLC0415
        engine_list = [get_engine(name, platform="cuda") for name in engines]

    # 建立說話者辨識後端實例
    if _diarization_backend is not None:
        backend = _diarization_backend
    else:
        backend = get_backend(diarization)

    return run_transcription(
        audio_path=audio_path,
        engine_list=engine_list,
        backend=backend,
        language=language,
        num_speakers=num_speakers,
        output_dir=output_dir,
        asr_prompts_path=asr_prompts_path,
        engine_concurrency=1,  # Colab：依序執行（CUDA 不受益於多子程序）
        runtime_label="transformers (cuda)",
    )
