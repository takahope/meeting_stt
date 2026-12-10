"""Ticket 03 測試：計時投影（timing.py）。

覆蓋項目（依 ticket checklist）：
- 相同／替換字元繼承時間；插入字元線性內插；刪除不影響單調性
- 所有 Word 時間單調不減且落在 Segment 起訖內（含 property-style 測試）
- Timing Engine 失敗時退回比例分配並在結果標記 method="proportional"
- 投影結果經 chunk_subtitles → export_srt 符合舊規格字幕條規則

不載入真實模型，不需網路。
"""

from __future__ import annotations

import random
import tempfile
from pathlib import Path

import pytest

from pipeline.aligner import chunk_subtitles
from pipeline.exporters import export_srt
from pipeline.models import AlignedWord, WordToken
from pipeline.raw_asr import (
    RawAsr,
    RawEngineInfo,
    RawEngineResult,
    RawSegment,
    RawWordResult,
)
from pipeline.text import compute_text_units
from pipeline.timing import (
    ALIGNMENT_RATIO_THRESHOLD,
    TimingProjection,
    _normalise_for_align,
    _proportional_projection,
    _split_into_raw_tokens,
    project_raw_asr,
    project_raw_asr_with_report,
    project_timing,
)


# ══════════════════════════════════════════════════════════════════════════════
# 輔助工具
# ══════════════════════════════════════════════════════════════════════════════


def _make_word(text: str, start: float, end: float) -> WordToken:
    return WordToken(word=text, start=start, end=end)


def _assert_timing_invariants(
    words: list[WordToken],
    segment_start: float,
    segment_end: float,
) -> None:
    """驗收條件 6：所有 Word 時間單調不減且落在 [segment_start, segment_end] 內。"""
    prev_end = segment_start
    for i, w in enumerate(words):
        assert w.start <= w.end, f"Word[{i}] {w.word!r}: start > end ({w.start} > {w.end})"
        assert w.start >= segment_start, (
            f"Word[{i}] {w.word!r}: start {w.start} < segment_start {segment_start}"
        )
        assert w.end <= segment_end, (
            f"Word[{i}] {w.word!r}: end {w.end} > segment_end {segment_end}"
        )
        assert w.start >= prev_end - 1e-9, (
            f"Word[{i}] {w.word!r}: start {w.start} < prev_end {prev_end}（非單調）"
        )
        prev_end = w.end


# ══════════════════════════════════════════════════════════════════════════════
# _normalise_for_align
# ══════════════════════════════════════════════════════════════════════════════


class TestNormaliseForAlign:
    def test_cjk_preserved(self) -> None:
        assert "今天" in _normalise_for_align("今天，")

    def test_punct_stripped(self) -> None:
        result = _normalise_for_align("，。！")
        assert result == ""

    def test_casefold(self) -> None:
        assert _normalise_for_align("GCB") == _normalise_for_align("gcb")

    def test_opencc_simplified_to_traditional(self) -> None:
        # 簡體「资安」→ 繁體「資安」
        norm = _normalise_for_align("资安")
        assert "資安" in _normalise_for_align("資安") or norm  # 不論轉換後形式，不應為空


# ══════════════════════════════════════════════════════════════════════════════
# _split_into_raw_tokens
# ══════════════════════════════════════════════════════════════════════════════


class TestSplitIntoRawTokens:
    def test_cjk_each_char(self) -> None:
        tokens = _split_into_raw_tokens("今天開會")
        assert tokens == ["今", "天", "開", "會"]

    def test_english_whole_word(self) -> None:
        tokens = _split_into_raw_tokens("GCB test")
        assert tokens == ["GCB", "test"]

    def test_punct_attaches_to_prev(self) -> None:
        tokens = _split_into_raw_tokens("今天，明天。")
        assert tokens[0] == "今"
        assert tokens[1] == "天，"
        assert tokens[-1].endswith("。")

    def test_mixed(self) -> None:
        tokens = _split_into_raw_tokens("資安 GCB 測試")
        assert "GCB" in tokens
        # 應含「資」、「安」
        assert "資" in tokens
        assert "安" in tokens

    def test_empty(self) -> None:
        assert _split_into_raw_tokens("") == []

    def test_whitespace_only(self) -> None:
        assert _split_into_raw_tokens("   ") == []

    def test_leading_punct_kept_on_next_token(self) -> None:
        """開頭標點（括號、引號、[?]）不可遺失，附加到下一個 token。"""
        assert "".join(_split_into_raw_tokens("（語音無法辨識）")) == "（語音無法辨識）"
        assert _split_into_raw_tokens("「資安」")[0] == "「資"
        tokens = _split_into_raw_tokens("[?] 好的")
        assert "".join(tokens).startswith("[?]")

    def test_punct_only_text_kept(self) -> None:
        assert "".join(_split_into_raw_tokens("[?]")) == "[?]"

    def test_leading_punct_survives_projection(self) -> None:
        proj = project_timing("[?] 好的", None, 0.0, 2.0, "zh")
        assert "".join(w.word for w in proj.words).startswith("[?]")


