"""審閱 API v2：補產會議總結持久化、雲端重試進度與手動停止（Ticket 03）測試。"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest


# ── Slice 1：DB Migration 006 與 JobRepo 持久化／重啟收束 ─────────────────


def test_migration_006_adds_nullable_summary_columns_and_preserves_existing_rows(
    tmp_path: Path,
) -> None:
    """006 migration 應新增 summary_status / summary_error / summary_updated_at 且不破壞既有資料。"""
    from pipeline.glossary.repo import open_job_repo

    db_path = tmp_path / "jobs.db"
    repo = open_job_repo(f"sqlite:///{db_path}")
    try:
        repo.create_job("legacy-job", audio_uri="a.m4a", job_status="llm_done")
        row = repo.get_job("legacy-job")
        assert row is not None
        assert "summary_status" in row
        assert "summary_error" in row
        assert "summary_updated_at" in row
        assert row["summary_status"] is None
        assert row["summary_error"] is None
        assert row["summary_updated_at"] is None
    finally:
        repo.close()

    conn = sqlite3.connect(str(db_path))
    cols = {r[1] for r in conn.execute("PRAGMA table_info(transcription_jobs)")}
    conn.close()
    assert {"summary_status", "summary_error", "summary_updated_at"}.issubset(cols)


def test_job_repo_summary_status_cancelling_stale_recovery_and_domain_active_count(
    tmp_path: Path,
) -> None:
    """JobRepo 支援 summary_status 更新、cancelling 標記、重啟收束與領域活躍計數。"""
    from pipeline.glossary.repo import open_job_repo

    repo = open_job_repo(f"sqlite:///{tmp_path / 'jobs.db'}")
    try:
        repo.create_job("j-queued", audio_uri="1.m4a", domain_tag="資安", job_status="queued")
        repo.create_job("j-running", audio_uri="2.m4a", domain_tag="資安", job_status="running")
        repo.create_job("j-cancelling", audio_uri="3.m4a", domain_tag="資安", job_status="running")
        repo.update_job_cancelling("j-cancelling")
        assert repo.get_job("j-cancelling")["job_status"] == "cancelling"

        repo.create_job("j-cancelled", audio_uri="4.m4a", domain_tag="資安", job_status="cancelled")

        # 已完成任務，各自有不同的 summary_status
        repo.create_job("j-sum-q", audio_uri="5.m4a", domain_tag="資安", job_status="llm_done")
        repo.update_summary_status("j-sum-q", "queued")

        repo.create_job("j-sum-r", audio_uri="6.m4a", domain_tag="資安", job_status="human_reviewed")
        repo.update_summary_status("j-sum-r", "running")

        repo.create_job("j-sum-c", audio_uri="7.m4a", domain_tag="資安", job_status="llm_done")
        repo.update_summary_status("j-sum-c", "cancelling")

        repo.create_job("j-sum-done-cancel", audio_uri="8.m4a", domain_tag="資安", job_status="llm_done")
        repo.update_summary_status("j-sum-done-cancel", "cancelled", "使用者已手動停止處理")

        # count_active_jobs_for_domain 納入 cancelling
        assert repo.count_active_jobs_for_domain("資安") == 6

        # mark_stale_jobs_failed 同時收束 job_status 與 summary_status 的 queued/running/cancelling
        affected = repo.mark_stale_jobs_failed("服務重啟中斷")
        assert affected == 6

        for jid in ("j-queued", "j-running", "j-cancelling"):
            row = repo.get_job(jid)
            assert row["job_status"] == "failed"
            assert row["error_message"] == "服務重啟中斷"

        # cancelled 保留不變
        assert repo.get_job("j-cancelled")["job_status"] == "cancelled"

        # summary_status 收束為 failed，父任務保持原完成狀態
        assert repo.get_job("j-sum-q")["job_status"] == "llm_done"
        assert repo.get_job("j-sum-q")["summary_status"] == "failed"
        assert repo.get_job("j-sum-q")["summary_error"] == "服務重啟中斷"
        assert repo.get_job("j-sum-q")["summary_updated_at"] is not None

        assert repo.get_job("j-sum-r")["job_status"] == "human_reviewed"
        assert repo.get_job("j-sum-r")["summary_status"] == "failed"
        assert repo.get_job("j-sum-r")["summary_error"] == "服務重啟中斷"

        assert repo.get_job("j-sum-c")["job_status"] == "llm_done"
        assert repo.get_job("j-sum-c")["summary_status"] == "failed"
        assert repo.get_job("j-sum-c")["summary_error"] == "服務重啟中斷"

        # 已停止的 summary_status 保留
        row_sc = repo.get_job("j-sum-done-cancel")
        assert row_sc["job_status"] == "llm_done"
        assert row_sc["summary_status"] == "cancelled"
        assert row_sc["summary_error"] == "使用者已手動停止處理"

        assert repo.count_active_jobs_for_domain("資安") == 0
    finally:
        repo.close()


# ── Slice 2：補產總結持久化、重試進度、取消端點與 Q18 競態保護 ─────────────


def _seed_done_job(
    j_url: str,
    jobs_base: Path,
    job_id: str,
    *,
    stem: str = "meeting",
    job_status: str = "llm_done",
    with_summary: bool = False,
    summary_text: str = "# 舊版總結\n",
) -> Path:
    from pipeline.glossary.repo import open_job_repo

    out_dir = jobs_base / job_id
    out_dir.mkdir(parents=True, exist_ok=True)
    transcript_path = out_dir / f"{stem}_transcript.md"
    transcript_path.write_text(
        "# 會議逐字稿\n\n**[00:00:00,000 - 00:00:05,000] [SPEAKER_00]**\n大家好\n",
        encoding="utf-8",
    )
    if with_summary:
        (out_dir / f"{stem}_summary.md").write_text(summary_text, encoding="utf-8")

    repo = open_job_repo(j_url)
    try:
        repo.create_job(
            job_id,
            audio_uri=f"{stem}.m4a",
            domain_tag="資安",
            transcript_path=str(transcript_path),
            job_status=job_status,
            output_stem=stem,
            request_params='{"local_only": false}',
        )
    finally:
        repo.close()
    return transcript_path


def _setup_dbs(tmp_path: Path) -> tuple[str, str]:
    from pipeline.glossary.repo import open_glossary_repo, open_job_repo

    g_url = f"sqlite:///{tmp_path / 'glossary.db'}"
    j_url = f"sqlite:///{tmp_path / 'jobs.db'}"
    open_glossary_repo(g_url).close()
    open_job_repo(j_url).close()
    return g_url, j_url


def test_startup_recovery_marks_stale_summary_tasks_failed_and_preserves_cancelled(
    tmp_path: Path,
) -> None:
    """服務重啟時，queued/running/cancelling 總結收束為 failed（服務重啟中斷），保留 cancelled 與既有檔案。"""
    from fastapi.testclient import TestClient
    from pipeline.glossary.repo import open_job_repo
    from pipeline.review_api import create_app

    g_url, j_url = _setup_dbs(tmp_path)
    jobs_base = tmp_path / "jobs"
    t_running = _seed_done_job(j_url, jobs_base, "sum-stale-run", with_summary=True, summary_text="# 舊版保留\n")
    _seed_done_job(j_url, jobs_base, "sum-stale-q")
    _seed_done_job(j_url, jobs_base, "sum-stale-cing")
    _seed_done_job(j_url, jobs_base, "sum-cancelled", job_status="human_reviewed")

    repo = open_job_repo(j_url)
    try:
        repo.update_summary_status("sum-stale-run", "running")
        repo.update_summary_status("sum-stale-q", "queued")
        repo.update_summary_status("sum-stale-cing", "cancelling")
        repo.update_summary_status("sum-cancelled", "cancelled", "使用者已手動停止處理")
    finally:
        repo.close()

    cfg = tmp_path / "config.toml"
    cfg.write_text('privacy = "allow-cloud"\n', encoding="utf-8")

    app = create_app(
        glossary_url=g_url,
        jobs_db_url=j_url,
        config_path=cfg,
        jobs_base_dir=jobs_base,
        secrets_path=tmp_path / "secrets.toml",
    )
    with TestClient(app) as client:
        for jid in ("sum-stale-run", "sum-stale-q", "sum-stale-cing"):
            body = client.get(f"/api/v1/jobs/{jid}").json()
            assert body["job_status"] == "llm_done"
            assert body["summary_status"] == "failed"
            assert body["summary_error"] == "服務重啟中斷"
            assert body["summary_updated_at"] is not None

        assert t_running.with_name("meeting_summary.md").read_text(encoding="utf-8") == "# 舊版保留\n"

        cancelled_body = client.get("/api/v1/jobs/sum-cancelled").json()
        assert cancelled_body["job_status"] == "human_reviewed"
        assert cancelled_body["summary_status"] == "cancelled"
        assert cancelled_body["summary_error"] == "使用者已手動停止處理"
        assert cancelled_body["can_summarize"] is True


def test_summarize_cloud_retry_progress_second_success_and_all_fail_without_leaking_key(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """雲端 Summary 重試應即時更新 summary_retry_info、第 2 次成功，且全失敗保留父狀態並不含金鑰。"""
    import json
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    from fastapi.testclient import TestClient

    import pipeline.llm.retry as retry_mod
    from pipeline.llm.retry import RetryPolicy
    from pipeline.review_api import create_app

    monkeypatch.setattr(
        retry_mod,
        "SUMMARY_RETRY_POLICY",
        RetryPolicy(timeout_sec=1.0, max_attempts=3, backoff_sec=(0.25, 0.25)),
    )
    monkeypatch.setenv("TEST_CLOUD_SECRET_KEY", "sk-super-secret-do-not-leak")

    attempt_gate = threading.Event()
    release_second = threading.Event()
    state = {"calls": 0, "mode": "retry_succeed"}

    class _Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            _ = self.rfile.read(length)
            state["calls"] += 1
            call_no = state["calls"]

            if state["mode"] == "retry_succeed" and call_no >= 2:
                attempt_gate.set()
                release_second.wait(timeout=3.0)
                payload = json.dumps(
                    {
                        "id": "chatcmpl-ok",
                        "choices": [{"index": 0, "message": {"role": "assistant", "content": "# 重試成功總結"}}],
                    },
                    ensure_ascii=False,
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
                return

            err_body = json.dumps({"error": {"message": "服務暫時忙碌"}}).encode("utf-8")
            self.send_response(503)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(err_body)))
            self.end_headers()
            self.wfile.write(err_body)

        def log_message(self, format: str, *args) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_address[1]
    srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
    srv_thread.start()

    try:
        g_url, j_url = _setup_dbs(tmp_path)
        jobs_base = tmp_path / "jobs"
        t_ok = _seed_done_job(j_url, jobs_base, "job-retry-ok")
        t_fail = _seed_done_job(j_url, jobs_base, "job-retry-fail", with_summary=True, summary_text="# 舊版總結\n")

        cfg = tmp_path / "config.toml"
        cfg.write_text(
            'privacy = "allow-cloud"\n'
            "[pipeline]\n"
            'summary_llm = "profile:cloud_sim"\n\n'
            "[providers.cloud_sim]\n"
            'kind = "openai-compat"\n'
            f'base_url = "http://127.0.0.1:{port}/v1"\n'
            'model = "kimi-sim"\n'
            'api_key_env = "TEST_CLOUD_SECRET_KEY"\n'
            'locality = "cloud"\n',
            encoding="utf-8",
        )

        app = create_app(
            glossary_url=g_url,
            jobs_db_url=j_url,
            config_path=cfg,
            jobs_base_dir=jobs_base,
            secrets_path=tmp_path / "secrets.toml",
        )
        with TestClient(app) as client:
            # 1. 第 1 次 503 → 退避 → 第 2 次成功
            r1 = client.post("/api/v1/jobs/job-retry-ok/summarize")
            assert r1.status_code == 202

            assert attempt_gate.wait(timeout=3.0)
            mid = client.get("/api/v1/jobs/job-retry-ok").json()
            assert mid["summary_status"] == "running"
            assert mid["summary_retry_info"] is not None
            assert mid["summary_retry_info"]["attempt"] == 2
            assert mid["summary_retry_info"]["max_attempts"] == 3
            assert mid["summary_retry_info"]["last_error"]
            assert "sk-super-secret-do-not-leak" not in json.dumps(mid)

            release_second.set()

            done_body = None
            for _ in range(50):
                cur = client.get("/api/v1/jobs/job-retry-ok").json()
                if cur["summary_status"] is None:
                    done_body = cur
                    break
                threading.Event().wait(0.05)

            assert done_body is not None
            assert done_body["summary_retry_info"] is None
            assert "summary" in done_body["available_files"]
            assert "重試成功總結" in t_ok.with_name("meeting_summary.md").read_text(encoding="utf-8")

            # 2. 3 次全部 503 → summary_status = failed，父狀態與舊版總結保留，且不含金鑰
            state["calls"] = 0
            state["mode"] = "all_fail"
            r2 = client.post("/api/v1/jobs/job-retry-fail/summarize", json={"force": True})
            assert r2.status_code == 202

            fail_body = None
            for _ in range(60):
                cur = client.get("/api/v1/jobs/job-retry-fail").json()
                if cur["summary_status"] == "failed":
                    fail_body = cur
                    break
                threading.Event().wait(0.05)

            assert fail_body is not None
            assert state["calls"] == 3
            assert fail_body["job_status"] == "llm_done"
            assert fail_body["summary_retry_info"] is None
            assert "3/3" in (fail_body["summary_error"] or "")
            assert "sk-super-secret-do-not-leak" not in (fail_body["summary_error"] or "")
            assert t_fail.with_name("meeting_summary.md").read_text(encoding="utf-8") == "# 舊版總結\n"
            assert not t_fail.with_name("meeting_summary_1.md").exists()
    finally:
        release_second.set()
        server.shutdown()
        server.server_close()


def test_summarize_cancel_queued_skips_provider_and_running_aborts_http_within_2s(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """排隊中取消不啟動 Provider；執行中取消應在 2 秒內中止 HTTP、放行佇列並保留舊檔與禁刪保護。"""
    import json
    import threading
    import time
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    from fastapi.testclient import TestClient

    import pipeline.llm.retry as retry_mod
    from pipeline.llm.retry import RetryPolicy
    from pipeline.review_api import create_app

    monkeypatch.setattr(
        retry_mod,
        "SUMMARY_RETRY_POLICY",
        RetryPolicy(timeout_sec=30.0, max_attempts=3, backoff_sec=(5.0, 15.0)),
    )

    entered_first = threading.Event()
    release_hang = threading.Event()
    calls_by_prompt: list[str] = []

    class _Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length).decode("utf-8")
            body = json.loads(raw)
            user_msg = body["messages"][-1]["content"]
            if "標記一" in user_msg:
                calls_by_prompt.append("job-1")
                entered_first.set()
                release_hang.wait(timeout=15.0)
                return
            if "標記二" in user_msg:
                calls_by_prompt.append("job-2-should-never-run")
                return
            calls_by_prompt.append("job-3")
            payload = json.dumps(
                {"choices": [{"index": 0, "message": {"role": "assistant", "content": "# 第三個總結"}}]},
                ensure_ascii=False,
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, format: str, *args) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_address[1]
    srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
    srv_thread.start()

    try:
        g_url, j_url = _setup_dbs(tmp_path)
        jobs_base = tmp_path / "jobs"
        t1 = _seed_done_job(j_url, jobs_base, "job-run-1", with_summary=True, summary_text="# 舊版保留\n")
        t1.write_text("# 逐字稿\n**[00:00:00,000 - 00:00:01,000]** 標記一\n", encoding="utf-8")
        t2 = _seed_done_job(j_url, jobs_base, "job-q-2")
        t2.write_text("# 逐字稿\n**[00:00:00,000 - 00:00:01,000]** 標記二\n", encoding="utf-8")
        t3 = _seed_done_job(j_url, jobs_base, "job-q-3")
        t3.write_text("# 逐字稿\n**[00:00:00,000 - 00:00:01,000]** 標記三\n", encoding="utf-8")

        cfg = tmp_path / "config.toml"
        cfg.write_text(
            'privacy = "allow-cloud"\n'
            "[pipeline]\n"
            'summary_llm = "profile:cloud_sim"\n\n'
            "[providers.cloud_sim]\n"
            'kind = "openai-compat"\n'
            f'base_url = "http://127.0.0.1:{port}/v1"\n'
            'model = "kimi-sim"\n'
            'locality = "cloud"\n',
            encoding="utf-8",
        )

        app = create_app(
            glossary_url=g_url,
            jobs_db_url=j_url,
            config_path=cfg,
            jobs_base_dir=jobs_base,
            secrets_path=tmp_path / "secrets.toml",
        )
        with TestClient(app) as client:
            assert client.post("/api/v1/jobs/job-run-1/summarize", json={"force": True}).status_code == 202
            assert entered_first.wait(timeout=3.0)

            assert client.post("/api/v1/jobs/job-q-2/summarize").status_code == 202
            assert client.post("/api/v1/jobs/job-q-3/summarize").status_code == 202

            # 1. 取消排隊中的 job-q-2：立即變 cancelled 並移出佇列
            c2 = client.post("/api/v1/jobs/job-q-2/summarize/cancel")
            assert c2.status_code == 202
            assert c2.json() == {"job_id": "job-q-2", "summary_status": "cancelled"}
            j2 = client.get("/api/v1/jobs/job-q-2").json()
            assert j2["summary_status"] == "cancelled"
            assert j2["summary_queue_position"] is None
            assert j2["can_summarize"] is True

            # 2. 取消執行中的 job-run-1：回 202 cancelling，2 秒內中止 HTTP 並放行佇列
            t_start = time.monotonic()
            c1 = client.post("/api/v1/jobs/job-run-1/summarize/cancel")
            assert c1.status_code == 202
            assert c1.json() == {"job_id": "job-run-1", "summary_status": "cancelling"}

            # 等待 job-run-1 收束為 cancelled 且 job-q-3 完成，總耗時須 <= 2 秒
            j1_done = None
            j3_done = None
            while time.monotonic() - t_start < 2.0:
                j1_cur = client.get("/api/v1/jobs/job-run-1").json()
                j3_cur = client.get("/api/v1/jobs/job-q-3").json()
                if j1_cur["summary_status"] == "cancelled" and j3_cur["summary_status"] is None and "summary" in j3_cur["available_files"]:
                    j1_done = j1_cur
                    j3_done = j3_cur
                    break
                threading.Event().wait(0.03)

            assert j1_done is not None, "job-run-1 未於 2 秒內收束為 cancelled"
            assert j3_done is not None, "job-q-3 未於 2 秒內接續執行完成"
            assert j1_done["job_status"] == "llm_done"
            assert j1_done["can_resummarize"] is True
            assert t1.with_name("meeting_summary.md").read_text(encoding="utf-8") == "# 舊版保留\n"
            assert not t1.with_name("meeting_summary_1.md").exists()
            assert not t1.with_name("meeting_summary_1.md.tmp").exists()
            assert "job-2-should-never-run" not in calls_by_prompt
            assert "第三個總結" in t3.with_name("meeting_summary.md").read_text(encoding="utf-8")
    finally:
        release_hang.set()
        server.shutdown()
        server.server_close()


def test_summarize_cancelling_blocks_delete_and_duplicate_summarize_with_409(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """處於 cancelling 期間時，刪除、批次刪除與重複補產皆回傳 409。"""
    import threading
    from fastapi.testclient import TestClient

    import pipeline.summarizer as summarizer_mod
    from pipeline.review_api import create_app

    g_url, j_url = _setup_dbs(tmp_path)
    jobs_base = tmp_path / "jobs"
    _seed_done_job(j_url, jobs_base, "job-cing-guard")

    cfg = tmp_path / "config.toml"
    cfg.write_text(
        'privacy = "local-only"\n'
        "[pipeline]\n"
        'summary_llm = "profile:local_qwen"\n\n'
        "[providers.local_qwen]\n"
        'kind = "openai-compat"\n'
        'base_url = "http://localhost:1234/v1"\n'
        'model = "qwen3-14b"\n',
        encoding="utf-8",
    )

    entered = threading.Event()
    release = threading.Event()

    def _blocking_summary(t_path: Path, s_path: Path, agy_model=None, provider=None) -> bool:
        entered.set()
        release.wait(timeout=5.0)
        return False

    monkeypatch.setattr(summarizer_mod, "generate_meeting_summary", _blocking_summary)

    app = create_app(
        glossary_url=g_url,
        jobs_db_url=j_url,
        config_path=cfg,
        jobs_base_dir=jobs_base,
        secrets_path=tmp_path / "secrets.toml",
    )
    with TestClient(app) as client:
        assert client.post("/api/v1/jobs/job-cing-guard/summarize").status_code == 202
        assert entered.wait(timeout=3.0)

        try:
            c_resp = client.post("/api/v1/jobs/job-cing-guard/summarize/cancel")
            assert c_resp.status_code == 202
            assert c_resp.json()["summary_status"] == "cancelling"

            # cancelling 期間重覆呼叫 cancel 冪等回 202
            c_dup = client.post("/api/v1/jobs/job-cing-guard/summarize/cancel")
            assert c_dup.status_code == 202
            assert c_dup.json()["summary_status"] == "cancelling"

            assert client.delete("/api/v1/jobs/job-cing-guard").status_code == 409
            batch_resp = client.post("/api/v1/jobs/batch-delete", json={"job_ids": ["job-cing-guard"]})
            assert batch_resp.status_code == 200
            assert batch_resp.json()["deleted_ids"] == []
            assert len(batch_resp.json()["skipped"]) == 1
            assert client.post("/api/v1/jobs/job-cing-guard/summarize").status_code == 409
        finally:
            release.set()

        for _ in range(50):
            if client.get("/api/v1/jobs/job-cing-guard").json()["summary_status"] == "cancelled":
                break
            threading.Event().wait(0.02)
        assert client.get("/api/v1/jobs/job-cing-guard").json()["summary_status"] == "cancelled"


def test_summarize_q18_commit_race_and_late_response_never_writes_files(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Q18：已進入不可逆提交點後取消回 409「會議總結已完成」；取消後遲到回應絕不寫 .tmp/.md/.docx；404 不存在。"""
    import json
    import sys
    import threading
    import types
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    from fastapi.testclient import TestClient

    from pipeline.review_api import create_app

    g_url, j_url = _setup_dbs(tmp_path)
    jobs_base = tmp_path / "jobs"
    t_commit = _seed_done_job(j_url, jobs_base, "job-committed")
    t_late = _seed_done_job(j_url, jobs_base, "job-late")

    entered_docx = threading.Event()
    release_docx = threading.Event()
    late_gate = threading.Event()

    class _Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length).decode("utf-8")
            body = json.loads(raw)
            user_msg = body["messages"][-1]["content"]
            if "遲到標記" in user_msg:
                late_gate.wait(timeout=5.0)
            payload = json.dumps(
                {"choices": [{"index": 0, "message": {"role": "assistant", "content": "# 已提交總結"}}]},
                ensure_ascii=False,
            ).encode("utf-8")
            try:
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
            except OSError:
                pass

        def log_message(self, format: str, *args) -> None:
            return

    def _blocking_docx(src: str, fmt: str, outputfile: str) -> None:
        entered_docx.set()
        release_docx.wait(timeout=5.0)
        Path(outputfile).write_bytes(b"DOCX_OK")

    monkeypatch.setitem(sys.modules, "pypandoc", types.SimpleNamespace(convert_file=_blocking_docx))

    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_address[1]
    srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
    srv_thread.start()

    try:
        t_late.write_text("# 逐字稿\n**[00:00:00,000 - 00:00:01,000]** 遲到標記\n", encoding="utf-8")
        cfg = tmp_path / "config.toml"
        cfg.write_text(
            'privacy = "allow-cloud"\n'
            "[pipeline]\n"
            'summary_llm = "profile:cloud_sim"\n'
            "docx = true\n\n"
            "[providers.cloud_sim]\n"
            'kind = "openai-compat"\n'
            f'base_url = "http://127.0.0.1:{port}/v1"\n'
            'model = "kimi-sim"\n'
            'locality = "cloud"\n',
            encoding="utf-8",
        )

        app = create_app(
            glossary_url=g_url,
            jobs_db_url=j_url,
            config_path=cfg,
            jobs_base_dir=jobs_base,
            secrets_path=tmp_path / "secrets.toml",
        )
        with TestClient(app) as client:
            assert client.post("/api/v1/jobs/no-such-job/summarize/cancel").status_code == 404

            # 1. 已過 before_commit 進入 docx 轉換時取消 → 409「會議總結已完成」
            assert client.post("/api/v1/jobs/job-committed/summarize", json={"docx": True}).status_code == 202
            assert entered_docx.wait(timeout=3.0)
            try:
                c_late = client.post("/api/v1/jobs/job-committed/summarize/cancel")
                assert c_late.status_code == 409
                assert "會議總結已完成" in c_late.json()["detail"]
            finally:
                release_docx.set()

            for _ in range(50):
                st = client.get("/api/v1/jobs/job-committed").json()
                if st["summary_status"] is None and "summary_docx" in st["available_files"]:
                    break
                threading.Event().wait(0.02)
            assert t_commit.with_name("meeting_summary.md").is_file()
            assert t_commit.with_name("meeting_summary.docx").is_file()
            assert client.post("/api/v1/jobs/job-committed/summarize/cancel").status_code == 409

            # 2. 取消後遲到回應不寫 .tmp / .md / .docx
            assert client.post("/api/v1/jobs/job-late/summarize", json={"docx": True}).status_code == 202
            threading.Event().wait(0.1)
            assert client.post("/api/v1/jobs/job-late/summarize/cancel").status_code == 202
            late_gate.set()

            for _ in range(50):
                if client.get("/api/v1/jobs/job-late").json()["summary_status"] == "cancelled":
                    break
                threading.Event().wait(0.02)

            assert client.get("/api/v1/jobs/job-late").json()["summary_status"] == "cancelled"
            assert not t_late.with_name("meeting_summary.md").exists()
            assert not t_late.with_name("meeting_summary.md.tmp").exists()
            assert not t_late.with_name("meeting_summary.docx").exists()
    finally:
        release_docx.set()
        late_gate.set()
        server.shutdown()
        server.server_close()


