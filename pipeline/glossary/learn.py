"""
軌道 B 人工回寫模組（Ticket 14）與從正確稿學習模組（Ticket 18）。

軌道 B（``run_learn`` / ``run_learn_from_text``）：
  解析人工修改後的 ``_transcript.md``，依 Segment 對齊 LLM 校正稿做 diff，
  過濾長度（>12 字）與贅詞，寫入已驗證別名或新增 candidate 標準詞，
  priority_weight+0.5。

正確稿學習（``run_learn_from_reference``，Ticket 18）：
  讀取 raw_asr.json 的各引擎原始稿，逐引擎與 gold 正確稿做字元 diff，
  只挖「正確寫法是既有詞條」的誤聽別名（先列未驗證），不建新詞條、跳過數字寫法差異，
  以本機觀察紀錄判斷自動升級。正確稿裡本身出現的別名、常見詞、兩字以下、
  詞典不可用一律留待人工 ``verify-alias``（ticket 21）。

反目標（spec §3）：
- 共用詞庫絕不寫入任何逐字稿內容（上下文片段不超過 12 字）。
- 不降級已驗證別名。
- > 12 字的改寫與純贅詞修改不寫入詞庫。
"""

from __future__ import annotations

import difflib
import hashlib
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
# 格式：**[HH:MM:SS,mmm - HH:MM:SS,mmm] [顯示名稱]** 或 **[HH:MM:SS,mmm - HH:MM:SS,mmm]**
_PARAGRAPH_HEADER_RE = re.compile(
    r"^\*\*\[[\d:,]+ - [\d:,]+\](?: \[.+?\])?\*\*$"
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


def extract_diff_spans(
    llm_text: str,
    edited_text: str,
) -> list[tuple[int, int, int, int]]:
    """同 :func:`extract_diff_pairs`，但回傳 ``replace`` 區段的位置 ``(i1, i2, j1, j2)``。"""
    matcher = difflib.SequenceMatcher(None, llm_text, edited_text, autojunk=False)
    return [
        (i1, i2, j1, j2)
        for tag, i1, i2, j1, j2 in matcher.get_opcodes()
        if tag == "replace"
    ]


_ASCII_RUN_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9\-\.]*")


def refine_span(
    llm_text: str,
    edited_text: str,
    span: tuple[int, int, int, int],
    canonical_terms: list[str],
) -> tuple[str, str, bool]:
    """修正 diff 區段的詞邊界，回傳 ``(wrong, corrected, snapped_to_existing)``。

    字元級 diff 只抓「不同的字」，常常切在詞中間或黏到旁邊的插入字：
    - 「主導機和員」→「主導稽核員」只會得到「機和」→「稽核」（半個詞，危險）；
    - 「評估搜艾西」→「評估一下SoIC」會得到「搜艾西」→「一下SoIC」（黏到插入字）。

    規則：
    1. **對齊既有標準詞**：修改後文字中若有詞庫標準詞覆蓋此區段，且向外延伸的部分
       在兩邊文字相同，就把兩側一起擴成整個標準詞（「主導機和員」→「主導稽核員」）。
    2. **中英混寫修剪**：原文全是中文、修改後含唯一一段英數時，只取該英數段
       （「一下SoIC」→「SoIC」）。
    """
    i1, i2, j1, j2 = span
    best: tuple[str, str] | None = None
    for term in sorted(set(canonical_terms), key=len, reverse=True):
        if not term:
            continue
        start = edited_text.find(term, max(0, j1 - len(term)))
        while start != -1 and start < j2:
            end = start + len(term)
            left, right = j1 - start, end - j2
            if (
                end > j1
                and left >= 0
                and right >= 0
                and i1 - left >= 0
                and llm_text[i1 - left : i1] == edited_text[start:j1]
                and llm_text[i2 : i2 + right] == edited_text[j2:end]
            ):
                best = (llm_text[i1 - left : i2 + right], term)
                break
            start = edited_text.find(term, start + 1)
        if best:
            return best[0], best[1], True

    wrong, corrected = llm_text[i1:i2], edited_text[j1:j2]
    if wrong and all(_is_cjk_char(c) for c in wrong):
        runs = _ASCII_RUN_RE.findall(corrected)
        if len(runs) == 1 and runs[0] != corrected:
            corrected = runs[0]
    return wrong, corrected, False


