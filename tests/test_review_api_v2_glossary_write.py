"""審閱 API v2 工單 04：詞庫手動新增與批次撤銷（含試算預覽）測試套件。

涵蓋範圍：
  - GlossaryRepo.preview_revoke_aliases（SQLite 與 PostgreSQL 雙後端一致性）
  - POST /api/v1/glossary/terms（手動新增標準詞、拼音索引、初始別名、狀態驗證、X-Meeting-User）
  - POST /api/v1/glossary/terms/{term_id}/aliases（手動新增誤聽別名、拼音、404、X-Meeting-User）
  - POST /api/v1/glossary/revoke（dry_run 試算、實際刪除、跨時區 ISO-8601、422、PG 雙後端）
  - Bearer 認證與 OpenAPI 強型別結構檢查
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

PG_URL = os.environ.get("MEETING_TEST_PG_URL")
skip_pg = pytest.mark.skipif(
    not PG_URL, reason="MEETING_TEST_PG_URL 未設定，跳過 PostgreSQL 測試"
)


# ── Fixtures ──────────────────────────────────────────────────────────────


@pytest.fixture
def glossary_db(tmp_path: Path):
    """以暫存 SQLite 建立共用詞庫資料庫，回傳 (repo, url)。"""
    from pipeline.glossary.repo import open_glossary_repo

    db = tmp_path / "glossary.db"
    url = f"sqlite:///{db}"
    repo = open_glossary_repo(url)
    yield repo, url
    repo.close()


@pytest.fixture
def jobs_db(tmp_path: Path):
    """以暫存 SQLite 建立本機任務資料庫，回傳 (repo, url)。"""
    from pipeline.glossary.repo import open_job_repo

    db = tmp_path / "jobs.db"
    url = f"sqlite:///{db}"
    repo = open_job_repo(url)
    yield repo, url
    repo.close()


@pytest.fixture
def empty_config(tmp_path: Path) -> Path:
    """建立空的隔離設定檔，避免讀取外部或個人設定。"""
    cfg_file = tmp_path / "empty_config.toml"
    cfg_file.write_text("", encoding="utf-8")
    return cfg_file


@pytest.fixture
def api_client(tmp_path: Path, glossary_db, jobs_db, empty_config: Path):
    """建立注入暫存資料庫與隔離設定檔的 TestClient。"""
    from fastapi.testclient import TestClient
    from pipeline.review_api import create_app

    _, g_url = glossary_db
    _, j_url = jobs_db
    app = create_app(
        glossary_url=g_url,
        jobs_db_url=j_url,
        config_path=empty_config,
        domain="資安",
        jobs_base_dir=tmp_path / "jobs",
    )
    return TestClient(app)


@pytest.fixture
def pg_repo():
    """以 MEETING_TEST_PG_URL 建立 PostgreSQL GlossaryRepo，測試後清理。"""
    if not PG_URL:
        pytest.skip("MEETING_TEST_PG_URL 未設定")
    import psycopg
    from pipeline.glossary.repo import open_glossary_repo

    with psycopg.connect(PG_URL) as pre_conn:
        pre_conn.execute("DROP TABLE IF EXISTS glossary_aliases CASCADE")
        pre_conn.execute("DROP TABLE IF EXISTS glossary_terms CASCADE")
        pre_conn.execute("DROP TABLE IF EXISTS schema_migrations CASCADE")
        pre_conn.commit()

    repo = open_glossary_repo(PG_URL)
    yield repo

    try:
        repo._conn.execute("DELETE FROM glossary_aliases")
        repo._conn.execute("DELETE FROM glossary_terms")
        repo._conn.commit()
    except Exception:
        pass
    repo.close()


# ── Slice 1：GlossaryRepo.preview_revoke_aliases（SQLite & PostgreSQL）───


class TestPreviewRevokeAliasesRepo:
    def test_preview_matches_revoke_filters_without_deleting_sqlite(self, glossary_db):
        """SQLite preview_revoke_aliases 應依 created_by/source/since 回傳清單且不刪除資料。"""
        g_repo, _ = glossary_db
        tid = g_repo.add_term("資安署", "資安", "zh", status="active")
        aid_old = g_repo.upsert_alias(tid, "治安署", "llm_auto", created_by="bot_a")
        aid_new = g_repo.upsert_alias(tid, "子安署", "llm_auto", created_by="bot_a")
        g_repo.upsert_alias(tid, "資安處", "manual_seed", created_by="bot_a")
        g_repo.upsert_alias(tid, "司安署", "llm_auto", created_by="bot_b")

        # 刻意將 aid_old 與 aid_new 設為不同 UTC 時間以驗證跨時區比較
        g_repo._conn.execute(
            "UPDATE glossary_aliases SET last_seen_at = ? WHERE id = ?",
            ("2026-12-01 03:00:00", aid_old),
        )
        g_repo._conn.execute(
            "UPDATE glossary_aliases SET last_seen_at = ? WHERE id = ?",
            ("2026-12-10 04:00:00", aid_new),
        )
        g_repo._conn.commit()

        # 2026-12-10 12:00:00+08:00 等於 UTC 2026-12-10 04:00:00，應剛好命中 aid_new
        since_taipei = datetime(2026, 12, 10, 12, 0, 0, tzinfo=timezone(timedelta(hours=8)))
        preview = g_repo.preview_revoke_aliases(
            created_by="bot_a", since=since_taipei, source="llm_auto"
        )
        assert [a.id for a in preview] == [aid_new]
        assert preview[0].alias_text == "子安署"

        # 資料未被刪除
        assert g_repo.get_alias_by_id(aid_new) is not None
        assert g_repo.get_alias_by_id(aid_old) is not None

        # 實際 revoke 筆數應與 preview 完全一致
        deleted = g_repo.revoke_aliases(
            created_by="bot_a", since=since_taipei, source="llm_auto"
        )
        assert deleted == len(preview) == 1
        assert g_repo.get_alias_by_id(aid_new) is None
        assert g_repo.get_alias_by_id(aid_old) is not None


@skip_pg
class TestPreviewRevokeAliasesPg:
    def test_preview_matches_revoke_filters_pg(self, pg_repo):
        """PostgreSQL preview_revoke_aliases 應與 revoke_aliases 條件及跨時區比對一致。"""
        tid = pg_repo.add_term("資安署", "資安", "zh", status="active")
        aid_old = pg_repo.upsert_alias(tid, "治安署", "llm_auto", created_by="bot_a")
        aid_new = pg_repo.upsert_alias(tid, "子安署", "llm_auto", created_by="bot_a")
        pg_repo.upsert_alias(tid, "資安處", "manual_seed", created_by="bot_a")

        pg_repo._cur().execute(
            "UPDATE glossary_aliases SET last_seen_at = %s WHERE id = %s",
            (datetime(2026, 12, 1, 3, 0, 0), aid_old),
        )
        pg_repo._cur().execute(
            "UPDATE glossary_aliases SET last_seen_at = %s WHERE id = %s",
            (datetime(2026, 12, 10, 4, 0, 0), aid_new),
        )
        pg_repo._conn.commit()

        since_utc = datetime(2026, 12, 10, 4, 0, 0, tzinfo=timezone.utc)
        preview = pg_repo.preview_revoke_aliases(
            created_by="bot_a", since=since_utc, source="llm_auto"
        )
        assert [a.id for a in preview] == [aid_new]
        assert pg_repo.get_alias_by_id(aid_new) is not None

        deleted = pg_repo.revoke_aliases(
            created_by="bot_a", since=since_utc, source="llm_auto"
        )
        assert deleted == len(preview) == 1
        assert pg_repo.get_alias_by_id(aid_new) is None
        assert pg_repo.get_alias_by_id(aid_old) is not None


# ── Slice 2：POST /api/v1/glossary/terms（手動新增標準詞）──────────────────


class TestCreateGlossaryTermEndpoint:
    def test_create_term_with_aliases_computes_pinyin_and_persists_actor(
        self, api_client, glossary_db
    ):
        """POST /glossary/terms 應建立詞條、計算拼音、寫入已驗證手動別名並回傳 201。"""
        from pipeline.glossary.phonetic import to_pinyin

        g_repo, _ = glossary_db
        resp = api_client.post(
            "/api/v1/glossary/terms",
            json={
                "canonical_term": "零信任",
                "domain": "資安",
                "language": "zh",
                "description": "Zero Trust 架構原則",
                "priority_weight": 2.5,
                "status": "candidate",
                "aliases": ["靈信任", "  領信任  ", ""],
            },
            headers={"X-Meeting-User": "alice"},
        )
        assert resp.status_code == 201, resp.text
        body = resp.json()
        assert body["canonical_term"] == "零信任"
        assert body["domain_tag"] == "資安"
        assert body["language"] == "zh"
        assert body["description"] == "Zero Trust 架構原則"
        assert body["priority_weight"] == pytest.approx(2.5)
        assert body["status"] == "candidate"
        assert body["hit_count"] == 0
        assert isinstance(body["id"], int)

        # 回傳結構應與 GET /api/v1/glossary/terms 完全對齊
        list_resp = api_client.get(
            "/api/v1/glossary/terms", params={"domain": "資安", "q": "零信任"}
        )
        assert list_resp.status_code == 200
        assert list_resp.json()["terms"] == [body]

        # 資料庫確認拼音、建立者與初始別名（source=manual_seed, is_verified=1）
        term = g_repo.get_term(body["id"])
        assert term is not None
        assert term.phonetic_pinyin == to_pinyin("零信任")
        assert term.created_by == "alice"

        aliases = {a.alias_text: a for a in g_repo.list_aliases(body["id"])}
        assert set(aliases.keys()) == {"靈信任", "領信任"}
        for text_key, alias_obj in aliases.items():
            assert alias_obj.source == "manual_seed"
            assert alias_obj.is_verified == 1
            assert alias_obj.created_by == "alice"
            assert alias_obj.alias_pinyin == to_pinyin(text_key)

    @pytest.mark.parametrize(
        ("header_user", "cfg_user", "expected_actor"),
        [
            ("bob", "cfg_alice", "bob"),
            (None, "cfg_alice", "cfg_alice"),
            (None, None, "system"),
        ],
    )
    def test_create_term_defaults_and_actor_fallback(
        self,
        tmp_path: Path,
        glossary_db,
        jobs_db,
        header_user: str | None,
        cfg_user: str | None,
        expected_actor: str,
    ):
        """未傳選填欄位時應套用預設領域/語言/active，且建立者依 X-Meeting-User → config → system 解析。"""
        from fastapi.testclient import TestClient
        from pipeline.review_api import create_app

        g_repo, g_url = glossary_db
        _, j_url = jobs_db
        cfg_file = tmp_path / "cfg.toml"
        cfg_file.write_text(
            f'user = "{cfg_user}"\n' if cfg_user else "", encoding="utf-8"
        )
        client = TestClient(
            create_app(
                glossary_url=g_url,
                jobs_db_url=j_url,
                config_path=cfg_file,
                domain="金融",
                jobs_base_dir=tmp_path / "jobs",
            )
        )
        headers = {"X-Meeting-User": header_user} if header_user else {}
        resp = client.post(
            "/api/v1/glossary/terms",
            json={"canonical_term": "KYC"},
            headers=headers,
        )
        assert resp.status_code == 201, resp.text
        body = resp.json()
        assert body["domain_tag"] == "金融"
        assert body["language"] == "zh"
        assert body["status"] == "active"
        assert body["priority_weight"] == pytest.approx(1.0)
        assert body["aliases"] == []

        term = g_repo.get_term(body["id"])
        assert term is not None
        assert term.created_by == expected_actor

    @pytest.mark.parametrize(
        "payload",
        [
            {"canonical_term": ""},
            {"canonical_term": "   "},
            {"canonical_term": "資安署", "status": "deprecated"},
            {"canonical_term": "資安署", "status": "archived"},
        ],
    )
    def test_create_term_invalid_payload_returns_422(self, api_client, payload):
        """空詞條或非 active/candidate 狀態應回傳 HTTP 422。"""
        resp = api_client.post("/api/v1/glossary/terms", json=payload)
        assert resp.status_code == 422


# ── Slice 3：POST /api/v1/glossary/terms/{term_id}/aliases ────────────────


class TestCreateGlossaryAliasEndpoint:
    def test_create_alias_computes_pinyin_and_persists_actor(
        self, api_client, glossary_db
    ):
        """POST /glossary/terms/{term_id}/aliases 應寫入別名、計算拼音並回傳 201。"""
        from pipeline.glossary.phonetic import to_pinyin

        g_repo, _ = glossary_db
        tid = g_repo.add_term("資安署", "資安", "zh", status="active")

        resp = api_client.post(
            f"/api/v1/glossary/terms/{tid}/aliases",
            json={"alias_text": "治安署"},
            headers={"X-Meeting-User": "carol"},
        )
        assert resp.status_code == 201, resp.text
        body = resp.json()
        assert isinstance(body["id"], int)
        assert body["term_id"] == tid
        assert body["alias_text"] == "治安署"
        assert body["source"] == "manual_seed"
        assert body["occurrence_count"] == 1
        assert body["confidence_score"] == pytest.approx(1.0)
        assert body["is_verified"] is True
        assert body["created_by"] == "carol"
        assert isinstance(body["last_seen_at"], str) and len(body["last_seen_at"]) > 0

        stored = g_repo.get_alias_by_id(body["id"])
        assert stored is not None
        assert stored.alias_pinyin == to_pinyin("治安署")
        assert stored.created_by == "carol"
        assert stored.is_verified == 1
        assert stored.source == "manual_seed"

    def test_create_alias_custom_source_unverified_and_actor_fallback(
        self, tmp_path: Path, glossary_db, jobs_db
    ):
        """支援自訂 source 與 is_verified=False，未帶標頭時退回設定檔使用者。"""
        from fastapi.testclient import TestClient
        from pipeline.review_api import create_app

        g_repo, g_url = glossary_db
        _, j_url = jobs_db
        tid = g_repo.add_term("資安署", "資安", "zh", status="active")

        cfg_file = tmp_path / "cfg.toml"
        cfg_file.write_text('user = "cfg_reviewer"\n', encoding="utf-8")
        client = TestClient(
            create_app(
                glossary_url=g_url,
                jobs_db_url=j_url,
                config_path=cfg_file,
                domain="資安",
                jobs_base_dir=tmp_path / "jobs",
            )
        )

        resp = client.post(
            f"/api/v1/glossary/terms/{tid}/aliases",
            json={
                "alias_text": "子安署",
                "source": "human_diff",
                "is_verified": False,
            },
        )
        assert resp.status_code == 201, resp.text
        body = resp.json()
        assert body["source"] == "human_diff"
        assert body["is_verified"] is False
        assert body["created_by"] == "cfg_reviewer"

        stored = g_repo.get_alias_by_id(body["id"])
        assert stored is not None
        assert stored.is_verified == 0
        assert stored.created_by == "cfg_reviewer"

    def test_create_alias_term_not_found_returns_404(self, api_client):
        """找不到標準詞時應回傳 HTTP 404。"""
        resp = api_client.post(
            "/api/v1/glossary/terms/999999/aliases",
            json={"alias_text": "治安署"},
        )
        assert resp.status_code == 404

    @pytest.mark.parametrize("alias_text", ["", "   "])
    def test_create_alias_blank_text_returns_422(
        self, api_client, glossary_db, alias_text: str
    ):
        """alias_text 為空或純空白時應回傳 HTTP 422。"""
        g_repo, _ = glossary_db
        tid = g_repo.add_term("資安署", "資安", "zh", status="active")
        resp = api_client.post(
            f"/api/v1/glossary/terms/{tid}/aliases",
            json={"alias_text": alias_text},
        )
        assert resp.status_code == 422


# ── Slice 4：POST /api/v1/glossary/revoke（試算與實際撤銷、跨時區、PG）─────


class TestRevokeGlossaryAliasesEndpoint:
    def test_revoke_dry_run_then_execute_with_cross_timezone_since(
        self, api_client, glossary_db
    ):
        """dry_run=true 只試算不刪除；dry_run=false 刪除筆數與試算一致，且支援跨時區 ISO-8601。"""
        g_repo, _ = glossary_db
        tid = g_repo.add_term("資安署", "資安", "zh", status="active")
        aid_before = g_repo.upsert_alias(tid, "治安署", "llm_auto", created_by="bot_a")
        aid_target = g_repo.upsert_alias(tid, "子安署", "llm_auto", created_by="bot_a")
        aid_manual = g_repo.upsert_alias(tid, "資安處", "manual_seed", created_by="bot_a")
        aid_other = g_repo.upsert_alias(tid, "司安署", "llm_auto", created_by="bot_b")

        g_repo._conn.execute(
            "UPDATE glossary_aliases SET last_seen_at = ? WHERE id = ?",
            ("2026-12-09 23:59:59", aid_before),
        )
        g_repo._conn.execute(
            "UPDATE glossary_aliases SET last_seen_at = ? WHERE id = ?",
            ("2026-12-10 04:00:00", aid_target),
        )
        g_repo._conn.commit()

        # +08:00 與 Z 代表同一 UTC 時刻（2026-12-10T04:00:00Z）
        for since_iso in ("2026-12-10T12:00:00+08:00", "2026-12-10T04:00:00Z"):
            dry_resp = api_client.post(
                "/api/v1/glossary/revoke",
                json={
                    "created_by": "bot_a",
                    "since": since_iso,
                    "source": "llm_auto",
                    "dry_run": True,
                },
            )
            assert dry_resp.status_code == 200, dry_resp.text
            dry_body = dry_resp.json()
            assert dry_body["dry_run"] is True
            assert dry_body["deleted"] == 0
            assert dry_body["affected_count"] == 1
            assert len(dry_body["aliases"]) == 1
            assert dry_body["aliases"][0]["id"] == aid_target
            assert dry_body["aliases"][0]["alias_text"] == "子安署"
            # 確認未刪除任何資料
            assert g_repo.get_alias_by_id(aid_target) is not None

        # 執行實際刪除
        exec_resp = api_client.post(
            "/api/v1/glossary/revoke",
            json={
                "created_by": "bot_a",
                "since": "2026-12-10T12:00:00+08:00",
                "source": "llm_auto",
                "dry_run": False,
            },
        )
        assert exec_resp.status_code == 200, exec_resp.text
        exec_body = exec_resp.json()
        assert exec_body["dry_run"] is False
        assert exec_body["deleted"] == 1
        assert exec_body["affected_count"] == 1
        assert exec_body["aliases"] == []

        assert g_repo.get_alias_by_id(aid_target) is None
        assert g_repo.get_alias_by_id(aid_before) is not None
        assert g_repo.get_alias_by_id(aid_manual) is not None
        assert g_repo.get_alias_by_id(aid_other) is not None

    def test_revoke_defaults_source_and_omitted_since(self, api_client, glossary_db):
        """未傳 source 與 since 時應預設撤銷該建立者所有 llm_auto 別名。"""
        g_repo, _ = glossary_db
        tid = g_repo.add_term("CPO", "資安", "zh", status="active")
        g_repo.upsert_alias(tid, "西批歐", "llm_auto", created_by="bot_x")
        g_repo.upsert_alias(tid, "希批歐", "llm_auto", created_by="bot_x")
        g_repo.upsert_alias(tid, "手動別名", "manual_seed", created_by="bot_x")

        resp = api_client.post(
            "/api/v1/glossary/revoke",
            json={"created_by": "bot_x"},
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["dry_run"] is False
        assert body["source"] == "llm_auto"
        assert body["deleted"] == 2
        assert g_repo.get_alias(tid, "手動別名") is not None

    @pytest.mark.parametrize(
        "payload",
        [
            {"created_by": ""},
            {"created_by": "   "},
            {"created_by": "bot_a", "since": "not-a-date"},
            {"created_by": "bot_a", "since": "2026-13-99"},
            {"created_by": "bot_a", "since": ""},
        ],
    )
    def test_revoke_invalid_payload_returns_422(self, api_client, payload):
        """空白 created_by 或無效 ISO-8601 since 字串應回傳 HTTP 422。"""
        resp = api_client.post("/api/v1/glossary/revoke", json=payload)
        assert resp.status_code == 422


@skip_pg
class TestRevokeGlossaryAliasesPgEndpoint:
    def test_revoke_endpoint_pg_dry_run_and_execute_cross_timezone(
        self, tmp_path: Path, pg_repo, jobs_db, empty_config: Path
    ):
        """PostgreSQL 後端透過 HTTP revoke 端點於跨時區篩選下試算與刪除應一致。"""
        from fastapi.testclient import TestClient
        from pipeline.review_api import create_app

        _, j_url = jobs_db
        tid = pg_repo.add_term("資安署", "資安", "zh", status="active")
        aid_old = pg_repo.upsert_alias(tid, "治安署", "llm_auto", created_by="pg_bot")
        aid_new = pg_repo.upsert_alias(tid, "子安署", "llm_auto", created_by="pg_bot")

        pg_repo._cur().execute(
            "UPDATE glossary_aliases SET last_seen_at = %s WHERE id = %s",
            (datetime(2026, 12, 9, 23, 0, 0), aid_old),
        )
        pg_repo._cur().execute(
            "UPDATE glossary_aliases SET last_seen_at = %s WHERE id = %s",
            (datetime(2026, 12, 10, 4, 0, 0), aid_new),
        )
        pg_repo._conn.commit()

        client = TestClient(
            create_app(
                glossary_url=PG_URL,
                jobs_db_url=j_url,
                config_path=empty_config,
                domain="資安",
                jobs_base_dir=tmp_path / "jobs",
            )
        )

        dry_resp = client.post(
            "/api/v1/glossary/revoke",
            json={
                "created_by": "pg_bot",
                "since": "2026-12-10T12:00:00+08:00",
                "dry_run": True,
            },
        )
        assert dry_resp.status_code == 200, dry_resp.text
        dry_body = dry_resp.json()
        assert dry_body["affected_count"] == 1
        assert [a["id"] for a in dry_body["aliases"]] == [aid_new]
        assert pg_repo.get_alias_by_id(aid_new) is not None

        exec_resp = client.post(
            "/api/v1/glossary/revoke",
            json={
                "created_by": "pg_bot",
                "since": "2026-12-10T12:00:00+08:00",
                "dry_run": False,
            },
        )
        assert exec_resp.status_code == 200, exec_resp.text
        assert exec_resp.json()["deleted"] == 1
        assert pg_repo.get_alias_by_id(aid_new) is None
        assert pg_repo.get_alias_by_id(aid_old) is not None


# ── Slice 5：Bearer 認證、OpenAPI 強型別契約與 SPA 靜態託管共存 ──────────


class TestAuthAndOpenApiSchema:
    def test_write_and_revoke_endpoints_require_bearer_auth(
        self, tmp_path: Path, glossary_db, jobs_db, empty_config, monkeypatch
    ):
        """設定 SERVICE_API_KEY 後，新增與撤銷端點未帶憑證皆回傳 401，帶正確憑證皆通過。"""
        monkeypatch.setenv("SERVICE_API_KEY", "secret-write-key")
        from fastapi.testclient import TestClient
        from pipeline.review_api import create_app

        g_repo, g_url = glossary_db
        _, j_url = jobs_db
        tid = g_repo.add_term("既有詞條", "資安", "zh", status="active")

        app = create_app(
            glossary_url=g_url,
            jobs_db_url=j_url,
            config_path=empty_config,
            domain="資安",
            jobs_base_dir=tmp_path / "jobs",
        )
        client = TestClient(app)

        # 未帶 token 一律 401
        assert (
            client.post(
                "/api/v1/glossary/terms",
                json={"canonical_term": "零信任"},
            ).status_code
            == 401
        )
        assert (
            client.post(
                f"/api/v1/glossary/terms/{tid}/aliases",
                json={"alias_text": "既有誤聽"},
            ).status_code
            == 401
        )
        assert (
            client.post(
                "/api/v1/glossary/revoke",
                json={"created_by": "bot_a", "dry_run": True},
            ).status_code
            == 401
        )

        # 帶正確 Bearer token 應全數通過
        headers = {"Authorization": "Bearer secret-write-key"}
        r_term = client.post(
            "/api/v1/glossary/terms",
            json={"canonical_term": "零信任"},
            headers=headers,
        )
        assert r_term.status_code == 201

        r_alias = client.post(
            f"/api/v1/glossary/terms/{tid}/aliases",
            json={"alias_text": "既有誤聽"},
            headers=headers,
        )
        assert r_alias.status_code == 201

        r_revoke = client.post(
            "/api/v1/glossary/revoke",
            json={"created_by": "bot_a", "dry_run": True},
            headers=headers,
        )
        assert r_revoke.status_code == 200

    def test_openapi_schema_includes_typed_models_for_write_and_revoke(
        self, api_client
    ):
        """OpenAPI 規格應包含手動新增標準詞、新增別名與批次撤銷端點的強型別 Schema。"""
        schema = api_client.get("/openapi.json").json()
        paths = schema["paths"]

        assert "post" in paths["/api/v1/glossary/terms"]
        assert "post" in paths["/api/v1/glossary/terms/{term_id}/aliases"]
        assert "post" in paths["/api/v1/glossary/revoke"]

        schemas = schema["components"]["schemas"]
        for model_name in (
            "CreateGlossaryTermRequest",
            "GlossaryTermOut",
            "CreateAliasRequest",
            "CreateAliasResponse",
            "RevokeAliasesRequest",
            "RevokeAliasPreviewItem",
            "RevokeAliasesResponse",
        ):
            assert model_name in schemas

        # 確認 CreateGlossaryTermRequest.status 僅允許 active 與 candidate
        assert set(schemas["CreateGlossaryTermRequest"]["properties"]["status"]["enum"]) == {
            "active",
            "candidate",
        }
        assert "id" in schemas["CreateAliasResponse"]["properties"]
        assert "dry_run" in schemas["RevokeAliasesResponse"]["properties"]
        assert "affected_count" in schemas["RevokeAliasesResponse"]["properties"]
        assert "deleted" in schemas["RevokeAliasesResponse"]["properties"]
        assert "aliases" in schemas["RevokeAliasesResponse"]["properties"]

    def test_endpoints_work_with_static_spa_fallback_enabled(
        self, tmp_path: Path, glossary_db, jobs_db, empty_config
    ):
        """啟用 static_dir 時，所有新端點仍應正常註冊於 SPA fallback 之前。"""
        from fastapi.testclient import TestClient
        from pipeline.review_api import create_app

        _, g_url = glossary_db
        _, j_url = jobs_db
        static_dir = tmp_path / "dist"
        static_dir.mkdir()
        (static_dir / "index.html").write_text("<html>SPA</html>", encoding="utf-8")

        client = TestClient(
            create_app(
                glossary_url=g_url,
                jobs_db_url=j_url,
                config_path=empty_config,
                domain="資安",
                jobs_base_dir=tmp_path / "jobs",
                static_dir=static_dir,
            )
        )

        r_term = client.post(
            "/api/v1/glossary/terms",
            json={"canonical_term": "資安署"},
        )
        assert r_term.status_code == 201
        tid = r_term.json()["id"]

        r_alias = client.post(
            f"/api/v1/glossary/terms/{tid}/aliases",
            json={"alias_text": "治安署"},
        )
        assert r_alias.status_code == 201

        r_revoke = client.post(
            "/api/v1/glossary/revoke",
            json={"created_by": "system", "dry_run": True},
        )
        assert r_revoke.status_code == 200

        # SPA 頁面仍可存取
        assert "SPA" in client.get("/glossary/new").text
