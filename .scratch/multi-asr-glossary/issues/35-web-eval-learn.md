# 35: 正確稿量測與學習

**Labels:** `ready-for-agent`

**Status:** done

**Blocked by:** 32

**Spec:** `docs/specs/2026-12-12-review-frontend-design.md` §B3 #6

## 驗收重點

- [x] 貼上或上傳正確稿 → 各階段 CER 與命中率、漏詞、過度校正
- [x] 參考稿學習（可選 terms_only），顯示新增、升格、待審與略過的結果

## 給實作者
- 交接文件：`.scratch/multi-asr-glossary/HANDOFF-frontend.md`（共用約定、API 契約、審查重點；**開工前必讀**）
- 設計稿：`web/design/screens/eval-learn/EvalLearn.html`
- API：`POST /api/v1/jobs/{id}/eval`（唯讀量測）、`POST /api/v1/jobs/{id}/learn-reference`（`terms_only`）
- 路由：`/studio/jobs/:id/eval`
- 正確稿可能很長：上傳 .txt 或 .md 時，在瀏覽器端讀成文字再送出

## 實作備註

- **欄位名稱依 OpenAPI 契約 (`web/src/api/schema.d.ts`) 對齊**：
  - `EvalStageOut` 的過度校正欄位為 `rule_overcorrections`（型別 `RuleOvercorrectionOut`）。
  - `JobLearnReferenceResponse` 的升格與待審欄位分別為 `promoted`（`LearnPromotedAliasOut[]`）與 `pending`（`LearnPendingAliasOut[]`），搭配 `added_aliases` 與 `skipped`。
- **不額外發送 `GET /api/v1/jobs/{id}`**：本頁僅呼叫規格與工單指定的 `POST /api/v1/jobs/{id}/eval` 與 `POST /api/v1/jobs/{id}/learn-reference`，避免未 mock 任務詳情查詢的測試或離線情境產生未預期請求。
- **測試與型別檢查**：`cd web && npx vitest run src/pages/studio/__tests__/eval-learn.test.tsx`（5 passed）與 `cd web && npx tsc --noEmit`（通過）。
