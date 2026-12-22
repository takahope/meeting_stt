"""跨平台桌面啟動器控制器、單一實例鎖、自動選埠與系統匣安全退出。

負責在無終端機視窗的情況下協調背景審閱服務完整生命週期：
1. 注入隨附 ``bin/`` 目錄至子程序 ``PATH``（優先命中隨附 ``ffmpeg``／``ffprobe``／``uv``）
   並強制 ``PYTHONUTF8=1``。
2. 於運行期目錄維護原子寫入的 JSON 單一實例鎖（``launcher.lock``，記錄後端 ``pid``、
   ``port`` 與 ``started_at``）：重複啟動時若行程存活且 ``/health`` 健康，直接喚起瀏覽器
   而不重複啟動第二套後端；過期或毀損鎖檔自動安全回收。
3. 僅監聽本機迴路（預設 ``127.0.0.1``），自 ``8765`` 順延探測至 ``8799`` 選用可用埠。
4. 將後端 stdout/stderr 導向輪替日誌檔（``logs/server.log``），並維護啟動器日誌
   （``logs/launcher.log``）。
5. 系統匣選單提供「開啟工作台」、「查看日誌」、「安裝／修復本機 GPU 套件」、「結束」；
   「結束」前先查詢 ``/api/v1/system/status``，若仍有進行中或停止中任務則彈出原生確認視窗。

註：``launcher.lock`` 記錄的是背景審閱服務（後端子程序）的 ``pid``，而非系統匣行程：
- 若後端當掉，下次啟動能立即判定鎖檔過期並安全回收，避免假性「已在執行」。
- 若系統匣異常結束而後端仍存活，下次啟動會偵測到健康的後端並直接喚起工作台分頁，
  避免產生第二套後端。

本模組頂層絕不匯入 ``pystray``、``PIL``、``torch`` 或 ``mlx`` 等選用／重型套件。
"""

from __future__ import annotations

import argparse
import ctypes
import json
import logging
import logging.handlers
import os
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import IO, Any, Protocol

from pipeline.desktop.runtime import (
    DEFAULT_CUDA_INDEX_URL,
    GpuInstallResult,
    RuntimeManager,
    RuntimeManagerError,
    RuntimePaths,
    _paths_from_runtime_dir,
    build_subprocess_env,
    resolve_runtime_paths,
    venv_python_path,
)

#: 預設僅綁定本機迴路位址（遵循 ADR-0001 / ADR-0002）
DEFAULT_HOST: str = "127.0.0.1"
_ALLOWED_LOOPBACK_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "localhost", "::1"})

#: 預設自動探測埠號範圍（含頭尾）
DEFAULT_PORT_START: int = 8765
DEFAULT_PORT_END: int = 8799

#: 預設健康檢查與關閉逾時（秒）
DEFAULT_READY_TIMEOUT: float = 30.0
DEFAULT_HEALTH_INTERVAL: float = 0.25
DEFAULT_SHUTDOWN_TIMEOUT: float = 8.0
DEFAULT_HTTP_TIMEOUT: float = 2.0

#: 預設輪替日誌大小與保留份數
DEFAULT_LOG_MAX_BYTES: int = 5 * 1024 * 1024
DEFAULT_LOG_BACKUP_COUNT: int = 3

#: 系統匣選單標籤（繁體中文）
TRAY_MENU_LABELS: dict[str, str] = {
    "open": "開啟工作台",
    "logs": "查看日誌",
    "gpu": "安裝／修復本機 GPU 套件",
    "quit": "結束",
}

_CONFIRM_DIALOG_TITLE = "確認結束會議轉錄工作台"
_LOG_SNIPPET_LIMIT = 800
_STILL_ACTIVE_WIN32 = 259
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_MB_YESNO = 0x00000004
_MB_ICONWARNING = 0x00000030
_MB_DEFBUTTON2 = 0x00000100
_IDYES = 6


class LauncherError(RuntimeError):
    """桌面啟動器失敗時拋出的錯誤（訊息為繁體中文）。"""


class ManagedProcess(Protocol):
    """受啟動器管理之後端行程最小介面（利於測試注入假行程）。"""

    pid: int

    def poll(self) -> int | None: ...

    def terminate(self) -> None: ...

    def kill(self) -> None: ...

    def wait(self, timeout: float | None = None) -> int: ...


@dataclass(frozen=True)
class LockInfo:
    """寫入 ``launcher.lock`` 的單一實例鎖資訊。"""

    pid: int
    port: int
    started_at: str

    def to_dict(self) -> dict[str, int | str]:
        """序列化為可寫入 JSON 的字典。"""
        return {
            "pid": self.pid,
            "port": self.port,
            "started_at": self.started_at,
        }


@dataclass(frozen=True)
class StartResult:
    """啟動器 ``start()`` 執行結果。"""

    mode: str  # "started" | "attached"
    port: int
    url: str
    pid: int
    recovered_stale_lock: bool = False


@dataclass(frozen=True)
class QueueBusyStatus:
    """從 ``/api/v1/system/status`` 解析之任務佇列忙線狀態。"""

    busy: bool
    running_job_id: str | None = None
    cancelling: int = 0
    reachable: bool = True
    reason: str = ""


@dataclass(frozen=True)
class QuitResult:
    """安全退出流程 ``request_quit()`` 執行結果。"""

    closed: bool
    cancelled_by_user: bool = False
    forced_kill: bool = False
    reason: str = ""


ProcessFactory = Callable[[Sequence[str], dict[str, str], IO[str] | None], ManagedProcess]
HealthCheckFn = Callable[[int], bool]
StatusCheckFn = Callable[[int], dict[str, Any] | None]
OpenBrowserFn = Callable[[str], bool]
OpenLogsFn = Callable[[Path], bool]
ConfirmQuitFn = Callable[[str], bool]
NotifyFn = Callable[[str, str], None]
PidAliveFn = Callable[[int], bool]
PortFinderFn = Callable[[int, int], int]


def _utc_now_iso() -> str:
    """回傳目前 UTC 時間的 ISO-8601 字串。"""
    return datetime.now(timezone.utc).isoformat()


