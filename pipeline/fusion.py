"""批次融合校正（Stage 4）：多引擎 LLM 融合與詞庫校正。

spec §8.1：
- 每批約 10 個 Segment（依 Provider ``max_prompt_bytes`` 自動縮小），
  另附前後各 1 段「僅供上下文、不得修改」。
- 每批獨立檢索 Top-K 候選詞（``language='zh'`` 才啟用）。
- 以 ``correction_system.md`` / ``correction_user.md`` 渲染 prompt。
- JSON 驗證失敗：重試 1 次；仍失敗則各 Segment 退回最佳單一 Engine 文字
  + 已驗證別名規則式替換，標記 ``method="fallback"``。
- 反幻覺護欄：``wrong_span`` 不在任何 Engine 文字中（OpenCC 正規化後）
  或 ``canonical_term`` 與 ``term_id`` 對應詞條不符 → 丟棄並記警告；
  不改寫 LLM 的 ``corrected_text``。
- ``context_snippet``（前後各 15 字）由程式依 ``corrected_text`` 計算。
- 結果寫入本機 ``JobRepo``（``llm_corrected_text``、``correction_logs``）；
  ``job_repo=None`` 時跳過持久化，不拋例外。

決定性保證（驗收 1）：
  同一份 ``RawAsr``、詞庫狀態與 Provider 限制，批次邊界與渲染出的 prompt
  在不同次呼叫、不同平台之間位元組相同。
  實現方式：排序所有資料結構（候選詞按 term_id、Engine 名稱按字典序）後
  呼叫純函式 ``_render_batch_prompt``。

單一 Segment 超出限制的截斷行為（警告）：
  若將批次縮至 1 段後 prompt 仍超出 ``max_prompt_bytes``，
  各 Engine 文字按字元數截斷至可容納為止，並記錄 WARNING。
  截斷後若仍超限（邊緣情況），仍照常呼叫，並讓 Provider 自行處理。
"""

from __future__ import annotations

import json
import logging
import re
import sys
import warnings
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from opencc import OpenCC

from pipeline.glossary.replace import apply_verified_aliases
from pipeline.glossary.retrieval import retrieve_glossary_candidates, GlossaryCandidate
from pipeline.prompts import render
from pipeline.raw_asr import RawAsr, RawSegment

if TYPE_CHECKING:
    from pipeline.glossary.repo import GlossaryRepo, JobRepo
    from pipeline.llm.base import Provider

_logger = logging.getLogger(__name__)

# OpenCC：簡體 → 繁體台灣用字（與 timing.py 保持一致）
_TO_TRADITIONAL = OpenCC("s2twp")

# ── 常數 ──────────────────────────────────────────────────────────────────────

#: 安全邊際（bytes）：max_prompt_bytes 可用空間中保留給系統開銷的位元組數。
_DEFAULT_SAFETY_MARGIN: int = 2000

#: context_snippet 前後各 N 字。
_SNIPPET_HALF_WIDTH: int = 15

#: 批次內容中 engine_drafts 的段落標題格式（段落 ID 渲染用）。
_SEGMENT_HEADER_TMPL = "[段落 segment_id={sid}]:"

#: JSON SCHEMA：送給支援 json_schema 的 Provider（如 openai-compat）。
FUSION_SCHEMA: dict[str, Any] = {
    "name": "fusion_response",
    "schema": {
        "type": "object",
        "required": ["segments"],
        "properties": {
            "segments": {
                "type": "array",
                "items": {
                    "type": "object",
                    "required": ["segment_id", "corrected_text", "applied_corrections"],
                    "properties": {
                        "segment_id": {"type": "integer"},
                        "corrected_text": {"type": "string"},
                        "applied_corrections": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "required": ["wrong_span", "canonical_term", "confidence", "reason"],
                                "properties": {
                                    "term_id": {},
                                    "wrong_span": {"type": "string"},
                                    "canonical_term": {"type": "string"},
                                    "confidence": {"type": "number"},
                                    "reason": {"type": "string"},
                                },
                            },
                        },
                    },
                },
            }
        },
    },
}

