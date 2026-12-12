# 33: 儀表板、任務列表、新建任務、任務詳情

**Labels:** `ready-for-agent`

**Status:** done

**Blocked by:** 32

**Spec:** `docs/specs/2026-12-12-review-frontend-design.md` §B3 #1–4

## 驗收重點

- [x] 儀表板：詞庫統計、近期任務、待審別名數、健康狀態
- [x] 任務列表：分頁、篩選、狀態徽章、可用產物圖示；running 的任務會輪詢更新
- [x] 新建任務：拖放 raw_asr.json 與所有建單選項，LLM 下拉選單列出設定檔；送出後導向任務詳情
- [x] 任務詳情：每 2 秒輪詢直到終止狀態；failed 顯示原因與重跑按鈕；產物預覽與下載

## 給實作者
- 交接文件：`.scratch/multi-asr-glossary/HANDOFF-frontend.md`（共用約定、API 契約、審查重點；**開工前必讀**）
- 設計稿：`web/design/screens/dashboard/`、`tasks/`、`new-task/`、`task-detail/`
- API：`GET /api/v1/glossary/stats`、`GET /api/v1/glossary/terms?pending=true`、`GET /health`、`GET /api/v1/jobs`（`status`、`domain`、`limit`、`offset`）、`POST /api/v1/jobs`（202，回傳 `job_id`）、`GET /api/v1/jobs/{id}`、`GET /api/v1/jobs/{id}/files/{kind}`（`?download=true`）、`POST /api/v1/jobs/{id}/rerun`、`DELETE /api/v1/jobs/{id}/audio`、`GET /api/v1/settings/llm`（LLM 下拉選單）
- 路由：`/studio`、`/studio/jobs`、`/studio/jobs/new`、`/studio/jobs/:id`
- 任務詳情顯示 `stage` 與 `stage_progress`；有錄音時（`has_audio`）提供「清除錄音」（需確認對話框）

## 實作備註

- **圖示與字型**：依 `HANDOFF-frontend.md` 隱私規範，未引入設計稿 HTML 中的 Google Fonts 與 Material Symbols CDN，改用 `lucide-react` 呈現產物圖示、按鈕與狀態圖示。
- **任務列表**：狀態篩選（`queued`、`running`、`llm_done`、`human_reviewed`、`failed`）、領域篩選（動態彙整自 `/api/v1/glossary/stats` 的 `domains` 與已載入任務的 `domain_tag`）與分頁（`limit=20`、`offset`）皆直接送往 `GET /api/v1/jobs`；列表中有 `queued` / `running` / `pending` 任務時以 `useSmartPollInterval` 自動輪詢。
- **新建任務**：為避免額外請求造成未 mock 端點錯誤，頁面預設採 `cohere` / `zh` 並只讀取 `GET /api/v1/settings/llm` 建構 `correction_llm` / `summary_llm` 下拉選單（`profile:<name>`）；當 `local_only` 勾選或服務 `privacy === "local-only"` 時，雲端選項設為 `disabled` 並於切換時自動清除已選的雲端選項。送出使用 `submittingRef` 與 `mutation.isPending` 雙重防護避免連點。
- **產物預覽與下載**：預覽分頁（`srt`、`transcript`、`summary`、`ensemble_report`）僅在 `available_files` 包含該類型時以 `responseType: 'text'` 取得（Markdown 類產物以 `react-markdown` 渲染）；下載按鈕（含 `transcript_docx`、`summary_docx`、`ensemble_report_docx`）透過 `fetch` 夾帶 `buildAuthHeaders()`（Bearer token）與 `?download=true` 觸發 Blob 下載。
- **測試環境備註**：Vitest + jsdom 中 `window.FormData` 與 Node native `undici` `fetch` 的 `FormData` 實例不同，MSW handler 內直接呼叫 `request.formData()` 會因 `Content-Type` 被 undici 設為 `text/plain` 而拋出 `TypeError`；測試改為在呼叫鏈上 spy `globalThis.fetch` 驗證傳入的 `FormData` 欄位內容與檔案名稱，同時仍由 MSW 處理請求回傳 `202`。
