# M0：Mac 多引擎與說話者辨識實測記錄（ticket 01）

環境：Apple M5 Max（arm64）、128 GB 統一記憶體、macOS 27.2.1，2026-12-10。  
Homebrew `python@3.12`（3.12.15）、`ffmpeg` 9.0.2。  
虛擬環境：`~/.venvs/meeting-m0`（獨立，不影響主 `.venv`）。  
測試音訊由 macOS `say`（Meijia + Grandpa zh_TW 聲音）合成，存於 `/tmp/m0/`，非會議內容。

## 環境表

| 套件 | 版本 | 備註 |
|---|---|---|
| mlx | 0.32.5 | |
| mlx-whisper | 0.4.3 | |
| mlx-audio | 0.6.10 | Cohere 路徑 |
| qwen3-asr-mlx | 0.3.0 | Qwen3 路徑 |
| torch | 2.15.0 | |
| torchaudio | 2.11.1 | |
| transformers | 5.27.0 | Cohere（Colab 路徑）+ Breeze transformers + Nemotron-3 |
| huggingface\_hub | 2.6.0 | |
| pyannote.audio | 4.2.0 | |
| llama-server | 1.1.1 (build 12977) | Homebrew `llama.cpp`，Metal |
| psutil | 7.2.2 | 記憶體量測 |

## 測試音訊

| 名稱 | 長度 | 聲音 | 關鍵術語 |
|---|---|---|---|
| `clip1.wav` | 15.6 s | Meijia | 資安署、資通系統、防護基準、數發部、共契、GCB、ISMS |
| `clip2.wav` | 19.1 s | Meijia | VANS、ISMS、資安署、防護基準、新進人員、育嬰假、管考系統 |
| `clip3.wav` | 20.1 s | Meijia | GCB、EOS、ISMS、主導稽核員、資安治理委員會、共契、數發部 |
| `clip4_two_voices.wav` | 18.9 s | Grandpa（0–10 s）+ Meijia（11–19 s） | 說話者切換測試 |

---

## 1. Engine 實測

### 1.1 Whisper Large-v3-turbo（基準）

| 項目 | 值 |
|---|---|
| 套件 | mlx-whisper 0.4.3 |
| 模型 | `mlx-community/whisper-large-v3-turbo` |
| 呼叫方式 | `mlx_whisper.transcribe(path, path_or_hf_repo=MODEL, language="zh", word_timestamps=True)` |
| 首次載入（含下載） | ~50 s（已快取後 ~3.8 s） |
| 轉錄速度（已快取） | clip1（15.6 s）：0.33 s；clip2–3：0.32 s |
| 峰值記憶體（RSS） | 1.90 GB |
| 單字時間戳記格式 | `{'word': '今天的', 'start': float, 'end': float, 'probability': float}`（whisper 分組，CJK 多字） |
| 術語正確率（clip1，無提示） | GCB ✓、ISMS → ISOMS ✗、資安署 ✓（輸出簡體需 OpenCC）、數發部 → 署发布 ✗、共契 → 供气 ✗、育嬰假 → 预应嫁 ✗ |

---

### 1.2 Cohere（`cohere-transcribe-2.0-bf16`）

| 項目 | 值 |
|---|---|
| 套件 | mlx-audio 0.6.10 |
| 模型 | `nativ-community/cohere-transcribe-2.0-bf16`（bf16，無量化） |
| 呼叫方式 | `load_model(MODEL).generate(clip, language="zh", word_timestamps=True)` |
| 模型類型 | mlx-audio `cohere_asr_v2`（非 whisper 架構） |
| 首次載入（含下載 11 檔） | 208 s；後續快取命中 ≈ 0 s |
| 轉錄速度（已快取） | clip1：0.22 s；clip2–3：0.21–0.22 s |
| 峰值 MLX 記憶體 | 4.393 GB |
| RSS | 4.72 GB |
| 單字時間戳記格式 | **每個 CJK 字元一筆**，英文字母為子詞片段：`{'word': '今', 'text': '今', 'start': 0.0, 'end': 0.24}`。精度約 80 ms（非 spec 標示之 10 ms）。英文字母各自一筆（G/C/B 分開）。 |
| 詞彙提示 | **不支援**（`generate()` 無 prompt 參數） |
| 輸出語言 | 簡體中文，需 OpenCC 轉繁 |
| 術語正確率（clip1，無提示） | GCB（拆成 G/C/B）、ISMS → ISMs ✗（大小寫不穩）、資安署 → 自安署 ✗、數發部 → 署发布 ✗、共契 → 供气 ✗ |

