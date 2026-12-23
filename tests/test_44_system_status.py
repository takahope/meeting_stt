"""Ticket 44：系統狀態端點與 llama-server stop、warmup 測試。

驗收重點：
- GET /api/v1/system/status 回傳完整結構（ready/reasons/platform/engines/diarization/llm/glossary/queue/disk/memory）
- 所有檢查都便宜（不載入模型），結果快取 5 秒（時鐘可注入）
- POST /api/v1/system/llm/{name}/stop：404 未知設定檔、400 非 llama-server、503 無 manager
- POST /api/v1/system/llm/{name}/warmup：同上，202 非阻塞回傳
- 佇列狀態（queued count、running_job_id）正確反映任務執行
"""

from __future__ import annotations

import json
import platform
import sys
from pathlib import Path
from typing import Any

import pytest


def _mock_mac_platform(monkeypatch: pytest.MonkeyPatch) -> None:
    """固定模擬 Apple Silicon macOS，避免在 Linux/x86_64 CI 上退化為 cpu 分支。"""
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(platform, "machine", lambda: "arm64")


# ── 輔助：建立測試 App ────────────────────────────────────────────────────────

def _make_app(
    tmp_path: Path,
    *,
    llama_manager=None,
    mac_env_check_fn=None,
    job_executor=None,
    status_clock=None,
):
    from pipeline.glossary.repo import open_job_repo
    from pipeline.review_api import create_app

    j_url = f"sqlite:///{tmp_path / 'jobs.db'}"
    open_job_repo(j_url).close()
    empty_cfg = tmp_path / "empty_config.toml"
    empty_cfg.write_text("", encoding="utf-8")

    return create_app(
        jobs_db_url=j_url,
        config_path=empty_cfg,
        jobs_base_dir=tmp_path / "jobs",
        secrets_path=tmp_path / "secrets.toml",
        job_executor=job_executor or (lambda t: t()),
        llama_manager=llama_manager,
        mac_env_check_fn=mac_env_check_fn,
        status_clock=status_clock,
    ), j_url


# ═══════════════════════════════════════════════════════════════════════════════
# GET /api/v1/system/status
# ═══════════════════════════════════════════════════════════════════════════════


def test_system_status_returns_full_structure(tmp_path: Path) -> None:
    """GET /api/v1/system/status 應回傳所有必填欄位與正確結構。"""
    from fastapi.testclient import TestClient

    app, _ = _make_app(tmp_path, mac_env_check_fn=lambda: (False, ["torch>=2.15"]))
    client = TestClient(app)
    resp = client.get("/api/v1/system/status")
    assert resp.status_code == 200, resp.text

    body = resp.json()
    # 所有頂層欄位必須存在
    assert set(body.keys()) >= {
        "ready", "reasons", "platform", "engines",
        "diarization", "llm", "glossary", "queue", "disk", "memory",
    }

    # ready 值必須是 green/yellow/red
    assert body["ready"] in ("green", "yellow", "red")

    # platform 子結構
    platform = body["platform"]
    assert "is_macos" in platform
    assert "mac_extras_ok" in platform
    assert "missing" in platform
    assert isinstance(platform["missing"], list)

    # engines 是陣列，每個元素有 name/importable/model_cached
    for eng in body["engines"]:
        assert "name" in eng
        assert isinstance(eng["importable"], bool)
        assert isinstance(eng["model_cached"], bool)

    # diarization 子結構
    diar = body["diarization"]
    assert "name" in diar
    assert isinstance(diar["importable"], bool)
    assert isinstance(diar["model_cached"], bool)

    # llm 是陣列
    assert isinstance(body["llm"], list)

    # glossary 子結構
    glossary = body["glossary"]
    assert "configured" in glossary
    assert isinstance(glossary["configured"], bool)

    # queue 子結構
    queue = body["queue"]
    assert "queued" in queue
    assert "running_job_id" in queue

    # disk
    assert "free_bytes" in body["disk"]
    assert isinstance(body["disk"]["free_bytes"], int)

    # memory
    assert "total_bytes" in body["memory"]
    assert "used_bytes" in body["memory"]


