# 38: Playwright 冒煙測試與 README

**Labels:** `ready-for-agent`

**Status:** todo

**Blocked by:** 33–37、45、46

**Spec:** `docs/specs/2026-12-12-review-frontend-design.md` §Testing Decisions

## 驗收重點

- [ ] Playwright 打真實的 `meeting serve`（暫存 SQLite 加虛構 raw_asr fixture，--no-correction）：建任務 → 等完成 → 審閱改一段 → 送定稿 → 看到學習結果
- [ ] README 與 CLAUDE.md 補上前端開發與 build 指令、LLM 設定頁說明

## 擴充（一鍵規格）
- [ ] 一鍵流程冒煙測試（以測試模式注入假的 transcribe）：上傳錄音 → 處理中 → 結果 → 改說話者名稱
