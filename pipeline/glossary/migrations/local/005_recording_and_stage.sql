-- 音訊上傳與任務階段進度（ticket 41、42）
-- 版本：005
-- 說明：
--   ticket 41 新增欄位：
--     title            — 錄音標題（選填）
--     audio_path       — 保留的原始音訊絕對路徑；DELETE /jobs/{id}/audio 時清為 NULL
--     audio_duration_sec — ffprobe 測得的音訊秒數
--     kind             — 'raw_asr'（舊型）| 'recording'（新型），既有資料預設 'raw_asr'
--   ticket 42 新增欄位：
--     stage            — 目前處理階段：diarizing | transcribing | correcting | exporting | summarizing | null（已結束）
--     stage_progress   — JSON {done, total} 或 NULL（無進度資訊）
--     stage_started_at — 目前 stage 開始時間
--     llm_loading      — BOOLEAN（0/1）：是否正在等待常駐 llama-server 載入

ALTER TABLE transcription_jobs ADD COLUMN title TEXT;
ALTER TABLE transcription_jobs ADD COLUMN audio_path TEXT;
ALTER TABLE transcription_jobs ADD COLUMN audio_duration_sec REAL;
ALTER TABLE transcription_jobs ADD COLUMN kind TEXT NOT NULL DEFAULT 'raw_asr';
ALTER TABLE transcription_jobs ADD COLUMN stage TEXT;
ALTER TABLE transcription_jobs ADD COLUMN stage_progress TEXT;    -- JSON {done, total}
ALTER TABLE transcription_jobs ADD COLUMN stage_started_at TIMESTAMP;
ALTER TABLE transcription_jobs ADD COLUMN llm_loading INTEGER NOT NULL DEFAULT 0;
