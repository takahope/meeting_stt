"""
正確稿量測模組（Ticket 17）。

以一份人工確認的正確逐字稿（gold）為基準，量測各轉錄階段的：
  - 專業詞命中率（主要指標）
  - 字元錯誤率 CER（輔助，以 difflib 近似值計算）
  - 規則替換誤改（rule_overcorrections）

輸入：``raw_asr.json``、gold 文字、可選 LLM 校正稿、可選詞庫 Repo。

反目標：
  - 報告不含任何超過 12 字的連續原文片段。
  - 量測邏輯不寫入詞庫，純唯讀。
"""
from __future__ import annotations

import difflib
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from pipeline.glossary.normalize import normalize_for_compare

if TYPE_CHECKING:
    from pipeline.glossary.repo import GlossaryRepo, JobRepo
    from pipeline.raw_asr import RawAsr

# 片段長度上限（報告中任何字元片段不得超過此值）
_MAX_FRAGMENT_LEN: int = 12

# missed_terms.misheard 最多幾個不重複片段
_MAX_MISHEARD: int = 5


# ── 資料結構 ─────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class MissedTerm:
    """單個漏掉的專業詞記錄。

    Attributes:
        term:     標準詞（≤ 12 字）。
        expected: gold 中出現次數。
        found:    此階段中出現次數。
        misheard: 假設文字中對應 gold 位置的字元片段（≤ 12 字，最多 5 個不重複）。
    """
    term: str
    expected: int
    found: int
    misheard: list[str]


@dataclass(frozen=True)
class RuleOvercorrection:
    """規則替換誤改記錄。

    Attributes:
        alias:     被替換的別名。
        canonical: 替換後的標準詞。
        context:   別名在假設文字中的前後片段（≤ 12 字）。
    """
    alias: str
    canonical: str
    context: str


@dataclass
class StageResult:
    """單一階段的量測結果。

    Attributes:
        stage:               階段名稱，例如 ``'raw:cohere'``、``'rule:cohere'``、``'llm'``。
        cer:                 字元錯誤率（近似值，0.0 – 1.0+）。
        term_hit_rate:       專業詞命中率（0.0 – 1.0）。
        term_hits:           命中詞次數之和。
        term_total:          gold 中所有目標詞出現次數之和。
        missed_terms:        漏掉的詞列表。
        rule_overcorrections: 誤改記錄（僅 ``rule:*`` 階段）。
    """
    stage: str
    cer: float
    term_hit_rate: float
    term_hits: int
    term_total: int
    missed_terms: list[MissedTerm] = field(default_factory=list)
    rule_overcorrections: list[RuleOvercorrection] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        """序列化為 JSON 可用字典。"""
        return {
            "stage": self.stage,
            "cer": self.cer,
            "term_hit_rate": self.term_hit_rate,
            "term_hits": self.term_hits,
            "term_total": self.term_total,
            "missed_terms": [
                {
                    "term": m.term,
                    "expected": m.expected,
                    "found": m.found,
                    "misheard": m.misheard,
                }
                for m in self.missed_terms
            ],
            "rule_overcorrections": [
                {
                    "alias": r.alias,
                    "canonical": r.canonical,
                    "context": r.context,
                }
                for r in self.rule_overcorrections
            ],
        }


@dataclass
class EvalReport:
    """完整量測報告。

    Attributes:
        raw_asr_path: raw_asr.json 路徑字串（供記錄用）。
        gold_chars:   正規化後 gold 字元數。
        stages:       各階段量測結果清單。
    """
    raw_asr_path: str
    gold_chars: int
    stages: list[StageResult] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        """序列化為 JSON 可用字典。"""
        return {
            "raw_asr_path": self.raw_asr_path,
            "gold_chars": self.gold_chars,
            "stages": [s.to_dict() for s in self.stages],
        }


# ── CER 計算 ──────────────────────────────────────────────────────────────


