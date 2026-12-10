# 規格書：多引擎語音轉錄、逐段融合校正與自我演化詞庫（Mac／Colab 共用管線）

- 日期：2026-12-10
- 狀態：定案（2026-12-10）
- 取代：`docs/specs/2026-10-19-mlx-pyannote-meeting-pipeline-design.md` 的 §3.1–3.3、§3.6、§4（語音辨識、對齊、資料流）；其餘章節（字幕條切分、顯示名稱、防覆寫、總結格式）仍有效，本文以「沿用」標示。
- 來源：`docs/code_artifact.md`（v1.0 原始構想，保留作為背景；本文修正其中與實測不符之處）
- 決策紀錄：`docs/adr/0001-cloud-summary-by-default.md`、`docs/adr/0002-pluggable-llm-and-privacy-switch.md`
- 用語：依 `GLOSSARY.md`（本次新增 Segment、Engine、Timing Engine、Ensemble、Glossary Term、Alias、Provider）

## 1. 核心意圖

1. **兩條線同一套策略**：Mac（MLX）與 Colab（CUDA）跑同一個 Python 套件 `pipeline/`，改一處兩邊生效；平台差異只存在於引擎轉接層。
2. **多引擎互補**：三個異質 ASR 引擎對同一段音訊各出一份文字，由 LLM 逐段融合，降低單一模型的系統性錯誤（如「資安」→「治安」）。
3. **專業詞彙自我改進**：每次 LLM 校正與人工審閱都回寫共用詞庫，下次轉錄時事前注入引擎、事後供 LLM 檢索，讓同一個錯誤不需要人工改第二次。
4. **人與 AI agent 共用**：CLI 為 agent 設計（結構化輸出、無互動）；HTTP API 預留給人類用的前端。

## 2. 隱私邊界

- 錄音、說話者辨識、ASR 一律在使用者控制的硬體上執行（Mac 本機或使用者自己的 Colab VM）。
- **LLM 步驟（融合校正、總結）依所選 Provider 決定是否上雲。** 每個 Provider 標記為 `local` 或 `cloud`（§8）。
- **隱私開關** `privacy = "local-only" | "allow-cloud"`：`local-only` 時選到任何 `cloud` Provider 一律在處理前以結束碼 2 拒絕。CLI 旗標 `--local-only`；舊旗標 `--no-summary` 保留為「跳過總結」原意，不等於 `--local-only`。
- **Colab 固定 `local-only`**：只使用 Colab VM 上自行載入的模型（現為 llama-server + Qwen4-35B-A3B GGUF）。
- **共用 PostgreSQL 只存詞庫**（標準詞、別名、統計），不存任何會議內容；任務、逐字稿與含上下文的稽核紀錄只存在使用者本機。
- 公開 repo：會議內容、轉錄稿、報告、docx 一律 gitignore（見 `.gitignore`）。

## 3. 目標、非目標、反目標

### 目標
- 一條流程：說話者辨識 → Segment 切分 → N 個 Engine 逐段轉錄 → 計時投影 → 批次 LLM 融合校正 → 匯出 → 總結。
- Engine 數量 1..N 可設定；任一 Engine 失敗，只要 ≥1 份成功即繼續。
- 詞庫閉環：事前注入（Stage 1）、事後檢索（Stage 3）、雙軌回寫（Stage 5）。
- Colab 只當 GPU 轉錄工人，以檔案（`asr_prompts.json` → `raw_asr.json`）與 Mac 交換。
- 產出 `.srt`、`_transcript.md`、`_summary.md`、`_ensemble_report.md`，可選 `--docx`。

### 非目標（本版）
- 前端 UI（僅預留 HTTP API）、真正的登入與權限、即時串流。
- `en`／`ja` 的詞庫校正（資料表保留 `language` 欄位）。
- Colab 連線 PostgreSQL。

### 反目標（出現即判定失敗）
- LLM 校正改寫講者口語句構，或在三稿皆無相近發音時插入詞庫詞（幻覺）。
- 未驗證別名直接觸發文字替換或進入 ASR 提示詞。
- 任何會議內容（逐字稿片段、context_snippet）寫入共用 PostgreSQL。
- `local-only` 下有任何資料送往 `cloud` Provider。
- 沿用：覆寫既有輸出、留下空白或殘缺總結檔、兩個以上大型模型同時佔用記憶體（Mac 依 M0 實測可放寬，見 §5.3）。

## 4. 資料流

