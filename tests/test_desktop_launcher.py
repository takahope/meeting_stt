"""桌面啟動器控制器、單一實例鎖、系統匣安全退出與契約整合測試。"""

from __future__ import annotations

import json
import os
import socket
import stat
import subprocess
import sys
import textwrap
from pathlib import Path
from typing import Any, IO, Sequence

import pytest

from pipeline.desktop.launcher import (
    DEFAULT_PORT_END,
    DEFAULT_PORT_START,
    TRAY_MENU_LABELS,
    DesktopLauncher,
    LauncherError,
    LockInfo,
    QuitResult,
    StartResult,
    find_available_port,
    parse_queue_busy_status,
    read_lock_file,
    remove_lock_file_if_owned,
    run_tray_or_wait,
    write_lock_file,
)
from pipeline.desktop.runtime import GpuInstallResult, RuntimePaths, _paths_from_runtime_dir


class FakeProc:
    """模擬受啟動器管理的子程序。"""

    def __init__(
        self,
        pid: int = 4242,
        *,
        exit_code_immediately: int | None = None,
        timeout_on_wait: bool = False,
    ) -> None:
        self.pid = pid
        self._exit_code = exit_code_immediately
        self._timeout_on_wait = timeout_on_wait
        self.terminated = False
        self.killed = False
        self.wait_calls: list[float | None] = []

    def poll(self) -> int | None:
        return self._exit_code

    def terminate(self) -> None:
        self.terminated = True
        if not self._timeout_on_wait:
            self._exit_code = 0

    def kill(self) -> None:
        self.killed = True
        self._exit_code = -9

    def wait(self, timeout: float | None = None) -> int:
        self.wait_calls.append(timeout)
        if self._timeout_on_wait and not self.killed:
            raise subprocess.TimeoutExpired(cmd="fake-server", timeout=timeout or 0)
        if self._exit_code is None:
            self._exit_code = 0
        return self._exit_code


def _make_paths(tmp_path: Path) -> RuntimePaths:
    return _paths_from_runtime_dir(tmp_path / "runtime")


# ---------------------------------------------------------------------------
# 單一實例鎖檔案操作測試
# ---------------------------------------------------------------------------


def test_lock_file_roundtrip_and_atomic_replace(tmp_path: Path) -> None:
    lock_path = tmp_path / "runtime" / "launcher.lock"
    info = LockInfo(pid=12345, port=8766, started_at="2026-12-22T18:00:00+00:00")
    write_lock_file(lock_path, info)

    assert lock_path.is_file()
    assert not lock_path.with_suffix(".lock.tmp").exists()
    assert read_lock_file(lock_path) == info


@pytest.mark.parametrize(
    "raw_content",
    [
        "{not-json",
        "[]",
        json.dumps({"pid": True, "port": 8765, "started_at": "2026-01-01T00:00:00Z"}),
        json.dumps({"pid": 0, "port": 8765, "started_at": "2026-01-01T00:00:00Z"}),
        json.dumps({"pid": 100, "port": 70000, "started_at": "2026-01-01T00:00:00Z"}),
        json.dumps({"pid": 100, "port": 8765, "started_at": ""}),
    ],
)
def test_read_lock_file_rejects_invalid_payloads(tmp_path: Path, raw_content: str) -> None:
    lock_path = tmp_path / "launcher.lock"
    lock_path.write_text(raw_content, encoding="utf-8")
    assert read_lock_file(lock_path) is None


def test_remove_lock_file_if_owned_preserves_other_instance(tmp_path: Path) -> None:
    lock_path = tmp_path / "launcher.lock"
    write_lock_file(lock_path, LockInfo(pid=999, port=8767, started_at="2026-12-22T18:00:00Z"))

    assert remove_lock_file_if_owned(lock_path, pid=111, port=8765) is False
    assert lock_path.is_file()

    assert remove_lock_file_if_owned(lock_path, pid=999, port=8767) is True
    assert not lock_path.exists()


# ---------------------------------------------------------------------------
# 本機綁定與自動選埠測試
# ---------------------------------------------------------------------------


def test_launcher_rejects_non_loopback_host(tmp_path: Path) -> None:
    with pytest.raises(LauncherError, match="本機迴路"):
        DesktopLauncher(_make_paths(tmp_path), host="0.0.0.0")


