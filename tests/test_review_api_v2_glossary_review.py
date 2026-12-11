"""審閱 API v2 工單 03：詞庫待審清單、統計與審核操作測試套件。

涵蓋範圍：
  - GET  /api/v1/glossary/terms（pending 篩選、term description 與完整 alias 欄位）
  - GET  /api/v1/glossary/stats（全詞庫與分領域統計）
  - POST /api/v1/glossary/terms/{term_id}/aliases/verify（人工確認別名、404）
  - DELETE /api/v1/glossary/aliases/{alias_id}（單筆駁回刪除、不調 hit_count、404）
  - PATCH /api/v1/glossary/terms/{term_id}/status（狀態轉移、422、404、deprecated 不可逆 409）
  - SQLite 與 PostgreSQL（MEETING_TEST_PG_URL 條件執行）雙後端一致性
  - Bearer 認證與 OpenAPI 強型別結構檢查
"""

from __future__ import annotations

import os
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


# ── Slice 1：GET /api/v1/glossary/terms（擴充欄位與 pending 篩選）────────


class TestGlossaryTermsPendingAndFields:
    def test_terms_include_description_and_full_alias_fields(self, api_client, glossary_db):
        """詞條應包含 description；別名應包含 id、occurrence_count、confidence_score、created_by、last_seen_at。"""
        g_repo, _ = glossary_db
        tid = g_repo.add_term(
            "資安署",
            "資安",
            "zh",
            description="數位發展部資通安全署",
            status="active",
        )
        aid = g_repo.upsert_alias(
            tid,
            "治安署",
            "llm_auto",
            confidence_score=0.85,
            is_verified=0,
            created_by="alice",
        )
        g_repo.increment_alias_occurrence(aid)

        resp = api_client.get("/api/v1/glossary/terms", params={"domain": "資安"})
        assert resp.status_code == 200
        body = resp.json()
        assert body["total"] == 1
        term = body["terms"][0]
        assert term["description"] == "數位發展部資通安全署"
        assert len(term["aliases"]) == 1
        alias = term["aliases"][0]
        assert alias["id"] == aid
        assert alias["alias_text"] == "治安署"
        assert alias["source"] == "llm_auto"
        assert alias["occurrence_count"] == 2
        assert alias["confidence_score"] == pytest.approx(0.85)
        assert alias["is_verified"] is False
        assert alias["created_by"] == "alice"
        assert isinstance(alias["last_seen_at"], str) and len(alias["last_seen_at"]) > 0

    def test_pending_filter_returns_candidate_or_unverified_alias_only(
        self, api_client, glossary_db
    ):
        """pending=true 時僅回傳 candidate 詞條或底下含有未驗證別名的詞條。"""
        g_repo, _ = glossary_db
        # 1. candidate 詞條（即使沒有未驗證別名也應入列）
        g_repo.add_term("資安演習", "資安", "zh", status="candidate")
        # 2. active 詞條但有未驗證別名 → 應入列
        tid_mixed = g_repo.add_term("資安署", "資安", "zh", status="active")
        g_repo.upsert_alias(tid_mixed, "治安署", "llm_auto", is_verified=0)
        g_repo.upsert_alias(tid_mixed, "資安處", "manual_seed", is_verified=1)
        # 3. active 詞條且只有已驗證別名 → 不應入列
        tid_clean = g_repo.add_term("ISMS", "資安", "zh", status="active")
        g_repo.upsert_alias(tid_clean, "資安管理制度", "manual_seed", is_verified=1)
        # 4. active 詞條且無別名 → 不應入列
        g_repo.add_term("GCB", "資安", "zh", status="active")

        resp_pending = api_client.get(
            "/api/v1/glossary/terms", params={"domain": "資安", "pending": "true"}
        )
        assert resp_pending.status_code == 200
        body_pending = resp_pending.json()
        names = {t["canonical_term"] for t in body_pending["terms"]}
        assert names == {"資安演習", "資安署"}
        assert body_pending["total"] == 2

        # pending=false（預設）應回傳全部 4 個詞條
        resp_all = api_client.get("/api/v1/glossary/terms", params={"domain": "資安"})
        assert resp_all.status_code == 200
        assert resp_all.json()["total"] == 4

    def test_terms_filter_by_language_and_default_zh(self, api_client):
        """POST /api/v1/glossary/terms 建立 'en' 詞條後，可用 ?language=en 查出，且預設仍只查 'zh'。"""
        create_zh = api_client.post(
            "/api/v1/glossary/terms",
            json={"canonical_term": "零信任", "domain": "資安", "language": "zh"},
        )
        assert create_zh.status_code == 201

        create_en = api_client.post(
            "/api/v1/glossary/terms",
            json={"canonical_term": "Zero Trust", "domain": "資安", "language": "en"},
        )
        assert create_en.status_code == 201

        resp_default = api_client.get("/api/v1/glossary/terms", params={"domain": "資安"})
        assert resp_default.status_code == 200
        assert [t["canonical_term"] for t in resp_default.json()["terms"]] == ["零信任"]

        resp_en = api_client.get(
            "/api/v1/glossary/terms", params={"domain": "資安", "language": "en"}
        )
        assert resp_en.status_code == 200
        en_terms = resp_en.json()["terms"]
        assert [t["canonical_term"] for t in en_terms] == ["Zero Trust"]
        assert en_terms[0]["language"] == "en"


