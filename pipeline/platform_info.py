"""統一跨平台能力偵測模組（頂層絕不匯入重型機器學習套件）。

集中封裝作業系統、加速器（``mac``／``cuda``／``cpu``）、``runtime_label``、
按需轉錄環境檢查、跨平台實體記憶體查詢，以及依加速器對應本機 ``Engine``
執行期模組與 HuggingFace 模型快取識別碼。
"""

from __future__ import annotations

import ctypes
import importlib.util
import os
import platform
import subprocess
import sys
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any, Literal

Accelerator = Literal["mac", "cuda", "cpu"]

_CUDA_LOCAL_ENGINES = ("cohere", "breeze", "qwen3")
_MAC_ENGINE_RUNTIME_MODULES: dict[str, str] = {
    "cohere": "mlx_audio",
    "breeze": "mlx_whisper",
    "qwen3": "qwen3_asr_mlx",
    "whisper": "mlx_whisper",
}
_CUDA_ENGINE_RUNTIME_MODULES: dict[str, str] = {
    "cohere": "transformers",
    "breeze": "transformers",
    "qwen3": "transformers",
}
_DIARIZATION_RUNTIME_MODULES: dict[str, str] = {
    "nemotron3": "transformers",
    "pyannote-community-1": "pyannote.audio",
}


@dataclass(frozen=True)
class PlatformSnapshot:
    """當前執行主機的平台與加速器快照。"""

    os_platform: str
    accelerator: Accelerator


def _is_cuda_available() -> bool:
    """延遲匯入 ``torch`` 偵測 CUDA 是否可用，失敗時一律回傳 False。"""
    try:
        import torch  # noqa: PLC0415

        return bool(torch.cuda.is_available())
    except Exception:
        return False


def detect_accelerator() -> Accelerator:
    """自動偵測目前主機加速器：``mac``、``cuda`` 或 ``cpu``。"""
    if sys.platform == "darwin" and platform.machine() == "arm64":
        return "mac"
    if _is_cuda_available():
        return "cuda"
    return "cpu"


def get_platform_snapshot() -> PlatformSnapshot:
    """取得當前作業系統與加速器快照。"""
    return PlatformSnapshot(
        os_platform=sys.platform,
        accelerator=detect_accelerator(),
    )


def runtime_label(snapshot: PlatformSnapshot | None = None) -> str:
    """產生寫入 ``raw_asr.json`` 的 ``engines.runtime`` 平台標籤。"""
    snap = snapshot if snapshot is not None else get_platform_snapshot()
    if snap.accelerator == "mac":
        return "mlx (mac)"
    return f"{snap.accelerator} ({snap.os_platform})"


def is_pure_cloud_selection(
    engines: Iterable[str] | None,
    diarization: str | None,
) -> bool:
    """判斷是否為純雲端轉錄組合（所有選用 ``Engine`` 皆為 ``asr:*`` 且關閉說話者辨識）。"""
    if engines is None or diarization != "none":
        return False
    selected = list(engines)
    return bool(selected) and all(name.startswith("asr:") for name in selected)


def _check_mac_env(
    engines: list[str] | None,
    diarization: str | None,
    find_spec_fn: Callable[[str], Any],
) -> tuple[bool, list[str]]:
    """macOS Apple Silicon 本機套件按需檢查（保留零參數完整檢查相容性）。"""
    if engines is None and diarization is None:
        required = [
            ("mlx", "mlx"),
            ("mlx_audio", "mlx-audio"),
            ("mlx_whisper", "mlx-whisper"),
            ("torch", "torch>=2.15"),
            ("torchaudio", "torchaudio>=2.11"),
            ("pyannote.audio", "pyannote.audio>=4.2"),
            ("qwen3_asr_mlx", "qwen3-asr-mlx"),
            ("transformers", "transformers>=5.27"),
        ]
        missing = [package for module, package in required if find_spec_fn(module) is None]
        return len(missing) == 0, missing

    selected = ["cohere", "breeze", "qwen3"] if engines is None else engines
    backend = "nemotron3" if diarization is None else diarization
    required = []

    def _add(module: str, package: str) -> None:
        if (module, package) not in required:
            required.append((module, package))

    if "cohere" in selected:
        _add("mlx_audio", "mlx-audio")
    if "breeze" in selected or "whisper" in selected:
        _add("mlx", "mlx")
        _add("mlx_whisper", "mlx-whisper")
    if "qwen3" in selected:
        _add("mlx", "mlx")
        _add("qwen3_asr_mlx", "qwen3-asr-mlx")
    if backend == "nemotron3":
        _add("torch", "torch>=2.15")
        _add("torchaudio", "torchaudio>=2.11")
        _add("transformers", "transformers>=5.27")
    elif backend == "pyannote-community-1":
        _add("torch", "torch>=2.15")
        _add("torchaudio", "torchaudio>=2.11")
        _add("pyannote.audio", "pyannote.audio>=4.2")
    elif engines is None:
        _add("pyannote.audio", "pyannote.audio>=4.2")

    missing = [package for module, package in required if find_spec_fn(module) is None]
    return len(missing) == 0, missing