def test_find_available_port_skips_occupied_socket() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as blocker:
        blocker.bind(("127.0.0.1", 0))
        blocker.listen(1)
        busy_port = blocker.getsockname()[1]

        chosen = find_available_port(busy_port, busy_port + 5, host="127.0.0.1")
        assert busy_port < chosen <= busy_port + 5

        with pytest.raises(LauncherError, match="皆已被佔用"):
            find_available_port(busy_port, busy_port, host="127.0.0.1")


def test_start_skips_occupied_8765_and_injects_bundled_bin_env(tmp_path: Path) -> None:
    paths = _make_paths(tmp_path)
    bin_dir = tmp_path / "bundle" / "bin"
    bin_dir.mkdir(parents=True)
    static_dir = tmp_path / "web" / "dist"
    static_dir.mkdir(parents=True)

    spawned: list[tuple[list[str], dict[str, str]]] = []
    opened_urls: list[str] = []
    health_calls: list[int] = []

    def fake_port_finder(start: int, end: int) -> int:
        assert (start, end) == (DEFAULT_PORT_START, DEFAULT_PORT_END)
        return 8766  # 模擬 8765 被佔用後順延

    def fake_factory(cmd: Sequence[str], env: dict[str, str], log_stream: IO[str] | None) -> FakeProc:
        spawned.append((list(cmd), dict(env)))
        if log_stream is not None:
            log_stream.write("fake server started\n")
            log_stream.flush()
        return FakeProc(pid=5678)

    def fake_health(port: int) -> bool:
        health_calls.append(port)
        return len(health_calls) >= 2

    launcher = DesktopLauncher(
        paths,
        static_dir=static_dir,
        bin_dir=bin_dir,
        python_executable=tmp_path / "runtime_py",
        base_env={"PATH": "/usr/bin:/bin"},
        process_factory=fake_factory,
        health_check=fake_health,
        open_browser=lambda url: (opened_urls.append(url) or True),
        port_finder=fake_port_finder,
        sleep_fn=lambda _s: None,
    )

    result = launcher.start()
    assert result == StartResult(
        mode="started",
        port=8766,
        url="http://127.0.0.1:8766/",
        pid=5678,
        recovered_stale_lock=False,
    )
    assert opened_urls == ["http://127.0.0.1:8766/"]
    assert health_calls == [8766, 8766]

    assert len(spawned) == 1
    cmd, env = spawned[0]
    assert cmd == [
        str(tmp_path / "runtime_py"),
        "-m",
        "pipeline.cli",
        "serve",
        "--host",
        "127.0.0.1",
        "--port",
        "8766",
        "--static-dir",
        str(static_dir),
    ]
    assert env["PYTHONUTF8"] == "1"
    assert env["PATH"].split(os.pathsep)[0] == str(bin_dir)

    lock = read_lock_file(paths.lock_path)
    assert lock is not None
    assert lock.pid == 5678
    assert lock.port == 8766
    assert launcher.server_log_path.is_file()
    assert launcher.launcher_log_path.is_file()

    assert launcher.stop().closed is True
    assert not paths.lock_path.exists()


def test_start_does_not_prepend_missing_bin_dir(tmp_path: Path) -> None:
    paths = _make_paths(tmp_path)
    missing_bin = tmp_path / "does-not-exist"
    captured_env: dict[str, str] = {}

    def fake_factory(cmd: Sequence[str], env: dict[str, str], _log: IO[str] | None) -> FakeProc:
        captured_env.update(env)
        return FakeProc(pid=1010)

    launcher = DesktopLauncher(
        paths,
        bin_dir=missing_bin,
        base_env={"PATH": "/usr/bin:/bin"},
        process_factory=fake_factory,
        health_check=lambda _p: True,
        open_browser=lambda _u: True,
        port_finder=lambda _s, _e: 8765,
        sleep_fn=lambda _s: None,
    )
    launcher.start()
    assert captured_env["PYTHONUTF8"] == "1"
    assert captured_env["PATH"] == "/usr/bin:/bin"
    launcher.stop()


# ---------------------------------------------------------------------------
# 單一實例附掛與過期鎖檔回收測試
# ---------------------------------------------------------------------------


def test_duplicate_start_attaches_to_live_healthy_instance(tmp_path: Path) -> None:
    paths = _make_paths(tmp_path)
    write_lock_file(paths.lock_path, LockInfo(pid=7777, port=8770, started_at="2026-12-22T18:00:00Z"))

    opened: list[str] = []
    spawn_called = False

    def fake_factory(*_args: Any) -> FakeProc:
        nonlocal spawn_called
        spawn_called = True
        return FakeProc(pid=8888)

    launcher = DesktopLauncher(
        paths,
        process_factory=fake_factory,
        is_pid_alive=lambda pid: pid == 7777,
        health_check=lambda port: port == 8770,
        open_browser=lambda url: (opened.append(url) or True),
    )

    result = launcher.start()
    assert result == StartResult(
        mode="attached",
        port=8770,
        url="http://127.0.0.1:8770/",
        pid=7777,
        recovered_stale_lock=False,
    )
    assert spawn_called is False
    assert opened == ["http://127.0.0.1:8770/"]
    assert paths.lock_path.is_file()


