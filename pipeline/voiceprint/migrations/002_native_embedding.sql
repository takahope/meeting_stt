-- 本機說話者聲紋資料庫結構升級
-- 版本：002（於任務說話者狀態表保存 pyannote 原生向量，支援確認入庫時建立雙向量原型）

ALTER TABLE job_speaker_voiceprints ADD COLUMN native_model TEXT;
ALTER TABLE job_speaker_voiceprints ADD COLUMN native_dim INTEGER;
ALTER TABLE job_speaker_voiceprints ADD COLUMN native_vector BLOB;
