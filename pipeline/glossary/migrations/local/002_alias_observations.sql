-- 別名觀察紀錄表（Ticket 18：從正確稿學習）
-- 版本：002
-- 說明：每次以 --reference 學習時，把本次挖到的別名 × 引擎 × 錄音雜湊各記一筆。
--       同一份 gold 重跑不重複計數（UNIQUE + INSERT OR IGNORE）。

CREATE TABLE IF NOT EXISTS alias_observations (
    id INTEGER PRIMARY KEY,
    alias_text TEXT NOT NULL,                   -- 誤聽別名（原文片段）
    canonical_term TEXT NOT NULL,               -- 對應標準詞
    domain_tag TEXT NOT NULL DEFAULT 'general', -- 領域標籤
    recording_hash TEXT NOT NULL,               -- gold 正規化文字的 sha256（hex）
    engine TEXT NOT NULL,                       -- 引擎名稱，例如 cohere、breeze
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(alias_text, canonical_term, domain_tag, recording_hash, engine)
);

CREATE INDEX IF NOT EXISTS idx_alias_observations_lookup
    ON alias_observations(alias_text, canonical_term, domain_tag);
