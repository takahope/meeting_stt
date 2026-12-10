# 06: M2：LLM Provider 轉接層、隱私開關與設定檔

**What to build:** 實作 Provider 介面與 agy、claude、codex、openai-compat、local 五種 Provider，各自標記 locality；`privacy` 開關、`--llm`／`--correction-llm`／`--summary-llm`、`meeting_stt.toml` 設定檔讀取順序。既有 `summarizer` 改走 Provider（agy quirks 不變）。

**Blocked by:** None

**Status:** open

**參考：** spec `docs/specs/2026-12-10-multi-asr-self-evolving-glossary-design.md` §2、§8、§10.3、ADR 0002；用語依 `GLOSSARY.md`。

- [ ] `--local-only` 搭配 cloud Provider 在建立輸出目錄前以 2 結束（驗收 3）
- [ ] openai-compat 網址為 localhost／127.0.0.1 判定 local，可在設定檔覆寫
- [ ] 各 Provider 以替身子程序／HTTP 測試，不呼叫真實服務
- [ ] summarizer 既有測試全數通過
