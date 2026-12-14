# 62: 聲紋轉錄管線自動比對整合、`[voiceprint]` 設定與完整 HTTP API（含任務確認回寫與契約同步）

**Labels:** `ready-for-agent`

**Status:** done

**Blocked by:** 61

**Spec:** `docs/specs/2026-12-14-speaker-voiceprint-design.md`

## 驗收重點

- [x] **聲紋設定模型與 TOML 讀寫（`pipeline/config.py`）**：
  - 新增 `VoiceprintSettings` dataclass 並掛載於 `Config.voiceprint`（TOML `[voiceprint]` 區段）：`enabled: bool = True`、`campplus_threshold: float = 0.65`、`campplus_margin: float = 0.08`、`pyannote_threshold: float = 0.65`、`pyannote_margin: float = 0.08`、`ja_verified: bool = False`。
  - 抽出 `validate_voiceprint_settings()`：拒絕布林值冒充浮點數、驗證 threshold 位於 `(0.0, 1.0]` 與 margin 位於 `[0.0, 1.0]`，拋出繁中驗證訊息。
- [x] **轉錄協調層無縫自動比對與預填顯示名稱（`pipeline/transcription.py`、`pipeline/review_api.py`）**：
  - 轉錄過程中在正規化 16 kHz WAV 階段（當 `diarization != "none"` 且有說話區間時）：
    - 若保留任務目錄與開啟聲紋抽取，為每個 `Speaker Label` 產生乾淨預覽片段保存於任務目錄下受管理子目錄（供試聽與後續確認入庫使用）。
    - 若啟用聲紋自動辨識且名冊存在可用原型，依 `language`、`ja_verified`、各模型門檻／Margin（搭配 `pyannote` 原生向量若可用 + `CAM++` 向量）完成自動比對，將結果寫入 `voiceprints.db` 的 `job_speaker_voiceprints`。
    - 將高信心 `auto_matched` 結果（不覆寫建單時手動指定之 `speakers`）自動填入該任務之說話者顯示名稱映射，供後續 `import_raw` 匯出逐字稿／SRT／DOCX／總結與任務紀錄使用；**絕不自動寫回聲紋樣本庫**；聲紋抽取異常時記錄警告但不中斷轉錄。
- [x] **聲紋與確認 HTTP API（`pipeline/review_api.py`）**：
  - 支援注入 `voiceprints_db_url`、`voiceprints_clips_dir` 與 `voiceprint_extractor`（與既有 `tmp_path` 測試隔離一致，絕不污染 `~/.local/share/meeting-stt/`）。
  - **名冊與樣本端點**：
    - `GET /api/v1/voiceprints/profiles`、`GET /api/v1/voiceprints/profiles/{profile_id}`、`POST /api/v1/voiceprints/profiles`（201）、`PATCH /api/v1/voiceprints/profiles/{profile_id}`、`DELETE /api/v1/voiceprints/profiles/{profile_id}`（永久刪除名冊、樣本、向量、原型、任務映射與磁碟 `clips/{profile_id}/`）。
    - `POST /api/v1/voiceprints/profiles/{profile_id}/samples`（上傳音訊建檔＋語言標記，不足 2 秒回 400）、`POST /api/v1/voiceprints/profiles/{profile_id}/samples/from-job`（由已完成任務之 `speaker_label` 匯入乾淨樣本）、`GET /api/v1/voiceprints/samples/{sample_id}/audio`（串流 WAV，嚴格校驗路徑位於受管理 `clips/` 目錄內防穿越）、`DELETE /api/v1/voiceprints/samples/{sample_id}`（刪檔＋重算原型）。
  - **設定、測試與重算端點**：
    - `GET / PUT /api/v1/voiceprints/settings`（與 `/api/v1/settings/pipeline` 新增之 `voiceprint_enabled` / `effective_voiceprint_enabled` 雙向同步，原子寫入 `[voiceprint]`）。
    - `POST /api/v1/voiceprints/test-match`（上傳單檔＋語言，執行即時比對並回傳各模型分數與候選，不寫入資料庫）。
    - `POST /api/v1/voiceprints/recompute`（重算全部保留乾淨音訊的向量與原型，回報更新統計與錯誤清單）。
  - **任務端說話者確認與試聽端點**：
    - `GET /api/v1/jobs/{job_id}/speakers/voiceprints`（回傳該任務每位說話者目前顯示名稱、自動／確認狀態、分數、模型、未知原因、候選清單、是否有可試聽乾淨片段）。
    - `GET /api/v1/jobs/{job_id}/speakers/{speaker_label}/audio`（串流任務目錄下乾淨預覽 WAV，嚴格防路徑穿越）。
    - `POST /api/v1/jobs/{job_id}/speakers/confirm`（驗證任務狀態非進行中；更新說話者顯示名稱並原子重匯出逐字稿／SRT／DOCX；針對明確指定綁定既有或就地新建人物且勾選「加入／更新聲紋」的項目將任務乾淨片段複製進受管理 `clips/` 寫入樣本、計算向量並重算原型，更新 `job_speaker_voiceprints` 狀態為 `human_confirmed`）。
