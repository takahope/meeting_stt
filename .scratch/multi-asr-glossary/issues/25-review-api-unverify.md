# 25 — 審閱 API 取消驗證端點

Status: done

## 完成項目
- [x] `POST /api/v1/glossary/terms/{term_id}/aliases/unverify`（比照 verify：Bearer 認證、404、422、回應 `VerifyAliasResponse`）
- [x] 靜態 OpenAPI 契約 `docs/api/openapi.json` 重新產生；契約與認證回歸測試改為 17 個 `/api/v1` 端點
- [x] 端點測試 4 項；README 端點表、Review API v2 規格更新
