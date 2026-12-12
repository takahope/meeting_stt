# 33: 儀表板、任務列表、新建任務、任務詳情

**Labels:** `ready-for-agent`

**Status:** todo

**Blocked by:** 32

**Spec:** `docs/specs/2026-12-12-review-frontend-design.md` §B3 #1–4

## 驗收重點

- [ ] 儀表板：詞庫統計、近期任務、待審別名數、健康狀態
- [ ] 任務列表：分頁、篩選、狀態徽章、可用產物圖示；running 的任務會輪詢更新
- [ ] 新建任務：拖放 raw_asr.json 與所有建單選項，LLM 下拉選單列出設定檔；送出後導向任務詳情
- [ ] 任務詳情：每 2 秒輪詢直到終止狀態；failed 顯示原因與重跑按鈕；產物預覽與下載

## 給實作者
- 交接文件：`.scratch/multi-asr-glossary/HANDOFF-frontend.md`（共用約定、API 契約、審查重點；**開工前必讀**）
- 設計稿：`web/design/screens/dashboard/`、`tasks/`、`new-task/`、`task-detail/`
- API：`GET /api/v1/glossary/stats`、`GET /api/v1/glossary/terms?pending=true`、`GET /health`、`GET /api/v1/jobs`（`status`、`domain`、`limit`、`offset`）、`POST /api/v1/jobs`（202，回傳 `job_id`）、`GET /api/v1/jobs/{id}`、`GET /api/v1/jobs/{id}/files/{kind}`（`?download=true`）、`POST /api/v1/jobs/{id}/rerun`、`DELETE /api/v1/jobs/{id}/audio`、`GET /api/v1/settings/llm`（LLM 下拉選單）
- 路由：`/studio`、`/studio/jobs`、`/studio/jobs/new`、`/studio/jobs/:id`
- 任務詳情顯示 `stage` 與 `stage_progress`；有錄音時（`has_audio`）提供「清除錄音」（需確認對話框）
