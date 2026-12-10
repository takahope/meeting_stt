# 多模型語音轉錄與自我演化詞庫校正系統規格書
**(Self-Evolving Multi-ASR & Glossary Agent Specification)**

* **文件版本**：v1.0
* **系統目標**：結合三個異質 ASR 模型進行語音轉錄，透過音韻檢索（Phonetic RAG）與高階大語言模型（Smart LLM）自動校對專有名詞，並將「LLM 自動改錯紀錄」與「人工審閱修正」雙軌回寫至資料庫，形成每次轉錄都能提升下次準確率的閉環。
* **核心元件**：
  * **ASR 引擎層**：`Cohere Transcribe 2.0`、`Breeze-ASR-25`（Whisper 架構）、`Qwen3-ASR-1.7B`（Audio-LLM 架構）。
  * **校對大腦層**：高推理能力大語言模型（如 Gemini / Claude / GPT 等級模型），負責多源逐字稿對齊、上下文語意判斷與結構化改錯輸出。
  * **記憶閉環層**：關聯式詞庫資料庫（SQLite / PostgreSQL）與差異比對引擎（Diff & Phonetic Mapper）。

---

## 一、系統架構與 Agent 核心工作流

AI Agent 每次處理音檔任務時，依序執行以下五個階段（Stage 1 至 Stage 4 為自動轉錄與校正，Stage 5 為自我學習回寫）：

```text
[音檔輸入 + 領域標籤]
        │
        ▼
┌──────────────────────────────────────────────────────────┐
│ Stage 1：事前動態詞彙載入 (Pre-ASR Prompt Injection)      │ ◄── 讀取高權重核心詞
└──────────────────────────────────────────────────────────┘           ▲
        │                                                              │
        ▼ (並行推論)                                                   │
┌────────────────────┐ ┌────────────────────┐ ┌────────────────────┐   │
│ Cohere Transcribe  │ │   Breeze-ASR-25    │ │   Qwen3-ASR-1.7B   │   │
│      (初稿 t1)     │ │      (初稿 t2)     │ │      (初稿 t3)     │   │
└────────────────────┘ └────────────────────┘ └────────────────────┘   │
        │                       │                       │              │
        └───────────────────────┼───────────────────────┘              │
                                ▼                                      │
┌──────────────────────────────────────────────────────────┐           │
│ Stage 3：音韻與誤聽別名檢索 (Hybrid Phonetic Retrieval)   │ ◄── [詞庫資料庫]
└──────────────────────────────────────────────────────────┘           ▲
        │ (Top-K 候選詞條 + t1, t2, t3)                                │
        ▼                                                              │
┌──────────────────────────────────────────────────────────┐           │
│ Stage 4：LLM 多源融合與結構化改錯 (Ensemble & Correction) │           │
└──────────────────────────────────────────────────────────┘           │
        │                                                              │
        ├──► 軌道 A：LLM 高信心改錯自動回寫 ───────────────────────────┤
        ▼                                                              │
[校正後逐字稿 corrected_text] ──► (人工審閱修改) ──► 軌道 B：人工差異回寫┘
```

1. **Stage 1：事前動態詞彙載入（Pre-ASR Prompt Injection）**
   * Agent 根據任務指定的領域標籤（`domain_tag`），從資料庫讀取該領域權重與命中率最高的前 30 筆有效標準詞彙（`status = 'active'`）。
   * 依三個 ASR 模型的架構限制，分別編譯成專屬提示詞格式並注入推論參數，在第一關降低專有名詞聽錯率。
2. **Stage 2：多模型並行轉錄（Multi-ASR Execution）**
   * 非同步並行呼叫 `Cohere Transcribe 2.0`、`Breeze-ASR-25` 與 `Qwen3-ASR-1.7B`，產出三份原始初稿 `t1`、`t2`、`t3`。
   * 若單一模型逾時或失敗，只要至少有 1 份初稿成功回傳，Agent 即攜帶可用初稿進入下一階段（降級容錯）。
3. **Stage 3：音韻與誤聽別名檢索（Hybrid Phonetic Retrieval）**
   * 將 `t1 + t2 + t3` 合併並轉換為無調號拼音流（含英文字母發音映射），向資料庫執行雙路檢索：
     * **精確別名匹配**：比對初稿是否出現已知的歷史誤聽詞（`glossary_aliases.alias_text`）。
     * **同音滑動視窗匹配**：比對初稿拼音流是否包含標準詞彙的拼音片段（`glossary_terms.phonetic_pinyin`）。
   * 依匹配分數排序，篩選出與本段音訊高度相關的 **Top-K（預設 25 筆）候選詞條**。
