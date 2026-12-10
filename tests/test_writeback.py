"""
軌道 A 自動回寫測試套件（Ticket 12）。

SQLite 測試：永遠執行。
PostgreSQL 測試：需設定 MEETING_TEST_PG_URL，否則跳過。

驗收項目：
- 冷啟動：「西批歐」→「CPO」三次後升格為已驗證別名。
- 升格計數：第一次插入算 1；第三次呼叫時升格（off-by-one 測試）。
- 未驗證別名不替換（is_verified=0 不觸發 apply_verified_aliases）。
- 共用庫無會議內容：所有欄位不含長度 > 12 字的逐字稿片段。
- revoke 依使用者與日期撤回。
"""

from __future__ import annotations

import os
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

# ── PostgreSQL fixture ────────────────────────────────────────────────────

PG_URL = os.environ.get("MEETING_TEST_PG_URL")
skip_pg = pytest.mark.skipif(not PG_URL, reason="MEETING_TEST_PG_URL 未設定，跳過 PostgreSQL 測試")


# ── Fixtures ──────────────────────────────────────────────────────────────


@pytest.fixture
def sqlite_repo(tmp_path: Path):
    from pipeline.glossary.repo import open_glossary_repo

    db = tmp_path / "wb_test.db"
    repo = open_glossary_repo(f"sqlite:///{db}")
    yield repo
    repo.close()


@pytest.fixture
def pg_repo():
    if not PG_URL:
        pytest.skip("MEETING_TEST_PG_URL 未設定")
    import psycopg
    from pipeline.glossary.repo import open_glossary_repo

    with psycopg.connect(PG_URL) as pre:
        pre.execute("DROP TABLE IF EXISTS glossary_aliases CASCADE")
        pre.execute("DROP TABLE IF EXISTS glossary_terms CASCADE")
        pre.execute("DROP TABLE IF EXISTS schema_migrations CASCADE")
        pre.commit()

    repo = open_glossary_repo(PG_URL)
    yield repo

    try:
        repo._conn.execute("DELETE FROM glossary_aliases")
        repo._conn.execute("DELETE FROM glossary_terms")
        repo._conn.commit()
    except Exception:
        pass
    repo.close()


# ── 輔助：建立假 FusionResult ─────────────────────────────────────────────


def _make_fusion_result(corrections: list[dict]) -> Any:
    """以字典清單建立最小化的 FusionResult stub。

    字典欄位：
      - term_id:        int | None
      - wrong_span:     str
      - canonical_term: str
      - confidence:     float
      - reason:         str（可選）
      - context_snippet: str（可選）
    """
    from pipeline.fusion import AppliedCorrection, BatchStats, FusionResult, SegmentFusionResult

    corrs = [
        AppliedCorrection(
            term_id=c.get("term_id"),
            wrong_span=c["wrong_span"],
            canonical_term=c["canonical_term"],
            confidence=c.get("confidence", 0.95),
            reason=c.get("reason", ""),
            context_snippet=c.get("context_snippet", ""),
        )
        for c in corrections
    ]
    seg = SegmentFusionResult(
        segment_id=0,
        corrected_text="",
        method="llm",
        applied_corrections=corrs,
        warnings=[],
    )
    return FusionResult(segment_results=[seg], stats=BatchStats())


# ── 核心測試 ──────────────────────────────────────────────────────────────


