"""審閱 API v2 — Ticket 29：segments 補時間與說話者欄位測試。"""

from __future__ import annotations

import json
import tempfile
import uuid
from io import BytesIO
from pathlib import Path

import pytest


# ── Helpers ──────────────────────────────────────────────────────────────────


def _make_raw_asr_bytes(
    *,
    speakers: list[str] | None = None,
    num_segments: int = 2,
) -> bytes:
    """建立含多個 Segment 的 raw_asr.json 位元組。"""
    from pipeline.raw_asr import (
        RawAsr, RawEngineInfo, RawEngineResult, RawSegment, RawWordResult, write_raw_asr,
    )
    import os

    if speakers is None:
        speakers = ["SPEAKER_00", "SPEAKER_01"][:num_segments]

    segments = []
    for i in range(num_segments):
        spk = speakers[i % len(speakers)]
        segments.append(
            RawSegment(
                segment_id=i + 1,
                start=float(i * 5),
                end=float(i * 5 + 4),
                speaker=spk,
                results={
                    "cohere": RawEngineResult(
                        text=f"第{i+1}段文字",
                        words=[RawWordResult(word="文字", start=float(i*5), end=float(i*5+1))],
                        error=None,
                    )
                },
            )
        )

    raw_asr = RawAsr(
        recording="meeting.m4a",
        language="zh",
        diarization_backend="nemotron3",
        asr_prompts_ref={},
        segments=segments,
        engines={"cohere": RawEngineInfo(model="cohere-transcribe-2.0", runtime="mlx 0.6", seconds=5.0)},
    )

    fd, path = tempfile.mkstemp(suffix=".json")
    os.close(fd)
    try:
        write_raw_asr(Path(path), raw_asr)
        return Path(path).read_bytes()
    finally:
        os.unlink(path)


@pytest.fixture
def api_client(tmp_path: Path):
    """建立隔離設定檔的 TestClient。"""
    from fastapi.testclient import TestClient
    from pipeline.glossary.repo import open_glossary_repo, open_job_repo
    from pipeline.review_api import create_app

    g_url = f"sqlite:///{tmp_path / 'glossary.db'}"
    j_url = f"sqlite:///{tmp_path / 'jobs.db'}"
    open_glossary_repo(g_url).close()
    open_job_repo(j_url).close()

    cfg = tmp_path / "config.toml"
    cfg.write_text("", encoding="utf-8")

    app = create_app(
        glossary_url=g_url,
        jobs_db_url=j_url,
        config_path=cfg,
        jobs_base_dir=tmp_path / "jobs",
        secrets_path=tmp_path / "secrets.toml",
        job_executor=lambda f: f(),
    )
    return TestClient(app), j_url, tmp_path


def _post_job(client, raw_bytes: bytes, speakers: str | None = None) -> str:
    """上傳 raw_asr.json 建立任務，回傳 job_id。"""
    files = {"raw_asr": ("raw_asr.json", BytesIO(raw_bytes), "application/json")}
    data: dict = {}
    if speakers:
        data["speakers"] = speakers
    resp = client.post("/api/v1/jobs", files=files, data=data)
    assert resp.status_code == 202, resp.text
    return resp.json()["job_id"]


# ── Ticket 29 測試 ────────────────────────────────────────────────────────────


def test_segments_contain_timing_and_speaker(api_client) -> None:
    """JobSegmentOut 應含 start、end、speaker 欄位，與 raw_asr 一致。"""
    client, _, _ = api_client
    raw_bytes = _make_raw_asr_bytes(num_segments=2, speakers=["SPEAKER_00", "SPEAKER_01"])
    job_id = _post_job(client, raw_bytes)

    resp = client.get(f"/api/v1/jobs/{job_id}/segments")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    segs = body["segments"]
    assert len(segs) >= 2

    seg0 = next(s for s in segs if str(s["segment_id"]) == "1")
    assert seg0["start"] == pytest.approx(0.0)
    assert seg0["end"] == pytest.approx(4.0)
    assert seg0["speaker"] == "SPEAKER_00"

    seg1 = next(s for s in segs if str(s["segment_id"]) == "2")
    assert seg1["start"] == pytest.approx(5.0)
    assert seg1["end"] == pytest.approx(9.0)
    assert seg1["speaker"] == "SPEAKER_01"


