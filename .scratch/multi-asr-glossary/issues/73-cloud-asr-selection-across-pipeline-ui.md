# 73: 流程設定、建單、重跑與一鍵首頁之雲端／本機 ASR 引擎自由混搭與隱私防護前端

**Labels:** `ready-for-agent`

**Status:** todo

**Blocked by:** 71

**Spec:** `docs/specs/2026-12-17-cloud-asr-engines-design.md`

## 驗收重點

- [ ] **動態 ASR 引擎能力與共用挑選元件（`web/src/lib/pipelineOptions.ts`、`web/src/components/settings/`）**：
  - 移除對 `KNOWN_ENGINES`（寫死 `cohere / breeze / qwen3`）之靜態依賴；建立共用 hook / helper 從 `/api/v1/settings/asr` 取得全部可用 ASR 引擎（內建本機 3 引擎 ＋ 已設定的 `asr:<name>`），附 `locality`（`本機`／`雲端`）、`supports_word_timestamps` 與語言支援資訊，並提供引導連結至 `/studio/settings/asr` 新增雲端引擎。
  - 建立共用多引擎選取元件與個別語言覆寫列表，支援將 1～N 個（含預設 3 個槽位）自由勾選、對調或全部替換為雲端 ASR 模型。
- [ ] **全流程頁面整合**：
  - **流程設定頁（`web/src/pages/studio/PipelineSettingsPage.tsx`）**：開放混搭選用 `asr:<name>`、動態生成所選引擎之個別語言覆寫（雲端與 `breeze`/`qwen3` 皆可選 `auto`）、動態連動 `Timing Engine` 下拉，並於選用不支援單字時間戳之雲端引擎時呈現比例時間分配提示；`local-only` 下禁止儲存含雲端 ASR 之預設。
  - **新建任務頁（`web/src/pages/studio/NewJobPage.tsx`）**：上傳錄音建單時開放混搭／替換雲端 ASR 引擎與個別語言覆寫，並於單次勾選「僅限本機（local-only）」或全域 `local-only` 時即時阻擋選用雲端 ASR 與提示切換說明。
  - **重跑對話框（`web/src/components/jobs/RerunJobModal.tsx`）**：`from_audio`（從錄音完整重跑）模式同步開放替換雲端 ASR 引擎、個別語言覆寫與 `local-only` 檢查。
  - **一鍵首頁（`web/src/pages/oneclick/OneClickHomePage.tsx`）**：依預設或快速選擇支援雲端 ASR 引擎（例如系統預設為雲端 ASR 時於「僅限本機」模式下阻擋或提示切換，並安全顯示引擎標籤）。
- [ ] **前端整合測試與建置驗證**：
  - 擴充 `settings-and-system.test.tsx`、`jobs-and-dashboard.test.tsx`、`OneClick.test.tsx` 覆蓋：把預設 3 引擎部分或全部替換為 `asr:gemini-t1` 與 `asr:openai-w1`、為雲端引擎指定語言／`auto`、選用無單字時間之 Timing Engine 顯示比例分配提示、以及 `local-only` 下阻擋雲端 ASR 與錯誤提示。
  - `npm --prefix web test` 與 `npm --prefix web run build`（`tsc --noEmit && vite build`）全數通過。