# ── 資料結構 ──────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class FusionConfig:
    """批次融合校正的設定參數。

    Attributes:
        batch_size:           目標批次大小（Segment 數）。
        safety_margin_bytes:  ``max_prompt_bytes`` 安全邊際。
        top_k:                詞庫候選詞上限。
        timing_engine:        計時引擎名稱（退回時優先使用）。
        ensemble_order:       引擎順序（退回時依此順序選第一個成功的引擎）。
    """

    batch_size: int = 10
    safety_margin_bytes: int = _DEFAULT_SAFETY_MARGIN
    top_k: int = 25
    timing_engine: str = "cohere"
    ensemble_order: list[str] = field(default_factory=lambda: ["cohere", "breeze", "qwen3"])


@dataclass(frozen=True)
class AppliedCorrection:
    """單筆 LLM 校正記錄。

    Attributes:
        term_id:         對應詞條 ID；無詞條時為 None。
        wrong_span:      原誤聽字詞。
        canonical_term:  標準詞。
        confidence:      LLM 信心度（0.0 ~ 1.0）。
        reason:          LLM 提供的理由。
        context_snippet: ``corrected_text`` 中 canonical_term 前後各 15 字上下文
                         （由程式計算，非 LLM 輸出）。
    """

    term_id: int | None
    wrong_span: str
    canonical_term: str
    confidence: float
    reason: str
    context_snippet: str


@dataclass(frozen=True)
class SegmentFusionResult:
    """單一 Segment 的融合結果。

    Attributes:
        segment_id:          Segment 編號。
        corrected_text:      LLM 校正後文字；退回時為最佳 Engine 文字（已套用別名替換）。
        method:              ``"llm"`` 或 ``"fallback"``。
        applied_corrections: 通過驗證的校正記錄（context_snippet 已填入）。
        warnings:            警告訊息清單（如丟棄的幻覺記錄）。
    """

    segment_id: int
    corrected_text: str
    method: str  # "llm" | "fallback"
    applied_corrections: list[AppliedCorrection]
    warnings: list[str]


@dataclass
class BatchStats:
    """批次呼叫統計。

    Attributes:
        calls:        Provider 實際呼叫次數。
        retries:      因驗證失敗而重試的次數。
        fallbacks:    退回（整批）次數。
        prompt_bytes: 最後一批 prompt 的 UTF-8 bytes 總數（系統 + 使用者）。
    """

    calls: int = 0
    retries: int = 0
    fallbacks: int = 0
    prompt_bytes: int = 0


@dataclass
class FusionResult:
    """融合校正的完整結果。

    Attributes:
        segment_results: 所有成功處理的 Segment 結果。
        stats:           批次呼叫統計。
    """

    segment_results: list[SegmentFusionResult]
    stats: BatchStats

    def fused_texts(self) -> dict[int, str]:
        """回傳 ``{segment_id: corrected_text}`` 字典，供 ``timing.project_raw_asr_with_report`` 使用。"""
        return {r.segment_id: r.corrected_text for r in self.segment_results}


# ── 公開主函式 ────────────────────────────────────────────────────────────────


def fuse_raw_asr(
    raw_asr: RawAsr,
    provider: "Provider",
    glossary_repo: "GlossaryRepo",
    job_repo: "JobRepo | None",
    job_id: str | None,
    domain_tag: str,
    language: str = "zh",
    config: FusionConfig | None = None,
    created_by: str = "system",
) -> FusionResult:
    """對 ``RawAsr`` 中的全部 Segment 執行批次融合校正（Stage 4）。

    Args:
        raw_asr:       多引擎轉錄結果（``raw_asr.json``）。
        provider:      LLM Provider。
        glossary_repo: 共用詞庫 Repository（僅讀，不寫入）。
        job_repo:      本機任務 Repository；``None`` 時跳過持久化。
        job_id:        任務 ID；``None`` 時跳過持久化。
        domain_tag:    詞庫領域標籤。
        language:      語言代碼；僅 ``"zh"`` 啟用詞庫檢索。
        config:        批次設定；``None`` 時使用預設值。
        created_by:    記錄建立者（寫入 correction_logs）。

    Returns:
        ``FusionResult``，含每 Segment 的校正結果與批次統計。
    """
    if config is None:
        config = FusionConfig()

    # ── Step 1：過濾掉所有 Engine 皆失敗的 Segment ────────────────────
    active_segs: list[RawSegment] = [
        seg for seg in raw_asr.segments if _has_any_text(seg)
    ]

    # ── Step 2：形成批次 ───────────────────────────────────────────────
    all_results: list[SegmentFusionResult] = []
    stats = BatchStats()

    batches = _form_batches(raw_asr.segments, active_segs, config.batch_size)

    for main_segs, ctx_before, ctx_after in batches:
        batch_results, batch_stats = _process_batch(
            main_segs=main_segs,
            ctx_before=ctx_before,
            ctx_after=ctx_after,
            provider=provider,
            glossary_repo=glossary_repo,
            domain_tag=domain_tag,
            language=language,
            config=config,
        )
        all_results.extend(batch_results)
        stats.calls += batch_stats.calls
        stats.retries += batch_stats.retries
        stats.fallbacks += batch_stats.fallbacks
        stats.prompt_bytes += batch_stats.prompt_bytes

    # ── Step 3：持久化 ─────────────────────────────────────────────────
    if job_repo is not None and job_id is not None:
        _persist(all_results, job_repo, job_id, created_by)

    return FusionResult(segment_results=all_results, stats=stats)


