"""CUDA 引擎呼叫方式測試（以假 transformers 物件驗證，不需 GPU）。

2026-12-10 Colab T4 實測後改寫：cohere / qwen3 改用原 notebook 已驗證的
``apply_transcription_request`` + ``generate`` + ``decode`` 路徑。
"""

from __future__ import annotations

import sys
import time
import types
import wave
from contextlib import contextmanager
from pathlib import Path
from struct import pack
from types import SimpleNamespace

import pytest

from pipeline.engines.base import EnginePrompt, EngineResult, SegmentAudio


def _ensure_fake_torch(monkeypatch):
    """優先使用真實 ``torch``；未安裝時（如 Ubuntu CI）注入忠實行為的最小替身。"""
    try:
        import torch  # noqa: PLC0415

        return torch
    except ModuleNotFoundError:
        pass

    cudnn = SimpleNamespace(enabled=True)

    @contextmanager
    def _cudnn_flags(*, enabled=None):
        prev = cudnn.enabled
        if enabled is not None:
            cudnn.enabled = bool(enabled)
        try:
            yield
        finally:
            cudnn.enabled = prev

    cudnn.flags = _cudnn_flags

    @contextmanager
    def _inference_mode():
        yield

    fake_torch = types.ModuleType("torch")
    fake_torch.float32 = "float32"  # type: ignore[attr-defined]
    fake_torch.float16 = "float16"  # type: ignore[attr-defined]
    fake_torch.bfloat16 = "bfloat16"  # type: ignore[attr-defined]
    fake_torch.inference_mode = _inference_mode  # type: ignore[attr-defined]
    fake_torch.cuda = SimpleNamespace(  # type: ignore[attr-defined]
        is_available=lambda: False,
        empty_cache=lambda: None,
    )
    fake_torch.backends = SimpleNamespace(cudnn=cudnn)  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "torch", fake_torch)
    return fake_torch


def _ensure_fake_optional_audio_modules(monkeypatch) -> None:
    """未安裝 ``numpy`` / ``soundfile`` 時注入最小替身，讓 Nemotron CUDA 退避邏輯在 CI 也能實測。"""
    try:
        import numpy  # noqa: F401, PLC0415
    except ModuleNotFoundError:
        monkeypatch.setitem(sys.modules, "numpy", types.ModuleType("numpy"))

    try:
        import soundfile  # noqa: F401, PLC0415
    except ModuleNotFoundError:
        fake_sf = types.ModuleType("soundfile")

        def _read(path, dtype="float32"):
            with wave.open(str(path), "rb") as wf:
                sr = wf.getframerate()
            return SimpleNamespace(ndim=1), sr

        fake_sf.read = _read  # type: ignore[attr-defined]
        monkeypatch.setitem(sys.modules, "soundfile", fake_sf)


class _Inputs(dict):
    """模擬 BatchFeature：可 .to()，可用 ``in`` 與 [] 取值。"""

    def to(self, *args, **kwargs):
        return self


class _Ids:
    """模擬 output_ids tensor：只支援 [:, n:] 切片與 shape。"""

    def __init__(self, n: int) -> None:
        self.n = n
        self.sliced_from = None

    def __getitem__(self, key):
        _, col = key
        out = _Ids(self.n)
        out.sliced_from = col.start
        return out


def _segments(n: int) -> list[SegmentAudio]:
    return [SegmentAudio(i, i * 1.0, i + 1.0, "SPEAKER_00", Path(f"/tmp/s{i}.wav")) for i in range(n)]


class _CohereProcessor:
    def __init__(self) -> None:
        self.requests: list[tuple[list[str], dict]] = []

    def apply_transcription_request(self, paths, **kwargs):
        self.requests.append((list(paths), kwargs))
        return _Inputs(input_features="x", n=len(paths))

    def decode(self, outputs, **kwargs):
        assert kwargs.get("skip_special_tokens") is True
        return [f"cohere-{i}" for i in range(outputs.n)]


