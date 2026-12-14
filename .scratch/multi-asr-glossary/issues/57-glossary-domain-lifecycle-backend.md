# 57: 領域（預設詞庫）生命週期後端（`glossary_domains` 資料表、CRUD 與跨儲存同步、`effective_domain`）

**Labels:** `ready-for-agent`

**Status:** done

**Blocked by:** —

**Spec:** `docs/specs/2026-12-14-glossary-domain-lifecycle-design.md`

## 驗收重點

- [x] **領域資料表與 Migration（`pipeline/glossary/migrations/shared/002_domains.sql`）**：
  - 新增 `glossary_domains` 資料表（`name TEXT PRIMARY KEY`、`description TEXT NOT NULL DEFAULT ''`、`created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP`、`created_by TEXT`、`updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP`）。
  - 同支 SQL migration 執行自動回填：從既有 `glossary_terms` 擷取 `DISTINCT domain_tag` 寫入 `glossary_domains`（SQLite/PostgreSQL 皆可重入、具冪等性，並相容 `_adapt_sql_for_pg`）。
- [x] **Repository 領域操作與跨儲存方法（`pipeline/glossary/repo.py`）**：
  - 新增共用領域名稱驗證函式（去前後空白、非空、長度 `<= 64`、禁止控制字元）。
  - `GlossaryRepo`（`SqliteGlossaryRepo` 與 `PgGlossaryRepo`）新增：`list_domains()`（回傳含標準詞總數、啟用標準詞數、別名總數、已驗證別名數與時間戳記）、`get_domain(name)`、`create_domain(name, description="", created_by=None)`、`update_domain(name, new_name=None, description=None)`（禁止撞名；改名時於同一交易內級聯更新 `glossary_terms.domain_tag` 與 `glossary_domains`）、`delete_domain(name, mode="delete_terms", target_domain=None)`（支援 `delete_terms` 級聯清除標準詞與別名，以及 `migrate` 搬遷至既有目標領域；遇 `(canonical_term, target_domain, language)` 衝突時自動合併誤聽別名，保留較高驗證狀態、權重與累加出現次數後移除重複詞條）。
  - `GlossaryRepo.add_term()` 自動確保 `domain_tag` 已寫入 `glossary_domains`（`INSERT OR IGNORE` / `ON CONFLICT DO NOTHING`）；`stats()` 的 `domains` 清單改以 `glossary_domains` 聯集 `glossary_terms.domain_tag` 排序回傳。
  - `JobRepo`（`SqliteJobRepo`）新增：`count_active_jobs_for_domain(domain_tag)`（檢查 `queued`/`transcribing`/`processing`）、`rename_domain_references(old_name, new_name)`（更新 `transcription_jobs.domain_tag` 與 `alias_observations.domain_tag`）、`clear_domain_observations(domain_tag)`（僅刪除 `alias_observations` 中該領域記錄，保留已完成/失敗任務歷史）。
- [x] **領域 CRUD HTTP 端點與 `config.toml` 同步（`pipeline/review_api.py`）**：
  - 新增 `GET /api/v1/glossary/domains`、`POST /api/v1/glossary/domains`（201 / 409 / 400|422）、`PATCH /api/v1/glossary/domains/{name}`（404 / 409 / 400|422）、`DELETE /api/v1/glossary/domains/{name}`（支援 `mode` 與 `target_domain`；存在進行中任務回 409；不鎖死特定或最後一個領域）。
  - 改名成功時同步更新 `config.toml` 頂層 `domain` 與 `[pipeline].domain`（若等於舊名稱）；刪除成功時 `migrate` 模式將原指向被刪領域的 `config.toml` 欄位改指 `target_domain`，`delete_terms` 模式則清除為 `None`（並透過設定鎖防止寫入競態）。
  - 擴充 `PipelineSettingsOut`（`GET/PUT /api/v1/settings/pipeline`）新增 `effective_domain: str`（依 `[pipeline].domain → top-level config.domain → 內建預設` 展開）。
- [x] **OpenAPI 與前端型別契約同步（`docs/api/openapi.json`、`web/src/api/schema.d.ts`）**：
  - 重新匯出 `docs/api/openapi.json` 並執行 `npm --prefix web run gen:api` 更新 `web/src/api/schema.d.ts`。
- [x] **後端測試覆蓋**：
  - `tests/test_glossary.py`：升級前既有 `glossary_terms` 回填 `glossary_domains`、`_adapt_sql_for_pg` 方言檢查、`add_term` 自動補建領域、空領域持久化於 `stats()` 與同名標準詞 `migrate` 合併別名細節。
  - `tests/test_review_api_v2_glossary_write.py`（或獨立 `test_review_api_v2_domains.py`）、`tests/test_review_api_v2_settings.py`、`tests/test_review_api_v2_recording.py`、`tests/test_review_api_v2_contract.py`：完整 CRUD 狀態碼、名稱驗證、改名級聯 `glossary.db` + `jobs.db` + `config.toml`、進行中任務阻擋刪除 409、`migrate` 與 `delete_terms` 行為（含刪至 0 領域與保留歷史任務）、`effective_domain` 展開、以新建空領域建立錄音任務、以及 OpenAPI 合約同步測試全過。

## 實作備註

- `002_domains.sql` 採 `ON CONFLICT (name) DO NOTHING` 搭配 `WHERE TRIM(domain_tag) <> ''`，同時通過 SQLite 3.54 與 PostgreSQL 方言轉譯；`add_term()` 同步以 `ON CONFLICT (name) DO NOTHING` 登記領域。
- `JobRepo.count_active_jobs_for_domain` 檢查 `('queued', 'running', 'transcribing', 'processing')` 以涵蓋真實執行中狀態 `running` 與規格書字面狀態；`rename_domain_references` 採 `UPDATE OR IGNORE` + 清除舊列避免 `alias_observations` 唯一鍵碰撞，並同步更新 `request_params.domain`。
- `review_api.py` 新增 `_config_lock` 保護所有 `config.toml` 原子寫入與領域同步；`DELETE` 端點以查詢參數 `mode` / `target_domain` 傳入。
- PostgreSQL 實機測試因本機未設 `MEETING_TEST_PG_URL` 跳過（7 skipped）；SQLite 後端測試、OpenAPI 契約與 `schema-sync.test.ts` 全數通過。
- 雙軸 Code Review 後補齊 `GlossaryRepo` ABC 修復、`_migrate_domain_terms`／`_delete_domain_impl` 去重、`/`/`\` 名稱驗證、`PATCH` 404 優先序與 `_atomic_config_write` 共用化；整合後全量 `.venv/bin/pytest -m "not mac" -q` → **1190 passed, 17 skipped, 5 deselected**。
