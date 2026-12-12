# 已完成任務單獨補產會議總結（On-Demand Summary）規格書

## Problem Statement

使用者透過網頁介面完成一場錄音（Recording）轉錄並取得逐字稿（Transcript）與字幕後，經常遇到「忘記先在流程設定取消勾選『不產總結』」的情況。由於 API 內建預設不自動產生會議總結（Summary），使用者在耗費數十分鐘完成轉錄與融合校正後，會看到結果頁顯示「此會議未產生總結」。

目前網頁介面沒有針對已完成任務單獨補產會議總結的入口：若點擊「以相同參數重跑」，系統不僅會重跑整段語音辨識，還會沿用原任務的 `no_summary = true` 參數，依然無法產出會議總結；使用者被迫切換到終端機手動執行 `meeting summarize`，還得自行留意本機常駐語言模型是否正佔用記憶體。

## Solution

為已完成的網頁任務新增「單獨補產會議總結」能力，直接以該任務現有的逐字稿（含使用者已套用的顯示名稱或人工審閱定稿內容）呼叫 LLM 服務（Provider）產生會議總結，無須重跑語音辨識與融合校正，並依兩個介面的使用對象提供對應體驗：

- **一鍵結果頁**：在「會議總結」卡片尚未有總結時，提供單一「產生會議總結」按鈕，點擊後直接依系統目前的流程／LLM 設定與隱私模式開始產生，不顯示模型技術細節。
- **工作台任務詳情頁**：在「會議總結」分頁尚未有總結時，提供「產生會議總結」按鈕，點擊後彈出對話框，讓進階使用者於當次指定要使用的總結 LLM 服務（預設帶入系統設定）及是否同時輸出 Word（`.docx`）。
- **不中斷閱讀與既有狀態**：補產請求排入後端既有的單一背景佇列、共用常駐本機模型，執行期間維持原任務狀態（已完成或已審閱），使用者可繼續閱讀逐字稿並在總結區塊即時看到排隊順位、模型載入與產生進度；完成後自動呈現總結，失敗時僅在總結區塊顯示錯誤與重試入口。

## User Stories

