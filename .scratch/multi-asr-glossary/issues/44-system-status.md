# 44: 系統狀態端點與 llama-server stop、warmup

**Labels:** `ready-for-agent`

**Status:** done

**Blocked by:** 40、41

**Spec:** `docs/specs/2026-12-12-one-click-meeting-design.md` §6

## 驗收重點

- [x] `GET /api/v1/system/status`：ready（green、yellow、red 加原因）、platform、engines、diarization、llm、glossary、queue、disk、memory；檢查成本低（不載入模型），結果快取 5 秒
- [x] `POST /api/v1/system/llm/{name}/stop` 與 `.../warmup`
- [x] 更新 OpenAPI 契約

## 審查修正（合併前）
- 引擎與說話者辨識的「可匯入」改為檢查真正的執行期套件（mlx_audio、mlx_whisper、qwen3_asr_mlx、transformers）。原本檢查的是專案自己的模組，永遠為 true。
- 模型 ID 直接取自引擎模組的 `DEFAULT_MODEL_ID` 與新增的 `diarization_backends.NEMOTRON3_MODEL_ID`，不另行抄寫。
- 錄音上傳的 mac 環境檢查補上 qwen3-asr-mlx 與 transformers。
- 實測發現：目前的 `.venv` 缺少 mlx_audio、qwen3_asr_mlx、transformers，修正後的狀態檢查會正確回報紅燈。