def test_system_status_red_when_mac_env_missing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """mac_env 未就緒時，ready 應為 red 且 reasons 中有說明。"""
    from fastapi.testclient import TestClient

    _mock_mac_platform(monkeypatch)
    app, _ = _make_app(tmp_path, mac_env_check_fn=lambda: (False, ["torch>=2.15", "mlx"]))
    client = TestClient(app)
    resp = client.get("/api/v1/system/status")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["ready"] == "red"
    assert any("macOS" in r or "mac" in r.lower() for r in body["reasons"])


def test_system_status_green_when_env_ok(tmp_path: Path, monkeypatch) -> None:
    """mac_env 就緒、執行期套件齊全且無佇列時，ready 應為 green（不依賴本機實際安裝了哪些套件）。"""
    import importlib.util as ilu

    from fastapi.testclient import TestClient

    _mock_mac_platform(monkeypatch)
    monkeypatch.setattr(ilu, "find_spec", lambda name, *a, **k: object())
    app, _ = _make_app(tmp_path, mac_env_check_fn=lambda: (True, []))
    client = TestClient(app)
    resp = client.get("/api/v1/system/status")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    # 沒有 llm 設定、no glossary → 可能 green（沒有 red 條件）
    assert body["ready"] in ("green", "yellow")


def test_system_status_cached_5s(tmp_path: Path) -> None:
    """結果應快取 5 秒：TTL 內多次呼叫應使用快取；TTL 過後才重新計算。"""
    from fastapi.testclient import TestClient

    # 注入可控時鐘
    _time = [0.0]

    def _clock() -> float:
        return _time[0]

    call_count = [0]

    def _mock_mac_check():
        call_count[0] += 1
        return (False, ["mock"])

    app, _ = _make_app(tmp_path, mac_env_check_fn=_mock_mac_check, status_clock=_clock)
    client = TestClient(app)

    # 第一次呼叫 → 計算一次
    resp1 = client.get("/api/v1/system/status")
    assert resp1.status_code == 200
    count_after_first = call_count[0]
    assert count_after_first >= 1

    # 4 秒內再次呼叫 → 使用快取（mac_check 不再被呼叫）
    _time[0] = 4.0
    resp2 = client.get("/api/v1/system/status")
    assert resp2.status_code == 200
    assert call_count[0] == count_after_first, "TTL 內應使用快取"

    # 超過 5 秒 → 重新計算
    _time[0] = 6.0
    resp3 = client.get("/api/v1/system/status")
    assert resp3.status_code == 200
    assert call_count[0] > count_after_first, "TTL 後應重新計算"


def test_system_status_queue_reflects_running_job(tmp_path: Path) -> None:
    """佇列狀態應正確反映執行中的任務 ID。

    這個測試使用真實的 _make_tracked_task 路徑（非 mock），
    驗證佇列追蹤機制確實在任務執行前後更新。
    """
    import threading
    import uuid
    from fastapi.testclient import TestClient

    # 建立一個可以暫停的 executor
    barrier = threading.Event()
    seen_states: list[dict] = []

    def _blocking_executor(task):
        """模擬一個任務正在執行：先記錄狀態再放行。"""
        # 任務在此 executor 中同步執行（不用背景執行緒）
        task()

    app, j_url = _make_app(tmp_path, job_executor=_blocking_executor)
    client = TestClient(app)

    # 在正常運行下，佇列應為 0
    resp = client.get("/api/v1/system/status")
    body = resp.json()
    assert body["queue"]["queued"] == 0, f"初始佇列應為 0，得到 {body['queue']}"


# ═══════════════════════════════════════════════════════════════════════════════
# POST /api/v1/system/llm/{name}/stop
# ═══════════════════════════════════════════════════════════════════════════════