# ── Slice 2：GET /api/v1/glossary/stats ───────────────────────────────────


class TestGlossaryStats:
    def test_stats_overall_and_by_domain(self, api_client, glossary_db):
        """未指定 domain 回傳全詞庫統計；指定 domain 時僅統計該領域詞條與別名。"""
        g_repo, _ = glossary_db
        # 資安領域：1 active + 1 candidate，2 筆別名（1 已驗證、1 未驗證）
        t1 = g_repo.add_term("資安署", "資安", "zh", status="active")
        g_repo.upsert_alias(t1, "治安署", "llm_auto", is_verified=0)
        g_repo.upsert_alias(t1, "資安處", "manual_seed", is_verified=1)
        g_repo.add_term("零信任", "資安", "zh", status="candidate")

        # 醫療領域：1 active，1 筆已驗證別名
        t2 = g_repo.add_term("健保署", "醫療", "zh", status="active")
        g_repo.upsert_alias(t2, "建保署", "manual_seed", is_verified=1)

        # 全詞庫統計（不傳 domain）
        resp_all = api_client.get("/api/v1/glossary/stats")
        assert resp_all.status_code == 200
        s_all = resp_all.json()
        assert s_all == {
            "total_terms": 3,
            "active_terms": 2,
            "candidate_terms": 1,
            "total_aliases": 3,
            "verified_aliases": 2,
            "domains": ["資安", "醫療"],
        }

        # 分領域統計（domain=資安）
        resp_sec = api_client.get("/api/v1/glossary/stats", params={"domain": "資安"})
        assert resp_sec.status_code == 200
        s_sec = resp_sec.json()
        assert s_sec["total_terms"] == 2
        assert s_sec["active_terms"] == 1
        assert s_sec["candidate_terms"] == 1
        assert s_sec["total_aliases"] == 2
        assert s_sec["verified_aliases"] == 1
        assert s_sec["domains"] == ["資安", "醫療"]

    def test_stats_when_no_glossary_configured(self, tmp_path: Path, jobs_db, empty_config):
        """未設定詞庫 URL 時回傳全零統計。"""
        from fastapi.testclient import TestClient
        from pipeline.review_api import create_app

        _, j_url = jobs_db
        client = TestClient(
            create_app(
                glossary_url=None,
                jobs_db_url=j_url,
                config_path=empty_config,
                jobs_base_dir=tmp_path / "jobs",
            )
        )
        resp = client.get("/api/v1/glossary/stats")
        assert resp.status_code == 200
        assert resp.json() == {
            "total_terms": 0,
            "active_terms": 0,
            "candidate_terms": 0,
            "total_aliases": 0,
            "verified_aliases": 0,
            "domains": [],
        }


# ── Ticket 25：POST /api/v1/glossary/terms/{term_id}/aliases/unverify ────


