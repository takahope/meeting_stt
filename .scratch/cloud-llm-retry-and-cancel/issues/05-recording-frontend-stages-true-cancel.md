# 05: Recording 前段全階段真停止（FFmpeg、本機說話者辨識、單／多 Engine ASR 與雲端 ASR）

**What to build:** 讓使用網頁錄音建單／重跑或 `meeting transcribe` CLI 的使用者，即使任務正卡在或正在跑音訊正規化、說話者辨識、本機單／多 `Engine` ASR 或雲端 ASR 轉錄階段，按下停止（或 CLI `Ctrl+C`）後都能在目標 2 秒內真正中止底層運算與子程序、釋放記憶體、不啟動後續階段並放行共用佇列。

**Blocked by:** 04: 網頁主管線（建單／重跑）停止、總結容錯收束與處理頁 UI

**Status:** resolved

- [x] FFmpeg 音訊正規化改為可終止子程序並支援取消權杖；在任何階段取消或失敗退出時皆保證刪除暫存 WAV。
- [x] Mac 本機說話者辨識（`nemotron3` 與 `pyannote-community-1`）於獨立子程序執行（以環境變數傳遞認證資訊，絕不將任何金鑰寫入暫存檔），支援溫和終止後強制結束（總寬限 ≤ 1.5 秒）；測試替身後端保留相容執行路徑。
- [x] 本機多 `Engine` 與單 `Engine` 轉錄在傳入取消權杖時皆走可終止子程序邊界；等待迴圈可立即偵測取消並終止所有活躍子程序，不再啟動待排 `Engine` 或進入融合／匯出階段。
- [x] 雲端 ASR 引擎於逐段呼叫間與背景任務輪詢等待接入取消權杖（使用可中斷睡眠與取消檢查），於取消後立即退出且不把不完整結果寫出為最終產物。
- [x] `meeting transcribe` CLI 攔截 `SIGINT`／`KeyboardInterrupt` 觸發取消權杖，清理暫存檔與更新本機任務狀態（若有建立）並以結束碼 `130` 離開。
- [x] 以可控假子程序與端對端 API／CLI 測試驗證在 FFmpeg、說話者辨識、單／多 `Engine` 與雲端 ASR 階段觸發停止時，子程序皆被終止、後續階段未執行、≤ 2 秒放行佇列且父任務收束為 `cancelled`。

## Comments

- 已合併至 `integration/cloud-llm-retry-and-cancel`：merge commit `c0d012f`（來源 commit `27b6961` / `dcd3393`）。
- Code Review 補強（共用 `accepts_cancel_token` 消除三處重複）已於 worktree `ticket/retry-review-fixes` 完成，已以 commit `c318984` 合併至整合分支（merge `3136776`）。
