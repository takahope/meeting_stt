"""Ticket 43：說話者重新命名與重新匯出測試。

驗收重點：
- PUT /api/v1/jobs/{id}/speakers 重新匯出逐字稿、字幕；原本有 docx 時也重匯出
- human_reviewed 時使用 human_final_text；否則使用現有逐字稿
- 只在 jobs_base_dir 底下原子覆寫，覆寫前保留 .prev
- CLI 輸出目錄（非 jobs_base_dir 底下）的規則不受影響：回 500
- 未知說話者標籤 → 400
- 任務不存在 → 404
- 任務仍在執行中 → 409
- 同步更新 request_params.speakers
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path

import pytest


# ── 輔助：建立最小 raw_asr.json ──────────────────────────────────────────────

_RAW_ASR_TEMPLATE = {
    "schema_version": 1,
    "recording": "test_audio.m4a",
    "language": "zh",
    "diarization_backend": "nemotron3",
    "segments": [
        {
            "segment_id": 0,
            "start": 0.0,
            "end": 3.0,
            "speaker": "SPEAKER_00",
            "results": {
                "cohere": {"text": "大家好", "error": None}
            },
        },
        {
            "segment_id": 1,
            "start": 3.5,
            "end": 7.0,
            "speaker": "SPEAKER_01",
            "results": {
                "cohere": {"text": "謝謝大家", "error": None}
            },
        },
    ],
}


def _make_app(tmp_path: Path, job_executor=None):
    """建立隔離的測試 App 實例（使用真正的 SqliteJobRepo，不 mock）。"""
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
    ), j_url


def _create_job_with_files(
    tmp_path: Path,
    j_url: str,
    *,
    job_status: str = "llm_done",
    speakers: str | None = None,
    human_final_text: str | None = None,
    transcript_content: str | None = None,
    srt_content: str | None = None,
    make_docx: bool = False,
) -> tuple[str, Path]:
    """在 jobs_base_dir 底下建立任務目錄與模擬產物。"""
    from pipeline.glossary.repo import open_job_repo

    job_id = str(uuid.uuid4())
    job_dir = tmp_path / "jobs" / job_id
    job_dir.mkdir(parents=True, exist_ok=True)

    # 寫入 raw_asr.json
    raw_asr_path = job_dir / "raw_asr.json"
    raw_asr_path.write_text(json.dumps(_RAW_ASR_TEMPLATE), encoding="utf-8")

    # 寫入模擬的逐字稿與字幕
    transcript_text = transcript_content or (
        "<!-- meeting-job: " + job_id + " -->\n"
        "**[00:00:00,000 - 00:00:03,000] [SPEAKER_00]**\n大家好\n\n"
        "**[00:00:03,500 - 00:00:07,000] [SPEAKER_01]**\n謝謝大家\n"
    )
    transcript_path = job_dir / "test_audio_transcript.md"
    transcript_path.write_text(transcript_text, encoding="utf-8")

    srt_text = srt_content or (
        "1\n00:00:00,000 --> 00:00:03,000\n[SPEAKER_00] 大家好\n\n"
        "2\n00:00:03,500 --> 00:00:07,000\n[SPEAKER_01] 謝謝大家\n"
    )
    srt_path = job_dir / "test_audio.srt"
    srt_path.write_text(srt_text, encoding="utf-8")

    if make_docx:
        docx_path = job_dir / "test_audio_transcript.docx"
        docx_path.write_bytes(b"PK fake docx")  # 假 docx

    # 建立 DB 記錄
    j_repo = open_job_repo(j_url)
    req_params: dict = {
        "timing_engine": "cohere",
        "speakers": speakers,
        "language": "zh",
        "no_summary": True,
        "no_correction": False,
        "docx": make_docx,
        "domain": "資安",
        "created_by": "tester",
    }
    j_repo.create_job(
        job_id,
        audio_uri="test_audio.m4a",
        domain_tag="資安",
        raw_asr_path=str(raw_asr_path),
        job_status=job_status,
        request_params=json.dumps(req_params, ensure_ascii=False),
    )
    j_repo.update_transcript_path(job_id, str(transcript_path))

    if job_status == "human_reviewed" and human_final_text:
        j_repo.update_final_text(job_id, human_final_text)
    elif job_status == "llm_done":
        j_repo.update_llm_corrected_text(job_id, {"0": "大家好", "1": "謝謝大家"})

    j_repo.close()
    return job_id, job_dir


# ═══════════════════════════════════════════════════════════════════════════════
# 核心功能測試
# ═══════════════════════════════════════════════════════════════════════════════


def test_speaker_rename_basic_llm_done(tmp_path: Path) -> None:
    """llm_done 任務：PUT /speakers 正確替換 SRT 與逐字稿中的標籤。"""
    from fastapi.testclient import TestClient

    app, j_url = _make_app(tmp_path)
    job_id, job_dir = _create_job_with_files(tmp_path, j_url, job_status="llm_done")

    client = TestClient(app)
    resp = client.put(
        f"/api/v1/jobs/{job_id}/speakers",
        json={"SPEAKER_00": "王經理", "SPEAKER_01": "李主任"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["job_id"] == job_id
    assert body["speakers"] == {"SPEAKER_00": "王經理", "SPEAKER_01": "李主任"}
    assert "transcript" in body["re_exported_kinds"]
    assert "srt" in body["re_exported_kinds"]

    # 驗證檔案內容已替換
    transcript_path = job_dir / "test_audio_transcript.md"
    srt_path = job_dir / "test_audio.srt"
    assert "[王經理]" in transcript_path.read_text(encoding="utf-8")
    assert "[SPEAKER_00]" not in transcript_path.read_text(encoding="utf-8")
    assert "[李主任]" in srt_path.read_text(encoding="utf-8")
    assert "[SPEAKER_01]" not in srt_path.read_text(encoding="utf-8")


def test_speaker_rename_creates_prev_backup(tmp_path: Path) -> None:
    """覆寫前應先備份舊檔為 .prev；只保留一份 .prev。"""
    from fastapi.testclient import TestClient

    app, j_url = _make_app(tmp_path)
    job_id, job_dir = _create_job_with_files(tmp_path, j_url, job_status="llm_done")

    client = TestClient(app)
    # 第一次重新命名 → 應產生 .prev
    resp = client.put(
        f"/api/v1/jobs/{job_id}/speakers",
        json={"SPEAKER_00": "王經理"},
    )
    assert resp.status_code == 200, resp.text

    transcript_prev = job_dir / "test_audio_transcript.md.prev"
    srt_prev = job_dir / "test_audio.srt.prev"
    assert transcript_prev.is_file(), ".prev 備份應存在"
    assert srt_prev.is_file(), ".prev 備份應存在"
    # .prev 應含原始標籤
    assert "[SPEAKER_00]" in transcript_prev.read_text(encoding="utf-8")

    # 第二次重新命名 → .prev 應被覆寫（只保留一份）
    resp2 = client.put(
        f"/api/v1/jobs/{job_id}/speakers",
        json={"SPEAKER_00": "張總"},
    )
    assert resp2.status_code == 200, resp2.text
    # 只有一份 .prev
    prev_files = list(job_dir.glob("*.prev"))
    transcript_prevs = [f for f in prev_files if "transcript" in f.name]
    assert len(transcript_prevs) == 1, "只應保留一份 .prev 備份"


def test_speaker_rename_keeps_transcript_structure_for_segments_mode_final(tmp_path: Path) -> None:
    """工作台以 segments 模式定稿時，human_final_text 是各段以空格串接的純文字（無標頭）。
    改名必須作用在磁碟上的逐字稿檔，不可用這段純文字覆寫，否則逐字稿失去時間與說話者標頭。"""
    from fastapi.testclient import TestClient

    app, j_url = _make_app(tmp_path)
    job_id, job_dir = _create_job_with_files(
        tmp_path, j_url,
        job_status="human_reviewed",
        human_final_text="大家好，我已修正這段文字。 謝謝大家，以下是修正版。",
    )
    resp = TestClient(app).put(
        f"/api/v1/jobs/{job_id}/speakers",
        json={"SPEAKER_00": "王經理", "SPEAKER_01": "李主任"},
    )
    assert resp.status_code == 200, resp.text
    text = (job_dir / "test_audio_transcript.md").read_text(encoding="utf-8")
    assert "**[00:00:00,000 - 00:00:03,000] [王經理]**" in text
    assert "**[00:00:03,500 - 00:00:07,000] [李主任]**" in text


def _put(app, job_id, body):
    from fastapi.testclient import TestClient

    return TestClient(app).put(f"/api/v1/jobs/{job_id}/speakers", json=body)


def test_speaker_rename_swap_names(tmp_path: Path) -> None:
    """兩位說話者對調名稱：不可因依序字串替換而變成同一個名字。"""
    app, j_url = _make_app(tmp_path)
    job_id, job_dir = _create_job_with_files(
        tmp_path, j_url, speakers="SPEAKER_00=王經理,SPEAKER_01=李主任",
        transcript_content=(
            "**[00:00:00,000 - 00:00:03,000] [王經理]**\n大家好\n\n"
            "**[00:00:03,500 - 00:00:07,000] [李主任]**\n謝謝大家\n"
        ),
        srt_content=(
            "1\n00:00:00,000 --> 00:00:03,000\n[王經理] 大家好\n\n"
            "2\n00:00:03,500 --> 00:00:07,000\n[李主任] 謝謝大家\n"
        ),
    )
    assert _put(app, job_id, {"SPEAKER_00": "李主任", "SPEAKER_01": "王經理"}).status_code == 200
    srt = (job_dir / "test_audio.srt").read_text(encoding="utf-8")
    assert "[李主任] 大家好" in srt and "[王經理] 謝謝大家" in srt


def test_speaker_rename_partial_body_keeps_other_names(tmp_path: Path) -> None:
    """只改一位說話者時，其他人的既有名稱必須保留（檔案與 request_params 都要）。"""
    app, j_url = _make_app(tmp_path)
    job_id, job_dir = _create_job_with_files(tmp_path, j_url)
    assert _put(app, job_id, {"SPEAKER_00": "王經理", "SPEAKER_01": "李主任"}).status_code == 200
    assert _put(app, job_id, {"SPEAKER_00": "王總"}).status_code == 200
    srt = (job_dir / "test_audio.srt").read_text(encoding="utf-8")
    assert "[王總] 大家好" in srt and "[李主任] 謝謝大家" in srt
    # 再改李主任，仍能正確定位（request_params 保留了 SPEAKER_01 的名稱）
    assert _put(app, job_id, {"SPEAKER_01": "李處長"}).status_code == 200
    srt = (job_dir / "test_audio.srt").read_text(encoding="utf-8")
    assert "[王總] 大家好" in srt and "[李處長] 謝謝大家" in srt


def test_speaker_rename_does_not_touch_body_text(tmp_path: Path) -> None:
    """內文剛好出現與說話者標籤相同的字樣時，只能改標頭，不可改內文。"""
    app, j_url = _make_app(tmp_path)
    job_id, job_dir = _create_job_with_files(
        tmp_path, j_url,
        transcript_content=(
            "**[00:00:00,000 - 00:00:03,000] [SPEAKER_00]**\n請 [SPEAKER_01] 補充\n\n"
            "**[00:00:03,500 - 00:00:07,000] [SPEAKER_01]**\n謝謝大家\n"
        ),
        srt_content=(
            "1\n00:00:00,000 --> 00:00:03,000\n[SPEAKER_00] 請 [SPEAKER_01] 補充\n\n"
            "2\n00:00:03,500 --> 00:00:07,000\n[SPEAKER_01] 謝謝大家\n"
        ),
    )
    assert _put(app, job_id, {"SPEAKER_01": "李主任"}).status_code == 200
    md = (job_dir / "test_audio_transcript.md").read_text(encoding="utf-8")
    srt = (job_dir / "test_audio.srt").read_text(encoding="utf-8")
    assert "請 [SPEAKER_01] 補充" in md and "請 [SPEAKER_01] 補充" in srt
    assert "[李主任]**" in md and "[李主任] 謝謝大家" in srt


@pytest.mark.parametrize("body", [
    {"SPEAKER_00": "王經理", "SPEAKER_01": "王經理"},
    {"SPEAKER_00": "SPEAKER_01"},
    {"SPEAKER_00": "王]經理"},
    {"SPEAKER_00": "王\n經理"},
])
def test_speaker_rename_rejects_ambiguous_names(tmp_path: Path, body) -> None:
    """同名、與其他標籤相同、含 ] 或換行的名稱會讓之後無法定位 → 400，檔案不變。"""
    app, j_url = _make_app(tmp_path)
    job_id, job_dir = _create_job_with_files(tmp_path, j_url)
    before = (job_dir / "test_audio.srt").read_text(encoding="utf-8")
    resp = _put(app, job_id, body)
    assert resp.status_code == 400, resp.text
    assert (job_dir / "test_audio.srt").read_text(encoding="utf-8") == before


def test_speaker_rename_consecutive_rename(tmp_path: Path) -> None:
    """連續兩次重新命名：第二次應正確替換（不能找舊 SPEAKER_XX 標籤，要找上次的顯示名稱）。"""
    from fastapi.testclient import TestClient

    app, j_url = _make_app(tmp_path)
    job_id, job_dir = _create_job_with_files(tmp_path, j_url, job_status="llm_done")

    client = TestClient(app)
    # 第一次：SPEAKER_00 → 王經理
    resp1 = client.put(
        f"/api/v1/jobs/{job_id}/speakers",
        json={"SPEAKER_00": "王經理"},
    )
    assert resp1.status_code == 200, resp1.text

    # 確認第一次已寫入
    transcript = (job_dir / "test_audio_transcript.md").read_text(encoding="utf-8")
    assert "[王經理]" in transcript

    # 第二次：SPEAKER_00 → 張總（此時檔案中已有 [王經理]，不再有 [SPEAKER_00]）
    resp2 = client.put(
        f"/api/v1/jobs/{job_id}/speakers",
        json={"SPEAKER_00": "張總"},
    )
    assert resp2.status_code == 200, resp2.text

    transcript2 = (job_dir / "test_audio_transcript.md").read_text(encoding="utf-8")
    assert "[張總]" in transcript2, "第二次重新命名應正確替換"
    assert "[王經理]" not in transcript2, "舊名稱應被替換"


def test_speaker_rename_updates_request_params(tmp_path: Path) -> None:
    """PUT /speakers 應同步更新 request_params.speakers，讓 segments 的 display_name 更新。

    這是一個使用真實 SqliteJobRepo 路徑的測試（非 mock）。
    """
    from fastapi.testclient import TestClient
    from pipeline.glossary.repo import open_job_repo

    app, j_url = _make_app(tmp_path)
    job_id, _ = _create_job_with_files(tmp_path, j_url, job_status="llm_done")

    client = TestClient(app)
    resp = client.put(
        f"/api/v1/jobs/{job_id}/speakers",
        json={"SPEAKER_00": "王經理", "SPEAKER_01": "李主任"},
    )
    assert resp.status_code == 200, resp.text

    # 直接驗證真實 DB 中的 request_params（使用真實的 SqliteJobRepo，非 mock）
    j_repo = open_job_repo(j_url)
    record = j_repo.get_job(job_id)
    j_repo.close()
    assert record is not None
    rp = json.loads(record["request_params"])
    # speakers 應包含新的顯示名稱
    assert rp["speakers"] is not None
    assert "SPEAKER_00=王經理" in rp["speakers"]
    assert "SPEAKER_01=李主任" in rp["speakers"]


# ═══════════════════════════════════════════════════════════════════════════════
# 錯誤處理測試
# ═══════════════════════════════════════════════════════════════════════════════


def test_speaker_rename_404_if_job_not_found(tmp_path: Path) -> None:
    """任務不存在時應回 404。"""
    from fastapi.testclient import TestClient

    app, _ = _make_app(tmp_path)
    client = TestClient(app)
    resp = client.put(
        "/api/v1/jobs/nonexistent-job-id/speakers",
        json={"SPEAKER_00": "王經理"},
    )
    assert resp.status_code == 404
    assert "nonexistent-job-id" in resp.json()["detail"]


def test_speaker_rename_409_if_running(tmp_path: Path) -> None:
    """任務仍在執行中時應回 409。"""
    from fastapi.testclient import TestClient

    app, j_url = _make_app(tmp_path)
    job_id, _ = _create_job_with_files(tmp_path, j_url, job_status="running")

    client = TestClient(app)
    resp = client.put(
        f"/api/v1/jobs/{job_id}/speakers",
        json={"SPEAKER_00": "王經理"},
    )
    assert resp.status_code == 409


def test_speaker_rename_400_unknown_label(tmp_path: Path) -> None:
    """傳入 raw_asr 中不存在的說話者標籤時應回 400。"""
    from fastapi.testclient import TestClient

    app, j_url = _make_app(tmp_path)
    job_id, _ = _create_job_with_files(tmp_path, j_url, job_status="llm_done")

    client = TestClient(app)
    resp = client.put(
        f"/api/v1/jobs/{job_id}/speakers",
        json={"SPEAKER_99": "幽靈"},  # 不存在的標籤
    )
    assert resp.status_code == 400
    assert "SPEAKER_99" in resp.json()["detail"]


def test_speaker_rename_refuses_path_outside_jobs_base_dir(tmp_path: Path) -> None:
    """輸出目錄在 jobs_base_dir 以外時應回 500，確保路徑安全性。

    這個測試驗證 _atomic_write_jobs_dir 的路徑守衛邏輯（使用真實預設路徑，非 mock）。
    """
    from fastapi.testclient import TestClient
    from pipeline.glossary.repo import open_job_repo

    # 建立一個不同的 jobs_base_dir（與實際任務目錄不同）
    actual_jobs_dir = tmp_path / "actual_jobs"
    declared_jobs_dir = tmp_path / "declared_jobs"  # app 宣告的 base dir（較小的目錄）

    actual_jobs_dir.mkdir(parents=True)
    declared_jobs_dir.mkdir(parents=True)

    j_url = f"sqlite:///{tmp_path / 'jobs.db'}"
    open_job_repo(j_url).close()
    empty_cfg = tmp_path / "empty_config.toml"
    empty_cfg.write_text("", encoding="utf-8")

    from pipeline.review_api import create_app
    app = create_app(
        jobs_db_url=j_url,
        config_path=empty_cfg,
        jobs_base_dir=declared_jobs_dir,  # App 宣告使用 declared_jobs_dir
        secrets_path=tmp_path / "secrets.toml",
        job_executor=lambda t: t(),
    )

    # 手動在 actual_jobs_dir（不在 declared_jobs_dir 底下）建立任務檔案
    job_id = str(uuid.uuid4())
    job_dir = actual_jobs_dir / job_id
    job_dir.mkdir(parents=True, exist_ok=True)

    raw_asr_path = job_dir / "raw_asr.json"
    raw_asr_path.write_text(json.dumps(_RAW_ASR_TEMPLATE), encoding="utf-8")

    transcript_path = job_dir / "test_audio_transcript.md"
    transcript_path.write_text("[SPEAKER_00] 大家好\n", encoding="utf-8")

    srt_path = job_dir / "test_audio.srt"
    srt_path.write_text("[SPEAKER_00] 大家好\n", encoding="utf-8")

    j_repo = open_job_repo(j_url)
    j_repo.create_job(
        job_id,
        audio_uri="test_audio.m4a",
        raw_asr_path=str(raw_asr_path),
        job_status="llm_done",
    )
    j_repo.update_transcript_path(job_id, str(transcript_path))
    j_repo.close()

    client = TestClient(app)
    resp = client.put(
        f"/api/v1/jobs/{job_id}/speakers",
        json={"SPEAKER_00": "王經理"},
    )
    # 目標路徑在 actual_jobs_dir（不在 declared_jobs_dir 底下）→ 500
    assert resp.status_code == 500, f"期望 500，得到 {resp.status_code}：{resp.text}"
    assert "安全性" in resp.json()["detail"] or "路徑" in resp.json()["detail"]


def test_speaker_rename_clear_name_reverts_to_label(tmp_path: Path) -> None:
    """空字串 → 清除顯示名稱，恢復為原始說話者標籤。"""
    from fastapi.testclient import TestClient

    app, j_url = _make_app(tmp_path)
    # 先設定顯示名稱
    job_id, job_dir = _create_job_with_files(
        tmp_path, j_url,
        job_status="llm_done",
        speakers="SPEAKER_00=王經理",
        transcript_content=(
            "**[00:00:00,000 - 00:00:03,000] [王經理]**\n大家好\n\n"
            "**[00:00:03,500 - 00:00:07,000] [SPEAKER_01]**\n謝謝大家\n"
        ),
        srt_content=(
            "1\n00:00:00,000 --> 00:00:03,000\n[王經理] 大家好\n\n"
            "2\n00:00:03,500 --> 00:00:07,000\n[SPEAKER_01] 謝謝大家\n"
        ),
    )

    client = TestClient(app)
    resp = client.put(
        f"/api/v1/jobs/{job_id}/speakers",
        json={"SPEAKER_00": ""},  # 清除
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    # speakers 映射不應包含 SPEAKER_00（已清除）
    assert "SPEAKER_00" not in body["speakers"]

    # 檔案中應恢復為 SPEAKER_00
    transcript = (job_dir / "test_audio_transcript.md").read_text(encoding="utf-8")
    assert "[SPEAKER_00]" in transcript
    assert "[王經理]" not in transcript


def test_speaker_rename_matches_real_exporter_output(tmp_path: Path) -> None:
    """以真正的 pipeline.exporters 產生檔案，確認改名的錨定規則對得上實際格式（含 job 註解行與兩行字幕）。"""
    from pipeline.exporters import export_srt, export_transcript_md
    from pipeline.models import SubtitleCue

    app, j_url = _make_app(tmp_path)
    job_id, job_dir = _create_job_with_files(tmp_path, j_url)
    cues = [
        SubtitleCue(index=1, start=0.0, end=3.0, speaker="SPEAKER_00",
                    tokens=tuple("大家好今天討論零信任架構的導入時程與分工安排")),
        SubtitleCue(index=2, start=3.5, end=7.0, speaker="SPEAKER_01", tokens=tuple("謝謝大家")),
    ]
    export_srt(cues, job_dir / "test_audio.srt", {"SPEAKER_00": "主持人"})
    export_transcript_md(cues, job_dir / "test_audio_transcript.md", {"SPEAKER_00": "主持人"}, job_id=job_id)
    from pipeline.glossary.repo import open_job_repo

    repo = open_job_repo(j_url)
    repo.update_request_params(job_id, json.dumps({"speakers": "SPEAKER_00=主持人"}, ensure_ascii=False))
    repo.close()

    assert _put(app, job_id, {"SPEAKER_00": "王經理", "SPEAKER_01": "李主任"}).status_code == 200
    srt = (job_dir / "test_audio.srt").read_text(encoding="utf-8")
    md = (job_dir / "test_audio_transcript.md").read_text(encoding="utf-8")
    assert "主持人" not in srt and "主持人" not in md
    assert srt.count("[王經理] ") == 1 and srt.count("[李主任] ") == 1
    assert md.count("[王經理]**") == 1 and md.count("[李主任]**") == 1
