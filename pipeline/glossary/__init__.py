"""
pipeline.glossary — 詞庫 Repository 與管理工具。

主要公開介面：
  open_glossary_repo(url) → GlossaryRepo
  open_job_repo(url)      → JobRepo
  to_pinyin(text)         → str
"""

from pipeline.glossary.repo import (
    GlossaryAlias,
    GlossaryRepo,
    GlossaryStats,
    GlossaryTerm,
    JobRepo,
    open_glossary_repo,
    open_job_repo,
)
from pipeline.glossary.phonetic import to_pinyin

__all__ = [
    "GlossaryAlias",
    "GlossaryRepo",
    "GlossaryStats",
    "GlossaryTerm",
    "JobRepo",
    "open_glossary_repo",
    "open_job_repo",
    "to_pinyin",
]
