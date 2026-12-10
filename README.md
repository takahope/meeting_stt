# Meeting Pipeline（Mac 本機會議轉錄與總結管線）

專為 Apple Silicon Mac 打造的批次會議錄音處理工具：將會議錄音一次轉換為**附說話者標籤的 `.srt` 字幕**、**結構化繁體逐字稿 `_transcript.md`**，以及**AI 會議總結 `_summary.md`**。

---

## 核心特色

- **100% 本機語音與說話者辨識**：語音辨識（`mlx-whisper`）與說話者辨識（`pyannote.audio`）全程以 Apple Silicon GPU（MLX + PyTorch MPS）在 Mac 本機離線運算，錄音檔不離開地端。
- **單字級時間戳記對齊**：依據單字級別對齊發言者，避免句子級硬切導致的說話者錯置；自動切分為好閱讀的字幕長度（單條 ≤ 28 字數單位、≤ 6 秒、最多兩行）。
- **結構化逐字稿**：自動轉為繁體中文（OpenCC `s2twp`）並過濾常見幻覺詞，依說話者分段並標註時間戳記。
- **多語言支援**：預設為繁體中文，亦支援英文（`en`）、日文（`ja`）或自動偵測（`auto`），各語言均具備最佳化排版與專屬 Prompt。
- **AI 會議總結**：透過 Antigravity CLI（`agy`）自動提煉核心重點、關鍵決議與包含時間戳記的待辦清單（Action Items）。
- **防覆寫保護**：自動偵測序號（如 `_1.srt`），絕不覆寫任何歷史輸出檔案。

---

## 系統需求

- **硬體**：Apple Silicon Mac（M1 / M2 / M3 / M4 系列晶片）
- **作業系統**：macOS
- **系統工具**：
  - `ffmpeg`（音訊轉碼處理）
  - `python@3.12`（建議透過 Homebrew 安裝；系統內建 Python 3.9 版本不相容）
  - Antigravity CLI（`agy`，用於產生雲端會議總結）
