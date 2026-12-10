"""Ticket 05 測試套件（無需 CUDA / torch / transformers / fastapi）。

測試項目：
1. CUDA 引擎模組在未安裝 torch/transformers 時可安全 import。
2. ``get_engine(name, platform='cuda')`` 登錄表正確。
3. CUDA 說話者辨識後端（nemotron3-cuda、pyannote-community-1-cuda）可 import。
4. ``run_colab_transcription`` 以假引擎與假後端執行完整流程，輸出有效 raw_asr.json。
5. FastAPI 應用（若 fastapi 可 import）：health 端點 + transcribe 端點基本結構。
6. Notebook 結構驗證：無 outputs、無 execution_count、無 api_key= 字面字串、
   安裝 cell 包含套件名稱、無程式碼 cell 超過 ~40 行。
"""

from __future__ import annotations

import importlib
import json
import tempfile
import wave
from pathlib import Path
from struct import pack
from unittest.mock import MagicMock, patch

import pytest


# ── 輔助函式 ──────────────────────────────────────────────────────────────────


def _make_wav(path: Path, duration_s: float = 1.0, sample_rate: int = 16000) -> None:
    """產生測試用靜音 WAV 檔。"""
    n_frames = int(duration_s * sample_rate)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)  # int16
        wf.setframerate(sample_rate)
        wf.writeframes(pack(f"<{n_frames}h", *([0] * n_frames)))


class _FakeEngine:
    """測試用假引擎（實作 AsrEngine Protocol）。"""

    def __init__(self, name: str = "fake") -> None:
        self.name = name
        self.supports_biasing = False
        self.supports_word_timestamps = False
        self._loaded = False

    def load(self) -> None:
        self._loaded = True

    def transcribe(self, segments, prompt, language):
        from pipeline.engines.base import EngineResult

        return [
            EngineResult(segment_id=seg.segment_id, text="測試文字", words=None, error=None)
            for seg in segments
        ]

    def release(self) -> None:
        self._loaded = False


class _FakeDiarizationBackend:
    """測試用假說話者辨識後端（回傳空清單，觸發靜音切分）。"""

    name = "fake-diarization"

    def diarize(self, wav_path, num_speakers=None):
        return []


# ── 1. 延遲 import 測試（無 torch/transformers）──────────────────────────────


def test_cuda_gpu_profile_importable_without_torch():
    """_gpu_profile 模組在 torch 未安裝時可 import（不 import torch）。"""
    mod = importlib.import_module("pipeline.engines.cuda._gpu_profile")
    assert hasattr(mod, "get_gpu_profile")
    assert hasattr(mod, "GpuProfile")


def test_cuda_engines_importable_without_torch():
    """CUDA 引擎模組在 torch/transformers 未安裝時可 import（不執行重型 import）。"""
    for modname in (
        "pipeline.engines.cuda.cohere",
        "pipeline.engines.cuda.breeze",
        "pipeline.engines.cuda.qwen3",
    ):
        mod = importlib.import_module(modname)
        # 確認類別存在
        cls_name = {"cohere": "CohereCudaEngine", "breeze": "BreezeCudaEngine", "qwen3": "Qwen3CudaEngine"}[
            modname.split(".")[-1]
        ]
        assert hasattr(mod, cls_name), f"{modname} 缺少 {cls_name}"


def test_cuda_engines_package_importable():
    """pipeline.engines.cuda 套件可 import，``get_engine`` 與 ``CUDA_ENGINE_NAMES`` 存在。"""
    mod = importlib.import_module("pipeline.engines.cuda")
    assert hasattr(mod, "get_engine")
    assert hasattr(mod, "CUDA_ENGINE_NAMES")


def test_colab_module_importable_without_heavy_deps():
    """pipeline.colab 在未安裝 fastapi/torch 時可 import。"""
    mod = importlib.import_module("pipeline.colab")
    assert hasattr(mod, "run_colab_transcription")


