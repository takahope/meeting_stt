# 40: llama-server 常駐 Provider、閒置自動關閉、狀態

**Labels:** `ready-for-agent`

**Status:** done

**Blocked by:** 39

**Spec:** `docs/specs/2026-12-12-one-click-meeting-design.md` §2

## 驗收重點

- [x] `kind = "llama-server"` 設定檔（model_path、correction_thinking、summary_thinking、idle_timeout_min（預設 10）、extra_args），locality 固定為 local
- [x] 在 `meeting serve` 內，同一 model_path 共用一個程序；最後一次呼叫結束後倒數，期間有新呼叫會重設倒數，逾時才關閉；服務關閉時停止程序；時鐘可注入
- [x] CLI 單次執行用完即關；`local:<path>` 行為不變
- [x] 狀態查詢 `stopped|loading|ready|busy|idle`（含倒數、model、port、RSS、載入開始時間）
- [x] 設定 API 支援此 kind 的讀寫；`settings/llm/test` 對此 kind 會啟動或沿用現有程序
- [x] 用假的 llama-server 執行檔測試（FakeProc + 假 HTTP 健康伺服器）

## 審查修正（合併前）
- `call()` 把「確認就緒」和「登記為進行中」放在同一把鎖內完成；原本兩者之間有空窗，碰上閒置逾時會打到已關閉的 port。
- 啟動改用 generation 計數，程序建立後立即登記；載入中呼叫 `stop()` 或 `shutdown_all()` 也能終止程序，不會留下孤兒，之後也不會被誤標為 ready。
- 在工作台修改 `idle_timeout_min` 或 `extra_args` 後立即套用到既有實例（逾時用於下一次倒數，extra_args 用於下一次啟動），不需重啟服務。