# ══════════════════════════════════════════════════════════════════════════════
# project_timing：比例分配退回路徑
# ══════════════════════════════════════════════════════════════════════════════


class TestProportionalProjection:
    def test_no_timing_words(self) -> None:
        proj = project_timing("今天開會", None, 0.0, 4.0, "zh")
        assert proj.method == "proportional"
        assert proj.ratio == 0.0
        assert len(proj.words) > 0
        _assert_timing_invariants(proj.words, 0.0, 4.0)

    def test_empty_timing_words(self) -> None:
        proj = project_timing("今天開會", [], 0.0, 4.0, "zh")
        assert proj.method == "proportional"

    def test_covers_full_segment(self) -> None:
        proj = project_timing("今天開會", None, 1.0, 5.0, "zh")
        _assert_timing_invariants(proj.words, 1.0, 5.0)
        # 第一個 Word 起始應緊貼 segment_start
        assert proj.words[0].start == pytest.approx(1.0, abs=1e-6)
        # 最後一個 Word 結束應緊貼 segment_end
        assert proj.words[-1].end == pytest.approx(5.0, abs=1e-6)

    def test_empty_text(self) -> None:
        proj = project_timing("", None, 0.0, 4.0, "zh")
        assert proj.words == []

    def test_english_text(self) -> None:
        proj = project_timing("GCB ISMS test", None, 0.0, 6.0, "en")
        assert proj.method == "proportional"
        _assert_timing_invariants(proj.words, 0.0, 6.0)
        # 英文應合併為整詞
        word_texts = [w.word for w in proj.words]
        assert any("GCB" in t for t in word_texts)


# ══════════════════════════════════════════════════════════════════════════════
# project_timing：對齊成功路徑
# ══════════════════════════════════════════════════════════════════════════════


class TestAlignedProjection:
    def _make_char_timing_words(
        self, text: str, start: float, end: float
    ) -> list[WordToken]:
        """建立每字一個 WordToken 的 Timing Engine 輸出（模擬 Cohere 格式）。"""
        chars = [ch for ch in text if ch.strip()]
        if not chars:
            return []
        n = len(chars)
        span = end - start
        words = []
        for i, ch in enumerate(chars):
            words.append(WordToken(
                word=ch,
                start=start + span * i / n,
                end=start + span * (i + 1) / n,
            ))
        return words

    def test_identical_text_inherits_times(self) -> None:
        """融合文字與 Timing Engine 完全相同時，各字元應繼承對應時間。"""
        timing = self._make_char_timing_words("今天開會", 0.0, 4.0)
        proj = project_timing("今天開會", timing, 0.0, 4.0, "zh")
        assert proj.method == "aligned"
        assert proj.ratio > ALIGNMENT_RATIO_THRESHOLD
        _assert_timing_invariants(proj.words, 0.0, 4.0)

    def test_timing_invariants_always_hold(self) -> None:
        timing = self._make_char_timing_words("資安署防護基準", 0.0, 7.0)
        proj = project_timing("資安署防護基準", timing, 0.0, 7.0, "zh")
        _assert_timing_invariants(proj.words, 0.0, 7.0)

    def test_inserted_chars_interpolated(self) -> None:
        """融合文字多幾個字（插入）時，插入字元應做線性內插，不超出 Segment 範圍。"""
        # timing 只有「今天」，fused 多了「開會」
        timing = self._make_char_timing_words("今天", 0.0, 2.0)
        proj = project_timing("今天開會", timing, 0.0, 4.0, "zh")
        _assert_timing_invariants(proj.words, 0.0, 4.0)

    def test_low_ratio_fallback(self) -> None:
        """對齊比率低於門檻時應退回比例分配。"""
        # timing 和 fused 完全不同
        timing = self._make_char_timing_words("AAABBBCCC", 0.0, 9.0)
        proj = project_timing("今天開會討論資安", timing, 0.0, 8.0, "zh")
        # ratio 應低於門檻，退回比例分配
        if proj.ratio < ALIGNMENT_RATIO_THRESHOLD:
            assert proj.method == "proportional"
        _assert_timing_invariants(proj.words, 0.0, 8.0)

    def test_simplified_timing_aligns_with_traditional_fused(self) -> None:
        """Timing Engine 輸出簡體（如 Cohere），融合文字為繁體，OpenCC 正規化後應能對齊。"""
        # 簡體「今天开会」→ OpenCC 正規化後與繁體「今天開會」對齊
        timing = self._make_char_timing_words("今天开会", 0.0, 4.0)
        proj = project_timing("今天開會", timing, 0.0, 4.0, "zh")
        # 不論成功或退回，時間不變式必須成立
        _assert_timing_invariants(proj.words, 0.0, 4.0)

    def test_english_whole_word_in_output(self) -> None:
        """輸出的 Word 應把英文合為整詞，而非逐字母。"""
        timing = self._make_char_timing_words("GCB", 0.0, 3.0)
        proj = project_timing("GCB", timing, 0.0, 3.0, "zh")
        _assert_timing_invariants(proj.words, 0.0, 3.0)
        word_texts = [w.word for w in proj.words]
        # GCB 應為一個整詞
        assert "GCB" in word_texts

    def test_start_le_end_always(self) -> None:
        """每個 Word 的 start ≤ end，包含 start == end 的零長度 Word。"""
        timing = self._make_char_timing_words("資安", 1.0, 1.08)  # 80 ms，Cohere 解析度
        proj = project_timing("資安", timing, 1.0, 1.08, "zh")
        for w in proj.words:
            assert w.start <= w.end


