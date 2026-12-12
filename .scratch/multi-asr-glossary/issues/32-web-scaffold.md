# 32: web/ 骨架、API client、版面、自動託管

**Labels:** `ready-for-agent`

**Status:** todo

**Blocked by:** 28、29、30、31

**Spec:** `docs/specs/2026-12-12-review-frontend-design.md` §A5、B1、B5

## 驗收重點

- [ ] Vite + React + TS + Tailwind + TanStack Query + React Router；`npm run gen:api` 從 `docs/api/openapi.json` 產生型別
- [ ] API client（Bearer 金鑰存於 localStorage，401 時跳出金鑰對話框）、toast 錯誤顯示、開發時 Vite 代理 `/api`
- [ ] 依 DESIGN.md 實作 design tokens、亮暗色主題、可收合側欄與 9 頁路由骨架
- [ ] `meeting serve` 未帶 `--static-dir` 時自動託管 `web/dist/`，缺少時提示先 build；`web/dist/` 加入 .gitignore
- [ ] 設好 Vitest + Testing Library + MSW

## 修訂（一鍵規格 §7.1）
- [ ] 兩層路由：`/` 與 `/m/:id` 屬於一鍵層，其餘頁面移到 `/studio/…`；兩層使用不同的 layout（一鍵層沒有側欄）
