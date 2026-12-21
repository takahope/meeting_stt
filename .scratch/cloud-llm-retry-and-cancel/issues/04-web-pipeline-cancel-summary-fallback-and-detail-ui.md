# 04: 網頁主管線（建單／重跑）停止、總結容錯收束與處理頁 UI

**What to build:** 讓透過網頁上傳或重跑任務的使用者，能在排隊中或執行融合校正／`Summary` 階段時檢視重試進度與倒數，並可經確認後手動停止整個任務；在 `summarizing` 之前停止時收束為 `cancelled`，在 `summarizing` 階段停止或 3 次重試全敗時則保留已完成的 `.srt`、`Transcript` 與融合成果並將父任務維持 `llm_done`，以便直接審閱、下載或後續補產 `Summary`。

**Blocked by:** 02: 雲端融合校正逾時重試、權限熔斷與 import-raw CLI 中斷, 03: 網頁補產與重新產生 Summary 的持久化、重試進度與手動停止

**Status:** resolved

- [x] 新增 `POST /api/v1/jobs/{job_id}/cancel` 端點涵蓋建單與重跑（`from_audio` 與 `from_fusion`）：排隊中立即自佇列移除並標為 `cancelled`（不啟動任何步驟）；執行中且尚未提交則標記 `cancelling`、觸發取消權杖並於 2 秒內放行共用佇列、202 冪等回應；已進入不可逆提交或已完成則回 `409`（「任務已完成」）；已終止為 `failed／cancelled` 回 `409`；不存在回 `404`。
- [x] 落實主任務與各階段收束規則：於 `summarizing` 之前被取消時不進入下一階段，父任務收束為 `cancelled`；於 `summarizing` 階段被取消時，父任務維持 `llm_done` 並持久化 `summary_status = cancelled`（Q19）；主管線總結 3 次重試全敗時，父任務維持 `llm_done` 並記錄 `summary_status = failed`、原因與嘗試次數（Q17）；完全無可用 `Segment` 時維持既有整體 `failed`。
- [x] 服務啟動過期清理同時將 `job_status` 處於 `queued／running／cancelling` 的主任務收束為 `failed`（「服務重啟中斷」），並將 `cancelling` 納入活躍任務保護（`cancelling` 期間刪除、批次刪除、重跑與補產皆回 `409`）；`cancelled` 任務允許刪除與使用者明確重新執行，絕不自動重送。
- [x] 任務回應模型允許 `job_status` 為 `cancelling／cancelled` 並新增主任務即時重試中繼資料，同步更新 OpenAPI 規格與前端 TypeScript 型別。
- [x] 工作台任務詳情頁與一鍵處理頁：處理中區塊顯示目前階段重試進度（「第 N/M 次嘗試」、「X 秒後重試」1 秒倒數）與「正在停止…」；提供停止按鈕（執行中需確認，排隊中可取消）並防止重複提交；收到 `409` 已完成時自動刷新並切換結果畫面；任務為 `cancelled` 時顯示專屬中性停止狀態卡（不顯示「處理失敗」）並提供「重新執行」入口（已有之 `.srt`／`Transcript` 仍可預覽與下載）。
- [x] 以前端 MSW 頁面測試與後端端對端測試（本機可控 HTTP 伺服器）驗證排隊取消、執行中取消、Q17、Q19、Q18 競態（遲到回應不寫檔）與重啟收束。

## Comments

- 已合併至 `integration/cloud-llm-retry-and-cancel`：merge commit `9e22d34`（來源 commit `2d3f8b7`）。
- Code Review 補強（`result_summary["summary_attempts"]` 結構化留存嘗試次數）已於 worktree `ticket/retry-review-fixes` 完成，已以 commit `c318984` 合併至整合分支（merge `3136776`）。