def test_summarize_cancel_during_backoff_aborts_immediately_without_second_attempt(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """退避等待（5 秒）期間按下停止，應立即結束等待、不送第 2 次請求並於 2 秒內收束為 cancelled。"""
    import json
    import threading
    import time
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    from fastapi.testclient import TestClient

    import pipeline.llm.retry as retry_mod
    from pipeline.llm.retry import RetryPolicy
    from pipeline.review_api import create_app

    monkeypatch.setattr(
        retry_mod,
        "SUMMARY_RETRY_POLICY",
        RetryPolicy(timeout_sec=5.0, max_attempts=3, backoff_sec=(5.0, 15.0)),
    )

    calls = {"count": 0}
    first_failed = threading.Event()

    class _Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            _ = self.rfile.read(length)
            calls["count"] += 1
            err_body = json.dumps({"error": {"message": "暫時錯誤"}}).encode("utf-8")
            self.send_response(503)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(err_body)))
            self.end_headers()
            self.wfile.write(err_body)
            first_failed.set()

        def log_message(self, format: str, *args) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_address[1]
    srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
    srv_thread.start()

    try:
        g_url, j_url = _setup_dbs(tmp_path)
        jobs_base = tmp_path / "jobs"
        _seed_done_job(j_url, jobs_base, "job-backoff-cancel")

        cfg = tmp_path / "config.toml"
        cfg.write_text(
            'privacy = "allow-cloud"\n'
            "[pipeline]\n"
            'summary_llm = "profile:cloud_sim"\n\n'
            "[providers.cloud_sim]\n"
            'kind = "openai-compat"\n'
            f'base_url = "http://127.0.0.1:{port}/v1"\n'
            'model = "kimi-sim"\n'
            'locality = "cloud"\n',
            encoding="utf-8",
        )

        app = create_app(
            glossary_url=g_url,
            jobs_db_url=j_url,
            config_path=cfg,
            jobs_base_dir=jobs_base,
            secrets_path=tmp_path / "secrets.toml",
        )
        with TestClient(app) as client:
            assert client.post("/api/v1/jobs/job-backoff-cancel/summarize").status_code == 202
            assert first_failed.wait(timeout=3.0)

            # 等待進入 backoff 狀態（retry_in_sec > 0）
            entered_backoff = False
            for _ in range(50):
                st = client.get("/api/v1/jobs/job-backoff-cancel").json()
                ri = st.get("summary_retry_info")
                if ri and ri.get("retry_in_sec"):
                    entered_backoff = True
                    break
                threading.Event().wait(0.02)
            assert entered_backoff

            t0 = time.monotonic()
            c_resp = client.post("/api/v1/jobs/job-backoff-cancel/summarize/cancel")
            assert c_resp.status_code == 202

            done = False
            while time.monotonic() - t0 < 2.0:
                if client.get("/api/v1/jobs/job-backoff-cancel").json()["summary_status"] == "cancelled":
                    done = True
                    break
                threading.Event().wait(0.02)

            assert done, "backoff 期間停止未於 2 秒內收束為 cancelled"
            assert calls["count"] == 1
    finally:
        server.shutdown()
        server.server_close()


