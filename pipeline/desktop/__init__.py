"""跨平台桌面啟動器與分離式運行期套件。

本套件不於頂層匯入重型機器學習套件或選用 GUI 套件，並採延遲匯出（PEP 562）以避免執行
``python -m pipeline.desktop.runtime`` 或 ``python -m pipeline.desktop.launcher`` 時
觸發 ``runpy`` 的 ``RuntimeWarning``。
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from pipeline.desktop.launcher import (
        DEFAULT_HOST,
        DEFAULT_PORT_END,
        DEFAULT_PORT_START,
        TRAY_MENU_LABELS,
        DesktopLauncher,
        LauncherError,
        LockInfo,
        QueueBusyStatus,
        QuitResult,
        StartResult,
        find_available_port,
        parse_queue_busy_status,
        read_lock_file,
        remove_lock_file_if_owned,
        run_tray_or_wait,
        write_lock_file,
    )
    from pipeline.desktop.launcher import main as launcher_main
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

_RUNTIME_EXPORTS: dict[str, str] = {
    "DEFAULT_BASE_EXTRAS": "DEFAULT_BASE_EXTRAS",
    "DEFAULT_CUDA_INDEX_URL": "DEFAULT_CUDA_INDEX_URL",
    "VALID_GPU_MODES": "VALID_GPU_MODES",
    "CommandResult": "CommandResult",
    "GpuInstallResult": "GpuInstallResult",
    "RuntimeManager": "RuntimeManager",
    "RuntimeManagerError": "RuntimeManagerError",
    "RuntimeMeta": "RuntimeMeta",
    "RuntimePaths": "RuntimePaths",
    "SyncResult": "SyncResult",
    "build_subprocess_env": "build_subprocess_env",
    "main": "main",
    "read_runtime_meta": "read_runtime_meta",
    "resolve_runtime_paths": "resolve_runtime_paths",
    "user_config_dir": "user_config_dir",
    "user_data_dir": "user_data_dir",
    "venv_python_path": "venv_python_path",
    "write_runtime_meta": "write_runtime_meta",
}

_LAUNCHER_EXPORTS: dict[str, str] = {
    "DEFAULT_HOST": "DEFAULT_HOST",
    "DEFAULT_PORT_END": "DEFAULT_PORT_END",
    "DEFAULT_PORT_START": "DEFAULT_PORT_START",
    "TRAY_MENU_LABELS": "TRAY_MENU_LABELS",
    "DesktopLauncher": "DesktopLauncher",
    "LauncherError": "LauncherError",
    "LockInfo": "LockInfo",
    "QueueBusyStatus": "QueueBusyStatus",
    "QuitResult": "QuitResult",
    "StartResult": "StartResult",
    "find_available_port": "find_available_port",
    "launcher_main": "main",
    "parse_queue_busy_status": "parse_queue_busy_status",
    "read_lock_file": "read_lock_file",
    "remove_lock_file_if_owned": "remove_lock_file_if_owned",
    "run_tray_or_wait": "run_tray_or_wait",
    "write_lock_file": "write_lock_file",
}

__all__ = sorted([*_RUNTIME_EXPORTS, *_LAUNCHER_EXPORTS])


def __getattr__(name: str) -> Any:
    if name in _RUNTIME_EXPORTS:
        from pipeline.desktop import runtime as _runtime  # noqa: PLC0415

        return getattr(_runtime, _RUNTIME_EXPORTS[name])
    if name in _LAUNCHER_EXPORTS:
        from pipeline.desktop import launcher as _launcher  # noqa: PLC0415

        return getattr(_launcher, _LAUNCHER_EXPORTS[name])
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    return sorted([*globals(), *__all__])
