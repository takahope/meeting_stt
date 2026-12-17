# 設計規格：可插拔雲端 ASR 轉錄引擎（Google Gemini Transcribe ＋ OpenAI 相容音訊 API）與多引擎自由替換

**Labels:** `ready-for-agent`  
**日期：** 2026-12-17  
**關聯領域：** 多引擎 ASR 轉錄管線、詞庫預先編譯偏置、隱私開關（ADR 0002）、工作台設定與任務建立流程

---

## Problem Statement

目前系統進行語音轉文字時，轉錄階段僅能從本機 3 個固定寫死的 Apple Silicon MLX 模型（`cohere`、`breeze`、`qwen3`）中挑選，不論在後端設定、API 驗證或前端操作介面，皆無法將任一或全部轉錄槽位替換為外部雲端語音轉錄模型（例如 Google Cloud `gemini-transcribe-1` 或 OpenAI Audio API）。

這對使用者造成三項明確限制：
1. **無法彈性混搭或替換轉錄模型**：在跨語種、專業領域會議或對本機辨識結果不夠滿意時，無法把 3 個轉錄引擎中的 1～3 個換成雲端模型來參與多**引擎組合 (Ensemble)** 互補與融合校正。
2. **硬體與環境高度綁定**：即使會議內容允許上雲，也無法讓雲端模型承擔部分或全部轉錄運算來節省本機記憶體／時間，或搭配非本機全雲端路徑運作。
3. **既有領域詞庫與隱私架構未能復用**：本專案已建立資安等領域標準詞庫與 ADR 0002 隱私開關（`local-only | allow-cloud`），卻尚未能將領域標準詞自動注入雲端 ASR 偏置，也沒有專屬的雲端 ASR 金鑰安全管理與測試介面。

---

## Solution

將原本成功運用於 LLM 的「具名 Provider 設定檔＋安全金鑰隔離＋`local`／`cloud` 隱私守門」架構延伸至語音轉文字（ASR）階段，解除固定 3 引擎寫死限制：

1. **雙核心雲端 ASR 轉接器**：實作通用可插拔的 **Google Gemini Transcribe**（支援 `gemini-transcribe-1` 等模型，涵蓋 Google AI Studio API Key 與 Vertex AI 雙認證）與 **OpenAI 相容音訊 API**（涵蓋 OpenAI `whisper-1` / `gpt-4o-transcribe`、Groq Whisper 及自建遠端 Whisper HTTP 端點）。
2. **整場一次送出＋單字時間切回段落**：對支援整場錄音與**單字 (Word)** 級時間戳記的雲端引擎，整個**錄音 (Recording)** 僅上傳轉錄一次，再依說話者**段落 (Segment)** 起訖邊界切回各段結果與 Word 時間；不支援整場或缺少單字時間戳記的端點則優雅退回逐段模式與段落比例分配計時。
3. **自動對接領域詞庫與雙重隱私守門**：選取詞庫領域時自動注入專屬熱詞偏置（Gemini Transcribe 支援最多 1,000 詞；OpenAI Audio 轉為精簡提示）；所有雲端引擎皆標記為 `cloud`（自建區域網路端點可判定或覆寫為 `local`），於 `local-only` 模式下嚴格拒絕上雲，同時依實際勾選之本機元件按需檢查 Mac 套件環境。
4. **專屬設定管理與全流程自由替換**：新增獨立的「ASR 引擎設定」介面（含常見預設範本、金鑰遮罩管理與即時連線測試），並於流程設定、新建任務、從錄音重跑與一鍵首頁全面開放「本機 3 引擎＋雲端 ASR 設定檔」自由勾選、對調、設定個別語言與挑選**計時引擎 (Timing Engine)**。

---

## User Stories

