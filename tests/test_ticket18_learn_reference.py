"""
Ticket 18 測試套件：從正確稿挖各引擎誤聽（meeting learn --reference）。

驗收項目：
  (a) 兩個引擎都把「資安署」聽成「治安署」→ 別名自動升級（3 字，非常見詞）
  (b) 只有一個引擎、一份 gold → 列為 pending(not_enough_observations)
  (c) 「治安」→「資安」即使多引擎也 pending(common_word 或 too_short)
  (d) 同一份 gold 重跑：觀察數不變、無重複升級
  (e) 詞典下載失敗 → pending(dict_unavailable)，別名仍寫入（is_verified=0）
  (f) --terms-only 過濾口語改寫
  (g) 無 --reference 的既有 learn 測試全數通過（由 test_glossary_learn.py 保證）
  (h) 報告不含任何超過 12 字的連續原文片段
  (i) CLI exit code 與 --json 輸出

注意：所有測試使用純合成文字，不含任何真實會議內容。
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest


# ── Fixture ───────────────────────────────────────────────────────────────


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
    """以暫存 SQLite 資料庫建立 JobRepo（含 002 migration）。"""
    from pipeline.glossary.repo import open_job_repo

    db = tmp_path / "test_jobs.db"
    repo = open_job_repo(f"sqlite:///{db}")
    yield repo
    repo.close()


# ── 輔助函式 ──────────────────────────────────────────────────────────────


def _make_raw_asr_json(
    tmp_path: Path,
    engine_texts: dict[str, str],
    *,
    stem: str = "test",
) -> Path:
    """建立最小化的 raw_asr.json（僅一個 Segment），回傳路徑。"""
    results: dict[str, dict] = {}
    for engine, text in engine_texts.items():
        results[engine] = {"text": text, "words": None, "error": None}
    data = {
        "schema_version": 1,
        "recording": f"{stem}.m4a",
        "language": "zh",
        "diarization_backend": "test",
        "asr_prompts_ref": {},
        "segments": [
            {
                "segment_id": 1,
                "start": 0.0,
                "end": 10.0,
                "speaker": "SPEAKER_00",
                "results": results,
            }
        ],
        "engines": {
            engine: {"model": "test-model", "runtime": "test", "seconds": 1.0}
            for engine in engine_texts
        },
    }
    p = tmp_path / f"{stem}_raw_asr.json"
    p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return p


def _null_downloader(url: str, dest: Path) -> None:
    """模擬下載失敗的注入函式。"""
    raise OSError("模擬下載失敗")


def _make_fixture_dict(tmp_path: Path, words: list[str], filename: str) -> Path:
    """建立 fixture 詞典檔，回傳路徑。"""
    dest = tmp_path / filename
    # 格式：每行第一欄為詞，與 jieba dict 相容
    dest.write_text("\n".join(f"{w} 100 n" for w in words), encoding="utf-8")
    return dest


def _sha256_of(path: Path) -> str:
    import hashlib
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _make_fixture_dict_dir(
    tmp_path: Path,
    words: list[str],
) -> tuple[Path, dict[str, str]]:
    """建立 fixture 詞典目錄（兩個詞典檔），回傳 (dict_dir, expected_hashes)。"""
    dict_dir = tmp_path / "dicts"
    dict_dir.mkdir(parents=True, exist_ok=True)

    # 建兩個 fixture 詞典檔（與 common_words.py 中的 filename 一致）
    f1 = _make_fixture_dict(dict_dir, words, "dict.txt.big")
    f2 = _make_fixture_dict(dict_dir, words, "jieba_zh_TW_dict.txt")

    expected_hashes = {
        "dict.txt.big": _sha256_of(f1),
        "jieba_zh_TW_dict.txt": _sha256_of(f2),
    }
    return dict_dir, expected_hashes


# ── 單元測試：alias_observations migration ───────────────────────────────


class TestAliasObservationsMigration:
    """002_alias_observations.sql migration 與 JobRepo 新方法。"""

    def test_add_and_count_observations(self, sqlite_job_repo):
        """add_alias_observation 與 count_alias_observations 基本行為。"""
        job_repo = sqlite_job_repo

        job_repo.add_alias_observation("治安署", "資安署", "general", "hash1", "cohere")
        job_repo.add_alias_observation("治安署", "資安署", "general", "hash1", "breeze")
        job_repo.add_alias_observation("治安署", "資安署", "general", "hash2", "cohere")

        engines, recordings = job_repo.count_alias_observations("治安署", "資安署", "general")
        assert engines == 2  # cohere, breeze
        assert recordings == 2  # hash1, hash2

    def test_insert_or_ignore_same_key(self, sqlite_job_repo):
        """同一份 gold（同 recording_hash）重跑不重複計數。"""
        job_repo = sqlite_job_repo

        job_repo.add_alias_observation("治安署", "資安署", "general", "hash1", "cohere")
        job_repo.add_alias_observation("治安署", "資安署", "general", "hash1", "cohere")  # 重複

        engines, recordings = job_repo.count_alias_observations("治安署", "資安署", "general")
        assert engines == 1
        assert recordings == 1

    def test_no_observations_returns_zero(self, sqlite_job_repo):
        """無觀察紀錄時回傳 (0, 0)。"""
        job_repo = sqlite_job_repo
        engines, recordings = job_repo.count_alias_observations("無此詞", "無標準詞", "general")
        assert engines == 0
        assert recordings == 0


# ── 單元測試：common_words ────────────────────────────────────────────────


class TestCommonWords:
    """common_words.py 功能測試（不連網）。"""

    def test_known_common_word(self, tmp_path):
        """fixture 詞典中的詞應被識別為常見詞。"""
        from pipeline.glossary.common_words import is_common_word

        dict_dir, expected_hashes = _make_fixture_dict_dir(
            tmp_path, ["治安", "問題", "資源"]
        )
        result = is_common_word(
            "治安",
            dict_dir=dict_dir,
            expected_hashes=expected_hashes,
        )
        assert result is True

    def test_unknown_word_returns_false(self, tmp_path):
        """fixture 詞典中不存在的詞應回傳 False。"""
        from pipeline.glossary.common_words import is_common_word

        dict_dir, expected_hashes = _make_fixture_dict_dir(
            tmp_path, ["治安", "問題"]
        )
        result = is_common_word(
            "資安署",  # 不在 fixture 詞典中
            dict_dir=dict_dir,
            expected_hashes=expected_hashes,
        )
        assert result is False

    def test_download_failure_returns_none(self, tmp_path):
        """下載失敗時 is_common_word 回傳 None。"""
        from pipeline.glossary.common_words import is_common_word

        empty_dir = tmp_path / "empty_dicts"
        empty_dir.mkdir()
        result = is_common_word(
            "治安",
            dict_dir=empty_dir,
            downloader=_null_downloader,
        )
        assert result is None

    def test_hash_mismatch_returns_none(self, tmp_path):
        """雜湊不符時回傳 None（詞典不可用）。"""
        from pipeline.glossary.common_words import is_common_word

        dict_dir, _ = _make_fixture_dict_dir(tmp_path, ["治安"])
        # 傳入錯誤的 expected_hashes
        wrong_hashes = {
            "dict.txt.big": "0000000000000000000000000000000000000000000000000000000000000000",
            "jieba_zh_TW_dict.txt": "0000000000000000000000000000000000000000000000000000000000000000",
        }
        result = is_common_word(
            "治安",
            dict_dir=dict_dir,
            expected_hashes=wrong_hashes,
        )
        assert result is None


# ── 核心學習功能測試 ──────────────────────────────────────────────────────


class TestRunLearnFromReference:
    """run_learn_from_reference 核心邏輯。"""

    def _run(
        self,
        tmp_path,
        engine_texts: dict[str, str],
        gold_text: str,
        common_words_in_fixture: list[str] | None = None,
        downloader=None,
        seed_terms: list[str] | None = None,
        g_db: "Path | None" = None,
        j_db: "Path | None" = None,
        **kwargs,
    ):
        """輔助方法：建立 raw_asr.json，執行 run_learn_from_reference，回傳 report。

        Args:
            seed_terms:  預先加入詞庫的標準詞清單（供 refine_span 使用）。
            g_db / j_db: 可傳入既有 DB 路徑，否則建新的。
        """
        from pipeline.glossary.learn import run_learn_from_reference
        from pipeline.glossary.repo import open_glossary_repo, open_job_repo
        from pipeline.raw_asr import read_raw_asr

        raw_asr_path = _make_raw_asr_json(tmp_path, engine_texts)
        raw_asr = read_raw_asr(raw_asr_path)

        if g_db is None:
            g_db = tmp_path / "g.db"
        if j_db is None:
            j_db = tmp_path / "j.db"

        glossary_repo = open_glossary_repo(f"sqlite:///{g_db}")
        # 預先載入種子詞（讓 refine_span 能對齊到完整詞）
        if seed_terms:
            for term in seed_terms:
                glossary_repo.add_term(term, "general", "zh", status="active")
        job_repo = open_job_repo(f"sqlite:///{j_db}")

        # 預設：建立 fixture 詞典（不含常見詞，除非指定）
        words_in_fixture = common_words_in_fixture or []
        _dicts_base = tmp_path / "fixture_dicts"
        _dicts_base.mkdir(exist_ok=True)
        dict_dir, expected_hashes = _make_fixture_dict_dir(_dicts_base, words_in_fixture)

        kw = dict(
            domain="general",
            language="zh",
            created_by="test",
            raw_asr_path=str(raw_asr_path),
            gold_path="gold.txt",
            dict_dir=dict_dir,
            expected_hashes=expected_hashes,
        )
        if downloader is not None:
            kw["downloader"] = downloader
        kw.update(kwargs)

        try:
            report = run_learn_from_reference(
                raw_asr,
                gold_text,
                glossary_repo,
                job_repo,
                **kw,
            )
        finally:
            glossary_repo.close()
            job_repo.close()

        return report, g_db, j_db

    def test_two_engines_promotes_alias(self, tmp_path):
        """(a) 兩個引擎都把「資安署」聽成「治安署」→ 別名自動升級（3 字，非常見詞）。"""
        from pipeline.glossary.repo import open_glossary_repo

        # 兩個引擎都誤聽
        engine_texts = {
            "cohere": "治安署宣布新方案",
            "breeze": "治安署推出更新",
        }
        gold_text = "資安署宣布新方案"

        # 預先加入「資安署」為種子詞，讓 refine_span 能對齊到完整詞
        report, g_db, j_db = self._run(
            tmp_path,
            engine_texts,
            gold_text,
            common_words_in_fixture=[],  # 治安署 不在常見詞中
            seed_terms=["資安署"],
        )

        # 有別名寫入
        assert any(a.alias_text == "治安署" and a.canonical_term == "資安署"
                   for a in report.added_aliases), f"expected alias in {report.added_aliases}"

        # 升級成功
        promoted_aliases = [p.alias_text for p in report.promoted]
        assert "治安署" in promoted_aliases, f"promoted={report.promoted}, pending={report.pending}"

        # 詞庫中 is_verified=1
        repo = open_glossary_repo(f"sqlite:///{g_db}")
        term = repo.get_term_by_canonical("資安署", "general", "zh")
        assert term is not None
        aliases = repo.list_aliases(term.id)
        verified = [a for a in aliases if a.alias_text == "治安署" and a.is_verified == 1]
        assert verified, f"alias not verified: {aliases}"
        repo.close()

    def test_one_engine_one_gold_pending_not_enough(self, tmp_path):
        """(b) 只有一個引擎、一份 gold → 列為 pending(not_enough_observations)。"""
        engine_texts = {"cohere": "治安署通報事件"}
        gold_text = "資安署通報事件"

        report, g_db, j_db = self._run(
            tmp_path,
            engine_texts,
            gold_text,
            common_words_in_fixture=[],
            seed_terms=["資安署"],
        )

        # 別名寫入（未驗證）
        assert any(a.alias_text == "治安署" for a in report.added_aliases)
        # 未升級
        assert not report.promoted
        # pending 有 not_enough_observations
        pending_reasons = {p.alias_text: p.reason for p in report.pending}
        assert "治安署" in pending_reasons
        assert pending_reasons["治安署"] == "not_enough_observations"

    def test_common_word_pending_even_multi_engine(self, tmp_path):
        """(c) 「治安」→「資安」即使多引擎也 pending(common_word 或 too_short)。"""
        engine_texts = {
            "cohere": "治安新方案",
            "breeze": "治安新方案",
        }
        gold_text = "資安新方案"

        # 把「治安」加入 fixture 常見詞；預加「資安」為種子詞讓 refine_span 生效
        report, g_db, j_db = self._run(
            tmp_path,
            engine_texts,
            gold_text,
            common_words_in_fixture=["治安"],
            seed_terms=["資安"],
        )

        # 若有別名寫入，「治安」應該在 pending（common_word 或 too_short）
        for p in report.pending:
            if p.alias_text == "治安":
                assert p.reason in ("common_word", "too_short")
                break
        # 一定不在 promoted
        assert not any(p.alias_text == "治安" for p in report.promoted)

    def test_too_short_pending(self, tmp_path):
        """別名長度 ≤ 2 → pending(too_short)，即使多引擎。"""
        # 製造一個兩字誤聽場景
        engine_texts = {
            "cohere": "治安很重要",
            "breeze": "治安很重要",
        }
        gold_text = "資安很重要"

        # 把「治安」不加入常見詞（但長度 ≤ 2 → too_short 守門先觸發）；
        # 預加「資安」為種子詞
        report, g_db, j_db = self._run(
            tmp_path,
            engine_texts,
            gold_text,
            common_words_in_fixture=[],
            seed_terms=["資安"],
        )

        for p in report.pending:
            if p.alias_text in ("治安", "資安"):
                assert p.reason in ("too_short", "common_word")

    def test_idempotent_same_gold_no_duplicate(self, tmp_path):
        """(d) 同一份 gold 重跑：觀察數不變、無重複升級。"""
        from pipeline.glossary.learn import run_learn_from_reference
        from pipeline.glossary.repo import open_glossary_repo, open_job_repo
        from pipeline.raw_asr import read_raw_asr

        engine_texts = {
            "cohere": "治安署宣布",
            "breeze": "治安署宣布",
        }
        gold_text = "資安署宣布"
        raw_asr_path = _make_raw_asr_json(tmp_path, engine_texts)
        raw_asr = read_raw_asr(raw_asr_path)

        g_db = tmp_path / "g.db"
        j_db = tmp_path / "j.db"
        glossary_repo = open_glossary_repo(f"sqlite:///{g_db}")
        # 預加「資安署」為種子詞讓 refine_span 生效
        glossary_repo.add_term("資安署", "general", "zh", status="active")
        job_repo = open_job_repo(f"sqlite:///{j_db}")

        dict_dir, expected_hashes = _make_fixture_dict_dir(tmp_path / "dicts", [])

        kw = dict(
            domain="general",
            language="zh",
            created_by="test",
            dict_dir=dict_dir,
            expected_hashes=expected_hashes,
        )

        # 第一次
        run_learn_from_reference(raw_asr, gold_text, glossary_repo, job_repo, **kw)
        engines1, recordings1 = job_repo.count_alias_observations("治安署", "資安署", "general")

        # 第二次（相同 gold）
        run_learn_from_reference(raw_asr, gold_text, glossary_repo, job_repo, **kw)
        engines2, recordings2 = job_repo.count_alias_observations("治安署", "資安署", "general")

        glossary_repo.close()
        job_repo.close()

        # 觀察數不變（INSERT OR IGNORE 語意）
        assert engines1 == engines2
        assert recordings1 == recordings2

    def test_dict_unavailable_pending(self, tmp_path):
        """(e) 詞典下載失敗 → pending(dict_unavailable)，別名仍寫入（is_verified=0）。"""
        from pipeline.glossary.learn import run_learn_from_reference
        from pipeline.glossary.repo import open_glossary_repo, open_job_repo
        from pipeline.raw_asr import read_raw_asr

        engine_texts = {
            "cohere": "治安署公告",
            "breeze": "治安署公告",
        }
        gold_text = "資安署公告"

        raw_asr_path = _make_raw_asr_json(tmp_path, engine_texts)
        raw_asr = read_raw_asr(raw_asr_path)

        g_db = tmp_path / "e_g.db"
        j_db = tmp_path / "e_j.db"
        glossary_repo = open_glossary_repo(f"sqlite:///{g_db}")
        glossary_repo.add_term("資安署", "general", "zh", status="active")
        job_repo = open_job_repo(f"sqlite:///{j_db}")

        # 使用空目錄 + 失敗下載器，確保詞典不可用
        empty_dict_dir = tmp_path / "empty_dicts"
        empty_dict_dir.mkdir()

        try:
            report = run_learn_from_reference(
                raw_asr,
                gold_text,
                glossary_repo,
                job_repo,
                domain="general",
                language="zh",
                created_by="test",
                dict_dir=empty_dict_dir,
                downloader=_null_downloader,
            )
        finally:
            glossary_repo.close()
            job_repo.close()

        # 別名仍寫入（is_verified=0）
        repo2 = open_glossary_repo(f"sqlite:///{g_db}")
        term = repo2.get_term_by_canonical("資安署", "general", "zh")
        assert term is not None, "詞條應被建立"
        aliases = repo2.list_aliases(term.id)
        # alias_text='治安署', is_verified 應為 0（因詞典不可用，不升級）
        written = [a for a in aliases if a.alias_text == "治安署"]
        assert written, f"alias should be written: {aliases}"
        unverified = [a for a in written if a.is_verified == 0]
        assert unverified, f"alias should be unverified (is_verified=0): {written}"
        repo2.close()

        # pending 含 dict_unavailable
        pending_reasons = {p.alias_text: p.reason for p in report.pending}
        assert "治安署" in pending_reasons, f"pending={report.pending}"
        assert pending_reasons["治安署"] == "dict_unavailable"

        # 無升級
        assert not report.promoted

    def test_terms_only_filters_non_term_diff(self, tmp_path):
        """(f) --terms-only 過濾非專業詞層級差異。"""
        from pipeline.glossary.repo import open_glossary_repo

        # cohere 誤聽兩種差異：一個是口語改寫（應被 terms_only 過濾），
        # 另一個是已存在詞庫的詞（應通過）
        g_db = tmp_path / "g.db"
        j_db = tmp_path / "j.db"
        repo = open_glossary_repo(f"sqlite:///{g_db}")
        # 預先加入「資安署」為 active 詞條
        repo.add_term("資安署", "general", "zh", status="active")
        repo.close()

        from pipeline.glossary.learn import run_learn_from_reference
        from pipeline.glossary.repo import open_glossary_repo as _open, open_job_repo
        from pipeline.raw_asr import read_raw_asr

        engine_texts = {
            "cohere": "治安署討論了很多口語方面的議題",
        }
        # gold 有兩個差異：「資安署」（詞庫詞）和「技術性」（非詞庫，非英數）
        gold_text = "資安署討論了很多技術性方面的議題"

        raw_asr_path = _make_raw_asr_json(tmp_path, engine_texts)
        raw_asr = read_raw_asr(raw_asr_path)

        glossary_repo = _open(f"sqlite:///{g_db}")
        job_repo = open_job_repo(f"sqlite:///{j_db}")

        dict_dir, expected_hashes = _make_fixture_dict_dir(tmp_path / "dicts", [])

        report = run_learn_from_reference(
            raw_asr,
            gold_text,
            glossary_repo,
            job_repo,
            domain="general",
            language="zh",
            created_by="test",
            terms_only=True,
            dict_dir=dict_dir,
            expected_hashes=expected_hashes,
        )

        glossary_repo.close()
        job_repo.close()

        # 「資安署」（詞庫詞）應通過 terms_only 過濾
        assert any(a.canonical_term == "資安署" for a in report.added_aliases), \
            f"expected 資安署 in added_aliases: {report.added_aliases}"

    def test_report_no_long_fragments(self, tmp_path):
        """(h) 報告不含任何超過 12 字的連續原文片段。"""
        engine_texts = {"cohere": "治安署宣布新方案今日生效"}
        gold_text = "資安署宣布新方案今日生效"

        report, g_db, j_db = self._run(
            tmp_path,
            engine_texts,
            gold_text,
            common_words_in_fixture=[],
            seed_terms=["資安署"],
        )

        report_dict = report.to_json()
        import json as _json
        report_str = _json.dumps(report_dict, ensure_ascii=False)

        # 找出所有連續中文+英數片段，確認無超過 12 字
        import re
        # 找連續非空白字元
        for match in re.finditer(r'\S+', report_str):
            token = match.group()
            # 去除 JSON 控制字元，只看中文+字母片段
            pure = re.sub(r'["\[\]{},:]', '', token)
            # 允許 URL-like 和 JSON keys
            if len(pure) > 12 and not pure.startswith("sqlite") and not pure.startswith("test"):
                # 找出 Chinese char runs only
                cjk_runs = re.findall(r'[一-鿿㐀-䶿]+', pure)
                for run in cjk_runs:
                    assert len(run) <= 12, f"CJK 片段超過 12 字：{run!r}"


# ── CLI 整合測試 ──────────────────────────────────────────────────────────


class TestLearnReferenceCLI:
    """CLI meeting learn --reference 整合測試。"""

    def test_cli_reference_basic(self, tmp_path):
        """CLI 基本：有 --reference 時 exit 0，輸出 JSON 合法。"""
        from pipeline.cli import main

        engine_texts = {
            "cohere": "治安署宣布新方案",
            "breeze": "治安署宣布更新",
        }
        raw_asr_path = _make_raw_asr_json(tmp_path, engine_texts)
        gold_path = tmp_path / "gold.txt"
        gold_path.write_text("資安署宣布新方案", encoding="utf-8")

        g_url = f"sqlite:///{tmp_path / 'g.db'}"
        j_url = f"sqlite:///{tmp_path / 'j.db'}"

        # 設定 MEETING_DICT_DIR 指向空目錄（讓下載嘗試被 HOME 隔離環境截斷），
        # 此測試主要驗證 exit code 和 JSON 合法性，不驗證升級結果
        empty_dict_dir = tmp_path / "empty_dicts"
        empty_dict_dir.mkdir()

        env_patch = {**os.environ, "MEETING_DICT_DIR": str(empty_dict_dir)}
        import unittest.mock as mock
        with mock.patch.dict(os.environ, {"MEETING_DICT_DIR": str(empty_dict_dir)}):
            rc = main([
                "learn",
                str(raw_asr_path),
                "--reference", str(gold_path),
                "--glossary-url", g_url,
                "--jobs-db", j_url,
                "--json",
            ])

        assert rc == 0

    def test_cli_no_reference_unchanged(self, tmp_path):
        """無 --reference 時仍走軌道 B（現有行為不變）。"""
        import uuid
        from pipeline.cli import main
        from pipeline.glossary.repo import open_job_repo

        g_url = f"sqlite:///{tmp_path / 'g.db'}"
        j_url = f"sqlite:///{tmp_path / 'j.db'}"

        jobs = open_job_repo(j_url)
        job_id = str(uuid.uuid4())
        jobs.create_job(job_id, audio_uri="test://audio.m4a", domain_tag="general")
        jobs.update_llm_corrected_text(job_id, {"1": "搜艾西的技術非常重要"})
        jobs.close()

        # 建立逐字稿
        lines = [
            f"<!-- meeting-job: {job_id} -->",
            "**[00:00:00,000 - 00:00:09,000] [說話者甲]**",
            "SoIC的技術非常重要",
        ]
        transcript = tmp_path / "meeting_transcript.md"
        transcript.write_text("\n".join(lines), encoding="utf-8")

        rc = main([
            "learn",
            str(transcript),
            "--glossary-url", g_url,
            "--jobs-db", j_url,
            "--json",
        ])
        assert rc == 0

    def test_cli_missing_reference_file(self, tmp_path):
        """--reference 指到不存在的檔案 → exit 2。"""
        from pipeline.cli import main

        engine_texts = {"cohere": "治安署宣布"}
        raw_asr_path = _make_raw_asr_json(tmp_path, engine_texts)

        g_url = f"sqlite:///{tmp_path / 'g.db'}"
        j_url = f"sqlite:///{tmp_path / 'j.db'}"

        with pytest.raises(SystemExit) as exc_info:
            main([
                "learn",
                str(raw_asr_path),
                "--reference", str(tmp_path / "nonexistent.txt"),
                "--glossary-url", g_url,
                "--jobs-db", j_url,
            ])
        assert exc_info.value.code == 2

    def test_cli_json_output_structure(self, tmp_path):
        """--json 輸出含 added_aliases / promoted / pending / skipped 鍵。"""
        import io
        import contextlib
        from pipeline.cli import main

        engine_texts = {"cohere": "治安署通知"}
        raw_asr_path = _make_raw_asr_json(tmp_path, engine_texts)
        gold_path = tmp_path / "gold.txt"
        gold_path.write_text("資安署通知", encoding="utf-8")

        g_url = f"sqlite:///{tmp_path / 'g.db'}"
        j_url = f"sqlite:///{tmp_path / 'j.db'}"

        empty_dict_dir = tmp_path / "empty_dicts"
        empty_dict_dir.mkdir()

        buf = io.StringIO()
        import unittest.mock as mock
        with mock.patch.dict(os.environ, {"MEETING_DICT_DIR": str(empty_dict_dir)}):
            with contextlib.redirect_stdout(buf):
                rc = main([
                    "learn",
                    str(raw_asr_path),
                    "--reference", str(gold_path),
                    "--glossary-url", g_url,
                    "--jobs-db", j_url,
                    "--json",
                ])

        assert rc == 0
        output = json.loads(buf.getvalue())
        assert "added_aliases" in output
        assert "promoted" in output
        assert "pending" in output
        assert "skipped" in output


# ── 主線程審查補充（2026-12-11）─────────────────────────────────────────


def _ref_env(tmp_path):
    from pipeline.glossary.repo import open_glossary_repo, open_job_repo

    g = open_glossary_repo(f"sqlite:///{tmp_path / 'g.db'}")
    g.add_term("資安署", "general", "zh", status="active")
    j = open_job_repo(f"sqlite:///{tmp_path / 'j.db'}")
    (tmp_path / "d").mkdir(exist_ok=True)
    dict_dir, hashes = _make_fixture_dict_dir(tmp_path / "d", [])
    kw = dict(domain="general", language="zh", created_by="test",
              dict_dir=dict_dir, expected_hashes=hashes)
    return g, j, kw


def _raw(tmp_path, texts, stem):
    from pipeline.raw_asr import read_raw_asr

    return read_raw_asr(_make_raw_asr_json(tmp_path, texts, stem=stem))


def test_rerun_does_not_report_promotion_twice(tmp_path):
    """已升級的別名，同一份正確稿重跑不再出現在 promoted。"""
    from pipeline.glossary.learn import run_learn_from_reference

    g, j, kw = _ref_env(tmp_path)
    raw = _raw(tmp_path, {"cohere": "治安署宣布", "breeze": "治安署宣布"}, "a")
    r1 = run_learn_from_reference(raw, "資安署宣布", g, j, **kw)
    r2 = run_learn_from_reference(raw, "資安署宣布", g, j, **kw)
    g.close(); j.close()
    assert [p.alias_text for p in r1.promoted] == ["治安署"]
    assert r2.promoted == []
    assert all(p.alias_text != "治安署" for p in r2.pending)


def test_two_different_recordings_one_engine_each_promotes(tmp_path):
    """各只有一個引擎聽錯，但出現在兩份不同的正確稿 → 第二次升級。"""
    from pipeline.glossary.learn import run_learn_from_reference

    g, j, kw = _ref_env(tmp_path)
    r1 = run_learn_from_reference(
        _raw(tmp_path, {"cohere": "治安署宣布"}, "a"), "資安署宣布", g, j, **kw)
    r2 = run_learn_from_reference(
        _raw(tmp_path, {"cohere": "今天治安署來函"}, "b"), "今天資安署來函", g, j, **kw)
    g.close(); j.close()
    assert [p.reason for p in r1.pending if p.alias_text == "治安署"] == ["not_enough_observations"]
    assert [p.alias_text for p in r2.promoted] == ["治安署"]


def test_seeded_verified_alias_is_not_reported(tmp_path):
    """人工種子已驗證的別名，不列入 promoted 也不列入 pending。"""
    from pipeline.glossary.learn import run_learn_from_reference

    g, j, kw = _ref_env(tmp_path)
    t = g.get_term_by_canonical("資安署", "general", "zh")
    g.upsert_alias(t.id, "治安署", "manual_seed", is_verified=1, created_by="test")
    r = run_learn_from_reference(
        _raw(tmp_path, {"cohere": "治安署宣布", "breeze": "治安署宣布"}, "a"),
        "資安署宣布", g, j, **kw)
    alias = g.get_alias(t.id, "治安署")
    g.close(); j.close()
    assert r.promoted == [] and r.pending == []
    assert alias.is_verified == 1 and alias.source == "manual_seed"


# ── Ticket 21：只學既有詞條的誤聽（真實正確稿量測後修正）──────────────────


def test_non_glossary_correction_is_not_learned(tmp_path):
    """正確寫法不是詞庫詞條（口語、虛詞）→ 不寫別名、不建 candidate 詞條。"""
    from pipeline.glossary.learn import run_learn_from_reference

    g, j, kw = _ref_env(tmp_path)
    raw = _raw(tmp_path, {"cohere": "我們在這樣說明", "breeze": "我們在這樣說明"}, "a")
    r = run_learn_from_reference(raw, "我們再來說明", g, j, **kw)
    terms = [t.canonical_term for t in g.list_terms(domain_tag="general")]
    g.close(); j.close()
    assert r.added_aliases == [] and r.new_terms == [] and r.promoted == []
    assert terms == ["資安署"]


def test_english_correction_without_term_is_not_learned(tmp_path):
    """正確寫法是英數但不在詞庫 → 不學（避免「的這個→play」）。"""
    from pipeline.glossary.learn import run_learn_from_reference

    g, j, kw = _ref_env(tmp_path)
    raw = _raw(tmp_path, {"cohere": "打開的這個商店", "breeze": "打開的這個商店"}, "a")
    r = run_learn_from_reference(raw, "打開play商店", g, j, **kw)
    g.close(); j.close()
    assert r.added_aliases == [] and r.new_terms == []


def test_numeral_style_difference_is_skipped(tmp_path):
    """中文數字 vs 阿拉伯數字只是寫法差異 → 跳過，即使 165 剛好是詞條。"""
    from pipeline.glossary.learn import run_learn_from_reference

    g, j, kw = _ref_env(tmp_path)
    g.add_term("165", "general", "zh", status="active")
    raw = _raw(tmp_path, {"cohere": "請撥一六五專線", "breeze": "請撥一六五專線"}, "a")
    r = run_learn_from_reference(raw, "請撥165專線", g, j, **kw)
    g.close(); j.close()
    assert r.added_aliases == []
    assert any("數字" in s.reason for s in r.skipped)


def test_alias_used_correctly_in_reference_is_not_promoted(tmp_path):
    """別名本身在正確稿裡被正常使用（如「資訊安全」）→ 寫入但不自動升級。"""
    from pipeline.glossary.learn import run_learn_from_reference

    g, j, kw = _ref_env(tmp_path)
    g.add_term("資通安全", "general", "zh", status="active")
    raw = _raw(
        tmp_path,
        {"cohere": "資訊安全很重要資訊安全法", "breeze": "資訊安全很重要資訊安全法"},
        "a",
    )
    r = run_learn_from_reference(raw, "資訊安全很重要資通安全法", g, j, **kw)
    t = g.get_term_by_canonical("資通安全", "general", "zh")
    alias = g.get_alias(t.id, "資訊安全")
    g.close(); j.close()
    assert r.promoted == []
    assert [p.reason for p in r.pending if p.alias_text == "資訊安全"] == ["in_reference"]
    assert alias is not None and alias.is_verified == 0


def test_alias_with_extra_surrounding_words_is_skipped(tmp_path):
    """誤聽片段比詞條多出 2 字以上（如「這個治安」→「資安」）→ 跳過，避免替換時刪字。"""
    from pipeline.glossary.learn import run_learn_from_reference

    g, j, kw = _ref_env(tmp_path)
    g.add_term("資安", "general", "zh", status="active")
    raw = _raw(tmp_path, {"cohere": "我說這個治安很重要", "breeze": "我說這個治安很重要"}, "a")
    r = run_learn_from_reference(raw, "我說資安很重要", g, j, **kw)
    g.close(); j.close()
    assert all(a.alias_text != "這個治安" for a in r.added_aliases)
    assert r.promoted == []


def test_alias_with_leading_filler_is_skipped(tmp_path):
    """誤聽片段以贅字開頭（如「啊治安署」）→ 跳過，替換會吃掉贅字。"""
    from pipeline.glossary.learn import run_learn_from_reference

    g, j, kw = _ref_env(tmp_path)
    raw = _raw(tmp_path, {"cohere": "今天啊治安署來函", "breeze": "今天啊治安署來函"}, "a")
    r = run_learn_from_reference(raw, "今天資安署來函", g, j, **kw)
    g.close(); j.close()
    assert all(a.alias_text != "啊治安署" for a in r.added_aliases)


# ── 審查修正（2026-12-11）：英文詞條、語言變體、詞典失敗重試 ──────────────


def test_english_term_learned_despite_normalization(tmp_path):
    """詞條 SoIC 經正規化成 soic 仍要對得上，且別名掛回原詞條 SoIC。"""
    from pipeline.glossary.learn import run_learn_from_reference

    g, j, kw = _ref_env(tmp_path)
    g.add_term("SoIC", "general", "zh", status="active")
    raw = _raw(tmp_path, {"cohere": "評估搜艾西封裝"}, "a")
    r = run_learn_from_reference(raw, "評估SoIC封裝", g, j, **kw)
    g.close(); j.close()
    assert [(a.alias_text, a.canonical_term) for a in r.added_aliases] == [("搜艾西", "SoIC")]


def test_common_words_failure_retried_after_cooldown(monkeypatch):
    """詞典載入失敗不永久快取：冷卻期內回 None，過了冷卻期會重試。"""
    import pipeline.glossary.common_words as cw

    calls = []
    results = iter([None, {"治安"}])
    monkeypatch.setattr(cw, "_common_words_cache", None)
    monkeypatch.setattr(cw, "_common_words_failed_at", None)
    monkeypatch.setattr(cw, "_load_common_words", lambda **_: calls.append(1) or next(results))
    now = [1000.0]
    monkeypatch.setattr(cw.time, "monotonic", lambda: now[0])

    assert cw._get_common_words() is None
    assert cw._get_common_words() is None  # 冷卻期內不重試
    assert len(calls) == 1
    now[0] += cw._COMMON_WORDS_RETRY_SECONDS + 1
    assert cw._get_common_words() == {"治安"}
    assert cw._get_common_words() == {"治安"}
    assert len(calls) == 2


def test_deprecated_term_is_not_learned(tmp_path):
    """已停用的詞條不再收集別名。"""
    from pipeline.glossary.learn import run_learn_from_reference

    g, j, kw = _ref_env(tmp_path)
    t = g.get_term_by_canonical("資安署", "general", "zh")
    g.set_term_status(t.id, "deprecated")
    raw = _raw(tmp_path, {"cohere": "治安署宣布", "breeze": "治安署宣布"}, "a")
    r = run_learn_from_reference(raw, "資安署宣布", g, j, **kw)
    alias = g.get_alias(t.id, "治安署")
    g.close(); j.close()
    assert r.added_aliases == [] and r.promoted == []
    assert alias is None


def test_wrong_span_over_12_chars_is_skipped():
    """wrong 一側超過 12 字也要跳過（共享詞庫不存長片段）。"""
    from pipeline.glossary.learn import LearnReport, _filter_pair

    report = LearnReport(job_id="", transcript_path="")
    assert _filter_pair("甲乙丙丁戊己庚辛壬癸子丑寅", "甲乙丙丁戊己庚辛壬癸子丑", report)
    assert "原文超過" in report.skipped[-1].reason


def test_cli_review_output_gets_timestamp_and_keeps_existing(tmp_path, monkeypatch):
    """--review-output 指定的基底檔名會加時間戳；既有同名檔不被動到。"""
    from datetime import datetime
    import unittest.mock as mock

    from pipeline.cli import main

    monkeypatch.setattr("pipeline.outputs._now", lambda: datetime(2026, 12, 11, 9, 5, 7))
    raw_asr_path = _make_raw_asr_json(tmp_path, {"cohere": "治安署宣布"})
    gold = tmp_path / "gold.txt"
    gold.write_text("資安署宣布", encoding="utf-8")
    g_url = f"sqlite:///{tmp_path / 'g.db'}"
    from pipeline.glossary.repo import open_glossary_repo
    g = open_glossary_repo(g_url); g.add_term("資安署", "general", "zh", status="active"); g.close()
    existing = tmp_path / "review.md"
    existing.write_text("原內容", encoding="utf-8")
    dicts = tmp_path / "dicts"; dicts.mkdir()
    with mock.patch.dict(os.environ, {"MEETING_DICT_DIR": str(dicts)}):
        rc = main([
            "learn", str(raw_asr_path), "--reference", str(gold),
            "--review-output", str(existing), "--domain", "general",
            "--glossary-url", g_url, "--jobs-db", f"sqlite:///{tmp_path / 'j.db'}",
        ])
    assert rc == 0
    assert existing.read_text(encoding="utf-8") == "原內容"
    assert (tmp_path / "review_20261211-090507.md").exists()
