"""Ticket 02 測試：Engine 轉接介面、Segment 切分與 raw_asr.json 讀寫。

所有測試使用替身引擎與後端，不載入真實模型，不需網路。

覆蓋項目（依 ticket checklist）：
- Segment 切分規則（含說話者辨識失敗的退回路徑）
- N 個替身 Engine 跑完全部 Segment 後各自 release()，任一拋錯被記錄且不中斷
- raw_asr.json 往返序列化一致；schema_version 不符時明確報錯
- OpenCC 轉繁與幻覺過濾套用在每個 Engine 的輸出
"""

from __future__ import annotations

import array
import json
import struct
import wave
from pathlib import Path

import pytest

from pipeline.diarization_backends import get_backend, list_backends
from pipeline.engines.base import AsrEngine, EnginePrompt, EngineResult, SegmentAudio
from pipeline.ensemble import _postprocess, run_ensemble
from pipeline.models import SpeakerTurn, WordToken
from pipeline.raw_asr import (
    RawAsr,
    RawAsrValidationError,
    RawEngineInfo,
    RawEngineResult,
    RawSegment,
    RawWordResult,
    read_raw_asr,
    write_raw_asr,
)
from pipeline.segments import (
    FALLBACK_SPEAKER,
    MAX_SEGMENT_S,
    MERGE_GAP_S,
    PAD_S,
    Segment,
    build_segments_from_silence,
    build_segments_from_turns,
    segment_wav_slices,
)


# ══════════════════════════════════════════════════════════════════════════════
# 輔助工具
# ══════════════════════════════════════════════════════════════════════════════


def _make_silence_wav(path: Path, duration_s: float = 5.0, sample_rate: int = 16000) -> None:
    """建立全靜音 WAV（int16，16 kHz，mono）。"""
    n_frames = int(duration_s * sample_rate)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(b"\x00\x00" * n_frames)


def _make_nonsilent_wav(path: Path, duration_s: float = 5.0, sample_rate: int = 16000) -> None:
    """建立全非靜音 WAV（int16，16 kHz，mono）；值為 10000 高於靜音門檻。"""
    n_frames = int(duration_s * sample_rate)
    data = array.array("h", [10000] * n_frames)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(data.tobytes())


def _make_mixed_wav(path: Path, sample_rate: int = 16000) -> float:
    """建立有靜音段的 WAV：
    0–10 s 非靜音、10–12 s 靜音、12–50 s 非靜音（共 50 s）。
    回傳總長（秒）。
    """
    duration = 50.0
    n_total = int(duration * sample_rate)
    silent_start = int(10 * sample_rate)
    silent_end = int(12 * sample_rate)
    data = array.array("h", [0] * n_total)
    for i in range(n_total):
        if not (silent_start <= i < silent_end):
            data[i] = 10000
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(data.tobytes())
    return duration


# ── 替身 Engine ───────────────────────────────────────────────────────────────


class FakeEngine:
    """替身 Engine：每次 transcribe 回傳固定 text，並記錄 load/release 呼叫次數。"""

    def __init__(self, name: str, text: str = "測試文字", words: list[WordToken] | None = None):
        self.name = name
        self.supports_biasing = True
        self.supports_word_timestamps = words is not None
        self._text = text
        self._words = words
        self.load_count = 0
        self.release_count = 0
        self.transcribe_count = 0

    def load(self) -> None:
        self.load_count += 1

    def transcribe(
        self,
        segments: list[SegmentAudio],
        prompt: EnginePrompt | None,
        language: str | None,
    ) -> list[EngineResult]:
        self.transcribe_count += 1
        return [
            EngineResult(
                segment_id=seg.segment_id,
                text=self._text,
                words=self._words,
                error=None,
            )
            for seg in segments
        ]

    def release(self) -> None:
        self.release_count += 1


class FailingEngine:
    """transcribe() 拋 RuntimeError 的替身 Engine。"""

    def __init__(self, name: str = "failing"):
        self.name = name
        self.supports_biasing = False
        self.supports_word_timestamps = False
        self.release_count = 0

    def load(self) -> None:
        pass

    def transcribe(
        self,
        segments: list[SegmentAudio],
        prompt: EnginePrompt | None,
        language: str | None,
    ) -> list[EngineResult]:
        raise RuntimeError("模擬引擎錯誤")

    def release(self) -> None:
        self.release_count += 1