1. As a 會議錄音整理者, I want 在設定中新增 Google `gemini-transcribe-1` 或 OpenAI 相容雲端 ASR 設定檔，並在建單或預設流程中把原本 3 個轉錄模型中的任 1 個、2 個或全部 3 個替換成雲端模型, so that 視會議重要度與語言特性彈性取得最佳轉錄互補組合。
2. As a 使用多引擎融合校正的使用者, I want 雲端 ASR 引擎產出的文字與（若支援時的）單字時間戳記，與本機模型以完全一致的格式寫入原始轉錄中介檔並進入 LLM 融合校正、說話者歸屬、**字幕條 (Cue)** 與**逐字稿 (Transcript)** 匯出流程, so that 後段所有審閱、詞庫學習與品質量測功能無縫沿用。
3. As a 處理一小時以上長會議並重視 API 費用與速限的使用者, I want 雲端 ASR 預設針對整場錄音僅送出一次請求並根據回傳的單字級時間戳記切回各段落, so that 最大幅減少 API 請求次數、保留前後語境連貫性並避免逐段頻繁請求觸發速率限制。
4. As a 串接無單字時間戳記或有單檔大小上限之 OpenAI 相容音訊端點的使用者, I want 系統在整場音檔超出上傳上限時自動安全分段送出，或在模型未回傳單字時間時順暢退回逐段呼叫或比例計時對齊, so that 不會因為單場錄音較大或特定模型格式限制而整個轉錄失敗。
5. As a 在資安或專業領域會議使用雲端轉錄的使用者, I want 只要我有挑選詞庫領域，系統就自動將該領域高權重標準詞注入雲端 ASR 的詞彙偏置欄位（Gemini 最多 1,000 詞、OpenAI 相容 API 轉為精簡提示詞）, so that 專有名詞與縮寫從第一階段語音辨識就大幅提高命中率。
6. As a 使用不含詞彙單字時間戳記的雲端模型作為轉錄主力的人員, I want 介面仍允許挑選任意已啟用引擎作為**計時引擎 (Timing Engine)**，且若選定不支援單字時間的模型時先給予比例時間降級提示、轉錄完成後自動平滑比例切分字幕, so that 既不被過度限制選擇，也不會在匯出字幕時誤以為有單字級精度。
7. As a 在 Google Cloud Vertex AI（搭配 GCP Project、區域如 `us` / `eu` / `global` 與 ADC 憑證）或 Google AI Studio（API Key）運作的使用者, I want 設定介面同時支援這兩種 Gemini 認證方式，並在設定後能按「測試連線」立即驗證權限與模型可用性, so that 不必手動修改設定檔就能確認雲端轉錄憑證無誤。
8. As a 自建內網 Whisper 相容服務（例如區域網路伺服器上的 Faster-Whisper API）的工程師, I want 新增 OpenAI 相容音訊設定檔並手動將位置標記為「本機 (`local`)」, so that 即使在 `local-only` 隱私模式下也能使用自家內網的高階語音辨識伺服器。
9. As a 處理機密會議的資訊安全人員, I want 當系統處於 `local-only` 預設或單次勾選「僅限本機」模式時，任何設定為雲端位置（`cloud`）的 ASR 引擎都會在介面即時阻擋提示，且後端 API 與 CLI 在執行轉錄前強制拒絕, so that 確保沒有任何一秒機密錄音會意外傳送至外部雲端服務。
10. As a 系統安全性管理者, I want 所有雲端 ASR API 金鑰均儲存在權限為僅擁有者可讀寫的獨立機密設定檔（或由環境變數提供），透過 API 查詢與前端畫面永遠只顯示遮罩片段, so that 不會經由設定檔、日誌、暫存工作檔或 API 回應洩漏憑證。
11. As a 只打算全部選用雲端 ASR 並停用說話者辨識的環境管理者, I want 後端環境檢查僅檢核本次實際選用之本機 ASR 與本機說話者辨識所需套件，不再對純雲端任務強迫安裝本機 GPU 推論套件, so that 純雲端轉錄路徑具備最小環境相依性。
12. As a 在工作台同時混搭「1 個本機 MLX 模型 ＋ 2 個雲端 ASR 模型」的使用者, I want 各個已選引擎皆能各自指定語言覆寫（包含「自動偵測 (`auto`)」），並且在執行期間單一雲端引擎失敗只會記錄該引擎錯誤，不會讓其他兩個引擎前功盡棄, so that 維持多引擎架構的高容錯性與彈性。
13. As a 正在檢視「引擎比對報告」與「任務詳情」的使用者, I want 清楚看到每個參與轉錄的引擎使用的是哪個設定檔與模型名稱、本機或雲端標籤、以及轉錄耗時, so that 便於長期比較本機與不同雲端模型的辨識品質與效能。

---

## Implementation Decisions

