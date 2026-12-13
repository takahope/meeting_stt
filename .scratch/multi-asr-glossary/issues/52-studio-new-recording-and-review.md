# 52: 工作台新建任務雙模式錄音上傳＋任務詳情與逐段審閱無說話者呈現

**Labels:** `ready-for-agent`

**Status:** done

**Blocked by:** 50（可與 51 並行，修改檔案完全不重疊）

**Spec:** `docs/specs/2026-12-13-speaker-diarization-switch-design.md` §5（新建任務、任務詳情與逐段審閱）、Testing Decisions #4

## 負責檔案範圍（請勿修改 51 負責的 `web/src/pages/oneclick/`、`web/src/components/oneclick/`、`PipelineSettingsPage.tsx`、`SystemStatusPage.tsx`）

- `web/src/pages/studio/NewJobPage.tsx`
- `web/src/pages/studio/JobDetailPage.tsx`
- `web/src/pages/studio/SegmentReviewPage.tsx`
- `web/src/components/review/`（段落清單與編輯器標題列）
- `web/src/pages/studio/__tests__/jobs-and-dashboard.test.tsx`
- `web/src/pages/studio/__tests__/segment-review.test.tsx`

## 驗收重點

- [x] **工作台新建任務雙模式（`NewJobPage.tsx`）**：
  - 頂部提供「上傳錄音檔」（預設）與「匯入 raw_asr.json」模式切換；拖入或選取 `.m4a`／`.mp3`／`.mp4`／`.wav` 自動切至錄音模式，拖入或選取 `.json` 自動切至 `raw_asr.json` 模式。
  - 錄音模式：查詢 `/api/v1/system/status`，`ready === 'red'` 時顯示未就緒原因警告並停用送出（切至 `raw_asr.json` 模式時不阻擋）；提供單檔音訊選取（含音訊長度偵測）、會議名稱（預設去副檔名檔名）、ASR 引擎多選（至少選一，且與 `timing_engine` 選單連動）、計時引擎、並行數、「啟用說話者辨識」勾選框＋後端選單（`nemotron3`／`pyannote-community-1`；取消勾選時隱藏「說話者對應」區塊並送出 `diarization=none`）、語言、領域、LLM 指派、輸出開關與僅限本機開關；預設皆同步自 `/api/v1/settings/pipeline`；送出至 `POST /api/v1/recordings` 後導向 `/studio/jobs/:id`。
  - `raw_asr.json` 模式：維持既有行為（若預覽 JSON 內 `diarization_backend === 'none'`，隱藏說話者對應並顯示無說話者辨識提示）。
- [x] **工作台任務詳情與逐段審閱（`JobDetailPage.tsx`、`SegmentReviewPage.tsx`、`web/src/components/review/`）**：
  - `JobDetailPage`：當 `job.diarization_enabled === false` 時，「說話者」資訊顯示「已停用（靜音切分）」。
  - `SegmentReviewPage`（含 `SegmentListPanel`、`SegmentEditorPanel`）：當 `segmentsQuery.data?.diarization_backend === 'none'` 或 `job?.diarization_enabled === false` 時，隱藏段落上的 `SPEAKER_00` 徽章，僅顯示段落編號與起訖時間。
- [x] **前端整合測試**：於 `jobs-and-dashboard.test.tsx` 與 `segment-review.test.tsx` 依 TDD 補齊上述全部行為測試，且 `npm test` 與 `npm run build` 全過。

## 實作備註

- 已透過 commit `47c6b3b`（合併 `efeeaaa`）與 Code Review 修正 `5722007` 完成；修正切換模式時 `timingEngine` 自動對齊至已勾選 `engines`、複用 `stripFileExtension` 並抽共用 `FormData` 組裝，全部測試通過。
