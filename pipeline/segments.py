"""Segment 切分：由 Speaker Turn 建立段落，以及 WAV 切片管理（spec §4 步驟 3）。

## 切分規則（``build_segments_from_turns``）

1. **合併**：同一說話者、相鄰說話區間的間隔 ≤ 1.5 s → 合併為同一 Segment。
2. **拆分**：合併後超過 28 s 的 Segment，沿說話者區間邊界依序拆成 ≤ 28 s 的子段。
3. **補墊**：每個 Segment 前後各補 150 ms：
   - ``padded_start = max(start - 0.150, prev_segment.end, 0.0)``
     （不超過前一 Segment 未補墊的結束時間，確保不重疊且不倒退）
   - ``padded_end = min(end + 0.150, next_segment.start, duration)``
     （不超過下一 Segment 未補墊的起始時間，確保不重疊且不超出錄音）

## 退回路徑（``build_segments_from_silence``）

當說話者辨識失敗或回傳空清單時使用。以 20 ms frame 計算 int16 RMS 能量，
在能量低於門檻的靜音點分割音訊，確保每段 ≤ 28 s，全部標記為 ``SPEAKER_00``。
使用 stdlib ``wave`` 與 ``array``，不依賴 numpy 或 pydub。

## WAV 切片（``segment_wav_slices``）

以 context manager 形式提供：進入時將各 Segment 的補墊片段切到暫存目錄，
離開時（無論是否拋錯）清除整個暫存目錄，與 ``audio.normalized_audio_wav`` 風格一致。
"""

from __future__ import annotations

import array
import math
import tempfile
import wave
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from pipeline.models import SpeakerTurn

# ── 常數 ──────────────────────────────────────────────────────────────────────

#: 相鄰同說話者說話區間的合併門檻（秒）。
MERGE_GAP_S: float = 1.5

#: 單一 Segment 的最大長度（秒）。
MAX_SEGMENT_S: float = 28.0

#: 每個 Segment 前後補墊量（秒）。
PAD_S: float = 0.150

#: 靜音切分的 frame 大小（秒）。
SILENCE_FRAME_S: float = 0.020

#: 靜音切分的 int16 RMS 能量門檻（0–32767）；低於此值視為靜音。
SILENCE_RMS_THRESHOLD: int = 500

#: 靜音切分退回路徑所使用的說話者標籤。
FALLBACK_SPEAKER: str = "SPEAKER_00"


# ── 資料型別 ──────────────────────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class Segment:
    """說話者辨識後合併切分的段落（GLOSSARY.md 定義）。

    Attributes:
        segment_id:    從 1 開始的唯一編號。
        start:         未補墊的起始時間（秒），對應 ``raw_asr.json`` 的 ``start``。
        end:           未補墊的結束時間（秒），對應 ``raw_asr.json`` 的 ``end``。
        padded_start:  補墊後實際切 WAV 用的起始時間（秒）。
        padded_end:    補墊後實際切 WAV 用的結束時間（秒）。
        speaker:       說話者標籤（如 ``SPEAKER_00``）。
    """

    segment_id: int
    start: float
    end: float
    padded_start: float
    padded_end: float
    speaker: str


# ── 由 Speaker Turn 建立 Segment ──────────────────────────────────────────────