@pytest.mark.parametrize(
    "setup_mode,alive,healthy",
    [
        ("dead_pid", False, True),
        ("unhealthy", True, False),
        ("corrupted", True, True),
    ],
)
def test_start_recovers_stale_or_corrupted_lock(
    tmp_path: Path,
    setup_mode: str,
    alive: bool,
    healthy: bool,
) -> None:
    paths = _make_paths(tmp_path)
    paths.runtime_dir.mkdir(parents=True, exist_ok=True)
    if setup_mode == "corrupted":
        paths.lock_path.write_text("{corrupt", encoding="utf-8")
    else:
        write_lock_file(paths.lock_path, LockInfo(pid=1111, port=8769, started_at="2026-12-22T18:00:00Z"))

    proc = FakeProc(pid=2222)
    launcher = DesktopLauncher(
        paths,
        process_factory=lambda *_a: proc,
        is_pid_alive=lambda pid: alive if pid == 1111 else True,
        health_check=lambda port: healthy if port == 8769 else True,
        open_browser=lambda _u: True,
        port_finder=lambda _s, _e: 8765,
        sleep_fn=lambda _s: None,
    )

    result = launcher.start()
    assert result.mode == "started"
    assert result.recovered_stale_lock is True
    assert result.pid == 2222
    assert result.port == 8765
    lock = read_lock_file(paths.lock_path)
    assert lock is not None and lock.pid == 2222 and lock.port == 8765
    launcher.stop()


# ---------------------------------------------------------------------------
# 啟動失敗、逾時與日誌輪替測試
# ---------------------------------------------------------------------------


def test_premature_backend_exit_cleans_lock_and_reports_log(tmp_path: Path) -> None:
    paths = _make_paths(tmp_path)

    def failing_factory(_cmd: Sequence[str], _env: dict[str, str], log_stream: IO[str] | None) -> FakeProc:
        if log_stream is not None:
            log_stream.write("boom: address already in use\n")
            log_stream.flush()
        return FakeProc(pid=3333, exit_code_immediately=1)

    launcher = DesktopLauncher(
        paths,
        process_factory=failing_factory,
        health_check=lambda _p: False,
        open_browser=lambda _u: True,
        port_finder=lambda _s, _e: 8765,
    )

    with pytest.raises(LauncherError, match="意外結束") as exc_info:
        launcher.start()

    assert str(launcher.server_log_path) in str(exc_info.value)
    assert "boom: address already in use" in str(exc_info.value)
    assert not paths.lock_path.exists()


def test_health_timeout_terminates_process_and_cleans_lock(tmp_path: Path) -> None:
    paths = _make_paths(tmp_path)
    now = [0.0]
    proc = FakeProc(pid=4444)

    def fake_clock() -> float:
        return now[0]

    def fake_sleep(dt: float) -> None:
        now[0] += dt

    launcher = DesktopLauncher(
        paths,
        ready_timeout=0.5,
        health_interval=0.2,
        process_factory=lambda *_a: proc,
        health_check=lambda _p: False,
        open_browser=lambda _u: True,
        port_finder=lambda _s, _e: 8765,
        clock_fn=fake_clock,
        sleep_fn=fake_sleep,
    )

    with pytest.raises(LauncherError, match="逾時"):
        launcher.start()

    assert proc.terminated is True
    assert not paths.lock_path.exists()


def test_server_log_rotates_when_exceeding_max_bytes(tmp_path: Path) -> None:
    paths = _make_paths(tmp_path)
    paths.logs_dir.mkdir(parents=True, exist_ok=True)
    server_log = paths.logs_dir / "server.log"
    server_log.write_text("X" * 200, encoding="utf-8")

    launcher = DesktopLauncher(
        paths,
        log_max_bytes=50,
        log_backup_count=2,
        process_factory=lambda *_a: FakeProc(pid=1234),
        health_check=lambda _p: True,
        open_browser=lambda _u: True,
        port_finder=lambda _s, _e: 8765,
    )
    launcher.start()
    backup_1 = paths.logs_dir / "server.log.1"
    assert backup_1.is_file()
    assert backup_1.read_text(encoding="utf-8") == "X" * 200
    launcher.stop()


