# 15: M5：HTTP 審閱 API

**What to build:** `meeting serve`：FastAPI 提供 jobs、segments、final、glossary 端點，服務層與 CLI 共用；為未來前端預留。

**Blocked by:** 14

**Status:** done

**參考：** spec `docs/specs/2026-12-10-multi-asr-self-evolving-glossary-design.md` §10.2；用語依 `GLOSSARY.md`。

- [x] `PUT /jobs/{id}/final` 與 `meeting learn` 產生相同的詞庫變更
- [x] 預設只綁 127.0.0.1
