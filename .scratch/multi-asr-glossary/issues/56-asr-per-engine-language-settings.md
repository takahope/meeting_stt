# 56: 工作台流程設定新增三個 ASR 引擎獨立語言選項（含 `auto` 實作修正與 OpenCC 規則）

**Labels:** `ready-for-agent`

**Status:** done

**Blocked by:** —（與工單 55 互相獨立，可並行實作）

**Spec:** `docs/specs/2026-12-14-llama-params-and-asr-engine-languages-design.md`

## 驗收重點

- [x] **流程設定模型與 TOML 解析（`pipeline/config.py`）**：
  - `PipelineSettings` 新增選填 `engine_languages: dict[str, str] | None = None`（對應 `[pipeline.engine_languages]`）。
  - `_parse_pipeline()` 驗證鍵必須為已知引擎（`cohere`、`breeze`、`qwen3`）、值必須為非空字串，並明確拒絕 `cohere = "auto"`（Cohere 不支援自動偵測）。
- [x] **三個 Mac ASR 引擎語言行為修正（`pipeline/engines/mac/breeze.py`、`pipeline/engines/mac/qwen3.py`、`pipeline/engines/mac/cohere.py`）**：
  - `BreezeMacEngine` 與 `Qwen3MacEngine`：收到明確語言代碼（非空且非 `"auto"`）傳該代碼；收到 `"auto"` 或 `None` 時傳 `language=None` 真正啟用自動偵測（移除原本硬退回 `"zh"` 的邏輯）。
  - `CohereMacEngine`：收到明確語言代碼傳該代碼；收到 `"auto"` 或 `None` 時安全退回 `"zh"`，避免拋出 `Unsupported language 'auto'` 或靜默退回英文 `"en"`。
- [x] **Ensemble、子程序並行、轉錄協調與 CLI 接線（`pipeline/ensemble.py`、`pipeline/_ensemble_worker.py`、`pipeline/transcription.py`、`pipeline/cli/__init__.py`）**：
  - `run_ensemble`（依序與子程序並行 `_ensemble_worker.py`）、`run_transcription` 與 `transcribe_recording` 支援選填 `engine_languages: dict[str, str] | None = None`，依各引擎個別覆寫 → 任務／全域 `language` 解析每個引擎的有效語言。
  - `_postprocess` 依各引擎實際有效語言決定 OpenCC 繁體化：有效語言為 `"zh"`、`"auto"` 或 `None` 時套用繁體化；明確指定 `"en"` 或 `"ja"` 時跳過。
  - `meeting transcribe` CLI 與 `POST /api/v1/recordings`（`pipeline/review_api.py`）將 `[pipeline.engine_languages]` 傳入轉錄流程；單次任務覆寫全域語言時僅影響未個別覆寫（跟隨全域）的引擎。
- [x] **流程設定 API 與契約同步（`pipeline/review_api.py`、`docs/api/openapi.json`、`web/src/api/schema.d.ts`）**：
  - `PipelineSettingsOut` 與 `PutPipelineSettingsRequest` 擴充 `engine_languages`（及 `effective_engine_languages`），`PUT /api/v1/settings/pipeline` 採 PATCH 語意、驗證 `cohere` 不可設為 `"auto"`，並支援設為 `null`／空字串清除覆寫回復跟隨全域。
  - 同步更新 `docs/api/openapi.json` 並執行 `npm --prefix web run gen:api` 更新 `web/src/api/schema.d.ts`。
- [x] **工作台流程設定頁介面（`web/src/pages/studio/PipelineSettingsPage.tsx`）**：
  - 保留既有全域語言選單，於語音辨識區塊新增 `cohere`、`breeze`、`qwen3` 各自語言下拉選單：`breeze`／`qwen3` 支援跟隨全域、`zh`、`en`、`ja`、`auto`（自動偵測／不指定）；`cohere` 支援跟隨全域（全域為 `auto` 時顯示退回繁中）、`zh`、`en`、`ja`（不提供 `auto` 並附不支援自動偵測提示）。
