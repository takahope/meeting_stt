# 54: `pending` 任務生命週期收斂、`HOME` 測試隔離修復與殘留測試紀錄清理

**Labels:** `ready-for-agent`

**Status:** open

**Blocked by:** —（獨立修復工單，不依賴其他未完成工單）

**Spec:** `docs/specs/2026-12-13-pending-job-lifecycle-and-home-isolation-design.md`

## 驗收重點

- [x] **家目錄動態解析與隔離（`pipeline/config.py`、`pipeline/llm/secrets.py`、`pipeline/review_api.py`）**：
  - `load_config()` 改於呼叫時動態計算 `Path.home() / ".config" / "meeting-stt" / "config.toml"`，並保留 `_CONFIG_SEARCH_PATHS` 供測試 monkeypatch 覆寫之相容性。
  - `secrets.py`（`_get_secrets_path()`）與 `review_api.py`（`_default_jobs_base()`、`_effective_config_write_path()`）一併改於執行時動態讀取 `Path.home()`，消除模組匯入或啟動期快取造成的環境洩漏。
- [x] **CLI 與服務層失敗收斂（`pipeline/cli/__init__.py`、`pipeline/import_service.py`）**：
  - `_run_import_raw` 與 `run_import_raw`（當 `not request.skip_job_creation` 時）於 `segments_used == 0`（結束碼 3）提前返回前，呼叫 `job_repo.update_job_finished(job_id, "failed", error_message=...)` 將任務更新為 `failed`；建單後至完成更新前若發生未預期例外，亦先標記為 `failed` 再向上拋出，不再滯留 `pending`。
- [x] **Web 背景任務失敗收斂與啟動清理界線（`pipeline/review_api.py`、`pipeline/glossary/repo.py`）**：
  - `_run_job_task` 在 `run_import_raw` 回傳 `result.exit_code == 3` 時，明確設為失敗原因並寫入 `failed`（不再誤標為 `llm_done`）。
  - `JobRepo.mark_stale_jobs_failed` 維持僅收斂 `('queued', 'running')`，不動 `pending`（避免誤殺終端機獨立執行中的 CLI 轉錄作業）。
- [x] **前端進行中語意對齊與建置（`web/src/components/jobs/jobFormatters.ts`、`web/src/components/oneclick/formatters.ts`）**：
  - `ACTIVE_JOB_STATUSES` 與 `isJobInProgress` 收斂為僅含 `queued` 與 `running`（移除 `pending`），使工作台 `pending` 任務停止輪詢與進行中轉圈，並解鎖列表勾選／全選批次刪除與詳情頁「刪除任務／清除錄音」按鈕，與後端刪除防護一致；一鍵層亦不對 `pending` 進行進行中輪詢。
  - 執行 `cd web && npm run build` 同步更新打包靜態資源 `web/dist`。
- [ ] **既有本機殘留測試紀錄清理（`~/.local/share/meeting-stt/jobs.db`）**：
  - 安全刪除該 3 筆由測試誤寫入的 `pending` 測試任務（`4bfa974c-1555-4b4d-b19c-9c3c7a6ec8f7`、`cf0017b8-4a5f-439c-bdd3-133dd8c48f60`、`b290f874-840e-4be9-bd21-25e88fb5d5c1`），並確認剩餘 5 筆真實任務與 `glossary.db` 完整無損。
- [x] **前後端測試驗證**：
  - 補齊測試覆蓋動態 `HOME` 切換隔離、CLI／服務層結束碼 3 與建單後異常標為 `failed`、Web 背景任務 `exit_code == 3` 標為 `failed`、啟動清理保留 `pending`、工作台 `pending` 可勾選／詳情頁可刪除且不輪詢，以及一鍵層不將 `pending` 視為進行中。
  - 後端非 Mac 全套測試與前端 Vitest 全套測試／建置全數通過。

## 實作備註

- 動態家目錄隔離：`pipeline/config.py` 將 `_CONFIG_SEARCH_PATHS` 改為預設 `None` 並於 `load_config()` 動態解析 `Path.home() / ".config" / "meeting-stt" / "config.toml"`（維持 monkeypatch 覆寫相容）；`pipeline/llm/secrets.py` 移除模組層 `_DEFAULT_SECRETS_PATH` 改於 `_get_secrets_path()` 動態解析；`pipeline/review_api.py` 以 `_default_jobs_base()` 與動態 `_effective_config_write_path()` 取代匯入／建 app 期快取。
- 失敗收斂：`pipeline/cli/__init__.py`（`_run_import_raw`）與 `pipeline/import_service.py`（`run_import_raw`，限 `not request.skip_job_creation`）於建單後遭遇 `segments_used == 0`（結束碼 3）或未預期例外時統一以 `update_job_finished(job_id, "failed", ...)` 收斂並寫入 `error_message` 與 `finished_at`（DB 更新失敗時靜默降級）；`pipeline/review_api.py`（`_run_job_task`）將 `result.exit_code == 3` 判定為失敗並寫入 `failed`；`pipeline/glossary/repo.py` 的 `mark_stale_jobs_failed` 維持僅收斂 `queued`／`running` 並保留 `pending`。
- 前端與建置：`web/src/components/jobs/jobFormatters.ts`（`ACTIVE_JOB_STATUSES`）與 `web/src/components/oneclick/formatters.ts`（`isJobInProgress`）移除 `pending`，並執行 `npm run build` 更新 `web/dist`。
- 測試結果：針對性後端測試 103 passed（`test_config.py`、`test_llm_secrets.py`、`test_review_api_v2_infra.py`、`test_meeting_cli.py`、`test_review_api_v2_jobs.py`、`test_53_job_delete.py`）；前端 Vitest 9 檔 92 passed，`tsc --noEmit && vite build` 通過。本機 `~/.local/share/meeting-stt/jobs.db` 殘留清理留待協調者於合併後執行。