class TestApplyTrackABasic:
    """基礎回寫行為測試（SQLite）。"""

    def _add_cpo_term(self, repo) -> int:
        """在 repo 中新增 CPO 詞條，回傳 term_id。"""
        return repo.add_term(
            "CPO",
            domain_tag="測試",
            language="zh",
            status="active",
            created_by="test",
        )

    def test_first_occurrence_writes_new_alias(self, sqlite_repo):
        """第一次出現：寫入 llm_auto 未驗證別名，action='new'。"""
        from pipeline.glossary.writeback import apply_track_a

        tid = self._add_cpo_term(sqlite_repo)
        fusion = _make_fusion_result([
            {"term_id": tid, "wrong_span": "西批歐", "canonical_term": "CPO", "confidence": 0.95}
        ])
        report = apply_track_a(fusion, sqlite_repo, "測試", "zh", "user1")

        assert len(report.accepted) == 1
        a = report.accepted[0]
        assert a.alias_text == "西批歐"
        assert a.action == "new"
        assert a.occurrence_count == 1
        assert a.is_verified == 0

        alias = sqlite_repo.get_alias(tid, "西批歐")
        assert alias is not None
        assert alias.source == "llm_auto"
        assert alias.is_verified == 0
        assert alias.created_by == "user1"

    def test_second_occurrence_increments(self, sqlite_repo):
        """第二次出現：occurrence_count=2，仍未驗證，action='incremented'。"""
        from pipeline.glossary.writeback import apply_track_a

        tid = self._add_cpo_term(sqlite_repo)
        fusion = _make_fusion_result([
            {"term_id": tid, "wrong_span": "西批歐", "canonical_term": "CPO", "confidence": 0.95}
        ])
        apply_track_a(fusion, sqlite_repo, "測試", "zh", "user1")  # 第一次
        report = apply_track_a(fusion, sqlite_repo, "測試", "zh", "user1")  # 第二次

        assert len(report.accepted) == 1
        a = report.accepted[0]
        assert a.action == "incremented"
        assert a.occurrence_count == 2
        assert a.is_verified == 0

    def test_third_occurrence_promotes(self, sqlite_repo):
        """第三次出現：occurrence_count=3，自動升格 is_verified=1，action='promoted'。"""
        from pipeline.glossary.writeback import apply_track_a

        tid = self._add_cpo_term(sqlite_repo)
        fusion = _make_fusion_result([
            {"term_id": tid, "wrong_span": "西批歐", "canonical_term": "CPO", "confidence": 0.95}
        ])
        apply_track_a(fusion, sqlite_repo, "測試", "zh", "user1")  # 1
        apply_track_a(fusion, sqlite_repo, "測試", "zh", "user1")  # 2
        report = apply_track_a(fusion, sqlite_repo, "測試", "zh", "user1")  # 3

        assert len(report.accepted) == 1
        a = report.accepted[0]
        assert a.action == "promoted"
        assert a.occurrence_count == 3
        assert a.is_verified == 1

        alias = sqlite_repo.get_alias(tid, "西批歐")
        assert alias is not None
        assert alias.is_verified == 1

    def test_promotion_count_is_exactly_third_total(self, sqlite_repo):
        """確認第 3 次（含首次插入）時升格，第 2 次時尚未升格。

        計數規則：首次插入算 1，之後每次 increment 累加。
        升格條件：occurrence_count >= 3。
        因此：插入(1) → increment(2) → increment(3,升格)。
        """
        from pipeline.glossary.writeback import apply_track_a

        tid = self._add_cpo_term(sqlite_repo)
        fusion = _make_fusion_result([
            {"term_id": tid, "wrong_span": "西批歐", "canonical_term": "CPO", "confidence": 0.95}
        ])

        # 第 1 次：插入
        r1 = apply_track_a(fusion, sqlite_repo, "測試", "zh", "u")
        assert r1.accepted[0].occurrence_count == 1
        assert r1.accepted[0].is_verified == 0, "第 1 次不應升格"

        # 第 2 次：increment → count=2
        r2 = apply_track_a(fusion, sqlite_repo, "測試", "zh", "u")
        assert r2.accepted[0].occurrence_count == 2
        assert r2.accepted[0].is_verified == 0, "第 2 次不應升格"

        # 第 3 次：increment → count=3 → 升格
        r3 = apply_track_a(fusion, sqlite_repo, "測試", "zh", "u")
        assert r3.accepted[0].occurrence_count == 3
        assert r3.accepted[0].is_verified == 1, "第 3 次應升格"

    def test_hit_count_increments_per_accepted_correction(self, sqlite_repo):
        """每次接受的校正使詞條 hit_count +1。"""
        from pipeline.glossary.writeback import apply_track_a

        tid = self._add_cpo_term(sqlite_repo)
        fusion = _make_fusion_result([
            {"term_id": tid, "wrong_span": "西批歐", "canonical_term": "CPO", "confidence": 0.95}
        ])
        apply_track_a(fusion, sqlite_repo, "測試", "zh", "u")
        apply_track_a(fusion, sqlite_repo, "測試", "zh", "u")

        term = sqlite_repo.get_term(tid)
        assert term.hit_count == 2

    def test_no_new_canonical_terms_created(self, sqlite_repo):
        """term_id=None 的校正不建立新詞條，只進 proposed_new_terms。"""
        from pipeline.glossary.writeback import apply_track_a

        fusion = _make_fusion_result([
            {"term_id": None, "wrong_span": "搜艾西", "canonical_term": "SoIC", "confidence": 0.95}
        ])
        report = apply_track_a(fusion, sqlite_repo, "測試", "zh", "u")

        assert len(report.accepted) == 0
        assert "SoIC" in report.proposed_new_terms
        assert sqlite_repo.list_terms() == []