# ---------------------------------------------------------------------------
# 系統匣安全退出測試
# ---------------------------------------------------------------------------


def test_parse_queue_busy_status_variants() -> None:
    assert parse_queue_busy_status(None).busy is False
    assert parse_queue_busy_status(None).reachable is False
    assert parse_queue_busy_status({"queue": {"running_job_id": None, "cancelling": 0}}).busy is False

    running = parse_queue_busy_status({"queue": {"running_job_id": "job-9", "cancelling": 0}})
    assert running.busy is True
    assert running.running_job_id == "job-9"
    assert "job-9" in running.reason

    cancelling_int = parse_queue_busy_status({"queue": {"running_job_id": None, "cancelling": 2}})
    assert cancelling_int.busy is True
    assert cancelling_int.cancelling == 2

    cancelling_bool = parse_queue_busy_status({"queue": {"running_job_id": None, "cancelling": True}})
    assert cancelling_bool.busy is True
    assert cancelling_bool.cancelling == 1


def test_safe_quit_idle_closes_silently_without_dialog(tmp_path: Path) -> None:
    paths = _make_paths(tmp_path)
    proc = FakeProc(pid=6001)
    confirm_calls: list[str] = []

    launcher = DesktopLauncher(
        paths,
        process_factory=lambda *_a: proc,
        health_check=lambda _p: True,
        status_check=lambda _p: {"queue": {"running_job_id": None, "cancelling": 0}},
        confirm_quit=lambda msg: (confirm_calls.append(msg) or False),
        open_browser=lambda _u: True,
        port_finder=lambda _s, _e: 8765,
    )
    launcher.start()
    result = launcher.request_quit()
    assert result == QuitResult(closed=True, forced_kill=False, reason="已安全關閉背景服務")
    assert confirm_calls == []
    assert proc.terminated is True
    assert not paths.lock_path.exists()


@pytest.mark.parametrize(
    "status_payload",
    [
        {"queue": {"running_job_id": "job-42", "cancelling": 0}},
        {"queue": {"running_job_id": None, "cancelling": 1}},
    ],
)
def test_safe_quit_busy_cancel_then_confirm(tmp_path: Path, status_payload: dict[str, Any]) -> None:
    paths = _make_paths(tmp_path)
    proc = FakeProc(pid=6002)
    confirm_answers = iter([False, True])
    confirm_messages: list[str] = []

    def fake_confirm(msg: str) -> bool:
        confirm_messages.append(msg)
        return next(confirm_answers)

    launcher = DesktopLauncher(
        paths,
        process_factory=lambda *_a: proc,
        health_check=lambda _p: True,
        status_check=lambda _p: status_payload,
        confirm_quit=fake_confirm,
        open_browser=lambda _u: True,
        port_finder=lambda _s, _e: 8765,
    )
    launcher.start()

    # 第一次取消：後端不可被終止、鎖檔須保留
    first = launcher.request_quit()
    assert first.closed is False
    assert first.cancelled_by_user is True
    assert proc.terminated is False
    assert paths.lock_path.is_file()

    # 第二次確認：優雅終止並清除鎖檔
    second = launcher.request_quit()
    assert second.closed is True
    assert second.cancelled_by_user is False
    assert proc.terminated is True
    assert not paths.lock_path.exists()
    assert len(confirm_messages) == 2


def test_safe_quit_force_kills_on_shutdown_timeout(tmp_path: Path) -> None:
    paths = _make_paths(tmp_path)
    proc = FakeProc(pid=6003, timeout_on_wait=True)

    launcher = DesktopLauncher(
        paths,
        shutdown_timeout=0.1,
        process_factory=lambda *_a: proc,
        health_check=lambda _p: True,
        status_check=lambda _p: None,  # 模擬狀態端點不可達時仍不卡死退出
        open_browser=lambda _u: True,
        port_finder=lambda _s, _e: 8765,
    )
    launcher.start()
    result = launcher.request_quit()
    assert result.closed is True
    assert result.forced_kill is True
    assert proc.terminated is True
    assert proc.killed is True
    assert not paths.lock_path.exists()