class _CohereModel:
    device = "cuda"
    dtype = "bf16"

    def generate(self, **inputs):
        return _Ids(inputs["n"])


def test_cohere_batches_with_language_and_decodes(monkeypatch):
    from pipeline.engines.cuda.cohere import CohereCudaEngine

    _ensure_fake_torch(monkeypatch)
    eng = CohereCudaEngine()
    eng._processor = _CohereProcessor()
    eng._model = _CohereModel()
    eng._profile = SimpleNamespace(cohere_bs=2)

    res = eng.transcribe(_segments(3), None, "zh")

    assert [r.text for r in res] == ["cohere-0", "cohere-1", "cohere-0"]
    assert all(r.words is None and r.error is None for r in res)
    assert [len(p) for p, _ in eng._processor.requests] == [2, 1]
    assert eng._processor.requests[0][1] == {"language": ["zh", "zh"]}
    assert eng.supports_word_timestamps is False


def test_cohere_batch_error_marks_only_that_batch(monkeypatch):
    from pipeline.engines.cuda.cohere import CohereCudaEngine

    _ensure_fake_torch(monkeypatch)

    class _Boom(_CohereModel):
        calls = 0

        def generate(self, **inputs):
            _Boom.calls += 1
            if _Boom.calls == 1:
                raise ValueError("壞掉")
            return _Ids(inputs["n"])

    eng = CohereCudaEngine()
    eng._processor = _CohereProcessor()
    eng._model = _Boom()
    eng._profile = SimpleNamespace(cohere_bs=1)

    res = eng.transcribe(_segments(2), None, "zh")
    assert res[0].error and "壞掉" in res[0].error and res[0].text is None
    assert res[1].text == "cohere-0" and res[1].error is None


class _QwenProcessor:
    def __init__(self, kw: str | None) -> None:
        self.calls: list[dict] = []
        if kw == "prompt":
            def apply_transcription_request(audio, language=None, prompt=None):
                self.calls.append({"audio": list(audio), "prompt": prompt})
                return _Inputs(input_ids=SimpleNamespace(shape=(len(audio), 7)), n=len(audio))
        elif kw == "context":
            def apply_transcription_request(audio, context=None):
                self.calls.append({"audio": list(audio), "context": context})
                return _Inputs(input_ids=SimpleNamespace(shape=(len(audio), 7)), n=len(audio))
        else:
            def apply_transcription_request(audio):
                self.calls.append({"audio": list(audio)})
                return _Inputs(input_ids=SimpleNamespace(shape=(len(audio), 7)), n=len(audio))
        self.apply_transcription_request = apply_transcription_request

    def decode(self, ids, return_format=None):
        assert return_format == "transcription_only"
        assert ids.sliced_from == 7  # 去掉 prompt tokens
        return [f"qwen-{i}" for i in range(ids.n)]


class _QwenModel:
    device = "cuda"
    dtype = "bf16"

    def generate(self, max_new_tokens=None, **inputs):
        assert max_new_tokens == 384
        return _Ids(inputs["n"])


@pytest.mark.parametrize("kw", ["prompt", "context", None])
def test_qwen3_prompt_passed_only_when_supported(monkeypatch, kw):
    from pipeline.engines.cuda.qwen3 import DEFAULT_MODEL_ID, Qwen3CudaEngine

    _ensure_fake_torch(monkeypatch)
    assert DEFAULT_MODEL_ID == "Qwen/Qwen3-ASR-1.7B-hf"
    eng = Qwen3CudaEngine()
    eng._processor = _QwenProcessor(kw)
    eng._model = _QwenModel()
    eng._profile = SimpleNamespace(qwen_bs=4)

    res = eng.transcribe(_segments(2), EnginePrompt(text="資安署 VANS"), "zh")

    assert [r.text for r in res] == ["qwen-0", "qwen-1"]
    call = eng._processor.calls[0]
    if kw:
        assert call[kw] == "資安署 VANS"
    else:
        assert set(call) == {"audio"}


