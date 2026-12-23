"""Ticket 61：雙向量抽取器（CAM++ ONNX）與 pyannote 4.2 原生向量適配測試。"""

from __future__ import annotations

import array
import math
import subprocess
import sys
import types
import wave
from pathlib import Path

import pytest


def _write_test_wav(path: Path, duration_s: float = 2.0, freq: float = 440.0) -> Path:
    sr = 16000
    n = int(round(duration_s * sr))
    samples = array.array(
        "h",
        [int(10000 * math.sin(2.0 * math.pi * freq * i / sr)) for i in range(n)],
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(samples.tobytes())
    return path


# ── l2_normalize 與 cosine_similarity ────────────────────────────────────────


def test_l2_normalize_and_cosine_similarity() -> None:
    from pipeline.voiceprint.extractor import cosine_similarity, l2_normalize

    normed = l2_normalize([3.0, 4.0, 0.0])
    assert normed == pytest.approx([0.6, 0.8, 0.0], abs=1e-6)
    assert cosine_similarity(normed, [6.0, 8.0, 0.0]) == pytest.approx(1.0, abs=1e-6)
    assert cosine_similarity([1.0, 0.0], [0.0, 1.0]) == pytest.approx(0.0, abs=1e-6)
    assert cosine_similarity([1.0, 0.0], [-1.0, 0.0]) == pytest.approx(-1.0, abs=1e-6)

    with pytest.raises(ValueError, match="零"):
        l2_normalize([0.0, 0.0, 0.0])
    with pytest.raises(ValueError, match="維度"):
        cosine_similarity([1.0, 0.0], [1.0, 0.0, 0.0])


# ── CampplusOnnxExtractor 假 session 單元測試 ───────────────────────────────


def test_campplus_extractor_lazy_imports_and_cpu_onnx_pipeline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    np = pytest.importorskip("numpy")
    # 先移除已載入之目標重型模組，確認 import extractor 本身不會觸發重型 import
    for mod_name in ("kaldi_native_fbank", "onnxruntime", "torch", "pyannote"):
        monkeypatch.delitem(sys.modules, mod_name, raising=False)

    from pipeline.voiceprint.extractor import (
        CAMPPLUS_EMBEDDING_DIM,
        CAMPPLUS_HF_REPO_ID,
        CAMPPLUS_MODEL_NAME,
        CAMPPLUS_ONNX_FILENAME,
        CampplusOnnxExtractor,
        VoiceprintExtractor,
    )

    assert "kaldi_native_fbank" not in sys.modules
    assert "onnxruntime" not in sys.modules

    recorded: dict[str, object] = {}

    # 假 kaldi_native_fbank
    class _FakeFrameOpts:
        dither: float = 1.0
        snip_edges: bool = False
        samp_freq: int = 0

    class _FakeMelOpts:
        num_bins: int = 0

    class _FakeFbankOptions:
        def __init__(self) -> None:
            self.frame_opts = _FakeFrameOpts()
            self.mel_opts = _FakeMelOpts()

    class _FakeOnlineFbank:
        def __init__(self, opts: _FakeFbankOptions) -> None:
            recorded["fbank_opts"] = opts
            self._frames: list[np.ndarray] = []

        def accept_waveform(self, sr: int, waveform: object) -> None:
            recorded["accept_sr"] = sr
            # 模擬 5 個有非零均值的 80 維 frame，驗證 CMVN 減均值確實發生
            base = np.arange(80, dtype=np.float32)
            self._frames = [base + float(i) for i in range(5)]

        def input_finished(self) -> None:
            recorded["input_finished"] = True

        @property
        def num_frames_ready(self) -> int:
            return len(self._frames)

        def get_frame(self, idx: int) -> np.ndarray:
            return self._frames[idx]

    fake_knf = types.ModuleType("kaldi_native_fbank")
    fake_knf.FbankOptions = _FakeFbankOptions  # type: ignore[attr-defined]
    fake_knf.OnlineFbank = _FakeOnlineFbank  # type: ignore[attr-defined]

    # 假 onnxruntime
    class _FakeSession:
        def __init__(self, path: str, providers: list[str] | None = None) -> None:
            recorded["session_path"] = path
            recorded["providers"] = providers

        def get_inputs(self):
            return [types.SimpleNamespace(name="feats")]

        def run(self, output_names, feeds):
            arr = feeds["feats"]
            recorded["input_shape"] = arr.shape
            recorded["input_dtype"] = arr.dtype
            recorded["input_mean_abs_max"] = float(np.max(np.abs(arr.mean(axis=1))))
            raw_emb = np.arange(1, 193, dtype=np.float32).reshape(1, 192)
            return [raw_emb]

    fake_ort = types.ModuleType("onnxruntime")
    fake_ort.InferenceSession = _FakeSession  # type: ignore[attr-defined]

    # 假 huggingface_hub
    fake_onnx_file = tmp_path / "campplus.onnx"
    fake_onnx_file.write_bytes(b"fake-onnx")
    fake_hf = types.ModuleType("huggingface_hub")

    def _fake_download(*, repo_id: str, filename: str) -> str:
        recorded["hf_repo_id"] = repo_id
        recorded["hf_filename"] = filename
        return str(fake_onnx_file)

    fake_hf.hf_hub_download = _fake_download  # type: ignore[attr-defined]

    monkeypatch.setitem(sys.modules, "kaldi_native_fbank", fake_knf)
    monkeypatch.setitem(sys.modules, "onnxruntime", fake_ort)
    monkeypatch.setitem(sys.modules, "huggingface_hub", fake_hf)

    extractor = CampplusOnnxExtractor()
    assert isinstance(extractor, VoiceprintExtractor)
    assert extractor.model_name == CAMPPLUS_MODEL_NAME
    assert extractor.embedding_dim == CAMPPLUS_EMBEDDING_DIM

    wav_path = _write_test_wav(tmp_path / "speech.wav", duration_s=2.0)
    vec = extractor.extract(wav_path)

    assert recorded["hf_repo_id"] == CAMPPLUS_HF_REPO_ID
    assert recorded["hf_filename"] == CAMPPLUS_ONNX_FILENAME
    opts = recorded["fbank_opts"]
    assert opts.frame_opts.samp_freq == 16000  # type: ignore[attr-defined]
    assert opts.frame_opts.dither == 0.0  # type: ignore[attr-defined]
    assert opts.frame_opts.snip_edges is True  # type: ignore[attr-defined]
    assert opts.mel_opts.num_bins == 80  # type: ignore[attr-defined]
    assert recorded["providers"] == ["CPUExecutionProvider"]
    assert recorded["input_shape"] == (1, 5, 80)
    assert recorded["input_dtype"] == np.float32
    assert recorded["input_mean_abs_max"] < 1e-5
    assert len(vec) == 192
    assert math.sqrt(sum(v * v for v in vec)) == pytest.approx(1.0, abs=1e-5)


# ── pyannote 4.2 DiarizeOutput / Annotation 與 speechbrain 防護 ───────────────


class _FakeSegment:
    def __init__(self, start: float, end: float) -> None:
        self.start = start
        self.end = end


class _FakeAnnotation:
    def __init__(self, tracks: list[tuple[float, float, str]], label_order: list[str] | None = None) -> None:
        self._tracks = tracks
        self._label_order = label_order

    def itertracks(self, *, yield_label: bool = False):
        for s, e, spk in self._tracks:
            if yield_label:
                yield _FakeSegment(s, e), None, spk
            else:
                yield _FakeSegment(s, e)

    def labels(self) -> list[str]:
        if self._label_order is not None:
            return list(self._label_order)
        return sorted({spk for _, _, spk in self._tracks})


def test_pyannote_backend_guards_missing_torchaudio_list_audio_backends_and_maps_diarize_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import platform
    np = pytest.importorskip("numpy")
    from pipeline.diarization_backends import get_backend, run_diarization_with_embeddings

    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(platform, "machine", lambda: "arm64")

    # 構造缺少 list_audio_backends 的假 torchaudio（模擬 torchaudio 2.11+ 與殘留 speechbrain 衝突）
    fake_torchaudio = types.ModuleType("torchaudio")

    class _FakeTorch:
        @staticmethod
        def device(name: str):
            return name

        class mps:
            @staticmethod
            def empty_cache():
                pass

    # 假 pyannote.audio：匯入或 from_pretrained 時會檢查 torchaudio.list_audio_backends()
    class _FakePipeline:
        @classmethod
        def from_pretrained(cls, model_id: str, token=None):
            # 模擬 speechbrain import chain 呼叫 torchaudio.list_audio_backends()
            backends = fake_torchaudio.list_audio_backends()  # type: ignore[attr-defined]
            assert isinstance(backends, list) and len(backends) > 0
            return cls()

        def to(self, dev):
            return self

        def __call__(self, wav: str, **kwargs):
            ann = _FakeAnnotation(
                [(2.0, 5.0, "SPEAKER_01"), (0.0, 2.0, "SPEAKER_00")],
                label_order=["SPEAKER_01", "SPEAKER_00"],
            )
            # 依照 labels() 順序（SPEAKER_01 在前、SPEAKER_00 在後）回傳未正規化向量
            embs = np.array(
                [
                    [0.0, 3.0, 4.0],   # SPEAKER_01 → [0, 0.6, 0.8]
                    [5.0, 0.0, 0.0],   # SPEAKER_00 → [1, 0, 0]
                ],
                dtype=np.float32,
            )
            return types.SimpleNamespace(
                speaker_diarization=ann,
                exclusive_speaker_diarization=ann,
                speaker_embeddings=embs,
            )

    fake_pyannote = types.ModuleType("pyannote")
    fake_pyannote_audio = types.ModuleType("pyannote.audio")

    def _getattr_pipeline(name: str):
        if name == "Pipeline":
            # 模擬在 import pyannote.audio.Pipeline 時即觸發 speechbrain 檢查
            if not hasattr(fake_torchaudio, "list_audio_backends"):
                raise AttributeError("module 'torchaudio' has no attribute 'list_audio_backends'")
            return _FakePipeline
        raise AttributeError(name)

    fake_pyannote_audio.__getattr__ = _getattr_pipeline  # type: ignore[attr-defined]
    fake_pyannote.audio = fake_pyannote_audio  # type: ignore[attr-defined]

    monkeypatch.setitem(sys.modules, "torchaudio", fake_torchaudio)
    monkeypatch.setitem(sys.modules, "torch", _FakeTorch)
    monkeypatch.setitem(sys.modules, "pyannote", fake_pyannote)
    monkeypatch.setitem(sys.modules, "pyannote.audio", fake_pyannote_audio)

    wav = _write_test_wav(tmp_path / "m.wav", duration_s=1.0)
    backend = get_backend("pyannote-community-1")

    turns, embs_by_label = run_diarization_with_embeddings(backend, wav)
    assert [(t.speaker, t.start, t.end) for t in turns] == [
        ("SPEAKER_00", 0.0, 2.0),
        ("SPEAKER_01", 2.0, 5.0),
    ]
    assert set(embs_by_label.keys()) == {"SPEAKER_00", "SPEAKER_01"}
    assert embs_by_label["SPEAKER_01"] == pytest.approx([0.0, 0.6, 0.8], abs=1e-6)
    assert embs_by_label["SPEAKER_00"] == pytest.approx([1.0, 0.0, 0.0], abs=1e-6)

    # 舊 diarize() 簽章與回傳型別完全向後相容
    turns_only = backend.diarize(wav)
    assert turns_only == turns


def test_pyannote_backend_supports_legacy_annotation_without_embeddings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import platform
    from pipeline.diarization_backends import get_backend

    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(platform, "machine", lambda: "arm64")

    class _FakeTorch:
        @staticmethod
        def device(name: str):
            return name

        class mps:
            @staticmethod
            def empty_cache():
                pass

    class _LegacyPipeline:
        @classmethod
        def from_pretrained(cls, model_id: str, token=None):
            return cls()

        def to(self, dev):
            return self

        def __call__(self, wav: str, **kwargs):
            return _FakeAnnotation([(1.0, 3.0, "SPEAKER_00")])

    fake_torchaudio = types.ModuleType("torchaudio")
    fake_torchaudio.list_audio_backends = lambda: ["soundfile"]  # type: ignore[attr-defined]
    fake_pyannote = types.ModuleType("pyannote")
    fake_pyannote_audio = types.ModuleType("pyannote.audio")
    fake_pyannote_audio.Pipeline = _LegacyPipeline  # type: ignore[attr-defined]
    fake_pyannote.audio = fake_pyannote_audio  # type: ignore[attr-defined]

    monkeypatch.setitem(sys.modules, "torchaudio", fake_torchaudio)
    monkeypatch.setitem(sys.modules, "torch", _FakeTorch)
    monkeypatch.setitem(sys.modules, "pyannote", fake_pyannote)
    monkeypatch.setitem(sys.modules, "pyannote.audio", fake_pyannote_audio)

    wav = _write_test_wav(tmp_path / "legacy.wav", duration_s=1.0)
    backend = get_backend("pyannote-community-1")
    turns, embs = backend.diarize_with_embeddings(wav)  # type: ignore[attr-defined]
    assert len(turns) == 1
    assert turns[0].speaker == "SPEAKER_00"
    assert embs == {}
    assert backend.diarize(wav) == turns


@pytest.mark.parametrize("backend_key", ["pyannote-community-1", "pyannote-community-1-cuda"])
@pytest.mark.parametrize("channels", [1, 2])
def test_pyannote_backends_pass_soundfile_waveform_dict(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    backend_key: str,
    channels: int,
) -> None:
    import platform
    np = pytest.importorskip("numpy")
    sf = pytest.importorskip("soundfile")
    torch = pytest.importorskip("torch")
    from pipeline.diarization_backends import get_backend

    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(platform, "machine", lambda: "arm64")

    sr = 16000
    n_samples = 1600
    data = np.zeros((n_samples, channels), dtype=np.float32)
    data[:, 0] = 0.25
    if channels == 2:
        data[:, 1] = -0.25
    wav = tmp_path / f"ch{channels}.wav"
    sf.write(str(wav), data, sr)

    received: list[object] = []

    class _RecordingPipeline:
        @classmethod
        def from_pretrained(cls, model_id: str, token=None):
            return cls()

        def to(self, dev):
            return self

        def __call__(self, audio_input, **kwargs):
            received.append(audio_input)
            ann = _FakeAnnotation([(0.0, 1.0, "SPEAKER_00")], label_order=["SPEAKER_00"])
            embs = np.array([[3.0, 4.0]], dtype=np.float32)
            return types.SimpleNamespace(speaker_diarization=ann, speaker_embeddings=embs)

    fake_torchaudio = types.ModuleType("torchaudio")
    fake_torchaudio.list_audio_backends = lambda: ["soundfile"]  # type: ignore[attr-defined]
    fake_pyannote = types.ModuleType("pyannote")
    fake_pyannote_audio = types.ModuleType("pyannote.audio")
    fake_pyannote_audio.Pipeline = _RecordingPipeline  # type: ignore[attr-defined]
    fake_pyannote.audio = fake_pyannote_audio  # type: ignore[attr-defined]

    monkeypatch.setitem(sys.modules, "torchaudio", fake_torchaudio)
    monkeypatch.setitem(sys.modules, "pyannote", fake_pyannote)
    monkeypatch.setitem(sys.modules, "pyannote.audio", fake_pyannote_audio)

    # 避免 macOS 無 CUDA 或 MPS 環境在測試中實際搬移裝置或觸發沙盒內 Metal segfault
    monkeypatch.setattr(_RecordingPipeline, "to", lambda self, dev: self)
    monkeypatch.setattr(torch.cuda, "is_available", lambda: False)
    if hasattr(torch, "mps"):
        monkeypatch.setattr(torch.mps, "empty_cache", lambda: None)

    backend = get_backend(backend_key)
    turns, embs = backend.diarize_with_embeddings(wav)  # type: ignore[attr-defined]

    assert len(received) == 1
    audio_in = received[0]
    assert isinstance(audio_in, dict)
    assert audio_in["sample_rate"] == sr
    waveform = audio_in["waveform"]
    assert isinstance(waveform, torch.Tensor)
    assert waveform.dtype == torch.float32
    assert waveform.shape == (channels, n_samples)
    assert waveform.is_contiguous()
    assert float(waveform[0, 0]) == pytest.approx(0.25, abs=1e-3)
    if channels == 2:
        assert float(waveform[1, 0]) == pytest.approx(-0.25, abs=1e-3)

    assert [(t.speaker, t.start, t.end) for t in turns] == [("SPEAKER_00", 0.0, 1.0)]
    assert embs["SPEAKER_00"] == pytest.approx([0.6, 0.8], abs=1e-6)


@pytest.mark.parametrize("backend_key", ["pyannote-community-1", "pyannote-community-1-cuda"])
def test_pyannote_backends_fallback_to_wav_path_when_soundfile_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    backend_key: str,
) -> None:
    import logging
    import platform
    np = pytest.importorskip("numpy")
    sf = pytest.importorskip("soundfile")
    torch = pytest.importorskip("torch")
    from pipeline.diarization_backends import get_backend

    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(platform, "machine", lambda: "arm64")

    def _boom(*args, **kwargs):
        raise RuntimeError("soundfile read failed")

    monkeypatch.setattr(sf, "read", _boom)

    received: list[object] = []

    class _FallbackPipeline:
        @classmethod
        def from_pretrained(cls, model_id: str, token=None):
            return cls()

        def to(self, dev):
            return self

        def __call__(self, audio_input, **kwargs):
            received.append(audio_input)
            ann = _FakeAnnotation([(0.5, 2.0, "SPEAKER_00")], label_order=["SPEAKER_00"])
            embs = np.array([[0.0, 5.0]], dtype=np.float32)
            return types.SimpleNamespace(speaker_diarization=ann, speaker_embeddings=embs)

    fake_torchaudio = types.ModuleType("torchaudio")
    fake_torchaudio.list_audio_backends = lambda: ["soundfile"]  # type: ignore[attr-defined]
    fake_pyannote = types.ModuleType("pyannote")
    fake_pyannote_audio = types.ModuleType("pyannote.audio")
    fake_pyannote_audio.Pipeline = _FallbackPipeline  # type: ignore[attr-defined]
    fake_pyannote.audio = fake_pyannote_audio  # type: ignore[attr-defined]

    monkeypatch.setitem(sys.modules, "torchaudio", fake_torchaudio)
    monkeypatch.setitem(sys.modules, "pyannote", fake_pyannote)
    monkeypatch.setitem(sys.modules, "pyannote.audio", fake_pyannote_audio)
    monkeypatch.setattr(torch.cuda, "is_available", lambda: False)
    if hasattr(torch, "mps"):
        monkeypatch.setattr(torch.mps, "empty_cache", lambda: None)

    wav = _write_test_wav(tmp_path / "fallback.wav", duration_s=1.0)
    backend = get_backend(backend_key)
    with caplog.at_level(logging.WARNING, logger="pipeline.diarization_backends"):
        turns, embs = backend.diarize_with_embeddings(wav)  # type: ignore[attr-defined]

    assert received == [str(wav)]
    assert any(
        rec.levelno == logging.WARNING and "soundfile read failed" in rec.getMessage()
        for rec in caplog.records
    ), caplog.records
    assert [(t.speaker, t.start, t.end) for t in turns] == [("SPEAKER_00", 0.5, 2.0)]
    assert embs["SPEAKER_00"] == pytest.approx([0.0, 1.0], abs=1e-6)


