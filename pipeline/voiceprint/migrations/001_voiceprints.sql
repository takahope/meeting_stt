-- 本機說話者聲紋資料庫結構（僅存本機 SQLite）
-- 版本：001

CREATE TABLE IF NOT EXISTS schema_migrations (
    version TEXT PRIMARY KEY,
    applied_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- 1. 人物名冊：本機全域說話者 Profile
CREATE TABLE IF NOT EXISTS voiceprint_profiles (
    profile_id TEXT PRIMARY KEY,
    display_name TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- 2. 語音樣本：經乾淨擷取後保留於本機磁碟之單人語音片段
CREATE TABLE IF NOT EXISTS voiceprint_samples (
    sample_id TEXT PRIMARY KEY,
    profile_id TEXT NOT NULL,
    source_type TEXT NOT NULL,                -- 'enrollment_upload' | 'job_confirmed'
    source_job_id TEXT,                       -- 來源任務 ID（選填）
    source_speaker_label TEXT,                -- 來源說話者標籤（選填）
    language TEXT NOT NULL DEFAULT 'unknown', -- 'zh' | 'en' | 'ja' | 'unknown'
    duration_sec REAL NOT NULL,
    clip_path TEXT NOT NULL,                  -- 相對於 clips_dir 的路徑：{profile_id}/{sample_id}.wav
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (profile_id) REFERENCES voiceprint_profiles(profile_id) ON DELETE CASCADE
);

-- 3. 樣本向量：每筆樣本依不同模型分別保存 L2 正規化 float32 向量
CREATE TABLE IF NOT EXISTS voiceprint_embeddings (
    id INTEGER PRIMARY KEY,
    sample_id TEXT NOT NULL,
    embedding_model TEXT NOT NULL,
    embedding_dim INTEGER NOT NULL,
    vector BLOB NOT NULL,                     -- little-endian float32 二進位序列
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(sample_id, embedding_model),
    FOREIGN KEY (sample_id) REFERENCES voiceprint_samples(sample_id) ON DELETE CASCADE
);

-- 4. 人物比對原型：依 (profile_id, embedding_model) 聚合正規化之原型向量
CREATE TABLE IF NOT EXISTS voiceprint_prototypes (
    id INTEGER PRIMARY KEY,
    profile_id TEXT NOT NULL,
    embedding_model TEXT NOT NULL,
    embedding_dim INTEGER NOT NULL,
    vector BLOB NOT NULL,                     -- little-endian float32 二進位序列
    sample_count INTEGER NOT NULL,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(profile_id, embedding_model),
    FOREIGN KEY (profile_id) REFERENCES voiceprint_profiles(profile_id) ON DELETE CASCADE
);

-- 5. 任務說話者聲紋狀態：記錄單場轉錄各 Speaker Label 的比對／確認狀態與預覽音訊
CREATE TABLE IF NOT EXISTS job_speaker_voiceprints (
    job_id TEXT NOT NULL,
    speaker_label TEXT NOT NULL,
    status TEXT NOT NULL,
    matched_profile_id TEXT,
    score REAL,
    margin REAL,
    embedding_model TEXT,
    candidates_json TEXT NOT NULL DEFAULT '[]',
    preview_clip_path TEXT,
    confirmed_to_voiceprint INTEGER NOT NULL DEFAULT 0,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (job_id, speaker_label),
    FOREIGN KEY (matched_profile_id) REFERENCES voiceprint_profiles(profile_id) ON DELETE SET NULL
);

CREATE INDEX IF NOT EXISTS idx_vp_samples_profile ON voiceprint_samples(profile_id);
CREATE INDEX IF NOT EXISTS idx_vp_embeddings_sample ON voiceprint_embeddings(sample_id);
CREATE INDEX IF NOT EXISTS idx_vp_prototypes_profile ON voiceprint_prototypes(profile_id);
CREATE INDEX IF NOT EXISTS idx_job_spk_vp_profile ON job_speaker_voiceprints(matched_profile_id);
