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
    assert ps.engine_languages is None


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


def test_pipeline_settings_engine_languages_parsed_from_toml(tmp_path: Path):
    """load_config 正確解析 [pipeline.engine_languages] 各引擎覆寫。"""
    from pipeline.config import load_config

    toml = """\
[pipeline]
language = "zh"

[pipeline.engine_languages]
cohere = "zh"
breeze = "auto"
qwen3 = "ja"
"""
    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text(toml, encoding="utf-8")
    cfg = load_config(cfg_path)
    assert cfg.pipeline.engine_languages == {
        "cohere": "zh",
        "breeze": "auto",
        "qwen3": "ja",
    }


@pytest.mark.parametrize("auto_val", ["auto", "AUTO", "Auto"])
def test_pipeline_settings_rejects_cohere_auto(tmp_path: Path, auto_val: str):
    """[pipeline.engine_languages] 明確拒絕 cohere = 'auto'（不分大小寫）。"""
    from pipeline.config import load_config

    toml = f"""\
[pipeline.engine_languages]
cohere = "{auto_val}"
"""
    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text(toml, encoding="utf-8")
    with pytest.raises(ValueError, match="cohere"):
        load_config(cfg_path)


def test_pipeline_settings_rejects_unknown_engine_in_engine_languages(tmp_path: Path):
    """[pipeline.engine_languages] 拒絕未知引擎鍵。"""
    from pipeline.config import load_config

    toml = """\
[pipeline.engine_languages]
whisperx = "en"
"""
    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text(toml, encoding="utf-8")
    with pytest.raises(ValueError, match="whisperx"):
        load_config(cfg_path)


@pytest.mark.parametrize("bad_toml", [
    '[pipeline.engine_languages]\nbreeze = ""\n',
    '[pipeline.engine_languages]\nbreeze = "   "\n',
    '[pipeline.engine_languages]\nbreeze = 123\n',
    '[pipeline]\nengine_languages = "zh"\n',
])
def test_pipeline_settings_rejects_invalid_engine_languages_value(tmp_path: Path, bad_toml: str):
    """[pipeline.engine_languages] 須為 dict 且值須為非空字串。"""
    from pipeline.config import load_config

    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text(bad_toml, encoding="utf-8")
    with pytest.raises(ValueError):
        load_config(cfg_path)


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


def test_get_pipeline_settings_engine_languages_and_cohere_auto_fallback(tmp_path: Path):
    """GET 回傳 engine_languages 與 effective_engine_languages（cohere 遇 auto 展開為 zh）。"""
    client, _ = _make_client(tmp_path)
    empty_data = client.get("/api/v1/settings/pipeline").json()
    assert empty_data["engine_languages"] is None
    assert empty_data["effective_engine_languages"] == {
        "cohere": "zh",
        "breeze": "zh",
        "qwen3": "zh",
    }

    toml = """\
[pipeline]
language = "auto"

[pipeline.engine_languages]
qwen3 = "ja"
"""
    sub = tmp_path / "sub"
    sub.mkdir()
    client2, _ = _make_client(sub, config_toml=toml)
    data = client2.get("/api/v1/settings/pipeline").json()
    assert data["engine_languages"] == {"qwen3": "ja"}
    assert data["effective_engine_languages"] == {
        "cohere": "zh",
        "breeze": "auto",
        "qwen3": "ja",
    }


def test_put_pipeline_settings_engine_languages_patch_and_clear(tmp_path: Path):
    """PUT engine_languages 採 PATCH 語意，支援 null/空字串清除單一引擎並於全空時移除 TOML 子表。"""
    client, cfg = _make_client(tmp_path)

    # 1. 設定 breeze 與 qwen3
    r1 = client.put(
        "/api/v1/settings/pipeline",
        json={"engine_languages": {"breeze": "auto", "qwen3": "ja"}},
    )
    assert r1.status_code == 200, r1.text
    d1 = r1.json()
    assert d1["engine_languages"] == {"breeze": "auto", "qwen3": "ja"}
    assert d1["effective_engine_languages"] == {
        "cohere": "zh",
        "breeze": "auto",
        "qwen3": "ja",
    }

    # 2. PATCH 只更新 cohere，保留 breeze 與 qwen3
    r2 = client.put(
        "/api/v1/settings/pipeline",
        json={"engine_languages": {"cohere": "en"}},
    )
    assert r2.status_code == 200, r2.text
    assert r2.json()["engine_languages"] == {
        "breeze": "auto",
        "qwen3": "ja",
        "cohere": "en",
    }

    # 3. 以 null 清除 breeze、以空字串清除 qwen3，僅保留 cohere
    r3 = client.put(
        "/api/v1/settings/pipeline",
        json={"engine_languages": {"breeze": None, "qwen3": ""}},
    )
    assert r3.status_code == 200, r3.text
    assert r3.json()["engine_languages"] == {"cohere": "en"}
    parsed3 = tomllib.loads(cfg.read_text(encoding="utf-8"))
    assert parsed3["pipeline"]["engine_languages"] == {"cohere": "en"}

    # 4. 清除最後一個 cohere → 移除 TOML [pipeline.engine_languages] 子表
    r4 = client.put(
        "/api/v1/settings/pipeline",
        json={"engine_languages": {"cohere": None}},
    )
    assert r4.status_code == 200, r4.text
    assert r4.json()["engine_languages"] is None
    parsed4 = tomllib.loads(cfg.read_text(encoding="utf-8"))
    assert "engine_languages" not in parsed4.get("pipeline", {})

    # 5. 設定後直接傳 engine_languages=null 整表清除
    client.put("/api/v1/settings/pipeline", json={"engine_languages": {"breeze": "en"}})
    r5 = client.put("/api/v1/settings/pipeline", json={"engine_languages": None})
    assert r5.status_code == 200, r5.text
    assert r5.json()["engine_languages"] is None
    parsed5 = tomllib.loads(cfg.read_text(encoding="utf-8"))
    assert "engine_languages" not in parsed5.get("pipeline", {})