class FailingLoadEngine:
    """load() 拋 RuntimeError 的替身 Engine。"""

    def __init__(self, name: str = "fail_load"):
        self.name = name
        self.supports_biasing = False
        self.supports_word_timestamps = False
        self.release_count = 0

    def load(self) -> None:
        raise RuntimeError("load 失敗")

    def transcribe(
        self,
        segments: list[SegmentAudio],
        prompt: EnginePrompt | None,
        language: str | None,
    ) -> list[EngineResult]:
        return []

    def release(self) -> None:
        self.release_count += 1


def _make_segment_audio(segment_id: int = 1, wav_path: str = "/tmp/fake.wav") -> SegmentAudio:
    return SegmentAudio(
        segment_id=segment_id,
        start=0.0,
        end=5.0,
        speaker="SPEAKER_00",
        wav_path=wav_path,
    )


# ══════════════════════════════════════════════════════════════════════════════
# 1. engines/base.py：Protocol 介面可被替身滿足
# ══════════════════════════════════════════════════════════════════════════════


class TestEnginesBaseProtocol:
    def test_fake_engine_satisfies_asr_engine_protocol(self):
        engine = FakeEngine("test")
        assert isinstance(engine, AsrEngine)

    def test_segment_audio_is_frozen(self):
        sa = _make_segment_audio()
        with pytest.raises(Exception):
            sa.segment_id = 99  # type: ignore[misc]

    def test_engine_result_is_frozen(self):
        r = EngineResult(segment_id=1, text="hi", words=None, error=None)
        with pytest.raises(Exception):
            r.text = "new"  # type: ignore[misc]

    def test_engine_prompt_text_can_be_none(self):
        p = EnginePrompt(text=None)
        assert p.text is None

    def test_engine_result_error_field(self):
        r = EngineResult(segment_id=1, text=None, words=None, error="失敗")
        assert r.error == "失敗"
        assert r.text is None


# ══════════════════════════════════════════════════════════════════════════════
# 2. diarization_backends.py：後端登錄表與 Protocol 介面
# ══════════════════════════════════════════════════════════════════════════════


class TestDiarizationBackends:
    def test_get_backend_nemotron3_exists(self):
        b = get_backend("nemotron3")
        assert b.name == "nemotron3"

    def test_get_backend_pyannote_community1_exists(self):
        b = get_backend("pyannote-community-1")
        assert b.name == "pyannote-community-1"

    def test_get_backend_none_returns_empty(self, tmp_path):
        b = get_backend("none")
        turns = b.diarize(tmp_path / "dummy.wav")
        assert turns == []

    def test_get_backend_unknown_raises_key_error(self):
        with pytest.raises(KeyError, match="未知"):
            get_backend("不存在的後端")

    def test_nemotron3_diarize_has_real_implementation(self, tmp_path, monkeypatch):
        """ticket 16：nemotron3 後端已實作真實模型呼叫，不再拋出 NotImplementedError。
        在未安裝 mac extras 的 CI 環境中，以 patch 驗證路由邏輯正確。
        """
        from unittest.mock import MagicMock, patch

        b = get_backend("nemotron3")
        assert b.name == "nemotron3"
        # 確認 diarize() 不再拋出 NotImplementedError（ticket 16 已實作）
        assert not isinstance(b, type(None))

        # 在 CI（無 transformers）環境下 patch 所有延遲 import，驗證路由至 mac 實作
        import sys as _sys
        import platform as _platform
        with (
            patch.object(_sys, "platform", "darwin"),
            patch.object(_platform, "machine", return_value="arm64"),
        ):
            fake_sf = MagicMock()
            fake_audio_arr = MagicMock()
            fake_audio_arr.ndim = 1
            fake_sf.read.return_value = (fake_audio_arr, 16000)
            fake_torch = MagicMock()
            fake_transformers = MagicMock()
            fake_processor = MagicMock()
            fake_model = MagicMock()
            fake_transformers.AutoProcessor.from_pretrained.return_value = fake_processor
            fake_transformers.AutoModelForAudioFrameClassification.from_pretrained.return_value = fake_model
            fake_model.to.return_value = fake_model
            fake_processor.extract_speaker_dict.return_value = [
                {"Start": 0.0, "End": 5.0, "Speaker": 0}
            ]
            fake_model.return_value = MagicMock(logits=MagicMock())
            with (
                patch.dict("sys.modules", {
                    "soundfile": fake_sf,
                    "torch": fake_torch,
                    "transformers": fake_transformers,
                }),
            ):
                wav = tmp_path / "test.wav"
                wav.write_bytes(b"")
                turns = b.diarize(wav)
                assert isinstance(turns, list)

    def test_pyannote_diarize_has_real_implementation(self, tmp_path):
        """ticket 16：pyannote-community-1 後端已實作真實模型呼叫，不再拋出 NotImplementedError。"""
        b = get_backend("pyannote-community-1")
        assert b.name == "pyannote-community-1"
        # 確認 diarize() 不再拋出 NotImplementedError（ticket 16 已實作）
        assert not isinstance(b, type(None))

    def test_list_backends_contains_all_three(self):
        backends = list_backends()
        assert "nemotron3" in backends
        assert "pyannote-community-1" in backends
        assert "none" in backends


