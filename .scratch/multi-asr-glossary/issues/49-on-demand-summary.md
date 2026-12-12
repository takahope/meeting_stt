# 49: 已完成任務單獨補產會議總結（後端 API＋一鍵／工作台前端）

**Labels:** `ready-for-agent`

**Status:** done

**Blocked by:** —（既有 39–48 均已完成）

**Spec:** `docs/specs/2026-12-13-on-demand-summary-design.md`

## 驗收重點

- [x] 新增 `POST /api/v1/jobs/{job_id}/summarize`（`202 Accepted`），接受選填 `{ summary_llm, docx }`，排入現有單一 FIFO 背景佇列並共用常駐 `llama-server`。
- [x] `JobOut` 新增執行期欄位：`summary_status`（`queued` | `running` | `failed` | `null`）、`summary_error`、`summary_queue_position`、`can_summarize`、`summarize_disabled_reason`；補產期間原 `job_status`（`llm_done` / `human_reviewed`）維持不變，且 `llm_loading` 正確反映常駐模型載入狀態。
- [x] 安全與隱私防護：外部 CLI 任務（位於 `jobs_base_dir` 外）、已有總結、非完成狀態、或補產進行中皆回 `409`；有效 `local-only`（系統設定或原任務 `local_only`）選雲端或無本機模型回 `400`；`allow-cloud` 未指定時沿用 `agy`。
- [x] 一鍵結果頁（`/m/:id`）：僅在尚無總結時於「會議總結」卡片顯示「產生會議總結」按鈕（**不顯示模型名稱**）；點擊直接套用目前系統設定與 `docx` 開關；停用狀態與提示正確；輪詢顯示排隊／載入模型／產生中，完成後自動渲染總結，失敗時僅於卡片內顯示錯誤與重試。
- [x] 工作台任務詳情頁（`/studio/jobs/:id`）：僅在「會議總結」分頁尚無總結時顯示「產生會議總結」按鈕，點擊開啟對話框讓使用者選擇 `summary_llm`（沿用既有 `LlmSpecSelect`，預設帶入系統設定，`local-only` 停用雲端）與「同時輸出 Word (.docx)」勾選框（預設帶入流程設定）；輪詢完成後自動顯示預覽與下載按鈕。
- [x] 同步更新 `docs/api/openapi.json` 與 `web/src/api/schema.d.ts`。
- [x] 補齊後端 `TestClient` 整合測試、契約測試與前端 Vitest + MSW 整合測試，全部通過。

## 實作備註

- **後端**：`pipeline/review_api.py` 新增 `POST /api/v1/jobs/{job_id}/summarize`、`SummarizeJobRequest`、`SummarizeJobAcceptedResponse` 與 `JobOut` 執行期補產欄位；以 `_SummaryTaskState` + `_summarize_queue_id` 排入共用單一 FIFO 背景佇列，經共用 `_check_summarize_prereqs` 與 `_resolve_summary_llm_spec` 檢查資格、隱私（含原任務 `local_only`）與 `jobs_base_dir` 邊界；`.docx` 轉換失敗時透過 `JobRepo.append_job_warnings` 寫入警告且保留已產出 Markdown 與原 `job_status`。
- **契約與前端**：同步更新 `docs/api/openapi.json` 與 `web/src/api/schema.d.ts`；新增共用元件 `web/src/components/jobs/SummaryProgressNotice.tsx` 並更新 `ResultView.tsx`、`OneClickMeetingPage.tsx`、`JobDetailPage.tsx`（含對話框預設同步與快速完成監聽）。
- **測試與審查**：新增 `tests/test_review_api_v2_summarize.py`（含對假 OpenAI 相容端點執行真實 `generate_meeting_summary` 的整合測試）、更新 `tests/test_review_api_v2_contract.py`、`OneClick.test.tsx` 與 `jobs-and-dashboard.test.tsx`，並依雙軸 Code Review（Standards／Spec）意見完成修正。