### 1. 雲端 ASR 設定檔資料模型、安全憑證與設定讀取

- **獨立 `[asr_providers.<name>]` 設定區段**：在系統設定模型中新增具名 ASR Provider 設定結構，與既有的 LLM `[providers.<name>]` 分離管理，避免文字生成模型與語音轉錄模型混雜。
- **核心欄位與位置判定**：
  - 共同欄位：`kind`（支援 `"gemini-transcribe"` 與 `"openai-audio-compat"`）、`model`（模型識別碼）、`locality`（選填 `"local" | "cloud"` 覆寫）、`supports_word_timestamps`（布林值，Gemini Transcribe 預設 `true`，OpenAI 相容視模型預設或可調整）、`whole_audio`（布林值，預設 `true`；設為 `false` 時改走既有的逐段落切片送出）、`api_key_env`（選填環境變數名稱，優先順序高於 secrets 檔）。
  - `gemini-transcribe` 專屬欄位：`auth_mode`（`"ai-studio" | "vertex-ai"`）、`project`（Vertex AI GCP 專案 ID，選填）、`location`（Vertex AI 區域如 `"us"`、`"eu"`、`"global"`，選填）、`mode`（`"verbatim" | "smart"`，預設 `"verbatim"` 以確保完整逐字稿與單字時間戳）。
  - `openai-audio-compat` 專屬欄位：`base_url`（OpenAI 相容 `/audio/transcriptions` 之基底網址）、`max_upload_mb`（整場送出時的單檔大小上限預設如 24 MB，超過時自動分段）、`timeout_sec`（單次請求逾時）。
  - **有效位置（`effective_locality`）計算**：`"gemini-transcribe"` 未強制覆寫時一律為 `"cloud"`；`"openai-audio-compat"` 沿用既有的主機位置自動判定規則（本機迴環或區域網路主機視為 `"local"`，其餘為 `"cloud"`），並允許以 `locality` 明確覆寫。
- **機密金鑰隔離**：復用既有 secrets 檔安全讀寫工具，於 `secrets.toml` 新增獨立的 `[asr_providers.<name>]` 區段存放 `api_key`（維持 `0600` 原子寫入與讀取遮罩，且在多程序並行時絕不將 API 金鑰寫入子程序暫存 JSON 檔）。
- **引擎規格字串與相容性**：
  - 內建本機引擎維持既有名稱（`cohere`、`breeze`、`qwen3`；以及既有測試替身／通用別名 `whisper`），具名 ASR 設定檔以標準規格字串 `asr:<name>` 引用（與 LLM 的 `profile:<name>` 一致）。
  - 解除流程設定驗證與 `engine_languages` 寫死僅允許固定 3 引擎之限制：任何已設定且合法的 `asr:<name>` 皆可加入 `engines` 清單、可指定為 `timing_engine`，亦可於 `engine_languages` 獨立覆寫語言（包含 `"auto"`，對 Cohere 則仍維持不支援 `"auto"` 之既有防護）。

```ts
// 設計規格語意（前後端型別對齊方向）
type AsrProviderKind = 'gemini-transcribe' | 'openai-audio-compat';

interface AsrProviderConfig {
  name: string;
  kind: AsrProviderKind;
  model: string;
  auth_mode?: 'ai-studio' | 'vertex-ai'; // gemini-transcribe
  project?: string | null;               // vertex-ai
  location?: string | null;              // vertex-ai (如 us / eu / global)
  mode?: 'verbatim' | 'smart';           // gemini-transcribe
  base_url?: string;                     // openai-audio-compat
  api_key_env?: string | null;
  locality?: 'local' | 'cloud' | null;
  effective_locality: 'local' | 'cloud';
  supports_word_timestamps: boolean;
  whole_audio: boolean;
}
```

### 2. 雙核心雲端 ASR 引擎實作、整場音訊切回段落與詞庫偏置

