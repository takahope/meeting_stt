"""
軌道 B 人工回寫模組（Ticket 14）。

解析人工修改後的 ``_transcript.md``，依 Segment 對齊 LLM 校正稿做 diff，
過濾長度（>12 字）與贅詞，寫入已驗證別名或新增 candidate 標準詞，
priority_weight+0.5。

反目標（spec §3）：
- 共用詞庫絕不寫入任何逐字稿內容（上下文片段不超過 12 字）。
- 不降級已驗證別名。
- > 12 字的改寫與純贅詞修改不寫入詞庫。
"""

from __future__ import annotations

import difflib
import json
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from pipeline.glossary.phonetic import to_pinyin, to_syllables
from pipeline.glossary.retrieval import compute_phonetic_similarity

if TYPE_CHECKING:
    from pipeline.glossary.repo import GlossaryRepo, JobRepo

# ── 常數 ──────────────────────────────────────────────────────────────────

# 逐字稿中嵌入 job ID 的 HTML 注釋格式
_JOB_COMMENT_RE = re.compile(r"<!--\s*meeting-job:\s*([0-9a-f-]+)\s*-->", re.IGNORECASE)

# 逐字稿段落標題的正則式
# 格式：**[HH:MM:SS,mmm - HH:MM:SS,mmm] [顯示名稱]**
_PARAGRAPH_HEADER_RE = re.compile(
    r"^\*\*\[[\d:,]+ - [\d:,]+\] \[.+?\]\*\*$"
)

# 修改字元數上限（超過此值跳過，僅存入 human_final_text）
_MAX_SPAN_LEN: int = 12

# 常見贅詞清單（過濾：整個 wrong_span 或 corrected_span 是贅詞組合）
_FILLER_WORDS: frozenset[str] = frozenset({
    "嗯", "啊", "呃", "唔", "喔", "哦", "哇", "哈",
    "那個", "那", "就是", "就是說", "然後", "然後呢",
    "對不對", "對", "是", "是嗎", "嗯嗯", "啊啊",
    "就", "然後就", "那就是", "所以說",
})

# 音韻相似度最低門檻（情況二：潛在新專有名詞）
_MIN_PHONETIC_SIM_NEW_TERM: float = 0.65

# 新建 candidate 詞條時 priority_weight 增量
_NEW_TERM_PRIORITY_BUMP: float = 0.5


# ── 資料結構 ─────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class AliasResult:
    """單筆別名回寫結果。"""

    alias_text: str
    canonical_term: str
    term_id: int
    action: str          # "added" | "verified" | "upserted"
    is_new_term: bool    # True → 本次新建詞條


@dataclass(frozen=True)
class SkippedChange:
    """被過濾跳過的改寫記錄。"""

    wrong_span: str
    corrected_span: str
    reason: str


@dataclass
class LearnReport:
    """軌道 B 回寫報告。"""

    job_id: str
    transcript_path: str
    added_aliases: list[AliasResult] = field(default_factory=list)
    new_terms: list[str] = field(default_factory=list)
    skipped: list[SkippedChange] = field(default_factory=list)
    exit_code: int = 0

    def to_json(self) -> dict[str, Any]:
        """序列化為 JSON 可用字典（供 --json 輸出）。"""
        return {
            "job_id": self.job_id,
            "transcript_path": self.transcript_path,
            "added_aliases": [
                {
                    "alias_text": a.alias_text,
                    "canonical_term": a.canonical_term,
                    "term_id": a.term_id,
                    "action": a.action,
                    "is_new_term": a.is_new_term,
                }
                for a in self.added_aliases
            ],
            "new_terms": self.new_terms,
            "skipped": [
                {
                    "wrong_span": s.wrong_span,
                    "corrected_span": s.corrected_span,
                    "reason": s.reason,
                }
                for s in self.skipped
            ],
            "exit_code": self.exit_code,
        }


# ── 逐字稿解析 ────────────────────────────────────────────────────────────


def extract_job_id_from_transcript(text: str) -> str | None:
    """從逐字稿文字中提取 HTML 注釋裡的 job ID。

    Args:
        text: ``_transcript.md`` 完整文字。

    Returns:
        UUID 字串，或 None（若無注釋）。
    """
    m = _JOB_COMMENT_RE.search(text)
    return m.group(1) if m else None


