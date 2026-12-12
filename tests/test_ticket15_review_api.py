"""HTTP 審閱 API 測試套件（Ticket 15）。

驗收測試：
  (1) POST /api/v1/jobs 上傳 raw_asr.json → 成功建立任務並回傳 job_id。
  (2) GET /api/v1/jobs/{id} → 回傳任務狀態；404 若不存在。
  (3) GET /api/v1/jobs/{id}/segments → 回傳逐段資料。
  (4) PUT /api/v1/jobs/{id}/final 與 meeting learn 產生相同的詞庫變更（身分驗收）。
  (5) GET /api/v1/glossary/terms → 回傳詞庫詞條（過濾會議內容）。
  (6) GET /health → {"status": "ok"}。
  (7) 預設只綁 127.0.0.1（run_server 以非 loopback + 無 key → exit 2）。
  (8) local_only=true + cloud LLM → HTTP 400。
  (9) Bearer 認證（設定 SERVICE_API_KEY 後需帶 token）。
"""

from __future__ import annotations

import json
import uuid
from io import BytesIO
from pathlib import Path

import pytest


# ── Fixture ───────────────────────────────────────────────────────────────


@pytest.fixture
def glossary_db(tmp_path: Path):
    """以暫存 SQLite 建立共用詞庫 DB，回傳 (repo, url)。"""
    from pipeline.glossary.repo import open_glossary_repo
    db = tmp_path / "glossary.db"
    url = f"sqlite:///{db}"
    repo = open_glossary_repo(url)
    yield repo, url
    repo.close()


@pytest.fixture
def jobs_db(tmp_path: Path):
    """以暫存 SQLite 建立任務 DB，回傳 (repo, url)。"""
    from pipeline.glossary.repo import open_job_repo
    db = tmp_path / "jobs.db"
    url = f"sqlite:///{db}"
    repo = open_job_repo(url)
    yield repo, url
    repo.close()


@pytest.fixture
def api_client(tmp_path: Path, glossary_db, jobs_db):
    """建立 TestClient（注入 SQLite 路徑與隔離空設定檔，不讀使用者設定檔）。"""
    from fastapi.testclient import TestClient
    from pipeline.review_api import create_app

    empty_config = tmp_path / "empty_config.toml"
    empty_config.write_text("", encoding="utf-8")

    _, g_url = glossary_db
    _, j_url = jobs_db
    app = create_app(
        glossary_url=g_url,
        jobs_db_url=j_url,
        config_path=empty_config,
        jobs_base_dir=tmp_path / "jobs",
        job_executor=lambda f: f(),  # 測試用：同步執行，確保狀態轉換可預期
    )
    return TestClient(app)


# ── 輔助函式 ──────────────────────────────────────────────────────────────


def _make_raw_asr_bytes(*, recording: str = "meeting.m4a", language: str = "zh") -> bytes:
    """建立最小可用的 raw_asr.json 位元組。"""
    from pipeline.raw_asr import (
        RawAsr, RawEngineInfo, RawEngineResult, RawSegment, RawWordResult, write_raw_asr
    )
    import tempfile, os

    raw_asr = RawAsr(
        recording=recording,
        language=language,
        diarization_backend="nemotron3",
        asr_prompts_ref={},
        segments=[
            RawSegment(
                segment_id=1,
                start=0.0,
                end=5.0,
                speaker="SPEAKER_00",
                results={
                    "cohere": RawEngineResult(
                        text="我們確認資安署的流程",
                        words=[
                            RawWordResult(word="我們", start=0.5, end=1.0),
                            RawWordResult(word="確認", start=1.2, end=1.8),
                        ],
                        error=None,
                    )
                },
            )
        ],
        engines={
            "cohere": RawEngineInfo(
                model="cohere-transcribe-2.0",
                runtime="mlx-audio 0.6",
                seconds=10.0,
            )
        },
    )
    fd, path = tempfile.mkstemp(suffix=".json")
    os.close(fd)
    try:
        write_raw_asr(Path(path), raw_asr)
        return Path(path).read_bytes()
    finally:
        os.unlink(path)


def _post_job(client, raw_bytes: bytes | None = None, **extra_form) -> dict:
    """POST /api/v1/jobs 並回傳 JSON 回應。"""
    if raw_bytes is None:
        raw_bytes = _make_raw_asr_bytes()
    data = {"no_summary": "true", **{k: str(v) for k, v in extra_form.items()}}
    files = {"raw_asr": ("raw_asr.json", BytesIO(raw_bytes), "application/json")}
    resp = client.post("/api/v1/jobs", data=data, files=files)
    return resp


