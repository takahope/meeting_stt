"""
軌道 A 自動回寫模組（Ticket 12）。

讀取 ``FusionResult`` 中的 ``AppliedCorrection`` 清單，
依信心度與音韻相似度門檻將誤聽別名寫入詞庫，
並累計命中次數、達三次自動升格為已驗證別名。

反目標（spec §3）：
- 不建立新標準詞（``term_id=None`` 的校正僅列入「建議新詞」報告）。
- 不在共用庫寫入任何逐字稿內容（上下文、理由、Segment ID）。
- 不降級已驗證別名（``is_verified=1 → 0`` 不發生）。
- 不更改 ``manual_seed`` / ``human_diff`` 來源別名的 ``source`` 欄位。
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from pipeline.glossary.phonetic import to_syllables
from pipeline.glossary.retrieval import compute_phonetic_similarity

if TYPE_CHECKING:
    from pipeline.fusion import FusionResult
    from pipeline.glossary.repo import GlossaryAlias, GlossaryRepo, GlossaryTerm

# ── 常數 ──────────────────────────────────────────────────────────────────

# 不可回寫的別名來源（人工或人工 diff）
_PROTECTED_SOURCES: frozenset[str] = frozenset({"manual_seed", "human_diff"})

# 誤聽詞最大允許字元長度（超過表示可能是段落，不是術語）
_MAX_WRONG_SPAN_LEN: int = 12

# 自動升格門檻：累計出現次數
_PROMOTE_AT: int = 3


# ── 資料結構 ─────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class AliasWriteResult:
    """單筆別名回寫結果。

    Attributes:
        alias_text:    被寫入的別名文字（wrong_span）。
        canonical_term: 對應標準詞。
        term_id:       詞條 id。
        action:        ``'new'``（首次插入）、``'incremented'``（次數累加）
                       或 ``'promoted'``（已升格為已驗證）。
        occurrence_count: 寫入後的累計出現次數。
        is_verified:   寫入後的驗證狀態（0 或 1）。
    """

    alias_text: str
    canonical_term: str
    term_id: int
    action: str  # "new" | "incremented" | "promoted"
    occurrence_count: int
    is_verified: int


@dataclass(frozen=True)
class RejectedCorrection:
    """被跳過的校正記錄。

    Attributes:
        wrong_span:    原誤聽詞。
        canonical_term: 目標標準詞。
        term_id:       詞條 id（無詞條時為 None）。
        reason:        跳過原因（人類可讀，繁中）。
    """

    wrong_span: str
    canonical_term: str
    term_id: int | None
    reason: str


@dataclass
class TrackAReport:
    """軌道 A 回寫報告。

    Attributes:
        accepted:          成功回寫的別名清單。
        rejected:          被跳過的校正清單（含原因）。
        proposed_new_terms: ``term_id=None`` 的校正建議（僅供報告，不寫庫）。
    """

    accepted: list[AliasWriteResult] = field(default_factory=list)
    rejected: list[RejectedCorrection] = field(default_factory=list)
    proposed_new_terms: list[str] = field(default_factory=list)


# ── 輔助函式 ──────────────────────────────────────────────────────────────


def _is_cjk_char(ch: str) -> bool:
    """判斷單一字元是否為 CJK 統一表意文字。"""
    cp = ord(ch)
    return (
        0x4E00 <= cp <= 0x9FFF
        or 0x3400 <= cp <= 0x4DBF
        or 0x20000 <= cp <= 0x2A6DF
        or 0xF900 <= cp <= 0xFAFF
    )


def _is_punctuation_or_whitespace(text: str) -> bool:
    """判斷字串是否全為標點或空白（不含任何字母、數字或 CJK）。"""
    for ch in text:
        cat = unicodedata.category(ch)
        if cat[0] in ("L", "N") or _is_cjk_char(ch):
            return False
    return True


def _is_single_cjk(text: str) -> bool:
    """判斷字串是否恰為一個 CJK 字元。"""
    stripped = text.strip()
    return len(stripped) == 1 and _is_cjk_char(stripped)


# ── 主函式 ────────────────────────────────────────────────────────────────


def apply_track_a(
    fusion_result: "FusionResult",
    glossary_repo: "GlossaryRepo",
    domain_tag: str,
    language: str,
    created_by: str,
    *,
    min_confidence: float = 0.85,
    min_phonetic_similarity: float = 0.75,
) -> TrackAReport:
    """解析融合結果，依門檻回寫誤聽別名至詞庫（軌道 A）。

    對每筆 ``AppliedCorrection``：
    1. ``term_id=None`` → 列入 ``proposed_new_terms``，不寫庫。
    2. 詞條不存在、非 active、或不屬於指定領域／語言 → rejected。
    3. ``confidence < min_confidence`` → rejected。
    4. ``wrong_span == canonical_term`` → rejected（無需回寫）。
    5. ``wrong_span`` 為空白／標點 → rejected。
    6. ``len(wrong_span) > 12`` → rejected（過長，可能是段落）。
    7. ``wrong_span`` 為單一 CJK 字元 → rejected（護欄）。
    8. 音節拼音相似度 < min_phonetic_similarity → rejected。
    9. 別名已以 ``manual_seed`` 或 ``human_diff`` 存在 → rejected（不改來源）。
    10. 通過以上所有條件 → upsert 別名、累計 hit_count。

    Args:
        fusion_result:          融合結果（含所有 Segment 的校正）。
        glossary_repo:          詞庫 Repository。
        domain_tag:             此次任務的領域標籤。
        language:               此次任務的語言代碼。
        created_by:             建立者帳號（寫入 ``created_by`` 欄位）。
        min_confidence:         信心度最低門檻（預設 0.85）。
        min_phonetic_similarity: 音節拼音相似度最低門檻（預設 0.75）。

    Returns:
        TrackAReport — 含接受、拒絕與建議新詞三個清單。
    """
    report = TrackAReport()

    for seg_result in fusion_result.segment_results:
        for corr in seg_result.applied_corrections:
            _process_correction(
                corr,
                glossary_repo=glossary_repo,
                domain_tag=domain_tag,
                language=language,
                created_by=created_by,
                min_confidence=min_confidence,
                min_phonetic_similarity=min_phonetic_similarity,
                report=report,
            )

    return report


def _process_correction(
    corr: "object",  # AppliedCorrection
    *,
    glossary_repo: "GlossaryRepo",
    domain_tag: str,
    language: str,
    created_by: str,
    min_confidence: float,
    min_phonetic_similarity: float,
    report: TrackAReport,
) -> None:
    """處理單筆 AppliedCorrection，更新 report。"""
    from pipeline.glossary.phonetic import to_syllables as _to_syl  # 確保懶載入

    wrong_span: str = corr.wrong_span
    canonical: str = corr.canonical_term
    term_id: int | None = corr.term_id
    confidence: float = corr.confidence

    # 步驟 1：無 term_id → 建議新詞
    if term_id is None:
        if canonical and canonical not in report.proposed_new_terms:
            report.proposed_new_terms.append(canonical)
        return

    # 步驟 2：驗證詞條存在、active、領域與語言匹配
    term: "GlossaryTerm | None" = glossary_repo.get_term(term_id)
    if term is None:
        report.rejected.append(
            RejectedCorrection(wrong_span, canonical, term_id, "詞條不存在")
        )
        return
    if term.status != "active":
        report.rejected.append(
            RejectedCorrection(
                wrong_span, canonical, term_id,
                f"詞條狀態非 active（{term.status}）"
            )
        )
        return
    if term.domain_tag != domain_tag:
        report.rejected.append(
            RejectedCorrection(
                wrong_span, canonical, term_id,
                f"領域不符（詞條 {term.domain_tag}，任務 {domain_tag}）"
            )
        )
        return
    if term.language != language:
        report.rejected.append(
            RejectedCorrection(
                wrong_span, canonical, term_id,
                f"語言不符（詞條 {term.language}，任務 {language}）"
            )
        )
        return

    # 步驟 3：信心度門檻
    if confidence < min_confidence:
        report.rejected.append(
            RejectedCorrection(
                wrong_span, canonical, term_id,
                f"信心度不足（{confidence:.3f} < {min_confidence}）"
            )
        )
        return

    # 步驟 4：wrong_span == canonical → 無需回寫
    if wrong_span == canonical:
        report.rejected.append(
            RejectedCorrection(
                wrong_span, canonical, term_id, "wrong_span 與標準詞相同，無需回寫"
            )
        )
        return

    # 步驟 5：空白或純標點
    if not wrong_span or not wrong_span.strip() or _is_punctuation_or_whitespace(wrong_span):
        report.rejected.append(
            RejectedCorrection(wrong_span, canonical, term_id, "wrong_span 為空白或純標點")
        )
        return

    # 步驟 6：長度超過 12
    if len(wrong_span) > _MAX_WRONG_SPAN_LEN:
        report.rejected.append(
            RejectedCorrection(
                wrong_span, canonical, term_id,
                f"wrong_span 長度超過 {_MAX_WRONG_SPAN_LEN}（{len(wrong_span)}）"
            )
        )
        return

    # 步驟 7：單一 CJK 字元護欄
    if _is_single_cjk(wrong_span):
        report.rejected.append(
            RejectedCorrection(wrong_span, canonical, term_id, "wrong_span 為單一 CJK 字元")
        )
        return

    # 步驟 8：音節拼音相似度
    phon_sim = compute_phonetic_similarity(wrong_span, canonical)
    if phon_sim < min_phonetic_similarity:
        report.rejected.append(
            RejectedCorrection(
                wrong_span, canonical, term_id,
                f"音節拼音相似度不足（{phon_sim:.3f} < {min_phonetic_similarity}）"
            )
        )
        return

    # 步驟 9：檢查既有別名來源
    existing: "GlossaryAlias | None" = glossary_repo.get_alias(term_id, wrong_span)
    if existing is not None and existing.source in _PROTECTED_SOURCES:
        report.rejected.append(
            RejectedCorrection(
                wrong_span, canonical, term_id,
                f"別名已以 {existing.source} 來源存在，不更改"
            )
        )
        return

    # 步驟 10：計算 alias_pinyin（使用音節序列 join）
    alias_syl = to_syllables(wrong_span)
    alias_pinyin = "".join(alias_syl)

    if existing is None:
        # 首次插入
        glossary_repo.upsert_alias(
            term_id,
            wrong_span,
            "llm_auto",
            alias_pinyin=alias_pinyin,
            confidence_score=confidence,
            is_verified=0,
            created_by=created_by,
        )
        # 讀回確認
        updated = glossary_repo.get_alias(term_id, wrong_span)
        occ = updated.occurrence_count if updated else 1
        verified = updated.is_verified if updated else 0
        action = "new"
    else:
        # 重複出現：累加並自動升格
        was_verified = existing.is_verified
        glossary_repo.increment_alias_occurrence(existing.id)
        # 讀回確認新狀態
        updated = glossary_repo.get_alias(term_id, wrong_span)
        occ = updated.occurrence_count if updated else existing.occurrence_count + 1
        verified = updated.is_verified if updated else was_verified
        if verified == 1 and was_verified == 0:
            action = "promoted"
        else:
            action = "incremented"

    # 詞條命中次數 +1
    glossary_repo.increment_hit_count(term_id)

    report.accepted.append(
        AliasWriteResult(
            alias_text=wrong_span,
            canonical_term=canonical,
            term_id=term_id,
            action=action,
            occurrence_count=occ,
            is_verified=verified,
        )
    )