class TestUnverifyAliasEndpoint:
    def test_unverify_alias_success_and_persists(self, api_client, glossary_db):
        """取消驗證後 is_verified=0，別名仍保留。"""
        g_repo, _ = glossary_db
        tid = g_repo.add_term("資安", "資安", "zh", status="active")
        aid = g_repo.upsert_alias(tid, "自然", "reference_diff", is_verified=1)

        resp = api_client.post(
            f"/api/v1/glossary/terms/{tid}/aliases/unverify",
            json={"alias_text": "自然"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["id"] == aid
        assert body["canonical_term"] == "資安"
        assert body["is_verified"] is False
        alias = g_repo.get_alias(tid, "自然")
        assert alias is not None and alias.is_verified == 0

    def test_unverify_alias_term_not_found_returns_404(self, api_client):
        resp = api_client.post(
            "/api/v1/glossary/terms/99999/aliases/unverify",
            json={"alias_text": "自然"},
        )
        assert resp.status_code == 404

    def test_unverify_alias_not_found_returns_404(self, api_client, glossary_db):
        g_repo, _ = glossary_db
        tid = g_repo.add_term("資安", "資安", "zh", status="active")
        resp = api_client.post(
            f"/api/v1/glossary/terms/{tid}/aliases/unverify",
            json={"alias_text": "不存在別名"},
        )
        assert resp.status_code == 404

    def test_unverify_alias_empty_text_returns_422(self, api_client, glossary_db):
        g_repo, _ = glossary_db
        tid = g_repo.add_term("資安", "資安", "zh", status="active")
        resp = api_client.post(
            f"/api/v1/glossary/terms/{tid}/aliases/unverify",
            json={"alias_text": "   "},
        )
        assert resp.status_code == 422


# ── Slice 3：POST /api/v1/glossary/terms/{term_id}/aliases/verify ─────────


class TestVerifyAliasEndpoint:
    def test_verify_alias_success_and_persists(self, api_client, glossary_db):
        """確認觀察中別名後應更新 is_verified=1，pending 篩選不再列出該詞條。"""
        g_repo, _ = glossary_db
        tid = g_repo.add_term("資安署", "資安", "zh", status="active")
        aid = g_repo.upsert_alias(tid, "治安署", "llm_auto", is_verified=0)

        resp = api_client.post(
            f"/api/v1/glossary/terms/{tid}/aliases/verify",
            json={"alias_text": "治安署"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["id"] == aid
        assert body["term_id"] == tid
        assert body["canonical_term"] == "資安署"
        assert body["alias_text"] == "治安署"
        assert body["is_verified"] is True

        # 資料庫持久化驗證
        alias = g_repo.get_alias(tid, "治安署")
        assert alias is not None
        assert alias.is_verified == 1

        # pending=true 不再包含該詞條
        pending_resp = api_client.get(
            "/api/v1/glossary/terms", params={"domain": "資安", "pending": "true"}
        )
        assert pending_resp.json()["total"] == 0

    def test_verify_alias_term_not_found_returns_404(self, api_client):
        """找不到標準詞時應回傳 HTTP 404。"""
        resp = api_client.post(
            "/api/v1/glossary/terms/99999/aliases/verify",
            json={"alias_text": "治安署"},
        )
        assert resp.status_code == 404

    def test_verify_alias_not_found_returns_404(self, api_client, glossary_db):
        """標準詞存在但別名不存在時應回傳 HTTP 404。"""
        g_repo, _ = glossary_db
        tid = g_repo.add_term("資安署", "資安", "zh", status="active")

        resp = api_client.post(
            f"/api/v1/glossary/terms/{tid}/aliases/verify",
            json={"alias_text": "不存在別名"},
        )
        assert resp.status_code == 404

    def test_verify_alias_empty_text_returns_422(self, api_client, glossary_db):
        """alias_text 為空或純空白時應回傳 HTTP 422。"""
        g_repo, _ = glossary_db
        tid = g_repo.add_term("資安署", "資安", "zh", status="active")

        resp = api_client.post(
            f"/api/v1/glossary/terms/{tid}/aliases/verify",
            json={"alias_text": "   "},
        )
        assert resp.status_code == 422


# ── Slice 4：DELETE /api/v1/glossary/aliases/{alias_id} 與 Repo 雙後端 ────


class TestDeleteAliasEndpointAndRepo:
    def test_delete_alias_removes_target_only_and_preserves_hit_count(
        self, api_client, glossary_db
    ):
        """刪除單筆誤聽別名後應移除該筆，不影響同詞條其他別名與 hit_count。"""
        g_repo, _ = glossary_db
        tid = g_repo.add_term("資安署", "資安", "zh", status="active")
        g_repo.increment_hit_count(tid)
        g_repo.increment_hit_count(tid)
        aid_drop = g_repo.upsert_alias(tid, "誤判別名", "llm_auto", is_verified=0)
        aid_keep = g_repo.upsert_alias(tid, "治安署", "manual_seed", is_verified=1)

        resp = api_client.delete(f"/api/v1/glossary/aliases/{aid_drop}")
        assert resp.status_code == 200
        body = resp.json()
        assert body == {
            "deleted": True,
            "alias_id": aid_drop,
            "term_id": tid,
            "alias_text": "誤判別名",
        }

        # 資料庫確認：目標別名已刪除、其他別名仍在、hit_count 不變
        assert g_repo.get_alias_by_id(aid_drop) is None
        kept = g_repo.get_alias_by_id(aid_keep)
        assert kept is not None and kept.alias_text == "治安署"
        term = g_repo.get_term(tid)
        assert term is not None and term.hit_count == 2

        # 再次刪除同一筆應回傳 404
        resp2 = api_client.delete(f"/api/v1/glossary/aliases/{aid_drop}")
        assert resp2.status_code == 404

    def test_delete_alias_not_found_returns_404(self, api_client):
        """不存在的 alias_id 應回傳 HTTP 404。"""
        resp = api_client.delete("/api/v1/glossary/aliases/999999")
        assert resp.status_code == 404

    def test_repo_get_and_delete_alias_sqlite(self, glossary_db):
        """SQLite GlossaryRepo：get_alias_by_id 與 delete_alias 行為驗證。"""
        g_repo, _ = glossary_db
        tid = g_repo.add_term("資安署", "資安", "zh", status="active")
        g_repo.increment_hit_count(tid)
        aid = g_repo.upsert_alias(tid, "治安署", "llm_auto", is_verified=0)

        found = g_repo.get_alias_by_id(aid)
        assert found is not None
        assert found.id == aid
        assert found.alias_text == "治安署"

        assert g_repo.delete_alias(aid) is True
        assert g_repo.get_alias_by_id(aid) is None
        assert g_repo.delete_alias(aid) is False
        assert g_repo.get_term(tid).hit_count == 1


@skip_pg
class TestDeleteAliasPg:
    def test_repo_get_and_delete_alias_pg(self, pg_repo):
        """PostgreSQL GlossaryRepo：get_alias_by_id 與 delete_alias 與 SQLite 行為一致。"""
        tid = pg_repo.add_term("資安署", "資安", "zh", status="active")
        pg_repo.increment_hit_count(tid)
        aid_drop = pg_repo.upsert_alias(tid, "誤判別名", "llm_auto", is_verified=0)
        aid_keep = pg_repo.upsert_alias(tid, "治安署", "manual_seed", is_verified=1)

        found = pg_repo.get_alias_by_id(aid_drop)
        assert found is not None
        assert found.id == aid_drop
        assert found.alias_text == "誤判別名"

        assert pg_repo.delete_alias(aid_drop) is True
        assert pg_repo.get_alias_by_id(aid_drop) is None
        assert pg_repo.delete_alias(aid_drop) is False
        assert pg_repo.get_alias_by_id(aid_keep) is not None
        assert pg_repo.get_term(tid).hit_count == 1

        s = pg_repo.stats(domain_tag="資安")
        assert s.total_aliases == 1
        assert s.verified_aliases == 1


# ── Slice 5：PATCH /api/v1/glossary/terms/{term_id}/status ────────────────


class TestPatchTermStatusEndpoint:
    def test_promote_candidate_to_active_and_deprecate(self, api_client, glossary_db):
        """candidate → active 與 active → deprecated 皆應成功並持久化。"""
        g_repo, _ = glossary_db
        tid = g_repo.add_term("零信任", "資安", "zh", status="candidate")

        resp1 = api_client.patch(
            f"/api/v1/glossary/terms/{tid}/status",
            json={"status": "active"},
        )
        assert resp1.status_code == 200
        assert resp1.json() == {
            "id": tid,
            "canonical_term": "零信任",
            "previous_status": "candidate",
            "status": "active",
        }
        assert g_repo.get_term(tid).status == "active"

        resp2 = api_client.patch(
            f"/api/v1/glossary/terms/{tid}/status",
            json={"status": "deprecated"},
        )
        assert resp2.status_code == 200
        assert resp2.json() == {
            "id": tid,
            "canonical_term": "零信任",
            "previous_status": "active",
            "status": "deprecated",
        }
        assert g_repo.get_term(tid).status == "deprecated"

    def test_deprecated_term_cannot_be_reverted_returns_409(
        self, api_client, glossary_db
    ):
        """已廢棄（deprecated）詞條嘗試轉為 active 或 candidate 應回傳 HTTP 409。"""
        g_repo, _ = glossary_db
        tid = g_repo.add_term("舊版標準", "資安", "zh", status="deprecated")

        for target_status in ("active", "candidate"):
            resp = api_client.patch(
                f"/api/v1/glossary/terms/{tid}/status",
                json={"status": target_status},
            )
            assert resp.status_code == 409
            assert g_repo.get_term(tid).status == "deprecated"

    def test_invalid_status_returns_422(self, api_client, glossary_db):
        """非合法狀態值應回傳 HTTP 422。"""
        g_repo, _ = glossary_db
        tid = g_repo.add_term("零信任", "資安", "zh", status="candidate")

        resp = api_client.patch(
            f"/api/v1/glossary/terms/{tid}/status",
            json={"status": "archived"},
        )
        assert resp.status_code == 422

    def test_term_not_found_returns_404(self, api_client):
        """找不到詞條應回傳 HTTP 404。"""
        resp = api_client.patch(
            "/api/v1/glossary/terms/999999/status",
            json={"status": "active"},
        )
        assert resp.status_code == 404


# ── Slice 6：Bearer 認證與 OpenAPI 強型別契約檢查 ─────────────────────────


class TestAuthAndOpenApiSchema:
    def test_all_glossary_endpoints_require_bearer_auth(
        self, tmp_path: Path, glossary_db, jobs_db, empty_config, monkeypatch
    ):
        """設定 SERVICE_API_KEY 後，所有詞庫查詢與審核端點未帶有效憑證均應回傳 401。"""
        monkeypatch.setenv("SERVICE_API_KEY", "secret-v2-key")
        from fastapi.testclient import TestClient
        from pipeline.review_api import create_app

        g_repo, g_url = glossary_db
        _, j_url = jobs_db
        tid = g_repo.add_term("資安署", "資安", "zh", status="candidate")
        aid = g_repo.upsert_alias(tid, "治安署", "llm_auto", is_verified=0)

        app = create_app(
            glossary_url=g_url,
            jobs_db_url=j_url,
            config_path=empty_config,
            domain="資安",
            jobs_base_dir=tmp_path / "jobs",
        )
        client = TestClient(app)

        # 未帶 token 一律 401
        assert client.get("/api/v1/glossary/terms").status_code == 401
        assert client.get("/api/v1/glossary/stats").status_code == 401
        assert (
            client.post(
                f"/api/v1/glossary/terms/{tid}/aliases/verify",
                json={"alias_text": "治安署"},
            ).status_code
            == 401
        )
        assert client.delete(f"/api/v1/glossary/aliases/{aid}").status_code == 401
        assert (
            client.patch(
                f"/api/v1/glossary/terms/{tid}/status",
                json={"status": "active"},
            ).status_code
            == 401
        )

        # 帶正確 Bearer token 應全數通過
        headers = {"Authorization": "Bearer secret-v2-key"}
        assert client.get("/api/v1/glossary/terms", headers=headers).status_code == 200
        assert client.get("/api/v1/glossary/stats", headers=headers).status_code == 200
        assert (
            client.post(
                f"/api/v1/glossary/terms/{tid}/aliases/verify",
                json={"alias_text": "治安署"},
                headers=headers,
            ).status_code
            == 200
        )
        assert (
            client.patch(
                f"/api/v1/glossary/terms/{tid}/status",
                json={"status": "active"},
                headers=headers,
            ).status_code
            == 200
        )
        assert (
            client.delete(
                f"/api/v1/glossary/aliases/{aid}",
                headers=headers,
            ).status_code
            == 200
        )

    def test_openapi_schema_includes_typed_models_for_glossary_endpoints(
        self, api_client
    ):
        """OpenAPI 規格應包含所有新增與擴充詞庫端點的強型別 Schema。"""
        schema = api_client.get("/openapi.json").json()
        paths = schema["paths"]

        assert "/api/v1/glossary/terms" in paths
        assert "/api/v1/glossary/stats" in paths
        assert "/api/v1/glossary/terms/{term_id}/aliases/verify" in paths
        assert "/api/v1/glossary/aliases/{alias_id}" in paths
        assert "/api/v1/glossary/terms/{term_id}/status" in paths

        # 確認回應與請求皆關聯到 components/schemas 強型別模型
        terms_params = {
            p["name"] for p in paths["/api/v1/glossary/terms"]["get"]["parameters"]
        }
        assert "pending" in terms_params
        assert "language" in terms_params

        schemas = schema["components"]["schemas"]
        assert "GlossaryTermsResponse" in schemas
        assert "GlossaryStatsResponse" in schemas
        assert "VerifyAliasRequest" in schemas
        assert "VerifyAliasResponse" in schemas
        assert "DeleteAliasResponse" in schemas
        assert "UpdateTermStatusRequest" in schemas
        assert "UpdateTermStatusResponse" in schemas

        # 確認 status enum 限制與新增欄位存在
        assert set(schemas["UpdateTermStatusRequest"]["properties"]["status"]["enum"]) == {
            "active",
            "candidate",
            "deprecated",
        }
        assert "description" in schemas["GlossaryTermOut"]["properties"]
        alias_props = schemas["GlossaryAliasOut"]["properties"]
        for field in (
            "id",
            "alias_text",
            "source",
            "occurrence_count",
            "confidence_score",
            "is_verified",
            "created_by",
            "last_seen_at",
        ):
            assert field in alias_props





