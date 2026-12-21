"""Ticket 40 — LlamaServerManager 與 ResidentLlamaProvider 測試。

使用假時鐘與假程序工廠，不需要真實 llama-server 執行檔。
"""

from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock


# ── 假程序（FakeProc）────────────────────────────────────────────────────────


class FakeProc:
    """模擬 subprocess.Popen 的假程序，啟動後立即健康。"""

    def __init__(self):
        self.pid = 12345
        self._returncode: int | None = None

    def poll(self) -> int | None:
        return self._returncode

    def terminate(self) -> None:
        self._returncode = 0

    def kill(self) -> None:
        self._returncode = -9

    def wait(self, timeout: float | None = None) -> int:
        return self._returncode or 0


# ── 假 HTTP 健康端點 ────────────────────────────────────────────────────────


class _HealthHandler(BaseHTTPRequestHandler):
    """回應 /health 的假 HTTP handler。"""

    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b'{"status": "ok"}')

    def log_message(self, *args):
        pass  # 靜音


def _start_fake_health_server() -> tuple[HTTPServer, int]:
    """啟動假健康伺服器，回傳 (server, port)。"""
    server = HTTPServer(("127.0.0.1", 0), _HealthHandler)
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    return server, port


# ── _ServerInstance 測試 ─────────────────────────────────────────────────────


def _make_instance_with_health_server():
    """建立 _ServerInstance，popen_factory 啟動假健康伺服器。"""
    from pipeline.llm.llama_server_manager import _ServerInstance

    health_server, port = _start_fake_health_server()

    # popen_factory 忽略 cmd 中的 --port，改用假伺服器的 port
    # 透過猴子補丁：在 _do_start 中 _find_free_port 被呼叫後使用假伺服器的 port
    # 更簡單的作法：讓 popen_factory 傳回 FakeProc，並覆寫 _do_start 的 port
    # 我們直接注入可存取假伺服器的 popen_factory
    captured: dict[str, Any] = {}

    def _popen_factory(cmd, **kw):
        # 從 cmd 取 --port 值
        try:
            idx = cmd.index("--port")
            captured["port_in_cmd"] = int(cmd[idx + 1])
        except (ValueError, IndexError):
            captured["port_in_cmd"] = None
        return FakeProc()

    inst = _ServerInstance(
        model_path="/fake/model.gguf",
        idle_timeout_sec=600,
        clock=time.monotonic,
        popen_factory=_popen_factory,
        llama_server_cmd="llama-server",
        extra_args=[],
    )
    return inst, health_server, port, captured


def test_server_instance_starts_and_becomes_ready():
    """_ServerInstance.ensure_ready() 在假健康伺服器存在時設定 ready 狀態。"""
    from pipeline.llm.llama_server_manager import _ServerInstance, _find_free_port

    health_server, health_port = _start_fake_health_server()
    try:
        # 讓 popen_factory 傳回 FakeProc；健康檢查指向假伺服器
        def _popen_factory(cmd, **kw):
            return FakeProc()

        # 覆寫 _find_free_port 讓它回傳假伺服器的 port
        import pipeline.llm.llama_server_manager as _mgr_mod
        orig = _mgr_mod._find_free_port
        _mgr_mod._find_free_port = lambda: health_port

        inst = _ServerInstance(
            model_path="/fake/model.gguf",
            idle_timeout_sec=600,
            clock=time.monotonic,
            popen_factory=_popen_factory,
            llama_server_cmd="llama-server",
            extra_args=[],
        )
        inst.ensure_ready()
        assert inst._state == "ready"
        assert inst._port == health_port
    finally:
        _mgr_mod._find_free_port = orig
        health_server.shutdown()


def test_server_instance_busy_context_manager():
    """busy() context manager 在進入時設 busy，退出後設 idle 並啟動倒數。"""
    from pipeline.llm.llama_server_manager import _ServerInstance

    health_server, health_port = _start_fake_health_server()
    try:
        import pipeline.llm.llama_server_manager as _mgr_mod
        orig = _mgr_mod._find_free_port
        _mgr_mod._find_free_port = lambda: health_port

        inst = _ServerInstance(
            model_path="/fake/model.gguf",
            idle_timeout_sec=600,
            clock=time.monotonic,
            popen_factory=lambda *a, **kw: FakeProc(),
            llama_server_cmd="llama-server",
            extra_args=[],
        )
        inst.ensure_ready()
        with inst.busy():
            assert inst._state == "busy"
        # 退出後狀態應為 idle（timer 已啟動但尚未觸發）
        assert inst._state == "idle"
    finally:
        _mgr_mod._find_free_port = orig
        health_server.shutdown()


