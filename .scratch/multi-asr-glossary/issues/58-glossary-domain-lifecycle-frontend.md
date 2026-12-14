# 58: 領域管理分頁與一鍵轉錄領域選擇／新增前端（含工作台多頁連動）

**Labels:** `ready-for-agent`

**Status:** done

**Blocked by:** 57

**Spec:** `docs/specs/2026-12-14-glossary-domain-lifecycle-design.md`

## 驗收重點

- [x] **領域 API Hooks 與快取失效（`web/src/components/glossary/api.ts`、`web/src/test/factories.ts`）**：
  - 新增 `useGlossaryDomainsQuery`、`useCreateGlossaryDomainMutation`、`useUpdateGlossaryDomainMutation`、`useDeleteGlossaryDomainMutation`。
  - 領域新增／編輯／刪除及新增標準詞成功後，統一刷新 `['glossary', 'domains']`、`['glossary', 'stats']`、`['glossary', 'terms']` 與 `['settings', 'pipeline']` 快取，確保 `is_default` 與 `effective_domain` 各頁即時一致。
  - 更新 `web/src/test/factories.ts` 以提供 `effective_domain` 與領域列表測試工廠（依實際型別補齊，不破壞既有測試）。
- [x] **共用快速新增領域對話框（`web/src/components/glossary/CreateDomainModal.tsx`）**：
  - 提供領域名稱（必填，套用去空白、非空、`<= 64` 字元、禁止控制字元之即時繁中驗證）與說明（選填）欄位；支援取消／送出與 `onCreated(name)` 回呼供呼叫端立即自動選取新建領域。
- [x] **工作台「詞庫」第三分頁「領域管理」（`web/src/components/glossary/DomainsTab.tsx`、`web/src/pages/studio/GlossaryPage.tsx`）**：
  - `GlossaryPage` 頂部分頁列新增「領域管理」（支援 `?tab=domains` 切換與重新整理保留）。
  - `DomainsTab` 列出所有領域（名稱、預設徽章、說明、標準詞數／啟用數、別名數／已驗證數）、頂部／分頁「＋ 新增領域」按鈕、每列「編輯」彈窗（改名＋修改說明）與「刪除」確認對話框。
  - 刪除確認對話框清楚列出標準詞數與誤聽別名數：空領域直接確認刪除；含標準詞且存在其他領域時提供「轉移至其他領域（含目標下拉，排除自身）」與「連同標準詞與所有別名一併刪除」二選一；無其他領域時僅提供「一併刪除」並清楚說明。後端回 `409`（進行中任務阻擋等）時清楚顯示錯誤原因。
- [x] **一鍵首頁領域選擇與快捷新增（`web/src/pages/oneclick/OneClickHomePage.tsx`）**：
  - 於待轉錄佇列選項列（與「辨識不同說話者」並列）新增「領域（預設詞庫）」精簡下拉選單：自動帶入 `effective_domain` 作為初始值（使用者手動選取後不受背景輪詢覆寫），送出 `POST /api/v1/recordings` 時夾帶單次覆寫 `domain` 表單欄位，不改寫全域設定。
  - 選單內建「＋ 新增領域…」動作項（點選後開啟 `CreateDomainModal`，建立成功即自動選取新建領域），不更改「最近的會議」表格既有欄位。
- [x] **工作台其他頁面連動（`PipelineSettingsPage.tsx`、`NewJobPage.tsx`、`CreateTermModal.tsx`）**：
  - `PipelineSettingsPage` 改用最新領域清單（聯集保留表單值），當 `[pipeline].domain` 留空時清楚顯示實際生效預設領域（`目前實際生效預設：<effective_domain>`）。
  - `NewJobPage` 與 `CreateTermModal` 改用最新領域清單（含空領域），並提供「＋ 新增領域…」快捷按鈕／選項開啟 `CreateDomainModal` 立即建立並自動選取／填入。
- [x] **前端測試與建置驗證**：
  - 補齊 `web/src/pages/studio/__tests__/glossary-maintenance.test.tsx`、`web/src/pages/oneclick/__tests__/OneClick.test.tsx`、`web/src/pages/studio/__tests__/settings-and-system.test.tsx`、`web/src/pages/studio/__tests__/jobs-and-dashboard.test.tsx` 測試案例（測試外部可觀察畫面與請求負載）。
  - `npm --prefix web test`（含 `schema-sync.test.ts`）與 `npm --prefix web run build` 全數通過。

## 實作備註

- `api.ts` 統一於 `useUpdateGlossaryDomainMutation` 與 `useDeleteGlossaryDomainMutation` 對領域名稱執行 `encodeURIComponent`，並於領域與標準詞異動後一併使 `['glossary', 'domains']`、`['glossary', 'stats']`、`['glossary', 'terms']` 及 `['settings', 'pipeline']` 失效刷新。
- `CreateDomainModal` 與 `EditDomainModal` 共用 `DomainFormModal` 與 `validateDomainName`（`noValidate` + 繁中即時驗證 + 彈窗內 `role="alert"` 錯誤提示）；`CreateTermModal` 與 `NewJobPage` 皆將 `CreateDomainModal` 掛載於外層 `<form>` 之外以避免巢狀 `<form>`。
- `web/src/test/msw.ts` 補齊 `/api/v1/glossary/domains` 預設攔截，確保所有舊測試不受新增 query 影響。
- 雙軸 Code Review 後補齊前端 `validateDomainName` 拒絕 `/` 與 `\`、`PipelineSettingsPage`／`NewJobPage` 聯集 `stats.domains` 遺留領域、`OneClickHomePage` 保留 `effective_domain` 預設值與對應回歸測試；整合後 `npm --prefix web test` → **9 files / 105 tests passed**、`npm --prefix web run build` 通過。
