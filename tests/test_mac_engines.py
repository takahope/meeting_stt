"""Mac MLX 引擎單元測試（ticket 16）。

以 Mock 替代重型 import（mlx_audio、mlx_whisper、qwen3_asr_mlx），
可在未安裝 mac extras 的環境（CI / 普通 venv）中執行。
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch


# ── 登錄表測試 ─────────────────────────────────────────────────────────────────


class TestMacEngineRegistry:
    """pipeline.engines.mac 登錄表與引擎實例化。"""

    def test_get_engine_mac_cohere_attributes(self):
        from pipeline.engines.mac import get_engine
        engine = get_engine("cohere", platform="mac")
        assert engine.name == "cohere"
        assert engine.supports_biasing is False
        assert engine.supports_word_timestamps is True

    def test_get_engine_mac_breeze_attributes(self):
        from pipeline.engines.mac import get_engine
        engine = get_engine("breeze", platform="mac")
        assert engine.name == "breeze"
        assert engine.supports_biasing is True
        assert engine.supports_word_timestamps is True

    def test_get_engine_mac_qwen3_attributes(self):
        from pipeline.engines.mac import get_engine
        engine = get_engine("qwen3", platform="mac")
        assert engine.name == "qwen3"
        assert engine.supports_biasing is True
        assert engine.supports_word_timestamps is False

    def test_get_engine_mac_whisper_attributes(self):
        from pipeline.engines.mac import get_engine
        engine = get_engine("whisper", platform="mac")
        assert engine.name == "whisper"
        assert engine.supports_biasing is True
        assert engine.supports_word_timestamps is True

    def test_get_engine_unknown_raises_key_error(self):
        import pytest
        from pipeline.engines.mac import get_engine
        with pytest.raises(KeyError, match="未知"):
            get_engine("不存在", platform="mac")

    def test_unified_get_engine_mac_explicit(self):
        """pipeline.engines.get_engine 也能接受 platform='mac'。"""
        from pipeline.engines import get_engine
        engine = get_engine("cohere", platform="mac")
        assert engine.name == "cohere"


# ── CohereMacEngine ────────────────────────────────────────────────────────────


class TestCohereMacEngine:
    """CohereMacEngine 轉錄邏輯（Mock mlx_audio）。"""

    def _make_fake_result(self, text: str = "今天", words: list | None = None):
        """建立假 mlx-audio STTOutput 物件。"""
        if words is None:
            words = [
                {"word": "今", "text": "今", "start": 0.0, "end": 0.24},
                {"word": "天", "text": "天", "start": 0.24, "end": 0.48},
            ]
        fake = MagicMock()
        fake.text = text
        fake.segments = [{"text": text, "words": words}]
        return fake

    def test_transcribe_returns_text_and_char_level_words(self, tmp_path: Path):
        from pipeline.engines.base import EnginePrompt, SegmentAudio
        from pipeline.engines.mac.cohere import CohereMacEngine

        engine = CohereMacEngine()
        engine._model = MagicMock()
        engine._model.generate.return_value = self._make_fake_result()

        seg = SegmentAudio(segment_id=1, start=0.0, end=1.0, speaker="SPEAKER_00", wav_path=str(tmp_path / "s.wav"))
        results = engine.transcribe([seg], None, "zh")

        assert len(results) == 1
        r = results[0]
        assert r.segment_id == 1
        assert r.text == "今天"
        assert r.words is not None
        assert r.words[0].word == "今"
        assert r.error is None

    def test_transcribe_ignores_prompt(self, tmp_path: Path):
        """cohere 不支援詞彙偏置，prompt 被忽略（無 AssertionError）。"""
        from pipeline.engines.base import EnginePrompt, SegmentAudio
        from pipeline.engines.mac.cohere import CohereMacEngine

        engine = CohereMacEngine()
        engine._model = MagicMock()
        engine._model.generate.return_value = self._make_fake_result()
        seg = SegmentAudio(segment_id=1, start=0.0, end=1.0, speaker="SPEAKER_00", wav_path=str(tmp_path / "s.wav"))
        engine.transcribe([seg], EnginePrompt(text="詞彙偏置"), "zh")
        # 只要不拋錯即可

    def test_transcribe_captures_error(self, tmp_path: Path):
        from pipeline.engines.base import SegmentAudio
        from pipeline.engines.mac.cohere import CohereMacEngine

        engine = CohereMacEngine()
        engine._model = MagicMock()
        engine._model.generate.side_effect = RuntimeError("OOM")
        seg = SegmentAudio(segment_id=1, start=0.0, end=1.0, speaker="SPEAKER_00", wav_path=str(tmp_path / "s.wav"))
        results = engine.transcribe([seg], None, "zh")

        assert results[0].error == "OOM"
        assert results[0].text is None

    def test_release_clears_model(self):
        from pipeline.engines.mac.cohere import CohereMacEngine
        engine = CohereMacEngine()
        engine._model = object()
        with patch("gc.collect"):
            engine.release()
        assert engine._model is None


# ── BreezeMacEngine ────────────────────────────────────────────────────────────


class TestBreezeMacEngine:
    """BreezeMacEngine 轉錄邏輯（Mock mlx_whisper）。"""

    def test_transcribe_uses_prompt_as_initial_prompt(self, tmp_path: Path):
        from pipeline.engines.base import EnginePrompt, SegmentAudio
        from pipeline.engines.mac.breeze import BreezeMacEngine

        fake_result = {
            "segments": [{"text": "資安署", "words": [{"word": "資安署", "start": 0.0, "end": 0.5}]}]
        }
        engine = BreezeMacEngine()
        seg = SegmentAudio(segment_id=1, start=0.0, end=1.0, speaker="SPEAKER_00", wav_path=str(tmp_path / "s.wav"))
        prompt = EnginePrompt(text="資安署、數發部、共契、GCB")

        with patch("mlx_whisper.transcribe", return_value=fake_result) as mock_t:
            results = engine.transcribe([seg], prompt, "zh")

        _, kwargs = mock_t.call_args
        assert kwargs.get("initial_prompt") == "資安署、數發部、共契、GCB"
        assert results[0].text == "資安署"

    def test_transcribe_uses_default_prompt_when_none(self, tmp_path: Path):
        from pipeline.engines.base import SegmentAudio
        from pipeline.engines.mac.breeze import BreezeMacEngine

        engine = BreezeMacEngine()
        seg = SegmentAudio(segment_id=1, start=0.0, end=1.0, speaker="SPEAKER_00", wav_path=str(tmp_path / "s.wav"))

        with patch("mlx_whisper.transcribe", return_value={"segments": []}) as mock_t:
            engine.transcribe([seg], None, "zh")

        _, kwargs = mock_t.call_args
        assert kwargs.get("initial_prompt") is not None
        assert isinstance(kwargs["initial_prompt"], str)

    def test_transcribe_captures_error(self, tmp_path: Path):
        from pipeline.engines.base import SegmentAudio
        from pipeline.engines.mac.breeze import BreezeMacEngine

        engine = BreezeMacEngine()
        seg = SegmentAudio(segment_id=1, start=0.0, end=1.0, speaker="SPEAKER_00", wav_path=str(tmp_path / "s.wav"))

        with patch("mlx_whisper.transcribe", side_effect=RuntimeError("模型失敗")):
            results = engine.transcribe([seg], None, "zh")

        assert results[0].error == "模型失敗"


# ── Qwen3MacEngine ─────────────────────────────────────────────────────────────


class TestQwen3MacEngine:
    """Qwen3MacEngine 轉錄邏輯（Mock qwen3_asr_mlx）。"""

    def test_transcribe_returns_text_no_words(self, tmp_path: Path):
        from pipeline.engines.base import SegmentAudio
        from pipeline.engines.mac.qwen3 import Qwen3MacEngine

        engine = Qwen3MacEngine()
        engine._model = MagicMock()
        engine._model.transcribe.return_value = MagicMock(text="GCB稽核員")

        seg = SegmentAudio(segment_id=1, start=0.0, end=1.0, speaker="SPEAKER_00", wav_path=str(tmp_path / "s.wav"))
        results = engine.transcribe([seg], None, "zh")

        assert results[0].text == "GCB稽核員"
        assert results[0].words is None
        assert results[0].error is None

    def test_transcribe_passes_context_from_prompt(self, tmp_path: Path):
        from pipeline.engines.base import EnginePrompt, SegmentAudio
        from pipeline.engines.mac.qwen3 import Qwen3MacEngine

        engine = Qwen3MacEngine()
        engine._model = MagicMock()
        engine._model.transcribe.return_value = MagicMock(text="test")

        seg = SegmentAudio(segment_id=1, start=0.0, end=1.0, speaker="SPEAKER_00", wav_path=str(tmp_path / "s.wav"))
        engine.transcribe([seg], EnginePrompt(text="專有名詞：資安署"), "zh")

        _, kwargs = engine._model.transcribe.call_args
        assert kwargs.get("context") == "專有名詞：資安署"

    def test_transcribe_uses_default_context_when_none(self, tmp_path: Path):
        from pipeline.engines.base import SegmentAudio
        from pipeline.engines.mac.qwen3 import Qwen3MacEngine, DEFAULT_CONTEXT

        engine = Qwen3MacEngine()
        engine._model = MagicMock()
        engine._model.transcribe.return_value = MagicMock(text="x")

        seg = SegmentAudio(segment_id=1, start=0.0, end=1.0, speaker="SPEAKER_00", wav_path=str(tmp_path / "s.wav"))
        engine.transcribe([seg], None, "zh")

        _, kwargs = engine._model.transcribe.call_args
        assert kwargs.get("context") == DEFAULT_CONTEXT

    def test_release_clears_model(self):
        from pipeline.engines.mac.qwen3 import Qwen3MacEngine
        engine = Qwen3MacEngine()
        engine._model = object()
        with patch("gc.collect"):
            engine.release()
        assert engine._model is None


# ── WhisperMacEngine ───────────────────────────────────────────────────────────


class TestWhisperMacEngine:
    """WhisperMacEngine 轉錄邏輯（Mock mlx_whisper）。"""

    def test_transcribe_basic(self, tmp_path: Path):
        from pipeline.engines.base import SegmentAudio
        from pipeline.engines.mac.whisper import WhisperMacEngine

        fake_result = {
            "segments": [{"text": "今天的會議", "words": [
                {"word": "今天", "start": 0.0, "end": 0.5},
                {"word": "的", "start": 0.5, "end": 0.6},
            ]}]
        }
        engine = WhisperMacEngine()
        seg = SegmentAudio(segment_id=1, start=0.0, end=2.0, speaker="SPEAKER_00", wav_path=str(tmp_path / "s.wav"))

        with patch("mlx_whisper.transcribe", return_value=fake_result):
            results = engine.transcribe([seg], None, "zh")

        assert results[0].text == "今天的會議"
        assert results[0].words is not None
        assert results[0].words[0].word == "今天"

    def test_transcribe_uses_prompt(self, tmp_path: Path):
        from pipeline.engines.base import EnginePrompt, SegmentAudio
        from pipeline.engines.mac.whisper import WhisperMacEngine

        engine = WhisperMacEngine()
        seg = SegmentAudio(segment_id=1, start=0.0, end=2.0, speaker="SPEAKER_00", wav_path=str(tmp_path / "s.wav"))
        prompt = EnginePrompt(text="ISMS資安")

        with patch("mlx_whisper.transcribe", return_value={"segments": []}) as mock_t:
            engine.transcribe([seg], prompt, "zh")

        _, kwargs = mock_t.call_args
        assert kwargs.get("initial_prompt") == "ISMS資安"


# ── ensemble 子程序路徑 ─────────────────────────────────────────────────────────


class TestEnsembleConcurrency:
    """run_ensemble engine_concurrency > 1 路徑（Mock 子程序）。"""

    def test_concurrency_1_runs_sequentially(self, tmp_path: Path):
        """engine_concurrency=1 時走依序路徑，不起子程序。"""
        from pipeline.engines.base import EnginePrompt, EngineResult, SegmentAudio
        from pipeline.ensemble import run_ensemble

        # 建立 Mock 引擎
        fake_engine = MagicMock()
        fake_engine.name = "fake"
        fake_engine.transcribe.return_value = [
            EngineResult(segment_id=1, text="測試", words=None, error=None)
        ]

        seg = SegmentAudio(segment_id=1, start=0.0, end=1.0, speaker="SPEAKER_00", wav_path=str(tmp_path / "s.wav"))
        results = run_ensemble([seg], [fake_engine], {}, "zh", engine_concurrency=1)

        assert "fake" in results
        fake_engine.load.assert_called_once()
        fake_engine.transcribe.assert_called_once()
        fake_engine.release.assert_called_once()

    def test_concurrency_1_with_single_engine_no_subprocess(self, tmp_path: Path):
        """單一引擎時即使 concurrency > 1 也不必走並行路徑。"""
        from pipeline.engines.base import EngineResult, SegmentAudio
        from pipeline.ensemble import run_ensemble

        fake_engine = MagicMock()
        fake_engine.name = "fake"
        fake_engine.transcribe.return_value = [
            EngineResult(segment_id=1, text="x", words=None, error=None)
        ]

        seg = SegmentAudio(segment_id=1, start=0.0, end=1.0, speaker="SPEAKER_00", wav_path=str(tmp_path / "s.wav"))
        # 單引擎 → 不走並行（即使 concurrency=3）
        results = run_ensemble([seg], [fake_engine], {}, "zh", engine_concurrency=3)
        assert "fake" in results