def test_server_instance_stops_on_idle_timeout():
    """閒置逾時後程序狀態變為 stopped。"""
    from pipeline.llm.llama_server_manager import _ServerInstance

    health_server, health_port = _start_fake_health_server()
    try:
        import pipeline.llm.llama_server_manager as _mgr_mod
        orig = _mgr_mod._find_free_port
        _mgr_mod._find_free_port = lambda: health_port

        inst = _ServerInstance(
            model_path="/fake/model.gguf",
            idle_timeout_sec=0.1,  # 100ms 閒置逾時
            clock=time.monotonic,
            popen_factory=lambda *a, **kw: FakeProc(),
            llama_server_cmd="llama-server",
            extra_args=[],
        )
        inst.ensure_ready()
        with inst.busy():
            pass
        # 等待閒置逾時
        time.sleep(0.3)
        assert inst._state == "stopped"
    finally:
        _mgr_mod._find_free_port = orig
        health_server.shutdown()


def test_server_instance_start_failure():
    """popen_factory 拋出例外時 ensure_ready 拋出 ProviderError。"""
    from pipeline.llm.base import ProviderError
    from pipeline.llm.llama_server_manager import _ServerInstance

    def _failing_factory(*a, **kw):
        raise OSError("找不到執行檔")

    inst = _ServerInstance(
        model_path="/nonexistent/model.gguf",
        idle_timeout_sec=600,
        clock=time.monotonic,
        popen_factory=_failing_factory,
        llama_server_cmd="llama-server",
        extra_args=[],
    )
    with pytest.raises(ProviderError, match="llama-server 無法啟動"):
        inst.ensure_ready()
    assert inst._state == "stopped"


# ── LlamaServerManager 測試 ──────────────────────────────────────────────────


def _make_manager_with_health(health_port: int):
    """建立使用假健康伺服器的 LlamaServerManager。"""
    import pipeline.llm.llama_server_manager as _mgr_mod
    orig = _mgr_mod._find_free_port
    _mgr_mod._find_free_port = lambda: health_port
    from pipeline.llm.llama_server_manager import LlamaServerManager
    mgr = LlamaServerManager(
        popen_factory=lambda *a, **kw: FakeProc(),
    )
    return mgr, orig, _mgr_mod


def test_manager_status_stopped_for_unknown_model():
    """查詢未知 model_path 時回傳 stopped 狀態。"""
    from pipeline.llm.llama_server_manager import LlamaServerManager
    mgr = LlamaServerManager()
    status = mgr.status("/nonexistent/model.gguf")
    assert status.state == "stopped"
    assert status.port is None


def test_manager_get_or_create_instance_reuses():
    """同一 model_path 多次 _get_or_create_instance 回傳同一個 _ServerInstance。"""
    from pipeline.llm.llama_server_manager import LlamaServerManager
    mgr = LlamaServerManager()
    inst1 = mgr._get_or_create_instance("/fake/model.gguf")
    inst2 = mgr._get_or_create_instance("/fake/model.gguf")
    assert inst1 is inst2


def test_manager_shutdown_all():
    """shutdown_all 停止所有程序（不拋出例外）。"""
    health_server, health_port = _start_fake_health_server()
    try:
        import pipeline.llm.llama_server_manager as _mgr_mod
        orig = _mgr_mod._find_free_port
        _mgr_mod._find_free_port = lambda: health_port
        from pipeline.llm.llama_server_manager import LlamaServerManager
        mgr = LlamaServerManager(popen_factory=lambda *a, **kw: FakeProc())
        inst = mgr._get_or_create_instance("/fake/model.gguf")
        inst.ensure_ready()
        assert inst._state == "ready"
        mgr.shutdown_all()
        assert inst._state == "stopped"
    finally:
        _mgr_mod._find_free_port = orig
        health_server.shutdown()


# ── ResidentLlamaProvider 測試 ───────────────────────────────────────────────


