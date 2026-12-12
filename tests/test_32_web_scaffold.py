"""Ticket 32：meeting serve 自動託管 web/dist/ 與 SPA fallback 測試。"""

from __future__ import annotations

import types
from pathlib import Path

import pytest


def test_run_server_auto_serves_web_dist_and_spa_fallback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """未帶 --static-dir 且 web/dist/index.html 存在時，自動託管 SPA 與靜態資源。"""
    from fastapi.testclient import TestClient
    import pipeline.review_api as review_api

    dist_dir = tmp_path / "web_dist"
    assets_dir = dist_dir / "assets"
    assets_dir.mkdir(parents=True)
    (dist_dir / "index.html").write_text("<!doctype html><html><body>SPA_ROOT</body></html>", encoding="utf-8")
    (assets_dir / "app.js").write_text("console.log('ok');", encoding="utf-8")

    monkeypatch.setattr(review_api, "_default_web_dist_dir", lambda: dist_dir)

    captured_app: list = []
    fake_uvicorn = types.SimpleNamespace(run=lambda app, host, port: captured_app.append(app))
    monkeypatch.setitem(__import__("sys").modules, "uvicorn", fake_uvicorn)

    cfg = tmp_path / "empty.toml"
    cfg.write_text("", encoding="utf-8")
    review_api.run_server(
        host="127.0.0.1",
        port=18765,
        glossary_url=f"sqlite:///{tmp_path / 'g.db'}",
        jobs_db_url=f"sqlite:///{tmp_path / 'j.db'}",
        config_path=cfg,
        jobs_base_dir=tmp_path / "jobs",
    )

    assert len(captured_app) == 1
    client = TestClient(captured_app[0])

    # SPA 路由（/、/studio、/m/:id）皆回傳 index.html
    for route in ("/", "/studio", "/studio/jobs", "/m/abc-123"):
        resp = client.get(route)
        assert resp.status_code == 200
        assert "SPA_ROOT" in resp.text

    # 實體靜態資源直接回傳
    asset_resp = client.get("/assets/app.js")
    assert asset_resp.status_code == 200
    assert "console.log('ok');" in asset_resp.text

    # /api/... 未匹配端點不可誤 fallback 成 index.html
    api_404 = client.get("/api/v1/nonexistent-endpoint")
    assert api_404.status_code == 404


def test_run_server_warns_when_web_dist_missing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """缺少 web/dist/ 時只提供 API，並在 stderr 提示先執行 npm run build。"""
    from fastapi.testclient import TestClient
    import pipeline.review_api as review_api

    missing_dist = tmp_path / "missing_dist"
    monkeypatch.setattr(review_api, "_default_web_dist_dir", lambda: missing_dist)

    captured_app: list = []
    fake_uvicorn = types.SimpleNamespace(run=lambda app, host, port: captured_app.append(app))
    monkeypatch.setitem(__import__("sys").modules, "uvicorn", fake_uvicorn)

    cfg = tmp_path / "empty.toml"
    cfg.write_text("", encoding="utf-8")
    review_api.run_server(
        host="127.0.0.1",
        port=18765,
        glossary_url=f"sqlite:///{tmp_path / 'g.db'}",
        jobs_db_url=f"sqlite:///{tmp_path / 'j.db'}",
        config_path=cfg,
        jobs_base_dir=tmp_path / "jobs",
    )

    captured = capsys.readouterr()
    assert "cd web && npm run build" in captured.err

    client = TestClient(captured_app[0])
    assert client.get("/health").status_code == 200
    assert client.get("/").status_code == 404
