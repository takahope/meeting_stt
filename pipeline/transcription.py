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
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

if TYPE_CHECKING:
    from pipeline.cancellation import CancelToken
    from pipeline.diarization_backends import DiarizationBackend
    from pipeline.engines.base import AsrEngine
    from pipeline.models import SpeakerTurn


from pipeline.cancellation import accepts_cancel_token


def _resolve_engine_concurrency(
    engine_names: list[str],
    engine_concurrency: int,
    *,
    log: "Callable[[str], None] | None" = None,
) -> int:
    """於 CUDA 平台且包含 2 個以上本機引擎時，自動將併發度收斂為 1 以避免單卡 VRAM 不足。"""
    if engine_concurrency <= 1:
        return engine_concurrency
    from pipeline import platform_info  # noqa: PLC0415

    snap = platform_info.get_platform_snapshot()
    if snap.accelerator != "cuda":
        return engine_concurrency
    local_count = sum(1 for name in engine_names if not name.startswith("asr:"))
    if local_count < 2:
        return engine_concurrency
    msg = (
        f"[transcription] 偵測到 CUDA 環境且包含 {local_count} 個本機引擎，"
        f"自動將併發度由 {engine_concurrency} 收斂為 1（依序執行以避免單卡 VRAM 不足）"
    )
    if log is not None:
        log(msg)
    else:
        print(msg, file=sys.stderr)
    return 1


