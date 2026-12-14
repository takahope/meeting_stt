# 60: 任務詳情頁「重新執行…」三階段對話框與來源追溯前端

**Labels:** `ready-for-agent`

**Status:** done

**Blocked by:** 59

**Spec:** `docs/specs/2026-12-14-staged-job-rerun-design.md`

## 驗收重點

- [x] **統一共用對話框元件（`web/src/components/jobs/RerunJobModal.tsx`）**：
  - 建立支援三階段單選的 `RerunJobModal`：
    1. `from_audio`（從錄音完整重跑）：檢查 `kind === 'recording'`、`has_audio` 與系統轉錄環境（不可用時停用並顯示原因）。
    2. `from_fusion`（沿用轉錄結果重跑 LLM 融合校正）：檢查 `available_files` 含 `'raw_asr'`（不可用時停用並顯示原因；已清除錄音但有 `raw_asr` 時仍可用）。
    3. `summary_only`（僅（重新）生成會議總結）：依 `job.can_summarize` / `job.can_resummarize` 與原因判定可用性（不可用時停用並顯示原因）。
  - 支援呼叫端指定 `initialStage`（頁首／失敗重跑預設第一個可用起點；從總結分頁開啟預設 `summary_only`）。
  - **參數透明預覽與一鍵切換**：開啟時預設載入原任務 `request_params`（缺少 `request_params` 之舊任務自動載入目前全域設定並顯示說明提示），提供「套用目前全域設定」與「還原原任務參數」一鍵切換。
  - 依所選起點動態顯示對應欄位：`from_fusion` 頂部顯示唯讀原轉錄引擎／說話者摘要與不複製音訊／不重跑語音辨識提示；`summary_only` 於 `human_reviewed` 或已有總結時顯示定稿／遞增版本提示；執行前端驗證（未選引擎、Cohere 不可設 `auto`、`local-only` 禁選雲端 LLM、`noValidate` + 繁中訊息）。
  - 送出 `from_audio` / `from_fusion` 呼叫 `POST /api/v1/jobs/{id}/rerun`（含 `stage` 與參數覆寫）並導向新任務詳情頁；送出 `summary_only` 呼叫 `POST /api/v1/jobs/{id}/summarize`（已有總結時自動帶 `force: true`）並留在原頁刷新進度。
- [x] **工作台任務詳情頁整合（`web/src/pages/studio/JobDetailPage.tsx`）**：
  - 頁首將「以相同參數重跑」改為「**重新執行…**」按鈕（非進行中任務即顯示，含失敗任務）；點擊開啟 `RerunJobModal`。
  - 失敗警示區「重跑任務」改為開啟同一 `RerunJobModal`。
  - 會議總結分頁：尚無總結時的「產生會議總結／重新設定並重試」按鈕改為開啟 `RerunJobModal` 並預選 `summary_only`；**已有總結時於預覽工具列新增「重新生成總結」按鈕**，點擊開啟 `RerunJobModal` 並預選 `summary_only`（任務執行中或總結生成中時停用）。移除原有重複的獨立補產總結彈窗狀態與 JSX。
  - 「任務資訊」卡片區：若 `request_params.parent_job_id` 存在，顯示可點擊的「來源任務」連結（`/studio/jobs/{parent_job_id}`）與重跑起點標籤（例如「從錄音重跑」或「沿用轉錄重跑融合」）。
- [x] **一鍵會議頁與測試工廠相容（`web/src/test/factories.ts`、`OneClickMeetingPage.tsx`）**：
  - `makeJob` 補齊 `can_resummarize` 與 `resummarize_disabled_reason` 預設值，確保既有前端測試與 TypeScript 型別檢查全過。
  - 確認 `OneClickMeetingPage.tsx` 維持極簡失敗一鍵原參數重跑不更動。
- [x] **前端測試與建置驗證**：
  - 補齊 `web/src/pages/studio/__tests__/jobs-and-dashboard.test.tsx`（頁首「重新執行…」開啟與原參數預覽、失敗重跑開同一彈窗、已刪錄音時 `from_audio` 停用而 `from_fusion`/`summary_only` 可用、套用目前全域設定與還原原任務參數切換、缺歷史參數舊任務載入全域設定提示、`from_fusion` 送出覆寫參數並導向新任務、已有總結點「重新生成總結」帶 `force: true` 送 `/summarize` 並留原頁、來源任務連結與階段標示顯示）與確認 `OneClick.test.tsx` 原行為不變。
  - `npm --prefix web test`（含 `schema-sync.test.ts`）與 `npm --prefix web run build` 全數通過。

## 實作備註

- 新增 `web/src/components/jobs/RerunJobModal.tsx`：
  - 統一三階段單選（`from_audio`、`from_fusion`、`summary_only`）與階段資格判定；依起點動態呈現對應參數與「原轉錄唯讀摘要」、`human_reviewed`／已有總結版本遞增提示。
  - 支援原任務參數預覽、缺 `request_params` 舊任務自動降級載入全域設定、一鍵「套用目前全域設定」與「還原原任務參數」切換，並以 `useGlossaryDomainsQuery` 聯集 `useGlossaryStatsQuery` 提供完整領域選單。
  - 送出 `POST /api/v1/jobs/{id}/rerun` 時明確傳送 `correction_llm` / `summary_llm`（空字串 `""` 清除原任務覆寫）、`domain`、`speakers`、`engine_languages` 等欄位；送出前執行 `noValidate` 即時繁中驗證（未選引擎、計時引擎不在已選引擎內、Cohere 不可設 `auto`、`local-only` 禁選雲端 LLM）。
- 更新 `web/src/pages/studio/JobDetailPage.tsx`：
  - 頁首改為「重新執行…」（非進行中任務均顯示）、失敗警示區「重跑任務」及總結分頁「產生會議總結／重新設定並重試／重新生成總結」統一開啟 `RerunJobModal`，並移除舊有獨立補產總結彈窗。
  - 支援已有總結重新生成時在既有總結預覽上方顯示 `SummaryProgressNotice` 或失敗重試橫幅，並在 `summary_status` 由 `queued`/`running` 轉回完成（`null`）時主動刷新 `['job-file', id]` 與 `['job', id]` 快取，立即呈現最新總結版本。
  - 「任務資訊」卡片區加入 `parent_job_id` 可點擊連結與 `rerun_stage` 起點標籤（從錄音重跑／沿用轉錄重跑融合）。
- 更新 `web/src/test/factories.ts`（`makeJob` 補齊 `can_resummarize` 與 `resummarize_disabled_reason`）與 `web/src/pages/studio/__tests__/jobs-and-dashboard.test.tsx`（9 個測試檔 114 項測試與 `tsc --noEmit && vite build` 全數通過）。
- 雙軸 Code Review 後補齊 `raw_asr` 唯讀摘要退回 `result_summary.engines`、`statusQuery` 延遲載入後自動改選可用階段、`summary_only` 送出即時提示與快速完成刷新總結預覽，並抽出共用 `web/src/lib/pipelineOptions.ts`；整合後 `npm --prefix web test` → **9 files / 118 tests passed**、`npm --prefix web run build` 通過。