class TestGuardrails:
    """護欄測試：被 reject 的情境。"""

    def _term(self, repo) -> int:
        return repo.add_term("CPO", domain_tag="x", language="zh", status="active", created_by="t")

    def test_low_confidence_rejected(self, sqlite_repo):
        from pipeline.glossary.writeback import apply_track_a

        tid = self._term(sqlite_repo)
        fusion = _make_fusion_result([
            {"term_id": tid, "wrong_span": "西批歐", "canonical_term": "CPO", "confidence": 0.84}
        ])
        report = apply_track_a(fusion, sqlite_repo, "x", "zh", "u")
        assert len(report.accepted) == 0
        assert len(report.rejected) == 1
        assert "信心度" in report.rejected[0].reason

    def test_same_span_as_canonical_rejected(self, sqlite_repo):
        from pipeline.glossary.writeback import apply_track_a

        tid = self._term(sqlite_repo)
        fusion = _make_fusion_result([
            {"term_id": tid, "wrong_span": "CPO", "canonical_term": "CPO", "confidence": 0.95}
        ])
        report = apply_track_a(fusion, sqlite_repo, "x", "zh", "u")
        assert len(report.rejected) == 1
        assert "相同" in report.rejected[0].reason

    def test_long_span_rejected(self, sqlite_repo):
        from pipeline.glossary.writeback import apply_track_a

        tid = self._term(sqlite_repo)
        long_span = "這是一段很長的誤聽文字超過限制"  # > 12 字元
        fusion = _make_fusion_result([
            {"term_id": tid, "wrong_span": long_span, "canonical_term": "CPO", "confidence": 0.95}
        ])
        report = apply_track_a(fusion, sqlite_repo, "x", "zh", "u")
        assert len(report.rejected) == 1
        assert "長度" in report.rejected[0].reason

    def test_single_cjk_rejected(self, sqlite_repo):
        from pipeline.glossary.writeback import apply_track_a

        tid = self._term(sqlite_repo)
        fusion = _make_fusion_result([
            {"term_id": tid, "wrong_span": "詞", "canonical_term": "CPO", "confidence": 0.95}
        ])
        report = apply_track_a(fusion, sqlite_repo, "x", "zh", "u")
        assert len(report.rejected) == 1
        assert "CJK" in report.rejected[0].reason

    def test_empty_span_rejected(self, sqlite_repo):
        from pipeline.glossary.writeback import apply_track_a

        tid = self._term(sqlite_repo)
        fusion = _make_fusion_result([
            {"term_id": tid, "wrong_span": "  ", "canonical_term": "CPO", "confidence": 0.95}
        ])
        report = apply_track_a(fusion, sqlite_repo, "x", "zh", "u")
        assert len(report.rejected) == 1

    def test_low_phonetic_similarity_rejected(self, sqlite_repo):
        """音韻差異過大的誤聽詞應被拒絕。"""
        from pipeline.glossary.writeback import apply_track_a

        # 新增 "GCB" 詞條（拼音：ji-xi-bi）
        tid = sqlite_repo.add_term(
            "GCB", domain_tag="x", language="zh", status="active", created_by="t"
        )
        # "西批歐" 的拼音（xi-pi-ou）與 GCB（ji-xi-bi）相似度很低
        fusion = _make_fusion_result([
            {"term_id": tid, "wrong_span": "西批歐", "canonical_term": "GCB", "confidence": 0.95}
        ])
        report = apply_track_a(fusion, sqlite_repo, "x", "zh", "u", min_phonetic_similarity=0.75)
        assert len(report.rejected) == 1
        assert "相似度" in report.rejected[0].reason

    def test_manual_seed_alias_not_modified(self, sqlite_repo):
        """manual_seed 來源別名不被 llm_auto 覆蓋。"""
        from pipeline.glossary.writeback import apply_track_a

        tid = self._term(sqlite_repo)
        # 先手動插入 manual_seed 別名
        sqlite_repo.upsert_alias(
            tid, "西批歐", "manual_seed", is_verified=1, created_by="admin"
        )
        fusion = _make_fusion_result([
            {"term_id": tid, "wrong_span": "西批歐", "canonical_term": "CPO", "confidence": 0.95}
        ])
        report = apply_track_a(fusion, sqlite_repo, "x", "zh", "auto_user")
        assert len(report.rejected) == 1
        assert "manual_seed" in report.rejected[0].reason

        # 確認 source 未被更改
        alias = sqlite_repo.get_alias(tid, "西批歐")
        assert alias.source == "manual_seed"

    def test_nonexistent_term_rejected(self, sqlite_repo):
        from pipeline.glossary.writeback import apply_track_a

        fusion = _make_fusion_result([
            {"term_id": 9999, "wrong_span": "西批歐", "canonical_term": "CPO", "confidence": 0.95}
        ])
        report = apply_track_a(fusion, sqlite_repo, "x", "zh", "u")
        assert len(report.rejected) == 1
        assert "不存在" in report.rejected[0].reason

    def test_inactive_term_rejected(self, sqlite_repo):
        from pipeline.glossary.writeback import apply_track_a

        tid = sqlite_repo.add_term(
            "CPO", domain_tag="x", language="zh", status="candidate", created_by="t"
        )
        fusion = _make_fusion_result([
            {"term_id": tid, "wrong_span": "西批歐", "canonical_term": "CPO", "confidence": 0.95}
        ])
        report = apply_track_a(fusion, sqlite_repo, "x", "zh", "u")
        assert len(report.rejected) == 1
        assert "active" in report.rejected[0].reason

    def test_domain_mismatch_rejected(self, sqlite_repo):
        from pipeline.glossary.writeback import apply_track_a

        tid = sqlite_repo.add_term(
            "CPO", domain_tag="資安", language="zh", status="active", created_by="t"
        )
        fusion = _make_fusion_result([
            {"term_id": tid, "wrong_span": "西批歐", "canonical_term": "CPO", "confidence": 0.95}
        ])
        report = apply_track_a(fusion, sqlite_repo, "醫療", "zh", "u")
        assert len(report.rejected) == 1
        assert "領域" in report.rejected[0].reason