@pytest.mark.parametrize("payload", [
    {"engine_languages": {"cohere": "auto"}},
    {"engine_languages": {"cohere": "AUTO"}},
    {"engine_languages": {"unknown_eng": "zh"}},
])
def test_put_pipeline_settings_rejects_invalid_engine_languages(tmp_path: Path, payload: dict):
    """PUT 拒絕 cohere='auto' 與未知引擎鍵，回傳 400。"""
    client, _ = _make_client(tmp_path)
    resp = client.put("/api/v1/settings/pipeline", json=payload)
    assert resp.status_code == 400


def test_validate_engine_languages_shared_helper():
    """validate_engine_languages 依 allow_none_values 控制 None 與空字串處理，並統一正規化 'auto'。"""
    from pipeline.config import validate_engine_languages

    assert validate_engine_languages(None) is None
    assert validate_engine_languages({}, allow_none_values=False) is None
    assert validate_engine_languages({}, allow_none_values=True) == {}
    assert validate_engine_languages({"breeze": " AUTO ", "qwen3": " ja "}) == {
        "breeze": "auto",
        "qwen3": "ja",
    }
    assert validate_engine_languages(
        {"breeze": None, "qwen3": "  ", "cohere": " en "},
        allow_none_values=True,
    ) == {"breeze": None, "qwen3": None, "cohere": "en"}

    with pytest.raises(ValueError, match="cohere"):
        validate_engine_languages({"cohere": "Auto"})
    with pytest.raises(ValueError, match="非空字串"):
        validate_engine_languages({"breeze": ""}, allow_none_values=False)


def test_pipeline_settings_effective_domain_precedence_and_fallback(tmp_path: Path):
    """effective_domain 依 [pipeline].domain → 頂層 domain → 預設 '資安' 展開，清除後正確回退。"""
    # 1. 空設定檔 → effective_domain='資安'
    sub1 = tmp_path / "c1"
    sub1.mkdir()
    c1, _ = _make_client(sub1)
    d1 = c1.get("/api/v1/settings/pipeline").json()
    assert d1["domain"] is None
    assert d1["effective_domain"] == "資安"

    # 2. 僅設定頂層 domain='醫療' → domain=None 但 effective_domain='醫療'
    sub2 = tmp_path / "c2"
    sub2.mkdir()
    c2, cfg2 = _make_client(sub2, config_toml='domain = "醫療"\n')
    d2 = c2.get("/api/v1/settings/pipeline").json()
    assert d2["domain"] is None
    assert d2["effective_domain"] == "醫療"

    # 3. PUT 設定 [pipeline].domain='法務' → 覆寫為 '法務'
    r3 = c2.put("/api/v1/settings/pipeline", json={"domain": "法務"})
    assert r3.status_code == 200, r3.text
    assert r3.json()["domain"] == "法務"
    assert r3.json()["effective_domain"] == "法務"

    # 4. 清除 [pipeline].domain → 退回頂層 '醫療'
    r4 = c2.put("/api/v1/settings/pipeline", json={"domain": None})
    assert r4.status_code == 200, r4.text
    assert r4.json()["domain"] is None
    assert r4.json()["effective_domain"] == "醫療"

    # 5. 傳空字串也清除 [pipeline].domain
    c2.put("/api/v1/settings/pipeline", json={"domain": "金融"})
    r5 = c2.put("/api/v1/settings/pipeline", json={"domain": ""})
    assert r5.status_code == 200, r5.text
    assert r5.json()["domain"] is None
    assert r5.json()["effective_domain"] == "醫療"