def test_segments_display_name_from_speakers_param(api_client) -> None:
    """display_name 依任務建單時的 speakers 對應解析。"""
    client, _, _ = api_client
    raw_bytes = _make_raw_asr_bytes(num_segments=2, speakers=["SPEAKER_00", "SPEAKER_01"])
    job_id = _post_job(client, raw_bytes, speakers="SPEAKER_00=王經理,SPEAKER_01=林工程師")

    resp = client.get(f"/api/v1/jobs/{job_id}/segments")
    assert resp.status_code == 200
    segs = resp.json()["segments"]

    seg0 = next(s for s in segs if str(s["segment_id"]) == "1")
    assert seg0["display_name"] == "王經理"

    seg1 = next(s for s in segs if str(s["segment_id"]) == "2")
    assert seg1["display_name"] == "林工程師"


def test_segments_display_name_null_when_no_speakers(api_client) -> None:
    """無 speakers 對應時 display_name 為 null。"""
    client, _, _ = api_client
    raw_bytes = _make_raw_asr_bytes(num_segments=1)
    job_id = _post_job(client, raw_bytes)

    resp = client.get(f"/api/v1/jobs/{job_id}/segments")
    assert resp.status_code == 200
    seg = resp.json()["segments"][0]
    assert seg["display_name"] is None


def test_segments_display_name_null_for_unmapped_speaker(api_client) -> None:
    """speakers 對應不包含某個 Speaker Label 時，該段的 display_name 為 null。"""
    client, _, _ = api_client
    # Segment 有 SPEAKER_00 與 SPEAKER_01，但只對應 SPEAKER_00
    raw_bytes = _make_raw_asr_bytes(num_segments=2, speakers=["SPEAKER_00", "SPEAKER_01"])
    job_id = _post_job(client, raw_bytes, speakers="SPEAKER_00=王經理")

    resp = client.get(f"/api/v1/jobs/{job_id}/segments")
    assert resp.status_code == 200
    segs = resp.json()["segments"]

    seg0 = next(s for s in segs if str(s["segment_id"]) == "1")
    assert seg0["display_name"] == "王經理"

    seg1 = next(s for s in segs if str(s["segment_id"]) == "2")
    assert seg1["display_name"] is None


def test_segments_timing_null_when_no_raw_asr(tmp_path: Path) -> None:
    """raw_asr 缺失時，start/end/speaker/display_name 皆為 null，不報錯。"""
    from fastapi.testclient import TestClient
    from pipeline.glossary.repo import open_glossary_repo, open_job_repo
    from pipeline.review_api import create_app

    g_url = f"sqlite:///{tmp_path / 'glossary.db'}"
    j_url = f"sqlite:///{tmp_path / 'jobs.db'}"
    open_glossary_repo(g_url).close()
    j_repo = open_job_repo(j_url)
    job_id = str(uuid.uuid4())
    # 建立任務但不設 raw_asr_path（沒有 raw_asr 檔案）
    j_repo.create_job(job_id, audio_uri="test://audio.m4a")
    j_repo.update_llm_corrected_text(job_id, {"1": "測試文字"})
    j_repo.close()

    cfg = tmp_path / "config.toml"
    cfg.write_text("", encoding="utf-8")

    client = TestClient(
        create_app(
            glossary_url=g_url,
            jobs_db_url=j_url,
            config_path=cfg,
            jobs_base_dir=tmp_path / "jobs",
            secrets_path=tmp_path / "secrets.toml",
            job_executor=lambda f: f(),
        )
    )
    resp = client.get(f"/api/v1/jobs/{job_id}/segments")
    assert resp.status_code == 200
    segs = resp.json()["segments"]
    assert len(segs) > 0
    seg = segs[0]
    assert seg["start"] is None
    assert seg["end"] is None
    assert seg["speaker"] is None
    assert seg["display_name"] is None