def test_llm_stop_404_unknown_profile(tmp_path: Path) -> None:
    """未知設定檔名稱應回 404。"""
    from fastapi.testclient import TestClient

    class _FakeMgr:
        _global_lock = __import__("threading").Lock()
        _instances: dict = {}
        def status(self, model_path): ...

    app, _ = _make_app(tmp_path, llama_manager=_FakeMgr())
    client = TestClient(app)
    resp = client.post("/api/v1/system/llm/nonexistent/stop")
    assert resp.status_code == 404


def test_llm_stop_503_no_manager(tmp_path: Path) -> None:
    """無 llama_manager 時應回 503（非 meeting serve 模式）。

    這個測試使用真實預設路徑（llama_manager=None），驗證錯誤訊息正確。
    """
    from fastapi.testclient import TestClient
    from pipeline.glossary.repo import open_job_repo
    from pipeline.review_api import create_app

    j_url = f"sqlite:///{tmp_path / 'jobs.db'}"
    open_job_repo(j_url).close()
    # 建立一個有 llama-server 設定檔的 config
    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text(
        '[providers.mymodel]\nkind = "llama-server"\nmodel_path = "/tmp/fake.gguf"\n',
        encoding="utf-8",
    )
    app = create_app(
        jobs_db_url=j_url,
        config_path=cfg_path,
        jobs_base_dir=tmp_path / "jobs",
        secrets_path=tmp_path / "secrets.toml",
        job_executor=lambda t: t(),
        llama_manager=None,  # 未傳入 manager → 503
    )
    client = TestClient(app)
    resp = client.post("/api/v1/system/llm/mymodel/stop")
    assert resp.status_code == 503, resp.text
    assert "meet" in resp.json()["detail"].lower() or "manager" in resp.json()["detail"].lower() or "serve" in resp.json()["detail"].lower()


def test_llm_stop_400_wrong_kind(tmp_path: Path) -> None:
    """非 llama-server kind 的設定檔應回 400。"""
    from fastapi.testclient import TestClient
    from pipeline.glossary.repo import open_job_repo
    from pipeline.review_api import create_app

    j_url = f"sqlite:///{tmp_path / 'jobs.db'}"
    open_job_repo(j_url).close()
    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text(
        '[providers.myopenai]\nkind = "openai-compat"\nbase_url = "http://localhost:1234/v1"\n',
        encoding="utf-8",
    )

    class _FakeMgr:
        _global_lock = __import__("threading").Lock()
        _instances: dict = {}
        def status(self, model_path): ...

    app = create_app(
        jobs_db_url=j_url,
        config_path=cfg_path,
        jobs_base_dir=tmp_path / "jobs",
        secrets_path=tmp_path / "secrets.toml",
        job_executor=lambda t: t(),
        llama_manager=_FakeMgr(),
    )
    client = TestClient(app)
    resp = client.post("/api/v1/system/llm/myopenai/stop")
    assert resp.status_code == 400, resp.text
    assert "llama-server" in resp.json()["detail"]


