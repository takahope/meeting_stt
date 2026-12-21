# 01: 雲端 Summary 逾時重試與 CLI Ctrl+C 中斷

**What to build:** 讓使用雲端 OpenAI 相容 `Provider` 執行 `Summary` 產生的使用者（含 `meeting summarize` 與相容 CLI 入口），在雲端回應停滯或遇暫時性錯誤時能以固定預設策略自動原樣重試並於 `stderr` 回報進度與最終原因；在等待或重試期間按下 `Ctrl+C` 時能立即中止網路連線或退避等待、清理暫存檔、保留既有 `Transcript` 與舊版 `Summary` 並以結束碼 `130` 離開。同時確保本機 `Provider`（例如 `localhost` 或本機模型服務）不受雲端逾時限制。

**Blocked by:** None (can start immediately)

**Status:** resolved

- [x] 建立共用取消原語（取消權杖與可中止睡眠等待），具執行緒安全性與冪等性；觸發取消時於鎖外執行已註冊的取消回呼，已取消時再註冊回呼會立即觸發且檢查點會拋出取消例外。
- [x] 僅對 `locality` 為 `cloud` 的 OpenAI 相容 `Provider` 套用固定 `Summary` 重試策略：單次請求逾時 180 秒、最多嘗試 3 次（首次＋2 次重試）、退避等待依序為 5 秒與 15 秒、提示詞原樣重送；設定頁連線測試維持既有的單次 15 秒探測。
- [x] 本機 `Provider`（`locality` 為 `local`，含本機 OpenAI 相容端點）維持不套用雲端 60／180 秒逾時與自動重試，避免慢速冷啟動或首字生成被誤判失敗。
- [x] 實作可中止 HTTP 傳輸：無論請求卡在建立連線、等待回應標頭或讀取回應主體，觸發取消都能在目標 2 秒內關閉底層 socket 並中止阻塞等待；退避等待期間取消不再發起下一次請求。
- [x] 實作暫時性／非暫時性錯誤分類：僅重試 socket 讀取逾時、連線中斷、HTTP `408／429／500／502／503／504`；遇 HTTP `400／401／403／404`、金鑰或模型名稱錯誤、提示詞超限或回應格式異常時不重試直接失敗；HTTP `429` 支援解析 `Retry-After`（整數秒與 HTTP-date），1 至 60 秒內優先照值等待，超過 60 秒則直接提前失敗並回報限流原因。
- [x] `Summary` 協調層支援取消權杖、嘗試進度回呼與落盤提交前確認點；任何失敗或取消皆清理殘留 `.tmp` 暫存檔，絕不覆寫既有 `Summary` 或產生空檔／半殘檔；全部失敗時明確回報已嘗試次數與最後一個錯誤。
- [x] `meeting summarize` 與相容 CLI 入口在非 `--json` 模式下將嘗試次數與重試倒數輸出至 `stderr`；攔截 `SIGINT`／`KeyboardInterrupt` 觸發取消權杖，保留既成 `.srt`、`Transcript` 與舊版 `Summary`，不留 `.tmp` 並以結束碼 `130` 離開。
- [x] API 金鑰與認證標頭絕不出現在日誌、錯誤訊息、暫存檔或任何可觀察輸出。
- [x] 以本機可控 HTTP 伺服器＋測試加速時序 Seam＋真實 CLI 子程序送出 `SIGINT` 驗證第 2 次成功、3 次全失敗、不可重試錯誤不重試、`Retry-After` 1–60 秒與超過 60 秒行為、連線建立／讀取／退避期間中斷及結束碼 `130`。

## Comments

- 已合併至 `integration/cloud-llm-retry-and-cancel`：merge commit `bdc5920`（來源 commit `4b9e4bf`）。
- Code Review 補強（TCP connect／TLS handshake 可中止、`sigint_cancel_scope` 自動觸發取消）已於 worktree `ticket/retry-review-fixes` 完成並通過單元測試，已以 commit `c318984` 合併至整合分支（merge `3136776`）。
