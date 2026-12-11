# 26 — 融合校正與會議總結的思考模式開關分開

Status: done

## 背景
ticket 23 的單一開關 `MEETING_LLM_THINKING` 同時關掉了會議總結的思考模式；實測只證明「校正」關閉無損品質。總結只呼叫一次、需要整體歸納，應保留思考。

## 完成項目
- [x] `parse_provider(spec, purpose=...)` 傳給 `LocalProvider`
- [x] `LocalProvider(purpose=...)`：校正讀 `MEETING_CORRECTION_THINKING`（預設 off），總結讀 `MEETING_SUMMARY_THINKING`（預設 on）；移除 `MEETING_LLM_THINKING`
- [x] 校正呼叫點 2 處、總結呼叫點 3 處傳入 purpose
- [x] 測試：預設值、環境變數、互不干擾、參數優先、呼叫點
- [x] README 思考模式段落
