"""說話者辨識後端介面與登錄表（spec §6）。

登錄表包含兩組後端：
- **Mac 佔位後端**（ticket 16 實作真實模型）：``nemotron3``、``pyannote-community-1``。
- **CUDA 後端**（ticket 05 實作）：``nemotron3-cuda``、``pyannote-community-1-cuda``。
- **無說話者辨識**：``none``（回傳空清單，觸發靜音切分退回路徑）。

CUDA 後端真實模型呼叫由 ticket 05 完成；延遲 import torch/transformers。
Mac 佔位後端（``nemotron3``、``pyannote-community-1``）仍指向 ticket 16。

舊的 ``pipeline/diarization.py``（pyannote 3.1 路徑）**不更動**，
仍供現行 CLI（``meeting_pipeline.py``）使用；本模組為新架構的後端層。

後端名稱：
- ``"nemotron3"``：Mac 佔位，ticket 16 實作
- ``"pyannote-community-1"``：Mac 佔位，ticket 16 實作
- ``"nemotron3-cuda"``：CUDA nvidia/Nemotron-3-Diarization（無需 HF_TOKEN）
- ``"pyannote-community-1-cuda"``：CUDA pyannote.audio 4.x + speaker-diarization-community-1
- ``"none"``：不進行說話者辨識，回傳空清單（觸發靜音切分退回路徑）
"""

from __future__ import annotations

from pathlib import Path
from typing import Protocol, runtime_checkable

from pipeline.models import SpeakerTurn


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


class _Nemotron3Backend:
    """Nemotron-3-Diarization 後端（真實呼叫由 ticket 16 實作）。

    M0 實測（docs/notes/2026-12-10-m0-mac-engine-findings.md §4.1）：
    - 裝置：``.to("mps")``（device_map 不可用）
    - 輸出格式：``[{"Start": float, "End": float, "Speaker": int}, ...]``
    """

    name: str = "nemotron3"

    def diarize(
        self,
        wav_path: Path,
        num_speakers: int | None = None,
    ) -> list[SpeakerTurn]:
        raise NotImplementedError(
            "Nemotron-3-Diarization 後端的真實模型呼叫由 ticket 16 實作；"
            "請等待 ticket 16 完成後再使用此後端。"
        )


class _PyannoteCommunity1Backend:
    """pyannote/speaker-diarization-community-1 後端（真實呼叫由 ticket 16 實作）。

    注意：需使用者在 HuggingFace 接受 pyannote/speaker-diarization-community-1 條款，
    並設定 HF_TOKEN 環境變數。
    """

    name: str = "pyannote-community-1"

    def diarize(
        self,
        wav_path: Path,
        num_speakers: int | None = None,
    ) -> list[SpeakerTurn]:
        raise NotImplementedError(
            "pyannote-community-1 後端的真實模型呼叫由 ticket 16 實作；"
            "請等待 ticket 16 完成後再使用此後端。"
            "此後端需在 HuggingFace 接受 pyannote/speaker-diarization-community-1 條款，"
            "並設定 HF_TOKEN 環境變數。"
        )


class _NoneBackend:
    """無說話者辨識後端：直接回傳空清單，觸發靜音切分退回路徑（spec §4 步驟 3）。"""

    name: str = "none"

    def diarize(
        self,
        wav_path: Path,
        num_speakers: int | None = None,
    ) -> list[SpeakerTurn]:
        return []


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
        model_id = "nvidia/Nemotron-3-Diarization"
        processor = None
        model = None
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

            with torch.inference_mode():
                logits = model(**inputs).logits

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
            if model is not None:
                del model
            if processor is not None:
                del processor
            gc.collect()
            if torch.cuda.is_available():
                torch.cuda.empty_cache()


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
        import gc  # noqa: PLC0415
        import os  # noqa: PLC0415

        import torch  # noqa: PLC0415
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

            diarization = pipeline_inst(str(wav_path), **diarization_kwargs)

            turns: list[SpeakerTurn] = []
            for turn, _, speaker in diarization.itertracks(yield_label=True):
                turns.append(
                    SpeakerTurn(
                        speaker=speaker,
                        start=turn.start,
                        end=turn.end,
                    )
                )
            return sorted(turns, key=lambda t: t.start)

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
