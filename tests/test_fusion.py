"""批次融合校正（pipeline/fusion.py）測試（Ticket 11）。

以假 Provider 與暫存 SQLite 資料庫驗證：
- 正常 LLM 回應路徑
- fenced ```json 包裝處理
- 無效 JSON 兩次後退回（fallback）
- 缺段 / 多段 segment_id 導致重試後退回
- 幻覺 wrong_span（不存在於任何 Engine 文字）→ 丟棄並記警告
- term_id 有值但 canonical_term 非候選詞 → 丟棄並記警告
- 決定性測試：同一輸入兩次渲染，prompt bytes 相同
- 持久化：correction_logs 與 llm_corrected_text 寫入正確
"""

from __future__ import annotations

import json
import sqlite3
import tempfile
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from pipeline.glossary.repo import (
    GlossaryAlias,
    GlossaryRepo,
    GlossaryTerm,
    GlossaryStats,
    JobRepo,
    open_glossary_repo,
    open_job_repo,
)
from pipeline.raw_asr import RawAsr, RawEngineInfo, RawEngineResult, RawSegment


# ── 假 Provider ───────────────────────────────────────────────────────────────


class FakeProvider:
    """腳本式假 Provider，依序回傳預設回應。"""

    name = "fake"
    locality = "local"
    max_prompt_bytes: int | None = None

    def __init__(self, responses: list[str], max_prompt_bytes: int | None = None) -> None:
        self._responses = list(responses)
        self._idx = 0
        self.calls: list[tuple[str, str]] = []
        self.max_prompt_bytes = max_prompt_bytes

    def complete(
        self,
        system: str,
        user: str,
        json_schema: dict | None = None,
    ) -> str:
        self.calls.append((system, user))
        if self._idx >= len(self._responses):
            raise RuntimeError("FakeProvider 回應已耗盡")
        resp = self._responses[self._idx]
        self._idx += 1
        return resp


# ── 夾具 ────────────────────────────────────────────────────────────────────


@pytest.fixture()
def tmp_sqlite_url(tmp_path: Path) -> str:
    return f"sqlite:///{tmp_path / 'glossary.db'}"


@pytest.fixture()
def tmp_jobs_url(tmp_path: Path) -> str:
    return f"sqlite:///{tmp_path / 'jobs.db'}"


@pytest.fixture()
def glossary_repo(tmp_sqlite_url: str) -> Iterator[GlossaryRepo]:
    repo = open_glossary_repo(tmp_sqlite_url)
    yield repo
    repo.close()


@pytest.fixture()
def job_repo(tmp_jobs_url: str) -> Iterator[JobRepo]:
    repo = open_job_repo(tmp_jobs_url)
    yield repo
    repo.close()


def _make_raw_asr(segments_data: list[dict[str, Any]], language: str = "zh") -> RawAsr:
    """建立測試用 RawAsr。

    segments_data 格式：
    [{"id": 1, "cohere": "文字", "breeze": "文字", "qwen3": None}]
    """
    segments = []
    for d in segments_data:
        results: dict[str, RawEngineResult] = {}
        for engine in ["cohere", "breeze", "qwen3"]:
            if engine in d:
                text = d[engine]
                error = None if text is not None else "timeout"
                results[engine] = RawEngineResult(text=text, words=None, error=error)
        segments.append(
            RawSegment(
                segment_id=d["id"],
                start=float(d["id"] - 1) * 10.0,
                end=float(d["id"]) * 10.0,
                speaker="SPEAKER_00",
                results=results,
            )
        )
    return RawAsr(
        recording="test.m4a",
        language=language,
        diarization_backend="nemotron3",
        asr_prompts_ref={},
        segments=segments,
        engines={
            "cohere": RawEngineInfo(model="cohere-transcribe", runtime="mlx-audio", seconds=1.0),
            "breeze": RawEngineInfo(model="breeze-asr", runtime="mlx-whisper", seconds=1.0),
            "qwen3": RawEngineInfo(model="qwen3-asr", runtime="qwen3-asr-mlx", seconds=1.0),
        },
    )


