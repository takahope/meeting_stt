"""Colab 轉錄工作服務層（spec §10.2）。

提供 ``run_colab_transcription()``：Colab 環境的完整轉錄流程，
輸出可在 Mac 以 ``meeting import-raw`` 處理的 ``raw_asr.json``。

流程：
1. ``audio.normalized_audio_wav``：FFmpeg → 16 kHz mono WAV 暫存檔。
2. 說話者辨識（``diarization_backend``）；失敗或回傳空清單時退回靜音切分。
3. ``segments.build_segments_from_turns`` / ``build_segments_from_silence``。
4. ``segments.segment_wav_slices``：切 WAV 片段暫存檔。
5. ``ensemble.run_ensemble``：依序執行各 ASR 引擎。
6. ``raw_asr.write_raw_asr``：輸出 ``raw_asr.json``。

可注入假引擎與假後端供測試使用（``engines``、``diarization_backend_instance``）。
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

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
    from pipeline.audio import normalized_audio_wav  # noqa: PLC0415
    from pipeline.diarization_backends import get_backend  # noqa: PLC0415
    from pipeline.engines.base import EnginePrompt  # noqa: PLC0415
    from pipeline.ensemble import run_ensemble  # noqa: PLC0415
    from pipeline.raw_asr import (  # noqa: PLC0415
        RawAsr,
        RawEngineInfo,
        RawEngineResult,
        RawSegment,
        RawWordResult,
        write_raw_asr,
    )
    from pipeline.segments import (  # noqa: PLC0415
        build_segments_from_silence,
        build_segments_from_turns,
        segment_wav_slices,
    )

    audio_path = Path(audio_path)
    if not audio_path.is_file():
        raise FileNotFoundError(f"音訊檔不存在：{audio_path}")

    # 解析 asr_prompts.json（選填）
    prompts_dict: dict[str, "EnginePrompt | None"] = {}
    asr_prompts_ref: dict[str, Any] = {}
    if asr_prompts_path is not None:
        asr_prompts_path = Path(asr_prompts_path)
        from pipeline.glossary.prompts import AsrPrompts, to_engine_prompts  # noqa: PLC0415
        ap = AsrPrompts.from_json(asr_prompts_path.read_text(encoding="utf-8"))
        prompts_dict = to_engine_prompts(ap)
        asr_prompts_ref = {
            "domain_tag": ap.domain_tag,
            "generated_at": ap.generated_at,
        }

    # 決定輸出目錄
    out_dir = Path(output_dir) if output_dir else audio_path.parent
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / (audio_path.stem + "_raw_asr.json")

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

    with normalized_audio_wav(audio_path) as wav_path:
        # 取得音訊長度（秒）
        import wave  # noqa: PLC0415
        with wave.open(str(wav_path), "rb") as wf:
            duration = wf.getnframes() / wf.getframerate()

        # 說話者辨識（失敗時退回靜音切分）
        turns = []
        backend_name = getattr(backend, "name", diarization)
        try:
            turns = backend.diarize(wav_path, num_speakers=num_speakers)
        except Exception as exc:  # noqa: BLE001
            import sys  # noqa: PLC0415
            print(f"[colab] 說話者辨識失敗（{backend_name}），退回靜音切分：{exc}", file=sys.stderr)

        if turns:
            segs = build_segments_from_turns(turns, duration)
        else:
            segs = build_segments_from_silence(wav_path, duration)

        # 建立 prompts 映射（engine.name → EnginePrompt | None）
        engine_prompts: dict[str, "EnginePrompt | None"] = {}
        for eng in engine_list:
            engine_prompts[eng.name] = prompts_dict.get(eng.name)

        # 執行 ensemble
        engine_results: dict[str, Any] = {}
        engine_times: dict[str, float] = {}

        with segment_wav_slices(wav_path, segs) as slices:
            from pipeline.engines.base import SegmentAudio  # noqa: PLC0415
            seg_audio_list = [
                SegmentAudio(
                    segment_id=seg.segment_id,
                    start=seg.start,
                    end=seg.end,
                    speaker=seg.speaker,
                    wav_path=wav_slice_path,
                )
                for seg, wav_slice_path in slices
            ]
            timed_engines = [_TimedEngine(eng) for eng in engine_list]
            engine_results = run_ensemble(
                seg_audio_list,
                timed_engines,
                engine_prompts,
                language,
            )
            engine_times = {t.name: t.seconds for t in timed_engines}

    # 組裝 RawAsr
    raw_segments: list[RawSegment] = []
    for seg in segs:
        results_per_engine: dict[str, RawEngineResult] = {}
        for eng_name, eng_res_list in engine_results.items():
            # 找對應 segment_id
            matching = [r for r in eng_res_list if r.segment_id == seg.segment_id]
            if matching:
                r = matching[0]
                raw_words = None
                if r.words is not None:
                    raw_words = [
                        RawWordResult(word=w.word, start=w.start, end=w.end)
                        for w in r.words
                    ]
                results_per_engine[eng_name] = RawEngineResult(
                    text=r.text, words=raw_words, error=r.error
                )
        raw_segments.append(
            RawSegment(
                segment_id=seg.segment_id,
                start=seg.start,
                end=seg.end,
                speaker=seg.speaker,
                results=results_per_engine,
            )
        )

    # 引擎後設資訊
    engines_info: dict[str, RawEngineInfo] = {}
    for eng in engine_list:
        engines_info[eng.name] = RawEngineInfo(
            model=getattr(eng, "_model_id", eng.name),
            runtime="transformers (cuda)",
            seconds=round(engine_times.get(eng.name, 0.0), 3),
        )

    raw_asr = RawAsr(
        recording=audio_path.name,
        language=language,
        diarization_backend=backend_name,
        asr_prompts_ref=asr_prompts_ref,
        segments=raw_segments,
        engines=engines_info,
    )

    write_raw_asr(out_path, raw_asr)
    return out_path


class _TimedEngine:
    """包住 AsrEngine，累計 load/transcribe/release 耗時（每個引擎各自計時）。"""

    def __init__(self, engine: Any) -> None:
        self._engine = engine
        self.seconds = 0.0

    def __getattr__(self, attr: str) -> Any:
        return getattr(self._engine, attr)

    def _timed(self, fn: Any, *args: Any) -> Any:
        t0 = time.monotonic()
        try:
            return fn(*args)
        finally:
            self.seconds += time.monotonic() - t0

    def load(self) -> None:
        self._timed(self._engine.load)

    def transcribe(self, *args: Any) -> Any:
        return self._timed(self._engine.transcribe, *args)

    def release(self) -> None:
        self._timed(self._engine.release)
