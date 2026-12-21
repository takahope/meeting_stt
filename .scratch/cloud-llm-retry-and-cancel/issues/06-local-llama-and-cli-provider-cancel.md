# 06: 本機常駐 llama-server 與 CLI Provider 的手動停止支援

**What to build:** 讓使用本機 `llama-server`（單次或常駐管理模式）或 `agy`、`claude`、`codex` 等 CLI `Provider` 的任務，在網頁端按下停止或於 CLI 按下 `Ctrl+C` 時同樣能於 2 秒內真正中止當前等待或子程序並放行共用佇列；同時確保停止單一任務時絕不關閉其他工作共用的常駐 `llama-server` 程序，且維持不對上述 `Provider` 套用雲端逾時與自動重試。

**Blocked by:** 04: 網頁主管線（建單／重跑）停止、總結容錯收束與處理頁 UI

**Status:** resolved

- [x] 常駐 `llama-server` 管理員的就緒等待（`ensure_ready` 冷啟動輪詢）支援取消權杖：取消時立即停止等待並拋出取消例外，但**絕不停止或干擾共用常駐 `llama-server` 程序本身**。
- [x] 透過常駐或單次 `llama-server` 發起的單次 HTTP 請求支援以取消權杖關閉該次 HTTP socket，同時維持 `locality = local` 不套用雲端 60／180 秒逾時與自動重試。
- [x] `agy`、`claude`、`codex` 三個 CLI `Provider` 改以可控子程序執行並掛載取消回呼，取消時以溫和終止後強制結束（≤ 1.5 秒）停止子程序；保留既有的 CLI 呼叫規範（例如 `agy` 關閉 stdin、指定 `--print-timeout`、空輸出視為失敗）且不新增自動重試。
- [x] 以常駐模型管理員既有假程序工廠／本機假健康伺服器 Seam 與可控假 CLI 子程序測試，驗證取消冷啟動等待與單次請求時共用程序仍保持運作、且 `agy／claude／codex` 子程序於 2 秒內終止並放行佇列。

## Comments

- 已合併至 `integration/cloud-llm-retry-and-cancel`：merge commit `4fe4368`（來源 commit `56bba3d`）。
