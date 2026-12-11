-- 任務是否真的跑過 LLM 融合（審查修正 2026-12-11）
-- 版本：003
-- 說明：llm_corrected_text 在未融合時也會存規則替換或計時引擎文字，
--       eval 需靠此欄位判斷要不要產出 llm 階段。
--       1 = 有跑 LLM 融合，0 = 沒有（規則替換或原始引擎文字），NULL = 此欄位加入前的舊任務（未知）

ALTER TABLE transcription_jobs ADD COLUMN llm_fusion_applied INTEGER;