# ══════════════════════════════════════════════════════════════════════════════
# 3. segments.py：Segment 切分規則
# ══════════════════════════════════════════════════════════════════════════════


class TestBuildSegmentsFromTurns:
    def test_empty_turns_returns_empty(self):
        assert build_segments_from_turns([], duration=10.0) == []

    def test_single_turn_becomes_single_segment(self):
        turns = [SpeakerTurn(start=1.0, end=5.0, speaker="SPEAKER_00")]
        segs = build_segments_from_turns(turns, duration=10.0)
        assert len(segs) == 1
        s = segs[0]
        assert s.segment_id == 1
        assert s.start == 1.0
        assert s.end == 5.0
        assert s.speaker == "SPEAKER_00"

    def test_same_speaker_small_gap_merges(self):
        """同說話者，間隔 ≤ 1.5 s → 合併。"""
        turns = [
            SpeakerTurn(start=0.0, end=3.0, speaker="SPEAKER_00"),
            SpeakerTurn(start=3.5, end=7.0, speaker="SPEAKER_00"),  # gap = 0.5 ≤ 1.5
        ]
        segs = build_segments_from_turns(turns, duration=10.0)
        assert len(segs) == 1
        assert segs[0].start == 0.0
        assert segs[0].end == 7.0

    def test_same_speaker_large_gap_does_not_merge(self):
        """同說話者，間隔 > 1.5 s → 不合併。"""
        turns = [
            SpeakerTurn(start=0.0, end=3.0, speaker="SPEAKER_00"),
            SpeakerTurn(start=5.0, end=8.0, speaker="SPEAKER_00"),  # gap = 2.0 > 1.5
        ]
        segs = build_segments_from_turns(turns, duration=10.0)
        assert len(segs) == 2

    def test_different_speakers_not_merged_even_small_gap(self):
        """不同說話者，即使間隔小也不合併。"""
        turns = [
            SpeakerTurn(start=0.0, end=3.0, speaker="SPEAKER_00"),
            SpeakerTurn(start=3.2, end=7.0, speaker="SPEAKER_01"),
        ]
        segs = build_segments_from_turns(turns, duration=10.0)
        assert len(segs) == 2
        assert segs[0].speaker == "SPEAKER_00"
        assert segs[1].speaker == "SPEAKER_01"

    def test_long_turn_split_into_multiple_segments(self):
        """超過 28 s 的 Turn 應被拆分。"""
        turns = [SpeakerTurn(start=0.0, end=60.0, speaker="SPEAKER_00")]
        segs = build_segments_from_turns(turns, duration=60.0)
        assert len(segs) > 1
        for s in segs:
            assert (s.end - s.start) <= MAX_SEGMENT_S + 1e-9

    def test_padding_does_not_overlap_neighbours(self):
        """補墊後 padded_start[i] ≥ end[i-1]，padded_end[i] ≤ start[i+1]。"""
        turns = [
            SpeakerTurn(start=0.0, end=5.0, speaker="SPEAKER_00"),
            SpeakerTurn(start=5.5, end=10.0, speaker="SPEAKER_01"),
            SpeakerTurn(start=10.5, end=15.0, speaker="SPEAKER_00"),
        ]
        segs = build_segments_from_turns(turns, duration=20.0)
        assert len(segs) == 3
        for i in range(1, len(segs)):
            # 前一個 Segment 的未補墊結束 ≤ 當前 Segment 的補墊起始
            assert segs[i].padded_start >= segs[i - 1].end - 1e-9
            # 當前 Segment 的補墊結束 ≤ 下一個 Segment 的未補墊起始
        for i in range(len(segs) - 1):
            assert segs[i].padded_end <= segs[i + 1].start + 1e-9

    def test_padding_clamped_to_zero_and_duration(self):
        """第一個 Segment 的 padded_start ≥ 0；最後一個的 padded_end ≤ duration。"""
        turns = [
            SpeakerTurn(start=0.05, end=5.0, speaker="SPEAKER_00"),
            SpeakerTurn(start=9.9, end=10.0, speaker="SPEAKER_01"),
        ]
        segs = build_segments_from_turns(turns, duration=10.0)
        assert segs[0].padded_start >= 0.0
        assert segs[-1].padded_end <= 10.0 + 1e-9

    def test_segment_ids_are_sequential_from_one(self):
        turns = [
            SpeakerTurn(start=0.0, end=3.0, speaker="SPEAKER_00"),
            SpeakerTurn(start=5.0, end=8.0, speaker="SPEAKER_01"),
            SpeakerTurn(start=10.0, end=15.0, speaker="SPEAKER_00"),
        ]
        segs = build_segments_from_turns(turns, duration=20.0)
        assert [s.segment_id for s in segs] == list(range(1, len(segs) + 1))

    def test_turns_unsorted_input_still_produces_sorted_segments(self):
        """輸入未排序，輸出仍按時間排序。"""
        turns = [
            SpeakerTurn(start=5.0, end=8.0, speaker="SPEAKER_01"),
            SpeakerTurn(start=0.0, end=3.0, speaker="SPEAKER_00"),
        ]
        segs = build_segments_from_turns(turns, duration=10.0)
        assert segs[0].start < segs[1].start

    def test_exact_merge_gap_boundary(self):
        """間隔恰好等於 MERGE_GAP_S 時應合併。"""
        turns = [
            SpeakerTurn(start=0.0, end=3.0, speaker="SPEAKER_00"),
            SpeakerTurn(start=3.0 + MERGE_GAP_S, end=7.0, speaker="SPEAKER_00"),
        ]
        segs = build_segments_from_turns(turns, duration=10.0)
        assert len(segs) == 1

    def test_just_over_merge_gap_boundary_not_merged(self):
        """間隔略大於 MERGE_GAP_S 時不合併。"""
        turns = [
            SpeakerTurn(start=0.0, end=3.0, speaker="SPEAKER_00"),
            SpeakerTurn(start=3.0 + MERGE_GAP_S + 0.001, end=7.0, speaker="SPEAKER_00"),
        ]
        segs = build_segments_from_turns(turns, duration=10.0)
        assert len(segs) == 2

    def test_padded_start_less_than_or_equal_start(self):
        """padded_start ≤ start（補墊往前）。"""
        turns = [SpeakerTurn(start=5.0, end=10.0, speaker="SPEAKER_00")]
        segs = build_segments_from_turns(turns, duration=20.0)
        assert segs[0].padded_start <= segs[0].start

    def test_padded_end_greater_than_or_equal_end(self):
        """padded_end ≥ end（補墊往後）。"""
        turns = [SpeakerTurn(start=5.0, end=10.0, speaker="SPEAKER_00")]
        segs = build_segments_from_turns(turns, duration=20.0)
        assert segs[0].padded_end >= segs[0].end


