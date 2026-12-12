# 46: 工作台新頁：流程設定、系統狀態、LLM 設定頁支援 llama-server

**Labels:** `ready-for-agent`

**Status:** todo

**Blocked by:** 32

**Spec:** `docs/specs/2026-12-12-one-click-meeting-design.md` §7.5

## 驗收重點

- [ ] 流程設定頁編輯 `[pipeline]`，LLM 下拉選單附本機／雲端徽章，local-only 時停用雲端選項
- [ ] 系統狀態頁：顯示 ticket 44 的完整內容；llama-server 卡片提供立即關閉與預先載入
- [ ] LLM 設定頁支援 llama-server kind：model_path、思考模式開關、閒置逾時（分鐘）、extra_args、即時狀態

## 給實作者
- 交接文件：`.scratch/multi-asr-glossary/HANDOFF-frontend.md`（共用約定、API 契約、審查重點；**開工前必讀**）
- 設計稿：`web/design/screens/pipeline-settings/`、`system-status/`、`llm-settings/`（llama-server 抽屜）
- API：`GET/PUT /api/v1/settings/pipeline`（`effective_*` 欄位是展開後的值，用來顯示；PUT 只送使用者改過的欄位）、`GET /api/v1/system/status`、`POST /api/v1/system/llm/{name}/stop`、`POST /api/v1/system/llm/{name}/warmup`（202，非阻塞，之後輪詢 status）、`GET/PUT /api/v1/settings/llm`（llama-server 欄位：`model_path`、`correction_thinking`、`summary_thinking`、`idle_timeout_min`、`extra_args`）
- 路由：`/studio/settings/pipeline`、`/studio/system`；LLM 設定頁的 llama-server 部分與 37 共用元件