# ── Slice 3（Ticket 04）：主管線建單／重跑取消、Q17/Q19/Q18 與重啟收束 ─────


def _minimal_raw_asr_payload(marker: str = "我們確認") -> bytes:
    import json

    return json.dumps(
        {
            "schema_version": 1,
            "recording": "meeting.m4a",
            "language": "zh",
            "diarization_backend": "nemotron3",
            "asr_prompts_ref": {},
            "engines": {"cohere": {"model": "cohere", "runtime": "mlx", "seconds": 1.0}},
            "segments": [
                {
                    "segment_id": 1,
                    "start": 0.0,
                    "end": 3.0,
                    "speaker": "SPEAKER_00",
                    "results": {
                        "cohere": {
                            "text": marker,
                            "words": [
                                {"word": marker, "start": 0.2, "end": 1.6},
                            ],
                            "error": None,
                        }
                    },
                }
            ],
        },
        ensure_ascii=False,
    ).encode("utf-8")


def test_startup_recovery_marks_stale_main_jobs_failed_and_preserves_cancelled(
    tmp_path: Path,
) -> None:
    """服務重啟時，queued/running/cancelling 主任務收束為 failed（服務重啟中斷），保留 cancelled。"""
    from fastapi.testclient import TestClient
    from pipeline.glossary.repo import open_job_repo
    from pipeline.review_api import create_app

    g_url, j_url = _setup_dbs(tmp_path)
    jobs_base = tmp_path / "jobs"
    repo = open_job_repo(j_url)
    try:
        repo.create_job("main-q", audio_uri="q.m4a", domain_tag="資安", job_status="queued")
        repo.create_job("main-r", audio_uri="r.m4a", domain_tag="資安", job_status="running")
        repo.create_job("main-cing", audio_uri="c.m4a", domain_tag="資安", job_status="running")
        repo.update_job_cancelling("main-cing")
        repo.create_job("main-cancelled", audio_uri="x.m4a", domain_tag="資安", job_status="cancelled")
    finally:
        repo.close()

    cfg = tmp_path / "config.toml"
    cfg.write_text('privacy = "allow-cloud"\n', encoding="utf-8")

    app = create_app(
        glossary_url=g_url,
        jobs_db_url=j_url,
        config_path=cfg,
        jobs_base_dir=jobs_base,
        secrets_path=tmp_path / "secrets.toml",
    )
    with TestClient(app) as client:
        for jid in ("main-q", "main-r", "main-cing"):
            body = client.get(f"/api/v1/jobs/{jid}").json()
            assert body["job_status"] == "failed"
            assert body["error_message"] == "服務重啟中斷"

        cancelled_body = client.get("/api/v1/jobs/main-cancelled").json()
        assert cancelled_body["job_status"] == "cancelled"


