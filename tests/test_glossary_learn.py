"""
軌道 B 人工回寫測試套件（Ticket 14）。

驗收測試：
  (a) 「搜艾西」→ SoIC：自動建檔新詞並建立已驗證別名。
  (b) 學習後 export-prompts 含 SoIC，apply_verified_aliases 修正「搜艾西」。
  (c) >12 字改寫與贅詞修改不寫入詞庫。
"""

from __future__ import annotations

import json
import uuid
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
    """以暫存 SQLite 資料庫建立 JobRepo。"""
    from pipeline.glossary.repo import open_job_repo

    db = tmp_path / "test_jobs.db"
    repo = open_job_repo(f"sqlite:///{db}")
    yield repo
    repo.close()


# ── 輔助函式 ──────────────────────────────────────────────────────────────


def _make_job(job_repo, llm_texts: dict[int, str], *, domain: str = "general") -> str:
    """建立一個有 llm_corrected_text 的 Job，回傳 job_id。"""
    job_id = str(uuid.uuid4())
    job_repo.create_job(
        job_id,
        audio_uri="test://audio.m4a",
        domain_tag=domain,
    )
    job_repo.update_llm_corrected_text(
        job_id,
        {str(k): v for k, v in llm_texts.items()},
    )
    return job_id


def _make_transcript(tmp_path: Path, paragraphs: list[str], job_id: str | None = None) -> Path:
    """建立含段落內容的 _transcript.md，可選嵌入 job ID 注釋。"""
    lines = []
    if job_id:
        lines.append(f"<!-- meeting-job: {job_id} -->")
    for i, para in enumerate(paragraphs):
        start = f"00:00:{i*10:02d},000"
        end = f"00:00:{i*10+9:02d},000"
        lines.append(f"**[{start} - {end}] [說話者甲]**")
        lines.append(para)
        lines.append("")
    path = tmp_path / "meeting_transcript.md"
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


# ── 單元測試：解析函式 ─────────────────────────────────────────────────────


class TestExtractJobId:
    def test_extract_valid_uuid(self):
        from pipeline.glossary.learn import extract_job_id_from_transcript

        text = "<!-- meeting-job: 123e4567-e89b-12d3-a456-426614174000 -->\nsome text"
        result = extract_job_id_from_transcript(text)
        assert result == "123e4567-e89b-12d3-a456-426614174000"

    def test_no_comment(self):
        from pipeline.glossary.learn import extract_job_id_from_transcript

        text = "**[00:00:00,000 - 00:00:05,000] [說話者]**\n文字"
        result = extract_job_id_from_transcript(text)
        assert result is None


class TestParseParagraphs:
    def test_basic_parsing(self):
        from pipeline.glossary.learn import parse_transcript_paragraphs

        text = (
            "**[00:00:00,000 - 00:00:05,000] [說話者甲]**\n"
            "第一段文字\n"
            "\n"
            "**[00:00:10,000 - 00:00:15,000] [說話者乙]**\n"
            "第二段文字\n"
        )
        result = parse_transcript_paragraphs(text)
        assert len(result) == 2
        assert "第一段文字" in result[0]
        assert "第二段文字" in result[1]

    def test_skips_job_comment(self):
        from pipeline.glossary.learn import parse_transcript_paragraphs

        text = (
            "<!-- meeting-job: abc -->\n"
            "**[00:00:00,000 - 00:00:05,000] [說話者]**\n"
            "文字內容\n"
        )
        result = parse_transcript_paragraphs(text)
        assert len(result) == 1
        assert result[0] == "文字內容"


class TestExtractDiffPairs:
    def test_replace_pair(self):
        from pipeline.glossary.learn import extract_diff_pairs

        pairs = extract_diff_pairs("搜艾西的技術很重要", "SoIC的技術很重要")
        assert len(pairs) >= 1
        assert any(w == "搜艾西" and c == "SoIC" for w, c in pairs)

    def test_no_change(self):
        from pipeline.glossary.learn import extract_diff_pairs

        pairs = extract_diff_pairs("完全相同的文字", "完全相同的文字")
        assert pairs == []


# ── 驗收測試 (a)：「搜艾西」→ SoIC 自動建檔並建立已驗證別名 ─────────────────


