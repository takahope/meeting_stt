"""HTTP 審閱 API v2：已完成任務單獨補產會議總結（ticket 49）測試。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest


@pytest.fixture
def _db_urls(tmp_path: Path) -> tuple[str, str]:
    from pipeline.glossary.repo import open_glossary_repo, open_job_repo

    g_url = f"sqlite:///{tmp_path / 'glossary.db'}"
    j_url = f"sqlite:///{tmp_path / 'jobs.db'}"
    open_glossary_repo(g_url).close()
    open_job_repo(j_url).close()
    return g_url, j_url


def _create_done_job(
    j_url: str,
    jobs_base_dir: Path,
    job_id: str,
    *,
    stem: str = "meeting",
    job_status: str = "done",
    with_transcript: bool = True,
    with_summary: bool = False,
    request_params: dict[str, Any] | None = None,
    transcript_dir: Path | None = None,
) -> Path:
    from pipeline.glossary.repo import open_job_repo

    out_dir = transcript_dir if transcript_dir is not None else (jobs_base_dir / job_id)
    out_dir.mkdir(parents=True, exist_ok=True)
    transcript_path = out_dir / f"{stem}_transcript.md"
    if with_transcript:
        transcript_path.write_text("# 會議逐字稿\n\n**[00:00:00,000 - 00:00:05,000] [SPEAKER_00]**\n大家好\n", encoding="utf-8")
    if with_summary:
        (out_dir / f"{stem}_summary.md").write_text("# 既有總結\n", encoding="utf-8")

    j_repo = open_job_repo(j_url)
    j_repo.create_job(
        job_id,
        audio_uri=f"{stem}.m4a",
        domain_tag="資安",
        transcript_path=str(transcript_path),
        job_status=job_status,
        request_params=json.dumps(request_params or {}, ensure_ascii=False),
        output_stem=stem,
    )
    j_repo.close()
    return transcript_path


def test_summarize_without_body_uses_pipeline_settings_and_writes_summary(
    tmp_path: Path,
    _db_urls: tuple[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """不帶 body 呼叫 POST /summarize 應沿用 [pipeline].summary_llm、回 202 並產出 _summary.md。"""
    from fastapi.testclient import TestClient
    import pipeline.summarizer as summarizer_mod
    from pipeline.review_api import create_app

    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text(
        'privacy = "local-only"\n'
        "[pipeline]\n"
        'summary_llm = "profile:local_qwen"\n'
        "docx = false\n\n"
        "[providers.local_qwen]\n"
        'kind = "openai-compat"\n'
        'base_url = "http://localhost:1234/v1"\n'
        'model = "qwen3-14b"\n',
        encoding="utf-8",
    )

    jobs_base = tmp_path / "jobs"
    g_url, j_url = _db_urls
    transcript_path = _create_done_job(j_url, jobs_base, "job-ok-1", job_status="done")

    captured: dict[str, Any] = {}

    def _fake_summary(t_path: Path, s_path: Path, agy_model=None, provider=None) -> bool:
        captured["t_path"] = t_path
        captured["s_path"] = s_path
        captured["agy_model"] = agy_model
        captured["provider"] = provider
        s_path.write_text("# 自動補產會議總結\n\n- 待辦事項\n", encoding="utf-8")
        return True

    monkeypatch.setattr(summarizer_mod, "generate_meeting_summary", _fake_summary)

    app = create_app(
        glossary_url=g_url,
        jobs_db_url=j_url,
        config_path=cfg_path,
        jobs_base_dir=jobs_base,
        secrets_path=tmp_path / "secrets.toml",
        job_executor=lambda task: task(),
    )
    client = TestClient(app)

    before = client.get("/api/v1/jobs/job-ok-1").json()
    assert before["can_summarize"] is True
    assert before["summarize_disabled_reason"] is None
    assert before["summary_status"] is None

    resp = client.post("/api/v1/jobs/job-ok-1/summarize")
    assert resp.status_code == 202, resp.text
    assert resp.json() == {"job_id": "job-ok-1", "summary_status": "queued"}

    assert captured["t_path"] == transcript_path
    assert captured["s_path"] == transcript_path.with_name("meeting_summary.md")
    assert captured["agy_model"] is None
    assert captured["provider"] is not None
    assert getattr(captured["provider"], "_model", None) == "qwen3-14b"

    after = client.get("/api/v1/jobs/job-ok-1").json()
    assert after["job_status"] == "llm_done"
    assert "summary" in after["available_files"]
    assert after["can_summarize"] is False
    assert after["summary_status"] is None
    assert after["summary_error"] is None
    assert after["summary_queue_position"] is None


def test_summarize_overrides_llm_and_docx_preserves_human_reviewed(
    tmp_path: Path,
    _db_urls: tuple[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """工作台指定 summary_llm 與 docx=true 時應覆寫系統預設、產出 .md 與 .docx 且保留 human_reviewed。"""
    import sys
    import types
    from fastapi.testclient import TestClient
    import pipeline.summarizer as summarizer_mod
    from pipeline.review_api import create_app

    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text(
        'privacy = "allow-cloud"\n'
        "[pipeline]\n"
        'summary_llm = "profile:local_a"\n'
        "docx = false\n\n"
        "[providers.local_a]\n"
        'kind = "openai-compat"\n'
        'base_url = "http://localhost:1234/v1"\n'
        'model = "model-a"\n\n'
        "[providers.local_b]\n"
        'kind = "openai-compat"\n'
        'base_url = "http://localhost:1235/v1"\n'
        'model = "model-b"\n',
        encoding="utf-8",
    )

    jobs_base = tmp_path / "jobs"
    g_url, j_url = _db_urls
    transcript_path = _create_done_job(j_url, jobs_base, "job-rev-1", job_status="human_reviewed")

    captured: dict[str, Any] = {}

    def _fake_summary(t_path: Path, s_path: Path, agy_model=None, provider=None) -> bool:
        captured["provider"] = provider
        s_path.write_text("# 審閱後補產總結\n", encoding="utf-8")
        return True

    def _fake_convert_file(src: str, fmt: str, outputfile: str) -> None:
        assert fmt == "docx"
        Path(outputfile).write_bytes(b"FAKE_DOCX")

    monkeypatch.setattr(summarizer_mod, "generate_meeting_summary", _fake_summary)
    monkeypatch.setitem(sys.modules, "pypandoc", types.SimpleNamespace(convert_file=_fake_convert_file))

    app = create_app(
        glossary_url=g_url,
        jobs_db_url=j_url,
        config_path=cfg_path,
        jobs_base_dir=jobs_base,
        secrets_path=tmp_path / "secrets.toml",
        job_executor=lambda task: task(),
    )
    client = TestClient(app)

    resp = client.post(
        "/api/v1/jobs/job-rev-1/summarize",
        json={"summary_llm": "profile:local_b", "docx": True},
    )
    assert resp.status_code == 202, resp.text
    assert getattr(captured["provider"], "_model", None) == "model-b"

    summary_md = transcript_path.with_name("meeting_summary.md")
    summary_docx = transcript_path.with_name("meeting_summary.docx")
    assert summary_md.is_file()
    assert summary_docx.is_file()

    after = client.get("/api/v1/jobs/job-rev-1").json()
    assert after["job_status"] == "human_reviewed"
    assert "summary" in after["available_files"]
    assert "summary_docx" in after["available_files"]
    assert after["can_summarize"] is False


def test_summarize_docx_failure_still_succeeds_with_markdown(
    tmp_path: Path,
    _db_urls: tuple[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Word (.docx) 轉換失敗時應保留 _summary.md 且不將補產標記為 failed。"""
    import sys
    import types
    from fastapi.testclient import TestClient
    import pipeline.summarizer as summarizer_mod
    from pipeline.review_api import create_app

    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text(
        'privacy = "allow-cloud"\n'
        "[pipeline]\n"
        "docx = true\n",
        encoding="utf-8",
    )

    jobs_base = tmp_path / "jobs"
    g_url, j_url = _db_urls
    transcript_path = _create_done_job(j_url, jobs_base, "job-docx-warn", job_status="done")

    def _fake_summary(t_path: Path, s_path: Path, agy_model=None, provider=None) -> bool:
        s_path.write_text("# 雲端 agy 總結\n", encoding="utf-8")
        return True

    def _failing_convert(src: str, fmt: str, outputfile: str) -> None:
        raise RuntimeError("pandoc error")

    monkeypatch.setattr(summarizer_mod, "generate_meeting_summary", _fake_summary)
    monkeypatch.setitem(sys.modules, "pypandoc", types.SimpleNamespace(convert_file=_failing_convert))

    app = create_app(
        glossary_url=g_url,
        jobs_db_url=j_url,
        config_path=cfg_path,
        jobs_base_dir=jobs_base,
        secrets_path=tmp_path / "secrets.toml",
        job_executor=lambda task: task(),
    )
    client = TestClient(app)

    resp = client.post("/api/v1/jobs/job-docx-warn/summarize", json={})
    assert resp.status_code == 202
    assert transcript_path.with_name("meeting_summary.md").is_file()
    assert not transcript_path.with_name("meeting_summary.docx").exists()

    after = client.get("/api/v1/jobs/job-docx-warn").json()
    assert after["summary_status"] is None
    assert after["job_status"] == "llm_done"
    assert after["error_message"] is None
    assert after["result_summary"] is None
    assert "summary" in after["available_files"]
    assert len(after["warnings"]) == 1
    assert "pandoc error" in after["warnings"][0]


