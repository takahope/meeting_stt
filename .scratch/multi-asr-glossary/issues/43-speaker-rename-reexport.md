# 43: 說話者重新命名與重新匯出

**Labels:** `ready-for-agent`

**Status:** todo

**Blocked by:** —

**Spec:** `docs/specs/2026-12-12-one-click-meeting-design.md` §5

## 驗收重點

- [ ] `PUT /api/v1/jobs/{id}/speakers` 重新匯出逐字稿、字幕與原本有產出的 docx；不重跑 ASR 或 LLM，不重新產生總結
- [ ] human_reviewed 時使用人工定稿文字，否則使用 LLM 校正版
- [ ] 只在 API 任務目錄內原子覆寫，覆寫前保留一份 `.prev`；CLI 輸出規則不變（需有測試）
- [ ] 同步更新 request_params.speakers，讓 segments 的 display_name 一起更新
- [ ] 更新 OpenAPI 契約
