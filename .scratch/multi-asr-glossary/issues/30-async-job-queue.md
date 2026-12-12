# 30: 非同步任務佇列與重跑

**Labels:** `ready-for-agent`

**Status:** done

**Blocked by:** —

**Spec:** `docs/specs/2026-12-12-review-frontend-design.md` §A4

## 驗收重點

- [x] `POST /api/v1/jobs`：驗證後回 202 `{job_id, job_status: queued}`；隱私與格式錯誤仍在建立輸出目錄前同步回 400
- [x] 單一背景 worker 依先進先出處理，狀態流程為 queued → running → llm_done | failed；新增 error_message、started_at、finished_at、warnings、result_summary、request_params（不含金鑰）
- [x] 服務啟動時把殘留的 queued、running 任務標為 failed（「服務重啟中斷」）
- [x] `POST /api/v1/jobs/{id}/rerun`：以相同參數建立新任務並排入佇列
- [x] 提供可注入的 executor 測試接縫；更新 OpenAPI 契約；CLI `import-raw` 行為不變

## 實作備註
- raw_asr 格式錯誤在排入佇列前同步回 400（`_raw_asr_invalid_reason`，沿用 `read_raw_asr` 的驗證），不建立任務目錄與任務記錄。
- migration `004_job_async_queue.sql`；測試接縫為 `create_app(job_executor=...)`。
- 待改進：背景 worker 寫入最終狀態時，若 DB 操作失敗會被靜默吞掉，任務會停在 running，直到服務重啟才被標成 failed。之後可改為印到 stderr 並重試。
- `@app.on_event("startup")` 有 FastAPI deprecation 警告，日後可統一改為 lifespan。