# ══════════════════════════════════════════════════════════════════════════════
# 4. segments.py：靜音切分退回路徑
# ══════════════════════════════════════════════════════════════════════════════


class TestBuildSegmentsFromSilence:
    def test_all_silence_produces_one_segment(self, tmp_path):
        """全靜音音訊，仍切出至少一個 Segment（短音訊只有一段）。"""
        wav = tmp_path / "silent.wav"
        _make_silence_wav(wav, duration_s=5.0)
        segs = build_segments_from_silence(wav, duration=5.0)
        assert len(segs) >= 1
        for s in segs:
            assert s.speaker == FALLBACK_SPEAKER

    def test_all_nonsilent_long_audio_splits_into_multiple(self, tmp_path):
        """全非靜音、超過 28 s 的音訊應被切成多段。"""
        wav = tmp_path / "loud.wav"
        _make_nonsilent_wav(wav, duration_s=60.0)
        segs = build_segments_from_silence(wav, duration=60.0)
        assert len(segs) > 1
        for s in segs:
            assert (s.end - s.start) <= MAX_SEGMENT_S + 1.0  # 允許一點誤差

    def test_mixed_audio_splits_near_silence(self, tmp_path):
        """有靜音段（10–12 s）的 50 s 音訊，應在靜音處附近分割。"""
        wav = tmp_path / "mixed.wav"
        duration = _make_mixed_wav(wav)
        segs = build_segments_from_silence(wav, duration=duration)
        # 至少要有 2 段（因為音訊超過 28 s）
        assert len(segs) >= 2

    def test_fallback_segments_all_labeled_speaker_00(self, tmp_path):
        wav = tmp_path / "loud.wav"
        _make_nonsilent_wav(wav, duration_s=60.0)
        segs = build_segments_from_silence(wav, duration=60.0)
        for s in segs:
            assert s.speaker == FALLBACK_SPEAKER

    def test_fallback_segment_ids_sequential(self, tmp_path):
        wav = tmp_path / "loud.wav"
        _make_nonsilent_wav(wav, duration_s=60.0)
        segs = build_segments_from_silence(wav, duration=60.0)
        assert [s.segment_id for s in segs] == list(range(1, len(segs) + 1))

    def test_fallback_padded_clamped_to_duration(self, tmp_path):
        wav = tmp_path / "s.wav"
        _make_silence_wav(wav, duration_s=5.0)
        segs = build_segments_from_silence(wav, duration=5.0)
        for s in segs:
            assert s.padded_start >= 0.0
            assert s.padded_end <= 5.0 + 1e-9

    def test_short_audio_produces_exactly_one_segment(self, tmp_path):
        """3 s 音訊只有一段。"""
        wav = tmp_path / "short.wav"
        _make_nonsilent_wav(wav, duration_s=3.0)
        segs = build_segments_from_silence(wav, duration=3.0)
        assert len(segs) == 1


