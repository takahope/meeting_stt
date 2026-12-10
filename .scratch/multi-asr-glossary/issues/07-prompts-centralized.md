# 07: M2：Prompt 集中到 pipeline/prompts/

**What to build:** 把總結、校正、ASR 提示詞範本移到 `pipeline/prompts/`，`summarizer.py` 與 Colab 都從這裡讀；`colab/prompt.md` 改為引用。

**Blocked by:** 06

**Status:** done

**參考：** spec `docs/specs/2026-12-10-multi-asr-self-evolving-glossary-design.md` §11.3；用語依 `GLOSSARY.md`。

- [x] 總結 prompt 輸出與移動前逐字相同（以測試鎖定）
- [x] 套件安裝後 prompt 檔案可被讀取（package data）
- [x] summarizer 移除舊的 agy subprocess 路徑，一律走 Provider（預設 `AgyProvider`）；agy quirks 只存在 `pipeline/llm/providers/agy.py` 一處，相關測試改 patch Provider
