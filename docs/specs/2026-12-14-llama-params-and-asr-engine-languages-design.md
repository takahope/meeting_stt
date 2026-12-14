# `llama-server` 推論／上下文參數與 ASR 各引擎語言選項規格書

## Problem Statement

使用者在 Apple Silicon Mac 上透過本機常駐 `llama-server`（例如 Qwen4 35B）執行逐段融合校正與會議總結（Summary），並透過多引擎組合（Ensemble：`cohere`、`breeze`、`qwen3`）轉錄會議錄音（Recording），目前面臨兩項設定彈性與預設值落差：

1. **本機 `llama-server` 缺乏圖形化推論與上下文參數控制，且預設取樣未對齊建議值**：工作台「LLM 設定」僅提供模型路徑、思考模式開關、閒置逾時與自由文字額外參數。呼叫本機伺服器時未帶入 `temperature`、`top_p`、`top_k`、`min_p` 與 `max_tokens`，啟動時也未帶入 `context_size`，導致 `llama-server` 退回偏保守的伺服器預設值（`temperature=0.80`、`top_k=40`、`min_p=0.05`）；若使用者想調整輸出長度上限或上下文容量，只能手動查找命令列旗標並自行猜測何時重啟模型。
2. **三個 ASR 引擎（Engine）無法個別指定語言，且「自動偵測」行為不一致**：工作台「流程設定」目前僅有一個全域語言選項。底層 Breeze 與 Qwen3 模型套件雖原生支援自動偵測語言，但現有引擎封裝遇到 `auto` 或空值時仍會強制退回 `"zh"`；相反地，Cohere 模型套件原生不支援自動偵測（傳入 `"auto"` 會直接拋錯、未傳入則靜默退回英文 `"en"`），使使用者無法針對個別引擎微調辨識語言，也在全域選擇自動偵測時導致 Cohere 發生失敗。

## Solution

在工作台「LLM 設定」與「流程設定」補齊可直覺調整、且與 CLI 及本機背景服務完全同步的參數設定：

- **工作台 LLM 設定新增 `llama-server` 六項推論與上下文參數**：為每個 `llama-server` 類型的 Provider 設定檔新增 `temperature`（預設 `1.0`）、`top_p`（預設 `0.95`）、`top_k`（預設 `20`）、`min_p`（預設 `0.0`，即停用）、`max_tokens`（預設留空不限制，避免會議總結開啟思考模式時輸出被截斷）與 `context_size`（預設 `128000`）。前五項隨每次聊天完成請求即時送出、儲存後免重啟立即生效；`context_size` 作為啟動旗標傳入 `llama-server`，當修改啟動參數且伺服器正在執行時，介面顯示重啟提示與一鍵重啟按鈕。
- **工作台流程設定新增三個 ASR 引擎各自的語言選項與自動偵測修正**：保留全域語言作為預設，新增每個引擎獨立的語言覆寫設定（`cohere`、`breeze`、`qwen3`）。Breeze 與 Qwen3 支援跟隨全域、指定語言或真正的自動偵測；Cohere 支援跟隨全域或指定語言，不提供無效的自動偵測選項，且當全域設為 `auto` 或留空時安全退回繁體中文（`zh`）；OpenCC 繁體化後處理改依每個引擎的實際有效語言獨立判定，於有效語言為 `zh` 或 `auto` 時套用、明確指定 `en` 或 `ja` 時跳過。

## User Stories

### 主題 1：`llama-server` 推論取樣與上下文參數