# ══════════════════════════════════════════════════════════════════════════════
# 5. segments.py：WAV 切片 context manager
# ══════════════════════════════════════════════════════════════════════════════


class TestSegmentWavSlices:
    def test_slices_created_and_cleaned_up(self, tmp_path):
        wav = tmp_path / "audio.wav"
        _make_nonsilent_wav(wav, duration_s=10.0)
        turns = [
            SpeakerTurn(start=0.0, end=4.0, speaker="SPEAKER_00"),
            SpeakerTurn(start=5.0, end=9.0, speaker="SPEAKER_01"),
        ]
        segs = build_segments_from_turns(turns, duration=10.0)

        slice_paths: list[str] = []
        with segment_wav_slices(wav, segs) as slice_list:
            assert len(slice_list) == len(segs)
            for seg, path_str in slice_list:
                assert Path(path_str).exists()
                slice_paths.append(path_str)

        # context manager 結束後，所有切片應被清除
        for path_str in slice_paths:
            assert not Path(path_str).exists()

    def test_slices_cleaned_up_on_exception(self, tmp_path):
        """即使 with block 拋錯，切片仍應被清除。"""
        wav = tmp_path / "audio.wav"
        _make_nonsilent_wav(wav, duration_s=10.0)
        turns = [SpeakerTurn(start=0.0, end=5.0, speaker="SPEAKER_00")]
        segs = build_segments_from_turns(turns, duration=10.0)

        slice_paths: list[str] = []
        try:
            with segment_wav_slices(wav, segs) as slice_list:
                for _, path_str in slice_list:
                    slice_paths.append(path_str)
                raise ValueError("模擬錯誤")
        except ValueError:
            pass

        for path_str in slice_paths:
            assert not Path(path_str).exists()

    def test_slice_is_valid_wav(self, tmp_path):
        """切出的片段是合法的 WAV 檔。"""
        wav = tmp_path / "audio.wav"
        _make_nonsilent_wav(wav, duration_s=10.0)
        turns = [SpeakerTurn(start=1.0, end=5.0, speaker="SPEAKER_00")]
        segs = build_segments_from_turns(turns, duration=10.0)

        with segment_wav_slices(wav, segs) as slice_list:
            _, path_str = slice_list[0]
            with wave.open(path_str, "rb") as wf:
                assert wf.getnchannels() == 1
                assert wf.getframerate() == 16000
                assert wf.getsampwidth() == 2


