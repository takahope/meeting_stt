-- 本機任務與稽核紀錄表（僅存本機 SQLite，不寫入共用 PostgreSQL）
-- 版本：001

CREATE TABLE IF NOT EXISTS schema_migrations (
    version TEXT PRIMARY KEY,
    applied_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- 3. 轉錄任務主表：保存多引擎初稿路徑、LLM 校正稿與人工定稿
CREATE TABLE IF NOT EXISTS transcription_jobs (
    job_id TEXT PRIMARY KEY,                           -- UUID
    audio_uri TEXT NOT NULL,                           -- 錄音檔路徑或 URI
    domain_tag TEXT NOT NULL DEFAULT 'general',        -- 領域標籤
    raw_asr_path TEXT,                                 -- raw_asr.json 路徑（N 個引擎輸出的共用格式）
    output_stem TEXT,                                  -- 輸出檔案主幹名稱（如 meeting_1）
    transcript_path TEXT,                              -- _transcript.md 路徑
    llm_corrected_text TEXT,                           -- Stage 4 LLM 校正後逐字稿
    human_final_text TEXT,                             -- Stage 5 人工審閱最終定稿（未審閱前為 NULL）
    job_status TEXT NOT NULL DEFAULT 'pending',        -- 'pending' | 'llm_done' | 'human_reviewed'
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    reviewed_at TIMESTAMP
);

-- 4. 改錯稽核紀錄表：追蹤每次自動與人工修正的上下文證據
CREATE TABLE IF NOT EXISTS correction_logs (
    id INTEGER PRIMARY KEY,
    job_id TEXT NOT NULL,
    segment_id INTEGER,                                -- 對應 Segment 編號（§9.2 新增）
    term_id INTEGER,                                   -- 對應詞條 ID（新發現詞彙建檔後回填）
    wrong_span TEXT NOT NULL,                          -- 修改前片段
    corrected_span TEXT NOT NULL,                      -- 修改後片段
    context_snippet TEXT,                              -- 前後各 15 字上下文
    correction_source TEXT NOT NULL,                   -- 'llm_auto' | 'human_diff'
    confidence REAL DEFAULT 1.0,
    engine_votes TEXT,                                 -- JSON：各引擎在該位置的原文
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (job_id) REFERENCES transcription_jobs(job_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_correction_logs_job ON correction_logs(job_id);