def _make_wav(path: Path, duration_s: float = 1.0) -> None:
    n = int(duration_s * 16000)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(pack(f"<{n}h", *([0] * n)))


class _SlowEngine:
    supports_biasing = False
    supports_word_timestamps = False

    def __init__(self, name: str, delay: float) -> None:
        self.name = name
        self._model_id = f"model/{name}"
        self.delay = delay

    def load(self) -> None:
        pass

    def transcribe(self, segments, prompt, language):
        time.sleep(self.delay)
        return [EngineResult(s.segment_id, "x", None, None) for s in segments]

    def release(self) -> None:
        pass


def test_colab_records_per_engine_seconds(tmp_path):
    """每個引擎各自計時，不再是總時間平均。"""
    from pipeline.colab import run_colab_transcription
    from pipeline.raw_asr import read_raw_asr

    audio = tmp_path / "a.wav"
    _make_wav(audio)

    class _NoDiar:
        name = "none"

        def diarize(self, wav_path, num_speakers=None):
            return []

    out = run_colab_transcription(
        audio,
        output_dir=tmp_path,
        _engine_instances=[_SlowEngine("fast", 0.0), _SlowEngine("slow", 0.2)],
        _diarization_backend=_NoDiar(),
    )
    raw = read_raw_asr(out)
    assert raw.engines["slow"].seconds >= 0.2
    assert raw.engines["fast"].seconds < 0.1
    assert raw.engines["slow"].model == "model/slow"


def test_parallel_ensemble_records_per_engine_seconds(tmp_path, monkeypatch):
    """engine_concurrency>1 的子程序路徑：大量 stderr 不死結、各自計時。"""
    import os
    import sys

    tests_dir = str(Path(__file__).parent)
    monkeypatch.setenv("PYTHONPATH", tests_dir + os.pathsep + os.environ.get("PYTHONPATH", ""))
    sys.path.insert(0, tests_dir)
    try:
        from helpers.fake_engines import SleepyEngine
    finally:
        sys.path.remove(tests_dir)
    from pipeline.ensemble import run_ensemble

    wav = tmp_path / "s0.wav"
    _make_wav(wav)
    seg = SegmentAudio(0, 0.0, 1.0, "SPEAKER_00", str(wav))
    fast, slow = SleepyEngine("0.0"), SleepyEngine("0.5")
    timings: dict[str, float] = {}
    res = run_ensemble([seg], [fast, slow], {}, "zh", engine_concurrency=2, timings=timings)

    assert res[slow.name][0].error is None, res[slow.name][0].error
    assert res[slow.name][0].text.endswith(str(wav))
    assert timings[slow.name] >= 0.5
    assert timings[fast.name] < 0.4


def _install_fake_nemotron(monkeypatch, fail_first_with: str | None):
    """以假的 processor/model 取代 transformers，回傳呼叫紀錄。"""
    _ensure_fake_optional_audio_modules(monkeypatch)
    torch = _ensure_fake_torch(monkeypatch)

    calls = {"forward": 0, "cudnn_enabled": []}

    class _Batch(dict):
        def to(self, *a, **k):
            return self

    class _Proc:
        feature_extractor = SimpleNamespace(sampling_rate=16000)

        @classmethod
        def from_pretrained(cls, *_a, **_k):
            return cls()

        def __call__(self, audio, sampling_rate, return_tensors):
            return _Batch(input_values="x")

        def extract_speaker_dict(self, logits, mask):
            return [[{"Speaker": 1, "Start": 0.0, "End": 1.0}]]

    class _Model:
        device = "cpu"
        dtype = torch.float32

        @classmethod
        def from_pretrained(cls, *_a, **_k):
            return cls()

        def __call__(self, **inputs):
            calls["forward"] += 1
            calls["cudnn_enabled"].append(torch.backends.cudnn.enabled)
            if fail_first_with and calls["forward"] == 1:
                raise RuntimeError(fail_first_with)
            return SimpleNamespace(logits="logits")

    fake = types.ModuleType("transformers")
    fake.AutoProcessor = _Proc
    fake.AutoModelForAudioFrameClassification = _Model
    monkeypatch.setitem(sys.modules, "transformers", fake)
    return calls