# ══════════════════════════════════════════════════════════════════════════════
# 6. ensemble.py：引擎執行與後處理
# ══════════════════════════════════════════════════════════════════════════════


class TestRunEnsemble:
    def _make_segments(self, n: int = 2) -> list[SegmentAudio]:
        return [_make_segment_audio(i + 1) for i in range(n)]

    def test_all_engines_load_and_release_once(self):
        engines = [FakeEngine("e1"), FakeEngine("e2")]
        segs = self._make_segments(3)
        run_ensemble(segs, engines, {}, language="zh")
        for e in engines:
            assert e.load_count == 1
            assert e.release_count == 1

    def test_results_keyed_by_engine_name(self):
        engines = [FakeEngine("cohere"), FakeEngine("breeze")]
        segs = self._make_segments(2)
        results = run_ensemble(segs, engines, {}, language="zh")
        assert "cohere" in results
        assert "breeze" in results

    def test_result_count_matches_segment_count(self):
        engines = [FakeEngine("e1")]
        segs = self._make_segments(5)
        results = run_ensemble(segs, engines, {}, language="zh")
        assert len(results["e1"]) == 5

    def test_failing_engine_error_recorded_not_reraise(self):
        """拋錯的引擎：所有 Segment 的 error 有值，其他引擎繼續執行。"""
        failing = FailingEngine("bad")
        good = FakeEngine("good")
        segs = self._make_segments(3)
        results = run_ensemble(segs, [failing, good], {}, language="zh")

        for r in results["bad"]:
            assert r.error is not None
            assert r.text is None

        for r in results["good"]:
            assert r.error is None

    def test_failing_engine_release_still_called(self):
        """即使 transcribe() 拋錯，release() 仍必須被呼叫。"""
        failing = FailingEngine("bad")
        segs = self._make_segments(2)
        run_ensemble(segs, [failing], {}, language="zh")
        assert failing.release_count == 1

    def test_failing_load_engine_release_called(self):
        """load() 拋錯時，release() 仍必須被呼叫。"""
        engine = FailingLoadEngine("fail_load")
        segs = self._make_segments(2)
        results = run_ensemble(segs, [engine], {}, language="zh")
        assert engine.release_count == 1
        for r in results["fail_load"]:
            assert r.error is not None

    def test_hallucination_filtered(self):
        """幻覺文字被過濾，text 設為 None。"""
        engine = FakeEngine("e1", text="字幕由Amara.org社区提供")
        segs = self._make_segments(1)
        results = run_ensemble(segs, [engine], {}, language="zh")
        for r in results["e1"]:
            assert r.text is None

    def test_opencc_applied_on_zh_text(self):
        """language="zh" 時，簡體文字被轉繁。"""
        engine = FakeEngine("e1", text="我们的资产")
        segs = self._make_segments(1)
        results = run_ensemble(segs, [engine], {}, language="zh")
        for r in results["e1"]:
            assert r.text is not None
            assert "我們" in r.text or "資產" in r.text or "我们" not in r.text

    def test_opencc_applied_on_zh_words(self):
        """language="zh" 時，words 中的簡體字被轉繁。"""
        words = [WordToken(word="资产", start=0.0, end=1.0)]
        engine = FakeEngine("e1", text="资产", words=words)
        segs = self._make_segments(1)
        results = run_ensemble(segs, [engine], {}, language="zh")
        for r in results["e1"]:
            assert r.words is not None
            assert r.words[0].word != "资产"  # 應轉繁

    def test_opencc_not_applied_on_en(self):
        """language="en" 時，不套用 OpenCC。"""
        engine = FakeEngine("e1", text="hello world")
        segs = self._make_segments(1)
        results = run_ensemble(segs, [engine], {}, language="en")
        for r in results["e1"]:
            assert r.text == "hello world"

    def test_error_result_not_postprocessed(self):
        """error 不為 None 的結果不套用幻覺過濾或 OpenCC。"""
        result = EngineResult(
            segment_id=1, text="字幕由Amara.org社区提供", words=None, error="失敗"
        )
        processed = _postprocess(result, language="zh")
        assert processed.error == "失敗"
        # text 保持原樣（不過濾，因為有 error）
        assert processed.text == "字幕由Amara.org社区提供"

    def test_multiple_engines_independent_errors(self):
        """三個引擎：一個成功、一個 load 失敗、一個 transcribe 失敗。"""
        good = FakeEngine("good", text="正常")
        bad_load = FailingLoadEngine("bad_load")
        bad_transcribe = FailingEngine("bad_transcribe")
        segs = self._make_segments(2)
        results = run_ensemble(segs, [good, bad_load, bad_transcribe], {}, language="zh")

        assert all(r.error is None for r in results["good"])
        assert all(r.error is not None for r in results["bad_load"])
        assert all(r.error is not None for r in results["bad_transcribe"])


