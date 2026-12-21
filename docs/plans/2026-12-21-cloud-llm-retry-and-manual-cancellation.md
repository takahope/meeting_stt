# 雲端 LLM 逾時重試與手動停止 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 讓 OpenAI-compatible 雲端 LLM 的會議總結與融合校正具備逾時與自動重試，並讓建單、重跑、補產總結在排隊與執行的任何階段都能被使用者真正停止（Web 與 CLI），停止後 2 秒內放行共用佇列。

**Spec:** `docs/specs/2026-12-21-cloud-llm-retry-and-manual-cancellation-design.md`（Q1–Q24；所有秒數、次數、狀態與 UI 行為以 spec 為準；若需變更使用者可感知行為，先取得使用者同意；若偏離本計畫，先改測試）

**Architecture:** 新增與框架無關的取消原語 `CancelToken`，由 `review_api` 的任務 handle 持有並一路傳入 `import_service → fusion／summarizer → Provider／ASR／Diarization／FFmpeg`。各處在「可阻塞點」註冊取消 hook（關閉 socket、終止子程序）並在「階段間」檢查 `raise_if_cancelled()`。雲端 OpenAI-compatible 的逾時與重試集中在 `pipeline/llm/retry.py` 與 Provider 邊界，不改 FIFO 單一 worker。總結狀態新增持久化欄位，重啟時統一收束。不強殺 Python thread，不關閉共用 `llama-server`。

**Tech Stack:** Python 3.11+、stdlib（`http.client`、`subprocess`、`threading`、`email.utils`）、FastAPI、SQLite migration、React 19 + TanStack Query + Vitest + MSW、openapi-typescript、pytest。

## 模組地圖

| 檔案 | 責任 |
|---|---|
| `pipeline/cancellation.py`（新） | `CancelledError`、`CancelToken`、`terminate_process` |
| `pipeline/llm/retry.py`（新） | `RetryPolicy`、預設策略、`parse_retry_after`、`call_with_retry` |
| `pipeline/llm/base.py` | `ProviderError` 擴充欄位；`Provider.complete` 增加選填 `cancel_token` |
| `pipeline/llm/providers/openai_compat.py` | 可中止 HTTP、雲端逾時與重試、錯誤分類 |
| `pipeline/llm/providers/agy.py`／`claude.py`／`codex.py` | `Popen` + 取消終止子程序 |
| `pipeline/llm/providers/local.py`、`pipeline/llm/llama_server_manager.py` | 冷啟動等待與單次請求可取消，不關共用程序 |
| `pipeline/summarizer.py` | `run_meeting_summary`、`before_commit`、取消與 `.tmp` 清理 |
| `pipeline/fusion.py` | 取消、熔斷、避免雙層重試疊加 |
| `pipeline/audio.py` | FFmpeg 可中止 |
| `pipeline/_diarization_worker.py`（新）、`pipeline/diarization_backends.py` | 本機說話者辨識子程序化 |
| `pipeline/ensemble.py`、`pipeline/_ensemble_worker.py`、`pipeline/engines/cloud.py`、`pipeline/transcription.py` | ASR 全階段取消 |
| `pipeline/import_service.py` | 階段檢查點、Q17／Q19 收束 |
| `pipeline/glossary/migrations/local/006_summary_status_and_cancellation.sql`（新）、`pipeline/glossary/repo.py` | 總結狀態持久化、重啟收束 |
| `pipeline/review_api.py` | 任務 handle、取消端點、競態、`JobOut` 擴充 |
| `docs/api/openapi.json`、`web/src/api/schema.d.ts` | 契約同步 |
| `pipeline/cli/__init__.py`、`meeting_pipeline.py` | `Ctrl+C` → 130、重試訊息 |
| `web/src/...` | 狀態、倒數、停止按鈕、確認、列表列 |
| `tests/test_llm_retry_and_cancel.py`、`tests/test_fusion_retry_and_cancel.py`、`tests/test_pipeline_cancellation.py`、`tests/test_review_api_v2_cancel_and_retry.py`（皆新） | 後端驗收 |

## 依賴關係

