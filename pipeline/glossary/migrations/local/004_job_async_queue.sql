-- 非同步任務佇列新增欄位（ticket 30）
-- 版本：004
-- 說明：為 POST /api/v1/jobs 非同步化新增六個欄位：
--   error_message  — 失敗時的錯誤訊息
--   started_at     — worker 開始執行時間（queued → running 轉換點）
--   finished_at    — worker 完成時間（running → llm_done | failed 轉換點）
--   warnings       — JSON 陣列：執行過程中的非致命警告
--   result_summary — JSON 物件：原同步回應的 engines/segments/timing/fusion/summary/outputs/exit_code
--   request_params — JSON 物件：建單時的表單參數（不含 API 金鑰與檔案內容）

ALTER TABLE transcription_jobs ADD COLUMN error_message TEXT;
ALTER TABLE transcription_jobs ADD COLUMN started_at TIMESTAMP;
ALTER TABLE transcription_jobs ADD COLUMN finished_at TIMESTAMP;
ALTER TABLE transcription_jobs ADD COLUMN warnings TEXT;        -- JSON array
ALTER TABLE transcription_jobs ADD COLUMN result_summary TEXT;  -- JSON object
ALTER TABLE transcription_jobs ADD COLUMN request_params TEXT;  -- JSON object（不含金鑰）