def test_resident_provider_attributes():
    """ResidentLlamaProvider 的 locality 固定為 'local'。"""
    from pipeline.llm.llama_server_manager import LlamaServerManager, ResidentLlamaProvider
    mgr = LlamaServerManager()
    provider = ResidentLlamaProvider(
        model_path="/fake/model.gguf",
        thinking=False,
        manager=mgr,
        idle_timeout_min=5,
    )
    assert provider.locality == "local"
    assert "/fake/model.gguf" in provider.name


# ── config.py llama-server ProviderProfile 解析 ─────────────────────────────


def test_provider_profile_llama_server_parsing(tmp_path: Path):
    """TOML 中 kind=llama-server 的 provider 被正確解析。"""
    from pipeline.config import load_config
    toml = """\
[providers.local_llm]
kind = "llama-server"
model_path = "/models/qwen3-8b.gguf"
correction_thinking = false
summary_thinking = true
idle_timeout_min = 15
extra_args = ["--ctx-size", "8192"]
"""
    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text(toml, encoding="utf-8")
    cfg = load_config(cfg_path)
    prof = cfg.providers["local_llm"]
    assert prof.kind == "llama-server"
    assert prof.model_path == "/models/qwen3-8b.gguf"
    assert prof.correction_thinking is False
    assert prof.summary_thinking is True
    assert prof.idle_timeout_min == 15
    assert prof.extra_args == ["--ctx-size", "8192"]
    assert prof.locality == "local"


def test_provider_profile_llama_server_requires_model_path(tmp_path: Path):
    """llama-server provider 缺少 model_path 時 load_config 拋出 ValueError。"""
    from pipeline.config import load_config
    toml = """\
[providers.bad]
kind = "llama-server"
"""
    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text(toml, encoding="utf-8")
    with pytest.raises(ValueError, match="model_path"):
        load_config(cfg_path)


# ── registry.parse_provider llama-server ────────────────────────────────────


def test_parse_provider_llama_server_cli_mode(tmp_path: Path):
    """CLI 模式（llama_manager=None）：profile:name → LocalProvider。"""
    from pipeline.config import ProviderProfile
    from pipeline.llm.registry import parse_provider

    profiles = {
        "mymodel": ProviderProfile(
            kind="llama-server",
            locality="local",
            model_path="/fake/model.gguf",
            correction_thinking=False,
            summary_thinking=True,
            idle_timeout_min=10,
            extra_args=[],
        )
    }
    provider = parse_provider("profile:mymodel", profiles=profiles, purpose="summary")
    # CLI 模式應回傳 LocalProvider
    from pipeline.llm.providers.local import LocalProvider
    assert isinstance(provider, LocalProvider)
    assert provider.locality == "local"


def test_parse_provider_llama_server_serve_mode(tmp_path: Path):
    """serve 模式（llama_manager 提供）：profile:name → ResidentLlamaProvider。"""
    from pipeline.config import ProviderProfile
    from pipeline.llm.llama_server_manager import LlamaServerManager, ResidentLlamaProvider
    from pipeline.llm.registry import parse_provider

    profiles = {
        "mymodel": ProviderProfile(
            kind="llama-server",
            locality="local",
            model_path="/fake/model.gguf",
            correction_thinking=False,
            summary_thinking=True,
            idle_timeout_min=10,
            extra_args=[],
        )
    }
    mgr = LlamaServerManager()
    provider = parse_provider("profile:mymodel", profiles=profiles, purpose="summary", llama_manager=mgr)
    assert isinstance(provider, ResidentLlamaProvider)
    assert provider.locality == "local"


# ── PUT /api/v1/settings/llm llama-server provider ──────────────────────────


def _make_settings_client(tmp_path: Path, config_toml: str = ""):
    """建立 settings 測試用 TestClient。"""
    from fastapi.testclient import TestClient
    from pipeline.glossary.repo import open_job_repo
    from pipeline.review_api import create_app

    j_url = f"sqlite:///{tmp_path / 'jobs.db'}"
    open_job_repo(j_url).close()
    cfg = tmp_path / "config.toml"
    cfg.write_text(config_toml, encoding="utf-8")
    sec = tmp_path / "secrets.toml"
    app = create_app(
        jobs_db_url=j_url,
        config_path=cfg,
        jobs_base_dir=tmp_path / "jobs",
        secrets_path=sec,
        job_executor=lambda f: f(),
    )
    return TestClient(app), cfg


