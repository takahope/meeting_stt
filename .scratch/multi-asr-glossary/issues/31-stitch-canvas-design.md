# 31: Stitch Canvas 設計與 DESIGN.md

**Labels:** `ready-for-agent`

**Status:** done

**Blocked by:** —（需 `stitch login --api-key`；可與 27–30 並行）

**Spec:** `docs/specs/2026-12-12-review-frontend-design.md` §B2、B3、B4、C

## 驗收重點

- [x] 建 Canvas 專案「Meeting STT Review UI」（綁定專案前先詢問使用者）
- [x] 以 B2 為種子存入 DESIGN.md；請 Stitch agent 提出 2–3 個視覺變體，由使用者挑選
- [x] 依 B3 產出 9 個桌面畫面（亮暗兩色），先做逐段審閱；只用虛構會議與虛構資安詞
- [x] 經使用者留言迭代後，拉回定稿的 DESIGN.md 與畫面 HTML 存到 `web/design/`

## 擴充（一鍵規格 Q39）
- [x] 補畫 5 個畫面：一鍵首頁、處理中、結果頁、流程設定、系統狀態
- [x] 工作台 9 頁的側欄頂端加上「← 回到一鍵首頁」；09 LLM 設定頁加入 llama-server 類型（含閒置逾時）

## 完成紀錄（2026-12-12）
- [x] 全部完成，使用者已確認設計稿。定稿位於 `web/design/`（`DESIGN.md`、`design-systems/final/tailwind.config.js`、14 個畫面的 HTML，對照表見 `web/design/README.md`）。Stitch 專案 ID：`13622990068588873037`。
