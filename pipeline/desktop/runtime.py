"""分離式運行期管理與按需本機 GPU（CUDA／MLX）套件安裝器。

將主程式目錄、隔離運行期虛擬環境（``runtime``）與使用者資料目錄三層徹底分離：
- 主程式升級時若 Python 主次版本未變，保留既有 ``.venv``（含 4–5 GB GPU 套件），
  僅以隨附 ``uv`` 快速同步主程式與基礎雲端依賴。
- 僅於尚未建立、``runtime_meta.json`` 遺失／毀損、Python 主次版本異動或強制重建時，
  才會清除並重建 ``.venv``。
- 本機 GPU 推論套件採按需安裝（Windows／Linux NVIDIA CUDA、macOS Apple Silicon MLX）。

本模組頂層絕不匯入 ``torch``、``mlx`` 等重型機器學習套件。
"""

from __future__ import annotations

import argparse
import json
import os
import platform as stdlib_platform
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import urllib.parse
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

#: 基礎雲端運行期預設安裝的專案 extras（含 Web 工作台、雲端 ASR、DOCX 與系統匣啟動器）
DEFAULT_BASE_EXTRAS: tuple[str, ...] = ("win-cloud", "desktop")

#: Windows／Linux 預設 PyTorch CUDA wheel 索引網址
DEFAULT_CUDA_INDEX_URL: str = "https://download.pytorch.org/whl/cu124"

#: 支援的運行期 GPU 模式標記
VALID_GPU_MODES: tuple[str, ...] = ("cloud", "cuda", "mlx")

_PY_MAJOR_MINOR_RE = re.compile(r"^(\d+\.\d+)$")
_ERROR_SNIPPET_LIMIT = 800
_NVIDIA_SMI_TIMEOUT_SECONDS = 10
_PYTHON_PROBE_TIMEOUT_SECONDS = 15


class RuntimeManagerError(RuntimeError):
    """運行期初始化或同步失敗時拋出的錯誤（訊息為繁體中文）。"""


@dataclass(frozen=True)
class CommandResult:
    """外部命令執行結果。"""

    returncode: int
    stdout: str = ""
    stderr: str = ""


@dataclass(frozen=True)
class RuntimePaths:
    """分離式運行期目錄與關鍵檔案路徑。"""

    runtime_dir: Path
    venv_dir: Path
    meta_path: Path
    logs_dir: Path
    lock_path: Path


@dataclass(frozen=True)
class RuntimeMeta:
    """寫入 ``runtime_meta.json`` 的運行期狀態中繼資料。"""

    app_version: str
    python_major_minor: str
    gpu_mode: str
    updated_at: str
    cuda_index_url: str | None = None

    def to_dict(self) -> dict[str, str | None]:
        """序列化為可寫入 JSON 的字典。"""
        return {
            "app_version": self.app_version,
            "python_major_minor": self.python_major_minor,
            "gpu_mode": self.gpu_mode,
            "cuda_index_url": self.cuda_index_url,
            "updated_at": self.updated_at,
        }


@dataclass(frozen=True)
class SyncResult:
    """運行期同步結果。"""

    ok: bool
    rebuilt: bool
    meta: RuntimeMeta
    venv_python: Path
    commands: tuple[tuple[str, ...], ...]
    message: str
    skipped: bool = False


@dataclass(frozen=True)
class GpuInstallResult:
    """按需本機 GPU 套件安裝結果。"""

    ok: bool
    mode: str
    message: str
    commands: tuple[tuple[str, ...], ...]
    meta: RuntimeMeta | None = None


SubprocessRunner = Callable[[Sequence[str], dict[str, str]], CommandResult]
WhichFn = Callable[[str], str | None]
PythonVersionFn = Callable[[str], str]


def user_config_dir(*, home: Path | None = None) -> Path:
    """回傳使用者設定與金鑰目錄（``~/.config/meeting-stt``，唯讀參考用）。"""
    base = Path.home() if home is None else home
    return base / ".config" / "meeting-stt"


def user_data_dir(*, home: Path | None = None) -> Path:
    """回傳使用者資料與任務產物目錄（``~/.local/share/meeting-stt``，唯讀參考用）。"""
    base = Path.home() if home is None else home
    return base / ".local" / "share" / "meeting-stt"