def _valid_response(segment_ids: list[int]) -> str:
    """產生格式正確的 LLM 回應 JSON。"""
    segments = []
    for sid in segment_ids:
        segments.append({
            "segment_id": sid,
            "corrected_text": f"校正文字 {sid}",
            "applied_corrections": [],
        })
    return json.dumps({"segments": segments}, ensure_ascii=False)


def _valid_response_with_correction(segment_id: int, term_id: int | None = 1) -> str:
    """含 applied_correction 的回應。"""
    segments = [{
        "segment_id": segment_id,
        "corrected_text": "資安署的業務推動",
        "applied_corrections": [{
            "term_id": term_id,
            "wrong_span": "治安署",
            "canonical_term": "資安署",
            "confidence": 0.95,
            "reason": "音韻相似，上下文符合資安業務",
        }],
    }]
    return json.dumps({"segments": segments}, ensure_ascii=False)


# ── 基本路徑測試 ──────────────────────────────────────────────────────────────


class TestFusionBasicPath:
    def test_valid_response_produces_llm_method(
        self, glossary_repo: GlossaryRepo, job_repo: JobRepo
    ) -> None:
        """正常 LLM 回應 → method='llm'，corrected_text 正確。"""
        from pipeline.fusion import fuse_raw_asr, FusionConfig

        raw = _make_raw_asr([
            {"id": 1, "cohere": "治安署的業務", "breeze": "資安署的業務", "qwen3": "治安署業務"},
        ])
        response = _valid_response([1])
        provider = FakeProvider([response])
        job_id = str(uuid.uuid4())
        job_repo.create_job(job_id, "test.m4a", "資安")

        result = fuse_raw_asr(
            raw, provider, glossary_repo, job_repo, job_id, "資安", "zh",
        )

        assert len(result.segment_results) == 1
        sr = result.segment_results[0]
        assert sr.segment_id == 1
        assert sr.method == "llm"
        assert sr.corrected_text == "校正文字 1"

    def test_fused_texts_dict(
        self, glossary_repo: GlossaryRepo, job_repo: JobRepo
    ) -> None:
        """fused_texts() 回傳 segment_id → corrected_text 字典。"""
        from pipeline.fusion import fuse_raw_asr

        raw = _make_raw_asr([
            {"id": 1, "cohere": "文字1", "breeze": "文字1", "qwen3": "文字1"},
            {"id": 2, "cohere": "文字2", "breeze": "文字2", "qwen3": "文字2"},
        ])
        response = _valid_response([1, 2])
        provider = FakeProvider([response])
        job_id = str(uuid.uuid4())
        job_repo.create_job(job_id, "test.m4a")

        result = fuse_raw_asr(raw, provider, glossary_repo, job_repo, job_id, "資安", "zh")
        texts = result.fused_texts()
        assert texts == {1: "校正文字 1", 2: "校正文字 2"}

    def test_fenced_json_response(
        self, glossary_repo: GlossaryRepo, job_repo: JobRepo
    ) -> None:
        """以 fenced ```json 包裝的回應仍可正確解析。"""
        from pipeline.fusion import fuse_raw_asr

        raw = _make_raw_asr([
            {"id": 1, "cohere": "文字", "breeze": "文字", "qwen3": "文字"},
        ])
        # agy 等 CLI Provider 有時會用 markdown code block 包裝
        inner = json.dumps({"segments": [
            {"segment_id": 1, "corrected_text": "解析成功", "applied_corrections": []}
        ]}, ensure_ascii=False)
        fenced = f"```json\n{inner}\n```"
        provider = FakeProvider([fenced])
        job_id = str(uuid.uuid4())
        job_repo.create_job(job_id, "test.m4a")

        result = fuse_raw_asr(raw, provider, glossary_repo, job_repo, job_id, "資安", "zh")
        assert result.segment_results[0].corrected_text == "解析成功"
        assert result.segment_results[0].method == "llm"


# ── 重試與退回測試 ────────────────────────────────────────────────────────────