class TestAcceptanceA:
    """驗收 (a)：學習「搜艾西 → SoIC」時自動建立新詞與已驗證別名。"""

    def test_soic_new_term_and_alias(
        self,
        tmp_path: Path,
        sqlite_glossary_repo,
        sqlite_job_repo,
    ):
        from pipeline.glossary.learn import run_learn

        # LLM 校正稿含「搜艾西」（尚未學習）
        job_id = _make_job(sqlite_job_repo, {1: "搜艾西的技術非常重要"})
        transcript = _make_transcript(tmp_path, ["SoIC的技術非常重要"], job_id=job_id)

        report = run_learn(
            transcript,
            sqlite_glossary_repo,
            sqlite_job_repo,
            domain="資安",
            language="zh",
            created_by="tester",
        )

        # 有別名被寫入
        assert len(report.added_aliases) >= 1
        soic_entries = [a for a in report.added_aliases if a.canonical_term == "SoIC"]
        assert len(soic_entries) == 1

        entry = soic_entries[0]
        assert entry.alias_text == "搜艾西"
        assert entry.is_new_term is True

        # 新詞應在新詞清單中
        assert "SoIC" in report.new_terms

        # 詞庫中應有 SoIC（status=candidate）
        term = sqlite_glossary_repo.get_term_by_canonical("SoIC", "資安", "zh")
        assert term is not None
        assert term.status == "candidate"
        assert term.priority_weight > 1.0  # 已 bump

        # 別名 is_verified=1
        alias = sqlite_glossary_repo.get_alias(term.id, "搜艾西")
        assert alias is not None
        assert alias.is_verified == 1
        assert alias.source == "human_diff"

    def test_soic_existing_term_adds_verified_alias(
        self,
        tmp_path: Path,
        sqlite_glossary_repo,
        sqlite_job_repo,
    ):
        """若 SoIC 詞條已存在（active），應直接新增已驗證別名而非建立新詞。"""
        from pipeline.glossary.learn import run_learn

        # 預先建立 SoIC 詞條
        term_id = sqlite_glossary_repo.add_term(
            "SoIC", "資安", "zh", status="active", created_by="seed"
        )

        job_id = _make_job(sqlite_job_repo, {1: "搜艾西已被廣泛應用"})
        transcript = _make_transcript(tmp_path, ["SoIC已被廣泛應用"], job_id=job_id)

        report = run_learn(
            transcript,
            sqlite_glossary_repo,
            sqlite_job_repo,
            domain="資安",
            language="zh",
            created_by="tester",
        )

        soic_entries = [a for a in report.added_aliases if a.canonical_term == "SoIC"]
        assert len(soic_entries) == 1
        entry = soic_entries[0]
        assert entry.is_new_term is False

        alias = sqlite_glossary_repo.get_alias(term_id, "搜艾西")
        assert alias is not None
        assert alias.is_verified == 1


# ── 驗收測試 (b)：學習後 export-prompts 含 SoIC，規則替換修正「搜艾西」 ───────


class TestAcceptanceB:
    """驗收 (b)：學習後 export-prompts 包含 SoIC，apply_verified_aliases 修正。"""

    def test_export_prompts_includes_soic_after_learn(
        self,
        tmp_path: Path,
        sqlite_glossary_repo,
        sqlite_job_repo,
    ):
        from pipeline.glossary.learn import run_learn
        from pipeline.glossary.prompts import build_pre_asr_prompts

        # 先學習
        job_id = _make_job(sqlite_job_repo, {1: "搜艾西的部署計畫"})
        transcript = _make_transcript(tmp_path, ["SoIC的部署計畫"], job_id=job_id)
        run_learn(
            transcript,
            sqlite_glossary_repo,
            sqlite_job_repo,
            domain="資安",
            language="zh",
            created_by="tester",
        )

        # 軌道 B 建立的 candidate 詞條不需手動升級，下次 export 就要出現
        term = sqlite_glossary_repo.get_term_by_canonical("SoIC", "資安", "zh")
        assert term is not None and term.status == "candidate"

        # 建立 prompts
        prompts = build_pre_asr_prompts(
            sqlite_glossary_repo,
            domain_tag="資安",
            language="zh",
        )
        combined = str(prompts)
        assert "SoIC" in combined

    def test_apply_verified_aliases_replaces_soic_mismatch(
        self,
        tmp_path: Path,
        sqlite_glossary_repo,
        sqlite_job_repo,
    ):
        from pipeline.glossary.learn import run_learn
        from pipeline.glossary.replace import apply_verified_aliases

        # 先學習「搜艾西 → SoIC」
        job_id = _make_job(sqlite_job_repo, {1: "搜艾西技術在業界廣泛使用"})
        transcript = _make_transcript(tmp_path, ["SoIC技術在業界廣泛使用"], job_id=job_id)
        run_learn(
            transcript,
            sqlite_glossary_repo,
            sqlite_job_repo,
            domain="資安",
            language="zh",
            created_by="tester",
        )

        # 下次轉錄草稿含「搜艾西」→ 規則替換應改為 SoIC
        new_draft = "搜艾西技術在業界廣泛使用，請多加利用。"
        replaced, replacements = apply_verified_aliases(
            new_draft,
            sqlite_glossary_repo,
            domain_tag="資安",
            language="zh",
        )
        assert "SoIC" in replaced
        assert "搜艾西" not in replaced