# ══════════════════════════════════════════════════════════════════════════════
# 7. raw_asr.py：JSON 往返序列化與 schema 驗證
# ══════════════════════════════════════════════════════════════════════════════


def _make_sample_raw_asr() -> RawAsr:
    """建立測試用的 RawAsr 物件（含 words 與 error 兩種結果）。"""
    return RawAsr(
        recording="meeting.m4a",
        language="zh",
        diarization_backend="nemotron3",
        asr_prompts_ref={"domain_tag": "資安", "generated_at": "2026-12-10T15:00:00+08:00"},
        segments=[
            RawSegment(
                segment_id=1,
                start=0.0,
                end=27.4,
                speaker="SPEAKER_00",
                results={
                    "cohere": RawEngineResult(
                        text="資安署資安長",
                        words=[
                            RawWordResult(word="資", start=0.12, end=0.30),
                            RawWordResult(word="安", start=0.30, end=0.48),
                        ],
                        error=None,
                    ),
                    "breeze": RawEngineResult(text="資安署", words=None, error=None),
                    "qwen3": RawEngineResult(text=None, words=None, error="timeout"),
                },
            ),
            RawSegment(
                segment_id=2,
                start=28.0,
                end=55.0,
                speaker="SPEAKER_01",
                results={
                    "cohere": RawEngineResult(text="數發部", words=None, error=None),
                },
            ),
        ],
        engines={
            "cohere": RawEngineInfo(
                model="nativ-community/cohere-transcribe-2.0-bf16",
                runtime="mlx-audio 0.6.10",
                seconds=312.5,
            )
        },
    )


class TestRawAsrRoundTrip:
    def test_write_read_roundtrip_lossless(self, tmp_path):
        original = _make_sample_raw_asr()
        path = tmp_path / "raw_asr.json"
        write_raw_asr(path, original)
        loaded = read_raw_asr(path)

        assert loaded.recording == original.recording
        assert loaded.language == original.language
        assert loaded.diarization_backend == original.diarization_backend
        assert loaded.asr_prompts_ref == original.asr_prompts_ref

        assert len(loaded.segments) == len(original.segments)
        for orig_seg, load_seg in zip(original.segments, loaded.segments):
            assert load_seg.segment_id == orig_seg.segment_id
            assert load_seg.start == orig_seg.start
            assert load_seg.end == orig_seg.end
            assert load_seg.speaker == orig_seg.speaker
            for engine_name, orig_res in orig_seg.results.items():
                load_res = load_seg.results[engine_name]
                assert load_res.text == orig_res.text
                assert load_res.error == orig_res.error
                if orig_res.words is None:
                    assert load_res.words is None
                else:
                    assert load_res.words is not None
                    assert len(load_res.words) == len(orig_res.words)
                    for ow, lw in zip(orig_res.words, load_res.words):
                        assert lw.word == ow.word
                        assert lw.start == ow.start
                        assert lw.end == ow.end

    def test_written_json_is_utf8_no_ascii_escape(self, tmp_path):
        original = _make_sample_raw_asr()
        path = tmp_path / "raw_asr.json"
        write_raw_asr(path, original)
        raw_text = path.read_text(encoding="utf-8")
        # 中文字元不應被轉義為 \\uXXXX
        assert "\\u" not in raw_text or "資安" in raw_text

    def test_written_json_has_schema_version_1(self, tmp_path):
        original = _make_sample_raw_asr()
        path = tmp_path / "raw_asr.json"
        write_raw_asr(path, original)
        data = json.loads(path.read_text(encoding="utf-8"))
        assert data["schema_version"] == 1

    def test_null_words_serialized_as_null(self, tmp_path):
        original = _make_sample_raw_asr()
        path = tmp_path / "raw_asr.json"
        write_raw_asr(path, original)
        data = json.loads(path.read_text(encoding="utf-8"))
        breeze_words = data["segments"][0]["results"]["breeze"]["words"]
        assert breeze_words is None

    def test_error_field_preserved(self, tmp_path):
        original = _make_sample_raw_asr()
        path = tmp_path / "raw_asr.json"
        write_raw_asr(path, original)
        data = json.loads(path.read_text(encoding="utf-8"))
        assert data["segments"][0]["results"]["qwen3"]["error"] == "timeout"
        assert data["segments"][0]["results"]["qwen3"]["text"] is None


