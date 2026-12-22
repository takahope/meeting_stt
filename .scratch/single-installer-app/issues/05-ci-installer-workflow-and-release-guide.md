# 05: 雙平台 GitHub Actions 建置工作流程與發行／首次放行指南

**What to build:** 讓維護者免手動安裝打包工具，直接透過 GitHub Actions 手動觸發或推送版本標籤即可同時產出 Windows 單一安裝檔與 macOS `.dmg` 下載產物，並提供清楚的繁體中文發行與首次執行放行指南，協助內部同仁順利完成安裝、首次放行、覆蓋升級與安全解除安裝。

**Blocked by:** 03 (Windows Per-User 單一安裝檔（Inno Setup）與 PowerShell 建置管線), 04 (macOS `.app`／`.dmg` 打包管線與本機實機煙霧驗證)

**Status:** resolved

- [x] 新增 GitHub Actions 雙平台建置工作流程，支援手動觸發（`workflow_dispatch`，提供自訂版本號與預設 CUDA 索引參數）與版本標籤觸發（`v*`），分別於 Windows runner 與 Apple Silicon macOS runner 建置並上傳 Windows 安裝檔與 macOS `.dmg` 為建置產物。
- [x] 工作流程於打包前執行核心後端與前端測試保護，確保建置產物來自通過驗證的程式碼，且所有建置步驟不含任何明文金鑰或本機絕對路徑。
- [x] 新增繁體中文單一安裝檔發行與使用指南文件（並於既有 Windows 安裝指南互相連結），清楚說明：如何取得與建置安裝檔、未簽章內部安裝檔的首次放行方式（Windows SmartScreen「仍要執行」與 macOS 右鍵「打開」）、系統匣操作與按需 GPU 安裝、覆蓋升級保留 GPU 套件與資料安全保護、以及解除安裝行為。
- [x] 新增自動化測試驗證 GitHub Actions YAML 語法、必要觸發條件、雙平台工作項目與產物上傳設定，並確保全量後端與前端測試維持 100% 通過。

## Comments

- 已於分支 `ticket/installer-05-ci-and-guide` 實作（提交 `7b21932`）並合併至 `integration/single-installer-app`（合併提交 `181907a`）。
- 雙軸審查修復（提交 `66d28eb`，合併提交 `05000f1`）：`pyproject.toml` `dev` extras 補上 `"pyyaml>=6.0"`、CI macOS 版本字串修剪空白與 Windows 直接於 `shell: pwsh` 呼叫腳本，並同步更新 `docs/notes/desktop-installer-guide.md`。
