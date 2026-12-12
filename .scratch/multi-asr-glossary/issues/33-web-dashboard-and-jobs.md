# 33: 儀表板、任務列表、新建任務、任務詳情

**Labels:** `ready-for-agent`

**Status:** todo

**Blocked by:** 32

**Spec:** `docs/specs/2026-12-12-review-frontend-design.md` §B3 #1–4

## 驗收重點

- [ ] 儀表板：詞庫統計、近期任務、待審別名數、健康狀態
- [ ] 任務列表：分頁、篩選、狀態徽章、可用產物圖示；running 的任務會輪詢更新
- [ ] 新建任務：拖放 raw_asr.json 與所有建單選項，LLM 下拉選單列出設定檔；送出後導向任務詳情
- [ ] 任務詳情：每 2 秒輪詢直到終止狀態；failed 顯示原因與重跑按鈕；產物預覽與下載