def test_put_settings_llm_llama_server_provider(tmp_path: Path):
    """PUT /api/v1/settings/llm 可新增 kind=llama-server 的 provider。"""
    import tomllib
    client, cfg = _make_settings_client(tmp_path)
    payload = {
        "providers": [
            {
                "name": "local_llm",
                "kind": "llama-server",
                "model_path": "/models/qwen3-8b.gguf",
                "correction_thinking": False,
                "summary_thinking": True,
                "idle_timeout_min": 15,
                "extra_args": ["--ctx-size", "8192"],
            }
        ]
    }
    resp = client.put("/api/v1/settings/llm", json=payload)
    assert resp.status_code == 200

    # 確認 TOML 持久化
    parsed = tomllib.loads(cfg.read_text(encoding="utf-8"))
    prov = parsed["providers"]["local_llm"]
    assert prov["kind"] == "llama-server"
    assert prov["model_path"] == "/models/qwen3-8b.gguf"
    assert prov["idle_timeout_min"] == 15

    # 確認 GET 回傳
    get_resp = client.get("/api/v1/settings/llm")
    providers = {p["name"]: p for p in get_resp.json()["providers"]}
    assert "local_llm" in providers
    assert providers["local_llm"]["kind"] == "llama-server"
    assert providers["local_llm"]["model_path"] == "/models/qwen3-8b.gguf"


def test_put_settings_llm_llama_server_missing_model_path(tmp_path: Path):
    """llama-server provider 缺少 model_path 時回傳 400。"""
    client, _ = _make_settings_client(tmp_path)
    payload = {
        "providers": [
            {"name": "bad", "kind": "llama-server"}
        ]
    }
    resp = client.put("/api/v1/settings/llm", json=payload)
    assert resp.status_code == 400
    assert "model_path" in resp.json()["detail"]


def test_put_settings_llm_unsupported_kind(tmp_path: Path):
    """不支援的 kind 回傳 400。"""
    client, _ = _make_settings_client(tmp_path)
    payload = {
        "providers": [
            {"name": "bad", "kind": "unknown-kind", "base_url": "http://localhost/v1"}
        ]
    }
    resp = client.put("/api/v1/settings/llm", json=payload)
    assert resp.status_code == 400


# ── POST /api/v1/settings/llm/test llama-server ─────────────────────────────


