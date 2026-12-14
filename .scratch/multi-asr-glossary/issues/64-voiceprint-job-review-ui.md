# 64: 工作台任務詳情頁「說話者與聲紋確認」面板與一鍵層相容驗證

**Labels:** `ready-for-agent`

**Status:** done

**Blocked by:** 62（與工單 63 互相獨立，可並行實作，共用工單 62 產出之 `schema.d.ts`）

**Spec:** `docs/specs/2026-12-14-speaker-voiceprint-design.md`

## 驗收重點

- [x] **說話者與聲紋確認面板元件（`web/src/components/jobs/JobSpeakersVoiceprintPanel.tsx`）**：
  - 若 API hooks 尚由工單 63 建立中（若並行開發），確認清晰共用於 `web/src/components/voiceprints/api.ts` 或先檢查避免重複實作；列出任務內每位 `Speaker Label`（如 `SPEAKER_00`、`SPEAKER_01`）。
  - 每位說話者列顯示：
    - 乾淨預覽片段 `<audio controls>` 播放器（來源 `/api/v1/jobs/{job_id}/speakers/{label}/audio`，當 `has_audio_clip === false` 時提示「無可用預覽片段」）。
    - 自動比對狀態徽章（`高信心自動識別`、`日文尚未驗證保留未知`、`相似度低於門檻`、`候選差距過小`、`已人工確認`等）、分數（`top1` / `margin`）與使用模型（`pyannote` 原生 / `CAM++` 共用），以及高分候選快速一鍵帶入。
    - 目標身分選擇：從既有 `voiceprint_profiles` 下拉綁定、選擇「＋ 新增人物（就地建立）」輸入新人物名稱，或僅填入單次顯示名稱（不建名冊）。
    - 明確勾選框「**確認後將此乾淨片段加入／更新聲紋**」（含語音語言選擇 `zh`/`en`/`ja`，預設帶入任務語言；當無可用乾淨片段或未選擇／新建人物時自動停用勾選並提示原因）。
  - 點擊「套用顯示名稱並更新」呼叫 `POST /api/v1/jobs/{job_id}/speakers/confirm`，顯示執行摘要（已更新顯示名稱、已重匯出產物清單、已入庫／更新聲紋筆數）並即時刷新任務詳情與產物預覽。
- [x] **工作台任務詳情頁整合（`web/src/pages/studio/JobDetailPage.tsx`）**：
  - 當非進行中任務且啟用說話者辨識（`diarization_enabled !== false`）時於「產物預覽與下載」上方呈現 `JobSpeakersVoiceprintPanel`；停用說話者辨識時不顯示或清楚略過。
  - 若從本頁成功「套用顯示名稱並更新」，使 `['job', id]`、`['job-file', id]`、`['job-speakers-voiceprints', id]` 與 `['voiceprints']` 失效刷新，確保右側逐字稿／SRT 分頁立刻顯示最新顯示名稱。
- [x] **一鍵會議結果頁相容檢查（`web/src/components/oneclick/ResultView.tsx`）**：
  - 確認一鍵結果頁能直接顯示經後端聲紋自動預填的說話者顯示名稱，且維持既有極簡單次改名介面（不出現聲紋入庫勾選或人物名冊管理控制項）。
- [x] **前端測試與建置驗證**：
  - 補齊 `web/src/pages/studio/__tests__/jobs-and-dashboard.test.tsx`（顯示 `<audio>` 試聽與比對分數／未知原因、綁定既有 Profile 或就地新建人物、勾選加入／更新聲紋送出 `POST /speakers/confirm` 並刷新產物預覽、停用說話者辨識或無乾淨片段時停用勾選），並確認 `OneClick.test.tsx` 維持原有極簡行為全過。
  - `npm --prefix web test`（含 `schema-sync.test.ts`）與 `npm --prefix web run build` 全數通過。

## 實作備註

- 新增 `web/src/components/jobs/JobSpeakersVoiceprintPanel.tsx`，直接使用 `apiRequest`、`Schemas` 與 `@tanstack/react-query`（避免與工單 63 的 `web/src/components/voiceprints/api.ts` 產生合併衝突；API 契約欄位採用 `schema.d.ts` 的 `has_preview_clip`）。
- 每位說話者支援四種身分操作（保留未知、單次顯示名稱、下拉綁定既有 `profile_id`、就地新建人物 `new_profile_name`）與候選一鍵帶入；「確認後將此乾淨片段加入／更新聲紋」僅於 `has_preview_clip === true` 且已綁定既有或填入新人物名稱時啟用，停用時顯示具體原因；語言預設帶入任務 `request_params.language`（`auto` 或未指定時預設 `zh`）並支援 `zh`/`en`/`ja` 切換。
- 於 `web/src/pages/studio/JobDetailPage.tsx` 在非進行中且 `diarization_enabled !== false` 時將面板置於「產物預覽與下載」上方；`POST /speakers/confirm` 成功後使 `['job', id]`、`['job-file', id]`、`['job-speakers-voiceprints', id]`、`['voiceprints']` 與 `['job-segments', id]` 失效刷新。
- 確認 `web/src/components/oneclick/ResultView.tsx` 已支援自動預填顯示名稱與極簡單次改名，無須修改程式碼；於 `OneClick.test.tsx` 補齊自動預填與極簡邊界驗證測試，並於 `jobs-and-dashboard.test.tsx` 補齊 4 支面板測試與 local MSW 預設 handler。
- 雙軸 Code Review 後重構 `JobSpeakersVoiceprintPanel.tsx` 統一改用 `AuthorizedAudio`（補齊 `SERVICE_API_KEY` Bearer 音訊串流）與共用 `web/src/components/voiceprints/api.ts` hooks／工具；整合後 `npm --prefix web test` → **10 files / 131 tests passed**、`npm --prefix web run build` 通過。
