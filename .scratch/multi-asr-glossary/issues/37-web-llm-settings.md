# 37: LLM 設定頁

**Labels:** `ready-for-agent`

**Status:** todo

**Blocked by:** 32（API 來自 28）

**Spec:** `docs/specs/2026-12-12-review-frontend-design.md` §B3 #9

## 驗收重點

- [ ] 隱私模式切換；設定檔清單附本機／雲端標籤
- [ ] 從範本新增；編輯 base_url、model（測試連線後可從下拉選）、金鑰（遮罩顯示，可更新或刪除）
- [ ] 指定預設的 llm、correction_llm、summary_llm；local-only 時雲端連線呈灰色、不能選（需有測試）
