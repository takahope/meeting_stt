# 23 — 本機 LLM 預設關閉思考模式

Status: done（開關已由 ticket 26 拆成校正／總結兩個）

## 背景
2.5 小時錄音的 LLM 融合校正約 58 分鐘。單批量測：讀入 2,854 tokens 只要 1.5 秒；產生 6,141 tokens 中約 86% 是思考內容，每秒 84 tokens。關閉思考後單批 74 秒 → 12 秒。

## 完成項目
- [x] `OpenAICompatProvider(extra_body=...)` 合併進請求
- [x] `LocalProvider(thinking=None)`：預設關閉（送 `chat_template_kwargs.enable_thinking=false`），`MEETING_LLM_THINKING=on` 開啟
- [x] 測試 `tests/test_ticket23_local_thinking.py`
- [x] 全檔驗證：校正 688 秒、0 退回；最終命中率 97.4%（與思考開啟相同），CER 0.225（思考開啟 0.218，詞庫不同不完全可比）
