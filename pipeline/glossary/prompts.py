"""
Stage 1 提示詞編譯（Ticket 10）。

提供 ``build_pre_asr_prompts`` 函式，依詞庫內容編譯各 ASR 引擎專屬提示詞，
輸出 ``AsrPrompts`` 資料結構，可序列化為 ``asr_prompts.json``（§7.1）。

排序規則：``priority_weight * ln(hit_count + 2)``，降序；同分時 term_id 升序。
只取 ``status='active'`` 的詞條；未驗證別名（is_verified=0）不納入。

Token 估計規則（Whisper BPE 保守上界）：
  優先使用 ``transformers.WhisperTokenizerFast``（若可匯入）。
  退回方案：每個字元計 1 token（CJK 與 ASCII 皆然）。
  此為上界估計，確保不超過 200 token 預算時不會低估。
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any

from pipeline.prompts import render

if TYPE_CHECKING:
    from pipeline.engines.base import EnginePrompt
    from pipeline.glossary.repo import GlossaryRepo

# ── 常數 ──────────────────────────────────────────────────────────────────

_BREEZE_TOKEN_BUDGET = 200    # Whisper initial_prompt 上限
_QWEN3_TERM_MIN = 30          # qwen3 詞條數下限（若詞庫本身不足則取全部）
_QWEN3_TERM_MAX = 45          # qwen3 詞條數上限
_SCHEMA_VERSION = 1


# ── Token 估計器 ──────────────────────────────────────────────────────────


def _try_load_whisper_tokenizer():
    """嘗試載入 WhisperTokenizerFast；失敗回傳 None。"""
    try:
        from transformers import WhisperTokenizerFast  # type: ignore[import]
        # 只載入 tokenizer config，不下載完整模型
        return WhisperTokenizerFast.from_pretrained(
            "openai/whisper-large-v3-turbo",
            local_files_only=False,
        )
    except Exception:
        return None


# 模組層級快取（同一程序內只載入一次）
_tokenizer_cache: list[Any] = []  # list 避免 None 判斷歧義


def _get_tokenizer():
    """取得快取的 tokenizer 或 None。"""
    if not _tokenizer_cache:
        _tokenizer_cache.append(_try_load_whisper_tokenizer())
    return _tokenizer_cache[0]


def estimate_tokens(text: str) -> int:
    """估計文字的 Whisper tokenizer token 數（保守上界）。

    策略（依序）：
    1. 若 ``transformers.WhisperTokenizerFast`` 可用，以實際 tokenizer 計算。
    2. 退回保守字元計數：每個字元計 1 token（CJK 一字一 token 準確；
       ASCII 高估約 4 倍，確保不低估預算消耗）。

    Args:
        text: 待計算的文字。

    Returns:
        估計的 token 數（整數，≥ 實際 token 數）。
    """
    tok = _get_tokenizer()
    if tok is not None:
        try:
            # 只計提示文字本身；特殊 token（<|startoftranscript|> 等）由引擎另外加上
            return len(tok.encode(text, add_special_tokens=False))
        except Exception:
            pass
    # 保守退回方案：每個字元計 1 token
    return len(text)


# ── 資料結構 ─────────────────────────────────────────────────────────────


@dataclass
class TermEntry:
    """提示詞中的詞條摘要（不含會議內容）。

    Attributes:
        term_id: 對應 glossary_terms.id。
        canonical_term: 標準詞。
    """
    term_id: int
    canonical_term: str


@dataclass
class AsrPrompts:
    """各 ASR 引擎的提示詞套組（§7.1）。

    Attributes:
        schema_version: 格式版本（固定為 1）。
        domain_tag: 詞庫領域標籤。
        language: 語言代碼（目前僅 ``"zh"`` 有效）。
        generated_at: 編譯時間（ISO 8601，含時區）。
        prompts: 各引擎提示詞文字（None 表示該引擎不支援注入）。
        terms: 納入提示詞的詞條清單（僅含 term_id 與 canonical_term）。
    """
    schema_version: int
    domain_tag: str
    language: str
    generated_at: str
    prompts: dict[str, str | None]
    terms: list[TermEntry] = field(default_factory=list)
    prompt_terms: list[str] = field(default_factory=list)
    prompt_terms_by_engine: dict[str, list[str]] = field(default_factory=dict)

    # ── 序列化 ────────────────────────────────────────────────────────

    def to_json(self) -> str:
        """序列化為符合 §7.1 格式的 JSON 字串。"""
        obj: dict[str, Any] = {
            "schema_version": self.schema_version,
            "domain_tag": self.domain_tag,
            "language": self.language,
            "generated_at": self.generated_at,
            "prompts": self.prompts,
            "terms": [
                {"term_id": t.term_id, "canonical_term": t.canonical_term}
                for t in self.terms
            ],
            "prompt_terms": self.prompt_terms,
        }
        if self.prompt_terms_by_engine:
            obj["prompt_terms_by_engine"] = self.prompt_terms_by_engine
        return json.dumps(obj, ensure_ascii=False, indent=2)

    @classmethod
    def from_json(cls, text: str) -> "AsrPrompts":
        """從 JSON 字串還原 AsrPrompts；驗證 schema_version == 1。

        Raises:
            ValueError: schema_version 不符或必要欄位缺失時。
        """
        obj = json.loads(text)
        if obj.get("schema_version") != 1:
            raise ValueError(
                f"不支援的 schema_version：{obj.get('schema_version')}"
            )
        try:
            terms = [
                TermEntry(term_id=t["term_id"], canonical_term=t["canonical_term"])
                for t in obj.get("terms", [])
            ]
            return cls(
                schema_version=obj["schema_version"],
                domain_tag=obj["domain_tag"],
                language=obj["language"],
                generated_at=obj["generated_at"],
                prompts=obj["prompts"],
                terms=terms,
                prompt_terms=list(obj.get("prompt_terms", [])),
                prompt_terms_by_engine={
                    str(name): list(terms)
                    for name, terms in obj.get("prompt_terms_by_engine", {}).items()
                },
            )
        except KeyError as exc:
            raise ValueError(f"asr_prompts.json 缺少必要欄位：{exc}") from exc


# ── 核心函式 ──────────────────────────────────────────────────────────────


def _ranked_prompt_terms(ranked: list) -> list[str]:
    """依排序保留完整去重標準詞，供 Gemini custom_vocabulary 使用。"""
    return list(dict.fromkeys(
        term.canonical_term for term, _aliases in ranked[:1000]
        if term.canonical_term
    ))


def build_pre_asr_prompts(
    repo: "GlossaryRepo",
    domain_tag: str,
    language: str = "zh",
    limit: int = 30,
) -> AsrPrompts:
    """依詞庫內容編譯各 ASR 引擎專屬提示詞（Stage 1）。

    排序規則：``priority_weight * ln(hit_count + 2)``，降序；
    同分時依 term_id 升序（確保排序結果確定性）。

    非中文語境（``language != "zh"``）：所有提示詞設為 None、terms 為空清單，
    因為詞庫目前僅支援中文。

    Args:
        repo: GlossaryRepo 實作。
        domain_tag: 詞庫領域標籤。
        language: 語言代碼。
        limit: 最多取幾個詞條（預設 30）。

    Returns:
        AsrPrompts 實例（不含任何會議內容）。
    """
    generated_at = datetime.now(tz=timezone.utc).astimezone().isoformat()

    # 非中文語境：保留本機引擎既有空提示詞契約，但雲端仍可使用該語言詞庫。
    if language != "zh":
        query_languages = ("zh", "en") if language == "auto" else (language,)
        cloud_ranked = sorted(
            [
                pair
                for query_language in query_languages
                for status in ("active", "candidate")
                for pair in repo.list_terms_with_aliases(
                    domain_tag=domain_tag, language=query_language, status=status
                )
            ],
            key=lambda ta: (-(ta[0].priority_weight * math.log(ta[0].hit_count + 2)), ta[0].id),
        )
        cloud_terms = _ranked_prompt_terms(cloud_ranked)
        cloud_prompt = (
            render("asr_breeze.txt", vocabulary="、".join(cloud_terms))
            if cloud_terms else None
        )
        return AsrPrompts(
            schema_version=_SCHEMA_VERSION,
            domain_tag=domain_tag,
            language=language,
            generated_at=generated_at,
            prompts={
                "breeze": None, "qwen3": None, "cohere": None, "whisper": None,
                "openai-audio-compat": cloud_prompt,
            },
            terms=[],
            prompt_terms=cloud_terms,
        )

    # ── 取得 active 與 candidate 詞條 ─────────────────────────────────
    # candidate 只由軌道 B（人工定稿）建立（軌道 A 不建新詞），屬人工確認過的詞，
    # 應立即進入下次轉錄的提示詞（spec §9.3、ticket 14 跨次演進驗收）。
    terms_with_aliases = [
        pair
        for status in ("active", "candidate")
        for pair in repo.list_terms_with_aliases(
            domain_tag=domain_tag, language=language, status=status
        )
    ]

    # ── 計算排序分數 ──────────────────────────────────────────────────
    def _score(term) -> float:
        """排序分數：priority_weight * ln(hit_count + 2)。"""
        return term.priority_weight * math.log(term.hit_count + 2)

    ranked = sorted(
        [(t, aliases) for t, aliases in terms_with_aliases],
        key=lambda ta: (-_score(ta[0]), ta[0].id),
    )

    # ── 截取 limit 個詞條（用於 qwen3） ──────────────────────────────
    qwen3_count = min(len(ranked), _QWEN3_TERM_MAX)
    qwen3_terms = ranked[:qwen3_count]

    # ── breeze：截斷到 ≤ 200 tokens ──────────────────────────────────
    breeze_terms = _truncate_to_token_budget(ranked, limit)

    # ── 組合詞彙字串 ──────────────────────────────────────────────────
    def _vocab_str(term_list: list) -> str:
        return "、".join(t.canonical_term for t, _ in term_list)

    # ── 渲染提示詞 ────────────────────────────────────────────────────
    if breeze_terms:
        breeze_prompt: str | None = render(
            "asr_breeze.txt", vocabulary=_vocab_str(breeze_terms)
        )
        # 二次確認 token 數（理論上 _truncate_to_token_budget 已確保）
        if estimate_tokens(breeze_prompt) > _BREEZE_TOKEN_BUDGET:
            breeze_prompt = None  # 保護性退化
    else:
        breeze_prompt = None

    if qwen3_terms:
        qwen3_prompt: str | None = render(
            "asr_qwen3.txt", vocabulary=_vocab_str(qwen3_terms)
        )
    else:
        qwen3_prompt = None

    # ── 彙整 terms（取所有已選詞條的聯集，依 term_id 排序） ───────────
    all_selected_ids = {t.id for t, _ in (breeze_terms + qwen3_terms)}
    term_entries = [
        TermEntry(term_id=t.id, canonical_term=t.canonical_term)
        for t, _ in ranked
        if t.id in all_selected_ids
    ]

    return AsrPrompts(
        schema_version=_SCHEMA_VERSION,
        domain_tag=domain_tag,
        language=language,
        generated_at=generated_at,
        prompts={
            "breeze": breeze_prompt,
            "qwen3": qwen3_prompt,
            "cohere": None,     # cohere 不支援詞彙注入
            "whisper": breeze_prompt,  # whisper 使用同一範本（§5.4）
            "openai-audio-compat": breeze_prompt,
        },
        terms=term_entries,
        prompt_terms=_ranked_prompt_terms(ranked),
    )


def _truncate_to_token_budget(
    ranked: list,
    limit: int,
) -> list:
    """從高分開始取詞條，直到加入下一個詞條會超過 token 預算（200 tokens）。

    優先保留高分詞條，從低分詞開始截斷。
    同時受 limit 上限限制。

    Args:
        ranked: 已排序的 (GlossaryTerm, aliases) 清單。
        limit: 最多取幾個詞條。

    Returns:
        符合 token 預算的詞條清單（高分在前）。
    """
    # 先計算固定部分的 token 數（模板去掉 {vocabulary} 的部分）
    # 範本：「繁體中文逐字稿。相關專業術語包含：{vocabulary}。」
    # 固定部分：「繁體中文逐字稿。相關專業術語包含：。」
    try:
        fixed_text = render("asr_breeze.txt", vocabulary="")
    except Exception:
        fixed_text = "繁體中文逐字稿。相關專業術語包含：。"
    fixed_tokens = estimate_tokens(fixed_text)
    budget = _BREEZE_TOKEN_BUDGET - fixed_tokens

    selected: list = []
    used_tokens = 0

    for idx, (term, aliases) in enumerate(ranked):
        if idx >= limit:
            break
        # 每個詞條貢獻：term + 分隔符「、」（最後一個不加分隔符，保守計入）
        term_tokens = estimate_tokens(term.canonical_term) + estimate_tokens("、")
        if used_tokens + term_tokens <= budget:
            selected.append((term, aliases))
            used_tokens += term_tokens
        # 超出預算則停止（排序已由高到低，低分詞條優先被截斷）

    return selected


# ── 引擎提示詞映射 ────────────────────────────────────────────────────────


def to_engine_prompts(
    asr_prompts: AsrPrompts,
    engine_names: list[str] | None = None,
) -> "dict[str, EnginePrompt | None]":
    """將 AsrPrompts 轉換為各引擎可直接使用的 EnginePrompt 映射。

    - ``cohere``：None（不支援）。
    - ``breeze``、``whisper``：EnginePrompt(text=breeze_prompt)；若文字為 None 則回傳 None。
    - ``qwen3``：EnginePrompt(text=qwen3_prompt)；若文字為 None 則回傳 None。

    Args:
        asr_prompts: 已編譯的 AsrPrompts 實例。

    Returns:
        engine_name → EnginePrompt | None 的映射。
    """
    from pipeline.engines.base import EnginePrompt

    def _ep(key: str) -> "EnginePrompt | None":
        text = asr_prompts.prompts.get(key)
        if text is None:
            return None
        return EnginePrompt(text=text)

    result = {
        "breeze": _ep("breeze"),
        "qwen3": _ep("qwen3"),
        "cohere": None,
        "whisper": _ep("whisper"),
    }
    for name in engine_names or []:
        if name.startswith("asr:"):
            result[name] = EnginePrompt(
                text=asr_prompts.prompts.get(
                    name,
                    asr_prompts.prompts.get("openai-audio-compat"),
                ),
                terms=list(asr_prompts.prompt_terms_by_engine.get(
                    name,
                    asr_prompts.prompt_terms,
                )),
            )
    return result