- **模型授權（Hugging Face）**：
  使用 `pyannote.audio` 需先在 Hugging Face 官網申請並接受以下兩個 Gated 模型的條款：
  1. [pyannote/speaker-diarization-3.1](https://huggingface.co/pyannote/speaker-diarization-3.1)
  2. [pyannote/segmentation-3.0](https://huggingface.co/pyannote/segmentation-3.0)

---

## 安裝與設定

### 1. 安裝系統依賴
```bash
brew install ffmpeg python@3.12
```

### 2. 建立並啟用虛擬環境
```bash
python3.12 -m venv .venv
source .venv/bin/activate
```

### 3. 安裝 Python 套件
```bash
pip install -e ".[mac,dev]"
```
> [!NOTE]
> `mac` 額外依賴已鎖定相容版本（包含 `torch<2.6`、`huggingface_hub<1.0` 等），以確保 `pyannote` 3.x 與 MLX 在 MPS 上順暢執行。

### 4. 設定 Hugging Face Token
取得含有讀取權限的 Hugging Face Access Token，並設為環境變數（或寫入 `~/.zshrc`）：
```bash
export HF_TOKEN="hf_xxxxxxxxxxxxxxxxxxxxxxxxx"
```
*(亦可在執行指令時以 `--hf-token` 傳入，或透過 `huggingface-cli login` 登入快取)*

### 5. 確認 Antigravity CLI 狀態
若需自動產生會議總結，請確認 `agy` 已安裝且已登入：
```bash
agy models
```

---

## 使用方法

> 執行前請確保已啟用虛擬環境：`source .venv/bin/activate`

### 1. 基本完整流程（錄音 → 字幕 + 逐字稿 + 總結）
直接傳入會議音訊檔案（支援 `.m4a`、`.mp3`、`.mp4`、`.wav`）：
```bash
python meeting_pipeline.py meeting.m4a
```
執行過程會顯示進度日誌：
- `[1/4] 正規化音訊`（以 FFmpeg 轉為 16kHz 單聲道暫存 WAV）
- `[2/4] 語音辨識（mlx-whisper）` 與 `說話者辨識（pyannote）`
- `[3/4] 對齊與匯出`（產出 `.srt` 與 `_transcript.md`）
- `[4/4] 會議總結（agy）`（產出 `_summary.md`）

---

### 2. 常用選用參數

#### 指定語言（`-l`, `--language`）
預設為中文（`zh`）。支援指定英文、日文或自動偵測：
```bash
# 全英文會議
python meeting_pipeline.py meeting.m4a -l en

# 日文會議
python meeting_pipeline.py meeting.m4a -l ja

# 中英夾雜或自動偵測
python meeting_pipeline.py meeting.m4a -l auto
```

#### 指派說話者真實姓名（`--speakers`）
辨識出的說話者預設為 `SPEAKER_00`、`SPEAKER_01` 等，可映射至自訂名稱：
```bash
python meeting_pipeline.py meeting.m4a --speakers "SPEAKER_00=王經理,SPEAKER_01=李工程師"
```

#### 指定說話者人數（`--num-speakers` / `--min-speakers` / `--max-speakers`）
若已知開會人數，設定此參數可提升 Pyannote 分離聲音的準確率：
```bash
# 固定人數
python meeting_pipeline.py meeting.m4a --num-speakers 3

# 或指定人數範圍
python meeting_pipeline.py meeting.m4a --min-speakers 2 --max-speakers 4
```

#### 機密會議模式（`--no-summary`）
若會議內容具機密性，不希望逐字稿上傳至雲端模型，可加上此旗標：
```bash
python meeting_pipeline.py meeting.m4a --no-summary
```
*此模式下錄音與逐字稿 100% 留在 Mac 本機，完全不發送任何網路請求。*

#### 僅重新產生會議總結（`--summarize-only`）
若已有先前產生的 `_transcript.md`，可跳過音訊推論直接產生總結：
```bash
python meeting_pipeline.py --summarize-only out/meeting_transcript.md

# 亦可指定特定的 agy 模型
python meeting_pipeline.py --summarize-only out/meeting_transcript.md --agy-model "gemini-3.8-flash-high"
```

#### 指定輸出資料夾（`--output-dir`）
預設會輸出在錄音檔同目錄下。如需另存：
```bash
python meeting_pipeline.py meeting.m4a --output-dir ./meeting_outputs
```

---

## 輸出檔案說明

每一次執行會產出一組對應的產物：

| 檔案名稱範例 | 說明 |
|---|---|
| `meeting.srt` | 符合標準規格的字幕檔，包含說話者名稱與精準單字對齊時間軸。 |
| `meeting_transcript.md` | 按說話者分段的繁體逐字稿（單一說話者連續發言超過 60 秒會自動分段）。 |
| `meeting_summary.md` | AI 提煉的總結，包含「會議核心摘要」、「關鍵決議事項」與「待辦事項清單表格」。 |

### 防覆寫機制
若輸出目錄中已存在同名檔案，程式會自動遞增後綴（如 `meeting_1.srt`、`meeting_1_transcript.md`、`meeting_1_summary.md`），不會覆寫既有產物。

---

## 隱私與安全邊界 (Privacy Boundary)

依據專案架構決策（[ADR 0001](docs/adr/0001-cloud-summary-by-default.md)）：
- **本機邊界**：錄音解碼、語音轉錄、說話者辨識、字幕與逐字稿生成**全數在本機執行**，音訊檔案絕不上傳。
- **雲端邊界**：預設在步驟 `[4/4]` 會將生成的逐字稿文本交由 Antigravity CLI（`agy`）呼叫線上模型提取總結。
- **機密處理**：機密等級會議請務必加上 `--no-summary`，確保逐字稿完全不離機。

---

## 執行測試

執行單元測試套件：
```bash
pytest
```

在 macOS 上執行真實模型的端到端冒煙測試：
```bash
MEETING_SMOKE_AUDIO=/path/to/short_test_audio.m4a pytest -m mac
```

---

## 詞庫管理（PostgreSQL）

詞庫支援 SQLite（單機）與 PostgreSQL（多人協作）兩種後端。
以 Docker Compose 啟動本機 PostgreSQL 17：

```bash
# 啟動（開發用預設密碼 devpassword）
docker compose up -d

# 自訂密碼
MEETING_PG_PASSWORD=yourpassword docker compose up -d

# 匯入資安種子詞庫
python -m pipeline.glossary \
  --url postgresql://meeting:devpassword@localhost:5432/glossary \
  --domain 資安 import seeds/資安.csv

# 列出詞條
python -m pipeline.glossary \
  --url postgresql://meeting:devpassword@localhost:5432/glossary list

# 停止並保留資料
docker compose stop

# 停止並刪除資料
docker compose down -v
```

亦可在 `meeting_stt.toml` 設定連線字串，省去每次輸入 `--url`：

```toml
glossary_url = "postgresql://meeting:devpassword@localhost:5432/glossary"
```

執行 PostgreSQL 整合測試（需先 `docker compose up -d`）：

```bash
MEETING_TEST_PG_URL="postgresql://meeting:devpassword@localhost:5432/glossary" pytest tests/test_glossary.py
```
