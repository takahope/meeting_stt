"""
詞庫 CSV 匯入工具。

CSV 格式（UTF-8，含標題列）：
  canonical_term,description,aliases

其中 aliases 欄位以 | 分隔多個別名，例如：
  資安署,政府資通安全主管機關,治安署|慈安署|食安署

匯入時：
  - source='manual_seed'、is_verified=1
  - 以 phonetic.to_pinyin 自動計算 phonetic_pinyin
"""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pipeline.glossary.repo import GlossaryRepo

from pipeline.glossary.phonetic import to_pinyin


@dataclass
class ImportResult:
    """匯入結果摘要。"""

    terms_added: int
    terms_skipped: int
    aliases_added: int
    errors: list[str]


def import_csv(
    repo: "GlossaryRepo",
    csv_path: Path | str,
    *,
    domain_tag: str,
    language: str = "zh",
    source: str = "manual_seed",
    is_verified: int = 1,
    created_by: str = "system",
) -> ImportResult:
    """從 CSV 檔匯入詞庫種子資料。

    Args:
        repo: 目標 GlossaryRepo。
        csv_path: CSV 檔案路徑。
        domain_tag: 匯入至指定領域標籤。
        language: 語言代碼（預設 zh）。
        source: 別名來源標記（預設 manual_seed）。
        is_verified: 別名驗證狀態（種子詞庫預設 1）。
        created_by: 建立者帳號。

    Returns:
        ImportResult 匯入摘要。
    """
    terms_added = 0
    terms_skipped = 0
    aliases_added = 0
    errors: list[str] = []

    csv_path = Path(csv_path)
    text = csv_path.read_text(encoding="utf-8-sig")  # 相容 BOM
    reader = csv.DictReader(io.StringIO(text))

    for lineno, row in enumerate(reader, start=2):
        canonical = (row.get("canonical_term") or "").strip()
        if not canonical:
            errors.append(f"第 {lineno} 行：canonical_term 為空，跳過")
            continue

        description = (row.get("description") or "").strip()
        aliases_raw = (row.get("aliases") or "").strip()

        # 計算拼音
        try:
            pinyin = to_pinyin(canonical)
        except Exception as exc:
            errors.append(f"第 {lineno} 行 {canonical!r}：拼音計算失敗 {exc}")
            pinyin = ""

        try:
            term_id = repo.add_term(
                canonical,
                domain_tag,
                language,
                phonetic_pinyin=pinyin,
                description=description,
                priority_weight=1.5,  # 種子詞庫預設較高優先權
                status="active",
                created_by=created_by,
            )
            terms_added += 1
        except Exception as exc:
            errors.append(f"第 {lineno} 行 {canonical!r}：寫入詞條失敗 {exc}")
            terms_skipped += 1
            continue

        # 匯入別名
        if aliases_raw:
            for alias_text in aliases_raw.split("|"):
                alias_text = alias_text.strip()
                if not alias_text:
                    continue
                try:
                    alias_pinyin = to_pinyin(alias_text)
                    repo.upsert_alias(
                        term_id,
                        alias_text,
                        source,
                        alias_pinyin=alias_pinyin,
                        confidence_score=1.0,
                        is_verified=is_verified,
                        created_by=created_by,
                    )
                    aliases_added += 1
                except Exception as exc:
                    errors.append(
                        f"第 {lineno} 行別名 {alias_text!r}：寫入失敗 {exc}"
                    )

    return ImportResult(
        terms_added=terms_added,
        terms_skipped=terms_skipped,
        aliases_added=aliases_added,
        errors=errors,
    )