def test_colab_api_importable_without_fastapi():
    """pipeline.colab_api 在 fastapi 未安裝時可 import，``create_app`` 存在。"""
    mod = importlib.import_module("pipeline.colab_api")
    assert hasattr(mod, "create_app")
    assert hasattr(mod, "run_server")


# ── 2. 引擎登錄表 ─────────────────────────────────────────────────────────────


def test_get_engine_known_names():
    """get_engine 對三個已知引擎名稱回傳正確類別。"""
    from pipeline.engines.cuda import get_engine
    from pipeline.engines.cuda.breeze import BreezeCudaEngine
    from pipeline.engines.cuda.cohere import CohereCudaEngine
    from pipeline.engines.cuda.qwen3 import Qwen3CudaEngine

    assert isinstance(get_engine("cohere", "cuda"), CohereCudaEngine)
    assert isinstance(get_engine("breeze", "cuda"), BreezeCudaEngine)
    assert isinstance(get_engine("qwen3", "cuda"), Qwen3CudaEngine)


def test_get_engine_unknown_name_raises():
    """get_engine 對未知引擎名稱拋 KeyError。"""
    from pipeline.engines.cuda import get_engine

    with pytest.raises(KeyError):
        get_engine("nonexistent", "cuda")


def test_get_engine_unknown_platform_raises():
    """get_engine 對未知平台拋 KeyError。"""
    from pipeline.engines.cuda import get_engine

    with pytest.raises(KeyError):
        get_engine("cohere", "mac")


# ── 3. CUDA 說話者辨識後端 ────────────────────────────────────────────────────


def test_cuda_diarization_backends_in_registry():
    """nemotron3-cuda 與 pyannote-community-1-cuda 已在後端登錄表中。"""
    from pipeline.diarization_backends import list_backends

    names = list_backends()
    assert "nemotron3-cuda" in names, f"缺少 nemotron3-cuda，現有：{names}"
    assert "pyannote-community-1-cuda" in names, f"缺少 pyannote-community-1-cuda，現有：{names}"


def test_cuda_diarization_backends_importable():
    """CUDA 說話者辨識後端類別在未安裝 torch 時可 import（延遲 import）。"""
    mod = importlib.import_module("pipeline.diarization_backends")
    assert hasattr(mod, "get_backend")
    # 取後端實例不應觸發 import torch
    backend = mod.get_backend("nemotron3-cuda")
    assert backend.name == "nemotron3-cuda"


# ── 4. run_colab_transcription 端對端（假引擎 + 假後端）────────────────────────


def test_run_colab_transcription_with_fake_engines(tmp_path):
    """run_colab_transcription 以假引擎與假後端完成流程，輸出有效 raw_asr.json。"""
    from pipeline.colab import run_colab_transcription

    # 建立測試 WAV（1 秒靜音）
    audio_file = tmp_path / "test.wav"
    _make_wav(audio_file, duration_s=1.0)

    fake_engine = _FakeEngine(name="fake")
    fake_backend = _FakeDiarizationBackend()

    result_path = run_colab_transcription(
        audio_path=audio_file,
        asr_prompts_path=None,
        engines=("fake",),
        diarization="none",
        language="zh",
        num_speakers=None,
        output_dir=tmp_path,
        _engine_instances=[fake_engine],
        _diarization_backend=fake_backend,
    )

    assert result_path.exists(), f"raw_asr.json 未產生：{result_path}"
    assert result_path.suffix == ".json"

    # 驗證輸出格式
    from pipeline.raw_asr import read_raw_asr

    raw = read_raw_asr(result_path)
    assert raw.recording == "test.wav"
    assert raw.language == "zh"
    assert isinstance(raw.segments, list)
    assert len(raw.segments) >= 1
    # 至少一個 Segment 有引擎結果
    for seg in raw.segments:
        assert "fake" in seg.results


def test_run_colab_transcription_missing_audio(tmp_path):
    """run_colab_transcription 在音訊不存在時拋 FileNotFoundError。"""
    from pipeline.colab import run_colab_transcription

    with pytest.raises(FileNotFoundError):
        run_colab_transcription(
            audio_path=tmp_path / "nonexistent.wav",
            _engine_instances=[_FakeEngine()],
            _diarization_backend=_FakeDiarizationBackend(),
        )