# ── 驗收測試 (c)：>12 字改寫與贅詞修改不寫入 ──────────────────────────────────


class TestAcceptanceC:
    """驗收 (c)：超過 12 字的改寫與贅詞修改不寫入詞庫。"""

    def test_long_rewrite_skipped(
        self,
        tmp_path: Path,
        sqlite_glossary_repo,
        sqlite_job_repo,
    ):
        from pipeline.glossary.learn import run_learn

        # LLM 稿含一段直接 replace 超過 12 字的改寫
        # 使用會產生 replace opcode 的文字對（前後頭尾相同，中間大幅不同）
        llm_text = "X" + "錯誤的長文字片段描述資安威脅情境分析" + "Y"
        edited_text = "X" + "正確的全新完整長句子描述更多細節補充說明" + "Y"  # > 12 字 replace

        job_id = _make_job(sqlite_job_repo, {1: llm_text})
        transcript = _make_transcript(tmp_path, [edited_text], job_id=job_id)

        report = run_learn(
            transcript,
            sqlite_glossary_repo,
            sqlite_job_repo,
            domain="資安",
            language="zh",
            created_by="tester",
        )

        # 沒有任何別名被寫入（>12 字 replace 整個被跳過，或音韻相似度不足）
        assert len(report.added_aliases) == 0

    def test_filler_word_skipped(
        self,
        tmp_path: Path,
        sqlite_glossary_repo,
        sqlite_job_repo,
    ):
        from pipeline.glossary.learn import run_learn

        # LLM 稿含贅詞「嗯」
        llm_text = "嗯這個方案很好"
        edited_text = "這個方案很好"  # 刪除贅詞「嗯」

        job_id = _make_job(sqlite_job_repo, {1: llm_text})
        transcript = _make_transcript(tmp_path, [edited_text], job_id=job_id)

        report = run_learn(
            transcript,
            sqlite_glossary_repo,
            sqlite_job_repo,
            domain="資安",
            language="zh",
            created_by="tester",
        )

        # 贅詞「嗯」的改寫不應寫入詞庫
        assert not any(a.alias_text == "嗯" for a in report.added_aliases)

    def test_punctuation_change_skipped(
        self,
        tmp_path: Path,
        sqlite_glossary_repo,
        sqlite_job_repo,
    ):
        from pipeline.glossary.learn import run_learn

        # 只有標點改變
        llm_text = "資安署負責管理"
        edited_text = "資安署負責管理，"  # 只加了逗號

        job_id = _make_job(sqlite_job_repo, {1: llm_text})
        transcript = _make_transcript(tmp_path, [edited_text], job_id=job_id)

        report = run_learn(
            transcript,
            sqlite_glossary_repo,
            sqlite_job_repo,
            domain="資安",
            language="zh",
            created_by="tester",
        )

        # 純標點不寫入
        assert len(report.added_aliases) == 0


# ── 其他功能測試 ──────────────────────────────────────────────────────────


class TestJobLinking:
    def test_find_job_by_path(
        self,
        tmp_path: Path,
        sqlite_job_repo,
    ):
        """以逐字稿路徑查找 job 記錄。"""
        job_id = str(uuid.uuid4())
        transcript_path = str(tmp_path / "meeting_transcript.md")
        sqlite_job_repo.create_job(
            job_id,
            audio_uri="test://a.m4a",
            transcript_path=transcript_path,
        )
        result = sqlite_job_repo.find_job_by_transcript(transcript_path)
        assert result is not None
        assert result["job_id"] == job_id

    def test_missing_job_raises_value_error(
        self,
        tmp_path: Path,
        sqlite_glossary_repo,
        sqlite_job_repo,
    ):
        from pipeline.glossary.learn import run_learn

        # 逐字稿無注釋、job_repo 也找不到
        transcript = tmp_path / "orphan_transcript.md"
        transcript.write_text(
            "**[00:00:00,000 - 00:00:05,000] [說話者]**\n文字\n",
            encoding="utf-8",
        )
        with pytest.raises(ValueError, match="job ID"):
            run_learn(
                transcript,
                sqlite_glossary_repo,
                sqlite_job_repo,
                domain="general",
            )

    def test_explicit_job_id_overrides_comment(
        self,
        tmp_path: Path,
        sqlite_glossary_repo,
        sqlite_job_repo,
    ):
        """--job-id 明確傳入時應覆寫注釋中的 job ID。"""
        from pipeline.glossary.learn import run_learn

        fake_id = str(uuid.uuid4())
        real_id = str(uuid.uuid4())

        # job_repo 中只有 real_id
        sqlite_job_repo.create_job(real_id, audio_uri="test://a.m4a")
        sqlite_job_repo.update_llm_corrected_text(real_id, {"1": "原始文字"})

        # 逐字稿注釋放 fake_id
        transcript = _make_transcript(tmp_path, ["原始文字"], job_id=fake_id)

        # 傳入 real_id → 應成功
        report = run_learn(
            transcript,
            sqlite_glossary_repo,
            sqlite_job_repo,
            job_id=real_id,
        )
        assert report.job_id == real_id


