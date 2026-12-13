# 說話者辨識開關與工作台錄音建單規格書

## Problem Statement

許多實際轉錄情境（例如單人演講、教育訓練課程、個人語音備忘，或僅需快速取得完整文字而不需區分誰在說話的會議）並不需要執行說話者辨識。然而目前網頁前端無論在一鍵首頁或工作台都沒有關閉說話者辨識的開關：

1. **一鍵首頁無法針對單批上傳關閉說話者辨識**：每次上傳錄音（Recording）都強制載入並執行說話者辨識模型，既增加等待時間與記憶體佔用，也讓單人錄音的逐字稿（Transcript）與字幕條（Cue）每段都出現多餘的 `[SPEAKER_00]` 說話者標籤（Speaker Label）。
2. **工作台流程設定與系統狀態存在缺口**：流程設定頁僅提供寫死的模型下拉選單（且誤列舊名稱 `pyannote-3.1`，與實際登錄的 `pyannote-community-1` 不符），無法停用說話者辨識；若使用者手動在設定檔將 `diarization` 設為 `"none"`，系統狀態端點會誤判為套件無法匯入而亮紅燈鎖住上傳。
3. **工作台新建任務不支援直接上傳錄音**：進階使用者若想針對單筆錄音自訂引擎組合（Ensemble）、並行數或單筆開關說話者辨識與指定後端模型，無法在工作台「新建任務」完成，因為該頁目前只接受已切分完成的 `raw_asr.json`。

## Solution

打通從後端、CLI 到一鍵層與工作台的完整「說話者辨識開關」體驗，並將工作台「新建任務」擴充為支援直接上傳錄音：

- **一鍵首頁單批開關**：選入錄音後，於待處理清單下方、「開始處理」按鈕旁提供整批共用的「辨識不同說話者」勾選框；預設跟隨流程設定，切換僅套用於當次上傳批次而不改寫全域設定檔（若全域為停用而當次臨時勾選啟用，自動採用預設 `nemotron3`）。
- **工作台流程設定與系統狀態**：流程設定提供「啟用說話者辨識」勾選框搭配正確的後端選單（`nemotron3`、`pyannote-community-1`），取消勾選時停用選單並儲存為 `"none"`；系統狀態在 `"none"` 時顯示「已停用（靜音切分）」且不亮紅燈，同時補齊 `pyannote-community-1` 的健康檢查。
- **工作台新建任務雙模式**：頂部提供「上傳錄音檔（預設）｜匯入 raw_asr.json」模式切換（拖放檔案時自動切換至對應模式）；錄音模式完整開放會議名稱、引擎組合多選、並行數、說話者辨識開關與後端選單（關閉時自動隱藏說話者顯示名稱對應區塊），以及原有的計時引擎（Timing Engine）、語言、領域、LLM 服務（Provider）與輸出選項。
- **關閉說話者辨識時的純淨輸出與介面一致性**：當任務停用說話者辨識（`diarization = "none"`）時，Web 與 CLI 統一跳過說話者辨識階段改依靜音切分段落（Segment）；處理進度略過「說話者辨識」步驟；匯出的逐字稿與字幕完全省略說話者標籤（僅保留時間戳記與文字，且相容後續定稿重匯出與軌道 B 詞庫回寫）；一鍵結果頁隱藏「說話者命名」卡片並將逐字稿擴展為單欄全寬；工作台逐段審閱頁隱藏段落上的 `SPEAKER_00` 標籤。

## User Stories