def _paths_from_runtime_dir(runtime_dir: Path) -> RuntimePaths:
    """由指定的 ``runtime_dir`` 組裝完整的 ``RuntimePaths``。"""
    return RuntimePaths(
        runtime_dir=runtime_dir,
        venv_dir=runtime_dir / ".venv",
        meta_path=runtime_dir / "runtime_meta.json",
        logs_dir=runtime_dir / "logs",
        lock_path=runtime_dir / "launcher.lock",
    )


def resolve_runtime_paths(
    *,
    platform: str | None = None,
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
) -> RuntimePaths:
    """依作業系統解析分離式 ``runtime`` 目錄（與使用者設定／資料目錄嚴格分離）。"""
    target_platform = sys.platform if platform is None else platform
    environ = os.environ if env is None else env
    base_home = Path.home() if home is None else home

    if target_platform == "win32":
        local_app_data = (environ.get("LOCALAPPDATA") or "").strip()
        root = Path(local_app_data) if local_app_data else base_home / "AppData" / "Local"
        runtime_dir = root / "MeetingSTT" / "runtime"
    elif target_platform == "darwin":
        runtime_dir = base_home / "Library" / "Application Support" / "MeetingSTT" / "runtime"
    else:
        xdg_data = (environ.get("XDG_DATA_HOME") or "").strip()
        root = Path(xdg_data) if xdg_data else base_home / ".local" / "share"
        runtime_dir = root / "meeting-stt" / "runtime"

    return _paths_from_runtime_dir(runtime_dir)


def venv_python_path(venv_dir: Path | str, *, platform: str | None = None) -> Path:
    """回傳指定虛擬環境內的 Python 執行檔路徑。"""
    target_platform = sys.platform if platform is None else platform
    base = Path(venv_dir)
    if target_platform == "win32":
        return base / "Scripts" / "python.exe"
    return base / "bin" / "python"


def build_subprocess_env(
    *,
    base_env: Mapping[str, str] | None = None,
    bin_dir: Path | str | None = None,
) -> dict[str, str]:
    """準備子程序環境變數：強制 UTF-8 並將隨附 ``bin/`` 目錄前置插入 ``PATH``。"""
    env = dict(os.environ if base_env is None else base_env)
    env["PYTHONUTF8"] = "1"
    if bin_dir is not None:
        bin_str = str(bin_dir).strip()
        if bin_str:
            existing_path = env.get("PATH", "")
            parts = [p for p in existing_path.split(os.pathsep) if p] if existing_path else []
            if not parts or parts[0] != bin_str:
                env["PATH"] = os.pathsep.join([bin_str, *parts])
    return env


def _utc_now_iso() -> str:
    """回傳目前 UTC 時間的 ISO-8601 字串。"""
    return datetime.now(timezone.utc).isoformat()


def _format_error_snippet(result: CommandResult) -> str:
    """從子程序輸出擷取精簡錯誤摘要，避免訊息過長。"""
    detail = (result.stderr or result.stdout or "").strip()
    if not detail:
        return f"結束碼 {result.returncode}"
    if len(detail) > _ERROR_SNIPPET_LIMIT:
        detail = "..." + detail[-_ERROR_SNIPPET_LIMIT:]
    return detail


def _validate_cuda_index_url(cuda_index_url: str) -> tuple[bool, str]:
    """驗證 CUDA wheel 索引網址為非空且採 ``http://`` 或 ``https://`` 協定。"""
    cleaned = (cuda_index_url or "").strip()
    if not cleaned:
        return False, "CUDA 索引網址（cuda_index_url）不可為空白。"
    parsed = urllib.parse.urlsplit(cleaned)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return False, f"無效的 CUDA 索引網址（cuda_index_url 僅允許 http:// 或 https://）：{cleaned!r}"
    return True, cleaned


def _remove_venv_dir(venv_dir: Path) -> None:
    """安全移除既有 ``.venv``（處理符號連結與唯讀檔案權限重試）。"""
    if venv_dir.is_symlink() or venv_dir.is_file():
        venv_dir.unlink(missing_ok=True)
        return
    if not venv_dir.exists():
        return

    def _retry_readonly(func: Callable[[str], object], target: str, exc: BaseException) -> None:
        if isinstance(exc, PermissionError):
            try:
                os.chmod(target, stat.S_IWRITE | stat.S_IREAD)
            except OSError:
                pass
            func(target)
            return
        raise exc

    if sys.version_info >= (3, 12):
        shutil.rmtree(venv_dir, onexc=_retry_readonly)
    else:
        def _onerror(func: Callable[[str], object], target: str, exc_info: tuple[object, BaseException, object]) -> None:
            _retry_readonly(func, target, exc_info[1])

        shutil.rmtree(venv_dir, onerror=_onerror)


