# 12: M4：軌道 A 自動回寫

**What to build:** 解析 applied_corrections，依門檻（confidence ≥ 0.85、拼音相似度 ≥ 0.75）寫入未驗證別名、累計 3 次升級、`hit_count+1`、記錄 `created_by`；不建立新標準詞；`meeting glossary revoke`。

**Blocked by:** 11、08

**Status:** open

**參考：** spec `docs/specs/2026-12-10-multi-asr-self-evolving-glossary-design.md` §9.3；用語依 `GLOSSARY.md`。

- [ ] 冷啟動測試後「西批歐」以 `llm_auto` 寫入別名表
- [ ] 同一別名第 3 次出現時自動升為已驗證
- [ ] revoke 可依使用者與日期撤回