- **引擎抽象擴充**：保留既有 `AsrEngine` 逐段合約不破壞相容性，並增加選用的整場轉錄能力（例如 `supports_whole_audio` 與 `transcribe_whole_audio(audio_wav_path, segments, prompt_terms, prompt_text, language)` 方法），使整場模式與逐段模式共享相同的 `EngineResult` 與後處理管線。
- **`GeminiTranscribeEngine` 實作決策**：
  - 延遲於 `load()` 載入 `google-genai` 套件（支援註入可測試 client / transport 替身；非強綁定編譯期 import，無雲端套件時於執行該雲端引擎才清楚回報缺少依賴）。
  - 依設定初始化為 Google AI Studio client（帶 `api_key`）或 Vertex AI client（`vertexai=True` 帶 `project`、`location` 與選填 `api_key`／預設 ADC）。
  - 整場音訊上傳後呼叫 `gemini-transcribe-1` 轉錄組態（開啟 `timestamp_granularities: ["word"]`、`mode` 預設 `"verbatim"`；若具領域標準詞清單，取最高權重前 1,000 詞注入 `custom_vocabulary`；若指定有效語言則帶入語言提示，`"auto"` 則省略由模型自動辨識）。
  - 針對長錄音採用非同步背景執行與輪詢等待（`background=True` 搭配安全上限與取消／錯誤處理），結束時盡量清理上傳之暫存雲端檔案資源。
- **`OpenAiAudioCompatEngine` 實作決策**：
  - 透過標準 HTTP multipart client 呼叫 `{base_url}/audio/transcriptions`（帶 Bearer API key 若有），支援註入 mock transport 測試。
  - 若 `supports_word_timestamps` 為 true，請求 `response_format="verbose_json"` 與 `timestamp_granularities[]="word"`；否則請求 `"json"` 僅取文字並讓 Word 時間戳記保持 `None`（交由後續比例計時處理）。
  - 若整場音訊檔大小超出 `max_upload_mb`（預設約 24 MB），自動將整場 WAV 切為可接受大小（例如壓縮 FLAC / 分時段片段並保持絕對時間偏移），逐片請求後再合併為全場字詞清單，或退回逐段呼叫。
  - 詞庫偏置注入：自動將該領域編譯之提示文字（依既有 Whisper ~200 token 預算邏輯產生）送入表單 `prompt` 欄位。
- **整場 Word 時間戳記映射回 Segment 演算法**：
  - 將雲端引擎回傳之全場單字清單，依每個單字時間點（優先以中點 `(word.start + word.end) / 2` 判斷所屬區間；邊界誤差或夾縫處歸入最接近的有效說話者段落）分配至各 `Segment` 的 `words`，再組合為該段 `text`；所有單字皆保留為統一的 `WordToken`（絕對時間為整場時間軸）。
  - 映射後與逐段引擎一樣，經過統一的幻覺過濾與 OpenCC `s2twp` 繁體化後處理（當有效語言為中文、`auto` 或未指定時）。
- **混搭執行策略（本機子程序 vs 雲端程序內執行）**：
  - `run_ensemble`（與共用轉錄協調層）區分本機引擎與雲端／HTTP 引擎：本機 GPU 引擎繼續依 `engine_concurrency` 走既有的子程序並行與單引擎資源釋放機制；雲端／HTTP 引擎不經子程序序列化（不佔用本機 GPU 記憶體，也不將設定物件或金鑰寫入 `/tmp` 暫存檔），以程序內受控執行（可與他組併行或依序安全跑完並捕捉例外為該引擎全部段落之 `error`）。
- **詞庫熱詞編譯擴充**：擴充現有 `AsrPrompts` 編譯結構，除了原有的 `breeze` 與 `qwen3` 提示文字外，額外保留完整去重且依優先序排列的標準詞陣列（上限 1,000 詞，供 Gemini Transcribe `custom_vocabulary` 使用），並在非 `"zh"`（例如全 `"en"` 或雙語會議）時也可依選用詞庫領域編譯英語／多語標準詞清單供雲端模型偏置。

### 3. 後端 API、隱私守門與按需環境檢查