> `STTOutput.segments` 的 `start/end` 是段落起訖；`segment["words"]` 才是字元級時間戳記。

---

### 1.3 Breeze（`Breeze-ASR-25`）

#### 路徑 A：mlx-whisper（Maxkuo/Breeze-ASR-25-mlx-q8）

BRlin/Breeze-ASR-25-mlx-bf16 無法載入（config 含多餘 transformers 欄位，mlx-whisper `ModelDimensions.__init__()` 拒絕）。使用社群轉換的 Q8 量化版。

| 項目 | 值 |
|---|---|
| 模型 | `Maxkuo/Breeze-ASR-25-mlx-q8`（Q8 量化） |
| 呼叫方式 | `mlx_whisper.transcribe(path, path_or_hf_repo=MODEL, language="zh", word_timestamps=True, initial_prompt=PROMPT)` |
| 首次載入（含下載） | 92 s；後續快取命中 ≈ 0 s |
| 轉錄速度（已快取） | clip2–3：1.4 s / 20 s 音訊 |
| 峰值 MLX 記憶體 | 2.528 GB |
| RSS | 5.06 GB |
| 單字時間戳記格式 | 同 mlx-whisper 標準格式：`{'word': '今天的', 'start': float, 'end': float, 'probability': float}` |
| `word_timestamps=True` | ✓ 可用 |
| 輸出語言 | **繁體中文**（Breeze 原生繁中） |

**A/B 詞彙提示（initial\_prompt）效果**：

| 術語 | 無提示 | 有提示 | 改善 |
|---|---|---|---|
| 數發部 | 署發布 | **數發部** | ✓ |
| 共契 | 供契 | **共契** | ✓ |
| ISMS | isms | **ISMS** | ✓ |
| VANS | Vans | **VANS** | ✓ |
| GCB | GCB | GCB | — |
| 資安署 | 資安署 | 資安署 | — |

#### 路徑 B：transformers on MPS（MediaTek-Research/Breeze-ASR-25）

| 項目 | 值 |
|---|---|
| 首次載入（含下載 3 GB） | 435 s |
| 轉錄速度 | clip1（15.6 s）：2.59 s（比 MLX 路徑慢約 2×） |
| `return_timestamps='word'` | **無效**：`batch_decode` 回傳純文字 list，無個別 word offset |
| 輸出語言 | 繁體中文 |

**結論**：Breeze 在 Mac 建議走 mlx-whisper（Q8）；若需 bf16 無量化，需手動使用 mlx-whisper convert 腳本從官方模型轉換。

---

### 1.4 Qwen3-ASR（`Qwen3-ASR-1.7B-bf16`）

| 項目 | 值 |
|---|---|
| 套件 | qwen3-asr-mlx 0.3.0 |
| 模型 | `mlx-community/Qwen3-ASR-1.7B-bf16`（bf16，無量化） |
| 呼叫方式 | `Qwen3ASR.from_pretrained(MODEL).transcribe(path, language="zh", context=CONTEXT)` |
| 首次載入（含下載） | 168 s；後續快取命中 ≈ 0 s |
| 轉錄速度（已快取） | clip1：0.46 s；clip2–3：0.52–0.58 s |
| 峰值 MLX 記憶體 | 5.284 GB |
| RSS | 5.73 GB |
| 單字時間戳記 | **不支援**：`TranscriptionResult` 只有 `text`、`language`、`duration` |
| 輸出語言 | 簡體中文，需 OpenCC 轉繁 |

