# 03: 網頁補產與重新產生 Summary 的持久化、重試進度與手動停止

**What to build:** 讓在網頁工作台或一鍵頁進行單獨補產或重新產生 `Summary` 的使用者，能即時看見目前的嘗試次數、重試倒數秒數與明確錯誤；可在排隊中或執行中經確認後真正中止該任務（2 秒內放行單一 FIFO 佇列、遲到回應絕不覆寫檔案），於重新產生期間完整保留下方舊版 `Summary`，並在服務重啟後正確將未終止的總結任務收束為「服務重啟中斷」而不自動重送。

**Blocked by:** 01: 雲端 Summary 逾時重試與 CLI Ctrl+C 中斷

**Status:** resolved

- [x] 本機任務資料庫新增 migration 擴充任務主表：`summary_status`、`summary_error`、`summary_updated_at`（可空），不破壞既有歷史資料與 `force` 重新產生流程。
- [x] 補產 `Summary` 全程將狀態持久化至資料庫並配合記憶體執行期資訊回報重試進度；重試期間維持單一 FIFO 背景佇列順序不插隊、不平行發起額外雲端請求；鎖定僅保護記憶體狀態與 handle 轉換，不包住 HTTP 或長 I/O。
- [x] 服務啟動過期清理將所有處於 `queued／running／cancelling` 的 `summary_status` 一律收束為 `failed`（「服務重啟中斷」），保留既有的 `cancelled` 狀態與所有檔案，絕不自動重送雲端請求。
- [x] 新增 `POST /api/v1/jobs/{job_id}/summarize/cancel` 端點：排隊中直接自佇列移除並將 `summary_status` 標為 `cancelled`（不啟動 `Provider`）、202 回應；執行中且未提交則進入 `cancelling`、觸發取消權杖並於 2 秒內放行佇列、202 冪等回應；已進入不可逆寫入點或已完成則回傳 `409`（「會議總結已完成」）；不存在回 `404`。
- [x] 落實完成／停止競態保護（Q18）：在寫入 `.tmp` 與原子更名前透過提交前確認點檢查；一旦進入 `cancelling` 即放棄寫入（不留 `.tmp`、不寫 `.md` 或 `.docx`），終局收束為 `summary_status = cancelled` 且父任務維持原本完成狀態；`cancelling` 期間禁止刪除任務與重複觸發補產（`409`）。
- [x] 任務回應模型擴充 `summary_status`（加入 `cancelling`／`cancelled`）與即時重試中繼資料（目前嘗試、最大嘗試、倒數秒數、最後錯誤，不含金鑰），同步更新 OpenAPI 規格與前端 TypeScript 型別。
- [x] 工作台任務詳情頁與一鍵結果頁的 `Summary` 區塊：顯示「第 N/M 次嘗試」、「X 秒後重試」（1 秒本地倒數）、「正在停止…」與失敗原因；提供停止按鈕（執行中需確認）並於 `cancelling` 期間禁用操作防止重複提交；收到 `409` 已完成時自動刷新並提示；重產期間下方持續保留顯示舊版 `Summary`。
- [x] 以前端 MSW 頁面測試、OpenAPI 型別同步測試、以及後端端對端測試（本機可控 HTTP 伺服器＋重啟模擬）驗證上述所有行為與遲到回應不寫檔。

## Comments

- 已合併至 `integration/cloud-llm-retry-and-cancel`：merge commit `3870486`（來源 commit `a673db7`）。
- Code Review 補強（舊式 monkeypatch `generate_meeting_summary` 分支取消時清理 `target` 與 `.tmp`、共用 `_build_retry_info`）已於 worktree `ticket/retry-review-fixes` 完成，已以 commit `c318984` 合併至整合分支（merge `3136776`）。
