# 44: 系統狀態端點與 llama-server stop、warmup

**Labels:** `ready-for-agent`

**Status:** todo

**Blocked by:** 40、41

**Spec:** `docs/specs/2026-12-12-one-click-meeting-design.md` §6

## 驗收重點

- [ ] `GET /api/v1/system/status`：ready（green、yellow、red 加原因）、platform、engines、diarization、llm、glossary、queue、disk、memory；檢查成本低（不載入模型），結果快取 5 秒
- [ ] `POST /api/v1/system/llm/{name}/stop` 與 `.../warmup`
- [ ] 更新 OpenAPI 契約
