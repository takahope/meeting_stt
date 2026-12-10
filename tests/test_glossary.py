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

    def test_ascii_passthrough(self):
        from pipeline.glossary.phonetic import to_pinyin

        result = to_pinyin("GCB")
        assert result == "gcb"

    def test_mixed(self):
        from pipeline.glossary.phonetic import to_pinyin

        result = to_pinyin("資安GCB")
        assert "gcb" in result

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