def test_open_logs_and_install_gpu_actions(tmp_path: Path) -> None:
    paths = _make_paths(tmp_path)
    opened_logs: list[Path] = []
    notifications: list[tuple[str, str]] = []

    class FakeRuntimeManager:
        def install_gpu(self, app_dir: Path | str, **_kwargs: Any) -> GpuInstallResult:
            return GpuInstallResult(
                ok=True,
                mode="mlx",
                message=f"已安裝 {app_dir}",
                commands=(),
            )

    launcher_no_app = DesktopLauncher(
        paths,
        process_factory=lambda *_a: FakeProc(pid=6100),
        health_check=lambda _p: True,
        open_browser=lambda _u: True,
        open_logs=lambda p: (opened_logs.append(p) or True),
        notify=lambda t, m: notifications.append((t, m)),
        port_finder=lambda _s, _e: 8765,
    )
    launcher_no_app.start()
    assert launcher_no_app.open_logs() is True
    assert opened_logs == [launcher_no_app.server_log_path]
    gpu_fail = launcher_no_app.install_gpu()
    assert gpu_fail.ok is False
    launcher_no_app.stop()

    launcher_with_app = DesktopLauncher(
        paths,
        app_dir=tmp_path / "app",
        notify=lambda t, m: notifications.append((t, m)),
        runtime_manager=FakeRuntimeManager(),  # type: ignore[arg-type]
    )
    gpu_ok = launcher_with_app.install_gpu()
    assert gpu_ok.ok is True
    assert gpu_ok.mode == "mlx"
    assert any("已安裝" in msg for _, msg in notifications)


# ---------------------------------------------------------------------------
# 系統匣選單與無頭退化測試
# ---------------------------------------------------------------------------


def test_tray_menu_labels_and_quit_flow(tmp_path: Path) -> None:
    paths = _make_paths(tmp_path)
    proc = FakeProc(pid=6200)
    opened_urls: list[str] = []
    opened_logs: list[Path] = []
    confirm_answers = iter([False, True])
    confirm_calls: list[str] = []

    def _confirm(msg: str) -> bool:
        confirm_calls.append(msg)
        return next(confirm_answers)

    launcher = DesktopLauncher(
        paths,
        process_factory=lambda *_a: proc,
        health_check=lambda _p: True,
        status_check=lambda _p: {"queue": {"running_job_id": "job-tray", "cancelling": 0}},
        confirm_quit=_confirm,
        open_browser=lambda u: (opened_urls.append(u) or True),
        open_logs=lambda p: (opened_logs.append(p) or True),
        port_finder=lambda _s, _e: 8765,
    )
    launcher.start()

    class FakeMenuItem:
        def __init__(self, text: str, action: Any, default: bool = False) -> None:
            self.text = text
            self.action = action
            self.default = default

    class FakeMenu:
        SEPARATOR = object()

        def __init__(self, *items: Any) -> None:
            self.items = items

    class FakeIcon:
        def __init__(self, name: str, image: Any, title: str, menu: FakeMenu) -> None:
            self.name = name
            self.image = image
            self.title = title
            self.menu = menu
            self.stopped = False

        def notify(self, _msg: str, _title: str) -> None:
            return None

        def stop(self) -> None:
            self.stopped = True

        def run(self) -> None:
            items = [i for i in self.menu.items if isinstance(i, FakeMenuItem)]
            labels = [i.text for i in items]
            assert labels == [
                TRAY_MENU_LABELS["open"],
                TRAY_MENU_LABELS["logs"],
                TRAY_MENU_LABELS["gpu"],
                TRAY_MENU_LABELS["quit"],
            ]
            assert labels == [
                "開啟工作台",
                "查看日誌",
                "安裝／修復本機 GPU 套件",
                "結束",
            ]
            items[0].action(self, items[0])  # 開啟工作台
            items[1].action(self, items[1])  # 查看日誌
            items[3].action(self, items[3])  # 第一次結束（取消；非同步背景執行緒）
            # 等待背景退出執行緒完成第一次處理
            deadline = __import__("time").monotonic() + 2.0
            while len(confirm_calls) < 1 and __import__("time").monotonic() < deadline:
                __import__("time").sleep(0.01)
            __import__("time").sleep(0.05)
            assert self.stopped is False
            assert proc.terminated is False
            items[3].action(self, items[3])  # 第二次結束（確認）
            deadline = __import__("time").monotonic() + 2.0
            while not self.stopped and __import__("time").monotonic() < deadline:
                __import__("time").sleep(0.01)
            assert self.stopped is True

    class FakePystray:
        Menu = FakeMenu
        MenuItem = FakeMenuItem
        Icon = FakeIcon

    rc = run_tray_or_wait(launcher, tray_module_loader=lambda: (FakePystray, object()))
    assert rc == 0
    assert opened_urls == ["http://127.0.0.1:8765/", "http://127.0.0.1:8765/"]
    assert opened_logs == [launcher.server_log_path]
    assert proc.terminated is True
    assert not paths.lock_path.exists()


