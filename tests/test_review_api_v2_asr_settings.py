"""Ticket 71：ASR 設定、安全憑證、隱私與按需環境檢查。"""
from __future__ import annotations

import json
import os
import stat
import tomllib
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from pipeline.glossary.repo import open_job_repo
from pipeline.review_api import create_app


OPENAI_CONFIG = """\
[asr_providers.remote]
kind = "openai-audio-compat"
base_url = "https://api.example.test/v1"
model = "whisper-1"
supports_word_timestamps = false

[asr_providers.lan]
kind = "openai-audio-compat"
base_url = "http://192.168.1.20:8000/v1"
model = "faster-whisper"
"""


def _client(
    tmp_path: Path,
    config: str = "",
    *,
    secrets: str = "",
    asr_test_fn=None,
    mac_env_check_fn=None,
    transcribe_fn=None,
    job_executor=None,
) -> tuple[TestClient, Path, Path]:
    cfg = tmp_path / "config.toml"
    cfg.write_text(config, encoding="utf-8")
    sec = tmp_path / "secrets.toml"
    if secrets:
        sec.write_text(secrets, encoding="utf-8")
    db = f"sqlite:///{tmp_path / 'jobs.db'}"
    open_job_repo(db).close()
    app = create_app(
        jobs_db_url=db,
        config_path=cfg,
        secrets_path=sec,
        jobs_base_dir=tmp_path / "jobs",
        asr_test_fn=asr_test_fn,
        mac_env_check_fn=mac_env_check_fn,
        transcribe_fn=transcribe_fn,
        job_executor=job_executor or (lambda task: task()),
        ffprobe_fn=lambda path: 10.0,
    )
    return TestClient(app), cfg, sec


def _draft(name: str = "remote", **changes: Any) -> dict[str, Any]:
    value = {
        "name": name,
        "kind": "openai-audio-compat",
        "base_url": "https://api.example.test/v1",
        "model": "whisper-1",
    }
    value.update(changes)
    return value


def test_get_asr_settings_lists_builtins_presets_privacy_and_masks_keys(tmp_path: Path) -> None:
    """GET 應提供功能中繼資料與本機／雲端位置，且任何回應都不得洩漏明文金鑰。"""
    client, _, _ = _client(
        tmp_path,
        'privacy = "local-only"\n' + OPENAI_CONFIG,
        secrets='[asr_providers.remote]\napi_key = "sk-secret-123456789"\n',
    )
    response = client.get("/api/v1/settings/asr")
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["privacy"] == "local-only"
    assert {engine["name"] for engine in data["builtins"]} == {"cohere", "breeze", "qwen3"}
    assert all(engine["effective_locality"] == "local" for engine in data["builtins"])
    assert all("supports_word_timestamps" in engine for engine in data["builtins"])
    assert len(data["presets"]) >= 5
    providers = {profile["name"]: profile for profile in data["providers"]}
    assert providers["remote"]["effective_locality"] == "cloud"
    assert providers["remote"]["has_api_key"] is True
    assert providers["remote"]["api_key_masked"] == "sk-sec…789"
    assert providers["lan"]["effective_locality"] == "local"
    assert providers["remote"]["supports_word_timestamps"] is False
    assert "sk-secret-123456789" not in json.dumps(data)
    assert "api_key" not in providers["remote"]


