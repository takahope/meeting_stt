# 02: M1：Engine 轉接介面、Segment 切分與 raw_asr.json

**What to build:** 定義 `AsrEngine` Protocol、`EngineResult`、說話者辨識後端介面與 Segment 切分（同說話者間隔 ≤ 1.5 s 合併、≤ 28 s、補 150 ms、失敗退回靜音切分），以及 `raw_asr.json` 的讀寫與 schema 驗證。以替身 Engine 測試，不需真實模型。

**Blocked by:** 01

**Status:** open

**參考：** spec `docs/specs/2026-12-10-multi-asr-self-evolving-glossary-design.md` §4、§5.1、§6、§7.2；用語依 `GLOSSARY.md`。

- [ ] Segment 切分規則逐條有測試（含說話者辨識失敗的退回路徑）
- [ ] N 個替身 Engine 跑完全部 Segment 後各自 `release()`，任一拋錯被記錄在 `results[engine].error` 且不中斷
- [ ] `raw_asr.json` 往返序列化一致；schema_version 不符時明確報錯
- [ ] OpenCC 轉繁與幻覺過濾套用在每個 Engine 的輸出