1. As an 一鍵介面使用者, I want 在已完成轉錄但尚未產生會議總結的會議結果頁上看到「產生會議總結」按鈕, so that 我不用重跑耗時的語音辨識或打開終端機就能補產會議總結。
2. As an 一鍵介面使用者, I want 點擊「產生會議總結」後立即依系統既有的流程與 LLM 設定開始產生且按鈕旁不顯示技術模型名稱, so that 我可以一鍵完成操作而不被模型名稱或設定術語干擾。
3. As an 一鍵介面使用者, I want 在系統為僅限本機模式（`local-only`）且尚未設定任何總結 LLM 服務時看到按鈕停用並附帶引導提示, so that 我知道需要先至工作台完成模型設定，不會點了之後才失敗。
4. As an 一鍵介面使用者, I want 當系統為允許雲端模式（`allow-cloud`）且未特別指定總結 LLM 服務時，點擊按鈕仍能沿用預設雲端服務產生會議總結, so that 符合機構預設上雲政策（ADR 0001）。
5. As an 一鍵介面使用者, I want 補產會議總結時自動遵循目前流程設定的 Word（`.docx`）輸出開關, so that 我的輸出格式習慣在自動與手動補產之間保持一致。
6. As an 一鍵介面使用者, I want 在點擊補產後畫面停留在會議結果頁、並在「會議總結」卡片內看到排隊順位、模型載入中與產生中狀態, so that 等待期間我仍可繼續瀏覽逐字稿與字幕。
7. As an 一鍵介面使用者, I want 在補產會議總結期間仍可重新整理或稍後再回到該頁面並看到即時進度, so that 不會因為關閉分頁或重新載入而遺失進度顯示。
8. As an 一鍵介面使用者, I want 補產完成後「會議總結」卡片自動載入並顯示渲染後的 Markdown 會議總結, so that 我不需要手動重新整理頁面。
9. As an 一鍵介面使用者, I want 若補產會議總結失敗，只在「會議總結」卡片內顯示失敗原因與「重試」按鈕，且既有的逐字稿、字幕與已審閱狀態完全不受影響, so that 失敗不會破壞我已經完成的轉錄與審閱成果。
10. As an 工作台進階使用者, I want 在任務詳情頁的「會議總結」分頁（當該任務尚未有總結時）看到「產生會議總結」按鈕, so that 我可以在檢查逐字稿或完成逐段審閱定稿後，再決定補產會議總結。
11. As an 工作台進階使用者, I want 點擊工作台的「產生會議總結」按鈕後跳出設定對話框，讓我挑選本次使用的總結 LLM 服務並預設帶入系統目前的設定, so that 我可以針對單一會議靈活切換不同模型。
12. As an 工作台進階使用者, I want 在工作台的對話框中看到與流程設定一致的本機／雲端徽章，且在僅限本機模式下雲端選項自動停用, so that 我不會誤把機密會議的逐字稿送往雲端服務（ADR 0002）。
13. As an 工作台進階使用者, I want 在工作台的對話框中勾選或取消「同時輸出 Word（`.docx`）」（預設帶入流程設定的 `docx` 開關）, so that 我可以視需要一併產出可供分發的總結 Word 檔。
14. As an 工作台進階使用者, I want 補產完成後任務詳情頁的「會議總結」分頁自動顯示總結內容，並啟用「複製內容」、「下載 summary」與（若有產出）「下載 總結 Word (.docx)」按鈕, so that 我能直接檢視與下載最終產物。
15. As an 工作台進階使用者, I want 若原任務在建單時已標記為僅限本機（`local_only`），即使系統全域切換為允許雲端，補產該任務的會議總結時仍強制以僅限本機模式驗證, so that 機密會議的逐字稿絕不會意外外流至雲端。
16. As an 使用者, I want 在該任務已經完成人工審閱定稿或已套用說話者顯示名稱（Display Name）後才補產會議總結，系統使用最新更新過的逐字稿作為輸入, so that 會議總結能直接反映修正後的專有名詞與真實說話者姓名。
17. As an 系統操作者, I want 補產會議總結任務排入與語音轉錄共用的單一背景佇列並共用常駐 `llama-server` 實例, so that Apple Silicon 本機記憶體不會因同時載入兩份大型語言模型而耗盡。
18. As an 系統操作者, I want 當補產任務在背景佇列排隊或執行中時，系統狀態頁與輪詢介面能反映佇列忙碌狀態與本機模型載入狀態, so that 我能掌握目前系統負載與預估等待時間。
19. As an 使用者, I want 已經產出會議總結的任務不再顯示補產按鈕，且後端拒絕重複觸發補產或對進行中／失敗任務觸發補產, so that 避免重複呼叫 LLM 浪費時間與資源。
20. As an 使用者, I want 針對透過 CLI 產生、檔案位於 API 任務輸出根目錄（`jobs_base_dir`）以外的舊任務，前端停用補產按鈕並清楚說明原因，且後端強制拒絕寫入外部目錄, so that 維持一致的 API 檔案寫入安全邊界、不意外動到外部 CLI 目錄。

## Implementation Decisions

### 1. API 契約與請求驗證

- 在 HTTP 審閱 API 新增非同步端點 `POST /api/v1/jobs/{job_id}/summarize`，接受選填的 JSON 請求體：
  - `summary_llm`: 字串或 `null`（省略或為空時，依序沿用 `[pipeline].summary_llm` → 頂層 `summary_llm` → 頂層 `llm`；允許雲端模式且皆未設定時退回雲端 `agy`）。
  - `docx`: 布林值或 `null`（省略時沿用 `[pipeline].docx`，最終預設為 `false`）。
