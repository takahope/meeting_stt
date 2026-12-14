"""聲紋向量抽取器介面與 3D-Speaker CAM++ ONNX CPU 實作。

技術規格（零 PyTorch 依賴，不搶佔 MLX／MPS 統一記憶體）：
- 模型：``echo-hello/speech_campplus_sv_zh_en_16k-common_advanced-onnx``
  （檔名 ``onnx/speech_campplus_sv_zh_en_16k-common_advanced.onnx``）
- 前處理：``kaldi-native-fbank``（16 kHz、80 維 Kaldi FBank、``dither=0.0``、
  ``snip_edges=True``）加上 utterance-level 減均值 CMVN，組成 ``(1, T, 80)`` float32
- 推論：``onnxruntime.InferenceSession(..., providers=["CPUExecutionProvider"])``，
  輸出 ``[1, 192]`` float32 向量並做 L2 正規化

所有重型套件（``kaldi_native_fbank``、``onnxruntime``、``huggingface_hub``、``numpy``）
皆於函式內部延遲匯入，未安裝實機套件的環境仍可安全匯入本模組並注入測試替身。
"""

from __future__ import annotations

import array
import math
import wave
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

# ── 模型與向量常數 ─────────────────────────────────────────────────────────────

CAMPPLUS_MODEL_NAME: str = "campplus_zh_en_advanced"
CAMPPLUS_EMBEDDING_DIM: int = 192
CAMPPLUS_HF_REPO_ID: str = "echo-hello/speech_campplus_sv_zh_en_16k-common_advanced-onnx"
CAMPPLUS_ONNX_FILENAME: str = "onnx/speech_campplus_sv_zh_en_16k-common_advanced.onnx"

PYANNOTE_MODEL_NAME: str = "pyannote_community_1"


# ── 向量正規化與相似度工具 ────────────────────────────────────────────────────


def l2_normalize(vector: Sequence[float]) -> list[float]:
    """將向量進行 L2 正規化，回傳單位長度 float 清單。"""
    vals = [float(x) for x in vector]
    if not vals:
        raise ValueError("向量不可為空")
    if any(not math.isfinite(x) for x in vals):
        raise ValueError("向量包含非有限數值（NaN / Inf）")
    norm = math.sqrt(sum(x * x for x in vals))
    if norm <= 1e-12:
        raise ValueError("向量範數為零，無法進行 L2 正規化")
    return [x / norm for x in vals]


def cosine_similarity(a: Sequence[float], b: Sequence[float]) -> float:
    """計算兩個同維度向量的餘弦相似度（自動處理未正規化輸入並夾擠於 [-1, 1]）。"""
    if len(a) != len(b) or not a:
        raise ValueError(f"向量維度不相符或為空：{len(a)} != {len(b)}")
    dot = 0.0
    norm_a_sq = 0.0
    norm_b_sq = 0.0
    for xa, xb in zip(a, b):
        fa = float(xa)
        fb = float(xb)
        dot += fa * fb
        norm_a_sq += fa * fa
        norm_b_sq += fb * fb
    if norm_a_sq <= 1e-24 or norm_b_sq <= 1e-24:
        return 0.0
    sim = dot / (math.sqrt(norm_a_sq) * math.sqrt(norm_b_sq))
    return max(-1.0, min(1.0, sim))


# ── 抽取器協議 ────────────────────────────────────────────────────────────────


@runtime_checkable
class VoiceprintExtractor(Protocol):
    """可注入之聲紋向量抽取器協議。"""

    model_name: str
    embedding_dim: int

    def extract(self, wav_path: Path) -> list[float]:
        """從 16 kHz mono WAV 抽取 L2 正規化聲紋向量。"""
        ...


# ── CAM++ ONNX CPU 實作 ──────────────────────────────────────────────────────