```
[錄音] ─► 1. FFmpeg 正規化（沿用 audio.normalized_audio_wav，16 kHz mono）
   │
   ▼ 2. 說話者辨識（預設 Nemotron-3；可選 pyannote community-1／3.1／none）→ 釋放
[Speaker Turns]
   │
   ▼ 3. Segment 切分：同一說話者、間隔 ≤ 1.5 s 合併，單段 ≤ 28 s，前後補 150 ms；
   │    說話者辨識失敗 → 依靜音切 28 s 段（無說話者，標 SPEAKER_00）
[Segments]
   │
   ▼ 4. Stage 1 事前注入：詞庫 → asr_prompts.json（各 Engine 專屬提示詞）
   ▼ 5. Stage 2 多引擎轉錄：每個 Engine 跑完全部 Segment 再釋放 → raw_asr.json
   │        （Colab 路徑：Mac 匯出 asr_prompts.json → Colab 執行 → 帶回 raw_asr.json）
   ▼ 6. Stage 3 詞庫檢索：每批 Segment 的 N 份文字 → 拼音流 → Top-K 候選詞
   ▼ 7. Stage 4 批次融合校正：每批約 10 段 + 前後各 1 段上下文 → LLM JSON
   │        → 軌道 A 自動回寫（§9）
   ▼ 8. 計時投影：融合文字對齊回 Timing Engine 的單字時間（§6）→ Words
   ▼ 9. 字幕條切分與匯出（沿用 aligner.chunk_subtitles、exporters）
   ├─► .srt  ├─► _transcript.md  ├─► _ensemble_report.md  └─► (--docx)
   ▼ 10. 總結（Provider 可選，沿用 summarizer 的格式與暫存檔換名規則）
   │
   ▼ 11. 人工審閱：使用者修改 _transcript.md → `learn` → 軌道 B 回寫（§9）
```

`--local-only` 且未設定 `local` Provider 時，步驟 6–7 改為「僅以已驗證別名做規則式替換」，步驟 10 跳過。

## 5. Engine（ASR 引擎）

### 5.1 轉接介面

```python
class AsrEngine(Protocol):
    name: str                      # "cohere" | "breeze" | "qwen3" | "whisper"
    supports_biasing: bool
    supports_word_timestamps: bool
    def load(self) -> None: ...
    def transcribe(self, segments: list[SegmentAudio], prompt: EnginePrompt | None,
                   language: str | None) -> list[EngineResult]: ...
    def release(self) -> None: ...
```

`EngineResult(segment_id, text, words: list[WordToken] | None, error: str | None)`。重型 import 延遲在 `load()` 內（沿用現有慣例，非目標平台也能 import 套件、測試以替身 Engine 隔離）。

### 5.2 Engine 一覽（M0 實測確認，見 `docs/notes/2026-12-10-m0-mac-engine-findings.md`）

| Engine | Mac 路徑 | Colab 路徑 | 詞彙提示 | 時間戳記 |
|---|---|---|---|---|
| `cohere`（`CohereLabs/cohere-transcribe-2.0`） | `mlx-audio>=0.6.10`（`nativ-community/cohere-transcribe-2.0-bf16`） | transformers `AutoModelForSpeechSeq2Seq` | **不支援**（`generate()` 無 prompt 參數） | 原生**字元級**（CJK 每字一筆、英文字母各一筆，約 80 ms 精度）；輸出簡體 |
| `breeze`（`MediaTek-Research/Breeze-ASR-25`） | `mlx-whisper` + `Maxkuo/Breeze-ASR-25-mlx-q8`（現成版為 Q8；bf16 需以 mlx-whisper convert 自行轉換，ticket 16 評估）；transformers MPS 慢約 2× | transformers pipeline | Whisper `initial_prompt`（≤ 200 tokens；M0 A/B 4/4 術語改善） | 單字級（僅 mlx-whisper `word_timestamps=True`；transformers MPS 不回傳 word offset）；原生繁體 |
| `qwen3`（`Qwen/Qwen3-ASR-1.7B`） | `qwen3-asr-mlx>=0.3.0` + `mlx-community/Qwen3-ASR-1.7B-bf16`（`transcribe(path, language=, context=)`） | transformers `Qwen3ASRForConditionalGeneration` | `context` 參數（M0 A/B 3/4 術語改善，同音的「數發部」無效） | 無（只有全文）；輸出簡體 |
| `whisper`（`mlx-community/whisper-large-v3-turbo`） | `mlx-whisper`（現行） | 不提供 | `initial_prompt` | 單字級 |