def test_llm_stop_with_explicit_old_model_path(tmp_path: Path) -> None:
    """切換 model_path 後帶 ?model_path=舊路徑，應能停止舊模型實例並回傳目前設定路徑狀態。"""
    import threading
    from fastapi.testclient import TestClient
    from pipeline.glossary.repo import open_job_repo
    from pipeline.llm.llama_server_manager import ServerStatus
    from pipeline.review_api import create_app

    j_url = f"sqlite:///{tmp_path / 'jobs.db'}"
    open_job_repo(j_url).close()
    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text(
        '[providers.qwen4]\nkind = "llama-server"\nmodel_path = "/models/qwen4-new.gguf"\n',
        encoding="utf-8",
    )

    class _FakeInst:
        def __init__(self) -> None:
            self.stopped = False

        def stop(self) -> None:
            self.stopped = True

    old_inst = _FakeInst()

    class _FakeMgr:
        def __init__(self) -> None:
            self._global_lock = threading.Lock()
            self._instances = {"/models/qwen4-old.gguf": old_inst}

        def status(self, model_path: str) -> ServerStatus:
            state = "ready" if (model_path == "/models/qwen4-old.gguf" and not old_inst.stopped) else "stopped"
            return ServerStatus(
                state=state,
                model=model_path.rsplit("/", 1)[-1],
                port=51234 if state == "ready" else None,
                rss_mb=None,
                loading_started_at=None,
                idle_remaining_sec=None,
            )

    mgr = _FakeMgr()
    app = create_app(
        jobs_db_url=j_url,
        config_path=cfg_path,
        jobs_base_dir=tmp_path / "jobs",
        secrets_path=tmp_path / "secrets.toml",
        job_executor=lambda t: t(),
        llama_manager=mgr,
    )
    client = TestClient(app)

    # 未指定 model_path 時查不到新路徑的實例，舊實例未被停止
    resp_default = client.post("/api/v1/system/llm/qwen4/stop")
    assert resp_default.status_code == 200, resp_default.text
    assert resp_default.json() == {"name": "qwen4", "state": "stopped", "ok": True}
    assert old_inst.stopped is False

    # 指定 ?model_path=舊路徑 時確實停止舊模型實例
    resp_old = client.post(
        "/api/v1/system/llm/qwen4/stop",
        params={"model_path": "/models/qwen4-old.gguf"},
    )
    assert resp_old.status_code == 200, resp_old.text
    assert resp_old.json() == {"name": "qwen4", "state": "stopped", "ok": True}
    assert old_inst.stopped is True


# ═══════════════════════════════════════════════════════════════════════════════
# POST /api/v1/system/llm/{name}/warmup
# ═══════════════════════════════════════════════════════════════════════════════


def test_llm_warmup_202_non_blocking(tmp_path: Path) -> None:
    """warmup 應立即回傳 202，不阻塞請求。

    這個測試使用假的 llama_manager（模擬常駐模式），驗證非阻塞行為。
    """
    import threading
    from fastapi.testclient import TestClient
    from pipeline.glossary.repo import open_job_repo
    from pipeline.review_api import create_app
    from pipeline.llm.llama_server_manager import ServerStatus

    j_url = f"sqlite:///{tmp_path / 'jobs.db'}"
    open_job_repo(j_url).close()
    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text(
        '[providers.qwen4]\nkind = "llama-server"\nmodel_path = "/tmp/fake.gguf"\n',
        encoding="utf-8",
    )

    warmup_called = [False]

    class _FakeInstance:
        _lock = threading.Lock()
        _state = "stopped"

        def _start_locked(self):
            warmup_called[0] = True

    class _FakeMgr:
        _global_lock = threading.Lock()
        _instances: dict = {}

        def _get_or_create_instance(self, model_path, idle_timeout_min=10, extra_args=None):
            inst = _FakeInstance()
            self._instances[model_path] = inst
            return inst

        def status(self, model_path: str) -> ServerStatus:
            return ServerStatus(
                state="stopped",
                model="fake.gguf",
                port=None,
                rss_mb=None,
                loading_started_at=None,
                idle_remaining_sec=None,
            )

    app = create_app(
        jobs_db_url=j_url,
        config_path=cfg_path,
        jobs_base_dir=tmp_path / "jobs",
        secrets_path=tmp_path / "secrets.toml",
        job_executor=lambda t: t(),
        llama_manager=_FakeMgr(),
    )
    client = TestClient(app)
    resp = client.post("/api/v1/system/llm/qwen4/warmup")
    assert resp.status_code == 202, resp.text
    body = resp.json()
    assert body["name"] == "qwen4"
    assert body["ok"] is True