1. As an 一鍵介面使用者, I want 在選取一或多個錄音檔後於「開始處理」按鈕旁看到整批共用的「辨識不同說話者」勾選框, so that 我能在送出前決定這批錄音是否需要區分說話者。
2. As an 一鍵介面使用者, I want 「辨識不同說話者」勾選框的初始狀態自動跟隨工作台流程設定目前的預設值, so that 我平常不必每次重複調整開關。
3. As an 一鍵介面使用者, I want 在一鍵首頁切換「辨識不同說話者」時只影響當次上傳批次而不改動全域流程設定檔, so that 單次上傳單人演講不會意外把之後的一般多人會議也改成不辨識說話者。
4. As an 一鍵介面使用者, I want 當全域流程設定已停用說話者辨識、但我在一鍵首頁臨時勾選「辨識不同說話者」時，系統自動以預設的 `nemotron3` 執行當次任務, so that 我不必先去工作台改設定就能臨時處理一場多人會議。
5. As an 一鍵介面使用者, I want 停用說話者辨識的任務在處理中頁面的步驟條自動略過「說話者辨識」步驟, so that 畫面進度真實反映實際執行的流程階段。
6. As an 一鍵介面使用者, I want 停用說話者辨識的任務完成後，在結果頁隱藏右側「說話者命名」卡片並讓逐字稿與字幕區塊擴展為單欄全寬、段落只顯示時間不顯示說話者標籤, so that 閱讀單人演講或課程內容時版面乾淨無干擾。
7. As an 工作台進階使用者, I want 在流程設定頁透過「啟用說話者辨識」勾選框開關全域預設，並在啟用時從正確的後端清單（`nemotron3`、`pyannote-community-1`）挑選模型、取消勾選時停用選單並存為 `"none"`, so that 我能直覺管理全域說話者辨識策略而不會選到無效的模型名稱。
8. As an 系統操作者, I want 當流程設定將說話者辨識設為停用（`"none"`）時，系統狀態頁顯示「已停用（靜音切分）」且整體就緒燈號不因此變紅, so that 停用說話者辨識後仍可正常上傳錄音。
9. As an 系統操作者, I want 當流程設定選用 `pyannote-community-1` 時，系統狀態頁能正確檢查其執行期套件可匯入性與本機模型快取狀態, so that 我在啟動轉錄前就能發現環境缺漏。
10. As an 工作台進階使用者, I want 在「新建任務」頁頂部切換「上傳錄音檔（預設）」與「匯入 raw_asr.json」兩種模式，且拖入音訊檔或 JSON 檔時自動切換至對應模式, so that 我能從同一個工作台建單入口處理原始錄音與既有轉錄中繼檔。
11. As an 工作台進階使用者, I want 在新建任務的「上傳錄音檔」模式中自訂會議名稱、啟用的引擎組合、並行數、計時引擎、說話者辨識開關與後端模型，以及語言、領域、LLM 服務與輸出開關, so that 我能針對單場錄音微調完整管線參數而不必修改全域設定。
12. As an 工作台進階使用者, I want 在新建任務的「上傳錄音檔」模式取消勾選「啟用說話者辨識」時自動隱藏「說話者對應（Display Name）」輸入區塊, so that 介面不會出現無效的說話者命名欄位。
13. As an 工作台進階使用者, I want 當系統狀態為紅燈（例如非 Apple Silicon 環境或缺少必要語音辨識套件）時，新建任務的「上傳錄音檔」模式清楚顯示未就緒原因並停用送出，但切換到「匯入 raw_asr.json」模式仍可正常建單, so that 跨平台匯入審閱流程不受本機轉錄環境限制。
14. As an 工作台進階使用者, I want 在逐段審閱頁檢視停用說話者辨識的任務時，左側段落清單與中央編輯區隱藏 `SPEAKER_00` 標籤、僅顯示段落編號與起訖時間, so that 校對用詞時不被無意義的匿名代號干擾。
15. As an 使用者, I want 停用說話者辨識所產出的字幕（`.srt`）與逐字稿（`_transcript.md`）完全省略 `[SPEAKER_00]` 說話者標籤（僅保留時間戳記與文字），且在工作台送出人工審閱定稿重新匯出後依然維持無說話者標籤格式, so that 下載分發的檔案從頭到尾保持一致的純淨格式。
16. As an CLI 使用者, I want 執行 `--diarization none`（或匯入 `diarization_backend` 為 `"none"` 的中繼檔）時產出與網頁一致的無說話者標籤字幕與逐字稿，且後續對該逐字稿執行 `meeting learn` 仍能正確解析段落並回寫詞庫, so that CLI 與網頁產物格式及軌道 B 學習能力完全互通。
17. As an 使用者, I want 對停用說話者辨識的任務點選「以相同參數重跑」時保留停用說話者辨識的設定，且若外部直接呼叫說話者改名 API 則收到明確的 `409 Conflict` 拒絕回應, so that 重跑行為可預期且不會產生不一致的說話者狀態。

## Implementation Decisions

### 1. 設定模型與有效說話者辨識後端

- 全域流程設定（`[pipeline].diarization`）維持既有字串型別，不變更設定檔結構；合法的本機／停用選項為 `"nemotron3"`（預設）、`"pyannote-community-1"` 與 `"none"`（停用說話者辨識，改依靜音切分），同時相容既有雲端／Colab 後端名稱（`"nemotron3-cuda"`、`"pyannote-community-1-cuda"`）；寫入未知名稱時回傳 `400 Bad Request`。
- 系統狀態檢查補齊各說話者辨識後端對應：
  - `"none"`：視為使用者明確停用，回報可匯入且已快取（或標示已停用），不觸發紅燈或黃燈警告。
  - `"nemotron3"`：沿用既有 `transformers` 套件與模型快取檢查。
  - `"pyannote-community-1"`：檢查 `pyannote.audio` 套件可匯入性與 `pyannote/speaker-diarization-community-1` 模型快取。