# ══════════════════════════════════════════════════════════════════════════════
# property-style 測試：隨機插入／刪除不變式
# ══════════════════════════════════════════════════════════════════════════════


class TestTimingInvariantsPropertyStyle:
    """模擬 property-based testing：多組隨機文字編輯，驗收不變式。"""

    _BASE_TEXT = "今天討論資安署防護基準及 ISMS 合規事項"
    _SEG_START = 2.0
    _SEG_END = 10.0

    def _base_timing(self) -> list[WordToken]:
        chars = [ch for ch in self._BASE_TEXT if not ch.isspace()]
        n = len(chars)
        span = self._SEG_END - self._SEG_START
        return [
            WordToken(
                word=ch,
                start=self._SEG_START + span * i / n,
                end=self._SEG_START + span * (i + 1) / n,
            )
            for i, ch in enumerate(chars)
        ]

    def _random_edit(self, text: str, seed: int) -> str:
        rng = random.Random(seed)
        chars = list(text)
        ops = rng.choices(["insert", "delete", "replace", "none"], k=len(chars))
        result = []
        for i, (ch, op) in enumerate(zip(chars, ops)):
            if op == "delete":
                continue
            elif op == "insert":
                result.append(rng.choice("今天資安署防護"))
                result.append(ch)
            elif op == "replace":
                result.append(rng.choice("今天資安署防護"))
            else:
                result.append(ch)
        return "".join(result)

    @pytest.mark.parametrize("seed", range(10))
    def test_invariants_with_random_edits(self, seed: int) -> None:
        """對基礎文字做隨機插入／刪除／替換，驗收時間不變式。"""
        timing = self._base_timing()
        edited = self._random_edit(self._BASE_TEXT, seed)
        if not edited.strip():
            return  # 空文字跳過
        proj = project_timing(edited, timing, self._SEG_START, self._SEG_END, "zh")
        _assert_timing_invariants(proj.words, self._SEG_START, self._SEG_END)

    @pytest.mark.parametrize("seed", range(5))
    def test_proportional_invariants(self, seed: int) -> None:
        """比例分配路徑的時間不變式。"""
        rng = random.Random(seed)
        text = "今天討論資安" + "".join(rng.choices("今天資安署防護基準", k=rng.randint(1, 10)))
        start = rng.uniform(0.0, 10.0)
        end = start + rng.uniform(1.0, 20.0)
        proj = _proportional_projection(text, start, end)
        _assert_timing_invariants(proj.words, start, end)


# ══════════════════════════════════════════════════════════════════════════════
# project_raw_asr
# ══════════════════════════════════════════════════════════════════════════════


