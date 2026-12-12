# 34: 逐段審閱與定稿

**Labels:** `ready-for-agent`

**Status:** done

**Blocked by:** 32

**Spec:** `docs/specs/2026-12-12-review-frontend-design.md` §B4

## 驗收重點

- [x] 三欄版面：段落清單、可編輯定稿區（校正片段琥珀底色加 tooltip）、各引擎原文對照（含差異標示、可帶入整段或選取片段）
- [x] localStorage 草稿保存與還原；頁首顯示已修改與已完成段數
- [x] 一次 `PUT /final`（segments 模式，只送有改動的段落）；顯示學習結果，提供前往詞庫待審的連結
- [x] 快捷鍵 J/K、⌘↵、?
- [x] 測試：草稿、只送有改動的段落、快捷鍵

## 給實作者
- 交接文件：`.scratch/multi-asr-glossary/HANDOFF-frontend.md`（共用約定、API 契約、審查重點；**開工前必讀**）
- 設計稿：`web/design/screens/review/Review.html`
- API：`GET /api/v1/jobs/{id}/segments`（每段含 `start`、`end`、`speaker`、`display_name`、`engine_texts`、`llm_corrected_text`、`applied_corrections`）、`PUT /api/v1/jobs/{id}/final`（segments 模式；ticket 47 完成後回應含 `re_exported_kinds`、`warnings`，一併顯示）
- 路由：`/studio/jobs/:id/review`
- 字元級差異請用成熟的 diff 函式庫（例如 `diff`），不要自己寫
- localStorage 草稿鍵：`review-draft:<job_id>`；送出成功後清除

## 實作備註

- 編輯區採用 `<textarea>` 搭配下方的「校正標記檢視區」（呈現 `applied_corrections` 琥珀底色與 hover/focus/Escape 控制的 tooltip，以及明細列表），避免 `contenteditable` 在中文輸入法（IME）組字與游標選取時的狀態同步問題。
- 右欄引擎原文對照同時支援滑鼠框選（`window.getSelection()`）與可展開的「範圍選取（起始／結束字元）」帶入，兼顧實機操作與無游標環境／鍵盤操作；字元級差異使用 `diff` 套件的 `diffChars(engineText, currentText)`。
- `localStorage` 草稿鍵 `review-draft:<job_id>` 另存載入時的 `baseline`（各段初始文字），重載時若偵測到伺服器端段落文字與 `baseline` 不一致，會在畫面上方顯示衝突橫幅讓使用者選擇「保留草稿」或「採用伺服器新版」，解決衝突前不會覆寫本機草稿。
- 若所有段落皆未改動，「送出定稿」按鈕維持停用；實際送出僅包含有改動的 `segment_id`（`{ segments: { [id]: text } }`），並於送出期間停用按鈕防止連點。
- 未執行外部聯網檢查或 `npm run build`（依邊界限制僅執行該頁 Vitest 與 `tsc --noEmit`）。