def _check_cuda_env(
    engines: list[str] | None,
    diarization: str | None,
    find_spec_fn: Callable[[str], Any],
) -> tuple[bool, list[str]]:
    """NVIDIA CUDA 本機套件按需檢查。"""
    selected = list(_CUDA_LOCAL_ENGINES) if engines is None else engines
    backend = "nemotron3" if diarization is None else diarization
    required: list[tuple[str, str]] = []
    errors: list[str] = []

    def _add(module: str, package: str) -> None:
        if (module, package) not in required:
            required.append((module, package))

    if "whisper" in selected:
        errors.append("whisper 僅支援 macOS Apple Silicon MLX，CUDA 環境請改用 cohere、breeze、qwen3 或雲端 ASR")

    if any(name in _CUDA_LOCAL_ENGINES for name in selected):
        _add("torch", "torch")
        _add("transformers", "transformers")
        _add("accelerate", "accelerate")
        _add("soundfile", "soundfile")

    if backend == "nemotron3":
        _add("torch", "torch")
        _add("torchaudio", "torchaudio")
        _add("transformers", "transformers")
    elif backend == "pyannote-community-1":
        _add("torch", "torch")
        _add("torchaudio", "torchaudio")
        _add("pyannote.audio", "pyannote.audio")

    missing = [package for module, package in required if find_spec_fn(module) is None]
    all_missing = [*errors, *missing]
    return len(all_missing) == 0, all_missing


def check_transcription_env(
    engines: list[str] | None = None,
    diarization: str | None = None,
    *,
    snapshot: PlatformSnapshot | None = None,
    find_spec_fn: Callable[[str], Any] | None = None,
) -> tuple[bool, list[str]]:
    """依實際選用的 ``Engine`` 與說話者辨識後端執行按需環境檢查。

    純雲端組合（所有 ``Engine`` 皆為 ``asr:*`` 且 ``diarization == "none"``）
    於任何作業系統一律回傳 ``(True, [])``。
    """
    if is_pure_cloud_selection(engines, diarization):
        return True, []

    snap = snapshot if snapshot is not None else get_platform_snapshot()
    finder = find_spec_fn if find_spec_fn is not None else importlib.util.find_spec

    if snap.accelerator == "mac":
        return _check_mac_env(engines, diarization, finder)
    if snap.accelerator == "cuda":
        return _check_cuda_env(engines, diarization, finder)

    # CPU / 無 GPU 環境：明確提示需 Apple Silicon 或 NVIDIA CUDA，或改用純雲端組合。
    missing: list[str] = []
    if engines is not None and "whisper" in engines:
        missing.append("whisper 僅支援 macOS Apple Silicon MLX")
    missing.append(
        f"目前主機（{snap.os_platform} / cpu）無可用 Apple Silicon 或 NVIDIA CUDA 加速器；"
        "本機轉錄與說話者辨識需具備 GPU，或改用雲端 ASR（asr:*）並關閉說話者辨識（none）"
    )
    return False, missing


def engine_runtime_modules(accelerator: Accelerator | str) -> dict[str, str]:
    """回傳指定加速器下各本機 ``Engine`` 用於 ``find_spec`` 檢查的執行期套件名稱。"""
    if accelerator == "mac":
        return dict(_MAC_ENGINE_RUNTIME_MODULES)
    if accelerator == "cuda":
        return dict(_CUDA_ENGINE_RUNTIME_MODULES)
    return {}


def diarization_runtime_modules() -> dict[str, str]:
    """回傳各說話者辨識後端用於 ``find_spec`` 檢查的執行期套件名稱。"""
    return dict(_DIARIZATION_RUNTIME_MODULES)


def status_model_ids(accelerator: Accelerator | str | None = None) -> dict[str, str]:
    """系統狀態使用的 HuggingFace 模型 ID，直接取自對應加速器引擎模組與說話者辨識後端。"""
    from pipeline import diarization_backends  # noqa: PLC0415

    resolved = accelerator if accelerator is not None else detect_accelerator()
    if resolved == "cpu":
        return {}
    if resolved == "cuda":
        from pipeline.engines.cuda import breeze, cohere, qwen3  # noqa: PLC0415
    else:
        from pipeline.engines.mac import breeze, cohere, qwen3  # noqa: PLC0415

    return {
        "cohere": cohere.DEFAULT_MODEL_ID,
        "breeze": breeze.DEFAULT_MODEL_ID,
        "qwen3": qwen3.DEFAULT_MODEL_ID,
        "nemotron3": diarization_backends.NEMOTRON3_MODEL_ID,
        "pyannote-community-1": "pyannote/speaker-diarization-community-1",
    }