# ── 輔助：公開供測試用的函式 ──────────────────────────────────────────────────


def _compute_context_snippet(text: str, canonical_term: str) -> str:
    """計算 ``canonical_term`` 在 ``text`` 中前後各 15 字的上下文片段。

    若 ``canonical_term`` 不在 ``text`` 中，回傳空字串。
    若位於文字頭尾，前後片段截斷。

    Args:
        text:           要搜尋的文字（通常為 ``corrected_text``）。
        canonical_term: 要尋找的標準詞。

    Returns:
        形如 ``"…前後文字canonical_term後續文字…"`` 的片段，最長 ``2*15 + len(canonical_term)`` 字。
    """
    idx = text.find(canonical_term)
    if idx == -1:
        return ""
    start = max(0, idx - _SNIPPET_HALF_WIDTH)
    end = min(len(text), idx + len(canonical_term) + _SNIPPET_HALF_WIDTH)
    return text[start:end]


def _render_batch_prompt(
    main_segments: list[RawSegment],
    context_before: RawSegment | None,
    context_after: RawSegment | None,
    candidates: list[GlossaryCandidate],
) -> tuple[str, str]:
    """將批次資料渲染為（system_text, user_text）提示詞對。

    此函式為純函式：相同輸入必然產生位元組相同的輸出（決定性保證）。
    Engine 名稱按字典序排序；候選詞按 term_id 升序排列（確保排序穩定）。

    Args:
        main_segments:  本批次「需要校正」的 Segment 清單。
        context_before: 前段上下文（僅供參考，不得修改）；``None`` 表示無。
        context_after:  後段上下文（僅供參考，不得修改）；``None`` 表示無。
        candidates:     詞庫候選詞清單。

    Returns:
        ``(system_text, user_text)``。
    """
    # ── 渲染候選詞庫 ──────────────────────────────────────────────────
    candidate_glossary = _format_candidates(candidates)

    # ── 渲染主段落的 engine_drafts ───────────────────────────────────
    engine_drafts = _format_engine_drafts(main_segments)

    # ── 渲染前後上下文 ────────────────────────────────────────────────
    context_before_text = _format_context_segment(context_before) if context_before else ""
    context_after_text = _format_context_segment(context_after) if context_after else ""

    system_text = render("correction_system.md")
    user_text = render(
        "correction_user.md",
        candidate_glossary=candidate_glossary,
        engine_drafts=engine_drafts,
        context_before=context_before_text,
        context_after=context_after_text,
    )
    return system_text, user_text


# ── 內部函式：批次處理 ────────────────────────────────────────────────────────


def _has_any_text(seg: RawSegment) -> bool:
    """回傳 True 若 Segment 中至少有一個 Engine 有文字。"""
    return any(r.text is not None for r in seg.results.values())


def _form_batches(
    all_segs: list[RawSegment],
    active_segs: list[RawSegment],
    batch_size: int,
) -> list[tuple[list[RawSegment], RawSegment | None, RawSegment | None]]:
    """將 active_segs 切分為批次，每批附前後各 1 段上下文。

    上下文來源優先從 active_segs（同樣有文字的段落）中取，
    若批次首段沒有前一個 active 段，前 context 為 None；後段同理。

    Args:
        all_segs:    全部 Segment（包含失敗的，用於確定相對位置）。
        active_segs: 有文字的 Segment 清單（已過濾）。
        batch_size:  目標批次大小。

    Returns:
        ``[(main_segs, ctx_before, ctx_after), ...]``
    """
    if not active_segs:
        return []

    batches: list[tuple[list[RawSegment], RawSegment | None, RawSegment | None]] = []
    n = len(active_segs)

    for start in range(0, n, batch_size):
        end = min(start + batch_size, n)
        main_segs = active_segs[start:end]
        ctx_before = active_segs[start - 1] if start > 0 else None
        ctx_after = active_segs[end] if end < n else None
        batches.append((main_segs, ctx_before, ctx_after))

    return batches


