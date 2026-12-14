# 61: 本機聲紋資料層與雙向量引擎核心（`voiceprints.db`、乾淨片段擷取、`CAM++` ONNX、`pyannote 4.2` 原生適配與比對器）

**Labels:** `ready-for-agent`

**Status:** done

**Blocked by:** —

**Spec:** `docs/specs/2026-12-14-speaker-voiceprint-design.md`

## 驗收重點

- [x] **依賴配置（`pyproject.toml`）**：
  - 於 `mac` extras（並新增獨立 `voiceprint` extra）加入 `onnxruntime` 與 `kaldi-native-fbank`（支援 `3D-Speaker CAM++` 純 CPU ONNX 推論與 80 維 Kaldi FBank 特徵提取，零 PyTorch 依賴）。
- [x] **本機聲紋資料層與徹底銷毀（`pipeline/voiceprint/migrations/001_voiceprints.sql`、`pipeline/voiceprint/repo.py`）**：
  - 建立獨立 SQLite migration 與 `VoiceprintRepo`：預設儲存於 `~/.local/share/meeting-stt/voiceprints.db` 及乾淨音訊目錄 `~/.local/share/meeting-stt/voiceprints/clips/{profile_id}/{sample_id}.wav`。
  - 建立五張資料表與外鍵級聯：`voiceprint_profiles`、`voiceprint_samples`、`voiceprint_embeddings`（含 `embedding_model`、`embedding_dim`、`vector` BLOB）、`voiceprint_prototypes`（含 `embedding_model`、`embedding_dim`、`vector` BLOB、`sample_count`）、`job_speaker_voiceprints`。
  - 支援 Profile CRUD、新增乾淨語音樣本＋向量、依 `(profile_id, embedding_model)` 聚合計算並 L2 正規化原型、刪除單筆樣本（同時刪除磁碟音訊檔與重算原型）、**永久刪除 Profile（級聯清除資料表、清理任務聲紋映射並徹底刪除磁碟 `clips/{profile_id}/` 目錄，不動既有文字產物）**，以及查詢／寫入 `job_speaker_voiceprints`。
- [x] **乾淨語音片段擷取器（`pipeline/voiceprint/clips.py`）**：
  - 針對多說話者轉錄（特定 `speaker_label` 與全場 `SpeakerTurn`）：精準裁除多說話者重疊區間（anti-overlap）、濾除 `< 1.5s` 短碎片段與純靜音、依長度／能量挑選並串接為 `3–20s` 之 16 kHz mono WAV；總乾淨語音 `< 2s` 時回報不足原因。
  - 針對明確上傳自然語音檔：透過 FFmpeg 正規化為 16 kHz mono s16le WAV（清理暫存），進行能量靜音裁切並保留 `2–20s` 乾淨片段；總有效語音 `< 2s` 時拋出清楚繁中錯誤。
- [x] **雙向量聲紋抽取器與 `pyannote 4.2` 相容修復（`pipeline/voiceprint/extractor.py`、`pipeline/diarization_backends.py`）**：
  - `CampplusOnnxExtractor`（模型 ID `echo-hello/speech_campplus_sv_zh_en_16k-common_advanced-onnx`，檔名 `onnx/speech_campplus_sv_zh_en_16k-common_advanced.onnx`）：lazy import `kaldi-native-fbank`（16 kHz 80 維 FBank，`dither=0.0`、`snip_edges=True`、CMVN 減均值）與 `onnxruntime`（明確固定 `providers=["CPUExecutionProvider"]`），輸入 `[1, T, 80]` 輸出 192 維 L2 正規化 `float32` 向量；抽出可注入抽取器協議（`VoiceprintExtractor`）與 `l2_normalize` / `cosine_similarity` 工具。
  - 升級 `pipeline/diarization_backends.py`：提供可同時回傳 `turns` 與各 `Speaker Label` 原生 `speaker_embeddings` 的介面（適配 `pyannote.audio 4.2` `DiarizeOutput`，依實際標籤順序正確對應），並於匯入 `pyannote.audio` 前隔離殘留舊版 `speechbrain` 觸發 `torchaudio.list_audio_backends()` 的相容錯誤（或提供清晰診斷）。
