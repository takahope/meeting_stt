# 42: 任務階段與進度回報

**Labels:** `ready-for-agent`

**Status:** todo

**Blocked by:** 41

**Spec:** `docs/specs/2026-12-12-one-click-meeting-design.md` §4

## 驗收重點

- [ ] 任務新增 stage、stage_progress、stage_started_at、llm_loading（migration）
- [ ] run_transcription 與 run_import_raw 接受選填的 progress callback；融合校正以批次回報 done/total；CLI 行為與 stderr 訊息不變
- [ ] `GET /jobs/{id}` 回傳上述欄位；更新 OpenAPI 契約
