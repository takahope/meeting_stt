"""
規則式別名替換（Ticket 10）。

提供 ``apply_verified_aliases`` 函式，以已驗證別名（is_verified=1）
對文字執行最長優先、不重疊的規則式替換。

反目標（spec §3）：
  - 未驗證別名（is_verified=0）絕不觸發替換。
  - 1 個字元長度的別名絕不自動替換。
  - 已是標準詞的位置絕不再套用別名替換（避免連鎖變形）。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Sequence, Union

if TYPE_CHECKING:
    from pipeline.glossary.repo import GlossaryRepo


# ── 資料結構 ─────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Replacement:
    """單筆替換記錄。

    Attributes:
        alias: 被替換的別名文字。
        canonical: 替換後的標準詞。
        position: 別名在原始文字中的起始字元索引。
    """
    alias: str
    canonical: str
    position: int


# ── 型別別名 ──────────────────────────────────────────────────────────────

# alias_list 形式：[(alias_text, canonical_term), ...]
AliasList = Sequence[tuple[str, str]]
RepoOrAliases = Union["GlossaryRepo", AliasList]


# ── 核心函式 ──────────────────────────────────────────────────────────────


def apply_verified_aliases(
    text: str,
    repo_or_aliases: RepoOrAliases,
    domain_tag: str,
    language: str = "zh",
) -> tuple[str, list[Replacement]]:
    """以已驗證別名對文字進行規則式替換，回傳替換後文字與替換記錄。

    規則：
    1. 只使用 ``is_verified=1`` 的別名；未驗證別名完全不參與。
    2. 1 個字元長度的別名跳過（避免誤替換常見字）。
    3. 以貪婪最長優先從左到右掃描：
       a. 若當前位置存在某個標準詞（canonical term），直接略過（保護已正確詞）。
       b. 否則嘗試最長別名優先匹配；命中則替換並跳過整段。
    4. ``language != "zh"`` 時直接回傳原文與空清單（詞庫目前僅支援中文）。

    Args:
        text: 待替換的文字。
        repo_or_aliases: GlossaryRepo 或已備妥的 (alias_text, canonical_term) 清單。
        domain_tag: 詞庫領域標籤（僅 repo 路徑使用）。
        language: 語言代碼。

    Returns:
        (替換後文字, 替換記錄清單)。
    """
    if language != "zh":
        return text, []

    # ── 取得別名清單 ──────────────────────────────────────────────────
    alias_pairs: list[tuple[str, str]]  # (alias_text, canonical_term)
    canonical_terms_set: set[str]

    if _is_repo(repo_or_aliases):
        alias_pairs, canonical_terms_set = _load_from_repo(repo_or_aliases, domain_tag, language)
    else:
        alias_pairs = [(a, c) for a, c in repo_or_aliases]
        canonical_terms_set = {c for _, c in alias_pairs}

    # ── 過濾：1 字元別名不替換 ────────────────────────────────────────
    alias_pairs = [(a, c) for a, c in alias_pairs if len(a) > 1]

    if not alias_pairs:
        return text, []

    # ── 排序：別名由長到短（最長優先） ────────────────────────────────
    alias_pairs.sort(key=lambda ac: -len(ac[0]))

    # ── 排序標準詞：由長到短（掃描時優先保護較長的標準詞） ──────────
    canonical_sorted = sorted(canonical_terms_set, key=len, reverse=True)

    # ── 貪婪掃描 ─────────────────────────────────────────────────────
    result_parts: list[str] = []
    replacements: list[Replacement] = []
    i = 0
    n = len(text)

    while i < n:
        # 路徑 A：此位置已是標準詞 → 保護，跳過整個標準詞
        canonical_hit = _match_canonical(text, i, canonical_sorted)
        if canonical_hit:
            result_parts.append(canonical_hit)
            i += len(canonical_hit)
            continue

        # 路徑 B：嘗試最長別名匹配
        matched = False
        for alias_text, canonical in alias_pairs:
            if text[i : i + len(alias_text)] == alias_text:
                result_parts.append(canonical)
                replacements.append(Replacement(alias=alias_text, canonical=canonical, position=i))
                i += len(alias_text)
                matched = True
                break

        if not matched:
            result_parts.append(text[i])
            i += 1

    return "".join(result_parts), replacements


# ── 輔助函式 ──────────────────────────────────────────────────────────────


def _is_repo(obj: object) -> bool:
    """判斷 obj 是否為 GlossaryRepo 實例（鴨子型別：有 list_terms_with_aliases 方法）。"""
    return callable(getattr(obj, "list_terms_with_aliases", None))


def _load_from_repo(
    repo: "GlossaryRepo",
    domain_tag: str,
    language: str,
) -> tuple[list[tuple[str, str]], set[str]]:
    """從 repo 載入 is_verified=1 的別名與全部標準詞。

    同時載入 ``active`` 與 ``candidate`` 狀態的詞條：
    - ``is_verified=1`` 的別名無論詞條狀態均參與規則式替換（spec §9.3：
      軌道 B 建立的 candidate 詞條其已驗證別名應立即生效）。
    - ``canonical_terms_set`` 保護集合含兩種狀態的標準詞，
      避免已正確的詞被反覆替換。

    Returns:
        (alias_pairs, canonical_terms_set)
        alias_pairs: [(alias_text, canonical_term), ...]，只含已驗證別名。
        canonical_terms_set: 全部 active/candidate 標準詞集合。
    """
    alias_pairs: list[tuple[str, str]] = []
    canonical_terms_set: set[str] = set()

    for status in ("active", "candidate"):
        for term, aliases in repo.list_terms_with_aliases(
            domain_tag=domain_tag, language=language, status=status
        ):
            canonical_terms_set.add(term.canonical_term)
            for alias in aliases:
                if alias.is_verified == 1:
                    alias_pairs.append((alias.alias_text, term.canonical_term))

    return alias_pairs, canonical_terms_set


def _match_canonical(text: str, pos: int, canonical_sorted: list[str]) -> str | None:
    """嘗試在 text[pos:] 開頭匹配某個標準詞（由長到短）。

    Args:
        text: 全文。
        pos: 當前掃描位置。
        canonical_sorted: 標準詞清單（由長到短排序）。

    Returns:
        命中的標準詞，或 None（無匹配）。
    """
    for ct in canonical_sorted:
        if text[pos : pos + len(ct)] == ct:
            return ct
    return None