class TestFusionRetryAndFallback:
    def test_invalid_json_twice_triggers_fallback(
        self, glossary_repo: GlossaryRepo, job_repo: JobRepo
    ) -> None:
        """無效 JSON 兩次後退回 fallback，method='fallback'。"""
        from pipeline.fusion import fuse_raw_asr

        raw = _make_raw_asr([
            {"id": 1, "cohere": "治安署文字", "breeze": "治安署文字", "qwen3": "治安署文字"},
        ])
        provider = FakeProvider(["not json at all", "also not json"])
        job_id = str(uuid.uuid4())
        job_repo.create_job(job_id, "test.m4a")

        result = fuse_raw_asr(raw, provider, glossary_repo, job_repo, job_id, "資安", "zh")
        assert result.stats.retries == 1
        assert result.stats.fallbacks == 1
        sr = result.segment_results[0]
        assert sr.method == "fallback"
        # Timing Engine（cohere）文字應被使用
        assert sr.corrected_text == "治安署文字"

    def test_missing_segment_ids_triggers_retry_then_fallback(
        self, glossary_repo: GlossaryRepo, job_repo: JobRepo
    ) -> None:
        """回應缺少段落 ID → 重試；仍缺 → 退回。"""
        from pipeline.fusion import fuse_raw_asr

        raw = _make_raw_asr([
            {"id": 1, "cohere": "文字1", "breeze": "文字1", "qwen3": "文字1"},
            {"id": 2, "cohere": "文字2", "breeze": "文字2", "qwen3": "文字2"},
        ])
        # 第一次回應只有 segment 1，缺 segment 2
        resp1 = json.dumps({"segments": [
            {"segment_id": 1, "corrected_text": "文字1校正", "applied_corrections": []}
        ]}, ensure_ascii=False)
        # 第二次仍然錯（segment 3 不在批次中）
        resp2 = json.dumps({"segments": [
            {"segment_id": 3, "corrected_text": "文字3校正", "applied_corrections": []}
        ]}, ensure_ascii=False)
        provider = FakeProvider([resp1, resp2])
        job_id = str(uuid.uuid4())
        job_repo.create_job(job_id, "test.m4a")

        result = fuse_raw_asr(raw, provider, glossary_repo, job_repo, job_id, "資安", "zh")
        assert result.stats.retries >= 1
        assert result.stats.fallbacks >= 1
        # 兩個段落都應有結果
        assert len(result.segment_results) == 2
        # 退回後 method='fallback'
        assert all(sr.method == "fallback" for sr in result.segment_results)

    def test_extra_segment_ids_triggers_retry_then_fallback(
        self, glossary_repo: GlossaryRepo, job_repo: JobRepo
    ) -> None:
        """回應含多餘段落 ID（含上下文段）→ 驗證失敗 → 重試 → 退回。"""
        from pipeline.fusion import fuse_raw_asr

        raw = _make_raw_asr([
            {"id": 1, "cohere": "文字1", "breeze": "文字1", "qwen3": "文字1"},
        ])
        # 回應含 segment 1 和不應該出現的 segment 99
        resp_extra = json.dumps({"segments": [
            {"segment_id": 1, "corrected_text": "校正1", "applied_corrections": []},
            {"segment_id": 99, "corrected_text": "多餘段", "applied_corrections": []},
        ]}, ensure_ascii=False)
        # 重試仍失敗
        resp_bad = "invalid"
        provider = FakeProvider([resp_extra, resp_bad])
        job_id = str(uuid.uuid4())
        job_repo.create_job(job_id, "test.m4a")

        result = fuse_raw_asr(raw, provider, glossary_repo, job_repo, job_id, "資安", "zh")
        assert result.stats.fallbacks >= 1
        assert result.segment_results[0].method == "fallback"

    def test_fallback_uses_timing_engine_first(
        self, glossary_repo: GlossaryRepo, job_repo: JobRepo
    ) -> None:
        """退回時優先使用 timing_engine（cohere）文字。"""
        from pipeline.fusion import fuse_raw_asr, FusionConfig

        raw = _make_raw_asr([
            {"id": 1, "cohere": "cohere文字", "breeze": "breeze文字", "qwen3": "qwen3文字"},
        ])
        provider = FakeProvider(["bad", "bad"])
        job_id = str(uuid.uuid4())
        job_repo.create_job(job_id, "test.m4a")
        config = FusionConfig(timing_engine="cohere")

        result = fuse_raw_asr(
            raw, provider, glossary_repo, job_repo, job_id, "資安", "zh", config=config
        )
        assert result.segment_results[0].corrected_text == "cohere文字"

    def test_fallback_uses_first_successful_engine_when_timing_fails(
        self, glossary_repo: GlossaryRepo, job_repo: JobRepo
    ) -> None:
        """timing_engine 失敗時，退回使用第一個成功的 Engine。"""
        from pipeline.fusion import fuse_raw_asr, FusionConfig

        # cohere 失敗（error not None），breeze 有文字
        raw = _make_raw_asr([
            {"id": 1, "cohere": None, "breeze": "breeze文字", "qwen3": "qwen3文字"},
        ])
        provider = FakeProvider(["bad", "bad"])
        job_id = str(uuid.uuid4())
        job_repo.create_job(job_id, "test.m4a")
        config = FusionConfig(timing_engine="cohere", ensemble_order=["cohere", "breeze", "qwen3"])

        result = fuse_raw_asr(
            raw, provider, glossary_repo, job_repo, job_id, "資安", "zh", config=config
        )
        # timing_engine（cohere）失敗 → 退回 breeze
        assert result.segment_results[0].corrected_text == "breeze文字"


