# 12: M4：軌道 A 自動回寫

**What to build:** 解析 applied_corrections，依門檻（confidence ≥ 0.85、拼音相似度 ≥ 0.75）寫入未驗證別名、累計 3 次升級、`hit_count+1`、記錄 `created_by`；不建立新標準詞；`meeting glossary revoke`。

**Blocked by:** 11、08

**Status:** done

**參考：** spec `docs/specs/2026-12-10-multi-asr-self-evolving-glossary-design.md` §9.3；用語依 `GLOSSARY.md`。

- [x] 冷啟動測試後「西批歐」以 `llm_auto` 寫入別名表
- [x] 同一別名第 3 次出現時自動升為已驗證（插入算第 1 次，第 3 次升格）
- [x] revoke 可依使用者與日期撤回

**實作摘要：**
- `pipeline/glossary/writeback.py`：`apply_track_a()`、`TrackAReport`
- `pipeline/glossary/retrieval.py`：新增 `compute_phonetic_similarity()` 公開函式
- `pipeline/glossary/repo.py`：`GlossaryRepo.get_alias()`、`revoke_aliases()` 加入抽象介面與 SQLite／PG 實作
- `pipeline/glossary/cli.py`：`revoke` 子指令（含 `--dry-run`）
- `tests/test_writeback.py`：29 個測試（SQLite 26 + PG 3）