- Task 1 先行；Task 2、3、5、6 依賴 Task 1，彼此大致獨立（Task 2 與 3 共用 `ProviderError` 變更，先做 Task 2 的 `base.py`）。
- Task 4 依賴 Task 2、3。Task 5 的 `import_service` 部分依賴 Task 4。
- Task 7 依賴 Task 4、5、6。Task 8 依賴 Task 4、5。
- Task 9 依賴 Task 7（OpenAPI／`schema.d.ts`）。Task 10 依賴全部。

---

### Task 1: 共用取消原語

**Files:** 新增 `pipeline/cancellation.py`；測試 `tests/test_pipeline_cancellation.py`

- [ ] **Step 1: 先寫測試** — `CancelToken.cancel()` 冪等；`raise_if_cancelled()` 於取消後拋 `CancelledError`；`register_hook` 於已取消時立即呼叫；`sleep(n)` 於取消時立即返回並拋出；hook 例外不影響其他 hook。
- [ ] **Step 2: 實作** — `CancelledError(Exception)`、`CancelToken`（`is_cancelled`、`cancel`、`raise_if_cancelled`、`register_hook(fn) -> unregister`、`sleep(sec)` 基於 `threading.Event.wait`）、`terminate_process(proc, grace_sec=1.5)`（`terminate` → 等 grace → `kill`）。
- [ ] **坑點** — `cancel()` 先在鎖內設旗標與複製 hook 清單，**鎖外**執行 hook，避免死鎖；hook 需可重入且冪等。
- [ ] **Step 3: 驗證** — `pytest tests/test_pipeline_cancellation.py -v`

### Task 2: 雲端 LLM 重試與可中止 HTTP

**Files:** 新增 `pipeline/llm/retry.py`；修改 `pipeline/llm/base.py`、`pipeline/llm/providers/openai_compat.py`；測試 `tests/test_llm_retry_and_cancel.py`

- [ ] **Step 1: `ProviderError` 擴充** — 選填屬性 `http_status`、`retryable`、`circuit_break`（401／403／404）、`retry_after_sec`、`attempts`；既有 `ProviderError("...")` 呼叫不變。`Provider.complete` 增加選填 `cancel_token=None`、`on_attempt=None`，舊 Provider 簽名保持相容（呼叫端以 `inspect` 或統一加參數）。
- [ ] **Step 2: `retry.py`** — `RetryPolicy(timeout_sec, max_attempts, backoff_sec, retry_after_cap_sec=60)`；`SUMMARY_RETRY_POLICY = (180, 3, (5, 15))`、`CORRECTION_RETRY_POLICY = (60, 2, (5,))`；`parse_retry_after`（秒數與 HTTP-date，> 60 秒回報「提前失敗」）；`call_with_retry` 只重試：socket 逾時、連線中斷、HTTP 408／429／500／502／503／504；400／401／403／404、金鑰／模型／格式錯誤不重試；backoff 用 `cancel_token.sleep()`；每次嘗試前後呼叫 `on_attempt(AttemptProgress)`（含第幾次、倒數秒）。
- [ ] **Step 3: `OpenAICompatProvider`** — 改用 `http.client`（`HTTPSConnection`／`HTTPConnection`，timeout 即 socket timeout），可注入 transport 供測試；註冊取消 hook：`sock.shutdown(SHUT_RDWR)` + `conn.close()`，涵蓋「尚未取得 headers」與「卡在 `resp.read()`」。`locality == "cloud"` 才套用逾時與重試（呼叫端傳入策略）；`local` 不逾時、不重試，但仍可被取消。錯誤訊息與日誌不得含 API key。`POST /api/v1/settings/llm/test` 維持其 15 秒單次探測。
- [ ] **Step 4: 測試** — 第 2 次成功；3 次全失敗訊息含次數與最後錯誤；400／401 不重試；`Retry-After: 10` 照值、`3600` 提前失敗；backoff 期間取消不再發下一次；連線／讀取期間取消在 2 秒內返回；本機 URL 不套用逾時。
- [ ] **Step 5: 驗證** — `pytest tests/test_llm_retry_and_cancel.py tests/test_llm_providers.py tests/test_llm_registry.py -v`