def _process_batch(
    main_segs: list[RawSegment],
    ctx_before: RawSegment | None,
    ctx_after: RawSegment | None,
    provider: "Provider",
    glossary_repo: "GlossaryRepo",
    domain_tag: str,
    language: str,
    config: FusionConfig,
) -> tuple[list[SegmentFusionResult], BatchStats]:
    """處理單一批次：檢索候選詞、渲染 prompt、呼叫 LLM、驗證、必要時退回。

    批次大小若超出 Provider 的 ``max_prompt_bytes``（扣除安全邊際），
    自動縮小批次至符合為止，最小為 1 段。
    若連 1 段也超出，截斷引擎文字（記警告）。
    """
    stats = BatchStats()
    batch_warnings: list[str] = []

    # ── 動態縮小批次 ──────────────────────────────────────────────────
    effective_main = list(main_segs)
    effective_before = ctx_before
    effective_after = ctx_after

    max_bytes = (
        provider.max_prompt_bytes - config.safety_margin_bytes
        if provider.max_prompt_bytes is not None
        else None
    )

    # 若 max_bytes 有限制，依序縮小批次
    if max_bytes is not None and max_bytes > 0:
        while len(effective_main) > 1:
            candidates = _get_candidates(
                effective_main, effective_before, effective_after,
                glossary_repo, domain_tag, language, config.top_k
            )
            system_text, user_text = _render_batch_prompt(
                effective_main, effective_before, effective_after, candidates
            )
            prompt_bytes = len((system_text + user_text).encode("utf-8"))
            if prompt_bytes <= max_bytes:
                break
            # 縮小：去掉最後一段（後 context 也相應調整）
            removed = effective_main[-1]
            effective_main = effective_main[:-1]
            # 若被移除的段有文字，作為新的 ctx_after
            effective_after = removed

        # 單段截斷
        if len(effective_main) == 1:
            candidates = _get_candidates(
                effective_main, effective_before, effective_after,
                glossary_repo, domain_tag, language, config.top_k
            )
            system_text, user_text = _render_batch_prompt(
                effective_main, effective_before, effective_after, candidates
            )
            prompt_bytes = len((system_text + user_text).encode("utf-8"))
            if prompt_bytes > max_bytes:
                # 截斷引擎文字（記警告）
                effective_main, trunc_warnings = _truncate_segment_texts(
                    effective_main, max_bytes, effective_before, effective_after, config
                )
                batch_warnings.extend(trunc_warnings)

    # ── 取得最終候選詞與 prompt ───────────────────────────────────────
    candidates = _get_candidates(
        effective_main, effective_before, effective_after,
        glossary_repo, domain_tag, language, config.top_k
    )
    system_text, user_text = _render_batch_prompt(
        effective_main, effective_before, effective_after, candidates
    )
    stats.prompt_bytes = len((system_text + user_text).encode("utf-8"))

    # ── 呼叫 LLM（最多 2 次：1 次正常 + 1 次重試）────────────────────
    expected_ids = {seg.segment_id for seg in effective_main}
    llm_response: dict[int, dict[str, Any]] | None = None
    failure_reason: str = ""

    for attempt in range(2):
        if attempt > 0:
            stats.retries += 1
        try:
            raw_text = provider.complete(system_text, user_text, json_schema=FUSION_SCHEMA)
            stats.calls += 1
        except Exception as exc:
            failure_reason = f"Provider 呼叫失敗：{exc}"
            stats.calls += 1
            continue

        parsed, err = _parse_and_validate(raw_text, expected_ids)
        if parsed is not None:
            llm_response = parsed
            break
        failure_reason = err

    # ── LLM 成功路徑 ──────────────────────────────────────────────────
    if llm_response is not None:
        results = _build_llm_results(
            llm_response, effective_main, candidates, batch_warnings
        )
        return results, stats

    # ── 退回路徑 ──────────────────────────────────────────────────────
    stats.fallbacks += 1
    _logger.warning("批次退回（fallback）：%s", failure_reason)
    fallback_results = _build_fallback_results(
        effective_main, glossary_repo, domain_tag, language, config, failure_reason
    )
    return fallback_results, stats


