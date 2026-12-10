"""
詞庫音韻檢索模組（Ticket 09）。

提供 ``retrieve_glossary_candidates`` 函式，對一組 ASR 初稿文字執行：
  1. **精確別名匹配（alias_exact）**：掃描文字中是否出現已知別名。
  2. **音節滑動視窗相似度匹配（phonetic）**：
     將文字轉為音節序列，對每個詞條的音節序列執行滑動視窗比對，
     計算相似度（1 − 正規化音節編輯距離）。

相似度公式
----------
設詞條音節序列為 ``T``（長度 m），滑動視窗為 ``W``（長度 m）：

    similarity(T, W) = 1 − levenshtein(T, W) / m

其中 ``levenshtein`` 為音節級 Levenshtein 編輯距離（每個音節為一操作單位）。
正規化分母固定為 ``m``（詞條長度），因為視窗與詞條等長。
最終分數取所有視窗的最大值。

護欄（guardrails）
-----------------
  - 長度僅 1 個中文字或 ≤ 2 個 ASCII 字母的詞條，禁用音節模糊匹配；
    只允許透過精確別名命中。
  - ``language != 'zh'`` 時直接回傳空清單（音節映射僅對中文生效）。
  - 候選清單最多 30 筆（硬上限），無論 ``top_k`` 為何。
  - 相似度閾值預設 0.75；低於此值不納入候選。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

from pipeline.glossary.phonetic import to_syllables

if TYPE_CHECKING:
    from pipeline.glossary.repo import GlossaryRepo

# ── 常數 ──────────────────────────────────────────────────────────────────

_DEFAULT_SIMILARITY_THRESHOLD = 0.75
_HARD_CAP = 30


# ── 資料結構 ─────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class GlossaryCandidate:
    """音韻檢索候選詞條。

    Attributes:
        term_id: 詞條 id（對應 glossary_terms.id）。
        canonical_term: 標準詞。
        description: 詞條說明。
        verified_aliases: 已驗證別名文字清單（is_verified=1）。
        unverified_aliases: 觀察中別名文字清單（is_verified=0）。
        score: 匹配分數（1.0 = 精確，< 1.0 = 音韻相似）。
        match_type: ``"alias_exact"`` 或 ``"phonetic"``。
        matched_text: 觸發此候選的文字片段。
    """

    term_id: int
    canonical_term: str
    description: str
    verified_aliases: tuple[str, ...]
    unverified_aliases: tuple[str, ...]
    score: float
    match_type: str  # "alias_exact" | "phonetic"
    matched_text: str


# ── 核心函式 ──────────────────────────────────────────────────────────────


def retrieve_glossary_candidates(
    texts: list[str],
    repo: "GlossaryRepo",
    domain_tag: str,
    language: str = "zh",
    top_k: int = 25,
    *,
    similarity_threshold: float = _DEFAULT_SIMILARITY_THRESHOLD,
) -> list[GlossaryCandidate]:
    """對一組文字執行詞庫音韻檢索，回傳候選詞條清單。

    檢索策略：
      1. 精確別名匹配（score = 1.0）：掃描每筆文字中是否出現任一別名。
         已驗證與未驗證別名皆納入比對（§9.3：未驗證別名進候選清單，
         但不觸發替換）。
      2. 音節滑動視窗相似度匹配：對已過護欄的詞條，以滑動視窗在
         文字音節序列上比對詞條音節序列，similarity ≥ threshold 才納入。
      若同一詞條同時觸發兩種匹配，以精確匹配優先（score 保留 1.0）。

    排序：score 由高到低；同分時依 hit_count × priority_weight 降序；
    仍同分時依 term_id 升序（確保排序結果確定性）。

    護欄：
      - ``language != 'zh'`` → 直接回傳 ``[]``。
      - 詞條為 1 個中文字，或 ≤ 2 個 ASCII 字母 → 禁用音節模糊匹配。
      - 候選數量上限：``min(top_k, 30)``。

    Args:
        texts: 一或多份 ASR 初稿文字。
        repo: GlossaryRepo 實作。
        domain_tag: 只檢索此領域的詞條。
        language: 語言代碼；目前僅 ``"zh"`` 啟用（其他值回傳 ``[]``）。
        top_k: 回傳最多幾筆候選（上限受 ``_HARD_CAP`` 限制）。
        similarity_threshold: 音節相似度最低閾值（預設 0.75）。

    Returns:
        ``GlossaryCandidate`` 清單，依分數降序排列。
    """
    # ── 護欄 1：非中文語境不啟用 ───────────────────────────────────────
    if language != "zh":
        return []

    # ── 取得全部有效詞條與其別名 ────────────────────────────────────────
    terms_with_aliases = repo.list_terms_with_aliases(
        domain_tag=domain_tag, language=language, status="active"
    )

    if not terms_with_aliases:
        return []

    # ── 預處理文字 ──────────────────────────────────────────────────────
    joined_text = "".join(texts)
    text_syllables = to_syllables(joined_text)

    # ── 為每個詞條計算候選分數 ─────────────────────────────────────────
    # {term_id: GlossaryCandidate}
    candidates: dict[int, GlossaryCandidate] = {}

    for term, aliases in terms_with_aliases:
        verified = tuple(a.alias_text for a in aliases if a.is_verified == 1)
        unverified = tuple(a.alias_text for a in aliases if a.is_verified == 0)
        all_aliases = list(aliases)

        best_score: float = 0.0
        best_match_type: str = "phonetic"
        best_matched_text: str = term.canonical_term

        # ── 路徑 A：精確別名匹配 ──────────────────────────────────────
        for alias in all_aliases:
            for src_text in texts:
                if alias.alias_text in src_text:
                    best_score = 1.0
                    best_match_type = "alias_exact"
                    best_matched_text = alias.alias_text
                    break
            if best_score == 1.0:
                break

        # ── 路徑 B：音節滑動視窗相似度匹配 ───────────────────────────
        # 只有未透過精確別名命中、且通過護欄的詞條才執行
        if best_score < 1.0 and not _should_skip_phonetic(term.canonical_term):
            term_syllables = to_syllables(term.canonical_term)
            if term_syllables:
                phonetic_score = _sliding_window_similarity(
                    text_syllables, term_syllables
                )
                if phonetic_score >= similarity_threshold and phonetic_score > best_score:
                    best_score = phonetic_score
                    best_match_type = "phonetic"
                    best_matched_text = term.canonical_term

        # ── 加入候選清單 ───────────────────────────────────────────────
        if best_score > 0.0:
            candidates[term.id] = GlossaryCandidate(
                term_id=term.id,
                canonical_term=term.canonical_term,
                description=term.description,
                verified_aliases=verified,
                unverified_aliases=unverified,
                score=best_score,
                match_type=best_match_type,
                matched_text=best_matched_text,
            )

    # ── 排序與截斷 ─────────────────────────────────────────────────────
    cap = min(top_k, _HARD_CAP)

    def _sort_key(c: GlossaryCandidate) -> tuple:
        """排序鍵：score 降序、權重降序、term_id 升序（確定性）。"""
        term_obj = next(
            (t for t, _ in terms_with_aliases if t.id == c.term_id), None
        )
        weight = (term_obj.hit_count * term_obj.priority_weight) if term_obj else 0.0
        return (-c.score, -weight, c.term_id)

    return sorted(candidates.values(), key=_sort_key)[:cap]


# ── 輔助函式 ──────────────────────────────────────────────────────────────


def _should_skip_phonetic(canonical_term: str) -> bool:
    """判斷詞條是否應跳過音節模糊匹配（護欄）。

    規則：
    - 1 個中文字 → 跳過
    - ≤ 2 個 ASCII 字母（全大寫或全小寫）→ 跳過

    Returns:
        True 表示應跳過音節模糊匹配。
    """
    # 1 個中文字
    if len(canonical_term) == 1 and not canonical_term.isascii():
        return True
    # ≤ 2 個純 ASCII 字母
    if re.match(r"^[A-Za-z]{1,2}$", canonical_term):
        return True
    return False


def _levenshtein(seq_a: list[str], seq_b: list[str]) -> int:
    """計算兩個音節序列的 Levenshtein 編輯距離。

    每個音節（str）為一個操作單位（插入／刪除／替換各計 1）。

    Args:
        seq_a: 第一個音節序列。
        seq_b: 第二個音節序列。

    Returns:
        Levenshtein 距離（整數）。
    """
    m, n = len(seq_a), len(seq_b)
    if m == 0:
        return n
    if n == 0:
        return m

    # 滾動陣列（節省記憶體）
    prev = list(range(n + 1))
    curr = [0] * (n + 1)

    for i in range(1, m + 1):
        curr[0] = i
        for j in range(1, n + 1):
            cost = 0 if seq_a[i - 1] == seq_b[j - 1] else 1
            curr[j] = min(
                curr[j - 1] + 1,      # 插入
                prev[j] + 1,          # 刪除
                prev[j - 1] + cost,   # 替換
            )
        prev, curr = curr, prev

    return prev[n]


def _sliding_window_similarity(
    text_syllables: list[str],
    term_syllables: list[str],
) -> float:
    """以滑動視窗計算詞條音節序列與文字音節序列之間的最大相似度。

    相似度公式（§4.3）：
        similarity = 1 − levenshtein(term, window) / len(term)

    視窗大小固定為 ``len(term_syllables)``。
    掃描文字音節序列中所有位置，取最大相似度。

    Args:
        text_syllables: 文字的音節序列。
        term_syllables: 詞條的音節序列。

    Returns:
        最大相似度（0.0 ～ 1.0）。若文字長度短於詞條，回傳 0.0。
    """
    m = len(term_syllables)
    n = len(text_syllables)

    if m == 0 or n < m:
        return 0.0

    best = 0.0
    for i in range(n - m + 1):
        window = text_syllables[i : i + m]
        dist = _levenshtein(term_syllables, window)
        sim = 1.0 - dist / m
        if sim > best:
            best = sim
            if best == 1.0:
                break  # 完全匹配，不必繼續掃描

    return best


def compute_phonetic_similarity(text_a: str, text_b: str) -> float:
    """計算兩個字串之間的音節級拼音相似度。

    使用滑動視窗演算法（以 ``text_b`` 的音節序列為「詞條」，
    在 ``text_a`` 的音節序列上滑動），回傳最大相似度（0.0 ～ 1.0）。

    若 ``text_b`` 的音節序列長度為 0，回傳 0.0。
    若 ``text_a`` 的音節序列短於 ``text_b``，
    則改以 ``text_a`` 為「詞條」在 ``text_b`` 上滑動（取較長者為文字端）。

    Args:
        text_a: 第一個字串（通常為誤聽詞 wrong_span）。
        text_b: 第二個字串（通常為標準詞 canonical_term）。

    Returns:
        最大音節相似度（0.0 ～ 1.0）。
    """
    syl_a = to_syllables(text_a)
    syl_b = to_syllables(text_b)
    if not syl_a or not syl_b:
        return 0.0
    # 以較長者為「文字端」、較短者為「詞條端」
    if len(syl_a) >= len(syl_b):
        return _sliding_window_similarity(syl_a, syl_b)
    return _sliding_window_similarity(syl_b, syl_a)