### 2. 錄音建單 API 擴充與任務中繼資料

- 擴充錄音上傳端點（`POST /api/v1/recordings`）接受選填表單欄位，使一鍵首頁與工作台新建任務共用同一端點：
  - `diarization`: 字串或省略（省略時沿用 `[pipeline].diarization`，最終預設 `"nemotron3"`；傳入不支援的後端名稱回 `400`）。
  - `engines`: 逗號分隔的引擎名稱字串或省略（省略時沿用 `[pipeline].engines`；指定時去除空白與重複，須至少含一個合法本機引擎，否則回 `400`）。
  - `timing_engine`: 字串或省略（省略時若 `[pipeline].timing_engine` 在本次有效引擎組合內則沿用，否則取有效引擎組合第一個；明確指定但不在本次有效引擎組合內時回 `400`）。
  - `engine_concurrency`: 正整數或省略（`<= 0` 回 `400`）。
- 當有效 `diarization == "none"` 時，自動忽略 `speakers` 參數（不寫入顯示名稱對應）。
- 匯入 `raw_asr.json` 建單（`POST /api/v1/jobs`）時，亦將 `raw_asr.diarization_backend` 寫入任務的 `request_params["diarization"]`；並在任務查詢模型（`JobOut`）提供布林衍生欄位 `diarization_enabled`（當任務已知 `diarization == "none"` 時為 `false`，其餘預設 `true`），以及在逐段資料回應（`JobSegmentsResponse`）提供 `diarization_backend` 字串，讓前端各頁面無須猜測。
- 說話者改名端點（`PUT /api/v1/jobs/{job_id}/speakers`）若遇到該任務停用說話者辨識（`request_params.diarization == "none"` 或 `raw_asr.diarization_backend == "none"`），同步回傳 `409 Conflict` 並說明此任務已停用說話者辨識。

### 3. 轉錄階段回報、無說話者匯出與詞庫學習相容

- 多引擎轉錄流程在 `diarization` 後端名稱為 `"none"` 時，不發送 `"diarizing"` 階段進度回報，音訊正規化後直接依靜音切分段落並進入 `"transcribing"` 階段。
- 字幕與逐字稿匯出器新增 `include_speakers: bool = True` 選項：
  - `include_speakers = True`（預設）：維持現有格式不變。
  - `include_speakers = False`：
    - 字幕條第一行不加 `[說話者] ` 前綴，僅輸出時間軸與字幕文字。
    - 逐字稿段落標題僅輸出時間區間 `**[HH:MM:SS,mmm - HH:MM:SS,mmm]**`（省略後方的 ` [說話者]`），連續字幕條仍依既有 `max_paragraph_sec`（60 秒）上限合併分段，首行 `<!-- meeting-job: ... -->` 注釋維持不變。
- 初次匯出、人工定稿重新匯出（`PUT /api/v1/jobs/{job_id}/final`）以及 CLI（`meeting transcribe --diarization none`、`meeting import-raw`）統一以 `raw_asr.diarization_backend != "none"` 決定 `include_speakers`，確保任何路徑皆不會在定稿後把 `[SPEAKER_00]` 加回檔案。
- 軌道 B 逐字稿段落解析器放寬標題匹配規則，同時接受帶說話者與不帶說話者的時間標題行，確保 `meeting learn` 對停用說話者辨識的逐字稿完全相容。

### 4. 一鍵層介面互動（首頁、處理中、結果頁）

- **一鍵首頁（`/`）**：
  - 選入至少一個待上傳錄音檔後，於待處理清單下方、「開始處理」按鈕左側顯示整批共用的「辨識不同說話者」勾選框。
  - 在使用者尚未手動切換前，勾選狀態隨流程設定查詢結果同步（`effective_diarization !== "none"` 為勾選，`=== "none"` 為未勾選）。
  - 送出時：若使用者未手動切換則不額外傳送 `diarization` 表單欄位（交由後端沿用流程設定）；若手動取消勾選則傳送 `diarization="none"`；若手動勾選則傳送流程設定目前非 `"none"` 的後端名稱（若流程設定目前為 `"none"` 則傳送 `"nemotron3"`）。上傳完成清空佇列後重置手動切換狀態。
- **處理中畫面（`/m/:id`）**：
  - 當 `job.diarization_enabled === false` 時，進度步驟條從五步縮減為四步（移除「說話者辨識」步驟），進度百分比亦依四步重新計算。
