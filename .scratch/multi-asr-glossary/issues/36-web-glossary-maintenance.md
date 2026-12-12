# 36: 詞庫與維護

**Labels:** `ready-for-agent`

**Status:** todo

**Blocked by:** 32

**Spec:** `docs/specs/2026-12-12-review-frontend-design.md` §B3 #7–8、B4 快捷鍵

## 驗收重點

- [ ] 標準詞搜尋與篩選、展開別名、新增標準詞與別名、升格或停用
- [ ] 待審別名分頁，支援 J/K、A 核准、R 駁回；可取消驗證
- [ ] 維護頁：批次撤銷先試算預覽，確認後才執行

## 給實作者
- 交接文件：`.scratch/multi-asr-glossary/HANDOFF-frontend.md`（共用約定、API 契約、審查重點；**開工前必讀**）
- 設計稿：`web/design/screens/glossary/Glossary.html`、`maintenance/Maintenance.html`
- API：`GET/POST /api/v1/glossary/terms`、`POST .../terms/{id}/aliases`、`.../aliases/verify`、`.../aliases/unverify`、`DELETE /api/v1/glossary/aliases/{alias_id}`、`PATCH .../terms/{id}/status`（deprecated 不可復原，需確認對話框）、`POST /api/v1/glossary/revoke`（先 `dry_run=true`）
- 路由：`/studio/glossary`（分頁「標準詞」與「待審別名」）、`/studio/maintenance`
