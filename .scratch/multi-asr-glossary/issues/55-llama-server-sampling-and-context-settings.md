# 55: 工作台 LLM 設定新增 `llama-server` 推論取樣與上下文參數（含預設值更新與重啟提示）

**Labels:** `ready-for-agent`

**Status:** done

**Blocked by:** —（與工單 56 互相獨立，可並行實作）

**Spec:** `docs/specs/2026-12-14-llama-params-and-asr-engine-languages-design.md`

## 驗收重點

- [x] **設定模型與 TOML 解析（`pipeline/config.py`）**：
  - `ProviderProfile` 新增 `llama-server` 六項參數與新預設值：`temperature: float = 1.0`、`top_p: float = 0.95`、`top_k: int = 20`、`min_p: float = 0.0`、`max_tokens: int | None = None`、`context_size: int = 128000`。
  - `_parse_providers()` 解析並驗證數值與型別範圍（排除 `bool` 冒充數值；`temperature >= 0.0`、`0.0 < top_p <= 1.0`、`top_k >= 0`、`0.0 <= min_p <= 1.0`、`max_tokens is None or >= 1`、`context_size >= 0`）；既有缺省設定檔自動帶入新預設值。
- [x] **共用參數組裝與常駐／CLI 同步套用（`pipeline/llm/llama_server_manager.py`、`pipeline/llm/providers/local.py`、`pipeline/llm/registry.py`、`pipeline/review_api.py`）**：
  - 抽出共用啟動參數組裝函式：於 `context_size > 0` 且 `extra_args` 未手動含 `-c`／`--ctx-size`（含 `--ctx-size=...`）時前置 `["--ctx-size", str(context_size)]`，手動 `extra_args` 優先；同步套用於 `ResidentLlamaProvider`、`LocalProvider`、`warmup_llm` 與 `test_llm_connection`。
  - 抽出共用請求 body 組裝函式：每次 `/v1/chat/completions` 帶入 `temperature`、`top_p`、`top_k`、`min_p`（以及非 `None` 時的 `max_tokens`），與 `chat_template_kwargs.enable_thinking = False` 合併共存；修改取樣參數與 `max_tokens` 後下一筆請求立即生效，無須重啟常駐程序。
- [x] **設定 API 與契約同步（`pipeline/review_api.py`、`docs/api/openapi.json`、`web/src/api/schema.d.ts`）**：
  - `ProviderOut` 與 `PutProviderIn` 新增上述六個欄位，`GET/PUT /api/v1/settings/llm` 完整讀寫與驗證（`max_tokens` 為 `None` 時不寫入 TOML，`openai-compat` 保持 `None`）。
  - 同步更新 `docs/api/openapi.json` 並執行 `npm --prefix web run gen:api` 更新 `web/src/api/schema.d.ts`。
- [x] **工作台 LLM 設定抽屜與一鍵重啟（`web/src/components/settings/ProviderEditorDrawer.tsx`、`web/src/pages/studio/LlmSettingsPage.tsx`）**：
  - 在 `llama-server` 抽屜新增六個輸入欄位、預設值與前端邊界驗證（`max_tokens` 留空顯示不限制說明）。
  - 修改既有 `llama-server` 的 `context_size`、`extra_args` 或 `model_path` 並儲存後，若即時狀態非 `stopped`，顯示「啟動參數已更新，重啟 llama-server 後生效」提示與「立即重啟」按鈕（依序呼叫既有 `POST /api/v1/system/llm/{name}/stop` → `POST /api/v1/system/llm/{name}/warmup`；`busy` 時停用並提示稍後再重啟）。
- [x] **測試與前端建置**：
  - 補齊 `tests/test_config.py`、`tests/test_llama_server_manager.py`、`tests/test_llm_local_provider.py`、`tests/test_review_api_v2_settings.py`、`tests/test_review_api_v2_contract.py` 與 `web/src/pages/studio/__tests__/settings-and-system.test.tsx` 測試。
  - 後端相關 pytest、前端 Vitest（含 `schema-sync.test.ts`）與 `npm --prefix web run build` 全數通過。

## 實作備註

- `pipeline/config.py`：`ProviderProfile` 新增 `temperature`、`top_p`、`top_k`、`min_p`、`max_tokens`、`context_size`，並抽出共用 `validate_llama_server_params()` 供 `_parse_providers()` 與 `review_api.py` 共用，嚴格排除 `bool`、非整數與越界值。
- `pipeline/llm/llama_server_manager.py`、`pipeline/llm/providers/local.py`、`pipeline/llm/registry.py`、`pipeline/review_api.py`：抽出 `build_llama_server_args()` 與 `build_llama_request_body()`；`LocalProvider`、`ResidentLlamaProvider`、`LlamaServerManager`、`parse_provider()`、`warmup_llm` 與 `test_llm_connection` 全數接線同步。
- `pipeline/review_api.py`：`PutProviderIn` 以 `@field_validator(..., mode="before")` 拒絕 `bool` 與整數欄的小數（回傳 422），其餘範圍驗證回傳 400；寫入 TOML 時 `max_tokens=None` 省略不寫，並同步重新生成 `docs/api/openapi.json` 與 `web/src/api/schema.d.ts`。
- `web/src/components/settings/ProviderEditorDrawer.tsx`、`LlamaServerStatusBox.tsx`、`LlmSettingsPage.tsx`：抽屜新增六個欄位、預設說明與 `noValidate` 統一繁體中文驗證訊息；變更 `model_path`／`context_size`／`extra_args` 且伺服器非 `stopped` 時顯示一鍵重啟橫幅（依序呼叫 `stop` → `warmup` 並刷新狀態，`busy` 時停用並提示稍後再重啟）；並於雙軸 Code Review 後補齊 `model_path` 切換時的 `pendingRestarts` 追蹤與 `POST /api/v1/system/llm/{name}/stop?model_path=...` 清理舊實例邏輯（及 `_server_args_for_profile` 去重）。
- 驗證結果：整合後全套後端非 Mac pytest `.venv/bin/pytest -m "not mac" -q` → **1149 passed, 17 skipped, 5 deselected**；前端 Vitest **9 files / 96 tests passed**（含 `schema-sync.test.ts`）、`npm --prefix web run build`（`tsc --noEmit && vite build`）通過。
