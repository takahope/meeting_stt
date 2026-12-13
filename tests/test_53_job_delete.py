"""Ticket 53：工作台任務批次刪除與單筆刪除整合測試。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest


@pytest.fixture
def _db_urls(tmp_path: Path) -> tuple[str, str]:
    from pipeline.glossary.repo import open_glossary_repo, open_job_repo

    g_url = f"sqlite:///{tmp_path / 'glossary.db'}"
    j_url = f"sqlite:///{tmp_path / 'jobs.db'}"
    open_glossary_repo(g_url).close()
    open_job_repo(j_url).close()
    return g_url, j_url


def test_repo_delete_job_cascades_corrections_and_preserves_glossary(
    _db_urls: tuple[str, str],
) -> None:
    """delete_job 應刪除任務主表、外鍵級聯清除 correction_logs，且不動 glossary.db。"""
    from pipeline.glossary.repo import open_glossary_repo, open_job_repo

    g_url, j_url = _db_urls
    g_repo = open_glossary_repo(g_url)
    term_id = g_repo.add_term("零信任架構", domain_tag="資安", language="zh")
    g_repo.upsert_alias(term_id, "靈信任架構", source="human_diff", is_verified=1)
    g_repo.close()

    j_repo = open_job_repo(j_url)
    try:
        j_repo.create_job("job-del-1", audio_uri="meeting.m4a", domain_tag="資安", job_status="llm_done")
        j_repo.add_correction_log(
            job_id="job-del-1",
            segment_id=0,
            term_id=term_id,
            wrong_span="靈信任架構",
            corrected_span="零信任架構",
            context_snippet="導入靈信任架構",
            correction_source="human_diff",
            confidence=1.0,
            engine_votes={"cohere": "靈信任架構"},
        )
        assert len(j_repo.list_corrections("job-del-1")) == 1

        assert j_repo.delete_job("job-del-1") is True
        assert j_repo.get_job("job-del-1") is None
        assert j_repo.list_corrections("job-del-1") == []
        assert j_repo.delete_job("job-del-1") is False
    finally:
        j_repo.close()

    g_repo2 = open_glossary_repo(g_url)
    try:
        term = g_repo2.get_term(term_id)
        assert term is not None
        assert term.canonical_term == "零信任架構"
        aliases = g_repo2.list_aliases(term_id)
        assert len(aliases) == 1
        assert aliases[0].alias_text == "靈信任架構"
    finally:
        g_repo2.close()


def _make_app_and_client(tmp_path: Path, g_url: str, j_url: str, *, job_executor=None):
    from fastapi.testclient import TestClient
    from pipeline.review_api import create_app

    cfg = tmp_path / "config.toml"
    if not cfg.exists():
        cfg.write_text("", encoding="utf-8")

    app = create_app(
        glossary_url=g_url,
        jobs_db_url=j_url,
        config_path=cfg,
        jobs_base_dir=tmp_path / "jobs",
        secrets_path=tmp_path / "secrets.toml",
        job_executor=job_executor,
    )
    return app, TestClient(app)


def _seed_web_job(
    j_url: str,
    jobs_base: Path,
    job_id: str,
    *,
    job_status: str = "llm_done",
    stem: str = "meeting",
    term_id: int | None = None,
) -> Path:
    from pipeline.glossary.repo import open_job_repo

    job_dir = jobs_base / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    raw_asr = job_dir / f"{stem}_raw_asr.json"
    audio = job_dir / f"{stem}.m4a"
    srt = job_dir / f"{stem}.srt"
    transcript = job_dir / f"{stem}_transcript.md"
    summary = job_dir / f"{stem}_summary.md"
    docx = job_dir / f"{stem}_transcript.docx"
    for f in (raw_asr, audio, srt, transcript, summary, docx):
        f.write_text(f"dummy:{f.name}", encoding="utf-8")

    j_repo = open_job_repo(j_url)
    try:
        j_repo.create_job(
            job_id,
            audio_uri=f"{stem}.m4a",
            domain_tag="資安",
            raw_asr_path=str(raw_asr),
            output_stem=stem,
            transcript_path=str(transcript),
            job_status=job_status,
            audio_path=str(audio),
            kind="recording",
            title=f"任務-{job_id}",
        )
        if term_id is not None:
            j_repo.add_correction_log(
                job_id=job_id,
                segment_id=0,
                term_id=term_id,
                wrong_span="靈信任",
                corrected_span="零信任",
                context_snippet="導入靈信任",
                correction_source="human_diff",
                confidence=1.0,
                engine_votes={"cohere": "靈信任"},
            )
    finally:
        j_repo.close()
    return job_dir


def test_single_delete_web_job_removes_dir_and_preserves_glossary(
    tmp_path: Path, _db_urls: tuple[str, str]
) -> None:
    """DELETE /api/v1/jobs/{id} 應移除 DB 紀錄、級聯清除修正紀錄、刪除專屬目錄並保留詞庫。"""
    from pipeline.glossary.repo import open_glossary_repo, open_job_repo

    g_url, j_url = _db_urls
    g_repo = open_glossary_repo(g_url)
    assert not hasattr(g_repo, "delete_job")
    term_id = g_repo.add_term("零信任", domain_tag="資安", language="zh")
    g_repo.upsert_alias(term_id, "靈信任", source="human_diff", is_verified=1)
    g_repo.close()

    jobs_base = tmp_path / "jobs"
    job_dir = _seed_web_job(j_url, jobs_base, "job-web-1", term_id=term_id)
    other_dir = _seed_web_job(j_url, jobs_base, "job-web-keep")

    _, client = _make_app_and_client(tmp_path, g_url, j_url, job_executor=lambda t: t())
    resp = client.delete("/api/v1/jobs/job-web-1")
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"deleted": True, "job_id": "job-web-1"}

    assert not job_dir.exists()
    assert other_dir.is_dir()

    j_repo = open_job_repo(j_url)
    try:
        assert j_repo.get_job("job-web-1") is None
        assert j_repo.list_corrections("job-web-1") == []
        assert j_repo.get_job("job-web-keep") is not None
    finally:
        j_repo.close()

    g_repo2 = open_glossary_repo(g_url)
    try:
        assert g_repo2.get_term(term_id) is not None
        assert len(g_repo2.list_aliases(term_id)) == 1
    finally:
        g_repo2.close()


def test_single_delete_external_cli_job_keeps_external_files(
    tmp_path: Path, _db_urls: tuple[str, str]
) -> None:
    """刪除外部 CLI 任務時只刪 DB 紀錄，絕不刪除 jobs_base_dir 之外的原始檔案。"""
    from pipeline.glossary.repo import open_job_repo

    g_url, j_url = _db_urls
    ext_dir = tmp_path / "eval_runs" / "run-01"
    ext_dir.mkdir(parents=True)
    ext_transcript = ext_dir / "ext_transcript.md"
    ext_raw = ext_dir / "ext_raw_asr.json"
    ext_audio = ext_dir / "ext.m4a"
    ext_transcript.write_text("# 外部逐字稿\n", encoding="utf-8")
    ext_raw.write_text("{}", encoding="utf-8")
    ext_audio.write_bytes(b"audio")

    j_repo = open_job_repo(j_url)
    try:
        j_repo.create_job(
            "job-cli-1",
            audio_uri=str(ext_audio),
            domain_tag="資安",
            raw_asr_path=str(ext_raw),
            output_stem="ext",
            transcript_path=str(ext_transcript),
            job_status="llm_done",
            audio_path=str(ext_audio),
        )
    finally:
        j_repo.close()

    _, client = _make_app_and_client(tmp_path, g_url, j_url, job_executor=lambda t: t())
    resp = client.delete("/api/v1/jobs/job-cli-1")
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"deleted": True, "job_id": "job-cli-1"}

    assert ext_transcript.is_file()
    assert ext_raw.is_file()
    assert ext_audio.is_file()

    j_repo2 = open_job_repo(j_url)
    try:
        assert j_repo2.get_job("job-cli-1") is None
    finally:
        j_repo2.close()


def test_single_delete_not_found_and_active_conflicts(
    tmp_path: Path, _db_urls: tuple[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """不存在回 404；queued、running 與正在補產會議總結回 409；補產失敗仍可刪除。"""
    import threading
    import pipeline.summarizer as summarizer_mod

    g_url, j_url = _db_urls
    jobs_base = tmp_path / "jobs"
    _seed_web_job(j_url, jobs_base, "job-queued", job_status="queued")
    _seed_web_job(j_url, jobs_base, "job-running", job_status="running")
    _seed_web_job(j_url, jobs_base, "job-sum-active", job_status="llm_done")
    (jobs_base / "job-sum-active" / "meeting_summary.md").unlink()
    _seed_web_job(j_url, jobs_base, "job-sum-fail", job_status="llm_done")
    (jobs_base / "job-sum-fail" / "meeting_summary.md").unlink()

    cfg = tmp_path / "config.toml"
    cfg.write_text(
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
        if "job-sum-active" in str(t_path):
            entered.set()
            release.wait(timeout=5.0)
            s_path.write_text("# 總結\n", encoding="utf-8")
            return True
        return False

    monkeypatch.setattr(summarizer_mod, "generate_meeting_summary", _blocking_summary)

    # 先測試補產失敗可刪除（用同步 executor）
    _, sync_client = _make_app_and_client(tmp_path, g_url, j_url, job_executor=lambda t: t())
    assert sync_client.delete("/api/v1/jobs/no-such-job").status_code == 404
    assert sync_client.delete("/api/v1/jobs/job-queued").status_code == 409
    assert sync_client.delete("/api/v1/jobs/job-running").status_code == 409

    fail_sum_resp = sync_client.post("/api/v1/jobs/job-sum-fail/summarize")
    assert fail_sum_resp.status_code == 202
    assert sync_client.get("/api/v1/jobs/job-sum-fail").json()["summary_status"] == "failed"
    assert sync_client.delete("/api/v1/jobs/job-sum-fail").status_code == 200

    # 測試補產執行中（使用真實背景 worker）回 409，完成後即可刪除
    _, bg_client = _make_app_and_client(tmp_path, g_url, j_url, job_executor=None)
    try:
        sum_resp = bg_client.post("/api/v1/jobs/job-sum-active/summarize")
        assert sum_resp.status_code == 202
        assert entered.wait(timeout=3.0)

        conflict_resp = bg_client.delete("/api/v1/jobs/job-sum-active")
        assert conflict_resp.status_code == 409
        assert "補產會議總結" in conflict_resp.json()["detail"]
    finally:
        release.set()

    # 等待背景任務結束後應可正常刪除
    for _ in range(50):
        st = bg_client.get("/api/v1/jobs/job-sum-active").json().get("summary_status")
        if st is None:
            break
        threading.Event().wait(0.02)
    assert bg_client.delete("/api/v1/jobs/job-sum-active").status_code == 200


def test_batch_delete_mixed_dedup_and_path_traversal_protection(
    tmp_path: Path, _db_urls: tuple[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """POST /api/v1/jobs/batch-delete 支援去重保序、部分成功略過、空清單錯誤與路徑穿越防護。"""
    import threading
    import pipeline.summarizer as summarizer_mod
    from pipeline.glossary.repo import open_job_repo

    g_url, j_url = _db_urls
    jobs_base = tmp_path / "jobs"
    web_dir = _seed_web_job(j_url, jobs_base, "job-batch-web")
    _seed_web_job(j_url, jobs_base, "job-batch-running", job_status="running")
    _seed_web_job(j_url, jobs_base, "job-batch-sum", job_status="llm_done")
    (jobs_base / "job-batch-sum" / "meeting_summary.md").unlink()

    ext_dir = tmp_path / "external_cli"
    ext_dir.mkdir(parents=True)
    ext_file = ext_dir / "keep.txt"
    ext_file.write_text("keep-me", encoding="utf-8")

    # 測試 symlink 不會被 rmtree 追蹤刪除目標目錄
    symlink_target = tmp_path / "outside_symlink_target"
    symlink_target.mkdir(parents=True)
    (symlink_target / "important.txt").write_text("do-not-delete", encoding="utf-8")
    jobs_base.mkdir(parents=True, exist_ok=True)
    (jobs_base / "job-symlink").symlink_to(symlink_target, target_is_directory=True)

    j_repo = open_job_repo(j_url)
    try:
        j_repo.create_job(
            "job-batch-cli",
            audio_uri=str(ext_dir / "a.m4a"),
            domain_tag="資安",
            transcript_path=str(ext_file),
            job_status="llm_done",
        )
        j_repo.create_job(
            "job-symlink",
            audio_uri="sym.m4a",
            domain_tag="資安",
            job_status="llm_done",
        )
    finally:
        j_repo.close()

    cfg = tmp_path / "config.toml"
    cfg.write_text(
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

    _, client = _make_app_and_client(tmp_path, g_url, j_url, job_executor=None)

    # 驗證空白與空陣列
    assert client.post("/api/v1/jobs/batch-delete", json={"job_ids": []}).status_code == 422
    assert client.post("/api/v1/jobs/batch-delete", json={"job_ids": ["  ", ""]}).status_code == 400

    try:
        assert client.post("/api/v1/jobs/job-batch-sum/summarize").status_code == 202
        assert entered.wait(timeout=3.0)

        resp = client.post(
            "/api/v1/jobs/batch-delete",
            json={
                "job_ids": [
                    " job-batch-web ",
                    "job-batch-web",
                    "job-batch-cli",
                    "job-batch-running",
                    "job-batch-sum",
                    "nonexistent-id",
                    "../external_cli",
                    "..",
                    "job-symlink",
                    "   ",
                ]
            },
        )
    finally:
        release.set()

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["deleted_ids"] == ["job-batch-web", "job-batch-cli", "job-symlink"]
    skipped_map = {item["job_id"]: item["reason"] for item in body["skipped"]}
    assert set(skipped_map.keys()) == {
        "job-batch-running",
        "job-batch-sum",
        "nonexistent-id",
        "../external_cli",
        "..",
    }
    assert "無法刪除" in skipped_map["job-batch-running"]
    assert "無法刪除" in skipped_map["job-batch-sum"]
    assert skipped_map["nonexistent-id"] == "任務不存在"
    assert skipped_map["../external_cli"] == "任務不存在"
    assert skipped_map[".."] == "任務不存在"

    assert not web_dir.exists()
    assert ext_file.is_file()
    assert (symlink_target / "important.txt").is_file()
