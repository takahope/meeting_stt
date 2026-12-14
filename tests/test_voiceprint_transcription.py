"""Ticket 62：轉錄協調層（run_transcription / transcribe_recording）聲紋回呼串接測試。"""

from __future__ import annotations

import json
import math
import struct
import wave
from pathlib import Path
from typing import Any

import pytest

from pipeline.engines.base import EngineResult
from pipeline.models import SpeakerTurn, WordToken


def _write_sine_wav(path: Path, duration_sec: float = 3.0, freq: float = 440.0) -> Path:
    sr = 16000
    n = int(round(duration_sec * sr))
    samples = [int(8000 * math.sin(2.0 * math.pi * freq * i / sr)) for i in range(n)]
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(struct.pack(f"<{n}h", *samples))
    return path


class _DummyEngine:
    name = "cohere"
    _model_id = "dummy-cohere"

    def transcribe_segments(self, segments, prompts, language, **kwargs):
        return [
            EngineResult(
                segment_id=s.segment_id,
                text="測試內容",
                words=[WordToken(word="測試", start=s.start, end=s.end)],
                error=None,
            )
            for s in segments
        ]


def test_run_transcription_invokes_on_diarized_with_native_embeddings(
    tmp_path: Path,
) -> None:
    """後端支援 diarize_with_embeddings 時，on_diarized 收到存在中的 WAV、turns 與原生向量。"""
    from pipeline.transcription import run_transcription

    audio_path = _write_sine_wav(tmp_path / "meet.wav", duration_sec=3.0)
    out_dir = tmp_path / "out"

    class _PyannoteLikeBackend:
        name = "pyannote-community-1"

        def diarize(self, wav_path: Path, num_speakers: int | None = None):
            raise AssertionError("應優先呼叫 diarize_with_embeddings")

        def diarize_with_embeddings(self, wav_path: Path, num_speakers: int | None = None):
            assert wav_path.is_file()
            return (
                [SpeakerTurn(speaker="SPEAKER_00", start=0.0, end=2.8)],
                {"SPEAKER_00": [1.0, 0.0, 0.0]},
            )

    seen: list[dict[str, Any]] = []

    def _on_diarized(wav_path: Path, turns, native_embeddings) -> None:
        seen.append(
            {
                "wav_exists": wav_path.is_file(),
                "wav_suffix": wav_path.suffix,
                "turns": list(turns),
                "native_embeddings": dict(native_embeddings),
            }
        )

    raw_path = run_transcription(
        audio_path=audio_path,
        engine_list=[_DummyEngine()],
        backend=_PyannoteLikeBackend(),
        language="zh",
        output_dir=out_dir,
        on_diarized=_on_diarized,
    )

    assert raw_path.is_file()
    assert len(seen) == 1
    assert seen[0]["wav_exists"] is True
    assert seen[0]["wav_suffix"] == ".wav"
    assert len(seen[0]["turns"]) == 1
    assert seen[0]["native_embeddings"] == {"SPEAKER_00": [1.0, 0.0, 0.0]}


def test_run_transcription_compat_with_legacy_backend_and_skips_none_or_empty(
    tmp_path: Path,
) -> None:
    """只實作 diarize() 的測試替身可無縫相容；none 或空 turns 不觸發 on_diarized。"""
    from pipeline.transcription import run_transcription

    audio_path = _write_sine_wav(tmp_path / "meet.wav", duration_sec=2.5)

    class _LegacyBackend:
        name = "nemotron3"

        def diarize(self, wav_path: Path, num_speakers: int | None = None):
            return [SpeakerTurn(speaker="SPEAKER_00", start=0.0, end=2.2)]

    seen: list[dict[str, Any]] = []
    run_transcription(
        audio_path=audio_path,
        engine_list=[_DummyEngine()],
        backend=_LegacyBackend(),
        output_dir=tmp_path / "out1",
        on_diarized=lambda w, t, e: seen.append({"turns": t, "embs": e}),
    )
    assert len(seen) == 1
    assert seen[0]["embs"] == {}

    class _NoneLikeBackend:
        name = "none"

        def diarize(self, wav_path: Path, num_speakers: int | None = None):
            return []

    seen_none: list[Any] = []
    run_transcription(
        audio_path=audio_path,
        engine_list=[_DummyEngine()],
        backend=_NoneLikeBackend(),
        output_dir=tmp_path / "out2",
        on_diarized=lambda w, t, e: seen_none.append((w, t, e)),
    )
    assert seen_none == []


def test_run_transcription_isolates_on_diarized_errors(tmp_path: Path) -> None:
    """on_diarized 拋出例外時不可中斷轉錄流程，raw_asr.json 須正常產出。"""
    from pipeline.transcription import run_transcription

    audio_path = _write_sine_wav(tmp_path / "meet.wav", duration_sec=2.5)

    class _Backend:
        name = "nemotron3"

        def diarize(self, wav_path: Path, num_speakers: int | None = None):
            return [SpeakerTurn(speaker="SPEAKER_00", start=0.0, end=2.2)]

    def _boom(wav_path: Path, turns, native_embeddings) -> None:
        raise RuntimeError("模擬聲紋異常")

    raw_path = run_transcription(
        audio_path=audio_path,
        engine_list=[_DummyEngine()],
        backend=_Backend(),
        output_dir=tmp_path / "out",
        on_diarized=_boom,
    )
    assert raw_path.is_file()
    data = json.loads(raw_path.read_text(encoding="utf-8"))
    assert len(data["segments"]) == 1


def test_transcribe_recording_forwards_on_diarized(tmp_path: Path, monkeypatch) -> None:
    """transcribe_recording 支援並轉傳 on_diarized 給 run_transcription。"""
    import pipeline.transcription as tr

    seen: dict[str, Any] = {}
    cb = lambda wav, turns, embs: None

    def _fake(**kw):
        seen.update(kw)
        return tmp_path / "out" / "a_raw_asr.json"

    monkeypatch.setattr(tr, "run_transcription", _fake)
    tr.transcribe_recording(
        tmp_path / "a.wav",
        output_dir=tmp_path / "out",
        engines=["cohere"],
        diarization="nemotron3",
        on_diarized=cb,
    )
    assert seen["on_diarized"] is cb
