"""
詞庫 Repository 介面與實作。

提供 GlossaryRepo（共用詞庫，SQLite 或 PostgreSQL）與
JobRepo（本機任務紀錄，僅 SQLite）兩個介面。

連線字串格式：
  sqlite:///path/to/db.sqlite3
  postgresql://user:pass@host:5432/dbname

實作以連線字串前綴自動選擇後端：
  _SqliteGlossaryRepo / _PgGlossaryRepo
  _SqliteJobRepo（本機任務不支援 PostgreSQL）

詞庫 migration 只跑 migrations/shared/；
任務 migration 只跑 migrations/local/。
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import unicodedata
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from collections.abc import Callable, Sequence
from typing import Any

# ── 資料結構 ─────────────────────────────────────────────────────────────


@dataclass
class GlossaryTerm:
    """主詞庫詞條。"""

    id: int
    canonical_term: str
    phonetic_pinyin: str
    domain_tag: str
    language: str
    description: str
    priority_weight: float
    hit_count: int
    status: str
    created_by: str
    created_at: str
    updated_at: str


@dataclass
class GlossaryAlias:
    """別名紀錄。"""

    id: int
    term_id: int
    alias_text: str
    alias_pinyin: str
    source: str
    occurrence_count: int
    confidence_score: float
    is_verified: int
    created_by: str
    last_seen_at: str


@dataclass
class GlossaryStats:
    """詞庫統計。"""

    total_terms: int
    active_terms: int
    candidate_terms: int
    total_aliases: int
    verified_aliases: int
    domains: list[str]


@dataclass
class GlossaryDomain:
    """領域主檔與詞庫統計。"""

    name: str
    description: str
    term_count: int
    active_term_count: int
    alias_count: int
    verified_alias_count: int
    created_by: str | None
    created_at: str
    updated_at: str


class DomainAlreadyExistsError(ValueError):
    """領域名稱已存在衝突。"""


class DomainNotFoundError(ValueError):
    """找不到指定領域。"""


def validate_domain_name(name: str) -> str:
    """驗證並正規化領域名稱：去前後空白、非空、長度 <= 64、禁止控制字元與斜線（/、\\）。"""
    if not isinstance(name, str):
        raise ValueError("領域名稱須為字串")
    if any(
        ord(ch) < 0x20 or ord(ch) == 0x7F or unicodedata.category(ch).startswith("C")
        for ch in name
    ):
        raise ValueError("領域名稱不可包含控制字元")
    if "/" in name or "\\" in name:
        raise ValueError("領域名稱不可包含斜線（/ 或 \\）")
    cleaned = name.strip()
    if not cleaned:
        raise ValueError("領域名稱不可為空")
    if len(cleaned) > 64:
        raise ValueError("領域名稱長度不可超過 64 個字元")
    return cleaned


_STATUS_RANK: dict[str, int] = {"active": 3, "candidate": 2, "deprecated": 1}
_SOURCE_RANK: dict[str, int] = {"manual_seed": 3, "human_diff": 2, "llm_auto": 1}


def _merge_descriptions(dst_desc: str, src_desc: str) -> str:
    """合併重複標準詞的語意說明，保留較完整資訊且不重複拼接。"""
    dst = (dst_desc or "").strip()
    src = (src_desc or "").strip()
    if not src:
        return dst_desc or ""
    if not dst:
        return src_desc or ""
    if src in dst:
        return dst_desc
    if dst in src:
        return src_desc
    return f"{dst}；{src}"


def _pick_higher_ranked(a: str, b: str, rank_map: dict[str, int]) -> str:
    return a if rank_map.get(a, 0) >= rank_map.get(b, 0) else b


_LIST_DOMAINS_SELECT = """
    SELECT
        d.name,
        d.description,
        d.created_by,
        d.created_at,
        d.updated_at,
        COALESCE(tc.term_count, 0) AS term_count,
        COALESCE(tc.active_term_count, 0) AS active_term_count,
        COALESCE(ac.alias_count, 0) AS alias_count,
        COALESCE(ac.verified_alias_count, 0) AS verified_alias_count
    FROM glossary_domains d
    LEFT JOIN (
        SELECT
            domain_tag,
            COUNT(*) AS term_count,
            SUM(CASE WHEN status = 'active' THEN 1 ELSE 0 END) AS active_term_count
        FROM glossary_terms
        GROUP BY domain_tag
    ) tc ON tc.domain_tag = d.name
    LEFT JOIN (
        SELECT
            t.domain_tag,
            COUNT(*) AS alias_count,
            SUM(CASE WHEN a.is_verified = 1 THEN 1 ELSE 0 END) AS verified_alias_count
        FROM glossary_aliases a
        JOIN glossary_terms t ON t.id = a.term_id
        GROUP BY t.domain_tag
    ) ac ON ac.domain_tag = d.name
