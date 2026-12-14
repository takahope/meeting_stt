-- 共用領域主表（SQLite 與 PostgreSQL 皆可執行）
-- 版本：002

CREATE TABLE IF NOT EXISTS glossary_domains (
    name TEXT PRIMARY KEY,
    description TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    created_by TEXT,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- 自動回填既有標準詞所屬領域（SQLite 與 PostgreSQL 皆相容之冪等寫入）
INSERT INTO glossary_domains (name)
SELECT DISTINCT domain_tag
FROM glossary_terms
WHERE TRIM(domain_tag) <> ''
ON CONFLICT (name) DO NOTHING;