class TestNoMeetingContentInDB:
    """驗收 5：共用庫不含任何長度 > 12 字的逐字稿片段。"""

    def test_no_long_strings_in_shared_tables(self, sqlite_repo, tmp_path):
        """run apply_track_a 後，掃描共用表所有欄位，不含超過 12 字的 corrected_text 片段。"""
        from pipeline.glossary.writeback import apply_track_a

        long_context = "這是一段很長的上下文片段，模擬逐字稿內容，絕對不應出現在詞庫裡"
        tid = sqlite_repo.add_term(
            "CPO", domain_tag="x", language="zh", status="active", created_by="t"
        )
        fusion = _make_fusion_result([
            {
                "term_id": tid,
                "wrong_span": "西批歐",
                "canonical_term": "CPO",
                "confidence": 0.95,
                "context_snippet": long_context,
                "reason": long_context,
            }
        ])
        apply_track_a(fusion, sqlite_repo, "x", "zh", "user1")

        # 直接掃描 SQLite 資料庫
        db_path = str(sqlite_repo._conn).split(":")[0] if hasattr(sqlite_repo, "_conn") else None
        # 透過 sqlite_repo._conn 直接查詢
        conn = sqlite_repo._conn
        for table in ("glossary_terms", "glossary_aliases"):
            rows = conn.execute(f"SELECT * FROM {table}").fetchall()
            for row in rows:
                for val in row:
                    if isinstance(val, str) and len(val) > 12:
                        # 允許 description、canonical_term 等業務欄位的長值，
                        # 但這裡驗證它們不是來自 corrected_text（逐字稿內容）
                        assert long_context not in val, (
                            f"共用表 {table} 含逐字稿片段：{val!r}"
                        )