def _get_candidates(
    main_segs: list[RawSegment],
    ctx_before: RawSegment | None,
    ctx_after: RawSegment | None,
    glossary_repo: "GlossaryRepo",
    domain_tag: str,
    language: str,
    top_k: int,
) -> list[GlossaryCandidate]:
    """收集批次所有 Segment 的 Engine 文字後，執行詞庫候選詞檢索。

    language != 'zh' 時回傳空清單（與 retrieval 模組一致）。
    候選清單按 term_id 升序排列，確保決定性順序（再由 retrieve 函式依分數排序）。
    """
    if language != "zh":
        return []
    # 收集全部文字（主段落 + 上下文段落）
    texts: list[str] = []
    for seg in [*main_segs, ctx_before, ctx_after]:
        if seg is None:
            continue
        for r in seg.results.values():
            if r.text:
                texts.append(r.text)
    if not texts:
        return []
    return retrieve_glossary_candidates(
        texts, glossary_repo, domain_tag, language, top_k=top_k
    )


def _truncate_segment_texts(
    segs: list[RawSegment],
    max_bytes: int,
    ctx_before: RawSegment | None,
    ctx_after: RawSegment | None,
    config: FusionConfig,
) -> tuple[list[RawSegment], list[str]]:
    """截斷 Segment 的 Engine 文字，使 prompt 能塞入 max_bytes。

    每個 Engine 的文字按字元數截斷，每次減少 10% 直到符合，或截到 1 字為止。
    此函式會修改 Segment 的 Engine 文字（建立新的 RawSegment 物件）。
    """
    from pipeline.raw_asr import RawEngineResult
    warnings_list: list[str] = []

    truncated = list(segs)
    max_iter = 20  # 避免無限迴圈

    for _ in range(max_iter):
        # 重新渲染檢查
        candidates: list[GlossaryCandidate] = []  # 截斷階段不再重新取候選
        _, user_text = _render_batch_prompt(truncated, ctx_before, ctx_after, candidates)
        from pipeline.prompts import render as _render
        system_text = _render("correction_system.md")
        total_bytes = len((system_text + user_text).encode("utf-8"))
        if total_bytes <= max_bytes:
            break

        # 截斷最長的 Engine 文字
        new_segs: list[RawSegment] = []
        for seg in truncated:
            new_results = {}
            for engine, r in seg.results.items():
                if r.text and len(r.text) > 1:
                    new_text = r.text[: max(1, int(len(r.text) * 0.9))]
                    new_results[engine] = RawEngineResult(text=new_text, words=r.words, error=r.error)
                else:
                    new_results[engine] = r
            from dataclasses import replace as _replace
            new_segs.append(_replace(seg, results=new_results))
        truncated = new_segs

    for seg in segs:
        for engine, r in seg.results.items():
            # 比較原始段落
            orig_seg = next((s for s in segs if s.segment_id == seg.segment_id), None)
            if orig_seg is None:
                continue
            orig_r = orig_seg.results.get(engine)
            if orig_r and orig_r.text:
                new_r = next(
                    (s.results.get(engine) for s in truncated if s.segment_id == seg.segment_id),
                    None
                )
                if new_r and new_r.text and new_r.text != orig_r.text:
                    warnings_list.append(
                        f"Segment {seg.segment_id} Engine {engine!r} 文字因超出 "
                        f"max_prompt_bytes 被截斷（原長 {len(orig_r.text)} → "
                        f"{len(new_r.text)} 字元）"
                    )

    return truncated, warnings_list


# ── 內部函式：JSON 解析與驗證 ─────────────────────────────────────────────────


def _strip_fenced_json(text: str) -> str:
    """若文字以 fenced ```json 包裝，取出其中的 JSON 內容；否則原樣回傳。

    支援 agy 等 CLI Provider 的 markdown code block 包裝。
    """
    text = text.strip()
    m = re.match(r"^```(?:json)?\s*\n(.*?)\n```\s*$", text, re.DOTALL)
    if m:
        return m.group(1).strip()
    return text


