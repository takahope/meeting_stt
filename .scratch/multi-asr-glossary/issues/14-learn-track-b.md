# 14: M5：`meeting learn` 軌道 B 人工回寫

**What to build:** 解析人工修改後的 `_transcript.md`，依 Segment 對齊 LLM 校正稿做 diff，過濾長度與贅詞，寫入已驗證別名或新增 candidate 標準詞，`priority_weight+0.5`。

**Blocked by:** 12

**Status:** open

**參考：** spec `docs/specs/2026-12-10-multi-asr-self-evolving-glossary-design.md` §9.3、code_artifact §4.2；用語依 `GLOSSARY.md`。

- [ ] 人工糾正新詞測試：「搜艾西」→ `SoIC` 自動建檔並建立已驗證別名
- [ ] 跨次演進測試：下次 `export-prompts` 含 `SoIC`，初稿出現「搜艾西」時規則式替換直接改對
- [ ] > 12 字的改寫與贅詞修改不寫入詞庫
