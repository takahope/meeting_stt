# 50: 說話者辨識開關後端、無說話者匯出、CLI 相容與 OpenAPI 契約

**Labels:** `ready-for-agent`

**Status:** done

**Blocked by:** —（後端與契約先行；51 與 52 依賴它）

**Spec:** `docs/specs/2026-12-13-speaker-diarization-switch-design.md` §1–§3、§6、Testing Decisions #1–#3

## 驗收重點

- [x] **無說話者匯出與 CLI／學習相容**：
  - `pipeline/exporters.py`：`export_srt` 與 `export_transcript_md` 新增 `include_speakers: bool = True`；`False` 時字幕不加 `[說話者] ` 前綴，逐字稿段落標題僅輸出 `**[HH:MM:SS,mmm - HH:MM:SS,mmm]**`。
  - `pipeline/import_service.py`（含初次匯出與 `re_export_from_texts`）與 `pipeline/cli/__init__.py`（`import-raw`）：以 `raw_asr.diarization_backend != "none"` 傳入 `include_speakers`，確保 `PUT /final` 定稿重匯出與 CLI `--diarization none` 一致維持無說話者標籤格式。
  - `pipeline/transcription.py`：當 `backend_name == "none"` 時略過 `_report("diarizing")`。
  - `pipeline/glossary/learn.py`：`_PARAGRAPH_HEADER_RE` 同時接受帶說話者與不帶說話者的時間標題行，`meeting learn` 可正常解析並學習。
- [x] **API 擴充與驗證（`pipeline/review_api.py`）**：
  - `PUT /api/v1/settings/pipeline`：驗證 `diarization`（非空時須在 `pipeline.diarization_backends.list_backends()` 內，否則回 `400`）。
  - `GET /api/v1/system/status`：`diarization == "none"` 時回傳 `{"name": "none", "importable": True, "model_cached": True}` 且不觸發紅燈；補齊 `"pyannote-community-1"`（檢查 `pyannote.audio` 與 `"pyannote/speaker-diarization-community-1"` 快取）。
  - `POST /api/v1/recordings`：新增選填 `Form` 參數 `diarization`、`engines`（逗號分隔）、`timing_engine`、`engine_concurrency` 並同步驗證（未知後端／未知引擎／空引擎／`timing_engine` 不在有效 `engines` 內／`engine_concurrency <= 0` 皆回 `400`）；`effective_diarization == "none"` 時忽略 `speakers`。
  - `POST /api/v1/jobs`：將 `raw_asr.diarization_backend` 寫入 `request_params["diarization"]`。
  - `JobOut` 新增 `diarization_enabled: bool = True`（當 `request_params.diarization == "none"` 時為 `False`）；`JobSegmentsResponse` 新增 `diarization_backend: str = "nemotron3"`（取自 `raw_asr.diarization_backend`）。
  - `PUT /api/v1/jobs/{job_id}/speakers`：當任務停用說話者辨識時回傳 `409 Conflict`。
- [x] **契約與測試輔助同步**：重新匯出 `docs/api/openapi.json`，在 `web/` 執行 `npm run gen:api` 更新 `web/src/api/schema.d.ts`，並於 `web/src/test/factories.ts` 補上 `diarization_enabled: true`（及 segments factory 預設 `diarization_backend: 'nemotron3'`）確保既有前端測試全過。
- [x] **測試**：補齊後端 API、系統狀態、轉錄進度、無說話者匯出、定稿重匯出與 `meeting learn` 整合測試及契約測試，全部通過。

## 實作備註

- 已透過 commit `f043c86`（合併 `f75d8f1`）與 Code Review 修正 `5722007` 完成；共用 `_validate_diarization_backend` 驗證空白與未知後端並修剪存檔，`JobSegmentsResponse.diarization_backend` 採 `str | None = None` 以維持前端既有機型別向下相容，`tests/test_50_diarization_switch.py`（11 項測試）與契約測試全數通過。
