"""Ticket 71：錄音建單與 from_audio 混搭雲端 ASR。"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from pipeline.glossary.repo import open_job_repo
from pipeline.review_api import create_app


CONFIG = """\
privacy = "allow-cloud"
[pipeline]
no_summary = true
no_correction = true

[asr_providers.remote]
kind = "openai-audio-compat"
base_url = "https://api.example.test/v1"
model = "whisper-1"
supports_word_timestamps = false
"""


def _app(tmp_path: Path, *, config: str = CONFIG):
    cfg = tmp_path / "config.toml"
    cfg.write_text(config, encoding="utf-8")
    db = f"sqlite:///{tmp_path / 'jobs.db'}"
    open_job_repo(db).close()
    calls: list[dict[str, Any]] = []
    env_calls: list[tuple[list[str], str]] = []

    def transcribe(**kwargs: Any) -> Path:
        calls.append(dict(kwargs))
        output = Path(kwargs["output_dir"])
        output.mkdir(parents=True, exist_ok=True)
        engines = kwargs["engines"]
        result = Path(output) / "audio_raw_asr.json"
        result.write_text(json.dumps({
            "schema_version": 1,
            "recording": "audio.m4a",
            "language": kwargs["language"],
            "diarization_backend": kwargs["diarization"],
            "asr_prompts_ref": {},
            "engines": {name: {"model": name, "runtime": "mock", "seconds": 0.1} for name in engines},
            "segments": [{
                "segment_id": 0,
                "start": 0.0,
                "end": 2.0,
                "speaker": "SPEAKER_00",
                "results": {name: {"text": "測試", "words": None, "error": None} for name in engines},
            }],
        }, ensure_ascii=False), encoding="utf-8")
        return result

    app = create_app(
        jobs_db_url=db,
        config_path=cfg,
        jobs_base_dir=tmp_path / "jobs",
        secrets_path=tmp_path / "secrets.toml",
        job_executor=lambda task: task(),
        transcribe_fn=transcribe,
        mac_env_check_fn=lambda engines, diarization: env_calls.append((engines, diarization)) or (True, []),
        ffprobe_fn=lambda path: 10.0,
    )
    return TestClient(app), db, calls, env_calls


def test_recording_accepts_mixed_engines_form_languages_and_selective_env(tmp_path: Path) -> None:
    """multipart engine_languages JSON 與 asr: 引擎原樣傳入轉錄協調層。"""
    client, _, calls, env_calls = _app(tmp_path)
    response = client.post(
        "/api/v1/recordings",
        files={"audio": ("meeting.m4a", b"audio", "audio/mp4")},
        data={
            "engines": "cohere,asr:remote",
            "timing_engine": "asr:remote",
            "diarization": "none",
            "engine_languages": json.dumps({"cohere": "zh", "asr:remote": "auto"}),
        },
    )
    assert response.status_code == 202, response.text
    assert calls[0]["engines"] == ["cohere", "asr:remote"]
    assert calls[0]["engine_languages"] == {"cohere": "zh", "asr:remote": "auto"}
    assert env_calls == [(["cohere", "asr:remote"], "none")]
    job = client.get(f"/api/v1/jobs/{response.json()['job_id']}").json()
    assert job["result_summary"]["timing"] == {"aligned": 0, "proportional": 1}


def test_from_audio_rerun_resolves_cloud_engines_before_env_and_uses_them(tmp_path: Path) -> None:
    """from_audio 與建單使用相同動態驗證與語言覆寫，且收到最終選擇的環境參數。"""
    client, _, calls, env_calls = _app(tmp_path)
    created = client.post("/api/v1/recordings", files={"audio": ("meeting.m4a", b"audio", "audio/mp4")})
    assert created.status_code == 202
    rerun = client.post(
        f"/api/v1/jobs/{created.json()['job_id']}/rerun",
        json={
            "stage": "from_audio",
            "engines": ["asr:remote"],
            "timing_engine": "asr:remote",
            "diarization": "none",
            "engine_languages": {"asr:remote": "en"},
        },
    )
    assert rerun.status_code == 202, rerun.text
    assert calls[-1]["engines"] == ["asr:remote"]
    assert calls[-1]["engine_languages"] == {"asr:remote": "en"}
    assert env_calls[-1] == (["asr:remote"], "none")


def test_recording_and_rerun_reject_cloud_asr_under_effective_local_only(tmp_path: Path) -> None:
    """全域與單次 local-only 都須在建立目錄／任務前阻擋雲端 ASR。"""
    client, db, calls, _ = _app(tmp_path, config=CONFIG.replace('privacy = "allow-cloud"', 'privacy = "local-only"'))
    response = client.post(
        "/api/v1/recordings",
        files={"audio": ("private.m4a", b"private", "audio/mp4")},
        data={"engines": "asr:remote", "diarization": "none"},
    )
    assert response.status_code == 400
    assert "local_only" in response.json()["detail"]
    assert "asr:remote" in response.json()["detail"]
    repo = open_job_repo(db)
    _, total = repo.list_jobs()
    repo.close()
    assert total == 0
    assert calls == []


def test_rerun_single_job_local_only_rejects_inherited_cloud_engine(tmp_path: Path) -> None:
    """原任務選用雲端時，from_audio 的 local_only=true 不能因省略 engines 而繞過守門。"""
    client, _, calls, _ = _app(tmp_path)
    created = client.post(
        "/api/v1/recordings",
        files={"audio": ("meeting.m4a", b"audio", "audio/mp4")},
        data={"engines": "asr:remote", "diarization": "none"},
    )
    assert created.status_code == 202
    before = len(calls)
    rerun = client.post(
        f"/api/v1/jobs/{created.json()['job_id']}/rerun",
        json={"stage": "from_audio", "local_only": True},
    )
    assert rerun.status_code == 400
    assert "asr:remote" in rerun.json()["detail"]
    assert len(calls) == before
