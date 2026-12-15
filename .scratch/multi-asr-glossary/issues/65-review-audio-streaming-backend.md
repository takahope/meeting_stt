# 65: 逐段審閱錄音串流與短效音訊存取票券後端（`GET /audio` Range 206、`parent_job_id` 安全回溯、`POST /audio-token`、`has_playable_audio`）

**Labels:** `ready-for-agent`

**Status:** done

**Blocked by:** —

**Spec:** `docs/specs/2026-12-15-review-segment-audio-playback-design.md`

## 驗收重點

- [x] **可播放錄音解析與來源任務安全回溯（`pipeline/review_api.py`）**：
  - 抽出共用 helper 解析任務的可播放原始錄音路徑：優先使用本任務 `audio_path`；若本任務無實體音訊（如 `from_fusion` 重跑建出的 `kind="raw_asr"` 子任務），沿 `request_params.parent_job_id` 鏈往上游追溯（附已造訪 `visited` 集合防循環參照與最多 8 層深度上限）找到第一個仍存在合法錄音檔的祖先任務。
  - 嚴格路徑與安全性驗證：確認目標檔案副檔名屬於 `SUPPORTED_EXTENSIONS`（`.m4a`/`.mp3`/`.mp4`/`.wav`）、透過 `.resolve()` 強制位於 `_effective_jobs_base().resolve()` 之下（禁止越界 symlink 與路徑穿越）、且確實存在為一般檔案。
  - `JobOut` 保留原有 `has_audio: bool` 語意不變（只檢本任務自身檔案，避免子任務誤顯「清除錄音」按鈕），並新增 `has_playable_audio: bool = False`。
- [x] **原生 HTTP Range 206 音訊串流端點（`GET /api/v1/jobs/{job_id}/audio`）**：
  - 任務不存在或無可播放錄音時回 `404`；存在時回傳支援 `Accept-Ranges: bytes`／`206 Partial Content` 的 `FileResponse` 並帶入對應 `media_type`。
  - 認證規則：未設定 `SERVICE_API_KEY` 時直接允許讀取；已設定 `SERVICE_API_KEY` 時接受標準 `Authorization: Bearer <SERVICE_API_KEY>` 標頭**或**綁定該 `job_id` 且未過期的 `?token=<short_lived_token>` 查詢參數（禁止把 `SERVICE_API_KEY` 本身當成 `?token` 送入，欠缺或過期／錯任務票券一律回 `401`）。
- [x] **短效單任務音訊存取票券端點（`POST /api/v1/jobs/{job_id}/audio-token`）**：
  - 新增 `AudioTokenResponse(token: str, expires_in_sec: int)` 與端點 `POST /api/v1/jobs/{job_id}/audio-token`（受既有 `_check_auth` Bearer 認證保護）。
  - 任務不存在回 `404`、無可播放錄音回 `409`；正常時簽發預設 600 秒有效的高熵隨機不透明票券（嚴格綁定單一 `job_id`、以執行緒鎖管理程序內票券表並主動清理過期項目）。
- [x] **OpenAPI 與前端型別／測試工廠同步（`docs/api/openapi.json`、`web/src/api/schema.d.ts`、`web/src/test/factories.ts`）**：
  - 將 `GET /api/v1/jobs/{job_id}/audio` 與 `POST /api/v1/jobs/{job_id}/audio-token` 納入 `tests/test_review_api_v2_contract.py`（Bearer 認證覆蓋、具名 Schema 與端點清單）。
  - 重新匯出 `docs/api/openapi.json`、執行 `npm --prefix web run gen:api` 更新 `web/src/api/schema.d.ts`，並於 `web/src/test/factories.ts` 的 `makeJob` 補齊 `has_playable_audio: true` 以維持前端型別檢查通過。
- [x] **後端測試覆蓋**：
  - 新增或擴充測試（例如 `tests/test_review_api_v2_recording.py` 或獨立 `tests/test_review_api_v2_job_audio.py`、`tests/test_review_api_v2_jobs.py`、`tests/test_review_api_v2_contract.py`）：
    - `GET /audio` 完整讀取與 `Range: bytes=0-3` 回 `206` 與正確 `Content-Range`。
    - `from_fusion` 子任務安全回溯來源任務錄音成功（且 `has_audio is False`、`has_playable_audio is True`）；循環 `parent_job_id` 與超深鏈條安全終止回 `404`；路徑越界／越界 symlink／非音訊副檔名拒絕。
    - 啟用 `SERVICE_API_KEY`：無認證 `GET /audio` 回 `401`、`POST /audio-token` 簽發短效票券後 `?token=...` 串流含 Range 成功、跨任務使用他任務票券 `401`、過期票券 `401`、以 `SERVICE_API_KEY` 當 `?token` `401`；無音訊呼叫 `POST /audio-token` 回 `409`。
    - 契約與 `schema-sync.test.ts` 全數通過。

## 實作備註

- 於 `pipeline/review_api.py` 實作：
  - `_validate_job_audio_path` 與 `_resolve_playable_audio_path`（檢查 `SUPPORTED_EXTENSIONS`、`.resolve()` 強制位於 `_effective_jobs_base().resolve()` 之下、`is_file()`；若本任務無自有音訊則沿 `request_params["parent_job_id"]` 向上回溯，維護 `visited` 防循環參照、深度上限 8 層），並於 `JobOut` 新增 `has_playable_audio: bool = False`（保留 `has_audio` 語意不變，僅於 `list_jobs` / `get_job` 填入）。
  - 程序內執行緒鎖保護之短效票券表（`_audio_tokens_lock` + `_audio_tokens`，TTL 600 秒、`secrets.token_urlsafe(32)`、以 `hmac.compare_digest` 驗證綁定之 `job_id`，於簽發與驗證時主動清理過期票券），提供 `AudioTokenResponse`、`POST /api/v1/jobs/{job_id}/audio-token`（404/409）與 `GET /api/v1/jobs/{job_id}/audio`（雙軌認證、依副檔名設定 `media_type`、原生 `FileResponse` Range 206 串流）。
- 契約與前端型別同步：`docs/api/openapi.json`、`web/src/api/schema.d.ts`、`web/src/test/factories.ts`（`makeJob` 補上 `has_playable_audio: true`）與 `tests/test_review_api_v2_contract.py`（54 個 `/api/v1` 端點）。
- 實測指令與通過數字：
  - `PYTHONPATH=/Users/kih/Documents/meeting_stt/.claude/worktrees/ticket-65 /Users/kih/Documents/meeting_stt/.venv/bin/python -m pytest tests/test_review_api_v2_job_audio.py tests/test_review_api_v2_contract.py tests/test_review_api_v2_jobs.py tests/test_review_api_v2_recording.py -v` → **104 passed**
  - `npm --prefix web test -- src/api/__tests__/schema-sync.test.ts` → **1 passed**（另完整 `npm --prefix web test` 10 files / 131 tests passed）
  - `npx --prefix web tsc --noEmit`（`./node_modules/.bin/tsc --noEmit`）→ **0 errors**
- 雙軸審查修正與全量結案驗證（整合分支 `feat/review-segment-audio-playback`，commit `6ad03cc`）：
  - 依雙軸審查抽出共用 `_load_job_and_playable_audio(job_id)` helper 並移除 `test_review_api_v2_contract.py` 重複斷言區塊。
  - `.venv/bin/pytest -m "not mac" -q` → **1288 passed, 17 skipped, 6 deselected**（`0 failed`）。
  - `npm --prefix web test` → **10 test files / 139 tests passed**；`npm --prefix web run build` → 通過。
