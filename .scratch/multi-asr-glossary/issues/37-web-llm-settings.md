# 37: LLM 設定頁

**Labels:** `ready-for-agent`

**Status:** done

**Blocked by:** 32（API 來自 28）

**Spec:** `docs/specs/2026-12-12-review-frontend-design.md` §B3 #9

## 驗收重點

- [x] 隱私模式切換；設定檔清單附本機／雲端標籤
- [x] 從範本新增；編輯 base_url、model（測試連線後可從下拉選）、金鑰（遮罩顯示，可更新或刪除）
- [x] 指定預設的 llm、correction_llm、summary_llm；local-only 時雲端連線呈灰色、不能選（需有測試）

## 給實作者
- 交接文件：`.scratch/multi-asr-glossary/HANDOFF-frontend.md`（共用約定、API 契約、審查重點；**開工前必讀**）
- 設計稿：`web/design/screens/llm-settings/LlmSettings.html`
- API：`GET/PUT /api/v1/settings/llm`、`POST /api/v1/settings/llm/test`
- 路由：`/studio/settings/llm`
- **重要語意**：`ProviderOut.locality` 是使用者明確設定的覆寫值（可為 null），`effective_locality` 是實際生效值。顯示徽章用 `effective_locality`；PUT 時**只送 `locality`**，使用者沒有明確選擇時送 null。絕不可把 `effective_locality` 回寫成 `locality`，否則改成遠端網址後仍被當成本機，local-only 會失效（需有測試）。
- 金鑰：`api_key` 省略表示不變、`""` 表示刪除、有值表示更新；畫面只顯示 `api_key_masked`
- PUT 回 409 時，表示設定檔無法解析，要顯示 `detail` 並提示手動修正，不可重試覆寫
- 本 ticket 與 46 合併實作 llama-server kind 欄位（見 46）

## 實作備註

- 實作檔案：`web/src/pages/studio/LlmSettingsPage.tsx` 與共用元件 `web/src/components/settings/{llmHelpers.ts,LocalityBadge.tsx,LlmSpecSelect.tsx,ConfigConflictAlert.tsx,LlamaServerStatusBox.tsx,ProviderEditorDrawer.tsx}`。
- 契約與語意驗證：
  - `locality` 與 `effective_locality` 嚴格分離：表格與預設指派徽章顯示 `effective_locality`，編輯面板的「連線位置覆寫」以 `provider.locality ?? ""` 初始化，`PUT /api/v1/settings/llm` 僅送 `locality`（未覆寫送 `null`）。
  - `api_key` 三態：未修改時省略欄位、`清除金鑰` 送 `""`、輸入新值送新字串；畫面僅顯示 `api_key_masked`。
  - `POST /api/v1/settings/llm/test`：未更動網址與金鑰的已存設定檔送 `{ name }`（含 `llama-server`），草稿或已修改網址／金鑰的 `openai-compat` 送 `{ base_url, model, api_key }`（依 OpenAPI `TestConnectionRequest` schema 不附多餘欄位），成功後顯示 `latency_ms` 與 `locality` 並將 `models` 填入下拉選單。
  - `PUT` 回 409 時以 `silentStatuses: [409]` 抑制全域 toast，於頁首顯示 `ConfigConflictAlert`（含 `detail` 與手動修正／重新載入提示），絕不自動重試。
  - 測試：`web/src/pages/studio/__tests__/settings-and-system.test.tsx`（含 `npx tsc --noEmit` 與 `vitest` 通過）。
