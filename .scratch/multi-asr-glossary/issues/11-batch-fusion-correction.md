# 11: M4：批次融合校正

**What to build:** 每批約 10 段 + 前後各 1 段上下文，依 Provider `max_prompt_bytes` 縮小；JSON schema 驗證、重試 1 次、失敗退回最佳單一 Engine + 規則式替換；程式計算 context_snippet；結果寫入本機 jobs.db。

**Blocked by:** 06、07、09

**Status:** done

**參考：** spec `docs/specs/2026-12-10-multi-asr-self-evolving-glossary-design.md` §8.1；用語依 `GLOSSARY.md`。

- [x] 同一份 raw_asr.json 在不同平台產生位元組相同的批次與 prompt（驗收 1）
- [x] LLM 回傳缺段、多段、非 JSON 時的退回路徑有測試
- [x] agy 的 100,000 bytes 上限下批次自動縮小
