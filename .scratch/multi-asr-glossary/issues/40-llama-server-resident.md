# 40: llama-server 常駐 Provider、閒置自動關閉、狀態

**Labels:** `ready-for-agent`

**Status:** todo

**Blocked by:** 39

**Spec:** `docs/specs/2026-12-12-one-click-meeting-design.md` §2

## 驗收重點

- [ ] `kind = "llama-server"` 設定檔（model_path、correction_thinking、summary_thinking、idle_timeout_min（預設 10）、extra_args），locality 固定為 local
- [ ] 在 `meeting serve` 內，同一 model_path 共用一個程序；最後一次呼叫結束後倒數，期間有新呼叫會重設倒數，逾時才關閉；服務關閉時停止程序；時鐘可注入
- [ ] CLI 單次執行用完即關；`local:<path>` 行為不變
- [ ] 狀態查詢 `stopped|loading|ready|busy|idle`（含倒數、model、port、RSS、載入開始時間）
- [ ] 設定 API 支援此 kind 的讀寫；`settings/llm/test` 對此 kind 會啟動或沿用現有程序
- [ ] 用假的 llama-server 執行檔測試