def _is_safe_new_alias(wrong: str, corrected: str) -> bool:
    """新詞條的別名是否夠安全、可直接設為已驗證（會觸發規則式替換）。

    字元級 diff 無法斷詞，未對齊到既有標準詞時邊界不可靠；為避免「機和」→「稽核」
    這類半個詞的別名把「手機和電腦」改成「手稽核電腦」，只接受：
    - 修改後為純英數（縮寫、型號，如 SoIC）且原文至少 2 字；或
    - 兩邊都是中文、原文至少 3 字。
    """
    if _ASCII_RUN_RE.fullmatch(corrected):
        return len(wrong) >= 2
    return len(wrong) >= 3 and all(_is_cjk_char(c) for c in wrong + corrected)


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
    # 共享詞庫不存超過 12 字的會議原文：wrong 一側同樣設上限
    if len(wrong) > _MAX_SPAN_LEN:
        report.skipped.append(SkippedChange(wrong, corrected, f"原文超過 {_MAX_SPAN_LEN} 字（{len(wrong)}）"))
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
        if not _is_safe_new_alias(wrong, corrected):
            report.skipped.append(
                SkippedChange(
                    wrong,
                    corrected,
                    "詞邊界不明確（未對齊到既有標準詞），不自動建檔；"
                    "請以 meeting glossary add 手動新增",
                )
            )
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
        # 人工糾正本身就是一次命中；否則新詞與種子詞同分、id 較大而永遠排在
        # export-prompts 截斷線之後，下次轉錄拿不到
        glossary_repo.increment_hit_count(term_id)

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


def run_learn_from_text(
    text: str,
    glossary_repo: "GlossaryRepo",
    job_repo: "JobRepo",
    *,
    domain: str = "general",
    language: str = "zh",
    created_by: str = "system",
    job_id: str | None = None,
    transcript_path_label: str = "<http>",
) -> "LearnReport":
    """執行軌道 B 人工回寫（直接接受逐字稿文字，不讀檔）。

    CLI ``meeting learn`` 透過 :func:`run_learn` 呼叫此函式（先讀檔再呼叫）；
    HTTP ``PUT /jobs/{id}/final`` 直接呼叫此函式，二者產生完全相同的詞庫變更。

    Args:
        text:                 逐字稿全文（``_transcript.md`` 內容字串）。
        glossary_repo:        共用詞庫 Repository。
        job_repo:             本機任務 Repository。
        domain:               領域標籤（預設 ``'general'``）。
        language:             語言（預設 ``'zh'``）。
        created_by:           建立者帳號。
        job_id:               明確指定 job ID（若 None 則從逐字稿文字提取）。
        transcript_path_label: 回報用路徑字串（無真實路徑時使用）。

    Returns:
        LearnReport — 包含回寫結果與跳過記錄。

    Raises:
        ValueError: job ID 找不到，或對應 LLM 校正稿為空。
    """
    # 步驟 1：取得 job ID
    effective_job_id = job_id or extract_job_id_from_transcript(text)

    # 若注釋不存在，無法靠路徑查找（呼叫方應明確提供 job_id）
    if effective_job_id is None:
        raise ValueError(
            "無法從逐字稿找到 job ID，請在 PUT body 明確提供 job_id"
        )

    report = LearnReport(
        job_id=effective_job_id,
        transcript_path=transcript_path_label,
    )

    # 步驟 2：取得 job 記錄與 LLM 校正稿
    job_record: dict | None = job_repo.get_job(effective_job_id)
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

    # 同一份定稿重複執行 learn 不再重複回寫
    if job_record.get("human_final_text") == text:
        report.skipped.append(SkippedChange("", "", "此逐字稿內容已學習過，未重複回寫"))
        return report

    # 步驟 4：字元級 diff，再修正詞邊界
    canonical_terms = [
        t.canonical_term
        for t in glossary_repo.list_terms(domain_tag=domain, language=language)
    ]
    pairs = []
    for span in extract_diff_spans(llm_concat, edited_concat):
        wrong, corrected, _ = refine_span(llm_concat, edited_concat, span, canonical_terms)
        pairs.append((wrong, corrected))

    # 步驟 5：逐對過濾並回寫
    seg_offsets: list[tuple[int, int, str]] = []
    offset = 0
    for seg_id, seg_text in ordered_segments:
        seg_offsets.append((offset, offset + len(seg_text), seg_id))
        offset += len(seg_text) + 1

    def _get_segment_id(wrong: str) -> int:
        idx = llm_concat.find(wrong)
        if idx < 0:
            return int(ordered_segments[0][0]) if ordered_segments else 0
        for start, end, seg_id in seg_offsets:
            if start <= idx < end:
                return int(seg_id)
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

    讀取 ``transcript_path`` 後委派給 :func:`run_learn_from_text`，
    確保 CLI 與 HTTP 路徑產生完全相同的詞庫變更。

    額外支援以路徑查找 job ID（逐字稿無 HTML 注釋時）；
    HTTP 路徑請改用 :func:`run_learn_from_text` 並明確傳入 job_id。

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

    # 若未明確提供 job_id，先從文字提取
    effective_job_id = job_id or extract_job_id_from_transcript(text)

    # 若注釋不存在，嘗試以路徑查找（此功能僅 CLI 路徑有效）
    if effective_job_id is None:
        job_record = job_repo.find_job_by_transcript(str(transcript_path.resolve()))
        if job_record is not None:
            effective_job_id = job_record["job_id"]

    if effective_job_id is None:
        raise ValueError(
            f"無法從逐字稿找到 job ID，請使用 --job-id 明確指定：{transcript_path}"
        )

    report = run_learn_from_text(
        text,
        glossary_repo,
        job_repo,
        domain=domain,
        language=language,
        created_by=created_by,
        job_id=effective_job_id,
        transcript_path_label=str(transcript_path),
    )
    # 修正回報路徑（run_learn_from_text 預設用 "<http>"）
    report = LearnReport(
        job_id=report.job_id,
        transcript_path=str(transcript_path),
        added_aliases=report.added_aliases,
        new_terms=report.new_terms,
        skipped=report.skipped,
        exit_code=report.exit_code,
    )
    return report