# ── 反幻覺護欄測試 ────────────────────────────────────────────────────────────


class TestFusionAntiHallucination:
    def test_wrong_span_not_in_engine_texts_is_discarded(
        self, glossary_repo: GlossaryRepo, job_repo: JobRepo
    ) -> None:
        """wrong_span 未出現在任何 Engine 文字中 → 丟棄 correction，記警告。"""
        from pipeline.fusion import fuse_raw_asr

        # 在詞庫加入一個詞條
        tid = glossary_repo.add_term("資安署", "資安", "zh", created_by="test")
        raw = _make_raw_asr([
            {"id": 1, "cohere": "資安署的業務推動", "breeze": "資安署的業務推動", "qwen3": "資安署的業務推動"},
        ])
        # LLM 幻覺：wrong_span "不存在片段" 完全不在任何 engine 文字中
        response = json.dumps({"segments": [{
            "segment_id": 1,
            "corrected_text": "資安署的業務推動",
            "applied_corrections": [{
                "term_id": tid,
                "wrong_span": "不存在片段",
                "canonical_term": "資安署",
                "confidence": 0.95,
                "reason": "幻覺測試",
            }],
        }]}, ensure_ascii=False)
        provider = FakeProvider([response])
        job_id = str(uuid.uuid4())
        job_repo.create_job(job_id, "test.m4a")

        result = fuse_raw_asr(raw, provider, glossary_repo, job_repo, job_id, "資安", "zh")
        sr = result.segment_results[0]
        # 修正應被丟棄
        assert len(sr.applied_corrections) == 0
        # 應有警告
        assert any("幻覺" in w or "wrong_span" in w.lower() or "不存在" in w for w in sr.warnings)

    def test_term_id_set_but_canonical_not_in_candidates_is_discarded(
        self, glossary_repo: GlossaryRepo, job_repo: JobRepo
    ) -> None:
        """term_id 有值但 canonical_term 與候選清單不符 → 丟棄。"""
        from pipeline.fusion import fuse_raw_asr

        # 在詞庫加入 "資安署" 但不加 "治安署" 作為別名
        tid = glossary_repo.add_term("資安署", "資安", "zh", created_by="test")
        raw = _make_raw_asr([
            {"id": 1, "cohere": "治安署文字", "breeze": "治安署文字", "qwen3": "治安署文字"},
        ])
        # LLM 回傳合法的 wrong_span（確實在文字中），但 term_id 與 canonical_term 對不上
        response = json.dumps({"segments": [{
            "segment_id": 1,
            "corrected_text": "虛構詞的文字",
            "applied_corrections": [{
                "term_id": tid,          # 對應到 "資安署"
                "wrong_span": "治安署",  # 確實在文字中
                "canonical_term": "虛構詞",  # 但 canonical_term 與 tid 對應的詞條不符
                "confidence": 0.95,
                "reason": "測試",
            }],
        }]}, ensure_ascii=False)
        provider = FakeProvider([response])
        job_id = str(uuid.uuid4())
        job_repo.create_job(job_id, "test.m4a")

        result = fuse_raw_asr(raw, provider, glossary_repo, job_repo, job_id, "資安", "zh")
        sr = result.segment_results[0]
        # canonical_term 不符 → 應丟棄
        assert len(sr.applied_corrections) == 0
        assert len(sr.warnings) > 0

    def test_valid_correction_with_term_id_is_kept(
        self, glossary_repo: GlossaryRepo, job_repo: JobRepo
    ) -> None:
        """合法的 term_id correction（wrong_span 在文字中、canonical_term 在候選清單）→ 保留。"""
        from pipeline.fusion import fuse_raw_asr

        tid = glossary_repo.add_term("資安署", "資安", "zh", created_by="test")
        # 加入別名以觸發 phonetic 或 alias_exact 候選
        glossary_repo.upsert_alias(tid, "治安署", "llm_auto", is_verified=0, created_by="test")
        raw = _make_raw_asr([
            {"id": 1, "cohere": "治安署的業務推動", "breeze": "治安署的業務推動", "qwen3": "治安署業務"},
        ])
        response = json.dumps({"segments": [{
            "segment_id": 1,
            "corrected_text": "資安署的業務推動",
            "applied_corrections": [{
                "term_id": tid,
                "wrong_span": "治安署",
                "canonical_term": "資安署",
                "confidence": 0.95,
                "reason": "音韻相似",
            }],
        }]}, ensure_ascii=False)
        provider = FakeProvider([response])
        job_id = str(uuid.uuid4())
        job_repo.create_job(job_id, "test.m4a")

        result = fuse_raw_asr(raw, provider, glossary_repo, job_repo, job_id, "資安", "zh")
        sr = result.segment_results[0]
        assert len(sr.applied_corrections) == 1
        corr = sr.applied_corrections[0]
        assert corr.wrong_span == "治安署"
        assert corr.canonical_term == "資安署"
        # context_snippet 應含 canonical_term
        assert "資安署" in corr.context_snippet


