# 51: 一鍵層說話者辨識開關／無說話者呈現＋工作台流程設定與系統狀態

**Labels:** `ready-for-agent`

**Status:** done

**Blocked by:** 50（可與 52 並行，修改檔案完全不重疊）

**Spec:** `docs/specs/2026-12-13-speaker-diarization-switch-design.md` §4、§5（流程設定與系統狀態）、Testing Decisions #4

## 負責檔案範圍（請勿修改 52 負責的 `NewJobPage.tsx`、`JobDetailPage.tsx`、`SegmentReviewPage.tsx`）

- `web/src/pages/oneclick/OneClickHomePage.tsx`
- `web/src/components/oneclick/ProcessingView.tsx`
- `web/src/components/oneclick/ResultView.tsx`
- `web/src/components/oneclick/formatters.ts`
- `web/src/pages/studio/PipelineSettingsPage.tsx`
- `web/src/pages/studio/SystemStatusPage.tsx`
- `web/src/pages/oneclick/__tests__/OneClick.test.tsx`
- `web/src/pages/studio/__tests__/settings-and-system.test.tsx`

## 驗收重點

- [x] **一鍵首頁（`OneClickHomePage.tsx`）**：選檔後於待處理清單下方、「開始處理」按鈕左側顯示整批共用的「辨識不同說話者」勾選框；初始值跟隨 `/api/v1/settings/pipeline` 的 `effective_diarization !== 'none'`；未手動切換時不傳 `diarization` 欄位，手動取消勾選傳 `diarization=none`，手動勾選傳流程設定的非 `'none'` 後端（若流程設定為 `'none'` 則傳 `'nemotron3'`）；不改寫全域設定檔。
- [x] **一鍵處理中與結果頁（`ProcessingView.tsx`、`ResultView.tsx`、`formatters.ts`）**：
  - `job.diarization_enabled === false` 時，進度步驟條移除「說話者辨識」（四步驟）並據此計算進度百分比。
  - `parseTranscriptBlocks` 同時支援 `**[時間] [說話者]**` 與 `**[時間]**`（無說話者時 `speaker: ''`）。
  - `job.diarization_enabled === false`（或無任何說話者標籤且所有段落 `speaker === ''`）時，隱藏「說話者命名」卡片、下半部逐字稿與字幕改為單欄全寬，段落標題不顯示空說話者標籤。
- [x] **工作台流程設定與系統狀態（`PipelineSettingsPage.tsx`、`SystemStatusPage.tsx`）**：
  - `KNOWN_DIARIZATIONS` 修正為 `['nemotron3', 'pyannote-community-1']`；提供「啟用說話者辨識」勾選框＋後端下拉選單（取消勾選時停用選單並儲存 `diarization: 'none'`；重新勾選時恢復非 `'none'` 選項或預設 `'nemotron3'`）。
  - 系統狀態頁於 `data.diarization.name === 'none'` 時以中性色顯示「已停用（靜音切分）」。
- [x] **前端整合測試**：於 `OneClick.test.tsx` 與 `settings-and-system.test.tsx` 依 TDD 補齊上述全部行為測試，且 `npm test` 與 `npm run build` 全過。

## 實作備註

- 已透過 commit `920407a`（合併 `b8e68f7`）完成，補齊一鍵首頁批次開關、四步進度條、單欄無說話者結果頁、流程設定開關＋`pyannote-community-1` 選項與系統狀態「已停用（靜音切分）」顯示，全部測試通過。