class TestFinalTextUpdate:
    def test_human_final_text_stored(
        self,
        tmp_path: Path,
        sqlite_glossary_repo,
        sqlite_job_repo,
    ):
        """run_learn 完成後 human_final_text 應被更新。"""
        from pipeline.glossary.learn import run_learn

        job_id = _make_job(sqlite_job_repo, {1: "測試文字 SoIC"})
        transcript = _make_transcript(tmp_path, ["測試文字 SoIC"], job_id=job_id)
        transcript_text = transcript.read_text()

        run_learn(
            transcript,
            sqlite_glossary_repo,
            sqlite_job_repo,
            domain="資安",
        )

        job = sqlite_job_repo.get_job(job_id)
        assert job is not None
        assert job["human_final_text"] == transcript_text
        assert job["job_status"] == "human_reviewed"


class TestBumpPriorityWeight:
    def test_bump_increases_weight(self, sqlite_glossary_repo):
        term_id = sqlite_glossary_repo.add_term("測試詞", "general", "zh")
        term_before = sqlite_glossary_repo.get_term(term_id)
        assert term_before is not None
        original_weight = term_before.priority_weight

        sqlite_glossary_repo.bump_priority_weight(term_id, 0.5)

        term_after = sqlite_glossary_repo.get_term(term_id)
        assert term_after is not None
        assert abs(term_after.priority_weight - (original_weight + 0.5)) < 1e-6


class TestJsonOutput:
    def test_to_json_format(
        self,
        tmp_path: Path,
        sqlite_glossary_repo,
        sqlite_job_repo,
    ):
        from pipeline.glossary.learn import run_learn

        job_id = _make_job(sqlite_job_repo, {1: "搜艾西技術"})
        transcript = _make_transcript(tmp_path, ["SoIC技術"], job_id=job_id)

        report = run_learn(
            transcript,
            sqlite_glossary_repo,
            sqlite_job_repo,
            domain="資安",
        )

        data = report.to_json()
        assert "added_aliases" in data
        assert "new_terms" in data
        assert "skipped" in data
        assert "exit_code" in data
        assert isinstance(data["added_aliases"], list)
        # JSON 可序列化
        json_str = json.dumps(data, ensure_ascii=False)
        parsed = json.loads(json_str)
        assert parsed["exit_code"] == 0


# ── 回歸：詞邊界與安全規則（2026-12-10 實跑發現）───────────────────────────