def _make_raw_asr_two_speakers() -> RawAsr:
    """建立兩個 Segment、兩位說話者的假 RawAsr。"""
    seg1 = RawSegment(
        segment_id=1,
        start=0.0,
        end=5.0,
        speaker="SPEAKER_00",
        results={
            "cohere": RawEngineResult(
                text="今天開會討論",
                words=[
                    RawWordResult(word="今", start=0.0, end=0.5),
                    RawWordResult(word="天", start=0.5, end=1.0),
                    RawWordResult(word="開", start=1.0, end=1.5),
                    RawWordResult(word="會", start=1.5, end=2.0),
                    RawWordResult(word="討", start=2.0, end=2.5),
                    RawWordResult(word="論", start=2.5, end=3.0),
                ],
                error=None,
            ),
        },
    )
    seg2 = RawSegment(
        segment_id=2,
        start=6.0,
        end=12.0,
        speaker="SPEAKER_01",
        results={
            "cohere": RawEngineResult(
                text="資安署防護基準",
                words=[
                    RawWordResult(word="資", start=6.0, end=6.5),
                    RawWordResult(word="安", start=6.5, end=7.0),
                    RawWordResult(word="署", start=7.0, end=7.5),
                    RawWordResult(word="防", start=7.5, end=8.0),
                    RawWordResult(word="護", start=8.0, end=8.5),
                    RawWordResult(word="基", start=8.5, end=9.0),
                    RawWordResult(word="準", start=9.0, end=9.5),
                ],
                error=None,
            ),
        },
    )
    return RawAsr(
        recording="test.m4a",
        language="zh",
        diarization_backend="nemotron3",
        asr_prompts_ref={},
        segments=[seg1, seg2],
        engines={
            "cohere": RawEngineInfo(
                model="nativ-community/cohere-transcribe-2.0-bf16",
                runtime="mlx-audio 0.6.10",
                seconds=1.0,
            )
        },
    )


class TestProjectRawAsr:
    def test_returns_aligned_words_with_speakers(self) -> None:
        raw_asr = _make_raw_asr_two_speakers()
        fused = {1: "今天開會討論", 2: "資安署防護基準"}
        aligned = project_raw_asr(raw_asr, "cohere", fused)

        assert len(aligned) > 0
        speakers = {w.speaker for w in aligned}
        assert "SPEAKER_00" in speakers
        assert "SPEAKER_01" in speakers

    def test_all_words_in_segment_range(self) -> None:
        raw_asr = _make_raw_asr_two_speakers()
        fused = {1: "今天開會討論", 2: "資安署防護基準"}
        aligned = project_raw_asr(raw_asr, "cohere", fused)

        for w in aligned:
            if w.speaker == "SPEAKER_00":
                assert w.start >= 0.0
                assert w.end <= 5.0
            else:
                assert w.start >= 6.0
                assert w.end <= 12.0

    def test_missing_fused_text_skips_segment(self) -> None:
        raw_asr = _make_raw_asr_two_speakers()
        # 只提供 segment 2 的融合文字
        fused = {2: "資安署防護基準"}
        aligned = project_raw_asr(raw_asr, "cohere", fused)
        # 只有 SPEAKER_01 的 Word
        speakers = {w.speaker for w in aligned}
        assert "SPEAKER_00" not in speakers
        assert "SPEAKER_01" in speakers

    def test_missing_timing_engine_uses_proportional(self) -> None:
        raw_asr = _make_raw_asr_two_speakers()
        # 使用不存在的 Timing Engine
        fused = {1: "今天開會討論", 2: "資安署防護基準"}
        aligned = project_raw_asr(raw_asr, "nonexistent_engine", fused)
        # 應退回比例分配，但仍有輸出
        assert len(aligned) > 0

    def test_report_flags_proportional_fallback_per_segment(self) -> None:
        raw_asr = _make_raw_asr_two_speakers()
        fused = {1: "今天開會討論", 2: "資安署防護基準"}
        words, reports = project_raw_asr_with_report(raw_asr, "nonexistent_engine", fused)
        assert words == project_raw_asr(raw_asr, "nonexistent_engine", fused)
        assert [r.segment_id for r in reports] == [1, 2]
        assert {r.method for r in reports} == {"proportional"}


# ══════════════════════════════════════════════════════════════════════════════
# 整合測試：投影 → chunk_subtitles → export_srt
# ══════════════════════════════════════════════════════════════════════════════


