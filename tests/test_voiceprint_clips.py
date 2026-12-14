"""Ticket 61：乾淨語音片段擷取器（anti-overlap、短語過濾與靜音裁切）測試。"""

from __future__ import annotations

import array
import math
import wave
from contextlib import contextmanager
from pathlib import Path

import pytest

from pipeline.models import SpeakerTurn


def _write_pcm_wav(
    path: Path,
    segments: list[tuple[float, int]],
    sample_rate: int = 16000,
) -> Path:
    """依 (duration_sec, amplitude) 清單寫入 16 kHz mono s16le WAV。amplitude=0 表靜音。"""
    samples = array.array("h")
    for dur_sec, amp in segments:
        n = int(round(dur_sec * sample_rate))
        if amp == 0:
            samples.extend([0] * n)
        else:
            for i in range(n):
                val = int(amp * math.sin(2.0 * math.pi * 440.0 * i / sample_rate))
                samples.append(val)
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(samples.tobytes())
    return path


def _read_wav_duration_and_rms(path: Path) -> tuple[int, int, int, float, float]:
    with wave.open(str(path), "rb") as wf:
        sr = wf.getframerate()
        ch = wf.getnchannels()
        sw = wf.getsampwidth()
        n = wf.getnframes()
        raw = wf.readframes(n)
    arr = array.array("h", raw)
    rms = math.sqrt(sum(s * s for s in arr) / len(arr)) if arr else 0.0
    return sr, ch, sw, n / sr, rms


def test_extract_clean_clip_removes_overlaps_short_fragments_and_silence(
    tmp_path: Path,
) -> None:
    from pipeline.voiceprint.clips import extract_clean_clip_for_speaker

    # 時間軸設計（總長 12s）：
    # [0, 3): 靜音（即使被標成 SPEAKER_00 也應被濾掉）
    # [3, 6): 語音 amp=8000（SPEAKER_00 獨享 3s）
    # [6, 8): 語音 amp=8000（SPEAKER_00 與 SPEAKER_01 重疊 → 必須裁除）
    # [8, 9): 語音 amp=8000（SPEAKER_00 剩 1.0s < 1.5s → 應被濾除）
    # [9, 12): 語音 amp=12000（SPEAKER_00 獨享 3s）
    wav_path = _write_pcm_wav(
        tmp_path / "meeting.wav",
        [(3.0, 0), (3.0, 8000), (2.0, 8000), (1.0, 8000), (3.0, 12000)],
    )
    turns = [
        SpeakerTurn(start=0.0, end=3.0, speaker="SPEAKER_00"),
        SpeakerTurn(start=3.0, end=9.0, speaker="SPEAKER_00"),
        SpeakerTurn(start=6.0, end=8.0, speaker="SPEAKER_01"),
        SpeakerTurn(start=9.0, end=12.0, speaker="SPEAKER_00"),
    ]
    out_wav = tmp_path / "clean_spk0.wav"
    dur = extract_clean_clip_for_speaker(wav_path, "SPEAKER_00", turns, out_wav)

    # 應保留 [3, 6) 與 [9, 12) 共 6.0 秒（不含 0-3s 靜音、6-8s 重疊、8-9s 短碎片段）
    assert dur == pytest.approx(6.0, abs=0.05)
    assert out_wav.is_file()
    sr, ch, sw, actual_dur, rms = _read_wav_duration_and_rms(out_wav)
    assert (sr, ch, sw) == (16000, 1, 2)
    assert actual_dur == pytest.approx(6.0, abs=0.05)
    assert rms > 1000


def test_extract_clean_clip_caps_concatenation_at_20_seconds(tmp_path: Path) -> None:
    from pipeline.voiceprint.clips import extract_clean_clip_for_speaker

    wav_path = _write_pcm_wav(tmp_path / "long.wav", [(30.0, 10000)])
    turns = [
        SpeakerTurn(start=0.0, end=12.0, speaker="SPEAKER_00"),
        SpeakerTurn(start=13.0, end=28.0, speaker="SPEAKER_00"),
    ]
    out_wav = tmp_path / "capped.wav"
    dur = extract_clean_clip_for_speaker(wav_path, "SPEAKER_00", turns, out_wav)

    assert 3.0 <= dur <= 20.0
    assert dur == pytest.approx(20.0, abs=0.05)
    _, _, _, actual_dur, _ = _read_wav_duration_and_rms(out_wav)
    assert actual_dur == pytest.approx(20.0, abs=0.05)


