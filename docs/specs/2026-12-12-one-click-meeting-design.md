# 一鍵生成會議記錄規格書

> Labels: `ready-for-agent`
>
> 定案方式：2026-12-12 grilling 訪談（Q24–Q39）。
> 補充並部分修訂 `docs/specs/2026-12-12-review-frontend-design.md`（以下簡稱「審閱前端規格」）。

## Problem Statement

資料庫與詞庫建立完成後，一般使用者只需要「錄音 → 逐字稿 + 會議記錄」，不會用到審閱、詞庫、量測這些維護功能。但目前：

1. HTTP API 只收 `raw_asr.json`，不收錄音。網頁上無法從錄音開始處理。
2. 實際的預設流程（三個 ASR 引擎 → Nemotron 說話者辨識 → Qwen4 融合校正 → Qwen4 會議總結）只存在於使用者每次手打的 CLI 參數裡（`--correction-llm local:…gguf`），沒有設定檔可以保存，前端也看不到。
3. `local:<gguf>` Provider 每次執行都會冷啟動 llama-server（34 GB 模型要載入數分鐘），用完就關掉。連續處理多場會議時，每場都要重新冷啟動。
4. 任務只有 queued、running、done 三種狀態，無法讓使用者知道 10–30 分鐘的處理卡在哪個階段。

## Solution

同一個網頁 app 分成兩層：

- **一鍵層**（首頁 `/`）：拖入錄音 → 階段進度 → 結果（會議總結、逐字稿、下載、說話者命名）。沒有任何處理選項。
- **工作台**（`/studio/…`）：審閱前端規格裡的 9 頁，再加上「流程設定」與「系統狀態」兩頁。右上角「工作台」按鈕進入，不做權限區分（是藏起來，不是鎖起來）。

一鍵層的所有參數都來自工作台裡的**流程設定**（`[pipeline]`）。CLI 的 `meeting transcribe` 不帶參數時也使用同一份設定。

## 使用者情境

- 維護者（使用者本人）在工作台設定好流程，例如三引擎、Nemotron、Qwen4、資安領域、docx、僅限本機。
- 一般使用者打開首頁 → 拖入一個或多個錄音（可選填會議名稱）→ 放著不管 → 收到系統通知 → 讀會議總結、改說話者名稱、下載 docx。
- 需要校對用詞時，從結果頁的連結進入工作台逐段審閱。

## Implementation Decisions

### 1. 流程設定 `[pipeline]`（ticket 39）

```toml
privacy = "local-only"

[pipeline]
engines = ["cohere", "breeze", "qwen3"]
timing_engine = "cohere"
diarization = "nemotron3"
engine_concurrency = 3
language = "zh"
domain = "資安"
correction_llm = "profile:qwen4"
summary_llm = "profile:qwen4"
no_summary = false
no_correction = false
docx = true
```

- `pipeline.config` 解析 `[pipeline]` 段落，未設定的鍵沿用目前的 CLI 預設值。
- 優先序：CLI 旗標或 API 表單 → `[pipeline]` → 頂層 `llm`、`correction_llm`、`summary_llm` → 內建預設值。
- `meeting transcribe AUDIO` 不帶其他參數時，結果與目前帶完整參數執行相同。
- API：`GET/PUT /api/v1/settings/pipeline`，沿用 ticket 28 的原子寫入、保留其他設定、無法解析時回 409 不覆寫，以及 local-only 下拒絕雲端連線的規則。

### 2. 常駐的 llama-server Provider（ticket 40）

連線設定檔新增 `kind = "llama-server"`：

```toml
[providers.qwen4]
kind = "llama-server"
model_path = "/Users/…/Qwen4-35B-A3B-UD-Q4_K_XL-00001-of-00002.gguf"
correction_thinking = false   # 預設沿用 ticket 26：校正關閉思考
summary_thinking = true       # 預設沿用 ticket 26：總結開啟思考
idle_timeout_min = 10         # 閒置多久後自動關閉；可在工作台設定
extra_args = []               # 選填，傳給 llama-server 的額外參數
```

- locality 固定為 `local`。
- **常駐行為（只在 `meeting serve` 內）**：同一個 `model_path` 共用一個 llama-server 程序。第一次需要時啟動；最後一次呼叫結束後開始倒數 `idle_timeout_min`，期間沒有新的呼叫才關閉；服務關閉時一併停止。思考模式是每次請求的參數，不同用途可以共用同一個程序。
- **CLI 單次執行**的行為不變：用完即關（等同 `local:` 的現有行為）。
- 下一個任務進入 ASR 階段時**不卸載**常駐的 llama-server（128 GB 統一記憶體足夠）。
- 狀態查詢：`stopped | loading | ready | busy | idle`（idle 時附剩餘倒數秒數）、model 名稱、port、程序 RSS 記憶體、載入開始時間。這些資料提供給 ticket 44 的系統狀態，也顯示在 LLM 設定頁。
- 設定 API（ticket 28）支援這個 kind 的讀寫。`POST /settings/llm/test` 對這個 kind 執行「啟動或使用現有程序並送出一次極短的請求」。
- `local:<path>` 規格字串繼續支援，行為不變。

