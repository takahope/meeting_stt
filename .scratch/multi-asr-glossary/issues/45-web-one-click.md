# 45: 一鍵層：首頁、處理中、結果

**Labels:** `ready-for-agent`

**Status:** todo

**Blocked by:** 32、48

**Spec:** `docs/specs/2026-12-12-one-click-meeting-design.md` §7.2–7.4

## 驗收重點

- [ ] 首頁：多檔拖放加選填名稱、狀態燈（紅色時停用拖放區）、工作台按鈕、最近的會議
- [ ] 處理中：步驟條、階段進度、llm_loading 提示、排隊位置、分頁標題進度、瀏覽器通知、failed 時可重試
- [ ] 結果：會議總結 Markdown、逐字稿與字幕分頁、下載、說話者命名（ticket 43）、工作台審閱連結
- [ ] 測試：多檔上傳、紅燈停用、輪詢與階段顯示、通知（mock）、改名後重新載入

## 給實作者
- 交接文件：`.scratch/multi-asr-glossary/HANDOFF-frontend.md`（共用約定、API 契約、審查重點；**開工前必讀**）
- 設計稿：`web/design/screens/oneclick-home/`、`oneclick-processing/`、`oneclick-result/`
- API：`POST /api/v1/recordings`（multipart `audio` 加選填 `title`；400／503／507 要顯示 `detail`）、`GET /api/v1/jobs?kind=recording`（ticket 48）、`GET /api/v1/jobs/{id}`（`stage`、`stage_progress`、`llm_loading`、`queue_position`（ticket 48）、`error_message`）、`POST /api/v1/jobs/{id}/rerun`、`GET /api/v1/jobs/{id}/files/{kind}`（`summary`、`transcript`、`srt`、`transcript_docx`）、`PUT /api/v1/jobs/{id}/speakers`、`GET /api/v1/system/status`（狀態燈）
- 路由：`/`、`/m/:id`（依狀態切換處理中或結果）
- 會議總結用安全的 Markdown 渲染（例如 `react-markdown`，不允許原始 HTML）
- 說話者命名送出後重新載入逐字稿與字幕；後端回 400（重複或不合法名稱）時，要把 `detail` 顯示在對應欄位旁
- 通知：第一次上傳時請求 Notification 權限；被拒絕時不再詢問