def build_segments_from_turns(
    turns: list[SpeakerTurn],
    duration: float,
) -> list[Segment]:
    """由說話者辨識的 Speaker Turn 清單建立 Segment 清單（spec §4 步驟 3）。

    步驟：
    1. 將同說話者、間隔 ≤ MERGE_GAP_S 的相鄰 Turn 合併。
    2. 超過 MAX_SEGMENT_S 的合併群，依原始 Turn 邊界拆成 ≤ MAX_SEGMENT_S 的子段。
    3. 為每個 Segment 計算補墊邊界（見模組 docstring 規則）。

    Args:
        turns:    依起始時間排序的說話區間清單。
        duration: 錄音總長（秒），用於補墊邊界截斷。

    Returns:
        segment_id 從 1 開始、按起始時間排序的 Segment 清單。
        若 ``turns`` 為空，回傳空清單。
    """
    if not turns:
        return []

    sorted_turns = sorted(turns, key=lambda t: t.start)

    # 步驟一：合併同說話者、間隔 ≤ MERGE_GAP_S 的相鄰 Turn
    # 每個群組為 (speaker, [SpeakerTurn, ...])
    groups: list[tuple[str, list[SpeakerTurn]]] = []
    for turn in sorted_turns:
        if (
            groups
            and groups[-1][0] == turn.speaker
            and (turn.start - groups[-1][1][-1].end) <= MERGE_GAP_S
        ):
            groups[-1][1].append(turn)
        else:
            groups.append((turn.speaker, [turn]))

    # 步驟二：拆分超長 Segment
    raw_segs: list[tuple[float, float, str]] = []  # (start, end, speaker)
    for speaker, group_turns in groups:
        group_start = group_turns[0].start
        current_start = group_start
        current_len = 0.0
        for t in group_turns:
            turn_len = t.end - t.start
            if current_len + turn_len > MAX_SEGMENT_S and current_len > 0:
                # 在此 turn 前切斷
                raw_segs.append((current_start, t.start, speaker))
                current_start = t.start
                current_len = 0.0
            # 若單一 turn 自身超過 MAX_SEGMENT_S，依固定長度拆分
            if turn_len > MAX_SEGMENT_S:
                pos = t.start
                while pos < t.end:
                    seg_end = min(pos + MAX_SEGMENT_S, t.end)
                    raw_segs.append((pos, seg_end, speaker))
                    pos = seg_end
                current_start = t.end
                current_len = 0.0
            else:
                current_len += turn_len
        # 收尾：剩餘未輸出的部分
        if current_len > 0:
            raw_segs.append((current_start, group_turns[-1].end, speaker))

    raw_segs.sort(key=lambda s: s[0])

    # 步驟三：計算補墊邊界
    segments: list[Segment] = []
    n = len(raw_segs)
    for i, (start, end, speaker) in enumerate(raw_segs):
        prev_end = raw_segs[i - 1][1] if i > 0 else 0.0
        next_start = raw_segs[i + 1][0] if i < n - 1 else duration

        padded_start = max(start - PAD_S, prev_end, 0.0)
        padded_end = min(end + PAD_S, next_start, duration)

        segments.append(
            Segment(
                segment_id=i + 1,
                start=start,
                end=end,
                padded_start=padded_start,
                padded_end=padded_end,
                speaker=speaker,
            )
        )

    return segments


# ── 靜音切分退回路徑 ──────────────────────────────────────────────────────────


