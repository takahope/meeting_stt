# 02: 雲端融合校正逾時重試、權限熔斷與 import-raw CLI 中斷

**What to build:** 讓使用雲端 OpenAI 相容 `Provider` 進行融合校正的使用者（包含 `meeting import-raw` CLI），在單批次遇到雲端停滯時不再卡死整場會議——每批以 60 秒逾時並最多嘗試 2 次（間隔 5 秒），遇認證或模型名稱錯誤立刻熔斷剩餘批次而不無謂等待，並在進入 `Summary` 前妥善保存校正成果；在校正或匯入任何階段按 `Ctrl+C` 都能立即中止、不寫入不完整紀錄、保留既成輸出並以結束碼 `130` 離開。

**Blocked by:** 01: 雲端 Summary 逾時重試與 CLI Ctrl+C 中斷

**Status:** resolved

- [x] 雲端 OpenAI 相容融合校正套用固定策略：每批單次請求逾時 60 秒、最多嘗試 2 次（首次＋1 次重試）、間隔 5 秒；本機 `Provider` 不套用雲端逾時與網路重試。
- [x] 消除雙層重試疊加：單批次網路或伺服器暫時性錯誤由重試層處理至多 2 次；只有模型成功回傳但 JSON 結構或 `segment_id` 集合驗證失敗時，才維持既有立即重試 1 次；兩次皆失敗則該批退回最佳單一 `Engine` 文字＋已驗證 `Alias` 規則式替換。
- [x] 不可重試錯誤處理：收到 HTTP `401／403／404`（金鑰／權限／模型名稱錯誤）時立刻熔斷剩餘所有批次，將剩餘 `Segment` 全部降級為最佳單一 `Engine` 原文＋已驗證 `Alias` 規則替換並記一則明確警告；收到 HTTP `400` 時僅降級當前批次，後續批次仍照常嘗試。
- [x] 融合校正支援取消權杖與嘗試進度回呼：無論在 HTTP 傳輸、退避等待或批次之間觸發取消，皆立即中止並不再送出下一批請求，且不把不完整校正結果寫入本機任務資料庫。
- [x] 匯入與整合協調流程在進入 `Summary` 階段之前，即先將 `Transcript` 路徑與 `llm_corrected_text`（含是否套用融合之標記）寫入本機任務資料庫。
- [x] `meeting import-raw` 攔截 `SIGINT`／`KeyboardInterrupt` 觸發取消權杖，清理 `.tmp`、保留已產生的 `.srt`／`Transcript`／報告與舊版 `Summary`，若有建立本機任務紀錄則標記為 `cancelled`，並以結束碼 `130` 離開（`--json` 模式不污染 `stdout`）。
- [x] 以本機可控 HTTP 伺服器＋真實 SQLite＋真實 CLI `SIGINT` 驗證單批重試不疊加、`401／403／404` 熔斷、`400` 單批降級、JSON 格式重試保留、取消後不寫入不完整紀錄與結束碼 `130`。

## Comments

- 已合併至 `integration/cloud-llm-retry-and-cancel`：merge commit `9681301`（來源 commit `c755ab6`）。
