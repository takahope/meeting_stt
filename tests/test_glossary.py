"""
詞庫 Repository 與 CLI 測試套件。

SQLite 測試：永遠執行。
PostgreSQL 測試：需設定 MEETING_TEST_PG_URL 環境變數，否則跳過。

測試範圍：
  - GlossaryRepo（SQLite 與 PostgreSQL）
  - JobRepo（SQLite）
  - phonetic.to_pinyin
  - importer.import_csv
  - cli.main
"""

from __future__ import annotations

import csv
import io
import json
import os
import tempfile
import uuid
from pathlib import Path

import pytest

# ── PostgreSQL fixture ────────────────────────────────────────────────────

PG_URL = os.environ.get("MEETING_TEST_PG_URL")
skip_pg = pytest.mark.skipif(not PG_URL, reason="MEETING_TEST_PG_URL 未設定，跳過 PostgreSQL 測試")


# ── Fixture：SQLite 詞庫 ──────────────────────────────────────────────────


@pytest.fixture
def sqlite_glossary_repo(tmp_path: Path):
    """以暫存 SQLite 資料庫建立 GlossaryRepo。"""
    from pipeline.glossary.repo import open_glossary_repo

    db = tmp_path / "test_glossary.db"
    repo = open_glossary_repo(f"sqlite:///{db}")
    yield repo
    repo.close()


@pytest.fixture
def sqlite_job_repo(tmp_path: Path):
    """以暫存 SQLite 資料庫建立 JobRepo。"""
    from pipeline.glossary.repo import open_job_repo

    db = tmp_path / "test_jobs.db"
    repo = open_job_repo(f"sqlite:///{db}")
    yield repo
    repo.close()


# ── Fixture：PostgreSQL 詞庫 ──────────────────────────────────────────────


@pytest.fixture
def pg_glossary_repo():
    """以 MEETING_TEST_PG_URL 建立 PG GlossaryRepo，測試後清理。"""
    if not PG_URL:
        pytest.skip("MEETING_TEST_PG_URL 未設定")
    import psycopg
    from pipeline.glossary.repo import open_glossary_repo

    # 測試前先清除資料表，確保 schema 乾淨（含舊 schema 無 IDENTITY 的殘留）
    with psycopg.connect(PG_URL) as pre_conn:
        pre_conn.execute("DROP TABLE IF EXISTS glossary_aliases CASCADE")
        pre_conn.execute("DROP TABLE IF EXISTS glossary_terms CASCADE")
        pre_conn.execute("DROP TABLE IF EXISTS schema_migrations CASCADE")
        pre_conn.commit()

    repo = open_glossary_repo(PG_URL)
    yield repo

    # 測試後清理資料列
    try:
        repo._conn.execute("DELETE FROM glossary_aliases")
        repo._conn.execute("DELETE FROM glossary_terms")
        repo._conn.commit()
    except Exception:
        pass
    repo.close()


# ── 拼音測試 ─────────────────────────────────────────────────────────────


class TestToPinyin:
    def test_chinese_basic(self):
        from pipeline.glossary.phonetic import to_pinyin

        result = to_pinyin("資安")
        assert isinstance(result, str)
        assert len(result) > 0
        assert result.isascii()

    def test_acronym_letter_map(self):
        """全大寫縮寫套用字母映射（Ticket 09 新行為）。"""
        from pipeline.glossary.phonetic import to_pinyin

        # GCB: G→ji, C→xi, B→bi
        result = to_pinyin("GCB")
        assert result == "jixibi"

    def test_cpo_mapping(self):
        """CPO: C→xi, P→pi, O→ou → xipiou（冷啟動測試核心）。"""
        from pipeline.glossary.phonetic import to_pinyin

        assert to_pinyin("CPO") == "xipiou"

    def test_mixed(self):
        from pipeline.glossary.phonetic import to_pinyin

        result = to_pinyin("資安GCB")
        assert "jixibi" in result

    def test_empty(self):
        from pipeline.glossary.phonetic import to_pinyin

        assert to_pinyin("") == ""

    def test_punctuation_stripped(self):
        from pipeline.glossary.phonetic import to_pinyin

        result = to_pinyin("資安，測試。")
        assert "，" not in result
        assert "。" not in result

    def test_numbers_kept(self):
        from pipeline.glossary.phonetic import to_pinyin

        result = to_pinyin("ISO27001")
        assert "27001" in result


