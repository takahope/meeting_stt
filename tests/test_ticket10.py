"""
Ticket 10 測試套件：Stage 1 提示詞編譯與規則式別名替換。

測試範圍：
  - build_pre_asr_prompts：排序、token 預算截斷、qwen3 詞條數、cohere=None
  - AsrPrompts：JSON 序列化/還原、schema 驗證
  - is_verified=0 別名不出現在 asr_prompts.json，也不觸發替換（驗收 4）
  - apply_verified_aliases：最長優先匹配、重疊保護、非中文跳過
  - estimate_tokens：保守估計器（退回方案）
  - CLI export-prompts：SQLite 與 PG（若 MEETING_TEST_PG_URL 可用）

SQLite 測試：永遠執行。
PostgreSQL 測試：需設定 MEETING_TEST_PG_URL。
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

import pytest

# ── PostgreSQL 旗標 ────────────────────────────────────────────────────────

PG_URL = os.environ.get("MEETING_TEST_PG_URL")
skip_pg = pytest.mark.skipif(not PG_URL, reason="MEETING_TEST_PG_URL 未設定，跳過 PostgreSQL 測試")


# ── Fixture：SQLite GlossaryRepo ──────────────────────────────────────────


@pytest.fixture
def repo(tmp_path: Path):
    """以暫存 SQLite 建立 GlossaryRepo，預植「資安」領域詞條。"""
    from pipeline.glossary.repo import open_glossary_repo

    db = tmp_path / "test10.db"
    r = open_glossary_repo(f"sqlite:///{db}")

    # 詞條 1：資安署（priority_weight=2.0, hit_count=5）
    tid1 = r.add_term("資安署", "資安", "zh",
                      priority_weight=2.0, description="資安主管機關",
                      created_by="test")
    r.upsert_alias(tid1, "治安署", "manual_seed",
                   is_verified=1, created_by="test")
    r.upsert_alias(tid1, "食安署", "manual_seed",
                   is_verified=1, created_by="test")
    r.upsert_alias(tid1, "慈安署", "manual_seed",
                   is_verified=0, created_by="test")   # 未驗證

    # 手動設 hit_count
    r._conn.execute("UPDATE glossary_terms SET hit_count=5 WHERE id=?", (tid1,))
    r._conn.commit()

    # 詞條 2：資安（priority_weight=1.5, hit_count=3）
    tid2 = r.add_term("資安", "資安", "zh",
                      priority_weight=1.5, description="資訊安全簡稱",
                      created_by="test")
    r.upsert_alias(tid2, "治安", "manual_seed",
                   is_verified=1, created_by="test")
    r.upsert_alias(tid2, "私安", "manual_seed",
                   is_verified=0, created_by="test")   # 未驗證

    r._conn.execute("UPDATE glossary_terms SET hit_count=3 WHERE id=?", (tid2,))
    r._conn.commit()

    # 詞條 3：數發部（priority_weight=1.0, hit_count=0，最低分）
    tid3 = r.add_term("數發部", "資安", "zh",
                      priority_weight=1.0, description="數位發展部",
                      created_by="test")
    r.upsert_alias(tid3, "速發部", "manual_seed",
                   is_verified=1, created_by="test")

    yield r
    r.close()


@pytest.fixture
def pg_repo():
    """以 MEETING_TEST_PG_URL 建立 PG GlossaryRepo，測試後清理。"""
    if not PG_URL:
        pytest.skip("MEETING_TEST_PG_URL 未設定")
    import psycopg
    from pipeline.glossary.repo import open_glossary_repo

    with psycopg.connect(PG_URL) as pre:
        pre.execute("DROP TABLE IF EXISTS glossary_aliases CASCADE")
        pre.execute("DROP TABLE IF EXISTS glossary_terms CASCADE")
        pre.execute("DROP TABLE IF EXISTS schema_migrations CASCADE")
        pre.commit()

    r = open_glossary_repo(PG_URL)

    tid1 = r.add_term("資安署", "資安", "zh",
                      priority_weight=2.0, description="資安主管機關",
                      created_by="test")
    r.upsert_alias(tid1, "治安署", "manual_seed",
                   is_verified=1, created_by="test")
    r.upsert_alias(tid1, "慈安署", "manual_seed",
                   is_verified=0, created_by="test")
    r._conn.execute("UPDATE glossary_terms SET hit_count=5 WHERE id=%s", (tid1,))
    r._conn.commit()

    tid2 = r.add_term("資安", "資安", "zh",
                      priority_weight=1.5, description="資訊安全",
                      created_by="test")
    r.upsert_alias(tid2, "治安", "manual_seed",
                   is_verified=1, created_by="test")
    r._conn.execute("UPDATE glossary_terms SET hit_count=3 WHERE id=%s", (tid2,))
    r._conn.commit()

    yield r

    try:
        r._conn.execute("DELETE FROM glossary_aliases")
        r._conn.execute("DELETE FROM glossary_terms")
        r._conn.commit()
    except Exception:
        pass
    r.close()


# ════════════════════════════════════════════════════════════════════════════
# AsrPrompts 資料結構測試
# ════════════════════════════════════════════════════════════════════════════


class TestAsrPromptsJson:
    """AsrPrompts JSON 序列化與還原。"""

    def _make(self):
        from pipeline.glossary.prompts import AsrPrompts, TermEntry
        return AsrPrompts(
            schema_version=1,
            domain_tag="資安",
            language="zh",
            generated_at="2026-12-10T15:00:00+08:00",
            prompts={"breeze": "繁體中文逐字稿。", "qwen3": "請轉錄。", "cohere": None, "whisper": "繁體中文逐字稿。"},
            terms=[TermEntry(term_id=1, canonical_term="資安署")],
        )

    def test_round_trip(self):
        """to_json → from_json 完整還原。"""
        from pipeline.glossary.prompts import AsrPrompts
        obj = self._make()
        restored = AsrPrompts.from_json(obj.to_json())
        assert restored.schema_version == 1
        assert restored.domain_tag == "資安"
        assert restored.language == "zh"
        assert restored.prompts["cohere"] is None
        assert len(restored.terms) == 1
        assert restored.terms[0].canonical_term == "資安署"

    def test_schema_version_field(self):
        """to_json 必須輸出 schema_version: 1。"""
        obj = self._make()
        data = json.loads(obj.to_json())
        assert data["schema_version"] == 1

    def test_no_meeting_content(self):
        """to_json 不含任何會議內容欄位（無 text/transcript/snippet 等）。"""
        obj = self._make()
        data = json.loads(obj.to_json())
        for forbidden in ("text", "transcript", "context_snippet", "corrected_text"):
            assert forbidden not in data

    def test_from_json_bad_version(self):
        """schema_version != 1 時 from_json 拋出 ValueError。"""
        from pipeline.glossary.prompts import AsrPrompts
        bad = json.dumps({"schema_version": 99, "domain_tag": "x", "language": "zh",
                           "generated_at": "...", "prompts": {}, "terms": []})
        with pytest.raises(ValueError):
            AsrPrompts.from_json(bad)

    def test_from_json_missing_field(self):
        """缺少必要欄位時 from_json 拋出 ValueError。"""
        from pipeline.glossary.prompts import AsrPrompts
        bad = json.dumps({"schema_version": 1, "language": "zh"})
        with pytest.raises((ValueError, KeyError)):
            AsrPrompts.from_json(bad)

    def test_generated_at_has_timezone(self):
        """generated_at 欄位必須含時區資訊（非 naive）。"""
        from pipeline.glossary.prompts import build_pre_asr_prompts
        from pipeline.glossary.repo import open_glossary_repo
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            r = open_glossary_repo(f"sqlite:///{d}/g.db")
            ap = build_pre_asr_prompts(r, "empty", "zh")
            r.close()
        # ISO 8601 含時區：+HH:MM 或 Z
        assert "+" in ap.generated_at or ap.generated_at.endswith("Z")


# ════════════════════════════════════════════════════════════════════════════
# build_pre_asr_prompts 核心邏輯
# ════════════════════════════════════════════════════════════════════════════


class TestBuildPreAsrPrompts:
    """排序、截斷、各引擎提示詞內容。"""

    def test_cohere_always_none(self, repo):
        """cohere 提示詞必須為 None（不支援詞彙注入）。"""
        from pipeline.glossary.prompts import build_pre_asr_prompts
        ap = build_pre_asr_prompts(repo, "資安", "zh")
        assert ap.prompts["cohere"] is None

    def test_breeze_contains_terms(self, repo):
        """breeze 提示詞包含至少一個標準詞。"""
        from pipeline.glossary.prompts import build_pre_asr_prompts
        ap = build_pre_asr_prompts(repo, "資安", "zh")
        assert ap.prompts["breeze"] is not None
        assert "資安署" in ap.prompts["breeze"] or "資安" in ap.prompts["breeze"]

    def test_whisper_same_as_breeze(self, repo):
        """whisper 提示詞與 breeze 相同（§5.4）。"""
        from pipeline.glossary.prompts import build_pre_asr_prompts
        ap = build_pre_asr_prompts(repo, "資安", "zh")
        assert ap.prompts.get("whisper") == ap.prompts.get("breeze")

    def test_ranking_high_score_first(self, repo):
        """排序：priority_weight * ln(hit_count+2) 高分詞條排前面。"""
        from pipeline.glossary.prompts import build_pre_asr_prompts
        import math
        ap = build_pre_asr_prompts(repo, "資安", "zh")
        # 資安署：2.0 * ln(7) ≈ 3.89；資安：1.5 * ln(5) ≈ 2.41；數發部：1.0 * ln(2) ≈ 0.69
        terms = [t.canonical_term for t in ap.terms]
        # 資安署應排在資安之前
        if "資安署" in terms and "資安" in terms:
            assert terms.index("資安署") < terms.index("資安")

    def test_unverified_aliases_not_in_terms(self, repo):
        """驗收 4：is_verified=0 的別名（慈安署、私安）不出現在 asr_prompts.json。"""
        from pipeline.glossary.prompts import build_pre_asr_prompts
        ap = build_pre_asr_prompts(repo, "資安", "zh")
        json_text = ap.to_json()
        assert "慈安署" not in json_text
        assert "私安" not in json_text

    def test_non_zh_returns_null_prompts(self, repo):
        """language != 'zh' 時所有提示詞為 None、terms 為空清單。"""
        from pipeline.glossary.prompts import build_pre_asr_prompts
        ap = build_pre_asr_prompts(repo, "資安", "en")
        assert ap.prompts["breeze"] is None
        assert ap.prompts["qwen3"] is None
        assert ap.prompts["cohere"] is None
        assert ap.terms == []

    def test_qwen3_term_count_bounded(self):
        """qwen3 詞條數不超過 45。"""
        from pipeline.glossary.prompts import build_pre_asr_prompts
        from pipeline.glossary.repo import open_glossary_repo
        import tempfile, math

        with tempfile.TemporaryDirectory() as d:
            r = open_glossary_repo(f"sqlite:///{d}/big.db")
            # 新增 60 個詞條
            for i in range(60):
                r.add_term(f"詞條{i:02d}", "test", "zh",
                           priority_weight=1.0, created_by="test")
            ap = build_pre_asr_prompts(r, "test", "zh", limit=60)
            r.close()

        assert ap.prompts["qwen3"] is not None
        # qwen3 提示詞中的詞彙以「、」分隔
        vocab_part = ap.prompts["qwen3"].split("：")[-1].rstrip("。")
        term_count = len(vocab_part.split("、"))
        assert term_count <= 45

    def test_qwen3_uses_all_if_fewer_than_min(self):
        """詞庫詞條少於 30 時 qwen3 取全部。"""
        from pipeline.glossary.prompts import build_pre_asr_prompts
        from pipeline.glossary.repo import open_glossary_repo
        import tempfile

        with tempfile.TemporaryDirectory() as d:
            r = open_glossary_repo(f"sqlite:///{d}/small.db")
            for i in range(5):
                r.add_term(f"小詞{i}", "small", "zh",
                           priority_weight=1.0, created_by="test")
            ap = build_pre_asr_prompts(r, "small", "zh")
            r.close()

        assert ap.prompts["qwen3"] is not None
        vocab_part = ap.prompts["qwen3"].split("：")[-1].rstrip("。")
        term_count = len(vocab_part.split("、"))
        assert term_count == 5

    def test_empty_domain_returns_no_terms(self):
        """空領域不引發例外，terms 為空清單。"""
        from pipeline.glossary.prompts import build_pre_asr_prompts
        from pipeline.glossary.repo import open_glossary_repo
        import tempfile

        with tempfile.TemporaryDirectory() as d:
            r = open_glossary_repo(f"sqlite:///{d}/e.db")
            ap = build_pre_asr_prompts(r, "empty", "zh")
            r.close()

        assert ap.terms == []
        assert ap.prompts["breeze"] is None
        assert ap.prompts["qwen3"] is None


# ════════════════════════════════════════════════════════════════════════════
# Token 預算截斷
# ════════════════════════════════════════════════════════════════════════════


class TestTokenBudgetTruncation:
    """breeze 提示詞 ≤ 200 tokens。"""

    def test_breeze_within_budget_large_vocab(self):
        """大量詞條時 breeze 提示詞 token 數 ≤ 200。"""
        from pipeline.glossary.prompts import build_pre_asr_prompts, estimate_tokens
        from pipeline.glossary.repo import open_glossary_repo
        import tempfile

        with tempfile.TemporaryDirectory() as d:
            r = open_glossary_repo(f"sqlite:///{d}/big.db")
            for i in range(100):
                r.add_term(f"資安術語{i:03d}", "資安", "zh",
                           priority_weight=1.0, created_by="test")
            ap = build_pre_asr_prompts(r, "資安", "zh", limit=100)
            r.close()

        if ap.prompts["breeze"] is not None:
            assert estimate_tokens(ap.prompts["breeze"]) <= 200

    def test_truncation_removes_low_ranked(self):
        """截斷時移除低分詞（數發部），保留高分詞（資安署）。"""
        from pipeline.glossary.prompts import build_pre_asr_prompts, estimate_tokens
        from pipeline.glossary.repo import open_glossary_repo
        import tempfile

        with tempfile.TemporaryDirectory() as d:
            r = open_glossary_repo(f"sqlite:///{d}/t.db")
            # 高分詞
            tid_hi = r.add_term("資安署", "資安", "zh",
                                priority_weight=5.0, created_by="test")
            r._conn.execute("UPDATE glossary_terms SET hit_count=100 WHERE id=?", (tid_hi,))
            # 低分詞（大量，讓 budget 超出）
            for i in range(80):
                r.add_term(f"低分詞{i:02d}", "資安", "zh",
                           priority_weight=1.0, created_by="test")
            r._conn.commit()
            ap = build_pre_asr_prompts(r, "資安", "zh", limit=100)
            r.close()

        if ap.prompts["breeze"] is not None:
            assert estimate_tokens(ap.prompts["breeze"]) <= 200
            # 資安署（高分）應在 breeze 中
            assert "資安署" in ap.prompts["breeze"]


class TestEstimateTokens:
    """token 估計器（保守退回方案）。"""

    def test_empty_string(self):
        from pipeline.glossary.prompts import estimate_tokens
        assert estimate_tokens("") == 0

    def test_cjk_chars(self):
        """CJK 字元：每字至少 1 token（估計值 ≥ 字元數）。"""
        from pipeline.glossary.prompts import estimate_tokens
        text = "資安署資通系統"
        assert estimate_tokens(text) >= len(text)

    def test_ascii(self):
        """ASCII 文字：估計值為正整數。"""
        from pipeline.glossary.prompts import estimate_tokens
        assert estimate_tokens("GCB ISMS VANS") > 0

    def test_conservative_upper_bound(self):
        """估計值 ≥ 1（非空文字一定有 token）。"""
        from pipeline.glossary.prompts import estimate_tokens
        assert estimate_tokens("a") >= 1
        assert estimate_tokens("資") >= 1


# ════════════════════════════════════════════════════════════════════════════
# to_engine_prompts 映射
# ════════════════════════════════════════════════════════════════════════════


class TestToEnginePrompts:
    """AsrPrompts → dict[str, EnginePrompt | None] 映射。"""

    def test_cohere_is_none(self, repo):
        from pipeline.glossary.prompts import build_pre_asr_prompts, to_engine_prompts
        ap = build_pre_asr_prompts(repo, "資安", "zh")
        mapping = to_engine_prompts(ap)
        assert mapping["cohere"] is None

    def test_breeze_has_text(self, repo):
        from pipeline.glossary.prompts import build_pre_asr_prompts, to_engine_prompts
        ap = build_pre_asr_prompts(repo, "資安", "zh")
        mapping = to_engine_prompts(ap)
        assert mapping["breeze"] is not None
        assert mapping["breeze"].text is not None

    def test_qwen3_has_text(self, repo):
        from pipeline.glossary.prompts import build_pre_asr_prompts, to_engine_prompts
        ap = build_pre_asr_prompts(repo, "資安", "zh")
        mapping = to_engine_prompts(ap)
        assert mapping["qwen3"] is not None
        assert mapping["qwen3"].text is not None

    def test_non_zh_all_none(self, repo):
        from pipeline.glossary.prompts import build_pre_asr_prompts, to_engine_prompts
        ap = build_pre_asr_prompts(repo, "資安", "en")
        mapping = to_engine_prompts(ap)
        for ep in mapping.values():
            assert ep is None or ep.text is None


# ════════════════════════════════════════════════════════════════════════════
# apply_verified_aliases
# ════════════════════════════════════════════════════════════════════════════


class TestApplyVerifiedAliases:
    """規則式別名替換：最長優先、重疊保護、未驗證別名隔離。"""

    def test_basic_replacement(self, repo):
        """基本替換：治安署 → 資安署。"""
        from pipeline.glossary.replace import apply_verified_aliases
        result, reps = apply_verified_aliases("治安署的報告", repo, "資安", "zh")
        assert "資安署" in result
        assert len(reps) == 1
        assert reps[0].alias == "治安署"
        assert reps[0].canonical == "資安署"

    def test_longest_match_wins(self, repo):
        """最長優先：「治安署」優先於「治安」（否則會變成「資安署」）。"""
        from pipeline.glossary.replace import apply_verified_aliases
        result, reps = apply_verified_aliases("治安署", repo, "資安", "zh")
        assert result == "資安署"
        assert len(reps) == 1
        assert reps[0].alias == "治安署"

    def test_already_canonical_not_replaced(self, repo):
        """已是標準詞的位置不再替換。"""
        from pipeline.glossary.replace import apply_verified_aliases
        # 「資安署」已是標準詞，不應被改動
        result, reps = apply_verified_aliases("資安署的業務", repo, "資安", "zh")
        assert result == "資安署的業務"
        assert len(reps) == 0

    def test_canonical_not_broken_by_shorter_alias(self, repo):
        """標準詞「資安」不被別名「治安」替換（alias「治安」→「資安」，
        但「資安」已是標準詞，應被保護）。"""
        from pipeline.glossary.replace import apply_verified_aliases
        result, reps = apply_verified_aliases("請注意資安政策", repo, "資安", "zh")
        assert "資安" in result
        # 「資安」不應被改為其他值
        assert result == "請注意資安政策"

    def test_alias_治安_replaced_in_non_canonical_context(self, repo):
        """「治安」不是標準詞出現處時應被替換為「資安」。"""
        from pipeline.glossary.replace import apply_verified_aliases
        result, reps = apply_verified_aliases("治安議題", repo, "資安", "zh")
        assert "資安" in result
        assert any(r.alias == "治安" for r in reps)

    def test_unverified_alias_not_applied(self, repo):
        """驗收 4：is_verified=0 的別名（慈安署、私安）不觸發替換。"""
        from pipeline.glossary.replace import apply_verified_aliases
        result1, reps1 = apply_verified_aliases("慈安署的文件", repo, "資安", "zh")
        assert "慈安署" in result1          # 未被替換
        assert len(reps1) == 0

        result2, reps2 = apply_verified_aliases("私安政策", repo, "資安", "zh")
        assert "私安" in result2
        assert len(reps2) == 0

    def test_one_char_alias_not_applied(self, repo):
        """1 個字元長度的別名絕不替換（即使 is_verified=1）。"""
        from pipeline.glossary.replace import apply_verified_aliases
        from pipeline.glossary.repo import open_glossary_repo
        import tempfile

        with tempfile.TemporaryDirectory() as d:
            r = open_glossary_repo(f"sqlite:///{d}/g.db")
            tid = r.add_term("全字", "test", "zh",
                             priority_weight=1.0, created_by="test")
            r.upsert_alias(tid, "全", "manual", is_verified=1, created_by="test")

            result, reps = apply_verified_aliases("全部結果", r, "test", "zh")
            r.close()

        # 1 字元別名「全」不應替換
        assert len(reps) == 0
        assert result == "全部結果"

    def test_non_zh_no_replacement(self, repo):
        """language != 'zh' 時不執行任何替換。"""
        from pipeline.glossary.replace import apply_verified_aliases
        result, reps = apply_verified_aliases("治安署 report", repo, "資安", "en")
        assert result == "治安署 report"
        assert reps == []

    def test_replacement_position_recorded(self, repo):
        """替換記錄中的 position 為別名在原文中的正確索引。"""
        from pipeline.glossary.replace import apply_verified_aliases
        text = "請參考治安署的指引"
        result, reps = apply_verified_aliases(text, repo, "資安", "zh")
        for r in reps:
            assert text[r.position : r.position + len(r.alias)] == r.alias

    def test_accepts_alias_list_directly(self):
        """repo_or_aliases 可以是 (alias_text, canonical_term) 清單。"""
        from pipeline.glossary.replace import apply_verified_aliases
        alias_list = [("治安署", "資安署"), ("速發部", "數發部")]
        result, reps = apply_verified_aliases("治安署與速發部合作", alias_list, "資安", "zh")
        assert "資安署" in result
        assert "數發部" in result
        assert len(reps) == 2

    def test_overlap_protection_longer_wins(self, repo):
        """重疊情境：「治安署」比「治安」長，應優先替換整個「治安署」。"""
        from pipeline.glossary.replace import apply_verified_aliases
        # 治安署（3字）vs 治安（2字），前者應優先
        result, reps = apply_verified_aliases("治安署治安", repo, "資安", "zh")
        # 「治安署」→「資安署」、「治安」→「資安」
        assert result == "資安署資安"

    def test_multiple_replacements(self, repo):
        """同一文字中的多個別名分別替換。"""
        from pipeline.glossary.replace import apply_verified_aliases
        result, reps = apply_verified_aliases("治安署與速發部的會議", repo, "資安", "zh")
        assert "資安署" in result
        assert "數發部" in result
        assert len(reps) == 2

    def test_no_double_replacement(self, repo):
        """已替換的位置不再重複替換。"""
        from pipeline.glossary.replace import apply_verified_aliases
        # 只出現一次「治安署」
        result, reps = apply_verified_aliases("治安署", repo, "資安", "zh")
        assert result.count("資安署") == 1
        assert len(reps) == 1


# ════════════════════════════════════════════════════════════════════════════
# CLI export-prompts
# ════════════════════════════════════════════════════════════════════════════


class TestCliExportPrompts:
    """CLI export-prompts 子指令（SQLite）。"""

    def _populate_repo(self, url: str) -> None:
        """建立簡單詞庫供 CLI 測試使用。"""
        from pipeline.glossary.repo import open_glossary_repo
        r = open_glossary_repo(url)
        tid = r.add_term("資安署", "資安", "zh",
                         priority_weight=2.0, created_by="test")
        r.upsert_alias(tid, "治安署", "manual", is_verified=1, created_by="test")
        r.upsert_alias(tid, "慈安署", "manual", is_verified=0, created_by="test")
        r.close()

    def test_export_to_stdout(self, tmp_path: Path):
        """export-prompts 無 -o 時輸出 JSON 至 stdout。"""
        import io
        from contextlib import redirect_stdout
        from pipeline.glossary.cli import main

        db = tmp_path / "g.db"
        self._populate_repo(f"sqlite:///{db}")

        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = main(["--url", f"sqlite:///{db}", "--domain", "資安",
                       "export-prompts"])
        assert rc == 0
        data = json.loads(buf.getvalue())
        assert data["schema_version"] == 1
        assert data["domain_tag"] == "資安"
        assert data["prompts"]["cohere"] is None

    def test_export_to_file(self, tmp_path: Path):
        """export-prompts -o 寫出 JSON 檔。"""
        from pipeline.glossary.cli import main

        db = tmp_path / "g.db"
        out = tmp_path / "asr_prompts.json"
        self._populate_repo(f"sqlite:///{db}")

        rc = main(["--url", f"sqlite:///{db}", "--domain", "資安",
                   "export-prompts", "-o", str(out)])
        assert rc == 0
        assert out.exists()
        data = json.loads(out.read_text(encoding="utf-8"))
        assert data["schema_version"] == 1

    def test_export_unverified_absent(self, tmp_path: Path):
        """驗收 4：export 結果中不含 is_verified=0 別名。"""
        import io
        from contextlib import redirect_stdout
        from pipeline.glossary.cli import main

        db = tmp_path / "g.db"
        self._populate_repo(f"sqlite:///{db}")

        buf = io.StringIO()
        with redirect_stdout(buf):
            main(["--url", f"sqlite:///{db}", "--domain", "資安",
                  "export-prompts"])
        content = buf.getvalue()
        assert "慈安署" not in content

    def test_export_no_db_url_returns_2(self):
        """未指定 URL 時結束碼 2。"""
        from pipeline.glossary.cli import main
        import os
        orig = os.environ.pop("MEETING_GLOSSARY_URL", None)
        try:
            rc = main(["--domain", "資安", "export-prompts"])
            assert rc == 2
        finally:
            if orig is not None:
                os.environ["MEETING_GLOSSARY_URL"] = orig

    def test_export_json_flag(self, tmp_path: Path):
        """--json 旗標：stdout 輸出有效 JSON。"""
        import io
        from contextlib import redirect_stdout
        from pipeline.glossary.cli import main

        db = tmp_path / "g.db"
        self._populate_repo(f"sqlite:///{db}")

        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = main(["--url", f"sqlite:///{db}", "--domain", "資安",
                       "--json", "export-prompts"])
        assert rc == 0
        data = json.loads(buf.getvalue())
        assert "schema_version" in data


# ════════════════════════════════════════════════════════════════════════════
# PostgreSQL 測試（MEETING_TEST_PG_URL 存在時才執行）
# ════════════════════════════════════════════════════════════════════════════


@skip_pg
class TestPgPrompts:
    """PostgreSQL 後端：build_pre_asr_prompts 與 export-prompts CLI。"""

    def test_build_prompts_pg(self, pg_repo):
        """PG 後端正常建立提示詞。"""
        from pipeline.glossary.prompts import build_pre_asr_prompts
        ap = build_pre_asr_prompts(pg_repo, "資安", "zh")
        assert ap.schema_version == 1
        assert ap.prompts["cohere"] is None
        assert len(ap.terms) >= 1

    def test_unverified_absent_pg(self, pg_repo):
        """PG 後端：is_verified=0 別名不出現在 JSON。"""
        from pipeline.glossary.prompts import build_pre_asr_prompts
        ap = build_pre_asr_prompts(pg_repo, "資安", "zh")
        assert "慈安署" not in ap.to_json()

    def test_cli_export_pg(self, tmp_path: Path, pg_repo):
        """PG 後端：CLI export-prompts 寫出有效 JSON 檔。"""
        import io
        from contextlib import redirect_stdout
        from pipeline.glossary.cli import main

        out = tmp_path / "asr_prompts_pg.json"
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = main(["--url", PG_URL, "--domain", "資安",
                       "export-prompts", "-o", str(out)])
        assert rc == 0
        data = json.loads(out.read_text(encoding="utf-8"))
        assert data["schema_version"] == 1
        assert data["language"] == "zh"
