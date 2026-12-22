"""分離式運行期管理與按需本機 GPU 套件安裝器單元測試。"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Sequence

import pytest

from pipeline.desktop import (
    DEFAULT_BASE_EXTRAS,
    DEFAULT_CUDA_INDEX_URL,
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
)


class FakeRunner:
    """記錄所有呼叫指令與環境變數的假執行器（不接觸網路與真實 uv）。"""

    def __init__(self, handler=None) -> None:
        self.calls: list[tuple[tuple[str, ...], dict[str, str]]] = []
        self._handler = handler

    def __call__(self, cmd: Sequence[str], env: dict[str, str]) -> CommandResult:
        cmd_tuple = tuple(cmd)
        self.calls.append((cmd_tuple, dict(env)))
        if self._handler is not None:
            return self._handler(cmd_tuple, env)
        return CommandResult(returncode=0, stdout="ok", stderr="")


def _make_which(mapping: dict[str, str | None]):
    def _which(name: str) -> str | None:
        return mapping.get(name)

    return _which


def _make_paths(tmp_path: Path, *, platform: str = "win32") -> RuntimePaths:
    home = tmp_path / "home"
    if platform == "win32":
        env = {"LOCALAPPDATA": str(tmp_path / "localappdata")}
    elif platform == "darwin":
        env = {}
    else:
        env = {"XDG_DATA_HOME": str(tmp_path / "xdg_data")}
    return resolve_runtime_paths(platform=platform, env=env, home=home)


# ---------------------------------------------------------------------------
# 目錄解析與三層分離測試
# ---------------------------------------------------------------------------


def test_resolve_runtime_paths_windows(tmp_path: Path) -> None:
    home = tmp_path / "user"
    local_app_data = tmp_path / "LocalAppData"
    paths = resolve_runtime_paths(
        platform="win32",
        env={"LOCALAPPDATA": str(local_app_data)},
        home=home,
    )
    expected_runtime = local_app_data / "MeetingSTT" / "runtime"
    assert paths.runtime_dir == expected_runtime
    assert paths.venv_dir == expected_runtime / ".venv"
    assert paths.meta_path == expected_runtime / "runtime_meta.json"
    assert paths.logs_dir == expected_runtime / "logs"
    assert paths.lock_path == expected_runtime / "launcher.lock"
    assert paths.runtime_dir != user_config_dir(home=home)
    assert paths.runtime_dir != user_data_dir(home=home)


def test_resolve_runtime_paths_windows_fallback_without_localappdata(tmp_path: Path) -> None:
    home = tmp_path / "user"
    paths = resolve_runtime_paths(platform="win32", env={}, home=home)
    assert paths.runtime_dir == home / "AppData" / "Local" / "MeetingSTT" / "runtime"


def test_resolve_runtime_paths_windows_fallback_blank_localappdata(tmp_path: Path) -> None:
    home = tmp_path / "user"
    paths = resolve_runtime_paths(platform="win32", env={"LOCALAPPDATA": "   "}, home=home)
    assert paths.runtime_dir == home / "AppData" / "Local" / "MeetingSTT" / "runtime"


def test_resolve_runtime_paths_macos(tmp_path: Path) -> None:
    home = tmp_path / "mac_home"
    paths = resolve_runtime_paths(platform="darwin", env={}, home=home)
    expected_runtime = home / "Library" / "Application Support" / "MeetingSTT" / "runtime"
    assert paths.runtime_dir == expected_runtime
    assert paths.venv_dir == expected_runtime / ".venv"
    assert paths.meta_path == expected_runtime / "runtime_meta.json"
    assert paths.logs_dir == expected_runtime / "logs"
    assert paths.lock_path == expected_runtime / "launcher.lock"
    assert paths.runtime_dir != user_config_dir(home=home)
    assert paths.runtime_dir != user_data_dir(home=home)


def test_resolve_runtime_paths_linux_default_and_xdg(tmp_path: Path) -> None:
    home = tmp_path / "linux_home"
    default_paths = resolve_runtime_paths(platform="linux", env={}, home=home)
    assert default_paths.runtime_dir == home / ".local" / "share" / "meeting-stt" / "runtime"
    assert default_paths.runtime_dir != user_config_dir(home=home)
    assert default_paths.runtime_dir != user_data_dir(home=home)

    xdg = tmp_path / "custom_xdg"
    xdg_paths = resolve_runtime_paths(platform="linux", env={"XDG_DATA_HOME": str(xdg)}, home=home)
    assert xdg_paths.runtime_dir == xdg / "meeting-stt" / "runtime"
    assert xdg_paths.runtime_dir != user_config_dir(home=home)
    assert xdg_paths.runtime_dir != user_data_dir(home=home)


def test_venv_python_path_by_platform(tmp_path: Path) -> None:
    venv = tmp_path / ".venv"
    assert venv_python_path(venv, platform="win32") == venv / "Scripts" / "python.exe"
    assert venv_python_path(venv, platform="darwin") == venv / "bin" / "python"
    assert venv_python_path(venv, platform="linux") == venv / "bin" / "python"


def test_user_config_and_data_dirs_match_repo_convention(tmp_path: Path) -> None:
    home = tmp_path / "h"
    assert user_config_dir(home=home) == home / ".config" / "meeting-stt"
    assert user_data_dir(home=home) == home / ".local" / "share" / "meeting-stt"


def test_build_subprocess_env_sets_utf8_and_prepends_bin_dir(tmp_path: Path) -> None:
    bin_dir = tmp_path / "bundled_bin"
    env = build_subprocess_env(base_env={"PATH": "/usr/bin"}, bin_dir=bin_dir)
    assert env["PYTHONUTF8"] == "1"
    parts = env["PATH"].split(os.pathsep)
    assert parts[0] == str(bin_dir)
    assert parts[1] == "/usr/bin"


# ---------------------------------------------------------------------------
# RuntimeManager.sync 測試
# ---------------------------------------------------------------------------


def test_sync_first_time_creates_venv_installs_base_extras_and_writes_meta(tmp_path: Path) -> None:
    paths = _make_paths(tmp_path, platform="win32")
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    bin_dir = tmp_path / "bin"
    runner = FakeRunner()
    manager = RuntimeManager(
        paths,
        runner=runner,
        platform="win32",
        machine="amd64",
        which_fn=_make_which({"uv": "C:/bundled/uv.exe"}),
        python_version_fn=lambda _py: "3.12",
        bin_dir=bin_dir,
    )

    result = manager.sync(
        app_dir,
        app_version="0.2.0",
        python_path="C:/bundled/python.exe",
    )

    assert isinstance(result, SyncResult)
    assert result.ok is True
    assert result.rebuilt is True
    assert paths.logs_dir.is_dir()
    assert len(runner.calls) == 2

    venv_cmd, venv_env = runner.calls[0]
    assert venv_cmd == ("C:/bundled/uv.exe", "venv", "--python", "C:/bundled/python.exe", str(paths.venv_dir))
    assert venv_env["PYTHONUTF8"] == "1"
    assert venv_env["PATH"].split(os.pathsep)[0] == str(bin_dir)

    install_cmd, _ = runner.calls[1]
    assert install_cmd == (
        "C:/bundled/uv.exe",
        "pip",
        "install",
        "--python",
        str(venv_python_path(paths.venv_dir, platform="win32")),
        f"{app_dir}[{','.join(DEFAULT_BASE_EXTRAS)}]",
    )
    assert "--reinstall" not in install_cmd

    meta = read_runtime_meta(paths.meta_path)
    assert meta is not None
    assert meta.app_version == "0.2.0"
    assert meta.python_major_minor == "3.12"
    assert meta.gpu_mode == "cloud"
    assert meta.cuda_index_url is None
    assert meta.updated_at


def test_sync_upgrade_same_python_preserves_venv_and_gpu_mode(tmp_path: Path) -> None:
    paths = _make_paths(tmp_path, platform="win32")
    paths.venv_dir.mkdir(parents=True)
    gpu_marker = paths.venv_dir / "torch_cuda_marker.txt"
    gpu_marker.write_text("4.5GB-cuda", encoding="utf-8")
    paths.meta_path.write_text(
        json.dumps(
            {
                "app_version": "0.1.0",
                "python_major_minor": "3.12",
                "gpu_mode": "cuda",
                "cuda_index_url": "https://download.pytorch.org/whl/cu126",
                "updated_at": "2026-01-01T00:00:00+00:00",
            }
        ),
        encoding="utf-8",
    )

    app_dir = tmp_path / "app"
    app_dir.mkdir()
    runner = FakeRunner()
    manager = RuntimeManager(
        paths,
        runner=runner,
        platform="win32",
        machine="amd64",
        which_fn=_make_which({"uv": "/opt/uv"}),
        python_version_fn=lambda _py: "3.12",
    )

    result = manager.sync(app_dir, app_version="0.2.1", python_path="/opt/python3.12")

    assert result.ok is True
    assert result.rebuilt is False
    assert result.skipped is False
    assert gpu_marker.exists()
    assert gpu_marker.read_text(encoding="utf-8") == "4.5GB-cuda"

    # 不得呼叫 uv venv，只快速同步主程式與核心依賴，且升級時附加 --reinstall-package meeting-pipeline
    assert len(runner.calls) == 1
    install_cmd, _ = runner.calls[0]
    assert install_cmd[0:3] == ("/opt/uv", "pip", "install")
    assert "venv" not in install_cmd
    assert "--reinstall" not in install_cmd
    assert "--reinstall-package" in install_cmd
    idx = install_cmd.index("--reinstall-package")
    assert install_cmd[idx + 1] == "meeting-pipeline"

    meta = read_runtime_meta(paths.meta_path)
    assert meta is not None
    assert meta.app_version == "0.2.1"
    assert meta.python_major_minor == "3.12"
    assert meta.gpu_mode == "cuda"
    assert meta.cuda_index_url == "https://download.pytorch.org/whl/cu126"


def test_sync_python_minor_change_rebuilds_venv_and_resets_gpu_mode(tmp_path: Path) -> None:
    paths = _make_paths(tmp_path, platform="darwin")
    paths.venv_dir.mkdir(parents=True)
    old_marker = paths.venv_dir / "old_py311_marker.txt"
    old_marker.write_text("stale", encoding="utf-8")
    paths.meta_path.write_text(
        json.dumps(
            {
                "app_version": "0.1.0",
                "python_major_minor": "3.11",
                "gpu_mode": "mlx",
                "updated_at": "2026-01-01T00:00:00+00:00",
            }
        ),
        encoding="utf-8",
    )

    app_dir = tmp_path / "app"
    app_dir.mkdir()
    runner = FakeRunner()
    manager = RuntimeManager(
        paths,
        runner=runner,
        platform="darwin",
        machine="arm64",
        which_fn=_make_which({"uv": "/opt/uv"}),
        python_version_fn=lambda _py: "3.12",
    )

    result = manager.sync(app_dir, app_version="0.3.0", python_path="/opt/python3.12")

    assert result.ok is True
    assert result.rebuilt is True
    assert not old_marker.exists()
    assert runner.calls[0][0][0:2] == ("/opt/uv", "venv")

    meta = read_runtime_meta(paths.meta_path)
    assert meta is not None
    assert meta.app_version == "0.3.0"
    assert meta.python_major_minor == "3.12"
    assert meta.gpu_mode == "cloud"
    assert meta.cuda_index_url is None


def test_sync_corrupted_meta_triggers_safe_rebuild(tmp_path: Path) -> None:
    paths = _make_paths(tmp_path, platform="linux")
    paths.venv_dir.mkdir(parents=True)
    stale_marker = paths.venv_dir / "stale.txt"
    stale_marker.write_text("old", encoding="utf-8")
    paths.meta_path.write_text("{corrupted json!!!", encoding="utf-8")

    assert read_runtime_meta(paths.meta_path) is None

    app_dir = tmp_path / "app"
    app_dir.mkdir()
    runner = FakeRunner()
    manager = RuntimeManager(
        paths,
        runner=runner,
        platform="linux",
        machine="x86_64",
        which_fn=_make_which({"uv": "/usr/local/bin/uv"}),
        python_version_fn=lambda _py: "3.12",
    )

    result = manager.sync(app_dir, app_version="0.2.0", python_path="/usr/bin/python3.12")

    assert result.rebuilt is True
    assert not stale_marker.exists()
    assert runner.calls[0][0][0:2] == ("/usr/local/bin/uv", "venv")
    meta = read_runtime_meta(paths.meta_path)
    assert meta is not None
    assert meta.gpu_mode == "cloud"


def test_sync_missing_uv_raises_clear_traditional_chinese_error(tmp_path: Path) -> None:
    paths = _make_paths(tmp_path, platform="win32")
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    manager = RuntimeManager(
        paths,
        runner=FakeRunner(),
        platform="win32",
        machine="amd64",
        which_fn=_make_which({}),
        python_version_fn=lambda _py: "3.12",
    )

    with pytest.raises(RuntimeManagerError, match="uv"):
        manager.sync(app_dir, app_version="0.1.0", python_path="python3.12")


def test_sync_install_failure_does_not_overwrite_meta(tmp_path: Path) -> None:
    paths = _make_paths(tmp_path, platform="win32")
    paths.venv_dir.mkdir(parents=True)
    paths.meta_path.write_text(
        json.dumps(
            {
                "app_version": "0.1.0",
                "python_major_minor": "3.12",
                "gpu_mode": "cuda",
                "cuda_index_url": DEFAULT_CUDA_INDEX_URL,
                "updated_at": "2026-01-01T00:00:00+00:00",
            }
        ),
        encoding="utf-8",
    )
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    runner = FakeRunner(lambda _cmd, _env: CommandResult(returncode=1, stdout="", stderr="network error"))
    manager = RuntimeManager(
        paths,
        runner=runner,
        platform="win32",
        machine="amd64",
        which_fn=_make_which({"uv": "/opt/uv"}),
        python_version_fn=lambda _py: "3.12",
    )

    with pytest.raises(RuntimeManagerError, match="network error"):
        manager.sync(app_dir, app_version="0.2.0", python_path="python3.12")

    meta = read_runtime_meta(paths.meta_path)
    assert meta is not None
    assert meta.app_version == "0.1.0"
    assert meta.gpu_mode == "cuda"


# ---------------------------------------------------------------------------
# GPU 偵測與按需安裝測試
# ---------------------------------------------------------------------------


def test_detect_nvidia_gpu_true_false_and_missing(tmp_path: Path) -> None:
    paths = _make_paths(tmp_path, platform="win32")

    mgr_true = RuntimeManager(
        paths,
        runner=FakeRunner(lambda _c, _e: CommandResult(returncode=0, stdout="NVIDIA RTX 4090")),
        which_fn=_make_which({"nvidia-smi": "/usr/bin/nvidia-smi"}),
    )
    assert mgr_true.detect_nvidia_gpu() is True

    mgr_false = RuntimeManager(
        paths,
        runner=FakeRunner(lambda _c, _e: CommandResult(returncode=1, stdout="", stderr="no driver")),
        which_fn=_make_which({"nvidia-smi": "/usr/bin/nvidia-smi"}),
    )
    assert mgr_false.detect_nvidia_gpu() is False

    mgr_missing = RuntimeManager(
        paths,
        runner=FakeRunner(),
        which_fn=_make_which({"nvidia-smi": None}),
    )
    assert mgr_missing.detect_nvidia_gpu() is False


def test_install_gpu_windows_cuda_success_with_custom_index(tmp_path: Path) -> None:
    paths = _make_paths(tmp_path, platform="win32")
    paths.venv_dir.mkdir(parents=True)
    paths.meta_path.write_text(
        json.dumps(
            {
                "app_version": "0.2.0",
                "python_major_minor": "3.12",
                "gpu_mode": "cloud",
                "updated_at": "2026-01-01T00:00:00+00:00",
            }
        ),
        encoding="utf-8",
    )
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    runner = FakeRunner()
    manager = RuntimeManager(
        paths,
        runner=runner,
        platform="win32",
        machine="amd64",
        which_fn=_make_which({"uv": "C:/uv.exe", "nvidia-smi": "C:/nvidia-smi.exe"}),
    )

    custom_index = "https://download.pytorch.org/whl/cu126"
    result = manager.install_gpu(app_dir, cuda_index_url=custom_index)

    assert isinstance(result, GpuInstallResult)
    assert result.ok is True
    assert result.mode == "cuda"
    assert len(result.commands) == 2

    py = str(venv_python_path(paths.venv_dir, platform="win32"))
    assert result.commands[0] == (
        "C:/uv.exe",
        "pip",
        "install",
        "--python",
        py,
        "torch",
        "torchaudio",
        "--index-url",
        custom_index,
    )
    assert result.commands[1] == (
        "C:/uv.exe",
        "pip",
        "install",
        "--python",
        py,
        f"{app_dir}[cuda]",
    )

    meta = read_runtime_meta(paths.meta_path)
    assert meta is not None
    assert meta.gpu_mode == "cuda"
    assert meta.cuda_index_url == custom_index


def test_install_gpu_linux_without_nvidia_returns_failure_without_uv(tmp_path: Path) -> None:
    paths = _make_paths(tmp_path, platform="linux")
    paths.venv_dir.mkdir(parents=True)
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    runner = FakeRunner()
    manager = RuntimeManager(
        paths,
        runner=runner,
        platform="linux",
        machine="x86_64",
        which_fn=_make_which({"uv": "/usr/bin/uv", "nvidia-smi": None}),
    )

    result = manager.install_gpu(app_dir)

    assert result.ok is False
    assert result.mode == "cuda"
    assert "NVIDIA GPU" in result.message
    assert result.commands == ()
    assert runner.calls == []


def test_install_gpu_macos_arm64_installs_mac_extra(tmp_path: Path) -> None:
    paths = _make_paths(tmp_path, platform="darwin")
    paths.venv_dir.mkdir(parents=True)
    paths.meta_path.write_text(
        json.dumps(
            {
                "app_version": "0.2.0",
                "python_major_minor": "3.12",
                "gpu_mode": "cloud",
                "updated_at": "2026-01-01T00:00:00+00:00",
            }
        ),
        encoding="utf-8",
    )
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    runner = FakeRunner()
    manager = RuntimeManager(
        paths,
        runner=runner,
        platform="darwin",
        machine="arm64",
        which_fn=_make_which({"uv": "/opt/homebrew/bin/uv"}),
    )

    result = manager.install_gpu(app_dir)

    assert result.ok is True
    assert result.mode == "mlx"
    py = str(venv_python_path(paths.venv_dir, platform="darwin"))
    assert result.commands == (("/opt/homebrew/bin/uv", "pip", "install", "--python", py, f"{app_dir}[mac]"),)

    meta = read_runtime_meta(paths.meta_path)
    assert meta is not None
    assert meta.gpu_mode == "mlx"


def test_install_gpu_macos_intel_rejected(tmp_path: Path) -> None:
    paths = _make_paths(tmp_path, platform="darwin")
    paths.venv_dir.mkdir(parents=True)
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    runner = FakeRunner()
    manager = RuntimeManager(
        paths,
        runner=runner,
        platform="darwin",
        machine="x86_64",
        which_fn=_make_which({"uv": "/usr/local/bin/uv"}),
    )

    result = manager.install_gpu(app_dir)

    assert result.ok is False
    assert result.mode == "mlx"
    assert "Apple Silicon" in result.message
    assert result.commands == ()
    assert runner.calls == []


def test_install_gpu_failure_preserves_prior_gpu_mode_and_reports_stderr(tmp_path: Path) -> None:
    paths = _make_paths(tmp_path, platform="win32")
    paths.venv_dir.mkdir(parents=True)
    paths.meta_path.write_text(
        json.dumps(
            {
                "app_version": "0.2.0",
                "python_major_minor": "3.12",
                "gpu_mode": "cloud",
                "updated_at": "2026-01-01T00:00:00+00:00",
            }
        ),
        encoding="utf-8",
    )
    app_dir = tmp_path / "app"
    app_dir.mkdir()

    def _handler(cmd: tuple[str, ...], _env: dict[str, str]) -> CommandResult:
        if "nvidia-smi" in cmd[0]:
            return CommandResult(returncode=0, stdout="RTX 4070")
        return CommandResult(returncode=2, stdout="", stderr="No matching distribution for torch")

    manager = RuntimeManager(
        paths,
        runner=FakeRunner(_handler),
        platform="win32",
        machine="amd64",
        which_fn=_make_which({"uv": "C:/uv.exe", "nvidia-smi": "C:/nvidia-smi.exe"}),
    )

    result = manager.install_gpu(app_dir)

    assert result.ok is False
    assert result.mode == "cuda"
    assert "No matching distribution for torch" in result.message
    meta = read_runtime_meta(paths.meta_path)
    assert meta is not None
    assert meta.gpu_mode == "cloud"
    assert meta.cuda_index_url is None


def test_install_gpu_requires_existing_venv(tmp_path: Path) -> None:
    paths = _make_paths(tmp_path, platform="darwin")
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    manager = RuntimeManager(
        paths,
        runner=FakeRunner(),
        platform="darwin",
        machine="arm64",
        which_fn=_make_which({"uv": "/opt/uv"}),
    )

    result = manager.install_gpu(app_dir)

    assert result.ok is False
    assert "尚未建立運行期" in result.message


def test_install_gpu_rejects_blank_cuda_index_url(tmp_path: Path) -> None:
    paths = _make_paths(tmp_path, platform="win32")
    paths.venv_dir.mkdir(parents=True)
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    manager = RuntimeManager(
        paths,
        runner=FakeRunner(),
        platform="win32",
        machine="amd64",
        which_fn=_make_which({"uv": "C:/uv.exe", "nvidia-smi": "C:/nvidia-smi.exe"}),
    )

    result = manager.install_gpu(app_dir, cuda_index_url="   ")
    assert result.ok is False
    assert "cuda_index_url" in result.message


# ---------------------------------------------------------------------------
# CLI 入口測試
# ---------------------------------------------------------------------------


def test_cli_sync_and_install_gpu_exit_codes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import pipeline.desktop.runtime as runtime_mod

    app_dir = tmp_path / "app"
    app_dir.mkdir()
    runtime_dir = tmp_path / "rt"
    fake_runner = FakeRunner()

    class _PatchedManager(RuntimeManager):
        def __init__(self, paths: RuntimePaths, **kwargs) -> None:
            super().__init__(
                paths,
                runner=fake_runner,
                platform="darwin",
                machine="arm64",
                which_fn=_make_which({"uv": "/opt/uv"}),
                python_version_fn=lambda _py: "3.12",
                bin_dir=kwargs.get("bin_dir"),
            )

    monkeypatch.setattr(runtime_mod, "RuntimeManager", _PatchedManager)

    rc = main(
        [
            "sync",
            "--app-dir",
            str(app_dir),
            "--app-version",
            "0.2.0",
            "--runtime-dir",
            str(runtime_dir),
            "--extras",
            "win-cloud,desktop",
        ]
    )
    assert rc == 0
    assert (runtime_dir / "runtime_meta.json").is_file()
    # FakeRunner 不會真的建立 .venv 目錄，補上假目錄供後續 install-gpu 檢查
    (runtime_dir / ".venv").mkdir(parents=True, exist_ok=True)

    rc_gpu = main(
        [
            "install-gpu",
            "--app-dir",
            str(app_dir),
            "--runtime-dir",
            str(runtime_dir),
        ]
    )
    assert rc_gpu == 0
    meta = read_runtime_meta(runtime_dir / "runtime_meta.json")
    assert meta is not None
    assert meta.gpu_mode == "mlx"

    # 模擬失敗時應回傳非 0 並在 stderr 輸出繁體中文錯誤訊息
    def _failing_handler(_cmd: tuple[str, ...], _env: dict[str, str]) -> CommandResult:
        return CommandResult(returncode=1, stdout="", stderr="boom failure")

    fake_runner._handler = _failing_handler
    rc_fail = main(
        [
            "install-gpu",
            "--app-dir",
            str(app_dir),
            "--runtime-dir",
            str(runtime_dir),
        ]
    )
    assert rc_fail == 1
    captured = capsys.readouterr()
    assert "boom failure" in captured.err


def test_sync_force_rebuild_and_default_python_probe(tmp_path: Path) -> None:
    import sys

    paths = _make_paths(tmp_path, platform="darwin")
    paths.venv_dir.mkdir(parents=True)
    marker = paths.venv_dir / "keep_me.txt"
    marker.write_text("old", encoding="utf-8")
    paths.meta_path.write_text(
        json.dumps(
            {
                "app_version": "0.1.0",
                "python_major_minor": f"{sys.version_info[0]}.{sys.version_info[1]}",
                "gpu_mode": "mlx",
                "updated_at": "2026-01-01T00:00:00+00:00",
            }
        ),
        encoding="utf-8",
    )
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    runner = FakeRunner()
    manager = RuntimeManager(
        paths,
        runner=runner,
        platform="darwin",
        machine="arm64",
        which_fn=_make_which({"uv": "/opt/uv"}),
    )

    result = manager.sync(
        app_dir,
        app_version="0.2.0",
        python_path=sys.executable,
        force_rebuild=True,
    )

    assert result.rebuilt is True
    assert result.skipped is False
    assert not marker.exists()
    assert result.meta.gpu_mode == "cloud"
    assert result.meta.python_major_minor == f"{sys.version_info[0]}.{sys.version_info[1]}"


def test_sync_same_version_and_python_skips_uv_pip_install(tmp_path: Path) -> None:
    paths = _make_paths(tmp_path, platform="win32")
    paths.venv_dir.mkdir(parents=True)
    paths.meta_path.write_text(
        json.dumps(
            {
                "app_version": "0.2.1",
                "python_major_minor": "3.12",
                "gpu_mode": "cuda",
                "cuda_index_url": "https://download.pytorch.org/whl/cu124",
                "updated_at": "2026-01-01T00:00:00+00:00",
            }
        ),
        encoding="utf-8",
    )
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    runner = FakeRunner()
    manager = RuntimeManager(
        paths,
        runner=runner,
        platform="win32",
        machine="amd64",
        which_fn=_make_which({"uv": "C:/uv.exe"}),
        python_version_fn=lambda _py: "3.12",
    )

    skipped = manager.sync(app_dir, app_version="0.2.1", python_path="C:/py312.exe")
    assert skipped.ok is True
    assert skipped.rebuilt is False
    assert skipped.skipped is True
    assert runner.calls == []
    assert skipped.meta.gpu_mode == "cuda"

    forced = manager.sync(app_dir, app_version="0.2.1", python_path="C:/py312.exe", force_sync=True)
    assert forced.ok is True
    assert forced.rebuilt is False
    assert forced.skipped is False
    assert len(runner.calls) == 1
    assert "--reinstall-package" not in runner.calls[0][0]


def test_install_gpu_missing_or_corrupted_meta_probes_venv_python(tmp_path: Path) -> None:
    paths = _make_paths(tmp_path, platform="darwin")
    paths.venv_dir.mkdir(parents=True)
    paths.meta_path.write_text("{broken-json", encoding="utf-8")
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    probed: list[str] = []

    def _probe(py_path: str) -> str:
        probed.append(py_path)
        return "3.12"

    runner = FakeRunner()
    manager = RuntimeManager(
        paths,
        runner=runner,
        platform="darwin",
        machine="arm64",
        which_fn=_make_which({"uv": "/opt/uv"}),
        python_version_fn=_probe,
    )

    result = manager.install_gpu(app_dir)
    assert result.ok is True
    assert result.mode == "mlx"
    assert probed == [str(venv_python_path(paths.venv_dir, platform="darwin"))]
    meta = read_runtime_meta(paths.meta_path)
    assert meta is not None
    assert meta.python_major_minor == "3.12"
    assert meta.gpu_mode == "mlx"


def test_install_gpu_missing_meta_and_probe_failure_aborts_without_corrupting(tmp_path: Path) -> None:
    paths = _make_paths(tmp_path, platform="win32")
    paths.venv_dir.mkdir(parents=True)
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    runner = FakeRunner()

    def _failing_probe(_py_path: str) -> str:
        raise RuntimeManagerError("無法啟動 .venv python")

    manager = RuntimeManager(
        paths,
        runner=runner,
        platform="win32",
        machine="amd64",
        which_fn=_make_which({"uv": "C:/uv.exe", "nvidia-smi": "C:/nvidia-smi.exe"}),
        python_version_fn=_failing_probe,
    )

    result = manager.install_gpu(app_dir)
    assert result.ok is False
    assert result.mode == "cuda"
    assert "runtime_meta.json" in result.message
    assert result.commands == ()
    assert not paths.meta_path.exists()
    # 不可呼叫 uv pip install
    assert all(call[0][0] != "C:/uv.exe" for call in runner.calls)


@pytest.mark.parametrize("bad_url", ["file:///tmp/evil", "ftp://example.com/whl", "https://"])
def test_install_gpu_rejects_invalid_cuda_index_url_scheme(tmp_path: Path, bad_url: str) -> None:
    paths = _make_paths(tmp_path, platform="win32")
    paths.venv_dir.mkdir(parents=True)
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    manager = RuntimeManager(
        paths,
        runner=FakeRunner(),
        platform="win32",
        machine="amd64",
        which_fn=_make_which({"uv": "C:/uv.exe", "nvidia-smi": "C:/nvidia-smi.exe"}),
    )

    result = manager.install_gpu(app_dir, cuda_index_url=bad_url)
    assert result.ok is False
    assert "cuda_index_url" in result.message


def test_default_subprocess_runner_streams_and_writes_log(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import sys

    from pipeline.desktop.runtime import _default_subprocess_runner

    log_path = tmp_path / "logs" / "gpu_install.log"
    res = _default_subprocess_runner(
        [sys.executable, "-c", "print('stream-line-1'); print('stream-line-2')"],
        dict(os.environ),
        stream_output=True,
        log_path=log_path,
    )
    assert res.returncode == 0
    assert "stream-line-1" in res.stdout
    assert "stream-line-2" in res.stdout
    captured = capsys.readouterr()
    assert "stream-line-1" in captured.err
    assert log_path.is_file()
    log_text = log_path.read_text(encoding="utf-8")
    assert "stream-line-1" in log_text
    assert "stream-line-2" in log_text


def test_write_runtime_meta_cleans_temp_file_on_replace_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from pipeline.desktop.runtime import write_runtime_meta

    meta_path = tmp_path / "runtime_meta.json"
    meta = RuntimeMeta(
        app_version="0.1.0",
        python_major_minor="3.12",
        gpu_mode="cloud",
        updated_at="2026-01-01T00:00:00+00:00",
    )

    def _fail_replace(_src, _dst):
        raise OSError("disk full")

    monkeypatch.setattr("pipeline.desktop.runtime.os.replace", _fail_replace)
    with pytest.raises(OSError, match="disk full"):
        write_runtime_meta(meta_path, meta)

    assert not meta_path.exists()
    assert list(tmp_path.glob("*.tmp")) == []