def test_main_job_cancel_queued_running_retry_info_cancelling_guards_and_rerun_delete(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """主任務排隊取消不啟動模型；執行中顯示 retry_info、2 秒內放行佇列、cancelling 期間 409 保護，cancelled 後允許重跑與刪除。"""
    import json as _json
    import threading
    import time
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    from fastapi.testclient import TestClient

    import pipeline.llm.retry as retry_mod
    from pipeline.llm.retry import RetryPolicy
    from pipeline.review_api import create_app

    monkeypatch.setattr(
        retry_mod,
        "CORRECTION_RETRY_POLICY",
        RetryPolicy(timeout_sec=30.0, max_attempts=2, backoff_sec=(0.3,)),
    )
    monkeypatch.setattr("pipeline.fusion.CORRECTION_RETRY_POLICY", RetryPolicy(timeout_sec=30.0, max_attempts=2, backoff_sec=(0.3,)), raising=False)
    monkeypatch.setenv("TEST_MAIN_CLOUD_KEY", "sk-main-secret-never-leak")

    entered_first = threading.Event()
    release_first = threading.Event()
    calls_by_tag: list[str] = []

    class _Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length).decode("utf-8")
            body = _json.loads(raw)
            msg = "\n".join(str(m.get("content", "")) for m in body.get("messages", []))
            if "標記二" in msg:
                calls_by_tag.append("job-2-should-never-run")
                return
            if "標記一" in msg:
                calls_by_tag.append("job-1")
                if calls_by_tag.count("job-1") == 1:
                    err = _json.dumps({"error": {"message": "上游忙碌"}}).encode("utf-8")
                    self.send_response(503)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(err)))
                    self.end_headers()
                    self.wfile.write(err)
                    return
                entered_first.set()
                release_first.wait(timeout=15.0)
                return

            calls_by_tag.append("job-3")
            content = _json.dumps(
                {"segments": [{"segment_id": 1, "corrected_text": "第三筆校正完成", "applied_corrections": []}]},
                ensure_ascii=False,
            )
            payload = _json.dumps(
                {"choices": [{"index": 0, "message": {"role": "assistant", "content": content}}]},
                ensure_ascii=False,
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, format: str, *args) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()

    try:
        g_url, j_url = _setup_dbs(tmp_path)
        jobs_base = tmp_path / "jobs"
        _seed_done_job(j_url, jobs_base, "done-parent")
        # 給 done-parent 寫一份 raw_asr.json 供 rerun from_fusion 用
        raw_parent = jobs_base / "done-parent" / "raw_asr.json"
        raw_parent.write_bytes(_minimal_raw_asr_payload("標記三"))
        from pipeline.glossary.repo import open_job_repo
        jr = open_job_repo(j_url)
        try:
            jr.update_job_raw_asr_path("done-parent", str(raw_parent))
        finally:
            jr.close()

        cfg = tmp_path / "config.toml"
        cfg.write_text(
            'privacy = "allow-cloud"\n'
            "[pipeline]\n"
            'correction_llm = "profile:cloud_sim"\n'
            'summary_llm = "profile:cloud_sim"\n\n'
            "[providers.cloud_sim]\n"
            'kind = "openai-compat"\n'
            f'base_url = "http://127.0.0.1:{port}/v1"\n'
            'model = "kimi-sim"\n'
            'api_key_env = "TEST_MAIN_CLOUD_KEY"\n'
            'locality = "cloud"\n',
            encoding="utf-8",
        )

        app = create_app(
            glossary_url=g_url,
            jobs_db_url=j_url,
            config_path=cfg,
            jobs_base_dir=jobs_base,
            secrets_path=tmp_path / "secrets.toml",
        )
        with TestClient(app) as client:
            assert client.post("/api/v1/jobs/no-such-job/cancel").status_code == 404
            c_done = client.post("/api/v1/jobs/done-parent/cancel")
            assert c_done.status_code == 409
            assert "已完成" in c_done.json()["detail"]

            # 送第 1 筆（第 1 次 503 → 退避 → 第 2 次卡住）
            r1 = client.post(
                "/api/v1/jobs",
                files={"raw_asr": ("m1.json", _minimal_raw_asr_payload("標記一"), "application/json")},
                data={"no_summary": "true"},
            )
            assert r1.status_code == 202
            jid1 = r1.json()["job_id"]

            assert entered_first.wait(timeout=4.0)
            mid1 = client.get(f"/api/v1/jobs/{jid1}").json()
            assert mid1["job_status"] == "running"
            assert mid1["retry_info"] is not None
            assert mid1["retry_info"]["attempt"] == 2
            assert mid1["retry_info"]["max_attempts"] == 2
            assert "sk-main-secret-never-leak" not in _json.dumps(mid1)

            # 送第 2 筆（排隊中）與第 3 筆（rerun from_fusion 排隊中）
            r2 = client.post(
                "/api/v1/jobs",
                files={"raw_asr": ("m2.json", _minimal_raw_asr_payload("標記二"), "application/json")},
                data={"no_summary": "true"},
            )
            assert r2.status_code == 202
            jid2 = r2.json()["job_id"]

            r3 = client.post(
                "/api/v1/jobs/done-parent/rerun",
                json={"stage": "from_fusion", "no_summary": True},
            )
            assert r3.status_code == 202
            jid3 = r3.json()["job_id"]

            # 取消排隊中的 jid2 → 202 cancelled，不進模型，再次取消 409
            c2 = client.post(f"/api/v1/jobs/{jid2}/cancel")
            assert c2.status_code == 202
            assert c2.json() == {"job_id": jid2, "job_status": "cancelled"}
            assert client.get(f"/api/v1/jobs/{jid2}").json()["job_status"] == "cancelled"
            assert client.post(f"/api/v1/jobs/{jid2}/cancel").status_code == 409

            # 取消執行中的 jid1 → 202 cancelling
            t0 = time.monotonic()
            c1 = client.post(f"/api/v1/jobs/{jid1}/cancel")
            assert c1.status_code == 202
            assert c1.json() == {"job_id": jid1, "job_status": "cancelling"}
            # 若此時尚未收束為 cancelled 則冪等回 202；若已收束為 cancelled 則回 409
            c1_dup = client.post(f"/api/v1/jobs/{jid1}/cancel")
            assert c1_dup.status_code in (202, 409)

            # cancelling 期間若仍在收尾（先檢查或同步路徑）保護 409
            # 等待 2 秒內 jid1 收束為 cancelled、jid3 放行並完成為 llm_done
            j1_done = None
            j3_done = None
            while time.monotonic() - t0 < 2.0:
                s1 = client.get(f"/api/v1/jobs/{jid1}").json()
                s3 = client.get(f"/api/v1/jobs/{jid3}").json()
                if s1["job_status"] == "cancelled" and s3["job_status"] == "llm_done":
                    j1_done = s1
                    j3_done = s3
                    break
                threading.Event().wait(0.03)

            assert j1_done is not None, "jid1 未於 2 秒內收束為 cancelled"
            assert j3_done is not None, "jid3 未於 2 秒內接續執行完成"
            assert "job-2-should-never-run" not in calls_by_tag
            assert not (jobs_base / jid1 / "meeting.srt").exists()

            # cancelled 任務允許明確重跑與刪除
            r_again = client.post(f"/api/v1/jobs/{jid1}/rerun", json={"stage": "from_fusion", "no_summary": True})
            assert r_again.status_code == 202
            # 等待 r_again 跑完後可刪 jid1
            assert client.delete(f"/api/v1/jobs/{jid1}").status_code == 200
            assert client.delete(f"/api/v1/jobs/{jid2}").status_code == 200
    finally:
        release_first.set()
        server.shutdown()
        server.server_close()