def _default_subprocess_runner(
    cmd: Sequence[str],
    env: dict[str, str],
    *,
    timeout: float | None = None,
    stream_output: bool = False,
    log_path: Path | None = None,
) -> CommandResult:
    """預設子程序執行器（支援即時串流輸出與寫入日誌檔）。"""
    if not stream_output:
        completed = subprocess.run(
            list(cmd),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
        return CommandResult(
            returncode=completed.returncode,
            stdout=completed.stdout,
            stderr=completed.stderr,
        )

    log_file = None
    tail_chunks: list[str] = []
    tail_len = 0
    max_tail_chars = 65536
    try:
        if log_path is not None:
            try:
                log_path.parent.mkdir(parents=True, exist_ok=True)
                log_file = log_path.open("a", encoding="utf-8", errors="replace")
                log_file.write(f"\n=== 執行命令 ({_utc_now_iso()}): {' '.join(cmd)} ===\n")
                log_file.flush()
            except OSError:
                log_file = None

        proc = subprocess.Popen(
            list(cmd),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
        assert proc.stdout is not None
        for line in proc.stdout:
            try:
                sys.stderr.write(line)
                sys.stderr.flush()
            except OSError:
                pass
            if log_file is not None:
                try:
                    log_file.write(line)
                    log_file.flush()
                except OSError:
                    pass
            tail_chunks.append(line)
            tail_len += len(line)
            while tail_len > max_tail_chars and len(tail_chunks) > 1:
                removed = tail_chunks.pop(0)
                tail_len -= len(removed)

        returncode = proc.wait(timeout=timeout)
        combined = "".join(tail_chunks)
        return CommandResult(
            returncode=returncode,
            stdout=combined if returncode == 0 else "",
            stderr="" if returncode == 0 else combined,
        )
    finally:
        if log_file is not None:
            try:
                log_file.close()
            except OSError:
                pass


def _default_python_version_fn(python_path: str) -> str:
    """探測目標 Python 執行檔的主次版本（例如 ``3.12``）。"""
    try:
        completed = subprocess.run(
            [python_path, "-c", "import sys; print(f'{sys.version_info[0]}.{sys.version_info[1]}')"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=_PYTHON_PROBE_TIMEOUT_SECONDS,
            check=False,
        )
    except Exception as exc:
        raise RuntimeManagerError(f"無法探測 Python 版本（{python_path}）：{exc}") from exc

    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "").strip()
        raise RuntimeManagerError(
            f"探測 Python 版本失敗（{python_path}）：{detail or f'結束碼 {completed.returncode}'}"
        )
    version = completed.stdout.strip()
    if not _PY_MAJOR_MINOR_RE.match(version):
        raise RuntimeManagerError(f"探測到的 Python 版本格式無效（{python_path}）：{version!r}")
    return version


def read_runtime_meta(meta_path: Path) -> RuntimeMeta | None:
    """讀取 ``runtime_meta.json``；檔案不存在或內容毀損時回傳 ``None``。"""
    if not meta_path.is_file():
        return None
    try:
        raw = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, ValueError):
        return None

    if not isinstance(raw, dict):
        return None
    app_version = raw.get("app_version")
    python_major_minor = raw.get("python_major_minor")
    gpu_mode = raw.get("gpu_mode")
    updated_at = raw.get("updated_at")
    cuda_index_url = raw.get("cuda_index_url")

    if (
        not isinstance(app_version, str)
        or not isinstance(python_major_minor, str)
        or not isinstance(gpu_mode, str)
        or gpu_mode not in VALID_GPU_MODES
        or not isinstance(updated_at, str)
    ):
        return None
    if cuda_index_url is not None and not isinstance(cuda_index_url, str):
        return None

    return RuntimeMeta(
        app_version=app_version,
        python_major_minor=python_major_minor,
        gpu_mode=gpu_mode,
        updated_at=updated_at,
        cuda_index_url=cuda_index_url,
    )


def write_runtime_meta(meta_path: Path, meta: RuntimeMeta) -> None:
    """以原子替換方式寫入 ``runtime_meta.json``，避免中斷造成半截檔案。"""
    meta_path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(meta.to_dict(), ensure_ascii=False, indent=2) + "\n"
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=meta_path.parent,
            prefix=f".{meta_path.name}.",
            suffix=".tmp",
            delete=False,
        ) as tmp_file:
            tmp_path = Path(tmp_file.name)
            tmp_file.write(payload)
            tmp_file.flush()
            os.fsync(tmp_file.fileno())
        os.replace(tmp_path, meta_path)
    except BaseException:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
        raise