def test_tray_falls_back_gracefully_when_pystray_missing(tmp_path: Path) -> None:
    paths = _make_paths(tmp_path)
    proc = FakeProc(pid=6300)
    launcher = DesktopLauncher(
        paths,
        process_factory=lambda *_a: proc,
        health_check=lambda _p: True,
        open_browser=lambda _u: True,
        port_finder=lambda _s, _e: 8765,
    )
    launcher.start()
    # 啟動就緒後模擬後端結束，讓前景等待迴圈立刻收尾退出
    proc._exit_code = 0

    def _boom() -> tuple[Any, Any]:
        raise ImportError("No module named 'pystray'")

    rc = run_tray_or_wait(launcher, tray_module_loader=_boom)
    assert rc == 0
    assert not paths.lock_path.exists()


# ---------------------------------------------------------------------------
# 真實子程序整合測試（單一實例 /health + 隨附 bin/ 優先 PATH）
# ---------------------------------------------------------------------------


def test_real_subprocess_single_instance_and_bundled_ffmpeg_path(tmp_path: Path) -> None:
    paths = _make_paths(tmp_path)
    bin_dir = tmp_path / "bundle" / "bin"
    bin_dir.mkdir(parents=True)
    fake_ffmpeg_name = "ffmpeg.exe" if sys.platform == "win32" else "ffmpeg"
    fake_ffmpeg = bin_dir / fake_ffmpeg_name
    fake_ffmpeg.write_text("#!/bin/sh\necho fake-ffmpeg\n", encoding="utf-8")
    if sys.platform != "win32":
        fake_ffmpeg.chmod(fake_ffmpeg.stat().st_mode | stat.S_IXUSR)

    server_script = tmp_path / "dummy_server.py"
    server_script.write_text(
        textwrap.dedent(
            """
            import json
            import shutil
            import sys
            from http.server import BaseHTTPRequestHandler, HTTPServer

            port = int(sys.argv[1])
            resolved_ffmpeg = shutil.which("ffmpeg")

            class Handler(BaseHTTPRequestHandler):
                def log_message(self, format, *args):
                    pass

                def do_GET(self):
                    if self.path == "/health":
                        body = json.dumps({"status": "ok", "ffmpeg": resolved_ffmpeg}).encode("utf-8")
                        self.send_response(200)
                        self.send_header("Content-Type", "application/json")
                        self.end_headers()
                        self.wfile.write(body)
                        return
                    if self.path == "/api/v1/system/status":
                        body = json.dumps({
                            "queue": {"queued": 0, "running_job_id": None, "cancelling": 0}
                        }).encode("utf-8")
                        self.send_response(200)
                        self.send_header("Content-Type", "application/json")
                        self.end_headers()
                        self.wfile.write(body)
                        return
                    self.send_response(404)
                    self.end_headers()

            print(f"FFMPEG_RESOLVED={resolved_ffmpeg}", flush=True)
            HTTPServer(("127.0.0.1", port), Handler).serve_forever()
            """
        ),
        encoding="utf-8",
    )

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        free_port = s.getsockname()[1]

    def spawn_dummy(_cmd: Sequence[str], env: dict[str, str], log_stream: IO[str] | None) -> subprocess.Popen[str]:
        return subprocess.Popen(
            [sys.executable, str(server_script), str(free_port)],
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=log_stream if log_stream is not None else subprocess.DEVNULL,
            stderr=subprocess.STDOUT,
        )

    opened_first: list[str] = []
    launcher1 = DesktopLauncher(
        paths,
        bin_dir=bin_dir,
        ready_timeout=10.0,
        health_interval=0.1,
        process_factory=spawn_dummy,
        open_browser=lambda url: (opened_first.append(url) or True),
        port_finder=lambda _s, _e: free_port,
    )

    try:
        res1 = launcher1.start()
        assert res1.mode == "started"
        assert res1.port == free_port
        assert opened_first == [f"http://127.0.0.1:{free_port}/"]

        # 驗證子程序中的 shutil.which 確實優先命中隨附 bin/ffmpeg
        log_text = launcher1.server_log_path.read_text(encoding="utf-8")
        assert f"FFMPEG_RESOLVED={fake_ffmpeg}" in log_text

        # 第二個啟動器應偵測到真實存活的 PID 與真實 HTTP /health，直接附掛而不重啟
        opened_second: list[str] = []
        spawn_second_called = False

        def fail_if_spawned(*_a: Any) -> subprocess.Popen[str]:
            nonlocal spawn_second_called
            spawn_second_called = True
            raise AssertionError("不應啟動第二個後端行程")

        launcher2 = DesktopLauncher(
            paths,
            process_factory=fail_if_spawned,
            open_browser=lambda url: (opened_second.append(url) or True),
        )
        res2 = launcher2.start()
        assert res2.mode == "attached"
        assert res2.port == free_port
        assert res2.pid == res1.pid
        assert spawn_second_called is False
        assert opened_second == [f"http://127.0.0.1:{free_port}/"]
    finally:
        quit_res = launcher1.request_quit()
        assert quit_res.closed is True

    assert not paths.lock_path.exists()
    assert launcher1.process is None


