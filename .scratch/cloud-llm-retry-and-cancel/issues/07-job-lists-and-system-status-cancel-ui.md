# 07: 工作台任務列表、一鍵首頁清單與系統狀態的停止操作與篩選

**What to build:** 讓使用者在工作台任務列表、工作台儀表板與一鍵首頁近期任務清單也能直接掌握 `cancelling`／`cancelled` 狀態、依已停止狀態篩選歷史任務，並對排隊中或執行中（含單獨補產 `Summary` 中）的任務直接發起停止操作而不用先點進詳情頁，同時確保系統狀態 API 正確反映排隊與停止中任務計數。

**Blocked by:** 04: 網頁主管線（建單／重跑）停止、總結容錯收束與處理頁 UI

**Status:** resolved

- [x] 全域狀態徽章與任務狀態工具納入 `cancelling`（「停止中…」）與 `cancelled`（「已停止」），與 `failed` 明確區分；工作台任務列表的狀態篩選選單新增 `cancelled` 與 `cancelling` 選項。
- [x] 工作台任務列表頁與一鍵首頁近期任務清單列：對處於 `queued`、`running`、`cancelling` 或單獨補產 `Summary` 活躍中（含 `summary_status = cancelling`）的任務顯示停止按鈕；執行中點擊需經過確認視窗，`cancelling` 期間按鈕禁用且不可勾選刪除；在列表中至少有一筆活躍或停止中任務時維持背景輪詢直到收束。
- [x] 若列表中同時存在「補產 `Summary` 中」的已完成任務與「主管線執行中」的任務，點擊停止時能正確呼叫對應的補產取消端點或主任務取消端點；收到 `409` 已完成時自動刷新列表並顯示提示。
- [x] 工作台儀表板近期任務連結與操作文案正確支援 `cancelling` 與 `cancelled`；後端系統狀態端點在統計排隊與執行中任務時正確納入 `cancelling` 任務與總結任務。
- [x] 以前端 MSW 列表／一鍵首頁測試與後端系統狀態 API 測試驗證狀態篩選、列表停止確認、`cancelling` 防重複提交、補產總結中任務從列表停止以及 `409` 刷新行為。

## Comments

- 已合併至 `integration/cloud-llm-retry-and-cancel`：merge commit `ffac0f3`（來源 commit `4b692ea`）。
- Code Review 補強（`list_cancelling_job_ids()` 精確 SQL 查詢取代 `limit=200`）已於 worktree `ticket/retry-review-fixes` 完成並通過單元測試，已以 commit `c318984` 合併至整合分支（merge `3136776`）。