- [x] **OpenAPI 與前端型別契約同步（`docs/api/openapi.json`、`web/src/api/schema.d.ts`）**：
  - 全部新端點納入 `tests/test_review_api_v2_contract.py`（Bearer 認證與具名 Schema 檢核），重新輸出 `docs/api/openapi.json` 並執行 `npm --prefix web run gen:api` 同步 `web/src/api/schema.d.ts`。
- [x] **後端測試覆蓋**：
  - 新增 `tests/test_voiceprint_config.py`、`tests/test_review_api_v2_voiceprints.py`，並更新 `tests/test_review_api_v2_recording.py`、`tests/test_review_api_v2_settings.py`、`tests/test_review_api_v2_contract.py`：完整覆蓋全部新端點、路徑穿越防護、自動預填高信心名稱 vs 手動 `speakers` 優先、不自動寫回聲紋、日文閘門、`confirm` 同步重匯出與入庫、刪除 Profile 徹底銷毀音訊，以及契約／型別同步全過。

## 實作備註

- `pipeline/config.py` 新增 `VoiceprintSettings`、`validate_voiceprint_settings()`、`Config.voiceprint`；`pipeline/speakers.py` 新增 `format_display_names()` 供格式化與重寫共用。
- `pipeline/transcription.py` 之 `run_transcription` 與 `transcribe_recording` 改以 `run_diarization_with_embeddings` 執行說話者辨識，並於 16 kHz WAV 開啟期間觸發選填 `on_diarized(wav_path, turns, native_embeddings)`（隔離例外不中斷轉錄）。
- `pipeline/voiceprint/repo.py` 補齊 `list_all_samples()`（供一鍵重算）與 `delete_job_speaker_voiceprints()`（供任務刪除清理）。
- `pipeline/review_api.py` 支援注入 `voiceprints_db_url`、`voiceprints_clips_dir`、`voiceprint_extractor`；整合錄音與 `from_audio` 重跑自動預填與預覽音訊抽取、雙向同步 `[voiceprint].enabled` 與 `/api/v1/settings/pipeline`、實作 16 個聲紋／確認端點（共用 `_apply_job_speakers_update` 與 `_safe_wav_stream_response`），並於 `DELETE /api/v1/jobs/{job_id}` 清理任務映射而不觸及已入庫樣本。
- 同步更新 `docs/api/openapi.json`、`web/src/api/schema.d.ts` 與 `web/src/test/factories.ts`，並通過後端 243 項非 loopback 測試與前端 `schema-sync.test.ts`、`tsc --noEmit`。
- 雙軸 Code Review 後補齊 `pyannote_community_1` 原生向量入庫與次場原生優先端到端驗證、`project_and_export_cues` 修復多標籤合併同名後單獨改名誤替換、公開 `read_raw_config_toml` 與 `validate_safe_identifier` 去重；整合後全量 `.venv/bin/pytest -m "not mac" -q` → **1279 passed, 17 skipped, 6 deselected**。
