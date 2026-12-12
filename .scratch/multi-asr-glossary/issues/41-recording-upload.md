# 41: 音訊上傳建任務（ffprobe 檢查、錄音保留與清除）

**Labels:** `ready-for-agent`

**Status:** todo

**Blocked by:** 39

**Spec:** `docs/specs/2026-12-12-one-click-meeting-design.md` §3

## 驗收重點

- [ ] `POST /api/v1/recordings`（audio、選填 title）→ 202；以串流寫入；磁碟空間不足回 507；ffprobe 無法解碼時同步回 400，且不建立任務、不留下檔案
- [ ] 參數取自 `[pipeline]`，展開後的值存進 request_params；worker 依序執行 run_transcription → run_import_raw；rerun 支援 recording 類型
- [ ] 任務新增 title、audio_path、audio_duration_sec、kind（migration）
- [ ] `DELETE /api/v1/jobs/{id}/audio` 只刪錄音
- [ ] 非 macOS 或缺少 mac extras 時回 503，並說明缺少的元件
- [ ] 以假的 transcribe 函式注入測試；更新 OpenAPI 契約