### 3. 音訊上傳建任務（ticket 41）

- `POST /api/v1/recordings`（multipart：`audio`、選填 `title`）→ 202 `{job_id, job_status: "queued"}`。
- 以串流寫入任務目錄（`<jobs_base_dir>/<job_id>/audio.<ext>`），不設大小上限；寫入前檢查剩餘磁碟空間（不足時回 507）。
- 寫完後立即用 `ffprobe` 檢查：無法解碼時同步回 400，刪除檔案，也不建立任務。可以解碼時記錄 `audio_duration_sec`。
- 處理參數全部取自 `[pipeline]`，`request_params` 保存當下展開後的值（不含金鑰），供 rerun 使用。
- worker 依序執行 `run_transcription`（產出 raw_asr.json）→ `run_import_raw`，沿用 ticket 30 的單一 worker 佇列。
- 任務新增欄位 `title`、`audio_path`、`audio_duration_sec`、`kind`（`recording` 或 `raw_asr`）。
- **錄音預設保留**。新增 `DELETE /api/v1/jobs/{id}/audio`，只刪錄音，產物保留；在工作台任務詳情頁提供「清除錄音」。
- 環境不支援時（非 macOS，或缺少 mac extras）回 503，並說明缺少哪些元件。

### 4. 階段與進度（ticket 42）

- 任務新增 `stage`（`transcribing | diarizing | correcting | summarizing | exporting`）、`stage_progress`（`{done, total}` 或 null）、`stage_started_at`，以及 `llm_loading: bool`（llama-server 冷啟動中）。
- `run_transcription` 與 `run_import_raw` 接受選填的 `progress` callback（CLI 傳 None 時行為不變；CLI 的 stderr 進度訊息維持不變）。融合校正以批次為單位回報 `done/total`。
- 由 `GET /jobs/{id}` 回傳，前端每 2 秒輪詢。

### 5. 說話者重新命名與重新匯出（ticket 43）

- `PUT /api/v1/jobs/{id}/speakers`，body 為 `{"SPEAKER_00": "王經理", …}` → 重新匯出逐字稿、字幕，以及原本有產出的 docx。**不重跑** ASR 或 LLM，也不重新產生會議總結。
- 文字來源：任務為 `human_reviewed` 時使用**人工定稿版**，否則使用 LLM 校正版。
- **「絕不覆寫輸出」的例外只適用於 API 任務目錄**（`jobs_base_dir` 底下）：以暫存檔加 `os.replace` 原子覆寫，覆寫前把舊檔改名為 `<name>.prev`（只保留一份）。CLI 輸出目錄的規則不變。
- 同時更新 `request_params.speakers`，讓 ticket 29 的 `display_name` 也一起更新。
- 會議總結中提到的說話者名稱**不自動替換**，結果頁提示「總結內容不會隨改名更新」。

### 6. 系統狀態（ticket 44）

`GET /api/v1/system/status` →
- `ready: green | yellow | red`，加上原因清單（green＝可以開始；yellow＝模型載入中或有任務排隊；red＝某個必要元件不可用）
- `platform`（是否為 macOS，mac extras 是否已安裝）
- `engines[]`：cohere、breeze、qwen3 是否可匯入、模型是否已在本機快取
- `diarization`：nemotron3 狀態
- `llm[]`：`[pipeline]` 引用的各 Provider；llama-server 類型附 ticket 40 的狀態
- `glossary`：連線是否正常、領域、詞數
- `queue`：排隊數、執行中的 job_id
- `disk`：任務目錄所在磁碟的剩餘空間
- `memory`：系統總記憶體與目前使用量

所有檢查都必須便宜（不載入模型），結果快取 5 秒。

### 7. 前端

#### 7.1 路由調整（修訂審閱前端規格 B3）

| 路由 | 頁面 |
|---|---|
| `/` | 一鍵首頁 |
| `/m/:id` | 處理中與結果頁（依狀態切換） |
| `/studio` | 工作台儀表板（原 `/`） |
| `/studio/jobs`、`/studio/jobs/new`、`/studio/jobs/:id`、`/studio/jobs/:id/review`、`/studio/jobs/:id/eval` | 原任務相關頁 |
| `/studio/glossary`、`/studio/maintenance`、`/studio/settings/llm` | 原頁面 |
| `/studio/settings/pipeline` | **新：流程設定** |
| `/studio/system` | **新：系統狀態** |

工作台側欄頂端加上「← 回到一鍵首頁」。

#### 7.2 一鍵首頁 `/`

