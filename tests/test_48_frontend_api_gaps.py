"""Ticket 48：前端所需的後端補強測試（kind 篩選、排隊位置、E2E 測試模式）。

驗收重點：
- GET /api/v1/jobs?kind=recording|raw_asr 篩選正確（無效值回 422）
- JobOut.queue_position：queued 時為 0-based 排隊順位，其他狀態為 null，資料來自佇列追蹤
- MEETING_E2E_FAKE_TRANSCRIBE：明確 opt-in，未設定時行為不變；啟用時複製假 raw_asr.json、
  跳過 mac 環境檢查、於 stderr 與 /system/status reasons 明確標示「E2E 測試模式」，且不影響詞庫與 LLM
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest


_FAKE_RAW_ASR = {
    "schema_version": 1,
    "recording": "e2e_meeting.m4a",
    "language": "zh",
    "diarization_backend": "nemotron3",
    "segments": [
        {
            "segment_id": 0,
            "start": 0.0,
            "end": 2.5,
            "speaker": "SPEAKER_00",
            "results": {
                "cohere": {
                    "text": "今天檢視端點防護策略",
                    "words": [
                        {"word": "今天", "start": 0.1, "end": 0.6},
                        {"word": "檢視", "start": 0.7, "end": 1.2},
                        {"word": "端點", "start": 1.3, "end": 1.8},
                        {"word": "防護", "start": 1.9, "end": 2.2},
                        {"word": "策略", "start": 2.3, "end": 2.5},
                    ],
                    "error": None,
                }
            },
        }
    ],
}


def _make_isolated_app(
    tmp_path: Path,
    *,
    job_executor=None,
    mac_env_check_fn=None,
    transcribe_fn=None,
):
    from pipeline.glossary.repo import open_glossary_repo, open_job_repo
    from pipeline.review_api import create_app

    tmp_path.mkdir(parents=True, exist_ok=True)
    g_url = f"sqlite:///{tmp_path / 'glossary.db'}"
    j_url = f"sqlite:///{tmp_path / 'jobs.db'}"
    open_glossary_repo(g_url).close()
    open_job_repo(j_url).close()

    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text('privacy = "local-only"\n[pipeline]\nno_correction = true\nno_summary = true\n', encoding="utf-8")

    return (
        create_app(
            glossary_url=g_url,
            jobs_db_url=j_url,
            config_path=cfg_path,
            jobs_base_dir=tmp_path / "jobs",
            secrets_path=tmp_path / "secrets.toml",
            job_executor=job_executor,
            mac_env_check_fn=mac_env_check_fn,
            transcribe_fn=transcribe_fn,
        ),
        g_url,
        j_url,
    )


def test_list_jobs_filters_by_kind(tmp_path: Path) -> None:
    """GET /api/v1/jobs?kind=recording|raw_asr 應依任務類型篩選，無效 kind 回 422。"""
    from fastapi.testclient import TestClient
    from pipeline.glossary.repo import open_job_repo

    app, _, j_url = _make_isolated_app(tmp_path, job_executor=lambda t: t())
    j_repo = open_job_repo(j_url)
    try:
        j_repo.create_job("job-rec-1", audio_uri="a.m4a", kind="recording", title="週會錄音")
        j_repo.create_job("job-raw-1", audio_uri="b.json", kind="raw_asr")
        j_repo.create_job("job-rec-2", audio_uri="c.m4a", kind="recording", title="專案討論")
    finally:
        j_repo.close()

    client = TestClient(app)

    all_resp = client.get("/api/v1/jobs")
    assert all_resp.status_code == 200
    assert all_resp.json()["total"] == 3

    rec_resp = client.get("/api/v1/jobs", params={"kind": "recording"})
    assert rec_resp.status_code == 200
    rec_body = rec_resp.json()
    assert rec_body["total"] == 2
    assert {j["job_id"] for j in rec_body["jobs"]} == {"job-rec-1", "job-rec-2"}
    assert all(j["kind"] == "recording" for j in rec_body["jobs"])

    raw_resp = client.get("/api/v1/jobs", params={"kind": "raw_asr"})
    assert raw_resp.status_code == 200
    raw_body = raw_resp.json()
    assert raw_body["total"] == 1
    assert raw_body["jobs"][0]["job_id"] == "job-raw-1"
    assert raw_body["jobs"][0]["kind"] == "raw_asr"

    bad_resp = client.get("/api/v1/jobs", params={"kind": "invalid_kind"})
    assert bad_resp.status_code == 422


def test_queue_position_tracks_queued_jobs_and_clears_when_done(tmp_path: Path) -> None:
    """兩個任務排隊時 queue_position 應分別為 0 與 1；執行完成後變為 null。"""
    from fastapi.testclient import TestClient

    pending_tasks: list = []
    app, _, _ = _make_isolated_app(
        tmp_path,
        job_executor=lambda task: pending_tasks.append(task),
    )
    client = TestClient(app)
    raw_bytes = json.dumps(_FAKE_RAW_ASR, ensure_ascii=False).encode("utf-8")

    r1 = client.post(
        "/api/v1/jobs",
        files={"raw_asr": ("r1.json", raw_bytes, "application/json")},
        data={"no_correction": "true", "no_summary": "true"},
    )
    r2 = client.post(
        "/api/v1/jobs",
        files={"raw_asr": ("r2.json", raw_bytes, "application/json")},
        data={"no_correction": "true", "no_summary": "true"},
    )
    assert r1.status_code == 202 and r2.status_code == 202
    id1 = r1.json()["job_id"]
    id2 = r2.json()["job_id"]

    # 兩者皆 queued：順位分別為 0 與 1，system/status 同步反映 queued=2
    j1 = client.get(f"/api/v1/jobs/{id1}").json()
    j2 = client.get(f"/api/v1/jobs/{id2}").json()
    assert j1["job_status"] == "queued"
    assert j1["queue_position"] == 0
    assert j2["job_status"] == "queued"
    assert j2["queue_position"] == 1

    list_body = client.get("/api/v1/jobs").json()
    pos_by_id = {j["job_id"]: j["queue_position"] for j in list_body["jobs"]}
    assert pos_by_id == {id1: 0, id2: 1}

    sys_st = client.get("/api/v1/system/status").json()
    assert sys_st["queue"]["queued"] == 2

    # 執行第一個任務後：id1 變成非 queued（queue_position=null），id2 順位往前為 0
    pending_tasks[0]()
    j1_done = client.get(f"/api/v1/jobs/{id1}").json()
    j2_next = client.get(f"/api/v1/jobs/{id2}").json()
    assert j1_done["job_status"] == "llm_done"
    assert j1_done["queue_position"] is None
    assert j2_next["job_status"] == "queued"
    assert j2_next["queue_position"] == 0

    # 執行第二個任務後：兩者 queue_position 皆為 null
    pending_tasks[1]()
    j2_done = client.get(f"/api/v1/jobs/{id2}").json()
    assert j2_done["job_status"] == "llm_done"
    assert j2_done["queue_position"] is None


def _write_silent_wav(path: Path) -> None:
    """寫出最短的合法 WAV（16kHz mono 0.2s 靜音）供真實 ffprobe 檢查。"""
    import struct
    import wave

    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(struct.pack("<" + "h" * 3200, *([0] * 3200)))


@pytest.mark.skipif(shutil.which("ffprobe") is None, reason="需要 ffprobe 檢查上傳錄音")
def test_e2e_fake_transcribe_mode_enabled_vs_disabled(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """MEETING_E2E_FAKE_TRANSCRIBE 未設定時行為不變；啟用時使用假轉錄、跳過 mac 檢查並於 stderr 與 status 標示。"""
    from fastapi.testclient import TestClient

    wav_path = tmp_path / "sample.wav"
    _write_silent_wav(wav_path)
    wav_bytes = wav_path.read_bytes()

    # 1. 未設定 MEETING_E2E_FAKE_TRANSCRIBE：mac 檢查失敗應維持原本 503 且 status 無 E2E 字樣
    monkeypatch.delenv("MEETING_E2E_FAKE_TRANSCRIBE", raising=False)
    app_off, _, _ = _make_isolated_app(
        tmp_path / "off",
        job_executor=lambda t: t(),
        mac_env_check_fn=lambda: (False, ["mlx-whisper"]),
    )
    # 注意：上面傳了 mac_env_check_fn 驗證接縫；再測一次預設未傳接縫的 status 不含 E2E 測試模式
    (tmp_path / "off_default").mkdir()
    app_off_default, _, _ = _make_isolated_app(
        tmp_path / "off_default",
        job_executor=lambda t: t(),
    )
    capsys.readouterr()  # 清空緩衝
    st_off = TestClient(app_off_default).get("/api/v1/system/status").json()
    assert not any("E2E 測試模式" in r for r in st_off["reasons"])

    rec_off = TestClient(app_off).post(
        "/api/v1/recordings",
        files={"audio": ("sample.wav", wav_bytes, "audio/wav")},
        data={"title": "未啟用測試模式"},
    )
    assert rec_off.status_code == 503

    # 2. 啟用 MEETING_E2E_FAKE_TRANSCRIBE
    fake_raw_path = tmp_path / "fake_raw_asr.json"
    fake_raw_path.write_text(json.dumps(_FAKE_RAW_ASR, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setenv("MEETING_E2E_FAKE_TRANSCRIBE", str(fake_raw_path))

    (tmp_path / "on").mkdir()
    app_on, _, _ = _make_isolated_app(
        tmp_path / "on",
        job_executor=lambda t: t(),
    )
    captured = capsys.readouterr()
    assert "E2E 測試模式" in captured.err

    client_on = TestClient(app_on)
    st_on = client_on.get("/api/v1/system/status").json()
    assert any("E2E 測試模式" in r for r in st_on["reasons"])
    assert st_on["ready"] in ("green", "yellow")
    # 詞庫狀態仍真實檢查、不受 E2E 測試模式影響
    assert st_on["glossary"]["configured"] is True
    assert st_on["glossary"]["ok"] is True

    # 上傳錄音應走假轉錄並完成產出逐字稿與字幕
    rec_on = client_on.post(
        "/api/v1/recordings",
        files={"audio": ("sample.wav", wav_bytes, "audio/wav")},
        data={"title": "E2E 測試會議"},
    )
    assert rec_on.status_code == 202, rec_on.text
    job_id = rec_on.json()["job_id"]

    job_detail = client_on.get(f"/api/v1/jobs/{job_id}").json()
    assert job_detail["job_status"] == "llm_done"
    assert job_detail["kind"] == "recording"
    assert job_detail["title"] == "E2E 測試會議"
    assert "transcript" in job_detail["available_files"]
    assert "srt" in job_detail["available_files"]

    tr_resp = client_on.get(f"/api/v1/jobs/{job_id}/files/transcript")
    assert tr_resp.status_code == 200
    assert "今天檢視端點防護策略" in tr_resp.text