def build_segments_from_silence(
    wav_path: Path,
    duration: float,
) -> list[Segment]:
    """說話者辨識失敗時的退回路徑：依靜音切 ≤ MAX_SEGMENT_S 的段落。

    演算法：
    1. 以 ``SILENCE_FRAME_S`` 為 frame 大小，逐 frame 計算 int16 RMS 能量。
    2. 低於 ``SILENCE_RMS_THRESHOLD`` 的 frame 視為靜音。
    3. 貪婪累積：每當累計長度接近 MAX_SEGMENT_S 時，
       在最近的靜音點分割（若無靜音點則強制在 MAX_SEGMENT_S 處分割）。
    4. 全部標記 ``SPEAKER_00``，補墊規則同 ``build_segments_from_turns``。

    使用 stdlib ``wave`` 與 ``array``，不依賴 numpy 或 pydub。

    Args:
        wav_path: 已正規化的 16 kHz mono int16 WAV 路徑。
        duration: 錄音總長（秒），用於補墊截斷。

    Returns:
        segment_id 從 1 開始的 Segment 清單；若音訊極短則可能只有一段。
    """
    with wave.open(str(wav_path), "rb") as wf:
        framerate = wf.getframerate()
        n_frames = wf.getnframes()
        raw = wf.readframes(n_frames)

    samples = array.array("h", raw)
    total_samples = len(samples)
    frame_size = max(1, int(SILENCE_FRAME_S * framerate))

    # 計算各 frame 的 RMS
    silence_frames: list[bool] = []
    for i in range(0, total_samples, frame_size):
        chunk = samples[i : i + frame_size]
        if not chunk:
            break
        rms = math.isqrt(sum(s * s for s in chunk) // len(chunk))
        silence_frames.append(rms < SILENCE_RMS_THRESHOLD)

    max_frames = int(MAX_SEGMENT_S / SILENCE_FRAME_S)

    raw_segs: list[tuple[float, float]] = []
    seg_start_frame = 0
    n_frames_total = len(silence_frames)

    while seg_start_frame < n_frames_total:
        # 此段最遠能到的 frame
        limit_frame = min(seg_start_frame + max_frames, n_frames_total)

        if limit_frame == n_frames_total:
            # 最後一段，直接到末尾
            raw_segs.append((
                seg_start_frame * SILENCE_FRAME_S,
                min(limit_frame * SILENCE_FRAME_S, duration),
            ))
            break

        # 在 [seg_start_frame+1, limit_frame] 範圍內從後往前找靜音切點
        split_frame = None
        for f in range(limit_frame, seg_start_frame, -1):
            if f < n_frames_total and silence_frames[f]:
                split_frame = f
                break

        if split_frame is None or split_frame == seg_start_frame:
            # 無靜音點，強制在 limit_frame 切割
            split_frame = limit_frame

        raw_segs.append((
            seg_start_frame * SILENCE_FRAME_S,
            min(split_frame * SILENCE_FRAME_S, duration),
        ))
        seg_start_frame = split_frame

    # 計算補墊邊界（同 build_segments_from_turns）
    segments: list[Segment] = []
    n = len(raw_segs)
    for i, (start, end) in enumerate(raw_segs):
        prev_end = raw_segs[i - 1][1] if i > 0 else 0.0
        next_start = raw_segs[i + 1][0] if i < n - 1 else duration

        padded_start = max(start - PAD_S, prev_end, 0.0)
        padded_end = min(end + PAD_S, next_start, duration)

        segments.append(
            Segment(
                segment_id=i + 1,
                start=start,
                end=end,
                padded_start=padded_start,
                padded_end=padded_end,
                speaker=FALLBACK_SPEAKER,
            )
        )

    return segments


# ── WAV 切片 Context Manager ──────────────────────────────────────────────────


@contextmanager
def segment_wav_slices(
    wav_path: Path,
    segments: list[Segment],
) -> Iterator[list[tuple[Segment, str]]]:
    """將各 Segment 的補墊片段切到暫存目錄，離開時清除。

    與 ``audio.normalized_audio_wav`` 風格一致：無論是否拋錯都會清除暫存目錄。

    Args:
        wav_path: 已正規化的 16 kHz mono WAV 路徑。
        segments: 要切割的 Segment 清單。

    Yields:
        ``(Segment, wav_slice_path_str)`` tuple 清單；順序與 ``segments`` 相同。
        ``wav_slice_path_str`` 是切割後的 WAV 片段絕對路徑字串。
    """
    tmp_dir = Path(tempfile.mkdtemp(prefix="meeting_segs_"))
    try:
        with wave.open(str(wav_path), "rb") as src:
            framerate = src.getframerate()
            sampwidth = src.getsampwidth()
            nchannels = src.getnchannels()
            n_total = src.getnframes()

            result: list[tuple[Segment, str]] = []
            for seg in segments:
                start_frame = max(0, int(seg.padded_start * framerate))
                end_frame = min(n_total, int(seg.padded_end * framerate))
                n_frames = max(0, end_frame - start_frame)

                out_path = tmp_dir / f"seg_{seg.segment_id:04d}.wav"
                src.setpos(start_frame)
                data = src.readframes(n_frames)

                with wave.open(str(out_path), "wb") as dst:
                    dst.setnchannels(nchannels)
                    dst.setsampwidth(sampwidth)
                    dst.setframerate(framerate)
                    dst.writeframes(data)

                result.append((seg, str(out_path)))

        yield result
    finally:
        # 無論是否拋錯都清除暫存目錄
        import shutil
        shutil.rmtree(tmp_dir, ignore_errors=True)
