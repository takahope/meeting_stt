# 45: 一鍵層：首頁、處理中、結果

**Labels:** `ready-for-agent`

**Status:** done

**Blocked by:** 32、48

**Spec:** `docs/specs/2026-12-12-one-click-meeting-design.md` §7.2–7.4

## 驗收重點

- [x] 首頁：多檔拖放加選填名稱、狀態燈（紅色時停用拖放區）、工作台按鈕、最近的會議
- [x] 處理中：步驟條、階段進度、llm_loading 提示、排隊位置、分頁標題進度、瀏覽器通知、failed 時可重試
- [x] 結果：會議總結 Markdown、逐字稿與字幕分頁、下載、說話者命名（ticket 43）、工作台審閱連結
- [x] 測試：多檔上傳、紅燈停用、輪詢與階段顯示、通知（mock）、改名後重新載入

## 給實作者
- 交接文件：`.scratch/multi-asr-glossary/HANDOFF-frontend.md`（共用約定、API 契約、審查重點；**開工前必讀**）
- 設計稿：`web/design/screens/oneclick-home/`、`oneclick-processing/`、`oneclick-result/`
- API：`POST /api/v1/recordings`（multipart `audio` 加選填 `title`；400／503／507 要顯示 `detail`）、`GET /api/v1/jobs?kind=recording`（ticket 48）、`GET /api/v1/jobs/{id}`（`stage`、`stage_progress`、`llm_loading`、`queue_position`（ticket 48）、`error_message`）、`POST /api/v1/jobs/{id}/rerun`、`GET /api/v1/jobs/{id}/files/{kind}`（`summary`、`transcript`、`srt`、`transcript_docx`）、`PUT /api/v1/jobs/{id}/speakers`、`GET /api/v1/system/status`（狀態燈）
- 路由：`/`、`/m/:id`（依狀態切換處理中或結果）
- 會議總結用安全的 Markdown 渲染（例如 `react-markdown`，不允許原始 HTML）
- 說話者命名送出後重新載入逐字稿與字幕；後端回 400（重複或不合法名稱）時，要把 `detail` 顯示在對應欄位旁
- 通知：第一次上傳時請求 Notification 權限；被拒絕時不再詢問

## 實作備註

- **檔案清單**：
  - `web/src/components/oneclick/formatters.ts`：錄音格式驗證、時長／經過時間／建立時間格式化、階段進度百分比計算、`transcript.md` 段落解析與說話者標籤擷取。
  - `web/src/components/oneclick/ProcessingView.tsx`：五階段步驟條（轉錄 → 說話者辨識 → 融合校正 → 會議總結 → 匯出）、`stage_progress` 進度條、`llm_loading` 與 `queue_position` 提示、失敗原因與重試按鈕。
  - `web/src/components/oneclick/ResultView.tsx`：會議總結安全 Markdown 渲染（`react-markdown`，未使用 `rehype-raw` 或 `dangerouslySetInnerHTML`）、`逐字稿`／`字幕`分頁切換、帶 `buildAuthHeaders()` 的 Blob 下載（`.docx` / `.md` / `.srt`）、說話者命名表單與 400 欄位錯誤顯示、工作台逐段審閱連結。
  - `web/src/pages/oneclick/OneClickHomePage.tsx`：系統狀態紅燈停用拖放區與原因顯示、多檔拖放／選檔與選填會議名稱（預設去副檔名）、防連點送出、首次上傳請求 `Notification.requestPermission()`（以 `localStorage` 記錄不重問）、單檔跳轉 `/m/:id`、多檔依序建單並刷新列表、「最近的會議」輪詢與點擊導向。
  - `web/src/pages/oneclick/OneClickMeetingPage.tsx`：`useSmartPollInterval` 智慧輪詢（2s / 10s / 終止停止）、`document.title` 進度／完成／失敗切換與卸載還原、狀態轉為完成或失敗時發送單次系統通知、`rerun` 重試導向。
  - `web/src/pages/oneclick/__tests__/OneClick.test.tsx`：7 項 Vitest 整合測試（MSW + `Schemas` 型別 + `vi.useFakeTimers()` + `Notification` mock）。
- **偏離與設計取捨**：
  - 多檔上傳時採依序呼叫 `POST /api/v1/recordings`（單檔直接導向 `/m/:id`；多檔成功後留在一鍵首頁並刷新「最近的會議」列表與提示 toast，避免只跳轉第一筆而忽略其餘檔案狀態；若中間某筆回 400/503/507，保留尚未成功項目於佇列並顯示 `detail`）。
  - 說話者標籤優先自 `GET /api/v1/jobs/{id}/segments` 擷取（可保留原始 `SPEAKER_XX` 與既有 `display_name`，避免改名後逐字稿不再包含 `SPEAKER_XX` 而無法再次改名），若 `segments` 回傳 404 或為空則退回從 `request_params.speakers` 與逐字稿擷取。
  - 在 `react-markdown` v9 僅依賴預設安全渲染（未引入 `remark-gfm` 或 `rehype-raw`），因此若會議總結含 GFM 表格將維持安全純文字或段落呈現，符合不額外改動 `package.json` 的工作邊界。
  - 測試驗證：在 jsdom 25 + Node 環境下，`fetch` 傳入 jsdom `FormData` 時 MSW `request.formData()` 無法直接讀取，因此測試中對 `globalThis.fetch` 進行 spy 以直接驗證 `FormData` 欄位內容並仍轉發至 MSW 回應。