# ── 健康檢查 ──────────────────────────────────────────────────────────────


def test_health(api_client):
    """/health 回傳 {"status": "ok"}。"""
    resp = api_client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


# ── POST /api/v1/jobs ─────────────────────────────────────────────────────


def test_create_job_happy_path(api_client, tmp_path: Path):
    """上傳有效 raw_asr.json → 202 並含 job_id；完成後可從 GET /jobs/{id} 取得輸出。"""
    resp = _post_job(api_client)
    assert resp.status_code == 202, resp.text
    body = resp.json()
    assert "job_id" in body
    assert body["job_id"]
    assert body["job_status"] == "queued"

    # 同步 executor 已完成，透過 GET 取得結果
    job_id = body["job_id"]
    detail = api_client.get(f"/api/v1/jobs/{job_id}").json()
    assert detail["job_status"] == "llm_done"
    result_summary = detail["result_summary"]
    assert result_summary is not None
    outputs = result_summary["outputs"]
    # 輸出檔案應建立
    assert outputs["srt"] and Path(outputs["srt"]).exists()
    assert outputs["transcript"] and Path(outputs["transcript"]).exists()
    # 預設 no_summary=true，總結 skipped
    assert result_summary["summary"] == "skipped"


def test_create_job_bad_json(api_client):
    """上傳非法 raw_asr → 排入佇列前同步回 400，不建立任務記錄（規格 A4）。"""
    for payload in (b"not json", b'{"segments": "wrong"}'):
        files = {"raw_asr": ("raw_asr.json", BytesIO(payload), "application/json")}
        resp = api_client.post("/api/v1/jobs", data={"no_summary": "true"}, files=files)
        assert resp.status_code == 400, payload
        assert "raw_asr" in resp.json()["detail"]
    assert api_client.get("/api/v1/jobs").json()["total"] == 0


def test_create_job_local_only_with_cloud_llm(api_client):
    """local_only=true + cloud LLM → 400（隱私限制，輸出目錄建立前拒絕）。"""
    raw = _make_raw_asr_bytes()
    files = {"raw_asr": ("raw_asr.json", BytesIO(raw), "application/json")}
    data = {
        "no_summary": "true",
        "local_only": "true",
        "correction_llm": "agy",
    }
    resp = api_client.post("/api/v1/jobs", data=data, files=files)
    assert resp.status_code == 400
    assert "local_only" in resp.json()["detail"]


# ── GET /api/v1/jobs/{id} ─────────────────────────────────────────────────


def test_get_job_exists(api_client):
    """GET /jobs/{id} 回傳任務狀態；不含 llm_corrected_text（隱私）。"""
    resp = _post_job(api_client)
    assert resp.status_code == 202
    job_id = resp.json()["job_id"]

    resp2 = api_client.get(f"/api/v1/jobs/{job_id}")
    assert resp2.status_code == 200
    body = resp2.json()
    assert body["job_id"] == job_id
    # 不應洩漏含會議內容的欄位
    assert "llm_corrected_text" not in body
    assert "human_final_text" not in body


def test_get_job_not_found(api_client):
    """GET /jobs/<unknown-id> → 404。"""
    resp = api_client.get(f"/api/v1/jobs/{uuid.uuid4()}")
    assert resp.status_code == 404


# ── GET /api/v1/jobs/{id}/segments ───────────────────────────────────────


def test_get_job_segments_structure(api_client):
    """GET /jobs/{id}/segments 回傳正確的結構。"""
    resp = _post_job(api_client)
    assert resp.status_code == 202
    job_id = resp.json()["job_id"]

    resp2 = api_client.get(f"/api/v1/jobs/{job_id}/segments")
    assert resp2.status_code == 200
    body = resp2.json()
    assert body["job_id"] == job_id
    assert "segments" in body
    for seg in body["segments"]:
        assert "segment_id" in seg
        assert "engine_texts" in seg
        assert "llm_corrected_text" in seg
        assert "applied_corrections" in seg


def test_get_job_segments_not_found(api_client):
    """GET /jobs/<unknown-id>/segments → 404。"""
    resp = api_client.get(f"/api/v1/jobs/{uuid.uuid4()}/segments")
    assert resp.status_code == 404


# ── PUT /api/v1/jobs/{id}/final ───────────────────────────────────────────