**A/B context（system prompt）效果**：

| 術語 | 無 context | 有 context | 改善 |
|---|---|---|---|
| 數發部 | 署发布 | 署发布 | ✗（同音錯誤未修正） |
| 共契 | 共气 | **共契** | ✓ |
| VANS | Vance | **VANS** | ✓ |
| ISMS | Items | **ISMS** | ✓ |

---

### 1.5 Engine 效能總覽（已快取，三段音訊合計）

| Engine | 模型 / 量化 | 3 clips 時間 | 峰值 MLX | RSS | 術語命中（無提示） | 單字時間戳記 |
|---|---|---|---|---|---|---|
| whisper | large-v3-turbo（bf16） | 0.97 s | ~1.9 GB | 1.9 GB | 中等 | ✓ 組字級 |
| cohere | cohere-transcribe-2.0-bf16 | 0.65 s | 4.4 GB | 4.7 GB | 低（正確率差） | ✓ 字元級 |
| breeze | Breeze-ASR-25-mlx-q8 | 4.3 s | 2.5 GB | 5.1 GB | 高（+提示後更佳） | ✓ 組字級 |
| qwen3 | Qwen3-ASR-1.7B-bf16 | 1.5 s | 5.3 GB | 5.7 GB | 中等（+context 改善） | ✗ 無 |

---

## 2. 詞彙偏置 A/B 測試

breeze `initial_prompt`（≤ 200 tokens）對 clip1–2 的四個術語均有效。  
qwen3 `context`（system 訊息）對 3 / 4 術語有效；「數發部→署发布」即使提示也無法修正（同音混淆）。  
cohere 無詞彙偏置介面（不支援）。

---

## 3. 並行 vs 依序執行

三個 Engine（cohere + breeze + qwen3）各跑三段音訊（3 clips，模型已快取）：

| 模式 | 總耗時 | 備註 |
|---|---|---|
| 依序 | 8.22 s | cohere 1.1 s、breeze 5.0 s、qwen3 2.1 s |
| 並行（三個獨立子程序） | 5.28 s | 節省 ~37%；Metal GPU 可同時服務多個程序 |

**建議**：`engine_concurrency = 3`（並行）。  
三個模型同時載入合計 ~12.2 GB（cohere 4.4 + breeze 2.5 + qwen3 5.3），遠低於 128 GB 上限。

---

## 4. 說話者辨識

### 4.1 Nemotron-3-Diarization（`nvidia/Nemotron-3-Diarization`）

| 項目 | 值 |
|---|---|
| 套件 | transformers 5.27.0 |
| 裝置 | MPS ✓（`device_map` 不可用；改 `.to("mps")` 後正常） |
| 載入時間 | 24.3 s（無需 HF\_TOKEN） |
| RSS delta | 0.60 GB |
| 推論時間（18.9 s 音訊） | 0.67 s |
| 輸出格式 | `[{'Start': float, 'End': float, 'Speaker': int}, ...]` |
| `extract_speaker_dict` 參數 | `processor.extract_speaker_dict(logits, attention_mask)` |
| 結果（二聲音合成）| 偵測到 2 個說話者，切換點有偏差（合成聲音聲學變異不足）|

> transformers 5.27.0 的 `torch_dtype` 參數已棄用，應改用 `dtype`。

### 4.2 pyannote.audio 4.2.0 + `pyannote/speaker-diarization-community-1`

| 項目 | 結果 |
|---|---|
| `Pipeline.from_pretrained` 新 API | `token=HF_TOKEN`（舊 `use_auth_token=` 已移除） |
| speaker-diarization-community-1 存取 | **403 Forbidden**：HF\_TOKEN 有效，但使用者尚未接受 community-1 用戶條款 |
| speaker-diarization-3.1 透過 pyannote 4 | 同樣 403：pyannote 4.x 中 3.1 的 config 內 PLDA 資源指向 community-1 |