# ── 從正確稿學習（Ticket 18）─────────────────────────────────────────────


@dataclass(frozen=True)
class PromotedAlias:
    """自動升級的別名記錄。"""

    alias_text: str
    canonical_term: str


@dataclass(frozen=True)
class PendingAlias:
    """待人工審閱的別名記錄（含原因碼）。"""

    alias_text: str
    canonical_term: str
    reason: str  # "in_reference" | "common_word" | "too_short" | "dict_unavailable" | "not_enough_observations"


@dataclass
class ReferenceLearnReport:
    """從正確稿學習的回報。"""

    raw_asr_path: str
    gold_path: str
    added_aliases: list[AliasResult] = field(default_factory=list)
    new_terms: list[str] = field(default_factory=list)
    skipped: list[SkippedChange] = field(default_factory=list)
    promoted: list[PromotedAlias] = field(default_factory=list)
    pending: list[PendingAlias] = field(default_factory=list)
    exit_code: int = 0

    def to_json(self) -> dict[str, Any]:
        """序列化為 JSON 可用字典（供 --json 輸出）。"""
        return {
            "raw_asr_path": self.raw_asr_path,
            "gold_path": self.gold_path,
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
            "promoted": [
                {"alias_text": p.alias_text, "canonical_term": p.canonical_term}
                for p in self.promoted
            ],
            "pending": [
                {
                    "alias_text": p.alias_text,
                    "canonical_term": p.canonical_term,
                    "reason": p.reason,
                }
                for p in self.pending
            ],
            "exit_code": self.exit_code,
        }


_FILLER_CHARS = set("嗯啊呃唔喔哦哇哈吶")
_CHINESE_NUMERAL_CHARS = set("零〇一二兩三四五六七八九十百千萬億點")


def _is_numeral_style_change(wrong: str, corrected: str) -> bool:
    """wrong 只含中文數字、corrected 只含阿拉伯數字（可含 . , %）→ 寫法差異。"""
    return (
        bool(wrong)
        and all(c in _CHINESE_NUMERAL_CHARS for c in wrong)
        and bool(re.fullmatch(r"[0-9.,%]+", corrected))
    )


def _gold_recording_hash(gold_norm: str) -> str:
    """計算 gold 正規化文字的 sha256（hex）。"""
    return hashlib.sha256(gold_norm.encode("utf-8")).hexdigest()


