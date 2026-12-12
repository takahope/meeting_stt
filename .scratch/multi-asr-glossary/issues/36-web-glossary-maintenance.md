# 36: 詞庫與維護

**Labels:** `ready-for-agent`

**Status:** done

**Blocked by:** 32

**Spec:** `docs/specs/2026-12-12-review-frontend-design.md` §B3 #7–8、B4 快捷鍵

## 驗收重點

- [x] 標準詞搜尋與篩選、展開別名、新增標準詞與別名、升格或停用
- [x] 待審別名分頁，支援 J/K、A 核准、R 駁回；可取消驗證
- [x] 維護頁：批次撤銷先試算預覽，確認後才執行

## 給實作者
- 交接文件：`.scratch/multi-asr-glossary/HANDOFF-frontend.md`（共用約定、API 契約、審查重點；**開工前必讀**）
- 設計稿：`web/design/screens/glossary/Glossary.html`、`maintenance/Maintenance.html`
- API：`GET/POST /api/v1/glossary/terms`、`POST .../terms/{id}/aliases`、`.../aliases/verify`、`.../aliases/unverify`、`DELETE /api/v1/glossary/aliases/{alias_id}`、`PATCH .../terms/{id}/status`（deprecated 不可復原，需確認對話框）、`POST /api/v1/glossary/revoke`（先 `dry_run=true`）
- 路由：`/studio/glossary`（分頁「標準詞」與「待審別名」）、`/studio/maintenance`

## 實作備註

- `/studio/glossary` 透過 URL query `?tab=pending` 直接切換至「待審別名」分頁，切換分頁會同步更新 query parameter。
- 「標準詞」分頁查詢 `GET /api/v1/glossary/terms`（`q`、`status`、`domain`），展開列顯示別名明細（來源、出現次數、信心、是否已驗證、建立者）與行內新增別名表單；變更狀態為 `deprecated` 時一律先經 `ConfirmDialog` 二次確認（警告廢棄後不可復原），已廢棄詞條鎖定狀態選單。
- 「待審別名」分頁從 `GET /api/v1/glossary/terms?pending=true` 展開未驗證別名為扁平列表（依信心分數降序排列），支援前端搜尋、來源篩選，以及鍵盤快捷鍵 `J`/`K`/`A`/`R`（在焦點位於輸入元件或對話框開啟時自動略過）。
- `/studio/maintenance` 批次撤銷表單的 `since` 欄位採文字輸入（支援 ISO-8601 日期或日期時間格式，留空送出 `null`）；任意篩選條件變動時立即清空先前的試算結果，僅當 `dry_run=true` 試算完成且 `affected_count > 0` 時才啟用「確認執行撤銷」按鈕，並經 `ConfirmDialog` 確認後才送出 `dry_run=false`。
