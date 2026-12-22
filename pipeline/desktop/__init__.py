"""跨平台桌面啟動器與分離式運行期套件。

本套件不於頂層匯入重型機器學習套件，並採延遲匯出（PEP 562）以避免執行
``python -m pipeline.desktop.runtime`` 時觸發 ``runpy`` 的 ``RuntimeWarning``。
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from pipeline.desktop.runtime import (
        DEFAULT_BASE_EXTRAS,
        DEFAULT_CUDA_INDEX_URL,
        VALID_GPU_MODES,
        CommandResult,
        GpuInstallResult,
        RuntimeManager,
        RuntimeManagerError,
        RuntimeMeta,
        RuntimePaths,
        SyncResult,
        build_subprocess_env,
        main,
        read_runtime_meta,
        resolve_runtime_paths,
        user_config_dir,
        user_data_dir,
        venv_python_path,
        write_runtime_meta,
    )

__all__ = [
    "DEFAULT_BASE_EXTRAS",
    "DEFAULT_CUDA_INDEX_URL",
    "VALID_GPU_MODES",
    "CommandResult",
    "GpuInstallResult",
    "RuntimeManager",
    "RuntimeManagerError",
    "RuntimeMeta",
    "RuntimePaths",
    "SyncResult",
    "build_subprocess_env",
    "main",
    "read_runtime_meta",
    "resolve_runtime_paths",
    "user_config_dir",
    "user_data_dir",
    "venv_python_path",
    "write_runtime_meta",
]


def __getattr__(name: str) -> Any:
    if name in __all__:
        from pipeline.desktop import runtime as _runtime  # noqa: PLC0415

        return getattr(_runtime, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    return sorted([*globals(), *__all__])