# ── GlossaryRepo 共用測試（Parametrize over backends） ───────────────────

def _run_glossary_repo_tests(repo) -> None:
    """對任意 GlossaryRepo 實作執行一致性測試。"""
    # 新增詞條
    tid = repo.add_term("資安署", "資安", "zh",
                        description="主管資通安全的機關",
                        created_by="test")
    assert isinstance(tid, int)
    assert tid > 0

    # 重複新增應回傳相同 id
    tid2 = repo.add_term("資安署", "資安", "zh", created_by="test")
    assert tid2 == tid

    # 取得詞條
    term = repo.get_term(tid)
    assert term is not None
    assert term.canonical_term == "資安署"
    assert term.domain_tag == "資安"
    assert term.language == "zh"
    assert term.created_by == "test"

    # 依標準詞查詢
    term2 = repo.get_term_by_canonical("資安署", "資安", "zh")
    assert term2 is not None
    assert term2.id == tid

    # 命中次數
    repo.increment_hit_count(tid)
    term3 = repo.get_term(tid)
    assert term3.hit_count == 1

    # 新增別名
    aid = repo.upsert_alias(
        tid, "治安署", "manual_seed",
        alias_pinyin="zhianshu",
        is_verified=1,
        created_by="test",
    )
    assert isinstance(aid, int)

    # 重複 upsert 應更新，不建立重複
    aid2 = repo.upsert_alias(tid, "治安署", "manual_seed", created_by="test")
    assert aid2 == aid

    # 列出別名
    aliases = repo.list_aliases(tid)
    assert len(aliases) >= 1
    alias = aliases[0]
    assert alias.alias_text == "治安署"
    assert alias.is_verified == 1

    # 別名出現次數遞增
    repo.increment_alias_occurrence(aid)
    aliases = repo.list_aliases(tid)
    assert aliases[0].occurrence_count >= 2

    # 累積 >= 3 次自動升格 is_verified
    repo.increment_alias_occurrence(aid)
    repo.increment_alias_occurrence(aid)
    aliases = repo.list_aliases(tid)
    # 已 is_verified=1 的應保持 1
    assert aliases[0].is_verified == 1

    # 新增第二個詞條（不同語言）
    tid_en = repo.add_term("ISMS", "資安", "zh",
                           description="資訊安全管理系統",
                           created_by="test")
    assert tid_en != tid

    # 列出所有詞條
    terms = repo.list_terms(domain_tag="資安")
    term_names = [t.canonical_term for t in terms]
    assert "資安署" in term_names
    assert "ISMS" in term_names

    # 篩選語言
    zh_terms = repo.list_terms(domain_tag="資安", language="zh")
    assert all(t.language == "zh" for t in zh_terms)

    # 統計
    s = repo.stats(domain_tag="資安")
    assert s.total_terms >= 2
    assert s.active_terms >= 2
    assert "資安" in s.domains
    assert s.total_aliases >= 1
    assert s.verified_aliases >= 1


class TestSqliteGlossaryRepo:
    def test_full_workflow(self, sqlite_glossary_repo):
        _run_glossary_repo_tests(sqlite_glossary_repo)

    def test_unknown_url_raises(self):
        from pipeline.glossary.repo import open_glossary_repo

        with pytest.raises(ValueError, match="不支援"):
            open_glossary_repo("mysql://localhost/db")

    def test_job_repo_sqlite_only(self):
        from pipeline.glossary.repo import open_job_repo

        with pytest.raises(ValueError):
            open_job_repo("postgresql://localhost/db")


@skip_pg
class TestPgGlossaryRepo:
    def test_full_workflow(self, pg_glossary_repo):
        _run_glossary_repo_tests(pg_glossary_repo)


# ── JobRepo 測試 ──────────────────────────────────────────────────────────