# ── context_snippet 測試 ──────────────────────────────────────────────────────


class TestContextSnippet:
    def test_context_snippet_15_chars_around_canonical(
        self, glossary_repo: GlossaryRepo, job_repo: JobRepo
    ) -> None:
        """context_snippet 為 canonical_term 前後各至多 15 字。"""
        from pipeline.fusion import fuse_raw_asr
        from pipeline.fusion import _compute_context_snippet

        text = "A" * 15 + "資安署" + "B" * 15
        snippet = _compute_context_snippet(text, "資安署")
        assert "資安署" in snippet
        assert len(snippet) <= 33  # 15 + 3 + 15

    def test_context_snippet_at_start(self) -> None:
        """canonical_term 在文字開頭時，前段截斷。"""
        from pipeline.fusion import _compute_context_snippet

        text = "資安署負責資訊安全"
        snippet = _compute_context_snippet(text, "資安署")
        assert snippet.startswith("資安署")

    def test_context_snippet_not_found(self) -> None:
        """canonical_term 不在文字中 → 空字串。"""
        from pipeline.fusion import _compute_context_snippet

        snippet = _compute_context_snippet("完全不同的文字", "資安署")
        assert snippet == ""


# ── 決定性測試 ────────────────────────────────────────────────────────────────


class TestDeterminism:
    def test_same_input_produces_identical_prompts(
        self, glossary_repo: GlossaryRepo
    ) -> None:
        """同一份 RawAsr 與詞庫，兩次渲染的 prompt bytes 相同（驗收 1）。"""
        from pipeline.fusion import _render_batch_prompt, FusionConfig
        from pipeline.glossary.retrieval import retrieve_glossary_candidates

        raw = _make_raw_asr([
            {"id": 1, "cohere": "治安署文字", "breeze": "資安署文字", "qwen3": "治安文字"},
            {"id": 2, "cohere": "另一段文字", "breeze": "另一段文字", "qwen3": "另一段文字"},
        ])
        glossary_repo.add_term("資安署", "資安", "zh", created_by="test")
        config = FusionConfig()

        def render_once() -> bytes:
            # 取批次中的兩個段落（無前後 context）
            main_segs = raw.segments
            engine_texts = [
                text
                for seg in main_segs
                for text in [r.text for r in seg.results.values() if r.text]
            ]
            candidates = retrieve_glossary_candidates(
                engine_texts, glossary_repo, "資安", "zh", top_k=config.top_k
            )
            system_text, user_text = _render_batch_prompt(
                main_segments=list(main_segs),
                context_before=None,
                context_after=None,
                candidates=candidates,
            )
            return (system_text + user_text).encode("utf-8")

        bytes1 = render_once()
        bytes2 = render_once()
        assert bytes1 == bytes2, "同一輸入應產生位元組相同的 prompt"

    def test_prompt_snapshot(self, glossary_repo: GlossaryRepo) -> None:
        """固定 fixture 的 prompt 包含預期關鍵字。"""
        from pipeline.fusion import _render_batch_prompt, FusionConfig
        from pipeline.glossary.retrieval import retrieve_glossary_candidates

        raw = _make_raw_asr([
            {"id": 5, "cohere": "治安署", "breeze": "資安署", "qwen3": "治安署"},
        ])
        tid = glossary_repo.add_term("資安署", "資安", "zh",
                                      description="資訊安全主管機關", created_by="test")
        glossary_repo.upsert_alias(tid, "治安署", "manual_seed", is_verified=1, created_by="test")
        config = FusionConfig()

        candidates = retrieve_glossary_candidates(
            ["治安署"],
            glossary_repo, "資安", "zh", top_k=config.top_k
        )
        system_text, user_text = _render_batch_prompt(
            main_segments=raw.segments,
            context_before=None,
            context_after=None,
            candidates=candidates,
        )
        # system prompt 應包含核心指令關鍵字
        assert "corrected_text" in system_text
        # user prompt 應含詞庫條目
        assert "資安署" in user_text
        # user prompt 應含 segment_id
        assert "5" in user_text
        # user prompt 應含 engine 名稱
        assert "cohere" in user_text


