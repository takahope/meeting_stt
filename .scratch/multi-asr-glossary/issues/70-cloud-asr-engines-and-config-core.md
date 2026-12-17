# 70: 雲端 ASR 設定檔、憑證隔離與雙核心引擎（Gemini Transcribe / OpenAI Audio）實作

**Labels:** `ready-for-agent`

**Status:** done

**Blocked by:** —

**Spec:** `docs/specs/2026-12-17-cloud-asr-engines-design.md`

## 驗收重點

- [x] **設定檔模型擴充與金鑰安全隔離（`pipeline/config.py`、`pipeline/llm/secrets.py`、`pipeline/toml_writer.py`）**：
  - 於 `pipeline/config.py` 新增 `AsrProviderProfile` 與 `[asr_providers.<name>]` 解析驗證，支援 `kind` 為 `"gemini-transcribe"`（`model`、`auth_mode: ai-studio | vertex-ai`、`project`、`location`、`mode: verbatim | smart`）與 `"openai-audio-compat"`（`base_url`、`model`、`max_upload_mb`、`timeout_sec`、`supports_word_timestamps`、`whole_audio`、`locality`、`api_key_env`），並實作 `effective_locality` 判定。
  - 放寬 `PipelineSettings`、引擎名稱與 `engine_languages` 驗證：除了內建本機引擎（`cohere`、`breeze`、`qwen3`）外，支援引用 `asr:<name>` 規格字串（`validate_engine_languages` 與 `resolve_engine_language` 接受已設定的雲端 ASR 名稱並允許指定語言或 `auto`）。
  - 擴充 `pipeline/llm/secrets.py` 支援讀寫獨立的 `[asr_providers.<name>]` API 金鑰（沿用 `0600` 原子寫入與遮罩，不覆寫既有的 `[providers.<name>]` LLM 金鑰）。
- [x] **詞庫標準詞完整列表對接（`pipeline/glossary/prompts.py`、`pipeline/transcription.py`）**：
  - 於 `AsrPrompts` 保留最高權重標準詞完整排序清單（最多 1,000 詞，供 Gemini Transcribe `custom_vocabulary` 偏置使用）以及 `openai-audio-compat` 提示文字（沿用 200 token 上限邏輯）。
  - 支援在選用詞庫領域時將對應標準詞／提示注入雲端 ASR 引擎（含多語／英文專有名詞詞彙偏置）。
- [x] **雙核心雲端 ASR 引擎實作（`pipeline/engines/`）**：
  - **`GeminiTranscribeEngine`**：支援 Google AI Studio（API Key）與 Vertex AI（`project`、`location`、ADC 或 API Key），延遲匯入 `google-genai` 並提供可註入 client 替身；預設以 `whole_audio` 送出完整音訊（長錄音採 `background=True` 輪詢）並請求單字時間戳記（`timestamp_granularities=["word"]`）與 `custom_vocabulary`，完成後安全清理雲端暫存檔。
  - **`OpenAiAudioCompatEngine`**：支援標準 OpenAI `/audio/transcriptions` multipart HTTP API（可註入 `httpx.MockTransport` 或測試用 transport）；依 `supports_word_timestamps` 決定請求 `verbose_json`（word timestamps）或 `json`；整場音訊若超出 `max_upload_mb` 自動安全分段並合併絕對時間偏移，亦支援設為逐段模式。
  - 實作 `whole_audio` 單字級時間戳記對齊回各 `Segment` `[start, end]` 之共用投影邏輯，產出標準 `EngineResult` 與 `WordToken`（經 OpenCC `s2twp` 繁體化與幻覺過濾）。
- [x] **本機＋雲端混搭執行與機密隔離（`pipeline/ensemble.py`、`pipeline/transcription.py`、`pipeline/engines/__init__.py`）**：
  - 更新引擎工廠與 `run_transcription` / `run_ensemble`，可同時混搭本機引擎（走既有子程序 GPU 隔離與釋放）與雲端 ASR 引擎（於程序內執行，**絕不**將含金鑰的設定寫入暫存檔，單一引擎拋錯僅寫入該引擎 `EngineResult.error` 不影響其他引擎）。
- [x] **單元與管線整合測試**：
  - 新增 `tests/test_cloud_asr_engines.py`（並視需要補充 `tests/test_config_asr.py`、`tests/test_ensemble.py`、`tests/test_transcription.py`），以 fake client / mock HTTP transport 驗證：設定與 secrets 0600 讀寫分離、Gemini（AI Studio + Vertex AI）與 OpenAI 相容整場轉錄＋單字切回各段、超大檔自動分片、詞庫 `custom_vocabulary`／`prompt` 注入、無單字時間戳模型回傳 `words=None`、以及本機＋雲端混搭不外洩金鑰與單引擎容錯。