- 進入佇列前同步執行以下檢查：
  - 任務不存在 → 回傳 `404`。
  - 任務狀態非已完成（非 `llm_done`／`human_reviewed`，含相容正規化後的舊 CLI `done`/`partial`）、找不到逐字稿檔案、該任務已存在會議總結檔案、該任務已有補產任務正在排隊或執行中、或逐字稿路徑解析後位於 `jobs_base_dir` 之外 → 一律回傳 `409 Conflict` 並附明確繁體中文原因。
  - 隱私模式判定：只要系統目前設定為 `local-only` **或** 該任務原建單參數的 `local_only` 為真，本次有效隱私模式即為 `local-only`。
  - 指定了無效／不存在的 LLM 服務規格、在有效 `local-only` 模式下選中雲端 LLM 服務、或在有效 `local-only` 模式下無任何已設定的本機 LLM 服務 → 回傳 `400 Bad Request`。
- 驗證通過後立即將補產任務排入背景佇列，回傳 `202 Accepted` 與 `{ job_id, summary_status: "queued" }`。

### 2. 任務查詢回應（`JobOut`）與記憶體內即時狀態追蹤

- **不變更資料庫 schema，也不變更 `job_status`**：補產任務的生命週期僅保存在服務記憶體內的執行期追蹤表（以 `job_id` 為鍵，搭配既有佇列鎖保護），服務重啟時自然清空，絕不影響資料庫中 `llm_done` 或 `human_reviewed` 的既有狀態與既有 `error_message`。
- 在 `JobOut` 擴充以下衍生／即時欄位（皆有安全預設值，向下相容既有消費者）：
  - `summary_status`: `"queued" | "running" | "failed" | null`（補產成功完成後清為 `null`，改由 `available_files` 中的 `"summary"` 呈現完成結果）。
  - `summary_error`: `string | null`（僅在 `summary_status == "failed"` 時提供失敗原因；重試送出時清除）。
  - `summary_queue_position`: `int | null`（僅在 `summary_status == "queued"` 時提供 0-based 佇列順位；其餘為 `null`）。
  - `can_summarize`: `bool`（由後端依「任務已完成 ＋ 逐字稿存在 ＋ 位於 `jobs_base_dir` 內 ＋ 尚無總結檔案」計算，前端不自行判斷磁碟路徑）。
  - `summarize_disabled_reason`: `string | null`（當已完成且尚無總結但 `can_summarize` 為 `false` 時，提供可直接顯示的繁體中文說明，例如外部 CLI 任務不支援網頁寫檔或找不到逐字稿）。
- 既有 `JobOut.llm_loading` 欄位一併納入補產執行階段：當 `summary_status == "running"` 且本次選用的 LLM 服務為 `llama-server` 設定檔、其常駐管理器回報狀態為 `loading` 時，`llm_loading` 為 `true`。

### 3. 背景佇列排程與產物寫出

- 補產任務共用既有單一 FIFO 背景工作佇列與常駐 `llama-server` 管理器，確保與完整轉錄／匯入任務互斥執行，並使系統狀態端點正確計入執行中與排隊中的任務數。
- 佇列追蹤使用獨立識別或狀態對應，避免與主任務 `queue_position` 混淆，同時在 `summary_status == "queued"` 時正確計算 `summary_queue_position`。
- 執行時以該任務目前的逐字稿路徑為唯一輸入，透過既有 LLM 服務解析器以 `purpose="summary"` 建立 Provider（帶入常駐 `llama-server` 管理器）或於允許雲端且未指定模型時使用既有 `agy` 路徑，呼叫既有總結產生函式寫出不覆寫的 `*_summary.md`（內部以 `.tmp` 原子替換確保不留半截檔）。
- 若本次請求啟用 `docx` 且 Markdown 總結產出成功，接著呼叫既有 Word 轉換流程產出對應的 `*_summary.docx`；若 `.docx` 轉換失敗，保留已成功產出的 Markdown 總結並記錄警告，不將整次補產標記為失敗。
- 補產成功後清除執行期 `summary_status` 與 `summary_error`，由既有的產物掃描邏輯即時在 `available_files` 中回報 `"summary"`（及視情況 `"summary_docx"`）。
- 補產回傳失敗或拋出例外時，將執行期狀態標記為 `summary_status = "failed"` 並寫入 `summary_error`，維持逐字稿、字幕與原 `job_status` 不變。