4. **Stage 4：LLM 多源融合與結構化改錯（Post-ASR Ensemble & Correction）**
   * Agent 將 `t1, t2, t3` 與 Top-K 候選詞條送入高階 LLM。
   * LLM 交叉比對三份初稿與上下文語意，輸出**結構化 JSON**，同時包含「校正後逐字稿（`corrected_text`）」與「本次套用的改錯明細（`applied_corrections`）」。
5. **Stage 5：雙軌回饋寫入資料庫（Dual-Track Write-back Loop）**
   * **軌道 A（LLM 自動改錯回寫）**：解析 LLM 回傳的 `applied_corrections`。當某個新誤聽詞被 LLM 成功校正為詞庫標準詞（例如三份初稿寫成「西光子」，LLM 依同音詞庫改為「矽光子」），系統自動將「西光子」寫入別名表並累加詞條命中次數（`hit_count`）。
   * **軌道 B（人工糾正回寫 — 最高權重）**：當人工審閱並修改 `corrected_text` 儲存為 `human_final_text` 時，系統執行差異比對，自動擷取「被人工修正的錯詞 → 正確詞」配對，立即升級為**已驗證別名（`is_verified = true`）**或**新增標準詞條**，確保下次轉錄 100% 召回。

---

## 二、資料庫結構設計（Database Schema）

建議使用 SQLite（單機輕量部署）或 PostgreSQL（多人協作部署）。將「標準詞」與「誤聽別名」拆分為一對多關聯表，可精確統計每個錯字的出現頻率並防止低信心度的髒資料污染主詞庫。

```sql
-- 1. 主詞庫表：儲存標準專有名詞與音韻索引
CREATE TABLE glossary_terms (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    canonical_term TEXT NOT NULL UNIQUE,       -- 標準正確詞彙（如 "CoWoS", "矽光子"）
    phonetic_pinyin TEXT NOT NULL,             -- 無調號連續拼音（如 "kouwosi", "xiguangzi"）
    domain_tag TEXT NOT NULL DEFAULT 'general',-- 領域分類（如 "半導體", "醫療", "法務"）
    description TEXT DEFAULT '',               -- 簡短語意說明，供 LLM 判斷上下文是否吻合
    priority_weight REAL NOT NULL DEFAULT 1.0, -- 優先權重（人工驗證詞預設較高，影響 Pre-ASR 排序）
    hit_count INTEGER NOT NULL DEFAULT 0,      -- 歷史命中與成功校正累計次數
    status TEXT NOT NULL DEFAULT 'active',     -- 狀態：'active' | 'candidate' | 'deprecated'
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX idx_terms_domain_status ON glossary_terms(domain_tag, status);
CREATE INDEX idx_terms_pinyin ON glossary_terms(phonetic_pinyin);

-- 2. 誤聽別名關聯表：儲存歷史錯字、來源與驗證狀態
CREATE TABLE glossary_aliases (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    term_id INTEGER NOT NULL,                  -- 關聯至 glossary_terms.id
    alias_text TEXT NOT NULL,                  -- 常見誤聽字（如 "口臥斯", "西光子"）
    alias_pinyin TEXT NOT NULL,                -- 誤聽字無調號拼音
    source TEXT NOT NULL,                      -- 來源：'manual_seed' | 'llm_auto' | 'human_diff'
    occurrence_count INTEGER NOT NULL DEFAULT 1, -- 該錯字累計出現次數
    confidence_score REAL NOT NULL DEFAULT 1.0,-- LLM 判定信心度（人工來源固定為 1.0）
    is_verified BOOLEAN NOT NULL DEFAULT 0,    -- 是否啟用為高信任別名（1=已驗證, 0=觀察中）
    last_seen_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (term_id) REFERENCES glossary_terms(id) ON DELETE CASCADE,
    UNIQUE(term_id, alias_text)
);

CREATE INDEX idx_aliases_text ON glossary_aliases(alias_text);

-- 3. 轉錄任務主表：保存三模型初稿、LLM 校正稿與人工定稿
CREATE TABLE transcription_jobs (
    job_id TEXT PRIMARY KEY,                   -- UUID
    audio_uri TEXT NOT NULL,
    domain_tag TEXT NOT NULL DEFAULT 'general',
    raw_t1_cohere TEXT,                        -- 模型 1 初稿
    raw_t2_breeze TEXT,                        -- 模型 2 初稿
    raw_t3_qwen TEXT,                          -- 模型 3 初稿
    llm_corrected_text TEXT,                   -- Stage 4 LLM 校正後逐字稿
    human_final_text TEXT,                     -- Stage 5 人工審閱最終定稿（未審閱前為 NULL）
    job_status TEXT NOT NULL DEFAULT 'pending',-- 'pending' | 'llm_done' | 'human_reviewed'
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    reviewed_at TIMESTAMP
);

-- 4. 改錯稽核紀錄表：追蹤每一次自動與人工修正的上下文證據
CREATE TABLE correction_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id TEXT NOT NULL,
    term_id INTEGER,                           -- 對應詞條 ID（若為新發現詞彙則於建檔後回填）
    wrong_span TEXT NOT NULL,                  -- 修改前片段
    corrected_span TEXT NOT NULL,              -- 修改後片段
    context_snippet TEXT,                      -- 前後各 15 字上下文，供日後稽核或微調模型
    correction_source TEXT NOT NULL,           -- 'llm_auto' | 'human_diff'
    confidence REAL DEFAULT 1.0,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (job_id) REFERENCES transcription_jobs(job_id) ON DELETE CASCADE
);
```