**版本相容性**：pyannote.audio 4.2.0 在 torch 2.15.0 / torchaudio 2.11.1 / huggingface\_hub 2.6.0 下 `pip check` 無衝突，且**不再依賴 speechbrain**。

---

## 5. 本機 LLM（llama-server + Metal）

### 5.1 目標模型下載狀況

`unsloth/Qwen4-35B-A3B-GGUF`（UD-Q4\_K\_XL）兩個分片合計 **36.24 GB**（Part 1: 23 GB / Part 2: 11 GB），下載於 spike 後背景完成（Part 1: 1239 s、Part 2: 471 s，合計 1710 s）。

### 5.2 API 相容性測試（Qwen3-1.7B Q4\_K\_M 代理）

| 項目 | 值 |
|---|---|
| 工具 | Homebrew llama.cpp v1.1.1（build 12977），Metal 後端 |
| 命令 | `llama-server -m MODEL --port 8081 -ngl 99 --ctx-size 4096 --jinja --temp 1.0 --top-p 0.95 --top-k 20 --min-p 0.0` |
| 代理模型 | `unsloth/Qwen3-1.7B-GGUF`（Qwen3-1.7B-Q4\_K\_M，1.11 GB） |
| `response_format: {"type":"json_schema",...}` | **生效** ✓：`finish_reason: stop`，回傳 JSON 有效且符合 schema |
| schema 結構（spec §8.1） | `segments[].{segment_id, corrected_text, applied_corrections[].{term_id, wrong_span, canonical_term, confidence, reason}}` |
| 推論速度（Qwen3-1.7B Q4\_K\_M Metal） | **243–249 tokens/s** |
| 術語校正品質（1.7B 模型） | 多數術語方向正確，但偶有混淆（1.7B 語意理解有限）；35B 預期更佳 |

### 5.3 實際目標模型測試（Qwen4-35B-A3B UD-Q4\_K\_XL）

下載完成後，以同一組 llama-server 參數（`-ngl 99`，Metal 全卸載）啟動並執行三引擎融合校正任務。

| 項目 | 值 |
|---|---|
| 模型 | `unsloth/Qwen4-35B-A3B-GGUF`（UD-Q4\_K\_XL，兩片合計 ~34 GB） |
| 模型載入時間 | **~1.6 s**（Metal mmap，兩片分片自動串接） |
| 推論速度（冷啟動，114 prompt tokens → 114 completion tokens） | **53.0 tokens/s** |
| 推論速度（暖快取，KV cache 命中，114 prompt tokens → 128 completion tokens） | **87.8 tokens/s** |
| 融合校正品質 | 正確融合「生成式 AI（Generative AI）」，理解語境優於 1.7B |
| 警告 | `blk.40.*` 一批未用張量（`hc_attn_*`、`nextn.*` 等）被略過；llama.cpp 1.1.1 尚未支援 Qwen4 MLA/nextn 架構，但推論功能正常 |
| JSON schema | `response_format json_schema` 在 35B 模型上同樣生效 ✓ |

> Qwen4-35B-A3B 實際 tokens/s（53–88 t/s）遠超原預估（15–40 t/s）；M5 Max 128 GB 統一記憶體可全卸載 34 GB 模型至 GPU，記憶體頻寬（546 GB/s）是關鍵優勢。

---

## 6. 版本相容性結論

### 6.1 可移除的 `pyproject.toml` 版本上限

| 舊上限 | 原因（2026-10-19） | 新版本相容 | 建議 |
|---|---|---|---|
| `torch<2.6` | torch.load weights\_only=True 破壞 pyannote 3.x | pyannote 4.x 與 torch 2.15 相容 | **可移除**（需升級 pyannote>=4） |
| `torchaudio<2.6` | torchaudio 2.9 移除 AudioMetaData | pyannote 4.x 與 torchaudio 2.11 相容 | **可移除**（需升級 pyannote>=4） |
| `huggingface_hub<1.0` | pyannote 3.x 使用棄用的 `use_auth_token` | pyannote 4.x 使用 `token=` 新 API | **可移除**（需升級 pyannote>=4） |
| `speechbrain<1.1` | speechbrain 1.1.2 要求 torch>=2.7.1 | pyannote 4.x **不再依賴 speechbrain** | **可移除** |

