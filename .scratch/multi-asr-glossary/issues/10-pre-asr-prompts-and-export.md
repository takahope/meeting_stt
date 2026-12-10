# 10: M3：Stage 1 提示詞編譯與 export-prompts

**What to build:** `build_pre_asr_prompts`：依 `priority_weight * ln(hit_count+2)` 排序，只取 active 詞與已驗證別名；breeze ≤ 200 tokens 前文格式、qwen3 30–45 詞指令格式、cohere 不注入；`meeting export-prompts` 輸出 `asr_prompts.json`；Engine 讀取並注入。規則式替換（只用已驗證別名）也在此實作。

**Blocked by:** 09

**Status:** open

**參考：** spec `docs/specs/2026-12-10-multi-asr-self-evolving-glossary-design.md` §5.4、§7.1；用語依 `GLOSSARY.md`。

- [ ] breeze 提示詞超長時從低分詞截斷，tokenizer 計數 ≤ 200
- [ ] `is_verified=0` 的別名不出現在 `asr_prompts.json`，也不觸發規則式替換（驗收 4）
- [ ] `asr_prompts.json` 不含會議內容