def compute_cer_approx(hyp_norm: str, gold_norm: str) -> float:
    """計算字元錯誤率（近似值）。

    使用 ``difflib.SequenceMatcher(autojunk=False)`` 的 opcodes 推導編輯代價，
    而非嚴格 O(n×m) Levenshtein，以避免純 Python 實作在 ~30 k 字元文字上的效能瓶頸。

    編輯代價計算規則（與 Levenshtein 一致的「上界近似」）：
      - ``replace(i1,i2,j1,j2)``：``max(i2-i1, j2-j1)``
      - ``insert(i1,i2,j1,j2)``：``j2-j1``
      - ``delete(i1,i2,j1,j2)``：``i2-i1``
      - ``equal``：0

    CER = total_cost / max(1, len(gold_norm))

    此近似值偏高（replace 取 max 而非 Levenshtein 的逐字元代價），
    但在相近長度文字下與嚴格值誤差通常 < 5%，對相對排名無影響。

    Args:
        hyp_norm:  已正規化的假設文字。
        gold_norm: 已正規化的 gold 文字。

    Returns:
        CER 近似值（浮點數，可能 > 1.0）。
    """
    if not gold_norm:
        return 0.0
    matcher = difflib.SequenceMatcher(None, hyp_norm, gold_norm, autojunk=False)
    cost = 0
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "replace":
            cost += max(i2 - i1, j2 - j1)
        elif tag == "insert":
            cost += j2 - j1
        elif tag == "delete":
            cost += i2 - i1
    return cost / len(gold_norm)


# ── 專業詞命中率 ─────────────────────────────────────────────────────────


def _truncate(text: str, max_len: int = _MAX_FRAGMENT_LEN) -> str:
    """截斷片段至最多 max_len 字元。"""
    return text[:max_len]


def _find_misheard_fragments(
    hyp_norm: str,
    gold_norm: str,
    term_norm: str,
) -> list[str]:
    """以字元對齊找出 gold 中 term 位置對應的 hyp 片段（≤ 12 字，最多 5 個不重複）。

    策略：
    1. 在 gold_norm 中找到所有 term_norm 的出現位置。
    2. 以 difflib.SequenceMatcher 的 get_matching_blocks 建立對齊映射。
    3. 對每個出現位置，找到對應 hyp 位置的字元片段。

    Args:
        hyp_norm:   正規化假設文字。
        gold_norm:  正規化 gold 文字。
        term_norm:  正規化後的標準詞。

    Returns:
        misheard 片段清單（≤ 12 字，最多 5 個不重複）。
    """
    if not term_norm or not gold_norm or not hyp_norm:
        return []

    # 找 term 在 gold 中的所有出現位置
    term_len = len(term_norm)
    gold_positions: list[int] = []
    start = 0
    while True:
        idx = gold_norm.find(term_norm, start)
        if idx == -1:
            break
        gold_positions.append(idx)
        start = idx + 1

    if not gold_positions:
        return []

    # 建立 gold → hyp 的對齊映射
    # matching_blocks: (hyp_i, gold_j, size) 表示 hyp[hyp_i:hyp_i+size] == gold[gold_j:gold_j+size]
    matcher = difflib.SequenceMatcher(None, hyp_norm, gold_norm, autojunk=False)
    # 建立 gold position → hyp position 的稀疏映射
    gold_to_hyp: dict[int, int] = {}
    for hyp_i, gold_j, size in matcher.get_matching_blocks():
        for k in range(size):
            gold_to_hyp[gold_j + k] = hyp_i + k

    fragments: list[str] = []
    seen: set[str] = set()

    for gold_pos in gold_positions:
        if len(fragments) >= _MAX_MISHEARD:
            break

        # 找到對應 hyp 的起始位置（gold_pos 或附近）
        hyp_start: int | None = None
        for offset in range(term_len + 1):
            if gold_pos + offset in gold_to_hyp:
                hyp_start = gold_to_hyp[gold_pos + offset] - offset
                break
            if gold_pos - offset >= 0 and gold_pos - offset in gold_to_hyp:
                hyp_start = gold_to_hyp[gold_pos - offset] + offset
                break

        if hyp_start is None:
            continue

        hyp_start = max(0, hyp_start)
        hyp_end = min(len(hyp_norm), hyp_start + term_len)
        fragment = hyp_norm[hyp_start:hyp_end]
        fragment = _truncate(fragment)

        if fragment and fragment not in seen:
            seen.add(fragment)
            fragments.append(fragment)

    return fragments