- 置中的大型拖放區，支援多檔，可點擊選檔。每個檔案旁有選填的會議名稱欄位，預設為檔名。
- 右上角是狀態燈（綠、黃、紅，滑過顯示原因，資料來自 ticket 44）和「工作台」按鈕。
- 下方是「最近的會議」：名稱、狀態（含階段）、錄音長度、建立時間。點擊進入 `/m/:id`。
- 狀態燈為紅色時停用拖放區，並顯示原因。

#### 7.3 處理中 `/m/:id`（queued、running）

- 步驟條：轉錄 → 說話者辨識 → 融合校正 → 會議總結 → 匯出。顯示目前階段的進度（例如「校正 12/40 批」）與已經過時間。
- `llm_loading` 時顯示「載入語言模型中（首次約 2–3 分鐘）」。
- queued 時顯示「排隊中，前面還有 N 個」。
- 分頁標題顯示進度（如「⏳ 42% 週會」）。完成或失敗時跳瀏覽器系統通知（第一次上傳時請求權限），標題改為「✅ 週會」或「❌ 週會」。
- failed 時顯示原因與「重試」按鈕（rerun）。

#### 7.4 結果 `/m/:id`（llm_done、human_reviewed）

- 上方是會議總結（渲染後的 Markdown）。下方分頁顯示「逐字稿」與「字幕」。
- 下載按鈕：docx、md、srt。
- **說話者命名**：列出 SPEAKER_00…，可編輯名稱；按「套用」會呼叫 ticket 43 的端點，並重新載入逐字稿。附註「總結內容不會隨改名更新」。
- 底部有不顯眼的連結：「需要校對用詞？在工作台逐段審閱」，指向 `/studio/jobs/:id/review`。

#### 7.5 工作台新頁

- **流程設定**：編輯 `[pipeline]` 的各欄位。LLM 欄位是下拉選單，列出連線設定檔並附本機／雲端徽章；local-only 時雲端選項呈灰色、不能選。
- **系統狀態**：以表格或卡片顯示 ticket 44 的完整內容。llama-server 卡片顯示狀態、倒數、記憶體，並提供「立即關閉」與「預先載入」按鈕。後端端點：`POST /api/v1/system/llm/{name}/stop` 與 `.../warmup`（ticket 44 一併實作）。
- **LLM 設定頁**（修訂審閱前端規格 B3 #9）：支援 `llama-server` kind，欄位為 model_path、兩個思考模式開關、**閒置逾時（分鐘）**、extra_args，並顯示即時狀態。

## Testing Decisions

- 沿用審閱前端規格的測試原則與 `create_app` 注入接縫。
- **ticket 40**：用假的 `llama-server` 執行檔（測試用小腳本，啟動一個回應 `/health` 與 `/v1/chat/completions` 的 HTTP server）驗證以下行為：共用程序、閒置倒數後關閉、倒數期間有新呼叫會重設倒數、服務關閉時停止程序、狀態流轉。時鐘可注入。
- **ticket 41**：測試用小型 wav fixture 加注入的假 transcribe 函式（不載入真的模型）。ffprobe 檢查以真實的 ffprobe 處理一個壞檔與一個好檔；環境沒有 ffprobe 時 skip。
- **ticket 43**：驗證覆寫前會產生 `.prev`、human_reviewed 時使用定稿文字、CLI 輸出目錄的規則不受影響。
- **前端**：一鍵首頁多檔上傳、狀態燈為紅色時停用拖放區、處理中頁的輪詢與階段顯示、通知（mock Notification）、說話者改名後重新載入。
- **E2E（ticket 38 擴充）**：新增一支一鍵流程的冒煙測試。用環境變數讓 `meeting serve` 使用假的 transcribe 函式（只在測試模式啟用）。

## Out of Scope

- 逐段音訊播放（錄音已保留，留待之後）
- 會議總結隨說話者改名重新產生
- 錄音自動清除策略（N 天後刪除）
- 帳號或權限區分

## Tickets

| # | 內容 | Blocked by |
|---|---|---|
| 39 | `[pipeline]` 流程設定，CLI 與 API 共用 | — |
| 40 | `llama-server` 常駐 Provider、閒置自動關閉、狀態 | 39 |
| 41 | 音訊上傳建任務（ffprobe 檢查、錄音保留與清除） | 39 |
| 42 | 任務階段與進度回報 | 41 |
| 43 | 說話者重新命名與重新匯出 | — |
| 44 | 系統狀態端點與 llama-server stop、warmup | 40、41 |
| 31 | （擴充）Stitch 補畫 5 個畫面並調整工作台導覽 | — |
| 32 | （修訂）骨架改為兩層路由 | 28–31、39–44 的契約 |
| 45 | 一鍵層：首頁、處理中、結果 | 32 |
| 46 | 工作台新頁：流程設定、系統狀態、LLM 設定頁支援 llama-server | 32 |
| 33–37 | 工作台原本各頁（不變） | 32 |
| 38 | （擴充）E2E 加入一鍵流程 | 33–37、45、46 |

實作順序：後端 39 → 40 → 41 → 42 → 43 → 44；前端 32 → **45** → 46 → 33–37 → 38。