1. As an 工作台使用者, I want 在新增或編輯 `llama-server` Provider 設定檔的抽屜中直接看到 `temperature`、`top_p`、`top_k`、`min_p`、`max_tokens` 與 `context_size` 六個欄位與繁體中文說明, so that 我不用查閱命令列說明書就能微調本機 Qwen4 模型的生成表現與上下文長度。
2. As an 工作台使用者, I want 新建的與既有的 `llama-server` 設定檔自動套用調整後的新預設值（`temperature=1.0`、`top_p=0.95`、`top_k=20`、`min_p=0.0`、`max_tokens` 留空不限制、`context_size=128000`）, so that 舊設定檔無須人工編輯即可立即獲得推薦的預設取樣與上下文設定。
3. As an 工作台使用者, I want `max_tokens` 預設留空不設限，且在需要限制輸出長度時可自行填入正整數（例如 `4096`）, so that 預設不會在會議總結（Summary）開啟思考模式時被提前截斷，需要控管上限時仍能彈性調整。
4. As an 工作台使用者, I want 在前後端輸入不合法數值（例如負數 `temperature`、`top_p` 不在 `(0, 1]`、負數或非整數 `top_k`、`min_p` 不在 `[0, 1]`、非正整數 `max_tokens`、負數或非整數 `context_size`）時收到清楚的繁體中文驗證錯誤, so that 錯誤設定不會寫入設定檔而導致本機模型啟動或推論失敗。
5. As an 工作台使用者, I want 修改 `temperature`、`top_p`、`top_k`、`min_p` 或 `max_tokens` 並儲存後，下一次融合校正或會議總結呼叫就立刻使用新值，無須重啟常駐的 35B 模型, so that 調整取樣與輸出長度時不必等待耗時的模型重載。
6. As an 工作台使用者, I want 修改 `context_size`、額外啟動參數或模型路徑並儲存時，若該 `llama-server` 目前處於執行狀態（非已停止），介面顯示「啟動參數已更新，重啟 llama-server 後生效」的提示與「立即重啟」按鈕, so that 我明確知道變更何時需要重啟，且能一鍵完成重啟套用。
7. As an 工作台使用者, I want 當 `llama-server` 正忙於處理請求（`busy`）時，「立即重啟」按鈕自動停用並提示稍後再重啟, so that 我不會在融合校正或總結進行到一半時誤按重啟而中斷任務。
8. As an 進階使用者, I want 若我已在額外啟動參數中手動指定 `-c` 或 `--ctx-size`，系統啟動 `llama-server` 時優先採用我手動指定的值且不重複附帶 `--ctx-size`, so that 手動覆寫參數不會被專屬欄位衝突或覆蓋。
9. As an CLI 使用者, I want 在終端機以具名設定檔（`profile:<name>`）透過一次性 `llama-server` Provider 執行校正或總結時，系統套用與網頁常駐模式相同的六項預設與設定值, so that CLI 與網頁工作台的產出行為完全一致。
10. As an 系統操作者, I want 系統透過預熱（warmup）或設定測試連線啟動 `llama-server` 時同樣帶入 `context_size` 與額外啟動參數, so that 不論從哪個入口啟動常駐模型都能獲得一致的上下文視窗大小。

### 主題 2：三個 ASR 引擎各自獨立的語言選項

11. As an 工作台使用者, I want 在「流程設定」頁面保留既有全域語言選項的同時，於語音辨識（ASR）區塊分別調整 `cohere`、`breeze` 與 `qwen3` 三個引擎的語言設定, so that 我能針對單一引擎特性決定是否固定語言或交由模型自動判斷。
12. As an 工作台使用者, I want 三個引擎預設皆為「跟隨全域語言」，並在下拉選項上看到目前實際生效的語言, so that 未特別調整個別引擎時仍維持原本一致的操作直覺。
13. As an 工作台使用者, I want 將 `breeze` 或 `qwen3` 設為「自動偵測（不指定，`auto`）」（或將全域語言設為 `auto`）時，系統確實不指定固定語言代碼並啟用模型自身的語言判斷, so that 多語夾雜或外語會議錄音（Recording）能發揮模型原生的自動偵測能力。
14. As an 工作台使用者, I want 在 `cohere` 的語言選單中不出現無效的「自動偵測」選項，並看到清楚說明「Cohere 不支援自動偵測，全域為自動時將退回繁中」, so that 我不會誤選底層套件不支援的模式。
15. As an 工作台使用者, I want 當全域語言設為 `auto`（或未設定）且 `cohere` 設定為跟隨全域時，系統自動以繁體中文（`zh`）呼叫 Cohere，而非傳入 `auto` 造成報錯或靜默退回英文, so that 全域切換自動偵測時整個多引擎組合（Ensemble）仍能穩定產出中文辨識與計時對齊結果。
16. As an 工作台使用者, I want 若透過 API 或編輯設定檔嘗試將 `cohere` 語言覆寫設為 `"auto"`，系統明確驗證拒絕並給出繁體中文錯誤訊息, so that 不合法的設定不會在轉錄啟動時才失敗。
17. As an 系統使用者, I want 無論從一鍵首頁、工作台「新建任務」或 CLI 執行轉錄，系統都會一致套用流程設定中各引擎的語言覆寫, so that 所有使用路徑都遵守同一份流程設定。
18. As an 工作台使用者, I want 在「新建任務」表單單次覆寫該任務的全域語言時，僅會改變設定為「跟隨全域」的引擎，不會蓋掉我明確固定語言的引擎設定, so that 單次任務調整與長期引擎配置可並存而不互相覆寫。
19. As an 繁體中文會議使用者, I want 各引擎完成轉錄後的 OpenCC 繁體化後處理依該引擎實際有效語言獨立判定：有效語言為 `zh` 或 `auto` 時套用繁體化、明確指定 `en` 或 `ja` 時跳過, so that 自動偵測簡中（如 Qwen3）仍能正確轉繁，同時不會誤轉外語或日文漢字。