def _validate_loopback_host(host: str) -> str:
    """確保啟動器僅監聽本機迴路位址，避免擴大網路暴露面。"""
    cleaned = (host or "").strip()
    if cleaned not in _ALLOWED_LOOPBACK_HOSTS:
        raise LauncherError(
            f"桌面啟動器僅允許綁定本機迴路位址（127.0.0.1 / localhost / ::1），不允許：{host!r}"
        )
    return cleaned


def _format_base_url(host: str, port: int) -> str:
    """組裝本機工作台網址。"""
    if ":" in host and not host.startswith("["):
        return f"http://[{host}]:{port}/"
    return f"http://{host}:{port}/"


def _build_local_http_opener() -> urllib.request.OpenerDirector:
    """建立略過系統 HTTP Proxy 的 opener，避免公司內網代理攔截 ``127.0.0.1``。"""
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def read_lock_file(lock_path: Path) -> LockInfo | None:
    """讀取 ``launcher.lock``；檔案不存在或內容無效／毀損時回傳 ``None``。"""
    if not lock_path.is_file():
        return None
    try:
        raw = json.loads(lock_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, ValueError):
        return None

    if not isinstance(raw, dict):
        return None
    pid = raw.get("pid")
    port = raw.get("port")
    started_at = raw.get("started_at")

    if isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0:
        return None
    if isinstance(port, bool) or not isinstance(port, int) or not (1 <= port <= 65535):
        return None
    if not isinstance(started_at, str) or not started_at.strip():
        return None

    return LockInfo(pid=pid, port=port, started_at=started_at)


def write_lock_file(lock_path: Path, info: LockInfo) -> None:
    """以原子替換方式（同目錄暫存檔 + ``os.replace``）寫入 ``launcher.lock``。"""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(info.to_dict(), ensure_ascii=False, indent=2) + "\n"
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=lock_path.parent,
            prefix=f".{lock_path.name}.",
            suffix=".tmp",
            delete=False,
        ) as tmp_file:
            tmp_path = Path(tmp_file.name)
            tmp_file.write(payload)
            tmp_file.flush()
            os.fsync(tmp_file.fileno())
        os.replace(tmp_path, lock_path)
    except BaseException:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
        raise


@contextmanager
def _startup_file_lock(lock_path: Path) -> Iterator[None]:
    """跨行程啟動互斥鎖（``startup.lock``），避免雙擊同時通過鎖檢查而啟動兩套後端。"""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fh = lock_path.open("a+", encoding="utf-8")
    locked_kind: str | None = None
    try:
        if sys.platform == "win32":
            try:
                import msvcrt  # noqa: PLC0415

                fh.seek(0)
                if fh.tell() == 0 and lock_path.stat().st_size == 0:
                    fh.write(" ")
                    fh.flush()
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_LOCK, 1)
                locked_kind = "msvcrt"
            except (ImportError, OSError):
                locked_kind = None
        else:
            try:
                import fcntl  # noqa: PLC0415

                fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
                locked_kind = "fcntl"
            except (ImportError, OSError):
                locked_kind = None
        yield
    finally:
        if locked_kind == "msvcrt":
            try:
                import msvcrt  # noqa: PLC0415

                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
        elif locked_kind == "fcntl":
            try:
                import fcntl  # noqa: PLC0415

                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
        try:
            fh.close()
        except OSError:
            pass


def remove_lock_file_if_owned(lock_path: Path, *, pid: int, port: int) -> bool:
    """僅當 ``launcher.lock`` 仍屬於指定 ``(pid, port)`` 時才移除，避免誤刪他實例鎖檔。"""
    current = read_lock_file(lock_path)
    if current is None:
        return False
    if current.pid != pid or current.port != port:
        return False
    try:
        lock_path.unlink(missing_ok=True)
        return True
    except OSError:
        return False


def default_is_pid_alive(pid: int) -> bool:
    """跨平台檢查指定 PID 是否仍在執行。"""
    if isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0:
        return False
    if sys.platform == "win32":
        try:
            from ctypes import wintypes  # noqa: PLC0415

            kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
            kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            kernel32.OpenProcess.restype = wintypes.HANDLE
            kernel32.GetExitCodeProcess.argtypes = [
                wintypes.HANDLE,
                ctypes.POINTER(wintypes.DWORD),
            ]
            kernel32.GetExitCodeProcess.restype = wintypes.BOOL
            kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
            kernel32.CloseHandle.restype = wintypes.BOOL

            handle = kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if not handle:
                return False
            try:
                exit_code = wintypes.DWORD(0)
                if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                    return False
                return exit_code.value == _STILL_ACTIVE_WIN32
            finally:
                kernel32.CloseHandle(handle)
        except Exception:
            return False

    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def find_available_port(
    port_start: int = DEFAULT_PORT_START,
    port_end: int = DEFAULT_PORT_END,
    *,
    host: str = DEFAULT_HOST,
) -> int:
    """於 ``[port_start, port_end]`` 範圍內綁定測試並回傳第一個可用本機埠。"""
    validated_host = _validate_loopback_host(host)
    if port_start < 1 or port_end > 65535 or port_start > port_end:
        raise LauncherError(f"無效的連接埠範圍：{port_start}–{port_end}。")

    family = socket.AF_INET6 if ":" in validated_host else socket.AF_INET
    for port in range(port_start, port_end + 1):
        with socket.socket(family, socket.SOCK_STREAM) as sock:
            # Windows 的 SO_REUSEADDR 允許雙重綁定 LISTEN 埠，故僅於 POSIX 啟用以略過 TIME_WAIT
            if sys.platform != "win32":
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.bind((validated_host, port))
            except OSError:
                continue
            return port

    raise LauncherError(
        f"連接埠 {port_start}–{port_end} 皆已被佔用，無法啟動背景審閱服務；請關閉其他佔用程式後重試。"
    )


def default_health_check(
    port: int,
    *,
    host: str = DEFAULT_HOST,
    timeout: float = DEFAULT_HTTP_TIMEOUT,
) -> bool:
    """呼叫 ``GET http://<host>:<port>/health``，回傳是否為 HTTP 200 健康狀態。"""
    url = f"{_format_base_url(host, port)}health"
    opener = _build_local_http_opener()
    try:
        with opener.open(url, timeout=timeout) as resp:
            return getattr(resp, "status", resp.getcode()) == 200
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return False