# ── 批次大小自動縮小測試 ──────────────────────────────────────────────────────


class TestBatchSizing:
    def test_batch_shrinks_when_prompt_exceeds_limit(
        self, glossary_repo: GlossaryRepo, job_repo: JobRepo
    ) -> None:
        """max_prompt_bytes 極小時批次自動縮小至 1 段（仍能執行）。"""
        from pipeline.fusion import fuse_raw_asr, FusionConfig

        raw = _make_raw_asr([
            {"id": 1, "cohere": "文字1", "breeze": "文字1", "qwen3": "文字1"},
            {"id": 2, "cohere": "文字2", "breeze": "文字2", "qwen3": "文字2"},
        ])
        # 每段各自需要一次呼叫（批次縮至 1）
        resp1 = _valid_response([1])
        resp2 = _valid_response([2])
        # max_prompt_bytes 設很小，強迫批次縮小
        provider = FakeProvider([resp1, resp2], max_prompt_bytes=500)
        job_id = str(uuid.uuid4())
        job_repo.create_job(job_id, "test.m4a")

        result = fuse_raw_asr(
            raw, provider, glossary_repo, job_repo, job_id, "資安", "zh",
            config=FusionConfig(batch_size=10)
        )
        # 兩個段落都應有結果
        assert len(result.segment_results) == 2
        texts = result.fused_texts()
        assert 1 in texts
        assert 2 in texts

    def test_all_engines_failed_segment_is_skipped(
        self, glossary_repo: GlossaryRepo, job_repo: JobRepo
    ) -> None:
        """所有 Engine 皆失敗的 Segment 被跳過（不出現在結果中）。"""
        from pipeline.fusion import fuse_raw_asr

        raw = _make_raw_asr([
            {"id": 1, "cohere": "正常文字", "breeze": "正常文字", "qwen3": "正常文字"},
            {"id": 2, "cohere": None, "breeze": None, "qwen3": None},  # 全部失敗
        ])
        # 只有 segment 1 在批次中
        response = _valid_response([1])
        provider = FakeProvider([response])
        job_id = str(uuid.uuid4())
        job_repo.create_job(job_id, "test.m4a")

        result = fuse_raw_asr(raw, provider, glossary_repo, job_repo, job_id, "資安", "zh")
        segment_ids = [sr.segment_id for sr in result.segment_results]
        assert 1 in segment_ids
        assert 2 not in segment_ids