- **新增 ASR 設定 API**：
  - `GET /api/v1/settings/asr`：回傳所有已設定之 ASR Provider（含遮罩金鑰 `api_key_masked` 與 `has_api_key`、`effective_locality`、以及內建建議預設範本清單如 Google AI Studio `gemini-transcribe-1`、Vertex AI `gemini-transcribe-1`、OpenAI `whisper-1` / `gpt-4o-transcribe`、Groq `whisper-large-v3-turbo`），並一併附上內建本機引擎清單（`cohere`、`breeze`、`qwen3` 的中繼資訊如支援詞庫偏置與單字時間戳記能力）。
  - `PUT /api/v1/settings/asr`：增量新增、編輯或刪除（例如 `delete: true` 或全量覆蓋模式對齊既有 LLM 設定 API 風格）`[asr_providers.<name>]`，並原子寫入 `config.toml` 與 `secrets.toml`；若流程預設仍引用即將刪除的設定檔，回傳明確衝突錯誤或同步指引（對齊既有 LLM 設定防呆邏輯）。
  - `POST /api/v1/settings/asr/test`：測試單一新填或已存 ASR 設定檔的連通性與認證權限（支撐測試註入探測替身，不消耗長音訊轉錄額度，回傳驗證延遲、模型回應摘要或繁中錯誤訊息）。
- **擴充現有設定、建單、重跑與 CLI 流程**：
  - `GET / PUT /api/v1/settings/pipeline`、`POST /api/v1/recordings`、`POST /api/v1/jobs/{job_id}/rerun`（`from_audio`）與 CLI 傘型轉錄參數：接受本機引擎與 `asr:<name>` 之任意非空組合、驗證每個選用引擎皆已存在且合法、`timing_engine` 必須在所選 `engines` 中（或其原本合法預設）。
  - **ADR 0002 ASR 隱私守門**：在建單、重跑、儲存預設或 CLI 啟動前，抽出共用 ASR 隱私檢查——當有效隱私模式為 `local-only`（全域設定或單次 `local_only=true`）且所選任一 `engines` 的 `effective_locality == "cloud"` 時，同步拒絕並回傳明確 HTTP `400`／CLI exit code `2` 錯誤訊息（包含 `local_only` 關鍵字與受阻引擎名稱）。
  - **按需 Mac 環境依賴檢查**：調整現有 Mac 環境檢查函式，接受實際選用的 `engines` 與 `diarization` 參數——僅針對真正選用的本機引擎（例如選了 `cohere` 才檢查 `mlx-whisper`、`qwen3` 才檢查 `qwen3-asr-mlx`、`breeze` 才檢查 `mlx`／`transformers`）與非 `"none"` 的本機說話者辨識檢查對應套件；若本次全部選用雲端 ASR 且停用本機說話者辨識，則直接放行不必安裝本機 MLX／Pyannote。
- **契約與型別同步**：將新端點與擴充欄位納入 OpenAPI 規範、全端點契約與認證測試、以及前端自動產生之 TypeScript Schema 型別與測試工廠。

### 4. 前端 ASR 設定頁與全流程混搭體驗

- **新增工作台「ASR 引擎設定」頁面（`/studio/settings/asr`）**：
  - 於工作台側欄導覽列（緊鄰「流程設定」與「LLM 設定」）新增「ASR 引擎」入口，視覺規範與互動模式對齊既有的 LLM 設定頁（左側設定檔清單＋預設範本快速套用＋右側編輯表單與即時「測試連線」按鈕）。
  - 依所選 `kind` 動態切換表單欄位：Google Gemini Transcribe 切換 AI Studio API Key vs Vertex AI（Project ID、Location 下拉／輸入、認證模式、Verbatim／Smart 模式）；OpenAI 相容切換 Base URL、Model 名稱、API Key 環境變數／機密輸入、位置覆寫（本機／雲端）、整場分片大小與是否支援單字時間戳。
  - 支援查看金鑰已設定／未設定狀態與遮罩預覽，嚴禁明文回填舊金鑰。
- **解除寫死引擎清單並支援「自由替換／混搭 1～N 個轉錄模型」**：
  - 建立共用的動態 ASR 引擎清單與能力元件，從 `/api/v1/settings/asr` 取得「內建本機 3 引擎 ＋ 已設定的雲端 ASR 設定檔」，並為每個選項清楚標示 `本機`／`雲端` 徽章與能力標記（是否支援單字時間戳記）。
  - 同步升級**流程設定頁**、**新建任務頁**、**重跑對話框（從錄音完整重跑）**與**一鍵首頁**：
    - 使用者可勾選／對調任意本機與雲端引擎（例如保留 `breeze` + 換兩個雲端模型，或 3 個全換成雲端模型）。
    - 「Timing Engine」下拉選單動態連動目前勾選的引擎列表；若選到 `supports_word_timestamps === false` 的引擎，於下方呈現柔和提示「此模型未提供單字級時間戳記，字幕將自動改用段落比例時間分配」。
    - 「各引擎個別語言覆寫」區塊動態依目前選用／已知引擎列出，雲端引擎與 `breeze` / `qwen3` 一樣皆支援指定語言或 `auto`（自動偵測）。
    - 啟用 `local-only`（含一鍵首頁「僅限本機」切換）時，雲端 ASR 選項立即標示受限／禁用或顯示阻擋警告並防止送出。

