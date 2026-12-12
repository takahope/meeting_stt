# 34: 逐段審閱與定稿

**Labels:** `ready-for-agent`

**Status:** todo

**Blocked by:** 32

**Spec:** `docs/specs/2026-12-12-review-frontend-design.md` §B4

## 驗收重點

- [ ] 三欄版面：段落清單、可編輯定稿區（校正片段琥珀底色加 tooltip）、各引擎原文對照（含差異標示、可帶入整段或選取片段）
- [ ] localStorage 草稿保存與還原；頁首顯示已修改與已完成段數
- [ ] 一次 `PUT /final`（segments 模式，只送有改動的段落）；顯示學習結果，提供前往詞庫待審的連結
- [ ] 快捷鍵 J/K、⌘↵、?
- [ ] 測試：草稿、只送有改動的段落、快捷鍵

## 給實作者
- 交接文件：`.scratch/multi-asr-glossary/HANDOFF-frontend.md`（共用約定、API 契約、審查重點；**開工前必讀**）
- 設計稿：`web/design/screens/review/Review.html`
- API：`GET /api/v1/jobs/{id}/segments`（每段含 `start`、`end`、`speaker`、`display_name`、`engine_texts`、`llm_corrected_text`、`applied_corrections`）、`PUT /api/v1/jobs/{id}/final`（segments 模式；ticket 47 完成後回應含 `re_exported_kinds`、`warnings`，一併顯示）
- 路由：`/studio/jobs/:id/review`
- 字元級差異請用成熟的 diff 函式庫（例如 `diff`），不要自己寫
- localStorage 草稿鍵：`review-draft:<job_id>`；送出成功後清除
