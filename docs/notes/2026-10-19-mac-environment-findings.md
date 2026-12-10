# Mac 環境實測記錄（ticket 01 的 mlx-whisper／pyannote 部分）

環境：Apple Silicon（arm64）、128 GB RAM、macOS 27.0.1，2026-10-19。
Homebrew `python@3.12`（3.12.15）、`ffmpeg` 9.0.2。系統內建 Python 3.9.6 不符 `requires-python>=3.11`，不可用。
測試錄音以 macOS `say` 合成（Meijia、Eddy 台灣中文聲音，英文用 Samantha），非會議內容。

## 安裝

`pip install -e ".[mac,dev]"` 不加上限時會裝到 torch 2.14／torchaudio 2.11／huggingface_hub 2.2，pyannote 3.4 無法使用：

| 問題 | 原因 | 處理 |
|---|---|---|
| `import pyannote.audio` 失敗：`torchaudio has no attribute AudioMetaData` | torchaudio 2.9 移除 | `torchaudio<2.6` |
| pyannote 3.x 呼叫 `hf_hub_download(use_auth_token=...)` | huggingface_hub 1.0 移除該參數 | `huggingface_hub<1.0`（實裝 0.36.2） |
| `Pipeline.from_pretrained` 失敗：`Weights only load failed ... TorchVersion` | torch 2.6 起 `torch.load` 預設 `weights_only=True` | `torch<2.6`（實裝 2.5.1） |
| `pip check`：speechbrain 1.1.2 要求 torch>=2.7.1 | 降版 torch 後衝突 | `speechbrain<1.1`（實裝 1.0.3） |

上限已寫入 `pyproject.toml` 的 `mac` extras；`pip check` 無衝突。實裝版本：mlx 0.32.4、mlx-whisper 0.4.3、pyannote.audio 3.4.0。

## mlx-whisper 0.4.3

- `transcribe` 簽名含 `word_timestamps`、`initial_prompt`、`condition_on_previous_text`、`hallucination_silence_threshold`；`language` 經 `**decode_options` 傳入，有效。
- `ModelHolder` 屬性為 `model`、`model_path`（另有 `get_model`）；`mx.clear_cache` 存在。`pipeline/asr.py` 原樣可用，執行後 `ModelHolder.model is None`。
- **`language="zh"` 時英文會被拆成子詞，前導空白才代表新單字**：`'AP','I'`、`' OA','uth'`、`'R','ef.'`；新英文單字為 `' login'`、`' review'`；緊接中文後的第一個英文單字沒有空白（`'the'`、`'code'`）。原本 `join_word_tokens` 在英數之間一律補空白，造成「AP I」且字數單位多算。已在 `asr.extract_words` 把子詞併回單一單字（起訖取首尾），測試見 `tests/test_engines.py`。
  - 副作用：Whisper 重複幻覺若無空白（`'All','All','All'`）會被併成 `AllAllAll`。
- 標點全形／半形不固定（同一模型兩次輸出分別出現 `,` 與 `，`）；`周`／`週` 也會隨輸出不同（OpenCC `s2twp` 不改已是繁體的 `周`）。

## pyannote 3.1

- `HF_TOKEN` 可下載兩個 gated 模型；`Pipeline.from_pretrained(..., use_auth_token=None)` 會讀環境變數。
- `pipeline.to(torch.device("mps"))` 成功。
- 兩聲音合成錄音中，說話者切換點與聲音交界一致（SPEAKER_00 → SPEAKER_01）。

## 端到端（`--no-summary`）

- 14 秒合成錄音：總耗時 12.8 秒（模型已快取；首次下載 whisper-large-v3-turbo 約 50 秒），峰值記憶體 1.9 GB。
- 暫存 WAV 執行後已刪除；第二次執行輸出為 `smoke_1.*`，不覆寫；`--speakers` 顯示名稱套用正確，不存在的標籤只警告。
- `MEETING_SMOKE_AUDIO=... pytest`：52 passed（含 mac 冒煙測試）。

## agy（Mac）

- `agy` 1.4.2，安裝於 `~/.local/bin`；`agy models` 與 WSL 相同。
- `--agy-model` 可用顯示名稱（`"Gemini 3.8 Flash (Low)"`）或 ID（`gemini-3.8-flash-low`）。
- `--summarize-only`：三個章節完整，待辦事項的時間戳記對得上逐字稿段落開始時間；既有總結時另存 `_summary_1.md`。不帶 `--agy-model` 的極短逐字稿約 60 秒。
- 完整管線（含 [4/4]）：7 秒合成錄音共 67 秒，幾乎全在 agy。
- 無效模型：結束碼 1，stderr 附 agy 原因與可用模型清單，不留下 `_summary.md` 或 `.tmp`；印出的重跑指令原樣貼上可執行（含帶空白的模型名稱）。

## 尚未驗證

- 長會議下 `--print-timeout 5m` 是否足夠。
- 中英兩種合成聲音交替的 7 秒錄音被 pyannote 全標為 SPEAKER_00（每段約 1 秒，太短），說話者辨識品質需以真人錄音確認。
- 真人錄音（5～10 分鐘、3 人以上、中英混雜）的驗收與效能基準：ticket 10。