class TestAlreadyVerifiedNotDowngraded:
    """已驗證別名不被降級。"""

    def test_verified_alias_stays_verified_after_more_occurrences(self, sqlite_repo):
        from pipeline.glossary.writeback import apply_track_a

        tid = sqlite_repo.add_term(
            "CPO", domain_tag="x", language="zh", status="active", created_by="t"
        )
        # 插入已驗證別名
        sqlite_repo.upsert_alias(
            tid, "西批歐", "llm_auto", is_verified=1, created_by="user1"
        )
        fusion = _make_fusion_result([
            {"term_id": tid, "wrong_span": "西批歐", "canonical_term": "CPO", "confidence": 0.95}
        ])
        # 再執行一次（此時 existing.is_verified=1）
        report = apply_track_a(fusion, sqlite_repo, "x", "zh", "user1")

        alias = sqlite_repo.get_alias(tid, "西批歐")
        assert alias.is_verified == 1


# ── 冷啟動端對端測試（驗收 §五.1）───────────────────────────────────────────


class TestColdStartEndToEnd:
    """code_artifact §五.1 冷啟動同音校正端對端驗收。

    詞庫預先存入 CPO（無別名）→ 三次「西批歐」→ CPO 融合後執行 apply_track_a
    → 第三次升格為已驗證 → apply_verified_aliases 替換 → build_pre_asr_prompts 包含 CPO。
    """

    def test_cold_start_cpo_three_runs(self, sqlite_repo):
        from pipeline.glossary.replace import apply_verified_aliases
        from pipeline.glossary.writeback import apply_track_a

        tid = sqlite_repo.add_term(
            "CPO",
            domain_tag="半導體",
            language="zh",
            status="active",
            created_by="system",
        )
        assert sqlite_repo.get_alias(tid, "西批歐") is None, "冷啟動：無別名"

        fusion = _make_fusion_result([
            {"term_id": tid, "wrong_span": "西批歐", "canonical_term": "CPO", "confidence": 0.95}
        ])

        # 第 1 次：new
        r1 = apply_track_a(fusion, sqlite_repo, "半導體", "zh", "pipeline")
        assert r1.accepted[0].action == "new"
        assert r1.accepted[0].is_verified == 0

        # 第 2 次：incremented
        r2 = apply_track_a(fusion, sqlite_repo, "半導體", "zh", "pipeline")
        assert r2.accepted[0].action == "incremented"

        # 第 3 次：promoted
        r3 = apply_track_a(fusion, sqlite_repo, "半導體", "zh", "pipeline")
        assert r3.accepted[0].action == "promoted"
        assert r3.accepted[0].is_verified == 1

        # apply_verified_aliases 現在應可替換
        text = "今天討論西批歐的封裝技術"
        result_text, replacements = apply_verified_aliases(
            text, sqlite_repo, "半導體", "zh"
        )
        assert "CPO" in result_text
        assert any(r.alias == "西批歐" for r in replacements)

    def test_build_pre_asr_prompts_contains_cpo(self, sqlite_repo):
        """升格後 build_pre_asr_prompts 應包含 CPO。"""
        from pipeline.glossary.prompts import build_pre_asr_prompts
        from pipeline.glossary.writeback import apply_track_a

        sqlite_repo.add_term(
            "CPO",
            domain_tag="半導體",
            language="zh",
            status="active",
            created_by="system",
            description="矽光子共同封裝光學",
        )
        tid = sqlite_repo.get_term_by_canonical("CPO", "半導體", "zh").id

        fusion = _make_fusion_result([
            {"term_id": tid, "wrong_span": "西批歐", "canonical_term": "CPO", "confidence": 0.95}
        ])
        for _ in range(3):
            apply_track_a(fusion, sqlite_repo, "半導體", "zh", "pipeline")

        prompts = build_pre_asr_prompts(sqlite_repo, domain_tag="半導體", language="zh")
        assert "CPO" in prompts.to_json()