def parse_transcript_paragraphs(text: str) -> list[str]:
    """解析逐字稿，回傳純文字段落清單（已去除標題行）。

    格式：
    ``**[HH:MM:SS,mmm - HH:MM:SS,mmm] [說話者]**``
    ``文字內容``

    Args:
        text: ``_transcript.md`` 完整文字（含或不含 HTML 注釋首行）。

    Returns:
        段落文字清單，每項為一個段落的純文字（已 strip）。
    """
    paragraphs: list[str] = []
    current_lines: list[str] = []

    for line in text.splitlines():
        line_stripped = line.strip()
        # 跳過 HTML 注釋行
        if line_stripped.startswith("<!--") and "-->" in line_stripped:
            continue
        if _PARAGRAPH_HEADER_RE.match(line_stripped):
            # 儲存前一個段落
            if current_lines:
                para_text = " ".join(current_lines).strip()
                if para_text:
                    paragraphs.append(para_text)
            current_lines = []
        elif line_stripped:
            current_lines.append(line_stripped)

    # 最後一個段落
    if current_lines:
        para_text = " ".join(current_lines).strip()
        if para_text:
            paragraphs.append(para_text)

    return paragraphs


# ── Diff 與過濾 ───────────────────────────────────────────────────────────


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


def _contains_filler_word(text: str) -> bool:
    """判斷文字是否（整體上）為贅詞修改。

    策略：若 wrong_span strip 後完全符合任一贅詞、或 corrected_span 為空
    （即刪除贅詞），則視為贅詞修改。
    """
    stripped = text.strip()
    return stripped in _FILLER_WORDS


def _is_opencc_variant(wrong: str, corrected: str) -> bool:
    """粗略判斷是否為 OpenCC 繁簡轉換的變體。

    策略：嘗試 opencc 轉換 wrong；若結果等於 corrected 則跳過。
    若 opencc 不可用，回傳 False（不跳過）。
    """
    if len(wrong) != len(corrected):
        return False
    try:
        import opencc  # type: ignore[import]
        converter = opencc.OpenCC("s2twp")
        return converter.convert(wrong) == corrected
    except Exception:
        return False


def _has_english_or_number(text: str) -> bool:
    """判斷文字是否包含英文字母或數字。"""
    return any(c.isalpha() and c.isascii() or c.isdigit() for c in text)


def extract_diff_pairs(
    llm_text: str,
    edited_text: str,
) -> list[tuple[str, str]]:
    """以 difflib 計算字元級 diff，擷取 replace 區段配對。

    只回傳 ``replace`` opcode 的 (wrong_span, corrected_span)；
    ``insert`` / ``delete`` / ``equal`` 均略去。

    Args:
        llm_text:    LLM 校正稿（原始）。
        edited_text: 人工修改後稿。

    Returns:
        ``(wrong_span, corrected_span)`` 配對清單。
    """
    matcher = difflib.SequenceMatcher(None, llm_text, edited_text, autojunk=False)
    pairs: list[tuple[str, str]] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "replace":
            wrong = llm_text[i1:i2]
            corrected = edited_text[j1:j2]
            pairs.append((wrong, corrected))
    return pairs


# ── 核心回寫邏輯 ─────────────────────────────────────────────────────────


def _filter_pair(
    wrong: str,
    corrected: str,
    report: LearnReport,
) -> bool:
    """套用過濾規則，回傳 True 表示應跳過（已加入 report.skipped）。"""
    # 規則 1：純空白或標點
    if _is_punctuation_or_whitespace(wrong) or _is_punctuation_or_whitespace(corrected):
        report.skipped.append(SkippedChange(wrong, corrected, "純標點或空白變更"))
        return True

    # 規則 2：長度超過上限
    if len(corrected) > _MAX_SPAN_LEN:
        report.skipped.append(SkippedChange(wrong, corrected, f"改寫超過 {_MAX_SPAN_LEN} 字（{len(corrected)}）"))
        return True

    # 規則 3：贅詞修改（wrong 為贅詞，或刪除贅詞）
    if _contains_filler_word(wrong) or (not corrected.strip() and _contains_filler_word(wrong)):
        report.skipped.append(SkippedChange(wrong, corrected, "贅詞修改"))
        return True

    # 規則 4：OpenCC 繁簡變體
    if _is_opencc_variant(wrong, corrected):
        report.skipped.append(SkippedChange(wrong, corrected, "OpenCC 繁簡轉換變體"))
        return True

    # 規則 5：wrong 為空
    if not wrong.strip():
        report.skipped.append(SkippedChange(wrong, corrected, "wrong_span 為空"))
        return True

    return False