def test_summarize_allow_cloud_without_llm_falls_back_to_agy(
    tmp_path: Path,
    _db_urls: tuple[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """allow-cloud 未設定模型時應退回預設 agy（provider=None, agy_model=cfg.agy_model）。"""
    from fastapi.testclient import TestClient
    import pipeline.summarizer as summarizer_mod
    from pipeline.review_api import create_app

    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text('privacy = "allow-cloud"\nagy_model = "gemini-2.5-pro"\n', encoding="utf-8")

    jobs_base = tmp_path / "jobs"
    g_url, j_url = _db_urls
    _create_done_job(j_url, jobs_base, "job-agy-1", job_status="done")

    captured: dict[str, Any] = {}

    def _fake_summary(t_path: Path, s_path: Path, agy_model=None, provider=None) -> bool:
        captured["agy_model"] = agy_model
        captured["provider"] = provider
        s_path.write_text("# agy 總結\n", encoding="utf-8")
        return True

    monkeypatch.setattr(summarizer_mod, "generate_meeting_summary", _fake_summary)

    app = create_app(
        glossary_url=g_url,
        jobs_db_url=j_url,
        config_path=cfg_path,
        jobs_base_dir=jobs_base,
        secrets_path=tmp_path / "secrets.toml",
        job_executor=lambda task: task(),
    )
    client = TestClient(app)
    resp = client.post("/api/v1/jobs/job-agy-1/summarize")
    assert resp.status_code == 202
    assert captured["provider"] is None
    assert captured["agy_model"] == "gemini-2.5-pro"


def test_summarize_queue_position_duplicate_409_and_running_llm_loading(
    tmp_path: Path,
    _db_urls: tuple[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """佇列等待應反映 summary_queue_position 與系統狀態、重複送出回 409、執行中應反映 llm_loading。"""
    import threading
    from fastapi.testclient import TestClient
    import pipeline.summarizer as summarizer_mod
    from pipeline.llm.llama_server_manager import ServerStatus
    from pipeline.review_api import create_app

    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text(
        'privacy = "local-only"\n'
        "[pipeline]\n"
        'summary_llm = "profile:qwen4"\n\n'
        "[providers.qwen4]\n"
        'kind = "llama-server"\n'
        'model_path = "/models/qwen4.gguf"\n',
        encoding="utf-8",
    )

    class _FakeLlamaMgr:
        state = "loading"

        def status(self, model_path: str) -> ServerStatus:
            assert model_path == "/models/qwen4.gguf"
            return ServerStatus(
                state=self.state,
                model="qwen4.gguf",
                port=None,
                rss_mb=None,
                loading_started_at=0.0,
                idle_remaining_sec=None,
            )

    mgr = _FakeLlamaMgr()
    jobs_base = tmp_path / "jobs"
    g_url, j_url = _db_urls
    _create_done_job(j_url, jobs_base, "job-q-1", job_status="done")
    _create_done_job(j_url, jobs_base, "job-q-2", job_status="done")

    tasks: list[Any] = []
    entered = threading.Event()
    release = threading.Event()
    now = {"t": 100.0}

    def _blocking_summary(t_path: Path, s_path: Path, agy_model=None, provider=None) -> bool:
        entered.set()
        release.wait(timeout=5)
        s_path.write_text("# 完成\n", encoding="utf-8")
        return True

    monkeypatch.setattr(summarizer_mod, "generate_meeting_summary", _blocking_summary)

    app = create_app(
        glossary_url=g_url,
        jobs_db_url=j_url,
        config_path=cfg_path,
        jobs_base_dir=jobs_base,
        secrets_path=tmp_path / "secrets.toml",
        job_executor=tasks.append,
        llama_manager=mgr,
        status_clock=lambda: now["t"],
    )
    client = TestClient(app)

    r1 = client.post("/api/v1/jobs/job-q-1/summarize")
    r2 = client.post("/api/v1/jobs/job-q-2/summarize")
    assert r1.status_code == 202
    assert r2.status_code == 202
    assert len(tasks) == 2

    # 重複送出回 409
    dup = client.post("/api/v1/jobs/job-q-1/summarize")
    assert dup.status_code == 409

    # 檢查排隊順位與不混淆 queue_position
    j1 = client.get("/api/v1/jobs/job-q-1").json()
    j2 = client.get("/api/v1/jobs/job-q-2").json()
    assert j1["summary_status"] == "queued"
    assert j1["summary_queue_position"] == 0
    assert j1["queue_position"] is None
    assert j2["summary_status"] == "queued"
    assert j2["summary_queue_position"] == 1
    assert j2["queue_position"] is None

    # system/status 應反映排隊數量
    sys_st = client.get("/api/v1/system/status").json()
    assert sys_st["queue"]["queued"] == 2

    # 啟動第一個任務並卡在 generate_meeting_summary 中
    t = threading.Thread(target=tasks[0])
    t.start()
    assert entered.wait(timeout=2)

    running_j1 = client.get("/api/v1/jobs/job-q-1").json()
    assert running_j1["summary_status"] == "running"
    assert running_j1["summary_queue_position"] is None
    assert running_j1["llm_loading"] is True

    # 執行中也不可重複送出
    dup_running = client.post("/api/v1/jobs/job-q-1/summarize")
    assert dup_running.status_code == 409

    # 模型就緒後 llm_loading 轉為 False
    mgr.state = "ready"
    running_j1_ready = client.get("/api/v1/jobs/job-q-1").json()
    assert running_j1_ready["llm_loading"] is False

    # system/status 應計入執行中任務（推進時鐘跨過 5 秒快取）
    now["t"] += 10.0
    sys_running = client.get("/api/v1/system/status").json()
    assert sys_running["queue"]["queued"] == 1
    assert sys_running["queue"]["running_job_id"] == "summarize:job-q-1"

    release.set()
    t.join(timeout=2)

    done_j1 = client.get("/api/v1/jobs/job-q-1").json()
    assert done_j1["summary_status"] is None
    assert "summary" in done_j1["available_files"]


def test_summarize_failure_records_error_preserves_job_and_allows_retry(
    tmp_path: Path,
    _db_urls: tuple[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """總結失敗（回傳 False 或拋例外）應標記 failed 與 summary_error、保留原狀態與逐字稿，且重試可成功。"""
    from fastapi.testclient import TestClient
    import pipeline.summarizer as summarizer_mod
    from pipeline.review_api import create_app

    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text('privacy = "allow-cloud"\n', encoding="utf-8")

    jobs_base = tmp_path / "jobs"
    g_url, j_url = _db_urls
    transcript_path = _create_done_job(j_url, jobs_base, "job-fail-1", job_status="human_reviewed")
    orig_transcript = transcript_path.read_text(encoding="utf-8")

    mode = {"step": "return_false"}

    def _fake_summary(t_path: Path, s_path: Path, agy_model=None, provider=None) -> bool:
        if mode["step"] == "return_false":
            return False
        if mode["step"] == "raise":
            raise RuntimeError("LLM 連線逾時")
        s_path.write_text("# 重試後成功總結\n", encoding="utf-8")
        return True

    monkeypatch.setattr(summarizer_mod, "generate_meeting_summary", _fake_summary)

    app = create_app(
        glossary_url=g_url,
        jobs_db_url=j_url,
        config_path=cfg_path,
        jobs_base_dir=jobs_base,
        secrets_path=tmp_path / "secrets.toml",
        job_executor=lambda task: task(),
    )
    client = TestClient(app)

    # 1. 回傳 False
    assert client.post("/api/v1/jobs/job-fail-1/summarize").status_code == 202
    j_fail1 = client.get("/api/v1/jobs/job-fail-1").json()
    assert j_fail1["summary_status"] == "failed"
    assert j_fail1["summary_error"]
    assert j_fail1["job_status"] == "human_reviewed"
    assert j_fail1["error_message"] is None
    assert j_fail1["can_summarize"] is True
    assert transcript_path.read_text(encoding="utf-8") == orig_transcript

    # 2. 拋出例外
    mode["step"] = "raise"
    assert client.post("/api/v1/jobs/job-fail-1/summarize").status_code == 202
    j_fail2 = client.get("/api/v1/jobs/job-fail-1").json()
    assert j_fail2["summary_status"] == "failed"
    assert "LLM 連線逾時" in (j_fail2["summary_error"] or "")

    # 3. 重試成功
    mode["step"] = "succeed"
    assert client.post("/api/v1/jobs/job-fail-1/summarize").status_code == 202
    j_ok = client.get("/api/v1/jobs/job-fail-1").json()
    assert j_ok["summary_status"] is None
    assert j_ok["summary_error"] is None
    assert "summary" in j_ok["available_files"]
    assert j_ok["can_summarize"] is False


def test_summarize_guards_404_409_and_privacy_400(
    tmp_path: Path,
    _db_urls: tuple[str, str],
) -> None:
    """驗證 404、外部 CLI／缺逐字稿／已有總結／非完成狀態的 409，以及 local-only／無效模型的 400。"""
    from fastapi.testclient import TestClient
    from pipeline.review_api import create_app

    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text(
        'privacy = "allow-cloud"\n'
        "[providers.cloud_gpt]\n"
        'kind = "openai-compat"\n'
        'base_url = "https://api.example.com/v1"\n'
        'model = "gpt-4o"\n'
        "[providers.local_ok]\n"
        'kind = "openai-compat"\n'
        'base_url = "http://localhost:1234/v1"\n'
        'model = "qwen3"\n',
        encoding="utf-8",
    )

    jobs_base = tmp_path / "jobs"
    g_url, j_url = _db_urls

    # 1. 外部 CLI 任務（位於 jobs_base 之外）
    cli_dir = tmp_path / "cli_out"
    _create_done_job(j_url, jobs_base, "job-cli", job_status="done", transcript_dir=cli_dir)
    # 2. 已有總結
    _create_done_job(j_url, jobs_base, "job-has-sum", job_status="llm_done", with_summary=True)
    # 3. 缺逐字稿檔案
    _create_done_job(j_url, jobs_base, "job-no-tr", job_status="llm_done", with_transcript=False)
    # 4. 非完成狀態（running / failed / queued）
    _create_done_job(j_url, jobs_base, "job-running", job_status="running")
    _create_done_job(j_url, jobs_base, "job-failed", job_status="failed")
    # 5. 原任務建單時勾選 local_only=true（即使全域 allow-cloud 也不得用雲端）
    _create_done_job(
        j_url,
        jobs_base,
        "job-priv-local",
        job_status="llm_done",
        request_params={"local_only": True},
    )

    app = create_app(
        glossary_url=g_url,
        jobs_db_url=j_url,
        config_path=cfg_path,
        jobs_base_dir=jobs_base,
        secrets_path=tmp_path / "secrets.toml",
        job_executor=lambda task: task(),
    )
    client = TestClient(app)

    # 404
    assert client.post("/api/v1/jobs/non-existent/summarize").status_code == 404

    # 外部 CLI 任務
    cli_job = client.get("/api/v1/jobs/job-cli").json()
    assert cli_job["can_summarize"] is False
    assert cli_job["summarize_disabled_reason"] == "外部 CLI 任務不支援透過網頁寫入檔案"
    assert client.post("/api/v1/jobs/job-cli/summarize").status_code == 409

    # 已有總結
    has_sum_job = client.get("/api/v1/jobs/job-has-sum").json()
    assert has_sum_job["can_summarize"] is False
    assert has_sum_job["summarize_disabled_reason"] is None
    assert client.post("/api/v1/jobs/job-has-sum/summarize").status_code == 409

    # 缺逐字稿
    no_tr_job = client.get("/api/v1/jobs/job-no-tr").json()
    assert no_tr_job["can_summarize"] is False
    assert "找不到逐字稿" in (no_tr_job["summarize_disabled_reason"] or "")
    assert client.post("/api/v1/jobs/job-no-tr/summarize").status_code == 409

    # 非完成狀態
    for jid in ("job-running", "job-failed"):
        j = client.get(f"/api/v1/jobs/{jid}").json()
        assert j["can_summarize"] is False
        assert j["summarize_disabled_reason"] is None
        assert client.post(f"/api/v1/jobs/{jid}/summarize").status_code == 409

    # 原任務 local_only=true：即使全域 allow-cloud，不設模型（會落 agy）或選雲端模型皆回 400
    assert client.post("/api/v1/jobs/job-priv-local/summarize").status_code == 400
    assert (
        client.post(
            "/api/v1/jobs/job-priv-local/summarize",
            json={"summary_llm": "profile:cloud_gpt"},
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/v1/jobs/job-priv-local/summarize",
            json={"summary_llm": "agy"},
        ).status_code
        == 400
    )
    # 無效 spec 回 400
    assert (
        client.post(
            "/api/v1/jobs/job-priv-local/summarize",
            json={"summary_llm": "profile:not_exist"},
        ).status_code
        == 400
    )

    # 全域設定切為 local-only 時，無 local_only 標記的任務同樣被阻擋雲端與空值
    cfg_path.write_text('privacy = "local-only"\n', encoding="utf-8")
    _create_done_job(j_url, jobs_base, "job-global-local", job_status="llm_done")
    assert client.post("/api/v1/jobs/job-global-local/summarize").status_code == 400
    assert (
        client.post(
            "/api/v1/jobs/job-global-local/summarize",
            json={"summary_llm": "claude"},
        ).status_code
        == 400
    )


def test_summarize_e2e_with_real_generate_meeting_summary_and_fake_openai_server(
    tmp_path: Path,
    _db_urls: tuple[str, str],
) -> None:
    """不 monkeypatch generate_meeting_summary，透過背景 ThreadingHTTPServer 假端點跑真實流程並寫入 _summary.md。"""
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from fastapi.testclient import TestClient
    from pipeline.review_api import create_app

    received_requests: list[dict[str, Any]] = []

    class _FakeOpenAIHandler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            raw_body = self.rfile.read(length).decode("utf-8")
            received_requests.append({
                "path": self.path,
                "body": json.loads(raw_body),
            })
            resp_payload = {
                "id": "chatcmpl-test-1",
                "object": "chat.completion",
                "choices": [
                    {
                        "index": 0,
                        "message": {
                            "role": "assistant",
                            "content": "# 會議總結\n\n## 重點結論\n- 確認導入本地端點整合測試",
                        },
                        "finish_reason": "stop",
                    }
                ],
            }
            encoded = json.dumps(resp_payload, ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), _FakeOpenAIHandler)
    port = server.server_address[1]
    srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
    srv_thread.start()

    try:
        cfg_path = tmp_path / "config.toml"
        cfg_path.write_text(
            'privacy = "local-only"\n'
            "[pipeline]\n"
            'summary_llm = "profile:fake_openai"\n'
            "docx = false\n\n"
            "[providers.fake_openai]\n"
            'kind = "openai-compat"\n'
            f'base_url = "http://127.0.0.1:{port}/v1"\n'
            'model = "qwen3-test-model"\n',
            encoding="utf-8",
        )

        jobs_base = tmp_path / "jobs"
        g_url, j_url = _db_urls
        transcript_path = _create_done_job(j_url, jobs_base, "job-real-sum", job_status="llm_done")

        app = create_app(
            glossary_url=g_url,
            jobs_db_url=j_url,
            config_path=cfg_path,
            jobs_base_dir=jobs_base,
            secrets_path=tmp_path / "secrets.toml",
            job_executor=lambda task: task(),
        )
        client = TestClient(app)

        resp = client.post("/api/v1/jobs/job-real-sum/summarize")
        assert resp.status_code == 202, resp.text
        assert resp.json() == {"job_id": "job-real-sum", "summary_status": "queued"}

        assert len(received_requests) == 1
        assert received_requests[0]["path"] == "/v1/chat/completions"
        assert received_requests[0]["body"]["model"] == "qwen3-test-model"
        assert "大家好" in received_requests[0]["body"]["messages"][-1]["content"]

        summary_file = transcript_path.with_name("meeting_summary.md")
        assert summary_file.is_file()
        content = summary_file.read_text(encoding="utf-8")
        assert "確認導入本地端點整合測試" in content

        job_after = client.get("/api/v1/jobs/job-real-sum").json()
        assert job_after["summary_status"] is None
        assert "summary" in job_after["available_files"]
        assert job_after["can_summarize"] is False
    finally:
        server.shutdown()
        server.server_close()


def test_summarize_legacy_partial_status_and_top_level_llm_fallbacks(
    tmp_path: Path,
    _db_urls: tuple[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """舊 CLI partial 狀態應正規化為 llm_done 並可補產；無 [pipeline] 時應依序退回頂層 summary_llm 與 llm。"""
    from fastapi.testclient import TestClient
    import pipeline.summarizer as summarizer_mod
    from pipeline.review_api import create_app

    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text(
        'privacy = "local-only"\n'
        'summary_llm = "profile:top_sum"\n'
        'llm = "profile:top_llm"\n\n'
        "[providers.top_sum]\n"
        'kind = "openai-compat"\n'
        'base_url = "http://localhost:1234/v1"\n'
        'model = "model-top-sum"\n\n'
        "[providers.top_llm]\n"
        'kind = "openai-compat"\n'
        'base_url = "http://localhost:1235/v1"\n'
        'model = "model-top-llm"\n',
        encoding="utf-8",
    )

    jobs_base = tmp_path / "jobs"
    g_url, j_url = _db_urls
    _create_done_job(j_url, jobs_base, "job-partial-1", job_status="partial")
    _create_done_job(j_url, jobs_base, "job-top-llm-1", job_status="done")

    used_models: list[str | None] = []

    def _fake_summary(t_path: Path, s_path: Path, agy_model=None, provider=None) -> bool:
        used_models.append(getattr(provider, "_model", None))
        s_path.write_text("# 補產總結\n", encoding="utf-8")
        return True

    monkeypatch.setattr(summarizer_mod, "generate_meeting_summary", _fake_summary)

    app = create_app(
        glossary_url=g_url,
        jobs_db_url=j_url,
        config_path=cfg_path,
        jobs_base_dir=jobs_base,
        secrets_path=tmp_path / "secrets.toml",
        job_executor=lambda task: task(),
    )
    client = TestClient(app)

    # 1. partial 狀態可補產，且優先使用頂層 summary_llm
    partial_job = client.get("/api/v1/jobs/job-partial-1").json()
    assert partial_job["job_status"] == "llm_done"
    assert partial_job["can_summarize"] is True
    assert client.post("/api/v1/jobs/job-partial-1/summarize").status_code == 202
    assert used_models[-1] == "model-top-sum"
    partial_after = client.get("/api/v1/jobs/job-partial-1").json()
    assert "summary" in partial_after["available_files"]

    # 2. 移除頂層 summary_llm，應退回頂層 llm
    cfg_path.write_text(
        'privacy = "local-only"\n'
        'llm = "profile:top_llm"\n\n'
        "[providers.top_llm]\n"
        'kind = "openai-compat"\n'
        'base_url = "http://localhost:1235/v1"\n'
        'model = "model-top-llm"\n',
        encoding="utf-8",
    )
    assert client.post("/api/v1/jobs/job-top-llm-1/summarize").status_code == 202
    assert used_models[-1] == "model-top-llm"


def test_append_job_warnings_deduplicates_and_preserves_other_fields(
    tmp_path: Path,
    _db_urls: tuple[str, str],
) -> None:
    """JobRepo.append_job_warnings 應去重複、忽略空字串且絕不更動 job_status／error_message／result_summary。"""
    from pipeline.glossary.repo import open_job_repo

    _, j_url = _db_urls
    j_repo = open_job_repo(j_url)
    try:
        j_repo.create_job("job-warn-1", audio_uri="a.m4a", job_status="llm_done")
        j_repo.update_job_finished(
            "job-warn-1",
            "llm_done",
            result_summary={"ok": True},
            warnings=["既有警告"],
            error_message=None,
        )
        j_repo.append_job_warnings("job-warn-1", ["", "   ", "既有警告", "新增警告 A", "新增警告 A", "新增警告 B"])
        row = j_repo.get_job("job-warn-1")
        assert row is not None
        assert json.loads(row["warnings"]) == ["既有警告", "新增警告 A", "新增警告 B"]
        assert row["job_status"] == "llm_done"
        assert row["error_message"] is None
        assert json.loads(row["result_summary"]) == {"ok": True}
    finally:
        j_repo.close()


def test_resummarize_force_creates_incremented_summary_and_updates_eligibility(
    tmp_path: Path,
    _db_urls: tuple[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """已有總結時：force=false 回 409；force=true 應保留舊檔並寫出遞增檔名，檔案端點回傳最新版，且反映 can_resummarize。"""
    import sys
    import threading
    import types
    from fastapi.testclient import TestClient
    import pipeline.summarizer as summarizer_mod
    from pipeline.review_api import create_app

    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text(
        'privacy = "local-only"\n'
        "[pipeline]\n"
        'summary_llm = "profile:local_qwen"\n'
        "docx = false\n\n"
        "[providers.local_qwen]\n"
        'kind = "openai-compat"\n'
        'base_url = "http://localhost:1234/v1"\n'
        'model = "qwen3-14b"\n',
        encoding="utf-8",
    )

    jobs_base = tmp_path / "jobs"
    g_url, j_url = _db_urls
    transcript_path = _create_done_job(
        j_url,
        jobs_base,
        "job-resum-1",
        job_status="human_reviewed",
        with_summary=True,
    )
    orig_summary_path = transcript_path.with_name("meeting_summary.md")
    assert orig_summary_path.read_text(encoding="utf-8") == "# 既有總結\n"

    # 建立其他狀態任務檢查 can_resummarize / resummarize_disabled_reason
    cli_dir = tmp_path / "cli_out"
    _create_done_job(j_url, jobs_base, "job-resum-cli", job_status="done", with_summary=True, transcript_dir=cli_dir)
    _create_done_job(j_url, jobs_base, "job-resum-notr", job_status="llm_done", with_transcript=False)
    _create_done_job(j_url, jobs_base, "job-resum-failed", job_status="failed")

    def _fake_summary(t_path: Path, s_path: Path, agy_model=None, provider=None) -> bool:
        s_path.write_text("# 第二版會議總結\n\n- 反映最新審閱定稿\n", encoding="utf-8")
        return True

    def _fake_convert_file(src: str, fmt: str, outputfile: str) -> None:
        assert fmt == "docx"
        Path(outputfile).write_bytes(b"NEW_DOCX")

    monkeypatch.setattr(summarizer_mod, "generate_meeting_summary", _fake_summary)
    monkeypatch.setitem(sys.modules, "pypandoc", types.SimpleNamespace(convert_file=_fake_convert_file))

    app = create_app(
        glossary_url=g_url,
        jobs_db_url=j_url,
        config_path=cfg_path,
        jobs_base_dir=jobs_base,
        secrets_path=tmp_path / "secrets.toml",
        job_executor=lambda task: task(),
    )
    client = TestClient(app)

    # 1. 已有總結的已完成/已審閱任務：can_summarize=False，但 can_resummarize=True
    before = client.get("/api/v1/jobs/job-resum-1").json()
    assert before["can_summarize"] is False
    assert before["summarize_disabled_reason"] is None
    assert before["can_resummarize"] is True
    assert before["resummarize_disabled_reason"] is None

    # 其他不可重產狀態
    cli_job = client.get("/api/v1/jobs/job-resum-cli").json()
    assert cli_job["can_resummarize"] is False
    assert cli_job["resummarize_disabled_reason"] == "外部 CLI 任務不支援透過網頁寫入檔案"

    notr_job = client.get("/api/v1/jobs/job-resum-notr").json()
    assert notr_job["can_resummarize"] is False
    assert "找不到逐字稿" in (notr_job["resummarize_disabled_reason"] or "")

    failed_job = client.get("/api/v1/jobs/job-resum-failed").json()
    assert failed_job["can_resummarize"] is False
    assert failed_job["resummarize_disabled_reason"]

    # 2. force=false 或省略 force 時，既有總結仍回 409
    assert client.post("/api/v1/jobs/job-resum-1/summarize").status_code == 409
    assert client.post("/api/v1/jobs/job-resum-1/summarize", json={"force": False}).status_code == 409

    # 3. force=true 且 docx=true：寫出遞增檔名，舊檔完全保留，保留 human_reviewed，GET /files/summary 回傳新版
    resp = client.post(
        "/api/v1/jobs/job-resum-1/summarize",
        json={"force": True, "docx": True},
    )
    assert resp.status_code == 202, resp.text
    assert resp.json() == {"job_id": "job-resum-1", "summary_status": "queued"}

    assert orig_summary_path.read_text(encoding="utf-8") == "# 既有總結\n"
    v1_summary = transcript_path.with_name("meeting_summary_1.md")
    v1_docx = transcript_path.with_name("meeting_summary_1.docx")
    assert v1_summary.is_file()
    assert v1_docx.is_file()

    after = client.get("/api/v1/jobs/job-resum-1").json()
    assert after["job_status"] == "human_reviewed"
    assert after["can_resummarize"] is True
    assert "summary" in after["available_files"]
    assert "summary_docx" in after["available_files"]

    file_resp = client.get("/api/v1/jobs/job-resum-1/files/summary")
    assert file_resp.status_code == 200
    assert "第二版會議總結" in file_resp.text

    # 4. 排隊／執行中時即使 force=true 也必須回 409 且 can_resummarize=False
    tasks: list[Any] = []
    entered = threading.Event()
    release = threading.Event()

    def _blocking_summary(t_path: Path, s_path: Path, agy_model=None, provider=None) -> bool:
        entered.set()
        release.wait(timeout=5)
        s_path.write_text("# 第三版\n", encoding="utf-8")
        return True

    monkeypatch.setattr(summarizer_mod, "generate_meeting_summary", _blocking_summary)

    queued_app = create_app(
        glossary_url=g_url,
        jobs_db_url=j_url,
        config_path=cfg_path,
        jobs_base_dir=jobs_base,
        secrets_path=tmp_path / "secrets.toml",
        job_executor=tasks.append,
    )
    q_client = TestClient(queued_app)
    r_q = q_client.post("/api/v1/jobs/job-resum-1/summarize", json={"force": True})
    assert r_q.status_code == 202

    q_job = q_client.get("/api/v1/jobs/job-resum-1").json()
    assert q_job["summary_status"] == "queued"
    assert q_job["can_resummarize"] is False
    assert q_job["resummarize_disabled_reason"]
    assert q_client.post("/api/v1/jobs/job-resum-1/summarize", json={"force": True}).status_code == 409

    t = threading.Thread(target=tasks[0])
    t.start()
    assert entered.wait(timeout=2)
    r_job = q_client.get("/api/v1/jobs/job-resum-1").json()
    assert r_job["summary_status"] == "running"
    assert r_job["can_resummarize"] is False
    assert q_client.post("/api/v1/jobs/job-resum-1/summarize", json={"force": True}).status_code == 409
    release.set()
    t.join(timeout=2)
    assert transcript_path.with_name("meeting_summary_2.md").is_file()


