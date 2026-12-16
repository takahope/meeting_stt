# 設計稿（Stitch 定稿，2026-12-12）

來源：Stitch Canvas 專案 `13622990068588873037`，使用者已確認。內容全部是虛構的範例資料。

- `DESIGN.md`：設計系統說明（變體 B：GitHub 暗色系、主色 `#0969da`、Inter 搭配 Noto Sans TC、JetBrains Mono）
- `design-systems/final/tailwind.config.js`：tokens（`darkMode: 'class'`，暗色為預設）。實作時移植到 `web/tailwind.config.ts`
- 畫面 HTML 是**視覺參考**，不是要直接搬的程式碼：版面、間距、色彩、元件樣式照做，資料一律改從 API 取得

| 畫面 | 檔案 | 路由 | Ticket |
|---|---|---|---|
| 10 一鍵首頁 | `screens/oneclick-home/OneClickHome.html` | `/` | 45 |
| 11 處理中 | `screens/oneclick-processing/OneClickProcessing.html` | `/m/:id`（queued、running） | 45 |
| 12 會議結果 | `screens/oneclick-result/OneClickResult.html` | `/m/:id`（llm_done、human_reviewed） | 45 |
| 01 儀表板 | `screens/dashboard/Dashboard.html` | `/studio` | 33 |
| 02 任務列表 | `screens/tasks/Tasks.html` | `/studio/jobs` | 33 |
| 03 新建任務 | `screens/new-task/NewTask.html` | `/studio/jobs/new` | 33 |
| 04 任務詳情 | `screens/task-detail/TaskDetail.html` | `/studio/jobs/:id` | 33、69（更新為左右雙欄可收合說話者側欄定稿，節點 `node_14287870820385038163`） |
| 05 逐段審閱 | `screens/review/Review.html` | `/studio/jobs/:id/review` | 34 |
| 06 正確稿量測與學習 | `screens/eval-learn/EvalLearn.html` | `/studio/jobs/:id/eval` | 35 |
| 07 詞庫 | `screens/glossary/Glossary.html` | `/studio/glossary` | 36 |
| 08 維護 | `screens/maintenance/Maintenance.html` | `/studio/maintenance` | 36 |
| 09 LLM 設定 | `screens/llm-settings/LlmSettings.html` | `/studio/settings/llm` | 37、46 |
| 13 流程設定 | `screens/pipeline-settings/PipelineSettings.html` | `/studio/settings/pipeline` | 46 |
| 14 系統狀態 | `screens/system-status/SystemStatus.html` | `/studio/system` | 46 |

畫面 HTML 以相對路徑 `../../design-systems/final/tailwind.config.js` 載入 tokens，直接用瀏覽器開啟即可預覽。
