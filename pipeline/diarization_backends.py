"""說話者辨識後端介面與登錄表（spec §6）。

真實模型呼叫由 ticket 16 實作；目前各後端（除 ``none`` 外）均為佔位實作，
呼叫 ``diarize()`` 時拋 ``NotImplementedError``，錯誤訊息指向 ticket 16。

舊的 ``pipeline/diarization.py``（pyannote 3.1 路徑）**不更動**，
仍供現行 CLI（``meeting_pipeline.py``）使用；本模組為新架構的後端層。

後端名稱：
- ``"nemotron3"``：nvidia/Nemotron-3-Diarization（預設；無需 HF_TOKEN）
- ``"pyannote-community-1"``：pyannote.audio 4.x + pyannote/speaker-diarization-community-1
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


_REGISTRY: dict[str, DiarizationBackend] = {
    "nemotron3": _Nemotron3Backend(),
    "pyannote-community-1": _PyannoteCommunity1Backend(),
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
