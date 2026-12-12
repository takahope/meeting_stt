# 32: web/ 骨架、API client、版面、自動託管

**Labels:** `ready-for-agent`

**Status:** todo

**Blocked by:** —（後端契約已完成）

**Spec:** `docs/specs/2026-12-12-review-frontend-design.md` §A5、B1、B5

## 驗收重點

- [ ] Vite + React + TS + Tailwind + TanStack Query + React Router；`npm run gen:api` 從 `docs/api/openapi.json` 產生型別
- [ ] API client（Bearer 金鑰存於 localStorage，401 時跳出金鑰對話框）、toast 錯誤顯示、開發時 Vite 代理 `/api`
- [ ] 依 DESIGN.md 實作 design tokens、亮暗色主題、可收合側欄與 9 頁路由骨架
- [ ] `meeting serve` 未帶 `--static-dir` 時自動託管 `web/dist/`，缺少時提示先 build；`web/dist/` 加入 .gitignore
- [ ] 設好 Vitest + Testing Library + MSW

## 修訂（一鍵規格 §7.1）
- [ ] 兩層路由：`/` 與 `/m/:id` 屬於一鍵層，其餘頁面移到 `/studio/…`；兩層使用不同的 layout（一鍵層沒有側欄）

## 給實作者
- 交接文件：`.scratch/multi-asr-glossary/HANDOFF-frontend.md`（共用約定、API 契約、審查重點；**開工前必讀**）
- 設計稿：`web/design/DESIGN.md`、`web/design/design-systems/final/tailwind.config.js`（tokens 直接移植到 `web/tailwind.config.ts`）、全部畫面的共用側欄與頂部列
- API：型別一律由 `docs/api/openapi.json` 產生，不可手寫介面型別
## 完成定義
- [ ] `cd web && npm ci && npm run build && npm test` 全綠；`npm run gen:api` 產生的型別檔已提交，且 CI 測試會檢查它與 openapi.json 同步
- [ ] `meeting serve` 後開啟 `http://127.0.0.1:8765/` 與 `/studio` 都能載入（SPA fallback），`/api/...` 不受影響；有 Python 測試涵蓋自動託管與「缺少 web/dist 時的提示」
- [ ] 兩層 layout：一鍵層（無側欄，頂部列含狀態燈與「工作台」按鈕）與工作台（可收合側欄，頂端「← 回到一鍵首頁」）；所有路由（見一鍵規格 §7.1）都有佔位頁