## Implementation Decisions

### 1. `llama-server` Provider 設定模型、TOML 持久化與驗證

- 具名 Provider 設定結構針對 `llama-server` 類型擴充六個具名屬性與預設值：
  - `temperature`：浮點數，預設 `1.0`，驗證須為非布林數值且 `>= 0.0`。
  - `top_p`：浮點數，預設 `0.95`，驗證須為非布林數值且 `0.0 < top_p <= 1.0`。
  - `top_k`：整數，預設 `20`，驗證須為非布林整數且 `>= 0`（`0` 代表停用）。
  - `min_p`：浮點數，預設 `0.0`，驗證須為非布林數值且 `0.0 <= min_p <= 1.0`（`0.0` 代表停用）。
  - `max_tokens`：選填整數，預設 `None`（代表不限制），有值時驗證須為非布林整數且 `>= 1`。
  - `context_size`：整數，預設 `128000`，驗證須為非布林整數且 `>= 0`（`0` 代表依模型內建預設）。
- 設定檔讀取器在解析既有或新增的 `llama-server` 設定區段時，對缺省鍵自動補上上述新預設值；對非法型別（包含以布林值冒充整數或浮點數）或越界數值一律拒絕並拋出繁體中文驗證訊息。
- LLM 設定讀寫端點（`GET / PUT /api/v1/settings/llm`）於 Provider 輸出模型與輸入模型新增上述六欄；對於 `openai-compat` 類型維持 `None` 並略過序列化寫入；將 `llama-server` 設定寫回設定檔時，若 `max_tokens` 為 `None` 則省略不寫入該鍵以保留不限制語意。

### 2. `llama-server` 啟動參數組裝與每次請求 Body 傳遞

- 建立共用的啟動命令列參數組裝邏輯，供常駐 `llama-server` 管理員、一次性 CLI 本機 Provider、系統預熱端點與設定測試連線端點四處共用：當 `context_size > 0` 且使用者 `extra_args` 尚未包含 `-c`、`--ctx-size` 或 `--ctx-size=...` 前綴時，於額外參數之前前置 `--ctx-size <context_size>`；若使用者已在 `extra_args` 手動指定，則以手動設定優先、不重複加入。
- 建立共用的聊天完成請求 body 組裝邏輯，供常駐模式 Provider 與一次性本機 Provider 共用：每次發送請求皆將 `temperature`、`top_p`、`top_k`、`min_p` 納入請求 payload，當 `max_tokens` 不為 `None` 時納入 `max_tokens`（為 `None` 時不傳送該鍵），並與思考模式關閉所需的 `chat_template_kwargs.enable_thinking = false` 合併共存。
- 常駐 `llama-server` 管理員在設定更新時更新實例設定，使啟動參數生效於下次程序啟動，而取樣參數與 `max_tokens` 則於下一次 HTTP 推論請求立即生效，無須中斷既有程序。

### 3. 工作台「LLM 設定」抽屜與一鍵重啟提示

- `llama-server` Provider 編輯抽屜新增「推論取樣與上下文」設定區塊，提供上述六個欄位輸入與繁體中文輔助說明（明確標示新預設、`min_p=0` 停用、`max_tokens` 留空不限制以免思考模式截斷、`context_size=0` 為模型預設），並在送出前執行一致的前端邊界驗證。
- 在編輯既有 `llama-server` 設定檔並儲存成功後，若偵測 `context_size`、`extra_args` 或模型路徑任一啟動參數有變更，且系統即時狀態顯示該伺服器非處於 `stopped` 狀態，於介面顯示「啟動參數已更新，重啟 llama-server 後生效」提示橫幅與「立即重啟」按鈕。
- 按下「立即重啟」時依序呼叫既有停止端點與預熱端點完成非阻塞重啟並刷新系統狀態，重啟啟動後清除該提示；若伺服器目前為 `busy` 狀態則停用按鈕並顯示稍後再試的提示。