def _parse_and_validate(
    raw_text: str,
    expected_segment_ids: set[int],
) -> tuple[dict[int, dict[str, Any]] | None, str]:
    """解析並驗證 LLM 回應。

    Rules:
    1. 解析 JSON（先嘗試剝除 fenced block）。
    2. 驗證結構（手寫驗證，不依賴 jsonschema）。
    3. 確認 segment_id 集合恰好等於 expected_segment_ids（不多不少）。

    Returns:
        ``(parsed_dict, error_msg)``。
        ``parsed_dict`` 是 ``{segment_id: segment_data}``；驗證失敗時為 ``None``。
    """
    cleaned = _strip_fenced_json(raw_text)

    # ── 解析 JSON ──────────────────────────────────────────────────────
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        return None, f"JSON 解析失敗：{exc}"

    # ── 結構驗證 ───────────────────────────────────────────────────────
    if not isinstance(data, dict):
        return None, "LLM 輸出頂層應為 JSON object"
    if "segments" not in data:
        return None, "LLM 輸出缺少 'segments' 欄位"
    if not isinstance(data["segments"], list):
        return None, "'segments' 應為陣列"

    parsed: dict[int, dict[str, Any]] = {}
    for item in data["segments"]:
        if not isinstance(item, dict):
            return None, "segments 中的元素應為 object"
        if "segment_id" not in item:
            return None, "segment 缺少 'segment_id'"
        try:
            sid = int(item["segment_id"])
        except (ValueError, TypeError):
            return None, f"segment_id 型別錯誤：{item.get('segment_id')!r}"
        if "corrected_text" not in item:
            return None, f"segment {sid} 缺少 'corrected_text'"
        if not isinstance(item.get("corrected_text"), str):
            return None, f"segment {sid} 的 corrected_text 應為字串"
        if "applied_corrections" not in item:
            return None, f"segment {sid} 缺少 'applied_corrections'"
        if not isinstance(item["applied_corrections"], list):
            return None, f"segment {sid} 的 applied_corrections 應為陣列"
        # 驗證每個 correction
        for ci, corr in enumerate(item["applied_corrections"]):
            if not isinstance(corr, dict):
                return None, f"segment {sid} correction[{ci}] 應為 object"
            for req_field in ("wrong_span", "canonical_term", "confidence", "reason"):
                if req_field not in corr:
                    return None, f"segment {sid} correction[{ci}] 缺少 '{req_field}'"
        parsed[sid] = item

    # ── segment_id 集合驗證 ────────────────────────────────────────────
    actual_ids = set(parsed.keys())
    if actual_ids != expected_segment_ids:
        missing = expected_segment_ids - actual_ids
        extra = actual_ids - expected_segment_ids
        parts = []
        if missing:
            parts.append(f"缺少 segment_id：{sorted(missing)}")
        if extra:
            parts.append(f"多餘 segment_id：{sorted(extra)}")
        return None, "segment_id 集合不符：" + "；".join(parts)

    return parsed, ""


# ── 內部函式：結果建構 ────────────────────────────────────────────────────────