授權皆為 Apache 2.0（Whisper 為 MIT）。

### 5.3 執行策略

- 設定檔 `ensemble = ["cohere", "breeze", "qwen3"]`（預設）、`timing_engine = "cohere"`。
- Mac（M5 Max 128 GB）：MLX 原生 bf16、不量化；每個 Engine 跑完全部 Segment 才釋放。三個 Engine 以獨立子程序並行（`engine_concurrency = 3` 為 Mac 預設；M0 實測並行比依序快約 37%，三模型合計約 12 GB）；`engine_concurrency = 1` 為依序。
- Colab：依 VRAM 選 dtype 與 batch size（沿用 notebook `_get_gpu_profile`），依序載入與釋放。
- 所有 Engine 輸出一律經 OpenCC `s2tw` 轉繁（`language` 為 zh 時；2026-12-11 ticket 20 改為只轉字形不換詞，於 `read_raw_asr` 讀入時統一轉換，檔案保留原始輸出），並套用 `hallucination.is_hallucination` 過濾。

### 5.4 Stage 1 事前提示詞編譯（修正 code_artifact §3.2）

- 排序：`priority_weight * ln(hit_count + 2)`，僅取 `status='active'` 的標準詞與其 `is_verified=1` 的別名所指向之標準詞。
- `cohere`：不注入（不支援）。
- `breeze`／`whisper`：前文延續格式，禁止祈使句，tokenizer 計算 ≤ 200 tokens，超過時從低分詞開始截斷：
  `繁體中文逐字稿。相關專業術語包含：資安署、數發部、資通系統、共契、GCB。`
- `qwen3`：system 訊息，30–45 詞：
  `請將此音訊逐字轉錄為繁體中文，勿自行增刪語句。若聽見同音或近音專有名詞，請優先參考以下詞彙：{詞彙清單}。`
- 編譯結果寫成 `asr_prompts.json`（§7.1），Mac 與 Colab 都只讀這個檔，不直接讀資料庫。

## 6. 說話者辨識與計時

- 後端可切換：`nemotron3`（預設，`nvidia/Nemotron-3-Diarization`，無需 token）、`pyannote-community-1`（`pyannote.audio>=4`，需 `HF_TOKEN`）、`none`。舊的 `pyannote-3.1`（pyannote 3.x）後端移除：M0 確認 pyannote 4 在 Mac 可用，且 4.x 下 3.1 的 PLDA 同樣需要 community-1 授權，保留無益；`pyproject.toml` 的 `torch<2.6`、`torchaudio<2.6`、`huggingface_hub<1.0`、`speechbrain<1.1` 上限隨之移除（ticket 16）。
- Nemotron-3 在 Mac 以 `.to("mps")` 載入（`device_map` 不可用），transformers 5.x 用 `dtype=` 取代已棄用的 `torch_dtype=`。
- Speaker Label 格式沿用 `SPEAKER_XX`；Display Name 只在匯出時套用（沿用）。
- **計時投影**：Segment 的融合文字與 Timing Engine 的 Words 做字元級對齊（兩者先 OpenCC 正規化、去標點，以 `difflib.SequenceMatcher`）：
  - 相同或替換的字元繼承對應 Word 的時間；插入的字元在前後已知時間之間線性內插。
  - Timing Engine 失敗或無單字時間時，退回依 Text Unit 數在 Segment 起訖之間比例分配。
- 投影後的 Words 帶入 Segment 的 Speaker Label，直接交給現有 `aligner.chunk_subtitles` 與 `exporters`；逐字對齊說話者（舊 `assign_speakers`）不再用於主流程。

## 7. 交換格式

### 7.1 `asr_prompts.json`（Mac → Colab；不含會議內容）

```json
{
  "schema_version": 1,
  "domain_tag": "資安",
  "language": "zh",
  "generated_at": "2026-12-10T15:00:00+08:00",
  "prompts": {"breeze": "繁體中文逐字稿。相關專業術語包含：…", "qwen3": "請將此音訊…", "cohere": null},
  "terms": [{"term_id": 1, "canonical_term": "資安署"}]
}
```

### 7.2 `raw_asr.json`（Engine 輸出；含會議內容，gitignore）

