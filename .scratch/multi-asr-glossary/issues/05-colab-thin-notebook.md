# 05: M1：Colab 改為 import 共用套件

**What to build:** notebook 改成：安裝（`pip install git+https://github.com/takahope/meeting_stt`）→ 設定 → 讀 `asr_prompts.json`（可選）→ 呼叫套件的 CUDA Engine 與 Nemotron-3 → 輸出可下載的 `raw_asr.json`。現有 transformers 呼叫碼移入 `pipeline/engines/` 的 CUDA 實作；FastAPI 新增 `POST /api/v1/transcribe`。

**Blocked by:** 04

**Status:** open

**參考：** spec `docs/specs/2026-12-10-multi-asr-self-evolving-glossary-design.md` §7、§10.2、驗收 7；用語依 `GLOSSARY.md`。

- [ ] notebook 不含 pipeline 邏輯，只有安裝、設定、呼叫 cell
- [ ] Colab 產出的 `raw_asr.json` 可在 Mac 以 `import-raw` 處理
- [ ] CUDA 實作在非 CUDA 環境可 import（延遲 import）
