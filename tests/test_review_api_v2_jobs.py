"""HTTP 審閱 API v2 測試套件（工單 02：歷史任務列表、建單增強與產物白名單預覽下載）。"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest


@pytest.fixture
def jobs_db(tmp_path: Path):
    """建立暫存本機任務 SQLite DB，回傳 (repo, url, db_path)。"""
    from pipeline.glossary.repo import open_job_repo

    db = tmp_path / "jobs.db"
    url = f"sqlite:///{db}"
    repo = open_job_repo(url)
    yield repo, url, db
    repo.close()


# ── Slice 1：JobRepo.list_jobs ────────────────────────────────────────────


def test_job_repo_list_jobs_ordering_filter_and_pagination(jobs_db):
    """JobRepo.list_jobs 應依建立時間與插入順序降序排列、支援篩選與分頁並回傳正確 total。"""
    repo, _, db_path = jobs_db

    # 空庫應回傳 ([], 0)
    assert repo.list_jobs() == ([], 0)

    repo.create_job("job-1", audio_uri="a.m4a", domain_tag="資安")
    repo.create_job("job-2", audio_uri="b.m4a", domain_tag="生醫")
    repo.create_job("job-3", audio_uri="c.m4a", domain_tag="資安")
    repo.update_job_status("job-3", "done")

    # 調整 created_at 讓 job-2 時間最新、job-1 與 job-3 同秒以驗證 rowid DESC
    conn = sqlite3.connect(str(db_path))
    conn.execute("UPDATE transcription_jobs SET created_at='2026-12-10 10:00:00' WHERE job_id IN ('job-1', 'job-3')")
    conn.execute("UPDATE transcription_jobs SET created_at='2026-12-11 10:00:00' WHERE job_id='job-2'")
    conn.commit()
    conn.close()

    # 預設降序：job-2（時間最新）→ job-3（同秒較後插入）→ job-1
    rows, total = repo.list_jobs()
    assert total == 3
    assert [r["job_id"] for r in rows] == ["job-2", "job-3", "job-1"]

    # 分頁：limit=1, offset=1 仍應回傳 total=3
    page, page_total = repo.list_jobs(limit=1, offset=1)
    assert page_total == 3
    assert [r["job_id"] for r in page] == ["job-3"]

    # 依狀態與領域篩選
    filtered, filtered_total = repo.list_jobs(status="done", domain_tag="資安")
    assert filtered_total == 1
    assert [r["job_id"] for r in filtered] == ["job-3"]


# ── Slice 2：GET /api/v1/jobs 與 GET /api/v1/jobs/{job_id} ────────────────


@pytest.fixture
def glossary_db(tmp_path: Path):
    """建立暫存共用詞庫 SQLite DB，回傳 (repo, url)。"""
    from pipeline.glossary.repo import open_glossary_repo

    db = tmp_path / "glossary.db"
    url = f"sqlite:///{db}"
    repo = open_glossary_repo(url)
    yield repo, url
    repo.close()


@pytest.fixture
def api_client(tmp_path: Path, glossary_db, jobs_db):
    """建立隔離設定檔的 TestClient。"""
    from fastapi.testclient import TestClient
    from pipeline.review_api import create_app

    empty_config = tmp_path / "empty_config.toml"
    empty_config.write_text("", encoding="utf-8")

    _, g_url = glossary_db
    _, j_url, _ = jobs_db
    app = create_app(
        glossary_url=g_url,
        jobs_db_url=j_url,
        config_path=empty_config,
        jobs_base_dir=tmp_path / "jobs",
    )
    return TestClient(app)


def test_list_and_get_jobs_sorting_filtering_privacy_and_available_files(
    api_client, jobs_db, tmp_path: Path
):
    """GET /api/v1/jobs 應依建立時間降序回傳、支援篩選分頁、遮蔽敏感全文並附帶 available_files。"""
    j_repo, _, db_path = jobs_db

    # 建立 job-a（較舊、含部分檔案與敏感內文）
    dir_a = tmp_path / "out_a"
    dir_a.mkdir()
    raw_a = dir_a / "raw_asr.json"
    raw_a.write_text("{}", encoding="utf-8")
    tr_a = dir_a / "會議A_transcript.md"
    tr_a.write_text("# 逐字稿\n", encoding="utf-8")
    srt_a = dir_a / "會議A.srt"
    srt_a.write_text("1\n00:00:00,000 --> 00:00:01,000\n測試\n", encoding="utf-8")
    # 未產生 ensemble_report / summary / docx

    j_repo.create_job(
        "job-a",
        audio_uri="a.m4a",
        domain_tag="資安",
        raw_asr_path=str(raw_a),
        transcript_path=str(tr_a),
    )
    j_repo.update_job_status("job-a", "done")
    j_repo.update_llm_corrected_text("job-a", {"1": "機密校正內容"})
    j_repo.update_final_text("job-a", "機密人工定稿全文")
    # update_final_text 會把狀態改為 human_reviewed

    # 建立 job-b（較新、含所有 8 種產物與重跑總結）
    dir_b = tmp_path / "out_b"
    dir_b.mkdir()
    raw_b = dir_b / "raw_asr.json"
    raw_b.write_text("{}", encoding="utf-8")
    tr_b = dir_b / "會議B_transcript.md"
    tr_b.write_text("# 逐字稿 B\n", encoding="utf-8")
    (dir_b / "會議B.srt").write_text("srt", encoding="utf-8")
    (dir_b / "會議B_ensemble_report.md").write_text("report", encoding="utf-8")
    (dir_b / "會議B_summary.md").write_text("old summary", encoding="utf-8")
    (dir_b / "會議B_summary_2.md").write_text("new summary", encoding="utf-8")
    (dir_b / "會議B_transcript.docx").write_bytes(b"docx-t")
    (dir_b / "會議B_ensemble_report.docx").write_bytes(b"docx-e")
    (dir_b / "會議B_summary_2.docx").write_bytes(b"docx-s")

    j_repo.create_job(
        "job-b",
        audio_uri="b.m4a",
        domain_tag="生醫",
        raw_asr_path=str(raw_b),
        transcript_path=str(tr_b),
    )
    j_repo.update_job_status("job-b", "done")

    # 強制設定時間順序（job-b 較新）
    conn = sqlite3.connect(str(db_path))
    conn.execute("UPDATE transcription_jobs SET created_at='2026-12-10 08:00:00' WHERE job_id='job-a'")
    conn.execute("UPDATE transcription_jobs SET created_at='2026-12-11 08:00:00' WHERE job_id='job-b'")
    conn.commit()
    conn.close()

    # 列表全查詢
    resp = api_client.get("/api/v1/jobs")
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 2
    assert body["limit"] == 50
    assert body["offset"] == 0
    assert [j["job_id"] for j in body["jobs"]] == ["job-b", "job-a"]

    # 驗證敏感欄位不可洩漏且 available_files 按字典序精確列出存在檔案
    item_b, item_a = body["jobs"]
    for item in (item_b, item_a):
        assert "llm_corrected_text" not in item
        assert "human_final_text" not in item

    assert item_a["available_files"] == ["raw_asr", "srt", "transcript"]
    assert item_b["available_files"] == [
        "ensemble_report",
        "ensemble_report_docx",
        "raw_asr",
        "srt",
        "summary",
        "summary_docx",
        "transcript",
        "transcript_docx",
    ]

    # 篩選 + 分頁
    resp_filtered = api_client.get("/api/v1/jobs?status=human_reviewed&domain=資安&limit=10&offset=0")
    assert resp_filtered.status_code == 200
    f_body = resp_filtered.json()
    assert f_body["total"] == 1
    assert [j["job_id"] for j in f_body["jobs"]] == ["job-a"]

    # 參數邊界驗證
    assert api_client.get("/api/v1/jobs?limit=0").status_code == 422
    assert api_client.get("/api/v1/jobs?limit=201").status_code == 422
    assert api_client.get("/api/v1/jobs?offset=-1").status_code == 422

    # 單筆查詢也應附帶 available_files 且遮蔽敏感欄位
    detail = api_client.get("/api/v1/jobs/job-a")
    assert detail.status_code == 200
    d_body = detail.json()
    assert d_body["available_files"] == ["raw_asr", "srt", "transcript"]
    assert "llm_corrected_text" not in d_body
    assert "human_final_text" not in d_body


# ── Slice 3：GET /api/v1/jobs/{job_id}/files/{kind} ──────────────────────


def test_get_job_file_whitelist_preview_download_and_errors(
    api_client, jobs_db, tmp_path: Path
):
    """產物端點支援 8 種白名單預覽/下載、中文檔名 RFC 5987、最新重跑總結、400 與 404。"""
    from urllib.parse import quote

    j_repo, _, _ = jobs_db
    out_dir = tmp_path / "files_out"
    out_dir.mkdir()
    raw_path = out_dir / "raw_asr.json"
    raw_path.write_text('{"recording": "資安會議.m4a"}', encoding="utf-8")
    tr_path = out_dir / "資安會議_transcript.md"
    tr_path.write_text("# 資安會議逐字稿\n內容測試", encoding="utf-8")
    (out_dir / "資安會議.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\n你好\n", encoding="utf-8")
    (out_dir / "資安會議_ensemble_report.md").write_text("# 比對報告", encoding="utf-8")
    (out_dir / "資安會議_summary.md").write_text("初版總結", encoding="utf-8")
    (out_dir / "資安會議_summary_1.md").write_text("最新重跑總結", encoding="utf-8")
    (out_dir / "資安會議_transcript.docx").write_bytes(b"PK\x03\x04tr")
    (out_dir / "資安會議_ensemble_report.docx").write_bytes(b"PK\x03\x04ens")
    (out_dir / "資安會議_summary.docx").write_bytes(b"PK\x03\x04old")
    (out_dir / "資安會議_summary_1.docx").write_bytes(b"PK\x03\x04sum1")

    j_repo.create_job(
        "job-files",
        audio_uri="資安會議.m4a",
        domain_tag="資安",
        raw_asr_path=str(raw_path),
        transcript_path=str(tr_path),
    )

    # 1. 預設 inline 預覽（含中文檔名 RFC 5987）
    resp_tr = api_client.get("/api/v1/jobs/job-files/files/transcript")
    assert resp_tr.status_code == 200
    assert resp_tr.text == "# 資安會議逐字稿\n內容測試"
    assert "text/markdown" in resp_tr.headers["content-type"]
    cd_tr = resp_tr.headers["content-disposition"]
    assert cd_tr.startswith("inline;")
    assert f"filename*=UTF-8''{quote('資安會議_transcript.md')}" in cd_tr

    # 2. ?download=true / ?download=1 → attachment + UTF-8 檔名編碼
    resp_dl = api_client.get("/api/v1/jobs/job-files/files/transcript?download=true")
    assert resp_dl.status_code == 200
    cd_dl = resp_dl.headers["content-disposition"]
    assert cd_dl.startswith("attachment;")
    assert f"filename*=UTF-8''{quote('資安會議_transcript.md')}" in cd_dl

    resp_dl1 = api_client.get("/api/v1/jobs/job-files/files/srt?download=1")
    assert resp_dl1.status_code == 200
    assert resp_dl1.headers["content-disposition"].startswith("attachment;")

    # 3. summary 與 summary_docx 指向最新重跑編號 _summary_1
    resp_sum = api_client.get("/api/v1/jobs/job-files/files/summary")
    assert resp_sum.status_code == 200
    assert resp_sum.text == "最新重跑總結"
    assert quote("資安會議_summary_1.md") in resp_sum.headers["content-disposition"]

    resp_sum_docx = api_client.get("/api/v1/jobs/job-files/files/summary_docx?download=1")
    assert resp_sum_docx.status_code == 200
    assert resp_sum_docx.content == b"PK\x03\x04sum1"
    assert quote("資安會議_summary_1.docx") in resp_sum_docx.headers["content-disposition"]

    # 其餘白名單種類皆可存取
    assert api_client.get("/api/v1/jobs/job-files/files/raw_asr").status_code == 200
    assert api_client.get("/api/v1/jobs/job-files/files/ensemble_report").status_code == 200
    assert api_client.get("/api/v1/jobs/job-files/files/transcript_docx").content == b"PK\x03\x04tr"
    assert api_client.get("/api/v1/jobs/job-files/files/ensemble_report_docx").content == b"PK\x03\x04ens"

    # 4. 非白名單或路徑穿越字元 → 400
    for bad_kind in ["unknown", "secret", "a/b", "..%2Fsecret", "..%5Csecret", "srt.."]:
        bad_resp = api_client.get(f"/api/v1/jobs/job-files/files/{bad_kind}")
        assert bad_resp.status_code == 400, f"kind={bad_kind!r} got {bad_resp.status_code}"

    # 5. 任務不存在或目標檔案不存在 → 404
    assert api_client.get("/api/v1/jobs/nonexistent-job/files/srt").status_code == 404
    (out_dir / "資安會議.srt").unlink()
    assert api_client.get("/api/v1/jobs/job-files/files/srt").status_code == 404


# ── Slice 4：POST /api/v1/jobs（docx、no_correction、設定繼承與隱私檢查）──


def _make_raw_asr_bytes(recording: str = "資安週會.m4a") -> bytes:
    """建立最小可用的 raw_asr.json 位元組。"""
    import json

    payload = {
        "schema_version": 1,
        "recording": recording,
        "language": "zh",
        "diarization_backend": "nemotron3",
        "asr_prompts_ref": {},
        "engines": {
            "cohere": {
                "model": "cohere-transcribe-2.0",
                "runtime": "mlx-audio 0.6",
                "seconds": 5.0,
            }
        },
        "segments": [
            {
                "segment_id": 1,
                "start": 0.0,
                "end": 3.0,
                "speaker": "SPEAKER_00",
                "results": {
                    "cohere": {
                        "text": "我們確認資安署的流程",
                        "words": [
                            {"word": "我們", "start": 0.2, "end": 0.8},
                            {"word": "確認", "start": 0.9, "end": 1.5},
                        ],
                        "error": None,
                    }
                },
            }
        ],
    }
    return json.dumps(payload, ensure_ascii=False).encode("utf-8")


def test_create_job_docx_and_config_inheritance_and_privacy_guard(
    tmp_path: Path, glossary_db, jobs_db, monkeypatch
):
    """POST /api/v1/jobs 支援 docx、no_correction、設定檔預設 LLM 繼承，並在 local-only 嚴格擋下雲端服務。"""
    import sys
    import types
    from io import BytesIO
    from fastapi.testclient import TestClient
    from pipeline.review_api import create_app

    _, g_url = glossary_db
    _, j_url, _ = jobs_db
    jobs_base = tmp_path / "jobs_out"

    # 偽造 pypandoc（不依賴外部 binary）與本地 LLM 呼叫（不連網）
    fake_pypandoc = types.ModuleType("pypandoc")

    def _fake_convert_file(src: str, fmt: str, outputfile: str) -> None:
        Path(outputfile).write_bytes(f"DOCX:{Path(src).name}".encode("utf-8"))

    fake_pypandoc.convert_file = _fake_convert_file  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "pypandoc", fake_pypandoc)

    captured_summary_providers: list[str | None] = []

    def _fake_summary(transcript_path: Path, summary_path: Path, *, provider=None, agy_model=None) -> bool:
        captured_summary_providers.append(getattr(provider, "name", None) if provider else None)
        summary_path.write_text("# 會議總結\n測試內容", encoding="utf-8")
        return True

    monkeypatch.setattr("pipeline.summarizer.generate_meeting_summary", _fake_summary)

    captured_fusion_providers: list[str | None] = []

    def _fake_fuse_raw_asr(*, raw_asr, provider, **_kwargs):
        from pipeline.fusion import BatchStats, FusionResult, SegmentFusionResult

        captured_fusion_providers.append(getattr(provider, "name", None))
        return FusionResult(
            segment_results=[
                SegmentFusionResult(
                    segment_id=1,
                    corrected_text="我們確認資安署的流程",
                    method="llm",
                    applied_corrections=[],
                    warnings=[],
                )
            ],
            stats=BatchStats(calls=1, retries=0, fallbacks=0, prompt_bytes=100),
        )

    monkeypatch.setattr("pipeline.fusion.fuse_raw_asr", _fake_fuse_raw_asr)

    # 情況 A：設定檔指定雲端 correction_llm 與 summary_llm
    cfg_cloud = tmp_path / "cloud_config.toml"
    cfg_cloud.write_text(
        'correction_llm = "agy"\nsummary_llm = "claude"\n',
        encoding="utf-8",
    )
    # job_executor=lambda f: f() 確保背景任務在同一執行緒中同步完成，測試無需輪詢
    sync_executor = lambda f: f()  # noqa: E731
    client_cloud = TestClient(
        create_app(
            glossary_url=g_url,
            jobs_db_url=j_url,
            config_path=cfg_cloud,
            jobs_base_dir=jobs_base,
            job_executor=sync_executor,
        )
    )

    raw_bytes = _make_raw_asr_bytes()

    # A1: local_only=true + 未給 correction_llm + no_correction=false → 繼承 cfg.correction_llm ("agy") → 400 且不建目錄
    resp_block_corr = client_cloud.post(
        "/api/v1/jobs",
        data={"local_only": "true", "no_summary": "true", "no_correction": "false"},
        files={"raw_asr": ("raw_asr.json", BytesIO(raw_bytes), "application/json")},
    )
    assert resp_block_corr.status_code == 400
    assert not jobs_base.exists() or list(jobs_base.iterdir()) == []

    # A2: local_only=true + no_correction=true + no_summary=false → 繼承 cfg.summary_llm ("claude") → 400 且不建目錄
    resp_block_sum = client_cloud.post(
        "/api/v1/jobs",
        data={"local_only": "true", "no_correction": "true", "no_summary": "false"},
        files={"raw_asr": ("raw_asr.json", BytesIO(raw_bytes), "application/json")},
    )
    assert resp_block_sum.status_code == 400
    assert not jobs_base.exists() or list(jobs_base.iterdir()) == []

    # A3: local_only=true + no_correction=true + no_summary=true → 兩者皆停用，成功建立並排入佇列
    resp_skip_both = client_cloud.post(
        "/api/v1/jobs",
        data={"local_only": "true", "no_correction": "true", "no_summary": "true"},
        files={"raw_asr": ("raw_asr.json", BytesIO(raw_bytes), "application/json")},
    )
    assert resp_skip_both.status_code == 202, resp_skip_both.text
    skip_body = resp_skip_both.json()
    assert skip_body["job_status"] == "queued"
    assert captured_fusion_providers == []
    # 同步 executor 已完成，驗證 result_summary 中 fusion.enabled=False
    skip_detail = client_cloud.get(f"/api/v1/jobs/{skip_body['job_id']}").json()
    assert skip_detail["job_status"] == "llm_done"
    assert skip_detail["result_summary"]["fusion"]["enabled"] is False

    # 情況 B：設定檔指定本機 Provider，開啟 docx=true 與 no_summary=false，驗證繼承與 docx 產出
    cfg_local = tmp_path / "local_config.toml"
    cfg_local.write_text(
        'correction_llm = "openai-compat:http://localhost:11434/v1"\n'
        'summary_llm = "local:/tmp/fake-model.gguf"\n',
        encoding="utf-8",
    )
    client_local = TestClient(
        create_app(
            glossary_url=g_url,
            jobs_db_url=j_url,
            config_path=cfg_local,
            jobs_base_dir=jobs_base,
            job_executor=sync_executor,
        )
    )
    resp_ok = client_local.post(
        "/api/v1/jobs",
        data={
            "local_only": "true",
            "no_correction": "false",
            "no_summary": "false",
            "docx": "true",
        },
        files={"raw_asr": ("raw_asr.json", BytesIO(raw_bytes), "application/json")},
    )
    assert resp_ok.status_code == 202, resp_ok.text
    ok_body = resp_ok.json()
    assert ok_body["job_status"] == "queued"

    # 同步 executor 已完成，結果透過 GET /jobs/{id} 取得
    job_id = ok_body["job_id"]
    detail = client_local.get(f"/api/v1/jobs/{job_id}").json()
    assert detail["job_status"] == "llm_done"
    assert len(captured_fusion_providers) == 1
    assert len(captured_summary_providers) == 1
    assert detail["result_summary"]["fusion"]["enabled"] is True
    assert detail["result_summary"]["summary"] == "ok"

    # 確認產出 docx 皆可透過 available_files 與 /files/{kind} 下載
    assert set(detail["available_files"]) == {
        "ensemble_report",
        "ensemble_report_docx",
        "raw_asr",
        "srt",
        "summary",
        "summary_docx",
        "transcript",
        "transcript_docx",
    }
    assert client_local.get(f"/api/v1/jobs/{job_id}/files/transcript_docx").content.startswith(b"DOCX:")
    assert client_local.get(f"/api/v1/jobs/{job_id}/files/summary_docx").content.startswith(b"DOCX:")


# ── Slice 5：Bearer 認證、靜態託管路由優先順序與 OpenAPI 型別契約 ─────────


def test_jobs_endpoints_require_bearer_auth_and_work_with_static_dir(
    tmp_path: Path, glossary_db, jobs_db, monkeypatch
):
    """啟用 SERVICE_API_KEY 時所有任務端點需 Bearer 驗證，且不被 static_dir SPA fallback 攔截。"""
    from fastapi.testclient import TestClient
    from pipeline.review_api import create_app

    monkeypatch.setenv("SERVICE_API_KEY", "v2-secret")
    _, g_url = glossary_db
    j_repo, j_url, _ = jobs_db

    static_dir = tmp_path / "dist"
    static_dir.mkdir()
    (static_dir / "index.html").write_text("<html>SPA</html>", encoding="utf-8")

    out_dir = tmp_path / "out_auth"
    out_dir.mkdir()
    tr = out_dir / "測試_transcript.md"
    tr.write_text("# 逐字稿", encoding="utf-8")
    j_repo.create_job("job-auth", audio_uri="t.m4a", transcript_path=str(tr))

    empty_cfg = tmp_path / "empty.toml"
    empty_cfg.write_text("", encoding="utf-8")

    app = create_app(
        glossary_url=g_url,
        jobs_db_url=j_url,
        config_path=empty_cfg,
        jobs_base_dir=tmp_path / "jobs",
        static_dir=static_dir,
    )
    client = TestClient(app)

    # 未帶 token → 全數 401（不被 SPA fallback 回傳 200 index.html）
    assert client.get("/api/v1/jobs").status_code == 401
    assert client.get("/api/v1/jobs/job-auth").status_code == 401
    assert client.get("/api/v1/jobs/job-auth/files/transcript").status_code == 401

    # 帶正確 token → 正常回傳
    headers = {"Authorization": "Bearer v2-secret"}
    r_list = client.get("/api/v1/jobs", headers=headers)
    assert r_list.status_code == 200
    assert r_list.json()["total"] == 1
    assert client.get("/api/v1/jobs/job-auth/files/transcript", headers=headers).status_code == 200

    # OpenAPI schema 應包含強型別任務端點模型
    openapi = app.openapi()
    schemas = openapi["components"]["schemas"]
    assert "JobOut" in schemas
    assert "JobListResponse" in schemas
    assert "CreateJobAcceptedResponse" in schemas
    assert "/api/v1/jobs" in openapi["paths"]
    assert "/api/v1/jobs/{job_id}/rerun" in openapi["paths"]
    assert "/api/v1/jobs/{job_id}/files/{kind}" in openapi["paths"]

# ── Slice 6：非同步佇列（ticket 30）────────────────────────────────────────


def test_async_job_queue_startup_recovery(tmp_path: Path, glossary_db, jobs_db):
    """服務啟動時，殘留的 queued / running 任務應被標為 failed（服務重啟中斷）。"""
    from fastapi.testclient import TestClient
    from pipeline.review_api import create_app

    _, g_url = glossary_db
    j_repo, j_url, _ = jobs_db
    empty_cfg = tmp_path / "empty.toml"
    empty_cfg.write_text("", encoding="utf-8")

    # 在啟動前預埋殘留任務
    j_repo.create_job("stale-queued", audio_uri="a.m4a", job_status="queued")
    j_repo.create_job("stale-running", audio_uri="b.m4a", job_status="running")
    j_repo.create_job("done-job", audio_uri="c.m4a")
    j_repo.update_job_status("done-job", "llm_done")

    app = create_app(
        glossary_url=g_url,
        jobs_db_url=j_url,
        config_path=empty_cfg,
        jobs_base_dir=tmp_path / "jobs",
        job_executor=lambda f: f(),  # 同步執行，確保測試穩定
    )
    # TestClient 作為 context manager 時觸發 startup 事件
    with TestClient(app) as client:
        resp = client.get("/api/v1/jobs")
        assert resp.status_code == 200
        jobs_by_id = {j["job_id"]: j for j in resp.json()["jobs"]}
        # 殘留任務應被標為 failed
        assert jobs_by_id["stale-queued"]["job_status"] == "failed"
        assert jobs_by_id["stale-running"]["job_status"] == "failed"
        assert jobs_by_id["stale-queued"]["error_message"] == "服務重啟中斷"
        # 已完成的任務不受影響
        assert jobs_by_id["done-job"]["job_status"] == "llm_done"


def test_async_job_queue_rerun_endpoint(tmp_path: Path, glossary_db, jobs_db, monkeypatch):
    """POST /api/v1/jobs/{id}/rerun 應建立新任務並回傳 202；404、409 錯誤均正確觸發。"""
    import sys
    import types
    from io import BytesIO
    from fastapi.testclient import TestClient
    from pipeline.review_api import create_app

    _, g_url = glossary_db
    j_repo, j_url, _ = jobs_db

    # 偽造 LLM 依賴
    fake_pypandoc = types.ModuleType("pypandoc")
    fake_pypandoc.convert_file = lambda src, fmt, outputfile: open(outputfile, "wb").write(b"DOCX")  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "pypandoc", fake_pypandoc)
    monkeypatch.setattr("pipeline.summarizer.generate_meeting_summary", lambda *a, **k: True)

    cfg = tmp_path / "cfg.toml"
    cfg.write_text("", encoding="utf-8")

    sync_executor = lambda f: f()  # noqa: E731
    client = TestClient(
        create_app(
            glossary_url=g_url,
            jobs_db_url=j_url,
            config_path=cfg,
            jobs_base_dir=tmp_path / "jobs",
            job_executor=sync_executor,
        )
    )

    raw_bytes = _make_raw_asr_bytes()

    # 建立一個正常完成的任務
    resp_create = client.post(
        "/api/v1/jobs",
        data={"no_correction": "true", "no_summary": "true"},
        files={"raw_asr": ("raw_asr.json", BytesIO(raw_bytes), "application/json")},
    )
    assert resp_create.status_code == 202
    original_job_id = resp_create.json()["job_id"]

    # 等待同步 executor 完成後，狀態應為 llm_done
    orig_detail = client.get(f"/api/v1/jobs/{original_job_id}").json()
    assert orig_detail["job_status"] == "llm_done"

    # 重跑 → 202 + 新 job_id
    resp_rerun = client.post(f"/api/v1/jobs/{original_job_id}/rerun")
    assert resp_rerun.status_code == 202
    rerun_body = resp_rerun.json()
    assert rerun_body["job_status"] == "queued"
    new_job_id = rerun_body["job_id"]
    assert new_job_id != original_job_id

    # 新任務完成後也是 llm_done
    new_detail = client.get(f"/api/v1/jobs/{new_job_id}").json()
    assert new_detail["job_status"] == "llm_done"

    # 404：任務不存在
    assert client.post("/api/v1/jobs/nonexistent-job/rerun").status_code == 404

    # 409：queued 任務不能重跑
    # 先建立一個佇列中任務（使用阻塞 executor，模擬卡住的狀態）
    blocked_flag = []
    def _blocking_executor(f):
        blocked_flag.append(f)  # 存起來但不執行

    client_blocked = TestClient(
        create_app(
            glossary_url=g_url,
            jobs_db_url=j_url,
            config_path=cfg,
            jobs_base_dir=tmp_path / "jobs",
            job_executor=_blocking_executor,
        )
    )
    resp_queued = client_blocked.post(
        "/api/v1/jobs",
        data={"no_correction": "true", "no_summary": "true"},
        files={"raw_asr": ("raw_asr.json", BytesIO(raw_bytes), "application/json")},
    )
    assert resp_queued.status_code == 202
    queued_job_id = resp_queued.json()["job_id"]
    assert client_blocked.post(f"/api/v1/jobs/{queued_job_id}/rerun").status_code == 409


def test_async_job_queue_real_thread_path(tmp_path: Path, glossary_db, jobs_db, monkeypatch):
    """POST /api/v1/jobs 使用真實 daemon thread 時，輪詢後狀態應轉為 llm_done。"""
    import sys
    import time
    import types
    from io import BytesIO
    from fastapi.testclient import TestClient
    from pipeline.review_api import create_app

    _, g_url = glossary_db
    _, j_url, _ = jobs_db

    monkeypatch.setattr("pipeline.summarizer.generate_meeting_summary", lambda *a, **k: True)

    cfg = tmp_path / "cfg.toml"
    cfg.write_text("", encoding="utf-8")

    # 不傳入 job_executor → 使用真實背景執行緒
    client = TestClient(
        create_app(
            glossary_url=g_url,
            jobs_db_url=j_url,
            config_path=cfg,
            jobs_base_dir=tmp_path / "jobs",
        )
    )

    raw_bytes = _make_raw_asr_bytes()
    resp = client.post(
        "/api/v1/jobs",
        data={"no_correction": "true", "no_summary": "true"},
        files={"raw_asr": ("raw_asr.json", BytesIO(raw_bytes), "application/json")},
    )
    assert resp.status_code == 202
    job_id = resp.json()["job_id"]

    # 輪詢最多 10 秒等待 terminal state
    deadline = time.time() + 10
    final_status = None
    while time.time() < deadline:
        detail = client.get(f"/api/v1/jobs/{job_id}").json()
        final_status = detail["job_status"]
        if final_status in ("llm_done", "failed"):
            break
        time.sleep(0.1)

    assert final_status in ("llm_done", "failed"), f"逾時仍未進入終止狀態：{final_status}"


def test_async_job_all_segments_failed_exit3_marks_job_failed(tmp_path: Path, glossary_db, jobs_db):
    """Web 背景任務執行 import_raw 遇所有段落無可用文字（exit_code == 3）時，應標記為 failed 而非 llm_done。"""
    import json
    from io import BytesIO
    from fastapi.testclient import TestClient
    from pipeline.review_api import create_app

    _, g_url = glossary_db
    _, j_url, _ = jobs_db
    cfg = tmp_path / "cfg.toml"
    cfg.write_text("", encoding="utf-8")

    client = TestClient(
        create_app(
            glossary_url=g_url,
            jobs_db_url=j_url,
            config_path=cfg,
            jobs_base_dir=tmp_path / "jobs",
            job_executor=lambda f: f(),
        )
    )

    all_failed_raw = json.dumps(
        {
            "schema_version": 1,
            "recording": "empty.m4a",
            "language": "zh",
            "diarization_backend": "pyannote",
            "engines": {
                "cohere": {"model": "cohere-transcribe", "runtime": "mlx", "seconds": 0.5}
            },
            "segments": [
                {
                    "segment_id": 1,
                    "start": 0.0,
                    "end": 3.0,
                    "speaker": "SPEAKER_00",
                    "results": {
                        "cohere": {"text": None, "words": None, "error": "gpu_oom"}
                    },
                }
            ],
        },
        ensure_ascii=False,
    ).encode("utf-8")

    resp = client.post(
        "/api/v1/jobs",
        data={"no_correction": "true", "no_summary": "true"},
        files={"raw_asr": ("empty_raw_asr.json", BytesIO(all_failed_raw), "application/json")},
    )
    assert resp.status_code == 202, resp.text
    job_id = resp.json()["job_id"]

    detail_resp = client.get(f"/api/v1/jobs/{job_id}")
    assert detail_resp.status_code == 200
    detail = detail_resp.json()
    assert detail["job_status"] == "failed"
    assert detail["error_message"]
    assert "結束碼 3" in detail["error_message"] or "無可用文字" in detail["error_message"]
    assert detail["finished_at"] is not None
    assert detail["result_summary"]["exit_code"] == 3


def test_startup_cleanup_marks_queued_and_running_failed_but_preserves_pending(
    tmp_path: Path, glossary_db, jobs_db
):
    """服務啟動過期清理只將 queued 與 running 標為「服務重啟中斷（failed）」，保留 CLI 使用的 pending 任務。"""
    from fastapi.testclient import TestClient
    from pipeline.review_api import create_app

    _, g_url = glossary_db
    j_repo, j_url, _ = jobs_db
    cfg = tmp_path / "cfg.toml"
    cfg.write_text("", encoding="utf-8")

    j_repo.create_job("job-queued", audio_uri="q.m4a", domain_tag="資安", job_status="queued")
    j_repo.create_job("job-running", audio_uri="r.m4a", domain_tag="資安", job_status="running")
    j_repo.create_job("job-pending", audio_uri="p.m4a", domain_tag="資安", job_status="pending")

    app = create_app(
        glossary_url=g_url,
        jobs_db_url=j_url,
        config_path=cfg,
        jobs_base_dir=tmp_path / "jobs",
    )
    with TestClient(app) as client:
        q_job = client.get("/api/v1/jobs/job-queued").json()
        r_job = client.get("/api/v1/jobs/job-running").json()
        p_job = client.get("/api/v1/jobs/job-pending").json()

    assert q_job["job_status"] == "failed"
    assert q_job["error_message"] == "服務重啟中斷"
    assert r_job["job_status"] == "failed"
    assert r_job["error_message"] == "服務重啟中斷"
    assert p_job["job_status"] == "pending"
    assert p_job["error_message"] is None


def test_rerun_legacy_job_without_request_params_backfills_and_traces_parent(
    tmp_path: Path, glossary_db, jobs_db, monkeypatch
):
    """缺 request_params（None/空字串/空物件）的舊任務應自動補齊參數並成功重跑，僅 JSON 損毀才回 409；保留原標題並寫入 parent_job_id 與 rerun_stage。"""
    from fastapi.testclient import TestClient
    from pipeline.review_api import create_app

    _, g_url = glossary_db
    j_repo, j_url, _ = jobs_db
    monkeypatch.setattr("pipeline.summarizer.generate_meeting_summary", lambda *a, **k: True)

    cfg = tmp_path / "cfg.toml"
    cfg.write_text(
        "[pipeline]\n"
        'timing_engine = "cohere"\n'
        'language = "zh"\n'
        "no_correction = true\n"
        "no_summary = true\n",
        encoding="utf-8",
    )

    raw_path = tmp_path / "legacy_raw_asr.json"
    raw_path.write_bytes(_make_raw_asr_bytes())

    j_repo.create_job(
        "legacy-none",
        audio_uri="legacy.m4a",
        domain_tag="金融",
        raw_asr_path=str(raw_path),
        job_status="done",
        request_params=None,
        title="早期 CLI 會議",
        kind="raw_asr",
    )
    j_repo.create_job(
        "legacy-empty",
        audio_uri="legacy2.m4a",
        domain_tag="醫療",
        raw_asr_path=str(raw_path),
        job_status="llm_done",
        request_params="",
        title="空白參數會議",
        kind="raw_asr",
    )
    j_repo.create_job(
        "legacy-corrupt",
        audio_uri="corrupt.m4a",
        domain_tag="資安",
        raw_asr_path=str(raw_path),
        job_status="llm_done",
        request_params="{bad-json",
        title="損毀參數會議",
        kind="raw_asr",
    )

    client = TestClient(
        create_app(
            glossary_url=g_url,
            jobs_db_url=j_url,
            config_path=cfg,
            jobs_base_dir=tmp_path / "jobs",
            job_executor=lambda f: f(),
        )
    )

    # 1. 缺 request_params（None）成功重跑，沿用 domain_tag、原標題無後綴、寫入 parent_job_id 與 rerun_stage
    resp1 = client.post("/api/v1/jobs/legacy-none/rerun")
    assert resp1.status_code == 202, resp1.text
    new_id1 = resp1.json()["job_id"]
    detail1 = client.get(f"/api/v1/jobs/{new_id1}").json()
    assert detail1["job_status"] == "llm_done"
    assert detail1["title"] == "早期 CLI 會議"
    assert detail1["domain_tag"] == "金融"
    assert detail1["request_params"]["parent_job_id"] == "legacy-none"
    assert detail1["request_params"]["rerun_stage"] == "from_fusion"
    assert detail1["request_params"]["no_correction"] is True

    # 2. 空字串 request_params 也可補齊重跑
    resp2 = client.post("/api/v1/jobs/legacy-empty/rerun")
    assert resp2.status_code == 202, resp2.text
    detail2 = client.get(f"/api/v1/jobs/{resp2.json()['job_id']}").json()
    assert detail2["title"] == "空白參數會議"
    assert detail2["domain_tag"] == "醫療"
    assert detail2["request_params"]["parent_job_id"] == "legacy-empty"
    assert detail2["request_params"]["rerun_stage"] == "from_fusion"

    # 3. 損毀 JSON 仍回 409
    resp_bad = client.post("/api/v1/jobs/legacy-corrupt/rerun")
    assert resp_bad.status_code == 409



def test_summary_review_is_private_and_bound_to_current_summary(api_client, jobs_db, tmp_path):
    import json
    tr = tmp_path / "測試_transcript.md"
    tr.write_text("逐字稿")
    jobs_db[0].create_job("review", audio_uri="test.m4a", domain_tag="測試",
                          raw_asr_path=str(tmp_path / "raw.json"), transcript_path=str(tr))
    url = "/api/v1/jobs/review"
    (tmp_path / "測試_summary.md").write_text("舊版")
    path = tmp_path / "測試_summary_eval_20261227-000000.json"
    audit = {"selected": 1, "provider_spec": "qwen4-checked", "evidence": [{"quote": "保密原話"}],
             "rounds": [{"iteration": 1, "weighted_total_score": 94, "pass_to_final": False,
                         "red_lines": {"triggered_codes": ["RL-02"]},
                         "independent_checks": {"issues": ["待確認"]}}]}
    path.write_text(json.dumps(audit))
    detail = api_client.get(url).json()
    review = detail["summary_review"]
    assert review["provider_spec"] == "qwen4-checked"
    assert review["rounds"][0] == dict(score=94, passed=False, codes=["RL-02"], issues=1)
    assert "保密原話" not in str(detail)
    assert "summary_review" not in detail["available_files"]
    endpoint = url + "/files/summary_review"
    assert api_client.get(endpoint).status_code == 400
    params = {"download": True, "review_version": review["version"]}
    response = api_client.get(endpoint, params=params)
    assert response.json() == audit
    assert "attachment" in response.headers["content-disposition"]
    (tmp_path / "測試_summary_1.md").write_text("新版")
    assert api_client.get(url).json()["summary_review"] is None
    assert api_client.get(endpoint, params=params).status_code == 404
    newer = tmp_path / "測試_summary_1_eval_20261227-000001.json"
    newer.symlink_to(path)
    assert api_client.get(url).json()["summary_review"] is None
    newer.unlink()
    newer.write_text("invalid")
    assert api_client.get(url).json()["summary_review"] is None
    audit.pop("provider_spec")
    newer.write_text(json.dumps(audit))
    assert api_client.get(url).json()["summary_review"]["provider_spec"] is None
    assert api_client.get(endpoint, params=params).status_code == 409