def _format_app_spec(app_dir: Path, extras: Sequence[str]) -> str:
    """組裝 ``uv pip install`` 使用的專案路徑與 extras 規格字串。"""
    cleaned = [e.strip() for e in extras if e and e.strip()]
    if cleaned:
        return f"{app_dir}[{','.join(cleaned)}]"
    return str(app_dir)


class RuntimeManager:
    """管理分離式 ``runtime`` 虛擬環境的建立、無痛升級同步與按需 GPU 安裝。"""

    def __init__(
        self,
        paths: RuntimePaths | None = None,
        *,
        runner: SubprocessRunner | None = None,
        platform: str | None = None,
        machine: str | None = None,
        which_fn: WhichFn | None = None,
        python_version_fn: PythonVersionFn | None = None,
        bin_dir: Path | str | None = None,
        stream_output: bool = False,
    ) -> None:
        self._platform = sys.platform if platform is None else platform
        self._machine = (stdlib_platform.machine() if machine is None else machine).lower()
        self.paths = resolve_runtime_paths(platform=self._platform) if paths is None else paths
        self._custom_runner = runner is not None
        self._runner: SubprocessRunner = _default_subprocess_runner if runner is None else runner
        self._which_fn: WhichFn = shutil.which if which_fn is None else which_fn
        self._python_version_fn: PythonVersionFn = (
            _default_python_version_fn if python_version_fn is None else python_version_fn
        )
        self._bin_dir = bin_dir
        self._stream_output = stream_output

    def _build_env(self, bin_dir: Path | str | None = None) -> dict[str, str]:
        """組裝子程序環境變數（強制 UTF-8，並前置注入隨附 ``bin/``）。"""
        effective_bin = self._bin_dir if bin_dir is None else bin_dir
        return build_subprocess_env(bin_dir=effective_bin)

    def _resolve_uv(self, uv_path: str | Path | None) -> str:
        """解析 ``uv`` 執行檔路徑，找不到時拋出繁體中文錯誤。"""
        if uv_path is not None:
            cleaned = str(uv_path).strip()
            if not cleaned:
                raise RuntimeManagerError("指定的 uv 執行檔路徑不可為空白。")
            return cleaned
        found = self._which_fn("uv")
        if not found:
            raise RuntimeManagerError(
                "找不到 uv 套件管理工具；請確認隨附 bin/ 目錄完整或已將 uv 加入系統 PATH。"
            )
        return found

    def _run_checked(
        self,
        cmd: tuple[str, ...],
        env: dict[str, str],
        *,
        error_prefix: str,
        log_path: Path | None = None,
    ) -> CommandResult:
        """執行命令並在非零結束碼或例外時拋出 ``RuntimeManagerError``。"""
        try:
            if self._custom_runner or not self._stream_output:
                result = self._runner(cmd, env)
            else:
                result = _default_subprocess_runner(
                    cmd,
                    env,
                    stream_output=True,
                    log_path=log_path,
                )
        except Exception as exc:
            raise RuntimeManagerError(f"{error_prefix}：{exc}") from exc
        if result.returncode != 0:
            raise RuntimeManagerError(f"{error_prefix}：{_format_error_snippet(result)}")
        return result

    def sync(
        self,
        app_dir: Path | str,
        *,
        app_version: str,
        uv_path: str | Path | None = None,
        python_path: str | Path | None = None,
        base_extras: Sequence[str] = DEFAULT_BASE_EXTRAS,
        force_rebuild: bool = False,
        force_sync: bool = False,
        bin_dir: Path | str | None = None,
    ) -> SyncResult:
        """初始化或快速同步分離式運行期環境。

        - 若 ``.venv`` 不存在、``runtime_meta.json`` 遺失／毀損、Python 主次版本異動或
          指定 ``force_rebuild=True``，會清除並重建 ``.venv``（``gpu_mode`` 重設為 ``cloud``）。
        - 若 Python 主次版本未變、``.venv`` 已存在且 ``app_version`` 相同（且未指定
          ``force_sync=True``），直接跳過 ``uv pip install``（``skipped=True``）。
        - 若 Python 主次版本未變但 ``app_version`` 已升級（或指定 ``force_sync=True``），
          保留既有 ``.venv``（不動已安裝的 PyTorch CUDA／MLX 套件），僅同步主程式與基礎
          雲端依賴（升級時附加 ``--reinstall-package meeting-pipeline``）並更新 ``app_version``。
        """
        app_path = Path(app_dir)
        uv_bin = self._resolve_uv(uv_path)
        target_python = sys.executable if python_path is None else str(python_path)
        target_major_minor = self._python_version_fn(target_python)
        if not _PY_MAJOR_MINOR_RE.match(target_major_minor):
            raise RuntimeManagerError(f"無效的 Python 主次版本：{target_major_minor!r}")

        existing_meta = read_runtime_meta(self.paths.meta_path)
        venv_exists = self.paths.venv_dir.is_dir()
        python_matches = (
            existing_meta is not None and existing_meta.python_major_minor == target_major_minor
        )
        should_rebuild = force_rebuild or (not venv_exists) or (not python_matches)
        venv_py = venv_python_path(self.paths.venv_dir, platform=self._platform)

        if (
            not should_rebuild
            and not force_sync
            and existing_meta is not None
            and existing_meta.app_version == app_version
        ):
            return SyncResult(
                ok=True,
                rebuilt=False,
                skipped=True,
                meta=existing_meta,
                venv_python=venv_py,
                commands=(),
                message=(
                    f"運行期環境版本一致，已略過同步"
                    f"（版本 {app_version}，Python {target_major_minor}，模式 {existing_meta.gpu_mode}）。"
                ),
            )

        env = self._build_env(bin_dir)
        executed: list[tuple[str, ...]] = []
        sync_log_path = self.paths.logs_dir / "sync.log"

        self.paths.runtime_dir.mkdir(parents=True, exist_ok=True)
        self.paths.logs_dir.mkdir(parents=True, exist_ok=True)

        is_version_upgrade = (
            not should_rebuild
            and existing_meta is not None
            and existing_meta.app_version != app_version
        )

        if should_rebuild:
            if self.paths.venv_dir.exists() or self.paths.venv_dir.is_symlink():
                _remove_venv_dir(self.paths.venv_dir)
            venv_cmd = (uv_bin, "venv", "--python", target_python, str(self.paths.venv_dir))
            executed.append(venv_cmd)
            self._run_checked(
                venv_cmd,
                env,
                error_prefix="建立運行期虛擬環境失敗",
                log_path=sync_log_path,
            )
            gpu_mode = "cloud"
            cuda_index_url: str | None = None
        else:
            assert existing_meta is not None
            gpu_mode = existing_meta.gpu_mode
            cuda_index_url = existing_meta.cuda_index_url

        spec = _format_app_spec(app_path, base_extras)
        install_cmd_parts = [uv_bin, "pip", "install", "--python", str(venv_py)]
        if is_version_upgrade:
            install_cmd_parts.extend(["--reinstall-package", "meeting-pipeline"])
        install_cmd_parts.append(spec)
        install_cmd = tuple(install_cmd_parts)
        executed.append(install_cmd)
        self._run_checked(
            install_cmd,
            env,
            error_prefix="同步主程式與基礎雲端依賴失敗",
            log_path=sync_log_path,
        )

        new_meta = RuntimeMeta(
            app_version=app_version,
            python_major_minor=target_major_minor,
            gpu_mode=gpu_mode,
            cuda_index_url=cuda_index_url,
            updated_at=_utc_now_iso(),
        )
        write_runtime_meta(self.paths.meta_path, new_meta)

        action_label = "已建立／重建運行期環境" if should_rebuild else "已保留既有 GPU 套件並完成快速同步"
        return SyncResult(
            ok=True,
            rebuilt=should_rebuild,
            skipped=False,
            meta=new_meta,
            venv_python=venv_py,
            commands=tuple(executed),
            message=f"{action_label}（版本 {app_version}，Python {target_major_minor}，模式 {gpu_mode}）。",
        )

    def detect_nvidia_gpu(self, *, bin_dir: Path | str | None = None) -> bool:
        """透過 ``nvidia-smi`` 探測本機是否具備可用的 NVIDIA GPU。"""
        nvidia_smi = self._which_fn("nvidia-smi")
        if not nvidia_smi:
            return False
        cmd = (nvidia_smi, "--query-gpu=name", "--format=csv,noheader")
        env = self._build_env(bin_dir)
        try:
            if self._custom_runner:
                result = self._runner(cmd, env)
            else:
                result = _default_subprocess_runner(cmd, env, timeout=_NVIDIA_SMI_TIMEOUT_SECONDS)
            return result.returncode == 0
        except Exception:
            return False

    def install_gpu(
        self,
        app_dir: Path | str,
        *,
        uv_path: str | Path | None = None,
        cuda_index_url: str = DEFAULT_CUDA_INDEX_URL,
        platform: str | None = None,
        machine: str | None = None,
        bin_dir: Path | str | None = None,
    ) -> GpuInstallResult:
        """按需安裝本機 GPU 推論套件（Windows／Linux CUDA 或 macOS Apple Silicon MLX）。"""
        target_platform = self._platform if platform is None else platform
        target_machine = self._machine if machine is None else machine.lower()
        mode_hint = "mlx" if target_platform == "darwin" else "cuda" if target_platform in ("win32", "linux") else "unsupported"

        if not self.paths.venv_dir.is_dir():
            return GpuInstallResult(
                ok=False,
                mode=mode_hint,
                message="尚未建立運行期虛擬環境，請先執行 sync 初始化運行期後再安裝 GPU 套件。",
                commands=(),
            )

        try:
            uv_bin = self._resolve_uv(uv_path)
        except RuntimeManagerError as exc:
            return GpuInstallResult(
                ok=False,
                mode=mode_hint,
                message=str(exc),
                commands=(),
            )

        app_path = Path(app_dir)
        venv_py = venv_python_path(self.paths.venv_dir, platform=target_platform)
        env = self._build_env(bin_dir)
        existing_meta = read_runtime_meta(self.paths.meta_path)

        if target_platform == "darwin":
            return self._install_mlx(
                app_path=app_path,
                uv_bin=uv_bin,
                venv_py=venv_py,
                env=env,
                target_machine=target_machine,
                existing_meta=existing_meta,
            )

        if target_platform in ("win32", "linux"):
            return self._install_cuda(
                app_path=app_path,
                uv_bin=uv_bin,
                venv_py=venv_py,
                env=env,
                cuda_index_url=cuda_index_url,
                bin_dir=bin_dir,
                existing_meta=existing_meta,
            )

        return GpuInstallResult(
            ok=False,
            mode="unsupported",
            message=f"目前作業系統（{target_platform}）尚未支援一鍵本機 GPU 套件安裝。",
            commands=(),
        )

    def _resolve_gpu_meta_fields(
        self,
        *,
        existing_meta: RuntimeMeta | None,
        venv_py: Path,
        mode: str,
    ) -> tuple[str, str] | GpuInstallResult:
        """取得要寫入 ``runtime_meta.json`` 的 ``(app_version, python_major_minor)``。

        當 ``runtime_meta.json`` 遺失或毀損時，主動探測 ``.venv`` 實際 Python 主次版本，
        絕不寫入空白 ``python_major_minor``（避免下次 ``sync()`` 誤刪 4–5 GB GPU 套件）。
        """
        if existing_meta is not None and _PY_MAJOR_MINOR_RE.match(existing_meta.python_major_minor):
            return existing_meta.app_version, existing_meta.python_major_minor

        try:
            probed_version = self._python_version_fn(str(venv_py))
        except RuntimeManagerError as exc:
            return GpuInstallResult(
                ok=False,
                mode=mode,
                message=(
                    f"runtime_meta.json 遺失或毀損，且無法探測 .venv Python 版本：{exc}。"
                    "請先執行 runtime sync 修復運行期中繼資料後再安裝 GPU 套件。"
                ),
                commands=(),
            )
        if not _PY_MAJOR_MINOR_RE.match(probed_version):
            return GpuInstallResult(
                ok=False,
                mode=mode,
                message=(
                    f"runtime_meta.json 遺失或毀損，且探測到的 .venv Python 版本格式無效：{probed_version!r}。"
                    "請先執行 runtime sync 修復運行期中繼資料後再安裝 GPU 套件。"
                ),
                commands=(),
            )
        app_version = existing_meta.app_version if existing_meta is not None else "unknown"
        return app_version, probed_version

    def _install_mlx(
        self,
        *,
        app_path: Path,
        uv_bin: str,
        venv_py: Path,
        env: dict[str, str],
        target_machine: str,
        existing_meta: RuntimeMeta | None,
    ) -> GpuInstallResult:
        """於 macOS Apple Silicon 安裝 ``[mac]`` 本機 MLX 推論依賴。"""
        if target_machine not in ("arm64", "aarch64"):
            return GpuInstallResult(
                ok=False,
                mode="mlx",
                message=(
                    f"偵測到 macOS {target_machine}（非 Apple Silicon）；"
                    "本機 MLX 推論加速僅支援 Apple Silicon（arm64）。"
                ),
                commands=(),
            )

        meta_fields = self._resolve_gpu_meta_fields(
            existing_meta=existing_meta,
            venv_py=venv_py,
            mode="mlx",
        )
        if isinstance(meta_fields, GpuInstallResult):
            return meta_fields
        app_version, python_major_minor = meta_fields

        gpu_log_path = self.paths.logs_dir / "gpu_install.log"
        cmd = (uv_bin, "pip", "install", "--python", str(venv_py), f"{app_path}[mac]")
        executed = (cmd,)
        try:
            self._run_checked(
                cmd,
                env,
                error_prefix="安裝 macOS Apple Silicon MLX 套件失敗",
                log_path=gpu_log_path,
            )
        except RuntimeManagerError as exc:
            return GpuInstallResult(ok=False, mode="mlx", message=str(exc), commands=executed)

        updated_meta = RuntimeMeta(
            app_version=app_version,
            python_major_minor=python_major_minor,
            gpu_mode="mlx",
            cuda_index_url=None,
            updated_at=_utc_now_iso(),
        )
        write_runtime_meta(self.paths.meta_path, updated_meta)
        return GpuInstallResult(
            ok=True,
            mode="mlx",
            message="已完成 macOS Apple Silicon MLX 本機推論套件安裝；請重新啟動背景服務以啟用。",
            commands=executed,
            meta=updated_meta,
        )

    def _install_cuda(
        self,
        *,
        app_path: Path,
        uv_bin: str,
        venv_py: Path,
        env: dict[str, str],
        cuda_index_url: str,
        bin_dir: Path | str | None,
        existing_meta: RuntimeMeta | None,
    ) -> GpuInstallResult:
        """於 Windows／Linux 安裝 PyTorch CUDA wheel 與 ``[cuda]`` 選用依賴。"""
        valid_url, index_or_error = _validate_cuda_index_url(cuda_index_url)
        if not valid_url:
            return GpuInstallResult(
                ok=False,
                mode="cuda",
                message=index_or_error,
                commands=(),
            )
        cleaned_index = index_or_error

        if not self.detect_nvidia_gpu(bin_dir=bin_dir):
            return GpuInstallResult(
                ok=False,
                mode="cuda",
                message=(
                    "未偵測到 NVIDIA GPU（找不到可用的 nvidia-smi 或未安裝驅動程式），"
                    "無法安裝本機 CUDA 套件；仍可繼續使用雲端 ASR 與雲端 Provider。"
                ),
                commands=(),
            )

        meta_fields = self._resolve_gpu_meta_fields(
            existing_meta=existing_meta,
            venv_py=venv_py,
            mode="cuda",
        )
        if isinstance(meta_fields, GpuInstallResult):
            return meta_fields
        app_version, python_major_minor = meta_fields

        gpu_log_path = self.paths.logs_dir / "gpu_install.log"
        torch_cmd = (
            uv_bin,
            "pip",
            "install",
            "--python",
            str(venv_py),
            "torch",
            "torchaudio",
            "--index-url",
            cleaned_index,
        )
        cuda_cmd = (uv_bin, "pip", "install", "--python", str(venv_py), f"{app_path}[cuda]")
        executed: list[tuple[str, ...]] = []

        for cmd, err_prefix in (
            (torch_cmd, "安裝 PyTorch CUDA 套件失敗"),
            (cuda_cmd, "安裝專案 cuda 選用依賴失敗"),
        ):
            executed.append(cmd)
            try:
                self._run_checked(
                    cmd,
                    env,
                    error_prefix=err_prefix,
                    log_path=gpu_log_path,
                )
            except RuntimeManagerError as exc:
                return GpuInstallResult(
                    ok=False,
                    mode="cuda",
                    message=str(exc),
                    commands=tuple(executed),
                )

        updated_meta = RuntimeMeta(
            app_version=app_version,
            python_major_minor=python_major_minor,
            gpu_mode="cuda",
            cuda_index_url=cleaned_index,
            updated_at=_utc_now_iso(),
        )
        write_runtime_meta(self.paths.meta_path, updated_meta)
        return GpuInstallResult(
            ok=True,
            mode="cuda",
            message=(
                f"已完成本機 NVIDIA CUDA 推論套件安裝（索引 {cleaned_index}）；"
                "請重新啟動背景服務以啟用。"
            ),
            commands=tuple(executed),
            meta=updated_meta,
        )