- **結果頁（`/m/:id`）**：
  - 前端逐字稿區塊解析器同時支援 `**[起訖時間] [說話者]**` 與 `**[起訖時間]**` 兩種標題。
  - 當 `job.diarization_enabled === false`（或逐字稿所有段落均無說話者且無任何說話者標籤）時：隱藏右側「說話者命名」卡片，下半部改為單欄全寬呈現逐字稿與字幕分頁，且逐字稿每段標題列只渲染開始時間、不渲染空的說話者標籤。

### 5. 工作台介面互動（流程設定、系統狀態、新建任務、任務詳情與逐段審閱）

- **流程設定（`/studio/settings/pipeline`）**：
  - 將原本單一 `diarization` 下拉選單改為「啟用說話者辨識」勾選框＋「說話者辨識後端」下拉選單（選項改為 `nemotron3` 與 `pyannote-community-1`；若設定檔原本存有其他自訂字串亦保留顯示以免吃掉設定）。
  - 取消勾選時停用後端下拉選單，儲存時送出 `diarization: "none"`；重新勾選時恢復先前選取的非 `"none"` 後端（若原為 `"none"` 則預設選回 `"nemotron3"`）。
- **系統狀態（`/studio/system`）**：
  - 說話者辨識卡片在 `data.diarization.name === "none"` 時，名稱顯示 `none`，狀態文字以中性色顯示「已停用（靜音切分）」。
- **新建任務（`/studio/jobs/new`）**：
  - 頂部新增模式切換分段按鈕：「上傳錄音檔」（預設）與「匯入 raw_asr.json」。若使用者在任一模式下拖入或選取 `.m4a`／`.mp3`／`.mp4`／`.wav` 音訊檔，自動切至「上傳錄音檔」並載入該檔案；若拖入或選取 `.json` 檔，自動切至「匯入 raw_asr.json」並解析預覽。
  - 「上傳錄音檔」模式：
    - 查詢系統狀態；若 `ready === "red"`，顯示未就緒原因警告橫幅並停用建立按鈕（切回「匯入 raw_asr.json」模式時不阻擋）。
    - 左欄提供單檔音訊拖放／選取（顯示檔名、檔案大小與偵測到的音訊長度）、選填「會議名稱」（預設帶入去副檔名檔名），以及當「啟用說話者辨識」為勾選時才顯示的「說話者對應（Display Name）」文字輸入。
    - 右欄管線區提供（預設皆同步自流程設定）：啟用的 ASR 引擎多選（至少勾選一個；計時引擎選單僅允許從已勾選引擎中挑選，取消勾選目前計時引擎時自動切至剩餘第一個引擎）、計時引擎、並行數、「啟用說話者辨識」勾選框＋後端下拉選單（`nemotron3`／`pyannote-community-1`）、語言、領域，以及原有的 LLM 服務指派、輸出與僅限本機開關。
    - 送出時組裝 `FormData` 呼叫 `POST /api/v1/recordings`，成功後導向 `/studio/jobs/:id`。
  - 「匯入 raw_asr.json」模式：維持既有行為不變（若匯入的 `raw_asr.json` 本身 `diarization_backend === "none"`，亦隱藏說話者對應區塊並提示此檔案未含說話者辨識）。
- **任務詳情與逐段審閱（`/studio/jobs/:id`、`/studio/jobs/:id/review`）**：
  - 任務詳情頁在 `job.diarization_enabled === false` 時，「說話者」資訊列顯示「已停用（靜音切分）」。
  - 逐段審閱頁在 `segmentsQuery.data.diarization_backend === "none"` 或 `job.diarization_enabled === false` 時，左側段落清單與中央段落編輯器標題列均隱藏說話者徽章，僅顯示段落編號與時間區間。

### 6. OpenAPI 契約與前端型別同步

- 同步更新靜態 OpenAPI 契約檔與前端自動產生的 TypeScript 型別檔。

## Testing Decisions

### 好測試的原則

- 只測試外部可觀察行為（HTTP 請求與回應、寫入磁碟的字幕與逐字稿格式、CLI 退出碼與學習結果、使用者在畫面上看到與操作的元件及送出的請求欄位），不耦合內部輔助函式細節。
- 完全沿用專案既有的四道測試接縫，不在正式程式碼新增測試專用參數。

### 受測模組與測試接縫