# ---------------------------------------------------------------------------
# review_api 靜態前端與狀態契約對齊測試
# ---------------------------------------------------------------------------


def test_review_api_health_status_and_static_spa_contract(tmp_path: Path) -> None:
    from fastapi.testclient import TestClient

    from pipeline.glossary.repo import open_job_repo
    from pipeline.review_api import create_app

    static_dir = tmp_path / "dist"
    assets_dir = static_dir / "assets"
    assets_dir.mkdir(parents=True)
    (static_dir / "index.html").write_text("<html><body>SPA_INDEX</body></html>", encoding="utf-8")
    (assets_dir / "app.js").write_text("console.log('ok');", encoding="utf-8")

    cfg = tmp_path / "config.toml"
    cfg.write_text("", encoding="utf-8")
    sec = tmp_path / "secrets.toml"
    db = f"sqlite:///{tmp_path / 'jobs.db'}"
    open_job_repo(db).close()

    app = create_app(
        jobs_db_url=db,
        config_path=cfg,
        secrets_path=sec,
        jobs_base_dir=tmp_path / "jobs",
        static_dir=static_dir,
        mac_env_check_fn=lambda *_args: (True, []),
    )
    client = TestClient(app)

    health = client.get("/health")
    assert health.status_code == 200

    status = client.get("/api/v1/system/status")
    assert status.status_code == 200
    body = status.json()
    assert "queue" in body
    assert "running_job_id" in body["queue"]
    assert "cancelling" in body["queue"]
    parsed_busy = parse_queue_busy_status(body)
    assert parsed_busy.busy is False
    assert parsed_busy.reachable is True

    root_page = client.get("/")
    assert root_page.status_code == 200
    assert "SPA_INDEX" in root_page.text

    asset_resp = client.get("/assets/app.js")
    assert asset_resp.status_code == 200
    assert "console.log('ok')" in asset_resp.text

    spa_fallback = client.get("/jobs/abc-123")
    assert spa_fallback.status_code == 200
    assert "SPA_INDEX" in spa_fallback.text

    api_404 = client.get("/api/v1/nonexistent-endpoint")
    assert api_404.status_code == 404


