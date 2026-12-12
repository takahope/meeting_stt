"""前端對齊 Stitch 設計稿所需的後端補強測試。

- POST /api/v1/jobs：任務名稱預設取自上傳的 raw_asr 檔名（也可用 title 表單欄位指定），
  任務列表不再全部顯示成 raw_asr.json
- GET /api/v1/jobs?q=：依任務名稱、音訊名稱、輸出檔名做不分大小寫的子字串搜尋（分頁 total 一致）
- POST /api/v1/glossary/revoke（dry_run）：試算明細附 canonical_term 與 is_verified，供維護頁顯示
  「別名 → 標準詞」與狀態欄
"""

from __future__ import annotations

import json
from pathlib import Path

_RAW_ASR = {
    "schema_version": 1,
    "recording": "weekly.m4a",
    "language": "zh",
    "diarization_backend": "nemotron3",
    "segments": [
        {
            "segment_id": 0,
            "start": 0.0,
            "end": 2.0,
            "speaker": "SPEAKER_00",
            "results": {
                "cohere": {
                    "text": "今天檢查端點",
                    "words": [
                        {"word": "今天", "start": 0.1, "end": 0.6},
                        {"word": "檢查", "start": 0.7, "end": 1.2},
                        {"word": "端點", "start": 1.3, "end": 1.8},
                    ],
                    "error": None,
                }
            },
        }
    ],
}


def _make_app(tmp_path: Path):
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
        job_executor=lambda task: task(),
    )
    return TestClient(app)


def _post_job(client, filename: str, **extra: str) -> str:
    data = {"no_summary": "true", "no_correction": "true", **extra}
    resp = client.post(
        "/api/v1/jobs",
        files={"raw_asr": (filename, json.dumps(_RAW_ASR).encode(), "application/json")},
        data=data,
    )
    assert resp.status_code == 202, resp.text
    return resp.json()["job_id"]


def test_raw_asr_job_title_defaults_to_uploaded_filename_stem(tmp_path: Path) -> None:
    client = _make_app(tmp_path)
    jid = _post_job(client, "2026-12-11_資安週會_raw_asr.json")
    assert client.get(f"/api/v1/jobs/{jid}").json()["title"] == "2026-12-11_資安週會"

    jid2 = _post_job(client, "供應鏈稽核.json")
    assert client.get(f"/api/v1/jobs/{jid2}").json()["title"] == "供應鏈稽核"


def test_raw_asr_job_explicit_title_wins(tmp_path: Path) -> None:
    client = _make_app(tmp_path)
    jid = _post_job(client, "x.json", title="  專案啟動會議  ")
    assert client.get(f"/api/v1/jobs/{jid}").json()["title"] == "專案啟動會議"


def test_list_jobs_q_searches_title_case_insensitive(tmp_path: Path) -> None:
    client = _make_app(tmp_path)
    _post_job(client, "SOC值班交接.json")
    _post_job(client, "防火牆規則異動.json")
    _post_job(client, "soc 月報.json")

    body = client.get("/api/v1/jobs", params={"q": "soc"}).json()
    assert body["total"] == 2
    assert {j["title"] for j in body["jobs"]} == {"SOC值班交接", "soc 月報"}

    assert client.get("/api/v1/jobs", params={"q": "防火牆"}).json()["total"] == 1
    assert client.get("/api/v1/jobs", params={"q": "不存在"}).json()["total"] == 0
    # 萬用字元按字面比對，不可當成 LIKE 模式
    assert client.get("/api/v1/jobs", params={"q": "%"}).json()["total"] == 0


def test_revoke_preview_includes_canonical_term_and_verified_flag(tmp_path: Path) -> None:
    client = _make_app(tmp_path)
    resp = client.post(
        "/api/v1/glossary/terms",
        json={"canonical_term": "零信任", "aliases": ["零新任"], "status": "active"},
    )
    assert resp.status_code in (200, 201), resp.text
    term_id = resp.json()["id"]
    resp = client.post(
        f"/api/v1/glossary/terms/{term_id}/aliases",
        json={"alias_text": "零信認", "source": "llm_auto", "is_verified": False},
    )
    assert resp.status_code in (200, 201), resp.text

    resp = client.post("/api/v1/glossary/revoke", json={"dry_run": True, "created_by": "system", "source": "llm_auto"})
    assert resp.status_code == 200, resp.text
    items = resp.json()["aliases"]
    assert [i["alias_text"] for i in items] == ["零信認"]
    assert items[0]["canonical_term"] == "零信任"
    assert items[0]["is_verified"] is False