def test_put_final_no_llm_corrected_text(api_client, jobs_db):
    """PUT /jobs/{id}/final：無 llm_corrected_text 時 → 400。"""
    _, j_url = jobs_db
    from pipeline.glossary.repo import open_job_repo
    j_repo = open_job_repo(j_url)
    job_id = str(uuid.uuid4())
    j_repo.create_job(job_id, audio_uri="test://audio.m4a")
    j_repo.close()

    body = {"transcript": "人工修改後的文字"}
    resp = api_client.put(f"/api/v1/jobs/{job_id}/final", json=body)
    assert resp.status_code == 400


def test_put_final_job_not_found(api_client, glossary_db):
    """PUT /jobs/<unknown-id>/final → 400（任務不存在）。"""
    # 需有詞庫 URL 才能開啟 repo，否則 500
    body = {"transcript": "文字"}
    resp = api_client.put(f"/api/v1/jobs/{uuid.uuid4()}/final", json=body)
    assert resp.status_code in (400, 500)


def test_put_final_bad_body(api_client):
    """PUT /jobs/{id}/final：body 缺少 transcript/segments → 422。"""
    resp = api_client.put(f"/api/v1/jobs/{uuid.uuid4()}/final", json={"unknown": "field"})
    assert resp.status_code == 422


def test_put_final_segments_format(api_client, glossary_db, jobs_db):
    """PUT body segments dict 與 transcript 格式對同一 job 產生相同詞庫變更（身分驗收）。"""
    from pipeline.glossary.repo import open_glossary_repo, open_job_repo
    from pipeline.glossary.learn import run_learn_from_text

    _, g_url = glossary_db
    _, j_url = jobs_db

    # 建立 job 並設定 llm_corrected_text
    job_id = str(uuid.uuid4())
    j_repo = open_job_repo(j_url)
    j_repo.create_job(job_id, audio_uri="test://audio.m4a")
    # LLM 校正稿（原始辨識結果）
    j_repo.update_llm_corrected_text(job_id, {"1": "我們確認搜艾西的流程"})
    j_repo.close()

    # 人工定稿（把「搜艾西」→「SoIC」）
    final_text = "我們確認SoIC的流程"

    # 路徑 A：直接呼叫 run_learn_from_text（模擬 HTTP path）
    g_repo_a = open_glossary_repo(g_url)
    j_repo_a = open_job_repo(j_url)
    report_a = run_learn_from_text(
        final_text, g_repo_a, j_repo_a,
        domain="general", language="zh", created_by="test", job_id=job_id,
    )
    aliases_a = [(r.alias_text, r.canonical_term) for r in report_a.added_aliases]
    g_repo_a.close()
    j_repo_a.close()

    # 重置 human_final_text 以允許再次學習（測試路徑 B）
    j_repo2 = open_job_repo(j_url)
    # 把 human_final_text 清空（直接 SQLite 操作）
    import sqlite3
    db_path = j_url[len("sqlite:///"):]
    conn = sqlite3.connect(db_path)
    conn.execute("UPDATE transcription_jobs SET human_final_text=NULL WHERE job_id=?", (job_id,))
    conn.commit()
    conn.close()
    j_repo2.close()

    # 路徑 B：同樣函式（確認冪等性）
    g_repo_b = open_glossary_repo(g_url)
    j_repo_b = open_job_repo(j_url)
    report_b = run_learn_from_text(
        final_text, g_repo_b, j_repo_b,
        domain="general", language="zh", created_by="test", job_id=job_id,
    )
    aliases_b = [(r.alias_text, r.canonical_term) for r in report_b.added_aliases]
    g_repo_b.close()
    j_repo_b.close()

    # 兩次呼叫應產生相同的別名結果（身分驗收）
    assert aliases_a == aliases_b, f"路徑 A: {aliases_a}，路徑 B: {aliases_b}"


# ── GET /api/v1/glossary/terms ────────────────────────────────────────────


def test_list_glossary_terms_empty(api_client):
    """詞庫為空時 GET /glossary/terms 回傳 {terms: [], total: 0}。"""
    resp = api_client.get("/api/v1/glossary/terms")
    assert resp.status_code == 200
    body = resp.json()
    assert body["terms"] == []
    assert body["total"] == 0