### 4. 一鍵結果頁介面互動

- 僅在「會議總結」卡片且 `available_files` 不含 `"summary"` 時顯示補產互動區；一旦 `"summary"` 出現即自動切換為既有 Markdown 總結呈現，不顯示任何重產按鈕。
- 狀態顯示：
  - `summary_status == "queued"`：顯示等待指示與佇列順位（例如「排隊中，前面還有 N 個」或「即將開始產生會議總結…」）。
  - `summary_status == "running"`：若 `llm_loading` 為真顯示「載入語言模型中（首次約 2–3 分鐘）…」，否則顯示「正在產生會議總結…」。
  - `summary_status == "failed"`：顯示 `summary_error` 與「重試」按鈕。
  - 閒置且無總結：顯示「產生會議總結」按鈕，**按鈕旁不顯示將使用的模型名稱**。
- 防護邏輯：
  - 若 `can_summarize` 為 `false`，停用按鈕並顯示 `summarize_disabled_reason`。
  - 否則若有效隱私模式為 `local-only`（系統設定或原任務 `local_only`）且系統未設定任何總結 LLM 服務（`[pipeline].summary_llm`、頂層 `summary_llm` 與 `llm` 皆空），停用按鈕並顯示「請先至工作台設定總結模型」與前往工作台 LLM 設定的連結。
- 頁面輪詢條件擴充為「主任務進行中 **或** `summary_status` 為 `queued`／`running`」，完成時自動重新整理任務與總結檔案查詢並顯示成功提示。

### 5. 工作台任務詳情頁介面互動

- 僅在「會議總結」分頁且 `available_files` 不含 `"summary"`、且主任務非進行中／失敗狀態時，於分頁空狀態顯示補產互動區。
- 閒置時顯示「產生會議總結」按鈕（若 `can_summarize` 為 `false` 則停用並顯示 `summarize_disabled_reason`）；點擊後開啟「產生會議總結」對話框：
  - 模型選擇沿用既有 LLM 服務下拉元件，預設帶入目前系統有效預設值（`[pipeline].summary_llm` → 頂層 `summary_llm` → 頂層 `llm`），顯示本機／雲端徽章；若有效隱私模式為 `local-only`，停用所有雲端選項且未選擇合法本機模型時禁止送出。
  - 「同時輸出 Word（`.docx`）」勾選框，預設帶入流程設定的 `effective_docx`。
  - 按下「開始產生」送出 `POST /api/v1/jobs/{job_id}/summarize`（帶入選擇的 `summary_llm` 與 `docx`）並關閉對話框，分頁內立即轉為排隊／載入模型／產生中狀態。
- 若 `summary_status == "failed"`，於分頁內顯示錯誤訊息與「重新設定並重試」按鈕（重新開啟對話框）。
- 任務詳情頁的輪詢條件同樣涵蓋 `summary_status` 為 `queued`／`running`；完成後自動載入總結 Markdown 預覽，並啟用工具列的複製與下載（含總結 Word）按鈕。

### 6. OpenAPI 契約與前端型別同步

- 實作完成後同步更新 OpenAPI 契約檔與自動產生的前端 TypeScript API 型別定義，確保前後端契約一致。

## Testing Decisions

### 好測試的原則

- 只驗證外部可觀察行為（HTTP 狀態碼、回應內容、磁碟實際產出檔案、佇列排程效果、使用者在畫面上看到的文字／按鈕狀態／發出的請求），不針對私有函式或元件內部狀態做脆性斷言。
- 沿用專案現有的最高層測試接縫，不在正式程式碼新增測試專用參數。

### 受測模組與測試接縫