def test_run_colab_transcription_multiple_engines(tmp_path):
    """run_colab_transcription 以多個假引擎正確產出 raw_asr.json。"""
    from pipeline.colab import run_colab_transcription

    audio_file = tmp_path / "test2.wav"
    _make_wav(audio_file, duration_s=2.0)

    engines = [_FakeEngine("eng_a"), _FakeEngine("eng_b")]
    backend = _FakeDiarizationBackend()

    result_path = run_colab_transcription(
        audio_path=audio_file,
        output_dir=tmp_path,
        _engine_instances=engines,
        _diarization_backend=backend,
    )

    from pipeline.raw_asr import read_raw_asr

    raw = read_raw_asr(result_path)
    for seg in raw.segments:
        assert "eng_a" in seg.results
        assert "eng_b" in seg.results


# ── 5. FastAPI 應用（若 fastapi 可 import）────────────────────────────────────


try:
    import fastapi  # noqa: F401

    _FASTAPI_AVAILABLE = True
except ImportError:
    _FASTAPI_AVAILABLE = False


@pytest.mark.skipif(not _FASTAPI_AVAILABLE, reason="fastapi 未安裝")
def test_fastapi_health_endpoint():
    """FastAPI /health 端點回傳 {status: ok}。"""
    from fastapi.testclient import TestClient

    from pipeline.colab_api import create_app

    app = create_app()
    client = TestClient(app)
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


@pytest.mark.skipif(not _FASTAPI_AVAILABLE, reason="fastapi 未安裝")
def test_fastapi_transcribe_endpoint_exists():
    """FastAPI /api/v1/transcribe 端點存在（POST，multipart）。"""
    from fastapi.testclient import TestClient

    from pipeline.colab_api import create_app

    app = create_app()
    client = TestClient(app)
    # 無音訊應回傳 422（Unprocessable Entity）而非 404
    resp = client.post("/api/v1/transcribe")
    assert resp.status_code != 404, "/api/v1/transcribe 端點不存在"


@pytest.mark.skipif(not _FASTAPI_AVAILABLE, reason="fastapi 未安裝")
def test_fastapi_transcribe_roundtrip(tmp_path, monkeypatch):
    """multipart 上傳音訊＋asr_prompts → 回傳 raw_asr 內容（以替身取代 GPU 轉錄）。

    回歸：曾因 ``from __future__ import annotations`` 讓 UploadFile 變成無法解析的
    字串註記，Colab 上 POST 直接 PydanticUserError。
    """
    from fastapi.testclient import TestClient

    import pipeline.colab as colab_mod
    from pipeline.colab_api import create_app

    seen = {}

    def _fake_run(audio_path, asr_prompts_path=None, output_dir=None, **kwargs):
        seen["audio"] = Path(audio_path).read_bytes()
        seen["prompts"] = Path(asr_prompts_path).read_text(encoding="utf-8")
        seen["engines"] = kwargs["engines"]
        out = Path(output_dir) / "x_raw_asr.json"
        out.write_text('{"ok": true}', encoding="utf-8")
        return out

    monkeypatch.setattr(colab_mod, "run_colab_transcription", _fake_run)
    client = TestClient(create_app())
    resp = client.post(
        "/api/v1/transcribe?engines=breeze,qwen3",
        files={
            "audio": ("a.wav", b"RIFFfake", "audio/wav"),
            "asr_prompts": ("asr_prompts.json", b'{"p": 1}', "application/json"),
        },
    )
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"ok": True}
    assert seen == {"audio": b"RIFFfake", "prompts": '{"p": 1}', "engines": ("breeze", "qwen3")}


# ── 6. Notebook 結構驗證 ──────────────────────────────────────────────────────


NOTEBOOK_PATH = Path(__file__).parent.parent / "colab" / "stt.ipynb"