---

## 三、AI Agent 工具介面與提示詞規格

### 3.1 Agent 標準工具定義（Tool / Function Signatures）

AI Agent 應封裝以下五個標準工具函式以串聯工作流：

| 工具函式名稱 | 輸入參數 | 回傳結構 | 職責說明 |
| :--- | :--- | :--- | :--- |
| `build_pre_asr_prompts` | `domain_tag: str`, `limit: int = 30` | `{"cohere": list, "breeze": str, "qwen": str}` | 依 `priority_weight * log(hit_count + 2)` 排序撈取核心詞，依各 ASR 模型規範編譯事前提示詞。 |
| `run_multi_asr` | `audio_uri: str`, `prompts: dict` | `{"t1": str, "t2": str, "t3": str, "errors": list}` | 並行呼叫三個 ASR 模型，記錄原始輸出並寫入 `transcription_jobs`。 |
| `retrieve_glossary_candidates` | `t1: str, t2: str, t3: str, domain_tag: str, top_k: int = 25` | `list[GlossaryCandidate]` | 執行別名精確匹配與無調號拼音相似度計算，回傳候選詞清單（含說明與已知錯字）。 |
| `llm_ensemble_correct` | `job_id: str, transcripts: dict, candidates: list` | `LLMCorrectionResult` (JSON) | 呼叫高階 LLM 進行三稿融合與詞庫校對，並觸發**軌道 A（LLM 自動改錯回寫）**。 |
| `submit_human_correction` | `job_id: str, human_final_text: str` | `DiffWritebackReport` | 比對 `llm_corrected_text` 與人工定稿的差異，觸發**軌道 B（人工糾正回寫）**並更新詞庫。 |

### 3.2 Stage 1 各 ASR 模型事前提示詞編譯規則

Agent 在 `build_pre_asr_prompts` 中必須嚴格遵守各模型底層解碼特性：

* **Cohere Transcribe 2.0**：傳入純詞彙陣列或逗號分隔字串至 API 詞彙參數（依 SDK 端點欄位如 `vocabulary` / `prompt`），上限控制在 50 個核心詞以內。
* **Breeze-ASR-25（Whisper 架構）**：**嚴禁寫入祈使句指令**。必須組裝為「前文延續格式」，且經過 Tokenizer 計算總長度**不得超過 200 tokens**（預留安全邊際低於 Whisper 224 tokens 硬上限）：
  ```text
  繁體中文逐字稿。相關專業術語包含：CoWoS、矽光子、CPO、先進封裝、晶圓代工。
  ```
* **Qwen3-ASR-1.7B（Audio-LLM 架構）**：使用簡潔明確的自然語言指令，詞彙量控制在 **30 至 45 詞**：
  ```text
  請將此音訊逐字轉錄為繁體中文，勿自行增刪語句。若聽見同音或近音專有名詞，請優先參考以下詞彙：{逗號分隔詞彙清單}。
  ```

