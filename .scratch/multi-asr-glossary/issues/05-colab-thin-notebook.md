# 05: M1：Colab 改為 import 共用套件

**What to build:** notebook 改成：安裝（`pip install git+https://github.com/takahope/meeting_stt`）→ 設定 → 讀 `asr_prompts.json`（可選）→ 呼叫套件的 CUDA Engine 與 Nemotron-3 → 輸出可下載的 `raw_asr.json`。現有 transformers 呼叫碼移入 `pipeline/engines/` 的 CUDA 實作；FastAPI 新增 `POST /api/v1/transcribe`。

**Blocked by:** 04

**Status:** done（2026-12-10，Colab T4 實機驗證；僅剩 git+ 安裝待推上 GitHub 後確認）

**參考：** spec `docs/specs/2026-12-10-multi-asr-self-evolving-glossary-design.md` §7、§10.2、驗收 7；用語依 `GLOSSARY.md`。

- [x] notebook 不含 pipeline 邏輯，只有安裝、設定、呼叫 cell
- [x] Colab 產出的 `raw_asr.json` 可在 Mac 以 `import-raw` 處理（結束碼 0；無單字時間 → 計時走 proportional）
- [x] CUDA 實作在非 CUDA 環境可 import（延遲 import）

**Colab 實機驗證清單（2026-12-10，T4；L4 當時 503 無容量）：**
- [ ] `pip install "meeting-pipeline[colab] @ git+https://github.com/takahope/meeting_stt@feat/multi-asr-glossary"` 安裝成功——分支未推上 GitHub，改以本機建的 wheel 驗證 `pip install <wheel>[colab]` 成功；git+ 路徑待推送後再確認
- [x] `run_colab_transcription()` 以真實 GPU 跑完 cohere／breeze／qwen3 + nemotron3-cuda（合成雙聲音音訊切成 2 段、2 位說話者）
- [x] transformers 5.x 下 `dtype=`（Nemotron-3、Cohere）、Breeze `get_prompt_ids` 可用。Qwen3 **不是** chat template：processor 的 `apply_transcription_request(audio=, prompt=)` 才是提示詞入口（實測「供氣」→「共契」），引擎已改用 `prompt=`
- [x] Cohere 透過 transformers pipeline `return_timestamps="word"`：**不可用**（非 Whisper 模型不支援），改用 `apply_transcription_request` + `generate`，words 為 None。Breeze transformers 路徑同樣沒有單字時間，Colab 三引擎皆無 → `import-raw` 走 proportional 計時
- [x] FastAPI `POST /api/v1/transcribe` 可用（修正：移除 `from __future__ import annotations`，否則 UploadFile 註記無法解析；端點改同步 def 以免 GPU 工作卡住 `/health`）

**實測耗時（T4，15.4 s 音訊，含模型下載後的第二支）：** cohere 21.8 s、breeze 12.8 s、qwen3 16.7 s。