---

## Testing Decisions

秉持僅測試系統外部行為而非內部實作細節的原則，規劃兩層核心整合測試邊界：

1. **後端引擎與整場映射整合邊界**：
   - 在雲端 SDK／HTTP transport 邊界註入替身（`GeminiTranscribeEngine` 的假 client／handler、`OpenAiAudioCompatEngine` 的 `httpx.MockTransport`），真實跑完設定載入、領域詞庫熱詞編譯（`custom_vocabulary` / `prompt`）、整場 16 kHz WAV（含超大檔自動分段）轉錄、單字時間戳切回 `Segment`、OpenCC 繁體化與 `timing.py` 對齊／比例投影；同時驗證本機＋雲端混搭執行時不會將任何金鑰寫入暫存檔，單引擎失敗僅標記該引擎錯誤不中斷整體流程。
   - **既有測試參考**：`tests/test_ensemble.py`、`tests/test_timing.py`、`tests/test_ticket16_mac_engines.py`。
2. **後端 HTTP API 與契約整合邊界（`FastAPI TestClient` + `create_app`）**：
   - 沿用隔離的 `config.toml`、`secrets.toml`、`jobs.db`、`glossary.db` 與 injectable `mac_env_check_fn` / `transcribe_fn` / ASR 連線測試替身，完整驗證 `/api/v1/settings/asr`（含遮罩與 `0600` 寫入）及 `/test`、`/api/v1/settings/pipeline`、`POST /api/v1/recordings`、`POST /api/v1/jobs/{id}/rerun`（含 `engines` 混搭、`engine_languages` 動態鍵、`local-only` 拒絕雲端 ASR、按需環境檢查）與 `test_review_api_v2_contract.py`。
3. **前端跨頁整合邊界（Vitest + React Testing Library + MSW）**：
   - 於現有設定頁、新建任務頁、重跑對話框與一鍵首頁測試套件中，透過 MSW mock 完整驗證新增／編輯／測試雲端 ASR 設定檔、將 3 引擎之一或全部替換為雲端 ASR、切換各引擎語言、選取無單字時間之 Timing Engine 顯示比例分配提示、`local-only` 阻擋雲端 ASR 送出，以及 `schema-sync.test.ts` 與 `tsc --noEmit && vite build`。

---

## Out of Scope

- 不實作即時串流麥克風語音辨識（例如 WebSocket `gemini-transcribe-live-1` Live API）。
- 不實作第三方雲端說話者辨識（Diarization）取代本機 `nemotron3`／`pyannote-community-1`；雲端 ASR 僅負責語音轉文字（`AsrEngine`），錄音仍於本機切段或提供整場音檔。
- 不實作自動化雲端帳單／用量額度追蹤儀表板（僅於引擎比對報告呈現耗時與模型資訊）。
- 不在「從融合重跑（`from_fusion`）」階段新增轉錄引擎（因為該階段重用既有原始轉錄結果，僅「從錄音完整重跑（`from_audio`）」可更換轉錄引擎）。

---

## Further Notes

- 實作 Google Gemini Transcribe 與 OpenAI 相容端點時，重型第三方套件（如 `google-genai`）必須延遲至引擎實際 `load()` 或連線測試時才匯入，確保未安裝雲端套件的非雲端環境與現有單元測試維持零影響且可乾淨 import。
- `pyproject.toml` 建議新增適當的選填 extras（如 `cloud-asr` 或納入對應執行依賴說明），並在文件說明 AI Studio API Key 與 Vertex AI ADC 之設定方式。
- 全程遵守 ADR 0001 / 0002：只有使用者主動選用標記為 `cloud` 的引擎且處於 `allow-cloud` 模式時，音訊與領域標準詞才會傳送至該雲端供應商。