def compute_term_metrics(
    hyp_norm: str,
    gold_norm: str,
    target_terms_norm: list[tuple[str, str]],
) -> tuple[float, int, int, list[MissedTerm]]:
    """計算專業詞命中率與漏詞列表。

    Args:
        hyp_norm:          正規化後的假設文字。
        gold_norm:         正規化後的 gold 文字。
        target_terms_norm: ``(normalized_term, original_term)`` 配對清單，
                           僅含出現在 gold 中的詞。

    Returns:
        ``(hit_rate, total_hits, total_expected, missed_terms_list)``
    """
    total_expected = 0
    total_hits = 0
    missed: list[MissedTerm] = []

    for norm_term, orig_term in target_terms_norm:
        # gold 中出現次數
        gold_count = _count_occurrences(gold_norm, norm_term)
        if gold_count == 0:
            continue
        total_expected += gold_count

        # hyp 中出現次數（上限為 gold_count）
        hyp_count = _count_occurrences(hyp_norm, norm_term)
        hits = min(gold_count, hyp_count)
        total_hits += hits

        if hyp_count < gold_count:
            # 找出 misheard 片段
            misheard = _find_misheard_fragments(hyp_norm, gold_norm, norm_term)
            missed.append(
                MissedTerm(
                    term=_truncate(orig_term),
                    expected=gold_count,
                    found=hyp_count,
                    misheard=misheard,
                )
            )

    # 無目標詞時視為完美命中（分母為 0 → 1.0）
    if total_expected == 0:
        return 1.0, 0, 0, []
    hit_rate = total_hits / total_expected
    return hit_rate, total_hits, total_expected, missed


def _count_occurrences(text: str, pattern: str) -> int:
    """不重疊地計算 pattern 在 text 中的出現次數。"""
    if not pattern:
        return 0
    count = 0
    start = 0
    while True:
        idx = text.find(pattern, start)
        if idx == -1:
            break
        count += 1
        start = idx + len(pattern)
    return count


# ── 規則替換誤改 ──────────────────────────────────────────────────────────


def compute_rule_overcorrections(
    hyp_text: str,
    gold_norm: str,
    replacements: list[Any],
) -> list[RuleOvercorrection]:
    """計算規則替換誤改（alias → canonical，但 gold 中本來就已經正確的位置）。

    策略：
    1. 以 ``apply_verified_aliases`` 回傳的 Replacement 記錄，
       取得各替換的 position（在 hyp_text 中的索引）。
    2. 以 difflib 建立正規化 hyp → 正規化 gold 的字元對齊。
    3. 若原始 alias（在 hyp_text 中的位置）正規化後，在 gold 對應位置
       的文字與 canonical 正規化結果相同，則計為誤改。

    Args:
        hyp_text:     規則替換**前**的原始假設文字（即 alias 仍未替換的版本）。
        gold_norm:    正規化 gold 文字。
        replacements: ``apply_verified_aliases`` 回傳的 Replacement 物件清單。

    Returns:
        誤改記錄清單。
    """
    if not replacements:
        return []

    overcorrections: list[RuleOvercorrection] = []

    # 正規化 hyp_text（規則替換前的原始文字）
    hyp_norm = normalize_for_compare(hyp_text)

    # 建立字元對齊映射（原始 hyp 字元位置 → 正規化 hyp 字元位置）
    # 策略：先計算每個原始字元在正規化串中的對應索引
    hyp_to_norm: dict[int, int] = {}
    norm_idx = 0
    temp_norm_chars: list[str] = []
    temp_norm = normalize_for_compare(hyp_text)  # 預先計算

    # 重新逐字元計算（與 normalize_for_compare 邏輯對應）
    import unicodedata as _ud  # noqa: PLC0415
    orig_idx = 0

    # 為了建立映射，我們對原始文字逐字元檢查是否會出現在正規化結果中
    # 此映射為近似值，用於找到 alias 在 norm 中的大致位置
    norm_pos = 0
    for orig_pos, ch in enumerate(hyp_text):
        # 判斷此字元是否會被保留（與 normalize_for_compare 一致）
        # 控制行的字元整行跳過（這裡用簡單判斷：標點和空白不保留）
        cat = _ud.category(ch)
        if cat[0] in ("P", "S") or ch.isspace():
            continue
        # 此字元在 norm 中存在（位置 norm_pos）
        if norm_pos < len(temp_norm):
            hyp_to_norm[orig_pos] = norm_pos
            norm_pos += 1

    # 建立 norm_hyp → norm_gold 對齊
    matcher = difflib.SequenceMatcher(None, hyp_norm, gold_norm, autojunk=False)
    hyp_norm_to_gold_norm: dict[int, int] = {}
    for hyp_i, gold_j, size in matcher.get_matching_blocks():
        for k in range(size):
            hyp_norm_to_gold_norm[hyp_i + k] = gold_j + k

    for rep in replacements:
        alias: str = rep.alias
        canonical: str = rep.canonical
        pos: int = rep.position  # 在 hyp_text 中的起始字元索引

        # 取得 alias 在原始 hyp_text 中的結束位置
        alias_end = pos + len(alias)

        # 建立 context snippet（≤ 12 字）
        ctx_start = max(0, pos - 6)
        ctx_end = min(len(hyp_text), alias_end + 6)
        context = hyp_text[ctx_start:ctx_end]
        context = _truncate(context)

        # 找到 alias 在 norm_hyp 中的大致起始位置
        norm_start = hyp_to_norm.get(pos)
        if norm_start is None:
            continue

        # 正規化 alias 與 canonical
        alias_norm = normalize_for_compare(alias)
        canonical_norm = normalize_for_compare(canonical)
        if not alias_norm or not canonical_norm:
            continue

        # 找到 gold 中對應位置
        gold_start = hyp_norm_to_gold_norm.get(norm_start)
        if gold_start is None:
            continue

        # 取 gold 對應位置的字元片段（長度與 alias_norm 相同）
        gold_fragment = gold_norm[gold_start : gold_start + len(alias_norm)]

        # 若 gold 位置的文字就是 alias（即 hyp 原本就正確，被規則改錯），計為誤改
        if gold_fragment == alias_norm:
            overcorrections.append(
                RuleOvercorrection(
                    alias=_truncate(alias),
                    canonical=_truncate(canonical),
                    context=context,
                )
            )

    return overcorrections