def _read_16k_mono_pcm_samples(wav_path: Path) -> list[float]:
    if not wav_path.is_file():
        raise FileNotFoundError(f"找不到音訊檔：{wav_path}")
    with wave.open(str(wav_path), "rb") as wf:
        sr = wf.getframerate()
        ch = wf.getnchannels()
        sw = wf.getsampwidth()
        n_frames = wf.getnframes()
        raw = wf.readframes(n_frames)
    if sr != 16000 or ch != 1 or sw != 2:
        raise ValueError(
            f"CAM++ 抽取器僅接受 16 kHz mono 16-bit WAV（實際：sr={sr}, ch={ch}, width={sw}）"
        )
    pcm = array.array("h")
    pcm.frombytes(raw)
    if not pcm:
        raise ValueError(f"音訊檔沒有任何取樣資料：{wav_path}")
    # Kaldi FBank 預期 int16 PCM 範圍 [-32768, 32767] 浮點數
    return [float(s) for s in pcm]


class CampplusOnnxExtractor:
    """基於 ``3D-Speaker CAM++`` ONNX 與 ``kaldi-native-fbank`` 的純 CPU 聲紋抽取器。"""

    model_name: str = CAMPPLUS_MODEL_NAME
    embedding_dim: int = CAMPPLUS_EMBEDDING_DIM

    def __init__(
        self,
        *,
        model_path: Path | str | None = None,
        repo_id: str = CAMPPLUS_HF_REPO_ID,
        filename: str = CAMPPLUS_ONNX_FILENAME,
        session_factory: Callable[[str], Any] | None = None,
    ) -> None:
        self._model_path = Path(model_path) if model_path is not None else None
        self._repo_id = repo_id
        self._filename = filename
        self._session_factory = session_factory
        self._session: Any = None
        self._input_name: str | None = None

    def _resolve_model_path(self) -> Path:
        if self._model_path is not None:
            return self._model_path
        from huggingface_hub import hf_hub_download  # noqa: PLC0415

        downloaded = hf_hub_download(repo_id=self._repo_id, filename=self._filename)
        self._model_path = Path(downloaded)
        return self._model_path

    def _get_session(self) -> tuple[Any, str]:
        if self._session is not None and self._input_name is not None:
            return self._session, self._input_name
        resolved = self._resolve_model_path()
        if self._session_factory is not None:
            session = self._session_factory(str(resolved))
        else:
            import onnxruntime as ort  # noqa: PLC0415

            session = ort.InferenceSession(
                str(resolved),
                providers=["CPUExecutionProvider"],
            )
        inputs = session.get_inputs()
        if not inputs:
            raise RuntimeError("ONNX 模型缺少輸入節點定義")
        self._session = session
        self._input_name = str(inputs[0].name)
        return self._session, self._input_name

    def _extract_fbank_cmvn(self, wav_path: Path) -> Any:
        import kaldi_native_fbank as knf  # noqa: PLC0415
        import numpy as np  # noqa: PLC0415

        waveform = _read_16k_mono_pcm_samples(wav_path)

        opts = knf.FbankOptions()
        opts.frame_opts.samp_freq = 16000
        opts.frame_opts.dither = 0.0
        opts.frame_opts.snip_edges = True
        opts.mel_opts.num_bins = 80

        fbank = knf.OnlineFbank(opts)
        fbank.accept_waveform(16000, waveform)
        fbank.input_finished()

        num_frames = int(fbank.num_frames_ready)
        if num_frames <= 0:
            raise ValueError(f"音訊過短，無法取得任何 FBank 特徵影格：{wav_path}")

        frames = np.stack(
            [np.asarray(fbank.get_frame(i), dtype=np.float32) for i in range(num_frames)],
            axis=0,
        ).astype(np.float32, copy=False)
        # Utterance-level 減均值 CMVN
        frames = frames - frames.mean(axis=0, keepdims=True)
        return np.expand_dims(frames, axis=0).astype(np.float32, copy=False)

    def extract(self, wav_path: Path) -> list[float]:
        """讀取 16 kHz mono WAV 並回傳 192 維 L2 正規化 float 向量。"""
        import numpy as np  # noqa: PLC0415

        features = self._extract_fbank_cmvn(Path(wav_path))
        session, input_name = self._get_session()
        outputs = session.run(None, {input_name: features})
        if not outputs:
            raise RuntimeError("CAM++ ONNX 推論未回傳任何輸出張量")
        raw = np.asarray(outputs[0], dtype=np.float32).reshape(-1)
        if raw.shape[0] != self.embedding_dim:
            raise RuntimeError(
                f"CAM++ 輸出維度預期 {self.embedding_dim}，實際為 {raw.shape[0]}"
            )
        return l2_normalize([float(x) for x in raw])