def default_status_check(
    port: int,
    *,
    host: str = DEFAULT_HOST,
    timeout: float = DEFAULT_HTTP_TIMEOUT,
) -> dict[str, Any] | None:
    """呼叫 ``GET http://<host>:<port>/api/v1/system/status``，成功回傳 JSON 字典，否則 ``None``。"""
    url = f"{_format_base_url(host, port)}api/v1/system/status"
    opener = _build_local_http_opener()
    try:
        with opener.open(url, timeout=timeout) as resp:
            if getattr(resp, "status", resp.getcode()) != 200:
                return None
            payload = json.loads(resp.read().decode("utf-8"))
            return payload if isinstance(payload, dict) else None
    except (urllib.error.URLError, TimeoutError, OSError, ValueError, json.JSONDecodeError):
        return None


def parse_queue_busy_status(status_payload: Mapping[str, Any] | None) -> QueueBusyStatus:
    """解析 ``/api/v1/system/status`` 回應中的 ``queue.running_job_id`` 與 ``queue.cancelling``。"""
    if status_payload is None:
        return QueueBusyStatus(busy=False, reachable=False, reason="無法連線取得系統狀態")

    queue = status_payload.get("queue")
    if not isinstance(queue, Mapping):
        return QueueBusyStatus(busy=False, reachable=True, reason="")

    raw_running = queue.get("running_job_id")
    running_job_id = raw_running.strip() if isinstance(raw_running, str) and raw_running.strip() else None

    raw_cancelling = queue.get("cancelling", 0)
    if isinstance(raw_cancelling, bool):
        cancelling = 1 if raw_cancelling else 0
    elif isinstance(raw_cancelling, (int, float)):
        cancelling = max(0, int(raw_cancelling))
    else:
        cancelling = 0

    reasons: list[str] = []
    if running_job_id:
        reasons.append(f"任務 {running_job_id} 執行中")
    if cancelling > 0:
        reasons.append(f"有 {cancelling} 個任務正在停止中")

    return QueueBusyStatus(
        busy=bool(running_job_id) or cancelling > 0,
        running_job_id=running_job_id,
        cancelling=cancelling,
        reachable=True,
        reason="、".join(reasons),
    )


def default_open_browser(url: str) -> bool:
    """以系統預設瀏覽器開啟指定網址。"""
    try:
        return bool(webbrowser.open(url))
    except Exception:
        return False


