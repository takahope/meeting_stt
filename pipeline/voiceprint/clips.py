"""乾淨語音片段擷取器（anti-overlap、短語過濾與靜音裁切）。

提供兩種來源之乾淨單人語音擷取，皆輸出 16 kHz、mono、pcm_s16le WAV：
1. ``extract_clean_clip_for_speaker``：從多說話者會議 WAV 與全場 ``SpeakerTurn``
   中精準扣除其他說話者重疊區間、濾除 ``< 1.5s`` 短碎片段與純靜音，依長度／能量
   排序串接 3–20 秒乾淨片段（總長不足 2 秒時拒絕）。
2. ``extract_clean_clip_from_upload``：將使用者上傳的自然語音檔透過 FFmpeg
   正規化後，以 RMS 能量裁切開頭、結尾與長停頓靜音，保留 2–20 秒乾淨語音
   （有效語音不足 2 秒時拒絕）。
"""

from __future__ import annotations

import array
import math
import os
import tempfile
import wave
from collections.abc import Sequence
from pathlib import Path

from pipeline.audio import normalized_audio_wav
from pipeline.models import SpeakerTurn

# ── 常數 ──────────────────────────────────────────────────────────────────────

TARGET_SAMPLE_RATE: int = 16000
MIN_CONTINUOUS_TURN_SEC: float = 1.5
MIN_CLEAN_DURATION_SEC: float = 2.0
TARGET_MIN_DURATION_SEC: float = 3.0
TARGET_MAX_DURATION_SEC: float = 20.0

SILENCE_FRAME_SEC: float = 0.020
SILENCE_RMS_THRESHOLD: int = 500
LONG_SILENCE_TURN_SPLIT_SEC: float = 1.0
LONG_SILENCE_UPLOAD_STRIP_SEC: float = 0.5


class InsufficientCleanSpeechError(ValueError):
    """有效單人乾淨語音長度不足時拋出的例外。"""


# ── WAV 讀寫與能量輔助 ────────────────────────────────────────────────────────


def _read_mono_int16_wav(wav_path: Path) -> tuple[array.array, int]:
    """讀取 16-bit mono WAV 並回傳 ``(samples, sample_rate)``。"""
    if not wav_path.is_file():
        raise FileNotFoundError(f"找不到音訊檔：{wav_path}")
    with wave.open(str(wav_path), "rb") as wf:
        n_channels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        sample_rate = wf.getframerate()
        n_frames = wf.getnframes()
        raw = wf.readframes(n_frames)
    if n_channels != 1 or sampwidth != 2:
        raise ValueError(
            f"WAV 須為 mono 16-bit PCM（實際為 ch={n_channels}, width={sampwidth}）：{wav_path}"
        )
    samples = array.array("h")
    samples.frombytes(raw)
    return samples, sample_rate