def _process_pair(
    wrong: str,
    corrected: str,
    llm_text: str,
    segment_id: int,
    domain: str,
    language: str,
    created_by: str,
    glossary_repo: "GlossaryRepo",
    job_repo: "JobRepo",
    job_id: str,
    report: LearnReport,
) -> None:
    """處理單筆通過過濾的 (wrong, corrected) 配對，執行詞庫回寫。"""

    # 計算 context_snippet（前後各 15 字，不超過 12 字片段）
    idx = llm_text.find(wrong)
    if idx >= 0:
        ctx_start = max(0, idx - 15)
        ctx_end = min(len(llm_text), idx + len(wrong) + 15)
        context_snippet = llm_text[ctx_start:ctx_end]
        # 確保 context_snippet 不超過 12 字（spec §12.5）
        if len(context_snippet) > 12:
            context_snippet = context_snippet[:12]
    else:
        context_snippet = ""

    # 情況一：corrected 已存在於詞庫 canonical_term
    existing_term = glossary_repo.get_term_by_canonical(corrected, domain, language)
    is_new_term = False

    if existing_term is not None:
        term_id = existing_term.id
        # upsert alias with is_verified=1, source='human_diff'
        alias_pinyin = "".join(to_syllables(wrong))
        glossary_repo.upsert_alias(
            term_id,
            wrong,
            "human_diff",
            alias_pinyin=alias_pinyin,
            confidence_score=1.0,
            is_verified=1,
            created_by=created_by,
        )
        # 命中次數 +1，priority_weight +0.5
        glossary_repo.increment_hit_count(term_id)
        glossary_repo.bump_priority_weight(term_id, _NEW_TERM_PRIORITY_BUMP)
        action = "verified"

    else:
        # 情況二：潛在新專有名詞
        # 判斷條件：包含英文縮寫/數字，或拼音相似度 >= 0.65
        is_candidate = (
            _has_english_or_number(corrected)
            or compute_phonetic_similarity(wrong, corrected) >= _MIN_PHONETIC_SIM_NEW_TERM
        )
        if not is_candidate:
            report.skipped.append(SkippedChange(wrong, corrected, "非同音/近音改寫，拼音相似度不足"))
            return

        # 建立新詞條（status='candidate'）
        corrected_pinyin = to_pinyin(corrected)
        term_id = glossary_repo.add_term(
            corrected,
            domain,
            language,
            phonetic_pinyin=corrected_pinyin,
            description="",
            priority_weight=1.0 + _NEW_TERM_PRIORITY_BUMP,
            status="candidate",
            created_by=created_by,
        )
        is_new_term = True
        report.new_terms.append(corrected)

        # 建立已驗證別名
        alias_pinyin = "".join(to_syllables(wrong))
        glossary_repo.upsert_alias(
            term_id,
            wrong,
            "human_diff",
            alias_pinyin=alias_pinyin,
            confidence_score=1.0,
            is_verified=1,
            created_by=created_by,
        )
        action = "added"

    # 記錄 correction_log（本機 DB）
    try:
        job_repo.add_correction_log(
            job_id=job_id,
            segment_id=segment_id,
            term_id=term_id,
            wrong_span=wrong,
            corrected_span=corrected,
            context_snippet=context_snippet,
            correction_source="human_diff",
            confidence=1.0,
            engine_votes={},
        )
    except Exception:
        pass

    report.added_aliases.append(
        AliasResult(
            alias_text=wrong,
            canonical_term=corrected,
            term_id=term_id,
            action=action,
            is_new_term=is_new_term,
        )
    )


# ── 主函式 ────────────────────────────────────────────────────────────────


