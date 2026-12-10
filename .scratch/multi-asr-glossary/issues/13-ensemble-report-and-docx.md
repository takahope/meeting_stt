# 13: M4：引擎比對報告與 docx

**What to build:** 程式統計的 `_ensemble_report.md`（各 Engine 成功率、耗時、被校正比例、命中詞、新增別名、退回批次、`[?]` 數）；`--docx` 以 pypandoc_binary 轉檔。

**Blocked by:** 11

**Status:** open

**參考：** spec `docs/specs/2026-12-10-multi-asr-self-evolving-glossary-design.md` §11；用語依 `GLOSSARY.md`。

- [ ] 報告內容完全由資料計算，相同輸入產生相同報告
- [ ] `--docx` 對每份 Markdown 輸出各產生一份 docx，且納入防覆寫判斷