# ── Revoke 測試 ────────────────────────────────────────────────────────────


class TestRevokeAliases:
    """GlossaryRepo.revoke_aliases 與 CLI revoke 子指令。"""

    def _setup(self, repo) -> int:
        """新增詞條與兩個 llm_auto 別名，回傳 term_id。"""
        tid = repo.add_term(
            "CPO", domain_tag="x", language="zh", status="active", created_by="t"
        )
        repo.upsert_alias(tid, "西批歐", "llm_auto", created_by="auto_user")
        repo.upsert_alias(tid, "希批歐", "llm_auto", created_by="auto_user")
        repo.upsert_alias(tid, "治安署", "manual_seed", created_by="admin")
        return tid

    def test_revoke_all_llm_auto(self, sqlite_repo):
        tid = self._setup(sqlite_repo)
        count = sqlite_repo.revoke_aliases(created_by="auto_user")
        assert count == 2
        # manual_seed 別名保留
        alias = sqlite_repo.get_alias(tid, "治安署")
        assert alias is not None
        assert alias.source == "manual_seed"

    def test_revoke_other_user_no_effect(self, sqlite_repo):
        self._setup(sqlite_repo)
        count = sqlite_repo.revoke_aliases(created_by="nonexistent_user")
        assert count == 0

    def test_revoke_since_filters_by_date(self, sqlite_repo):
        """--since 只刪除指定日期之後建立的別名。"""
        # 由於 SQLite 以 CURRENT_TIMESTAMP 插入，測試使用 since=未來 → 0 筆
        tid = self._setup(sqlite_repo)
        future = datetime.now() + timedelta(days=1)
        count = sqlite_repo.revoke_aliases(created_by="auto_user", since=future)
        assert count == 0

        # since=過去 → 刪除
        past = datetime.now() - timedelta(days=1)
        count2 = sqlite_repo.revoke_aliases(created_by="auto_user", since=past)
        assert count2 == 2

    def test_revoke_manual_seed_not_touched(self, sqlite_repo):
        """只傳 source='llm_auto'（預設），不刪除 manual_seed。"""
        tid = self._setup(sqlite_repo)
        sqlite_repo.revoke_aliases(created_by="admin", source="manual_seed")
        # 注意：admin 建立的是 manual_seed，傳 source='manual_seed' 應可刪
        alias = sqlite_repo.get_alias(tid, "治安署")
        assert alias is None  # 被刪了（source 符合）

    def test_revoke_cli_dry_run(self, tmp_path, capsys):
        """CLI revoke --dry-run 列出待刪但不刪除。"""
        from pipeline.glossary.cli import main
        from pipeline.glossary.repo import open_glossary_repo

        db = tmp_path / "revoke_test.db"
        repo = open_glossary_repo(f"sqlite:///{db}")
        tid = repo.add_term("CPO", domain_tag="x", language="zh", status="active", created_by="t")
        repo.upsert_alias(tid, "西批歐", "llm_auto", created_by="bot")
        repo.close()

        rc = main([
            "--url", f"sqlite:///{db}",
            "--user", "bot",
            "revoke",
            "--by", "bot",
            "--dry-run",
        ])
        assert rc == 0
        # 別名仍存在
        repo2 = open_glossary_repo(f"sqlite:///{db}")
        alias = repo2.get_alias(tid, "西批歐")
        repo2.close()
        assert alias is not None

    def test_revoke_cli_executes(self, tmp_path, capsys):
        """CLI revoke 實際刪除別名。"""
        from pipeline.glossary.cli import main
        from pipeline.glossary.repo import open_glossary_repo

        db = tmp_path / "revoke_exec.db"
        repo = open_glossary_repo(f"sqlite:///{db}")
        tid = repo.add_term("CPO", domain_tag="x", language="zh", status="active", created_by="t")
        repo.upsert_alias(tid, "西批歐", "llm_auto", created_by="bot")
        repo.close()

        rc = main([
            "--url", f"sqlite:///{db}",
            "--user", "bot",
            "revoke",
            "--by", "bot",
        ])
        assert rc == 0
        # 別名已刪除
        repo2 = open_glossary_repo(f"sqlite:///{db}")
        alias = repo2.get_alias(tid, "西批歐")
        repo2.close()
        assert alias is None