1. **HTTP 審閱 API（後端整合測試）**
   - 接縫：使用既有的應用程式工廠參數（獨立設定檔、暫存任務 SQLite、`jobs_base_dir`、可注入的 `job_executor` 與 `llama_manager`）搭配 FastAPI `TestClient`，只在既有的會議總結產生邊界（`generate_meeting_summary`）注入假實作，讓服務解析、隱私驗證、`jobs_base_dir` 安全邊界、不覆寫命名、`.docx` 轉換與產物掃描皆執行真實邏輯。
   - 驗證項目：
     - 成功路徑（一鍵不帶 body 沿用 `[pipeline]` 設定、工作台覆寫 `summary_llm` 與 `docx=true`、同時產出 `_summary.md` 與 `_summary.docx`、原本的 `human_reviewed` 狀態保持不變）。
     - 佇列與即時狀態（未執行的 `job_executor` 下檢查 `summary_status="queued"`、`summary_queue_position`、重複送出回 `409`、執行中搭配假 `llama_manager` 驗證 `llm_loading=true`）。
     - 失敗與重試（假實作回傳 `False` 或拋出例外時 `summary_status="failed"`、`summary_error` 有值、原 `job_status` 與逐字稿完好，重新送出可成功恢復）。
     - 防護與安全邊界（外部 CLI 任務 `can_summarize=false` 且 POST 回 `409`、已有總結回 `409`、進行中／失敗任務回 `409`、`local-only` 選雲端或未設模型回 `400`、原任務 `local_only=true` 即使全域允許雲端仍拒雲端）。
   - 先例：既有任務 API 整合測試與錄音 API 測試皆採用此 `TestClient` + `job_executor` + `generate_meeting_summary` 接縫。

2. **OpenAPI 契約同步測試**
   - 驗證新端點與 `JobOut` 新增欄位已同步反映於 OpenAPI 契約檔與前端型別檔。
   - 先例：既有契約測試套件與前端 schema 同步檢查測試。

3. **網頁前端（一鍵層與工作台整合測試）**
   - 接縫：以既有的整頁渲染輔助函式直接掛載 `/m/:id` 與 `/studio/jobs/:id` 路由，僅於 HTTP 層透過 MSW 模擬 API 回應。
   - 驗證項目：
     - 一鍵結果頁：無總結時顯示按鈕且不顯示模型名稱；外部 CLI 任務與 `local-only` 未設模型時停用並顯示正確提示；點擊送出空請求體並輪詢顯示排隊／模型載入／產生中，完成後自動渲染總結並隱藏按鈕；失敗時顯示錯誤與重試且不影響逐字稿與已審閱徽章。
     - 工作台任務詳情頁：「會議總結」分頁空狀態顯示按鈕，點擊開啟對話框、預設帶入系統模型與 `.docx` 開關、`local-only` 時停用雲端選項並阻擋送出空值；確認後送出指定參數並於完成後顯示總結與下載按鈕；外部 CLI 任務停用按鈕並顯示原因。
   - 先例：既有一鍵層前端測試與工作台任務詳情頁測試。

## Out of Scope

- 已產出會議總結後的「重新產生／覆寫總結」功能（含說話者改名後自動重產總結）。
- 一鍵結果頁頂部下載列新增獨立的「總結檔案下載」按鈕（工作台任務詳情頁已具備完整下載按鈕）。
- 允許透過網頁 API 寫入 `jobs_base_dir` 以外的外部 CLI 輸出目錄（例如 `eval_runs/`）。
- 針對補產總結任務新增獨立資料庫資料表或持久化歷史重試紀錄。
- 單次補產時自訂總結提示詞（prompt）或調整模型思考模式參數。

## Further Notes

- 與既有架構決策一致：遵守 ADR 0001（允許雲端模式下未指定模型可沿用 `agy`）與 ADR 0002（`local-only` 模式下於處理前拒絕所有雲端 LLM 服務，且任務建單時的 `local_only` 標記具最高保守優先權）。
- 實作完成後，本機先前因 `no_summary = true` 略過總結的已完成網頁任務，只要在前端點一次按鈕即可利用常駐 `llama-server` 補產會議總結，無須重跑轉錄或另外啟動第二份本機模型。