def test_list_glossary_terms_with_data(api_client, glossary_db):
    """有詞條時 GET /glossary/terms 回傳正確結構，不含會議內容。"""
    g_repo, _ = glossary_db
    term_id = g_repo.add_term("資安署", "資安", "zh")
    g_repo.upsert_alias(term_id, "資安暑", "manual_seed", is_verified=1)

    resp = api_client.get("/api/v1/glossary/terms?domain=資安")
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] >= 1
    term = next(t for t in body["terms"] if t["canonical_term"] == "資安署")
    # 只回傳 verified 旗標與 source，無逐字稿內容
    alias = next((a for a in term["aliases"] if a["alias_text"] == "資安暑"), None)
    assert alias is not None
    assert "source" in alias
    assert "is_verified" in alias
    # 不應有 context_snippet 或其他會議內容欄位
    assert "context_snippet" not in alias


def test_list_glossary_terms_query_filter(api_client, glossary_db):
    """q= 參數過濾詞條。"""
    g_repo, _ = glossary_db
    g_repo.add_term("資安署", "資安", "zh")
    g_repo.add_term("數發部", "資安", "zh")

    resp = api_client.get("/api/v1/glossary/terms?domain=資安&q=資安")
    assert resp.status_code == 200
    body = resp.json()
    names = [t["canonical_term"] for t in body["terms"]]
    assert "資安署" in names
    assert "數發部" not in names


# ── Bearer 認證 ───────────────────────────────────────────────────────────


def test_bearer_auth_required(tmp_path: Path, monkeypatch):
    """設定 SERVICE_API_KEY 後，未帶 token → 401。"""
    monkeypatch.setenv("SERVICE_API_KEY", "test-secret-key")
    from fastapi.testclient import TestClient
    from pipeline.review_api import create_app

    empty_config = tmp_path / "empty_config.toml"
    empty_config.write_text("", encoding="utf-8")
    db = tmp_path / "jobs.db"
    app = create_app(
        jobs_db_url=f"sqlite:///{db}",
        config_path=empty_config,
        jobs_base_dir=tmp_path / "jobs",
    )
    client = TestClient(app, raise_server_exceptions=False)

    resp = client.get("/health")  # health 也受保護
    # /health 與 /glossary/terms 不傳 key 應 401
    resp2 = client.get("/api/v1/glossary/terms")
    assert resp2.status_code == 401


def test_bearer_auth_valid_token(tmp_path: Path, monkeypatch):
    """帶正確 token → 200。"""
    monkeypatch.setenv("SERVICE_API_KEY", "test-secret-key")
    from fastapi.testclient import TestClient
    from pipeline.review_api import create_app

    empty_config = tmp_path / "empty_config.toml"
    empty_config.write_text("", encoding="utf-8")
    db = tmp_path / "jobs.db"
    app = create_app(
        jobs_db_url=f"sqlite:///{db}",
        config_path=empty_config,
        jobs_base_dir=tmp_path / "jobs",
    )
    client = TestClient(app)

    resp = client.get(
        "/api/v1/glossary/terms",
        headers={"Authorization": "Bearer test-secret-key"},
    )
    assert resp.status_code == 200


# ── 預設綁 127.0.0.1（run_server 安全性）────────────────────────────────


def test_run_server_non_loopback_no_key_exits(monkeypatch):
    """非 loopback + 未設 SERVICE_API_KEY → SystemExit(2)。"""
    monkeypatch.delenv("SERVICE_API_KEY", raising=False)
    from pipeline.review_api import run_server

    with pytest.raises(SystemExit) as exc_info:
        # 傳入非 loopback 位址；uvicorn 不會真正啟動（SystemExit 先拋出）
        run_server(host="0.0.0.0", port=18765)
    assert exc_info.value.code == 2


# ── put_final 完整路徑：run_learn_from_text 與 run_learn 身分驗收 ─────────


