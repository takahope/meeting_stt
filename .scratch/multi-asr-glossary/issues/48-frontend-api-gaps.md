# 48: 前端所需的後端補強（kind 篩選、排隊位置、E2E 測試模式）

**Labels:** `ready-for-agent`

**Status:** done

**Blocked by:** —（後端；可與 32 並行；45 與 38 需要它）

**Spec:** `docs/specs/2026-12-12-one-click-meeting-design.md` §7.2、§7.3、Testing Decisions

## 驗收重點

- [x] `GET /api/v1/jobs` 新增查詢參數 `kind`（`recording` | `raw_asr`）。一鍵首頁的「最近的會議」只列錄音任務。
- [x] `JobOut` 新增 `queue_position: int | null`：queued 時為前面還有幾個任務（0 表示下一個），其他狀態為 null。資料來自 ticket 44 的佇列追蹤，不另外維護一份。
- [x] **E2E 測試模式**：`meeting serve` 讀取環境變數 `MEETING_E2E_FAKE_TRANSCRIBE=<raw_asr.json 路徑>`。設定時，錄音任務改用「直接複製該 raw_asr.json」的假轉錄，並跳過 mac 環境檢查。必須是明確的 opt-in：未設定時行為完全不變；啟用時在 stderr 與 `GET /api/v1/system/status` 的 reasons 中明確標示「E2E 測試模式」。此模式不得影響 LLM 與詞庫路徑。
- [x] 測試：kind 篩選、queue_position（兩個任務排隊）、測試模式啟用與未啟用時的差異（未啟用時不可讀取該環境變數以外的任何東西）。
- [x] 更新 OpenAPI 契約與 README。

## 實作備註

- `pipeline/glossary/repo.py` 的 `JobRepo.list_jobs` 與 `SQLiteJobRepo.list_jobs` 新增選填 `kind` 參數；`GET /api/v1/jobs` 新增 `kind: Literal["recording", "raw_asr"] | None`。
- `pipeline/review_api.py` 將原本 `_queue_pending` 計數器升級為共享 `_queue_lock` 的 `_queued_job_ids: list[str]`，由 `_enqueue_job` 與 `_make_tracked_task` 維護 FIFO 順序；`system/status` 讀取 `len(_queued_job_ids)`，`_with_live_job_fields` 計算 `JobOut.queue_position`（`queued` 時回傳 0-based index，其餘狀態為 `None`）。
- 讀取 `MEETING_E2E_FAKE_TRANSCRIBE`（明確 opt-in）：僅在環境變數非空時啟用假轉錄與略過 mac／引擎／diarization 就緒紅燈檢查，並於 `stderr` 與 `system/status` `reasons` 明確標示「E2E 測試模式」；LLM 與詞庫檢查路徑維持不變。
