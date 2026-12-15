# 67: 說話者與聲紋確認代表段落挑選及按需乾淨片段入庫後端

**Labels:** `ready-for-agent`

**Status:** todo

**Blocked by:** —

**Spec:** `docs/specs/2026-12-15-speaker-voiceprint-preview-and-on-demand-enroll-design.md`

## 驗收重點

- [ ] **代表性發言段落挑選與 `GET /api/v1/jobs/{job_id}/speakers/voiceprints` 契約擴充（`pipeline/review_api.py`）**：
  - 新增 `SpeakerPreviewSegmentOut(segment_id: int, start: float, end: float, text: str)`；於 `JobSpeakerVoiceprintOut` 新增 `preview_segments: list[SpeakerPreviewSegmentOut]` 與 `can_enroll_voiceprint: bool = False`；於 `JobSpeakersVoiceprintsResponse` 新增 `has_playable_audio: bool = False`。
  - 挑選規則（最多 5 段）：由統一解析之 `raw_asr.json` 計算各段落與其他說話者段落的重疊比例，優先挑選無重疊且時長適中清晰（例如 2.5–15 秒、較長且分散於不同時段）之發話段，不足時回退以較長可用段補齊，最終按時間順序回傳（最多 5 段）；文字摘要優先取該任務校正後定稿／LLM 校正文字，再回退 `timing_engine` 原文並正規化截短為精簡單行。
  - `has_playable_audio` 直接複用 `_resolve_playable_audio_path`（含 `from_fusion` `parent_job_id` 安全回溯）；`can_enroll_voiceprint` 當已有 `has_preview_clip` 或「`has_playable_audio` 且該說話者具至少一段有效段落」時為 `True`。
- [ ] **按需防重疊乾淨片段擷取與共用服務（`pipeline/review_api.py`）**：
  - 抽出共用 helper 取得或按需切出任務內指定說話者的乾淨 WAV（`speaker_clips/{speaker_label}.wav`）：
    - 若已有合法預切檔則直接沿用（零額外轉檔）。
    - 若尚無預切檔且任務具備可播放原始錄音（含 `parent_job_id` 回溯）與 `raw_asr.json` 時間軸，以 FFmpeg 轉為 16 kHz mono 暫存 WAV，並以全場段落建構說話區間呼叫 `extract_clean_clip_for_speaker`，維持 ≥ 3 秒非重疊乾淨語音品質門檻；成功後快取至該任務受管理目錄並確保清理暫存 WAV。
  - 多位說話者批次處理最佳化：`POST /api/v1/jobs/{job_id}/speakers/confirm` 遇多位尚未預切檔且勾選入庫之說話者時，整份錄音最多僅轉檔 16 kHz WAV 一次共用並於 `finally` 移除暫存檔。
- [ ] **入庫端點解鎖與部分成功品質守門**：
  - **`POST /api/v1/jobs/{job_id}/speakers/confirm`**：
    - 具備可播放錄音且有時間軸的舊任務／`from_fusion` 子任務可直接勾選 `add_to_voiceprint=True` 入庫（僅在既無預切檔又無可播放錄音／時間軸時回 `400`）。
    - 若某說話者按需擷取因「乾淨語音不足 3 秒或全為重疊發聲」失敗，**不中斷**顯示名稱更新、逐字稿／SRT／DOCX 重匯出與其他達標說話者入庫，而是略過該位入庫（`confirmed_to_voiceprint=False`）並於 `warnings` 附上明確繁中警告。
  - **`POST /api/v1/voiceprints/profiles/{profile_id}/samples/from-job`**：
    - 支援無預切檔但具可播放錄音與時間軸之舊任務／`from_fusion` 子任務按需擷取後入庫（並回填任務說話者記錄的 `preview_clip_path` 供複用）；若無可用錄音／時間軸或未達 3 秒乾淨門檻則回傳 HTTP `400` 與清楚繁中原因。
- [ ] **OpenAPI 與前端型別／測試工廠同步（`docs/api/openapi.json`、`web/src/api/schema.d.ts`、`web/src/test/factories.ts`）**：
  - 更新 `tests/test_review_api_v2_contract.py` 納入新 Schema 欄位驗證（`SpeakerPreviewSegmentOut`、`can_enroll_voiceprint`、`has_playable_audio`）。
  - 重新匯出 `docs/api/openapi.json`、執行 `npm --prefix web run gen:api` 更新 `web/src/api/schema.d.ts`，並更新 `web/src/test/factories.ts` 的預設建構函式，確保 `schema-sync.test.ts` 與 `tsc --noEmit` 通過。
- [ ] **後端整合測試覆蓋（`tests/test_review_api_v2_voiceprints.py`）**：
  - 測試舊任務與 `from_fusion` 子任務呼叫 `GET /speakers/voiceprints` 回傳 `has_playable_audio=True`、優先非重疊且 ≤ 5 段的 `preview_segments`、正確摘要文字與 `can_enroll_voiceprint=True`；無音訊無預切檔時為 `False`。
  - 測試以真實 16 kHz 音訊透過 `POST /speakers/confirm` 與 `POST /samples/from-job` 對舊任務及 `from_fusion` 子任務執行按需防重疊擷取並成功入庫；驗證只轉檔一次且暫存檔已清除。
  - 測試防重疊品質門檻失敗情境：重疊／不足 3 秒說話者於 `confirm` 產生繁中 `warnings` 且不寫入樣本、同批其餘說話者名稱與合格者入庫正常完成；於 `from-job` 回傳 `400` 且未污染聲紋庫。
