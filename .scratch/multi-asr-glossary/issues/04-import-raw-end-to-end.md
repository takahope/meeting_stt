# 04: M1：`import-raw` 端到端（單引擎、無 LLM）

**What to build:** `meeting import-raw raw_asr.json` 不經 LLM，直接取 Timing Engine（或第一個成功的 Engine）文字 → 計時投影 → `.srt`、`_transcript.md`。建立 `meeting` 子指令骨架與 `--json`、結束碼 0/1/2/3；`meeting_pipeline.py` 舊入口維持相容。

**Blocked by:** 03

**Status:** open

**參考：** spec `docs/specs/2026-12-10-multi-asr-self-evolving-glossary-design.md` §4、§10.1、§11；用語依 `GLOSSARY.md`。

- [ ] `--json` 時 stdout 只有一個 JSON 物件，進度在 stderr
- [ ] 參數錯誤在建立輸出目錄前以 2 結束；所有 Engine 失敗以 3 結束
- [ ] 防覆寫規則延伸到新輸出組
- [ ] 既有測試全數通過（`meeting_pipeline.py <錄音>`、`--summarize-only`）