### 4. `[pipeline.engine_languages]` 設定模型、API 與優先序

- 流程設定結構（`[pipeline]`）新增選填映射欄位 `engine_languages`，鍵為已知 ASR 引擎名稱（`cohere`、`breeze`、`qwen3`），值為語言代碼或 `"auto"`。
- 驗證規則：
  - 設定檔解析與流程設定更新端點（`PUT /api/v1/settings/pipeline`）僅允許已知引擎鍵，且值須為非空字串；透過 API 傳入 `null` 或空字串代表清除該引擎的個別覆寫、回復「跟隨全域」，全部清除時於持久化略過該子表。
  - 嚴格禁止將 `cohere` 的語言覆寫設為 `"auto"`，違反時明確拒絕並回報繁體中文錯誤。
- 流程設定讀寫端點（`GET / PUT /api/v1/settings/pipeline`）新增 `engine_languages` 與計算後的 `effective_engine_languages`（列出每個已知引擎套用優先序與安全退回後的最終有效語言），維持既有 PATCH 更新語意。
- **有效語言優先序**：
  - 個別引擎有效語言依序檢查：`[pipeline.engine_languages]` 中該引擎的覆寫值 → 本次任務（或 CLI `--language`）指定的全域語言 → `[pipeline].language` → 內建預設 `"zh"`。
  - 若某引擎未在 `engine_languages` 中個別覆寫，當工作台「新建任務」或 CLI 單次覆寫全域語言時會連動影響該引擎；已個別覆寫的引擎維持其指定值。
  - 若計算結果使 `cohere` 有效語言落於 `"auto"` 或空值，於執行層統一安全退回 `"zh"`。

### 5. Mac ASR 引擎實作修正與 Ensemble 後處理

- **Breeze 引擎**：收到明確語言代碼（非空且非 `"auto"`）時直接傳遞給底層轉錄函式；收到 `"auto"` 或 `None` 時傳入 `language=None`，啟用原生語言自動判斷。
- **Qwen3 引擎**：收到明確語言代碼時傳遞給底層轉錄函式；收到 `"auto"` 或 `None` 時傳入 `language=None`，啟用原生語言自動偵測。
- **Cohere 引擎**：收到明確語言代碼時傳遞給底層生成函式；收到 `"auto"` 或 `None` 時安全退回 `"zh"`，確保既不拋出不支援語言錯誤、也不會因缺省語言而靜默退回英文。
- **轉錄協調、Ensemble 與並行子程序**：
  - 轉錄協調入口、多引擎執行器（依序執行與子程序並行兩條路徑）及背景任務記錄輸入皆傳遞 `engine_languages` 映射，並在子程序任務檔為個別引擎寫入解析後的專屬語言。
  - 單引擎後處理依該引擎實際有效語言決定是否執行 OpenCC 繁體化：當該引擎有效語言為 `"zh"`、`"auto"` 或 `None` 時套用 OpenCC 繁體化；當明確指定其他語言（例如 `"en"` 或 `"ja"`）時跳過繁體化。

### 6. 工作台「流程設定」介面與契約同步

- 工作台「流程設定」頁於語音辨識區塊保留全域語言下拉選單，並新增 `cohere`、`breeze`、`qwen3` 三個引擎各自獨立的語言覆寫下拉選單：
  - `breeze` 與 `qwen3` 提供選項：跟隨全域（顯示實際生效值）、繁體中文（`zh`）、English（`en`）、日本語（`ja`）、自動偵測（`auto`，不指定語言）。
  - `cohere` 提供選項：跟隨全域（全域為 `auto` 時顯示將退回 `zh`）、繁體中文（`zh`）、English（`en`）、日本語（`ja`），不提供 `auto` 選項並附清楚說明文字。
- 同步更新靜態 OpenAPI 契約檔與前端 TypeScript API 型別檔，並重新建置前端靜態資源包。

## Testing Decisions

### 好測試的原則

