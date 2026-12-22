"""說話者辨識後端介面與登錄表（spec §6）。

後端名稱設計為平台中性：設定檔與 CLI 只寫 ``"nemotron3"`` 或 ``"pyannote-community-1"``，
登錄表根據目前平台（darwin arm64 → Mac，CUDA → CUDA）自動路由至對應實作。

登錄表包含：
- **平台中性名稱**（ticket 16 實作 Mac 路徑）：
  - ``"nemotron3"``：darwin arm64 → Nemotron-3-Diarization（MPS）；CUDA → 委派至 ``nemotron3-cuda``。
  - ``"pyannote-community-1"``：darwin arm64 → pyannote.audio 4.x（MPS）；CUDA → 委派至 ``pyannote-community-1-cuda``。
- **CUDA 明確後端**（ticket 05 實作，作為別名供 Colab 使用）：
  - ``"nemotron3-cuda"``：CUDA nvidia/Nemotron-3-Diarization（無需 HF_TOKEN）。
  - ``"pyannote-community-1-cuda"``：CUDA pyannote.audio 4.x + speaker-diarization-community-1。
- **無說話者辨識**：``"none"``（回傳空清單，觸發靜音切分退回路徑）。

舊的 ``pipeline/diarization.py``（pyannote 路徑）供 ``meeting_pipeline.py`` 使用；
本模組為新架構（多引擎）的後端層。
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Protocol, runtime_checkable

from pipeline.cancellation import accepts_cancel_token, terminate_process
from pipeline.models import SpeakerTurn

if TYPE_CHECKING:
    from pipeline.cancellation import CancelToken


NEMOTRON3_MODEL_ID = "nvidia/Nemotron-3-Diarization"


@runtime_checkable
class DiarizationBackend(Protocol):
    """說話者辨識後端介面。

    Attributes:
        name: 後端識別名稱，與登錄表鍵值對應。
    """

    name: str

    def diarize(
        self,
        wav_path: Path,
        num_speakers: int | None = None,
    ) -> list[SpeakerTurn]:
        """執行說話者辨識。

        Args:
            wav_path:     已正規化的 16 kHz mono WAV 路徑。
            num_speakers: 已知說話者人數；``None`` 表示自動偵測。

        Returns:
            依起始時間排序的 ``SpeakerTurn`` 清單；失敗時拋錯。
        """
        ...


def _is_mac() -> bool:
    """回傳 True 若目前在 darwin arm64（Apple Silicon）。"""
    import platform as _platform  # noqa: PLC0415
    import sys as _sys  # noqa: PLC0415
    return _sys.platform == "darwin" and _platform.machine() == "arm64"


class _Nemotron3Backend:
    """Nemotron-3-Diarization 後端（平台中性路由）。

    darwin arm64：transformers on MPS（``dtype=torch.float32``、``.to("mps")``）。
    CUDA：委派至 ``_Nemotron3CudaBackend``。

    M0 實測（docs/notes/2026-12-10-m0-mac-engine-findings.md §4.1）：
    - 裝置：``.to("mps")``（device_map 不可用）。
    - 輸出格式：``[{"Start": float, "End": float, "Speaker": int}, ...]``。
    - 推論時間：0.67 s / 19 s 音訊；無需 HF_TOKEN。
    """

    name: str = "nemotron3"

    def diarize(
        self,
        wav_path: Path,
        num_speakers: int | None = None,
        cancel_token: CancelToken | None = None,
    ) -> list[SpeakerTurn]:
        """執行 Nemotron-3 說話者辨識（帶取消權杖時走子程序；否則依平台執行 MPS 或 CUDA 實作）。"""
        if _is_mac():
            if cancel_token is not None:
                turns, _ = _run_diarization_subprocess(
                    self.name,
                    wav_path,
                    num_speakers=num_speakers,
                    cancel_token=cancel_token,
                )
                return turns
            return _nemotron3_mac_diarize(wav_path, num_speakers)
        if cancel_token is not None:
            turns, _ = _run_diarization_subprocess(
                "nemotron3-cuda",
                wav_path,
                num_speakers=num_speakers,
                cancel_token=cancel_token,
            )
            return turns
        return _Nemotron3CudaBackend().diarize(wav_path, num_speakers)

    def diarize_with_embeddings(
        self,
        wav_path: Path,
        num_speakers: int | None = None,
        cancel_token: CancelToken | None = None,
    ) -> tuple[list[SpeakerTurn], dict[str, list[float]]]:
        """Nemotron-3 不產出原生聲紋向量，回傳 ``(turns, {})``。"""
        return self.diarize(wav_path, num_speakers=num_speakers, cancel_token=cancel_token), {}


def _nemotron3_mac_diarize(
    wav_path: Path,
    num_speakers: int | None = None,
) -> list[SpeakerTurn]:
    """Nemotron-3-Diarization Mac 實作（transformers on MPS）。

    M0 呼叫片段（docs/notes/2026-12-10-m0-mac-engine-findings.md 附錄）：
    ```python
    processor = AutoProcessor.from_pretrained(NEMOTRON3_MODEL_ID)
    model = AutoModelForAudioFrameClassification.from_pretrained(
        NEMOTRON3_MODEL_ID, dtype=torch.float32
    ).to("mps")
    inputs = processor(audio_arr, sampling_rate=sr, return_tensors="pt").to("mps")
    logits = model(**inputs).logits
    segments = processor.extract_speaker_dict(logits, inputs.get("attention_mask"))
    ```
    """
    import gc  # noqa: PLC0415

    import soundfile as sf  # noqa: PLC0415
    import torch  # noqa: PLC0415
    from transformers import AutoModelForAudioFrameClassification, AutoProcessor  # noqa: PLC0415

    model_id = NEMOTRON3_MODEL_ID
    processor = None
    model = None
    try:
        processor = AutoProcessor.from_pretrained(model_id)
        model = AutoModelForAudioFrameClassification.from_pretrained(
            model_id,
            dtype=torch.float32,
        ).to("mps")

        audio_arr, sr = sf.read(str(wav_path), dtype="float32")
        if audio_arr.ndim > 1:
            audio_arr = audio_arr.mean(axis=1)

        inputs = processor(audio_arr, sampling_rate=sr, return_tensors="pt").to("mps")
        with torch.inference_mode():
            logits = model(**inputs).logits

        raw_segments = processor.extract_speaker_dict(logits, inputs.get("attention_mask"))
        # 有些版本回傳 [[...]]，有些回傳 [...]
        if raw_segments and isinstance(raw_segments[0], list):
            raw_segments = raw_segments[0]

        turns: list[SpeakerTurn] = []
        for seg in (raw_segments or []):
            spk_raw = seg.get("Speaker", seg.get("speaker", 0))
            try:
                spk_idx = int(spk_raw)
            except (TypeError, ValueError):
                spk_idx = 0
            turns.append(
                SpeakerTurn(
                    speaker=f"SPEAKER_{spk_idx:02d}",
                    start=float(seg.get("Start", seg.get("start", 0.0))),
                    end=float(seg.get("End", seg.get("end", 0.0))),
                )
            )
        return sorted(turns, key=lambda t: t.start)

    finally:
        if model is not None:
            del model
        if processor is not None:
            del processor
        gc.collect()
        try:
            torch.mps.empty_cache()
        except (AttributeError, RuntimeError):
            pass


class _PyannoteCommunity1Backend:
    """pyannote/speaker-diarization-community-1 後端（平台中性路由）。

    darwin arm64：pyannote.audio 4.x（token=HF_TOKEN，``.to("mps")``）。
    CUDA：委派至 ``_PyannoteCommunity1CudaBackend``。

    注意：需在 HuggingFace 接受 pyannote/speaker-diarization-community-1 條款，
    並設定 HF_TOKEN 環境變數（或 huggingface-cli login）。

    M0 實測（docs/notes/2026-12-10-m0-mac-engine-findings.md §4.2）：
    - pyannote.audio 4.x API：``token=HF_TOKEN``（舊 ``use_auth_token=`` 已移除）。
    - M0 測試時 community-1 條款尚未接受，呈 403 Forbidden；需使用者先接受條款。
    """

    name: str = "pyannote-community-1"

    def diarize(
        self,
        wav_path: Path,
        num_speakers: int | None = None,
        cancel_token: CancelToken | None = None,
    ) -> list[SpeakerTurn]:
        """執行 pyannote speaker-diarization-community-1（Mac：MPS；非 Mac：CUDA）。"""
        turns, _ = self.diarize_with_embeddings(
            wav_path, num_speakers=num_speakers, cancel_token=cancel_token
        )
        return turns

    def diarize_with_embeddings(
        self,
        wav_path: Path,
        num_speakers: int | None = None,
        cancel_token: CancelToken | None = None,
    ) -> tuple[list[SpeakerTurn], dict[str, list[float]]]:
        """執行 pyannote 4.x 說話者辨識並同時回傳依標籤對應的 L2 正規化原生向量。"""
        if _is_mac():
            if cancel_token is not None:
                return _run_diarization_subprocess(
                    self.name,
                    wav_path,
                    num_speakers=num_speakers,
                    cancel_token=cancel_token,
                )
            return _pyannote_community1_mac_diarize(wav_path, num_speakers)
        if cancel_token is not None:
            return _run_diarization_subprocess(
                "pyannote-community-1-cuda",
                wav_path,
                num_speakers=num_speakers,
                cancel_token=cancel_token,
            )
        return _PyannoteCommunity1CudaBackend().diarize_with_embeddings(
            wav_path, num_speakers=num_speakers
        )


def _ensure_torchaudio_compat() -> None:
    """在匯入 pyannote.audio 前修補 torchaudio 2.11+ 移除 ``list_audio_backends`` 的相容衝突。

    部分環境殘留舊版 ``speechbrain``，於 ``pyannote.audio`` 匯入鏈中呼叫
    ``torchaudio.list_audio_backends()`` 時會拋出 ``AttributeError``。
    若偵測到缺少該屬性則安全注入回傳 ``["soundfile"]`` 的相容函式。
    """
    try:
        import torchaudio  # noqa: PLC0415
    except ImportError:
        return
    if not hasattr(torchaudio, "list_audio_backends"):
        torchaudio.list_audio_backends = lambda: ["soundfile"]  # type: ignore[attr-defined]


def _extract_diarization_output(
    raw_output: Any,
) -> tuple[list[SpeakerTurn], dict[str, list[float]]]:
    """相容 ``pyannote.audio 4.2`` ``DiarizeOutput`` 與舊式 ``Annotation``，回傳 ``(turns, embeddings)``。"""
    import math  # noqa: PLC0415
    from pipeline.voiceprint.extractor import l2_normalize  # noqa: PLC0415

    if hasattr(raw_output, "speaker_diarization"):
        annotation = raw_output.speaker_diarization
        raw_embeddings = getattr(raw_output, "speaker_embeddings", None)
    else:
        annotation = raw_output
        raw_embeddings = None

    turns: list[SpeakerTurn] = []
    for turn, _, speaker in annotation.itertracks(yield_label=True):
        turns.append(
            SpeakerTurn(
                speaker=str(speaker),
                start=float(turn.start),
                end=float(turn.end),
            )
        )
    turns.sort(key=lambda t: t.start)

    embeddings_by_label: dict[str, list[float]] = {}
    if raw_embeddings is not None and hasattr(annotation, "labels"):
        labels = [str(lbl) for lbl in annotation.labels()]
        for idx, label in enumerate(labels):
            if idx >= len(raw_embeddings):
                break
            row = [float(x) for x in raw_embeddings[idx]]
            if not row or any(not math.isfinite(x) for x in row):
                continue
            norm_sq = sum(x * x for x in row)
            if norm_sq <= 1e-24:
                continue
            embeddings_by_label[label] = l2_normalize(row)

    return turns, embeddings_by_label


def _load_pyannote_audio_input(wav_path: Path) -> Any:
    """優先以 ``soundfile`` 讀取 WAV 並轉為 pyannote 波形張量字典，避免 Windows 缺少解碼外掛。

    回傳 ``{"waveform": tensor, "sample_rate": sr}``，其中 ``tensor`` 為
    ``float32``、形狀 ``(channels, samples)``（單聲道為 ``(1, samples)``）的連續張量；
    若讀取或轉張量失敗則退回直接傳遞 ``str(wav_path)``。
    """
    try:
        import numpy as np  # noqa: PLC0415
        import soundfile as sf  # noqa: PLC0415
        import torch  # noqa: PLC0415

        data, sr = sf.read(str(wav_path), dtype="float32", always_2d=True)
        # soundfile 回傳 (samples, channels)，pyannote 期望 (channels, samples)。
        waveform_np = np.ascontiguousarray(data.T, dtype=np.float32)
        return {"waveform": torch.from_numpy(waveform_np), "sample_rate": int(sr)}
    except Exception as exc:  # noqa: BLE001
        logging.getLogger(__name__).warning(
            "以 soundfile 載入 pyannote 音訊失敗，改為直接傳遞路徑 %s：%s",
            wav_path,
            exc,
        )
        return str(wav_path)


def _pyannote_community1_mac_diarize(
    wav_path: Path,
    num_speakers: int | None = None,
) -> tuple[list[SpeakerTurn], dict[str, list[float]]]:
    """pyannote/speaker-diarization-community-1 Mac 實作（pyannote.audio 4.x + MPS）。"""
    import gc  # noqa: PLC0415
    import os  # noqa: PLC0415

    import torch  # noqa: PLC0415

    _ensure_torchaudio_compat()
    from pyannote.audio import Pipeline  # noqa: PLC0415

    hf_token = os.environ.get("HF_TOKEN") or os.environ.get("HUGGING_FACE_HUB_TOKEN") or ""
    pipeline_inst = None
    try:
        pipeline_inst = Pipeline.from_pretrained(
            "pyannote/speaker-diarization-community-1",
            token=hf_token or None,
        )
        pipeline_inst.to(torch.device("mps"))

        diarization_kwargs: dict = {}
        if num_speakers is not None:
            diarization_kwargs["num_speakers"] = num_speakers

        audio_input = _load_pyannote_audio_input(wav_path)
        diarization = pipeline_inst(audio_input, **diarization_kwargs)
        return _extract_diarization_output(diarization)

    finally:
        if pipeline_inst is not None:
            del pipeline_inst
        gc.collect()
        try:
            torch.mps.empty_cache()
        except (AttributeError, RuntimeError):
            pass


class _NoneBackend:
    """無說話者辨識後端：直接回傳空清單，觸發靜音切分退回路徑（spec §4 步驟 3）。"""

    name: str = "none"

    def diarize(
        self,
        wav_path: Path,
        num_speakers: int | None = None,
    ) -> list[SpeakerTurn]:
        return []

    def diarize_with_embeddings(
        self,
        wav_path: Path,
        num_speakers: int | None = None,
    ) -> tuple[list[SpeakerTurn], dict[str, list[float]]]:
        return [], {}


class _Nemotron3CudaBackend:
    """Nemotron-3-Diarization CUDA 後端（transformers AutoModelForAudioFrameClassification）。

    依 M0 實測（docs/notes/2026-12-10-m0-mac-engine-findings.md §4.1）：
    - 裝置：``device_map="auto"``（CUDA 自動選擇裝置）
    - ``dtype=`` 參數（transformers 5.x；舊版 ``torch_dtype=`` 已棄用）
    - 輸出：``[{'Start': float, 'End': float, 'Speaker': int}, ...]``
    - 無需 HF_TOKEN

    重型 import 延遲在 ``diarize()`` 內；``diarize()`` 完成後立即釋放模型。
    """

    name: str = "nemotron3-cuda"

    def diarize(
        self,
        wav_path: Path,
        num_speakers: int | None = None,
    ) -> list[SpeakerTurn]:
        """執行 Nemotron-3 說話者辨識，完成後釋放 GPU 記憶體。"""
        import gc  # noqa: PLC0415

        import numpy as np  # noqa: PLC0415
        import soundfile as sf  # noqa: PLC0415
        import torch  # noqa: PLC0415
        from transformers import AutoModelForAudioFrameClassification, AutoProcessor  # noqa: PLC0415

        from pipeline.engines.cuda._gpu_profile import get_gpu_profile  # noqa: PLC0415

        profile = get_gpu_profile()
        model_id = NEMOTRON3_MODEL_ID
        processor = None
        model = None
        inputs = None
        logits = None
        try:
            processor = AutoProcessor.from_pretrained(model_id)
            model = AutoModelForAudioFrameClassification.from_pretrained(
                model_id,
                dtype=profile.dtype,
                device_map="auto",
            )

            target_sr = getattr(
                getattr(processor, "feature_extractor", None), "sampling_rate", 16000
            )
            audio_arr, sr = sf.read(str(wav_path), dtype="float32")
            if audio_arr.ndim > 1:
                audio_arr = audio_arr.mean(axis=1)

            inputs = processor(
                audio_arr, sampling_rate=sr, return_tensors="pt"
            ).to(model.device, dtype=model.dtype)

            try:
                with torch.inference_mode():
                    logits = model(**inputs).logits
            except RuntimeError as exc:
                # 部分 GPU／驅動組合找不到相容的 cuDNN 引擎；改用 PyTorch 原生核心重試
                # （沿用原 notebook 的作法，Cohere 引擎同樣處理）
                msg = str(exc).lower()
                if "unable to find an engine" in msg or "cudnn" in msg:
                    with torch.backends.cudnn.flags(enabled=False), torch.inference_mode():
                        logits = model(**inputs).logits
                else:
                    raise

            raw_segments = processor.extract_speaker_dict(logits, inputs.get("attention_mask"))
            if raw_segments and isinstance(raw_segments[0], list):
                raw_segments = raw_segments[0]

            turns: list[SpeakerTurn] = []
            for seg in (raw_segments or []):
                spk_raw = seg.get("Speaker", seg.get("speaker", 0))
                try:
                    spk_idx = int(spk_raw)
                except (TypeError, ValueError):
                    spk_idx = 0
                turns.append(
                    SpeakerTurn(
                        speaker=f"SPEAKER_{spk_idx:02d}",
                        start=float(seg.get("Start", seg.get("start", 0.0))),
                        end=float(seg.get("End", seg.get("end", 0.0))),
                    )
                )
            return sorted(turns, key=lambda t: t.start)

        finally:
            # 明確釋放整段錄音的輸入與輸出張量，否則 empty_cache() 時仍被引用、
            # 顯示卡記憶體要等函式返回後才真正釋放
            del inputs, logits
            if model is not None:
                del model
            if processor is not None:
                del processor
            gc.collect()
            if torch.cuda.is_available():
                torch.cuda.empty_cache()

    def diarize_with_embeddings(
        self,
        wav_path: Path,
        num_speakers: int | None = None,
    ) -> tuple[list[SpeakerTurn], dict[str, list[float]]]:
        """Nemotron-3 CUDA 不產出原生聲紋向量，回傳 ``(turns, {})``。"""
        return self.diarize(wav_path, num_speakers=num_speakers), {}


class _PyannoteCommunity1CudaBackend:
    """pyannote/speaker-diarization-community-1 CUDA 後端（pyannote.audio 4.x）。

    需要：
    - ``HF_TOKEN`` 環境變數（或 huggingface-cli login）
    - 已在 HuggingFace 接受 pyannote/speaker-diarization-community-1 條款

    重型 import 延遲在 ``diarize()`` 內；完成後釋放 GPU 記憶體。
    """

    name: str = "pyannote-community-1-cuda"

    def diarize(
        self,
        wav_path: Path,
        num_speakers: int | None = None,
    ) -> list[SpeakerTurn]:
        """執行 pyannote speaker-diarization-community-1 說話者辨識。"""
        turns, _ = self.diarize_with_embeddings(wav_path, num_speakers=num_speakers)
        return turns

    def diarize_with_embeddings(
        self,
        wav_path: Path,
        num_speakers: int | None = None,
    ) -> tuple[list[SpeakerTurn], dict[str, list[float]]]:
        """執行 pyannote speaker-diarization-community-1 並回傳原生說話者向量。"""
        import gc  # noqa: PLC0415
        import os  # noqa: PLC0415

        import torch  # noqa: PLC0415

        _ensure_torchaudio_compat()
        from pyannote.audio import Pipeline  # noqa: PLC0415

        hf_token = os.environ.get("HF_TOKEN") or os.environ.get("HUGGING_FACE_HUB_TOKEN") or ""
        pipeline_inst = None
        try:
            pipeline_inst = Pipeline.from_pretrained(
                "pyannote/speaker-diarization-community-1",
                token=hf_token or None,
            )
            if torch.cuda.is_available():
                pipeline_inst.to(torch.device("cuda"))

            diarization_kwargs: dict = {}
            if num_speakers is not None:
                diarization_kwargs["num_speakers"] = num_speakers

            audio_input = _load_pyannote_audio_input(wav_path)
            diarization = pipeline_inst(audio_input, **diarization_kwargs)
            return _extract_diarization_output(diarization)

        finally:
            if pipeline_inst is not None:
                del pipeline_inst
            gc.collect()
            if torch.cuda.is_available():
                torch.cuda.empty_cache()


_REGISTRY: dict[str, DiarizationBackend] = {
    "nemotron3": _Nemotron3Backend(),
    "pyannote-community-1": _PyannoteCommunity1Backend(),
    "nemotron3-cuda": _Nemotron3CudaBackend(),
    "pyannote-community-1-cuda": _PyannoteCommunity1CudaBackend(),
    "none": _NoneBackend(),
}


def get_backend(name: str) -> DiarizationBackend:
    """依名稱取得說話者辨識後端實例。

    Args:
        name: 後端名稱（``"nemotron3"``、``"pyannote-community-1"``、``"none"``）。

    Returns:
        對應的 ``DiarizationBackend`` 實例。

    Raises:
        KeyError: 名稱不在登錄表中。
    """
    if name not in _REGISTRY:
        available = "、".join(_REGISTRY)
        raise KeyError(
            f"未知的說話者辨識後端：{name!r}。可用後端：{available}"
        )
    return _REGISTRY[name]


def list_backends() -> list[str]:
    """回傳所有已登錄的後端名稱清單。"""
    return list(_REGISTRY)


def _run_diarization_subprocess(
    backend_name: str,
    wav_path: Path,
    *,
    num_speakers: int | None = None,
    cancel_token: CancelToken | None = None,
) -> tuple[list[SpeakerTurn], dict[str, list[float]]]:
    """於獨立子程序執行本機說話者辨識（Mac／CUDA），僅以暫存 JSON 傳遞非敏感輸入與結果。"""
    if cancel_token is not None:
        cancel_token.raise_if_cancelled()

    with tempfile.TemporaryDirectory(prefix="diarize_") as tmpdir:
        tmp = Path(tmpdir)
        task_json = tmp / "task.json"
        out_path = tmp / "result.json"
        err_log = tmp / "stderr.log"

        # 絕不將 HF_TOKEN 或任何憑證寫入暫存檔；認證資訊僅透過子程序環境變數傳遞。
        task_data = {
            "backend": backend_name,
            "wav_path": str(wav_path),
            "num_speakers": num_speakers,
            "out_path": str(out_path),
        }
        task_json.write_text(json.dumps(task_data, ensure_ascii=False), encoding="utf-8")

        worker_script = Path(__file__).parent / "_diarization_worker.py"
        proc: subprocess.Popen[Any] | None = None
        unregister: Callable[[], None] | None = None
        try:
            with open(err_log, "wb") as err_f:
                proc = subprocess.Popen(  # noqa: S603
                    [sys.executable, str(worker_script), str(task_json)],
                    stdout=subprocess.DEVNULL,
                    stderr=err_f,
                    env=os.environ.copy(),
                )
            if cancel_token is not None:
                proc_ref = proc
                unregister = cancel_token.register_hook(
                    lambda: terminate_process(proc_ref, grace_sec=1.5)
                )
            try:
                proc.wait()
            except BaseException:
                terminate_process(proc, grace_sec=1.5)
                raise
            finally:
                if unregister is not None:
                    unregister()
                    unregister = None
        finally:
            if unregister is not None:
                unregister()
            if proc is not None and proc.poll() is None:
                terminate_process(proc, grace_sec=1.5)

        if cancel_token is not None and cancel_token.is_cancelled:
            cancel_token.raise_if_cancelled()

        if out_path.is_file():
            payload = json.loads(out_path.read_text(encoding="utf-8"))
            if payload.get("error"):
                raise RuntimeError(str(payload["error"]))
            if proc.returncode != 0:
                raise RuntimeError(f"說話者辨識子程序失敗（exit {proc.returncode}）")
            turns = [
                SpeakerTurn(
                    speaker=str(t["speaker"]),
                    start=float(t["start"]),
                    end=float(t["end"]),
                )
                for t in (payload.get("turns") or [])
            ]
            embeddings = {
                str(k): [float(x) for x in v]
                for k, v in (payload.get("embeddings") or {}).items()
            }
            return turns, embeddings

        stderr_tail = err_log.read_text(encoding="utf-8", errors="replace")[-200:] if err_log.is_file() else ""
        raise RuntimeError(f"說話者辨識子程序未產生結果（exit {proc.returncode}）：{stderr_tail}")


# 保留舊名稱別名以維持既有呼叫端與測試相容。
_run_mac_diarization_subprocess = _run_diarization_subprocess


def run_diarization_with_embeddings(
    backend: DiarizationBackend,
    wav_path: Path,
    num_speakers: int | None = None,
    cancel_token: CancelToken | None = None,
) -> tuple[list[SpeakerTurn], dict[str, list[float]]]:
    """統一執行說話者辨識，若後端支援則同時取回各標籤的 L2 正規化原生向量。"""
    if cancel_token is not None:
        cancel_token.raise_if_cancelled()
    fn = getattr(backend, "diarize_with_embeddings", None)
    if callable(fn):
        kwargs: dict[str, Any] = {"num_speakers": num_speakers}
        if cancel_token is not None and accepts_cancel_token(fn):
            kwargs["cancel_token"] = cancel_token
        return fn(wav_path, **kwargs)
    kwargs = {"num_speakers": num_speakers}
    if cancel_token is not None and accepts_cancel_token(backend.diarize):
        kwargs["cancel_token"] = cancel_token
    return backend.diarize(wav_path, **kwargs), {}
