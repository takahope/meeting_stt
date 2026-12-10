# 03: M1：計時投影

**What to build:** 把 Segment 的融合文字對齊回 Timing Engine 的單字時間，產出 `WordToken` 清單交給既有 `chunk_subtitles`；Timing Engine 無時間時依 Text Unit 比例分配。

**Blocked by:** 02

**Status:** done

**參考：** spec `docs/specs/2026-12-10-multi-asr-self-evolving-glossary-design.md` §6；用語依 `GLOSSARY.md`。

- [x] 相同／替換字元繼承時間；插入字元線性內插；刪除不影響單調性
- [x] 所有 Word 時間單調不減且落在 Segment 起訖內（驗收 6）
- [x] Timing Engine 失敗時退回比例分配並在報告標記
- [x] 投影結果經 `chunk_subtitles` → `export_srt` 符合舊規格字幕條規則
