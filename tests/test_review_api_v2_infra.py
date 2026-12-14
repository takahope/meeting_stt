"""HTTP 審閱 API v2 基礎設施驗收測試（工單 01：CORS、靜態託管、操作者歸屬）。"""

from __future__ import annotations

from pathlib import Path

import pytest


@pytest.fixture
def isolated_app_kwargs(tmp_path: Path) -> dict:
    """提供完全隔離的暫存 SQLite DB 與空設定檔參數，避免受本機設定干擾。"""
    from pipeline.glossary.repo import open_glossary_repo, open_job_repo

    g_url = f"sqlite:///{tmp_path / 'glossary.db'}"
    j_url = f"sqlite:///{tmp_path / 'jobs.db'}"
    open_glossary_repo(g_url).close()
    open_job_repo(j_url).close()

    empty_cfg = tmp_path / "empty_config.toml"
    empty_cfg.write_text("", encoding="utf-8")

    return {
        "glossary_url": g_url,
        "jobs_db_url": j_url,
        "config_path": empty_cfg,
        "jobs_base_dir": tmp_path / "jobs",
    }


@pytest.mark.parametrize(
    "origin",
    [
        "http://localhost:5173",
        "https://localhost:8443",
        "http://localhost",
        "http://127.0.0.1:3000",
        "https://127.0.0.1",
        "http://[::1]:5173",
        "https://[::1]",
    ],
)
def test_cors_allows_loopback_origins_preflight_and_request(
    isolated_app_kwargs: dict, origin: str
) -> None:
    """本機回環來源（localhost / 127.0.0.1 / [::1] 任意埠號）的預檢與正式請求皆通過 CORS。"""
    from fastapi.testclient import TestClient
    from pipeline.review_api import create_app

    client = TestClient(create_app(**isolated_app_kwargs))

    preflight = client.options(
        "/api/v1/glossary/terms",
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "PUT",
            "Access-Control-Request-Headers": "Authorization, Content-Type, X-Meeting-User",
        },
    )
    assert preflight.status_code == 200
    assert preflight.headers.get("access-control-allow-origin") == origin
    allow_methods = {
        m.strip().upper()
        for m in preflight.headers.get("access-control-allow-methods", "").split(",")
        if m.strip()
    }
    assert {"GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"}.issubset(allow_methods)
    allow_headers = {
        h.strip().lower()
        for h in preflight.headers.get("access-control-allow-headers", "").split(",")
        if h.strip()
    }
    assert {"authorization", "content-type", "x-meeting-user"}.issubset(allow_headers)

    resp = client.get("/health", headers={"Origin": origin})
    assert resp.status_code == 200
    assert resp.headers.get("access-control-allow-origin") == origin


@pytest.mark.parametrize(
    "origin",
    [
        "https://evil.example.com",
        "http://localhost.evil.com:5173",
        "http://192.168.1.50:5173",
    ],
)
def test_cors_blocks_unlisted_external_origins(
    isolated_app_kwargs: dict, origin: str
) -> None:
    """未列入允許清單的外部來源無法取得 CORS 放行標頭。"""
    from fastapi.testclient import TestClient
    from pipeline.review_api import create_app

    client = TestClient(create_app(**isolated_app_kwargs))

    preflight = client.options(
        "/api/v1/glossary/terms",
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "GET",
        },
    )
    assert preflight.status_code == 400
    assert "access-control-allow-origin" not in preflight.headers

    resp = client.get("/health", headers={"Origin": origin})
    assert resp.status_code == 200
    assert "access-control-allow-origin" not in resp.headers


def test_cors_allows_custom_origins_param(isolated_app_kwargs: dict) -> None:
    """透過 create_app(cors_origins=...) 加入的額外來源可取得 CORS 放行。"""
    from fastapi.testclient import TestClient
    from pipeline.review_api import create_app

    client = TestClient(
        create_app(
            **isolated_app_kwargs,
            cors_origins=["https://review.lan:8443", "http://192.168.10.20:3000"],
        )
    )

    allowed = client.get("/health", headers={"Origin": "https://review.lan:8443"})
    assert allowed.status_code == 200
    assert allowed.headers.get("access-control-allow-origin") == "https://review.lan:8443"

    blocked = client.get("/health", headers={"Origin": "https://other.lan:8443"})
    assert blocked.status_code == 200
    assert "access-control-allow-origin" not in blocked.headers