class TestSpanBoundaries:
    def test_snaps_partial_diff_to_existing_term(
        self, tmp_path: Path, sqlite_glossary_repo, sqlite_job_repo
    ):
        """「主導機和員」→「主導稽核員」不可只學成「機和」→「稽核」。"""
        from pipeline.glossary.learn import run_learn

        term_id = sqlite_glossary_repo.add_term("主導稽核員", "資安", "zh", status="active")
        job_id = _make_job(sqlite_job_repo, {1: "新進人員要經過主導機和員審核"})
        transcript = _make_transcript(tmp_path, ["新進人員要經過主導稽核員審核"], job_id=job_id)

        report = run_learn(transcript, sqlite_glossary_repo, sqlite_job_repo, domain="資安")

        assert [(a.alias_text, a.canonical_term) for a in report.added_aliases] == [
            ("主導機和員", "主導稽核員")
        ]
        assert sqlite_glossary_repo.get_alias(term_id, "主導機和員").is_verified == 1
        assert sqlite_glossary_repo.get_term_by_canonical("稽核", "資安", "zh") is None

    def test_short_new_cjk_alias_not_auto_verified(
        self, tmp_path: Path, sqlite_glossary_repo, sqlite_job_repo
    ):
        """沒有既有標準詞可對齊時，2 字中文半詞別名不建檔（否則「手機和電腦」會被改壞）。"""
        from pipeline.glossary.learn import run_learn

        job_id = _make_job(sqlite_job_repo, {1: "新進人員要經過主導機和員審核"})
        transcript = _make_transcript(tmp_path, ["新進人員要經過主導稽核員審核"], job_id=job_id)

        report = run_learn(transcript, sqlite_glossary_repo, sqlite_job_repo, domain="資安")

        assert report.added_aliases == []
        assert report.new_terms == []
        assert any("詞邊界不明確" in s.reason for s in report.skipped)

    def test_adjacent_insertion_trimmed_from_english_term(
        self, tmp_path: Path, sqlite_glossary_repo, sqlite_job_repo
    ):
        """「評估搜艾西」→「評估一下SoIC」：新詞是 SoIC，不是「一下SoIC」。"""
        from pipeline.glossary.learn import run_learn

        job_id = _make_job(sqlite_job_repo, {1: "我們要評估搜艾西封裝"})
        transcript = _make_transcript(tmp_path, ["我們要評估一下SoIC封裝"], job_id=job_id)

        report = run_learn(transcript, sqlite_glossary_repo, sqlite_job_repo, domain="資安")

        assert report.new_terms == ["SoIC"]
        assert report.added_aliases[0].alias_text == "搜艾西"

    def test_rerun_same_transcript_is_noop(
        self, tmp_path: Path, sqlite_glossary_repo, sqlite_job_repo
    ):
        """同一份定稿重跑 learn 不重複累加 priority_weight。"""
        from pipeline.glossary.learn import run_learn

        job_id = _make_job(sqlite_job_repo, {1: "搜艾西的技術非常重要"})
        transcript = _make_transcript(tmp_path, ["SoIC的技術非常重要"], job_id=job_id)

        run_learn(transcript, sqlite_glossary_repo, sqlite_job_repo, domain="資安")
        w1 = sqlite_glossary_repo.get_term_by_canonical("SoIC", "資安", "zh").priority_weight
        report2 = run_learn(transcript, sqlite_glossary_repo, sqlite_job_repo, domain="資安")
        w2 = sqlite_glossary_repo.get_term_by_canonical("SoIC", "資安", "zh").priority_weight

        assert w1 == w2
        assert report2.added_aliases == []
        assert any("已學習過" in s.reason for s in report2.skipped)

    def test_learned_term_survives_export_truncation(
        self, tmp_path: Path, sqlite_glossary_repo, sqlite_job_repo
    ):
        """詞庫已有大量同分種子詞時，剛學到的詞仍要進 export-prompts（不被截斷）。"""
        from pipeline.glossary.learn import run_learn
        from pipeline.glossary.prompts import build_pre_asr_prompts

        for i in range(60):
            sqlite_glossary_repo.add_term(f"種子詞{i:02d}", "資安", "zh", priority_weight=1.5)
        job_id = _make_job(sqlite_job_repo, {1: "搜艾西的技術非常重要"})
        transcript = _make_transcript(tmp_path, ["SoIC的技術非常重要"], job_id=job_id)
        run_learn(transcript, sqlite_glossary_repo, sqlite_job_repo, domain="資安")

        prompts = build_pre_asr_prompts(sqlite_glossary_repo, domain_tag="資安", language="zh")
        assert "SoIC" in prompts.prompts["qwen3"]
        assert "SoIC" in prompts.prompts["breeze"]


def test_cli_learn_default_domain_matches_import_raw(tmp_path):
    """meeting learn 未給 --domain 時與 import-raw 同為「資安」，學到的詞才進得了下次提示詞。"""
    from pipeline.cli import main
    from pipeline.glossary.repo import open_glossary_repo, open_job_repo

    g_url = f"sqlite:///{tmp_path / 'g.db'}"
    j_url = f"sqlite:///{tmp_path / 'j.db'}"
    jobs = open_job_repo(j_url)
    job_id = _make_job(jobs, {1: "搜艾西的技術非常重要"}, domain="資安")
    jobs.close()
    transcript = _make_transcript(tmp_path, ["SoIC的技術非常重要"], job_id=job_id)

    assert main(["learn", str(transcript), "--glossary-url", g_url, "--jobs-db", j_url, "--json"]) == 0
    repo = open_glossary_repo(g_url)
    assert repo.get_term_by_canonical("SoIC", "資安", "zh") is not None
    repo.close()