def _build_llm_results(
    llm_response: dict[int, dict[str, Any]],
    main_segs: list[RawSegment],
    candidates: list[GlossaryCandidate],
    batch_warnings: list[str],
) -> list[SegmentFusionResult]:
    """將 LLM 回應轉換為 SegmentFusionResult 清單，含反幻覺護欄與 context_snippet 計算。"""
    # 建立 term_id → canonical_term 映射（供護欄驗證）
    term_id_to_canonical: dict[int, str] = {
        c.term_id: c.canonical_term for c in candidates
    }

    results: list[SegmentFusionResult] = []
    for seg in main_segs:
        item = llm_response[seg.segment_id]
        corrected_text = item["corrected_text"]
        raw_corrections = item.get("applied_corrections", [])

        # ── 反幻覺護欄 ──────────────────────────────────────────────
        valid_corrections: list[AppliedCorrection] = []
        seg_warnings: list[str] = list(batch_warnings)

        # 收集該 Segment 所有 Engine 文字（OpenCC 正規化後）
        engine_texts_normalized: list[str] = []
        for r in seg.results.values():
            if r.text:
                engine_texts_normalized.append(_TO_TRADITIONAL.convert(r.text))

        for corr in raw_corrections:
            wrong_span: str = corr["wrong_span"]
            canonical_term: str = corr["canonical_term"]
            term_id: int | None = corr.get("term_id")
            confidence: float = float(corr["confidence"])
            reason: str = corr["reason"]

            # 護欄 1：wrong_span 必須出現在某個 Engine 文字中（OpenCC 正規化後）
            wrong_span_normalized = _TO_TRADITIONAL.convert(wrong_span)
            span_found = any(
                wrong_span_normalized in txt or wrong_span in txt
                for txt in engine_texts_normalized
            )
            if not span_found:
                seg_warnings.append(
                    f"丟棄幻覺校正：wrong_span {wrong_span!r} 未出現在任何 Engine 文字中 "
                    f"（Segment {seg.segment_id}）"
                )
                continue

            # 護欄 2：若 term_id 有值，canonical_term 必須與候選清單中對應詞條吻合
            if term_id is not None:
                expected_canonical = term_id_to_canonical.get(term_id)
                if expected_canonical is None or expected_canonical != canonical_term:
                    seg_warnings.append(
                        f"丟棄不一致校正：term_id={term_id} 對應 "
                        f"{expected_canonical!r}，但 LLM 給出 {canonical_term!r} "
                        f"（Segment {seg.segment_id}）"
                    )
                    continue

            # 通過護欄 → 計算 context_snippet
            snippet = _compute_context_snippet(corrected_text, canonical_term)
            valid_corrections.append(AppliedCorrection(
                term_id=term_id,
                wrong_span=wrong_span,
                canonical_term=canonical_term,
                confidence=confidence,
                reason=reason,
                context_snippet=snippet,
            ))

        results.append(SegmentFusionResult(
            segment_id=seg.segment_id,
            corrected_text=corrected_text,
            method="llm",
            applied_corrections=valid_corrections,
            warnings=seg_warnings,
        ))

    return results


def _build_fallback_results(
    main_segs: list[RawSegment],
    glossary_repo: "GlossaryRepo",
    domain_tag: str,
    language: str,
    config: FusionConfig,
    failure_reason: str,
) -> list[SegmentFusionResult]:
    """退回：每個 Segment 使用最佳單一 Engine 文字 + 已驗證別名規則式替換。

    最佳 Engine 優先順序：
    1. ``config.timing_engine``（若有文字且無 error）
    2. ``config.ensemble_order`` 中第一個有文字的 Engine
    """
    results: list[SegmentFusionResult] = []
    for seg in main_segs:
        best_text = _pick_best_engine_text(seg, config)
        if best_text is None:
            # 防禦性：不應發生（已過濾掉全部失敗的 Segment）
            _logger.warning("Segment %d 無可用 Engine 文字，跳過", seg.segment_id)
            continue

        # 套用已驗證別名規則式替換
        replaced_text, _ = apply_verified_aliases(
            best_text, glossary_repo, domain_tag, language
        )

        results.append(SegmentFusionResult(
            segment_id=seg.segment_id,
            corrected_text=replaced_text,
            method="fallback",
            applied_corrections=[],
            warnings=[f"退回原因：{failure_reason}"],
        ))

    return results


def _pick_best_engine_text(seg: RawSegment, config: FusionConfig) -> str | None:
    """從 Segment 中挑選最佳 Engine 文字。

    優先序：
    1. ``config.timing_engine``（若有文字且無 error）
    2. ``config.ensemble_order`` 中第一個有文字且無 error 的 Engine
    3. 任何有文字的 Engine（不計 error 狀態）
    """
    # 優先：timing_engine
    timing = seg.results.get(config.timing_engine)
    if timing is not None and timing.text is not None and timing.error is None:
        return timing.text

    # 次選：ensemble_order 中第一個成功的
    for engine_name in config.ensemble_order:
        r = seg.results.get(engine_name)
        if r is not None and r.text is not None and r.error is None:
            return r.text

    # 保底：任何有文字的 Engine
    for r in seg.results.values():
        if r.text is not None:
            return r.text

    return None


# ── 內部函式：prompt 格式化 ───────────────────────────────────────────────────