- 測試僅驗證外部可觀察行為（設定解析結果與 TOML round-trip、啟動指令與送出的 HTTP payload、HTTP 狀態碼與 JSON 回應欄位、傳給底層 ASR 模型呼叫的 `language` 引數與後處理後文本、前端表單呈現／驗證／送出請求與重啟請求順序），不針對私有實作細節做脆性斷言。
- 完全沿用專案現有的最高層測試接縫，不在正式程式碼新增任何測試專用參數。

### 受測模組與測試接縫

1. **`llama-server` 參數解析、啟動與請求傳遞測試**
   - **接縫**：設定載入函式、Provider 規格解析器、常駐 `llama-server` 管理員（注入假程序工廠與假本機 HTTP 端點）、一次性本機 Provider 測試與審閱 API `TestClient`。
   - **驗證**：舊設定檔自動帶入新預設值；不合法參數遭驗證拒絕；常駐與一次性兩種路徑送出的聊天請求均包含新取樣參數與條件式 `max_tokens`，且修改取樣或 `max_tokens` 後無須重啟即於下一次請求生效；啟動與預熱指令包含 `--ctx-size` 且手動額外參數優先不重複；`GET / PUT /api/v1/settings/llm` 與 OpenAPI／前端型別同步。
   - **先例**：既有設定載入測試、常駐 `llama-server` 管理員測試、本機 Provider 測試、設定 API 與契約測試套件。

2. **三個 ASR 引擎語言選項與 OpenCC 後處理測試**
   - **接縫**：Mac ASR 引擎單元測試（mock 底層套件呼叫）、Ensemble 依序與子程序並行兩條路徑、轉錄協調入口、流程設定與錄音建單 API `TestClient` 以及 CLI `transcribe` 入口測試。
   - **驗證**：Breeze 與 Qwen3 於 `auto`／`None` 傳遞 `language=None`；Cohere 於 `auto`／`None` 安全退回 `"zh"`；`engine_languages` 於依序與並行路徑各自生效且單次任務全域語言覆寫只影響跟隨全域的引擎；OpenCC 僅於該引擎有效語言為 `zh`、`auto` 或 `None` 時套用、`en`/`ja` 跳過；`[pipeline.engine_languages]` 設定寫讀與拒絕 `cohere="auto"`。
   - **先例**：既有 Mac 引擎測試、繁體化後處理測試、流程設定測試、錄音建單 API 測試與 CLI 轉錄測試。

3. **前端工作台設定頁面整合測試**
   - **接縫**：沿用現有 `renderAppAt` 整頁路由掛載與 MSW HTTP 邊界，分別測試 `/studio/settings/llm` 與 `/studio/settings/pipeline`。
   - **驗證**：LLM 設定抽屜顯示六項新預設、邊界驗證攔截非法輸入、送出正確 JSON payload，且修改啟動參數於執行中時出現重啟提示並依序呼叫停止與預熱端點（`busy` 停用）；流程設定頁顯示三個引擎各自語言選單（Cohere 無 `auto` 並顯示提示），以 PATCH 語意送出 `engine_languages`。
   - **先例**：既有工作台設定與系統狀態整合測試套件。

## Out of Scope

- 依 Apple Silicon Mac 可用記憶體動態調整同時執行的 ASR 引擎數，或為模型實作多段音訊批次轉錄（batch transcription）——此項目明確延後至後續另行評估與設計。
- 在同一個 `llama-server` 設定檔內把「融合校正」與「會議總結」拆分成兩套各自獨立的取樣參數或 `max_tokens`（使用者如有差異需求，可另建指向相同模型檔的獨立設定檔）。
- 為 `openai-compat` 類型設定檔新增取樣參數或上下文長度欄位。
- 在工作台「新建任務」表單展開三個引擎各自獨立的語言下拉選單（維持單一全域語言覆寫）。
- 修改 Colab／CUDA 引擎介面。

## Further Notes

- 將預設 `context_size` 設為 `128000` 有助於長會議逐字稿（Transcript）與會議總結完整納入上下文；若執行機型記憶體較緊張，使用者可於工作台自行將 `context_size` 調降（例如 `32768`）或設為 `0` 交由模型預設決定。
- 本規格完全遵守既有本機／雲端隔離原則與隱私開關（ADR 0001／0002）：`llama-server` 類型固定判定為 `local`，不影響 `--local-only` 安全檢查。