def test_get_asr_settings_masks_environment_key(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """api_key_env 優先於 secrets，但仍只回傳遮罩。"""
    monkeypatch.setenv("TEST_ASR_KEY", "environment-secret-key")
    client, _, _ = _client(tmp_path, OPENAI_CONFIG.replace('model = "whisper-1"', 'model = "whisper-1"\napi_key_env = "TEST_ASR_KEY"'), secrets='[asr_providers.remote]\napi_key = "file-secret-key"\n')
    profile = client.get("/api/v1/settings/asr").json()["providers"][0]
    assert profile["has_api_key"] is True
    assert profile["api_key_masked"] == "enviro…key"


def test_put_asr_settings_roundtrip_preserves_and_deletes_secrets(tmp_path: Path) -> None:
    """全量 PUT 寫入獨立區段；省略金鑰保留、空字串刪除，且 secrets 權限為 0600。"""
    client, cfg, sec = _client(tmp_path)
    created = client.put("/api/v1/settings/asr", json={"providers": [_draft(api_key="new-secret-123456")]})
    assert created.status_code == 200, created.text
    assert created.json()["providers"][0]["has_api_key"] is True
    assert stat.S_IMODE(sec.stat().st_mode) == 0o600
    saved = tomllib.loads(cfg.read_text(encoding="utf-8"))
    assert saved["asr_providers"]["remote"]["model"] == "whisper-1"
    assert "api_key" not in saved["asr_providers"]["remote"]

    unchanged = client.put("/api/v1/settings/asr", json={"providers": [_draft(model="gpt-4o-transcribe")]})
    assert unchanged.status_code == 200
    assert unchanged.json()["providers"][0]["has_api_key"] is True
    deleted_key = client.put("/api/v1/settings/asr", json={"providers": [_draft(api_key="")]})
    assert deleted_key.json()["providers"][0]["has_api_key"] is False
    assert client.put("/api/v1/settings/asr", json={"providers": []}).status_code == 200
    assert client.get("/api/v1/settings/asr").json()["providers"] == []


@pytest.mark.parametrize("field", ["max_upload_mb", "timeout_sec"])
def test_put_asr_settings_rejects_boolean_numeric_settings(tmp_path: Path, field: str) -> None:
    """布林值不是合法的上傳大小或逾時數值，不能被 Pydantic 靜默轉成 1。"""
    client, _, _ = _client(tmp_path)
    response = client.put("/api/v1/settings/asr", json={"providers": [_draft(**{field: True})]})
    assert response.status_code in (400, 422)


def test_put_asr_settings_rejects_deleting_referenced_default_profile(tmp_path: Path) -> None:
    """預設 engines、timing_engine 或語言覆寫仍引用時，不得無聲刪除設定檔。"""
    config = """\
[pipeline]
engines = ["cohere", "asr:remote"]
timing_engine = "asr:remote"

[pipeline.engine_languages]
"asr:remote" = "auto"

""" + OPENAI_CONFIG
    client, cfg, sec = _client(tmp_path, config, secrets='[asr_providers.remote]\napi_key = "secret"\n')
    response = client.put("/api/v1/settings/asr", json={"providers": []})
    assert response.status_code == 409
    assert "asr:remote" in response.json()["detail"]
    assert "仍被" in response.json()["detail"]
    assert "remote" in tomllib.loads(cfg.read_text(encoding="utf-8"))["asr_providers"]
    assert "secret" in sec.read_text(encoding="utf-8")


def test_put_asr_settings_local_only_rejects_cloud_defaults(tmp_path: Path) -> None:
    """更新 ASR 設定時也要檢查繼承中的預設 engines，而不是只檢查新草稿。"""
    client, _, _ = _client(tmp_path, 'privacy = "local-only"\n[pipeline]\nengines = ["asr:remote"]\n' + OPENAI_CONFIG)
    response = client.put("/api/v1/settings/asr", json={"providers": [_draft()]})
    assert response.status_code == 400
    assert "local_only" in response.json()["detail"]
    assert "asr:remote" in response.json()["detail"]


def test_asr_connection_test_saves_nothing_and_uses_injected_probe(tmp_path: Path) -> None:
    """已存及草稿連線測試都走注入邊界，回傳延遲與繁中狀態且不發出真實雲端請求。"""
    seen: list[Any] = []

    def probe(profile: Any) -> dict[str, Any]:
        seen.append(profile)
        return {"message": "模型與憑證可用", "summary": profile.model}

    client, cfg, sec = _client(tmp_path, OPENAI_CONFIG, asr_test_fn=probe)
    before = (cfg.read_bytes(), sec.read_bytes() if sec.exists() else None)
    saved = client.post("/api/v1/settings/asr/test", json={"name": "remote"})
    assert saved.status_code == 200
    assert saved.json()["ok"] is True
    assert saved.json()["message"] == "模型與憑證可用"
    assert saved.json()["summary"] == "whisper-1"
    assert saved.json()["latency_ms"] >= 0
    draft = client.post("/api/v1/settings/asr/test", json=_draft("draft", api_key="draft-secret"))
    assert draft.status_code == 200
    assert len(seen) == 2
    assert seen[1].api_key == "draft-secret"
    assert (cfg.read_bytes(), sec.read_bytes() if sec.exists() else None) == before


def test_asr_connection_test_failure_and_unknown_profile_are_traditional_chinese(tmp_path: Path) -> None:
    """測試失敗是正常 ok=false 回應，未知設定檔也有可操作的繁中錯誤。"""
    def probe(profile: Any) -> dict[str, Any]:
        raise RuntimeError("憑證遭拒")

    client, _, _ = _client(tmp_path, asr_test_fn=probe)
    failed = client.post("/api/v1/settings/asr/test", json=_draft())
    assert failed.status_code == 200
    assert failed.json()["ok"] is False
    assert "憑證遭拒" in failed.json()["error"]
    missing = client.post("/api/v1/settings/asr/test", json={"name": "missing"})
    assert missing.status_code == 200
    assert missing.json()["ok"] is False
    assert "找不到" in missing.json()["error"]


def test_pipeline_settings_accepts_mixed_dynamic_languages_and_effective_values(tmp_path: Path) -> None:
    """流程設定 API 接受本機與 asr: 任意組合，timing 與動態語言覆寫均正確展開。"""
    client, cfg, _ = _client(tmp_path, OPENAI_CONFIG)
    response = client.put(
        "/api/v1/settings/pipeline",
        json={
            "engines": ["cohere", "asr:remote", "asr:lan"],
            "timing_engine": "asr:remote",
            "engine_languages": {"asr:remote": "auto", "asr:lan": "en"},
        },
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["effective_timing_engine"] == "asr:remote"
    assert data["effective_engine_languages"] == {
        "cohere": "zh",
        "asr:remote": "auto",
        "asr:lan": "en",
    }
    saved = tomllib.loads(cfg.read_text(encoding="utf-8"))
    assert saved["pipeline"]["engines"] == ["cohere", "asr:remote", "asr:lan"]
    assert client.put("/api/v1/settings/pipeline", json={"engines": ["asr:missing"]}).status_code == 400
    assert client.put("/api/v1/settings/pipeline", json={"timing_engine": "qwen3"}).status_code == 400


def test_pipeline_settings_inherited_local_only_cloud_is_rejected(tmp_path: Path) -> None:
    """PUT 未重送 engines 時，仍須檢查現有雲端預設而非放行。"""
    client, _, _ = _client(tmp_path, 'privacy = "local-only"\n' + OPENAI_CONFIG)
    first = client.put("/api/v1/settings/pipeline", json={"engines": ["asr:remote"]})
    assert first.status_code == 400
    assert "local_only" in first.json()["detail"]


def test_default_mac_env_check_selects_only_required_modules(monkeypatch: pytest.MonkeyPatch) -> None:
    """純雲端且不說話者辨識時不檢查 MLX／Pyannote，混搭時只查實際後端。"""
    import importlib.util
    from pipeline import review_api

    monkeypatch.setattr("sys.platform", "darwin")
    checked: list[str] = []
    monkeypatch.setattr(importlib.util, "find_spec", lambda name: checked.append(name) or object())
    assert review_api._default_mac_env_check(["asr:remote"], "none") == (True, [])
    assert checked == []
    assert review_api._default_mac_env_check(["cohere", "asr:remote"], "none") == (True, [])
    assert checked == ["mlx_audio"]


def test_pure_cloud_system_status_is_not_red_and_uses_selective_env(tmp_path: Path) -> None:
    """系統狀態不得把 HTTP ASR 當成本機套件缺失，也不應檢查未選用的引擎。"""
    import importlib.util
    from pipeline import review_api

    calls: list[tuple[list[str], str]] = []
    client, _, _ = _client(
        tmp_path,
        '[pipeline]\nengines = ["asr:remote"]\ntiming_engine = "asr:remote"\ndiarization = "none"\n' + OPENAI_CONFIG,
        mac_env_check_fn=lambda engines, diarization: calls.append((engines, diarization)) or (True, []),
    )
    original = importlib.util.find_spec
    def fail_if_checked(name: str):
        if name in {"mlx_audio", "mlx_whisper", "qwen3_asr_mlx", "transformers", "pyannote.audio"}:
            raise AssertionError(f"不應檢查本機套件：{name}")
        return original(name)

    import pytest as _pytest
    with _pytest.MonkeyPatch.context() as patch:
        patch.setattr(importlib.util, "find_spec", fail_if_checked)
        data = client.get("/api/v1/system/status").json()
    assert data["ready"] == "green"
    assert data["engines"] == [{"name": "asr:remote", "importable": True, "model_cached": True}]
    assert calls == [(["asr:remote"], "none")]
