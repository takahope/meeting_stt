"""Ticket 39 — [pipeline] 設定區段與 GET/PUT /api/v1/settings/pipeline API 測試。"""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest


# ── Helpers ──────────────────────────────────────────────────────────────────


def _make_client(tmp_path: Path, config_toml: str = ""):
    """建立隔離的 TestClient。"""
    from fastapi.testclient import TestClient
    from pipeline.glossary.repo import open_job_repo
    from pipeline.review_api import create_app

    j_url = f"sqlite:///{tmp_path / 'jobs.db'}"
    open_job_repo(j_url).close()

    cfg = tmp_path / "config.toml"
    cfg.write_text(config_toml, encoding="utf-8")

    sec = tmp_path / "secrets.toml"

    app = create_app(
        jobs_db_url=j_url,
        config_path=cfg,
        jobs_base_dir=tmp_path / "jobs",
        secrets_path=sec,
        job_executor=lambda f: f(),
    )
    return TestClient(app), cfg


# ── config.PipelineSettings 解析測試 ─────────────────────────────────────────


def test_pipeline_settings_defaults():
    """未提供 [pipeline] 區段時，所有欄位為 None 或預設值。"""
    from pipeline.config import PipelineSettings
    ps = PipelineSettings()
    assert ps.engines is None
    assert ps.timing_engine is None
    assert ps.diarization is None
    assert ps.engine_concurrency is None
    assert ps.language is None
    assert ps.domain is None
    assert ps.correction_llm is None
    assert ps.summary_llm is None
    assert ps.no_summary is None
    assert ps.no_correction is None
    assert ps.docx is None


def test_pipeline_settings_parsed_from_toml(tmp_path: Path):
    """load_config 正確解析 [pipeline] 區段所有欄位。"""
    from pipeline.config import load_config
    toml = """\
[pipeline]
engines = ["cohere", "breeze"]
timing_engine = "cohere"
diarization = "nemotron3"
engine_concurrency = 2
language = "zh"
domain = "資安"
correction_llm = "local:/path/model.gguf"
summary_llm = "profile:myprof"
no_summary = true
no_correction = false
docx = true
"""
    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text(toml, encoding="utf-8")
    cfg = load_config(cfg_path)
    ps = cfg.pipeline

    assert ps.engines == ["cohere", "breeze"]
    assert ps.timing_engine == "cohere"
    assert ps.diarization == "nemotron3"
    assert ps.engine_concurrency == 2
    assert ps.language == "zh"
    assert ps.domain == "資安"
    assert ps.correction_llm == "local:/path/model.gguf"
    assert ps.summary_llm == "profile:myprof"
    assert ps.no_summary is True
    assert ps.no_correction is False
    assert ps.docx is True


def test_pipeline_settings_partial_toml(tmp_path: Path):
    """[pipeline] 只設部分欄位時，未設的仍為 None。"""
    from pipeline.config import load_config
    toml = """\
[pipeline]
language = "en"
no_summary = true
"""
    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text(toml, encoding="utf-8")
    cfg = load_config(cfg_path)
    ps = cfg.pipeline

    assert ps.language == "en"
    assert ps.no_summary is True
    assert ps.engines is None
    assert ps.domain is None


def test_pipeline_settings_missing_section(tmp_path: Path):
    """沒有 [pipeline] 區段時，load_config 仍正常，所有欄位為 None。"""
    from pipeline.config import load_config
    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text("", encoding="utf-8")
    cfg = load_config(cfg_path)
    ps = cfg.pipeline
    assert ps.engines is None
    assert ps.no_summary is None


# ── GET /api/v1/settings/pipeline ────────────────────────────────────────────


def test_get_pipeline_settings_empty(tmp_path: Path):
    """空設定檔時，GET /api/v1/settings/pipeline 回傳所有 None 欄位。"""
    client, _ = _make_client(tmp_path)
    resp = client.get("/api/v1/settings/pipeline")
    assert resp.status_code == 200
    data = resp.json()
    assert "engines" in data
    assert "language" in data
    assert "domain" in data
    assert "no_summary" in data
    assert data["engines"] is None
    assert data["no_summary"] is None


def test_get_pipeline_settings_with_config(tmp_path: Path):
    """[pipeline] 設定寫入後，GET 回傳對應值。"""
    toml = """\
[pipeline]
engines = ["cohere"]
language = "zh"
domain = "資安"
no_summary = false
engine_concurrency = 3
"""
    client, _ = _make_client(tmp_path, config_toml=toml)
    resp = client.get("/api/v1/settings/pipeline")
    assert resp.status_code == 200
    data = resp.json()
    assert data["engines"] == ["cohere"]
    assert data["language"] == "zh"
    assert data["domain"] == "資安"
    assert data["no_summary"] is False
    assert data["engine_concurrency"] == 3


# ── PUT /api/v1/settings/pipeline ────────────────────────────────────────────