# ---------------------------------------------------------------------------
# CLI 入口 --help 測試
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "args",
    [
        ["-m", "pipeline.desktop", "--help"],
        ["-m", "pipeline.cli", "desktop", "--help"],
    ],
)
def test_desktop_cli_help_exits_zero_with_zh_tw_text(args: list[str]) -> None:
    completed = subprocess.run(
        [sys.executable, *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert completed.returncode == 0
    assert "桌面啟動器" in completed.stdout
    assert "--static-dir" in completed.stdout
    assert "--headless" in completed.stdout


def test_meeting_cli_help_lists_desktop_subcommand() -> None:
    completed = subprocess.run(
        [sys.executable, "-m", "pipeline.cli", "--help"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert completed.returncode == 0
    assert "desktop" in completed.stdout


def test_main_base_python_path_keeps_backend_on_venv_python(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from pipeline.desktop import launcher as launcher_mod
    from pipeline.desktop.runtime import RuntimeMeta, SyncResult, venv_python_path

    runtime_dir = tmp_path / "runtime"
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    base_py = tmp_path / "bundled" / "python3"
    base_py.parent.mkdir(parents=True)
    base_py.write_text("", encoding="utf-8")

    paths = _paths_from_runtime_dir(runtime_dir)
    venv_py = venv_python_path(paths.venv_dir)
    venv_py.parent.mkdir(parents=True)
    venv_py.write_text("", encoding="utf-8")

    sync_python_args: list[Path | str | None] = []
    captured_backend_cmd: list[str] = []
    captured_backend_env: dict[str, str] = {}

    class _FakeRuntimeManager:
        def __init__(self, *_args: Any, **_kwargs: Any) -> None:
            pass

        def sync(self, _app_dir: Any, **kwargs: Any) -> SyncResult:
            sync_python_args.append(kwargs.get("python_path"))
            meta = RuntimeMeta(
                app_version="0.2.0",
                python_major_minor="3.12",
                gpu_mode="cloud",
                updated_at="2026-01-01T00:00:00+00:00",
            )
            return SyncResult(
                ok=True,
                rebuilt=False,
                skipped=True,
                meta=meta,
                venv_python=venv_py,
                commands=(),
                message="ok",
            )

    monkeypatch.setattr(launcher_mod, "RuntimeManager", _FakeRuntimeManager)
    monkeypatch.setattr(launcher_mod, "run_tray_or_wait", lambda *_a, **_kw: 0)
    monkeypatch.setenv("PYTHONPATH", str(app_dir))

    def _fake_start(self: DesktopLauncher) -> StartResult:
        cmd = self._build_backend_command(8765)
        captured_backend_cmd.extend(cmd)
        captured_backend_env.update(self._build_backend_env())
        return StartResult(
            mode="started",
            port=8765,
            url="http://127.0.0.1:8765/",
            pid=9999,
        )

    monkeypatch.setattr(DesktopLauncher, "start", _fake_start)

    rc = launcher_mod.main(
        [
            "--app-dir",
            str(app_dir),
            "--runtime-dir",
            str(runtime_dir),
            "--app-version",
            "0.2.0",
            "--base-python-path",
            str(base_py),
            "--no-browser",
            "--headless",
        ]
    )
    assert rc == 0
    assert sync_python_args == [base_py]
    assert captured_backend_cmd[0] == str(venv_py)
    assert captured_backend_cmd[0] != str(base_py)
    assert "PYTHONPATH" not in captured_backend_env


def test_main_healthy_lock_attaches_without_calling_sync(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from pipeline.desktop import launcher as launcher_mod

    paths = _make_paths(tmp_path)
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    write_lock_file(paths.lock_path, LockInfo(pid=7777, port=8770, started_at="2026-12-22T18:00:00Z"))

    sync_called = False
    opened_urls: list[str] = []

    class _FailIfSynced:
        def __init__(self, *_args: Any, **_kwargs: Any) -> None:
            pass

        def sync(self, *_args: Any, **_kwargs: Any) -> Any:
            nonlocal sync_called
            sync_called = True
            raise AssertionError("已有健康執行中實例時不得執行 sync()")

    monkeypatch.setattr(launcher_mod, "RuntimeManager", _FailIfSynced)
    monkeypatch.setattr(launcher_mod, "default_is_pid_alive", lambda pid: pid == 7777)
    monkeypatch.setattr(launcher_mod, "default_health_check", lambda port, **_kw: port == 8770)
    monkeypatch.setattr(launcher_mod, "default_open_browser", lambda url: (opened_urls.append(url) or True))

    rc = launcher_mod.main(
        [
            "--app-dir",
            str(app_dir),
            "--runtime-dir",
            str(paths.runtime_dir),
            "--app-version",
            "0.2.0",
        ]
    )
    assert rc == 0
    assert sync_called is False
    assert opened_urls == ["http://127.0.0.1:8770/"]
    assert not paths.logs_dir.exists()


def test_failed_start_before_lock_write_does_not_unlink_other_lock(tmp_path: Path) -> None:
    paths = _make_paths(tmp_path)
    paths.runtime_dir.mkdir(parents=True, exist_ok=True)

    def _spawn_then_race(_cmd: Sequence[str], _env: dict[str, str], _log: IO[str] | None) -> FakeProc:
        # 模擬另一實例在啟動途中寫入新鎖檔
        write_lock_file(paths.lock_path, LockInfo(pid=9999, port=8799, started_at="2026-12-22T18:00:00Z"))
        return FakeProc(pid=1111, exit_code_immediately=1)

    launcher = DesktopLauncher(
        paths,
        process_factory=_spawn_then_race,
        health_check=lambda _p: False,
        open_browser=lambda _u: True,
        port_finder=lambda _s, _e: 8765,
    )
    with pytest.raises(LauncherError, match="意外結束"):
        launcher.start()

    # 不可誤刪其他實例的鎖檔
    surviving = read_lock_file(paths.lock_path)
    assert surviving is not None
    assert surviving.pid == 9999
    assert surviving.port == 8799