def run_learn(
    transcript_path: str | Path,
    glossary_repo: "GlossaryRepo",
    job_repo: "JobRepo",
    *,
    domain: str = "general",
    language: str = "zh",
    created_by: str = "system",
    job_id: str | None = None,
) -> LearnReport:
    """執行軌道 B 人工回寫，回傳 LearnReport。

    流程：
    1. 讀取並解析逐字稿，提取 job ID（除非 job_id 已明確傳入）。
    2. 從 job_repo 取得 LLM 校正稿（``llm_corrected_text``）。
    3. 拼接 LLM Segment 文字 vs 逐字稿文字，做字元級 diff。
    4. 過濾後寫入詞庫，記錄 correction_log，更新 human_final_text。

    Args:
        transcript_path: ``_transcript.md`` 路徑。
        glossary_repo:   共用詞庫 Repository。
        job_repo:        本機任務 Repository。
        domain:          領域標籤（預設 ``'general'``）。
        language:        語言（預設 ``'zh'``）。
        created_by:      建立者帳號。
        job_id:          明確指定 job ID（若 None 則從逐字稿提取）。

    Returns:
        LearnReport — 包含回寫結果與跳過記錄。

    Raises:
        ValueError: job ID 找不到，或對應 LLM 校正稿為空。
    """
    transcript_path = Path(transcript_path)
    text = transcript_path.read_text(encoding="utf-8")

    # 步驟 1：取得 job ID
    effective_job_id = job_id or extract_job_id_from_transcript(text)

    # 若注釋不存在，嘗試以路徑查找
    job_record: dict | None = None
    if effective_job_id is None:
        job_record = job_repo.find_job_by_transcript(str(transcript_path.resolve()))
        if job_record is not None:
            effective_job_id = job_record["job_id"]

    if effective_job_id is None:
        raise ValueError(
            f"無法從逐字稿找到 job ID，請使用 --job-id 明確指定：{transcript_path}"
        )

    report = LearnReport(
        job_id=effective_job_id,
        transcript_path=str(transcript_path),
    )

    # 步驟 2：取得 job 記錄與 LLM 校正稿
    if job_record is None:
        job_record = job_repo.get_job(effective_job_id)

    if job_record is None:
        raise ValueError(f"任務不存在：{effective_job_id}")

    llm_corrected_raw: str | None = job_record.get("llm_corrected_text")
    if not llm_corrected_raw:
        raise ValueError(f"任務 {effective_job_id} 無 LLM 校正稿（llm_corrected_text 為空）")

    llm_texts: dict[str, str] = json.loads(llm_corrected_raw)
    if not llm_texts:
        raise ValueError(f"任務 {effective_job_id} 的 llm_corrected_text 解析後為空")

    # 步驟 3：解析逐字稿段落，拼接文字
    edited_paragraphs = parse_transcript_paragraphs(text)
    edited_concat = " ".join(edited_paragraphs)

    # 依 segment_id 升序拼接 LLM 文字
    ordered_segments = sorted(llm_texts.items(), key=lambda kv: int(kv[0]))
    llm_concat = " ".join(v for _, v in ordered_segments)

    # 步驟 4：字元級 diff
    pairs = extract_diff_pairs(llm_concat, edited_concat)

    # 步驟 5：逐對過濾並回寫
    # 為了屬性 segment_id，使用 llm_concat 偏移量歸戶回對應 segment
    # 建立 segment 偏移量表
    seg_offsets: list[tuple[int, int, str]] = []  # (start_offset, end_offset, seg_id)
    offset = 0
    for seg_id, seg_text in ordered_segments:
        seg_offsets.append((offset, offset + len(seg_text), seg_id))
        offset += len(seg_text) + 1  # +1 for the " " join separator

    def _get_segment_id(wrong: str) -> int:
        """以 wrong_span 在 llm_concat 中的位置歸戶 segment_id。"""
        idx = llm_concat.find(wrong)
        if idx < 0:
            return int(ordered_segments[0][0]) if ordered_segments else 0
        for start, end, seg_id in seg_offsets:
            if start <= idx < end:
                return int(seg_id)
        # 超出範圍時用最後一個
        return int(ordered_segments[-1][0]) if ordered_segments else 0

    for wrong, corrected in pairs:
        if _filter_pair(wrong, corrected, report):
            continue
        seg_id = _get_segment_id(wrong)
        _process_pair(
            wrong,
            corrected,
            llm_concat,
            seg_id,
            domain,
            language,
            created_by,
            glossary_repo,
            job_repo,
            effective_job_id,
            report,
        )

    # 步驟 6：更新 human_final_text
    try:
        job_repo.update_final_text(effective_job_id, text)
    except Exception:
        pass

    return report