def _process_reference_pair(
    wrong: str,
    corrected: str,
    engine: str,
    domain: str,
    language: str,
    created_by: str,
    glossary_repo: "GlossaryRepo",
    job_repo: "JobRepo",
    report: "ReferenceLearnReport",
    recording_hash: str,
    terms_only: bool,
) -> None:
    """處理單筆通過過濾的 (wrong, corrected) 配對，執行詞庫回寫（reference_diff 來源）。

    ``terms_only`` 模式下，額外要求 corrected 一側是詞庫已有詞，或含英文／數字；
    且 wrong 與 corrected 音韻相似（與 learn 相同門檻）。
    """
    # 數字寫法差異（一六五 vs 165）不是誤聽
    if _is_numeral_style_change(wrong, corrected):
        report.skipped.append(SkippedChange(wrong, corrected, "數字寫法差異"))
        return

    # 片段比詞條多／少 2 字以上，或以贅字開頭／結尾 → 對齊多吃了周邊字，替換會刪字
    if abs(len(wrong) - len(corrected)) > 1 or wrong[0] in _FILLER_CHARS or wrong[-1] in _FILLER_CHARS:
        report.skipped.append(SkippedChange(wrong, corrected, "片段含周邊字，邊界不可靠"))
        return

    # 只學既有詞條的誤聽：正確稿是完整逐字稿，其餘差異多為口語、虛詞或對齊誤差；
    # 新詞條一律由人工以 meeting glossary add 建立（ticket 21）
    existing_term = glossary_repo.get_term_by_canonical(corrected, domain, language)
    if existing_term is None:
        report.skipped.append(
            SkippedChange(wrong, corrected, "正確寫法不是詞庫詞條；新詞請以 meeting glossary add 新增")
        )
        return
    if existing_term.status == "deprecated":
        report.skipped.append(SkippedChange(wrong, corrected, "詞條已停用"))
        return

    # terms_only 額外要求音韻相近
    if terms_only and compute_phonetic_similarity(wrong, corrected) < _MIN_PHONETIC_SIM_NEW_TERM:
        report.skipped.append(SkippedChange(wrong, corrected, "--terms-only：音韻相似度不足"))
        return

    term_id = existing_term.id
    is_new_term = False
    # upsert：source='reference_diff', is_verified=0，不降級已存在的已驗證別名
    glossary_repo.upsert_alias(
        term_id,
        wrong,
        "reference_diff",
        alias_pinyin="".join(to_syllables(wrong)),
        confidence_score=0.9,
        is_verified=0,
        created_by=created_by,
    )
    action = "upserted"

    # 記錄觀察
    job_repo.add_alias_observation(wrong, corrected, domain, recording_hash, engine)

    report.added_aliases.append(
        AliasResult(
            alias_text=wrong,
            canonical_term=corrected,
            term_id=term_id,
            action=action,
            is_new_term=is_new_term,
        )
    )