def test_test_connection_llama_server_no_manager(tmp_path: Path):
    """llama-server 設定檔 test 連線，無 llama_manager 時回傳 ok=False 且有說明訊息。"""
    toml = """\
[providers.local_llm]
kind = "llama-server"
model_path = "/models/qwen3-8b.gguf"
"""
    client, _ = _make_settings_client(tmp_path, config_toml=toml)
    resp = client.post("/api/v1/settings/llm/test", json={"name": "local_llm"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is False
    assert "meeting serve" in data["error"]


import pytest


# ── 審查修正：競態、載入中停止、逾時更新 ───────────────────────────────────


class _ChatHandler(_HealthHandler):
    """另外回應 /v1/chat/completions 的假 handler。"""

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        self.rfile.read(length)
        body = json.dumps({"choices": [{"message": {"content": "ok"}}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def _instance_on_port(monkeypatch, port: int, procs: list):
    import pipeline.llm.llama_server_manager as mgr_mod
    from pipeline.llm.llama_server_manager import _ServerInstance

    monkeypatch.setattr(mgr_mod, "_find_free_port", lambda: port)

    def _popen(cmd, **kw):
        p = FakeProc()
        procs.append(p)
        return p

    return _ServerInstance(
        model_path="/fake/model.gguf",
        idle_timeout_sec=600,
        clock=time.monotonic,
        popen_factory=_popen,
        llama_server_cmd="llama-server",
        extra_args=[],
    )


def test_call_survives_idle_timeout_between_ready_and_busy(monkeypatch):
    """ensure_ready 回傳後、進入 busy 前若閒置計時器觸發，call 仍須成功（重新啟動），不可打到已關閉的 port。"""
    server = HTTPServer(("127.0.0.1", 0), _ChatHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    procs: list = []
    try:
        inst = _instance_on_port(monkeypatch, server.server_address[1], procs)
        inst.call(True, "s", "u")  # 啟動並完成一次呼叫 → idle
        assert inst.status().state == "idle"

        original = inst.ensure_ready
        fired = {"n": 0}

        def _ensure_then_timeout():
            original()
            if fired["n"] == 0:
                fired["n"] += 1
                inst._on_idle_timeout()  # 模擬計時器剛好在空窗期觸發

        monkeypatch.setattr(inst, "ensure_ready", _ensure_then_timeout)
        assert inst.call(True, "s", "u") == "ok"
        assert len(procs) == 2  # 被關閉後重新啟動
        assert inst.status().state == "idle"
    finally:
        inst.stop()
        server.shutdown()


def test_stop_during_loading_terminates_process(monkeypatch):
    """載入中呼叫 stop() 必須終止程序，之後不得被標為 ready。"""
    import socket

    with socket.socket() as s:  # 取得一個沒有人監聽的 port，health 永遠失敗
        s.bind(("127.0.0.1", 0))
        dead_port = s.getsockname()[1]
    procs: list = []
    inst = _instance_on_port(monkeypatch, dead_port, procs)
    with inst._lock:
        inst._start_locked()
    deadline = time.monotonic() + 2
    while not procs and time.monotonic() < deadline:
        time.sleep(0.01)
    assert procs, "程序未啟動"
    inst.stop()
    # stop() 若落在「程序已建立、尚未登記」的空窗，由背景啟動執行緒依 generation 自行終止
    deadline = time.monotonic() + 2
    while procs[0].poll() is None and time.monotonic() < deadline:
        time.sleep(0.01)
    assert procs[0].poll() is not None, "載入中的程序未被終止"
    time.sleep(0.2)
    assert inst.status().state == "stopped"


def test_manager_applies_updated_idle_timeout_to_existing_instance():
    """工作台修改 idle_timeout_min 後，既有實例下次倒數即採用新值（不需重啟服務）。"""
    from pipeline.llm.llama_server_manager import LlamaServerManager

    mgr = LlamaServerManager(popen_factory=lambda *a, **k: FakeProc())
    inst = mgr._get_or_create_instance("/fake/model.gguf", idle_timeout_min=10)
    assert mgr._get_or_create_instance("/fake/model.gguf", idle_timeout_min=2) is inst
    assert inst._idle_timeout_sec == 120


# ── Ticket 55：共用參數組裝與常駐／registry 接線 ─────────────────────────────


@pytest.mark.parametrize(
    ("context_size", "extra_args", "expected"),
    [
        (128000, [], ["--ctx-size", "128000"]),
        (32768, ["--flash-attn"], ["--ctx-size", "32768", "--flash-attn"]),
        (0, ["--flash-attn"], ["--flash-attn"]),
        (128000, ["-c", "8192"], ["-c", "8192"]),
        (128000, ["--ctx-size", "8192"], ["--ctx-size", "8192"]),
        (128000, ["--ctx-size=8192"], ["--ctx-size=8192"]),
        (128000, ["-c=8192"], ["-c=8192"]),
    ],
)
def test_build_llama_server_args(context_size: int, extra_args: list[str], expected: list[str]):
    from pipeline.llm.llama_server_manager import build_llama_server_args

    assert build_llama_server_args(context_size, extra_args) == expected


def test_build_llama_request_body_defaults_and_max_tokens():
    from pipeline.llm.llama_server_manager import build_llama_request_body

    body_default = build_llama_request_body(False)
    assert body_default == {
        "temperature": 1.0,
        "top_p": 0.95,
        "top_k": 20,
        "min_p": 0.0,
        "chat_template_kwargs": {"enable_thinking": False},
    }

    body_custom = build_llama_request_body(
        True,
        temperature=0.7,
        top_p=0.9,
        top_k=40,
        min_p=0.05,
        max_tokens=4096,
    )
    assert body_custom == {
        "temperature": 0.7,
        "top_p": 0.9,
        "top_k": 40,
        "min_p": 0.05,
        "max_tokens": 4096,
    }


def test_resident_provider_starts_with_ctx_size_and_updates_sampling_without_restart(monkeypatch):
    """常駐模式啟動帶入 --ctx-size；修改取樣或 max_tokens 時不重啟程序即可在下次請求生效。"""
    import pipeline.llm.llama_server_manager as mgr_mod
    from pipeline.config import ProviderProfile
    from pipeline.llm.llama_server_manager import LlamaServerManager
    from pipeline.llm.registry import parse_provider

    captured_requests: list[dict] = []

    class _CaptureChatHandler(_HealthHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length", 0))
            raw = self.rfile.read(length)
            captured_requests.append(json.loads(raw.decode("utf-8")))
            body = json.dumps({"choices": [{"message": {"content": "ok"}}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = HTTPServer(("127.0.0.1", 0), _CaptureChatHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(mgr_mod, "_find_free_port", lambda: server.server_address[1])

    cmds: list[list[str]] = []
    procs: list[FakeProc] = []

    def _popen(cmd, **kw):
        cmds.append(list(cmd))
        p = FakeProc()
        procs.append(p)
        return p

    mgr = LlamaServerManager(popen_factory=_popen)
    try:
        prof1 = ProviderProfile(
            kind="llama-server",
            locality="local",
            model_path="/fake/qwen4.gguf",
            correction_thinking=False,
            summary_thinking=True,
            context_size=65536,
            extra_args=["--flash-attn"],
            temperature=1.0,
            top_p=0.95,
            top_k=20,
            min_p=0.0,
            max_tokens=None,
        )
        p1 = parse_provider("profile:qwen4", profiles={"qwen4": prof1}, purpose="correction", llama_manager=mgr)
        assert p1.complete("sys", "u1") == "ok"
        assert len(procs) == 1
        assert "--ctx-size" in cmds[0]
        assert cmds[0][cmds[0].index("--ctx-size") + 1] == "65536"
        assert cmds[0].index("--ctx-size") < cmds[0].index("--flash-attn")
        assert captured_requests[0]["temperature"] == 1.0
        assert captured_requests[0]["top_p"] == 0.95
        assert captured_requests[0]["top_k"] == 20
        assert captured_requests[0]["min_p"] == 0.0
        assert "max_tokens" not in captured_requests[0]
        assert captured_requests[0]["chat_template_kwargs"] == {"enable_thinking": False}

        # 更新取樣參數與 max_tokens，不應重啟程序，下筆請求立即生效
        prof2 = ProviderProfile(
            kind="llama-server",
            locality="local",
            model_path="/fake/qwen4.gguf",
            correction_thinking=False,
            summary_thinking=True,
            context_size=65536,
            extra_args=["--flash-attn"],
            temperature=0.6,
            top_p=0.85,
            top_k=10,
            min_p=0.05,
            max_tokens=2048,
        )
        p2 = parse_provider("profile:qwen4", profiles={"qwen4": prof2}, purpose="summary", llama_manager=mgr)
        assert p2.complete("sys", "u2") == "ok"
        assert len(procs) == 1
        assert captured_requests[1]["temperature"] == 0.6
        assert captured_requests[1]["top_p"] == 0.85
        assert captured_requests[1]["top_k"] == 10
        assert captured_requests[1]["min_p"] == 0.05
        assert captured_requests[1]["max_tokens"] == 2048
        assert "chat_template_kwargs" not in captured_requests[1]
    finally:
        mgr.shutdown_all()
        server.shutdown()


def test_ensure_ready_cancel_stops_waiting_without_stopping_shared_server(monkeypatch):
    """ensure_ready 等待就緒期間被取消，只停止當前等待並拋 CancelledError，絕不關閉共用程序。"""
    import pipeline.llm.llama_server_manager as mgr_mod
    from pipeline.cancellation import CancelledError, CancelToken
    from pipeline.llm.llama_server_manager import _ServerInstance

    health_ready = threading.Event()
    health_requested = threading.Event()

    class _GatedHealthHandler(BaseHTTPRequestHandler):
        def do_GET(self):
            health_requested.set()
            health_ready.wait(timeout=5.0)
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"status": "ok"}')

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), _GatedHealthHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(mgr_mod, "_find_free_port", lambda: server.server_address[1])

    procs: list[FakeProc] = []

    def _popen(cmd, **kw):
        p = FakeProc()
        procs.append(p)
        return p

    inst = _ServerInstance(
        model_path="/fake/model.gguf",
        idle_timeout_sec=600,
        clock=time.monotonic,
        popen_factory=_popen,
        llama_server_cmd="llama-server",
        extra_args=[],
    )
    token = CancelToken()
    try:
        def _cancel_when_loading():
            health_requested.wait(timeout=2.0)
            time.sleep(0.05)
            token.cancel()

        threading.Thread(target=_cancel_when_loading, daemon=True).start()
        t0 = time.monotonic()
        with pytest.raises(CancelledError):
            inst.ensure_ready(cancel_token=token)
        assert time.monotonic() - t0 < 1.0

        # 共用程序仍在啟動中，絕不能被停止
        assert len(procs) == 1
        assert procs[0].poll() is None

        # 放行健康檢查後，另一位呼叫者可直接復用同一個常駐程序
        health_ready.set()
        inst.ensure_ready()
        assert inst.status().state == "ready"
        assert len(procs) == 1
        assert procs[0].poll() is None
    finally:
        health_ready.set()
        inst.stop()
        server.shutdown()


def test_resident_provider_cancel_aborts_single_request_without_stopping_shared_server(monkeypatch):
    """ResidentLlamaProvider 單次請求被取消時於 2 秒內中止 HTTP socket，且不關閉共用常駐程序。"""
    import http.server
    import pipeline.llm.llama_server_manager as mgr_mod
    from pipeline.cancellation import CancelledError, CancelToken
    from pipeline.llm.llama_server_manager import LlamaServerManager, ResidentLlamaProvider

    first_entered = threading.Event()
    first_release = threading.Event()
    call_count = 0

    class _Handler(_HealthHandler):
        def do_POST(self):
            nonlocal call_count
            call_count += 1
            length = int(self.headers.get("Content-Length", 0))
            self.rfile.read(length)
            if call_count == 1:
                first_entered.set()
                first_release.wait(timeout=10.0)
                return
            body = json.dumps({"choices": [{"message": {"content": "ok-after-cancel"}}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(mgr_mod, "_find_free_port", lambda: server.server_address[1])

    procs: list[FakeProc] = []

    def _popen(cmd, **kw):
        p = FakeProc()
        procs.append(p)
        return p

    mgr = LlamaServerManager(popen_factory=_popen)
    provider = ResidentLlamaProvider(model_path="/fake/shared.gguf", thinking=False, manager=mgr)
    token = CancelToken()
    try:
        def _trigger_cancel():
            first_entered.wait(timeout=2.0)
            time.sleep(0.05)
            token.cancel()

        threading.Thread(target=_trigger_cancel, daemon=True).start()
        t0 = time.monotonic()
        with pytest.raises(CancelledError):
            provider.complete("sys", "u1", cancel_token=token)
        assert time.monotonic() - t0 < 1.5

        # 共用程序必須維持存活並恢復為 idle（inflight 歸零）
        assert len(procs) == 1
        assert procs[0].poll() is None
        assert mgr.status("/fake/shared.gguf").state == "idle"

        # 同一常駐程序可立即服務下一筆請求
        assert provider.complete("sys", "u2") == "ok-after-cancel"
        assert len(procs) == 1
        assert call_count == 2
    finally:
        first_release.set()
        mgr.shutdown_all()
        server.shutdown()
        server.server_close()


def test_resident_provider_skips_cloud_timeout_and_retry(monkeypatch):
    """ResidentLlamaProvider 的 locality=local，不套用雲端重試也不限 60/180 秒逾時。"""
    import http.server
    import pipeline.llm.llama_server_manager as mgr_mod
    from pipeline.llm.base import ProviderError
    from pipeline.llm.llama_server_manager import LlamaServerManager, ResidentLlamaProvider
    from pipeline.llm.retry import AttemptProgress

    calls = 0

    class _Err503Handler(_HealthHandler):
        def do_POST(self):
            nonlocal calls
            calls += 1
            length = int(self.headers.get("Content-Length", 0))
            self.rfile.read(length)
            self.send_response(503)
            self.send_header("Content-Length", "0")
            self.end_headers()

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Err503Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(mgr_mod, "_find_free_port", lambda: server.server_address[1])

    mgr = LlamaServerManager(popen_factory=lambda *a, **kw: FakeProc())
    provider = ResidentLlamaProvider(model_path="/fake/local.gguf", thinking=False, manager=mgr)
    progress: list[AttemptProgress] = []
    try:
        with pytest.raises(ProviderError, match="503"):
            provider.complete("sys", "u", on_attempt=progress.append)
        assert calls == 1
        assert progress == [AttemptProgress(attempt=1, max_attempts=1, retry_in_sec=None)]
    finally:
        mgr.shutdown_all()
        server.shutdown()
        server.server_close()