- [x] **雙向量比對決策與日文驗證閘門（`pipeline/voiceprint/matcher.py`）**：
  - 實作 `match_speaker_voiceprint`：
    1. 日文（`ja`）且 `ja_verified=False` → 強制保留未知（`unknown_japanese_unverified`）。
    2. 具 `pyannote` 原生向量且庫內有原生原型時先比對原生向量：同時滿足 `top1 >= pyannote_threshold` 且（候選 ≥ 2 時）`top1 - top2 >= pyannote_margin` 即直接採信（`auto_matched`），忽略 CAM++ 衝突。
    3. 否則以 `CAM++` 向量對共用原型比對（同樣要求 `top1 >= campplus_threshold` 且（候選 ≥ 2 時）`top1 - top2 >= campplus_margin`）。
    4. 未達標依情況回傳 `unknown_low_confidence`、`unknown_ambiguous_margin` 或 `unknown_no_profiles` 並附上 Top-K 候選資訊。
    5. 允許同場錄音多個 `Speaker Label` 各自獨立比對並對應同一真人；絕不自動更新 Profile。
- [x] **測試覆蓋**：
  - 新增 `tests/test_voiceprint_repo.py`、`tests/test_voiceprint_clips.py`、`tests/test_voiceprint_matcher.py` 與 `tests/test_diarization_embeddings.py`：涵蓋 5 張表 migration、單筆與整個人物永久刪除（含磁碟 `clips/{profile_id}/` 徹底消失）、anti-overlap／`< 1.5s`／`< 2s` 合成 WAV 擷取、雙向量優先序（原生達標忽略 CAM++ 衝突／退回 CAM++）、Margin 拒絕、同場兩標籤對應同一人、日文閘門、`pyannote` `DiarizeOutput` 適配與 `CampplusOnnxExtractor` 假 session 單元測試，以及 `@pytest.mark.mac` 實機 CAM++ 192 維推論冒煙測試。

## 實作備註

- `VoiceprintRepo` 與 `clips.py` 採用純 Python stdlib（`sqlite3`、`struct`、`wave`、`array`、`math`），無任何重型套件頂層依賴；所有向量以 little-endian `float32` BLOB 儲存並在入庫及聚合原型時執行 L2 正規化。
- `CampplusOnnxExtractor` 延遲匯入 `huggingface_hub`、`kaldi_native_fbank`、`onnxruntime` 與 `numpy`，固定 `CPUExecutionProvider`，輸入設定 `samp_freq=16000`、`dither=0.0`、`snip_edges=True`、`num_bins=80` 與逐句 CMVN。
- `pipeline/diarization_backends.py` 新增 `_ensure_torchaudio_compat()` 修補 `torchaudio.list_audio_backends` 缺失對殘留 `speechbrain` 的衝擊，並提供 `diarize_with_embeddings` 與 `run_diarization_with_embeddings` 相容 `DiarizeOutput` 與舊式 `Annotation`，保留原 `diarize()` 介面完全相容。
- 本機 `.venv` 未安裝 `onnxruntime` 與 `kaldi-native-fbank`，故 `@pytest.mark.mac` 實機推論冒煙測試已標記並以 `importorskip` 防護，其餘單元與整合測試（104 passed）均已驗證通過。
- 雙軸 Code Review 後補齊 `002_native_embedding.sql`（保存 `job_speaker_voiceprints.native_model` / `native_dim` / `native_vector`）、共用 `extractor.l2_normalize` 與 `validate_safe_identifier` 去重；整合後全量 `.venv/bin/pytest -m "not mac" -q` → **1279 passed, 17 skipped, 6 deselected**。
