-- 共用詞庫表（SQLite 與 PostgreSQL 皆可執行）
-- 版本：001

CREATE TABLE IF NOT EXISTS schema_migrations (
    version TEXT PRIMARY KEY,
    applied_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- 1. 主詞庫表：儲存標準專有名詞與音韻索引
CREATE TABLE IF NOT EXISTS glossary_terms (
    id INTEGER PRIMARY KEY,                        -- SQLite: rowid alias；PostgreSQL: 整數主鍵
    canonical_term TEXT NOT NULL,                  -- 標準正確詞彙（如 "資安署"）
    phonetic_pinyin TEXT NOT NULL DEFAULT '',      -- 無調號連續拼音（如 "zianshv"）
    domain_tag TEXT NOT NULL DEFAULT 'general',    -- 領域分類（如 "資安"、"醫療"）
    language TEXT NOT NULL DEFAULT 'zh',           -- 語言代碼（預設繁體中文）
    description TEXT DEFAULT '',                   -- 簡短語意說明，供 LLM 判斷上下文
    priority_weight REAL NOT NULL DEFAULT 1.0,     -- 優先權重，影響 Pre-ASR 排序
    hit_count INTEGER NOT NULL DEFAULT 0,          -- 歷史命中與成功校正累計次數
    status TEXT NOT NULL DEFAULT 'active',         -- 狀態：'active' | 'candidate' | 'deprecated'
    created_by TEXT NOT NULL DEFAULT 'system',     -- 建立者（使用者帳號或 'system'）
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (canonical_term, domain_tag, language)
);

CREATE INDEX IF NOT EXISTS idx_terms_domain_status ON glossary_terms(domain_tag, status);
CREATE INDEX IF NOT EXISTS idx_terms_pinyin ON glossary_terms(phonetic_pinyin);
CREATE INDEX IF NOT EXISTS idx_terms_language ON glossary_terms(language);

-- 2. 誤聽別名關聯表：儲存歷史錯字、來源與驗證狀態
CREATE TABLE IF NOT EXISTS glossary_aliases (
    id INTEGER PRIMARY KEY,                        -- SQLite: rowid alias；PostgreSQL: 整數主鍵
    term_id INTEGER NOT NULL,                      -- 關聯至 glossary_terms.id
    alias_text TEXT NOT NULL,                      -- 常見誤聽字（如 "治安署"）
    alias_pinyin TEXT NOT NULL DEFAULT '',         -- 誤聽字無調號拼音
    source TEXT NOT NULL,                          -- 來源：'manual_seed' | 'llm_auto' | 'human_diff'
    occurrence_count INTEGER NOT NULL DEFAULT 1,   -- 該錯字累計出現次數
    confidence_score REAL NOT NULL DEFAULT 1.0,   -- LLM 判定信心度（人工來源固定 1.0）
    is_verified INTEGER NOT NULL DEFAULT 0,        -- 是否啟用（1=已驗證, 0=觀察中）
    created_by TEXT NOT NULL DEFAULT 'system',     -- 建立者
    last_seen_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (term_id) REFERENCES glossary_terms(id) ON DELETE CASCADE,
    UNIQUE (term_id, alias_text)
);

CREATE INDEX IF NOT EXISTS idx_aliases_text ON glossary_aliases(alias_text);
CREATE INDEX IF NOT EXISTS idx_aliases_term ON glossary_aliases(term_id);
