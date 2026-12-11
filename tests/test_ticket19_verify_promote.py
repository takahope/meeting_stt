"""
Ticket 19：verify-alias / promote / list --pending 測試套件。

SQLite 測試：永遠執行。
PostgreSQL 測試：需設定 MEETING_TEST_PG_URL 環境變數，否則跳過。

驗收項目：
  - verify-alias 後 apply_verified_aliases 會替換該別名
  - promote 後候選詞進 LLM 檢索（retrieval 只取 active）
  - 多詞條歧義 exit 2；不存在 exit 2
  - list --pending 只列待確認項目
  - Repo 新增 verify_alias / set_term_status 在 SQLite 與 PG 皆實作
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest

# ── PostgreSQL fixture ────────────────────────────────────────────────────

PG_URL = os.environ.get("MEETING_TEST_PG_URL")
skip_pg = pytest.mark.skipif(not PG_URL, reason="MEETING_TEST_PG_URL 未設定，跳過 PostgreSQL 測試")


# ── Fixtures ──────────────────────────────────────────────────────────────


@pytest.fixture
def sqlite_repo(tmp_path: Path):
    """以暫存 SQLite 資料庫建立 GlossaryRepo。"""
    from pipeline.glossary.repo import open_glossary_repo

    db = tmp_path / "t19.db"
    repo = open_glossary_repo(f"sqlite:///{db}")
    yield repo
    repo.close()


@pytest.fixture
def pg_repo():
    """以 MEETING_TEST_PG_URL 建立 PG GlossaryRepo，測試後清理。"""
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


def _url(tmp_path: Path) -> str:
    return f"sqlite:///{tmp_path / 't19_cli.db'}"


# ── verify_alias Repo 測試（SQLite）──────────────────────────────────────


class TestVerifyAliasSqlite:
    def test_verify_sets_is_verified(self, sqlite_repo):
        """verify_alias 後 is_verified 應為 1。"""
        tid = sqlite_repo.add_term("資安長", "資安", "zh", status="active")
        sqlite_repo.upsert_alias(tid, "資安長官", "llm_auto", is_verified=0)
        sqlite_repo.verify_alias(tid, "資安長官")
        alias = sqlite_repo.get_alias(tid, "資安長官")
        assert alias is not None
        assert alias.is_verified == 1

    def test_verify_nonexistent_alias_raises(self, sqlite_repo):
        """verify_alias 找不到別名應引發 ValueError。"""
        tid = sqlite_repo.add_term("資安長", "資安", "zh", status="active")
        with pytest.raises(ValueError, match="找不到別名"):
            sqlite_repo.verify_alias(tid, "不存在的別名")

    def test_verify_already_verified_is_idempotent(self, sqlite_repo):
        """已驗證的別名再次 verify 應正常（不引發例外）。"""
        tid = sqlite_repo.add_term("GCB", "資安", "zh", status="active")
        sqlite_repo.upsert_alias(tid, "政府資安基準", "manual", is_verified=1)
        sqlite_repo.verify_alias(tid, "政府資安基準")  # no exception
        alias = sqlite_repo.get_alias(tid, "政府資安基準")
        assert alias is not None
        assert alias.is_verified == 1


# ── set_term_status Repo 測試（SQLite）───────────────────────────────────


class TestSetTermStatusSqlite:
    def test_candidate_to_active(self, sqlite_repo):
        """candidate → active 應成功。"""
        tid = sqlite_repo.add_term("資安演習", "資安", "zh", status="candidate")
        sqlite_repo.set_term_status(tid, "active")
        term = sqlite_repo.get_term(tid)
        assert term is not None
        assert term.status == "active"

    def test_active_to_active_is_noop(self, sqlite_repo):
        """active → active 應 no-op 且不引發例外。"""
        tid = sqlite_repo.add_term("CPO", "資安", "zh", status="active")
        sqlite_repo.set_term_status(tid, "active")
        term = sqlite_repo.get_term(tid)
        assert term is not None
        assert term.status == "active"

    def test_deprecated_raises(self, sqlite_repo):
        """deprecated → active 應引發 ValueError。"""
        tid = sqlite_repo.add_term("舊詞", "資安", "zh", status="deprecated")
        with pytest.raises(ValueError, match="deprecated"):
            sqlite_repo.set_term_status(tid, "active")

    def test_nonexistent_term_raises(self, sqlite_repo):
        """不存在的詞條應引發 ValueError。"""
        with pytest.raises(ValueError, match="找不到詞條"):
            sqlite_repo.set_term_status(99999, "active")

    def test_active_to_deprecated_allowed(self, sqlite_repo):
        """active → deprecated 應成功（向下轉態允許）。"""
        tid = sqlite_repo.add_term("廢棄詞", "資安", "zh", status="active")
        sqlite_repo.set_term_status(tid, "deprecated")
        term = sqlite_repo.get_term(tid)
        assert term is not None
        assert term.status == "deprecated"


# ── verify_alias 驗收：apply_verified_aliases 整合 ────────────────────────


class TestVerifyAliasIntegration:
    def test_verified_alias_triggers_replacement(self, sqlite_repo):
        """verify_alias 後 apply_verified_aliases 應替換該別名。"""
        from pipeline.glossary.replace import apply_verified_aliases

        tid = sqlite_repo.add_term("資安長", "資安", "zh", status="active")
        sqlite_repo.upsert_alias(tid, "資安官員", "llm_auto", is_verified=0)
        # 驗證前：不替換
        result, replacements = apply_verified_aliases("會議中資安官員發言", sqlite_repo, "資安")
        assert "資安官員" in result
        assert len(replacements) == 0

        # 驗證後：應替換
        sqlite_repo.verify_alias(tid, "資安官員")
        result2, replacements2 = apply_verified_aliases("會議中資安官員發言", sqlite_repo, "資安")
        assert "資安長" in result2
        assert len(replacements2) == 1
        assert replacements2[0].alias == "資安官員"
        assert replacements2[0].canonical == "資安長"


# ── promote 驗收：retrieval 整合 ──────────────────────────────────────────


class TestPromoteIntegration:
    def test_candidate_not_retrieved(self, sqlite_repo):
        """candidate 狀態的詞條不應出現在 retrieval 結果。"""
        from pipeline.glossary.retrieval import retrieve_glossary_candidates

        tid = sqlite_repo.add_term("資安演練", "資安", "zh", status="candidate")
        sqlite_repo.upsert_alias(tid, "資安演練", "manual", is_verified=1)
        candidates = retrieve_glossary_candidates(
            ["資安演練今天開始"], sqlite_repo, "資安"
        )
        term_ids = [c.term_id for c in candidates]
        assert tid not in term_ids

    def test_after_promote_term_is_retrieved(self, sqlite_repo):
        """promote 後 active 詞條應進入 retrieval 結果。"""
        from pipeline.glossary.retrieval import retrieve_glossary_candidates

        tid = sqlite_repo.add_term("資安演練", "資安", "zh", status="candidate")
        sqlite_repo.upsert_alias(tid, "資安演練", "manual", is_verified=1)
        sqlite_repo.set_term_status(tid, "active")
        candidates = retrieve_glossary_candidates(
            ["資安演練今天開始"], sqlite_repo, "資安"
        )
        term_ids = [c.term_id for c in candidates]
        assert tid in term_ids


# ── CLI：verify-alias ─────────────────────────────────────────────────────


class TestCliVerifyAlias:
    def test_verify_alias_ok(self, tmp_path, capsys):
        """verify-alias 正常路徑：exit 0。"""
        from pipeline.glossary.cli import main

        url = _url(tmp_path)
        main(["--url", url, "--domain", "資安", "add", "--term", "資安長"])
        # 建立未驗證別名
        from pipeline.glossary.repo import open_glossary_repo
        repo = open_glossary_repo(url)
        try:
            tid = repo.add_term("資安長", "資安", "zh", status="active")
            repo.upsert_alias(tid, "資安長官", "llm_auto", is_verified=0)
        finally:
            repo.close()

        rc = main(["--url", url, "--domain", "資安", "verify-alias", "資安長官"])
        assert rc == 0

    def test_verify_alias_json_output(self, tmp_path, capsys):
        """verify-alias --json 應輸出 JSON 物件。"""
        from pipeline.glossary.cli import main
        from pipeline.glossary.repo import open_glossary_repo

        url = _url(tmp_path)
        repo = open_glossary_repo(url)
        try:
            tid = repo.add_term("CPO", "資安", "zh", status="active")
            repo.upsert_alias(tid, "資安長", "llm_auto", is_verified=0)
        finally:
            repo.close()

        rc = main(["--url", url, "--domain", "資安", "--json", "verify-alias", "資安長"])
        assert rc == 0
        data = json.loads(capsys.readouterr().out)
        assert data["action"] == "verify_alias"
        assert data["alias_text"] == "資安長"
        assert data["is_verified"] == 1

    def test_verify_alias_not_found_exit2(self, tmp_path, capsys):
        """找不到別名 → exit 2。"""
        from pipeline.glossary.cli import main

        url = _url(tmp_path)
        rc = main(["--url", url, "--domain", "資安", "verify-alias", "不存在的別名"])
        assert rc == 2

    def test_verify_alias_ambiguous_exit2(self, tmp_path, capsys):
        """同一別名對應多個詞條且未給 --term → exit 2 並列出候選。"""
        from pipeline.glossary.cli import main
        from pipeline.glossary.repo import open_glossary_repo

        url = _url(tmp_path)
        repo = open_glossary_repo(url)
        try:
            tid1 = repo.add_term("詞條甲", "資安", "zh", status="active")
            tid2 = repo.add_term("詞條乙", "資安", "zh", status="active")
            repo.upsert_alias(tid1, "相同別名", "llm_auto", is_verified=0)
            repo.upsert_alias(tid2, "相同別名", "llm_auto", is_verified=0)
        finally:
            repo.close()

        rc = main(["--url", url, "--domain", "資安", "verify-alias", "相同別名"])
        assert rc == 2
        err = capsys.readouterr().err
        assert "詞條甲" in err or "詞條乙" in err

    def test_verify_alias_with_term_disambiguates(self, tmp_path, capsys):
        """--term 指定詞條可消歧義：exit 0。"""
        from pipeline.glossary.cli import main
        from pipeline.glossary.repo import open_glossary_repo

        url = _url(tmp_path)
        repo = open_glossary_repo(url)
        try:
            tid1 = repo.add_term("詞條甲", "資安", "zh", status="active")
            tid2 = repo.add_term("詞條乙", "資安", "zh", status="active")
            repo.upsert_alias(tid1, "消歧別名", "llm_auto", is_verified=0)
            repo.upsert_alias(tid2, "消歧別名", "llm_auto", is_verified=0)
        finally:
            repo.close()

        rc = main(["--url", url, "--domain", "資安", "verify-alias", "消歧別名", "--term", "詞條甲"])
        assert rc == 0


# ── CLI：promote ──────────────────────────────────────────────────────────


class TestCliPromote:
    def test_promote_candidate_ok(self, tmp_path, capsys):
        """candidate → active：exit 0。"""
        from pipeline.glossary.cli import main
        from pipeline.glossary.repo import open_glossary_repo

        url = _url(tmp_path)
        repo = open_glossary_repo(url)
        try:
            repo.add_term("資安演習", "資安", "zh", status="candidate")
        finally:
            repo.close()

        rc = main(["--url", url, "--domain", "資安", "promote", "資安演習"])
        assert rc == 0

    def test_promote_active_noop(self, tmp_path, capsys):
        """已是 active：exit 0 且提示。"""
        from pipeline.glossary.cli import main
        from pipeline.glossary.repo import open_glossary_repo

        url = _url(tmp_path)
        repo = open_glossary_repo(url)
        try:
            repo.add_term("CPO", "資安", "zh", status="active")
        finally:
            repo.close()

        rc = main(["--url", url, "--domain", "資安", "promote", "CPO"])
        assert rc == 0
        err = capsys.readouterr().err
        assert "active" in err or "已是" in err

    def test_promote_deprecated_exit2(self, tmp_path, capsys):
        """deprecated 詞條 → exit 2。"""
        from pipeline.glossary.cli import main
        from pipeline.glossary.repo import open_glossary_repo

        url = _url(tmp_path)
        repo = open_glossary_repo(url)
        try:
            repo.add_term("舊詞", "資安", "zh", status="deprecated")
        finally:
            repo.close()

        rc = main(["--url", url, "--domain", "資安", "promote", "舊詞"])
        assert rc == 2

    def test_promote_not_found_exit2(self, tmp_path, capsys):
        """找不到詞條 → exit 2。"""
        from pipeline.glossary.cli import main

        url = _url(tmp_path)
        rc = main(["--url", url, "--domain", "資安", "promote", "不存在"])
        assert rc == 2

    def test_promote_json_output(self, tmp_path, capsys):
        """promote --json 應輸出 JSON 物件。"""
        from pipeline.glossary.cli import main
        from pipeline.glossary.repo import open_glossary_repo

        url = _url(tmp_path)
        repo = open_glossary_repo(url)
        try:
            repo.add_term("資安稽核", "資安", "zh", status="candidate")
        finally:
            repo.close()

        rc = main(["--url", url, "--domain", "資安", "--json", "promote", "資安稽核"])
        assert rc == 0
        data = json.loads(capsys.readouterr().out)
        assert data["action"] == "promote"
        assert data["canonical_term"] == "資安稽核"
        assert data["new_status"] == "active"


# ── CLI：list --pending ───────────────────────────────────────────────────


class TestCliListPending:
    def _setup_mixed_data(self, url: str) -> None:
        """建立測試資料：一個候選詞條 + 一個 active 詞條 + 一個未驗證別名。"""
        from pipeline.glossary.repo import open_glossary_repo

        repo = open_glossary_repo(url)
        try:
            # candidate 詞條
            tid_candidate = repo.add_term("待確認詞", "資安", "zh", status="candidate")
            repo.upsert_alias(tid_candidate, "待確認詞的別名", "llm_auto", is_verified=0)
            # active 詞條（有未驗證別名）
            tid_active = repo.add_term("已啟用詞", "資安", "zh", status="active")
            repo.upsert_alias(tid_active, "未驗證別名", "llm_auto", is_verified=0)
            repo.upsert_alias(tid_active, "已驗證別名", "manual", is_verified=1)
            # active 詞條（無別名，不應出現在 --pending）
            repo.add_term("乾淨詞", "資安", "zh", status="active")
        finally:
            repo.close()

    def test_list_pending_text(self, tmp_path, capsys):
        """list --pending 應列出 candidate 詞條與 is_verified=0 別名。"""
        from pipeline.glossary.cli import main

        url = _url(tmp_path)
        self._setup_mixed_data(url)

        rc = main(["--url", url, "--domain", "資安", "list", "--pending"])
        assert rc == 0
        out = capsys.readouterr().out
        # candidate 詞條應出現
        assert "待確認詞" in out
        # 未驗證別名應出現
        assert "未驗證別名" in out
        # 乾淨詞（active 且無未驗別名）不應出現
        assert "乾淨詞" not in out

    def test_list_pending_json(self, tmp_path, capsys):
        """list --pending --json 輸出結構正確。"""
        from pipeline.glossary.cli import main

        url = _url(tmp_path)
        self._setup_mixed_data(url)

        rc = main(["--url", url, "--domain", "資安", "--json", "list", "--pending"])
        assert rc == 0
        data = json.loads(capsys.readouterr().out)
        assert "pending_terms" in data
        assert "pending_aliases" in data
        # 至少一個候選詞條
        assert any(t["canonical_term"] == "待確認詞" for t in data["pending_terms"])
        # 至少一個未驗證別名
        assert any(a["alias_text"] == "未驗證別名" for a in data["pending_aliases"])
        # 已驗證別名不應在列表中
        assert not any(a["alias_text"] == "已驗證別名" for a in data["pending_aliases"])

    def test_list_pending_respects_domain(self, tmp_path, capsys):
        """--pending --domain 只列指定領域的待確認項目。"""
        from pipeline.glossary.cli import main
        from pipeline.glossary.repo import open_glossary_repo

        url = _url(tmp_path)
        repo = open_glossary_repo(url)
        try:
            tid_zhian = repo.add_term("資安演練", "資安", "zh", status="candidate")
            repo.upsert_alias(tid_zhian, "資安演練別名", "llm_auto", is_verified=0)
            tid_other = repo.add_term("其他詞", "other", "zh", status="candidate")
            repo.upsert_alias(tid_other, "其他別名", "llm_auto", is_verified=0)
        finally:
            repo.close()

        rc = main(["--url", url, "--domain", "資安", "--json", "list", "--pending"])
        assert rc == 0
        data = json.loads(capsys.readouterr().out)
        all_terms = [t["canonical_term"] for t in data["pending_terms"]]
        assert "資安演練" in all_terms
        assert "其他詞" not in all_terms

    def test_list_pending_includes_occurrence_count(self, tmp_path, capsys):
        """pending_aliases 應含 occurrence_count 與 source 欄位。"""
        from pipeline.glossary.cli import main
        from pipeline.glossary.repo import open_glossary_repo

        url = _url(tmp_path)
        repo = open_glossary_repo(url)
        try:
            tid = repo.add_term("CPO", "資安", "zh", status="active")
            repo.upsert_alias(tid, "資訊長", "llm_auto", is_verified=0,
                              confidence_score=0.9)
        finally:
            repo.close()

        rc = main(["--url", url, "--domain", "資安", "--json", "list", "--pending"])
        assert rc == 0
        data = json.loads(capsys.readouterr().out)
        aliases = data["pending_aliases"]
        assert len(aliases) >= 1
        a = next(x for x in aliases if x["alias_text"] == "資訊長")
        assert "occurrence_count" in a
        assert "source" in a


# ── PostgreSQL Repo 測試 ──────────────────────────────────────────────────


@skip_pg
class TestVerifyAliasPg:
    def test_verify_alias_pg(self, pg_repo):
        """PostgreSQL：verify_alias 後 is_verified 應為 1。"""
        tid = pg_repo.add_term("資安長", "資安", "zh", status="active")
        pg_repo.upsert_alias(tid, "資安長官", "llm_auto", is_verified=0)
        pg_repo.verify_alias(tid, "資安長官")
        alias = pg_repo.get_alias(tid, "資安長官")
        assert alias is not None
        assert alias.is_verified == 1

    def test_set_term_status_pg(self, pg_repo):
        """PostgreSQL：set_term_status candidate → active。"""
        tid = pg_repo.add_term("資安演習", "資安", "zh", status="candidate")
        pg_repo.set_term_status(tid, "active")
        term = pg_repo.get_term(tid)
        assert term is not None
        assert term.status == "active"

    def test_verify_alias_not_found_pg(self, pg_repo):
        """PostgreSQL：找不到別名應引發 ValueError。"""
        tid = pg_repo.add_term("GCB", "資安", "zh", status="active")
        with pytest.raises(ValueError, match="找不到別名"):
            pg_repo.verify_alias(tid, "不存在")

    def test_set_term_status_deprecated_raises_pg(self, pg_repo):
        """PostgreSQL：deprecated 狀態不允許直接 promote → exit 2。"""
        tid = pg_repo.add_term("舊詞", "資安", "zh", status="deprecated")
        with pytest.raises(ValueError, match="deprecated"):
            pg_repo.set_term_status(tid, "active")