# ── 持久化測試 ────────────────────────────────────────────────────────────────


class TestPersistence:
    def test_llm_corrected_text_saved(
        self, glossary_repo: GlossaryRepo, job_repo: JobRepo
    ) -> None:
        """融合完成後，transcription_jobs.llm_corrected_text 含校正文字。"""
        from pipeline.fusion import fuse_raw_asr

        raw = _make_raw_asr([
            {"id": 1, "cohere": "文字1", "breeze": "文字1", "qwen3": "文字1"},
        ])
        response = _valid_response([1])
        provider = FakeProvider([response])
        job_id = str(uuid.uuid4())
        job_repo.create_job(job_id, "test.m4a")

        fuse_raw_asr(raw, provider, glossary_repo, job_repo, job_id, "資安", "zh")

        job = job_repo.get_job(job_id)
        assert job is not None
        assert job["llm_corrected_text"] is not None
        saved = json.loads(job["llm_corrected_text"])
        assert "1" in saved
        assert saved["1"] == "校正文字 1"

    def test_correction_logs_saved_for_applied_corrections(
        self, glossary_repo: GlossaryRepo, job_repo: JobRepo, tmp_jobs_url: str
    ) -> None:
        """applied_correction 寫入 correction_logs 資料表。"""
        from pipeline.fusion import fuse_raw_asr

        tid = glossary_repo.add_term("資安署", "資安", "zh", created_by="test")
        glossary_repo.upsert_alias(tid, "治安署", "manual_seed", is_verified=1, created_by="test")
        raw = _make_raw_asr([
            {"id": 1, "cohere": "治安署的業務", "breeze": "治安署的業務", "qwen3": "治安署業務"},
        ])
        response = json.dumps({"segments": [{
            "segment_id": 1,
            "corrected_text": "資安署的業務",
            "applied_corrections": [{
                "term_id": tid,
                "wrong_span": "治安署",
                "canonical_term": "資安署",
                "confidence": 0.95,
                "reason": "音韻相似",
            }],
        }]}, ensure_ascii=False)
        provider = FakeProvider([response])
        job_id = str(uuid.uuid4())
        job_repo.create_job(job_id, "test.m4a")

        fuse_raw_asr(raw, provider, glossary_repo, job_repo, job_id, "資安", "zh")

        # 直接查 correction_logs
        import sqlite3 as _sqlite3
        db_path = tmp_jobs_url.replace("sqlite:///", "")
        conn = _sqlite3.connect(db_path)
        rows = conn.execute(
            "SELECT * FROM correction_logs WHERE job_id=?", (job_id,)
        ).fetchall()
        conn.close()
        assert len(rows) == 1
        # 確認 correction_source
        col_names = [
            d[1] for d in _sqlite3.connect(db_path).execute(
                "PRAGMA table_info(correction_logs)"
            ).fetchall()
        ]
        log = dict(zip(col_names, rows[0]))
        assert log["correction_source"] == "llm_auto"
        assert log["wrong_span"] == "治安署"
        assert log["corrected_span"] == "資安署"
        assert log["segment_id"] == 1

    def test_no_persistence_when_job_repo_is_none(
        self, glossary_repo: GlossaryRepo
    ) -> None:
        """job_repo=None 時不寫入（不拋例外）。"""
        from pipeline.fusion import fuse_raw_asr

        raw = _make_raw_asr([
            {"id": 1, "cohere": "文字", "breeze": "文字", "qwen3": "文字"},
        ])
        response = _valid_response([1])
        provider = FakeProvider([response])

        # 不應拋例外
        result = fuse_raw_asr(raw, provider, glossary_repo, None, None, "資安", "zh")
        assert result.segment_results[0].corrected_text == "校正文字 1"