def test_nemotron_cuda_retries_without_cudnn(tmp_path, monkeypatch):
    """cuDNN 找不到引擎時，關閉 cuDNN 重試一次（沿用原 notebook）。"""
    from pipeline.diarization_backends import get_backend

    calls = _install_fake_nemotron(monkeypatch, "cuDNN error: unable to find an engine")
    wav = tmp_path / "a.wav"
    _make_wav(wav)
    turns = get_backend("nemotron3-cuda").diarize(wav)

    assert calls["forward"] == 2
    assert calls["cudnn_enabled"][1] is False
    assert [(t.speaker, t.start, t.end) for t in turns] == [("SPEAKER_01", 0.0, 1.0)]


def test_nemotron_cuda_other_errors_propagate(tmp_path, monkeypatch):
    from pipeline.diarization_backends import get_backend

    calls = _install_fake_nemotron(monkeypatch, "CUDA out of memory")
    wav = tmp_path / "a.wav"
    _make_wav(wav)
    with pytest.raises(RuntimeError, match="out of memory"):
        get_backend("nemotron3-cuda").diarize(wav)
    assert calls["forward"] == 1


@pytest.mark.parametrize(
    ("vram_gb", "major", "expected_bs", "expected_dtype_name"),
    [
        (8.0, 8, (1, 2, 2), "bfloat16"),
        (10.0, 7, (1, 2, 2), "float16"),
        (12.0, 8, (2, 4, 4), "bfloat16"),
        (16.5, 8, (2, 4, 4), "bfloat16"),
        (24.0, 8, (6, 8, 8), "bfloat16"),
        (28.0, 8, (6, 8, 8), "bfloat16"),
        (32.0, 9, (12, 16, 12), "bfloat16"),
    ],
)
def test_get_gpu_profile_vram_tiers(monkeypatch, vram_gb, major, expected_bs, expected_dtype_name):
    """GPU 規格偵測依 VRAM 容量套用四段批次大小（含 <= 10.0 GiB 低顯存檔位）。"""
    import sys
    import types

    from pipeline.engines.cuda._gpu_profile import get_gpu_profile

    fake_torch = types.SimpleNamespace(
        float32="float32",
        float16="float16",
        bfloat16="bfloat16",
        cuda=types.SimpleNamespace(
            is_available=lambda: True,
            get_device_properties=lambda idx: SimpleNamespace(
                total_memory=int(vram_gb * (1024 ** 3)),
                major=major,
                name=f"FakeGPU-{vram_gb}G",
            ),
        ),
    )
    monkeypatch.setitem(sys.modules, "torch", fake_torch)

    profile = get_gpu_profile()
    assert (profile.cohere_bs, profile.breeze_bs, profile.qwen_bs) == expected_bs
    assert profile.dtype == expected_dtype_name
    assert profile.breeze_dtype == "float16"
    assert profile.vram_gb == pytest.approx(vram_gb)
    assert profile.name == f"FakeGPU-{vram_gb}G"


def test_get_gpu_profile_cpu_fallback(monkeypatch):
    """CUDA 不可用時維持 CPU 退化檔位（float32、batch=1）。"""
    import sys
    import types

    from pipeline.engines.cuda._gpu_profile import get_gpu_profile

    fake_torch = types.SimpleNamespace(
        float32="float32",
        float16="float16",
        bfloat16="bfloat16",
        cuda=types.SimpleNamespace(is_available=lambda: False),
    )
    monkeypatch.setitem(sys.modules, "torch", fake_torch)

    profile = get_gpu_profile()
    assert (profile.cohere_bs, profile.breeze_bs, profile.qwen_bs) == (1, 1, 1)
    assert profile.dtype == "float32"
    assert profile.breeze_dtype == "float32"
    assert profile.vram_gb == 0.0
    assert profile.name == "CPU"