"""


def _migrate_domain_terms(
    repo: "GlossaryRepo",
    execute_fn: Callable[[str, tuple[Any, ...]], Any],
    placeholder: str,
    source_domain: str,
    target_domain: str,
) -> int:
    """將來源領域的所有詞條與別名搬遷至目標領域，遇同名標準詞或別名時合併欄位並保留較高狀態。"""
    p = placeholder
    src_terms = repo.list_terms(domain_tag=source_domain)
    migrated_count = 0
    for src in src_terms:
        dst = repo.get_term_by_canonical(src.canonical_term, target_domain, src.language)
        if dst is None:
            execute_fn(
                f"UPDATE glossary_terms "
                f"SET domain_tag={p}, updated_at=CURRENT_TIMESTAMP WHERE id={p}",
                (target_domain, src.id),
            )
            migrated_count += 1
            continue

        merged_status = _pick_higher_ranked(dst.status, src.status, _STATUS_RANK)
        merged_weight = max(dst.priority_weight, src.priority_weight)
        merged_hits = dst.hit_count + src.hit_count
        merged_desc = _merge_descriptions(dst.description, src.description)
        merged_pinyin = dst.phonetic_pinyin or src.phonetic_pinyin
        execute_fn(
            f"""
            UPDATE glossary_terms
            SET status={p}, priority_weight={p}, hit_count={p}, description={p},
                phonetic_pinyin={p}, updated_at=CURRENT_TIMESTAMP
            WHERE id={p}
            """,
            (merged_status, merged_weight, merged_hits, merged_desc, merged_pinyin, dst.id),
        )

        src_aliases = repo.list_aliases(src.id)
        for sa in src_aliases:
            da = repo.get_alias(dst.id, sa.alias_text)
            if da is None:
                execute_fn(
                    f"UPDATE glossary_aliases SET term_id={p} WHERE id={p}",
                    (dst.id, sa.id),
                )
            else:
                merged_verified = max(da.is_verified, sa.is_verified)
                merged_occ = da.occurrence_count + sa.occurrence_count
                merged_conf = max(da.confidence_score, sa.confidence_score)
                merged_source = _pick_higher_ranked(da.source, sa.source, _SOURCE_RANK)
                merged_alias_pinyin = da.alias_pinyin or sa.alias_pinyin
                execute_fn(
                    f"""
                    UPDATE glossary_aliases
                    SET is_verified={p}, occurrence_count={p}, confidence_score={p},
                        source={p}, alias_pinyin={p}, last_seen_at=CURRENT_TIMESTAMP
                    WHERE id={p}
                    """,
                    (
                        merged_verified,
                        merged_occ,
                        merged_conf,
                        merged_source,
                        merged_alias_pinyin,
                        da.id,
                    ),
                )
                execute_fn(
                    f"DELETE FROM glossary_aliases WHERE id={p}", (sa.id,)
                )

        execute_fn(f"DELETE FROM glossary_terms WHERE id={p}", (src.id,))
        migrated_count += 1
    return migrated_count


def _delete_domain_impl(
    repo: "GlossaryRepo",
    conn: Any,
    execute_fn: Callable[[str, tuple[Any, ...]], Any],
    placeholder: str,
    name: str,
    *,
    mode: str = "delete_terms",
    target_domain: str | None = None,
) -> dict[str, int]:
    """刪除領域共用實作（SQLite 與 PostgreSQL 共用交易與驗證流程）。"""
    existing = repo.get_domain(name)
    if existing is None:
        raise DomainNotFoundError(f"找不到領域：{name}")
    if mode not in ("delete_terms", "migrate"):
        raise ValueError(f"不支援的刪除模式：{mode!r}")

    p = placeholder
    if mode == "delete_terms":
        try:
            execute_fn(f"DELETE FROM glossary_terms WHERE domain_tag={p}", (name,))
            execute_fn(f"DELETE FROM glossary_domains WHERE name={p}", (name,))
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        return {
            "deleted_terms": existing.term_count,
            "deleted_aliases": existing.alias_count,
            "migrated_terms": 0,
        }

    if not target_domain or not str(target_domain).strip():
        raise ValueError("migrate 模式須指定 target_domain")
    target = validate_domain_name(target_domain)
    if target == name:
        raise ValueError("目標領域不可與來源領域相同")
    if repo.get_domain(target) is None:
        raise DomainNotFoundError(f"目標領域不存在：{target}")

    try:
        migrated_count = _migrate_domain_terms(repo, execute_fn, p, name, target)
        execute_fn(f"DELETE FROM glossary_domains WHERE name={p}", (name,))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return {
        "deleted_terms": 0,
        "deleted_aliases": 0,
        "migrated_terms": migrated_count,
    }


# ── GlossaryRepo 介面 ─────────────────────────────────────────────────────


class GlossaryRepo(ABC):
    """共用詞庫存取介面（SQLite 與 PostgreSQL 共用）。"""

    # ── 詞條 ──────────────────────────────────────────────────────────

    @abstractmethod
    def add_term(
        self,
        canonical_term: str,
        domain_tag: str,
        language: str = "zh",
        *,
        phonetic_pinyin: str = "",
        description: str = "",
        priority_weight: float = 1.0,
        status: str = "active",
        created_by: str = "system",
    ) -> int:
        """新增詞條，回傳 id。若唯一鍵衝突則更新 updated_at 並回傳既有 id。"""

    @abstractmethod
    def get_term(self, term_id: int) -> GlossaryTerm | None:
        """依 id 取得詞條。"""

    @abstractmethod
    def get_term_by_canonical(
        self, canonical_term: str, domain_tag: str, language: str = "zh"
    ) -> GlossaryTerm | None:
        """依標準詞 + 領域 + 語言查詢。"""

    @abstractmethod
    def list_terms(
        self,
        domain_tag: str | None = None,
        language: str | None = None,
        status: str | None = None,
    ) -> list[GlossaryTerm]:
        """列出詞條，可依領域、語言、狀態篩選。"""

    @abstractmethod
    def increment_hit_count(self, term_id: int) -> None:
        """詞條命中次數 +1，同時更新 updated_at。"""

    @abstractmethod
    def bump_priority_weight(self, term_id: int, delta: float = 0.5) -> None:
        """詞條優先權重增加 delta（預設 +0.5），同時更新 updated_at。"""

    @abstractmethod
    def update_phonetic_pinyin(self, term_id: int, phonetic_pinyin: str) -> None:
        """更新詞條的 phonetic_pinyin 欄位（供重新索引使用）。"""

    @abstractmethod
    def list_terms_with_aliases(
        self,
        domain_tag: str,
        language: str = "zh",
        status: str = "active",
    ) -> list[tuple["GlossaryTerm", list["GlossaryAlias"]]]:
        """列出指定領域、語言、狀態的詞條及其全部別名。

        回傳 list of (GlossaryTerm, list[GlossaryAlias]) 元組，
        適用於需要一次性讀取詞條與別名的場景（如音韻檢索）。
        """

    # ── 別名 ──────────────────────────────────────────────────────────

    @abstractmethod
    def upsert_alias(
        self,
        term_id: int,
        alias_text: str,
        source: str,
        *,
        alias_pinyin: str = "",
        confidence_score: float = 1.0,
        is_verified: int = 0,
        created_by: str = "system",
    ) -> int:
        """新增或更新別名（upsert），回傳別名 id。"""

    @abstractmethod
    def list_aliases(self, term_id: int) -> list[GlossaryAlias]:
        """列出某詞條的全部別名。"""

    @abstractmethod
    def increment_alias_occurrence(self, alias_id: int) -> None:
        """別名出現次數 +1，自動升格：occurrence_count >= 3 → is_verified=1。"""

    @abstractmethod
    def get_alias(self, term_id: int, alias_text: str) -> "GlossaryAlias | None":
        """依詞條 id 與別名文字查詢單一別名；不存在時回傳 None。"""

    @abstractmethod
    def get_alias_by_id(self, alias_id: int) -> "GlossaryAlias | None":
        """依別名主鍵 id 查詢單一別名；不存在時回傳 None。"""

    @abstractmethod
    def delete_alias(self, alias_id: int) -> bool:
        """依別名主鍵 id 刪除單筆別名，回傳是否實際刪除（不調整詞條 hit_count）。"""

    @abstractmethod
    def preview_revoke_aliases(
        self,
        created_by: str,
        since: "datetime | None" = None,
        source: str = "llm_auto",
    ) -> list[GlossaryAlias]:
        """預覽將被 ``revoke_aliases`` 刪除的別名清單（不修改資料庫）。

        Args:
            created_by: 建立者帳號。
            since:      若提供，只列出 ``last_seen_at >= since`` 的別名。
            source:     別名來源（預設 ``'llm_auto'``）。
        """

    @abstractmethod
    def revoke_aliases(
        self,
        created_by: str,
        since: "datetime | None" = None,
        source: str = "llm_auto",
    ) -> int:
        """刪除指定使用者、來源（預設 llm_auto）的別名，回傳刪除筆數。

        注意：只刪除別名列；詞條的 hit_count 不調整（刪除後不回朔）。

        Args:
            created_by: 建立者帳號。
            since:      若提供，只刪除 last_seen_at >= since 的別名。
            source:     別名來源（預設 ``'llm_auto'``）。
        """

    @abstractmethod
    def verify_alias(self, term_id: int, alias_text: str) -> None:
        """將指定別名的 is_verified 設為 1（人工確認）。

        Args:
            term_id:    詞條 id。
            alias_text: 別名文字。

        Raises:
            ValueError: 若別名不存在（找不到別名：{alias_text}）。
        """

    @abstractmethod
    def unverify_alias(self, term_id: int, alias_text: str) -> None:
        """將指定別名的 is_verified 設為 0（取消驗證，規則替換不再使用）。

        Raises:
            ValueError: 若別名不存在。
        """

    @abstractmethod
    def set_term_status(self, term_id: int, status: str) -> None:
        """設定詞條狀態（供 promote 等操作使用）。

        允許的轉態：
          - candidate → active（promote）
          - active → active（no-op）
          - active → deprecated（停用）
          - candidate → deprecated

        不允許的轉態：
          - deprecated → 任何狀態（已停用詞條不可復原）

        Args:
            term_id: 詞條 id。
            status:  目標狀態（active / candidate / deprecated）。

        Raises:
            ValueError: 若詞條不存在（找不到詞條：{term_id}）。
            ValueError: 若目前狀態為 deprecated 且目標狀態不同（包含 deprecated 本身
                        以外的任何值），訊息包含 ``"deprecated"``。
        """

    # ── 領域生命週期 ──────────────────────────────────────────────────

    @abstractmethod
    def list_domains(self) -> list[GlossaryDomain]:
        """列出所有已登記領域及其詞條與別名統計。"""

    @abstractmethod
    def get_domain(self, name: str) -> GlossaryDomain | None:
        """依名稱查詢單一領域詳情；不存在時回傳 None。"""

    @abstractmethod
    def create_domain(
        self,
        name: str,
        description: str = "",
        created_by: str | None = None,
    ) -> GlossaryDomain:
        """建立新領域；名稱已存在時拋出 DomainAlreadyExistsError。"""

    @abstractmethod
    def update_domain(
        self,
        name: str,
        *,
        new_name: str | None = None,
        description: str | None = None,
    ) -> GlossaryDomain:
        """修改領域說明或改名；改名時於同一交易級聯更新 glossary_terms.domain_tag。"""

    @abstractmethod
    def delete_domain(
        self,
        name: str,
        *,
        mode: str = "delete_terms",
        target_domain: str | None = None,
    ) -> dict[str, int]:
        """刪除領域：支援 delete_terms（級聯刪除）與 migrate（搬遷並合併衝突詞條與別名）。"""

    # ── 統計 ──────────────────────────────────────────────────────────

    @abstractmethod
    def stats(self, domain_tag: str | None = None) -> GlossaryStats:
        """回傳詞庫統計資訊。"""

    # ── 生命週期 ──────────────────────────────────────────────────────

    @abstractmethod
    def close(self) -> None:
        """關閉連線。"""


# ── JobRepo 介面 ──────────────────────────────────────────────────────────


class JobRepo(ABC):
    """本機任務 Repository 介面（僅 SQLite）。"""

    @abstractmethod
    def create_job(
        self,
        job_id: str,
        audio_uri: str,
        domain_tag: str = "general",
        *,
        raw_asr_path: str | None = None,
        output_stem: str | None = None,
        transcript_path: str | None = None,
        job_status: str = "pending",
        request_params: str | None = None,
        # ticket 41 新增欄位
        title: str | None = None,
        audio_path: str | None = None,
        audio_duration_sec: float | None = None,
        kind: str = "raw_asr",
    ) -> None:
        """建立新任務記錄。

        Args:
            job_id:              任務 UUID。
            audio_uri:           錄音檔路徑或 URI。
            domain_tag:          領域標籤（預設 ``'general'``）。
            raw_asr_path:        raw_asr.json 路徑。
            output_stem:         輸出檔案主幹名稱。
            transcript_path:     _transcript.md 路徑。
            job_status:          初始狀態（預設 ``'pending'``；非同步路徑傳 ``'queued'``）。
            request_params:      建單表單參數的 JSON 字串（不含金鑰）。
            title:               錄音標題（選填）。
            audio_path:          保留的原始音訊絕對路徑（``kind='recording'`` 時設定）。
            audio_duration_sec:  ffprobe 測得的音訊秒數。
            kind:                任務類型：``'raw_asr'``（預設）或 ``'recording'``。
        """

    @abstractmethod
    def get_job(self, job_id: str) -> dict[str, Any] | None:
        """取得任務記錄（以 dict 回傳）。"""

    @abstractmethod
    def list_jobs(
        self,
        *,
        status: str | Sequence[str] | None = None,
        domain_tag: str | None = None,
        kind: str | None = None,
        q: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int]:
        """列出任務記錄，依建立時間與插入順序降序排列。

        ``q``：依任務名稱、音訊名稱、輸出檔名做不分大小寫的字面子字串搜尋。

        Args:
            status:     選填任務狀態篩選。
            domain_tag: 選填領域標籤篩選。
            kind:       選填任務來源類型篩選（``recording`` 或 ``raw_asr``）。
            limit:      分頁筆數上限（預設 50）。
            offset:     分頁位移量（預設 0）。

        Returns:
            ``(jobs, total)``：分頁後的任務記錄清單與符合篩選條件的總筆數。
        """

    @abstractmethod
    def update_job_status(self, job_id: str, status: str) -> None:
        """更新任務狀態。"""

    @abstractmethod
    def update_llm_corrected_text(
        self,
        job_id: str,
        corrected_texts: dict[str, str],
        *,
        fusion_applied: bool | None = None,
    ) -> None:
        """更新 llm_corrected_text 欄位（segment_id 字串鍵 → 校正文字的 JSON）。

        Args:
            job_id:          任務 ID。
            corrected_texts: ``{str(segment_id): corrected_text}`` 字典。
            fusion_applied:  這份文字是否來自 LLM 融合；None 表示不更動
                             ``llm_fusion_applied`` 欄位。
        """

    @abstractmethod
    def add_correction_log(
        self,
        job_id: str,
        segment_id: int,
        term_id: int | None,
        wrong_span: str,
        corrected_span: str,
        context_snippet: str,
        correction_source: str,
        confidence: float,
        engine_votes: dict[str, str | None],
    ) -> None:
        """新增校正稽核紀錄至 correction_logs 資料表。

        Args:
            job_id:            任務 ID。
            segment_id:        對應 Segment 編號。
            term_id:           對應詞條 ID（無詞條時為 None）。
            wrong_span:        修改前片段。
            corrected_span:    修改後片段（即 canonical_term）。
            context_snippet:   前後各 15 字上下文（由程式計算）。
            correction_source: ``'llm_auto'`` 或 ``'human_diff'``。
            confidence:        LLM 信心度。
            engine_votes:      各引擎在該位置的原文（``{engine_name: text}``）。
        """

    @abstractmethod
    def update_transcript_path(self, job_id: str, transcript_path: str) -> None:
        """更新任務的逐字稿路徑欄位（供 meeting learn 查詢用）。

        Args:
            job_id:          任務 ID。
            transcript_path: 逐字稿 ``_transcript.md`` 的絕對路徑。
        """

    @abstractmethod
    def update_final_text(self, job_id: str, final_text: str) -> None:
        """更新 human_final_text 欄位並記錄 reviewed_at，同時將狀態改為 human_reviewed。

        Args:
            job_id:     任務 ID。
            final_text: 人工定稿文字（逐字稿全文）。
        """

    @abstractmethod
    def mark_stale_jobs_failed(self, error_message: str = "服務重啟中斷") -> int:
        """將殘留的 queued / running / cancelling 主任務與總結標為 failed。

        服務啟動時呼叫，確保前次異常結束留下的任務不會永遠卡在等待狀態；
        已停止（``cancelled``）與既成檔案完整保留。

        Args:
            error_message: 寫入 error_message / summary_error 欄位的原因說明。

        Returns:
            受影響的任務筆數。
        """

    @abstractmethod
    def update_summary_status(
        self,
        job_id: str,
        status: str | None,
        error: str | None = None,
        *,
        only_if_status: str | Sequence[str] | None = None,
    ) -> bool:
        """更新任務的 summary_status、summary_error 與 summary_updated_at。

        Args:
            job_id:         任務 ID。
            status:         目標總結狀態（queued / running / cancelling / cancelled / failed / None）。
            error:          失敗或停止原因摘要（不含金鑰）。
            only_if_status: 若指定，僅於目前 summary_status 相符時才更新（條件寫入）。

        Returns:
            是否實際更新了任務列。
        """

    @abstractmethod
    def update_job_cancelling(self, job_id: str) -> None:
        """將尚未終止的主任務狀態標記為 cancelling。"""

    @abstractmethod
    def update_job_started(self, job_id: str) -> None:
        """將任務狀態更新為 running，並記錄 started_at 時間戳記。

        Args:
            job_id: 任務 ID。
        """

    @abstractmethod
    def update_job_finished(
        self,
        job_id: str,
        status: str,
        *,
        result_summary: dict[str, Any] | None = None,
        warnings: list[str] | None = None,
        error_message: str | None = None,
    ) -> None:
        """將任務狀態更新為終止狀態（llm_done 或 failed），並寫入結果摘要。

        Args:
            job_id:         任務 ID。
            status:         目標狀態（``'llm_done'`` 或 ``'failed'``）。
            result_summary: 原同步回應摘要（JSON 可序列化 dict）。
            warnings:       執行過程非致命警告清單。
            error_message:  失敗時的錯誤訊息。
        """

    @abstractmethod
    def find_job_by_transcript(self, transcript_path: str) -> dict[str, Any] | None:
        """依逐字稿路徑查詢任務記錄；不存在時回傳 None。

        Args:
            transcript_path: 逐字稿 ``_transcript.md`` 的絕對路徑。
        """

    @abstractmethod
    def list_corrections(self, job_id: str) -> list[dict[str, Any]]:
        """列出指定任務的所有校正稽核紀錄。

        Args:
            job_id: 任務 ID。

        Returns:
            校正稽核紀錄清單（每筆為 dict）。
        """

    @abstractmethod
    def add_alias_observation(
        self,
        alias_text: str,
        canonical_term: str,
        domain_tag: str,
        recording_hash: str,
        engine: str,
    ) -> None:
        """記錄一筆別名觀察（INSERT OR IGNORE，同一份 gold 重跑不重複計數）。

        Args:
            alias_text:     誤聽別名（原文片段）。
            canonical_term: 對應標準詞。
            domain_tag:     領域標籤。
            recording_hash: gold 正規化文字的 sha256（hex）。
            engine:         引擎名稱。
        """

    @abstractmethod
    def count_alias_observations(
        self,
        alias_text: str,
        canonical_term: str,
        domain_tag: str,
    ) -> tuple[int, int]:
        """回傳 (distinct_engines_count, distinct_recording_hash_count)。

        Args:
            alias_text:     誤聽別名。
            canonical_term: 標準詞。
            domain_tag:     領域標籤。

        Returns:
            (不同引擎數, 不同錄音雜湊數)
        """

    @abstractmethod
    def update_job_audio_path(self, job_id: str, audio_path: str | None) -> None:
        """更新 audio_path 欄位（``DELETE /jobs/{id}/audio`` 時傳 None 清除）。

        Args:
            job_id:     任務 ID。
            audio_path: 新路徑，或 None（清除）。
        """

    @abstractmethod
    def update_job_raw_asr_path(self, job_id: str, raw_asr_path: str | None) -> None:
        """更新 raw_asr_path 欄位（例如前置轉錄完成後回寫實際路徑）。

        Args:
            job_id:       任務 ID。
            raw_asr_path: 新路徑，或 None（清除）。
        """

    @abstractmethod
    def update_job_stage(
        self,
        job_id: str,
        stage: str | None,
        stage_progress: "dict[str, int] | None" = None,
        *,
        llm_loading: bool = False,
    ) -> None:
        """更新 stage / stage_progress / stage_started_at / llm_loading 欄位。

        Args:
            job_id:          任務 ID。
            stage:           目前階段名稱（None 表示已結束，清空欄位）。
            stage_progress:  ``{done: int, total: int}`` 或 None（無進度資訊）。
            llm_loading:     是否正在等待常駐 llama-server 載入模型。
        """

    @abstractmethod
    def update_request_params(self, job_id: str, request_params_json: str) -> None:
        """更新 request_params 欄位（例如說話者改名後同步 speakers 字串）。

        Args:
            job_id:               任務 ID。
            request_params_json:  新的 request_params JSON 字串。
        """

    @abstractmethod
    def append_job_warnings(self, job_id: str, new_warnings: list[str]) -> None:
        """附加非致命警告至任務的 warnings JSON 陣列（去重複且忽略空字串）。

        讀取既有 ``warnings`` JSON 陣列，依序附加尚未重複的非空字串後回寫，
        絕不更動 ``job_status``、``error_message`` 與 ``result_summary``。

        Args:
            job_id:       任務 ID。
            new_warnings: 要附加的警告訊息清單。
        """

    @abstractmethod
    def delete_job(self, job_id: str) -> bool:
        """刪除指定任務記錄（靠既有外鍵級聯清除 correction_logs）。

        Args:
            job_id: 任務 ID。

        Returns:
            是否實際刪除了記錄。
        """

    @abstractmethod
    def count_active_jobs_for_domain(self, domain_tag: str) -> int:
        """統計指定領域目前仍在排隊或執行中的任務數量。"""

    @abstractmethod
    def list_cancelling_job_ids(self) -> tuple[list[str], list[str]]:
        """回傳資料庫中目前處於 cancelling 的 (job_ids, summary_job_ids)，無筆數上限。"""

    @abstractmethod
    def rename_domain_references(self, old_name: str, new_name: str) -> tuple[int, int]:
        """更新任務記錄與別名觀察記錄中的領域標籤，回傳 (更新任務數, 更新觀察數)。"""

    @abstractmethod
    def clear_domain_observations(self, domain_tag: str) -> int:
        """刪除 alias_observations 中指定領域的觀察記錄（保留任務歷史），回傳刪除筆數。"""

    @abstractmethod
    def close(self) -> None:
        """關閉連線。"""


# ── Migration 執行器 ──────────────────────────────────────────────────────

_MIGRATIONS_DIR = Path(__file__).parent / "migrations"


def _run_migrations_sqlite(conn: sqlite3.Connection, migration_dir: Path) -> None:
    """在 SQLite 連線上執行指定目錄的 migration SQL 檔。"""
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations "
        "(version TEXT PRIMARY KEY, applied_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)"
    )
    conn.commit()
    applied: set[str] = {
        row[0] for row in conn.execute("SELECT version FROM schema_migrations")
    }
    for sql_file in sorted(migration_dir.glob("*.sql")):
        version = sql_file.name
        if version in applied:
            continue
        sql_text = sql_file.read_text(encoding="utf-8")
        # 跳過 migration 表建立語句（已經建好了）
        for stmt in _split_sql(sql_text):
            if stmt.strip():
                conn.execute(stmt)
        conn.execute(
            "INSERT OR IGNORE INTO schema_migrations (version) VALUES (?)", (version,)
        )
    conn.commit()


def _adapt_sql_for_pg(sql: str) -> str:
    """將共用 SQL 適配 PostgreSQL 方言。

    轉換規則（微型方言替換）：
    - ``id INTEGER PRIMARY KEY`` → ``id INTEGER PRIMARY KEY GENERATED ALWAYS AS IDENTITY``
      SQLite 的 INTEGER PRIMARY KEY 是 rowid 別名（自動遞增）；
      PostgreSQL 的 INTEGER PRIMARY KEY 只是唯一非空約束，
      需要額外指定 GENERATED ... AS IDENTITY 才能自動遞增。
    - ``?`` 佔位符 → ``%s``（psycopg3 使用 %s）
    - ``BOOLEAN`` → ``INTEGER``（SQLite 無原生 boolean，PG 有；保持一致用 INTEGER）
    """
    sql = sql.replace(
        "id INTEGER PRIMARY KEY,",
        "id INTEGER PRIMARY KEY GENERATED ALWAYS AS IDENTITY,",
    )
    return sql


def _run_migrations_pg(conn: Any, migration_dir: Path) -> None:
    """在 psycopg3 連線上執行指定目錄的 migration SQL 檔。"""
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations "
        "(version TEXT PRIMARY KEY, applied_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)"
    )
    applied_rows = list(conn.execute("SELECT version FROM schema_migrations"))
    applied: set[str] = {row[0] for row in applied_rows}
    for sql_file in sorted(migration_dir.glob("*.sql")):
        version = sql_file.name
        if version in applied:
            continue
        sql_text = _adapt_sql_for_pg(sql_file.read_text(encoding="utf-8"))
        for stmt in _split_sql(sql_text):
            if stmt.strip():
                conn.execute(stmt)
        conn.execute(
            "INSERT INTO schema_migrations (version) VALUES (%s) ON CONFLICT DO NOTHING",
            (version,),
        )
    conn.commit()


def _split_sql(sql: str) -> list[str]:
    """將多敘述 SQL 拆分為單個敘述。"""
    return [s.strip() for s in sql.split(";") if s.strip()]


# ── SQLite GlossaryRepo ───────────────────────────────────────────────────


class _SqliteGlossaryRepo(GlossaryRepo):
    """SQLite 後端的詞庫 Repository。"""

    def __init__(self, db_path: str) -> None:
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        _run_migrations_sqlite(self._conn, _MIGRATIONS_DIR / "shared")

    def add_term(
        self,
        canonical_term: str,
        domain_tag: str,
        language: str = "zh",
        *,
        phonetic_pinyin: str = "",
        description: str = "",
        priority_weight: float = 1.0,
        status: str = "active",
        created_by: str = "system",
    ) -> int:
        # 自動確保領域存在於 glossary_domains
        if domain_tag and domain_tag.strip():
            self._conn.execute(
                """
                INSERT INTO glossary_domains (name, created_by)
                VALUES (?, ?)
                ON CONFLICT (name) DO NOTHING
                """,
                (domain_tag, created_by),
            )
        # 嘗試插入；衝突時更新 updated_at 並回傳既有 id
        self._conn.execute(
            """
            INSERT INTO glossary_terms
                (canonical_term, domain_tag, language, phonetic_pinyin,
                 description, priority_weight, status, created_by)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(canonical_term, domain_tag, language) DO UPDATE
                SET updated_at = CURRENT_TIMESTAMP
            """,
            (
                canonical_term,
                domain_tag,
                language,
                phonetic_pinyin,
                description,
                priority_weight,
                status,
                created_by,
            ),
        )
        self._conn.commit()
        row = self._conn.execute(
            "SELECT id FROM glossary_terms "
            "WHERE canonical_term=? AND domain_tag=? AND language=?",
            (canonical_term, domain_tag, language),
        ).fetchone()
        return row["id"]

    def get_term(self, term_id: int) -> GlossaryTerm | None:
        row = self._conn.execute(
            "SELECT * FROM glossary_terms WHERE id=?", (term_id,)
        ).fetchone()
        return _row_to_term(row) if row else None

    def get_term_by_canonical(
        self, canonical_term: str, domain_tag: str, language: str = "zh"
    ) -> GlossaryTerm | None:
        row = self._conn.execute(
            "SELECT * FROM glossary_terms "
            "WHERE canonical_term=? AND domain_tag=? AND language=?",
            (canonical_term, domain_tag, language),
        ).fetchone()
        return _row_to_term(row) if row else None

    def list_terms(
        self,
        domain_tag: str | None = None,
        language: str | None = None,
        status: str | None = None,
    ) -> list[GlossaryTerm]:
        clauses: list[str] = []
        params: list[Any] = []
        if domain_tag is not None:
            clauses.append("domain_tag=?")
            params.append(domain_tag)
        if language is not None:
            clauses.append("language=?")
            params.append(language)
        if status is not None:
            clauses.append("status=?")
            params.append(status)
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        rows = self._conn.execute(
            f"SELECT * FROM glossary_terms {where} ORDER BY priority_weight DESC, hit_count DESC",
            params,
        ).fetchall()
        return [_row_to_term(r) for r in rows]

    def increment_hit_count(self, term_id: int) -> None:
        self._conn.execute(
            "UPDATE glossary_terms SET hit_count = hit_count + 1, "
            "updated_at = CURRENT_TIMESTAMP WHERE id=?",
            (term_id,),
        )
        self._conn.commit()

    def bump_priority_weight(self, term_id: int, delta: float = 0.5) -> None:
        self._conn.execute(
            "UPDATE glossary_terms SET priority_weight = priority_weight + ?, "
            "updated_at = CURRENT_TIMESTAMP WHERE id=?",
            (delta, term_id),
        )
        self._conn.commit()

    def update_phonetic_pinyin(self, term_id: int, phonetic_pinyin: str) -> None:
        self._conn.execute(
            "UPDATE glossary_terms SET phonetic_pinyin=?, "
            "updated_at = CURRENT_TIMESTAMP WHERE id=?",
            (phonetic_pinyin, term_id),
        )
        self._conn.commit()

    def list_terms_with_aliases(
        self,
        domain_tag: str,
        language: str = "zh",
        status: str = "active",
    ) -> list[tuple[GlossaryTerm, list[GlossaryAlias]]]:
        terms = self.list_terms(domain_tag=domain_tag, language=language, status=status)
        return [(t, self.list_aliases(t.id)) for t in terms]

    def upsert_alias(
        self,
        term_id: int,
        alias_text: str,
        source: str,
        *,
        alias_pinyin: str = "",
        confidence_score: float = 1.0,
        is_verified: int = 0,
        created_by: str = "system",
    ) -> int:
        self._conn.execute(
            """
            INSERT INTO glossary_aliases
                (term_id, alias_text, alias_pinyin, source,
                 confidence_score, is_verified, created_by)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(term_id, alias_text) DO UPDATE
                SET last_seen_at = CURRENT_TIMESTAMP,
                    occurrence_count = occurrence_count + 1,
                    confidence_score = excluded.confidence_score,
                    is_verified = MAX(is_verified, excluded.is_verified)
            """,
            (
                term_id,
                alias_text,
                alias_pinyin,
                source,
                confidence_score,
                is_verified,
                created_by,
            ),
        )
        self._conn.commit()
        row = self._conn.execute(
            "SELECT id FROM glossary_aliases WHERE term_id=? AND alias_text=?",
            (term_id, alias_text),
        ).fetchone()
        return row["id"]

    def list_aliases(self, term_id: int) -> list[GlossaryAlias]:
        rows = self._conn.execute(
            "SELECT * FROM glossary_aliases WHERE term_id=? ORDER BY occurrence_count DESC",
            (term_id,),
        ).fetchall()
        return [_row_to_alias(r) for r in rows]

    def increment_alias_occurrence(self, alias_id: int) -> None:
        self._conn.execute(
            "UPDATE glossary_aliases SET occurrence_count = occurrence_count + 1, "
            "last_seen_at = CURRENT_TIMESTAMP WHERE id=?",
            (alias_id,),
        )
        # 累計 >= 3 自動升格
        self._conn.execute(
            "UPDATE glossary_aliases SET is_verified = 1 "
            "WHERE id=? AND occurrence_count >= 3",
            (alias_id,),
        )
        self._conn.commit()

    def get_alias(self, term_id: int, alias_text: str) -> "GlossaryAlias | None":
        row = self._conn.execute(
            "SELECT * FROM glossary_aliases WHERE term_id=? AND alias_text=?",
            (term_id, alias_text),
        ).fetchone()
        return _row_to_alias(row) if row else None

    def get_alias_by_id(self, alias_id: int) -> GlossaryAlias | None:
        row = self._conn.execute(
            "SELECT * FROM glossary_aliases WHERE id=?", (alias_id,)
        ).fetchone()
        return _row_to_alias(row) if row else None

    def delete_alias(self, alias_id: int) -> bool:
        cur = self._conn.execute(
            "DELETE FROM glossary_aliases WHERE id=?", (alias_id,)
        )
        self._conn.commit()
        return cur.rowcount > 0

    @staticmethod
    def _revoke_where(
        created_by: str,
        since: datetime | None,
        source: str,
    ) -> tuple[str, tuple[Any, ...]]:
        if since is not None:
            # SQLite CURRENT_TIMESTAMP 存的是 UTC「YYYY-MM-DD HH:MM:SS」字串；
            # 先轉成同格式的 UTC 再比較（naive datetime 視為本機時間）。
            since_str = since.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
            return (
                "created_by=? AND source=? AND last_seen_at >= ?",
                (created_by, source, since_str),
            )
        return ("created_by=? AND source=?", (created_by, source))

    def preview_revoke_aliases(
        self,
        created_by: str,
        since: datetime | None = None,
        source: str = "llm_auto",
    ) -> list[GlossaryAlias]:
        """預覽將被 revoke_aliases 刪除的別名清單（SQLite）。"""
        where, params = self._revoke_where(created_by, since, source)
        rows = self._conn.execute(
            f"SELECT * FROM glossary_aliases WHERE {where} ORDER BY id ASC",
            params,
        ).fetchall()
        return [_row_to_alias(r) for r in rows]

    def revoke_aliases(
        self,
        created_by: str,
        since: datetime | None = None,
        source: str = "llm_auto",
    ) -> int:
        where, params = self._revoke_where(created_by, since, source)
        cur = self._conn.execute(
            f"DELETE FROM glossary_aliases WHERE {where}",
            params,
        )
        self._conn.commit()
        return cur.rowcount

    def verify_alias(self, term_id: int, alias_text: str) -> None:
        """將指定別名的 is_verified 設為 1。"""
        row = self._conn.execute(
            "SELECT id FROM glossary_aliases WHERE term_id=? AND alias_text=?",
            (term_id, alias_text),
        ).fetchone()
        if row is None:
            raise ValueError(f"找不到別名：{alias_text}（term_id={term_id}）")
        self._conn.execute(
            "UPDATE glossary_aliases SET is_verified=1 WHERE term_id=? AND alias_text=?",
            (term_id, alias_text),
        )
        self._conn.commit()

    def unverify_alias(self, term_id: int, alias_text: str) -> None:
        """將指定別名的 is_verified 設為 0。"""
        row = self._conn.execute(
            "SELECT id FROM glossary_aliases WHERE term_id=? AND alias_text=?",
            (term_id, alias_text),
        ).fetchone()
        if row is None:
            raise ValueError(f"找不到別名：{alias_text}（term_id={term_id}）")
        self._conn.execute(
            "UPDATE glossary_aliases SET is_verified=0 WHERE term_id=? AND alias_text=?",
            (term_id, alias_text),
        )
        self._conn.commit()

    def set_term_status(self, term_id: int, status: str) -> None:
        """設定詞條狀態。deprecated 詞條不可重新啟用。"""
        row = self._conn.execute(
            "SELECT status FROM glossary_terms WHERE id=?", (term_id,)
        ).fetchone()
        if row is None:
            raise ValueError(f"找不到詞條：{term_id}")
        current_status: str = row["status"]
        if current_status == "deprecated" and status != "deprecated":
            raise ValueError(
                f"詞條 {term_id} 目前狀態為 deprecated，不允許轉為 {status!r}"
            )
        self._conn.execute(
            "UPDATE glossary_terms SET status=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
            (status, term_id),
        )
        self._conn.commit()

    def stats(self, domain_tag: str | None = None) -> GlossaryStats:
        where = "WHERE domain_tag=?" if domain_tag else ""
        params: list[Any] = [domain_tag] if domain_tag else []
        total = self._conn.execute(
            f"SELECT COUNT(*) FROM glossary_terms {where}", params
        ).fetchone()[0]
        active = self._conn.execute(
            f"SELECT COUNT(*) FROM glossary_terms {where}"
            + (" AND" if domain_tag else " WHERE")
            + " status='active'",
            params,
        ).fetchone()[0]
        candidate = self._conn.execute(
            f"SELECT COUNT(*) FROM glossary_terms {where}"
            + (" AND" if domain_tag else " WHERE")
            + " status='candidate'",
            params,
        ).fetchone()[0]
        if domain_tag:
            total_aliases = self._conn.execute(
                "SELECT COUNT(*) FROM glossary_aliases a "
                "JOIN glossary_terms t ON a.term_id = t.id WHERE t.domain_tag=?",
                (domain_tag,),
            ).fetchone()[0]
            verified_aliases = self._conn.execute(
                "SELECT COUNT(*) FROM glossary_aliases a "
                "JOIN glossary_terms t ON a.term_id = t.id "
                "WHERE t.domain_tag=? AND a.is_verified=1",
                (domain_tag,),
            ).fetchone()[0]
        else:
            total_aliases = self._conn.execute(
                "SELECT COUNT(*) FROM glossary_aliases"
            ).fetchone()[0]
            verified_aliases = self._conn.execute(
                "SELECT COUNT(*) FROM glossary_aliases WHERE is_verified=1"
            ).fetchone()[0]
        domain_rows = self._conn.execute(
            "SELECT name FROM glossary_domains "
            "UNION "
            "SELECT DISTINCT domain_tag AS name FROM glossary_terms "
            "ORDER BY name"
        ).fetchall()
        domains = [r[0] for r in domain_rows]
        return GlossaryStats(
            total_terms=total,
            active_terms=active,
            candidate_terms=candidate,
            total_aliases=total_aliases,
            verified_aliases=verified_aliases,
            domains=domains,
        )

    def list_domains(self) -> list[GlossaryDomain]:
        rows = self._conn.execute(
            f"{_LIST_DOMAINS_SELECT} ORDER BY d.name ASC"
        ).fetchall()
        return [_row_to_domain(r) for r in rows]

    def get_domain(self, name: str) -> GlossaryDomain | None:
        row = self._conn.execute(
            f"{_LIST_DOMAINS_SELECT} WHERE d.name = ?", (name,)
        ).fetchone()
        return _row_to_domain(row) if row else None

    def create_domain(
        self,
        name: str,
        description: str = "",
        created_by: str | None = None,
    ) -> GlossaryDomain:
        cleaned = validate_domain_name(name)
        desc = description or ""
        try:
            self._conn.execute(
                """
                INSERT INTO glossary_domains (name, description, created_by)
                VALUES (?, ?, ?)
                """,
                (cleaned, desc, created_by),
            )
            self._conn.commit()
        except sqlite3.IntegrityError as exc:
            self._conn.rollback()
            raise DomainAlreadyExistsError(f"領域名稱已存在：{cleaned}") from exc
        created = self.get_domain(cleaned)
        assert created is not None
        return created

    def update_domain(
        self,
        name: str,
        *,
        new_name: str | None = None,
        description: str | None = None,
    ) -> GlossaryDomain:
        existing = self.get_domain(name)
        if existing is None:
            raise DomainNotFoundError(f"找不到領域：{name}")

        target_name = validate_domain_name(new_name) if new_name is not None else name
        if target_name != name and self.get_domain(target_name) is not None:
            raise DomainAlreadyExistsError(f"領域名稱已存在：{target_name}")

        next_desc = existing.description if description is None else (description or "")
        try:
            if target_name != name:
                self._conn.execute(
                    "UPDATE glossary_domains "
                    "SET name=?, description=?, updated_at=CURRENT_TIMESTAMP "
                    "WHERE name=?",
                    (target_name, next_desc, name),
                )
                self._conn.execute(
                    "UPDATE glossary_terms "
                    "SET domain_tag=?, updated_at=CURRENT_TIMESTAMP "
                    "WHERE domain_tag=?",
                    (target_name, name),
                )
            else:
                self._conn.execute(
                    "UPDATE glossary_domains "
                    "SET description=?, updated_at=CURRENT_TIMESTAMP "
                    "WHERE name=?",
                    (next_desc, name),
                )
            self._conn.commit()
        except sqlite3.IntegrityError as exc:
            self._conn.rollback()
            raise DomainAlreadyExistsError(f"領域名稱已存在：{target_name}") from exc
        updated = self.get_domain(target_name)
        assert updated is not None
        return updated

    def delete_domain(
        self,
        name: str,
        *,
        mode: str = "delete_terms",
        target_domain: str | None = None,
    ) -> dict[str, int]:
        return _delete_domain_impl(
            self,
            self._conn,
            self._conn.execute,
            "?",
            name,
            mode=mode,
            target_domain=target_domain,
        )

    def close(self) -> None:
        self._conn.close()


# ── PostgreSQL GlossaryRepo ───────────────────────────────────────────────


class _PgGlossaryRepo(GlossaryRepo):
    """PostgreSQL 後端的詞庫 Repository（使用 psycopg3）。"""

    def __init__(self, url: str) -> None:
        try:
            import psycopg
        except ImportError as exc:
            raise ImportError(
                "psycopg 未安裝，請執行 pip install 'psycopg[binary]>=3.2'"
            ) from exc
        self._conn = psycopg.connect(url, autocommit=False)
        _run_migrations_pg(self._conn, _MIGRATIONS_DIR / "shared")

    def _cur(self) -> Any:
        return self._conn.cursor()

    def add_term(
        self,
        canonical_term: str,
        domain_tag: str,
        language: str = "zh",
        *,
        phonetic_pinyin: str = "",
        description: str = "",
        priority_weight: float = 1.0,
        status: str = "active",
        created_by: str = "system",
    ) -> int:
        cur = self._cur()
        if domain_tag and domain_tag.strip():
            cur.execute(
                """
                INSERT INTO glossary_domains (name, created_by)
                VALUES (%s, %s)
                ON CONFLICT (name) DO NOTHING
                """,
                (domain_tag, created_by),
            )
        cur.execute(
            """
            INSERT INTO glossary_terms
                (canonical_term, domain_tag, language, phonetic_pinyin,
                 description, priority_weight, status, created_by)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (canonical_term, domain_tag, language) DO UPDATE
                SET updated_at = CURRENT_TIMESTAMP
            RETURNING id
            """,
            (
                canonical_term,
                domain_tag,
                language,
                phonetic_pinyin,
                description,
                priority_weight,
                status,
                created_by,
            ),
        )
        row = cur.fetchone()
        if row is None:
            cur.execute(
                "SELECT id FROM glossary_terms "
                "WHERE canonical_term=%s AND domain_tag=%s AND language=%s",
                (canonical_term, domain_tag, language),
            )
            row = cur.fetchone()
        self._conn.commit()
        return row[0]

    def get_term(self, term_id: int) -> GlossaryTerm | None:
        cur = self._cur()
        cur.execute("SELECT * FROM glossary_terms WHERE id=%s", (term_id,))
        row = cur.fetchone()
        if row is None:
            return None
        cols = [d[0] for d in cur.description]
        return _dict_to_term(dict(zip(cols, row)))

    def get_term_by_canonical(
        self, canonical_term: str, domain_tag: str, language: str = "zh"
    ) -> GlossaryTerm | None:
        cur = self._cur()
        cur.execute(
            "SELECT * FROM glossary_terms "
            "WHERE canonical_term=%s AND domain_tag=%s AND language=%s",
            (canonical_term, domain_tag, language),
        )
        row = cur.fetchone()
        if row is None:
            return None
        cols = [d[0] for d in cur.description]
        return _dict_to_term(dict(zip(cols, row)))

    def list_terms(
        self,
        domain_tag: str | None = None,
        language: str | None = None,
        status: str | None = None,
    ) -> list[GlossaryTerm]:
        clauses: list[str] = []
        params: list[Any] = []
        if domain_tag is not None:
            clauses.append("domain_tag=%s")
            params.append(domain_tag)
        if language is not None:
            clauses.append("language=%s")
            params.append(language)
        if status is not None:
            clauses.append("status=%s")
            params.append(status)
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        cur = self._cur()
        cur.execute(
            f"SELECT * FROM glossary_terms {where} "
            "ORDER BY priority_weight DESC, hit_count DESC",
            params,
        )
        cols = [d[0] for d in cur.description]
        return [_dict_to_term(dict(zip(cols, r))) for r in cur.fetchall()]

    def increment_hit_count(self, term_id: int) -> None:
        cur = self._cur()
        cur.execute(
            "UPDATE glossary_terms SET hit_count = hit_count + 1, "
            "updated_at = CURRENT_TIMESTAMP WHERE id=%s",
            (term_id,),
        )
        self._conn.commit()

    def bump_priority_weight(self, term_id: int, delta: float = 0.5) -> None:
        cur = self._cur()
        cur.execute(
            "UPDATE glossary_terms SET priority_weight = priority_weight + %s, "
            "updated_at = CURRENT_TIMESTAMP WHERE id=%s",
            (delta, term_id),
        )
        self._conn.commit()

    def update_phonetic_pinyin(self, term_id: int, phonetic_pinyin: str) -> None:
        cur = self._cur()
        cur.execute(
            "UPDATE glossary_terms SET phonetic_pinyin=%s, "
            "updated_at = CURRENT_TIMESTAMP WHERE id=%s",
            (phonetic_pinyin, term_id),
        )
        self._conn.commit()

    def list_terms_with_aliases(
        self,
        domain_tag: str,
        language: str = "zh",
        status: str = "active",
    ) -> list[tuple[GlossaryTerm, list[GlossaryAlias]]]:
        terms = self.list_terms(domain_tag=domain_tag, language=language, status=status)
        return [(t, self.list_aliases(t.id)) for t in terms]

    def upsert_alias(
        self,
        term_id: int,
        alias_text: str,
        source: str,
        *,
        alias_pinyin: str = "",
        confidence_score: float = 1.0,
        is_verified: int = 0,
        created_by: str = "system",
    ) -> int:
        cur = self._cur()
        cur.execute(
            """
            INSERT INTO glossary_aliases
                (term_id, alias_text, alias_pinyin, source,
                 confidence_score, is_verified, created_by)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (term_id, alias_text) DO UPDATE
                SET last_seen_at = CURRENT_TIMESTAMP,
                    occurrence_count = glossary_aliases.occurrence_count + 1,
                    confidence_score = EXCLUDED.confidence_score,
                    is_verified = GREATEST(glossary_aliases.is_verified, EXCLUDED.is_verified)
            RETURNING id
            """,
            (
                term_id,
                alias_text,
                alias_pinyin,
                source,
                confidence_score,
                is_verified,
                created_by,
            ),
        )
        row = cur.fetchone()
        if row is None:
            cur.execute(
                "SELECT id FROM glossary_aliases WHERE term_id=%s AND alias_text=%s",
                (term_id, alias_text),
            )
            row = cur.fetchone()
        self._conn.commit()
        return row[0]

    def list_aliases(self, term_id: int) -> list[GlossaryAlias]:
        cur = self._cur()
        cur.execute(
            "SELECT * FROM glossary_aliases WHERE term_id=%s "
            "ORDER BY occurrence_count DESC",
            (term_id,),
        )
        cols = [d[0] for d in cur.description]
        return [_dict_to_alias(dict(zip(cols, r))) for r in cur.fetchall()]

    def increment_alias_occurrence(self, alias_id: int) -> None:
        cur = self._cur()
        cur.execute(
            "UPDATE glossary_aliases SET occurrence_count = occurrence_count + 1, "
            "last_seen_at = CURRENT_TIMESTAMP WHERE id=%s",
            (alias_id,),
        )
        cur.execute(
            "UPDATE glossary_aliases SET is_verified = 1 "
            "WHERE id=%s AND occurrence_count >= 3",
            (alias_id,),
        )
        self._conn.commit()

    def get_alias(self, term_id: int, alias_text: str) -> "GlossaryAlias | None":
        cur = self._cur()
        cur.execute(
            "SELECT * FROM glossary_aliases WHERE term_id=%s AND alias_text=%s",
            (term_id, alias_text),
        )
        row = cur.fetchone()
        if row is None:
            return None
        cols = [d[0] for d in cur.description]
        return _dict_to_alias(dict(zip(cols, row)))

    def get_alias_by_id(self, alias_id: int) -> GlossaryAlias | None:
        cur = self._cur()
        cur.execute("SELECT * FROM glossary_aliases WHERE id=%s", (alias_id,))
        row = cur.fetchone()
        if row is None:
            return None
        cols = [d[0] for d in cur.description]
        return _dict_to_alias(dict(zip(cols, row)))

    def delete_alias(self, alias_id: int) -> bool:
        cur = self._cur()
        cur.execute("DELETE FROM glossary_aliases WHERE id=%s", (alias_id,))
        deleted = cur.rowcount > 0
        self._conn.commit()
        return deleted

    @staticmethod
    def _revoke_where(
        created_by: str,
        since: datetime | None,
        source: str,
    ) -> tuple[str, tuple[Any, ...]]:
        if since is not None:
            return (
                "created_by=%s AND source=%s AND last_seen_at >= %s",
                (created_by, source, since),
            )
        return ("created_by=%s AND source=%s", (created_by, source))

    def preview_revoke_aliases(
        self,
        created_by: str,
        since: datetime | None = None,
        source: str = "llm_auto",
    ) -> list[GlossaryAlias]:
        """預覽將被 revoke_aliases 刪除的別名清單（PostgreSQL）。"""
        cur = self._cur()
        where, params = self._revoke_where(created_by, since, source)
        cur.execute(
            f"SELECT * FROM glossary_aliases WHERE {where} ORDER BY id ASC",
            params,
        )
        cols = [d[0] for d in cur.description]
        return [_dict_to_alias(dict(zip(cols, r))) for r in cur.fetchall()]

    def revoke_aliases(
        self,
        created_by: str,
        since: datetime | None = None,
        source: str = "llm_auto",
    ) -> int:
        cur = self._cur()
        where, params = self._revoke_where(created_by, since, source)
        cur.execute(f"DELETE FROM glossary_aliases WHERE {where}", params)
        count = cur.rowcount
        self._conn.commit()
        return count

    def verify_alias(self, term_id: int, alias_text: str) -> None:
        """將指定別名的 is_verified 設為 1（PostgreSQL）。"""
        cur = self._cur()
        cur.execute(
            "SELECT id FROM glossary_aliases WHERE term_id=%s AND alias_text=%s",
            (term_id, alias_text),
        )
        row = cur.fetchone()
        if row is None:
            raise ValueError(f"找不到別名：{alias_text}（term_id={term_id}）")
        cur.execute(
            "UPDATE glossary_aliases SET is_verified=1 WHERE term_id=%s AND alias_text=%s",
            (term_id, alias_text),
        )
        self._conn.commit()

    def unverify_alias(self, term_id: int, alias_text: str) -> None:
        """將指定別名的 is_verified 設為 0（PostgreSQL）。"""
        cur = self._cur()
        cur.execute(
            "SELECT id FROM glossary_aliases WHERE term_id=%s AND alias_text=%s",
            (term_id, alias_text),
        )
        if cur.fetchone() is None:
            raise ValueError(f"找不到別名：{alias_text}（term_id={term_id}）")
        cur.execute(
            "UPDATE glossary_aliases SET is_verified=0 WHERE term_id=%s AND alias_text=%s",
            (term_id, alias_text),
        )
        self._conn.commit()

    def set_term_status(self, term_id: int, status: str) -> None:
        """設定詞條狀態（PostgreSQL）。deprecated 詞條不可重新啟用。"""
        cur = self._cur()
        cur.execute(
            "SELECT status FROM glossary_terms WHERE id=%s", (term_id,)
        )
        row = cur.fetchone()
        if row is None:
            raise ValueError(f"找不到詞條：{term_id}")
        current_status: str = row[0]
        if current_status == "deprecated" and status != "deprecated":
            raise ValueError(
                f"詞條 {term_id} 目前狀態為 deprecated，不允許轉為 {status!r}"
            )
        cur.execute(
            "UPDATE glossary_terms SET status=%s, updated_at=CURRENT_TIMESTAMP WHERE id=%s",
            (status, term_id),
        )
        self._conn.commit()

    def stats(self, domain_tag: str | None = None) -> GlossaryStats:
        cur = self._cur()
        where = "WHERE domain_tag=%s" if domain_tag else ""
        params: list[Any] = [domain_tag] if domain_tag else []
        cur.execute(f"SELECT COUNT(*) FROM glossary_terms {where}", params)
        total = cur.fetchone()[0]
        and_or_where = "AND" if domain_tag else "WHERE"
        cur.execute(
            f"SELECT COUNT(*) FROM glossary_terms {where} {and_or_where} status='active'",
            params,
        )
        active = cur.fetchone()[0]
        cur.execute(
            f"SELECT COUNT(*) FROM glossary_terms {where} {and_or_where} status='candidate'",
            params,
        )
        candidate = cur.fetchone()[0]
        if domain_tag:
            cur.execute(
                "SELECT COUNT(*) FROM glossary_aliases a "
                "JOIN glossary_terms t ON a.term_id = t.id WHERE t.domain_tag=%s",
                (domain_tag,),
            )
            total_aliases = cur.fetchone()[0]
            cur.execute(
                "SELECT COUNT(*) FROM glossary_aliases a "
                "JOIN glossary_terms t ON a.term_id = t.id "
                "WHERE t.domain_tag=%s AND a.is_verified=1",
                (domain_tag,),
            )
            verified_aliases = cur.fetchone()[0]
        else:
            cur.execute("SELECT COUNT(*) FROM glossary_aliases")
            total_aliases = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*) FROM glossary_aliases WHERE is_verified=1")
            verified_aliases = cur.fetchone()[0]
        cur.execute(
            "SELECT name FROM glossary_domains "
            "UNION "
            "SELECT DISTINCT domain_tag AS name FROM glossary_terms "
            "ORDER BY name"
        )
        domains = [r[0] for r in cur.fetchall()]
        return GlossaryStats(
            total_terms=total,
            active_terms=active,
            candidate_terms=candidate,
            total_aliases=total_aliases,
            verified_aliases=verified_aliases,
            domains=domains,
        )

    def list_domains(self) -> list[GlossaryDomain]:
        cur = self._cur()
        cur.execute(f"{_LIST_DOMAINS_SELECT} ORDER BY d.name ASC")
        cols = [d[0] for d in cur.description]
        return [_dict_to_domain(dict(zip(cols, r))) for r in cur.fetchall()]

    def get_domain(self, name: str) -> GlossaryDomain | None:
        cur = self._cur()
        cur.execute(f"{_LIST_DOMAINS_SELECT} WHERE d.name = %s", (name,))
        row = cur.fetchone()
        if row is None:
            return None
        cols = [d[0] for d in cur.description]
        return _dict_to_domain(dict(zip(cols, row)))

    def create_domain(
        self,
        name: str,
        description: str = "",
        created_by: str | None = None,
    ) -> GlossaryDomain:
        cleaned = validate_domain_name(name)
        desc = description or ""
        cur = self._cur()
        cur.execute("SELECT name FROM glossary_domains WHERE name=%s", (cleaned,))
        if cur.fetchone() is not None:
            raise DomainAlreadyExistsError(f"領域名稱已存在：{cleaned}")
        try:
            cur.execute(
                """
                INSERT INTO glossary_domains (name, description, created_by)
                VALUES (%s, %s, %s)
                """,
                (cleaned, desc, created_by),
            )
            self._conn.commit()
        except Exception as exc:
            self._conn.rollback()
            if "unique" in str(exc).lower() or "duplicate" in str(exc).lower():
                raise DomainAlreadyExistsError(f"領域名稱已存在：{cleaned}") from exc
            raise
        created = self.get_domain(cleaned)
        assert created is not None
        return created

    def update_domain(
        self,
        name: str,
        *,
        new_name: str | None = None,
        description: str | None = None,
    ) -> GlossaryDomain:
        existing = self.get_domain(name)
        if existing is None:
            raise DomainNotFoundError(f"找不到領域：{name}")

        target_name = validate_domain_name(new_name) if new_name is not None else name
        if target_name != name and self.get_domain(target_name) is not None:
            raise DomainAlreadyExistsError(f"領域名稱已存在：{target_name}")

        next_desc = existing.description if description is None else (description or "")
        cur = self._cur()
        try:
            if target_name != name:
                cur.execute(
                    "UPDATE glossary_domains "
                    "SET name=%s, description=%s, updated_at=CURRENT_TIMESTAMP "
                    "WHERE name=%s",
                    (target_name, next_desc, name),
                )
                cur.execute(
                    "UPDATE glossary_terms "
                    "SET domain_tag=%s, updated_at=CURRENT_TIMESTAMP "
                    "WHERE domain_tag=%s",
                    (target_name, name),
                )
            else:
                cur.execute(
                    "UPDATE glossary_domains "
                    "SET description=%s, updated_at=CURRENT_TIMESTAMP "
                    "WHERE name=%s",
                    (next_desc, name),
                )
            self._conn.commit()
        except Exception as exc:
            self._conn.rollback()
            if "unique" in str(exc).lower() or "duplicate" in str(exc).lower():
                raise DomainAlreadyExistsError(f"領域名稱已存在：{target_name}") from exc
            raise
        updated = self.get_domain(target_name)
        assert updated is not None
        return updated

    def delete_domain(
        self,
        name: str,
        *,
        mode: str = "delete_terms",
        target_domain: str | None = None,
    ) -> dict[str, int]:
        cur = self._cur()
        return _delete_domain_impl(
            self,
            self._conn,
            cur.execute,
            "%s",
            name,
            mode=mode,
            target_domain=target_domain,
        )

    def close(self) -> None:
        self._conn.close()


# ── SQLite JobRepo ────────────────────────────────────────────────────────


class _SqliteJobRepo(JobRepo):
    """SQLite 後端的本機任務 Repository。"""

    def __init__(self, db_path: str) -> None:
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        _run_migrations_sqlite(self._conn, _MIGRATIONS_DIR / "local")

    def create_job(
        self,
        job_id: str,
        audio_uri: str,
        domain_tag: str = "general",
        *,
        raw_asr_path: str | None = None,
        output_stem: str | None = None,
        transcript_path: str | None = None,
        job_status: str = "pending",
        request_params: str | None = None,
        title: str | None = None,
        audio_path: str | None = None,
        audio_duration_sec: float | None = None,
        kind: str = "raw_asr",
    ) -> None:
        self._conn.execute(
            """
            INSERT INTO transcription_jobs
                (job_id, audio_uri, domain_tag, raw_asr_path, output_stem, transcript_path,
                 job_status, request_params, title, audio_path, audio_duration_sec, kind)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (job_id, audio_uri, domain_tag, raw_asr_path, output_stem, transcript_path,
             job_status, request_params, title, audio_path, audio_duration_sec, kind),
        )
        self._conn.commit()

    def mark_stale_jobs_failed(self, error_message: str = "服務重啟中斷") -> int:
        affected_row = self._conn.execute(
            """
            SELECT COUNT(*) FROM transcription_jobs
             WHERE job_status IN ('queued', 'running', 'cancelling')
                OR summary_status IN ('queued', 'running', 'cancelling')
            """
        ).fetchone()
        affected_count = int(affected_row[0]) if affected_row else 0
        self._conn.execute(
            """
            UPDATE transcription_jobs
               SET job_status='failed',
                   finished_at=CURRENT_TIMESTAMP,
                   error_message=?,
                   stage=NULL,
                   stage_progress=NULL,
                   stage_started_at=NULL,
                   llm_loading=0
             WHERE job_status IN ('queued', 'running', 'cancelling')
            """,
            (error_message,),
        )
        self._conn.execute(
            """
            UPDATE transcription_jobs
               SET summary_status='failed',
                   summary_error=?,
                   summary_updated_at=CURRENT_TIMESTAMP
             WHERE summary_status IN ('queued', 'running', 'cancelling')
            """,
            (error_message,),
        )
        self._conn.commit()
        return affected_count

    def update_summary_status(
        self,
        job_id: str,
        status: str | None,
        error: str | None = None,
        *,
        only_if_status: str | Sequence[str] | None = None,
    ) -> bool:
        if isinstance(only_if_status, (list, tuple, set, frozenset)):
            statuses = list(only_if_status)
            if not statuses:
                return False
            placeholders = ",".join("?" * len(statuses))
            cur = self._conn.execute(
                f"""
                UPDATE transcription_jobs
                   SET summary_status=?,
                       summary_error=?,
                       summary_updated_at=CURRENT_TIMESTAMP
                 WHERE job_id=? AND summary_status IN ({placeholders})
                """,
                (status, error, job_id, *statuses),
            )
        elif only_if_status is not None:
            cur = self._conn.execute(
                """
                UPDATE transcription_jobs
                   SET summary_status=?,
                       summary_error=?,
                       summary_updated_at=CURRENT_TIMESTAMP
                 WHERE job_id=? AND summary_status=?
                """,
                (status, error, job_id, only_if_status),
            )
        else:
            cur = self._conn.execute(
                """
                UPDATE transcription_jobs
                   SET summary_status=?,
                       summary_error=?,
                       summary_updated_at=CURRENT_TIMESTAMP
                 WHERE job_id=?
                """,
                (status, error, job_id),
            )
        self._conn.commit()
        return cur.rowcount > 0

    def update_job_cancelling(self, job_id: str) -> None:
        self._conn.execute(
            """
            UPDATE transcription_jobs
               SET job_status='cancelling'
             WHERE job_id=?
               AND job_status NOT IN ('llm_done', 'human_reviewed', 'failed', 'cancelled')
            """,
            (job_id,),
        )
        self._conn.commit()

    def update_job_started(self, job_id: str) -> None:
        self._conn.execute(
            """
            UPDATE transcription_jobs
               SET job_status='running',
                   started_at=CURRENT_TIMESTAMP
             WHERE job_id=?
               AND job_status IN ('queued', 'running')
            """,
            (job_id,),
        )
        self._conn.commit()

    def update_job_finished(
        self,
        job_id: str,
        status: str,
        *,
        result_summary: dict[str, Any] | None = None,
        warnings: list[str] | None = None,
        error_message: str | None = None,
    ) -> None:
        self._conn.execute(
            """
            UPDATE transcription_jobs
               SET job_status=?,
                   finished_at=CURRENT_TIMESTAMP,
                   result_summary=?,
                   warnings=?,
                   error_message=?,
                   stage=NULL,
                   stage_progress=NULL,
                   stage_started_at=NULL,
                   llm_loading=0
             WHERE job_id=?
            """,
            (
                status,
                json.dumps(result_summary, ensure_ascii=False) if result_summary is not None else None,
                json.dumps(warnings or [], ensure_ascii=False),
                error_message,
                job_id,
            ),
        )
        self._conn.commit()

    def update_job_audio_path(self, job_id: str, audio_path: str | None) -> None:
        self._conn.execute(
            "UPDATE transcription_jobs SET audio_path=? WHERE job_id=?",
            (audio_path, job_id),
        )
        self._conn.commit()

    def update_job_raw_asr_path(self, job_id: str, raw_asr_path: str | None) -> None:
        self._conn.execute(
            "UPDATE transcription_jobs SET raw_asr_path=? WHERE job_id=?",
            (raw_asr_path, job_id),
        )
        self._conn.commit()

    def update_job_stage(
        self,
        job_id: str,
        stage: str | None,
        stage_progress: "dict[str, int] | None" = None,
        *,
        llm_loading: bool = False,
    ) -> None:
        progress_json = (
            json.dumps(stage_progress, ensure_ascii=False) if stage_progress is not None else None
        )
        if stage is None:
            # 清空所有 stage 欄位（任務結束）
            self._conn.execute(
                """
                UPDATE transcription_jobs
                   SET stage=NULL,
                       stage_progress=NULL,
                       stage_started_at=NULL,
                       llm_loading=0
                 WHERE job_id=?
                """,
                (job_id,),
            )
        else:
            self._conn.execute(
                """
                UPDATE transcription_jobs
                   SET stage=?,
                       stage_progress=?,
                       stage_started_at=CURRENT_TIMESTAMP,
                       llm_loading=?
                 WHERE job_id=?
                   AND job_status NOT IN ('cancelling', 'cancelled', 'llm_done', 'human_reviewed', 'failed')
                """,
                (stage, progress_json, 1 if llm_loading else 0, job_id),
            )
        self._conn.commit()

    def update_request_params(self, job_id: str, request_params_json: str) -> None:
        self._conn.execute(
            "UPDATE transcription_jobs SET request_params=? WHERE job_id=?",
            (request_params_json, job_id),
        )
        self._conn.commit()

    def append_job_warnings(self, job_id: str, new_warnings: list[str]) -> None:
        if not new_warnings:
            return
        row = self._conn.execute(
            "SELECT warnings FROM transcription_jobs WHERE job_id=?",
            (job_id,),
        ).fetchone()
        if row is None:
            return
        raw = row["warnings"]
        existing: list[str] = []
        if raw:
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, list):
                    existing = [
                        item for item in parsed if isinstance(item, str) and item.strip()
                    ]
            except (json.JSONDecodeError, ValueError):
                existing = []
        seen = set(existing)
        changed = False
        for item in new_warnings:
            if isinstance(item, str) and item.strip() and item not in seen:
                existing.append(item)
                seen.add(item)
                changed = True
        if not changed:
            return
        self._conn.execute(
            "UPDATE transcription_jobs SET warnings=? WHERE job_id=?",
            (json.dumps(existing, ensure_ascii=False), job_id),
        )
        self._conn.commit()

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        row = self._conn.execute(
            "SELECT * FROM transcription_jobs WHERE job_id=?", (job_id,)
        ).fetchone()
        return dict(row) if row else None

    def list_jobs(
        self,
        *,
        status: str | Sequence[str] | None = None,
        domain_tag: str | None = None,
        kind: str | None = None,
        q: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int]:
        clauses: list[str] = []
        params: list[Any] = []
        if isinstance(status, (list, tuple, set, frozenset)):
            statuses = list(status)
            clauses.append(f"job_status IN ({','.join('?' * len(statuses))})")
            params.extend(statuses)
        elif status is not None:
            clauses.append("job_status=?")
            params.append(status)
        if domain_tag is not None:
            clauses.append("domain_tag=?")
            params.append(domain_tag)
        if kind is not None:
            clauses.append("kind=?")
            params.append(kind)
        if q is not None and q.strip():
            # 字面比對：跳脫 LIKE 萬用字元
            needle = q.strip().lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            pattern = f"%{needle}%"
            clauses.append(
                "(LOWER(COALESCE(title,'')) LIKE ? ESCAPE '\\'"
                " OR LOWER(COALESCE(audio_uri,'')) LIKE ? ESCAPE '\\'"
                " OR LOWER(COALESCE(output_stem,'')) LIKE ? ESCAPE '\\')"
            )
            params.extend([pattern, pattern, pattern])
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        total: int = self._conn.execute(
            f"SELECT COUNT(*) FROM transcription_jobs {where}",
            params,
        ).fetchone()[0]
        rows = self._conn.execute(
            f"SELECT * FROM transcription_jobs {where} "
            "ORDER BY created_at DESC, rowid DESC LIMIT ? OFFSET ?",
            [*params, limit, offset],
        ).fetchall()
        return [dict(r) for r in rows], total

    def update_job_status(self, job_id: str, status: str) -> None:
        self._conn.execute(
            "UPDATE transcription_jobs SET job_status=? WHERE job_id=?",
            (status, job_id),
        )
        self._conn.commit()

    def update_llm_corrected_text(
        self,
        job_id: str,
        corrected_texts: dict[str, str],
        *,
        fusion_applied: bool | None = None,
    ) -> None:
        payload = json.dumps(corrected_texts, ensure_ascii=False)
        if fusion_applied is None:
            self._conn.execute(
                "UPDATE transcription_jobs SET llm_corrected_text=? WHERE job_id=?",
                (payload, job_id),
            )
        else:
            self._conn.execute(
                "UPDATE transcription_jobs SET llm_corrected_text=?, llm_fusion_applied=? "
                "WHERE job_id=?",
                (payload, 1 if fusion_applied else 0, job_id),
            )
        self._conn.commit()

    def add_correction_log(
        self,
        job_id: str,
        segment_id: int,
        term_id: int | None,
        wrong_span: str,
        corrected_span: str,
        context_snippet: str,
        correction_source: str,
        confidence: float,
        engine_votes: dict[str, str | None],
    ) -> None:
        self._conn.execute(
            """
            INSERT INTO correction_logs
                (job_id, segment_id, term_id, wrong_span, corrected_span,
                 context_snippet, correction_source, confidence, engine_votes)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                job_id,
                segment_id,
                term_id,
                wrong_span,
                corrected_span,
                context_snippet,
                correction_source,
                confidence,
                json.dumps(engine_votes, ensure_ascii=False),
            ),
        )
        self._conn.commit()

    def update_transcript_path(self, job_id: str, transcript_path: str) -> None:
        self._conn.execute(
            "UPDATE transcription_jobs SET transcript_path=? WHERE job_id=?",
            (transcript_path, job_id),
        )
        self._conn.commit()

    def update_final_text(self, job_id: str, final_text: str) -> None:
        self._conn.execute(
            """
            UPDATE transcription_jobs
               SET human_final_text=?,
                   job_status='human_reviewed',
                   reviewed_at=CURRENT_TIMESTAMP
             WHERE job_id=?
            """,
            (final_text, job_id),
        )
        self._conn.commit()

    def find_job_by_transcript(self, transcript_path: str) -> dict[str, Any] | None:
        row = self._conn.execute(
            "SELECT * FROM transcription_jobs WHERE transcript_path=?",
            (transcript_path,),
        ).fetchone()
        return dict(row) if row else None

    def list_corrections(self, job_id: str) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            "SELECT * FROM correction_logs WHERE job_id=? ORDER BY id ASC",
            (job_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    def add_alias_observation(
        self,
        alias_text: str,
        canonical_term: str,
        domain_tag: str,
        recording_hash: str,
        engine: str,
    ) -> None:
        self._conn.execute(
            """
            INSERT OR IGNORE INTO alias_observations
                (alias_text, canonical_term, domain_tag, recording_hash, engine)
            VALUES (?, ?, ?, ?, ?)
            """,
            (alias_text, canonical_term, domain_tag, recording_hash, engine),
        )
        self._conn.commit()

    def count_alias_observations(
        self,
        alias_text: str,
        canonical_term: str,
        domain_tag: str,
    ) -> tuple[int, int]:
        row = self._conn.execute(
            """
            SELECT COUNT(DISTINCT engine) AS distinct_engines,
                   COUNT(DISTINCT recording_hash) AS distinct_recordings
              FROM alias_observations
             WHERE alias_text=? AND canonical_term=? AND domain_tag=?
            """,
            (alias_text, canonical_term, domain_tag),
        ).fetchone()
        if row is None:
            return (0, 0)
        return (row[0], row[1])

    def close(self) -> None:
        self._conn.close()

    def delete_job(self, job_id: str) -> bool:
        cur = self._conn.execute(
            "DELETE FROM transcription_jobs WHERE job_id=?", (job_id,)
        )
        deleted = cur.rowcount > 0
        self._conn.commit()
        return deleted

    def count_active_jobs_for_domain(self, domain_tag: str) -> int:
        row = self._conn.execute(
            """
            SELECT COUNT(*) FROM transcription_jobs
            WHERE domain_tag=?
              AND (
                job_status IN ('queued', 'running', 'cancelling', 'transcribing', 'processing')
                OR summary_status IN ('queued', 'running', 'cancelling')
              )
            """,
            (domain_tag,),
        ).fetchone()
        return int(row[0]) if row else 0

    def list_cancelling_job_ids(self) -> tuple[list[str], list[str]]:
        job_rows = self._conn.execute(
            "SELECT job_id FROM transcription_jobs WHERE job_status='cancelling'"
        ).fetchall()
        summary_rows = self._conn.execute(
            "SELECT job_id FROM transcription_jobs WHERE summary_status='cancelling'"
        ).fetchall()
        return (
            [str(r["job_id"]) for r in job_rows if r["job_id"]],
            [str(r["job_id"]) for r in summary_rows if r["job_id"]],
        )

    def rename_domain_references(self, old_name: str, new_name: str) -> tuple[int, int]:
        rows = self._conn.execute(
            "SELECT job_id, request_params FROM transcription_jobs WHERE domain_tag=?",
            (old_name,),
        ).fetchall()
        jobs_updated = 0
        for row in rows:
            raw_params = row["request_params"]
            updated_params = raw_params
            if isinstance(raw_params, str) and raw_params.strip():
                try:
                    parsed = json.loads(raw_params)
                    if isinstance(parsed, dict) and parsed.get("domain") == old_name:
                        parsed["domain"] = new_name
                        updated_params = json.dumps(parsed, ensure_ascii=False)
                except (json.JSONDecodeError, ValueError):
                    pass
            cur = self._conn.execute(
                "UPDATE transcription_jobs SET domain_tag=?, request_params=? WHERE job_id=?",
                (new_name, updated_params, row["job_id"]),
            )
            jobs_updated += cur.rowcount

        # 遇目標領域已存在相同觀察唯一鍵時略過衝突列並清除舊領域殘留
        obs_cur = self._conn.execute(
            "UPDATE OR IGNORE alias_observations SET domain_tag=? WHERE domain_tag=?",
            (new_name, old_name),
        )
        obs_updated = obs_cur.rowcount
        self._conn.execute(
            "DELETE FROM alias_observations WHERE domain_tag=?",
            (old_name,),
        )
        self._conn.commit()
        return (jobs_updated, obs_updated)

    def clear_domain_observations(self, domain_tag: str) -> int:
        cur = self._conn.execute(
            "DELETE FROM alias_observations WHERE domain_tag=?",
            (domain_tag,),
        )
        self._conn.commit()
        return cur.rowcount


# ── 工廠函式 ──────────────────────────────────────────────────────────────


_WINDOWS_DRIVE_PREFIX_RE = re.compile(r"^/[A-Za-z]:[\\/]")


def sqlite_db_path_from_url(url: str) -> str:
    """從 ``sqlite:///`` URL 解析資料庫路徑，正規化 Windows 磁碟機四斜線前綴。"""
    db_path = url[len("sqlite:///"):]
    if _WINDOWS_DRIVE_PREFIX_RE.match(db_path):
        db_path = db_path[1:]
    return db_path


_sqlite_db_path_from_url = sqlite_db_path_from_url


def open_glossary_repo(url: str) -> GlossaryRepo:
    """依連線字串開啟詞庫 Repository。

    Args:
        url: ``sqlite:///path/to/db`` 或 ``postgresql://...``

    Returns:
        GlossaryRepo 實作。

    Raises:
        ValueError: 若 URL 格式不支援。
    """
    if url.startswith("sqlite:///"):
        db_path = _sqlite_db_path_from_url(url)
        return _SqliteGlossaryRepo(db_path)
    if url.startswith("postgresql://") or url.startswith("postgres://"):
        return _PgGlossaryRepo(url)
    raise ValueError(
        f"不支援的詞庫 URL 格式：{url!r}。"
        "請使用 sqlite:///path 或 postgresql://user:pass@host/dbname"
    )


def open_job_repo(url: str) -> JobRepo:
    """開啟本機任務 Repository（僅支援 SQLite）。

    Args:
        url: ``sqlite:///path/to/jobs.db``

    Returns:
        JobRepo 實作。
    """
    if url.startswith("sqlite:///"):
        db_path = _sqlite_db_path_from_url(url)
        return _SqliteJobRepo(db_path)
    raise ValueError(
        f"任務 Repository 不支援 PostgreSQL（含會議內容）：{url!r}。"
        "請使用 sqlite:///path"
    )


# ── 輔助轉換函式 ──────────────────────────────────────────────────────────


def _row_to_term(row: sqlite3.Row) -> GlossaryTerm:
    return GlossaryTerm(
        id=row["id"],
        canonical_term=row["canonical_term"],
        phonetic_pinyin=row["phonetic_pinyin"] or "",
        domain_tag=row["domain_tag"],
        language=row["language"],
        description=row["description"] or "",
        priority_weight=row["priority_weight"],
        hit_count=row["hit_count"],
        status=row["status"],
        created_by=row["created_by"],
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
    )


def _dict_to_term(d: dict[str, Any]) -> GlossaryTerm:
    return GlossaryTerm(
        id=d["id"],
        canonical_term=d["canonical_term"],
        phonetic_pinyin=d.get("phonetic_pinyin") or "",
        domain_tag=d["domain_tag"],
        language=d["language"],
        description=d.get("description") or "",
        priority_weight=d["priority_weight"],
        hit_count=d["hit_count"],
        status=d["status"],
        created_by=d["created_by"],
        created_at=str(d.get("created_at", "")),
        updated_at=str(d.get("updated_at", "")),
    )


def _row_to_alias(row: sqlite3.Row) -> GlossaryAlias:
    return GlossaryAlias(
        id=row["id"],
        term_id=row["term_id"],
        alias_text=row["alias_text"],
        alias_pinyin=row["alias_pinyin"] or "",
        source=row["source"],
        occurrence_count=row["occurrence_count"],
        confidence_score=row["confidence_score"],
        is_verified=row["is_verified"],
        created_by=row["created_by"],
        last_seen_at=str(row["last_seen_at"]),
    )


def _dict_to_alias(d: dict[str, Any]) -> GlossaryAlias:
    return GlossaryAlias(
        id=d["id"],
        term_id=d["term_id"],
        alias_text=d["alias_text"],
        alias_pinyin=d.get("alias_pinyin") or "",
        source=d["source"],
        occurrence_count=d["occurrence_count"],
        confidence_score=d["confidence_score"],
        is_verified=d["is_verified"],
        created_by=d["created_by"],
        last_seen_at=str(d.get("last_seen_at", "")),
    )


def _row_to_domain(row: sqlite3.Row) -> GlossaryDomain:
    return GlossaryDomain(
        name=row["name"],
        description=row["description"] or "",
        term_count=int(row["term_count"] or 0),
        active_term_count=int(row["active_term_count"] or 0),
        alias_count=int(row["alias_count"] or 0),
        verified_alias_count=int(row["verified_alias_count"] or 0),
        created_by=row["created_by"],
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
    )


def _dict_to_domain(d: dict[str, Any]) -> GlossaryDomain:
    return GlossaryDomain(
        name=d["name"],
        description=d.get("description") or "",
        term_count=int(d.get("term_count") or 0),
        active_term_count=int(d.get("active_term_count") or 0),
        alias_count=int(d.get("alias_count") or 0),
        verified_alias_count=int(d.get("verified_alias_count") or 0),
        created_by=d.get("created_by"),
        created_at=str(d.get("created_at", "")),
        updated_at=str(d.get("updated_at", "")),
    )