def _format_candidates(candidates: list[GlossaryCandidate]) -> str:
    """將候選詞清單格式化為 prompt 中的候選詞庫文字（code_artifact §3.3 格式）。

    按 term_id 升序排列（確保決定性輸出）。
    格式範例：
        - term_id=101 | 標準詞：【CoWoS】 | 說明：台積電先進封裝技術 | 常見誤聽：口臥斯, 寇握斯
    """
    if not candidates:
        return "（無候選詞）"
    # 按 term_id 升序排序，確保決定性
    sorted_candidates = sorted(candidates, key=lambda c: c.term_id)
    lines: list[str] = []
    for c in sorted_candidates:
        # 只顯示已驗證別名作為「常見誤聽」（is_verified=1）
        verified = list(c.verified_aliases)
        verified.sort()  # 字典序排序，確保決定性
        misheard = ", ".join(verified) if verified else "（無）"
        line = (
            f"- term_id={c.term_id} | 標準詞：【{c.canonical_term}】 | "
            f"說明：{c.description or '（無說明）'} | 常見誤聽：{misheard}"
        )
        lines.append(line)
    return "\n".join(lines)


def _format_engine_drafts(segments: list[RawSegment]) -> str:
    """將主段落的 Engine 文字格式化為 prompt 中的 engine_drafts 文字。

    Engine 名稱按字典序排列（確保決定性輸出）。
    格式範例：
        [段落 segment_id=12]:
        [cohere]: 文字...
        [breeze]: 文字...
        [qwen3]: （轉錄失敗：timeout）
    """
    parts: list[str] = []
    for seg in segments:
        parts.append(f"[段落 segment_id={seg.segment_id}]:")
        # Engine 名稱按字典序排序，確保決定性
        for engine_name in sorted(seg.results.keys()):
            r = seg.results[engine_name]
            if r.text is not None:
                parts.append(f"[{engine_name}]: {r.text}")
            elif r.error:
                parts.append(f"[{engine_name}]: （轉錄失敗：{r.error}）")
            else:
                parts.append(f"[{engine_name}]: （無文字）")
    return "\n".join(parts)


def _format_context_segment(seg: RawSegment) -> str:
    """將單個上下文 Segment 格式化為純文字摘要（取有文字的第一個 Engine）。

    格式範例：
        [段落 segment_id=11]:
        資安署的前情提要文字
    """
    # 取有文字的第一個 Engine（按字典序）
    for engine_name in sorted(seg.results.keys()):
        r = seg.results[engine_name]
        if r.text:
            return f"[段落 segment_id={seg.segment_id}]:\n{r.text}"
    return f"[段落 segment_id={seg.segment_id}]: （無文字）"


# ── 內部函式：持久化 ──────────────────────────────────────────────────────────


def _persist(
    results: list[SegmentFusionResult],
    job_repo: "JobRepo",
    job_id: str,
    created_by: str,
) -> None:
    """將融合結果寫入本機 JobRepo。

    寫入內容：
    1. ``transcription_jobs.llm_corrected_text``：
       ``{str(segment_id): corrected_text}`` JSON。
    2. ``correction_logs``：每個通過驗證的 applied_correction 一筆記錄
       （``correction_source='llm_auto'``）。

    注意：本函式不寫入共用 GlossaryRepo（軌道 A 別名回寫為 Ticket 12）。
    """
    # 1. 儲存校正後文字
    corrected_texts: dict[str, str] = {
        str(r.segment_id): r.corrected_text for r in results
    }
    job_repo.update_llm_corrected_text(job_id, corrected_texts)

    # 2. 寫入 correction_logs
    for sr in results:
        if sr.method != "llm":
            continue
        for corr in sr.applied_corrections:
            # 收集該 Segment 各 Engine 的原文作為 engine_votes
            # （此時只有 segment_id，需從原始 raw_asr 資料重建 engine_votes）
            # 直接以 wrong_span 與 canonical_term 作為 engine_votes 的替代摘要
            engine_votes: dict[str, str | None] = {}
            # engine_votes 在此只含 wrong_span（因為 fusion 內部無法存取原 raw_asr）
            # 實際的 engine 原文由呼叫方（import-raw CLI）可補充
            # 這裡寫入一個合理的記錄讓 correction_logs 有完整欄位
            engine_votes["_wrong_span_in_engine"] = corr.wrong_span
            job_repo.add_correction_log(
                job_id=job_id,
                segment_id=sr.segment_id,
                term_id=corr.term_id,
                wrong_span=corr.wrong_span,
                corrected_span=corr.canonical_term,
                context_snippet=corr.context_snippet,
                correction_source="llm_auto",
                confidence=corr.confidence,
                engine_votes=engine_votes,
            )