### 3.3 Stage 4 高階 LLM 校對 Prompt 與 JSON 輸出契約

為確保 Agent 能自動收集「LLM 改了哪些錯字」並回寫資料庫，LLM 必須強制啟用 Structured Outputs（JSON Schema 模式）：

**System Prompt 規格：**
```text
你是一位專精於繁體中文與中英夾雜語境的逐字稿校對專家。你將收到同一段音訊由三個不同 ASR 模型產出的初稿，以及從資料庫檢索出的「候選專業詞庫」。

請執行以下任務：
1. 交叉比對三份初稿，修復漏字、斷句與同音錯字，融合出最忠於原音的 `corrected_text`。
2. 當初稿中的字詞與【候選專業詞庫】發音相同或高度相近，且上下文語意符合該詞彙說明時，請校正為標準詞彙 `canonical_term`，並將該次修改記錄於 `applied_corrections` 陣列中。
3. 嚴格防範幻覺：若三份初稿皆未出現相關發音，或上下文語意不符，絕對不可強行插入詞庫詞彙，亦不可改寫講者原本的口語句構。
```

**User Prompt 組裝格式：**
```text
[候選專業詞庫]:
- term_id=101 | 標準詞：【CoWoS】 | 說明：台積電先進封裝技術 | 常見誤聽：口臥斯, 寇握斯
- term_id=102 | 標準詞：【矽光子】 | 說明：光電整合傳輸技術 | 常見誤聽：細光子, 系光子

[模型1 - Cohere Transcribe 2.0]:
{t1}

[模型2 - Breeze-ASR-25]:
{t2}

[模型3 - Qwen3-ASR-1.7B]:
{t3}
```

**LLM 輸出 JSON Schema 契約：**
```json
{
  "corrected_text": "我們今年在 CoWoS 與矽光子封裝產能的配置上會有顯著成長。",
  "applied_corrections": [
    {
      "term_id": 101,
      "wrong_span": "寇握斯",
      "canonical_term": "CoWoS",
      "context_snippet": "我們今年在 CoWoS 與矽光子",
      "confidence": 0.96,
      "reason": "模型1與模型2誤聽為中文同音字，模型3與詞庫發音及半導體語意完全吻合"
    },
    {
      "term_id": 102,
      "wrong_span": "西光子",
      "canonical_term": "矽光子",
      "context_snippet": "CoWoS 與矽光子封裝產能",
      "confidence": 0.94,
      "reason": "三模型皆輸出同音錯字，拼音 xiguangzi 完全匹配詞庫且符合封裝上下文"
    }
  ]
}
```

---

## 四、雙軌回寫演算法、防污染機制與驗收標準

### 4.1 軌道 A（LLM 自動改錯）與軌道 B（人工糾正）回寫規則

為了避免 LLM 偶發誤判污染詞庫，同時讓人工糾正能立即生效，兩條回寫軌道採用**分級信任機制**：

| 比較項目 | 軌道 A：LLM 自動改錯回寫 (`llm_auto`) | 軌道 B：人工審閱糾正回寫 (`human_diff`) |
| :--- | :--- | :--- |
| **觸發時機** | Stage 4 LLM 輸出 `applied_corrections` 後立即自動執行 | 人工於前端介面或文字檔修改 `llm_corrected_text` 並送出後執行 |
| **寫入門檻** | `confidence` >= `0.85`，且 `wrong_span` 與 `canonical_term` 拼音相似度 >= `0.75` | 通過基礎詞長與標點過濾後**無條件寫入** |
| **對已知詞條的影響** | 新增至 `glossary_aliases` 時設為 `is_verified = 0`；當同一錯字累計 `occurrence_count >= 3` 自動升格為 `is_verified = 1`，詞條 `hit_count + 1` | 新增至 `glossary_aliases` 直接設為 `is_verified = 1`，詞條 `hit_count + 1` 且 `priority_weight + 0.5` |
| **發現未知新專有名詞** | 不自動建立新 `canonical_term`（防止 LLM 自創詞條） | 若人工改出的正確詞不在主詞庫內，自動於 `glossary_terms` 新增詞條（可依設定設為 `active` 或 `candidate` 待審）並綁定該錯字別名 |

### 4.2 人工修改差異擷取演算法（Diff Extraction Logic）