### Task 3: 其餘 Provider 的可中止支援

**Files:** `pipeline/llm/providers/agy.py`、`claude.py`、`codex.py`、`local.py`、`pipeline/llm/llama_server_manager.py`；測試併入 `tests/test_llm_retry_and_cancel.py`

- [ ] **Step 1:** `agy`／`claude`／`codex` 改 `subprocess.Popen` + `communicate(timeout)`，註冊取消 hook 呼叫 `terminate_process`；維持 agy 既有怪癖（stdin DEVNULL、`--print-timeout 5m`、空輸出視為失敗）；無自動重試。
- [ ] **Step 2:** `_ServerInstance.ensure_ready(cancel_token=None)`：等待 `_ready_event` 改輪詢並檢查取消；取消只結束等待，**不 stop 共用 llama-server**。`ResidentLlamaProvider.complete` 透傳 `cancel_token` 給底層 `OpenAICompatProvider`（local）。
- [ ] **Step 3: 驗證** — `pytest tests/test_llm_providers.py tests/test_llm_local_provider.py tests/test_llama_server_manager.py tests/test_llm_retry_and_cancel.py -v`

### Task 4: 總結與融合校正整合

**Files:** `pipeline/summarizer.py`、`pipeline/fusion.py`；測試 `tests/test_summarizer*.py`、`tests/test_fusion_retry_and_cancel.py`、既有 `tests/test_fusion.py`

- [ ] **Step 1: 總結** — 新增 `SummaryResult(ok, cancelled, error, attempts)` 與 `run_meeting_summary(..., cancel_token, on_attempt, before_commit)`；`generate_meeting_summary` 保持回傳 `bool`（CLI／既有測試相容）。寫檔流程：取得文字 → `before_commit()`（Q18 確認點；已進入 `cancelling` 則不寫檔）→ 寫 `.tmp` → `os.replace`；任何取消／失敗路徑清除 `.tmp`，不得覆寫舊版摘要。
- [ ] **Step 2: 融合** — `fuse_raw_asr` 增 `cancel_token`、`on_attempt`；單批：暫時性網路錯誤由 Provider 層重試（上限 2 次），JSON 格式無效再重試 1 次，**總嘗試不疊加成 4 次**；`circuit_break`（401／403／404）後剩餘批次直接 fallback 並記一則警告；400 僅降級該批；`CancelledError` 穿透，不寫 `job_repo`。
- [ ] **Step 3: 驗證** — `pytest tests/test_summarizer.py tests/test_summarizer_provider.py tests/test_fusion.py tests/test_fusion_retry_and_cancel.py -v`

### Task 5: 主管線各階段真停止

**Files:** `pipeline/audio.py`、`pipeline/_diarization_worker.py`（新）、`pipeline/diarization_backends.py`、`pipeline/ensemble.py`、`pipeline/_ensemble_worker.py`、`pipeline/engines/cloud.py`、`pipeline/transcription.py`、`pipeline/import_service.py`

- [ ] **Step 1:** `normalized_audio_wav(input, cancel_token=None)`：FFmpeg 改 `Popen`，取消時終止，暫存 WAV 在所有路徑刪除。
- [ ] **Step 2:** Mac 本機 `nemotron3`／`pyannote-community-1` 改以 `_diarization_worker.py` 子程序執行（結果以 JSON 暫存檔回傳，不寫任何金鑰；`HF_TOKEN` 經環境變數傳遞），取消時 `terminate_process`；測試用假後端保留 in-process 路徑。
- [ ] **Step 3:** `run_ensemble(..., cancel_token)`：有 token 時，內建本機 MLX 引擎即使單引擎或 `engine_concurrency=1` 也走子程序；等待迴圈輪詢取消並終止所有活躍子程序；雲端引擎在逐段與 Gemini 輪詢使用 `cancel_token.sleep()`／可中止 HTTP。`run_transcription` 於各階段間 `raise_if_cancelled()`。
- [ ] **Step 4: `import_service.run_import_raw`** — 增 `cancel_token`、`on_summary_attempt`；在進入總結前先 `update_transcript_path` 與 `update_llm_corrected_text` 完成（Q19 前提）。總結階段：取消 → `summary="cancelled"`，父任務 `llm_done`；三次全失敗 → `summary="failed"`，父任務 `llm_done`（Q17），並帶原因與嘗試次數；`summarizing` 之前取消 → 拋 `CancelledError`，由 API 層收束為 `cancelled`。不得因取消而 `mark_job_failed_quietly`。
- [ ] **Step 5: 驗證** — `pytest tests/test_audio.py tests/test_engines.py tests/test_mac_engines.py tests/test_ticket13.py tests/test_pipeline_cancellation.py -v`