**條件**：升級至 `pyannote.audio>=4` 後，使用者需在 HuggingFace 接受 `pyannote/speaker-diarization-community-1` 條款（無論使用 community-1 或 3.1 模型，因後者的 PLDA 在 pyannote 4.x 中指向 community-1）。

### 6.2 spike venv 中無衝突的完整套件集

```
mlx>=0.32.5
mlx-whisper>=0.4.3
mlx-audio>=0.6.10
qwen3-asr-mlx>=0.3.0
torch>=2.15.0
torchaudio>=2.11.0
transformers>=5.27.0
huggingface_hub>=2.6.0
pyannote.audio>=4.2.0
accelerate
soundfile
psutil
```

`pip check` 無衝突。**一個 venv 可同時容納三個 Engine + Nemotron-3 + pyannote 4**。

---

## 7. 與規格書比對

### 確認項目（§13 待實測清單）

| 規格條文 | 確認 | 實測結果 |
|---|---|---|
| §5.2 cohere 不支援詞彙提示 | ✓ 確認 | mlx-audio `cohere_asr_v2.generate()` 無 prompt 參數 |
| §5.2 cohere 原生單字時間戳記 | ✓ 確認（精度修正） | 有 `word_timestamps=True`，回傳每 CJK 字元一筆 |
| §5.2 breeze `initial_prompt`（≤ 200 tokens） | ✓ 確認有效 | A/B 測試顯示 4/4 術語改善 |
| §5.2 breeze `word_timestamps=True` | ✓ 確認可用 | mlx-whisper 路徑有效；transformers MPS 路徑無 word offset |
| §5.2 qwen3 段落級，單字級需 Aligner | ✓ 確認 | `TranscriptionResult` 只有 `text/language/duration` |
| §5.2 qwen3 context biasing 有效 | ✓ 部分有效 | 3/4 術語改善，數發部無效 |
| §5.3 三 Engine 並行由 M0 決定 | ✓ 完成 | 並行 5.28 s vs 依序 8.22 s；建議 `engine_concurrency=3` |
| §5.3 128 GB 可同時載入三個 Engine | ✓ 確認 | 合計 ~12 GB，遠低於上限 |
| §6 Nemotron-3 在 MPS 執行 | ✓ 確認 | `.to("mps")` 正常；推論 0.67 s / 19 s 音訊 |
| §6 pyannote community-1 | ✗ 待接受條款 | 403 Forbidden；需接受 community-1 用戶條款 |
| §8 `response_format json_schema` 生效 | ✓ 確認 | llama-server 1.1.1 Metal，`finish_reason: stop` |
| §13 Engine MLX 路徑實際可用性 | ✓ 確認（cohere bf16、qwen3 bf16；breeze q8） | cohere bf16 ✓、qwen3 bf16 ✓、breeze 無現成 bf16 mlx-whisper 相容格式 |

### 規格不符項目（需更新規格）

| 規格條文 | 原文說法 | 實測發現 | 建議修正 |
|---|---|---|---|
| §5.2 cohere「原生單字級（10 ms）」 | 10 ms 精度 | 實際精度約 **80 ms**（`word_boundary_head` 以 8 frame 步距計算，每 frame ~10 ms → 80 ms） | 修正為「原生字元級（~80 ms）」 |
| §5.2 cohere 時間戳記為「單字級」 | 語言學上的「詞」 | 實際為**每個 CJK 字元一筆**，英文字母為子詞片段（G/C/B 各一筆） | 修正為「字元級（CJK）/ 子詞級（Latin）」 |
| §5.2 breeze MLX 路徑「MLX 轉換權重」 | 未明示 repo | 現有 BRlin bf16 transformers 格式（mlx-whisper 無法載入）；Maxkuo q8 可載入；無現成 bf16 mlx-whisper 相容 repo | 明示使用 `Maxkuo/Breeze-ASR-25-mlx-q8` 或手動轉換 |
| §6 pyannote 3.1 後端可繼續使用 | spec 保留 `pyannote-3.1` | pyannote 4.x 中 3.1 的 PLDA 指向 community-1；需接受相同條款 | 更新 §6：「`pyannote-3.1` 後端在 pyannote 4.x 中亦需 community-1 存取權限」 |

