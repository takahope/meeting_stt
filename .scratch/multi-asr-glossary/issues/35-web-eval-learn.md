# 35: 正確稿量測與學習

**Labels:** `ready-for-agent`

**Status:** todo

**Blocked by:** 32

**Spec:** `docs/specs/2026-12-12-review-frontend-design.md` §B3 #6

## 驗收重點

- [ ] 貼上或上傳正確稿 → 各階段 CER 與命中率、漏詞、過度校正
- [ ] 參考稿學習（可選 terms_only），顯示新增、升格、待審與略過的結果

## 給實作者
- 交接文件：`.scratch/multi-asr-glossary/HANDOFF-frontend.md`（共用約定、API 契約、審查重點；**開工前必讀**）
- 設計稿：`web/design/screens/eval-learn/EvalLearn.html`
- API：`POST /api/v1/jobs/{id}/eval`（唯讀量測）、`POST /api/v1/jobs/{id}/learn-reference`（`terms_only`）
- 路由：`/studio/jobs/:id/eval`
- 正確稿可能很長：上傳 .txt 或 .md 時，在瀏覽器端讀成文字再送出