def test_cors_allows_origins_from_env(
    isolated_app_kwargs: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    """透過環境變數 MEETING_CORS_ORIGINS（逗號分隔）加入的來源可取得 CORS 放行。"""
    from fastapi.testclient import TestClient
    from pipeline.review_api import create_app

    monkeypatch.setenv("MEETING_CORS_ORIGINS", " https://a.lan , https://b.lan:9000 ")
    client = TestClient(create_app(**isolated_app_kwargs))

    resp_a = client.options(
        "/api/v1/glossary/terms",
        headers={"Origin": "https://a.lan", "Access-Control-Request-Method": "GET"},
    )
    assert resp_a.status_code == 200
    assert resp_a.headers.get("access-control-allow-origin") == "https://a.lan"

    resp_b = client.get("/health", headers={"Origin": "https://b.lan:9000"})
    assert resp_b.headers.get("access-control-allow-origin") == "https://b.lan:9000"


def test_cors_never_opens_wildcard(
    isolated_app_kwargs: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    """即使傳入或設定 '*'，CORS 也絕不開放萬用字元來源。"""
    from fastapi.testclient import TestClient
    from pipeline.review_api import create_app

    monkeypatch.setenv("MEETING_CORS_ORIGINS", "*, https://allowed.lan")
    client = TestClient(create_app(**isolated_app_kwargs, cors_origins=["*"]))

    blocked = client.get("/health", headers={"Origin": "https://evil.example.com"})
    assert "access-control-allow-origin" not in blocked.headers

    allowed = client.get("/health", headers={"Origin": "https://allowed.lan"})
    assert allowed.headers.get("access-control-allow-origin") == "https://allowed.lan"


def test_static_dir_serves_files_spa_fallback_and_preserves_api_404(
    isolated_app_kwargs: dict, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """掛載靜態目錄後，可服務首頁與資產、支援 SPA 子路由回退，且不攔截 /api/... 404 JSON。"""
    from fastapi.testclient import TestClient
    from pipeline.review_api import create_app

    static_dir = tmp_path / "dist"
    (static_dir / "assets").mkdir(parents=True)
    (static_dir / "index.html").write_text("<html><body>Review App</body></html>", encoding="utf-8")
    (static_dir / "assets" / "app.js").write_text("console.log('ok');", encoding="utf-8")
    (tmp_path / "secret.txt").write_text("TOP_SECRET", encoding="utf-8")

    monkeypatch.setenv("SERVICE_API_KEY", "secret-token")
    client = TestClient(create_app(**isolated_app_kwargs, static_dir=static_dir))

    # 根路徑與實體靜態資源可不帶 Bearer 存取
    root_resp = client.get("/")
    assert root_resp.status_code == 200
    assert "Review App" in root_resp.text

    asset_resp = client.get("/assets/app.js")
    assert asset_resp.status_code == 200
    assert "console.log('ok');" in asset_resp.text

    # SPA 前端子路由回退至 index.html
    spa_resp = client.get("/jobs/123/review")
    assert spa_resp.status_code == 200
    assert "Review App" in spa_resp.text

    # /health 與既有 /api/v1/... 路由不受靜態掛載覆蓋
    health_resp = client.get("/health")
    assert health_resp.status_code == 200
    assert health_resp.json() == {"status": "ok"}

    unauth_api = client.get("/api/v1/glossary/terms")
    assert unauth_api.status_code == 401

    auth_api = client.get(
        "/api/v1/glossary/terms",
        headers={"Authorization": "Bearer secret-token"},
    )
    assert auth_api.status_code == 200
    assert auth_api.json() == {"terms": [], "total": 0}

    # 不存在的 /api/... 路徑維持標準 404 JSON（不回退 index.html）
    missing_api_get = client.get("/api/v1/nonexistent")
    assert missing_api_get.status_code == 404
    assert "detail" in missing_api_get.json()
    assert "Review App" not in missing_api_get.text

    missing_api_root = client.get("/api/unknown")
    assert missing_api_root.status_code == 404
    assert "detail" in missing_api_root.json()

    # 路徑穿越嘗試不可讀取靜態目錄以外檔案
    traversal = client.get("/../secret.txt")
    assert "TOP_SECRET" not in traversal.text


def test_run_server_missing_static_dir_exits_2(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    """run_server 指定不存在的靜態目錄時，向 stderr 輸出錯誤並以結束碼 2 拒絕啟動。"""
    from pipeline.review_api import run_server

    missing_dir = tmp_path / "no-such-dist"
    with pytest.raises(SystemExit) as exc_info:
        run_server(static_dir=missing_dir)

    assert exc_info.value.code == 2
    assert str(missing_dir) in capsys.readouterr().err


def test_run_server_file_as_static_dir_exits_2(
    tmp_path: Path, capsys: pytest.CaptureFixture
) -> None:
    """run_server 傳入一般檔案而非目錄作為 static_dir 時，同樣以結束碼 2 拒絕啟動。"""
    from pipeline.review_api import run_server

    not_a_dir = tmp_path / "index.html"
    not_a_dir.write_text("hi", encoding="utf-8")
    with pytest.raises(SystemExit) as exc_info:
        run_server(static_dir=not_a_dir)

    assert exc_info.value.code == 2
    err = capsys.readouterr().err
    assert str(not_a_dir) in err
    assert "靜態" in err


def test_cli_serve_passes_cors_origins_and_static_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """meeting serve --cors-origins 與 --static-dir 正確傳遞至應用並生效。"""
    from unittest.mock import patch
    from fastapi.testclient import TestClient
    from pipeline.cli import main

    static_dir = tmp_path / "dist"
    static_dir.mkdir()
    (static_dir / "index.html").write_text("<html>SPA</html>", encoding="utf-8")

    captured: dict = {}

    def _fake_uvicorn_run(app, host="127.0.0.1", port=8765):
        captured["app"] = app
        captured["host"] = host
        captured["port"] = port

    with patch("uvicorn.run", side_effect=_fake_uvicorn_run):
        code = main(
            [
                "serve",
                "--cors-origins",
                "https://lan-a.example.com, https://lan-b.example.com:8443",
                "--static-dir",
                str(static_dir),
            ]
        )

    assert code == 0
    client = TestClient(captured["app"])

    cors_resp = client.get("/health", headers={"Origin": "https://lan-a.example.com"})
    assert cors_resp.headers.get("access-control-allow-origin") == "https://lan-a.example.com"

    cors_resp2 = client.get("/health", headers={"Origin": "https://lan-b.example.com:8443"})
    assert cors_resp2.headers.get("access-control-allow-origin") == "https://lan-b.example.com:8443"

    root_resp = client.get("/")
    assert root_resp.status_code == 200
    assert "SPA" in root_resp.text


def test_cli_serve_missing_static_dir_exits_2(
    tmp_path: Path, capsys: pytest.CaptureFixture
) -> None:
    """meeting serve --static-dir 指定不存在目錄時以結束碼 2 拒絕啟動。"""
    from pipeline.cli import main

    missing_dir = tmp_path / "missing-dist"
    with pytest.raises(SystemExit) as exc_info:
        main(["serve", "--static-dir", str(missing_dir)])

    assert exc_info.value.code == 2
    err = capsys.readouterr().err
    assert str(missing_dir) in err
    assert "靜態" in err


def _make_raw_asr_bytes(text: str = "我們確認治安署的流程") -> bytes:
    """建立最小可用的 raw_asr.json 位元組。"""
    import tempfile
    import os
    from pipeline.raw_asr import (
        RawAsr,
        RawEngineInfo,
        RawEngineResult,
        RawSegment,
        RawWordResult,
        write_raw_asr,
    )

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
                results={
                    "cohere": RawEngineResult(
                        text=text,
                        words=[
                            RawWordResult(word="我們", start=0.5, end=1.0),
                            RawWordResult(word="確認", start=1.2, end=1.8),
                        ],
                        error=None,
                    )
                },
            )
        ],
        engines={
            "cohere": RawEngineInfo(
                model="cohere-transcribe-2.0",
                runtime="mlx-audio 0.6",
                seconds=10.0,
            )
        },
    )
    fd, path = tempfile.mkstemp(suffix=".json")
    os.close(fd)
    try:
        write_raw_asr(Path(path), raw_asr)
        return Path(path).read_bytes()
    finally:
        os.unlink(path)


@pytest.mark.parametrize(
    ("header_value", "config_user", "expected_actor"),
    [
        ("  alice\x00\x1f\r  ", "bob", "alice"),
        ("u" * 80, "bob", "u" * 64),
        ("   \x00\x7f   ", "bob", "bob"),
        (None, "bob", "bob"),
        (None, None, "system"),
    ],
)
def test_put_final_resolves_actor_from_header_config_or_system(
    tmp_path: Path,
    header_value: str | None,
    config_user: str | None,
    expected_actor: str,
) -> None:
    """PUT /api/v1/jobs/{id}/final 依 X-Meeting-User → 設定檔 user → 'system' 寫入 created_by。"""
    import uuid
    from fastapi.testclient import TestClient
    from pipeline.glossary.repo import open_glossary_repo, open_job_repo
    from pipeline.review_api import create_app

    g_url = f"sqlite:///{tmp_path / 'glossary.db'}"
    j_url = f"sqlite:///{tmp_path / 'jobs.db'}"
    open_glossary_repo(g_url).close()
    j_repo = open_job_repo(j_url)
    job_id = str(uuid.uuid4())
    j_repo.create_job(job_id, audio_uri="test://audio.m4a")
    j_repo.update_llm_corrected_text(job_id, {"1": "搜艾西技術在業界廣泛使用"})
    j_repo.close()

    cfg_path = tmp_path / "config.toml"
    cfg_content = f'user = "{config_user}"\n' if config_user else ""
    cfg_path.write_text(cfg_content, encoding="utf-8")

    client = TestClient(
        create_app(
            glossary_url=g_url,
            jobs_db_url=j_url,
            config_path=cfg_path,
            jobs_base_dir=tmp_path / "jobs",
        )
    )

    headers = {"X-Meeting-User": header_value} if header_value is not None else {}
    resp = client.put(
        f"/api/v1/jobs/{job_id}/final",
        json={"transcript": "SoIC技術在業界廣泛使用"},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text

    g_repo = open_glossary_repo(g_url)
    try:
        terms_with_aliases = g_repo.list_terms_with_aliases(
            domain_tag="資安", language="zh", status=None
        )
    finally:
        g_repo.close()

    assert len(terms_with_aliases) == 1
    term, aliases = terms_with_aliases[0]
    assert term.canonical_term == "SoIC"
    assert term.created_by == expected_actor
    assert len(aliases) == 1
    assert aliases[0].created_by == expected_actor


@pytest.mark.parametrize(
    ("header_value", "config_user", "expected_actor"),
    [
        ("  carol\x07\x1b  ", "bob", "carol"),
        ("x" * 70, None, "x" * 64),
        (None, "bob", "bob"),
        (None, None, "system"),
    ],
)
def test_create_job_resolves_actor_into_track_a_writeback(
    tmp_path: Path,
    header_value: str | None,
    config_user: str | None,
    expected_actor: str,
) -> None:
    """POST /api/v1/jobs 透過 X-Meeting-User → 設定檔 user → 'system' 寫入軌道 A 別名 created_by。"""
    import json
    from io import BytesIO
    from unittest.mock import patch
    from fastapi.testclient import TestClient
    from pipeline.glossary.repo import open_glossary_repo, open_job_repo
    from pipeline.review_api import create_app

    g_url = f"sqlite:///{tmp_path / 'glossary.db'}"
    j_url = f"sqlite:///{tmp_path / 'jobs.db'}"
    g_repo = open_glossary_repo(g_url)
    term_id = g_repo.add_term("資安署", "資安", "zh", status="active")
    g_repo.close()
    open_job_repo(j_url).close()

    cfg_path = tmp_path / "config.toml"
    cfg_content = f'user = "{config_user}"\n' if config_user else ""
    cfg_path.write_text(cfg_content, encoding="utf-8")

    llm_payload = json.dumps(
        {
            "segments": [
                {
                    "segment_id": 1,
                    "corrected_text": "我們確認資安署的流程",
                    "applied_corrections": [
                        {
                            "term_id": term_id,
                            "wrong_span": "資安暑",
                            "canonical_term": "資安署",
                            "confidence": 0.95,
                            "reason": "同音誤聽",
                        }
                    ],
                }
            ]
        },
        ensure_ascii=False,
    )

    class _FakeLocalProvider:
        name = "fake"
        locality = "local"
        max_prompt_bytes = None

        def complete(self, system: str, user: str, json_schema=None) -> str:
            return llm_payload

    # job_executor=lambda f: f() 確保背景任務在同一執行緒內同步完成
    # （patch 的範圍在同一 with 區塊內，不會提早失效）
    client = TestClient(
        create_app(
            glossary_url=g_url,
            jobs_db_url=j_url,
            config_path=cfg_path,
            jobs_base_dir=tmp_path / "jobs",
            job_executor=lambda f: f(),
        )
    )

    raw_bytes = _make_raw_asr_bytes("我們確認資安暑的流程")
    headers = {"X-Meeting-User": header_value} if header_value is not None else {}
    with patch("pipeline.llm.registry.parse_provider", return_value=_FakeLocalProvider()):
        resp = client.post(
            "/api/v1/jobs",
            data={"no_summary": "true", "correction_llm": "local:/fake.gguf"},
            files={"raw_asr": ("raw_asr.json", BytesIO(raw_bytes), "application/json")},
            headers=headers,
        )

    assert resp.status_code == 202, resp.text

    g_repo_check = open_glossary_repo(g_url)
    try:
        terms_with_aliases = g_repo_check.list_terms_with_aliases(domain_tag="資安", language="zh")
    finally:
        g_repo_check.close()

    _, aliases = terms_with_aliases[0]
    alias = next(a for a in aliases if a.alias_text == "資安暑")
    assert alias.created_by == expected_actor


def test_create_app_with_empty_config_is_isolated_from_user_and_cwd_configs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """注入空暫存 config_path 時，即使家目錄與工作目錄存在個人設定檔也不受干擾。"""
    import uuid
    from fastapi.testclient import TestClient
    from pipeline.glossary.repo import open_glossary_repo, open_job_repo
    from pipeline.review_api import create_app

    fake_home = tmp_path / "home"
    (fake_home / ".config" / "meeting-stt").mkdir(parents=True)
    (fake_home / ".config" / "meeting-stt" / "config.toml").write_text(
        'user = "home_user"\ndomain = "medical"\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("HOME", str(fake_home))

    cwd_dir = tmp_path / "cwd"
    cwd_dir.mkdir()
    (cwd_dir / "meeting_stt.toml").write_text(
        'user = "cwd_user"\ndomain = "legal"\n',
        encoding="utf-8",
    )
    monkeypatch.chdir(cwd_dir)

    empty_cfg = tmp_path / "empty.toml"
    empty_cfg.write_text("", encoding="utf-8")
    g_url = f"sqlite:///{tmp_path / 'glossary.db'}"
    j_url = f"sqlite:///{tmp_path / 'jobs.db'}"
    open_glossary_repo(g_url).close()
    j_repo = open_job_repo(j_url)
    job_id = str(uuid.uuid4())
    j_repo.create_job(job_id, audio_uri="test://audio.m4a")
    j_repo.update_llm_corrected_text(job_id, {"1": "搜艾西技術在業界廣泛使用"})
    j_repo.close()

    client = TestClient(
        create_app(
            glossary_url=g_url,
            jobs_db_url=j_url,
            config_path=empty_cfg,
            jobs_base_dir=tmp_path / "jobs",
        )
    )
    resp = client.put(
        f"/api/v1/jobs/{job_id}/final",
        json={"transcript": "SoIC技術在業界廣泛使用"},
    )
    assert resp.status_code == 200, resp.text

    g_repo = open_glossary_repo(g_url)
    try:
        terms = g_repo.list_terms_with_aliases(domain_tag="資安", language="zh", status=None)
    finally:
        g_repo.close()
    assert len(terms) == 1
    assert terms[0][0].created_by == "system"


def test_corrupted_toml_config_falls_back_to_default_config(tmp_path: Path) -> None:
    """config_path 指向語法損毀的 TOML 檔案時，不應拋出 ImportError，能正常退回預設 Config()。"""
    from fastapi.testclient import TestClient
    from pipeline.glossary.repo import open_glossary_repo, open_job_repo
    from pipeline.review_api import create_app

    g_url = f"sqlite:///{tmp_path / 'glossary.db'}"
    j_url = f"sqlite:///{tmp_path / 'jobs.db'}"
    open_glossary_repo(g_url).close()
    open_job_repo(j_url).close()

    broken_cfg = tmp_path / "broken.toml"
    broken_cfg.write_text("user = [unclosed\n", encoding="utf-8")

    client = TestClient(
        create_app(
            glossary_url=g_url,
            jobs_db_url=j_url,
            config_path=broken_cfg,
            jobs_base_dir=tmp_path / "jobs",
        )
    )
    resp = client.get("/api/v1/jobs")
    assert resp.status_code == 200
    assert resp.json()["total"] == 0


def test_review_api_default_paths_resolve_home_dynamically_after_import_and_create(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """未顯式傳入 jobs_base_dir 與 config_path 時，模組匯入與建 app 後切換 HOME 應動態解析新家目錄。"""
    import json
    from fastapi.testclient import TestClient
    from pipeline.review_api import create_app

    workdir = tmp_path / "empty_cwd"
    workdir.mkdir()
    monkeypatch.chdir(workdir)

    home_a = tmp_path / "home_a"
    home_b = tmp_path / "home_b"
    home_a.mkdir()
    home_b.mkdir()

    monkeypatch.setenv("HOME", str(home_a))
    # 建立 app 時未傳 jobs_base_dir、config_path、jobs_db_url
    app = create_app(job_executor=lambda _task: None)
    client = TestClient(app)

    # 先在 home_a 查詢設定寫入路徑
    resp_a = client.get("/api/v1/settings/llm")
    assert resp_a.status_code == 200
    expected_cfg_a = home_a / ".config" / "meeting-stt" / "config.toml"
    assert resp_a.json()["config_path"] == str(expected_cfg_a)

    # 建 app 後再切換 HOME 到 home_b：設定讀寫與任務工作目錄皆須落於 home_b
    monkeypatch.setenv("HOME", str(home_b))
    resp_b = client.get("/api/v1/settings/llm")
    assert resp_b.status_code == 200
    expected_cfg_b = home_b / ".config" / "meeting-stt" / "config.toml"
    assert resp_b.json()["config_path"] == str(expected_cfg_b)

    put_resp = client.put("/api/v1/settings/llm", json={"privacy": "local-only"})
    assert put_resp.status_code == 200, put_resp.text
    assert expected_cfg_b.is_file()
    assert not expected_cfg_a.exists()

    # 上傳 raw_asr.json 建單（不傳 jobs_base_dir），檔案應落在 home_b/.local/share/meeting-stt/jobs/<job_id>
    minimal_raw = json.dumps(
        {
            "schema_version": 1,
            "recording": "demo.m4a",
            "language": "zh",
            "diarization_backend": "pyannote",
            "engines": {
                "cohere": {"model": "cohere-transcribe", "runtime": "mlx", "seconds": 0.5}
            },
            "segments": [
                {
                    "segment_id": 1,
                    "start": 0.0,
                    "end": 1.0,
                    "speaker": "SPEAKER_00",
                    "results": {
                        "cohere": {"text": "測試", "words": None, "error": None}
                    },
                }
            ],
        },
        ensure_ascii=False,
    ).encode("utf-8")
    post_resp = client.post(
        "/api/v1/jobs",
        files={"raw_asr": ("demo_raw_asr.json", minimal_raw, "application/json")},
        data={"no_summary": "true", "no_correction": "true"},
    )
    assert post_resp.status_code == 202, post_resp.text
    job_id = post_resp.json()["job_id"]

    job_dir_b = home_b / ".local" / "share" / "meeting-stt" / "jobs" / job_id
    job_dir_a = home_a / ".local" / "share" / "meeting-stt" / "jobs" / job_id
    assert (job_dir_b / "raw_asr.json").is_file()
    assert not job_dir_a.exists()
