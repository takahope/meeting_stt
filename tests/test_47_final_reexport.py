"""Ticket 47：送出人工定稿時重新匯出逐字稿、字幕與 docx 測試。

驗收重點：
- segments 模式：部分段落定稿覆蓋 llm_corrected_text（未送段沿用），重用 import_service 路徑投影並匯出 srt + transcript.md（以及原本有 docx 時一併重建）
- transcript 模式：原子寫入 transcript.md（及 docx）；srt 不變，warnings 註明字幕未更新
- 沿用 request_params.speakers（含 ticket 43 改名後的名稱）
- 只在 jobs_base_dir 內寫檔，原子寫入並保留 .prev；在 jobs_base_dir 以外只學習不寫檔並加 warning
- PutJobFinalResponse 含 re_exported_kinds 與 warnings
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path

import pytest


_RAW_ASR_DICT = {
    "schema_version": 1,
    "recording": "sec_weekly.m4a",
    "language": "zh",
    "diarization_backend": "nemotron3",
    "segments": [
        {
            "segment_id": 0,
            "start": 0.0,
            "end": 3.0,
            "speaker": "SPEAKER_00",
            "results": {
                "cohere": {
                    "text": "今天檢查端點偵測規則",
                    "words": [
                        {"word": "今天", "start": 0.1, "end": 0.6},
                        {"word": "檢查", "start": 0.7, "end": 1.2},
                        {"word": "端點", "start": 1.3, "end": 1.8},
                        {"word": "偵測", "start": 1.9, "end": 2.4},
                        {"word": "規則", "start": 2.5, "end": 2.9},
                    ],
                    "error": None,
                }
            },
        },
        {
            "segment_id": 1,
            "start": 3.5,
            "end": 7.0,
            "speaker": "SPEAKER_01",
            "results": {
                "cohere": {
                    "text": "我們確認搜艾西的流程",
                    "words": [
                        {"word": "我們", "start": 3.6, "end": 4.1},
                        {"word": "確認", "start": 4.2, "end": 4.8},
                        {"word": "搜艾西", "start": 4.9, "end": 5.8},
                        {"word": "的", "start": 5.9, "end": 6.2},
                        {"word": "流程", "start": 6.3, "end": 6.9},
                    ],
                    "error": None,
                }
            },
        },
    ],
}


def _make_app(tmp_path: Path):
    """建立隔離的測試 App（同步執行器，真實 SQLite 與真實匯出）。"""
    from fastapi.testclient import TestClient
    from pipeline.glossary.repo import open_glossary_repo, open_job_repo
    from pipeline.review_api import create_app

    g_url = f"sqlite:///{tmp_path / 'glossary.db'}"
    j_url = f"sqlite:///{tmp_path / 'jobs.db'}"
    open_glossary_repo(g_url).close()
    open_job_repo(j_url).close()

    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text("", encoding="utf-8")

    app = create_app(
        glossary_url=g_url,
        jobs_db_url=j_url,
        config_path=cfg_path,
        jobs_base_dir=tmp_path / "jobs",
        secrets_path=tmp_path / "secrets.toml",
        job_executor=lambda task: task(),
    )
    return TestClient(app), g_url, j_url


def _create_job_via_api(
    client,
    *,
    speakers: str | None = None,
    docx: bool = False,
) -> str:
    """透過真實 POST /api/v1/jobs 建立並同步跑完 import_service 匯出流程。"""
    raw_bytes = json.dumps(_RAW_ASR_DICT, ensure_ascii=False).encode("utf-8")
    data: dict[str, str] = {
        "timing_engine": "cohere",
        "language": "zh",
        "no_summary": "true",
        "no_correction": "true",
        "docx": "true" if docx else "false",
    }
    if speakers is not None:
        data["speakers"] = speakers

    resp = client.post(
        "/api/v1/jobs",
        files={"raw_asr": ("sec_weekly.json", raw_bytes, "application/json")},
        data=data,
    )
    assert resp.status_code == 202, resp.text
    return resp.json()["job_id"]


def test_put_final_segments_reexports_transcript_and_srt_via_real_import(tmp_path: Path) -> None:
    """送出部分 segments 定稿後，應以真實匯出路徑更新 transcript.md 與 .srt 並保留 .prev。"""
    client, _, _ = _make_app(tmp_path)
    job_id = _create_job_via_api(client)

    job_dir = tmp_path / "jobs" / job_id
    transcript_path = job_dir / "sec_weekly_transcript.md"
    srt_path = job_dir / "sec_weekly.srt"
    assert transcript_path.is_file()
    assert srt_path.is_file()

    old_transcript = transcript_path.read_text(encoding="utf-8")
    old_srt = srt_path.read_text(encoding="utf-8")
    assert "搜艾西" in old_transcript
    assert "搜艾西" in old_srt

    # 只送出有改動的第 1 段，第 0 段不送
    resp = client.put(
        f"/api/v1/jobs/{job_id}/final",
        json={"segments": {"1": "我們確認SoIC的流程"}},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert set(body["re_exported_kinds"]) == {"transcript", "srt"}
    assert body["warnings"] == []
    assert any(a["canonical_term"] == "SoIC" for a in body["added_aliases"])

    # 新逐字稿包含定稿文字、保留標頭與時間碼，未送出的第 0 段不變
    new_transcript = transcript_path.read_text(encoding="utf-8")
    assert f"<!-- meeting-job: {job_id} -->" in new_transcript
    assert "**[00:00:00,100 - 00:00:02,900] [SPEAKER_00]**" in new_transcript
    assert "今天檢查端點偵測規則" in new_transcript
    assert "[SPEAKER_01]" in new_transcript
    assert "我們確認 SoIC 的流程" in new_transcript
    assert "搜艾西" not in new_transcript

    # 新字幕亦同步更新
    new_srt = srt_path.read_text(encoding="utf-8")
    assert "[SPEAKER_00] 今天檢查端點偵測規則" in new_srt
    assert "[SPEAKER_01]" in new_srt
    assert "SoIC" in new_srt
    assert "搜艾西" not in new_srt

    # .prev 備份存在且內容為舊版
    prev_transcript = transcript_path.with_name(transcript_path.name + ".prev")
    prev_srt = srt_path.with_name(srt_path.name + ".prev")
    assert prev_transcript.is_file()
    assert prev_srt.is_file()
    assert prev_transcript.read_text(encoding="utf-8") == old_transcript
    assert prev_srt.read_text(encoding="utf-8") == old_srt


def test_put_final_segments_preserves_renamed_speakers(tmp_path: Path) -> None:
    """先透過 PUT /speakers 改名後再送定稿，重新匯出應保留新的說話者顯示名稱。"""
    client, _, _ = _make_app(tmp_path)
    job_id = _create_job_via_api(client, speakers="SPEAKER_00=主持人")

    rename_resp = client.put(
        f"/api/v1/jobs/{job_id}/speakers",
        json={"SPEAKER_00": "王經理", "SPEAKER_01": "林工程師"},
    )
    assert rename_resp.status_code == 200, rename_resp.text

    final_resp = client.put(
        f"/api/v1/jobs/{job_id}/final",
        json={"segments": {"1": "我們確認SoIC的流程"}},
    )
    assert final_resp.status_code == 200, final_resp.text
    body = final_resp.json()
    assert set(body["re_exported_kinds"]) == {"transcript", "srt"}

    job_dir = tmp_path / "jobs" / job_id
    new_transcript = (job_dir / "sec_weekly_transcript.md").read_text(encoding="utf-8")
    new_srt = (job_dir / "sec_weekly.srt").read_text(encoding="utf-8")

    assert "[王經理]" in new_transcript
    assert "[林工程師]" in new_transcript
    assert "[SPEAKER_00]" not in new_transcript
    assert "[SPEAKER_01]" not in new_transcript
    assert "SoIC" in new_transcript

    assert "[王經理]" in new_srt
    assert "[林工程師]" in new_srt
    assert "SoIC" in new_srt


def test_put_final_segments_reexports_docx_when_present(tmp_path: Path) -> None:
    """原本有產出 transcript.docx 時，送出 segments 定稿應一併重新產生並保留 .prev。"""
    pytest.importorskip("pypandoc")

    client, _, _ = _make_app(tmp_path)
    job_id = _create_job_via_api(client, docx=True)

    job_dir = tmp_path / "jobs" / job_id
    docx_path = job_dir / "sec_weekly_transcript.docx"
    assert docx_path.is_file()
    old_docx_bytes = docx_path.read_bytes()

    resp = client.put(
        f"/api/v1/jobs/{job_id}/final",
        json={"segments": {"1": "我們確認SoIC的流程"}},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert set(body["re_exported_kinds"]) == {"transcript", "srt", "transcript_docx"}

    prev_docx = docx_path.with_name(docx_path.name + ".prev")
    assert prev_docx.is_file()
    assert prev_docx.read_bytes() == old_docx_bytes
    assert docx_path.is_file()
    assert docx_path.stat().st_size > 0


def test_put_final_transcript_mode_updates_md_keeps_srt_and_warns(tmp_path: Path) -> None:
    """transcript 模式應原子寫入 transcript.md（與 docx），保持 .srt 不變並在 warnings 註明。"""
    client, _, _ = _make_app(tmp_path)
    job_id = _create_job_via_api(client)

    job_dir = tmp_path / "jobs" / job_id
    transcript_path = job_dir / "sec_weekly_transcript.md"
    srt_path = job_dir / "sec_weekly.srt"
    old_transcript = transcript_path.read_text(encoding="utf-8")
    old_srt = srt_path.read_text(encoding="utf-8")

    edited_md = (
        f"<!-- meeting-job: {job_id} -->\n"
        "**[00:00:00,100 - 00:00:02,900] [SPEAKER_00]**\n今天檢查端點偵測規則\n\n"
        "**[00:00:03,600 - 00:00:06,900] [SPEAKER_01]**\n我們確認SoIC的流程\n"
    )
    resp = client.put(
        f"/api/v1/jobs/{job_id}/final",
        json={"transcript": edited_md},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["re_exported_kinds"] == ["transcript"]
    assert any("字幕" in w or "srt" in w.lower() for w in body["warnings"])

    assert transcript_path.read_text(encoding="utf-8") == edited_md
    assert transcript_path.with_name(transcript_path.name + ".prev").read_text(encoding="utf-8") == old_transcript
    # srt 不變且未產生 .srt.prev
    assert srt_path.read_text(encoding="utf-8") == old_srt
    assert not srt_path.with_name(srt_path.name + ".prev").exists()


def test_put_final_outside_jobs_base_dir_learns_only_and_warns(tmp_path: Path) -> None:
    """任務檔案在 jobs_base_dir 以外（CLI 輸出）時，只學習不寫檔並在 warnings 註明。"""
    from pipeline.import_service import ImportRawRequest, run_import_raw

    client, g_url, j_url = _make_app(tmp_path)

    cli_dir = tmp_path / "cli_out"
    cli_dir.mkdir()
    raw_path = cli_dir / "sec_weekly.json"
    raw_path.write_text(json.dumps(_RAW_ASR_DICT, ensure_ascii=False), encoding="utf-8")

    job_id = str(uuid.uuid4())
    res = run_import_raw(
        ImportRawRequest(
            raw_asr_path=raw_path,
            output_dir=cli_dir,
            timing_engine="cohere",
            language="zh",
            no_summary=True,
            no_correction=True,
            glossary_url=g_url,
            jobs_db_url=j_url,
            job_id=job_id,
            json_output=True,
        )
    )
    assert res.exit_code == 0
    cli_transcript = Path(res.outputs["transcript"])
    cli_srt = Path(res.outputs["srt"])
    orig_transcript = cli_transcript.read_text(encoding="utf-8")
    orig_srt = cli_srt.read_text(encoding="utf-8")

    resp = client.put(
        f"/api/v1/jobs/{job_id}/final",
        json={"segments": {"1": "我們確認SoIC的流程"}},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert any(a["canonical_term"] == "SoIC" for a in body["added_aliases"])
    assert body["re_exported_kinds"] == []
    assert any("jobs_base_dir" in w or "未重新匯出" in w or "未寫檔" in w for w in body["warnings"])

    # CLI 輸出目錄完全不被修改
    assert cli_transcript.read_text(encoding="utf-8") == orig_transcript
    assert cli_srt.read_text(encoding="utf-8") == orig_srt
    assert not cli_transcript.with_name(cli_transcript.name + ".prev").exists()


def test_put_final_reexport_failure_after_learning_returns_200_with_warning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """詞庫學習已寫入後重新匯出才失敗：不可回 500（前端會誤判而重送、造成重複學習），改以 warnings 回報。"""
    import pipeline.import_service as import_service

    client, _, _ = _make_app(tmp_path)
    job_id = _create_job_via_api(client)
    transcript_path = tmp_path / "jobs" / job_id / "sec_weekly_transcript.md"
    old_transcript = transcript_path.read_text(encoding="utf-8")

    def _boom(*_args, **_kwargs):
        raise RuntimeError("投影失敗（測試）")

    monkeypatch.setattr(import_service, "project_and_export_cues", _boom)

    resp = client.put(
        f"/api/v1/jobs/{job_id}/final",
        json={"segments": {"1": "我們確認SoIC的流程"}},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert any(a["canonical_term"] == "SoIC" for a in body["added_aliases"])
    assert body["re_exported_kinds"] == []
    assert any("重新匯出失敗" in w and "投影失敗（測試）" in w for w in body["warnings"])
    assert transcript_path.read_text(encoding="utf-8") == old_transcript
