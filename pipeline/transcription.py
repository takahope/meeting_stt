"""共用轉錄協調層（spec §4、§10.2）。

``run_transcription()`` 是 Mac 與 Colab 共用的完整轉錄流程：
1. ``audio.normalized_audio_wav``：FFmpeg → 16 kHz mono WAV 暫存檔。
2. 說話者辨識（``diarization_backend``）；失敗或回傳空清單時退回靜音切分。
3. ``segments.build_segments_from_turns`` / ``build_segments_from_silence``。
4. ``segments.segment_wav_slices``：切 WAV 片段暫存檔。
5. ``ensemble.run_ensemble``：依序或並行執行各 ASR 引擎。
6. ``raw_asr.write_raw_asr``：輸出 ``raw_asr.json``。

平台差異（Mac vs Colab）透過注入不同引擎實例與說話者辨識後端達成；
協調流程本身不含平台條件判斷。

``pipeline/colab.py`` 與 ``pipeline/cli/__init__.py`` 均呼叫此函式，
避免重複程式碼。
"""

from __future__ import annotations

import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from pipeline.diarization_backends import DiarizationBackend
    from pipeline.engines.base import AsrEngine


def run_transcription(
    audio_path: Path | str,
    engine_list: "list[AsrEngine]",
    backend: "DiarizationBackend",
    language: str = "zh",
    num_speakers: int | None = None,
    output_dir: Path | str | None = None,
    asr_prompts_path: Path | str | None = None,
    engine_concurrency: int = 1,
    runtime_label: str = "mlx (mac)",
) -> Path:
    """執行完整轉錄流程，回傳輸出的 raw_asr.json 路徑。

    Args:
        audio_path:          輸入音訊檔路徑（任何 FFmpeg 支援格式）。
        engine_list:         已建立的 ASR 引擎實例清單。
        backend:             已建立的說話者辨識後端實例。
        language:            語言代碼（``"zh"``、``"en"``、``"ja"``）。
        num_speakers:        已知說話者人數；None 表示自動偵測。
        output_dir:          raw_asr.json 輸出目錄；None 時與音訊同目錄。
        asr_prompts_path:    asr_prompts.json 路徑（選填）。
        engine_concurrency:  並行子程序數（> 1 → 並行；= 1 → 依序）。
        runtime_label:       寫入 raw_asr.json engines.runtime 的平台描述。

    Returns:
        輸出的 ``raw_asr.json`` 路徑。

    Raises:
        FileNotFoundError: 音訊檔不存在。
        RuntimeError:      FFmpeg 失敗等嚴重錯誤。
    """
    from pipeline.audio import normalized_audio_wav  # noqa: PLC0415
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

    # 決定輸出路徑
    out_dir = Path(output_dir) if output_dir else audio_path.parent
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / (audio_path.stem + "_raw_asr.json")

    backend_name = getattr(backend, "name", "unknown")

    with normalized_audio_wav(audio_path) as wav_path:
        import wave  # noqa: PLC0415
        with wave.open(str(wav_path), "rb") as wf:
            duration = wf.getnframes() / wf.getframerate()

        # 說話者辨識（失敗時退回靜音切分）
        turns = []
        try:
            turns = backend.diarize(wav_path, num_speakers=num_speakers)
        except Exception as exc:  # noqa: BLE001
            print(
                f"[transcription] 說話者辨識失敗（{backend_name}），退回靜音切分：{exc}",
                file=sys.stderr,
            )

        if turns:
            segs = build_segments_from_turns(turns, duration)
        else:
            segs = build_segments_from_silence(wav_path, duration)

        # 組裝 prompts 映射（engine.name → EnginePrompt | None）
        engine_prompts: dict[str, "EnginePrompt | None"] = {
            eng.name: prompts_dict.get(eng.name)
            for eng in engine_list
        }

        t0 = time.monotonic()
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
            engine_results = run_ensemble(
                seg_audio_list,
                engine_list,
                engine_prompts,
                language,
                engine_concurrency=engine_concurrency,
            )
        total_time = time.monotonic() - t0

    # 組裝 RawAsr
    raw_segments: list[RawSegment] = []
    for seg in segs:
        results_per_engine: dict[str, RawEngineResult] = {}
        for eng_name, eng_res_list in engine_results.items():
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

    n_engines = max(len(engine_list), 1)
    engines_info: dict[str, RawEngineInfo] = {}
    for eng in engine_list:
        engines_info[eng.name] = RawEngineInfo(
            model=getattr(eng, "_model_id", eng.name),
            runtime=runtime_label,
            seconds=total_time / n_engines,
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