def default_open_logs(target: Path) -> bool:
    """以作業系統預設方式開啟日誌檔或日誌目錄。"""
    try:
        if sys.platform == "win32":
            os.startfile(str(target))  # type: ignore[attr-defined]
            return True
        opener_cmd = ["open", str(target)] if sys.platform == "darwin" else ["xdg-open", str(target)]
        proc = subprocess.Popen(
            opener_cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        threading.Thread(target=proc.wait, daemon=True).start()
        return True
    except Exception:
        return False


def default_confirm_quit(message: str) -> bool:
    """顯示作業系統原生確認對話框（預設選取「取消」以防誤觸中斷任務）。"""
    if sys.platform == "win32":
        try:
            from ctypes import wintypes  # noqa: PLC0415

            user32 = ctypes.windll.user32  # type: ignore[attr-defined]
            user32.MessageBoxW.argtypes = [
                wintypes.HWND,
                wintypes.LPCWSTR,
                wintypes.LPCWSTR,
                wintypes.UINT,
            ]
            user32.MessageBoxW.restype = ctypes.c_int

            flags = _MB_YESNO | _MB_ICONWARNING | _MB_DEFBUTTON2
            choice = user32.MessageBoxW(None, message, _CONFIRM_DIALOG_TITLE, flags)
            return choice == _IDYES
        except Exception:
            return False

    if sys.platform == "darwin":
        script = (
            "on run argv\n"
            "  set msg to item 1 of argv\n"
            "  set ttl to item 2 of argv\n"
            '  set res to display dialog msg with title ttl buttons {"取消", "仍要結束"} '
            'default button "取消" with icon caution\n'
            "  return button returned of res\n"
            "end run"
        )
        try:
            completed = subprocess.run(
                ["osascript", "-e", script, message, _CONFIRM_DIALOG_TITLE],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
            return completed.returncode == 0 and "仍要結束" in completed.stdout
        except Exception:
            return False

    if sys.stdin is not None and sys.stdin.isatty():
        try:
            answer = input(f"{message}\n確定仍要結束嗎？[y/N]: ").strip().lower()
            return answer in ("y", "yes")
        except (EOFError, KeyboardInterrupt):
            return False
    return False


def default_notify(title: str, message: str) -> None:
    """預設通知輸出：印出繁體中文訊息至 stderr（GUI 系統匣模式可覆寫為氣泡通知）。"""
    print(f"[{title}] {message}", file=sys.stderr, flush=True)


def _rotate_file_if_needed(
    log_path: Path,
    *,
    max_bytes: int = DEFAULT_LOG_MAX_BYTES,
    backup_count: int = DEFAULT_LOG_BACKUP_COUNT,
) -> None:
    """若日誌檔超過上限大小，依 ``.1``、``.2``…順序進行輪替。"""
    if backup_count <= 0 or not log_path.is_file():
        return
    try:
        if log_path.stat().st_size < max_bytes:
            return
        for index in range(backup_count, 0, -1):
            src = log_path if index == 1 else log_path.with_name(f"{log_path.name}.{index - 1}")
            dst = log_path.with_name(f"{log_path.name}.{index}")
            if src.exists():
                os.replace(src, dst)
    except OSError:
        return


def _read_log_tail(log_path: Path, limit: int = _LOG_SNIPPET_LIMIT) -> str:
    """讀取日誌檔尾端精簡片段，供錯誤訊息除錯參考。"""
    if not log_path.is_file():
        return ""
    try:
        text = log_path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""
    if not text:
        return ""
    if len(text) > limit:
        return "..." + text[-limit:]
    return text


def _default_process_factory(
    cmd: Sequence[str],
    env: dict[str, str],
    log_stream: IO[str] | None,
) -> ManagedProcess:
    """預設子程序啟動器：Windows 隱藏主控台視窗並建立獨立群組以支援優雅終止。"""
    kwargs: dict[str, Any] = {
        "env": env,
        "stdin": subprocess.DEVNULL,
        "stdout": log_stream if log_stream is not None else subprocess.DEVNULL,
        "stderr": subprocess.STDOUT,
    }
    if sys.platform == "win32":
        create_no_window = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        create_new_group = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        kwargs["creationflags"] = create_no_window | create_new_group
    return subprocess.Popen(list(cmd), **kwargs)


def _setup_launcher_logger(
    logs_dir: Path,
    *,
    max_bytes: int = DEFAULT_LOG_MAX_BYTES,
    backup_count: int = DEFAULT_LOG_BACKUP_COUNT,
) -> tuple[logging.Logger, logging.Handler]:
    """建立寫入 ``logs/launcher.log`` 的輪替日誌器。"""
    logs_dir.mkdir(parents=True, exist_ok=True)
    log_path = logs_dir / "launcher.log"
    logger = logging.getLogger(f"meeting_desktop.launcher.{os.getpid()}.{id(logs_dir)}")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    handler = logging.handlers.RotatingFileHandler(
        log_path,
        maxBytes=max_bytes,
        backupCount=backup_count,
        encoding="utf-8",
    )
    handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
    logger.addHandler(handler)
    return logger, handler


def _graceful_terminate_process(proc: ManagedProcess) -> None:
    """對後端行程送出優雅終止訊號（Windows 嘗試 CTRL_BREAK_EVENT，其餘使用 terminate）。"""
    if sys.platform == "win32" and hasattr(signal, "CTRL_BREAK_EVENT") and hasattr(proc, "send_signal"):
        try:
            proc.send_signal(signal.CTRL_BREAK_EVENT)  # type: ignore[attr-defined]
            return
        except Exception:
            pass
    proc.terminate()


class DesktopLauncher:
    """跨平台桌面工作台啟動器控制器。"""

    def __init__(
        self,
        paths: RuntimePaths | None = None,
        *,
        host: str = DEFAULT_HOST,
        port_start: int = DEFAULT_PORT_START,
        port_end: int = DEFAULT_PORT_END,
        static_dir: Path | str | None = None,
        bin_dir: Path | str | None = None,
        app_dir: Path | str | None = None,
        app_version: str | None = None,
        python_executable: str | Path | None = None,
        uv_path: str | Path | None = None,
        cuda_index_url: str = DEFAULT_CUDA_INDEX_URL,
        open_browser_on_start: bool = True,
        ready_timeout: float = DEFAULT_READY_TIMEOUT,
        health_interval: float = DEFAULT_HEALTH_INTERVAL,
        shutdown_timeout: float = DEFAULT_SHUTDOWN_TIMEOUT,
        log_max_bytes: int = DEFAULT_LOG_MAX_BYTES,
        log_backup_count: int = DEFAULT_LOG_BACKUP_COUNT,
        base_env: Mapping[str, str] | None = None,
        process_factory: ProcessFactory | None = None,
        health_check: HealthCheckFn | None = None,
        status_check: StatusCheckFn | None = None,
        open_browser: OpenBrowserFn | None = None,
        open_logs: OpenLogsFn | None = None,
        confirm_quit: ConfirmQuitFn | None = None,
        notify: NotifyFn | None = None,
        is_pid_alive: PidAliveFn | None = None,
        port_finder: PortFinderFn | None = None,
        runtime_manager: RuntimeManager | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        clock_fn: Callable[[], float] = time.monotonic,
    ) -> None:
        self.host = _validate_loopback_host(host)
        self.paths = resolve_runtime_paths() if paths is None else paths
        self.port_start = port_start
        self.port_end = port_end
        self.static_dir = Path(static_dir) if static_dir is not None else None
        self.bin_dir = Path(bin_dir) if bin_dir is not None else None
        self.app_dir = Path(app_dir) if app_dir is not None else None
        self.app_version = app_version
        self.python_executable = Path(python_executable) if python_executable is not None else None
        self.uv_path = Path(uv_path) if uv_path is not None else None
        self.cuda_index_url = cuda_index_url
        self.open_browser_on_start = open_browser_on_start
        self.ready_timeout = ready_timeout
        self.health_interval = health_interval
        self.shutdown_timeout = shutdown_timeout
        self.log_max_bytes = log_max_bytes
        self.log_backup_count = log_backup_count
        self._base_env = base_env

        self._process_factory: ProcessFactory = (
            _default_process_factory if process_factory is None else process_factory
        )
        self._health_check: HealthCheckFn = (
            (lambda port: default_health_check(port, host=self.host))
            if health_check is None
            else health_check
        )
        self._status_check: StatusCheckFn = (
            (lambda port: default_status_check(port, host=self.host))
            if status_check is None
            else status_check
        )
        self._open_browser: OpenBrowserFn = (
            default_open_browser if open_browser is None else open_browser
        )
        self._open_logs: OpenLogsFn = default_open_logs if open_logs is None else open_logs
        self._confirm_quit: ConfirmQuitFn = (
            default_confirm_quit if confirm_quit is None else confirm_quit
        )
        self._notify: NotifyFn = default_notify if notify is None else notify
        self._is_pid_alive: PidAliveFn = (
            default_is_pid_alive if is_pid_alive is None else is_pid_alive
        )
        self._port_finder: PortFinderFn = (
            (lambda start, end: find_available_port(start, end, host=self.host))
            if port_finder is None
            else port_finder
        )
        self._runtime_manager = runtime_manager or RuntimeManager(
            self.paths,
            bin_dir=self._effective_bin_dir(),
        )
        self._sleep_fn = sleep_fn
        self._clock_fn = clock_fn

        self._proc: ManagedProcess | None = None
        self._active_pid: int | None = None
        self._active_port: int | None = None
        self._active_url: str | None = None
        self._owns_process: bool = False
        self._server_log_stream: IO[str] | None = None
        self._logger: logging.Logger | None = None
        self._logger_handler: logging.Handler | None = None
        self._quit_lock = threading.Lock()
        self._log_lock = threading.Lock()

    @property
    def server_log_path(self) -> Path:
        """後端審閱服務日誌路徑。"""
        return self.paths.logs_dir / "server.log"

    @property
    def launcher_log_path(self) -> Path:
        """桌面啟動器日誌路徑。"""
        return self.paths.logs_dir / "launcher.log"

    @property
    def active_url(self) -> str | None:
        """目前執行中或已附掛的工作台網址。"""
        return self._active_url

    @property
    def active_port(self) -> int | None:
        """目前執行中或已附掛的連接埠。"""
        return self._active_port

    @property
    def active_pid(self) -> int | None:
        """目前執行中或已附掛之後端行程 PID。"""
        return self._active_pid

    @property
    def process(self) -> ManagedProcess | None:
        """由本啟動器直接啟動之後端行程（附掛模式下為 ``None``）。"""
        return self._proc

    def _effective_bin_dir(self) -> Path | None:
        """僅當隨附 ``bin/`` 目錄存在時才回傳，以利注入 ``PATH``。"""
        if self.bin_dir is not None and self.bin_dir.is_dir():
            return self.bin_dir
        return None

    def _resolve_python_executable(self) -> str:
        """解析啟動後端服務所用的 Python 執行檔（優先使用運行期 ``.venv``）。"""
        if self.python_executable is not None:
            return str(self.python_executable)
        venv_py = venv_python_path(self.paths.venv_dir)
        if venv_py.is_file():
            return str(venv_py)
        return sys.executable

    def _ensure_logger(self) -> logging.Logger:
        with self._log_lock:
            if self._logger is None:
                self._logger, self._logger_handler = _setup_launcher_logger(
                    self.paths.logs_dir,
                    max_bytes=self.log_max_bytes,
                    backup_count=self.log_backup_count,
                )
            return self._logger

    def _close_log_resources(self) -> None:
        with self._log_lock:
            if self._server_log_stream is not None:
                try:
                    self._server_log_stream.flush()
                    self._server_log_stream.close()
                except OSError:
                    pass
                self._server_log_stream = None
            if self._logger is not None and self._logger_handler is not None:
                try:
                    self._logger_handler.flush()
                    self._logger.removeHandler(self._logger_handler)
                    self._logger_handler.close()
                except OSError:
                    pass
                self._logger = None
                self._logger_handler = None

    def _build_backend_command(self, port: int) -> list[str]:
        cmd = [
            self._resolve_python_executable(),
            "-m",
            "pipeline.cli",
            "serve",
            "--host",
            self.host,
            "--port",
            str(port),
        ]
        if self.static_dir is not None:
            cmd.extend(["--static-dir", str(self.static_dir)])
        return cmd

    def _build_backend_env(self) -> dict[str, str]:
        env = build_subprocess_env(
            base_env=self._base_env,
            bin_dir=self._effective_bin_dir(),
        )
        # 避免外層啟動器用來載入 launcher 的 PYTHONPATH（例如指向 app_dir）
        # 遮蔽 runtime/.venv 內已安裝的套件版本與相依套件。
        using_venv = self.python_executable is None and venv_python_path(self.paths.venv_dir).is_file()
        if using_venv:
            env.pop("PYTHONPATH", None)
        elif self.app_dir is not None and env.get("PYTHONPATH"):
            app_dir_norm = os.path.normpath(str(self.app_dir.resolve()))
            remaining = [
                entry
                for entry in env["PYTHONPATH"].split(os.pathsep)
                if entry and os.path.normpath(str(Path(entry).resolve())) != app_dir_norm
            ]
            if remaining:
                env["PYTHONPATH"] = os.pathsep.join(remaining)
            else:
                env.pop("PYTHONPATH", None)
        return env

    def _safe_health_check(self, port: int) -> bool:
        try:
            return bool(self._health_check(port))
        except Exception:
            return False

    def _safe_status_check(self, port: int) -> dict[str, Any] | None:
        try:
            return self._status_check(port)
        except Exception:
            return None

    def _safe_pid_alive(self, pid: int) -> bool:
        try:
            return bool(self._is_pid_alive(pid))
        except Exception:
            return False

    def _wait_for_ready(self, proc: ManagedProcess, port: int) -> None:
        deadline = self._clock_fn() + self.ready_timeout
        while True:
            exit_code = proc.poll()
            if exit_code is not None:
                snippet = _read_log_tail(self.server_log_path)
                detail = f"\n日誌摘要：\n{snippet}" if snippet else ""
                raise LauncherError(
                    f"背景審閱服務意外結束（結束碼 {exit_code}）。日誌路徑：{self.server_log_path}{detail}"
                )
            if self._safe_health_check(port):
                return
            if self._clock_fn() >= deadline:
                raise LauncherError(
                    f"等待背景審閱服務就緒逾時（{self.ready_timeout:.1f} 秒）。日誌路徑：{self.server_log_path}"
                )
            self._sleep_fn(self.health_interval)

    def _terminate_proc_silently(self, proc: ManagedProcess) -> bool:
        """終止受控子程序並於逾時後強制結束，回傳是否曾強制終止。"""
        if proc.poll() is not None:
            return False
        forced_kill = False
        try:
            _graceful_terminate_process(proc)
            proc.wait(timeout=self.shutdown_timeout)
        except subprocess.TimeoutExpired:
            forced_kill = True
            try:
                proc.kill()
                proc.wait(timeout=3.0)
            except Exception:
                pass
        except Exception:
            forced_kill = True
            try:
                proc.kill()
            except Exception:
                pass
        return forced_kill

    def start(self) -> StartResult:
        """檢查單一實例鎖、自動選埠、啟動背景服務、等待 ``/health`` 並開啟瀏覽器。"""
        self.paths.runtime_dir.mkdir(parents=True, exist_ok=True)
        self.paths.logs_dir.mkdir(parents=True, exist_ok=True)
        logger = self._ensure_logger()

        startup_lock_path = self.paths.runtime_dir / "startup.lock"
        with _startup_file_lock(startup_lock_path):
            recovered_stale_lock = False
            had_lock_file = self.paths.lock_path.exists()
            existing_lock = read_lock_file(self.paths.lock_path)

            if existing_lock is not None:
                pid_alive = self._safe_pid_alive(existing_lock.pid)
                healthy = pid_alive and self._safe_health_check(existing_lock.port)
                if pid_alive and healthy:
                    url = _format_base_url(self.host, existing_lock.port)
                    self._active_pid = existing_lock.pid
                    self._active_port = existing_lock.port
                    self._active_url = url
                    self._owns_process = False
                    self._proc = None
                    logger.info(
                        "偵測到執行中實例（pid=%s, port=%s），直接開啟工作台 %s",
                        existing_lock.pid,
                        existing_lock.port,
                        url,
                    )
                    self._close_log_resources()
                    if self.open_browser_on_start:
                        self._open_browser(url)
                    return StartResult(
                        mode="attached",
                        port=existing_lock.port,
                        url=url,
                        pid=existing_lock.pid,
                        recovered_stale_lock=False,
                    )

                recovered_stale_lock = True
                logger.warning(
                    "偵測到過期鎖檔（pid=%s, port=%s, alive=%s, healthy=%s），自動回收並重新啟動",
                    existing_lock.pid,
                    existing_lock.port,
                    pid_alive,
                    healthy,
                )
                self.paths.lock_path.unlink(missing_ok=True)
            elif had_lock_file:
                recovered_stale_lock = True
                logger.warning("偵測到毀損的鎖檔 %s，自動回收並重新啟動", self.paths.lock_path)
                self.paths.lock_path.unlink(missing_ok=True)

            port = self._port_finder(self.port_start, self.port_end)
            cmd = self._build_backend_command(port)
            env = self._build_backend_env()
            url = _format_base_url(self.host, port)

            _rotate_file_if_needed(
                self.server_log_path,
                max_bytes=self.log_max_bytes,
                backup_count=self.log_backup_count,
            )
            log_stream = self.server_log_path.open("a", encoding="utf-8", errors="replace")
            self._server_log_stream = log_stream

            proc: ManagedProcess | None = None
            lock_written = False
            try:
                log_stream.write(
                    f"\n=== 啟動背景審閱服務 ({_utc_now_iso()}) | port={port} | cmd={' '.join(cmd)} ===\n"
                )
                log_stream.flush()
                logger.info("啟動背景審閱服務：port=%s cmd=%s", port, cmd)
                proc = self._process_factory(cmd, env, log_stream)
                self._wait_for_ready(proc, port)
                lock_info = LockInfo(
                    pid=int(proc.pid),
                    port=port,
                    started_at=_utc_now_iso(),
                )
                write_lock_file(self.paths.lock_path, lock_info)
                lock_written = True
            except Exception:
                if proc is not None and proc.poll() is None:
                    self._terminate_proc_silently(proc)
                if lock_written and proc is not None:
                    remove_lock_file_if_owned(
                        self.paths.lock_path,
                        pid=int(proc.pid),
                        port=port,
                    )
                self._close_log_resources()
                raise

            self._proc = proc
            self._active_pid = int(proc.pid)
            self._active_port = port
            self._active_url = url
            self._owns_process = True
            logger.info("背景審閱服務就緒：pid=%s url=%s", self._active_pid, url)

        if self.open_browser_on_start:
            self._open_browser(url)

        return StartResult(
            mode="started",
            port=port,
            url=url,
            pid=self._active_pid,
            recovered_stale_lock=recovered_stale_lock,
        )

    def open_workbench(self) -> bool:
        """以預設瀏覽器開啟目前工作台網址。"""
        if not self._active_url:
            return False
        return bool(self._open_browser(self._active_url))

    def open_logs(self) -> bool:
        """以系統預設方式開啟日誌檔（若尚未存在則開啟日誌目錄）。"""
        self.paths.logs_dir.mkdir(parents=True, exist_ok=True)
        target = self.server_log_path if self.server_log_path.is_file() else self.paths.logs_dir
        return bool(self._open_logs(target))

    def install_gpu(self) -> GpuInstallResult:
        """觸發按需本機 GPU（CUDA／MLX）套件安裝並通知結果。"""
        if self.app_dir is None:
            result = GpuInstallResult(
                ok=False,
                mode="unsupported",
                message="未指定主程式目錄（--app-dir），無法執行一鍵本機 GPU 套件安裝。",
                commands=(),
            )
            self._notify("本機 GPU 套件安裝", result.message)
            return result

        logger = self._ensure_logger()
        backend_running = self._active_pid is not None
        if backend_running:
            logger.warning(
                "背景審閱服務目前執行中（pid=%s）；建議安裝完成後關閉並重新啟動，以避免套件檔案被鎖定。",
                self._active_pid,
            )
        logger.info("開始安裝／修復本機 GPU 套件：app_dir=%s", self.app_dir)
        result = self._runtime_manager.install_gpu(
            self.app_dir,
            uv_path=self.uv_path,
            cuda_index_url=self.cuda_index_url,
            bin_dir=self._effective_bin_dir(),
        )
        message = result.message
        if backend_running and "重新啟動" not in message:
            message = f"{message}（提醒：背景服務執行中，請關閉並重新啟動以套用更新。）"
        if result.ok:
            logger.info("本機 GPU 套件安裝成功：%s", message)
        else:
            logger.warning("本機 GPU 套件安裝失敗：%s", message)
        self._notify("本機 GPU 套件安裝", message)
        return result

    def check_queue_busy(self) -> QueueBusyStatus:
        """查詢目前背景服務是否仍有執行中或停止中任務。"""
        if self._active_port is None:
            return QueueBusyStatus(busy=False, reachable=False, reason="未有執行中的背景服務")
        payload = self._safe_status_check(self._active_port)
        return parse_queue_busy_status(payload)

    def request_quit(self) -> QuitResult:
        """執行安全退出：忙線先彈原生確認視窗，閒置或確認後優雅終止後端並清除鎖檔。"""
        if not self._quit_lock.acquire(blocking=False):
            return QuitResult(closed=False, reason="正在處理結束流程，請稍候")
        try:
            if self._active_port is None or self._active_pid is None:
                self._close_log_resources()
                return QuitResult(closed=True, reason="未有執行中的背景服務")

            logger = self._ensure_logger()
            busy_status = self.check_queue_busy()
            if busy_status.busy:
                message = (
                    f"目前尚有背景任務正在處理中（{busy_status.reason}）。\n"
                    "現在結束將中斷未完成的轉錄、融合校正或總結作業。\n\n"
                    "確定仍要結束應用程式嗎？"
                )
                confirmed = bool(self._confirm_quit(message))
                if not confirmed:
                    logger.info("使用者取消結束（%s）", busy_status.reason)
                    return QuitResult(
                        closed=False,
                        cancelled_by_user=True,
                        reason="使用者取消結束",
                    )

            forced_kill = False
            if self._owns_process and self._proc is not None:
                logger.info("正在關閉背景審閱服務：pid=%s port=%s", self._active_pid, self._active_port)
                forced_kill = self._terminate_proc_silently(self._proc)
                remove_lock_file_if_owned(
                    self.paths.lock_path,
                    pid=self._active_pid,
                    port=self._active_port,
                )
                logger.info(
                    "背景審閱服務已關閉（forced_kill=%s）",
                    forced_kill,
                )

            self._proc = None
            self._active_pid = None
            self._active_port = None
            self._active_url = None
            self._owns_process = False
            self._close_log_resources()
            return QuitResult(
                closed=True,
                forced_kill=forced_kill,
                reason="已安全關閉背景服務",
            )
        finally:
            self._quit_lock.release()

    def stop(self) -> QuitResult:
        """``request_quit()`` 的別名，提供一致的控制器生命週期介面。"""
        return self.request_quit()


def _create_tray_image() -> Any:
    """使用 Pillow 動態繪製 64×64 系統匣圖示（不依賴額外二進位圖檔）。"""
    from PIL import Image, ImageDraw  # noqa: PLC0415

    size = 64
    image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((4, 4, 60, 60), radius=14, fill=(24, 90, 157, 255))
    # 簡潔麥克風圖形
    draw.rounded_rectangle((24, 15, 40, 38), radius=8, fill=(255, 255, 255, 255))
    draw.arc((18, 22, 46, 46), start=0, end=180, fill=(255, 255, 255, 255), width=3)
    draw.line((32, 46, 32, 52), fill=(255, 255, 255, 255), width=3)
    draw.line((23, 52, 41, 52), fill=(255, 255, 255, 255), width=3)
    return image


def _run_foreground_wait(launcher: DesktopLauncher, *, poll_interval: float = 0.5) -> int:
    """無頭／無系統匣退化模式：於前景等待 Ctrl+C、SIGTERM 或後端結束後安全清理。"""
    stop_event = threading.Event()
    previous_handlers: dict[int, Any] = {}

    def _handle_signal(_signum: int, _frame: Any) -> None:
        stop_event.set()

    if threading.current_thread() is threading.main_thread():
        for sig_name in ("SIGINT", "SIGTERM"):
            sig = getattr(signal, sig_name, None)
            if sig is not None:
                previous_handlers[sig] = signal.getsignal(sig)
                signal.signal(sig, _handle_signal)

    try:
        while True:
            try:
                while not stop_event.is_set():
                    proc = launcher.process
                    if proc is not None and proc.poll() is not None:
                        launcher.request_quit()
                        return 0
                    stop_event.wait(poll_interval)
                result = launcher.request_quit()
                if result.closed:
                    return 0
                stop_event.clear()
            except KeyboardInterrupt:
                result = launcher.request_quit()
                if result.closed:
                    return 0
                stop_event.clear()
    finally:
        for sig, prev in previous_handlers.items():
            signal.signal(sig, prev)


def run_tray_or_wait(
    launcher: DesktopLauncher,
    *,
    headless: bool = False,
    tray_module_loader: Callable[[], tuple[Any, Any]] | None = None,
) -> int:
    """啟動純 Python 系統匣；若為無頭模式或缺乏 ``pystray``／GUI，則退化為前景等待。"""
    if headless:
        print(
            f"無頭模式運行中：{launcher.active_url}（按 Ctrl+C 安全關閉）",
            file=sys.stderr,
            flush=True,
        )
        return _run_foreground_wait(launcher)

    try:
        if tray_module_loader is not None:
            pystray, _pil = tray_module_loader()
            icon_image = _create_tray_image() if _pil is None else _pil
        else:
            import pystray  # type: ignore[import-not-found]  # noqa: PLC0415

            icon_image = _create_tray_image()
    except Exception:
        print(
            f"目前環境未安裝 pystray/Pillow 或無可用圖形系統匣，已切換至前景等待模式：{launcher.active_url}（按 Ctrl+C 安全關閉）",
            file=sys.stderr,
            flush=True,
        )
        return _run_foreground_wait(launcher)

    tray_state_lock = threading.Lock()
    tray_state = {"gpu_running": False, "quit_running": False}
    icon_holder: dict[str, Any] = {}

    def _tray_notify(title: str, message: str) -> None:
        icon = icon_holder.get("icon")
        if icon is not None and hasattr(icon, "notify"):
            try:
                icon.notify(message, title)
                return
            except Exception:
                pass
        default_notify(title, message)

    launcher._notify = _tray_notify

    def _on_open(_icon: Any, _item: Any) -> None:
        launcher.open_workbench()

    def _on_logs(_icon: Any, _item: Any) -> None:
        launcher.open_logs()

    def _on_install_gpu(_icon: Any, _item: Any) -> None:
        with tray_state_lock:
            if tray_state["quit_running"]:
                _tray_notify("本機 GPU 套件安裝", "應用程式正在結束中，無法啟動 GPU 套件安裝。")
                return
            if tray_state["gpu_running"]:
                _tray_notify("本機 GPU 套件安裝", "已有 GPU 套件安裝作業正在執行中，請稍候。")
                return
            tray_state["gpu_running"] = True

        def _worker() -> None:
            try:
                reminder = (
                    "（提醒：背景服務執行中，建議安裝完成後重新啟動以套用更新。）"
                    if launcher.active_pid is not None
                    else ""
                )
                _tray_notify(
                    "本機 GPU 套件安裝",
                    f"正在背景安裝／修復本機 GPU 套件，請稍候…{reminder}",
                )
                launcher.install_gpu()
            finally:
                with tray_state_lock:
                    tray_state["gpu_running"] = False

        threading.Thread(target=_worker, daemon=True).start()

    def _on_quit(icon: Any, _item: Any) -> None:
        with tray_state_lock:
            if tray_state["quit_running"]:
                return
            if tray_state["gpu_running"]:
                _tray_notify("結束應用程式", "本機 GPU 套件正在安裝中，請等待完成後再結束。")
                return
            tray_state["quit_running"] = True

        def _quit_worker() -> None:
            try:
                result = launcher.request_quit()
                if result.closed:
                    icon.stop()
            finally:
                with tray_state_lock:
                    tray_state["quit_running"] = False

        threading.Thread(target=_quit_worker, daemon=True).start()

    menu = pystray.Menu(
        pystray.MenuItem(TRAY_MENU_LABELS["open"], _on_open, default=True),
        pystray.MenuItem(TRAY_MENU_LABELS["logs"], _on_logs),
        pystray.MenuItem(TRAY_MENU_LABELS["gpu"], _on_install_gpu),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem(TRAY_MENU_LABELS["quit"], _on_quit),
    )
    icon = pystray.Icon("meeting-stt", icon_image, "會議轉錄與審閱工作台", menu)
    icon_holder["icon"] = icon

    try:
        icon.run()
    except Exception as exc:
        print(
            f"系統匣啟動失敗（{exc}），已切換至前景等待模式：{launcher.active_url}（按 Ctrl+C 安全關閉）",
            file=sys.stderr,
            flush=True,
        )
        return _run_foreground_wait(launcher)
    return 0


def build_parser() -> argparse.ArgumentParser:
    """建立桌面啟動器命令列參數解析器（繁體中文）。"""
    parser = argparse.ArgumentParser(
        prog="meeting-desktop",
        description="會議轉錄與審閱工作台桌面啟動器（單一實例鎖、自動選埠與系統匣常駐）",
    )
    parser.add_argument("--static-dir", type=Path, default=None, help="打包後的前端靜態資源目錄")
    parser.add_argument("--runtime-dir", type=Path, default=None, help="覆寫分離式 runtime 目錄路徑")
    parser.add_argument("--bin-dir", type=Path, default=None, help="隨附工具 bin/ 目錄路徑（前置加入 PATH）")
    parser.add_argument("--app-dir", type=Path, default=None, help="主程式原始碼目錄路徑（供同步與 GPU 安裝使用）")
    parser.add_argument("--app-version", default=None, help="主程式版本字串（搭配 --app-dir 同步時使用）")
    parser.add_argument(
        "--base-python-path",
        type=Path,
        default=None,
        help="指定建立運行期 .venv 所用的基礎 Python 執行檔路徑（不會覆寫後端執行檔）",
    )
    parser.add_argument(
        "--python-path",
        type=Path,
        default=None,
        help="明確覆寫後端服務使用的 Python 執行檔路徑（預設優先使用 runtime/.venv）",
    )
    parser.add_argument("--uv-path", type=Path, default=None, help="指定 uv 執行檔路徑")
    parser.add_argument(
        "--port-start",
        type=int,
        default=DEFAULT_PORT_START,
        help=f"自動選埠起始埠號（預設：{DEFAULT_PORT_START}）",
    )
    parser.add_argument(
        "--port-end",
        type=int,
        default=DEFAULT_PORT_END,
        help=f"自動選埠結束埠號（預設：{DEFAULT_PORT_END}）",
    )
    parser.add_argument("--no-browser", action="store_true", help="啟動後不自動開啟系統預設瀏覽器")
    parser.add_argument("--headless", action="store_true", help="不啟動系統匣，改於前景等待訊號關閉")
    parser.add_argument("--skip-sync", action="store_true", help="即使指定 --app-dir 亦略過啟動前運行期同步")
    parser.add_argument("--force-sync", action="store_true", help="強制重新執行啟動前運行期依賴同步")
    parser.add_argument(
        "--cuda-index-url",
        default=DEFAULT_CUDA_INDEX_URL,
        help=f"PyTorch CUDA wheel 索引網址（預設：{DEFAULT_CUDA_INDEX_URL}）",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """桌面啟動器命令列進入點。"""
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)

    paths = (
        _paths_from_runtime_dir(args.runtime_dir)
        if args.runtime_dir is not None
        else resolve_runtime_paths()
    )

    # 先檢查既有單一實例鎖：若後端仍健康存活，直接附掛開啟瀏覽器，
    # 不執行 runtime.sync()，也不建立啟動器日誌控制代碼，避免重複雙擊衝突。
    existing_lock = read_lock_file(paths.lock_path)
    if (
        existing_lock is not None
        and default_is_pid_alive(existing_lock.pid)
        and default_health_check(existing_lock.port, host=DEFAULT_HOST)
    ):
        url = _format_base_url(DEFAULT_HOST, existing_lock.port)
        if not args.no_browser:
            default_open_browser(url)
        print(f"已偵測到執行中的工作台：{url}", file=sys.stderr, flush=True)
        return 0

    if args.app_dir is not None and not args.skip_sync:
        manager = RuntimeManager(paths, bin_dir=args.bin_dir, stream_output=True)
        try:
            sync_result = manager.sync(
                args.app_dir,
                app_version=args.app_version or "0.1.0",
                uv_path=args.uv_path,
                python_path=args.base_python_path,
                force_sync=bool(args.force_sync),
                bin_dir=args.bin_dir,
            )
            print(sync_result.message, file=sys.stderr, flush=True)
        except RuntimeManagerError as exc:
            print(f"啟動前運行期同步失敗：{exc}", file=sys.stderr, flush=True)
            return 1

    launcher = DesktopLauncher(
        paths,
        host=DEFAULT_HOST,
        port_start=args.port_start,
        port_end=args.port_end,
        static_dir=args.static_dir,
        bin_dir=args.bin_dir,
        app_dir=args.app_dir,
        app_version=args.app_version,
        python_executable=args.python_path,
        uv_path=args.uv_path,
        cuda_index_url=args.cuda_index_url,
        open_browser_on_start=not args.no_browser,
    )

    try:
        result = launcher.start()
    except LauncherError as exc:
        print(f"桌面啟動器啟動失敗：{exc}", file=sys.stderr, flush=True)
        return 1

    if result.mode == "attached":
        print(f"已偵測到執行中的工作台：{result.url}", file=sys.stderr, flush=True)
        return 0

    return run_tray_or_wait(launcher, headless=bool(args.headless))


if __name__ == "__main__":
    raise SystemExit(main())
