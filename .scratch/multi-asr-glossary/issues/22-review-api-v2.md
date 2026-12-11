# 22: HTTP 審閱 API v2（前端就緒與詞庫／評測擴充）

**Labels:** `ready-for-agent`

**Status:** ready

**Blocked by:** 15, 17, 18, 19, 20, 21

**Spec:** `docs/specs/2026-12-11-review-api-v2-spec.md`

**Branch:** `feat/review-api-v2`（從 `feat/reference-eval-learn` 切出）

## 驗收重點

- [ ] CORS 預設放行 loopback + `--cors-origins` + 選填 `--static-dir`（含 SPA fallback，不攔截 `/api/...`）
- [ ] `GET /api/v1/jobs`（排序、篩選、分頁、隱私欄位遮蔽、`available_files`）與 `GET /api/v1/jobs/{job_id}/files/{kind}`（白名單、`inline`/`?download=1`）
- [ ] `POST /api/v1/jobs` 支援 `docx`、`no_correction`、設定檔預設 LLM 繼承與 `local-only` 隱私檢查；寫入端點支援 `X-Meeting-User`
- [ ] P1 詞庫端點：`terms?pending=true` 與擴充欄位、`stats`、`POST /terms`、`POST /terms/{id}/aliases`、`verify`、`DELETE /aliases/{alias_id}`（SQLite + PG）、`PATCH /terms/{id}/status`、`POST /revoke`（含 `dry_run`）
- [ ] P2 任務端點：`POST /api/v1/jobs/{job_id}/eval`（唯讀）與 `POST /api/v1/jobs/{job_id}/learn-reference`
- [ ] 靜態 OpenAPI 契約 `docs/api/openapi.json` 與自動同步測試；`pytest` 全數通過