def test_main_job_cancelling_blocks_delete_rerun_and_summarize_with_409(
    tmp_path: Path,
) -> None:
    """主任務處於 cancelling 期間，刪除、批次刪除、重跑與補產皆回 409。"""
    import threading
    from fastapi.testclient import TestClient
    from pipeline.review_api import create_app

    g_url, j_url = _setup_dbs(tmp_path)
    jobs_base = tmp_path / "jobs"
    cfg = tmp_path / "config.toml"
    cfg.write_text('privacy = "local-only"\n', encoding="utf-8")

    entered = threading.Event()
    release = threading.Event()

    def _blocking_transcribe(*, audio_path: Path, output_dir: Path, cancel_token=None, **kwargs):
        entered.set()
        release.wait(timeout=5.0)
        if cancel_token is not None:
            cancel_token.raise_if_cancelled()
        out = output_dir / f"{audio_path.stem}_raw_asr.json"
        out.write_bytes(_minimal_raw_asr_payload())
        return out

    app = create_app(
        glossary_url=g_url,
        jobs_db_url=j_url,
        config_path=cfg,
        jobs_base_dir=jobs_base,
        secrets_path=tmp_path / "secrets.toml",
        mac_env_check_fn=lambda **k: (True, []),
        ffprobe_fn=lambda p: 10.0,
        transcribe_fn=_blocking_transcribe,
    )
    with TestClient(app) as client:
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

            # cancelling 期間重覆呼叫 cancel 冪等回 202
            c_dup = client.post(f"/api/v1/jobs/{jid}/cancel")
            assert c_dup.status_code == 202
            assert c_dup.json()["job_status"] == "cancelling"

            assert client.delete(f"/api/v1/jobs/{jid}").status_code == 409
            batch = client.post("/api/v1/jobs/batch-delete", json={"job_ids": [jid]})
            assert batch.status_code == 200
            assert batch.json()["deleted_ids"] == []
            assert len(batch.json()["skipped"]) == 1
            assert client.post(f"/api/v1/jobs/{jid}/rerun").status_code == 409
            assert client.post(f"/api/v1/jobs/{jid}/summarize").status_code == 409
        finally:
            release.set()

        for _ in range(50):
            if client.get(f"/api/v1/jobs/{jid}").json()["job_status"] == "cancelled":
                break
            threading.Event().wait(0.02)
        assert client.get(f"/api/v1/jobs/{jid}").json()["job_status"] == "cancelled"


