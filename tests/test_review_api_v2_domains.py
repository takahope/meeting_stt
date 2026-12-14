"""審閱 API v2：領域（預設詞庫）生命週期管理端點測試（Ticket 57）。"""

from __future__ import annotations

import json
import tomllib
from pathlib import Path

import pytest


def _make_domain_client(
    tmp_path: Path,
    *,
    config_toml: str = "",
    app_domain: str | None = None,
):
    """建立完全隔離的領域生命週期測試環境。"""
    from fastapi.testclient import TestClient
    from pipeline.glossary.repo import open_glossary_repo, open_job_repo
    from pipeline.review_api import create_app

    g_url = f"sqlite:///{tmp_path / 'glossary.db'}"
    j_url = f"sqlite:///{tmp_path / 'jobs.db'}"
    open_glossary_repo(g_url).close()
    open_job_repo(j_url).close()

    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text(config_toml, encoding="utf-8")

    app = create_app(
        glossary_url=g_url,
        jobs_db_url=j_url,
        config_path=cfg_path,
        domain=app_domain,
        jobs_base_dir=tmp_path / "jobs",
        secrets_path=tmp_path / "secrets.toml",
        job_executor=lambda f: f(),
    )
    return TestClient(app), g_url, j_url, cfg_path


class TestGlossaryDomainsListAndCreate:
    def test_list_domains_empty_db_returns_200(self, tmp_path: Path) -> None:
        """資料庫共有 0 個領域時，GET /api/v1/glossary/domains 回傳空陣列與 200 OK。"""
        client, _, _, _ = _make_domain_client(tmp_path)
        resp = client.get("/api/v1/glossary/domains")
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["domains"] == []
        assert body["default_domain"] == "資安"
        assert body["total"] == 0

    def test_create_domain_persists_and_rejects_duplicate_or_invalid(self, tmp_path: Path) -> None:
        """POST /api/v1/glossary/domains 支援 201 建立、409 撞名與 422 名稱格式驗證。"""
        from pipeline.glossary.repo import open_glossary_repo

        client, g_url, _, _ = _make_domain_client(tmp_path, config_toml='domain = "醫療"\n')

        resp = client.post(
            "/api/v1/glossary/domains",
            json={"name": "  醫療  ", "description": "臨床與病歷詞庫"},
            headers={"X-Meeting-User": "alice"},
        )
        assert resp.status_code == 201, resp.text
        created = resp.json()
        assert created["name"] == "醫療"
        assert created["description"] == "臨床與病歷詞庫"
        assert created["term_count"] == 0
        assert created["active_term_count"] == 0
        assert created["alias_count"] == 0
        assert created["verified_alias_count"] == 0
        assert created["is_default"] is True

        # 重複撞名 → 409
        dup = client.post("/api/v1/glossary/domains", json={"name": "醫療"})
        assert dup.status_code == 409

        # 非法名稱 → 422（含控制字元與斜線 / \）
        for bad_name in ["", "   ", "a" * 65, "醫療\n", "醫療\x00", "醫療/臨床", "醫療\\臨床"]:
            bad = client.post("/api/v1/glossary/domains", json={"name": bad_name})
            assert bad.status_code in (400, 422), f"{bad_name!r} 回傳 {bad.status_code}"

        # 加入詞條與別名後 GET 應回傳正確統計與 is_default
        g_repo = open_glossary_repo(g_url)
        tid = g_repo.add_term("電子病歷", "醫療", "zh", status="active")
        g_repo.upsert_alias(tid, "電子病力", "manual_seed", is_verified=1)
        g_repo.upsert_alias(tid, "電子病理", "llm_auto", is_verified=0)
        g_repo.close()

        list_resp = client.get("/api/v1/glossary/domains")
        assert list_resp.status_code == 200
        items = list_resp.json()["domains"]
        assert len(items) == 1
        assert items[0]["name"] == "醫療"
        assert items[0]["term_count"] == 1
        assert items[0]["active_term_count"] == 1
        assert items[0]["alias_count"] == 2
        assert items[0]["verified_alias_count"] == 1
        assert items[0]["is_default"] is True