def run_learn_from_reference(
    raw_asr: "Any",
    gold_text: str,
    glossary_repo: "GlossaryRepo",
    job_repo: "JobRepo",
    *,
    domain: str = "general",
    language: str = "zh",
    created_by: str = "system",
    raw_asr_path: str = "",
    gold_path: str = "",
    terms_only: bool = False,
    dict_dir: "Path | None" = None,
    downloader: "Any | None" = None,
    expected_hashes: "dict[str, str] | None" = None,
) -> "ReferenceLearnReport":
    """從正確稿挖掘各引擎誤聽別名，寫入詞庫並判斷自動升級。

    Args:
        raw_asr:          已解析的 RawAsr 物件（含各引擎 Segment 文字）。
        gold_text:        人工確認的正確逐字稿（原始文字，尚未正規化）。
        glossary_repo:    共用詞庫 Repository。
        job_repo:         本機任務 Repository。
        domain:           領域標籤（預設 ``'general'``）。
        language:         語言（預設 ``'zh'``）。
        created_by:       建立者帳號。
        raw_asr_path:     raw_asr.json 路徑字串（供記錄用）。
        gold_path:        gold 正確稿路徑字串（供記錄用）。
        terms_only:       True → 額外要求音韻相近（正確稿非逐字稿時）。
        dict_dir:         常見詞詞典快取目錄（測試用覆寫）。
        downloader:       下載函式（測試用注入）。
        expected_hashes:  雜湊覆寫（測試用）。

    Returns:
        ReferenceLearnReport — 包含回寫結果、升級結果與跳過記錄。
    """
    from pipeline.glossary.normalize import normalize_for_compare  # noqa: PLC0415
    from pipeline.glossary.common_words import is_common_word  # noqa: PLC0415

    report = ReferenceLearnReport(raw_asr_path=raw_asr_path, gold_path=gold_path)

    gold_norm = normalize_for_compare(gold_text)
    recording_hash = _gold_recording_hash(gold_norm)

    # 正確稿與引擎文字都經 normalize_for_compare（英文轉小寫、去空格標點），
    # 詞條也要同樣正規化才比對得到（如 SoIC、Zero Trust），再對回原詞條
    norm_to_term: dict[str, str] = {}
    for t in glossary_repo.list_terms(domain_tag=domain, language=language):
        if t.status == "deprecated":
            continue
        norm_to_term.setdefault(normalize_for_compare(t.canonical_term), t.canonical_term)
    canonical_terms = [n for n in norm_to_term if n]

    # 收集各引擎的串接文字
    engine_texts: dict[str, str] = {}
    for seg in raw_asr.segments:
        for engine_name, result in seg.results.items():
            if result.text:
                engine_texts.setdefault(engine_name, "")
                if engine_texts[engine_name]:
                    engine_texts[engine_name] += " "
                engine_texts[engine_name] += result.text

    # 逐引擎做字元 diff
    # 追蹤本次挖到的 (wrong, corrected) 組合（避免同一組合對多引擎重複 added_aliases）
    seen_pairs: set[tuple[str, str]] = set()

    for engine_name, engine_concat in engine_texts.items():
        engine_norm = normalize_for_compare(engine_concat)
        spans = extract_diff_spans(engine_norm, gold_norm)

        for span in spans:
            wrong, corrected, _ = refine_span(engine_norm, gold_norm, span, canonical_terms)
            corrected = norm_to_term.get(corrected, corrected)

            # 建一個臨時 LearnReport 物件只用來收集跳過記錄
            tmp_report = LearnReport(job_id="", transcript_path="")
            if _filter_pair(wrong, corrected, tmp_report):
                report.skipped.extend(tmp_report.skipped)
                continue

            # 若此 (wrong, corrected) 本次已寫入別名，只需補觀察記錄
            pair_key = (wrong, corrected)
            if pair_key in seen_pairs:
                # 只有已成功寫入的配對才補觀察紀錄；被過濾掉的配對不計數
                if any(
                    a.alias_text == wrong and a.canonical_term == corrected
                    for a in report.added_aliases
                ):
                    job_repo.add_alias_observation(
                        wrong, corrected, domain, recording_hash, engine_name
                    )
                continue

            seen_pairs.add(pair_key)
            _process_reference_pair(
                wrong,
                corrected,
                engine_name,
                domain,
                language,
                created_by,
                glossary_repo,
                job_repo,
                report,
                recording_hash,
                terms_only,
            )

    # 自動升級判斷（對本次所有成功寫入的別名）
    # 先收集唯一的 (alias_text, canonical_term) 組合
    written_pairs: set[tuple[str, str]] = {
        (a.alias_text, a.canonical_term) for a in report.added_aliases
    }

    # 取得常見詞詞典（一次性，傳入注入參數）
    dict_ok: bool | None = True  # True = 可用；None = 不可用
    # 先 probe：查一個必然不是常見詞的字元以確認詞典狀態
    _probe = is_common_word(
        "___probe___",
        dict_dir=dict_dir,
        downloader=downloader,
        expected_hashes=expected_hashes,
    )
    if _probe is None:
        dict_ok = None

    for alias_text, canonical_term in sorted(written_pairs):
        # 已是已驗證別名（人工種子、先前已升級）：不重複升級，也不列為待確認
        _term = glossary_repo.get_term_by_canonical(canonical_term, domain, language)
        _alias = glossary_repo.get_alias(_term.id, alias_text) if _term is not None else None
        if _alias is not None and _alias.is_verified == 1:
            continue

        # 守門條件 0：別名本身在正確稿裡被正常使用（如「資訊安全」）→ 替換會誤改
        if normalize_for_compare(alias_text) in gold_norm:
            report.pending.append(PendingAlias(alias_text, canonical_term, "in_reference"))
            continue

        # 守門條件 1：別名長度 ≤ 2
        if len(alias_text) <= 2:
            report.pending.append(PendingAlias(alias_text, canonical_term, "too_short"))
            continue

        # 守門條件 2：詞典不可用
        if dict_ok is None:
            report.pending.append(PendingAlias(alias_text, canonical_term, "dict_unavailable"))
            continue

        # 守門條件 3：別名是常見詞
        common = is_common_word(
            alias_text,
            dict_dir=dict_dir,
            downloader=downloader,
            expected_hashes=expected_hashes,
        )
        if common is None:
            report.pending.append(PendingAlias(alias_text, canonical_term, "dict_unavailable"))
            continue
        if common:
            report.pending.append(PendingAlias(alias_text, canonical_term, "common_word"))
            continue

        # 守門條件 4：觀察數不足（同 recording_hash distinct engine ≥ 2，或 distinct recording_hash ≥ 2）
        distinct_engines, distinct_recordings = job_repo.count_alias_observations(
            alias_text, canonical_term, domain
        )

        if distinct_engines >= 2 or distinct_recordings >= 2:
            # 升級：設 is_verified=1
            existing = glossary_repo.get_term_by_canonical(canonical_term, domain, language)
            if existing is not None:
                glossary_repo.verify_alias(existing.id, alias_text)
                report.promoted.append(PromotedAlias(alias_text, canonical_term))
        else:
            report.pending.append(
                PendingAlias(alias_text, canonical_term, "not_enough_observations")
            )

    return report