---

## 8. 建議

| 項目 | 建議 |
|---|---|
| `engine_concurrency` 預設 | **3**（並行），節省約 37% 時間，128 GB 無記憶體壓力 |
| `timing_engine` | **cohere**（維持 §5.3 建議）：0.22 s / 15 s 音訊，字元級時間戳記（~80 ms），速度最快 |
| pyannote 版本上限 | **全部移除**（需使用者接受 community-1 條款後更新 `pyproject.toml`，升級至 `pyannote.audio>=4`） |
| 預設說話者辨識後端 | **nemotron3**：無需 HF\_TOKEN，MPS 下可運作，0.67 s / 19 s |
| Qwen4-35B 本機 LLM | **53 t/s（冷）/ 88 t/s（暖）**，遠超預估；JSON schema 在 35B 亦生效；建議生產採用此模型 |

---

## 附錄：呼叫片段

### Cohere

```python
from mlx_audio.stt.utils import load_model

model = load_model("nativ-community/cohere-transcribe-2.0-bf16")
result = model.generate(audio_path, language="zh", word_timestamps=True)
# result.segments[i]["words"]: [{"word": char, "text": char, "start": float, "end": float}]
```

### Breeze（mlx-whisper）

```python
import mlx_whisper

PROMPT = "繁體中文逐字稿。相關專業術語包含：資安署、數發部、共契、GCB、ISMS。"
result = mlx_whisper.transcribe(
    audio_path,
    path_or_hf_repo="Maxkuo/Breeze-ASR-25-mlx-q8",
    language="zh",
    word_timestamps=True,
    initial_prompt=PROMPT,
)
```

### Qwen3-ASR

```python
from qwen3_asr_mlx import Qwen3ASR

model = Qwen3ASR.from_pretrained("mlx-community/Qwen3-ASR-1.7B-bf16")
model.warm_up()
result = model.transcribe(
    audio_path,
    language="zh",
    context="請將此音訊逐字轉錄為繁體中文。若聽見同音專有名詞，請優先參考：資安署、數發部、共契。",
)
```

### Nemotron-3（transformers on MPS）

```python
import torch, soundfile as sf
from transformers import AutoModelForAudioFrameClassification, AutoProcessor

processor = AutoProcessor.from_pretrained("nvidia/Nemotron-3-Diarization")
model = AutoModelForAudioFrameClassification.from_pretrained(
    "nvidia/Nemotron-3-Diarization", dtype=torch.float32
).to("mps")
audio_arr, sr = sf.read(audio_path, dtype="float32")
inputs = processor(audio_arr, sampling_rate=sr, return_tensors="pt").to("mps")
with torch.inference_mode():
    logits = model(**inputs).logits
segments = processor.extract_speaker_dict(logits, inputs.get("attention_mask"))
# segments: [{"Start": float, "End": float, "Speaker": int}, ...]
```

### llama-server（JSON schema）

```python
import requests, json

resp = requests.post("http://127.0.0.1:8081/v1/chat/completions", json={
    "model": "Qwen4",
    "messages": [
        {"role": "system", "content": "輸出 JSON。"},
        {"role": "user", "content": f"融合校正：{json.dumps(segments, ensure_ascii=False)}"}
    ],
    "max_tokens": 2048,
    "temperature": 0.3,
    "response_format": {
        "type": "json_schema",
        "json_schema": {"name": "fusion", "schema": SCHEMA, "strict": True}
    }
})
result = json.loads(resp.json()["choices"][0]["message"]["content"])
```