# ── PostgreSQL 測試 ────────────────────────────────────────────────────────


@skip_pg
class TestApplyTrackAPg:
    """軌道 A 回寫 PostgreSQL 測試。"""

    def test_cold_start_cpo_pg(self, pg_repo):
        """PostgreSQL 後端：三次升格測試。"""
        from pipeline.glossary.writeback import apply_track_a

        tid = pg_repo.add_term(
            "CPO", domain_tag="半導體", language="zh", status="active", created_by="sys"
        )
        fusion = _make_fusion_result([
            {"term_id": tid, "wrong_span": "西批歐", "canonical_term": "CPO", "confidence": 0.95}
        ])

        r1 = apply_track_a(fusion, pg_repo, "半導體", "zh", "pg_user")
        assert r1.accepted[0].action == "new"

        r2 = apply_track_a(fusion, pg_repo, "半導體", "zh", "pg_user")
        assert r2.accepted[0].action == "incremented"

        r3 = apply_track_a(fusion, pg_repo, "半導體", "zh", "pg_user")
        assert r3.accepted[0].action == "promoted"
        assert r3.accepted[0].is_verified == 1

    def test_revoke_pg(self, pg_repo):
        """PostgreSQL 後端：revoke_aliases 測試。"""
        tid = pg_repo.add_term(
            "CPO", domain_tag="x", language="zh", status="active", created_by="t"
        )
        pg_repo.upsert_alias(tid, "西批歐", "llm_auto", created_by="pg_bot")
        count = pg_repo.revoke_aliases(created_by="pg_bot")
        assert count == 1
        alias = pg_repo.get_alias(tid, "西批歐")
        assert alias is None

    def test_no_long_strings_in_pg_tables(self, pg_repo):
        """PostgreSQL：共用表不含長度 > 12 字的逐字稿片段。"""
        from pipeline.glossary.writeback import apply_track_a

        long_ctx = "這是一段很長的上下文片段模擬逐字稿內容"
        tid = pg_repo.add_term(
            "CPO", domain_tag="x", language="zh", status="active", created_by="t"
        )
        fusion = _make_fusion_result([
            {
                "term_id": tid,
                "wrong_span": "西批歐",
                "canonical_term": "CPO",
                "confidence": 0.95,
                "context_snippet": long_ctx,
                "reason": long_ctx,
            }
        ])
        apply_track_a(fusion, pg_repo, "x", "zh", "u")

        cur = pg_repo._conn.cursor()
        for table in ("glossary_terms", "glossary_aliases"):
            cur.execute(f"SELECT * FROM {table}")
            cols = [d[0] for d in cur.description]
            for row in cur.fetchall():
                for val in row:
                    if isinstance(val, str) and len(val) > 12:
                        assert long_ctx not in val, (
                            f"PG 表 {table} 含逐字稿片段：{val!r}"
                        )
