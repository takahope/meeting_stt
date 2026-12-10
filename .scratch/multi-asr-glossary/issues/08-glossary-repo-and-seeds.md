# 08: M3：詞庫 repository、migration 與種子詞庫

**What to build:** `GlossaryRepo`／`JobRepo` 介面，SQLite 與 PostgreSQL 共用同一組 SQL；migration；docker compose 起 PostgreSQL；`meeting glossary import|list|add|stats`；匯入資安種子詞庫（30–50 詞，來源為 test3 校正結果）。

**Blocked by:** None

**Status:** done（2026-12-10；SQLite 78 passed，PostgreSQL 17 實機 80 passed）

**參考：** spec `docs/specs/2026-12-10-multi-asr-self-evolving-glossary-design.md` §9.1、§9.2、§9.4；用語依 `GLOSSARY.md`。

- [x] 同一組 repository 測試在 SQLite 與 PostgreSQL（docker）都通過
- [x] 任務與稽核紀錄只寫本機 jobs.db，共用庫無會議內容（驗收 5 的資料層部分）
- [x] `seeds/資安.csv` 進 git，不含會議內容