def test_extract_clean_clip_rejects_when_remaining_clean_speech_under_2_sec(
    tmp_path: Path,
) -> None:
    from pipeline.voiceprint.clips import (
        InsufficientCleanSpeechError,
        extract_clean_clip_for_speaker,
    )

    # 全部重疊或 < 1.5s 碎片（兩段各 1.0s，皆 < 1.5s）
    wav_path = _write_pcm_wav(tmp_path / "overlap.wav", [(6.0, 10000)])
    turns = [
        SpeakerTurn(start=0.0, end=4.0, speaker="SPEAKER_00"),
        SpeakerTurn(start=1.0, end=3.0, speaker="SPEAKER_01"),  # 切出 [0,1)=1s 與 [3,4)=1s
    ]
    out_wav = tmp_path / "should_not_exist.wav"
    with pytest.raises(InsufficientCleanSpeechError, match="過短|重疊"):
        extract_clean_clip_for_speaker(wav_path, "SPEAKER_00", turns, out_wav)
    assert not out_wav.exists()


def test_extract_clean_clip_rejects_single_1_8s_turn_under_2s_total(
    tmp_path: Path,
) -> None:
    from pipeline.voiceprint.clips import (
        InsufficientCleanSpeechError,
        extract_clean_clip_for_speaker,
    )

    wav_path = _write_pcm_wav(tmp_path / "short.wav", [(1.8, 10000)])
    turns = [SpeakerTurn(start=0.0, end=1.8, speaker="SPEAKER_00")]
    out_wav = tmp_path / "short_out.wav"
    with pytest.raises(InsufficientCleanSpeechError, match="不足 2 秒|過短"):
        extract_clean_clip_for_speaker(wav_path, "SPEAKER_00", turns, out_wav)
    assert not out_wav.exists()


def test_extract_clean_clip_from_upload_trims_silence_and_caps_20s(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from pipeline.voiceprint import clips as clips_mod

    # 構造 2s 靜音 + 2.5s 語音 + 2s 長靜音 + 3.0s 語音 + 2s 靜音
    src_wav = _write_pcm_wav(
        tmp_path / "upload.wav",
        [(2.0, 0), (2.5, 9000), (2.0, 0), (3.0, 9000), (2.0, 0)],
    )

    @contextmanager
    def _fake_norm(path: Path):
        yield path

    monkeypatch.setattr(clips_mod, "normalized_audio_wav", _fake_norm)

    out_wav = tmp_path / "clean_upload.wav"
    dur = clips_mod.extract_clean_clip_from_upload(src_wav, out_wav)

    assert dur == pytest.approx(5.5, abs=0.1)
    sr, ch, sw, actual_dur, rms = _read_wav_duration_and_rms(out_wav)
    assert (sr, ch, sw) == (16000, 1, 2)
    assert actual_dur == pytest.approx(5.5, abs=0.1)
    assert rms > 1000


def test_extract_clean_clip_from_upload_rejects_short_speech_after_trim(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from pipeline.voiceprint import clips as clips_mod

    # 3s 靜音 + 1.2s 語音 + 3s 靜音 → 裁掉靜音後僅 1.2s < 2.0s
    src_wav = _write_pcm_wav(
        tmp_path / "short_upload.wav",
        [(3.0, 0), (1.2, 9000), (3.0, 0)],
    )

    @contextmanager
    def _fake_norm(path: Path):
        yield path

    monkeypatch.setattr(clips_mod, "normalized_audio_wav", _fake_norm)

    out_wav = tmp_path / "reject.wav"
    with pytest.raises(clips_mod.InsufficientCleanSpeechError, match="不足 2 秒"):
        clips_mod.extract_clean_clip_from_upload(src_wav, out_wav)
    assert not out_wav.exists()
