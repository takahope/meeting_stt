# 45: 一鍵層：首頁、處理中、結果

**Labels:** `ready-for-agent`

**Status:** todo

**Blocked by:** 32

**Spec:** `docs/specs/2026-12-12-one-click-meeting-design.md` §7.2–7.4

## 驗收重點

- [ ] 首頁：多檔拖放加選填名稱、狀態燈（紅色時停用拖放區）、工作台按鈕、最近的會議
- [ ] 處理中：步驟條、階段進度、llm_loading 提示、排隊位置、分頁標題進度、瀏覽器通知、failed 時可重試
- [ ] 結果：會議總結 Markdown、逐字稿與字幕分頁、下載、說話者命名（ticket 43）、工作台審閱連結
- [ ] 測試：多檔上傳、紅燈停用、輪詢與階段顯示、通知（mock）、改名後重新載入
