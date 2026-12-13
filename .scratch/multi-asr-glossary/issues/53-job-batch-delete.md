# 53: 工作台任務批次刪除與單筆刪除（後端 API＋列表勾選／詳情頁刪除）

**Labels:** `ready-for-agent`

**Status:** done

**Blocked by:** —（獨立功能，不依賴其他未完成工單）

**Spec:** `docs/specs/2026-12-13-job-batch-delete-design.md`

## 驗收重點

- [x] **資料層（`pipeline/glossary/repo.py`）**：`JobRepo` 與 `_SqliteJobRepo` 新增 `delete_job(job_id: str) -> bool`，刪除 `transcription_jobs`（靠既有 `ON DELETE CASCADE` 自動清除 `correction_logs`，不動 `glossary.db`）。
- [x] **後端 API（`pipeline/review_api.py`）**：
  - 新增共用安全刪除邏輯：於 `_queue_lock` 下檢查 `job_status in ("queued", "running")`、佇列追蹤或 `_summary_tasks` 進行中則拒絕；僅移除安全解析後嚴格位於 `jobs_base_dir` 內且非 symlink 的 `<jobs_base_dir>/<job_id>/` 目錄，絕不動外部 CLI 目錄檔案（如 `eval_runs/`），並清除 `_summary_tasks` 殘留失敗紀錄。
  - 新增 `DELETE /api/v1/jobs/{job_id}`（`200` `DeleteJobResponse` / `404` / `409`）。
  - 新增 `POST /api/v1/jobs/batch-delete`（接受 `BatchDeleteJobsRequest`，`job_ids` 去重保序、`1..200` 筆；回傳 `200` `BatchDeleteJobsResponse` 含 `deleted_ids` 與 `skipped: [{job_id, reason}]`，部分成功容錯）。
- [x] **契約與型別同步**：更新 `docs/api/openapi.json`、`tests/test_review_api_v2_contract.py`（端點總數、具名 Schema 與 Bearer 驗證回歸清單），並執行 `cd web && npm run gen:api` 更新 `web/src/api/schema.d.ts`。
- [x] **任務列表批次刪除（`web/src/pages/studio/JobsPage.tsx`）**：
  - 表格最左側新增勾選欄（不觸發整列跳轉），停用進行中與補產總結中列的勾選框；表頭全選僅選本頁可刪項目並支援 `indeterminate` 半選態。
  - 切換分頁、搜尋或狀態／領域篩選時清空勾選；輪詢刷新後自動過濾無效選取。
  - 有勾選時顯示批次操作列（「已選 N 筆」、「取消選取」、「刪除已選取」），經危險 `ConfirmDialog` 呼叫 `POST /api/v1/jobs/batch-delete`，清除對應 `localStorage` 審閱草稿（`review-draft:<job_id>`）、刷新快取、末頁刪空自動退回前一頁，並以 toast 回報已刪與略過筆數／原因。
- [x] **任務詳情頁單筆刪除（`web/src/pages/studio/JobDetailPage.tsx`）**：
  - 頁首新增危險樣式「刪除任務」按鈕（與「清除錄音」區隔；主任務進行中或補產總結進行中時停用），經危險 `ConfirmDialog` 呼叫 `DELETE /api/v1/jobs/{job_id}`，成功後清草稿、刷新快取、顯示 toast 並導回 `/studio/jobs`。
- [x] **測試**：新增後端整合測試 `tests/test_53_job_delete.py`，並於 `web/src/pages/studio/__tests__/jobs-and-dashboard.test.tsx` 補齊列表批次刪除與詳情頁單筆刪除整合測試；全套前後端測試與建置全過。

## 實作備註

- 已透過 commit `f098681`（合併 `4fc0b2c`）與雙軸 Code Review 修正完成：移除誤貼於 `GlossaryRepo` 實作的 `delete_job`（僅保留於 `_SqliteJobRepo`）、將 `_delete_single_job` DB 檢查與刪除納入 `_queue_lock` 並強化 `".." in job_id` 檢查、於 `jobFormatters.ts` 抽出 `isSummaryActive`／`isJobBusy`、補齊 `['system', 'status']` 快取失效、修正末頁含「任務不存在」略過清空時仍退回上一頁，並於詳情頁刪除失敗（如 409）後自動重抓 `['job', id]`。