```json
{
  "schema_version": 1,
  "recording": "meeting.m4a",
  "language": "zh",
  "diarization_backend": "nemotron3",
  "asr_prompts_ref": {"domain_tag": "資安", "generated_at": "…"},
  "segments": [
    {"segment_id": 1, "start": 0.0, "end": 27.4, "speaker": "SPEAKER_00",
     "results": {
       "cohere": {"text": "…", "words": [{"word": "請", "start": 0.12, "end": 0.30}], "error": null},
       "breeze": {"text": "…", "words": null, "error": null},
       "qwen3":  {"text": null, "words": null, "error": "timeout"}
     }}
  ],
  "engines": {"cohere": {"model": "…", "runtime": "mlx-audio 0.6.10", "seconds": 312.5}}
}
```

`raw_asr.json` 是兩條線的唯一接點：Mac 本機轉錄、Colab 轉錄、未來任何 ASR 後端都產出它；之後的步驟只讀它。傳遞方式：手動上傳／下載，或 Mac 呼叫 Colab notebook 的 FastAPI（`POST /api/v1/transcribe`，附 `asr_prompts.json`，回 `raw_asr.json`）。

## 8. LLM Provider

- 介面：`complete(system: str, user: str, json_schema: dict | None) -> str`；屬性 `name`、`locality: "local" | "cloud"`、`max_prompt_bytes`。
- 內建：

| Provider | 呼叫方式 | locality | 備註 |
|---|---|---|---|
| `agy` | `agy -p`（沿用 summarizer 的 quirks：argv 傳 prompt、`stdin=DEVNULL`、≤ 100,000 bytes、`--print-timeout 5m`、空輸出視為失敗） | cloud | 無原生 JSON Schema，以 prompt 要求 JSON 後驗證 |
| `claude` | `claude -p --output-format json` | cloud | |
| `codex` | `codex exec` | cloud | |
| `openai-compat:<base_url>` | OpenAI Chat Completions，`response_format={"type":"json_schema",…}` | 依網址：localhost／127.0.0.1／Colab 本機 → local，其他 → cloud（可在設定檔覆寫） | 本機 llama-server（Metal／CUDA）、外部 API 服務 |
| `local:<model_path>` | 程式內載入 GGUF（llama-server 子程序） | local | Mac 可跑與 Colab 相同的 Qwen4-35B-A3B |

- 選擇：`--llm` 統一指定；`--correction-llm`、`--summary-llm` 覆寫。Mac 預設 `agy`（ADR 0001），Colab 預設 `openai-compat:http://127.0.0.1:8081/v1`。
- JSON 驗證失敗：同批次重試 1 次；仍失敗則該批次各 Segment 退回「最佳單一 Engine 文字 + 已驗證別名替換」，並在報告中標記。

### 8.1 批次融合校正（Stage 3–4）

- 每批約 10 個 Segment（依 Provider 的 `max_prompt_bytes` 自動縮小），另附前後各 1 段「僅供上下文、不得修改」。
- 每批獨立檢索 Top-K（預設 25、上限 30）候選詞；檢索規則沿用 code_artifact §4.3（字母發音映射、單字詞保護、候選上限），拼音以 `pypinyin` 無調號產生，僅 `language=zh` 啟用。
- System prompt 與 user prompt 範本存放於 `pipeline/prompts/`（§11.3），內容沿用 code_artifact §3.3，並改為逐段輸出：

```json
{
  "segments": [
    {"segment_id": 12,
     "corrected_text": "…",
     "applied_corrections": [
       {"term_id": 3, "wrong_span": "治安署", "canonical_term": "資安署", "confidence": 0.95,
        "reason": "Breeze 為資安署，上下文為資安業務"}
     ]}
  ]
}
```

- `context_snippet`（前後各 15 字）由程式依 `corrected_text` 計算，不要求 LLM 產出。

## 9. 詞庫與雙軌回寫

### 9.1 儲存分層

| 資料 | 位置 | 內容 |
|---|---|---|
| `glossary_terms`、`glossary_aliases` | **共用 PostgreSQL**（開發：docker compose；測試與單機：SQLite） | 只有詞彙與統計 |
| `transcription_jobs`、`correction_logs` | **使用者本機** SQLite（`~/.local/share/meeting-stt/jobs.db`） | 含會議內容 |
| `raw_asr.json`、逐字稿、報告 | 使用者本機輸出目錄 | 含會議內容 |

存取一律經 repository 介面（`GlossaryRepo`、`JobRepo`），由連線字串決定後端。

### 9.2 Schema 變更（相對 code_artifact §二）