def run_transcription(
    audio_path: Path | str,
    engine_list: "list[AsrEngine]",
    backend: "DiarizationBackend",
    language: str = "zh",
    num_speakers: int | None = None,
    output_dir: Path | str | None = None,
    asr_prompts_path: Path | str | None = None,
    engine_concurrency: int = 1,
    runtime_label: str | None = None,
    progress: "Callable[[str, int | None, int | None], None] | None" = None,
    engine_languages: Mapping[str, str] | None = None,
    on_diarized: "Callable[[Path, list[SpeakerTurn], dict[str, list[float]]], None] | None" = None,
    cancel_token: "CancelToken | None" = None,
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
        runtime_label:       寫入 raw_asr.json engines.runtime 的平台描述；None 時依平台能力自動產生。
        progress:            選填進度回呼 ``(stage, done, total)``；None 時不回報。

    Returns:
        輸出的 ``raw_asr.json`` 路徑。

    Raises:
        FileNotFoundError: 音訊檔不存在。
        RuntimeError:      FFmpeg 失敗等嚴重錯誤。
    """
    from pipeline.audio import normalized_audio_wav  # noqa: PLC0415
    from pipeline.cancellation import CancelledError  # noqa: PLC0415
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

    def _check_cancel() -> None:
        if cancel_token is not None:
            cancel_token.raise_if_cancelled()

    audio_path = Path(audio_path)
    if not audio_path.is_file():
        raise FileNotFoundError(f"音訊檔不存在：{audio_path}")

    _check_cancel()

    # 解析 asr_prompts.json（選填）
    prompts_dict: dict[str, "EnginePrompt | None"] = {}
    asr_prompts_ref: dict[str, Any] = {}
    if asr_prompts_path is not None:
        asr_prompts_path = Path(asr_prompts_path)
        from pipeline.glossary.prompts import AsrPrompts, to_engine_prompts  # noqa: PLC0415
        ap = AsrPrompts.from_json(asr_prompts_path.read_text(encoding="utf-8"))
        prompts_dict = to_engine_prompts(ap, engine_names=[engine.name for engine in engine_list])
        asr_prompts_ref = {
            "domain_tag": ap.domain_tag,
            "generated_at": ap.generated_at,
        }

    # 決定輸出路徑
    out_dir = Path(output_dir) if output_dir else audio_path.parent
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / (audio_path.stem + "_raw_asr.json")

    backend_name = getattr(backend, "name", "unknown")

    def _report(stage: str, done: "int | None" = None, total: "int | None" = None) -> None:
        if progress is not None:
            try:
                progress(stage, done, total)
            except Exception:  # noqa: BLE001
                pass

    norm_cm = (
        normalized_audio_wav(audio_path, cancel_token=cancel_token)
        if cancel_token is not None and accepts_cancel_token(normalized_audio_wav)
        else normalized_audio_wav(audio_path)
    )
    with norm_cm as wav_path:
        import wave  # noqa: PLC0415
        from pipeline.diarization_backends import run_diarization_with_embeddings  # noqa: PLC0415

        _check_cancel()

        with wave.open(str(wav_path), "rb") as wf:
            duration = wf.getnframes() / wf.getframerate()

        # 說話者辨識（停用時不發送 diarizing 進度；失敗時退回靜音切分，取消時立即中止）
        if backend_name != "none":
            _report("diarizing")
        turns = []
        native_embeddings: dict[str, list[float]] = {}
        try:
            diarize_kwargs: dict[str, Any] = {"num_speakers": num_speakers}
            if cancel_token is not None and accepts_cancel_token(run_diarization_with_embeddings):
                diarize_kwargs["cancel_token"] = cancel_token
            turns, native_embeddings = run_diarization_with_embeddings(
                backend, wav_path, **diarize_kwargs
            )
        except (CancelledError, KeyboardInterrupt):
            raise
        except Exception as exc:  # noqa: BLE001
            if cancel_token is not None and cancel_token.is_cancelled:
                cancel_token.raise_if_cancelled()
            print(
                f"[transcription] 說話者辨識失敗（{backend_name}），退回靜音切分：{exc}",
                file=sys.stderr,
            )

        _check_cancel()

        if on_diarized is not None and backend_name != "none" and turns:
            try:
                on_diarized(wav_path, turns, native_embeddings)
            except (CancelledError, KeyboardInterrupt):
                raise
            except Exception as exc:  # noqa: BLE001
                if cancel_token is not None and cancel_token.is_cancelled:
                    cancel_token.raise_if_cancelled()
                print(
                    f"[transcription] 說話者聲紋回呼失敗（不影響轉錄）：{exc}",
                    file=sys.stderr,
                )

        _check_cancel()

        if turns:
            segs = build_segments_from_turns(turns, duration)
        else:
            segs = build_segments_from_silence(wav_path, duration)

        # 組裝 prompts 映射（engine.name → EnginePrompt | None）
        engine_prompts: dict[str, "EnginePrompt | None"] = {
            eng.name: prompts_dict.get(eng.name)
            for eng in engine_list
        }

        _check_cancel()
        _report("transcribing")
        engine_times: dict[str, float] = {}
        with segment_wav_slices(wav_path, segs) as slices:
            from pipeline.engines.base import SegmentAudio  # noqa: PLC0415

            _check_cancel()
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
            effective_concurrency = _resolve_engine_concurrency(
                [eng.name for eng in engine_list],
                engine_concurrency,
            )
            ensemble_kwargs: dict[str, Any] = {
                "engine_concurrency": effective_concurrency,
                "timings": engine_times,
                "engine_languages": engine_languages,
                "whole_audio_path": wav_path,
            }
            if cancel_token is not None and accepts_cancel_token(run_ensemble):
                ensemble_kwargs["cancel_token"] = cancel_token
            engine_results = run_ensemble(
                seg_audio_list,
                engine_list,
                engine_prompts,
                language,
                **ensemble_kwargs,
            )

    _check_cancel()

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

    from pipeline import platform_info  # noqa: PLC0415

    resolved_runtime_label = (
        runtime_label if runtime_label is not None else platform_info.runtime_label()
    )
    engines_info: dict[str, RawEngineInfo] = {}
    for eng in engine_list:
        profile = getattr(eng, "profile", None)
        engines_info[eng.name] = RawEngineInfo(
            spec=eng.name,
            model=getattr(eng, "_model_id", eng.name),
            runtime=resolved_runtime_label,
            locality=(
                profile.effective_locality
                if profile is not None
                else "local"
            ),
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


def compile_glossary_asr_prompts(
    glossary_url: str | None,
    *,
    domain: str,
    language: str,
    log: "Callable[[str], None] | None" = None,
    warnings: "list[str] | None" = None,
    engines: "list[str] | None" = None,
    engine_languages: Mapping[str, str] | None = None,
) -> "Path | None":
    """由詞庫編譯本次的 ASR 提示詞暫存檔；不適用或失敗時回傳 None（失敗時寫入 warnings）。

    呼叫端負責在用完後刪除回傳的暫存檔。
    """
    if not glossary_url:
        return None
    try:
        import os  # noqa: PLC0415
        import tempfile  # noqa: PLC0415

        from pipeline.config import resolve_engine_language  # noqa: PLC0415
        from pipeline.glossary.prompts import build_pre_asr_prompts  # noqa: PLC0415
        from pipeline.glossary.repo import open_glossary_repo  # noqa: PLC0415

        g_repo = open_glossary_repo(glossary_url)
        try:
            prompts = build_pre_asr_prompts(g_repo, domain_tag=domain, language=language)
            compiled_by_language = {language: prompts}
            for engine_name in engines or []:
                if not engine_name.startswith("asr:"):
                    continue
                effective_language = resolve_engine_language(
                    engine_name,
                    language,
                    engine_languages,
                ) or language
                if effective_language not in compiled_by_language:
                    compiled_by_language[effective_language] = build_pre_asr_prompts(
                        g_repo,
                        domain_tag=domain,
                        language=effective_language,
                    )
                engine_prompts = compiled_by_language[effective_language]
                prompts.prompts[engine_name] = engine_prompts.prompts.get(
                    "openai-audio-compat"
                )
                prompts.prompt_terms_by_engine[engine_name] = list(
                    engine_prompts.prompt_terms
                )
        finally:
            g_repo.close()
        fd, tmp_name = tempfile.mkstemp(prefix="asr_prompts_", suffix=".json")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(prompts.to_json())
        if log is not None:
            log(f"由詞庫編譯 ASR 提示詞（領域 {domain}，{len(prompts.terms)} 個詞條）")
        return Path(tmp_name)
    except Exception as exc:  # noqa: BLE001
        w = f"警告：無法由詞庫編譯 ASR 提示詞，本次不帶提示詞：{exc}"
        if warnings is not None:
            warnings.append(w)
        if log is not None:
            log(w)
        return None


def transcribe_recording(
    audio_path: Path | str,
    *,
    output_dir: Path | str,
    engines: "list[str]",
    diarization: str,
    language: str = "zh",
    engine_concurrency: int = 3,
    num_speakers: int | None = None,
    asr_prompts_path: Path | str | None = None,
    glossary_url: str | None = None,
    domain: str = "資安",
    progress: "Callable[[str, int | None, int | None], None] | None" = None,
    log: "Callable[[str], None] | None" = None,
    warnings: "list[str] | None" = None,
    engine_languages: Mapping[str, str] | None = None,
    on_diarized: "Callable[[Path, list[SpeakerTurn], dict[str, list[float]]], None] | None" = None,
    cancel_token: "CancelToken | None" = None,
) -> Path:
    """錄音 → raw_asr.json 的完整前段（CLI ``meeting transcribe`` 與 HTTP 錄音任務共用）。

    依名稱建立目前平台／加速器引擎與說話者辨識後端；未指定 ``asr_prompts_path`` 時由詞庫編譯
    ASR 提示詞，用完即刪除暫存檔。名稱錯誤時拋出 ``KeyError`` / ``ValueError``。
    """
    from pipeline import platform_info  # noqa: PLC0415
    from pipeline.diarization_backends import get_backend  # noqa: PLC0415
    from pipeline.engines import get_engine  # noqa: PLC0415

    if cancel_token is not None:
        cancel_token.raise_if_cancelled()

    engine_list = [get_engine(name) for name in engines]
    backend = get_backend(diarization)

    auto_prompts: Path | None = None
    if asr_prompts_path is None:
        auto_prompts = compile_glossary_asr_prompts(
            glossary_url,
            domain=domain,
            language=language,
            log=log,
            warnings=warnings,
            engines=engines,
            engine_languages=engine_languages,
        )
        asr_prompts_path = auto_prompts
    try:
        if cancel_token is not None:
            cancel_token.raise_if_cancelled()
        effective_concurrency = _resolve_engine_concurrency(
            engines,
            engine_concurrency,
            log=log,
        )
        run_kwargs: dict[str, Any] = {
            "audio_path": audio_path,
            "engine_list": engine_list,
            "backend": backend,
            "language": language,
            "num_speakers": num_speakers,
            "output_dir": output_dir,
            "asr_prompts_path": asr_prompts_path,
            "engine_concurrency": effective_concurrency,
            "runtime_label": platform_info.runtime_label(),
            "progress": progress,
            "engine_languages": engine_languages,
            "on_diarized": on_diarized,
        }
        if cancel_token is not None and accepts_cancel_token(run_transcription):
            run_kwargs["cancel_token"] = cancel_token
        return run_transcription(**run_kwargs)
    finally:
        if auto_prompts is not None:
            auto_prompts.unlink(missing_ok=True)