# ── @pytest.mark.mac 實機 CAM++ ONNX 192 維推論冒煙測試 ─────────────────────────


@pytest.mark.mac
def test_campplus_onnx_real_inference_smoke(tmp_path: Path) -> None:
    if sys.platform != "darwin":
        pytest.skip("Mac 實機測試僅於 macOS 執行")
    pytest.importorskip("onnxruntime")
    pytest.importorskip("kaldi_native_fbank")
    pytest.importorskip("huggingface_hub")

    from pipeline.voiceprint.extractor import CampplusOnnxExtractor, cosine_similarity

    # 若本機有 say + ffmpeg，以不同語者聲音合成比較同一人相似度大於不同人
    wav_a1 = tmp_path / "a1.wav"
    wav_a2 = tmp_path / "a2.wav"
    wav_b = tmp_path / "b.wav"
    try:
        for dst, voice, text in [
            (wav_a1, "Meijia", "今天討論資安防護與聲紋辨識系統設計。"),
            (wav_a2, "Meijia", "明天上午十點進行系統整合驗收會議。"),
            (wav_b, "Tingting", "請確認各單位專案時程與交付項目明細。"),
        ]:
            aiff = dst.with_suffix(".aiff")
            subprocess.run(["say", "-v", voice, "-o", str(aiff), text], check=True, capture_output=True)
            subprocess.run(
                ["ffmpeg", "-y", "-i", str(aiff), "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", str(dst)],
                check=True,
                capture_output=True,
            )
    except Exception:
        _write_test_wav(wav_a1, duration_s=3.0, freq=220.0)
        _write_test_wav(wav_a2, duration_s=3.0, freq=220.0)
        _write_test_wav(wav_b, duration_s=3.0, freq=660.0)

    extractor = CampplusOnnxExtractor()
    emb_a1 = extractor.extract(wav_a1)
    emb_a2 = extractor.extract(wav_a2)
    emb_b = extractor.extract(wav_b)

    assert len(emb_a1) == 192
    assert math.sqrt(sum(v * v for v in emb_a1)) == pytest.approx(1.0, abs=1e-4)
    sim_same = cosine_similarity(emb_a1, emb_a2)
    sim_diff = cosine_similarity(emb_a1, emb_b)
    assert sim_same > sim_diff