### Task 6: DB Migration 與重啟收束

**Files:** 新增 `pipeline/glossary/migrations/local/006_summary_status_and_cancellation.sql`；修改 `pipeline/glossary/repo.py`

- [ ] **Step 1: Migration** — `ALTER TABLE transcription_jobs ADD COLUMN summary_status TEXT; ... summary_error TEXT; ... summary_updated_at TIMESTAMP;`（既有列為 NULL，不破壞歷史資料）。
- [ ] **Step 2: Repo**（ABC 與 SQLite 實作同步、若有 Postgres 實作一併處理）— `update_summary_status(job_id, status, error=None)`、`update_job_cancelling(job_id)`；`mark_stale_jobs_failed` 同時處理 `job_status IN ('queued','running','cancelling')` 與 `summary_status IN ('queued','running','cancelling')` → `failed`（「服務重啟中斷」），保留 `cancelled` 與所有檔案；`count_active_jobs_for_domain` 納入 `cancelling`。
- [ ] **Step 3: 驗證** — `pytest tests/test_glossary.py tests/test_53_job_delete.py tests/test_review_api_v2_jobs.py -v`

### Task 7: 佇列取消、競態保護與 API 契約

**Files:** `pipeline/review_api.py`、`docs/api/openapi.json`、`web/src/api/schema.d.ts`；測試 `tests/test_review_api_v2_cancel_and_retry.py`、`tests/test_review_api_v2_contract.py`

- [ ] **Step 1: 任務 handle** — `_ActiveTaskHandle(job_id, token, state)`；狀態 `queued → running → cancelling → finished`、`queued → cancelled`、`running → committed → finished`；`_queue_lock` 只保護 handle 表與 `_queued_job_ids`，不包耗時 I/O。worker 取出 task 後先檢查 handle 是否已 `cancelled`，是則直接略過；任務進入 `running` 時才建立 token。取消 queued 項目：從 `_queued_job_ids` 移除、DB 標 `cancelled`（主管線）或 `summary_status=cancelled`（補產總結），callback 不得再被 worker 執行。
- [ ] **Step 2: 端點** — `POST /api/v1/jobs/{job_id}/cancel`、`POST /api/v1/jobs/{job_id}/summarize/cancel`：202（已進入 `cancelling`，冪等）、409（已 `committed`：「任務已完成」／「會議總結已完成」，前端據此重新載入）、404。`cancelling` 期間 `delete`／`batch-delete`／`rerun`／`summarize` 回 409。
- [ ] **Step 3: 狀態持久化與回報** — `summarize_job` 的 `_run_summarize` 改寫 DB 的 `summary_status`；`JobOut.summary_status` 增 `cancelling`／`cancelled`；新增 `retry_info`／`summary_retry_info`（`attempt`、`max_attempts`、`retry_in_sec`、`last_error`，不含金鑰）；`_with_live_job_fields` 合併 DB 與記憶體狀態；`_run_job_task` 捕獲 `CancelledError` → 父任務 `cancelled`；總結階段結果依 Task 5 收束；`startup` 清理改呼叫更新後的 `mark_stale_jobs_failed`。舊式記憶體 `summarize:*` 狀態重啟後自然消失（不自動重送）。
- [ ] **Step 4: 契約同步** — `python -c` 以 `create_app().openapi()` 依 `tests/test_review_api_v2_contract.py` 的排序格式重新寫出 `docs/api/openapi.json`；`cd web && npm run gen:api`。
- [ ] **Step 5: 驗證** — `pytest tests/test_review_api_v2_cancel_and_retry.py tests/test_review_api_v2_contract.py tests/test_review_api_v2_summarize.py tests/test_review_api_v2_jobs.py tests/test_44_system_status.py -v`