當呼叫 `submit_human_correction(job_id, human_final_text)` 時，Agent 後端透過 Myers 差異演算法（如 Python 標準庫 `difflib.SequenceMatcher`）比對 `llm_corrected_text` 與 `human_final_text`，並依序執行以下過濾步驟：

1. **擷取替換區段**：僅提取 Opcode 為 `replace` 的字元區間 `(wrong_span, corrected_span)`，忽略純空白、換行與標點符號變更。
2. **排除整句改寫與贅詞修剪**：
   * 若 `corrected_span` 長度超過 **12 個字元**（通常是人工潤飾整句語順，而非專有名詞糾錯），跳過不寫入詞庫，僅存入 `transcription_jobs.human_final_text`。
   * 若修改涉及常見口語贅字清單（如：`嗯`、`啊`、`那個`、`就是說`、`對不對`），跳過不寫入詞庫。
3. **詞庫歸戶判定**：
   * **情況一（命中既有標準詞）**：`corrected_span` 已存在於 `glossary_terms.canonical_term` → 直接將 `wrong_span` upsert 至 `glossary_aliases`（`source = 'human_diff'`, `is_verified = 1`），並提高主詞條權重。
   * **情況二（潛在新專有名詞）**：`corrected_span` 不在主詞庫中，但滿足「包含英文縮寫／數字」或「`wrong_span` 與 `corrected_span` 無調號拼音編輯距離相似度 >= `0.65`（代表屬於同音／近音聽錯，而非語意換詞）」→ 自動在 `glossary_terms` 建立新詞條並計算拼音，同時將 `wrong_span` 註冊為第一筆已驗證別名。

### 4.3 中英夾雜音韻正規化與防誤殺護欄（Guardrails）

* **英文字母與縮寫音譯映射（English-to-Pinyin Normalization）**：建立標準字母發音表（例如 `A -> ei`, `B -> bi`, `C -> xi`, `E -> yi`, `O -> ou`, `S -> aisi`, `U -> you`, `V -> wei`, `W -> dabulyu`）以及常見音節規則（如 `CoWoS -> kouwosi`）。新增英文詞條入庫時，自動產生對應的中文近似拼音存入 `phonetic_pinyin`，解決 ASR 將英文縮寫聽成中文字的檢索斷層。
* **單字詞保護機制**：長度僅有 **1 個中文字**或 **2 個英文字母以下**的短詞（如「矽」、「雲」、「AI」），**禁止使用拼音模糊匹配**，僅允許透過「完整複合詞（如『矽光子』）」或「明確的已知誤聽組」觸發檢索，避免一般日常用字被過度召回。
* **候選詞數量硬上限**：Stage 3 送入 LLM 的候選詞嚴格限制於 **Top 25 至 30 筆**以內，確保 LLM 注意力集中且推論延遲穩定。

---

## 五、規格驗收測試案例（Acceptance Criteria）

AI Agent 完成系統建置後，須通過以下三項閉環驗收測試：

1. **冷啟動同音校正測試**
   * **前置條件**：詞庫預先存入標準詞 `CPO`（拼音含 `xipiou`，別名為空）。
   * **輸入**：三份將該詞誤聽為「西批歐」的模擬初稿。
   * **預期結果**：Stage 3 透過音韻映射成功召回 `CPO`；Stage 4 LLM 輸出 `CPO` 並將「西批歐」寫入 `glossary_aliases`（`source = 'llm_auto'`）。
2. **人工糾正新詞學習測試**
   * **前置條件**：詞庫中原本**沒有** `SoIC` 一詞。
   * **操作**：當 LLM 輸出「搜艾西」，測試者呼叫 `submit_human_correction` 提交人工修正稿將其改為 `SoIC`。
   * **預期結果**：系統自動擷取 `("搜艾西" -> "SoIC")`、於 `glossary_terms` 自動建檔 `SoIC`，並在 `glossary_aliases` 建立 `is_verified = 1` 的別名紀錄。
3. **跨次轉錄演進驗證**
   * **操作**：承測試 2，再次執行相同領域的新轉錄任務。
   * **預期結果**：
     1. Stage 1 `build_pre_asr_prompts` 輸出的提示詞中已包含 `SoIC`。
     2. 若任一初稿再次出現「搜艾西」，Stage 3 以精確別名命中（分數 1.0）排入候選清單第一順位，且 Stage 4 無須人工介入即直接輸出 `SoIC`。