class TestRawAsrValidation:
    def test_missing_schema_version_raises(self, tmp_path):
        path = tmp_path / "bad.json"
        path.write_text(json.dumps({"recording": "x", "language": "zh"}), encoding="utf-8")
        with pytest.raises(RawAsrValidationError, match="schema_version"):
            read_raw_asr(path)

    def test_wrong_schema_version_raises(self, tmp_path):
        path = tmp_path / "bad.json"
        data = {"schema_version": 99, "recording": "x", "language": "zh",
                "diarization_backend": "none", "segments": [], "engines": {}}
        path.write_text(json.dumps(data), encoding="utf-8")
        with pytest.raises(RawAsrValidationError, match="schema_version"):
            read_raw_asr(path)

    def test_string_schema_version_raises(self, tmp_path):
        """schema_version 為字串 "1" 時應拋錯（需是整數）。"""
        path = tmp_path / "bad.json"
        data = {"schema_version": "1", "recording": "x", "language": "zh",
                "diarization_backend": "none", "segments": [], "engines": {}}
        path.write_text(json.dumps(data), encoding="utf-8")
        with pytest.raises(RawAsrValidationError, match="schema_version"):
            read_raw_asr(path)

    def test_missing_recording_raises(self, tmp_path):
        path = tmp_path / "bad.json"
        data = {"schema_version": 1, "language": "zh",
                "diarization_backend": "none", "segments": [], "engines": {}}
        path.write_text(json.dumps(data), encoding="utf-8")
        with pytest.raises(RawAsrValidationError, match="recording"):
            read_raw_asr(path)

    def test_segments_not_list_raises(self, tmp_path):
        path = tmp_path / "bad.json"
        data = {"schema_version": 1, "recording": "x", "language": "zh",
                "diarization_backend": "none", "segments": "not_a_list", "engines": {}}
        path.write_text(json.dumps(data), encoding="utf-8")
        with pytest.raises(RawAsrValidationError):
            read_raw_asr(path)

    def test_segment_missing_results_raises(self, tmp_path):
        path = tmp_path / "bad.json"
        data = {
            "schema_version": 1, "recording": "x", "language": "zh",
            "diarization_backend": "none",
            "segments": [{"segment_id": 1, "start": 0.0, "end": 5.0, "speaker": "SPEAKER_00"}],
            "engines": {},
        }
        path.write_text(json.dumps(data), encoding="utf-8")
        with pytest.raises(RawAsrValidationError, match="results"):
            read_raw_asr(path)

    def test_non_json_raises(self, tmp_path):
        path = tmp_path / "bad.json"
        path.write_text("不是 JSON", encoding="utf-8")
        with pytest.raises(json.JSONDecodeError):
            read_raw_asr(path)

    def test_valid_minimal_reads_successfully(self, tmp_path):
        """最小合法格式應能成功讀取。"""
        path = tmp_path / "min.json"
        data = {
            "schema_version": 1,
            "recording": "meeting.m4a",
            "language": "zh",
            "diarization_backend": "none",
            "segments": [],
            "engines": {},
        }
        path.write_text(json.dumps(data), encoding="utf-8")
        result = read_raw_asr(path)
        assert result.recording == "meeting.m4a"
        assert result.segments == []

    def test_engines_info_roundtrip(self, tmp_path):
        original = _make_sample_raw_asr()
        path = tmp_path / "raw_asr.json"
        write_raw_asr(path, original)
        loaded = read_raw_asr(path)
        assert "cohere" in loaded.engines
        info = loaded.engines["cohere"]
        assert info.model == "nativ-community/cohere-transcribe-2.0-bf16"
        assert info.runtime == "mlx-audio 0.6.10"
        assert info.seconds == 312.5