def _load_notebook():
    with open(NOTEBOOK_PATH, encoding="utf-8") as f:
        return json.load(f)


def test_notebook_valid_json():
    """notebook 為有效 JSON。"""
    nb = _load_notebook()
    assert isinstance(nb, dict)


def test_notebook_has_required_keys():
    """notebook 含 nbformat、cells 等必要 key。"""
    nb = _load_notebook()
    assert "nbformat" in nb
    assert "cells" in nb
    assert nb["nbformat"] == 4


def test_notebook_cells_have_required_keys():
    """每個 cell 含 cell_type、source、metadata。"""
    nb = _load_notebook()
    for i, cell in enumerate(nb["cells"]):
        assert "cell_type" in cell, f"cell {i} 缺少 cell_type"
        assert "source" in cell, f"cell {i} 缺少 source"
        assert "metadata" in cell, f"cell {i} 缺少 metadata"


def test_notebook_no_outputs():
    """所有 code cell 的 outputs 為空清單（不含執行結果）。"""
    nb = _load_notebook()
    for i, cell in enumerate(nb["cells"]):
        if cell["cell_type"] == "code":
            outputs = cell.get("outputs", [])
            assert outputs == [], f"cell {i} 含有 outputs：{outputs[:1]}"


def test_notebook_no_execution_count():
    """所有 code cell 的 execution_count 為 null。"""
    nb = _load_notebook()
    for i, cell in enumerate(nb["cells"]):
        if cell["cell_type"] == "code":
            ec = cell.get("execution_count")
            assert ec is None, f"cell {i} 的 execution_count = {ec}（應為 null）"


def test_notebook_no_api_key_literal():
    """notebook 不含 api_key = 形式的字面字串（防止洩漏）。"""
    nb = _load_notebook()
    for i, cell in enumerate(nb["cells"]):
        source = "".join(cell.get("source", []))
        # 允許 SERVICE_API_KEY（環境變數讀取），禁止 api_key = "xxx" 形式
        import re

        matches = re.findall(r'api_key\s*=\s*["\'][^"\']{4,}["\']', source, re.IGNORECASE)
        assert not matches, f"cell {i} 含有 API key 字面值：{matches}"


def test_notebook_install_cell_references_package():
    """安裝 cell 包含 meeting-pipeline 套件名稱。"""
    nb = _load_notebook()
    code_cells = [c for c in nb["cells"] if c["cell_type"] == "code"]
    assert code_cells, "notebook 無 code cell"
    # 第一個 code cell 應為安裝 cell
    first_source = "".join(code_cells[0].get("source", []))
    assert "meeting-pipeline" in first_source, (
        f"第一個 code cell 未包含 meeting-pipeline：{first_source[:200]}"
    )


def test_notebook_no_code_cell_too_long():
    """任何 code cell 不超過 40 行（pipeline 邏輯應在套件內）。"""
    nb = _load_notebook()
    for i, cell in enumerate(nb["cells"]):
        if cell["cell_type"] == "code":
            source = "".join(cell.get("source", []))
            n_lines = len(source.splitlines())
            assert n_lines <= 40, (
                f"cell {i} 有 {n_lines} 行（上限 40 行）；請將邏輯移入套件"
            )


def test_notebook_no_pipeline_logic():
    """notebook 中不含舊版 pipeline 邏輯（def _get_gpu_profile、def _diarize_nemotron3 等）。"""
    nb = _load_notebook()
    forbidden_patterns = [
        "def _get_gpu_profile",
        "def _diarize_nemotron3",
        "def transcribe_cohere",
        "def transcribe_breeze",
        "def transcribe_qwen",
        "AutoModelForAudioFrameClassification",
        "from transformers import pipeline",
    ]
    for i, cell in enumerate(nb["cells"]):
        source = "".join(cell.get("source", []))
        for pat in forbidden_patterns:
            assert pat not in source, (
                f"cell {i} 含有舊版 pipeline 邏輯（{pat!r}）；請移入套件"
            )
