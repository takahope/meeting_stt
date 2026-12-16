# 69: 任務詳情頁左右雙欄工作區與可收合說話者聲紋確認側欄重設計

**Labels:** `ready-for-agent`

**Status:** done

**Blocked by:** —

**Spec:** `docs/specs/2026-12-16-job-detail-split-layout-redesign.md`

**Design:** `web/design/screens/task-detail/TaskDetail.html`（Stitch 專案 `13622990068588873037` 節點 `node_14287870820385038163`）

## 驗收重點

- [x] **任務詳情頁滿版左右雙欄與 Header 開關（`web/src/pages/studio/JobDetailPage.tsx`）**：
  - 上方維持原有 3 欄任務 Metadata 卡片與處理警告區（直接全展開）。
  - 下方於桌面版（`xl` 以上）占滿剩餘視窗高度改採左右雙欄獨立捲動：左主區（彈性寬度，右側欄收合時自動延展至 100%）固定承載「產物預覽與下載」，右側欄（固定寬度 `420px`）承載「說話者與聲紋確認」；窄螢幕下自動回退上下直排不擠壓。
  - Header 操作列（於任務非進行中、未停用說話者辨識且至少存在 1 位說話者時）顯示「說話者與聲紋 X/N」收合切換鈕；進行中或停用說話者辨識時不渲染右側欄與切換鈕。
  - 收合右側欄時透過受控狀態／callback 立即暫停任何進行中的說話者試聽音訊，避免背景殘留聲音。
- [x] **右側說話者聲紋確認側欄緊湊摺疊清單與工作流（`web/src/components/jobs/JobSpeakersVoiceprintPanel.tsx`、`web/src/components/voiceprints/SpeakerPreviewPlayer.tsx`）**：
  - **Sticky Header**：顯示標題、「已確認 X/N」進度徽章、右側欄收合鈕，以及「全部 (N)／待確認 (M)」篩選分段切換與一鍵「全部展開／全部收合」按鈕。
  - **預設展開與獨立捲動**：初次載入預設僅展開第一位待確認說話者（若皆已確認則展開第一位）；切換任務 ID 時重設展開與篩選狀態；切換篩選或收合個別列完整保留未送出草稿。
  - **收合列（約 48–52px）與內嵌迷你播停鈕**：單行呈現展開箭頭（`aria-expanded`）、等寬說話者標籤、目前顯示名稱或精簡狀態徽章；右側附迷你播放／暫停鈕（`e.stopPropagation()` 阻擋冒泡不觸發展開），與整個側欄單一 `<audio>` 控制器維持代表段落與乾淨片段之間的雙向互斥播放。
  - **單欄 420px 展開面板**：調整為適合側欄寬度的緊湊單欄排列（代表段落試聽列、候選帶入標籤、身分指派／人物綁定與條件輸入、單行入庫勾選與語音語言選單）。
  - **Sticky Footer**：固定於側欄最底端，即時顯示變更統計（如 `已修改 X 位 · 將入庫 Y 位`）與主按鈕「套用顯示名稱並更新」，並清楚呈現表單錯誤、成功結果與後端 `warnings`。
- [x] **設計稿同步歸檔（`web/design/screens/task-detail/`、`web/design/README.md`）**：
  - 將定稿版雙欄設計稿同步更新至 `web/design/screens/task-detail/TaskDetail.html`（或依既有索引對齊），並更新 `web/design/README.md` 紀錄定稿來源與 Ticket 69。
- [x] **前端整合測試與建置驗證（`web/src/pages/studio/__tests__/jobs-and-dashboard.test.tsx`）**：
  - 更新與擴充第 4 / 第 7 區塊整合測試，覆蓋雙欄同時呈現、Header／側欄收合切換與收合自動暫停音訊、進行中與停用說話者辨識隱藏側欄與開關、預設僅展開首位待確認、`全部／待確認` 篩選與 `全部展開／全部收合`（含跨篩選保留草稿）、收合列迷你播放鈕阻擋冒泡與全欄互斥、底部固定套用列變更統計與送出刷新預覽。
  - `npm --prefix web test` 與 `npm --prefix web run build`（`tsc --noEmit && vite build`）全數通過。

## 實作備註

- `web/src/layouts/StudioLayout.tsx`：於 `xl` 以上視窗高度鎖定為 `xl:h-screen xl:overflow-hidden` 並使 `<main>` 具備 `min-h-0`，讓 `JobDetailPage` 的 `xl:h-full` 雙欄工作區得以獨立捲動且不影響其餘分頁捲動行為。
- `web/src/pages/studio/JobDetailPage.tsx`：共用 `useJobSpeakersVoiceprintsQuery` 與 `isSpeakerConfirmed` 計算進度並於 Header 操作列呈現「說話者與聲紋 X/N」開關；右側欄以 CSS `hidden` 與 `hidden` 屬性維持掛載狀態，確保收合再展開時保留未送出草稿、篩選模式與展開清單。
- `web/src/components/jobs/JobSpeakersVoiceprintPanel.tsx` & `web/src/components/voiceprints/SpeakerPreviewPlayer.tsx`：`SpeakerPreviewPlayer` 支援選填受控 `selectedIndex` / `onSelectedIndexChange`（向下相容 `ProfileDetailPanel.tsx` 非受控用法），使收合列迷你播停鈕與展開列播放器共享同一段落索引並維持全側欄單一音訊互斥播放；收合側欄時立即呼叫 `previewAudio.pause()`。
- 設計稿歸檔：已將 `TaskDetailV2.html` 同步為 `web/design/screens/task-detail/TaskDetail.html`（標題對齊 `04 任務詳情 — Meeting STT Review`）、移除 `TaskDetailV2.html`，並於 `web/design/README.md` 標記 Ticket 69 定稿更新。
- 驗證結果：`npm --prefix web test`（10 個測試檔、150 項測試全數通過）與 `npm --prefix web run build`（`tsc --noEmit && vite build`）皆無錯誤通過。
- 雙軸審查修正與全量結案驗證（整合分支 `feat/job-detail-split-layout`，commit `a2303ba`）：
  - 依雙軸審查將 `JobSpeakersVoiceprintPanel.tsx` 所有 `useMemo` 移至 early return 之前以符合 React Hooks 規則、合併重複 `[job.job_id]` 重置 effect、抽出子元件 `SpeakerVoiceprintItem.tsx`、補齊僅有乾淨預切檔時收合列迷你播停鈕直接播停（不展開列）與切換「待確認」篩選同步暫停、`JobDetailPage.tsx` 捲動區 `min-h-[280px] xl:min-h-0` 修正、以及 Sticky Footer 無變更確認說明。
  - 最終驗證：`npm --prefix web test` → **10 test files / 151 tests passed**（含 `jobs-and-dashboard.test.tsx` 59 passed）；`npm --prefix web run build` → 通過（0 errors）。