class TestSqliteJobRepo:
    def test_create_and_get(self, sqlite_job_repo):
        job_id = str(uuid.uuid4())
        sqlite_job_repo.create_job(
            job_id,
            "/tmp/meeting.m4a",
            "資安",
            raw_asr_path="/tmp/raw_asr.json",
            output_stem="meeting_1",
            transcript_path="/tmp/meeting_1_transcript.md",
        )
        job = sqlite_job_repo.get_job(job_id)
        assert job is not None
        assert job["audio_uri"] == "/tmp/meeting.m4a"
        assert job["domain_tag"] == "資安"
        assert job["raw_asr_path"] == "/tmp/raw_asr.json"
        assert job["output_stem"] == "meeting_1"
        assert job["transcript_path"] == "/tmp/meeting_1_transcript.md"
        assert job["job_status"] == "pending"

    def test_update_status(self, sqlite_job_repo):
        job_id = str(uuid.uuid4())
        sqlite_job_repo.create_job(job_id, "/tmp/m.m4a", "general")
        sqlite_job_repo.update_job_status(job_id, "llm_done")
        job = sqlite_job_repo.get_job(job_id)
        assert job["job_status"] == "llm_done"

    def test_get_nonexistent(self, sqlite_job_repo):
        result = sqlite_job_repo.get_job("nonexistent-id")
        assert result is None


# ── Importer 測試 ─────────────────────────────────────────────────────────