def test_main_job_q19_summary_cancel_and_q17_summary_all_fail_and_q18_race(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """驗證 Q19（總結階段取消→父 llm_done + summary_status=cancelled）、Q17（總結 3 次全敗→llm_done + summary_status=failed）與 Q18 競態。"""
    import json as _json
    import sys
    import threading
    import time
    import types
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    from fastapi.testclient import TestClient

    import pipeline.llm.retry as retry_mod
    from pipeline.llm.retry import RetryPolicy
    from pipeline.review_api import create_app

    monkeypatch.setattr(
        retry_mod,
        "SUMMARY_RETRY_POLICY",
        RetryPolicy(timeout_sec=30.0, max_attempts=3, backoff_sec=(0.01, 0.01)),
    )

    entered_q19 = threading.Event()
    release_q19 = threading.Event()
    entered_docx = threading.Event()
    release_docx = threading.Event()

    class _Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length).decode("utf-8")
            body = _json.loads(raw)
            msg = "\n".join(str(m.get("content", "")) for m in body.get("messages", []))
            if "停止標記" in msg:
                entered_q19.set()
                release_q19.wait(timeout=10.0)
                payload = _json.dumps(
                    {"choices": [{"index": 0, "message": {"role": "assistant", "content": "# 遲到總結"}}]},
                    ensure_ascii=False,
                ).encode("utf-8")
                try:
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)
                except OSError:
                    pass
                return
            if "全敗標記" in msg:
                self.send_response(503)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            payload = _json.dumps(
                {"choices": [{"index": 0, "message": {"role": "assistant", "content": "# Q18成功總結"}}]},
                ensure_ascii=False,
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, format: str, *args) -> None:
            return

    def _blocking_docx(src: str, fmt: str, outputfile: str) -> None:
        if outputfile.endswith("summary.docx"):
            entered_docx.set()
            release_docx.wait(timeout=5.0)
        Path(outputfile).write_bytes(b"DOCX_OK")

    monkeypatch.setitem(sys.modules, "pypandoc", types.SimpleNamespace(convert_file=_blocking_docx))

    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()

    try:
        g_url, j_url = _setup_dbs(tmp_path)
        jobs_base = tmp_path / "jobs"
        cfg = tmp_path / "config.toml"
        cfg.write_text(
            'privacy = "allow-cloud"\n'
            "[pipeline]\n"
            'summary_llm = "profile:cloud_sim"\n\n'
            "[providers.cloud_sim]\n"
            'kind = "openai-compat"\n'
            f'base_url = "http://127.0.0.1:{port}/v1"\n'
            'model = "kimi-sim"\n'
            'locality = "cloud"\n',
            encoding="utf-8",
        )

        app = create_app(
            glossary_url=g_url,
            jobs_db_url=j_url,
            config_path=cfg,
            jobs_base_dir=jobs_base,
            secrets_path=tmp_path / "secrets.toml",
        )
        with TestClient(app) as client:
            # 1. Q19：在 summarizing 階段停止 → 父任務維持 llm_done，summary_status='cancelled'，可補產
            r19 = client.post(
                "/api/v1/jobs",
                files={"raw_asr": ("q19.json", _minimal_raw_asr_payload("停止標記"), "application/json")},
                data={"no_correction": "true", "no_summary": "false"},
            )
            assert r19.status_code == 202
            jid19 = r19.json()["job_id"]
            assert entered_q19.wait(timeout=4.0)

            t0 = time.monotonic()
            c19 = client.post(f"/api/v1/jobs/{jid19}/cancel")
            assert c19.status_code == 202
            assert c19.json()["job_status"] == "cancelling"
            release_q19.set()

            done19 = None
            while time.monotonic() - t0 < 2.0:
                cur = client.get(f"/api/v1/jobs/{jid19}").json()
                if cur["job_status"] == "llm_done":
                    done19 = cur
                    break
                threading.Event().wait(0.02)

            assert done19 is not None
            assert done19["summary_status"] == "cancelled"
            assert done19["can_summarize"] is True
            assert "srt" in done19["available_files"]
            assert "transcript" in done19["available_files"]
            assert "summary" not in done19["available_files"]
            assert not (jobs_base / jid19 / "meeting_summary.md").exists()
            assert not (jobs_base / jid19 / "meeting_summary.md.tmp").exists()

            # 2. Q17：總結 3 次全失敗 → 父任務維持 llm_done，summary_status='failed'，含 3/3 次數
            r17 = client.post(
                "/api/v1/jobs",
                files={"raw_asr": ("q17.json", _minimal_raw_asr_payload("全敗標記"), "application/json")},
                data={"no_correction": "true", "no_summary": "false"},
            )
            assert r17.status_code == 202
            jid17 = r17.json()["job_id"]

            done17 = None
            for _ in range(60):
                cur = client.get(f"/api/v1/jobs/{jid17}").json()
                if cur["job_status"] == "llm_done":
                    done17 = cur
                    break
                threading.Event().wait(0.03)
            assert done17 is not None
            assert done17["summary_status"] == "failed"
            assert "3/3" in (done17["summary_error"] or "")
            assert done17["result_summary"]["summary_attempts"] == 3
            assert done17["can_summarize"] is True
            assert "transcript" in done17["available_files"]

            # 3. Q18：已過 before_summary_commit 進入 summary.docx 轉檔時取消 → 409「任務已完成」
            r18 = client.post(
                "/api/v1/jobs",
                files={"raw_asr": ("q18.json", _minimal_raw_asr_payload("提交標記"), "application/json")},
                data={"no_correction": "true", "no_summary": "false", "docx": "true"},
            )
            assert r18.status_code == 202
            jid18 = r18.json()["job_id"]
            assert entered_docx.wait(timeout=4.0)
            try:
                c18 = client.post(f"/api/v1/jobs/{jid18}/cancel")
                assert c18.status_code == 409
                assert "任務已完成" in c18.json()["detail"]
            finally:
                release_docx.set()

            for _ in range(60):
                cur = client.get(f"/api/v1/jobs/{jid18}").json()
                if cur["job_status"] == "llm_done":
                    break
                threading.Event().wait(0.02)
            assert (jobs_base / jid18 / "meeting_summary.md").is_file()
            assert (jobs_base / jid18 / "meeting_summary.docx").is_file()
    finally:
        release_q19.set()
        release_docx.set()
        server.shutdown()
        server.server_close()