# ── 非中文語境測試 ────────────────────────────────────────────────────────────


class TestNonChineseLanguage:
    def test_non_zh_skips_glossary(
        self, glossary_repo: GlossaryRepo, job_repo: JobRepo
    ) -> None:
        """language='en' 時不進行詞庫檢索，直接進行純 LLM 融合。"""
        from pipeline.fusion import fuse_raw_asr

        glossary_repo.add_term("資安署", "資安", "zh", created_by="test")
        raw = _make_raw_asr([
            {"id": 1, "cohere": "security dept", "breeze": "security dept", "qwen3": "security dept"},
        ], language="en")
        # LLM 仍然被呼叫（只是沒有詞庫候選）
        response = json.dumps({"segments": [{
            "segment_id": 1,
            "corrected_text": "Security Department",
            "applied_corrections": [],
        }]}, ensure_ascii=False)
        provider = FakeProvider([response])
        job_id = str(uuid.uuid4())
        job_repo.create_job(job_id, "test.m4a")

        result = fuse_raw_asr(raw, provider, glossary_repo, job_repo, job_id, "資安", "en")
        assert result.segment_results[0].corrected_text == "Security Department"
        assert result.segment_results[0].method == "llm"


class EchoProvider:
    """依 prompt 中的主段落 segment_id 回傳合法 JSON（上下文段落不回傳）。"""

    name = "echo"
    locality = "local"

    def __init__(self, max_prompt_bytes: int | None) -> None:
        self.max_prompt_bytes = max_prompt_bytes
        self.batches: list[list[int]] = []

    def complete(self, system: str, user: str, json_schema: dict | None = None) -> str:
        import re

        assert self.max_prompt_bytes is None or len((system + user).encode()) <= self.max_prompt_bytes
        ids = [int(m) for m in re.findall(r"\[段落 segment_id=(\d+)\]:\n\[", user)]
        self.batches.append(ids)
        return _valid_response(ids)


class TestBatchShrinkKeepsEverySegment:
    def test_segments_removed_while_shrinking_are_processed_later(
        self, glossary_repo: GlossaryRepo, job_repo: JobRepo
    ) -> None:
        """批次因位元組上限縮小時，被移出的段落必須在後續批次處理，不得遺失。"""
        from pipeline.fusion import FusionConfig, _render_batch_prompt, fuse_raw_asr

        long = "資安會議討論內容" * 40  # 每段約 1 KB/Engine
        raw = _make_raw_asr(
            [{"id": i, "cohere": long, "breeze": long, "qwen3": long} for i in range(1, 7)]
        )
        segs = raw.segments
        one = len("".join(_render_batch_prompt(segs[:1], None, None, [])).encode())
        two = len("".join(_render_batch_prompt(segs[1:3], segs[0], segs[3], [])).encode())
        margin = FusionConfig().safety_margin_bytes
        provider = EchoProvider(max_prompt_bytes=two + margin + (one // 4))

        result = fuse_raw_asr(
            raw, provider, glossary_repo, job_repo, None, "資安", "zh",
            config=FusionConfig(batch_size=10),
        )
        got = sorted(r.segment_id for r in result.segment_results)
        assert got == [1, 2, 3, 4, 5, 6]
        assert all(r.method == "llm" for r in result.segment_results)
        assert len(provider.batches) > 1
        assert sorted(i for b in provider.batches for i in b) == [1, 2, 3, 4, 5, 6]
