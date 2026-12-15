# 68: 任務詳情頁與聲紋庫歷史匯入之說話者試聽列與按需入庫前端

**Labels:** `ready-for-agent`

**Status:** done

**Blocked by:** 67

**Spec:** `docs/specs/2026-12-15-speaker-voiceprint-preview-and-on-demand-enroll-design.md`

## 驗收重點

- [x] **面板級單一受控音訊控制器與共用 `SpeakerPreviewPlayer` 元件（`web/src/components/voiceprints/`）**：
  - 建立面板層共用音訊控制 Hook（維護單一受控 `<audio>` 實例，同一面板／區塊內跨說話者互斥播放，點播他位自動暫停前一位；卸載時確保 `pause()` 與資源清理）。
  - 複用 Ticket 65 的串流認證流程：未設定 `SERVICE_API_KEY` 直接串流 `/api/v1/jobs/{jobId}/audio`；已設定時呼叫 `POST /api/v1/jobs/{jobId}/audio-token` 取得短效 `?token=` 串流網址（URL 絕不暴露主金鑰；播放錯誤自動重新換票一次，再失敗顯示行內重試鈕）。
  - 代表段落播放窗格控制：預設支援微幅前後緩衝（例如 ±0.15 秒，受 `0` 與總長度夾限），播至段尾自動暫停停駐（再播重頭）、單行精簡呈現播放／暫停按鈕、段內相對時間 `mm:ss / mm:ss` 與可點擊進度條、單行發言文字摘要（含完整 `title`）、多段時顯示「下一段 (1/N)」循環切換按鈕。
  - 預切乾淨片段共存切換：當 `has_preview_clip === true` 且具 `preview_segments` 時，統一以「代表段落試聽列」為主，並在右側提供「聽乾淨入庫片段」輕量切換鈕，可切換使用既有 `<AuthorizedAudio>` 播放預切乾淨 WAV 並隨時切回；僅有 `has_preview_clip` 時直接顯示乾淨 WAV；兩者皆無且無可用錄音時顯示柔和單行無音訊提示。
- [x] **任務詳情頁「說話者與聲紋確認」面板整合（`web/src/components/jobs/JobSpeakersVoiceprintPanel.tsx`）**：
  - 整合面板級單一 `<audio>` 控制器與每列 `SpeakerPreviewPlayer`，確保 `SPEAKER_00` / `SPEAKER_01` 等多位說話者試聽互斥。
  - 入庫勾選資格改依 `sp.can_enroll_voiceprint ?? sp.has_preview_clip` 判斷，使舊任務與 `from_fusion` 重跑子任務可勾選「確認後加入聲紋庫」；無任何可入庫來源時顯示明確停用原因。
  - 送出 `POST /speakers/confirm` 後，若回應 `warnings` 非空（例如部分說話者因乾淨語音不足 3 秒未寫入聲紋庫），明確於面板結果提示區逐條呈現警告。
- [x] **聲紋庫頁「從歷史任務匯入」區塊整合（`web/src/components/voiceprints/ProfileDetailPanel.tsx`）**：
  - 下拉選單改依 `can_enroll_voiceprint || has_preview_clip` 判斷可匯入資格，不再將具備可播放錄音與時間軸的舊任務說話者標為「無乾淨片段」；預設優先選取第一位可匯入說話者。
  - 於選定歷史任務與 `SPEAKER_XX` 後，直接嵌入 `SpeakerPreviewPlayer` 供使用者先試聽代表段落（含下一段切換與乾淨片段切換）再匯入；按需擷取不達 3 秒門檻被後端拒絕時友善呈現錯誤原因。
- [x] **前端測試與建置驗證（`web/src/pages/studio/__tests__/jobs-and-dashboard.test.tsx`、`web/src/pages/studio/__tests__/voiceprints.test.tsx`）**：
  - 更新既有 MSW / factory mock 相容新欄位（`has_playable_audio`、`preview_segments`、`can_enroll_voiceprint`）。
  - 任務詳情頁整合測試覆蓋：舊任務無 `has_preview_clip` 時顯示代表段落摘要並支援「下一段 (1/N)」切換、跨說話者互斥播放（點 B 暫停 A）、同時有 `has_preview_clip` 時切換「聽乾淨入庫片段」、啟用 `SERVICE_API_KEY` 換發短效 `?token=` 串流、舊任務／`from_fusion` 子任務勾選入庫送出與顯示 `warnings`、無錄音亦無預切檔時維持停用提示。
  - 聲紋庫頁整合測試覆蓋：從歷史任務匯入區選定舊任務說話者可直接試聽代表段落、下拉選單正確顯示資格並可送出匯入。
  - `npm --prefix web test`（含 `schema-sync.test.ts`）與 `npm --prefix web run build` 全數通過。

## 實作備註

- 新增 `web/src/components/voiceprints/useSpeakerPreviewAudio.ts`：面板級單一 `<audio>` 控制器 Hook，維護 `activeSpeakerLabel`、`activeSegmentId`、`isPlaying`、`currentTime`、`mediaDuration`、`isLoadingToken`、`audioError`，支援 ±0.15 秒段落播放窗格、段尾自動暫停停駐、`SERVICE_API_KEY` 短效 `/audio-token` 換票與錯誤自動重試一次、跨說話者互斥播放與 React 19 卸載 `pause()` 清理。
- 新增 `web/src/components/voiceprints/SpeakerPreviewPlayer.tsx`：共用精簡單行試聽列元件，依 `preview_segments` + `hasPlayableAudio`、`has_preview_clip` 切換代表段落試聽、`<AuthorizedAudio>` 乾淨入庫片段預覽（「聽乾淨入庫片段」／「切回代表段落」）與無音訊提示，支援「下一段 (1/N)」循環切換與行內錯誤重試鈕。
- 更新 `web/src/components/jobs/JobSpeakersVoiceprintPanel.tsx`、`web/src/components/voiceprints/ProfileDetailPanel.tsx`、`web/src/test/factories.ts`、`web/src/pages/studio/__tests__/jobs-and-dashboard.test.tsx` 與 `web/src/pages/studio/__tests__/voiceprints.test.tsx`。
- 驗證結果：`npm --prefix web test` 10 個測試檔共 144 項測試全數通過；`npm --prefix web run build`（`tsc --noEmit && vite build`）建置通過。
- 雙軸審查修正與全量結案驗證（整合分支 `feat/speaker-preview-and-enroll`，commit `882ffc9`）：
  - 依雙軸審查修正跨模式雙向播放互斥（「聽乾淨入庫片段」`<AuthorizedAudio>` 與代表段落互停）、聲紋庫歷史匯入切換說話者立即暫停前一位音訊、無錄音無片段提示文案對齊「此任務無可播放原始錄音且無可用預覽片段」，並抽出共用 `web/src/components/audio/audioUtils.ts` 與 `AudioSeekSlider.tsx` 消除重複程式碼，補齊回歸測試。
  - `.venv/bin/pytest -m "not mac" -q` → **1294 passed, 17 skipped, 6 deselected**（`0 failed`）。
  - `npm --prefix web test` → **10 test files / 146 tests passed**；`npm --prefix web run build` → 通過。
