# Ticket 16：Mac MLX 引擎實作記錄

實作日期：2026-12-10。  
環境：Apple M5 Max（arm64），128 GB，macOS 27.2.1，Homebrew python3.12，`~/.venvs/meeting-m0`。

## 實作項目

### 1. Mac 引擎（``pipeline/engines/mac/``）

依 M0 實測結果建立四個引擎：

| 引擎 | 套件 | 模型 | 詞彙偏置 | 單字時間戳記 |
|---|---|---|---|---|
| `cohere` | mlx-audio | nativ-community/cohere-transcribe-2.0-bf16 | ✗ | 字元級（~80 ms）|
| `breeze` | mlx-whisper | Maxkuo/Breeze-ASR-25-mlx-q8 | `initial_prompt` | 組字級 |
| `qwen3` | qwen3-asr-mlx | mlx-community/Qwen3-ASR-1.7B-bf16 | `context=` | ✗ |
| `whisper` | mlx-whisper | mlx-community/whisper-large-v3-turbo | `initial_prompt` | 組字級 |

平台自動偵測：darwin arm64 → mac；`get_engine(name)` / `get_engine(name, platform="mac")` 均可用。

### 2. Mac 說話者辨識後端

`pipeline/diarization_backends.py` 中：
- `nemotron3`：darwin arm64 → Nemotron-3-Diarization (transformers on MPS)；非 Mac → 委派至 `nemotron3-cuda`。
- `pyannote-community-1`：darwin arm64 → pyannote.audio 4.x (MPS)；非 Mac → 委派至 `pyannote-community-1-cuda`。
- 舊別名 `nemotron3-cuda`、`pyannote-community-1-cuda` 保留（Colab notebook 仍可用）。

### 3. 並行執行

`pipeline/ensemble.py`：`engine_concurrency > 1` 時以 `subprocess.Popen` 並行執行，結果透過暫存 JSON 傳回。M0 實測 3 個引擎並行節省約 37%。預設 `engine_concurrency=3`（`meeting transcribe` CLI）。

### 4. 共用協調層

`pipeline/transcription.py`：Mac 與 Colab 共用的 `run_transcription()` 函式。  
`pipeline/colab.py`：委派至 `run_transcription()`，傳入 CUDA 引擎與 `engine_concurrency=1`。  
`pipeline/cli/__init__.py`：`meeting transcribe` 委派至 `run_transcription()`，然後呼叫 `_run_import_raw`（與 `import-raw` 後段共用）。

### 5. `meeting_pipeline.py` 重構

LLM/隱私參數解析改用 `pipeline.cli.add_llm_args`/`resolve_llm_args`，移除重複程式碼。

### 6. pyannote.audio 4.x 更新

`pipeline/diarization.py`（舊 legacy 路徑）：
- 預設模型改為 `pyannote/speaker-diarization-community-1`
- `use_auth_token=` → `token=`

### 7. pyproject.toml mac extras

移除舊版本上限（`torch<2.6`、`torchaudio<2.6`、`huggingface_hub<1.0`、`speechbrain<1.1`），更新至 M0 §6.2 套件集。

## M0 實測與最終實作的差異

| 項目 | M0 實測 | ticket 16 實作 |
|---|---|---|
| cohere `mx.metal.clear_cache` | — | 已棄用警告：改用 `mx.clear_cache`；保留相容呼叫（實際無錯） |
| breeze model | Maxkuo/Breeze-ASR-25-mlx-q8 | 同 M0（BRlin bf16 仍無法載入）|
| Colab `diarization` 預設 | `nemotron3-cuda` | 維持（平台中性名稱 `nemotron3` 在 Colab 路由至 CUDA）|

## 測試

- 正常套件：405 → 428 通過（+23 新增單元測試於 `tests/test_mac_engines.py`）
- Mac 冒煙測試（`~/.venvs/meeting-m0`，`/tmp/m0/clip1.wav`）：4 通過
  - cohere：0.71 s / 15.6 s 音訊，55 個字元級 WordToken
  - breeze：1.86 s / 15.6 s 音訊，繁體中文直出
  - qwen3：1.06 s / 15.6 s 音訊，簡體（由 ensemble 後處理轉繁）
  - `meeting transcribe` CLI：exit 0，產生 srt + transcript + raw_asr.json