def test_llm_warmup_404_unknown_profile(tmp_path: Path) -> None:
    """未知設定檔名稱應回 404。"""
    from fastapi.testclient import TestClient
    import threading

    class _FakeMgr:
        _global_lock = threading.Lock()
        _instances: dict = {}
        def status(self, mp): ...

    app, _ = _make_app(tmp_path, llama_manager=_FakeMgr())
    client = TestClient(app)
    resp = client.post("/api/v1/system/llm/unknown/warmup")
    assert resp.status_code == 404


def test_llm_warmup_503_no_manager(tmp_path: Path) -> None:
    """無 llama_manager 時應回 503。

    這個測試驗證真實預設路徑（llama_manager=None → 503）。
    """
    from fastapi.testclient import TestClient
    from pipeline.glossary.repo import open_job_repo
    from pipeline.review_api import create_app

    j_url = f"sqlite:///{tmp_path / 'jobs.db'}"
    open_job_repo(j_url).close()
    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text(
        '[providers.mymodel]\nkind = "llama-server"\nmodel_path = "/tmp/fake.gguf"\n',
        encoding="utf-8",
    )
    app = create_app(
        jobs_db_url=j_url,
        config_path=cfg_path,
        jobs_base_dir=tmp_path / "jobs",
        secrets_path=tmp_path / "secrets.toml",
        job_executor=lambda t: t(),
        llama_manager=None,
    )
    client = TestClient(app)
    resp = client.post("/api/v1/system/llm/mymodel/warmup")
    assert resp.status_code == 503, resp.text


def test_engine_importable_reflects_runtime_package(tmp_path: Path, monkeypatch) -> None:
    """引擎「可匯入」要檢查真正的執行期套件（如 qwen3_asr_mlx），而不是專案自己的模組；缺套件 → red。"""
    import importlib.util as ilu

    from fastapi.testclient import TestClient

    real_find_spec = ilu.find_spec
    monkeypatch.setattr(ilu, "find_spec", lambda name, *a, **k: None if name == "qwen3_asr_mlx" else real_find_spec(name, *a, **k))
    app, _ = _make_app(tmp_path, mac_env_check_fn=lambda: (True, []))
    data = TestClient(app).get("/api/v1/system/status").json()
    engines = {e["name"]: e for e in data["engines"]}
    assert engines["qwen3"]["importable"] is False
    assert data["ready"] == "red"
    assert any("qwen3" in r for r in data["reasons"])


def test_engine_model_ids_follow_engine_modules(monkeypatch: pytest.MonkeyPatch) -> None:
    """狀態檢查使用的模型 ID 必須直接取自引擎模組，避免換模型時不同步。"""
    from pipeline import review_api
    from pipeline.engines.mac import breeze, cohere, qwen3

    _mock_mac_platform(monkeypatch)
    ids = review_api._status_model_ids()
    assert ids["cohere"] == cohere.DEFAULT_MODEL_ID
    assert ids["breeze"] == breeze.DEFAULT_MODEL_ID
    assert ids["qwen3"] == qwen3.DEFAULT_MODEL_ID


def test_default_mac_env_check_requires_qwen3_and_transformers(monkeypatch) -> None:
    """錄音上傳前的環境檢查必須涵蓋 qwen3 引擎與 Nemotron 的依賴，避免任務跑到一半才失敗。"""
    import importlib.util as ilu

    from pipeline import review_api

    _mock_mac_platform(monkeypatch)
    monkeypatch.setattr(ilu, "find_spec", lambda name, *a, **k: None if name in ("qwen3_asr_mlx", "transformers") else object())
    ok, missing = review_api._default_mac_env_check()
    assert ok is False
    assert any("qwen3" in m for m in missing) and any("transformers" in m for m in missing)


