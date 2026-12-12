# 37: LLM 設定頁

**Labels:** `ready-for-agent`

**Status:** todo

**Blocked by:** 32（API 來自 28）

**Spec:** `docs/specs/2026-12-12-review-frontend-design.md` §B3 #9

## 驗收重點

- [ ] 隱私模式切換；設定檔清單附本機／雲端標籤
- [ ] 從範本新增；編輯 base_url、model（測試連線後可從下拉選）、金鑰（遮罩顯示，可更新或刪除）
- [ ] 指定預設的 llm、correction_llm、summary_llm；local-only 時雲端連線呈灰色、不能選（需有測試）

## 給實作者
- 交接文件：`.scratch/multi-asr-glossary/HANDOFF-frontend.md`（共用約定、API 契約、審查重點；**開工前必讀**）
- 設計稿：`web/design/screens/llm-settings/LlmSettings.html`
- API：`GET/PUT /api/v1/settings/llm`、`POST /api/v1/settings/llm/test`
- 路由：`/studio/settings/llm`
- **重要語意**：`ProviderOut.locality` 是使用者明確設定的覆寫值（可為 null），`effective_locality` 是實際生效值。顯示徽章用 `effective_locality`；PUT 時**只送 `locality`**，使用者沒有明確選擇時送 null。絕不可把 `effective_locality` 回寫成 `locality`，否則改成遠端網址後仍被當成本機，local-only 會失效（需有測試）。
- 金鑰：`api_key` 省略表示不變、`""` 表示刪除、有值表示更新；畫面只顯示 `api_key_masked`
- PUT 回 409 時，表示設定檔無法解析，要顯示 `detail` 並提示手動修正，不可重試覆寫
- 本 ticket 與 46 合併實作 llama-server kind 欄位（見 46）