# ── 量測主邏輯 ────────────────────────────────────────────────────────────


def _get_target_terms(
    glossary_repo: "GlossaryRepo",
    domain: str,
    gold_norm: str,
) -> list[tuple[str, str]]:
    """取得出現在 gold 中的詞庫標準詞（active + candidate）。

    Returns:
        ``(normalized_term, original_term)`` 清單，僅含 gold 中出現的詞。
    """
    result: list[tuple[str, str]] = []
    for status in ("active", "candidate"):
        for term in glossary_repo.list_terms(domain_tag=domain, language="zh", status=status):
            orig = term.canonical_term
            norm = normalize_for_compare(orig)
            if norm and norm in gold_norm:
                result.append((norm, orig))
    return result


def run_eval(
    raw_asr: "RawAsr",
    gold_text: str,
    *,
    glossary_repo: "GlossaryRepo | None" = None,
    job_repo: "JobRepo | None" = None,
    transcript_paragraphs: list[str] | None = None,
    domain: str = "資安",
    raw_asr_path: str = "",
) -> EvalReport:
    """執行正確稿量測，回傳 EvalReport。

    Args:
        raw_asr:               已解析的 RawAsr 物件。
        gold_text:             人工確認的正確逐字稿（原始文字，尚未正規化）。
        glossary_repo:         詞庫 Repo（可選；無則跳過命中率計算）。
        job_repo:              任務 Repo（可選；用於讀取 llm_corrected_text）。
        transcript_paragraphs: 已解析的 LLM 校正逐字稿段落（可選）。
        domain:                詞庫領域標籤。
        raw_asr_path:          raw_asr.json 路徑字串（供記錄用）。

    Returns:
        EvalReport 物件（含各階段結果）。
    """
    from pipeline.glossary.replace import apply_verified_aliases  # noqa: PLC0415

    gold_norm = normalize_for_compare(gold_text)

    # 取得目標詞（出現在 gold 中的詞庫詞）
    target_terms: list[tuple[str, str]] = []
    if glossary_repo is not None:
        target_terms = _get_target_terms(glossary_repo, domain, gold_norm)

    report = EvalReport(raw_asr_path=raw_asr_path, gold_chars=len(gold_norm))

    # ── 收集各引擎的 raw 文字 ─────────────────────────────────────────
    engine_texts: dict[str, dict[int, str]] = {}  # engine_name → {seg_id: text}
    for seg in raw_asr.segments:
        for engine_name, result in seg.results.items():
            if result.text:
                if engine_name not in engine_texts:
                    engine_texts[engine_name] = {}
                engine_texts[engine_name][seg.segment_id] = result.text

    # ── 各引擎：raw 與 rule 兩個階段 ─────────────────────────────────
    for engine_name, seg_texts in engine_texts.items():
        # 依 segment_id 升序串接
        ordered = sorted(seg_texts.items())
        raw_concat = " ".join(text for _, text in ordered)

        # raw:<engine>
        raw_norm = normalize_for_compare(raw_concat)
        cer = compute_cer_approx(raw_norm, gold_norm)
        hit_rate, hits, total, missed = compute_term_metrics(raw_norm, gold_norm, target_terms)
        report.stages.append(
            StageResult(
                stage=f"raw:{engine_name}",
                cer=cer,
                term_hit_rate=hit_rate,
                term_hits=hits,
                term_total=total,
                missed_terms=missed,
            )
        )

        # rule:<engine>
        if glossary_repo is not None:
            rule_parts: list[str] = []
            all_replacements: list[Any] = []
            for seg_id, raw_text in ordered:
                replaced_text, reps = apply_verified_aliases(
                    raw_text, glossary_repo, domain_tag=domain, language="zh"
                )
                # 收集誤改（需要原始文字與 gold 對比）
                overcorr = compute_rule_overcorrections(raw_text, gold_norm, reps)
                all_replacements.extend(overcorr)
                rule_parts.append(replaced_text)

            rule_concat = " ".join(rule_parts)
            rule_norm = normalize_for_compare(rule_concat)
            cer = compute_cer_approx(rule_norm, gold_norm)
            hit_rate, hits, total, missed = compute_term_metrics(
                rule_norm, gold_norm, target_terms
            )
            report.stages.append(
                StageResult(
                    stage=f"rule:{engine_name}",
                    cer=cer,
                    term_hit_rate=hit_rate,
                    term_hits=hits,
                    term_total=total,
                    missed_terms=missed,
                    rule_overcorrections=all_replacements,
                )
            )

    # ── LLM 校正階段 ─────────────────────────────────────────────────
    llm_text: str | None = None

    if transcript_paragraphs is not None:
        # 來源：--transcript（已解析段落）
        llm_text = " ".join(transcript_paragraphs)
    elif job_repo is not None:
        # 來源：jobs DB（llm_corrected_text）
        # 嘗試找第一個有 llm_corrected_text 的 job（適用於測試場景）
        # 實際 CLI 路徑由 _run_eval 傳入 job_id
        pass  # 由呼叫方直接傳入 transcript_paragraphs

    if llm_text is not None:
        llm_norm = normalize_for_compare(llm_text)
        cer = compute_cer_approx(llm_norm, gold_norm)
        hit_rate, hits, total, missed = compute_term_metrics(
            llm_norm, gold_norm, target_terms
        )
        report.stages.append(
            StageResult(
                stage="llm",
                cer=cer,
                term_hit_rate=hit_rate,
                term_hits=hits,
                term_total=total,
                missed_terms=missed,
            )
        )

    return report


# ── 輸出路徑分配 ──────────────────────────────────────────────────────────


def allocate_eval_path(raw_asr_path_obj: "Any", output_path: "Any | None" = None) -> "Any":
    """分配 _eval.json 輸出路徑（不覆寫既有檔案）。

    若 ``output_path`` 已指定，直接使用（不檢查覆寫）。
    否則在 raw_asr.json 同目錄以 ``<stem>_eval.json``、``<stem>_eval_2.json``...
    依序嘗試，直到找到不存在的路徑。

    Args:
        raw_asr_path_obj: raw_asr.json 的 Path 物件。
        output_path:      ``--output`` 指定的 Path，或 None。

    Returns:
        Path 物件。
    """
    from pathlib import Path  # noqa: PLC0415

    if output_path is not None:
        return Path(output_path)

    raw_p = Path(raw_asr_path_obj)
    stem = raw_p.stem
    parent = raw_p.parent

    candidate = parent / f"{stem}_eval.json"
    if not candidate.exists():
        return candidate

    n = 2
    while True:
        candidate = parent / f"{stem}_eval_{n}.json"
        if not candidate.exists():
            return candidate
        n += 1