def _write_mono_int16_wav(
    output_path: Path, samples: array.array, sample_rate: int
) -> float:
    """原子寫入 16-bit mono WAV，回傳實際秒數。"""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=".vp_clip_", suffix=".wav", dir=str(output_path.parent)
    )
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        with wave.open(str(tmp_path), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sample_rate)
            wf.writeframes(samples.tobytes())
        os.replace(tmp_path, output_path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise
    return len(samples) / float(sample_rate)


def _frame_rms(chunk: array.array) -> float:
    if not chunk:
        return 0.0
    return math.sqrt(sum(s * s for s in chunk) / len(chunk))


def _chunk_rms_list(
    samples: array.array,
    start_idx: int,
    end_idx: int,
    frame_size: int,
    rms_threshold: int,
) -> list[tuple[int, int, bool]]:
    """回傳 [(frame_start_sample, frame_end_sample, is_active), ...]。"""
    frames: list[tuple[int, int, bool]] = []
    pos = start_idx
    while pos < end_idx:
        f_end = min(pos + frame_size, end_idx)
        rms = _frame_rms(samples[pos:f_end])
        frames.append((pos, f_end, rms >= rms_threshold))
        pos = f_end
    return frames


# ── 時間區間運算 ──────────────────────────────────────────────────────────────


def _merge_intervals(
    intervals: Sequence[tuple[float, float]], *, merge_touching: bool = True
) -> list[tuple[float, float]]:
    cleaned = sorted((s, e) for s, e in intervals if e > s)
    if not cleaned:
        return []
    merged: list[tuple[float, float]] = [cleaned[0]]
    for s, e in cleaned[1:]:
        prev_s, prev_e = merged[-1]
        if (s <= prev_e) if merge_touching else (s < prev_e):
            merged[-1] = (prev_s, max(prev_e, e))
        else:
            merged.append((s, e))
    return merged


def _subtract_intervals(
    targets: Sequence[tuple[float, float]],
    blockers: Sequence[tuple[float, float]],
) -> list[tuple[float, float]]:
    if not targets:
        return []
    if not blockers:
        return list(targets)
    merged_blockers = _merge_intervals(blockers)
    remaining = list(targets)
    for bs, be in merged_blockers:
        next_remaining: list[tuple[float, float]] = []
        for ts, te in remaining:
            if be <= ts or bs >= te:
                next_remaining.append((ts, te))
                continue
            if bs > ts:
                next_remaining.append((ts, bs))
            if be < te:
                next_remaining.append((be, te))
        remaining = next_remaining
    return remaining


def _extract_active_subranges(
    samples: array.array,
    sample_rate: int,
    start_s: float,
    end_s: float,
    *,
    rms_threshold: int,
    split_silence_sec: float,
) -> list[tuple[int, int, float]]:
    """對單一區間裁除前後靜音並依長靜音拆段，回傳 ``[(s_idx, e_idx, rms), ...]``。"""
    total_samples = len(samples)
    s_idx = max(0, int(round(start_s * sample_rate)))
    e_idx = min(total_samples, int(round(end_s * sample_rate)))
    if e_idx <= s_idx:
        return []

    frame_size = max(1, int(round(SILENCE_FRAME_SEC * sample_rate)))
    frames = _chunk_rms_list(samples, s_idx, e_idx, frame_size, rms_threshold)
    if not frames:
        return []

    max_silent_frames = max(1, int(round(split_silence_sec / SILENCE_FRAME_SEC)))
    active_runs: list[tuple[int, int]] = []
    cur_start: int | None = None
    last_active_end: int | None = None
    silent_streak = 0

    for f_start, f_end, is_active in frames:
        if is_active:
            if cur_start is None:
                cur_start = f_start
            last_active_end = f_end
            silent_streak = 0
        elif cur_start is not None:
            silent_streak += 1
            if silent_streak >= max_silent_frames:
                assert last_active_end is not None
                active_runs.append((cur_start, last_active_end))
                cur_start = None
                last_active_end = None
                silent_streak = 0

    if cur_start is not None and last_active_end is not None:
        active_runs.append((cur_start, last_active_end))

    results: list[tuple[int, int, float]] = []
    for run_s, run_e in active_runs:
        rms = _frame_rms(samples[run_s:run_e])
        if rms >= rms_threshold:
            results.append((run_s, run_e, rms))
    return results


# ── 公開 API ──────────────────────────────────────────────────────────────────


def extract_clean_clip_for_speaker(
    wav_path: Path,
    speaker_label: str,
    turns: Sequence[SpeakerTurn],
    output_path: Path,
    *,
    min_continuous_sec: float = MIN_CONTINUOUS_TURN_SEC,
    min_total_sec: float = MIN_CLEAN_DURATION_SEC,
    max_total_sec: float = TARGET_MAX_DURATION_SEC,
    rms_threshold: int = SILENCE_RMS_THRESHOLD,
) -> float:
    """從多說話者會議 WAV 擷取指定 ``speaker_label`` 的乾淨單人語音 WAV。

    流程：
    1. 扣除其他所有說話者的時間重疊區間（anti-overlap）。
    2. 裁除純靜音段落並濾除 ``< min_continuous_sec``（預設 1.5s）的短碎片段。
    3. 依長度與訊號能量排序挑選並串接，上限 ``max_total_sec``（預設 20s）。
    4. 若總有效乾淨語音 ``< min_total_sec``（預設 2.0s），拒絕建檔並拋出
       ``InsufficientCleanSpeechError``。
    """
    samples, sample_rate = _read_mono_int16_wav(Path(wav_path))
    total_duration = len(samples) / float(sample_rate)

    target_intervals = _merge_intervals(
        [
            (max(0.0, t.start), min(total_duration, t.end))
            for t in turns
            if t.speaker == speaker_label
        ],
        merge_touching=False,
    )
    other_intervals = [
        (max(0.0, t.start), min(total_duration, t.end))
        for t in turns
        if t.speaker != speaker_label
    ]
    non_overlap = _subtract_intervals(target_intervals, other_intervals)

    min_samples_per_piece = int(round(min_continuous_sec * sample_rate))
    candidates: list[tuple[int, int, float]] = []
    for s_sec, e_sec in non_overlap:
        if (e_sec - s_sec) < min_continuous_sec:
            continue
        for run_s, run_e, rms in _extract_active_subranges(
            samples,
            sample_rate,
            s_sec,
            e_sec,
            rms_threshold=rms_threshold,
            split_silence_sec=LONG_SILENCE_TURN_SPLIT_SEC,
        ):
            if (run_e - run_s) >= min_samples_per_piece:
                candidates.append((run_s, run_e, rms))

    if not candidates:
        raise InsufficientCleanSpeechError(
            "語音片段過短或皆為重疊發聲（找不到達 1.5 秒之單人乾淨語音）"
        )

    # 依長度與訊號能量降序挑選，確保最乾淨且具代表性的片段優先入選
    candidates.sort(key=lambda item: (item[1] - item[0], item[2]), reverse=True)

    max_samples = int(round(max_total_sec * sample_rate))
    min_total_samples = int(round(min_total_sec * sample_rate))
    chosen: list[tuple[int, int]] = []
    accum_samples = 0

    for run_s, run_e, _rms in candidates:
        if accum_samples >= max_samples:
            break
        remaining = max_samples - accum_samples
        piece_len = run_e - run_s
        if piece_len <= remaining:
            chosen.append((run_s, run_e))
            accum_samples += piece_len
        elif accum_samples == 0 or remaining >= min_samples_per_piece or accum_samples < int(round(TARGET_MIN_DURATION_SEC * sample_rate)):
            chosen.append((run_s, run_s + remaining))
            accum_samples += remaining

    if accum_samples < min_total_samples:
        raise InsufficientCleanSpeechError(
            "語音片段過短或皆為重疊發聲（有效乾淨語音不足 2 秒）"
        )

    # 依原始時間軸順序串接所選片段，保持語音自然順序
    chosen.sort(key=lambda pair: pair[0])
    out_samples = array.array("h")
    for run_s, run_e in chosen:
        out_samples.extend(samples[run_s:run_e])

    return _write_mono_int16_wav(Path(output_path), out_samples, sample_rate)


def extract_clean_clip_from_upload(
    input_path: Path,
    output_path: Path,
    *,
    min_total_sec: float = MIN_CLEAN_DURATION_SEC,
    max_total_sec: float = TARGET_MAX_DURATION_SEC,
    rms_threshold: int = SILENCE_RMS_THRESHOLD,
) -> float:
    """從使用者上傳之自然語音檔正規化並裁除靜音，保留 2–20 秒乾淨語音 WAV。

    - 先經 ``normalized_audio_wav`` 轉為 16 kHz mono s16le 暫存 WAV（結束時自動清理）。
    - 移除開頭、結尾與超過 0.5 秒之長停頓靜音段落。
    - 總有效語音低於 ``min_total_sec``（預設 2.0 秒）時拒絕建檔並拋出
      ``InsufficientCleanSpeechError``。
    """
    src_path = Path(input_path)
    if not src_path.is_file():
        raise FileNotFoundError(f"找不到上傳的音訊檔：{src_path}")

    with normalized_audio_wav(src_path) as norm_wav:
        samples, sample_rate = _read_mono_int16_wav(norm_wav)

    total_sec = len(samples) / float(sample_rate)
    if total_sec < min_total_sec:
        raise InsufficientCleanSpeechError(
            "上傳音訊有效語音不足 2 秒，無法建立聲紋樣本"
        )

    runs = _extract_active_subranges(
        samples,
        sample_rate,
        0.0,
        total_sec,
        rms_threshold=rms_threshold,
        split_silence_sec=LONG_SILENCE_UPLOAD_STRIP_SEC,
    )
    if not runs:
        raise InsufficientCleanSpeechError(
            "上傳音訊有效語音不足 2 秒，無法建立聲紋樣本"
        )

    max_samples = int(round(max_total_sec * sample_rate))
    min_total_samples = int(round(min_total_sec * sample_rate))
    out_samples = array.array("h")
    for run_s, run_e, _rms in runs:
        if len(out_samples) >= max_samples:
            break
        remaining = max_samples - len(out_samples)
        take_end = min(run_e, run_s + remaining)
        out_samples.extend(samples[run_s:take_end])

    if len(out_samples) < min_total_samples:
        raise InsufficientCleanSpeechError(
            "上傳音訊有效語音不足 2 秒，無法建立聲紋樣本"
        )

    return _write_mono_int16_wav(Path(output_path), out_samples, sample_rate)