- `glossary_terms`：新增 `language TEXT NOT NULL DEFAULT 'zh'`、`created_by TEXT NOT NULL`；唯一鍵改為 `(canonical_term, domain_tag, language)`。
- `glossary_aliases`：新增 `created_by TEXT NOT NULL`。
- `transcription_jobs`：`raw_t1_cohere／raw_t2_breeze／raw_t3_qwen` 改為 `raw_asr_path TEXT`（N 個 Engine 不固定欄位）；新增 `output_stem`、`transcript_path`。
- `correction_logs`：只在本機；新增 `segment_id INTEGER`、`engine_votes TEXT`（JSON，各 Engine 在該位置的原文）。
- PostgreSQL 版本以 migration 管理（`pipeline/glossary/migrations/`）；SQLite 與 PostgreSQL 共用同一組 SQL（避免方言特有語法）。

### 9.3 回寫規則

| | 軌道 A：LLM 自動（`llm_auto`） | 軌道 B：人工（`human_diff`） |
|---|---|---|
| 觸發 | Stage 4 回傳後 | `meeting learn <transcript>` 或 `PUT /jobs/{id}/final` |
| 門檻 | `confidence ≥ 0.85` 且 wrong/canonical 拼音相似度 ≥ 0.75 | 通過 code_artifact §4.2 的長度（≤ 12 字）與贅詞過濾 |
| 寫入 | 別名 `is_verified=0`；同一別名 `occurrence_count ≥ 3` 自動升為 1；詞條 `hit_count+1` | 別名 `is_verified=1`；詞條 `hit_count+1`、`priority_weight+0.5` |
| 新詞 | 不建立 | 依 code_artifact §4.2 情況二建立（預設 `status='candidate'`） |
| 用途 | **未驗證別名只進 Stage 3 候選清單，不觸發替換、不進 Stage 1** | 已驗證別名進 Stage 1 排序與規則式替換 |

- 每筆寫入記錄 `created_by`（設定檔 `user`）；提供 `meeting glossary revoke --by <user> --since <date>` 撤回。
- 人工 diff 的比較基準是 `transcription_jobs.llm_corrected_text`（依 Segment 對齊），不是 Engine 原文。

### 9.4 種子詞庫

第一版只建 `domain_tag='資安'`、`language='zh'`，30–50 詞，來源為 2026-12-10 test3 三模型比對的校正結果（如資安署、數發部、資通系統、共契、GCB、VANS、EOS、ISMS、防護基準、主導稽核員、新進人員、育嬰假、留職停薪、管考系統），以 `meeting glossary import seeds/資安.csv` 匯入（`source='manual_seed'`、`is_verified=1`）。種子檔不含會議內容，可進 git。

## 10. 介面

### 10.1 CLI（agent 優先）

```bash
meeting transcribe <錄音> [--engines cohere,breeze,qwen3] [--timing-engine cohere]
                         [--diarization nemotron3] [--domain 資安] [-l zh]
                         [--llm agy] [--correction-llm …] [--summary-llm …]
                         [--local-only] [--no-summary] [--docx] [--json]
meeting export-prompts --domain 資安 -o asr_prompts.json        # 給 Colab
meeting import-raw raw_asr.json [其餘同 transcribe 的後段參數]     # Colab 結果帶回
meeting learn out/x_transcript.md [--json]                       # 軌道 B
meeting summarize out/x_transcript.md [--summary-llm …]          # 取代 --summarize-only
meeting glossary {import,list,add,revoke,stats} …
meeting serve [--host 127.0.0.1 --port 8000]                     # HTTP API
```

- `meeting_pipeline.py <錄音>` 與 `--summarize-only` 保留為相容入口，對應 `transcribe`／`summarize`。
- `--json`：stdout 只輸出一個 JSON 物件（輸出路徑、各 Engine 狀態、校正筆數、警告）；進度與人類訊息一律 stderr。
- 不提示互動輸入；缺參數即失敗。
- 結束碼：0 成功；1 部分失敗但已保留輸出（如總結或部分 Engine 失敗）；2 參數或設定錯誤（含隱私開關拒絕），在建立輸出目錄前拒絕；3 所有 Engine 失敗。

### 10.2 HTTP API（預留給前端）

