# 05: M1：Colab 改為 import 共用套件

**What to build:** notebook 改成：安裝（`pip install git+https://github.com/takahope/meeting_stt`）→ 設定 → 讀 `asr_prompts.json`（可選）→ 呼叫套件的 CUDA Engine 與 Nemotron-3 → 輸出可下載的 `raw_asr.json`。現有 transformers 呼叫碼移入 `pipeline/engines/` 的 CUDA 實作；FastAPI 新增 `POST /api/v1/transcribe`。

**Blocked by:** 04

**Status:** 程式完成（2026-12-10）；待 Colab GPU 實機驗證

**參考：** spec `docs/specs/2026-12-10-multi-asr-self-evolving-glossary-design.md` §7、§10.2、驗收 7；用語依 `GLOSSARY.md`。

- [x] notebook 不含 pipeline 邏輯，只有安裝、設定、呼叫 cell
- [ ] Colab 產出的 `raw_asr.json` 可在 Mac 以 `import-raw` 處理
- [x] CUDA 實作在非 CUDA 環境可 import（延遲 import）

**Colab 實機驗證清單（需先把分支推上 GitHub）：**
- [ ] `pip install "meeting-pipeline[colab] @ git+https://github.com/takahope/meeting_stt@feat/multi-asr-glossary"` 安裝成功
- [ ] `run_colab_transcription()` 以真實 GPU 跑完 cohere／breeze／qwen3 + nemotron3-cuda
- [ ] transformers 5.x 下 `dtype=`（Nemotron-3、Cohere）、Breeze `get_prompt_ids`、Qwen3 chat template system 訊息實際可用
- [ ] Cohere 透過 transformers pipeline `return_timestamps="word"` 是否真的有單字時間（未驗證，可能沒有）
- [ ] FastAPI `POST /api/v1/transcribe` 可用