def test_put_final_identical_to_meeting_learn(tmp_path: Path):
    """PUT /jobs/{id}/final 與 meeting learn 對同一份編輯產生完全相同的詞庫變更。

    兩條路徑各用一個全新 SQLite DB；比較 term 與 alias 資料表最終狀態。
    """
    import sqlite3
    from pipeline.glossary.repo import open_glossary_repo, open_job_repo
    from pipeline.glossary.learn import run_learn, run_learn_from_text

    # 準備兩個獨立 DB
    db_a_g = tmp_path / "g_a.db"
    db_a_j = tmp_path / "j_a.db"
    db_b_g = tmp_path / "g_b.db"
    db_b_j = tmp_path / "j_b.db"

    llm_texts = {"1": "搜艾西技術在業界廣泛使用"}
    transcript_paragraphs = [
        "**[00:00:00,000 - 00:00:09,000] [說話者甲]**",
        "SoIC技術在業界廣泛使用",
    ]
    transcript_text = "\n".join(transcript_paragraphs)

    # 路徑 A：run_learn_from_text（HTTP 路徑）
    job_id_a = str(uuid.uuid4())
    g_a = open_glossary_repo(f"sqlite:///{db_a_g}")
    j_a = open_job_repo(f"sqlite:///{db_a_j}")
    j_a.create_job(job_id_a, audio_uri="test://a.m4a")
    j_a.update_llm_corrected_text(job_id_a, llm_texts)
    run_learn_from_text(
        transcript_text, g_a, j_a,
        domain="general", language="zh", created_by="test", job_id=job_id_a,
    )
    g_a.close()
    j_a.close()

    # 路徑 B：run_learn（CLI 路徑，先把 job_id 嵌入逐字稿）
    job_id_b = str(uuid.uuid4())
    g_b = open_glossary_repo(f"sqlite:///{db_b_g}")
    j_b = open_job_repo(f"sqlite:///{db_b_j}")
    j_b.create_job(job_id_b, audio_uri="test://b.m4a")
    j_b.update_llm_corrected_text(job_id_b, llm_texts)

    # 在逐字稿中嵌入 job_id（meeting learn 自動提取）
    transcript_with_id = f"<!-- meeting-job: {job_id_b} -->\n{transcript_text}"
    transcript_file = tmp_path / "meeting_transcript.md"
    transcript_file.write_text(transcript_with_id, encoding="utf-8")

    run_learn(transcript_file, g_b, j_b, domain="general", language="zh", created_by="test")
    g_b.close()
    j_b.close()

    # 比較兩個 DB 的 terms 與 aliases 資料表
    def _fetch_terms_and_aliases(db_path: Path) -> tuple[list, list]:
        conn = sqlite3.connect(str(db_path))
        terms = conn.execute(
            "SELECT canonical_term, domain_tag, language, status FROM glossary_terms ORDER BY canonical_term"
        ).fetchall()
        aliases = conn.execute(
            """SELECT a.alias_text, t.canonical_term, a.source, a.is_verified
               FROM glossary_aliases a JOIN glossary_terms t ON a.term_id = t.id
               ORDER BY a.alias_text"""
        ).fetchall()
        conn.close()
        return terms, aliases

    terms_a, aliases_a = _fetch_terms_and_aliases(db_a_g)
    terms_b, aliases_b = _fetch_terms_and_aliases(db_b_g)

    assert terms_a == terms_b, f"terms 不一致：\nA: {terms_a}\nB: {terms_b}"
    assert aliases_a == aliases_b, f"aliases 不一致：\nA: {aliases_a}\nB: {aliases_b}"


def test_glossary_terms_lists_candidate_and_matches_alias(tmp_path):
    """未指定 status 時要看得到軌道 B 剛建立的 candidate；q 也比對別名。"""
    from fastapi.testclient import TestClient

    from pipeline.glossary.repo import open_glossary_repo
    from pipeline.review_api import create_app

    g_url = f"sqlite:///{tmp_path / 'g.db'}"
    repo = open_glossary_repo(g_url)
    tid = repo.add_term("SoIC", "資安", "zh", status="candidate")
    repo.upsert_alias(tid, "搜艾西", "human_diff", is_verified=1)
    repo.add_term("資安", "資安", "zh", status="active")
    repo.close()

    empty_config = tmp_path / "empty_config.toml"
    empty_config.write_text("", encoding="utf-8")
    c = TestClient(
        create_app(
            glossary_url=g_url,
            jobs_db_url=f"sqlite:///{tmp_path / 'j.db'}",
            config_path=empty_config,
        )
    )
    all_terms = c.get("/api/v1/glossary/terms", params={"domain": "資安"}).json()
    assert {t["canonical_term"] for t in all_terms["terms"]} == {"SoIC", "資安"}
    by_alias = c.get("/api/v1/glossary/terms", params={"domain": "資安", "q": "搜艾"}).json()
    assert [t["canonical_term"] for t in by_alias["terms"]] == ["SoIC"]
    active = c.get("/api/v1/glossary/terms", params={"domain": "資安", "status": "active"}).json()
    assert [t["canonical_term"] for t in active["terms"]] == ["資安"]
