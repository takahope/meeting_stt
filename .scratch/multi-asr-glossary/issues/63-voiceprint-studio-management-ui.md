# 63: 工作台「聲紋管理」專頁與流程設定開關連動前端（`/studio/voiceprints`）

**Labels:** `ready-for-agent`

**Status:** done

**Blocked by:** 62

**Spec:** `docs/specs/2026-12-14-speaker-voiceprint-design.md`

## 驗收重點

- [x] **聲紋 API Hooks 與測試工廠（`web/src/components/voiceprints/api.ts`、`web/src/test/factories.ts`、`web/src/test/msw.ts`）**：
  - 新增聲紋相關 React Query / Mutation Hooks：名冊列表與詳情、建立／編輯／刪除人物、上傳自然語音檔與從任務匯入樣本、刪除單筆樣本、聲紋設定讀寫、單檔快速比對測試、一鍵重算全部原型，以及任務端說話者聲紋查詢／確認（供工單 64 共用）。
  - 異動設定或樣本／名冊成功後自動失效對應查詢（含 `['voiceprints']` 與 `['settings', 'pipeline']`）。
  - 更新 `factories.ts`（`makePipelineSettings` 補齊 `voiceprint_enabled` / `effective_voiceprint_enabled` 與新增 `makeVoiceprintProfile`、`makeVoiceprintSettings`、`makeJobSpeakerVoiceprints`）與 `msw.ts` 預設攔截，確保舊測試不受影響。
- [x] **工作台側欄導覽與路由（`web/src/layouts/StudioLayout.tsx`、`web/src/App.tsx`）**：
  - `StudioLayout` 側欄新增一級項目「**聲紋管理**」（`/studio/voiceprints`），於 `App.tsx` 註冊路由並掛載 `VoiceprintsPage`。
- [x] **「聲紋管理」雙分頁介面（`web/src/pages/studio/VoiceprintsPage.tsx` 及子元件）**：
  - 頂部支援切換雙分頁（`?tab=profiles` 與 `?tab=settings`）：
    - **人物名冊分頁**：展示人物卡片／列表（姓名、備註、樣本數、可用模型原型標籤、更新時間）；提供「＋ 新增人物」／編輯彈窗、展開人員詳情與「上傳自然語音樣本」（`m4a/mp3/wav/mp4` + 語言 `zh`/`en`/`ja`）＋「從歷史任務匯入樣本」（選擇已完成任務與 `SPEAKER_XX`）、逐筆樣本 `<audio>` 試聽與刪除確認，以及「永久刪除人物」強警告 `ConfirmDialog`（明確提示將永久銷毀音訊、向量與映射且保留既往文字產物）。
    - **設定與驗證分頁**：管理 `[voiceprint]` 設定（啟用自動聲紋辨識開關、CAM++ 門檻／Margin、pyannote 門檻／Margin、日文驗證通過開關 `ja_verified` 與未驗證警語），提供前端數值驗證（`noValidate` + 繁中錯誤提示）；提供**單檔快速比對測試工具**（上傳音訊＋選擇測試語言，即時顯示雙模型分數與候選判定結果），以及**一鍵重新計算全部聲紋向量與原型**按鈕與結果回報。
- [x] **流程設定頁連動（`web/src/pages/studio/PipelineSettingsPage.tsx`）**：
  - 新增「啟用自動聲紋辨識」開關（同步 `[voiceprint].enabled` / `voiceprint_enabled`）與「前往聲紋管理 →」連結。
- [x] **前端測試與建置驗證**：
  - 新增 `web/src/pages/studio/__tests__/voiceprints.test.tsx` 與擴充 `settings-and-system.test.tsx`（人物 CRUD、上傳與由任務匯入、刪單筆樣本、永久刪除強警告確認、設定調整與日文閘門、單檔快速測試、一鍵重算原型、流程設定同步開關）。
  - `npm --prefix web test`（含 `schema-sync.test.ts`）與 `npm --prefix web run build` 全數通過。

## 實作備註

- 聲紋 API Hooks 與共享工具實作於 `web/src/components/voiceprints/api.ts`，已預先納入供 Ticket 64 共用之 `useJobSpeakersVoiceprintsQuery`、`useConfirmJobSpeakersMutation` 與 `jobSpeakerAudioUrl`。
- 音訊樣本試聽透過 `AuthorizedAudio` 元件處理：未設定 `SERVICE_API_KEY` 時直接使用 `<audio src="/api/v1/voiceprints/samples/{sample_id}/audio">`，若已有金鑰則以夾帶 Bearer 標頭的 `fetch` 轉為 Blob URL 播放（並避免跨 realm `AbortSignal` 問題）。
- `FormData` 上傳（樣本上傳與單檔快速比對）皆直接交由 `apiRequest` 傳遞 `FormData` 至 `fetch`，不強制設定 `Content-Type: application/json`。
- 所有表單使用 `noValidate` 搭配繁體中文即時驗證；人物永久刪除對話框明確警示將刪除音訊檔、向量、原型與任務映射且不動既往逐字稿、字幕與總結。
- 已執行 `npm --prefix web test`（10 檔 125 項測試全過，含 `schema-sync.test.ts`）與 `npm --prefix web run build`（`tsc --noEmit && vite build` 通過）。
- 雙軸 Code Review 後於 `AuthorizedAudio.tsx` 補上 `URL.revokeObjectURL` 防護、`useConfirmJobSpeakersMutation` 補齊 `['job-segments', jobId]` 失效及 `pyannote_community_1` 標籤相容，並於 `VoiceprintSettingsTab.tsx` 補充單檔測試僅評估 CAM++ 說明；整合後 `npm --prefix web test` → **10 files / 131 tests passed**、`npm --prefix web run build` 通過。