1. **HTTP 審閱 API 與重匯出整合測試**
   - 接縫：既有應用程式工廠（注入 `transcribe_fn`、`ffprobe_fn`、`mac_env_check_fn`、`job_executor`、暫存設定檔與 SQLite）搭配 FastAPI `TestClient`。
   - 驗證項目：
     - `POST /api/v1/recordings` 覆寫 `diarization="none"`、`engines`、`timing_engine`、`engine_concurrency`（含非法引擎、`timing_engine` 不在 `engines` 中、未知 `diarization` 回 `400`），驗證傳給 `transcribe_fn` 的實際參數、`JobOut.diarization_enabled` 為 `false`、產出的 `.srt` 與 `_transcript.md` 無任何 `[SPEAKER_` 字串。
     - 對 `diarization="none"` 的任務執行 `PUT /api/v1/jobs/{job_id}/final` 定稿後，重新匯出的 `.srt` 與 `_transcript.md` 依然維持無說話者標籤格式；呼叫 `PUT /api/v1/jobs/{job_id}/speakers` 回傳 `409`；`GET /api/v1/jobs/{job_id}/segments` 回傳 `diarization_backend="none"`。
     - `GET /api/v1/system/status` 在 `[pipeline].diarization = "none"` 時 `ready` 不因說話者辨識變紅；選 `pyannote-community-1` 時正確執行套件與快取檢查；`PUT /api/v1/settings/pipeline` 拒絕未知 `diarization` 字串並接受 `"none"`／`"nemotron3"`／`"pyannote-community-1"`。
   - 先例：既有錄音上傳測試、系統狀態測試、說話者改名測試與定稿重匯出測試。

2. **轉錄核心、匯出器與 CLI 學習整合測試**
   - 接縫：真實合成短 WAV 搭配內建 `_NoneBackend` 執行 `run_transcription`，以及 CLI `meeting import-raw` 與 `meeting learn`。
   - 驗證項目：`backend="none"` 時進度回呼不包含 `"diarizing"`；匯出無說話者標籤的 `.srt` 與 `_transcript.md`；修改該無說話者標籤的 `_transcript.md` 後執行 `meeting learn`，能正確解析段落並將新誤聽別名（Alias）回寫至詞庫。
   - 先例：既有 CLI 轉錄測試、匯出器測試與詞庫學習測試。

3. **OpenAPI 契約同步測試**
   - 驗證新增的表單參數、`JobOut.diarization_enabled` 與 `JobSegmentsResponse.diarization_backend` 皆與靜態契約檔及前端型別完全同步。

4. **網頁前端整合測試（一鍵層與工作台）**
   - 接縫：整頁路由渲染搭配 MSW HTTP 攔截。
   - 驗證項目：
     - 一鍵首頁：勾選框跟隨流程設定預設、取消勾選送出 `diarization=none`、全域為 `none` 時臨時勾選送出 `diarization=nemotron3`、未動開關時不送出覆寫欄位。
     - 一鍵處理中與結果頁：`diarization_enabled=false` 時進度條為四步驟（無「說話者辨識」）；結果頁無「說話者命名」卡片且無說話者標題的逐字稿正常分段渲染。
     - 工作台流程設定與系統狀態：勾選框切換停用下拉選單並送出 `diarization: "none"`，選單顯示 `pyannote-community-1`；系統狀態顯示「已停用（靜音切分）」。
     - 工作台新建任務與逐段審閱：預設為「上傳錄音檔」模式、拖入 `.json`／`.m4a` 自動切換模式、取消勾選說話者辨識隱藏說話者對應、取消勾選計時引擎時自動連動、紅燈僅阻擋錄音模式並送出正確 `FormData` 至 `POST /api/v1/recordings`；逐段審閱頁在 `diarization_backend="none"` 時不渲染 `SPEAKER_00`。

## Out of Scope

- 已完成轉錄任務事後「補跑說話者辨識」或將已有說話者標籤的任務事後「一鍵剝除說話者標籤」。
- 一鍵首頁同一批多檔上傳中針對個別檔案分別設定不同的說話者辨識開關（一鍵首頁採整批共用；單檔細部控制於工作台新建任務進行）。
- 工作台新建任務一次多檔批次上傳錄音（多檔批次上傳由一鍵首頁負責，工作台新建任務維持單檔精細設定）。
- 針對說話者辨識新增人數上限／指定人數（`num_speakers`）的網頁欄位。

## Further Notes

- 舊版單引擎相容入口（`meeting_pipeline.py`）不在本次變更範圍內；本次對齊範圍涵蓋多引擎主流程（`meeting transcribe`、`meeting import-raw`、`meeting learn` 與 `meeting serve` 網頁前後端）。
- 既有歷史任務（`request_params` 未含 `diarization` 鍵者）預設 `diarization_enabled = true`，行為與外觀完全向下相容。