def builtin_engine_capabilities(accelerator: Accelerator | str | None = None) -> list[dict[str, Any]]:
    """回傳內建本機 ``Engine`` 能力中繼資料，依加速器反映真實 ``supports_word_timestamps``。"""
    resolved = accelerator if accelerator is not None else detect_accelerator()
    if resolved == "cpu":
        return [
            {
                "name": "cohere",
                "effective_locality": "local",
                "supports_biasing": False,
                "supports_word_timestamps": False,
                "supports_auto_language": False,
            },
            {
                "name": "breeze",
                "effective_locality": "local",
                "supports_biasing": True,
                "supports_word_timestamps": False,
                "supports_auto_language": True,
            },
            {
                "name": "qwen3",
                "effective_locality": "local",
                "supports_biasing": True,
                "supports_word_timestamps": False,
                "supports_auto_language": True,
            },
        ]
    if resolved == "cuda":
        from pipeline.engines.cuda.breeze import BreezeCudaEngine  # noqa: PLC0415
        from pipeline.engines.cuda.cohere import CohereCudaEngine  # noqa: PLC0415
        from pipeline.engines.cuda.qwen3 import Qwen3CudaEngine  # noqa: PLC0415

        classes = (CohereCudaEngine, BreezeCudaEngine, Qwen3CudaEngine)
    else:
        from pipeline.engines.mac.breeze import BreezeMacEngine  # noqa: PLC0415
        from pipeline.engines.mac.cohere import CohereMacEngine  # noqa: PLC0415
        from pipeline.engines.mac.qwen3 import Qwen3MacEngine  # noqa: PLC0415

        classes = (CohereMacEngine, BreezeMacEngine, Qwen3MacEngine)

    auto_lang = {"cohere": False, "breeze": True, "qwen3": True}
    return [
        {
            "name": cls.name,
            "effective_locality": "local",
            "supports_biasing": bool(cls.supports_biasing),
            "supports_word_timestamps": bool(cls.supports_word_timestamps),
            "supports_auto_language": auto_lang[cls.name],
        }
        for cls in classes
    ]


class _MemoryStatusEx(ctypes.Structure):
    """Windows ``MEMORYSTATUSEX`` 結構定義（供無 ``psutil`` 時查詢實體記憶體）。"""

    _fields_ = [
        ("dwLength", ctypes.c_ulong),
        ("dwMemoryLoad", ctypes.c_ulong),
        ("ullTotalPhys", ctypes.c_ulonglong),
        ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


def _get_windows_memory_ctypes() -> tuple[int, int]:
    """透過標準庫 ``ctypes`` 呼叫 ``kernel32.GlobalMemoryStatusEx`` 讀取實體記憶體。"""
    win_dll_cls = getattr(ctypes, "WinDLL", None)
    if win_dll_cls is None:
        return 0, 0
    status = _MemoryStatusEx()
    status.dwLength = ctypes.sizeof(_MemoryStatusEx)
    kernel32 = win_dll_cls("kernel32", use_last_error=True)
    global_memory_status_ex = kernel32.GlobalMemoryStatusEx
    global_memory_status_ex.argtypes = [ctypes.POINTER(_MemoryStatusEx)]
    global_memory_status_ex.restype = ctypes.c_int
    if not global_memory_status_ex(ctypes.byref(status)):
        return 0, 0
    total = int(status.ullTotalPhys)
    avail = int(status.ullAvailPhys)
    return total, max(0, total - avail)


def get_system_memory() -> tuple[int, int]:
    """回傳 ``(total_bytes, used_bytes)``；優先 ``psutil``，Windows 退回 ``GlobalMemoryStatusEx``。"""
    try:
        import psutil  # type: ignore[import-untyped]  # noqa: PLC0415

        vm = psutil.virtual_memory()
        return int(vm.total), int(vm.used)
    except Exception:
        pass

    if sys.platform == "win32":
        try:
            return _get_windows_memory_ctypes()
        except Exception:
            return 0, 0

    try:
        total = int(os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE"))
    except Exception:
        total = 0

    used = 0
    if sys.platform == "darwin":
        try:
            out = subprocess.check_output(
                ["vm_stat"],
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=5,
            )
            pages_used = 0
            page_size_local = 4096
            for line in out.splitlines():
                if "page size of" in line.lower():
                    parts = line.split()
                    for i, part in enumerate(parts):
                        if part == "bytes" and i > 0:
                            try:
                                page_size_local = int(parts[i - 1])
                            except ValueError:
                                pass
                for key in ("Pages active:", "Pages wired down:", "Pages occupied by compressor:"):
                    if line.startswith(key):
                        try:
                            pages_used += int(line.split(":")[1].strip().rstrip("."))
                        except (ValueError, IndexError):
                            pass
            used = pages_used * page_size_local
        except Exception:
            pass

    return total, used