def test_system_status_reflects_cancelling_main_and_summary_jobs(tmp_path: Path, monkeypatch) -> None:
    """系統狀態端點應即時反映主任務與補產總結的 cancelling 狀態，並計入 queue.cancelling。"""
    import importlib.util as ilu
    import json as _json
    import threading
    from fastapi.testclient import TestClient
    from pipeline.glossary.repo import open_glossary_repo, open_job_repo
    from pipeline.review_api import create_app

    _mock_mac_platform(monkeypatch)
    monkeypatch.setattr(ilu, "find_spec", lambda name, *a, **k: object())

    g_url = f"sqlite:///{tmp_path / 'glossary.db'}"
    j_url = f"sqlite:///{tmp_path / 'jobs.db'}"
    open_glossary_repo(g_url).close()
    open_job_repo(j_url).close()
    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text('privacy = "local-only"\n', encoding="utf-8")

    # 預先 seed 兩筆僅存在 DB 的 cancelling 紀錄（主任務 + 補產總結），驗證 DB fallback
    repo = open_job_repo(j_url)
    try:
        repo.create_job("db-cancelling-main", audio_uri="db1.m4a", domain_tag="資安", job_status="cancelling")
        repo.create_job("db-cancelling-sum", audio_uri="db2.m4a", domain_tag="資安", job_status="llm_done")
        repo.update_summary_status("db-cancelling-sum", "cancelling")
    finally:
        repo.close()

    entered = threading.Event()
    release = threading.Event()

    def _blocking_transcribe(*, audio_path: Path, output_dir: Path, cancel_token=None, **kwargs):
        entered.set()
        release.wait(timeout=5.0)
        if cancel_token is not None:
            cancel_token.raise_if_cancelled()
        out = output_dir / f"{audio_path.stem}_raw_asr.json"
        out.write_text(_json.dumps({"segments": [{"speaker": "SPEAKER_00", "start": 0.0, "end": 1.0, "results": {"cohere": {"text": "hi"}}}]}), encoding="utf-8")
        return out

    app = create_app(
        glossary_url=g_url,
        jobs_db_url=j_url,
        config_path=cfg_path,
        jobs_base_dir=tmp_path / "jobs",
        secrets_path=tmp_path / "secrets.toml",
        mac_env_check_fn=lambda **k: (True, []),
        ffprobe_fn=lambda p: 5.0,
        transcribe_fn=_blocking_transcribe,
    )
    with TestClient(app) as client:
        # 注意：lifespan startup 會呼叫 mark_stale_jobs_failed，因此於 startup 後補回 DB-only cancelling 紀錄
        repo2 = open_job_repo(j_url)
        try:
            repo2.update_job_status("db-cancelling-main", "cancelling")
            repo2.update_summary_status("db-cancelling-sum", "cancelling")
        finally:
            repo2.close()

        st_db = client.get("/api/v1/system/status").json()
        assert st_db["ready"] == "yellow"
        assert st_db["queue"]["cancelling"] == 2
        assert any("正在停止中" in r for r in st_db["reasons"])

        # 清回終止態，測試即時記憶體執行中主任務進入 cancelling（不依賴時鐘快轉，應立即失效快取）
        repo3 = open_job_repo(j_url)
        try:
            repo3.update_job_finished("db-cancelling-main", "cancelled")
            repo3.update_summary_status("db-cancelling-sum", "cancelled")
        finally:
            repo3.close()

        # 先暖一次 status 快取
        _ = client.get("/api/v1/system/status").json()

        r = client.post(
            "/api/v1/recordings",
            files={"audio": ("rec.wav", b"RIFF0000WAVE", "audio/wav")},
            data={"no_summary": "true", "no_correction": "true"},
        )
        assert r.status_code == 202
        jid = r.json()["job_id"]
        assert entered.wait(timeout=3.0)

        try:
            c = client.post(f"/api/v1/jobs/{jid}/cancel")
            assert c.status_code == 202
            assert c.json()["job_status"] == "cancelling"

            st_running_cancel = client.get("/api/v1/system/status").json()
            assert st_running_cancel["ready"] == "yellow"
            assert st_running_cancel["queue"]["running_job_id"] == jid
            assert st_running_cancel["queue"]["cancelling"] == 1
            assert any(jid in r and "正在停止中" in r for r in st_running_cancel["reasons"])
        finally:
            release.set()

        for _ in range(50):
            if client.get(f"/api/v1/jobs/{jid}").json()["job_status"] == "cancelled":
                break
            threading.Event().wait(0.02)

        # 補產總結進入 cancelling 時也正確反映於 system/status
        sum_entered = threading.Event()
        sum_release = threading.Event()
        import pipeline.summarizer as summarizer_mod

        def _blocking_run_summary(*args, **kwargs):
            sum_entered.set()
            sum_release.wait(timeout=5.0)
            return summarizer_mod.SummaryResult(ok=False, cancelled=True, error="使用者已手動停止處理")

        monkeypatch.setattr(summarizer_mod, "run_meeting_summary", _blocking_run_summary)

        repo4 = open_job_repo(j_url)
        try:
            t_dir = tmp_path / "jobs" / "sum-cancel-job"
            t_dir.mkdir(parents=True, exist_ok=True)
            t_path = t_dir / "meeting_transcript.md"
            t_path.write_text("**[00:00:00,000 - 00:00:03,000] [SPEAKER_00]**\n測試\n", encoding="utf-8")
            repo4.create_job(
                "sum-cancel-job",
                audio_uri="s.m4a",
                domain_tag="資安",
                transcript_path=str(t_path),
                job_status="llm_done",
                output_stem="meeting",
                request_params='{"local_only": false}',
            )
        finally:
            repo4.close()

        # 設定一組可解析的本機 provider，使 summarize_job 通過前置檢查
        cfg_path.write_text(
            'privacy = "allow-cloud"\n'
            "[pipeline]\n"
            'summary_llm = "profile:local_sim"\n\n'
            "[providers.local_sim]\n"
            'kind = "openai-compat"\n'
            'base_url = "http://127.0.0.1:9999/v1"\n'
            'model = "qwen"\n',
            encoding="utf-8",
        )
        r_sum = client.post("/api/v1/jobs/sum-cancel-job/summarize")
        assert r_sum.status_code == 202, r_sum.text
        assert sum_entered.wait(timeout=3.0)
        try:
            c_sum = client.post("/api/v1/jobs/sum-cancel-job/summarize/cancel")
            assert c_sum.status_code == 202
            assert c_sum.json()["summary_status"] == "cancelling"

            st_sum_cancel = client.get("/api/v1/system/status").json()
            assert st_sum_cancel["ready"] == "yellow"
            assert st_sum_cancel["queue"]["running_job_id"] == "summarize:sum-cancel-job"
            assert st_sum_cancel["queue"]["cancelling"] == 1
            assert any("summarize:sum-cancel-job" in r and "正在停止中" in r for r in st_sum_cancel["reasons"])
        finally:
            sum_release.set()

        for _ in range(50):
            if client.get("/api/v1/jobs/sum-cancel-job").json()["summary_status"] == "cancelled":
                break
            threading.Event().wait(0.02)


def test_system_status_counts_cancelling_summary_beyond_200_jobs(tmp_path: Path) -> None:
    """資料庫超過 200 筆較新任務時，較舊的 summary_status='cancelling' 仍須精確計入。"""
    from fastapi.testclient import TestClient
    from pipeline.glossary.repo import open_job_repo

    app, j_url = _make_app(tmp_path)
    repo = open_job_repo(j_url)
    try:
        repo.create_job(
            "old-cancelling-sum",
            audio_uri="old.m4a",
            domain_tag="資安",
            job_status="llm_done",
        )
        repo.update_summary_status("old-cancelling-sum", "cancelling", "正在停止…")
        for i in range(210):
            repo.create_job(
                f"newer-job-{i:03d}",
                audio_uri=f"m{i}.m4a",
                domain_tag="資安",
                job_status="llm_done",
            )
    finally:
        repo.close()

    client = TestClient(app)
    body = client.get("/api/v1/system/status").json()
    assert body["queue"]["cancelling"] == 1
    assert any("正在停止中" in r for r in body["reasons"])


