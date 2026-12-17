# 72: 工作台「ASR 引擎設定」管理頁面（Google Gemini Transcribe ＋ OpenAI 相容端點）

**Labels:** `ready-for-agent`

**Status:** todo

**Blocked by:** 71

**Spec:** `docs/specs/2026-12-17-cloud-asr-engines-design.md`

## 驗收重點

- [ ] **新增導覽入口與路由（`web/src/layouts/StudioLayout.tsx`、`web/src/App.tsx`）**：
  - 新增路由 `/studio/settings/asr` 對應 `AsrSettingsPage`，於 `StudioLayout` 導覽清單（緊鄰「流程設定」與「LLM 設定」）新增「ASR 引擎」入口，維持收合／展開樣式與 `DESIGN.md` 一致。
- [ ] **「ASR 引擎設定」管理頁（`web/src/pages/studio/AsrSettingsPage.tsx` 及設定子元件）**：
  - **內建與自訂設定檔清單**：顯示內建 3 個本機引擎（唯讀摘要與支援特性徽章）以及已設定的 `[asr_providers]` 清單（各自標示 `本機`／`雲端` 徽章、`kind` 類型、模型名稱與金鑰設定狀態）。
  - **快速新增範本與編輯表單**：
    - 提供常見範本一鍵套用（Google AI Studio `gemini-transcribe-1`、Vertex AI `gemini-transcribe-1`、OpenAI `whisper-1` / `gpt-4o-transcribe`、Groq Whisper、自建內網 Whisper）。
    - 依 `kind` 動態切換欄位：
      - `gemini-transcribe`：模型名稱、認證模式（AI Studio API Key vs Vertex AI Project + Region 如 `us` / `eu` / `global` + API Key/ADC 選項）、轉錄模式（`verbatim` / `smart`）、詞庫偏置與單字時間戳記設定。
      - `openai-audio-compat`：Base URL、模型名稱、API Key 環境變數或機密寫入、位置覆寫（自動／本機／雲端）、單檔分段上限（MB）、是否支援單字時間戳記與整場轉錄開關。
  - **金鑰安全性**：僅顯示遮罩片段與「已設定／未設定」狀態，支援重新輸入新金鑰或清空，絕不預填明文。
  - **連線測試與儲存／刪除**：提供「測試連線」按鈕呼叫 `POST /api/v1/settings/asr/test` 並即時呈現耗時與成功／錯誤詳情；支援原子儲存與刪除確認保護（遇流程預設仍在引用時清楚提示錯誤）。
- [ ] **前端測試與建置驗證**：
  - 新增或擴充設定測試（`web/src/pages/studio/__tests__/asr-settings.test.tsx` 或納入 `settings-and-system.test.tsx`），驗證新增 Gemini（AI Studio / Vertex AI）與 OpenAI 相容設定檔、連線測試、金鑰遮罩、刪除保護與 `local-only` 提示。
  - `npm --prefix web test` 與 `npm --prefix web run build`（`tsc --noEmit && vite build`）通過。