def test_put_pipeline_settings_basic(tmp_path: Path):
    """PUT 寫入 engines 與 language 後，GET 回傳更新值，TOML 也正確持久化。"""
    client, cfg = _make_client(tmp_path)
    resp = client.put(
        "/api/v1/settings/pipeline",
        json={"engines": ["breeze", "qwen3"], "language": "zh"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["engines"] == ["breeze", "qwen3"]
    assert data["language"] == "zh"

    # 確認 TOML 已持久化
    parsed = tomllib.loads(cfg.read_text(encoding="utf-8"))
    assert parsed["pipeline"]["engines"] == ["breeze", "qwen3"]
    assert parsed["pipeline"]["language"] == "zh"


def test_put_pipeline_settings_boolean_fields(tmp_path: Path):
    """PUT 設定 no_summary / no_correction / docx 布林欄位。"""
    client, cfg = _make_client(tmp_path)
    resp = client.put(
        "/api/v1/settings/pipeline",
        json={"no_summary": True, "no_correction": False, "docx": True},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["no_summary"] is True
    assert data["no_correction"] is False
    assert data["docx"] is True


def test_put_pipeline_settings_clears_field_on_null(tmp_path: Path):
    """PUT 傳入 null 清除已設定的欄位。"""
    toml = "[pipeline]\nlanguage = \"zh\"\n"
    client, cfg = _make_client(tmp_path, config_toml=toml)
    resp = client.put("/api/v1/settings/pipeline", json={"language": None})
    assert resp.status_code == 200
    data = resp.json()
    assert data["language"] is None


def test_put_pipeline_settings_invalid_engine_concurrency(tmp_path: Path):
    """engine_concurrency <= 0 時回傳 400。"""
    client, _ = _make_client(tmp_path)
    resp = client.put("/api/v1/settings/pipeline", json={"engine_concurrency": 0})
    assert resp.status_code == 400
    assert "engine_concurrency" in resp.json()["detail"]


def test_put_pipeline_settings_invalid_llm_spec(tmp_path: Path):
    """correction_llm 規格不合法時回傳 400。"""
    client, _ = _make_client(tmp_path)
    resp = client.put("/api/v1/settings/pipeline", json={"correction_llm": "unknown:xyz"})
    assert resp.status_code == 400


def test_put_pipeline_settings_preserves_other_sections(tmp_path: Path):
    """PUT pipeline 設定不覆蓋 TOML 中其他區段（如 llm、providers）。"""
    toml = '[llm]\nbase_url = "http://localhost:1234/v1"\n'
    client, cfg = _make_client(tmp_path, config_toml=toml)
    client.put("/api/v1/settings/pipeline", json={"language": "en"})
    parsed = tomllib.loads(cfg.read_text(encoding="utf-8"))
    assert parsed["llm"]["base_url"] == "http://localhost:1234/v1"
    assert parsed["pipeline"]["language"] == "en"


def test_put_pipeline_settings_local_only_cloud_llm(tmp_path: Path):
    """privacy=local-only 下 correction_llm 使用雲端規格時回傳 400。"""
    # 設定 privacy=local-only 且有雲端 provider 的設定檔
    toml2 = """\
privacy = "local-only"
[providers.cloud_prof]
kind = "openai-compat"
base_url = "https://api.openai.com/v1"
locality = "cloud"
"""
    sub = tmp_path / "sub"
    sub.mkdir()
    client2, _ = _make_client(sub, config_toml=toml2)
    resp = client2.put(
        "/api/v1/settings/pipeline",
        json={"correction_llm": "profile:cloud_prof"},
    )
    assert resp.status_code == 400
    assert "local-only" in resp.json()["detail"]


def test_api_defaults_to_no_summary_without_pipeline_setting(tmp_path):
    """未設定 [pipeline].no_summary 時，API 不產總結（避免默默退回雲端 agy）；設定檔與 GET 顯示一致。"""
    import json as _json
    from io import BytesIO

    from fastapi.testclient import TestClient
    from pipeline.glossary.repo import open_job_repo
    from pipeline.review_api import create_app

    j_url = f"sqlite:///{tmp_path / 'jobs.db'}"
    open_job_repo(j_url).close()
    cfg = tmp_path / "config.toml"
    cfg.write_text("", encoding="utf-8")
    client = TestClient(create_app(
        jobs_db_url=j_url, config_path=cfg, jobs_base_dir=tmp_path / "jobs",
        secrets_path=tmp_path / "s.toml", job_executor=lambda f: None,
    ))
    assert client.get("/api/v1/settings/pipeline").json()["effective_no_summary"] is True

    from pipeline.raw_asr import RawAsr, RawEngineInfo, RawEngineResult, RawSegment, write_raw_asr

    raw_path = tmp_path / "raw_asr.json"
    write_raw_asr(raw_path, RawAsr(
        recording="m.m4a", language="zh", diarization_backend="nemotron3", asr_prompts_ref={},
        segments=[RawSegment(segment_id=1, start=0.0, end=5.0, speaker="SPEAKER_00",
                             results={"cohere": RawEngineResult(text="測試", words=[], error=None)})],
        engines={"cohere": RawEngineInfo(model="m", runtime="r", seconds=1.0)},
    ))

    resp = client.post(
        "/api/v1/jobs",
        files={"raw_asr": ("raw_asr.json", BytesIO(raw_path.read_bytes()), "application/json")},
    )
    assert resp.status_code == 202, resp.text
    job = client.get(f"/api/v1/jobs/{resp.json()['job_id']}").json()
    assert job["request_params"]["no_summary"] is True
