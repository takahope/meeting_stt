# 30: 非同步任務佇列與重跑

**Labels:** `ready-for-agent`

**Status:** todo

**Blocked by:** —

**Spec:** `docs/specs/2026-12-12-review-frontend-design.md` §A4

## 驗收重點

- [ ] `POST /api/v1/jobs`：驗證後回 202 `{job_id, job_status: queued}`；隱私與格式錯誤仍在建立輸出目錄前同步回 400
- [ ] 單一背景 worker 依先進先出處理，狀態流程為 queued → running → llm_done | failed；新增 error_message、started_at、finished_at、warnings、result_summary、request_params（不含金鑰）
- [ ] 服務啟動時把殘留的 queued、running 任務標為 failed（「服務重啟中斷」）
- [ ] `POST /api/v1/jobs/{id}/rerun`：以相同參數建立新任務並排入佇列
- [ ] 提供可注入的 executor 測試接縫；更新 OpenAPI 契約；CLI `import-raw` 行為不變
