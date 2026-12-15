# 66: 逐段審閱頁段落音訊播放列、清單快速播放與校稿快捷鍵前端

**Labels:** `ready-for-agent`

**Status:** done

**Blocked by:** 65

**Spec:** `docs/specs/2026-12-15-review-segment-audio-playback-design.md`

## 驗收重點

- [x] **單一受控段落音訊播放器（`web/src/components/review/useSegmentAudioPlayer.ts`、`web/src/components/review/SegmentAudioBar.tsx`）**：
  - 維護單一 `<audio>` 實例（共用整場錄音串流網址，切段僅調整 `currentTime`，離開審閱頁卸載自動暫停清理）。
  - 當 `job.has_playable_audio` 為 `true`：若已設定 `SERVICE_API_KEY` 則呼叫 `POST /api/v1/jobs/{job_id}/audio-token` 取得短效 `?token=` 網址（絕不把主金鑰暴露於 URL；異常時提供重新取得機制），否則直接串流 `/api/v1/jobs/{job_id}/audio`。
  - 計算各段落緩衝播放窗格：`clipStart = max(0, segment.start - 0.25)`、`clipEnd = min(mediaDuration ?? Infinity, max(segment.start, segment.end) + 0.25)`。
  - 實作：`togglePlayPause()`、`replaySegment()`、`seekBackward(2)`（下限 `clipStart`）、`seekRelativeProgress(ratio)`、`setPlaybackRate(0.75 | 1 | 1.25 | 1.5)`（持久化 `localStorage`）、`toggleLoop()`、`toggleAutoPlayOnNext()`（預設 `false`，持久化 `localStorage`）與 `selectAndPlay(segment)`。
  - 到達 `currentTime >= clipEnd` 時：Loop 開啟則跳回 `clipStart` 續播；未開啟則暫停停駐段尾（於段尾再按播時自動從 `clipStart` 重播）。
  - `SegmentAudioBar` 嵌於 `SegmentEditorPanel` 工具列正下方：單行精簡呈現播放／暫停、重播本段、倒退 2 秒、本段相對時間進度條（可點擊拖拉）與 `mm:ss / mm:ss` 相對時間、倍速切換、Loop 與「切段自動播」開關；當 `has_playable_audio === false` 時改呈現單行柔和無音訊提示條。
- [x] **左側段落清單快速播放（`web/src/components/review/SegmentListPanel.tsx`）**：
  - 僅於 `hasPlayableAudio` 為 `true` 時，在每列段落右側附輕量小播放／暫停按鈕（阻擋點擊冒泡以免重複觸發列按鈕；設適當 `aria-label` 與播放中視覺標示）。
  - 點擊其他段播放鈕：切換選取至該段並立即從該段 `clipStart` 開播；點擊正在播放中之同一段按鈕：切換暫停。
- [x] **逐段審閱頁整合與雙層鍵盤快捷鍵（`web/src/pages/studio/SegmentReviewPage.tsx`、`web/src/components/review/ReviewModals.tsx`）**：
  - 切段同步：一般點選段落、`J`/`K` 或 `⌘↵` 切段時，若「切段自動播」開啟則新段立即開播，若關閉則暫停並對齊新段 `clipStart`；點擊清單小播放鈕則一律開播該段。
  - 雙層鍵盤快捷鍵（於 `hasPlayableAudio && !modalOpen && !e.isComposing` 生效）：
    - 編輯框外（`!isEditableTarget(e.target)` 且無修飾鍵）：`Space` 播／停、`R` 重播本段、`B` 倒退 2 秒、`L` 切換單段循環。
    - 編輯框內／任意焦點下 `Alt`（macOS `⌥`）＋ `e.code`：`Space` 播／停、`KeyR` 重播本段、`KeyB` 倒退 2 秒、`KeyL` 切換單段循環（主動 `preventDefault()` 防止輸入 Option 衍生字元或空白，且不干擾 `⌘Space`/`⌃Space` 與 `isComposing` 中文組字）。
  - 同步更新 `ReviewModals.tsx`（`ShortcutHelpModal` `?` 彈窗）與頁面底部快捷鍵提示列，補齊兩層播放快捷鍵說明。
- [x] **前端測試與建置驗證**：
  - 擴充 `web/src/pages/studio/__tests__/segment-review.test.tsx`（並確認 `web/src/test/msw.ts` 對 `/audio-token` 的預設 mock 相容全部舊測試）：驗證 0.25s 緩衝起訖、相對進度條點擊跳轉、倒退 2 秒下限、倍速與切段自動播 `localStorage` 持久化、Loop 自動重播 vs 段尾自動暫停、左側清單小播放鈕、切段自動播搭配 `⌘↵`/`J`/`K`、編輯框外單鍵與編輯框內 `⌥`+`e.code`（含 `isComposing` 忽略）、啟用 `SERVICE_API_KEY` 換發短效票券（不暴露主金鑰）、`has_playable_audio=false` 無音訊降級與 `?` 說明更新。
  - `npm --prefix web test`（含 `schema-sync.test.ts`）與 `npm --prefix web run build` 全數通過。

## 實作備註

- 新增 `web/src/components/review/useSegmentAudioPlayer.ts` 與 `web/src/components/review/SegmentAudioBar.tsx`，以單一受控 `<audio>` ref 共用整場串流網址；保留 React 19 卸載前 DOM 參照以確保離開審閱頁時確實呼叫 `pause()`。
- `useSegmentAudioPlayer` 於 `getStoredApiKey()` 有值時透過 `POST /api/v1/jobs/{job_id}/audio-token` 換發短效 `?token=` 串流網址（`<audio>` 發生 `error` 時自動重新換票一次，再失敗則呈現錯誤與手動「重試」鈕）；`has_playable_audio` 為 `false` 時不建立 `<audio>` 亦不請求票券端點。
- 已執行 `npm --prefix web test`（10 個測試檔、138 個測試案例全數通過，含 Ticket 66 新增 7 個整合測試與 `schema-sync.test.ts`）與 `npm --prefix web run build`（`tsc --noEmit` 與 `vite build` 皆通過）。
- 雙軸審查修正與全量結案驗證（整合分支 `feat/review-segment-audio-playback`，commit `6ad03cc`）：
  - 依雙軸審查將 `END_THRESHOLD_SECONDS` 調整為 `0.05`、抽出共用 `localStorage` helper、穩定 `keydown` listener 依賴並加上 `!isLoadingToken && !audioError` 快捷鍵防護、頁尾提示列補全 `R / ⌥R`・`B / ⌥B`・`L / ⌥L`、左側清單按鈕 `aria-label` 對齊 `播放第 #N 段錄音`／`暫停第 #N 段錄音`，並於 `segment-review.test.tsx` 補齊回歸測試。
  - `.venv/bin/pytest -m "not mac" -q` → **1288 passed, 17 skipped, 6 deselected**（`0 failed`）。
  - `npm --prefix web test` → **10 test files / 139 tests passed**（`segment-review.test.tsx` 18 項全過）；`npm --prefix web run build` → 通過。