def _parse_extras_csv(raw: str) -> tuple[str, ...]:
    """將逗號分隔的 extras 字串拆解為 tuple。"""
    return tuple(item.strip() for item in raw.split(",") if item.strip())


def build_parser() -> argparse.ArgumentParser:
    """建立 ``python -m pipeline.desktop.runtime`` 命令列參數解析器。"""
    parser = argparse.ArgumentParser(
        prog="python -m pipeline.desktop.runtime",
        description="分離式運行期環境管理與按需本機 GPU（CUDA／MLX）套件安裝工具",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    sync_parser = subparsers.add_parser(
        "sync",
        help="初始化或快速同步分離式運行期虛擬環境",
    )
    sync_parser.add_argument("--app-dir", required=True, help="主程式原始碼目錄路徑")
    sync_parser.add_argument("--app-version", required=True, help="主程式版本字串")
    sync_parser.add_argument("--uv-path", default=None, help="指定 uv 執行檔路徑")
    sync_parser.add_argument("--python-path", default=None, help="指定基礎 Python 執行檔路徑")
    sync_parser.add_argument("--runtime-dir", default=None, help="覆寫分離式 runtime 目錄路徑")
    sync_parser.add_argument("--bin-dir", default=None, help="隨附工具 bin/ 目錄路徑（前置加入 PATH）")
    sync_parser.add_argument(
        "--extras",
        default=",".join(DEFAULT_BASE_EXTRAS),
        help="基礎安裝之專案 extras（逗號分隔，預設 win-cloud,desktop）",
    )
    sync_parser.add_argument(
        "--force-rebuild",
        action="store_true",
        help="強制清除並重建運行期虛擬環境",
    )
    sync_parser.add_argument(
        "--force-sync",
        action="store_true",
        help="即使版本與 runtime_meta.json 相同仍強制重新執行依賴同步",
    )

    gpu_parser = subparsers.add_parser(
        "install-gpu",
        help="按需安裝本機 GPU 推論套件（NVIDIA CUDA 或 Apple Silicon MLX）",
    )
    gpu_parser.add_argument("--app-dir", required=True, help="主程式原始碼目錄路徑")
    gpu_parser.add_argument("--uv-path", default=None, help="指定 uv 執行檔路徑")
    gpu_parser.add_argument("--runtime-dir", default=None, help="覆寫分離式 runtime 目錄路徑")
    gpu_parser.add_argument("--bin-dir", default=None, help="隨附工具 bin/ 目錄路徑（前置加入 PATH）")
    gpu_parser.add_argument(
        "--cuda-index-url",
        default=DEFAULT_CUDA_INDEX_URL,
        help=f"PyTorch CUDA wheel 索引網址（預設 {DEFAULT_CUDA_INDEX_URL}）",
    )

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """命令列進入點：成功回傳 0，失敗印出繁體中文錯誤至 stderr 並回傳 1。"""
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)

    paths = (
        _paths_from_runtime_dir(Path(args.runtime_dir))
        if args.runtime_dir
        else resolve_runtime_paths()
    )
    manager = RuntimeManager(paths, bin_dir=args.bin_dir, stream_output=True)

    if args.command == "sync":
        try:
            result = manager.sync(
                args.app_dir,
                app_version=args.app_version,
                uv_path=args.uv_path,
                python_path=args.python_path,
                base_extras=_parse_extras_csv(args.extras),
                force_rebuild=bool(args.force_rebuild),
                force_sync=bool(args.force_sync),
                bin_dir=args.bin_dir,
            )
        except RuntimeManagerError as exc:
            print(f"運行期同步失敗：{exc}", file=sys.stderr)
            return 1
        print(result.message)
        return 0

    if args.command == "install-gpu":
        gpu_result = manager.install_gpu(
            args.app_dir,
            uv_path=args.uv_path,
            cuda_index_url=args.cuda_index_url,
            bin_dir=args.bin_dir,
        )
        if not gpu_result.ok:
            print(f"GPU 套件安裝失敗：{gpu_result.message}", file=sys.stderr)
            return 1
        print(gpu_result.message)
        return 0

    print(f"不支援的子命令：{args.command}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
