# Meeting Pipeline（多引擎會議轉錄、LLM 校正與自我演進詞庫）

把一段已錄好的會議錄音，轉成**附說話者標籤的 `.srt` 字幕**、**繁體逐字稿 `_transcript.md`**、**引擎比對報告 `_ensemble_report.md`** 與 **AI 會議總結 `_summary.md`**。

## 開源授權與第三方聲明

© 2026 takahope。MeetingSTT 自有程式碼使用 [MIT License](LICENSE)，歡迎使用、修改、分享及商業利用，散布時請保留授權與著作權聲明。第三方程式與資料依各自授權提供。

- [第三方聲明與來源](THIRD_PARTY_NOTICES.md) · [模型與詞典](MODEL_LICENSES.md) · [參與開發](CONTRIBUTING.md) · [安全回報](SECURITY.md)
- 桌面版可於「工作台 → 關於與開源授權」離線查閱。請至 [GitHub Releases](https://github.com/takahope/meeting_stt/releases) 下載同版本的授權及第三方原始碼附件。發布前請閱讀[打包與授權驗收指南](docs/notes/desktop-installer-guide.md)。

同一套 `pipeline/` 套件同時跑在兩個地方：

- **Mac（Apple Silicon，主控端）**：MLX 在本機跑多個語音辨識引擎、LLM 校正、詞庫學習與總結。
- **Google Colab（GPU 工人）**：只負責轉錄，產出 `raw_asr.json` 帶回 Mac 處理；Colab 不連資料庫、不呼叫雲端 LLM。

---

## 運作方式

```
錄音 ──► 說話者辨識（Nemotron-3）──► 切成 ≤ 28 秒的 Segment
     ──► N 個 ASR 引擎各自轉錄（cohere / breeze / qwen3 …，可帶詞庫提示詞）
     ──► raw_asr.json
     ──► 規則式別名替換（只用「已驗證」別名）
     ──► LLM 批次融合校正（交叉比對各引擎初稿 + 候選詞庫）──► 軌道 A：自動回寫可信的新別名
     ──► 以 Timing Engine 的逐字時間投影出字幕時間軸
     ──► .srt、_transcript.md、_ensemble_report.md、（選用）_summary.md、.docx
人工修改 _transcript.md ──► meeting learn ──► 軌道 B：把你的修正寫回詞庫，下次自動套用
```

**錯字越改越少**：每次人工修正都會讓詞庫多學到「哪個錯聽法對應哪個正確詞」。下一次轉錄時，這些詞會先寫進 ASR 的提示詞，初稿裡若又出現同樣的錯聽，規則式替換也會直接改對。

---

## 系統需求

- **硬體**：Apple Silicon Mac。三引擎並行加上本機 LLM 校正很吃記憶體，建議 64 GB 以上（開發機為 M5 Max 128 GB）。
- **系統工具**：
  - `ffmpeg`（音訊轉碼）
  - `python@3.12`（Homebrew 安裝；系統內建的 Python 3.9 不相容）
  - `llama.cpp`（選用，本機 LLM 校正／總結用）
  - Antigravity CLI `agy`、`claude`、`codex`（選用，雲端 LLM）
  - Docker（選用，多人共用 PostgreSQL 詞庫）
- **Hugging Face**：模型首次使用時自動下載。預設的說話者辨識 Nemotron-3 不需要 token；若改用 pyannote，需先接受 [pyannote/speaker-diarization-community-1](https://huggingface.co/pyannote/speaker-diarization-community-1) 的條款。

---

## 安裝

```bash
brew install ffmpeg python@3.12
brew install llama.cpp                 # 選用：本機 LLM

python3.12 -m venv .venv
source .venv/bin/activate
pip install -e ".[mac,docx,dev]"
```

可選的額外依賴（extras）：

| extra | 用途 |
|---|---|
| `mac` | MLX 引擎（mlx-whisper、mlx-audio、qwen3-asr-mlx）、Nemotron-3、pyannote 4 |
| `docx` | `--docx` 轉檔（pypandoc_binary） |
| `serve` | `meeting serve` HTTP 審閱 API（fastapi、uvicorn） |
| `glossary-pg` | PostgreSQL 詞庫（psycopg） |
| `colab` | Colab CUDA 引擎（只在 Colab 安裝） |
| `dev` | 測試 |

設定 Hugging Face Token（只有 pyannote 需要）：
```bash
export HF_TOKEN="hf_"
```
*(亦可在執行指令時以 `--hf-token` 傳入，或透過 `huggingface-cli login` 登入快取)*

---

## 快速開始

```bash
source .venv/bin/activate

# 1. 建立詞庫並匯入資安種子詞（只需一次）
meeting glossary --url sqlite:///$HOME/.local/share/meeting-stt/glossary.db \
  --domain 資安 import seeds/資安.csv

# 2. 轉錄 + 本機 LLM 校正 + 詞庫學習（資料完全不離開本機）
meeting transcribe meeting.m4a \
  --glossary-url sqlite:///$HOME/.local/share/meeting-stt/glossary.db \
  --correction-llm local:$HOME/models/Qwen4-35B-A3B-GGUF/UD-Q4_K_XL/Qwen4-35B-A3B-UD-Q4_K_XL-00001-of-00002.gguf \
  --local-only --no-summary --docx

# 3. 打開 meeting_transcript.md 修正錯字，存檔後讓詞庫學習
meeting learn meeting_transcript.md \
  --glossary-url sqlite:///$HOME/.local/share/meeting-stt/glossary.db
```

把常用設定寫進設定檔，就不必每次都打一長串（見[設定檔](#設定檔)）。

> [!IMPORTANT]
> `meeting glossary import` 一定要加 `--domain 資安`。沒加的話詞條會被歸到 `general`，轉錄時以「資安」查詢會一個詞都找不到。

---

## 1. 轉錄（Mac）

```bash
meeting transcribe meeting.m4a [選項]
```

支援 `.m4a`、`.mp3`、`.mp4`、`.wav` 等 FFmpeg 可讀的格式。進度訊息印在 stderr。

| 選項 | 說明 |
|---|---|
| `-l zh\|en\|ja\|auto` | 語言，預設 `zh` |
| `--speakers "SPEAKER_00=王經理,SPEAKER_01=李工程師"` | 匯出時把說話者標籤換成真實姓名 |
| `--num-speakers N` | 已知人數時可提升說話者辨識準確度 |
| `--output-dir DIR` | 輸出資料夾，預設與錄音檔同目錄 |
| `--no-summary` | 不產生會議總結 |
| `--docx` | 逐字稿、比對報告、總結各多轉一份 `.docx` |
| `--json` | stdout 只輸出一個 JSON 物件（給 AI agent 或腳本用） |

模型與 LLM 的選項見下兩節。

### 結束碼

| 碼 | 意義 |
|---|---|
| `0` | 全部成功 |
| `1` | 部分失敗但已保留輸出（例如某個引擎失敗、LLM 批次退回、總結失敗） |
| `2` | 參數或設定錯誤（含隱私開關拒絕），在建立輸出目錄前就停止 |
| `3` | 所有引擎都失敗，沒有任何輸出 |

---

## 2. 模型選擇

### ASR 引擎（`--engines`）

預設 `cohere,breeze,qwen3`，三個一起跑、交叉比對。可以只選其中幾個，例如 `--engines breeze,qwen3`。

| 名稱 | Mac 模型（MLX） | Colab 模型（CUDA） | 特性 |
|---|---|---|---|
| `cohere` | `nativ-community/cohere-transcribe-2.0-bf16` | `CohereLabs/cohere-transcribe-2.0` | 標點完整；Mac 上有字元級時間，是預設的 Timing Engine；不吃提示詞 |
| `breeze` | `Maxkuo/Breeze-ASR-25-mlx-q8` | `MediaTek-Research/Breeze-ASR-25` | 台灣繁體直出、術語最準；吃詞庫提示詞 |
| `qwen3` | `mlx-community/Qwen3-ASR-1.7B-bf16` | `Qwen/Qwen3-ASR-1.7B-hf` | 吃詞庫提示詞；無逐字時間 |
| `whisper` | `mlx-community/whisper-large-v3-turbo` | — | 備用 |

- Cohere 與 Qwen3 常輸出簡體。讀入 `raw_asr.json` 時會統一以 OpenCC `s2tw` 轉成繁體，只轉字形、不改用詞：「数据中心」會轉成「數據中心」，不會被改寫成「資料中心」。詞庫的規則式替換因此對三個引擎都有效。`raw_asr.json` 檔案本身保留引擎原始輸出。
- `--timing-engine ENGINE`：字幕時間軸以哪個引擎的逐字時間為準，預設 `cohere`。該引擎沒有逐字時間時，會改用按字數比例分配。
- `--engine-concurrency N`：Mac 上同時跑幾個引擎，預設 `3`（實測比依序執行快約 37%）。記憶體吃緊時設 `1`。
- `--asr-prompts asr_prompts.json`：指定提示詞檔；沒指定但有詞庫時會自動由詞庫編譯（見[第 4 節](#4-詞庫錯字修正學習)）。

### 說話者辨識（`--diarization`）

| 名稱 | 說明 |
|---|---|
| `nemotron3`（預設） | NVIDIA Nemotron-3-Diarization，不需 HF token |
| `pyannote-community-1` | pyannote 4，需 HF token 並接受模型條款 |
| `none` | 不做說話者辨識，改依靜音切段 |

---

## 3. LLM：錯字校正與會議總結

LLM 有兩個用途，可以各自指定 Provider：

- **校正**（`--correction-llm`）：交叉比對各引擎初稿，參考詞庫修正同音錯字、漏字與斷句。
- **總結**（`--summary-llm`）：產生「會議核心摘要／關鍵決議事項／待辦事項表」。

`--llm SPEC` 同時設定兩者；個別旗標優先。

| Provider 規格 | 位置 | 說明 |
|---|---|---|
| `local:/path/model.gguf` | 本機 | 自動啟動 llama-server（Metal），用完自動關閉。分片模型指向 `-00001-of-0000N.gguf` ；融合校正預設關閉思考模式、會議總結預設開啟（見下方） |
| `openai-compat:http://localhost:8080/v1` | 視網址而定 | 任何 OpenAI 相容 API（自架的 llama-server、vLLM 等） |
| `profile:<name>` | 依設定 | 具名 Provider 設定檔（見下方） |
| `agy`、`agy:<model>` | 雲端 | Antigravity CLI |
| `claude` | 雲端 | Claude Code CLI（`claude -p`） |
| `codex` | 雲端 | Codex CLI（`codex exec`） |

建議的本機模型：`unsloth/Qwen4-35B-A3B-GGUF` 的 `UD-Q4_K_XL`（約 34 GB，M5 Max 上 53–88 tokens/s）。

```bash
# 校正用本機模型、總結用 agy
meeting transcribe meeting.m4a \
  --correction-llm local:$HOME/models/Qwen4-35B-A3B-GGUF/UD-Q4_K_XL/Qwen4-35B-A3B-UD-Q4_K_XL-00001-of-00002.gguf \
  --summary-llm agy
```

### 具名 Provider 設定檔（`profile:<name>`）

在 `meeting_stt.toml`（或 `~/.config/meeting-stt/config.toml`）中定義具名 Provider：

```toml
llm = "profile:lmstudio"
correction_llm = "profile:lmstudio"
summary_llm = "agy"

[providers.lmstudio]
kind = "openai-compat"
base_url = "http://localhost:1234/v1"
model = "qwen3-14b"
api_key_env = "LMSTUDIO_KEY"   # 選填：指定存放金鑰的環境變數名稱
locality = "local"             # 選填：覆寫位置判定（local 或 cloud）
```

CLI 與 HTTP API 均可使用 `profile:lmstudio` 規格字串。名稱限 `[a-z0-9_-]{1,32}`；引用不存在的設定檔時 CLI 以結束碼 2 回報、HTTP 回 400。

**llama-server 常駐 Provider（`kind = "llama-server"`）**

`meeting serve` 模式下，同一個 `model_path` 共用一個 llama-server 程序；最後一次呼叫後倒數 `idle_timeout_min` 分鐘，期間有新呼叫會重設倒數，逾時才關閉。CLI 模式（`meeting transcribe` / `import-raw`）仍為單次執行用完即關：

```toml
[providers.local_llm]
kind = "llama-server"
model_path = "/path/to/model.gguf"
correction_thinking = false   # 校正任務思考鏈開關
summary_thinking = true       # 總結任務思考鏈開關
idle_timeout_min = 10         # 大於 0 的整數，預設 10
extra_args = ["--ctx-size", "32768"]   # 傳給 llama-server 的額外參數
```

locality 固定為 `local`（不受 `--local-only` 拒絕）。`PUT /api/v1/settings/llm` 與 `POST /api/v1/settings/llm/test` 均支援此 kind。

**API 金鑰管理（`~/.config/meeting-stt/secrets.toml`）**

API 金鑰建議存在獨立的 secrets 檔（0600 權限），格式如下：

```toml
[providers.lmstudio]
api_key = "sk-abc123"
```

金鑰優先序：`api_key_env` 環境變數 → secrets 檔 → `MEETING_LLM_API_KEY`。

secrets 檔路徑可由環境變數 `MEETING_SECRETS_PATH` 覆寫（測試或多環境部署時使用）。

- **沒指定校正 LLM，或加了 `--no-correction`**：只做規則式別名替換，逐字稿取 Timing Engine 的文字。
- **聽不清楚的地方**：LLM 會標成 `[?]`，數量會列在比對報告裡，方便你回頭聽。

### 隱私開關（`--local-only`）

**思考模式**：Qwen 系列本機模型預設會先輸出一段推理再作答。融合校正與會議總結各有一個開關：

| 環境變數 | 用途 | 預設 |
|---|---|---|
| `MEETING_CORRECTION_THINKING` | 融合校正（分批呼叫數十次） | `off` |
| `MEETING_SUMMARY_THINKING` | 會議總結（只呼叫一次） | `on` |

實測 2.5 小時錄音的融合校正，思考開啟約 58 分鐘、關閉約 11.5 分鐘，專業詞命中率相同（97.4%），所以校正預設關閉；總結需要整體歸納，保留思考。只對 `local:` 有效。

加上 `--local-only`（或設定檔 `privacy = "local-only"`）後，所有雲端 Provider 都會被拒絕（結束碼 2，且不會建立任何輸出）。校正與總結都只能用 `local:` 或本機的 `openai-compat:`。機密會議請一律加上。

- 共用詞庫只會寫入「詞」與「別名」，不會寫入逐字稿內容。
- 校正紀錄與任務資料存在本機的 `~/.local/share/meeting-stt/jobs.db`。

### 只重新產生總結

```bash
meeting summarize out/meeting_transcript.md --summary-llm agy
```

### 本機 Qwen4 會議總結草稿（選用）

若已設定 `[providers.qwen4]`，且類型為 `llama-server`，可用以下指令從逐字稿產生一份待覆核草稿。

```bash
meeting summarize out/meeting_transcript.md --local-only --summary-llm qwen4-draft
```

`qwen4-draft` 只供總結使用。沿用本機模型路徑及上下文設定，單次呼叫採用 `temperature=0.3`、`top_p=0.85`、`top_k=15`、`min_p=0.02`。保留模型模板的思考行為，不另設 `max_tokens`。不改動 `profile:qwen4`、逐字稿校正或預設總結服務。若找不到本機設定，指令直接報錯。

草稿按議題區分決議、討論與待釐清事項，待辦附來源時間。此設定僅在單場錄音上比較過，仍可能誤判責任或期限。請對照逐字稿確認，尤其要區分要求日期與承諾日期。離線評分依[會議總結評分規範](docs/ai_agent.md)，日常產生草稿時不會自動評分或改寫。

### 本機 Qwen4 先核對證據再總結（選用）

若已設定本機 `[providers.qwen4]` 且類型為 `llama-server`，可從本工具匯出的含段首時間 Markdown 逐字稿執行下列指令。

```bash
meeting summarize out/meeting_transcript.md --local-only --summary-llm qwen4-evidence
```

1. 本機模型先列出段落編號、連續引文及分類。程式逐段核對引文，以原稿為準還原時間、說話者、空白和非語音標記。無法對回原段的引文會被捨棄。若無可用證據，停止且不輸出總結。
2. 模型依證據編號組織摘要、討論與待辦。程式只從決議類原句建立決議清單。同一交付物的要求與承諾可跨段合併，每筆都附時間與證據編號。模型提出的共同標的必須同時出現在兩段引文與工作描述中。程式會檢查常見版本標記，並將催辦與交付分開。若催辦要求被誤連到其他工作，會保留原句另列。
3. 承辦人取自承諾者標籤或明示交辦。要求期限與承諾期限各自回查所屬原句，兩者可以不同。多人歸屬衝突、同類期限互異或無法確認時標為「待確認（TBD）」。判斷依文字規則，交付物同名或使用代稱時仍需核對。
4. 沿用下方三輪審核。此模式全程採用結構化回覆並關閉思考，最多七次模型呼叫。評審同時收到逐字稿及所引原句。若 RL-05 明確指向待辦表中只填「待確認（TBD）」的負責人或期限欄，程式會把該筆誤報保存在該輪的 `excluded_tbd_flags`，不計入紅線。原始維度分數仍保留，漏列明確指派或期限仍可扣分。修正階段僅更動摘要及討論，以免模型重寫已核對的決議與待辦。若錯誤位於受保護區段，請對照審核警示及原稿覆核。

決議和待辦旁的證據編號對應總結旁 `*_eval_*.json` 的 `evidence[].id`。可查閱原句、時間、發言標籤及上下文。檔案含會議內容，請依逐字稿的保密方式處理。文字吻合只代表引文存在，模型仍可能漏摘、重複列項、誤解代稱或漏掉跨段期限。日常預設與其他模式維持原設定。

### 本機 Qwen4 分段擷取與議題整合（第五階段，選用）

設定本機 `[providers.qwen4]` 為 `llama-server` 後，使用含段首時間的逐字稿執行下列指令。

```bash
meeting summarize out/meeting_transcript.md --local-only --summary-llm qwen4-topics
```

程式以約 4,600 字元為上限分段，空間允許時重疊一則發言。超長發言切成重疊片段。每段分別擷取原句，按全稿發言編號核對並去重，再由本機模型跨段整理議題。未分組的引文保留原議題。已擷取的要求或承諾若含可辨識的單一相對期限，例如「下次盤點時」，會保留原文，不推算日曆日期。

每輪評審另用程式核對原句、說話者、時間、待辦引文、片段引用及部分相對期限。查出問題即使模型給滿分也無法通過。總結旁的 `*_eval_*.json` 記錄 `evidence` 和各輪的 `independent_checks`。可從 `empty_segments` 找出未擷取到引文的片段，從 `missing_segments` 找出有證據但未引用的片段。`uncited_topics` 供人工複查，未引用個別議題不會直接判定失敗。全部片段都沒有可用引文時停止輸出。

獨立檢查採文字規則，無法判定語意是否忠實或涵蓋全部交辦。每段呼叫模型一次，另有議題整合、撰寫及最多三輪評審與兩次修正，合計最多為片段數加七次。整合仍須容納全部引文，評審仍須容納完整逐字稿。此模式不改變預設設定。

### 本機 Qwen4 決議與交辦複核（第六階段，選用）

設定本機 `[providers.qwen4]` 為 `llama-server` 後，使用含段首時間的 Markdown 逐字稿執行下列指令。

```bash
meeting summarize out/meeting_transcript.md --local-only --summary-llm qwen4-checked
```

此模式沿用分段擷取及議題整合。最後一段不滿半段時，程式會嘗試移動末兩段的分界並保留重疊發言。另由同一模型逐段閱讀原文，獨立列出決議、要求和承諾。程式核對段落、引文、發言者及期限，再產生受保護的決議及待辦。摘要撰寫及局部修正都不能覆寫這兩節。

- 決議須有明確拍板用語，或逐字稿只有兩名具名或標記明確的發言人，且雙方對相同標的有具體確認。簡短附和不足以支持決議。
- 承辦人取自承諾者或明示指派。要求期限與承諾期限分別查核，缺少資料時保留「待確認（TBD）」。日期沿用原話，請回查可能辨識錯誤的年份。
- `*_eval_*.json` 的 `evidence` 保留引文。標記 `semantic: true` 的原句來自額外複核，不用於增加原始片段涵蓋率。各輪 `independent_checks.semantic_issues` 記錄需覆核的發言編號與原因，有疑義時不通過驗收。

每段呼叫模型兩次，另有議題整合、撰寫及最多五次評審與修正。評審仍需容納完整逐字稿。模型可能漏掉末段補充、分散在不同段的確認或代稱，文字規則也可能排除有效交辦或重複列項。請比對來源後再定稿。此功能只用於本機總結，既有模式和預設設定維持不變。

### 本機 Qwen4 低溫複核與標準答案驗收（第七階段，選用）

```bash
meeting summarize out/meeting_transcript.md --local-only --summary-llm qwen4-calibrated
python -m pipeline.summary_benchmark out/gold.json out/meeting_summary.md --output out/metrics.json
```

第一行需要本機 `[providers.qwen4]` 的 `llama-server`。僅逐段交辦複核（`assess`）切換為 `temperature=0.1`、`top_p=0.8`、`top_k=10`、`min_p=0.03`。其他步驟維持第六階段取樣。此組參數只在單場校訂稿上調整，請保留不同會議做額外驗證。原有模式與預設參數不變。

兩種複核模式都會保留催辦原意。整則只有問句、且未被決議或待辦引用的候選判讀列入 `independent_checks.excluded_candidates`，不再單獨阻擋驗收。其餘有疑義的判讀仍列入 `semantic_issues`。兩者均不等於成稿中的錯誤數。

第二行完全離線，只讀人工標準答案及實際產生的 Markdown 總結，支援含「關鍵決議事項」與「待辦事項清單」的證據模式格式。請依實際檔名指定路徑，省略 `--output` 可將結果印在終端機。程式不覆蓋既有檔案。標準答案、評審紀錄及輸出均應與逐字稿同樣保密。

以下是假設的 `gold.json`。每個項目需要唯一編號、允許的來源時間與必要詞組。每組至少一個詞須出現在同一列，且至少一個時間相符。日期與人名欄可列多個同義寫法，未知填空陣列。正式決議和交辦分別標註，不能用討論段落抵銷漏列。

```json
{
  "decisions": [
    {"id":"版本選擇","times":["00:03:04"],"terms":[["採用","選用"],["乙版"]]}
  ],
  "tasks": [
    {"id":"寄報表","times":["00:04:05"],"terms":[["寄送","寄出"],["報表"]],
     "owners":["甲"],"deadlines":["要求期限：週五前","要求期限：星期五前"]}
  ]
}
```

決議、待辦、承辦人與期限各自做一對一配對。承辦人及期限必須同時符合工作與時間條件，每一項最多得分一次。重複列入的工作增加誤列數，未知欄位不算命中。要求日不能替代承諾日。結果列出命中數、誤列數、漏列數、精確率、召回率及 F1。分母為零顯示 `null`。列號從各章第一筆資料起算。請檢視 `missing`、`duplicates` 和 `unmatched`，確認同義改寫、否定或跨列拆分是否影響結果。這些指標只衡量標註項目，與八維評審分數分開呈現。

### 本機 Qwen4 三輪審核（選用）

已設定本機 `[providers.qwen4]` 的使用者可在總結時指定 `qwen4-review`。上述 Qwen4 模式都限定本機 `llama-server`，只能用於總結。其他提供者及既有設定檔照常運作。

```bash
meeting summarize out/meeting_transcript.md --local-only --summary-llm qwen4-review
```

1. 用上述草稿設定產生初稿，接著由同一模型對照原始逐字稿評分。初稿算第一輪。評審和局部修正共用已載入的模型，關閉思考並要求結構化回覆。
2. 程式重算八項加權分數，檢查五類紅線、來源時間及部分可辨識的發言歸屬。總分至少 90、每項至少 4、無紅線才通過。自評可能漏判，仍需核對決議、承辦人及交付期限。
3. 未達標時，模型根據評審指示逐行修正，再用原始逐字稿重新評審。最多三次評審、兩次修正，連同初稿最多六次模型呼叫。通過或修正後與已評版本相同時提早停止。
4. 若未通過，保留歷輪最高分版本，同分優先取違規較少者，文末加上「AI 審核警示註記」。執行成功代表已寫出總結，驗收結果請看終端機與評審檔。模型截斷、評審格式無效、修正行號錯誤或取消時，不會將中間稿存成總結。

總結旁會另存 `<總結檔名去副檔名>_eval_<時間戳>.json`。`selected` 是採用的輪次（從 1 開始），`rounds` 包含每輪的分數、違規證據、修正計畫及 `pass_to_final`。評審檔可能含逐字稿片段，請與總結同樣保密。長逐字稿每輪均需連同草稿及評語放入模型上下文，請預留足夠容量。

---

## 4. 詞庫：錯字修正學習

詞庫記錄「標準詞」與它常見的「錯聽別名」，例如 `資安署` ← `治安署`、`慈安署`。可用 SQLite（單機）或 PostgreSQL（多人共用）。

### 建立與管理

```bash
G=sqlite:///$HOME/.local/share/meeting-stt/glossary.db

meeting glossary --url $G --domain 資安 import seeds/資安.csv   # 匯入種子詞
meeting glossary --url $G --domain 資安 list                     # 列出詞條
meeting glossary --url $G --domain 資安 add --term SoIC --description "台積電先進封裝"  # 手動新增
meeting glossary --url $G --domain 資安 stats                    # 統計
meeting glossary --url $G revoke --by kih --since 2026-12-01 --dry-run             # 撤銷某人自動學到的別名（先試跑）

# 人工確認
meeting glossary --url $G --domain 資安 list --pending           # 列出待確認：candidate 詞條、未驗證別名
meeting glossary --url $G --domain 資安 verify-alias 治安署       # 把別名升為已驗證（之後會觸發規則式替換）
meeting glossary --url $G --domain 資安 verify-alias 治安 --term 資安  # 同一別名對應多個詞時用 --term 指定
meeting glossary --url $G --domain 資安 unverify-alias 自然            # 取消驗證（發現會誤改正常用語時；別名保留但不再替換）
meeting glossary --url $G --domain 資安 promote SoIC             # candidate → active（之後 LLM 校正時看得到）
```

`candidate` 詞條只會進 ASR 提示詞，LLM 校正的候選詞只取 `active` 詞條；確認無誤後用 `promote` 升格。

種子 CSV 格式：`canonical_term,description,aliases`，多個別名以 `|` 分隔。

### 詞庫怎麼變聰明

1. **轉錄前，提示詞**：詞庫裡的詞會寫進 Breeze 與 Qwen3 的提示詞，讓引擎一開始就比較容易聽對。
2. **轉錄後，規則式替換**：初稿中出現「已驗證」別名時直接換成標準詞。未驗證的別名絕不觸發替換。
3. **LLM 校正與軌道 A（自動）**：LLM 修正的詞若信心 ≥ 0.85 且發音相似，會自動記成「未驗證」別名；同一個錯聽出現 3 次以上才升為已驗證。
4. **人工定稿與軌道 B（`meeting learn`）**：你親手改過的地方最可信，會直接寫成已驗證別名，並提高該詞的權重。

### 教詞庫學會你的修正

1. 用文字編輯器打開 `meeting_transcript.md`，直接修正錯字（不要動第一行的 `<!-- meeting-job: … -->` 註解，它用來找回這次的任務）。
2. 存檔後執行：
   ```bash
   meeting learn meeting_transcript.md --glossary-url $G
   ```
3. 加 `--json` 可看到寫入了哪些別名、建立了哪些新詞、哪些修改被略過以及原因。

`learn` 的判斷規則：

- **會學**：同音或近音的改字（「搜艾西」→「SoIC」、「主導機和員」→「主導稽核員」）。
- **不學**：超過 12 字的整句改寫、刪改贅詞（嗯、啊、那個…）、只改標點、只是繁簡變體、發音不相近的改寫。
- **對齊到既有標準詞**：若你的修改落在詞庫裡某個標準詞上，會自動擴成整個詞來學，不會只學到半個詞。
- **太短的新詞不自動學**：沒有對應的既有標準詞、而且只是 2 個中文字的修改，不會自動建檔，以免誤改其他句子（例如把「手機和電腦」改成「手稽核電腦」）。這類詞請用 `meeting glossary add` 手動新增。
- **重跑沒關係**：同一份定稿重跑 `learn` 不會重複寫入。

### 用正確稿學習（--reference）

若你有一份人工確認的正確逐字稿（gold），除了量測外，還可以讓詞庫自動從各引擎的「誤聽」中挖別名：

```bash
meeting learn raw_asr.json \
  --reference gold.txt \
  --glossary-url $G \
  --domain 資安
```

這個指令會：
1. 以正規化後的 gold 文字為基準，逐引擎做字元 diff，找出各引擎的誤聽片段。
2. 只學「正確寫法是詞庫既有詞條」的差異，寫入別名（`is_verified=0`，來源標記 `reference_diff`）。口語、虛詞、數字寫法（一六五 vs 165）、多吃了周邊字的片段（「這個治安」→「資安」）等其他差異一律跳過，也不會自動建立新詞條；新詞請用 `meeting glossary add` 手動新增。
3. 在本機觀察紀錄中記錄每個別名被哪個引擎、哪份 gold 見到過。
4. 若同一別名在同一份 gold 被 ≥ 2 個引擎誤聽，**或**在 ≥ 2 份不同 gold 見到，則自動升級（`is_verified=1`）。

#### 審查待審別名（附上下文）

有待審別名時，會在 raw_asr.json 同目錄產生 `<名稱>_alias_review_YYYYMMDD-HHMMSS.md`（檔名自帶本機時間，同一秒重複再加 `_2`，不覆蓋；也可用 `--review-output` 指定基底檔名，同樣會加時間戳）。實際路徑會印在 stderr，`--json` 時在 `review_path`。每筆附上：

- 誤聽在原始轉錄中前後 10 秒的內容（誤聽處以粗體標示）
- 正確稿同一段的內容（正確稿是 SRT 時；會在附近時段找文字最像的一段，正確稿時間軸有偏移也對得上）

勾選要確認的項目（`[x]`、`[X]`、全形 `[Ｘ]` 都可以），也可以直接改寫箭頭右側的詞條，然後執行：

```bash
meeting glossary --url $G --domain 資安 apply-review 會議_alias_review_20261211-143052.md
```

勾選項目會設為已驗證；改寫成其他既有詞條時，別名會改掛到該詞條；改寫成不存在的詞條則略過並提示先 `meeting glossary add`。審查檔含會議內容，只存在本機（`*_alias_review.md` 已列入 .gitignore）。

#### 自動升級守門規則

以下任一條件成立時，不自動升級（留待人工 `verify-alias`）：

| 原因碼 | 說明 |
|---|---|
| `in_reference` | 別名本身在正確稿裡被正常使用（例如「資訊安全」），替換會誤改正確內容 |
| `too_short` | 別名長度 ≤ 2 字（單字或兩字組合，邊界不可靠） |
| `common_word` | 別名在常見詞詞典中（見下方） |
| `dict_unavailable` | 詞典下載失敗或雜湊不符（網路問題時） |
| `not_enough_observations` | 目前只有 1 個引擎 × 1 份 gold |

#### 常見詞詞典

詞典來源（MIT 授權）：

| 檔案 | 來源 |
|---|---|
| `dict.txt.big` | [fxsjy/jieba](https://github.com/fxsjy/jieba)（固定 commit） |
| `dict.txt` | [ldkrsi/jieba-zh_TW](https://github.com/ldkrsi/jieba-zh_TW)（固定 commit） |

首次執行時自動下載到 `~/.cache/meeting_stt/dicts/`（可用環境變數 `MEETING_DICT_DIR` 覆寫）；
下載後以 sha256 驗證，不合則視為不可用（報告中以 `dict_unavailable` 標記）。

#### --terms-only 旗標

若正確稿非逐字稿（例如摘要），加 `--terms-only` 額外要求誤聽和正確寫法音韻相近。

### 用正確稿量測

若你有一份人工確認的正確逐字稿（gold），可以用 `meeting eval` 量測各轉錄引擎的字元錯誤率（CER）與詞庫專業詞命中率：

```bash
meeting eval raw_asr.json --reference gold.txt --glossary-url $G --domain 資安
```

各旗標：

| 旗標 | 說明 |
|---|---|
| `--reference GOLD.txt` | 人工確認的正確逐字稿（必填） |
| `--glossary-url URL` | 詞庫 DB（選填；有才計算命中率） |
| `--domain TAG` | 詞庫領域（預設：資安） |
| `--transcript X_transcript.md` | LLM 校正逐字稿（選填；有才新增 `llm` 量測階段） |
| `--job-id UUID` | 從 jobs DB 讀取 LLM 校正稿（與 `--transcript` 二選一） |
| `--json` | stdout 只輸出 JSON；`report_path` 欄位指向報告檔 |
| `--output PATH` | 指定報告基底路徑（預設：`<raw_asr_stem>_eval.json`；實際檔名會加 `_YYYYMMDD-HHMMSS`） |

量測結果報告寫入 `<stem>_eval_YYYYMMDD-HHMMSS.json`（檔名自帶本機時間，同一秒重複再加 `_2`，不覆寫既有檔案）。實際路徑會印在 stderr，`--json` 時在 `report_path`。
報告包含：

- **CER**（字元錯誤率，以 difflib 近似值計算）
- **term_hit_rate**（詞庫標準詞命中率）
- **missed_terms**（漏詞清單，含假設文字對應片段）
- **rule_overcorrections**（規則替換誤改，僅 `rule:*` 階段）

報告設計原則：所有字元片段長度 ≤ 12 字，不含任何完整逐字稿段落。

### 下次轉錄時帶入詞庫

Mac 上 `meeting transcribe` 只要有詞庫（`--glossary-url` 或設定檔），就會在轉錄前自動由詞庫編譯提示詞，不必手動匯出；也可以用 `--asr-prompts` 指定一份。要給 Colab 用，先匯出提示詞：

```bash
meeting glossary --url $G --domain 資安 export-prompts -o asr_prompts.json
```

### 多人共用：PostgreSQL

```bash
pip install -e ".[glossary-pg]"
docker compose up -d                                   # 開發用預設密碼 devpassword
MEETING_PG_PASSWORD=yourpassword docker compose up -d  # 正式使用請自訂密碼

meeting glossary --url postgresql://meeting:devpassword@localhost:5432/glossary \
  --domain 資安 import seeds/資安.csv

docker compose stop      # 停止並保留資料
docker compose down -v   # 停止並刪除資料
```

---

## 5. 用 Colab GPU 轉錄

Mac 記憶體不夠或想加速時，可以把轉錄交給 Colab，其餘步驟仍在 Mac 完成。

1. （選用）在 Mac 匯出提示詞：`meeting glossary --url $G --domain 資安 export-prompts -o asr_prompts.json`
2. 在 Colab 開啟 [`colab/stt.ipynb`](colab/stt.ipynb)，執行階段選 GPU（T4 即可）。
3. 上傳錄音與 `asr_prompts.json`，依 notebook 的步驟安裝、設定、執行，下載 `<錄音名>_raw_asr.json`。
4. 回到 Mac 做校正、匯出與總結：
   ```bash
   meeting import-raw meeting_raw_asr.json \
     --glossary-url $G --correction-llm local:/path/model.gguf --local-only --no-summary
   ```
   `import-raw` 的模型、LLM、詞庫選項與 `transcribe` 相同。

> [!NOTE]
> Colab 上的三個引擎都沒有逐字時間，字幕時間是按字數比例分配，會比 Mac 上粗略。`raw_asr.json` 含轉錄文字（即會議內容），下載後請刪除 Colab 上的檔案。

---

## 6. 輸出檔案

| 檔案 | 說明 |
|---|---|
| `meeting.srt` | 字幕，含說話者名稱；單條 ≤ 28 字、≤ 6 秒、最多兩行 |
| `meeting_transcript.md` | 依說話者分段的繁體逐字稿（同一人連續超過 60 秒會再分段）；你修正錯字的地方 |
| `meeting_ensemble_report.md` | 由程式統計的引擎比對報告：各引擎成功率與耗時、被校正的字元比例、命中的詞庫詞、新增別名、退回的批次、`[?]` 數量 |
| `meeting_summary.md` | 會議核心摘要、關鍵決議事項、待辦事項表 |
| `meeting_raw_asr.json` | 各引擎原始轉錄（`transcribe` 產生，可再用 `import-raw` 重跑校正） |
| `*.docx` | 加 `--docx` 時，上述 Markdown 各一份 |

**絕不覆寫**：同名檔案已存在時，整組輸出會改用 `meeting_1.*`、`meeting_2.*`…；總結重跑則產生 `_summary_1.md`。

---

## 設定檔

`meeting_stt.toml` 依序讀取：`--config` 指定的檔案、目前資料夾的 `./meeting_stt.toml`、`~/.config/meeting-stt/config.toml`。命令列旗標永遠優先。

```toml
user = "kih"                          # 寫入詞庫時的建立者名稱
privacy = "local-only"                # 或 "allow-cloud"
domain = "資安"
timing_engine = "cohere"
glossary_url = "sqlite:////Users/kih/.local/share/meeting-stt/glossary.db"
jobs_db = "sqlite:////Users/kih/.local/share/meeting-stt/jobs.db"
correction_llm = "local:/Users/kih/models/Qwen4-35B-A3B-GGUF/UD-Q4_K_XL/Qwen4-35B-A3B-UD-Q4_K_XL-00001-of-00002.gguf"
summary_llm = "agy"                   # local-only 時須改為本機 Provider

# [pipeline] 區段：為 meeting transcribe / import-raw / HTTP API 設定預設流程參數
# CLI 旗標 → [pipeline] → 頂層欄位 → 內建預設值
[pipeline]
engines = ["cohere", "breeze"]        # 多引擎清單（transcribe 用）
timing_engine = "cohere"              # 負責詞時間戳的引擎
diarization = "nemotron3"             # 說話者分離模型
engine_concurrency = 2                # 並行引擎數
language = "zh"
domain = "資安"
correction_llm = "profile:local_llm"  # 覆寫頂層 correction_llm
summary_llm = "profile:local_llm"
no_summary = false                    # 未設定時：CLI 預設產總結；HTTP API 預設不產（避免默默退回雲端 agy）
no_correction = false
docx = true

# 具名 llama-server Provider（kind=llama-server；僅 meeting serve 模式下常駐）
[providers.local_llm]
kind = "llama-server"
model_path = "/Users/kih/models/qwen3-8b.gguf"
correction_thinking = false           # 校正任務不用思考鏈
summary_thinking = true               # 總結任務啟用思考鏈
idle_timeout_min = 10                 # 閒置 10 分鐘後關閉程序
extra_args = ["--ctx-size", "32768"]
```

詞庫連線也可用環境變數 `MEETING_GLOSSARY_URL` 指定（適合放 PostgreSQL 密碼）。

設好之後，日常只需要：

```bash
meeting transcribe meeting.m4a --docx
meeting learn meeting_transcript.md
```

---

## 7. HTTP 審閱 API（給前端與自動化）

```bash
pip install -e ".[serve]"
meeting serve --glossary-url $G        # 預設只綁 127.0.0.1:8765
```

### 網頁選擇總結模型、整理方法與取樣

「會議總結 LLM」只選模型。「整理方法」有兩種，另有獨立的「低溫取樣」開關。預設使用標準整理並關閉低溫。

| 整理方法 | 關閉低溫 | 開啟低溫 |
| --- | --- | --- |
| 標準整理 | 按模型設定一次生成 | 整份總結使用低溫 |
| 分段複核 | 分段擷取、語意複核、最多三輪評審，沿用第六階段 | 僅語意複核使用低溫，沿用第七階段 |

每項設定由「LLM 設定」傳給「流程設定」，再由新增任務、重新執行或僅重新生成總結個別覆寫。一鍵模式沿用有效預設。舊的 `qwen4-checked` 和 `qwen4-calibrated` 仍可使用，對應 `profile:qwen4` 搭配分段複核，低溫分別關閉和開啟。

「進階參數設定」可自訂 temperature、top_p、top_k、min_p。依此順序，分段複核基準為 0.3、0.85、15、0.02，低溫為 0.1、0.8、10、0.03。自訂值優先，作用範圍與低溫相同。「恢復預設值」會套用目前方法和開關的預設參數。「沿用上層參數」會重新繼承上層自訂值。

本機 llama-server 支援全部選項。本機 OpenAI 相容端點須在連線設定檔確認支援 JSON Schema（`supports_summary_json`）才可分段複核，確認支援全部四項取樣參數（`supports_sampling`）才可使用低溫或自訂取樣。只支援 JSON Schema 時由端點決定取樣。組合不相容時請改選模型或調整方法與參數，系統不會自動切換模型。

```bash
meeting summarize out/meeting_transcript.md --local-only --summary-llm profile:qwen4 --summary-method checked --low-temperature
```

CLI 也接受 `--summary-method standard`、`--no-low-temperature` 和 `--summary-sampling '{"temperature":0.2,"top_p":0.85,"top_k":15,"min_p":0.02}'`。設定檔可在 `[summary_options]` 或 `[pipeline.summary_options]` 設定 `method`、`low_temperature` 與 `sampling`。

每版新總結在同目錄保存 `<總結檔名去除副檔名>_settings.json`。工作台「會議總結」顯示該版模型、方法及送出的取樣值。若端點自行選擇模型或參數，只能顯示設定的模型代號或服務預設。舊稿沒有設定紀錄時不推測參數。

任務詳情只呈現目前總結版本的評審。採用輪次、分數、驗收狀態、紅線與來源檢查數量分開顯示。即使高分，仍可能未通過。重新生成失敗或取消時沿用原稿的評審。無相符評審的總結顯示「無評審紀錄」。手動下載的 JSON 含原句，沿用任務權限，請勿未經授權轉傳。下載前若版本已變更，請重新整理後再試。

### 啟動選項與安全設定

- **跨來源資源共享（CORS）**：預設自動放行本機回環來源（`http`/`https` 的 `localhost`、`127.0.0.1`、`[::1]` 任意埠號）；需要放行區網或特定前端網域時，可用 `--cors-origins https://review.lan:8443` 或環境變數 `MEETING_CORS_ORIGINS`（逗號分隔）擴充，絕不預設開放萬用字元 `*`。
- **靜態前端託管（自動與 `--static-dir`）**：完成前端 build（`cd web && npm ci && npm run build`）後，直接執行 `meeting serve` 即會自動託管 `web/dist/`；如需指定其他目錄可用 `--static-dir ./dist`。非 `/api/...` 找不到實體檔時會自動回退至 `index.html`（支援單頁應用路由）。若找不到 `web/dist/`，服務會提示先執行 build 並僅提供 API。
- **網頁兩層介面**：
  - **一鍵層（`/`、`/m/:id`）**：首頁拖入一個或多個錄音檔並可選填會議名稱，查看系統狀態燈、處理階段進度、會議總結 Markdown、逐字稿／字幕分頁、下載（`.docx` / `.md` / `.srt`）與說話者命名。
  - **工作台（`/studio/...`）**：儀表板、任務列表／新建／詳情、逐段三欄審閱與定稿、正確稿 CER 量測與學習、詞庫／待審別名與維護、**流程設定**（編輯 `[pipeline]`，支援 `local-only` 防護）、**LLM 設定**（`openai-compat` 與常駐 `llama-server` kind，含思考開關／閒置逾時／金鑰遮罩與連線測試），以及**系統狀態**（各引擎快取、記憶體與 `llama-server` 預熱／立即關閉控制）。
- **Bearer 認證（`SERVICE_API_KEY`）**：對區網開放（例如 `--host 0.0.0.0`）時必須設定 `SERVICE_API_KEY`（未設定將以結束碼 `2` 拒絕啟動）；啟用後除 `/health` 外，所有 `/api/v1/...` 端點均強制驗證 `Authorization: Bearer <key>`。
- **操作者歸屬（`X-Meeting-User`）**：所有寫入類端點（建立任務、送出人工定稿、參考稿學習、手動新增標準詞與別名）皆接受選填請求標頭 `X-Meeting-User`（會自動修剪空白、過濾控制字元並限制長度 ≤ 64 字元），解析優先序為 `X-Meeting-User` → 設定檔 `user` → `"system"`。
- **靜態 OpenAPI 契約**：鎖定版控的 OpenAPI 3.1 規格位於 [`docs/api/openapi.json`](docs/api/openapi.json)，受自動化測試保護與程式即時產生的契約完全同步，可供前端型別產生與介面設計直接對齊。

### 端點一覽

| 方法 | 路徑 | 用途 |
|---|---|---|
| `GET` | `/health` | 健康檢查（唯一免認證端點） |
| `GET` | `/api/v1/jobs` | 查詢歷史任務列表（支援 `status`、`domain`、`kind`（`recording` \| `raw_asr`）、`q`（依名稱搜尋）、`limit`、`offset`，含 `available_files`、`queue_position` 且遮蔽敏感內容） |
| `POST` | `/api/v1/jobs` | 上傳 `raw_asr.json` 建立任務（非同步，回傳 202；任務名稱可用 `title` 指定，預設取上傳檔名；支援 `docx`、`no_correction`、自動繼承設定檔預設 LLM 與 `local_only` 檢查） |
| `POST` | `/api/v1/recordings` | 上傳音訊檔（.m4a/.mp3/.mp4/.wav）建立錄音任務（非同步，回傳 202；僅限 macOS；ffprobe 無法解碼時同步回 400；磁碟不足時回 507） |
| `GET` | `/api/v1/jobs/{job_id}` | 查詢單筆任務狀態與 `available_files`（不含逐字稿／定稿內容；含 `result_summary`、`error_message`、`started_at`、`finished_at`、`warnings`、`request_params`、`stage`、`stage_progress`、`llm_loading`、`queue_position`） |
| `POST` | `/api/v1/jobs/{job_id}/rerun` | 以相同參數重新排隊建立新任務（回傳 202；404 任務不存在，409 仍在等待中或無建單參數） |
| `DELETE` | `/api/v1/jobs/{job_id}/audio` | 刪除錄音任務所保留的原始音訊（釋放磁碟空間；404 任務不存在，409 任務仍在進行中） |
| `GET` | `/api/v1/jobs/{job_id}/files/{kind}` | 白名單產物線上預覽（預設 `inline`）或下載（`?download=true`）；`kind` 限 `srt`、`transcript`、`ensemble_report`、`summary`、`raw_asr`、`transcript_docx`、`ensemble_report_docx`、`summary_docx` |
| `GET` | `/api/v1/jobs/{job_id}/segments` | 逐段檢視各引擎原文（轉繁體）、LLM 校正稿與套用修正；每段附 `start`、`end`、`speaker`、`display_name` |
| `PUT` | `/api/v1/jobs/{job_id}/final` | 送出人工定稿（`{"segments": {"1": "…"}}` 或 `{"transcript": "…"}`），觸發軌道 B 詞庫學習並重新匯出逐字稿、字幕（segments 模式）與既有的 docx；回傳 `re_exported_kinds` 與 `warnings` |
| `POST` | `/api/v1/jobs/{job_id}/eval` | 貼上正確稿執行唯讀評測（回傳各階段 CER、標準詞命中率、漏詞與規則誤改，不寫入磁碟或詞庫） |
| `POST` | `/api/v1/jobs/{job_id}/learn-reference` | 貼上正確稿（可選 `terms_only`）從各引擎初稿挖掘既有標準詞的誤聽別名 |
| `GET` | `/api/v1/glossary/terms` | 查詢詞庫標準詞與別名明細（支援 `domain`、`language`（預設 `zh`）、`status`、`q` 與 `pending=true` 待審篩選） |
| `GET` | `/api/v1/glossary/stats` | 查詢詞庫整體或分領域統計（標準詞數、啟用／候選數、別名數、已驗證數與領域清單） |
| `POST` | `/api/v1/glossary/terms` | 手動新增標準詞（自動計算拼音，可附帶初始已驗證別名） |
| `POST` | `/api/v1/glossary/terms/{term_id}/aliases` | 為既有標準詞手動新增單筆誤聽別名 |
| `POST` | `/api/v1/glossary/terms/{term_id}/aliases/verify` | 人工確認單筆誤聽別名為已驗證 |
| `POST` | `/api/v1/glossary/terms/{term_id}/aliases/unverify` | 取消單筆誤聽別名的驗證（保留別名，不再替換） |
| `DELETE` | `/api/v1/glossary/aliases/{alias_id}` | 單筆駁回並刪除誤聽別名 |
| `PATCH` | `/api/v1/glossary/terms/{term_id}/status` | 變更標準詞狀態（`active` / `candidate` / `deprecated`，已廢棄不可復原） |
| `POST` | `/api/v1/glossary/revoke` | 依 `created_by`、`since`、`source` 批次撤銷誤聽別名（支援 `dry_run=true` 試算預覽，明細含所屬標準詞與驗證狀態） |
| `GET` | `/api/v1/settings/llm` | 讀取隱私模式、預設 LLM、具名連線設定檔（`locality` 為覆寫值，`effective_locality` 為實際生效值；金鑰只回遮罩）與範本 |
| `PUT` | `/api/v1/settings/llm` | 原子寫入 LLM 設定（保留其他設定；`api_key` 省略＝不變、`""`＝刪除；設定檔無法解析時回 409 不覆寫）；支援 `kind=llama-server`（需 `model_path`） |
| `POST` | `/api/v1/settings/llm/test` | 測試連線（已存設定檔 `{name}` 或草稿 `{base_url, model?, api_key?}`），回傳可用模型與延遲；llama-server 設定檔會啟動或沿用常駐程序 |
| `GET` | `/api/v1/settings/pipeline` | 讀取 `[pipeline]` 區段的流程設定（engines、timing_engine、diarization、engine_concurrency、language、domain、correction_llm、summary_llm、no_summary、no_correction、docx） |
| `PUT` | `/api/v1/settings/pipeline` | 原子寫入流程設定（保留其他設定；local-only 下拒絕雲端 LLM；engine_concurrency ≥ 1） |
| `PUT` | `/api/v1/jobs/{job_id}/speakers` | 更新說話者顯示名稱並重新匯出逐字稿、SRT（如原有 docx 也一併重新產生）；不重跑 ASR／LLM；未知標籤回 400，任務仍在執行中回 409 |
| `GET` | `/api/v1/system/status` | 系統狀態總覽（ready: green/yellow/red、平台、各引擎可用性與模型快取狀態、diarization、LLM 設定檔狀態、佇列、磁碟與記憶體）；所有檢查不載入模型，結果快取 5 秒。設定 `MEETING_E2E_FAKE_TRANSCRIBE=<raw_asr.json>` 時啟用 E2E 測試模式（跳過 mac／引擎檢查並於 `reasons` 與 stderr 標示） |
| `POST` | `/api/v1/system/llm/{name}/stop` | 停止指定 llama-server 設定檔的常駐程序（非 llama-server kind 回 400，未啟動 manager 回 503） |
| `POST` | `/api/v1/system/llm/{name}/warmup` | 在背景預熱指定 llama-server 設定檔（202 立即回傳，不阻塞請求） |

---

## 給 AI agent 使用

- 所有子指令都支援 `--json`：stdout 只輸出一個 JSON 物件，進度與訊息一律在 stderr。
- 不會提示互動輸入，缺參數就以結束碼 2 失敗。
- 結束碼見[第 1 節](#結束碼)。

---

## 舊版單引擎流程

原本的 `meeting_pipeline.py`（mlx-whisper + pyannote 單引擎）仍可使用：

```bash
python meeting_pipeline.py meeting.m4a [--speakers "SPEAKER_00=王經理"] [--num-speakers N] [-l zh] [--no-summary]
python meeting_pipeline.py --summarize-only out/meeting_transcript.md [--agy-model "..."]
```

新的工作建議改用 `meeting transcribe`。

---

## 隱私與安全邊界

依據 [ADR 0001](docs/adr/0001-cloud-summary-by-default.md) 與 [ADR 0002](docs/adr/0002-pluggable-llm-and-privacy-switch.md)：

- **一律在本機**：音訊解碼、語音辨識、說話者辨識、字幕與逐字稿生成。
- **可能上雲**：只有 LLM 校正與總結，且只在你指定雲端 Provider 時才會；`--local-only` 一律拒絕。
- **Colab**：只做轉錄，不連資料庫、不呼叫 LLM。
- **共用詞庫**：只存詞與別名，不存逐字稿。
- **版本控制**：本 repo 是公開的；錄音、逐字稿、報告與 docx 都在 `.gitignore` 中，請勿 commit 會議內容。

---

## 執行測試

```bash
pytest                                                        # 單元測試（任何平台）
MEETING_SMOKE_AUDIO=/path/to/short.m4a pytest -m mac          # Mac 真實模型冒煙測試
MEETING_TEST_PG_URL="postgresql://meeting:devpassword@localhost:5432/glossary" \
  pytest tests/test_glossary.py                               # PostgreSQL 整合測試

# 網頁前端開發與測試（web/）
cd web
npm ci
npm run gen:api                                               # 依 docs/api/openapi.json 產生 TS 型別
npm run dev                                                   # 本機開發伺服器（代理 /api 至 127.0.0.1:8765）
npm test                                                      # Vitest + MSW 單元測試
npm run build                                                 # 產出 web/dist/（供 meeting serve 自動託管）
npx playwright install chromium                               # 首次執行 E2E 需安裝瀏覽器
npm run test:e2e                                              # Playwright E2E（打真實 meeting serve）
```