def test_summarize_legacy_monkeypatch_cancel_cleans_target_and_tmp(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """舊式 monkeypatch generate_meeting_summary 分支在取消時必須刪除遲到的 target 與 .tmp 檔。"""
    import threading

    from fastapi.testclient import TestClient
    import pipeline.summarizer as summarizer_mod
    from pipeline.review_api import create_app

    g_url, j_url = _setup_dbs(tmp_path)
    jobs_base = tmp_path / "jobs"
    _seed_done_job(j_url, jobs_base, "legacy-cancel-1")
    cfg = tmp_path / "config.toml"
    cfg.write_text(
        'privacy = "allow-cloud"\n'
        "[pipeline]\n"
        'summary_llm = "profile:local_sim"\n\n'
        "[providers.local_sim]\n"
        'kind = "openai-compat"\n'
        'base_url = "http://127.0.0.1:9999/v1"\n'
        'model = "qwen"\n',
        encoding="utf-8",
    )

    entered = threading.Event()
    release = threading.Event()
    written_paths: dict[str, Path] = {}

    def _legacy_gen(t_path: Path, s_path: Path, agy_model=None, provider=None) -> bool:
        written_paths["target"] = s_path
        written_paths["tmp"] = s_path.with_name(s_path.name + ".tmp")
        entered.set()
        release.wait(timeout=5.0)
        written_paths["tmp"].write_text("partial", encoding="utf-8")
        s_path.write_text("# 遲到的總結\n", encoding="utf-8")
        return True

    monkeypatch.setattr(summarizer_mod, "generate_meeting_summary", _legacy_gen)

    app = create_app(
        glossary_url=g_url,
        jobs_db_url=j_url,
        config_path=cfg,
        jobs_base_dir=jobs_base,
        secrets_path=tmp_path / "secrets.toml",
    )
    with TestClient(app) as client:
        r = client.post("/api/v1/jobs/legacy-cancel-1/summarize")
        assert r.status_code == 202
        assert entered.wait(timeout=3.0)

        c = client.post("/api/v1/jobs/legacy-cancel-1/summarize/cancel")
        assert c.status_code == 202
        assert c.json()["summary_status"] == "cancelling"
        release.set()

        for _ in range(50):
            cur = client.get("/api/v1/jobs/legacy-cancel-1").json()
            if cur["summary_status"] == "cancelled":
                break
            threading.Event().wait(0.02)

        assert cur["summary_status"] == "cancelled"
        assert not written_paths["target"].exists()
        assert not written_paths["tmp"].exists()


def test_job_result_summary_records_attempts_for_non_retryable_failure(
    tmp_path: Path,
) -> None:
    """非重試錯誤（HTTP 401）也應在 result_summary 結構化記錄 summary_attempts == 1。"""
    import json
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    from fastapi.testclient import TestClient
    from pipeline.review_api import create_app

    class _Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            self.rfile.read(length)
            payload = json.dumps({"error": {"message": "invalid api key"}}).encode("utf-8")
            self.send_response(401)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, format: str, *args) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        g_url, j_url = _setup_dbs(tmp_path)
        jobs_base = tmp_path / "jobs"
        cfg = tmp_path / "config.toml"
        cfg.write_text(
            'privacy = "allow-cloud"\n'
            "[pipeline]\n"
            'summary_llm = "profile:cloud_401"\n\n'
            "[providers.cloud_401]\n"
            'kind = "openai-compat"\n'
            f'base_url = "http://127.0.0.1:{port}/v1"\n'
            'model = "kimi-sim"\n'
            'locality = "cloud"\n',
            encoding="utf-8",
        )
        app = create_app(
            glossary_url=g_url,
            jobs_db_url=j_url,
            config_path=cfg,
            jobs_base_dir=jobs_base,
            secrets_path=tmp_path / "secrets.toml",
            job_executor=lambda task: task(),
        )
        with TestClient(app) as client:
            r = client.post(
                "/api/v1/jobs",
                files={"raw_asr": ("u401.json", _minimal_raw_asr_payload("測試"), "application/json")},
                data={"no_correction": "true", "no_summary": "false"},
            )
            assert r.status_code == 202
            jid = r.json()["job_id"]
            detail = client.get(f"/api/v1/jobs/{jid}").json()
            assert detail["job_status"] == "llm_done"
            assert detail["summary_status"] == "failed"
            assert detail["result_summary"]["summary_attempts"] == 1
    finally:
        server.shutdown()
        server.server_close()