### Task 8: CLI 取消與訊息

**Files:** `pipeline/cli/__init__.py`、`meeting_pipeline.py`；測試 `tests/test_cli.py`、`tests/test_meeting_cli.py`

- [ ] **Step 1:** 於 `import-raw`、`summarize`、`transcribe`、`meeting_pipeline.py` 建立 `CancelToken`，`SIGINT` handler／`KeyboardInterrupt` 觸發 `cancel()`；清理 `.tmp`、保留既有輸出、若有建單則標 `cancelled`；以結束碼 **130** 離開，且不再重送。
- [ ] **Step 2:** 重試進度以 stderr 輸出（例：`[summary] 第 2/3 次嘗試，5 秒後重試`），`--json` 模式不污染 stdout。
- [ ] **Step 3: 驗證** — `pytest tests/test_cli.py tests/test_meeting_cli.py tests/test_cli_transcribe.py tests/test_privacy_cli.py -v`

### Task 9: 前端

**Files:** `web/src/lib/jobUtils.ts`、`components/ui/StatusBadge.tsx`、`components/oneclick/formatters.ts`、`components/jobs/jobFormatters.ts`、新增 `components/jobs/RetryStatusInline.tsx`、`hooks/useCancelJob.ts`，修改 `SummaryProgressNotice.tsx`、`JobDetailPage.tsx`、`JobsPage.tsx`、`OneClickMeetingPage.tsx`、`ProcessingView.tsx`、`ResultView.tsx`、`OneClickHomePage.tsx`、`DashboardPage.tsx`、`test/factories.ts`、`test/msw.ts`

- [ ] **Step 1:** 狀態與工具：`cancelling`／`cancelled` 納入 `StatusBadge`、`isJobActive`、狀態篩選、`isSummaryActive`、列表狀態文字。
- [ ] **Step 2:** `useCancelJob`：確認視窗後呼叫取消端點；`cancelling` 期間按鈕 disabled、禁止重複提交；收到 409「已完成」時 invalidate 並 toast。`RetryStatusInline`：顯示「第 N/M 次嘗試」「X 秒後重試」（本地 1 秒倒數）「正在停止…」與最後失敗原因。
- [ ] **Step 3:** 詳情／處理頁、總結區、`JobsPage` 與 `OneClickHomePage` 的進行中／排隊列皆加停止按鈕（Q20）；有舊版總結時，上方橫幅顯示進度／停止／失敗，舊版總結保留於下方；`cancelled` 專屬狀態卡並提供「重新執行」。
- [ ] **注意** — 工作區已有 `OneClickHomePage.tsx` 與 `OneClick.test.tsx` 的未提交修改，編輯前先 `git diff` 確認並在其上延續，不得覆蓋。
- [ ] **Step 4: 驗證** — `cd web && npm test && npm run build`（含 `schema-sync.test.ts` 與 `tsc --noEmit`）

### Task 10: 驗收

- [ ] **Step 1:** 逐項對照 spec §9.6：第 2 次成功、全部重試失敗、非暫時性錯誤不重試、`Retry-After`、queued 取消、連線建立與讀取期間取消、backoff 期間取消、主管線各階段取消、CLI 130、重啟收束、late response 不寫檔、前端嘗試次數／倒數／確認／`cancelling`／`cancelled`／防重複提交，皆有自動化測試（fake transport／socket／subprocess，不做真實長時間等待）。
- [ ] **Step 2:** `pytest`（全套，mac smoke 自動略過）與 `cd web && npm test && npm run build` 全綠。
- [ ] **Step 3:** 手動驗收（需使用者同意後在 Mac 上進行）：以 `profile:nchc` 觸發總結，確認重試倒數可見、停止後 2 秒內佇列推進、重啟後舊卡住總結回復為可重試狀態且不自動重送。