class TestGlossaryDomainsPatch:
    def test_rename_domain_cascades_across_glossary_jobs_and_both_config_keys(
        self, tmp_path: Path
    ) -> None:
        """PATCH 改名須原子同步詞庫、任務與觀察記錄，以及 config.toml 頂層與 [pipeline] 領域。"""
        from pipeline.glossary.repo import open_glossary_repo, open_job_repo

        cfg_toml = 'domain = "資安"\n\n[pipeline]\ndomain = "資安"\nlanguage = "zh"\n'
        client, g_url, j_url, cfg_path = _make_domain_client(tmp_path, config_toml=cfg_toml)

        g_repo = open_glossary_repo(g_url)
        g_repo.create_domain("資安", description="舊說明")
        g_repo.create_domain("醫療", description="醫療")
        tid = g_repo.add_term("資安署", "資安", "zh")
        g_repo.close()

        j_repo = open_job_repo(j_url)
        j_repo.create_job(
            "job-1", "a.m4a", "資安",
            job_status="llm_done",
            request_params=json.dumps({"domain": "資安"}, ensure_ascii=False),
        )
        j_repo.add_alias_observation("治安署", "資安署", "資安", "hash1", "cohere")
        j_repo.close()

        # 不存在 → 404（含送出 new_name == name 且 description is None 時亦須優先回 404）
        assert client.patch("/api/v1/glossary/domains/未知", json={"description": "x"}).status_code == 404
        assert client.patch("/api/v1/glossary/domains/未知", json={"new_name": "未知"}).status_code == 404
        # 存在但未帶任何有效變更 → 400
        assert client.patch("/api/v1/glossary/domains/資安", json={"new_name": "資安"}).status_code == 400
        # 撞名 → 409
        assert client.patch("/api/v1/glossary/domains/資安", json={"new_name": "醫療"}).status_code == 409
        # 非法新名稱 → 400/422
        for bad_new in ["bad\nname", "資安/雲端", "資安\\雲端"]:
            assert client.patch("/api/v1/glossary/domains/資安", json={"new_name": bad_new}).status_code in (400, 422)
        # 空變更 → 400/422
        assert client.patch("/api/v1/glossary/domains/資安", json={}).status_code in (400, 422)

        # 執行改名 + 修改說明
        resp = client.patch(
            "/api/v1/glossary/domains/資安",
            json={"new_name": "資訊安全", "description": "新說明"},
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["name"] == "資訊安全"
        assert data["description"] == "新說明"
        assert data["term_count"] == 1
        assert data["is_default"] is True

        # 1. 共用詞庫已更新
        g_repo = open_glossary_repo(g_url)
        assert g_repo.get_domain("資安") is None
        assert g_repo.get_term(tid).domain_tag == "資訊安全"
        g_repo.close()

        # 2. 本機任務與觀察記錄已更新
        j_repo = open_job_repo(j_url)
        assert j_repo.get_job("job-1")["domain_tag"] == "資訊安全"
        assert j_repo.count_alias_observations("治安署", "資安署", "資安") == (0, 0)
        assert j_repo.count_alias_observations("治安署", "資安署", "資訊安全") == (1, 1)
        j_repo.close()

        # 3. config.toml 頂層與 [pipeline].domain 皆同步更新
        saved = tomllib.loads(cfg_path.read_text(encoding="utf-8"))
        assert saved["domain"] == "資訊安全"
        assert saved["pipeline"]["domain"] == "資訊安全"
        assert saved["pipeline"]["language"] == "zh"

        # 4. 流程設定 effective_domain 同步反映
        pl_resp = client.get("/api/v1/settings/pipeline").json()
        assert pl_resp["domain"] == "資訊安全"
        assert pl_resp["effective_domain"] == "資訊安全"


class TestGlossaryDomainsDelete:
    @pytest.mark.parametrize("active_status", ["queued", "running", "transcribing", "processing"])
    def test_delete_blocked_with_409_when_active_jobs_exist(
        self, tmp_path: Path, active_status: str
    ) -> None:
        """該領域尚有進行中任務時，DELETE 回傳 409 Conflict 且不刪除資料。"""
        from pipeline.glossary.repo import open_glossary_repo, open_job_repo

        client, g_url, j_url, _ = _make_domain_client(tmp_path)
        g_repo = open_glossary_repo(g_url)
        g_repo.create_domain("資安")
        g_repo.add_term("資安署", "資安", "zh")
        g_repo.close()

        j_repo = open_job_repo(j_url)
        j_repo.create_job("active-1", "a.m4a", "資安", job_status=active_status)
        j_repo.close()

        resp = client.delete("/api/v1/glossary/domains/資安")
        assert resp.status_code == 409
        assert "1" in resp.json()["detail"]

        g_repo = open_glossary_repo(g_url)
        assert g_repo.get_domain("資安") is not None
        g_repo.close()

    def test_delete_migrate_merges_terms_updates_jobs_and_config(self, tmp_path: Path) -> None:
        """mode=migrate 須合併衝突標準詞與別名、搬遷任務與觀察記錄，並把 config 預設改指目標領域。"""
        from pipeline.glossary.repo import open_glossary_repo, open_job_repo

        cfg_toml = 'domain = "舊領域"\n\n[pipeline]\ndomain = "舊領域"\n'
        client, g_url, j_url, cfg_path = _make_domain_client(tmp_path, config_toml=cfg_toml)

        g_repo = open_glossary_repo(g_url)
        g_repo.create_domain("舊領域")
        g_repo.create_domain("目標領域")
        t_src = g_repo.add_term("零信任", "舊領域", "zh", status="active", priority_weight=2.0)
        g_repo.upsert_alias(t_src, "靈信任", "manual_seed", is_verified=1)
        t_dst = g_repo.add_term("零信任", "目標領域", "zh", status="candidate", priority_weight=1.0)
        g_repo.upsert_alias(t_dst, "靈信任", "llm_auto", is_verified=0)
        g_repo.close()

        j_repo = open_job_repo(j_url)
        j_repo.create_job("j-done", "a.m4a", "舊領域", job_status="llm_done")
        j_repo.add_alias_observation("靈信任", "零信任", "舊領域", "h1", "cohere")
        j_repo.close()

        # migrate 缺 target_domain 或非法 target_domain → 400
        assert client.delete("/api/v1/glossary/domains/舊領域", params={"mode": "migrate"}).status_code == 400
        assert client.delete("/api/v1/glossary/domains/舊領域", params={"mode": "migrate", "target_domain": "bad/slash"}).status_code == 400
        # migrate 目標與來源相同 → 400
        assert client.delete("/api/v1/glossary/domains/舊領域", params={"mode": "migrate", "target_domain": "舊領域"}).status_code == 400
        # migrate 目標不存在 → 404
        assert (
            client.delete(
                "/api/v1/glossary/domains/舊領域",
                params={"mode": "migrate", "target_domain": "不存在"},
            ).status_code
            == 404
        )

        resp = client.delete(
            "/api/v1/glossary/domains/舊領域",
            params={"mode": "migrate", "target_domain": "目標領域"},
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["deleted"] is True
        assert body["mode"] == "migrate"
        assert body["target_domain"] == "目標領域"

        g_repo = open_glossary_repo(g_url)
        assert g_repo.get_domain("舊領域") is None
        merged = g_repo.get_term_by_canonical("零信任", "目標領域", "zh")
        assert merged is not None
        assert merged.status == "active"
        aliases = g_repo.list_aliases(merged.id)
        assert len(aliases) == 1
        assert aliases[0].is_verified == 1
        assert aliases[0].occurrence_count == 2
        g_repo.close()

        j_repo = open_job_repo(j_url)
        assert j_repo.get_job("j-done")["domain_tag"] == "目標領域"
        assert j_repo.count_alias_observations("靈信任", "零信任", "目標領域") == (1, 1)
        j_repo.close()

        saved = tomllib.loads(cfg_path.read_text(encoding="utf-8"))
        assert saved["domain"] == "目標領域"
        assert saved["pipeline"]["domain"] == "目標領域"

    def test_delete_terms_preserves_history_clears_config_and_allows_zero_domains(
        self, tmp_path: Path
    ) -> None:
        """mode=delete_terms 清除詞庫與觀察、保留歷史任務、清空 config 指向，並允許刪至 0 個領域。"""
        from pipeline.glossary.repo import open_glossary_repo, open_job_repo

        cfg_toml = 'domain = "general"\n\n[pipeline]\ndomain = "general"\n'
        client, g_url, j_url, cfg_path = _make_domain_client(tmp_path, config_toml=cfg_toml)

        g_repo = open_glossary_repo(g_url)
        g_repo.create_domain("general")
        tid = g_repo.add_term("專有名詞", "general", "zh")
        g_repo.upsert_alias(tid, "專有名字", "manual_seed", is_verified=1)
        g_repo.close()

        j_repo = open_job_repo(j_url)
        j_repo.create_job("j-done", "a.m4a", "general", job_status="llm_done")
        j_repo.create_job("j-fail", "b.m4a", "general", job_status="failed")
        j_repo.add_alias_observation("專有名字", "專有名詞", "general", "h1", "cohere")
        j_repo.close()

        # 不保護 general 或最後一個領域
        resp = client.delete("/api/v1/glossary/domains/general")
        assert resp.status_code == 200, resp.text
        assert resp.json()["mode"] == "delete_terms"
        assert resp.json()["affected_terms"] == 1
        assert resp.json()["affected_aliases"] == 1

        # 刪至 0 個領域仍正常回傳
        list_resp = client.get("/api/v1/glossary/domains")
        assert list_resp.status_code == 200
        assert list_resp.json()["domains"] == []
        assert list_resp.json()["default_domain"] == "資安"

        # config.toml 兩處指向已被清除，effective_domain 回退 '資安'
        saved = tomllib.loads(cfg_path.read_text(encoding="utf-8"))
        assert "domain" not in saved
        assert "domain" not in saved.get("pipeline", {})
        assert client.get("/api/v1/settings/pipeline").json()["effective_domain"] == "資安"

        # 觀察記錄清除，歷史已完成／失敗任務保留原領域
        j_repo = open_job_repo(j_url)
        assert j_repo.count_alias_observations("專有名字", "專有名詞", "general") == (0, 0)
        assert j_repo.get_job("j-done")["domain_tag"] == "general"
        assert j_repo.get_job("j-fail")["domain_tag"] == "general"
        j_repo.close()

        # 刪除後仍可重新建立領域
        recreate = client.post("/api/v1/glossary/domains", json={"name": "新領域"})
        assert recreate.status_code == 201

        # 不存在的領域 → 404
        assert client.delete("/api/v1/glossary/domains/不存在").status_code == 404
