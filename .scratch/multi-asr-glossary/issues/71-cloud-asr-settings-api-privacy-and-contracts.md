# 71: 雲端 ASR 設定 API、隱私守門、按需環境檢查、CLI 與 OpenAPI／型別同步

**Labels:** `ready-for-agent`

**Status:** todo

**Blocked by:** 70

**Spec:** `docs/specs/2026-12-17-cloud-asr-engines-design.md`

## 驗收重點

- [ ] **新增 ASR 引擎設定與連線測試 API（`pipeline/review_api.py`）**：
  - `GET /api/v1/settings/asr`：回傳內建本機引擎能力清單（`cohere`、`breeze`、`qwen3` 含能力與限制）、已設定之 `[asr_providers.<name>]`（`api_key_masked`、`has_api_key`、`effective_locality`，禁止明文回傳 API key）、預設範本清單（Google AI Studio `gemini-transcribe-1`、Vertex AI `gemini-transcribe-1`、OpenAI `whisper-1` / `gpt-4o-transcribe`、Groq）以及全域 `privacy`。
  - `PUT /api/v1/settings/asr`：原子寫入 `config.toml` `[asr_providers]` 與 `secrets.toml` `[asr_providers]`，支援新增／編輯／刪除；刪除仍被預設流程引用之設定檔時回傳清楚衝突或驗證訊息（對齊既有 LLM 設定 API）。
  - `POST /api/v1/settings/asr/test`：測試指定或已存 ASR Provider 的連線與憑證有效性（支援測試替身注入 `asr_test_fn`），回傳 `ok`、延遲與明確繁中狀態訊息。
- [ ] **流程設定、建單、重跑與 CLI 支援混搭雲端引擎（`pipeline/review_api.py`、`pipeline/cli/__init__.py`、`meeting_pipeline.py`）**：
  - 更新 `GET / PUT /api/v1/settings/pipeline`、`POST /api/v1/recordings`、`POST /api/v1/jobs/{job_id}/rerun`（`from_audio`）與 CLI `--engines`：接受任意組合之本機引擎與 `asr:<name>` 規格字串（1～N 個），驗證 `timing_engine` 屬於已選引擎、驗證各引擎存在且 `engine_languages` 合法。
  - **ADR 0002 ASR 隱私守門**：在建單、重跑、儲存預設或 CLI 啟動前檢核，若有效隱私模式為 `local-only`（全域或單次 `local_only=true`）卻包含 `effective_locality == "cloud"` 之 ASR 引擎，一律拒絕並回傳 HTTP `400`（含 `local_only` 說明與受阻引擎）／CLI exit code `2`。
  - **按需環境依賴檢查**：重構 `_default_mac_env_check`（含測試可覆寫介面相容舊測試）依「實際選用之本機 ASR 引擎 ＋ 非 `none` 之說話者辨識後端」檢查套件；全雲端 ASR 且 `diarization="none"` 時無需本機 MLX／Pyannote 套件即可建立與執行轉錄。
- [ ] **契約、OpenAPI 與前端型別／測試工廠同步（`docs/api/openapi.json`、`web/src/api/schema.d.ts`、`web/src/test/factories.ts`、`web/src/test/msw.ts`）**：
  - 更新 `tests/test_review_api_v2_contract.py`（納入 `GET /api/v1/settings/asr`、`PUT /api/v1/settings/asr`、`POST /api/v1/settings/asr/test` 至端點清單、Bearer 認證與具名 Schema）。
  - 重新匯出 `docs/api/openapi.json`、執行 `npm --prefix web run gen:api` 更新 `web/src/api/schema.d.ts`，並更新 `web/src/test/factories.ts` 與 `web/src/test/msw.ts` 預設 mock，維持 `schema-sync.test.ts` 與前端既有測試／`tsc --noEmit` 通過。
- [ ] **後端整合測試覆蓋**：
  - 新增 `tests/test_review_api_v2_asr_settings.py`（並擴充 `tests/test_review_api_v2_recording.py`、`tests/test_meeting_cli.py`）覆蓋：`GET/PUT/POST /test` CRUD 與遮罩安全、混搭本機＋`asr:<name>` 建單與 `from_audio` 重跑、動態 `engine_languages`、無單字時間戳記雲端引擎作為 `timing_engine` 時退回比例時間、`local-only` 阻擋雲端 ASR、按需環境檢查全雲端路徑放行、以及 CLI `--local-only` 拒絕雲端 ASR。
