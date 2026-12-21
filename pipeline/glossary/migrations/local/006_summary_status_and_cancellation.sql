-- 會議總結執行狀態持久化與手動停止支援
-- 版本：006
-- 說明：
--   summary_status     — 會議總結執行狀態：queued | running | cancelling | cancelled | failed | NULL（已完成或尚未執行）
--   summary_error      — 總結失敗或停止原因摘要（不含金鑰）
--   summary_updated_at — 總結狀態最後更新時間

ALTER TABLE transcription_jobs ADD COLUMN summary_status TEXT;
ALTER TABLE transcription_jobs ADD COLUMN summary_error TEXT;
ALTER TABLE transcription_jobs ADD COLUMN summary_updated_at TIMESTAMP;