| 方法 | 路徑 | 用途 |
|---|---|---|
| `POST` | `/api/v1/jobs` | 上傳錄音（或 `raw_asr.json`）建立任務 |
| `GET` | `/api/v1/jobs/{id}` | 任務狀態、輸出路徑 |
| `GET` | `/api/v1/jobs/{id}/segments` | 逐段：各 Engine 原文、校正稿、applied_corrections |
| `PUT` | `/api/v1/jobs/{id}/final` | 送出人工定稿（逐段），觸發軌道 B |
| `GET` | `/api/v1/glossary/terms` | 詞庫查詢 |
| `POST` | `/api/v1/transcribe` | 僅 Colab 工人：`asr_prompts.json` + 錄音 → `raw_asr.json` |

CLI 與 API 都只是 `pipeline/` 服務層的薄包裝；Colab notebook 現有 FastAPI／Gradio 改為呼叫同一服務層。

### 10.3 設定檔

`meeting_stt.toml`（依序讀取：`--config`、`./meeting_stt.toml`、`~/.config/meeting-stt/config.toml`；CLI 旗標優先）：

```toml
user = "kih"
privacy = "allow-cloud"          # 或 "local-only"
ensemble = ["cohere", "breeze", "qwen3"]
timing_engine = "cohere"
diarization = "nemotron3"
domain = "資安"
llm = "agy"
glossary_url = "postgresql://meeting:***@localhost:5432/glossary"   # 密碼以環境變數 MEETING_GLOSSARY_URL 覆寫
jobs_db = "~/.local/share/meeting-stt/jobs.db"
```

## 11. 輸出

1. `.srt`、`_transcript.md`：格式沿用舊規格 §5.2、§5.3。
2. `_summary.md`：沿用 §5.5；Provider 可選。
3. `_ensemble_report.md`（**程式統計，不由 LLM 自由發揮**）：各 Engine 成功率與耗時、每個 Engine 被校正的字數比例、命中的詞庫詞與次數、新增別名（軌道 A）、失敗退回的批次、`[?]` 數量。
4. `--docx`：以 `pypandoc_binary` 將上述 Markdown 各轉一份 `.docx`。
5. 防覆寫：輸出組新增 `_ensemble_report.md`、`.docx` 一起納入 `outputs.allocate_output_set` 的「全部不存在」判斷。

### 11.3 Prompt 集中

`pipeline/prompts/`：`asr_breeze.txt`、`asr_qwen3.txt`、`correction_system.md`、`correction_user.md`、`summary.md`。`summarizer.py` 與 Colab 都從這裡讀；`colab/prompt.md` 改為引用此處。

## 12. 驗收

沿用 code_artifact §五 的三個閉環測試（冷啟動同音校正、人工糾正新詞、跨次演進），並新增：

1. **兩線一致**：同一份 `raw_asr.json` 在 Mac 與 Colab 執行 `import-raw` 的融合輸入（候選詞、批次切分、prompt）位元組相同。
2. **Engine 降級**：任一 Engine 拋錯時，報告標示失敗、仍產出逐字稿，結束碼 1；全部失敗結束碼 3。
3. **隱私開關**：`--local-only --llm agy` 在建立輸出目錄前以結束碼 2 拒絕；`--local-only` 未設 local Provider 時只做規則式替換、無任何子程序或網路呼叫（以替身驗證）。
4. **未驗證別名不替換**：`is_verified=0` 的別名出現在初稿時，規則式替換不改字，且不出現在 `asr_prompts.json`。
5. **共用庫無會議內容**：完整跑一次後，PostgreSQL 所有資料表不含任何長度 > 12 字的逐字稿片段。
6. **計時投影**：融合文字比 Timing Engine 多／少字時，所有 Word 時間單調不減且落在 Segment 起訖內；SRT 符合舊規格的字幕條規則。
7. **Colab 薄化**：notebook 不含 pipeline 邏輯，只有安裝、設定與呼叫 cell。

## 13. M0 實測後仍待確認

M0 已確認 Engine 可用性、詞彙提示、並行策略、Nemotron-3 與 pyannote 4（見實測紀錄）。仍待確認：

- **真實會議音訊的品質**：M0 只用 macOS `say` 合成語音（每段 15–20 秒），術語正確率與 Nemotron-3 的切換點準確度不能代表真實會議；須以一段本機真實錄音（不進版控）重做 A/B。
- **Qwen4-35B-A3B 在真實會議批次上的校正品質**：M0 已確認 Mac llama-server（Metal）可跑，53 t/s（冷）／88 t/s（暖），json_schema 生效；但只用合成短句測過。
- **Breeze bf16 自行轉換**是否比現成 Q8 版準確，值不值得多佔記憶體。