def test_segments_job_created_before_ticket30_no_request_params(tmp_path: Path) -> None:
    """ticket 30 之前建立的任務（無 request_params）display_name 為 null，不報錯。"""
    from fastapi.testclient import TestClient
    from pipeline.glossary.repo import open_glossary_repo, open_job_repo
    from pipeline.review_api import create_app
    from pipeline.raw_asr import (
        RawAsr, RawEngineInfo, RawEngineResult, RawSegment, RawWordResult, write_raw_asr,
    )

    g_url = f"sqlite:///{tmp_path / 'glossary.db'}"
    j_url = f"sqlite:///{tmp_path / 'jobs.db'}"
    open_glossary_repo(g_url).close()

    # 建立含 raw_asr.json 的任務，但 request_params 為 None（模擬舊任務）
    raw_asr_path = tmp_path / "raw_asr.json"
    raw_asr = RawAsr(
        recording="meeting.m4a",
        language="zh",
        diarization_backend="nemotron3",
        asr_prompts_ref={},
        segments=[
            RawSegment(
                segment_id=1,
                start=0.0,
                end=5.0,
                speaker="SPEAKER_00",
                results={"cohere": RawEngineResult(text="文字", words=[], error=None)},
            )
        ],
        engines={"cohere": RawEngineInfo(model="cohere-transcribe-2.0", runtime="mlx 0.6", seconds=5.0)},
    )
    write_raw_asr(raw_asr_path, raw_asr)

    j_repo = open_job_repo(j_url)
    job_id = str(uuid.uuid4())
    # 不傳 request_params → 模擬舊任務
    j_repo.create_job(
        job_id,
        audio_uri="raw_asr.json",
        raw_asr_path=str(raw_asr_path),
    )
    j_repo.close()

    cfg = tmp_path / "config.toml"
    cfg.write_text("", encoding="utf-8")

    client = TestClient(
        create_app(
            glossary_url=g_url,
            jobs_db_url=j_url,
            config_path=cfg,
            jobs_base_dir=tmp_path / "jobs",
            secrets_path=tmp_path / "secrets.toml",
            job_executor=lambda f: f(),
        )
    )
    resp = client.get(f"/api/v1/jobs/{job_id}/segments")
    assert resp.status_code == 200
    segs = resp.json()["segments"]
    assert len(segs) == 1
    seg = segs[0]
    # 有 raw_asr → start/end/speaker 有值
    assert seg["start"] is not None
    assert seg["speaker"] == "SPEAKER_00"
    # 無 request_params → display_name 為 null
    assert seg["display_name"] is None


def test_segments_openapi_schema_has_new_fields(tmp_path: Path) -> None:
    """OpenAPI schema 的 JobSegmentOut 應包含 start/end/speaker/display_name。"""
    from pipeline.glossary.repo import open_glossary_repo, open_job_repo
    from pipeline.review_api import create_app

    g_url = f"sqlite:///{tmp_path / 'glossary.db'}"
    j_url = f"sqlite:///{tmp_path / 'jobs.db'}"
    open_glossary_repo(g_url).close()
    open_job_repo(j_url).close()

    cfg = tmp_path / "config.toml"
    cfg.write_text("", encoding="utf-8")

    app = create_app(
        glossary_url=g_url,
        jobs_db_url=j_url,
        config_path=cfg,
        jobs_base_dir=tmp_path / "jobs",
        secrets_path=tmp_path / "secrets.toml",
    )
    schemas = app.openapi()["components"]["schemas"]
    seg_schema = schemas.get("JobSegmentOut", {})
    props = seg_schema.get("properties", {})
    assert "start" in props
    assert "end" in props
    assert "speaker" in props
    assert "display_name" in props