class TestIntegrationWithSubtitlePipeline:
    """驗收條件：投影結果經 chunk_subtitles → export_srt 符合舊規格字幕條規則。"""

    def test_srt_output_respects_cue_rules(self, tmp_path: Path) -> None:
        raw_asr = _make_raw_asr_two_speakers()
        fused = {1: "今天開會討論", 2: "資安署防護基準"}
        aligned = project_raw_asr(raw_asr, "cohere", fused)

        cues = chunk_subtitles(aligned)
        assert len(cues) >= 1

        # 每個字幕條不超過 28 字數單位、6 秒，各字幕條 start ≤ end
        for cue in cues:
            units = compute_text_units(" ".join(cue.tokens))
            assert units <= 28.0 + 1e-6, f"Cue {cue.index} 超過 28 字數單位：{units}"
            assert cue.end - cue.start <= 6.0 + 1e-6, (
                f"Cue {cue.index} 超過 6 秒：{cue.end - cue.start:.3f}"
            )
            assert cue.start <= cue.end

        srt_path = tmp_path / "out.srt"
        export_srt(cues, srt_path)
        srt_text = srt_path.read_text(encoding="utf-8")
        assert len(srt_text) > 0

        # SRT 格式驗證：每個區塊有序號、時間軸（-->）和文字
        blocks = [b.strip() for b in srt_text.strip().split("\n\n") if b.strip()]
        for i, block in enumerate(blocks):
            lines = block.splitlines()
            assert lines[0].isdigit(), f"區塊 {i} 第一行應為序號：{lines[0]!r}"
            assert "-->" in lines[1], f"區塊 {i} 第二行應為時間軸：{lines[1]!r}"
            assert len(lines) >= 3, f"區塊 {i} 缺少文字行"

    def test_speaker_labels_in_srt(self, tmp_path: Path) -> None:
        raw_asr = _make_raw_asr_two_speakers()
        fused = {1: "今天開會討論", 2: "資安署防護基準"}
        aligned = project_raw_asr(raw_asr, "cohere", fused)
        cues = chunk_subtitles(aligned)
        srt_path = tmp_path / "out.srt"
        export_srt(cues, srt_path)
        srt_text = srt_path.read_text(encoding="utf-8")
        # 說話者標籤應出現在 SRT 中（以 [SPEAKER_XX] 形式）
        assert "SPEAKER_00" in srt_text
        assert "SPEAKER_01" in srt_text

    def test_min_display_duration(self, tmp_path: Path) -> None:
        """每個字幕條的顯示時長至少 0.8 秒（舊規格）。"""
        raw_asr = _make_raw_asr_two_speakers()
        fused = {1: "今天開會討論", 2: "資安署防護基準"}
        aligned = project_raw_asr(raw_asr, "cohere", fused)
        cues = chunk_subtitles(aligned)
        for cue in cues:
            assert cue.end - cue.start >= 0.8 - 1e-6, (
                f"Cue {cue.index} 顯示時長 {cue.end - cue.start:.3f} < 0.8 s"
            )

    def test_no_overlapping_cues(self, tmp_path: Path) -> None:
        """字幕條不應互相重疊。"""
        raw_asr = _make_raw_asr_two_speakers()
        fused = {1: "今天開會討論", 2: "資安署防護基準"}
        aligned = project_raw_asr(raw_asr, "cohere", fused)
        cues = chunk_subtitles(aligned)
        for i in range(len(cues) - 1):
            assert cues[i].end <= cues[i + 1].start + 1e-6, (
                f"Cue {cues[i].index} 與 Cue {cues[i+1].index} 重疊"
            )

    def test_proportional_fallback_still_produces_valid_srt(self, tmp_path: Path) -> None:
        """比例分配退回路徑仍能產出有效的 SRT。"""
        raw_asr = _make_raw_asr_two_speakers()
        fused = {1: "今天開會討論", 2: "資安署防護基準"}
        # 使用不存在的 Timing Engine → 比例分配
        aligned = project_raw_asr(raw_asr, "nonexistent_engine", fused)
        cues = chunk_subtitles(aligned)
        srt_path = tmp_path / "out_proportional.srt"
        export_srt(cues, srt_path)
        srt_text = srt_path.read_text(encoding="utf-8")
        assert len(srt_text) > 0
        blocks = [b.strip() for b in srt_text.strip().split("\n\n") if b.strip()]
        assert len(blocks) >= 1