def _make_csv(tmp_path: Path, rows: list[dict]) -> Path:
    """建立測試用 CSV 檔。"""
    path = tmp_path / "test.csv"
    if rows:
        fieldnames = list(rows[0].keys())
        with open(path, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(rows)
    return path


class TestImporter:
    def test_basic_import(self, sqlite_glossary_repo, tmp_path):
        from pipeline.glossary.importer import import_csv

        csv_path = _make_csv(tmp_path, [
            {"canonical_term": "資安署", "description": "資安主管機關", "aliases": "治安署|慈安署"},
            {"canonical_term": "GCB", "description": "政府資安共通規範", "aliases": ""},
        ])
        result = import_csv(sqlite_glossary_repo, csv_path, domain_tag="資安")
        assert result.terms_added == 2
        assert result.aliases_added == 2
        assert result.errors == []

        terms = sqlite_glossary_repo.list_terms(domain_tag="資安")
        names = [t.canonical_term for t in terms]
        assert "資安署" in names
        assert "GCB" in names

        # 別名應為 is_verified=1
        term = sqlite_glossary_repo.get_term_by_canonical("資安署", "資安", "zh")
        aliases = sqlite_glossary_repo.list_aliases(term.id)
        alias_texts = [a.alias_text for a in aliases]
        assert "治安署" in alias_texts
        assert all(a.is_verified == 1 for a in aliases)

    def test_empty_canonical_skipped(self, sqlite_glossary_repo, tmp_path):
        from pipeline.glossary.importer import import_csv

        csv_path = _make_csv(tmp_path, [
            {"canonical_term": "", "description": "空詞", "aliases": ""},
            {"canonical_term": "資安法", "description": "資通安全管理法", "aliases": "治安法"},
        ])
        result = import_csv(sqlite_glossary_repo, csv_path, domain_tag="資安")
        assert result.terms_added == 1
        assert len(result.errors) == 1

    def test_import_seeds_file(self, sqlite_glossary_repo):
        """測試實際種子檔案可被正確匯入。"""
        from pipeline.glossary.importer import import_csv

        seeds_path = Path(__file__).parent.parent / "seeds" / "資安.csv"
        if not seeds_path.exists():
            pytest.skip("seeds/資安.csv 不存在")
        result = import_csv(sqlite_glossary_repo, seeds_path, domain_tag="資安")
        assert result.terms_added >= 30
        assert result.terms_added <= 55
        assert result.errors == []


# ── CLI 測試 ──────────────────────────────────────────────────────────────


class TestCli:
    def _url(self, tmp_path: Path) -> str:
        return f"sqlite:///{tmp_path / 'cli_test.db'}"

    def test_add_then_list(self, tmp_path, capsys):
        from pipeline.glossary.cli import main

        url = self._url(tmp_path)
        rc = main(["--url", url, "--domain", "資安", "add", "--term", "資安署",
                   "--description", "主管機關"])
        assert rc == 0

        rc = main(["--url", url, "--domain", "資安", "list"])
        assert rc == 0
        out = capsys.readouterr().out
        assert "資安署" in out

    def test_add_json_output(self, tmp_path, capsys):
        from pipeline.glossary.cli import main

        url = self._url(tmp_path)
        rc = main(["--url", url, "--domain", "資安", "--json", "add",
                   "--term", "GCB", "--description", "政府資安基準"])
        assert rc == 0
        captured = capsys.readouterr()
        data = json.loads(captured.out)
        assert data["canonical_term"] == "GCB"
        assert "term_id" in data

    def test_stats_json(self, tmp_path, capsys):
        from pipeline.glossary.cli import main

        url = self._url(tmp_path)
        main(["--url", url, "--domain", "資安", "add", "--term", "資安"])
        rc = main(["--url", url, "--json", "stats"])
        assert rc == 0
        data = json.loads(capsys.readouterr().out)
        assert "total_terms" in data
        assert data["total_terms"] >= 1

    def test_import_csv_cli(self, tmp_path, capsys):
        from pipeline.glossary.cli import main

        url = self._url(tmp_path)
        seeds_path = Path(__file__).parent.parent / "seeds" / "資安.csv"
        if not seeds_path.exists():
            pytest.skip("seeds/資安.csv 不存在")
        rc = main(["--url", url, "--domain", "資安", "--json", "import", str(seeds_path)])
        assert rc == 0
        data = json.loads(capsys.readouterr().out)
        assert data["terms_added"] >= 30

    def test_missing_url_returns_2(self, tmp_path, monkeypatch):
        from pipeline.glossary.cli import main

        monkeypatch.delenv("MEETING_GLOSSARY_URL", raising=False)
        rc = main(["list"])
        assert rc == 2

    def test_missing_term_arg_returns_2(self, tmp_path):
        from pipeline.glossary.cli import main

        url = self._url(tmp_path)
        with pytest.raises(SystemExit) as exc:
            main(["--url", url, "add"])
        assert exc.value.code == 2

    def test_list_json(self, tmp_path, capsys):
        from pipeline.glossary.cli import main

        url = self._url(tmp_path)
        main(["--url", url, "--domain", "資安", "add", "--term", "資安長"])
        rc = main(["--url", url, "--json", "list"])
        assert rc == 0
        data = json.loads(capsys.readouterr().out)
        assert "terms" in data
        assert any(t["canonical_term"] == "資安長" for t in data["terms"])


# ── PostgreSQL CLI 測試 ───────────────────────────────────────────────────


@skip_pg
class TestCliPg:
    def test_add_and_stats(self, pg_glossary_repo, capsys):
        """使用 pg_glossary_repo fixture 確保資料表已建立且乾淨。"""
        from pipeline.glossary.cli import main

        rc = main(["--url", PG_URL, "--domain", "資安", "add",
                   "--term", "PG測試詞"])
        assert rc == 0
        rc = main(["--url", PG_URL, "--json", "stats"])
        assert rc == 0
        data = json.loads(capsys.readouterr().out)
        assert data["total_terms"] >= 1


# ── Ticket 09：to_syllables 測試 ─────────────────────────────────────────


class TestToSyllables:
    """測試 to_syllables 音節串列輸出。"""

    def test_chinese_chars(self):
        """中文字每個字對應一個音節。"""
        from pipeline.glossary.phonetic import to_syllables

        result = to_syllables("資安署")
        assert isinstance(result, list)
        assert len(result) == 3
        assert all(isinstance(s, str) for s in result)

    def test_acronym_cpo(self):
        """全大寫縮寫 CPO 拆成三個字母音節。"""
        from pipeline.glossary.phonetic import to_syllables

        assert to_syllables("CPO") == ["xi", "pi", "ou"]

    def test_acronym_gcb(self):
        """全大寫縮寫 GCB：G→ji, C→xi, B→bi。"""
        from pipeline.glossary.phonetic import to_syllables

        assert to_syllables("GCB") == ["ji", "xi", "bi"]

    def test_ordinary_english_word(self):
        """4+ 字母非全大寫英文單字保留為單一 token。"""
        from pipeline.glossary.phonetic import to_syllables

        assert to_syllables("data") == ["data"]
        assert to_syllables("cloud") == ["cloud"]

    def test_mixed_chinese_acronym(self):
        """中英混合：資安 CPO → 中文音節 + 字母音節。"""
        from pipeline.glossary.phonetic import to_syllables

        result = to_syllables("資安CPO")
        assert "xi" in result
        assert "pi" in result
        assert "ou" in result

    def test_digits_as_individual_tokens(self):
        """數字每個字元獨立 token。"""
        from pipeline.glossary.phonetic import to_syllables

        result = to_syllables("ISO27001")
        assert "2" in result
        assert "7" in result
        assert "0" in result

    def test_empty(self):
        from pipeline.glossary.phonetic import to_syllables

        assert to_syllables("") == []

    def test_to_pinyin_is_join_of_syllables(self):
        """to_pinyin 為 to_syllables join，向後相容驗證。"""
        from pipeline.glossary.phonetic import to_pinyin, to_syllables

        for text in ["資安署", "CPO", "data", "GCB測試", ""]:
            assert to_pinyin(text) == "".join(to_syllables(text))

    def test_all_letters_in_map(self):
        """確認 _LETTER_PINYIN_MAP 涵蓋完整 A-Z 26 個字母。"""
        from pipeline.glossary.phonetic import _LETTER_PINYIN_MAP

        assert len(_LETTER_PINYIN_MAP) == 26
        for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
            assert letter in _LETTER_PINYIN_MAP, f"字母 {letter} 不在對照表中"


# ── Ticket 09：reindex_phonetic_pinyin 測試 ──────────────────────────────


class TestReindexPhoneticPinyin:
    """測試重新索引函式：舊行為（ASCII 直通）→ 新行為（字母映射）。"""

    def test_reindex_updates_acronym_terms(self, sqlite_glossary_repo):
        """以舊 ASCII 直通格式存入縮寫，重新索引後應為新格式。"""
        from pipeline.glossary.phonetic import reindex_phonetic_pinyin

        tid = sqlite_glossary_repo.add_term(
            "GCB", "資安", "zh",
            phonetic_pinyin="gcb",  # 舊格式（Ticket 08 直通行為）
            created_by="test",
        )
        updated = reindex_phonetic_pinyin(sqlite_glossary_repo)
        assert updated >= 1

        term = sqlite_glossary_repo.get_term(tid)
        assert term.phonetic_pinyin == "jixibi"

    def test_reindex_skips_unchanged(self, sqlite_glossary_repo):
        """若 phonetic_pinyin 已是最新格式，不計入更新數。"""
        from pipeline.glossary.phonetic import reindex_phonetic_pinyin, to_pinyin

        canonical = "資安署"
        correct_pinyin = to_pinyin(canonical)
        sqlite_glossary_repo.add_term(
            canonical, "資安", "zh",
            phonetic_pinyin=correct_pinyin,
            created_by="test",
        )
        updated = reindex_phonetic_pinyin(sqlite_glossary_repo)
        assert updated == 0


# ── Ticket 09：retrieve_glossary_candidates 測試 ─────────────────────────


def _setup_cpo_term(repo) -> int:
    """建立冷啟動測試用 CPO 詞條（無別名）。"""
    from pipeline.glossary.phonetic import to_pinyin

    return repo.add_term(
        "CPO",
        "半導體",
        "zh",
        phonetic_pinyin=to_pinyin("CPO"),  # xipiou
        description="Co-Packaged Optics，光電共封裝技術",
        created_by="test",
    )


class TestRetrievalSqlite:
    """SQLite 後端的 retrieve_glossary_candidates 測試。"""

    def test_cold_start_cpo(self, sqlite_glossary_repo):
        """冷啟動：CPO 無別名，三份含「西批歐」初稿 → CPO 音韻召回。"""
        from pipeline.glossary.retrieval import retrieve_glossary_candidates

        _setup_cpo_term(sqlite_glossary_repo)
        drafts = [
            "今天討論西批歐的採購方案",
            "西批歐技術的應用",
            "西批歐報價如何",
        ]
        candidates = retrieve_glossary_candidates(
            drafts, sqlite_glossary_repo, "半導體", "zh", top_k=25
        )
        assert any(c.canonical_term == "CPO" for c in candidates)
        cpo = next(c for c in candidates if c.canonical_term == "CPO")
        assert cpo.match_type == "phonetic"

    def test_alias_exact_match(self, sqlite_glossary_repo):
        """精確別名匹配：「治安署」→ 資安署（score=1.0）。"""
        from pipeline.glossary.phonetic import to_pinyin
        from pipeline.glossary.retrieval import retrieve_glossary_candidates

        tid = sqlite_glossary_repo.add_term(
            "資安署", "資安", "zh",
            phonetic_pinyin=to_pinyin("資安署"),
            description="主管資通安全的機關",
            created_by="test",
        )
        sqlite_glossary_repo.upsert_alias(
            tid, "治安署", "manual_seed",
            alias_pinyin=to_pinyin("治安署"),
            is_verified=1,
            created_by="test",
        )
        candidates = retrieve_glossary_candidates(
            ["治安署負責相關業務"], sqlite_glossary_repo, "資安", "zh"
        )
        assert any(c.canonical_term == "資安署" for c in candidates)
        c = next(c for c in candidates if c.canonical_term == "資安署")
        assert c.match_type == "alias_exact"
        assert c.score == 1.0
        assert c.matched_text == "治安署"

    def test_unverified_alias_counts_for_retrieval(self, sqlite_glossary_repo):
        """未驗證別名（is_verified=0）仍可觸發精確別名召回。"""
        from pipeline.glossary.phonetic import to_pinyin
        from pipeline.glossary.retrieval import retrieve_glossary_candidates

        tid = sqlite_glossary_repo.add_term(
            "資安署", "資安", "zh",
            phonetic_pinyin=to_pinyin("資安署"),
            created_by="test",
        )
        sqlite_glossary_repo.upsert_alias(
            tid, "慈安署", "llm_auto",
            is_verified=0,  # 未驗證
            created_by="test",
        )
        candidates = retrieve_glossary_candidates(
            ["慈安署說明"], sqlite_glossary_repo, "資安", "zh"
        )
        c = next((c for c in candidates if c.canonical_term == "資安署"), None)
        assert c is not None, "未驗證別名也應進入候選清單"
        assert "慈安署" in c.unverified_aliases

    def test_seed_zhian_alias_exact(self, sqlite_glossary_repo):
        """種子檔測試：text 含「治安署」→ 資安署 alias_exact。"""
        from pipeline.glossary.importer import import_csv
        from pipeline.glossary.retrieval import retrieve_glossary_candidates

        seeds_path = Path(__file__).parent.parent / "seeds" / "資安.csv"
        if not seeds_path.exists():
            pytest.skip("seeds/資安.csv 不存在")
        import_csv(sqlite_glossary_repo, seeds_path, domain_tag="資安")

        candidates = retrieve_glossary_candidates(
            ["治安署昨天發布公告"], sqlite_glossary_repo, "資安", "zh"
        )
        assert any(
            c.canonical_term == "資安署" and c.match_type == "alias_exact"
            for c in candidates
        ), "text 含治安署應 alias_exact 召回 資安署"

    def test_seed_shufa_phonetic(self, sqlite_glossary_repo):
        """種子檔測試：text 含「署發布」→ 數發部 phonetic 召回。

        「署發布」音節序列 shu+fa+bu 與「數發部」shu+fa+bu 完全相同，
        相似度應為 1.0（phonetic 匹配）。
        """
        from pipeline.glossary.importer import import_csv
        from pipeline.glossary.retrieval import retrieve_glossary_candidates

        seeds_path = Path(__file__).parent.parent / "seeds" / "資安.csv"
        if not seeds_path.exists():
            pytest.skip("seeds/資安.csv 不存在")
        import_csv(sqlite_glossary_repo, seeds_path, domain_tag="資安")

        candidates = retrieve_glossary_candidates(
            ["今天署發布了新的規範"], sqlite_glossary_repo, "資安", "zh"
        )
        assert any(
            c.canonical_term == "數發部"
            for c in candidates
        ), "text 含署發布應音韻召回 數發部"

    def test_guardrail_single_char(self, sqlite_glossary_repo):
        """護欄：單一中文字詞條不做音節模糊匹配。"""
        from pipeline.glossary.phonetic import to_pinyin
        from pipeline.glossary.retrieval import (
            retrieve_glossary_candidates,
            _should_skip_phonetic,
        )

        assert _should_skip_phonetic("矽") is True
        assert _should_skip_phonetic("矽光子") is False

        sqlite_glossary_repo.add_term(
            "矽", "半導體", "zh",
            phonetic_pinyin=to_pinyin("矽"),
            created_by="test",
        )
        candidates = retrieve_glossary_candidates(
            ["西邊的山"], sqlite_glossary_repo, "半導體", "zh"
        )
        assert not any(c.canonical_term == "矽" for c in candidates)

    def test_guardrail_short_ascii(self):
        """護欄：≤ 2 個 ASCII 字母的詞條不做音節模糊匹配。"""
        from pipeline.glossary.retrieval import _should_skip_phonetic

        assert _should_skip_phonetic("AI") is True
        assert _should_skip_phonetic("GCB") is False

    def test_language_skip(self, sqlite_glossary_repo):
        """非中文語言（language='en'）直接回傳空清單。"""
        from pipeline.glossary.retrieval import retrieve_glossary_candidates

        _setup_cpo_term(sqlite_glossary_repo)
        result = retrieve_glossary_candidates(
            ["CPO technology"], sqlite_glossary_repo, "半導體", "en"
        )
        assert result == []

    def test_hard_cap(self, sqlite_glossary_repo):
        """候選數量硬上限為 30，即使 top_k 更大或匹配數超過 30。"""
        from pipeline.glossary.phonetic import to_pinyin
        from pipeline.glossary.retrieval import retrieve_glossary_candidates

        # 建立 35 個詞條，每個都有完全匹配的別名
        for i in range(35):
            tid = sqlite_glossary_repo.add_term(
                f"測試詞{i:02d}", "測試領域", "zh",
                phonetic_pinyin=to_pinyin(f"測試詞{i:02d}"),
                created_by="test",
            )
            sqlite_glossary_repo.upsert_alias(
                tid, f"別名詞{i:02d}", "test", is_verified=1
            )

        big_text = "".join(f"別名詞{i:02d}" for i in range(35))
        capped = retrieve_glossary_candidates(
            [big_text], sqlite_glossary_repo, "測試領域", "zh", top_k=100
        )
        assert len(capped) <= 30, f"候選數不得超過 30，實際：{len(capped)}"

    def test_exact_beats_phonetic(self, sqlite_glossary_repo):
        """同一詞條精確別名命中優先於音節匹配（score=1.0）。"""
        from pipeline.glossary.phonetic import to_pinyin
        from pipeline.glossary.retrieval import retrieve_glossary_candidates

        tid = sqlite_glossary_repo.add_term(
            "資安署", "資安", "zh",
            phonetic_pinyin=to_pinyin("資安署"),
            priority_weight=2.0,
            created_by="test",
        )
        sqlite_glossary_repo.upsert_alias(tid, "治安署", "manual_seed", is_verified=1)

        # 文字同時含精確別名與音韻相近字元
        candidates = retrieve_glossary_candidates(
            ["治安署是資安署的諧音"], sqlite_glossary_repo, "資安", "zh"
        )
        c = next((c for c in candidates if c.canonical_term == "資安署"), None)
        assert c is not None
        assert c.score == 1.0
        assert c.match_type == "alias_exact"


@skip_pg
class TestRetrievalPg:
    """PostgreSQL 後端的 retrieve_glossary_candidates 測試。"""

    def test_cold_start_cpo_pg(self, pg_glossary_repo):
        """PostgreSQL：冷啟動 CPO 音韻召回。"""
        from pipeline.glossary.retrieval import retrieve_glossary_candidates

        _setup_cpo_term(pg_glossary_repo)
        drafts = ["今天討論西批歐的採購", "西批歐技術", "西批歐報價"]
        candidates = retrieve_glossary_candidates(
            drafts, pg_glossary_repo, "半導體", "zh", top_k=25
        )
        assert any(c.canonical_term == "CPO" for c in candidates)
        cpo = next(c for c in candidates if c.canonical_term == "CPO")
        assert cpo.match_type == "phonetic"

    def test_alias_exact_pg(self, pg_glossary_repo):
        """PostgreSQL：精確別名匹配。"""
        from pipeline.glossary.phonetic import to_pinyin
        from pipeline.glossary.retrieval import retrieve_glossary_candidates

        tid = pg_glossary_repo.add_term(
            "資安署", "資安", "zh",
            phonetic_pinyin=to_pinyin("資安署"),
            created_by="test",
        )
        pg_glossary_repo.upsert_alias(
            tid, "治安署", "manual_seed",
            is_verified=1, created_by="test",
        )
        candidates = retrieve_glossary_candidates(
            ["治安署負責業務"], pg_glossary_repo, "資安", "zh"
        )
        c = next((c for c in candidates if c.canonical_term == "資安署"), None)
        assert c is not None
        assert c.match_type == "alias_exact"
        assert c.score == 1.0
