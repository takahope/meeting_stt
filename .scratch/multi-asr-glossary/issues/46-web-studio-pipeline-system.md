# 46: 工作台新頁：流程設定、系統狀態、LLM 設定頁支援 llama-server

**Labels:** `ready-for-agent`

**Status:** todo

**Blocked by:** 32

**Spec:** `docs/specs/2026-12-12-one-click-meeting-design.md` §7.5

## 驗收重點

- [ ] 流程設定頁編輯 `[pipeline]`，LLM 下拉選單附本機／雲端徽章，local-only 時停用雲端選項
- [ ] 系統狀態頁：顯示 ticket 44 的完整內容；llama-server 卡片提供立即關閉與預先載入
- [ ] LLM 設定頁支援 llama-server kind：model_path、思考模式開關、閒置逾時（分鐘）、extra_args、即時狀態