- [x] **測試與前端建置**：
  - 補齊 `tests/test_mac_engines.py`、`tests/test_ticket20_traditional.py`、`tests/test_pipeline_settings.py`、`tests/test_review_api_v2_recording.py`、`tests/test_cli_transcribe.py`、`tests/test_review_api_v2_contract.py` 與 `web/src/pages/studio/__tests__/settings-and-system.test.tsx` 測試。
  - 後端相關 pytest、前端 Vitest（含 `schema-sync.test.ts`）與 `npm --prefix web run build` 全數通過。

## 實作備註

- **設定與語言解析（`pipeline/config.py`）**：`PipelineSettings` 新增 `engine_languages: dict[str, str] | None = None`，`_parse_pipeline()` 驗證必須為 `dict`、鍵屬於 `KNOWN_ASR_ENGINES`（`cohere`、`breeze`、`qwen3`）、值為非空字串，並以不分大小寫拒絕 `cohere = "auto"`；同時抽出 `resolve_engine_language(engine_name, global_language, engine_languages)` 共用解析函式。
- **Mac ASR 引擎修正（`pipeline/engines/mac/{breeze,qwen3,cohere}.py`）**：`BreezeMacEngine` 與 `Qwen3MacEngine` 在收到 `"auto"`／`None`／空字串時改傳 `language=None` 以啟用原生自動偵測；`CohereMacEngine` 在收到 `"auto"`／`None`／空字串時安全退回 `"zh"` 並固定透過 `generate_kwargs["language"]` 傳入。
- **Ensemble、子程序並行、轉錄協調與入口接線（`pipeline/ensemble.py`、`pipeline/transcription.py`、`pipeline/cli/__init__.py`、`pipeline/review_api.py`）**：`run_ensemble`（依序與 `_run_parallel` 子程序 `task.json`）、`run_transcription`、`transcribe_recording` 均支援 `engine_languages` 參數；`_postprocess(result, effective_language)` 依該引擎實際有效語言於 `"zh"`／`"auto"`／`None` 套用 `to_traditional`，明確 `"en"`／`"ja"` 跳過；CLI `_run_transcribe` 與 API `POST /api/v1/recordings`、`POST /api/v1/jobs/{job_id}/rerun`（`kind="recording"`）皆傳入 `engine_languages`，單次覆寫全域 `language` 僅影響未個別覆寫的引擎。
- **流程設定 API、契約與前端（`pipeline/review_api.py`、`docs/api/openapi.json`、`web/src/api/schema.d.ts`、`web/src/pages/studio/PipelineSettingsPage.tsx`、`web/src/test/factories.ts`）**：`PipelineSettingsOut` 新增 `engine_languages` 與 `effective_engine_languages`（`cohere` 遇 `auto` 展開為 `"zh"`），`PutPipelineSettingsRequest` 採 PATCH 語意支援單一引擎 `null`/空字串清除並在全空時移除 `[pipeline.engine_languages]` TOML 子表；已重新輸出 `docs/api/openapi.json` 與產生 `web/src/api/schema.d.ts`；工作台流程設定頁新增 `cohere`／`breeze`／`qwen3` 各自語言覆寫下拉選單（`cohere` 無 `auto` 且顯示不支援說明，跟隨全域於全域為 `auto` 時提示將退回 `zh`）。於雙軸 Code Review 後抽出共用 `normalize_language_hint()`（`pipeline/engines/base.py`）與 `validate_engine_languages()`（`pipeline/config.py`），並為 `_e2e_fake_transcribe` 補齊 `engine_languages` 參數相容。
- **驗證結果**：整合後全套後端非 Mac pytest `.venv/bin/pytest -m "not mac" -q` → **1149 passed, 17 skipped, 5 deselected**；前端 Vitest **9 files / 96 tests passed**（含 `schema-sync.test.ts` 與 `settings-and-system.test.tsx`），`npm --prefix web run build`（`tsc --noEmit && vite build`）建置成功。
